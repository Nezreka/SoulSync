"""A file name of its own for every streaming download.

The streaming clients name a download after the track ("Artist - Title.mp3").
One song wanted for several albums is several downloads of that name: the
second wrote over the first while it waited for its import, the first import
moved whichever version was there, and the others failed with "Source file
vanished before move".
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Dict, Tuple

#: a name stays taken this long, the file there or not yet (or already moved)
_HELD_SECONDS = 3600.0

_lock = threading.Lock()
_held: Dict[str, Tuple[str, float]] = {}


def own_download_path(path, download_id) -> Path:
    """``path``, or ``path`` with " (1)", " (2)"... when another download has
    that name or a file is there. Asked again for the same download and name
    (the next quality tier), the answer is the same.

    The extension does not tell two names apart: a FLAC is first written as
    an .m4a next to it."""
    path, owner, now = Path(path), str(download_id), time.monotonic()
    with _lock:
        for key in [k for k, (_owner, at) in _held.items() if now - at > _HELD_SECONDS]:
            del _held[key]
        number = 0
        while True:
            stem = path.stem if not number else f"{path.stem} ({number})"
            candidate = path.with_name(stem + path.suffix)
            key = str(path.with_name(stem))
            holder = _held.get(key)
            if holder is not None:
                free = holder[0] == owner
            else:
                free = not (candidate.exists() or path.with_name(stem + ".m4a").exists())
            if free:
                _held[key] = (owner, now)
                return candidate
            number += 1
