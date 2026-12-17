"""one build at a time per key, on its own thread (#2816).

a heavy read (the player's video catalog, the guide's music channels) asked
for by every open tab and device at once used to run once per request, each
on a request thread, each slower for the others running beside it. 28 of 32
request threads sat in the same few builds for minutes and the rest of the
api got 503s.

here a build runs on a background thread, never a request thread, and only
one per key at a time: a second ask while it runs joins it. a request waits
for it at most ``timeout`` seconds and is told it's still building after
that, so it gives its thread back instead of holding it for the whole build.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Dict, Hashable, Optional

from utils.logging_config import get_logger

logger = get_logger("single_flight")


class StillBuilding(Exception):
    """the build is still running: answer busy and let the caller ask again"""


class _Flight:
    __slots__ = ("done", "result", "error")

    def __init__(self):
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None


class SingleFlight:
    def __init__(self, name: str):
        self.name = name
        self._lock = threading.Lock()
        self._flights: Dict[Hashable, _Flight] = {}
        self.builds = 0   # how many builds ran (the tests count them)

    def running(self, key: Hashable) -> bool:
        with self._lock:
            return key in self._flights

    def start(self, key: Hashable, build: Callable[[], Any]) -> _Flight:
        """the build for ``key``: the one running, or a new one"""
        with self._lock:
            flight = self._flights.get(key)
            if flight is not None:
                return flight
            flight = self._flights[key] = _Flight()
            self.builds += 1

        def run():
            try:
                flight.result = build()
            except BaseException as exc:  # noqa: BLE001 - handed to whoever waits
                flight.error = exc
                logger.debug("%s build %r failed", self.name, key, exc_info=True)
            finally:
                with self._lock:
                    self._flights.pop(key, None)
                flight.done.set()

        threading.Thread(target=run, daemon=True, name=f"{self.name}-build").start()
        return flight

    def lead_or_join(self, key: Hashable, build: Callable[[], Any], timeout: float) -> Any:
        """for a build that needs the request (its profile, its scope): the
        first ask builds on its own thread, the rest wait at most ``timeout``
        seconds for that result (StillBuilding after that)"""
        with self._lock:
            flight = self._flights.get(key)
            lead = flight is None
            if lead:
                flight = self._flights[key] = _Flight()
                self.builds += 1
        if lead:
            try:
                flight.result = build()
                return flight.result
            except BaseException as exc:
                flight.error = exc
                raise
            finally:
                with self._lock:
                    self._flights.pop(key, None)
                flight.done.set()
        if not flight.done.wait(timeout):
            raise StillBuilding(self.name)
        if flight.error is not None:
            raise flight.error
        return flight.result

    def run(self, key: Hashable, build: Callable[[], Any], timeout: float) -> Any:
        """the build's result, waiting at most ``timeout`` seconds for it.
        StillBuilding after that; the build's own error if it failed"""
        flight = self.start(key, build)
        if not flight.done.wait(timeout):
            raise StillBuilding(self.name)
        if flight.error is not None:
            raise flight.error
        return flight.result


__all__ = ["SingleFlight", "StillBuilding"]
