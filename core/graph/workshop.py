"""maps that take a second or two: made in the background, once each, and the
last few remembered.

``ask`` waits a moment, so a quick one is simply the answer. a slower one says
how far it is, and whoever asked comes back for it. one that's out of date is
still shown while the new one is made.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Dict, Hashable, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("graph.workshop")

KEEP = 12
PATIENCE_S = 1.5
Tell = Callable[[float], None]


class _Job:
    def __init__(self, mark: str) -> None:
        self.mark = mark
        self.part = 0.0
        self.done = threading.Event()
        self.error = ""


class Workshop:
    def __init__(self, name: str, *, keep: int = KEEP, patience: float = PATIENCE_S) -> None:
        self.name, self.keep, self.patience = name, keep, patience
        self._lock = threading.Lock()
        self._have: OrderedDict[Hashable, Tuple[str, Any]] = OrderedDict()
        self._jobs: Dict[Hashable, _Job] = {}

    def ask(self, key: Hashable, mark: str, make: Callable[[Tell], Any]) -> Tuple[str, Any]:
        """('ready', it), ('building', how far) or ('failed', why). ``mark``
        says what it was made from: another mark means it has to be made again"""
        with self._lock:
            have = self._have.get(key)
            if have is not None:
                self._have.move_to_end(key)
                if have[0] == mark:
                    return "ready", have[1]
            job = self._jobs.get(key)
            if job is None:
                job = self._jobs[key] = _Job(mark)
                threading.Thread(target=self._run, args=(key, job, make), name=f"{self.name}-map", daemon=True).start()
        if have is not None:
            return "ready", have[1]
        job.done.wait(self.patience)
        with self._lock:
            now = self._have.get(key)
            if job.done.is_set():
                self._jobs.pop(key, None) if self._jobs.get(key) is job else None
        if now is not None:
            return "ready", now[1]
        return ("failed", job.error) if job.done.is_set() else ("building", job.part)

    def _run(self, key: Hashable, job: _Job, make: Callable[[Tell], Any]) -> None:
        started = time.monotonic()

        def tell(part: float) -> None:
            job.part = max(job.part, round(part, 2))

        made: Optional[Any] = None
        try:
            made = make(tell)
        except Exception as exc:  # noqa: BLE001 - said to whoever is waiting
            logger.error("the %s map couldn't be made: %s", self.name, exc, exc_info=True)
            job.error = str(exc) or exc.__class__.__name__
        with self._lock:
            if made is not None:
                self._have[key] = (job.mark, made)
                self._have.move_to_end(key)
                while len(self._have) > self.keep:
                    self._have.popitem(last=False)
                self._jobs.pop(key, None)       # a failed one stays until somebody heard about it
            job.done.set()
        logger.debug("%s map in %.1f s", self.name, time.monotonic() - started)

    def forget(self) -> None:
        with self._lock:
            self._have.clear()
            self._jobs.clear()


__all__ = ["Workshop"]
