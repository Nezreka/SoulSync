"""Download queue rules for video grabs (#2502, Cleanuparr parity).

Two rules a torrent / usenet queue needs that the stall clock doesn't cover:

**Unsafe files.** A release whose .torrent holds a program or a shortcut
(``Movie.2024.1080p.mkv.exe``, ``watch.lnk``, a ``.zipx``) is malware dressed
as a film, the thing Cleanuparr was written for. Only video files are ever
imported here, so it never reached the library, but it was downloaded whole
before the importer refused it. The .torrent is already fetched server-side
before it goes to the client, so its file list is read there and the release
is refused before a byte is downloaded (blocklisted, next release). On by
default: it only ever refuses a download, never touches a file you have.

**Slow downloads.** A torrent that keeps crawling (moving, so the stall clock
never fires) or whose finish keeps slipping days out holds the item hostage.
With a floor or an ETA limit set, a download that stays under the floor, or
past the limit, for ``SLOW_WINDOW_SECONDS`` straight goes to the next
release. Off by default (both 0).

Pure: no I/O, no clock of its own.
"""

from __future__ import annotations

import os
from typing import Any, Iterable, Optional, Tuple

# programs, scripts and shortcuts: never part of a film or an episode
# (not .url, the "visit our site" link many honest releases carry, or .com,
# which a file named after a website ends in)
UNSAFE_EXTS = frozenset({
    ".exe", ".scr", ".pif", ".bat", ".cmd", ".msi", ".msp", ".lnk",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".ps1", ".psm1", ".hta", ".cpl",
    ".jar", ".apk", ".dll", ".reg", ".scf", ".gadget", ".application", ".zipx",
})

# how long a download must stay slow before it is given up on
SLOW_WINDOW_SECONDS = 1800


def unsafe_name(names: Iterable[Any]) -> Optional[str]:
    """the first file in a release that is a program or a shortcut, else None.
    accepts names or (name, size) pairs"""
    for item in names or ():
        name = item[0] if isinstance(item, (tuple, list)) else item
        base = os.path.basename(str(name or "").replace("\\", "/"))
        ext = os.path.splitext(base)[1].lower()
        if ext in UNSAFE_EXTS:
            return base
    return None


def refusal(name: str) -> str:
    """what the download and the blocklist say about a refused release"""
    return ("Refused: the release holds %s, a program or shortcut, not a video "
            "(malware dressed as a release)" % name)


def _ts(value: Any) -> Optional[float]:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def slow_verdict(speed_bps: Any, eta_seconds: Any, slow_since: Any, now: float, *,
                 min_kbps: float = 0, max_eta_hours: float = 0,
                 window: float = SLOW_WINDOW_SECONDS) -> Tuple[Optional[float], Optional[str]]:
    """(the slow clock to store, the reason to give up or None).

    slow means under ``min_kbps`` (0 = no floor) or an ETA past
    ``max_eta_hours`` (0 = no limit). The clock starts the first time it's
    slow and is cleared the moment it isn't, so a dip never adds up. An
    unknown ETA doesn't count as long."""
    try:
        floor = float(min_kbps or 0)
        limit = float(max_eta_hours or 0)
    except (TypeError, ValueError):
        floor = limit = 0.0
    if floor <= 0 and limit <= 0:
        return None, None
    try:
        speed = float(speed_bps or 0)
    except (TypeError, ValueError):
        speed = 0.0
    eta = _ts(eta_seconds)
    too_slow = floor > 0 and speed < floor * 1024
    too_long = limit > 0 and eta is not None and eta > limit * 3600
    if not (too_slow or too_long):
        return None, None
    since = _ts(slow_since)
    if since is None:
        since = now
    if now - since < window:
        return since, None
    minutes = int(window // 60)
    if too_slow:
        why = "Too slow: under %s KB/s for %d minutes" % (_num(floor), minutes)
    else:
        why = "Too slow: would take over %s hours, for %d minutes" % (_num(limit), minutes)
    return since, why


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else "%.1f" % v


__all__ = ["UNSAFE_EXTS", "SLOW_WINDOW_SECONDS", "unsafe_name", "refusal", "slow_verdict"]
