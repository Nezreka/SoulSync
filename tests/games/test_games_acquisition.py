"""End-to-end P2 acquisition tests: wishlist, Prowlarr + Soulseek, cartridge set
extraction, DAT hash-verification gate, auto-retry, seeding rules, disc single-title,
multi-disc owned rule, and upgrades.
"""

from __future__ import annotations

import binascii
import hashlib
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games.acquisition import GamesAcquisition
from core.games.search import GameSearchCandidate
from core.games.service import GamesLibrary
from tests.games.conftest import make_rom_bytes, rom_bytes_for


def _setup_library(tmp_path: Path, library: GamesLibrary) -> Path:
    lib_dir = tmp_path / "library"
    library.settings.update({"library_folder": str(lib_dir)})
    return lib_dir


def test_p2_gate_wishlist_to_verified_filed_copy_and_truthful_not_found(
    tmp_path: Path, library: GamesLibrary
) -> None:
    """P2 gate: wishlisting an unowned game ends in a verified, filed copy (or truthful not found)."""
    lib_dir = _setup_library(tmp_path, library)
    games = {g["name"]: g for g in library.db.list_games()}
    alpha = games["Alpha Quest (USA)"]
    gamma = games["Gamma Kart (Japan)"]

    # Fake Prowlarr returns a candidate for Alpha Quest, nothing for Gamma Kart.
    def fake_prowlarr(queries, system_code, sources=None):
        if any("Alpha Quest" in q["query"] for q in queries):
            return [
                GameSearchCandidate(
                    source="torrent",
                    release_title="Alpha Quest (USA) SNES",
                    ref_key="torrent:alpha",
                    download_url="magnet:?xt=urn:btih:alpha",
                    seeders=12,
                )
            ], []
        return [], []

    def fake_soulseek(queries, system_code):
        return [], []

    grabbed_refs: list[str] = []

    def fake_torrent_grab(cand: GameSearchCandidate):
        grabbed_refs.append(cand.ref_key)
        return {"ok": True, "client_ref": "hash-alpha", "client_id": "default"}

    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=fake_prowlarr,
        soulseek_searcher=fake_soulseek,
        torrent_grabber=fake_torrent_grab,
    )

    # 1. Wishlisting Alpha Quest -> grab -> verify -> file -> owned + fulfilled.
    w_alpha = acq.add_wishlist_item(alpha["id"])
    assert w_alpha["status"] == "wanted"
    res = acq.search_and_grab(w_alpha["id"])
    assert res["outcome"] == "grabbed"
    assert grabbed_refs == ["torrent:alpha"]

    dl_file = tmp_path / "downloads" / "Alpha Quest (USA).sfc"
    dl_file.parent.mkdir(parents=True)
    dl_file.write_bytes(rom_bytes_for("Alpha Quest (USA)"))

    verdict = acq.verify_and_file_download(res["download"]["id"], dl_file)
    assert verdict["outcome"] == "verified_and_filed"
    assert library.game_is_owned(alpha["id"]) is True
    assert (lib_dir / "snes" / "Alpha Quest (USA).sfc").read_bytes() == rom_bytes_for(
        "Alpha Quest (USA)"
    )
    assert library.db.get_wishlist_item(w_alpha["id"])["status"] == "fulfilled"

    # Hash verification job was recorded as passed.
    jobs = library.db.list_download_jobs(job_type="hash_verification")
    assert len(jobs) == 1 and jobs[0]["status"] == "passed"

    # 2. Wishlisting Gamma Kart with no matches -> truthful not_found, nothing filed.
    w_gamma = acq.add_wishlist_item(gamma["id"])
    res_gamma = acq.search_and_grab(w_gamma["id"])
    assert res_gamma["outcome"] == "not_found"
    assert library.db.get_wishlist_item(w_gamma["id"])["status"] == "not_found"
    assert library.game_is_owned(gamma["id"]) is False


