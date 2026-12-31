from plexapi.server import PlexServer
from plexapi.library import LibrarySection, MusicSection
from plexapi.audio import Track as PlexTrack, Album as PlexAlbum, Artist as PlexArtist
from plexapi.playlist import Playlist as PlexPlaylist
from plexapi.exceptions import BadRequest, PlexApiException, NotFound
from typing import List, Optional, Dict, Any
import requests
from datetime import datetime, timedelta, timezone
import re
from utils.logging_config import get_logger
from core.settings import config_manager
import threading
import time

# Shared dataclasses live in the neutral media_server package now —
# every server client used to define a near-identical XTrackInfo /
# XPlaylistInfo. Lifted to one canonical type so consumers (matching
# engine, sync service, etc.) get a single import.
from core.media_server.types import TrackInfo, PlaylistInfo
from core.media_server.base import MediaServerBase
from core.media_server.contract import Capability

logger = get_logger("plex_client")


# Sentinel value stored in the ``plex_music_library`` DB preference when
# the user picks "All Libraries (combined)". Detection is one string
# compare in ``_find_music_library`` / ``set_music_library_by_name``.
# Existing prefs (real library names) are unaffected — only this exact
# string flips the client into multi-section read mode.
ALL_LIBRARIES_SENTINEL = '__all_libraries__'


def _plex_track_path(track) -> str:
    """The on-disk path of a Plex track, or ''.

    plexapi exposes it as ``track.media[0].parts[0].file``, and every hop can
    be missing on a partially-loaded object — so this stays defensive rather
    than letting one odd track abort a whole sweep.
    """
    try:
        for media in (getattr(track, 'media', None) or []):
            for part in (getattr(media, 'parts', None) or []):
                path = getattr(part, 'file', None)
                if path:
                    return str(path)
    except Exception:   # noqa: BLE001 - a bad object must not break the sweep
        return ''
    return ''


