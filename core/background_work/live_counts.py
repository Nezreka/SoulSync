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

# what every background job's ``waiting`` says when it has nothing left to
# do: the live strip reads it as idle (no lane, no counting while the bell
# is open), so a job must use exactly this word, not its own
CAUGHT_UP = "all caught up"

# counts older than this many max_ages aren't shown at all (the bell opened
# after a long quiet spell): no numbers beats hours-old numbers and an eta
TOO_OLD_FACTOR = 10
# a background count running longer than this is taken as wedged, and the
# next ask may start another
WEDGED_SECONDS = 600.0


class LiveCounts:
    """one job's counts: ``get(max_age)`` never blocks when max_age > 0"""

    def __init__(self, compute: Callable[[], Any], name: str,
                 clock: Callable[[], float] = time.monotonic):
        self._compute = compute
        self._name = name
        self._clock = clock
        self._lock = threading.Lock()
        self._value: Optional[Any] = None
        self._started: Optional[float] = None     # when the shown counts were started
        self._stored: Optional[float] = None      # when they landed (their age runs from here)
        self._refreshing_since: Optional[float] = None
        self._thread: Optional[threading.Thread] = None
        self._warned = False

    def get(self, max_age: float = 0) -> Optional[Any]:
        """the counts. max_age <= 0: worked out now. otherwise the last ones
        (None before the first are in, or when they're far too old),
        refreshed in the background when older than max_age"""
        if max_age <= 0:
            started = self._clock()
            return self._store(self._compute(), started, force=True)
        now = self._clock()
        with self._lock:
            value, stored = self._value, self._stored
            # age from when the counts landed: a count that took a minute
            # isn't stale the moment it's in
            age = None if stored is None else now - stored
            stale = age is None or age >= max_age
            busy = (self._refreshing_since is not None
                    and now - self._refreshing_since < WEDGED_SECONDS)
            start = stale and not busy
            if start:
                self._refreshing_since = now
        if start:
            try:
                t = threading.Thread(target=self._refresh, args=(now,), daemon=True,
                                     name=f"live-counts-{self._name}")
                t.start()
                self._thread = t
            except Exception:  # noqa: BLE001 - no thread: the next ask tries again
                logger.warning("%s counts: couldn't start a count", self._name, exc_info=True)
                with self._lock:
                    if self._refreshing_since == now:
                        self._refreshing_since = None
        if age is not None and age >= max_age * TOO_OLD_FACTOR:
            return None
        return value

    def settle(self, timeout: float = 10.0) -> None:
        """wait for a background count that's running (tests, shutdown)"""
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)

    def _store(self, value: Any, started: float, force: bool = False) -> Any:
        with self._lock:
            # an older count finishing late never covers a newer one
            if force or self._started is None or started >= self._started:
                self._value, self._started, self._stored = value, started, self._clock()
        return value

    def _refresh(self, run: float) -> None:
        started = self._clock()
        try:
            self._store(self._compute(), started)
            self._warned = False
        except Exception:  # noqa: BLE001 - the strip keeps the last counts
            if not self._warned:
                self._warned = True
                logger.warning("%s counts failed (the strip keeps the last ones)",
                               self._name, exc_info=True)
            else:
                logger.debug("%s counts failed again", self._name, exc_info=True)
        finally:
            with self._lock:
                # a run taken as wedged and replaced doesn't clear its successor
                if self._refreshing_since == run:
                    self._refreshing_since = None
