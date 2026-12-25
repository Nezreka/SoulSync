"""Say why HTTP stopped answering when every request thread is taken.

Gunicorn's gthread worker serves requests on a fixed number of threads. A
request that never finishes (a socket.io websocket holds its thread for as
long as the browser tab is open, an event stream for as long as it streams,
a call stuck on a dead server) keeps its thread, and when all of them are
held every new request waits in the queue: /, /api/... and the healthcheck
alike, at 2% cpu. Nothing errors, so the log said nothing.

This keeps a list of the requests in flight. When every thread has been busy
for a minute it logs what each one is serving and every thread's stack, once
per five minutes, so the next hang names its cause.

It also sheds load (#2630): once all but a few threads are taken, a new api
call is answered 503 at once (Retry-After) instead of taking one of the last
threads. Those stay for the pages and the healthcheck, so a stuck database
writer slows the api down but never takes the whole ui with it.

A request whose answer was never closed would stay in the list, and enough of
them would shed for good. So every look drops those whose thread has ended, and
the log names what the rest are.

And the heavy reads (#2816: the player's catalogs, discover's rows) get half
of the threads the api may use, no more. under load 28 of 32 threads sat in
the same few catalog builds for minutes, and the cheap calls (sign-in state,
status, profiles, the player's setup) were turned away behind them.
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("request_watchdog")

FULL_FOR_SECONDS = 60
# threads kept free for the pages and the healthcheck while the api waits
SHED_RESERVE_MIN = 2
# api paths that are never turned away: the healthcheck and the boot screen
_NEVER_SHED = ("/api/startup-status",)
# reads that can take seconds on a big library under load. capped at half the
# api's threads, so the cheap calls always have the other half (#2816)
HEAVY_PREFIXES = (
    "/api/player/video-catalog",
    "/api/player/music-channels",
    "/api/player/music/listening",
    "/api/player/continue",
    "/api/games/player/catalog",
    "/api/discover/personalized/",
    "/api/discover/hidden-gems",
    "/api/video/dashboard/continue-watching",
)
_BUSY_BODY = (b'{"success": false, "error": "busy", '
              b'"message": "SoulSync is busy right now, try again in a few seconds."}')
CHECK_EVERY_SECONDS = 10
COOLDOWN_SECONDS = 300

_lock = threading.Lock()
_active: Dict[int, Dict[str, Any]] = {}
_started = False


def capacity() -> int:
    try:
        return max(1, int(os.environ.get("SOULSYNC_REQUEST_THREADS") or 8))
    except ValueError:
        return 8


def reserve() -> int:
    """threads an api call never takes: an eighth of them, at least two, but
    never more than a quarter (a pool of two or three sheds nothing)"""
    cap = capacity()
    return min(max(SHED_RESERVE_MIN, cap // 8), cap // 4)


def is_heavy(path: str) -> bool:
    return path.startswith(HEAVY_PREFIXES)


def heavy_budget() -> int:
    """heavy reads in flight at most: half of what the api may take, but at
    least four (one player page asks for four at once) on a small pool"""
    api = max(1, capacity() - reserve())
    return min(api, max(4, api // 2))


def should_shed(path: str, in_flight: int, heavy_in_flight: int = 0) -> bool:
    """turn this request away now: an api call (or a socket.io connection,
    which holds its thread while the tab is open and reconnects by itself)
    while only the reserve is left. pages, static files and the healthcheck
    always get through"""
    if is_heavy(path) and heavy_in_flight >= heavy_budget():
        return True
    if in_flight < capacity() - reserve():
        return False
    if path.startswith(_NEVER_SHED):
        return False
    return path.startswith("/api/") or path.startswith("/socket.io")


class _Tracked:
    """The response iterable, dropped from the list only once it is closed:
    a streamed response holds its thread until then."""

    def __init__(self, iterable, key):
        self._iterable, self._key = iterable, key

    def __iter__(self):
        return iter(self._iterable)

    def close(self):
        try:
            close = getattr(self._iterable, "close", None)
            if close:
                close()
        finally:
            _finish(self._key)


def _hook_close(result, key):
    """Leave the response object itself in place: gunicorn sends a file
    through sendfile only when it gets its own FileWrapper back. The request
    leaves the list when the response is closed."""
    original = getattr(result, "close", None)
    if original is None and isinstance(result, (list, tuple)):
        _finish(key)  # already complete; written out right after
        return result
    if original is not None:
        def close():
            try:
                original()
            finally:
                _finish(key)
        try:
            result.close = close
            return result
        except (AttributeError, TypeError):
            pass
    return _Tracked(result, key)


_shed = {"count": 0, "logged": 0.0}


def _note_shed(path: str, in_flight: int) -> None:
    """one warning a minute while it sheds, with how many it turned away and
    what holds the threads"""
    now = time.monotonic()
    with _lock:
        _shed["count"] += 1
        if now - _shed["logged"] < 60:
            return
        count, _shed["count"], _shed["logged"] = _shed["count"], 0, now
    logger.warning("Busy: %d of %d request threads taken, turned away %d api call(s) with 503 "
                   "(latest %s) so the pages stay up. They serve:\n%s",
                   in_flight, capacity(), count, path, describe(snapshot()))


def _drop_ended() -> None:
    """a request is over when its thread has ended, closed answer or not"""
    with _lock:
        for key, info in list(_active.items()):
            if not info["owner"].is_alive():
                del _active[key]


def _finish(key) -> None:
    with _lock:
        _active.pop(key, None)


IN_PROCESS = "soulsync.in_process"


def in_process_client(app, **kwargs):
    """app.test_client() for a request the server sends itself (the guide's
    inputs, MCP tools, the Discover warmer): marked, so the watchdog neither
    counts nor sheds it. it holds no server thread of its own, and a test
    client's response is not closed unless the caller closes it: counted,
    each one stayed in the list for good, and the guide's ~15 reads a build
    took the count to the shed line in minutes (every api call refused)"""
    client = app.test_client(**kwargs)
    base = getattr(client, "environ_base", None)  # flask's own client always has it
    if isinstance(base, dict):
        base[IN_PROCESS] = True
    return client


def track_requests(app: Callable) -> Callable:
    """WSGI middleware: record each request while it holds a thread."""
    counter = iter(range(1, 1 << 62))

    def wrapped(environ, start_response):
        if environ.get(IN_PROCESS):
            return app(environ, start_response)
        _ensure_watchdog()
        key = next(counter)
        path = environ.get("PATH_INFO") or "/"
        heavy = is_heavy(path)
        with _lock:
            in_flight = len(_active)
            heavy_in_flight = sum(1 for r in _active.values() if r.get("heavy")) if heavy else 0
        if should_shed(path, in_flight, heavy_in_flight):
            _note_shed(path, in_flight)
            start_response("503 Service Unavailable", [
                ("Content-Type", "application/json"), ("Retry-After", "5"),
                ("Content-Length", str(len(_BUSY_BODY)))])
            return [_BUSY_BODY]
        query = environ.get("QUERY_STRING") or ""
        if "transport=" in query:  # socket.io: polling or websocket says a lot
            path += "?" + "&".join(p for p in query.split("&") if p.startswith("transport="))
        with _lock:
            _active[key] = {"path": path, "method": environ.get("REQUEST_METHOD", ""),
                            "since": time.monotonic(), "heavy": heavy,
                            "owner": threading.current_thread(),
                            "thread": threading.current_thread().name}
        try:
            result = app(environ, start_response)
        except BaseException:
            _finish(key)
            raise
        return _hook_close(result, key)

    return wrapped


def snapshot() -> list:
    now = time.monotonic()
    with _lock:
        return sorted(({**info, "age_s": round(now - info["since"], 1)} for info in _active.values()),
                      key=lambda r: -r["age_s"])


def describe(requests: list) -> str:
    kinds = Counter(f'{r["method"]} {r["path"]}' for r in requests)
    lines = [f"  {count} x {what}" for what, count in kinds.most_common()]
    oldest = requests[0] if requests else None
    tail = (f"\n  oldest: {oldest['method']} {oldest['path']} for {oldest['age_s']:.0f}s "
            f"on {oldest['thread']}") if oldest else ""
    return "\n".join(lines) + tail


def check(now: Optional[float] = None, state: Optional[dict] = None,
          emit: Optional[Callable[[str], None]] = None) -> bool:
    """One look; True when it reported. ``state`` carries the full-since and
    last-report clocks between looks."""
    now = time.monotonic() if now is None else now
    state = state if state is not None else _state
    _drop_ended()
    requests = snapshot()
    if len(requests) < capacity():
        state["full_since"] = None
        return False
    if state.get("full_since") is None:
        state["full_since"] = now
        return False
    if now - state["full_since"] < FULL_FOR_SECONDS:
        return False
    if state.get("reported") is not None and now - state["reported"] < COOLDOWN_SECONDS:
        return False
    state["reported"] = now
    from core.db_lock_watchdog import format_thread_stacks
    message = (f"All {capacity()} request threads have been busy for "
               f"{now - state['full_since']:.0f}s, so new requests (the pages, the api, "
               f"the healthcheck) wait in line. What they are serving:\n"
               + describe(requests) + "\nEvery thread's stack:\n" + format_thread_stacks())
    (emit or (lambda text: logger.error("%s", text)))(message)
    return True


_state: dict = {"full_since": None, "reported": None}


def _ensure_watchdog() -> None:
    global _started
    if _started:
        return
    with _lock:
        if _started:
            return
        _started = True

    def run():
        while True:
            time.sleep(CHECK_EVERY_SECONDS)
            try:
                check()
            except Exception as exc:  # noqa: BLE001 - the watchdog never takes the server down
                logger.debug("request watchdog look failed: %s", exc)

    threading.Thread(target=run, name="RequestWatchdog", daemon=True).start()


__all__ = ["IN_PROCESS", "in_process_client", "track_requests", "check", "snapshot", "capacity",
           "reserve", "should_shed", "is_heavy", "heavy_budget"]
