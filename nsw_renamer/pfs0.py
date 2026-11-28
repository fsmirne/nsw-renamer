import struct

from .errors import NswRenamerError
from .source import Readable, Slice

HEADER_SIZE = 0x10
PFS0_ENTRY_SIZE = 0x18
HFS0_ENTRY_SIZE = 0x40  # adds a hashed-region size and SHA-256 per entry; offset/size/name layout is the same


def read_pfs0(source: Readable) -> dict[str, Slice]:
    """Parse a PFS0 container (NSP, NCA ExeFS/meta sections) and return its files by name."""
    return _read_partition(source, b"PFS0", PFS0_ENTRY_SIZE)


def read_hfs0(source: Readable) -> dict[str, Slice]:
    """Parse an HFS0 container (XCI partitions) and return its files by name."""
    return _read_partition(source, b"HFS0", HFS0_ENTRY_SIZE)


def _read_partition(source: Readable, expected_magic: bytes, entry_size: int) -> dict[str, Slice]:
    magic, count, string_table_size, _ = struct.unpack("<4sIII", source.read(0, HEADER_SIZE))
    if magic != expected_magic:
        raise NswRenamerError(f"not a {expected_magic.decode()} container (magic {magic!r})")
    entries = source.read(HEADER_SIZE, count * entry_size)
    string_table = source.read(HEADER_SIZE + count * entry_size, string_table_size)
    data_start = HEADER_SIZE + count * entry_size + string_table_size
    files = {}
    for index in range(count):
        offset, size, name_offset = struct.unpack_from("<QQI", entries, index * entry_size)
        name_end = string_table.find(b"\0", name_offset)
        name = string_table[name_offset:name_end if name_end >= 0 else None].decode("utf-8")
        files[name] = Slice(source, data_start + offset, size)
    return files
