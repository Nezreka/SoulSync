"""Dedicated child process for isolated library folder watching (Phase 6.2).

Runs in its own OS process so a hung SMB/NFS mount or slow filesystem stat
can never stall SoulSync's main server threads. Emits newline-delimited JSON
events on stdout:
  - ``{"type": "ready", "roots": [...]}``
  - ``{"type": "changed", "root": "...", "path": "...", "event": "added|modified|removed"}``
  - ``{"type": "heartbeat", "ts": ...}``
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple


def _scan_root(root: Path) -> Dict[str, Tuple[int, int]]:
    """Snapshot ``{relative_path: (mtime_ns, size)}`` under ``root``."""
    snap: Dict[str, Tuple[int, int]] = {}
    if not root.exists():
        return snap
    for dirpath, _dirnames, filenames in os.walk(root):
        for fname in filenames:
            full = Path(dirpath) / fname
            try:
                st = full.stat()
            except OSError:
                continue
            rel = str(full.relative_to(root)).replace("\\", "/")
            snap[rel] = (st.st_mtime_ns, st.st_size)
    return snap


def _emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main(argv: List[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        sys.stderr.write("Usage: watch_child.py <config_json>\n")
        return 2
    cfg = json.loads(args[0])
    roots = [Path(r) for r in (cfg.get("roots") or []) if r]
    poll_interval = max(0.05, float(cfg.get("poll_interval", 1.0)))
    heartbeat_interval = max(0.2, float(cfg.get("heartbeat_interval", 5.0)))
    max_cycles = int(cfg.get("max_cycles", 0))

    snapshots: Dict[str, Dict[str, Tuple[int, int]]] = {str(r): _scan_root(r) for r in roots}
    _emit({"type": "ready", "roots": [str(r) for r in roots], "ts": time.time()})

    last_hb = time.monotonic()
    cycles = 0
    while True:
        time.sleep(poll_interval)
        cycles += 1
        for root in roots:
            rkey = str(root)
            prev = snapshots.get(rkey, {})
            curr = _scan_root(root)
            for rel, meta in curr.items():
                if rel not in prev:
                    _emit({"type": "changed", "root": rkey, "path": str(root / rel), "event": "added", "ts": time.time()})
                elif prev[rel] != meta:
                    _emit({"type": "changed", "root": rkey, "path": str(root / rel), "event": "modified", "ts": time.time()})
            for rel in prev:
                if rel not in curr:
                    _emit({"type": "changed", "root": rkey, "path": str(root / rel), "event": "removed", "ts": time.time()})
            snapshots[rkey] = curr

        now_m = time.monotonic()
        if (now_m - last_hb) >= heartbeat_interval:
            last_hb = now_m
            _emit({"type": "heartbeat", "ts": time.time()})
        if max_cycles > 0 and cycles >= max_cycles:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
