import argparse
import glob
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .cnmt import MetaType
from .errors import NswRenamerError
from .keys import Keys
from .library import load_library_names
from .naming import build_dlc_filename, build_filename, dlc_name_from_filename, dlc_name_without_game, has_cjk, strip_switch_2_edition
from .title import TitleInfo
from .title_info import SUPPORTED_EXTENSIONS, read_title_info
from .report import VerifyResult, format_report, summarize
from .titledb import TitleDb

DEFAULT_REGIONS = "US.en,GB.en,JP.ja,KR.ko,HK.zh"


@dataclass(frozen=True)
class Context:
    keys: Keys | None  # None without prod.keys; only .nsp/.xci need it
    titledb: TitleDb
    default_country: str | None
    library: dict[int, str]  # application ID -> game name, from --library folders


def default_cache_dir() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "nsw-renamer"


def find_default(filename: str) -> Path | None:
    """Look for a key file in the current directory, then in ~/.switch (the hactool convention)."""
    return next((path for path in (Path.cwd() / filename, Path.home() / ".switch" / filename) if path.is_file()), None)


def country_code(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z]{2}", value):
        raise argparse.ArgumentTypeError("expected a two-letter country code, e.g. US")
    return value.upper()


def expand_input(value: str) -> list[Path]:
    """A file, a folder (its .nsp/.xci/.nup files, not recursive) or a wildcard pattern. Existing paths win, so names containing [..] are not treated as patterns."""
    path = Path(value)
    if path.is_dir():
        matches = sorted(child for child in path.iterdir() if child.is_file() and child.suffix.lower() in SUPPORTED_EXTENSIONS)
    elif path.exists() or not glob.has_magic(value):
        return [path]
    else:
        matches = sorted(Path(match) for match in glob.glob(value) if Path(match).is_file())
    if not matches:
        raise NswRenamerError("no .nsp/.xci/.nup files found")
    return matches


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="nsw-renamer", description="Rename .nsp/.xci/.nup files to 'Name [TITLEID][vVERSION][CC].ext' (DLC: 'Game [DLC][TITLEID][vVERSION][CC].ext'). A package bundling a base game with its update is named after the base game at the update's version.")
    parser.add_argument("files", nargs="*", help=".nsp/.xci/.nup files, folders (non-recursive) or wildcard patterns such as D:\\Downloads\\*.nsp")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("-n", "--dry-run", action="store_true", help="show the new names without renaming")
    mode.add_argument("--verify", type=Path, metavar="REPORT", help="do not rename; compare current names with the expected ones and write matches, mismatches and errors to REPORT")
    parser.add_argument("--update-titledb", action="store_true", help="download the titledb region files (~90 MB each) and rebuild the local cache; renames never download")
    parser.add_argument("--default-country", type=country_code, help="country code for titles whose base game titledb does not list (base games/updates take their name from the file; DLC need a --library or titledb game name)")
    parser.add_argument("--library", type=Path, action="append", default=[], metavar="FOLDER", help="folder of base games/updates already renamed by this tool; DLC take their game name from it so they match (repeatable)")
    parser.add_argument("--keys", type=Path, default=find_default("prod.keys"), help="prod.keys, needed for .nsp/.xci (default: ./prod.keys, then ~/.switch/prod.keys)")
    parser.add_argument("--title-keys", type=Path, default=find_default("title.keys"), help="title.keys, used when an NSP has no ticket (default: ./title.keys, then ~/.switch/title.keys)")
    parser.add_argument("--regions", default=DEFAULT_REGIONS, help=f"titledb regions in priority order; the first listing the title gives the country code (default: {DEFAULT_REGIONS})")
    parser.add_argument("--cache-dir", type=Path, default=default_cache_dir(), help="where titledb indexes are cached (default: %(default)s)")
    args = parser.parse_args(argv)
    if not args.files and not args.update_titledb:
        parser.error("give .nsp/.xci/.nup files to rename and/or --update-titledb")
    return args


def not_found_error(titledb: TitleDb, title_id: int) -> NswRenamerError:
    return NswRenamerError(f"title {title_id:016X} not found in titledb regions {', '.join(titledb.regions)} (try --update-titledb, or --default-country for base games/updates)")


def require_title(titledb: TitleDb, title_id: int) -> tuple[str, str]:
    found = titledb.lookup(title_id)
    if found is None:
        raise not_found_error(titledb, title_id)
    return found


def target_filename(path: Path, ctx: Context) -> str:
    info = read_title_info(path, ctx.keys)
    if info.type is MetaType.ADD_ON_CONTENT:
        return dlc_target_filename(path, info, ctx)
    found = ctx.titledb.lookup(info.application_id)
    if found is not None:
        country, name = found[0], info.name or found[1]
    elif ctx.default_country is not None and info.name:
        country, name = ctx.default_country, info.name
    else:
        raise not_found_error(ctx.titledb, info.application_id)
    if info.type is MetaType.PATCH:
        name = strip_switch_2_edition(name)  # keep updates named like their base game
    return build_filename(name, info.title_id, info.version, country, path.suffix.lower())


