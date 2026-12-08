import json
from pathlib import Path

import pytest

from nsw_renamer.cli import main
from tests.nsp_builder import FakeKeys, build_nsp
from tests.nup_builder import NupPackage, build_nup

BASE_ID = 0x04000000C0DEA000
UPDATE_ID = BASE_ID | 0x800
DLC_ID = BASE_ID + 0x1001


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    """No prod.keys anywhere: .nup files must not need them."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "US.en.index.json").write_text(json.dumps({}))
    return tmp_path, cache


def run(cache: Path, *paths: Path, extra: tuple[str, ...] = ("--default-country", "US")) -> int:
    return main([*map(str, paths), "--regions", "US.en", "--cache-dir", str(cache), *extra])


def write_nup(tmp_path: Path, name: str, *packages: NupPackage) -> Path:
    path = tmp_path / name
    path.write_bytes(build_nup(list(packages)))
    return path


def test_base_game_uses_title_record_without_keys(env):
    tmp_path, cache = env
    path = write_nup(tmp_path, "Sky Patrol Switch2.nup", NupPackage(BASE_ID, 0, 0, title="Sky Patrol"))
    assert run(cache, path) == 0
    assert (tmp_path / "Sky Patrol [04000000C0DEA000][v0][US].nup").is_file()


def test_nacp_name_wins_over_title_record(env):
    tmp_path, cache = env
    path = write_nup(tmp_path, "game.nup", NupPackage(BASE_ID, 0, 0, title="typed by the packer", nacp_name="Game™: Subtitle"))
    assert run(cache, path) == 0
    assert (tmp_path / "Game Subtitle [04000000C0DEA000][v0][US].nup").is_file()


@pytest.mark.parametrize("update_id", [BASE_ID, UPDATE_ID])  # packers store an update under either ID
def test_bundled_update_gives_version(env, update_id):
    tmp_path, cache = env
    path = write_nup(tmp_path, "game.nup", NupPackage(BASE_ID, 0, 0, title="Sky Patrol"), NupPackage(update_id, 131072, 1))
    assert run(cache, path) == 0
    assert (tmp_path / "Sky Patrol [04000000C0DEA000][v131072][US].nup").is_file()


def test_bundled_add_on_is_ignored(env):
    tmp_path, cache = env
    path = write_nup(tmp_path, "game.nup", NupPackage(BASE_ID, 65536, 0, title="Game"), NupPackage(UPDATE_ID, 327680, 1), NupPackage(DLC_ID, 0, 2))
    assert run(cache, path) == 0
    assert (tmp_path / "Game [04000000C0DEA000][v327680][US].nup").is_file()


def test_switch2_edition_bundled_with_base_picks_edition(env):
    tmp_path, cache = env
    edition_id = BASE_ID | 1
    path = write_nup(
        tmp_path,
        "game.nup",
        NupPackage(edition_id, 262144, 0, nacp_name="Game – Nintendo Switch 2 Edition"),
        NupPackage(BASE_ID, 0, 0),
        NupPackage(DLC_ID, 0, 2),
    )
    assert run(cache, path) == 0
    assert (tmp_path / "Game - Nintendo Switch 2 Edition [04000000C0DEA001][v262144][US].nup").is_file()


def test_unrelated_two_base_games_still_fail(env, capsys):
    tmp_path, cache = env
    path = write_nup(
        tmp_path,
        "combo.nup",
        NupPackage(BASE_ID, 0, 0, title="Game A"),
        NupPackage(BASE_ID + 0x2000, 0, 0, title="Game B"),
    )
    assert run(cache, path) == 1
    assert "2 base games" in capsys.readouterr().err


def test_update_alone_is_named_with_update_id(env):
    tmp_path, cache = env
    path = write_nup(tmp_path, "upd.nup", NupPackage(BASE_ID, 131072, 1, title="Game – Nintendo Switch 2 Edition"))
    assert run(cache, path) == 0
    assert (tmp_path / "Game [04000000C0DEA800][v131072][US].nup").is_file()


def test_add_on_alone_takes_game_name_from_titledb(env):
    tmp_path, cache = env
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "Sky Patrol", f"{DLC_ID:016X}": "Sky Patrol: Extra Pack"}))
    path = write_nup(tmp_path, "dlc.nup", NupPackage(DLC_ID, 0, 2))
    assert run(cache, path) == 0
    assert (tmp_path / "Sky Patrol [Extra Pack][04000000C0DEB001][v0][US].nup").is_file()


def test_no_name_and_not_in_titledb_fails(env):
    tmp_path, cache = env
    path = write_nup(tmp_path, "game.nup", NupPackage(BASE_ID, 0, 0))
    assert run(cache, path) == 1
    assert path.exists()


def test_truncated_file_fails(env, capsys):
    tmp_path, cache = env
    path = tmp_path / "game.nup"
    path.write_bytes(build_nup([NupPackage(BASE_ID, 0, 0, title="Game")])[:-10])
    assert run(cache, path) == 1
    assert "truncated or still copying" in capsys.readouterr().err


def test_zero_filled_meta_fails_with_clear_error(env, capsys):
    tmp_path, cache = env
    data = build_nup([NupPackage(BASE_ID, 0, 0, title="Game")])
    meta_size = (8 + len(b"META")) + (8 + len(b"Game"))  # the NPDM and title records end the file
    path = tmp_path / "game.nup"
    path.write_bytes(data[:-meta_size] + bytes(meta_size))
    assert run(cache, path) == 1
    assert "all zero bytes" in capsys.readouterr().err


def test_folder_includes_nup_and_nsp_needs_keys(env, capsys):
    tmp_path, cache = env
    folder = tmp_path / "roms"
    folder.mkdir()
    write_nup(folder, "a.nup", NupPackage(BASE_ID, 0, 0, title="Game"))
    (folder / "b.nsp").write_bytes(build_nsp(FakeKeys(), title_id=0x0100000000010000, version=0, meta_type=0x80, application_id=0x0100000000010000, nacp_name="Other")[0])
    assert run(cache, folder) == 1
    assert sorted(p.name for p in folder.iterdir()) == ["Game [04000000C0DEA000][v0][US].nup", "b.nsp"]
    assert "prod.keys not found" in capsys.readouterr().err
