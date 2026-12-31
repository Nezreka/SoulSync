"""
Qobuz Download Client
Alternative music download source using Qobuz's API.

This client provides:
- Qobuz search with metadata
- Email/password authentication
- Hi-Res/Lossless/MP3 quality audio downloads
- Drop-in replacement compatible with Soulseek interface

Requires a paid Qobuz subscription.
"""

import os
import re
import hashlib
import time
import uuid
import threading
import base64
from typing import List, Optional, Dict, Any, Tuple
from pathlib import Path

import requests as http_requests

from utils.logging_config import get_logger
from core.settings import config_manager
from core.async_utils import run_blocking

# Import Soulseek data structures for drop-in replacement compatibility
from core.playlists import source_state
from core.playlists.account_lists import ListUnavailable, account_mark
from core.download_plugins.types import TrackResult, AlbumResult, DownloadStatus
from core.quality.source_map import quality_from_qobuz, quality_tier_for_source

logger = get_logger("qobuz_client")

QOBUZ_API_BASE = "https://www.qobuz.com/api.json/0.2/"

# ── Module-level rate limiting (shared across ALL QobuzClient instances) ──
_qobuz_api_lock = threading.Lock()
_qobuz_last_api_call = 0.0
_QOBUZ_MIN_INTERVAL = 1.0  # 1 request/sec (60/min, matches streamrip default)

# Global rate limit ban state (like Spotify's pattern)
_qobuz_rate_limit_until = 0.0
_qobuz_rate_limit_lock = threading.Lock()


def _qobuz_throttle():
    """Enforce minimum interval between Qobuz API calls across all instances."""
    global _qobuz_last_api_call
    with _qobuz_api_lock:
        now = time.time()
        elapsed = now - _qobuz_last_api_call
        if elapsed < _QOBUZ_MIN_INTERVAL:
            time.sleep(_QOBUZ_MIN_INTERVAL - elapsed)
        _qobuz_last_api_call = time.time()

    from core.api_call_tracker import api_call_tracker
    api_call_tracker.record_call('qobuz')


def _qobuz_set_rate_limit(retry_after: float = 60.0):
    """Set a global rate limit ban for all Qobuz instances."""
    global _qobuz_rate_limit_until
    with _qobuz_rate_limit_lock:
        _qobuz_rate_limit_until = time.time() + retry_after
        logger.warning(f"Qobuz global rate limit set for {retry_after}s")


def _qobuz_is_rate_limited() -> bool:
    """Check if Qobuz is currently rate limited."""
    with _qobuz_rate_limit_lock:
        return time.time() < _qobuz_rate_limit_until

# Quality tier definitions (format_id values)
QOBUZ_QUALITY_MAP = {
    'mp3': {
        'format_id': 5,
        'label': 'MP3 320kbps',
        'extension': 'mp3',
        'bitrate': 320,
        'codec': 'mp3',
    },
    'lossless': {
        'format_id': 6,
        'label': 'FLAC 16-bit/44.1kHz (CD)',
        'extension': 'flac',
        'bitrate': 1411,
        'codec': 'flac',
    },
    'hires': {
        'format_id': 7,
        'label': 'FLAC 24-bit/96kHz (Hi-Res)',
        'extension': 'flac',
        'bitrate': 4608,
        'codec': 'flac',
    },
    'hires_max': {
        'format_id': 27,
        'label': 'FLAC 24-bit/192kHz (Hi-Res Max)',
        'extension': 'flac',
        'bitrate': 9216,
        'codec': 'flac',
    },
}


from core.download_plugins.base import DownloadSourcePlugin


