"""counts for the notification pane's live strip, never worked out on a request.

the background jobs' progress counts walk whole tables (300k songs: three
COUNT(*)s took 12 s on a busy night), and the strip asked for them inline every
45 s, so opening the bell waited on them. here the strip gets the last counts
at once and a stale or missing set is worked out on one background thread; the
next poll (a few seconds later) shows the new ones.

callers that want exact counts now (a settings page) pass max_age=0 and get
them worked out on the spot, as before.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("background_work.live_counts")


class LiveCounts:
    """one job's counts: ``get(max_age)`` never blocks when max_age > 0"""

    def __init__(self, compute: Callable[[], Any], name: str,
                 clock: Callable[[], float] = time.monotonic):
        self._compute = compute
        self._name = name
        self._clock = clock
        self._lock = threading.Lock()
        self._value: Optional[Any] = None
        self._at: Optional[float] = None
        self._refreshing = False
        self._thread: Optional[threading.Thread] = None

    def get(self, max_age: float = 0) -> Optional[Any]:
        """the counts. max_age <= 0: worked out now. otherwise the last ones
        (None before the first are in), refreshed in the background when
        older than max_age"""
        if max_age <= 0:
            return self._store(self._compute())
        with self._lock:
            value, at = self._value, self._at
            stale = at is None or self._clock() - at >= max_age
            start = stale and not self._refreshing
            if start:
                self._refreshing = True
        if start:
            t = threading.Thread(target=self._refresh, daemon=True,
                                 name=f"live-counts-{self._name}")
            self._thread = t
            t.start()
        return value

    def settle(self, timeout: float = 10.0) -> None:
        """wait for a background count that's running (tests, shutdown)"""
        t = self._thread
        if t is not None:
            t.join(timeout)

    def _store(self, value: Any) -> Any:
        with self._lock:
            self._value, self._at = value, self._clock()
        return value

    def _refresh(self) -> None:
        try:
            self._store(self._compute())
        except Exception:  # noqa: BLE001 - the strip keeps the last counts
            logger.debug("%s counts failed", self._name, exc_info=True)
        finally:
            with self._lock:
                self._refreshing = False
