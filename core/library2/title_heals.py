"""Give a track its file's version qualifier back, visibly and undoably (#2549).

A Full Retag (and the media server sync) wrote a provider's plain "Song" over a
row titled "Song (Instrumental)". Owned matches on the title, so the Wanted row
for the instrumental never cleared. The scan heals that row from its file.

The file is only trusted where the rename is the likely story, never by
default. A heal needs all of:

* the row carries a provider id (a provider is what could have renamed it),
* the row's title is that provider's plain title for the slot (its stored
  tracklist says so),
* the file is a verified match (``verified`` or ``human_verified``), shared
  (an own-library profile's file never renames the shared title), and the
  track's one file or its primary,
* the album is not itself a version (live or remix by type, secondary type or
  title). there "Song - Live" is the release's own word, and an enriched live
  album passes every gate above: provider id, plain tracklist, verified file,
* no title set by hand, no lock, no earlier heal of this track undone, and
  nobody took this very title back (``field_history.refused``).

What is left is a judgement, not proof: a studio album whose verified file
names a version its provider's tracklist leaves out. That is why every heal
is on the record and undoable, and an undo holds.

Every heal is a row in ``lib2_title_heals`` (old and new title), shown in the
track's history and undone with ``undo_title_heal``. An undone heal holds: the
scan never heals that track again.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.title_heals")

LIB2_TITLE_HEALS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_title_heals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    file_id INTEGER,
    old_title TEXT NOT NULL,
    new_title TEXT NOT NULL,
    healed_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    undone_at TIMESTAMP
)
"""

_TRUSTED_FILES = ("verified", "human_verified")
#: release kinds whose tracks carry a version word as the album's context
_VERSION_KINDS = frozenset({"live", "remix"})


def album_names_a_version(row: Dict[str, Any]) -> bool:
    """the album is itself a version: a live or remix release by its type or
    secondary types, or a title naming one ("Live at Wembley", "MTV
    Unplugged", "Acoustic Sessions"). its tracks' "Song - Live" is the
    album's context, a provider listing them as "Song" is normal, and nothing
    tells a rename from the release as it is"""
    from core.library2.version_words import version_words
    from core.matching.album_context_title import album_context_markers
    if str(row.get("album_type") or "").strip().lower() in _VERSION_KINDS:
        return True
    try:
        secondary = json.loads(row.get("secondary_types") or "[]")
    except (TypeError, ValueError):
        secondary = []
    if isinstance(secondary, list) and {str(t).strip().lower() for t in secondary} & _VERSION_KINDS:
        return True
    title = str(row.get("album_title") or "")
    return bool(album_context_markers(title) or version_words(title))


def ensure_title_heals_schema(cursor: Any) -> None:
    cursor.execute(LIB2_TITLE_HEALS_DDL)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_title_heals_track "
                   "ON lib2_title_heals(track_id, id)")


def _has_table(conn: Any) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='lib2_title_heals'").fetchone() is not None


