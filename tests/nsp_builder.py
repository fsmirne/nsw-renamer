"""Builds synthetic, correctly encrypted NSPs with throwaway keys so the reader can be tested without real dumps."""
import os
import struct
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MEDIA_UNIT = 0x200
HEADER_SIZE = 0xC00
KEY_GENERATION = 0x0B  # master key revision 0x0A


@dataclass
class FakeKeys:
    header_key: bytes = field(default_factory=lambda: os.urandom(32))
    key_area_key: bytes = field(default_factory=lambda: os.urandom(16))
    titlekek: bytes = field(default_factory=lambda: os.urandom(16))

    def prod_keys_text(self) -> str:
        revision = KEY_GENERATION - 1
        return f"header_key = {self.header_key.hex()}\nkey_area_key_application_{revision:02x} = {self.key_area_key.hex()}\ntitlekek_{revision:02x} = {self.titlekek.hex()}\n"


def _ecb_encrypt(key: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def _ctr_crypt(key: bytes, counter: bytes, data: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.CTR(counter)).encryptor()
    return encryptor.update(data) + encryptor.finalize()


def _xts_encrypt(key: bytes, data: bytes) -> bytes:
    out = bytearray()
    for sector, start in enumerate(range(0, len(data), MEDIA_UNIT)):
        encryptor = Cipher(algorithms.AES(key), modes.XTS(sector.to_bytes(16, "big"))).encryptor()
        out += encryptor.update(data[start:start + MEDIA_UNIT]) + encryptor.finalize()
    return bytes(out)


def _pad(data: bytes, alignment: int) -> bytes:
    return data + bytes(-len(data) % alignment)


def _build_partition(magic: bytes, files: list[tuple[str, bytes]], entry_size: int) -> bytes:
    string_table = b""
    name_offsets = []
    for name, _ in files:
        name_offsets.append(len(string_table))
        string_table += name.encode() + b"\0"
    string_table = _pad(string_table, 0x20)
    entries = b""
    data = b""
    for (_, content), name_offset in zip(files, name_offsets):
        entries += _pad(struct.pack("<QQI", len(data), len(content), name_offset), entry_size)
        data += content
    return struct.pack("<4sIII", magic, len(files), len(string_table), 0) + entries + string_table + data


def build_pfs0(files: list[tuple[str, bytes]]) -> bytes:
    return _build_partition(b"PFS0", files, 0x18)


def build_hfs0(files: list[tuple[str, bytes]]) -> bytes:
    return _build_partition(b"HFS0", files, 0x40)


def build_romfs(name: str, content: bytes) -> bytes:
    encoded = name.encode()
    file_entry = struct.pack("<IIQQII", 0, 0xFFFFFFFF, 0, len(content), 0xFFFFFFFF, len(encoded)) + _pad(encoded, 4)
    file_table_offset = 0x50
    data_offset = len(_pad(bytes(file_table_offset + len(file_entry)), 0x10))
    header = struct.pack("<10Q", 0x50, 0, 0, 0, 0, 0, 0, file_table_offset, len(file_entry), data_offset)
    return _pad(header + file_entry, 0x10) + content


def build_nacp(name: str, language: int = 0) -> bytes:
    nacp = bytearray(0x4000)
    encoded = name.encode()
    nacp[language * 0x300:language * 0x300 + len(encoded)] = encoded
    return bytes(nacp)


def build_cnmt(title_id: int, version: int, meta_type: int, application_id: int, control_id: bytes | None) -> bytes:
    extended_header = struct.pack("<QII", application_id if meta_type != 0x80 else title_id | 0x800, 0, 0)
    records = bytes(0x20) + control_id + bytes(6) + bytes([3, 0]) if control_id else b""
    return struct.pack("<QIBBHHHB3xI4x", title_id, version, meta_type, 0, len(extended_header), 1 if control_id else 0, 0, 0, 0) + extended_header + records


def build_ticket(rights_id: bytes, encrypted_title_key: bytes) -> bytes:
    body = bytearray(0x180)
    body[0x40:0x50] = encrypted_title_key
    body[0x140] = 2
    body[0x141] = 0  # common ticket
    body[0x160:0x170] = rights_id
    return struct.pack("<I", 0x010004) + bytes(0x100 + 0x3C) + bytes(body)


def build_nca(keys: FakeKeys, content_type: int, fs_type: int, payload: bytes, rights_id: bytes | None = None, title_key: bytes | None = None) -> bytes:
    """One CTR-encrypted section whose payload (PFS0 or RomFS) sits after a fake hash region, as in real NCAs."""
    content_key = title_key if rights_id else os.urandom(16)
    payload_offset = 0x200
    section_plain = _pad(bytes(payload_offset) + payload, MEDIA_UNIT)
    section_offset = HEADER_SIZE
    counter_high_le = os.urandom(8)

    fs_header = bytearray(0x200)
    fs_header[0:5] = struct.pack("<HBBB", 2, fs_type, 2 if fs_type == 1 else 3, 3)
    if fs_type == 1:
        struct.pack_into("<QQ", fs_header, 0x40, payload_offset, len(payload))
    else:
        fs_header[0x08:0x0C] = b"IVFC"
        struct.pack_into("<QQ", fs_header, 0x90, payload_offset, len(payload))
    fs_header[0x140:0x148] = counter_high_le

    header = bytearray(HEADER_SIZE)
    header[0x200:0x204] = b"NCA3"
    header[0x205] = content_type
    header[0x206] = 2
    header[0x207] = 0
    struct.pack_into("<Q", header, 0x208, section_offset + len(section_plain))
    header[0x220] = KEY_GENERATION
    if rights_id:
        header[0x230:0x240] = rights_id
    else:
        key_area = bytes(0x20) + content_key + bytes(0x10)
        header[0x300:0x340] = _ecb_encrypt(keys.key_area_key, key_area)
    struct.pack_into("<II", header, 0x240, section_offset // MEDIA_UNIT, (section_offset + len(section_plain)) // MEDIA_UNIT)
    header[0x400:0x600] = fs_header

    counter = counter_high_le[::-1] + (section_offset >> 4).to_bytes(8, "big")
    return _xts_encrypt(keys.header_key, bytes(header)) + _ctr_crypt(content_key, counter, section_plain)


def build_title_files(keys: FakeKeys, title_id: int, version: int, meta_type: int, application_id: int, nacp_name: str | None, use_title_key: bool = True) -> tuple[list[tuple[str, bytes]], bytes, bytes]:
    """Meta NCA + control NCA (if nacp_name) for one title. Returns (files, rights_id, decrypted title_key); title-key crypto is used for the control NCA when use_title_key."""
    rights_id = title_id.to_bytes(8, "big") + bytes(7) + bytes([KEY_GENERATION])
    title_key = os.urandom(16)
    control_id = bytes.fromhex(f"{title_id:016x}" + "c" * 16) if nacp_name is not None else None
    type_name = {0x80: "Application", 0x81: "Patch", 0x82: "AddOnContent"}[meta_type]
    cnmt = build_cnmt(title_id, version, meta_type, application_id, control_id)
    files = [(f"{title_id:016x}{'a' * 16}.cnmt.nca", build_nca(keys, 1, 1, build_pfs0([(f"{type_name}_{title_id:016x}.cnmt", cnmt)])))]
    if control_id:
        control = build_romfs("control.nacp", build_nacp(nacp_name))
        files.append((f"{control_id.hex()}.nca", build_nca(keys, 2, 0, control, rights_id, title_key) if use_title_key else build_nca(keys, 2, 0, control)))
    return files, rights_id, title_key


def build_nsp(keys: FakeKeys, title_id: int, version: int, meta_type: int, application_id: int, nacp_name: str | None, include_ticket: bool = True) -> tuple[bytes, bytes, bytes]:
    """Returns (nsp bytes, rights_id, decrypted title_key)."""
    files, rights_id, title_key = build_title_files(keys, title_id, version, meta_type, application_id, nacp_name)
    if include_ticket and nacp_name is not None:
        files.append((f"{rights_id.hex()}.tik", build_ticket(rights_id, _ecb_encrypt(keys.titlekek, title_key))))
    return build_pfs0(files), rights_id, title_key


def build_xci(keys: FakeKeys, titles: list[dict], key_area_prefix: bool = False) -> bytes:
    """Cartridge image whose secure partition holds the given titles (kwargs for build_title_files); card NCAs never use title keys."""
    secure_files = [file for title in titles for file in build_title_files(keys, use_title_key=False, **title)[0]]
    root = build_hfs0([("update", build_hfs0([])), ("normal", build_hfs0([])), ("secure", build_hfs0(secure_files))])
    header = bytearray(0x200)
    header[0x100:0x104] = b"HEAD"
    struct.pack_into("<QQ", header, 0x130, len(header), 0x200)  # real images store only the root HFS0 header size here
    return (bytes(0x1000) if key_area_prefix else b"") + bytes(header) + root
