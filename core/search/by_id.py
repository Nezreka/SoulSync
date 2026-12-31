"""Resolve a pasted metadata link to a single album/track/artist result.

This backs the Search page's "Link / ID" mode (#775): instead of a fuzzy
name search, the user pastes a provider URL (or a bare ID) and we look the
entity up *directly* on the owning source — no scoring, no guessing.

Design notes
------------
- **Links only.** A full URL carries its source in the domain
  (``open.spotify.com`` → spotify, ``musicbrainz.org`` → musicbrainz, …)
  and its kind in the path (``/album/`` vs ``/track/``), so it resolves to
  exactly one unambiguous lookup. The ``spotify:album:ID`` URI is accepted
  too since it's equally explicit. Bare IDs are intentionally rejected: a
  bare number like ``525046`` carries no source and no entity type, so it
  would resolve to whatever album/track happens to own that id on some
  source — often an unrelated entity. Paste the link instead. ONE exception:
  a bare MusicBrainz UUID (Jordan H, Lidarr parity) — the UUID format itself
  pins the source, so only the entity kind is open and the resolver walks
  release → recording → artist.

- **Reuses existing per-source get-by-id.** Spotify/iTunes/MusicBrainz all
  expose ``get_album``; Deezer exposes ``get_album_metadata``; all four
  expose ``get_track_details``. Those already normalize to a common
  "Spotify-shaped" dict, so a single adapter projects them onto the same
  card shape the enhanced-search dropdown renders (see
  ``core/search/sources.py``).

- **Purely additive.** Nothing here mutates existing search behavior; the
  route layer calls :func:`resolve_identifier` only for the new mode.

The module is import-safe and side-effect free: clients are resolved through
an injected ``client_resolver`` (defaulting to the orchestrator's
``resolve_client``) so the seam is unit-testable with fakes.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, NamedTuple, Optional
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

# Sources we can resolve a link/ID against. These are exactly the metadata
# providers whose public links a user would paste AND whose get-by-id returns
# the common Spotify-shaped dict. Streaming download backends (Tidal/Qobuz)
# return raw API shapes and aren't metadata-link sources, so they're omitted.
SUPPORTED_SOURCES = ('spotify', 'itunes', 'musicbrainz', 'deezer', 'discogs')

# Domains we recognize — used to detect a pasted URL even when the user
# omitted the scheme (e.g. "open.spotify.com/album/…").
_KNOWN_HOSTS = (
    'open.spotify.com', 'music.apple.com', 'itunes.apple.com',
    'musicbrainz.org', 'deezer.com', 'discogs.com',
)


# A bare MusicBrainz id: UUIDs are format-unique among our sources, so a raw
# MBID is the one bare ID that carries its own source (see parse notes).
_MBID_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.IGNORECASE)


class LookupTarget(NamedTuple):
    """One (source, kind, id) lookup to attempt.

    ``kind`` is ``'album'`` or ``'track'`` — always pinned by the URL path or
    URI type (links-only input). The ``Optional`` typing is kept defensively:
    the resolver falls back to album-then-track if a future parser path ever
    yields ``None``.
    """

    source: str
    kind: Optional[str]
    id: str


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------

def _kind_from_keyword(keyword: str) -> Optional[str]:
    """Map a URL/URI path keyword to a lookup kind."""
    if keyword in ('album', 'release', 'release-group', 'master'):
        return 'album'
    if keyword in ('track', 'recording', 'song'):
        return 'track'
    if keyword == 'artist':
        return 'artist'
    return None


def _parse_spotify_uri(raw: str) -> Optional[LookupTarget]:
    """``spotify:album:ID`` / ``spotify:track:ID``."""
    parts = raw.split(':')
    if len(parts) >= 3 and parts[0] == 'spotify':
        kind = _kind_from_keyword(parts[1])
        if kind:
            return LookupTarget('spotify', kind, parts[-1])
    return None


def _parse_url(raw: str) -> list[LookupTarget]:
    """Parse a provider URL into lookup targets (empty if unrecognized)."""
    parsed = urlparse(raw)
    host = (parsed.netloc or '').lower()
    segs = [s for s in (parsed.path or '').split('/') if s]

    def _by_keyword(source: str) -> list[LookupTarget]:
        """Find the first album/track-style keyword and take the next seg as id."""
        for i, seg in enumerate(segs):
            kind = _kind_from_keyword(seg.lower())
            if kind and i + 1 < len(segs):
                return [LookupTarget(source, kind, segs[i + 1])]
        return []

    if 'open.spotify.com' in host:
        return _by_keyword('spotify')

    if 'music.apple.com' in host or 'itunes.apple.com' in host:
        # Apple track links are an album URL with ?i=<track-id>; otherwise the
        # trailing path segment is the album/song id.
        qs = parse_qs(parsed.query or '')
        track_id = (qs.get('i') or [None])[0]
        if track_id:
            return [LookupTarget('itunes', 'track', track_id)]
        for i, seg in enumerate(segs):
            kind = _kind_from_keyword(seg.lower())
            if kind and i + 1 < len(segs):
                # Apple's id is the last segment, not necessarily i+1.
                return [LookupTarget('itunes', kind, segs[-1])]
        return []

    if 'musicbrainz.org' in host:
        return _by_keyword('musicbrainz')

    if 'deezer.com' in host:
        # link.deezer.com short links can't be resolved without a network
        # redirect; only handle canonical /album/ /track/ paths.
        return _by_keyword('deezer')

    if 'discogs.com' in host:
        # Discogs paths are /artist/<id>-Slug, /release/<id>-Slug,
        # /master/<id>-Slug — the id is embedded with a slug, so strip to the
        # leading number. (Discogs has no standalone track URLs; tracks live
        # inside a release, so only artist/album resolve.)
        out = []
        for t in _by_keyword('discogs'):
            m = re.match(r'(\d+)', t.id)
            if m:
                out.append(t._replace(id=m.group(1)))
        return out

    return []


def parse_metadata_identifier(raw: str) -> list[LookupTarget]:
    """Parse a pasted provider link (or ``spotify:`` URI) into lookup targets.

    Links only — a bare ID has no source/type and is rejected (returns ``[]``).
    A URL resolves to exactly one target; the list type is kept for the
    ``spotify:`` URI path and future multi-target patterns.
    """
    raw = (raw or '').strip()
    if not raw:
        return []

    if raw.lower().startswith('spotify:'):
        uri = _parse_spotify_uri(raw)
        return [uri] if uri else []

    lowered = raw.lower()
    looks_like_url = (
        '://' in raw
        or lowered.startswith('www.')
        or any(host in lowered for host in _KNOWN_HOSTS)
    )
    if looks_like_url:
        url = raw if '://' in raw else f'https://{raw}'
        return _parse_url(url)

    # THE exception to links-only: a bare MusicBrainz UUID (Jordan H, Lidarr
    # parity). Unlike a bare number, a UUID pins its source by FORMAT — no
    # other supported provider uses UUIDs — so "29a40a80-8cbb-…" is
    # unambiguously MusicBrainz. Only the entity kind is open, and the
    # resolver's kind-None fallback tries release → recording → artist.
    if _MBID_RE.match(raw):
        return [LookupTarget('musicbrainz', None, lowered)]

    # Bare ID (or anything we don't recognize as a link) — rejected.
    return []


# --------------------------------------------------------------------------
# Shaping — project a get-by-id dict onto the dropdown's card shape
# --------------------------------------------------------------------------

def _join_artists(artists: Any) -> str:
    """Normalize an artists field (list of str OR list of {'name': ...}) to a
    display string."""
    names: list[str] = []
    for a in artists or []:
        if isinstance(a, dict):
            n = a.get('name')
        else:
            n = a
        if n:
            names.append(str(n))
    return ', '.join(names) if names else 'Unknown Artist'


def _first_image(d: dict) -> str:
    """Pull the first image URL from a Spotify-shaped images list."""
    imgs = d.get('images') or []
    if imgs and isinstance(imgs[0], dict):
        return imgs[0].get('url', '') or ''
    return d.get('image_url', '') or ''


def album_dict_to_card(d: dict) -> dict:
    """Project a get_album / get_album_metadata dict onto the album card shape
    (mirrors ``core/search/sources.py`` ``search_kind('albums')``)."""
    return {
        'id': str(d.get('id', '')),
        'name': d.get('name', ''),
        'artist': _join_artists(d.get('artists')),
        'image_url': _first_image(d),
        'release_date': d.get('release_date', ''),
        'total_tracks': d.get('total_tracks', 0),
        'album_type': d.get('album_type', 'album'),
        'format': d.get('format'),
        'country': d.get('country'),
        'status': d.get('status'),
        'label': d.get('label'),
        'disambiguation': d.get('disambiguation'),
        'release_group_id': d.get('release_group_id'),
        'external_urls': d.get('external_urls') or {},
    }


def track_dict_to_card(d: dict) -> dict:
    """Project a get_track_details dict onto the track card shape (mirrors
    ``core/search/sources.py`` ``search_kind('tracks')``)."""
    album = d.get('album')
    if isinstance(album, dict):
        album_name = album.get('name', '')
        image_url = _first_image(album)
        release_date = album.get('release_date', '')
    else:
        album_name = album or ''
        image_url = _first_image(d)
        release_date = d.get('release_date', '')
    return {
        'id': str(d.get('id', '')),
        'name': d.get('name', ''),
        'artist': _join_artists(d.get('artists')),
        'album': album_name,
        'duration_ms': d.get('duration_ms', 0),
        'image_url': image_url or _first_image(d),
        'release_date': release_date,
        'external_urls': d.get('external_urls') or {},
    }


def artist_dict_to_card(d: dict) -> dict:
    """Project a get_artist / get_artist_info dict onto the artist card shape
    (mirrors ``core/search/sources.py`` ``search_kind('artists')``)."""
    return {
        'id': str(d.get('id', '')),
        'name': d.get('name', ''),
        'image_url': _first_image(d),
        'external_urls': d.get('external_urls') or {},
    }


# --------------------------------------------------------------------------
# Fetch dispatch — per-source method names differ slightly
# --------------------------------------------------------------------------

def _fetch_album(client: Any, source: str, identifier: str) -> Optional[dict]:
    """Fetch album metadata by id. Deezer names the method differently; the
    rest share ``get_album``. ``include_tracks=False`` keeps the lookup cheap
    (the modal re-fetches the full tracklist on open)."""
    if source == 'deezer':
        return client.get_album_metadata(identifier, include_tracks=False)
    if source in ('itunes', 'musicbrainz', 'discogs'):
        return client.get_album(identifier, include_tracks=False)
    return client.get_album(identifier)  # spotify


def _fetch_track(client: Any, source: str, identifier: str) -> Optional[dict]:
    """Fetch track metadata by id — uniform across all supported sources."""
    return client.get_track_details(identifier)


def _fetch_artist(client: Any, source: str, identifier: str) -> Optional[dict]:
    """Fetch artist metadata by id. Deezer names the method differently; the
    rest share ``get_artist``."""
    if source == 'deezer':
        return client.get_artist_info(identifier)
    return client.get_artist(identifier)


# Shown in the dropdown's empty state so the user knows what to do next.
_MSG_NOT_A_LINK = (
    'Paste a full link from Spotify, Apple Music, Deezer, Discogs, or '
    'MusicBrainz (a bare ID is ambiguous).'
)
_MSG_NOT_FOUND = "Couldn't resolve that link — double-check it's correct."


def _empty_result(raw: str, source: str = '', message: str = '') -> dict:
    return {
        'source': source,
        'albums': [],
        'tracks': [],
        'artists': [],
        'available': False,
        'query': raw,
        'message': message,
    }


def _hit_result(raw: str, source: str, key: str, card: dict) -> dict:
    """Build a success result carrying the single resolved card under ``key``
    ('albums' | 'tracks' | 'artists'); the other lists stay empty."""
    result = {
        'source': source,
        'albums': [],
        'tracks': [],
        'artists': [],
        'available': True,
        'query': raw,
        'message': '',
    }
    result[key] = [card]
    return result


def _configured_clients(deps: Any) -> Callable[[str], Any]:
    from core.search.orchestrator import resolve_client

    def client_for(source: str) -> Any:
        return resolve_client(source, deps)[0]

    return client_for


def resolve_identifier(
    raw: str,
    deps: Any,
    client_resolver: Optional[Callable[[str], Any]] = None,
) -> dict:
    """Resolve a pasted provider link to a single album, track, or artist card.

    Returns a dropdown-compatible dict:
    ``{source, albums, tracks, artists, available, query, message}``. ``available`` is
    True iff a source returned a hit; the first resolving target wins, so the
    result carries exactly one card (and the ``source`` that owns it).
    ``message`` is a user-facing hint when nothing resolved.

    ``client_resolver`` maps a source name to a client (or None). It defaults
    to the orchestrator's ``resolve_client``; tests inject fakes.
    """
    client_resolver = client_resolver or _configured_clients(deps)
    targets = parse_metadata_identifier(raw)
    if not targets:
        # a song.link / album.link page: the same release on the services
        # SoulSync reads, asked of song.link once
        from core.search.odesli import expand, is_share_link
        if is_share_link(raw):
            for url in expand(raw):
                targets += [t for t in parse_metadata_identifier(url) if t not in targets]
            if not targets:
                return _empty_result(raw, message=(
                    "song.link couldn't name that song or album on Spotify, Apple Music "
                    "or Deezer. Paste the link from one of those instead."))
    if not targets:
        # Unified multi-service link resolver: Tidal, Qobuz, Bandcamp, YouTube,
        # SoundCloud, playlists, and cross-catalog fallbacks (Wave 3).
        from core.search import link_resolver

        parsed_any = link_resolver.parse_any_music_link(raw)
        if parsed_any is not None and parsed_any.service != 'songlink':
            lr = link_resolver.resolve_music_link(
                raw,
                deps=deps,
                client_resolver=client_resolver,
            )
            if lr.get('from_link'):
                return _empty_result(raw, source=parsed_any.service, message=lr['message'])
            if lr.get('available'):
                return _project_link_result(raw, lr)
            message = lr.get('error') or _MSG_NOT_FOUND
            if parsed_any.service == 'soundcloud':
                # not found here, but the search bar fetches it straight from
                # soundcloud (#865 follow-up): say so, not "not found"
                message = ('SoundCloud links resolve in the main search bar — paste it '
                           'there and SoulSync fetches the track directly (works for '
                           'unlisted/private share links too).')
            return _empty_result(raw, source=parsed_any.service, message=message)

        logger.info(f"Link/ID resolve: not a recognized link {raw!r}")
        return _empty_result(raw, message=_MSG_NOT_A_LINK)

    for target in targets:
        try:
            client = client_resolver(target.source)
        except Exception as e:
            logger.debug(f"Link/ID resolve: client for {target.source} failed: {e}")
            client = None
        if client is None:
            continue

        # Kind-less targets (bare MBIDs) walk release → recording → artist;
        # links always arrive kind-pinned.
        kinds = (target.kind,) if target.kind else ('album', 'track', 'artist')
        for kind in kinds:
            try:
                if kind == 'album':
                    data = _fetch_album(client, target.source, target.id)
                    if data:
                        return _hit_result(raw, target.source, 'albums',
                                           album_dict_to_card(data))
                elif kind == 'artist':
                    data = _fetch_artist(client, target.source, target.id)
                    if data:
                        return _hit_result(raw, target.source, 'artists',
                                           artist_dict_to_card(data))
                else:
                    data = _fetch_track(client, target.source, target.id)
                    if data:
                        return _hit_result(raw, target.source, 'tracks',
                                           track_dict_to_card(data))
            except Exception as e:
                logger.debug(
                    f"Link/ID resolve: {target.source} {kind} {target.id} failed: {e}"
                )

    # Multi-catalog fallback when the owning service missed or was unconfigured.
    from core.search import link_resolver

    lr = link_resolver.resolve_music_link(raw, deps=deps, client_resolver=client_resolver)
    if lr.get('available'):
        return _project_link_result(raw, lr)

    logger.info(f"Link/ID resolve: no source resolved {raw!r}")
    return _empty_result(raw, source=targets[0].source, message=_MSG_NOT_FOUND)


def _project_link_result(raw: str, lr: dict) -> dict:
    """Project a unified link_resolver result onto enhanced-search/by-id's card shape."""
    kind = lr.get('kind')
    source = lr.get('resolved_via') or lr.get('source') or ''
    if ':' in source:
        source = source.split(':', 1)[0]

    res = {
        'source': source,
        'resolved_via': lr.get('resolved_via') or source,
        'catalog_chain': lr.get('catalog_chain') or [],
        'albums': [],
        'tracks': [],
        'artists': [],
        'available': True,
        'query': raw,
        'message': '',
        'link_result': lr,
    }
    if kind == 'album':
        res['albums'] = [{
            'id': str(lr.get('id') or ''),
            'name': lr.get('title') or '',
            'artist': lr.get('artist') or 'Unknown Artist',
            'image_url': lr.get('image_url') or '',
            'release_date': lr.get('release_date') or '',
            'total_tracks': lr.get('total_tracks') or 0,
            'album_type': lr.get('album_type') or 'album',
            'external_urls': lr.get('external_urls') or {},
        }]
    elif kind == 'artist':
        res['artists'] = [{
            'id': str(lr.get('id') or ''),
            'name': lr.get('title') or '',
            'image_url': lr.get('image_url') or '',
            'external_urls': lr.get('external_urls') or {},
        }]
    elif kind == 'playlist':
        res['tracks'] = [
            {
                'id': str(t.get('id') or ''),
                'name': t.get('title') or '',
                'artist': t.get('artist') or 'Unknown Artist',
                'album': t.get('album') or lr.get('title') or '',
                'duration_ms': int(t.get('duration_ms') or 0),
                'image_url': t.get('image_url') or lr.get('image_url') or '',
                'release_date': lr.get('release_date') or '',
                'external_urls': lr.get('external_urls') or {},
            }
            for t in (lr.get('tracks') or [])
        ] or [{
            'id': str(lr.get('id') or ''),
            'name': lr.get('title') or '',
            'artist': lr.get('artist') or 'Playlist',
            'album': lr.get('title') or '',
            'duration_ms': 0,
            'image_url': lr.get('image_url') or '',
            'release_date': '',
            'external_urls': lr.get('external_urls') or {},
        }]
    else:
        res['tracks'] = [{
            'id': str(lr.get('id') or ''),
            'name': lr.get('title') or '',
            'artist': lr.get('artist') or 'Unknown Artist',
            'album': lr.get('album') or '',
            'duration_ms': int(lr.get('duration_ms') or 0),
            'image_url': lr.get('image_url') or '',
            'release_date': lr.get('release_date') or '',
            'external_urls': lr.get('external_urls') or {},
        }]
    return res
