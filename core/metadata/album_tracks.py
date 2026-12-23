"""Album-track lookup helpers for metadata API."""

from __future__ import annotations

from dataclasses import replace
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, List, Optional

from core.metadata import registry as metadata_registry
from core.source_ids import id_keys
from core.metadata.lookup import MetadataLookupOptions
from core.metadata.types import Album
from utils.logging_config import get_logger

logger = get_logger("metadata.album_tracks")


# Per-source typed converter dispatch. Powers the typed path inside
# ``_build_album_info`` — when the caller knows which provider the raw
# response came from, route through the canonical Album converter
# instead of duck-typing every field. Sources missing from this map
# fall through to the legacy duck-typed path.
_TYPED_ALBUM_CONVERTERS: Dict[str, Callable[[Dict[str, Any]], Album]] = {
    'spotify': Album.from_spotify_dict,
    'itunes': Album.from_itunes_dict,
    'deezer': Album.from_deezer_dict,
    'discogs': Album.from_discogs_dict,
    'musicbrainz': Album.from_musicbrainz_dict,
    'hydrabase': Album.from_hydrabase_dict,
    'qobuz': Album.from_qobuz_dict,
}

__all__ = [
    "get_album_artist_identity_for_source",
    "get_album_for_source",
    "get_album_tracks_for_source",
    "get_artist_album_tracks",
    "get_artist_albums_for_source",
    "get_track_artist_identity_for_source",
    "resolve_album_reference",
]


def _extract_lookup_value(value: Any, *names: str, default: Any = None) -> Any:
    if value is None:
        return default

    for name in names:
        if isinstance(value, dict):
            if name in value and value[name] is not None:
                return value[name]
        else:
            candidate = getattr(value, name, None)
            if candidate is not None:
                return candidate
    return default


def _normalize_artist_name(value: Any) -> str:
    """The single definition of the artist-name fold for this package.

    `discography.py` carried a byte-identical copy; it imports this module
    already, so the shared definition lives on THIS side of that edge. The
    reverse direction is a circular import.
    """
    return (value or '').strip().casefold()


def _get_source_chain_for_lookup(options: MetadataLookupOptions) -> List[str]:
    primary_source = metadata_registry.get_primary_source()
    source_chain = list(metadata_registry.get_source_priority(primary_source))
    override = (options.source_override or '').strip().lower()

    if override:
        source_chain = [override] + [source for source in source_chain if source != override]

    if not options.allow_fallback:
        source_chain = source_chain[:1]

    return source_chain


def _search_artists_for_source(source: str, client: Any, artist_name: str, limit: int = 5) -> List[Any]:
    if not client or not hasattr(client, 'search_artists'):
        return []

    try:
        kwargs = {'limit': limit}
        if source == 'spotify':
            kwargs['allow_fallback'] = False
        return client.search_artists(artist_name, **kwargs) or []
    except Exception as exc:
        logger.debug("Could not search %s for %s: %s", source, artist_name, exc)
        return []


def _search_albums_for_source(source: str, client: Any, query: str, limit: int = 5) -> List[Any]:
    if not client or not hasattr(client, 'search_albums'):
        return []

    try:
        kwargs = {'limit': limit}
        if source == 'spotify':
            kwargs['allow_fallback'] = False
        return client.search_albums(query, **kwargs) or []
    except Exception as exc:
        logger.debug("Could not search %s for %s: %s", source, query, exc)
        return []


def _artist_catalog_weight(artist: Any) -> tuple:
    """Rank same-named search results: catalog size, then popularity.

    §62.5: providers carry FRAGMENT artist entries under the exact same name
    (Deezer lists five "Hiroyuki Sawano"s; the first exact hit had 4 albums,
    the real one 104). Catalog size (`nb_album`) is the direct discriminator;
    fan/follower counts (`nb_fan`, Spotify's `followers.total`, `popularity`)
    break remaining ties. Missing signals rank lowest, preserving the old
    first-exact-hit behavior when a source reports nothing."""
    def _num(value: Any) -> float:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0

    albums = _num(_extract_lookup_value(artist, 'nb_album', 'album_count'))
    followers = _extract_lookup_value(artist, 'followers')
    if isinstance(followers, dict):
        followers = followers.get('total')
    fans = max(_num(_extract_lookup_value(artist, 'nb_fan')), _num(followers))
    return (albums, fans, _num(_extract_lookup_value(artist, 'popularity')))


