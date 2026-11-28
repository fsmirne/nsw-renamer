import struct
from dataclasses import dataclass
from enum import IntEnum

from .errors import NswRenamerError

HEADER_SIZE = 0x20
CONTENT_RECORD_SIZE = 0x38
CONTENT_TYPE_CONTROL = 3


class MetaType(IntEnum):
    APPLICATION = 0x80
    PATCH = 0x81
    ADD_ON_CONTENT = 0x82


@dataclass(frozen=True)
class ContentMeta:
    title_id: int
    version: int
    type: MetaType
    application_id: int
    control_content_id: bytes | None  # NCA ID of this title's control NCA (holds control.nacp); add-ons have none


def parse_cnmt(data: bytes) -> ContentMeta:
    title_id, version, raw_type = struct.unpack_from("<QIB", data, 0)
    try:
        meta_type = MetaType(raw_type)
    except ValueError:
        raise NswRenamerError(f"unsupported content meta type {raw_type:#04x}") from None
    extended_header_size, content_count = struct.unpack_from("<HH", data, 0x0E)
    # Patch and add-on extended headers begin with the parent application ID.
    application_id = title_id if meta_type is MetaType.APPLICATION else struct.unpack_from("<Q", data, HEADER_SIZE)[0]
    return ContentMeta(title_id, version, meta_type, application_id, _control_content_id(data, HEADER_SIZE + extended_header_size, content_count))


def _control_content_id(data: bytes, records_offset: int, count: int) -> bytes | None:
    for index in range(count):
        record = records_offset + index * CONTENT_RECORD_SIZE
        if data[record + 0x36] == CONTENT_TYPE_CONTROL:
            return data[record + 0x20:record + 0x30]
    return None
