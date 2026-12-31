"""
Tidal Download Client
Alternative music download source using tidalapi.

This client provides:
- Tidal search with metadata
- Device flow authentication (link.tidal.com)
- HiRes/Lossless/High quality audio downloads via Tidal v2 trackManifests endpoint
- Drop-in replacement compatible with Soulseek interface
"""

import os
import re
import asyncio
import uuid
import time
import shutil
import subprocess
import threading
import contextlib
from collections import deque
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import urljoin

try:
    import tidalapi
except ImportError:
    tidalapi = None

import requests as http_requests

from utils.logging_config import get_logger
from core.settings import config_manager
from core.async_utils import run_blocking

# Import Soulseek data structures for drop-in replacement compatibility
from core.download_plugins.types import TrackResult, AlbumResult, DownloadStatus
from core.quality.source_map import quality_from_tidal_tier, quality_tier_for_source

logger = get_logger("tidal_download_client")


# --- Download-path Tidal request-rate instrumentation -------------------------
# The download path (tidalapi search + the raw trackManifests GET) talks to Tidal
# WITHOUT going through core.tidal_client's global @rate_limited gate that paces
# the enrichment worker to ~2 req/s. When a download batch fans out across
# workers these requests can burst, and Tidal's anti-bot may answer with a
# 401/403 + captcha ("bot-like behavior") that deauths the *download* session —
# a failure mode users hit on downloads but never on enrichment (which stays
# throttled). This meter records outbound download requests so that, when
# pushback (429/401/403) lands, we can log the request rate that immediately
# preceded it — turning "probably a burst" into evidence, and distinguishing it
# from a deauth at low volume (which points at IP/account, not our request rate).
# The meter records and logs. The pacing below it is the proactive limiter
# (#2069): downloads were already one at a time per source (the engine's
# per-source semaphore), but nothing spaced the REQUESTS, and one track can
# ask for four manifests in a row as it steps down the quality chain. Five
# requests in ten seconds from a serial queue is what the report shows.
_dl_req_lock = threading.Lock()
_dl_req_times: "deque[float]" = deque(maxlen=2048)

# Default wait between two Tidal download requests (search or manifest).
# tidal_download.min_request_gap_seconds overrides it; 0 turns it off.
DEFAULT_DOWNLOAD_REQUEST_GAP_SECONDS = 1.0
_dl_next_slot = [0.0]          # monotonic time the next request may go out


def _download_request_gap() -> float:
    try:
        gap = config_manager.get('tidal_download.min_request_gap_seconds',
                                 DEFAULT_DOWNLOAD_REQUEST_GAP_SECONDS)
        gap = float(gap) if gap is not None else DEFAULT_DOWNLOAD_REQUEST_GAP_SECONDS
    except Exception:  # noqa: BLE001 - an unreadable setting must never block a download
        return DEFAULT_DOWNLOAD_REQUEST_GAP_SECONDS
    return max(0.0, min(gap, 60.0))


def _reserve_download_slot() -> float:
    """Seconds to wait before the next Tidal download request may go out.

    The slot is reserved under the lock and slept on outside it, so two
    callers arriving together get two different slots instead of both
    reading "no wait" (the same model as core.prowlarr_throttle)."""
    gap = _download_request_gap()
    with _dl_req_lock:
        now = time.monotonic()
        at = max(now, _dl_next_slot[0])
        _dl_next_slot[0] = at + gap
        return at - now


def _record_download_request() -> None:
    """Pace, then timestamp, one outbound Tidal download request (search or
    manifest). Both callers run on a worker thread, never the event loop."""
    wait = _reserve_download_slot()
    if wait > 0:
        time.sleep(wait)
    with _dl_req_lock:
        _dl_req_times.append(time.time())


def _download_request_rate(window_seconds: float = 10.0) -> int:
    """Count download requests recorded in the last ``window_seconds``."""
    now = time.time()
    with _dl_req_lock:
        return sum(1 for t in _dl_req_times if now - t <= window_seconds)


def _safe_response_body(response, limit: int = 300) -> str:
    """Read a short slice of a response body for diagnostics — never raises, so
    a weird/undecodable error body can't propagate into the download path."""
    with contextlib.suppress(Exception):
        return (response.text or '')[:limit]
    return ''


def _classify_tidal_pushback(text: str) -> Optional[str]:
    """Tag a response body / error string as Tidal anti-abuse pushback:
    ``'bot_challenge'`` | ``'rate_limit'`` | ``'deauth'``, else ``None``.
    Used only to label diagnostic logs — never affects control flow."""
    if not text:
        return None
    low = text.lower()
    # #2069: "Client cannot access this content". Tidal is saying this client
    # may not have this track at this quality (or at all, in this region or on
    # this plan). The session is still signed in: calling it a deauth sent
    # people looking for a login problem that was not there.
    if 'client_not_entitled' in low or 'cannot access this content' in low:
        return 'not_entitled'
    if 'captcha' in low or 'bot-like' in low or 'bot like' in low or 'challenge' in low:
        return 'bot_challenge'
    if '429' in low or 'too many requests' in low or 'rate limit' in low:
        return 'rate_limit'
    if ('401' in low or '403' in low or 'unauthorized' in low
            or 'forbidden' in low or 'invalid_token' in low):
        return 'deauth'
    return None


def _log_tidal_download_pushback(context: str, *, status=None, body: str = '',
                                 exc: Exception = None) -> None:
    """Emit a prominent, greppable log line when Tidal pushes back on a download
    request, stamped with the request rate that preceded it — the evidence that
    tells "we burst and got flagged" apart from "flagged at low volume". Also
    records an event into api_call_tracker so it surfaces in Copy Debug Info.
    Best-effort: never raises into the download path."""
    with contextlib.suppress(Exception):
        rate10 = _download_request_rate(10.0)
        rate60 = _download_request_rate(60.0)
        snippet = (body or (str(exc) if exc else '') or '').strip().replace('\n', ' ')[:300]
        reason = _classify_tidal_pushback(f"{status or ''} {snippet}") or 'unknown'
        if reason == 'not_entitled':
            # not pushback at all: an answer about this one track. The quality
            # chain steps down from here, and the session is untouched.
            logger.warning(
                "Tidal will not serve this track to this account at the quality asked "
                "[%s] status=%s. Not a sign-in or rate problem; trying the next quality "
                "if fallback is on. body=%r", context, status, snippet)
            return
        logger.error(
            "TIDAL DOWNLOAD PUSHBACK [%s] reason=%s status=%s — %d download req in last 10s, "
            "%d in last 60s. Downloads run one at a time and requests are spaced "
            "(tidal_download.min_request_gap_seconds); this is the request "
            "rate that preceded the pushback. body=%r",
            context, reason, status, rate10, rate60, snippet,
        )
        with contextlib.suppress(Exception):
            from core.api_call_tracker import api_call_tracker
            api_call_tracker.record_event(
                'tidal', reason, endpoint=f'download:{context}',
                detail=f'{rate10}/10s {rate60}/60s status={status} {snippet}'[:200],
            )

# How long a live check_login() result is trusted before re-verifying. Keeps the download-source
# status poll from hitting Tidal on every call and prevents a single transient failure from flipping
# a working source to "unconfigured" (which the UI auto-deselects).
_STATUS_LOGIN_CHECK_TTL_S = 60


