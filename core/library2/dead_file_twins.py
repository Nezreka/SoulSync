"""A dead file whose song is right there.

A Dead File finding says a song lost its file. Often it didn't: the file was
renamed outside SoulSync, or a media server's new id for it made the scan
adopt it as a second track beside the old one, and the old record is all
that's missing (Discord, Dec 17: thousands of Dead Files on a Navidrome
library that played every one of them).

Two shapes, told apart here:

- ``same_track``: the song's own track has another live file. The dead record
  is a spare record of where the file used to be.
- ``twin_track``: another track is the same song: same album (or an album of
  the same artist and the same name), same disc and track number, the same
  title letter for letter (colons, dashes and spaces aside), and a length
  within three seconds, the same byte size or the same content hash. Its file
  is on disk.

"Use the file that's there" settles either one: a spare record is dropped,
and a twin track folds into the dead record's track (the record people's
plays, ratings, playlists and likes hang on), its file moving over with it.
No file on disk is touched, ever. Anything less than one clear answer is left
alone: two candidates are a question, not an answer.
"""

from __future__ import annotations

import os
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.dead_file_twins")

#: lengths this close are the same recording
DURATION_SLACK_MS = 3000

SAME_TRACK = "same_track"
TWIN_TRACK = "twin_track"


def _key(text: Any) -> str:
    """letters and digits only, case folded"""
    return "".join(ch for ch in str(text or "").casefold() if ch.isalnum())


def _resolver(resolve: Optional[Callable[[str], Optional[str]]]):
    if resolve is not None:
        return resolve
    from core.library2.paths import resolve_lib2_path
    return lambda path: resolve_lib2_path(path)


