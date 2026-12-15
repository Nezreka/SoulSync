"""Live TV's background work (#2675): guide data refreshes on its interval
and a channel nobody watches stops its relay. Neither was driven before:
sources were only refreshed by hand, and a relay ran on after its last
viewer left. One daemon thread, started by the first live tv request."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable

from utils.logging_config import get_logger

logger = get_logger("player.live.scheduler")

# a channel nobody is on stops ~20 s after (#2699): look often, it's cheap
REAP_EVERY = 5.0
REFRESH_CHECK_EVERY = 600.0

_lock = threading.Lock()
_started = False


def ensure_started(db_factory: Callable[[], Any]) -> bool:
    """start the loop once. never under pytest (a test drives the parts)"""
    global _started
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    with _lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, args=(db_factory,), name="live-tv-scheduler", daemon=True).start()
    return True


def tick(db: Any, now: float, last_refresh_check: float) -> float:
    """one pass: reap idle relays; check the guide refresh when due. returns
    when the refresh was last checked"""
    from . import health, refresh, relay
    try:
        relay.get_supervisor().reap_idle(now)
    except Exception:   # noqa: BLE001 - the next pass tries again
        logger.debug("live relay reap failed", exc_info=True)
    if now - last_refresh_check < REFRESH_CHECK_EVERY:
        return last_refresh_check
    try:
        res = refresh.refresh_due_sources(db, interval_hours=health.refresh_hours(db), now=now)
        if res.get("refreshed") or res.get("errors"):
            logger.info("live tv guide refresh: %d refreshed, %d failed", res["refreshed"], res["errors"])
    except Exception:   # noqa: BLE001 - the next pass tries again
        logger.exception("live tv guide refresh failed")
    return now


def _loop(db_factory: Callable[[], Any]) -> None:
    last = 0.0
    while True:
        time.sleep(REAP_EVERY)
        try:
            last = tick(db_factory(), time.time(), last)
        except Exception:   # noqa: BLE001 - never ends the loop
            logger.debug("live tv scheduler pass failed", exc_info=True)
