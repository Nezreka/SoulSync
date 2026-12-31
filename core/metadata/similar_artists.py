"""MusicMap similar-artist helpers for metadata API."""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional

import requests

from core.metadata import registry as metadata_registry
from core.metadata.album_tracks import _artist_catalog_weight
from core.metadata.artist_image import _extract_artist_image_url
from core.metadata.discography import (
    _extract_lookup_value,
    _normalize_artist_name,
    _search_artists_for_source,
)
from core.metadata.lookup import MetadataLookupOptions
from utils.logging_config import get_logger

logger = get_logger("metadata.similar_artists")

__all__ = [
    "get_musicmap_similar_artists",
    "iter_musicmap_similar_artist_events",
    "clean_musicmap_artist_name",
]


_PLACEHOLDER_ARTIST_NAMES = {
    'unknown',
    'unknown artist',
    'unknown artists',
    'various artists',
    'no artist',
    'none',
    'n/a',
}


def clean_musicmap_artist_name(artist_name: str) -> Optional[str]:
    """Return a single safe artist name for MusicMap, or None to skip lookup."""
    name = ' '.join(str(artist_name or '').strip().split())
    if not name:
        return None

    if (name.startswith('[') and name.endswith(']')) or (name.startswith('(') and name.endswith(')')):
        return None

    # the lead artist (#1178): MusicMap has no page for a joined string
    from core.library2.artist_lookup import credit_knowledge
    from core.matching.artist_credit import lookup_name
    # a band the library knows stays whole in the query, a spaced "|" cuts
    # and an unspaced one is part of the name ("M|O|O|N")
    name = lookup_name(name, is_act=credit_knowledge()["is_act"]) or name
    normalized = _normalize_artist_name(name)
    if not normalized or normalized in _PLACEHOLDER_ARTIST_NAMES:
        return None
    if len(name) > 120:
        return None
    if any(ch in name for ch in '<>{}'):
        return None
    return name


def _get_source_chain_for_lookup(options: MetadataLookupOptions) -> List[str]:
    primary_source = metadata_registry.get_primary_source()
    source_chain = list(metadata_registry.get_source_priority(primary_source))
    override = (options.source_override or '').strip().lower()

    if override:
        source_chain = [override] + [source for source in source_chain if source != override]

    if not options.allow_fallback:
        source_chain = source_chain[:1]

    return source_chain


def _fetch_musicmap_similar_artist_names(artist_name: str) -> List[str]:
    """Fetch similar artist names from MusicMap."""
    lookup_artist_name = clean_musicmap_artist_name(artist_name)
    if not lookup_artist_name:
        raise ValueError('Artist name is not suitable for MusicMap lookup')

    from bs4 import BeautifulSoup
    from urllib.parse import quote_plus

    url_artist = quote_plus(lookup_artist_name)
    musicmap_url = f'https://www.music-map.com/{url_artist}'

    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5',
    }

    logger.debug("Fetching MusicMap: %s", musicmap_url)
    response = requests.get(musicmap_url, headers=headers, timeout=10)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, 'html.parser')
    gnod_map = soup.find(id='gnodMap')
    if not gnod_map:
        raise ValueError('Could not find artist map on MusicMap')

    searched_artist_lower = _normalize_artist_name(lookup_artist_name)
    similar_artist_names: List[str] = []
    seen_names = set()

    for anchor in gnod_map.find_all('a'):
        artist_text = anchor.get_text(strip=True)
        normalized_name = _normalize_artist_name(artist_text)
        if not normalized_name or normalized_name == searched_artist_lower or normalized_name in seen_names:
            continue
        seen_names.add(normalized_name)
        similar_artist_names.append(artist_text)

    logger.debug("Found %s similar artists from MusicMap", len(similar_artist_names))
    return similar_artist_names


# how many search results a musicmap name is checked against. one request
# either way; the first hit is often a namesake (deezer ranks a 78-fan
# "Korn" above the real band, a 16-fan "Cold" above Cold)
_MATCH_SEARCH_LIMIT = 10