def _pick_best_artist_match(search_results: List[Any], artist_name: str) -> Optional[Any]:
    """Pick the search result whose artist NAME matches, or None.

    Exact (normalized) name wins; among SEVERAL exact hits the largest
    catalog/most-popular entry is chosen (§62.5 — provider-side fragment
    artists share the real entry's exact name). Otherwise the closest fuzzy
    match, but only if it's similar enough. Never a blind first result — that
    handed back an unrelated popular artist (#988: a Deezer name-search for
    "The Outfield" returning The Beatles) when the source's search doesn't
    actually contain the artist we asked for. Returning None lets the caller
    fall back / show nothing instead of the wrong artist's catalogue.
    """
    if not search_results:
        return None
    target_name = _normalize_artist_name(artist_name)
    if not target_name:
        return None
    exact: List[Any] = []
    best, best_ratio = None, 0.0
    for artist in search_results:
        candidate_name = _normalize_artist_name(
            _extract_lookup_value(artist, 'name', 'artist_name', 'title')
        )
        if not candidate_name:
            continue
        if candidate_name == target_name:
            exact.append(artist)
            continue
        ratio = SequenceMatcher(None, target_name, candidate_name).ratio()
        if ratio > best_ratio:
            best, best_ratio = artist, ratio
    if exact:
        return max(exact, key=_artist_catalog_weight)
    return best if best_ratio >= 0.85 else None


def _extract_track_items(api_tracks: Any) -> List[Dict[str, Any]]:
    if not api_tracks:
        return []
    if isinstance(api_tracks, dict):
        return api_tracks.get('items') or []
    if isinstance(api_tracks, list):
        return api_tracks
    return []


def _normalize_track_artists(track_item: Any) -> List[str]:
    artists = _extract_lookup_value(track_item, 'artists', default=[]) or []
    if isinstance(artists, (str, bytes)):
        artists = [artists]
    elif isinstance(artists, dict):
        artists = [artists]
    else:
        try:
            artists = list(artists)
        except TypeError:
            artists = [artists]

    normalized = []
    for artist in artists:
        artist_name = _extract_lookup_value(artist, 'name', 'artist_name', 'title')
        if not artist_name and isinstance(artist, str):
            artist_name = artist
        if artist_name:
            normalized.append(str(artist_name))
    return normalized


def _extract_album_track_items(album_data: Any, tracks_data: Any = None) -> List[Dict[str, Any]]:
    # An explicitly fetched complete list wins over the album's embedded page.
    supplied = _extract_track_items(tracks_data)
    if supplied:
        return supplied
    embedded_tracks = _extract_lookup_value(album_data, 'tracks', default=None)
    if isinstance(embedded_tracks, dict):
        items = embedded_tracks.get('items') or []
        if items:
            return items
    elif isinstance(embedded_tracks, list):
        if embedded_tracks:
            return embedded_tracks

    return _extract_track_items(tracks_data)


def _normalize_context_artists(artists: Any) -> List[Dict[str, Any]]:
    if not artists:
        return []

    if isinstance(artists, (str, bytes)):
        artists = [artists]
    elif isinstance(artists, dict):
        artists = [artists]
    else:
        try:
            artists = list(artists)
        except TypeError:
            artists = [artists]

    normalized: List[Dict[str, Any]] = []
    for artist in artists:
        if isinstance(artist, dict):
            name = _extract_lookup_value(artist, 'name', 'artist_name', 'title', default='') or ''
            artist_id = _extract_lookup_value(artist, 'id', 'artist_id', default='') or ''
            entry: Dict[str, Any] = {}
            if name:
                entry['name'] = str(name)
            if artist_id:
                entry['id'] = str(artist_id)
            genres = _extract_lookup_value(artist, 'genres', default=None)
            if genres is not None:
                entry['genres'] = genres
            if entry:
                normalized.append(entry)
            continue

        name = str(artist).strip()
        if name:
            normalized.append({'name': name})

    return normalized


def _build_album_info(album_data: Any, album_id: str, album_name: str = '',
                      artist_name: str = '', source: str = '') -> Dict[str, Any]:
    """Build the canonical SoulSync internal album-info dict.

    When ``source`` is provided AND maps to a known typed converter,
    routes through the canonical ``Album.from_<source>_dict()`` path —
    that single converter is the source of truth for that provider's
    wire shape. Falls back to the legacy duck-typed extraction when
    source is empty/unknown OR when the typed converter raises (so a
    converter bug can't break album resolution).

    See ``docs/metadata-types-migration.md`` for the broader plan.
    """
    typed_path_succeeded = None
    if source and isinstance(album_data, dict):
        converter = _TYPED_ALBUM_CONVERTERS.get(source.lower())
        if converter is not None:
            try:
                typed_path_succeeded = _build_album_info_typed(
                    album_data, album_id, album_name, artist_name, converter,
                )
            except Exception as exc:
                logger.debug(
                    "Typed album_info converter failed for source %s, falling "
                    "back to legacy path: %s", source, exc,
                )
    if typed_path_succeeded is not None:
        return typed_path_succeeded

    return _build_album_info_legacy(album_data, album_id, album_name, artist_name)


