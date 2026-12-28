"""The scheduled backup leaves the disk room for the running server.

A 27 GB database was copied in one unbroken step: the disk sat at 100 % with
10 s reads, and writers gave up with "database is locked" for minutes."""

from __future__ import annotations

import inspect
import sqlite3

import pytest

import core.db_integrity as dbi


@pytest.fixture
def paths(tmp_path, monkeypatch):
    src, dst = str(tmp_path / "src.db"), str(tmp_path / "dst.db")
    conn = sqlite3.connect(src)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.executemany("INSERT INTO t (v) VALUES (?)", [("x" * 2000,) for _ in range(200)])
    conn.commit()
    conn.close()
    monkeypatch.setattr(dbi, "_GENTLE_STEP_PAGES", 10)
    return src, dst


def _rows(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        conn.close()


def test_each_step_reaches_the_disk_and_is_followed_by_a_pause(paths, monkeypatch):
    events = []
    real_fsync = dbi.os.fsync
    monkeypatch.setattr(dbi.os, "fsync", lambda fd: (events.append("sync"), real_fsync(fd)))
    monkeypatch.setattr(dbi.time, "sleep", lambda s: events.append("pause"))
    dbi.safe_backup(*paths, gentle=True)
    assert events.count("pause") > 5
    assert events == ["sync", "pause"] * events.count("pause") + ["sync"]
    assert _rows(paths[1]) == 200


def test_writes_during_the_copy_go_through_and_do_not_restart_it(paths, monkeypatch):
    src, dst = paths
    done = []
    writer = sqlite3.connect(src, timeout=0)

    def write(_seconds):
        writer.execute("INSERT INTO t (v) VALUES ('during')")
        writer.commit()

    monkeypatch.setattr(dbi.time, "sleep", write)
    dbi.safe_backup(src, dst, gentle=True,
                    progress=lambda stage, n, _total: done.append(n) if stage == "copy" else None)
    writer.close()
    assert len(done) > 5
    assert done == sorted(done) and len(set(done)) == len(done)
    assert _rows(dst) == 200      # one snapshot: the moment it started
    assert _rows(src) > 200


def test_a_rollback_journal_source_is_copied_in_one_go(paths, monkeypatch):
    src, dst = paths
    conn = sqlite3.connect(src)
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.close()
    monkeypatch.setattr(dbi.time, "sleep", lambda s: pytest.fail("a paused copy would hold writers up"))
    dbi.safe_backup(src, dst, gentle=True)
    assert _rows(dst) == 200


def test_a_failed_gentle_copy_leaves_nothing_behind(paths, monkeypatch):
    def full(_fd):
        raise OSError("No space left on device")

    monkeypatch.setattr(dbi.os, "fsync", full)
    with pytest.raises(OSError):
        dbi.safe_backup(*paths, gentle=True)
    assert not dbi.os.path.exists(paths[1])


def test_the_scheduled_backup_is_gentle():
    from core.automation.handlers import maintenance
    assert "gentle=True" in inspect.getsource(maintenance._backup_db_at)


def test_pressure_can_yield_only_a_bounded_amount_during_the_copy(paths, monkeypatch):
    from types import SimpleNamespace
    from core import backup_jobs
    from core.background_work import governor
    costs, pauses = [], []
    busy = SimpleNamespace(pressed=lambda cost: costs.append(cost) or "buffering")
    monkeypatch.setattr(governor, "current_governor", lambda: busy)
    monkeypatch.setattr(backup_jobs, "time", SimpleNamespace(
        monotonic=dbi.time.monotonic, sleep=pauses.append))
    monkeypatch.setattr(dbi.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(dbi, "_GENTLE_STEP_PAGES", 1)
    backup_jobs.snapshot(*paths, gentle=True)
    assert costs == [governor.HEAVY] * 100
    assert pauses == [0.1] * 100
    assert _rows(paths[1]) == 200

def test_only_a_recent_idle_sample_shortens_fast_backup_steps(monkeypatch):
    from core.background_work import governor
    from types import SimpleNamespace
    p = governor.Pressure(at=1000)
    monitor = SimpleNamespace(pressure=p, pressed=lambda _: None)
    monkeypatch.setattr(dbi.time, "time", lambda: 1001)
    assert dbi._step_delay(0.08, monitor) == 0.04
    assert dbi._step_delay(0.11, monitor) == 0.11
    assert dbi._step_delay(0.08, None) == 0.08
    for field, value in (("playing", 1), ("games", 1), ("transcodes", 1), ("cpu", 95),
                         ("free_memory", 0.01), ("stalled_at", 999), ("at", 900)):
        monitor.pressure = governor.Pressure(at=1000)
        setattr(monitor.pressure, field, value)
        assert dbi._step_delay(0.08, monitor) == 0.08


def test_busy_wal_snapshot_tracks_peak_and_reusable_space(paths, monkeypatch, caplog):
    import logging
    from core import backup_jobs
    sizes = iter([10, 99, 30, 20])
    monkeypatch.setattr(backup_jobs, "_wal_size", lambda _: next(sizes, 12))
    with caplog.at_level(logging.INFO):
        backup_jobs.snapshot(*paths, gentle=True)
    assert "sampled peak 99, initial 10" in caplog.text
    assert "reusable bytes" in caplog.text
    assert _rows(paths[1]) == 200
