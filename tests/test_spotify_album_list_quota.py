"""Spotify's daily quota for artist album lists runs out long before the others.

Real spotipy against a local server, because what matters is what spotipy
leaves of Spotify's answer.
"""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import MagicMock

import pytest
import spotipy
from flask import Flask, g

from core import spotify_client as SC

ARTIST = "2yEwvVSSSUkcLeSTNyHKh8"


def _album(album_id):
    return {"id": album_id, "name": album_id, "album_type": "album", "artists": [{"id": ARTIST, "name": "TOOL"}],
            "release_date": "2001-05-15", "total_tracks": 13, "images": [], "external_urls": {}}


@pytest.fixture
def spotify():
    """a stand-in for api.spotify.com; ``answer`` is what album lists get"""
    state = {"answer": (200, {}, {"items": [_album("official")], "next": None}), "asked": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, headers, body = (200, {}, {"id": "x"})
            if "/albums" in self.path:
                state["asked"] += 1
                status, headers, body = state["answer"]
            data = json.dumps(body).encode()
            self.send_response(status)
            for name, value in {**headers, "Content-Length": str(len(data))}.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/"
    yield state
    server.shutdown()
    server.server_close()


@pytest.fixture
def client(spotify, monkeypatch):
    SC._clear_rate_limit()
    monkeypatch.setattr(SC, "_get_min_api_interval", lambda: 0)
    monkeypatch.setattr(SC, "get_metadata_cache", lambda: MagicMock(get_entity=lambda *a, **k: None))
    monkeypatch.setattr(SC, "get_cached_artist_album_items", lambda *a, **k: None)
    client = SC.SpotifyClient.__new__(SC.SpotifyClient)
    client.sp = spotipy.Spotify(auth="x", retries=0, status_forcelist=SC.SPOTIPY_KEEP_ANSWERS)
    client.sp.prefix = spotify["url"]
    client._free_meta_client = MagicMock(get_artist_albums_list=lambda *a: [_album("free")])
    monkeypatch.setattr(client, "is_spotify_authenticated", lambda: True)
    monkeypatch.setattr(client, "_free_installed", lambda: True)
    monkeypatch.setattr(client, "_free_selected", lambda: False)
    yield client
    SC._clear_rate_limit()


def _page(client):
    """what the artist page gets when it was opened from Spotify"""
    with Flask("t").test_request_context():
        g._spotify_free_ok = True
        return [a.id for a in client.get_artist_albums(ARTIST)]


def _background(client):
    return [a.id for a in client.get_artist_albums(ARTIST)]


def _run_out(spotify):
    spotify["answer"] = (429, {"Retry-After": "22069"},
                         {"error": {"status": 429, "message": "Quota exceeded", "reason": "QUOTA_EXCEEDED"}})


def test_running_out_pauses_only_the_album_lists(client, spotify):
    assert _page(client) == ["official"]
    _run_out(spotify)
    assert _background(client) == []
    assert not client.is_rate_limited()
    assert client.sp.artist(ARTIST) == {"id": "x"}
    assert 22000 < SC._album_lists_paused_until - time.time() <= 22069


def test_a_page_gets_its_albums_without_the_login(client, spotify):
    _run_out(spotify)
    assert _page(client) == ["free"]      # the call that runs out
    asked = spotify["asked"]
    assert _page(client) == ["free"]      # and the ones after it
    assert _background(client) == []      # background work has to opt in
    assert spotify["asked"] == asked


def test_the_pause_outlives_a_restart_and_ends(client, spotify, monkeypatch):
    _run_out(spotify)
    _background(client)
    spotify["answer"] = (200, {}, {"items": [_album("official")], "next": None})
    monkeypatch.setattr(SC, "_album_lists_paused_until", None)
    assert _background(client) == []
    SC._pause_album_lists(time.time() - 1)
    assert _background(client) == ["official"]


def test_signing_in_again_ends_it(client, spotify):
    _run_out(spotify)
    _background(client)
    SC.forget_refusals()
    assert not SC._album_lists_paused()


def test_an_ordinary_rate_limit_still_stops_everything_for_the_real_time(client, spotify):
    spotify["answer"] = (429, {"Retry-After": "7000"}, {"error": {"status": 429, "message": "API rate limit exceeded"}})
    assert _background(client) == []
    assert client.get_rate_limit_info()["retry_after"] == 7000
    assert not SC._album_lists_paused()


def test_a_server_error_is_no_rate_limit(client, spotify):
    # spotipy used to make a 429 of it, which cost a 4 hour ban
    spotify["answer"] = (503, {}, {"error": {"status": 503, "message": "Service unavailable"}})
    assert _background(client) == []
    assert not client.is_rate_limited()


def test_both_clients_keep_spotifys_answers():
    import inspect

    from core.metadata import registry
    for module in (SC, registry):
        source = inspect.getsource(module)
        assert source.count("spotipy.Spotify(") == source.count("status_forcelist=SPOTIPY_KEEP_ANSWERS")


# ── spotify.background_album_lists ──

@pytest.fixture
def limit(monkeypatch):
    from database.music_database import get_database
    get_database().delete_metadata(SC._ALBUM_LISTS_USED_KEY)
    get = SC.config_manager.get

    def of(value):
        monkeypatch.setattr(SC.config_manager, "get", lambda key, default=None: (
            value if key == "spotify.background_album_lists" else get(key, default)))
    yield of
    get_database().delete_metadata(SC._ALBUM_LISTS_USED_KEY)


def test_background_work_leaves_some_for_the_pages(client, spotify, limit):
    limit(2)
    assert [_background(client) for _ in range(3)] == [["official"], ["official"], []]
    assert spotify["asked"] == 2
    assert _page(client) == ["official"]


def test_what_pages_ask_for_counts_too(client, limit):
    limit(2)
    _page(client)
    _page(client)
    assert _background(client) == []


def test_the_count_starts_over_after_a_day(client, limit):
    from database.music_database import get_database
    limit(1)
    assert [_background(client) for _ in range(2)] == [["official"], []]
    get_database().set_metadata(SC._ALBUM_LISTS_USED_KEY, json.dumps({"used": 1, "resets": time.time() - 1}))
    assert _background(client) == ["official"]


@pytest.mark.parametrize("value", [0, None, "", "many"])
def test_there_is_no_limit_by_default(client, limit, value):
    limit(value)
    assert [_background(client) for _ in range(3)] == [["official"]] * 3


# ── discovery.pool_artists, discovery.pool_albums_per_artist ──

@pytest.mark.parametrize("value, size", [(None, 50), (10, 10), ("10", 10), ("x", 50), (0, 50), (-3, 1)])
def test_the_discovery_pools_size_is_a_setting(monkeypatch, value, size):
    from core import watchlist_scanner as WS
    monkeypatch.setattr(SC.config_manager, "get", lambda key, default=None: default if value is None else value)
    assert WS._pool_size("discovery.pool_artists", 50) == size


def test_the_refill_asks_for_that_many_artists(monkeypatch):
    from core import watchlist_scanner as WS
    monkeypatch.setattr(WS, "_pool_size", lambda key, default: 7)
    scanner = WS.WatchlistScanner.__new__(WS.WatchlistScanner)
    scanner._database = database = MagicMock()
    database.get_top_similar_artists.return_value = []
    monkeypatch.setattr(WS.WatchlistScanner, "_discovery_source_priority", lambda self: ["spotify"])
    for name in ("cache_discovery_recent_albums", "_backfill_deezer_pool_genres", "curate_discovery_playlists"):
        monkeypatch.setattr(WS.WatchlistScanner, name, lambda self, **kw: None)
    scanner.populate_discovery_pool(profile_id=1)
    assert database.get_top_similar_artists.call_args.kwargs["limit"] == 7


def test_a_pause_saved_with_a_wrong_clock_does_not_last_for_years(client, spotify, monkeypatch):
    from database.music_database import get_database

    get_database().set_metadata(SC._ALBUM_LISTS_KEY, str(time.time() + 86400 * 400))
    monkeypatch.setattr(SC, "_album_lists_paused_until", None)
    assert _page(client) == ["official"]


def test_a_wait_longer_than_a_day_is_a_day(client, spotify, monkeypatch):
    now = time.time()
    SC._album_list_quota_ran_out(spotipy.SpotifyException(
        429, -1, "", reason="QUOTA_EXCEEDED", headers={"Retry-After": "9000000"}))
    assert SC._album_lists_paused()
    assert SC._album_lists_paused_until <= now + 86400 + 5