def test_failed_hash_never_files_and_auto_retries_from_soulseek(
    tmp_path: Path, library: GamesLibrary
) -> None:
    """Bad dump from torrent fails DAT hash check -> NEVER filed -> auto-retries Soulseek -> verified."""
    lib_dir = _setup_library(tmp_path, library)
    alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")

    def fake_prowlarr(queries, system_code, sources=None):
        return [
            GameSearchCandidate(
                source="torrent",
                release_title="Alpha Quest (USA) SNES",
                ref_key="torrent:bad-alpha",
                download_url="magnet:?xt=urn:btih:bad",
                seeders=20,
            )
        ], []

    def fake_soulseek(queries, system_code):
        return [
            GameSearchCandidate(
                source="soulseek",
                release_title="Alpha Quest (USA)",
                ref_key="soulseek:retro:Alpha Quest (USA).sfc",
                username="retro",
                filename="SNES/Alpha Quest (USA).sfc",
                peer_score=10.0,
            )
        ], []

    grabs: list[str] = []

    def fake_torrent_grab(cand):
        grabs.append(cand.ref_key)
        return {"ok": True, "client_ref": "bad-hash", "client_id": "default"}

    def fake_soulseek_grab(cand):
        grabs.append(cand.ref_key)
        return {"ok": True, "client_ref": f"{cand.username}:{cand.filename}", "client_id": "slskd"}

    slskd_dir = tmp_path / "slskd_downloads"
    slskd_dir.mkdir()

    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=fake_prowlarr,
        soulseek_searcher=fake_soulseek,
        torrent_grabber=fake_torrent_grab,
        soulseek_grabber=fake_soulseek_grab,
        slskd_download_dir=slskd_dir,
        soulseek_list_fn=lambda: [
            {
                "username": "retro",
                "filename": "SNES/Alpha Quest (USA).sfc",
                "state": "Completed, Succeeded",
                "size": 65536,
                "transferred": 65536,
                "speed": 0,
            }
        ],
    )

    wish = acq.add_wishlist_item(alpha["id"])
    grab1 = acq.search_and_grab(wish["id"])
    assert grab1["outcome"] == "grabbed"
    assert grab1["download"]["source"] == "torrent"

    # Torrent delivers a BAD DUMP (wrong bytes with canonical filename!).
    bad_file = tmp_path / "dl" / "Alpha Quest (USA).sfc"
    bad_file.parent.mkdir(parents=True)
    bad_file.write_bytes(b"\x00" * 65536)

    v1 = acq.verify_and_file_download(grab1["download"]["id"], bad_file)
    assert v1["outcome"] == "retrying"
    # Ironclad invariant: unverified copy was NEVER filed and game is NOT owned.
    assert not (lib_dir / "snes" / "Alpha Quest (USA).sfc").exists()
    assert library.game_is_owned(alpha["id"]) is False
    assert library.db.get_download(grab1["download"]["id"])["status"] == "hash_failed"

    # Auto-retry dispatched Soulseek candidate #2!
    assert grabs == ["torrent:bad-alpha", "soulseek:retro:Alpha Quest (USA).sfc"]
    retry_dl = v1["retry"]["download"]
    assert retry_dl["source"] == "soulseek"

    # Soulseek transfer lands verified bytes -> poll_active_downloads verifies & files!
    (slskd_dir / "Alpha Quest (USA).sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    poll = acq.poll_active_downloads()
    assert poll["completed"] == 1
    assert library.game_is_owned(alpha["id"]) is True
    assert (lib_dir / "snes" / "Alpha Quest (USA).sfc").read_bytes() == rom_bytes_for(
        "Alpha Quest (USA)"
    )
    assert library.db.get_wishlist_item(wish["id"])["status"] == "fulfilled"

    # Both failed and passed hash-verification jobs are recorded for the Downloads surface.
    verifs = library.db.list_download_jobs(job_type="hash_verification")
    statuses = {j["status"] for j in verifs}
    assert statuses == {"failed", "passed"}


def test_all_candidates_failing_hash_leaves_nothing_filed_and_marks_not_found(
    tmp_path: Path, library: GamesLibrary
) -> None:
    lib_dir = _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")

    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        soulseek_searcher=lambda q, s: (
            [
                GameSearchCandidate(
                    source="soulseek",
                    release_title="Beta Saga (Europe) (Rev 1)",
                    ref_key="soulseek:u:beta.sfc",
                    username="u",
                    filename="Beta Saga (Europe) (Rev 1).sfc",
                    peer_score=5.0,
                )
            ],
            [],
        ),
        soulseek_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"},
    )
    wish = acq.add_wishlist_item(beta["id"])
    grab = acq.search_and_grab(wish["id"])
    assert grab["outcome"] == "grabbed"

    corrupt = tmp_path / "corrupt.sfc"
    corrupt.write_bytes(b"wrong bytes entirely")
    verdict = acq.verify_and_file_download(grab["download"]["id"], corrupt)
    assert verdict["outcome"] == "hash_failed"
    assert not lib_dir.exists() or not any(lib_dir.rglob("*.sfc"))
    assert library.game_is_owned(beta["id"]) is False
    assert library.db.get_wishlist_item(wish["id"])["status"] == "not_found"


