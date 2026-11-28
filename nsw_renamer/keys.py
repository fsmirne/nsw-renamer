from pathlib import Path

from .errors import NswRenamerError

KEY_AREA_KEY_NAMES = ("application", "ocean", "system")


def parse_key_file(path: Path) -> dict[str, bytes]:
    """Parse a 'name = hex' key file (prod.keys / title.keys format). Names are lowercased."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise NswRenamerError(f"cannot read key file {path}: {e}") from e
    values = {}
    for line_no, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith((";", "#")):
            continue
        name, separator, value = line.partition("=")
        try:
            if not separator:
                raise ValueError("missing '='")
            values[name.strip().lower()] = bytes.fromhex(value.strip())
        except ValueError as e:
            raise NswRenamerError(f"{path}:{line_no}: malformed key line ({e})") from e
    return values


class Keys:
    """Console keys (prod.keys) plus optional decrypted title keys (title.keys, keyed by rights ID)."""

    def __init__(self, prod_keys: dict[str, bytes], title_keys: dict[bytes, bytes]):
        self._prod_keys = prod_keys
        self._title_keys = title_keys

    @classmethod
    def load(cls, prod_keys_path: Path, title_keys_path: Path | None) -> "Keys":
        title_keys = {bytes.fromhex(name): key for name, key in parse_key_file(title_keys_path).items()} if title_keys_path else {}
        return cls(parse_key_file(prod_keys_path), title_keys)

    def _get(self, name: str) -> bytes:
        try:
            return self._prod_keys[name]
        except KeyError:
            raise NswRenamerError(f"key '{name}' is missing from prod.keys (dump keys from a newer firmware?)") from None

    @property
    def header_key(self) -> bytes:
        return self._get("header_key")

    def key_area_key(self, master_key_revision: int, key_area_index: int) -> bytes:
        if key_area_index >= len(KEY_AREA_KEY_NAMES):
            raise NswRenamerError(f"unknown key area encryption key index {key_area_index}")
        return self._get(f"key_area_key_{KEY_AREA_KEY_NAMES[key_area_index]}_{master_key_revision:02x}")

    def titlekek(self, master_key_revision: int) -> bytes:
        return self._get(f"titlekek_{master_key_revision:02x}")

    def title_key(self, rights_id: bytes) -> bytes | None:
        """Decrypted title key from title.keys, if present."""
        return self._title_keys.get(rights_id)