def _build_album_info_typed(album_data: Dict[str, Any], album_id: str,
                            album_name: str, artist_name: str,
                            converter: Callable[[Dict[str, Any]], Album]) -> Dict[str, Any]:
    """Typed path: convert raw → Album, apply caller fallbacks for
    fields the converter couldn't fill, return canonical dict."""
    album = converter(album_data)

    # Apply caller-provided fallbacks when the converter produced
    # empty values. The legacy path treated `album_id` / `album_name`
    # / `artist_name` as last-resort defaults.
    if not album.id:
        album = replace(album, id=album_id)
    # the deezer, itunes and qobuz clients answer already normalized ('name',
    # 'artists'), and the converters read only the raw keys. what the source
    # says in that shape comes before what the caller assumed: a soundtrack
    # opened from a performer's page was the performer's
    if not album.name:
        album = replace(album, name=str(album_data.get('name') or '') or album_name or album_id)
    if not album.artists or album.artists == ['Unknown Artist']:
        said = [a for a in _normalize_context_artists(album_data.get('artists'))
                if a.get('name') not in (None, '', 'Unknown Artist')]
        if said:
            album = replace(album, artists=[a['name'] for a in said],
                            artist_id=said[0].get('id') or album.artist_id)
        elif artist_name:
            album = replace(album, artists=[artist_name])

    ctx = album.to_context_dict()

    # the itunes and discogs clients return an already-normalized album
    # ('release_date'), while their converters read the raw api shape
    # ('releaseDate', 'year'), so the date came out empty and a matched
    # import filed under "Rise" instead of "[2013] Rise"
    if not ctx.get('release_date') and album_data.get('release_date'):
        ctx['release_date'] = str(album_data['release_date'])

    # Preserve original `images` list shape from the raw input — the
    # legacy path passed the source's full multi-resolution images
    # array through verbatim. Some downstream consumers iterate the
    # full list to pick a different size.
    raw_images = album_data.get('images')
    if isinstance(raw_images, list) and raw_images:
        ctx['images'] = raw_images
        # Legacy path also derived image_url from the first images entry
        # when the source-specific cover field wasn't populated. Match
        # that fallback so callers with Spotify-shaped raw images keep
        # getting an image_url out of providers whose typed converter
        # only checks source-native cover fields.
        if not ctx.get('image_url'):
            first = raw_images[0]
            if isinstance(first, dict):
                ctx['image_url'] = first.get('url') or ctx.get('image_url')

    for key in ('format', 'country', 'status', 'label', 'disambiguation', 'release_group_id', 'musicbrainz_release_id'):
        value = album_data.get(key)
        if value:
            ctx[key] = value

    return ctx


_ALBUM_TYPE_CANONICAL = {'album', 'single', 'ep', 'compilation'}


def _normalize_album_type(value: Any, default: str = 'album') -> str:
    """Map a raw album-type value from any source to the canonical
    lowercase token the path templates use (``album`` / ``single`` /
    ``ep`` / ``compilation``).

    Different metadata sources expose the album type under different
    keys AND with different casing — Tidal returns ``ALBUM``, MB
    returns ``Album``, Deezer's ``record_type`` is already lowercase.
    Without this normalization the legacy duck-typed builder accepted
    only Spotify-shaped lowercase ``album_type``, so every other
    source's discography ended up filed under ``Album/`` regardless
    of actual type (Discord report, CAL, 2026-05-12).

    Unknown values fall back to ``default`` rather than passing
    through — keeps stray strings out of the path template.
    """
    if value is None:
        return default
    v = str(value).strip().lower()
    if not v:
        return default
    if v in ('compile', 'compilations'):
        return 'compilation'
    return v if v in _ALBUM_TYPE_CANONICAL else default


def _build_album_info_legacy(album_data: Any, album_id: str,
                             album_name: str, artist_name: str) -> Dict[str, Any]:
    """Original duck-typed extraction. Kept as the fallback when the
    typed path can't apply (unknown source, non-dict input, converter
    error). Tracked for removal once every caller passes a recognized
    source — see migration plan."""
    images = _extract_lookup_value(album_data, 'images', default=[]) or []
    if not isinstance(images, list):
        images = list(images) if images else []

    artists = _normalize_context_artists(_extract_lookup_value(album_data, 'artists', default=[]))
    if not artists and artist_name:
        artists = [{'name': artist_name}]

    primary_artist = artists[0] if artists else {}
    resolved_artist_name = (
        _extract_lookup_value(primary_artist, 'name', default='')
        or artist_name
        or _extract_lookup_value(album_data, 'artist_name', 'artist', default='')
        or ''
    )
    resolved_artist_id = str(
        _extract_lookup_value(primary_artist, 'id', default='')
        or _extract_lookup_value(album_data, 'artist_id', default='')
        or ''
    ).strip()

    image_url = None
    if images:
        image_url = _extract_lookup_value(images[0], 'url')
    if not image_url:
        image_url = _extract_lookup_value(album_data, 'image_url', 'thumb_url')

    album_info = {
        'id': _extract_lookup_value(album_data, 'id', 'album_id', 'collectionId', 'release_id', default=album_id) or album_id,
        'name': _extract_lookup_value(album_data, 'name', 'title', default=album_name or album_id) or album_name or album_id,
        'artist': resolved_artist_name or '',
        'artist_name': resolved_artist_name or '',
        'artist_id': resolved_artist_id,
        'artists': artists,
        'image_url': image_url,
        'images': images,
        'release_date': _extract_lookup_value(album_data, 'release_date', default='') or '',
        'album_type': _normalize_album_type(
            _extract_lookup_value(
                album_data, 'album_type', 'record_type', 'type', 'primary-type',
                default=None,
            )
        ),
        'total_tracks': _extract_lookup_value(album_data, 'total_tracks', 'track_count', default=0) or 0,
    }
    for key in ('format', 'country', 'status', 'label', 'disambiguation', 'release_group_id', 'musicbrainz_release_id'):
        value = _extract_lookup_value(album_data, key, default='')
        if value:
            album_info[key] = value
    return album_info


