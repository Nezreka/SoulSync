"""the video database keeps its connections open between calls, like music and
games. a new one for every call cost 2.4 ms each, 8.7 on a busy server, with up
to 37 of them for one page, and every save waited for the disk: once for the
commit, and again when the last connection closed and the wal was folded in."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from database import connection_pool, video_database
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    return VideoDatabase(database_path=str(tmp_path / "video_library.db"))


def _pragma(conn, name):
    return conn.execute(f"PRAGMA {name}").fetchone()[0]


def test_a_page_of_calls_opens_nothing_new(db, monkeypatch):
    db.connect().close()
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: opened.append(a[0]) or real(*a, **kw))
    for n in range(20):
        db.set_setting("movies_path", f"/media/{n}")
        assert db.get_setting("movies_path") == f"/media/{n}"
    assert opened == []


def test_a_save_does_not_wait_for_the_disk(db):
    """synchronous is per connection and starts at FULL: every one sets it"""
    held = [db.connect() for _ in range(3)]
    try:
        for conn in held:
            assert _pragma(conn, "journal_mode") == "wal" and _pragma(conn, "synchronous") == 1
            assert _pragma(conn, "foreign_keys") == 1 and _pragma(conn, "busy_timeout") == 30000
    finally:
        for conn in held:
            conn.close()


def test_an_unreadable_file_is_let_go_before_it_is_moved(db, monkeypatch):
    """windows won't rename a file something holds open, and that something can
    be a connection kept from before"""
    path = str(db.database_path)
    db.connect().close()
    assert connection_pool._idle.get(path)
    real_get, asked, kept = db._get_connection, [], []

    def damaged_once():
        asked.append(1)
        if len(asked) == 1:
            raise sqlite3.DatabaseError("file is not a database")
        return real_get()

    real_rename = Path.rename

    def rename(self, target):
        kept.append(len(connection_pool._idle.get(path, [])))
        return real_rename(self, target)

    monkeypatch.setattr(db, "_get_connection", damaged_once)
    monkeypatch.setattr(Path, "rename", rename)
    db._open_or_set_aside().close()
    assert kept and not any(kept)
    assert list(db.database_path.parent.glob("video_library.db.unreadable-*"))


def test_the_path_is_the_same_however_it_was_written(tmp_path):
    """the pool keeps them by path: /config//video.db is the same database"""
    first = VideoDatabase(str(tmp_path / "video_library.db"))
    again = VideoDatabase(f"{tmp_path}//./video_library.db")
    assert first.database_path == again.database_path
    first.connect().close()
    assert connection_pool._idle.get(str(again.database_path))
    assert video_database.connection_pool is connection_pool
