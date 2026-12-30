"""small notes nobody waits for: "this device was last seen just now".

they were written before the request was answered. when a worker was writing to
the same database the request stood in line behind it, so once a minute one
answer of each tv and phone came 1 to 2.5 seconds late: a piece of video, the
lyrics, a playlist. now one thread writes them behind the answers, and only the
newest of each kind.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any, Callable, Hashable

from utils.logging_config import get_logger

logger = get_logger("behind")

# tests that look at the row right after set this (tests/conftest.py)
RIGHT_AWAY = False
_MOST = 500

_changed = threading.Condition()
_waiting: "OrderedDict[Hashable, Callable[[], Any]]" = OrderedDict()
_busy = False
_thread: Any = None


def _write(job: Callable[[], Any]) -> None:
    try:
        job()
    except Exception:  # noqa: BLE001 - a nicety, whatever happens to it
        logger.debug("a note wasn't written", exc_info=True)


def _run() -> None:
    global _busy
    while True:
        with _changed:
            _busy = False
            _changed.notify_all()
            while not _waiting:
                _changed.wait()
            _key, job = _waiting.popitem(last=False)
            _busy = True
        _write(job)


def write_behind(key: Hashable, job: Callable[[], Any]) -> None:
    """do this soon, on another thread. one with the same key that is still
    waiting is replaced: only the newest counts"""
    global _thread
    if RIGHT_AWAY:
        _write(job)
        return
    with _changed:
        if key not in _waiting and len(_waiting) >= _MOST:
            return
        _waiting[key] = job
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, daemon=True, name="notes-behind")
            _thread.start()
        _changed.notify_all()


def wait_until_written(seconds: float = 5.0) -> bool:
    """everything handed over so far is written (tests)"""
    with _changed:
        return _changed.wait_for(lambda: not _waiting and not _busy, seconds)


__all__ = ["write_behind", "wait_until_written"]
