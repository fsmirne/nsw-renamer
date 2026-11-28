"""NUP, the unencrypted Switch 2 package container (https://github.com/a55uka/nup, SPEC.md v1). Only the package table and each package's meta records are read.

Meta record types follow the SPEC (NACP = 0x0002, title = 0x0005), which is what real files contain; the reference tool's enum numbers them from 0.
"""
import struct

from .cnmt import MetaType
from .errors import NswRenamerError
from .nacp import parse_nacp_name
from .source import FileSource
from .title import TitleInfo, select_primary

SUPERBLOCK = struct.Struct("<4sHHQQ32sQQII")  # magic, header_size, header_version, toc_offset, toc_size, toc_sha256, blob_offset, file_size, package_count, flags
TOC_HEAD = struct.Struct("<4sI")  # magic, package_count; the package records follow the 48-byte head
TOC_HEAD_SIZE = 0x30
PACKAGE = struct.Struct("<QIIIIBBHIQI20x")  # title_id, root/exefs/romfs dirs, version, kind, flags, reserved, reserved, meta_offset, meta_size
RECORD = struct.Struct("<HHI")  # type, reserved, size
RECORD_NACP = 0x0002
RECORD_TITLE_NAME = 0x0005
KINDS = {0: MetaType.APPLICATION, 1: MetaType.PATCH, 2: MetaType.ADD_ON_CONTENT}
PATCH_BIT = 0x800
ADD_ON_BASE_OFFSET = 0x1000


def read_nup_title_info(source: FileSource) -> TitleInfo:
    """Describe a .nup like an NSP: a base game bundled with updates is the base game at the newest update's version. The name comes from the named package's NACP, else its title record."""
    magic, header_size, _, toc_offset, _, _, _, file_size, package_count, _ = SUPERBLOCK.unpack(source.read(0, SUPERBLOCK.size))
    if magic != b"NUP\x01":
        raise NswRenamerError("not a NUP v1 file (bad magic)")
    if file_size != source.size:
        raise NswRenamerError(f"NUP header says {file_size} bytes but the file has {source.size} (truncated or still copying?)")
    toc_magic, toc_package_count = TOC_HEAD.unpack(source.read(toc_offset, TOC_HEAD.size))
    if toc_magic != b"TOC\x01" or toc_package_count != package_count or package_count == 0:
        raise NswRenamerError("NUP table of contents is malformed")
    packages = [_package(source, PACKAGE.unpack(source.read(toc_offset + TOC_HEAD_SIZE + index * PACKAGE.size, PACKAGE.size))) for index in range(package_count)]
    primary, version = select_primary(packages)
    return TitleInfo(primary.title_id, version, primary.type, primary.application_id, primary.name)


def _package(source: FileSource, record: tuple) -> TitleInfo:
    """Packers store an update under either its base game's ID or the update ID, so updates are normalized to base ID | 0x800."""
    title_id, _, _, _, version, kind, _, _, _, meta_offset, meta_size = record
    if kind not in KINDS:
        raise NswRenamerError(f"unsupported NUP package kind {kind}")
    meta_type = KINDS[kind]
    if meta_type is MetaType.APPLICATION:
        application_id = title_id
    elif meta_type is MetaType.PATCH:
        application_id = title_id & ~PATCH_BIT
        title_id = application_id | PATCH_BIT
    else:
        application_id = (title_id & ~0xFFF) - ADD_ON_BASE_OFFSET
    return TitleInfo(title_id, version, meta_type, application_id, _name(_records(source.read(meta_offset, meta_size)) if meta_size else {}))


def _records(block: bytes) -> dict[int, bytes]:
    if not any(block):
        raise NswRenamerError("NUP meta block is all zero bytes (incomplete copy or damaged file?)")
    records, position = {}, 0
    while position < len(block):
        if position + RECORD.size > len(block):
            raise NswRenamerError("NUP meta block ends inside a record header")
        record_type, _, size = RECORD.unpack_from(block, position)
        start = position + RECORD.size
        if start + size > len(block):
            raise NswRenamerError(f"NUP meta record {record_type:#06x} runs past the end of its block")
        records[record_type] = block[start:start + size]
        position = start + size
    return records


def _name(records: dict[int, bytes]) -> str | None:
    if RECORD_NACP in records:
        return parse_nacp_name(records[RECORD_NACP])
    if RECORD_TITLE_NAME in records:
        return records[RECORD_TITLE_NAME].decode("utf-8", errors="replace").strip() or None
    return None
