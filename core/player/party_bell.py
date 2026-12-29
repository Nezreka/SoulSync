"""the room's doorbell (#3121).

everyone in a party asks the server every couple of seconds how the room
stands. so a pause or a chat line got to the others up to two seconds late.
now a page keeps one request open (server-sent events) that says only
"something changed", and it asks right then. what changed isn't in there:
the asking stays the one way anything about the room gets out.

an open request holds one of the server's request threads (gunicorn has 32),
so only a quarter of them go to this. a page that gets none asks every couple
of seconds, as before.
"""

from __future__ import annotations

import functools
import os
import threading
import time
from typing import Any, Callable, Dict, Iterator, Optional, Set

BEAT = 20.0
# past the gate again after this long: a visit ends, a right is taken away
LASTS = 600.0

_lock = threading.Lock()
_ears: Dict[str, Set[threading.Event]] = {}


def most() -> int:
    try:
        threads = int(os.environ.get("SOULSYNC_REQUEST_THREADS") or 32)
    except ValueError:
        threads = 32
    return max(2, threads // 4)


def ring(party_id: Any) -> None:
    with _lock:
        for ear in _ears.get(str(party_id), ()):
            ear.set()


def rings(change: Callable) -> Callable:
    """for something done to a room, (db, party_id, …): done means everyone hears of it"""
    @functools.wraps(change)
    def _done(db, party_id, *args, **kwargs):
        out = change(db, party_id, *args, **kwargs)
        ring(party_id)
        return out
    return _done


def listen(party_id: Any) -> Optional[Iterator[str]]:
    """the lines of the open request, None when there are enough of them"""
    room, ear = str(party_id), threading.Event()
    with _lock:
        if sum(len(ears) for ears in _ears.values()) >= most():
            return None
        _ears.setdefault(room, set()).add(ear)

    def _hang_up() -> None:
        with _lock:
            ears = _ears.get(room, set())
            ears.discard(ear)
            if not ears:
                _ears.pop(room, None)

    return _Line(ear, _hang_up)


class _Line:
    """closed by the server when the page goes, also before its first line"""

    def __init__(self, ear: threading.Event, hang_up: Callable[[], None], clock=time.monotonic) -> None:
        self._ear, self._hang_up, self._clock = ear, hang_up, clock
        self._began: Optional[float] = None

    def __iter__(self) -> "_Line":
        return self

    def __next__(self) -> str:
        if self._began is None:
            self._began = self._clock()
            return ": here\n\n"       # a proxy that keeps this back keeps the rest back too
        if self._clock() - self._began > LASTS:
            self.close()
            raise StopIteration
        if self._ear.wait(BEAT):
            self._ear.clear()
            return "data: changed\n\n"
        return ": here\n\n"

    def close(self) -> None:
        self._hang_up()


def answer(party_id: Any):
    """the open request itself, or a no that says to ask as before"""
    from flask import Response, jsonify
    line = listen(party_id)
    if line is None:
        return jsonify({"success": False, "error": "busy", "message": "Ask every couple of seconds instead."}), 503
    return Response(line, mimetype="text/event-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


__all__ = ["ring", "rings", "listen", "answer", "most", "BEAT", "LASTS"]
