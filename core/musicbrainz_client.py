import os
import math
import re
import requests
import time
import threading
from contextlib import nullcontext
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Dict, List, Optional, Any


def artist_credit_list(entity: Any) -> Optional[List[Dict[str, str]]]:
    """A recording's or release's ``artist-credit`` as ``[{"id", "name"}]``,
    in order, each the name as credited. None when there is none."""
    if not isinstance(entity, dict):
        return None
    out: List[Dict[str, str]] = []
    for credit in entity.get('artist-credit') or []:
        if not isinstance(credit, dict):
            continue
        artist = credit.get('artist') if isinstance(credit.get('artist'), dict) else {}
        name = str(credit.get('name') or artist.get('name') or '').strip()
        if name and artist.get('id'):
            out.append({'id': str(artist['id']), 'name': name})
    return out or None
from urllib.parse import urljoin, urlsplit, urlunsplit
from core.http_error_status import http_error_status
from core.outage import get as outage_breaker, guard_session, is_paused_error
from utils.logging_config import get_logger

_UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')

logger = get_logger("musicbrainz_client")

# Lucene query-syntax characters that must be backslash-escaped when a
# user-supplied value is interpolated into a query (e.g. artist names like
# "Sunn O)))", "Anthony Green (Saosin)", "Therapy?", "!!!"). Without this an
# unbalanced paren or a stray ?/* either breaks the field group (returning
# unrelated results) or yields zero hits.
_LUCENE_SPECIAL = set('+-&|!(){}[]^"~*?:\\/')


def _escape_lucene(text: str) -> str:
    """Backslash-escape Lucene special characters in a user-supplied term."""
    return ''.join('\\' + ch if ch in _LUCENE_SPECIAL else ch for ch in text)


# ISRC (International Standard Recording Code): 2-letter country + 3-char
# registrant + 2-digit year + 5-digit designation = 12 alphanumeric characters,
# conventionally written upper-case (sometimes with hyphens, which we strip).
_ISRC_RE = re.compile(r'^[A-Z0-9]{12}$')


# Global rate limiting variables
_last_api_call_time = 0
_api_call_lock = threading.Lock()
_server_rate_states = {}
_adaptive_inflight = threading.BoundedSemaphore(8)
# The pools that finish a download a person is waiting for. Their requests
# take the next slot before any background job's: one song needs several
# lookups, and behind six background callers each of them took up to two
# minutes while finished downloads queued for their import.
_FIRST_IN_LINE_THREADS = ('PostProcessWorker', 'ImportSingleWorker', 'AlbumBundleWorker')
# ...and a background request that waited this long takes its turn anyway
_BACKGROUND_MAX_WAIT = 20.0
_BACKGROUND_RECHECK = 0.1
_first_in_line_waiting = 0
MIN_API_INTERVAL = 1.05  # MusicBrainz allows about 1 req/sec per egress IP.
ADAPTIVE_START_RPS = 10.0
ADAPTIVE_MIN_RPS = 0.5
ADAPTIVE_GROWTH_WINDOW = 10.0
MAX_REDIRECTS = 3
# the entities MusicBrainz merges, and so redirects a lookup by MBID for
_MERGEABLE_ENTITIES = frozenset({
    'artist', 'recording', 'release', 'release-group', 'work', 'label',
    'area', 'place', 'event', 'series', 'instrument', 'genre', 'url',
})


def _same_entity_redirect(api_root: str, asked_path: str, target_path: str) -> bool:
    """True when both paths are ``<api root>/<entity>/<id>`` for one entity kind."""
    root = api_root.rstrip('/') + '/'
    if not asked_path.startswith(root) or not target_path.startswith(root):
        return False
    asked = asked_path[len(root):].split('/')
    target = target_path[len(root):].split('/')
    return (len(asked) == 2 and len(target) == 2 and all(asked) and all(target)
            and asked[0] == target[0] and asked[0] in _MERGEABLE_ENTITIES)
DEFAULT_READ_TIMEOUT = 30.0
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_MAX_RETRIES = 2
TRANSIENT_STATUS_CODES = {429, 503, 504}

# Keys a genuine search/browse payload carries. Used to tell a real (if empty)
# result apart from the 200-status "server busy" body below — see
# `_looks_like_busy_body`.
_MB_COLLECTION_KEYS = frozenset({'artists', 'releases', 'recordings', 'release-groups', 'labels'})


class MusicBrainzBusyError(RuntimeError):
    """MusicBrainz answered 200 OK with an overload message instead of data.

    Under load MusicBrainz sometimes reports `{"error": "The MusicBrainz web
    server is currently busy. Please try again later."}` at HTTP 200 rather
    than a 503 — `raise_for_status()` never fires, so every caller's
    `data.get('recordings', [])` (etc.) silently returns `[]`, indistinguishable
    from a genuine "no results". `_is_transient_musicbrainz_error` recognises
    this type so it is retried/backed-off exactly like a real 503.
    """


def _looks_like_busy_body(data: Any) -> bool:
    """True when a parsed JSON body is MusicBrainz's 200-status busy message.

    An `error` key with none of the collection keys a real search/browse
    response carries — a legitimate empty result (e.g. `{"recordings": []}`)
    has no `error` key at all, so it is never mistaken for this. The message
    must also actually say the server is busy/to retry: MusicBrainz's `error`
    key is also how it reports genuine 200-status validation failures (e.g. a
    malformed Lucene query), and those are not transient — retrying one just
    repeats the same 200 three times before giving up on a request that was
    never going to succeed.
    """
    if not (isinstance(data, dict) and 'error' in data
            and not _MB_COLLECTION_KEYS.intersection(data.keys())):
        return False
    message = str(data.get('error') or '').lower()
    return 'busy' in message or 'try again' in message


def _config_setting(env_name: str, config_key: str) -> Any:
    value = os.environ.get(env_name)
    if value is not None:
        return value
    try:
        from core.settings import config_manager
        return config_manager.get(config_key, None)
    except Exception:
        return None


