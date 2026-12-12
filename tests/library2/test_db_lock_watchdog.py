"""The write-lock watchdog (core/db_lock_watchdog.py).

The production symptom this exists for: every writer in the process fails with
``database is locked`` after its full busy timeout, and the log names only the
victims. These tests pin that the probe actually detects a held write lock and
that the dump is emitted once per incident rather than once per tick.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing

from core import db_lock_watchdog


def _hold_write_lock(db):
    """Open a connection that owns the write lock until it is closed."""
    conn = db._get_connection()
    conn.execute("PRAGMA busy_timeout = 0")
    conn.execute("BEGIN IMMEDIATE")
    return conn


def test_probe_succeeds_on_a_free_database(legacy_db):
    assert db_lock_watchdog.probe_write_lock(legacy_db) is True


def test_probe_detects_a_held_write_lock(legacy_db):
    holder = _hold_write_lock(legacy_db)
    try:
        assert db_lock_watchdog.probe_write_lock(legacy_db, timeout_ms=50) is False
    finally:
        holder.rollback()
        holder.close()


def test_probe_writes_nothing(legacy_db):
    """It asks for the lock with BEGIN IMMEDIATE and rolls back — a pure read
    of the lock state, never a mutation of the database it is watching."""
    with closing(legacy_db._get_connection()) as conn:
        before = conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0]

    assert db_lock_watchdog.probe_write_lock(legacy_db) is True

    with closing(legacy_db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0] == before


def test_probe_stays_quiet_when_the_database_is_unreachable(legacy_db, monkeypatch):
    """A probe failure is not evidence of a lock, and must never be reported
    as one — the watchdog exists to reduce noise, not add it."""

    def _boom():
        raise sqlite3.OperationalError("unable to open database file")

    monkeypatch.setattr(legacy_db, "_get_connection", _boom, raising=False)

    assert db_lock_watchdog.probe_write_lock(legacy_db) is True


def test_watchdog_dumps_once_per_incident_not_once_per_tick(legacy_db):
    clock = {"t": 0.0}
    dumps = []

    count = db_lock_watchdog.run_watchdog(
        legacy_db,
        interval_seconds=0,
        cooldown_seconds=300,
        probe=lambda: False,
        report=lambda: dumps.append(clock["t"]),
        now=lambda: clock["t"],
        max_iterations=5,
    )

    assert count == 1
    assert len(dumps) == 1


def test_watchdog_dumps_again_after_the_cooldown(legacy_db):
    clock = {"t": 0.0}
    dumps = []

    def _report():
        dumps.append(clock["t"])
        clock["t"] += 301  # the next tick is past the cooldown

    count = db_lock_watchdog.run_watchdog(
        legacy_db,
        interval_seconds=0,
        cooldown_seconds=300,
        probe=lambda: False,
        report=_report,
        now=lambda: clock["t"],
        max_iterations=3,
    )

    assert count == 3


def test_watchdog_says_nothing_while_the_database_is_healthy(legacy_db):
    dumps = []

    count = db_lock_watchdog.run_watchdog(
        legacy_db,
        interval_seconds=0,
        probe=lambda: True,
        report=lambda: dumps.append(1),
        max_iterations=10,
    )

    assert count == 0
    assert dumps == []


def test_watchdog_stops_on_its_event(legacy_db):
    stop = threading.Event()
    stop.set()

    count = db_lock_watchdog.run_watchdog(
        legacy_db, interval_seconds=0, probe=lambda: False,
        report=lambda: None, stop_event=stop,
    )

    assert count == 0


def test_stack_dump_names_threads_and_frames(legacy_db):
    dump = db_lock_watchdog.format_thread_stacks()

    assert "--- thread" in dump
    assert "test_stack_dump_names_threads_and_frames" in dump


def test_report_includes_the_stacks_and_says_what_to_look_for():
    messages = []

    db_lock_watchdog.report_blocked_writer(log=messages.append)

    # the dump, then one line naming the holder (#2000)
    assert len(messages) == 2
    assert "SQLite write lock is held" in messages[0]
    assert "--- thread" in messages[0]
    assert messages[1].startswith("Write lock holder")


# ── #2627: the report gets out even when logging is what's stuck ──

def test_the_dump_is_written_to_its_own_file_before_any_logging(tmp_path, monkeypatch):
    import threading as _t
    stuck = _t.Event()
    seen = []

    def blocked_error(msg, *args):
        seen.append(msg % args)
        stuck.wait(10)       # a console pipe nobody drains
    monkeypatch.setattr(db_lock_watchdog.logger, "error", blocked_error)
    monkeypatch.setattr(db_lock_watchdog, "_emitter", None)
    try:
        path = db_lock_watchdog.report_blocked_writer(dump_dir=tmp_path)
        # returned while the log handler is still blocked
        assert path is not None
        text = open(path, encoding="utf-8").read()
        assert "SQLite write lock is held" in text and "--- thread" in text
        assert "Write lock holder" in text
        # a second report while logging is still stuck says so in its file
        second = db_lock_watchdog.report_blocked_writer(dump_dir=tmp_path)
        assert "Logging is blocked" in open(second, encoding="utf-8").read()
    finally:
        stuck.set()
    # the log line points at the file instead of carrying every stack
    for _ in range(50):
        if seen:
            break
        time.sleep(0.05)
    assert seen and f"All thread stacks: {path}" in seen[0] and "--- thread" not in seen[0]


def test_old_dumps_are_pruned(tmp_path):
    for i in range(8):
        (tmp_path / f"db-lock-2026010{i}-000000.txt").write_text("x")
    db_lock_watchdog.write_dump("new", tmp_path)
    assert len(list(tmp_path.glob("db-lock-*.txt"))) == db_lock_watchdog.DUMP_KEEP


def test_reclaim_runs_before_the_report_and_skips_it_when_it_frees_the_lock():
    probes = iter([False, True])
    reported = []
    reclaimed = []
    db_lock_watchdog.run_watchdog(
        None, interval_seconds=0, probe=lambda: next(probes), report=lambda: reported.append(1),
        reclaim=lambda: reclaimed.append(1) or [{"thread": "Gone", "age_s": 90, "began_with": "INSERT"}],
        max_iterations=1)
    assert reclaimed == [1] and reported == []


def test_a_lock_reclaim_cannot_free_is_still_reported():
    reported = []
    db_lock_watchdog.run_watchdog(
        None, interval_seconds=0, probe=lambda: False, report=lambda: reported.append(1),
        reclaim=lambda: [], max_iterations=1)
    assert reported == [1]
