"""The games side's Service Status: what the sidebar shows, and its test button."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.games import bridge_install, emu_host, host_install, service_status
from core.games.errors import AuthError, HttpError, NetworkError
from core.games.igdb import IGDBClient
from core.games.screenscraper import ScreenScraperClient
from core.games.service import GamesLibrary
from tests.games.fake_http import FakeHTTP, FakeResponse

KEYS = {
    "igdb_client_id": "the-client-id",
    "igdb_client_secret": "the-secret",
    "screenscraper_user": "somebody",
    "screenscraper_password": "the-password",
}


@pytest.fixture()
def games(tmp_path):
    return GamesLibrary(str(tmp_path / "games.db"))


@pytest.fixture()
def config(monkeypatch):
    """the shared settings the download clients read"""
    from core.settings import config_manager

    values: dict = {}
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: values.get(key, default))
    return values


def _app(library, admin):
    from flask import Flask, g

    import api.games as games_api

    app = Flask(__name__)

    @app.before_request
    def who():
        g.profile_id, g.is_admin = (1, True) if admin else (2, False)

    app.register_blueprint(games_api.create_games_blueprint(), url_prefix="/api/games")
    return app.test_client()


def test_it_says_what_is_set_up(games, config, monkeypatch):
    monkeypatch.setattr(service_status, "source_ready", lambda source: source != "usenet")
    assert service_status.snapshot(games.settings)["metadata"] == {"igdb": False, "screenscraper": False}
    games.settings.update(KEYS)
    games.settings.update({"acquisition_sources": ["soulseek", "usenet"]})
    said = service_status.snapshot(games.settings)
    assert said["metadata"] == {"igdb": True, "screenscraper": True}
    # the order is the one they're tried in
    assert said["download"] == [{"id": "soulseek", "ready": True}, {"id": "usenet", "ready": False}]
    # a user name without its password is no account
    games.settings.update({"screenscraper_password": ""})
    assert service_status.snapshot(games.settings)["metadata"] == {"igdb": True, "screenscraper": False}
    assert not any(value in repr(said) for value in KEYS.values())


def test_the_sidebar_starts_no_host_and_no_bridge(games, config, monkeypatch):
    """it's asked every minute: only Settings starts them to hear what they can do"""
    def started(*_a, **_k):
        raise AssertionError("started to fill the sidebar")

    monkeypatch.setattr(emu_host, "host_vulkan_cached", started)
    monkeypatch.setattr(bridge_install, "probe_caps", started)
    said = service_status.snapshot(games.settings)
    assert set(said["host"]) >= {"installed", "outdated", "can_install"}
    assert set(said["bridge"]) >= {"installed", "outdated", "can_install"}


def test_a_source_needs_its_client_and_an_indexer(config):
    assert [service_status.source_ready(s) for s in ("torrent", "usenet", "soulseek")] == [False] * 3
    config["soulseek.slskd_url"] = "http://slskd:5030"
    assert service_status.source_ready("soulseek") is True
    config.update({"torrent_client.type": "qbittorrent", "torrent_client.url": "http://qbit:8080"})
    # a client with nothing to find a game with
    assert service_status.source_ready("torrent") is False
    config.update({"prowlarr.url": "http://prowlarr:9696", "prowlarr.api_key": "k"})
    assert service_status.source_ready("torrent") is True
    assert service_status.source_ready("usenet") is False


def test_an_odd_client_leaves_its_own_row_open_only(games, config, monkeypatch):
    import core.torrent_clients

    def odd():
        raise RuntimeError("no such client")

    monkeypatch.setattr(core.torrent_clients, "get_active_adapter", odd)
    said = service_status.snapshot(games.settings)["download"]
    assert {d["id"]: d["ready"] for d in said} == {"torrent": None, "usenet": False, "soulseek": False}


