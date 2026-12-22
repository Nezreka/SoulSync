"""Albums filed under an album folder's name instead of an artist (#2930).

"[1984] Forever Young" was read as the artist (``core/text/release_folder.py``
says how it no longer is) and Alphaville's album went to it, in the library
and in every file's album artist tag. The songs kept their own artist, so the
albums can be put back: each one to the artist its songs name, or to Various
Artists when they name many and none leads.

``plan`` proposes, ``apply`` moves one album. The album row itself moves (its
cover, ids, edition and quality profile stay with it) and joins the artist's
release of the same name when there is one; the songs keep their own credits.
The files follow through Re-tag and Reorganize, by the caller.
"""

from __future__ import annotations

from collections import Counter
from contextlib import closing
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.text.release_folder import names_a_release, names_a_release_sql
from utils.logging_config import get_logger

logger = get_logger("library2.folder_artists")

#: the part of an album's songs one artist must lead for it to be theirs
LEAD_SHARE = 0.6
#: from this many different leads on, an album nobody leads is a compilation
COMPILATION_LEADS = 3

VARIOUS = "Various Artists"


def file_ids(conn: Any) -> List[int]:
    """the files of every album filed under an album folder's name"""
    return [int(row[0]) for row in conn.execute(
        "SELECT f.id FROM lib2_artists ar"
        " JOIN lib2_albums al ON al.primary_artist_id = ar.id"
        " JOIN lib2_tracks t ON t.album_id = al.id"
        " JOIN lib2_track_files f ON f.track_id = t.id"
        f" WHERE {names_a_release_sql('ar.name')} ORDER BY al.id, f.id").fetchall()]


def whose_album(leads: Iterable[str]) -> Optional[str]:
    """the artist an album belongs to, from the artist each of its songs names
    first; None when they don't settle it (two artists, half each)"""
    names: Dict[str, str] = {}
    votes: Counter = Counter()
    for lead in leads:
        name = str(lead or "").strip()
        if name:
            votes[name.casefold()] += 1
            names.setdefault(name.casefold(), name)
    if not votes:
        return None
    first, count = votes.most_common(1)[0]
    if count >= LEAD_SHARE * sum(votes.values()):
        return names[first]
    return VARIOUS if len(votes) >= COMPILATION_LEADS else None


def plan(conn: Any, subjects: Iterable[Dict[str, Any]],
         identify: Callable[[Dict[str, Any]], str]) -> List[Dict[str, Any]]:
    """one proposal per album in ``subjects`` (the files' maintenance subjects).
    ``identify`` names the artist of a song whose own credit is no artist
    either ('' when nothing does)."""
    from core.library2.release_artist_repair import _credit_lead
    albums: Dict[int, List[Dict[str, Any]]] = {}
    for subject in subjects:
        if names_a_release(subject.get("album_artist_name")):
            albums.setdefault(int(subject["album_id"]), []).append(subject)
    proposals = []
    for album_id, songs in albums.items():
        performers: Dict[int, str] = {}
        repaired: Dict[str, str] = {}
        for song in songs:
            track_id = int(song["track_id"])
            if track_id in performers:
                continue
            name = str(song.get("artist_name") or "").strip()
            if not name or names_a_release(name):
                name = identify(song)
                if name:
                    repaired[str(track_id)] = name
            performers[track_id] = name
        leads = [_credit_lead(conn, name) or name for name in performers.values() if name]
        target = whose_album(leads)
        # most of the album must have spoken: two songs of twelve decide nothing
        if target is None or len(leads) * 2 < len(performers):
            continue
        proposals.append({
            "album_id": album_id, "album_title": songs[0].get("album_title") or "",
            "current_artist": songs[0].get("album_artist_name") or "",
            "corrected_artist": target, "track_artists": repaired,
            "tracks": len(performers), "performers": [n for n, _ in Counter(leads).most_common(5)],
            "file_path": songs[0].get("path"), "album_image": songs[0].get("album_image"),
        })
    return proposals