def _build_album_track_entry(track_item: Any, album_info: Dict[str, Any], source: str) -> Dict[str, Any]:
    explicit_value = _extract_lookup_value(track_item, 'explicit', 'trackExplicitness', default=False)
    if isinstance(explicit_value, str):
        explicit_value = explicit_value.lower() == 'explicit'

    # Per-recording exact identifiers — drive the auto-import matcher's
    # fast paths (`core.imports.album_matching.find_exact_id_matches`).
    # Spotify/Deezer typically expose ISRC inside `external_ids.isrc`;
    # iTunes uses top-level `isrc`. MusicBrainz-aware sources expose MBID
    # similarly. Stripping these used to be invisible — until the matcher
    # learned to use them, then it became "fast paths never trigger in
    # production even though the unit tests pass" — pinned by the
    # production-shape test in test_album_matching_exact_id.py.
    external_ids = _extract_lookup_value(track_item, 'external_ids', default=None) or {}
    isrc = (
        _extract_lookup_value(track_item, 'isrc', default='') or ''
        or (external_ids.get('isrc') if isinstance(external_ids, dict) else '')
        or ''
    )
    mbid = (
        _extract_lookup_value(track_item, 'musicbrainz_id', 'mbid', default='') or ''
        or (external_ids.get('mbid') if isinstance(external_ids, dict) else '')
        or (external_ids.get('musicbrainz') if isinstance(external_ids, dict) else '')
        or ''
    )

    return {
        'id': _extract_lookup_value(track_item, 'id', 'track_id', 'trackId', default='') or '',
        'name': _extract_lookup_value(track_item, 'name', 'track_name', 'trackName', default='Unknown Track') or 'Unknown Track',
        'artists': _normalize_track_artists(track_item),
        'duration_ms': _extract_lookup_value(track_item, 'duration_ms', 'trackTimeMillis', default=0) or 0,
        'track_number': _extract_lookup_value(track_item, 'track_number', 'trackNumber', default=0) or 0,
        'disc_number': _extract_lookup_value(track_item, 'disc_number', 'discNumber', default=1) or 1,
        'explicit': bool(explicit_value),
        'preview_url': _extract_lookup_value(track_item, 'preview_url', 'previewUrl'),
        'external_urls': _extract_lookup_value(track_item, 'external_urls', default={}) or {},
        'external_ids': external_ids if isinstance(external_ids, dict) else {},
        'isrc': str(isrc) if isrc else '',
        'musicbrainz_id': str(mbid) if mbid else '',
        'uri': _extract_lookup_value(track_item, 'uri', default='') or '',
        'album': album_info,
        'source': source,
        'provider': source,
        '_source': source,
    }


_RAW_TYPE_KEYS = ('album_type', 'record_type', 'type', 'primary-type', 'collectionType')


# Values that actually distinguish a release kind. A bare 'album' is NOT in
# this set on purpose: it is the universal filler. SpotipyFree's formatAlbum()
# hardcodes ``album["album_type"] = "album"`` on EVERY album (verified against
# the published package — the old "#1064" comment claiming it emits no type
# key was wrong), and the Discogs/Qobuz/Hydrabase/Bandcamp converters default
# to 'album' when the provider gives no type. Treating that filler as an
# explicit signal is exactly how a discography of singles/EPs all filed under
# Album/ (CAL, 2026-09-24). Only a distinguishing value is trusted outright;
# 'album' is verified against the real track count at the call site instead —
# a genuine 7+ track album still derives to 'album', so nothing real changes.
_EXPLICIT_TYPE_VALUES = ('single', 'ep', 'compilation', 'compile')


def _has_explicit_type_signal(album_data: Any) -> bool:
    """Did the SOURCE actually say what kind of release this is?

    Only a *distinguishing* type counts as a signal. A bare ``'album'``
    does not: it is the value every filler and default produces, so it is
    indistinguishable from "the source didn't say". The count-based
    derivation at the call site re-verifies it — genuine albums keep their
    type, mislabeled singles/EPs get corrected.
    """
    if not isinstance(album_data, dict):
        album_data = getattr(album_data, '__dict__', None) or {}
    for key in _RAW_TYPE_KEYS:
        v = album_data.get(key)
        if v is not None and str(v).strip().lower() in _EXPLICIT_TYPE_VALUES:
            return True
    # apple classifies its own releases and says so in the name ('X - EP',
    # no suffix for an album), so an itunes raw always carries the signal
    raw = album_data.get('_raw_data')
    for d in (album_data, raw if isinstance(raw, dict) else {}):
        if d.get('collectionName') and d.get('wrapperType', 'collection') == 'collection':
            return True
    return False


