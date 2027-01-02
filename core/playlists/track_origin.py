"""the ids a playlist track already has, so identify can fetch it instead of
searching for it.

a track on one of your playlists came from somewhere: a search result knows
its spotify or deezer id, a song from your library has whatever ids the
enrichment workers found for it. identify's direct lookup (#1566) takes a
service + id and fetches the exact track, which a search by artist + title
can only do worse than.

`origin_ids` answers "which ids do we have for this track", as
{service: id}. the discovery worker asks it for the active source's id.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Dict, List, Optional

from utils.logging_config import get_logger

logger = get_logger("playlists.track_origin")

# the services a track can carry an id from, and where the Library v2 catalogue
# keeps each one's id (spotify has its own column, the rest live in external_ids)
LIBRARY_ID_COLUMNS = {
    'spotify': 't.spotify_id',
    'deezer': "json_extract(t.external_ids, '$.deezer')",
}
ORIGIN_SOURCES = frozenset(LIBRARY_ID_COLUMNS) | {'spotify_public', 'itunes', 'tidal', 'qobuz', 'isrc'}
MAX_ORIGIN_ID_LENGTH = 100


def file_ref(ref: Any) -> Optional[tuple]:
    """(service, id) out of the id a song from a file is kept under, when the
    file named one: 'spotify:track:<id>' or 'isrc:<code>'
    (core/playlists/file_lists.song_ref). a file has no ids of its own"""
    text = str(ref or '')
    for start, service in (('spotify:track:', 'spotify'), ('isrc:', 'isrc')):
        if text.startswith(start) and len(text) > len(start):
            return service, text[len(start):]
    return None


def clean_origin(source: Any, source_id: Any) -> Optional[Dict[str, str]]:
    """a page's (source, id) for a track, or None when it isn't one we know.
    spotify_public ids are spotify ids."""
    service = str(source or '').strip().lower()
    track_id = str(source_id or '').strip()
    if service == 'spotify_public':
        service = 'spotify'
    if service == 'file':
        service, track_id = file_ref(track_id) or ('', '')
    if service not in ORIGIN_SOURCES or not track_id or len(track_id) > MAX_ORIGIN_ID_LENGTH:
        return None
    if not all(c.isalnum() or c in '-_:.' for c in track_id):
        return None
    return {'source': service, 'id': track_id}


def _extra(track: Dict[str, Any]) -> Dict[str, Any]:
    raw = track.get('extra_data')
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def upload_isrc(extra: Any) -> str:
    """the isrc soundcloud gave for a song of one of its playlists, or ''"""
    upload = extra.get('upload') if isinstance(extra, dict) else None
    return str(upload.get('isrc') or '') if isinstance(upload, dict) else ''


_FOLD_TTL_S = 600
_fold_lock = threading.Lock()
_fold_cache: Dict[str, Any] = {"at": 0.0, "db": None, "map": {}}


def _accented_artist_keys(db: Any) -> Dict[str, List[str]]:
    """{accent-folded key: [name_key, ...]} for the artists whose name has a
    non-ASCII letter. third #1062 review G13-3: name_key only casefolds, so
    "Beyonce" from a playlist no longer found the library's "Beyoncé" (3.6.1
    compared unidecoded name_norm). only those names need the fold, a small
    slice of the table, read at most every ten minutes"""
    now = time.monotonic()
    # the file, not the handle: every thread has a handle of its own (#3223)
    library = str(getattr(db, "database_path", None) or "") or db
    with _fold_lock:
        if _fold_cache["db"] == library and now - _fold_cache["at"] < _FOLD_TTL_S:
            return _fold_cache["map"]
    from core.text.normalize import normalize_for_comparison
    fold: Dict[str, List[str]] = {}
    with db._get_connection() as conn:
        for (key,) in conn.execute(
                "SELECT DISTINCT name_key FROM lib2_artists WHERE name_key GLOB '*[^ -~]*'"):
            if key:
                fold.setdefault(normalize_for_comparison(key), []).append(key)
    with _fold_lock:
        _fold_cache.update(at=now, db=library, map=fold)
    return fold


def _fold_title(value: Any) -> str:
    from core.text.normalize import normalize_for_comparison
    return normalize_for_comparison(" ".join(str(value or "").split()))


def library_ids(db: Any, title: str, artist: str) -> Dict[str, str]:
    """the ids the library has for this song, by its title and the artist the
    album or the track itself is credited to. empty when the library doesn't
    have it."""
    found: Dict[str, str] = {}
    try:
        from core.library2.importer import normalize_name

        title = (title or '').strip()
        artist_key = normalize_name(artist or '')
        if not title or not artist_key:
            return {}
        from core.text.normalize import normalize_for_comparison
        folded = normalize_for_comparison(artist_key)
        keys = sorted({artist_key, folded, *_accented_artist_keys(db).get(folded, [])})
        marks = ",".join("?" for _ in keys)

        # the artist narrows through the indexed name_key; the title compares
        # here with a real casefold. `LOWER(t.title) = LOWER(?)` read every
        # track of the library and only folded ASCII, so "Björk"-style titles
        # never matched
        columns = ', '.join(LIBRARY_ID_COLUMNS.values())
        with db._get_connection() as conn:
            rows = conn.execute(
                f"""SELECT t.title, {columns} FROM lib2_tracks t
                      JOIN lib2_albums al ON al.id = t.album_id
                      JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                     WHERE ar.name_key IN ({marks})
                    UNION
                    SELECT t.title, {columns} FROM lib2_tracks t
                      JOIN lib2_track_artists ta ON ta.track_id = t.id
                      JOIN lib2_artists ar ON ar.id = ta.artist_id
                     WHERE ar.name_key IN ({marks})""",
                (*keys, *keys),
            ).fetchall()
        # accents folded on both sides, as 3.6.1's title_norm did
        wanted = _fold_title(title)
        matches = [row for row in rows if _fold_title(row[0]) == wanted][:5]
        for row in matches:
            for service, value in zip(LIBRARY_ID_COLUMNS, tuple(row)[1:], strict=True):
                if value and service not in found:
                    found[service] = str(value)
    except Exception as e:  # noqa: BLE001 - no ids just means identify searches
        logger.debug("library id lookup failed for %s - %s: %s", artist, title, e)
    return found


def origin_ids(db: Any, playlist_source: str, track: Dict[str, Any]) -> Dict[str, str]:
    """{service: id} for one mirrored playlist track.

    a synced mirror's own source_track_id is its service's id. a user
    playlist's track has the origin its page handed over, then whatever the
    library knows about the same song.
    """
    from core.playlists.user_playlists import USER_PLAYLIST_SOURCE

    source = (playlist_source or '').lower()
    if source != USER_PLAYLIST_SOURCE:
        sid = str(track.get('source_track_id') or '').strip()
        if source == 'file':
            found = file_ref(sid)
            return {found[0]: found[1]} if found else {}
        if source == 'soundcloud':
            code = upload_isrc(_extra(track))
            return {'isrc': code} if code else {}
        return {source: sid} if sid else {}
    ids: Dict[str, str] = {}
    origin = _extra(track).get('origin')
    if isinstance(origin, dict):
        clean = clean_origin(origin.get('source'), origin.get('id'))
        if clean:
            ids[clean['source']] = clean['id']
    for service, value in library_ids(db, track.get('track_name', ''), track.get('artist_name', '')).items():
        ids.setdefault(service, value)
    return ids