def test_a_host_built_into_the_docker_image_has_no_update_waiting(tmp_path, monkeypatch):
    """it carries no stamp and nothing here can replace it: its card read
    "Update ready" for good, without a button"""
    monkeypatch.setattr(host_install, "INSTALL_DIR", tmp_path / "none")
    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: tmp_path / "soulsync-emu-host")
    monkeypatch.setattr(host_install, "supported", lambda: False)
    assert host_install.in_place()["installed"] is True
    assert host_install.in_place()["outdated"] is False
    # where there is an update to press, an unstamped one still gets it
    monkeypatch.setattr(host_install, "supported", lambda: True)
    assert host_install.in_place()["outdated"] is True


def _clients(http, **keys):
    keys = {**KEYS, **keys}
    return SimpleNamespace(
        igdb_client=IGDBClient(keys["igdb_client_id"], keys["igdb_client_secret"], http=http, sleeper=lambda s: None),
        screenscraper_client=ScreenScraperClient(
            keys["screenscraper_user"], keys["screenscraper_password"], http=http, sleeper=lambda s: None),
    )


def _http(token=200, igdb=200, screenscraper=200):
    http = FakeHTTP()
    http.add("POST", "id.twitch.tv", FakeResponse(token, {"access_token": "t", "expires_in": 3600}))
    http.add("POST", "api.igdb.com", FakeResponse(igdb, [{"id": 1}]))
    http.add("GET", "screenscraper.fr", FakeResponse(screenscraper, {"response": {"jeu": {"id": 1}}}))
    return http


def test_the_button_really_asks_both(games):
    http = _http()
    assert service_status.check(_clients(http)) == {
        "success": True, "message": "IGDB works. ScreenScraper works"}
    assert sorted(call["url"].split("/")[2] for call in http.calls) == [
        "api.igdb.com", "id.twitch.tv", "www.screenscraper.fr"]
    # a saved sign-in is no answer: the second press asks again
    clients = _clients(http)
    service_status.check(clients)
    before = len(http.calls)
    service_status.check(clients)
    assert len(http.calls) == before + 2


@pytest.mark.parametrize(("http", "words"), [
    ({"token": 403}, "IGDB refused the client ID or secret. ScreenScraper works"),
    ({"screenscraper": 403}, "IGDB works. ScreenScraper refused the user name or password"),
    ({"screenscraper": 430}, "IGDB works. ScreenScraper takes no more requests from this account today"),
    ({"igdb": 500}, "IGDB answered with an error (500). ScreenScraper works"),
])
def test_it_says_which_one_is_wrong_and_why(http, words):
    assert service_status.check(_clients(_http(**http))) == {"success": False, "message": words}


def test_a_game_screenscraper_does_not_know_is_an_answer_too():
    assert service_status.check(_clients(_http(screenscraper=404)))["success"] is True


def test_what_is_not_set_up_is_not_asked():
    http = _http()
    said = service_status.check(_clients(http, igdb_client_secret="", screenscraper_user=""))
    assert said == {"success": False, "message": "IGDB isn't set up. ScreenScraper isn't set up"}
    assert http.calls == []


@pytest.mark.parametrize(("error", "words"), [
    (AuthError("no"), "ScreenScraper refused the user name or password"),
    (NetworkError("https://www.screenscraper.fr/?sspassword=the-password"), "ScreenScraper couldn't be reached"),
    (HttpError("bad", 502), "ScreenScraper answered with an error (502)"),
    (ValueError("https://www.screenscraper.fr/?sspassword=the-password"), "ScreenScraper didn't answer"),
])
def test_no_answer_carries_the_account(error, words):
    assert service_status._screenscraper_error(error) == words


def test_both_routes_are_the_admins(games, config, monkeypatch):
    import api.games as games_api

    monkeypatch.setattr(games_api, "get_games_library", lambda: games)
    monkeypatch.setattr(service_status, "check", lambda enrichment: {"success": True, "message": "asked"})
    member, admin = _app(games, admin=False), _app(games, admin=True)
    assert member.get("/api/games/service-status").status_code == 403
    assert member.post("/api/games/service-status/test").status_code == 403
    said = admin.get("/api/games/service-status")
    assert said.status_code == 200
    assert set(said.get_json()) == {"metadata", "host", "bridge", "download"}
    assert admin.post("/api/games/service-status/test").get_json()["message"] == "asked"
