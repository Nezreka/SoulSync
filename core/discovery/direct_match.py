"""identify a mirrored track by its own id when the playlist and the
metadata source are the same service (#1566).

a mirrored deezer playlist already knows each track's deezer id. with deezer
as the metadata source, searching deezer by artist + title for that track can
only lose: the search can miss it or pick a reprise / karaoke version (#1565),
while /track/{id} is the exact track. same for spotify playlists with spotify
as the source, and apple music (itunes_link) playlists with itunes as the
source (#2377): apple's search misses plenty of tracks /lookup?id= finds.

returns the same Track object a search would, so the rest of identification
stores it unchanged. anything that doesn't pan out returns None and the
normal search runs, so this can never do worse than before.

a mirrored beatport track has no id any metadata source knows, but it does
have an isrc: the beatport page that filled the mirror filed each track in the
metadata cache by its beatport id, isrc included. that isrc is looked up on
the active source instead (core.discovery.isrc_match).
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.direct_match")

# mirror sources whose source_track_id is that service's own track id
_DEEZER_SOURCES = frozenset({"deezer"})
_SPOTIFY_SOURCES = frozenset({"spotify", "spotify_public"})
_BEATPORT_SOURCES = frozenset({"beatport"})
# itunes_link: an apple music mirror. itunes: a user playlist track whose page
# was an itunes result (core.playlists.track_origin)
_ITUNES_SOURCES = frozenset({"itunes_link", "itunes"})
_SPOTIFY_ID_RE = re.compile(r"[A-Za-z0-9]{22}")


def direct_source_match(
    playlist_source: str,
    discovery_source: str,
    use_spotify: bool,
    source_track_id: Any,
    spotify_client: Any = None,
    fallback_client: Any = None,
    artist: str = "",
) -> Optional[Any]:
    """the track itself, fetched by id, or None to fall back to the search.
    ``artist`` is who the playlist says it's by: an isrc is sometimes given to
    the wrong song."""
    track_id = str(source_track_id or "").strip()
    if not track_id:
        return None
    playlist_source = (playlist_source or "").lower()
    discovery_source = (discovery_source or "").lower()

    try:
        if (playlist_source in _DEEZER_SOURCES and discovery_source == "deezer"
                and not use_spotify):
            return _deezer_track(fallback_client, track_id)
        if playlist_source in _SPOTIFY_SOURCES and discovery_source == "spotify":
            if use_spotify:
                return _spotify_track(spotify_client, track_id)
            # "spotify (no auth)": the metadata client is spotify itself,
            # reading the same catalogue without a login. the id is still the
            # exact track, album and all (#2331), where a search picks any
            # of the albums the song is on
            if _is_spotify_client(fallback_client):
                return _spotify_track(fallback_client, track_id)
        if (playlist_source in _ITUNES_SOURCES and discovery_source == "itunes"
                and not use_spotify):
            return _itunes_track(fallback_client, track_id)
        if playlist_source == "isrc":
            # a song from a file that named its isrc (core.playlists.file_lists)
            from core.discovery.isrc_match import isrc_match
            return isrc_match(track_id, discovery_source, use_spotify,
                              spotify_client=spotify_client, fallback_client=fallback_client,
                              artists=[artist] if artist else [])
        if playlist_source in _BEATPORT_SOURCES:
            return _beatport_track(discovery_source, use_spotify, track_id,
                                   spotify_client, fallback_client)
    except Exception as e:  # noqa: BLE001 - a failed lookup just means search
        logger.debug("direct lookup failed for %s track %s: %s",
                     playlist_source, track_id, e)
    return None


def _deezer_track(client: Any, track_id: str) -> Optional[Any]:
    from core.deezer_client import DeezerClient, Track as DeezerTrack

    # deezer track ids are numbers; anything else isn't one
    if not track_id.isdigit() or not isinstance(client, DeezerClient):
        return None
    raw = client.get_track_raw(int(track_id))
    if not raw or not raw.get("id"):
        return None
    return DeezerTrack.from_deezer_track(raw)


def _itunes_client(client: Any) -> bool:
    try:
        from core.itunes_client import iTunesClient
    except Exception:  # noqa: BLE001
        return False
    return isinstance(client, iTunesClient)


def _itunes_track(client: Any, track_id: str) -> Optional[Any]:
    # apple track ids are numbers; anything else isn't one. home store only:
    # an id that store doesn't carry searches instead
    if not track_id.isdigit() or not _itunes_client(client):
        return None
    return client.get_tracks_by_ids([track_id]).get(track_id)


def prefetch_direct_matches(
    playlist_source: str,
    discovery_source: str,
    use_spotify: bool,
    source_track_ids: Iterable[Any],
    fallback_client: Any = None,
) -> None:
    """fetch a whole playlist's ids up front where the service can batch them,
    so each track's direct_source_match is then a cache read. apple's /lookup
    takes 50 ids a call; deezer and spotify fetch one at a time anyway.
    anything that fails here just leaves each track to fetch its own."""
    if ((playlist_source or "").lower() not in _ITUNES_SOURCES
            or (discovery_source or "").lower() != "itunes" or use_spotify
            or not _itunes_client(fallback_client)):
        return
    ids = [str(t or "").strip() for t in source_track_ids or []]
    ids = [t for t in ids if t.isdigit()]
    if not ids:
        return
    try:
        found = fallback_client.get_tracks_by_ids(ids)
        logger.info("apple music ids: %d of %d found in the %s store",
                    len(found), len(set(ids)), getattr(fallback_client, "country", "?"))
    except Exception as e:  # noqa: BLE001 - each track still tries on its own
        logger.debug("apple music id prefetch failed: %s", e)


def _is_spotify_client(client: Any) -> bool:
    try:
        from core.spotify_client import SpotifyClient
    except Exception:  # noqa: BLE001
        return False
    return isinstance(client, SpotifyClient)


def _spotify_track(client: Any, track_id: str) -> Optional[Any]:
    from core.spotify_client import Track as SpotifyTrack

    # a spotify id is 22 base62 chars; a placeholder like "mirrored_12" isn't
    if client is None or not _SPOTIFY_ID_RE.fullmatch(track_id):
        return None
    # allow_fallback=False: a spotify id must never be looked up in another
    # catalogue, where it could collide with a different track
    details = client.get_track_details(track_id, allow_fallback=False)
    raw = (details or {}).get("raw_data")
    # the no-auth reader hands back the raw track itself
    if not raw and isinstance(details, dict) and isinstance(details.get("album"), dict) \
            and details.get("artists"):
        raw = details
    if not raw or not raw.get("id"):
        return None
    return SpotifyTrack.from_spotify_track(raw)


def _beatport_track(discovery_source: str, use_spotify: bool, track_id: str,
                    spotify_client: Any, fallback_client: Any) -> Optional[Any]:
    from core.beatport.fetch import cached_track
    from core.discovery.isrc_match import isrc_match

    remembered = cached_track(track_id)
    if not remembered or not remembered.get('isrc'):
        return None
    artists = [a.get('name') for a in remembered.get('artists') or [] if isinstance(a, dict)]
    return isrc_match(remembered['isrc'], discovery_source, use_spotify,
                      spotify_client=spotify_client, fallback_client=fallback_client,
                      artists=artists or [remembered.get('artist', '')])
