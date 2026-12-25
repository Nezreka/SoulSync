"""How close this container is to its memory limit (#2891).

The kernel kills the whole worker when the cgroup runs out, so a job that
grows memory takes the app down with it, and the next run starts over. This
reads what the kernel goes by (the cgroup's anonymous memory against its
limit) so a long job can stop cleanly at its last checkpoint first. Outside a
container, or on a host that doesn't say, there's no limit and nothing trips.
"""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Tuple

# cgroup v2, then v1. module level so a test can point them elsewhere
LIMIT_FILES = ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")
STAT_FILES = ("/sys/fs/cgroup/memory.stat", "/sys/fs/cgroup/memory/memory.stat")
# v1 says "no limit" with a number near 2**63
_NO_LIMIT = 1 << 60


def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="ascii") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def limit_bytes() -> Optional[int]:
    """the container's memory limit, or None when there isn't one"""
    for path in LIMIT_FILES:
        text = _read(path)
        if text is None:
            continue
        text = text.strip()
        if not text or text == "max":
            return None
        try:
            value = int(text)
        except ValueError:
            return None
        return value if 0 < value < _NO_LIMIT else None
    return None


def anon_bytes() -> Optional[int]:
    """the container's anonymous memory: what can't be dropped like file
    cache, and what the out-of-memory kill counts (anon-rss)"""
    for path in STAT_FILES:
        text = _read(path)
        if text is None:
            continue
        fields: Dict[str, int] = {}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[1].isdigit():
                fields[parts[0]] = int(parts[1])
        for key in ("anon", "total_rss", "rss"):
            if key in fields:
                return fields[key]
    return None


def spaces() -> List[Tuple[int, int]]:
    """(free, all of it) in bytes: the computer's memory, and the container's
    when it has a limit. whichever runs out first ends a program. empty when
    neither says"""
    out = []
    try:
        import psutil
        vm = psutil.virtual_memory()
        out.append((int(vm.available), int(vm.total)))
    except Exception:  # noqa: BLE001, S110 - no psutil, the container may still say
        pass
    limit = limit_bytes()
    used = anon_bytes() if limit else None
    if used is not None:
        out.append((max(0, limit - used), limit))
    return [(free, total) for free, total in out if total > 0]


def free_share() -> float:
    """how much of the memory is free, where it's scarcest; 1.0 when nothing says"""
    return min((free / total for free, total in spaces()), default=1.0)


def short_of(more: int, keep: float = 0.0) -> Optional[Tuple[int, int]]:
    """(needed, free) in bytes when a program that takes ``more`` doesn't fit
    and leave the share ``keep`` free, None when it does"""
    for free, total in spaces():
        needed = int(more + keep * total)
        if free < needed:
            return needed, free
    return None


def rss_bytes() -> Optional[int]:
    """this process's resident memory"""
    try:
        import psutil
        return int(psutil.Process(os.getpid()).memory_info().rss)
    except Exception:  # noqa: BLE001 - no psutil, no number
        return None


def _mb(value: Optional[int]) -> str:
    return "?" if value is None else f"{value / (1024 * 1024):.0f} MB"


def describe() -> str:
    """one line for a log: this process, and the container against its limit"""
    limit = limit_bytes()
    anon = anon_bytes()
    line = f"process {_mb(rss_bytes())}"
    if limit:
        line += f", container {_mb(anon)} of {_mb(limit)}"
    return line


class Guard:
    """trips when the container is near its limit AND this job grew it.

    near the limit alone isn't enough: a container that sits at 90% all day
    would stop every run before it did anything. the job has to have added a
    real share of the limit itself since it started."""

    def __init__(self, near: float = 0.88, grown: float = 0.05):
        self.near = near
        self.grown = grown
        self.limit = limit_bytes()
        self.start = anon_bytes() if self.limit else None

    def tripped(self) -> Optional[str]:
        """a sentence saying why to stop, or None"""
        if not self.limit or self.start is None:
            return None
        now = anon_bytes()
        if now is None:
            return None
        if now >= self.near * self.limit and now - self.start >= self.grown * self.limit:
            return (f"the container is at {_mb(now)} of its {_mb(self.limit)} memory limit "
                    f"({_mb(now - self.start)} more than when this run started)")
        return None