def test_cartridge_set_extraction_extracts_only_wanted_and_honors_seeding_rules(
    tmp_path: Path, library: GamesLibrary
) -> None:
    """Cartridge full set: extract ONLY wanted titles, skip unwanted, enforce seeding rules."""
    lib_dir = _setup_library(tmp_path, library)
    library.settings.update({
        "seed_ratio_goal": 2.0,
        "seed_time_goal_hours": 24,
        "seed_remove_data": True,
    })

    games = {g["name"]: g for g in library.db.list_games()}
    alpha = games["Alpha Quest (USA)"]
    beta = games["Beta Saga (Europe) (Rev 1)"]
    gamma = games["Gamma Kart (Japan)"]

    removed_torrents: list[tuple[str, bool]] = []
    torrent_state = {"ratio": 0.5, "seeding_time": 3600}

    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=lambda q, s, sources=None: (
            [
                GameSearchCandidate(
                    source="torrent",
                    release_title="Nintendo - Super Nintendo No-Intro Full Set",
                    ref_key="torrent:snes-set",
                    download_url="magnet:?xt=urn:btih:set",
                    seeders=30,
                    is_set_pack=True,
                )
            ],
            [],
        ),
        soulseek_searcher=lambda q, s: ([], []),
        torrent_grabber=lambda c: {"ok": True, "client_ref": "set-infohash", "client_id": "default"},
        torrent_status_fn=lambda ref, cid=None: SimpleNamespace(
            state="seeding",
            progress=1.0,
            ratio=torrent_state["ratio"],
            seeding_time=torrent_state["seeding_time"],
        ),
        torrent_remover=lambda ref, *, delete_files, client_id=None: (
            removed_torrents.append((ref, delete_files)) or True
        ),
    )

    # Only Alpha Quest is wishlisted — Beta and Gamma are NOT wanted.
    wish = acq.add_wishlist_item(alpha["id"])
    grab = acq.search_and_grab(wish["id"])
    assert grab["outcome"] == "grabbed"
    assert grab["download"]["is_set_pack"] is True

    # Build a synthetic master zip containing nested zips for all 3 games!
    set_zip = tmp_path / "SNES_No_Intro_Set.zip"
    with zipfile.ZipFile(set_zip, "w") as outer:
        for game_name, rom_name in (
            ("Alpha Quest (USA)", "Alpha Quest (USA).sfc"),
            ("Beta Saga (Europe) (Rev 1)", "Beta Saga (Europe) (Rev 1).sfc"),
            ("Gamma Kart (Japan)", "Gamma Kart (Japan).sfc"),
        ):
            inner_path = tmp_path / f"{game_name}.zip"
            with zipfile.ZipFile(inner_path, "w") as inner:
                inner.writestr(rom_name, rom_bytes_for(game_name))
            outer.write(inner_path, arcname=f"{game_name}.zip")
            inner_path.unlink()

    verdict = acq.verify_and_file_download(grab["download"]["id"], set_zip)
    assert verdict["outcome"] == "verified_and_filed"
    assert verdict["unwanted_skipped"] == 2
    assert verdict["seeding_status"] == "seeding"

    # ONLY Alpha Quest landed in the library — Beta and Gamma were NOT extracted!
    assert library.game_is_owned(alpha["id"]) is True
    assert library.game_is_owned(beta["id"]) is False
    assert library.game_is_owned(gamma["id"]) is False
    filed_files = list((lib_dir / "snes").glob("*.sfc"))
    assert [p.name for p in filed_files] == ["Alpha Quest (USA).sfc"]

    # Set extraction job was recorded with accurate stats.
    set_jobs = library.db.list_download_jobs(job_type="set_extraction")
    assert len(set_jobs) == 1 and set_jobs[0]["status"] == "completed"

    # Seeding sweep while ratio 0.5 < 2.0 keeps torrent seeding.
    sweep1 = acq.sweep_seeding()
    assert sweep1 == {"checked": 1, "released": 0, "seeding": 1}
    assert removed_torrents == []

    # Once ratio meets 2.0, seeding sweep releases torrent (and removes client data).
    torrent_state["ratio"] = 2.1
    sweep2 = acq.sweep_seeding()
    assert sweep2 == {"checked": 1, "released": 1, "seeding": 0}
    assert removed_torrents == [("set-infohash", True)]
    assert library.db.get_download(grab["download"]["id"])["seeding_status"] == "released"