def derive_album_type_from_count(track_count: Any, total_ms: Any = None) -> str:
    """single / ep / album by the store rule: 1-3 tracks under 30 minutes a
    single, 4-6 under 30 an ep, anything else an album. runtime unknown:
    count alone. unknown count: album (never guess without a signal)."""
    from core.metadata.release_type import release_type_from_shape
    return release_type_from_shape(track_count, total_ms)


def _build_album_tracks_payload(
    album_data: Any,
    tracks_data: Any,
    source: str,
    album_id: str,
    album_name: str = '',
    artist_name: str = '',
) -> Dict[str, Any]:
    album_info = _build_album_info(
        album_data, album_id,
        album_name=album_name, artist_name=artist_name, source=source,
    )
    album_info['source'] = source
    album_info['_source'] = source
    album_info['provider'] = source
    track_items = _extract_album_track_items(album_data, tracks_data)
    tracks = [_build_album_track_entry(track, album_info, source) for track in track_items]

    # #1064: when the source carried no type signal, the builders defaulted the
    # type to a CONFIDENT 'album' — and by now we know the real track count, so
    # derive instead. Only fires on signal-less raws; explicit types are kept.
    from core.metadata.release_type import tracklist_runtime_ms
    _runtime = tracklist_runtime_ms(tracks, album_info.get('total_tracks') or len(tracks))
    if _runtime and not album_info.get('duration_ms'):
        # carried into the download's album context: $albumtype's store rule
        album_info['duration_ms'] = _runtime
    if tracks and not _has_explicit_type_signal(album_data):
        if not album_info.get('total_tracks'):
            album_info['total_tracks'] = len(tracks)
        album_info['album_type'] = derive_album_type_from_count(
            album_info.get('total_tracks') or len(tracks), _runtime)

    return {
        'success': bool(tracks),
        'is_complete': bool(tracks) and len(tracks) >= int(album_info.get('total_tracks') or len(tracks)),
        'album': album_info,
        'tracks': tracks,
        'source': source,
    }


def get_album_tracks_for_source(source: str, album_id: str):
    """Get album tracks for an exact source."""
    client = metadata_registry.get_client_for_source(source)
    if not client:
        return None

    try:
        fetch = getattr(client, 'get_album_tracks_dict', None) if source == 'hydrabase' else getattr(client, 'get_album_tracks', None)
        if not fetch:
            return None
        if source == 'spotify':
            return fetch(album_id, allow_fallback=False)
        return fetch(album_id)
    except Exception:
        return None


def get_album_for_source(source: str, album_id: str, artist_name: str = '', album_name: str = ''):
    """Get album metadata for an exact source."""
    client = metadata_registry.get_client_for_source(source)
    if not client:
        return None

    if source == 'bandcamp':
        # Bandcamp has no numeric-ID lookup API — everything is URL-based —
        # so this resolves by name regardless of album_id, then reshapes
        # into the 'Spotify-shaped' dict this module's extraction helpers
        # expect (Bandcamp's own field names don't match their alias chains).
        if not (artist_name and album_name):
            return None
        try:
            from core.bandcamp_client import release_to_spotify_shape
            release = client.search_album(artist_name, album_name)
            if not release:
                return None
            return release_to_spotify_shape(release, album_id, album_name, artist_name)
        except Exception:
            return None

    if not hasattr(client, 'get_album'):
        return None

    try:
        if source == 'spotify':
            return client.get_album(album_id, allow_fallback=False)
        return client.get_album(album_id)
    except Exception:
        return None


def _full_artist_identity(
    source: str, client: Any, provider_id: str, fallback_name: str,
) -> Dict[str, Any]:
    """Fetch the full artist record (image, genres) for an id we already
    trust — a stub artist reference embedded in an album/track response only
    carries id+name, not the picture/genre data a name search's result item
    would (issues.md §16 Finding 1)."""
    artist_raw = None
    if client and hasattr(client, 'get_artist'):
        try:
            artist_raw = client.get_artist(provider_id)
        except Exception as exc:
            logger.debug("Could not fetch %s artist %s: %s", source, provider_id, exc)
    name = str(
        _extract_lookup_value(artist_raw, 'name', default='') or fallback_name or ''
    ).strip()
    image_url = _extract_lookup_value(
        artist_raw, 'image_url', 'picture_xl', 'picture_big', 'picture',
        'thumb_url', 'image',
    ) if artist_raw else None
    genres = _extract_lookup_value(artist_raw, 'genres', default=[]) if artist_raw else []
    return {
        'source': source,
        'artist_id': provider_id,
        'name': name or provider_id,
        'image_url': image_url,
        'genres': list(genres) if isinstance(genres, (list, tuple)) else [],
    }


