"""sqlite gets statistics for every index that matters, and keeps them fresh.

the planner stats only ever got refreshed after a one-time norm backfill. an
index added after that (idx_tracks_source_owner, sept 19) had none, and an
index without stats looks like it narrows an equality to ~10 rows. so
`server_source = 'plex'` (every row on a one-server install) looked like the
best way to find a track, and every title search walked all 300k tracks:
1.4 s per missing track in a watchlist scan, 32 ms once analyzed.
"""

import inspect
import sqlite3

import pytest

from database.music_database import MusicDatabase, _planner_stats_threads


@pytest.fixture()
def db(tmp_path):
    # Library v2 port: the catalogue the matchers search is lib2_*
    d = MusicDatabase(database_path=str(tmp_path / "music.db"))
    c = sqlite3.connect(str(d.database_path))
    c.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (1, 'Artist One', 'artist one')")
    c.execute("INSERT INTO lib2_albums (id, primary_artist_id, title) VALUES (10, 1, 'Album')")
    c.executemany(
        "INSERT INTO lib2_tracks (id, album_id, title, server_source) VALUES (?, 10, ?, 'plex')",
        [(1000 + i, f"Song {i}") for i in range(3000)])
    c.commit()
    c.close()
    return d


def _forget_stats_for(db, index):
    c = sqlite3.connect(str(db.database_path))
    c.execute("ANALYZE lib2_tracks")
    c.execute("DELETE FROM sqlite_stat1 WHERE idx = ?", (index,))
    c.commit()
    c.close()


def test_an_unanalyzed_index_is_found(db):
    _forget_stats_for(db, "idx_lib2_tracks_album")
    c = sqlite3.connect(str(db.database_path))
    assert "lib2_tracks" in MusicDatabase._tables_missing_planner_stats(c.cursor())
    c.close()


def test_small_tables_are_left_alone(tmp_path):
    d = MusicDatabase(database_path=str(tmp_path / "small.db"))
    c = sqlite3.connect(str(d.database_path))
    assert MusicDatabase._tables_missing_planner_stats(c.cursor()) == []
    c.close()


def test_the_boot_kick_analyzes_a_table_with_an_unanalyzed_index(db):
    _forget_stats_for(db, "idx_lib2_tracks_album")
    db._kick_planner_stats_thread()
    t = _planner_stats_threads.get(str(db.database_path))
    assert t is not None
    t.join(timeout=30)
    assert not t.is_alive()

    c = sqlite3.connect(str(db.database_path))
    assert MusicDatabase._tables_missing_planner_stats(c.cursor()) == []
    c.close()


def test_nothing_to_analyze_starts_no_thread(db):
    db.refresh_planner_stats()
    _planner_stats_threads.pop(str(db.database_path), None)
    db._kick_planner_stats_thread()
    assert str(db.database_path) not in _planner_stats_threads


def test_refresh_is_sampled():
    src = inspect.getsource(MusicDatabase.refresh_planner_stats)
    assert 'conn.execute(f"PRAGMA analysis_limit = {_PLANNER_ANALYSIS_LIMIT}")' in src


def test_init_kicks_the_check():
    src = inspect.getsource(MusicDatabase._initialize_database_once)
    assert "\n        self._kick_planner_stats_thread()\n" in src.replace("\r\n", "\n")


def test_a_finished_scan_refreshes_the_stats():
    from core.database_update_worker import DatabaseUpdateWorker

    calls = []

    class FakeDb:
        def refresh_planner_stats(self):
            calls.append("stats")

    w = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
    w.callbacks = {"finished": [lambda *a: calls.append("finished")]}
    w.post_scan_hook = None
    w.database = FakeDb()
    w._emit_finished(0, 0, 0, 0, 0)
    assert calls == ["stats", "finished"]


def test_a_without_rowid_table_is_not_flagged_forever(tmp_path):
    """sqlite files a WITHOUT ROWID table's primary key stats under the table
    name, so its sqlite_autoindex never shows up in sqlite_stat1. reading that
    as unanalyzed re-analyzed track_credits on every boot."""
    c = sqlite3.connect(str(tmp_path / "wr.db"))
    c.execute("CREATE TABLE credits (track_id TEXT, name TEXT, PRIMARY KEY (track_id, name)) WITHOUT ROWID")
    c.execute("CREATE INDEX idx_credits_name ON credits (name)")
    c.executemany("INSERT INTO credits VALUES (?, ?)", [(str(i), f"n{i % 50}") for i in range(2000)])
    c.commit()
    assert MusicDatabase._tables_missing_planner_stats(c.cursor()) == ["credits"]
    c.execute("ANALYZE credits")
    c.commit()
    assert MusicDatabase._tables_missing_planner_stats(c.cursor()) == []
    c.close()


