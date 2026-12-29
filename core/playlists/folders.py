"""Per-profile collapsible playlist folders.

Stores nested user-created playlist folders and folder-to-playlist assignments
in SQLite (player_database), with cycle protection on reparenting and clean
per-profile isolation.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

MAX_FOLDER_NAME_LEN = 80
MAX_FOLDERS_PER_PROFILE = 100


def ensure_tables(cursor: Any) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            parent_id INTEGER,
            sort_order INTEGER NOT NULL DEFAULT 0,
            collapsed INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_playlist_folders_profile "
        "ON playlist_folders (profile_id, sort_order, id)"
    )
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_folder_items (
            profile_id INTEGER NOT NULL,
            playlist_key TEXT NOT NULL,
            folder_id INTEGER NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY (profile_id, playlist_key)
        )
    """)
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_playlist_folder_items_folder "
        "ON playlist_folder_items (profile_id, folder_id, sort_order)"
    )


def _init(db: Any) -> None:
    with db._get_connection() as conn:
        ensure_tables(conn.cursor())
        conn.commit()


def list_folders(db: Any, profile_id: int) -> Dict[str, Any]:
    _init(db)
    pid = int(profile_id)
    with db._get_connection() as conn:
        rows = conn.execute(
            "SELECT id, name, parent_id, sort_order, collapsed, created_at, updated_at "
            "FROM playlist_folders WHERE profile_id = ? ORDER BY sort_order ASC, id ASC",
            (pid,),
        ).fetchall()
        item_rows = conn.execute(
            "SELECT folder_id, playlist_key, sort_order "
            "FROM playlist_folder_items WHERE profile_id = ? ORDER BY sort_order ASC, playlist_key ASC",
            (pid,),
        ).fetchall()

    by_folder: Dict[int, List[str]] = {}
    for folder_id, playlist_key, _order in item_rows:
        by_folder.setdefault(int(folder_id), []).append(str(playlist_key))

    folders = [
        {
            "id": int(r[0]),
            "name": str(r[1]),
            "parent_id": int(r[2]) if r[2] is not None else None,
            "sort_order": int(r[3]),
            "collapsed": bool(r[4]),
            "playlist_keys": by_folder.get(int(r[0]), []),
            "created_at": float(r[5]),
            "updated_at": float(r[6]),
        }
        for r in rows
    ]
    return {"folders": folders}


def _would_cycle(conn: Any, profile_id: int, folder_id: int, new_parent_id: Optional[int]) -> bool:
    if new_parent_id is None:
        return False
    cur: Optional[int] = int(new_parent_id)
    seen = {int(folder_id)}
    while cur is not None:
        if cur in seen:
            return True
        seen.add(cur)
        row = conn.execute(
            "SELECT parent_id FROM playlist_folders WHERE id = ? AND profile_id = ?",
            (cur, int(profile_id)),
        ).fetchone()
        if row is None:
            return True  # parent does not exist in this profile
        cur = int(row[0]) if row[0] is not None else None
    return False


def create_folder(
    db: Any,
    profile_id: int,
    name: str,
    *,
    parent_id: Optional[int] = None,
) -> Dict[str, Any]:
    _init(db)
    clean_name = str(name or "").strip()[:MAX_FOLDER_NAME_LEN]
    if not clean_name:
        raise ValueError("Folder name is required")
    pid = int(profile_id)
    now = time.time()
    with db._get_connection() as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM playlist_folders WHERE profile_id = ?",
            (pid,),
        ).fetchone()[0]
        if int(count) >= MAX_FOLDERS_PER_PROFILE:
            raise ValueError(f"Maximum of {MAX_FOLDERS_PER_PROFILE} folders reached")
        if parent_id is not None:
            parent_row = conn.execute(
                "SELECT id FROM playlist_folders WHERE id = ? AND profile_id = ?",
                (int(parent_id), pid),
            ).fetchone()
            if parent_row is None:
                raise ValueError("Parent folder not found")
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM playlist_folders WHERE profile_id = ?",
            (pid,),
        ).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO playlist_folders (profile_id, name, parent_id, sort_order, collapsed, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 0, ?, ?)",
            (pid, clean_name, int(parent_id) if parent_id is not None else None, int(max_order) + 1, now, now),
        )
        folder_id = int(cur.lastrowid)
        conn.commit()
    return {
        "id": folder_id,
        "name": clean_name,
        "parent_id": int(parent_id) if parent_id is not None else None,
        "sort_order": int(max_order) + 1,
        "collapsed": False,
        "playlist_keys": [],
        "created_at": now,
        "updated_at": now,
    }


