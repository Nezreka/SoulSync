"""A multi-disc game is one game, and an N64 cart is one rom in any byte order.

A Redump DAT lists each disc of a PlayStation game as its own game ("Final
Fantasy IX (USA, Canada) (Disc 2)"): a wish for FF IX took Disc 1, called
itself fulfilled, and the library showed four games. An N64 DAT lists a cart
as .z64 and .v64: GoldenEye with its .z64 filed read "partial" and never
showed under Owned. Schema v9 groups both (games.disc_set, game_roms.alt_group).
"""

from __future__ import annotations

import hashlib
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock


import pytest

from core.games.acquisition import GamesAcquisition
from core.games.organization import launch_files_by_disc, maybe_write_multidisc_m3u
from core.games.search import GameSearchCandidate, _other_disc
from core.games.service import GamesLibrary
from core.games.sessions import GamesSessionManager, _dolphin_playlist_entry


def test_dolphin_network_disc_reuses_local_link():
    disc = Mock()
    disc.absolute.return_value = PureWindowsPath(r"\\server\games\RE4 (Disc 1).iso")
    cache = Mock()
    link = Mock()
    link.name = "local.iso"
    cache.__truediv__ = Mock(return_value=link)
    link.symlink_to.side_effect = [None, FileExistsError(), FileExistsError()]
    assert _dolphin_playlist_entry(disc, cache) == link.name
    link.symlink_to.assert_called_once_with(disc.absolute.return_value)
    link.is_symlink.return_value = link.samefile.return_value = True
    assert _dolphin_playlist_entry(disc, cache) == link.name
    link.samefile.assert_called_once_with(disc.absolute.return_value)
    link.is_symlink.return_value = False
    with pytest.raises(ValueError, match="Unexpected file"):
        _dolphin_playlist_entry(disc, cache)


@pytest.mark.parametrize("external", [False, True])
def test_gamecube_launch_uses_full_disc_paths(tmp_path, monkeypatch, external):
    monkeypatch.chdir(tmp_path)
    discs = [Path(f"Resident Evil 4 (USA) (Disc {n}).iso") for n in (1, 2)]
    for disc in discs:
        disc.touch()
    db = Mock()
    db.owned_files_for_set.return_value = [
        {"path": str(disc), "rom_name": disc.name, "external": external}
        for disc in reversed(discs)
    ]
    manager = SimpleNamespace(db=db, saves=SimpleNamespace(saves_dir=tmp_path / "saves"))
    target, count = GamesSessionManager._resolve_launch_target(manager, 42, "gc")
    assert count == 2
    assert Path(target).parent == tmp_path / "external_cache"
    assert Path(target).read_bytes() == b"".join(
        (disc.absolute().as_posix() + "\n").encode() for disc in discs
    )
    discs[1].unlink()
    with pytest.raises(ValueError, match="Disc 2"):
        GamesSessionManager._resolve_launch_target(manager, 42, "gc")


def _rom(name, seed=None):
    data = (name if seed is None else f"{name}{seed}").encode()
    return {"name": name, "size": len(data), "sha1": hashlib.sha1(data).hexdigest()}


