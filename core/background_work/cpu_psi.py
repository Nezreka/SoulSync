"""Linux cgroup v2 / proc CPU Pressure Stall Information (PSI) reader (Phase 6.2).

Reads ``/sys/fs/cgroup/cpu.pressure`` (with fallback to ``/proc/pressure/cpu``)
so SoulSync's background work Governor can throttle heavy decoding/analysis
when container or host CPU contention spikes — even when coarse CPU% averages
lag behind bursty stalls. Gracefully returns ``None`` on Windows/macOS or
kernels without PSI enabled.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

DEFAULT_CGROUP_CPU_PSI = Path("/sys/fs/cgroup/cpu.pressure")
DEFAULT_PROC_CPU_PSI = Path("/proc/pressure/cpu")

_PSI_LINE_RE = re.compile(
    r"^(some|full)\s+avg10=([0-9.]+)\s+avg60=([0-9.]+)\s+avg300=([0-9.]+)\s+total=(\d+)"
)


@dataclass(frozen=True)
class CpuPsiSample:
    some_avg10: float = 0.0
    some_avg60: float = 0.0
    some_avg300: float = 0.0
    some_total_us: int = 0
    full_avg10: float = 0.0
    full_avg60: float = 0.0
    full_avg300: float = 0.0
    full_total_us: int = 0
    source: str = ""


def parse_cpu_psi(text: str, *, source: str = "") -> Optional[CpuPsiSample]:
    """Parse Linux PSI text (``some avg10=... avg60=... avg300=... total=...``)."""
    some = None
    full = None
    for raw_line in (text or "").splitlines():
        m = _PSI_LINE_RE.match(raw_line.strip())
        if not m:
            continue
        vals = (float(m.group(2)), float(m.group(3)), float(m.group(4)), int(m.group(5)))
        if m.group(1) == "some":
            some = vals
        elif m.group(1) == "full":
            full = vals
    if some is None and full is None:
        return None
    s = some or (0.0, 0.0, 0.0, 0)
    f = full or (0.0, 0.0, 0.0, 0)
    return CpuPsiSample(
        some_avg10=s[0],
        some_avg60=s[1],
        some_avg300=s[2],
        some_total_us=s[3],
        full_avg10=f[0],
        full_avg60=f[1],
        full_avg300=f[2],
        full_total_us=f[3],
        source=source,
    )


def read_cpu_psi(
    cgroup_path: Path | str = DEFAULT_CGROUP_CPU_PSI,
    proc_path: Path | str = DEFAULT_PROC_CPU_PSI,
) -> Optional[CpuPsiSample]:
    """Read CPU PSI from Linux cgroup v2 first, falling back to /proc/pressure/cpu."""
    for candidate in (Path(cgroup_path), Path(proc_path)):
        try:
            if candidate.is_file():
                sample = parse_cpu_psi(candidate.read_text(encoding="utf-8"), source=str(candidate))
                if sample is not None:
                    return sample
        except OSError:
            continue
    return None
