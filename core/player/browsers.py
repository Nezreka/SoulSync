"""your other browsers: what plays in them, and driving one from another.

a tab in /player that plays something says so in its presence beats
(core/player/presence.py), and that it takes orders (``remote`` in the beat).
an order waits in the same kind of inbox a paired screen has
(core/player/remote.py). a browser holds no request open for it: its page is
nudged over the profile's socket room and fetches it, and its next beat brings
it when that nudge was lost.

a browser says what is in its queue only while somebody looks at it.

only ever within one profile, for admins too, and never for the guest: that
one profile is many people. in memory, like presence.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from core.player import presence, remote
from core.player.progress import clean_meta

# an order a browser didn't fetch by then is dropped: it was about that moment
ORDER_TTL = 20.0
# somebody who looked this recently is still looking
WATCHED_FOR = 12.0
# songs of a queue kept here, around the one that plays
MAX_QUEUE = 1000

ACTIONS = frozenset({"play", "pause", "toggle", "seek", "next", "prev", "stop", "volume", "jump"})


class NotThere(LookupError):
    """not a browser of this profile that plays, or not any more"""


@dataclass
class _Browser:
    # the browser it's a tab of: two tabs on one computer have the same
    key: str = ""
    volume: Optional[int] = None
    muted: bool = False
    plays: Tuple = ()
    queue: Optional[Dict[str, Any]] = None
    watched: float = float("-inf")


_browsers: Dict[Tuple[int, str], _Browser] = {}
_lock = threading.Lock()


def _inbox(profile_id: int, session: str) -> str:
    return f"browser:{int(profile_id)}:{session}"


def _nudge(profile_id: int, session: str, what: str) -> None:
    """tell this profile's open pages: ``order`` and ``look`` are for the
    browser named, ``changed`` for the ones that show it"""
    from core.profile_notify import push
    push(profile_id, "player:remote", {"session": session, "what": what})


def _guest(profile_id: Any) -> bool:
    from core.guest import is_guest
    return is_guest(profile_id)


def _percent(v: Any) -> Optional[int]:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v:
        return None
    return int(max(0, min(100, v)))


def _drop(key: Tuple[int, str]) -> bool:
    remote.forget(_inbox(*key))
    return _browsers.pop(key, None) is not None


def _here(profile_id: int, now: float) -> Dict[str, Tuple[presence.Session, _Browser]]:
    """this profile's browsers that play something, by session"""
    playing = {s.session: s for s in presence.everyone(now=now)
               if s.profile_id == int(profile_id) and s.device_id is None}
    with _lock:
        for k in [k for k in _browsers if k[0] == int(profile_id) and k[1] not in playing]:
            _drop(k)
        return {sid: (s, _browsers[(int(profile_id), sid)]) for sid, s in playing.items()
                if (int(profile_id), sid) in _browsers}


def _one(profile_id: int, session: str, now: float) -> Tuple[presence.Session, _Browser]:
    got = _here(profile_id, now).get(str(session or ""))
    if got is None:
        raise NotThere(session)
    return got


# ── the browser that plays ───────────────────────────────────────────────

