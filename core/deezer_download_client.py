"""Deezer Download Client — download tracks from Deezer using ARL authentication.

Follows the same interface contract as Tidal, Qobuz, YouTube, and HiFi clients.
Supports FLAC (HiFi subscription), MP3 320 (Premium), and MP3 128 (Free) with
automatic quality fallback.

Authentication: User provides an ARL token (browser cookie from deezer.com).
"""

import hashlib
import json
import os
import struct
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from core.async_utils import run_blocking
from core.download_plugins.types import AlbumResult, DownloadStatus, TrackResult
from core.playlists.account_lists import ListUnavailable, account_mark
from core.quality.source_map import quality_from_deezer, quality_tier_for_source
from utils.logging_config import get_logger

logger = get_logger("deezer_download")

# Deezer API endpoints
_GW_API = "https://www.deezer.com/ajax/gw-light.php"
# gateway reads the session heal may re-execute after a re-login (#1677);
# writes (playlist.create / playlist.addSongs) are healed but never retried
_GW_READ_METHODS = frozenset({"song.getData"})
_MEDIA_API = "https://media.deezer.com/v1/get_url"

# Blowfish decryption secret (public knowledge, used by all Deezer clients)
_BF_SECRET = b"g4el58wc0zvf9na1"

# Quality format codes for media API
_QUALITY_FORMATS = {
    'flac': {'cipher': 'BF_CBC_STRIPE', 'format': 'FLAC'},
    'mp3_320': {'cipher': 'BF_CBC_STRIPE', 'format': 'MP3_320'},
    'mp3_128': {'cipher': 'BF_CBC_STRIPE', 'format': 'MP3_128'},
}

# Quality preference order (highest first)
_QUALITY_ORDER = ['flac', 'mp3_320', 'mp3_128']

# Chunk size for Blowfish decryption (Deezer standard)
_CHUNK_SIZE = 2048

# Minimum valid file size (100KB — anything smaller is likely an error)
_MIN_FILE_SIZE = 100 * 1024


def _get_blowfish_key(track_id: str) -> bytes:
    """Derive the Blowfish decryption key for a track."""
    md5_hex = hashlib.md5(str(track_id).encode()).hexdigest()
    return bytes([
        ord(md5_hex[i]) ^ ord(md5_hex[i + 16]) ^ _BF_SECRET[i]
        for i in range(16)
    ])


def _decrypt_chunk(chunk: bytes, key: bytes) -> bytes:
    """Decrypt a single chunk using Blowfish CBC with null IV."""
    try:
        from Crypto.Cipher import Blowfish
        iv = b'\x00\x01\x02\x03\x04\x05\x06\x07'
        cipher = Blowfish.new(key, Blowfish.MODE_CBC, iv)
        return cipher.decrypt(chunk)
    except ImportError:
        try:
            from cryptography.hazmat.decrepit.ciphers.algorithms import Blowfish
            from cryptography.hazmat.primitives.ciphers import Cipher, modes
            iv = b'\x00\x01\x02\x03\x04\x05\x06\x07'
            cipher = Cipher(Blowfish(key), modes.CBC(iv))
            decryptor = cipher.decryptor()
            return decryptor.update(chunk) + decryptor.finalize()
        except ImportError as exc:
            raise ImportError(
                "Deezer downloads require pycryptodome or cryptography package. "
                "Install with: pip install pycryptodome"
            ) from exc


from core.download_plugins.base import DownloadSourcePlugin


def _keep_album_artist(album_artists: dict, album_id: str, album_data) -> None:
    """remember an /album/{id} response's own artist as {'name', 'id'}."""
    artist = album_data.get('artist') if isinstance(album_data, dict) else None
    if isinstance(artist, dict) and artist.get('name'):
        album_artists[album_id] = {'name': artist['name'], 'id': str(artist.get('id') or '')}


