"""the last good video catalog kept on disk, so a restart doesn't start cold
(#2816: player setup took 16-19 s after one, every view read from scratch).

one file a view (which kinds it holds: movies, shows, youtube) under
<data folder>/player-cache/catalog. a copy is the shared, unfiltered read:
each request still drops what its profile can't see (kids caps, hidden
libraries), the same as a copy built a second ago.

a copy is served only while its fingerprint still matches: this format, the
row fields, the video db and its schema, how many files it holds and the
newest one, the title-name setting and the player's libraries (a library
moved or hidden must never show from an old copy). and only for
MAX_AGE_SECONDS. a served copy always has a fresh build running behind it.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.catalog_disk")

# 2: an episode in a show's sample says whether it has a still (#2819)
VERSION = 2
MAX_AGE_SECONDS = 6 * 3600
MAX_BYTES = 64 * 1024 * 1024
# a build runs every 30 s on a busy server; the copy only needs to be recent
WRITE_EVERY_SECONDS = 600

_lock = threading.Lock()
_written: Dict[Tuple, Tuple[float, str]] = {}   # view -> (when, fingerprint)


def folder() -> Path:
    from core.data_dir import data_path
    return Path(data_path("player-cache", "catalog"))


def _file(view) -> Path:
    return folder() / ("video_" + "".join("1" if v else "0" for v in view) + ".json")


def fingerprint(conn: Any, video_db_path: Any, player_libraries: Any) -> str:
    """what a copy must match to be served"""
    from core.player import catalog
    from core.video import display_titles
    files = conn.execute("SELECT COUNT(*), MAX(id), MAX(added_at) FROM media_files").fetchone()
    parts = [
        VERSION, list(catalog.MOVIE_FIELDS), list(catalog.SHOW_FIELDS),
        os.path.abspath(str(video_db_path)),
        conn.execute("PRAGMA schema_version").fetchone()[0],
        list(files),
        display_titles.read_mode(conn),
        player_libraries,
    ]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def load(view, fp: str) -> Optional[Dict[str, Any]]:
    """the kept copy of this view, or None (none, too old, or it doesn't
    match the library as it is now)"""
    path = _file(view)
    try:
        if path.stat().st_size > MAX_BYTES:
            return None
        with _lock:
            data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("fingerprint") != fp or data.get("view") != list(view):
        return None
    try:
        if time.time() - float(data.get("saved_at") or 0) > MAX_AGE_SECONDS:
            return None
    except (TypeError, ValueError):
        return None
    raw = data.get("catalog")
    if not isinstance(raw, dict):
        return None
    # json keys are strings: the genre map is keyed by id
    raw["genres"] = {int(k): v for k, v in (raw.get("genres") or {}).items() if str(k).lstrip("-").isdigit()}
    return raw


def save(view, raw: Dict[str, Any], fp: str) -> bool:
    """keep this build (temp file, then replace). skipped when the same
    library was kept lately, or when it is too big to keep"""
    key = tuple(view)
    now = time.time()
    last = _written.get(key)
    if last and last[1] == fp and now - last[0] < WRITE_EVERY_SECONDS:
        return False
    try:
        body = json.dumps({"fingerprint": fp, "view": list(view), "saved_at": now, "catalog": raw},
                          separators=(",", ":"))
        if len(body) > MAX_BYTES:
            logger.debug("video catalog too big to keep (%d bytes)", len(body))
            return False
        path = _file(view)
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, path)
        _written[key] = (now, fp)
        return True
    except (OSError, TypeError, ValueError) as e:
        logger.debug("video catalog not kept on disk: %s", e)
        return False


def forget() -> None:
    """who sees what changed: no kept copy is served again"""
    with _lock:
        _written.clear()
        try:
            for path in folder().glob("video_*.json"):
                path.unlink(missing_ok=True)
        except OSError as e:
            logger.debug("kept video catalogs not removed: %s", e)


__all__ = ["fingerprint", "load", "save", "forget", "folder", "VERSION"]
