"""The id a media server has for a song now, when the one SoulSync holds is gone.

Jellyfin makes a song's id from the path of its file. A file that was renamed
or moved, by an Organize, a new naming template or by hand, comes back as a
new item with a new id, and Jellyfin answers an add of the old one with 204
and drops the song without a word: it sat in the library, matched, and was
missing from every playlist until a library update had seen the new id. A song
the last update did not reach yet has no id at all, and was left out the same
way (#2235 made the sync say so, nothing looked for it).

So right before a playlist is written the server is asked which of these ids
it doesn't know any more, and where the file of each of those is now. Only the
same file counts: its artist folder, album folder and name, or its name and
exact size. A song that isn't found that way stays as it was, and what is
found is kept, so the next sync and everything else that uses the id has it.

Navidrome's dead ids are repaired inside its own playlist write
(core/library/navidrome_identity.py), so there only the songs without an id
are looked up. Plex is asked by name in the sync's matcher.
"""

from __future__ import annotations

import time
import unicodedata
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.sync.server_placement import norm_id
from utils.logging_config import get_logger

logger = get_logger("library.live_ids")

# one search per song: past this it is a whole library that was renamed, and
# the next library update reads that in bulk
MAX_SONGS = 300
MAX_SECONDS = 90

_ROW = """
    SELECT t.id, t.title, f.path, f.size, f.owner_profile_id
      FROM lib2_tracks t
      LEFT JOIN lib2_track_files f ON f.track_id = t.id
           AND COALESCE(f.file_state, 'active') = 'active'
           AND f.path IS NOT NULL AND TRIM(f.path) <> ''
     WHERE t.id = ?
     ORDER BY f.is_primary DESC, f.id
"""


def _parts(path: Any) -> List[str]:
    text = unicodedata.normalize("NFC", str(path or "")).replace("\\", "/")
    return [part.casefold() for part in text.split("/") if part]


def same_file(live: Any, files: Iterable[Tuple[str, Any]]) -> bool:
    """is the server's song one of these (path, size) files of ours?

    the two often see one folder under different names (/music here,
    /app/Transfer there), so the whole path is no measure: the artist folder,
    the album folder and the file name are, and so are the name and the exact
    size of the file."""
    theirs = _parts(getattr(live, "path", None))
    if not theirs:
        return False
    size = getattr(live, "file_size", None)
    for path, stored in files:
        ours = _parts(path)
        if not ours or ours[-1] != theirs[-1]:
            continue
        if len(ours) >= 3 and len(theirs) >= 3 and ours[-3:] == theirs[-3:]:
            return True
        try:
            if size and stored and int(size) == int(stored):
                return True
        except (TypeError, ValueError):
            continue
    return False


class _Song:
    """a library row whose id on the server is gone, or was never known"""

    def __init__(self, row_id: int, title: str, files, library: str, old_id: str = "") -> None:
        self.row_id, self.title, self.files = row_id, title, files
        self.library, self.old_id = library, old_id


def _song(conn, row_id: int, library: Optional[str], old_id: str = "") -> Optional[_Song]:
    rows = conn.execute(_ROW, (int(row_id),)).fetchall()
    files = [(r[2], r[3]) for r in rows if r[2]]
    if not files:
        return None
    if library is None:
        from core.library2.media_server_sync import scan_library_id
        owner = next((r[4] for r in rows if r[2]), None)
        library = f"own:{int(owner)}" if owner is not None else scan_library_id()
    return _Song(int(row_id), str(rows[0][1] or ""), files, library, old_id)


def _song_by_server_id(conn, server: str, server_id: str) -> Optional[_Song]:
    row = conn.execute(
        "SELECT entity_id, server_library_id FROM lib2_media_server_mappings "
        "WHERE server_source=? AND entity_type='track' AND server_id=? "
        "ORDER BY server_library_id LIMIT 1", (server, server_id)).fetchone()
    if row is not None:
        return _song(conn, row[0], str(row[1] or ""), server_id)
    row = conn.execute("SELECT id FROM lib2_tracks WHERE server_source=? AND server_id=? LIMIT 1",
                       (server, server_id)).fetchone()
    return _song(conn, row[0], None, server_id) if row is not None else None


def _titles(title: str) -> List[str]:
    """what to search for: the title, then the part before its first bracket.
    a tag without "(feat. X)" or "(Remastered)" doesn't hold the longer one"""
    from core.library2.version_words import without_version_qualifier
    full = " ".join(title.split())
    short = full
    for mark in (" (", " [", " - ", " feat.", " ft."):
        cut = short.lower().find(mark)
        if cut > 0:
            short = short[:cut].strip()
    plain = without_version_qualifier(full)
    return [t for t in dict.fromkeys((full, plain, short)) if t]


def _look_up(client: Any, song: _Song) -> Optional[Any]:
    """the server's song that is this file, None when it has none (or more
    than one, which is a question and not an answer)"""
    for title in _titles(song.title):
        hits = client.find_song_files(title)
        if not isinstance(hits, (list, tuple)):
            return None
        found = {norm_id(hit.ratingKey): hit for hit in hits
                 if norm_id(getattr(hit, "ratingKey", None)) and same_file(hit, song.files)}
        if len(found) == 1:
            return next(iter(found.values()))
        if found:
            return None
    return None


