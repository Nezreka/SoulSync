"""#2291: listenbrainz gives this week's and last week's exploration the same
title. the rolling series reads the newer one, by the date listenbrainz made
it, not by whichever row was touched last."""

from __future__ import annotations

from core.listenbrainz_manager import ListenBrainzManager, _source_created
from core.playlists.sources.listenbrainz import ListenBrainzPlaylistSource

TITLE = "Weekly Exploration for bloop, week of 2026-11-09 Mon"


def test_the_newer_of_two_same_titled_weeks_is_the_series(tmp_path):
    mgr = ListenBrainzManager(str(tmp_path / "lb.db"), profile_id=1)
    conn = mgr._get_db_connection()
    conn.executemany(
        "INSERT INTO listenbrainz_playlists (playlist_mbid, title, playlist_type, profile_id, "
        "source_created, last_updated) VALUES (?, ?, 'created_for', 1, ?, ?)",
        [("this-week", TITLE, "2026-11-16T00:00:00", "2026-11-16 01:00:00"),
         # last week's copy, touched later by a refresh
         ("last-week", TITLE, "2026-11-09T00:00:00", "2026-11-16 02:00:00")])
    conn.commit()
    conn.close()
    src = ListenBrainzPlaylistSource(lambda: mgr)
    assert src._resolve_series_to_latest_mbid(mgr, "lb_weekly_exploration_bloop") == "this-week"


def test_the_jspf_date_is_kept():
    assert _source_created({"date": "2026-11-16T00:00:00+00:00"}) == "2026-11-16T00:00:00+00:00"
    assert _source_created({}) is None


def _two_at_once(monkeypatch, path, error=None):
    """another request adds the column after this one looked for it, or the
    column can't be added at all"""
    import sqlite3

    import core.listenbrainz_manager as lm

    real = sqlite3.connect

    class Cursor(sqlite3.Cursor):
        def execute(self, sql, *args):
            if sql.lstrip().startswith("ALTER TABLE"):
                if error:
                    raise sqlite3.OperationalError(error)
                other = real(path)
                other.execute(sql)
                other.commit()
                other.close()
            return super().execute(sql, *args)

    class Connection(sqlite3.Connection):
        def cursor(self, factory=Cursor):
            return super().cursor(factory)

    class Shim:
        def __getattr__(self, name):
            return getattr(sqlite3, name)

        @staticmethod
        def connect(p, **kw):
            return real(p, factory=Connection, **kw)

    monkeypatch.setattr(lm, "sqlite3", Shim())
    return real


def _before_the_column(path):
    import sqlite3
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE listenbrainz_playlists (id INTEGER PRIMARY KEY, playlist_mbid TEXT, title TEXT,"
                 " playlist_type TEXT, profile_id INTEGER)")
    conn.commit()
    conn.close()


def test_two_shelves_asked_for_at_once_both_open_after_an_update(tmp_path, monkeypatch):
    path = str(tmp_path / "lb.db")
    _before_the_column(path)
    real = _two_at_once(monkeypatch, path)
    ListenBrainzManager(path)
    conn = real(path)
    assert [r[1] for r in conn.execute("PRAGMA table_info(listenbrainz_playlists)")].count("source_created") == 1
    conn.close()


def test_a_column_that_cant_be_added_still_says_so(tmp_path, monkeypatch):
    import sqlite3

    import pytest
    path = str(tmp_path / "lb.db")
    _before_the_column(path)
    _two_at_once(monkeypatch, path, error="database or disk is full")
    with pytest.raises(sqlite3.OperationalError, match="full"):
        ListenBrainzManager(path)