def get_album_artist_identity_for_source(source: str, album_id: str) -> Optional[Dict[str, Any]]:
    """Resolve the artist embedded in an ALREADY-KNOWN album (by provider id).

    Unlike :func:`resolve_artist_identity`, this never searches by name: the
    caller already trusts ``album_id`` (a provider id already confirmed on a
    catalog row, e.g. via a past import match), so the provider's own album
    response is authoritative for who the artist is — Guide §2.5 ("starke IDs
    schlagen Namensheuristiken"). Returns the same shape as
    ``resolve_artist_identity``, or ``None`` when the album can't be fetched
    or carries no artist id.
    """
    raw_album = get_album_for_source(source, album_id)
    if not raw_album:
        return None
    info = _build_album_info(raw_album, album_id, source=source)
    artist_provider_id = str(info.get('artist_id') or '').strip()
    if not artist_provider_id:
        return None
    client = metadata_registry.get_client_for_source(source)
    fallback_name = str(info.get('artist_name') or info.get('artist') or '')
    return _full_artist_identity(source, client, artist_provider_id, fallback_name)


def get_track_artist_identity_for_source(source: str, track_id: str) -> Optional[Dict[str, Any]]:
    """Track-anchor sibling of :func:`get_album_artist_identity_for_source`.

    Uses whichever single-track fetch the client exposes (``get_track_details``
    on most sources, ``get_track`` on Tidal/Qobuz); a source with neither
    method simply yields ``None`` — the caller tries its other anchors.
    """
    client = metadata_registry.get_client_for_source(source)
    if not client:
        return None
    fetch = getattr(client, 'get_track_details', None) or getattr(client, 'get_track', None)
    if not fetch:
        return None
    try:
        raw_track = fetch(track_id)
    except Exception as exc:
        logger.debug("Could not fetch %s track %s: %s", source, track_id, exc)
        return None
    if not raw_track:
        return None

    artists = _extract_lookup_value(raw_track, 'artists', default=[]) or []
    if isinstance(artists, dict):
        artists = [artists]
    primary = artists[0] if artists else {}
    artist_provider_id = str(
        _extract_lookup_value(primary, 'id', default='')
        or _extract_lookup_value(raw_track, 'artist_id', default='')
        or ''
    ).strip()
    if not artist_provider_id:
        return None
    fallback_name = str(
        _extract_lookup_value(primary, 'name', default='')
        or _extract_lookup_value(raw_track, 'artist_name', 'artist', default='')
        or ''
    )
    return _full_artist_identity(source, client, artist_provider_id, fallback_name)


def resolve_artist_identity(
    artist_name: str,
    *,
    options: Optional[MetadataLookupOptions] = None,
) -> Optional[Dict[str, Any]]:
    """Resolve an artist NAME to a single provider identity.

    Walks the source-priority chain; for each source it searches by name and
    takes the strict ``_pick_best_artist_match`` result (exact name wins; the
    §62.5 catalog-weight tiebreak; a ≥0.85 fuzzy at most; never an unrelated
    popular artist). Returns the first source that yields a match as
    ``{source, artist_id, name, image_url, genres}``, or ``None`` when no
    provider models this exact name as one artist — the expected outcome for a
    genuine collaboration string like "Ian Asher & Galantis".
    """
    name = str(artist_name or '').strip()
    if not name:
        return None
    options = options or MetadataLookupOptions()
    for source in _get_source_chain_for_lookup(options):
        client = metadata_registry.get_client_for_source(source)
        if not client:
            continue
        results = _search_artists_for_source(source, client, name, limit=5)
        best = _pick_best_artist_match(results, name)
        if best is None:
            continue
        provider_id = _extract_lookup_value(best, 'id', 'artist_id')
        if not provider_id:
            continue
        genres = _extract_lookup_value(best, 'genres', default=[]) or []
        return {
            'source': source,
            'artist_id': str(provider_id),
            'name': str(
                _extract_lookup_value(best, 'name', 'artist_name', 'title') or name
            ),
            'image_url': _extract_lookup_value(
                best, 'image_url', 'picture_xl', 'picture_big', 'picture',
                'thumb_url', 'image',
            ),
            'genres': list(genres) if isinstance(genres, (list, tuple)) else [],
        }
    return None


def get_artist_albums_for_source(
    source: str,
    artist_id: str,
    artist_name: str = '',
    album_type: str = 'album,single',
    limit: int = 50,
    skip_cache: bool = False,
    max_pages: int = 0,
):
    """Get artist albums for an exact source."""
    client = metadata_registry.get_client_for_source(source)
    if not client or not hasattr(client, 'get_artist_albums'):
        return None

    def _fetch_for_artist(target_artist_id: str):
        kwargs = {
            'album_type': album_type,
            'limit': limit,
        }
        if source == 'jiosaavn':
            kwargs['artist_name'] = artist_name
        if source == 'bandcamp':
            # Bandcamp has no numeric-ID lookup API — everything is
            # URL-based — so it always resolves by name regardless of
            # target_artist_id (same fallback shape as JioSaavn above).
            kwargs['artist_name'] = artist_name
        if source == 'spotify':
            kwargs['allow_fallback'] = False
            kwargs['skip_cache'] = skip_cache
            kwargs['max_pages'] = max_pages
        return client.get_artist_albums(target_artist_id, **kwargs)

    try:
        if artist_id:
            albums = _fetch_for_artist(artist_id) or []
            if albums:
                return albums
        else:
            albums = []

        if not artist_name:
            return albums

        search_results = _search_artists_for_source(source, client, artist_name, limit=5)
        if not search_results:
            return albums

        best = _pick_best_artist_match(search_results, artist_name)
        if not best:
            return albums

        found_artist_id = _extract_lookup_value(best, 'id', 'artist_id')
        if not found_artist_id:
            return albums

        resolved = _fetch_for_artist(found_artist_id) or []
        if resolved:
            logger.debug("Found %s artist '%s' (id=%s)", source, _extract_lookup_value(best, 'name', 'artist_name', 'title'), found_artist_id)
        return resolved
    except Exception:
        return None