def _float_setting(env_name: str, config_key: str, default: float) -> float:
    value = _config_setting(env_name, config_key)
    try:
        if value is None or value == '':
            return default
        return max(0.1, float(value))
    except (TypeError, ValueError):
        return default


def _int_setting(env_name: str, config_key: str, default: int) -> int:
    value = _config_setting(env_name, config_key)
    try:
        if value is None or value == '':
            return default
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _is_transient_musicbrainz_error(exc: Exception) -> bool:
    # a paused musicbrainz fails at once. retrying it is the wait the pause saves
    if is_paused_error(exc):
        return False
    if isinstance(exc, MusicBrainzBusyError):
        return True
    if isinstance(exc, (requests.exceptions.ReadTimeout, requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
        return True
    status_code = http_error_status(exc)
    # An HTTP response is authoritative. Searching the exception text below
    # can mistake 429/503 inside a release ID in the URL for the HTTP status.
    if status_code is not None:
        return status_code in TRANSIENT_STATUS_CODES
    message = str(exc).lower()
    return 'rate limit' in message or 'read timed out' in message or '503' in message or '429' in message

def _server_settings():
    """Resolve current settings; environment overrides persisted configuration."""
    return validate_server_settings(
        _config_setting('SOULSYNC_MUSICBRAINZ_BASE_URL', 'musicbrainz.base_url'),
        _config_setting('SOULSYNC_MUSICBRAINZ_REQUEST_INTERVAL', 'musicbrainz.request_interval'))


def _rate_state(base_url):
    return _server_rate_states.setdefault(base_url, {
        'rate': ADAPTIVE_START_RPS,
        'cooldown_until': 0.0,
        'successes': 0,
        'window_started': time.monotonic(),
        'latencies': [],
        'best_p95': None,
    })


def _retry_after_seconds(response):
    """Parse either HTTP Retry-After form; malformed values use normal backoff."""
    value = getattr(response, 'headers', {}).get('Retry-After') if response is not None else None
    if not value:
        return None
    try:
        if value.isdecimal():
            return float(value)
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, OverflowError):
        return None


def _server_wide_retry_after(response):
    """The seconds MusicBrainz asks for when it is busy for everybody, else
    None. ``X-RateLimit-Who`` names who went over: "global" is the whole
    server and "search-shed" its search index dropping load. Neither says
    anything about this client's own pace, and a third of all requests (half
    of the searches) can get one."""
    if http_error_status(requests.HTTPError(response=response)) != 503:
        return None
    who = response.headers.get('X-RateLimit-Who') or response.headers.get('X-RateLimit-Zone')
    if str(who or '').strip().lower() not in ('global', 'search-shed'):
        return None
    return _retry_after_seconds(response) or None


def _record_musicbrainz_result(base_url, interval, *, success=False, retry_delay=0, latency=None):
    """Share server cooldown and adaptive pacing across client instances."""
    with _api_call_lock:
        state = _rate_state(base_url)
        now = time.monotonic()
        if retry_delay:
            state['cooldown_until'] = max(state['cooldown_until'], now + retry_delay)
            if interval == 0:
                state['rate'] = max(ADAPTIVE_MIN_RPS, state['rate'] / 2)
                state['successes'] = 0
                state['window_started'] = now
                state['latencies'].clear()
            return
        if not success or interval != 0:
            return
        state['successes'] += 1
        if latency is not None:
            state['latencies'].append(latency)
        elapsed = now - state['window_started']
        if elapsed >= ADAPTIVE_GROWTH_WINDOW:
            latencies = sorted(state['latencies'])
            if latencies:
                p95 = latencies[int((len(latencies) - 1) * 0.95)]
                best = state['best_p95']
                state['best_p95'] = min(best, p95) if best is not None else p95
            else:
                p95 = 0
            # Response times can climb before the server begins returning 503s.
            if len(latencies) >= 20 and p95 > max(0.25, (state['best_p95'] or 0) * 3):
                state['rate'] = max(ADAPTIVE_MIN_RPS, state['rate'] * 0.7)
            elif state['successes'] >= max(20, state['rate'] * elapsed * 0.8):
                # Grow only when callers have kept up with the target rate.
                state['rate'] *= 1.15
            state['successes'] = 0
            state['window_started'] = now
            state['latencies'].clear()


def validate_server_settings(raw, raw_interval):
    """Normalize and validate a server URL and interval without network access."""
    try:
        parsed = urlsplit(str(raw or MusicBrainzClient.BASE_URL).strip())
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment
                or any(c.isspace() for c in str(raw or ''))):
            raise ValueError('expected HTTP(S) URL without credentials, query or fragment')
        _port = parsed.port  # Validate malformed/out-of-range ports, including IPv6 URLs.
        path = parsed.path.rstrip('/')
        if not path.endswith('/ws/2'):
            path += '/ws/2'
        url = urlunsplit((parsed.scheme, parsed.netloc, path, '', ''))
    except ValueError as exc:
        raise ValueError('Invalid musicbrainz.base_url / SOULSYNC_MUSICBRAINZ_BASE_URL') from exc
    try:
        interval = MIN_API_INTERVAL if raw_interval in (None, '') else float(raw_interval)
        if isinstance(raw_interval, bool) or not math.isfinite(interval) or interval < 0:
            raise ValueError('expected finite nonnegative seconds')
    except (ValueError, TypeError) as exc:
        raise ValueError('Invalid musicbrainz.request_interval / SOULSYNC_MUSICBRAINZ_REQUEST_INTERVAL') from exc
    if is_public_musicbrainz_server(url):
        interval = max(MIN_API_INTERVAL, interval)
    return url, interval


