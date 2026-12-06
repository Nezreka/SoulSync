"""files the import pipeline is working on right now.

a download is copied into the transfer folder, checked, tagged and then
moved to its album folder. when the transfer folder is the library itself
(soulseek.transfer_path = the music folder, a common setup), the folder
watcher saw the file in those few seconds, adopted it as a loose song with
no album folder (a "Various Artists" album of one), and the move then left
that row pointing at nothing: an album in New Music whose songs said
"That track isn't in your library" (Dec 5, GTA VI: The Album).

the pipeline holds a file here while it owns it; the folder watcher leaves
a held file alone, and the pipeline links the file where it lands. a hold
that is never let go (a crash mid import) runs out after an hour, so a
file can't be hidden from the watcher for good.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Dict, Optional

HOLD_SECONDS = 3600.0

_lock = threading.Lock()
_held: Dict[str, float] = {}


def _key(path: Optional[str]) -> str:
    if not path:
        return ""
    p = os.path.normpath(str(path)).replace("\\", "/")
    return os.path.normcase(p) if os.name == "nt" else p


def hold(path: Optional[str]) -> None:
    """the pipeline owns ``path`` until [release]"""
    k = _key(path)
    if k:
        with _lock:
            _held[k] = time.monotonic()


def release(path: Optional[str]) -> None:
    k = _key(path)
    if k:
        with _lock:
            _held.pop(k, None)


def is_held(path: Optional[str], *, now: Optional[float] = None) -> bool:
    """is the pipeline working on ``path`` (a backslash or a slash, the same file)"""
    k = _key(path)
    if not k:
        return False
    t = time.monotonic() if now is None else now
    with _lock:
        at = _held.get(k)
        if at is None:
            return False
        if t - at > HOLD_SECONDS:
            _held.pop(k, None)
            return False
        return True


def _forget() -> None:
    with _lock:
        _held.clear()


__all__ = ["hold", "release", "is_held", "HOLD_SECONDS"]
