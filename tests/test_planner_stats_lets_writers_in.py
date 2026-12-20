"""The ANALYZE between scans leaves waiting writers a gap they can use.

The gap between two indexes was 50 ms, but a writer waiting on the lock sleeps
up to 100 ms between tries (sqlite's busy handler). With the disk busy (a
backup was running) each index held the lock 10-25 s and a writer could sleep
through every gap until its 30 s ran out: "database is locked"."""

from __future__ import annotations

import pytest

import database.music_database as mdb
from core.db_integrity import backup_lock
from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / "music.db"))
    mdb._planner_stats_last.pop(str(d.database_path), None)
    return d


def _record(monkeypatch):
    gaps = []
    monkeypatch.setattr(mdb, "_yield_to_writers", gaps.append)
    return gaps


def _each_index_takes(monkeypatch, seconds):
    clock = [0.0]

    def tick():
        clock[0] += seconds
        return clock[0]

    monkeypatch.setattr(mdb.time, "perf_counter", tick)


def test_the_gap_after_a_hold_outlasts_the_busy_handlers_sleep(db, monkeypatch):
    gaps = _record(monkeypatch)
    _each_index_takes(monkeypatch, 0.2)
    db.refresh_planner_stats(["lib2_tracks"])
    assert gaps and min(gaps) > 0.1


def test_a_slow_index_is_followed_by_a_longer_gap(db, monkeypatch):
    gaps = _record(monkeypatch)
    _each_index_takes(monkeypatch, 4.0)
    db.refresh_planner_stats(["lib2_tracks"])
    assert gaps and min(gaps) >= 2.0
    assert max(gaps) <= 5.0


def test_the_after_scan_refresh_waits_for_a_backup_to_end(db, monkeypatch):
    gaps = _record(monkeypatch)
    with backup_lock:
        db.refresh_planner_stats()
        assert gaps == []
    # skipping did not use up the 6-hour turn
    db.refresh_planner_stats()
    assert gaps


def test_named_tables_are_analyzed_even_during_a_backup(db, monkeypatch):
    gaps = _record(monkeypatch)
    with backup_lock:
        db.refresh_planner_stats(["lib2_tracks"])
    assert gaps
