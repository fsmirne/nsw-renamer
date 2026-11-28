"""Convert a zipped Switch 2 dump folder (<top>/base/, <top>/updates/<version>/, <top>/dlc/<index>/<title id>/) into a NUP v1 file.

Layout follows existing packer output: one root dir per package (base, <version>, <index>), nodes numbered depth-first, children in bytewise name order, raw (codec 0) 16-aligned extents,
meta blocks after the data in package order, meta types numbered per SPEC (NPDM=1, TITLE=5, BUILD_ID=7, SOURCE_DUMP=8). Updates get title ID base | 0x800. .listing files are dropped.
The output is written to <output>.partial (header last) and renamed when complete; ZIP CRCs are checked as entries are read.
"""
import argparse
import hashlib
import os
import struct
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ALIGN = 16
CHUNK = 8 * 1024 * 1024
SUPERBLOCK_SIZE = 0x80
TOC_HEAD_SIZE = 0x30
PACKAGE_SIZE, DIR_SIZE, FILE_SIZE = 0x40, 0x18, 0x50
RECORD_NPDM, RECORD_TITLE, RECORD_BUILD_ID, RECORD_SOURCE_DUMP = 0x0001, 0x0005, 0x0007, 0x0008
KIND_BASE, KIND_UPDATE, KIND_ADDON = 0, 1, 2
NONE = 0xFFFFFFFF


@dataclass
class Dir:
    name: str
    dirs: dict[str, "Dir"] = field(default_factory=dict)
    files: dict[str, zipfile.ZipInfo] = field(default_factory=dict)


@dataclass
class Package:
    root: Dir
    title_id: int
    version: int
    kind: int
    meta: bytes = b""


def fail(message: str) -> None:
    sys.exit(f"error: {message}")


def align(value: int) -> int:
    return value + (-value % ALIGN)


def build_tree(infos: list[zipfile.ZipInfo], prefix: str, root_name: str) -> Dir:
    root = Dir(root_name)
    for info in infos:
        if not info.filename.startswith(prefix) or info.filename == prefix:
            continue
        parts = info.filename[len(prefix):].rstrip("/").split("/")
        if parts[-1] == ".listing":
            continue
        node = root
        for part in parts[:-1]:
            node = node.dirs.setdefault(part, Dir(part))
        if info.is_dir():
            node.dirs.setdefault(parts[-1], Dir(parts[-1]))
        else:
            node.files[parts[-1]] = info
    return root


def npdm_program_id(npdm: bytes) -> int:
    if npdm[:4] != b"META":
        fail("main.npdm has no META magic")
    aci_offset = struct.unpack_from("<I", npdm, 0x70)[0]
    if npdm[aci_offset:aci_offset + 4] != b"ACI0":
        fail("main.npdm has no ACI0 section")
    return struct.unpack_from("<Q", npdm, aci_offset + 0x10)[0]


def meta_block(records: list[tuple[int, bytes]]) -> bytes:
    return b"".join(struct.pack("<HHI", record_type, 0, len(payload)) + payload for record_type, payload in sorted(records))


def exefs_records(archive: zipfile.ZipFile, root: Dir) -> tuple[int, list[tuple[int, bytes]]]:
    """(program ID, [NPDM, build ID]) from a package's exefs."""
    exefs = root.dirs.get("exefs")
    if exefs is None or "main.npdm" not in exefs.files:
        fail(f"package '{root.name}' has no exefs/main.npdm")
    npdm = archive.read(exefs.files["main.npdm"])
    records = [(RECORD_NPDM, npdm)]
    if "main" in exefs.files:
        with archive.open(exefs.files["main"]) as main:
            header = main.read(0x60)
        if header[:4] in (b"NSO0", b"NRO0"):
            records.append((RECORD_BUILD_ID, header[0x40:0x60]))
    return npdm_program_id(npdm), records


