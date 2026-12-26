"""give freed memory back to the system (#2936).

glibc gives busy threads a heap of their own, up to 8 per core, and what a
thread frees mostly stays in its heap. SoulSync answers from 32 request
threads next to dozens of workers, so each page that read a big part of the
library left its peak behind in another heap and the container only grew.
two things together keep it down, measured on 32 threads doing what our pages
do beside a cache (22 MB really in use at the end):

  glibc's defaults            575 MB kept, 808 at its peak
  two heaps                   187 MB, 285
  two heaps, and asked back    51 MB, 284

python code takes turns anyway, so the extra heaps bought no speed. asking
(malloc_trim) can hold the heaps for a fifth of a second under full load, so
it's only done after real growth, and not more than every two minutes.

set in the process rather than as MALLOC_ARENA_MAX in the image: it reaches an
install without docker too, and ffmpeg and the other tools SoulSync starts
keep their own. MALLOC_ARENA_MAX still wins when it's set, and
SOULSYNC_MALLOC_ARENAS changes the number (0 leaves glibc alone entirely).
anything but glibc (musl, macOS, Windows) has nothing to set.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from typing import Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("memory_return")

_M_ARENA_MAX = -8   # malloc.h
HEAPS = 2
EVERY_SECONDS = 120.0
GROWN_BYTES = 64 * 1024 * 1024


def _glibc() -> Optional[object]:
    if not sys.platform.startswith("linux"):
        return None
    try:
        lib = ctypes.CDLL(None)
        lib.gnu_get_libc_version        # noqa: B018 - only glibc has it
        return lib
    except (AttributeError, OSError):
        return None


def give_back() -> bool:
    """what's free goes back to the system now. for a process that does one
    thing at a time; the server's own turn comes with ``start``"""
    lib = _glibc()
    return bool(lib is not None and lib.malloc_trim(0))


def heaps(env=os.environ) -> Optional[int]:
    """how many heaps to keep to. 0: somebody chose already. None: off"""
    try:
        asked = int((env.get("SOULSYNC_MALLOC_ARENAS") or "").strip() or HEAPS)
    except ValueError:
        asked = HEAPS
    if asked <= 0:
        return None
    return 0 if (env.get("MALLOC_ARENA_MAX") or "").strip() else asked


def resident_bytes() -> int:
    """what the process holds right now, 0 when the system doesn't say"""
    try:
        with open("/proc/self/statm", encoding="ascii") as fh:
            return int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


class Returner:
    """asks for the memory back once enough has piled up since the last time"""

    def __init__(self, trim: Callable[[int], object], resident: Callable[[], int] = resident_bytes):
        self._trim, self._resident = trim, resident
        self._floor: Optional[int] = None

    def tick(self) -> bool:
        now = self._resident()
        if self._floor is None or now < self._floor:
            self._floor = now       # the first look, or it went down by itself
        if now - self._floor < GROWN_BYTES:
            return False
        self._trim(0)
        self._floor = after = self._resident()
        logger.debug("memory: %d MB, %d MB after giving some back", now >> 20, after >> 20)
        return True


def start(env=os.environ, lib: Optional[object] = None) -> bool:
    """call before the threads start: a heap that exists stays. True when
    it's on."""
    count = heaps(env)
    lib = lib if lib is not None else _glibc()
    if count is None or lib is None:
        return False
    if count:
        lib.mallopt(_M_ARENA_MAX, count)
    returner = Returner(lib.malloc_trim)

    def _loop():
        pause = threading.Event()
        while not pause.wait(EVERY_SECONDS):
            try:
                returner.tick()
            except Exception:  # noqa: BLE001 - never worth more than a line
                logger.debug("memory: could not give any back", exc_info=True)

    threading.Thread(target=_loop, daemon=True, name="memory-return").start()
    return True
