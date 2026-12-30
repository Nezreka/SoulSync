import asyncio
from core.async_utils import run_blocking
import contextvars
import re
import threading
from typing import List, Dict, Any, Optional, Tuple
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from utils.logging_config import get_logger
from core.spotify_client import SpotifyClient, Playlist as SpotifyPlaylist, Track as SpotifyTrack
from core.media_server.types import TrackInfo
from core.download_orchestrator import DownloadOrchestrator
from core.matching_engine import MusicMatchingEngine, MatchResult
from core.discovery.wing_it import is_stub_id, should_wishlist_stub

logger = get_logger("sync_service")

# Per-artist track pool cap. High enough that no plausible artist hits it
# (the largest catalogs in our test libraries sit in the low thousands), low
# enough to avoid pathological pulls if the DB ever returns garbage.
_POOL_FETCH_LIMIT = 10000

# Serializes a playlist write together with the readback of the Navidrome
# guard's drop record (#1754): the record lives on the shared media client,
# and concurrent playlist syncs (the app syncs several at once through one
# client) must not reset or replace each other's record between a write
# and its readback. One lock per server type, so an unrelated server's
# sync never waits behind this one's (a Navidrome write can ride out a
# 180s server scan).
_WRITE_LOCKS: Dict[str, threading.Lock] = {}
_WRITE_LOCKS_GUARD = threading.Lock()


def _db_backed(server_type: str) -> bool:
    """every server but plex takes a playlist track as the db row's server
    id. plex wants its own item from fetchItem. a list of the others left
    music assistant out (#2111)."""
    return bool(server_type) and server_type != "plex"


def _playlist_write_lock(server_type: str) -> threading.Lock:
    with _WRITE_LOCKS_GUARD:
        lock = _WRITE_LOCKS.get(server_type)
        if lock is None:
            lock = _WRITE_LOCKS[server_type] = threading.Lock()
        return lock


def _artist_name(artist) -> str:
    """Pull the display name out of a Spotify artist entry — they come back
    as bare strings on some endpoints and ``{name: ...}`` dicts on others.
    Falls back to ``str(artist)`` so callers never get None."""
    if isinstance(artist, str):
        return artist
    if isinstance(artist, dict):
        name = artist.get('name')
        if isinstance(name, str):
            return name
    return str(artist) if artist is not None else ''


def _prefer_better_copies(tracks: list, server_type: str, media_client) -> list:
    """the same recording on another release in better quality, when it is
    already on the server, goes on the playlist in its place (#2679). a
    track with no such copy, or one the server can't hand back, stays"""
    try:
        from core.library2.best_copy import enabled, twin_server_id
        from database.music_database import get_database
        db = get_database()
        if not enabled(db):
            return tracks
    except Exception:  # noqa: BLE001 - the playlist goes as it was matched
        return tracks
    out = []
    for track in tracks:
        swap = None
        try:
            twin = twin_server_id(db, server_type, getattr(track, 'ratingKey', None))
            if twin:
                if _db_backed(server_type):
                    swap = _ServerTrackRef(twin, track)
                else:
                    found = media_client.server.fetchItem(int(twin))
                    swap = found if (found and hasattr(found, 'ratingKey')) else None
        except Exception as e:  # noqa: BLE001
            logger.debug("better copy for %s skipped: %s", getattr(track, 'ratingKey', None), e)
        if swap is not None:
            logger.info("Playlist uses a better copy of '%s' (%s instead of %s)",
                        getattr(track, 'title', ''), getattr(swap, 'ratingKey', ''),
                        getattr(track, 'ratingKey', ''))
        out.append(swap if swap is not None else track)
    return out


def _settle_on_server(matched, server_type: str, media_client, say=None, stop=None) -> None:
    """what each match is on the server right now, put on the match itself,
    since the write, the readback and the review all read it there.

    the better copy of a recording takes the place of the matched one (#2679,
    opt-in). it used to be swapped in for the write alone: the readback then
    looked for the other id, called every such song missing from the server,
    and the playlist was synced again at every run. and an id the server
    doesn't know any more becomes the one it has for that file now: a renamed
    or moved file is a new song to Jellyfin (core/library/live_ids.py)."""
    placed = [result for result in matched if result.plex_track is not None]
    better = _prefer_better_copies([result.plex_track for result in placed], server_type, media_client)
    for result, track in zip(placed, better, strict=True):
        result.plex_track = track
    from core.library.live_ids import find_live_ids
    live = find_live_ids(media_client, server_type, [result.plex_track for result in placed],
                         say=say, stop=stop)
    for position, server_id in live.items():
        placed[position].plex_track = _ServerTrackRef(server_id, placed[position].plex_track)


class _ServerTrackRef:
    """a db-backed server's playlist entry: its own id, the song's names"""

    def __init__(self, server_id, like):
        self.ratingKey = server_id
        self.id = server_id
        self.title = getattr(like, 'title', '')
        self.artist = getattr(like, 'artist', '')
        self.album = getattr(like, 'album', '')


def _plex_track_file(plex_track) -> str:
    """Best-effort file path of a live Plex track object (media[0].parts[0].file)."""
    try:
        return plex_track.media[0].parts[0].file or ''
    except Exception:
        return ''


def _dedupe_by_rating_key(tracks: list) -> list:
    """Drop repeated media-server tracks (same ratingKey), preserving first-seen
    order. The same library track can match more than one source entry (or appear
    twice in the source), and pushing the dupes made reconcile/replace re-add the
    track every sync — part of the #905 doubling. The sync dispatch MUST send this
    deduped list, not the raw matched list."""
    seen = set()
    out = []
    for t in tracks:
        key = getattr(t, 'ratingKey', None)
        if key is None or key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def _fold_matches_by_rating_key(matched: list) -> tuple:
    """Same rule as _dedupe_by_rating_key, run over MatchResults so the sync
    can SAY which source entries collapsed. Returns (kept_match_results,
    folds) where folds is [(dropped_match_result, keeper_match_result)].

    nanomite's 1582 Deezer favourites synced as a 1288-track Navidrome playlist
    and nothing on screen or in the log said where the other 294 went: the
    dedupe count was logged, the pairs were not, and the review listed every
    one of them as found. A fold is either a favourite he owns once in several
    editions (fine) or the matcher landing two different songs on one file
    (not fine) - the pairs are the only way to tell which."""
    first_by_key: dict = {}
    kept = []
    folds = []
    for mr in matched:
        t = mr.plex_track
        key = getattr(t, 'ratingKey', None) if t is not None else None
        if key is None:
            continue
        keeper = first_by_key.get(key)
        if keeper is None:
            first_by_key[key] = mr
            kept.append(mr)
        else:
            folds.append((mr, keeper))
    return kept, folds


class NotOnServerTrack:
    """a match the library has and the media server doesn't know yet (#2235).

    no ratingKey, so nothing is sent for it: the dedupe skips it and the
    readback reports it not_on_server. the title is kept for the review, and
    the library row so the server can be asked for that very file before the
    write (core/library/live_ids.py)."""

    def __init__(self, db_track):
        self.ratingKey = None
        self.id = None
        row_id = getattr(db_track, 'id', None)
        # with no server id the track object carries its library row's id
        self.library_row_id = (
            row_id if isinstance(row_id, int) and getattr(db_track, 'server_id_known', None) is False
            else None)
        self.title = getattr(db_track, 'title', '') or ''
        self.artist = getattr(db_track, 'track_artist', None) or getattr(db_track, 'artist_name', '') or ''
        self.album = getattr(db_track, 'album_title', '') or ''


def _source_label(spotify_track) -> str:
    artists = getattr(spotify_track, 'artists', None) or []
    artist = _artist_name(artists[0]) if artists else ''
    title = getattr(spotify_track, 'name', '') or ''
    return f"{artist} - {title}" if artist else title


# the profile a sync runs AS, scoped to the task running it. it was an
# attribute on the one shared PlaylistSyncService, and the sync pool runs
# three playlists at once: profile 2's sync set it, profile 3's overwrote it
# a moment later, and profile 2's library selection and wishlist adds went
# out under profile 3. a ContextVar set inside sync_playlist is visible to
# every await below it in that task and to nothing else.
_sync_profile_id: "contextvars.ContextVar[Optional[int]]" = contextvars.ContextVar(
    "sync_profile_id", default=None)

# a sync the user clicked for, not a scheduled one. its wishlist adds are
# user adds, so a track they once removed from the wishlist comes back
# instead of sitting on the ignore-list (#1603). task-scoped for the same
# reason as _sync_profile_id.
_sync_user_initiated: "contextvars.ContextVar[bool]" = contextvars.ContextVar(
    "sync_user_initiated", default=False)
_sync_is_request_list: "contextvars.ContextVar[bool]" = contextvars.ContextVar(
    "sync_is_request_list", default=False)
_sync_auto_remove_fulfilled: "contextvars.ContextVar[bool]" = contextvars.ContextVar(
    "sync_auto_remove_fulfilled", default=False)

# the sync ids a mirrored playlist syncs under. bare digits don't count: a
# deezer playlist id is all digits and would land on a random mirror
_MIRROR_SYNC_ID_RE = re.compile(r'^(?:auto_mirror_|mirrored_|youtube_mirrored_)(\d+)$')


def _request_list_row(playlist_id) -> Optional[Dict[str, Any]]:
    """the mirror behind a sync id when it's a request list, else None.

    the row is the truth. every entry point used to pass the flag along by
    hand, and one that forgot built a server playlist for a request list."""
    m = _MIRROR_SYNC_ID_RE.match(str(playlist_id or '').strip())
    if not m:
        return None
    try:
        from database.music_database import MusicDatabase
        row = MusicDatabase().get_mirrored_playlist(int(m.group(1)))
    except Exception as e:  # noqa: BLE001 - no row means a normal sync
        logger.debug("request list lookup for %s failed: %s", playlist_id, e)
        return None
    return row if row and row.get('is_request_list') else None


def client_for_profile(profile_id, client, server):
    """the media server client acting as the profile's own server user, when
    the profile has one saved (#1265). a view, never a change to the shared
    client. no identity, no profile, a db that will not answer, a client
    without the hook, or a connection that cannot be made = the client as-is
    (the last case is logged: the sync then runs as the app account rather
    than not at all)."""
    if not profile_id or client is None or not callable(getattr(client, 'user_view', None)):
        return client
    try:
        from database.music_database import MusicDatabase
        identity = MusicDatabase().get_profile_server_identity(profile_id, server)
    except Exception as e:
        logger.error(f"Per-profile: could not read {server} identity for profile {profile_id}: {e}")
        return client
    if not identity:
        return client
    label = identity.get('label') or ''
    view = client.user_view(identity)
    if view is None:
        logger.error(f"Per-profile: could not connect to {server} as '{label}' for profile {profile_id}; "
                     f"syncing as the app account")
        return client
    logger.info(f"Per-profile: {server} playlist writes run as '{label}' for profile {profile_id}")
    return view


def navidrome_client_for_profile(profile_id, client):
    """the navidrome client acting as the profile's own user, when the
    profile has one saved. subsonic writes playlists as whoever
    authenticated, so this is what puts a profile's playlist on their
    navidrome user instead of the app account's (#1265). a view, never a
    change to the shared client. no saved login, no profile, or a db that
    will not answer = the client as-is. an own-library profile's view also
    reads its own navidrome library only (#2031)."""
    if not profile_id or client is None:
        return client
    try:
        from database.music_database import MusicDatabase
        db = MusicDatabase()
        login = db.get_profile_navidrome_login(profile_id)
        from core.library_scope import own_navidrome_folder
        folder = own_navidrome_folder(profile_id, db)
    except Exception as e:
        logger.error(f"Per-profile: could not read navidrome login for profile {profile_id}: {e}")
        return client
    if not hasattr(client, 'as_user') or not (login or folder):
        return client
    if folder:
        logger.info(f"Per-profile: navidrome runs as '{login[0] if login else 'the app account'}' "
                    f"in library {folder} for profile {profile_id}")
        return client.as_user(login[0] if login else None, login[1] if login else None,
                              music_folder_id=folder)
    logger.info(f"Per-profile: navidrome playlist writes run as '{login[0]}' for profile {profile_id}")
    return client.as_user(*login)


def jellyfin_client_for_profile(profile_id, client):
    """the jellyfin client acting as the profile's chosen jellyfin user and
    library, when the profile chose one. a view, never a change to the
    shared client: assigning client.user_id on the singleton made every
    other caller that user until the next sync overwrote it (#1265). no
    pick, no profile, or a db that will not answer = the client as-is."""
    if not profile_id or client is None or not hasattr(client, 'as_user'):
        return client
    try:
        from database.music_database import MusicDatabase
        libs = MusicDatabase().get_profile_server_library(profile_id) or {}
    except Exception as e:
        logger.error(f"Per-profile: could not read jellyfin user for profile {profile_id}: {e}")
        return client
    user_id = libs.get('jellyfin_user_id')
    library_id = libs.get('jellyfin_library_id')
    if not user_id and not library_id:
        return client
    logger.info(f"Per-profile: Jellyfin runs as user '{user_id or 'default'}'"
                f"{f' in library {library_id}' if library_id else ''} for profile {profile_id}")
    return client.as_user(user_id, library_id)


