"""Artists Split Artists looked at and left whole, remembered for a while.

The local credit split hands every combined-looking credit ghost to Split
Artists on each artist reconcile. One that Split Artists decides is not a
list files no finding, so nothing marked it as decided and the same ghosts
were asked about again a few minutes later, round the clock (1,414 artists,
55 runs a night, none of them splitting anything).

A check is remembered with the name it was made for: a renamed artist is
asked about again at once, and every artist again after ``RECHECK_DAYS`` (new
provider evidence can turn up). Split Artists' own weekly library walk does
not read this; only the automatic requests skip what was just checked.
"""

from __future__ import annotations

import time
from typing import Any, Iterable, Set, Tuple

RECHECK_DAYS = 7

_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS lib2_split_checks ("
    " artist_id INTEGER PRIMARY KEY,"
    " name TEXT NOT NULL,"
    " checked_at REAL NOT NULL)"
)


def _ensure(conn: Any) -> None:
    conn.execute(_TABLE_SQL)


def record_left_whole(conn: Any, artists: Iterable[Tuple[int, str]]) -> int:
    """remember that these (id, name) artists were checked and not split.
    Does not commit."""
    rows = [(int(aid), str(name or ""), time.time()) for aid, name in artists]
    if not rows:
        return 0
    _ensure(conn)
    conn.executemany(
        "INSERT INTO lib2_split_checks(artist_id, name, checked_at) VALUES(?,?,?) "
        "ON CONFLICT(artist_id) DO UPDATE SET name=excluded.name, "
        "checked_at=excluded.checked_at", rows)
    return len(rows)


def recently_left_whole(conn: Any, artists: Iterable[Tuple[int, str]],
                        *, days: float = RECHECK_DAYS) -> Set[int]:
    """the ids among (id, name) checked and left whole under the same name
    within ``days``. Never raises: an unreadable table means none."""
    wanted = {int(aid): str(name or "") for aid, name in artists}
    if not wanted:
        return set()
    try:
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_split_checks'"
        ).fetchone():
            return set()
        since = time.time() - float(days) * 86400
        ids = sorted(wanted)
        out: Set[int] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for aid, name in conn.execute(
                    f"SELECT artist_id, name FROM lib2_split_checks "
                    f"WHERE checked_at >= ? AND artist_id IN ({','.join('?' for _ in chunk)})",
                    (since, *chunk)):
                if wanted.get(int(aid)) == (name or ""):
                    out.add(int(aid))
        return out
    except Exception:  # noqa: BLE001 - a missing memory only means asking again
        return set()


__all__ = ["RECHECK_DAYS", "record_left_whole", "recently_left_whole"]
