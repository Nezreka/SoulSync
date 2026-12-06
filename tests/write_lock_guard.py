"""Check that a writer keeps sqlite's write lock short.

WAL has one writer. A worker that takes the lock and then does slow work (a
provider call, a file read, a pause, thousands of rows) queues every other
writer in the process behind it. Two ways to prove it doesn't:

- ``writer_locked_out(path)`` asks for the lock from another connection with
  no wait. Call it from the slow step (patch the network call, the file read
  or the pause to call it): it must come back False, the lock must be free
  while the slow step runs.
- ``transactions(statements)`` splits a connection's trace into its write
  transactions, so a test can bound how much one of them does.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable, List

_WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "ANALYZE")


def writer_locked_out(path: str) -> bool:
    """another writer can't get the lock right now"""
    other = sqlite3.connect(path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return False
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc) or "busy" in str(exc):
            return True
        raise
    finally:
        other.close()


class LockProbe:
    """a stand-in for a slow step that records, each time it runs, whether
    the write lock was held then. ``held`` lists those answers."""

    def __init__(self, path: str):
        self.path = path
        self.held: List[bool] = []

    def __call__(self, *_args, **_kwargs):
        self.held.append(writer_locked_out(self.path))


def _is_write(sql: str) -> bool:
    head = sql.lstrip().split(None, 1)
    return bool(head) and head[0].upper() in _WRITES


def transactions(statements: Iterable[str]) -> List[List[str]]:
    """the write statements of each transaction in a trace, in order. python's
    sqlite3 sends its implicit BEGIN and COMMIT through the trace too"""
    out: List[List[str]] = []
    current: List[str] = []
    for sql in statements:
        word = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
        if word in ("COMMIT", "ROLLBACK", "END"):
            if current:
                out.append(current)
            current = []
        elif _is_write(sql):
            current.append(sql)
    if current:
        out.append(current)
    return out
