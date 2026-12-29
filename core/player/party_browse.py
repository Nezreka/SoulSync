"""the host's artists and albums, for a guest who may ask for songs (#3121).

only where core/player/party_links.py says a guest may look, and only what
the host may play: runs as the link's visitor, so the library, the hidden
libraries and the explicit rule are the host's.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

PER_PAGE = 60
_OWNED = ("EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id = t.id "
          "WHERE t.album_id = al.id AND COALESCE(f.file_state, 'active') = 'active')")


def _heard(conn, kind: str, ids) -> set:
    from core.profile_visibility import visible_ids
    return visible_ids(kind, ids, music_conn=conn, require_owned=True)


def artists(conn, page: int = 1) -> Dict[str, Any]:
    """by name, ``PER_PAGE`` at a time, each with the cover of one of their albums"""
    from core.library2.queries import list_artists
    page = max(1, min(int(page), 10_000))
    rows, total = list_artists(conn, page=page, limit=PER_PAGE, include_size=False)
    ok = _heard(conn, "artist", [r["id"] for r in rows])
    out = [{"id": int(r["id"]), "name": r["name"] or ""} for r in rows if r["id"] in ok]
    covers = _covers(conn, [a["id"] for a in out])
    return {"artists": [{**a, "album_id": covers.get(a["id"])} for a in out], "page": page,
            "more": page * PER_PAGE < total}


def _covers(conn, ids: List[int]) -> Dict[int, int]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {int(r[0]): int(r[1]) for r in conn.execute(
        f"SELECT al.primary_artist_id, MAX(al.id) FROM lib2_albums al WHERE al.primary_artist_id IN ({marks}) "  # noqa: S608
        f"AND {_OWNED} GROUP BY al.primary_artist_id", tuple(ids)).fetchall()}


def _artist(conn, artist_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute("SELECT id, name FROM lib2_artists WHERE id = ?", (int(artist_id),)).fetchone()
    return {"id": int(row[0]), "name": row[1] or ""} if row and _heard(conn, "artist", [int(row[0])]) else None


def albums_of(conn, artist_id: int) -> Optional[Dict[str, Any]]:
    """someone's releases with a song here, the newest first"""
    artist = _artist(conn, artist_id)
    if artist is None:
        return None
    rows = conn.execute(f"SELECT al.id, al.title, al.year FROM lib2_albums al WHERE al.primary_artist_id = ? AND {_OWNED} "  # noqa: S608
                        "ORDER BY COALESCE(al.year, 0) DESC, al.title COLLATE NOCASE LIMIT 300",
                        (artist["id"],)).fetchall()
    ok = _heard(conn, "album", [int(r[0]) for r in rows])
    return {"artist": artist, "albums": [{"id": int(r[0]), "title": r[1] or "", "year": r[2], "artist": artist["name"]}
                                         for r in rows if int(r[0]) in ok]}


def songs_on(conn, album_id: int) -> Optional[Dict[str, Any]]:
    """an album and the ids of its songs, in its order. songs_of settles which play"""
    row = conn.execute("SELECT al.id, al.title, al.year, ar.id, ar.name FROM lib2_albums al "
                       "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id = ?",
                       (int(album_id),)).fetchone()
    if row is None or not _heard(conn, "album", [int(row[0])]):
        return None
    ids = [int(r[0]) for r in conn.execute(
        "SELECT id FROM lib2_tracks WHERE album_id = ? ORDER BY COALESCE(disc_number, 1), COALESCE(track_number, 9999), id",
        (int(album_id),)).fetchall()]
    return {"album": {"id": int(row[0]), "title": row[1] or "", "year": row[2], "artist": row[4] or "",
                      "artist_id": row[3]}, "ids": ids}


__all__ = ["artists", "albums_of", "songs_on", "PER_PAGE"]
