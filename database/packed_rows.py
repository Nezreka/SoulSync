"""a query's rows handed to Python as one JSON row (#2816).

python's sqlite3 module gives the GIL back for every row it steps and has to
win it back for the next one. alone that costs nothing; next to busy threads
(the music side's downloads and metadata work run in the same process) each
win waits for the switch interval, so a 56k-row read that takes 0.2 s alone
took minutes, and every request thread reading one sat there that long. the
same rows as one json_group_array come back in one step.

``packed_rows`` runs any SELECT that way and returns its rows as lists, in
the order the query gives them. values JSON can't hold (blobs) fail the
query, so it is for plain columns only.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Sequence, Tuple


def packed_rows(conn: Any, sql: str, params: Sequence[Any] = ()) -> List[list]:
    """``conn.execute(sql, params).fetchall()`` as lists, read in one step"""
    return _packed(conn, sql, tuple(params))[1]


def packed_dicts(conn: Any, sql: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    """the same rows as dicts by column name (the query's names must differ)"""
    names, rows = _packed(conn, sql, tuple(params))
    return [dict(zip(names, r, strict=True)) for r in rows]


def _packed(conn: Any, sql: str, params: tuple) -> Tuple[List[str], List[list]]:
    names = [d[0] for d in conn.execute(f"SELECT * FROM ({sql}) LIMIT 0", params).description]  # noqa: S608 - the caller's own sql
    cols = ",".join(f"c{i}" for i in range(len(names)))
    row = conn.execute(
        f"WITH packed_rows_({cols}) AS ({sql}) SELECT json_group_array(json_array({cols})) FROM packed_rows_",  # noqa: S608
        params).fetchone()
    return names, (json.loads(row[0]) if row and row[0] else [])


__all__ = ["packed_rows", "packed_dicts"]
