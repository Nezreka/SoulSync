from core.library.navidrome_identity import validated_playlist_write
import http.cookiejar
import os
import threading

import requests
from requests.adapters import HTTPAdapter
import hashlib
import secrets
import time
from typing import List, Optional, Dict, Any, Tuple, Union
from datetime import datetime
from urllib.parse import urlencode
import json
from utils.logging_config import get_logger
from core.settings import config_manager

# Shared dataclasses live in the neutral media_server package — every
# server client used to define a near-identical XTrackInfo /
# XPlaylistInfo. Lifted to one canonical type so consumers (matching
# engine, sync service) get a single import.
from core.media_server.types import TrackInfo, PlaylistInfo

logger = get_logger("navidrome_client")


# one kept-alive connection pool for every subsonic call. a bare requests.get
# opens a new connection, and python caches no dns, so each api call was also
# a dns lookup: a pi-hole saw 1,000+ an hour from soulsync. the pool reuses
# connections, so a lookup happens per new connection, not per call. subsonic
# auth rides in the params, and cookies are refused so nothing one caller
# (or one profile acting as its own user) gets back can follow another's call.
# The Subsonic error code of the last call this thread made, None when it
# succeeded or never reached an answer (timeout, HTTP error, bad JSON). Per
# thread, because the client is shared and its last_api_error is not: a
# caller that acts on "not found" (code 70) must read its own call's code.
_call_outcome = threading.local()


def last_call_api_error_code():
    """The Subsonic error code of this thread's last Navidrome call, or None."""
    return getattr(_call_outcome, 'code', None)


def record_api_error_code(code):
    """Note the Subsonic error code of this thread's call (None for success
    or no answer). _make_request does it; test doubles may too."""
    _call_outcome.code = code


_http_session: Optional[requests.Session] = None
_http_session_lock = threading.Lock()


def _http() -> requests.Session:
    global _http_session
    if _http_session is None:
        with _http_session_lock:
            if _http_session is None:
                session = requests.Session()
                session.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
                adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16)
                session.mount('http://', adapter)
                session.mount('https://', adapter)
                _http_session = session
    return _http_session


# ── multi-library support (#2031) ──────────────────────────────────────────
# navidrome holds more than one library, each with its own users, since
# 0.58. before that a server had one library, so an own library per profile
# needed a second server. the version is what ping answers (opensubsonic
# serverVersion); it is remembered in the db so a restart with navidrome
# still down does not flip own-library profiles back to the shared folder.
MULTI_LIBRARY_MIN_VERSION = (0, 58)
_SERVER_VERSION_PREF = 'navidrome_server_version'
_server_version: Optional[str] = None
_server_version_loaded = False
_server_version_lock = threading.Lock()


def parse_server_version(text) -> Optional[Tuple[int, ...]]:
    """(major, minor, patch) from navidrome's serverVersion, e.g.
    '0.58.0 (fc4e5a4)' or 'v0.64.2'. None when it is not a version."""
    if not text:
        return None
    import re
    m = re.search(r'(\d+)\.(\d+)(?:\.(\d+))?', str(text))
    if not m:
        return None
    return tuple(int(p or 0) for p in m.groups())


def known_server_version() -> Optional[str]:
    """the navidrome version last seen on ping, from memory or the db."""
    global _server_version, _server_version_loaded
    if _server_version is not None or _server_version_loaded:
        return _server_version
    with _server_version_lock:
        if not _server_version_loaded:
            try:
                from database.music_database import get_database
                saved = get_database().get_preference(_SERVER_VERSION_PREF)
                if saved and _server_version is None:
                    _server_version = str(saved)
            except Exception as exc:  # noqa: BLE001 - no db: unknown version
                logger.debug("navidrome version lookup failed: %s", exc)
            _server_version_loaded = True
    return _server_version


def remember_server_version(text) -> None:
    """keep what ping said. a change that flips multi-library support drops
    the cached library scopes so every profile re-reads its library."""
    global _server_version, _server_version_loaded
    if not text:
        return
    text = str(text)
    before = known_server_version()
    if before == text:
        return
    with _server_version_lock:
        _server_version = text
        _server_version_loaded = True
    try:
        from database.music_database import get_database
        get_database().set_preference(_SERVER_VERSION_PREF, text)
    except Exception as exc:  # noqa: BLE001 - memory still has it
        logger.debug("could not save the navidrome version: %s", exc)
    if multi_library_supported(before) != multi_library_supported(text):
        try:
            from core.library_scope import invalidate_library_scope_cache
            invalidate_library_scope_cache()
        except Exception:  # noqa: BLE001, S110 - the 30s cache runs out anyway
            pass


def multi_library_supported(version=None) -> bool:
    """whether this navidrome can keep a library per profile (0.58+). with
    no version given, the one last seen. an unknown version is not enough:
    routing a download into a folder the server will never show is worse
    than the shared folder."""
    parsed = parse_server_version(version if version is not None else known_server_version())
    return bool(parsed and parsed[:2] >= MULTI_LIBRARY_MIN_VERSION)


def _reset_server_version_for_tests() -> None:
    global _server_version, _server_version_loaded
    with _server_version_lock:
        _server_version = None
        _server_version_loaded = False


from core.media_server.items import MediaAlbum, MediaArtist, MediaTrack, parse_iso_date


class NavidromeArtist(MediaArtist):
    """Subsonic artist. Shape owned by ``core.media_server.items``."""
    server = 'navidrome'

    def __init__(self, navidrome_data: Dict[str, Any], client: 'NavidromeClient'):
        artist_id = navidrome_data.get('id', '')
        super().__init__(
            artist_id,
            navidrome_data.get('name', 'Unknown Artist'),
            client=client,
            data=navidrome_data,
            added_at=parse_iso_date(navidrome_data.get('dateAdded')),
            # TODO: Map Navidrome genre data to match Plex format
            genres=[],
            summary=navidrome_data.get('biography', '') or '',
            # Subsonic getCoverArt API for artist images
            thumb=f"/rest/getCoverArt?id={artist_id}" if artist_id else None,
        )

class NavidromeAlbum(MediaAlbum):
    """Subsonic album. Shape owned by ``core.media_server.items``."""
    server = 'navidrome'

    def __init__(self, navidrome_data: Dict[str, Any], client: 'NavidromeClient'):
        album_id = navidrome_data.get('id', '')
        # Navidrome exposes the stable artwork key as ``coverArt``. Falling
        # back to the album ID keeps compatibility with older responses while
        # ensuring library refreshes do not mark albums as artless.
        cover_id = navidrome_data.get('coverArt') or album_id
        super().__init__(
            album_id,
            navidrome_data.get('name', 'Unknown Album'),
            client=client,
            data=navidrome_data,
            added_at=parse_iso_date(navidrome_data.get('created')),
            year=navidrome_data.get('year'),
            thumb=f"/rest/getCoverArt?id={cover_id}" if cover_id else None,
            artist_id=navidrome_data.get('artistId', ''),
        )

def _entry_artist_names(raw: Dict[str, Any]) -> List[str]:
    """Artist names on a subsonic song: the opensubsonic ``artists`` list
    plus the plain ``artist`` string."""
    names = [a.get('name') for a in (raw.get('artists') or [])
             if isinstance(a, dict) and a.get('name')]
    if raw.get('artist'):
        names.append(str(raw['artist']))
    return names


class NavidromeTrack(MediaTrack):
    """Subsonic song. Shape owned by ``core.media_server.items``."""
    server = 'navidrome'

    def __init__(self, navidrome_data: Dict[str, Any], client: 'NavidromeClient'):
        # File size in bytes (Subsonic <song size="..."/>) powers the
        # Library Disk Usage card on Stats. None when the server didn't
        # report a size (rare but possible for streaming-only nodes).
        _nv_size = navidrome_data.get('size')
        try:
            file_size = int(_nv_size) if _nv_size else None
        except (TypeError, ValueError):
            file_size = None
        super().__init__(
            navidrome_data.get('id', ''),
            navidrome_data.get('title', 'Unknown Track'),
            client=client,
            data=navidrome_data,
            added_at=parse_iso_date(navidrome_data.get('created')),
            duration_ms=navidrome_data.get('duration', 0) * 1000,  # seconds on the wire
            track_number=navidrome_data.get('track'),
            disc_number=navidrome_data.get('discNumber'),
            year=navidrome_data.get('year'),
            user_rating=navidrome_data.get('userRating'),
            path=navidrome_data.get('path'),           # e.g. "/music/Artist/Album/track.flac"
            bitrate_kbps=navidrome_data.get('bitRate'),  # e.g. 320
            file_size=file_size,
            suffix=navidrome_data.get('suffix'),       # e.g. "flac", "mp3"
            musicbrainz_id=navidrome_data.get('musicBrainzId'),
            album_id=navidrome_data.get('albumId', ''),
            artist_ids=[navidrome_data.get('artistId', '')],
        )

from core.media_server.base import MediaServerBase
from core.media_server.contract import Capability


