"""albums no source has a cover for.

a re-tag asks every source for the cover of an album the library has no
picture for. when none has one there is nothing to write, but the scan went on
filing the same finding for every file of the album (#2890). the empty answer is
kept here for a while, so it is asked once and filed again only when it is worth
asking again: after 30 days, or when the album's title or ids changed.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time

from utils.logging_config import get_logger

logger = get_logger("library2.no_cover")

JOB = 'library_retag:cover'
DAYS = 30

#: the checks a cover would settle
ROWS = ('cover', 'artwork_sidecar', 'artwork_database')


def _asked(conn, album_id) -> str:
    """what the sources were asked, in short. '' for an album that's gone"""
    row = conn.execute("SELECT title, spotify_id, musicbrainz_id, external_ids FROM lib2_albums WHERE id=?",
                       (int(album_id),)).fetchone()
    return hashlib.sha1(json.dumps(list(row), default=str).encode('utf-8')).hexdigest()[:16] if row else ''


def remember(database, album_id) -> None:
    """every source answered, and none has a cover for this album"""
    from contextlib import closing
    from core.repair_jobs.empty_lookup_memory import EmptyLookupMemory
    with closing(database._get_connection()) as conn:
        asked = _asked(conn, album_id)
    memory = EmptyLookupMemory.open(database, JOB, DAYS, keys=[str(int(album_id))]) if asked else None
    if memory is not None:
        memory.remember(str(int(album_id)), asked)
        memory.close()


def nobody_has_one(conn, album_id) -> bool:
    """was this asked lately, with nothing found? read only"""
    if not album_id:
        return False
    try:
        row = conn.execute("SELECT signature, checked_at FROM repair_empty_lookups WHERE job_id=? AND key=?",
                           (JOB, str(int(album_id)))).fetchone()
        return bool(row) and time.time() - float(row[1]) < DAYS * 86400 and row[0] == _asked(conn, album_id)
    except sqlite3.OperationalError:
        return False  # nothing was ever remembered: the table isn't there yet


def without_cover_rows(conn, file, validation, issues) -> dict:
    """``issues`` without the cover rows nothing can fill. a file with its own
    cover can still give it to the folder, so that row stays"""
    if not any(issues.get(k) == 'missing' for k in ROWS):
        return issues
    from core.library2.validation import _no_cover_to_give
    if not (nobody_has_one(conn, validation.get('album_id')) and _no_cover_to_give(conn, file)):
        return issues
    rows = ('artwork_database',) if (validation.get('checks') or {}).get('cover') == 'correct' else ROWS
    return {k: v for k, v in issues.items() if not (k in rows and v == 'missing')}
