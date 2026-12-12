"""#2613: right after a redeploy every page crawled while the library upgrade
ran. two things on its log were ours to fix: the deezer genre backfill read
the whole metadata cache twice on every boot (18s and 67s), on top of the
upgrade, and the dashboard's tile pictures read the whole wishlist twice."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.metadata.cache import MetadataCache


class _Db:
    def __init__(self, path):
        self.path = str(path)
        self.meta = {}
        conn = self._get_connection()
        conn.execute("""CREATE TABLE metadata_cache_entities (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, entity_type TEXT,
            entity_id TEXT, name TEXT, artist_name TEXT, artist_id TEXT,
            genres TEXT, raw_json TEXT)""")
        conn.commit()
        conn.close()

    def _get_connection(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def get_metadata(self, key):
        return self.meta.get(key)

    def set_metadata(self, key, value):
        self.meta[key] = value

    def add_album(self, artist, genres_json):
        conn = self._get_connection()
        conn.execute(
            "INSERT INTO metadata_cache_entities (source, entity_type, entity_id, name, "
            "artist_name, artist_id, genres, raw_json) VALUES ('deezer','album','x','a',?,'',"
            "'[]',?)", (artist, json.dumps(genres_json)))
        conn.commit()
        conn.close()

    def add_artist(self, name):
        conn = self._get_connection()
        conn.execute(
            "INSERT INTO metadata_cache_entities (source, entity_type, entity_id, name, genres) "
            "VALUES ('deezer','artist',?,?,'[]')", (name, name))
        conn.commit()
        conn.close()

    def genres(self, entity_type, name_col, name):
        conn = self._get_connection()
        row = conn.execute(f"SELECT genres FROM metadata_cache_entities WHERE entity_type=? "
                           f"AND {name_col}=?", (entity_type, name)).fetchone()
        conn.close()
        return json.loads(row[0])


@pytest.fixture
def cache(tmp_path, monkeypatch):
    db = _Db(tmp_path / "m.db")
    c = MetadataCache.__new__(MetadataCache)
    monkeypatch.setattr(c, "_get_db", lambda: db)
    return c, db


def _no_wait(_db):
    return None


def test_the_backfill_fills_album_and_artist_genres(cache):
    c, db = cache
    db.add_album("Band", {"genres": {"data": [{"name": "Rock"}]}})
    db.add_artist("Band")
    assert c.backfill_deezer_album_genres(wait=_no_wait) == 2
    assert db.genres("album", "artist_name", "Band") == ["Rock"]
    assert db.genres("artist", "name", "Band") == ["Rock"]


def test_the_next_boot_only_reads_what_was_added_since(cache):
    c, db = cache
    db.add_album("Nobody", {"title": "no genres anywhere"})
    assert c.backfill_deezer_album_genres(wait=_no_wait) == 0
    mark = db.meta[MetadataCache.DEEZER_GENRE_BACKFILL_MARK]
    assert int(mark) == 1

    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn
    db._get_connection = traced
    # nothing new: no album gets genres, and the artist pass never runs
    assert c.backfill_deezer_album_genres(wait=_no_wait) == 0
    assert not any("entity_type = 'artist'" in q for q in seen)

    db._get_connection = real
    db.add_album("Late", {"genres": {"data": [{"name": "Jazz"}]}})
    db.add_artist("Late")
    assert c.backfill_deezer_album_genres(wait=_no_wait) == 2
    assert db.genres("artist", "name", "Late") == ["Jazz"]


def test_it_waits_for_the_library_upgrade(cache):
    c, db = cache
    db.add_album("Band", {"genres": {"data": [{"name": "Rock"}]}})
    order = []

    def wait(_db):
        order.append("waited")

    real = db._get_connection

    def traced():
        order.append("read")
        return real()
    db._get_connection = traced
    c.backfill_deezer_album_genres(wait=wait)
    assert order[0] == "waited"


def test_the_upgrade_wait_polls_until_it_finishes(monkeypatch):
    import core.library2.migration_gate as gate
    states = iter([True, True, False])
    monkeypatch.setattr(gate, "migration_required", lambda _db: next(states))
    slept = []
    monkeypatch.setattr("time.sleep", slept.append)
    MetadataCache._wait_for_library_upgrade(object(), poll_seconds=7)
    assert slept == [7, 7]


def test_the_dashboard_tiles_read_the_wishlist_once():
    from core.dashboard_tiles import wished_sleeves, wishlist_facts

    class Db:
        calls = 0

        def get_wishlist_tracks(self, profile_id=1):
            Db.calls += 1
            return []

    db = Db()
    tracks = db.get_wishlist_tracks(profile_id=1)
    wished_sleeves(db, 1, tracks=tracks)
    wishlist_facts(db, 1, tracks=tracks)
    assert Db.calls == 1
