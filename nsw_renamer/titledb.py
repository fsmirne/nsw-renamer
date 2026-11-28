import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .errors import NswRenamerError

BASE_URL = "https://raw.githubusercontent.com/blawar/titledb/master/"
REGION_PATTERN = re.compile(r"^[A-Z]{2}\.[a-z]{2}$")
DOWNLOAD_TIMEOUT_SECONDS = 120


class TitleDb:
    """Title ID -> name lookup over blawar/titledb region files, searched in priority order.

    Lookups only use cached indexes; update() downloads each region file (~90 MB) and reduces it to a small {TITLE_ID: name} index.
    """

    def __init__(self, cache_dir: Path, regions: list[str]):
        invalid = [region for region in regions if not REGION_PATTERN.match(region)]
        if invalid:
            raise NswRenamerError(f"invalid titledb region(s) {invalid}; expected e.g. US.en, JP.ja")
        self._cache_dir = cache_dir
        self.regions = regions
        self._indexes: dict[str, dict[str, str]] = {}

    def update(self) -> None:
        for region in self.regions:
            _build_index(region, self._index_path(region))
        self._indexes.clear()

    def missing_regions(self) -> list[str]:
        return [region for region in self.regions if not self._index_path(region).exists()]

    def lookup(self, title_id: int) -> tuple[str, str] | None:
        """Return (country code, name) from the first cached region listing the title, or None."""
        key = f"{title_id:016X}"
        for region in self.regions:
            name = self._index(region).get(key)
            if name is not None:
                return region.split(".")[0], name
        return None

    def _index_path(self, region: str) -> Path:
        return self._cache_dir / f"{region}.index.json"

    def _index(self, region: str) -> dict[str, str]:
        if region not in self._indexes:
            path = self._index_path(region)
            self._indexes[region] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return self._indexes[region]


def _build_index(region: str, path: Path) -> None:
    url = f"{BASE_URL}{region}.json"
    print(f"Downloading titledb {region} from {url} ...", file=sys.stderr, flush=True)
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response:
            entries = json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
        raise NswRenamerError(f"failed to download titledb region {region}: {e}") from e
    index: dict[str, str] = {}
    for entry in entries.values():
        if entry.get("id") and entry.get("name"):
            index.setdefault(entry["id"].upper(), entry["name"].strip())
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
