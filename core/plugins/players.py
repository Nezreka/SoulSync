"""what people play, for the plugins that were allowed to know: told when it
starts, pauses, goes on, stops and is over, and asked what's on right now. and
driving a player, for the ones that may (core/player/browsers.py for a browser,
core/player/remote.py for the tv and phone app).

always one person's own players. nobody hears of a private session, of a
playlist that doesn't count, or of the guest.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple

from core.player import presence
from utils.logging_config import get_logger

logger = get_logger("plugins.players")

KINDS = {"track": "song", "movie": "movie", "episode": "episode", "youtube": "video", "home": "home_video",
         "audiobook": "book", "podcast_episode": "podcast"}
MOST = 100                  # songs put on at once
HOW = ("now", "next", "last")
DO = ("play", "pause", "toggle", "next", "prev", "stop", "seek", "volume", "put")


class Cant(Exception):  # noqa: N818
    """why it can't be done, for the plugin"""


# ── hearing it ───────────────────────────────────────────────────────────

_now: Dict[Tuple[int, str], Dict[str, Any]] = {}    # what each player did last
_lock = threading.Lock()


def _face(item_type: str, item_id: Any, meta: Mapping[str, Any]) -> Dict[str, Any]:
    kind = KINDS.get(item_type, item_type)
    out: Dict[str, Any] = {"kind": kind, "id": int(item_id) if str(item_id).isdigit() else None,
                           "title": meta.get("title") or ""}
    if kind == "song":
        return {**out, "artist": meta.get("subtitle") or "", "album": meta.get("parent_title") or ""}
    parent = str(meta.get("parent_id") or "")
    return {**out, "subtitle": meta.get("subtitle") or "", "of": meta.get("parent_title") or "",
            **({"show_id": int(parent)} if kind == "episode" and parent.isdigit() else {})}


def _seen(s: presence.Session, now: float) -> Dict[str, Any]:
    at = float(s.position or 0.0) + (max(0.0, now - s.seen) if s.playing else 0.0)
    return {**_face(s.item_type, s.item_id, s.meta), "playing": s.playing, "live": s.live,
            "position_s": round(min(at, s.duration) if s.duration else at, 1), "duration_s": s.duration}


def _name(client: Mapping[str, Any]) -> str:
    return client.get("name") or " on ".join(
        x for x in (client.get("device"), client.get("platform")) if x) or client.get("product") or "A player"


def _private(db: Any, profile: int, context: Any) -> bool:
    from core.guest import is_guest
    from core.personalized.listening_privacy import in_private_session, private_context
    return is_guest(profile, db) or in_private_session(db, profile) or private_context(db, profile, context)


def _wanted(event: str) -> bool:
    from core.plugins import background
    return background.wanted(event)


def _tell(db: Any, profile: int, event: str, about: Dict[str, Any], *, screen: str = "", context: Any = None) -> None:
    from core.plugins import background, places
    if places.allowed(db, profile) and not _private(db, profile, context):
        background.live(event, about, profile, screen)


def beat(db: Any, s: Optional[presence.Session]) -> None:
    """every beat of every player comes by here: nothing is done while nobody listens"""
    if s is None or not _wanted("playback_changed"):
        return
    key, item = (s.profile_id, s.session), (s.item_type, s.item_id)
    with _lock:
        was = _now.get(key)
        if was and was["item"] == item:
            state = None if was["playing"] == s.playing else "resumed" if s.playing else "paused"
        else:
            state = "started" if s.playing else None
            if was is None and state is None:
                return              # opened and not started yet
        _now[key] = {"item": item, "playing": s.playing, "session": s}
    if state:
        _change(db, s, state)


def _change(db: Any, s: presence.Session, state: str) -> None:
    try:
        _tell(db, s.profile_id, "playback_changed", {"state": state, "player": _name(s.client), **_seen(s, time.time()),
                                                     "playing": state in ("started", "resumed")},
              screen=s.session, context=s.context)
    except Exception:  # noqa: BLE001 - whoever plays goes on
        logger.debug("a plugin wasn't told what plays", exc_info=True)


def stopped(db: Any, profile: int, session: str) -> None:
    with _lock:
        was = _now.pop((int(profile), str(session)), None)
    if was:
        _change(db, was["session"], "stopped")


def known() -> bool:
    return bool(_now)


def sweep(db: Any) -> None:
    """players that went without a word (a closed laptop) have stopped"""
    if not _now:
        return
    here = {(s.profile_id, s.session) for s in presence.everyone()}
    with _lock:
        gone = [k for k in _now if k not in here]
    for profile, session in gone:
        stopped(db, profile, session)


