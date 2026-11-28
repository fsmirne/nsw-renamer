import struct

from .errors import NswRenamerError
from .pfs0 import read_hfs0
from .source import FileSource, Readable, Slice

HEADER_MAGIC_OFFSET = 0x100
KEY_AREA_PREFIX_SIZE = 0x1000  # some dumpers prepend the card's initial data / key area


def read_xci_secure_partition(source: FileSource) -> dict[str, Slice]:
    """Return the files (NCAs) of an XCI's secure partition, which holds the game's content."""
    base = _header_base(source)
    # 0x138 holds only the root HFS0 *header* size; the partition itself extends to the end of the image.
    root_offset = base + struct.unpack_from("<Q", source.read(base + 0x130, 8))[0]
    if root_offset >= source.size:
        raise NswRenamerError("XCI root partition offset is beyond the end of the file (truncated file?)")
    partitions = read_hfs0(Slice(source, root_offset, source.size - root_offset))
    if "secure" not in partitions:
        raise NswRenamerError(f"XCI has no secure partition (partitions: {', '.join(partitions)})")
    return read_hfs0(partitions["secure"])


def _header_base(source: Readable) -> int:
    for base in (0, KEY_AREA_PREFIX_SIZE):
        if source.read(base + HEADER_MAGIC_OFFSET, 4) == b"HEAD":
            return base
    raise NswRenamerError("not an XCI (no HEAD magic)")
