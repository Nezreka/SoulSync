"""What the games pages are told: a search for every missing game doesn't keep
the page waiting, and an IGDB failure reads as a reason, not as a traceback."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from flask import Flask

from core.games import acquisition
from core.games.errors import AuthError, HttpError, NetworkError
from core.games.igdb import plain_error
from core.games.service import GamesLibrary


@pytest.fixture
def lib(tmp_path: Path) -> GamesLibrary:
    return GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")


def test_a_search_for_every_missing_game_runs_by_itself(lib: GamesLibrary, monkeypatch) -> None:
    acq = lib.acquisition
    going, go_on, done, woken = threading.Event(), threading.Event(), threading.Event(), threading.Event()
    asked = []

    def run(*, system=None):
        with acquisition._WISHLIST_RUN_LOCK:
            asked.append(system)
            going.set()
            assert go_on.wait(10)
        done.set()
        return {"grabbed": 1}

    monkeypatch.setattr(acq, "process_wishlist", run)
    monkeypatch.setattr("core.games.download_monitor.ensure_started", lambda wake=False: woken.set())
    assert acq.start_wishlist_run(system="snes") == {"started": True, "busy": False, "paused": None}
    assert going.wait(10)
    # one at a time: the second says so
    assert acq.start_wishlist_run() == {"started": False, "busy": True, "paused": None}
    go_on.set()
    assert done.wait(10) and woken.wait(10)
    assert asked == ["snes"]


def test_a_paused_search_says_why(lib: GamesLibrary, monkeypatch) -> None:
    monkeypatch.setattr(lib.acquisition, "_paused_reason", lambda: "The disk is full")
    monkeypatch.setattr(lib.acquisition, "process_wishlist", lambda **_: pytest.fail("it ran"))
    assert lib.acquisition.start_wishlist_run() == {"started": False, "busy": False, "paused": "The disk is full"}


def test_the_page_gets_its_answer_at_once(lib: GamesLibrary, monkeypatch) -> None:
    from api.games import create_games_blueprint

    monkeypatch.setattr("api.games.get_games_library", lambda: lib)
    monkeypatch.setattr("api.games.wishlist.get_games_library", lambda: lib, raising=False)
    monkeypatch.setattr("api.games.setup_gate", lambda _lib: None)
    seen = []
    monkeypatch.setattr(lib.acquisition, "start_wishlist_run",
                        lambda system=None: seen.append(system) or {"started": True, "busy": False, "paused": None})
    monkeypatch.setattr(lib, "process_wishlist", lambda **_: {"checked": 0})
    app = Flask(__name__)
    app.register_blueprint(create_games_blueprint(), url_prefix="/api/games")
    client = app.test_client()
    got = client.post("/api/games/wishlist/search-all", json={"background": True, "system": "psx"})
    assert (got.status_code, got.get_json()["started"], seen) == (202, True, ["psx"])
    # an app that waits for the summary still gets it
    assert client.post("/api/games/wishlist/search-all", json={}).status_code == 200
    assert seen == ["psx"]


@pytest.mark.parametrize(("error", "said"), [
    (AuthError("Twitch OAuth answered HTTP 403"), "refused the client ID"),
    (NetworkError("HTTPSConnectionPool(host='id.twitch.tv', port=443): Max retries"), "couldn't be reached"),
    (HttpError("IGDB answered HTTP 503", 503), "(503)"),
    (RuntimeError("list index out of range"), "didn't answer"),
])
def test_an_igdb_failure_is_said_in_words(error: Exception, said: str) -> None:
    text = plain_error(error)
    assert said in text
    assert "HTTPS" not in text and "index" not in text


def test_a_console_page_carries_the_words(lib: GamesLibrary, monkeypatch) -> None:
    def fail(*_a, **_k):
        raise NetworkError("HTTPSConnectionPool(host='id.twitch.tv', port=443)")

    igdb = lib.enrichment.igdb_client
    monkeypatch.setattr(type(igdb), "enabled", property(lambda _s: True))
    monkeypatch.setattr(type(igdb), "browse_platform", fail)
    monkeypatch.setattr(type(igdb), "search_games", fail)
    assert lib.browse_console("snes")["error"] == "IGDB couldn't be reached"
    assert lib.search_igdb("zelda")["error"] == "IGDB couldn't be reached"
