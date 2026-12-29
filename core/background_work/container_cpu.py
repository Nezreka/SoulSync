"""how busy the cpu this container may use is (#3140).

the machine's cpu says nothing in a container that got 2 of 16 cores: with
both of them full it reads 12%, and heavy work never stepped aside for a
stream. measured here: what the container used, against what it's allowed.

not the kernel's cpu pressure (cpu.pressure): that counts our own low priority
work waiting for itself, so three analysis threads on two cores read as "busy"
and would pause themselves for good.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Optional, Tuple

# cgroup v2, then v1. module level so a test can point them elsewhere
QUOTA_V2 = "/sys/fs/cgroup/cpu.max"
USAGE_V2 = "/sys/fs/cgroup/cpu.stat"
QUOTA_V1 = "/sys/fs/cgroup/cpu/cpu.cfs_quota_us"
PERIOD_V1 = "/sys/fs/cgroup/cpu/cpu.cfs_period_us"
USAGE_V1 = "/sys/fs/cgroup/cpuacct/cpuacct.usage"


def _read(path: str) -> str:
    try:
        with open(path, encoding="ascii") as handle:
            return handle.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def _quota() -> Optional[float]:
    """the cores the container was given a share of, None without a limit"""
    try:
        words = _read(QUOTA_V2).split()
        if len(words) == 2:
            return None if words[0] == "max" else int(words[0]) / int(words[1])
        quota, period = int(_read(QUOTA_V1) or -1), int(_read(PERIOD_V1) or 0)
        return quota / period if quota > 0 and period > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def _used_seconds() -> Optional[float]:
    for line in _read(USAGE_V2).splitlines():
        if line.startswith("usage_usec "):
            return int(line.split()[1]) / 1e6
    old = _read(USAGE_V1)
    return int(old) / 1e9 if old.isdigit() else None


def _pinned() -> int:
    """the cores this process may run on (--cpuset-cpus)"""
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


class ContainerCpu:
    """asked every couple of seconds; the share is what was used since the last time"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._last: Optional[Tuple[float, float]] = None

    def look(self) -> Optional[Tuple[float, float]]:
        """(cores it may use, % of them in use), None when it may use the whole
        machine, or can't be known"""
        cores = min(_quota() or float("inf"), _pinned())
        used = _used_seconds()
        if used is None or cores >= (os.cpu_count() or 1):
            self._last = None
            return None
        now, last = self._clock(), self._last
        self._last = (now, used)
        if last is None or now - last[0] < 0.2 or used < last[1]:
            return None
        return cores, min(100.0, 100.0 * (used - last[1]) / ((now - last[0]) * cores))