def discover(archive: zipfile.ZipFile, title: str) -> list[Package]:
    infos = archive.infolist()
    tops = {info.filename.split("/", 1)[0] for info in infos}
    if len(tops) != 1:
        fail(f"expected one top-level folder, found {sorted(tops)}")
    top = tops.pop()
    source = [(RECORD_SOURCE_DUMP, top.encode("utf-8"))]
    names = {info.filename for info in infos}
    packages = []
    base = build_tree(infos, f"{top}/base/", "base")
    base_id, records = exefs_records(archive, base)
    packages.append(Package(base, base_id, 0, KIND_BASE, meta_block(records + source + [(RECORD_TITLE, title.encode("utf-8"))])))
    versions = sorted({int(name.split("/")[2]) for name in names if name.startswith(f"{top}/updates/") and name.count("/") >= 3 and name.split("/")[2].isdigit()})
    for version in versions:
        root = build_tree(infos, f"{top}/updates/{version}/", str(version))
        program_id, records = exefs_records(archive, root)
        if program_id != base_id:
            fail(f"update {version} program ID {program_id:016X} != base {base_id:016X}")
        packages.append(Package(root, base_id | 0x800, version, KIND_UPDATE, meta_block(records + source)))
    addons = sorted({tuple(name.split("/")[2:4]) for name in names if name.startswith(f"{top}/dlc/") and name.count("/") >= 4})
    for index, title_id in addons:
        if not index.isdigit() or len(title_id) != 16:
            fail(f"unexpected dlc layout dlc/{index}/{title_id}/")
        packages.append(Package(build_tree(infos, f"{top}/dlc/{index}/{title_id}/", index), int(title_id, 16), 0, KIND_ADDON))
    unknown = {name.split("/")[1] for name in names if name.count("/") >= 1 and name.split("/")[1]} - {"base", "updates", "dlc", ".listing"}
    if unknown:
        fail(f"unexpected top-level entries {sorted(unknown)}")
    return packages


@dataclass
class Layout:
    dirs: list[Dir] = field(default_factory=list)
    files: list[tuple[str, zipfile.ZipInfo]] = field(default_factory=list)
    dir_children: list[list[tuple[str, int, int]]] = field(default_factory=list)  # per dir: (name, is_dir, index)


def number(node: Dir, layout: Layout) -> int:
    """Depth-first preorder numbering; children in bytewise name order."""
    dir_id = len(layout.dirs)
    layout.dirs.append(node)
    layout.dir_children.append([])
    entries = sorted([(name, True) for name in node.dirs] + [(name, False) for name in node.files], key=lambda entry: entry[0].encode("utf-8"))
    for name, is_dir in entries:
        if is_dir:
            layout.dir_children[dir_id].append((name, 1, number(node.dirs[name], layout)))
        else:
            layout.files.append((name, node.files[name]))
            layout.dir_children[dir_id].append((name, 0, len(layout.files) - 1))
    return dir_id


class StringPool:
    def __init__(self):
        self.data = bytearray()
        self.offsets: dict[str, int] = {}

    def add(self, name: str) -> tuple[int, int]:
        encoded = name.encode("utf-8")
        if name not in self.offsets:
            self.offsets[name] = len(self.data)
            self.data += encoded
        return self.offsets[name], len(encoded)


def build_toc(packages: list[Package], layout: Layout, roots: list[int], extents: list[tuple[int, int, bytes]], meta_offsets: list[int]) -> bytes:
    pool = StringPool()
    dir_count, file_count = len(layout.dirs), len(layout.files)
    children, dir_records = [], []
    for dir_id, node in enumerate(layout.dirs):
        name_offset, name_length = pool.add(node.name)
        dir_records.append(struct.pack("<IIIIQ", name_offset, name_length, len(children), len(layout.dir_children[dir_id]), 0))
        children += [index if is_dir else dir_count + index for _, is_dir, index in layout.dir_children[dir_id]]
    file_records = []
    for (name, info), (offset, size, digest) in zip(layout.files, extents):
        name_offset, name_length = pool.add(name)
        file_records.append(struct.pack("<IIQQQ32sBBH12x", name_offset, name_length, info.file_size, offset, size, digest, 0, 0, 0))
    package_records = []
    for package, root, meta_offset in zip(packages, roots, meta_offsets):
        root_dir = layout.dirs[root]
        exefs = next((index for name, is_dir, index in layout.dir_children[root] if is_dir and name == "exefs"), NONE)
        romfs = next((index for name, is_dir, index in layout.dir_children[root] if is_dir and name == "romfs"), NONE)
        assert root_dir is package.root
        package_records.append(struct.pack("<QIIIIBBHIQI20x", package.title_id, root, exefs, romfs, package.version, package.kind, 0, 0, 0, meta_offset if package.meta else 0, len(package.meta)))
    body = b"".join(package_records) + b"".join(dir_records) + b"".join(file_records) + struct.pack(f"<{len(children)}I", *children)
    string_pool_offset = TOC_HEAD_SIZE + len(body)
    toc = struct.pack("<4sIQQQQQ", b"TOC\x01", len(packages), dir_count, file_count, string_pool_offset, len(pool.data), 0) + body + bytes(pool.data)
    return toc + bytes(-len(toc) % ALIGN)


