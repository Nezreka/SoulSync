"""the albums and artists a profile marked as favorites, in the library or not.

the mark is the music apps' own star (core/subsonic/store), so one set in a
music app shows in the player and the other way round. a favorite is only
that: it wishes for nothing and follows nobody. what isn't in the library
stays listed and says so, and the page offers to get it.

a music app can star an album or artist the library has never heard of (its
catalogue, core/subsonic/catalogue). once the library has it the favorite is
the library's: found by the artist and the title, and listed once.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.music_favorites")

ALBUM, ARTIST = "album", "artist"
KINDS = (ALBUM, ARTIST)
_STAR = {ALBUM: "al", ARTIST: "ar"}
_CATALOGUE = {ALBUM: "xal", ARTIST: "xar"}
_TABLE = {ALBUM: "lib2_albums", ARTIST: "lib2_artists"}


class FavoriteError(ValueError):
    """a sentence for the person"""


def _chunks(ids: List[int], size: int = 500) -> Iterable[List[int]]:
    for i in range(0, len(ids), size):
        yield ids[i:i + size]


def _marks(ids: List[int]) -> str:
    return ",".join("?" for _ in ids)


def ids(db: Any, profile_id: int) -> Dict[str, List[int]]:
    """{album, artist}: what's marked, by library id: what a star button reads"""
    from core.subsonic import store
    stars = store.stars(db, profile_id)
    return {kind: [int(s["item_id"]) for s in stars if s["kind"] == _STAR[kind]] for kind in KINDS}


def put(db: Any, profile_id: int, kind: Any, item_id: Any, on: bool, *, catalogue: bool = False) -> None:
    """mark it or take the mark away. a mark on something that isn't there
    raises LookupError; taking one away always works"""
    from core.subsonic import catalogue as C
    from core.subsonic import store
    if kind not in KINDS:
        raise FavoriteError("Only albums and artists can be favorites here.")
    try:
        number = int(item_id)
    except (TypeError, ValueError):
        raise FavoriteError("Which one?") from None
    if on:
        if catalogue:
            there = C.get(db, kind, number) is not None
        else:
            with closing(db._get_connection()) as conn:
                there = conn.execute(f"SELECT 1 FROM {_TABLE[kind]} WHERE id = ?", (number,)).fetchone() is not None
        if not there:
            raise LookupError(kind)
    (store.star if on else store.unstar)(db, profile_id, (_CATALOGUE if catalogue else _STAR)[kind], number)
    from core.discovery import favorite_seeds
    favorite_seeds.clear_cache()


def _visible(conn: Any, kind: str, wanted: List[int]) -> Set[int]:
    """the ones this profile may see: its library, and its explicit rule"""
    from core.library2.sql_util import entity_visible
    from core.profile_visibility import explicit_hidden
    hidden = explicit_hidden(kind, wanted, music_conn=conn)
    return {i for i in wanted if i not in hidden and entity_visible(conn, kind, i)}


