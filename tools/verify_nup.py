"""Fully verify a NUP v1 file: superblock, TOC hash, UUID, tree structure, and the SHA-256 of every file (raw extents, and zstd extents via Python 3.14+ compression.zstd)."""
import argparse
import hashlib
import struct
import time

CHUNK = 8 * 1024 * 1024
CODEC_RAW, CODEC_ZSTD = 0, 1


def file_digest(f, offset: int, stored: int, codec: int) -> tuple[bytes, int]:
    """SHA-256 and length of a file's uncompressed content."""
    decompressor = None
    if codec == CODEC_ZSTD:
        from compression.zstd import ZstdDecompressor  # Python 3.14+
        decompressor = ZstdDecompressor()
    elif codec != CODEC_RAW:
        raise AssertionError(f"unknown codec {codec}")
    digest, length, remaining = hashlib.sha256(), 0, stored
    f.seek(offset)
    while remaining:
        chunk = f.read(min(CHUNK, remaining))
        assert chunk, "short read"
        remaining -= len(chunk)
        data = decompressor.decompress(chunk) if decompressor else chunk
        digest.update(data)
        length += len(data)
    assert decompressor is None or decompressor.eof, "zstd frame incomplete"
    return digest.digest(), length


def main(path: str) -> None:
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(0)
        magic, header_size, _, toc_offset, toc_size, toc_sha, blob_offset, file_size, package_count, flags, uuid, _ = struct.unpack("<4sHHQQ32sQQII16s32s", f.read(0x80))
        assert magic == b"NUP\x01" and header_size == 0x80 and toc_offset == 0x80 and flags == 0, "superblock"
        assert file_size == size, f"file_size {file_size} != {size}"
        assert blob_offset % 16 == 0 and blob_offset >= toc_offset + toc_size, "blob_offset"
        toc = f.read(toc_size)
        assert hashlib.sha256(toc).digest() == toc_sha, "TOC hash"
        toc_magic, pc, dc, fc, spo, sps, _ = struct.unpack_from("<4sIQQQQQ", toc, 0)
        assert toc_magic == b"TOC\x01" and pc == package_count, "TOC head"
        packages = [struct.unpack_from("<QIIIIBBHIQI20x", toc, 0x30 + i * 0x40) for i in range(pc)]
        dirs_at = 0x30 + pc * 0x40
        files_at = dirs_at + dc * 0x18
        children_at = files_at + fc * 0x50
        children = struct.unpack_from(f"<{(spo - children_at) // 4}I", toc, children_at)
        pool = toc[spo:spo + sps]
        dirs = [struct.unpack_from("<IIIIQ", toc, dirs_at + i * 0x18) for i in range(dc)]
        files = [struct.unpack_from("<IIQQQ32sBBH12x", toc, files_at + i * 0x50) for i in range(fc)]
        assert hashlib.sha256(b"".join(struct.pack("<QIB", p[0], p[4], p[5]) for p in packages)).digest()[:16] == uuid, "uuid"
        seen = [0] * (dc + fc)
        for name_offset, name_length, first, count, _ in dirs:
            names = [pool[(dirs[c] if c < dc else files[c - dc])[0]:][:(dirs[c] if c < dc else files[c - dc])[1]] for c in children[first:first + count]]
            assert names == sorted(names) and len(set(names)) == len(names), "children order/uniqueness"
            for c in children[first:first + count]:
                seen[c] += 1
        roots = {p[1] for p in packages}
        assert all(seen[i] == (0 if i in roots else 1) for i in range(dc + fc)), "every node has exactly one parent (roots none)"
        for p in packages:
            assert p[10] == 0 or p[9] + p[10] <= size, "meta bounds"
        print(f"structure OK: {pc} packages, {dc} dirs, {fc} files; hashing extents...", flush=True)
        started, done = time.monotonic(), 0
        for index, (_, _, file_size_, offset, stored, digest, codec, _, _) in enumerate(files):
            assert (stored == 0 or offset % 16 == 0) and offset + stored <= size and (codec != CODEC_RAW or stored == file_size_), f"file {index}: extent"
            actual, length = file_digest(f, offset, stored, codec) if stored else (hashlib.sha256(b"").digest(), 0)
            assert length == file_size_, f"file {index}: decompressed to {length} bytes, expected {file_size_}"
            assert actual == digest, f"file {index}: SHA-256 mismatch"
            done += file_size_
        print(f"all {fc} files match their SHA-256 ({done / 1e9:.2f} GB uncompressed, {(time.monotonic() - started) / 60:.1f} min)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    main(parser.parse_args().file)