def _album_reference_source_columns() -> Dict[str, tuple]:
    """Per-source album ID column names used by ``resolve_album_reference``."""
    return {
        'spotify': id_keys('spotify', 'album'),
        'deezer': id_keys('deezer', 'album'),
        'itunes': id_keys('itunes', 'album'),
        'discogs': id_keys('discogs', 'album'),
        'hydrabase': ('soul_id', 'hydrabase_album_id'),
        'jiosaavn': id_keys('jiosaavn', 'album'),
    }


def resolve_album_reference(
    album_id: str,
    preferred_source: Optional[str] = None,
    album_name: str = '',
    artist_name: str = '',
) -> tuple[Optional[str], Optional[str]]:
    """Resolve a local database album ID or name-based reference to a provider ID."""
    try:
        from database.music_database import get_database

        from core.library2.provider_ids import provider_id_sql

        database = get_database()
        with database._get_connection() as conn:
            cursor = conn.cursor()

            source_chain = list(metadata_registry.get_source_priority(preferred_source or metadata_registry.get_primary_source()))
            override = (preferred_source or '').strip().lower()
            if override:
                source_chain = [override] + [source for source in source_chain if source != override]

            source_columns = _album_reference_source_columns()

            # Each source's id, wherever the catalogue keeps it, under the name
            # the reader below already looks for. No column probe: a provider
            # without a column of its own resolves inside `external_ids`.
            select_columns = ["a.title", "ar.name as artist_name"]
            for source, columns in source_columns.items():
                expression = provider_id_sql(source, alias='a')
                if expression and columns:
                    select_columns.append(f"{expression} AS {columns[0]}")

            cursor.execute(
                """
                SELECT {select_columns}
                FROM lib2_albums a
                JOIN lib2_artists ar ON ar.id = a.primary_artist_id
                WHERE a.id = ?
                """.format(select_columns=", ".join(select_columns)),
                (album_id,),
            )
            row = cursor.fetchone()

            if row:
                for source in source_chain:
                    for column in source_columns.get(source, ()):
                        if column not in row.keys():
                            continue
                        value = row[column]
                        if value:
                            return value, source

                search_title = album_name or row['title']
                search_artist = artist_name or row['artist_name']
                query = f"{search_artist} {search_title}".strip()

                for source in source_chain:
                    client = metadata_registry.get_client_for_source(source)
                    if not client:
                        continue
                    results = _search_albums_for_source(source, client, query, limit=5)
                    if results:
                        for album in results:
                            candidate_name = str(_extract_lookup_value(album, 'name', 'title', default='') or '').strip().lower()
                            if candidate_name and candidate_name == str(search_title).strip().lower():
                                return _extract_lookup_value(album, 'id', 'album_id', 'release_id'), source
                        best = results[0]
                        return _extract_lookup_value(best, 'id', 'album_id', 'release_id'), source

            if not album_name and not artist_name:
                return None, None

            query = " ".join(part for part in (artist_name, album_name) if part).strip() or album_id
            for source in source_chain:
                client = metadata_registry.get_client_for_source(source)
                if not client:
                    continue
                results = _search_albums_for_source(source, client, query, limit=5)
                if results:
                    for album in results:
                        candidate_name = str(_extract_lookup_value(album, 'name', 'title', default='') or '').strip().lower()
                        if album_name and candidate_name == album_name.strip().lower():
                            return _extract_lookup_value(album, 'id', 'album_id', 'release_id'), source
                    best = results[0]
                    return _extract_lookup_value(best, 'id', 'album_id', 'release_id'), source
    except Exception as e:
        logger.debug("Error resolving album reference %s: %s", album_id, e)

    return None, None


def _served_album_name_acceptable(requested_name: str, album_data: Any) -> bool:
    """Sanity gate for id lookups: the album a source returned must at least
    resemble the album the caller ASKED for.

    Album ids are only meaningful within their own catalog, but this lookup
    walks a source CHAIN — when an id from one id-space (a library DB row id,
    another provider's id) reaches the wrong catalog, that catalog happily
    returns whatever unrelated release owns the number, and the chain stops at
    the first "success" (clicking GNX served a Lady Blacktronika record).
    With no requested name there is no basis to reject; otherwise require a
    lenient match — normalized containment either way, or a fuzzy ratio that
    survives subtitle/edition noise. A rejected hit just continues the chain
    and ultimately falls to resolve_album_reference, which matches by NAME.
    """
    if not requested_name:
        return True
    # The RAW source data, not the built payload — the payload builder stamps
    # the caller's requested name over the served one, which would make this
    # check vacuously true. Wire shapes: spotify/bandcamp 'name', deezer/
    # discogs 'title', itunes 'collectionName'. Unknown shape → no basis.
    served = ''
    if isinstance(album_data, dict):
        served = str(album_data.get('name') or album_data.get('title')
                     or album_data.get('collectionName') or '')
    else:
        served = str(getattr(album_data, 'name', '') or getattr(album_data, 'title', '') or '')
    if not served:
        return True
    def _norm(value: str) -> str:
        return ' '.join(''.join(c if c.isalnum() else ' ' for c in value.casefold()).split())
    a, b = _norm(requested_name), _norm(served)
    if not a or not b:
        return True
    if a in b or b in a:
        return True
    return SequenceMatcher(None, a, b).ratio() >= 0.6