# Quality tiers definitions (used for display in search results)
QUALITY_MAP = {
    'low': {
        'label': 'AAC 96kbps',
        'extension': 'm4a',
        'bitrate': 96,
        'codec': 'aac',
    },
    'high': {
        'label': 'AAC 320kbps',
        'extension': 'm4a',
        'bitrate': 320,
        'codec': 'aac',
    },
    'lossless': {
        'label': 'FLAC 16-bit/44.1kHz',
        'extension': 'flac',
        'bitrate': 1411,
        'codec': 'flac',
    },
    'hires': {
        'label': 'FLAC 24-bit/96kHz',
        'extension': 'flac',
        'bitrate': 9216,
        'codec': 'flac',
    },
}

# HLS-specific format mapping for v2 trackManifests endpoint
HLS_QUALITY_MAP = {
    'hires': {
        'formats': ['FLAC_HIRES'],
        'manifest_type': 'HLS',
        'extension': 'flac',
    },
    'lossless': {
        'formats': ['FLAC'],
        'manifest_type': 'HLS',
        'extension': 'flac',
    },
    'high': {
        'formats': ['AACLC'],
        'manifest_type': 'HLS',
        'extension': 'm4a',
    },
    'low': {
        'formats': ['HEAACV1'],
        'manifest_type': 'HLS',
        'extension': 'm4a',
    },
}

HLS_MAP_TAG_RE = re.compile(r'#EXT-X-MAP:.*URI="([^"]+)"')


from core.download_plugins.base import DownloadSourcePlugin

# a playlist this short may be the 30 second sample: the track's length decides
_PREVIEW_MAX_SECONDS = 35.0


def _looks_like_json_decode_error(exc: Exception) -> bool:
    name = exc.__class__.__name__.lower()
    message = str(exc).lower()
    return (
        "jsondecodeerror" in name
        or "expecting value" in message
        or "could not decode json" in message
    )


def _v2_to_track_result(payload: Dict[str, Any], track_id: str, quality_info: Dict[str, Any],
                        tier_quality: Any, hint: Optional[Dict[str, Any]] = None) -> Optional[TrackResult]:
    """a TrackResult from a tidal v2 track response. the wishlist's title/artist/
    album are kept: the API's credit order can put a featured artist first."""
    attrs = ((payload or {}).get("data") or {}).get("attributes") or {}
    if not attrs:
        return None

    hint = hint or {}
    artist_name = str(hint.get("artist") or "").strip() or "Unknown Artist"
    title = str(hint.get("title") or attrs.get("title") or "Unknown Title").strip()
    if not hint.get("title"):
        version = str(attrs.get("version") or "").strip()
        if version and version.lower() not in title.lower():
            title = f"{title} ({version})"
    album_name = str(hint.get("album") or "").strip()

    from core.tidal_client import TidalClient
    result = TrackResult(
        username="tidal",
        filename=f"{track_id}||{artist_name} - {title}",
        size=0,
        bitrate=quality_info.get("bitrate"),
        # tidal's own length for it. the wishlist's is the matched track's, which
        # another service gave
        duration=TidalClient._parse_iso_duration(str(attrs.get("duration") or ""))
        or int(hint.get("duration_ms") or 0),
        quality=quality_info.get("codec", "flac"),
        free_upload_slots=999,
        upload_speed=999999,
        queue_length=0,
        artist=artist_name,
        title=title,
        album=album_name or None,
        _source_metadata={
            "source": "tidal",
            "track_id": str(track_id),
            "isrc": attrs.get("isrc") or None,
            "explicit": bool(attrs.get("explicit", False)),
        },
    )
    result.set_quality(tier_quality)
    return result


def _ffmpeg_path():
    """ffmpeg on PATH, else the bundled one in tools/, else None."""
    ff = shutil.which('ffmpeg')
    if ff:
        return ff
    cand = Path(__file__).parent.parent / 'tools' / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
    return str(cand) if cand.exists() else None