def copy_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo, out) -> bytes:
    digest = hashlib.sha256()
    with archive.open(info) as source:  # zipfile raises BadZipFile on a CRC mismatch at EOF
        while chunk := source.read(CHUNK):
            digest.update(chunk)
            out.write(chunk)
    return digest.digest()


def convert(zip_path: Path, output: Path, title: str) -> None:
    if output.exists():
        fail(f"output exists: {output}")
    partial = output.with_name(output.name + ".partial")
    with zipfile.ZipFile(zip_path) as archive:
        if any(info.flag_bits & 1 for info in archive.infolist()):
            fail("encrypted ZIP entries")
        if any(not info.filename.isascii() and not info.flag_bits & 0x800 for info in archive.infolist()):
            fail("non-ASCII names without the ZIP UTF-8 flag; names would be mis-decoded")
        packages = discover(archive, title)
        layout = Layout()
        roots = [number(package.root, layout) for package in packages]
        total = sum(info.file_size for _, info in layout.files)
        print(f"{len(packages)} packages ({', '.join(f'{p.kind}:{p.title_id:016X} v{p.version}' for p in packages)}), {len(layout.dirs)} dirs, {len(layout.files)} files, {total / 1e9:.2f} GB", flush=True)
        placeholder_toc = build_toc(packages, layout, roots, [(0, 0, bytes(32))] * len(layout.files), [0] * len(packages))
        blob_offset = align(SUPERBLOCK_SIZE + len(placeholder_toc))
        extents, done, started, next_report = [], 0, time.monotonic(), 1 << 30
        with partial.open("wb") as out:
            out.write(bytes(blob_offset))
            position = blob_offset
            for name, info in layout.files:
                if info.file_size == 0:
                    extents.append((0, 0, hashlib.sha256(b"").digest()))
                    continue
                padding = -position % ALIGN
                out.write(bytes(padding))
                position += padding
                extents.append((position, info.file_size, copy_entry(archive, info, out)))
                position += info.file_size
                done += info.file_size
                if done >= next_report:
                    rate = done / (time.monotonic() - started)
                    print(f"  {done / 1e9:.1f}/{total / 1e9:.1f} GB, {rate / 1e6:.0f} MB/s, ~{(total - done) / rate / 60:.0f} min left", flush=True)
                    next_report += 1 << 30
            meta_offsets = []
            for package in packages:
                meta_offsets.append(position)
                out.write(package.meta)
                position += len(package.meta)
            toc = build_toc(packages, layout, roots, extents, meta_offsets)
            assert len(toc) == len(placeholder_toc)
            uuid = hashlib.sha256(b"".join(struct.pack("<QIB", p.title_id, p.version, p.kind) for p in packages)).digest()[:16]
            superblock = struct.pack("<4sHHQQ32sQQII16s32s", b"NUP\x01", SUPERBLOCK_SIZE, 1, SUPERBLOCK_SIZE, len(toc), hashlib.sha256(toc).digest(), blob_offset, position, len(packages), 0, uuid, bytes(32))
            out.seek(0)
            out.write(superblock + toc)
            out.flush()
            os.fsync(out.fileno())
    partial.rename(output)
    print(f"done: {output} ({position} bytes) in {(time.monotonic() - started) / 60:.1f} min", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--title", required=True, help="default-language title stored in the base package's meta")
    args = parser.parse_args()
    convert(args.zip, args.output, args.title)


if __name__ == "__main__":
    main()
