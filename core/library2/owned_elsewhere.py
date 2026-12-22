"""Tracks without a file that the library has under another row.

The hourly wishlist reconcile asks for every wanted track that has no file.
The wishlist's own sweep then finds the song on another row of the same
release (a duplicate in the catalogue) and takes the wish out again. Neither
told the other, so on a large library thousands of the same wishes went in and
out every hour, each with its own library search. The sweep now leaves a note,
and the reconcile doesn't ask again while the file it names is there.

A note counts for ``KEEP_DAYS``: a catalogue that was corrected since gets its
wish back without anyone clearing anything.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional, Sequence, Set

from utils.logging_config import get_logger

logger = get_logger("library2.owned_elsewhere")

KEEP_DAYS = 14
_STAMP = "%Y-%m-%d %H:%M:%S"
_TABLE = """CREATE TABLE IF NOT EXISTS lib2_owned_elsewhere (
    track_id INTEGER NOT NULL,
    profile_id INTEGER NOT NULL,
    path TEXT NOT NULL,
    seen_at TEXT NOT NULL,
    PRIMARY KEY (track_id, profile_id)
) WITHOUT ROWID"""


def _since(now: Optional[datetime]) -> str:
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return (now - timedelta(days=KEEP_DAYS)).strftime(_STAMP)


def _track_id(source_info: Any) -> Optional[int]:
    try:
        if isinstance(source_info, str):
            source_info = json.loads(source_info)
        return int(source_info.get("lib2_track_id") or 0) or None
    except (AttributeError, TypeError, ValueError):
        return None


def remember(database: Any, profile_id: int, source_info: Any, path: Any,
             now: Optional[datetime] = None) -> bool:
    """Note that the wish for this library track was dropped for ``path``."""
    track_id = _track_id(source_info)
    if track_id is None or not isinstance(path, str) or not path:
        return False
    stamp = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime(_STAMP)
    try:
        conn = database._get_connection()
        try:
            conn.execute(_TABLE)
            conn.execute("INSERT OR REPLACE INTO lib2_owned_elsewhere(track_id, profile_id, path, seen_at) "
                         "VALUES (?,?,?,?)", (track_id, int(profile_id), path, stamp))
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as exc:  # noqa: BLE001 - without the note it is asked for again, as before
        logger.debug("owned elsewhere not noted for track %s: %s", track_id, exc)
        return False


def still_owned(conn: Any, track_ids: Iterable[int], profile_ids: Sequence[int],
                now: Optional[datetime] = None) -> Set[int]:
    """The tracks of ``track_ids`` with a recent note whose file the library
    still has, in the caller's library."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                    "AND name='lib2_owned_elsewhere'").fetchone() is None:
        return set()
    from core.library2.sql_util import owner_clause
    asked = {int(t) for t in track_ids}
    profiles = [int(p) for p in profile_ids]
    return {int(row[0]) for row in conn.execute(
        f"""SELECT o.track_id FROM lib2_owned_elsewhere o
             WHERE o.profile_id IN ({','.join('?' for _ in profiles)}) AND o.seen_at >= ?
               AND EXISTS (SELECT 1 FROM lib2_track_files f
                            WHERE f.path = o.path
                              AND COALESCE(f.file_state,'active')='active'
                              {owner_clause(column='f.owner_profile_id')})""",
        (*profiles, _since(now)))} & asked


__all__ = ["KEEP_DAYS", "remember", "still_owned"]