def beat(profile_id: int, body: Any, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the ``remote`` half of a presence beat that was kept: ``{key, volume,
    muted}``. the answer: the orders waiting, whether somebody looks at it, and
    whether its queue is known. None for a screen that takes no orders"""
    told = body.get("remote") if isinstance(body, dict) else None
    if not isinstance(told, dict) or _guest(profile_id):
        return None
    t = time.time() if now is None else now
    session = str(body.get("session") or "")[:64]
    plays = (str(body.get("item_type")), str(body.get("item_id")), bool(body.get("playing")))
    with _lock:
        b = _browsers.setdefault((int(profile_id), session), _Browser())
        changed = b.plays != plays
        b.plays = plays
        b.key = str(told.get("key") or "")[:80]
        b.volume = _percent(told.get("volume"))
        b.muted = bool(told.get("muted"))
        watched, known = t - b.watched < WATCHED_FOR, b.queue is not None
    if changed or watched:
        _nudge(profile_id, session, "changed")
    return {"orders": remote.take(_inbox(profile_id, session), ttl=ORDER_TTL, now=t),
            "watched": watched, "known": known}


def orders(profile_id: int, session: str, *, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """what waits for this browser, which was nudged"""
    t = time.time() if now is None else now
    _one(profile_id, session, t)
    return remote.take(_inbox(profile_id, session), ttl=ORDER_TTL, now=t)


def _item(v: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(v, dict) or v.get("item_type") not in presence.KIND_PERMISSIONS or not v.get("item_id"):
        return None
    seconds = v.get("duration")
    ok = isinstance(seconds, (int, float)) and not isinstance(seconds, bool) and 0 < seconds < 1e6
    return {"item_type": v["item_type"], "item_id": str(v["item_id"])[:200],
            "duration": float(seconds) if ok else None, "missing": bool(v.get("missing")),
            "meta": clean_meta(v.get("meta")) or {}}


def say(profile_id: int, session: str, body: Any, *, now: Optional[float] = None) -> None:
    """a browser says what is in its queue: ``{items, index, first, total}``,
    ``first`` being where these start in the whole queue"""
    t = time.time() if now is None else now
    _, b = _one(profile_id, session, t)
    if not isinstance(body, dict) or not isinstance(body.get("items"), list):
        raise ValueError("a queue needs its items")
    items = [_item(x) for x in body["items"][:MAX_QUEUE]]
    if None in items:
        raise ValueError("a queue item needs an item_type and an item_id")

    def whole(name: str) -> int:
        n = body.get(name)
        return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0

    b.queue = {"items": items, "index": whole("index"), "first": whole("first"),
               "total": max(whole("total"), len(items)),
               # a listening party's queue, live tv: not this browser's to hand over
               "fixed": bool(body.get("fixed"))}
    _nudge(profile_id, str(session), "changed")


def gone(profile_id: int, session: str) -> None:
    """it stopped"""
    with _lock:
        had = _drop((int(profile_id), str(session or "")))
    if had:
        _nudge(profile_id, str(session), "changed")


# ── the browser that drives ──────────────────────────────────────────────

def _row(s: presence.Session, b: _Browser, now: float, key: str) -> Dict[str, Any]:
    position = float(s.position or 0.0) + (max(0.0, now - s.seen) if s.playing else 0.0)
    if s.duration:
        position = min(position, float(s.duration))
    name = " on ".join(x for x in (s.client.get("device"), s.client.get("platform")) if x)
    return {
        "session": s.session, "name": name or "Another browser", "same_browser": bool(key) and b.key == key,
        "volume": b.volume, "muted": b.muted, "seen": round(max(0.0, now - s.seen), 1),
        "now": {"item_type": s.item_type, "item_id": s.item_id, "position": position,
                "duration": s.duration, "playing": s.playing, "live": s.live,
                **{k: s.meta.get(k) for k in ("title", "subtitle", "artwork", "href")}},
    }


def listing(profile_id: int, *, mine: str = "", key: str = "",
            now: Optional[float] = None) -> List[Dict[str, Any]]:
    """this profile's other browsers, the ones playing first"""
    t = time.time() if now is None else now
    rows = [_row(s, b, t, key) for sid, (s, b) in _here(profile_id, t).items() if sid != mine]
    rows.sort(key=lambda r: (not r["now"]["playing"], r["seen"]))
    return rows


def look(profile_id: int, session: str, *, key: str = "", now: Optional[float] = None) -> Dict[str, Any]:
    """one of them with its queue, which it's asked for the first time
    (``queue`` is None until it said)"""
    t = time.time() if now is None else now
    s, b = _one(profile_id, session, t)
    with _lock:
        if t - b.watched >= WATCHED_FOR:
            # nobody looked for a while: what it said then may be long gone
            b.queue = None
        b.watched = t
        ask = b.queue is None
    if ask:
        _nudge(profile_id, session, "look")
    return {**_row(s, b, t, key), "queue": b.queue}


def tell(profile_id: int, session: str, action: str, args: Any = None, *,
         now: Optional[float] = None) -> Dict[str, Any]:
    """an order for one of them. raises NotThere, or RemoteError for one that
    makes no sense"""
    t = time.time() if now is None else now
    _one(profile_id, session, t)
    cmd = remote.send(_inbox(profile_id, session), action, args, now=t, actions=ACTIONS)
    _nudge(profile_id, session, "order")
    return cmd


def put(profile_id: int, session: str, items: List[Any], how: str = "now", *,
        now: Optional[float] = None) -> Dict[str, Any]:
    """these play there instead of what does (``now``), after the one that plays
    (``next``) or after everything (``last``). only from the server itself: a
    plugin somebody allowed to (core/plugins/players.py)"""
    t = time.time() if now is None else now
    _one(profile_id, session, t)
    clean = [x for x in (_item(one) for one in items[:MAX_QUEUE]) if x]
    if not clean:
        raise remote.RemoteError("there is nothing to put on")
    cmd = remote.send(_inbox(profile_id, session), "put", {"how": how}, now=t, actions=ACTIONS | {"put"},
                      more={"items": clean})
    _nudge(profile_id, session, "order")
    return cmd


def _reset_for_tests() -> None:
    with _lock:
        for k in list(_browsers):
            _drop(k)


__all__ = ["ACTIONS", "NotThere", "beat", "gone", "listing", "look", "orders", "put", "say", "tell"]
