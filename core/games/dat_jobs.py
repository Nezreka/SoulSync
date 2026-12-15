"""Sync several DAT catalogs as one background job (#2742).

Each console gets its own row (waiting, syncing, done with its title count,
or failed with why), one failure never stops the rest, and a failed console
can be synced again on its own. Syncing catalogs needs no scan or import.
"""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("games_dat_jobs")

_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}
_KEEP = 8


def start_sync(library, systems: list[str], *, force: bool = False) -> dict[str, Any]:
    """one job syncing ``systems`` in turn; a running job is returned instead
    of starting a second one alongside it"""
    with _lock:
        for job in _jobs.values():
            if job["status"] == "running":
                return job
        job = {
            "job_id": uuid.uuid4().hex[:12],
            "status": "running",
            "started_at": time.time(),
            "finished_at": None,
            "systems": [{"system": s, "status": "waiting", "games": None, "error": None} for s in systems],
        }
        _jobs[job["job_id"]] = job
        done = sorted((j for j in _jobs.values() if j["status"] != "running"), key=lambda j: j["started_at"])
        for old in done[:-_KEEP]:
            _jobs.pop(old["job_id"], None)

    def run() -> None:
        for row in job["systems"]:
            row["status"] = "syncing"
            try:
                res = library.ensure_system_dat(row["system"], force=force) or {}
                row["games"] = res.get("games")
                row["status"] = "done"
            except Exception as exc:  # noqa: BLE001
                logger.warning("DAT sync for %s failed: %s", row["system"], exc)
                row["status"] = "failed"
                row["error"] = str(exc) or "sync failed"
        job["status"] = "done"
        job["finished_at"] = time.time()

    threading.Thread(target=run, name=f"games-dat-sync-{job['job_id']}", daemon=True).start()
    return job


def get_job(job_id: str) -> dict[str, Any] | None:
    with _lock:
        return _jobs.get(job_id)
