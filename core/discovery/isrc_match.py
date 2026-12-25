"""identify a track by its isrc instead of searching for it.

an isrc names one recording. beatport hands one over with every track, and
spotify (``isrc:`` search), deezer (``/track/isrc:<code>``) and musicbrainz
(``/isrc/<code>``) can look it up directly, so the exact recording comes back: the extended mix stays the
extended mix instead of whatever version a title search ranks first.

isrcs do get reused and mis-assigned now and then, so a hit only counts when
one of its artists agrees with the source's. anything that doesn't pan out is
None and the normal search runs, so this can never do worse than before.

same contract as direct_match: returns the provider's own Track object, the
one a search would have returned, so the caller stores it unchanged.
"""

from __future__ import annotations

import re
from typing import Any, Iterable, List, Optional

from utils.logging_config import get_logger

logger = get_logger("discovery.isrc_match")

_ISRC_RE = re.compile(r'^[A-Z]{2}[A-Z0-9]{3}\d{7}$')


def clean_isrc(value: Any) -> str:
    """an isrc in its canonical form, or '' when it isn't one."""
    code = re.sub(r'[\s-]', '', str(value or '')).upper()
    return code if _ISRC_RE.match(code) else ''


def _norm(name: Any) -> str:
    return re.sub(r'[^0-9a-z]+', '', str(name or '').casefold())


def artists_agree(wanted: Iterable[Any], got: Iterable[Any]) -> bool:
    """true when one of the source's artists is one of the hit's. a name
    contained in the other counts ("Armin van Buuren" vs "Armin van Buuren &
    Funk Tribu"). no source artists means nothing to check against."""
    want = [n for n in (_norm(w) for w in wanted or []) if len(n) >= 2]
    if not want:
        return True
    have = [n for n in (_norm(g) for g in got or []) if n]
    return any(w in h or h in w for w in want for h in have)


def _spotify_items(client: Any, code: str, limit: int = 5) -> List[dict]:
    if client is None or not getattr(client, 'sp', None):
        return []
    # the isrc: field needs the real api. the no-auth path can't do it, and a
    # free-text search for the code would match nothing useful
    try:
        if not client.is_spotify_authenticated() or client._free_active():
            return []
    except Exception:
        return []
    results = client.sp.search(q=f"isrc:{code}", type="track", limit=limit)
    return ((results or {}).get('tracks') or {}).get('items') or []


def _spotify_isrc(client: Any, code: str) -> Optional[Any]:
    from core.spotify_client import Track as SpotifyTrack

    for raw in _spotify_items(client, code):
        if raw and raw.get('id'):
            try:
                from core.metadata.cache import get_metadata_cache
                # the discovery workers read the full album from here
                get_metadata_cache().store_entity('spotify', 'track', raw['id'], raw)
            except Exception as e:  # noqa: BLE001
                logger.debug("spotify isrc cache write failed: %s", e)
            return SpotifyTrack.from_spotify_track(raw)
    return None


def _deezer_item(client: Any, code: str) -> Optional[dict]:
    from core.deezer_client import DeezerClient

    if not isinstance(client, DeezerClient):
        return None
    # public endpoint: a stale oauth token would fail it outright
    raw = client._api_get(f"/track/isrc:{code}", use_token=False)
    if not isinstance(raw, dict) or raw.get('error') or not raw.get('id'):
        return None
    return raw


def _deezer_isrc(client: Any, code: str) -> Optional[Any]:
    from core.deezer_client import Track as DeezerTrack

    raw = _deezer_item(client, code)
    return DeezerTrack.from_deezer_track(raw) if raw else None


def _musicbrainz_isrc(client: Any, code: str, artists: Iterable[Any]) -> Optional[Any]:
    # #2067: musicbrainz has an exact lookup by isrc too. the client picks the
    # recording whose artist agrees when several share the code.
    lookup = getattr(client, 'track_by_isrc', None)
    return lookup(code, artists=artists) if callable(lookup) else None


def releases_with(isrc: Any, source: str, client: Any) -> List[Any]:
    """the releases of ``source`` the song of this isrc is on, as its own
    album objects. finds a release without its artist or title being right.
    [] when the source knows none, or can't look a song up by isrc; raises
    when it doesn't answer."""
    code = clean_isrc(isrc)
    if not code or client is None:
        return []
    if source == 'spotify':
        from core.spotify_client import Album as SpotifyAlbum
        albums = [(raw or {}).get('album') or {} for raw in _spotify_items(client, code, limit=10)]
        return [SpotifyAlbum.from_spotify_album(album) for album in albums if album.get('id')]
    if source == 'deezer':
        # one track a code, and its album without a track count or a date
        album_id = ((_deezer_item(client, code) or {}).get('album') or {}).get('id')
        album = client.get_album(str(album_id)) if album_id else None
        return [album] if album else []
    lookup = getattr(client, 'albums_by_isrc', None) if source == 'musicbrainz' else None
    return lookup(code) if callable(lookup) else []


def isrc_match(
    isrc: Any,
    discovery_source: str,
    use_spotify: bool,
    spotify_client: Any = None,
    fallback_client: Any = None,
    artists: Iterable[Any] = (),
) -> Optional[Any]:
    """the provider's track for this isrc, or None to fall back to search."""
    code = clean_isrc(isrc)
    if not code:
        return None
    source = (discovery_source or '').lower()
    try:
        if use_spotify and source == 'spotify':
            track = _spotify_isrc(spotify_client, code)
        elif source == 'deezer' and not use_spotify:
            track = _deezer_isrc(fallback_client, code)
        elif source == 'musicbrainz' and not use_spotify:
            track = _musicbrainz_isrc(fallback_client, code, artists)
        else:
            return None
    except Exception as e:  # noqa: BLE001 - a failed lookup just means search
        logger.debug("isrc lookup failed for %s on %s: %s", code, source, e)
        return None
    if track is None:
        return None
    wanted = list(artists or [])
    if not artists_agree(wanted, getattr(track, 'artists', None) or []):
        logger.info("isrc %s on %s came back as %s by %s, not %s; searching instead",
                    code, source, getattr(track, 'name', '?'),
                    ', '.join(getattr(track, 'artists', None) or []), ', '.join(map(str, wanted)))
        return None
    return track