def dlc_target_filename(path: Path, info: TitleInfo, ctx: Context) -> str:
    """'Game [DLC][ID][vN][CC]'. Game name: --library, else titledb. Country: the base game's, so all of a game's DLC agree.

    DLC name: titledb, unless it contains CJK text and the current filename yields a name without any; else the filename; else omitted ('Game [ID][vN][CC]').
    """
    extension = path.suffix.lower()
    base = ctx.titledb.lookup(info.application_id)
    dlc = ctx.titledb.lookup(info.title_id)
    game_name = ctx.library.get(info.application_id) or (base[1] if base else None)
    country = base[0] if base else dlc[0] if dlc else ctx.default_country
    if game_name is None or country is None:
        raise not_found_error(ctx.titledb, info.application_id)
    titledb_name = dlc_name_without_game(dlc[1], game_name, *([base[1]] if base else [])) if dlc else None
    filename_name = dlc_name_from_filename(path.stem, game_name)
    if titledb_name is not None and not (has_cjk(titledb_name) and filename_name is not None and not has_cjk(filename_name)):
        return build_dlc_filename(game_name, titledb_name, info.title_id, info.version, country, extension)
    if filename_name is None:
        print(f"note: {path.name}: DLC not in titledb and no name in the filename; DLC name omitted", file=sys.stderr)
        return build_filename(game_name, info.title_id, info.version, country, extension)
    print(f"note: {path.name}: DLC name '{filename_name}' taken from the filename ({'titledb name has CJK text' if titledb_name else 'not in titledb'})", file=sys.stderr)
    return build_dlc_filename(game_name, filename_name, info.title_id, info.version, country, extension)


def target_path(path: Path, ctx: Context) -> Path:
    if not path.is_file():
        raise NswRenamerError("not a file")
    return path.with_name(target_filename(path, ctx))


def verify(path: Path, ctx: Context) -> VerifyResult:
    try:
        return VerifyResult(path, expected=target_path(path, ctx).name)
    except (NswRenamerError, OSError) as e:
        return VerifyResult(path, error=str(e))


def rename(path: Path, ctx: Context, dry_run: bool) -> None:
    target = target_path(path, ctx)
    if target.name == path.name:
        print(f"unchanged: {path.name}")
        return
    if target.exists() and not target.samefile(path):
        raise NswRenamerError(f"target already exists, not overwriting: {target.name}")
    print(f"{path.name} -> {target.name}")
    if not dry_run:
        path.rename(target)


def collect_paths(values: list[str]) -> tuple[list[Path], list[tuple[str, str]]]:
    """Expand inputs into ordered, de-duplicated paths, plus (input, error) for inputs that matched nothing."""
    paths: dict[Path, None] = {}
    errors = []
    for value in values:
        try:
            paths.update(dict.fromkeys(expand_input(value)))
        except NswRenamerError as e:
            errors.append((value, str(e)))
    return list(paths), errors


def run_verify(report_path: Path, paths: list[Path], input_errors: list[tuple[str, str]], ctx: Context) -> int:
    results = [VerifyResult(Path(value), error=error) for value, error in input_errors] + [verify(path, ctx) for path in paths]
    try:
        report_path.write_text(format_report(results), encoding="utf-8")
    except OSError as e:
        print(f"error: cannot write report {report_path}: {e}", file=sys.stderr)
        return 2
    print(f"{summarize(results)}; report written to {report_path}")
    return 0 if all(result.matches for result in results) else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")  # redirected Windows output uses a legacy code page; never crash on a title name
    args = parse_args(argv)
    try:
        titledb = TitleDb(args.cache_dir, [region.strip() for region in args.regions.split(",")])
        if args.update_titledb:
            titledb.update()
        if not args.files:
            return 0
        keys = Keys.load(args.keys, args.title_keys) if args.keys else None
        ctx = Context(keys, titledb, args.default_country, load_library_names(args.library, SUPPORTED_EXTENSIONS))
    except NswRenamerError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    missing = titledb.missing_regions()
    if len(missing) == len(titledb.regions):
        print("error: no titledb regions are cached; run with --update-titledb first", file=sys.stderr)
        return 2
    if missing:
        print(f"warning: titledb regions not cached, skipping {', '.join(missing)} (run --update-titledb)", file=sys.stderr)
    paths, input_errors = collect_paths(args.files)
    if args.verify:
        return run_verify(args.verify, paths, input_errors, ctx)
    for value, error in input_errors:
        print(f"error: {value}: {error}", file=sys.stderr)
    failures = len(input_errors)
    for path in paths:
        try:
            rename(path, ctx, args.dry_run)
        except (NswRenamerError, OSError) as e:
            print(f"error: {path}: {e}", file=sys.stderr)
            failures += 1
    return 1 if failures else 0
