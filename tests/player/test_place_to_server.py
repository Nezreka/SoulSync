"""where you are in a film goes to plex or jellyfin too, so their own apps go on from there.
it asked for a function that isn't there, and a debug line was all that said so"""

import sqlite3
from types import SimpleNamespace

import pytest

from core.player import watched
from core.video import metadata as med
from core.video import sources, watch_scope


class _Db:
    def __init__(self, path, server):
        self.path, self.server = path, server

    def _get_connection(self):
        return sqlite3.connect(self.path)

    def poster_set_target(self, kind, ident):
        return {"server_source": self.server, "server_id": f"{kind}-{ident}"}


@pytest.fixture
def film(tmp_path, monkeypatch):
    path = str(tmp_path / "v.db")
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE movies (id INTEGER PRIMARY KEY, view_offset_ms INTEGER, last_viewed_at TEXT);
            CREATE TABLE video_watch_state (profile_id INTEGER, kind TEXT, item_id INTEGER, play_count INTEGER,
                last_viewed_at TEXT, view_offset_ms INTEGER, UNIQUE (profile_id, kind, item_id));
            INSERT INTO movies (id) VALUES (3);
        """)
    import api.video as video_api
    monkeypatch.setattr(video_api, "get_video_db", lambda: _Db(path, "plex"))
    monkeypatch.setattr(watched, "_progress_push_last", {})
    told = []
    server = SimpleNamespace(server_name="plex", set_progress=lambda ident, ms, **kw: told.append((ident, ms)) or {"ok": True})
    monkeypatch.setattr(sources, "get_active_video_source", lambda: server)
    monkeypatch.setattr(watch_scope, "current_watcher", lambda: watch_scope.SHARED)
    return SimpleNamespace(path=path, told=told, server=server)


def _at(seconds, of=6000):
    return watched.sync_progress("movie", "3", seconds, of, spawn=lambda fn: fn())


def test_the_server_hears_where_you_are(film):
    assert _at(1200) is True
    assert film.told == [("movie-3", 1_200_000)]
    with sqlite3.connect(film.path) as conn:
        assert conn.execute("SELECT view_offset_ms FROM movies").fetchone() == (1_200_000,)


def test_the_credits_are_the_watched_marks(film):
    """a place that came after the mark put the film back on continue watching"""
    assert _at(5700) is False
    assert film.told == []


def test_a_profile_plays_on_its_own_account(film, monkeypatch):
    from core.video import member_watch
    asked = []
    monkeypatch.setattr(member_watch, "member_source", lambda token, db=None: asked.append(token) or film.server)
    monkeypatch.setattr(watch_scope, "current_watcher", lambda: watch_scope.Watcher(rows=4, token="tok"))
    assert _at(1200) is True
    assert asked == ["tok"] and film.told == [("movie-3", 1_200_000)]
    # without an account of its own nobody else's is touched
    watched._progress_push_last.clear()
    monkeypatch.setattr(watch_scope, "current_watcher", lambda: watch_scope.Watcher(rows=4))
    assert _at(1300) is True
    assert len(film.told) == 1


def test_another_server_than_the_titles_is_left_alone(film):
    film.server.server_name = "jellyfin"
    assert med.push_place(_Db(film.path, "plex"), "movie", 3, 1000) is False
    assert film.told == []


def test_jellyfin_keeps_it_for_the_user(monkeypatch):
    """an api key's session is nobody's: /Sessions/Playing/Stopped moved no one's place"""
    import requests
    sent = []
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.append((url, kw["params"], kw["json"]))
                        or SimpleNamespace(raise_for_status=lambda: None))
    jf = SimpleNamespace(uid="u1", _jf=lambda: ("http://jf", {}))
    assert sources.JellyfinVideoSource.set_progress(jf, "abc", 61_000) == {"ok": True}
    assert sent == [("http://jf/UserItems/abc/UserData", {"userId": "u1"}, {"PlaybackPositionTicks": 610_000_000})]
