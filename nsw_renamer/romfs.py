import struct

from .errors import NswRenamerError
from .source import Slice

HEADER_SIZE = 0x50
FILE_ENTRY_SIZE = 0x20


def find_file(romfs: Slice, name: str) -> Slice:
    """Return the first file in the RomFS whose name matches (directory structure is not walked)."""
    fields = struct.unpack("<10Q", romfs.read(0, HEADER_SIZE))
    file_table_offset, file_table_size, data_offset = fields[7], fields[8], fields[9]
    table = romfs.read(file_table_offset, file_table_size)
    position = 0
    while position + FILE_ENTRY_SIZE <= len(table):
        _parent, _sibling, offset, size, _hash, name_size = struct.unpack_from("<IIQQII", table, position)
        entry_name = table[position + FILE_ENTRY_SIZE:position + FILE_ENTRY_SIZE + name_size].decode("utf-8", errors="replace")
        if entry_name == name:
            return Slice(romfs, data_offset + offset, size)
        position += FILE_ENTRY_SIZE + ((name_size + 3) & ~3)
    raise NswRenamerError(f"'{name}' not found in RomFS")
