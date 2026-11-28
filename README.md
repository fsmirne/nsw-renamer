# nsw-renamer

Renames Nintendo Switch `.nsp`/`.xci` and Switch 2 `.nup` files to a consistent format, reading the title ID, version and name from the file itself:

```
Name [TITLEID][vVERSION][CC].ext                 base games and updates
Game [DLC name][TITLEID][vVERSION][CC].ext       DLC
```

For example `Cavern Quest II [01000000C0DE2000][v0][US].nsp`. A package bundling a base game with its updates is named after the base game at the newest update's version.

## Requirements

- Python 3.10+
- For `.nsp`/`.xci`: your own `prod.keys` (and optionally `title.keys`), dumped from your own console. **No keys are included.** `.nup` files are unencrypted and need no keys.

```
pip install .
```

## Usage

```
nsw-renamer --update-titledb                     # once: download and cache titledb (names and regions)
nsw-renamer -n D:\Games\Switch                   # dry run: show the new names
nsw-renamer D:\Games\Switch --default-country US # rename
```

Inputs can be files, folders (non-recursive) or wildcard patterns. Useful options:

| Option | Purpose |
|---|---|
| `-n`, `--dry-run` | show new names without renaming |
| `--verify REPORT` | compare current names with the expected ones and write a report |
| `--default-country CC` | country code for titles titledb does not list |
| `--library FOLDER` | folder of already-renamed games; DLC take their game name from it (repeatable) |
| `--keys`, `--title-keys` | key files (default: `./prod.keys`, then `~/.switch/prod.keys`) |
| `--regions` | titledb regions in priority order (default `US.en,GB.en,JP.ja,KR.ko,HK.zh`) |

Names come from the game's control data (NACP); for `.nup` files without one, from the container's title record. Country codes and DLC names come from [titledb](https://github.com/blawar/titledb). Existing files are never overwritten.

## NUP tools

`tools/` has standalone scripts for the [NUP container](https://github.com/a55uka/nup) (SPEC v1):

- `zip_to_nup.py DUMP.zip OUT.nup --title "Name"`: convert a zipped dump folder (`base/`, `updates/<version>/`, `dlc/<index>/<title id>/`) into a `.nup`
- `nup_set_title.py FILE.nup "Name" --backup-dir DIR [--dry-run]`: fix a `.nup`'s title in place, with a backup (`--restore BACKUP.json` undoes it)
- `verify_nup.py FILE.nup`: full integrity check, including the SHA-256 of every file (zstd needs Python 3.14+)

## Tests

```
pip install .[test]
pytest
```

The tests build synthetic, throwaway-key encrypted packages; no real game data is needed.

## License

[MIT](LICENSE). Use only with games you own.
