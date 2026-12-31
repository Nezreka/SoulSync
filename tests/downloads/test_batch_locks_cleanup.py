"""Removing a completed batch must also drop its entry from batch_locks.

Every download batch creates a threading.Lock in batch_locks via
_get_batch_lock(batch_id). Cancel already deleted batch_locks[bid], but
normal batch cleanup in /api/downloads/cleanup and auto-cleanup left the lock
behind forever.
"""
import threading

import web_server
from core.runtime_state import batch_locks, download_batches, download_tasks, tasks_lock


def test_cleanup_batch_endpoint_drops_batch_lock():
    batch_id = "test_batch_lock_cleanup_1"
    task_id = "test_task_lock_cleanup_1"
    with tasks_lock:
        download_batches[batch_id] = {"queue": [task_id], "phase": "complete"}
        download_tasks[task_id] = {"status": "completed"}
        batch_locks[batch_id] = threading.Lock()
    try:
        with web_server.app.test_request_context(
            "/api/downloads/cleanup", method="POST", json={"batch_id": batch_id}
        ):
            resp = web_server.cleanup_batch.__wrapped__()
            if isinstance(resp, tuple):
                resp = resp[0]
            assert resp.get_json()["success"] is True
        assert batch_id not in download_batches
        assert task_id not in download_tasks
        assert batch_id not in batch_locks
    finally:
        with tasks_lock:
            download_batches.pop(batch_id, None)
            download_tasks.pop(task_id, None)
            batch_locks.pop(batch_id, None)
