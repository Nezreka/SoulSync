"""The after-scan ANALYZE runs at most every 6 hours.

A database update runs about hourly on a big library and each refresh
analyzed every catalogue index; under disk load one index held the write lock
up to ~54 s, and the writers queued behind it gave up with "database is
locked". Planner statistics barely move in an hour on a 1M-track library."""

from __future__ import annotations

import database.music_database as mdb
from database.music_database import MusicDatabase


def _analyzes(db, monkeypatch):
    seen = []
    real = db._get_connection

    def traced():
        conn = real()
        conn.set_trace_callback(lambda s: seen.append(s) if s.upper().startswith("ANALYZE") else None)
        return conn

    monkeypatch.setattr(db, "_get_connection", traced)
    return seen


def test_a_second_refresh_within_the_interval_skips(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "music.db"))
    clock = [1000.0]
    monkeypatch.setattr(mdb.time, "monotonic", lambda: clock[0])
    mdb._planner_stats_last.pop(str(db.database_path), None)
    seen = _analyzes(db, monkeypatch)
    db.refresh_planner_stats()
    first = len(seen)
    assert first > 0
    clock[0] += 3600
    db.refresh_planner_stats()
    assert len(seen) == first
    clock[0] += mdb._PLANNER_STATS_MIN_INTERVAL
    db.refresh_planner_stats()
    assert len(seen) > first


def test_named_tables_are_always_analyzed(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "music.db"))
    clock = [1000.0]
    monkeypatch.setattr(mdb.time, "monotonic", lambda: clock[0])
    mdb._planner_stats_last.pop(str(db.database_path), None)
    seen = _analyzes(db, monkeypatch)
    db.refresh_planner_stats()
    first = len(seen)
    db.refresh_planner_stats(["lib2_tracks"])
    assert len(seen) > first


def test_the_throttle_is_per_database(tmp_path, monkeypatch):
    a = MusicDatabase(str(tmp_path / "a.db"))
    b = MusicDatabase(str(tmp_path / "b.db"))
    monkeypatch.setattr(mdb.time, "monotonic", lambda: 1000.0)
    for d in (a, b):
        mdb._planner_stats_last.pop(str(d.database_path), None)
    a.refresh_planner_stats()
    seen = _analyzes(b, monkeypatch)
    b.refresh_planner_stats()
    assert seen