class PlexClient(MediaServerBase):
    CAPABILITIES = frozenset({
        Capability.SEARCH, Capability.RECENTLY_ADDED, Capability.SCAN_TRIGGER,
        Capability.LIBRARY_STATS, Capability.PLAYLISTS, Capability.PLAYLIST_IMAGE,
        Capability.PLAY_HISTORY, Capability.CURATION_SIGNALS, Capability.METADATA_WRITE,
        Capability.TRACK_METADATA_WRITE, Capability.PER_USER_VIEWS,
    })

    def __init__(self):
        self.server: Optional[PlexServer] = None
        self.music_library: Optional[MusicSection] = None
        # When True, read methods union across every music section under
        # the connected token via ``server.library.search(libtype=...)``
        # instead of querying ``self.music_library`` only. Set by
        # ``_find_music_library`` / ``set_music_library_by_name`` when the
        # user's saved preference matches ``ALL_LIBRARIES_SENTINEL``.
        # Write methods (genre / poster / metadata updates) are unaffected
        # — they operate on Plex objects via ratingKey, section-agnostic.
        self._all_libraries_mode = False
        self._connection_attempted = False
        self._is_connecting = False
        self._last_connection_check = 0  # Cache connection checks
        self._connection_check_interval = 30  # Check every 30 seconds max
        # per-user server connections for linked profiles (#1265), keyed by
        # the user's server access token. one PlexServer per user, reused.
        self._user_servers: Dict[str, PlexServer] = {}
        self._user_servers_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Plex Home users (#1265): a profile links itself to one of the Home
    # users on this server so the playlists it syncs belong to that user.
    # plex writes playlists as whoever the connection's token is, so the
    # link is a per-user server access token minted once with the admin
    # token (the Home admin can switch to any Home user; a user with a
    # profile PIN needs it for that one switch, and the PIN is not kept).
    # ------------------------------------------------------------------

    def _account(self):
        from plexapi.myplex import MyPlexAccount
        token = config_manager.get_plex_config().get('token')
        if not token:
            raise RuntimeError("Plex token not configured")
        return MyPlexAccount(token=token)

    def list_home_users(self) -> List[Dict[str, Any]]:
        """the Home users the admin token can switch to. names and ids only."""
        account = self._account()
        users = []
        for u in account.users():
            if not getattr(u, 'home', False):
                continue
            users.append({
                'id': str(u.id),
                'title': u.title,
                'protected': bool(getattr(u, 'protected', False)),
                'restricted': bool(getattr(u, 'restricted', False)),
            })
        return users

    def mint_home_user_server_token(self, user_id: str, pin: Optional[str] = None) -> tuple:
        """(server_access_token, user_title, error). one switch to the Home
        user with the admin token, then the user's own access token for
        THIS server from their resource list. the account token the switch
        returns is not enough on its own: the server answers 401 to it."""
        if not self.ensure_connection():
            return None, None, "Plex is not connected"
        try:
            account = self._account()
            user = next((u for u in account.users() if str(u.id) == str(user_id) and getattr(u, 'home', False)), None)
            if user is None:
                return None, None, "That Plex Home user was not found"
            if getattr(user, 'protected', False) and not pin:
                return None, user.title, "That Plex user has a PIN; enter it to link"
            try:
                switched = account.switchHomeUser(user, pin=pin or None)
            except Exception as exc:  # noqa: BLE001 - plexapi raises BadRequest/Unauthorized on a wrong pin
                logger.info(f"Plex Home switch refused for '{user.title}': {exc}")
                return None, user.title, "Plex refused the PIN for that user"
            machine = self.server.machineIdentifier
            for resource in switched.resources():
                provides = getattr(resource, 'provides', '') or ''
                if 'server' in provides and resource.clientIdentifier == machine and resource.accessToken:
                    return resource.accessToken, user.title, None
            return None, user.title, "That Plex user cannot see this server"
        except Exception as exc:  # noqa: BLE001 - surfaced to the settings page
            logger.error(f"Plex Home user link failed: {exc}")
            return None, None, str(exc)

    def _user_server(self, token: str) -> Optional[PlexServer]:
        """the cached PlexServer for a per-user token, connecting on first use."""
        with self._user_servers_lock:
            server = self._user_servers.get(token)
        if server is not None:
            return server
        config = config_manager.get_plex_config()
        if not config.get('base_url'):
            return None
        timeout = config_manager.get('plex.request_timeout_seconds', 30) or 30
        try:
            server = PlexServer(config['base_url'], token, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - a dead token is the caller's to report
            logger.error(f"Plex per-user connection failed: {exc}")
            return None
        with self._user_servers_lock:
            self._user_servers[token] = server
        return server

    def image_url(self, thumb):
        """Plex thumb references are /library/... paths (or a localhost URL
        holding one); they load with the server base URL and the token."""
        if not thumb:
            return None
        from urllib.parse import urlparse
        plex_config = config_manager.get_plex_config()
        base_url = (plex_config.get('base_url') or '').rstrip('/')
        token = plex_config.get('token') or ''
        if not base_url or not token:
            return None
        path = thumb if thumb.startswith('/library/') else urlparse(thumb).path
        if not path.startswith('/library/'):
            return None
        return f"{base_url}{path}?X-Plex-Token={token}"

    def user_view(self, identity):
        """``as_home_user`` under the shared hook name (see MediaServerBase)."""
        token = (identity or {}).get('token')
        return self.as_home_user(token, (identity or {}).get('title', '')) if token else None

    def as_home_user(self, token: str, title: str = '') -> Optional['PlexUserView']:
        """this client, connected as a Home user (see PlexUserView). None when
        the user's connection cannot be made; the caller then stays on the
        app account and says so."""
        if not self.ensure_connection():
            return None
        server = self._user_server(token)
        if server is None:
            return None
        return PlexUserView(self, server, title)

    def ensure_connection(self) -> bool:
        """Ensure connection to Plex server with lazy initialization."""
        # If we've successfully connected before and server object exists, return immediately
        if self._connection_attempted and self.server is not None:
            return True

        # Prevent concurrent connection attempts
        if self._is_connecting:
            return False

        self._is_connecting = True
        try:
            self._setup_client()
            connection_successful = self.server is not None

            # Only mark as attempted if connection succeeded
            # This allows retries if connection fails
            if connection_successful:
                self._connection_attempted = True
            else:
                # Reset flag to allow retry on next call
                self._connection_attempted = False

            return connection_successful
        finally:
            self._is_connecting = False

    def reset_connection(self):
        """Reset connection state to force reconnection on next ensure_connection() call.
        Useful when config changes or connection needs to be refreshed."""
        logger.info("Resetting Plex connection state")
        self.server = None
        self.music_library = None
        self._all_libraries_mode = False
        self._connection_attempted = False
        self._last_connection_check = 0

    def _setup_client(self):
        config = config_manager.get_plex_config()
        
        if not config.get('base_url'):
            logger.warning("Plex server URL not configured")
            return
        
        try:
            if config.get('token'):
                # Read timeout for every Plex request. Configurable because a
                # deep scan on a large/remote library can take a single 100-item
                # page longer than the old hard-coded 15s (which killed the scan
                # with "0 artists"). See plex.request_timeout_seconds.
                timeout = config_manager.get('plex.request_timeout_seconds', 30) or 30
                self._scan_retries = int(config_manager.get('plex.scan_retries', 2) or 0)
                self.server = PlexServer(config['base_url'], config['token'], timeout=timeout)
            else:
                logger.error("Plex token not configured")
                return
            
            self._find_music_library()
            logger.debug(f"Successfully connected to Plex server: {self.server.friendlyName}")
            
        except Exception as e:
            logger.error(f"Failed to connect to Plex server: {e}")
            self.server = None
    
    def get_available_music_libraries(self) -> List[Dict[str, str]]:
        """Get list of all available music libraries on the Plex server.

        Prepends an "All Libraries (combined)" synthetic entry whose
        ``key`` is ``ALL_LIBRARIES_SENTINEL``. The settings UI renders
        this as a normal dropdown option; selecting it stores the
        sentinel as the saved preference, which flips the client into
        all-libraries read mode (see ``_all_libraries_mode``).
        """
        if not self.ensure_connection() or not self.server:
            return []

        try:
            music_libraries = []
            for section in self.server.library.sections():
                if section.type == 'artist':
                    music_libraries.append({
                        'title': section.title,
                        'key': str(section.key),
                        # ``value`` is what the frontend submits to
                        # ``/api/plex/select-music-library``. Real
                        # libraries use their title (preserves prior
                        # behavior). The synthetic sentinel entry below
                        # uses the sentinel string so the backend's
                        # ``set_music_library_by_name`` can recognize it.
                        'value': section.title,
                    })

            # Only offer the "All Libraries" option when the user actually
            # has more than one music library on their server — single-
            # library users don't need the extra menu item.
            if len(music_libraries) > 1:
                music_libraries.insert(0, {
                    'title': 'All Libraries (combined)',
                    'key': ALL_LIBRARIES_SENTINEL,
                    'value': ALL_LIBRARIES_SENTINEL,
                })

            logger.debug(f"Found {len(music_libraries)} music libraries (incl. sentinel)")
            return music_libraries
        except Exception as e:
            logger.error(f"Error getting music libraries: {e}")
            return []

    def set_music_library_by_name(self, library_name: str) -> bool:
        """Set the active music library by name.

        Special-case ``ALL_LIBRARIES_SENTINEL`` (``'__all_libraries__'``):
        flips the client into all-libraries mode where read methods union
        across every music section instead of querying a single one.
        """
        if not self.server:
            return False

        try:
            if library_name == ALL_LIBRARIES_SENTINEL:
                self.music_library = None
                self._all_libraries_mode = True
                logger.info("Set music library to: All Libraries (combined)")
                from database.music_database import MusicDatabase
                db = MusicDatabase()
                db.set_preference('plex_music_library', ALL_LIBRARIES_SENTINEL)
                return True

            for section in self.server.library.sections():
                if section.type == 'artist' and section.title == library_name:
                    self.music_library = section
                    self._all_libraries_mode = False
                    logger.info(f"Set music library to: {library_name}")

                    # Store preference in database
                    from database.music_database import MusicDatabase
                    db = MusicDatabase()
                    db.set_preference('plex_music_library', library_name)

                    return True

            logger.warning(f"Music library '{library_name}' not found")
            return False
        except Exception as e:
            logger.error(f"Error setting music library: {e}")
            return False

    def _find_music_library(self):
        if not self.server:
            return

        try:
            music_sections = []

            # Collect all music libraries
            for section in self.server.library.sections():
                if section.type == 'artist':
                    music_sections.append(section)

            if not music_sections:
                logger.warning("No music library found on Plex server")
                return

            # Check if user has a saved preference
            try:
                from database.music_database import MusicDatabase
                db = MusicDatabase()
                preferred_library = db.get_preference('plex_music_library')

                if preferred_library == ALL_LIBRARIES_SENTINEL:
                    # User opted into all-libraries mode — read methods
                    # union across every music section.
                    self.music_library = None
                    self._all_libraries_mode = True
                    logger.debug(
                        f"Using all-libraries mode across "
                        f"{len(music_sections)} music sections"
                    )
                    return

                if preferred_library:
                    # Try to find the preferred library
                    for section in music_sections:
                        if section.title == preferred_library:
                            self.music_library = section
                            self._all_libraries_mode = False
                            logger.debug(f"Using user-selected music library: {section.title}")
                            return
            except Exception as e:
                logger.debug(f"Could not check library preference: {e}")

            # Priority order for common library names
            priority_names = ['Music', 'music', 'Audio', 'audio', 'Songs', 'songs']

            # First, try to find a library with a priority name
            for priority_name in priority_names:
                for section in music_sections:
                    if section.title == priority_name:
                        self.music_library = section
                        logger.debug(f"Found preferred music library: {section.title}")
                        return

            # If no priority match found, use the first one
            self.music_library = music_sections[0]
            logger.debug(f"Found music library (first available): {self.music_library.title}")

            # Log other available libraries if multiple exist
            if len(music_sections) > 1:
                other_libraries = [s.title for s in music_sections[1:]]
                logger.info(f"Other music libraries available: {', '.join(other_libraries)}")

        except Exception as e:
            logger.error(f"Error finding music library: {e}")
    
    def is_connected(self) -> bool:
        """Check if connected to Plex server with cached connection checks."""
        import time

        current_time = time.time()

        # Always attempt connection if not connected OR cache expired
        # This ensures we retry failed connections and detect disconnections
        should_check = (
            self.server is None or  # Not connected - always try
            current_time - self._last_connection_check > self._connection_check_interval  # Cache expired
        )

        if should_check:
            self._last_connection_check = current_time

            # Try to connect, but don't block if already connecting
            if not self._is_connecting:
                self.ensure_connection()

        # For status checks, only verify server connection, not music library
        # Music library might be None if user hasn't selected one yet
        return self.server is not None

    def is_fully_configured(self) -> bool:
        """Check if both server is connected AND music library is selected
        (or user has opted into all-libraries mode)."""
        return self.server is not None and (
            self.music_library is not None or self._all_libraries_mode
        )

    def is_all_libraries_mode(self) -> bool:
        """True when the user has selected the synthetic "All Libraries
        (combined)" option — read methods union across every music
        section instead of querying a single one. Public accessor so
        external callers don't reach into the underscore-prefixed
        flag directly."""
        return self._all_libraries_mode

    # ------------------------------------------------------------------
    # Library scope helpers — single dispatch point for "single section
    # vs all music sections" so every read method funnels through the
    # same branch.
    # ------------------------------------------------------------------

    def _can_query(self) -> bool:
        """True when there's something to query — a selected section or
        all-libraries mode + a connected server."""
        if not self.server:
            return False
        if self._all_libraries_mode:
            return True
        return self.music_library is not None

    def _get_music_sections(self) -> List:
        """Music sections currently in scope (one for single-library
        mode, every music section for all-libraries mode). Used by
        ``trigger_library_scan`` / ``is_library_scanning`` which take
        per-section action."""
        if not self.server:
            return []
        if self._all_libraries_mode:
            try:
                return [s for s in self.server.library.sections() if s.type == 'artist']
            except Exception as exc:
                logger.error(f"Error enumerating music sections: {exc}")
                return []
        if self.music_library:
            return [self.music_library]
        return []

    def _retry_bulk(self, dispatch, label: str):
        """Run a whole-library enumeration with retries.

        plexapi already pages the library in 100-item requests internally,
        but it has NO per-page retry: a single slow page raises and loses the
        entire enumeration, which the deep scan then reads as "0 artists" and
        stops. Retrying the fetch a few times with backoff lets a transient
        slow response recover instead of zeroing the scan. On persistent
        failure the last error is re-raised — callers turn that into
        last_fetch_failed=True, so we never hand back a silent partial list
        that removal-detection would read as "these are gone"."""
        retries = getattr(self, '_scan_retries', 2)
        attempts = max(1, retries + 1)
        last_err = None
        for i in range(attempts):
            try:
                return dispatch()
            except Exception as e:
                last_err = e
                if i < attempts - 1:
                    wait = min(2 ** i, 8)
                    logger.warning(
                        "Plex %s enumeration failed (attempt %d/%d): %s — retrying in %ss",
                        label, i + 1, attempts, e, wait,
                    )
                    time.sleep(wait)
        raise last_err

    def _all_artists(self) -> List[PlexArtist]:
        """Every artist in the configured scope."""
        if self._all_libraries_mode:
            return self._retry_bulk(lambda: self.server.library.search(libtype='artist'), 'artist')
        if self.music_library:
            return self._retry_bulk(lambda: self.music_library.searchArtists(), 'artist')
        return []

    def _all_albums(self) -> List[PlexAlbum]:
        """Every album in the configured scope."""
        if self._all_libraries_mode:
            return self._retry_bulk(lambda: self.server.library.search(libtype='album'), 'album')
        if self.music_library:
            return self._retry_bulk(lambda: self.music_library.albums(), 'album')
        return []

    def _all_tracks(self) -> List[PlexTrack]:
        """Every track in the configured scope."""
        if self._all_libraries_mode:
            return self._retry_bulk(lambda: self.server.library.search(libtype='track'), 'track')
        if self.music_library:
            return self._retry_bulk(lambda: self.music_library.searchTracks(), 'track')
        return []

    _WALK_PAGE = 500

    def _walk_tracks(self, filters: Optional[Dict[str, Any]] = None):
        """Every track in the configured scope, a page at a time, for the
        reads that look at each one once. ``_all_tracks`` holds them all as
        objects first, about 2 GB on 313,000 songs, and python hardly gives
        that back (#2936).

        Raises when a page stays unreadable or there is no section to read:
        what was yielded until then is a part, and must not pass for all."""
        sections = self._get_music_sections()
        if not sections:
            raise RuntimeError("no Plex music library could be read")
        extra = {'filters': filters} if filters else {}
        size = self._WALK_PAGE
        for section in sections:
            start = 0
            while True:
                page = self._retry_bulk(
                    lambda section=section, start=start: section.search(
                        libtype='track', container_start=start, container_size=size,
                        maxresults=size, **extra), 'track')
                yield from page
                if len(page) < size:
                    break
                start += size

    def _played_tracks(self):
        """The tracks with at least one play. The server picks them out
        (plexapi checks the filter against what the server says it knows);
        one that doesn't know it is read whole, still a page at a time."""
        try:
            yield from self._walk_tracks({'track.viewCount>>': 0})
        except (BadRequest, NotFound) as e:
            logger.info(f"Plex can't filter on plays, reading every track: {e}")
            yield from self._walk_tracks()

    def _search_general(self, **kwargs):
        """Generic search dispatch — single section or server-wide.

        Used by ``_find_track`` / ``search_tracks`` for fielded
        searches (title=, artist=, libtype=, limit=, etc).
        """
        if self._all_libraries_mode:
            return self.server.library.search(**kwargs)
        if self.music_library:
            return self.music_library.search(**kwargs)
        return []

    def _search_artists_by_name(self, title: str, limit: int = 1) -> List[PlexArtist]:
        """Find artist objects matching a name. Used by ``search_tracks``
        Stage 1 + ``search_albums`` artist-then-filter flow."""
        if self._all_libraries_mode:
            results = self.server.library.search(title=title, libtype='artist', limit=limit)
            return [r for r in results if isinstance(r, PlexArtist)]
        if self.music_library:
            return self.music_library.searchArtists(title=title, limit=limit)
        return []

    # ------------------------------------------------------------------
    # Cross-section dedup. Applied ONLY in all-libraries mode and ONLY
    # at the listing/stats layer. Never apply to ratingKey enumeration
    # (``get_all_artist_ids`` / ``get_all_album_ids``) — removal
    # detection compares those sets against DB-linked ratingKeys and
    # deduping would falsely prune library tracks pointing at the
    # non-canonical ratingKey. Single-library mode is a no-op fast
    # path so the dedup code path never touches it.
    # ------------------------------------------------------------------

    def _dedupe_artists(self, artists: List[PlexArtist]) -> List[PlexArtist]:
        """Collapse same-name artists across sections to a single
        canonical entry (the one with the higher track count). Returns
        the input unchanged in single-library mode and when there's
        nothing to dedup."""
        if not self._all_libraries_mode or not artists:
            return artists
        by_name: Dict[str, PlexArtist] = {}
        for a in artists:
            name_key = (getattr(a, 'title', '') or '').strip().lower()
            if not name_key:
                # Untitled artist — keep as-is, can't dedup blindly.
                by_name[f'__nokey_{getattr(a, "ratingKey", id(a))}'] = a
                continue
            existing = by_name.get(name_key)
            if existing is None:
                by_name[name_key] = a
                continue
            try:
                existing_count = getattr(existing, 'leafCount', 0) or 0
                new_count = getattr(a, 'leafCount', 0) or 0
                if new_count > existing_count:
                    by_name[name_key] = a
            except Exception as e:
                logger.debug("artist leafCount compare failed: %s", e)
        return list(by_name.values())

    def _dedupe_albums(self, albums: List[PlexAlbum]) -> List[PlexAlbum]:
        """Collapse same-album-by-same-artist across sections to a
        single canonical entry. Group key is (artist_lower, title_lower);
        canonical = higher track count. No-op in single-library mode."""
        if not self._all_libraries_mode or not albums:
            return albums
        by_key: Dict[tuple, PlexAlbum] = {}
        for alb in albums:
            title = (getattr(alb, 'title', '') or '').strip().lower()
            if not title:
                by_key[('__nokey__', getattr(alb, 'ratingKey', id(alb)))] = alb
                continue
            artist = ''
            try:
                artist = (getattr(alb, 'parentTitle', '') or '').strip().lower()
            except Exception as e:
                logger.debug("album parentTitle read failed: %s", e)
            key = (artist, title)
            existing = by_key.get(key)
            if existing is None:
                by_key[key] = alb
                continue
            try:
                existing_count = getattr(existing, 'leafCount', 0) or 0
                new_count = getattr(alb, 'leafCount', 0) or 0
                if new_count > existing_count:
                    by_key[key] = alb
            except Exception as e:
                logger.debug("album leafCount compare failed: %s", e)
        return list(by_key.values())
    
    def get_all_playlists(self) -> List[PlaylistInfo]:
        if not self.ensure_connection():
            logger.error("Not connected to Plex server")
            return []
        
        playlists = []
        
        try:
            for playlist in self.server.playlists():
                if getattr(playlist, 'playlistType', None) == 'audio':
                    playlist_info = PlaylistInfo.from_plex_playlist(playlist)
                    playlists.append(playlist_info)

            logger.info(f"Retrieved {len(playlists)} audio playlists")
            return playlists

        except Exception as e:
            logger.error(f"Error fetching playlists: {e}")
            return []
    
    def get_playlist_by_name(self, name: str) -> Optional[PlaylistInfo]:
        if not self.ensure_connection():
            return None
        
        try:
            playlist = self.server.playlist(name)
            if getattr(playlist, 'playlistType', None) == 'audio':
                return PlaylistInfo.from_plex_playlist(playlist)
            return None
            
        except NotFound:
            logger.info(f"Playlist '{name}' not found")
            return None
        except Exception as e:
            logger.error(f"Error fetching playlist '{name}': {e}")
            return None
    
    def get_playlists_by_name(self, name: str) -> List[PlaylistInfo]:
        """every audio playlist with this name, any casing, without loading
        its tracks. what a mirror's link is first found by (#2098)."""
        if not self.ensure_connection():
            return []
        wanted = str(name or '').strip().lower()
        try:
            return [
                PlaylistInfo(id=str(pl.ratingKey), title=pl.title,
                             description=getattr(pl, 'summary', None),
                             duration=getattr(pl, 'duration', 0) or 0,
                             leaf_count=getattr(pl, 'leafCount', 0) or 0, tracks=[])
                for pl in self.server.playlists()
                if getattr(pl, 'playlistType', None) == 'audio'
                and str(getattr(pl, 'title', '') or '').strip().lower() == wanted
            ]
        except Exception as e:
            logger.error(f"Error listing Plex playlists named '{name}': {e}")
            return []

    def _playlist_object(self, playlist_id):
        """the plex playlist with this ratingKey, None when it is gone"""
        if not playlist_id or not self.ensure_connection():
            return None
        try:
            pl = self.server.fetchItem(int(playlist_id))
        except Exception as e:  # noqa: BLE001 - gone, or not a key at all
            logger.debug(f"Plex playlist {playlist_id} could not be read: {e}")
            return None
        return pl if getattr(pl, 'playlistType', None) == 'audio' else None

    def get_playlist_by_id(self, playlist_id) -> Optional[PlaylistInfo]:
        """one playlist by its ratingKey, None when the server no longer has it"""
        pl = self._playlist_object(playlist_id)
        if pl is None:
            return None
        return PlaylistInfo(id=str(pl.ratingKey), title=pl.title,
                            description=getattr(pl, 'summary', None),
                            duration=getattr(pl, 'duration', 0) or 0,
                            leaf_count=getattr(pl, 'leafCount', 0) or 0, tracks=[])

    def _target_playlist(self, playlist_name: str, playlist_id=None):
        """the playlist a write goes to: the one with this id while the server
        still has it (a rename there is followed), else the one with the name.
        raises NotFound like ``server.playlist`` when there is neither."""
        followed = self._playlist_object(playlist_id) if playlist_id else None
        if followed is not None:
            return followed
        return self.server.playlist(playlist_name)

    # A single createPlaylist/addItems call with ~1000 ratingKeys builds an
    # oversized request that Plex (or a reverse proxy) can reject outright or
    # silently truncate — the sync then reports success while the playlist is
    # short (#1047). All playlist writes go through bounded chunks instead.
    _PLAYLIST_ADD_CHUNK = 200

    def _add_items_chunked(self, playlist, tracks) -> None:
        """addItems in bounded chunks; raises on a failed chunk so callers
        can't mistake a partial write for success."""
        for i in range(0, len(tracks), self._PLAYLIST_ADD_CHUNK):
            playlist.addItems(tracks[i:i + self._PLAYLIST_ADD_CHUNK])

    def _verify_playlist_count(self, name: str, expected: int) -> None:
        """Read the playlist back and say honestly when Plex stored fewer
        tracks than were sent (a silent partial add). Log-only — the write
        already happened; this makes the discrepancy visible instead of
        letting 'synced N' over-report."""
        try:
            pl = self.server.playlist(name)
            actual = len([i for i in pl.items() if hasattr(i, 'ratingKey')])
            if actual < expected:
                logger.warning(f"Plex playlist '{name}': sent {expected} tracks but the server holds {actual} — partial add")
            else:
                logger.info(f"Plex playlist '{name}': verified {actual} tracks on server")
        except Exception as e:
            logger.debug(f"Playlist verify failed for '{name}': {e}")

    def create_playlist(self, name: str, tracks) -> bool:
        if not self.ensure_connection():
            logger.error("Not connected to Plex server")
            return False
        
        try:
            # Handle both TrackInfo objects and actual Plex track objects
            plex_tracks = []
            for track in tracks:
                if hasattr(track, 'ratingKey'):
                    # This is already a Plex track object
                    plex_tracks.append(track)
                elif hasattr(track, '_original_plex_track'):
                    # This is a TrackInfo object with stored original track reference
                    original_track = track._original_plex_track
                    if original_track is not None:
                        plex_tracks.append(original_track)
                        logger.debug(f"Using stored track reference for: {track.title} by {track.artist} (ratingKey: {original_track.ratingKey})")
                    else:
                        logger.warning(f"Stored track reference is None for: {track.title} by {track.artist}")
                elif hasattr(track, 'title'):
                    # Fallback: This is a TrackInfo object, need to find the actual track
                    plex_track = self._find_track(track.title, track.artist, track.album)
                    if plex_track:
                        plex_tracks.append(plex_track)
                    else:
                        logger.warning(f"Track not found in Plex: {track.title} by {track.artist}")
            
            logger.info(f"Processed {len(tracks)} input tracks, resulting in {len(plex_tracks)} valid Plex tracks for playlist '{name}'")
            
            if plex_tracks:
                # Additional validation
                valid_tracks = [t for t in plex_tracks if t is not None and hasattr(t, 'ratingKey')]
                logger.info(f"Final validation: {len(valid_tracks)} valid tracks with ratingKeys")
                
                if valid_tracks:
                    # Debug the track objects before creating playlist
                    logger.debug("About to create playlist with tracks:")
                    for i, track in enumerate(valid_tracks):
                        logger.debug(f"  Track {i+1}: {track.title} (type: {type(track)}, ratingKey: {track.ratingKey})")

                    # Create with the FIRST chunk only, then append the rest in
                    # bounded chunks (#1047) — the compatibility cascade below
                    # stays, it just never sends an oversized single request.
                    first = valid_tracks[:self._PLAYLIST_ADD_CHUNK]
                    rest = valid_tracks[self._PLAYLIST_ADD_CHUNK:]
                    playlist = None
                    try:
                        playlist = self.server.createPlaylist(name, first)
                    except Exception as create_error:
                        logger.error(f"CreatePlaylist failed: {create_error}")
                        # Try alternative approach - pass items as list
                        try:
                            playlist = self.server.createPlaylist(name, items=first)
                            logger.debug("createPlaylist succeeded using items parameter")
                        except Exception as alt_error:
                            logger.error(f"Alternative createPlaylist also failed: {alt_error}")
                            # Try creating empty playlist first, then adding tracks
                            try:
                                logger.debug("Trying to create empty playlist first, then add tracks...")
                                playlist = self.server.createPlaylist(name, [])
                                self._add_items_chunked(playlist, first)
                            except Exception as empty_error:
                                logger.error(f"Empty playlist approach also failed: {empty_error}")
                                # Final attempt: Create with first item, then add the rest
                                try:
                                    logger.debug("Trying to create playlist with first track, then add remaining...")
                                    playlist = self.server.createPlaylist(name, first[0])
                                    if len(first) > 1:
                                        self._add_items_chunked(playlist, first[1:])
                                except Exception as final_error:
                                    logger.error(f"Final playlist creation attempt failed: {final_error}")
                                    raise create_error from final_error
                    if playlist is not None:
                        if rest:
                            self._add_items_chunked(playlist, rest)
                        logger.info(f"Created playlist '{name}' with {len(valid_tracks)} tracks "
                                    f"({(len(rest) // self._PLAYLIST_ADD_CHUNK) + 1 if rest else 1} chunk(s))")
                        self._verify_playlist_count(name, len(valid_tracks))
                        return True
                    return False
                else:
                    logger.error(f"No valid tracks with ratingKeys for playlist '{name}'")
                    return False
            else:
                logger.error(f"No tracks found for playlist '{name}'")
                return False
                
        except Exception as e:
            logger.error(f"Error creating playlist '{name}': {e}")
            return False
    
    def copy_playlist(self, source_name: str, target_name: str) -> bool:
        """Copy a playlist to create a backup"""
        if not self.ensure_connection():
            return False
        
        try:
            # Get the source playlist
            source_playlist = self.server.playlist(source_name)
            
            # Get all tracks from source playlist
            source_tracks = source_playlist.items()
            logger.debug(f"Retrieved {len(source_tracks) if source_tracks else 0} tracks from source playlist")
            
            # Validate tracks
            if not source_tracks:
                logger.warning(f"Source playlist '{source_name}' has no tracks to copy")
                return False
                
            # Filter for valid track objects
            valid_tracks = [track for track in source_tracks if hasattr(track, 'ratingKey')]
            logger.debug(f"Found {len(valid_tracks)} valid tracks with ratingKeys")
            
            if not valid_tracks:
                logger.error(f"No valid tracks found in source playlist '{source_name}'")
                return False
            
            # Delete target playlist if it exists (for overwriting backup)
            try:
                target_playlist = self.server.playlist(target_name)
                target_playlist.delete()
                logger.info(f"Deleted existing backup playlist '{target_name}'")
            except NotFound:
                pass  # Target doesn't exist, which is fine
            
            # Create new playlist with copied tracks
            try:
                self.server.createPlaylist(target_name, items=valid_tracks)
                logger.info(f"Created backup playlist '{target_name}' with {len(valid_tracks)} tracks")
                return True
            except Exception as create_error:
                logger.error(f"Failed to create backup playlist: {create_error}")
                # Try alternative method
                try:
                    new_playlist = self.server.createPlaylist(target_name)
                    new_playlist.addItems(valid_tracks)
                    logger.info(f"Created backup playlist '{target_name}' with {len(valid_tracks)} tracks (alternative method)")
                    return True
                except Exception as alt_error:
                    logger.error(f"Alternative backup creation also failed: {alt_error}")
                    return False
                
        except NotFound:
            logger.error(f"Source playlist '{source_name}' not found")
            return False
        except Exception as e:
            logger.error(f"Error copying playlist '{source_name}' to '{target_name}': {e}")
            return False

    def append_to_playlist(self, playlist_name: str, tracks: List[TrackInfo], *,
                           playlist_id=None) -> bool:
        """Append tracks to an existing playlist (creates it if missing).

        Differs from `update_playlist`: never deletes existing tracks,
        never recreates the playlist, no backup. Used by sync mode
        'append' so user-added tracks on the server playlist survive
        re-syncing the source. Dedupe-by-ratingKey ensures we don't
        re-add tracks the playlist already contains."""
        if not self.ensure_connection():
            return False

        try:
            try:
                existing_playlist = self._target_playlist(playlist_name, playlist_id)
            except NotFound:
                logger.info(
                    f"Plex append: playlist '{playlist_name}' doesn't exist yet — "
                    f"creating with {len(tracks)} tracks"
                )
                return self.create_playlist(playlist_name, tracks)

            existing_keys = {
                str(t.ratingKey) for t in existing_playlist.items()
                if hasattr(t, 'ratingKey')
            }
            new_tracks = [
                t for t in tracks
                if hasattr(t, 'ratingKey') and str(t.ratingKey) not in existing_keys
            ]

            if not new_tracks:
                logger.info(
                    f"Plex append: no new tracks to add to '{playlist_name}' "
                    f"(all {len(tracks)} matched-tracks already present)"
                )
                return True

            self._add_items_chunked(existing_playlist, new_tracks)
            logger.info(
                f"Plex append: added {len(new_tracks)} new tracks to '{playlist_name}' "
                f"(skipped {len(tracks) - len(new_tracks)} already present)"
            )
            self._verify_playlist_count(playlist_name, len(existing_keys) + len(new_tracks))
            return True
        except Exception as e:
            logger.error(f"Error appending to Plex playlist '{playlist_name}': {e}")
            return False

    def reconcile_playlist(self, playlist_name: str, tracks: List[TrackInfo], *,
                           playlist_id=None) -> bool:
        """In-place reconcile (#792): bring an existing playlist's tracks to match
        ``tracks`` by adding the missing ones and removing the gone ones, WITHOUT
        deleting/recreating the playlist — so its custom poster, summary, and
        ratingKey survive the sync. Creates the playlist if it doesn't exist.

        Returns False on any failure so the caller can fall back to replace."""
        if not self.ensure_connection():
            return False
        try:
            from core.sync.playlist_edit import plan_playlist_reconcile
            try:
                existing = self._target_playlist(playlist_name, playlist_id)
            except NotFound:
                logger.info(f"Plex reconcile: '{playlist_name}' doesn't exist — creating")
                return self.create_playlist(playlist_name, tracks)

            current_items = [i for i in existing.items() if hasattr(i, 'ratingKey')]
            current_ids = [str(i.ratingKey) for i in current_items]
            desired_ids = [str(t.ratingKey) for t in tracks if hasattr(t, 'ratingKey')]
            plan = plan_playlist_reconcile(current_ids, desired_ids)

            add_set, remove_set = set(plan['add']), set(plan['remove'])
            to_add = [t for t in tracks if hasattr(t, 'ratingKey') and str(t.ratingKey) in add_set]
            to_remove = [i for i in current_items if str(i.ratingKey) in remove_set]

            if to_add:
                self._add_items_chunked(existing, to_add)
            if to_remove:
                try:
                    existing.removeItems(to_remove)
                except (AttributeError, TypeError):
                    # Older plexapi: no batch removeItems — drop one at a time.
                    for it in to_remove:
                        try:
                            existing.removeItem(it)
                        except Exception as one_err:
                            logger.debug("Plex reconcile: removeItem failed: %s", one_err)
            logger.info(
                f"Plex reconcile '{playlist_name}': +{len(to_add)} / -{len(to_remove)} "
                f"(playlist preserved)"
            )
            self._verify_playlist_count(playlist_name, len(desired_ids))
            return True
        except Exception as e:
            logger.error(f"Error reconciling Plex playlist '{playlist_name}': {e}")
            return False

    def read_playlist_track_ids(self, playlist_name: str, playlist_id=None) -> Optional[List[str]]:
        """what the server playlist holds right now, for the sync's readback
        (#2235). None when it can't be read, never a guess: [] means empty."""
        if not self.ensure_connection():
            return None
        try:
            try:
                playlist = self._target_playlist(playlist_name, playlist_id)
            except NotFound:
                return None
            return [str(i.ratingKey) for i in playlist.items() if hasattr(i, 'ratingKey')]
        except Exception as e:
            logger.debug(f"Plex playlist readback for '{playlist_name}' failed: {e}")
            return None

    def get_playlist_track_ids(self, playlist_id, playlist_name: str = "") -> List[str]:
        """The playlist's current track ratingKeys, in current order. [] if missing."""
        if not self.ensure_connection():
            return []
        try:
            playlist = None
            try:
                playlist = self.server.fetchItem(int(playlist_id))
            except Exception:
                playlist = None
            if playlist is None and playlist_name:
                try:
                    playlist = self.server.playlist(playlist_name)
                except Exception:
                    playlist = None
            if playlist is None:
                return []
            return [str(i.ratingKey) for i in playlist.items() if hasattr(i, 'ratingKey')]
        except Exception as e:
            logger.error(f"Error getting Plex playlist track ids '{playlist_name}': {e}")
            return []

    def reorder_playlist(self, playlist_id, playlist_name: str, ordered_ids) -> bool:
        """In-place reorder a playlist to an exact ordered ratingKey list ('Align
        playlists'). Moves items into sequence and removes any current item NOT in
        ``ordered_ids`` (so 'Mirror source' drops extras; 'Keep extras' includes
        them in the list). Uses moveItem/removeItems so the playlist's poster,
        summary and ratingKey survive — never deletes/recreates. Order-only: every
        id in ``ordered_ids`` is already in the playlist (the caller validated)."""
        if not self.ensure_connection():
            return False
        try:
            playlist = None
            try:
                playlist = self.server.fetchItem(int(playlist_id))
            except Exception as e:
                logger.debug("Plex reorder fetchItem failed: %s", e)
            if playlist is None and playlist_name:
                try:
                    playlist = self.server.playlist(playlist_name)
                except Exception as e:
                    logger.debug("Plex reorder by-name failed: %s", e)
            if playlist is None:
                logger.error(f"Plex reorder: playlist not found (id={playlist_id}, name='{playlist_name}')")
                return False

            ordered = [str(i) for i in (ordered_ids or []) if str(i)]
            ordered_set = set(ordered)
            items = [i for i in playlist.items() if hasattr(i, 'ratingKey')]
            by_rk = {str(i.ratingKey): i for i in items}

            # Drop items not in the desired list (extras, for Mirror source).
            to_remove = [i for i in items if str(i.ratingKey) not in ordered_set]
            if to_remove:
                try:
                    playlist.removeItems(to_remove)
                except (AttributeError, TypeError):
                    for it in to_remove:
                        try:
                            playlist.removeItem(it)
                        except Exception as one_err:
                            logger.debug("Plex reorder: removeItem failed: %s", one_err)

            # Move each desired item into place: first to the front (after=None),
            # then each subsequent one after its predecessor.
            prev = None
            for sid in ordered:
                it = by_rk.get(sid)
                if it is None:
                    continue
                try:
                    playlist.moveItem(it, after=prev)
                except Exception as mv_err:
                    logger.warning(f"Plex reorder moveItem failed for {sid}: {mv_err}")
                    return False
                prev = it
            logger.info(f"Aligned Plex playlist '{playlist_name}' order ({len(ordered)} tracks)")
            return True
        except Exception as e:
            logger.error(f"Error reordering Plex playlist '{playlist_name}': {e}")
            return False

    def _replace_in_place(self, playlist, playlist_name: str, tracks) -> bool:
        """make an existing playlist hold exactly these tracks, in this order,
        without deleting it: it keeps its ratingKey, poster and summary, and
        the mirror linked to it keeps finding it (#2098). False = the caller
        deletes it and makes it again."""
        wanted = [t for t in tracks if t is not None and hasattr(t, 'ratingKey')]
        if not wanted or len(wanted) != len(tracks):
            return False        # some need a lookup first: create_playlist does that
        try:
            current = [i for i in playlist.items() if hasattr(i, 'ratingKey')]
            if [str(i.ratingKey) for i in current] == [str(t.ratingKey) for t in wanted]:
                logger.info(f"Plex playlist '{playlist_name}' already holds these {len(wanted)} tracks")
                return True
            if current:
                playlist.removeItems(current)
            self._add_items_chunked(playlist, wanted)
        except Exception as e:  # noqa: BLE001 - the recreate below still gets it right
            logger.warning(f"Plex replace of '{playlist_name}' in place failed ({e})")
            return False
        logger.info(f"Replaced the tracks of Plex playlist '{playlist_name}' in place ({len(wanted)} tracks)")
        return True

    def update_playlist(self, playlist_name: str, tracks: List[TrackInfo], *,
                        playlist_id=None) -> bool:
        """rewrite a playlist, or make it. ``playlist_id`` is the playlist a
        mirror is linked to; without one, or once it is gone, the name finds it."""
        if not self.ensure_connection():
            return False
        
        try:
            existing_playlist = self._target_playlist(playlist_name, playlist_id)
            
            # Check if backup is enabled in config
            from core.settings import config_manager
            from core.sync.playlist_edit import playlist_backup_enabled
            create_backup = playlist_backup_enabled(config_manager)
            
            if create_backup:
                backup_name = f"{playlist_name} Backup"
                logger.info(f"Creating backup playlist '{backup_name}' before sync")
                
                if self.copy_playlist(existing_playlist.title, backup_name):
                    logger.info("Backup created successfully")
                else:
                    logger.warning("Failed to create backup, continuing with sync")
            
            if self._replace_in_place(existing_playlist, playlist_name, tracks):
                return True

            # Delete original and recreate
            existing_playlist.delete()
            return self.create_playlist(playlist_name, tracks)
            
        except NotFound:
            logger.info(f"Playlist '{playlist_name}' not found, creating new one")
            return self.create_playlist(playlist_name, tracks)
        except Exception as e:
            logger.error(f"Error updating playlist '{playlist_name}': {e}")
            return False
    
    def set_playlist_image(self, playlist_name: str, image_url: str,
                           local_path: Optional[str] = None) -> bool:
        """Set the poster image for a playlist from a URL, or from a local
        file when one is given and exists.

        Plex fetches a URL itself, so a SoulSync-local address (127.0.0.1)
        breaks when Plex runs in another container or host. A local file
        sidesteps the network entirely via uploadPoster(filepath=...).
        """
        if not self.ensure_connection() or (not image_url and not local_path):
            return False
        try:
            import os
            playlist = self.server.playlist(playlist_name)
            if local_path and os.path.isfile(local_path):
                playlist.uploadPoster(filepath=local_path)
            else:
                playlist.uploadPoster(url=image_url)
            logger.info(f"Set playlist poster for '{playlist_name}'")
            return True
        except Exception as e:
            logger.warning(f"Could not set playlist poster for '{playlist_name}': {e}")
        return False

    def _find_track(self, title: str, artist: str, album: str) -> Optional[PlexTrack]:
        if not self._can_query():
            return None

        try:
            search_results = self._search_general(title=title, artist=artist, album=album)

            for result in search_results:
                if isinstance(result, PlexTrack):
                    if (result.title.lower() == title.lower() and
                        result.artist().title.lower() == artist.lower() and
                        result.album().title.lower() == album.lower()):
                        return result

            broader_search = self._search_general(title=title, artist=artist)
            for result in broader_search:
                if isinstance(result, PlexTrack):
                    if (result.title.lower() == title.lower() and
                        result.artist().title.lower() == artist.lower()):
                        return result

            return None

        except Exception as e:
            logger.error(f"Error searching for track '{title}' by '{artist}': {e}")
            return None
    
    def search_tracks(self, title: str, artist: str, limit: int = 15) -> List[TrackInfo]:
        """
        Searches for tracks using an efficient, multi-stage "early exit" strategy.
        It stops and returns results as soon as candidates are found.
        """
        if not self._can_query():
            logger.warning("Plex music library not found. Cannot perform search.")
            return []

        try:
            candidate_tracks = []
            found_track_keys = set()

            def add_candidates(tracks):
                """Helper function to add unique tracks to the main candidate list."""
                for track in tracks:
                    if track.ratingKey not in found_track_keys:
                        candidate_tracks.append(track)
                        found_track_keys.add(track.ratingKey)

            # --- Stage 1: High-Precision Search (Artist -> then filter by Title) ---
            if artist:
                logger.debug(f"Stage 1: Searching for artist '{artist}'")
                artist_results = self._search_artists_by_name(title=artist, limit=1)
                if artist_results:
                    plex_artist = artist_results[0]
                    all_artist_tracks = plex_artist.tracks()
                    lower_title = title.lower()
                    stage1_results = [track for track in all_artist_tracks if lower_title in track.title.lower()]
                    add_candidates(stage1_results)
                    logger.debug(f"Stage 1 found {len(stage1_results)} candidates.")
            
            # --- Early Exit: If Stage 1 found results, stop here ---
            if candidate_tracks:
                logger.info(f"Found {len(candidate_tracks)} candidates in Stage 1. Exiting early.")
                tracks = [TrackInfo.from_plex_track(track) for track in candidate_tracks[:limit]]
                # Store references to original tracks for playlist creation
                for i, track_info in enumerate(tracks):
                    if i < len(candidate_tracks):
                        track_info._original_plex_track = candidate_tracks[i]
                        logger.debug(f"Stored original track reference for '{track_info.title}' (ratingKey: {candidate_tracks[i].ratingKey})")
                    else:
                        logger.warning(f"Index mismatch: cannot store original track for '{track_info.title}'")
                return tracks

            # --- Stage 2: Flexible Keyword Search (Artist + Title combined) ---
            search_query = f"{artist} {title}".strip()
            logger.debug(f"Stage 2: Performing keyword search for '{search_query}'")
            stage2_results = self._search_general(title=search_query, libtype='track', limit=limit)
            add_candidates(stage2_results)

            # --- Early Exit: If Stage 2 found results, stop here ---
            if candidate_tracks:
                logger.info(f"Found {len(candidate_tracks)} candidates in Stage 2. Exiting early.")
                tracks = [TrackInfo.from_plex_track(track) for track in candidate_tracks[:limit]]
                # Store references to original tracks for playlist creation
                for i, track_info in enumerate(tracks):
                    if i < len(candidate_tracks):
                        track_info._original_plex_track = candidate_tracks[i]
                        logger.debug(f"Stored original track reference for '{track_info.title}' (ratingKey: {candidate_tracks[i].ratingKey})")
                    else:
                        logger.warning(f"Index mismatch: cannot store original track for '{track_info.title}'")
                return tracks

            # --- Stage 3: Title-Only Fallback REMOVED ---
            # Removed to prevent false positives where tracks with same title 
            # but different artists are incorrectly matched
            
            tracks = [TrackInfo.from_plex_track(track) for track in candidate_tracks[:limit]]
    
            # Store references to original tracks for playlist creation
            for i, track_info in enumerate(tracks):
                if i < len(candidate_tracks):
                    track_info._original_plex_track = candidate_tracks[i]
                    logger.debug(f"Stored original track reference for '{track_info.title}' (ratingKey: {candidate_tracks[i].ratingKey})")
                else:
                    logger.warning(f"Index mismatch: cannot store original track for '{track_info.title}'")
    
            if tracks:
                logger.info(f"Found {len(tracks)} total potential matches for '{title}' by '{artist}' after all stages.")
            
            return tracks
            
        except Exception as e:
            logger.error(f"Error during multi-stage search for title='{title}', artist='{artist}': {e}")
            import traceback
            traceback.print_exc()
            return []




    def get_library_stats(self) -> Dict[str, int]:
        if not self._can_query():
            return {}

        try:
            # Apply dedup to artist + album counts so stats match what
            # the user actually sees in the library list (deduped). Tracks
            # stay raw — same track in two sections means two distinct
            # files / Plex entries, not a logical duplicate.
            return {
                'artists': len(self._dedupe_artists(self._all_artists())),
                'albums': len(self._dedupe_albums(self._all_albums())),
                'tracks': len(self._all_tracks())
            }
        except Exception as e:
            logger.error(f"Error getting library stats: {e}")
            return {}

    def get_recently_added_albums(self, maxresults: int = 400,
                                   libtype: Optional[str] = 'album') -> List:
        """Recently added items across the configured scope.

        In all-libraries mode, iterates every music section and concats
        each section's ``recentlyAdded`` list. Honors ``maxresults``
        per-section to bound the response. Caller is responsible for
        further sorting / deduping if needed.

        Pass ``libtype=None`` to skip the type filter (returns mixed
        artists / albums / tracks). Used by the database update worker's
        deep-scan recent-content sweep — pre-fix it reached
        ``self.music_library.recentlyAdded()`` directly which crashed
        in all-libraries mode (music_library is None there).
        """
        if not self.ensure_connection() or not self._can_query():
            return []

        def _call(target):
            try:
                if libtype is not None:
                    return target.recentlyAdded(libtype=libtype, maxresults=maxresults)
                return target.recentlyAdded(maxresults=maxresults)
            except TypeError:
                # Older PlexAPI versions don't accept libtype/maxresults
                # as kwargs — fall back to bare call.
                return target.recentlyAdded()

        try:
            if self._all_libraries_mode:
                aggregate = []
                for section in self._get_music_sections():
                    try:
                        aggregate.extend(_call(section))
                    except Exception as inner_exc:
                        logger.debug(f"recentlyAdded failed for section '{section.title}': {inner_exc}")
                return aggregate
            if self.music_library:
                return _call(self.music_library)
            return []
        except Exception as exc:
            logger.error(f"Error getting recently added albums: {exc}")
            return []

    def get_recently_updated_albums(self, limit: int = 400) -> List:
        """Albums sorted by ``updatedAt`` descending across the scope.

        Used by the deep-scan to catch metadata corrections (renames,
        re-tagging) that recently-added doesn't surface. In all-
        libraries mode, unions across every music section.
        """
        if not self.ensure_connection() or not self._can_query():
            return []
        try:
            return self._search_general(sort='updatedAt:desc', libtype='album', limit=limit)
        except Exception as exc:
            logger.error(f"Error getting recently updated albums: {exc}")
            return []

    def _known_ids(self, ids) -> Optional[set]:
        """the ids plex has an item for, None when it couldn't say. an item in
        its trash (``deletedAt``) has no file any more and isn't counted"""
        if not self.ensure_connection():
            return None
        known: set = set()
        try:
            wanted = [int(i) for i in dict.fromkeys(ids)]
            for i in range(0, len(wanted), 100):
                try:
                    items = self.server.fetchItems(wanted[i:i + 100])
                except NotFound:
                    continue  # it has none of these
                known.update(str(item.ratingKey) for item in items
                             if not item._data.attrib.get('deletedAt'))
        except Exception as exc:
            logger.debug(f"Could not ask Plex which ids it has: {exc}")
            return None
        return known

    def get_music_library_folders(self) -> List[Dict[str, Any]]:
        """every music library on the server with its folders, as Plex names
        them: ``[{library, folders}]``. All of them, not only the selected
        one: the library coverage check lists everything Plex has."""
        if not self.ensure_connection() or not self._can_query() or not self.server:
            return []
        out: List[Dict[str, Any]] = []
        try:
            sections = [s for s in self.server.library.sections() if s.type == 'artist']
        except Exception as exc:
            logger.debug(f"Could not list music sections: {exc}")
            return []
        for section in sections:
            try:
                folders = [str(loc) for loc in (section.locations or []) if loc]
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"Could not read locations for section '{getattr(section, 'title', '?')}': {exc}")
                folders = []
            out.append({"library": str(getattr(section, 'title', '') or ''), "folders": folders})
        return out

    def get_music_library_locations(self) -> List[str]:
        """Folder roots configured for the music library scope.

        Single-library mode returns the selected section's locations.
        All-libraries mode unions locations across every music section
        — needed by ``web_server.py``'s file-path resolver to recognize
        files under any music root, not just one.
        """
        if not self.ensure_connection() or not self._can_query():
            return []
        try:
            sections = self._get_music_sections()
            locations = []
            for section in sections:
                try:
                    for loc in section.locations:
                        if loc and loc not in locations:
                            locations.append(loc)
                except Exception as inner_exc:
                    logger.debug(f"Could not read locations for section '{getattr(section, 'title', '?')}': {inner_exc}")
            return locations
        except Exception as exc:
            logger.error(f"Error getting music library locations: {exc}")
            return []
    
    def get_play_history(self, limit=500):
        """Fetch recently played tracks from Plex.

        Returns list of dicts with: track_title, artist, album, played_at,
        duration_ms, track_id (ratingKey).
        """
        if not self.ensure_connection() or not self.server:
            return []

        try:
            history = self.server.history(librarySectionID=self.music_library.key if self.music_library else None,
                                          maxresults=limit)
            results = []
            for item in history:
                if item.type != 'track':
                    continue
                try:
                    results.append({
                        'track_title': item.title or '',
                        'artist': item.grandparentTitle or '',
                        'album': item.parentTitle or '',
                        # plexapi gives the server's local time with no zone;
                        # the history keeps utc (the clock last.fm and
                        # listenbrainz copies come back in)
                        'played_at': (item.viewedAt.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
                                      if getattr(item, 'viewedAt', None) else None),
                        'duration_ms': (item.duration or 0),
                        'track_id': str(item.ratingKey),
                        # who played it: 1 is the server owner, anyone else
                        # their plex.tv user id. files the play in their pile
                        'account_id': (str(item.accountID) if getattr(item, 'accountID', None) is not None
                                       else None),
                    })
                except Exception:
                    continue
            logger.info(f"Retrieved {len(results)} play history entries from Plex")
            return results
        except Exception as e:
            logger.error(f"Error getting Plex play history: {e}")
            return []

    def get_track_play_counts(self):
        """Get viewCount for every played track in the music library.

        Returns dict of {ratingKey: play_count}.
        """
        if not self.ensure_connection() or not self._can_query():
            return {}

        try:
            counts = {}
            for track in self._played_tracks():
                view_count = getattr(track, 'viewCount', 0) or 0
                if view_count > 0:
                    counts[str(track.ratingKey)] = view_count
            logger.info(f"Retrieved play counts for {len(counts)} tracks from Plex")
            return counts
        except Exception as e:
            logger.error(f"Error getting Plex track play counts: {e}")
            return {}

    def get_curation_signals(self):
        """What the account SoulSync is connected as has chosen about a track.

        Returns ``{account_name: [{path, favorite, rating, in_playlist}, ...]}``
        in the same shape Jellyfin and Navidrome use.

        **Single-user, and that is a real limitation.** Plex ratings belong to
        the account whose token this client holds — the owner. Reading a home
        or managed user's ratings needs account switching (MyPlexAccount /
        switchUser), which SoulSync has no support for anywhere: one token, one
        PlexServer, no user enumeration. So on Plex this protects "tracks the
        owner rated", not Cremonies' "tracks anyone likes". Better than the
        nothing that came before it, but a smaller promise than the other two
        servers make.

        Plex has no favourite flag for tracks either, so ``userRating`` is the
        only signal — 0-10 in Plex's scale, halved to the 0-5 the decision core
        expects. Playlist membership is read from the server's audio playlists.
        """
        if not self.ensure_connection() or not self._can_query():
            return {}

        account = 'plex'
        try:
            account = str(getattr(self.server, 'friendlyName', '') or 'plex')
        except Exception as e:
            logger.debug(f"Plex curation: could not read account name: {e}")

        per_track = {}
        try:
            # every track, not a filter's pick: a rating missed here is a song
            # the cleaner may delete
            for track in self._walk_tracks():
                rating = getattr(track, 'userRating', None)
                if rating in (None, ''):
                    continue
                path = _plex_track_path(track)
                if not path:
                    continue
                try:
                    # Plex stores 0-10; the decision core works in 0-5.
                    scaled = float(rating) / 2.0
                except (TypeError, ValueError):
                    continue
                per_track[path] = {'path': path, 'favorite': False,
                                   'rating': scaled, 'in_playlist': False}
        except Exception as e:
            logger.error(f"Plex curation: reading ratings failed: {e}")
            return {}

        # Playlist membership — a track someone bothered to put in a playlist
        # is wanted, same as on the other servers.
        try:
            for playlist in (self.server.playlists() or []):
                if (getattr(playlist, 'playlistType', '') or '') != 'audio':
                    continue
                for item in playlist.items():
                    path = _plex_track_path(item)
                    if not path:
                        continue
                    entry = per_track.setdefault(
                        path, {'path': path, 'favorite': False,
                               'rating': None, 'in_playlist': False})
                    entry['in_playlist'] = True
                    held_by = entry.setdefault('playlists', [])
                    # "All Music" holds every song: nobody put them there, so a
                    # self-filling playlist is counted but never named
                    if getattr(playlist, 'smart', False) is not True:
                        held_by.append(str(getattr(playlist, 'title', '') or ''))
        except Exception as e:
            logger.warning(f"Plex curation: reading playlists failed: {e}")

        logger.info(f"Plex curation: {len(per_track)} signal(s) for {account}")
        return {account: list(per_track.values())}

    def get_all_artists(self) -> List[PlexArtist]:
        """Get all artists from the music library.

        In all-libraries mode, dedupes same-name artists across
        sections (canonical = higher track count) so the library list
        doesn't show "Drake" twice when Drake is in two sections.
        Single-library mode is unaffected — dedup helper is a no-op.
        """
        # last_fetch_failed lets callers tell "library is genuinely empty"
        # from "the fetch failed" — both come back as [] (#stale-artists).
        self.last_fetch_failed = True
        if not self.ensure_connection() or not self._can_query():
            logger.error("Not connected to Plex server or no music library")
            return []

        try:
            raw = self._all_artists()
            artists = self._dedupe_artists(raw)
            if len(raw) != len(artists):
                logger.info(
                    f"Found {len(raw)} artists across all music sections "
                    f"({len(artists)} unique after cross-section dedup)"
                )
            else:
                logger.info(f"Found {len(artists)} artists in Plex library")
            self.last_fetch_failed = False
            return artists
        except Exception as e:
            logger.error(f"Error getting all artists: {e}")
            return []

    def get_all_artist_ids(self) -> set:
        """Get all artist IDs from Plex library (lightweight, for removal detection)."""
        if not self.ensure_connection() or not self._can_query():
            return set()
        try:
            artists = self._all_artists()
            ids = {str(a.ratingKey) for a in artists}
            logger.info(f"Retrieved {len(ids)} artist IDs from Plex")
            return ids
        except Exception as e:
            logger.error(f"Error getting artist IDs from Plex: {e}")
            return set()

    def get_all_album_ids(self) -> set:
        """Get all album IDs from Plex library (lightweight, for removal detection)."""
        if not self.ensure_connection() or not self._can_query():
            return set()
        try:
            albums = self._all_albums()
            ids = {str(a.ratingKey) for a in albums}
            logger.info(f"Retrieved {len(ids)} album IDs from Plex")
            return ids
        except Exception as e:
            logger.error(f"Error getting album IDs from Plex: {e}")
            return set()

    def update_artist_genres(self, artist: PlexArtist, genres: List[str]):
        """Update artist genres"""
        try:
            # Clear existing genres first
            for genre in artist.genres:
                artist.removeGenre(genre)
            
            # Add new genres
            for genre in genres:
                artist.addGenre(genre)
            
            # Use safe logging to avoid Unicode encoding errors
            try:
                logger.info(f"Updated genres for {artist.title}: {len(genres)} genres")
            except UnicodeEncodeError:
                logger.info(f"Updated genres for artist (ID: {artist.ratingKey}): {len(genres)} genres")
            return True
        except Exception as e:
            logger.error(f"Error updating genres for {artist.title}: {e}")
            return False
    
    def update_artist_poster(self, artist: PlexArtist, image_data: bytes):
        """Update artist poster image"""
        try:
            # Upload poster using Plex API
            upload_url = f"{self.server._baseurl}/library/metadata/{artist.ratingKey}/posters"
            headers = {
                'X-Plex-Token': self.server._token,
                'Content-Type': 'image/jpeg'
            }
            
            response = requests.post(upload_url, data=image_data, headers=headers, timeout=(10, 60))
            response.raise_for_status()
            
            # Refresh artist to see changes
            artist.refresh()
            logger.info(f"Updated poster for {artist.title}")
            return True
            
        except Exception as e:
            logger.error(f"Error updating poster for {artist.title}: {e}")
            return False
    
    def update_artist_background(self, artist: PlexArtist, image_data: bytes):
        """Set the artist's background ("art"): the wide picture behind the
        artist page in Plexamp and the web app (#1957)."""
        try:
            upload_url = f"{self.server._baseurl}/library/metadata/{artist.ratingKey}/arts"
            headers = {
                'X-Plex-Token': self.server._token,
                'Content-Type': 'image/jpeg'
            }
            response = requests.post(upload_url, data=image_data, headers=headers, timeout=30)
            response.raise_for_status()
            artist.refresh()
            logger.info(f"Updated background for {artist.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating background for {artist.title}: {e}")
            return False

    @staticmethod
    def artist_has_background(artist) -> bool:
        art = str(getattr(artist, 'art', '') or '')
        return bool(art) and 'default' not in art.lower()

    def update_album_poster(self, album, image_data: bytes):
        """Update album poster image"""
        try:
            # Upload poster using Plex API
            upload_url = f"{self.server._baseurl}/library/metadata/{album.ratingKey}/posters"
            headers = {
                'X-Plex-Token': self.server._token,
                'Content-Type': 'image/jpeg'
            }
            
            response = requests.post(upload_url, data=image_data, headers=headers, timeout=(10, 60))
            response.raise_for_status()
            
            # Refresh album to see changes
            album.refresh()
            logger.info(f"Updated poster for album '{album.title}' by '{album.parentTitle}'")
            return True
            
        except Exception as e:
            logger.error(f"Error updating poster for album '{album.title}': {e}")
            return False
    
    def parse_update_timestamp(self, artist: PlexArtist) -> Optional[datetime]:
        """Parse the last update timestamp from artist summary"""
        try:
            # Get artist summary which stores our timestamp
            summary = getattr(artist, 'summary', '') or ''
            
            # Look for timestamp pattern: -updatedAtYYYY-MM-DD
            pattern = r'-updatedAt(\d{4}-\d{2}-\d{2})'
            match = re.search(pattern, summary)
            
            if match:
                date_str = match.group(1)
                parsed_date = datetime.strptime(date_str, '%Y-%m-%d')
                return parsed_date
            
            return None
            
        except Exception as e:
            logger.debug(f"Error parsing timestamp for {artist.title}: {e}")
            return None
    
    def is_artist_ignored(self, artist: PlexArtist) -> bool:
        """Check if artist is manually marked to be ignored"""
        try:
            # Check summary field where we store timestamps and ignore flags
            summary = getattr(artist, 'summary', '') or ''
            return '-IgnoreUpdate' in summary
        except Exception as e:
            logger.debug(f"Error checking ignore status for {artist.title}: {e}")
            return False
    
    def needs_update_by_age(self, artist: PlexArtist, refresh_interval_days: int) -> bool:
        """Check if artist needs updating based on age threshold"""
        try:
            # First check if artist is manually ignored
            if self.is_artist_ignored(artist):
                logger.debug(f"Artist {artist.title} is manually ignored")
                return False
            
            # If refresh_interval_days is 0, always update (full refresh)
            if refresh_interval_days == 0:
                return True
            
            last_update = self.parse_update_timestamp(artist)
            
            # If no timestamp found, needs update
            if last_update is None:
                return True
            
            # Check if last update is older than threshold
            threshold_date = datetime.now() - timedelta(days=refresh_interval_days)
            return last_update < threshold_date
            
        except Exception as e:
            logger.debug(f"Error checking update age for {artist.title}: {e}")
            return True  # Default to needing update if error
    
    def update_artist_biography(self, artist: PlexArtist, biography: Optional[str] = None) -> bool:
        """Update artist summary with current timestamp. ``biography`` fills a
        summary that's empty, never one that already has text (#1993)"""
        try:
            # Get current summary/biography
            current_summary = getattr(artist, 'summary', '') or ''
            
            # Preserve any IgnoreUpdate flag
            ignore_flag = ''
            if '-IgnoreUpdate' in current_summary:
                ignore_flag = '-IgnoreUpdate'
                # Remove IgnoreUpdate flag temporarily for processing
                current_summary = current_summary.replace('-IgnoreUpdate', '').strip()
            
            # Remove existing timestamp if present (ensures only one timestamp)
            pattern = r'\s*-updatedAt\d{4}-\d{2}-\d{2}\s*'
            clean_summary = re.sub(pattern, '', current_summary).strip()
            
            # Build new summary with timestamp
            today = datetime.now().strftime('%Y-%m-%d')
            
            # Add timestamp to summary field
            new_summary = clean_summary or (biography or '').strip()
            if ignore_flag:
                new_summary = f"{new_summary}\n\n{ignore_flag}".strip()
            new_summary = f"{new_summary}\n\n-updatedAt{today}".strip()
            
            # Use the correct Plex API syntax with .value
            artist.edit(**{
                'summary.value': new_summary
            })
            
            # Add a small delay to let the edit process
            import time
            time.sleep(0.5)
            
            # Reload to see the changes
            artist.reload()
            
            # Check if edit worked
            updated_summary = getattr(artist, 'summary', '') or ''
            
            if updated_summary and '-updatedAt' in updated_summary:
                logger.info(f"Updated summary timestamp for {artist.title}")
                return True
            else:
                return False
            
        except Exception as e:
            logger.error(f"Error updating summary for {artist.title}: {e}")
            return False
    
    def update_track_metadata(self, track_id: str, metadata: Dict[str, Any]) -> bool:
        if not self.ensure_connection():
            return False
        
        try:
            track = self.server.fetchItem(int(track_id))
            if isinstance(track, PlexTrack):
                edits = {}
                if 'title' in metadata:
                    edits['title'] = metadata['title']
                if 'artist' in metadata:
                    edits['artist'] = metadata['artist']
                if 'album' in metadata:
                    edits['album'] = metadata['album']
                if 'year' in metadata:
                    edits['year'] = metadata['year']
                
                if edits:
                    track.edit(**edits)
                    logger.info(f"Updated metadata for track: {track.title}")
                    return True
            
            return False
            
        except Exception as e:
            logger.error(f"Error updating track metadata: {e}")
            return False
    
    def trigger_library_scan(self, library_name: str = "Music") -> bool:
        """Trigger Plex library scan.

        In all-libraries mode, fans the scan trigger across every music
        section. Otherwise targets the auto-detected music section
        (``self.music_library`` — populated by ``_find_music_library``
        which iterates by ``section.type == 'artist'`` and works
        regardless of the section's display name). Falls back to
        looking up by ``library_name`` only when auto-detection
        hasn't run / failed (test fixtures, edge cases).

        Pre-fix this method ignored ``self.music_library`` and always
        called ``self.server.library.section(library_name)`` with the
        hardcoded "Music" default — broke for any non-English section
        name (Música, Musique, Musik, etc. — issue #535). Read
        methods like ``get_artists`` already routed through
        ``_get_music_sections`` so they didn't have the bug; this
        aligns the scan-trigger path with the same resolution.

        Returns True if at least one section was successfully
        triggered.
        """
        if not self.ensure_connection():
            return False

        section_label = library_name
        try:
            if self._all_libraries_mode:
                sections = self._get_music_sections()
                if not sections:
                    logger.warning("All-libraries mode active but no music sections found")
                    return False
                triggered = 0
                for section in sections:
                    try:
                        section.update()
                        triggered += 1
                    except Exception as inner_exc:
                        logger.error(f"Failed to trigger scan for '{section.title}': {inner_exc}")
                logger.info(f"Triggered Plex library scan across {triggered}/{len(sections)} music sections")
                return triggered > 0

            # Prefer the auto-detected music section. Falls back to a
            # literal section lookup by library_name only when
            # auto-detection hasn't populated the cached reference.
            if self.music_library is not None:
                library = self.music_library
                section_label = library.title
            else:
                library = self.server.library.section(library_name)
                section_label = library_name
            library.update()  # Non-blocking scan request
            logger.info(f"Triggered Plex library scan for '{section_label}'")
            return True
        except Exception as e:
            logger.error(f"Failed to trigger library scan for '{section_label}': {e}")
            return False

    def playlist_tracks_for_tagging(self, playlist_id) -> List:
        """The tracks of one plex playlist, for tag_tracks_mood."""
        if not self.ensure_connection():
            return []
        playlist = self.server.fetchItem(int(playlist_id))
        return [t for t in playlist.items() if getattr(t, "type", "") == "track"]

    @staticmethod
    def tag_tracks_mood(tracks, tag: str) -> Dict[str, int]:
        """Add ``tag`` as a mood on each track that doesn't have it yet (wolf39us,
        Discord Nov 4 2026): with every song on a playlist tagged, a plex smart
        playlist can start from "mood is <tag>" and add rating rules on top.
        Plex metadata only, nothing is written to the files; existing moods stay."""
        wanted = tag.strip()
        counts = {"tagged": 0, "skipped": 0, "failed": 0}
        for track in tracks:
            try:
                have = {str(getattr(m, "tag", "")).casefold() for m in (track.moods or [])}
                if wanted.casefold() in have:
                    counts["skipped"] += 1
                    continue
                track.addMood(wanted)
                counts["tagged"] += 1
            except Exception as e:  # noqa: BLE001 - one track never stops the rest
                counts["failed"] += 1
                logger.debug(f"mood tag failed on {getattr(track, 'title', '?')}: {e}")
        return counts

    def trigger_folder_scan(self, folders: List[str]) -> bool:
        """Scan only these folders (#1978), given as Plex sees them. Each goes
        to the music section whose folder holds it; False, with nothing
        triggered, when any of them sits in no music section, so the caller
        scans the whole library instead of quietly missing an album."""
        if not folders or not self.ensure_connection():
            return False
        from core.library2.scan_paths import location_for
        try:
            sections = self._get_music_sections()
            if not sections and self.music_library is not None:
                sections = [self.music_library]
            plan = []
            for folder in folders:
                owner = None
                for section in sections:
                    if location_for(folder, list(getattr(section, "locations", None) or [])):
                        owner = section
                        break
                if owner is None:
                    logger.info(f"Plex folder scan: no music section holds {folder}")
                    return False
                plan.append((owner, folder))
            for section, folder in plan:
                section.update(path=folder)
            logger.info(f"Triggered Plex folder scan of {len(plan)} folder(s)")
            return True
        except Exception as e:
            logger.error(f"Plex folder scan failed: {e}")
            return False

    def _live_music_sections(self, library_name: str = "Music") -> List[Any]:
        """The music sections in scope, read live from /library/sections.

        A cached LibrarySection keeps the ``refreshing`` flag it had when it
        was fetched, so a scan that started while it was cached read as
        running forever and the scan automation waited out its 30 minutes
        (#2507). Single-library mode picks the configured section by key
        (two sections can share a name), all-libraries mode every music one.
        Raises when the server can't be read or the section is gone: an
        unknown scan state is not a finished scan."""
        root = self.server.query('/library/sections')
        dirs = [d for d in root.iter('Directory') if d.get('type') == 'artist']
        if self._all_libraries_mode:
            return dirs
        key = getattr(self.music_library, 'key', None) if self.music_library is not None else None
        chosen = [d for d in dirs if str(d.get('key')) == str(key)] if key is not None else []
        if not chosen:
            # no key cached, or the library was deleted and made again (a new
            # key, the same name): the music section by its name, when only
            # one has it
            title = (getattr(self.music_library, 'title', None) if self.music_library is not None
                     else None) or library_name
            named = [d for d in dirs if (d.get('title') or '').lower() == str(title).lower()]
            chosen = named if len(named) == 1 else []
        if not chosen:
            raise LookupError(f"Plex music section {key or library_name!r} not in /library/sections")
        return chosen

    @staticmethod
    def _section_refreshing(directory) -> bool:
        flag = directory.get('refreshing')
        if flag is None:
            return False            # older servers leave it out: the activity check decides
        flag = str(flag).strip().lower()
        if flag in ('1', 'true'):
            return True
        if flag in ('0', 'false', ''):
            return False
        raise ValueError(f"unreadable refreshing flag {flag!r} on section {directory.get('key')}")

    def is_library_scanning(self, library_name: str = "Music") -> bool:
        """Is a music section in scope scanning right now? (#2507)

        Live on every call: the sections' ``refreshing`` flags from
        /library/sections, then the server's activity feed for a library
        scan or refresh on one of those sections (some scans only show
        there). Raises when the state can't be read (not connected, the
        section is gone, the request failed): callers treat that as "still
        scanning" with their own timeout as the backstop, never as done.
        """
        if not self.ensure_connection() or self.server is None:
            raise ConnectionError("Not connected to Plex, scan state unknown")

        sections = self._live_music_sections(library_name)
        for d in sections:
            if self._section_refreshing(d):
                logger.debug("Plex section %s (%s) is refreshing", d.get('key'), d.get('title'))
                return True

        keys = {str(d.get('key')) for d in sections}
        titles = {(d.get('title') or '').lower() for d in sections if d.get('title')}
        try:
            # read raw: plexapi's Activity drops the <Context librarySectionID>
            feed = self.server.query('/activities')
        except Exception as activities_error:  # noqa: BLE001
            # the flags above were read live; the feed only adds scans they miss
            logger.debug(f"Could not check Plex activities: {activities_error}")
            return False
        for activity in feed.iter('Activity'):
            # a scan reports library.update.section, a metadata refresh
            # library.refresh.items; older servers library.scan / library.refresh
            if not str(activity.get('type') or '').startswith(
                    ('library.update', 'library.refresh', 'library.scan')):
                continue
            context = activity.find('Context')
            section_id = context.get('librarySectionID') if context is not None else None
            if section_id is not None:
                if str(section_id) in keys:
                    logger.debug("Plex scan activity on section %s", section_id)
                    return True
                continue
            title = (activity.get('title') or '').lower()
            if any(t in title for t in titles):
                logger.debug("Plex scan activity: %s", title)
                return True
        return False

    def search_albums(self, album_name: str = "", artist_name: str = "", limit: int = 20) -> List[Dict[str, Any]]:
        """Search for albums in Plex library"""
        if not self.ensure_connection() or not self._can_query():
            return []

        try:
            albums = []

            # Perform search - different approaches based on what we're searching for
            search_results = []

            if album_name and artist_name:
                # Search for albums by specific artist and title
                try:
                    # First try searching for the artist, then filter their albums
                    artist_results = self._search_artists_by_name(title=artist_name, limit=3)
                    for artist in artist_results:
                        try:
                            artist_albums = artist.albums()
                            for album in artist_albums:
                                if album_name.lower() in album.title.lower():
                                    search_results.append(album)
                        except Exception as e:
                            logger.debug(f"Error getting albums for artist {artist.title}: {e}")
                except Exception as e:
                    logger.debug(f"Artist search failed, trying general search: {e}")
                    # Fallback to general album search
                    try:
                        search_results = self._search_general(title=album_name)
                        # Filter to only albums
                        search_results = [r for r in search_results if isinstance(r, PlexAlbum)]
                    except Exception as e2:
                        logger.debug(f"General search also failed: {e2}")

            elif album_name:
                # Search for albums by title only
                try:
                    search_results = self._search_general(title=album_name)
                    # Filter to only albums
                    search_results = [r for r in search_results if isinstance(r, PlexAlbum)]
                except Exception as e:
                    logger.debug(f"Album title search failed: {e}")

            elif artist_name:
                # Search for all albums by artist
                try:
                    artist_results = self._search_artists_by_name(title=artist_name, limit=1)
                    if artist_results:
                        search_results = artist_results[0].albums()
                except Exception as e:
                    logger.debug(f"Artist album search failed: {e}")
            else:
                # Get all albums if no search terms
                try:
                    search_results = self._all_albums()
                except Exception as e:
                    logger.debug(f"Get all albums failed: {e}")
            
            # Process results and convert to standardized format
            if search_results:
                for result in search_results:
                    if isinstance(result, PlexAlbum):
                        try:
                            # Get album info
                            album_info = {
                                'id': str(result.ratingKey),
                                'title': result.title,
                                'artist': result.artist().title if result.artist() else "Unknown Artist",
                                'year': result.year,
                                'track_count': len(result.tracks()) if hasattr(result, 'tracks') else 0,
                                'plex_album': result  # Keep reference to original object
                            }
                            albums.append(album_info)
                            
                            if len(albums) >= limit:
                                break
                                
                        except Exception as e:
                            logger.debug(f"Error processing album {result.title}: {e}")
                            continue
            
            logger.debug(f"Found {len(albums)} albums matching query: album='{album_name}', artist='{artist_name}'")
            return albums
            
        except Exception as e:
            logger.error(f"Error searching albums: {e}")
            return []
    
    def get_album_by_name_and_artist(self, album_name: str, artist_name: str) -> Optional[Dict[str, Any]]:
        """Get a specific album by name and artist"""
        albums = self.search_albums(album_name, artist_name, limit=5)
        
        # Look for exact matches first
        for album in albums:
            if (album['title'].lower() == album_name.lower() and 
                album['artist'].lower() == artist_name.lower()):
                return album
        
        # Return first result if no exact match
        return albums[0] if albums else None


class PlexUserView(PlexClient):
    """the shared PlexClient, connected as one Plex Home user.

    plex writes playlists as whoever the connection's token is and lists a
    user only their own playlists, so a profile's syncs land on their Home
    user when the connection is theirs. this is a PlexClient of its own,
    with its own PlexServer (the user's token) and its own music library
    pick, so every method (create, reconcile, append, update, the finder's
    fetchItem) runs unchanged on it. it shares the base client's scan and
    retry settings and nothing else; nothing on the shared client changes.
    """

    def __init__(self, base: PlexClient, server: PlexServer, title: str = ''):
        PlexClient.__init__(self)
        self._base_client = base
        self.acting_as = title
        self.server = server
        self._connection_attempted = True
        self._scan_retries = getattr(base, '_scan_retries', 0)
        # start on the same library the app account is on; the profile's own
        # pick (set_music_library_by_name) replaces it on this view only
        self._all_libraries_mode = bool(getattr(base, '_all_libraries_mode', False))
        self.music_library = None
        base_title = getattr(getattr(base, 'music_library', None), 'title', None)
        if base_title and not self._all_libraries_mode:
            self._pick_section(base_title)
        if self.music_library is None and not self._all_libraries_mode:
            self._find_music_library()

    def _pick_section(self, library_name: str) -> bool:
        try:
            for section in self.server.library.sections():
                if section.type == 'artist' and section.title == library_name:
                    self.music_library = section
                    self._all_libraries_mode = False
                    return True
        except Exception as exc:  # noqa: BLE001
            logger.error(f"Plex per-user: could not list sections: {exc}")
        return False

    def ensure_connection(self) -> bool:
        # the user's connection was made when the view was; a reconnect is
        # the shared client's job, never a config re-read on this view
        return self.server is not None

    def reset_connection(self):
        pass

    def set_music_library_by_name(self, library_name: str) -> bool:
        """the profile's library pick, on this view only. the base method
        also writes the app-wide plex_music_library preference, which a
        profile's pick must not touch."""
        if not self.server:
            return False
        if library_name == ALL_LIBRARIES_SENTINEL:
            self.music_library = None
            self._all_libraries_mode = True
            return True
        if self._pick_section(library_name):
            logger.info(f"Per-profile: Plex library '{library_name}' for '{self.acting_as}'")
            return True
        logger.warning(f"Music library '{library_name}' not found for '{self.acting_as}'")
        return False

