"""Is ffmpeg actually there and does it run? Asked once, remembered.

The YouTube failure messages used to blame "a missing or broken ffmpeg" for
every failed merge. On Boulder's server ffmpeg was fine: the merges failed
because two downloads of the same video were writing the same file. The
message is only allowed to blame ffmpeg when this probe says ffmpeg is
missing or won't run.

yt-dlp finds ffmpeg on PATH (SoulSync never sets ``ffmpeg_location``), so
this looks in the same place. A working answer is kept for a while; a missing
one is looked for again sooner, so installing ffmpeg clears it without a
restart.
"""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from typing import Optional

_OK_TTL_S = 30 * 60
_BAD_TTL_S = 60

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "ok": None}


def _probe() -> bool:
    exe = shutil.which("ffmpeg")
    if not exe:
        return False
    try:
        r = subprocess.run([exe, "-hide_banner", "-version"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def ffmpeg_works(*, now=time.monotonic) -> Optional[bool]:
    """True = ffmpeg on PATH runs, False = missing or broken, None = the probe
    itself blew up (say nothing either way)."""
    with _lock:
        at, ok = _cache["at"], _cache["ok"]
        if ok is not None and now() - at < (_OK_TTL_S if ok else _BAD_TTL_S):
            return ok
    try:
        ok = _probe()
    except Exception:   # noqa: BLE001 - a probe must never break a message
        return None
    with _lock:
        _cache["at"], _cache["ok"] = now(), ok
    return ok


def _reset_for_tests() -> None:
    with _lock:
        _cache["at"], _cache["ok"] = 0.0, None


__all__ = ["ffmpeg_works"]
