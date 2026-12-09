"""is the video side's background work switched off? (#2523)

a music-only install still ran video work: the video side inherits the
music server's Plex/Jellyfin address, so a Jellyfin connected for music made
the whole video side "configured" and scanned the Jellyfin video libraries,
made preview thumbnails and hunted skip markers, though setup was told music
only and every video page was hidden.

the switch is the one #1909 already has for podcasts and audiobooks: an admin
pauses a part's background jobs once every profile has it hidden
(core.ui_features.background_paused). core/video can't read the music
database (profiles live there), so web_server hands the check in at boot with
``set_check``; with none set nothing is paused, which keeps tests and tools
that import core/video on their own as they were.

every video background job asks ``paused()`` before it does any work: the
library scans and anything else that finds the video server
(core.video.sources.resolve_video_server), skip markers, preview thumbnails,
video enrichment and backfill, ai subtitles, and the video automations
(core.ui_features.feature_for_automation)."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# a live read every time would ask the profiles table from every job's every
# loop; a profile switching video back on is seen within this many seconds
CACHE_S = 15.0

_check: Optional[Callable[[], bool]] = None
_lock = threading.Lock()
_cached: Optional[bool] = None
_cached_at = 0.0


def set_check(fn: Optional[Callable[[], bool]]) -> None:
    """the predicate that answers "video background work is paused" (web_server
    wires ui_features.background_paused(db, 'video'))."""
    global _check, _cached
    with _lock:
        _check = fn
        _cached = None


def forget() -> None:
    """drop the cached answer (a pause switch was just flipped)."""
    global _cached
    with _lock:
        _cached = None


def paused(clock: Callable[[], float] = time.monotonic) -> bool:
    """True when the video side's background work must not run. a failing
    check never stops anything: unknown means someone might use video."""
    global _cached, _cached_at
    with _lock:
        fn = _check
        if fn is None:
            return False
        now = clock()
        if _cached is not None and now - _cached_at < CACHE_S:
            return _cached
    try:
        value = bool(fn())
    except Exception:  # noqa: BLE001 - a failed check never pauses video
        logger.debug("video background pause check failed", exc_info=True)
        value = False
    with _lock:
        _cached, _cached_at = value, now
    return value


_SETTINGS_IN_USE = ("video_server", "video_plex_url", "video_jellyfin_url",
                    "movies_path", "tv_path", "youtube_path")
# table -> the rows that show video is in use. the built-in Movies/TV library
# rows exist on every install, so only a custom library with a folder counts
_TABLES_IN_USE = {
    "video_wishlist": "",
    "video_watchlist": "",
    "video_requests": "",
    "video_downloads": "",
    "video_download_history": "",
    "video_libraries": " WHERE builtin IS NULL AND path <> ''",
}


def video_in_use(vdb) -> bool:
    """somebody set the video side up or used it on purpose: a video server or
    its own address picked, a video folder set, a custom video library with a
    folder, or anything on the video wishlist, watchlist, requests or downloads. watch state doesn't count: it is copied in
    from the server account. unknown reads as in use (never pause on a guess)."""
    if vdb is None:
        return True
    try:
        for key in _SETTINGS_IN_USE:
            if str(vdb.get_setting(key) or "").strip():
                return True
        conn = vdb._get_connection()
        try:
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, where in _TABLES_IN_USE.items():
                if table in names and conn.execute(f"SELECT 1 FROM {table}{where} LIMIT 1").fetchone():
                    return True
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        logger.debug("video in-use check failed", exc_info=True)
        return True
    return False


__all__ = ["CACHE_S", "set_check", "forget", "paused", "video_in_use"]
