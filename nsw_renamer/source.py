import os
from typing import BinaryIO, Protocol

from .errors import NswRenamerError


class Readable(Protocol):
    def read(self, offset: int, size: int) -> bytes: ...


class FileSource:
    """Random-access reads from an open binary file."""

    def __init__(self, file: BinaryIO):
        self._file = file
        self.size = os.fstat(file.fileno()).st_size

    def read(self, offset: int, size: int) -> bytes:
        self._file.seek(offset)
        data = self._file.read(size)
        if len(data) != size:
            raise NswRenamerError("unexpected end of file (truncated file?)")
        return data


class Slice:
    """A bounded window into another readable source."""

    def __init__(self, source: Readable, offset: int, size: int):
        self._source = source
        self._offset = offset
        self.size = size

    def read(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset + size > self.size:
            raise NswRenamerError(f"read of {size:#x} bytes at {offset:#x} is outside a region of {self.size:#x} bytes")
        return self._source.read(self._offset + offset, size)

    def read_all(self) -> bytes:
        return self.read(0, self.size)