# letters bands swap in as styling: KoЯn, P!nk, Ke$ha
_LOOKALIKES = str.maketrans({'я': 'r', '!': 'i', '$': 's', 'ø': 'o'})


def _name_keys(value: Any) -> set:
    """the forms a name can match under: accents dropped, punctuation and
    spaces dropped, with and without the look-alike letters read back."""
    text = unicodedata.normalize('NFKD', str(value or '').casefold())
    text = ''.join(ch for ch in text if not unicodedata.combining(ch))
    keys = set()
    for form in (text, text.translate(_LOOKALIKES)):
        key = ''.join(ch for ch in form if ch.isalnum())
        if key:
            keys.add(key)
    return keys


def _pick_named_artist(search_results: List[Any], artist_name: str) -> Optional[Any]:
    """the search result that IS this name, or None. never a blind first
    result or a near spelling: that stored Colde for Cold and a thai pop act
    for Korn. among namesakes the biggest catalog wins."""
    target = _name_keys(artist_name)
    if not target:
        return None
    named = [
        a for a in search_results or []
        if _name_keys(_extract_lookup_value(a, 'name', 'artist_name', 'title')) & target
    ]
    return max(named, key=_artist_catalog_weight) if named else None


def _cached_artist_image_url(url: Optional[str]) -> Optional[str]:
    """Register a remote artist image with the cache and return its local URL.

    Fails OPEN: any problem (cache disabled, registration error) yields the
    original url, so a broken cache can never be worse than the raw link.
    """
    if not url or not str(url).startswith(('http://', 'https://')):
        return url
    try:
        from core.image_cache import cached_image_url
        return cached_image_url(url) or url
    except Exception as exc:   # noqa: BLE001 - never fail a listing over art
        logger.debug("similar-artist image cache registration failed: %s", exc)
        return url


def _build_similar_artist_payload(artist_data: Any, source: str) -> Optional[Dict[str, Any]]:
    artist_id = _extract_lookup_value(artist_data, 'id', 'artist_id', 'spotify_id', 'itunes_id', 'deezer_id')
    if not artist_id:
        return None

    if isinstance(artist_data, dict):
        name = artist_data.get('name') or artist_data.get('artist_name') or artist_data.get('title')
        genres = artist_data.get('genres') or []
        popularity = artist_data.get('popularity') or artist_data.get('rank') or 0
    else:
        name = (
            getattr(artist_data, 'name', None)
            or getattr(artist_data, 'artist_name', None)
            or getattr(artist_data, 'title', None)
        )
        genres = getattr(artist_data, 'genres', None) or []
        popularity = getattr(artist_data, 'popularity', None) or getattr(artist_data, 'rank', None) or 0

    if isinstance(genres, str):
        genres = [genres]
    elif not isinstance(genres, list):
        try:
            genres = list(genres)
        except TypeError:
            genres = []

    try:
        popularity = int(popularity or 0)
    except Exception:
        popularity = 0

    return {
        'id': str(artist_id),
        'name': str(name or artist_id),
        # Served FIRST-PARTY through SoulSync's image cache, like every other
        # artwork surface (core.metadata.artwork._browser_safe_image_url does
        # the same). These bubbles were the one place still handing the
        # browser a raw third-party CDN url, so a privacy browser or content
        # blocker dropped the request and the bubble stayed empty while the
        # url itself was perfectly valid — wishx saw exactly that in Brave
        # AND LibreWolf, with his hover-preview extension (which fetches from
        # the extension context, not the page) still showing the image (#1201).
        'image_url': _cached_artist_image_url(_extract_artist_image_url(artist_data)),
        'genres': genres,
        'popularity': popularity,
        'source': source,
    }