class TidalDownloadClient(DownloadSourcePlugin):
    """
    Tidal download client using tidalapi.
    Provides search, matching, and download capabilities as a drop-in alternative to YouTube/Soulseek.
    """

    # where its session is kept. the login that only plays has its own
    # (core/player/own_services.py)
    SESSION_KEY = 'tidal_download.session'

    def __init__(self, download_path: str = None):
        if tidalapi is None:
            logger.warning("tidalapi not installed — Tidal downloads unavailable")

        if download_path is None:
            download_path = config_manager.get('soulseek.download_path', './downloads')

        self.download_path = Path(download_path)
        try:
            self.download_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning(f"Could not verify download path {self.download_path}: {e}")

        logger.info(f"Tidal download client using download path: {self.download_path}")

        self.shutdown_check = None

        self.session: Optional['tidalapi.Session'] = None
        # THE Netti93 restart bug: these MUST be initialized BEFORE
        # _init_session() — during a boot-phase construction _init_session
        # stashes the saved tokens in _boot_session_tokens for deferred
        # verification, and this initializer used to run AFTER it, silently
        # wiping the stash. Every Docker/gunicorn restart then came up
        # unauthenticated with no error anywhere, while the config still held
        # perfectly valid tokens.
        self._boot_session_tokens: Optional[dict] = None
        self._next_restore_retry_at: float = 0.0
        self._init_session()

        self._device_auth_future = None
        self._device_auth_link = None
        # Cache for the live check_login() so is_authenticated() (polled for the download-source
        # status) doesn't hit Tidal on every call.
        self._last_login_check_at: float = 0.0
        self._last_login_check_ok: bool = False

        # Engine reference is populated by set_engine() at registration
        # time. Until then dispatch returns None — orchestrator wires
        # this immediately so the only None case is tests that bypass
        # the orchestrator.
        self._engine = None

    def set_engine(self, engine):
        """Engine callback — gives the client access to the central
        thread worker + state store. Engine calls this during
        ``register_plugin`` if the plugin defines it."""
        self._engine = engine

    def set_shutdown_check(self, check_callable):
        self.shutdown_check = check_callable

    def _init_session(self):
        if tidalapi is None:
            return

        self.session = tidalapi.Session()

        saved = config_manager.get(self.SESSION_KEY, {})
        token_type = saved.get('token_type', '')
        access_token = saved.get('access_token', '')
        refresh_token = saved.get('refresh_token', '')
        expiry_time = saved.get('expiry_time', 0)

        if token_type and access_token:
            from core.boot_phase import is_boot_phase
            self._boot_session_tokens = saved
            if is_boot_phase():
                logger.info(
                    "Loaded Tidal download session from config (verification deferred until after boot)"
                )
                return

            # Not booting — restore eagerly, through the same pending/retry
            # mechanism so a transient failure here is retried too instead of
            # silently dropping a valid saved session.
            self._complete_deferred_session()

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        """Failures that say nothing about token VALIDITY (network down, DNS,
        Tidal 5xx/429) — the saved tokens may be perfectly good, so they must
        be kept and retried, never dropped. Unknown errors count as transient:
        wrongly retrying a dead session costs a poll; wrongly dropping a good
        one costs the user their login (the Netti93 restart loop)."""
        name = type(exc).__name__.lower()
        if 'authenticationerror' in name:
            return False
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        if isinstance(status, int):
            return status >= 500 or status == 429
        if any(t in name for t in ('connectionerror', 'connecttimeout', 'readtimeout',
                                   'timeout', 'sslerror', 'maxretryerror')):
            return True
        text = str(exc).lower()
        if any(t in text for t in ('401', 'unauthorized', 'invalid_grant')):
            return False
        return True

    def _restore_and_verify(self, token_type, access_token, refresh_token, expiry_time) -> Optional[bool]:
        """Load saved OAuth tokens into the session and confirm they work.

        After a restart the saved access token is almost always EXPIRED, and
        ``check_login()`` verifies the current token but does NOT refresh it — so
        an expired-but-refreshable session was being dropped on every restart,
        which the UI then read as "disconnected" (#1002). When the loaded token
        is stale, explicitly refresh it with the stored refresh token before
        giving up.

        Tri-state result: ``True`` = restored; ``False`` = the tokens are
        DEFINITIVELY invalid (Tidal rejected them); ``None`` = the attempt was
        TRANSIENT (network/DNS/5xx — common right after a container boot) and
        says nothing about the tokens, so the caller must keep them and retry.
        Collapsing that third state into False was the Netti93 restart loop:
        one bad moment at boot dropped a valid session for the container's
        whole life, the UI read it as unauthenticated, and the hybrid list
        deselected Tidal persistently.

        Safe by construction: it saves the (refreshed) session ONLY on confirmed
        success; on any failure the saved config tokens are left untouched so the
        next attempt can retry. Never raises."""
        try:
            expiry_dt = datetime.fromtimestamp(expiry_time, tz=timezone.utc) if expiry_time else None
            try:
                restored = self.session.load_oauth_session(
                    token_type=token_type,
                    access_token=access_token,
                    refresh_token=refresh_token,
                    expiry_time=expiry_dt,
                )
            except Exception as e:
                # tidal can answer the load itself with a 401 (tidalapi only
                # refreshes by itself on its "token has expired" message).
                # that says the access token is dead, not the refresh token
                if not refresh_token or self._is_transient_error(e):
                    raise
                logger.info("Tidal rejected the saved access token, refreshing it")
                if not self.session.token_refresh(refresh_token):
                    raise
                restored = self.session.load_oauth_session(
                    token_type=self.session.token_type,
                    access_token=self.session.access_token,
                    refresh_token=refresh_token,
                    expiry_time=self.session.expiry_time,
                )
            if not restored:
                logger.warning("Saved Tidal session tokens are invalid/expired")
                return False
            if self.session.check_login():
                logger.info("Restored Tidal download session from saved tokens")
                self._save_session()
                return True
            # Access token is stale — check_login won't refresh it, so refresh it
            # explicitly with the stored refresh token before declaring it dead.
            if refresh_token:
                try:
                    if self.session.token_refresh(refresh_token) and self.session.check_login():
                        logger.info("Refreshed expired Tidal download token on restore")
                        self._save_session()
                        return True
                except Exception as e:
                    if self._is_transient_error(e):
                        logger.warning(f"Tidal download token refresh hit a transient error, will retry: {e}")
                        return None
                    logger.warning(f"Tidal download token refresh failed: {e}")
            logger.warning("Saved Tidal session tokens are invalid/expired")
            return False
        except Exception as e:
            if self._is_transient_error(e):
                logger.warning(f"Could not reach Tidal to restore the session, will retry: {e}")
                return None
            logger.warning(f"Could not restore Tidal session: {e}")
            return False

    def _complete_deferred_session(self) -> bool:
        """Finish restoring a session that was deferred during boot.

        A TRANSIENT failure (network/DNS not up yet, Tidal 5xx) keeps the
        pending tokens and reports authenticated=True optimistically — the
        config still holds a session that was valid when saved, and the next
        call retries (throttled). Only a DEFINITIVE rejection from Tidal drops
        the pending tokens. Without this, one bad moment right after a
        container boot un-authenticated the source for the container's whole
        life and the hybrid list deselected it persistently."""
        pending = getattr(self, '_boot_session_tokens', None)
        if not pending or tidalapi is None:
            self._boot_session_tokens = None
            return False

        now = time.time()
        if now < getattr(self, '_next_restore_retry_at', 0.0):
            return True                     # throttled — optimistic until the retry

        if not self.session:
            self.session = tidalapi.Session()

        token_type = pending.get('token_type', '')
        access_token = pending.get('access_token', '')
        refresh_token = pending.get('refresh_token', '')
        expiry_time = pending.get('expiry_time', 0)

        result = self._restore_and_verify(token_type, access_token, refresh_token, expiry_time)
        if result is None:                  # transient — keep tokens, retry later
            self._next_restore_retry_at = now + 60.0
            return True
        self._boot_session_tokens = None
        if not result and self.session:
            # the rejected token stays on the session with an expiry still
            # ahead, which is_authenticated() reads as logged in: every search
            # then went out without a session and came back 400. the saved
            # config keeps its tokens for the next start
            self.session.access_token = None
        return result

    def _save_session(self):
        if not self.session:
            return
        config_manager.set(self.SESSION_KEY, {
            'token_type': self.session.token_type or '',
            'access_token': self.session.access_token or '',
            'refresh_token': self.session.refresh_token or '',
            'expiry_time': self.session.expiry_time.timestamp() if self.session.expiry_time else 0,
        })

    def _has_unexpired_token(self) -> bool:
        """True when the session holds an access token that hasn't expired — a local, network-free
        check using the same fields ``_save_session`` persists. Missing expiry -> treat as unknown."""
        try:
            exp = self.session.expiry_time
            return bool(self.session.access_token and exp and exp.timestamp() > time.time())
        except Exception:
            return False

    def is_authenticated(self) -> bool:
        from core.boot_phase import is_boot_phase
        if is_boot_phase():
            pending = getattr(self, '_boot_session_tokens', None)
            return bool(pending and pending.get('access_token'))

        if getattr(self, '_boot_session_tokens', None):
            return self._complete_deferred_session()

        if not self.session:
            return False

        # A loaded session whose token hasn't expired is authenticated — a cheap LOCAL check. This
        # avoids a live Tidal API call (check_login) on every download-source status poll: a transient
        # failure there (rate-limit from frequent polling, a network blip, a refresh hiccup) was
        # flipping a perfectly-good Tidal source to "unconfigured", which the UI then auto-deselected
        # (same class of bug as the Deezer drop). tidalapi refreshes the token itself on real use.
        if self._has_unexpired_token():
            return True

        # Token missing/expired -> verify live. A recent POSITIVE result is trusted for the TTL so a
        # burst of status polls doesn't hammer Tidal. Only positives are cached: a transient failure
        # must not linger and keep a working source deselected — the next poll simply re-checks.
        now = time.time()
        if getattr(self, '_last_login_check_ok', False) and \
                (now - getattr(self, '_last_login_check_at', 0.0)) < _STATUS_LOGIN_CHECK_TTL_S:
            return True
        try:
            ok = bool(self.session.check_login())
        except Exception:
            ok = False
        if ok:
            self._last_login_check_at = now
            self._last_login_check_ok = True
        return ok

    def start_device_auth(self) -> Optional[Dict[str, str]]:
        if tidalapi is None:
            return None

        try:
            if not self.session:
                self.session = tidalapi.Session()

            login, future = self.session.login_oauth()
            self._device_auth_future = future
            raw_uri = login.verification_uri_complete or f"link.tidal.com/{login.user_code}"
            if not raw_uri.startswith(('http://', 'https://')):
                raw_uri = f"https://{raw_uri}"
            self._device_auth_link = {
                'verification_uri': raw_uri,
                'user_code': login.user_code,
            }
            logger.info(f"Tidal device auth started — code: {login.user_code}")
            return self._device_auth_link

        except Exception as e:
            logger.error(f"Failed to start Tidal device auth: {e}")
            return None

    def check_device_auth(self) -> Dict[str, Any]:
        if not self._device_auth_future:
            return {'status': 'error', 'message': 'No auth in progress'}

        try:
            if self._device_auth_future.running():
                return {
                    'status': 'pending',
                    'verification_uri': self._device_auth_link.get('verification_uri', ''),
                    'user_code': self._device_auth_link.get('user_code', ''),
                }

            result = self._device_auth_future.result(timeout=0)
            if self.session and self.session.check_login():
                self._save_session()
                logger.info("Tidal device auth completed successfully")
                return {'status': 'completed', 'message': 'Authenticated successfully'}
            else:
                return {'status': 'error', 'message': 'Auth completed but session invalid'}

        except Exception as e:
            if _looks_like_json_decode_error(e):
                logger.error(
                    "Tidal device auth check received a non-JSON response from Tidal's token endpoint: %s",
                    e,
                )
                return {
                    'status': 'error',
                    'message': (
                        "Tidal returned an invalid auth response while SoulSync was finishing login. "
                        "Try again after disabling VPN/proxy/network filtering, then restart SoulSync if it repeats."
                    ),
                }
            logger.error(f"Tidal device auth check error: {e}")
            return {'status': 'error', 'message': str(e)}

    def is_available(self) -> bool:
        return tidalapi is not None and self.is_authenticated()

    def is_configured(self) -> bool:
        return self.is_available()

    async def check_connection(self) -> bool:
        try:
            return await run_blocking(self.is_available)
        except Exception as e:
            logger.error(f"Tidal connection check failed: {e}")
            return False

    _QUALIFIER_KEYWORDS = frozenset({
        'remix', 'mix', 'edit', 'version', 'dub', 'rmx', 'vip', 'cut',
        'rework', 'bootleg', 'flip',
        'live', 'concert', 'unplugged', 'acoustic', 'session',
        'instrumental', 'karaoke', 'demo', 'bonus',
        'extended', 'radio',
    })

    @classmethod
    def _extract_qualifiers(cls, query: str) -> List[str]:
        if not query:
            return []
        found = []
        q_lower = query.lower()
        for kw in cls._QUALIFIER_KEYWORDS:
            if re.search(r'\b' + re.escape(kw) + r'\b', q_lower):
                found.append(kw)
        return found

    @staticmethod
    def _track_name_contains_qualifiers(track_name: str, qualifiers: List[str]) -> bool:
        if not qualifiers:
            return True
        if not track_name:
            return False
        name_lower = track_name.lower()
        for kw in qualifiers:
            if not re.search(r'\b' + re.escape(kw) + r'\b', name_lower):
                return False
        return True

    @classmethod
    def _track_matches_qualifiers(cls, track, qualifiers: List[str]) -> bool:
        """Issue #589 — qualifier check must inspect track.name, track.version
        AND track.album.name. Tidal stores remix/live/edit qualifiers in a
        dedicated `version` attribute (e.g. name="Emerge", version="Junkie XL
        Remix"), and for MTV Unplugged-style releases the live / unplugged
        signal lives in the album title. A track passes if every required
        qualifier appears as a whole word in the track name, its version, OR
        its album name.
        """
        if not qualifiers:
            return True
        track_name = (getattr(track, 'name', '') or '').lower()
        version = (getattr(track, 'version', '') or '').lower()
        album = getattr(track, 'album', None)
        album_name = (getattr(album, 'name', '') or '').lower() if album else ''
        haystack = f"{track_name} {version} {album_name}".strip()
        if not haystack:
            return False
        for kw in qualifiers:
            if not re.search(r'\b' + re.escape(kw) + r'\b', haystack):
                return False
        return True

    @staticmethod
    def _generate_shortened_queries(original: str) -> List[str]:
        variants: List[str] = []
        seen = {original.strip().lower()}

        def _add(candidate: str) -> None:
            candidate = candidate.strip()
            if candidate and candidate.lower() not in seen:
                variants.append(candidate)
                seen.add(candidate.lower())

        # dd28-52: the previous `[^\)\]]*` regexes stop at the first closing
        # bracket, so a genuinely nested group like "Song (Live (2015))" left a
        # stray ")" behind instead of being removed. The shared strippers match
        # by depth; the Prowlarr ladder uses the same ones.
        from core.download_plugins.query_variants import (
            strip_bracket_groups,
            strip_trailing_bracket_group,
        )

        _add(strip_trailing_bracket_group(original))
        _add(strip_bracket_groups(original))

        tokens = original.split()

        if len(tokens) >= 3:
            _add(' '.join(tokens[:-1]))

        if len(tokens) >= 4:
            _add(' '.join(tokens[:-2]))

        if len(tokens) >= 5:
            _add(' '.join(tokens[:-3]))

        if len(tokens) >= 7:
            _add(' '.join(tokens[:len(tokens) // 2 + 1]))

        return variants

    async def _exact_track_from_hint(self) -> Optional[TrackResult]:
        """the playlist's own tidal track, when the wishlist row names one.

        a tidal playlist already carries the exact track id; searching by
        artist/title can pick a different recording (clean vs explicit, another
        album), so the id wins when it is available"""
        from core.downloads.track_hint import current_track_hint

        hint = current_track_hint() or {}
        track_id = str(hint.get("tidal_id") or "").strip()
        if not track_id:
            return None
        try:
            return await run_blocking(self._fetch_track_result_by_id, track_id, hint)
        except Exception as exc:  # noqa: BLE001 - fall back to the text search
            logger.warning(f"Tidal exact track {track_id} failed: {exc}")
            return None

    def _fetch_track_result_by_id(self, track_id: str, hint: Optional[Dict[str, Any]] = None) -> Optional[TrackResult]:
        if not self.is_available():
            return None
        token = getattr(self.session, "access_token", None)
        if not token and getattr(self, "_boot_session_tokens", None):
            # A deferred boot restore leaves the saved tokens pending; finish
            # it before giving up on the exact id.
            self._complete_deferred_session()
            token = getattr(self.session, "access_token", None)
        if not token:
            return None
        country = getattr(self.session, "country_code", None) or "US"
        response = self._get_with_rate_limit_retry(
            f"https://openapi.tidal.com/v2/tracks/{track_id}",
            params={"countryCode": country},
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.api+json",
            },
            timeout=20,
        )
        response.raise_for_status()
        quality_key = quality_tier_for_source("tidal", default="lossless")
        quality_info = QUALITY_MAP.get(quality_key, QUALITY_MAP["lossless"])
        return _v2_to_track_result(
            response.json(),
            track_id,
            quality_info,
            quality_from_tidal_tier(quality_key),
            hint,
        )

    async def search(self, query: str, timeout: int = None, progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        if not self.is_available():
            logger.warning("Tidal not available for search (not authenticated)")
            return ([], [])

        if not query or not isinstance(query, str):
            logger.warning(f"Invalid Tidal search query: {query!r}")
            return ([], [])

        exact = await self._exact_track_from_hint()
        if exact is not None:
            logger.info(
                f"Tidal: using the playlist's own track "
                f"{exact._source_metadata.get('track_id')} ({exact.artist} - {exact.title}) "
                f"instead of searching"
            )
            return ([exact], [])

        from_album = await self._track_from_album()
        if from_album is not None:
            return ([from_album], [])

        logger.info(f"Searching Tidal for: {query}")

        try:
            queries_to_try = [query] + self._generate_shortened_queries(query)
            queries_to_try = queries_to_try[:5]

            required_qualifiers = self._extract_qualifiers(query)
            from core.downloads.track_hint import current_track_hint
            from core.tidal_album_match import song_key
            want_song = song_key((current_track_hint() or {}).get("title") or "")
            loose_tracks: list = []
            loose_query: Optional[str] = None

            tidal_tracks: list = []
            successful_query: Optional[str] = None
            last_error: Optional[Exception] = None
            any_fallback_filtered_out = False

            for attempt_idx, attempt_query in enumerate(queries_to_try):
                try:
                    q_copy = attempt_query

                    def _search(q=q_copy):
                        _record_download_request()
                        results = self.session.search(q, models=[tidalapi.media.Track], limit=50)
                        return results.get('tracks', []) if isinstance(results, dict) else []

                    found = await run_blocking(_search)

                    if found:
                        # Issue #589 — qualifier filter applies to ALL
                        # search attempts, not just fallbacks. If the
                        # primary query carries "live" / "unplugged" /
                        # etc, the studio cut should never be accepted
                        # just because Tidal returned it first. The
                        # filter inspects both track.name AND
                        # track.album.name (the live signal often lives
                        # in the album title for concert releases).
                        is_fallback = attempt_idx > 0
                        if required_qualifiers:
                            filtered = [
                                t for t in found
                                if self._track_matches_qualifiers(t, required_qualifiers)
                            ]
                            if filtered:
                                tidal_tracks = filtered
                                successful_query = attempt_query
                                logger.info(
                                    f"Tidal {'fallback' if is_fallback else 'primary'} kept "
                                    f"{len(filtered)}/{len(found)} tracks after qualifier filter "
                                    f"{required_qualifiers} for '{attempt_query}'"
                                )
                                break
                            else:
                                any_fallback_filtered_out = True
                                logger.debug(
                                    f"Tidal {'fallback' if is_fallback else 'primary'} "
                                    f"'{attempt_query}' returned {len(found)} tracks but none "
                                    f"matched required qualifiers {required_qualifiers} — "
                                    f"trying next variant"
                                )
                                if attempt_idx < len(queries_to_try) - 1:
                                    await asyncio.sleep(0.1)
                                continue
                        elif (want_song and attempt_idx < len(queries_to_try) - 1
                              and not any(want_song in song_key(getattr(t, 'name', '')) for t in found)):
                            # results, but none of them the song: a common
                            # word ("Mirror") fills the page with others.
                            # the next wording may find it; these stay as
                            # the answer if nothing better turns up (#2443)
                            if not loose_tracks:
                                loose_tracks, loose_query = found, attempt_query
                            logger.debug(f"Tidal '{attempt_query}' returned {len(found)} tracks, "
                                         f"none titled like the song: trying the next wording")
                            await asyncio.sleep(0.1)
                            continue
                        else:
                            tidal_tracks = found
                            successful_query = attempt_query
                            break

                    if attempt_idx < len(queries_to_try) - 1:
                        logger.debug(f"Tidal returned 0 results for '{attempt_query}' — trying shortened variant")
                        await asyncio.sleep(0.1)
                except Exception as e:
                    last_error = e
                    logger.debug(f"Tidal search attempt {attempt_idx + 1} failed: {e}")
                    if _classify_tidal_pushback(str(e)):
                        _log_tidal_download_pushback('search', exc=e)

            if not tidal_tracks and loose_tracks:
                tidal_tracks, successful_query = loose_tracks, loose_query
            if not tidal_tracks:
                if last_error is not None:
                    import traceback
                    tb_str = ''.join(traceback.format_exception(
                        type(last_error), last_error, last_error.__traceback__
                    ))
                    logger.error(
                        f"Tidal search failed after {len(queries_to_try)} attempts: {last_error}\n{tb_str}"
                    )
                elif any_fallback_filtered_out:
                    logger.warning(
                        f"No Tidal results for '{query}' — fallbacks found broader matches but "
                        f"none preserved required qualifiers {required_qualifiers}"
                    )
                else:
                    logger.warning(f"No Tidal results for: {query}")
                return ([], [])

            if successful_query and successful_query != query:
                logger.info(f"Tidal fallback query succeeded: '{successful_query}' (original: '{query}')")

            quality_key = quality_tier_for_source('tidal', default='lossless')
            quality_info = QUALITY_MAP.get(quality_key, QUALITY_MAP['lossless'])
            # Stamp the configured tier (what will actually be downloaded) so
            # the global ranker sees real sample_rate/bit_depth.
            tier_quality = quality_from_tidal_tier(quality_key)

            track_results = []
            for track in tidal_tracks:
                try:
                    track_result = self._tidal_to_track_result(track, quality_info)
                    # the tier this track is really offered in, not just the
                    # configured one (a 16-bit album read as 24/96, #2443)
                    track_result.set_quality(self._real_quality(quality_key, track, tier_quality))
                    track_results.append(track_result)
                except Exception as e:
                    logger.debug(f"Skipping track conversion error: {e}")

            logger.info(f"Found {len(track_results)} Tidal tracks")
            return (track_results, [])

        except Exception as e:
            logger.error(f"Tidal search orchestration failed: {e}")
            import traceback
            traceback.print_exc()
            return ([], [])

    @staticmethod
    def _real_quality(quality_key: str, track, fallback):
        try:
            from core.tidal_album_match import effective_tier
            return quality_from_tidal_tier(effective_tier(quality_key, track))
        except Exception:  # noqa: BLE001 - the configured tier, as before
            return fallback

    _ALBUM_TTL = 1800.0
    _ALBUM_MISS_TTL = 600.0

    def _album_tracks(self, artist: str, album: str, expected: Optional[int]):
        """(album, its tracks) for the release asked for, or (None, []).
        one album search and one track list per album per half hour: an
        18-track album asks tidal twice, not 18 times. a miss is kept ten
        minutes so the album's other songs don't each search for it again"""
        from core.tidal_album_match import album_key, norm, pick_album
        key = (norm(artist), album_key(album))
        now = time.monotonic()
        cache = self.__dict__.setdefault("_album_cache", {})
        hit = cache.get(key)
        if hit and now - hit[0] < (self._ALBUM_TTL if hit[1] is not None else self._ALBUM_MISS_TTL):
            return hit[1], hit[2]
        found_album, tracks = None, []
        _record_download_request()
        results = self.session.search(f"{artist} {album}", models=[tidalapi.album.Album], limit=10)
        albums = results.get('albums', []) if isinstance(results, dict) else []
        found_album = pick_album(albums, artist, album, expected)
        if found_album is not None:
            _record_download_request()
            tracks = list(found_album.tracks() or [])
        cache[key] = (now, found_album, tracks)
        return found_album, tracks

    async def _track_from_album(self) -> Optional[TrackResult]:
        """the song taken from its own album on tidal, by exact id (#2443).
        None (and the text search runs) when the hint names no album, the
        album isn't on tidal or isn't clearly the one asked for, or the song
        isn't on it"""
        from core.downloads.track_hint import current_track_hint
        from core.tidal_album_match import pick_track
        hint = current_track_hint() or {}
        # only for an album download: one album lookup then serves all its
        # songs. a single song from a playlist keeps the one search it had
        if not hint.get("album_download"):
            return None
        title = str(hint.get("title") or "").strip()
        album = str(hint.get("album_name") or hint.get("album") or "").strip()
        artist = str(hint.get("album_artist") or hint.get("artist") or "").strip()
        if not (artist and album and title):
            return None
        try:
            found_album, tracks = await run_blocking(
                self._album_tracks, artist, album, hint.get("album_tracks"))
        except Exception as exc:  # noqa: BLE001 - the text search still runs
            logger.debug(f"Tidal album lookup failed for {artist} - {album}: {exc}")
            if _classify_tidal_pushback(str(exc)):
                _log_tidal_download_pushback('album search', exc=exc)
            return None
        if found_album is None:
            logger.info(f"Tidal: no album '{album}' by {artist}, searching for '{title}' instead")
            return None
        track = pick_track(tracks, title, duration_ms=hint.get("duration_ms") or None,
                           isrc=hint.get("isrc"), track_number=hint.get("track_number"))
        if track is None:
            logger.info(f"Tidal: '{title}' isn't on '{found_album.name}' ({len(tracks)} tracks), "
                        f"searching for it instead")
            return None
        quality_key = quality_tier_for_source('tidal', default='lossless')
        quality_info = QUALITY_MAP.get(quality_key, QUALITY_MAP['lossless'])
        result = self._tidal_to_track_result(track, quality_info)
        result.set_quality(self._real_quality(quality_key, track, quality_from_tidal_tier(quality_key)))
        logger.info(f"Tidal: took '{title}' from the album '{found_album.name}' "
                    f"(track {getattr(track, 'track_num', '?')}, id {track.id}) instead of searching")
        return result

    def _tidal_to_track_result(self, track, quality_info: dict) -> TrackResult:
        artist_name = track.artist.name if track.artist else 'Unknown Artist'
        title = track.name or 'Unknown Title'
        # Tidal keeps remix/live/edition qualifiers in a separate `version`
        # attribute (e.g. name="Emerge", version="Junkie XL Remix"). The
        # matcher only scores `title`, so without folding the version in,
        # every remix/live/edit candidate presents as the bare base track
        # and MusicMatchingEngine's strict version check rejects it against
        # a "... (Junkie XL Remix)" request. Append the version (unless it's
        # already in the name) so the candidate title is the full
        # "Title (Version)".
        version = getattr(track, 'version', None)
        if version and version.strip() and version.strip().lower() not in title.lower():
            title = f"{title} ({version.strip()})"
        album_name = track.album.name if track.album else None

        duration_ms = int(track.duration * 1000) if track.duration else None

        display_name = f"{artist_name} - {title}"
        filename = f"{track.id}||{display_name}"

        track_result = TrackResult(
            username='tidal',
            filename=filename,
            size=0,
            bitrate=quality_info.get('bitrate'),
            duration=duration_ms,
            quality=quality_info.get('codec', 'flac'),
            free_upload_slots=999,
            upload_speed=999999,
            queue_length=0,
            artist=artist_name,
            title=title,
            album=album_name,
            track_number=track.track_num,
            _source_metadata={
                'source': 'tidal',
                'track_id': track.id,
                'artist_id': track.artist.id if track.artist else None,
                'isrc': track.isrc or None,
                'bpm': track.bpm if track.bpm and track.bpm > 0 else None,
                'copyright': track.copyright or None,
            },
        )

        return track_result

    def _parse_hls_playlist(self, text: str, playlist_url: str):
        init_uri = None
        segment_uris = []
        variant_uri = None

        lines = [line.strip() for line in text.splitlines() if line.strip()]

        for index, line in enumerate(lines):
            if line.startswith('#EXTM3U'):
                continue

            if line.startswith('#EXT-X-STREAM-INF'):
                for next_line in lines[index + 1:]:
                    if not next_line.startswith('#'):
                        variant_uri = urljoin(playlist_url, next_line)
                        break
                break

            if line.startswith('#EXT-X-MAP'):
                match = HLS_MAP_TAG_RE.search(line)
                if match:
                    init_uri = match.group(1)
                continue

            if line.startswith('#'):
                continue

            segment_uris.append(urljoin(playlist_url, line))

        if variant_uri:
            return None, [variant_uri]

        if not segment_uris:
            raise ValueError('No segment URIs found in the HLS playlist')

        if init_uri:
            init_uri = urljoin(playlist_url, init_uri)

        return init_uri, segment_uris

    # Tidal aggressively rate-limits the trackManifests endpoint. When a
    # batch fans out, a bare request fails 429 instantly, the quality tier is
    # burned, the track is re-queued, and the retry hammers again — a
    # self-amplifying storm (thousands of 429s, downloads stalled, only the
    # lowest tier squeaking through). Honour the server's Retry-After (or back
    # off exponentially) so downloads pace themselves to whatever rate Tidal
    # allows instead of slamming the wall and instant-failing.
    _MANIFEST_MAX_RETRIES = 5
    _MANIFEST_BACKOFF_BASE = 2.0   # seconds → 2, 4, 8, 16, 32 (capped)
    _MANIFEST_BACKOFF_CAP = 30.0

    @classmethod
    def _retry_after_seconds(cls, response, attempt: int) -> float:
        """Backoff delay for a rate-limited response: honour a numeric
        Retry-After header when present, else exponential backoff (capped)."""
        retry_after = response.headers.get('Retry-After') if response is not None else None
        if retry_after:
            try:
                return min(max(float(retry_after), 0.0), cls._MANIFEST_BACKOFF_CAP)
            except (TypeError, ValueError):
                pass
        return min(cls._MANIFEST_BACKOFF_BASE * (2 ** attempt), cls._MANIFEST_BACKOFF_CAP)

    def _sleep_with_shutdown(self, delay: float) -> bool:
        """Sleep up to `delay` seconds in small slices. Returns True if a
        shutdown was requested mid-sleep so the caller can bail early."""
        slept = 0.0
        while slept < delay:
            if self.shutdown_check and self.shutdown_check():
                return True
            chunk = min(0.5, delay - slept)
            time.sleep(chunk)
            slept += chunk
        return False

    def _get_with_rate_limit_retry(self, url: str, *, params=None, headers=None,
                                   timeout: int = 20):
        """HTTP GET that backs off and retries on 429 (and transient 5xx),
        honouring Retry-After. Returns the final Response (the caller still
        calls raise_for_status); a persistent rate-limit after all retries
        returns the last 429 response so existing error handling applies."""
        response = None
        for attempt in range(self._MANIFEST_MAX_RETRIES + 1):
            _record_download_request()
            response = http_requests.get(url, params=params, headers=headers, timeout=timeout)
            # 401/403 is Tidal deauthing / anti-bot-challenging the download
            # session — the "bot-like behavior" + captcha users report. Log it
            # loudly with the request-rate snapshot, then return unchanged so the
            # caller's raise_for_status path behaves exactly as before.
            if response.status_code in (401, 403):
                _log_tidal_download_pushback('manifest', status=response.status_code,
                                             body=_safe_response_body(response))
                return response
            if response.status_code != 429 and response.status_code < 500:
                return response
            if attempt >= self._MANIFEST_MAX_RETRIES:
                if response.status_code == 429:
                    _log_tidal_download_pushback('manifest', status=429,
                                                 body=_safe_response_body(response))
                return response
            delay = self._retry_after_seconds(response, attempt)
            logger.warning(
                f"Tidal returned {response.status_code} on manifest fetch — backing off "
                f"{delay:.1f}s (attempt {attempt + 1}/{self._MANIFEST_MAX_RETRIES}); "
                f"{_download_request_rate(10.0)} download req in last 10s, "
                f"{_download_request_rate(60.0)} in last 60s")
            if self._sleep_with_shutdown(delay):
                return response
        return response

    def _get_hls_manifest(self, track_id: int, quality: str = 'lossless') -> Optional[Dict]:
        q_info = HLS_QUALITY_MAP.get(quality, HLS_QUALITY_MAP['lossless'])
        formats = q_info['formats']

        access_token = self.session.access_token
        if not access_token:
            logger.error("No Tidal access token available")
            return None

        url = f"https://openapi.tidal.com/v2/trackManifests/{track_id}"
        params = [
            ('adaptive', 'true'),
            ('manifestType', 'HLS'),
            ('uriScheme', 'HTTPS'),
            ('usage', 'DOWNLOAD'),
        ]
        for fmt in formats:
            params.append(('formats', fmt))

        headers = {
            'Authorization': f'Bearer {access_token}',
            'Accept': 'application/vnd.api+json',
        }

        try:
            response = self._get_with_rate_limit_retry(url, params=params, headers=headers, timeout=20)
            response.raise_for_status()
            data = response.json()
        except http_requests.HTTPError as e:
            logger.warning(f"Failed to fetch HLS manifest for track {track_id}: {e}")
            return None
        except Exception as e:
            logger.warning(f"Failed to fetch HLS manifest for track {track_id}: {e}")
            return None

        try:
            attrs = data.get('data', {}).get('attributes', {})
            uri = attrs.get('uri')
        except (AttributeError, KeyError) as e:
            logger.warning(f"Failed to extract playlist URI from manifest response for track {track_id}: {e}")
            return None

        if not uri:
            logger.warning(f"No playlist URI in manifest for track {track_id}")
            return None

        try:
            playlist_resp = http_requests.get(uri, allow_redirects=True, timeout=30)
            playlist_resp.raise_for_status()
            playlist_text = playlist_resp.text
        except Exception as e:
            logger.warning(f"Failed to fetch HLS playlist for track {track_id}: {e}")
            return None

        try:
            init_uri, segment_uris = self._parse_hls_playlist(playlist_text, uri)
        except ValueError as e:
            logger.warning(f"Failed to parse HLS playlist for track {track_id}: {e}")
            return None

        if '#EXT-X-STREAM-INF' in playlist_text and segment_uris:
            playlist_uri = segment_uris[0]
            try:
                logger.debug(f"Detected master HLS playlist, following variant: {playlist_uri}")
                variant_resp = http_requests.get(playlist_uri, allow_redirects=True, timeout=30)
                variant_resp.raise_for_status()
                variant_text = variant_resp.text
                init_uri, segment_uris = self._parse_hls_playlist(variant_text, playlist_uri)
                playlist_text = variant_text
            except Exception as e:
                logger.warning(f"Failed to fetch variant playlist for track {track_id}: {e}")
                return None

        if self._is_preview(track_id, attrs, playlist_text):
            return {'preview': True, 'segment_uris': []}

        if init_uri:
            logger.info(f"Tidal HLS manifest for track {track_id}: "
                        f"init segment + {len(segment_uris)} segments ({quality})")
        else:
            logger.info(f"Tidal HLS manifest for track {track_id}: "
                        f"{len(segment_uris)} segments ({quality})")

        return {
            'init_uri': init_uri,
            'segment_uris': segment_uris,
            'extension': QUALITY_MAP.get(quality, {}).get('extension', 'flac'),
            'codec': QUALITY_MAP.get(quality, {}).get('codec', 'flac'),
            'quality': quality,
        }

    def _is_preview(self, track_id: int, attrs: Dict, playlist_text: str) -> bool:
        """Tidal offers only the 30 second sample of this track: it says so, or
        the playlist is that short and the track is not. Downloaded, it failed
        the length check and went to quarantine, once for every candidate."""
        if str(attrs.get('trackPresentation') or '').upper() == 'PREVIEW':
            return True
        from core.hifi_client import hls_total_seconds, is_preview_playlist
        seconds = hls_total_seconds(playlist_text)
        if not 0 < seconds <= _PREVIEW_MAX_SECONDS:
            return False
        try:
            return is_preview_playlist(seconds, float(self.session.track(track_id).duration or 0))
        except Exception as e:  # noqa: BLE001 - unknown length: the import checks it
            logger.debug(f"Tidal track {track_id}: length not read: {e}")
            return False

    def _demux_flac(self, input_path: Path, output_path: Path) -> None:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            tools_dir = Path(__file__).parent.parent / 'tools'
            ffmpeg_candidate = tools_dir / ('ffmpeg.exe' if os.name == 'nt' else 'ffmpeg')
            if ffmpeg_candidate.exists():
                ffmpeg = str(ffmpeg_candidate)
            else:
                raise RuntimeError('ffmpeg is required to demux FLAC from MP4. Install ffmpeg and retry.')

        try:
            result = subprocess.run(
                [
                    ffmpeg,
                    '-y',
                    '-hide_banner',
                    '-loglevel', 'error',
                    '-i', str(input_path),
                    '-map', '0:a:0',
                    '-c', 'copy',
                    str(output_path),
                ],
                check=True,
                capture_output=True,
                text=True, encoding='utf-8', errors='replace',
            )
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(
                f'ffmpeg failed while demuxing {input_path} -> {output_path}: '
                f'{exc.returncode}\n{exc.stderr}'
            ) from exc

    async def download(self, username: str, filename: str, file_size: int = 0) -> Optional[str]:
        if '||' not in filename:
            logger.error(f"Invalid filename format: {filename}")
            return None
        if self._engine is None:
            # Raise rather than return None so the orchestrator's
            # download_with_fallback surfaces a real warning + tries
            # the next source. Returning None silently dropped the
            # download with no user feedback (per JohnBaumb).
            raise RuntimeError("Tidal client has no engine reference — cannot dispatch download")

        track_id_str, display_name = filename.split('||', 1)
        try:
            track_id = int(track_id_str)
        except ValueError:
            logger.error(f"Invalid Tidal track ID: {track_id_str}")
            return None

        logger.info(f"Starting Tidal download: {display_name}")

        return self._engine.worker.dispatch(
            source_name='tidal',
            target_id=track_id,
            display_name=display_name,
            original_filename=filename,
            impl_callable=self._download_sync,
            extra_record_fields={
                'track_id': track_id,
                'display_name': display_name,
            },
        )

    def _download_sync(self, download_id: str, track_id: int, display_name: str) -> Optional[str]:
        if not self.session or not self.session.check_login():
            logger.error("Tidal session not authenticated")
            return None

        quality_key = quality_tier_for_source('tidal', default='lossless')
        chain = ['hires', 'lossless', 'high', 'low']
        start = chain.index(quality_key) if quality_key in chain else 1
        allow_fallback = config_manager.get('tidal_download.allow_fallback', True)
        chain = chain[start:] if allow_fallback else [quality_key]

        MIN_AUDIO_SIZE = 100 * 1024

        for q_key in chain:
            if self.shutdown_check and self.shutdown_check():
                logger.info("Shutdown detected, aborting Tidal download")
                return None

            manifest_info = self._get_hls_manifest(track_id, quality=q_key)
            if manifest_info and manifest_info.get('preview'):
                # the same in every quality
                logger.warning(f"Tidal only has a preview of '{display_name}', not downloading it")
                return None
            if not manifest_info or not manifest_info.get('segment_uris'):
                logger.warning(f"No HLS manifest at quality {q_key}, trying next")
                continue

            extension = manifest_info['extension']
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', display_name)
            out_filename = f"{safe_name}.{extension}"
            from core.downloads.own_path import own_download_path
            out_path = own_download_path(self.download_path / out_filename, download_id)

            is_flac = q_key in ('hires', 'lossless')
            intermediate_path = out_path.with_suffix('.m4a') if is_flac else out_path

            try:
                init_uri = manifest_info.get('init_uri')
                segment_uris = manifest_info['segment_uris']
                total_segments = len(segment_uris) + (1 if init_uri else 0)

                logger.info(f"Downloading from Tidal ({q_key}): {out_filename} "
                            f"({total_segments} segments)")

                downloaded = 0
                speed_start = time.time()
                segments_completed = 0

                if self._engine is not None:
                    self._engine.update_record('tidal', download_id, {'size': 0})

                with intermediate_path.open('wb') as output_file:
                    if init_uri:
                        if self.shutdown_check and self.shutdown_check():
                            logger.info("Shutdown detected, aborting Tidal download")
                            intermediate_path.unlink(missing_ok=True)
                            return None

                        logger.debug(f"Downloading init segment: {init_uri}")
                        init_data = self._download_segment_with_retry(init_uri)
                        output_file.write(init_data)
                        downloaded += len(init_data)
                        segments_completed += 1

                        self._update_download_progress(download_id, downloaded,
                                                       segments_completed, total_segments, speed_start)

                    for segment_url in segment_uris:
                        if self.shutdown_check and self.shutdown_check():
                            logger.info("Shutdown detected, aborting Tidal download")
                            intermediate_path.unlink(missing_ok=True)
                            return None

                        segment_data = self._download_segment_with_retry(segment_url)
                        output_file.write(segment_data)
                        downloaded += len(segment_data)
                        segments_completed += 1

                        self._update_download_progress(download_id, downloaded,
                                                       segments_completed, total_segments, speed_start)

            except Exception as e:
                logger.warning(f"Download failed at quality {q_key}: {e}")
                intermediate_path.unlink(missing_ok=True)
                continue

            if downloaded < MIN_AUDIO_SIZE:
                logger.warning(f"File too small at {q_key} ({downloaded} bytes), trying next")
                intermediate_path.unlink(missing_ok=True)
                continue

            try:
                if is_flac:
                    logger.info(f"Demuxing FLAC from MP4 container: {intermediate_path} -> {out_path}")
                    self._demux_flac(intermediate_path, out_path)
                    intermediate_path.unlink(missing_ok=True)
                    final_size = out_path.stat().st_size if out_path.exists() else 0
                else:
                    # streamed AAC reads 0:00 and won't seek until it's a plain MP4
                    from core.downloads.mp4_remux import remux_to_plain_mp4
                    remux_to_plain_mp4(intermediate_path, _ffmpeg_path())
                    final_size = intermediate_path.stat().st_size if intermediate_path.exists() else 0

                if final_size < MIN_AUDIO_SIZE:
                    logger.warning(f"Final file too small after processing at {q_key} "
                                   f"({final_size} bytes), trying next")
                    out_path.unlink(missing_ok=True)
                    continue

                logger.info(f"Tidal download complete ({q_key}): {out_path} "
                            f"({final_size / (1024*1024):.1f} MB)")
                return str(out_path)

            except Exception as e:
                logger.warning(f"Post-processing failed at quality {q_key}: {e}")
                out_path.unlink(missing_ok=True)
                intermediate_path.unlink(missing_ok=True)
                continue

        logger.error(f"All quality tiers exhausted for '{display_name}'")
        return None

    def _download_segment_with_retry(self, url: str) -> bytes:
        """Download a single HLS segment with 3 retries and 2s fixed backoff."""
        last_error = None
        for attempt in range(4):
            try:
                resp = http_requests.get(url, allow_redirects=True, timeout=30)
                resp.raise_for_status()
                return resp.content
            except http_requests.exceptions.HTTPError as e:
                status = e.response.status_code if e.response is not None else 0
                if 400 <= status < 500:
                    raise
                last_error = e
            except (http_requests.exceptions.Timeout,
                    http_requests.exceptions.ConnectionError) as e:
                last_error = e

            if attempt < 3:
                if self.shutdown_check and self.shutdown_check():
                    raise RuntimeError("Shutdown requested")
                logger.warning(f"Tidal segment download failed (attempt {attempt + 1}/4), "
                              f"retrying in 2s: {url}")
                time.sleep(2)

        raise last_error

    def _update_download_progress(self, download_id: str, downloaded: int,
                                  segments_completed: int, total_segments: int,
                                  speed_start: float):
        if self._engine is None:
            return
        record = self._engine.get_record('tidal', download_id)
        if record is None:
            return

        now = time.time()
        elapsed_total = now - speed_start
        speed = int(downloaded / elapsed_total) if elapsed_total > 0 else 0

        progress = record.get('progress', 0.0)
        if total_segments > 0:
            progress = round(min((segments_completed / total_segments) * 100, 99.9), 1)

        time_remaining = None
        if speed > 0:
            remaining_bytes = downloaded * (total_segments / max(segments_completed, 1)) - downloaded
            if remaining_bytes > 0:
                time_remaining = int(remaining_bytes / speed)

        self._engine.update_record('tidal', download_id, {
            'transferred': downloaded,
            'speed': speed,
            'progress': progress,
            'time_remaining': time_remaining,
        })

    def _record_to_status(self, record):
        return DownloadStatus(
            id=record['id'],
            filename=record['filename'],
            username=record['username'],
            state=record['state'],
            progress=record['progress'],
            size=record.get('size', 0),
            transferred=record.get('transferred', 0),
            speed=record.get('speed', 0),
            time_remaining=record.get('time_remaining'),
            file_path=record.get('file_path'),
            error=record.get('error'),
        )

    async def get_all_downloads(self) -> List[DownloadStatus]:
        if self._engine is None:
            return []
        return [
            self._record_to_status(record)
            for record in self._engine.iter_records_for_source('tidal')
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record('tidal', download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(self, download_id: str, username: str = None, remove: bool = False) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record('tidal', download_id) is None:
            logger.warning(f"Tidal download {download_id} not found")
            return False
        self._engine.update_record('tidal', download_id, {'state': 'Cancelled'})
        logger.info(f"Marked Tidal download {download_id} as cancelled")
        if remove:
            self._engine.remove_record('tidal', download_id)
            logger.info(f"Removed Tidal download {download_id} from queue")
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        try:
            terminal = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}
            for record in list(self._engine.iter_records_for_source('tidal')):
                if record.get('state') in terminal:
                    self._engine.remove_record('tidal', record['id'])
            return True
        except Exception as e:
            logger.error(f"Error clearing downloads: {e}")
            return False
