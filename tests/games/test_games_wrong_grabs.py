"""a GameCube Resident Evil 4 came down as the 70 GB PC remake, and a
GameCube Resident Evil as the PS1 one: the console had no catalog, every
good copy 'failed' its check, and the retries walked down the list to them.
each step that let them through is checked here."""

from __future__ import annotations

from core.games.search import GameSearchCandidate as Cand
from core.games.search import _detected_platforms, evaluate_and_rank_candidates
from core.games.service import GamesLibrary


def _verdict(game, cand, system="gc"):
    out = evaluate_and_rank_candidates([cand], game_name=game, system_code=system)
    return out[0].accepted, out[0].reject_reason


def test_a_disc_product_code_and_a_share_folder_name_the_console():
    # the old patterns stopped at the first digit: SLUS-00747 matched nothing
    assert _detected_platforms("Resident Evil [U] [SLUS-00747]") == {"psx"}
    assert _detected_platforms("SCUS-94163") == {"psx"}
    assert _detected_platforms("SLUS_200.62") == {"ps2"}
    assert _detected_platforms("SLES-50330") == {"ps2"}
    assert _detected_platforms("BLUS30001") == {"ps3"}
    assert _detected_platforms("video games\\Playstation One\\x.rar") == {"psx"}
    assert _detected_platforms("Final Fantasy VII (USA) (Disc 1)") == set()


def test_the_ps1_game_is_refused_for_gamecube():
    ps1 = Cand(source="soulseek", ref_key="b",
               release_title="Resident Evil [Director's Cut] [Dual Shock] [U] [SLUS-00747]",
               filename="files\\video games\\Playstation One\\Resident Evil [SLUS-00747].rar",
               size_bytes=301_972_243)
    assert _verdict("Resident Evil (USA) (Disc 1)", ps1) == (
        False, "release is for a different platform (wanted GC)")


def test_a_store_build_and_a_release_too_big_for_the_console_are_refused():
    remake = Cand(source="torrent", ref_key="a", size_bytes=70_606_969_915,
                  release_title="Resident Evil 4 (v2026.02.03 &amp; All DLCs)")
    assert _verdict("Resident Evil 4 (USA) (Disc 1)", remake) == (False, "a PC release, not GC")
    # no tell in the name at all: its size still says it isn't a GameCube game
    big = Cand(source="torrent", ref_key="c", size_bytes=70_606_969_915, release_title="Resident Evil 4")
    accepted, why = _verdict("Resident Evil 4 (USA) (Disc 1)", big)
    assert not accepted and why.startswith("too big for a GC game")
    good = Cand(source="soulseek", ref_key="d", size_bytes=1_200_000_000,
                release_title="Resident Evil 4 (USA) (Disc 1)",
                filename="roms\\gamecube\\Resident Evil 4 (USA) (Disc 1).rvz")
    assert _verdict("Resident Evil 4 (USA) (Disc 1)", good) == (True, None)


def test_no_catalog_waits_and_never_tries_the_next_source(library: GamesLibrary, tmp_path):
    from core.games.acquisition import GamesAcquisition

    gid = library.db.list_games()[0]["id"]
    grabbed, removed = [], []
    acq = GamesAcquisition(
        library.db, library.settings,
        torrent_grabber=lambda c: grabbed.append(c) or {"ok": True, "client_ref": "x"},
        torrent_remover=lambda *a, **k: removed.append(a) or True,
        ensure_dat_fn=lambda code: {},
    )
    nxt = Cand(source="torrent", ref_key="t:next", release_title="Another copy", download_url="u").to_dict()
    row = library.db.create_download({
        "game_id": gid, "system_code": "dc", "source": "torrent", "release_title": "a good copy",
        "ref_key": "t:one", "client_ref": "abc", "status": "downloading",
        "candidate_pool_json": __import__("json").dumps([nxt]),
    })
    f = tmp_path / "game.gdi"
    f.write_bytes(b"x" * 64)
    (tmp_path / "lib").mkdir()
    library.settings.update({"library_folder": str(tmp_path / "lib")})
    res = acq.verify_and_file_download(row["id"], f)
    dl = library.db.get_download(row["id"])
    assert res["outcome"] == "failed" and "No catalog for DC" in dl["error"]
    assert dl["verification_status"] == "pending"   # not a failed copy
    assert grabbed == [] and removed == []          # nothing else grabbed, the file stays


def test_a_failed_torrent_leaves_the_client(library: GamesLibrary):
    """a failed copy is never filed, so no seeding goal ever released it"""
    from core.games.acquisition import GamesAcquisition

    gid = library.db.list_games()[0]["id"]
    removed = []
    acq = GamesAcquisition(library.db, library.settings,
                           torrent_remover=lambda ref, **k: removed.append((ref, k["delete_files"])) or True)
    row = library.db.create_download({"game_id": gid, "system_code": "snes", "source": "torrent",
                                      "release_title": "bad", "ref_key": "t:bad", "client_ref": "h1",
                                      "status": "downloading"})
    adopted = library.db.create_download({"game_id": gid, "system_code": "snes", "source": "torrent",
                                          "release_title": "mine", "ref_key": "t:mine", "client_ref": "h2",
                                          "status": "downloading", "adopted": 1})
    acq._fail_and_retry(row["id"], "hash mismatch", hash_failed=True)
    acq._fail_and_retry(adopted["id"], "hash mismatch", hash_failed=True)
    assert removed == [("h1", True), ("h2", False)]   # a torrent added by hand keeps its files
    assert library.db.get_download(row["id"])["seeding_status"] == "released"
