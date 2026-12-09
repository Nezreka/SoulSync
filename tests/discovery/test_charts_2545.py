"""#2545: a chart song carries deezer's album and explicit flag, so a wishlist
add or a download files it on its real album, and a kids profile's chart
leaves explicit songs out. a profile that can't get music hears clips only."""

from __future__ import annotations

import sqlite3

import pytest

from core.discovery import charts as C


class Res:
    def __init__(self, body):
        self._body, self.status_code = body, 200

    def json(self):
        return self._body


class DeezerHttp:
    def get(self, url, timeout=None, headers=None):
        if "/user/" in url:
            return Res({"data": [{"id": 11, "title": "Top France"}]})
        if "/playlist/" in url:
            return Res({"data": [
                {"id": 101, "title": "Clean", "explicit_lyrics": False, "artist": {"name": "A"},
                 "album": {"id": 555, "title": "LP", "cover_medium": "http://img"}},
                {"id": 102, "title": "Rude", "explicit_lyrics": True, "artist": {"name": "B"},
                 "album": {"id": 556, "title": "EP", "cover_medium": "http://img"}},
                {"id": 103, "title": "Unknown", "artist": {"name": "C"}, "album": {}},
            ]})
        raise AssertionError(url)


@pytest.fixture(autouse=True)
def fresh_cache():
    C._deezer_lists.update(at=0.0, by_code={})
    yield
    C._deezer_lists.update(at=0.0, by_code={})
    for state in (C._running, C._fetched, C._published, C._deezer_missed):
        state.clear()


def test_a_deezer_song_carries_its_album_id_and_explicit_flag():
    src, rows, _pid = C.fetch("fr", "songs", DeezerHttp())
    assert src == "deezer"
    assert [(r["album_id"], r["explicit"]) for r in rows] == [("555", 0), ("556", 1), (None, None)]


def test_they_are_stored_and_read_back():
    conn = sqlite3.connect(":memory:")
    _src, rows, pid = C.fetch("fr", "songs", DeezerHttp())
    C.store(conn, "fr", "songs", "deezer", rows, pid, day="2026-12-09")
    got = C.read(conn, "fr", "songs")["rows"]
    # explicit reads as true / false / unknown, never an invented false
    assert [(r["album_id"], r["explicit"]) for r in got] == [("555", False), ("556", True), (None, None)]


def test_an_older_chart_table_gains_the_album_and_explicit_columns():
    conn = sqlite3.connect(":memory:")
    conn.execute("""CREATE TABLE chart_entries (source TEXT, region TEXT, kind TEXT, day TEXT, rank INTEGER,
                    row_key TEXT, title TEXT, artist TEXT, album TEXT, image TEXT, deezer_id TEXT,
                    apple_id TEXT, owned INTEGER, file_path TEXT, PRIMARY KEY (source, region, kind, day, rank))""")
    C.ensure_tables(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chart_entries)")}
    assert {"album_id", "explicit"} <= cols


def test_the_kids_guard_drops_an_explicit_chart_song():
    from api import content_guard
    _src, rows, pid = C.fetch("fr", "songs", DeezerHttp())
    conn = sqlite3.connect(":memory:")
    C.store(conn, "fr", "songs", "deezer", rows, pid, day="2026-12-09")
    payload = {"rows": C.read(conn, "fr", "songs")["rows"]}
    # the same walk /api/discover/* gets for a hide_explicit profile
    kept = content_guard._drop_explicit(payload, None)
    assert [r["title"] for r in kept["rows"]] == ["Clean", "Unknown"]


# ── stream-track: clips only for a profile that can't get music ─────────────

pytest.importorskip("flask")


@pytest.fixture()
def stream_client(monkeypatch):
    import web_server
    seen = {}

    def fake_search(**kwargs):
        seen.update(kwargs)
        return {"username": "deezer_preview", "filename": "1", "preview": True}

    monkeypatch.setattr(web_server._search_stream, "stream_search_track", fake_search)
    monkeypatch.setattr(web_server, "_get_deezer_client", lambda: "deezer-client")
    web_server.app.config["TESTING"] = True
    return web_server.app.test_client(), seen


def _ask(http):
    return http.post("/api/enhanced-search/stream-track",
                     json={"track_name": "Rude", "artist_name": "B"})


def test_a_profile_that_cant_get_music_asks_for_clips_only(stream_client, monkeypatch):
    http, seen = stream_client
    monkeypatch.setattr("core.permissions.map_refuses",
                        lambda perm, value=None: perm == "music.get")
    assert _ask(http).status_code == 200
    assert seen["clips_only"] is True
    # the clip needs deezer whatever the stream source setting says
    assert seen["deezer_client"] == "deezer-client"


def test_a_profile_that_can_get_music_streams_as_before(stream_client, monkeypatch):
    http, seen = stream_client
    monkeypatch.setattr("core.permissions.map_refuses", lambda perm, value=None: False)
    assert _ask(http).status_code == 200
    assert seen["clips_only"] is False
