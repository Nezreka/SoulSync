"""Tests for Games background download monitor, automation handlers, Watchlist, and Tools (§4)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from core.games import download_monitor
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for


def test_watchlist_series_developer_and_dat_update_auto_wishlist(
    tmp_path: Path, library: GamesLibrary, dat_path: Path
) -> None:
    alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")
    beta = next(g for g in library.db.list_games() if g["name"] == "Beta Saga (Europe) (Rev 1)")
    library.db.upsert_metadata(beta["id"], {"developer": "Wolf Team", "enrichment_state": "enriched"})

    w_series = library.watchlist.add_watch(kind="series", target="Alpha", system_code="snes")
    w_dev = library.watchlist.add_watch(kind="developer", target="Wolf Team")
    assert w_series["kind"] == "series"
    assert w_dev["kind"] == "developer"

    res = library.scan_watchlist()
    assert res["watches_checked"] == 2
    assert res["wishlisted_new"] == 2
    assert library.db.get_wishlist_for_game(alpha["id"]) is not None
    assert library.db.get_wishlist_for_game(beta["id"]) is not None

    # DAT ingest triggers watchlist matching automatically without breaking return shape.
    library.watchlist.add_watch(kind="dat_watch", target="Gamma Kart", system_code="snes")
    ingested = library.ingest_dat(dat_path)
    assert ingested == {"system": "snes", "games": 3, "roms": 3}
    gamma = next(g for g in library.db.list_games() if g["name"] == "Gamma Kart (Japan)")
    assert library.db.get_wishlist_for_game(gamma["id"]) is not None


def test_tools_audit_1g1r_duplicates_chd_and_migration(
    tmp_path: Path, library: GamesLibrary
) -> None:
    lib_dir = tmp_path / "library"
    library.settings.update({"library_folder": str(lib_dir)})

    # Import Alpha Quest via EmulationStation gamelist.xml migration.
    es_dir = tmp_path / "es_snes"
    es_dir.mkdir()
    (es_dir / "alpha.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (es_dir / "bad.sfc").write_bytes(b"corrupt bad bytes")
    gamelist = es_dir / "gamelist.xml"
    gamelist.write_text(
        "<gameList>"
        "<game><path>./alpha.sfc</path><name>Alpha Quest</name></game>"
        "<game><path>./bad.sfc</path><name>Corrupt</name></game>"
        "</gameList>",
        encoding="utf-8",
    )
    mig = library.migrate_frontend(gamelist, "snes", frontend="emulationstation")
    assert mig["entries_parsed"] == 2
    assert mig["counts"]["imported"] == 1
    assert mig["counts"]["skipped"] == 1

    # Audit healthy with hash verification.
    audit_ok = library.audit_library(system="snes", verify_hashes=True)
    assert audit_ok["healthy"] is True
    assert audit_ok["systems"][0]["owned_games"] == 1
    assert audit_ok["systems"][0]["missing_games"] == 2

    # Tamper with filed ROM on disk -> audit detects hash drift!
    filed = next(lib_dir.rglob("*.sfc"))
    filed.write_bytes(b"tampered bytes")
    audit_drift = library.audit_library(system="snes", verify_hashes=True)
    assert audit_drift["healthy"] is False
    assert len(audit_drift["hash_drift"]) == 1

    # 1G1R collapses regional clones by region preference order & revision.
    sys_id = library.db.system_id_for_code("snes")
    library.db.replace_system_catalog(sys_id, [
        {"name": "Chrono Trigger (Japan)", "region": "Japan", "revision": None, "roms": [{"name": "ct_jp.sfc"}]},
        {"name": "Chrono Trigger (USA)", "region": "USA", "revision": None, "roms": [{"name": "ct_us.sfc"}]},
        {"name": "Chrono Trigger (USA) (Rev 1)", "region": "USA", "revision": "Rev 1", "roms": [{"name": "ct_us1.sfc"}]},
    ])
    g1r = library.collapse_1g1r("snes")
    assert g1r["kept_count"] == 1
    assert g1r["collapsed_count"] == 2
    assert g1r["kept"][0]["name"] == "Chrono Trigger (USA) (Rev 1)"


def test_background_download_monitor_runs_and_stops_cleanly() -> None:
    ticks = threading.Event()
    calls: list[int] = []

    def fake_tick():
        calls.append(1)
        ticks.set()
        return {"active": 0}

    download_monitor.stop()
    assert download_monitor.ensure_started(tick_fn=fake_tick) is True
    assert ticks.wait(timeout=2.0) is True
    assert download_monitor.is_running() is True
    download_monitor.stop()
    time.sleep(0.05)
    assert download_monitor.is_running() is False
    assert len(calls) >= 1


def test_a_watch_matches_whole_words_only() -> None:
    """publisher "EA" matched "Team17" and series "Mario" matched "Marion",
    and auto-wishlist took them"""
    from core.games.watchlist import _word_matcher

    ea = _word_matcher("EA")
    assert ea("ea sports") and ea("electronic arts / ea")
    assert not ea("team17") and not ea("bethesda")
    mario = _word_matcher("Mario")
    assert mario("super mario world (usa)") and mario("dr. mario (japan)")
    assert not mario("marionette handler (japan)")
    metal = _word_matcher("Metal Gear")
    assert metal("metal gear solid (usa) (disc 1)")
    assert not _word_matcher("")("anything")
