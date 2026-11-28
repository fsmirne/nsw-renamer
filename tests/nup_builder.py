"""Builds synthetic .nup files (SPEC v1 layout, SPEC meta record numbering) holding only the package table and meta blocks."""
import hashlib
import struct
from dataclasses import dataclass

from tests.nsp_builder import build_nacp

RECORD_NPDM = 0x0001
RECORD_NACP = 0x0002
RECORD_TITLE_NAME = 0x0005


@dataclass(frozen=True)
class NupPackage:
    title_id: int
    version: int
    kind: int  # 0 base, 1 update, 2 add-on
    title: str | None = None
    nacp_name: str | None = None


def _meta_block(package: NupPackage) -> bytes:
    records = [(RECORD_NPDM, b"META")]
    if package.nacp_name is not None:
        records.append((RECORD_NACP, build_nacp(package.nacp_name)))
    if package.title is not None:
        records.append((RECORD_TITLE_NAME, package.title.encode("utf-8")))
    return b"".join(struct.pack("<HHI", record_type, 0, len(payload)) + payload for record_type, payload in records)


def build_nup(packages: list[NupPackage]) -> bytes:
    toc_size = 0x30 + len(packages) * 0x40
    blob_offset = 0x80 + toc_size + (-(0x80 + toc_size) % 16)
    blob = b"\xab" * 64
    blocks = [_meta_block(package) for package in packages]
    offsets = [blob_offset + len(blob) + sum(map(len, blocks[:index])) for index in range(len(blocks))]
    toc = struct.pack("<4sIQQQQQ", b"TOC\x01", len(packages), 0, 0, toc_size, 0, 0) + b"".join(struct.pack("<QIIIIBBHIQI20x", package.title_id, 0, 0xFFFFFFFF, 0xFFFFFFFF, package.version, package.kind, 0, 0, 0, offset, len(block)) for package, offset, block in zip(packages, offsets, blocks))
    file_size = offsets[-1] + len(blocks[-1])
    superblock = struct.pack("<4sHHQQ32sQQII16s32s", b"NUP\x01", 0x80, 1, 0x80, toc_size, hashlib.sha256(toc).digest(), blob_offset, file_size, len(packages), 0, b"\0" * 16, b"\0" * 32)
    return superblock + toc + b"\0" * (blob_offset - 0x80 - toc_size) + blob + b"".join(blocks)
