"""how long one thread may keep python's lock before another gets it.

one process runs every request and dozens of background threads. a thread that
gives the lock up and wants it back (sqlite3 does for every row, a socket for
every read) waits a whole turn each time while another thread is computing. at
python's 5 ms a turn a 15k-row query that takes 24 ms alone took 39 s next to
two busy threads. measured again for #2816, two busy threads, 300 rows:

* linux: 3.8 s at 5 ms, 0.9 s at 1 ms, 0.3 s at 0.5 ms
* windows: 16 s at 5 ms and still 9 s at 1 ms, its timer rounds a wait up to
  15 ms. with the fine timer 0.6 s at 1 ms. under 1 ms it doesn't wait at all:
  twelve waiting threads burned 18 s of cpu during one 2 s call

the busy threads get as much done either way.
"""

from __future__ import annotations

import contextlib
import os
import sys


def wanted_seconds() -> float:
    """SOULSYNC_GIL_SWITCH_INTERVAL_MS, 0 keeps python's own"""
    windows = os.name == "nt"
    usual = 1.0 if windows else 0.5
    try:
        ms = float(os.environ.get("SOULSYNC_GIL_SWITCH_INTERVAL_MS") or usual)
    except ValueError:
        ms = usual
    if ms <= 0:
        return sys.getswitchinterval()
    return (max(1.0, ms) if windows else ms) / 1000


def take_short_turns() -> None:
    """before the app starts its threads"""
    if os.name == "nt":
        with contextlib.suppress(Exception):  # only slower
            import ctypes
            ctypes.WinDLL("winmm").timeBeginPeriod(1)
    sys.setswitchinterval(wanted_seconds())


__all__ = ["take_short_turns", "wanted_seconds"]