def _provider_ids(row: Any) -> bool:
    if str(row["spotify_id"] or "").strip() or str(row["musicbrainz_id"] or "").strip():
        return True
    try:
        ids = json.loads(row["external_ids"] or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(ids, dict) and any(str(v or "").strip() for v in ids.values())


def _tracklists(conn: Any, album_id: int) -> List[List[Dict[str, Any]]]:
    """the provider tracklists stored for the album: its snapshots, then the
    cached tracklist"""
    lists: List[List[Dict[str, Any]]] = []
    try:
        for (payload,) in conn.execute(
                "SELECT payload_json FROM library_provider_snapshots WHERE entity_type='album' "
                "AND entity_id=? AND scope='tracklist' ORDER BY fetched_at DESC", (int(album_id),)):
            tracks = (json.loads(payload or "{}") or {}).get("tracks")
            if isinstance(tracks, list):
                lists.append([t for t in tracks if isinstance(t, dict)])
    except Exception as exc:  # noqa: BLE001 - no snapshot table: the cache below
        logger.debug("tracklist snapshots for album %s: %s", album_id, exc)
    cached = conn.execute("SELECT tracklist_json FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()
    try:
        tracks = json.loads(cached[0]) if cached and cached[0] else None
    except (TypeError, ValueError):
        tracks = None
    if isinstance(tracks, list):
        lists.append([t for t in tracks if isinstance(t, dict)])
    return lists


def provider_title(conn: Any, row: Any) -> Optional[str]:
    """the provider's title for this track's slot, from what the library
    stored: the entry with its spotify id, else its disc and number"""
    for tracks in _tracklists(conn, row["album_id"]):
        by_id = [t for t in tracks if row["spotify_id"]
                 and str(t.get("spotify_id") or t.get("id") or "") == str(row["spotify_id"])]
        by_slot = [t for t in tracks
                   if str(t.get("track_number") or "") == str(row["track_number"] or "")
                   and str(t.get("disc_number") or 1) == str(row["disc_number"] or 1)]
        for entry in by_id or by_slot:
            title = str(entry.get("title") or entry.get("name") or "").strip()
            if title:
                return title
    return None


def _fold(value: Any) -> str:
    from core.library2.version_words import _fold as fold
    return fold(str(value or ""))


def heal_version_title(conn: Any, file_id: int, file_title: Any) -> bool:
    """the track takes its file's title back when the rule above allows it.
    records the heal. reads first: no write unless it heals. never raises."""
    try:
        from core.library2.sql_util import owner_clause
        from core.library2.version_words import drops_version_qualifier
        if not str(file_title or "").strip():
            return False
        cur = conn.execute(
            "SELECT t.id, t.title, t.album_id, t.track_number, t.disc_number, t.spotify_id,"
            "       t.musicbrainz_id, t.external_ids, f.verification_status,"
            "       al.title AS album_title, al.album_type, al.secondary_types"
            "  FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            "  LEFT JOIN lib2_albums al ON al.id=t.album_id"
            " WHERE f.id=? AND COALESCE(f.file_state,'active')='active'"
            + owner_clause("shared", column="f.owner_profile_id") +
            "   AND (f.is_primary=1 OR NOT EXISTS (SELECT 1 FROM lib2_track_files o"
            "        WHERE o.track_id=f.track_id AND o.id<>f.id"
            "          AND COALESCE(o.file_state,'active')='active'))",
            (int(file_id),))
        found = cur.fetchone()
        # by name whatever the connection's row factory
        row = dict(zip([d[0] for d in cur.description], found, strict=True)) if found is not None else None
        if row is None or not drops_version_qualifier(file_title, row["title"]):
            return False
        if row["verification_status"] not in _TRUSTED_FILES or not _provider_ids(row):
            return False
        if _fold(provider_title(conn, row)) != _fold(row["title"]):
            return False
        if album_names_a_version(row):
            return False  # "Song - Live" on a live album is the album's word, not a rename
        from core.library2.metadata_overrides import get_field_overrides
        if 'title' in get_field_overrides(conn, entity_type='track', entity_id=int(row["id"])):
            return False
        from core.library2 import locks
        if locks.blocks_entity('track', row["id"], 'metadata', 'Version title heal', conn=conn):
            return False
        if _has_table(conn) and conn.execute(
                "SELECT 1 FROM lib2_title_heals WHERE track_id=? AND undone_at IS NOT NULL",
                (int(row["id"]),)).fetchone():
            return False  # the user undid one: the file never wins again
        new_title = str(file_title).strip()
        from core.library2.field_history import refused
        if refused(conn, 'track', row["id"], 'title', new_title):
            return False  # taken back elsewhere, the file still has the wrong name
        cur = conn.execute(
            "UPDATE lib2_tracks SET title=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND title=?",
            (new_title, int(row["id"]), row["title"]))
        if not cur.rowcount:
            return False
        ensure_title_heals_schema(conn.cursor())
        conn.execute("INSERT INTO lib2_title_heals(track_id, file_id, old_title, new_title) VALUES(?,?,?,?)",
                     (int(row["id"]), int(file_id), row["title"], new_title))
        logger.info("track %s takes its file's title back: %r -> %r", row["id"], row["title"], new_title)
        return True
    except Exception as exc:  # noqa: BLE001 - unsure: the title stays
        logger.debug("version title heal for file %s skipped: %s", file_id, exc)
        return False


def list_title_heals(conn: Any, *, track_ids: Optional[List[int]] = None,
                     limit: int = 200) -> List[Dict[str, Any]]:
    """the heals, newest first, optionally for some tracks"""
    if not _has_table(conn):
        return []
    where, params = "", []
    if track_ids:
        ids = [int(t) for t in track_ids]
        where = f" WHERE track_id IN ({','.join('?' for _ in ids)})"
        params = ids
    rows = conn.execute(
        "SELECT id, track_id, file_id, old_title, new_title, healed_at, undone_at FROM lib2_title_heals"
        f"{where} ORDER BY id DESC LIMIT ?", (*params, int(limit))).fetchall()
    return [{"id": r[0], "track_id": r[1], "file_id": r[2], "old_title": r[3], "new_title": r[4],
             "healed_at": r[5], "undone_at": r[6]} for r in rows]


def undo_title_heal(conn: Any, heal_id: int) -> Dict[str, Any]:
    """put the old title back and hold it there. the title only goes back
    when nothing renamed the track since. does not commit."""
    if not _has_table(conn):
        return {"success": False, "error": "No such title change"}
    heal = conn.execute("SELECT track_id, old_title, new_title, undone_at FROM lib2_title_heals WHERE id=?",
                        (int(heal_id),)).fetchone()
    if heal is None:
        return {"success": False, "error": "No such title change"}
    if heal[3] is not None:
        return {"success": False, "error": "Already undone"}
    cur = conn.execute("UPDATE lib2_tracks SET title=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND title=?",
                       (heal[1], int(heal[0]), heal[2]))
    if not cur.rowcount:
        return {"success": False, "error": "The title changed since, nothing to undo"}
    conn.execute("UPDATE lib2_title_heals SET undone_at=CURRENT_TIMESTAMP WHERE id=?", (int(heal_id),))
    return {"success": True, "track_id": int(heal[0]), "title": heal[1]}
