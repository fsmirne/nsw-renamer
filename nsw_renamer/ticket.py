import struct
from dataclasses import dataclass

from .errors import NswRenamerError

# Signature type -> size of signature plus its alignment padding.
SIGNATURE_BLOCK_SIZES = {
    0x010000: 0x200 + 0x3C,  # RSA-4096 SHA-1
    0x010001: 0x100 + 0x3C,  # RSA-2048 SHA-1
    0x010002: 0x3C + 0x40,   # ECDSA SHA-1
    0x010003: 0x200 + 0x3C,  # RSA-4096 SHA-256
    0x010004: 0x100 + 0x3C,  # RSA-2048 SHA-256
    0x010005: 0x3C + 0x40,   # ECDSA SHA-256
}
TITLE_KEY_TYPE_COMMON = 0


@dataclass(frozen=True)
class Ticket:
    rights_id: bytes
    encrypted_title_key: bytes


def parse_ticket(data: bytes) -> Ticket:
    signature_type = struct.unpack_from("<I", data, 0)[0]
    if signature_type not in SIGNATURE_BLOCK_SIZES:
        raise NswRenamerError(f"unknown ticket signature type {signature_type:#x}")
    body = 4 + SIGNATURE_BLOCK_SIZES[signature_type]
    if data[body + 0x141] != TITLE_KEY_TYPE_COMMON:
        raise NswRenamerError("personalized tickets are not supported")
    return Ticket(rights_id=data[body + 0x160:body + 0x170], encrypted_title_key=data[body + 0x40:body + 0x50])
