"""identify a mirrored track by its own id when the playlist and the
metadata source are the same service (#1566).

a mirrored deezer playlist already knows each track's deezer id. with deezer
as the metadata source, searching deezer by artist + title for that track can
only lose: the search can miss it or pick a reprise / karaoke version (#1565),
while /track/{id} is the exact track. same for spotify playlists with spotify
as the source, and for apple music links with itunes as the source: apple's
search misses tracks its lookup?id= returns (#2377).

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
from typing import Any, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.direct_match")

# mirror sources whose source_track_id is that service's own track id
_DEEZER_SOURCES = frozenset({"deezer"})
_SPOTIFY_SOURCES = frozenset({"spotify", "spotify_public"})
_BEATPORT_SOURCES = frozenset({"beatport"})
# an apple music link mirror stores apple's track id; a user playlist's origin
# from an apple page is filed as "itunes"
_ITUNES_SOURCES = frozenset({"itunes_link", "itunes"})
_SPOTIFY_ID_RE = re.compile(r"[A-Za-z0-9]{22}")


def direct_source_match(
    playlist_source: str,
    discovery_source: str,
    use_spotify: bool,
    source_track_id: Any,
    spotify_client: Any = None,
    fallback_client: Any = None,
) -> Optional[Any]:
    """the track itself, fetched by id, or None to fall back to the search."""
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


def _itunes_track(client: Any, track_id: str) -> Optional[Any]:
    from core.itunes_client import iTunesClient, Track as ITunesTrack

    # apple track ids are numbers; anything else isn't one
    if not track_id.isdigit() or not isinstance(client, iTunesClient):
        return None
    details = client.get_track_details(track_id)
    raw = (details or {}).get("raw_data")
    # a playlist can hold a music video, which the lookup also returns as a
    # track; the search only takes songs
    if not raw or not raw.get("trackId") or raw.get("kind") != "song":
        return None
    # the same clean artist name a search would have given the track
    return ITunesTrack.from_itunes_track(raw, clean_artist_name=details.get("primary_artist"))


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
