"""compact a database in a process of its own (#3140).

VACUUM writes the whole database twice before it's done: once as a temp file
and once through the wal. the temp file goes wherever the system keeps its
temp files, so a 12 gb library on E: filled up C:, and in docker the
container's own small disk. where that is can only be set for a whole process,
which is why this is one. its memory goes with it when it ends, too.

run as a script it's the child: ``python compact.py <db> <incremental 0|1>``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from typing import Any, Dict, Optional

# somebody else is writing: how long to wait for our turn
BUSY_S = 60


def room_needed(conn) -> int:
    """bytes a compact writes next to the database before the old one goes:
    the temp copy and the wal, each as big as what's really in it"""
    pages, free, size = (conn.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "freelist_count", "page_size"))
    return 2 * max(0, pages - free) * size


def _files(db_path: str) -> int:
    total = 0
    for name in (db_path, db_path + "-wal"):
        try:
            total += os.path.getsize(name)
        except OSError:
            pass
    return total


def compact_here(db_path: str, *, incremental: bool = False) -> Dict[str, Any]:
    before = _files(db_path)
    conn = sqlite3.connect(db_path, timeout=BUSY_S, isolation_level=None)
    try:
        conn.execute("PRAGMA temp_store = FILE")
        if incremental:
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
        conn.execute("VACUUM")
        # the copy is in the wal until somebody moves it over
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return {"size_before": before, "size_after": _files(db_path)}


def compact(db_path: str, *, incremental: bool = False, python: Optional[str] = None) -> Dict[str, Any]:
    """``compact_here`` in a child, with its temp files next to the database.
    no time limit: a big library on a slow disk takes as long as it takes."""
    db_path = os.path.abspath(db_path)
    folder = os.path.dirname(db_path)
    env = {**os.environ, **dict.fromkeys(("SQLITE_TMPDIR", "TMPDIR", "TMP", "TEMP"), folder)}
    flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    done = subprocess.run([python or sys.executable, "-I", os.path.abspath(__file__), db_path, "1" if incremental else "0"],
                          env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", check=False, **flags)
    if done.returncode != 0:
        said = (done.stderr or "").strip().splitlines()
        raise RuntimeError(said[-1] if said else f"compacting ended with {done.returncode}")
    return json.loads(done.stdout)


if __name__ == "__main__":
    print(json.dumps(compact_here(sys.argv[1], incremental=sys.argv[2] == "1")))
