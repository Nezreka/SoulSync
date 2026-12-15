"""third #1062 review G04-4: the acquisition journal had no retention.

every admin download wrote a request, candidates, a decision run, a grab and
several history rows, and nothing deleted any of it."""

from __future__ import annotations

import sqlite3

import pytest

from core.acquisition import ensure_acquisition_schema
from core.acquisition.retention import prune_acquisition_journal

OLD = "2020-01-01 00:00:00"


@pytest.fixture
def conn(tmp_path):
    c = sqlite3.connect(str(tmp_path / "acq.db"))
    c.execute("PRAGMA foreign_keys = ON")
    ensure_acquisition_schema(c)
    c.commit()
    yield c
    c.close()


def _request(conn, rid, status, when=OLD):
    conn.execute(
        "INSERT INTO acquisition_requests(id, profile_id, scope, entity_id, quality_profile_id, trigger,"
        " idempotency_key, status, created_at, updated_at, completed_at)"
        " VALUES(?, 1, 'recording', 1, 1, 'manual', ?, ?, ?, ?, ?)",
        (rid, rid, status, when, when, when if status != "pending" else None))


def _candidate(conn, cid, rid, expires=0.0):
    conn.execute(
        "INSERT INTO release_candidates(id, request_id, source, protocol, content_scope, title,"
        " server_ref, dedupe_key, expires_at) VALUES(?, ?, 'usenet', 'nzb', 'recording', 't', 'x', ?, ?)",
        (cid, rid, cid, expires))


def _grab(conn, download_id, rid, status, when=OLD):
    conn.execute(
        "INSERT INTO acquisition_grabs(download_id, acquisition_request_id, source, status,"
        " created_at, updated_at) VALUES(?, ?, 'usenet', ?, ?, ?)",
        (download_id, rid, status, when, when))


def _history(conn, hid, event, *, request_id=None, download_id=None, when=OLD):
    conn.execute(
        "INSERT INTO acquisition_history(id, request_id, download_id, event_type, actor_profile_id,"
        " created_at) VALUES(?, ?, ?, ?, 1, ?)", (hid, request_id, download_id, event, when))


def _ids(conn, table, column="id"):
    return {r[0] for r in conn.execute(f"SELECT {column} FROM {table}")}


def test_settled_rows_past_retention_go_and_everything_open_stays(conn):
    _request(conn, "done-old", "completed")
    _candidate(conn, "cand-old", "done-old")
    conn.execute("INSERT INTO candidate_decision_runs(id, request_id, candidate_id, engine_version,"
                 " accepted, quality_rank) VALUES('run-old', 'done-old', 'cand-old', 'v1', 1, 1)")
    _grab(conn, "dl-old", "done-old", "completed")
    _history(conn, "h-old", "grab_completed", request_id="done-old", download_id="dl-old")
    _history(conn, "h-recovered", "recovered_to_staging", download_id="dl-old")

    _request(conn, "done-but-downloading", "failed")
    _grab(conn, "dl-live", "done-but-downloading", "downloading")
    _history(conn, "h-live", "grab_submitted", request_id="done-but-downloading", download_id="dl-live")

    _request(conn, "done-recent", "completed", when="2999-01-01 00:00:00")
    _history(conn, "h-recent-request", "request_created", request_id="done-recent")
    _request(conn, "still-pending", "pending")
    conn.commit()

    stats = prune_acquisition_journal(conn, days=90)

    assert _ids(conn, "acquisition_requests") == {"done-but-downloading", "done-recent", "still-pending"}
    assert _ids(conn, "acquisition_grabs", "download_id") == {"dl-live"}
    assert _ids(conn, "release_candidates") == set()
    assert _ids(conn, "candidate_decision_runs") == set()
    # history of anything kept stays, and recovery's own record always does
    assert _ids(conn, "acquisition_history") == {"h-live", "h-recent-request", "h-recovered"}
    assert stats["requests"] == 1 and stats["grabs"] == 1 and stats["history"] == 1


