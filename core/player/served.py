"""what the server last sent a profile for one item: the file as it is, or
converted (and how). Server Activity reads it for a screen that doesn't say
how it plays (the TV and phone apps), so every SoulSync stream gets its
Direct Play / Direct Stream / Transcode badge from what really went out."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional, Tuple

KEEP_SECONDS = 900.0
_lock = threading.Lock()
_seen: Dict[Tuple[int, str, str], Dict[str, Any]] = {}


def note(profile_id: Any, item_type: str, item_id: Any, *, plan: Any = None,
         quality: str = "original", now: Optional[float] = None) -> None:
    """the server just sent this: ``plan`` None is the file as it is"""
    try:
        pid = int(profile_id)
    except (TypeError, ValueError):
        return
    at = time.time() if now is None else now
    if plan is None:
        how: Dict[str, Any] = {"transcode": None}
    else:
        how = {"transcode": {
            "video": "copy" if getattr(plan, "copy_video", False) else getattr(plan, "out_codec", "h264"),
            "audio": "copy" if getattr(plan, "copy_audio", False) else "aac",
            "quality": quality or "original",
            "reasons": list(getattr(plan, "reasons", None) or [])[:6],
            "encoder": None,
        }}
    with _lock:
        _seen[(pid, str(item_type), str(item_id))] = {"at": at, **how}
        if len(_seen) > 500:
            for key in [k for k, v in _seen.items() if at - v["at"] > KEEP_SECONDS]:
                _seen.pop(key, None)


def recent(profile_id: Any, item_type: str, item_id: Any, *, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """{"transcode": None | {...}} for what went out in the last 15 minutes"""
    try:
        key = (int(profile_id), str(item_type), str(item_id))
    except (TypeError, ValueError):
        return None
    at = time.time() if now is None else now
    with _lock:
        hit = _seen.get(key)
    if not hit or at - hit["at"] > KEEP_SECONDS:
        return None
    return {"transcode": hit["transcode"]}


def reset() -> None:
    with _lock:
        _seen.clear()