def _keep(db: Any, server: str, song: _Song, live: Any) -> None:
    """the library row carries the live id from now on, and so does what
    remembered the old one"""
    from core.library2.media_mappings import repoint_server_track_id, upsert_mapping
    live_id = str(live.ratingKey)
    with db._get_connection() as conn:
        cursor = conn.cursor()
        holder = cursor.execute(
            "SELECT entity_id FROM lib2_media_server_mappings WHERE entity_type='track' "
            "AND server_source=? AND server_library_id=? AND server_id=?",
            (server, song.library, live_id)).fetchone()
        if holder is not None and int(holder[0]) != song.row_id:
            # another row has it already: two records of one file, which is
            # the scan's to sort out. only the remembered match follows
            if song.old_id:
                repoint_server_track_id(cursor, server, song.old_id, live_id)
        else:
            upsert_mapping(cursor, "track", song.row_id, server, live_id, song.library,
                           server_path=getattr(live, "path", None))
        conn.commit()


def _unknown(client: Any, ids: List[str]) -> List[str]:
    """the ids the server has no song for. none when it can't say"""
    asked = getattr(client, "_known_track_ids", None)
    if not ids or not callable(asked):
        return []
    known = asked(ids)
    if not isinstance(known, (set, frozenset, list, tuple)):
        return []
    have = {norm_id(i) for i in known}
    return [i for i in ids if norm_id(i) not in have]


def find_live_ids(client: Any, server: str, tracks: List[Any], db: Any = None,
                  say: Optional[Callable[[int], None]] = None,
                  stop: Optional[Callable[[], bool]] = None) -> Dict[int, str]:
    """{position in ``tracks``: the id the server has for that song now}, for
    the ones whose id it doesn't know and the ones without an id.

    a track is what the sync matched: ``ratingKey`` is the server id it holds,
    ``library_row_id`` the library row of a song the server has no id for.
    ``say(count)`` is called once before the songs are looked up. anything that
    fails leaves the tracks as they were."""
    if not callable(getattr(client, "find_song_files", None)):
        return {}       # plex and the rest: not asked this way
    by_id: Dict[str, List[int]] = {}
    by_row: Dict[int, List[int]] = {}
    for position, track in enumerate(tracks):
        held = getattr(track, "ratingKey", None)
        row_id = getattr(track, "library_row_id", None)
        if norm_id(held):
            by_id.setdefault(str(held), []).append(position)
        elif isinstance(row_id, int) and not isinstance(row_id, bool):
            by_row.setdefault(row_id, []).append(position)
    found: Dict[int, str] = {}
    try:
        gone = _unknown(client, list(by_id))
        if not gone and not by_row:
            return {}
        if db is None:
            from database.music_database import get_database
            db = get_database()
        with db._get_connection() as conn:
            songs = [(_song_by_server_id(conn, server, i), by_id[i]) for i in gone]
            songs += [(_song(conn, r, None), positions) for r, positions in by_row.items()]
        songs = [(song, positions) for song, positions in songs if song is not None]
        if not songs:
            return {}
        if say is not None:
            say(len(songs))
        ends = time.monotonic() + MAX_SECONDS
        looked = 0
        for song, positions in songs[:MAX_SONGS]:
            if time.monotonic() > ends or (stop is not None and stop()):
                break
            looked += 1
            live = _look_up(client, song)
            if live is None:
                continue
            for position in positions:
                found[position] = str(live.ratingKey)
            try:
                _keep(db, server, song, live)
            except Exception as exc:  # noqa: BLE001 - this playlist has the id either way
                logger.debug("live id of row %s not kept: %s", song.row_id, exc)
        logger.info("%s: %d song(s) without a live id, %d looked up, %d found under their new one",
                    server, len(songs), looked, len(set(found.values())))
    except Exception as exc:  # noqa: BLE001 - the playlist goes as it was matched
        logger.warning("Could not look up the live ids on %s: %s", server, exc)
    return found


def live_id(client: Any, server: str, picked: Any, db: Any = None, *,
            library_row: bool = False) -> Any:
    """the id to send for one library song somebody picked: ``picked`` while
    the server knows it, else the id it has for that file now.

    ``library_row``: ``picked`` is a library row's own id, for a song the
    server has no id for. then the live id, or None when the server doesn't
    have the file either."""
    from types import SimpleNamespace
    if library_row:
        row_id = int(picked) if str(picked).isdigit() else None
        track = SimpleNamespace(ratingKey=None, library_row_id=row_id)
    else:
        track = SimpleNamespace(ratingKey=str(picked or ""))
    return find_live_ids(client, server, [track], db).get(0, None if library_row else picked)


__all__ = ["MAX_SECONDS", "MAX_SONGS", "find_live_ids", "live_id", "same_file"]