def test_history_stays_append_only_outside_the_prune(conn):
    _history(conn, "h1", "request_created")
    conn.commit()
    prune_acquisition_journal(conn, days=90)  # installs the gated trigger
    _history(conn, "h2", "request_created")
    conn.commit()
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM acquisition_history")
    assert _ids(conn, "acquisition_history_prune_gate", "open") == set()


def test_zero_days_keeps_everything(conn):
    _request(conn, "done-old", "completed")
    conn.commit()
    assert not any(prune_acquisition_journal(conn, days=0).values())
    assert _ids(conn, "acquisition_requests") == {"done-old"}


def test_the_retention_setting_is_read_from_the_app_config(monkeypatch):
    """the full suite caught it: the import named the old config module, so
    the setting was never read and every install got 90 days"""
    from core import settings
    from core.acquisition.retention import retention_days
    monkeypatch.setattr(settings.config_manager, "get",
                        lambda key, default=None: 30 if key == "acquisition.history_retention_days" else default)
    assert retention_days() == 30


def test_old_history_goes_in_short_batches(conn, monkeypatch):
    """review 4 R4-C-7: the first sweep deleted years of history in one
    transaction, holding the write lock while every other writer waited"""
    from core.acquisition import retention
    monkeypatch.setattr(retention, "HISTORY_BATCH", 2)
    for n in range(5):
        _history(conn, f"h{n}", "request_created")
    _history(conn, "h-recent", "request_created", when="2999-01-01 00:00:00")
    conn.commit()
    commits = []
    real = retention._prune_history

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, *a):
            return self.inner.execute(*a)

        def commit(self):
            commits.append(1)
            self.inner.commit()

        def rollback(self):
            self.inner.rollback()

    monkeypatch.setattr(retention, "_prune_history",
                        lambda c, cutoff, grabs: real(Spy(c), cutoff, grabs))
    stats = prune_acquisition_journal(conn, days=90)
    assert stats["history"] == 5
    assert _ids(conn, "acquisition_history") == {"h-recent"}
    assert len(commits) == 3  # 2 + 2 + 1, each its own transaction
    assert _ids(conn, "acquisition_history_prune_gate", "open") == set()


def test_the_first_sweep_waits_an_hour_after_start():
    """review 4 R4-C-7: the first sweep ran on the first monitor cycle, in the
    busiest minute of startup"""
    import time
    from core.acquisition import client_monitor
    calls = []
    monitor = client_monitor.UsenetAcquisitionMonitor(lambda: calls.append(1))
    monitor._run_retention()
    assert calls == []
    monitor._last_retention_at = time.monotonic() - monitor.RETENTION_INTERVAL_S - 1
    try:
        monitor._run_retention()
    except Exception:  # noqa: BLE001
        pass
    assert calls == [1]


def test_a_request_stays_while_its_grab_does(conn):
    """review 4 R4-C-3: a grab settled after the cutoff (a cancel that landed
    late) was kept while its request went, and the cascade took the grab's
    decision run and candidate with it"""
    _request(conn, "old-req", "cancelled")
    _candidate(conn, "cand", "old-req", expires=9e12)
    conn.execute("INSERT INTO candidate_decision_runs(id, request_id, candidate_id, engine_version,"
                 " accepted, quality_rank) VALUES('run', 'old-req', 'cand', 'v1', 1, 1)")
    _grab(conn, "dl-late", "old-req", "cancelled", when="2999-01-01 00:00:00")
    conn.commit()
    prune_acquisition_journal(conn, days=90)
    assert _ids(conn, "acquisition_requests") == {"old-req"}
    assert _ids(conn, "acquisition_grabs", "download_id") == {"dl-late"}
    assert _ids(conn, "candidate_decision_runs") == {"run"}