def update_folder(
    db: Any,
    profile_id: int,
    folder_id: int,
    *,
    name: Optional[str] = None,
    collapsed: Optional[bool] = None,
    sort_order: Optional[int] = None,
    parent_id: Any = ...,
) -> Optional[Dict[str, Any]]:
    _init(db)
    pid = int(profile_id)
    fid = int(folder_id)
    now = time.time()
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT id, name, parent_id, sort_order, collapsed, created_at "
            "FROM playlist_folders WHERE id = ? AND profile_id = ?",
            (fid, pid),
        ).fetchone()
        if row is None:
            return None
        new_name = str(row[1])
        if name is not None:
            cleaned = str(name).strip()[:MAX_FOLDER_NAME_LEN]
            if not cleaned:
                raise ValueError("Folder name cannot be empty")
            new_name = cleaned
        new_parent = int(row[2]) if row[2] is not None else None
        if parent_id is not ...:
            candidate_parent = int(parent_id) if parent_id is not None else None
            if _would_cycle(conn, pid, fid, candidate_parent):
                raise ValueError("Invalid parent folder (cycle or missing parent)")
            new_parent = candidate_parent
        new_order = int(sort_order) if sort_order is not None else int(row[3])
        new_collapsed = (1 if collapsed else 0) if collapsed is not None else int(row[4])
        conn.execute(
            "UPDATE playlist_folders SET name = ?, parent_id = ?, sort_order = ?, collapsed = ?, updated_at = ? "
            "WHERE id = ? AND profile_id = ?",
            (new_name, new_parent, new_order, new_collapsed, now, fid, pid),
        )
        conn.commit()
    for folder in list_folders(db, pid)["folders"]:
        if folder["id"] == fid:
            return folder
    return None


def delete_folder(db: Any, profile_id: int, folder_id: int) -> bool:
    """Delete a folder, moving child folders to its parent and unfiling its playlists."""
    _init(db)
    pid = int(profile_id)
    fid = int(folder_id)
    with db._get_connection() as conn:
        row = conn.execute(
            "SELECT parent_id FROM playlist_folders WHERE id = ? AND profile_id = ?",
            (fid, pid),
        ).fetchone()
        if row is None:
            return False
        parent_id = row[0]
        conn.execute(
            "UPDATE playlist_folders SET parent_id = ? WHERE parent_id = ? AND profile_id = ?",
            (parent_id, fid, pid),
        )
        conn.execute(
            "DELETE FROM playlist_folder_items WHERE folder_id = ? AND profile_id = ?",
            (fid, pid),
        )
        conn.execute(
            "DELETE FROM playlist_folders WHERE id = ? AND profile_id = ?",
            (fid, pid),
        )
        conn.commit()
    return True


def assign_playlist(
    db: Any,
    profile_id: int,
    playlist_key: str,
    folder_id: Optional[int],
    *,
    sort_order: int = 0,
) -> bool:
    """Move a playlist into ``folder_id``, or unfile it when ``folder_id`` is None."""
    _init(db)
    pid = int(profile_id)
    pkey = str(playlist_key or "").strip()[:128]
    if not pkey:
        raise ValueError("playlist_key is required")
    with db._get_connection() as conn:
        if folder_id is None:
            conn.execute(
                "DELETE FROM playlist_folder_items WHERE profile_id = ? AND playlist_key = ?",
                (pid, pkey),
            )
            conn.commit()
            return True
        fid = int(folder_id)
        exists = conn.execute(
            "SELECT 1 FROM playlist_folders WHERE id = ? AND profile_id = ?",
            (fid, pid),
        ).fetchone()
        if exists is None:
            return False
        conn.execute(
            "INSERT INTO playlist_folder_items (profile_id, playlist_key, folder_id, sort_order, updated_at) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, playlist_key) DO UPDATE SET "
            "folder_id = excluded.folder_id, sort_order = excluded.sort_order, updated_at = excluded.updated_at",
            (pid, pkey, fid, int(sort_order), time.time()),
        )
        conn.commit()
    return True