def _dead_row(conn, file_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(
        """SELECT f.id, f.track_id, f.path, f.size, f.content_hash, f.owner_profile_id,
                  f.file_state, t.album_id, t.title, t.track_number,
                  COALESCE(t.disc_number, 1) AS disc, t.duration,
                  al.primary_artist_id, al.title AS album_title,
                  COALESCE(al.release_date, al.year) AS album_year
             FROM lib2_track_files f
             JOIN lib2_tracks t ON t.id = f.track_id
             LEFT JOIN lib2_albums al ON al.id = t.album_id
            WHERE f.id = ?""", (int(file_id),)).fetchone()
    return dict(row) if row else None


def _close(a: Any, b: Any, slack: int) -> bool:
    try:
        first, second = int(a or 0), int(b or 0)
    except (TypeError, ValueError):
        return False
    return first > 0 and second > 0 and abs(first - second) <= slack


def _same_bytes(dead: Dict[str, Any], live: Dict[str, Any]) -> bool:
    if dead.get("content_hash") and dead.get("content_hash") == live.get("content_hash"):
        return True
    try:
        return int(dead.get("size") or 0) > 0 and int(dead["size"]) == int(live.get("size") or 0)
    except (TypeError, ValueError):
        return False


def _year(value: Any) -> Optional[str]:
    text = str(value or "")[:4]
    return text if text.isdigit() and text != "0000" else None


def _twin_albums(conn, dead: Dict[str, Any]) -> List[int]:
    """the dead track's album, and the artist's other albums of the same name
    (a scan that adopted the file may have filed it under a new album row).
    one of another year is another release of that name (#2110: weezer's
    "weezer" of 1994 and 2008), never a twin"""
    albums = [int(dead["album_id"])] if dead.get("album_id") is not None else []
    want = _key(dead.get("album_title"))
    year = _year(dead.get("album_year"))
    if dead.get("primary_artist_id") is not None and want:
        for row in conn.execute(
                "SELECT id, title, COALESCE(release_date, year) AS year FROM lib2_albums"
                " WHERE primary_artist_id=? AND id<>?",
                (int(dead["primary_artist_id"]), int(dead.get("album_id") or 0))):
            other = _year(row["year"])
            if _key(row["title"]) == want and not (year and other and year != other):
                albums.append(int(row["id"]))
    return albums


def find_live_twin(conn, file_id: int, *, resolve=None, strict: bool = False,
                   known_absent: bool = False) -> Optional[Dict[str, Any]]:
    """Where the dead record's song is on disk now, or None.

    ``strict`` is the scan's rule for doing it by itself: a twin track needs
    the track number to agree, not just the bytes. ``known_absent``: the
    caller just failed to resolve the record (the scan), so it isn't asked
    again. Reads only."""
    resolve = _resolver(resolve)
    dead = _dead_row(conn, file_id)
    if not dead or dead.get("track_id") is None or dead.get("file_state") == "deleted":
        return None
    if not known_absent and dead.get("path") and resolve(str(dead["path"])):
        return None    # not dead: it resolves
    for other in conn.execute(
            "SELECT id, path FROM lib2_track_files WHERE track_id=? AND id<>?"
            " AND COALESCE(file_state,'active')='active' AND TRIM(COALESCE(path,''))<>''"
            " ORDER BY is_primary DESC, id", (int(dead["track_id"]), int(dead["id"]))):
        real = resolve(str(other["path"]))
        if real:
            return {"kind": SAME_TRACK, "file_id": int(other["id"]),
                    "track_id": int(dead["track_id"]), "path": other["path"], "live_path": real}
    title = _key(dead.get("title"))
    albums = _twin_albums(conn, dead)
    if not title or not albums:
        return None
    marks = ",".join("?" * len(albums))
    found: Dict[int, Dict[str, Any]] = {}
    for track in conn.execute(
            f"SELECT id, title, track_number, COALESCE(disc_number,1) AS disc, duration"
            f" FROM lib2_tracks WHERE album_id IN ({marks}) AND id<>?",
            (*albums, int(dead["track_id"]))):
        if _key(track["title"]) != title or int(track["disc"]) != int(dead["disc"]):
            continue
        numbered = (dead.get("track_number") is not None
                    and track["track_number"] == dead["track_number"])
        if strict and not numbered:
            continue
        if (dead.get("track_number") is not None and track["track_number"] is not None
                and not numbered):
            continue
        for live in conn.execute(
                "SELECT id, path, size, content_hash, owner_profile_id FROM lib2_track_files"
                " WHERE track_id=? AND COALESCE(file_state,'active')='active'"
                " AND TRIM(COALESCE(path,''))<>'' ORDER BY is_primary DESC, id",
                (int(track["id"]),)):
            live = dict(live)
            if live["owner_profile_id"] != dead["owner_profile_id"]:
                continue
            same = _same_bytes(dead, live)
            if not (same or (numbered and _close(track["duration"], dead.get("duration"),
                                                 DURATION_SLACK_MS))):
                continue
            real = resolve(str(live["path"]))
            if real:
                found.setdefault(int(track["id"]), {
                    "kind": TWIN_TRACK, "file_id": int(live["id"]), "track_id": int(track["id"]),
                    "path": live["path"], "live_path": real})
                break
    if len(found) != 1:
        return None
    return next(iter(found.values()))


def where_looked(stored: Any, config_manager: Any = None) -> List[str]:
    """The absolute places a stored path names: the path itself when it is
    absolute, else under each library folder. For a person reading a Dead
    File finding, not for opening anything."""
    text = str(stored or "")
    if not text:
        return []
    if os.path.isabs(text) or text[1:3] in (":\\", ":/"):
        return [text]
    try:
        from core.library2.paths import _library_base_dirs
        bases = _library_base_dirs(config_manager)
    except Exception:  # noqa: BLE001 - a display helper never raises
        bases = []
    parts = [p for p in text.replace("\\", "/").split("/") if p]
    return [os.path.join(base, *parts) for base in bases][:3] or [text]


def _fold_twin_track(conn, keep_id: int, twin_id: int) -> None:
    """the twin track's files and everything hanging off it, onto the track
    that keeps the record. does not commit"""
    from core.library2.catalogue_duplicates import _adopt_gaps
    from core.library2.dedup_repair import _carry_folded_track, _delete_placeholder_track
    from core.library2.track_files import elect_primary_file

    cursor = conn.cursor()
    rows = {int(r["id"]): dict(r) for r in conn.execute(
        "SELECT * FROM lib2_tracks WHERE id IN (?,?)", (keep_id, twin_id))}
    if keep_id not in rows or twin_id not in rows:
        raise ValueError("a track of the pair is gone")
    cursor.execute(
        "UPDATE lib2_track_files SET track_id=?, primary_manual=0, updated_at=CURRENT_TIMESTAMP"
        " WHERE track_id=? AND COALESCE(file_state,'active')<>'deleted'", (keep_id, twin_id))
    try:
        # ids, genres and the like the twin knew and the kept track did not
        _adopt_gaps(conn, "lib2_tracks", rows[twin_id], rows[keep_id])
    except Exception as exc:  # noqa: BLE001 - a gap left open is not worth the fold
        logger.debug("dead file twin: gaps not filled from %s: %s", twin_id, exc)
    _carry_folded_track(conn, twin_id, keep_id)
    cursor.execute("DELETE FROM lib2_media_server_mappings WHERE entity_type='track' AND entity_id=?",
                   (twin_id,))
    cursor.execute("DELETE FROM lib2_track_files WHERE track_id=?", (twin_id,))
    cursor.execute("DELETE FROM lib2_track_artists WHERE track_id=?", (twin_id,))
    _delete_placeholder_track(cursor, twin_id)
    elect_primary_file(conn, keep_id)


def settle(conn, file_id: int, twin: Dict[str, Any]) -> str:
    """Use the file that's there. Does not commit. Returns what was done:
    ``dropped_spare_record`` or ``folded_twin``."""
    from core.library2.track_files import elect_primary_file, set_file_state

    dead = _dead_row(conn, file_id)
    if not dead:
        raise ValueError("the record is gone")
    set_file_state(conn, int(file_id), "deleted")
    if twin["kind"] == SAME_TRACK:
        elect_primary_file(conn, int(dead["track_id"]))
        return "dropped_spare_record"
    _fold_twin_track(conn, int(dead["track_id"]), int(twin["track_id"]))
    return "folded_twin"


def _found_again(database, file_id: int, resolve) -> Optional[Dict[str, Any]]:
    """the record resolves now (a renamed file a fallback finds): it names
    that file from now on and is live again"""
    from core.library2.path_drift import follow_found_paths
    from core.library2.track_files import set_file_state
    with closing(database._get_connection()) as conn:
        row = conn.execute("SELECT id, path, file_state FROM lib2_track_files WHERE id=?",
                           (int(file_id),)).fetchone()
    if not row or not row["path"]:
        return None
    found = resolve(str(row["path"]))
    if not found:
        return None
    moved = follow_found_paths(database, [{"id": int(row["id"]), "path": row["path"],
                                           "_found": found}])
    with closing(database._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET missing_scan_count=0, missing_since=NULL"
                     " WHERE id=?", (int(file_id),))
        if row["file_state"] != "active":
            set_file_state(conn, int(file_id), "active")
        conn.commit()
    return {"success": True, "action": "found_again", "live_path": found,
            "path": moved.get(int(file_id), row["path"]),
            "message": f"The file is there, at {found}. The record points at it now."}


def use_live_file(database, file_id: int, *, resolve=None) -> Dict[str, Any]:
    """The Dead File finding's "Use the file that's there", one record."""
    resolve = _resolver(resolve)
    again = _found_again(database, int(file_id), resolve)
    if again:
        _notify([int(file_id)])
        return again
    with closing(database._get_connection()) as conn:
        twin = find_live_twin(conn, int(file_id), resolve=resolve, known_absent=True)
        if not twin:
            return {"success": False, "error": (
                "No other copy of this song was found on disk, so there is nothing to "
                "point it at. Re-download or remove it instead.")}
        try:
            action = settle(conn, int(file_id), twin)
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            logger.error("dead file %s: using the live file failed: %s", file_id, exc, exc_info=True)
            return {"success": False, "error": str(exc)}
    _notify([int(file_id), int(twin["file_id"])])
    message = ("The old record is gone; the song keeps the file it has at "
               f"{twin['live_path']}." if action == "dropped_spare_record" else
               f"Now one song, using the file at {twin['live_path']}. Plays, ratings and "
               "playlists stay with it. No file was moved or deleted.")
    return {"success": True, "action": action, "live_path": twin["live_path"],
            "track_id": int(twin["track_id"]), "message": message}


def settle_unambiguous(database, rows: Iterable[Dict[str, Any]], *, resolve=None,
                       root_healthy=None) -> Dict[int, str]:
    """The scan's pass: every absent record with one clear live twin is
    settled by itself (``strict``: the track number has to agree). Only where
    the record's own library folder can be seen, so a drive that is away
    never folds anything. ``{file id: outcome}``."""
    if root_healthy is None:
        from core.library2.paths import missing_path_root_is_healthy
        root_healthy = missing_path_root_is_healthy
    done: Dict[int, str] = {}
    touched: List[int] = []
    with closing(database._get_connection()) as conn:
        for row in rows:
            if row.get("track_id") is None or not root_healthy(row.get("path")):
                continue
            try:
                twin = find_live_twin(conn, int(row["id"]), resolve=resolve, strict=True,
                                      known_absent=True)
                # a spare record beside a file the track keeps is a copy someone
                # deleted (a flac next to the kept mp3): the missing rules and
                # the wanted list own that, only a person drops it
                if not twin or twin["kind"] != TWIN_TRACK:
                    continue
                done[int(row["id"])] = settle(conn, int(row["id"]), twin)
                conn.commit()
                touched.extend((int(row["id"]), int(twin["file_id"])))
                logger.info("Library scan: %s is gone, the same song is at %s (%s)",
                            row.get("path"), twin["live_path"], done[int(row["id"])])
            except Exception as exc:  # noqa: BLE001 - one record never stops the scan
                conn.rollback()
                logger.warning("dead file twin: record %s not settled: %s", row.get("id"), exc)
    _notify(touched)
    return done


def _notify(file_ids: List[int]) -> None:
    """open Library pages refetch these files"""
    if not file_ids:
        return
    try:
        from core.library2.validation import notify_changes
        notify_changes(file_ids)
    except Exception:  # noqa: BLE001, S110 - pages refresh on their own timer too
        pass


__all__ = ["DURATION_SLACK_MS", "SAME_TRACK", "TWIN_TRACK", "find_live_twin", "settle",
           "settle_unambiguous", "use_live_file", "where_looked"]
