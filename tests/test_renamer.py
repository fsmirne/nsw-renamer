import json
from pathlib import Path

import pytest

from nsw_renamer.cli import main
from nsw_renamer.naming import dlc_name_from_filename, dlc_name_without_game, sanitize, strip_switch_2_edition
from tests.nsp_builder import FakeKeys, _ecb_encrypt, build_nsp, build_pfs0, build_ticket, build_title_files, build_xci

BASE_ID = 0x01000000C0DE2000
UPDATE_ID = BASE_ID | 0x800
DLC_ID = BASE_ID + 0x1001


@pytest.fixture
def env(tmp_path: Path):
    keys = FakeKeys()
    (tmp_path / "prod.keys").write_text(keys.prod_keys_text())
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "Cavern Quest II (titledb)", f"{DLC_ID:016X}": "Cavern Quest II: Jungle Pack"}))
    (cache / "GB.en.index.json").write_text(json.dumps({}))
    return tmp_path, keys, cache


def run(tmp_path: Path, cache: Path, *paths: Path, extra: tuple[str, ...] = ()) -> int:
    return main([*map(str, paths), "--keys", str(tmp_path / "prod.keys"), "--regions", "US.en,GB.en", "--cache-dir", str(cache), *extra])


def write_nsp(tmp_path: Path, keys: FakeKeys, name: str, **kwargs) -> Path:
    path = tmp_path / name
    path.write_bytes(build_nsp(keys, **kwargs)[0])
    return path


