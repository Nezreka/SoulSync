"""a song in a queue that isn't in the library, played anyway.

from the server's own login at a music service, when it has one this listener
may use and it's free (core/player/own_login). then youtube, in full: the same
checked search music apps get their on-the-fly songs from
(core/subsonic/on_the_fly: title, artist and length have to fit). nothing close
enough, or no answer in time: deezer's 30 second clip. nothing is downloaded.
asking twice is cheap (the answer is kept for 20 minutes), which is how the
player gets the next song ready early.

a clean (kids) profile only ever hears a clip deezer doesn't mark explicit:
nobody can vouch for a whole song from youtube (#2752).
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any, Callable, Dict, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.missing_songs")

# how long a look for the whole song may take before the clip stands in. the
# look goes on by itself, so asking again finds it
FULL_WAIT_S = 18.0
# a login gets this much of it, youtube the rest
OWN_WAIT_S = 10.0
_CLIP_URL_TTL_S = 5 * 60.0      # deezer signs its addresses, they don't live long
_CLIP_URLS_MAX = 200

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="missing-song")
_clip_urls: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_clip_lock = threading.Lock()


def _full(db: Any, song: Dict[str, Any], wait_s: float) -> Optional[Dict[str, Any]]:
    from core.subsonic import on_the_fly as OTF
    row = OTF.register_track(db, title=song["title"], artist=song["artist"], album=song["album"],
                             duration_ms=song["duration_ms"])
    try:
        found = _pool.submit(OTF.resolve_stream, db, row).result(timeout=wait_s)
    except FuturesTimeout:
        logger.info("still looking for %s - %s after %ss", song["artist"], song["title"], int(wait_s))
        return None
    if found is None:
        return None
    return {"key": f"s{row['id']}", "clip": False, "seconds": round(song["duration_ms"] / 1000) or None,
            "image_url": None, "mime": found.content_type}


def _clip(client: Any, song: Dict[str, Any], *, clean: bool) -> Optional[Dict[str, Any]]:
    from core.streaming.deezer_preview import PREVIEW_SECONDS, find_preview
    hit = find_preview(client, song["artist"], song["title"], duration_ms=song["duration_ms"])
    if not hit or (clean and hit.get("explicit")):
        return None
    return {"key": f"c{hit['deezer_id']}", "clip": True, "seconds": PREVIEW_SECONDS,
            "image_url": hit.get("image_url"), "mime": "audio/mpeg"}


def _own(look: Callable[[Dict[str, Any]], Any], song: Dict[str, Any], wait_s: float) -> Optional[Dict[str, Any]]:
    try:
        return _pool.submit(look, song).result(timeout=wait_s)
    except FuturesTimeout:
        logger.info("no login had %s - %s after %ss", song["artist"], song["title"], int(wait_s))
        return None


def find(db: Any, song: Dict[str, Any], *, deezer: Callable[[], Any], clean: bool = False,
         clips_first: bool = False, clips_only: bool = False,
         own: Optional[Callable[[Dict[str, Any]], Any]] = None,
         wait_s: float = FULL_WAIT_S) -> Optional[Dict[str, Any]]:
    """how this song can be heard, or None. ``clips_first``: the server's
    stream source is deezer clips. ``deezer`` gives the client when it's needed.
    ``own`` looks in the server's own logins, for a listener who may use them"""
    began = time.monotonic()

    def clip():
        return _clip(deezer(), song, clean=clean)

    if clean or clips_only:
        return clip()

    def full():
        got = _own(own, song, min(OWN_WAIT_S, wait_s)) if own else None
        return got or _full(db, song, max(0.0, wait_s - (time.monotonic() - began)))

    for way in (clip, full) if clips_first else (full, clip):
        got = way()
        if got:
            return got
    return None


def _clip_url(client: Any, deezer_id: str) -> Optional[Dict[str, Any]]:
    now = time.monotonic()
    with _clip_lock:
        hit = _clip_urls.get(deezer_id)
    if hit and now - hit[0] < _CLIP_URL_TTL_S:
        return hit[1]
    info = client.get_track_preview(deezer_id) if client else None
    if info:
        with _clip_lock:
            if len(_clip_urls) >= _CLIP_URLS_MAX:
                _clip_urls.pop(next(iter(_clip_urls)))
            _clip_urls[deezer_id] = (now, info)
    return info


def audio(db: Any, key: str, *, deezer: Callable[[], Any], proxy: Callable[..., Any],
          serve_file: Callable[[str], Any], clean: bool = False, clips_only: bool = False,
          own: Optional[Callable[[str], Any]] = None) -> Any:
    """the song's sound as a response, or None when there is none (any more).
    ``own`` plays a song of a login, for a listener who may use it"""
    import os

    kind, number = key[:1], key[1:]
    if not number.isdigit():
        return None
    if kind == "c":
        info = _clip_url(deezer(), number)
        # checked again here: the key comes from the browser
        if not info or (clean and info.get("explicit")):
            return None
        return proxy(info["url"])
    if clean or clips_only:
        return None
    if kind != "s":
        return own(key) if own else None
    from core.subsonic import on_the_fly as OTF
    row = OTF.get_track(db, int(number))
    if not row:
        return None
    # a music app played it before: its copy is on disk
    if row.get("file_path") and os.path.isfile(str(row["file_path"])):
        return serve_file(str(row["file_path"]))
    answer = None
    for _try in range(2):       # an address that stopped working is looked up once more
        found = OTF.resolve_stream(db, row)
        if found is None:
            return None
        answer = proxy(found.url, extra_headers=found.headers,
                       on_error=lambda: OTF.clear_stream_cache(row["id"]))
        if getattr(answer, "status_code", 500) < 400:
            return answer
        OTF.clear_stream_cache(row["id"])
    return answer