def test_old_history_is_found_before_the_write_lock_is_taken(conn, monkeypatch):
    """the search through the journal runs as a plain read; only the delete by
    rowid holds BEGIN IMMEDIATE"""
    import core.acquisition.retention as ret
    monkeypatch.setattr(ret, "HISTORY_BATCH", 2)
    for hid in range(1, 6):
        _history(conn, f"x{hid}", "request_created")
    conn.commit()
    statements = []
    conn.set_trace_callback(statements.append)
    prune_acquisition_journal(conn, days=30)
    conn.set_trace_callback(None)
    assert _ids(conn, "acquisition_history") == set()
    inside = False
    for sql in statements:
        if sql.startswith("BEGIN IMMEDIATE"):
            inside = True
        elif sql == "COMMIT":
            inside = False
        elif inside and sql.lstrip().upper().startswith("DELETE FROM ACQUISITION_HISTORY WHERE"):
            assert "rowid IN (?" in sql or "rowid IN (" in sql
            assert "SELECT rowid" not in sql
        elif inside and sql.lstrip().upper().startswith("SELECT ROWID FROM ACQUISITION_HISTORY"):
            raise AssertionError("searched the journal while holding the write lock")


def _under_lock(statements):
    inside, seen = False, []
    for sql in statements:
        if sql.startswith("BEGIN IMMEDIATE"):
            inside = True
        elif sql == "COMMIT":
            inside = False
        elif inside:
            seen.append(sql.lstrip())
    return seen


def test_settled_requests_are_found_before_the_write_lock_is_taken(conn):
    """the search for settled requests ran inside BEGIN IMMEDIATE (16 s on a
    large journal, every other writer queued); under the lock only the rows
    already found are checked again by key and deleted"""
    _request(conn, "old-done", "completed")
    _request(conn, "open", "pending")
    _grab(conn, "dl-old", "old-done", "completed")
    _candidate(conn, "cand-old", "old-done")
    conn.commit()
    statements = []
    conn.set_trace_callback(statements.append)
    stats = prune_acquisition_journal(conn, days=30)
    conn.set_trace_callback(None)
    assert stats["requests"] == 1 and stats["grabs"] == 1
    assert _ids(conn, "acquisition_requests") == {"open"}
    for sql in _under_lock(statements):
        if "INTO _acq_prune_" in sql:
            raise AssertionError("searched for what to prune while holding the write lock: " + sql[:80])
        if sql.startswith("DELETE FROM _acq_prune_requests WHERE"):
            assert "r.id IN (SELECT id FROM _acq_prune_requests)" in sql


def test_nothing_settled_takes_no_write_lock(conn):
    _request(conn, "open", "pending")
    conn.commit()
    prune_acquisition_journal(conn, days=30)   # first run sets up the history gate
    statements = []
    conn.set_trace_callback(statements.append)
    prune_acquisition_journal(conn, days=30)
    conn.set_trace_callback(None)
    assert not [s for s in statements if s.startswith("BEGIN IMMEDIATE")]
    assert _ids(conn, "acquisition_requests") == {"open"}


def test_a_request_reopened_after_it_was_found_stays(conn, monkeypatch):
    """between the read and the lock a grab of the request reopens: the check
    under the lock keeps the request"""
    import core.acquisition.retention as ret
    _request(conn, "req", "completed")
    _grab(conn, "dl", "req", "completed")
    conn.commit()
    real_execute_marker = {"done": False}
    real = conn.execute

    class Wrapped:
        def __getattr__(self, name):
            return getattr(conn, name)

        def execute(self, sql, *a):
            if sql.startswith("BEGIN IMMEDIATE") and not real_execute_marker["done"]:
                real_execute_marker["done"] = True
                real("UPDATE acquisition_grabs SET status='downloading' WHERE download_id='dl'")
                conn.commit()
            return real(sql, *a)

    ret.prune_acquisition_journal(Wrapped(), days=30)
    assert _ids(conn, "acquisition_requests") == {"req"}
    assert _ids(conn, "acquisition_grabs", "download_id") == {"dl"}
