import re
import requests
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, List, Optional
from functools import wraps
from dataclasses import dataclass
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
from core.http_error_status import http_error_status
from core.outage import ServicePausedError, blocked as outage_blocked, guard_session
from utils.logging_config import get_logger
from core.metadata.artist_album_cache import get_cached_artist_album_items, store_artist_album_items
from core.metadata.cache import get_metadata_cache
from core.matching.artist_aliases import split_artist_credit
from core.playlists import source_state
from core.worker_utils import artist_name_matches

logger = get_logger("deezer_client")

# a failed request answers None, and the methods above it turn that into []
# or None: a caller can't tell "deezer said nothing" from "deezer didn't
# answer". one that needs to (a cache that mustn't remember an outage as
# "nothing found", #2754) listens with failures_noted()
_failures = threading.local()


@contextmanager
def failures_noted():
    """the requests on this thread that failed while inside: a status that
    isn't 200, an error answer (a quota, a bad token), no connection, a
    timeout. "not found" (DataException) is an answer, not a failure"""
    outer = getattr(_failures, "seen", None)
    seen: List[str] = []
    _failures.seen = seen
    try:
        yield seen
    finally:
        _failures.seen = outer


def _note_failure(endpoint: str, why: str) -> None:
    seen = getattr(_failures, "seen", None)
    if seen is not None:
        seen.append(f"{endpoint}: {why}")

def rate_limited(func):
    """Enforce the shared Deezer budget on an API call.

    Was a private one-call-per-second gate that only these nine methods obeyed,
    while the playlist album loops called ``session.get`` straight past it. Ten
    modules hit Deezer against ONE quota, so the budget has to be one thing —
    see core/deezer_throttle.py for why the number is what it is.
    """
    @wraps(func)
    def wrapper(*args, **kwargs):
        if outage_blocked('deezer'):
            # paused: no slot to wait for, the call fails at once inside and
            # the method answers the way it does for any failed request
            return func(*args, **kwargs)
        from core.deezer_throttle import wait_for_slot
        wait_for_slot()

        from core.api_call_tracker import api_call_tracker
        api_call_tracker.record_call('deezer')

        try:
            result = func(*args, **kwargs)
            return result
        except Exception as e:
            status = http_error_status(e)
            is_rate_limit = (status == 429 if status is not None
                             else "rate limit" in str(e).lower() or "429" in str(e))
            if is_rate_limit:
                logger.warning(f"Deezer rate limit hit, implementing backoff: {e}")
                time.sleep(4.0)
            raise e
    return wrapper


# Pattern matches Deezer's CDN cover/picture URL: a numeric width-x-height
# segment in the path (e.g. ``/1000x1000-000000-80-0-0.jpg``). Captures
# both halves so the replacement can use a single dimension and preserve
# the rest of the path verbatim.
_DEEZER_CDN_SIZE_PATTERN = re.compile(r'/(\d+)x(\d+)-')

# Maximum size Deezer's CDN serves before returning 403. Verified
# empirically against multiple albums — 1900 works reliably, 2000+
# returns Forbidden. CDN serves the source-native size when it's
# smaller than requested, so asking for 1900 is safe even on albums
# whose source upload was lower-res (no upscaling, just same bytes).
_DEEZER_MAX_COVER_SIZE = 1900


def _upgrade_deezer_cover_url(url: str, target_size: int = _DEEZER_MAX_COVER_SIZE) -> str:
    """Rewrite a Deezer CDN cover/picture URL to request a larger size.

    Deezer's API returns ``cover_xl`` / ``picture_xl`` URLs at
    1000×1000, but the underlying CDN serves up to 1900×1900 by
    rewriting the size segment in the URL path. This helper does the
    rewrite — same idea as ``_upgrade_spotify_image_url`` in
    ``spotify_client`` and the ``mzstatic.com`` size-replacement in
    ``download_cover_art``.

    Defensive on every input shape:
    - Empty / None URL → returned as-is
    - Non-Deezer URL (no ``dzcdn`` host, no size segment) → returned as-is
    - Already at or above target size → returned as-is (no point rewriting)

    The CDN returns the source-native image bytes when source < target,
    so asking for 1900 on an album whose source was uploaded at 600
    just returns the 600-pixel image — no upscaling, no failure.
    """
    if not url or 'dzcdn' not in url:
        return url
    match = _DEEZER_CDN_SIZE_PATTERN.search(url)
    if not match:
        return url
    current = int(match.group(1))
    if current >= target_size:
        return url
    return _DEEZER_CDN_SIZE_PATTERN.sub(f'/{target_size}x{target_size}-', url, count=1)


def _is_full_track_payload(payload: Optional[Dict[str, Any]]) -> bool:
    """Distinguish a full `/track/<id>` cache hit from partial album-tracks data.

    Three Deezer endpoints feed the per-track cache:
      - `/track/<id>` — full record, includes both `track_position` AND
        `contributors` (the multi-artist list the contributors-upgrade
        path reads).
      - `/album/<id>/tracks` — partial; includes `track_position` but
        omits `contributors`.
      - `/search/track` — minimal; lacks `track_position`.

    Pre-fix `get_track_details` only checked `track_position`, so
    partial album-tracks payloads were treated as full hits and the
    contributors-upgrade silently fell back to single-artist tagging
    whenever an album had been fetched before its individual tracks
    were post-processed (issue #588).

    `contributors` key presence is the load-bearing distinction —
    `[]` is a valid value for genuinely single-artist tracks fetched
    via the per-track endpoint, so test for key membership not
    truthiness.
    """
    if not isinstance(payload, dict):
        return False
    return 'track_position' in payload and 'contributors' in payload


def resolve_album_track_positions(session, base_url, album_ids, cache=None, progress_cb=None):
    """Build ``{str(track_id): track_position}`` for a set of Deezer album ids.

    Deezer PLAYLIST and SEARCH track objects (and even the album object's embedded
    ``tracks.data``) omit ``track_position`` — only ``/album/<id>/tracks`` and
    ``/track/<id>`` carry it. So numbering playlist tracks by their playlist index
    silently poisons the real album track number, which then rides onto the
    downloaded file's tag. This resolves the authoritative position per album
    (cache-first, best-effort — a failed album just isn't in the map).

    Pacing is the shared Deezer budget's job now (core/deezer_throttle.py); this
    used to take a ``sleep_s`` nobody else could see or account for."""
    positions: Dict[str, int] = {}
    _total = len(album_ids)
    for _done, aid in enumerate(album_ids, start=1):
        # Narrate: on a big playlist this pass is minutes of rate-limited
        # requests and the caller is showing a spinner. Best-effort — a
        # progress callback must never break metadata resolution.
        if progress_cb and (_done % 5 == 0 or _done == _total):
            try:
                progress_cb(_done, _total)
            except Exception as _cb_err:   # noqa: BLE001
                logger.debug("track-position progress callback failed: %s", _cb_err)
        aid = str(aid)
        at_list = None
        if cache:
            try:
                ct = cache.get_entity('deezer', 'album_tracks', aid)
                if ct and ct.get('data'):
                    at_list = ct['data']
            except Exception:   # noqa: BLE001 - cache is best-effort
                at_list = None
        if at_list is None:
            if outage_blocked('deezer'):
                # paused, the rest would each fail the same way
                break
            try:
                # Shared budget rather than a private sleep. The old fixed 0.2s
                # was invisible to every other Deezer caller and to the call
                # tracker, so a playlist load and the enrichment worker each
                # believed they had the quota to themselves.
                from core.deezer_throttle import wait_for_slot, is_quota_error, note_quota_exceeded
                wait_for_slot()
                from core.api_call_tracker import api_call_tracker
                api_call_tracker.record_call('deezer')
                r = session.get(f"{base_url}/album/{aid}/tracks", params={'limit': 500}, timeout=10)
                if getattr(r, 'ok', False):
                    _payload = r.json() or {}
                    # Deezer answers 200 and puts the quota failure in the body,
                    # so `r.ok` alone walks straight past it.
                    if is_quota_error(_payload):
                        note_quota_exceeded()
                        logger.warning("Deezer quota exceeded resolving album track positions — backing off")
                        break
                    at_list = _payload.get('data', [])
                    if cache and at_list is not None:
                        try:
                            cache.store_entity('deezer', 'album_tracks', aid, {'data': at_list})
                        except Exception as _cache_err:   # noqa: BLE001
                            logger.debug("album_tracks cache store failed for %s: %s", aid, _cache_err)
            except Exception:   # noqa: BLE001 - never let metadata resolution break the fetch
                at_list = None
        for at in (at_list or []):
            tp = at.get('track_position')
            if at.get('id') and tp:
                positions[str(at['id'])] = tp
    return positions


# ==================== Dataclasses (match iTunesClient / SpotifyClient format) ====================

def contributor_names(contributors: Any, fallback: str) -> List[str]:
    """the song's artists from Deezer's contributors, each once, in Deezer's
    order (#2486): Deezer can list the same artist as Main and again as
    Featured, and the tags got 'glichery; Staarz; Bibi Babydoll; Staarz; ...'.
    by id, else by name. ``[fallback]`` when there is no list of two or more"""
    if not isinstance(contributors, list) or len(contributors) < 2:
        return [fallback]
    names: List[str] = []
    seen_ids = set()
    seen_names = set()       # every name taken
    idless_names = set()     # names taken from an entry without an id
    for c in contributors:
        if not isinstance(c, dict) or not c.get('name'):
            continue
        name = str(c['name'])
        folded = name.casefold()
        if c.get('id'):
            # by id: two different artists can share a name. but the same name
            # already listed without an id is that artist again
            if str(c['id']) in seen_ids or folded in idless_names:
                continue
            seen_ids.add(str(c['id']))
        else:
            # no id: by name, against every artist already listed
            if folded in seen_names:
                continue
            idless_names.add(folded)
        seen_names.add(folded)
        names.append(name)
    return names or [fallback]