@pytest.fixture()
def lib(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    psx = lib.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    ff9 = [f"Final Fantasy IX (USA, Canada) (Disc {n})" for n in (1, 2, 3, 4)]
    ff9_rev = [f"Final Fantasy IX (USA, Canada) (Disc {n}) (Rev 1)" for n in (1, 2)]
    lib.db.replace_system_catalog(psx, [
        {"name": n, "region": "USA", "roms": [_rom(n + ".bin"), _rom(n + ".cue")]} for n in ff9 + ff9_rev
    ] + [{"name": "Tomba! (USA)", "region": "USA", "roms": [_rom("Tomba! (USA).bin")]}])
    n64 = lib.db.upsert_system("n64", "Nintendo 64")
    lib.db.replace_system_catalog(n64, [{"name": "GoldenEye 007 (USA)", "region": "USA", "roms": [
        _rom("GoldenEye 007 (USA).z64"), _rom("GoldenEye 007 (USA).v64")]}])
    return lib


def _gid(lib, name):
    with lib.db.connect() as conn:
        return int(conn.execute("SELECT id FROM games WHERE name = ?", (name,)).fetchone()[0])


def _own(lib, game_id, tmp_path, only=None):
    """file the roms of one catalog game (only those whose name contains ``only``)"""
    with lib.db.connect() as conn:
        for rom in conn.execute("SELECT id, name FROM game_roms WHERE game_id = ?", (game_id,)).fetchall():
            if only and only not in rom["name"]:
                continue
            path = tmp_path / "lib" / rom["name"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            conn.execute("INSERT INTO game_owned_files (rom_id, path, size, sha1) VALUES (?, ?, 1, 'x')",
                         (rom["id"], str(path)))
        conn.commit()


def test_a_cart_in_one_byte_order_is_owned(lib, tmp_path):
    ge = _gid(lib, "GoldenEye 007 (USA)")
    _own(lib, ge, tmp_path, only=".z64")
    assert lib.db.game_is_owned(ge)
    page = lib.library_page(owned=True, page=1, per_page=50)
    assert [i["name"] for i in page["items"]] == ["GoldenEye 007 (USA)"]


def test_a_disc_set_is_one_game_owned_only_whole(lib, tmp_path):
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    _own(lib, d1, tmp_path)
    assert not lib.db.game_is_owned(d1)
    for n in (2, 3, 4):
        _own(lib, _gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"), tmp_path)
    assert lib.db.game_is_owned(d1)
    # the library lists the set once, by its name, with its discs
    items = lib.library_page(page=1, per_page=50, system="psx")["items"]
    sets = [i for i in items if i["name"].startswith("Final Fantasy IX")]
    assert {i["name"] for i in sets} == {"Final Fantasy IX (USA, Canada)",
                                         "Final Fantasy IX (USA, Canada) (Rev 1)"}
    ff9 = next(i for i in sets if i["name"] == "Final Fantasy IX (USA, Canada)")
    assert (ff9["disc_count"], ff9["discs_owned"], ff9["owned"]) == (4, 4, True)


def test_play_loads_every_disc_in_order(lib, tmp_path):
    for n in (2, 1):
        _own(lib, _gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"), tmp_path)
    d2 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 2)")
    files = launch_files_by_disc(lib.db, d2)
    # each disc by its sheet, not its track; disc 1 first wherever it starts
    assert [f.name for f in files] == ["Final Fantasy IX (USA, Canada) (Disc 1).cue",
                                       "Final Fantasy IX (USA, Canada) (Disc 2).cue"]
    m3u = maybe_write_multidisc_m3u(lib.db, d2)
    assert m3u is not None and m3u.read_text().splitlines() == [f.name for f in files]


def test_a_set_wish_searches_every_missing_disc(lib, tmp_path):
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    _own(lib, d1, tmp_path)
    asked: list = []

    def soulseek(queries, system_code):
        # a search names no disc: the sources answer with every disc they have
        asked.append(queries)
        return ([GameSearchCandidate(source="soulseek", release_title=f"Final Fantasy IX (USA) (Disc {n})",
                                     ref_key=f"soulseek:u:ff9-{n}", username="u",
                                     filename=f"Final Fantasy IX (USA) (Disc {n}).chd", size_bytes=700_000_000,
                                     peer_score=5.0) for n in (1, 2, 3, 4)], [])

    acq = GamesAcquisition(lib.db, lib.settings, prowlarr_searcher=lambda q, s, sources=None: ([], []),
                           soulseek_searcher=soulseek,
                           soulseek_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"})
    wish = acq.add_wishlist_item(d1)
    assert wish["status"] != "fulfilled"
    out = acq.search_and_grab(wish["id"])
    assert out["outcome"] == "grabbed"
    got = sorted(d["game_id"] for d in out["downloads"])
    assert got == sorted(_gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})") for n in (2, 3, 4))
    assert "1 of 4 discs" in out["wishlist"]["last_result"]
    # each disc's download is that disc's file, never another disc's
    names = {d["game_id"]: d["filename"] for d in out["downloads"]}
    for n in (2, 3, 4):
        assert names[_gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})")] == f"Final Fantasy IX (USA) (Disc {n}).chd"


def test_the_search_for_one_disc_refuses_another():
    wanted = "Final Fantasy IX (USA, Canada) (Disc 2)"
    assert _other_disc("Final Fantasy IX (USA) (Disc 1)", "", wanted)
    assert not _other_disc("Final Fantasy IX (USA) (Disc 2)", "", wanted)
    # the whole game in one archive: verification files what's in it
    assert not _other_disc("Final Fantasy IX (USA)", "", wanted)
    assert not _other_disc("Tekken 3 (USA) (Disc 1)", "", "Tekken 3 (USA)")



def test_the_player_lists_what_the_library_owns(lib, tmp_path):
    """the /player games catalog had its own rule (every rom filed): GoldenEye
    with its .z64 was Owned in the library and missing from the player"""
    _own(lib, _gid(lib, "GoldenEye 007 (USA)"), tmp_path, only=".z64")
    for n in (1, 2, 3, 4):
        _own(lib, _gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"), tmp_path)
    _own(lib, _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1) (Rev 1)"), tmp_path)  # half a set
    names = sorted(g["name"] for g in lib.player_catalog(profile_id=1)["games"])
    assert names == ["Final Fantasy IX (USA, Canada)", "GoldenEye 007 (USA)"]
    library = sorted(i["name"] for i in lib.library_page(owned=True, page=1, per_page=50)["items"])
    assert names == library


def test_the_detail_page_agrees_with_the_library(lib, tmp_path):
    """GoldenEye (its .z64 filed) was in the library and its page said not
    in library, with no Play button"""
    ge = _gid(lib, "GoldenEye 007 (USA)")
    _own(lib, ge, tmp_path, only=".z64")
    detail = lib.game_detail(ge)
    assert (detail["owned"], detail["roms_owned"], detail["roms_total"]) == (True, 1, 1)
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    _own(lib, d1, tmp_path)
    ff9 = lib.game_detail(d1)
    assert (ff9["owned"], ff9["disc_count"], ff9["discs_owned"]) == (False, 4, 1)


def test_removing_a_game_forgets_or_deletes_every_disc(lib, tmp_path):
    for n in (1, 2, 3, 4):
        _own(lib, _gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"), tmp_path)
    d2 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 2)")
    maybe_write_multidisc_m3u(lib.db, d2)
    files = [Path(f["path"]) for f in lib.db.owned_files_for_set(d2)]
    m3us = list(files[0].parent.glob("*.m3u"))
    assert files and m3us
    # records only: the files stay
    res = lib.remove_from_library(d2)
    assert res["forgotten"] == 8 and res["deleted"] == 0
    assert all(f.exists() for f in files) and not lib.db.game_is_owned(d2)
    # deleted: every disc's files and the set's playlist go
    for n in (1, 2, 3, 4):
        _own(lib, _gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"), tmp_path)
    res = lib.remove_from_library(d2, delete_files=True)
    assert res["deleted"] == 8 and not res["failed"]
    assert not any(f.exists() for f in files) and not any(m.exists() for m in m3us)


def test_a_game_being_played_is_not_removed(lib, tmp_path, monkeypatch):
    ge = _gid(lib, "GoldenEye 007 (USA)")
    _own(lib, ge, tmp_path, only=".z64")
    monkeypatch.setattr(lib.sessions, "list_sessions", lambda active_only=True: [{"game_id": ge}])
    with pytest.raises(RuntimeError):
        lib.remove_from_library(ge, delete_files=True)
    assert lib.db.game_is_owned(ge)


def test_redownload_deletes_and_searches_for_a_fresh_copy(lib, tmp_path, monkeypatch):
    ge = _gid(lib, "GoldenEye 007 (USA)")
    _own(lib, ge, tmp_path, only=".z64")
    searched = []
    monkeypatch.setattr(lib, "search_wishlist_item",
                        lambda wid, force=True: searched.append(wid) or {"outcome": "grabbed", "download": None})
    res = lib.redownload(ge)
    assert res["deleted"] == 1 and res["search"] == "grabbed"
    assert searched == [res["wishlist_id"]]
    assert lib.db.get_wishlist_for_game(ge)["status"] in ("wanted", "searching")
    assert not lib.db.game_is_owned(ge)


def test_any_disc_opens_the_whole_game(lib, tmp_path):
    """FF IX had a page a disc; every disc's page is the game's now"""
    _own(lib, _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)"), tmp_path)
    for n in (1, 3):
        d = lib.game_detail(_gid(lib, f"Final Fantasy IX (USA, Canada) (Disc {n})"))
        assert d["name"] == "Final Fantasy IX (USA, Canada)"
        assert d["id"] == _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
        assert [(x["number"], x["owned"]) for x in d["discs"]] == [(1, True), (2, False), (3, False), (4, False)]
        assert {r["disc_number"] for r in d["roms"]} == {1, 2, 3, 4}
    # a single-disc game has no disc list
    assert lib.game_detail(_gid(lib, "GoldenEye 007 (USA)"))["discs"] == []


def test_a_set_wish_is_named_for_the_game_with_its_discs(lib, tmp_path):
    from core.games.acquisition import GamesAcquisition

    acq = GamesAcquisition(lib.db, lib.settings)
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    _own(lib, d1, tmp_path)
    wish = acq.add_wishlist_item(d1)
    row = next(w for w in lib.db.list_wishlist() if w["id"] == wish["id"])
    assert row["game_name"] == "Final Fantasy IX (USA, Canada)"
    assert (row["disc_count"], row["discs_owned"]) == (4, 1)


def test_play_time_counts_each_profiles_sessions(lib, tmp_path):
    ge = _gid(lib, "GoldenEye 007 (USA)")
    d2 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 2)")
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    with lib.db.connect() as conn:
        for sid, gid, pid, start, last in (
            ("a", ge, 1, "2026-12-14 10:00:00", "2026-12-14 10:30:00"),
            ("b", ge, 1, "2026-12-14 12:00:00", "2026-12-14 12:15:00"),
            ("c", ge, 2, "2026-12-14 12:00:00", "2026-12-14 14:00:00"),
            ("d", d2, 1, "2026-12-14 09:00:00", "2026-12-14 10:00:00"),
        ):
            conn.execute("INSERT INTO game_sessions (id, game_id, system_code, host_profile_id, core_id, core_version_hash, "
                         "started_at, last_activity_at, state) VALUES (?, ?, 'n64', ?, 'c', 'h', ?, ?, 'ended')",
                         (sid, gid, pid, start, last))
        conn.commit()
    p1 = lib.db.play_seconds(1)
    assert p1[ge] == 45 * 60
    assert p1[d1] == 3600          # a disc set's time is the game's, by its first disc
    assert lib.db.play_seconds(2)[ge] == 7200


def test_favorites_are_per_profile_and_by_game(lib):
    d3 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 3)")
    d1 = _gid(lib, "Final Fantasy IX (USA, Canada) (Disc 1)")
    assert lib.db.set_favorite(1, d3, True)
    assert lib.db.favorite_ids(1) == [d1] and lib.db.favorite_ids(2) == []
    lib.db.set_favorite(1, d1, False)
    assert lib.db.favorite_ids(1) == []