class DeezerDownloadClient(DownloadSourcePlugin):
    """Deezer download client using ARL token authentication."""

    # where its token is kept. the login that only plays has its own
    # (core/player/own_services.py)
    ARL_KEY = 'deezer_download.arl'

    # sign-in event state (see __init__), declared here too so a client built
    # without __init__ still has it: an alert must never be what breaks a login
    _event_emit = None
    _signin_lock = threading.Lock()
    _signin_failing = False
    _last_good_arl = None
    # the sign-in check asks deezer from a session of its own (see check_signin)
    _probe_session_factory = staticmethod(lambda: requests.Session())

    def __init__(self, download_path: str = None):
        from core.settings import config_manager
        self._config = config_manager

        if download_path is None:
            download_path = config_manager.get('soulseek.download_path', './downloads')
        self.download_path = Path(download_path)
        try:
            self.download_path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            logger.warning(f"Could not verify download path {self.download_path}: {e}")

        # Engine reference is populated by set_engine() at registration
        # time. None until orchestrator wires the registry.
        self._engine = None

        # Shutdown check callback (set by web_server)
        self.shutdown_check = None

        # Rate limiting
        self._last_request = 0
        self._min_interval = 0.5  # 500ms between API calls
        self._api_lock = threading.Lock()

        # Session state
        self._session = requests.Session()
        self._session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                          '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        })
        self._api_token = None
        self._license_token = None
        self._user_data = None
        self._authenticated = False
        self._pending_arl: Optional[str] = None
        # a failed login keeps its arl pending and waits this long before the
        # next try, doubling each miss (see is_authenticated)
        self._auth_retry_at = 0.0
        self._auth_retry_wait = 0.0
        # session-token heals (#1677): one re-login at a time, and the login's
        # own gateway call must never trigger a nested heal. The generation
        # counts reconnects so a caller holding a rejected token can tell the
        # session was refreshed even when the new token string matches the old.
        self._reauth_lock = threading.Lock()
        self._reauth_thread = None
        self._auth_generation = 0

        # sign-in failed / restored automation events. a dead arl is otherwise
        # silent: downloads fall back to the next source and nothing says why.
        # one 'failed' per episode (the retry backoff would repeat it), and
        # 'restored' when deezer takes an arl again after a failure, or a
        # different arl than the last one that worked. set by web_server.
        self._event_emit = None
        self._signin_lock = threading.Lock()
        self._signin_failing = False
        self._last_good_arl = config_manager.get(self.ARL_KEY, '') or None

        # Quality preference
        self._quality = quality_tier_for_source('deezer', default='flac')

        # Try to authenticate on init if ARL is configured
        arl = config_manager.get(self.ARL_KEY, '')
        if arl:
            from core.boot_phase import is_boot_phase
            if is_boot_phase():
                self._pending_arl = arl
                logger.debug("Deezer ARL present — authentication deferred until after boot")
            elif not self._authenticate(arl):
                # same as a failed reconnect: retry later, don't stay dead
                self._pending_arl = arl
                self._auth_retry_wait = self._AUTH_RETRY_FIRST
                self._auth_retry_at = time.time() + self._AUTH_RETRY_FIRST

        logger.info(f"Deezer download client initialized (download path: {self.download_path})")

    def _api_get(self, url: str, **kwargs):
        """GET a PUBLIC Deezer API url against the shared budget.

        Every api.deezer.com call in this client goes through here so the quota
        is spent in one place — the alternative is the same throttle dance
        copy-pasted at six sites, which is how these calls came to bypass it in
        the first place (each had its own ``time.sleep`` or none at all, and the
        call tracker saw none of them).

        NOT for ``_GW_API``, ``_MEDIA_API`` or the CDN media stream — those are
        different infrastructure with their own limits, not this quota.

        Returns the response, or None when the shared budget declined the slot.
        A quota error is reported so every other Deezer caller backs off too;
        Deezer answers HTTP 200 with the failure in the body, so checking
        ``resp.ok`` alone sails straight past it.
        """
        from core.deezer_throttle import wait_for_slot, is_quota_error, note_quota_exceeded
        if not wait_for_slot():
            logger.warning("Deezer budget declined a slot for %s", url)
            return None
        try:
            from core.api_call_tracker import api_call_tracker
            api_call_tracker.record_call('deezer')
        except Exception as e:   # noqa: BLE001 - accounting must never break a fetch
            logger.debug("deezer call tracking skipped: %s", e)
        resp = self._session.get(url, **kwargs)
        try:
            if getattr(resp, 'ok', False) and is_quota_error(resp.json()):
                note_quota_exceeded()
                logger.warning("Deezer quota exceeded on %s — every caller backing off", url)
        except Exception as e:   # noqa: BLE001 - a non-json body is the caller's problem, not ours
            logger.debug("deezer quota probe skipped for %s: %s", url, e)
        return resp

    def set_engine(self, engine):
        """Engine callback — wires the central thread worker + state store."""
        self._engine = engine

    # ─── Authentication ──────────────────────────────────────────

    def _authenticate(self, arl: str) -> bool:
        """Authenticate with Deezer using ARL cookie token."""
        try:
            # a sign-in starts from nothing but the arl. the session keeps the
            # 'sid' cookie deezer set at the last login, and while that is alive
            # deezer answers as that account whatever arl is set, so a changed
            # or dead arl would never actually be tried (it only took effect
            # once the old session ended, often at the next restart)
            cookies = self._session.cookies
            clear = getattr(cookies, 'clear', None)
            if callable(clear):
                clear()
            cookies.set('arl', arl)
            # The bootstrap must not present the previous session's token:
            # Deezer validates it before issuing a new one, so a dead token
            # would reject the very login meant to replace it (#1677). The
            # ARL test endpoint bootstraps with 'null' for the same reason.
            self._api_token = None

            # Get user data and API token
            resp = self._gw_call('deezer.getUserData')
            if not resp:
                logger.error("Failed to get user data from Deezer")
                return False

            user = resp.get('USER', {})
            user_id = user.get('USER_ID', 0)
            if not user_id or user_id == 0:
                logger.error("Invalid ARL token — Deezer returned no user")
                self._note_signin(False, arl)
                return False

            self._api_token = resp.get('checkForm', '')
            self._license_token = user.get('OPTIONS', {}).get('license_token', '')
            self._user_data = user
            self._authenticated = True

            user_name = user.get('BLOG_NAME', 'Unknown')
            can_stream_lossless = user.get('OPTIONS', {}).get('web_lossless', False)
            can_stream_hq = user.get('OPTIONS', {}).get('web_hq', False)

            tier = 'Free'
            if can_stream_lossless:
                tier = 'HiFi'
            elif can_stream_hq:
                tier = 'Premium'

            logger.info(f"Deezer authenticated as '{user_name}' (tier: {tier})")
            self._note_signin(True, arl, user=user_name, tier=tier)
            return True

        except Exception as e:
            logger.error(f"Deezer authentication failed: {e}")
            self._authenticated = False
            return False

    def _gw_call(self, method: str, params: dict = None) -> Optional[dict]:
        """Call the Deezer gateway API.

        The gateway's api_token is a web-session token: it ages out over
        hours while the ARL itself stays valid (#1677). When Deezer answers
        VALID_TOKEN_REQUIRED the session is dead, not the ARL — re-login
        once with the configured ARL and retry the call, instead of failing
        every download until the container restarts."""
        generation_used = getattr(self, '_auth_generation', 0)
        results, token_required, token_used = self._gw_call_once(method, params)
        if not token_required:
            return results
        if method == 'deezer.getUserData':
            return None  # the login itself: a rejected bootstrap has no heal
        if not self._reauthenticate_session(token_used, generation_used):
            return None
        if method not in _GW_READ_METHODS:
            # healed for the next call, but never re-execute a write: if the
            # token died mid-request the write may already have landed, and
            # a blind retry would duplicate it (playlist.addSongs/create)
            return None
        results, _, _ = self._gw_call_once(method, params)
        return results

    def _gw_call_once(self, method: str, params: dict = None):
        """One gateway attempt: (results, token_required, token_used)."""
        with self._api_lock:
            elapsed = time.time() - self._last_request
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request = time.time()

        token_used = self._api_token
        try:
            url_params = {'method': method, 'api_version': '1.0'}
            url_params['api_token'] = token_used if token_used else 'null'

            resp = self._session.post(
                _GW_API,
                params=url_params,
                json=params or {},
                timeout=15
            )
            resp.raise_for_status()
            data = resp.json()

            if data.get('error'):
                error = data['error']
                if isinstance(error, dict):
                    error_msg = error.get('VALID_TOKEN_REQUIRED') or error.get('GATEWAY_ERROR') or str(error)
                    token_required = 'VALID_TOKEN_REQUIRED' in error
                else:
                    error_msg = str(error)
                    token_required = 'VALID_TOKEN_REQUIRED' in error_msg
                if error_msg:
                    logger.warning(f"Deezer API error ({method}): {error_msg}")
                    return None, token_required, token_used

            return data.get('results', {}), False, token_used

        except Exception as e:
            logger.error(f"Deezer API call failed ({method}): {e}")
            return None, False, token_used

    def _reauthenticate_session(self, failed_token, failed_generation=None) -> bool:
        """Re-login after the gateway rejected the session token (#1677).

        One heal at a time: a burst of downloads hitting the same dead token
        waits for a single re-login, and the login's own gateway call
        (deezer.getUserData, running on the healing thread) can never
        recurse into a nested heal. A failed re-login drops the client
        into the pending-ARL backoff via reconnect(), so it stops claiming
        to be authenticated."""
        if getattr(self, '_reauth_thread', None) == threading.get_ident():
            return False  # this call IS the login's own gateway call
        from core.boot_phase import is_boot_phase
        if is_boot_phase():
            return False  # logins stay deferred until boot is over
        with self._reauth_lock:
            if self._authenticated and (
                    self._api_token != failed_token
                    or (failed_generation is not None
                        and getattr(self, '_auth_generation', 0) != failed_generation)):
                return True  # another thread already refreshed the session
            if time.time() < getattr(self, '_auth_retry_at', 0.0):
                # a login already failed and its backoff is still running —
                # shared by every caller, whatever token (or none) they hold
                return False
            self._reauth_thread = threading.get_ident()
            try:
                return self.reconnect()
            except Exception as e:  # noqa: BLE001 — a heal must never break the caller
                logger.error(f"Deezer session re-login raised: {e}")
                return False
            finally:
                self._reauth_thread = None

    # ─── Sign-in health ──────────────────────────────────────────

    _SIGNIN_FAILED_DETAIL = ("Deezer returned no user for this ARL. It has expired or been "
                             "signed out: paste a fresh one in Settings.")

    def _note_signin(self, ok: bool, arl: str, *, user: str = "", tier: str = "") -> None:
        """record what deezer said about the arl and send the event, if any.
        only deezer's own answer counts: a dropped connection never comes
        here, so an outage doesn't read as a dead arl"""
        with self._signin_lock:
            if ok:
                changed = bool(self._last_good_arl) and arl != self._last_good_arl
                event = 'deezer_signin_restored' if (self._signin_failing or changed) else None
                self._signin_failing = False
                self._last_good_arl = arl
                data = {'user': user or 'Unknown', 'tier': tier or 'Unknown'}
            else:
                event = None if self._signin_failing else 'deezer_signin_failed'
                self._signin_failing = True
                data = {'reason': 'invalid_arl', 'detail': self._SIGNIN_FAILED_DETAIL}
        if event:
            logger.info("Deezer sign-in: %s", 'restored' if ok else 'failed (ARL rejected)')
            emit = self._event_emit
            if emit:
                try:
                    emit(event, data)
                except Exception as e:  # noqa: BLE001 - an alert must never break a login
                    logger.debug("deezer sign-in event failed: %s", e)

    def set_event_emitter(self, emit) -> None:
        """where sign-in events go (the automation engine's emit). a failure
        already on record -- a sign-in at startup, before this was wired -- is
        sent now, or its episode would never be announced"""
        self._event_emit = emit
        with self._signin_lock:
            pending = self._signin_failing
        if pending and emit:
            try:
                emit('deezer_signin_failed', {'reason': 'invalid_arl', 'detail': self._SIGNIN_FAILED_DETAIL})
            except Exception as e:  # noqa: BLE001
                logger.debug("deezer sign-in event failed: %s", e)

    def check_signin(self) -> dict:
        """ask deezer who the configured arl belongs to (the scheduled 'Check
        Deezer Sign-in'). catches an arl that died while nothing needed it.

        returns {'status': 'ok'|'failed'|'unreachable'|'skipped', ...}. a
        logged-in client is probed from a fresh session, its own left alone; a
        logged-out one gets a full sign-in, the same as its own retry would make."""
        arl = self._config.get(self.ARL_KEY, '')
        if not arl:
            return {'status': 'skipped', 'reason': 'no ARL set'}
        if not self._authenticated:
            if self.reconnect(arl):
                return {'status': 'ok'}
            return {'status': 'failed' if self._signin_failing else 'unreachable'}
        with self._api_lock:
            elapsed = time.time() - self._last_request
            if elapsed < self._min_interval:
                time.sleep(self._min_interval - elapsed)
            self._last_request = time.time()
        try:
            # its own session holding only the arl: the live one carries deezer's
            # 'sid', which would answer for the old login whatever the arl is,
            # and the probe must not disturb the session downloads are using
            probe = self._probe_session_factory()
            probe.headers.update(dict(getattr(self._session, 'headers', None) or {}))
            probe.cookies.set('arl', arl)
            resp = probe.post(_GW_API, params={'method': 'deezer.getUserData',
                                               'api_version': '1.0', 'api_token': 'null'},
                              json={}, timeout=15)
            resp.raise_for_status()
            results = (resp.json() or {}).get('results') or {}
        except Exception as e:  # noqa: BLE001 - unreachable is not a dead arl
            logger.warning("Deezer sign-in check couldn't reach Deezer: %s", e)
            return {'status': 'unreachable', 'reason': str(e)}
        user = results.get('USER') or {}
        if not user.get('USER_ID'):
            self._note_signin(False, arl)
            return {'status': 'failed'}
        self._note_signin(True, arl, user=user.get('BLOG_NAME', ''))
        return {'status': 'ok'}

    # ─── Status & Config ─────────────────────────────────────────

    def set_shutdown_check(self, check_callable):
        self.shutdown_check = check_callable

    def is_configured(self) -> bool:
        # Go through is_authenticated() so the lazy ARL auth fires (post-boot) — otherwise the raw
        # _authenticated flag is still False until something else triggers it, and the hybrid-mode
        # gate + the green-light status (both read is_configured) silently drop Deezer even though it
        # downloads fine as a primary source (that path calls is_authenticated). Keeps the three in sync.
        return self.is_authenticated()

    def is_available(self) -> bool:
        return self.is_authenticated()

    # retry waits after a failed login: 30s, doubling, capped at 30 min
    _AUTH_RETRY_FIRST = 30.0
    _AUTH_RETRY_MAX = 1800.0

    def is_authenticated(self) -> bool:
        if self._pending_arl and not self._authenticated:
            from core.boot_phase import is_boot_phase
            now = time.time()
            if not is_boot_phase() and now >= getattr(self, '_auth_retry_at', 0.0):
                self._authenticate(self._pending_arl)
                if self._authenticated:
                    self._pending_arl = None
                    self._auth_retry_wait = 0.0
                else:
                    # a dropped connection is not a bad arl. keep it and try
                    # again later instead of staying logged out until restart.
                    # backs off so a really bad arl doesn't hit deezer on
                    # every status poll
                    wait = getattr(self, '_auth_retry_wait', 0.0)
                    wait = min(wait * 2, self._AUTH_RETRY_MAX) if wait else self._AUTH_RETRY_FIRST
                    self._auth_retry_wait = wait
                    self._auth_retry_at = now + wait
        return self._authenticated

    async def check_connection(self) -> bool:
        return await run_blocking(self.is_available)

    # ─── Playlist export (#945) ──────────────────────────────────
    #
    # UNOFFICIAL: rides the private gw-light gateway with the ARL session already used
    # for downloads. Deezer shut their public developer API, so this is the only write
    # path — and it's fragile by nature (breaks when Deezer changes internals).

    def create_or_update_playlist(self, name, track_ids, *, existing_id=None,
                                  public=False, description=""):
        """Create a Deezer playlist (or append to an existing one) from a mirrored
        playlist's tracks. ``track_ids`` are stored ``deezer_id`` values per library track.
        ``existing_id`` set → add to that playlist (idempotent re-export reuses the stored
        target); unset → create a new one. Returns
        ``{success, playlist_id, url, added, error}``."""
        if not self._authenticated:
            return {"success": False, "error": "Deezer is not connected (ARL)"}
        song_ids = [str(t) for t in (track_ids or []) if t]
        if not song_ids:
            return {"success": False, "error": "No matching Deezer tracks to export"}
        try:
            songs = [[sid, i] for i, sid in enumerate(song_ids)]
            if existing_id:
                res = self._gw_call("playlist.addSongs",
                                    {"playlist_id": int(existing_id), "songs": songs})
                if res is None:
                    return {"success": False, "error": "Deezer rejected the playlist update"}
                playlist_id = existing_id
            else:
                # deezer's gw takes `status` (0 public, 1 private, 2 collaborative),
                # not is_public: an unknown field got INTERNAL_ERROR back (#2419)
                res = self._gw_call("playlist.create", {
                    "title": name, "description": description or "",
                    "status": 0 if public else 1, "songs": songs,
                })
                if res is None:
                    return {"success": False, "error": "Deezer rejected the playlist create"}
                # gw 'playlist.create' returns the new playlist id (int) as `results`.
                if isinstance(res, dict):
                    playlist_id = res.get("PLAYLIST_ID") or res.get("id")
                else:
                    playlist_id = res
                if not playlist_id:
                    return {"success": False, "error": "Deezer did not return a playlist id"}
            return {
                "success": True,
                "playlist_id": str(playlist_id),
                "url": f"https://www.deezer.com/playlist/{playlist_id}",
                "added": len(song_ids),
            }
        except Exception as e:
            return {"success": False, "error": str(e)}

    def reconnect(self, arl: str = None) -> bool:
        """Re-authenticate with a new or existing ARL."""
        if arl is None:
            arl = self._config.get(self.ARL_KEY, '')
        if not arl:
            return False
        self._authenticated = False
        ok = self._authenticate(arl)
        if not ok:
            # every settings save lands here. deezer dropping the connection
            # at that moment used to leave downloads logged out until the
            # next save or a restart; keep the arl so is_authenticated retries
            self._pending_arl = arl
            self._auth_retry_wait = self._AUTH_RETRY_FIRST
            self._auth_retry_at = time.time() + self._AUTH_RETRY_FIRST
        else:
            self._pending_arl = None
            self._auth_retry_wait = 0.0
            # a successful login supersedes any earlier failure: clear its
            # backoff so it can't suppress a future heal, and bump the
            # generation so callers holding the rejected token can tell the
            # session was refreshed even if the token string is unchanged
            self._auth_retry_at = 0.0
            self._auth_generation = getattr(self, '_auth_generation', 0) + 1
        return ok

    def get_quality_label(self) -> str:
        """Get human-readable label for current quality setting."""
        labels = {'flac': 'FLAC (Lossless)', 'mp3_320': 'MP3 320kbps', 'mp3_128': 'MP3 128kbps'}
        requested_quality = quality_tier_for_source(
            'deezer', default=self._quality,
        )
        return labels.get(requested_quality, 'MP3 320kbps')

    # ─── User Playlists (ARL-authenticated) ─────────────────────

    def get_user_playlists(self) -> list:
        """Fetch the authenticated user's playlists via Deezer public API with ARL cookies.

        raises ListUnavailable unless every page of them came (#3157)."""
        no_answer = "Deezer isn't answering at the moment. Try again in a minute."
        if not self._authenticated or not self._user_data:
            return []
        user_id = self._user_data.get('USER_ID')
        if not user_id:
            return []

        playlists = []
        index = 0
        while True:
            try:
                resp = self._api_get(
                    f'https://api.deezer.com/user/{user_id}/playlists',
                    params={'index': index, 'limit': 100},
                    timeout=15
                )
                resp.raise_for_status()
                data = resp.json()
                if 'error' in data:
                    logger.warning(f"Deezer playlists error: {data['error']}")
                    raise ListUnavailable(no_answer, got=playlists)
                items = data.get('data', [])
                if not items:
                    break
                for p in items:
                    playlists.append({
                        'id': str(p.get('id', '')),
                        'name': p.get('title', ''),
                        'track_count': p.get('nb_tracks', 0),
                        'image_url': p.get('picture_medium', ''),
                        'owner': p.get('creator', {}).get('name', ''),
                        'description': p.get('description', ''),
                    })
                if not data.get('next'):
                    break
                index += len(items)
            except Exception as e:
                logger.error(f"Error fetching user playlists at index {index}: {e}")
                raise ListUnavailable(no_answer, got=playlists) from e

        logger.info(f"Fetched {len(playlists)} user playlists from Deezer")
        return playlists

    def account_mark(self) -> str:
        """which account the arl belongs to"""
        return account_mark((self._user_data or {}).get('USER_ID'))

    def get_user_favorite_artists(self, limit: int = 200) -> list:
        """Fetch the authenticated user's favorite artists via public API with ARL cookies."""
        if not self._authenticated or not self._user_data:
            return []
        user_id = self._user_data.get('USER_ID')
        if not user_id:
            return []

        artists = []
        index = 0
        while len(artists) < limit:
            try:
                resp = self._api_get(
                    f'https://api.deezer.com/user/{user_id}/artists',
                    params={'index': index, 'limit': min(100, limit - len(artists))},
                    timeout=15
                )
                resp.raise_for_status()
                data = resp.json()
                if 'error' in data:
                    logger.warning(f"Deezer artists error: {data['error']}")
                    break
                items = data.get('data', [])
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
            except Exception as e:
                logger.error(f"Error fetching favorite artists at index {index}: {e}")
                break

        logger.info(f"Fetched {len(artists)} favorite artists from Deezer (ARL)")
        return artists

    def get_user_favorite_albums(self, limit: int = 200) -> list:
        """Fetch the authenticated user's favorite albums via public API with ARL cookies."""
        if not self._authenticated or not self._user_data:
            return []
        user_id = self._user_data.get('USER_ID')
        if not user_id:
            return []

        albums = []
        index = 0
        while len(albums) < limit:
            try:
                resp = self._api_get(
                    f'https://api.deezer.com/user/{user_id}/albums',
                    params={'index': index, 'limit': min(100, limit - len(albums))},
                    timeout=15
                )
                resp.raise_for_status()
                data = resp.json()
                if 'error' in data:
                    logger.warning(f"Deezer albums error: {data['error']}")
                    break
                items = data.get('data', [])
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
            except Exception as e:
                logger.error(f"Error fetching favorite albums at index {index}: {e}")
                break

        logger.info(f"Fetched {len(albums)} favorite albums from Deezer (ARL)")
        return albums

    def get_playlist_tracks(self, playlist_id: str, progress_cb=None) -> Optional[dict]:
        """Fetch full playlist details with tracks via public API (ARL cookies grant private access)."""
        from core.deezer_throttle import is_quota_error
        try:
            resp = self._api_get(
                f'https://api.deezer.com/playlist/{playlist_id}',
                timeout=15
            )
            resp.raise_for_status()
            data = resp.json()
            if 'error' in data:
                logger.error(f"Deezer playlist error: {data['error']}")
                return None

            total_tracks = data.get('nb_tracks', 0)
            raw_tracks = data.get('tracks', {}).get('data', [])

            # Paginate if needed
            while len(raw_tracks) < total_tracks:
                idx = len(raw_tracks)
                for _ in range(3):  # _api_get sits out a used up quota before the next try
                    page_resp = self._api_get(
                        f'https://api.deezer.com/playlist/{playlist_id}/tracks',
                        params={'index': idx, 'limit': 400},
                        timeout=15
                    )
                    page_resp.raise_for_status()
                    page_data = page_resp.json()
                    if not is_quota_error(page_data):
                        break
                if 'error' in page_data:
                    # half of it would be imported as if it was all of it
                    logger.error(f"Deezer playlist {playlist_id} stopped at {idx} of {total_tracks}: {page_data['error']}")
                    return None
                page_tracks = page_data.get('data', [])
                if not page_tracks:
                    break
                raw_tracks.extend(page_tracks)

            # Batch-fetch release dates for unique albums (cache-first)
            album_ids = set()
            for t in raw_tracks:
                aid = t.get('album', {}).get('id')
                if aid:
                    album_ids.add(str(aid))
            album_release_dates = {}
            # The album's own track count, for the embedded album dict below.
            # (It used to get the PLAYLIST's track count — a 12-track album
            # imported from a 1582-track playlist claimed 1582 tracks.)
            album_track_counts = {}
            # the album's own artist, from the same /album/{id} response. without
            # it a playlist track's album artist fell back to the track's singer
            # and one soundtrack split across artist folders (#1605)
            album_artists = {}
            # Deezer PLAYLIST tracks do NOT carry `track_position` (only `/track/<id>`
            # and `/album/<id>/tracks` do), so numbering them by their playlist index
            # poisons the real album track number — which then rides into the wishlist
            # and onto the downloaded file's tag (e.g. 'Apologize' tagged track 1 instead
            # of 16). Resolve the REAL position from each album's track list (cache-first).
            track_positions: Dict[str, int] = {}   # str(track_id) -> album track_position
            try:
                from core.metadata.cache import get_metadata_cache
                cache = get_metadata_cache()
            except Exception:
                cache = None
            # A 1200-track playlist resolves ~900 unique albums here, and every
            # one of them is a rate-limited request. Without narration the user
            # sees a spinner for minutes and cannot tell working from hung —
            # which is exactly how this was reported ("seems to hang", "sit here
            # for several minutes doing nothing"). Best-effort: a progress
            # callback must never be able to break the fetch.
            def _say(done, total, phase):
                if not progress_cb:
                    return
                try:
                    progress_cb(done, total, phase)
                except Exception as _cb_err:   # noqa: BLE001
                    logger.debug("playlist progress callback failed: %s", _cb_err)

            _total_albums = len(album_ids)
            _say(0, _total_albums, 'release dates')
            for _done, aid in enumerate(album_ids, start=1):
                # every 5th keeps the socket quiet without the count looking stuck
                if _done % 5 == 0 or _done == _total_albums:
                    _say(_done, _total_albums, 'release dates')
                # Check metadata cache first
                if cache:
                    try:
                        cached = cache.get_entity('deezer', 'album', aid)
                        if cached and cached.get('release_date'):
                            album_release_dates[aid] = cached['release_date']
                            if cached.get('nb_tracks'):
                                album_track_counts[aid] = cached['nb_tracks']
                            _keep_album_artist(album_artists, aid, cached)
                    except Exception as e:
                        logger.debug("cache get_entity album release_date: %s", e)
                # Cache miss — fetch from API
                if aid not in album_release_dates:
                    try:
                        # Shared budget (was a private 0.3s sleep that nothing
                        # else could see or account for) — _api_get owns the
                        # throttle, the tracking and the quota check.
                        a_resp = self._api_get(f'https://api.deezer.com/album/{aid}', timeout=10)
                        if a_resp is not None and a_resp.ok:
                            a_data = a_resp.json()
                            album_release_dates[aid] = a_data.get('release_date', '')
                            if a_data.get('nb_tracks'):
                                album_track_counts[aid] = a_data['nb_tracks']
                            _keep_album_artist(album_artists, aid, a_data)
                            # Store in metadata cache for future use
                            if cache:
                                try:
                                    cache.store_entity('deezer', 'album', aid, a_data)
                                except Exception as e:
                                    logger.debug("cache store_entity album release_date: %s", e)
                    except Exception as e:
                        logger.debug("fetch deezer album release_date %s: %s", aid, e)
            # Real album track positions (separate endpoint — playlist tracks AND the
            # album object's embedded tracks both omit track_position). Cache-first.
            try:
                from core.deezer_client import resolve_album_track_positions
                _say(0, _total_albums, 'track numbers')
                track_positions = resolve_album_track_positions(
                    self._session, 'https://api.deezer.com', album_ids, cache,
                    progress_cb=lambda d, t: _say(d, t, 'track numbers'))
            except Exception as e:
                logger.debug("resolve deezer album track positions: %s", e)

            tracks = []
            for i, t in enumerate(raw_tracks, start=1):
                artist_name = t.get('artist', {}).get('name', 'Unknown Artist')
                album_data = t.get('album', {})
                album_cover = album_data.get('cover_medium') or album_data.get('cover_small') or ''
                album_id = str(album_data.get('id', ''))
                tracks.append({
                    'id': str(t.get('id', '')),
                    'name': t.get('title', ''),
                    'artists': [{'name': artist_name}],
                    'album': {
                        'name': album_data.get('title', ''),
                        'images': [{'url': album_cover}] if album_cover else [],
                        'release_date': album_release_dates.get(album_id, ''),
                        'album_type': 'album',
                        # The ALBUM's track count (from /album/{id} nb_tracks),
                        # not the playlist's — unknown only when the album
                        # lookup failed entirely.
                        'total_tracks': album_track_counts.get(album_id) or total_tracks,
                        'id': album_id,
                        # only when the lookup named one, the download's album
                        # backfill still fills it otherwise
                        **({'artists': [album_artists[album_id]]} if album_id in album_artists else {}),
                    },
                    'duration_ms': t.get('duration', 0) * 1000,
                    # REAL album position (resolved above); the playlist index is a last
                    # resort only when the album lookup failed, never the default.
                    'track_number': track_positions.get(str(t.get('id'))) or t.get('track_position') or i,
                })

            return {
                'id': str(data.get('id', '')),
                'name': data.get('title', ''),
                'description': data.get('description', ''),
                'track_count': total_tracks,
                'image_url': data.get('picture_medium', ''),
                'owner': data.get('creator', {}).get('name', ''),
                'tracks': tracks,
            }
        except Exception as e:
            logger.error(f"Error fetching playlist {playlist_id}: {e}")
            return None

    # ─── Track Info ──────────────────────────────────────────────

    def _get_track_data(self, track_id: str) -> Optional[dict]:
        """Get full track data from Deezer private API."""
        return self._gw_call('song.getData', {'sng_id': str(track_id)})

    def _get_media_url(self, track_token: str, quality: str) -> Optional[str]:
        """Get the download URL for a track at the specified quality."""
        if not self._license_token:
            logger.error("No license token — cannot get media URL")
            return None

        fmt = _QUALITY_FORMATS.get(quality)
        if not fmt:
            logger.error(f"Unknown quality: {quality}")
            return None

        try:
            payload = {
                'license_token': self._license_token,
                'media': [{
                    'type': 'FULL',
                    'formats': [fmt]
                }],
                'track_tokens': [track_token]
            }

            resp = self._session.post(_MEDIA_API, json=payload, timeout=15)
            resp.raise_for_status()
            data = resp.json()

            media_list = data.get('data', [])
            if not media_list:
                return None

            media = media_list[0].get('media', [])
            if not media:
                return None

            sources = media[0].get('sources', [])
            if not sources:
                return None

            # Prefer the first URL
            return sources[0].get('url')

        except Exception as e:
            logger.error(f"Failed to get media URL: {e}")
            return None

    # ─── Search ──────────────────────────────────────────────────

    def _item_to_track_result(self, item: dict) -> Optional[TrackResult]:
        """Public-API track dict → downloadable TrackResult.

        Shared by search and by-id link fetch so a pasted Deezer URL injects
        the same candidate shape the user can already download from search.
        """
        if not isinstance(item, dict):
            return None
        track_id = str(item.get('id') or '')
        if not track_id:
            return None

        artist_obj = item.get('artist') if isinstance(item.get('artist'), dict) else {}
        album_obj = item.get('album') if isinstance(item.get('album'), dict) else {}
        artist = artist_obj.get('name') or 'Unknown'
        title = item.get('title') or 'Unknown'
        album = album_obj.get('title') or ''
        duration_s = item.get('duration') or 0
        duration_ms = duration_s * 1000

        requested_quality = quality_tier_for_source(
            'deezer', default=self._quality,
        )
        if requested_quality == 'flac':
            est_size = duration_s * 176400  # ~1411kbps
            bitrate = 1411
            quality = 'flac'
        elif requested_quality == 'mp3_320':
            est_size = duration_s * 40000  # ~320kbps
            bitrate = 320
            quality = 'mp3'
        else:
            est_size = duration_s * 16000  # ~128kbps
            bitrate = 128
            quality = 'mp3'

        tr = TrackResult(
            username='deezer_dl',
            filename=f"{track_id}||{artist} - {title}",
            size=est_size,
            bitrate=bitrate,
            duration=duration_ms,
            quality=quality,
            free_upload_slots=999,
            upload_speed=999999,
            queue_length=0,
            artist=artist,
            title=title,
            album=album,
            track_number=item.get('track_position'),
            # the ids of the exact track the user is choosing.
            # enrichment used to text-search deezer afterwards to
            # work out which deezer track this was - a track we had
            # just downloaded from deezer BY id. a remix suffix or a
            # differently credited artist made that fuzzy match miss,
            # and then no deezer id was embedded at all. tidal and
            # hifi already carry theirs through this way.
            _source_metadata={
                'source': 'deezer',
                'track_id': track_id,
                'artist_id': str(artist_obj.get('id') or '') or None,
                'album_id': str(album_obj.get('id') or '') or None,
                'isrc': item.get('isrc'),
            },
        )
        # Stamp CD-quality FLAC (16/44.1) so lossless ranks correctly.
        tr.set_quality(quality_from_deezer(requested_quality))
        return tr

    def _public_entity(self, kind: str, entity_id: str) -> Optional[dict]:
        """GET api.deezer.com/{track|album}/{id}. None on any failure."""
        try:
            resp = self._api_get(
                f'https://api.deezer.com/{kind}/{entity_id}',
                timeout=10,
            )
            if not resp:
                return None
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict) or data.get('error') or not data.get('id'):
                return None
            return data
        except Exception as e:
            logger.error(f"Error getting Deezer {kind} {entity_id}: {e}")
            return None

    def get_track(self, track_id: str) -> Optional[dict]:
        """Public-API track lookup for a pasted Deezer link."""
        return self._public_entity('track', track_id)

    def get_album(self, album_id: str) -> Optional[dict]:
        """Public-API album lookup for a pasted Deezer album link.

        Remix singles are published as one-track albums — the payload's
        ``tracks.data`` is what the manual-search resolver picks from.
        When the embedded page is shorter than ``nb_tracks``, fetch the
        full track list so a title match can still land.
        """
        data = self._public_entity('album', album_id)
        if not data:
            return None
        nested = data.get('tracks') if isinstance(data.get('tracks'), dict) else {}
        tracks = nested.get('data') or []
        nb = data.get('nb_tracks') or 0
        if nb and len(tracks) < int(nb):
            try:
                resp = self._api_get(
                    f'https://api.deezer.com/album/{album_id}/tracks',
                    params={'limit': min(int(nb), 500)},
                    timeout=10,
                )
                if resp:
                    extra = (resp.json() or {}).get('data') or []
                    if extra:
                        data = dict(data)
                        data['tracks'] = {'data': extra}
            except Exception as e:
                logger.debug("Deezer album %s track-list fill failed: %s", album_id, e)
        return data

    def get_track_result(self, track_id: str) -> Optional[TrackResult]:
        """Fetch ONE track by ID and convert it to a downloadable TrackResult.

        Used when a pasted Deezer link must inject the EXACT track: a text
        search for an obscure remix often doesn't surface it (#932). Returns
        None on any failure so the caller falls back to the text-search path.
        """
        try:
            track = self.get_track(track_id)
            if not track:
                return None
            return self._item_to_track_result(track)
        except Exception as e:
            logger.debug(f"get_track_result failed for Deezer {track_id}: {e}")
            return None

    @staticmethod
    def _name_key(value: str) -> str:
        import unicodedata
        folded = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode()
        return re.sub(r'[^a-z0-9]+', '', folded.casefold())

    def _hinted_tracks(self) -> List[TrackResult]:
        """the song a download is for, straight from deezer: its own track id
        when the task came from deezer, and a track:"title" search kept to the
        track's own artist. deezer's free-text search ranks reprises, karaoke
        and key-shifted copies above the original and can leave it out
        (#1582); the artist filter is done here because deezer's artist:""
        filter is broken (#1295). once per download task, not per query"""
        from core.downloads.track_hint import current_track_hint
        hint = current_track_hint()
        if not hint:
            return []
        if '_deezer' in hint:
            return list(hint['_deezer'])
        out: List[TrackResult] = []
        tid = hint.get('deezer_id')
        if tid:
            tr = self.get_track_result(str(tid))
            if tr:
                out.append(tr)
        title = str(hint.get('title') or '').replace('"', ' ').strip()
        want_artist = self._name_key(hint.get('artist') or '')
        if title and want_artist:
            try:
                resp = self._api_get(
                    'https://api.deezer.com/search',
                    params={'q': f'track:"{title}"', 'limit': 50},
                    timeout=getattr(self._config, 'get_source_search_timeout', lambda: None)() or 10,
                )
                resp.raise_for_status()
                for item in (resp.json() or {}).get('data', []) or []:
                    artist = item.get('artist') if isinstance(item.get('artist'), dict) else {}
                    got = self._name_key(artist.get('name') or '')
                    if not got or (want_artist not in got and got not in want_artist):
                        continue
                    tr = self._item_to_track_result(item)
                    if tr and all(tr.filename != o.filename for o in out):
                        out.append(tr)
            except Exception as e:
                logger.debug("Deezer title-scoped search failed for %r: %s", title, e)
        hint['_deezer'] = list(out)
        return out

    async def search(self, query: str, timeout: int = None,
                     progress_callback=None) -> Tuple[List[TrackResult], List[AlbumResult]]:
        """Search Deezer for tracks matching the query."""
        return await run_blocking(self._search_sync, query)

    def _search_sync(self, query: str) -> Tuple[List[TrackResult], List[AlbumResult]]:
        """Synchronous search implementation."""
        if not self._authenticated:
            logger.warning("Deezer not authenticated — cannot search")
            return [], []

        try:
            resp = self._api_get(
                'https://api.deezer.com/search',
                params={'q': query, 'limit': 30},
                # #1056: user override from Settings → Downloads; unset = the
                # historical 10s (NOT 15 — preserve this source's own default).
                # getattr-guarded: tests inject fake configs.
                timeout=getattr(self._config, 'get_source_search_timeout', lambda: None)() or 10
            )
            resp.raise_for_status()
            data = resp.json()

            items = list(data.get('data', []))
            items.extend(self._exact_title_items(query, items))

            results = []
            seen_ids = set()
            for item in items:
                item_id = str((item or {}).get('id') or '')
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                tr = self._item_to_track_result(item)
                if tr:
                    results.append(tr)

            # the plain search can miss the song itself (#1582): put the
            # track's own id and a title-scoped match first when we know them
            hinted = self._hinted_tracks()
            if hinted:
                have = {r.filename.split('||', 1)[0] for r in hinted}
                results = hinted + [r for r in results if r.filename.split('||', 1)[0] not in have]

            logger.info(f"Deezer search for '{query}' returned {len(results)} results")
            return results, []

        except Exception as e:
            logger.error(f"Deezer search failed: {e}")
            return [], []

    def _exact_title_items(self, query: str, plain_items: List[dict]) -> List[dict]:
        """Extra results from Deezer's ``track:"title"`` filter.

        Plain ``/search`` ranks reprises, karaoke and key-shifted copies first and
        can leave the original out of the page entirely (e.g. "How Far I'll Go"
        by Auli'i Cravalho), so no matching step downstream can pick it. The
        exact-title filter does return it. The artist in the query is found from
        the plain results' own artist names (see ``core.deezer_track_query``).

        Skipped (no request) when a download hint is active (the hint search
        covers it), or when the plain results already hold the exact
        title by the artist the query names. Best-effort: any failure returns []
        and the plain results stand.
        """
        try:
            # A queued download carries the song itself (see _hinted_tracks),
            # which already runs a title-scoped search. Only a typed query
            # (no hint) needs this one, so a playlist doesn't pay for both.
            from core.downloads.track_hint import current_track_hint
            hint = current_track_hint()
            if hint and (hint.get('deezer_id') or (hint.get('title') and hint.get('artist'))):
                return []
            from core.deezer_track_query import (
                exact_title_queries, plain_has_exact_title, query_is_an_artist,
            )
            names = []
            pairs = []
            for it in plain_items:
                artist = it.get('artist') if isinstance(it, dict) else None
                if isinstance(artist, dict) and artist.get('name'):
                    names.append(artist['name'])
                    pairs.append((it.get('title') or '', artist['name']))
            # The plain search already found the song (the usual case): one
            # request per query, not two. A playlist makes many of these.
            if plain_has_exact_title(query, pairs):
                return []
            # "taylor swift" is an artist search. track:"taylor swift" only finds
            # songs that happen to be called that, so it's a wasted request
            if query_is_an_artist(query, names):
                return []
            extra: List[dict] = []
            for scoped in exact_title_queries(query, names):
                resp = self._api_get(
                    'https://api.deezer.com/search',
                    params={'q': scoped, 'limit': 30},
                    timeout=getattr(self._config, 'get_source_search_timeout', lambda: None)() or 10,
                )
                if resp is None:
                    continue
                resp.raise_for_status()
                extra.extend(resp.json().get('data', []))
            return extra
        except Exception as e:   # noqa: BLE001 - the plain search already has its answer
            logger.debug("Deezer exact-title search skipped for '%s': %s", query, e)
            return []

    # ─── Download ────────────────────────────────────────────────

    async def download(self, username: str, filename: str,
                       file_size: int = 0) -> Optional[str]:
        """Start a download. Returns download_id immediately."""
        if not self._authenticated:
            logger.error("Deezer not authenticated — cannot download")
            return None
        if self._engine is None:
            # Raise rather than return None so the orchestrator's
            # download_with_fallback surfaces a real warning + tries
            # the next source. Returning None silently dropped the
            # download with no user feedback (per JohnBaumb).
            raise RuntimeError("Deezer client has no engine reference — cannot dispatch download")

        # Parse filename: "track_id||display_name"
        parts = filename.split('||', 1)
        track_id = parts[0]
        display_name = parts[1] if len(parts) > 1 else f"Track {track_id}"

        return self._engine.worker.dispatch(
            source_name='deezer',
            target_id=track_id,
            display_name=display_name,
            original_filename=filename,
            impl_callable=self._download_sync,
            extra_record_fields={
                'track_id': track_id,
                'display_name': display_name,
                'size': file_size,
                'error': None,
            },
            # Legacy username slot — frontend status indicators key off
            # ``deezer_dl``, not the canonical ``deezer``.
            username_override='deezer_dl',
            # Diagnostic thread name for multi-thread debugging.
            thread_name=f'deezer-dl-{track_id}',
        )

    def _set_error(self, download_id: str, message: str) -> None:
        """Helper: set the engine record's `error` slot. No-op if
        engine isn't wired or record was already removed."""
        if self._engine is None:
            return
        self._engine.update_record('deezer', download_id, {'error': message})

    def _is_cancelled(self, download_id: str) -> bool:
        if self._engine is None:
            return False
        record = self._engine.get_record('deezer', download_id)
        return record is not None and record.get('state') == 'Cancelled'

    def _download_sync(self, download_id: str, track_id: str, display_name: str) -> Optional[str]:
        """Synchronous download: get URL, download, decrypt, save."""
        # Check for shutdown
        if self.shutdown_check and self.shutdown_check():
            if self._engine is not None:
                self._engine.update_record('deezer', download_id, {'state': 'Aborted'})
            return None

        # Get track data from private API
        track_data = self._get_track_data(track_id)
        if not track_data:
            if not getattr(self, '_authenticated', False):
                # the session died and the re-login failed too — only now is
                # the ARL itself the suspect (#1677)
                self._set_error(download_id, 'Deezer login failed — expired ARL, '
                                             'or the ARL in Settings is invalid')
            else:
                self._set_error(download_id, 'Deezer would not return this track '
                                             '(not available in your region, or removed)')
            return None

        track_token = track_data.get('TRACK_TOKEN', '')
        if not track_token:
            self._set_error(download_id, 'No track token available')
            return None

        # Determine quality and get media URL with fallback
        media_url = None
        actual_quality = None
        allow_fallback = self._config.get('deezer_download.allow_fallback', True)

        requested_quality = quality_tier_for_source(
            'deezer', default=self._quality,
        )

        if allow_fallback:
            quality_order = _QUALITY_ORDER.copy()
            try:
                pref_idx = quality_order.index(requested_quality)
                quality_order = quality_order[pref_idx:]
            except ValueError:
                pass
        else:
            quality_order = [requested_quality]

        for q in quality_order:
            url = self._get_media_url(track_token, q)
            if url:
                media_url = url
                actual_quality = q
                break

        if not media_url:
            # no license token = the login itself is broken, not the plan
            self._set_error(download_id, (
                'Deezer login has no license token, refresh your ARL in Settings'
                if not getattr(self, '_license_token', None) else
                'No media URL available (may require higher subscription tier)'))
            return None

        if actual_quality != requested_quality:
            logger.info(f"Quality fallback: {requested_quality} → {actual_quality} for {display_name}")

        ext = '.flac' if actual_quality == 'flac' else '.mp3'
        safe_name = self._sanitize_filename(display_name)
        from core.downloads.own_path import own_download_path
        out_path = str(own_download_path(self.download_path / f"{safe_name}{ext}", download_id))

        # Download and decrypt
        try:
            bf_key = _get_blowfish_key(track_id)
            resp = self._session.get(media_url, stream=True, timeout=30)
            resp.raise_for_status()

            total_size = int(resp.headers.get('content-length', 0))
            if self._engine is not None:
                self._engine.update_record('deezer', download_id, {'size': total_size})

            downloaded = 0
            chunk_index = 0
            start_time = time.time()

            with open(out_path, 'wb') as f:
                for raw_chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                    if not raw_chunk:
                        continue

                    # Check for cancellation/shutdown
                    if self.shutdown_check and self.shutdown_check():
                        if self._engine is not None:
                            self._engine.update_record('deezer', download_id, {'state': 'Aborted'})
                        try:
                            os.remove(out_path)
                        except OSError:
                            pass
                        return None

                    if self._is_cancelled(download_id):
                        try:
                            os.remove(out_path)
                        except OSError:
                            pass
                        return None

                    # Decrypt every 3rd chunk (Deezer's encryption pattern)
                    if chunk_index % 3 == 0 and len(raw_chunk) == _CHUNK_SIZE:
                        chunk_to_write = _decrypt_chunk(raw_chunk, bf_key)
                    else:
                        chunk_to_write = raw_chunk

                    f.write(chunk_to_write)
                    downloaded += len(raw_chunk)
                    chunk_index += 1

                    # Update progress
                    elapsed = time.time() - start_time
                    speed = int(downloaded / elapsed) if elapsed > 0 else 0
                    progress = (downloaded / total_size * 100) if total_size > 0 else 0

                    if self._engine is not None:
                        self._engine.update_record('deezer', download_id, {
                            'transferred': downloaded,
                            'progress': min(progress, 99.9),
                            'speed': speed,
                        })

            # Validate file size
            file_size = os.path.getsize(out_path)
            if file_size < _MIN_FILE_SIZE:
                logger.warning(f"Downloaded file too small ({file_size} bytes): {out_path}")
                try:
                    os.remove(out_path)
                except OSError:
                    pass
                self._set_error(download_id, f'File too small ({file_size} bytes)')
                return None

            logger.info(f"Deezer download complete: {out_path} ({file_size / 1048576:.1f} MB, {actual_quality})")
            return out_path

        except Exception as e:
            logger.error(f"Download error for {display_name}: {e}")
            try:
                os.remove(out_path)
            except OSError:
                pass
            self._set_error(download_id, str(e))
            return None

    # ─── Download Status ─────────────────────────────────────────

    def _record_to_status(self, record: dict) -> DownloadStatus:
        return DownloadStatus(
            id=record['id'],
            filename=record['filename'],
            username=record['username'],
            state=record['state'],
            progress=record['progress'],
            size=record.get('size', 0),
            transferred=record.get('transferred', 0),
            speed=record.get('speed', 0),
            file_path=record.get('file_path'),
            error=record.get('error'),
        )

    async def get_all_downloads(self) -> List[DownloadStatus]:
        if self._engine is None:
            return []
        return [
            self._record_to_status(record)
            for record in self._engine.iter_records_for_source('deezer')
        ]

    async def get_download_status(self, download_id: str) -> Optional[DownloadStatus]:
        if self._engine is None:
            return None
        record = self._engine.get_record('deezer', download_id)
        return self._record_to_status(record) if record is not None else None

    async def cancel_download(self, download_id: str, username: str = None,
                              remove: bool = False) -> bool:
        if self._engine is None:
            return False
        if self._engine.get_record('deezer', download_id) is None:
            return False
        self._engine.update_record('deezer', download_id, {'state': 'Cancelled'})
        if remove:
            self._engine.remove_record('deezer', download_id)
        return True

    async def clear_all_completed_downloads(self) -> bool:
        if self._engine is None:
            return True
        terminal = {'Completed, Succeeded', 'Cancelled', 'Errored', 'Aborted'}
        for record in list(self._engine.iter_records_for_source('deezer')):
            if record.get('state') in terminal:
                self._engine.remove_record('deezer', record['id'])
        return True

    # ─── Utilities ───────────────────────────────────────────────

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        """Sanitize a string for use as a filename."""
        import re
        name = re.sub(r'[<>:"/\\|?*]', '', name)
        name = name.strip('. ')
        return name[:200] if name else 'unknown'
