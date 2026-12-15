"""The new tracks a scan still has to read tags for, kept in the database.

A scan's last phase reads the embedded provider ids of the tracks it mapped
for the first time (web_server._reconcile_after_scan). The list of those
tracks lived in the scan worker's memory only: a restart during that phase,
which on a big library reads tags for hours, lost the rest of the list, and
no later scan reads them (each scan reads its own new tracks only). The list
is written here first, each chunk leaves it once read, and the next scan's
reconcile reads what is left before its own new tracks.

Ids are the media server's track ids, keyed by server source ('' when the
scan had none, as the reconcile treats them then).
"""

from __future__ import annotations

import time
from typing import Dict, Iterable, List

_TABLE = "lib2_pending_tag_reads"


def _ensure(conn) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_TABLE} ("
        " server_source TEXT NOT NULL,"
        " server_id TEXT NOT NULL,"
        " added_at REAL,"
        " PRIMARY KEY (server_source, server_id))")


def add(conn, server_source, server_ids: Iterable) -> int:
    """remember these tracks as waiting for their tags to be read"""
    _ensure(conn)
    source = server_source or ""
    now = time.time()
    rows = [(source, str(value), now) for value in server_ids if value is not None and str(value)]
    if rows:
        conn.executemany(f"INSERT OR IGNORE INTO {_TABLE} (server_source, server_id, added_at)"
                         " VALUES (?, ?, ?)", rows)
    conn.commit()
    return len(rows)


def pending(conn) -> Dict[str, List[str]]:
    """{server_source: [server_id, ...]} still waiting, oldest first"""
    _ensure(conn)
    out: Dict[str, List[str]] = {}
    for source, server_id in conn.execute(
            f"SELECT server_source, server_id FROM {_TABLE} ORDER BY added_at, rowid"):
        out.setdefault(source, []).append(server_id)
    return out


def done(conn, server_source, server_ids: Iterable) -> None:
    """these tracks had their tags read"""
    _ensure(conn)
    source = server_source or ""
    conn.executemany(f"DELETE FROM {_TABLE} WHERE server_source=? AND server_id=?",
                     [(source, str(value)) for value in server_ids])
    conn.commit()


__all__ = ["add", "pending", "done"]
