"""Map media-server identities onto the Library-v2 catalogue.

A server scan stamps its own IDs and technical observations onto the rows the
catalogue already has. A file it lists that the catalogue lacks (a ripped CD,
Lidarr, a copy into the music folder) is not written here either:
``adopt_scanned_file`` hands it to the import writer, like a finished
download. ``allow_create`` is reserved for that pipeline's shared helpers.

Three rules run through every upsert here:

**Match by the server id, fall back to identity, then stamp.** A rating key is
not stable — a library rescan hands out new ones, which is why the legacy code
carried a whole "ratingKey migrated" dance that copied enrichment onto a new
row. A catalogue row has its own id, so a changed rating key is nothing but a
new stamp on the row we already had.

**The server is only an identity/technical observer.** It may stamp its own id
and refresh track/disc number, duration, size and bitrate.  It does not create
catalogue or file ownership itself and does not replace provider/import metadata.
The exception is ``follow_played_file``: a known track whose own files are all
gone takes the file the server plays.

**A file is a row** (ADR-03). The server's path/size/bitrate land on
``lib2_track_files``, not on the track.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Any, Dict, Optional

from utils.logging_config import get_logger
from core.library2.media_mappings import (
    is_media_server_source,
    resolve_mapping as _resolve_mapping,
    upsert_mapping as _upsert_mapping,
)
from core.library2.track_files import elect_primary_file
from core.matching.recording_length import SAME_RECORDING_MS

logger = get_logger("library2.media_server_sync")


def scan_library_id(owner_profile_id: Any = None) -> str:
    """The server library a scan reads (#1199): '' for the shared one,
    ``own:<pid>`` for a profile's own. One catalogue row seen by both scans
    keeps both ids side by side instead of each scan overwriting the other's.
    Without an argument: the library the running scan was scoped to."""
    if owner_profile_id is None:
        from core.library_scope import _explicit_scope
        owner_profile_id = _explicit_scope.get()
    if isinstance(owner_profile_id, int) and not isinstance(owner_profile_id, bool):
        return f"own:{owner_profile_id}"
    return ""


def resolve_mapping(cursor: Any, entity_type: str, server_source: Any, server_id: Any):
    return _resolve_mapping(cursor, entity_type, server_source, server_id, scan_library_id())


def upsert_mapping(cursor: Any, entity_type: str, entity_id: int,
                   server_source: Any, server_id: Any, *, server_path: Optional[str] = None,
                   server_names: Optional[str] = None) -> None:
    _upsert_mapping(cursor, entity_type, entity_id, server_source, server_id,
                    scan_library_id(), server_path=server_path, server_names=server_names)


def _name_key(name: Any) -> str:
    from core.library2.importer import normalize_name

    return normalize_name(str(name or ""))


def _genres_json(obj: Any) -> Optional[str]:
    """The server's genre list as v2 stores it, or None when it sent none."""
    genres = []
    raw = getattr(obj, "genres", None)
    if raw:
        genres = [g.tag if hasattr(g, "tag") else str(g) for g in raw]
    genres = [str(g).strip() for g in genres if str(g).strip()]
    return json.dumps(genres) if genres else None


def _genre_owner(server_source: str) -> Optional[str]:
    """who the genres are recorded as written by (#2487). an import comes
    through here as "soulsync", but its genres are a provider's (spotify,
    deezer...), so it isn't stamped as a media server: left unowned, the way
    rows were before the order existed"""
    src = str(server_source or "").lower()
    return None if src in ("", "soulsync") else src


def _server_genres(cursor, table: str, entity_id: int, server_source: str,
                   genres_json: Optional[str]) -> Optional[str]:
    """#2487: the server's genres as this row would take them. with a genre
    source order set they don't replace genres a ranked provider wrote (a
    server ranks after every provider), and unified names apply here too"""
    if genres_json is None:
        return None
    from core.library2.genre_source import genres_for_write
    return genres_for_write(cursor, table, entity_id, _genre_owner(server_source), genres_json)


def _unified(genres_json: Optional[str]) -> Optional[str]:
    if genres_json is None:
        return None
    from core.library2.genre_source import unify, unify_on
    return json.dumps(unify(json.loads(genres_json))) if unify_on() else genres_json


def _has_genres_source(cursor, table: str) -> bool:
    return any(r[1] == "genres_source"
               for r in cursor.execute(f"PRAGMA table_info({table})").fetchall())


def _held(cursor, entity_type: str, entity_id: int) -> bool:
    """#2046: a reviewed and locked row keeps its name, year, art and genres
    when an import lands on it. It is still mapped to the server, like any
    row a scan stamps."""
    from core.library2 import locks
    return locks.blocks(entity_type, entity_id, "metadata", "Import",
                        conn=getattr(cursor, "connection", None))


def _own_title(cursor, table: str, row_id: int, title: str) -> str:
    """the title an existing row gets: the incoming spelling, but its own when
    that is another version's. "Song" does not become of "Song (Instrumental)"
    (#2549), nor the other way round. a name somebody took back stays away"""
    from core.library2.field_history import refused
    from core.library2.version_words import names_another_version
    current = cursor.execute(f"SELECT title FROM {table} WHERE id=?", (row_id,)).fetchone()
    kind = "album" if table == "lib2_albums" else "track"
    return current[0] if current and (names_another_version(current[0], title)
                                      or refused(cursor, kind, row_id, "title", title)) else title


def upsert_artist(cursor, *, server_source: str, server_id: str, name: str,
                  image_url: Optional[str] = None,
                  genres_json: Optional[str] = None,
                  overwrite: bool = True,
                  allow_create: bool = False) -> Optional[int]:
    """The catalogue id for an artist the server reported.

    ``allow_create`` is exclusively for the successful import pipeline.  A
    normal media-server scan only stamps an existing row.
    """
    from core.library2.sql_util import owned_sql
    owned_artist = owned_sql('artist', 'lib2_artists')
    mapped_id = resolve_mapping(cursor, "artist", server_source, server_id)
    row = ((mapped_id,) if mapped_id is not None else cursor.execute(
        "SELECT id FROM lib2_artists WHERE server_source=? AND server_id=? AND (? OR "
        + owned_artist + ")",
        (server_source, str(server_id), allow_create),
    ).fetchone())
    if row is None:
        # A rescan re-keyed the artist, or the row came from an import/download.
        # Same artist either way — take it over and stamp the new id on it.
        candidates = cursor.execute(
            "SELECT id FROM lib2_artists "
            " WHERE name_key=? AND canonical_artist_id IS NULL "
            "   AND " + owned_artist +
            " ORDER BY id LIMIT 2",
            (_name_key(name),),
        ).fetchall()
        # A name-only match is safe only when it identifies one owned artist.
        row = candidates[0] if len(candidates) == 1 else None
    if row is None:
        if not allow_create:
            return None
        genres_json = _unified(genres_json)
        artist_id = int(cursor.execute(
            "INSERT INTO lib2_artists(name, name_key, sort_name, image_url, genres,"
            "                         server_source, server_id, monitored)"
            " VALUES(?,?,?,?,COALESCE(?, '[]'),?,?,0)",
            (name, _name_key(name), name, image_url, genres_json,
             server_source, str(server_id)),
        ).lastrowid)
        if genres_json is not None and _has_genres_source(cursor, "lib2_artists"):
            cursor.execute("UPDATE lib2_artists SET genres_source=? WHERE id=?",
                           (_genre_owner(server_source), artist_id))
        if is_media_server_source(server_source):
            upsert_mapping(cursor, "artist", artist_id, server_source, server_id)
        return artist_id
    artist_id = int(row[0])
    if not allow_create or _held(cursor, "artist", artist_id):
        upsert_mapping(cursor, "artist", artist_id, server_source, server_id)
        return artist_id
    from core.library2.artist_pictures import takes_picture
    if overwrite and not takes_picture(cursor.execute(
            "SELECT image_url FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()[0], server_source):
        image_url = None        # one of the person's own sources has it (#3027)
    image_set = (
        "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url "
        "WHEN image_url IS NULL OR image_url='' THEN COALESCE(?, image_url) "
        "ELSE image_url END"
        if not overwrite else
        "image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url "
        "ELSE COALESCE(NULLIF(?, ''), image_url) END"
    )
    # genres_locked: SoulSync's genre jobs settled these (upstream 8f97aafbb)
    genres_json = _server_genres(cursor, "lib2_artists", artist_id, server_source, genres_json)
    takes = ("COALESCE(genres_locked,0)=0 AND ? IS NOT NULL"
             + ("" if overwrite else " AND (genres IS NULL OR genres IN ('', '[]'))"))
    genres_set = f"genres=CASE WHEN {takes} THEN ? ELSE genres END"
    params = [genres_json, genres_json]
    if _has_genres_source(cursor, "lib2_artists"):
        # who wrote them, so the order can tell next time (#2487)
        genres_set += f", genres_source=CASE WHEN {takes} THEN ? ELSE genres_source END"
        params += [genres_json, _genre_owner(server_source)]
    cursor.execute(
        "UPDATE lib2_artists"
        "   SET name=?, name_key=?,"
        f"       {image_set},"
        f"       {genres_set},"
        "       server_source=?, server_id=?, updated_at=CURRENT_TIMESTAMP"
        " WHERE id=?",
        (name, _name_key(name), image_url, *params, server_source,
         str(server_id), artist_id),
    )
    if is_media_server_source(server_source):
        upsert_mapping(cursor, "artist", artist_id, server_source, server_id)
    return artist_id


def track_artist_references(track_obj: Any) -> list:
    """Native artist IDs explicitly reported on a song (OpenSubsonic/Jellyfin)."""
    raw = getattr(track_obj, '_data', None)
    if not isinstance(raw, dict):
        return []
    references = raw.get('ArtistItems') or raw.get('artists') or []
    if not isinstance(references, list):
        return []
    return [(str(item.get('Id') or item.get('id')), str(item.get('Name') or item.get('name')))
            for item in references if isinstance(item, dict)
            and (item.get('Id') or item.get('id')) and (item.get('Name') or item.get('name'))]


def recognize_track_artists(cursor: Any, track_id: int, track_obj: Any, server_source: str) -> None:
    """Stamp native IDs only onto the recognized recording's existing credits.

    Navidrome's album-artist listing omits featured-only artists, but song
    responses carry their IDs. Do not create credits or artists from a scan.
    """
    credits = cursor.execute(
        "SELECT a.id,a.name_key FROM lib2_track_artists ta JOIN lib2_artists a ON a.id=ta.artist_id "
        "WHERE ta.track_id=?", (track_id,),
    ).fetchall()
    for server_id, name in track_artist_references(track_obj):
        candidates = {row['id'] for row in credits if row['name_key'] == _name_key(name)}
        if len(candidates) == 1:
            upsert_mapping(cursor, 'artist', candidates.pop(), server_source, server_id)


def resolve_artist(cursor, server_source: str, server_id: Any) -> Optional[int]:
    mapped = resolve_mapping(cursor, "artist", server_source, server_id)
    if mapped is not None:
        return mapped
    row = cursor.execute(
        "SELECT id FROM lib2_artists WHERE server_source=? AND server_id=?",
        (server_source, str(server_id)),
    ).fetchone()
    return int(row[0]) if row else None


def resolve_album(cursor, server_source: str, server_id: Any) -> Optional[int]:
    mapped = resolve_mapping(cursor, "album", server_source, server_id)
    if mapped is not None:
        return mapped
    row = cursor.execute(
        "SELECT id FROM lib2_albums WHERE server_source=? AND server_id=?",
        (server_source, str(server_id)),
    ).fetchone()
    return int(row[0]) if row else None


def resolve_track(cursor, server_source: str, server_id: Any) -> Optional[int]:
    mapped = resolve_mapping(cursor, "track", server_source, server_id)
    if mapped is not None:
        return mapped
    row = cursor.execute(
        "SELECT id FROM lib2_tracks WHERE server_source=? AND server_id=?",
        (server_source, str(server_id)),
    ).fetchone()
    return int(row[0]) if row else None


_YEAR_TAIL = re.compile(r"\s*[\(\[]\s*(?:19|20)\d{2}\s*[\)\]]\s*$")


def _edition_key(title: Any) -> str:
    """an album title without its edition or year brackets: "X (10th
    Anniversary Edition)" and "X (2010)" are both "x". a real subtitle,
    live, disc or volume stays (wishlist.library_match's own rules)"""
    from core.wishlist.library_match import _strip_metadata_annotations
    text = _strip_metadata_annotations(str(title or ""))
    text = _YEAR_TAIL.sub("", text)
    return _name_key(text)


def _edition_fallback(cursor, server_source: str, server_id: Any, artist_id: int, title: str):
    """the server names the release another way than the catalogue (an
    edition or a year in brackets, #2535). only when exactly one of the
    artist's albums with files matches the title without them, and it isn't
    already the copy of another album on this server: two editions the
    server keeps apart never land on one row"""
    key = _edition_key(title)
    if not key:
        return None
    rows = cursor.execute(
        "SELECT id, title FROM lib2_albums"
        " WHERE primary_artist_id=?"
        "   AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f"
        "                ON f.track_id=t.id WHERE t.album_id=lib2_albums.id"
        "                  AND f.file_state='active' AND TRIM(f.path)<>'')",
        (artist_id,),
    ).fetchall()
    hits = [r for r in rows if _edition_key(r[1]) == key]
    if len(hits) != 1:
        return None
    taken = cursor.execute(
        "SELECT 1 FROM lib2_media_server_mappings WHERE entity_type='album'"
        " AND entity_id=? AND server_source=? AND server_id<>? LIMIT 1",
        (int(hits[0][0]), server_source, str(server_id)),
    ).fetchone()
    return None if taken else (hits[0][0],)


def _year_it_lacks(cursor, album_id: int, year) -> Optional[int]:
    """the server's year for an album that has none, None when it stays as it is.
    an album read off a server on another machine has no tags to get one from,
    so the scan is the only one who knows it (#3099). a year that is there
    stays, a locked album too, and one somebody took back doesn't return"""
    try:
        year = int(year or 0)
    except (TypeError, ValueError):
        return None
    row = cursor.execute("SELECT year FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
    if year <= 0 or row is None or row[0]:
        return None
    from core.library2.field_history import refused
    if refused(cursor, "album", album_id, "year", year) or _held(cursor, "album", album_id):
        return None
    return year


def upsert_album(cursor, *, server_source: str, server_id: str, artist_id: int,
                 title: str, year=None, image_url: Optional[str] = None,
                 genres_json: Optional[str] = None,
                 track_count=None, duration=None,
                 allow_create: bool = False,
                 title_fallback: bool = True) -> Optional[int]:
    """Map a server release; imports alone may create/own the row.

    ``title_fallback=False`` skips the (artist, title) match for a caller that
    already did it with more knowledge -- an import that carries a release id
    and has decided this is a different release of the same name (#1299).
    """
    from core.library2.alias_filing import filing_id
    artist_id = filing_id(cursor, artist_id)  # the server still says the alias's name (#2948)
    mapped_id = resolve_mapping(cursor, "album", server_source, server_id)
    row = ((mapped_id,) if mapped_id is not None else cursor.execute(
        "SELECT id FROM lib2_albums WHERE server_source=? AND server_id=? AND (? OR"
        " EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
        " WHERE t.album_id=lib2_albums.id AND f.file_state='active' AND TRIM(f.path)<>''))",
        (server_source, str(server_id), allow_create),
    ).fetchone())
    if row is None and title_fallback:
        candidates = cursor.execute(
            "SELECT id FROM lib2_albums"
            " WHERE primary_artist_id=? AND LOWER(title)=LOWER(?)"
            "   AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f"
            "                ON f.track_id=t.id WHERE t.album_id=lib2_albums.id"
            "                  AND f.file_state='active' AND TRIM(f.path)<>'')"
            " ORDER BY id LIMIT 2",
            (artist_id, title),
        ).fetchall()
        row = candidates[0] if len(candidates) == 1 else None
        if row is None and not candidates:
            row = _edition_fallback(cursor, server_source, server_id, artist_id, title)
    if row is None:
        if not allow_create:
            return None
        genres_json = _unified(genres_json)
        album_id = int(cursor.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title, year, image_url,"
            "                        genres, track_count, duration, origin,"
            "                        server_source, server_id)"
            " VALUES(?,?,?,?,COALESCE(?, '[]'),?,?, 'library', ?, ?)",
            (artist_id, title, year, image_url, genres_json, track_count, duration,
             server_source, str(server_id)),
        ).lastrowid)
        if genres_json is not None and _has_genres_source(cursor, "lib2_albums"):
            cursor.execute("UPDATE lib2_albums SET genres_source=? WHERE id=?",
                           (_genre_owner(server_source), album_id))
    else:
        album_id = int(row[0])
        if not allow_create or _held(cursor, "album", album_id):
            year = None if allow_create else _year_it_lacks(cursor, album_id, year)
            cursor.execute(
                "UPDATE lib2_albums SET year=COALESCE(?,year),"
                "track_count=COALESCE(?,track_count),"
                "duration=COALESCE(?,duration),"
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (year, track_count, duration, album_id))
            upsert_mapping(cursor, "album", album_id, server_source, server_id)
            return album_id
        genres_json = _server_genres(cursor, "lib2_albums", album_id, server_source, genres_json)
        takes = "COALESCE(genres_locked,0)=0 AND ? IS NOT NULL"
        genres_set = f"genres=CASE WHEN {takes} THEN ? ELSE genres END"
        params = [genres_json, genres_json]
        if _has_genres_source(cursor, "lib2_albums"):
            genres_set += f", genres_source=CASE WHEN {takes} THEN ? ELSE genres_source END"
            params += [genres_json, _genre_owner(server_source)]
        title = _own_title(cursor, "lib2_albums", album_id, title)
        cursor.execute(
            "UPDATE lib2_albums"
            "   SET primary_artist_id=?, title=?, year=COALESCE(NULLIF(year, 0), ?),"
            "       image_url=CASE WHEN COALESCE(art_locked,0)=1 THEN image_url "
            "                      ELSE COALESCE(NULLIF(?, ''), image_url) END,"
            f"       {genres_set},"
            "       track_count=COALESCE(?, track_count),"
            "       duration=COALESCE(?, duration),"
            "       origin='library', server_source=?, server_id=?,"
            "       updated_at=CURRENT_TIMESTAMP"
            " WHERE id=?",
            (artist_id, title, year, image_url, *params, track_count, duration,
             server_source, str(server_id), album_id),
        )
    if is_media_server_source(server_source):
        upsert_mapping(cursor, "album", album_id, server_source, server_id)
    cursor.execute(
        "DELETE FROM lib2_album_artists WHERE album_id=? AND role='primary' "
        "AND artist_id<>?", (album_id, artist_id))
    cursor.execute(
        "INSERT INTO lib2_album_artists(album_id, artist_id, role)"
        " VALUES(?,?,'primary') ON CONFLICT(album_id, artist_id)"
        " DO UPDATE SET role='primary'", (album_id, artist_id))
    return album_id


def _file_name(path: Any) -> str:
    return str(path or "").replace("\\", "/").rsplit("/", 1)[-1].casefold()


def owned_track_by_file_twin(cursor, file_path: Any, file_size: Any, *,
                             owner_sql: str = "", owner_params: tuple = ()) -> Optional[int]:
    """the one owned track whose live file has this file's name and byte size.

    the media server reports a file by ITS path, and that is often not the
    path SoulSync holds: the server sees a different mount of the same folder
    (a container's /music for SoulSync's /app/Transfer), or a path mapping
    was never set. the exact-path match then fails, the track is recognised
    only if its album, title and track number all line up, and when they
    don't the song SoulSync owns is never tied to the server's copy: it is in
    the library, plays in SoulSync, and is left out of every playlist pushed
    to the server (#2288, #2290).

    a file's name and exact size name the file itself, whatever folder it is
    reached through. None unless exactly one track answers: two copies of one
    file are a question, not an answer."""
    name = _file_name(file_path)
    try:
        size = int(file_size or 0)
    except (TypeError, ValueError):
        size = 0
    if not name or size <= 0:
        return None
    rows = cursor.execute(
        "SELECT f.track_id, f.path FROM lib2_track_files f "
        "WHERE f.size=? AND f.track_id IS NOT NULL "
        "AND COALESCE(f.file_state,'active')='active' "
        "AND f.path IS NOT NULL AND TRIM(f.path)<>'' " + owner_sql + " LIMIT 50",
        (size, *owner_params)).fetchall()
    # ...but only another VIEW of a file, never a second file. a path that is
    # on this machine's disk is a file in its own right: the same song on two
    # releases is two files of one name and one size, and the second was
    # taken for the first, so two releases of a name shared an album (#1299).
    # the twin rule is for a path that can't be opened from here (the media
    # server's mount), or one that opens the very same file.
    import os
    given = str(file_path or "")
    given_exists = bool(given) and os.path.isfile(given)

    def another_view(stored: str) -> bool:
        if not given_exists:
            return True
        try:
            return os.path.isfile(stored) and os.path.samefile(given, stored)
        except OSError:
            return False

    tracks = {int(row[0]) for row in rows
              if _file_name(row[1]) == name and another_view(str(row[1] or ""))}
    return tracks.pop() if len(tracks) == 1 else None


def _dead_twin_track(cursor, album_id, title, track_number, disc_number, duration,
                     file_path) -> Optional[tuple]:
    """the one track of this album, title and number whose files are all
    missing, for a file on this disk no record holds.

    the server's id for a song can change with its path (a rename Navidrome
    made a new id for). the old record was already confirmed missing, so
    nothing above recognised the song, and the scan adopted the file as a
    second track beside the dead one: a Dead File finding for a song that is
    right there (Discord, Dec 17). the track that lost its file takes it
    back instead (``follow_played_file``, once the mapping is written)."""
    if not file_path or track_number is None or not os.path.isfile(str(file_path)):
        return None
    rows = cursor.execute(
        "SELECT t.id FROM lib2_tracks t WHERE t.album_id=? AND LOWER(t.title)=LOWER(?)"
        " AND t.track_number=? AND COALESCE(t.disc_number,1)=COALESCE(?,1)"
        f" AND (? IS NULL OR t.duration IS NULL OR ABS(t.duration-?)<={SAME_RECORDING_MS})"
        " AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
        "             AND f.file_state IN ('missing_suspected','missing_confirmed'))"
        " AND NOT EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id"
        "                 AND COALESCE(f.file_state,'active')='active' AND TRIM(f.path)<>'')"
        " ORDER BY t.id LIMIT 2",
        (album_id, title, track_number, disc_number, duration, duration)).fetchall()
    if len(rows) != 1:
        return None
    from core.library2.track_files import path_spellings
    forms = tuple(path_spellings(str(file_path))) or (str(file_path),)
    if cursor.execute(
            f"SELECT 1 FROM lib2_track_files WHERE path IN ({','.join('?' * len(forms))})"
            " AND COALESCE(file_state,'active')<>'deleted' LIMIT 1", forms).fetchone():
        return None
    return (int(rows[0][0]),)


def upsert_track(cursor, *, server_source: str, server_id: str, album_id: int,
                 artist_id: int, title: str, track_number=None, disc_number=None,
                 duration=None, track_artist: Optional[str] = None,
                 musicbrainz_id: Optional[str] = None,
                 file_path: Optional[str] = None, file_size=None,
                 bitrate=None, allow_create: bool = False,
                 file_source: Optional[str] = None,
                 server_path: Optional[str] = None,
                 server_names: Optional[str] = None) -> Optional[int]:
    """The catalogue id for a track the server reported, plus its file row."""
    duration = duration or None  # a server's 0 is no length
    mapped_id = resolve_mapping(cursor, "track", server_source, server_id)
    row = ((mapped_id,) if mapped_id is not None else cursor.execute(
        "SELECT id FROM lib2_tracks WHERE server_source=? AND server_id=? AND (? OR"
        " EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.track_id=lib2_tracks.id"
        " AND f.file_state='active' AND TRIM(f.path)<>''))",
        (server_source, str(server_id), allow_create),
    ).fetchone())
    if row is None:
        row = cursor.execute(
            "SELECT t.id FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
            " WHERE f.path=? AND f.file_state='active' LIMIT 1", (file_path,)
        ).fetchone() if file_path else None
    if row is None:
        # the same file under another path (owned_track_by_file_twin)
        twin = owned_track_by_file_twin(cursor, file_path, file_size)
        if twin is not None:
            row = (twin,)
    if row is None:
        candidates = cursor.execute(
            "SELECT id FROM lib2_tracks"
            " WHERE album_id=? AND LOWER(title)=LOWER(?)"
            "   AND ((NULLIF(?, '') IS NOT NULL AND musicbrainz_id=?)"
            "     OR (? IS NOT NULL AND track_number=?"
            "         AND COALESCE(disc_number,1)=COALESCE(?,1)))"
            "   AND EXISTS (SELECT 1 FROM lib2_track_files f"
            "                WHERE f.track_id=lib2_tracks.id AND f.file_state='active'"
            "                  AND TRIM(f.path)<>'')"
            " ORDER BY id LIMIT 2",
            (album_id, title, musicbrainz_id, musicbrainz_id,
             track_number, track_number, disc_number),
        ).fetchall()
        row = candidates[0] if len(candidates) == 1 else None
    if row is None and not allow_create:
        row = _dead_twin_track(cursor, album_id, title, track_number, disc_number,
                               duration, file_path)
    if row is None:
        if not allow_create:
            return None
        track_id = int(cursor.execute(
            "INSERT INTO lib2_tracks(album_id, title, track_number, disc_number,"
            "                        duration, track_artist, musicbrainz_id,"
            "                        server_source, server_id)"
            " VALUES(?,?,COALESCE(?,1),COALESCE(?,1),?,?,?,?,?)",
            (album_id, title, track_number, disc_number, duration, track_artist,
             musicbrainz_id, server_source, str(server_id)),
        ).lastrowid)
    else:
        track_id = int(row[0])
        # The file's length only fills a missing one. Written over the
        # catalogue's, a wrong file (the studio cut imported for the slowed
        # track) became the length every later download was checked against.
        if not allow_create:
            # a row that already says all this is not written again: the scan
            # sees most songs unchanged, and updated_at means a change
            cursor.execute(
                "UPDATE lib2_tracks SET track_number=COALESCE(?1,track_number),"
                "disc_number=COALESCE(?2,disc_number),duration=COALESCE(duration,?3),"
                "track_artist=COALESCE(?4,track_artist),"
                "updated_at=CURRENT_TIMESTAMP WHERE id=?5"
                " AND (track_number IS NOT COALESCE(?1,track_number)"
                "   OR disc_number IS NOT COALESCE(?2,disc_number)"
                "   OR duration IS NOT COALESCE(duration,?3)"
                "   OR track_artist IS NOT COALESCE(?4,track_artist))",
                (track_number, disc_number, duration, track_artist,
                 track_id))
            upsert_mapping(cursor, "track", track_id, server_source, server_id,
                           server_path=server_path, server_names=server_names)
            if file_path:
                cursor.execute(
                    "UPDATE lib2_track_files SET size=COALESCE(?1,size),"
                    "bitrate=COALESCE(?2,bitrate),server_source=?3,"
                    "updated_at=CURRENT_TIMESTAMP WHERE track_id=?4 AND path=?5"
                    " AND file_state='active' AND (size IS NOT COALESCE(?1,size)"
                    " OR bitrate IS NOT COALESCE(?2,bitrate) OR server_source IS NOT ?3)",
                    (file_size, bitrate, server_source, track_id, file_path))
            return track_id
        # Ownership may correct an existing row, never blank it: a caller that
        # does not know the disc (the importer never passes one) must not stamp
        # its default over the disc the catalogue already holds.
        title = _own_title(cursor, "lib2_tracks", track_id, title)
        cursor.execute(
            "UPDATE lib2_tracks"
            "   SET album_id=?, title=?,"
            "       track_number=COALESCE(?, track_number),"
            "       disc_number=COALESCE(?, disc_number),"
            "       duration=COALESCE(duration, ?),"
            "       track_artist=COALESCE(?, track_artist),"
            "       musicbrainz_id=COALESCE(?, musicbrainz_id),"
            "       server_source=?, server_id=?, updated_at=CURRENT_TIMESTAMP"
            " WHERE id=?",
            (album_id, title, track_number, disc_number, duration, track_artist,
             musicbrainz_id, server_source, str(server_id), track_id),
        )
    if is_media_server_source(server_source):
        upsert_mapping(cursor, "track", track_id, server_source, server_id,
                       server_path=server_path, server_names=server_names)
    cursor.execute(
        "DELETE FROM lib2_track_artists WHERE track_id=? AND role='primary' "
        "AND artist_id<>?", (track_id, artist_id))
    cursor.execute(
        "INSERT INTO lib2_track_artists(track_id, artist_id, role, position)"
        " VALUES(?,?,'primary',0) ON CONFLICT(track_id, artist_id)"
        " DO UPDATE SET role='primary', position=0", (track_id, artist_id))
    if file_path and allow_create:
        _upsert_file(cursor, track_id, file_path, file_size, bitrate,
                     server_source=server_source, source=file_source)
    return track_id


def server_track_names(track_obj: Any) -> Dict[str, Any]:
    """What the server says a song is: title, album artist, album, numbers.
    Plex names them on the object, Jellyfin and Navidrome in the raw item."""
    data = getattr(track_obj, "data", None) or getattr(track_obj, "_data", None) or {}
    if not isinstance(data, dict):
        data = {}
    artists = data.get("Artists") or []
    # the last one is the song's own artist, which Plex names when it is not
    # the album's: an album folder's name is nobody's (#2930)
    from core.text.release_folder import artist_among
    artist = artist_among(
        getattr(track_obj, "grandparentTitle", None), data.get("AlbumArtist"), data.get("albumArtist"),
        data.get("displayAlbumArtist"), data.get("artist"), artists[0] if artists else None,
        getattr(track_obj, "originalTitle", None)) or None
    return {
        "name": getattr(track_obj, "title", None),
        "artist": artist,
        "album": getattr(track_obj, "parentTitle", None) or data.get("Album") or data.get("album"),
        "track_number": getattr(track_obj, "trackNumber", None) or getattr(track_obj, "index", None),
        "disc_number": getattr(track_obj, "discNumber", None) or getattr(track_obj, "parentIndex", None),
    }


def seen_names(track_obj: Any) -> Optional[str]:
    """What the server calls a song now (title, album artist, album), as it is
    kept on the song's mapping. The library keeps its own names, so a scan
    knows an edit on the server by comparing the two, not by the library.
    None when it names no title, or can't be asked: never a reason to skip
    the song."""
    names = server_track_names(track_obj)

    def name(key: str) -> Optional[str]:
        value = names[key]
        if not value:  # the song doesn't carry it: ask for its album or artist
            item = getattr(track_obj, key, None)
            value = getattr(item() if callable(item) else None, "title", None)
        return value if isinstance(value, str) else None

    title = names["name"]
    if not title or not isinstance(title, str):
        return None
    try:
        return json.dumps([title, name("artist"), name("album")], ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001 - the server didn't answer
        logger.debug("server names of %r not read: %s", title, exc)
        return None


def _library_folders_visible(roots: Dict[str, int], path: Optional[str] = None) -> bool:
    """Whether this process can see where ``path`` would live. When it can't,
    the media server is somewhere SoulSync has no view of.

    It asks about this file, not about the folders in general: the shared
    transfer folder is always a root and always exists, so "can I see any
    root" was true on every install and a remote server's new albums never
    reached the library. A file whose own folder is here (Navidrome still
    listing a file you just removed), or that sits under a folder SoulSync can
    see, is local; anything else is the server's."""
    if path:
        folder = os.path.dirname(str(path))
        if folder and os.path.isdir(folder):
            return True
        text = str(path)
        return any(text.startswith(prefix) and os.path.isdir(prefix) for prefix in roots)
    return any(os.path.isdir(prefix) for prefix in roots)


def identity_from_folders(path: str, roots: Dict[str, int]) -> Dict[str, Any]:
    """Who an untagged file is, from where it sits under a library folder:
    ``<root>/Artist/Album/01 - Title.flac``. The album folder may repeat the
    artist and carry a year ("Jimi Hendrix - Both Sides of the Sky",
    "Gorillaz - 2026 The Mountain"). Empty when the file isn't two folders
    deep under a root: then there is no artist folder to trust."""
    import re
    from core.imports.filename import parse_filename_metadata
    from core.imports.folder_artist import is_disc_folder
    from core.text.release_folder import is_release_folder
    text = str(path or "")
    best = max((p for p in roots if text.startswith(p)), key=len, default=None)
    # no root claims it (a watched folder the roots table doesn't list): the
    # scan only walks library folders, so the last three parts still read
    # Artist/Album/file
    rest = text[len(best):] if best is not None else text
    parts = [x for x in re.split(r"[\\/]", rest) if x]
    if len(parts) > 3 and is_disc_folder(parts[-2]):
        del parts[-2]  # Artist/Album/Disc 1/file
    if best is None:
        parts = parts[-3:]
    if len(parts) < 3:
        return {}
    artist, album = parts[-3].strip(), parts[-2].strip()
    if is_release_folder(artist):
        return {}  # an album's folder, not an artist's (#2930)
    if album.lower().startswith(artist.lower() + " - "):
        album = album[len(artist) + 3:].strip()
    year = None
    m = re.match(r"^[\[(]?(\d{4})[\])]?(?:\s+-)?\s+(.+)$", album)
    if m:
        year, album = m.group(1), m.group(2).strip()
    meta = parse_filename_metadata(parts[-1])
    title = (meta.get("title") or "").strip()
    if not artist or not album or not title:
        return {}
    info: Dict[str, Any] = {"name": title, "artist": artist, "album": album,
                            "track_number": meta.get("track_number"), "disc_number": None}
    if year:
        info["year"] = year
    return info


def _taken_out_by_user(cursor, paths: tuple, path: str) -> bool:
    """you removed this file from the library and chose to keep it on disk.
    the media server still lists it, and the next scan brought it right back
    (#2946). a file put there since is a new one and comes in as always; so
    does anything you import yourself, that never asks this."""
    try:
        row = cursor.execute(
            "SELECT MAX(o.completed_at) FROM lib2_file_delete_items i"
            " JOIN lib2_file_delete_operations o ON o.id=i.operation_id"
            " WHERE o.mode='database_only' AND i.status='removed'"
            f" AND i.resolved_path IN ({','.join('?' * len(paths))})"
            # what happened to the row last: a later delete or an import counts
            f" AND EXISTS (SELECT 1 FROM lib2_track_files f WHERE f.path IN ({','.join('?' * len(paths))})"
            "              AND f.file_state='deleted')", (*paths, *paths)).fetchone()
    except sqlite3.OperationalError:
        return False  # nothing was ever removed: the tables come with the first
    if not row or not row[0]:
        return False
    try:
        from datetime import datetime, timezone
        removed = datetime.fromisoformat(str(row[0])).replace(tzinfo=timezone.utc).timestamp()
        info = os.stat(path)
        return max(info.st_mtime, info.st_ctime) <= removed
    except (OSError, ValueError):
        return True


def adopt_scanned_file(cursor, path: Optional[str], server_path: Optional[str],
                       server_source: str, server_info: Optional[Dict[str, Any]] = None) -> bool:
    """Bring a listed file the catalogue lacks in through the import writer.

    Only a file this process can open under one of the library folders counts:
    ownership stays a property of the file, so a listed file that is gone
    (Navidrome's missing files, a delayed removal) or lies elsewhere stays out.
    The identity comes from the file's tags, album artist first, and the rows
    it creates start unmonitored -- a file found on disk never turns into a
    download or an upgrade. ``server_path`` covers rows stored in the server's
    form of the path (#1573).
    """
    if not path:
        return False
    # the import pipeline is working on it (copied in, being tagged, about to
    # move): it links the file itself where it lands. adopted here it became
    # a loose song on a "Various Artists" album that the move then stranded
    from core.imports.in_flight import is_held
    if is_held(path) or (server_path and is_held(server_path)):
        logger.debug("%s scan left %s to the import pipeline", server_source, path)
        return False
    # every spelling of both paths: a file stored as H:/Music/a.flac was not
    # found as H:\Music\a.flac and was adopted a second time
    from core.library2.track_files import path_spellings
    known = tuple(dict.fromkeys(path_spellings(path) + path_spellings(server_path or path)))
    if cursor.execute(
            f"SELECT 1 FROM lib2_track_files WHERE path IN ({','.join('?' * len(known))})"
            " AND COALESCE(file_state,'active')<>'deleted' LIMIT 1", known).fetchone():
        return False
    if _taken_out_by_user(cursor, known, path):
        logger.info("%s scan left out %s: you removed it from the library and kept the file",
                    server_source, path)
        return False
    from core.library2.library_roots import load_roots
    from core.library2.autolink import link_download_into_library_v2
    from core.text.release_folder import artist_among
    roots = load_roots(cursor)
    if os.path.isfile(path):
        # a file the server shares outside SoulSync's own folders is still
        # music you own: the server listing it is how dev's library knew it
        from core.library2 import tag_cache
        tags = tag_cache.read_tag_snapshot(path)
        # a file that isn't audio (0 bytes, a download cut off by a disk error)
        # stays out: adopted, it became a song by "Unknown Artist" (Nov 29,
        # two dead Jimi Hendrix files from a 2024 download)
        if tags.get("error"):
            logger.warning("%s scan left out %s: not playable audio (%s)",
                           server_source, path, tags["error"])
            return False
        # the album artist, unless an album folder's name was written there (#2930)
        from core.imports.compilation import tagged_album_artist
        artist = artist_among(tagged_album_artist(tags, path), tags.get("artist"))
        track_info = {"name": tags.get("title"), "artist": artist, "album": tags.get("album"),
                      "track_number": tags.get("track_number"),
                      "disc_number": tags.get("disc_number")} if artist and tags.get("title") else {}
        if track_info:
            # the release the tags name, so same-named albums stay apart
            # (#1299 by release id, #2110 by year and folder)
            from core.library.release_identity import read_release_identity
            track_info["year"] = tags.get("year")
            track_info["release_mbid"] = read_release_identity(path)[0] or None
        else:
            # untagged audio: the folders say who it is (Artist/Album/01 - Title,
            # the layout every library tool writes). no artist folder, no guess:
            # a scan never invents "Unknown Artist"
            track_info = identity_from_folders(path, roots)
            if not track_info:
                logger.warning("%s scan left out %s: no artist or title in its tags or its folders",
                               server_source, path)
                return False
    elif (server_info and server_info.get("name") and server_info.get("artist")
          and not _library_folders_visible(roots, path)):
        # the media server is on another machine: SoulSync can't open its
        # files, so the server's word is the identity, the way the upgrade
        # imported every song it already knew. a local library that just
        # lost a file stays out (Navidrome lists missing files for a while)
        track_info = {key: server_info.get(key) for key in
                      ("name", "artist", "album", "track_number", "disc_number")}
    else:
        return False
    # "username" is the file row's source; without track_info the writer
    # derives the identity from the file itself.
    if link_download_into_library_v2({"_final_processed_path": path, "track_info": track_info,
                                      "username": server_source, "_scan_discovered": True}) is None:
        return False
    from core.library2.unmapped_trigger import schedule_unmapped_artist_reconcile
    from core.settings import config_manager
    schedule_unmapped_artist_reconcile(config_manager)
    logger.info("%s scan adopted %s into the catalogue", server_source, path)
    return True


def follow_played_file(cursor, server_source: str, server_id: str, path: Optional[str],
                       size=None, bitrate=None) -> bool:
    """Give a mapped track the file its server plays, when its own are gone.

    The one case where a scan writes a file row on a track it already knows.
    Navidrome makes up a path from the tags ("Artist/Album/01-02 - Title.m4a")
    unless "Report Real Path" is on for the player, and a track adopted under
    that path can never be opened: owned in the list, "could not be verified"
    to every upgrade. Turning the option on didn't help, because a mapped
    track's file was never looked at again. The same goes for a file another
    tool replaced (Lidarr upgrading 01.flac to 01.m4a).

    Only when the played file is on this disk, no other live record holds it,
    and none of the track's own files can be found. Those are marked missing,
    not deleted: a rescan that finds one again brings it back.
    """
    if not path or not os.path.isabs(path):
        return False
    track_id = resolve_mapping(cursor, "track", server_source, server_id)
    if track_id is None:
        return False
    from core.library2.sql_util import owner_clause
    rows = cursor.execute(
        "SELECT id, path FROM lib2_track_files f WHERE track_id=?"
        " AND COALESCE(file_state,'active')<>'deleted' AND TRIM(COALESCE(path,''))<>''"
        + owner_clause(column="f.owner_profile_id"), (int(track_id),)).fetchall()
    # no file record at all is a removed file, not one that moved
    if not rows:
        return False
    from core.library2.track_files import path_spellings
    forms = tuple(path_spellings(path)) or (path,)
    # the usual case on every scan: the track already holds the played file.
    # decided from the rows alone, so a big library on a network share isn't
    # stat'ed twice per track
    if any(str(row[1]) in forms for row in rows):
        return False
    if not os.path.isfile(path) or any(os.path.isfile(str(row[1])) for row in rows):
        return False
    from core.imports.in_flight import is_held
    if is_held(path):
        return False
    if cursor.execute(
            f"SELECT 1 FROM lib2_track_files WHERE path IN ({','.join('?' * len(forms))})"
            " AND COALESCE(file_state,'active')<>'deleted' LIMIT 1", forms).fetchone():
        return False
    from core.library2.paths import resolve_lib2_path
    found = [(row, resolve_lib2_path(str(row[1]))) for row in rows]
    if any(real and not _same_file(real, path) for _row, real in found):
        return False
    from core.library2.path_drift import found_by_fallback
    if any(real and not found_by_fallback(str(row[1]), real) for row, real in found):
        # the record finds the file by its own album folder and name, through
        # another mount or root: that is the catalogue's spelling, kept as is
        return False
    same = [row for row, real in found if real]
    if same:
        # the record finds the played file only by a fallback (a made-up or
        # renamed path, Discord Dec 17): the record follows it, so the next
        # lookup is the path itself. same record, so plays, ratings and
        # playlists stay where they are
        _repoint_record(cursor, int(same[0][0]), path, size, bitrate)
        logger.info("%s scan: track %s's record now names the file the server plays, %s (was %s)",
                    server_source, track_id, path, same[0][1])
        return True
    cursor.executemany(
        "UPDATE lib2_track_files SET file_state='missing_confirmed', is_primary=0, primary_manual=0,"
        " missing_since=COALESCE(missing_since, CURRENT_TIMESTAMP), updated_at=CURRENT_TIMESTAMP"
        " WHERE id=?", [(int(row[0]),) for row in rows])
    _upsert_file(cursor, int(track_id), path, size, bitrate,
                 server_source=server_source, source=server_source)
    # measured now: by its extension alone an ALAC .m4a is no lossless file,
    # and the track would be wanted again as an upgrade
    from core.imports.file_ops import probe_audio_quality
    quality = probe_audio_quality(path)
    if quality is not None:
        from core.library2.status import quality_tier
        cursor.execute(
            "UPDATE lib2_track_files SET format=?, bitrate=COALESCE(?,bitrate), sample_rate=?,"
            " bit_depth=?, quality_tier=? WHERE track_id=? AND path=?",
            (quality.format, quality.bitrate, quality.sample_rate, quality.bit_depth,
             quality_tier(quality.format, quality.bitrate, quality.bit_depth), int(track_id), path))
    logger.info("%s scan: track %s now has the file the server plays, %s (was %s)",
                server_source, track_id, path, rows[0][1])
    return True


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _repoint_record(cursor, file_id: int, path: str, size=None, bitrate=None) -> None:
    """one record names ``path`` from now on, as a live file"""
    from core.library2.track_files import set_file_state
    cursor.execute(
        "UPDATE lib2_track_files SET path=?, size=COALESCE(?,size), bitrate=COALESCE(?,bitrate),"
        " missing_since=NULL, missing_scan_count=0, updated_at=CURRENT_TIMESTAMP WHERE id=?",
        (path, size, bitrate, int(file_id)))
    set_file_state(cursor, int(file_id), "active")
    row = cursor.execute("SELECT track_id FROM lib2_track_files WHERE id=?", (int(file_id),)).fetchone()
    if row and row[0] is not None:
        elect_primary_file(cursor, int(row[0]))


def _upsert_file(cursor, track_id: int, path: str, size, bitrate,
                 server_source=None, source=None) -> None:
    """Refresh a file row, then apply ADR-03's shared primary election.

    A media-server observation must not silently override a manual selection
    or promote a lower-quality derivative merely because it was observed
    last.  Inserts/updates already participate through schema triggers; the
    explicit election here also converges databases created before them.
    """
    row = cursor.execute(
        "SELECT id FROM lib2_track_files WHERE track_id=? AND path=?",
        (track_id, path)).fetchone()
    fmt = path.rsplit('.', 1)[-1].lower() if '.' in path else None
    if row:
        cursor.execute(
            "UPDATE lib2_track_files"
            "   SET size=COALESCE(?, size), bitrate=COALESCE(?, bitrate),"
            "       format=COALESCE(format, ?), file_state='active',"
            "       server_source=COALESCE(?, server_source),"
            "       source=COALESCE(source, ?),"
            "       updated_at=CURRENT_TIMESTAMP"
            " WHERE id=?",
            (size, bitrate, fmt, server_source, source, int(row[0])))
        observed_id = int(row[0])
    else:
        # Whose library the scan is reading (#1199). A scan driven for an
        # own-library profile writes ITS rows; without this the private
        # library comes back empty while its tracks show up in the shared one.
        from core.library_scope import owner_for_new_file
        observed_id = int(cursor.execute(
            "INSERT INTO lib2_track_files(track_id, path, size, bitrate, format,"
            " server_source, source, owner_profile_id, file_state, import_status)"
            " VALUES(?,?,?,?,?,?,?,?,'active','imported')",
            (track_id, path, size, bitrate, fmt, server_source, source,
             owner_for_new_file())).lastrowid)
    from core.library2.sql_util import owner_clause
    cursor.execute(
        "UPDATE lib2_track_files SET file_state=CASE WHEN source IS NULL "
        "AND legacy_track_id IS NULL THEN 'deleted' ELSE file_state END,"
        " server_source=NULL, updated_at=CURRENT_TIMESTAMP"
        " WHERE track_id=? AND id<>? AND server_source=?"
        # same library only: a scan of one directory must not retire the rows
        # another directory holds for the same track
        + owner_clause(column="owner_profile_id"),
        (track_id, observed_id, server_source))
    elect_primary_file(cursor, track_id)


__all__ = [
    "adopt_scanned_file", "follow_played_file", "resolve_album", "resolve_artist", "resolve_track", "upsert_album",
    "upsert_artist", "upsert_track", "_genres_json",
]
