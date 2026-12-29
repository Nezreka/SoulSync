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
