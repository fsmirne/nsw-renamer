"""Set the base package's title (meta TLV 0x0005, SPEC numbering) of a .nup in place, or restore a backup.

Every package's meta block is rewritten back-to-back in package order inside the file's meta region, which is either
- the tail: everything after the last data extent (the file is truncated or grown to fit), or
- the gap between the TOC and the data (blob_offset): blocks are rewritten from the first block's offset and the rest of the gap is zeroed; refused if they no longer fit.
Refuses any other layout. Before writing, saves superblock + TOC + the old meta region to the backup dir under a label; --restore puts them back.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

SUPERBLOCK = struct.Struct("<4sHHQQ32sQQII16s32s")
TOC_HEAD = struct.Struct("<4sIQQQQQ")
PACKAGE = struct.Struct("<QIIIIBBHIQI20x")
DIR_SIZE = 0x18
FILE = struct.Struct("<IIQQQ32sBBH12x")
TLV = struct.Struct("<HHI")
TLV_TITLE_NAME = 0x0005
KIND_BASE = 0
OFF_TOC_SHA = 0x18
OFF_FILE_SIZE = 0x40
PKG_OFF_META = 0x20


@dataclass(frozen=True)
class Region:
    start: int
    end: int  # tail: end of file; gap: blob_offset
    at_tail: bool


def fail(message: str) -> None:
    sys.exit(f"error: {message}")


def parse_tlvs(block: bytes) -> dict[int, bytes]:
    records, pos = {}, 0
    while pos < len(block):
        record_type, reserved, size = TLV.unpack_from(block, pos)
        if reserved != 0 or pos + TLV.size + size > len(block) or record_type in records:
            fail(f"malformed meta block at +{pos:#x}")
        records[record_type] = block[pos + TLV.size:pos + TLV.size + size]
        pos += TLV.size + size
    return records


def serialize_tlvs(records: dict[int, bytes]) -> bytes:
    return b"".join(TLV.pack(record_type, 0, len(payload)) + payload for record_type, payload in sorted(records.items()))


def data_end(toc: bytes, package_count: int, dir_count: int, file_count: int, blob_offset: int) -> int:
    files_start = TOC_HEAD.size + package_count * PACKAGE.size + dir_count * DIR_SIZE
    ends = (extent_offset + extent_size for _, _, _, extent_offset, extent_size, *_ in (FILE.unpack_from(toc, files_start + index * FILE.size) for index in range(file_count)) if extent_size)
    return max(ends, default=blob_offset)


def meta_region(metas: list[tuple[int, int]], toc_end: int, blob_offset: int, end_of_data: int, file_size: int) -> Region:
    blocks = [(offset, size) for offset, size in metas if size]
    if not blocks:
        return Region(end_of_data, file_size, True)
    if all(offset >= end_of_data for offset, _ in blocks):
        return Region(end_of_data, file_size, True)
    if all(offset >= toc_end and offset + size <= blob_offset for offset, size in blocks):
        return Region(min(offset for offset, _ in blocks), blob_offset, False)
    fail("meta blocks are neither all after the data nor all between the TOC and the data; layout not supported")


def read_layout(file) -> dict:
    """Parse and validate superblock and TOC; return what the patch needs."""
    file.seek(0, os.SEEK_END)
    actual_size = file.tell()
    file.seek(0)
    head = file.read(SUPERBLOCK.size)
    magic, header_size, _, toc_offset, toc_size, toc_sha, blob_offset, file_size, package_count, flags, _, _ = SUPERBLOCK.unpack(head)
    if magic != b"NUP\x01" or header_size != SUPERBLOCK.size or toc_offset != header_size or flags != 0:
        fail("not a v1 NUP")
    if file_size != actual_size:
        fail(f"superblock file_size {file_size} != actual size {actual_size}")
    toc = file.read(toc_size)
    if hashlib.sha256(toc).digest() != toc_sha:
        fail("TOC hash mismatch")
    toc_magic, toc_package_count, dir_count, file_count = TOC_HEAD.unpack_from(toc, 0)[:4]
    if toc_magic != b"TOC\x01" or toc_package_count != package_count:
        fail("bad TOC head")
    packages = [PACKAGE.unpack_from(toc, TOC_HEAD.size + index * PACKAGE.size) for index in range(package_count)]
    bases = [index for index, package in enumerate(packages) if package[5] == KIND_BASE]
    if len(bases) != 1:
        fail(f"expected one base package, found {len(bases)}")
    metas = [(package[9], package[10]) for package in packages]
    if any(size and offset + size > actual_size for offset, size in metas):
        fail("a meta block runs past the end of the file")
    region = meta_region(metas, toc_offset + toc_size, blob_offset, data_end(toc, package_count, dir_count, file_count, blob_offset), actual_size)
    return {"head": head, "toc": toc, "size": actual_size, "base_index": bases[0], "metas": metas, "region": region}


def read_block(file, offset: int, size: int) -> bytes:
    file.seek(offset)
    return file.read(size)


def save_backup(file, path: Path, layout: dict, backup_dir: Path, label: str) -> None:
    """Backup format: <name>.<label>.header.bin (superblock + TOC), .tail.bin (the old meta region), .json (file, size, tail_offset = region start)."""
    stem = backup_dir / f"{path.name}.{label}"
    if any(Path(f"{stem}{suffix}").exists() for suffix in (".json", ".header.bin", ".tail.bin")):
        fail(f"backup '{label}' already exists for {path.name}")
    region = layout["region"]
    backup_dir.mkdir(parents=True, exist_ok=True)
    Path(f"{stem}.header.bin").write_bytes(layout["head"] + layout["toc"])
    Path(f"{stem}.tail.bin").write_bytes(read_block(file, region.start, region.end - region.start))
    Path(f"{stem}.json").write_text(json.dumps({"file": str(path), "size": layout["size"], "tail_offset": region.start}, indent=2))


def patched_header(layout: dict, metas: list[tuple[int, int]], new_file_size: int) -> bytes:
    toc = bytearray(layout["toc"])
    for index, (offset, size) in enumerate(metas):
        struct.pack_into("<QI", toc, TOC_HEAD.size + index * PACKAGE.size + PKG_OFF_META, offset if size else 0, size)
    head = bytearray(layout["head"])
    head[OFF_TOC_SHA:OFF_TOC_SHA + 32] = hashlib.sha256(toc).digest()
    struct.pack_into("<Q", head, OFF_FILE_SIZE, new_file_size)
    return bytes(head + toc)


def build_blocks(file, layout: dict, title: str) -> tuple[bytes, list[tuple[int, int]]]:
    """Meta blocks in package order, the base's with the new title; returns their bytes and each package's new (offset, size)."""
    blocks, metas = bytearray(), []
    start = layout["region"].start
    for index, (offset, size) in enumerate(layout["metas"]):
        block = read_block(file, offset, size) if size else b""
        if index == layout["base_index"]:
            records = parse_tlvs(block)
            records[TLV_TITLE_NAME] = title.encode("utf-8")
            block = serialize_tlvs(records)
        metas.append((start + len(blocks), len(block)))
        blocks += block
    return bytes(blocks), metas


def set_title(path: Path, title: str, backup_dir: Path, label: str, dry_run: bool) -> None:
    with path.open("rb" if dry_run else "r+b") as file:
        layout = read_layout(file)
        region = layout["region"]
        old = parse_tlvs(read_block(file, *layout["metas"][layout["base_index"]])).get(TLV_TITLE_NAME)
        blocks, metas = build_blocks(file, layout, title)
        capacity = region.end - region.start
        if not region.at_tail and len(blocks) > capacity:
            fail(f"new meta ({len(blocks)} bytes) does not fit the {capacity}-byte gap before the data")
        new_size = region.start + len(blocks) if region.at_tail else layout["size"]
        print(f"{path.name}: title {old.decode('utf-8') if old is not None else None!r} -> {title!r}; meta region ({'tail' if region.at_tail else 'gap before data'}) at {region.start}: {capacity} -> {len(blocks)} bytes; size {layout['size']} -> {new_size}")
        if dry_run:
            return
        save_backup(file, path, layout, backup_dir, label)
        file.seek(region.start)
        file.write(blocks if region.at_tail else blocks + bytes(capacity - len(blocks)))
        file.truncate(new_size)
        file.seek(0)
        file.write(patched_header(layout, metas, new_size))
        file.flush()
        os.fsync(file.fileno())
    verify(path, title, region)


def verify(path: Path, title: str, expected: Region) -> None:
    with path.open("rb") as file:
        layout = read_layout(file)
        written = parse_tlvs(read_block(file, *layout["metas"][layout["base_index"]])).get(TLV_TITLE_NAME)
    region = layout["region"]
    blocks = sorted((offset, size) for offset, size in layout["metas"] if size)
    contiguous = blocks[0][0] == expected.start and all(a[0] + a[1] == b[0] for a, b in zip(blocks, blocks[1:]))
    in_place = region.at_tail == expected.at_tail and (blocks[-1][0] + blocks[-1][1] == layout["size"] if region.at_tail else blocks[-1][0] + blocks[-1][1] <= expected.end)
    if written != title.encode("utf-8") or not (contiguous and in_place):
        fail(f"verification failed (title read back: {written!r}, blocks contiguous: {contiguous}, in region: {in_place})")
    print(f"  done, verified; size {layout['size']}")


def restore(backup_json: Path) -> None:
    info = json.loads(backup_json.read_text())
    stem = str(backup_json)[:-len(".json")]
    header, region = Path(f"{stem}.header.bin").read_bytes(), Path(f"{stem}.tail.bin").read_bytes()
    if info["tail_offset"] + len(region) > info["size"]:
        fail("backup is inconsistent")
    with open(info["file"], "r+b") as file:
        file.seek(info["tail_offset"])
        file.write(region)
        file.truncate(info["size"])
        file.seek(0)
        file.write(header)
        file.flush()
        os.fsync(file.fileno())
        read_layout(file)
    print(f"restored {info['file']} from {backup_json.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("title", nargs="?")
    parser.add_argument("--backup-dir", type=Path)
    parser.add_argument("--label", default="backup", help="backup name; an existing backup with this label is never overwritten")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--restore", type=Path, metavar="BACKUP_JSON")
    args = parser.parse_args()
    if args.restore:
        restore(args.restore)
    elif args.file and args.title and args.backup_dir:
        set_title(args.file, args.title, args.backup_dir, args.label, args.dry_run)
    else:
        parser.error("give FILE TITLE --backup-dir DIR, or --restore BACKUP_JSON")


if __name__ == "__main__":
    main()
