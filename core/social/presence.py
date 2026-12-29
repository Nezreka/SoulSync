"""the strict presence hook (design §7.2, v2 §3.3).

hooked into the player's own presence beats (api/player.py's
POST/DELETE /api/player/presence, beside the scrobble tell): every beat
of a music track is offered here, and almost all of them go nowhere.

NOTHING is sent to the node unless the profile's local row says all of:
enabled AND show_now_playing AND (visibility == 'public' OR the cached
accepted_friend_count > 0) AND the play is not private — no private
session (core/personalized/listening_privacy.in_private_session) and no
excluded context (private_context: a "don't count plays" playlist, a
quarantine/review playback). when a profile stops, or a beat arrives
with the gate newly closed, the node's presence is cleared exactly
once.

the node call itself never rides the player's request: one thread does
them in order (a clear must not be overtaken by the send before it, and
only the last one of a profile matters), and a beat only re-sends when the track or the paused
state changed, or the heartbeat interval passed (the node debounces
further, 1 push / 5s per profile).
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("social.presence")

HEARTBEAT_SECONDS = 30.0


def gate_open(row: Optional[Dict[str, Any]], *, private: bool) -> bool:
    """the whole §3.3 gate as one pure check, so the matrix is testable"""
    if not row or not row.get("enabled"):
        return False
    if not row.get("show_now_playing"):
        return False
    if row.get("visibility") != "public" and int(row.get("accepted_friend_count") or 0) <= 0:
        return False
    return not private


def _payload(session: Any) -> Dict[str, Any]:
    meta = getattr(session, "meta", None) or {}
    duration = getattr(session, "duration", None)
    return {
        "track_title": str(meta.get("title") or "")[:200],
        "artist_name": str(meta.get("subtitle") or "")[:200],
        "album_name": str(meta.get("parent_title") or "")[:200],
        "duration_ms": int(duration * 1000) if duration else 0,
        "position_ms": int((getattr(session, "position", 0) or 0) * 1000),
        "paused": not bool(getattr(session, "playing", False)),
    }


class PresenceSync:
    """the gate plus the send-once bookkeeping. every dependency is a
    callable so the matrix is unit-testable without a node or a player:

    get_row(profile_id) -> the social_profiles_local row or None
    is_private(profile_id, session) -> bool
    send(row, payload) / clear(row) -> the node calls
    """

    def __init__(self, *, get_row: Callable, is_private: Callable,
                 send: Callable, clear: Callable,
                 clock: Callable[[], float] = time.time):
        self._get_row = get_row
        self._is_private = is_private
        self._send = send
        self._clear = clear
        self._clock = clock
        self._lock = threading.Lock()
        # profile_id -> {"mark": (item_id, paused), "sent_at": float}
        self._live: Dict[int, Dict[str, Any]] = {}
        # profile_id -> generation, bumped by every clear decision. a
        # beat records its mark only when the generation is unchanged
        # since its send began: a stop that lands DURING a send must
        # not be overwritten by the beat's bookkeeping (the stop found
        # no mark to clear, so without the generation check the beat
        # would resurrect a presence nobody cleared)
        self._gen: Dict[int, int] = {}

    def beat(self, profile_id: int, session: Any) -> bool:
        """one playback beat. True when a presence push went out and
        is the live one"""
        if session is None or getattr(session, "item_type", None) != "track":
            return False
        pid = int(profile_id)
        row = self._get_row(pid)
        if not gate_open(row, private=False):       # nearly everybody: nothing more to look up
            self._clear_once(pid, row)
            return False
        try:
            private = bool(self._is_private(pid, session))
        except Exception:  # noqa: BLE001 - can't tell means it counts as private: say nothing
            logger.debug("presence privacy check failed for %s", pid, exc_info=True)
            private = True
        if not gate_open(row, private=private):
            self._clear_once(pid, row)
            return False
        payload = _payload(session)
        if not payload["track_title"]:
            return False
        mark = (str(getattr(session, "item_id", "")), payload["paused"])
        now = self._clock()
        with self._lock:
            live = self._live.get(pid)
            if live and live["mark"] == mark and now - live["sent_at"] < HEARTBEAT_SECONDS:
                return False
            gen = self._gen.get(pid, 0)
        # the mark is recorded only AFTER the send, and only when it
        # didn't raise: a failed send leaves no mark, so the next beat
        # retries instead of the heartbeat window suppressing it
        try:
            self._send(row, payload)
        except Exception:  # noqa: BLE001 - presence is best-effort; no mark, next beat retries
            logger.debug("presence send failed for %s", pid, exc_info=True)
            return False
        with self._lock:
            raced = self._gen.get(pid, 0) != gen
            if not raced:
                self._live[pid] = {"mark": mark, "sent_at": now}
        if raced:
            # a stop/clear decision landed while this send was in
            # flight and found nothing to clear: clear the push that
            # just went out, so the node doesn't keep a presence for
            # a stopped screen
            if row:
                try:
                    self._clear(row)
                except Exception:  # noqa: BLE001
                    logger.debug("presence race clear failed for %s", pid, exc_info=True)
            return False
        return True

    def stop(self, profile_id: int) -> bool:
        """playback stopped: clear the node's presence, once"""
        pid = int(profile_id)
        return self._clear_once(pid, self._get_row(pid))

    def _clear_once(self, pid: int, row: Optional[Dict[str, Any]]) -> bool:
        with self._lock:
            # every clear decision bumps the generation, even with no
            # live mark: an in-flight beat must learn its send raced
            self._gen[pid] = self._gen.get(pid, 0) + 1
            was_live = self._live.pop(pid, None) is not None
        if not was_live or not row:
            return False
        self._clear(row)
        return True


