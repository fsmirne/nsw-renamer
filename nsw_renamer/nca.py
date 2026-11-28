import struct
from enum import IntEnum

from .crypto import ctr_decrypt, ecb_decrypt, xts_decrypt
from .errors import NswRenamerError
from .pfs0 import read_pfs0
from .source import Readable, Slice

HEADER_SIZE = 0xC00
MEDIA_UNIT = 0x200
NO_RIGHTS_ID = bytes(16)


class ContentType(IntEnum):
    PROGRAM = 0
    META = 1
    CONTROL = 2
    MANUAL = 3
    DATA = 4
    PUBLIC_DATA = 5


class FsType(IntEnum):
    ROMFS = 0
    PFS0 = 1


class HashType(IntEnum):
    HIERARCHICAL_SHA256 = 2
    HIERARCHICAL_INTEGRITY = 3


class EncryptionType(IntEnum):
    NONE = 1
    CTR = 3


class Nca:
    """An NCA3 content archive. Only the header is decrypted on construction."""

    def __init__(self, source: Readable, header_key: bytes):
        header = xts_decrypt(header_key, source.read(0, HEADER_SIZE), MEDIA_UNIT)
        magic = header[0x200:0x204]
        if magic != b"NCA3":
            raise NswRenamerError(f"unsupported or undecryptable NCA (magic {magic!r}); wrong header_key or pre-NCA3 format")
        self._source = source
        self._header = header
        self.content_type = header[0x205]
        self.key_area_index = header[0x207]
        self.master_key_revision = max(max(header[0x206], header[0x220]) - 1, 0)
        self.rights_id = header[0x230:0x240]

    @property
    def uses_title_key(self) -> bool:
        return self.rights_id != NO_RIGHTS_ID

    def decrypt_key_area(self, key_area_key: bytes) -> list[bytes]:
        key_area = ecb_decrypt(key_area_key, self._header[0x300:0x340])
        return [key_area[i:i + 0x10] for i in range(0, 0x40, 0x10)]

    def section(self, index: int, key: bytes) -> "NcaSection":
        start, end = struct.unpack_from("<II", self._header, 0x240 + index * 0x10)
        if end <= start:
            raise NswRenamerError(f"NCA has no section {index}")
        fs_header = self._header[0x400 + index * 0x200:0x600 + index * 0x200]
        return NcaSection(self._source, start * MEDIA_UNIT, (end - start) * MEDIA_UNIT, fs_header, key)


class NcaSection:
    """A decrypted view of one NCA file-system section; offsets are relative to the section start."""

    def __init__(self, source: Readable, offset: int, size: int, fs_header: bytes, key: bytes):
        self._source = source
        self._offset = offset
        self.size = size
        self._fs_header = fs_header
        self._key = key
        self.fs_type = fs_header[0x02]
        self._hash_type = fs_header[0x03]
        self._encryption = fs_header[0x04]
        if self._encryption not in (EncryptionType.NONE, EncryptionType.CTR):
            raise NswRenamerError(f"unsupported NCA section encryption type {self._encryption}")
        self._counter_high = fs_header[0x140:0x148][::-1]

    def read(self, offset: int, size: int) -> bytes:
        if offset < 0 or size < 0 or offset + size > self.size:
            raise NswRenamerError(f"read of {size:#x} bytes at {offset:#x} is outside an NCA section of {self.size:#x} bytes")
        absolute = self._offset + offset
        if self._encryption == EncryptionType.NONE:
            return self._source.read(absolute, size)
        aligned_start = absolute & ~0xF
        aligned_end = (absolute + size + 0xF) & ~0xF
        counter = self._counter_high + (aligned_start >> 4).to_bytes(8, "big")
        plain = ctr_decrypt(self._key, counter, self._source.read(aligned_start, aligned_end - aligned_start))
        skip = absolute - aligned_start
        return plain[skip:skip + size]

    def pfs0(self) -> dict[str, Slice]:
        self._require(FsType.PFS0, HashType.HIERARCHICAL_SHA256)
        offset, size = struct.unpack_from("<QQ", self._fs_header, 0x40)
        return read_pfs0(Slice(self, offset, size))

    def romfs(self) -> Slice:
        self._require(FsType.ROMFS, HashType.HIERARCHICAL_INTEGRITY)
        offset, size = struct.unpack_from("<QQ", self._fs_header, 0x90)  # IVFC level 6 (the actual data)
        return Slice(self, offset, size)

    def _require(self, fs_type: FsType, hash_type: HashType) -> None:
        if self.fs_type != fs_type or self._hash_type != hash_type:
            raise NswRenamerError(f"NCA section is fs type {self.fs_type}/hash type {self._hash_type}, expected {fs_type.name}/{hash_type.name}")