def test_upgrades_loose_to_verified_and_iso_to_chd(tmp_path: Path) -> None:
    """Wishlist handles loose->verified and disc ISO->CHD upgrades cleanly."""
    lib = GamesLibrary(str(tmp_path / "games.db"))
    lib_dir = tmp_path / "library"
    lib.settings.update({"library_folder": str(lib_dir), "disc_format_preference": "chd"})

    # 1. Cartridge loose -> verified upgrade (unverified file never counts as owned).
    snes_id = lib.db.upsert_system("snes", "Super Nintendo", dat_source="no-intro")
    rom_data = make_rom_bytes(7, 32768)
    lib.db.replace_system_catalog(snes_id, [{
        "name": "Star Quest (USA)",
        "region": "USA",
        "revision": None,
        "roms": [{
            "name": "Star Quest (USA).sfc",
            "size": len(rom_data),
            "crc32": f"{binascii.crc32(rom_data) & 0xFFFFFFFF:08x}",
            "md5": hashlib.md5(rom_data).hexdigest(),
            "sha1": hashlib.sha1(rom_data).hexdigest(),
        }],
    }])
    snes_game = lib.db.list_games(snes_id)[0]
    lib.db.record_unverified_file(snes_game["id"], str(tmp_path / "loose.sfc"), "bad_dump")
    assert lib.game_is_owned(snes_game["id"]) is False

    acq = GamesAcquisition(
        lib.db,
        lib.settings,
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        soulseek_searcher=lambda q, s: (
            [
                GameSearchCandidate(
                    source="soulseek",
                    release_title="Star Quest (USA)",
                    ref_key="s:star",
                    username="u",
                    filename="Star Quest (USA).sfc",
                    peer_score=8.0,
                )
            ],
            [],
        ),
        soulseek_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"},
    )
    w_snes = acq.add_wishlist_item(snes_game["id"])
    assert w_snes["upgrade_reason"] == "loose_to_verified"
    g1 = acq.search_and_grab(w_snes["id"])
    assert g1["download"]["is_upgrade"] is True
    assert g1["download"]["upgrade_reason"] == "loose_to_verified"

    good_snes = tmp_path / "Star Quest (USA).sfc"
    good_snes.write_bytes(rom_data)
    acq.verify_and_file_download(g1["download"]["id"], good_snes)
    assert lib.game_is_owned(snes_game["id"]) is True
    assert lib.db.list_unverified_files(snes_game["id"]) == []

    # 2. Disc ISO -> CHD upgrade (owned ISO is replaced only after verified CHD lands).
    psx_id = lib.db.upsert_system("psx", "Sony PlayStation", dat_source="redump")
    chd_data = make_rom_bytes(99, 8192)
    lib.db.replace_system_catalog(psx_id, [{
        "name": "Ridge Racer (USA)",
        "region": "USA",
        "revision": None,
        "roms": [{
            "name": "Ridge Racer (USA).chd",
            "size": len(chd_data),
            "crc32": f"{binascii.crc32(chd_data) & 0xFFFFFFFF:08x}",
            "md5": hashlib.md5(chd_data).hexdigest(),
            "sha1": hashlib.sha1(chd_data).hexdigest(),
        }],
    }])
    psx_game = lib.db.list_games(psx_id)[0]
    psx_rom = lib.db.roms_for_game(psx_game["id"])[0]
    old_iso = lib_dir / "psx" / "Ridge Racer (USA).iso"
    old_iso.parent.mkdir(parents=True, exist_ok=True)
    old_iso.write_bytes(b"old iso bytes")
    lib.db.record_owned_file(psx_rom["id"], str(old_iso), size=13, sha1="old")

    acq_disc = GamesAcquisition(
        lib.db,
        lib.settings,
        prowlarr_searcher=lambda q, s, sources=None: (
            [
                GameSearchCandidate(
                    source="torrent",
                    release_title="Ridge Racer (USA) PS1 ISO",
                    ref_key="t:rr-iso",
                    download_url="magnet:?xt=urn:btih:iso",
                    seeders=30,
                ),
                GameSearchCandidate(
                    source="torrent",
                    release_title="Ridge Racer (USA) PS1 CHD",
                    ref_key="t:rr-chd",
                    download_url="magnet:?xt=urn:btih:chd",
                    seeders=10,
                ),
            ],
            [],
        ),
        soulseek_searcher=lambda q, s: ([], []),
        torrent_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "default"},
    )
    w_psx = acq_disc.add_wishlist_item(psx_game["id"])
    assert w_psx["status"] == "wanted"
    assert w_psx["upgrade_reason"] == "iso_to_chd"
    g_disc = acq_disc.search_and_grab(w_psx["id"])
    assert g_disc["outcome"] == "grabbed"
    # ISO candidate was rejected; CHD candidate was grabbed!
    assert g_disc["download"]["release_title"] == "Ridge Racer (USA) PS1 CHD"

    new_chd = tmp_path / "Ridge Racer (USA).chd"
    new_chd.write_bytes(chd_data)
    acq_disc.verify_and_file_download(g_disc["download"]["id"], new_chd)
    assert (lib_dir / "psx" / "Ridge Racer (USA).chd").read_bytes() == chd_data
    assert not old_iso.exists()
    assert lib.db.get_wishlist_item(w_psx["id"])["status"] == "fulfilled"