@dataclass
class Track:
    id: str
    name: str
    artists: List[str]
    album: str
    duration_ms: int
    popularity: int
    preview_url: Optional[str] = None
    external_urls: Optional[Dict[str, str]] = None
    image_url: Optional[str] = None
    release_date: Optional[str] = None
    track_number: Optional[int] = None
    disc_number: Optional[int] = None
    album_type: Optional[str] = None
    total_tracks: Optional[int] = None
    explicit: Optional[bool] = None
    # the track's own album. search only gives {id, title, cover}, the album
    # artist and track count need /album/{id} (#1605)
    album_id: Optional[str] = None

    @classmethod
    def from_deezer_track(cls, track_data: Dict[str, Any]) -> 'Track':
        # Extract album image
        album_data = track_data.get('album', {})
        album_image_url = None
        if isinstance(album_data, dict):
            album_image_url = album_data.get('cover_xl') or album_data.get('cover_big') or album_data.get('cover_medium')

        # Get artist name(s) — use contributors for multi-artist tracks (feat. collabs)
        artist_data = track_data.get('artist', {})
        artist_name = artist_data.get('name', 'Unknown Artist') if isinstance(artist_data, dict) else 'Unknown Artist'
        all_artists = contributor_names(track_data.get('contributors', []), artist_name)

        # Get album name
        album_name = ''
        if isinstance(album_data, dict):
            album_name = album_data.get('title', '')
        elif isinstance(album_data, str):
            album_name = album_data

        # Build external URLs
        external_urls = {}
        if track_data.get('link'):
            external_urls['deezer'] = track_data['link']

        # the album's own record_type when deezer sent it, else the store
        # rule on its track count and runtime when those are there
        nb_tracks = album_data.get('nb_tracks') if isinstance(album_data, dict) else None
        record_type = album_data.get('record_type') if isinstance(album_data, dict) else None
        album_type = track_data.get('type')  # Deezer sometimes returns 'album'/'single'
        if record_type:
            album_type = {'compile': 'compilation'}.get(record_type, record_type)
        elif not album_type and nb_tracks:
            from core.metadata.release_type import release_type_from_shape
            _secs = album_data.get('duration') or 0
            album_type = release_type_from_shape(
                nb_tracks, _secs * 1000 if isinstance(_secs, (int, float)) else None)

        return cls(
            id=str(track_data.get('id', '')),
            name=track_data.get('title', ''),
            artists=all_artists,
            album=album_name,
            duration_ms=track_data.get('duration', 0) * 1000,  # Deezer returns seconds
            popularity=track_data.get('rank', 0),
            preview_url=track_data.get('preview'),
            external_urls=external_urls if external_urls else None,
            image_url=album_image_url,
            release_date=track_data.get('release_date') or (album_data.get('release_date') if isinstance(album_data, dict) else None),
            track_number=track_data.get('track_position'),
            disc_number=track_data.get('disk_number', 1),
            album_type=album_type,
            total_tracks=nb_tracks,
            explicit=(bool(track_data['explicit_lyrics'])
                      if track_data.get('explicit_lyrics') is not None else None),
            album_id=(str(album_data['id'])
                      if isinstance(album_data, dict) and album_data.get('id') else None),
        )


@dataclass
class Artist:
    id: str
    name: str
    popularity: int
    genres: List[str]
    followers: int
    image_url: Optional[str] = None
    external_urls: Optional[Dict[str, str]] = None
    # how many releases deezer lists for them (nb_album), when it says
    album_count: Optional[int] = None

    @classmethod
    def from_deezer_artist(cls, artist_data: Dict[str, Any]) -> 'Artist':
        image_url = artist_data.get('picture_xl') or artist_data.get('picture_big') or artist_data.get('picture_medium')

        external_urls = {}
        if artist_data.get('link'):
            external_urls['deezer'] = artist_data['link']

        return cls(
            id=str(artist_data.get('id', '')),
            name=artist_data.get('name', ''),
            popularity=0,
            genres=[],
            followers=artist_data.get('nb_fan', 0),
            image_url=image_url,
            external_urls=external_urls if external_urls else None,
            album_count=(artist_data['nb_album'] if isinstance(artist_data.get('nb_album'), int)
                         else None),
        )


@dataclass
class Album:
    id: str
    name: str
    artists: List[str]
    release_date: str
    total_tracks: int
    album_type: str
    image_url: Optional[str] = None
    external_urls: Optional[Dict[str, str]] = None
    explicit: Optional[bool] = None
    upc: Optional[str] = None
    barcode: Optional[str] = None
    # the album artist's deezer id, when the answer names one (a search does,
    # an artist's own album list doesn't): music apps link the album to them
    artist_id: Optional[str] = None
    # deezer's number for the album's main genre: every list and search says it,
    # the names are only on the album's own page (#3162)
    genre_id: Optional[int] = None

    @classmethod
    def from_deezer_album(cls, album_data: Dict[str, Any]) -> 'Album':
        image_url = album_data.get('cover_xl') or album_data.get('cover_big') or album_data.get('cover_medium')

        external_urls = {}
        if album_data.get('link'):
            external_urls['deezer'] = album_data['link']

        artist_data = album_data.get('artist', {})
        artist_name = artist_data.get('name', 'Unknown Artist') if isinstance(artist_data, dict) else 'Unknown Artist'

        # Map Deezer record_type
        record_type = album_data.get('record_type', 'album')
        if record_type == 'single':
            album_type = 'single'
        elif record_type == 'ep':
            album_type = 'ep'
        elif record_type == 'compile':
            album_type = 'compilation'
        else:
            album_type = 'album'

        raw_upc = album_data.get('upc')
        upc_str = str(raw_upc).strip() if raw_upc else None

        return cls(
            id=str(album_data.get('id', '')),
            name=album_data.get('title', ''),
            artists=[artist_name],
            release_date=album_data.get('release_date', ''),
            total_tracks=album_data.get('nb_tracks', 0),
            album_type=album_type,
            image_url=image_url,
            external_urls=external_urls if external_urls else None,
            explicit=bool(album_data.get('explicit_lyrics', False)),
            upc=upc_str,
            barcode=upc_str,
            artist_id=(str(artist_data['id']) if isinstance(artist_data, dict) and artist_data.get('id')
                       else None),
            genre_id=album_data.get('genre_id') if isinstance(album_data.get('genre_id'), int) else None,
        )


@dataclass
class Playlist:
    id: str
    name: str
    description: Optional[str]
    owner: str
    public: bool
    collaborative: bool
    tracks: List[Track]
    total_tracks: int



# _title_rank buckets, best first. a different song by the artist ranks after
# a different version so the worker's own title check still sees it like
# before; a different version alone is never returned.
_EXACT_TITLE, _SAME_SONG, _OTHER_VERSION, _OTHER_SONG = 0, 1, 2, 3


def _title_key(title: str) -> str:
    from core.text.title_match import _fold
    return ' '.join(re.findall(r'[a-z0-9]+', _fold(title or '')))


def _base_title_key(title: str) -> str:
    # brackets first, then the " - ..." tail, so a dash inside the brackets
    # ("Get Lucky (Radio Edit - feat. X)") can't cut the title short
    base = re.sub(r'[\(\[][^\)\]]*[\)\]]', ' ', title or '')
    base = re.split(r'\s[-–—]\s', base, maxsplit=1)[0]
    base = re.sub(r'\b(feat|ft|featuring)\b.*$', ' ', base, flags=re.IGNORECASE)
    return _title_key(base)


def _title_rank(wanted: str, got: str) -> int:
    """how close a deezer title is to the one asked for. version markers come
    from the same table the musicbrainz recording match gates on: live, remix,
    reprise, acoustic, karaoke... are a different recording, radio edit and
    remastered are not."""
    from core.text.title_match import recording_version_markers
    if _title_key(wanted) == _title_key(got):
        return _EXACT_TITLE
    same_base = _base_title_key(wanted) == _base_title_key(got)
    if recording_version_markers(wanted) != recording_version_markers(got):
        return _OTHER_VERSION if same_base else _OTHER_SONG
    return _SAME_SONG if same_base else _OTHER_SONG

# The resources addressed by a Deezer id: /artist/<id>, /album/<id>/tracks, ...
_DEEZER_ID_ENDPOINT = re.compile(r'^/?(artist|album|track|playlist)/([^/?]*)')


def _deezer_id_is_usable(endpoint: str) -> bool:
    """Is the id in this endpoint one Deezer can be asked about?

    Deezer's ids are whole numbers, and its api does not reject anything else:
    it reads the leading digits and answers for THAT number. A Spotify artist
    id that happens to start with a digit, "5bPOuhK95xuq1U...", is read as
    artist 5, and ``/artist/5bPOuhK95xuq1U.../albums`` returns the albums of
    Amadou & Mariam. That is how a watched artist grew another act's whole
    catalogue (#2066). An id from any other source must never reach Deezer, so
    the one function every call goes through refuses it.

    ``isrc:<code>`` and ``upc:<code>`` are Deezer's own lookup forms and pass.
    Endpoints with no id in them (search, chart, user/me) pass untouched.
    """
    match = _DEEZER_ID_ENDPOINT.match(str(endpoint or ''))
    if not match:
        return True
    ident = match.group(2)
    return ident.isdigit() or ident.lower().startswith(('isrc:', 'upc:'))