def plex_client_for_profile(profile_id, client):
    """the plex client connected as the profile's linked Home user, when it
    has one. plex writes playlists as the connection's token, so this is what
    puts a profile's playlists on their own plex user (#1265). a view with
    its own connection, never a change to the shared client. no link, no
    profile, a db that will not answer, or a connection that cannot be made
    = the client as-is (and the last case is logged: the sync then runs as
    the app account rather than not at all)."""
    if not profile_id or client is None or not hasattr(client, 'as_home_user'):
        return client
    try:
        from database.music_database import MusicDatabase
        link = MusicDatabase().get_profile_plex_home_user(profile_id)
    except Exception as e:
        logger.error(f"Per-profile: could not read plex home user for profile {profile_id}: {e}")
        return client
    if not link:
        return client
    view = client.as_home_user(link['token'], link.get('title') or '')
    if view is None:
        logger.error(f"Per-profile: could not connect to Plex as '{link.get('title')}' for profile {profile_id}; "
                     f"syncing as the app account")
        return client
    logger.info(f"Per-profile: Plex playlist writes run as '{link.get('title')}' for profile {profile_id}")
    return view


def reresolve_manual_match_live_plex(cache_db, media_client, m, *, profile_id,
                                     source_track_id, server_source):
    """Re-resolve a manual match whose stored Plex ratingKey went stale.

    Plex re-keys tracks on a metadata refresh/optimize, and the SoulSync DB id is
    itself that old ratingKey — so until a SoulSync rescan, BOTH the stored
    ``library_track_id`` and the file-path self-heal land on the same dead key and
    ``fetchItem`` 404s. The only live source of truth is Plex, so search it by the
    matched track's metadata, disambiguate by the stored file path (so the user's
    EXACT chosen track wins when several versions exist), heal the stored id, and
    return the current live Plex track. Best-effort: returns the live track or
    None, never raises — a manual match must never be dropped on a transient miss.
    """
    try:
        title = (m.get('source_title') or '').strip()
        artist = (m.get('source_artist') or '').strip()
        file_path = (m.get('library_file_path') or '').strip()
        if not title:
            return None
        results = media_client.search_tracks(title, artist, limit=15) or []
        if not results:
            return None

        import os as _os
        want_base = _os.path.basename(file_path.replace('\\', '/')) if file_path else ''
        chosen = None
        if want_base:
            for t in results:
                live = getattr(t, '_original_plex_track', None)
                p = _plex_track_file(live) if live is not None else ''
                if p and _os.path.basename(p.replace('\\', '/')) == want_base:
                    chosen = t
                    break
        if chosen is None:
            # an exact soundcloud upload is only ever its own file: the top
            # search hit is a track with the same names, so the match stands
            # and this sync just doesn't find it
            from core.wishlist.soundcloud_exact import is_exact_id
            if is_exact_id(str(source_track_id)):
                return None
            chosen = results[0]   # search_tracks already ranks artist→title; best effort
        live = getattr(chosen, '_original_plex_track', None)
        if live is None or not hasattr(live, 'ratingKey'):
            return None

        # Heal the stored id (+ the cache, done by the caller) so the next sync is
        # fast and doesn't repeat the live search.
        try:
            cache_db.save_manual_library_match(
                profile_id, m.get('source') or 'spotify', str(source_track_id), str(live.ratingKey),
                source_title=m.get('source_title'), source_artist=m.get('source_artist'),
                source_album=m.get('source_album'),
                server_source=server_source,
                library_file_path=file_path or _plex_track_file(live),
                library_track_id_kind='server',
            )
        except Exception as _heal_err:
            logger.debug("manual-match heal (save) failed: %s", _heal_err)
        return live
    except Exception:
        return None


def rescue_stale_plex_track(media_client, db_track, artist_name):
    """A fuzzy db match whose stored ratingKey went stale (Plex re-keys tracks
    on a metadata refresh/optimize, and SoulSync's db id IS that old key).

    Same recipe as the manual-match self-heal: search live Plex by the matched
    track's metadata, prefer the exact file (basename of the db track's stored
    path) when several versions exist, and return the live Plex object or
    None. Best-effort — never raises; a miss just leaves the track unmatched
    exactly as before (#1047)."""
    try:
        # db_track is a db row object; a dict-shaped row carries the same
        # fields as keys (#1885's provider helper tolerates both shapes).
        def _row_text(name):
            value = (db_track.get(name, '') if isinstance(db_track, dict)
                     else getattr(db_track, name, ''))
            return value.strip() if isinstance(value, str) else ''
        title = _row_text('title')
        if not title:
            return None
        results = media_client.search_tracks(title, artist_name or '', limit=15) or []
        if not results:
            return None

        import os as _os
        file_path = _row_text('file_path')
        want_base = _os.path.basename(file_path.replace('\\', '/')) if file_path else ''
        chosen = None
        if want_base:
            for t in results:
                live = getattr(t, '_original_plex_track', None)
                p = _plex_track_file(live) if live is not None else ''
                if p and _os.path.basename(p.replace('\\', '/')) == want_base:
                    chosen = t
                    break
        if chosen is None:
            chosen = results[0]   # search_tracks ranks artist→title; best effort
        live = getattr(chosen, '_original_plex_track', None)
        if live is None or not hasattr(live, 'ratingKey'):
            return None
        return live
    except Exception:
        return None


@dataclass
class SyncResult:
    playlist_name: str
    total_tracks: int
    matched_tracks: int
    synced_tracks: int
    downloaded_tracks: int
    failed_tracks: int
    sync_time: datetime
    errors: List[str]
    wishlist_added_count: int = 0
    match_details: list = None  # Per-track match data for sync history
    # source entries that resolved to a library track already on the playlist
    # (synced_tracks + duplicate_tracks == matched_tracks)
    duplicate_tracks: int = 0
    # matched tracks the server playlist doesn't hold after the write, read
    # back from the server (#2235). they are in the library, not on the playlist
    unplaced_tracks: int = 0

    @property
    def success_rate(self) -> float:
        if self.total_tracks == 0:
            return 0.0
        return (self.synced_tracks / self.total_tracks) * 100

@dataclass
class SyncProgress:
    current_step: str
    current_track: str
    progress: float
    total_steps: int
    current_step_number: int
    # Add detailed track stats for UI updates
    total_tracks: int = 0
    matched_tracks: int = 0
    failed_tracks: int = 0
    duplicate_tracks: int = 0
    synced_tracks: int = 0

