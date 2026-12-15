"""The popularity backfill finds its rows before it takes the write lock.

``similar_artists`` matches a candidate by ``LOWER(similar_artist_name)``,
which no index serves, so the UPDATE read the whole profile (~1M rows here)
with the write lock held: 1 s idle, 8-10 s under load, once per artist.
The rows are now looked up with a plain read and updated by id."""

from __future__ import annotations

from database.music_database import MusicDatabase


def _db(tmp_path):
    db = MusicDatabase(str(tmp_path / "music.db"))
    with db._get_connection() as conn:
        rows = [("seed1", "Some Band", 1), ("seed2", "SOME BAND", 1), ("seed3", "some band", 2),
                ("seed4", "Other Band", 1)]
        conn.executemany(
            "INSERT INTO similar_artists (source_artist_id, similar_artist_name, profile_id) "
            "VALUES (?, ?, ?)", rows)
        conn.commit()
    return db


def _pops(db):
    with db._get_connection() as conn:
        return {(r[0], r[1]): r[2] for r in conn.execute(
            "SELECT similar_artist_name, profile_id, popularity FROM similar_artists")}


def test_every_row_of_the_name_in_the_profile_is_updated(tmp_path):
    db = _db(tmp_path)
    assert db.update_similar_artist_popularity("some BAND", 61.6, profile_id=1) == 2
    assert _pops(db) == {("Some Band", 1): 62, ("SOME BAND", 1): 62,
                         ("some band", 2): 0, ("Other Band", 1): 0}


def test_an_unknown_name_or_bad_value_updates_nothing(tmp_path):
    db = _db(tmp_path)
    assert db.update_similar_artist_popularity("Nobody", 50) == 0
    assert db.update_similar_artist_popularity("Some Band", "n/a") == 0
    assert set(_pops(db).values()) == {0}


def test_the_write_names_rows_by_id(tmp_path, monkeypatch):
    db = _db(tmp_path)
    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(seen.append)
        return conn

    monkeypatch.setattr(db, "_get_connection", traced)
    db.update_similar_artist_popularity("Some Band", 40, profile_id=1)
    writes = [s for s in seen if s.lstrip().upper().startswith("UPDATE")]
    assert writes and all("id IN" in w for w in writes)
