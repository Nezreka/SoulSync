"""Import preview scans as background jobs (#2732 #2736 #2737).

A preview of a big collection on a NAS can take a quarter of an hour; held
open as one request, the browser gave up and showed zero counts while the
server kept going. A scan is a job now: started and answered at once,
followed by polling (phase, files done of total, elapsed), cancellable
between files, and kept after it finishes so leaving and coming back shows
it again. Asking for a folder and system that's already being scanned joins
that scan instead of starting a second one. A cancelled or failed preview
never imports anything: importing is its own action.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.games.scanner import ScanCancelled
from utils.logging_config import get_logger

logger = get_logger("games_scan_jobs")

_KEEP = 12  # finished jobs kept for reopening
_REUSE_DONE_S = 600  # a just-finished identical scan is shown again, not redone


@dataclass
class ScanJob:
    id: str
    folder: str
    system: str
    exclusions: str
    status: str = "running"  # running | done | cancelled | failed
    phase: str = "Starting"
    processed: int = 0
    total: int | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    result: dict | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event)

    def key(self) -> tuple[str, str, str]:
        return (self.folder, self.system, self.exclusions)

    def public(self, *, with_result: bool = True) -> dict[str, Any]:
        end = self.finished_at or time.time()
        out: dict[str, Any] = {
            "job_id": self.id,
            "status": self.status,
            "phase": self.phase,
            "processed": self.processed,
            "total": self.total,
            "elapsed_s": round(end - self.started_at, 1),
            "system": self.system,
            "error": self.error,
        }
        if with_result and self.result is not None:
            out["preview"] = self.result
        return out


_lock = threading.Lock()
_jobs: dict[str, ScanJob] = {}


def _resolved(folder: str) -> str:
    try:
        return str(Path(folder).resolve())
    except OSError:
        return str(folder)


def start_preview(library, folder: str, system: str, *, reuse_done: bool = False) -> ScanJob:
    """the running scan of this folder + system (+ exclusions), or a new one.
    ``reuse_done`` also returns one that finished in the last few minutes
    (the page reopening), so it isn't scanned again"""
    key = (_resolved(folder), system, library.settings.scan_exclusions or "")
    with _lock:
        for job in sorted(_jobs.values(), key=lambda j: j.started_at, reverse=True):
            if job.key() != key:
                continue
            if job.status == "running":
                return job
            if (
                reuse_done
                and job.status == "done"
                and job.finished_at is not None
                and time.time() - job.finished_at < _REUSE_DONE_S
            ):
                return job
            break
        job = ScanJob(id=uuid.uuid4().hex[:12], folder=key[0], system=system, exclusions=key[2])
        _jobs[job.id] = job
        finished = sorted((j for j in _jobs.values() if j.status != "running"), key=lambda j: j.started_at)
        for old in finished[:-_KEEP]:
            _jobs.pop(old.id, None)

    def progress(done: int, total: int) -> None:
        job.processed = done
        job.total = total

    def phase(text: str) -> None:
        job.phase = text

    def run() -> None:
        try:
            job.result = library.preview_import(
                folder, system, progress=progress, should_stop=job.cancel.is_set, phase=phase,
            )
            job.status = "done"
            job.phase = "Done"
        except ScanCancelled:
            job.status = "cancelled"
            job.phase = "Cancelled"
        except ValueError as err:
            job.status = "failed"
            job.error = str(err)
        except Exception:  # noqa: BLE001
            logger.exception("games import preview failed for %r", folder)
            job.status = "failed"
            job.error = "scan failed"
        finally:
            job.finished_at = time.time()

    threading.Thread(target=run, name=f"games-preview-{job.id}", daemon=True).start()
    return job


def get_job(job_id: str) -> ScanJob | None:
    with _lock:
        return _jobs.get(job_id)


def cancel_job(job_id: str) -> ScanJob | None:
    job = get_job(job_id)
    if job is not None and job.status == "running":
        job.cancel.set()
        job.phase = "Cancelling"
    return job


def start_index(library, root: str) -> ScanJob:
    """index a collection in place as a job (#2739): the same progress,
    cancel and one-at-a-time rules as a preview"""
    from core.games.index_in_place import index_collection

    key = (_resolved(root), "index", library.settings.scan_exclusions or "")
    with _lock:
        for job in _jobs.values():
            if job.key() == key and job.status == "running":
                return job
        job = ScanJob(id=uuid.uuid4().hex[:12], folder=key[0], system="index", exclusions=key[2])
        _jobs[job.id] = job

    def progress(done: int, total: int) -> None:
        job.processed = done
        job.total = total

    def phase(text: str) -> None:
        job.phase = text

    def run() -> None:
        try:
            job.result = index_collection(
                library, root, phase=phase, progress=progress, should_stop=job.cancel.is_set,
            )
            job.status = "done"
            job.phase = "Done"
        except ScanCancelled:
            job.status = "cancelled"
            job.phase = "Cancelled"
        except ValueError as err:
            job.status = "failed"
            job.error = str(err)
        except Exception:  # noqa: BLE001
            logger.exception("indexing %r in place failed", root)
            job.status = "failed"
            job.error = "indexing failed"
        finally:
            job.finished_at = time.time()

    threading.Thread(target=run, name=f"games-index-{job.id}", daemon=True).start()
    return job
