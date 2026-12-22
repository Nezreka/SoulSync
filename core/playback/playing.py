"""the song a profile hears right now, wherever it plays.

the web player, the apps and the tvs say so every few seconds
(core/player/presence.py). the sidebar player and other music apps only say
that a song started, so that's remembered here until it should be over; the
sidebar player also says when it pauses, goes on or jumps.

in memory: it's about now.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional

# past the end of a song nobody said more about
OVER = 15
# how long a song of unknown length is believed
UNKNOWN = 600

_said: Dict[int, Dict[str, Any]] = {}
_lock = threading.Lock()


def _seconds(value: Any) -> float:
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return 0.0
    return n if 0 < n < 864000 else 0.0


def say(profile_id: Any, track: Optional[Dict[str, Any]], *, position: Any = 0, playing: bool = True,
        context: Optional[Dict[str, Any]] = None, now: Optional[float] = None) -> None:
    """a player without beats started this song, or went on with it. None, or
    ``playing=False``: it paused or stopped"""
    if profile_id is None:
        return
    pid = int(profile_id)
    t = time.time() if now is None else now
    with _lock:
        if not track or not playing or not track.get("title"):
            _said.pop(pid, None)
            return
        _said[pid] = {
            "title": str(track.get("title") or "")[:500], "artist": str(track.get("artist") or "")[:500],
            "album": str(track.get("album") or "")[:500], "duration": _seconds(track.get("duration_seconds")),
            "position": _seconds(position), "at": t, "context": context}


def _from_players(profile_id: int, now: float) -> Optional[Dict[str, Any]]:
    from core.player import presence
    best = None
    for s in presence.everyone(now=now):
        if s.profile_id != profile_id or s.item_type != "track" or not s.playing:
            continue
        if best is None or s.started > best.started:
            best = s
    if best is None or not best.meta.get("title"):
        return None
    return {"title": best.meta["title"], "artist": best.meta.get("subtitle") or "",
            "album": best.meta.get("parent_title") or "", "duration": float(best.duration or 0),
            "position": best.position + max(0.0, now - best.seen), "since": best.started,
            "context": best.context}


def _from_said(profile_id: int, now: float) -> Optional[Dict[str, Any]]:
    with _lock:
        s = _said.get(profile_id)
        if s is None:
            return None
        gone = now - s["at"]
        left = s["duration"] - s["position"] + OVER if s["duration"] else UNKNOWN
        if gone > left:
            _said.pop(profile_id, None)
            return None
    return {**{k: s[k] for k in ("title", "artist", "album", "duration", "context")},
            "position": s["position"] + max(0.0, gone), "since": s["at"]}


def song_of(db: Any, profile_id: Any, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """{title, artist, album, duration, position} in seconds, for showing to
    others: the last one started when two play. None when nothing plays, in a
    private session, and for a playlist that doesn't count plays"""
    if profile_id is None:
        return None
    pid = int(profile_id)
    t = time.time() if now is None else now
    found = [s for s in (_from_players(pid, t), _from_said(pid, t)) if s]
    if not found:
        return None
    song = max(found, key=lambda s: s["since"])
    from core.personalized.listening_privacy import in_private_session, private_context
    if in_private_session(db, pid, unsure=True) or private_context(db, pid, song["context"]):
        return None
    if song["duration"]:
        song["position"] = min(song["position"], song["duration"])
    return {k: song[k] for k in ("title", "artist", "album", "duration", "position")}


def forget(profile_id: Any) -> None:
    with _lock:
        _said.pop(int(profile_id), None)


__all__ = ["say", "song_of", "forget"]