def is_public_musicbrainz_server(base_url):
    hostname = (urlsplit(base_url).hostname or '').lower().rstrip('.')
    return hostname == 'musicbrainz.org' or hostname.endswith('.musicbrainz.org')


def _wait_for_musicbrainz_slot(interval: float = MIN_API_INTERVAL, base_url: str = '') -> None:
    global _last_api_call_time, _first_in_line_waiting

    first = threading.current_thread().name.startswith(_FIRST_IN_LINE_THREADS)
    arrived = time.monotonic()
    if first:
        with _api_call_lock:
            _first_in_line_waiting += 1
    try:
        while True:
            with _api_call_lock:
                current_time = time.monotonic()
                state = _rate_state(base_url)
                effective_interval = 1 / state['rate'] if interval == 0 else interval
                ready_at = max(_last_api_call_time + effective_interval, state['cooldown_until'])
                my_turn = (first or not _first_in_line_waiting
                           or current_time - arrived >= _BACKGROUND_MAX_WAIT)
                if ready_at <= current_time and my_turn:
                    _last_api_call_time = current_time
                    break
                sleep_time = max(ready_at - current_time, 0 if my_turn else _BACKGROUND_RECHECK)
            # A cooldown may be extended by another caller while we wait.
            time.sleep(sleep_time)
    finally:
        if first:
            with _api_call_lock:
                _first_in_line_waiting -= 1

    from core.api_call_tracker import api_call_tracker
    api_call_tracker.record_call('musicbrainz')