class QobuzClient(DownloadSourcePlugin):
    """
    Qobuz download client using Qobuz REST API.
    Provides search, matching, and download capabilities as a drop-in alternative to Soulseek/YouTube/Tidal.
    """

    # where its session is kept. the login that only plays has its own
    # (core/player/own_services.py)
    SESSION_KEY = 'qobuz.session'

    def __init__(self, download_path: str = None):
        # Use Soulseek download path for consistency (post-processing expects files here)
        if download_path is None:
            download_path = config_manager.get('soulseek.download_path', './downloads')

        self.download_path = Path(download_path)
        try:
            self.download_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning(f"Could not verify download path {self.download_path}: {e}")

        logger.info(f"Qobuz client using download path: {self.download_path}")

        # Callback for shutdown check
        self.shutdown_check = None

        # HTTP session
        self.session = http_requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) Gecko/20100101 Firefox/120.0',
        })

        # Auth state
        self.app_id: Optional[str] = None
        self.app_secret: Optional[str] = None
        self.user_auth_token: Optional[str] = None
        self.user_info: Optional[Dict] = None
        self._auth_error: Optional[str] = None

        # Engine reference is populated by set_engine() at registration
        # time. None until orchestrator wires the registry.
        self._engine = None

        # Try to restore saved session
        self._restore_session()

    def set_engine(self, engine):
        """Engine callback — gives the client access to the central
        thread worker + state store. Engine calls this during
        ``register_plugin`` if the plugin defines it."""
        self._engine = engine

    def set_shutdown_check(self, check_callable):
        """Set a callback function to check for system shutdown"""
        self.shutdown_check = check_callable

    # ===================== Auth =====================

    def _restore_session(self):
        """Try to restore saved session from config."""
        from core.boot_phase import is_boot_phase

        saved = config_manager.get(self.SESSION_KEY, {}) or {}
        app_id = saved.get('app_id', '')
        app_secret = saved.get('app_secret', '')
        user_auth_token = saved.get('user_auth_token', '')

        if app_id and app_secret and user_auth_token:
            self.app_id = app_id
            self.app_secret = app_secret
            self.user_auth_token = user_auth_token
            self.session.headers.update({
                'X-App-Id': self.app_id,
                'X-User-Auth-Token': self.user_auth_token,
            })

            if is_boot_phase():
                logger.info("Loaded Qobuz session from config (verification deferred until after boot)")
                return

            # Verify the token is still valid
            try:
                resp = self.session.get(
                    QOBUZ_API_BASE + 'user/get',
                    params={'user_id': 'me'},
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    self.user_info = data
                    logger.info(f"Restored Qobuz session for user: {data.get('display_name', data.get('email', 'unknown'))}")
                    return
                else:
                    logger.warning(f"Saved Qobuz session invalid (HTTP {resp.status_code})")
            except Exception as e:
                logger.warning(f"Could not verify saved Qobuz session: {e}")

            # Token invalid, clear it
            self.user_auth_token = None
            self.session.headers.pop('X-User-Auth-Token', None)

    def _save_session(self):
        """Persist session to config."""
        config_manager.set(self.SESSION_KEY, {
            'app_id': self.app_id or '',
            'app_secret': self.app_secret or '',
            'user_auth_token': self.user_auth_token or '',
        })

    def _extract_app_credentials(self) -> bool:
        """
        Extract app_id and app_secret from Qobuz web player bundle.

        The secret is obfuscated across three base64 fragments tied to timezone entries:
        1. initialSeed() calls pair a seed with a timezone name
        2. Timezone objects have info and extras fields
        3. Concatenate seed + info + extras, drop last 44 chars, base64 decode

        Returns True if successful.
        """
        try:
            logger.info("Extracting Qobuz app credentials from web player...")

            # Step 1: Fetch login page to find bundle.js URL
            login_page = self.session.get('https://play.qobuz.com/login', timeout=15)
            if login_page.status_code != 200:
                logger.error(f"Could not fetch Qobuz login page: HTTP {login_page.status_code}")
                return False

            # Find bundle.js URL in the HTML
            bundle_pattern = r'<script\s+src="(/resources/\d+\.\d+\.\d+-[a-z]\d+/bundle\.js)"'
            match = re.search(bundle_pattern, login_page.text)
            if not match:
                bundle_pattern = r'<script\s+src="([^"]*bundle[^"]*\.js)"'
                match = re.search(bundle_pattern, login_page.text)

            if not match:
                logger.error("Could not find bundle.js URL in Qobuz login page")
                return False

            bundle_url = 'https://play.qobuz.com' + match.group(1)
            logger.info(f"Found bundle URL: {bundle_url}")

            # Step 2: Download the bundle
            bundle_resp = self.session.get(bundle_url, timeout=30)
            if bundle_resp.status_code != 200:
                logger.error(f"Could not download Qobuz bundle: HTTP {bundle_resp.status_code}")
                return False

            bundle_text = bundle_resp.text

            # Step 3: Extract app_id
            app_id_match = re.search(r'production:\{api:\{appId:"(\d{9})"', bundle_text)
            if not app_id_match:
                app_id_match = re.search(r'app_id\s*[:=]\s*"(\d{9})"', bundle_text)

            if not app_id_match:
                logger.error("Could not extract app_id from Qobuz bundle")
                return False

            self.app_id = app_id_match.group(1)
            logger.info(f"Extracted app_id: {self.app_id}")

            # Step 4: Extract seed + timezone pairs from initialSeed() calls
            from collections import OrderedDict
            seed_timezone_regex = re.compile(
                r'[a-z]\.initialSeed\("(?P<seed>[\w=]+)",\s*window\.utimezone\.(?P<timezone>[a-z]+)\)'
            )

            secrets = OrderedDict()
            for m in seed_timezone_regex.finditer(bundle_text):
                seed = m.group("seed")
                timezone = m.group("timezone")
                secrets[timezone] = [seed]

            if not secrets:
                logger.warning("No initialSeed() calls found in bundle — trying fallback extraction")
                return self._extract_app_credentials_fallback(bundle_text)

            logger.info(f"Found {len(secrets)} seed/timezone pairs: {list(secrets.keys())}")

            # Step 5: Extract info + extras for each timezone
            timezones_pattern = "|".join([tz.capitalize() for tz in secrets.keys()])
            info_extras_regex = re.compile(
                rf'name:"\w+/(?P<timezone>{timezones_pattern})",info:"(?P<info>[\w=]+)",extras:"(?P<extras>[\w=]+)"'
            )

            for m in info_extras_regex.finditer(bundle_text):
                timezone = m.group("timezone").lower()
                info = m.group("info")
                extras = m.group("extras")
                if timezone in secrets:
                    secrets[timezone].extend([info, extras])

            # Step 6: Decode each candidate secret
            # Concatenate 3 fragments, drop last 44 chars, base64 decode
            decoded_secrets = []
            for tz, fragments in secrets.items():
                if len(fragments) != 3:
                    logger.debug(f"Timezone {tz} has {len(fragments)} fragments (need 3), skipping")
                    continue

                combined = "".join(fragments)
                trimmed = combined[:-44]

                try:
                    decoded = base64.b64decode(trimmed).decode("utf-8")
                    if decoded and len(decoded) >= 30:
                        decoded_secrets.append((tz, decoded))
                        logger.debug(f"Decoded candidate secret from {tz}: {decoded[:8]}...")
                except (base64.binascii.Error, UnicodeDecodeError) as e:
                    logger.debug(f"Failed to decode secret from {tz}: {e}")
                    continue

            if not decoded_secrets:
                logger.warning("No valid secrets decoded — trying fallback")
                return self._extract_app_credentials_fallback(bundle_text)

            # Step 7: Validate which secret works by test-signing an API call
            for tz, secret in decoded_secrets:
                if self._test_secret(secret):
                    self.app_secret = secret
                    logger.info(f"Found working app_secret via timezone: {tz}")
                    return True

            logger.error(f"None of {len(decoded_secrets)} decoded secrets passed validation")
            return False

        except Exception as e:
            logger.error(f"Failed to extract Qobuz app credentials: {e}")
            import traceback
            traceback.print_exc()
            return False

    def _extract_app_credentials_fallback(self, bundle_text: str) -> bool:
        """Fallback: try direct hex string extraction from bundle."""
        secret_matches = re.findall(r'["\']([a-f0-9]{32})["\']', bundle_text)
        for secret_candidate in secret_matches:
            if self._test_secret(secret_candidate):
                self.app_secret = secret_candidate
                logger.info("Found working app_secret via direct hex extraction")
                return True

        logger.error("Could not extract working app_secret from Qobuz bundle (all methods exhausted)")
        return False

    def _test_secret(self, secret: str) -> bool:
        """Test if an app_secret works by making a signed stream URL request."""
        if not self.app_id or not secret:
            return False

        try:
            ts = int(time.time())
            # Sign a request for track_id=1 with format_id=27 (same as qobuz-dl validation)
            sig_raw = f"trackgetFileUrlformat_id27intentstreamtrack_id1{ts}{secret}"
            sig = hashlib.md5(sig_raw.encode()).hexdigest()

            resp = self.session.get(
                QOBUZ_API_BASE + 'track/getFileUrl',
                params={
                    'track_id': 1,
                    'format_id': 27,
                    'intent': 'stream',
                    'request_ts': ts,
                    'request_sig': sig,
                },
                headers={'X-App-Id': self.app_id},
                timeout=10,
            )

            # 400 = "Invalid Request Signature" means bad secret
            # 200/401/403 = signature was accepted (just auth/permission issue)
            is_valid = resp.status_code != 400
            if is_valid:
                logger.debug(f"Secret test passed (HTTP {resp.status_code})")
            else:
                logger.debug("Secret test failed (HTTP 400 — invalid signature)")
            return is_valid

        except Exception as e:
            logger.debug(f"Secret test exception: {e}")
            return False

    def login(self, email: str, password: str) -> Dict[str, Any]:
        """
        Login to Qobuz with email/password.

        Returns dict with status info:
            {'status': 'success'|'error', 'message': '...', 'user': {...}}
        """
        self._auth_error = None

        try:
            # Step 1: Extract app credentials if we don't have them
            if not self.app_id or not self.app_secret:
                if not self._extract_app_credentials():
                    self._auth_error = 'Could not extract Qobuz app credentials. Qobuz may have updated their web player.'
                    return {'status': 'error', 'message': self._auth_error}

            # Step 2: Login with email/password
            self.session.headers['X-App-Id'] = self.app_id

            resp = self.session.get(
                QOBUZ_API_BASE + 'user/login',
                params={
                    'email': email,
                    'password': password,
                    'app_id': self.app_id,
                },
                timeout=15,
            )

            if resp.status_code == 401:
                self._auth_error = 'Invalid email or password'
                return {'status': 'error', 'message': self._auth_error}
            elif resp.status_code == 400:
                data = resp.json() if resp.text else {}
                self._auth_error = data.get('message', 'Login failed — check your credentials')
                return {'status': 'error', 'message': self._auth_error}
            elif resp.status_code != 200:
                self._auth_error = f'Qobuz API error (HTTP {resp.status_code})'
                return {'status': 'error', 'message': self._auth_error}

            data = resp.json()

            # Extract user auth token
            self.user_auth_token = data.get('user_auth_token')
            if not self.user_auth_token:
                self._auth_error = 'No auth token in response'
                return {'status': 'error', 'message': self._auth_error}

            self.user_info = data.get('user', {})
            self.session.headers['X-User-Auth-Token'] = self.user_auth_token

            # Check subscription status
            subscription = self.user_info.get('credential', {})
            sub_label = subscription.get('label', 'Unknown')

            # Save session
            self._save_session()

            display_name = self.user_info.get('display_name', self.user_info.get('email', email))
            logger.info(f"Qobuz login successful: {display_name} (plan: {sub_label})")

            return {
                'status': 'success',
                'message': f'Logged in as {display_name}',
                'user': {
                    'display_name': display_name,
                    'subscription': sub_label,
                    'email': self.user_info.get('email', email),
                },
            }

        except Exception as e:
            self._auth_error = str(e)
            logger.error(f"Qobuz login failed: {e}")
            import traceback
            traceback.print_exc()
            return {'status': 'error', 'message': self._auth_error}

    def login_with_token(self, token: str) -> Dict[str, Any]:
        """
        Login to Qobuz with a user_auth_token pasted from the browser.
        Bypasses email/password login (and any CAPTCHA) entirely.
        """
        self._auth_error = None
        try:
            # Step 1: Extract app credentials if we don't have them
            if not self.app_id or not self.app_secret:
                if not self._extract_app_credentials():
                    self._auth_error = 'Could not extract Qobuz app credentials. Qobuz may have updated their web player.'
                    return {'status': 'error', 'message': self._auth_error}

            # Step 2: Set the token and validate it
            self.user_auth_token = token.strip()
            self.session.headers['X-App-Id'] = self.app_id
            self.session.headers['X-User-Auth-Token'] = self.user_auth_token

            resp = self.session.get(
                QOBUZ_API_BASE + 'user/get',
                params={'user_id': 'me'},
                timeout=15,
            )

            if resp.status_code != 200:
                self.user_auth_token = None
                self.session.headers.pop('X-User-Auth-Token', None)
                self._auth_error = f'Invalid token (HTTP {resp.status_code})'
                return {'status': 'error', 'message': self._auth_error}

            data = resp.json()
            self.user_info = data

            # Check subscription
            subscription = data.get('credential', {})
            sub_label = subscription.get('label', 'Unknown')

            # Save session
            self._save_session()

            display_name = data.get('display_name', data.get('email', 'unknown'))
            logger.info(f"Qobuz token login successful: {display_name} (plan: {sub_label})")

            return {
                'status': 'success',
                'message': f'Logged in as {display_name}',
                'user': {
                    'display_name': display_name,
                    'subscription': sub_label,
                    'email': data.get('email', ''),
                },
            }

        except Exception as e:
            self._auth_error = str(e)
            logger.error(f"Qobuz token login failed: {e}")
            return {'status': 'error', 'message': self._auth_error}

    def logout(self):
        """Clear Qobuz session."""
        self.user_auth_token = None
        self.user_info = None
        self.app_id = None
        self.app_secret = None
        self._auth_error = None
        self.session.headers.pop('X-User-Auth-Token', None)
        self.session.headers.pop('X-App-Id', None)
        config_manager.set(self.SESSION_KEY, {})
        logger.info("Qobuz session cleared")

    def reload_credentials(self) -> None:
        """Pull session state from config without making a network probe.

        SoulSync runs two ``QobuzClient`` instances side by side — one wired
        through ``download_orchestrator.client('qobuz')`` for the auth-flow endpoints, and a
        second owned by the enrichment worker for thread safety. When the user
        logs in via ``/api/qobuz/auth/login`` or ``/api/qobuz/auth/token`` only
        the auth-flow instance's in-memory state is updated; the worker's
        instance still believes itself unauthenticated, which is what made the
        dashboard "yellow" indicator and the connection-test step report
        ``Qobuz not authenticated`` even after a successful Connect.

        Call this on the worker's client immediately after a successful login
        (and on logout, to clear) to keep the two instances in lockstep.
        Unlike ``_restore_session`` this does not validate the token over the
        network — the caller has just authenticated, so the token is known
        good.
        """
        saved = config_manager.get(self.SESSION_KEY, {}) or {}
        new_app_id = saved.get('app_id', '') or None
        new_app_secret = saved.get('app_secret', '') or None
        new_token = saved.get('user_auth_token', '') or None

        self.app_id = new_app_id
        self.app_secret = new_app_secret
        self.user_auth_token = new_token

        if new_app_id:
            self.session.headers['X-App-Id'] = new_app_id
        else:
            self.session.headers.pop('X-App-Id', None)

        if new_token:
            self.session.headers['X-User-Auth-Token'] = new_token
        else:
            self.session.headers.pop('X-User-Auth-Token', None)
            self.user_info = None
            self._auth_error = None

    def is_authenticated(self) -> bool:
        """Check if we have a valid Qobuz session."""
        return bool(self.user_auth_token and self.app_id and self.app_secret)

    # ===================== Search =====================

    def is_available(self) -> bool:
        """Check if Qobuz client is available and authenticated."""
        return self.is_authenticated()

    def is_configured(self) -> bool:
        """Check if Qobuz client is configured (matches Soulseek interface)."""
        return self.is_available()

    async def check_connection(self) -> bool:
        """Test if Qobuz is accessible (async, Soulseek-compatible)."""
        try:
            return await run_blocking(self.is_available)
        except Exception as e:
            logger.error(f"Qobuz connection check failed: {e}")
            return False

    def _api_request(self, endpoint: str, params: Dict = None) -> Optional[Dict]:
        """Make an authenticated API request to Qobuz."""
        if not self.is_authenticated():
            logger.warning("Qobuz not authenticated")
            return None

        if _qobuz_is_rate_limited():
            logger.debug(f"Qobuz rate limited, skipping {endpoint}")
            return None

        _qobuz_throttle()

        try:
            resp = self.session.get(
                QOBUZ_API_BASE + endpoint,
                params=params or {},
                # #1056: user override from Settings → Downloads; unset = 15s
                timeout=config_manager.get_source_search_timeout() or 15,
            )

            if resp.status_code == 401:
                logger.warning("Qobuz auth token expired")
                self.user_auth_token = None
                return None
            elif resp.status_code == 429:
                retry_after = float(resp.headers.get('Retry-After', 60))
                _qobuz_set_rate_limit(retry_after)
                return None
            elif resp.status_code != 200:
                self._last_refused_status = resp.status_code
                if endpoint == 'playlist/get':
                    source_state.note_status(resp.status_code)
                # which id was refused: "album/get returned 400" alone can't
                # be chased. ids only, never the signature or tokens
                asked = {k: v for k, v in (params or {}).items()
                         if k.endswith("_id") or k in ("query", "type", "extra")}
                logger.warning(f"Qobuz API error: {endpoint} returned HTTP {resp.status_code} for {asked}")
                return None

            return resp.json()

        except Exception as e:
            logger.error(f"Qobuz API request failed ({endpoint}): {e}")
            return None

    # ── Enrichment API Methods ──

    def search_artists(self, name: str, limit: int = 5) -> List[Dict[str, Any]]:
        """The artists a search finds, Qobuz' best first, as raw dicts."""
        try:
            data = self._api_request('artist/search', {'query': name, 'limit': limit}) or {}
            return (data.get('artists') or {}).get('items') or []
        except Exception as e:
            logger.error(f"Error searching Qobuz artist: {e}")
            return []

    def search_artist(self, name: str):
        """Search for an artist by name. Returns first result as raw dict or None."""
        found = self.search_artists(name, limit=1)
        return found[0] if found else None

    def find_albums(self, artist: str, title: str) -> List[Dict[str, Any]]:
        """the albums Qobuz finds, its best first, as raw dicts"""
        return self._find('album', artist, title)

    def find_tracks(self, artist: str, title: str) -> List[Dict[str, Any]]:
        """the songs Qobuz finds, its best first, as raw dicts"""
        return self._find('track', artist, title)

    def _find(self, kind: str, artist: str, title: str) -> List[Dict[str, Any]]:
        """Its first hit alone was another artist's one time in four (#2974):
        the caller looks through ten. Raises when Qobuz doesn't answer, that
        isn't "nothing found"."""
        data = self._api_request(f'{kind}/search', {
            'query': f"{artist} {title}" if artist else title, 'limit': 10})
        if data is None:
            raise http_requests.RequestException(f"Qobuz did not answer a search for {kind}s"
                                                 + (": rate limit" if _qobuz_is_rate_limited() else ""))
        return [hit for hit in (data.get(f'{kind}s') or {}).get('items') or [] if isinstance(hit, dict)]

    def get_artist(self, artist_id):
        """Get full artist details by Qobuz ID."""
        try:
            data = self._api_request('artist/get', {
                'artist_id': artist_id,
                'extra': 'albums',
            })
            return data
        except Exception as e:
            logger.error(f"Error getting Qobuz artist {artist_id}: {e}")
            return None

    # album/get has always been sent with extra=tracks. Nov 13 2026: on one
    # install every such call came back HTTP 400 (2,900 in six hours, not one
    # album matched in 40 MB of log), and the clients that document the
    # endpoint list only albumsFromSameArtist / focus / focusAll for `extra`,
    # with the tracks in the answer either way. It could not be tried against
    # Qobuz from here, so the old request stays the first one sent: when it is
    # refused with a 400 the plain request is tried once, and whichever shape
    # Qobuz accepts is the one used from then on.
    _album_extra = 'unknown'     # 'unknown' | 'wanted' | 'refused'
    _album_plain_refused = False

    def get_album(self, album_id):
        """Get full album details by Qobuz ID."""
        try:
            cls = type(self)
            if cls._album_extra != 'refused':
                self._last_refused_status = None
                data = self._api_request('album/get', {
                    'album_id': album_id,
                    'extra': 'tracks',
                })
                if data is not None:
                    cls._album_extra = 'wanted'
                    return data
                if (getattr(self, '_last_refused_status', None) != 400
                        or cls._album_extra == 'wanted' or cls._album_plain_refused):
                    return None
            self._last_refused_status = None
            data = self._api_request('album/get', {'album_id': album_id})
            if data is not None:
                if cls._album_extra != 'refused':
                    logger.info("Qobuz refuses album/get with extra=tracks and answers without it; "
                                "asking without it from now on")
                cls._album_extra = 'refused'
            elif cls._album_extra != 'refused' and getattr(self, '_last_refused_status', None) == 400:
                # not the parameter: this album is refused either way
                cls._album_plain_refused = True
            return data
        except Exception as e:
            logger.error(f"Error getting Qobuz album {album_id}: {e}")
            return None

    def get_track(self, track_id):
        """Get full track details by Qobuz ID."""
        try:
            data = self._api_request('track/get', {
                'track_id': track_id,
            })
            return data
        except Exception as e:
            logger.error(f"Error getting Qobuz track {track_id}: {e}")
            return None

    def get_track_result(self, track_id):
        """Fetch ONE track by ID and convert it to a downloadable TrackResult.

        Used when a pasted Qobuz link must inject the EXACT track: a text search
        for an obscure track's name often doesn't surface it at all, so bubbling
        the matching id is a no-op (#932). Returns None on any failure so the
        caller falls back to the text-search path."""
        try:
            track = self.get_track(track_id)
            if not track:
                return None
            quality_key = quality_tier_for_source('qobuz', default='lossless')
            quality_info = QOBUZ_QUALITY_MAP.get(quality_key, QOBUZ_QUALITY_MAP['lossless'])
            # require_streamable=False: this is the exact track the user linked — don't
            # let a missing/absent 'streamable' flag in track/get drop it (#932).
            return self._qobuz_to_track_result(track, quality_info, require_streamable=False)
        except Exception as e:
            logger.debug(f"get_track_result failed for Qobuz {track_id}: {e}")
            return None

    # ===================== Playlists & Favorites =====================
    #
    # Qobuz playlist sync surface — mirrors the Tidal client contract
    # (see core/tidal_client.py:629 + :1227) so the Sync page's
    # per-service handlers can render Qobuz playlists in the same
    # discovery / mirror flow. Returns normalized dicts rather than
    # dataclasses to match the rest of this client's idiom.
    #
    # Favorite Tracks ride on the same `get_playlist()` entry point via
    # the virtual ID below — same pattern as Tidal's COLLECTION_PLAYLIST_ID
    # so sync-services.js can treat favorites as just another playlist
    # card without per-service special-casing.
    QOBUZ_FAVORITES_ID = "qobuz-favorites"
    QOBUZ_FAVORITES_NAME = "Favorite Tracks"
    QOBUZ_FAVORITES_DESCRIPTION = "Your favorited tracks on Qobuz"

    # Page size for paginated playlist + favorite listings. Qobuz caps at
    # 500 per page; 100 is a safe middle ground for responsiveness.
    _PLAYLIST_PAGE_SIZE = 100

    def _normalize_qobuz_playlist(self, p: Dict) -> Dict:
        """Project a Qobuz playlist dict into the shape the Sync page expects."""
        image = p.get('images', []) or []
        image_url = image[0] if image else (p.get('image_rectangle', [None])[0] if p.get('image_rectangle') else None)
        if not image_url:
            image_url = p.get('image', '') or ''
        return {
            'id': str(p.get('id', '')),
            'name': p.get('name', 'Unknown Playlist'),
            'description': p.get('description', '') or '',
            'public': bool(p.get('is_public', False)),
            'track_count': int(p.get('tracks_count', 0) or 0),
            'image_url': image_url,
            'external_urls': {'qobuz': f"https://play.qobuz.com/playlist/{p.get('id', '')}"} if p.get('id') else {},
        }

    def _normalize_qobuz_track(self, t: Dict) -> Dict:
        """Project a Qobuz track dict into the shape the Sync page expects."""
        performer = t.get('performer') or {}
        album = t.get('album') or {}
        album_artist = album.get('artist') or {}

        # Artist names — Qobuz can stash the artist on performer, album.artist,
        # or composer depending on the track. Prefer performer, fall back to
        # album artist, then composer, then "Unknown Artist".
        artist_name = (
            performer.get('name')
            or album_artist.get('name')
            or (t.get('composer') or {}).get('name')
            or 'Unknown Artist'
        )

        album_image = album.get('image') or {}
        image_url = album_image.get('large') or album_image.get('small') or album_image.get('thumbnail') or ''

        return {
            'id': str(t.get('id', '')),
            'name': t.get('title', '') or '',
            'artists': [artist_name],
            'album': album.get('title', '') or '',
            'duration_ms': int(t.get('duration', 0) or 0) * 1000,
            'image_url': image_url,
            'external_urls': {'qobuz': f"https://play.qobuz.com/track/{t.get('id', '')}"} if t.get('id') else {},
            'explicit': bool(t.get('parental_warning', False)),
        }

    def get_user_playlists(self) -> List[Dict[str, Any]]:
        """Fetch the authenticated user's Qobuz playlists.

        Returns metadata only (no tracks) — track lists are fetched
        on-demand via `get_playlist()` when the user selects one.
        Matches the Tidal `get_user_playlists_metadata_only` contract
        so the Sync page renderer can treat both services uniformly.
        raises ListUnavailable unless every page of them came (#3157).
        """
        if not self.is_authenticated():
            logger.warning("Qobuz not authenticated — cannot list playlists")
            return []

        playlists: List[Dict[str, Any]] = []
        offset = 0
        while True:
            data = self._api_request('playlist/getUserPlaylists', {
                'limit': self._PLAYLIST_PAGE_SIZE,
                'offset': offset,
            })
            if not data:
                if not self.is_authenticated():
                    raise ListUnavailable("Qobuz wants you to sign in again, in Settings > Connections.", signed_out=True)
                raise ListUnavailable(
                    "Qobuz got too many requests and doesn't answer for a moment. Your sign-in is fine."
                    if _qobuz_is_rate_limited() else
                    "Qobuz isn't answering at the moment. Your sign-in is kept, try again in a minute.",
                    got=playlists)

            container = data.get('playlists') or {}
            items = container.get('items', []) or []
            if not items:
                break

            for raw in items:
                try:
                    playlists.append(self._normalize_qobuz_playlist(raw))
                except Exception as exc:
                    logger.debug(f"Skipping malformed Qobuz playlist entry: {exc}")

            total = int(container.get('total', len(playlists)) or len(playlists))
            offset += len(items)
            if offset >= total or len(items) < self._PLAYLIST_PAGE_SIZE:
                break

        logger.info(f"Retrieved {len(playlists)} Qobuz user playlists")
        return playlists

    def account_mark(self) -> str:
        """which account is signed in, without asking qobuz"""
        return account_mark(self.user_auth_token)

    def get_playlist(self, playlist_id: str) -> Optional[Dict[str, Any]]:
        """Fetch a Qobuz playlist with its full tracklist.

        Recognizes the virtual ``qobuz-favorites`` ID and dispatches to
        ``get_user_favorite_tracks`` so the Sync page can treat
        favorites as just another playlist card (same pattern as
        Tidal's ``tidal-favorites``).

        Return None if any page fails or ends before its reported total;
        a partial response must not replace an existing mirrored playlist.
        """
        if not self.is_authenticated():
            logger.warning("Qobuz not authenticated — cannot fetch playlist")
            return None

        if str(playlist_id) == self.QOBUZ_FAVORITES_ID:
            tracks = self.get_user_favorite_tracks()
            if tracks is None:
                return None
            return {
                'id': self.QOBUZ_FAVORITES_ID,
                'name': self.QOBUZ_FAVORITES_NAME,
                'description': self.QOBUZ_FAVORITES_DESCRIPTION,
                'public': False,
                'track_count': len(tracks),
                'image_url': '',
                'external_urls': {},
                'tracks': tracks,
            }

        # Paginate tracks ourselves — Qobuz's playlist/get only returns
        # the first ~50 tracks even with limit=500 on some accounts.
        tracks: List[Dict[str, Any]] = []
        offset = 0
        playlist_meta: Optional[Dict] = None
        last_short = False
        while True:
            data = self._api_request('playlist/get', {
                'playlist_id': playlist_id,
                'extra': 'tracks',
                'limit': self._PLAYLIST_PAGE_SIZE,
                'offset': offset,
            })
            if not data:
                logger.warning(f"Qobuz playlist {playlist_id} fetch failed at offset {offset}")
                return None

            if playlist_meta is None:
                playlist_meta = data

            track_container = data.get('tracks') or {}
            items = track_container.get('items', []) or []
            if not items:
                if offset < int(track_container.get('total', offset) or 0) and not last_short:
                    logger.warning(f"Qobuz playlist {playlist_id} ended before its track total at offset {offset}")
                    return None
                if offset < int(track_container.get('total', offset) or 0):
                    # a short page, then an answered empty one: the list ends
                    # here and qobuz's total counts tracks it won't list (gone
                    # from the catalogue). failing here kept the mirror stale
                    # forever, without a word (#2484 review)
                    logger.info(f"Qobuz playlist {playlist_id} lists {offset} of the {track_container.get('total')} "
                                "tracks its total counts; the rest aren't available")
                break

            for raw in items:
                try:
                    tracks.append(self._normalize_qobuz_track(raw))
                except Exception as exc:
                    logger.debug(f"Skipping malformed Qobuz playlist track: {exc}")

            total = int(track_container.get('total', len(tracks)) or len(tracks))
            # a short page that was asked for the end of the list: an empty
            # page after it means the list ends there. a short page mid-list
            # is qobuz's ~50 cap, and an empty one after it is a failure
            last_short = (len(items) < self._PLAYLIST_PAGE_SIZE
                          and offset + self._PLAYLIST_PAGE_SIZE >= total)
            offset += len(items)
            if offset >= total:
                break

        if playlist_meta is None:
            logger.warning(f"Qobuz playlist {playlist_id} not found")
            return None

        normalized = self._normalize_qobuz_playlist(playlist_meta)
        normalized['tracks'] = tracks
        normalized['track_count'] = len(tracks)
        logger.info(f"Retrieved Qobuz playlist '{normalized['name']}' with {len(tracks)} tracks")
        return normalized

    def get_user_favorite_tracks(self, limit: Optional[int] = None) -> Optional[List[Dict[str, Any]]]:
        """Fetch the authenticated user's favorited tracks.

        Mirrors ``TidalClient.get_collection_tracks`` — the Sync page's
        Favorite Tracks card pulls from here on click. By default this
        fetches the full favorites collection so the card count and the
        discovered track list cannot silently diverge. Pass ``limit`` for
        explicit capped callers.

        Return None when unauthenticated or when any requested page fails;
        an empty list represents a successfully fetched empty collection.
        """
        if not self.is_authenticated():
            logger.warning("Qobuz not authenticated — cannot list favorite tracks")
            return None

        tracks: List[Dict[str, Any]] = []
        offset = 0
        last_short = False
        while True:
            page_size = self._PLAYLIST_PAGE_SIZE if limit is None else min(self._PLAYLIST_PAGE_SIZE, limit - len(tracks))
            if page_size <= 0:
                break

            data = self._api_request('favorite/getUserFavorites', {
                'type': 'tracks',
                'limit': page_size,
                'offset': offset,
            })
            if not data:
                logger.warning(f"Qobuz favorite tracks fetch failed at offset {offset}")
                return None

            container = data.get('tracks') or {}
            items = container.get('items', []) or []
            if not items:
                if offset < int(container.get('total', offset) or 0) and not last_short:
                    logger.warning(f"Qobuz favorite tracks ended before their track total at offset {offset}")
                    return None
                if offset < int(container.get('total', offset) or 0):
                    # a short page, then an answered empty one: the end (see get_playlist)
                    logger.info(f"Qobuz favorites list {offset} of the {container.get('total')} tracks "
                                "their total counts; the rest aren't available")
                break

            for raw in items:
                try:
                    tracks.append(self._normalize_qobuz_track(raw))
                except Exception as exc:
                    logger.debug(f"Skipping malformed Qobuz favorite track: {exc}")

            total = int(container.get('total', len(tracks)) or len(tracks))
            last_short = len(items) < page_size and offset + page_size >= total   # see get_playlist
            offset += len(items)
            if offset >= total:
                break
            if limit is not None and len(tracks) >= limit:
                break

        logger.info(f"Retrieved {len(tracks)} Qobuz favorite tracks")
        return tracks

    def get_user_favorite_tracks_count(self) -> int:
        """Cheap track-count lookup for the Favorite Tracks card metadata.

        Mirrors ``TidalClient.get_collection_tracks_count`` — avoids
        fetching the full list just to populate the card's track-count
        chip on the Sync page.
        """
        if not self.is_authenticated():
            return 0
        data = self._api_request('favorite/getUserFavorites', {
            'type': 'tracks',
            'limit': 1,
            'offset': 0,
        })
        if not data:
            return 0
        return int((data.get('tracks') or {}).get('total', 0) or 0)

    async def search(self, query: str, timeout: int = None, progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        """
        Search Qobuz for tracks (async, Soulseek-compatible interface).

        Returns:
            Tuple of (track_results, album_results). Album results always empty.
        """
        if not self.is_available():
            logger.warning("Qobuz not available for search (not authenticated)")
            return ([], [])

        logger.info(f"Searching Qobuz for: {query}")

        try:
            def _search():
                return self._api_request('track/search', {
                    'query': query,
                    'limit': 50,
                })

            data = await run_blocking(_search)

            if not data or 'tracks' not in data:
                logger.warning(f"No Qobuz results for: {query}")
                return ([], [])

            tracks_data = data['tracks'].get('items', [])
            if not tracks_data:
                return ([], [])

            # Get configured quality for display
            quality_key = quality_tier_for_source('qobuz', default='lossless')
            quality_info = QOBUZ_QUALITY_MAP.get(quality_key, QOBUZ_QUALITY_MAP['lossless'])

            track_results = []
            for track in tracks_data:
                try:
                    track_result = self._qobuz_to_track_result(track, quality_info)
                    if track_result:
                        track_results.append(track_result)
                except Exception as e:
                    logger.debug(f"Skipping track conversion error: {e}")

            logger.info(f"Found {len(track_results)} Qobuz tracks")
            return (track_results, [])

        except Exception as e:
            logger.error(f"Qobuz search failed: {e}")
            import traceback
            traceback.print_exc()
            return ([], [])

    def _qobuz_to_track_result(self, track: Dict, quality_info: dict,
                               require_streamable: bool = True) -> Optional[TrackResult]:
        """Convert Qobuz track dict to TrackResult (Soulseek-compatible format).

        ``require_streamable`` gates bulk SEARCH results on the ``streamable`` flag
        (filters noise). For a track the user explicitly pasted a link to, pass
        False: ``track/get`` may omit the flag (which would default-False and wrongly
        drop the exact track they asked for), and they should get to try it (#932)."""
        track_id = track.get('id')
        if not track_id:
            return None

        # Check if track is streamable (skipped for explicit by-id link fetches).
        if require_streamable and not track.get('streamable', False):
            return None

        performer = track.get('performer', {})
        artist_name = performer.get('name', 'Unknown Artist') if isinstance(performer, dict) else str(performer)
        title = track.get('title', 'Unknown Title')

        # Clean up title — Qobuz sometimes appends version info
        version = track.get('version')
        if version and version not in title:
            title = f"{title} ({version})"

        album_data = track.get('album', {})
        album_name = album_data.get('title', None) if isinstance(album_data, dict) else None

        # Duration in milliseconds
        duration_s = track.get('duration')
        duration_ms = int(duration_s * 1000) if duration_s else None

        # Determine actual max quality available for this track
        hires_streamable = track.get('hires_streamable', False)
        max_bit_depth = album_data.get('maximum_bit_depth', 16) if isinstance(album_data, dict) else 16
        max_sample_rate = album_data.get('maximum_sampling_rate', 44.1) if isinstance(album_data, dict) else 44.1

        # Build quality display string
        if hires_streamable and max_bit_depth >= 24:
            actual_quality = f"FLAC {max_bit_depth}-bit/{max_sample_rate}kHz"
            actual_bitrate = quality_info.get('bitrate', 1411)
        else:
            actual_quality = quality_info.get('codec', 'flac')
            actual_bitrate = quality_info.get('bitrate', 1411)

        # Encode track_id in filename (same pattern as YouTube/Tidal: "id||display_name")
        display_name = f"{artist_name} - {title}"
        filename = f"{track_id}||{display_name}"

        # Album cover URL
        album_image = None
        if isinstance(album_data, dict) and album_data.get('image'):
            album_image = album_data['image'].get('large', album_data['image'].get('small'))

        track_result = TrackResult(
            username='qobuz',
            filename=filename,
            size=0,  # Unknown until download
            bitrate=actual_bitrate,
            duration=duration_ms,
            quality=actual_quality,
            free_upload_slots=999,
            upload_speed=999999,
            queue_length=0,
            artist=artist_name,
            title=title,
            album=album_name,
            track_number=track.get('track_number'),
            # Stamp the Qobuz track id so a pasted-link manual search can float the
            # exact track to the top (#932). Without this the bubble never matched
            # and the linked track stayed buried among fuzzy lookalikes.
            _source_metadata={'source': 'qobuz', 'track_id': str(track.get('id') or ''),
                              'isrc': track.get('isrc')},
        )

        # Stamp real API quality so the global ranker sees actual
        # sample_rate/bit_depth. Hi-res only when the track itself is
        # hires-streamable; otherwise it streams as CD-quality FLAC.
        if hires_streamable and max_bit_depth >= 24:
            track_result.set_quality(quality_from_qobuz(max_sample_rate, max_bit_depth))
        else:
            track_result.set_quality(quality_from_qobuz(44.1, 16))

        return track_result

    # ===================== Download =====================

    def _get_stream_url(self, track_id, format_id: int) -> Optional[Dict]:
        """
        Get a signed stream URL for a Qobuz track.

        Returns dict with 'url', 'format_id', 'mime_type', etc. or None.
        """
        if not self.app_secret:
            logger.error("No app_secret available for stream URL signing")
            return None

        if _qobuz_is_rate_limited():
            logger.debug("Qobuz rate limited, skipping stream URL request")
            return None

        _qobuz_throttle()

        ts = str(int(time.time()))
        sig_raw = f"trackgetFileUrlformat_id{format_id}intentstreamtrack_id{track_id}{ts}{self.app_secret}"
        sig = hashlib.md5(sig_raw.encode()).hexdigest()

        try:
            resp = self.session.get(
                QOBUZ_API_BASE + 'track/getFileUrl',
                params={
                    'track_id': str(track_id),
                    'format_id': format_id,
                    'intent': 'stream',
                    'request_ts': ts,
                    'request_sig': sig,
                },
                timeout=15,
            )

            if resp.status_code == 401:
                logger.warning("Qobuz stream URL auth failed — token may be expired")
                return None
            elif resp.status_code == 429:
                retry_after = float(resp.headers.get('Retry-After', 60))
                _qobuz_set_rate_limit(retry_after)
                return None
            elif resp.status_code == 400:
                data = resp.json() if resp.text else {}
                logger.warning(f"Qobuz stream URL rejected: {data.get('message', 'unknown error')}")
                return None
            elif resp.status_code != 200:
                logger.warning(f"Qobuz stream URL failed: HTTP {resp.status_code}")
                return None

            data = resp.json()
            if 'url' not in data:
                logger.warning("No URL in Qobuz stream response")
                return None

            return data

        except Exception as e:
            logger.error(f"Failed to get Qobuz stream URL: {e}")
            return None

    async def download(self, username: str, filename: str, file_size: int = 0) -> Optional[str]:
        """Download a Qobuz track. Delegates to engine.worker which
        spawns the background thread + manages state."""
        if '||' not in filename:
            logger.error(f"Invalid filename format: {filename}")
            return None
        if self._engine is None:
            # Raise rather than return None so the orchestrator's
            # download_with_fallback surfaces a real warning + tries
            # the next source. Returning None silently dropped the
            # download with no user feedback (per JohnBaumb).
            raise RuntimeError("Qobuz client has no engine reference — cannot dispatch download")

        track_id_str, display_name = filename.split('||', 1)
        try:
            track_id = int(track_id_str)
        except ValueError:
            logger.error(f"Invalid Qobuz track ID: {track_id_str}")
            return None

        logger.info(f"Starting Qobuz download: {display_name}")

        return self._engine.worker.dispatch(
            source_name='qobuz',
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
        """
        Synchronous download method (runs in background thread).

        Returns file path if successful, None otherwise.
        """
        if not self.is_authenticated():
            logger.error("Qobuz not authenticated")
            return None

        try:
            # Determine quality
            quality_key = quality_tier_for_source('qobuz', default='lossless')
            quality_info = QOBUZ_QUALITY_MAP.get(quality_key, QOBUZ_QUALITY_MAP['lossless'])

            # Quality fallback chain: hires_max → hires → lossless → mp3
            quality_chain = ['hires_max', 'hires', 'lossless', 'mp3']
            start_idx = quality_chain.index(quality_key) if quality_key in quality_chain else 2
            allow_fallback = config_manager.get('qobuz.allow_fallback', True)
            chain = quality_chain[start_idx:] if allow_fallback else [quality_key]

            stream_data = None
            actual_quality = None
            for q_key in chain:
                q_info = QOBUZ_QUALITY_MAP[q_key]
                stream_data = self._get_stream_url(track_id, q_info['format_id'])
                if stream_data and 'url' in stream_data:
                    actual_quality = q_info
                    logger.info(f"Got Qobuz stream at quality: {q_key} ({q_info['label']})")
                    break
                else:
                    logger.debug(f"Quality {q_key} unavailable, trying next")

            if not stream_data or 'url' not in stream_data:
                logger.error("No Qobuz stream available at any quality")
                return None

            # Qobuz returns sample=True for 30-second previews (no subscription or region-restricted)
            if stream_data.get('sample', False):
                logger.warning(f"Qobuz returned a 30s sample for '{display_name}' — "
                               f"track may require a Qobuz subscription or is region-restricted. Skipping.")
                return None

            download_url = stream_data['url']

            # Determine file extension from stream response
            mime_type = stream_data.get('mime_type', '')
            if 'flac' in mime_type.lower():
                extension = 'flac'
            elif 'mpeg' in mime_type.lower() or 'mp3' in mime_type.lower():
                extension = 'mp3'
            else:
                extension = actual_quality.get('extension', 'flac') if actual_quality else 'flac'

            # Build output filename
            safe_name = re.sub(r'[<>:"/\\|?*]', '_', display_name)
            out_filename = f"{safe_name}.{extension}"
            from core.downloads.own_path import own_download_path
            out_path = own_download_path(self.download_path / out_filename, download_id)

            # Check for shutdown
            if self.shutdown_check and self.shutdown_check():
                logger.info("Server shutting down, aborting Qobuz download")
                return None

            # Download with progress tracking
            logger.info(f"Downloading from Qobuz: {out_filename}")
            response = http_requests.get(download_url, stream=True, timeout=120)
            response.raise_for_status()

            total_size = int(response.headers.get('content-length', 0))
            downloaded = 0
            chunk_size = 64 * 1024  # 64KB chunks
            start_time = time.time()

            if self._engine is not None:
                self._engine.update_record('qobuz', download_id, {'size': total_size})

            with open(out_path, 'wb') as f:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    if not chunk:
                        continue

                    # Check for shutdown or cancellation
                    cancelled = False
                    if self._engine is not None:
                        rec = self._engine.get_record('qobuz', download_id)
                        if rec is not None:
                            cancelled = rec.get('state') == 'Cancelled'
                    if cancelled or (self.shutdown_check and self.shutdown_check()):
                        reason = "cancelled" if cancelled else "server shutting down"
                        logger.info(f"Aborting Qobuz download mid-stream: {reason}")
                        break

                    f.write(chunk)
                    downloaded += len(chunk)

                    # Calculate progress and speed
                    elapsed = time.time() - start_time
                    speed = downloaded / elapsed if elapsed > 0 else 0

                    if total_size > 0:
                        progress = (downloaded / total_size) * 100
                        remaining_bytes = total_size - downloaded
                        time_remaining = remaining_bytes / speed if speed > 0 else None
                    else:
                        progress = 0
                        time_remaining = None

                    if self._engine is not None:
                        self._engine.update_record('qobuz', download_id, {
                            'transferred': downloaded,
                            'progress': round(progress, 1),
                            'speed': int(speed),
                            'time_remaining': time_remaining,
                        })

            # If download was aborted (shutdown/cancel), clean up partial file
            abort_check = False
            if self._engine is not None:
                rec = self._engine.get_record('qobuz', download_id)
                if rec is not None:
                    abort_check = rec.get('state') == 'Cancelled'
            if abort_check or (self.shutdown_check and self.shutdown_check()):
                out_path.unlink(missing_ok=True)
                return None

            # Validate file size (Qobuz streams are DRM-free so this is mainly for network errors)
            MIN_AUDIO_SIZE = 100 * 1024  # 100KB
            if downloaded < MIN_AUDIO_SIZE:
                logger.error(
                    f"Qobuz download too small ({downloaded} bytes) — likely an error. "
                    f"Expected audio file for '{display_name}'. Deleting."
                )
                out_path.unlink(missing_ok=True)
                return None

            # Safety net: detect 30-second samples by checking actual file duration.
            # Qobuz previews are valid audio files (~2-5MB) that pass the size check above.
            try:
                from mutagen import File as MutagenFile
                audio = MutagenFile(str(out_path))
                if audio and audio.info and audio.info.length:
                    duration_s = audio.info.length
                    if duration_s < 35:
                        logger.warning(
                            f"Qobuz download is only {duration_s:.0f}s — likely a 30s sample/preview "
                            f"for '{display_name}'. Deleting."
                        )
                        out_path.unlink(missing_ok=True)
                        return None
            except Exception as e:
                logger.debug(f"Could not check audio duration (non-fatal): {e}")

            final_size = out_path.stat().st_size if out_path.exists() else 0
            logger.info(f"Qobuz download complete: {out_path} ({final_size / (1024*1024):.1f} MB)")
            return str(out_path)

        except Exception as e:
            logger.error(f"Qobuz download failed: {e}")
            import traceback
            traceback.print_exc()
            return None

    # ===================== Status / Cancel / Clear =====================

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
            for record in self._engine.iter_records_for_source('qobuz')
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record('qobuz', download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(self, download_id: str, username: str = None, remove: bool = False) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record('qobuz', download_id) is None:
            logger.warning(f"Qobuz download {download_id} not found")
            return False
        self._engine.update_record('qobuz', download_id, {'state': 'Cancelled'})
        logger.info(f"Marked Qobuz download {download_id} as cancelled")
        if remove:
            self._engine.remove_record('qobuz', download_id)
            logger.info(f"Removed Qobuz download {download_id} from queue")
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        try:
            terminal = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}
            for record in list(self._engine.iter_records_for_source('qobuz')):
                if record.get('state') in terminal:
                    self._engine.remove_record('qobuz', record['id'])
            return True
        except Exception as e:
            logger.error(f"Error clearing downloads: {e}")
            return False
