"""Background manual backups. Both libraries share the backup/restore lock.

The web client opts in. Existing callers still get the completed backup
from their POST. Only the last few job results are held in memory.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from typing import Callable

from core import db_integrity as dbi

logger = logging.getLogger("backup_jobs")
_lock = threading.Lock()
_jobs: dict = {}


def status(side: str, job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get((side, job_id))
        return dict(job) if job else None


def start(side: str, work: Callable) -> tuple[dict, int]:
    """Reserve before responding. The worker owns the lock until rotation
    and any companion snapshots finish. No Flask request is retained."""
    if not dbi.backup_lock.acquire(blocking=False):
        return {"success": False, "busy": True, "error": "A backup or restore is running."}, 409
    job_id = uuid.uuid4().hex
    key = (side, job_id)
    job = {"job_id": job_id, "pending": True, "stage": "starting"}
    started = time.monotonic()

    def progress(stage, done=0, total=0):
        with _lock:
            job.update(stage=stage, done=done, total=total,
                       elapsed_seconds=round(time.monotonic() - started, 2))

    def run():
        result = {"success": False, "error": "Backup failed. See the server log."}
        try:
            result = work(progress)
        except OSError as exc:
            # no room, or a folder that went away: the person can do something about it
            logger.exception("%s backup failed", side)
            result = {"success": False, "error": str(exc)}
        except Exception:
            logger.exception("%s backup failed", side)
        finally:
            with _lock:
                job.update(pending=False, result=result,
                           elapsed_seconds=round(time.monotonic() - started, 2))
            dbi.backup_lock.release()

    try:
        with _lock:
            while len(_jobs) >= 8:
                del _jobs[next(iter(_jobs))]
            _jobs[key] = job
        threading.Thread(target=run, name=f"{side}-backup", daemon=True).start()
    except BaseException:
        with _lock:
            _jobs.pop(key, None)
        dbi.backup_lock.release()
        raise
    return {"pending": True, "job_id": job_id}, 202


def snapshot(source: str, destination: str, *, gentle: bool, progress=None) -> None:
    """Record stage durations without storing paths. Check space again under
    the shared lock, including the current write-ahead log."""
    short = dbi.room_for(destination, dbi._db_bytes(source))
    if short:
        raise OSError(short)
    from core.background_work import governor
    monitor = governor.current_governor() if gentle else None
    # The WAL snapshot pins pages. Bound the extra time that a busy
    # player, scan or transcoder can add to a single copy to ten seconds.
    yields = 0
    durations = {}
    stage = None
    since = time.monotonic()
    initial_wal = peak_wal = _wal_size(source)
    sample_at = since + 1

    def report(name, done=0, total=0):
        nonlocal stage, since, yields, sample_at, peak_wal
        now = time.monotonic()
        if now >= sample_at or name != stage:
            peak_wal = max(peak_wal, _wal_size(source))
            sample_at = now + 1
        if name != stage:
            if stage:
                durations[stage] = round(now - since, 3)
            stage, since = name, now
        if progress:
            progress(name, done, total)
        if (monitor and name == "copy" and 0 < done < total and yields < 100
                and monitor.pressed(governor.HEAVY)):
            time.sleep(0.1)
            yields += 1

    dbi.safe_backup(source, destination, gentle=gentle, atomic=True, progress=report)
    report("published")
    logger.info("Verified backup (%s bytes), stage seconds %s, extra pauses %d, "
                "source WAL bytes %d, sampled peak %d, initial %d",
                dbi._db_bytes(destination), durations, yields, _wal_size(source), peak_wal, initial_wal)


def _wal_size(source):
    try:
        return os.path.getsize(source + "-wal")
    except OSError:
        return 0