def _resolve_musicmap_artist_source_ids(artist_name: str, source_chain: List[str]) -> Dict[str, Optional[str]]:
    searched_source_ids: Dict[str, Optional[str]] = {}

    for source in source_chain:
        client = metadata_registry.get_client_for_source(source)
        if not client:
            searched_source_ids[source] = None
            continue

        search_results = _search_artists_for_source(source, client, artist_name, limit=_MATCH_SEARCH_LIMIT)
        searched = _pick_named_artist(search_results, artist_name)
        searched_source_ids[source] = _extract_lookup_value(searched, 'id', 'artist_id')

    return searched_source_ids


def _match_musicmap_similar_artist(
    candidate_name: str,
    source_chain: List[str],
    searched_artist_name: str,
    searched_source_ids: Dict[str, Optional[str]],
) -> tuple[Optional[str], Optional[Dict[str, Any]]]:
    target_name = _normalize_artist_name(candidate_name)
    searched_name = _normalize_artist_name(searched_artist_name)

    for source in source_chain:
        client = metadata_registry.get_client_for_source(source)
        if not client:
            continue

        search_results = _search_artists_for_source(source, client, candidate_name, limit=_MATCH_SEARCH_LIMIT)
        if not search_results:
            continue

        matched_artist = _pick_named_artist(search_results, candidate_name)
        if not matched_artist:
            continue

        matched_name = _normalize_artist_name(
            _extract_lookup_value(matched_artist, 'name', 'artist_name', 'title')
        )
        if matched_name and matched_name == searched_name:
            continue

        matched_id = _extract_lookup_value(matched_artist, 'id', 'artist_id')
        if not matched_id:
            continue

        if str(matched_id) == str(searched_source_ids.get(source) or ''):
            continue

        payload = _build_similar_artist_payload(matched_artist, source)
        if not payload:
            continue

        if source == 'itunes' and not payload.get('image_url') and hasattr(client, 'get_artist'):
            try:
                full_artist = client.get_artist(str(matched_id))
                # BOTH assignments go through the cache like the builder's —
                # this late enrichment path was writing raw CDN urls straight
                # onto the payload, so an iTunes-sourced bubble kept the exact
                # third-party link #1201 is about.
                image_url = _extract_artist_image_url(full_artist)
                if image_url:
                    payload['image_url'] = _cached_artist_image_url(image_url)
                elif hasattr(client, '_get_artist_image_from_albums'):
                    album_image_url = client._get_artist_image_from_albums(str(matched_id))
                    if album_image_url:
                        payload['image_url'] = _cached_artist_image_url(album_image_url)
            except Exception as exc:
                logger.debug("Could not enrich iTunes image for %s: %s", matched_id, exc)

        if target_name and _normalize_artist_name(payload['name']) == searched_name:
            continue

        return source, payload

    return None, None


