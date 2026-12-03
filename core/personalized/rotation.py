"""rotating personalized playlists (#2351), on the Expired Download Cleaner.

a personalized playlist (a daily mix, hidden gems, a time machine) downloads
what it's missing every time it's refreshed and synced. with rotating on, a
song it downloaded is removed once it leaves the playlist, unless something
keeps it: played (when plays keep rotating songs), favourited, rated, in
another playlist. the same switch the mirrored playlists have (#2039), and
the same cleaner job does the work.

the cleaner also learns each personalized playlist's current songs here: a
song still in a daily mix was not protected by it before, and could age out
of the retention window while the mix still served it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from utils.logging_config import get_logger

logger = get_logger("personalized.rotation")

ID_KEY = "id:"


def ensure_column(cursor) -> None:
    cols = {r[1] for r in cursor.execute("PRAGMA table_info(personalized_playlists)").fetchall()}
    if cols and "rotating" not in cols:
        cursor.execute("ALTER TABLE personalized_playlists ADD COLUMN rotating INTEGER NOT NULL DEFAULT 0")


def rotating_ids(database: Any, profile_id: Optional[int] = None) -> Set[int]:
    """the personalized playlists marked rotating (one profile's, or all)"""
    try:
        with database._get_connection() as conn:
            ensure_column(conn.cursor())
            sql = "SELECT id FROM personalized_playlists WHERE rotating = 1"
            args: tuple = ()
            if profile_id is not None:
                sql += " AND profile_id = ?"
                args = (int(profile_id),)
            return {int(r[0]) for r in conn.execute(sql, args).fetchall()}
    except Exception as e:  # noqa: BLE001 - unknown reads as not rotating
        logger.debug("rotating personalized playlists unreadable: %s", e)
        return set()


def set_rotating(database: Any, playlist_id: int, profile_id: int, on: bool) -> bool:
    """turn rotating on or off for one of this profile's playlists"""
    with database._get_connection() as conn:
        ensure_column(conn.cursor())
        cur = conn.execute(
            "UPDATE personalized_playlists SET rotating = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE id = ? AND profile_id = ?",
            (1 if on else 0, int(playlist_id), int(profile_id)))
        conn.commit()
        return cur.rowcount > 0


def membership(database: Any, normalize) -> List[Dict[str, Any]]:
    """every profile's personalized playlists as the cleaner reads mirrors:
    ``{name, rotating, keys}``, keys being the normalized artist|title of
    each current song plus its provider ids (``id:<id>``). ``keys`` is None
    when the songs can't be read, so the caller keeps the whole name safe."""
    out: List[Dict[str, Any]] = []
    try:
        with database._get_connection() as conn:
            ensure_column(conn.cursor())
            rows = conn.execute(
                "SELECT id, name, rotating FROM personalized_playlists").fetchall()
            for pid, name, rot in rows:
                try:
                    tracks = conn.execute(
                        "SELECT artist_name, track_name, spotify_track_id, itunes_track_id, deezer_track_id "
                        "FROM personalized_playlist_tracks WHERE playlist_id = ?", (pid,)).fetchall()
                except Exception as e:  # noqa: BLE001
                    logger.debug("personalized tracks unreadable for %s: %s", pid, e)
                    tracks = None
                keys: Optional[Set[str]] = None
                if tracks is not None:
                    keys = set()
                    for artist, title, sp, it, dz in tracks:
                        k = normalize(artist, title)
                        if k:
                            keys.add(k)
                        keys.update(ID_KEY + str(i) for i in (sp, it, dz) if str(i or "").strip())
                out.append({"name": name, "rotating": bool(rot), "keys": keys})
    except Exception as e:  # noqa: BLE001 - nothing known: nothing changes
        logger.debug("personalized membership unreadable: %s", e)
    return out


__all__ = ["ensure_column", "membership", "rotating_ids", "set_rotating"]
