"""Fully verify a NUP v1 file: superblock, TOC hash, UUID, tree structure, and the SHA-256 of every file (raw, zstd via Python 3.14+ compression.zstd, and LZ4/LZ4B via lz4)."""
import argparse
import hashlib
import struct
import time

CHUNK = 8 * 1024 * 1024
CODEC_RAW, CODEC_ZSTD, CODEC_LZ4 = 0, 1, 2
LZ4B_MAGIC = b"LZ4B"
LZ4F_MAGIC = b"\x04\x22\x4d\x18"


def _lz4b_digest(f, offset: int, stored: int, expected_size: int) -> tuple[bytes, int]:
    import lz4.block

    assert stored >= 16, "LZ4B header truncated"
    f.seek(offset)
    magic, bshift, bcnt, flags = struct.unpack("<4sIII", f.read(16))
    assert magic == LZ4B_MAGIC and flags == 0 and 1 <= bshift <= 24, f"bad LZ4B header ({magic!r}, shift={bshift}, flags={flags})"
    bsize = 1 << bshift
    assert bcnt == (expected_size + bsize - 1) // bsize, f"LZ4B block count {bcnt} != expected {(expected_size + bsize - 1) // bsize}"
    table_end = 16 + (bcnt + 1) * 8
    assert table_end <= stored, "LZ4B offset table truncated"
    offs = struct.unpack(f"<{bcnt + 1}Q", f.read((bcnt + 1) * 8))
    assert offs[0] == table_end and offs[-1] == stored, "LZ4B offset table bounds"
    digest, length = hashlib.sha256(), 0
    for b in range(bcnt):
        csz = offs[b + 1] - offs[b]
        usz = bsize if b < bcnt - 1 else (expected_size - b * bsize)
        assert 0 < csz <= usz, f"LZ4B block {b}: bad compressed size {csz} (uncompressed {usz})"
        raw = f.read(csz)
        assert len(raw) == csz, "short read"
        data = raw if csz == usz else lz4.block.decompress(raw, uncompressed_size=usz)
        assert len(data) == usz, f"LZ4B block {b}: decompressed to {len(data)}, expected {usz}"
        digest.update(data)
        length += len(data)
    return digest.digest(), length


def file_digest(f, offset: int, stored: int, codec: int, expected_size: int) -> tuple[bytes, int]:
    """SHA-256 and length of a file's uncompressed content."""
    if codec == CODEC_LZ4:
        f.seek(offset)
        magic = f.read(4)
        if magic == LZ4B_MAGIC:
            return _lz4b_digest(f, offset, stored, expected_size)
        if magic != LZ4F_MAGIC:
            raise AssertionError(f"unknown LZ4 magic {magic!r}")
        import lz4.frame
        decompressor = lz4.frame.LZ4FrameDecompressor()
    elif codec == CODEC_ZSTD:
        from compression.zstd import ZstdDecompressor  # Python 3.14+
        decompressor = ZstdDecompressor()
    elif codec == CODEC_RAW:
        decompressor = None
    else:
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
    assert decompressor is None or decompressor.eof, "compressed frame incomplete"
    return digest.digest(), length


def main(path: str) -> None:
    with open(path, "rb", buffering=CHUNK) as f:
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
        expected_uuid = hashlib.sha256(b"".join(struct.pack("<QIB", p[0], p[4], p[5]) for p in packages)).digest()[:16]
        if expected_uuid != uuid:
            print(f"note: non-standard UUID {uuid.hex()} (deterministic formula gives {expected_uuid.hex()})", flush=True)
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
        codec_names = {CODEC_RAW: "raw", CODEC_ZSTD: "zstd", CODEC_LZ4: "lz4"}
        codec_counts: dict[int, int] = {}
        for _, _, _, _, _, _, codec, _, _ in files:
            codec_counts[codec] = codec_counts.get(codec, 0) + 1
        codecs_summary = ", ".join(f"{codec_names.get(c, f'codec={c}')}: {n}" for c, n in sorted(codec_counts.items()))
        print(f"structure OK: {pc} packages, {dc} dirs, {fc} files ({codecs_summary}); hashing extents...", flush=True)
        started, done = time.monotonic(), 0
        for index, (_, _, file_size_, offset, stored, digest, codec, _, _) in enumerate(files):
            assert (stored == 0 or offset % 16 == 0) and offset + stored <= size and (codec != CODEC_RAW or stored == file_size_), f"file {index}: extent"
            actual, length = file_digest(f, offset, stored, codec, file_size_) if stored else (hashlib.sha256(b"").digest(), 0)
            assert length == file_size_, f"file {index}: decompressed to {length} bytes, expected {file_size_}"
            assert actual == digest, f"file {index}: SHA-256 mismatch"
            done += file_size_
        print(f"all {fc} files match their SHA-256 ({done / 1e9:.2f} GB uncompressed, {(time.monotonic() - started) / 60:.1f} min)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file")
    main(parser.parse_args().file)
