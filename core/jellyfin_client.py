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


def playlist_create_body(name: str, user_id, *, is_public: bool = False) -> Dict[str, Any]:
    """the body for POST /Playlists.

    jellyfin 10.9+ makes a playlist public unless the body says otherwise
    (CreatePlaylistDto.IsPublic defaults to true), so every playlist SoulSync
    made for one person showed up for every user (#2148). older jellyfin and
    emby don't know the field and ignore it. no 'Ids': emby can't take an
    empty array, the tracks go in after."""
    return {
        'Name': name,
        'UserId': user_id,
        'MediaType': 'Audio',
        'IsPublic': bool(is_public),
    }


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

    def ensure_connection(self) -> bool:
        """Ensure connection to Jellyfin server with lazy initialization.

        connected -> True at once. a failed attempt is retried once the
        throttle has passed instead of being remembered for good."""
        if self.base_url is not None and self.api_key is not None:
            return True

        if self._is_connecting:
            return False

        if self._connection_attempted and \
                (time.monotonic() - getattr(self, '_last_connect_attempt', 0.0)) < self._RECONNECT_THROTTLE_S:
            return False

        self._is_connecting = True
        self._last_connect_attempt = time.monotonic()
        try:
            self._setup_client()
            return self.base_url is not None and self.api_key is not None
        finally:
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
        
        try:
            # Test connection and get system info
            response = self._make_request('/System/Info')
            if response:
                server_name = response.get('ServerName', 'Unknown')
                logger.info(f"Successfully connected to Jellyfin server: {server_name}")
                
                # Get all users
                users_response = self._make_request('/Users')
                
                if not users_response:
                    logger.error("No users found on Jellyfin server")
                    return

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
                    logger.error("Connected to Jellyfin, but could not find any user with access to a Music library")
                    
        except Exception as e:
            logger.error(f"Failed to connect to Jellyfin server: {e}")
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
        if since is not None:
            params['MinDateLastSaved'] = since.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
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
        logger.info("Jellyfin has %d songs%s", len(found),
                    f" saved since {params['MinDateLastSaved']}" if since is not None else "")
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
                duration_ticks = item.get('RunTimeTicks', 0)
                results.append({
                    'track_title': item.get('Name', ''),
                    'artist': item.get('AlbumArtist', '') or (item.get('Artists', [''])[0] if item.get('Artists') else ''),
                    'album': item.get('Album', ''),
                    'played_at': played_at,
                    'duration_ms': duration_ticks // 10000 if duration_ticks else 0,
                    'track_id': item.get('Id', ''),
                })
            logger.info(f"Retrieved {len(results)} play history entries from Jellyfin")
            return results
        except Exception as e:
            logger.error(f"Error getting Jellyfin play history: {e}")
            return []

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
        if not self.ensure_connection():
            return []
        
        try:
            params = {
                'IncludeItemTypes': 'Playlist',
                'Recursive': True
            }
            
            response = self._make_request(f'/Users/{self.user_id}/Items', params)
            if not response:
                return []
            
            playlists = []
            for item in response.get('Items', []):
                playlist_info = PlaylistInfo(
                    id=item.get('Id', ''),
                    title=item.get('Name', 'Unknown Playlist'),
                    description=item.get('Overview'),
                    duration=item.get('RunTimeTicks', 0) // 10000,
                    leaf_count=item.get('ChildCount', 0),
                    tracks=[]  # Will be populated when needed
                )
                playlists.append(playlist_info)
            
            logger.info(f"Retrieved {len(playlists)} playlists from Jellyfin")
            return playlists
            
        except Exception as e:
            logger.error(f"Error getting playlists from Jellyfin: {e}")
            return []
    
    def get_playlist_by_name(self, name: str) -> Optional[PlaylistInfo]:
        """Get a specific playlist by name"""
        playlists = self.get_all_playlists()
        for playlist in playlists:
            if playlist.title.lower() == name.lower():
                return playlist
        return None

    def get_playlists_by_name(self, name: str) -> List[PlaylistInfo]:
        """every playlist with this name, any casing. jellyfin allows several
        with one name, and a sync that only ever saw the first left the others
        stale beside it (#2098)."""
        wanted = str(name or '').strip().lower()
        return [p for p in self.get_all_playlists()
                if str(p.title or '').strip().lower() == wanted]

    def get_playlist_by_id(self, playlist_id) -> Optional[PlaylistInfo]:
        """one playlist by its server id, None when the server no longer has
        it. what lets a mirror follow its own playlist instead of whichever
        one has its name today (#2098). never raises."""
        if not playlist_id or not self.ensure_connection():
            return None
        try:
            item = self._make_request(f'/Users/{self.user_id}/Items/{playlist_id}')
        except Exception as e:  # noqa: BLE001 - an unreadable id is an unusable one
            logger.debug(f"Jellyfin playlist {playlist_id} could not be read: {e}")
            return None
        if not isinstance(item, dict) or not item.get('Id') or item.get('Type') != 'Playlist':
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
        still has it (a rename there is followed), else the one with the name"""
        if playlist_id:
            followed = self.get_playlist_by_id(playlist_id)
            if followed is not None:
                return followed
            logger.info(f"Jellyfin playlist id {playlist_id} for '{playlist_name}' is gone, "
                        f"looking it up by name")
        return self.get_playlist_by_name(playlist_name)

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

    # what _replace_in_place says when it kept the old tracks on purpose.
    # not False: False lets update_playlist delete the playlist and make it
    # again, and that is how a playlist ended up empty (#2334)
    KEPT = 'kept'
    # why the last playlist write kept the playlist as it was, None when it didn't
    last_playlist_write_refusal: Optional[str] = None

    def _refuse_write(self, playlist_name: str, reason: str) -> None:
        """a write that kept the playlist as it was. the reason is what the
        sync shows instead of a bare "write failed" (#2334)"""
        self.last_playlist_write_refusal = reason
        logger.error(f"Jellyfin playlist '{playlist_name}' kept as it was: {reason}")

    def _post_entries(self, items_url: str, ids, hdr) -> Optional[int]:
        """add ids in batches of 100. None when all went in, else the http
        status of the batch the server refused"""
        import requests
        for i in range(0, len(ids), 100):
            r = requests.post(items_url, params={'Ids': ','.join(ids[i:i + 100]), 'UserId': self.user_id},
                              headers=hdr, timeout=30)
            if r.status_code not in (200, 204):
                return r.status_code
        return None

    def _delete_entries(self, items_url: str, entry_ids, hdr) -> Optional[int]:
        """remove entries in batches of 100. None when done, else the status"""
        import requests
        for i in range(0, len(entry_ids), 100):
            r = requests.delete(items_url, params={'EntryIds': ','.join(entry_ids[i:i + 100])},
                                headers=hdr, timeout=30)
            if r.status_code not in (200, 204):
                return r.status_code
        return None

    def _add_then_check(self, playlist_id, playlist_name: str, add_ids, before, desired):
        """add first, then read the playlist back before anything comes out.

        jellyfin answers 204 to an add of an id it doesn't know and drops it
        without a word (#2235). clearing first and adding after emptied a
        playlist whenever soulsync's ids for its tracks had gone stale (the
        server rescanned or moved them): every add was dropped, nothing was
        left (#2334). so: add, read back, and when most of the wanted tracks
        didn't land on a playlist that holds tracks, take the adds back out
        and keep it as it was.

        returns (ok, after) where after is the entries read back, None when
        the playlist couldn't be read (then the caller carries on as before)."""
        hdr = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}
        items_url = f"{self.base_url}/Playlists/{playlist_id}/Items"
        before_eids = {eid for _tid, eid in before if eid}
        refused = self._post_entries(items_url, list(add_ids), hdr) if add_ids else None
        after = self._playlist_entries(playlist_id)
        added = [eid for _tid, eid in (after or []) if eid and eid not in before_eids]
        if refused is not None:
            if added:
                self._delete_entries(items_url, added, hdr)
            self._refuse_write(playlist_name, f"jellyfin refused adding tracks (HTTP {refused})")
            return False, after
        if after is None:
            return True, None
        on_server = {tid for tid, _eid in after}
        wanted = list(dict.fromkeys(desired))
        missing = [tid for tid in wanted if tid not in on_server]
        if before and wanted and len(missing) * 2 > len(wanted):
            if added:
                self._delete_entries(items_url, added, hdr)
            self._refuse_write(
                playlist_name,
                f"jellyfin doesn't know {len(missing)} of the {len(wanted)} tracks under the ids "
                f"soulsync has for them, so it would have dropped most of the playlist. its "
                f"{len(before)} tracks were kept. run a library scan on jellyfin and then a "
                f"database update in soulsync, then sync again")
            return False, after
        return True, after

    @staticmethod
    def _entries_removable_one_by_one(entries) -> bool:
        """can one entry come out without taking its twins with it.

        jellyfin 12.1 hands back the track's own id as PlaylistItemId (#2400).
        a delete by that id takes every entry of the track, so re-adding the
        tracks and then deleting the old entries emptied the playlist: the new
        entries went out with the old ones. older servers give each entry its
        own id, and then add first, remove after is the safe way round."""
        eids = [eid for _tid, eid in entries]
        if not all(eids) or len(set(eids)) != len(eids):
            return False
        return not any(eid == tid for tid, eid in entries)

    def _known_track_ids(self, ids) -> Optional[set]:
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

    def _put_back(self, playlist_id, entries, hdr) -> None:
        """the playlist as it was before a clear that didn't take: whatever is
        on it now out, the old tracks back in their old order"""
        items_url = f"{self.base_url}/Playlists/{playlist_id}/Items"
        now = self._playlist_entries(playlist_id) or []
        if now:
            self._delete_entries(items_url, list(dict.fromkeys(eid or tid for tid, eid in now)), hdr)
        old = [tid for tid, _eid in entries]
        if old:
            self._post_entries(items_url, old, hdr)

    def _rewrite_by_clearing(self, playlist_id, playlist_name: str, entries, desired):
        """make the playlist hold exactly ``desired`` on a server whose entries
        can't be removed one at a time (#2400): clear it, add in order, read
        it back. jellyfin is asked first whether it knows the tracks, so stale
        ids never empty it (#2334), and a write that doesn't land puts the old
        tracks back. True when done, KEPT when it was left as it was."""
        known = self._known_track_ids(desired)
        if known is None:
            self._refuse_write(playlist_name, "jellyfin couldn't be asked whether it knows these tracks")
            return self.KEPT
        wanted = [tid for tid in desired if tid in known]
        missing = len(set(desired) - known)
        if not wanted or missing * 2 > len(set(desired)):
            self._refuse_write(
                playlist_name,
                f"jellyfin doesn't know {missing} of the {len(set(desired))} tracks under the ids "
                f"soulsync has for them, so it would have dropped most of the playlist. its "
                f"{len(entries)} tracks were kept. run a library scan on jellyfin and then a "
                f"database update in soulsync, then sync again")
            return self.KEPT
        hdr = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}
        items_url = f"{self.base_url}/Playlists/{playlist_id}/Items"
        cleared = self._delete_entries(items_url, list(dict.fromkeys(eid or tid for tid, eid in entries)), hdr)
        refused = None if cleared is not None else self._post_entries(items_url, wanted, hdr)
        after = self._playlist_entries(playlist_id) if cleared is None and refused is None else None
        on_server = {tid for tid, _eid in (after or [])}
        if cleared is not None or refused is not None or len(set(wanted) & on_server) * 2 < len(set(wanted)):
            self._put_back(playlist_id, entries, hdr)
            status = cleared if cleared is not None else refused
            self._refuse_write(playlist_name, f"jellyfin refused rewriting the playlist (HTTP {status})"
                               if status is not None else
                               "the tracks didn't land on the jellyfin playlist, so its old tracks were put back")
            return self.KEPT
        logger.info(f"Rewrote Jellyfin playlist '{playlist_name}' in place ({len(wanted)} tracks)")
        return True

    def _replace_in_place(self, playlist_id, playlist_name: str, tracks):
        """make an existing playlist hold exactly these tracks, in this order,
        without deleting it. the playlist keeps its id, so the mirror that
        syncs to it keeps finding it, and its cover and description stay
        (#2098). True when done, KEPT when the old tracks were kept on
        purpose (#2334), False = nothing usable happened, the caller
        recreates it."""
        desired = self._valid_track_ids(tracks)
        if not desired:
            return False
        entries = self._playlist_entries(playlist_id)
        if entries is None:
            return False
        if [tid for tid, _eid in entries] == desired:
            logger.info(f"Jellyfin playlist '{playlist_name}' already holds these {len(desired)} tracks")
            return True
        if entries and not self._entries_removable_one_by_one(entries):
            return self._rewrite_by_clearing(playlist_id, playlist_name, entries, desired)
        # in first, then the old entries out: a refused or dropped add never
        # leaves the playlist emptied (#2334)
        ok, _after = self._add_then_check(playlist_id, playlist_name, desired, entries, desired)
        if not ok:
            return self.KEPT
        hdr = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}
        old = [eid for _tid, eid in entries if eid]
        status = self._delete_entries(f"{self.base_url}/Playlists/{playlist_id}/Items", old, hdr)
        if status is not None:
            # the new tracks are in, the old ones are still beside them
            self._refuse_write(playlist_name, f"jellyfin refused removing the old tracks (HTTP {status})")
            return self.KEPT
        logger.info(f"Replaced the tracks of Jellyfin playlist '{playlist_name}' in place ({len(desired)} tracks)")
        return True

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
            # Convert tracks to Jellyfin/Emby track IDs
            track_ids = []
            invalid_tracks = []

            for track in tracks:
                track_id = None
                if hasattr(track, 'ratingKey'):
                    track_id = str(track.ratingKey)
                elif hasattr(track, 'id'):
                    track_id = str(track.id)

                # Validate that track_id is a properly formatted GUID
                if track_id and self._is_valid_guid(track_id):
                    track_ids.append(track_id.strip())
                else:
                    invalid_tracks.append(track)
                    if track_id:
                        logger.debug(f"Rejected invalid GUID format: '{track_id}'")

            if invalid_tracks:
                logger.warning(f"Found {len(invalid_tracks)} tracks with invalid/empty IDs - these will be skipped")

            if not track_ids:
                logger.warning(f"No valid tracks provided for playlist '{name}'")
                return False

            logger.info(f"Creating Jellyfin/Emby playlist '{name}' with {len(track_ids)} valid track IDs (filtered {len(invalid_tracks)} invalid)")
            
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

    def _create_large_playlist(self, name: str, track_ids: List[str], *, is_public: bool = False) -> bool:
        """Create a large playlist by first creating empty playlist, then adding tracks in batches"""
        try:
            import requests
            
            # Step 1: Create empty playlist
            url = f"{self.base_url}/Playlists"
            headers = {
                'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                'Content-Type': 'application/json'
            }
            data = playlist_create_body(name, self.user_id, is_public=is_public)

            logger.debug(f"Creating empty playlist with data: {data}")
            response = requests.post(url, json=data, headers=headers, timeout=10)

            if response.status_code >= 400:
                logger.error(f"Failed to create empty playlist: HTTP {response.status_code}")
                logger.error(f"Response body: {response.text}")

            response.raise_for_status()
            
            result = response.json()
            if not result or 'Id' not in result:
                logger.error(f"Failed to create empty Jellyfin playlist '{name}'")
                return False
                
            playlist_id = result['Id']
            logger.info(f"Created empty Jellyfin playlist '{name}' (ID: {playlist_id})")
            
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
                    import requests
                    url = f"{self.base_url}/Items/{target_playlist.id}"
                    headers = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}
                    
                    response = requests.delete(url, headers=headers, timeout=10)
                    if response.status_code in [200, 204]:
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

    def get_playlist_tracks(self, playlist_id: str) -> List:
        """Get all tracks from a specific playlist"""
        if not self.ensure_connection():
            return []

        try:
            tracks = []
            start_index = 0
            limit = 1000

            while True:
                params = {
                    'ParentId': playlist_id,
                    'IncludeItemTypes': 'Audio',
                    'Recursive': True,
                    'Fields': 'AlbumId,ArtistItems,Path,MediaSources',
                    'SortBy': 'SortName',
                    'SortOrder': 'Ascending',
                    'StartIndex': start_index,
                    'Limit': limit,
                }

                response = self._make_request(f'/Users/{self.user_id}/Items', params)
                if not response:
                    break

                batch = response.get('Items', [])
                for item in batch:
                    tracks.append(JellyfinTrack(item, self))

                if len(batch) < limit:
                    break  # Last page
                start_index += limit

            logger.debug(f"Retrieved {len(tracks)} tracks from playlist {playlist_id}")
            return tracks

        except Exception as e:
            logger.error(f"Error getting tracks for playlist {playlist_id}: {e}")
            return []

    def set_playlist_image(self, playlist_name: str, image_url: str) -> bool:
        """Set the poster image for a playlist by downloading from a URL."""
        if not self.ensure_connection() or not image_url:
            return False
        try:
            playlist = self.get_playlist_by_name(playlist_name)
            if not playlist:
                return False
            playlist_id = playlist.get('Id') or playlist.get('id')
            if not playlist_id:
                return False
            import requests as _req
            img_resp = _req.get(image_url, timeout=15)
            if img_resp.ok and img_resp.content:
                content_type = img_resp.headers.get('Content-Type', 'image/jpeg')
                upload_url = f"{self.base_url}/Items/{playlist_id}/Images/Primary"
                upload_resp = _req.post(
                    upload_url,
                    headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(), 'Content-Type': content_type},
                    data=img_resp.content,
                    timeout=15
                )
                if upload_resp.ok:
                    logger.info(f"Set playlist poster for '{playlist_name}'")
                    return True
                else:
                    logger.debug(f"Playlist image upload returned {upload_resp.status_code}")
        except Exception as e:
            logger.debug(f"Could not set playlist poster for '{playlist_name}': {e}")
        return False

    def append_to_playlist(self, playlist_name: str, tracks, *, playlist_id=None) -> bool:
        """Append tracks to an existing playlist (creates it if missing).

        Differs from `update_playlist`: never deletes existing tracks,
        never recreates the playlist, no backup. Used by sync mode
        'append' so user-added tracks on the server playlist survive
        re-syncing the source. Dedupe-by-Id ensures we don't re-add
        tracks the playlist already contains."""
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

            playlist_id = existing_playlist.id
            # #823 round 2: the old dedupe read `t.id` off get_playlist_tracks()
            # results — but JellyfinTrack only defines `ratingKey`, so the
            # existing-ids set was ALWAYS empty and every sync re-appended the
            # whole matched list ("added 22 ... skipped 0" on a playlist that
            # already had them, every track N times). Fetch the playlist's items
            # from the canonical /Playlists/{id}/Items endpoint (the same one
            # reconcile uses — works on Jellyfin GUIDs and Emby numeric ids) and
            # dedupe on the raw item Id; fall back to ratingKey if that fails.
            existing_ids = set()
            items_resp = self._make_request(
                f'/Playlists/{playlist_id}/Items', {'UserId': self.user_id})
            if items_resp:
                for item in items_resp.get('Items', []):
                    iid = str(item.get('Id') or '')
                    if iid:
                        existing_ids.add(iid)
            else:
                existing_ids = {
                    str(getattr(t, 'ratingKey', '') or '')
                    for t in self.get_playlist_tracks(playlist_id)
                } - {''}

            desired_ids = []
            for t in tracks:
                tid = None
                if hasattr(t, 'id'):
                    tid = str(t.id) if t.id else None
                elif isinstance(t, dict):
                    tid = str(t.get('Id') or t.get('id') or '')
                if tid and self._is_valid_guid(tid):
                    desired_ids.append(tid)

            from core.sync.playlist_edit import plan_playlist_append
            new_track_ids = plan_playlist_append(existing_ids, desired_ids)

            if not new_track_ids:
                logger.info(
                    f"Jellyfin append: no new tracks to add to '{playlist_name}' "
                    f"(all matched tracks already present)"
                )
                return True

            import requests
            batch_size = 100
            total_added = 0
            for i in range(0, len(new_track_ids), batch_size):
                batch = new_track_ids[i:i + batch_size]
                add_url = f"{self.base_url}/Playlists/{playlist_id}/Items"
                add_params = {'Ids': ','.join(batch), 'UserId': self.user_id}
                resp = requests.post(
                    add_url, params=add_params,
                    headers={'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}, timeout=30,
                )
                if resp.status_code in (200, 204):
                    total_added += len(batch)
                else:
                    logger.error(
                        f"Jellyfin append batch failed: HTTP {resp.status_code} - "
                        f"{resp.text[:200]}"
                    )
                    return False

            logger.info(
                f"Jellyfin append: added {total_added} new tracks to '{playlist_name}' "
                f"(skipped {len(tracks) - total_added} already present or invalid)"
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
        if not self.ensure_connection():
            return False
        try:
            from core.sync.playlist_edit import plan_playlist_reconcile
            self.last_playlist_write_refusal = None
            existing = self._target_playlist(playlist_name, playlist_id)
            if not existing:
                logger.info(f"Jellyfin reconcile: '{playlist_name}' doesn't exist — creating")
                return self.create_playlist(playlist_name, tracks)

            playlist_id = existing.id
            # Entries carry both the track Id and the PlaylistItemId (entry id);
            # removal is by EntryIds, not track Ids.
            entries = []  # list of (track_id, entry_id) in playlist order
            resp = self._make_request(f'/Playlists/{playlist_id}/Items', {'UserId': self.user_id})
            if resp:
                for item in resp.get('Items', []):
                    tid = str(item.get('Id') or '')
                    eid = str(item.get('PlaylistItemId') or '')
                    if tid:
                        entries.append((tid, eid))

            current_ids = [tid for tid, _ in entries]
            desired_ids = []
            for t in tracks:
                tid = (str(t.id) if hasattr(t, 'id') and t.id
                       else str(t.get('Id') or t.get('id') or '') if isinstance(t, dict) else '')
                if tid and self._is_valid_guid(tid):
                    desired_ids.append(tid)

            plan = plan_playlist_reconcile(current_ids, desired_ids)
            if not desired_ids and entries:
                # removing everything because nothing resolved is how a
                # playlist ends at 0 (#2334)
                self._refuse_write(playlist_name, "none of the matched tracks has a jellyfin id")
                return False
            hdr = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}
            items_url = f"{self.base_url}/Playlists/{playlist_id}/Items"

            if plan['add']:
                # read back before removing anything: an add jellyfin drops
                # quietly must not turn into a playlist with most of it gone
                ok, _after = self._add_then_check(
                    playlist_id, playlist_name, plan['add'], entries, desired_ids)
                if not ok:
                    return False

            if plan['remove']:
                remove_set = set(plan['remove'])
                entry_ids = [eid for tid, eid in entries if tid in remove_set and eid]
                status = self._delete_entries(items_url, entry_ids, hdr)
                if status is not None:
                    logger.error(f"Jellyfin reconcile remove failed: HTTP {status}")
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
        """In-place reorder a playlist to an exact ordered track-id list ('Align
        playlists'). Operates on the existing playlist object so its poster, name
        and Id survive — no delete/recreate of the playlist itself.

        Does NOT use Jellyfin's per-item Move endpoint (Items/{entryId}/Move/{i}):
        that endpoint is user-scoped and — unlike the add/remove item endpoints,
        which take an explicit ``UserId`` — has no way to resolve a user from a
        server API key, so it returns HTTP 400 for every playlist (Ashh, Docker).
        Instead we re-add the desired ids IN ORDER via the same UserId-scoped
        ``POST /Items`` the sync uses (append order is preserved), THEN remove the
        original entries. Add-before-remove means a mid-operation failure never
        leaves the playlist emptied — worst case is transient duplicates that the
        next reconcile collapses."""
        if not self.ensure_connection():
            return False
        try:
            import requests
            # plan_align_rewrite already guarantees ordered ⊆ current, but filter to
            # valid GUIDs anyway — an invalid id makes Jellyfin 400 the whole add.
            ordered = [str(i) for i in (ordered_ids or [])
                       if str(i) and self._is_valid_guid(str(i))]
            if not ordered:
                logger.error(f"Jellyfin reorder: no valid ids for playlist {playlist_id}")
                return False

            # Current entries (track_id, entry_id) in current order. The entry id
            # (PlaylistItemId) is what removal operates on.
            entries = []
            resp = self._make_request(f'/Playlists/{playlist_id}/Items', {'UserId': self.user_id})
            if resp:
                for item in resp.get('Items', []):
                    tid = str(item.get('Id') or '')
                    eid = str(item.get('PlaylistItemId') or '')
                    if tid:
                        entries.append((tid, eid))
            if not entries:
                logger.error(f"Jellyfin reorder: no entries for playlist {playlist_id}")
                return False

            if not self._entries_removable_one_by_one(entries):
                # jellyfin 12.1: an entry id is the track id, so the re-add
                # below would go out with the old entries (#2400)
                done = self._rewrite_by_clearing(playlist_id, playlist_name, entries, ordered)
                if done is True:
                    logger.info(f"Aligned Jellyfin playlist '{playlist_name}' order ({len(ordered)} tracks)")
                return done is True

            old_eids = [eid for _tid, eid in entries if eid]
            hdr = {'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()}

            # 1) Append the desired ids in order (new entries; existing copies stay
            #    for now — Jellyfin playlists allow duplicates).
            for i in range(0, len(ordered), 100):
                batch = ordered[i:i + 100]
                r = requests.post(
                    f"{self.base_url}/Playlists/{playlist_id}/Items",
                    params={'Ids': ','.join(batch), 'UserId': self.user_id},
                    headers=hdr, timeout=30,
                )
                if r.status_code not in (200, 204):
                    logger.warning(f"Jellyfin reorder re-add failed: HTTP {r.status_code}")
                    return False

            # 2) Remove the ORIGINAL entries, leaving exactly the freshly-added
            #    ones in `ordered` order.
            for i in range(0, len(old_eids), 100):
                batch = old_eids[i:i + 100]
                r = requests.delete(
                    f"{self.base_url}/Playlists/{playlist_id}/Items",
                    params={'EntryIds': ','.join(batch)}, headers=hdr, timeout=30,
                )
                if r.status_code not in (200, 204):
                    logger.warning(f"Jellyfin reorder cleanup-remove failed: HTTP {r.status_code}")
                    return False

            logger.info(f"Aligned Jellyfin playlist '{playlist_name}' order ({len(ordered)} tracks)")
            return True
        except Exception as e:
            logger.error(f"Error reordering Jellyfin playlist '{playlist_name}': {e}")
            return False

    def _playlist_is_public(self, playlist_id) -> Optional[bool]:
        """the playlist's own public flag (jellyfin 10.9+ ``OpenAccess``), or
        None when the server doesn't say (emby, older jellyfin)."""
        try:
            data = self._make_request(f'/Playlists/{playlist_id}')
        except Exception as e:  # noqa: BLE001 - unknown means private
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
            
            self.last_playlist_write_refusal = None
            if existing_playlist:
                if not self._valid_track_ids(tracks):
                    # nothing jellyfin can take: deleting it to make it again
                    # would end with no playlist at all (#2334)
                    self._refuse_write(playlist_name, "none of the matched tracks has a jellyfin id")
                    return False
                replaced = self._replace_in_place(existing_playlist.id, playlist_name, tracks)
                if replaced == self.KEPT:
                    return False
                if replaced:
                    return True

            is_public = False
            if existing_playlist:
                # in place did not work: delete it and make it again, shared
                # or private the way it was (#2148)
                is_public = bool(self._playlist_is_public(existing_playlist.id))
                import requests
                url = f"{self.base_url}/Items/{existing_playlist.id}"
                headers = {
                    'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()
                }
                
                response = requests.delete(url, headers=headers, timeout=10)
                if response.status_code in [200, 204]:
                    logger.info(f"Deleted existing Jellyfin playlist '{playlist_name}'")
                else:
                    # creating anyway is what left two playlists with one name
                    logger.error(f"Could not delete Jellyfin playlist '{playlist_name}' "
                                 f"(status: {response.status_code}); not making a second one")
                    return False
            
            # Create new playlist with tracks
            return self.create_playlist(playlist_name, tracks, is_public=is_public)
            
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
        try:
            artist_id = artist.ratingKey
            if not artist_id:
                return False
            import requests
            from base64 import b64encode
            url = f"{self.base_url}/Items/{artist_id}/Images/Backdrop/0"
            headers = {
                'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                'Content-Type': 'image/jpeg'
            }
            response = requests.post(url, data=b64encode(image_data), headers=headers, timeout=30)
            response.raise_for_status()
            logger.info(f"Updated backdrop for {artist.title}")
            return True
        except Exception as e:
            logger.error(f"Error updating backdrop for {getattr(artist, 'title', '?')}: {e}")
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
        try:
            artist_id = artist.ratingKey
            if not artist_id:
                return False
            
            import requests
            
            url = f"{self.base_url}/Items/{artist_id}/Images/Primary"

            # Use the working approach from successful Jellyfin implementation
            from base64 import b64encode

            # Base64 encode the image data (key difference!)
            encoded_data = b64encode(image_data)

            # Add /0 to URL for image index
            url = f"{self.base_url}/Items/{artist_id}/Images/Primary/0"

            headers = {
                'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                'Content-Type': 'image/jpeg'
            }

            try:
                logger.debug(f"Uploading {len(image_data)} bytes (base64 encoded) for {artist.title}")

                response = requests.post(url, data=encoded_data, headers=headers, timeout=30)
                response.raise_for_status()
                logger.info(f"Updated poster for {artist.title} - HTTP {response.status_code}")
                return True

            except Exception as e:
                logger.error(f"Failed to upload poster for {artist.title}: {e}")
                return False

        except Exception as e:
            logger.error(f"Error updating poster for {artist.title}: {e}")
            return False
    
    def update_album_poster(self, album, image_data: bytes):
        """Update album poster image using Jellyfin API"""
        try:
            album_id = album.ratingKey
            if not album_id:
                return False
            
            import requests
            
            url = f"{self.base_url}/Items/{album_id}/Images/Primary"
            headers = {
                'X-Emby-Token': self.api_key, 'Authorization': self._auth_header()
            }
            
            # Try multiple approaches to find what works with Jellyfin
            
            # Method 1: Try with different field names that Jellyfin might expect
            method1_files = {'data': ('poster.jpg', image_data, 'image/jpeg')}
            try:
                response = requests.post(url, files=method1_files, headers=headers, timeout=30)
                response.raise_for_status()
                logger.info(f"Updated poster for album '{album.title}' (method 1)")
                return True
            except Exception as e1:
                logger.debug(f"Method 1 failed for album '{album.title}': {e1}")
            
            # Method 2: Try with raw data and proper content-type
            try:
                headers_raw = {
                    'X-Emby-Token': self.api_key, 'Authorization': self._auth_header(),
                    'Content-Type': 'image/jpeg'
                }
                response = requests.post(url, data=image_data, headers=headers_raw, timeout=30)
                response.raise_for_status()
                logger.info(f"Updated poster for album '{album.title}' (method 2)")
                return True
            except Exception as e2:
                logger.debug(f"Method 2 failed for album '{album.title}': {e2}")
            
            # Method 3: Try with different endpoint structure
            try:
                alt_url = f"{self.base_url}/Items/{album_id}/Images/Primary/0"
                response = requests.post(alt_url, data=image_data, headers=headers_raw, timeout=30)
                response.raise_for_status()
                logger.info(f"Updated poster for album '{album.title}' (method 3)")
                return True
            except Exception as e3:
                logger.debug(f"Method 3 failed for album '{album.title}': {e3}")
            
            # All methods failed
            logger.error(f"All image upload methods failed for album '{album.title}'")
            return False
            
        except Exception as e:
            logger.error(f"Error updating poster for album '{album.title}': {e}")
            return False
    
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

    def clear_cache(self):
        object.__getattribute__(self, '_base_client').clear_cache()

    def reload_config(self):
        object.__getattribute__(self, '_base_client').reload_config()

