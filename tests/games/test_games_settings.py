"""Tests for games credential access + the finish-setup state (P1a).

The required setup (docs/design-games.md §3) is IGDB credentials AND a
ScreenScraper account; setup_state must name exactly what is missing,
in order, and flip to ready only when all of it is present.
"""

from __future__ import annotations

from pathlib import Path

from core.games.service import GamesLibrary
from core.games.settings import GamesSettings


def _library(tmp_path: Path) -> GamesLibrary:
    return GamesLibrary(str(tmp_path / "games_library.db"))


def test_setup_state_reports_everything_missing_on_a_fresh_db(tmp_path: Path) -> None:
    state = _library(tmp_path).setup_state()
    assert state["ready"] is False
    assert state["missing"] == [
        "IGDB client id",
        "IGDB client secret",
        "ScreenScraper username",
        "ScreenScraper password",
    ]
    assert state["configured"] == {"igdb": False, "screenscraper": False}


def test_setup_state_tracks_partial_progress(tmp_path: Path) -> None:
    lib = _library(tmp_path)
    lib.db.set_setting("igdb_client_id", "cid")
    lib.db.set_setting("igdb_client_secret", "sekret")
    state = lib.setup_state()
    assert state["ready"] is False
    assert state["missing"] == ["ScreenScraper username", "ScreenScraper password"]
    assert state["configured"] == {"igdb": True, "screenscraper": False}


def test_setup_state_ready_when_all_required_credentials_present(tmp_path: Path) -> None:
    lib = _library(tmp_path)
    settings = GamesSettings(lib.db)
    lib.db.set_setting("igdb_client_id", "cid")
    lib.db.set_setting("igdb_client_secret", "sekret")
    lib.db.set_setting("screenscraper_ssid", "someuser")
    lib.db.set_setting("screenscraper_sspassword", "somepass")
    state = lib.setup_state()
    assert state["ready"] is True
    assert state["missing"] == []
    assert settings.igdb_configured and settings.screenscraper_configured


def test_blank_and_whitespace_values_count_as_missing(tmp_path: Path) -> None:
    lib = _library(tmp_path)
    lib.db.set_setting("igdb_client_id", "   ")
    lib.db.set_setting("screenscraper_ssid", "")
    settings = GamesSettings(lib.db)
    assert settings.igdb_client_id is None
    assert settings.screenscraper_user is None
    assert "IGDB client id" in lib.setup_state()["missing"]


def test_dev_credentials_are_optional_and_read_when_present(tmp_path: Path) -> None:
    lib = _library(tmp_path)
    settings = GamesSettings(lib.db)
    assert settings.screenscraper_dev_id is None
    lib.db.set_setting("screenscraper_devid", "dev42")
    lib.db.set_setting("screenscraper_devpassword", "devpass")
    assert settings.screenscraper_dev_id == "dev42"
    # Still not configured: dev keys alone are not the user's account.
    assert settings.screenscraper_configured is False
