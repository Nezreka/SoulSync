"""the song a download search is for, for sources that can use it.

download searches hand every source a plain query string. that's all
soulseek can use, but a catalog source can do better with the song itself:
deezer's free-text search puts the reprise, karaoke and key-shifted copies
of "How Far I'll Go" first and leaves the original out entirely (#1582),
while a field-scoped title search or the track's own deezer id finds it.

the hint rides a ContextVar set around the orchestrator's search, the same
way the quality profile does, so a source opts in by reading it and every
other source is untouched. run_blocking copies context into its thread.
"""

from __future__ import annotations

import contextvars
import re
from contextlib import contextmanager
from typing import Any, Dict, Optional

_ACTIVE_TRACK_HINT: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar(
    "download_track_hint", default=None)

_DEEZER_LINK_ID = re.compile(r"deezer\.com/(?:[a-z]{2}/)?track/(\d+)")


@contextmanager
def track_hint_context(hint: Optional[Dict[str, Any]] = None):
    token = _ACTIVE_TRACK_HINT.set(hint or None)
    try:
        yield
    finally:
        _ACTIVE_TRACK_HINT.reset(token)


def current_track_hint() -> Optional[Dict[str, Any]]:
    return _ACTIVE_TRACK_HINT.get()


def _artist_name(artist: Any) -> str:
    if isinstance(artist, dict):
        return str(artist.get("name") or "").strip()
    return str(artist or "").strip()


def deezer_track_id(track_data: Dict[str, Any]) -> Optional[str]:
    """the deezer id of a track that came from deezer, else None. only trusted
    when the track says it's deezer's: a bare numeric id could be itunes"""
    if not isinstance(track_data, dict):
        return None
    uri = str(track_data.get("uri") or "")
    if uri.startswith("deezer:track:"):
        tid = uri.rsplit(":", 1)[-1]
        return tid if tid.isdigit() else None
    urls = track_data.get("external_urls")
    link = urls.get("deezer") if isinstance(urls, dict) else None
    m = _DEEZER_LINK_ID.search(str(link or ""))
    if m:
        return m.group(1)
    if str(track_data.get("_source") or track_data.get("source") or "").lower() == "deezer":
        tid = str(track_data.get("id") or "")
        return tid if tid.isdigit() else None
    return None


_MIRROR_SOURCE_CACHE: Dict[int, str] = {}


def _mirrored_playlist_source(mirrored_playlist_id: Any) -> str:
    """the mirrored playlist's service, e.g. 'tidal' or 'deezer'"""
    try:
        mid = int(mirrored_playlist_id)
    except (TypeError, ValueError):
        return ""
    if mid in _MIRROR_SOURCE_CACHE:
        return _MIRROR_SOURCE_CACHE[mid]
    source = ""
    try:
        from database.music_database import get_database
        playlist = get_database().get_mirrored_playlist(mid) or {}
        source = str(playlist.get("source") or "").strip().lower()
    except Exception:
        source = ""
    if source:
        # a failed/unknown lookup is retried; only a real answer is cached
        _MIRROR_SOURCE_CACHE[mid] = source
    return source


def _source_info(track_data: Dict[str, Any]) -> Dict[str, Any]:
    # same shape the task worker already uses for provenance (dict or JSON)
    from core.downloads.origin import _parse_source_info
    return _parse_source_info(track_data.get("source_info"))


def tidal_track_id(track_data: Dict[str, Any]) -> Optional[str]:
    """the playlist's own tidal id, when the wishlist row came from a tidal
    playlist. other providers use numeric ids too, so the playlist source has
    to agree before the id is trusted"""
    if not isinstance(track_data, dict):
        return None
    # a wishlist task keeps the native id in the nested spotify data; a direct
    # playlist batch (organize mode) puts it on the flat track.
    nested = track_data.get("track_data") or track_data.get("spotify_data") or {}
    if not isinstance(nested, dict):
        nested = {}
    track_id = str(track_data.get("source_track_id") or nested.get("source_track_id") or "").strip()
    if not track_id.isdigit():
        return None
    info = _source_info(track_data)
    source = str(info.get("source") or "").strip().lower()
    if not source:
        mid = info.get("mirrored_playlist_id")
        if mid in (None, ""):
            playlist_id = str(info.get("playlist_id") or "")
            if playlist_id.startswith("auto_mirror_"):
                mid = playlist_id[len("auto_mirror_"):]
        source = _mirrored_playlist_source(mid)
    return track_id if source == "tidal" else None


