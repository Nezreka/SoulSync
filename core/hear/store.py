"""which songs have a fingerprint, and from which file.

the fingerprints themselves are on MetaSync. here is only what the job needs
to know what's left: the song, the file it was made from (a replaced one is
done again), and why it didn't work.
"""

from __future__ import annotations

import time
from typing import Any, Optional

from core.hear.fpv1 import FORMAT_VERSION

_ready_dbs: set = set()


def ensure_tables(db: Any) -> None:
    key = str(getattr(db, "db_path", getattr(db, "database_path", id(db))))
    if key in _ready_dbs:
        return
    with db._get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lib2_hear_fingerprints (
                track_id INTEGER PRIMARY KEY,
                file_id INTEGER,
                format_version INTEGER NOT NULL DEFAULT 0,
                landmarks INTEGER NOT NULL DEFAULT 0,
                blob_digest TEXT,
                fingerprinted_at REAL,
                attempts INTEGER NOT NULL DEFAULT 0,
                error TEXT
            )
        """)
        conn.commit()
    _ready_dbs.add(key)


def save_done(conn, track_id: int, file_id: int, *, landmarks: int, blob_digest: str) -> None:
    conn.execute(
        """INSERT INTO lib2_hear_fingerprints
               (track_id, file_id, format_version, landmarks, blob_digest,
                fingerprinted_at, attempts, error)
           VALUES (?, ?, ?, ?, ?, ?, 0, NULL)
           ON CONFLICT(track_id) DO UPDATE SET
               file_id = excluded.file_id, format_version = excluded.format_version,
               landmarks = excluded.landmarks, blob_digest = excluded.blob_digest,
               fingerprinted_at = excluded.fingerprinted_at, attempts = 0, error = NULL""",
        (int(track_id), int(file_id), FORMAT_VERSION, int(landmarks), blob_digest, time.time()))


def save_failure(conn, track_id: int, file_id: int, error: str) -> None:
    conn.execute(
        """INSERT INTO lib2_hear_fingerprints (track_id, file_id, fingerprinted_at, attempts, error)
           VALUES (?, ?, ?, 1, ?)
           ON CONFLICT(track_id) DO UPDATE SET
               attempts = CASE WHEN file_id IS NULL OR file_id = excluded.file_id THEN attempts + 1 ELSE 1 END,
               file_id = excluded.file_id, fingerprinted_at = excluded.fingerprinted_at,
               error = excluded.error,
               format_version = CASE WHEN file_id IS NULL OR file_id = excluded.file_id
                                      THEN format_version ELSE 0 END""",
        (int(track_id), int(file_id), time.time(), str(error)[:300]))


def no_print(conn, track_id: int) -> None:
    """MetaSync hasn't got one of this song any more. why there's none stays"""
    conn.execute("UPDATE lib2_hear_fingerprints SET blob_digest = NULL, landmarks = 0 WHERE track_id = ?",
                 (int(track_id),))


def forget(conn, track_id: int) -> None:
    conn.execute("DELETE FROM lib2_hear_fingerprints WHERE track_id = ?", (int(track_id),))


def state_for(conn, track_id: int) -> Optional[dict]:
    row = conn.execute(
        "SELECT track_id, file_id, format_version, landmarks, blob_digest, fingerprinted_at, attempts, error "
        "FROM lib2_hear_fingerprints WHERE track_id = ?", (int(track_id),)).fetchone()
    if row is None:
        return None
    cols = ("track_id", "file_id", "format_version", "landmarks", "blob_digest",
            "fingerprinted_at", "attempts", "error")
    return dict(zip(cols, tuple(row), strict=True))