class MusicBrainzClient:
    """Client for interacting with MusicBrainz API"""

    BASE_URL = "https://musicbrainz.org/ws/2"
    # MusicBrainz mandates a meaningful User-Agent with contact info. Falling back
    # to a bare name/version risks IP blocking under load — include the project
    # URL so MB operators have a way to reach us if we misbehave.
    DEFAULT_CONTACT = "https://github.com/Nezreka/SoulSync"

    def __init__(self, app_name: str = "SoulSync", app_version: str = "1.0", contact_email: str = ""):
        """
        Initialize MusicBrainz client

        Args:
            app_name: Name of the application
            app_version: Version of the application
            contact_email: Contact email or URL (defaults to project URL when empty)
        """
        self.base_url, self.request_interval = _server_settings()
        contact = contact_email or self.DEFAULT_CONTACT
        self.user_agent = f"{app_name}/{app_version} ( {contact} )"

        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': self.user_agent,
            'Accept': 'application/json'
        })
        guard_session(self.session, 'musicbrainz')

        self.read_timeout = _float_setting('SOULSYNC_MUSICBRAINZ_READ_TIMEOUT', 'musicbrainz.read_timeout', DEFAULT_READ_TIMEOUT)
        self.connect_timeout = _float_setting('SOULSYNC_MUSICBRAINZ_CONNECT_TIMEOUT', 'musicbrainz.connect_timeout', DEFAULT_CONNECT_TIMEOUT)
        self.max_retries = _int_setting('SOULSYNC_MUSICBRAINZ_MAX_RETRIES', 'musicbrainz.max_retries', DEFAULT_MAX_RETRIES)

        logger.info(f"MusicBrainz client initialized with user agent: {self.user_agent}")

    def _get(self, path: str, *, params: Optional[Dict[str, Any]] = None) -> requests.Response:
        """GET a MusicBrainz endpoint with shared pacing and transient retries."""
        # Resolve at request boundaries so every existing client sees UI saves.
        # Keep this pair local: an in-flight retry stays on its original server.
        base_url, interval = _server_settings()
        url = f"{base_url}{path}"
        origin = urlsplit(base_url)
        attempts = self.max_retries + 1
        last_exc: Exception | None = None

        for attempt in range(attempts):
            try:
                request_url = url
                request_params = params
                for redirect_count in range(MAX_REDIRECTS + 1):
                    # a paused musicbrainz fails here, before the queue for a slot
                    outage_breaker('musicbrainz').check()
                    with _adaptive_inflight if interval == 0 else nullcontext():
                        _wait_for_musicbrainz_slot(interval, base_url)
                        started = time.monotonic()
                        response = self.session.get(
                            request_url,
                            params=request_params,
                            timeout=(self.connect_timeout, self.read_timeout),
                            allow_redirects=False,
                        )
                        latency = time.monotonic() - started
                    if not 300 <= response.status_code < 400:
                        break
                    location = response.headers.get('Location', '')
                    target = urljoin(getattr(response, 'url', None) or request_url, location)
                    parsed = urlsplit(target)
                    # A merged MBID redirects to the entity it was merged into:
                    # same server, same kind of entity. That is true of every
                    # kind, not only recordings: a merged release-group was
                    # refused here, so its album failed on every start with
                    # "configure its final base URL" (Nov 13 2026).
                    # Never send mirror requests to another host, a new API
                    # root, or a different kind of entity.
                    if (response.status_code not in (301, 308)
                            or parsed.scheme != origin.scheme
                            or parsed.netloc != origin.netloc
                            or not _same_entity_redirect(
                                origin.path, urlsplit(request_url).path, parsed.path)
                            or redirect_count == MAX_REDIRECTS):
                        raise requests.HTTPError(
                            "MusicBrainz API redirected; configure its final base URL", response=response)
                    if not parsed.query:
                        original_query = urlsplit(getattr(response, 'url', None) or request_url).query
                        if original_query:
                            target = urlunsplit(parsed._replace(query=original_query))
                    response.close()
                    request_url = target
                    request_params = None
                response.raise_for_status()
                # A 200 can still carry MusicBrainz's overload message instead
                # of data (see MusicBrainzBusyError) — catch it here, in one
                # place, before any caller's `data.get(key, [])` turns it into
                # a silent empty result.
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                if _looks_like_busy_body(payload):
                    raise MusicBrainzBusyError(str(payload.get('error')))
                _record_musicbrainz_result(base_url, interval, success=True, latency=latency)
                return response
            except Exception as exc:
                last_exc = exc
                if not _is_transient_musicbrainz_error(exc):
                    raise
                backoff = min(8.0, 2.0 * (2 ** attempt))
                response = getattr(exc, 'response', None)
                backoff = max(backoff, _retry_after_seconds(response) or 0)
                shared_wait = backoff
                asked = _server_wide_retry_after(response) if response is not None else None
                if asked:
                    # do what the server asks: everybody waits that long, and
                    # only a request refused twice waits longer itself. the
                    # doubling backoff held every caller 2-4s per refusal
                    shared_wait, backoff = asked, asked * (attempt + 1)
                _record_musicbrainz_result(base_url, interval, retry_delay=shared_wait)
                if attempt >= self.max_retries:
                    raise
                logger.warning(
                    "MusicBrainz transient request failure; retrying in %.1fs (%s/%s): %s",
                    backoff,
                    attempt + 1,
                    attempts,
                    exc,
                )
                time.sleep(backoff)

        raise last_exc or RuntimeError('MusicBrainz request failed')
    
    def search_artist(self, artist_name: str, limit: int = 10, strict: bool = True,
                      raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """
        Search for artists by name.

        Args:
            artist_name: Name of the artist to search for
            limit: Maximum number of results to return
            strict: When True (default), builds a phrase-match query against
                the `artist` field only — correct for enrichment flows that
                already know the exact name. When False, sends a bare query
                which MusicBrainz matches against the alias, artist, AND
                sortname indexes — the right behavior for user-facing fuzzy
                search (finds "Metallica" from typing "metalica", matches
                aliased names, etc.).
            raise_on_error: Re-raise a transport failure instead of reporting
                it as an empty result. The default is the historical
                fail-soft behaviour, which suits callers that only want a
                best-effort list. It does NOT suit a caller that WRITES the
                answer down: a timeout and "MusicBrainz knows nobody by that
                name" are the same `[]` here, and the alias cache stored the
                second meaning for a month after seeing the first.

        Returns:
            List of artist results with id, name, score, etc. MusicBrainz
            assigns each result a `score` 0-100; the list is pre-sorted
            score-descending by the server.
        """
        try:
            # Escape quotes and backslashes for Lucene query
            safe_name = artist_name.replace('\\', '\\\\').replace('"', '\\"')

            if strict:
                query = f'artist:"{safe_name}"'
            else:
                # Bare query hits alias/artist/sortname indexes — much better
                # recall for user typing. Still Lucene-escaped via the API's
                # query parser.
                query = safe_name

            params = {
                'query': query,
                'fmt': 'json',
                'limit': limit
            }

            response = self._get("/artist", params=params)
            response.raise_for_status()

            data = response.json()
            artists = data.get('artists', [])

            logger.debug(f"Found {len(artists)} artists for query: {artist_name}")
            return artists

        except Exception as e:
            logger.error(f"Error searching for artist '{artist_name}': {e}")
            if raise_on_error:
                raise
            return []
    
    def search_release(self, album_name: str, artist_name: Optional[str] = None,
                       limit: int = 10, strict: bool = True,
                       raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """
        Search for releases (albums) by name.

        Args:
            album_name: Name of the album to search for
            artist_name: Optional artist name to narrow search
            limit: Maximum number of results to return
            strict: When True (default), builds a phrase-match Lucene query
                against the `release` and `artist` fields — correct for
                enrichment flows where exact name+artist are known. When
                False, sends a bare query (album + artist joined) so MB
                hits alias / sortname indexes and folds diacritics,
                dramatically improving recall for user-facing fuzzy
                lookups (e.g. the manual Fix popup).
            raise_on_error: Re-raise a transport failure instead of reporting
                it as an empty result. The default is the historical
                fail-soft behaviour, which suits callers that only want a
                best-effort list. It does NOT suit a caller that WRITES the
                answer down: a timeout and "MusicBrainz knows no such
                release" are the same `[]` here, and a negative cache would
                store the second meaning for a month after seeing the first.

        Returns:
            List of release results
        """
        try:
            if strict:
                # Escape quotes and backslashes for Lucene query
                safe_album = album_name.replace('\\', '\\\\').replace('"', '\\"')
                query = f'release:"{safe_album}"'

                if artist_name:
                    safe_artist = artist_name.replace('\\', '\\\\').replace('"', '\\"')
                    query += f' AND artist:"{safe_artist}"'
            else:
                # Loose title terms (no phrase quotes → diacritic folding and
                # alias/sortname recall, e.g. "Bjork" → "Björk"), but
                # FIELD-SCOPE the artist so it constrains rather than floating
                # as a free fuzzy term that lets unrelated releases whose titles
                # echo the artist name rank first (same root cause as #754).
                query = album_name
                if artist_name and artist_name.strip():
                    query += f' AND artist:({_escape_lucene(artist_name.strip())})'

            params = {
                'query': query,
                'fmt': 'json',
                'limit': limit
            }
            
            response = self._get("/release", params=params)
            response.raise_for_status()
            
            data = response.json()
            releases = data.get('releases', [])
            
            logger.debug(f"Found {len(releases)} releases for query: {album_name}")
            return releases

        except Exception as e:
            logger.error(f"Error searching for release '{album_name}': {e}")
            if raise_on_error:
                raise
            return []

    def search_release_by_barcode(self, barcode: str, limit: int = 5,
                                  raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """
        Search for releases by commercial barcode (UPC / EAN).

        Args:
            barcode: Barcode string (e.g. UPC-A, EAN-13)
            limit: Maximum number of results to return
            raise_on_error: Whether to re-raise transport errors

        Returns:
            List of matching release dictionaries
        """
        clean_barcode = re.sub(r'[^0-9]', '', str(barcode or '')).strip()
        if not clean_barcode:
            return []

        try:
            params = {
                'query': f'barcode:{clean_barcode}',
                'fmt': 'json',
                'limit': limit
            }

            response = self._get("/release", params=params)
            response.raise_for_status()

            data = response.json()
            releases = data.get('releases', [])

            logger.debug(f"Found {len(releases)} releases for barcode: {clean_barcode}")
            return releases

        except Exception as e:
            logger.error(f"Error searching for release by barcode '{barcode}': {e}")
            if raise_on_error:
                raise
            return []
    
    def search_recording(self, track_name: str, artist_name: Optional[str] = None,
                         limit: int = 10, strict: bool = True,
                         raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """
        Search for recordings (tracks) by name.

        Args:
            track_name: Name of the track to search for
            artist_name: Optional artist name to narrow search
            limit: Maximum number of results to return
            strict: When True (default), builds a phrase-match Lucene query
                against the `recording` and `artist` fields — correct for
                enrichment flows where exact name+artist are known. When
                False, sends a bare query (track + artist joined) so MB
                hits alias / sortname indexes and folds diacritics. The
                bare path also avoids the AND-clause that kills recall
                when either side mis-matches (e.g. "Bjork" vs canonical
                "Björk", or a track title with bracketed suffix like
                "(Live)" that strict phrase match rejects).
            raise_on_error: Re-raise a transport failure instead of reporting
                it as an empty result. The default is the historical
                fail-soft behaviour, which suits callers that only want a
                best-effort list. It does NOT suit a caller that WRITES the
                answer down: a timeout and "MusicBrainz knows no such
                recording" are the same `[]` here, and a negative cache would
                store the second meaning for a month after seeing the first.

        Returns:
            List of recording results
        """
        try:
            if strict:
                # Escape quotes and backslashes for Lucene query
                safe_track = track_name.replace('\\', '\\\\').replace('"', '\\"')
                query = f'recording:"{safe_track}"'

                if artist_name:
                    safe_artist = artist_name.replace('\\', '\\\\').replace('"', '\\"')
                    query += f' AND artist:"{safe_artist}"'
            else:
                # Loose track terms (no phrase quotes → tolerant of bracketed
                # suffixes and diacritics, hitting MB's alias/sortname indexes),
                # but FIELD-SCOPE the artist so it actually constrains results.
                # A bare "track artist" blob let the artist float as a free
                # fuzzy term, so covers/karaoke whose TITLES contain the artist
                # name outranked the real recording (#754: "Sweet Child O Mine"
                # / "Guns N Roses" returned only covers). Scoping still folds
                # diacritics — artist:(Bjork) matches "Björk".
                query = track_name
                if artist_name and artist_name.strip():
                    query += f' AND artist:({_escape_lucene(artist_name.strip())})'

            params = {
                'query': query,
                'fmt': 'json',
                'limit': limit
            }

            response = self._get("/recording", params=params)
            response.raise_for_status()
            
            data = response.json()
            recordings = data.get('recordings', [])
            
            logger.debug(f"Found {len(recordings)} recordings for query: {track_name}")
            return recordings

        except Exception as e:
            logger.error(f"Error searching for recording '{track_name}': {e}")
            if raise_on_error:
                raise
            return []

    def search_recording_by_artist_mbid(self, track_name: str, artist_mbid: str,
                                        limit: int = 5,
                                        raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """Search recordings by exact title, pinned to a resolved artist MBID.

        The ``artist``/``artistname``/``creditname`` fields on a /recording
        query reflect the artist CREDIT printed on that specific recording —
        never the artist entity's aliases, and /recording has no alias field
        at all. So `search_recording(strict=True)`'s `artist:"..."` clause
        can never match a romanised or cross-script name against a recording
        credited in the artist's native script (e.g. "Tatsuro Yamashita"
        finds nothing for a recording credited "山下達郎", even though the
        artist entity itself resolves via the alias-aware artist search).
        `arid:<mbid>` queries the artist relationship directly instead of the
        printed credit text, sidestepping that mismatch entirely. Callers are
        expected to have resolved ``artist_mbid`` through an alias-aware path
        (e.g. `search_artist(strict=False)`) first.

        ``raise_on_error`` re-raises a transport failure instead of folding it
        into ``[]`` — same contract as `search_artist`, for callers that
        would otherwise cache the empty list as "no such recording".
        """
        try:
            safe_track = track_name.replace('\\', '\\\\').replace('"', '\\"')
            query = f'arid:{artist_mbid} AND recording:"{safe_track}"'

            params = {
                'query': query,
                'fmt': 'json',
                'limit': limit
            }

            response = self._get("/recording", params=params)
            response.raise_for_status()

            data = response.json()
            recordings = data.get('recordings', [])

            logger.debug(f"Found {len(recordings)} recordings for artist-pinned query: {track_name}")
            return recordings

        except Exception as e:
            logger.error(f"Error searching recordings for artist {artist_mbid}, track '{track_name}': {e}")
            if raise_on_error:
                raise
            return []

    def browse_artist_release_groups(self, artist_mbid: str,
                                     release_types: Optional[List[str]] = None,
                                     limit: int = 100,
                                     offset: int = 0,
                                     raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """Browse release-groups linked to an artist MBID.

        This is the correct MusicBrainz pattern for "give me this artist's
        discography" — text-based `/release?query=...` search would look at
        release TITLES (matching unrelated releases literally titled after
        the artist name), while browse walks the artist→release-group link
        directly.

        Args:
            artist_mbid: Artist's MusicBrainz ID
            release_types: Filter by primary type — any of 'album', 'single',
                'ep', 'compilation', 'soundtrack', 'live', etc. Combined with
                `|` per MB spec, e.g. `['album', 'ep']` → `type=album|ep`.
                None returns all types.
            limit: 1-100 (MB hard cap)
            offset: Pagination offset

        Returns:
            List of release-group dicts. Each has `id`, `title`, `primary-type`,
            `secondary-types`, `first-release-date`, `disambiguation`.
        """
        try:
            params = {'artist': artist_mbid, 'fmt': 'json', 'limit': min(limit, 100), 'offset': offset}
            if release_types:
                params['type'] = '|'.join(release_types)

            response = self._get("/release-group", params=params)
            response.raise_for_status()

            data = response.json()
            rgs = data.get('release-groups', [])
            logger.debug(f"Browsed {len(rgs)} release-groups for artist {artist_mbid}")
            return rgs
        except Exception as e:
            if raise_on_error:
                raise
            logger.error(f"Error browsing release-groups for artist {artist_mbid}: {e}")
            return []

    def browse_release_group_releases(self, release_group_mbid: str,
                                      limit: int = 100,
                                      offset: int = 0) -> List[Dict[str, Any]]:
        """Browse concrete releases that belong to a release-group.

        Release-groups identify the logical album; releases identify the
        actual edition the user may own (country, format, explicit/clean
        disambiguation, bonus tracks, track count). Manual import needs the
        latter so users can choose the matching tracklist.
        """
        try:
            params = {
                'release-group': release_group_mbid,
                'fmt': 'json',
                'limit': min(limit, 100),
                'offset': offset,
                'inc': 'artist-credits+media+labels+release-groups',
            }

            response = self._get("/release", params=params)
            response.raise_for_status()

            data = response.json()
            releases = data.get('releases', [])
            logger.debug(f"Browsed {len(releases)} releases for release-group {release_group_mbid}")
            return releases
        except Exception as e:
            logger.error(f"Error browsing releases for release-group {release_group_mbid}: {e}")
            return []

    def browse_artist_releases(self, artist_mbid: str, limit: int = 100,
                               offset: int = 0) -> Optional[List[Dict[str, Any]]]:
        """Browse an artist's concrete releases with each one's status and
        release group (#2175: a release group's statuses). None on an error,
        so a caller can tell "MusicBrainz didn't answer" from "no releases"."""
        try:
            response = self._get("/release", params={
                'artist': artist_mbid,
                'fmt': 'json',
                'limit': min(limit, 100),
                'offset': offset,
                'inc': 'release-groups',
            })
            response.raise_for_status()
            return response.json().get('releases', [])
        except Exception as e:
            logger.error(f"Error browsing releases for artist {artist_mbid}: {e}")
            return None

    def browse_recording_releases(self, recording_mbid: str, limit: int = 100,
                                  offset: int = 0) -> List[Dict[str, Any]]:
        """Browse the releases one recording is on, with each one's release
        group and credits (#2077).

        A lookup of the recording itself (``inc=releases``) stops at 25, and a
        hit's compilations fill those 25 before its own album appears. The
        browse pages through all of them."""
        try:
            params = {
                'recording': recording_mbid,
                'fmt': 'json',
                'limit': min(limit, 100),
                'offset': offset,
                # media: the format and disc count, to pick a standard edition
                # labels: Other versions shows them (#2978)
                'inc': 'release-groups+artist-credits+media+labels',
            }
            response = self._get("/release", params=params)
            response.raise_for_status()
            return response.json().get('releases', [])
        except Exception as e:
            logger.error(f"Error browsing releases for recording {recording_mbid}: {e}")
            return []

    def search_release_groups_by_artists(self, artist_mbids, first_date: str, last_date: str,
                                         *, limit: int = 100, offset: int = 0) -> Dict[str, Any]:
        """Albums, EPs and singles by any of ``artist_mbids`` first released
        between two days (YYYY-MM-DD), one search for many artists (the music
        release calendar). ``{count, release-groups}``; raises on a failed
        request so a sweep can tell "nothing out" from "couldn't ask"."""
        ids = [str(m).strip().lower() for m in (artist_mbids or []) if _UUID_RE.match(str(m).strip().lower())]
        if not ids:
            return {"count": 0, "release-groups": []}
        query = (f"arid:({' OR '.join(ids)}) AND firstreleasedate:[{first_date} TO {last_date}] "
                 "AND (primarytype:album OR primarytype:ep OR primarytype:single)")
        response = self._get("/release-group", params={
            "query": query, "fmt": "json", "limit": max(1, min(int(limit), 100)), "offset": max(0, int(offset))})
        response.raise_for_status()
        data = response.json() or {}
        return {"count": int(data.get("count") or 0), "release-groups": data.get("release-groups") or []}

    def release_groups_titled(self, artist_mbid: str, titles) -> List[str]:
        """Which of ``titles`` an artist has a release group of, for an artist
        with too many to list. Raises on a failed request."""
        asked = [f'releasegroup:"{_escape_lucene(title)}"' for title in sorted(titles) if title][:40]
        if not asked:
            return []
        response = self._get("/release-group", params={
            "query": f"arid:{artist_mbid} AND ({' OR '.join(asked)})", "fmt": "json", "limit": 100})
        response.raise_for_status()
        return [g["title"] for g in (response.json() or {}).get("release-groups") or [] if g.get("title")]

    def search_labels(self, label_name: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Search record labels by name (labels feature). Each hit has `id`
        (MBID), `name`, `disambiguation`, `type` (imprint/production/etc.),
        `area`, `life-span`. Additive — no existing path calls this."""
        name = str(label_name or '').strip()
        if not name:
            return []
        try:
            response = self._get("/label", params={'query': f'label:"{_escape_lucene(name)}"', 'fmt': 'json',
                        'limit': min(limit, 25)})
            response.raise_for_status()
            return response.json().get('labels', [])
        except Exception as e:
            logger.error(f"Error searching labels for '{name}': {e}")
            return []

    def browse_label_releases(self, label_mbid: str, limit: int = 100,
                              offset: int = 0) -> List[Dict[str, Any]]:
        """Browse releases put out by a label (labels feature). Each release
        carries `artist-credit` (the REAL artist — never the label) and a
        `release-group` (the logical album, for collapsing editions). The
        caller collapses by release-group id to get distinct albums."""
        try:
            return self.browse_label_releases_strict(label_mbid, limit, offset)
        except Exception as e:
            logger.error(f"Error browsing releases for label {label_mbid}: {e}")
            return []

    def browse_label_releases_strict(self, label_mbid: str, limit: int = 100,
                                     offset: int = 0) -> List[Dict[str, Any]]:
        """the same, and a failure raises: an empty page then means the end"""
        mbid = str(label_mbid or '').strip()
        if not mbid:
            return []
        response = self._get("/release", params={'label': mbid, 'fmt': 'json', 'limit': min(limit, 100),
                    'offset': offset, 'inc': 'artist-credits+release-groups'})
        response.raise_for_status()
        return response.json().get('releases', [])

    def search_recordings_by_artist_mbid(self, artist_mbid: str,
                                         limit: int = 100) -> List[Dict[str, Any]]:
        """Search for recordings linked to an artist via Lucene `arid:` query.

        This is the counterpart to `browse_artist_release_groups` for tracks.
        The proper "browse" endpoint (`/recording?artist=<mbid>`) rejects
        `inc=releases`, so we can't get album context per recording from
        browse — only the track title/length/MBID. Without release info the
        user would see tracks with no album, which is useless.

        The search endpoint with a fielded `arid:<mbid>` query returns
        recordings with the `releases` array already embedded (including
        release-group, date, and media info), which is what the search-tab
        UI needs.

        Args:
            artist_mbid: Artist's MusicBrainz ID
            limit: 1-100 (MB hard cap)

        Returns:
            List of recording dicts with `id`, `title`, `length`, `score`,
            `artist-credit`, and `releases` (each with release-group + date).
        """
        try:
            params = {
                'query': f'arid:{artist_mbid}',
                'fmt': 'json',
                'limit': min(limit, 100),
            }

            response = self._get("/recording", params=params)
            response.raise_for_status()

            data = response.json()
            recs = data.get('recordings', [])
            logger.debug(f"Found {len(recs)} recordings for artist {artist_mbid}")
            return recs
        except Exception as e:
            logger.error(f"Error searching recordings for artist {artist_mbid}: {e}")
            return []

    _UUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

    @classmethod
    def _sanitize_mbid(cls, mbid: Any) -> Optional[str]:
        """Extract the first valid MusicBrainz UUID from a raw or multi-MBID string.

        Tags from multi-artist/split releases sometimes store comma-, semicolon-,
        or slash-separated UUIDs in one MBID field, which MusicBrainz rejects
        with 400 Bad Request. When a UUID is present we extract the first one;
        if no UUID is present we reject obviously multi-valued/whitespace strings
        while still passing simple single-token IDs through (e.g. unit test stubs).
        """
        if not mbid or not isinstance(mbid, str):
            return None
        raw = mbid.strip()
        if not raw:
            return None
        match = cls._UUID_RE.search(raw)
        if match:
            return match.group(0).lower()
        if any(sep in raw for sep in (",", ";", "/", "\\", " ", "\t", "\n")):
            return None
        return raw

    def get_artist(self, mbid: str, includes: Optional[List[str]] = None,
                   raise_on_error: bool = False) -> Optional[Dict[str, Any]]:
        """
        Get full artist details by MusicBrainz ID
        
        Args:
            mbid: MusicBrainz ID of the artist
            includes: Optional list of additional data to include (e.g., 'url-rels', 'genres')
            raise_on_error: Re-raise a transport failure instead of collapsing
                it into the same ``None`` a genuine miss returns. See
                :meth:`search_artist` — a caller that caches the answer has to
                be able to tell those apart.
            
        Returns:
            Artist data or None if not found
        """
        clean_mbid = self._sanitize_mbid(mbid)
        if not clean_mbid:
            logger.debug("Skipping invalid MusicBrainz artist ID: %r", mbid)
            return None
        try:
            params = {'fmt': 'json'}
            if includes:
                params['inc'] = '+'.join(includes)
            
            response = self._get(f"/artist/{clean_mbid}", params=params)
            response.raise_for_status()
            
            return response.json()
            
        except Exception as e:
            logger.error(f"Error fetching artist {clean_mbid}: {e}")
            if raise_on_error:
                raise
            return None
    
    def get_release(self, mbid: str, includes: Optional[List[str]] = None,
                    raise_on_error: bool = False) -> Optional[Dict[str, Any]]:
        """
        Get full release details by MusicBrainz ID
        
        Args:
            mbid: MusicBrainz ID of the release
            includes: Optional list of additional data to include
            raise_on_error: Raise server and transport failures so callers can
                distinguish them from a genuine 404. A 404 still returns None.
            
        Returns:
            Release data or None if not found
        """
        clean_mbid = self._sanitize_mbid(mbid)
        if not clean_mbid:
            logger.debug("Skipping invalid MusicBrainz release ID: %r", mbid)
            return None
        try:
            params = {'fmt': 'json'}
            if includes:
                params['inc'] = '+'.join(includes)
            
            response = self._get(f"/release/{clean_mbid}", params=params)
            response.raise_for_status()
            
            return response.json()
            
        except Exception as e:
            if raise_on_error:
                if http_error_status(e) == 404:
                    return None
                raise
            logger.error(f"Error fetching release {mbid}: {e}")
            return None
    
    def get_release_group(self, mbid: str, includes: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
        """Get full release-group details by MBID.

        Release-groups are the 'canonical album' entity in MusicBrainz —
        they group every edition/reissue/region-specific release of the
        same logical album under one MBID. Use `inc=releases` to list the
        individual releases this group contains (each with its own
        tracklist); use `inc=artist-credits` for artist info.

        Args:
            mbid: Release-group's MusicBrainz ID
            includes: Optional list, e.g. ['releases', 'artist-credits']

        Returns:
            Release-group data or None if not found.
        """
        clean_mbid = self._sanitize_mbid(mbid)
        if not clean_mbid:
            logger.debug("Skipping invalid MusicBrainz release-group ID: %r", mbid)
            return None
        try:
            params = {'fmt': 'json'}
            if includes:
                params['inc'] = '+'.join(includes)
            response = self._get(f"/release-group/{clean_mbid}", params=params)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            # a 404 is how get_album finds out an id is a release, not a
            # group, which it asks about all the time: not an error
            if http_error_status(e) == 404:
                logger.debug(f"release-group {clean_mbid} not found")
            else:
                logger.error(f"Error fetching release-group {clean_mbid}: {e}")
            return None

    def get_recording(self, mbid: str, includes: Optional[List[str]] = None,
                      raise_on_error: bool = False) -> Optional[Dict[str, Any]]:
        """
        Get full recording details by MusicBrainz ID
        
        Args:
            mbid: MusicBrainz ID of the recording
            includes: Optional list of additional data to include
            raise_on_error: Raise server and transport failures so callers can
                distinguish them from a genuine 404. A 404 still returns None.
            
        Returns:
            Recording data or None if not found
        """
        clean_mbid = self._sanitize_mbid(mbid)
        if not clean_mbid:
            logger.debug("Skipping invalid MusicBrainz recording ID: %r", mbid)
            return None
        try:
            params = {'fmt': 'json'}
            if includes:
                params['inc'] = '+'.join(includes)
            
            response = self._get(f"/recording/{clean_mbid}", params=params)
            response.raise_for_status()
            
            return response.json()
            
        except Exception as e:
            if http_error_status(e) == 404:
                return None
            if raise_on_error:
                raise
            logger.error(f"Error fetching recording {clean_mbid}: {e}")
            return None

    def get_recordings(self, mbids: List[str]) -> Dict[str, Dict[str, Any]]:
        """``{mbid: recording}`` for up to 100 ids in one request, from the
        search index. An id missing from the answer says nothing: it may be
        merged into another recording, or newer than the index. Raises when
        the request fails."""
        wanted = {m for m in (self._sanitize_mbid(mbid) for mbid in mbids[:100]) if m}
        if not wanted:
            return {}
        response = self._get("/recording", params={
            'query': ' OR '.join(f'rid:{mbid}' for mbid in sorted(wanted)),
            'fmt': 'json', 'limit': 100})
        found = (response.json() or {}).get('recordings') or []
        return {str(r['id']).lower(): r for r in found
                if isinstance(r, dict) and str(r.get('id') or '').lower() in
                {m.lower() for m in wanted}}

    def track_artist_credits(self, recording_id: str) -> Optional[List[Dict[str, str]]]:
        """The artists a recording credits, in order, as ``[{"id", "name"}]``
        (the name as the release prints it). None when MusicBrainz can't say."""
        if not str(recording_id or "").strip():
            return None
        return artist_credit_list(self.get_recording(str(recording_id).strip(),
                                                     includes=['artist-credits']))

    def track_artist_credits_by_isrc(self, isrc: str) -> Optional[tuple]:
        """``(recording id, credits)`` for the recording an ISRC names, exact
        and without a text search. None when MusicBrainz knows no recording
        for it, or its recordings credit different artists."""
        # raises on an outage: only MusicBrainz answering "none" is an answer
        lists = [(str(r.get('id') or ''), artist_credit_list(r))
                 for r in self.lookup_recordings_by_isrc(isrc, raise_on_error=True) or []
                 if isinstance(r, dict)]
        lists = [(rid, credits) for rid, credits in lists if rid and credits]
        if not lists:
            return None
        if len({tuple(c['name'].casefold() for c in credits) for _rid, credits in lists}) != 1:
            return None  # the ISRC's recordings disagree: nothing exact to say
        return lists[0]

    def lookup_recordings_by_isrc(self, isrc: str, raise_on_error: bool = False) -> List[Dict[str, Any]]:
        """
        Exact recording lookup by ISRC via MusicBrainz's ``/isrc/<ISRC>`` endpoint.

        An ISRC identifies a specific recording exactly and is script/language
        independent, unlike a text search — so this is the source of truth an
        export waterfall reaches for once cheaper (cache/DB/file) rungs miss.

        Fail-soft like ``search_recording``/``get_recording``: a malformed ISRC,
        an unknown one (MusicBrainz 404s), or any transport error all return
        ``[]`` rather than raise, so a caller can treat this as just another
        waterfall rung. Honours the same shared rate limiting as every other
        request this client makes.

        Args:
            isrc: The ISRC to look up (hyphens/case are normalized).
            raise_on_error: Re-raise a transport failure instead of folding
                it into ``[]``. A 404 is NOT a transport failure — MusicBrainz
                answered "no recording carries this ISRC" — and still
                returns ``[]``. For callers that WRITE results down (the
                enrichment match), the distinction matters the same way it
                does for the searches: without it, an outage on this one
                rung is indistinguishable from "no such ISRC" (#1705).

        Returns:
            List of recording dicts sharing that ISRC (usually 0 or 1, occasionally
            a handful of remasters/duplicate masters).
        """
        code = re.sub(r'[^A-Za-z0-9]', '', str(isrc or '')).upper()
        if not _ISRC_RE.match(code):
            logger.debug(f"Invalid ISRC format, skipping lookup: {isrc!r}")
            return []
        try:
            params = {'inc': 'artist-credits', 'fmt': 'json'}
            response = self._get(f"/isrc/{code}", params=params)
            response.raise_for_status()

            data = response.json()
            recordings = data.get('recordings', [])

            logger.debug(f"Found {len(recordings)} recordings for ISRC {code}")
            return recordings

        except Exception as e:
            if http_error_status(e) == 404:
                return []
            if raise_on_error:
                raise
            logger.debug(f"Error looking up ISRC {code}: {e}")
            return []
