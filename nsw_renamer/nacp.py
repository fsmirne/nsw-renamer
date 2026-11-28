from .errors import NswRenamerError

LANGUAGE_COUNT = 16
LANGUAGE_ENTRY_SIZE = 0x300
NAME_SIZE = 0x200


def parse_nacp_name(data: bytes) -> str:
    """Return the first non-empty title name; language order starts with American English."""
    for language in range(LANGUAGE_COUNT):
        start = language * LANGUAGE_ENTRY_SIZE
        name = data[start:start + NAME_SIZE].split(b"\0", 1)[0].decode("utf-8", errors="replace").strip()
        if name:
            return name
    raise NswRenamerError("control.nacp contains no title name")
