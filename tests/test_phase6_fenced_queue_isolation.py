"""Phase 6 tests: Unified Durable Fenced SQLite Step-Queue, Hierarchical Locks,
Generation-Fenced Playlist Cancellation, Isolated Folder Watcher, Off-Thread
VACUUM, and Linux cgroup CPU PSI Governor integration."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import pytest

from core.background_work import cpu_psi
from core.background_work.governor import HEAVY, Governor, Pressure
from core.jobs.queue import (
    FencedJobQueue,
    StaleClaimError,
    active_locks_for_test,
    ancestor_lock_keys,
)
from core.library.watch_process import IsolatedFolderWatcher, compute_restart_backoff
from core.maintenance.off_thread_vacuum import run_vacuum_isolated


class _TempDB:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        try:
            yield conn
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# 6.1 Fenced Step-Queue, Abandonment Recovery, Hierarchical Locks, Playlist Gen
# ---------------------------------------------------------------------------

def test_fenced_claim_heartbeat_abandonment_and_stale_worker_rejection(tmp_path):
    db = _TempDB(tmp_path / "jobs.db")
    q = FencedJobQueue(db, default_lease_seconds=10.0)
    t0 = 1_700_000_000.0

    jid = q.enqueue("download_track", {"track_id": 42}, max_attempts=2, now=t0)
    claim1 = q.claim_next("worker-A", lease_seconds=10.0, now=t0)
    assert claim1 is not None
    assert claim1["id"] == jid
    assert claim1["claim_generation"] == 1
    assert claim1["attempts"] == 1

    # Valid heartbeat checkpoints step_state
    assert q.heartbeat(jid, "worker-A", 1, step_state={"step": "fetched"}, lease_seconds=10.0, now=t0 + 2) is True

    # Lease expires -> crash recovery reaps & calls on_abandoned
    abandoned_seen = []
    reap = q.reap_abandoned(on_abandoned=abandoned_seen.append, now=t0 + 25)
    assert reap == {"abandoned": 1, "requeued": 1, "failed": 0}
    assert len(abandoned_seen) == 1
    assert abandoned_seen[0]["step_state"] == {"step": "fetched"}

    # Worker B reclaims with generation 2
    claim2 = q.claim_next("worker-B", lease_seconds=10.0, now=t0 + 26)
    assert claim2 is not None
    assert claim2["claim_generation"] == 2
    assert claim2["step_state"] == {"step": "fetched"}

    # Stale Worker A (gen 1) is fenced out on heartbeat, complete, and fail
    assert q.heartbeat(jid, "worker-A", 1, now=t0 + 27) is False
    with pytest.raises(StaleClaimError):
        q.complete(jid, "worker-A", 1, result={"stale": True}, now=t0 + 27)
    with pytest.raises(StaleClaimError):
        q.fail(jid, "worker-A", 1, "late crash", now=t0 + 27)

    # Worker B (gen 2) completes cleanly
    q.complete(jid, "worker-B", 2, result={"ok": True}, now=t0 + 28)
    final = q.get_job(jid)
    assert final["status"] == "completed"
    assert final["result"] == {"ok": True}


def test_hierarchical_shared_and_exclusive_locks(tmp_path):
    db = _TempDB(tmp_path / "locks.db")
    q = FencedJobQueue(db)
    t0 = 1_700_000_000.0
    assert ancestor_lock_keys("library/artist:42/album:9") == ["library", "library/artist:42"]

    # Multiple shared locks on sibling or same paths coexist
    assert q.acquire_lock("library/artist:42", "h1", mode="shared", now=t0) is True
    assert q.acquire_lock("library/artist:42/album:9", "h2", mode="shared", now=t0) is True

    # Exclusive lock on ancestor or descendant is blocked while shared lock is held
    assert q.acquire_lock("library", "h3", mode="exclusive", now=t0) is False
    assert q.acquire_lock("library/artist:42/album:9", "h3", mode="exclusive", now=t0) is False

    # Releasing shared locks unblocks exclusive lock; exclusive blocks subsequent shared locks
    assert q.release_lock("library/artist:42", "h1") is True
    assert q.release_lock("library/artist:42/album:9", "h2") is True
    assert q.acquire_lock("library/artist:42", "h3", mode="exclusive", now=t0) is True
    assert q.acquire_lock("library/artist:42/album:9", "h4", mode="shared", now=t0) is False
    assert active_locks_for_test(db) == [("library/artist:42", "h3", "exclusive")]


def test_generation_fenced_playlist_cancellation_and_schedules(tmp_path):
    db = _TempDB(tmp_path / "pl.db")
    q = FencedJobQueue(db)
    t0 = 1_700_000_000.0

    # Enqueue two playlist sync jobs at gen 0
    j1 = q.enqueue("playlist_dl", {"track": 1}, playlist_id="pl-99", now=t0)
    j2 = q.enqueue("playlist_dl", {"track": 2}, playlist_id="pl-99", now=t0)
    assert q.is_playlist_generation_current("pl-99", 0) is True

    # Cancel playlist -> bumps generation to 1 and cancels both older jobs
    res = q.cancel_playlist("pl-99", now=t0 + 1)
    assert res["generation"] == 1
    assert res["cancelled_jobs"] == 2
    assert q.is_playlist_generation_current("pl-99", 0) is False
    assert q.get_job(j1)["status"] == "cancelled"
    assert q.get_job(j2)["status"] == "cancelled"

    # A stale-generation job enqueued late is discarded automatically on claim_next
    stale_id = q.enqueue("playlist_dl", {"track": 3}, playlist_id="pl-99", playlist_gen=0, now=t0 + 2)
    assert q.claim_next("worker-1", now=t0 + 2) is None
    assert q.get_job(stale_id)["status"] == "cancelled"

    # Durable schedules enqueue without duplicates
    q.upsert_schedule("hourly-reconcile", "reconcile", interval_seconds=3600, next_run_at=t0, now=t0)
    first = q.enqueue_due_schedules(now=t0 + 10)
    second = q.enqueue_due_schedules(now=t0 + 20)
    assert len(first) == 1
    assert second == []


# ---------------------------------------------------------------------------
# 6.2 Isolated Folder Watcher, Off-Thread VACUUM & CPU PSI Governor
# ---------------------------------------------------------------------------

def test_isolated_folder_watcher_detects_changes_and_backoff(tmp_path):
    assert compute_restart_backoff(1, base_seconds=1.0, max_seconds=30.0) == 1.0
    assert compute_restart_backoff(2, base_seconds=1.0, max_seconds=30.0) == 2.0
    assert compute_restart_backoff(6, base_seconds=1.0, max_seconds=30.0) == 30.0

    watch_dir = tmp_path / "music"
    watch_dir.mkdir()
    events = []
    got_event = threading.Event()

    def on_change(msg):
        events.append(msg)
        got_event.set()

    watcher = IsolatedFolderWatcher(
        [watch_dir],
        on_change,
        poll_interval=0.1,
        heartbeat_interval=0.5,
        heartbeat_timeout=10.0,
    )
    watcher.start()
    try:
        time.sleep(0.4)
        (watch_dir / "track01.flac").write_bytes(b"fLaC-audio")
        assert got_event.wait(timeout=5.0), "Isolated watcher child failed to report added file"
        assert any(e["event"] == "added" and e["path"].endswith("track01.flac") for e in events)
    finally:
        watcher.stop()


def test_off_thread_vacuum_isolated_subprocess(tmp_path):
    db_file = tmp_path / "big.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE blob_data (id INTEGER PRIMARY KEY, payload BLOB)")
    conn.executemany("INSERT INTO blob_data (payload) VALUES (?)", [(b"X" * 4096,) for _ in range(200)])
    conn.commit()
    conn.execute("DELETE FROM blob_data")
    conn.commit()
    conn.close()

    report = run_vacuum_isolated(db_file, timeout_seconds=30.0)
    assert report["ok"] is True
    assert report["temp_store"] == 1  # PRAGMA temp_store = FILE
    assert report["vacuumed"] is True
    assert report["size_after_bytes"] < report["size_before_bytes"]


def test_cpu_psi_parser_and_governor_throttling(tmp_path):
    psi_file = tmp_path / "cpu.pressure"
    psi_file.write_text(
        "some avg10=38.45 avg60=22.10 avg300=10.00 total=987654\n"
        "full avg10=5.12 avg60=2.00 avg300=0.50 total=12345\n",
        encoding="utf-8",
    )
    sample = cpu_psi.read_cpu_psi(cgroup_path=psi_file, proc_path=tmp_path / "missing")
    assert sample is not None
    assert sample.some_avg10 == 38.45
    assert sample.full_avg10 == 5.12

    # Governor pauses HEAVY work when CPU PSI spikes even if foreground_cpu is low
    clock = [1000.0]
    pressure_box = [Pressure(at=1000.0, cpu=10.0, background_cpu=0.0, free_memory=0.5, cpu_psi_some_avg10=32.0)]
    gov = Governor(
        sample=lambda _reg, _stalled: pressure_box[0],
        setting=lambda _k, _d=None: "smart",
        clock=lambda: clock[0],
    )
    gov.refresh()
    assert gov.gate("sonic", HEAVY) == "the server is busy"

    # Once PSI drops below resume threshold for RESUME_AFTER seconds, HEAVY resumes
    clock[0] = 1005.0
    pressure_box[0] = Pressure(at=1005.0, cpu=10.0, background_cpu=0.0, free_memory=0.5, cpu_psi_some_avg10=5.0)
    gov.refresh()
    assert gov.gate("sonic", HEAVY) == "the server is busy"  # hysteresis hold

    clock[0] = 1030.0
    pressure_box[0] = Pressure(at=1030.0, cpu=10.0, background_cpu=0.0, free_memory=0.5, cpu_psi_some_avg10=5.0)
    gov.refresh()
    assert gov.gate("sonic", HEAVY) is None
