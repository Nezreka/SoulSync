"""a query's rows handed to Python as one JSON row (#2816).

python's sqlite3 module gives the GIL back for every row it steps and has to
win it back for the next one. alone that costs nothing; next to busy threads
(the music side's downloads and metadata work run in the same process) each
win waits for the switch interval, so a 56k-row read that takes 0.2 s alone
took minutes, and every request thread reading one sat there that long. the
same rows as one json_group_array come back in one step.

``packed_rows`` runs any SELECT that way and returns its rows as lists, in
the order the query gives them. a value JSON can't hold (a blob) has them
read one by one, as before.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Dict, List, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("packed_rows")


def packed_rows(conn: Any, sql: str, params: Sequence[Any] = ()) -> List[list]:
    """``conn.execute(sql, params).fetchall()`` as lists, read in one step"""
    return _packed(conn, sql, tuple(params))[1]


def packed_dicts(conn: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """the same rows as dicts by column name (the query's names must differ)"""
    names, rows = _packed(conn, sql, tuple(params))
    return [dict(zip(names, r, strict=True)) for r in rows]


def packed_by_id(conn: Any, columns: str, table: str, ids: Sequence[int], *, page: int = 200) -> List[Dict[str, Any]]:
    """``SELECT columns FROM table`` for these ids, in this order, ``page``
    rows a step: for rows too big to come back as one value (sqlite stops at
    1 GB). ``columns`` must include ``id``; an id that is gone is left out."""
    out: List[Dict[str, Any]] = []
    for start in range(0, len(ids), page):
        chunk = [int(i) for i in ids[start:start + page]]
        found = {row["id"]: row for row in packed_dicts(
            conn, f"SELECT {columns} FROM {table} WHERE id IN ({','.join(map(str, chunk))})")}  # noqa: S608 - fixed names, ints
        out.extend(found[i] for i in chunk if i in found)
    return out


def _packed(conn: Any, sql: str, params: tuple) -> Tuple[List[str], List[list]]:
    names = [d[0] for d in conn.execute(f"SELECT * FROM ({sql}) LIMIT 0", params).description]  # noqa: S608 - the caller's own sql
    cols = ",".join(f"c{i}" for i in range(len(names)))
    try:
        row = conn.execute(
            f"WITH packed_rows_({cols}) AS ({sql}) SELECT json_group_array(json_array({cols})) FROM packed_rows_",  # noqa: S608
            params).fetchone()
    except sqlite3.DatabaseError as exc:
        # a blob, or more than one value can hold: slower, and the same rows
        logger.debug("rows not packed (%s), read one by one", exc)
        return names, [list(r) for r in conn.execute(sql, params).fetchall()]
    return names, (json.loads(row[0]) if row and row[0] else [])


__all__ = ["packed_by_id", "packed_dicts", "packed_rows"]