class NavidromeClient(MediaServerBase):
    # update_artist_* and update_album_poster exist but only log "not
    # implemented", so METADATA_WRITE is not declared. Navidrome picks up
    # tag changes on disk by itself (TAGS_AUTODETECTED).
    CAPABILITIES = frozenset({
        Capability.SEARCH, Capability.RECENTLY_ADDED, Capability.SCAN_TRIGGER,
        Capability.LIBRARY_STATS, Capability.PLAYLISTS, Capability.PLAYLIST_IMAGE,
        Capability.PLAY_HISTORY, Capability.CURATION_SIGNALS, Capability.PER_USER_VIEWS,
        Capability.TAGS_AUTODETECTED,
    })

    def scan_hints(self):
        return {'preparing_message': 'Connecting to Navidrome server...',
                'caches_listings': True}

    def post_scan(self, database) -> bool:
        """Merge same-path duplicate rows a rescan rekeyed. The pre-check and
        the repair live in core.library.navidrome_identity (the one place
        that knows the table layout); this is the shared hook name so the
        worker can stop branching on the server type."""
        if database is None:
            return False
        try:
            from core.library.navidrome_identity import repair_if_needed
            repaired = repair_if_needed(database, self)
            if repaired:
                logger.info("Navidrome identity repair: %s obsolete same-path rows merged", repaired)
            return True
        except Exception as exc:
            logger.warning("Navidrome identity repair skipped: %s", exc)
            return False

    def image_url(self, thumb):
        """A getCoverArt reference becomes the SoulSync proxy path
        /api/navidrome/cover/<id>: the proxy authenticates and caches when
        the image is requested, so no salted auth URL is built here or
        stored in library JSON. Any other /rest/ path gets Subsonic auth."""
        if not thumb:
            return None
        from urllib.parse import parse_qs, quote, urlparse
        parsed = urlparse(thumb)
        cover_id = parse_qs(parsed.query).get('id', [''])[0]
        if parsed.path.rstrip('/').endswith('/getCoverArt') and cover_id:
            return '/api/navidrome/cover/' + quote(cover_id, safe='')
        if not (self.base_url and self.username and self.password):
            return None
        path = thumb if thumb.startswith('/rest/') else parsed.path
        if not path.startswith('/rest/'):
            return None
        import hashlib
        import secrets
        salt = secrets.token_hex(6)
        token = hashlib.md5((self.password + salt).encode()).hexdigest()
        separator = '&' if '?' in path else '?'
        return f"{self.base_url.rstrip('/')}{path}{separator}u={self.username}&t={token}&s={salt}&v=1.16.1&c=SoulSync&f=json"

    def user_view(self, identity):
        """``as_user`` under the shared hook name (see MediaServerBase).
        an own-library profile's identity also names its music folder
        (#2031), and then the view reads that library only."""
        username = (identity or {}).get('username')
        password = (identity or {}).get('password')
        if not (username and password):
            return None
        return self.as_user(username, password, music_folder_id=(identity or {}).get('music_folder_id'))

    def __init__(self):
        self.base_url: Optional[str] = None
        self.username: Optional[str] = None
        self.password: Optional[str] = None
        self.music_folder_id: Optional[str] = None
        self._connection_attempted = False
        self._is_connecting = False
        self._last_connect_attempt = 0.0   # monotonic time of the last connect try

        # Cache for performance
        self._artist_cache = {}
        self._album_cache = {}
        self._track_cache = {}
        # play data per (user, album): the songs from the last getAlbum, kept
        # until the album's own played / playCount moves (see _played_songs)
        self._album_play_cache: Dict[tuple, tuple] = {}
        self._folder_album_ids: Optional[set] = None  # Album IDs in selected music folder

        # Progress callback for UI updates
        self._progress_callback = None

        # Server IDs the most recent validated playlist write could not
        # resolve (navidrome no longer has them), recorded by the guard
        # in core.library.navidrome_identity so the sync layer can stop
        # counting those tracks as synced (#1754). Cleared when a write
        # starts and set when it reaches track resolution, so it always
        # describes the latest write that got that far; on a per-user
        # view the record lives on the view, the object its caller holds.
        self._last_validated_write_skipped: list = []
        # ids an append took off as old wrong matches (#1801), read by the guard
        self._last_append_removed: list = []

    def set_progress_callback(self, callback):
        """Set callback function for progress updates"""
        self._progress_callback = callback

    def reload_config(self):
        """Reset connection state so next ensure_connection() re-reads config."""
        self.base_url = None
        self.username = None
        self.password = None
        self.music_folder_id = None
        self._connection_attempted = False
        self._artist_cache.clear()
        self._album_cache.clear()
        self._track_cache.clear()
        self._folder_album_ids = None
        logger.info("Navidrome client config reset — will reconnect with new settings")

    def get_music_folders(self) -> list:
        """Get available music folders from Navidrome."""
        if not self.ensure_connection():
            return []
        return self._fetch_music_folders()

    def _fetch_music_folders(self) -> list:
        """Fetch + parse the Navidrome music folders. Assumes the connection is
        already established (base_url/username set) and does NOT call
        ensure_connection — so it is safe to call from inside _setup_client's
        restore step without re-entering the connection guard (which would
        otherwise bail with _is_connecting=True and return an empty list)."""
        try:
            response = self._make_request('getMusicFolders')
            if not response:
                return []
            folders_data = response.get('musicFolders', {})
            folder_list = folders_data.get('musicFolder', [])
            if isinstance(folder_list, dict):
                folder_list = [folder_list]
            return [{'title': f.get('name', 'Unknown'), 'key': str(f.get('id', ''))} for f in folder_list]
        except Exception as e:
            logger.error(f"Error getting music folders: {e}")
            return []

    def set_music_folder_by_name(self, folder_name: str) -> bool:
        """Set the active music folder by name."""
        try:
            folders = self.get_music_folders()
            for folder in folders:
                if folder['title'] == folder_name:
                    self.music_folder_id = folder['key']
                    self._folder_album_ids = None  # Invalidate album filter cache
                    logger.info(f"Set music folder to: {folder_name} (ID: {self.music_folder_id})")
                    from database.music_database import MusicDatabase
                    db = MusicDatabase()
                    # Persist the id (stable across renames) as the primary key,
                    # keep the name for display + back-compat fallback.
                    db.set_preference('navidrome_music_folder', folder_name)
                    db.set_preference('navidrome_music_folder_id', folder['key'])
                    return True
            # If folder_name is empty, clear the selection
            if not folder_name:
                self.music_folder_id = None
                self._folder_album_ids = None  # Invalidate album filter cache
                from database.music_database import MusicDatabase
                db = MusicDatabase()
                db.set_preference('navidrome_music_folder', '')
                db.set_preference('navidrome_music_folder_id', '')
                logger.info("Cleared music folder selection — will use all libraries")
                return True
            logger.warning(f"Music folder '{folder_name}' not found")
            return False
        except Exception as e:
            logger.error(f"Error setting music folder: {e}")
            return False

    # A failed connect used to latch the client "disconnected" until the user hit
    # the manual Test button (a transient ping failure nukes the creds in
    # _setup_client). Re-attempt at most this often so it self-heals on its own.
    _RECONNECT_THROTTLE_S = 20.0

    def ensure_connection(self) -> bool:
        """Ensure connection to Navidrome with lazy init + self-healing retry.

        Already connected → return True. A prior FAILED attempt no longer latches
        forever: once _RECONNECT_THROTTLE_S has elapsed it re-attempts, so a
        transient ping failure (network blip, Navidrome busy mid-scan) recovers by
        itself instead of needing the manual "Test" reconnect."""
        if self.base_url is not None and self.username is not None:
            return True

        if self._is_connecting:
            return False

        # Disconnected but attempted recently → don't hammer; let it heal on the
        # next check past the throttle window.
        if self._connection_attempted and \
                (time.monotonic() - self._last_connect_attempt) < self._RECONNECT_THROTTLE_S:
            return False

        self._is_connecting = True
        self._last_connect_attempt = time.monotonic()
        try:
            self._setup_client()
            return self.base_url is not None and self.username is not None
        finally:
            self._is_connecting = False
            self._connection_attempted = True

    def _setup_client(self):
        """Setup Navidrome client configuration"""
        config = config_manager.get_navidrome_config()

        if not config.get('base_url'):
            logger.warning("Navidrome server URL not configured")
            return

        if not config.get('username') or not config.get('password'):
            logger.warning("Navidrome username/password not configured")
            return

        self.base_url = config['base_url'].rstrip('/')
        self.username = config['username']
        self.password = config['password']

        try:
            # Test connection with ping
            response = self._make_request('ping')
            if response and response.get('status') == 'ok':
                # 'version' is the subsonic api version; navidrome's own is
                # serverVersion, and own libraries hang on it (#2031)
                server_version = response.get('serverVersion') or response.get('version', 'Unknown')
                logger.info(f"Successfully connected to Navidrome server version: {server_version}")
                remember_server_version(response.get('serverVersion'))

                # Restore saved music folder preference
                try:
                    from database.music_database import MusicDatabase
                    db = MusicDatabase()
                    saved_id = db.get_preference('navidrome_music_folder_id')
                    saved_folder = db.get_preference('navidrome_music_folder')
                    if saved_id or saved_folder:
                        # Use the non-reentrant fetch: we're still inside
                        # ensure_connection() here (_is_connecting=True), so the
                        # public get_music_folders() would re-enter the guard and
                        # return [], silently dropping the saved selection.
                        folders = self._fetch_music_folders()
                        # Match by id first (stable across renames in Navidrome);
                        # fall back to name for installs saved before the id was
                        # persisted.
                        matched = None
                        if saved_id:
                            matched = next((f for f in folders if f['key'] == str(saved_id)), None)
                        if matched is None and saved_folder:
                            matched = next((f for f in folders if f['title'] == saved_folder), None)
                        if matched is not None:
                            self.music_folder_id = matched['key']
                            logger.info(f"Restored music folder preference: {matched['title']} (ID: {self.music_folder_id})")
                            # Self-heal drifted prefs: a pre-id install (no saved
                            # id) or a folder renamed in Navidrome (stale name).
                            # id stays the durable key; name is kept fresh so the
                            # settings dropdown highlights the right option.
                            if str(saved_id or '') != matched['key'] or (saved_folder or '') != matched['title']:
                                try:
                                    db.set_preference('navidrome_music_folder_id', matched['key'])
                                    db.set_preference('navidrome_music_folder', matched['title'])
                                except Exception as heal_err:
                                    logger.debug(f"Could not self-heal music folder prefs: {heal_err}")
                except Exception as e:
                    logger.warning(f"Could not restore music folder preference: {e}")
            else:
                logger.error(f"Failed to connect to Navidrome server at {self.base_url}/rest/ping — check URL and network connectivity")
                self.base_url = None
                self.username = None
                self.password = None

        except Exception as e:
            logger.error(f"Failed to connect to Navidrome server at {self.base_url}/rest/ping: {e}")
            self.base_url = None
            self.username = None
            self.password = None

    def _generate_auth_params(self, username: str = None, password: str = None) -> Dict[str, str]:
        """Generate authentication parameters for Subsonic API.

        ``username``/``password`` override the configured account. Subsonic
        scopes starred items and ratings to the AUTHENTICATED user and offers
        no admin impersonation for them, so reading another user's curation
        genuinely requires their own credentials (playlists are the exception —
        ``getPlaylists`` takes an admin-only ``username`` parameter).
        """
        user = username or self.username
        secret = password if username else (password or self.password)
        if not user or not secret:
            # No usable identity. Returning {} would send an UNAUTHENTICATED
            # request that fails confusingly at the server; the caller treats
            # an empty dict as "cannot authenticate" and skips the call.
            if username and not password:
                logger.warning("Navidrome: no password for user %r — skipping "
                               "their request rather than sending it unauthenticated",
                               username)
            return {}

        # Generate random salt (at least 6 characters)
        salt = secrets.token_hex(8)
        # Calculate token: md5(password + salt)
        token = hashlib.md5((secret + salt).encode()).hexdigest()

        return {
            'u': user,
            't': token,
            's': salt,
            'v': '1.16.1',  # API version
            'c': 'SoulSync',  # Client name
            'f': 'json'  # Response format
        }

    # Fixed salt for cover-art URLs ONLY. Subsonic token auth (t=md5(password
    # +salt), s=salt) does not require a unique salt per request, and a stable
    # one makes the cover URL deterministic — so the image cache and the
    # browser cache actually HIT. The rotating salt from _generate_auth_params
    # would make every request a unique URL → cache miss every time + a dead,
    # never-reused cache row per fetch (#766 review). The password is never
    # exposed either way (only its salted md5).
    _COVER_ART_SALT = 'soulsync-cover'

    def image_fetch_url(self, thumb) -> Optional[str]:
        """the absolute, authenticated URL SoulSync's OWN code downloads an
        image from. ``image_url`` answers for the browser: a getCoverArt
        reference becomes the proxy path /api/navidrome/cover/<id>, which a
        page can load and a server-side download can't. the re-tagger and
        the cover.jpg writer took that path, found it wasn't http, and
        wrote no cover for any album whose art came from Navidrome (#2293).
        takes the stored reference or the proxy path."""
        if not thumb:
            return None
        from urllib.parse import parse_qs, unquote, urlparse
        parsed = urlparse(str(thumb))
        cover_id = ''
        if parsed.path.rstrip('/').endswith('getCoverArt'):
            cover_id = parse_qs(parsed.query).get('id', [''])[0]
        elif parsed.path.startswith('/api/navidrome/cover/'):
            cover_id = unquote(parsed.path[len('/api/navidrome/cover/'):])
        if cover_id:
            # a fresh process (a repair worker) asks before anything connected:
            # with no base url every navidrome cover failed quietly (#2383)
            if not self.base_url:
                try:
                    self.ensure_connection()
                except Exception as e:  # noqa: BLE001
                    logger.debug("navidrome connect for a cover failed: %s", e)
            return self.build_cover_art_url(cover_id)
        url = self.image_url(thumb)
        return url if url and str(url).startswith(('http://', 'https://')) else None

    def find_album_cover_ref(self, artist: str, album: str) -> Optional[str]:
        """the cover reference of this album as navidrome has it now, in the
        form the library stores ('/rest/getCoverArt?id=<album id>'), or None.

        navidrome derives an album's id from its album-level tags, so a
        re-tag (or navidrome's own rescan) can give the album a new id and
        the stored one answers "Artwork not found" (error 70) for good. the
        album is found again by its title and artist (#2383)."""
        title = str(album or '').strip()
        if not title or not self.ensure_connection():
            return None
        from core.text.normalize import normalize_for_comparison as norm
        params = {'query': title, 'songCount': 0, 'artistCount': 0, 'albumCount': 25}
        if self.music_folder_id:
            params['musicFolderId'] = self.music_folder_id
        try:
            response = self._make_request('search3', params)
        except Exception as e:  # noqa: BLE001
            logger.debug("navidrome album search failed for %r: %s", title, e)
            return None
        albums = ((response or {}).get('searchResult3') or {}).get('album') or []
        want_title, want_artist = norm(title), norm(artist or '')
        for found in albums:
            if norm(found.get('name') or found.get('title') or '') != want_title:
                continue
            have_artist = norm(found.get('artist') or '')
            # the same title by someone else is someone else's cover
            if want_artist and have_artist and want_artist not in have_artist and have_artist not in want_artist:
                continue
            if found.get('id'):
                return f"/rest/getCoverArt?id={found['id']}"
        return None

    def build_cover_art_url(self, cover_id, size=None) -> Optional[str]:
        """Absolute, Subsonic-authenticated getCoverArt URL for ``cover_id``.

        Deterministic for a given (server, password, cover_id) so it caches.
        The web layer proxies this to the browser (sync editor + modals).
        Returns ``None`` when not connected or no id was supplied. #766: the
        ``/api/navidrome/cover/<id>`` route had no working URL behind it, so
        every Navidrome cover came back blank."""
        if not self.base_url or not cover_id:
            return None
        if not self.username or not self.password:
            return None
        salt = self._COVER_ART_SALT
        token = hashlib.md5((self.password + salt).encode()).hexdigest()
        params = {
            'u': self.username,
            't': token,
            's': salt,
            'v': '1.16.1',
            'c': 'SoulSync',
            'f': 'json',  # harmless for getCoverArt — it returns image binary
            'id': str(cover_id),
        }
        if size:
            params['size'] = str(size)
        return f"{self.base_url}/rest/getCoverArt?{urlencode(params)}"

    def build_stream_url(self, track_id, max_bitrate=0) -> Optional[str]:
        """Absolute, Subsonic-authenticated ``/rest/stream`` URL for a song.

        Lets SoulSync play a Navidrome library track by proxying the server's
        own stream API — so playback works WITHOUT mounting the music into the
        SoulSync container (#809: SoulSync otherwise reads library files off
        disk, which fails when the user hasn't mirror-mounted the library).
        ``max_bitrate`` 0 = no transcode (original file). Returns None when not
        connected / no id."""
        if not self.base_url or not track_id:
            return None
        if not self.username or not self.password:
            return None
        salt = secrets.token_hex(8)
        token = hashlib.md5((self.password + salt).encode()).hexdigest()
        params = {
            'u': self.username, 't': token, 's': salt,
            'v': '1.16.1', 'c': 'SoulSync',
            'id': str(track_id),
        }
        if max_bitrate and int(max_bitrate) > 0:
            params['maxBitRate'] = str(int(max_bitrate))
        return f"{self.base_url}/rest/stream?{urlencode(params)}"

    # Subsonic endpoints that modify data — use POST to avoid URL length limits
    _WRITE_ENDPOINTS = frozenset({
        'createPlaylist', 'updatePlaylist', 'deletePlaylist',
        'star', 'unstar', 'scrobble', 'setRating',
        'createShare', 'updateShare', 'deleteShare',
        'createUser', 'updateUser', 'deleteUser',
        'createBookmark', 'deleteBookmark',
        'startScan',
    })

    def _make_request(self, endpoint: str, params: Optional[Dict[str, Any]] = None,
                      as_user: Optional[tuple] = None, timeout=None) -> Optional[Dict[str, Any]]:
        """Make authenticated request to Navidrome Subsonic API.
        Uses POST for write operations (avoids URL length limits with large playlists).

        ``as_user`` is an optional ``(username, password)`` pair used INSTEAD of
        the configured account for this one call. It does not mutate the
        client, so concurrent callers cannot see each other's identity — the
        opposite of the ``_apply_profile_library`` pattern, which sets
        ``client.user_id`` on the shared singleton and leaks it to everyone.
        """
        # first, before any early return: a call that never reaches the
        # server must not leave the previous call's code behind
        record_api_error_code(None)
        if not self.base_url or not self.username:
            return None

        url = f"{self.base_url}/rest/{endpoint}"

        # Add authentication parameters
        auth_params = self._generate_auth_params(*(as_user or (None, None)))
        if not auth_params:
            return None  # no usable credentials — don't send an anonymous call
        if params:
            auth_params.update(params)

        try:
            # Use POST for write operations to avoid URL length limits
            # (e.g., createPlaylist with 161 songId params would exceed GET URL limits)
            if endpoint in self._WRITE_ENDPOINTS:
                response = _http().post(url, data=auth_params, timeout=timeout if timeout is not None else 30)
            else:
                response = _http().get(url, params=auth_params, timeout=timeout if timeout is not None else 60)
            response.raise_for_status()

            data = response.json()

            # Check for Subsonic API errors
            subsonic_response = data.get('subsonic-response', {})
            if subsonic_response.get('status') == 'failed':
                error = subsonic_response.get('error', {})
                error_message = error.get('message', 'Unknown error')
                record_api_error_code(error.get('code'))
                logger.error(f"Navidrome API error: {error_message}")
                # callers can inspect WHY (e.g. get_all_artists tells an
                # empty library apart from a broken one — #stale-artists)
                self.last_api_error = error_message
                return None

            self.last_api_error = None
            return subsonic_response

        except requests.exceptions.RequestException as e:
            logger.error(f"Navidrome API request failed for {url}: {e}")
            # never leave a STALE message (a previous call's 'empty') for the
            # verified-empty check to misread as this call's answer
            self.last_api_error = f"request failed: {e}"
            return None
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse Navidrome response: {e}")
            self.last_api_error = f"unparseable response: {e}"
            return None

    def is_connected(self) -> bool:
        """Connected = configured + last connect OK. When NOT connected, trigger a
        (throttled) reconnect attempt so the status self-heals instead of staying
        latched disconnected until a manual Test."""
        if not (self.base_url and self.username and self.password) and not self._is_connecting:
            self.ensure_connection()
        return (self.base_url is not None and
                self.username is not None and
                self.password is not None)

    def _empty_answer_is_verified(self, call: str) -> bool:
        """Whether a falsy Navidrome answer means "the library really is empty".

        Navidrome answers an EMPTY library with a hard Subsonic API error
        ('Library not found or empty') rather than an empty envelope
        (5BILLION's report). 'not found' and 'empty' share one message, so
        confirm the selected folder actually EXISTS before believing 'empty' —
        a wrong folder id must stay a FAILURE, because "empty" is the answer
        that authorises deleting the user's library rows.

        Shared by every fetch that can be asked about an empty library
        (``get_all_artists``, ``get_all_artist_ids``, ``get_all_album_ids``).
        It lives in ONE place deliberately: three rounds of this bug were fixed
        in `get_all_artists` alone while the removal-detection fetchers kept the
        original behaviour, which is why it kept bouncing back.
        """
        err = str(getattr(self, 'last_api_error', '') or '').lower()
        if 'empty' not in err:
            logger.error(
                "Navidrome: %s failed with non-empty error %r — treating as a "
                "failure (no stale removal)", call, err)
            return False

        folders = self._fetch_music_folders()
        # _fetch_music_folders normalizes to {'title', 'key'} (the settings
        # UI's shape) — NOT the raw subsonic {'id', 'name'}. Rounds 2-3 read
        # f['id'] here, so with a folder SELECTED `known` was always {'None'}
        # and this leg could never verify: 5BILLION kept getting the abort
        # toast through three "fixed" rounds, on exactly the config a user who
        # once had a library will have. The tests stayed green because their
        # fixtures stubbed id-shaped folders — the same wrong key as the
        # reader. 'id' is still read second in case another producer appears.
        known = {str(f.get('key') if f.get('key') is not None else f.get('id'))
                 for f in folders if isinstance(f, dict)}
        if self.music_folder_id and str(self.music_folder_id) in known:
            logger.info(
                "Navidrome: selected library %s exists but is empty (%s said %r) "
                "— verified empty, not a failure", self.music_folder_id, call, err)
            return True
        if not self.music_folder_id and isinstance(folders, list):
            # With NO folder selected there is no misconfigured id to protect
            # against: a server-wide 'empty' answer plus a live getMusicFolders
            # response IS a verified empty server.
            logger.info(
                "Navidrome: no folder selected, %s answered 'empty' and "
                "getMusicFolders responded (%d folder(s)) — verified empty, not "
                "a failure", call, len(folders))
            return True
        # Diagnose loudly: the NEXT report must say which leg failed instead of
        # a bare 'No artists found' toast.
        logger.error(
            "Navidrome: 'empty' answer to %s NOT verified — selected folder id "
            "%r, server's folder ids %s — treating as a failure (no stale "
            "removal). If the selected id is stale, re-pick the music folder in "
            "Settings.", call, self.music_folder_id, sorted(known))
        return False

    def get_all_artists(self) -> List[NavidromeArtist]:
        """Get all artists from the music library"""
        # last_fetch_failed lets callers tell "library is genuinely empty"
        # from "the fetch failed" — both come back as [] (#stale-artists).
        self.last_fetch_failed = True
        if not self.ensure_connection():
            logger.error("Not connected to Navidrome server")
            return []

        try:
            if self._progress_callback:
                self._progress_callback("Fetching artists from Navidrome...")

            params = {}
            if self.music_folder_id:
                params['musicFolderId'] = self.music_folder_id
            response = self._make_request('getArtists', params if params else None)
            if not response:
                if self._empty_answer_is_verified('getArtists'):
                    self.last_fetch_failed = False
                # otherwise a FAILURE, not an empty library
                return []

            if self._progress_callback:
                self._progress_callback("Processing artist data...")

            artists = []
            indexes = response.get('artists', {}).get('index', [])
            total_indexes = len(indexes)

            for i, index in enumerate(indexes):
                if self._progress_callback and total_indexes > 1:
                    progress_pct = int((i / total_indexes) * 100)
                    self._progress_callback(f"Processing artist index {i+1}/{total_indexes} ({progress_pct}%)")

                for artist_data in index.get('artist', []):
                    artist = NavidromeArtist(artist_data, self)
                    # Cache the artist for quick lookup
                    self._artist_cache[artist.ratingKey] = artist
                    artists.append(artist)

            if self._progress_callback:
                self._progress_callback(f"Retrieved {len(artists)} artists from Navidrome")

            logger.info(f"Retrieved {len(artists)} artists from Navidrome")
            self.last_fetch_failed = False
            return artists

        except Exception as e:
            logger.error(f"Error getting artists from Navidrome: {e}")
            return []

    def get_all_artist_ids(self) -> set:
        """Get all artist IDs from Navidrome (lightweight, for removal detection).

        Sets ``last_fetch_failed`` on the same contract as ``get_all_artists``:
        an empty set means "failed" unless this flag says otherwise. Removal
        detection reads it to tell a genuinely empty server from an API failure —
        without it, an empty library could never have its stale rows removed."""
        self.last_fetch_failed = True
        if not self.ensure_connection():
            return set()
        try:
            params = {}
            if self.music_folder_id:
                params['musicFolderId'] = self.music_folder_id
            response = self._make_request('getArtists', params if params else None)
            if not response:
                if self._empty_answer_is_verified('getArtists (ids)'):
                    self.last_fetch_failed = False
                return set()
            ids = set()
            for index in response.get('artists', {}).get('index', []):
                for artist_data in index.get('artist', []):
                    aid = artist_data.get('id')
                    if aid:
                        ids.add(str(aid))
            self.last_fetch_failed = False
            logger.info(f"Retrieved {len(ids)} artist IDs from Navidrome (lightweight)")
            return ids
        except Exception as e:
            logger.error(f"Error getting artist IDs from Navidrome: {e}")
            return set()

    def get_all_album_ids(self) -> set:
        """Get all album IDs from Navidrome (lightweight, paginated, for removal detection).

        Same ``last_fetch_failed`` contract as the artist fetchers. Note the
        pagination distinction: a falsy answer on the FIRST page can be a
        verified empty library, but a falsy answer part-way through is a partial
        read and must stay a failure — removing "stale" rows from a truncated
        catalogue would delete albums the server still has."""
        self.last_fetch_failed = True
        if not self.ensure_connection():
            return set()
        try:
            all_ids = set()
            page_size = 500
            offset = 0
            while True:
                params = {
                    'type': 'alphabeticalByName',
                    'size': page_size,
                    'offset': offset
                }
                if self.music_folder_id:
                    params['musicFolderId'] = self.music_folder_id
                response = self._make_request('getAlbumList2', params)
                if not response:
                    if offset == 0:
                        # Nothing read yet: this can be a verified empty library.
                        if self._empty_answer_is_verified('getAlbumList2'):
                            self.last_fetch_failed = False
                        return set()
                    # A LATER page failed, so what we hold is a truncated
                    # catalogue. Returning it would let removal detection treat
                    # the unread albums as deleted. Discard it and stay flagged
                    # as failed — the caller then skips removal entirely.
                    logger.error(
                        "Navidrome: getAlbumList2 failed at offset %d after %d "
                        "albums — partial read, discarding (no stale removal)",
                        offset, len(all_ids))
                    return set()
                album_list = response.get('albumList2', {}).get('album', [])
                if not album_list:
                    # An empty page IS an answer (Navidrome can return an empty
                    # list rather than erroring), so the catalogue is complete.
                    self.last_fetch_failed = False
                    break
                for album_data in album_list:
                    aid = album_data.get('id')
                    if aid:
                        all_ids.add(str(aid))
                if len(album_list) < page_size:
                    break
                offset += page_size
            self.last_fetch_failed = False
            logger.info(f"Retrieved {len(all_ids)} album IDs from Navidrome (lightweight)")
            return all_ids
        except Exception as e:
            logger.error(f"Error getting album IDs from Navidrome: {e}")
            return set()

    def get_albums_for_artist(self, artist_id: str) -> List[NavidromeAlbum]:
        """Get all albums for a specific artist"""
        return self.get_albums_for_artist_verified(artist_id)[0]

    def get_albums_for_artist_verified(self, artist_id: str) -> Tuple[List[NavidromeAlbum], bool]:
        """(albums, ok). ok is False when the request got no usable answer:
        not connected, request failed, api error. an empty list with ok True
        is an artist with no albums. the deep scan must tell the two apart,
        it deletes what it does not see."""
        # Check cache first
        if artist_id in self._album_cache:
            return self._album_cache[artist_id], True

        if not self.ensure_connection():
            return [], False

        try:
            # Get artist name for progress display
            artist_name = "Unknown Artist"
            if hasattr(self, '_artist_cache'):
                for cached_artist in self._artist_cache.values():
                    if getattr(cached_artist, 'ratingKey', None) == artist_id:
                        artist_name = getattr(cached_artist, 'title', 'Unknown Artist')
                        break

            if self._progress_callback:
                self._progress_callback(f"Fetching albums for artist {artist_name}...")

            params = {'id': artist_id}
            if self.music_folder_id:
                params['musicFolderId'] = self.music_folder_id
            response = self._make_request('getArtist', params)
            if not response:
                return [], False

            albums = []
            artist_data = response.get('artist', {})
            album_list = artist_data.get('album', [])

            if self._progress_callback and album_list:
                self._progress_callback(f"Processing {len(album_list)} albums...")

            for album_data in album_list:
                albums.append(NavidromeAlbum(album_data, self))

            # Filter to selected music folder if Navidrome didn't handle musicFolderId
            # on getArtist (not all Subsonic implementations support it on this endpoint)
            if self.music_folder_id and albums:
                folder_ids = self._get_folder_album_ids()
                if folder_ids is not None:
                    before = len(albums)
                    albums = [a for a in albums if a.ratingKey in folder_ids]
                    if len(albums) < before:
                        logger.debug(f"Filtered {before - len(albums)} albums outside selected music folder for artist {artist_id}")

            # Cache the result
            self._album_cache[artist_id] = albums

            return albums, True

        except Exception as e:
            logger.error(f"Error getting albums for artist {artist_id}: {e}")
            return [], False

    def _get_folder_album_ids(self) -> Optional[set]:
        """Get set of album IDs belonging to the selected music folder.
        Uses getAlbumList2 with musicFolderId to build the set, cached for reuse."""
        if self._folder_album_ids is not None:
            return self._folder_album_ids
        if not self.music_folder_id:
            return None
        try:
            album_ids = set()
            offset = 0
            page_size = 500
            complete = True
            while True:
                params = {
                    'type': 'alphabeticalByArtist',
                    'size': page_size,
                    'offset': offset,
                    'musicFolderId': self.music_folder_id
                }
                response = self._make_request('getAlbumList2', params)
                if not response:
                    # A failed page means the index is PARTIAL — never cache
                    # it: callers filter artists against this set, and a
                    # partial set would silently drop real albums (and, in a
                    # deep scan, their tracks) while looking fully trusted.
                    complete = False
                    break
                album_list = response.get('albumList2', {}).get('album', [])
                if not album_list:
                    break
                for a in album_list:
                    aid = a.get('id', '')
                    if aid:
                        album_ids.add(aid)
                if len(album_list) < page_size:
                    break
                offset += page_size
            if not complete:
                logger.warning("Music folder album index incomplete (page failed) — skipping folder filter this scan")
                return None
            self._folder_album_ids = album_ids
            logger.info(f"Built music folder album index: {len(album_ids)} albums in selected folder")
            return album_ids
        except Exception as e:
            logger.warning(f"Could not build music folder album index: {e}")
            return None

    def get_recently_added_albums(self, limit: int = 400) -> List[NavidromeAlbum]:
        """Get recently added albums from Navidrome using getAlbumList2 sorted by newest"""
        if not self.ensure_connection():
            return []

        try:
            albums = []
            page_size = min(limit, 500)
            offset = 0

            while len(albums) < limit:
                params = {
                    'type': 'newest',
                    'size': page_size,
                    'offset': offset
                }
                if self.music_folder_id:
                    params['musicFolderId'] = self.music_folder_id
                response = self._make_request('getAlbumList2', params)
                if not response:
                    break

                album_list = response.get('albumList2', {}).get('album', [])
                if not album_list:
                    break

                for album_data in album_list:
                    albums.append(NavidromeAlbum(album_data, self))

                if len(album_list) < page_size:
                    break  # No more pages

                offset += page_size

            logger.info(f"Retrieved {len(albums)} recently added albums from Navidrome")
            return albums[:limit]

        except Exception as e:
            logger.error(f"Error getting recently added albums from Navidrome: {e}")
            return []

    def get_album_census(self, should_stop=None, on_page=None) -> Optional[List[Dict[str, Any]]]:
        """every album in the library (the selected music folder), as Navidrome
        lists them: raw getAlbumList2 entries with id, songCount and artistId.
        500 a page, so a 5,000-album library is 10 requests. None when a page
        fails, so a short answer is never mistaken for a smaller library.

        ``should_stop`` is asked before every page (a stopped update gave up
        only after the whole list: about 500 pages, up to two hours, on a
        250k-album library); a stop answers None too. ``on_page(count)`` is
        called after every page, the update's sign of life."""
        if not self.ensure_connection():
            return None
        albums: List[Dict[str, Any]] = []
        seen: set = set()
        offset = 0
        page = 500
        while True:
            if should_stop is not None and should_stop():
                return None
            # newest first, not alphabetical: Navidrome pays for the offset,
            # and by name a page deep in a 250k-album list took 27s against
            # 3s for the first one (8s by date): the census went from about
            # three hours to under one. an album added meanwhile lands at the
            # front and pushes the rest back, so it shows up twice (dropped
            # below), never not at all
            params = {'type': 'newest', 'size': page, 'offset': offset}
            if self.music_folder_id:
                params['musicFolderId'] = self.music_folder_id
            response = self._make_request('getAlbumList2', params)
            if response is None:
                return None
            batch = response.get('albumList2', {}).get('album', [])
            if not isinstance(batch, list):
                batch = [batch] if batch else []
            for a in batch:
                if isinstance(a, dict) and a.get('id') and a['id'] not in seen:
                    seen.add(a['id'])
                    albums.append(a)
            if on_page is not None:
                try:
                    on_page(len(albums))
                except Exception as exc:  # noqa: BLE001 - a progress hook never stops the read
                    logger.debug(f"census progress hook failed: {exc}")
            if len(batch) < page or offset > 1_000_000:
                return albums
            offset += page

    def get_tracks_for_album(self, album_id: str) -> List[NavidromeTrack]:
        """Get all tracks for a specific album"""
        return self.get_tracks_for_album_verified(album_id)[0]

    def get_tracks_for_album_verified(self, album_id: str) -> Tuple[List[NavidromeTrack], bool]:
        """(tracks, ok). same contract as get_albums_for_artist_verified."""
        # Check cache first
        if album_id in self._track_cache:
            return self._track_cache[album_id], True

        if not self.ensure_connection():
            return [], False

        try:
            # Get album name for progress display
            album_name = "Unknown Album"
            if hasattr(self, '_album_cache'):
                for artist_albums in self._album_cache.values():
                    for cached_album in artist_albums:
                        if getattr(cached_album, 'ratingKey', None) == album_id:
                            album_name = getattr(cached_album, 'title', 'Unknown Album')
                            break
                    if album_name != "Unknown Album":
                        break

            if self._progress_callback:
                self._progress_callback(f"Fetching tracks for album {album_name}...")

            response = self._make_request('getAlbum', {'id': album_id})
            if not response:
                return [], False

            tracks = []
            album_data = response.get('album', {})
            track_list = album_data.get('song', [])

            if self._progress_callback and track_list:
                self._progress_callback(f"Processing {len(track_list)} tracks...")

            for track_data in track_list:
                tracks.append(NavidromeTrack(track_data, self))

            # Cache the result
            self._track_cache[album_id] = tracks

            return tracks, True

        except Exception as e:
            logger.error(f"Error getting tracks for album {album_id}: {e}")
            return [], False

    def get_artist_by_id(self, artist_id: str) -> Optional[NavidromeArtist]:
        """Get a specific artist by ID"""
        # Check cache first
        if artist_id in self._artist_cache:
            return self._artist_cache[artist_id]

        if not self.ensure_connection():
            return None

        try:
            response = self._make_request('getArtist', {'id': artist_id})
            if response and 'artist' in response:
                artist = NavidromeArtist(response['artist'], self)
                # Cache for future use
                self._artist_cache[artist_id] = artist
                return artist
            return None

        except Exception as e:
            logger.error(f"Error getting artist {artist_id}: {e}")
            return None

    def get_album_by_id(self, album_id: str) -> Optional[NavidromeAlbum]:
        """Get a specific album by ID"""
        if not self.ensure_connection():
            return None

        try:
            response = self._make_request('getAlbum', {'id': album_id})
            if response and 'album' in response:
                return NavidromeAlbum(response['album'], self)
            return None

        except Exception as e:
            logger.error(f"Error getting album {album_id}: {e}")
            return None

    def get_library_stats(self) -> Dict[str, int]:
        """Get library statistics"""
        if not self.ensure_connection():
            return {}

        try:
            # Get counts by making API calls
            stats = {}

            # Get artist count
            artists = self.get_all_artists()
            stats['artists'] = len(artists)

            # For albums and tracks, we'd need to iterate through all artists
            # This is expensive, so let's use reasonable estimates or make separate calls
            # For now, return what we can efficiently get
            stats['albums'] = 0
            stats['tracks'] = 0

            # TODO: Implement more efficient counting if Navidrome provides bulk stats

            return stats

        except Exception as e:
            logger.error(f"Error getting library stats: {e}")
            return {}

    _ALBUM_PLAY_CACHE_MAX = 2000

    def _played_songs(self, album: Dict[str, Any]) -> List[Dict[str, Any]]:
        """an album's songs with their play data, fetched only when the album's
        own played stamp or play count has moved since the last fetch.

        the listening poll asked getAlbum for up to 50 recent and 100 frequent
        albums every time, about 150 requests a poll per user whether anything
        was played or not. TheHomeGuy's Pi-hole rate-limited SoulSync at over
        1,000 an hour. the album list already carries both values, so a quiet
        poll is now the two list calls. play data is per user, so is the key.
        a server that sends neither value gets no caching at all."""
        album_id = album.get('id')
        if not album_id:
            return []
        mark = (album.get('played'), album.get('playCount'))
        cache = self._album_play_cache
        key = (self.username or '', str(album_id))
        if mark != (None, None):
            hit = cache.get(key)
            if hit and hit[0] == mark:
                return hit[1]
        resp = self._make_request('getAlbum', {'id': album_id})
        if not resp:
            return []
        songs = resp.get('album', {}).get('song', [])
        if not isinstance(songs, list):
            songs = [songs] if songs else []
        if mark != (None, None):
            if len(cache) >= self._ALBUM_PLAY_CACHE_MAX:
                cache.pop(next(iter(cache)))
            cache[key] = (mark, songs)
        return songs

    def get_play_history(self, limit=500):
        """Fetch recently played tracks via Subsonic API.

        Uses getAlbumList2 with type=recent to get recently played albums,
        then fetches tracks for each with their play dates.

        Returns list of dicts with: track_title, artist, album, played_at,
        duration_ms, track_id.
        """
        if not self.ensure_connection():
            return []

        try:
            response = self._make_request('getAlbumList2', {
                'type': 'recent',
                # limit=None (the one-off old-plays tagger) means "as much as
                # there is"; min(None, 500) raised and the tagger got nothing
                'size': min(limit or 500, 500),
            })
            if not response:
                return []

            album_list = response.get('albumList2', {}).get('album', [])
            if not isinstance(album_list, list):
                album_list = [album_list] if album_list else []

            results = []
            for album in album_list[:50]:  # Limit album fetches to avoid API spam
                for song in self._played_songs(album):
                    played = song.get('played')
                    if not played:
                        continue
                    results.append({
                        'track_title': song.get('title', ''),
                        'artist': song.get('artist', ''),
                        'album': song.get('album', ''),
                        'played_at': played,
                        'duration_ms': int(song.get('duration', 0)) * 1000,
                        'track_id': song.get('id', ''),
                    })

            logger.info(f"Retrieved {len(results)} play history entries from Navidrome")
            return results
        except Exception as e:
            logger.error(f"Error getting Navidrome play history: {e}")
            return []

    def get_track_play_counts(self):
        """Get play counts for tracks via Subsonic API.

        Uses getAlbumList2 type=frequent to find most-played albums,
        then reads playCount from each track.

        Returns dict of {track_id: play_count}.
        """
        if not self.ensure_connection():
            return {}

        try:
            response = self._make_request('getAlbumList2', {
                'type': 'frequent',
                'size': 500,
            })
            if not response:
                return {}

            album_list = response.get('albumList2', {}).get('album', [])
            if not isinstance(album_list, list):
                album_list = [album_list] if album_list else []

            counts = {}
            for album in album_list[:100]:
                for song in self._played_songs(album):
                    pc = song.get('playCount', 0)
                    if pc and pc > 0:
                        counts[song.get('id', '')] = pc

            logger.info(f"Retrieved play counts for {len(counts)} tracks from Navidrome")
            return counts
        except Exception as e:
            logger.error(f"Error getting Navidrome track play counts: {e}")
            return {}
            return {}

    def get_curation_signals(self, users=None):
        """What each user deliberately CHOSE about a track.

        Returns ``{username: [{path, favorite, rating, in_playlist}, ...]}``.

        ``users`` is an optional list of ``(username, password)`` pairs. Subsonic
        scopes ``getStarred2`` and ratings to the AUTHENTICATED user with no
        admin impersonation, so reading someone else's favourites really does
        need their own credentials — which is exactly what Cremonies described.
        the configured account is always read first, then each listed user,
        once per username. reading only the listed users used to drop the
        admin's own stars the moment anyone else had a login saved.

        Playlist membership is the exception: ``getPlaylists`` accepts an
        admin-only ``username`` parameter, so one admin credential can see
        whose playlists contain what.

        A user whose read fails is OMITTED rather than stored as empty — an
        empty set means "they like nothing", which would withdraw protection,
        and a transient failure must never do that.
        """
        if not self.ensure_connection():
            return {}

        accounts = []
        seen_names = set()
        for username, password in [(self.username, self.password), *(users or [])]:
            name = str(username or '').strip().lower()
            if not name or name in seen_names:
                continue
            seen_names.add(name)
            accounts.append((username, password))

        signals = {}
        for username, password in accounts:
            if not username:
                continue
            as_user = (username, password) if password else None
            per_track = {}
            ok = False

            # Favourites + ratings for this user.
            try:
                starred = self._make_request('getStarred2', as_user=as_user)
            except Exception as e:
                logger.warning(f"Navidrome curation: getStarred2 failed for {username}: {e}")
                starred = None
            if starred:
                ok = True
                songs = (starred.get('starred2') or {}).get('song') or []
                for song in songs if isinstance(songs, list) else [songs]:
                    path = (song or {}).get('path') or ''
                    if not path:
                        continue
                    entry = per_track.setdefault(
                        path, {'path': path, 'favorite': False,
                               'rating': None, 'in_playlist': False})
                    entry['favorite'] = True
                    if song.get('userRating') is not None:
                        entry['rating'] = song.get('userRating')

            # Playlist membership, read with the ADMIN account (this client's
            # configured credentials) on that user's behalf.
            try:
                listing = self._make_request('getPlaylists', {'username': username})
            except Exception as e:
                logger.debug(f"Navidrome curation: getPlaylists failed for {username}: {e}")
                listing = None
            for playlist in ((listing or {}).get('playlists') or {}).get('playlist', []) or []:
                pid = (playlist or {}).get('id')
                if not pid:
                    continue
                try:
                    detail = self._make_request('getPlaylist', {'id': pid})
                except Exception as e:
                    logger.debug(f"Navidrome curation: getPlaylist {pid} failed: {e}")
                    continue
                if not detail:
                    continue
                ok = True
                entries = (detail.get('playlist') or {}).get('entry') or []
                for song in entries if isinstance(entries, list) else [entries]:
                    path = (song or {}).get('path') or ''
                    if not path:
                        continue
                    entry = per_track.setdefault(
                        path, {'path': path, 'favorite': False,
                               'rating': None, 'in_playlist': False})
                    entry['in_playlist'] = True
                    entry.setdefault('playlists', []).append(str(playlist.get('name') or ''))

            if ok:
                signals[str(username)] = list(per_track.values())
        logger.info(f"Navidrome curation: signals for {len(signals)} user(s)")
        return signals

    def _playlist_owner_filter(self) -> Optional[str]:
        """the user whose playlists a NAME lookup may return: the configured
        account here, the bound user on a NavidromeUserView.

        subsonic lists other users' playlists too (every public one to
        everyone, every one to an admin), and a sync finds its playlist by
        name and then overwrites it, deleting "duplicates" on the way. with
        one profile syncing "Chill" as itself and another as the app account
        that would be one user's playlist stomping the other's. so a lookup
        by name only ever returns the caller's own playlists; get_all_playlists
        (the Server Playlists page) still lists everything the account sees."""
        return self.username

    def _owned_by_me(self, playlist: PlaylistInfo) -> bool:
        mine = self._playlist_owner_filter()
        if not mine or playlist.owner is None:
            return True      # nothing to compare against: the old behaviour
        return str(playlist.owner).lower() == str(mine).lower()

    def as_user(self, username: Optional[str], password: Optional[str],
                music_folder_id=None) -> 'NavidromeUserView':
        """this client, acting as one navidrome user (see NavidromeUserView).
        ``music_folder_id`` binds the view to one library (an own library,
        #2031); a view without one reads the shared client's folder pick.
        username None keeps the app account (only useful with a folder)."""
        if music_folder_id:
            return NavidromeUserView(self, username, password, music_folder_id=music_folder_id)
        return NavidromeUserView(self, username, password)

    def verify_user_login(self, username: str, password: str) -> tuple:
        """(ok, error) for a user's own login: one ping as that user. the
        profile settings page calls this before saving a per-profile login,
        so a typo is refused there and not discovered by a failing sync."""
        if not username or not password:
            return False, "username and password are required"
        if not self.ensure_connection():
            return False, "Navidrome is not connected"
        response = self._make_request('ping', as_user=(username, password))
        if response and response.get('status') == 'ok':
            return True, None
        return False, getattr(self, "last_api_error", None) or "Navidrome refused the login"

    def get_all_playlists(self) -> List[PlaylistInfo]:
        """Get all playlists from Navidrome server"""
        if not self.ensure_connection():
            return []

        try:
            response = self._make_request('getPlaylists')
            if not response:
                return []

            playlists = []
            playlists_data = response.get('playlists', {}).get('playlist', [])

            for playlist_data in playlists_data:
                playlist_info = PlaylistInfo(
                    id=playlist_data.get('id', ''),
                    title=playlist_data.get('name', 'Unknown Playlist'),
                    description=playlist_data.get('comment'),
                    duration=playlist_data.get('duration', 0) * 1000,  # Convert to milliseconds
                    leaf_count=playlist_data.get('songCount', 0),
                    tracks=[],  # Will be populated when needed
                    owner=playlist_data.get('owner'),
                    readonly=bool(playlist_data.get('readonly')),
                )
                playlists.append(playlist_info)

            logger.info(f"Retrieved {len(playlists)} playlists from Navidrome")
            return playlists

        except Exception as e:
            logger.error(f"Error getting playlists from Navidrome: {e}")
            return []

    def get_playlist_by_name(self, name: str) -> Optional[PlaylistInfo]:
        """Get a specific playlist by name (own playlists only, see
        _playlist_owner_filter)"""
        playlists = self.get_all_playlists()
        for playlist in playlists:
            if playlist.title.lower() == name.lower() and self._owned_by_me(playlist):
                return playlist
        return None

    def delete_playlist(self, playlist_id: str) -> bool:
        """Delete a playlist by id (subsonic deletePlaylist), same call the
        backup path has always made inline."""
        result = self._make_request('deletePlaylist', {'id': playlist_id})
        if result is not None:
            logger.info(f"Deleted Navidrome playlist {playlist_id}")
            return True
        return False

    def set_playlist_image(self, playlist_name: str, image_url: str, local_path: Optional[str] = None) -> bool:
        """Upload a cover image to a Navidrome playlist from a URL or, for a
        cover SoulSync holds itself, from its file: with a login or a PIN on,
        SoulSync's own address answered this server 401.

        Subsonic (the API the rest of this client uses) has no playlist-cover
        field, so the mirrored Spotify/Tidal/Deezer cover can't be pushed via
        createPlaylist. Navidrome's NATIVE API can: log in with the same
        username/password for a short-lived JWT and POST the image as multipart
        to ``/api/playlist/{id}/image``. Matches the Plex/Jellyfin
        ``set_playlist_image`` signature so the sync layer calls every server
        the same way. Best-effort — returns False (never raises) on any failure.

        Note: the native update PUT ``/api/playlist/{id}`` is deliberately NOT
        used — a partial body there blanks the playlist name and silently drops
        externalImageUrl, so the multipart image POST is the only safe path.
        """
        if not self.ensure_connection() or not image_url:
            return False
        if not self.username or not self.password:
            return False
        try:
            playlist = self.get_playlist_by_name(playlist_name)
            playlist_id = getattr(playlist, 'id', '') if playlist else ''
            if not playlist_id:
                logger.debug(f"Navidrome playlist '{playlist_name}' not found for cover upload")
                return False

            # Native login is separate from the Subsonic token auth this client
            # normally uses, but it's the SAME credentials already in config.
            login_resp = requests.post(
                f"{self.base_url}/auth/login",
                json={'username': self.username, 'password': self.password},
                timeout=15,
            )
            if not login_resp.ok:
                logger.debug(f"Navidrome native login failed: {login_resp.status_code}")
                return False
            token = login_resp.json().get('token')
            if not token:
                logger.debug("Navidrome native login returned no token")
                return False

            if local_path and os.path.isfile(local_path):
                from core.metadata.cover_art import sniff_image_mime
                with open(local_path, 'rb') as f:
                    content = f.read()
                content_type = sniff_image_mime(content) or 'image/jpeg'
            else:
                img_resp = requests.get(image_url, timeout=15)
                if not (img_resp.ok and img_resp.content):
                    logger.debug(f"Could not fetch playlist cover for '{playlist_name}'")
                    return False
                content = img_resp.content
                content_type = img_resp.headers.get('Content-Type', 'image/jpeg')

            upload_resp = requests.post(
                f"{self.base_url}/api/playlist/{playlist_id}/image",
                headers={'x-nd-authorization': f'Bearer {token}'},
                files={'image': ('cover.jpg', content, content_type)},
                timeout=15,
            )
            if upload_resp.ok:
                logger.info(f"Set Navidrome playlist poster for '{playlist_name}'")
                return True
            logger.debug(f"Navidrome playlist image upload returned {upload_resp.status_code}")
        except requests.exceptions.RequestException as e:
            logger.debug(f"Could not set Navidrome playlist poster for '{playlist_name}': {e}")
        except Exception as e:
            logger.debug(f"Could not set Navidrome playlist poster for '{playlist_name}': {e}")
        return False

    @validated_playlist_write
    def create_playlist(self, name: str, tracks, playlist_id: str = None) -> Union[str, bool]:
        """Create a new playlist or update existing one if playlist_id provided.

        Returns the server playlist ID on success (#1289 item 6: a newly
        created playlist is linked to its mirrored playlist immediately from
        this ID), False on failure. Backward compatible: every existing
        caller only tests truthiness, and ``validated_playlist_write`` still
        normalizes the externally visible return to bool.
        """
        if not self.ensure_connection():
            return False

        try:
            # Convert tracks to Navidrome track IDs
            track_ids = []
            for track in tracks:
                if hasattr(track, 'ratingKey'):
                    track_ids.append(str(track.ratingKey))
                elif hasattr(track, 'id'):
                    track_ids.append(str(track.id))

            if not track_ids and playlist_id is None:
                # #1543: allow creating an EMPTY playlist (new mirror with
                # no library matches yet — tracks land on later syncs).
                # The Subsonic createPlaylist accepts a name with no songIds.
                # Emptying an EXISTING playlist via update is still refused;
                # the sync service's zero-match guard owns that decision.
                logger.info(f"Creating empty Navidrome playlist '{name}'")
            elif not track_ids:
                logger.warning(f"No valid tracks provided for playlist '{name}'")
                return False

            logger.info(f"{'Updating' if playlist_id else 'Creating'} Navidrome playlist '{name}' with {len(track_ids)} tracks")

            # Create/Update playlist params
            params = {
                'name': name,
                'songId': track_ids  # Subsonic API accepts multiple songId parameters
            }

            # If playlist_id is provided, it acts as an overwrite/update
            if playlist_id:
                params['playlistId'] = playlist_id

            response = self._make_request('createPlaylist', params)

            if response and response.get('status') == 'ok':
                logger.info(f"{'Updated' if playlist_id else 'Created'} Navidrome playlist '{name}' with {len(track_ids)} tracks")
                if playlist_id:
                    return str(playlist_id)
                # A fresh createPlaylist response carries no ID, so resolve
                # the just-created playlist by name.
                created = self.get_playlists_by_name(name)
                if created:
                    return str(created[0].id)
                logger.warning(
                    f"Created Navidrome playlist '{name}' but could not resolve its server ID"
                )
                return True
            else:
                logger.error(f"Failed to {'update' if playlist_id else 'create'} Navidrome playlist '{name}'")
                return False

        except Exception as e:
            logger.error(f"Error {'updating' if playlist_id else 'creating'} Navidrome playlist '{name}': {e}")
            return False

    def rewrite_playlist_order(self, playlist_id: str, name: str, ordered_song_ids) -> bool:
        """Rewrite a playlist's tracks to an exact ordered id list (Subsonic has no
        per-track move — the only reorder primitive is overwriting the whole song
        list). Overwrites in place via createPlaylist + playlistId, so the playlist
        identity (id/name) survives. Used ONLY by the 'Align playlists' path with
        ids already present in the playlist — never adds a new track.

        NOTE: like every createPlaylist+playlistId overwrite (same as replace-mode
        sync), Navidrome may not carry the playlist's comment forward — the caller
        re-applies it if needed."""
        if not self.ensure_connection():
            return False
        ids = [str(i) for i in (ordered_song_ids or []) if str(i)]
        if not ids:
            logger.warning(f"rewrite_playlist_order: no song ids for '{name}'")
            return False
        try:
            params = {'name': name, 'songId': ids, 'playlistId': playlist_id}
            response = self._make_request('createPlaylist', params)
            if response and response.get('status') == 'ok':
                logger.info(f"Aligned Navidrome playlist '{name}' order ({len(ids)} tracks)")
                return True
            logger.error(f"rewrite_playlist_order failed for '{name}'")
            return False
        except Exception as e:
            logger.error(f"Error rewriting Navidrome playlist order '{name}': {e}")
            return False

    def copy_playlist(self, source_name: str, target_name: str) -> bool:
        """Copy a playlist to create a backup"""
        if not self.ensure_connection():
            return False

        try:
            # Get the source playlist
            source_playlist = self.get_playlist_by_name(source_name)
            if not source_playlist:
                logger.error(f"Source playlist '{source_name}' not found")
                return False

            # Get tracks from source playlist
            source_tracks = self.get_playlist_tracks(source_playlist.id)
            logger.debug(f"Retrieved {len(source_tracks) if source_tracks else 0} tracks from source playlist")

            # Validate tracks
            if not source_tracks:
                logger.warning(f"Source playlist '{source_name}' has no tracks to copy")
                return False

            # Delete target playlist if it exists (for overwriting backup)
            try:
                target_playlist = self.get_playlist_by_name(target_name)
                if target_playlist:
                    self._make_request('deletePlaylist', {'id': target_playlist.id})
                    logger.info(f"Deleted existing backup playlist '{target_name}'")
            except Exception as e:
                logger.debug("backup playlist precheck: %s", e)

            # Create new playlist with copied tracks
            try:
                success = self.create_playlist(target_name, source_tracks)
                if success:
                    logger.info(f"Created backup playlist '{target_name}' with {len(source_tracks)} tracks")
                    return True
                else:
                    logger.error(f"Failed to create backup playlist '{target_name}'")
                    return False
            except Exception as create_error:
                logger.error(f"Failed to create backup playlist: {create_error}")
                return False

        except Exception as e:
            logger.error(f"Error copying playlist '{source_name}' to '{target_name}': {e}")
            return False

    def get_playlist_tracks(self, playlist_id: str) -> List[NavidromeTrack]:
        """Get all tracks from a specific playlist"""
        if not self.ensure_connection():
            return []

        try:
            response = self._make_request('getPlaylist', {'id': playlist_id})
            if not response:
                return []

            tracks = []
            playlist_data = response.get('playlist', {})

            for track_data in playlist_data.get('entry', []):
                tracks.append(NavidromeTrack(track_data, self))

            logger.debug(f"Retrieved {len(tracks)} tracks from playlist {playlist_id}")
            return tracks

        except Exception as e:
            logger.error(f"Error getting tracks for playlist {playlist_id}: {e}")
            return []

    def read_playlist_track_ids(self, playlist_name: str, playlist_id=None) -> Optional[List[str]]:
        """what the server playlist holds right now, for the sync's readback
        (#2235). None when it can't be read, never a guess: [] means empty."""
        if not self.ensure_connection():
            return None
        try:
            target = self._follow_playlist_id(playlist_name, playlist_id) if playlist_id else None
            if target is None:
                target = self.get_playlist_by_name(playlist_name)
            if target is None:
                return None
            response = self._make_request('getPlaylist', {'id': target.id})
            if not response:
                return None
            return [str(e.get('id')) for e in (response.get('playlist') or {}).get('entry', []) or []
                    if e.get('id')]
        except Exception as e:
            logger.debug(f"Navidrome playlist readback for '{playlist_name}' failed: {e}")
            return None

    def get_playlists_by_name(self, name: str) -> List[PlaylistInfo]:
        """Get all playlists matching a specific name (case-insensitive), own
        playlists only (see _playlist_owner_filter)"""
        matches = []
        playlists = self.get_all_playlists()
        for playlist in playlists:
            if playlist.title.lower() == name.lower() and self._owned_by_me(playlist):
                matches.append(playlist)
        return matches

    def get_playlist_by_id(self, playlist_id: str) -> Optional[PlaylistInfo]:
        """Fetch a single playlist by server ID.

        The cheap existence check behind the mirrored-playlist server link
        (#1289): a stored ``server_playlist_id`` is only followed when the
        server still has that playlist. Returns None when the ID is unknown
        (deleted on the server) or unreachable — never raises.
        """
        if not playlist_id:
            return None
        if not self.ensure_connection():
            return None
        try:
            response = self._make_request('getPlaylist', {'id': str(playlist_id)})
            playlist_data = (response or {}).get('playlist')
            if not isinstance(playlist_data, dict) or not playlist_data.get('id'):
                return None
            return PlaylistInfo(
                id=str(playlist_data.get('id')),
                title=str(playlist_data.get('name') or 'Unknown Playlist'),
                description=playlist_data.get('comment'),
                duration=(playlist_data.get('duration') or 0) * 1000,
                leaf_count=playlist_data.get('songCount', 0),
                tracks=[],
                owner=playlist_data.get('owner'),
            )
        except Exception as e:
            logger.error(f"Error fetching Navidrome playlist {playlist_id}: {e}")
            return None

    def get_user(self, username: str) -> Optional[Dict[str, Any]]:
        """Fetch a Navidrome user via Subsonic getUser.

        Returns the user dict (with adminRole etc.) or None when the lookup
        fails. Never raises.
        """
        if not username:
            return None
        if not self.ensure_connection():
            return None
        try:
            response = self._make_request('getUser', {'username': str(username)})
            user = (response or {}).get('user')
            return user if isinstance(user, dict) else None
        except Exception as e:  # noqa: BLE001 - lookup is best-effort
            logger.debug("getUser failed for %r: %s", username, e)
            return None

    _ADMIN_ROLE_CACHE_TTL = 3600  # 1 hour

    def is_server_admin(self, username: str) -> Optional[bool]:
        """Whether a Navidrome user has the admin role.

        Results are cached for an hour to avoid a getUser call per playlist
        owner on every page load. Returns None when the role cannot be
        determined (lookup failed) — callers should preserve existing
        behavior in that case. Never raises.
        """
        if not username:
            return None
        cache = getattr(self, '_admin_role_cache', None)
        if cache is None:
            cache = {}
            self._admin_role_cache = cache
        now = time.time()
        hit = cache.get(str(username).lower())
        if hit is not None and now - hit[1] < self._ADMIN_ROLE_CACHE_TTL:
            return hit[0]
        user = self.get_user(username)
        if user is None:
            return None
        is_admin = bool(user.get('adminRole'))
        cache[str(username).lower()] = (is_admin, now)
        return is_admin

    def _follow_playlist_id(
        self, playlist_name: str, playlist_id: Optional[str]
    ) -> Optional[PlaylistInfo]:
        """Validate an explicitly resolved server playlist ID (#1289 item 6).

        Returns the PlaylistInfo when the server still has that ID (the sync
        then writes to it directly, following a server-side rename silently),
        or None when no ID was given / the server no longer has it — in which
        case the caller falls back to the legacy name-match. Never raises.
        """
        if not playlist_id:
            return None
        try:
            existing = self.get_playlist_by_id(playlist_id)
        except Exception as e:  # noqa: BLE001 - validation failure == unusable ID
            logger.debug("playlist-id validation failed for %r: %s", playlist_name, e)
            return None
        if existing is None:
            logger.info(
                f"Stored server playlist id {playlist_id} for '{playlist_name}' "
                f"no longer exists — falling back to name match"
            )
            return None
        logger.info(
            f"Following stored server playlist id {playlist_id} for '{playlist_name}'"
        )
        return existing

    @validated_playlist_write
    def append_to_playlist(self, playlist_name: str, tracks, *,
                           playlist_id: Optional[str] = None,
                           source_hints=None) -> bool:
        """Append tracks to an existing playlist (creates it if missing).

        Differs from `update_playlist`: never deletes existing tracks,
        never recreates the playlist, no backup. Used by sync mode
        'append' so user-added tracks on the server playlist survive
        re-syncing the source. Dedupe-by-id ensures we don't re-add
        tracks the playlist already contains.

        `playlist_id`, when given and still on the server, is written to
        directly (#1289 item 6: follow the mirrored playlist's stored server
        ID silently across server-side renames). Falls back to the legacy
        name-match when absent or stale.

        `source_hints`, ``(title, artists, matched_id)`` per matched source
        track, lets the append drop an old wrong match that the right track
        has replaced (#1801, see plan_append_superseded). The ids it drops
        land on ``_last_append_removed`` for the write guard's readback."""
        self._last_append_removed = []
        if not self.ensure_connection():
            return False

        try:
            # #1289 item 6: an explicit server playlist ID (resolved from the
            # mirrored playlist's stored link by the sync service) skips the
            # name-match entirely — a server-side rename is followed silently.
            # An ID the server no longer has falls through to the legacy path.
            primary = self._follow_playlist_id(playlist_name, playlist_id)
            if primary is None:
                existing_playlists = self.get_playlists_by_name(playlist_name)
                if not existing_playlists:
                    logger.info(
                        f"Navidrome append: playlist '{playlist_name}' doesn't exist yet — "
                        f"creating with {len(tracks)} tracks"
                    )
                    return self.create_playlist(playlist_name, tracks)

                primary = existing_playlists[0]
            # #823 round 2: the old dedupe read `t.id` — but NavidromeTrack only
            # defines `ratingKey`, so the existing-ids set was ALWAYS empty and
            # every sync re-appended the whole matched list (every track N
            # times). Same bug as the Jellyfin append; dedupe on ratingKey.
            existing_tracks = self.get_playlist_tracks(primary.id)
            existing_ids = {
                str(getattr(t, 'ratingKey', '') or '')
                for t in existing_tracks
            } - {''}

            desired_ids = []
            for t in tracks:
                tid = None
                if hasattr(t, 'ratingKey'):
                    tid = str(t.ratingKey)
                elif hasattr(t, 'id'):
                    tid = str(t.id) if t.id else None
                elif isinstance(t, dict):
                    tid = str(t.get('id') or '')
                if tid:
                    desired_ids.append(tid)

            from core.sync.playlist_edit import plan_append_superseded, plan_playlist_append
            new_track_ids = plan_playlist_append(existing_ids, desired_ids)
            superseded = plan_append_superseded(
                [(getattr(t, 'ratingKey', ''), getattr(t, 'title', ''),
                  _entry_artist_names(getattr(t, 'raw', None) or {}))
                 for t in existing_tracks],
                source_hints, desired_ids)

            if not new_track_ids and not superseded:
                logger.info(
                    f"Navidrome append: no new tracks to add to '{playlist_name}' "
                    f"(all matched tracks already present)"
                )
                return True

            # Subsonic updatePlaylist: `songIdToAdd` accepts repeated values
            # (requests serializes list values as repeated query/form params).
            params = {'playlistId': primary.id}
            if new_track_ids:
                params['songIdToAdd'] = new_track_ids
            if superseded:
                drop = set(superseded)
                # indices into the current list, descending, same as reconcile
                params['songIndexToRemove'] = sorted(
                    (i for i, t in enumerate(existing_tracks)
                     if str(getattr(t, 'ratingKey', '') or '') in drop),
                    reverse=True,
                )
            response = self._make_request('updatePlaylist', params)
            if response and response.get('status') == 'ok':
                logger.info(
                    f"Navidrome append: added {len(new_track_ids)} new tracks to "
                    f"'{playlist_name}' (skipped {len(tracks) - len(new_track_ids)} "
                    f"already present)"
                )
                if superseded:
                    self._last_append_removed = list(superseded)
                    logger.info(
                        "Navidrome append: removed %d old wrong match(es) from '%s' "
                        "that the right track replaced: %s",
                        len(superseded), playlist_name, ", ".join(
                            f"'{getattr(t, 'title', '')}' by "
                            f"'{', '.join(_entry_artist_names(getattr(t, 'raw', None) or {}))}'"
                            for t in existing_tracks
                            if str(getattr(t, 'ratingKey', '')) in drop)[:500])
                return True
            logger.error(
                f"Failed to append to Navidrome playlist '{playlist_name}'"
            )
            return False
        except Exception as e:
            logger.error(f"Error appending to Navidrome playlist '{playlist_name}': {e}")
            return False

    @validated_playlist_write
    def reconcile_playlist(self, playlist_name: str, tracks, *,
                           playlist_id: Optional[str] = None) -> bool:
        """In-place reconcile (#792): add missing + remove gone via Subsonic
        updatePlaylist (songIdToAdd / songIndexToRemove), keeping the existing
        playlist object so its comment/identity survive — no delete/recreate.
        Creates the playlist if missing. Returns False so the caller can fall
        back to replace on any failure.

        `playlist_id`, when given and still on the server, is reconciled
        directly (#1289 item 6: follow the mirrored playlist's stored server
        ID silently across server-side renames). Falls back to the legacy
        name-match when absent or stale."""
        if not self.ensure_connection():
            return False
        try:
            from core.sync.playlist_edit import plan_playlist_reconcile
            primary = self._follow_playlist_id(playlist_name, playlist_id)
            if primary is None:
                existing_playlists = self.get_playlists_by_name(playlist_name)
                if not existing_playlists:
                    logger.info(f"Navidrome reconcile: '{playlist_name}' doesn't exist — creating")
                    return self.create_playlist(playlist_name, tracks)

                primary = existing_playlists[0]
            existing_tracks = self.get_playlist_tracks(primary.id)
            # #905: NavidromeTrack exposes the Subsonic song id as `ratingKey` (NOT `.id`,
            # which doesn't exist) — same as append_to_playlist reads it. Reading `t.id` here
            # made current_ids ALWAYS empty, so reconcile thought the playlist was empty and
            # re-added every track each sync (playlists doubling) while removing nothing.
            current_ids = [str(t.ratingKey) for t in existing_tracks if getattr(t, 'ratingKey', None)]
            desired_ids = []
            for t in tracks:
                tid = (str(t.ratingKey) if hasattr(t, 'ratingKey')
                       else str(t.id) if getattr(t, 'id', None)
                       else str(t.get('id', '')) if isinstance(t, dict) else '')
                if tid:
                    desired_ids.append(tid)

            plan = plan_playlist_reconcile(current_ids, desired_ids)
            if not plan['add'] and not plan['remove']:
                return True

            params = {'playlistId': primary.id}
            if plan['add']:
                params['songIdToAdd'] = plan['add']
            if plan['remove']:
                # Indices into the CURRENT list; remove descending so earlier
                # removals don't shift the indices of later ones.
                remove_set = set(plan['remove'])
                params['songIndexToRemove'] = sorted(
                    (i for i, cid in enumerate(current_ids) if cid in remove_set),
                    reverse=True,
                )
            response = self._make_request('updatePlaylist', params)
            if response and response.get('status') == 'ok':
                logger.info(
                    f"Navidrome reconcile '{playlist_name}': +{len(plan['add'])} / "
                    f"-{len(plan['remove'])} (playlist preserved)"
                )
                return True
            logger.error(f"Navidrome reconcile failed for '{playlist_name}'")
            return False
        except Exception as e:
            logger.error(f"Error reconciling Navidrome playlist '{playlist_name}': {e}")
            return False

    @validated_playlist_write
    def update_playlist(self, playlist_name: str, tracks, *,
                        playlist_id: Optional[str] = None) -> bool:
        """Update an existing playlist or create it if it doesn't exist. Handles duplicates.

        `playlist_id`, when given and still on the server, is overwritten
        directly (#1289 item 6: follow the mirrored playlist's stored server
        ID silently across server-side renames — no duplicate cleanup, no
        rename adoption). Falls back to the legacy name-match when absent or
        stale."""
        if not self.ensure_connection():
            return False

        try:
            # Check if backup is enabled in config
            from core.settings import config_manager
            from core.sync.playlist_edit import playlist_backup_enabled
            create_backup = playlist_backup_enabled(config_manager)

            # #1289 item 6: an explicit server playlist ID (resolved from the
            # mirrored playlist's stored link by the sync service) skips the
            # name-match entirely. Silent follow: just write to the ID. The
            # opt-in pre-sync backup still runs — against the playlist's
            # CURRENT server-side title, so it works across renames too.
            followed = self._follow_playlist_id(playlist_name, playlist_id)
            if followed is not None:
                if create_backup:
                    backup_name = f"{playlist_name} Backup"
                    logger.info(f"Creating backup playlist '{backup_name}' before sync")
                    if self.copy_playlist(followed.title, backup_name):
                        logger.info("Backup created successfully")
                    else:
                        logger.warning("Failed to create backup, continuing with sync")
                logger.info(f"Updating existing playlist '{playlist_name}' (ID: {followed.id})")
                return self.create_playlist(playlist_name, tracks, playlist_id=followed.id)

            # Find ALL existing playlists with this name to handle duplicates
            existing_playlists = self.get_playlists_by_name(playlist_name)

            # If we have existing playlists and want to backup, use the first one found
            if existing_playlists and create_backup:
                backup_name = f"{playlist_name} Backup"
                logger.info(f"Creating backup playlist '{backup_name}' before sync")
                
                # We only need to backup once, even if duplicates exist
                if self.copy_playlist(playlist_name, backup_name):
                    logger.info("Backup created successfully")
                else:
                    logger.warning("Failed to create backup, continuing with sync")

            # STRATEGY: Update the first match, delete the rest
            if existing_playlists:
                primary_playlist = existing_playlists[0]
                duplicates = existing_playlists[1:]
                
                if duplicates:
                    logger.info(f"Found {len(duplicates)} duplicate playlists for '{playlist_name}'. Cleaning them up...")
                    for dup in duplicates:
                        try:
                            self._make_request('deletePlaylist', {'id': dup.id})
                            logger.info(f"Deleted duplicate playlist '{playlist_name}' (ID: {dup.id})")
                        except Exception as del_err:
                            logger.error(f"Error deleting duplicate playlist '{playlist_name}': {del_err}")

                # Update the primary playlist using overwrite (passing playlistId)
                logger.info(f"Updating existing playlist '{playlist_name}' (ID: {primary_playlist.id})")
                return self.create_playlist(playlist_name, tracks, playlist_id=primary_playlist.id)

            else:
                # No existing playlist, create new
                logger.info(f"Creating new playlist '{playlist_name}'")
                return self.create_playlist(playlist_name, tracks)

        except Exception as e:
            logger.error(f"Error updating Navidrome playlist '{playlist_name}': {e}")
            return False

    # a folder scan names each folder; navidrome takes them all in one POST.
    # past this many a whole-library scan is the better call
    folder_scan_limit = 500

    def _libraries(self) -> List[Dict[str, Any]]:
        """navidrome's libraries ``[{id, path}]`` from its native api (the
        subsonic one has no paths). kept an hour; [] when they can't be read"""
        cached = getattr(self, '_libraries_cache', None)
        if cached and time.time() - cached[0] < 3600:
            return cached[1]
        if not self.base_url or not self.username or not self.password:
            return []
        try:
            login = requests.post(f"{self.base_url}/auth/login",
                                  json={'username': self.username, 'password': self.password},
                                  timeout=15)
            token = login.json().get('token') if login.ok else None
            if not token:
                return []
            resp = requests.get(f"{self.base_url}/api/library",
                                headers={'x-nd-authorization': f'Bearer {token}'}, timeout=15)
            if not resp.ok:
                return []
            libraries = [{'id': int(lib['id']), 'path': str(lib['path'])}
                         for lib in resp.json() or []
                         if lib.get('id') is not None and lib.get('path')]
        except Exception as e:  # noqa: BLE001 - unknown libraries: the whole-library scan
            logger.debug(f"Navidrome libraries unreadable: {e}")
            return []
        self._libraries_cache = (time.time(), libraries)
        return libraries

    def get_music_library_locations(self) -> List[str]:
        """the folder of each navidrome library, as navidrome sees it"""
        return [lib['path'] for lib in self._libraries()]

    def trigger_folder_scan(self, folders: List[str]) -> bool:
        """Scan only these folders, given as Navidrome sees them: one startScan
        with a ``target=<library id>:<folder inside it>`` for each (navidrome
        0.58+). False, with nothing triggered, when any folder sits in no
        library, so the caller scans the whole library instead of quietly
        missing an album."""
        if not folders:
            return False
        from core.library2.scan_paths import _parts, location_for
        libraries = self._libraries()
        by_path = {lib['path']: lib['id'] for lib in libraries}
        targets = []
        for folder in folders:
            root = location_for(folder, list(by_path))
            if root is None:
                return False
            inside = "/".join(_parts(folder)[len(_parts(root)):])
            if not inside:
                return False
            targets.append(f"{by_path[root]}:{inside}")
        try:
            result = self._make_request('startScan', {'target': targets})
        except Exception as e:  # noqa: BLE001 - the caller falls back to the whole library
            logger.warning(f"Navidrome folder scan failed: {e}")
            return False
        if result is None:
            return False
        logger.info(f"Navidrome folder scan triggered for {len(targets)} folder(s)")
        return True

    def trigger_library_scan(self, library_name: str = "Music") -> bool:
        """Trigger Navidrome library scan via Subsonic startScan endpoint."""
        try:
            result = self._make_request('startScan')
            if result is not None:
                logger.info("Navidrome library scan triggered")
                return True
            logger.warning("Navidrome startScan returned no response")
            return False
        except Exception as e:
            logger.error(f"Failed to trigger Navidrome scan: {e}")
            return False

    def get_scan_state(self):
        """getScanStatus in full: ``{scanning, last_scan, count, folder_count}``,
        or None when it can't be read. Navidrome adds ``lastScan`` (and
        ``folderCount``) to the Subsonic answer, which is what lets a finished
        scan be told apart from one that hasn't started yet (#1899)."""
        try:
            result = self._make_request('getScanStatus')
        except Exception:   # noqa: BLE001 - unreadable is "unknown", never "done"
            return None
        if result is None:
            return None
        status = result.get('scanStatus') or {}
        return {"scanning": bool(status.get('scanning', False)),
                "last_scan": status.get('lastScan'),
                "count": status.get('count'),
                "folder_count": status.get('folderCount')}

    def is_library_scanning(self, library_name: str = "Music") -> bool:
        """Check if Navidrome library is currently scanning via Subsonic getScanStatus."""
        try:
            result = self._make_request('getScanStatus')
            if result is not None:
                scan_status = result.get('scanStatus', {})
                return scan_status.get('scanning', False)
            return False
        except Exception:
            return False

    # Metadata update methods for compatibility with metadata updater
    def update_artist_genres(self, artist, genres: List[str]):
        """Update artist genres - not implemented for Navidrome"""
        try:
            logger.debug(f"Genre update not implemented for Navidrome artist: {artist.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating genres for {artist.title}: {e}")
            return False

    def update_artist_poster(self, artist, image_data: bytes):
        """Update artist poster image - not implemented for Navidrome"""
        try:
            logger.debug(f"Poster update not implemented for Navidrome artist: {artist.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating poster for {artist.title}: {e}")
            return False

    def update_album_poster(self, album, image_data: bytes):
        """Update album poster image - not implemented for Navidrome"""
        try:
            logger.debug(f"Poster update not implemented for Navidrome album: {album.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating poster for album {album.title}: {e}")
            return False

    def update_artist_biography(self, artist) -> bool:
        """Update artist biography - not implemented for Navidrome"""
        try:
            logger.debug(f"Biography update not implemented for Navidrome artist: {artist.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating biography for {artist.title}: {e}")
            return False

    def needs_update_by_age(self, artist, refresh_interval_days: int) -> bool:
        """Check if artist needs updating based on age threshold - simplified for Navidrome"""
        try:
            # For now, just return True for all artists since we don't have timestamp tracking yet
            return True
        except Exception as e:
            logger.debug(f"Error checking update age for {artist.title}: {e}")
            return True

    def is_artist_ignored(self, artist) -> bool:
        """Check if artist is manually marked to be ignored - simplified for Navidrome"""
        try:
            # For now, no artists are ignored
            return False
        except Exception as e:
            logger.debug(f"Error checking ignore status for {artist.title}: {e}")
            return False

    def parse_update_timestamp(self, artist) -> Optional[datetime]:
        """Parse the last update timestamp from artist summary - not implemented for Navidrome"""
        try:
            return None
        except Exception as e:
            logger.debug(f"Error parsing timestamp for {artist.title}: {e}")
            return None

    def get_cache_stats(self):
        """Get cache statistics for debugging/logging"""
        return {
            'artists_cached': len(self._artist_cache),
            'albums_cached': len(self._album_cache),
            'tracks_cached': len(self._track_cache),
            'bulk_albums_cached': len(self._album_cache),  # For compatibility with Jellyfin interface
            'bulk_tracks_cached': len(self._track_cache)   # For compatibility with Jellyfin interface
        }

    def clear_cache(self):
        """Clear all caches to force fresh data on next request"""
        self._artist_cache.clear()
        self._album_cache.clear()
        self._track_cache.clear()
        # The music-folder album index is rebuilt per scan, not per process:
        # a stale set silently filters newly added albums out of incremental
        # scans (their IDs aren't in it yet), and only a restart rebuilt it.
        self._folder_album_ids = None
        logger.info("Navidrome client cache cleared")

    def find_song_files(self, title: str, limit: int = 200) -> Optional[List[NavidromeTrack]]:
        """the songs a search for this title answers with, with the file each
        one is. None when navidrome gave no answer."""
        if not str(title or '').strip() or not self.ensure_connection():
            return None
        params = {'query': str(title).strip(), 'songCount': limit, 'artistCount': 0, 'albumCount': 0}
        if self.music_folder_id:
            params['musicFolderId'] = self.music_folder_id
        result = (self._make_request('search3', params) or {}).get('searchResult3')
        if not isinstance(result, dict):
            return None
        return [NavidromeTrack(song, self) for song in result.get('song') or []]

    def search_tracks(self, title: str, artist: str, limit: int = 15) -> List[TrackInfo]:
        """Search for tracks using Navidrome search API"""
        if not self.ensure_connection():
            logger.warning("Navidrome not connected. Cannot perform search.")
            return []

        try:
            # Use Subsonic search3 API for music search
            query = f"{artist} {title}".strip()
            params = {
                'query': query,
                'songCount': limit,
                'artistCount': 0,
                'albumCount': 0
            }
            if self.music_folder_id:
                params['musicFolderId'] = self.music_folder_id
            response = self._make_request('search3', params)

            if not response:
                return []

            tracks = []
            search_result = response.get('searchResult3', {})

            for track_data in search_result.get('song', []):
                track_info = TrackInfo(
                    id=track_data.get('id', ''),
                    title=track_data.get('title', ''),
                    artist=track_data.get('artist', ''),
                    album=track_data.get('album', ''),
                    duration=track_data.get('duration', 0) * 1000,  # Convert to milliseconds
                    track_number=track_data.get('track'),
                    year=track_data.get('year'),
                    rating=track_data.get('userRating')
                )

                # Store reference to original track for playlist creation
                track_info._original_navidrome_track = NavidromeTrack(track_data, self)
                tracks.append(track_info)

            logger.info(f"Found {len(tracks)} tracks for '{title}' by '{artist}'")
            return tracks

        except Exception as e:
            logger.error(f"Error searching for tracks: {e}")
            return []


