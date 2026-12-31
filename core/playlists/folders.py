"""folders for your playlists, per profile: a shared playlist can sit in one
person's folder and loose on another's shelf. a folder can hold folders.

which folder a playlist is in is kept next to its pin and its place
(``playlist_order.folder_id``, core/playlists/shelf_order.py), so it goes with
the playlist and every list already says it. taking a folder away never takes
a playlist: what was in it moves up to where the folder was.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from core.playlists import shelf_order

MAX_NAME = 80
MAX_FOLDERS = 200
_KEEP = object()


class FolderError(ValueError):
    """something the person can put right: its text is shown as it is"""


def _name(name: Any) -> str:
    clean = " ".join(str(name or "").split())[:MAX_NAME].strip()
    if not clean:
        raise FolderError("Give the folder a name.")
    return clean


def _parents(conn, profile_id: int) -> Dict[int, Optional[int]]:
    return {int(r[0]): (int(r[1]) if r[1] is not None else None) for r in conn.execute(
        "SELECT id, parent_id FROM playlist_folders WHERE profile_id = ?", (int(profile_id),)).fetchall()}


def _parent(have: Dict[int, Optional[int]], parent_id: Any, inside: Optional[int] = None) -> Optional[int]:
    """a parent that exists and isn't the folder itself or something in it"""
    if parent_id is None:
        return None
    if isinstance(parent_id, bool) or not isinstance(parent_id, int) or parent_id not in have:
        raise FolderError("That folder is gone.")
    up: Optional[int] = parent_id
    while up is not None:
        if up == inside:
            raise FolderError("A folder can't go inside itself.")
        up = have.get(up)
    return parent_id


def listed(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """the profile's folders by name: ``id``, ``name`` and the folder it's in"""
    with db._get_connection() as conn:
        rows = conn.execute("SELECT id, name, parent_id FROM playlist_folders WHERE profile_id = ?",
                            (int(profile_id),)).fetchall()
    return [{"id": int(r[0]), "name": r[1], "parent_id": r[2]}
            for r in sorted(rows, key=lambda r: (str(r[1]).casefold(), r[0]))]


def _one(conn, folder_id: int) -> Dict[str, Any]:
    r = conn.execute("SELECT id, name, parent_id FROM playlist_folders WHERE id = ?", (folder_id,)).fetchone()
    return {"id": int(r[0]), "name": r[1], "parent_id": r[2]}


def create(db: Any, profile_id: int, name: Any, parent_id: Any = None) -> Dict[str, Any]:
    name = _name(name)
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        have = _parents(conn, profile_id)
        if len(have) >= MAX_FOLDERS:
            raise FolderError(f"{MAX_FOLDERS} folders is the most.")
        made = conn.execute(
            "INSERT INTO playlist_folders (profile_id, name, parent_id, created_at) VALUES (?, ?, ?, ?)",
            (int(profile_id), name, _parent(have, parent_id), int(time.time()))).lastrowid
        out = _one(conn, made)
        conn.commit()
    return out


def change(db: Any, profile_id: int, folder_id: int, *, name: Any = _KEEP,
           parent_id: Any = _KEEP) -> Optional[Dict[str, Any]]:
    """another name, or into another folder (None: out of any). None: no such folder"""
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        have = _parents(conn, profile_id)
        if folder_id not in have:
            return None
        if name is not _KEEP:
            conn.execute("UPDATE playlist_folders SET name = ? WHERE id = ?", (_name(name), folder_id))
        if parent_id is not _KEEP:
            conn.execute("UPDATE playlist_folders SET parent_id = ? WHERE id = ?",
                         (_parent(have, parent_id, folder_id), folder_id))
        out = _one(conn, folder_id)
        conn.commit()
    return out


def remove(db: Any, profile_id: int, folder_id: int) -> bool:
    """the folder goes, what's in it moves up one"""
    pid = int(profile_id)
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        have = _parents(conn, pid)
        if folder_id not in have:
            return False
        up = have[folder_id]
        conn.execute("UPDATE playlist_folders SET parent_id = ? WHERE profile_id = ? AND parent_id = ?",
                     (up, pid, folder_id))
        conn.execute("UPDATE playlist_order SET folder_id = ? WHERE profile_id = ? AND folder_id = ?",
                     (up, pid, folder_id))
        conn.execute("DELETE FROM playlist_folders WHERE id = ?", (folder_id,))
        shelf_order.sweep(conn, pid)
        conn.commit()
    return True


def put(db: Any, profile_id: int, playlist_id: int, folder_id: Any) -> Optional[Dict[str, Any]]:
    """a playlist into a folder, or out of any (None). None back: the playlist
    isn't on this profile's lists. Liked Songs always leads, so it stays out"""
    pid = int(profile_id)
    if int(playlist_id) not in shelf_order.movable(db, pid):
        return None
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO playlist_order (profile_id, playlist_id, folder_id) VALUES (?, ?, ?) "
            "ON CONFLICT(profile_id, playlist_id) DO UPDATE SET folder_id = excluded.folder_id",
            (pid, int(playlist_id), _parent(_parents(conn, pid), folder_id)))
        shelf_order.sweep(conn, pid)
        conn.commit()
    return {"folder_id": folder_id}


__all__ = ["FolderError", "MAX_FOLDERS", "MAX_NAME", "change", "create", "listed", "put", "remove"]
