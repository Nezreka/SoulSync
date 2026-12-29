"""long lists of row ids in and out of sqlite in one step.

sqlite3 lets go of python's lock for every row, so a list moved row by row
waits for whoever is computing once per id: 14.7 s for one list on a 1.2M-file
library, with next to no cpu used (#2816). as one json value it's one step.
"""

from __future__ import annotations

import json
from typing import Any, Iterable, List


def read(conn: Any, sql: str, params: Any = ()) -> List[int]:
    """the ids a one-column select gives, in no promised order"""
    packed = conn.execute(f"WITH listed(id) AS ({sql}) SELECT json_group_array(id) FROM listed",
                          params).fetchone()[0]
    return [int(i) for i in json.loads(packed) if i is not None]


def fill(conn: Any, table: str, ids: Iterable[int]) -> None:
    """add them to a table whose only column is the id"""
    conn.execute(f"INSERT OR IGNORE INTO {table} SELECT value FROM json_each(?)",
                 (json.dumps(list(ids)),))


__all__ = ["fill", "read"]