def test_unmonitored_wishlist_entries_skipped_by_process_wishlist(
    tmp_path: Path, library: GamesLibrary
) -> None:
    _setup_library(tmp_path, library)
    alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")
    searched: list[str] = []

    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=lambda q, s, sources=None: (searched.append("hit") or [], []),
        soulseek_searcher=lambda q, s: ([], []),
    )
    wish = acq.add_wishlist_item(alpha["id"], monitored=False)
    assert wish["status"] == "paused"
    summary = acq.process_wishlist()
    assert summary["checked"] == 0
    assert searched == []


def test_a_file_that_failed_verification_is_never_grabbed_again(
    tmp_path: Path, library: GamesLibrary
) -> None:
    """the next scheduled search found the same bad file and fetched it again,
    every time (music's old re-download loop, on the games side)"""
    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")

    def cand(user: str) -> GameSearchCandidate:
        return GameSearchCandidate(
            source="soulseek",
            release_title="Beta Saga (Europe) (Rev 1)",
            ref_key=f"soulseek:{user}:beta.sfc",
            username=user,
            filename="Beta Saga (Europe) (Rev 1).sfc",
            peer_score=9.0 if user == "bad" else 1.0,
        )

    grabbed: list[str] = []
    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        # the bad copy ranks first every time
        soulseek_searcher=lambda q, s: ([cand("bad"), cand("good")], []),
        soulseek_grabber=lambda c: grabbed.append(c.ref_key) or {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"},
    )
    wish = acq.add_wishlist_item(beta["id"])
    first = acq.search_and_grab(wish["id"])
    assert first["download"]["ref_key"] == "soulseek:bad:beta.sfc"
    corrupt = tmp_path / "corrupt.sfc"
    corrupt.write_bytes(b"wrong bytes entirely")
    acq.verify_and_file_download(first["download"]["id"], corrupt)
    # the failure moved on to the next candidate in its pool
    assert grabbed[-1] == "soulseek:good:beta.sfc"
    # a fresh search (the next scheduled pass) skips the bad one too
    for d in library.db.list_downloads():
        if d["ref_key"] != "soulseek:bad:beta.sfc":
            library.db.update_download(d["id"], {"status": "cancelled"})
    library.db.update_wishlist_item(wish["id"], {"status": "not_found"})
    again = acq.search_and_grab(wish["id"])
    assert again["outcome"] == "grabbed"
    assert again["download"]["ref_key"] != "soulseek:bad:beta.sfc"
    assert library.db.failed_refs_for_game(beta["id"]) >= {"soulseek:bad:beta.sfc"}


