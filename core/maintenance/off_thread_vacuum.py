"""Off-thread / out-of-process SQLite VACUUM & WAL truncation helper (Phase 6.2).

Runs ``PRAGMA temp_store = FILE``, ``PRAGMA wal_checkpoint(TRUNCATE)``, and
``VACUUM`` inside a dedicated short-lived child Python process so multi-GB
compactions never bloat SoulSync's main server RSS or hold a main-process
connection pool slot.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_VACUUM_TIMEOUT_SECONDS = 600.0


def _file_size(path: Path) -> int:
    try:
        return path.stat().st_size if path.exists() else 0
    except OSError:
        return 0


def run_vacuum_direct(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = 30_000,
    run_vacuum: bool = True,
) -> Dict[str, Any]:
    """Execute ``PRAGMA temp_store = FILE`` + ``wal_checkpoint(TRUNCATE)`` + ``VACUUM``."""
    target = Path(db_path).resolve()
    if not target.is_file():
        raise FileNotFoundError(f"SQLite database not found: {target}")
    wal_path = Path(f"{target}-wal")

    size_before = _file_size(target)
    wal_before = _file_size(wal_path)
    t0 = time.monotonic()

    conn = sqlite3.connect(str(target), timeout=max(1.0, busy_timeout_ms / 1000.0), isolation_level=None)
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        conn.execute("PRAGMA temp_store = FILE")
        temp_store = conn.execute("PRAGMA temp_store").fetchone()[0]
        ckpt = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if run_vacuum:
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

    elapsed = round(time.monotonic() - t0, 4)
    size_after = _file_size(target)
    wal_after = _file_size(wal_path)
    return {
        "ok": True,
        "db_path": str(target),
        "temp_store": int(temp_store),
        "checkpoint": list(ckpt) if ckpt else [],
        "vacuumed": bool(run_vacuum),
        "size_before_bytes": size_before,
        "size_after_bytes": size_after,
        "reclaimed_bytes": max(0, size_before - size_after),
        "wal_before_bytes": wal_before,
        "wal_after_bytes": wal_after,
        "elapsed_seconds": elapsed,
    }


def run_vacuum_isolated(
    db_path: Path | str,
    *,
    busy_timeout_ms: int = 30_000,
    timeout_seconds: float = DEFAULT_VACUUM_TIMEOUT_SECONDS,
    run_vacuum: bool = True,
) -> Dict[str, Any]:
    """Spawn a dedicated short-lived Python subprocess to run ``run_vacuum_direct``."""
    target = Path(db_path).resolve()
    script_path = Path(__file__).resolve()
    cmd = [
        sys.executable,
        str(script_path),
        str(target),
        str(int(busy_timeout_ms)),
        "1" if run_vacuum else "0",
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=float(timeout_seconds),
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Off-thread vacuum subprocess failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return json.loads(proc.stdout.strip())


def main(argv: Optional[list[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        sys.stderr.write("Usage: off_thread_vacuum.py <db_path> [busy_timeout_ms] [run_vacuum:0|1]\n")
        return 2
    db_path = args[0]
    busy_ms = int(args[1]) if len(args) > 1 else 30_000
    do_vac = (args[2] != "0") if len(args) > 2 else True
    result = run_vacuum_direct(db_path, busy_timeout_ms=busy_ms, run_vacuum=do_vac)
    sys.stdout.write(json.dumps(result) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
