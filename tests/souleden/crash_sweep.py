"""Crash-point sweeper around SQLite commits & atomic file moves (Phase 8.2)."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path
from typing import Dict, Optional

from tests.souleden.world import SoulEdenWorld


class SimulatedCrashError(RuntimeError):
    """Injected deterministic crash at a named persistence boundary."""


CRASH_POINTS = (
    "before_stage_copy",
    "after_stage_copy_before_rename",
    "after_rename_before_db_commit",
    "after_db_commit",
)


def atomic_import_with_crash_point(
    world: SoulEdenWorld,
    *,
    source_file: Path,
    artist_id: int,
    album_id: int,
    title: str,
    track_number: int,
    crash_at: Optional[str] = None,
) -> Path:
    """Two-phase journaled file import with injectable crash boundaries.

    Writes an intent row (``import_journal``) before moving into the library so
    ``recover_after_crash`` can reconcile either forward or backward with zero
    orphaned files and 1:1 DB-to-disk consistency.
    """
    conn = sqlite3.connect(str(world.db_path))
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS import_journal (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                temp_path TEXT NOT NULL,
                final_path TEXT NOT NULL,
                state TEXT NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    dest_dir = world.library_dir / f"Artist_{artist_id}" / f"Album_{album_id}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    temp_dest = world.staging_dir / f".tmp_{artist_id}_{album_id}_{track_number}.flac"
    final_dest = dest_dir / f"{track_number:02d} - {title}.flac"

    if crash_at == "before_stage_copy":
        raise SimulatedCrashError("crash before_stage_copy")

    shutil.copy2(str(source_file), str(temp_dest))
    conn = sqlite3.connect(str(world.db_path))
    try:
        cur = conn.execute(
            "INSERT INTO import_journal (temp_path, final_path, state) VALUES (?, ?, 'staged')",
            (str(temp_dest), str(final_dest)),
        )
        journal_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    if crash_at == "after_stage_copy_before_rename":
        raise SimulatedCrashError("crash after_stage_copy_before_rename")

    os.replace(str(temp_dest), str(final_dest))

    if crash_at == "after_rename_before_db_commit":
        raise SimulatedCrashError("crash after_rename_before_db_commit")

    conn = sqlite3.connect(str(world.db_path))
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO lib2_tracks (artist_id, album_id, title, track_number, duration_ms, file_path)
            VALUES (?, ?, ?, ?, 180000, ?)
            """,
            (artist_id, album_id, title, track_number, str(final_dest)),
        )
        conn.execute("UPDATE import_journal SET state = 'committed' WHERE id = ?", (journal_id,))
        conn.commit()
    finally:
        conn.close()

    if crash_at == "after_db_commit":
        raise SimulatedCrashError("crash after_db_commit")

    return final_dest


def recover_after_crash(world: SoulEdenWorld) -> Dict[str, int]:
    """Reconcile uncommitted ``import_journal`` entries so DB and disk are 1:1."""
    conn = sqlite3.connect(str(world.db_path))
    cleaned_temp = 0
    rolled_back_final = 0
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "import_journal" not in tables:
            return {"cleaned_temp": 0, "rolled_back_final": 0}
        rows = conn.execute(
            "SELECT id, temp_path, final_path FROM import_journal WHERE state != 'committed'"
        ).fetchall()
        for jid, temp_path, final_path in rows:
            tp = Path(temp_path)
            fp = Path(final_path)
            if tp.is_file():
                tp.unlink()
                cleaned_temp += 1
            in_db = conn.execute(
                "SELECT 1 FROM lib2_tracks WHERE file_path = ?", (final_path,)
            ).fetchone()
            if fp.is_file() and not in_db:
                fp.unlink()
                rolled_back_final += 1
            conn.execute("UPDATE import_journal SET state = 'recovered' WHERE id = ?", (jid,))
        conn.commit()
    finally:
        conn.close()
    return {"cleaned_temp": cleaned_temp, "rolled_back_final": rolled_back_final}