def hint_from_track(track_data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """{title, artist, album, duration_ms, deezer_id, tidal_id} for a download task's track. the artist is
    the track's own first artist, not the album artist: a soundtrack's album
    artist ("Alan Menken, Aladdin - Cast, Disney") names nobody on the song"""
    if not isinstance(track_data, dict):
        return None
    title = str(track_data.get("name") or track_data.get("title") or "").strip()
    if not title:
        return None
    artists = track_data.get("artists") or []
    artist = _artist_name(artists[0]) if isinstance(artists, list) and artists else _artist_name(
        track_data.get("artist"))
    album = track_data.get("album") or ""
    if isinstance(album, dict):
        album = album.get("name") or album.get("title") or ""
    from copy import deepcopy
    catalogue_context = {'track_info': deepcopy(track_data),
                         'source': track_data.get('_source') or track_data.get('source') or track_data.get('provider'),
                         'artist': {'name': artist},
                         'album': deepcopy(track_data.get('album')) if isinstance(track_data.get('album'), dict) else {'name': album}}
    try:
        duration_ms = int(track_data.get("duration_ms") or 0)
    except (TypeError, ValueError):
        duration_ms = 0
    album_info = _album_download_info(track_data)
    return {
        **album_info,
        "catalogue_context": catalogue_context,
        "title": title,
        "artist": artist,
        "album": str(album).strip(),
        "duration_ms": duration_ms,
        "deezer_id": deezer_track_id(track_data),
        "tidal_id": tidal_track_id(track_data),
    }


def _int(value: Any) -> Optional[int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def track_isrc(track_data: Any) -> Optional[str]:
    """the isrc a download task's track came with, wherever its source put it"""
    if not isinstance(track_data, dict):
        return None
    external = track_data.get("external_ids") if isinstance(track_data.get("external_ids"), dict) else {}
    return str(track_data.get("isrc") or external.get("isrc") or "").strip().upper() or None


def _album_download_info(track_data: Dict[str, Any]) -> Dict[str, Any]:
    """what a catalogue source needs to take the song from its album (#2443):
    whether the task is part of an album download (the artist page's album
    download, the wishlist's album grouping), the album's own artist (a
    compilation's track artist isn't it), its track count, the song's isrc
    and number. a single song from a playlist is no album download, so a
    source doesn't spend an album lookup on it"""
    explicit = bool(track_data.get("_is_explicit_album_download"))
    album_ctx = track_data.get("_explicit_album_context") if explicit else None
    album_ctx = album_ctx if isinstance(album_ctx, dict) else {}
    plain_album = track_data.get("album") if isinstance(track_data.get("album"), dict) else {}
    artist_ctx = track_data.get("_explicit_artist_context") if explicit else None
    album_artist = _artist_name(artist_ctx) if artist_ctx else ""
    out: Dict[str, Any] = {
        "album_download": explicit,
        "album_artist": album_artist,
        "album_tracks": _int(album_ctx.get("total_tracks") or plain_album.get("total_tracks")),
        "track_number": _int(track_data.get("track_number")),
        "isrc": track_isrc(track_data),
    }
    if explicit and album_ctx.get("name"):
        out["album_name"] = str(album_ctx["name"]).strip()
    return out


__all__ = ["track_hint_context", "current_track_hint", "hint_from_track", "deezer_track_id", "tidal_track_id",
           "track_isrc"]