# ── the live wiring ──────────────────────────────────────────────────────

def _real_is_private(profile_id: int, session: Any) -> bool:
    from core.personalized import listening_privacy
    from core.social.access import allowed
    from database.music_database import get_database

    db = get_database()
    if not allowed(db, profile_id):     # the right was taken away since
        return True
    if listening_privacy.in_private_session(db, profile_id):
        return True
    return listening_privacy.private_context(db, profile_id, getattr(session, "context", None))


class _Line:
    """what still has to be said to the node: the last word per profile, one
    after the other. the thread ends when there's nothing left"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next: Dict[int, Callable[[], None]] = {}
        self._going = False

    def put(self, profile_id: int, say: Callable[[], None]) -> None:
        with self._lock:
            self._next[int(profile_id)] = say
            if self._going:
                return
            self._going = True
        threading.Thread(target=self._run, name="social-presence", daemon=True).start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._next:
                    self._going = False
                    return
                say = self._next.pop(next(iter(self._next)))
            try:
                say()
            except Exception:  # noqa: BLE001 - presence is best-effort, always
                logger.debug("presence call failed", exc_info=True)


_line = _Line()


def _real_send(row: Dict[str, Any], payload: Dict[str, Any]) -> None:
    from core.settings import config_manager
    from core.social import metasync_social as MS

    _line.put(row["profile_id"], lambda: MS.push_presence(config_manager, row, payload))


def _real_clear(row: Dict[str, Any]) -> None:
    from core.settings import config_manager
    from core.social import metasync_social as MS

    _line.put(row["profile_id"], lambda: MS.clear_presence(config_manager, row))


_sync: Optional[PresenceSync] = None
_sync_lock = threading.Lock()


def _default_sync() -> PresenceSync:
    global _sync
    with _sync_lock:
        if _sync is None:
            from database.player_database import get_player_database

            _sync = PresenceSync(
                get_row=lambda pid: get_player_database().get_social_profile(pid),
                is_private=_real_is_private, send=_real_send, clear=_real_clear)
        return _sync


def on_beat(profile_id: int, session: Any) -> None:
    """api/player.py's presence beat calls this with the Session it just
    stored. never raises, never blocks the beat"""
    try:
        _default_sync().beat(profile_id, session)
    except Exception:  # noqa: BLE001
        logger.debug("social presence beat failed", exc_info=True)


def on_stop(profile_id: int) -> None:
    """api/player.py's presence DELETE calls this: the screen stopped"""
    try:
        _default_sync().stop(profile_id)
    except Exception:  # noqa: BLE001
        logger.debug("social presence stop failed", exc_info=True)


__all__ = ["PresenceSync", "gate_open", "on_beat", "on_stop"]