def iter_musicmap_similar_artist_events(
    artist_name: str,
    limit: int = 20,
    source_override: Optional[str] = None,
):
    """Yield MusicMap similar-artist events using source priority."""
    lookup_artist_name = clean_musicmap_artist_name(artist_name)
    if not lookup_artist_name:
        yield {
            'type': 'error',
            'error': 'Artist name is not suitable for MusicMap lookup',
            'status_code': 400,
        }
        return

    try:
        source_chain = _get_source_chain_for_lookup(
            MetadataLookupOptions(source_override=source_override, allow_fallback=True)
        )
        available_sources = [source for source in source_chain if metadata_registry.get_client_for_source(source)]
        if not available_sources:
            yield {
                'type': 'error',
                'error': 'No metadata providers available for similar artist matching',
                'status_code': 503,
            }
            return

        similar_artist_names = _fetch_musicmap_similar_artist_names(lookup_artist_name)
        searched_source_ids = _resolve_musicmap_artist_source_ids(lookup_artist_name, source_chain)

        yield {
            'type': 'start',
            'artist_name': lookup_artist_name,
            'total_found': len(similar_artist_names),
            'source_priority': source_chain,
        }

        matched_count = 0
        seen_names = set()
        seen_ids = set()

        for candidate_name in similar_artist_names[:limit]:
            normalized_candidate = _normalize_artist_name(candidate_name)
            if not normalized_candidate or normalized_candidate in seen_names:
                continue

            source, payload = _match_musicmap_similar_artist(
                candidate_name,
                source_chain,
                lookup_artist_name,
                searched_source_ids,
            )
            if not payload:
                continue

            payload_id = str(payload.get('id') or '')
            if payload_id in seen_ids:
                continue

            seen_names.add(normalized_candidate)
            seen_ids.add(payload_id)
            matched_count += 1

            yield {
                'type': 'artist',
                'artist': payload,
                'source': source,
            }

        yield {
            'type': 'complete',
            'complete': True,
            'total': matched_count,
            'total_found': len(similar_artist_names),
            'artist_name': lookup_artist_name,
            'source_priority': source_chain,
        }

    except requests.exceptions.RequestException as exc:
        logger.debug("Error fetching MusicMap for %s: %s", artist_name, exc)
        # A 404 from MusicMap means the artist simply has no map page — that's a
        # not-found, not a fetch failure. Surface the real HTTP status (when the
        # exception carries a response) so callers classify it correctly instead
        # of flattening every network-layer error to a 502 "error". Timeouts /
        # connection errors carry no response → fall back to 502 (still an error).
        resp = getattr(exc, 'response', None)
        status_code = getattr(resp, 'status_code', None) or 502
        yield {
            'type': 'error',
            'error': f'Failed to fetch from MusicMap: {exc}',
            'status_code': status_code,
        }
    except ValueError as exc:
        status_code = 404 if 'Could not find artist map on MusicMap' in str(exc) else 400
        yield {
            'type': 'error',
            'error': str(exc),
            'status_code': status_code,
        }
    except Exception as exc:
        logger.error("Error streaming similar artists for %s: %s", artist_name, exc)
        yield {
            'type': 'error',
            'error': str(exc),
            'status_code': 500,
        }


def _fallback_similar_artist_names(artist_name: str,
                                   searched_source_ids: Dict[str, Optional[str]]) -> List[str]:
    """Similar artists from the providers' own lists, for an artist MusicMap
    has no page for (smaller and newer acts: "Gizmo & Mac" is a 404 there).
    The taste map on this server first, which asks nobody, then Last.fm's
    similar artists when a key is set up and Deezer's related artists, which
    need no key."""
    names: List[str] = []
    seen: set = set()

    def add(name: Any) -> None:
        key = _normalize_artist_name(str(name or ''))
        if key and key not in seen and key != _normalize_artist_name(artist_name):
            seen.add(key)
            names.append(str(name))

    from core.discovery import taste_map
    for name in taste_map.like(artist_name, 30, mbid=searched_source_ids.get('musicbrainz')):
        add(name)
    if len(names) >= 20:
        return names

    try:
        from core.settings import config_manager
        api_key = config_manager.get('lastfm.api_key', '')
        if api_key:
            from core.lastfm_client import LastFMClient
            for row in LastFMClient(api_key=api_key).get_similar_artists(artist_name, limit=30) or []:
                add(row.get('name') if isinstance(row, dict) else row)
    except Exception as exc:  # noqa: BLE001 - the next source still runs
        logger.debug("Last.fm similar artists for %s failed: %s", artist_name, exc)

    # nothing from last.fm (not set up, or the key refused without pro from
    # 1 december 2026): listenbrainz's similar artists, when the lookup above
    # already found the musicbrainz id (no extra musicbrainz call here)
    mbid = searched_source_ids.get('musicbrainz')
    if not names and mbid:
        try:
            from core import listenbrainz_public
            for row in listenbrainz_public.similar_artists(str(mbid), limit=30):
                add(row.get('name'))
        except Exception as exc:  # noqa: BLE001
            logger.debug("ListenBrainz similar artists for %s failed: %s", artist_name, exc)

    try:
        deezer_id = searched_source_ids.get('deezer')
        client = metadata_registry.get_client_for_source('deezer')
        if client is not None and not deezer_id and hasattr(client, 'search_artists'):
            hit = _pick_named_artist(client.search_artists(artist_name, limit=5) or [], artist_name)
            deezer_id = getattr(hit, 'id', None) or (hit.get('id') if isinstance(hit, dict) else None)
        if client is not None and deezer_id and hasattr(client, '_api_get'):
            data = client._api_get(f'artist/{deezer_id}/related', {'limit': 30}) or {}
            for row in data.get('data') or []:
                add(row.get('name'))
    except Exception as exc:  # noqa: BLE001
        logger.debug("Deezer related artists for %s failed: %s", artist_name, exc)
    return names