def _albums(conn: Any, wanted: List[int]) -> Dict[int, Dict[str, Any]]:
    from core.library2.release_calendar import cover_for
    from core.library2.sql_util import owned_sql
    out: Dict[int, Dict[str, Any]] = {}
    for chunk in _chunks(wanted):
        for r in conn.execute(
                f"SELECT al.id, al.title, ar.id, ar.name, al.year, al.release_date, al.album_type, al.image_url, "
                f"       al.musicbrainz_release_group_id, al.explicit, "
                f"       CASE WHEN {owned_sql('album', 'al')} THEN 1 ELSE 0 END "
                f"FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                f"WHERE al.id IN ({_marks(chunk)})", chunk):
            out[int(r[0])] = {
                "id": int(r[0]), "title": r[1], "artist_id": int(r[2]), "artist": r[3], "year": r[4],
                "release_date": r[5], "type": str(r[6] or "album").lower(), "explicit": r[9],
                "image_url": f"/api/library/v2/artwork/album/{int(r[0])}?size=thumb" if r[10] else None,
                "remote_image_url": None if r[10] else cover_for(r[7], r[8]),
                "here": bool(r[10])}
    return out


def _artists(conn: Any, wanted: List[int]) -> Dict[int, Dict[str, Any]]:
    from core.library2.sql_util import owned_sql
    out: Dict[int, Dict[str, Any]] = {}
    for chunk in _chunks(wanted):
        for r in conn.execute(
                f"SELECT ar.id, ar.name, ar.image_url, "
                f"  (SELECT COUNT(*) FROM lib2_albums al WHERE al.primary_artist_id = ar.id AND {owned_sql('album', 'al')}) "
                f"FROM lib2_artists ar WHERE ar.id IN ({_marks(chunk)})", chunk):
            out[int(r[0])] = {
                "id": int(r[0]), "name": r[1], "albums": int(r[3]), "here": bool(r[3]),
                "image_url": f"/api/library/v2/artwork/artist/{int(r[0])}?size=thumb",
                "remote_image_url": r[2]}
    return out


def _library_artist(conn: Any, linked: Dict[str, int], provider_id: Any, name: Any) -> Optional[int]:
    if str(provider_id or "") in linked:
        return linked[str(provider_id)]
    from core.library2.artist_lookup import artist_ids_named
    named = artist_ids_named(conn, name)
    return named[0] if len(named) == 1 else None   # two of one name: neither is surely the one


def _library_album(conn: Any, artist_id: Optional[int], title: Any) -> Optional[int]:
    from core.library2.importer import release_title_key
    if artist_id is None:
        return None
    key = release_title_key(str(title or ""))
    for album_id, name in conn.execute(
            "SELECT id, title FROM lib2_albums WHERE primary_artist_id = ? ORDER BY id", (artist_id,)):
        if key and release_title_key(name) == key:
            return int(album_id)
    return None


def _from_the_catalogue(db: Any, conn: Any, kind: str, stars: List[Dict[str, Any]]
                        ) -> List[Tuple[Dict[str, Any], Optional[int]]]:
    """(the catalogue's row, the library id it turned out to be) per star"""
    from core.subsonic import catalogue as C
    rows = [r for r in (C.get(db, kind, s["item_id"]) for s in stars) if r]
    who = "provider_id" if kind == ARTIST else "artist_provider_id"
    linked = C.library_links(db, [r[who] for r in rows if r[who]])
    out = []
    for row in rows:
        artist = _library_artist(conn, linked, row[who], row["name"] if kind == ARTIST else row["artist_name"])
        out.append((row, artist if kind == ARTIST else _library_album(conn, artist, row["name"])))
    return out


def _outside(kind: str, row: Dict[str, Any]) -> Dict[str, Any]:
    """a favorite the library has never heard of, in the page's shape"""
    shared = {"id": None, "catalogue_id": int(row["id"]), "here": False, "image_url": None,
              "remote_image_url": row["image_url"]}
    if kind == ARTIST:
        return {**shared, "name": row["name"], "albums": 0}
    day = str(row["release_date"] or "")
    return {**shared, "title": row["name"], "artist_id": None, "artist": row["artist_name"],
            "year": int(day[:4]) if day[:4].isdigit() else None, "release_date": day or None,
            "type": str(row["release_type"] or "album").lower(), "explicit": None}


def listed(db: Any, profile_id: int) -> Dict[str, List[Dict[str, Any]]]:
    """{albums, artists}, newest mark first. ``here``: in this profile's library"""
    from core.subsonic import store
    stars = store.stars(db, profile_id)
    out: Dict[str, List[Dict[str, Any]]] = {}
    with closing(db._get_connection()) as conn:
        for kind, read in ((ALBUM, _albums), (ARTIST, _artists)):
            mine = [s for s in stars if s["kind"] in (_STAR[kind], _CATALOGUE[kind])]
            try:
                found = {id(row): (row, lib) for row, lib in _from_the_catalogue(
                    db, conn, kind, [s for s in mine if s["kind"] == _CATALOGUE[kind]])}
            except sqlite3.Error as e:   # no catalogue yet: only the library's
                logger.debug("starred catalogue %ss not read: %s", kind, e)
                found = {}
            outside = {int(row["id"]): (row, lib) for row, lib in found.values()}
            library = [int(s["item_id"]) for s in mine if s["kind"] == _STAR[kind]]
            library += [lib for _, lib in outside.values() if lib is not None]
            library = list(dict.fromkeys(library))
            seen = _visible(conn, kind, library)
            facts = read(conn, [i for i in library if i in seen])
            entries, shown = [], set()
            for star in mine:
                number = int(star["item_id"])
                if star["kind"] == _CATALOGUE[kind]:
                    if number not in outside:
                        continue
                    row, lib = outside[number]
                    if lib is None:
                        entries.append({**_outside(kind, row), "starred_at": star["starred_at"]})
                        continue
                    number = lib
                if number in facts and number not in shown:
                    shown.add(number)
                    entries.append({**facts[number], "starred_at": star["starred_at"]})
            out[f"{kind}s"] = entries
    return out


def catalogue_songs(db: Any, catalogue_id: int) -> Optional[Dict[str, Any]]:
    """an album the library has never heard of, with its songs, so it can be
    asked for. None: no such album"""
    from core.subsonic import catalogue as C
    row = C.get(db, ALBUM, catalogue_id)
    if not row:
        return None
    return {**_outside(ALBUM, row), "tracks": [
        {"title": t["title"], "artist": t.get("artist") or row["artist_name"], "track_number": t.get("track"),
         "disc_number": t.get("disc") or 1, "duration_ms": t.get("duration_ms")}
        for t in C.tracklist(db, row)]}


__all__ = ["ALBUM", "ARTIST", "FavoriteError", "KINDS", "catalogue_songs", "ids", "listed", "put"]