def test_base_game_uses_nacp_name(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Cavern Quest II")
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Cavern Quest II [01000000C0DE2000][v0][US].nsp").is_file()
    assert not path.exists()


def test_update_drops_switch_2_edition_suffix_and_uses_base_region(env):
    tmp_path, keys, cache = env
    (cache / "US.en.index.json").write_text("{}")
    (cache / "GB.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "titledb name is not used"}))
    path = write_nsp(tmp_path, keys, "upd.nsp", title_id=UPDATE_ID, version=65536, meta_type=0x81, application_id=BASE_ID, nacp_name="Hero: Some Game – Nintendo Switch 2 Edition")
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Hero Some Game [01000000C0DE2800][v65536][GB].nsp").is_file()


def test_dlc_format(env):
    tmp_path, keys, cache = env
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "Cavern Quest II", f"{DLC_ID:016X}": "Cavern Quest II: Jungle Pack"}))
    path = write_nsp(tmp_path, keys, "dlc.nsp", title_id=DLC_ID, version=131072, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Cavern Quest II [Jungle Pack][01000000C0DE3001][v131072][US].nsp").is_file()


def test_title_keys_fallback_when_ticket_missing(env):
    tmp_path, keys, cache = env
    nsp, rights_id, title_key = build_nsp(keys, title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game", include_ticket=False)
    path = tmp_path / "game.nsp"
    path.write_bytes(nsp)
    assert run(tmp_path, cache, path) == 1
    (tmp_path / "title.keys").write_text(f"{rights_id.hex()} = {title_key.hex()}\n")
    assert run(tmp_path, cache, path, extra=("--title-keys", str(tmp_path / "title.keys"))) == 0
    assert (tmp_path / "Game [01000000C0DE2000][v0][US].nsp").is_file()


def test_dry_run_does_not_rename(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, cache, path, extra=("--dry-run",)) == 0
    assert path.exists()


def test_never_overwrites_existing_target(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    existing = tmp_path / "Game [01000000C0DE2000][v0][US].nsp"
    existing.write_bytes(b"keep me")
    assert run(tmp_path, cache, path) == 1
    assert existing.read_bytes() == b"keep me" and path.exists()


def test_already_named_is_unchanged(env, capsys):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "Game [01000000C0DE2000][v0][US].nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, cache, path) == 0
    assert "unchanged" in capsys.readouterr().out


def test_unknown_title_fails(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=0x0100000000010000, version=0, meta_type=0x80, application_id=0x0100000000010000, nacp_name="Game")
    assert run(tmp_path, cache, path) == 1
    assert path.exists()


def test_wrong_header_key_fails(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, FakeKeys(), "game.nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, cache, path) == 1


@pytest.mark.parametrize("raw, expected", [("Hero™: Tears", "Hero Tears"), ("Demon® II: Reborn™", "Demon II Reborn"), ("MotoRace™23", "MotoRace 23"), ("Game – Switch 2 — Edition", "Game - Switch 2 - Edition"), ("TURBO CARS UNLEASHED™", "TURBO CARS UNLEASHED"), ("™Lead ® Trail™ ", "Lead Trail"), ("Gino’s Mansion ‘2’", "Gino's Mansion '2'"), ("Créature Legends: Z-A", "Creature Legends Z-A"), ("Pokémon Pokopia", "Pokemon Pokopia"), ("AB/CD? Live*", "AB-CD Live"), ("Trailing.  ", "Trailing"), ("Card Set [X-BT01]", "Card Set (X-BT01)")])
def test_sanitize(raw, expected):
    assert sanitize(raw) == expected


@pytest.mark.parametrize("dlc, game, expected", [("Game: Pack", "Game", "Pack"), ("Game - Pack", "Game", "Pack"), ("Other Pack", "Game", "Other Pack"), ("Game", "Game", "Game")])
def test_dlc_name_without_game(dlc, game, expected):
    assert dlc_name_without_game(dlc, game) == expected


def test_default_country_for_base_game_missing_from_titledb(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=0x0100000000010000, version=0, meta_type=0x80, application_id=0x0100000000010000, nacp_name="New Game")
    assert run(tmp_path, cache, path, extra=("--default-country", "us")) == 0
    assert (tmp_path / "New Game [0100000000010000][v0][US].nsp").is_file()


def test_default_country_does_not_apply_to_dlc(env):
    tmp_path, keys, cache = env
    dlc_id = 0x0100000000011001
    path = write_nsp(tmp_path, keys, "dlc.nsp", title_id=dlc_id, version=0, meta_type=0x82, application_id=0x0100000000010000, nacp_name=None)
    assert run(tmp_path, cache, path, extra=("--default-country", "US")) == 1
    assert path.exists()


def test_rename_never_downloads_and_needs_a_cached_region(env, monkeypatch):
    tmp_path, keys, cache = env
    monkeypatch.setattr("nsw_renamer.titledb.BASE_URL", "http://invalid.invalid/")
    path = write_nsp(tmp_path, keys, "game.nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, tmp_path / "empty-cache", path) == 2
    assert path.exists()
    assert main([str(path), "--keys", str(tmp_path / "prod.keys"), "--regions", "US.en,JP.ja", "--cache-dir", str(cache)]) == 0


def test_update_titledb_builds_indexes(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    (source / "US.en.json").write_text(json.dumps({"1": {"id": "01000000c0de2000", "name": " Game "}, "2": {"id": None, "name": "x"}, "3": {"id": "01000000C0DE2000", "name": "Duplicate"}}))
    monkeypatch.setattr("nsw_renamer.titledb.BASE_URL", source.as_uri() + "/")
    cache = tmp_path / "cache"
    assert main(["--update-titledb", "--regions", "US.en", "--cache-dir", str(cache)]) == 0
    assert json.loads((cache / "US.en.index.json").read_text()) == {"01000000C0DE2000": "Game"}


def test_dlc_missing_from_titledb_uses_filename(env):
    tmp_path, keys, cache = env
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "Cavern Quest II"}))
    path = write_nsp(tmp_path, keys, "v-cavern_quest_ii_tides_of_doom_pack_dlc.nsp", title_id=BASE_ID + 0x1002, version=0, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path) == 0
    renamed = tmp_path / "Cavern Quest II [Tides of Doom Pack][01000000C0DE3002][v0][US].nsp"
    assert renamed.is_file()
    assert run(tmp_path, cache, renamed) == 0 and renamed.is_file()  # re-run keeps the bracketed name


def test_dlc_without_any_name_omits_dlc_name(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "something_else_dlc.nsp", title_id=BASE_ID + 0x1002, version=0, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path) == 0
    renamed = tmp_path / "Cavern Quest II (titledb) [01000000C0DE3002][v0][US].nsp"
    assert renamed.is_file()
    assert run(tmp_path, cache, renamed) == 0 and renamed.is_file()  # re-run must not mistake the ID for a DLC name


def test_dlc_fails_when_parent_game_missing_from_titledb(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "dlc.nsp", title_id=0x0100000000011001, version=0, meta_type=0x82, application_id=0x0100000000010000, nacp_name=None)
    assert run(tmp_path, cache, path) == 1
    assert path.exists()


@pytest.mark.parametrize("stem, expected", [
    ("v-grand_empires_dominion_vii_river_city_pack_dlc", "River City Pack"),
    ("v-grand_empires_dominion_vii_waves_of_might_collection_wonder_pack_dlc", "Waves of Might Collection Wonder Pack"),
    ("v-grand_empires_dominion_vii_queen_mara_i_pack_dlc", "Queen Mara I Pack"),
    ("Grand Empire's Dominion® VII [River City Pack (Custom)][0100000BEEF0D02A][v0][US]", "River City Pack (Custom)"),
    ("v-grand_empires_dominion_vii_dlc", None),
    ("unrelated_name_dlc", None),
    ("Grand Empire's Dominion® VII [0100000BEEF0D02A][v0][US]", None),
])
def test_dlc_name_from_filename(stem, expected):
    assert dlc_name_from_filename(stem, "Grand Empire's Dominion® VII") == expected


def test_folders_and_wildcards(env):
    tmp_path, keys, cache = env
    folder = tmp_path / "in"
    folder.mkdir()
    for name, tid in (("a.nsp", BASE_ID), ("b.NSP", UPDATE_ID)):
        (folder / name).write_bytes(build_nsp(keys, title_id=tid, version=0, meta_type=0x80 if tid == BASE_ID else 0x81, application_id=BASE_ID, nacp_name="Game")[0])
    (folder / "notes.txt").write_text("ignored")
    assert run(tmp_path, cache, folder) == 0
    assert sorted(p.name for p in folder.iterdir()) == ["Game [01000000C0DE2000][v0][US].nsp", "Game [01000000C0DE2800][v0][US].nsp", "notes.txt"]
    assert run(tmp_path, cache, folder / "Game [01000000C0DE2000][v0][US].nsp") == 0  # literal brackets are not a pattern
    assert run(tmp_path, cache, folder / "*.nsp", folder / "Game*") == 0  # overlapping patterns are de-duplicated
    assert run(tmp_path, cache, folder / "nothing*.nsp") == 1


def test_verify_writes_report_without_renaming(env):
    tmp_path, keys, cache = env
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "Game [01000000C0DE2000][v0][US].nsp").write_bytes(build_nsp(keys, title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")[0])
    (folder / "update.nsp").write_bytes(build_nsp(keys, title_id=UPDATE_ID, version=65536, meta_type=0x81, application_id=BASE_ID, nacp_name="Game")[0])
    (folder / "broken.nsp").write_bytes(b"not an nsp")
    report = tmp_path / "report.txt"
    assert run(tmp_path, cache, folder, folder / "missing*.nsp", extra=("--verify", str(report))) == 1
    assert sorted(p.name for p in folder.iterdir()) == ["Game [01000000C0DE2000][v0][US].nsp", "broken.nsp", "update.nsp"]
    text = report.read_text(encoding="utf-8")
    mismatch, error, match = text.split("== MISMATCH")[1].split("== ERROR")[0], text.split("== ERROR")[1].split("== MATCH")[0], text.split("== MATCH")[1]
    assert "update.nsp" in mismatch and "expected: Game [01000000C0DE2800][v65536][US].nsp" in mismatch
    assert "broken.nsp" in error and "missing*.nsp" in error and "no .nsp/.xci/.nup files found" in error
    assert "Game [01000000C0DE2000][v0][US].nsp" in match
    assert "1 match, 1 mismatch, 2 error" in text


def test_verify_all_matching_exits_zero(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "Game [01000000C0DE2000][v0][US].nsp", title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, cache, path, extra=("--verify", str(tmp_path / "report.txt"))) == 0


def write_xci(tmp_path: Path, keys, name: str, titles: list[dict], **kwargs) -> Path:
    path = tmp_path / name
    path.write_bytes(build_xci(keys, titles, **kwargs))
    return path


@pytest.mark.parametrize("key_area_prefix", [False, True])
def test_xci_base_game(env, key_area_prefix):
    tmp_path, keys, cache = env
    path = write_xci(tmp_path, keys, "game.XCI", [dict(title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Cavern Quest II")], key_area_prefix=key_area_prefix)
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Cavern Quest II [01000000C0DE2000][v0][US].xci").is_file()


def test_xci_with_bundled_updates_uses_newest_update_version(env):
    tmp_path, keys, cache = env
    titles = [
        dict(title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Base Name"),
        dict(title_id=UPDATE_ID, version=196608, meta_type=0x81, application_id=BASE_ID, nacp_name="Update Name"),
        dict(title_id=DLC_ID, version=999999, meta_type=0x82, application_id=BASE_ID, nacp_name=None),
    ]
    path = write_xci(tmp_path, keys, "game.xci", titles)
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Base Name [01000000C0DE2000][v196608][US].xci").is_file()


def test_merged_nsp_with_update_uses_update_version(env):
    tmp_path, keys, cache = env
    base_files, rights_id, title_key = build_title_files(keys, BASE_ID, 0, 0x80, BASE_ID, "Game")
    update_files, *_ = build_title_files(keys, UPDATE_ID, 131072, 0x81, BASE_ID, "Game", use_title_key=False)
    path = tmp_path / "merged.nsp"
    path.write_bytes(build_pfs0(base_files + update_files + [(f"{rights_id.hex()}.tik", build_ticket(rights_id, _ecb_encrypt(keys.titlekek, title_key)))]))
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / "Game [01000000C0DE2000][v131072][US].nsp").is_file()


def test_xci_with_two_base_games_fails(env):
    tmp_path, keys, cache = env
    other = 0x0100000000010000
    path = write_xci(tmp_path, keys, "multi.xci", [dict(title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="A"), dict(title_id=other, version=0, meta_type=0x80, application_id=other, nacp_name="B")])
    assert run(tmp_path, cache, path) == 1
    assert path.exists()


def test_folder_includes_xci(env):
    tmp_path, keys, cache = env
    folder = tmp_path / "in"
    folder.mkdir()
    write_xci(folder, keys, "game.xci", [dict(title_id=BASE_ID, version=0, meta_type=0x80, application_id=BASE_ID, nacp_name="Game")])
    write_nsp(folder, keys, "upd.nsp", title_id=UPDATE_ID, version=65536, meta_type=0x81, application_id=BASE_ID, nacp_name="Game")
    assert run(tmp_path, cache, folder) == 0
    assert sorted(p.name for p in folder.iterdir()) == ["Game [01000000C0DE2000][v0][US].xci", "Game [01000000C0DE2800][v65536][US].nsp"]


def test_update_falls_back_to_own_name_with_default_country(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "upd.nsp", title_id=0x0100000000010800, version=65536, meta_type=0x81, application_id=0x0100000000010000, nacp_name="Homebrew")
    assert run(tmp_path, cache, path, extra=("--default-country", "US")) == 0
    assert (tmp_path / "Homebrew [0100000000010800][v65536][US].nsp").is_file()


@pytest.mark.parametrize("raw, expected", [("Game – Nintendo Switch 2 Edition", "Game"), ("Game - Nintendo Switch 2 Edition", "Game"), ("Game: Nintendo Switch 2 Edition", "Game"), ("Game Nintendo Switch 2 Edition", "Game"), ("Island Boss 6 - Nintendo Switch Edition", "Island Boss 6 - Nintendo Switch Edition")])
def test_strip_switch_2_edition(raw, expected):
    assert strip_switch_2_edition(raw) == expected


@pytest.mark.parametrize("dlc, games, expected", [
    ("Prince of Sands The Hidden Crown - Dark Prince Skin", ("Prince of Sands: The Hidden Crown",), "Dark Prince Skin"),
    ("Z-Type Final 2 DLC Set 7", ("Z-TYPE FINAL 2",), "DLC Set 7"),
    ("Amulet Digital Edition - The Reaper", ("Amulet", "Amulet Digital Edition"), "The Reaper"),
    ("The Legend of Hero™: Wild Winds DLC Pack 1", ("The Legend of Hero Wild Winds",), "DLC Pack 1"),
    ("Gameplay Pack", ("Game",), "Gameplay Pack"),
])
def test_dlc_name_without_game_word_based(dlc, games, expected):
    assert dlc_name_without_game(dlc, *games) == expected


@pytest.mark.parametrize("stem, expected", [
    ("Mecha X Legion [DLC][0100000FACE07006][v0]", None),
    ("MECHA X LEGION [Tough Kit DLC][0100000FACE07006][v0][US]", "Tough Kit"),
    ("MECHA X LEGION [Tough Kit dlc][0100000FACE07006][v0][US]", "Tough Kit"),
    ("MECHA X LEGION [DLC Tough Kit][0100000FACE07006][v0][US]", "DLC Tough Kit"),
    ("MECHA X LEGION [Kit DLCs][0100000FACE07006][v0][US]", "Kit DLCs"),
    ("Mecha X Legion [Arsenal Decal Eagle][0100000FACE07088][v0]", "Arsenal Decal Eagle"),
    ("Mecha X Legion [DLC] arsenal_decal_eagle", "Arsenal Decal Eagle"),
])
def test_dlc_name_from_filename_ignores_tags(stem, expected):
    assert dlc_name_from_filename(stem, "MECHA X LEGION") == expected


def test_dlc_uses_library_game_name_and_base_country(env):
    tmp_path, keys, cache = env
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "CAVERN QUEST II™"}))
    (cache / "GB.en.index.json").write_text(json.dumps({f"{DLC_ID:016X}": "Cavern Quest II: Jungle Pack"}))
    library = tmp_path / "roms"
    library.mkdir()
    (library / "Cavern Quest II [01000000C0DE2000][v0][US].nsp").write_bytes(b"")
    (library / "Wrong Update Name [01000000C0DE2800][v65536][US].nsp").write_bytes(b"")
    (library / "Some Game [DLC Name][01000000C0DE3001][v0][US].nsp").write_bytes(b"")
    path = write_nsp(tmp_path, keys, "dlc.nsp", title_id=DLC_ID, version=0, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path, extra=("--library", str(library))) == 0
    assert (tmp_path / "Cavern Quest II [Jungle Pack][01000000C0DE3001][v0][US].nsp").is_file()


def test_missing_library_folder_is_an_error(env):
    tmp_path, keys, cache = env
    path = write_nsp(tmp_path, keys, "dlc.nsp", title_id=DLC_ID, version=0, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path, extra=("--library", str(tmp_path / "nope"))) == 2


@pytest.mark.parametrize("filename, expected_dlc", [
    ("v-cavern_quest_ii_jungle_pack_dlc.nsp", "Jungle Pack"),  # filename has a Latin name: preferred over CJK titledb name
    ("dlc.nsp", "Jungle Pack (ジャングルパック)"),  # no name in filename: titledb's is kept
    ("Cavern Quest II [ジャングル][01000000C0DE3001][v0][US].nsp", "Jungle Pack (ジャングルパック)"),  # filename name is CJK too: titledb's is kept
])
def test_cjk_titledb_dlc_name_prefers_latin_filename_name(env, filename, expected_dlc):
    tmp_path, keys, cache = env
    (cache / "US.en.index.json").write_text(json.dumps({f"{BASE_ID:016X}": "Cavern Quest II", f"{DLC_ID:016X}": "Jungle Pack (ジャングルパック)"}))
    path = write_nsp(tmp_path, keys, filename, title_id=DLC_ID, version=0, meta_type=0x82, application_id=BASE_ID, nacp_name=None)
    assert run(tmp_path, cache, path) == 0
    assert (tmp_path / f"Cavern Quest II [{expected_dlc}][01000000C0DE3001][v0][US].nsp").is_file()