def played(db: Any, profile: Optional[int], item_type: str, item_id: Any, meta: Mapping[str, Any], *,
           context: Any = None) -> None:
    """it was heard or watched, not only started"""
    if profile is None or not _wanted("played"):
        return
    try:
        _tell(db, int(profile), "played", _face(item_type, item_id, meta), context=context)
    except Exception:  # noqa: BLE001 - the play counts either way
        logger.debug("a plugin wasn't told what was played", exc_info=True)


# ── what there is, and driving it ────────────────────────────────────────

def screens(db: Any, profile: int, *, idle: bool = False) -> List[Dict[str, Any]]:
    """this person's players, the ones that play first. ``idle``: tvs that are on
    and play nothing too"""
    from core.guest import is_guest
    from core.player import browsers, remote
    if is_guest(profile, db):
        return []
    now, out, devices = time.time(), [], set()
    driven = {b["session"]: b for b in browsers.listing(profile, now=now)}
    for s in presence.everyone(now=now):
        if s.profile_id != int(profile):
            continue
        row = {"name": _name(s.client), "now": _seen(s, now), "volume": None, "can": []}
        if s.device_id is not None:
            devices.add(str(s.device_id))
            can = ["play", "pause", "toggle", "next", "prev", "stop", "seek", "put"]
            row.update(id=f"screen:{s.device_id}", can=can if remote.online(str(s.device_id), now=now) else [])
        else:
            told = driven.get(s.session)
            row.update(id=f"browser:{s.session}", can=list(DO) if told else [],
                       volume=told and (0 if told["muted"] else told["volume"]))
        out.append(row)
    if idle:
        from core.connect import device_tokens as T
        for d in T.list_devices(db, now=now):
            if d.get("profile_id") == int(profile) and str(d["id"]) not in devices and remote.online(str(d["id"]), now=now):
                out.append({"id": f"screen:{d['id']}", "name": d.get("name") or "A screen", "now": None, "volume": None,
                            "can": ["put"]})
    return sorted(out, key=lambda r: (r["now"] is None, not (r["now"] or {}).get("playing")))


def drive(db: Any, profile: int, player: Any, do: str, *, seconds: Any = None, percent: Any = None,
          items: Optional[List[Dict[str, Any]]] = None, how: str = "now") -> str:
    """tell one of them, or without ``player`` the one that plays. the name of it"""
    from core.player import browsers, remote
    if do not in DO:
        raise Cant(f"do has to be one of {', '.join(DO)}")
    there = screens(db, profile, idle=True)
    if player is None:
        found = next((s for s in there if do in s["can"]), None)
        if found is None:
            raise Cant("Nothing is playing that could do that")
    else:
        found = next((s for s in there if s["id"] == player), None)
        if found is None:
            raise Cant("That player isn't there any more")
        if do not in found["can"]:
            raise Cant(f"{found['name']} can't do that")
    where, ident = found["id"].split(":", 1)
    args: Dict[str, Any] = {}
    if do == "seek":
        args = {"ms": _number(seconds, "seconds") * 1000}
    elif do == "volume":
        args = {"percent": _number(percent, "percent")}
    try:
        if where == "browser":
            if do == "put":
                browsers.put(profile, ident, items or [], how)
            else:
                browsers.tell(profile, ident, do, args)
        elif do == "put":
            _on_a_screen(ident, items or [], how, found["now"] is not None)
        else:
            remote.send(ident, do, args)
    except browsers.NotThere:
        raise Cant("That player isn't there any more") from None
    except remote.RemoteError as exc:
        raise Cant(str(exc)) from None
    return found["name"]


def _on_a_screen(device: str, items: List[Dict[str, Any]], how: str, busy: bool) -> None:
    """the apps take one after the other. their inbox holds MAX_QUEUE"""
    from core.player import remote
    if not items:
        raise Cant("There is nothing to put on")
    first = how == "now" or not busy
    for n, one in enumerate(items[:remote.MAX_QUEUE - 1]):
        meta = one.get("meta") or {}
        remote.send(device, "play_item" if first and n == 0 else "enqueue", {
            "item_type": one["item_type"], "item_id": one["item_id"],
            **{k: meta.get(k) for k in ("title", "subtitle", "artwork", "parent_id")}})


def _number(raw: Any, what: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw != raw or not 0 <= raw < 1e6:
        raise Cant(f"{what} has to be a number")
    return int(raw)


def _reset_for_tests() -> None:
    with _lock:
        _now.clear()
