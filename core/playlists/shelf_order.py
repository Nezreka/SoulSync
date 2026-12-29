"""your playlists in the order you put them: the pinned ones first, then your own order.

per profile, so a shared playlist can lead one person's list and sit at the
end of another's. kept for each:

  pin        its place among the pinned ones, NULL when it isn't pinned
  place      its place among the ones dragged into order, NULL when it never was
  folder_id  the folder it's in (core/playlists/folders.py), NULL when it's loose

a playlist that was never dragged (a new one) has neither: the lists show it
right after the pinned ones, newest first, so making one never hides it at the
bottom. unpinning leaves its place alone. Liked Songs always leads and takes
part in neither.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("playlists.shelf_order")

MAX_IDS = 5000


def ensure_schema(cursor) -> None:
    """safe on every boot. the profile delete sweep takes the rows by profile_id."""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_order (
            profile_id INTEGER NOT NULL,
            playlist_id INTEGER NOT NULL,
            pin INTEGER,
            place INTEGER,
            folder_id INTEGER,
            PRIMARY KEY (profile_id, playlist_id),
            FOREIGN KEY (playlist_id) REFERENCES mirrored_playlists(id) ON DELETE CASCADE
        )
    """)
    # what deleting a playlist looks up
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_order_playlist "
                   "ON playlist_order (playlist_id)")
    if "folder_id" not in {r[1] for r in cursor.execute("PRAGMA table_info(playlist_order)").fetchall()}:
        cursor.execute("ALTER TABLE playlist_order ADD COLUMN folder_id INTEGER")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS playlist_folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            profile_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            parent_id INTEGER,
            created_at INTEGER
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_playlist_folders_profile ON playlist_folders (profile_id)")


def _saved(conn, profile_id: int) -> Dict[int, Tuple[Optional[int], Optional[int], Optional[int]]]:
    return {int(r[0]): (r[1], r[2], r[3]) for r in conn.execute(
        "SELECT playlist_id, pin, place, folder_id FROM playlist_order WHERE profile_id = ?",
        (int(profile_id),)).fetchall()}


def stamp(db: Any, profile_id: Any, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """``pinned``, ``position`` and ``folder_id`` on list rows (dicts with ``id``), in place.
    the rows keep the order they came in: who shows them sorts them."""
    saved: Dict[int, Tuple[Optional[int], Optional[int], Optional[int]]] = {}
    try:
        with db._get_connection() as conn:
            saved = _saved(conn, int(profile_id))
    except Exception as e:  # noqa: BLE001 - the list still has every playlist
        logger.debug("playlist order unavailable: %s", e)
    for row in rows:
        pin, place, folder = saved.get(int(row["id"]), (None, None, None))
        row["pinned"] = pin is not None
        row["position"] = pin if pin is not None else place
        row["folder_id"] = folder
    return rows


def movable(db: Any, profile_id: int) -> List[int]:
    """the playlists this profile has on its lists: its own and the ones shared
    with it, without Liked Songs"""
    from core.playlists import collab
    from core.playlists.user_playlists import is_liked_playlist
    with db._get_connection() as conn:
        own = [dict(zip(("id", "source", "source_playlist_id"), r, strict=True)) for r in conn.execute(
            "SELECT id, source, source_playlist_id FROM mirrored_playlists WHERE profile_id = ?",
            (int(profile_id),)).fetchall()]
    shared = [p for p, _role in collab.shared_with(db, profile_id)]
    return [int(p["id"]) for p in own + shared if not is_liked_playlist(p)]


def _write(conn, profile_id: int, column: str, order: Iterable[int]) -> None:
    conn.executemany(
        f"INSERT INTO playlist_order (profile_id, playlist_id, {column}) VALUES (?, ?, ?) "  # noqa: S608 - ours
        f"ON CONFLICT(profile_id, playlist_id) DO UPDATE SET {column} = excluded.{column}",
        [(int(profile_id), pid, n) for n, pid in enumerate(order)])


def set_pinned(db: Any, profile_id: int, playlist_id: int, pinned: bool) -> Optional[Dict[str, Any]]:
    """pin one (after the ones already pinned) or unpin it. says where it
    stands now, as the lists do. None: not on this profile's lists."""
    if int(playlist_id) not in movable(db, profile_id):
        return None
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if pinned:
            conn.execute(
                "INSERT INTO playlist_order (profile_id, playlist_id, pin) VALUES (?1, ?2, "
                "(SELECT COALESCE(MAX(pin), -1) + 1 FROM playlist_order WHERE profile_id = ?1)) "
                "ON CONFLICT(profile_id, playlist_id) DO UPDATE SET pin = COALESCE(pin, excluded.pin)",
                (int(profile_id), int(playlist_id)))
        else:
            conn.execute("UPDATE playlist_order SET pin = NULL WHERE profile_id = ? AND playlist_id = ?",
                         (int(profile_id), int(playlist_id)))
            sweep(conn, profile_id)
        conn.commit()
    row = stamp(db, profile_id, [{"id": int(playlist_id)}])[0]
    return {"pinned": row["pinned"], "position": row["position"]}


def sweep(conn, profile_id: int) -> None:
    conn.execute("DELETE FROM playlist_order WHERE profile_id = ? AND pin IS NULL AND place IS NULL "
                 "AND folder_id IS NULL",
                 (int(profile_id),))


def _placed(before: List[int], ids: List[int]) -> List[int]:
    """``before`` with ``ids`` in their new order. the list on screen can be
    part of it (one kind of playlist): the others keep the places they hold,
    and ones that had none go in front, where they were showing"""
    chosen = set(ids)
    known = set(before)
    turn = iter(ids)
    return [next(turn) if pid in chosen else pid
            for pid in [i for i in ids if i not in known] + before]


def save_order(db: Any, profile_id: int, ids: Iterable[int]) -> int:
    """these playlists, in the order the person put them. pinned ones are
    ordered among the pinned, the rest among the rest. says how many it placed;
    ones that aren't on this profile's lists (deleted meanwhile) are left out."""
    mine = set(movable(db, profile_id))
    wanted = [i for i in dict.fromkeys(int(i) for i in ids) if i in mine]
    if not wanted:
        return 0
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = _saved(conn, profile_id)
        for column, at in (("pin", 0), ("place", 1)):
            pinned = column == "pin"
            chosen = [i for i in wanted if (saved.get(i, (None, None))[0] is not None) == pinned]
            if not chosen:
                continue
            before = sorted((i for i, row in saved.items() if row[at] is not None),
                            key=lambda i: saved[i][at])
            _write(conn, profile_id, column, _placed(before, chosen))
        conn.commit()
    return len(wanted)


def clear_order(db: Any, profile_id: int, ids: Optional[Iterable[int]] = None) -> None:
    """back to the usual order: these playlists (one list of them), or all of
    them. what's pinned stays pinned."""
    with db._get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if ids is None:
            conn.execute("UPDATE playlist_order SET place = NULL WHERE profile_id = ?", (int(profile_id),))
        else:
            conn.executemany("UPDATE playlist_order SET place = NULL WHERE profile_id = ? AND playlist_id = ?",
                             [(int(profile_id), int(i)) for i in ids])
        sweep(conn, profile_id)
        conn.commit()


__all__ = ["MAX_IDS", "clear_order", "ensure_schema", "movable", "save_order", "set_pinned", "stamp", "sweep"]
