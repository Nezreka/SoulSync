import os
import re
import requests
import time
from typing import List, Optional, Dict, Any, Tuple
from datetime import datetime, timezone
import json
from utils.logging_config import get_logger
from core.settings import config_manager
from core.library.bulk_paginate import paginate_all_items

# Shared dataclasses live in the neutral media_server package — every
# server client used to define a near-identical XTrackInfo /
# XPlaylistInfo. Lifted to one canonical type so consumers (matching
# engine, sync service) get a single import.
from core.media_server.types import TrackInfo, PlaylistInfo

logger = get_logger("jellyfin_client")


def _as_int(value: Any, default: int = 0) -> int:
    """Best-effort int for query params that may arrive as strings.

    Jellyfin accepts numeric params either way, so callers legitimately send
    both `{"Limit": 500}` and `{"Limit": "500"}`. Anything comparing them
    numerically has to normalise first or it raises TypeError on the string.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _primary_image_url(item_id: Optional[str], item: Dict[str, Any]) -> Optional[str]:
    """the item's primary image url, or None when jellyfin says it has none.

    jellyfin lists an item's images in ImageTags; an artist without a photo
    has no 'Primary' entry, and /Items/<id>/Images/Primary answers 404 for
    it. storing that url anyway (#1253) gave the artist a "photo" that never
    loads, and every enrichment worker only backfills a photo into an EMPTY
    thumb_url, so the phantom kept the real one out for good. an item whose
    dto carries no ImageTags at all (an older server, a lean request) keeps
    the old behaviour: we can't tell, so we don't guess.
    """
    if not item_id:
        return None
    tags = item.get('ImageTags')
    if isinstance(tags, dict) and not tags.get('Primary'):
        return None
    return f"/Items/{item_id}/Images/Primary"


from core.media_server.items import MediaAlbum, MediaArtist, MediaTrack, parse_iso_date


class JellyfinArtist(MediaArtist):
    """Jellyfin/Emby MusicArtist. Shape owned by ``core.media_server.items``."""
    server = 'jellyfin'

    def __init__(self, jellyfin_data: Dict[str, Any], client: 'JellyfinClient'):
        artist_id = jellyfin_data.get('Id', '')
        super().__init__(
            artist_id,
            jellyfin_data.get('Name', 'Unknown Artist'),
            client=client,
            data=jellyfin_data,
            added_at=parse_iso_date(jellyfin_data.get('DateCreated')),
            # TODO: Map Jellyfin genre data to match Plex format
            genres=[],
            summary=jellyfin_data.get('Overview', '') or '',
            # None when the artist has no image (#1253)
            thumb=_primary_image_url(artist_id, jellyfin_data),
        )

class JellyfinAlbum(MediaAlbum):
    """Jellyfin/Emby MusicAlbum. Shape owned by ``core.media_server.items``."""
    server = 'jellyfin'

    def __init__(self, jellyfin_data: Dict[str, Any], client: 'JellyfinClient'):
        album_id = jellyfin_data.get('Id', '')
        album_artists = jellyfin_data.get('AlbumArtists') or [{}]
        super().__init__(
            album_id,
            jellyfin_data.get('Name', 'Unknown Album'),
            client=client,
            data=jellyfin_data,
            added_at=parse_iso_date(jellyfin_data.get('DateCreated')),
            # The old wrapper never set a year; the insert path read None.
            year=jellyfin_data.get('ProductionYear'),
            # Album cover image, mirroring the artist one, so the library
            # scan stores albums.thumb_url instead of leaving it empty.
            thumb=_primary_image_url(album_id, jellyfin_data),
            artist_id=album_artists[0].get('Id', ''),
        )

class JellyfinTrack(MediaTrack):
    """Jellyfin/Emby Audio item. Shape owned by ``core.media_server.items``."""
    server = 'jellyfin'

    def __init__(self, jellyfin_data: Dict[str, Any], client: 'JellyfinClient'):
        # Bitrate + file size from MediaSources when present. `file_size`
        # powers the Library Disk Usage card on the Stats page.
        media_sources = jellyfin_data.get('MediaSources', [])
        bitrate = (media_sources[0].get('Bitrate') or 0) // 1000 if media_sources else None  # bps to kbps
        file_size = (media_sources[0].get('Size') or 0) if media_sources else None
        if file_size == 0:
            file_size = None
        super().__init__(
            jellyfin_data.get('Id', ''),
            jellyfin_data.get('Name', 'Unknown Track'),
            client=client,
            data=jellyfin_data,
            added_at=parse_iso_date(jellyfin_data.get('DateCreated')),
            duration_ms=jellyfin_data.get('RunTimeTicks', 0) // 10000,  # ticks to ms
            track_number=jellyfin_data.get('IndexNumber'),
            disc_number=jellyfin_data.get('ParentIndexNumber'),
            year=jellyfin_data.get('ProductionYear'),
            user_rating=jellyfin_data.get('UserData', {}).get('Rating'),
            path=jellyfin_data.get('Path'),
            bitrate_kbps=bitrate,
            file_size=file_size,
            album_id=jellyfin_data.get('AlbumId', ''),
            artist_ids=[artist.get('Id', '') for artist in jellyfin_data.get('ArtistItems', [])],
        )

from core.media_server.base import MediaServerBase
from core.media_server.contract import Capability


def playlist_create_body(name: str, user_id, *, is_public: bool = False,
                         shared_with=()) -> Dict[str, Any]:
    """the body for POST /Playlists.

    jellyfin 10.9+ makes a playlist public unless the body says otherwise
    (CreatePlaylistDto.IsPublic defaults to true), so every playlist SoulSync
    made for one person showed up for every user (#2148). older jellyfin and
    emby don't know the field and ignore it. no 'Ids': emby can't take an
    empty array, the tracks go in after."""
    body = {
        'Name': name,
        'UserId': user_id,
        'MediaType': 'Audio',
        'IsPublic': bool(is_public),
    }
    if shared_with:
        body['Users'] = [{'UserId': user, 'CanEdit': False} for user in shared_with]
    return body


class JellyfinClient(MediaServerBase):
    CAPABILITIES = frozenset({
        Capability.RECENTLY_ADDED, Capability.SCAN_TRIGGER, Capability.LIBRARY_STATS,
        Capability.PLAYLISTS, Capability.PLAYLIST_IMAGE, Capability.PLAY_HISTORY,
        Capability.CURATION_SIGNALS, Capability.METADATA_WRITE, Capability.PER_USER_VIEWS,
    })

    def scan_hints(self):
        # Bulk inserts from the Jellyfin cache lock the database with more
        # workers; the worker capped itself at 3 for Jellyfin.
        return {'max_workers_cap': 3,
                'preparing_message': 'Preparing Jellyfin cache for fast processing...',
                # per-artist album / per-album track listings live on a
                # process-wide singleton; the scan clears them
                'caches_listings': True}

    def image_url(self, thumb):
        """Jellyfin image references are /Items/<id>/Images/... paths (or a
        localhost URL holding one); they load with the base URL and the
        API key as X-Emby-Token."""
        if not thumb:
            return None
        from urllib.parse import urlparse
        jf_config = config_manager.get_jellyfin_config()
        base_url = (jf_config.get('base_url') or '').rstrip('/')
        if not base_url:
            return None
        path = thumb if thumb.startswith(('/Items/', '/api/')) else urlparse(thumb).path
        if not path.startswith(('/Items/', '/api/')):
            return None
        token = jf_config.get('api_key') or ''
        if not token:
            return f"{base_url}{path}"
        separator = '&' if '?' in path else '?'
        return f"{base_url}{path}{separator}X-Emby-Token={token}"

    def user_view(self, identity):
        """``as_user`` under the shared hook name (see MediaServerBase)."""
        user_id = (identity or {}).get('user_id')
        return self.as_user(user_id, (identity or {}).get('library_id')) if user_id else None

    # Sent alongside X-Emby-Token on every request.
    #
    # X-Emby-Token is the Emby-compatibility header Jellyfin has accepted
    # for years and newer servers no longer honour (#1232: Jellyfin 12
    # refuses every request, so the connection test reports nothing more
    # useful than "check your URL and API key").
    #
    # BOTH are sent rather than swapping: a server that wants the old one
    # ignores an extra Authorization header, and a server that wants the new
    # one ignores the old. That keeps every 10.x install working untouched.
    CLIENT_NAME = "SoulSync"
    DEVICE_NAME = "SoulSync"
    DEVICE_ID = "soulsync"

    def _auth_header(self) -> str:
        """The modern Authorization value Jellyfin expects."""
        return jellyfin_auth_headers(self.api_key)["Authorization"]

    def __init__(self):
        self.base_url: Optional[str] = None
        self.api_key: Optional[str] = None
        self.user_id: Optional[str] = None
        self.music_library_id: Optional[str] = None
        self._connection_attempted = False
        self._is_connecting = False
        # Why the last request failed, in the server's own words, so the
        # connection test can say something better than "check your URL".
        self.last_error: str = ""
        # the server answers and takes the key, but nobody on it has a music
        # library: that is no wrong address or key (#3178)
        self.no_music_library = False

        # Performance optimization: comprehensive caches
        self._album_cache = {}
        self._track_cache = {}
        self._artist_cache = {}
        
        # Metadata-only mode flag for performance optimization
        self._metadata_only_mode = False
        self._all_albums_cache = None
        self._all_tracks_cache = None
        self._cache_populated = False
        
        # Progress callback for UI updates during caching
        self._progress_callback = None
    
    def set_progress_callback(self, callback):
        """Set callback function for cache progress updates: callback(message)"""
        self._progress_callback = callback

    def reload_config(self):
        """Reset connection state so next ensure_connection() re-reads config.
        Called when settings are saved to pick up URL/API key changes."""
        self.base_url = None
        self.api_key = None
        self.user_id = None
        self.music_library_id = None
        self.last_error = ""
        self.no_music_library = False
        self._connection_attempted = False
        self.clear_cache()
        logger.info("Jellyfin client config reset — will reconnect with new settings")

    # a failed connection attempt used to latch: after the first try,
    # ensure_connection only ever reported what that try left behind, so a
    # jellyfin that was still starting when soulsync came up, or one blip,
    # read as disconnected until someone pressed Test in the sidebar (which
    # calls reload_config). navidrome's client already re-attempts after a
    # throttle; this is the same rule.
    _RECONNECT_THROTTLE_S = 20.0
    # a server that answers and has no music library for anybody: looked at
    # again now and then, one may have been added
    _NO_LIBRARY_THROTTLE_S = 300.0
    # a server that is off at its address: no page waits long for it
    _CONNECT_TIMEOUT_S = 5

    def ensure_connection(self) -> bool:
        """Ensure connection to Jellyfin server with lazy initialization.

        connected -> True at once. a failed attempt is retried once the
        throttle has passed instead of being remembered for good."""
        if self.base_url is not None and self.api_key is not None:
            return True

        if self._is_connecting or self._attempted_within(self._RECONNECT_THROTTLE_S):
            return False
        return self._connect()

    def _attempted_within(self, seconds: float) -> bool:
        return self._connection_attempted and \
            (time.monotonic() - getattr(self, '_last_connect_attempt', 0.0)) < seconds

    def _connect(self) -> bool:
        self._is_connecting = True
        try:
            self._setup_client()
            return self.base_url is not None and self.api_key is not None
        finally:
            # from when it gave up: an attempt can take as long as the wait
            self._last_connect_attempt = time.monotonic()
            self._is_connecting = False
            self._connection_attempted = True
    
    def _setup_client(self):
        """Setup Jellyfin client configuration"""
        config = config_manager.get_jellyfin_config()
        
        if not config.get('base_url'):
            logger.warning("Jellyfin server URL not configured")
            return
        
        if not config.get('api_key'):
            logger.warning("Jellyfin API key not configured") 
            return
            
        self.base_url = config['base_url'].rstrip('/')
        self.api_key = config['api_key']
        self.no_music_library = False
        self.last_error = ""

        try:
            # Test connection and get system info
            response = self._make_request('/System/Info')
            if response:
                server_name = response.get('ServerName', 'Unknown')
                logger.info(f"Successfully connected to Jellyfin server: {server_name}")
                
                # Get all users
                users_response = self._make_request('/Users')
                
                if not users_response:
                    raise ConnectionError(self.last_error or "no users found")

                # Check for a saved user preference
                from database.music_database import MusicDatabase
                db = MusicDatabase()
                preferred_user = db.get_preference('jellyfin_user')

                valid_user_found = False

                # If a preferred user is saved, try that user first
                if preferred_user:
                    for user in users_response:
                        if user.get('Name') == preferred_user:
                            candidate_id = user['Id']
                            try:
                                views_response = self._make_request(f'/Users/{candidate_id}/Views')
                                if views_response:
                                    for view in views_response.get('Items', []):
                                        collection_type = (view.get('CollectionType') or '').lower()
                                        if collection_type == 'music':
                                            self.user_id = candidate_id
                                            self.music_library_id = view['Id']
                                            logger.info(f"Using preferred user: {preferred_user} (Music Library: {view.get('Name')})")
                                            valid_user_found = True
                                            break
                            except Exception as e:
                                logger.debug(f"Preferred user {preferred_user} failed: {e}")
                            break

                # Check for a saved library preference for the selected user
                preferred_library = db.get_preference('jellyfin_music_library')

                # Fall back to auto-detect if preference is missing or invalid
                if not valid_user_found:
                    for user in users_response:
                        candidate_id = user['Id']
                        candidate_name = user.get('Name', 'Unknown')

                        try:
                            views_response = self._make_request(f'/Users/{candidate_id}/Views')

                            if views_response:
                                for view in views_response.get('Items', []):
                                    collection_type = (view.get('CollectionType') or '').lower()

                                    if collection_type == 'music':
                                        self.user_id = candidate_id
                                        self.music_library_id = view['Id']
                                        logger.info(f"Using user: {candidate_name} (Music Library: {view.get('Name')})")
                                        valid_user_found = True
                                        break
                        except Exception as e:
                            logger.debug(f"Skipping user {candidate_name} due to error: {e}")
                            continue

                        if valid_user_found:
                            break

                # If we found a user, check if there's a saved library preference to apply
                if valid_user_found and preferred_library:
                    try:
                        views_response = self._make_request(f'/Users/{self.user_id}/Views')
                        if views_response:
                            for view in views_response.get('Items', []):
                                collection_type = (view.get('CollectionType') or '').lower()
                                if collection_type == 'music' and view.get('Name') == preferred_library:
                                    self.music_library_id = view['Id']
                                    logger.info(f"Applied saved library preference: {preferred_library}")
                                    break
                    except Exception as e:
                        logger.debug(f"Could not apply library preference: {e}")

                if not valid_user_found:
                    # a user whose libraries could not be read says nothing about them
                    self.no_music_library = not self.last_error
                    logger.error("Connected to Jellyfin, but could not find any user with access to a Music library")
                    
        except Exception as e:
            logger.error(f"Failed to connect to Jellyfin server: {e}")
            self.last_error = self.last_error or str(e)

        if not (self.user_id and self.music_library_id) and not self.no_music_library:
            # it didn't answer (a request that fails raises nothing, it is None).
            # with the address left in place this read as set up, was never tried
            # again, and stayed offline until somebody pressed Test (#3221)
            self.base_url = None
            self.api_key = None
    
    def _find_music_library(self):
        """Find the music library in Jellyfin"""
        if not self.user_id:
            return
            
        try:
            views_response = self._make_request(f'/Users/{self.user_id}/Views')
            if not views_response:
                return
                
            for view in views_response.get('Items', []):
                if view.get('CollectionType') == 'music':
                    self.music_library_id = view['Id']
                    logger.info(f"Found music library: {view.get('Name', 'Music')}")
                    break
            
            if not self.music_library_id:
                logger.warning("No music library found on Jellyfin server")
                
        except Exception as e:
            logger.error(f"Error finding music library: {e}")

    def get_available_music_libraries(self) -> List[Dict[str, str]]:
        """Get list of all available music libraries from Jellyfin"""
        if not self.ensure_connection() or not self.user_id:
            return []

        try:
            views_response = self._make_request(f'/Users/{self.user_id}/Views')
            if not views_response:
                return []

            music_libraries = []
            for view in views_response.get('Items', []):
                collection_type = (view.get('CollectionType') or '').lower()
                if collection_type == 'music':
                    music_libraries.append({
                        'title': view.get('Name', 'Music'),
                        'key': str(view['Id'])
                    })

            logger.debug(f"Found {len(music_libraries)} music libraries")
            return music_libraries
        except Exception as e:
            logger.error(f"Error getting music libraries: {e}")
            return []

    def set_music_library_by_name(self, library_name: str) -> bool:
        """Set the active music library by name"""
        if not self.user_id:
            return False

        try:
            views_response = self._make_request(f'/Users/{self.user_id}/Views')
            if not views_response:
                return False

            for view in views_response.get('Items', []):
                collection_type = (view.get('CollectionType') or '').lower()
                if collection_type == 'music' and view.get('Name') == library_name:
                    self.music_library_id = view['Id']
                    logger.info(f"Set music library to: {library_name}")

                    # Store preference in database
                    from database.music_database import MusicDatabase
                    db = MusicDatabase()
                    db.set_preference('jellyfin_music_library', library_name)

                    return True

            logger.warning(f"Music library '{library_name}' not found")
            return False
        except Exception as e:
            logger.error(f"Error setting music library: {e}")
            return False

    # the users list is one request per user (their views) and personal
    # settings waits on it every open: 15 s on a server with a few users.
    # the views are asked for in parallel and the answer kept for a while.
    _USERS_CACHE_TTL_S = 600
    _USERS_VIEW_WORKERS = 8

    def get_available_users(self) -> List[Dict[str, str]]:
        """Get list of users that have music libraries"""
        if not self.ensure_connection():
            return []

        cached = getattr(self, '_users_cache', None)
        if cached and (time.monotonic() - cached[0]) < self._USERS_CACHE_TTL_S:
            return list(cached[1])

        try:
            users_response = self._make_request('/Users')
            if not users_response:
                return []

            def _has_music(user):
                candidate_id = user['Id']
                candidate_name = user.get('Name', 'Unknown')
                try:
                    views_response = self._make_request(f'/Users/{candidate_id}/Views')
                    for view in (views_response or {}).get('Items', []):
                        if (view.get('CollectionType') or '').lower() == 'music':
                            return {'id': candidate_id, 'name': candidate_name}
                except Exception as e:
                    logger.debug(f"Skipping user {candidate_name} during enumeration: {e}")
                return None

            from concurrent.futures import ThreadPoolExecutor
            users = [u for u in users_response if u.get('Id')]
            with ThreadPoolExecutor(max_workers=min(self._USERS_VIEW_WORKERS, max(1, len(users)))) as pool:
                found = list(pool.map(_has_music, users))
            users_with_music = [u for u in found if u]

            logger.debug(f"Found {len(users_with_music)} users with music libraries")
            self._users_cache = (time.monotonic(), list(users_with_music))
            return users_with_music
        except Exception as e:
            logger.error(f"Error getting available users: {e}")
            return []

    def set_user_by_name(self, username: str) -> bool:
        """Set the active user by name, re-discover their music library, and save preference"""
        if not self.ensure_connection():
            return False

        try:
            users_response = self._make_request('/Users')
            if not users_response:
                return False

            for user in users_response:
                if user.get('Name') == username:
                    candidate_id = user['Id']

                    # Verify this user has a music library
                    views_response = self._make_request(f'/Users/{candidate_id}/Views')
                    if not views_response:
                        return False

                    for view in views_response.get('Items', []):
                        collection_type = (view.get('CollectionType') or '').lower()
                        if collection_type == 'music':
                            self.user_id = candidate_id
                            self.music_library_id = view['Id']
                            logger.info(f"Switched to user: {username} (Music Library: {view.get('Name')})")

                            # Save preference to database
                            from database.music_database import MusicDatabase
                            db = MusicDatabase()
                            db.set_preference('jellyfin_user', username)

                            # Clear caches since we switched users
                            self.clear_cache()

                            return True

                    logger.warning(f"User '{username}' has no music library")
                    return False

            logger.warning(f"User '{username}' not found")
            return False
        except Exception as e:
            logger.error(f"Error setting user: {e}")
            return False

    def _make_request(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        """Make authenticated request to Jellyfin API"""
        if not self.base_url or not self.api_key:
            return None

        url = f"{self.base_url}{endpoint}"
        headers = {
            'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
            'Content-Type': 'application/json'
        }

        # Use configurable timeout for bulk operations (lots of data).
        # `params` comes from every caller of this client and Jellyfin accepts
        # numbers as strings, so Limit arrives as either — core/video/sources.py
        # `_paged` sends {"Limit": "500"}. Comparing str to int raises
        # TypeError, which killed the entire video library scan before a single
        # item was read. Coerce rather than trusting the caller's type.
        is_bulk_operation = _as_int(params.get('Limit')) > 1000 if params else False
        config = config_manager.get_jellyfin_config()
        bulk_timeout = int(config.get('api_timeout', 120))
        timeout = bulk_timeout if is_bulk_operation else max(5, bulk_timeout // 6)
        if getattr(self, '_is_connecting', False):
            timeout = (self._CONNECT_TIMEOUT_S, timeout)
        
        try:
            response = requests.get(url, headers=headers, params=params, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.HTTPError as e:
            # Keep the status and the server's own words. "Check your URL and
            # API key" is the same message for a 401, a 404 and a 502, which
            # is why a Jellyfin 12 rejection looked like a typo (#1232).
            status = getattr(e.response, 'status_code', '?')
            detail = ''
            try:
                detail = (e.response.text or '')[:200].strip()
            except Exception:  # noqa: BLE001 - diagnostics must not throw
                detail = ''
            self.last_error = f"HTTP {status} from {endpoint}" + (f": {detail}" if detail else "")
            logger.error(f"Jellyfin API request failed: {self.last_error}")
            return None
        except requests.exceptions.RequestException as e:
            self.last_error = f"{type(e).__name__}: {e}"
            logger.error(f"Jellyfin API request failed: {e}")
            return None
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse Jellyfin response: {e}")
            return None
    
    def _populate_aggressive_cache(self):
        """Aggressively pre-populate ALL caches to eliminate individual API calls"""
        if self._cache_populated:
            return
        
        # Check if we're in metadata-only mode and skip expensive operations
        if self._metadata_only_mode:
            logger.info("Skipping cache population for metadata-only operation")
            self._cache_populated = True
            return
            
        logger.info("Starting aggressive Jellyfin cache population to eliminate slow individual API calls...")
        if self._progress_callback:
            self._progress_callback("Fetching all tracks in bulk...")
        
        try:
            # SIMPLIFIED APPROACH: Fetch all tracks, then all albums separately (robust and fast)
            logger.info("Fetching all tracks in bulk...")

            def _fetch_tracks_page(start_index, limit):
                params = {
                    'ParentId': self.music_library_id,
                    'IncludeItemTypes': 'Audio',
                    'Recursive': True,
                    'Fields': 'AlbumId,ArtistItems,Path,MediaSources',
                    'SortBy': 'AlbumId,IndexNumber',
                    'SortOrder': 'Ascending',
                    'StartIndex': start_index,
                    'Limit': limit
                }
                response = self._make_request(f'/Users/{self.user_id}/Items', params)
                return response.get('Items', []) if response else None  # None = failed page

            # Page in modest chunks so progress is reported every page — a single
            # huge silent request used to trip the 300s no-progress watchdog on
            # slow servers even though it was alive (see bulk_paginate docstring).
            tracks_outcome: Dict[str, Any] = {}
            all_tracks = paginate_all_items(
                _fetch_tracks_page,
                report_progress=self._progress_callback,
                label="tracks",
                on_retry_wait=lambda: time.sleep(5),
                outcome=tracks_outcome,
            )
            if not tracks_outcome.get('complete', True):
                # a prefix of the library is not a cache: an album cut in half
                # by the failure would read as an album with half its tracks,
                # and the deep scan deletes what it does not see. per-album
                # fetches are slower and answer for themselves.
                logger.warning("Jellyfin bulk track fetch was abandoned after %d tracks; not caching it, "
                               "albums will be fetched one at a time", len(all_tracks))
                all_tracks = []

            # Group tracks by album ID for instant lookup
            self._track_cache = {}
            for track_data in all_tracks:
                album_id = track_data.get('AlbumId')
                if album_id:
                    if album_id not in self._track_cache:
                        self._track_cache[album_id] = []
                    self._track_cache[album_id].append(JellyfinTrack(track_data, self))
            
            logger.info(f"Cached {len(all_tracks)} tracks for {len(self._track_cache)} albums")
            if self._progress_callback:
                self._progress_callback(f"Cached {len(all_tracks)} tracks. Now fetching albums...")
            
            # STEP 2: Fetch all albums in bulk (same proven pattern)
            logger.info("Fetching all albums in bulk...")

            def _fetch_albums_page(start_index, limit):
                params = {
                    'ParentId': self.music_library_id,
                    'IncludeItemTypes': 'MusicAlbum',
                    'Recursive': True,
                    'Fields': 'AlbumArtists,Artists',
                    'SortBy': 'SortName',
                    'SortOrder': 'Ascending',
                    'StartIndex': start_index,
                    'Limit': limit
                }
                response = self._make_request(f'/Users/{self.user_id}/Items', params)
                return response.get('Items', []) if response else None  # None = failed page

            albums_outcome: Dict[str, Any] = {}
            all_albums = paginate_all_items(
                _fetch_albums_page,
                report_progress=self._progress_callback,
                label="albums",
                on_retry_wait=lambda: time.sleep(5),
                outcome=albums_outcome,
            )
            if not albums_outcome.get('complete', True):
                # same rule: an artist whose later albums fell past the failure
                # would read as an artist missing those albums
                logger.warning("Jellyfin bulk album fetch was abandoned after %d albums; not caching it, "
                               "artists will be fetched one at a time", len(all_albums))
                all_albums = []

            # Group albums by artist ID for instant lookup
            self._album_cache = {}
            for album_data in all_albums:
                album_artists = album_data.get('AlbumArtists', [])
                for artist in album_artists:
                    artist_id = artist.get('Id')
                    if artist_id:
                        if artist_id not in self._album_cache:
                            self._album_cache[artist_id] = []
                        self._album_cache[artist_id].append(JellyfinAlbum(album_data, self))
            
            logger.info(f"Cached {len(all_albums)} albums for {len(self._album_cache)} artists")
            
            self._cache_populated = True
            logger.info("AGGRESSIVE CACHE COMPLETE! All subsequent album/track lookups will be INSTANT!")
            if self._progress_callback:
                self._progress_callback("Cache complete! Now processing artists...")
            
        except Exception as e:
            logger.error(f"Error in aggressive cache population: {e}")
            # Don't set cache_populated to True on error so we can retry
    
    def _populate_targeted_cache_for_albums(self, albums: List['JellyfinAlbum']):
        """Populate cache only for tracks in specific albums - much faster for incremental updates"""
        if not albums:
            return
            
        logger.info(f"Starting targeted Jellyfin cache for {len(albums)} recent albums...")
        if self._progress_callback:
            self._progress_callback(f"Caching tracks for {len(albums)} recent albums...")
        
        try:
            album_ids = [album.ratingKey for album in albums]
            cached_tracks = 0
            
            # Process albums individually - Jellyfin API requires ParentId per album
            for i, album_id in enumerate(album_ids):
                try:
                    # Fetch tracks for this specific album
                    params = {
                        'ParentId': album_id,
                        'IncludeItemTypes': 'Audio',
                        'Recursive': True,
                        'Fields': 'AlbumId,ArtistItems,Path,MediaSources',
                        'SortBy': 'IndexNumber',
                        'SortOrder': 'Ascending',
                        'Limit': 200  # Most albums won't have more than 200 tracks
                    }
                    
                    response = self._make_request(f'/Users/{self.user_id}/Items', params)
                    if response:
                        album_tracks = response.get('Items', [])
                        
                        # Cache tracks for this album
                        if album_tracks:
                            self._track_cache[album_id] = []
                            for track_data in album_tracks:
                                self._track_cache[album_id].append(JellyfinTrack(track_data, self))
                                cached_tracks += 1
                
                except Exception as e:
                    logger.debug(f"Error caching tracks for album {album_id}: {e}")
                    continue
                
                # Progress update every 50 albums
                if (i + 1) % 50 == 0 or i == len(album_ids) - 1:
                    progress_msg = f"Cached {cached_tracks} tracks from {i + 1} albums..."
                    logger.info(f"   {progress_msg}")
                    if self._progress_callback:
                        self._progress_callback(progress_msg)
            
            logger.info(f"Targeted cache complete: {cached_tracks} tracks cached for {len(self._track_cache)} albums")
            if self._progress_callback:
                self._progress_callback("Targeted cache complete! Now checking for new tracks...")
                
        except Exception as e:
            logger.error(f"Error in targeted cache population: {e}")
    
    def is_connected(self) -> bool:
        """Check if connected to Jellyfin server"""
        # not connected -> let ensure_connection decide whether it is time to
        # try again (it throttles). it used to ask only when NO attempt had
        # been made, so a failed first attempt was never retried from here
        if self.base_url is None or self.api_key is None:
            if not self._is_connecting:
                self.ensure_connection()
        elif getattr(self, 'no_music_library', False) and not self._is_connecting and \
                not self._attempted_within(self._NO_LIBRARY_THROTTLE_S):
            self._connect()
        return (self.base_url is not None and 
                self.api_key is not None and 
                self.user_id is not None and 
                self.music_library_id is not None)

    def trigger_folder_scan(self, folders: List[str]) -> bool:
        """Tell Jellyfin these folders changed (#1978), given as Jellyfin sees
        them, instead of refreshing the whole library. False, with nothing
        sent, when any of them is outside its music folders."""
        if not folders or not self.ensure_connection():
            return False
        from core.library2.scan_paths import location_for
        locations = self.get_music_library_locations()
        if not all(location_for(f, locations) for f in folders):
            logger.info("Jellyfin folder scan: a folder is outside the music libraries")
            return False
        try:
            import requests
            response = requests.post(
                f"{self.base_url}/Library/Media/Updated",
                headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                         'Content-Type': 'application/json'},
                json={"Updates": [{"Path": f, "UpdateType": "Modified"} for f in folders]},
                timeout=10)
            response.raise_for_status()
        except Exception as e:  # noqa: BLE001
            logger.error(f"Jellyfin folder scan failed: {e}")
            return False
        logger.info(f"Triggered Jellyfin folder scan of {len(folders)} folder(s)")
        return True

    def get_music_library_folders(self) -> List[Dict[str, Any]]:
        """every music library with its folders, as jellyfin names them:
        ``[{library, folders}]``. all of them, for the library coverage check"""
        if not self.ensure_connection():
            return []
        try:
            folders = self._make_request('/Library/VirtualFolders') or []
        except Exception as exc:  # noqa: BLE001
            logger.debug("jellyfin library folders lookup failed: %s", exc)
            return []
        return [{"library": str(f.get('Name') or ''),
                 "folders": [str(loc) for loc in (f.get('Locations') or []) if loc]}
                for f in folders if isinstance(f, dict)
                and str(f.get('CollectionType') or '').lower() == 'music']

    def get_music_library_locations(self) -> List[str]:
        """the folders behind the music library, as jellyfin sees them.
        the selected library when one is set, every music library otherwise"""
        if not self.ensure_connection():
            return []
        try:
            folders = self._make_request('/Library/VirtualFolders') or []
        except Exception as exc:  # noqa: BLE001
            logger.debug("jellyfin library folders lookup failed: %s", exc)
            return []
        music = [f for f in folders if isinstance(f, dict)
                 and str(f.get('CollectionType') or '').lower() == 'music']
        picked = [f for f in music if self.music_library_id
                  and str(f.get('ItemId') or '') == str(self.music_library_id)]
        locations: List[str] = []
        for folder in picked or music:
            for loc in folder.get('Locations') or []:
                if loc and str(loc) not in locations:
                    locations.append(str(loc))
        return locations
    
    def as_user(self, user_id: str, library_id: Optional[str] = None) -> 'JellyfinUserView':
        """this client, acting as one jellyfin user (see JellyfinUserView)."""
        return JellyfinUserView(self, user_id, library_id)

    def get_all_artists(self) -> List[JellyfinArtist]:
        """Get all artists from the music library - matches Plex interface"""
        # last_fetch_failed lets callers tell "library is genuinely empty"
        # from "the fetch failed" — both come back as [] (#stale-artists).
        self.last_fetch_failed = True
        if not self.ensure_connection() or not self.music_library_id:
            logger.error("Not connected to Jellyfin server or no music library")
            return []

        # PERFORMANCE OPTIMIZATION: Pre-populate ALL caches upfront for massive speedup
        self._populate_aggressive_cache()

        try:
            # Use proper AlbumArtists endpoint to match Jellyfin's "Album Artists" tab
            # This should return 3,966 artists including Weird Al
            params = {
                'ParentId': self.music_library_id,
                'Recursive': True,
                'SortBy': 'SortName',
                'SortOrder': 'Ascending'
            }

            response = self._make_request('/Artists/AlbumArtists', params)
            if not response:
                # a failed/empty HTTP response is a FAILURE, not an empty
                # library — an empty library still answers with Items: []
                return []

            artists = []
            for item in response.get('Items', []):
                artist = JellyfinArtist(item, self)
                # Cache the artist for quick lookup
                self._artist_cache[artist.ratingKey] = artist
                artists.append(artist)

            logger.info(f"Retrieved {len(artists)} album artists from Jellyfin AlbumArtists endpoint (with aggressive caching)")
            self.last_fetch_failed = False
            return artists

        except Exception as e:
            logger.error(f"Error getting artists from Jellyfin: {e}")
            return []
    
    def get_all_artist_ids(self) -> set:
        """Get all artist IDs from Jellyfin (lightweight, for removal detection).
        Does NOT trigger _populate_aggressive_cache()."""
        if not self.ensure_connection() or not self.music_library_id:
            return set()
        try:
            params = {
                'ParentId': self.music_library_id,
                'Recursive': True,
                'Fields': '',
                'EnableTotalRecordCount': False
            }
            response = self._make_request('/Artists/AlbumArtists', params)
            if not response:
                return set()
            ids = {item['Id'] for item in response.get('Items', []) if 'Id' in item}
            logger.info(f"Retrieved {len(ids)} artist IDs from Jellyfin (lightweight)")
            return ids
        except Exception as e:
            logger.error(f"Error getting artist IDs from Jellyfin: {e}")
            return set()

    def get_artist_ids_without_image(self) -> Optional[set]:
        """ids of album artists the server has no primary image for, or None
        when the answer can't be trusted (not connected, request failed).

        the phantom-url sweep (#1253) runs on this after every scan. one
        request, the same lightweight AlbumArtists call removal detection
        makes; ImageTags rides along in the dto by default.
        """
        if not self.ensure_connection() or not self.music_library_id:
            return None
        try:
            params = {
                'ParentId': self.music_library_id,
                'Recursive': True,
                'Fields': '',
                'EnableTotalRecordCount': False
            }
            response = self._make_request('/Artists/AlbumArtists', params)
            if not response:
                return None
            without = set()
            for item in response.get('Items', []):
                item_id = item.get('Id')
                if item_id and _primary_image_url(item_id, item) is None:
                    without.add(item_id)
            return without
        except Exception as e:
            logger.error(f"Error getting artist image tags from Jellyfin: {e}")
            return None

    def get_all_album_ids(self) -> set:
        """Get all album IDs from Jellyfin (lightweight, paginated, for removal detection).
        Does NOT trigger _populate_aggressive_cache()."""
        if not self.ensure_connection() or not self.music_library_id:
            return set()
        try:
            all_ids = set()
            start_index = 0
            limit = 10000
            while True:
                params = {
                    'ParentId': self.music_library_id,
                    'IncludeItemTypes': 'MusicAlbum',
                    'Recursive': True,
                    'Fields': '',
                    'SortBy': 'SortName',
                    'SortOrder': 'Ascending',
                    'StartIndex': start_index,
                    'Limit': limit,
                    'EnableTotalRecordCount': False
                }
                response = self._make_request(f'/Users/{self.user_id}/Items', params)
                if not response:
                    break
                items = response.get('Items', [])
                if not items:
                    break
                all_ids.update(item['Id'] for item in items if 'Id' in item)
                if len(items) < limit:
                    break
                start_index += limit
            logger.info(f"Retrieved {len(all_ids)} album IDs from Jellyfin (lightweight)")
            return all_ids
        except Exception as e:
            logger.error(f"Error getting album IDs from Jellyfin: {e}")
            return set()

    # page size for the per-artist / per-album listings. these used to be a
    # single request with Limit 200 / 100 and no second page, so a Various
    # Artists with 300 albums, or a box set with 120 tracks, listed short and
    # the deep scan deleted the rest as stale.
    _ITEM_PAGE_SIZE = 200

    def _fetch_all_items(self, params: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        """every item for a /Users/<id>/Items query, paged until the server
        says it is done. None when any page got no answer: a prefix is not a
        listing."""
        items: List[Dict[str, Any]] = []
        start = 0
        limit = self._ITEM_PAGE_SIZE
        while True:
            page_params = dict(params)
            page_params['StartIndex'] = start
            page_params['Limit'] = limit
            response = self._make_request(f'/Users/{self.user_id}/Items', page_params)
            if not response:
                return None
            page = response.get('Items', []) or []
            items.extend(page)
            total = response.get('TotalRecordCount')
            if len(page) < limit:
                break
            if isinstance(total, int) and len(items) >= total:
                break
            start += limit
        return items

    def get_albums_for_artist(self, artist_id: str) -> List[JellyfinAlbum]:
        """Get all albums for a specific artist"""
        return self.get_albums_for_artist_verified(artist_id)[0]

    def get_albums_for_artist_verified(self, artist_id: str) -> Tuple[List[JellyfinAlbum], bool]:
        """(albums, ok). ok is False when the request got no usable answer:
        not connected, a page failed, an exception. an empty list with ok
        True is an artist with no albums. the deep scan must tell the two
        apart, it deletes what it does not see."""
        from core.library_scope import native_jellyfin_artist_id
        artist_id = native_jellyfin_artist_id(artist_id)
        # Use cache if available
        if artist_id in self._album_cache:
            return self._album_cache[artist_id], True

        if not self.ensure_connection():
            return [], False

        try:
            params = {
                'ArtistIds': artist_id,
                'IncludeItemTypes': 'MusicAlbum',
                'Recursive': True,
                'SortBy': 'ProductionYear,SortName',
                'SortOrder': 'Ascending',
            }
            # an artist is one item across every library on the server, so
            # without the library this answered with their albums from all
            # of them: a second music library's albums (a profile's own,
            # #1199) landed in the shared scan through this fallback
            if self.music_library_id:
                params['ParentId'] = self.music_library_id
            items = self._fetch_all_items(params)
            if items is None:
                return [], False

            albums = [JellyfinAlbum(item, self) for item in items]

            # Cache the result
            self._album_cache[artist_id] = albums

            return albums, True

        except Exception as e:
            logger.error(f"Error getting albums for artist {artist_id}: {e}")
            return [], False

    def get_tracks_for_album(self, album_id: str) -> List[JellyfinTrack]:
        """Get all tracks for a specific album"""
        return self.get_tracks_for_album_verified(album_id)[0]

    def get_tracks_for_album_verified(self, album_id: str) -> Tuple[List[JellyfinTrack], bool]:
        """(tracks, ok). same contract as get_albums_for_artist_verified."""
        # Use cache if available
        if album_id in self._track_cache:
            return self._track_cache[album_id], True

        if not self.ensure_connection():
            return [], False

        try:
            params = {
                'ParentId': album_id,
                'IncludeItemTypes': 'Audio',
                'Fields': 'Path,MediaSources',
                'SortBy': 'IndexNumber',
                'SortOrder': 'Ascending',
            }
            items = self._fetch_all_items(params)
            if items is None:
                return [], False

            tracks = [JellyfinTrack(item, self) for item in items]

            # Cache the result
            self._track_cache[album_id] = tracks

            return tracks, True

        except Exception as e:
            logger.error(f"Error getting tracks for album {album_id}: {e}")
            return [], False
    
    def get_artist_by_id(self, artist_id: str) -> Optional[JellyfinArtist]:
        """Get a specific artist by ID"""
        from core.library_scope import native_jellyfin_artist_id
        artist_id = native_jellyfin_artist_id(artist_id)
        # Check cache first
        if artist_id in self._artist_cache:
            return self._artist_cache[artist_id]
            
        if not self.ensure_connection():
            return None
            
        try:
            response = self._make_request(f'/Users/{self.user_id}/Items/{artist_id}')
            if response:
                artist = JellyfinArtist(response, self)
                # Cache for future use
                self._artist_cache[artist_id] = artist
                return artist
            return None
            
        except Exception as e:
            logger.error(f"Error getting artist {artist_id}: {e}")
            return None
    
    def get_album_by_id(self, album_id: str) -> Optional[JellyfinAlbum]:
        """Get a specific album by ID"""
        # Check if we can find this album in any artist's cache
        for artist_albums in self._album_cache.values():
            for album in artist_albums:
                if album.ratingKey == album_id:
                    return album
                    
        if not self.ensure_connection():
            return None
            
        try:
            response = self._make_request(f'/Users/{self.user_id}/Items/{album_id}')
            if response:
                return JellyfinAlbum(response, self)
            return None
            
        except Exception as e:
            logger.error(f"Error getting album {album_id}: {e}")
            return None
    
    def get_recently_added_albums(self, max_results: int = 400) -> List[JellyfinAlbum]:
        """Get recently added albums - used for incremental updates"""
        if not self.ensure_connection() or not self.music_library_id:
            return []
        
        try:
            params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'MusicAlbum',
                'Recursive': True,
                'SortBy': 'DateCreated',
                'SortOrder': 'Descending',
                'Limit': max_results
            }
            
            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response:
                return []
            
            albums = []
            for item in response.get('Items', []):
                albums.append(JellyfinAlbum(item, self))
            
            logger.info(f"Retrieved {len(albums)} recently added albums from Jellyfin")
            return albums
            
        except Exception as e:
            logger.error(f"Error getting recently added albums: {e}")
            return []
    
    def get_recently_updated_albums(self, max_results: int = 400) -> List[JellyfinAlbum]:
        """Get recently updated albums - used for incremental updates"""
        if not self.ensure_connection() or not self.music_library_id:
            return []
        
        try:
            params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'MusicAlbum', 
                'Recursive': True,
                # DateLastMediaAdded is no sort jellyfin knows
                'SortBy': 'DateLastContentAdded',
                'SortOrder': 'Descending',
                'Limit': max_results
            }
            
            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response:
                return []
            
            albums = []
            for item in response.get('Items', []):
                albums.append(JellyfinAlbum(item, self))
            
            logger.info(f"Retrieved {len(albums)} recently updated albums from Jellyfin")
            return albums
            
        except Exception as e:
            logger.error(f"Error getting recently updated albums: {e}")
            return []
    
    def get_recently_added_tracks(self, max_results: int = 5000) -> List[JellyfinTrack]:
        """Get recently added tracks directly - much faster for incremental updates"""
        if not self.ensure_connection() or not self.music_library_id:
            return []
        
        try:
            params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'Audio',
                'Recursive': True,
                'SortBy': 'DateCreated',
                'SortOrder': 'Descending',
                'Fields': 'AlbumId,ArtistItems,Path,MediaSources',
                'Limit': max_results
            }
            
            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response:
                return []
            
            tracks = []
            for item in response.get('Items', []):
                tracks.append(JellyfinTrack(item, self))
            
            logger.info(f"Retrieved {len(tracks)} recently added tracks from Jellyfin")
            return tracks
            
        except Exception as e:
            logger.error(f"Error getting recently added tracks: {e}")
            return []
    
    # what a song needs so the library can recognise it
    _SONG_FIELDS = 'AlbumId,ArtistItems,Path,MediaSources'
    # one page of the ids-only song listing
    _ID_PAGE_SIZE = 2000

    def get_track_ids_saved_since(self, since: Optional[datetime] = None, *,
                                  on_page=None) -> Optional[List[str]]:
        """the ids of the songs jellyfin saved after ``since`` (utc), of every
        song in the library without one. None when it gave no whole answer.

        jellyfin makes a song's id from the path of its file. a file that was
        renamed or moved comes back as a new item with a new id, and it keeps
        the date it was added on, so the recently added list never shows it.
        the date it was last saved does. there is a filter for that date but
        no sort: SortBy=DateLastSaved isn't one jellyfin knows, the "recently
        updated" list this replaces was the library in no useful order.

        asked as MinDateLastSavedForUser, which is the same date. up to 10.10
        jellyfin compares MinDateLastSaved with a value it never fills in:
        10.8 answers no songs at all, 10.9 and 10.10 answer HTTP 500.

        only ids come back, so asking for a whole library stays cheap; the
        caller fetches the ones it doesn't know. ``on_page(count)`` runs after
        every page and ends the listing when it answers False."""
        if not self.ensure_connection() or not self.music_library_id:
            return None
        params = {
            'ParentId': self.music_library_id,
            'IncludeItemTypes': 'Audio',
            'Recursive': True,
            'Fields': '',
            'EnableImages': False,
            'EnableUserData': False,
            'EnableTotalRecordCount': False,
            'SortBy': 'SortName',
            'SortOrder': 'Ascending',
            'Limit': self._ID_PAGE_SIZE,
        }
        asked = None
        if since is not None:
            asked = since.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            params['MinDateLastSaved' if self._is_emby_id(self.music_library_id)
                   else 'MinDateLastSavedForUser'] = asked
        ids: List[str] = []
        while True:
            response = self._make_request(f'/Users/{self.user_id}/Items', {**params, 'StartIndex': len(ids)})
            if response is None:
                return None
            page = response.get('Items') or []
            ids.extend(str(item.get('Id') or '') for item in page)
            if on_page is not None and on_page(len(ids)) is False:
                return None
            if len(page) < self._ID_PAGE_SIZE:
                break
        found = [i for i in dict.fromkeys(ids) if i]
        logger.info("Jellyfin has %d songs%s", len(found), f" saved since {asked}" if asked else "")
        return found

    def get_tracks_by_ids(self, ids, *, on_page=None) -> Optional[List[JellyfinTrack]]:
        """the songs behind these ids. None when jellyfin gave no answer."""
        wanted = [i for i in dict.fromkeys(str(i or '') for i in ids) if i]
        tracks: List[JellyfinTrack] = []
        for start in range(0, len(wanted), 100):
            response = self._make_request('/Items', {
                'Ids': ','.join(wanted[start:start + 100]),
                'UserId': self.user_id,
                'Fields': self._SONG_FIELDS,
            })
            if response is None:
                return None
            tracks.extend(JellyfinTrack(item, self) for item in response.get('Items') or [])
            if on_page is not None and on_page(len(tracks)) is False:
                return None
        return tracks

    def find_song_files(self, title: str, limit: int = 200) -> Optional[List[JellyfinTrack]]:
        """the songs whose name holds this title, with the file each one is.
        None when jellyfin gave no answer."""
        if not str(title or '').strip() or not self.ensure_connection() or not self.music_library_id:
            return None
        response = self._make_request(f'/Users/{self.user_id}/Items', {
            'ParentId': self.music_library_id,
            'IncludeItemTypes': 'Audio',
            'Recursive': True,
            'SearchTerm': str(title).strip(),
            'Fields': self._SONG_FIELDS,
            'Limit': limit,
        })
        if response is None:
            return None
        return [JellyfinTrack(item, self) for item in response.get('Items') or []]
    
    def get_library_stats(self) -> Dict[str, int]:
        """Get library statistics - matches Plex interface"""
        if not self.ensure_connection() or not self.music_library_id:
            return {}
        
        try:
            stats = {}
            
            # Get artist count
            artists_params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'MusicArtist',
                'Recursive': True
            }
            artists_response = self._make_request(f'/Users/{self.user_id}/Items', artists_params)
            stats['artists'] = artists_response.get('TotalRecordCount', 0) if artists_response else 0
            
            # Get album count  
            albums_params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'MusicAlbum',
                'Recursive': True
            }
            albums_response = self._make_request(f'/Users/{self.user_id}/Items', albums_params)
            stats['albums'] = albums_response.get('TotalRecordCount', 0) if albums_response else 0
            
            # Get track count
            tracks_params = {
                'ParentId': self.music_library_id,
                'IncludeItemTypes': 'Audio',
                'Recursive': True
            }
            tracks_response = self._make_request(f'/Users/{self.user_id}/Items', tracks_params)
            stats['tracks'] = tracks_response.get('TotalRecordCount', 0) if tracks_response else 0
            
            return stats
            
        except Exception as e:
            logger.error(f"Error getting library stats: {e}")
            return {}
    
    def get_play_history(self, limit=500):
        """Fetch recently played tracks for the active user.

        Returns list of dicts with: track_title, artist, album, played_at,
        duration_ms, track_id.
        """
        if not self.ensure_connection() or not self.user_id:
            return []

        try:
            params = {
                'UserId': self.user_id,
                'IncludeItemTypes': 'Audio',
                'SortBy': 'DatePlayed',
                'SortOrder': 'Descending',
                'Fields': 'UserData,MediaSources',
                'Recursive': True,
                'IsPlayed': True,
                'Limit': limit,
            }
            if self.music_library_id:
                params['ParentId'] = self.music_library_id

            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response or 'Items' not in response:
                return []

            results = []
            for item in response['Items']:
                user_data = item.get('UserData', {})
                played_at = user_data.get('LastPlayedDate')
                if not played_at:
                    continue
                results.append({**self._played_song(item), 'played_at': played_at})
            logger.info(f"Retrieved {len(results)} play history entries from Jellyfin")
            return results
        except Exception as e:
            logger.error(f"Error getting Jellyfin play history: {e}")
            return []

    def playback_reporting(self, sql: str) -> Optional[List[list]]:
        """the rows the playback reporting plugin answers this select with.
        None when there was no answer; raises NotInstalled without the plugin."""
        from core.listening_import.jellyfin_reporting import NotInstalled
        if not self.ensure_connection() or not self.base_url or not self.api_key:
            return None
        try:
            answer = requests.post(
                f"{self.base_url}/user_usage_stats/submit_custom_query",
                json={'CustomQueryString': sql, 'ReplaceUserId': False}, timeout=60,
                headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()})
            if answer.status_code in (401, 403, 404, 405):
                raise NotInstalled(f"HTTP {answer.status_code}")
            answer.raise_for_status()
            body = answer.json()
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.warning(f"Playback Reporting gave no answer: {e}")
            return None
        if not isinstance(body, dict) or not isinstance(body.get('results'), list) \
                or str(body.get('message') or '').startswith('Error'):
            logger.warning(f"Playback Reporting could not answer: {str(body)[:200]}")
            return None
        return body['results']

    def songs_played(self, ids) -> Optional[Dict[str, Dict[str, Any]]]:
        """{id: the song, worded like get_play_history} for these ids. one
        that's gone isn't in it. None when jellyfin gave no answer."""
        wanted, songs = [i for i in dict.fromkeys(str(i or '') for i in ids) if i], {}
        for start in range(0, len(wanted), 100):
            answer = self._make_request('/Items', {
                'Ids': ','.join(wanted[start:start + 100]), 'UserId': self.user_id})
            if answer is None:
                return None
            for item in answer.get('Items') or []:
                songs[str(item.get('Id', '')).replace('-', '').lower()] = self._played_song(item)
        return songs

    @staticmethod
    def _played_song(item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            'track_title': item.get('Name', ''),
            'artist': item.get('AlbumArtist', '') or (item.get('Artists', [''])[0] if item.get('Artists') else ''),
            'album': item.get('Album', ''),
            'duration_ms': (item.get('RunTimeTicks') or 0) // 10000,
            'track_id': item.get('Id', ''),
        }

    def get_track_play_counts(self):
        """Get PlayCount for all played audio items.

        Returns dict of {item_id: play_count}.
        """
        if not self.ensure_connection() or not self.user_id:
            return {}

        try:
            params = {
                'UserId': self.user_id,
                'IncludeItemTypes': 'Audio',
                'Fields': 'UserData',
                'Recursive': True,
                'IsPlayed': True,
                'Limit': 10000,
            }
            if self.music_library_id:
                params['ParentId'] = self.music_library_id

            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response or 'Items' not in response:
                return {}

            counts = {}
            for item in response['Items']:
                user_data = item.get('UserData', {})
                play_count = user_data.get('PlayCount', 0)
                if play_count > 0:
                    counts[item.get('Id', '')] = play_count
            logger.info(f"Retrieved play counts for {len(counts)} tracks from Jellyfin")
            return counts
        except Exception as e:
            logger.error(f"Error getting Jellyfin track play counts: {e}")
            return {}

    def get_curation_signals(self):
        """What every user on this server deliberately CHOSE about each track.

        Returns ``{username: [{path, favorite, rating, in_playlist}, ...]}``.

        Jellyfin's ``UserData`` is per-user, but an admin API key can read any
        user's, so one credential covers the whole server — no per-user
        passwords needed (unlike Subsonic). We ask each user for their
        favourites and their rated items separately rather than walking the
        whole library per user: on a big library that would be N full scans.

        Paths are returned raw; the caller normalises them. A user whose query
        fails is OMITTED rather than recorded as empty — an empty list means
        "they like nothing", which would withdraw protection from their
        tracks, and a transient error must never do that.
        """
        if not self.ensure_connection():
            return {}

        try:
            users = self.get_available_users()
        except Exception as e:
            logger.error(f"Jellyfin curation: could not enumerate users: {e}")
            return {}

        signals = {}
        for user in users or []:
            user_id = user.get('id')
            name = user.get('name') or user_id
            if not user_id:
                continue
            # ONE pass per user. Jellyfin has no "has a rating" filter, so
            # ratings can only be found by looking at items — and asking twice
            # (IsFavorite true, then false) scanned the whole library in two
            # halves while depending on IsFavorite=False being a supported
            # filter value. One unfiltered pass covers both, at the same cost.
            query = {
                'IncludeItemTypes': 'Audio',
                'Fields': 'UserData,Path',
                'Recursive': True,
                'Limit': 10000,
            }
            if self.music_library_id:
                query['ParentId'] = self.music_library_id
            try:
                response = self._make_request(f'/Users/{user_id}/Items', query)
            except Exception as e:
                logger.warning(f"Jellyfin curation: query failed for {name}: {e}")
                continue
            if not response or 'Items' not in response:
                continue

            per_track = {}
            for item in response['Items']:
                path = item.get('Path') or ''
                if not path:
                    continue
                user_data = item.get('UserData') or {}
                favorite = bool(user_data.get('IsFavorite'))
                rating = user_data.get('Rating')
                if not favorite and rating in (None, ''):
                    continue  # neither chosen nor rated — nothing to record
                entry = per_track.setdefault(
                    path, {'path': path, 'favorite': False,
                           'rating': None, 'in_playlist': False})
                entry['favorite'] = entry['favorite'] or favorite
                if rating not in (None, ''):
                    # Passed through UNSCALED on purpose. Plex is definitively
                    # 0-10 and is halved to the 0-5 the decision core uses;
                    # Jellyfin's UserData.Rating scale is not something we can
                    # confirm without a live server, so it is left alone.
                    #
                    # That choice is deliberate rather than lazy: if Jellyfin
                    # turns out to be 0-10, an unscaled value clears the
                    # threshold too easily and we KEEP tracks we might not have
                    # needed to — the safe direction. Halving on a wrong guess
                    # would do the opposite and delete something a user rated
                    # highly. Worth confirming against a real server, but the
                    # error here only ever costs disk space.
                    entry['rating'] = rating
            signals[str(name)] = list(per_track.values())
        logger.info(f"Jellyfin curation: signals for {len(signals)} user(s)")
        return signals

    def clear_cache(self):
        """Clear all caches to force fresh data on next request"""
        self._users_cache = None
        self._album_cache.clear()
        self._track_cache.clear()
        self._artist_cache.clear()
        self._all_albums_cache = None
        self._all_tracks_cache = None
        self._cache_populated = False
        logger.info("Jellyfin client cache cleared")
    
    def get_cache_stats(self) -> Dict[str, int]:
        """Get statistics about cached data for performance monitoring"""
        stats = {
            'cached_artists': len(self._artist_cache),
            'cached_artist_albums': len(self._album_cache),
            'cached_album_tracks': len(self._track_cache),
            'cache_populated': self._cache_populated
        }
        
        if self._all_albums_cache:
            stats['bulk_albums_cached'] = len(self._all_albums_cache)
        if self._all_tracks_cache:
            stats['bulk_tracks_cached'] = len(self._all_tracks_cache)
            
        return stats
    
    def get_all_playlists(self) -> List[PlaylistInfo]:
        """Get all playlists from Jellyfin server"""
        return self._read_playlists() or []

    def _read_playlists(self) -> Optional[List[PlaylistInfo]]:
        """every playlist on the server, None when it gave no answer"""
        if not self.ensure_connection():
            return None

        try:
            params = {
                'IncludeItemTypes': 'Playlist',
                'Recursive': True,
                'Fields': 'Path',
            }
            
            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if response is None:
                return None

            playlists = []
            for item in response.get('Items', []):
                playlist_info = PlaylistInfo(
                    id=item.get('Id', ''),
                    title=item.get('Name', 'Unknown Playlist'),
                    description=item.get('Overview'),
                    duration=item.get('RunTimeTicks', 0) // 10000,
                    leaf_count=item.get('ChildCount', 0),
                    tracks=[],  # Will be populated when needed
                    readonly=self._made_from_a_file(item),
                )
                playlists.append(playlist_info)
            
            logger.info(f"Retrieved {len(playlists)} playlists from Jellyfin")
            return playlists
            
        except Exception as e:
            logger.error(f"Error getting playlists from Jellyfin: {e}")
            return None
    
    @staticmethod
    def _made_from_a_file(item: Dict[str, Any]) -> bool:
        """jellyfin shows every .m3u and .pls in a music folder as a playlist,
        soulsync's own exports too. such a one belongs to nobody: 10.9 and up
        let no one write it, the next scan reads the file again, and deleting
        it deletes the file."""
        return str(item.get('Path') or '').lower().endswith(('.m3u', '.m3u8', '.pls', '.wpl', '.zpl'))

    def get_playlist_by_name(self, name: str) -> Optional[PlaylistInfo]:
        """the playlist with this name, one made from a file aside"""
        return self._with_name(name, self.get_all_playlists())

    @staticmethod
    def _with_name(name: str, playlists: List[PlaylistInfo]) -> Optional[PlaylistInfo]:
        return next((p for p in playlists if p.title.lower() == name.lower() and not p.readonly), None)

    def get_playlists_by_name(self, name: str) -> List[PlaylistInfo]:
        """every playlist with this name, any casing, those made from a file
        aside. jellyfin allows several with one name, and a sync that only ever
        saw the first left the others stale beside it (#2098)."""
        wanted = str(name or '').strip().lower()
        return [p for p in self.get_all_playlists()
                if str(p.title or '').strip().lower() == wanted and not p.readonly]

    def get_playlist_by_id(self, playlist_id) -> Optional[PlaylistInfo]:
        """one playlist by its server id, None when the server no longer has
        it. what lets a mirror follow its own playlist instead of whichever
        one has its name today (#2098). one made from a file is None too: a
        mirror linked to it by name could never write it. never raises."""
        if not playlist_id or not self.ensure_connection():
            return None
        try:
            item = self._make_request(f'/Users/{self.user_id}/Items/{playlist_id}')
        except Exception as e:  # noqa: BLE001 - an unreadable id is an unusable one
            logger.debug(f"Jellyfin playlist {playlist_id} could not be read: {e}")
            return None
        if not isinstance(item, dict) or not item.get('Id') or item.get('Type') != 'Playlist':
            return None
        if self._made_from_a_file(item):
            return None
        return PlaylistInfo(
            id=str(item.get('Id')),
            title=item.get('Name', 'Unknown Playlist'),
            description=item.get('Overview'),
            duration=(item.get('RunTimeTicks') or 0) // 10000,
            leaf_count=item.get('ChildCount', 0),
            tracks=[],
        )

    def _target_playlist(self, playlist_name: str, playlist_id=None) -> Optional[PlaylistInfo]:
        """the playlist a write goes to: the one with this id while the server
        still has it (a rename there is followed), else the one with the name.
        raises when jellyfin can't say which playlists it has: read as "there
        is none", a second one with the name was made beside the first"""
        if playlist_id:
            followed = self.get_playlist_by_id(playlist_id)
            if followed is not None:
                return followed
            logger.info(f"Jellyfin playlist id {playlist_id} for '{playlist_name}' is gone, "
                        f"looking it up by name")
        playlists = self._read_playlists()
        if playlists is None:
            self._refuse_write(playlist_name, "jellyfin doesn't say which playlists it has")
            raise LookupError("jellyfin gave no list of its playlists")
        return self._with_name(playlist_name, playlists)

    def _playlist_entries(self, playlist_id) -> Optional[list]:
        """[(track id, entry id)] in playlist order, None when it can't be read"""
        resp = self._make_request(f'/Playlists/{playlist_id}/Items', {'UserId': self.user_id})
        if resp is None:
            return None
        return [(str(item.get('Id') or ''), str(item.get('PlaylistItemId') or ''))
                for item in resp.get('Items', []) if item.get('Id')]

    def _valid_track_ids(self, tracks) -> List[str]:
        ids = []
        for track in tracks or []:
            if isinstance(track, dict):
                tid = track.get('Id') or track.get('id')
            else:
                tid = getattr(track, 'ratingKey', None) or getattr(track, 'id', None)
            tid = str(tid or '').strip()
            if tid and self._is_valid_guid(tid):
                ids.append(tid)
        return ids

    # what a write says when it left the playlist as it was on purpose. it is
    # truthy: compare with ``is True``
    KEPT = 'kept'
    # the pauses before each go at something the server has to take
    _TRY_AGAIN = (0, 1, 4)
    # why the last playlist write kept the playlist as it was, None when it didn't
    last_playlist_write_refusal: Optional[str] = None

    def _refuse_write(self, playlist_name: str, reason: str) -> str:
        """a write that kept the playlist as it was. the reason is what the
        sync shows instead of a bare "write failed" (#2334)"""
        self.last_playlist_write_refusal = reason
        logger.error(f"Jellyfin playlist '{playlist_name}' kept as it was: {reason}")
        return self.KEPT

    def _headers(self) -> Dict[str, str]:
        return {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}

    def _items_url(self, playlist_id) -> str:
        return f"{self.base_url}/Playlists/{playlist_id}/Items"

    def _post_entries(self, playlist_id, ids) -> Optional[int]:
        """add ids in batches of 100. None when all went in, else the http
        status of the batch the server refused, 0 when it didn't answer"""
        import requests
        ids = list(ids)
        for i in range(0, len(ids), 100):
            try:
                r = requests.post(self._items_url(playlist_id),
                                  params={'Ids': ','.join(ids[i:i + 100]), 'UserId': self.user_id},
                                  headers=self._headers(), timeout=30)
            except requests.exceptions.RequestException as e:
                logger.debug(f"Jellyfin gave no answer to an add: {e}")
                return 0
            if r.status_code not in (200, 204):
                return r.status_code
        return None

    def _delete_entries(self, playlist_id, entries) -> Optional[int]:
        """take these entries off, in batches of 100. None when done, else as
        ``_post_entries`` says it"""
        import requests
        entry_ids = list(dict.fromkeys(eid or tid for tid, eid in entries))
        for i in range(0, len(entry_ids), 100):
            try:
                r = requests.delete(self._items_url(playlist_id),
                                    params={'EntryIds': ','.join(entry_ids[i:i + 100])},
                                    headers=self._headers(), timeout=30)
            except requests.exceptions.RequestException as e:
                logger.debug(f"Jellyfin gave no answer to a remove: {e}")
                return 0
            if r.status_code not in (200, 204):
                return r.status_code
        return None

    @staticmethod
    def _said(status: Optional[int]) -> str:
        if not status:
            return "no answer"
        return {204: "it said yes and took none", 403: "HTTP 403, it belongs to another user"}.get(
            status, f"HTTP {status}")

    def _known_ids(self, ids) -> Optional[set]:
        """the ids jellyfin has an item for, None when it couldn't say"""
        known: set = set()
        wanted = list(dict.fromkeys(ids))
        for i in range(0, len(wanted), 100):
            resp = self._make_request('/Items', {'Ids': ','.join(wanted[i:i + 100]),
                                                 'UserId': self.user_id})
            if resp is None:
                return None
            known.update(str(item.get('Id') or '') for item in resp.get('Items', []))
        return known

    def is_gone(self, item_id) -> bool:
        """jellyfin says it has no such item. no answer doesn't say that"""
        return self._known_ids([str(item_id)]) == set()

    def _write_exactly(self, playlist_id, playlist_name: str, entries, desired):
        """make the playlist hold exactly ``desired``, in this order, and leave
        everything else about it alone. ``entries`` is what is on it now.
        True when it is done, KEPT when it was left as it was.

        jellyfin is asked first which of the tracks it knows: it answers 204
        to an add of an id it has no item for and drops it (#2235), and that
        is how stale ids once emptied a playlist (#2334).

        then no two versions take a write the same way (read off jellyfin's
        source and tried on real servers):

        - up to 10.11 a song that is on the playlist already is left out of an
          add, again with a 204. adding the whole list and taking the old
          entries out after lost every song that stayed;
        - 10.9 and 10.10 take nothing off a playlist for an api key (400), so
          there it is made again;
        - from 10.10 on an entry goes by the song's own id, so the old entry
          of a song can't come out without the new one (#2400).

        so as little as possible is touched, and what is on it afterwards is
        read back instead of believed."""
        desired = list(desired)
        known = self._known_ids(desired) if desired else set()
        if known is None:
            return self._refuse_write(playlist_name, "jellyfin couldn't be asked whether it knows these tracks")
        wanted = [tid for tid in desired if tid in known]
        total, missing = len(set(desired)), len(set(desired) - known)
        if total and (not wanted or (entries != [] and missing * 2 > total)):
            return self._refuse_write(
                playlist_name,
                f"jellyfin doesn't know {missing} of the {total} tracks under the ids "
                f"soulsync has for them, so it would have dropped most of the playlist. "
                f"{f'its {len(entries)} tracks were kept. ' if entries else ''}run a library scan on "
                f"jellyfin and then a database update in soulsync, then sync again")
        if entries is None:
            entries = self._playlist_entries(playlist_id)
        if entries is None:
            # it is there, jellyfin answers, and twice now not what is on it
            return self._make_again(playlist_id, playlist_name, wanted)
        # a playlist holds a song once up to 10.11
        right = (wanted, list(dict.fromkeys(wanted)))
        now = entries
        for _go in range(2):
            status, removing = self._change(playlist_id, now, wanted)
            if status is not None and removing and 400 <= status < 500 and not self._is_emby_id(playlist_id):
                return self._make_again(playlist_id, playlist_name, wanted, status)
            if status is not None:
                self._put_back(playlist_id, entries)
                return self._refuse_write(
                    playlist_name, f"jellyfin refused {'removing' if removing else 'adding'} tracks "
                                   f"({self._said(status)})")
            now = self._playlist_entries(playlist_id)
            if now is None or [tid for tid, _eid in now] in right:
                break
        on_it = {tid for tid, _eid in now or []}
        if now is not None and len(on_it & set(wanted)) * 2 < len(set(wanted)):
            self._put_back(playlist_id, entries)
            return self._refuse_write(
                playlist_name, "the tracks didn't land on the jellyfin playlist, so its old tracks were put back")
        if on_it - set(wanted):
            return self._refuse_write(
                playlist_name, f"{len(on_it - set(wanted))} of its tracks were taken off and jellyfin still has them on it")
        if now is not None and [tid for tid, _eid in now] not in right:
            logger.warning(f"Jellyfin playlist '{playlist_name}' has its tracks in another order than it was given")
        logger.info(f"Jellyfin playlist '{playlist_name}' now holds its {len(right[1])} tracks ({len(entries)} before)")
        return True

    def _change(self, playlist_id, entries, wanted) -> Tuple[Optional[int], bool]:
        """one go at making ``entries`` into ``wanted``: (the status the server
        refused with, None when it took everything; was that about removing).
        nothing comes off before new songs are seen on it: a server that says
        yes and takes none keeps its playlist"""
        have = [tid for tid, _eid in entries]
        stays = set(wanted)
        left = [tid for tid in have if tid in stays]
        if left == wanted[:len(left)]:
            # new songs at the end and old ones out, nothing else moves
            new, out = wanted[len(left):], [e for e in entries if e[0] not in stays]
            status = self._post_entries(playlist_id, new)
            if status is None and new and out:
                status = self._took(playlist_id, new)
            if status is not None:
                return status, False
            return self._delete_entries(playlist_id, out), True
        if self._is_emby_id(wanted[0]):
            # emby takes a song twice and gives every entry an id of its own:
            # the whole list goes in again and then the old entries come out
            status = self._post_entries(playlist_id, wanted)
            if status is None:
                status = self._took(playlist_id, wanted, {eid for _tid, eid in entries})
            if status is not None:
                return status, False
            return self._delete_entries(playlist_id, entries), True
        # another order: everything from the first difference on comes off and
        # goes in again. one song goes in first, to see that it takes any
        keep = self._same_start(have, wanted)
        first = next((tid for tid in wanted if tid not in have), wanted[keep])
        status = self._post_entries(playlist_id, [first])
        if status is not None:
            return status, False
        now = self._playlist_entries(playlist_id)
        if now is None or first not in {tid for tid, _eid in now}:
            return 0 if now is None else 204, False
        status = self._delete_entries(playlist_id, now[keep:])
        if status is not None:
            return status, True
        return self._post_entries(playlist_id, wanted[keep:]), False

    def _took(self, playlist_id, new, old_entries=frozenset()) -> Optional[int]:
        """None when most of the songs just added are on the playlist, 204 when
        the server said yes and they aren't, 0 when it can't be read"""
        now = self._playlist_entries(playlist_id)
        if now is None:
            return 0
        on_it = {tid for tid, eid in now if eid not in old_entries}
        return None if len(on_it & set(new)) * 2 >= len(set(new)) else 204

    @staticmethod
    def _is_emby_id(item_id) -> bool:
        """emby counts its items, a jellyfin id is 32 hex letters"""
        return str(item_id or '').isdigit() and len(str(item_id)) < 32

    @staticmethod
    def _same_start(have, wanted) -> int:
        """how many tracks from the start are right already. 0 when a song is
        on the playlist twice: a remove by the song's id would take the copy
        at the start too"""
        if len(set(have)) != len(have):
            return 0
        same = 0
        while same < min(len(have), len(wanted)) and have[same] == wanted[same]:
            same += 1
        return same

    def _put_back(self, playlist_id, entries) -> None:
        """the playlist as it was before a write that didn't take. what the
        write added comes out, and only when old tracks are gone is it cleared
        and filled again. tried more than once, because a server that is just
        coming back up refuses the first."""
        old, old_entries = [tid for tid, _eid in entries], {eid for _tid, eid in entries}
        for wait in self._TRY_AGAIN:
            time.sleep(wait)
            now = self._playlist_entries(playlist_id)
            if now is None:
                continue
            if [tid for tid, eid in now if eid in old_entries] == old:
                if self._delete_entries(playlist_id, [e for e in now if e[1] not in old_entries]) is None:
                    return
            elif self._delete_entries(playlist_id, now) is None and self._post_entries(playlist_id, old) is None:
                return
        logger.error(f"Jellyfin playlist {playlist_id} couldn't be put back to its {len(old)} old tracks")

    def _make_again(self, playlist_id, playlist_name: str, wanted, status: Optional[int] = None):
        """the same playlist, made again. for jellyfin 10.9 and 10.10: they
        take nothing off a playlist for an api key, and there is no other call
        that would. True or KEPT.

        jellyfin builds an id from the folder and the folder from the name, so
        made under its folder's name the playlist has the id it had, also when
        it was renamed since. its name, who sees it, its cover, its description
        and its heart are carried over. who may edit it isn't: jellyfin tells
        an api key only who sees it."""
        import requests
        item = self._make_request(f'/Users/{self.user_id}/Items/{playlist_id}')
        if not isinstance(item, dict) or not item.get('Id'):
            return self._refuse_write(playlist_name, "jellyfin couldn't be asked about the playlist")
        if self._made_from_a_file(item):
            return self._refuse_write(playlist_name, self._from_a_file(item))
        name = str(item.get('Name') or playlist_name)
        folder = re.split(r'[\\/]', str(item.get('Path') or '').rstrip('\\/'))[-1] or name
        if self._is_emby_id(playlist_id):
            folder = name                       # emby counts, the folder says nothing
        public, shared_with = self._who_sees(playlist_id)
        cover = self._own_cover(playlist_id)
        try:
            gone = requests.delete(f"{self.base_url}/Items/{playlist_id}", headers=self._headers(),
                                   timeout=30).status_code
        except requests.exceptions.RequestException as e:
            logger.debug(f"Jellyfin gave no answer to a delete: {e}")
            gone = 204 if self.is_gone(playlist_id) else 0       # it can be done all the same
        if gone not in (200, 204):
            # making one anyway is what left two playlists with one name (#2098)
            return self._refuse_write(
                playlist_name, "jellyfin lets soulsync neither take tracks off this playlist"
                               f"{f' ({self._said(status)})' if status is not None else ''}"
                               f" nor make it again ({self._said(gone)})")
        new_id, refused = None, None
        for wait in self._TRY_AGAIN:
            time.sleep(wait)
            new_id = new_id or self._make_empty_playlist(folder, is_public=public, shared_with=shared_with)
            if new_id:
                on_it = {tid for tid, _eid in self._playlist_entries(new_id) or []}
                refused = self._post_entries(new_id, [tid for tid in wanted if tid not in on_it])
                if refused is None:
                    break
        if not new_id or refused is not None:
            return self._refuse_write(
                playlist_name, "jellyfin took the playlist away to have it made again and then refused the "
                               f"new one ({self._said(refused)}). the next sync makes it")
        self._put_back_looks(new_id, {**item, 'Name': name}, cover)
        if new_id != str(playlist_id):
            logger.warning(f"Jellyfin playlist '{name}' has a new id: {new_id}, it was {playlist_id}")
        logger.info(f"Made Jellyfin playlist '{name}' again with {len(wanted)} tracks"
                    + (f": this jellyfin takes nothing off a playlist for an api key ({self._said(status)})"
                       if status is not None else ""))
        return True

    @staticmethod
    def _from_a_file(item: Dict[str, Any]) -> str:
        """why such a playlist is left alone"""
        name = re.split(r'[\\/]', str(item.get('Path') or ''))[-1]
        return f"jellyfin made this playlist from a file ({name}), so it can only be changed there"

    def _who_sees(self, playlist_id) -> Tuple[bool, List[str]]:
        """(everybody, else the others who do). jellyfin doesn't tell an api
        key about a playlist's shares, so every other user is asked for it.
        with one other user "everybody" can't be told from "shared with them",
        and then it is shared: nobody new may see it without being asked for."""
        import requests
        said = self._playlist_is_public(playlist_id)
        if said is not None:
            return said, []
        others = [str(u.get('Id')) for u in self._make_request('/Users') or []
                  if isinstance(u, dict) and u.get('Id') and str(u.get('Id')) != str(self.user_id)]
        see: List[str] = []
        for user in others[:100]:
            try:
                r = requests.get(f"{self.base_url}/Users/{user}/Items/{playlist_id}",
                                 headers=self._headers(), timeout=10)
                if r.status_code == 200:
                    see.append(user)
            except requests.exceptions.RequestException as e:
                logger.debug(f"Could not ask jellyfin who sees playlist {playlist_id}: {e}")
        if len(see) > 1 and len(see) == len(others):
            return True, []
        return False, see

    def _own_cover(self, playlist_id) -> Optional[Tuple[bytes, str]]:
        """the picture somebody gave the playlist. None when it has none, or
        only the collage jellyfin makes of its songs' covers and makes again by
        itself. that one lies in the playlist's folder under metadata/library,
        which is how jellyfin tells the two apart as well."""
        import requests
        pid = str(playlist_id).replace('-', '').lower()
        pictures = self._make_request(f'/Items/{playlist_id}/Images')
        paths = [str(i.get('Path') or '').replace('\\', '/').lower() for i in pictures or []
                 if isinstance(i, dict) and i.get('ImageType') == 'Primary']
        if not paths or f'/library/{pid[:2]}/{pid}/' in paths[0]:
            return None
        try:
            r = requests.get(f"{self.base_url}/Items/{playlist_id}/Images/Primary",
                             headers=self._headers(), timeout=20)
            if r.status_code == 200 and r.content:
                return r.content, r.headers.get('Content-Type') or 'image/jpeg'
        except requests.exceptions.RequestException as e:
            logger.debug(f"Could not read the cover of jellyfin playlist {playlist_id}: {e}")
        return None

    def _upload_image(self, item_id, content: bytes, content_type: Optional[str] = None,
                      image: str = 'Primary/0') -> None:
        """give an item a picture. jellyfin and emby take it as base64 text:
        sent as it is, every album and playlist cover was refused. raises when
        the server refuses."""
        import requests
        from base64 import b64encode
        from core.metadata.cover_art import sniff_image_mime
        said = (content_type or '').split(';')[0].strip()
        kind = sniff_image_mime(content) or (said if said.startswith('image/') else 'image/jpeg')
        r = requests.post(f"{self.base_url}/Items/{item_id}/Images/{image}",
                          headers={**self._headers(), 'Content-Type': kind},
                          data=b64encode(content), timeout=30)
        r.raise_for_status()

    def _put_back_looks(self, playlist_id, before: Dict[str, Any], cover) -> None:
        """name, cover, description and heart of a playlist that was made
        again. its tracks are on it, so what can't be put back is only logged"""
        import requests
        try:
            item = self._make_request(f'/Users/{self.user_id}/Items/{playlist_id}') or {}
            words = {k: before[k] for k in ('Name', 'Overview', 'Tags')
                     if before.get(k) and before[k] != item.get(k)}
            if item and words:
                requests.post(f"{self.base_url}/Items/{playlist_id}", json={**item, **words},
                              headers=self._headers(), timeout=30).raise_for_status()
            if (before.get('UserData') or {}).get('IsFavorite') and not (item.get('UserData') or {}).get('IsFavorite'):
                requests.post(f"{self.base_url}/Users/{self.user_id}/FavoriteItems/{playlist_id}",
                              headers=self._headers(), timeout=30).raise_for_status()
            if cover:
                self._upload_image(playlist_id, *cover)
        except Exception as e:  # noqa: BLE001 - the tracks are on it
            logger.warning(f"Could not put the looks of jellyfin playlist {playlist_id} back: {e}")

    def _replace_in_place(self, playlist_id, playlist_name: str, tracks):
        """make an existing playlist hold exactly these tracks, in this order.
        it keeps its id, so the mirror that syncs to it keeps finding it, and
        its cover and description stay (#2098). True when done, KEPT when the
        old tracks were kept on purpose (#2334)."""
        desired = self._valid_track_ids(tracks)
        if not desired:
            return self._refuse_write(playlist_name, "none of the matched tracks has a jellyfin id")
        entries = self._playlist_entries(playlist_id)
        if entries is not None and [tid for tid, _eid in entries] == desired:
            logger.info(f"Jellyfin playlist '{playlist_name}' already holds these {len(desired)} tracks")
            return True
        return self._write_exactly(playlist_id, playlist_name, entries, desired)

    def write_playlist(self, playlist_name: str, track_ids, *, playlist_id) -> Optional[str]:
        """the playlist holds exactly these tracks afterwards, none at all too.
        for the playlist editor: one click on one playlist, so no backup copy
        and no looking for another one with its name. answers the id it has
        now, None when it was left as it was."""
        self.last_playlist_write_refusal = None
        if not self.ensure_connection():
            return None
        try:
            item = self._make_request(f'/Users/{self.user_id}/Items/{playlist_id}')
            entries = self._playlist_entries(playlist_id)
            if not isinstance(item, dict) or entries is None:
                self._refuse_write(playlist_name, "the playlist can't be read on jellyfin")
                return None
            if self._made_from_a_file(item):
                self._refuse_write(playlist_name, self._from_a_file(item))
                return None
            wanted = [str(tid) for tid in track_ids if self._is_valid_guid(str(tid or ''))]
            if self._write_exactly(playlist_id, playlist_name, entries, wanted) is not True:
                return None
            now = self.get_playlist_by_id(playlist_id) or self.get_playlist_by_name(str(item.get('Name') or playlist_name))
            return str(now.id) if now else str(playlist_id)
        except Exception as e:
            logger.error(f"Error writing Jellyfin playlist '{playlist_name}': {e}")
            return None

    def delete_playlist(self, playlist_id: str) -> bool:
        """Delete a playlist by id. Same DELETE /Items/{id} call update_playlist
        has always made inline for its overwrite step."""
        if not self.ensure_connection():
            return False
        try:
            import requests
            url = f"{self.base_url}/Items/{playlist_id}"
            response = requests.delete(url, headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}, timeout=10)
            if response.status_code in [200, 204]:
                logger.info(f"Deleted Jellyfin playlist {playlist_id}")
                return True
            logger.warning(f"Could not delete Jellyfin playlist {playlist_id} (status: {response.status_code})")
            return False
        except Exception as e:
            logger.error(f"Error deleting Jellyfin playlist {playlist_id}: {e}")
            return False

    def create_playlist(self, name: str, tracks, *, is_public: bool = False) -> bool:
        """Create a new playlist with given tracks. private unless asked (#2148)."""
        if not self.ensure_connection():
            return False
        
        try:
            track_ids = self._valid_track_ids(tracks)
            if len(track_ids) < len(tracks):
                logger.warning(f"Found {len(tracks) - len(track_ids)} tracks with invalid/empty IDs - these will be skipped")

            if not track_ids:
                logger.warning(f"No valid tracks provided for playlist '{name}'")
                return False

            logger.info(f"Creating Jellyfin/Emby playlist '{name}' with {len(track_ids)} valid track IDs")

            # create it empty, then add the tracks in batches
            return self._create_large_playlist(name, track_ids, is_public=is_public)

        except Exception as e:
            logger.error(f"Error creating Jellyfin playlist '{name}': {e}")
            return False

    def _is_valid_guid(self, guid: str) -> bool:
        """Validate that a string is a properly formatted item ID for Emby/Jellyfin.
        Jellyfin uses 32-char hex GUIDs, Emby uses integer IDs — both are valid."""
        if not guid or not isinstance(guid, str):
            return False

        guid = guid.strip()
        if not guid:
            return False

        # Emby uses integer IDs (e.g. "12345") — accept any numeric string
        if guid.isdigit():
            return True

        # Jellyfin uses GUIDs (32 hex chars, optionally with hyphens for 36 total)
        guid_no_hyphens = guid.replace('-', '')
        if len(guid_no_hyphens) != 32:
            return False

        try:
            int(guid_no_hyphens, 16)
            return True
        except ValueError:
            return False

    def _make_empty_playlist(self, name: str, *, is_public: bool = False, shared_with=()) -> Optional[str]:
        """a playlist without tracks, its id, or None when the server made none"""
        import requests
        body = playlist_create_body(name, self.user_id, is_public=is_public, shared_with=shared_with)
        try:
            response = requests.post(f"{self.base_url}/Playlists", json=body,
                                     headers={**self._headers(), 'Content-Type': 'application/json'}, timeout=30)
            if response.status_code >= 400:
                logger.error(f"Failed to create empty playlist: HTTP {response.status_code}")
                logger.error(f"Response body: {response.text}")
            response.raise_for_status()
            playlist_id = (response.json() or {}).get('Id')
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.error(f"Failed to create empty Jellyfin playlist '{name}': {e}")
            return None
        if not playlist_id:
            logger.error(f"Failed to create empty Jellyfin playlist '{name}'")
            return None
        logger.info(f"Created empty Jellyfin playlist '{name}' (ID: {playlist_id})")
        return str(playlist_id)

    def _create_large_playlist(self, name: str, track_ids: List[str], *, is_public: bool = False) -> bool:
        """Create a large playlist by first creating empty playlist, then adding tracks in batches"""
        try:
            import requests

            # Step 1: Create empty playlist
            playlist_id = self._make_empty_playlist(name, is_public=is_public)
            if not playlist_id:
                return False

            # Step 2: Add tracks in batches of 100
            batch_size = 100
            total_batches = (len(track_ids) + batch_size - 1) // batch_size
            failed_batches = 0

            for i in range(0, len(track_ids), batch_size):
                batch = track_ids[i:i + batch_size]
                batch_num = (i // batch_size) + 1

                logger.info(f"Adding batch {batch_num}/{total_batches} ({len(batch)} tracks) to playlist '{name}'")

                # Add tracks to playlist using POST to /Playlists/{id}/Items
                # IMPORTANT: Filter out any invalid/empty IDs to prevent GUID parse errors in Emby
                valid_batch = [track_id for track_id in batch if track_id and self._is_valid_guid(track_id)]

                if not valid_batch:
                    logger.warning(f"Batch {batch_num} has no valid track IDs, skipping")
                    continue

                add_url = f"{self.base_url}/Playlists/{playlist_id}/Items"

                # Use URL query parameters (required by Jellyfin/Emby API)
                # The Ids parameter must be comma-separated GUIDs
                add_params = {
                    'Ids': ','.join(valid_batch),
                    'UserId': self.user_id
                }

                add_response = requests.post(add_url, params=add_params, headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}, timeout=30)

                if add_response.status_code not in [200, 204]:
                    logger.error(f"Failed to add batch {batch_num} to playlist '{name}': HTTP {add_response.status_code}")
                    logger.error(f"  Response body: {add_response.text}")
                    logger.error(f"  Track IDs in batch (first 5): {valid_batch[:5]}")
                    logger.error(f"  Request URL: {add_url}")
                    logger.error(f"  Request params: Ids={add_params['Ids'][:200]}... (truncated)")
                    # the other batches still go in, but this is not a
                    # success: it used to return True with a batch missing,
                    # so the sync counted every track as placed (#2235)
                    failed_batches += 1

            if failed_batches:
                logger.error(f"Jellyfin playlist '{name}': {failed_batches} of {total_batches} "
                             f"batch(es) were refused, the playlist is short")
                return False
            logger.info(f"Created large Jellyfin playlist '{name}' with {len(track_ids)} tracks in {total_batches} batches")
            return True
            
        except Exception as e:
            logger.error(f"Error creating large Jellyfin playlist '{name}': {e}")
            return False
    
    def copy_playlist(self, source_name: str, target_name: str) -> bool:
        """Copy a playlist to create a backup, over the last one"""
        if not self.ensure_connection():
            return False
        try:
            source = self.get_playlist_by_name(source_name)
            if not source:
                logger.error(f"Source playlist '{source_name}' not found")
                return False
            ids = self.get_playlist_track_ids(source.id)
            if not ids:
                logger.warning(f"Source playlist '{source_name}' has no tracks to copy")
                return False
            target = self.get_playlist_by_name(target_name)
            tracks = [{'Id': tid} for tid in ids]
            done = (self._replace_in_place(target.id, target_name, tracks) is True if target
                    else self.create_playlist(target_name, tracks))
            if done:
                logger.info(f"Backed up playlist '{source_name}' as '{target_name}' ({len(ids)} tracks)")
            else:
                logger.error(f"Failed to create backup playlist '{target_name}'")
            return bool(done)
        except Exception as e:
            logger.error(f"Error copying playlist '{source_name}' to '{target_name}': {e}")
            return False

    def get_playlist_tracks(self, playlist_id: str) -> List:
        """the playlist's tracks, in the order they are played. asked as
        "everything below this item" they came back by name, and the editor
        and the backup copy wrote that order over the playlist's own"""
        if not self.ensure_connection():
            return []

        try:
            tracks = []
            start_index = 0
            limit = 1000

            while True:
                params = {
                    'UserId': self.user_id,
                    'Fields': 'AlbumId,ArtistItems,Path,MediaSources',
                    'StartIndex': start_index,
                    'Limit': limit,
                }

                response = self._make_request(f'/Playlists/{playlist_id}/Items', params)
                if not response:
                    break

                batch = response.get('Items', [])
                for item in batch:
                    # a playlist can hold videos too
                    if item.get('Type', 'Audio') == 'Audio':
                        tracks.append(JellyfinTrack(item, self))

                if len(batch) < limit:
                    break  # Last page
                start_index += limit

            logger.debug(f"Retrieved {len(tracks)} tracks from playlist {playlist_id}")
            return tracks

        except Exception as e:
            logger.error(f"Error getting tracks for playlist {playlist_id}: {e}")
            return []

    def set_playlist_image(self, playlist_name: str, image_url: str, local_path: Optional[str] = None) -> bool:
        """Set the poster image for a playlist, from a URL or, for a cover
        SoulSync holds itself, from its file."""
        if not self.ensure_connection() or not (image_url or local_path):
            return False
        try:
            playlist = self.get_playlist_by_name(playlist_name)
            if not playlist or not playlist.id:
                return False
            said = None
            if local_path and os.path.isfile(local_path):
                with open(local_path, 'rb') as f:
                    content = f.read()
            else:
                import requests as _req
                img_resp = _req.get(image_url, timeout=15)
                if not (img_resp.ok and img_resp.content):
                    logger.debug(f"Could not fetch the cover of playlist '{playlist_name}'")
                    return False
                content, said = img_resp.content, img_resp.headers.get('Content-Type')
            self._upload_image(playlist.id, content, said)
            logger.info(f"Set playlist poster for '{playlist_name}'")
            return True
        except Exception as e:
            logger.warning(f"Could not set playlist poster for '{playlist_name}': {e}")
        return False

    def append_to_playlist(self, playlist_name: str, tracks, *, playlist_id=None) -> bool:
        """Append tracks to an existing playlist (creates it if missing).

        Differs from `update_playlist`: never deletes existing tracks,
        never recreates the playlist, no backup. Used by sync mode
        'append' so user-added tracks on the server playlist survive
        re-syncing the source. Dedupe-by-Id ensures we don't re-add
        tracks the playlist already contains."""
        self.last_playlist_write_refusal = None
        if not self.ensure_connection():
            return False

        try:
            existing_playlist = self._target_playlist(playlist_name, playlist_id)
            if not existing_playlist:
                logger.info(
                    f"Jellyfin append: playlist '{playlist_name}' doesn't exist yet — "
                    f"creating with {len(tracks)} tracks"
                )
                return self.create_playlist(playlist_name, tracks)

            # what is on it now, by jellyfin's own item ids (#823 round 2: read
            # off the wrong field this was always empty, and every sync added
            # the whole matched list again)
            entries = self._playlist_entries(existing_playlist.id)
            if entries is None:
                self._refuse_write(playlist_name, "the playlist can't be read on jellyfin")
                return False
            from core.sync.playlist_edit import plan_playlist_append
            new_track_ids = plan_playlist_append({tid for tid, _eid in entries}, self._valid_track_ids(tracks))
            if not new_track_ids:
                logger.info(
                    f"Jellyfin append: no new tracks to add to '{playlist_name}' "
                    f"(all matched tracks already present)"
                )
                return True
            status = self._post_entries(existing_playlist.id, new_track_ids)
            if status is not None:
                self._refuse_write(playlist_name, f"jellyfin refused adding tracks ({self._said(status)})")
                return False
            logger.info(
                f"Jellyfin append: added {len(new_track_ids)} new tracks to '{playlist_name}' "
                f"(skipped {len(tracks) - len(new_track_ids)} already present or invalid)"
            )
            return True
        except Exception as e:
            logger.error(f"Error appending to Jellyfin playlist '{playlist_name}': {e}")
            return False

    def reconcile_playlist(self, playlist_name: str, tracks, *, playlist_id=None) -> bool:
        """In-place reconcile (#792): add missing + remove gone on the existing
        playlist (POST/DELETE /Playlists/{id}/Items) so its poster, name, and Id
        survive — no delete/recreate. Removal needs each entry's PlaylistItemId,
        which we fetch from /Playlists/{id}/Items. Creates the playlist if
        missing. Returns False so the caller can fall back to replace."""
        self.last_playlist_write_refusal = None
        if not self.ensure_connection():
            return False
        try:
            from core.sync.playlist_edit import plan_playlist_reconcile
            existing = self._target_playlist(playlist_name, playlist_id)
            if not existing:
                logger.info(f"Jellyfin reconcile: '{playlist_name}' doesn't exist — creating")
                return self.create_playlist(playlist_name, tracks)

            playlist_id = existing.id
            entries = self._playlist_entries(playlist_id)
            if entries is None:
                # read as empty it would have been given every track again
                self._refuse_write(playlist_name, "the playlist can't be read on jellyfin")
                return False
            current_ids = [tid for tid, _ in entries]
            desired_ids = self._valid_track_ids(tracks)
            plan = plan_playlist_reconcile(current_ids, desired_ids)
            if not desired_ids and entries:
                # removing everything because nothing resolved is how a
                # playlist ends at 0 (#2334)
                self._refuse_write(playlist_name, "none of the matched tracks has a jellyfin id")
                return False
            gone = set(plan['remove'])
            holds = [tid for tid in current_ids if tid not in gone] + list(plan['add'])
            if holds != current_ids and self._write_exactly(
                    playlist_id, playlist_name, entries, holds) is not True:
                return False

            logger.info(
                f"Jellyfin reconcile '{playlist_name}': +{len(plan['add'])} / "
                f"-{len(plan['remove'])} (playlist preserved)"
            )
            return True
        except Exception as e:
            logger.error(f"Error reconciling Jellyfin playlist '{playlist_name}': {e}")
            return False

    def read_playlist_track_ids(self, playlist_name: str, playlist_id=None) -> Optional[List[str]]:
        """what the server playlist holds right now, for the sync's readback
        (#2235). None when it can't be read, never a guess: [] means empty."""
        if not self.ensure_connection():
            return None
        try:
            target = self._target_playlist(playlist_name, playlist_id)
            if target is None:
                return None
            entries = self._playlist_entries(target.id)
            return None if entries is None else [tid for tid, _eid in entries]
        except Exception as e:
            logger.debug(f"Jellyfin playlist readback for '{playlist_name}' failed: {e}")
            return None

    def get_playlist_track_ids(self, playlist_id: str) -> List[str]:
        """The playlist's current track ids (Item Ids), in current order. [] on miss."""
        if not self.ensure_connection():
            return []
        try:
            resp = self._make_request(f'/Playlists/{playlist_id}/Items', {'UserId': self.user_id})
            if not resp:
                return []
            return [str(i.get('Id')) for i in resp.get('Items', []) if i.get('Id')]
        except Exception as e:
            logger.error(f"Error getting Jellyfin playlist track ids '{playlist_id}': {e}")
            return []

    def reorder_playlist(self, playlist_id, playlist_name: str, ordered_ids) -> bool:
        """put a playlist in an exact order ('Align playlists'). it stays the
        same playlist, so its poster, name and id survive.

        not with jellyfin's per-item move (Items/{entryId}/Move/{i}): that one
        wants a user behind the request, so an api key gets HTTP 400 for every
        playlist (Ashh, Docker)."""
        self.last_playlist_write_refusal = None
        if not self.ensure_connection():
            return False
        try:
            # plan_align_rewrite already guarantees ordered ⊆ current, but filter to
            # valid GUIDs anyway — an invalid id makes Jellyfin 400 the whole add.
            ordered = [str(i) for i in (ordered_ids or [])
                       if str(i) and self._is_valid_guid(str(i))]
            if not ordered:
                logger.error(f"Jellyfin reorder: no valid ids for playlist {playlist_id}")
                return False
            entries = self._playlist_entries(playlist_id)
            if not entries:
                logger.error(f"Jellyfin reorder: no entries for playlist {playlist_id}")
                return False
            if self._write_exactly(playlist_id, playlist_name, entries, ordered) is not True:
                return False
            logger.info(f"Aligned Jellyfin playlist '{playlist_name}' order ({len(ordered)} tracks)")
            return True
        except Exception as e:
            logger.error(f"Error reordering Jellyfin playlist '{playlist_name}': {e}")
            return False

    def _playlist_is_public(self, playlist_id) -> Optional[bool]:
        """the playlist's own public flag (jellyfin 10.9+ ``OpenAccess``), or
        None when the server doesn't say: emby, older jellyfin, and every
        jellyfin asked with an api key. that is no error, so none is logged."""
        import requests
        try:
            r = requests.get(f"{self.base_url}/Playlists/{playlist_id}", headers=self._headers(), timeout=10)
            data = r.json() if r.status_code == 200 else None
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.debug(f"Could not read visibility of playlist {playlist_id}: {e}")
            return None
        if isinstance(data, dict) and isinstance(data.get('OpenAccess'), bool):
            return data['OpenAccess']
        return None

    def update_playlist(self, playlist_name: str, tracks, *, playlist_id=None) -> bool:
        """Update an existing playlist or create it if it doesn't exist.

        an existing playlist is rewritten in place and keeps its id. it used
        to be deleted and made again on every sync, so nothing could follow
        it, and a delete the server refused left the old one beside a new one
        with the same name (#2098). ``playlist_id`` is the playlist a mirror
        is linked to; without one, or once it is gone, the name finds it."""
        self.last_playlist_write_refusal = None
        if not self.ensure_connection():
            return False

        try:
            existing_playlist = self._target_playlist(playlist_name, playlist_id)
            
            # Check if backup is enabled in config
            from core.settings import config_manager
            from core.sync.playlist_edit import playlist_backup_enabled
            create_backup = playlist_backup_enabled(config_manager)
            
            if existing_playlist and create_backup:
                backup_name = f"{playlist_name} Backup"
                logger.info(f"Creating backup playlist '{backup_name}' before sync")
                
                if self.copy_playlist(existing_playlist.title, backup_name):
                    logger.info("Backup created successfully")
                else:
                    logger.warning("Failed to create backup, continuing with sync")
            
            self.last_playlist_write_refusal = None          # the backup's isn't this one's
            if existing_playlist:
                return self._replace_in_place(existing_playlist.id, playlist_name, tracks) is True

            # Create new playlist with tracks
            return self.create_playlist(playlist_name, tracks)
            
        except Exception as e:
            logger.error(f"Error updating Jellyfin playlist '{playlist_name}': {e}")
            return False
    
    def trigger_library_scan(self, library_name: str = "Music") -> bool:
        """Trigger Jellyfin library scan for the specified library.

        Called with the default ``"Music"`` (the post-download / automation
        scan path), this refreshes EVERY music library, not just the first
        match — own-library profiles each have their own Jellyfin music
        library, and refreshing only one left the others' new files
        undiscovered until a manual scan (#1351). An explicit non-default
        name keeps the old single-library behavior.

        Returns True when at least one library refresh was accepted;
        per-library failures are logged, not raised.
        """
        if not self.ensure_connection():
            return False

        try:
            # Get library info to find the correct library ID
            libraries_response = self._make_request(f'/Users/{self.user_id}/Views')
            if not libraries_response:
                logger.error("Failed to get library list for scan")
                return False

            music_libraries = [
                library for library in libraries_response.get('Items', [])
                if (library.get('CollectionType') or '').lower() == 'music'
            ]

            # Default call ("Music") = refresh everything in scope, mirroring
            # Plex's all-libraries mode. An explicit name targets one library.
            if library_name == "Music":
                target_libraries = music_libraries
            else:
                target_libraries = [
                    library for library in music_libraries
                    if library_name.lower() in library.get('Name', '').lower()
                ]

            # Default to music_library_id if no specific library found
            if not target_libraries and self.music_library_id:
                target_libraries = [{'Id': self.music_library_id, 'Name': library_name}]

            if not target_libraries:
                logger.error(f"No library found matching '{library_name}'")
                return False

            # Trigger the scan using POST request
            import requests
            headers = {
                'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                'Content-Type': 'application/json'
            }
            params = {
                'Recursive': True,
                'ImageRefreshMode': 'ValidationOnly',  # Don't refresh images, just metadata
                'MetadataRefreshMode': 'ValidationOnly'
            }

            succeeded = 0
            for target in target_libraries:
                target_library_id = target['Id']
                url = f"{self.base_url}/Items/{target_library_id}/Refresh"
                try:
                    response = requests.post(url, headers=headers, params=params, timeout=10)
                    response.raise_for_status()
                    succeeded += 1
                    logger.info(f"Triggered Jellyfin library scan for '{target.get('Name', target_library_id)}'")
                except Exception as e:
                    logger.error(f"Failed to trigger Jellyfin library scan for '{target.get('Name', target_library_id)}': {e}")

            return succeeded > 0

        except Exception as e:
            logger.error(f"Failed to trigger Jellyfin library scan for '{library_name}': {e}")
            return False
    
    def is_library_scanning(self, library_name: str = "Music") -> bool:
        """Check if Jellyfin library is currently scanning"""
        if not self.ensure_connection():
            logger.debug("Not connected to Jellyfin, cannot check scan status")
            return False
            
        try:
            # Check scheduled tasks for library scan activities
            response = self._make_request('/ScheduledTasks')
            if not response:
                logger.debug("Could not get scheduled tasks")
                return False
                
            for task in response:
                task_name = task.get('Name', '').lower()
                task_state = task.get('State', 'Idle')
                
                # Look for library scan related tasks that are running
                if ('scan' in task_name or 'refresh' in task_name or 'library' in task_name):
                    if task_state in ['Running', 'Cancelling']:
                        logger.debug(
                            "Found running scan task: name=%s state=%s",
                            task.get('Name'),
                            task_state,
                        )
                        return True
                        
            logger.debug("No active scan tasks detected")
            return False
            
        except Exception as e:
            logger.debug(f"Error checking if Jellyfin library is scanning: {e}")
            return False
    
    # Metadata update methods for compatibility with metadata updater
    def update_artist_genres(self, artist, genres: List[str]):
        """Update artist genres - not implemented for Jellyfin"""
        # Genre updates not supported via Jellyfin API - silently skip
        return True
    
    def update_artist_background(self, artist, image_data: bytes):
        """Set the artist's backdrop, the wide picture behind the artist page
        (#1957). Same upload as the primary image, another image type."""
        return self._set_picture(artist, image_data, "backdrop", 'Backdrop/0')

    def _set_picture(self, item, image_data: bytes, what: str, image: str = 'Primary/0') -> bool:
        try:
            if not item.ratingKey:
                return False
            self._upload_image(item.ratingKey, image_data, image=image)
            logger.info(f"Updated {what} for {item.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating {what} for {getattr(item, 'title', '?')}: {e}")
            return False

    @staticmethod
    def artist_has_background(artist) -> bool:
        """True unless jellyfin says the artist has no backdrop. an item that
        doesn't say (no BackdropImageTags) counts as having one: never
        overwrite on a guess."""
        raw = getattr(artist, 'raw', None) or {}
        tags = raw.get('BackdropImageTags') if isinstance(raw, dict) else None
        return not (isinstance(tags, list) and not tags)

    def update_artist_poster(self, artist, image_data: bytes):
        """Update artist poster image using Jellyfin API"""
        return self._set_picture(artist, image_data, "poster")

    def update_album_poster(self, album, image_data: bytes):
        """Update album poster image using Jellyfin API"""
        return self._set_picture(album, image_data, "album poster")

    def update_artist_biography(self, artist) -> bool:
        """Update artist overview/biography - not implemented for Jellyfin"""
        # Biography updates not supported via Jellyfin API - silently skip
        return True
    
    def needs_update_by_age(self, artist, refresh_interval_days: int) -> bool:
        """Check if artist needs updating based on age threshold"""
        try:
            last_update = self.parse_update_timestamp(artist)
            if not last_update:
                # No timestamp found, needs update
                return True

            # Calculate days since last update
            from datetime import datetime
            days_since_update = (datetime.now() - last_update).days

            # Use same logic as Plex client
            needs_update = days_since_update >= refresh_interval_days

            if not needs_update:
                logger.debug(f"Skipping {artist.title}: updated {days_since_update} days ago (threshold: {refresh_interval_days})")

            return needs_update

        except Exception as e:
            logger.debug(f"Error checking update age for {artist.title}: {e}")
            return True  # Default to needing update if error
    
    def is_artist_ignored(self, artist) -> bool:
        """Check if artist is manually marked to be ignored"""
        try:
            # Check overview field where we store timestamps and ignore flags
            overview = getattr(artist, 'overview', '') or ''
            return '-IgnoreUpdate' in overview
        except Exception as e:
            logger.debug(f"Error checking ignore status for {artist.title}: {e}")
            return False
    
    def parse_update_timestamp(self, artist) -> Optional[datetime]:
        """Parse the last update timestamp - not implemented for Jellyfin"""
        # No timestamp tracking for Jellyfin - always return None (needs update)
        return None
    
    def set_metadata_only_mode(self, enabled: bool = True):
        """Enable metadata-only mode to skip expensive track caching"""
        try:
            self._metadata_only_mode = enabled
            if enabled:
                logger.info("Metadata-only mode enabled - will skip expensive track caching")
            else:
                logger.info("Metadata-only mode disabled")
            return True
        except Exception as e:
            logger.error(f"Error setting metadata-only mode: {e}")
            return False


def jellyfin_auth_headers(api_key) -> dict:
    """both auth headers jellyfin accepts, for code that talks to the server with
    bare requests instead of a JellyfinClient (video side, server activity).
    the #1232 fix only reached the client; every hand-rolled header dict still
    sent x-emby-token alone and jellyfin 12 answered 401 (#1250). always build
    headers here so a new call site can't miss one."""
    token = api_key or ""
    return {
        "X-Emby-Token": token,
        "Authorization": (
            f'MediaBrowser Client="{JellyfinClient.CLIENT_NAME}", '
            f'Device="{JellyfinClient.DEVICE_NAME}", '
            f'DeviceId="{JellyfinClient.DEVICE_ID}", '
            f'Version="1.0.0", '
            f'Token="{token}"'
        ),
    }


class JellyfinUserView(JellyfinClient):
    """the shared JellyfinClient, acting as one jellyfin user.

    the api key authenticates every call and the user is a parameter
    (UserId on playlist creation, /Users/<id>/ on reads), so acting as a
    user means using their id. the sync used to do that by assigning
    client.user_id on the one shared client, which made every other caller
    that user too until the next sync overwrote it (#1265). this is a
    subclass whose user_id (and optionally music library) is its own and
    whose every other attribute is read from the wrapped client, so every
    method runs unchanged on it and nothing on the shared client changes.
    """

    def __init__(self, client: JellyfinClient, user_id: str, library_id: Optional[str] = None):
        object.__setattr__(self, '_base_client', client)
        object.__setattr__(self, '_view_user_id', str(user_id) if user_id else None)
        object.__setattr__(self, '_view_library_id', str(library_id) if library_id else None)

    def __getattr__(self, name):
        # only reached when the view itself has no such attribute
        return getattr(object.__getattribute__(self, '_base_client'), name)

    @property
    def acting_as(self) -> Optional[str]:
        return self._view_user_id

    @property
    def user_id(self):
        return self._view_user_id or object.__getattribute__(self, '_base_client').user_id

    @property
    def music_library_id(self):
        return self._view_library_id or object.__getattribute__(self, '_base_client').music_library_id

    def ensure_connection(self) -> bool:
        # the connection (url, api key, default user) belongs to the shared
        # client; a reconnect must set it up there, not on this view
        return object.__getattribute__(self, '_base_client').ensure_connection()

    def _connect(self) -> bool:
        return object.__getattribute__(self, '_base_client')._connect()

    def clear_cache(self):
        object.__getattribute__(self, '_base_client').clear_cache()

    def reload_config(self):
        object.__getattribute__(self, '_base_client').reload_config()

