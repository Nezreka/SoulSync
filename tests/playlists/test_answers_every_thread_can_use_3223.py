"""get_database() gives each thread a handle of its own. an answer kept for
"this handle" is thrown away by the next request and read again (#3223)."""

from __future__ import annotations

import sqlite3

from core.playlists import track_origin, uncatalogued


class Handle:
    def __init__(self, path, reads):
        self.database_path, self.reads = str(path), reads

    def _get_connection(self):
        self.reads.append(1)
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        return conn


def _library(path):
    with sqlite3.connect(path) as conn:
        conn.executescript("""CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name_key TEXT);
            INSERT INTO lib2_artists (name_key) VALUES ('beyoncé'), ('plain');""")
    return path


def test_the_accented_artists_are_read_once_for_all_threads(tmp_path):
    track_origin._fold_cache.update(at=0.0, db=None, map={})
    reads, other = [], []
    path = _library(tmp_path / "one.db")
    try:
        first = track_origin._accented_artist_keys(Handle(path, reads))
        assert first == {"beyonce": ["beyoncé"]}
        assert track_origin._accented_artist_keys(Handle(path, reads)) == first
        assert len(reads) == 1
        track_origin._accented_artist_keys(Handle(_library(tmp_path / "two.db"), other))
        assert len(other) == 1, "another library has its own artists"
    finally:
        track_origin._fold_cache.update(at=0.0, db=None, map={})


def test_the_allowed_stubs_are_read_once_for_all_threads(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(uncatalogued, "_read", lambda db: seen.append(db.database_path) or frozenset({"wing_it_1"}))
    uncatalogued.forget()
    try:
        for _ in range(3):
            assert uncatalogued.allowed_stub_ids(Handle(tmp_path / "one.db", [])) == {"wing_it_1"}
        assert len(seen) == 1
        uncatalogued.allowed_stub_ids(Handle(tmp_path / "two.db", []))
        assert len(seen) == 2
    finally:
        uncatalogued.forget()