def _without_repeats(tracks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """deezer lists some albums twice over (280987: 9 tracks, 18 returned), the
    second time with other track ids. the same recording at the same position
    is one track; without an isrc there's no telling, so those all stay."""
    seen = set()
    kept = []
    for track in tracks:
        isrc = track.get('isrc')
        key = (track.get('disk_number') or 1, track.get('track_position'), isrc)
        if isrc and key in seen:
            continue
        seen.add(key)
        kept.append(track)
    return kept


class DeezerClient:
    """
    Deezer API client for music metadata and playlist access.

    Provides metadata parity with iTunesClient for use as a fallback source.
    Also provides enrichment methods (search_artist, search_album, search_track)
    and playlist methods used by deezer_worker.py.

    Free, no authentication required.
    Rate limit: ~50 calls/5s.
    """

    BASE_URL = "https://api.deezer.com"

    def __init__(self):
        self.session = requests.Session()
        retry_strategy = Retry(
            total=3,
            connect=3,
            read=2,
            backoff_factor=0.3,
            status_forcelist=[500, 502, 503, 504],
            raise_on_status=False,
        )
        adapter = HTTPAdapter(
            max_retries=retry_strategy,
            pool_connections=20,
            pool_maxsize=20,
        )
        self.session.mount('https://', adapter)
        self.session.mount('http://', adapter)
        guard_session(self.session, 'deezer')
        self.session.headers.update({
            'User-Agent': 'SoulSync/1.0',
            'Accept': 'application/json',
            # Deezer localises genre NAMES by the caller's IP, so a german-hosted
            # server got "Filme/Videospiele" where 173 should read "Films/Games"
            # (#1157, PfannkuchenWolf). That breaks two things: one library ends
            # up with both spellings, because the album path takes the api's name
            # verbatim while the search path falls back to the english
            # _DEEZER_GENRE_MAP; and strict genre filtering matches nothing,
            # since the whitelist is english.
            #
            # Only genre names move with this header — album/artist/track
            # payloads come back byte-identical in en and de. 11 of deezer's 28
            # genres translate. Same header the deezer DOWNLOAD client has always
            # sent; this one was the odd one out.
            'Accept-Language': 'en-US,en;q=0.9',
        })
        self._access_token = None
        self._load_token()
        logger.info("Deezer client initialized" + (" (authenticated)" if self._access_token else " (public)"))

    def _load_token(self):
        """Load OAuth access token from config if available."""
        try:
            from core.settings import config_manager
            self._access_token = config_manager.get('deezer.access_token', None)
        except Exception:
            self._access_token = None

    def is_user_authenticated(self) -> bool:
        """Check if we have a Deezer OAuth user token (for favorites, playlists, etc.)"""
        return bool(self._access_token)

    def is_authenticated(self) -> bool:
        """Deezer public API requires no authentication — always available"""
        return True

    def reload_config(self):
        """Reload configuration — refresh OAuth token from config."""
        self._load_token()

    def _api_get(self, endpoint: str, params: dict = None, timeout: int = 15,
                 use_token: bool = True, max_retries: int = 2) -> Optional[Dict[str, Any]]:
        """Generic GET request to Deezer API with error handling and retry.
        Includes OAuth access_token when available for user-level endpoints.

        use_token=False for the PUBLIC endpoints - charts, editorial, search.
        They need no auth, and sending a stale token does not get ignored: the
        api answers `{"error": {"type": "OAuthException"}}` and the call fails
        outright. So a user with an expired Deezer link lost the browse rows
        that never needed their account in the first place.
        """
        if not _deezer_id_is_usable(endpoint):
            # #2066: never ask. See _deezer_id_is_usable for what Deezer does
            # with an id that is not one of its own.
            logger.warning("Deezer: refusing %r, that is not a Deezer id", endpoint)
            return None
        url = f"{self.BASE_URL}/{endpoint.lstrip('/')}"
        if params is None:
            params = {}
        # Include access token for authenticated requests
        if use_token and self._access_token and 'access_token' not in params:
            params['access_token'] = self._access_token

        for attempt in range(max_retries + 1):
            try:
                response = self.session.get(url, params=params, timeout=timeout)

                if response.status_code != 200:
                    logger.error(f"Deezer API returned status {response.status_code} for {endpoint}")
                    _note_failure(endpoint, f"status {response.status_code}")
                    return None

                data = response.json()

                if 'error' in data:
                    error = data['error']
                    error_type = error.get('type', 'Unknown')
                    error_msg = error.get('message', 'Unknown error')
                    if error_type == 'DataException':
                        logger.debug(f"Deezer data not found: {endpoint}")
                    else:
                        logger.error(f"Deezer API error ({error_type}): {error_msg}")
                        _note_failure(endpoint, f"{error_type}: {error_msg}")
                    return None

                return data

            except ServicePausedError as e:
                logger.debug("Deezer request skipped (%s): %s", endpoint, e)
                _note_failure(endpoint, "paused")
                return None
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                if attempt < max_retries:
                    logger.warning(
                        f"Deezer connection error on {endpoint} (attempt {attempt + 1}/{max_retries + 1}): {e}. Retrying with fresh connection..."
                    )
                    time.sleep(0.25 * (attempt + 1))
                    continue
                logger.error(f"Error in Deezer API request ({endpoint}): {e}")
                _note_failure(endpoint, str(e))
                return None
            except Exception as e:
                logger.error(f"Error in Deezer API request ({endpoint}): {e}")
                _note_failure(endpoint, str(e))
                return None

        _note_failure(endpoint, "no answer")
        return None

    # ==================== Metadata Source Methods (iTunesClient parity) ====================
    # These methods follow the same interface as iTunesClient so DeezerClient
    # can serve as a drop-in fallback metadata source in SpotifyClient.

    @rate_limited
    def search_tracks(
        self,
        query: str = '',
        limit: int = 20,
        *,
        track: Optional[str] = None,
        artist: Optional[str] = None,
        album: Optional[str] = None,
    ) -> List[Track]:
        """Search for tracks — returns Track dataclass list (metadata source interface).

        Two call modes:

        1. **Free-text** (`query='Foreigner Dirty White Boy'`) — legacy
           shape, passes the string straight to Deezer's `q` param.
           Same behaviour as before, kept for backward compat.

        2. **Field-scoped** (`track='Dirty White Boy', artist='Foreigner'`) —
           builds Deezer's advanced search syntax (`track:"X" artist:"Y"`).
           Massively tighter relevance than the free-text path because
           the API matches each term in the right field instead of
           anywhere across title / lyrics / artist / album / contributors.
           Without this, the Deezer ranking buries the canonical track
           under karaoke / cover / "originally performed by" variants
           — see issue #534.

        Field-scoped form is used whenever ``track`` or ``artist`` is
        provided. ``query`` is ignored in that case (the field params
        are authoritative). When both are missing, falls through to
        ``query``. The cache key is the constructed query string in
        either case so the two paths share entries naturally.
        """
        # Build the actual API query — advanced syntax when callers pass
        # field hints, raw query otherwise.
        used_advanced = bool(track or artist or album)
        if used_advanced:
            api_query = self._build_advanced_query(track=track, artist=artist, album=album)
        else:
            api_query = query

        if not api_query:
            return []

        tracks = self._search_tracks_with_query(api_query, limit)

        # Safety net: Deezer's advanced syntax is `artist:"X"`-style
        # substring match, but in practice it's brittle on artist name
        # variants ("Foreigner [US]", "The Foreigner", etc.) and on
        # tracks indexed under non-canonical title spellings. When the
        # advanced query returns nothing, fall back to a free-text join
        # so the user sees the prior (less-relevant but non-empty) result
        # set rather than "No matches" — same behaviour as pre-fix for
        # this edge case. Caller-side rerank still tightens the result.
        if not tracks and used_advanced:
            fallback_parts = [p for p in (track, artist, album) if p]
            fallback_query = ' '.join(fallback_parts)
            if fallback_query and fallback_query != api_query:
                logger.debug(
                    "[Deezer] Advanced query returned 0 results, falling back "
                    "to free-text: %r → %r", api_query, fallback_query,
                )
                tracks = self._search_tracks_with_query(fallback_query, limit)

        return tracks

    @rate_limited
    def get_artist_radio(self, artist_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        """songs by an artist and by artists like them, as deezer sends them"""
        data = self._api_get(f'artist/{artist_id}/radio', {'limit': limit}) or {}
        return [t for t in data.get('data') or [] if isinstance(t, dict)]

    @rate_limited
    def search_tracks_from(self, query: str, start: int, limit: int = 100) -> List[Track]:
        """free text from the ``start``-th hit on, for a list longer than one page"""
        return self._search_tracks_with_query(query, limit, start=start) if query else []

    def _search_tracks_with_query(self, api_query: str, limit: int, start: int = 0) -> List[Track]:
        """Cache-aware single API call. Pulled out so the
        ``search_tracks`` orchestration can call this twice (advanced
        query → free-text fallback) without duplicating the cache +
        parse + store dance."""
        cache = get_metadata_cache()
        cache_query = f"{api_query} [from {start}]" if start else api_query
        cached_results = cache.get_search_results('deezer', 'track', cache_query, limit)
        if cached_results is not None:
            tracks = []
            for raw in cached_results:
                try:
                    tracks.append(Track.from_deezer_track(raw))
                except Exception as e:
                    logger.debug("Track.from_deezer_track cache parse: %s", e)
            if tracks:
                return tracks

        params = {'q': api_query, 'limit': min(limit, 100)}
        if start:
            params['index'] = start
        data = self._api_get('search/track', params)
        if not data or 'data' not in data:
            return []

        tracks = []
        raw_items = []
        for track_data in data['data']:
            track_obj = Track.from_deezer_track(track_data)
            tracks.append(track_obj)
            raw_items.append(track_data)

        entries = [(str(td.get('id', '')), td) for td in raw_items if td.get('id')]
        if entries:
            cache.store_entities_bulk('deezer', 'track', entries)
            cache.store_search_results('deezer', 'track', cache_query, limit,
                                       [str(td.get('id', '')) for td in raw_items if td.get('id')])

        return tracks

    @staticmethod
    def _build_advanced_query(
        *,
        track: Optional[str] = None,
        artist: Optional[str] = None,
        album: Optional[str] = None,
    ) -> str:
        """Compose Deezer's advanced search syntax from field hints.

        Per Deezer's docs:
        https://developers.deezer.com/api/search

            q=track:"X" artist:"Y" album:"Z"

        but the artist:"Y" filter is broken on deezer's side (#1295): with
        it in, even their own docs example comes back empty. track: and
        album: still work, so the artist goes in as plain words, which
        still ranks the right artist up. callers check the artist on the
        way out.

        Quotes around each value preserve multi-word phrases. Empty
        fields are skipped. Embedded double-quotes get stripped (no
        escape mechanism in Deezer's syntax) — rare in practice, but
        a search for `O"Hara` would otherwise produce a malformed
        query.
        """
        parts = []
        if artist:
            parts.append(artist.replace(chr(34), ""))
        if track:
            parts.append(f'track:"{track.replace(chr(34), "")}"')
        if album:
            parts.append(f'album:"{album.replace(chr(34), "")}"')
        return ' '.join(parts)

    @rate_limited
    def search_artists(self, query: str, limit: int = 20) -> List[Artist]:
        """Search for artists — returns Artist dataclass list (metadata source interface)"""
        cache = get_metadata_cache()
        cached_results = cache.get_search_results('deezer', 'artist', query, limit)
        if cached_results is not None:
            artists = []
            for raw in cached_results:
                try:
                    artists.append(Artist.from_deezer_artist(raw))
                except Exception as e:
                    logger.debug("Artist.from_deezer_artist cache parse: %s", e)
            if artists:
                return artists

        data = self._api_get('search/artist', {'q': query, 'limit': min(limit, 100)})
        if not data or 'data' not in data:
            return []

        artists = []
        raw_items = []
        for artist_data in data['data']:
            artist = Artist.from_deezer_artist(artist_data)
            artists.append(artist)
            raw_items.append(artist_data)

        entries = [(str(ad.get('id', '')), ad) for ad in raw_items if ad.get('id')]
        if entries:
            cache.store_entities_bulk('deezer', 'artist', entries)
            cache.store_search_results('deezer', 'artist', query, limit,
                                       [str(ad.get('id', '')) for ad in raw_items if ad.get('id')])

        return artists

    @rate_limited
    def search_albums(self, query: str, limit: int = 20) -> List[Album]:
        """Search for albums — returns Album dataclass list (metadata source interface)"""
        cache = get_metadata_cache()
        cached_results = cache.get_search_results('deezer', 'album', query, limit)
        if cached_results is not None:
            albums = []
            for raw in cached_results:
                try:
                    albums.append(Album.from_deezer_album(raw))
                except Exception as e:
                    logger.debug("Album.from_deezer_album cache parse: %s", e)
            if albums:
                return albums

        data = self._api_get('search/album', {'q': query, 'limit': min(limit, 100)})
        if not data or 'data' not in data:
            return []

        albums = []
        raw_items = []
        for album_data in data['data']:
            album = Album.from_deezer_album(album_data)
            albums.append(album)
            raw_items.append(album_data)

        entries = [(str(ad.get('id', '')), ad) for ad in raw_items if ad.get('id')]
        if entries:
            cache.store_entities_bulk('deezer', 'album', entries, skip_if_exists=True)
            cache.store_search_results('deezer', 'album', query, limit,
                                       [str(ad.get('id', '')) for ad in raw_items if ad.get('id')])

        return albums[:limit]

    # ── Editorial playlists ──────────────────────────────────────
    #
    # Deezer's own editors publish playlists per genre, and the public API
    # serves them with no key and no auth. These are the "top stuff" rows: the
    # same thing the Deezer app opens on.
    #
    # `chart/{genre}/playlists` is the curated selection. Genre 0 is the
    # everything chart and is deliberately tiny (four entries), so a browse that
    # only asked for 0 would look broken; the per-genre charts are where the
    # content is (Rock 50, Dance 40, Rap 35 when this was written).
    #
    # Nothing here needs a token, so it works for every user whether or not they
    # have linked a Deezer account.

    # The fallback genre set, used only when `GET /genre` cannot be reached.
    # The live list is asked for instead (see get_editorial_genres): this used
    # to BE the list, and shipping twelve of Deezer's twenty-eight quietly hid
    # Metal, Country, Blues, Folk, Soul & Funk and every regional category.
    EDITORIAL_GENRES = (
        (0, 'Top'),
        (132, 'Pop'),
        (116, 'Rap / Hip Hop'),
        (152, 'Rock'),
        (113, 'Dance'),
        (106, 'Electro'),
        (165, 'R&B'),
        (85, 'Alternative'),
        (144, 'Reggae'),
        (129, 'Jazz'),
        (98, 'Classical'),
        (173, 'Films / Games'),
    )

    def get_editorial_genres(self) -> List[Dict[str, Any]]:
        """The genres a browse can ask for, as [{id, name}].

        Asked for rather than hardcoded. The first version shipped twelve names
        as a constant to save a request, which cost sixteen genres - Metal,
        Country, Blues, Soul & Funk, Folk and every regional category among
        them. One cached call is worth more than that.

        EDITORIAL_GENRES stays as the fallback, so the chips still appear when
        Deezer is unreachable, and 'All' is kept at the front because it is the
        row the shelf opens on.
        """
        data = self._api_get('genre', use_token=False)
        rows = (data or {}).get('data') or []
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            gid = row.get('id')
            name = str(row.get('name') or '').strip()
            if gid is None or not name:
                continue
            out.append({'id': int(gid), 'name': name})
        if not out:
            logger.debug("Deezer genre list unavailable; using the built-in set")
            return [{'id': gid, 'name': name} for gid, name in self.EDITORIAL_GENRES]
        out.sort(key=lambda g: (g['id'] != 0, g['name'].lower()))
        return out

    @rate_limited
    def get_editorial_playlists(self, genre_id: int = 0, limit: int = 25) -> List[Dict[str, Any]]:
        """Deezer's curated playlists for one genre.

        Returns the normalised shape the discover shelf reads, or [] on any
        failure - a browse row that cannot load is an empty row, never an error
        the page has to handle.
        """
        try:
            genre_id = int(genre_id)
        except (TypeError, ValueError):
            genre_id = 0
        limit = max(1, min(int(limit or 25), 100))

        data = self._api_get(f'chart/{genre_id}/playlists', {'limit': limit}, use_token=False)
        items = (data or {}).get('data') or []
        if not items:
            logger.debug("No Deezer editorial playlists for genre %s", genre_id)
            return []

        out = []
        for item in items:
            playlist = self._editorial_playlist_to_dict(item)
            if playlist:
                out.append(playlist)
        logger.info("Deezer editorial: %s playlists for genre %s", len(out), genre_id)
        return out

    @rate_limited
    def search_playlists(self, query: str, limit: int = 25) -> List[Dict[str, Any]]:
        """Search Deezer playlists by name. Editorial and user playlists mixed.

        Same normalised shape as get_editorial_playlists, so a shelf can render
        either without caring which it asked for.
        """
        query = (query or '').strip()
        if not query:
            return []
        limit = max(1, min(int(limit or 25), 100))
        data = self._api_get('search/playlist', {'q': query, 'limit': limit}, use_token=False)
        items = (data or {}).get('data') or []
        out = []
        for item in items:
            playlist = self._editorial_playlist_to_dict(item)
            if playlist:
                out.append(playlist)
        return out

    @staticmethod
    def _editorial_playlist_to_dict(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """One api playlist row -> the shape the shelf and the loader share.

        `id` is what matters: it is the same id /api/deezer/playlist/<id> already
        takes, so a card picked here goes through the pipeline that already
        exists rather than a second one built for browsing.
        """
        if not isinstance(item, dict):
            return None
        playlist_id = str(item.get('id') or '').strip()
        title = str(item.get('title') or '').strip()
        if not playlist_id or not title:
            return None
        user = item.get('user') if isinstance(item.get('user'), dict) else {}
        # picture_xl is 1000x1000; the shelf wants art that survives a retina
        # tile, and the smaller keys are the same image scaled down
        image = (item.get('picture_xl') or item.get('picture_big')
                 or item.get('picture_medium') or item.get('picture') or '')
        return {
            'id': playlist_id,
            'title': title,
            'creator': str(user.get('name') or 'Deezer').strip() or 'Deezer',
            'track_count': int(item.get('nb_tracks') or 0),
            'image_url': image,
            'link': str(item.get('link') or ''),
            'source': 'deezer',
        }

    def get_track_details(self, track_id: str) -> Optional[Dict[str, Any]]:
        """Get detailed track info — returns Spotify-compatible dict (metadata source interface)"""
        cache = get_metadata_cache()
        cached = cache.get_entity('deezer', 'track', str(track_id))
        if cached and cached.get('title') and _is_full_track_payload(cached):
            return self._build_enhanced_track(cached)
        # Otherwise fall through to fetch full data from API

        data = self._fetch_track_raw(str(track_id))
        if not data:
            return None

        cache.store_entity('deezer', 'track', str(track_id), data)
        return self._build_enhanced_track(data)

    @rate_limited
    def _fetch_track_raw(self, track_id: str) -> Optional[Dict[str, Any]]:
        """/track/<id>, inside the shared deezer budget: a cache miss here ran
        straight past core/deezer_throttle, once per imported song (#2785)"""
        return self._api_get(f'track/{track_id}')

    def _build_enhanced_track(self, track_data: Dict[str, Any]) -> Dict[str, Any]:
        """Build Spotify-compatible enhanced track dict from raw Deezer data"""
        artist_data = track_data.get('artist', {})
        album_data = track_data.get('album', {})

        artist_name = artist_data.get('name', 'Unknown Artist') if isinstance(artist_data, dict) else 'Unknown Artist'
        album_name = album_data.get('title', '') if isinstance(album_data, dict) else str(album_data) if album_data else ''
        album_id = str(album_data.get('id', '')) if isinstance(album_data, dict) else ''

        # Use contributors for multi-artist tracks, each artist once (#2486)
        all_artists = contributor_names(track_data.get('contributors', []), artist_name)
        # the album's own artist (#2486): /track/<id> gives the album no artist,
        # and the song's singer stood in for it, so one album split in two
        # and a soundtrack took the singer's name. the album's response is
        # cached and shared with every song of it (#1605 did this for downloads)
        album_artist = DeezerClient._album_artist_name(self, album_id) or artist_name

        return {
            'id': str(track_data.get('id', '')),
            'name': track_data.get('title', ''),
            'track_number': track_data.get('track_position', 0),
            'disc_number': track_data.get('disk_number', 1),
            'duration_ms': track_data.get('duration', 0) * 1000,
            'explicit': track_data.get('explicit_lyrics', False),
            'artists': all_artists,
            'primary_artist': artist_name,
            'album': {
                'id': album_id,
                'name': album_name,
                'total_tracks': album_data.get('nb_tracks', 0) if isinstance(album_data, dict) else 0,
                'release_date': track_data.get('release_date', '') or (album_data.get('release_date', '') if isinstance(album_data, dict) else ''),
                'album_type': 'album',
                'artists': [album_artist]
            },
            'is_album_track': (album_data.get('nb_tracks', 0) if isinstance(album_data, dict) else 0) > 1,
            # the download tagger and the bpm backfill read these off the top
            # level, and only ever found them in raw_data, so neither got a
            # deezer bpm or isrc
            'bpm': track_data.get('bpm') or 0,
            'isrc': track_data.get('isrc') or '',
            'raw_data': track_data
        }

    def _album_artist_name(self, album_id: str) -> Optional[str]:
        """an album's own artist name, from its (cached) /album/<id>; None when
        it can't be read, so the caller keeps what it had"""
        if not album_id:
            return None
        # the cache first, and any cached album will do (a search's album has
        # its artist too): get_album_raw waits for a rate-limit slot before it
        # even looks at the cache, and wants a full album there
        raw = None
        try:
            cached = get_metadata_cache().get_entity('deezer', 'album', str(album_id))
            if isinstance(cached, dict) and isinstance(cached.get('artist'), dict) \
                    and cached['artist'].get('name'):
                raw = cached
        except Exception:  # noqa: BLE001 - no cache: ask deezer
            raw = None
        if raw is None:
            fetch = getattr(self, 'get_album_raw', None)
            if not callable(fetch):
                return None
            try:
                raw = fetch(album_id) or {}
            except Exception:  # noqa: BLE001 - a name is never a reason to fail
                return None
        artist = raw.get('artist') if isinstance(raw, dict) else None
        name = artist.get('name') if isinstance(artist, dict) else None
        return str(name).strip() or None if name else None

    def get_track_features(self, track_id: str) -> Optional[Dict[str, Any]]:
        """Deezer does not provide audio features like Spotify"""
        return None

    def get_album_metadata(self, album_id: str, include_tracks: bool = True) -> Optional[Dict[str, Any]]:
        """Get album info — returns Spotify-compatible dict (metadata source interface).

        Matches iTunesClient.get_album() interface. The enrichment method below
        is get_album_raw() (used by deezer_worker.py)."""
        cache = get_metadata_cache()
        cached = cache.get_entity('deezer', 'album', str(album_id))
        # Only use cache if it has full album data (release_date indicates full API response,
        # not just a search result which lacks release_date and track details)
        if cached and cached.get('title') and cached.get('release_date'):
            return self._build_album_result(cached, album_id, include_tracks)

        data = self._api_get(f'album/{album_id}')
        if not data:
            # Fall back to cached if API fails
            if cached and cached.get('title'):
                return self._build_album_result(cached, album_id, include_tracks)
            return None

        cache.store_entity('deezer', 'album', str(album_id), data)
        return self._build_album_result(data, album_id, include_tracks)

    def _build_album_result(self, album_data: Dict[str, Any], album_id: str, include_tracks: bool = True) -> Dict[str, Any]:
        """Build Spotify-compatible album result from Deezer data"""
        from core.metadata.deezer_genres import album_genre_names
        images = []
        for size_key, height in [('cover_xl', 1000), ('cover_big', 500), ('cover_medium', 250), ('cover_small', 56)]:
            if album_data.get(size_key):
                images.append({'url': album_data[size_key], 'height': height, 'width': height})

        artist_data = album_data.get('artist', {})
        artist_name = artist_data.get('name', 'Unknown Artist') if isinstance(artist_data, dict) else 'Unknown Artist'
        artist_id = str(artist_data.get('id', '')) if isinstance(artist_data, dict) else ''

        record_type = album_data.get('record_type', 'album')
        if record_type == 'single':
            album_type = 'single'
        elif record_type == 'ep':
            album_type = 'ep'
        elif record_type == 'compile':
            album_type = 'compilation'
        else:
            album_type = 'album'

        album_result = {
            'id': str(album_data.get('id', album_id)),
            'name': album_data.get('title', ''),
            'images': images,
            'artists': [{'name': artist_name, 'id': artist_id}],
            'release_date': album_data.get('release_date', ''),
            'total_tracks': album_data.get('nb_tracks', 0),
            'album_type': album_type,
            # deezer keeps genre on the album, never the track or artist (#1607)
            'genres': album_genre_names(album_data),
            'external_urls': {'deezer': album_data.get('link', '')},
            'uri': f"deezer:album:{album_data.get('id', '')}",
            '_source': 'deezer',
            '_raw_data': album_data
        }

        if include_tracks:
            tracks_data = self.get_album_tracks(album_id)
            if tracks_data and 'items' in tracks_data:
                album_result['tracks'] = tracks_data
            else:
                album_result['tracks'] = {'items': [], 'total': 0}

        return album_result

    def get_album_tracks(self, album_id: str) -> Optional[Dict[str, Any]]:
        """Get album tracks — returns Spotify-compatible format (metadata source interface)"""
        cache = get_metadata_cache()
        cached = cache.get_entity('deezer', 'album', f"{album_id}_tracks")
        if cached:
            return cached

        data = self._api_get(f'album/{album_id}/tracks', {'limit': 500})
        if not data or 'data' not in data:
            album_data = self._api_get(f'album/{album_id}')
            if album_data and 'tracks' in album_data and 'data' in album_data['tracks']:
                data = album_data['tracks']
            else:
                return None

        # Get album-level info for images and name
        album_info = self._api_get(f'album/{album_id}')
        album_images = []
        album_name = ''
        if album_info:
            album_name = album_info.get('title', '')
            for size_key, height in [('cover_xl', 1000), ('cover_big', 500), ('cover_medium', 250)]:
                if album_info.get(size_key):
                    album_images.append({'url': album_info[size_key], 'height': height, 'width': height})

        tracks = []
        for item in _without_repeats(data['data']):
            artist_data = item.get('artist', {})
            artist_name = artist_data.get('name', 'Unknown Artist') if isinstance(artist_data, dict) else 'Unknown Artist'

            normalized_track = {
                'id': str(item.get('id', '')),
                'name': item.get('title', ''),
                'artists': [{'name': artist_name}],
                'album': {
                    'id': str(album_id),
                    'name': album_name,
                    'images': album_images,
                    'release_date': album_info.get('release_date', '') if album_info else ''
                },
                'duration_ms': item.get('duration', 0) * 1000,
                'track_number': item.get('track_position', 0),
                'disc_number': item.get('disk_number', 1),
                'explicit': item.get('explicit_lyrics', False),
                'preview_url': item.get('preview'),
                'uri': f"deezer:track:{item.get('id', '')}",
                'external_urls': {'deezer': item.get('link', '')},
                '_source': 'deezer'
            }
            if item.get('isrc'):
                # where spotify has it, so a tracklist fills it (#2952)
                normalized_track['external_ids'] = {'isrc': item['isrc']}
            tracks.append(normalized_track)

        tracks.sort(key=lambda t: (t.get('disc_number', 1), t.get('track_number', 0)))

        logger.info(f"Retrieved {len(tracks)} tracks for album {album_id}")

        result = {
            'items': tracks,
            'total': len(tracks),
            'limit': len(tracks),
            'next': None
        }

        cache.store_entity('deezer', 'album', f"{album_id}_tracks", result)

        # Cache individual tracks
        for item in data['data']:
            if item.get('id'):
                cache.store_entity('deezer', 'track', str(item['id']), item)

        return result

    def get_artist_top_tracks(self, artist_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Return the artist's top tracks in Spotify-compatible dict format.

        Wraps Deezer's `/artist/{id}/top?limit=N`. Returns dicts with the same
        shape Spotify's `artist_top_tracks` produces — id, name, artists, album
        (with album_type / total_tracks / release_date / images), duration_ms,
        track_number, disc_number — so callers don't need to branch on source.
        """
        if not artist_id:
            return []
        try:
            limit = max(1, min(int(limit or 10), 100))
        except (TypeError, ValueError):
            limit = 10

        data = self._api_get(f'artist/{artist_id}/top', {'limit': limit})
        if not data or 'data' not in data:
            return []

        tracks = []
        for track_data in data['data']:
            if not isinstance(track_data, dict):
                continue
            artist_data = track_data.get('artist') or {}
            album_data = track_data.get('album') or {}

            # Build images list from any cover sizes Deezer returned for the album
            images = []
            if isinstance(album_data, dict):
                for size_key, dim in [('cover_xl', 1000), ('cover_big', 500),
                                       ('cover_medium', 250), ('cover_small', 56)]:
                    if album_data.get(size_key):
                        images.append({'url': album_data[size_key], 'height': dim, 'width': dim})

            # Deezer `/artist/{id}/top` results don't include record_type on the
            # nested album object; we don't have a track-count to infer from
            # either. Default 'album' so the path-builder template variable
            # always has something to substitute (existing behavior elsewhere).
            album_payload = {
                'id': str(album_data.get('id', '')) if isinstance(album_data, dict) else '',
                'name': album_data.get('title', '') if isinstance(album_data, dict) else '',
                'album_type': 'album',
                'images': images,
                'release_date': '',
                'total_tracks': 0,
                'artists': [{'name': artist_data.get('name', '')}] if isinstance(artist_data, dict) else [],
            }

            # every artist of the song, the main one first: deezer's
            # contributors when it sends them, each once (#2754: a collab
            # showed its main artist alone)
            main = {
                'id': str(artist_data.get('id', '')) if isinstance(artist_data, dict) else '',
                'name': artist_data.get('name', '') if isinstance(artist_data, dict) else '',
            }
            song_artists = [main]
            for c in track_data.get('contributors') or []:
                if not isinstance(c, dict) or not c.get('name'):
                    continue
                cid = str(c.get('id') or '')
                if any((cid and cid == a['id']) or str(c['name']).casefold() == str(a['name']).casefold()
                       for a in song_artists):
                    continue
                song_artists.append({'id': cid, 'name': str(c['name'])})

            tracks.append({
                'id': str(track_data.get('id', '')),
                'name': track_data.get('title', ''),
                'artists': song_artists,
                'album': album_payload,
                'duration_ms': (track_data.get('duration') or 0) * 1000,  # Deezer is seconds
                'popularity': track_data.get('rank', 0),
                'preview_url': track_data.get('preview'),
                'external_urls': {'deezer': track_data['link']} if track_data.get('link') else {},
                'track_number': track_data.get('track_position'),
                'disc_number': track_data.get('disk_number', 1),
                'explicit': bool(track_data.get('explicit_lyrics', False)),
                '_source': 'deezer',
            })

        return tracks

    def get_artist_info(self, artist_id: str) -> Optional[Dict[str, Any]]:
        """Get full artist details — returns Spotify-compatible dict (metadata source interface).

        Matches iTunesClient.get_artist() interface."""
        cache = get_metadata_cache()
        cached = cache.get_entity('deezer', 'artist', str(artist_id))
        if cached and cached.get('name'):
            return self._build_artist_result(cached)

        data = self._api_get(f'artist/{artist_id}')
        if not data:
            return None

        cache.store_entity('deezer', 'artist', str(artist_id), data)
        return self._build_artist_result(data)

    def _build_artist_result(self, artist_data: Dict[str, Any]) -> Dict[str, Any]:
        """Build Spotify-compatible artist result from Deezer data"""
        images = []
        for size_key, height in [('picture_xl', 1000), ('picture_big', 500), ('picture_medium', 250), ('picture_small', 56)]:
            if artist_data.get(size_key):
                images.append({'url': artist_data[size_key], 'height': height, 'width': height})

        return {
            'id': str(artist_data.get('id', '')),
            'name': artist_data.get('name', ''),
            'images': images,
            'genres': [],
            'popularity': 0,
            'followers': {'total': artist_data.get('nb_fan', 0)},
            'external_urls': {'deezer': artist_data.get('link', '')},
            'uri': f"deezer:artist:{artist_data.get('id', '')}",
            '_source': 'deezer',
            '_raw_data': artist_data
        }

    def get_artist_albums_list(self, artist_id: str, album_type: str = 'album,single', limit: int = 200) -> List[Album]:
        """Get albums by artist ID — returns Album dataclass list (metadata source interface).

        Matches iTunesClient.get_artist_albums() interface.
        Paginates through all results up to the requested limit."""
        cache = get_metadata_cache()
        cached_items = get_cached_artist_album_items(cache, 'deezer', artist_id, album_type=album_type, limit=limit)
        if cached_items:
            try:
                requested_types = [t.strip() for t in album_type.split(',')]
                cached_albums = []
                for album_data in cached_items:
                    album = Album.from_deezer_album(album_data)
                    if album_type != 'album,single':
                        if album.album_type not in requested_types:
                            if not (album.album_type == 'ep' and 'single' in requested_types):
                                continue
                    cached_albums.append(album)
                return cached_albums[:limit]
            except Exception as e:
                logger.debug("Deezer artist albums cache reuse failed: %s", e)

        albums = []
        all_raw = []
        requested_types = [t.strip() for t in album_type.split(',')]
        offset = 0
        page_size = 100  # Deezer API max per request
        complete = True  # cleared if pagination breaks on a transient/malformed error

        while offset < limit:
            fetch_limit = min(page_size, limit - offset)
            data = self._api_get(f'artist/{artist_id}/albums', {'limit': fetch_limit, 'index': offset})
            if not data or 'data' not in data:
                # Malformed/transient response mid-pagination — what we have is a
                # PARTIAL discography. Don't cache it as the full list (mirrors the
                # Spotify truncated-fetch guard). #853 follow-up.
                complete = False
                break
            if len(data['data']) == 0:
                break  # No more albums — a clean end of pagination.

            for album_data in data['data']:
                all_raw.append(album_data)
                album = Album.from_deezer_album(album_data)

                if album_type != 'album,single':
                    if album.album_type not in requested_types:
                        if not (album.album_type == 'ep' and 'single' in requested_types):
                            continue

                albums.append(album)

            if len(data['data']) < fetch_limit:
                break  # Last page
            offset += len(data['data'])

        # Deezer's /artist/{id}/albums endpoint doesn't include artist info on each album.
        # Inject it so cached album entities have artist_name for discover page display.
        artist_stub = None
        if albums and albums[0].artists:
            artist_stub = {'id': int(artist_id) if artist_id.isdigit() else 0, 'name': albums[0].artists[0]}
        entries = []
        for ad in all_raw:
            if ad.get('id'):
                if artist_stub and not ad.get('artist'):
                    ad['artist'] = artist_stub
                entries.append((str(ad['id']), ad))
        if entries:
            cache.store_entities_bulk('deezer', 'album', entries, skip_if_exists=True)
        # Only cache the artist→album-LIST when pagination finished cleanly; a
        # partial list would otherwise serve an incomplete discography until TTL.
        # (Individual album entities above are complete, so they cache regardless.)
        if complete:
            store_artist_album_items(cache, 'deezer', artist_id, all_raw, album_type=album_type, limit=limit)

        logger.info(f"Retrieved {len(albums)} albums for artist {artist_id}")
        return albums[:limit]

    # the album-list cache keys the scanner and the artist pages use, so a
    # genre lookup right after either reads what they already fetched
    _GENRE_ALBUM_CACHE_KEYS = (('album,single,ep', 50), ('album,single', 200), ('album,single', 50))

    def get_artist_genres(self, artist_id: str) -> List[str]:
        """genre names for a deezer artist, worked out from their albums.

        deezer's artist object has no genres, only albums do (genre_id). a
        cached album list costs nothing, otherwise it's one album-list call.
        [] when deezer has nothing, never raises.
        """
        from core.metadata.deezer_genres import artist_genres_from_albums
        artist_id = str(artist_id or '').strip()
        if not artist_id:
            return []
        try:
            cache = get_metadata_cache()
            items = None
            for album_type, limit in self._GENRE_ALBUM_CACHE_KEYS:
                items = get_cached_artist_album_items(
                    cache, 'deezer', artist_id, album_type=album_type, limit=limit)
                if items:
                    break
            if not items:
                items = self._fetch_artist_album_items_for_genres(artist_id)
            if not items:
                return []
            return artist_genres_from_albums(items, self.get_genre_names())
        except Exception as e:
            logger.debug("Deezer artist genres failed for %s: %s", artist_id, e)
            return []

    @rate_limited
    def _fetch_artist_album_items_for_genres(self, artist_id: str) -> List[Dict[str, Any]]:
        data = self._api_get(f'artist/{artist_id}/albums', {'limit': 50}, use_token=False)
        items = (data or {}).get('data') if isinstance(data, dict) else None
        return items if isinstance(items, list) else []

    def get_genre_names(self) -> Dict[int, str]:
        """deezer's genre id -> name map. about 25 entries, fetched once."""
        cached = getattr(self, '_genre_names', None)
        if cached:
            return cached
        names = self._fetch_genre_names()
        if names:
            self._genre_names = names
        return names

    @rate_limited
    def _fetch_genre_names(self) -> Dict[int, str]:
        from core.metadata.deezer_genres import genre_names_from_response
        return genre_names_from_response(self._api_get('genre', use_token=False))

    # ==================== Interface Aliases (match iTunesClient method names) ====================
    # These allow SpotifyClient to call self._fallback.get_album() etc. without
    # conditional dispatch — same method names as iTunesClient.
    get_album = get_album_metadata
    get_artist = get_artist_info
    get_artist_albums = get_artist_albums_list

    def _get_artist_image_from_albums(self, artist_id: str) -> Optional[str]:
        """Compatibility with iTunesClient — Deezer artists have direct image URLs."""
        artist_data = self._api_get(f'artist/{artist_id}')
        if artist_data:
            return artist_data.get('picture_xl') or artist_data.get('picture_big') or artist_data.get('picture_medium')
        return None

    # ==================== User Methods (require OAuth) ====================

    @rate_limited
    def get_user_favorite_artists(self, limit: int = 200) -> list:
        """Fetch user's favorite artists from Deezer. Requires OAuth access token.
        Returns list of dicts with deezer_id, name, image_url."""
        if not self._access_token:
            logger.debug("Deezer not user-authenticated — cannot fetch favorites")
            return []
        try:
            artists = []
            index = 0
            while len(artists) < limit:
                data = self._api_get('user/me/artists', params={
                    'limit': min(100, limit - len(artists)),
                    'index': index
                })
                if not data or 'data' not in data:
                    break
                items = data['data']
                if not items:
                    break
                for a in items:
                    artists.append({
                        'deezer_id': str(a.get('id', '')),
                        'name': a.get('name', ''),
                        'image_url': a.get('picture_xl') or a.get('picture_big') or a.get('picture_medium', ''),
                    })
                if not data.get('next'):
                    break
                index += len(items)
                time.sleep(0.3)  # Extra breathing room

            logger.info(f"Retrieved {len(artists)} favorite artists from Deezer")
            return artists
        except Exception as e:
            logger.error(f"Error fetching Deezer favorite artists: {e}")
            return []

    @rate_limited
    def get_user_favorite_albums(self, limit: int = 200) -> list:
        """Fetch user's favorite albums from Deezer. Requires OAuth access token.
        Returns list of dicts with deezer_id, album_name, artist_name, image_url, release_date, total_tracks."""
        if not self._access_token:
            logger.debug("Deezer not user-authenticated — cannot fetch favorite albums")
            return []
        try:
            albums = []
            index = 0
            while len(albums) < limit:
                data = self._api_get('user/me/albums', params={
                    'limit': min(100, limit - len(albums)),
                    'index': index
                })
                if not data or 'data' not in data:
                    break
                items = data['data']
                if not items:
                    break
                for a in items:
                    artist_name = ''
                    if isinstance(a.get('artist'), dict):
                        artist_name = a['artist'].get('name', '')
                    albums.append({
                        'deezer_id': str(a.get('id', '')),
                        'album_name': a.get('title', ''),
                        'artist_name': artist_name,
                        'image_url': a.get('cover_xl') or a.get('cover_big') or a.get('cover_medium', ''),
                        'release_date': a.get('release_date', ''),
                        'total_tracks': a.get('nb_tracks', 0),
                    })
                if not data.get('next'):
                    break
                index += len(items)
                time.sleep(0.3)

            logger.info(f"Retrieved {len(albums)} favorite albums from Deezer")
            return albums
        except Exception as e:
            logger.error(f"Error fetching Deezer favorite albums: {e}")
            return []

    # ==================== Stub Methods (match iTunesClient interface) ====================

    def get_user_playlists(self) -> List[Playlist]:
        """Not supported — Deezer playlists require auth"""
        return []

    def get_user_playlists_metadata_only(self) -> List[Playlist]:
        """Not supported"""
        return []

    def get_saved_tracks_count(self) -> int:
        """Not supported"""
        return 0

    def get_saved_tracks(self) -> List[Track]:
        """Not supported"""
        return []

    def get_playlist_by_id(self, playlist_id: str) -> Optional[Playlist]:
        """Not supported"""
        return None

    def get_user_info(self) -> Optional[Dict[str, Any]]:
        """Not supported — requires auth"""
        return None

    # ==================== Existing Enrichment Methods ====================
    # These methods are used by deezer_worker.py and web_server.py enrichment endpoints.
    # They have different signatures from the metadata-source methods above.

    @rate_limited
    def search_artist(self, artist_name: str) -> Optional[Dict[str, Any]]:
        """
        Search for an artist by name (enrichment interface).

        Args:
            artist_name: Name of the artist to search for

        Returns:
            Artist dict from Deezer or None if not found
        """
        try:
            response = self.session.get(
                f"{self.BASE_URL}/search/artist",
                params={'q': artist_name, 'strict': 'on'},
                timeout=10
            )
            response.raise_for_status()

            data = response.json()
            if 'error' in data:
                logger.error(f"Deezer API error searching artist '{artist_name}': {data['error']}")
                return None

            results = data.get('data', [])
            if results and len(results) > 0:
                result = results[0]
                # Cache the artist entity
                try:
                    cache = get_metadata_cache()
                    cache.store_entity('deezer', 'artist', str(result.get('id', '')), result)
                except Exception as e:
                    logger.debug("cache store_entity artist search: %s", e)
                logger.debug(f"Found artist for query: {artist_name}")
                return result

            logger.debug(f"No artist found for query: {artist_name}")
            return None

        except Exception as e:
            logger.error(f"Error searching for artist '{artist_name}': {e}")
            return None

    @staticmethod
    def _fold_title(text: str) -> str:
        """Lowercase, drop accents and punctuation, for exact-title compare."""
        import unicodedata
        text = unicodedata.normalize("NFKD", str(text or ""))
        text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
        text = re.sub("['\u2019\u2018`]", "", text)
        return re.sub(r"[\W_]+", " ", text).strip()

    def _pick_album_by_title(self, results: List[Dict[str, Any]], artist_name: str,
                             album_title: str) -> Optional[Dict[str, Any]]:
        """Pick the result whose title is exactly ``album_title`` (folded).

        With an artist, the exact-title result by that artist wins. With no
        artist the title alone decides. For "Various Artists" the exact-title
        result credited to Various Artists wins, else a lone exact title. None
        otherwise, so the caller falls back to its older behavior.
        """
        wanted = self._fold_title(album_title)
        if not wanted:
            return None
        exact = [r for r in results if self._fold_title(r.get('title', '')) == wanted]
        if not exact:
            return None

        def credit(r):
            return str((r.get('artist') or {}).get('name') or '')

        artist = (artist_name or '').strip()
        if not artist:
            return exact[0]
        if self._fold_title(artist) in ('various artists', 'various', 'va'):
            for r in exact:
                if self._fold_title(credit(r)) == 'various artists':
                    return r
            # no VA credit: a lone exact title is the album (a soundtrack deezer
            # credits to its composer). several means a generic title like
            # "Greatest Hits" where any one would be a guess, so fall back
            return exact[0] if len(exact) == 1 else None
        for r in exact:
            if artist_name_matches(artist, credit(r)):
                return r
        return None

    @rate_limited
    def _album_search_request(self, query: str, limit: Optional[int] = None):
        params = {'q': query}
        if limit:
            params['limit'] = limit
        response = self.session.get(f"{self.BASE_URL}/search/album", params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        if 'error' in data:
            logger.error(f"Deezer API error searching album '{query}': {data['error']}")
            return None
        return data.get('data', []) or []

    def search_album(self, artist_name: str, album_title: str,
                     pick: Optional[Callable[[List[Dict[str, Any]]], Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Search for an album by artist name and album title (enrichment interface).

        A plain "{artist} {album}" query lets other albums by the same artist
        (or, for "Various Artists", other compilations) outrank the one asked
        for, so taking results[0] picked the wrong album. The title goes in
        album:"..." with 50 results and the exact-title album is chosen; the
        plain query stays as the fallback when nothing matches exactly.

        Args:
            artist_name: Name of the artist (may be empty)
            album_title: Title of the album (may be empty)
            pick: chooses among the answers, None when it wants none of them.
                Without it the plain query's first one is as good as any

        Returns:
            Album dict from Deezer or None if not found
        """
        try:
            result = None
            if album_title and album_title.strip():
                try:
                    results = self._album_search_request(
                        self._build_advanced_query(album=album_title), limit=50) or []
                    result = pick(results) if pick else self._pick_album_by_title(results, artist_name, album_title)
                except Exception as e:
                    logger.debug("album:\"title\" search failed, using plain query: %s", e)

            if result is None:
                query = f"{artist_name} {album_title}"
                results = self._album_search_request(query) or []
                result = pick(results) if pick else next(iter(results), None)

            if result:
                try:
                    cache = get_metadata_cache()
                    cache.store_entity('deezer', 'album', str(result.get('id', '')), result)
                except Exception as e:
                    logger.debug("cache store_entity album search: %s", e)
                logger.debug(f"Found album for query: {artist_name} - {album_title}")
                return result

            logger.debug(f"No album found for query: {artist_name} - {album_title}")
            return None

        except Exception as e:
            logger.error(f"Error searching for album '{artist_name} - {album_title}': {e}")
            return None

    def tracks_by_isrc(self, code: str) -> List[Dict[str, Any]]:
        """the song Deezer has under an isrc, as its own record"""
        song = self.get_track_raw(f"isrc:{code}") if code else None
        return [song] if song and song.get('id') else []

    def search_track(self, artist_name: str, track_title: str,
                     pick: Optional[Callable[[List[Dict[str, Any]]], Any]] = None) -> Optional[Dict[str, Any]]:
        """
        Search for a track by artist name and track title (enrichment interface).

        deezer's artist:"X" filter came back empty for every query (#1295), so
        the artist rides as plain words next to track:"Y" and we check the
        artist ourselves. a plain artist term only ranks, it doesn't filter, and
        karaoke / piano covers rank above the real song, so results[0] isn't
        safe. we take the first result by the artist we asked for, or nothing.

        Args:
            artist_name: Name of the artist
            track_title: Title of the track
            pick: chooses among the answers itself, None when it wants none

        Returns:
            Track dict from Deezer or None if not found
        """
        def choose(results):
            return pick(results) if pick else self._pick_track_by_artist(results, artist_name, track_title)

        try:
            query = self._build_advanced_query(track=track_title, artist=artist_name)
            result = choose(self._search_track_raw(query))

            # the exact-title phrase can miss a title deezer spells a bit
            # differently, so one plain search before calling it not found
            if result is None:
                fallback = ' '.join(p for p in (artist_name, track_title) if p)
                if fallback and fallback != query:
                    result = choose(self._search_track_raw(fallback))

            if result is not None:
                # Cache the track entity
                try:
                    cache = get_metadata_cache()
                    cache.store_entity('deezer', 'track', str(result.get('id', '')), result)
                except Exception as e:
                    logger.debug("cache store_entity track search: %s", e)
                logger.debug(f"Found track for query: {artist_name} - {track_title}")
                return result

            logger.debug(f"No track found for query: {artist_name} - {track_title}")
            return None

        except Exception as e:
            logger.error(f"Error searching for track '{artist_name} - {track_title}': {e}")
            return None

    def get_album_tracks_raw(self, album_id) -> List[Dict[str, Any]]:
        """Raw track dicts of one Deezer album (``/album/{id}/tracks``).

        The album's own tracklist holds songs that Deezer's search index leaves
        out, and it needs no artist to find them. Reads and writes the same
        ``album_tracks`` cache entry the playlist track-position pass uses, so
        the worker fetches an album once, not once per track. [] on failure."""
        aid = str(album_id)
        cache = None
        try:
            cache = get_metadata_cache()
            cached = cache.get_entity('deezer', 'album_tracks', aid)
            if cached and cached.get('data'):
                return list(cached['data'])
        except Exception as e:   # noqa: BLE001 - the cache is best-effort
            logger.debug("album_tracks cache read failed for %s: %s", aid, e)

        try:
            items = self._fetch_album_tracks(aid)
        except Exception as e:
            logger.debug("album tracklist %s failed: %s", aid, e)
            _note_failure(f"album/{aid}/tracks", str(e))
            return []
        if items and cache is not None:
            try:
                cache.store_entity('deezer', 'album_tracks', aid, {'data': items})
            except Exception as e:   # noqa: BLE001
                logger.debug("album_tracks cache store failed for %s: %s", aid, e)
        return items

    @rate_limited
    def _fetch_album_tracks(self, album_id: str) -> List[Dict[str, Any]]:
        data = self._api_get(f'album/{album_id}/tracks', {'limit': 500}, use_token=False)
        items = data.get('data') if isinstance(data, dict) else None
        return list(items or [])

    @rate_limited
    def _search_track_raw(self, query: str) -> List[Dict[str, Any]]:
        """one /search call, raw result dicts. its own rate slot so the
        fallback in search_track pays for its request too"""
        if not query:
            return []
        response = self.session.get(
            f"{self.BASE_URL}/search",
            params={'q': query},
            timeout=10
        )
        response.raise_for_status()

        data = response.json()
        if 'error' in data:
            logger.error(f"Deezer API error searching track '{query}': {data['error']}")
            return []
        return data.get('data') or []

    @staticmethod
    def _pick_track_by_artist(results: List[Dict[str, Any]], artist_name: str,
                              track_title: str = '') -> Optional[Dict[str, Any]]:
        """the best result by the artist we asked for. deezer only gives the
        primary artist, so a collab credit ("daft punk & pharrell") matches on
        any of its names. no artist asked for means the top result, like before.

        deezer lists every release of a song under the same artist, so the
        first hit by the artist is often a live cut or a reprise (#1565). with
        a title, the exact title wins, then the same song with harmless extras
        ("feat. X", "Remastered"). when every hit by the artist is a different
        version (live, remix, reprise, ...) the request didn't name, nothing
        comes back, so the caller can try its next search instead."""
        if not results:
            return None
        if not artist_name:
            return results[0]
        wanted = [artist_name] + split_artist_credit(artist_name)
        by_artist = [r for r in results
                     if any(artist_name_matches(name, (r.get('artist') or {}).get('name') or '')
                            for name in wanted)]
        if not by_artist:
            return None
        if not track_title:
            return by_artist[0]
        ranked = sorted(enumerate(by_artist),
                        key=lambda p: (_title_rank(track_title, p[1].get('title') or ''), p[0]))
        best = ranked[0][1]
        if _title_rank(track_title, best.get('title') or '') == _OTHER_VERSION:
            return None
        return best

    @rate_limited
    def get_album_raw(self, album_id: int) -> Optional[Dict[str, Any]]:
        """
        Get full album details by ID — raw Deezer format (enrichment interface).
        Used by deezer_worker.py for label/genre/explicit enrichment.
        Checks metadata cache first to avoid redundant API calls.

        Args:
            album_id: Deezer album ID

        Returns:
            Full album dict with label, genres, explicit flag or None
        """
        # Check cache first — get_album_raw is called on every enrichment cycle
        if not _deezer_id_is_usable(f'album/{album_id}'):   # #2066: only Deezer's own ids
            return None
        try:
            cache = get_metadata_cache()
            cached = cache.get_entity('deezer', 'album', str(album_id))
            if cached and cached.get('label'):
                # Cache hit with full details (has label = was a get_album response, not just search)
                logger.debug(f"Cache hit for album {album_id}")
                return cached
        except Exception as e:
            logger.debug("cache get_entity album: %s", e)

        try:
            response = self.session.get(
                f"{self.BASE_URL}/album/{album_id}",
                timeout=10
            )
            response.raise_for_status()

            data = response.json()
            if 'error' in data:
                logger.error(f"Deezer API error getting album {album_id}: {data['error']}")
                if (data['error'] or {}).get('type') != 'DataException':
                    _note_failure(f"album/{album_id}", str(data['error']))
                return None

            # Cache the full album (includes genres, label, explicit)
            try:
                cache = get_metadata_cache()
                cache.store_entity('deezer', 'album', str(album_id), data)
            except Exception as e:
                logger.debug("cache store_entity album full: %s", e)
            logger.debug(f"Got full album details for ID: {album_id}")
            return data

        except Exception as e:
            logger.error(f"Error getting album {album_id}: {e}")
            _note_failure(f"album/{album_id}", str(e))
            return None

    @rate_limited
    def get_track_raw(self, track_id: int) -> Optional[Dict[str, Any]]:
        """
        Get full track details by ID — raw Deezer format (enrichment interface, includes BPM).
        Used by deezer_worker.py for BPM enrichment.
        Checks metadata cache first to avoid redundant API calls.

        Args:
            track_id: Deezer track ID

        Returns:
            Full track dict with BPM or None
        """
        # Check cache first
        if not _deezer_id_is_usable(f'track/{track_id}'):   # #2066: only Deezer's own ids
            return None
        try:
            cache = get_metadata_cache()
            cached = cache.get_entity('deezer', 'track', str(track_id))
            if cached and cached.get('bpm'):
                logger.debug(f"Cache hit for track {track_id}")
                return cached
        except Exception as e:
            logger.debug("cache get_entity track: %s", e)

        try:
            response = self.session.get(
                f"{self.BASE_URL}/track/{track_id}",
                timeout=10
            )
            response.raise_for_status()

            data = response.json()
            if 'error' in data:
                # 800 is "no data": an answer, and an everyday one for an isrc
                nothing = isinstance(data['error'], dict) and data['error'].get('code') == 800
                (logger.debug if nothing else logger.error)(f"Deezer API error getting track {track_id}: {data['error']}")
                if not nothing:
                    _note_failure(f"track/{track_id}", str(data['error']))
                return None

            # Cache the full track (includes BPM, ISRC, etc.)
            try:
                cache = get_metadata_cache()
                cache.store_entity('deezer', 'track', str(data.get('id') or track_id), data)
            except Exception as e:
                logger.debug("cache store_entity track full: %s", e)
            logger.debug(f"Got full track details for ID: {track_id}")
            return data

        except Exception as e:
            logger.error(f"Error getting track {track_id}: {e}")
            _note_failure(f"track/{track_id}", str(e))
            return None

    def get_track_preview_url(self, track_id) -> Optional[str]:
        """the track's 30s preview url, fresh from /track/{id}.

        never from the metadata cache: preview urls are signed and expire,
        so a cached one plays nothing. None when deezer has no preview."""
        info = self.get_track_preview(track_id)
        return info['url'] if info else None

    @rate_limited
    def get_track_preview(self, track_id) -> Optional[Dict[str, Any]]:
        """the track's fresh preview url and whether deezer marks the song
        explicit ({'url', 'explicit'}), from one /track/{id}; None when deezer
        has no preview"""
        if not _deezer_id_is_usable(f'track/{track_id}'):   # #2066: only Deezer's own ids
            return None
        try:
            response = self.session.get(f"{self.BASE_URL}/track/{track_id}", timeout=10)
            response.raise_for_status()
            data = response.json()
            if 'error' in data:
                logger.warning(f"Deezer API error getting preview for track {track_id}: {data['error']}")
                return None
            if not data.get('preview'):
                return None
            from core.streaming.deezer_preview import deezer_says_explicit
            return {'url': data['preview'], 'explicit': deezer_says_explicit(data)}
        except Exception as e:
            logger.error(f"Error getting preview for track {track_id}: {e}")
            return None

    def _playlist_page(self, playlist_id: str, index: int) -> Dict[str, Any]:
        """one more page of a playlist's songs. a used up quota clears in a few
        seconds, so that's waited out and asked again"""
        from core.deezer_throttle import is_quota_error, note_quota_exceeded, wait_for_slot
        page: Dict[str, Any] = {}
        for _ in range(3):
            wait_for_slot()
            response = self.session.get(
                f"{self.BASE_URL}/playlist/{playlist_id}/tracks",
                params={'index': index, 'limit': 400},
                timeout=15
            )
            response.raise_for_status()
            page = response.json()
            if not is_quota_error(page):
                break
            note_quota_exceeded()
        return page

    @rate_limited
    def get_playlist(self, playlist_id, progress_cb=None) -> Optional[Dict[str, Any]]:
        """
        Get a playlist with all its tracks by ID.

        Fetches playlist metadata and tracks, paginating if the playlist
        contains more tracks than a single response returns (400 per page).

        Args:
            playlist_id: Deezer playlist ID (string or int)

        Returns:
            Dict with id, name, description, track_count, image_url, owner,
            and tracks list, or None on error
        """
        if not _deezer_id_is_usable(f'playlist/{playlist_id}'):   # #2066: only Deezer's own ids
            return None
        try:
            playlist_id = str(playlist_id)

            response = self.session.get(
                f"{self.BASE_URL}/playlist/{playlist_id}",
                timeout=15
            )
            response.raise_for_status()

            data = response.json()
            if 'error' in data:
                error = data['error'] if isinstance(data['error'], dict) else {}
                if error.get('code') == 800:  # "no data"
                    source_state.note(source_state.HIDDEN)
                elif error.get('type') == 'OAuthException':
                    source_state.note(source_state.PRIVATE)
                logger.error(f"Deezer API error getting playlist {playlist_id}: {data['error']}")
                return None

            total_tracks = data.get('nb_tracks', 0)
            raw_tracks = data.get('tracks', {}).get('data', [])
            incomplete = False

            # Paginate if we didn't get all tracks
            while len(raw_tracks) < total_tracks:
                index = len(raw_tracks)
                logger.debug(f"Paginating playlist {playlist_id} tracks at index {index}")
                page_data = self._playlist_page(playlist_id, index)
                if 'error' in page_data:
                    logger.warning(f"Error paginating playlist tracks at index {index}: {page_data['error']}")
                    incomplete = True
                    break

                page_tracks = page_data.get('data', [])
                if not page_tracks:
                    break

                raw_tracks.extend(page_tracks)

            # Real album track positions — playlist tracks don't carry track_position,
            # so numbering by playlist index would poison the downloaded file's tag.
            album_ids = {str(t.get('album', {}).get('id')) for t in raw_tracks if t.get('album', {}).get('id')}
            try:
                from core.metadata.cache import get_metadata_cache
                _cache = get_metadata_cache()
            except Exception:
                _cache = None
            # Narrate this pass. It is ~1 rate-limited request per unique album
            # — around 1,000 of them on a 1500-track playlist, so minutes of
            # apparent silence while the button just says "Loading...". The
            # resolver has always accepted a progress_cb; this path simply
            # never passed one, so the ARL playlists narrated and the
            # paste-a-link ones did not. Best-effort by construction: a
            # callback that throws is swallowed inside the resolver.
            def _say(done, total):
                if progress_cb:
                    progress_cb(done, total, 'track numbers')

            if progress_cb:
                _say(0, len(album_ids))
            track_positions = resolve_album_track_positions(
                self.session, self.BASE_URL, album_ids, _cache,
                progress_cb=_say if progress_cb else None)

            # Normalize tracks
            tracks: List[Dict[str, Any]] = []
            for i, t in enumerate(raw_tracks, start=1):
                artist_name = t.get('artist', {}).get('name', 'Unknown Artist')
                # Some tracks list multiple artists separated by commas or slashes
                tracks.append({
                    'id': str(t.get('id', '')),
                    'name': t.get('title', ''),
                    'artists': [artist_name],
                    'album': t.get('album', {}).get('title', ''),
                    'album_cover_url': (
                        t.get('album', {}).get('cover_xl')
                        or t.get('album', {}).get('cover_big')
                        or t.get('album', {}).get('cover_medium')
                        or t.get('album', {}).get('cover_small')
                        or ''
                    ),
                    'duration_ms': t.get('duration', 0) * 1000,
                    # REAL album position; the playlist index is a last resort only.
                    'track_number': track_positions.get(str(t.get('id'))) or i,
                })

            result = {
                'id': str(data.get('id', '')),
                'name': data.get('title', ''),
                'description': data.get('description', ''),
                'track_count': total_tracks,
                'image_url': data.get('picture_xl') or data.get('picture_big') or data.get('picture_medium', ''),
                'owner': data.get('creator', {}).get('name', ''),
                'tracks': tracks,
                # deezer refused a page (its quota, mostly). an empty page isn't
                # that: its count includes songs it won't list
                'incomplete': incomplete,
            }

            logger.info(f"Fetched playlist '{result['name']}' with {len(tracks)} tracks")
            return result

        except Exception as e:
            source_state.note_status(http_error_status(e))
            logger.error(f"Error getting playlist {playlist_id}: {e}")
            return None

    @staticmethod
    def parse_playlist_url(url: str) -> Optional[str]:
        """
        Extract a Deezer playlist ID from a URL or raw numeric string.

        Supported formats:
            https://www.deezer.com/playlist/1234567890
            https://www.deezer.com/en/playlist/1234567890
            https://www.deezer.com/en-us/playlist/1234567890
            https://deezer.com/playlist/1234567890
            www.deezer.com/playlist/1234567890      (no scheme — as pasted)
            deezer.com/playlist/1234567890
            1234567890

        NOT handled here, on purpose: the share links Deezer's own "Share →
        Copy link" button produces (``link.deezer.com/s/…``,
        ``deezer.page.link/…``). Those carry no id at all — the id only exists
        after following a redirect, which is a network call and does not belong
        in a pure parser. ``is_share_url`` recognises them so callers can
        resolve or explain, instead of the user being told their perfectly
        valid link is "invalid".

        Args:
            url: Deezer playlist URL or numeric ID

        Returns:
            Playlist ID as a string, or None if the input is invalid
        """
        if not url or not isinstance(url, str):
            return None

        url = url.strip()

        # Raw numeric ID
        if url.isdigit():
            return url

        # Optional scheme (people paste "deezer.com/..." without it), optional
        # www, optional locale — which can carry a region, e.g. /en-us/.
        match = re.match(
            r'(?:https?://)?(?:www\.)?deezer\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?playlist/(\d+)',
            url,
            re.IGNORECASE,
        )
        if match:
            return match.group(1)

        return None

    @staticmethod
    def is_share_url(url: str) -> bool:
        """True for a Deezer share link, which hides its playlist id behind a
        redirect (``link.deezer.com/s/…``, ``deezer.page.link/…``).

        These are what the Share button in Deezer's apps actually copies, so
        they are the FIRST thing a user pastes — and rejecting them with
        "Expected format: deezer.com/playlist/{id}" tells someone their own
        app's share link is malformed."""
        if not url or not isinstance(url, str):
            return False
        return bool(re.match(
            r'(?:https?://)?(?:link\.deezer\.com/|deezer\.page\.link/)',
            url.strip(), re.IGNORECASE))

    @staticmethod
    def resolve_playlist_url(url: str, timeout: int = 10) -> Optional[str]:
        """Playlist id from any Deezer URL, following a share-link redirect.

        Pure parsing first; only a recognised share link costs a network call.
        Returns None if it cannot be resolved — the caller decides what to say.
        """
        direct = DeezerClient.parse_playlist_url(url)
        if direct:
            return direct
        if not DeezerClient.is_share_url(url):
            return None
        target = (url or '').strip()
        if not target.lower().startswith('http'):
            target = f'https://{target}'
        try:
            import requests

            resp = requests.head(target, allow_redirects=True, timeout=timeout)
            final = resp.url or ''
        except Exception as e:
            logger.debug(f"Deezer share-link resolve failed for {target}: {e}")
            return None
        return DeezerClient.parse_playlist_url(final)
