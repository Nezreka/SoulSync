"""Which album a download belongs to, and whose album it is.

One answer for every way a file comes in: a transfer the worker starts
(``core/downloads/candidates.py``) and a file that already lies in the staging
folder (``core/downloads/staging.py``). Each used to work it out by itself, and
one album got two answers: a playlist's song taken from staging was filed under
its singer although the playlist names the album's artists (#2974).

Whose album it is, the first one that knows:

1. the request: the page, the wish or the playlist names the album's artists,
2. the source the album's id belongs to,
3. the library, when it holds this very release. a service that doesn't answer
   must not make a second artist folder for an album that is already here,
4. the artist whose page the album was picked on,
5. the singer, one for the whole album (#1616).
"""

from __future__ import annotations

from contextlib import closing
from typing import Any, Callable, Dict, Optional, Tuple

from utils.logging_config import get_logger

logger = get_logger("downloads.album_context")


def _singer(artists: Any) -> str:
    first = artists[0] if isinstance(artists, (list, tuple)) and artists else ''
    return str((first.get('name') if isinstance(first, dict) else first) or '').strip()


def _image_of(album: Dict[str, Any]) -> Optional[str]:
    if album.get('image_url'):
        return album['image_url']
    images = album.get('images')
    first = images[0] if isinstance(images, list) and images else None
    return first.get('url') if isinstance(first, dict) else None


def download_contexts(
    track: Any,
    track_info: Any,
    *,
    placeholder: Optional[str] = None,
    get_database: Optional[Callable[[], Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any], bool]:
    """``(artist, album, explicit)`` for a download.

    ``explicit``: the request picked this very album (an album download, or a
    wish that names its album). ``placeholder`` stands in for ids nobody knows.
    """
    info = track_info if isinstance(track_info, dict) else {}
    singer = stand_in = _singer(getattr(track, 'artists', None))
    explicit = bool(info.get('_is_explicit_album_download', False))
    if explicit:
        album = info.get('_explicit_album_context')
        album = album if isinstance(album, dict) else {}
        artist = info.get('_explicit_artist_context')
        # a plain string from an old wish
        artist = artist if isinstance(artist, dict) else {'name': artist} if artist else {}
        stand_in = artist.get('name') or singer
        artist_context = {
            'id': artist.get('id', placeholder or 'explicit_artist'),
            'name': stand_in or 'Unknown',
            'genres': artist.get('genres', []),
        }
        album_context = {
            'id': album.get('id', placeholder or 'explicit_album'),
            'name': album.get('name', getattr(track, 'album', '') or ''),
            'release_date': album.get('release_date', ''),
            'image_url': _image_of(album),
            'total_tracks': album.get('total_tracks', 0),
            'total_discs': album.get('total_discs', 1),
            'album_type': album.get('album_type', 'album'),
            'album_type_locked': bool(album.get('album_type_locked')),
            # the release's runtime: $albumtype's store rule (5 tracks, 44 min is an album)
            'duration_ms': album.get('duration_ms') or 0,
            'artists': album.get('artists', [{'name': artist_context['name']}]),
            # #2068: the album's explicit flag, for $explicit in a folder.
            # the batch works it out over every track (_album_explicit)
            'explicit': (album.get('explicit') if album.get('explicit') is not None
                         else info.get('_album_explicit')),
        }
    else:
        # a playlist or a single song: the album the song itself names
        album = info.get('album')
        album = album if isinstance(album, dict) else {'name': album} if isinstance(album, str) else {}
        artist_context = {'id': placeholder or 'from_sync_modal', 'name': singer or 'Unknown', 'genres': []}
        album_context = {
            'id': album.get('id', placeholder or 'from_sync_modal'),
            'name': album.get('name', '') or getattr(track, 'album', '') or '',
            'release_date': album.get('release_date', ''),
            'image_url': _image_of(album),
            # 'album' only once nobody named one, so a search track that sent
            # no type gets its album's real one (#1605)
            'album_type': album.get('album_type') or None,
            'album_type_locked': bool(album.get('album_type_locked')),
            'duration_ms': album.get('duration_ms') or 0,
            'total_tracks': album.get('total_tracks', 0),
            'total_discs': album.get('total_discs', 1),
            # left empty when the song's album names nobody: the album's real
            # credit is asked for first, only then does the singer stand in
            # (#1385: a soundtrack filed under whichever singer's song came)
            'artists': album.get('artists', []) or [],
        }
    complete_album_context(album_context, info, stand_in, get_database=get_database)
    return artist_context, album_context, explicit


def complete_album_context(
    album_context: Dict[str, Any],
    track_info: Dict[str, Any],
    stand_in: str = '',
    *,
    get_database: Optional[Callable[[], Any]] = None,
) -> None:
    """fill what the request left out, in place, never a value it gave.
    ``stand_in``: whose album it is when nobody can say"""
    source = track_info.get('source') or track_info.get('_source')
    # #915: parity with Reorganize / manual Enrich: a lean context (no
    # release_date) is filled from the source the album's id belongs to, the
    # same place a reorganize reads, so the $year folder, the date and the
    # type match instead of defaulting and needing a manual reorganize
    primary = None
    try:
        from core.downloads.track_metadata_backfill import backfill_album_context_from_source
        from core.metadata import registry
        from core.metadata.album_tracks import get_album_for_source
        primary = registry.get_primary_source()
        backfill_album_context_from_source(
            album_context, primary, get_album_for_source, album_source=source)
    except Exception as exc:  # noqa: BLE001 - never let backfill break a download
        logger.debug("[Context] album backfill skipped: %s", exc)
    _fill_from_library(album_context, track_info, source, primary, get_database)
    if not album_context.get('album_type'):
        album_context['_album_type_known'] = False
        album_context['album_type'] = 'album'
    if not album_context.get('artists'):
        # a wish whose album names nobody falls back to ONE singer for the
        # whole album, so a failed lookup still keeps one folder (#1616)
        name = track_info.get('_fallback_album_artist') or stand_in
        if name:
            album_context['artists'] = [{'name': name}]


def _fill_from_library(album_context: Dict[str, Any], track_info: Dict[str, Any], source: Any, primary: Any,
                       get_database: Optional[Callable[[], Any]]) -> None:
    """the library's word for a release it holds, when nobody else gave one"""
    from core.context_sentinels import provider_id
    from core.downloads.track_metadata_backfill import album_id_source
    if album_context.get('artists') and album_context.get('release_date') and album_context.get('total_tracks'):
        return
    release_id = provider_id(album_context.get('id'))
    provider = album_id_source(source) or primary
    if not release_id or not provider or not album_context.get('name'):
        return
    try:
        from core.library2.release_credit import known_release
        if get_database is None:
            from database.music_database import get_database
        with closing(get_database()._get_connection()) as conn:
            known = known_release(conn, provider, release_id, album_context['name'],
                                  song=track_info.get('name'), singer=_singer(track_info.get('artists')))
    except Exception as exc:  # noqa: BLE001 - a library that can't be read says nothing
        logger.debug("[Context] the library couldn't be asked about the album: %s", exc)
        return
    filled = {key: value for key, value in (known or {}).items() if value and not album_context.get(key)}
    if filled:
        album_context.update(filled)
        logger.info("[Context] %s didn't say everything about '%s'; the library holds it: %s",
                    provider, album_context['name'],
                    ", ".join(f"{key}={value!r}" for key, value in filled.items()))


__all__ = ["complete_album_context", "download_contexts"]
