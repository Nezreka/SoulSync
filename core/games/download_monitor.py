"""Background monitor daemon for Games P2 acquisition downloads.

Mirrors ``core/video/download_monitor.py``:
- Single daemon thread per process, polling active games downloads every
  3s while work is in flight and sleeping 30s when idle.
- ``wake()`` interrupts the idle sleep immediately whenever a fresh grab lands.
- Runs ``GamesAcquisition.poll_active_downloads()`` on each tick without ever
  crashing the daemon loop.
"""

from __future__ import annotations

import threading
from typing import Callable

from utils.logging_config import get_logger

logger = get_logger("games_download_monitor")

ACTIVE_INTERVAL_SECONDS = 3.0
IDLE_INTERVAL_SECONDS = 30.0

_lock = threading.Lock()
_started = False
_stop_event = threading.Event()
_wake_event = threading.Event()
_thread: threading.Thread | None = None


def _default_tick() -> dict:
    from api.games import get_games_library

    lib = get_games_library()
    if not lib.setup_state().get("ready"):
        return {"active": 0}
    return lib.poll_downloads(verify_apart=True)


def _loop(tick_fn: Callable[[], dict]) -> None:
    while not _stop_event.is_set():
        active = 0
        try:
            res = tick_fn() or {}
            active = int(res.get("active", 0) or 0)
        except Exception:
            logger.exception("Games download monitor tick failed")
        wait_for = ACTIVE_INTERVAL_SECONDS if active > 0 else IDLE_INTERVAL_SECONDS
        _wake_event.wait(timeout=wait_for)
        _wake_event.clear()


def ensure_started(
    tick_fn: Callable[[], dict] | None = None, *, wake: bool = True
) -> bool:
    """Start the background monitor thread once; optionally wake if already running.

    Mirrors ``core/video/download_monitor.ensure_started`` (#1905): read-only polls
    pass ``wake=False`` so idle sleep is never interrupted unnecessarily.
    """
    global _started, _thread
    from core import sides
    if sides.is_off("games"):   # the games side is off (#2783)
        return False
    with _lock:
        if _started and _thread is not None and _thread.is_alive():
            if wake:
                _wake_event.set()
            return False
        _stop_event.clear()
        _wake_event.clear()
        fn = tick_fn or _default_tick
        _thread = threading.Thread(
            target=_loop,
            args=(fn,),
            name="games-download-monitor",
            daemon=True,
        )
        _thread.start()
        _started = True
        return True


def wake() -> None:
    """Interrupt the idle sleep so a newly queued download is polled immediately."""
    _wake_event.set()


def stop(timeout: float = 2.0) -> None:
    """Stop the monitor thread cleanly (used in tests and shutdown)."""
    global _started, _thread
    with _lock:
        _stop_event.set()
        _wake_event.set()
        t = _thread
        _started = False
        _thread = None
    if t is not None and t.is_alive():
        t.join(timeout=timeout)


def is_running() -> bool:
    return bool(_started and _thread is not None and _thread.is_alive())