def test_an_old_download_row_without_a_key_still_counts(tmp_path: Path, library: GamesLibrary) -> None:
    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    library.db.create_download({
        "game_id": beta["id"], "system_code": "snes", "source": "soulseek",
        "release_title": "Beta", "username": "old", "filename": r"x\Beta.sfc", "status": "hash_failed",
    })
    assert library.db.failed_refs_for_game(beta["id"]) == {r"soulseek:old:x\Beta.sfc"}


def test_a_wish_not_found_backs_off(tmp_path: Path, library: GamesLibrary) -> None:
    """every missing game searched on every source every hour strained
    indexers and Soulseek: a not-found wish waits longer the older it is"""
    from datetime import datetime, timedelta, timezone

    from core.games.acquisition import _due_for_search

    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)

    def item(added_days_ago: float, searched_hours_ago: float) -> dict:
        return {
            "added_at": (now - timedelta(days=added_days_ago)).strftime("%Y-%m-%d %H:%M:%S"),
            "last_searched_at": (now - timedelta(hours=searched_hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    assert _due_for_search(item(0.2, 1), now)          # first day: hourly
    assert not _due_for_search(item(0.2, 0.5), now)
    assert not _due_for_search(item(3, 2), now)        # first week: every 6 hours
    assert _due_for_search(item(3, 6), now)
    assert not _due_for_search(item(30, 12), now)      # then daily
    assert _due_for_search(item(30, 24), now)
    assert _due_for_search({"added_at": None, "last_searched_at": None}, now)

    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    searched: list[str] = []
    acq = GamesAcquisition(
        library.db,
        library.settings,
        prowlarr_searcher=lambda q, s, sources=None: searched.append(q) or ([], []),
        soulseek_searcher=lambda q, s: ([], []),
    )
    wish = acq.add_wishlist_item(beta["id"])
    first = acq.process_wishlist()
    assert first["not_found"] == 1 and searched
    searched.clear()
    again = acq.process_wishlist()       # minutes later: waits
    assert again["waiting"] == 1 and not searched
    # Search now still searches
    assert acq.search_and_grab(wish["id"])["outcome"] == "not_found" and searched


def test_the_games_triggers_fire(tmp_path: Path, library: GamesLibrary) -> None:
    """six games triggers were declared and nothing fired them: an automation
    on "Game Verified & Filed" never ran"""
    from core import app_events

    events: list[tuple[str, dict]] = []
    app_events._reset_for_tests()
    app_events.register_forwarder(lambda t, d: events.append((t, d)))
    try:
        _setup_library(tmp_path, library)
        alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")
        beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")

        def cand(name: str) -> GameSearchCandidate:
            return GameSearchCandidate(source="soulseek", release_title=name, ref_key=f"soulseek:u:{name}",
                                       username="u", filename=f"{name}.sfc", peer_score=5.0)

        acq = GamesAcquisition(
            library.db, library.settings,
            prowlarr_searcher=lambda q, s, sources=None: ([], []),
            soulseek_searcher=lambda q, s: ([cand("Alpha Quest (USA)"), cand("Beta Saga (Europe) (Rev 1)")], []),
            soulseek_grabber=lambda c: {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"},
        )
        # verified and filed
        good = acq.search_and_grab(acq.add_wishlist_item(alpha["id"])["id"])
        rom = tmp_path / "dl" / "Alpha Quest (USA).sfc"
        rom.parent.mkdir(parents=True)
        rom.write_bytes(rom_bytes_for("Alpha Quest (USA)"))
        acq.verify_and_file_download(good["download"]["id"], rom)
        verified = [d for t, d in events if t == "games_download_verified"]
        assert verified == [{"title": "Alpha Quest (USA)", "system": "snes", "source": "soulseek",
                             "filename": "Alpha Quest (USA).sfc"}]
        # failed with nothing left to try
        bad = acq.search_and_grab(acq.add_wishlist_item(beta["id"])["id"])
        junk = tmp_path / "dl" / "junk.sfc"
        junk.write_bytes(b"not the game")
        library.db.update_download(bad["download"]["id"], {"candidate_pool_json": "[]"})
        acq.verify_and_file_download(bad["download"]["id"], junk)
        failed = [d for t, d in events if t == "games_download_failed"]
        assert len(failed) == 1 and failed[0]["title"] == "Beta Saga (Europe) (Rev 1)"
        assert failed[0]["system"] == "snes" and failed[0]["reason"]
        # a folder import
        src = tmp_path / "import"
        src.mkdir()
        (src / "x.sfc").write_bytes(rom_bytes_for("Gamma Kart (Japan)"))
        (src / "y.sfc").write_bytes(b"unknown bytes")
        library.import_folder(src, tmp_path / "library", "snes")
        imported = [d for t, d in events if t == "games_rom_imported"]
        assert imported == [{"system": "snes", "verified": 1, "unverified": 1}]
    finally:
        app_events._reset_for_tests()


def test_the_scheduled_games_runs_fire_their_triggers(monkeypatch) -> None:
    from core import app_events
    from core.automation.handlers import games_automation as handlers

    class Lib:
        def setup_state(self):
            return {"ready": True}

        def process_wishlist(self, system=None):
            return {"checked": 3, "grabbed": 1, "not_found": 2, "fulfilled": 0, "skipped": 0, "results": []}

        def scan_watchlist(self, system=None):
            return {"watches_checked": 2, "matches_found": 5, "wishlisted_new": 1}

        def backup_all_saves(self, reason=""):
            return {"backed_up": 4}

    monkeypatch.setattr(handlers, "_get_library", lambda: Lib())
    deps = SimpleNamespace(update_progress=lambda *a, **k: None)
    events: list[tuple[str, dict]] = []
    app_events._reset_for_tests()
    app_events.register_forwarder(lambda t, d: events.append((t, d)))
    try:
        handlers.auto_games_process_wishlist({}, deps)
        handlers.auto_games_scan_watchlist({}, deps)
        handlers.auto_games_backup_saves({}, deps)
    finally:
        app_events._reset_for_tests()
    assert events == [
        ("games_wishlist_processed", {"checked": 3, "grabbed": 1, "not_found": 2, "fulfilled": 0}),
        ("games_watchlist_scan_completed", {"watches_checked": 2, "matches_found": 5, "wishlisted_new": 1}),
        ("games_save_backed_up", {"backed_up": 4}),
    ]


def _slskd_acq(library, transfers, cancelled, grabbed):
    def cand(user: str) -> GameSearchCandidate:
        return GameSearchCandidate(source="soulseek", release_title="Beta Saga (Europe) (Rev 1)",
                                   ref_key=f"soulseek:{user}:beta.sfc", username=user,
                                   filename="Beta Saga (Europe) (Rev 1).sfc", peer_score=9.0 if user == "slow" else 1.0)
    return GamesAcquisition(
        library.db, library.settings,
        prowlarr_searcher=lambda q, s, sources=None: ([], []),
        soulseek_searcher=lambda q, s: ([cand("slow"), cand("next")], []),
        soulseek_grabber=lambda c: grabbed.append(c.ref_key) or {"ok": True, "client_ref": c.ref_key, "client_id": "slskd"},
        soulseek_list_fn=lambda: transfers,
        soulseek_canceller=lambda u, f: cancelled.append((u, f)) or True,
    )


def test_a_download_stuck_in_a_peers_queue_moves_on(tmp_path: Path, library: GamesLibrary, monkeypatch) -> None:
    """a peer that leaves us queued for hours kept the wish "downloading" forever"""
    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    transfers = [{"id": "t1", "username": "slow", "filename": "Beta Saga (Europe) (Rev 1).sfc",
                  "state": "Queued, Remotely", "size": 100, "transferred": 0, "speed": 0}]
    cancelled: list = []
    grabbed: list = []
    acq = _slskd_acq(library, transfers, cancelled, grabbed)
    acq.search_and_grab(acq.add_wishlist_item(beta["id"])["id"])
    clock = {"t": time.time()}
    acq._clock = lambda: clock["t"]
    acq.poll_active_downloads()                      # the clock starts

    def watch(minutes):                              # the monitor looks every few seconds
        for _ in range(minutes):
            clock["t"] += 60
            acq.poll_active_downloads()
    watch(20)                                        # 20 minutes queued: still waiting
    assert cancelled == [] and grabbed == ["soulseek:slow:beta.sfc"]
    watch(10)                                        # 30 minutes: give up, try the next
    assert cancelled == [("slow", "Beta Saga (Europe) (Rev 1).sfc")]
    assert grabbed[-1] == "soulseek:next:beta.sfc"
    stalled = [d for d in library.db.list_downloads() if d["ref_key"] == "soulseek:slow:beta.sfc"][0]
    assert stalled["status"] == "failed" and "queue for 30 minutes" in stalled["error"]


def test_progress_is_never_a_stall(tmp_path: Path, library: GamesLibrary, monkeypatch) -> None:
    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    transfers = [{"id": "t1", "username": "slow", "filename": "Beta Saga (Europe) (Rev 1).sfc",
                  "state": "InProgress", "size": 1000, "transferred": 0, "speed": 10}]
    cancelled: list = []
    acq = _slskd_acq(library, transfers, cancelled, [])
    acq.search_and_grab(acq.add_wishlist_item(beta["id"])["id"])
    clock = {"t": time.time()}
    acq._clock = lambda: clock["t"]
    for step in range(1, 10):                        # slow but moving, for 90 minutes
        transfers[0]["transferred"] = step * 10
        clock["t"] += 10 * 60
        acq.poll_active_downloads()
    assert cancelled == []


def test_a_cancel_stops_soulseek_and_hands_the_wish_back(tmp_path: Path, library: GamesLibrary) -> None:
    _setup_library(tmp_path, library)
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    transfers = [{"id": "t1", "username": "slow", "filename": "Beta Saga (Europe) (Rev 1).sfc",
                  "state": "InProgress", "size": 100, "transferred": 10, "speed": 1}]
    cancelled: list = []
    acq = _slskd_acq(library, transfers, cancelled, [])
    wish = acq.add_wishlist_item(beta["id"])
    first = acq.search_and_grab(wish["id"])
    # cancelled from SoulSync: slskd stops too
    acq.cancel_download(first["download"]["id"])
    assert cancelled == [("slow", "Beta Saga (Europe) (Rev 1).sfc")]
    assert library.db.get_wishlist_item(wish["id"])["status"] == "wanted"
    # cancelled on Soulseek's side: the wish isn't left "downloading" forever
    second = acq.search_and_grab(wish["id"])
    transfers[0].update({"username": second["download"]["username"], "state": "Completed, Cancelled"})
    acq.poll_active_downloads()
    assert library.db.get_wishlist_item(wish["id"])["status"] == "wanted"
