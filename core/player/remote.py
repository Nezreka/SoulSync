"""play on: a phone drives another SoulSync screen through the server.

a screen that can be driven (the TV app) waits on its inbox while it's open
(``wait``, a long poll); that wait is also how it reads as online. a phone
puts commands in a screen's inbox (``send``) and reads what the screen is
playing from presence (core/player/presence.py, the beats carry the device).

kept in memory: one gunicorn worker serves everything (gunicorn.conf.py),
and a command nobody picked up in a minute is stale anyway. a screen holds
one request thread for each wait, so only so many wait at once; the rest
are answered empty at once and ask again a little later.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from typing import Any, Deque, Dict, List, Optional

ACTIONS = frozenset({"play_item", "enqueue", "play", "pause", "toggle", "seek", "seek_by", "next", "prev", "stop"})
ONLINE_SECONDS = 60.0        # a screen that waited this recently is there
COMMAND_TTL = 60.0           # a command not taken by then is dropped
MAX_QUEUE = 20               # per screen
MAX_WAITERS = 8              # request threads a long poll may hold at once
MAX_WAIT = 25.0

_ARG_KEYS = {
    "play_item": ("item_type", "item_id", "title", "subtitle", "artwork", "parent_id", "part", "position_ms"),
    # up next on the screen, after what it plays now
    "enqueue": ("item_type", "item_id", "title", "subtitle", "artwork", "parent_id", "part"),
    "seek": ("ms",),
    "seek_by": ("ms",),
    # browsers only (core/player/browsers.py): a paired screen isn't sent these
    "volume": ("percent",),
    "jump": ("index", "item_id"),
    # what to put on comes beside these (browsers.put)
    "put": ("how",),
}
_NUMBERS = ("ms", "position_ms", "percent", "index")


class RemoteError(ValueError):
    pass


_cond = threading.Condition()
_inbox: Dict[str, Deque[Dict[str, Any]]] = {}
_last_wait: Dict[str, float] = {}
_waiting = 0


def _clean_args(action: str, args: Any) -> Dict[str, Any]:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise RemoteError("args must be an object")
    out: Dict[str, Any] = {}
    for key in _ARG_KEYS.get(action, ()):
        if key not in args or args[key] is None:
            continue
        v = args[key]
        if key in _NUMBERS:
            try:
                v = int(v)
            except (TypeError, ValueError, OverflowError):
                raise RemoteError(f"{key} must be a whole number") from None
            if key in ("position_ms", "percent", "index") and v < 0:
                v = 0
            if key == "percent":
                v = min(v, 100)
        else:
            v = str(v)[:300]
        out[key] = v
    if action in ("play_item", "enqueue") and not (out.get("item_type") and out.get("item_id")):
        raise RemoteError(f"{action} needs an item_type and an item_id")
    if action in ("seek", "seek_by") and "ms" not in out:
        raise RemoteError(f"{action} needs ms")
    if action == "volume" and "percent" not in out:
        raise RemoteError("volume needs a percent")
    if action == "jump" and not ("index" in out and out.get("item_id")):
        raise RemoteError("jump needs an index and an item_id")
    return out


def send(device_id: str, action: str, args: Any = None, *, now: Optional[float] = None,
         actions: frozenset = ACTIONS, more: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """put a command in ``device_id``'s inbox and wake its wait. ``more``: args
    of ours, already clean"""
    if action not in actions:
        raise RemoteError(f"unknown action {action!r}")
    cmd = {"id": uuid.uuid4().hex[:12], "action": action, "args": {**_clean_args(action, args), **(more or {})},
           "at": now if now is not None else time.time()}
    with _cond:
        q = _inbox.setdefault(str(device_id), deque(maxlen=MAX_QUEUE))
        q.append(cmd)
        _cond.notify_all()
    return {k: cmd[k] for k in ("id", "action", "args")}


def _take(device_id: str, now: float, ttl: float = COMMAND_TTL) -> List[Dict[str, Any]]:
    q = _inbox.get(device_id)
    if not q:
        return []
    fresh = [c for c in q if now - c["at"] <= ttl]
    q.clear()
    return [{k: c[k] for k in ("id", "action", "args")} for c in fresh]


def take(device_id: str, *, ttl: float = COMMAND_TTL, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """what waits in this inbox, at once: for one that doesn't wait on it"""
    with _cond:
        return _take(str(device_id), now if now is not None else time.time(), ttl)


def wait(device_id: str, seconds: float = MAX_WAIT, *, clock=time.time) -> List[Dict[str, Any]]:
    """the screen's long poll: what's waiting, or what arrives within
    ``seconds``. with too many waits already held it answers at once"""
    global _waiting
    device_id = str(device_id)
    seconds = max(0.0, min(float(seconds), MAX_WAIT))
    with _cond:
        _last_wait[device_id] = clock()
        got = _take(device_id, clock())
        if got or seconds <= 0 or _waiting >= MAX_WAITERS:
            return got
        _waiting += 1
        try:
            deadline = clock() + seconds
            while True:
                left = deadline - clock()
                if left <= 0:
                    return []
                _cond.wait(left)
                got = _take(device_id, clock())
                if got:
                    return got
        finally:
            _waiting -= 1
            _last_wait[device_id] = clock()


def online(device_id: str, *, now: Optional[float] = None) -> bool:
    seen = _last_wait.get(str(device_id))
    return seen is not None and (now if now is not None else time.time()) - seen <= ONLINE_SECONDS


def forget(device_id: str) -> None:
    with _cond:
        _inbox.pop(str(device_id), None)
        _last_wait.pop(str(device_id), None)


def _reset_for_tests() -> None:
    global _waiting
    with _cond:
        _inbox.clear()
        _last_wait.clear()
        _waiting = 0


__all__ = ["ACTIONS", "MAX_WAITERS", "ONLINE_SECONDS", "RemoteError", "forget", "online", "send",
           "take", "wait"]