def _needs_full_tracklist(album_data):
    embedded = _extract_album_track_items(album_data)
    total = _extract_lookup_value(album_data, 'total_tracks', 'track_count', default=0)
    try:
        return not embedded or len(embedded) < int(total or 0)
    except (TypeError, ValueError):
        return not embedded


def get_artist_album_tracks(
    album_id: str,
    artist_name: str = '',
    album_name: str = '',
    source_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Get a normalized album-track payload using source-priority lookup."""
    source_chain = _get_source_chain_for_lookup(
        MetadataLookupOptions(source_override=source_override, allow_fallback=True)
    )
    preferred_source = source_chain[0] if source_chain else None

    for source in source_chain:
        client = metadata_registry.get_client_for_source(source)
        if not client:
            continue

        album_data = get_album_for_source(source, album_id, artist_name=artist_name, album_name=album_name)
        if not album_data:
            continue

        tracks_data = None
        if _needs_full_tracklist(album_data):
            tracks_data = get_album_tracks_for_source(source, album_id)
        payload = _build_album_tracks_payload(
            album_data,
            tracks_data,
            source,
            album_id,
            album_name=album_name,
            artist_name=artist_name,
        )
        if payload['tracks']:
            if not _served_album_name_acceptable(album_name, album_data):
                logger.info(
                    "Rejecting %s album %s for id %s: served name %r does not match requested %r",
                    source, (payload.get('album') or {}).get('id'), album_id,
                    (payload.get('album') or {}).get('name'), album_name,
                )
                continue
            payload['success'] = True
            payload['source_priority'] = source_chain
            payload['resolved_album_id'] = album_id
            return payload

    resolved_album_id, resolved_source = resolve_album_reference(
        album_id,
        preferred_source=preferred_source,
        album_name=album_name,
        artist_name=artist_name,
    )

    if resolved_album_id:
        retry_sources = []
        if resolved_source:
            retry_sources.append(resolved_source)
        retry_sources.extend(source for source in source_chain if source not in retry_sources)

        for source in retry_sources:
            client = metadata_registry.get_client_for_source(source)
            if not client:
                continue

            album_data = get_album_for_source(source, resolved_album_id, artist_name=artist_name, album_name=album_name)
            if not album_data:
                continue

            tracks_data = None
            if _needs_full_tracklist(album_data):
                tracks_data = get_album_tracks_for_source(source, resolved_album_id)
            payload = _build_album_tracks_payload(
                album_data,
                tracks_data,
                source,
                resolved_album_id,
                album_name=album_name,
                artist_name=artist_name,
            )
            if payload['tracks']:
                # The resolved id belongs to resolved_source's catalog — that
                # hop is trusted (the id came from that source's own stored
                # mapping or name search, and a stored external id may
                # legitimately carry a different title). The OTHER retry hops
                # walk the id through foreign catalogs — same collision class
                # as above, so they must still resemble the requested name.
                if source != resolved_source and not _served_album_name_acceptable(album_name, album_data):
                    logger.info(
                        "Rejecting %s album %s for resolved id %s: served name %r does not match requested %r",
                        source, (payload.get('album') or {}).get('id'), resolved_album_id,
                        (payload.get('album') or {}).get('name'), album_name,
                    )
                    continue
                payload['success'] = True
                payload['source_priority'] = source_chain
                payload['resolved_album_id'] = resolved_album_id
                return payload

            # Keep trying the remaining sources in case another provider has the track listing.
            continue

    if resolved_album_id:
        return {
            'success': False,
            'error': 'No tracks found for album — it may be region-restricted or unavailable on this metadata source',
            'status_code': 404,
            'source_priority': source_chain,
            'resolved_album_id': resolved_album_id,
            'tracks': [],
            'album': {
                'id': resolved_album_id,
                'name': album_name or resolved_album_id,
                'image_url': None,
                'images': [],
                'release_date': '',
                'album_type': 'album',
                'total_tracks': 0,
            },
        }

    return {
        'success': False,
        'error': 'Album not found',
        'status_code': 404,
        'source_priority': source_chain,
        'resolved_album_id': None,
        'tracks': [],
        'album': {
            'id': album_id,
            'name': album_name or album_id,
            'image_url': None,
            'images': [],
            'release_date': '',
            'album_type': 'album',
            'total_tracks': 0,
        },
    }
