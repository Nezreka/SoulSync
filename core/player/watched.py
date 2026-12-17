"""a movie or episode played through in the player counts as watched: in
soulsync's video library and on the media server account, the same way the
detail page's watched toggle does (core.video.watch_scope decides whose
watch state it is: #1941).

the player asks once it's into the credits (WATCHED_AT of the way), the
way plex does, since most people close a film before its last frame.
the mark runs in the background: pushing it to a media server can be slow
and the player doesn't wait on it.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("player.watched")

# what counts as watched: this much of the way through
WATCHED_AT = 0.92
# push resume offsets to Plex/Jellyfin at most once per 30s per (watcher, item)
PROGRESS_PUSH_INTERVAL_S = 30.0
_progress_push_lock = threading.Lock()
_progress_push_last: dict = {}

KINDS = {"movie": "movie", "episode": "episode", "season": "season", "show": "show"}


def _spawn(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, daemon=True, name="player-watched").start()


def mark(item_type: str, item_id, *, watched: bool = True, spawn: Optional[Callable] = None) -> bool:
    """mark a movie, episode, season, or show watched/unwatched for the
    requesting profile. False: not a video, or a profile with no watch state
    of its own (it can't mark, #1941)"""
    kind = KINDS.get(str(item_type or ""))
    if not kind:
        return False
    try:
        vid = int(item_id)
    except (TypeError, ValueError):
        return False
    from core.video.watch_scope import current_watcher
    watcher = current_watcher()  # read here: the thread has no request
    if not watcher.can_mark:
        return False
    from api.video import get_video_db
    db = get_video_db()
    flag = bool(watched)
    # the library's own state (and its resume point) changes now, before the
    # answer goes back: the server push is slow, and the page that asks again
    # straight after read the old offset and resumed there. the thread does
    # it again with the push (it's idempotent)
    try:
        db.set_watch_state(kind, vid, flag, watcher=watcher.rows)
    except Exception:  # noqa: BLE001 - the thread still has its go
        logger.debug("player: local watched=%s for %s %s failed", flag, kind, vid, exc_info=True)

    def run():
        from core.video import metadata as med
        try:
            res = med.set_watched(db, kind, vid, flag, push=watcher.push,
                                  watcher=watcher.rows, member_token=watcher.token)
            if not res.get("ok"):
                logger.info("player: %s %s not marked watched=%s (%s)", kind, vid, flag, res.get("error"))
            elif watcher.push and res.get("on_server") and not res.get("pushed"):
                # local only: the next scan reads the server and can undo it
                logger.warning("player: %s %s marked watched=%s here but the media server was not told",
                               kind, vid, flag)
        except Exception:  # noqa: BLE001 - a missed mark never breaks playback
            logger.warning("player: marking %s %s watched=%s failed", kind, vid, flag, exc_info=True)

    (spawn or _spawn)(run)
    return True


def reset_places(player_db, profile_id: Optional[int], item_type: str, item_id, watched: bool,
                 video_db=None) -> int:
    """the player's own rows for a watched toggle on a movie, episode, season
    or show: watched finishes them (the place goes to the end, so the next
    play starts over and continue watching drops it), unwatched drops them
    (starts at 0, not finished). a season or show does each of its episodes.
    both toggle routes call this, so they agree. returns how many rows"""
    from core.player import progress
    if profile_id is None or player_db is None:
        return 0
    kind = KINDS.get(str(item_type or ""))
    if not kind:
        return 0
    if kind in ("movie", "episode"):
        return progress.mark_many(player_db, int(profile_id), kind, [str(item_id)], bool(watched))
    try:
        sid = int(item_id)
    except (TypeError, ValueError):
        return 0
    if video_db is None:
        from api.video import get_video_db
        video_db = get_video_db()
    col = "show_id" if kind == "show" else "season_id"
    conn = video_db._get_connection()
    try:
        eps = [str(r[0]) for r in conn.execute(f"SELECT id FROM episodes WHERE {col} = ?", (sid,))]  # noqa: S608
    finally:
        conn.close()
    if not eps:
        return 0
    return progress.mark_many(player_db, int(profile_id), "episode", eps, bool(watched))


def sync_progress(
    item_type: str,
    item_id,
    position_seconds: float,
    duration_seconds: Optional[float] = None,
    *,
    spawn: Optional[Callable] = None,
) -> bool:
    """Push a SoulSync Player resume position back to local video_library.db and
    Plex/Jellyfin (throttled to once every 30s per item so playback never spams)."""
    kind = KINDS.get(str(item_type or ""))
    if not kind:
        return False
    try:
        vid = int(item_id)
        pos_ms = max(0, int(float(position_seconds or 0) * 1000))
        dur_ms = int(float(duration_seconds) * 1000) if duration_seconds else None
    except (TypeError, ValueError):
        return False
    if pos_ms < 5000:
        return False
    from core.video.watch_scope import current_watcher
    watcher = current_watcher()
    if not watcher.can_mark:
        return False

    key = (watcher.rows, kind, vid)
    now = time.monotonic()
    with _progress_push_lock:
        last = _progress_push_last.get(key, 0.0)
        if now - last < PROGRESS_PUSH_INTERVAL_S:
            return False
        _progress_push_last[key] = now

    from api.video import get_video_db
    db = get_video_db()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def run():
        try:
            tbl = "movies" if kind == "movie" else "episodes"
            server_source = None
            server_id = None
            with db._get_connection() as conn:
                r = conn.execute(
                    f"SELECT server_source, server_id FROM {tbl} WHERE id = ?",
                    (vid,),
                ).fetchone()
                if r:
                    server_source, server_id = r[0], r[1]
                if watcher.rows is not None:
                    conn.execute(
                        """INSERT INTO video_watch_state (profile_id, kind, item_id, play_count, last_viewed_at, view_offset_ms)
                           VALUES (?, ?, ?, 0, ?, ?)
                           ON CONFLICT(profile_id, kind, item_id) DO UPDATE SET
                               last_viewed_at = excluded.last_viewed_at,
                               view_offset_ms = excluded.view_offset_ms""",
                        (int(watcher.rows), kind, vid, now_iso, pos_ms),
                    )
                else:
                    conn.execute(
                        f"UPDATE {tbl} SET view_offset_ms = ?, last_viewed_at = ? WHERE id = ?",
                        (pos_ms, now_iso, vid),
                    )
                conn.commit()
            if watcher.push and server_id and server_source in ("plex", "jellyfin"):
                from core.video.sources import get_video_source
                src = get_video_source(server_source, member_token=watcher.token) if server_source == "plex" else get_video_source(server_source)
                if src and hasattr(src, "set_progress"):
                    src.set_progress(server_id, pos_ms, duration_ms=dur_ms, kind=kind)
        except Exception:  # noqa: BLE001 - never break playback on a background progress sync
            logger.debug("player: syncing progress for %s %s failed", kind, vid, exc_info=True)

    (spawn or _spawn)(run)
    return True
