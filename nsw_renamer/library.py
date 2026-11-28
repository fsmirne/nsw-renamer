from pathlib import Path

from .errors import NswRenamerError
from .naming import parse_renamed

BASE_SUFFIX = 0x000
PATCH_SUFFIX = 0x800


def load_library_names(folders: list[Path], extensions: tuple[str, ...]) -> dict[int, str]:
    """Game names (by application ID) from base games and updates already named in this tool's format; a base game's name wins over its update's."""
    names: dict[int, str] = {}
    for folder in folders:
        if not folder.is_dir():
            raise NswRenamerError(f"library folder not found: {folder}")
        for path in sorted(folder.iterdir()):
            parsed = parse_renamed(path.stem) if path.suffix.lower() in extensions else None
            if parsed is None or parsed[1] is not None:
                continue
            name, _, title_id = parsed
            if title_id & 0xFFF == BASE_SUFFIX:
                names[title_id] = name
            elif title_id & 0xFFF == PATCH_SUFFIX:
                names.setdefault(title_id & ~0xFFF, name)
    return names
