"""Shared singleton-job progress channel.

The collection jobs (server cleanup, sync-all, artwork refresh) all follow the
same pattern: one job at a time, a state dict the UI polls, and live progress
over a socket event throttled to ~1/s (start/finish always emit so the UI
flips state instantly). This is that pattern, once — each job module keeps its
own public surface and delegates the concurrency/emit mechanics here.

Every channel is listed (JobChannel.channels()) and stamps its run's start
and finish, so the Activity view (core/activity, #2769) can show any of them
without knowing them by name; on_start / on_finish are its hooks, set at
startup, and a failing hook never touches the job.
"""

from __future__ import annotations

import threading
import time
import weakref
from typing import Callable, ClassVar, List, Optional

from utils.logging_config import get_logger

logger = get_logger("video.collections.jobs")


class JobChannel:
    """One background job's state + throttled socket progress."""

    #: core/activity's hooks: a run started, a run finished (set at startup)
    on_start: ClassVar[Optional[Callable[["JobChannel"], None]]] = None
    on_finish: ClassVar[Optional[Callable[["JobChannel"], None]]] = None
    _all: ClassVar["weakref.WeakSet[JobChannel]"] = weakref.WeakSet()

    def __init__(self, event: str, idle_fields: dict):
        self.event = event
        self._idle = dict(idle_fields)
        self.job = {"running": False, "phase": "idle", "started_at": None, "finished_at": None, **self._idle}
        self._lock = threading.Lock()
        self._emit: Optional[Callable] = None
        self._last_emit = 0.0
        JobChannel._all.add(self)

    @classmethod
    def channels(cls) -> List["JobChannel"]:
        """every channel made so far, by event name"""
        return sorted(cls._all, key=lambda c: c.event)

    def _hook(self, name: str) -> None:
        fn = getattr(JobChannel, name, None)
        if fn is None:
            return
        try:
            fn(self)
        except Exception:   # noqa: BLE001 - the activity view never breaks a job
            logger.debug("%s %s hook failed", self.event, name, exc_info=True)

    def set_emitter(self, fn) -> None:
        self._emit = fn

    def status(self) -> dict:
        return dict(self.job)

    def emit(self, force: bool = False) -> None:
        if self._emit is None:
            return
        now = time.monotonic()
        if not force and (now - self._last_emit) < 1.0:
            return
        self._last_emit = now
        try:
            self._emit(self.event, dict(self.job))
        except Exception:   # noqa: BLE001 - progress is a nicety, never fail the job
            logger.debug("%s progress emit failed", self.event, exc_info=True)

    def acquire(self, **start_fields) -> bool:
        """Claim the job (False when one is running) and emit the start state."""
        with self._lock:
            if self.job["running"]:
                return False
            self.job.update(running=True, phase="starting", **self._idle)
            self.job.update(started_at=time.time(), finished_at=None)
            self.job.update(start_fields)
        self.emit(force=True)
        self._hook("on_start")
        return True

    def release(self) -> None:
        """Mark not-running and emit the final state (call from finally)."""
        self.job["running"] = False
        self.job["finished_at"] = time.time()
        self.emit(force=True)
        self._hook("on_finish")


__all__ = ["JobChannel"]