def test_a_worker_without_a_database_finishes_quietly(monkeypatch):
    import core.database_update_worker as mod
    from core.database_update_worker import DatabaseUpdateWorker

    warned = []
    monkeypatch.setattr(mod.logger, "warning", lambda *a, **k: warned.append(a))
    w = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
    w.callbacks = {"finished": []}
    w.post_scan_hook = None
    w._emit_finished(0, 0, 0, 0, 0)
    assert warned == []


def test_an_empty_partial_index_is_not_missing_stats(db):
    """ANALYZE writes no row for a partial index that matches nothing; it must
    not look unanalyzed forever and re-analyze the table on every boot."""
    c = db._get_connection()
    c.execute("CREATE INDEX idx_test_sparse ON lib2_tracks(track_artist) WHERE track_artist IS NOT NULL")
    c.execute("ANALYZE lib2_tracks")
    c.commit()
    assert MusicDatabase._tables_missing_planner_stats(c.cursor()) == []
    # once it covers rows and has no stats yet, it counts again
    c.execute("UPDATE lib2_tracks SET track_artist='Guest' WHERE id=(SELECT MIN(id) FROM lib2_tracks)")
    c.execute("DELETE FROM sqlite_stat1 WHERE idx='idx_test_sparse'")
    c.commit()
    assert "lib2_tracks" in MusicDatabase._tables_missing_planner_stats(c.cursor())


# ── the write lock (dec 3 2026) ──────────────────────────────────────────────
#
# ANALYZE takes the write lock when it starts and keeps it to the end. a whole
# table at once (lib2_tracks: 32 indexes) held every writer 4-41 s after each
# scan on the live library; one index at a time keeps each hold to one index.

def _stat_rows(path, table):
    c = sqlite3.connect(path)
    try:
        return sorted(c.execute("SELECT idx, stat FROM sqlite_stat1 WHERE tbl=?", (table,)).fetchall())
    finally:
        c.close()


def test_the_lock_is_free_between_indexes(db, monkeypatch):
    import database.music_database as mdb
    from tests.write_lock_guard import LockProbe

    path = str(db.database_path)
    probe = LockProbe(path)
    monkeypatch.setattr(mdb, "_yield_to_writers", probe)
    db.refresh_planner_stats(["lib2_tracks"])

    c = sqlite3.connect(path)
    indexes = c.execute('PRAGMA index_list("lib2_tracks")').fetchall()
    c.close()
    assert len(indexes) > 5
    # one hold per index, and the lock free after each
    assert len(probe.held) == len(indexes)
    assert probe.held == [False] * len(indexes)


def test_one_index_at_a_time_writes_what_a_table_pass_writes(db, tmp_path):
    import shutil

    from database.music_database import _PLANNER_ANALYSIS_LIMIT

    path = str(db.database_path)
    db.refresh_planner_stats(["lib2_tracks"])
    per_index = _stat_rows(path, "lib2_tracks")

    copy = str(tmp_path / "copy.db")
    src = sqlite3.connect(path)
    src.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    src.close()
    shutil.copyfile(path, copy)
    c = sqlite3.connect(copy)
    c.execute("DELETE FROM sqlite_stat1")
    c.execute(f"PRAGMA analysis_limit = {_PLANNER_ANALYSIS_LIMIT}")
    c.execute("ANALYZE lib2_tracks")
    c.commit()
    c.close()
    assert per_index and per_index == _stat_rows(copy, "lib2_tracks")


def test_a_table_without_indexes_is_analyzed_whole(tmp_path):
    c = sqlite3.connect(str(tmp_path / "plain.db"))
    c.execute("CREATE TABLE plain (x)")
    c.execute("CREATE TABLE keyed (x)")
    c.execute("CREATE INDEX idx_keyed_x ON keyed (x)")
    assert MusicDatabase._planner_stats_targets(c, ["plain", "keyed"]) == ["plain", "idx_keyed_x"]
    c.close()
