"""a NES game is one rom, headered or headerless.

the NES catalog lists every game twice: 'Zelda (USA) (Rev 1).nes' (with its
16 byte iNES header) and 'Zelda (USA) (Rev 1).unh' (the same rom without
it). the owned rule wanted both, a download only ever brings the .nes, so
the game never counted as owned: its wish reopened every hour and grabbed
the same Zelda 8 times (Dec 17, after 1,393 grabs that morning) until the
per-wish budget stopped it.
"""

from __future__ import annotations

import hashlib
import sqlite3

import pytest

from core.games.acquisition import GamesAcquisition
from core.games.service import GamesLibrary
from database import games_database as gdb

ZELDA = "Legend of Zelda, The (USA) (Rev 1)"


def _rom(name):
    data = name.encode()
    return {"name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest()}


@pytest.fixture()
def lib(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    nes = lib.db.upsert_system("nes", "Nintendo Entertainment System")
    lib.db.replace_system_catalog(nes, [
        {"name": ZELDA, "region": "USA", "roms": [_rom(ZELDA + ".nes"), _rom(ZELDA + ".unh")]},
        # two real roms of one game stay two
        {"name": "Two Part (USA)", "region": "USA", "roms": [_rom("Two Part (USA).nes"),
                                                              _rom("Two Part (USA) (Bonus).nes")]},
    ])
    return lib


def _gid(lib, name):
    with lib.db.connect() as conn:
        return int(conn.execute("SELECT id FROM games WHERE name = ?", (name,)).fetchone()[0])


def _own(lib, game_id, tmp_path, ext):
    with lib.db.connect() as conn:
        for rom in conn.execute("SELECT id, name FROM game_roms WHERE game_id = ?", (game_id,)).fetchall():
            if not rom["name"].endswith(ext):
                continue
            conn.execute("INSERT INTO game_owned_files (rom_id, path, size, sha1) VALUES (?, ?, 1, 'x')",
                         (rom["id"], str(tmp_path / rom["name"])))
        conn.commit()


@pytest.mark.parametrize("ext", [".nes", ".unh"])
def test_either_form_of_a_nes_rom_owns_the_game(lib, tmp_path, ext):
    zelda = _gid(lib, ZELDA)
    _own(lib, zelda, tmp_path, ext)
    assert lib.db.game_is_owned(zelda)


def test_two_different_roms_of_one_game_are_still_both_needed(lib, tmp_path):
    two = _gid(lib, "Two Part (USA)")
    with lib.db.connect() as conn:
        rid = conn.execute("SELECT id FROM game_roms WHERE name = 'Two Part (USA).nes'").fetchone()[0]
        conn.execute("INSERT INTO game_owned_files (rom_id, path, size, sha1) VALUES (?, 'p', 1, 'x')", (rid,))
        conn.commit()
    assert not lib.db.game_is_owned(two)


def test_a_catalog_from_before_v20_is_regrouped_on_start(tmp_path):
    path = str(tmp_path / "games.db")
    lib = GamesLibrary(path, art_cache_dir=tmp_path / "art")
    nes = lib.db.upsert_system("nes", "Nintendo Entertainment System")
    lib.db.replace_system_catalog(nes, [
        {"name": ZELDA, "region": "USA", "roms": [_rom(ZELDA + ".nes"), _rom(ZELDA + ".unh")]}])
    conn = sqlite3.connect(path)
    conn.execute("UPDATE game_roms SET alt_group = NULL")      # how a v19 catalog looks
    conn.execute("PRAGMA user_version = 19")
    conn.commit()
    conn.close()
    gdb._initialized_paths.discard(path)
    again = GamesLibrary(path, art_cache_dir=tmp_path / "art")
    with again.db.connect() as c:
        groups = {r[0] for r in c.execute("SELECT alt_group FROM game_roms")}
    assert groups == {ZELDA + "#cart"}


def test_a_filing_that_brings_no_more_than_last_time_stops_the_wish(tmp_path):
    """defense in depth: a release that keeps filing the same part of a game
    is never grabbed again in a loop; the wish stops and says why"""
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    nes = lib.db.upsert_system("nes", "Nintendo Entertainment System")
    lib.db.replace_system_catalog(nes, [
        {"name": "Two Part (USA)", "region": "USA", "roms": [_rom("Two Part (USA).nes"),
                                                              _rom("Two Part (USA) (Bonus).nes")]}])
    gid = _gid(lib, "Two Part (USA)")
    with lib.db.connect() as conn:
        rid = conn.execute("SELECT id FROM game_roms WHERE name = 'Two Part (USA).nes'").fetchone()[0]
        conn.execute("INSERT INTO game_owned_files (rom_id, path, size, sha1) VALUES (?, 'p', 1, 'x')", (rid,))
        conn.commit()
    lib.db.add_wishlist_item(gid, status="downloading")
    acq = GamesAcquisition(lib.db, lib.settings)
    acq._refresh_wishlist_after_filing(gid)
    first = lib.db.get_wishlist_for_game(gid)
    assert first["status"] == "wanted" and not first.get("stopped_reason")
    assert first["last_result"] == "Partial progress: 1 of 2 ROM(s) verified"
    acq._refresh_wishlist_after_filing(gid)                # the same release again
    second = lib.db.get_wishlist_for_game(gid)
    assert second["stopped_reason"] and "1 of 2" in second["stopped_reason"]
