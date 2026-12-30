"""columns a later release added to a table that makes itself on first use."""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable, Tuple


def add_columns(db: Any, table: str, columns: Iterable[Tuple[str, str]]) -> None:
    """db: a connection or a cursor. columns: (name, declaration).

    a page's first requests come at the same moment, each on its own
    connection, and two of them can find the same column missing. the second
    ALTER then says "duplicate column", which is the first one's work, not an
    error (/api/player/social answered 500 once on a new server).
    """
    have = {row[1] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, declaration in columns:
        if name in have:
            continue
        try:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e).lower():
                raise


__all__ = ["add_columns"]