_INHERIT_FOLDER = object()


class NavidromeUserView(NavidromeClient):
    """the shared NavidromeClient, acting as one user.

    subsonic has no admin impersonation for playlist writes: createPlaylist
    and updatePlaylist act as whoever authenticated, so a playlist a profile
    syncs lands on that profile's navidrome user only if the requests carry
    that user's login. this is the shared client with exactly that: every
    _make_request goes out as the bound user, and playlist lookups see only
    that user's own playlists. it is a subclass so every method (reconcile,
    append, update, the write validator) runs unchanged on the view and its
    isinstance checks still hold; state it does not set itself is read from
    the wrapped client, and nothing on the wrapped client is ever changed.
    """

    def __init__(self, client: NavidromeClient, username: Optional[str], password: Optional[str],
                 music_folder_id=_INHERIT_FOLDER):
        object.__setattr__(self, '_base_client', client)
        # no username = the app account (a library view, below)
        object.__setattr__(self, '_as_user', (username, password) if username else None)
        if music_folder_id is not _INHERIT_FOLDER:
            # an own library (#2031): its own music folder and its own
            # listings. the shared client's caches hold the shared library;
            # filling them from another library would hand the shared scan
            # someone else's albums, and the reverse
            self.music_folder_id = str(music_folder_id) if music_folder_id else None
            self._artist_cache = {}
            self._album_cache = {}
            self._track_cache = {}
            self._album_play_cache = {}
            self._folder_album_ids = None

    def __getattr__(self, name):
        # only reached when the view itself has no such attribute: read the
        # shared client's (base_url, caches, connection state)
        return getattr(object.__getattribute__(self, '_base_client'), name)

    @property
    def acting_as(self) -> Optional[str]:
        # a library view on the app account acts as nobody of its own
        bound = object.__getattribute__(self, '_as_user')
        return bound[0] if bound else None

    # the native-api paths (playlist cover upload) log in with
    # username/password directly rather than through _make_request; on the
    # view those are the bound user's, so those calls are the user's too
    @property
    def username(self) -> str:
        bound = object.__getattribute__(self, '_as_user')
        return bound[0] if bound else object.__getattribute__(self, '_base_client').username

    @property
    def password(self) -> str:
        bound = object.__getattribute__(self, '_as_user')
        return bound[1] if bound else object.__getattribute__(self, '_base_client').password

    def post_scan(self, database) -> bool:
        # the identity repair reads every song on the server and merges ids it
        # no longer sees. a user limited to their own library sees only that
        # one, so the whole-server read stays on the app account (#2031)
        return NavidromeClient.post_scan(object.__getattribute__(self, '_base_client'), database)

    def ensure_connection(self) -> bool:
        # the connection (url, app account) belongs to the shared client; a
        # reconnect must set it up there, not on this view
        return object.__getattribute__(self, '_base_client').ensure_connection()

    def _make_request(self, endpoint: str, params: Optional[Dict[str, Any]] = None,
                      as_user: Optional[tuple] = None, timeout=None) -> Optional[Dict[str, Any]]:
        base = object.__getattribute__(self, '_base_client')
        result = base._make_request(endpoint, params, as_user=as_user or self._as_user, timeout=timeout)
        # the error the base client recorded belongs to this call
        object.__setattr__(self, 'last_api_error', getattr(base, 'last_api_error', None))
        return result