class PlaylistSyncService:
    def __init__(self, spotify_client: SpotifyClient, download_orchestrator: DownloadOrchestrator, media_server_engine=None):
        """Initialize the sync service.

        ``media_server_engine`` is the central MediaServerEngine that owns
        the per-server clients (Plex / Jellyfin / Navidrome / SoulSync).
        Replaces the legacy per-server kwargs (plex_client / jellyfin_client
        / navidrome_client) — all media-server access now goes through
        ``self._engine.client(name)`` so swapping the active server doesn't
        need a service rebuild.

        ``download_orchestrator`` (formerly ``soulseek_client``) is the
        DownloadOrchestrator that owns the per-source download clients —
        rename + retype landed via the download refactor PR.
        """
        self.spotify_client = spotify_client
        self._engine = media_server_engine
        self.download_orchestrator = download_orchestrator
        self.progress_callbacks = {}  # Playlist-specific progress callbacks
        self.syncing_playlists = set()  # Track multiple syncing playlists
        self._cancelled = False
        self._cancelled_playlists = set()  # Per-playlist cancellation set
        self.matching_engine = MusicMatchingEngine()

    def _media_client(self, name: str):
        """Resolve a per-server client through the engine, or None when the
        engine isn't wired (defensive — every production path passes one)."""
        if self._engine is None:
            return None
        return self._engine.client(name)

    def _get_active_media_client(self, profile_id=None):
        """Get the active media client based on config settings.

        If profile_id is provided (or the running sync_playlist set one),
        and that profile has a custom library selection, sets the library on
        the client before returning.
        """
        profile_id = profile_id or _sync_profile_id.get()
        try:
            from core.settings import config_manager
            active_server = config_manager.get_active_media_server()

            if active_server == "jellyfin":
                client = self._media_client('jellyfin')
                if not client:
                    logger.error("Jellyfin client not provided to sync service")
                    return None, "jellyfin"
                if profile_id:
                    client = jellyfin_client_for_profile(profile_id, client)
                return client, "jellyfin"
            elif active_server == "navidrome":
                client = self._media_client('navidrome')
                if not client:
                    logger.error("Navidrome client not provided to sync service")
                    return None, "navidrome"
                if profile_id:
                    client = self._navidrome_client_for_profile(profile_id, client)
                return client, "navidrome"
            elif active_server == "soulsync":
                client = self._media_client('soulsync')
                if not client:
                    logger.error("SoulSync library client not provided to sync service")
                    return None, "soulsync"
                return client, "soulsync"
            elif active_server and active_server != "plex":
                # music assistant and any server added later: by its registered
                # name. it used to fall through to plex, so a music assistant
                # sync logged "syncing to PLEX" and failed (#2111)
                client = self._media_client(active_server)
                if not client:
                    logger.error("%s client not provided to sync service", active_server)
                    return None, active_server
                return client, active_server
            else:  # Default to Plex
                client = self._media_client('plex')
                if profile_id and client:
                    client = plex_client_for_profile(profile_id, client)
                    client = self._apply_profile_library(profile_id, 'plex', client) or client
                return client, "plex"
        except Exception as e:
            logger.error(f"Error determining active media server: {e}")
            return self._media_client('plex'), "plex"  # Fallback to Plex
    
    def _navidrome_client_for_profile(self, profile_id, client):
        return navidrome_client_for_profile(profile_id, client)

    def _apply_profile_library(self, profile_id, server_type, client):
        """Apply per-profile library selection to a media client if configured."""
        try:
            from database.music_database import MusicDatabase
            db = MusicDatabase()
            libs = db.get_profile_server_library(profile_id)
            if not libs:
                return

            if server_type == 'plex' and libs.get('plex_library_id'):
                lib_name = libs['plex_library_id']
                from core.plex_client import PlexUserView
                if not isinstance(client, PlexUserView):
                    if not client.ensure_connection():
                        return client
                    client = PlexUserView(client, client.server, str(profile_id))
                if hasattr(client, 'set_music_library_by_name'):
                    client.set_music_library_by_name(lib_name)
                    logger.info(f"Per-profile: set Plex library to '{lib_name}' for profile {profile_id}")
            # Jellyfin uses jellyfin_client_for_profile; never mutate the shared client.
            return client
        except Exception as e:
            logger.debug(f"Error applying profile library for profile {profile_id}: {e}")

    @property
    def is_syncing(self):
        """Check if any playlist is currently syncing"""
        return len(self.syncing_playlists) > 0
    
    def set_progress_callback(self, callback, playlist_name=None):
        """Set progress callback for specific playlist or global if no playlist specified"""
        if playlist_name:
            self.progress_callbacks[playlist_name] = callback
        else:
            # Legacy support - set for all current syncing playlists
            for playlist in self.syncing_playlists:
                self.progress_callbacks[playlist] = callback
    
    def clear_progress_callback(self, playlist_name):
        """Clear progress callback for specific playlist"""
        if playlist_name in self.progress_callbacks:
            del self.progress_callbacks[playlist_name]
    
    def cancel_sync(self, playlist_name: Optional[str] = None):
        """Cancel the current sync operation for a specific playlist or all syncing playlists"""
        if not hasattr(self, '_cancelled_playlists'):
            self._cancelled_playlists = set()
        if playlist_name:
            logger.info(f"PlaylistSyncService.cancel_sync() called for playlist: {playlist_name}")
            self._cancelled_playlists.add(playlist_name)
        else:
            logger.info("PlaylistSyncService.cancel_sync() called - setting cancellation flag for all playlists")
            self._cancelled = True
            for pl in list(getattr(self, 'syncing_playlists', [])):
                self._cancelled_playlists.add(pl)

    def _is_cancelled(self, playlist_name: str) -> bool:
        """Check whether a sync for playlist_name has been cancelled."""
        cancelled = getattr(self, '_cancelled_playlists', None)
        if cancelled and playlist_name in cancelled:
            return True
        return bool(getattr(self, '_cancelled', False))
    
    def _update_progress(self, playlist_name: str, step: str, track: str, progress: float, total_steps: int, current_step: int, 
                        total_tracks: int = 0, matched_tracks: int = 0, failed_tracks: int = 0,
                        duplicate_tracks: int = 0, synced_tracks: int = 0):
        # Send progress update to the specific playlist's callback
        callback = self.progress_callbacks.get(playlist_name)
        if callback:
            callback(SyncProgress(
                current_step=step,
                current_track=track,
                progress=progress,
                total_steps=total_steps,
                current_step_number=current_step,
                total_tracks=total_tracks,
                matched_tracks=matched_tracks,
                failed_tracks=failed_tracks,
                duplicate_tracks=duplicate_tracks,
                synced_tracks=synced_tracks,
            ))
    
    def _reconcile_or_replace(self, client, playlist_name: str, tracks,
                                playlist_id: Optional[str] = None) -> bool:
        """Reconcile mode (#792): edit the playlist in place (add/remove delta,
        preserving its image + description + identity). If the client lacks
        reconcile or it fails, fall back to the destructive replace so the sync
        still succeeds — logged loudly so a failing in-place edit is diagnosable.

        ``playlist_id`` is Navidrome-only (#1289 item 6): a validated stored
        server playlist ID the sync follows instead of resolving by name. It
        is only ever passed for the Navidrome client, whose write methods
        accept it — Plex/Jellyfin keep their existing signatures.
        """
        fn = getattr(client, 'reconcile_playlist', None)
        # only a client that follows a playlist by id is ever handed one
        id_kw = {'playlist_id': playlist_id} if playlist_id is not None else {}
        if fn is None:
            return client.update_playlist(playlist_name, tracks, **id_kw)
        from core.navidrome_client import NavidromeClient
        if isinstance(client, NavidromeClient):
            # A refused/failed Navidrome write must not trigger another destructive attempt.
            try:
                return bool(fn(playlist_name, tracks, playlist_id=playlist_id))
            except Exception as exc:
                logger.error("Navidrome reconcile failed for %r: %s", playlist_name, exc)
                return False
        try:
            if fn(playlist_name, tracks, **id_kw):
                return True
            if isinstance(getattr(client, 'last_playlist_write_refusal', None), str):
                # the client kept the playlist on purpose: a replace would
                # only run into the same thing, or empty it (#2334)
                return False
            logger.warning(
                "Reconcile sync failed for '%s' — falling back to replace "
                "(playlist will be recreated this once)", playlist_name)
        except Exception as e:
            logger.warning(
                "Reconcile sync errored for '%s' (%s) — falling back to replace", playlist_name, e)
        return client.update_playlist(playlist_name, tracks, **id_kw)

    def _align_own_playlist(self, playlist, server_type, media_client, tracks,
                            profile_id, server_playlist_id=None, curated=False) -> str:
        """after a reconcile, the server playlist gets the playlist's order
        too: your own, and a mirror's (its source's). a curated mirror's
        (#2506) after an append too, and songs added on the server keep their
        place there. never fails the sync."""
        from core.sync.playlist_order import align_after_sync, follows_its_order
        if not follows_its_order(getattr(playlist, 'id', ''), profile_id):
            return 'skipped'
        desired = [str(getattr(t, 'ratingKey', '') or '') for t in tracks or []]
        return align_after_sync(server_type, media_client, playlist.name, desired,
                                playlist_id=server_playlist_id, extras_in_place=curated)

    def _resolve_mirrored_server_playlist_id(
        self,
        playlist,
        server_type: str,
        media_client,
        profile_id,
    ) -> Optional[str]:
        """#1289 item 6 (read-half): resolve the server playlist ID for a
        mirrored playlist sync.

        Returns the server playlist ID the sync should write to, or None when
        the legacy name-match / create path should run. Navidrome-only for
        now — other server types always return None (their clients grow the
        same surface in a later pass). Never raises.
        """
        try:
            from core.sync.mirrored_server_link import resolve_sync_server_playlist_id
        except Exception as e:  # noqa: BLE001 - link is best-effort
            logger.debug("server-link unavailable: %s", e)
            return None
        return resolve_sync_server_playlist_id(
            playlist_id=getattr(playlist, 'id', ''),
            playlist_name=getattr(playlist, 'name', '') or '',
            server_type=server_type,
            media_client=media_client,
            profile_id=profile_id,
        )

    async def sync_playlist(self, playlist: SpotifyPlaylist, download_missing: bool = False, profile_id: int = None, sync_mode: str = 'replace',
                            user_initiated: bool = False, is_request_list: bool = False, auto_remove_fulfilled: bool = False) -> SyncResult:
        # scoped to this task, not the shared instance (see _sync_profile_id).
        # the library scope rides along: "do we own this" is answered through
        # the profile's library, not the app account's (#1199)
        from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
        _profile_token = _sync_profile_id.set(profile_id)
        _user_token = _sync_user_initiated.set(bool(user_initiated))
        _req_token = _sync_is_request_list.set(bool(is_request_list))
        _rm_token = _sync_auto_remove_fulfilled.set(bool(auto_remove_fulfilled))
        _scope_token = set_library_scope(library_scope_for_profile(profile_id))
        try:
            return await self._sync_playlist(playlist, download_missing, profile_id, sync_mode)
        finally:
            reset_library_scope(_scope_token)
            _sync_auto_remove_fulfilled.reset(_rm_token)
            _sync_is_request_list.reset(_req_token)
            _sync_user_initiated.reset(_user_token)
            _sync_profile_id.reset(_profile_token)

    async def _sync_playlist(self, playlist: SpotifyPlaylist, download_missing: bool, profile_id, sync_mode: str,
                             is_request_list: bool = None, auto_remove_fulfilled: bool = None) -> SyncResult:
        if is_request_list is None:
            is_request_list = _sync_is_request_list.get()
        if auto_remove_fulfilled is None:
            auto_remove_fulfilled = _sync_auto_remove_fulfilled.get()
        request_row = await run_blocking(_request_list_row, getattr(playlist, 'id', None))
        if request_row:
            is_request_list = True
            auto_remove_fulfilled = bool(request_row.get('auto_remove_fulfilled'))
        # Check if THIS specific playlist is already syncing
        syncing = getattr(self, 'syncing_playlists', None)
        if syncing is None:
            self.syncing_playlists = set()
            syncing = self.syncing_playlists
        if playlist.name in syncing:
            logger.warning(f"Sync already in progress for playlist: {playlist.name}")
            return SyncResult(
                playlist_name=playlist.name,
                total_tracks=0,
                matched_tracks=0,
                synced_tracks=0,
                downloaded_tracks=0,
                failed_tracks=0,
                sync_time=datetime.now(),
                errors=[f"Sync already in progress for playlist: {playlist.name}"]
            )
        
        # Add this playlist to syncing set
        syncing.add(playlist.name)
        if hasattr(self, '_cancelled_playlists'):
            self._cancelled_playlists.discard(playlist.name)
        errors = []
        
        try:
            logger.info(f"Starting sync for playlist: {playlist.name}")
            
            if self._is_cancelled(playlist.name):
                return self._create_error_result(playlist.name, ["Sync cancelled"])
            
            # Skip fetching playlist since we already have it
            self._update_progress(playlist.name, "Preparing playlist sync", "", 10, 5, 1)
            
            if not playlist.tracks:
                errors.append(f"Playlist '{playlist.name}' has no tracks")
                return self._create_error_result(playlist.name, errors)
            
            if self._is_cancelled(playlist.name):
                return self._create_error_result(playlist.name, ["Sync cancelled"])
            
            total_tracks = len(playlist.tracks)
            media_client, server_type = self._get_active_media_client()
            self._update_progress(playlist.name, f"Matching tracks against {server_type.title()} library", "", 20, 5, 2, total_tracks=total_tracks)

            # Empty dict (not None) signals pooling is enabled for this sync;
            # entries are filled lazily by `_find_track_in_media_server` so warm
            # caches pay zero pool cost.
            candidate_pool: Dict[str, list] = {}

            # Use the same robust matching approach as "Download Missing Tracks"
            match_results = []
            for i, track in enumerate(playlist.tracks):
                if self._is_cancelled(playlist.name):
                    return self._create_error_result(playlist.name, ["Sync cancelled"])

                # Update progress for each track
                progress_percent = 20 + (40 * (i + 1) / total_tracks)  # 20-60% for matching
                if track.artists:
                    current_track_name = f"{_artist_name(track.artists[0]) or 'Unknown'} - {track.name}"
                else:
                    current_track_name = track.name
                self._update_progress(playlist.name, "Matching tracks", current_track_name, progress_percent, 5, 2,
                                    total_tracks=total_tracks,
                                    matched_tracks=len([r for r in match_results if r.is_match]),
                                    failed_tracks=len([r for r in match_results if not r.is_match]))

                # Use the robust search approach
                plex_match, confidence = await self._find_track_in_media_server(track, candidate_pool=candidate_pool)
                
                match_result = MatchResult(
                    spotify_track=track,
                    plex_track=plex_match,
                    confidence=confidence,
                    match_type="robust_search" if plex_match else "no_match",
                    # The finder accepts db matches at 0.7 (the app-wide "you
                    # own this" bar) — is_match must agree, or the 0.70-0.79
                    # band is wishlisted AND left off the playlist (#1047).
                    match_threshold=0.7,
                )
                match_results.append(match_result)
            
            unmatched_tracks = [r for r in match_results if not r.is_match]
            if unmatched_tracks:
                self._update_progress(playlist.name, "Checking the library again", "", 60, 5, 3,
                                    total_tracks=total_tracks,
                                    matched_tracks=len(match_results) - len(unmatched_tracks),
                                    failed_tracks=len(unmatched_tracks))
                await run_blocking(self._place_owned, playlist, unmatched_tracks, media_client, server_type)

            matched_tracks = [r for r in match_results if r.is_match]
            unmatched_tracks = [r for r in match_results if not r.is_match]
            
            logger.info(f"Found {len(matched_tracks)} matches out of {len(playlist.tracks)} tracks")
            
            
            if self._is_cancelled(playlist.name):
                return self._create_error_result(playlist.name, ["Sync cancelled"])
            
            # Update progress with match results
            self._update_progress(playlist.name, "Matching completed", "", 60, 5, 3, 
                                total_tracks=total_tracks, 
                                matched_tracks=len(matched_tracks), 
                                failed_tracks=len(unmatched_tracks))
            
            downloaded_tracks = 0
            if download_missing and unmatched_tracks:
                if self._is_cancelled(playlist.name):
                    return self._create_error_result(playlist.name, ["Sync cancelled"])
                self._update_progress(playlist.name, "Downloading missing tracks", "", 70, 5, 4, 
                                    total_tracks=total_tracks,
                                    matched_tracks=len(matched_tracks),
                                    failed_tracks=len(unmatched_tracks))
                downloaded_tracks = await self._download_missing_tracks(unmatched_tracks)
            
            if self._is_cancelled(playlist.name):
                return self._create_error_result(playlist.name, ["Sync cancelled"])
            
            media_client, server_type = self._get_active_media_client()
            unmatched_count = len(unmatched_tracks)

            # SoulSync standalone has no server playlists — only library match +
            # wishlist for missing files. Previously we fell through to Plex here,
            # showed "Creating/updating Plex playlist", playlist write failed, and
            # failed_tracks was computed as total - 0 synced (= entire playlist).
            folds = []
            # MatchResults (by identity) the server write proves are no
            # longer on the server (#1754); filled in the write branch below
            # and read back when the per-track history details are built.
            server_missing_results: set = set()
            # what the server playlist really holds after the write (#2235):
            # MatchResults (by identity) the server doesn't hold, and whether
            # the playlist could be read back at all (None = no answer)
            unplaced_results: set = set()
            placement_known = False
            if is_request_list or server_type == 'soulsync':
                step_title = "Request list: library check complete" if is_request_list else "Standalone: library check complete"
                self._update_progress(
                    playlist.name,
                    step_title,
                    "",
                    80, 5, 4,
                    total_tracks=total_tracks,
                    matched_tracks=len(matched_tracks),
                    failed_tracks=unmatched_count,
                )
                sync_success = True
                synced_tracks = len(matched_tracks)
                failed_tracks = unmatched_count
                logger.info(
                    f"{'Request list' if is_request_list else 'Standalone'} playlist sync '{playlist.name}': "
                    f"{len(matched_tracks)} in library, {unmatched_count} missing"
                )
                if is_request_list and auto_remove_fulfilled and matched_tracks and request_row:
                    # db reads and spotify calls: off the shared loop
                    try:
                        await run_blocking(
                            self._handle_request_list_spotify_removal,
                            request_row, matched_tracks, profile_id)
                    except Exception as rm_err:
                        logger.warning(f"Failed to auto-remove fulfilled tracks from Spotify: {rm_err}")
            else:
                self._update_progress(
                    playlist.name,
                    f"Creating/updating {server_type.title()} playlist",
                    "",
                    80, 5, 4,
                    total_tracks=total_tracks,
                    matched_tracks=len(matched_tracks),
                    failed_tracks=unmatched_count,
                )

                def _looking_up(count):
                    self._update_progress(
                        playlist.name,
                        f"Finding {count} song{'' if count == 1 else 's'} on {server_type.title()} again",
                        "", 78, 5, 4,
                        total_tracks=total_tracks,
                        matched_tracks=len(matched_tracks),
                        failed_tracks=unmatched_count,
                    )

                await run_blocking(lambda: _settle_on_server(
                    matched_tracks, server_type, media_client, say=_looking_up,
                    stop=lambda: self._is_cancelled(playlist.name)))

                # Get the actual media server track objects
                media_tracks = [r.plex_track for r in matched_tracks if r.plex_track]
                logger.info(f"Creating playlist with {len(media_tracks)} matched tracks")

                # Validate that all tracks have proper ratingKey attributes for playlist creation
                valid_tracks = []
                for i, track in enumerate(media_tracks):
                    if track and hasattr(track, 'ratingKey'):
                        valid_tracks.append(track)
                        logger.debug(f"Track {i+1} valid for playlist: '{track.title}' (ratingKey: {track.ratingKey})")
                    else:
                        logger.warning(
                            f"Track {i+1} invalid for playlist: {track} "
                            f"(type: {type(track)}, has ratingKey: {hasattr(track, 'ratingKey') if track else 'N/A'})"
                        )

                logger.info(
                    f"Playlist validation: {len(valid_tracks)}/{len(media_tracks)} tracks are valid "
                    f"{server_type.title()} objects with ratingKeys"
                )

                # Deduplicate by ratingKey — media servers silently drop duplicates,
                # and pushing dupes made every sync re-add the same track (#905). The
                # dispatch below sends THIS deduped list, never the raw `valid_tracks`.
                plex_tracks = _dedupe_by_rating_key(valid_tracks)
                _kept, folds = _fold_matches_by_rating_key(
                    [r for r in matched_tracks if r.plex_track is not None and hasattr(r.plex_track, 'ratingKey')])
                for dropped, keeper in folds:
                    # one line per fold, INFO: this is the evidence a "my playlist
                    # is 300 tracks short" report needs, and it costs nothing
                    lib = dropped.plex_track
                    logger.info(
                        "[Sync fold] '%s' -> library #%s '%s' by '%s' (already on the playlist via '%s', confidence %.2f)",
                        _source_label(dropped.spotify_track), getattr(lib, 'ratingKey', '?'),
                        getattr(lib, 'title', ''), getattr(lib, 'artist', '') or '',
                        _source_label(keeper.spotify_track), dropped.confidence,
                    )
                _keyed = [t for t in valid_tracks if getattr(t, 'ratingKey', None) is not None]
                if len(plex_tracks) < len(_keyed):
                    logger.info(
                        f"Deduplicated {len(_keyed) - len(plex_tracks)} duplicate ratingKeys "
                        f"({len(_keyed)} → {len(plex_tracks)} tracks)"
                    )

                # Server IDs the playlist write's guard dropped as no
                # longer on the server (#1754); the write dispatch below
                # fills this from its in-thread readback.
                _write_skipped_ids: list = []
                _navidrome_id_kw: dict = {}
                # why the server playlist was kept as it was, when it was (#2334)
                _kept_reason: list = []
                if not media_client:
                    logger.error("No active media client available for playlist sync")
                    sync_success = False
                elif not plex_tracks and media_client.is_connected():
                    # nothing the server can take: no match at all, or only
                    # matches the server has no id for yet (#2235). either
                    # way an existing playlist must not be emptied
                    # #1543: a zero-match scan must not wipe an EXISTING
                    # server playlist — but a brand-new mirror has no server
                    # playlist yet, and the first pipeline run should leave
                    # one on the server. Only a mirror (strict prefixed sync
                    # id) with no resolvable server playlist gets an empty
                    # one created; everything else keeps the legacy skip.
                    # Navidrome-only; other servers keep the legacy skip.
                    from core.sync.mirrored_server_link import (
                        mirrored_pk_from_sync_id,
                    )
                    _is_mirror = mirrored_pk_from_sync_id(
                        getattr(playlist, 'id', '')) is not None
                    _mirror_server_id = (
                        self._resolve_mirrored_server_playlist_id(
                            playlist, server_type, media_client, profile_id)
                        if server_type == 'navidrome' and _is_mirror
                        else 'legacy'
                    )
                    if _mirror_server_id is None:
                        logger.info(
                            "No library matches for %r and no server playlist "
                            "exists; creating an empty one", playlist.name)
                        def _create_empty():
                            # a guarded write like any other: it resets
                            # the guard's drop record, so it takes the
                            # same write lock as a sync dispatch (#1754)
                            with _playlist_write_lock(server_type):
                                return media_client.create_playlist(
                                    playlist.name, [])
                        _created = await run_blocking(_create_empty)
                        if _created:
                            # Link it so the next sync follows the server ID.
                            self._resolve_mirrored_server_playlist_id(
                                playlist, server_type, media_client, profile_id)
                            sync_success = True
                        else:
                            logger.error(
                                "Failed to create empty server playlist for %r",
                                playlist.name)
                            sync_success = False
                    else:
                        # There is nothing safe to write, but these missing tracks
                        # still need the wishlist step below. Never empty an existing
                        # playlist just because this scan found no matches.
                        logger.info("No library matches for %r; keeping the server playlist and processing missing tracks", playlist.name)
                        sync_success = True
                else:
                    logger.info(
                        f"Syncing playlist '{playlist.name}' to {server_type.upper()} server "
                        f"(mode: {sync_mode})"
                    )
                    # #1289 item 6 (read-half): a mirrored playlist that already
                    # resolved its server playlist follows the stored server
                    # ID silently — a server-side rename no longer orphans it
                    # into a duplicate. Navidrome-first: other server types
                    # keep the legacy name-match.
                    server_playlist_id = self._resolve_mirrored_server_playlist_id(
                        playlist, server_type, media_client, profile_id)
                    # media server calls block, keep them off the shared loop.
                    # Only the Navidrome client accepts playlist_id; Plex /
                    # Jellyfin keep their existing signatures.
                    from core.sync.mirrored_server_link import follows_by_id
                    _navidrome_id_kw = (
                        {'playlist_id': server_playlist_id}
                        if follows_by_id(server_type) and server_playlist_id is not None
                        else {}
                    )
                    # what each source track matched, so append can drop an
                    # old wrong match the right track replaced (#1801)
                    _append_kw = (
                        {'source_hints': [
                            (getattr(r.spotify_track, 'name', ''),
                             [_artist_name(a) for a in
                              (getattr(r.spotify_track, 'artists', None) or [])],
                             str(getattr(r.plex_track, 'ratingKey', '') or ''))
                            for r in matched_tracks if r.plex_track is not None]}
                        if server_type == 'navidrome' else {}
                    )
                    def _dispatch_write():
                        # The guard's drop record is read back in this same
                        # thread, under the write lock, so a concurrent
                        # sync's write cannot reset or replace it between
                        # this write and its readback (#1754).
                        from core.sync.playlist_order import is_curated_mirror
                        _curated = is_curated_mirror(getattr(playlist, 'id', ''), profile_id)
                        with _playlist_write_lock(server_type):
                            if sync_mode == 'append':
                                ok = media_client.append_to_playlist(
                                    playlist.name, plex_tracks, **_navidrome_id_kw,
                                    **_append_kw)
                                if ok and _curated:
                                    # append adds a late match at the end: a
                                    # curated mirror puts it in its place (#2506)
                                    self._align_own_playlist(
                                        playlist, server_type, media_client, plex_tracks,
                                        profile_id, server_playlist_id, curated=True)
                            elif sync_mode == 'reconcile' or (_curated and sync_mode == 'replace'):
                                # a curated mirror's replace is a reconcile: the
                                # same songs in the same order, but the server
                                # playlist keeps its identity and artwork (#2506)
                                ok = self._reconcile_or_replace(
                                    media_client, playlist.name, plex_tracks,
                                    **_navidrome_id_kw)
                                if ok:
                                    # reconcile only adds and removes: your own
                                    # playlist's order goes to the server too (#2374)
                                    self._align_own_playlist(
                                        playlist, server_type, media_client, plex_tracks,
                                        profile_id, server_playlist_id, curated=_curated)
                            else:
                                ok = media_client.update_playlist(
                                    playlist.name, plex_tracks, **_navidrome_id_kw)
                            if not ok:
                                # read under the lock, a later write resets it
                                _kept_reason[:] = [getattr(
                                    media_client, 'last_playlist_write_refusal', None)]
                            skipped = getattr(
                                media_client, '_last_validated_write_skipped', None)
                            return bool(ok), (
                                list(skipped)
                                if isinstance(skipped, (list, tuple, set)) else [])
                    sync_success, _write_skipped_ids = await run_blocking(
                        _dispatch_write)

                    if (sync_success and follows_by_id(server_type)
                            and server_playlist_id is None and media_client is not None):
                        # Nothing was linked and the name-match found nothing,
                        # so the write above created the playlist — record its
                        # server ID now so the next sync follows it by ID.
                        self._resolve_mirrored_server_playlist_id(
                            playlist, server_type, media_client, profile_id)

                if sync_success:
                    synced_tracks = len(plex_tracks)
                else:
                    # The write failed, the matching did not. Returning early
                    # here used to report 0 matched for the run (the dashboard
                    # read "0% in library" against 2652 owned) and skipped the
                    # wishlist for every missing track. Keep the counts, record
                    # the failure, and still wishlist what is missing.
                    _why = _kept_reason[0] if _kept_reason else None
                    write_error = (
                        f"{server_type.title()} playlist was not changed: {_why}"
                        if isinstance(_why, str) and _why else
                        f"{server_type.title()} playlist write failed or could not be verified; "
                        "sync is incomplete. Check the server connection and run a library scan."
                    )
                    logger.error("Playlist '%s': %s", playlist.name, write_error)
                    errors.append(write_error)
                    synced_tracks = 0
                # #1754: the Navidrome guard proves some matched tracks'
                # server IDs dead (the file was deleted in review or on
                # the server; its inventory read is verified complete).
                # On append the write still succeeds without them; on
                # replace/reconcile the guard may refuse the write over
                # them. Either way they never reached the playlist, so
                # they are missing, not matched: move them to unmatched
                # so the wishlist step below resurfaces them, stop
                # counting them as matched/synced, and drop the cached
                # pairing — but only a cache row that actually points at
                # the dead ID; a row pointing at a live track (e.g. an
                # ambiguous rekey left the dead ID unresolved while the
                # pairing targets a live copy) is not evidence against
                # that pairing and stays.
                _dead_ids = {str(s) for s in _write_skipped_ids if str(s)}
                if _dead_ids:
                    _dead_results = [
                        r for r in matched_tracks
                        if r.plex_track is not None
                        and str(getattr(r.plex_track, 'ratingKey', '')) in _dead_ids]
                    if _dead_results:
                        _dead_obj_ids = {id(r) for r in _dead_results}
                        server_missing_results.update(_dead_obj_ids)
                        logger.warning(
                            "Playlist '%s': %d matched track(s) are no longer on the "
                            "server and did not reach the playlist; treating them as "
                            "missing so they resurface on the wishlist: %s",
                            playlist.name, len(_dead_results),
                            ", ".join(
                                f"'{getattr(r.plex_track, 'title', '')}' "
                                f"(server id {getattr(r.plex_track, 'ratingKey', '')})"
                                for r in _dead_results[:5]))
                        matched_tracks = [
                            r for r in matched_tracks if id(r) not in _dead_obj_ids]
                        unmatched_tracks = unmatched_tracks + _dead_results
                        unmatched_count = len(unmatched_tracks)
                        if sync_success:
                            synced_tracks -= len({
                                str(getattr(r.plex_track, 'ratingKey', ''))
                                for r in _dead_results})
                        folds = [(d, k) for d, k in folds
                                 if id(d) not in _dead_obj_ids
                                 and id(k) not in _dead_obj_ids]
                        try:
                            from core.sync.match_overrides import (
                                drop_stale_cached_match, match_lookup_ids)
                            from database.music_database import MusicDatabase as _MDB
                            _cache_db = _MDB()
                            for _r in _dead_results:
                                _dead_key = str(
                                    getattr(_r.plex_track, 'ratingKey', ''))
                                for _mid in match_lookup_ids(_r.spotify_track):
                                    # scoped delete: lands only when the
                                    # cached row actually points at the
                                    # dead server track (#1754)
                                    drop_stale_cached_match(
                                        _cache_db, _mid, server_type,
                                        server_track_id=_dead_key)
                        except Exception as _drop_err:  # noqa: BLE001 - bookkeeping
                            logger.warning(
                                "dead-match cache drop failed: %s", _drop_err)
                        # the library row has to go too. only a deep scan
                        # clears rows for songs the server lost, so it stays
                        # behind and the wishlist's owned-track sweep sees it
                        # and pulls the track right back off the wishlist.
                        # same delete the deep scan does.
                        try:
                            from database.music_database import MusicDatabase as _MDB
                            _gone = _MDB().delete_stale_tracks(
                                {str(getattr(r.plex_track, 'ratingKey', ''))
                                 for r in _dead_results}, server_type)
                            if _gone:
                                logger.info(
                                    "Playlist '%s': removed %d library row(s) for "
                                    "songs the server no longer has",
                                    playlist.name, _gone)
                        except Exception as _row_err:  # noqa: BLE001 - bookkeeping
                            logger.warning(
                                "dead library row cleanup failed: %s", _row_err)
                # #2235: read the playlist back. "matched" is soulsync's
                # answer, the playlist is the server's, and jellyfin answers
                # 204 to an add it quietly drops. a mirror read 167 in library
                # against a 149-track jellyfin playlist and nothing said why.
                # a match the server has no id for is known not to be on it
                # even when the write failed, so that part always runs
                if media_client is not None and matched_tracks:
                    unplaced_results, placement_known, synced_tracks = await self._read_back_placement(
                        media_client, server_type, playlist.name,
                        _navidrome_id_kw.get('playlist_id'),
                        matched_tracks, synced_tracks, read_server=sync_success)
                # Not in library (for wishlist), not "total minus playlist size".
                failed_tracks = unmatched_count

            self._update_progress(playlist.name,
                                "Sync completed" if not errors else "Playlist write failed", "", 100, 5, 5,
                                total_tracks=total_tracks,
                                matched_tracks=len(matched_tracks),
                                failed_tracks=failed_tracks,
                                duplicate_tracks=len(folds),
                                synced_tracks=synced_tracks)

            # Auto-add unmatched tracks to wishlist (skip in Wing It mode or if cancelled)
            if self._is_cancelled(playlist.name):
                return self._create_error_result(playlist.name, ["Sync cancelled"])

            wishlist_added_count = 0
            # #1621/#1689: a skipped sync-time wishlist is reported; the owned
            # check still runs so sync history shows current library presence.
            skip_wishlist = getattr(self, '_skip_unmatched_wishlist', False)
            self._drop_skipped_unmatched_wishlist(
                playlist, unmatched_tracks,
                total_tracks=total_tracks, matched_tracks=matched_tracks)
            if unmatched_tracks:
                wishlist_added_count = await run_blocking(
                    self._wishlist_unmatched, playlist, unmatched_tracks,
                    add_to_wishlist=not skip_wishlist)

            # Build per-track match details for sync history
            _match_details = []
            _fold_keepers = {id(dropped): keeper for dropped, keeper in folds}
            for i, mr in enumerate(match_results):
                t = mr.spotify_track
                artists = t.artists if hasattr(t, 'artists') and t.artists else []
                first_artist = artists[0] if artists else ''
                if isinstance(first_artist, dict):
                    first_artist = first_artist.get('name', '')
                album = getattr(t, 'album', '')
                if isinstance(album, dict):
                    album = album.get('name', '')

                # Extract image URL from track's album data
                image_url = getattr(t, 'image_url', None) or ''
                if not image_url:
                    t_album = getattr(t, 'album', None)
                    if isinstance(t_album, dict):
                        imgs = t_album.get('images', [])
                        if imgs and isinstance(imgs, list) and len(imgs) > 0:
                            image_url = imgs[0].get('url', '') if isinstance(imgs[0], dict) else ''

                _is_found = mr.is_match and id(mr) not in server_missing_results
                detail = {
                    'index': i,
                    'name': t.name if hasattr(t, 'name') else '',
                    'artist': str(first_artist),
                    'album': str(album or ''),
                    'duration_ms': getattr(t, 'duration_ms', 0),
                    'source_track_id': getattr(t, 'id', ''),
                    'image_url': image_url,
                    'status': 'found' if _is_found else 'not_found',
                    'confidence': round(mr.confidence, 3),
                    'matched_track': None,
                    'download_status': 'wishlist' if not _is_found else None,
                }
                if mr.plex_track:
                    detail['matched_track'] = {
                        'title': getattr(mr.plex_track, 'title', ''),
                        'artist_name': getattr(mr.plex_track, 'artist', ''),
                        'album_title': getattr(mr.plex_track, 'album', ''),
                        # the library row it matched, so a later sync can tell
                        # the file was deleted (#1417)
                        'id': str(getattr(mr.plex_track, 'ratingKey', '') or ''),
                    }
                if getattr(mr, 'owned_in_library', False):
                    detail['owned_in_library'] = True
                    detail['download_status'] = None
                elif skip_wishlist and not _is_found:
                    detail['download_status'] = None
                if id(mr) in server_missing_results:
                    # matched a library row the server no longer has; the
                    # matched_track id above is that dead id, kept so the
                    # deletion stays traceable in the history (#1417)
                    detail['server_missing'] = True
                keeper = _fold_keepers.get(id(mr))
                if keeper is not None:
                    # found, but not on the playlist as its own entry: the file
                    # it matched is already there under this other source track
                    detail['folded_into'] = _source_label(keeper.spotify_track)
                if _is_found:
                    # where it stands on the server playlist (#2235)
                    from core.sync.server_placement import (
                        DUPLICATE, NOT_ON_SERVER, ON_PLAYLIST)
                    if id(mr) in unplaced_results:
                        detail['server_placement'] = NOT_ON_SERVER
                    elif keeper is not None:
                        detail['server_placement'] = DUPLICATE
                    elif placement_known:
                        detail['server_placement'] = ON_PLAYLIST
                if playlist_track_id := getattr(t, "source_track_id", None):
                    detail["playlist_track_id"] = str(playlist_track_id)
                _match_details.append(detail)

            result = SyncResult(
                playlist_name=playlist.name,
                total_tracks=len(playlist.tracks),
                matched_tracks=len(matched_tracks),
                synced_tracks=synced_tracks,
                downloaded_tracks=downloaded_tracks,
                failed_tracks=failed_tracks,
                sync_time=datetime.now(),
                errors=errors,
                wishlist_added_count=wishlist_added_count,
                match_details=_match_details,
                duplicate_tracks=len(folds),
                unplaced_tracks=len(unplaced_results),
            )

            logger.info(f"Sync completed: {result.success_rate:.1f}% success rate")
            return result
            
        except Exception as e:
            logger.error(f"Error during sync: {e}")
            errors.append(str(e))
            return self._create_error_result(playlist.name, errors)
        
        finally:
            # Remove this playlist from syncing set and clear its callback
            if hasattr(self, 'syncing_playlists'):
                self.syncing_playlists.discard(playlist.name)
            if hasattr(self, 'clear_progress_callback'):
                self.clear_progress_callback(playlist.name)
            if hasattr(self, '_cancelled_playlists'):
                self._cancelled_playlists.discard(playlist.name)
            if not getattr(self, 'syncing_playlists', None):
                self._cancelled = False
    
    async def _read_back_placement(self, media_client, server_type, playlist_name,
                                   playlist_id, matched_tracks, synced_tracks, *,
                                   read_server: bool = True):
        """read the server playlist back after a write and say which matched
        tracks it doesn't hold (#2235).

        returns ``(unplaced_result_ids, known, synced_tracks)``: the
        MatchResults (by id()) that aren't on the playlist, whether the
        playlist could be read at all, and synced_tracks corrected to what
        the server really holds. a playlist that can't be read changes
        nothing: no answer is not "all missing"."""
        from core.sync.server_placement import missing_from_server, norm_id
        # a match with no server id never went out at all: the dedupe drops
        # a None key without a word, so it counted as matched and synced
        no_id = {id(r) for r in matched_tracks
                 if r.plex_track is not None
                 and not norm_id(getattr(r.plex_track, 'ratingKey', None))}
        reader = getattr(media_client, 'read_playlist_track_ids', None) if read_server else None
        server_ids = None
        if callable(reader):
            try:
                server_ids = await run_blocking(reader, playlist_name, playlist_id)
            except Exception as read_err:  # noqa: BLE001 - a readback never fails a sync
                logger.debug("playlist readback for %r failed: %s", playlist_name, read_err)
                server_ids = None
        if not isinstance(server_ids, (list, tuple)):
            server_ids = None  # only a real list is an answer
        # the ids this sync wanted on the playlist, once each. read off the
        # matches still standing, so a dead id the write guard already moved
        # to missing (#1754) isn't counted twice
        sent = {norm_id(getattr(r.plex_track, 'ratingKey', None))
                for r in matched_tracks if r.plex_track is not None} - {''}
        missing = missing_from_server(sent, server_ids)
        unplaced = set(no_id)
        if missing:
            unplaced.update(
                id(r) for r in matched_tracks
                if r.plex_track is not None
                and norm_id(getattr(r.plex_track, 'ratingKey', None)) in missing)
        if server_ids is not None:
            synced_tracks = len(sent) - len(missing)
        elif not read_server:
            pass  # the write failed: synced stays what the caller said (0)
        else:
            synced_tracks = max(0, min(synced_tracks, len(sent)))
        if unplaced:
            names = [f"'{getattr(r.plex_track, 'title', '') or getattr(r.spotify_track, 'name', '')}' "
                     f"(server id {getattr(r.plex_track, 'ratingKey', None) or 'none'})"
                     for r in matched_tracks if id(r) in unplaced]
            logger.warning(
                "Playlist '%s': %d track(s) are in the library but the %s playlist "
                "doesn't hold them (the server doesn't know them under these ids yet; "
                "a library scan on the server and in SoulSync usually fixes it): %s",
                playlist_name, len(unplaced), server_type, ", ".join(names[:10]))
        return unplaced, server_ids is not None, synced_tracks

    def _drop_skipped_unmatched_wishlist(self, playlist, unmatched_tracks,
                                          total_tracks=0, matched_tracks=()):
        """Clear the unmatched list when this sync skips the sync-time
        wishlist — organize-by-playlist (whose batch failure handling
        covers those tracks separately) or a pipeline run with wishlist
        skipping resolved on (#1689). #1621: the drop is surfaced in the
        automation progress output — the dashboard sync-band renders
        current_step, and a silent skip reads as "doesn't seem to try".
        Returns the unmatched list (cleared on skip)."""
        if unmatched_tracks and getattr(self, '_skip_unmatched_wishlist', False):
            logger.info(
                "Skipping sync-time wishlist for %s unmatched tracks (wishlist skipped for this sync)",
                len(unmatched_tracks),
            )
            self._update_progress(
                playlist.name,
                f"Skipped wishlist for {len(unmatched_tracks)} unmatched tracks "
                "(wishlist skipped for this sync)",
                "", 100, 5, 5,
                total_tracks=total_tracks,
                matched_tracks=len(matched_tracks),
                failed_tracks=len(unmatched_tracks),
            )
            return []  # Clear so the wishlist loop below doesn't run
        return unmatched_tracks

    def _big_wishlist_add_held(self, playlist, unmatched_tracks, db) -> bool:
        """an automatic sync that would put more than wishlist.auto_sync_add_limit
        (200) NEW songs on the wishlist stops and asks: a Favorite Tracks of
        5000 went to someone's wishlist overnight. songs already on it don't
        count, so a big playlist that's been wishlisted before keeps syncing.
        a sync you start yourself is never held. 0 turns it off"""
        from core.settings import config_manager
        try:
            limit = int(config_manager.get('wishlist.auto_sync_add_limit', 200) or 0)
        except (TypeError, ValueError):
            limit = 200
        if limit <= 0 or len(unmatched_tracks) <= limit or db is None:
            return False
        ids = [str(m.spotify_track.id) for m in unmatched_tracks if getattr(m.spotify_track, 'id', None)]
        known = 0
        try:
            with db._get_connection() as conn:
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    known += conn.execute(
                        f"SELECT COUNT(*) FROM wishlist_tracks WHERE spotify_track_id IN ({','.join('?' * len(chunk))})",
                        chunk).fetchone()[0]
        except Exception as exc:  # noqa: BLE001 - can't tell: don't hold it
            logger.debug("wishlist add limit: couldn't count what's on it: %s", exc)
            return False
        new = len(unmatched_tracks) - known
        if new <= limit:
            return False
        logger.warning(
            "Sync of '%s' would add %d songs to the wishlist (limit %d): held. "
            "sync it yourself to add them", playlist.name, new, limit)
        try:
            from core.runtime_state import add_activity_item
            add_activity_item(
                "", "Big wishlist add held",
                f"Syncing '{playlist.name}' would add up to {new} songs to your wishlist. "
                "Sync it yourself from Playlists to add them.", "Now")
        except Exception:  # noqa: BLE001 - the log line above already says it
            logger.debug("wishlist add limit: bell not rung", exc_info=True)
        return True

    @staticmethod
    def _known_recording(database, spotify_track, original_track_data) -> tuple:
        """what the library knows about this exact recording, and its own wish
        for it when it's an open track of an album you have. never raises."""
        from contextlib import closing

        from core.library2.recording_presence import recording_ids, recording_presence, wish_payload
        try:
            ids = recording_ids(spotify_track, original_track_data)
            if not ids or database is None:
                return None, None
            with closing(database._get_connection()) as conn:
                known = recording_presence(
                    conn, ids, duration_ms=getattr(spotify_track, 'duration_ms', None),
                    profile_id=_sync_profile_id.get() or 1)
                wish = wish_payload(conn, known["track_id"]) if known and known["state"] == "wanted" else None
                return known, wish
        except Exception as exc:  # noqa: BLE001 - no answer is the usual wish
            logger.debug("recording lookup for '%s' skipped: %s", getattr(spotify_track, 'name', '?'), exc)
            return None, None

    def _original_track(self, spotify_track):
        """the playlist's own data for a track, with full album objects, or None"""
        originals = getattr(self, '_original_tracks_map', None)
        return originals.get(
            str(getattr(spotify_track, "source_track_id", None) or spotify_track.id)) if originals else None

    def _library_answer(self, database, spotify_track):
        """does the library have this song after all? the matcher asks by name
        what the server knows; this also reads the download history and the
        recording's own id (core/sync/owned_placement.py)."""
        from core.settings import config_manager
        from core.sync.owned_placement import LibraryAnswer, library_row_id
        from core.wishlist.library_match import find_owned_match
        from core.wishlist.soundcloud_exact import is_exact_id, upload_acquired
        if is_exact_id(spotify_track.id):
            # an exact soundcloud upload is owned by its own download only
            if upload_acquired(database, {'id': spotify_track.id}, _sync_profile_id.get() or 1):
                return LibraryAnswer(owned=True)
        else:
            # File ownership and server recognition are separate in
            # Library v2. Do not download a published file again while
            # its media-server mapping is awaiting a scan.
            owned = find_owned_match(
                database, spotify_track.name, spotify_track.artists,
                getattr(spotify_track, 'album', None), config_manager.get_active_media_server(),
                strict_identity=True, duration_ms=getattr(spotify_track, 'duration_ms', None),
            )
            if owned:
                try:
                    row_id = library_row_id(database, owned[0])
                except Exception as exc:  # noqa: BLE001 - it's owned either way
                    logger.debug("library row of '%s' not found: %s", spotify_track.name, exc)
                    row_id = None
                return LibraryAnswer(owned=True, row_id=row_id, confidence=float(owned[1] or 0))
        # the same recording under another edition's name (#2946)
        known, wish = self._known_recording(database, spotify_track, self._original_track(spotify_track))
        if known and known["state"] == "owned":
            return LibraryAnswer(owned=True, row_id=known["track_id"], confidence=0.9, by_recording=True,
                                 known=known)
        return LibraryAnswer(known=known, wish=wish)

    def _place_owned(self, playlist, unmatched_tracks, media_client, server_type) -> None:
        """songs the matcher missed and the library has: match them now, so
        they go on the server playlist, or are reported as not on the server.

        this used to be asked by the wishlist step, after the playlist was
        written: a song you own was then neither downloaded nor on the
        playlist, and nothing said so."""
        try:
            from core.settings import config_manager
            from core.sync.owned_placement import LibraryAnswer, song_for_playlist
            from core.wishlist_service import get_wishlist_service
            database = getattr(get_wishlist_service(), 'database', None)
            active_server = config_manager.get_active_media_server()
        except Exception as exc:  # noqa: BLE001 - the playlist goes as it was matched
            logger.warning("Could not check the library for owned songs: %s", exc)
            return
        placed = 0
        for match_result in unmatched_tracks:
            if self._is_cancelled(playlist.name):
                return
            wanted = match_result.spotify_track
            try:
                if is_stub_id(wanted.id) and not should_wishlist_stub(
                        _artist_name((wanted.artists or [None])[0]), wanted.name, wanted.id):
                    continue    # an unverified guess, never looked up
                answer = match_result.library_answer = self._library_answer(database, wanted)
                song = song_for_playlist(database, wanted, answer, active_server) if answer.owned else None
                if song is None:
                    continue
                if self._match_was_rejected(wanted, active_server, song.id):
                    # "not this one": the right song is still missing
                    match_result.library_answer = LibraryAnswer()
                    continue
                item = self._server_item(song, media_client, server_type)
            except Exception as exc:  # noqa: BLE001 - one song never stops a sync
                logger.debug("owned check of '%s' failed: %s", getattr(wanted, 'name', '?'), exc)
                continue
            match_result.plex_track = item
            match_result.confidence = max(answer.confidence, match_result.match_threshold)
            match_result.match_type = "owned"
            placed += 1
            logger.info("'%s' is in the library as '%s' by '%s' (track %s): %s", wanted.name, song.title,
                        song.artist_name, song.library_id,
                        "goes on the playlist" if getattr(item, 'ratingKey', None) is not None
                        else f"{server_type} has no id for it yet")
        if placed:
            logger.info("Playlist '%s': %d song(s) found in the library after the matcher missed them",
                        playlist.name, placed)

    @staticmethod
    def _server_item(song, media_client, server_type):
        """what the playlist write takes for an owned song: the server's item,
        or NotOnServerTrack while the server doesn't know the file"""
        from core.sync.owned_placement import same_file_name
        if _db_backed(server_type):
            return _ServerTrackRef(song.id, SimpleNamespace(
                title=song.title, artist=song.artist_name, album=song.album_title,
            )) if song.server_id_known else NotOnServerTrack(song)
        if song.server_id_known:
            try:
                item = media_client.server.fetchItem(int(song.id))
                if item is not None and hasattr(item, 'ratingKey'):
                    return item
            except Exception as exc:  # noqa: BLE001 - an id plex dropped is looked up by name
                logger.debug("plex item %s not fetched: %s", song.id, exc)
        # by name, and only the very same file: this song wasn't matched by
        # its name, so a namesake must not take its place
        live = rescue_stale_plex_track(media_client, song, song.artist_name)
        if live is not None and same_file_name(_plex_track_file(live), song.file_path):
            return live
        return NotOnServerTrack(SimpleNamespace(
            id=song.library_id, server_id_known=False, title=song.title,
            artist_name=song.artist_name, album_title=song.album_title))

    def _wishlist_unmatched(self, playlist, unmatched_tracks, *, add_to_wishlist=True) -> int:
        """put the tracks the library doesn't have on the wishlist, returns
        how many went on. a db write per track, so the sync runs this off the
        shared event loop (see _find_track_in_media_server)."""
        wishlist_added_count = 0
        wishlist_covered_count = 0  # applied or already-queued duplicates
        drop_reasons = {}  # reason -> count, for the 0-of-N WARNING
        try:
            from core.sync.owned_placement import LibraryAnswer
            from core.wishlist_service import get_wishlist_service
            wishlist_service = get_wishlist_service()

            logger.info(f"Auto-adding {len(unmatched_tracks)} unmatched tracks to wishlist")

            if add_to_wishlist and not _sync_user_initiated.get():
                held = self._big_wishlist_add_held(
                    playlist, unmatched_tracks, getattr(wishlist_service, 'database', None))
                if held:
                    return 0

            for match_result in unmatched_tracks:
                spotify_track = match_result.spotify_track

                # Wing-it stubs are unverified guesses, so they stay off the
                # wishlist unless wishlist.wing_it_guesses says otherwise —
                # and then only when the source gave a real artist + title.
                # Normalize the artist first — should_wishlist_stub does a
                # placeholder-name check and a raw {"name": ...} dict would
                # stringify past it instead of matching "unknown artist".
                stub_artist = _artist_name((spotify_track.artists or [None])[0])
                if is_stub_id(spotify_track.id) and not should_wishlist_stub(
                    stub_artist, spotify_track.name, spotify_track.id,
                ):
                    logger.info(f"Skipping wishlist for wing-it track: {spotify_track.name}")
                    drop_reasons["wing-it stub (ineligible)"] = drop_reasons.get("wing-it stub (ineligible)", 0) + 1
                    continue

                # asked before the playlist was written (_place_owned); a match
                # the server turned out not to have is asked here
                answer = getattr(match_result, 'library_answer', None)
                if not isinstance(answer, LibraryAnswer):
                    answer = self._library_answer(getattr(wishlist_service, 'database', None), spotify_track)
                if answer.owned:
                    match_result.owned_in_library = True
                    logger.info("Skipping wishlist for already-owned recording: %s%s", spotify_track.name,
                                f" (track {answer.row_id})" if answer.by_recording else "")
                    wishlist_covered_count += 1  # you have it: nothing is missing
                    continue
                known, library_wish = answer.known, answer.wish
                original_track_data = self._original_track(spotify_track)

                if not add_to_wishlist:
                    continue

                if known and known["state"] == "removed" and not _sync_user_initiated.get():
                    logger.info("Skipping wishlist for '%s': you deleted it from the library", spotify_track.name)
                    drop_reasons["deleted by you"] = drop_reasons.get("deleted by you", 0) + 1
                    continue

                # Use original data if available (preserves album images), otherwise convert
                if library_wish:
                    spotify_track_data = library_wish
                elif original_track_data:
                    spotify_track_data = original_track_data
                else:
                    spotify_track_data = {
                        'id': spotify_track.id,
                        "source_track_id": getattr(spotify_track, "source_track_id", None),
                        'name': spotify_track.name,
                        'artists': [{'name': a} if isinstance(a, str) else a for a in spotify_track.artists],
                        'album': {'name': spotify_track.album},
                        'duration_ms': spotify_track.duration_ms,
                        'popularity': getattr(spotify_track, 'popularity', 0),
                        'preview_url': getattr(spotify_track, 'preview_url', None),
                        'external_urls': getattr(spotify_track, 'external_urls', {})
                    }

                # Add to wishlist with source context. detailed=True so we can
                # tell "already queued" (benign on re-runs) apart from real
                # drops — the bare bool collapses both into False (#1621 R1).
                outcome = wishlist_service.add_spotify_track_to_wishlist(
                    spotify_track_data=spotify_track_data,
                    failure_reason='Missing from media server after sync',
                    source_type='playlist',
                    source_context={
                        'playlist_name': playlist.name,
                        'playlist_id': playlist.id,
                        'sync_type': 'automatic_sync',
                        'timestamp': datetime.now().isoformat(),
                        **({'lib2_track_id': known["track_id"]} if library_wish else {}),
                    },
                    profile_id=_sync_profile_id.get() or 1,
                    user_initiated=_sync_user_initiated.get(),
                    quality_profile_id=(
                        original_track_data.get('quality_profile_id')
                        if isinstance(original_track_data, dict)
                        else None
                    ),
                    detailed=True,
                )
                if isinstance(outcome, dict):
                    drop_reason = outcome.get("reason") or outcome.get("status") or "unknown"
                    # "duplicate" is benign: the track is already queued and
                    # will download — only real drops count against coverage.
                    covered = bool(outcome.get("applied")) or drop_reason == "duplicate"
                    created = bool(outcome.get("created"))
                else:  # legacy bare-bool contract
                    covered = created = bool(outcome)
                    drop_reason = "unknown"

                if created:
                    wishlist_added_count += 1
                if covered:
                    wishlist_covered_count += 1
                else:
                    drop_reasons[drop_reason] = drop_reasons.get(drop_reason, 0) + 1

            logger.info(f"Successfully added {wishlist_added_count}/{len(unmatched_tracks)} tracks to wishlist")
            if add_to_wishlist and unmatched_tracks and wishlist_covered_count == 0:
                # #1621: the "doesn't seem to try" silence — every miss dropped
                # without a trace (wing-it stub gate / ignore-list swallows).
                # Loud at WARNING so a 0-of-N wishlist add is diagnosable.
                # Already-queued duplicates count as covered, so a re-run over
                # previously wishlisted tracks does not trip this.
                drops = ", ".join(f"{k} x{v}" for k, v in drop_reasons.items())
                logger.warning(
                    "Wishlist add: 0 of %d unmatched tracks applied for playlist '%s' "
                    "(id=%s) — drop reasons: %s; nothing will download them",
                    len(unmatched_tracks),
                    getattr(playlist, 'name', '?'),
                    getattr(playlist, 'id', '?'),
                    drops or "unknown",
                )

        except Exception as e:
            logger.warning(f"Failed to auto-add tracks to wishlist: {e}")
            # Don't fail the sync if wishlist add fails
        return wishlist_added_count

    def _get_or_fetch_artist_candidates(self, candidate_pool: Optional[Dict[str, list]], db, artist_name: str, active_server) -> Optional[list]:
        """Lazy per-artist pool fetch. Returns None when pooling is off so the
        caller falls back to the per-track SQL loop; otherwise returns the
        cached list (possibly empty), fetching on first miss."""
        if candidate_pool is None:
            return None
        from core.text.normalize import normalize_for_comparison
        key = normalize_for_comparison(artist_name)
        if key in candidate_pool:
            return candidate_pool[key]
        try:
            # Fast path — indexed artist_id lookup. Hits idx_artists_name +
            # idx_tracks_artist_id, returns in milliseconds for both hits and
            # misses. Handles the 90%+ exact-name case.
            candidates = db.get_artist_tracks_indexed(
                artist_name,
                server_source=active_server,
                limit=_POOL_FETCH_LIMIT,
            )
            # Slow-path fallback only when fast path found nothing. Preserves
            # recall for diacritic variants and `tracks.track_artist` features
            # (compilations / soundtracks where the per-track artist differs
            # from the album artist).
            if not candidates:
                candidates = db.search_tracks(
                    artist=artist_name,
                    limit=_POOL_FETCH_LIMIT,
                    server_source=active_server,
                )
            candidate_pool[key] = candidates or []
            return candidate_pool[key]
        except Exception as fetch_err:
            logger.debug(f"Candidate pool fetch failed for '{artist_name}': {fetch_err}")
            return None

    async def _find_track_in_media_server(self, spotify_track: SpotifyTrack, candidate_pool: Optional[Dict[str, list]] = None) -> Tuple[Optional[TrackInfo], float]:
        """match one track, on a worker thread.

        the sync runs on the app's ONE shared event loop (utils.async_helpers),
        the same loop search, downloads, slskd status and chat all go through.
        the matcher is all blocking work (sqlite, fuzzy scoring, plex
        fetchItem) and never awaits, so run inline it held that loop for the
        whole matching pass and the app froze until the sync finished. the
        shared pool keeps the loop free and copies the context, so the sync's
        profile id comes along.
        """
        return await run_blocking(self._find_track_blocking, spotify_track, candidate_pool)

    def _match_was_rejected(self, spotify_track, server_source, library_track_id) -> bool:
        """whether the user unmatched this source track from this library track
        on the server playlist compare view."""
        try:
            from core.sync.match_overrides import is_rejected_match, match_lookup_ids
            from core.profile_context import get_current_profile_id
            from database.music_database import MusicDatabase
            ids = match_lookup_ids(spotify_track)
            if not ids:
                return False
            profile_id = _sync_profile_id.get() or get_current_profile_id()
            return is_rejected_match(MusicDatabase(), profile_id, server_source, ids, library_track_id)
        except Exception as e:
            logger.debug("rejected-match check failed: %s", e)
            return False

    def _find_track_blocking(self, spotify_track: SpotifyTrack, candidate_pool: Optional[Dict[str, list]] = None) -> Tuple[Optional[TrackInfo], float]:
        """Find a track using the same improved database matching as Download Missing Tracks modal"""
        try:
            # Check active media server connection
            media_client, server_type = self._get_active_media_client()
            if not media_client or not media_client.is_connected():
                logger.warning(f"{server_type.upper()} client not connected")
                return None, 0.0

            # Use the SAME improved database matching as PlaylistTrackAnalysisWorker
            from database.music_database import MusicDatabase
            from core.settings import config_manager

            original_title = spotify_track.name
            spotify_id = getattr(spotify_track, 'id', '') or ''
            active_server = config_manager.get_active_media_server()

            # --- User-confirmed match fast-path (Find & Add / manual match) ---
            from core.sync.match_overrides import (
                cached_match_is_stale, drop_stale_cached_match, match_lookup_ids)
            cache_db = MusicDatabase()

            # every name the artist goes by: the matched source's, the
            # playlist's own, and the library's other names for them (#2222)
            from core.sync.identity_match import (
                identity_cache_rows, known_artist_names, sync_artist_names)
            _known_names: List[str] = []

            def _known_artists() -> List[str]:
                if not _known_names:
                    _known_names.extend(known_artist_names(cache_db, spotify_track)
                                        or [_artist_name(a) for a in spotify_track.artists])
                return _known_names

            def _cache_row_stale(**gate) -> bool:
                # the source's own names first: the library's other names cost
                # a lookup, so they're only asked when those call it stale
                if not cached_match_is_stale(
                        cache_db, artists=sync_artist_names(spotify_track)
                        or [_artist_name(a) for a in spotify_track.artists], **gate):
                    return False
                return cached_match_is_stale(cache_db, artists=_known_artists(), **gate)

            def _materialize(server_track_id):
                """Turn a stored library track id into the actual server item the
                sync needs (DB row for Jellyfin/Navidrome/SoulSync, Plex fetchItem)."""
                if server_track_id is None:
                    return None
                dbt = cache_db.get_track_by_server_id(server_track_id, active_server)
                if not dbt:
                    return None
                if _db_backed(server_type):
                    class DbTrackFromCache:
                        def __init__(self, db_t):
                            self.ratingKey = db_t.id
                            self.title = db_t.title
                            self.id = db_t.id
                            self.artist = getattr(db_t, 'artist_name', '') or ''
                            self.album = getattr(db_t, 'album_title', '') or ''
                    return DbTrackFromCache(dbt)
                try:
                    at = media_client.server.fetchItem(int(server_track_id))
                    return at if (at and hasattr(at, 'ratingKey')) else None
                except Exception:
                    return None

            # the discovered id first, then the playlist's own id: Find & Add files
            # its match under the latter, which a wing-it stub never equals (#1289)
            for _match_id in match_lookup_ids(spotify_track):
                # 1) Volatile sync_match_cache — fast, but wiped on every library rescan.
                try:
                    cached = cache_db.read_sync_match_cache(_match_id, active_server)
                    if cached:
                        actual_track = _materialize(cached['server_track_id'])
                        if actual_track:
                            # #1721: the row may be an AUTO-match written by an
                            # older, buggier matcher (the pre-fix #1715 fallback
                            # cached a same-titled wrong-artist track at 1.0).
                            # Honoring it unchecked pins the wrong song on the
                            # playlist forever — the gated matcher below never
                            # gets a say. Revalidate auto-shaped rows against
                            # today's matcher; a proven-stale row is dropped
                            # and matching falls through to the durable manual
                            # match and then the fresh matcher, like a miss.
                            if _cache_row_stale(
                                title=original_title,
                                album=getattr(spotify_track, 'album', None),
                                server_source=active_server,
                                cached_track_id=cached['server_track_id'],
                                cached_track_row=cache_db.get_track_by_server_id(cached['server_track_id'], active_server),
                                threshold=0.7,
                            ):
                                logger.info(
                                    f"Sync cache stale for '{original_title}' — cached track "
                                    f"{cached['server_track_id']} no longer matches under "
                                    f"current rules; dropping the cached pairing")
                                drop_stale_cached_match(cache_db, _match_id, active_server)
                            elif self._match_was_rejected(spotify_track, active_server,
                                                          cached['server_track_id']):
                                # the discovered id can carry a cache row the
                                # unmatch (keyed by the playlist's id) never saw
                                cache_db.delete_sync_match_cache(
                                    _match_id, active_server,
                                    server_track_id=cached['server_track_id'])
                            else:
                                logger.debug(f"Sync cache hit: '{original_title}' → server track {cached['server_track_id']}")
                                return actual_track, cached['confidence']
                        else:
                            logger.debug(f"Sync cache stale for '{original_title}' — track {cached['server_track_id']} gone")
                except Exception as cache_err:
                    logger.debug(f"Sync cache lookup error: {cache_err}")

                # 2) Durable manual library match (#787) — SURVIVES a rescan (the cache
                #    above does not). Without this, a user's Find & Add pairing is
                #    re-matched from scratch on the next auto-sync after a library scan,
                #    so they have to Find & Add the same track again (#895 follow-up).
                #    Self-heals a stale library id via the stored file path.
                try:
                    from core.profile_context import get_current_profile_id
                    _profile_id = _sync_profile_id.get() or get_current_profile_id()
                    m = cache_db.find_manual_library_match_by_source_track_id(
                        _profile_id, str(_match_id), active_server)
                    if m:
                        # the stored id is a catalogue id; _materialize speaks
                        # the server's (Library v2 keeps the two apart)
                        from core.sync.match_overrides import manual_match_server_id
                        actual_track = _materialize(manual_match_server_id(
                            cache_db, m.get('library_track_id'), active_server,
                            m.get('library_track_id_kind')))
                        if not actual_track and m.get('library_file_path'):
                            new_id = cache_db.find_track_id_by_file_path(m['library_file_path'])
                            actual_track = _materialize(manual_match_server_id(
                                cache_db, new_id, active_server) if new_id else None)
                        # Plex re-keys tracks on a metadata refresh, and the SoulSync
                        # DB id IS that ratingKey — so both lookups above can land on
                        # the same stale key and 404. Re-resolve against LIVE Plex by
                        # the matched track's metadata so a manual match is NEVER
                        # dropped or silently re-matched by the fuzzy path below.
                        if not actual_track and server_type == "plex":
                            actual_track = reresolve_manual_match_live_plex(
                                cache_db, media_client, m,
                                profile_id=_profile_id, source_track_id=_match_id,
                                server_source=active_server)
                            if actual_track and _match_id:
                                try:
                                    cache_db.save_sync_match_cache(
                                        _match_id, original_title, _artist_name(spotify_track.artists[0]) if spotify_track.artists else '',
                                        active_server, actual_track.ratingKey, getattr(actual_track, 'title', original_title), 1.0)
                                except Exception as _cache_err:
                                    logger.debug("sync cache heal failed: %s", _cache_err)
                        if actual_track:
                            logger.info(f"Durable manual match honored for '{original_title}' → {getattr(actual_track, 'ratingKey', m.get('library_track_id'))}")
                            return actual_track, 1.0
                except Exception as durable_err:
                    logger.debug(f"Durable manual match lookup error: {durable_err}")
            # --- End match fast-path ---

            # the same song under another provider's id (#2222): a deezer sync
            # cached the pairing, this sync carries the itunes id. looked up by
            # title + every name of the artist, then held to the same checks
            # as an id hit: still the track, not stale, not unmatched
            if self._cancelled:
                return None, 0.0
            try:
                _tried_ids = {str(i) for i in match_lookup_ids(spotify_track)}
                for cached in identity_cache_rows(cache_db, original_title, _known_artists(), active_server):
                    if str(cached.get('spotify_track_id')) in _tried_ids:
                        continue
                    actual_track = _materialize(cached['server_track_id'])
                    if not actual_track:
                        continue
                    if _cache_row_stale(
                            title=original_title,
                            album=getattr(spotify_track, 'album', None),
                            server_source=active_server,
                            cached_track_id=cached['server_track_id'],
                            cached_track_row=cache_db.get_track_by_server_id(
                                cached['server_track_id'], active_server),
                            threshold=0.7):
                        continue
                    if self._match_was_rejected(spotify_track, active_server, cached['server_track_id']):
                        continue
                    logger.info(f"Sync cache hit by title + artist for '{original_title}' → server track "
                                f"{cached['server_track_id']} (saved under source id {cached.get('spotify_track_id')})")
                    return actual_track, cached['confidence']
            except Exception as identity_err:
                logger.debug(f"Sync cache identity lookup error: {identity_err}")

            # exact spotify id (#1885). a library artist filed in another
            # script never matches by name below, so the track went missing
            # and the mirror's saved link got cleared. runs after the
            # user-confirmed paths above and before the fuzzy matcher. not
            # cached: a 1.0 cache row reads as user-confirmed elsewhere, and
            # the #1721 stale gate would drop it every run on artist evidence.
            if self._cancelled:
                return None, 0.0
            try:
                from core.profile_context import get_current_profile_id
                from itertools import chain
                from core.sync.provider_match import (
                    honorable_isrc_rows, honorable_provider_rows, rescue_is_the_provider_row)
                _provider_profile = _sync_profile_id.get() or get_current_profile_id()
                # every row gets a turn, the first can be a duplicate whose
                # key went stale while a sibling is the live one. the isrc
                # rows come after the spotify id's: one recording id on every
                # provider, so an itunes-matched track still finds what a
                # deezer sync matched (#2222)
                for provider_row in chain(
                        honorable_provider_rows(cache_db, spotify_track, active_server, _provider_profile),
                        honorable_isrc_rows(cache_db, spotify_track, active_server, _provider_profile)):
                    _provider_id = (provider_row.get("id") if isinstance(provider_row, dict)
                                    else provider_row.id)
                    actual_track = _materialize(_provider_id)
                    if actual_track:
                        logger.debug(f"Provider-ID match for '{original_title}' → {getattr(actual_track, 'ratingKey', _provider_id)}")
                        return actual_track, 1.0
                    # plex re-keys tracks on a metadata refresh, so the stored
                    # id can 404. re-resolve live like the fuzzy branch (#1047),
                    # but only trust the hit when it really is this row
                    if server_type == "plex":
                        _row_artist = (provider_row.get("artist_name") if isinstance(provider_row, dict)
                                       else getattr(provider_row, 'artist_name', '')) or ''
                        rescued = rescue_stale_plex_track(
                            media_client, provider_row,
                            _row_artist or (_artist_name(spotify_track.artists[0]) if spotify_track.artists else ''))
                        if rescue_is_the_provider_row(cache_db, spotify_track, provider_row, rescued,
                                                      _provider_profile, active_server):
                            logger.info(f"[Stale-Key Rescue] '{original_title}' re-resolved live "
                                        f"(stored id {_provider_id} → {rescued.ratingKey})")
                            return rescued, 1.0
                    logger.debug(f"Provider-ID match for '{original_title}' pointed at {_provider_id}, which did not materialize")
            except Exception as provider_err:
                logger.debug(f"Provider-ID match lookup error: {provider_err}")

            # an exact soundcloud upload is that one file: only the id-keyed
            # legs above may answer, never a library track with the same names
            from core.wishlist.soundcloud_exact import is_exact_id
            if any(is_exact_id(_id) for _id in match_lookup_ids(spotify_track)):
                logger.debug(f"No id match for exact upload '{original_title}'; skipping the name matcher")
                return None, 0.0

            # Try each artist (same as modal logic), then the playlist's own
            # names for them (#2222). the library's other names for each are
            # check_track_exists' own alias retry. a song nobody has by its
            # title gets a second round by its length: "Sandstorm" is the
            # library's "Sandstorm (Radio Edit)" when both run 3:45
            from core.library2.same_cut import find_same_cut
            _names = list(sync_artist_names(spotify_track) or spotify_track.artists)
            _length = getattr(spotify_track, 'duration_ms', None)
            for artist, by_length in ([(name, False) for name in _names]
                                      + [(name, True) for name in _names if _length]):
                if self._cancelled:
                    return None, 0.0

                artist_name = _artist_name(artist)

                # YouTube/streaming sources arrive video-shaped: title
                # "Artist - Song", artist "Official Artist"/"Artist - Topic"/
                # "ArtistVEVO". Try the raw (title, artist) first, then a
                # canonicalized variant so those still match the clean library
                # metadata instead of being reported missing (#768).
                from core.text.source_title import canonical_source_track
                _attempts = [(original_title, artist_name)]
                _canon_title, _canon_artist = canonical_source_track(original_title, artist_name)
                if (_canon_title, _canon_artist) != (original_title, artist_name):
                    _attempts.append((_canon_title, _canon_artist))

                # Use the improved database check_track_exists method with server awareness
                try:
                    db = MusicDatabase()
                    # Try every candidate form and keep the BEST — don't stop at
                    # the first that clears the threshold, or a marginal raw
                    # match could mask a stronger (correct) canonical one.
                    db_track, confidence = None, 0.0
                    from core.discovery.album_pref import album_name as _album_name
                    _sync_album = _album_name(getattr(spotify_track, 'album', None))
                    for _try_title, _try_artist in _attempts:
                        artist_candidates = self._get_or_fetch_artist_candidates(
                            candidate_pool, db, _try_artist, active_server,
                        )
                        if by_length:
                            _cand_track, _cand_conf = find_same_cut(
                                db, _try_title, _try_artist, _length, server_source=active_server,
                                album=_sync_album, candidates=artist_candidates)
                            if _cand_conf > confidence:
                                db_track, confidence = _cand_track, _cand_conf
                            continue
                        _cand_track, _cand_conf = db.check_track_exists(
                            _try_title, _try_artist,
                            confidence_threshold=0.7, server_source=active_server,
                            candidate_tracks=artist_candidates,
                            # #825: album context enables the album-aware fallback
                            # (multi-artist albums filed under another artist) —
                            # the cleanup path already passes it; sync didn't.
                            album=getattr(spotify_track, 'album', None) or None,
                            # #2331: the copy on the playlist's album wins
                            prefer_album=_sync_album or None,
                        )
                        if _cand_conf > confidence:
                            db_track, confidence = _cand_track, _cand_conf

                    # #2308: the artist's pool can miss a track the library has
                    # (a credit spelled another way, a track filed under a
                    # featured artist), and a pool that scores nothing is a
                    # miss. the wishlist step then asks the library without a
                    # pool, finds it at 1.0 and calls it owned, so the song was
                    # neither on the playlist nor downloaded. ask the same way
                    # here before calling it missing, so the two always agree.
                    if confidence < 0.7 and not by_length:
                        for _try_title, _try_artist in _attempts:
                            _cand_track, _cand_conf = db.check_track_exists(
                                _try_title, _try_artist,
                                confidence_threshold=0.7, server_source=active_server,
                                album=getattr(spotify_track, 'album', None) or None,
                                prefer_album=_sync_album or None,
                            )
                            if _cand_conf > confidence:
                                db_track, confidence = _cand_track, _cand_conf

                    if db_track and confidence >= 0.7 and self._match_was_rejected(
                            spotify_track, active_server, db_track.id):
                        logger.info(f"Skipping '{db_track.title}' for '{original_title}': the user unmatched that pairing")
                        db_track, confidence = None, 0.0

                    if db_track and confidence >= 0.7:
                        logger.debug(f"Database match found for '{original_title}' by '{artist_name}': '{db_track.title}' with confidence {confidence:.2f}")

                        # #2235: a library row the server has no id for yet
                        # comes back with its catalogue id. sending that to
                        # the server is what dropped tracks without a word,
                        # and caching it pinned the bogus id for every sync
                        from core.sync.server_placement import server_item_id
                        if server_item_id(db_track) is None:
                            if server_type == "plex":
                                # plex can still be asked live, by name
                                rescued = rescue_stale_plex_track(media_client, db_track, artist_name)
                                if rescued is not None:
                                    return rescued, confidence
                            logger.info(
                                f"'{db_track.title}' is in the library but {server_type} has no id "
                                f"for it yet (not scanned there); it can't go on the playlist")
                            return NotOnServerTrack(db_track), confidence

                        # Save to sync match cache for next time
                        if spotify_id:
                            try:
                                from core.matching_engine import MusicMatchingEngine
                                me = MusicMatchingEngine()
                                db.save_sync_match_cache(
                                    spotify_id, me.clean_title(original_title), me.clean_artist(artist_name),
                                    active_server, db_track.id, db_track.title, confidence
                                )
                            except Exception as e:
                                logger.debug("save sync match cache failed: %s", e)
                        
                        # Fetch the actual track object from active media server using the database track ID
                        try:
                            if _db_backed(server_type):
                                # DB-backed servers — no remote fetchItem (SoulSync standalone included).
                                class DbTrackFromDB:
                                    def __init__(self, db_track):
                                        self.ratingKey = db_track.id
                                        self.title = db_track.title
                                        self.id = db_track.id
                                        # the review reads .artist/.album (plex names);
                                        # blanks here left every db match half-described
                                        self.artist = (getattr(db_track, 'track_artist', None)
                                                       or getattr(db_track, 'artist_name', '') or '')
                                        self.album = getattr(db_track, 'album_title', '') or ''

                                actual_track = DbTrackFromDB(db_track)
                                logger.debug(
                                    f"Created {server_type} track object for '{db_track.title}' "
                                    f"(ID: {actual_track.ratingKey})"
                                )
                                return actual_track, confidence
                            else:
                                # For Plex, use the original fetchItem approach
                                # Validate that the track ID is numeric (Plex requirement)
                                try:
                                    track_id = int(db_track.id)
                                    actual_plex_track = media_client.server.fetchItem(track_id)
                                    if actual_plex_track and hasattr(actual_plex_track, 'ratingKey'):
                                        logger.debug(f"Successfully fetched actual Plex track for '{db_track.title}' (ratingKey: {actual_plex_track.ratingKey})")
                                        return actual_plex_track, confidence
                                    else:
                                        logger.warning(f"Fetched Plex track for '{db_track.title}' lacks ratingKey attribute")
                                        rescued = rescue_stale_plex_track(media_client, db_track, artist_name)
                                        if rescued is not None:
                                            logger.info(f"[Stale-Key Rescue] '{db_track.title}' re-resolved live "
                                                        f"(stored id {db_track.id} → {rescued.ratingKey})")
                                            return rescued, confidence
                                except ValueError:
                                    logger.warning(f"Invalid Plex track ID format for '{db_track.title}' (ID: {db_track.id}) - skipping this track")
                                    continue

                        except Exception as fetch_error:
                            # Plex re-keys tracks on metadata refresh — the stored id
                            # 404s here. The track EXISTS; find it live before giving
                            # up, or it silently counts as missing (#1047).
                            logger.error(f"Failed to fetch actual {server_type} track for '{db_track.title}' (ID: {db_track.id}): {fetch_error}")
                            rescued = rescue_stale_plex_track(media_client, db_track, artist_name)
                            if rescued is not None:
                                logger.info(f"[Stale-Key Rescue] '{db_track.title}' re-resolved live "
                                            f"(stored id {db_track.id} → {rescued.ratingKey})")
                                return rescued, confidence
                            # Continue to try other artists rather than fail completely
                            continue
                        
                except Exception as db_error:
                    logger.error(f"Error checking track existence for '{original_title}' by '{artist_name}': {db_error}")
                    continue
            
            logger.debug(f"No database match found for '{original_title}' by any of the artists {spotify_track.artists}")
            return None, 0.0
            
        except Exception as e:
            logger.error(f"Error searching for track '{spotify_track.name}': {e}")
            return None, 0.0
    
    async def sync_multiple_playlists(self, playlist_names: List[str], download_missing: bool = False) -> List[SyncResult]:
        results = []
        
        for i, playlist_name in enumerate(playlist_names):
            logger.info(f"Syncing playlist {i+1}/{len(playlist_names)}: {playlist_name}")
            result = await self.sync_playlist(playlist_name, download_missing)
            results.append(result)
            
            if i < len(playlist_names) - 1:
                await asyncio.sleep(1)
        
        return results
    
    def _get_spotify_playlist(self, playlist_name: str) -> Optional[SpotifyPlaylist]:
        try:
            playlists = self.spotify_client.get_user_playlists()
            for playlist in playlists:
                if playlist.name.lower() == playlist_name.lower():
                    return playlist
            return None
        except Exception as e:
            logger.error(f"Error fetching Spotify playlist: {e}")
            return None
    
    async def _get_media_tracks(self) -> List:
        """Get tracks from the active media server"""
        try:
            media_client, server_type = self._get_active_media_client()
            if not media_client:
                logger.error("No active media client available")
                return []

            if hasattr(media_client, 'search_tracks'):
                return media_client.search_tracks("", limit=10000)
            else:
                logger.warning(f"{server_type.title()} client doesn't support track search")
                return []
        except Exception as e:
            logger.error(f"Error fetching {server_type} tracks: {e}")
            return []
    
    async def _download_missing_tracks(self, unmatched_tracks: List[MatchResult]) -> int:
        downloaded_count = 0
        
        for match_result in unmatched_tracks:
            try:
                query = self.matching_engine.generate_download_query(match_result.spotify_track)
                logger.info(f"Attempting to download: {query}")
                
                download_id = await self.download_orchestrator.search_and_download_best(query, expected_track=match_result.spotify_track)
                
                if download_id:
                    downloaded_count += 1
                    logger.info(f"Download started for: {match_result.spotify_track.name}")
                else:
                    logger.warning(f"No download sources found for: {match_result.spotify_track.name}")
                
                await asyncio.sleep(1)
                
            except Exception as e:
                logger.error(f"Error downloading track: {e}")
        
        return downloaded_count
    
    def _create_error_result(self, playlist_name: str, errors: List[str]) -> SyncResult:
        return SyncResult(
            playlist_name=playlist_name,
            total_tracks=0,
            matched_tracks=0,
            synced_tracks=0,
            downloaded_tracks=0,
            failed_tracks=0,
            sync_time=datetime.now(),
            errors=errors,
            wishlist_added_count=0
        )
    
    def get_sync_preview(self, playlist_name: str) -> Dict[str, Any]:
        try:
            spotify_playlist = self._get_spotify_playlist(playlist_name)
            if not spotify_playlist:
                return {"error": f"Playlist '{playlist_name}' not found"}

            media_client, server_type = self._get_active_media_client()
            if not media_client or not hasattr(media_client, 'search_tracks'):
                return {"error": f"Active media server ({server_type}) doesn't support track search"}

            media_tracks = media_client.search_tracks("", limit=1000)

            match_results = self.matching_engine.match_playlist_tracks(
                spotify_playlist.tracks,
                media_tracks
            )

            stats = self.matching_engine.get_match_statistics(match_results)

            preview = {
                "playlist_name": playlist_name,
                "total_tracks": len(spotify_playlist.tracks),
                f"available_in_{server_type}": stats["matched_tracks"],
                "needs_download": stats["total_tracks"] - stats["matched_tracks"],
                "match_percentage": stats["match_percentage"],
                "confidence_breakdown": stats["confidence_distribution"],
                "tracks_preview": []
            }

            for result in match_results[:10]:
                track_info = {
                    "spotify_track": f"{result.spotify_track.name} - {result.spotify_track.artists[0]}",
                    f"{server_type}_match": getattr(result, 'plex_track', None).title if getattr(result, 'plex_track', None) else None,
                    "confidence": result.confidence,
                    "status": "available" if result.is_match else "needs_download"
                }
                preview["tracks_preview"].append(track_info)

            return preview

        except Exception as e:
            logger.error(f"Error generating sync preview: {e}")
            return {"error": str(e)}
    
    def get_library_comparison(self) -> Dict[str, Any]:
        try:
            spotify_playlists = self.spotify_client.get_user_playlists()
            spotify_track_count = sum(len(p.tracks) for p in spotify_playlists)

            media_client, server_type = self._get_active_media_client()
            if not media_client:
                return {"error": "No active media client available"}

            media_playlists = media_client.get_all_playlists() if hasattr(media_client, 'get_all_playlists') else []
            media_stats = media_client.get_library_stats() if hasattr(media_client, 'get_library_stats') else {}

            comparison = {
                "spotify": {
                    "playlists": len(spotify_playlists),
                    "total_tracks": spotify_track_count
                },
                server_type: {
                    "playlists": len(media_playlists),
                    "artists": media_stats.get("artists", 0),
                    "albums": media_stats.get("albums", 0),
                    "tracks": media_stats.get("tracks", 0)
                },
                "sync_potential": {
                    "estimated_matches": min(spotify_track_count, media_stats.get("tracks", 0)),
                    "potential_downloads": max(0, spotify_track_count - media_stats.get("tracks", 0))
                }
            }

            return comparison

        except Exception as e:
            logger.error(f"Error generating library comparison: {e}")
            return {"error": str(e)}

    def _handle_request_list_spotify_removal(self, pl_row, matched_tracks, profile_id):
        """Delete fulfilled tracks from the request list's upstream Spotify playlist.

        only a track the library holds under the SAME spotify id counts as
        fulfilled. the sync matcher is fuzzy, and a wrong match here deletes
        the wrong song from the user's real playlist. a track the library
        hasn't been enriched with a spotify id for yet just waits for a later
        sync."""
        from core.playlists.source_refs import _parse_spotify_ref, _SPOTIFY_ID_RE
        from database.music_database import MusicDatabase
        try:
            source = pl_row.get('source') or ''
            if source not in ('spotify', 'spotify_public'):
                return

            spotify_playlist_id = None
            upstream = pl_row.get('upstream_playlist_id')
            if upstream and _SPOTIFY_ID_RE.match(str(upstream)):
                spotify_playlist_id = str(upstream)
            else:
                parsed = _parse_spotify_ref(pl_row.get('description') or '')
                if parsed and parsed.get('type') == 'playlist':
                    spotify_playlist_id = parsed.get('id')
            if not spotify_playlist_id:
                logger.debug("Could not resolve Spotify playlist ID for request list removal")
                return

            db = MusicDatabase()
            spotify_track_ids = []
            skipped = 0
            for r in matched_tracks:
                t = r.spotify_track
                # the playlist's own id is what spotify knows the entry by
                tid = str(getattr(t, 'source_track_id', None) or getattr(t, 'id', None) or '')
                if not _SPOTIFY_ID_RE.match(tid):
                    continue
                lib_id = getattr(r.plex_track, 'ratingKey', None) or getattr(r.plex_track, 'id', None)
                held = _library_spotify_id(db, lib_id)
                if held and held in {tid, str(getattr(t, 'id', '') or '')}:
                    spotify_track_ids.append(tid)
                else:
                    skipped += 1

            if skipped:
                logger.info(f"Request list auto-removal: kept {skipped} track(s) not matched by spotify id")
            if not spotify_track_ids:
                return

            from core.metadata.registry import get_spotify_client_for_profile
            client = get_spotify_client_for_profile(profile_id) or self.spotify_client
            if client is None:
                return
            logger.info(f"Request list auto-removal: removing {len(spotify_track_ids)} fulfilled tracks from Spotify playlist {spotify_playlist_id}")
            res = client.remove_playlist_tracks(spotify_playlist_id, spotify_track_ids)
            if isinstance(res, dict) and not res.get('success', True):
                logger.warning(f"Request list auto-removal failed: {res.get('error')}")
        except Exception as e:
            logger.warning(f"Error during request list Spotify track removal: {e}")


def _library_spotify_id(db, library_track_id) -> Optional[str]:
    """the spotify id a library track is stored under, or None. the sync's
    track id is the active server's, so it resolves to the catalogue track
    the way get_track_by_server_id does: the mapping first, then the
    compatibility pair."""
    if library_track_id in (None, ''):
        return None
    try:
        from core.settings import config_manager
        server = config_manager.get_active_media_server()
        row = None
        with db._get_connection() as conn:
            for where in ("t.id = (SELECT m.entity_id FROM lib2_media_server_mappings m"
                          " WHERE m.entity_type='track' AND m.server_source=? AND m.server_id=?"
                          " LIMIT 1)",
                          "t.server_source=? AND t.server_id=?"):
                row = conn.execute(f"SELECT t.spotify_id FROM lib2_tracks t WHERE {where} LIMIT 1",
                                   (server, str(library_track_id))).fetchone()
                if row:
                    break
    except Exception as e:  # noqa: BLE001 - no proof means keep the track
        logger.debug("library spotify id lookup for %s failed: %s", library_track_id, e)
        return None
    value = row[0] if row else None
    return str(value) if value else None