def apply(db: Any, album_id: int, target: str, track_artists: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """file one album under ``target``, in the catalogue only. answers a fix
    result with ``track_ids``, whose files the caller hands on. safe to run
    again: an album already moved only answers its tracks."""
    from core.library2.artist_aliases import resolve_alias_group
    from core.library2.autolink import _find_or_create_artist
    from core.library2.release_artist_repair import _rehome, _various_artists_target
    from core.imports.compilation import is_various_artists_name
    target = str(target or "").strip()
    if not target or names_a_release(target):
        return {"success": False, "error": "The finding names no artist"}
    with closing(db._get_connection()) as conn:
        try:
            album = conn.execute(
                "SELECT al.id, al.title, al.spotify_id, al.primary_artist_id, ar.name AS artist_name"
                " FROM lib2_albums al LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id"
                " WHERE al.id=?", (int(album_id),)).fetchone()
            if album is None:
                return {"success": False, "error": "The album is no longer in the library"}
            track_ids = [int(r[0]) for r in conn.execute(
                "SELECT id FROM lib2_tracks WHERE album_id=?", (int(album_id),)).fetchall()]
            files = [int(r[0]) for r in conn.execute(
                "SELECT f.id FROM lib2_track_files f JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE t.album_id=?", (int(album_id),)).fetchall()]
            if names_a_release(album["artist_name"]):
                wrong = int(album["primary_artist_id"])
                if is_various_artists_name(target):
                    target = _various_artists_target(conn)
                target_id = _find_or_create_artist(conn, target)
                target_id = int((resolve_alias_group(conn, int(target_id)) or [target_id])[0])
                _credit_songs(conn, track_ids, wrong, str(album["artist_name"]), track_artists or {}, target,
                              _find_or_create_artist)
                _rehome(conn, album, [wrong], target_id, "")
                conn.execute("DELETE FROM lib2_album_artists WHERE artist_id=? AND album_id IN"
                             " (SELECT id FROM lib2_albums WHERE primary_artist_id=?)", (wrong, target_id))
                _drop_if_empty(conn, wrong)
                conn.commit()
                # joined to the artist's own copy of the album, a song's files
                # hang off that copy's track now
                track_ids = sorted({int(r[0]) for r in conn.execute(
                    f"SELECT track_id FROM lib2_track_files WHERE id IN ({','.join(map(str, files))})").fetchall()})
                logger.info("%r was filed under %r, its songs say %r", album["title"], album["artist_name"], target)
        except Exception as exc:  # noqa: BLE001 - this album stays where it is
            conn.rollback()
            logger.warning("album %s not moved to %s: %s", album_id, target, exc)
            return {"success": False, "error": f"Re-filing failed: {exc}"}
    return {"success": True, "action": "identified_artist", "message": f"Filed under {target}",
            "track_ids": track_ids, "library_v2_recompute_wanted": True}


def _credit_songs(conn: Any, track_ids: List[int], wrong: int, wrong_name: str, track_artists: Dict[str, str],
                  target: str, find_artist: Callable) -> None:
    """no song keeps the folder's name as a performer: its own artist when it
    is known, else the album's"""
    from core.imports.compilation import is_various_artists_name
    for track_id in track_ids:
        name = str(track_artists.get(str(track_id)) or "").strip()
        held = conn.execute("SELECT 1 FROM lib2_track_artists WHERE track_id=? AND artist_id=?",
                            (track_id, wrong)).fetchone()
        if held is not None:
            conn.execute("DELETE FROM lib2_track_artists WHERE track_id=? AND artist_id=?", (track_id, wrong))
            others = conn.execute("SELECT 1 FROM lib2_track_artists WHERE track_id=? LIMIT 1",
                                  (track_id,)).fetchone()
            name = name or ("" if others or is_various_artists_name(target) else target)
            if name:
                conn.execute("INSERT OR IGNORE INTO lib2_track_artists(track_id, artist_id, role, position)"
                             " VALUES(?, ?, 'primary', 0)", (track_id, int(find_artist(conn, name))))
        conn.execute("UPDATE lib2_tracks SET track_artist=? WHERE id=? AND track_artist=?",
                     (name or None, track_id, wrong_name))


def _drop_if_empty(conn: Any, artist_id: int) -> bool:
    """the name that was never an artist goes with its last album, and with
    it whatever a provider matched to it"""
    if conn.execute(
            "SELECT 1 WHERE EXISTS(SELECT 1 FROM lib2_albums WHERE primary_artist_id=?)"
            " OR EXISTS(SELECT 1 FROM lib2_album_artists WHERE artist_id=?)"
            " OR EXISTS(SELECT 1 FROM lib2_track_artists WHERE artist_id=?)"
            " OR EXISTS(SELECT 1 FROM lib2_artists WHERE canonical_artist_id=?)",
            (artist_id,) * 4).fetchone():
        return False
    conn.execute("DELETE FROM lib2_monitor_rules WHERE entity_type='artist' AND entity_id=?", (artist_id,))
    conn.execute("DELETE FROM lib2_artists WHERE id=?", (artist_id,))
    return True


__all__ = ["apply", "file_ids", "plan", "whose_album"]
