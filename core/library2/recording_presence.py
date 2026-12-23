"""What the library already knows about one recording, by its own id.

A playlist names a song after the release its service found it on; the library
may hold the same recording on another edition, under another album artist and
with another title suffix ("Let It Go (From "Frozen"/Soundtrack Version)"). An
ISRC or MusicBrainz recording id is the same on all of them, so it is asked
before a playlist puts the song on the wishlist (#2946):

* ``owned``: a copy is on disk, nothing is missing
* ``removed``: you deleted it and turned it off; a playlist doesn't undo that
* ``wanted``: it's an open track of an album you already have songs of, so the
  download belongs there and not on a second album of the same release
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.recording_presence")

_LIVE = "COALESCE(f.file_state,'active') NOT IN ('missing_confirmed','deleted') AND COALESCE(f.path,'')<>''"


def recording_ids(track: Any, data: Any = None) -> Dict[str, str]:
    """``{column: id}`` a playlist track carries, on itself or its raw payload"""
    data = data if isinstance(data, dict) else {}
    external = data.get("external_ids") if isinstance(data.get("external_ids"), dict) else {}
    found = {}
    isrc = getattr(track, "isrc", None) or data.get("isrc") or external.get("isrc")
    mbid = data.get("musicbrainz_recording_id") or external.get("musicbrainz")
    if isinstance(isrc, str) and isrc.strip():
        found["isrc"] = isrc.strip().upper()
    if isinstance(mbid, str) and mbid.strip():
        found["musicbrainz_id"] = mbid.strip()
    return found


def _really_there(conn: Any, track_id: int, owner: str) -> bool:
    """a media server plays it, or one of its files opens from here"""
    if conn.execute("SELECT 1 FROM lib2_media_server_mappings WHERE entity_type='track'"
                    " AND entity_id=? AND COALESCE(server_id,'')<>'' LIMIT 1", (track_id,)).fetchone():
        return True
    from core.library2.paths import resolve_lib2_path
    for (path,) in conn.execute(
            f"SELECT f.path FROM lib2_track_files f WHERE f.track_id=? AND {_LIVE}{owner}", (track_id,)):
        found = path if os.path.isfile(path) else resolve_lib2_path(path)
        if found and os.path.isfile(found):
            return True
    return False


def recording_presence(conn: Any, ids: Dict[str, str], *, duration_ms: Any = None,
                       profile_id: int = 1) -> Optional[Dict[str, Any]]:
    """``{"state", "track_id"}`` for the recording, or None when the library
    says nothing about it. A length that disagrees is another recording with a
    wrong id, and never counts."""
    from core.library2.duplicate_relationship import durations_compatible
    from core.library2.sql_util import owner_clause
    owner = owner_clause(column="f.owner_profile_id")
    rows: List[Any] = []
    for column in ("isrc", "musicbrainz_id"):
        if ids.get(column):
            rows.extend(conn.execute(
                f"""SELECT t.id, t.album_id, t.duration,
                           EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id AND {_LIVE}{owner}),
                           EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id
                                  AND f.file_state='deleted'{owner})
                      FROM lib2_tracks t WHERE t.{column}=? COLLATE NOCASE ORDER BY t.id LIMIT 50""",
                (ids[column],)).fetchall())
    rows = [r for r in rows if durations_compatible(duration_ms or None, r[2] or None)]
    held = [r for r in rows if r[3]]
    for row in held:
        if _really_there(conn, int(row[0]), owner):
            return {"state": "owned", "track_id": int(row[0])}
    if held:
        return None  # a record whose file nobody can see: the usual rules decide
    for row in rows:
        rule = conn.execute(
            "SELECT monitored FROM lib2_monitor_rules WHERE entity_type='track' AND entity_id=?"
            " AND profile_id=?", (row[0], int(profile_id or 1))).fetchone()
        if row[4] and rule is not None and not rule[0]:
            return {"state": "removed", "track_id": int(row[0])}
    for row in rows:
        if conn.execute(
                f"SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
                f" WHERE t.album_id=? AND {_LIVE}{owner} LIMIT 1", (row[1],)).fetchone():
            return {"state": "wanted", "track_id": int(row[0])}
    return None


def wish_payload(conn: Any, track_id: int) -> Optional[Dict[str, Any]]:
    """the library's own wish for a track, without its bookkeeping keys"""
    from core.library2.wishlist_mirror import track_wishlist_payload
    payload = track_wishlist_payload(conn, int(track_id))
    if not payload:
        return None
    return {key: value for key, value in payload.items() if not key.startswith("_")}


__all__ = ["recording_ids", "recording_presence", "wish_payload"]