def iter_fallback_similar_artist_events(
    artist_name: str,
    limit: int = 20,
    source_override: Optional[str] = None,
):
    """The same events as the MusicMap stream, from the providers' own lists.
    Every name is matched exactly as a MusicMap name is."""
    lookup_artist_name = clean_musicmap_artist_name(artist_name) or str(artist_name or '').strip()
    try:
        source_chain = _get_source_chain_for_lookup(
            MetadataLookupOptions(source_override=source_override, allow_fallback=True)
        )
        searched_source_ids = _resolve_musicmap_artist_source_ids(lookup_artist_name, source_chain)
        names = _fallback_similar_artist_names(lookup_artist_name, searched_source_ids)
        yield {'type': 'start', 'artist_name': lookup_artist_name, 'total_found': len(names),
               'source_priority': source_chain, 'fallback': True}
        matched = 0
        seen_ids: set = set()
        for candidate_name in names:
            if matched >= limit:
                break
            source, payload = _match_musicmap_similar_artist(
                candidate_name, source_chain, lookup_artist_name, searched_source_ids)
            if not payload:
                continue
            payload_id = str(payload.get('id') or '')
            if payload_id in seen_ids:
                continue
            seen_ids.add(payload_id)
            matched += 1
            yield {'type': 'artist', 'artist': payload, 'source': source}
        yield {'type': 'complete', 'complete': True, 'total': matched, 'total_found': len(names),
               'artist_name': lookup_artist_name, 'source_priority': source_chain}
    except Exception as exc:  # noqa: BLE001
        logger.error("Error streaming fallback similar artists for %s: %s", artist_name, exc)
        yield {'type': 'complete', 'complete': True, 'total': 0, 'total_found': 0,
               'artist_name': lookup_artist_name}


def get_musicmap_similar_artists(
    artist_name: str,
    limit: int = 20,
    source_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Return matched MusicMap similar artists as a single payload."""
    artists: List[Dict[str, Any]] = []
    total_found = 0
    error_message = None
    status_code = 500
    source_priority: List[str] = []

    for event in iter_musicmap_similar_artist_events(
        artist_name,
        limit=limit,
        source_override=source_override,
    ):
        if event.get('type') == 'start':
            total_found = event.get('total_found', 0)
            source_priority = event.get('source_priority', [])
        elif event.get('type') == 'artist' and event.get('artist'):
            artists.append(event['artist'])
        elif event.get('type') == 'complete':
            total_found = event.get('total_found', total_found)
            source_priority = event.get('source_priority', source_priority)
        elif event.get('type') == 'error':
            error_message = event.get('error', 'Unknown error')
            status_code = int(event.get('status_code') or status_code or 500)
            break

    if error_message:
        return {
            'success': False,
            'error': error_message,
            'status_code': status_code,
            'artist': artist_name,
            'similar_artists': [],
            'total_found': total_found,
            'total_matched': 0,
            'source_priority': source_priority,
        }

    return {
        'success': True,
        'artist': artist_name,
        'similar_artists': artists,
        'total_found': total_found,
        'total_matched': len(artists),
        'source_priority': source_priority,
    }
