"""A Review entry and the file it was made for (#3030).

An entry keeps the path of the download it asks about. "Delete file" went
looking for a song of the same title when that path was gone, so an entry left
over from before an upgrade deleted the better file that replaced it. Now the
entry follows its own file when SoulSync renames it, goes when an import takes
the file's place, and a delete only ever touches the entry's own file.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from typing import Any, Iterable

from utils.logging_config import get_logger

logger = get_logger("downloads.review_rows")

IN_REVIEW = ("unverified", "force_imported")


def follow_moved_file(conn, old_path: Any, new_path: Any) -> int:
    """the history of a file SoulSync renamed keeps naming that file. on the
    mover's own connection, and never a reason for the move to fail"""
    if not old_path or not new_path or old_path == new_path:
        return 0
    try:
        return conn.execute("UPDATE library_history SET file_path = ? WHERE file_path = ?",
                            (str(new_path), str(old_path))).rowcount
    except sqlite3.Error as exc:
        logger.debug("history of %s not followed: %s", old_path, exc)
        return 0


def file_was_replaced(db: Any, paths: Iterable[Any], *, keep_id: Any = None) -> int:
    """an import took these files' place: there is nothing left to approve or
    delete. the rows stay in the history, they only leave the Review list.
    ``keep_id``: the import's own row, when it is written already"""
    wanted = [str(p) for p in dict.fromkeys(paths) if p]
    if not wanted:
        return 0
    try:
        with closing(db._get_connection()) as conn:
            done = conn.execute(
                "UPDATE library_history SET verification_status = NULL "
                f"WHERE file_path IN ({','.join('?' * len(wanted))}) "
                f"AND verification_status IN ({','.join('?' * len(IN_REVIEW))}) AND id <> ?",
                (*wanted, *IN_REVIEW, int(keep_id or -1))).rowcount
            conn.commit()
    except Exception as exc:  # noqa: BLE001 - a stale entry never fails an import
        logger.debug("review entries of a replaced file not cleared: %s", exc)
        return 0
    if done:
        logger.info("[Verification] %d review entr%s of a replaced file cleared: %s", done,
                    "y" if done == 1 else "ies", os.path.basename(wanted[0]))
    return done


__all__ = ["IN_REVIEW", "file_was_replaced", "follow_moved_file"]
