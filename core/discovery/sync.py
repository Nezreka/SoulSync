"""Background worker for the playlist sync task.

`run_sync_task(playlist_id, playlist_name, tracks_json, automation_id, profile_id,
playlist_image_url, deps)` is the function `sync_executor.submit(...)` invokes
to drive the entire playlist-sync workflow:

1. Convert frontend JSON tracks → SpotifyTrack/SpotifyPlaylist objects.
2. Normalize artist/album shapes for downstream wishlist parity.
3. Wire a progress_callback that updates `sync_states` + automation card.
4. Patch sync_service for database-only fallback when no media server is connected.
5. `run_async(sync_service.sync_playlist(...))` and capture the result.
6. Update sync_states to 'finished', push playlist poster image to Plex/Jellyfin/Emby,
   record sync history (with re-sync vs new-sync branching), emit
   `playlist_synced` event for automation engine, and persist sync status with a
   tracks_hash for smart-skip on the next scheduled sync.
7. On exception → mark error in sync_states + automation; finally clear progress
   callback + drop `_original_tracks_map` from sync_service.

Lifted verbatim from web_server.py. Wide dependency surface (sync_service,
sync_states, plex/jellyfin clients, automation engine, multiple helper funcs)
all injected via `SyncDeps`.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Callable

from core.spotify_client import Playlist as SpotifyPlaylist, Track as SpotifyTrack

logger = logging.getLogger(__name__)


@dataclass
class SyncDeps:
    """Bundle of cross-cutting deps the sync worker needs."""
    config_manager: Any
    sync_service: Any
    media_server_engine: Any
    automation_engine: Any
    run_async: Callable[..., Any]
    record_sync_history_start: Callable
    update_automation_progress: Callable
    update_and_save_sync_status: Callable
    sync_states: dict
    sync_lock: Any  # threading.Lock
    # Optional: post-sync download follow-up for mirrored-playlist automations.
    process_wishlist_automatically: Callable[..., Any] | None = None
    run_playlist_organize_download: Callable[..., Any] | None = None
    is_wishlist_actually_processing: Callable[[], bool] | None = None
    # Drops a playlist's stored smart-skip fingerprint after a failed sync.
    invalidate_sync_fingerprint: Callable[[str], None] | None = None


def _post_sync_automation_followup(
    deps: SyncDeps,
    *,
    automation_id: str,
    playlist_id: str,
    skip_wishlist_add: bool,
    organize_by_playlist: bool = False,
    result: Any,
) -> None:
    """Queue downloads after an automation sync finishes.

    Sync Playlist runs in a background thread and returns immediately, so a
    separate scheduled "Process Wishlist" action often runs on an empty wishlist.
    Organize-by-playlist skips sync-time wishlist adds and expects a folder
    download batch instead — that only ran in Playlist Pipeline before this hook.

    The organize batch is gated on ``organize_by_playlist`` itself, NOT on
    ``skip_wishlist_add`` (#1689): pipeline runs with wishlist skipping
    resolved on also pass skip_wishlist_add, and for them the missing
    tracks must go nowhere — starting an organize download batch here
    would download exactly what the user opted out of.
    """
    if not automation_id or not str(playlist_id).startswith('auto_mirror_'):
        return
    try:
        mirrored_id = int(str(playlist_id).replace('auto_mirror_', '', 1))
    except ValueError:
        return

    failed = int(getattr(result, 'failed_tracks', 0) or 0)
    wishlist_added = int(getattr(result, 'wishlist_added_count', 0) or 0)

    if skip_wishlist_add and not organize_by_playlist:
        # Wishlist adds were deliberately skipped for this sync (a pipeline
        # run with the skip resolved on) — nothing to queue, and the
        # "none added to wishlist" warning below must not fire for it.
        return

    if organize_by_playlist and skip_wishlist_add:
        org_fn = deps.run_playlist_organize_download
        if failed <= 0:
            return
        if not org_fn:
            logger.warning(
                "Organize-by-playlist sync left %s missing tracks but organize download is unavailable",
                failed,
            )
            deps.update_automation_progress(
                automation_id,
                log_line=f'{failed} missing — enable Playlist Pipeline or disable Organize by Playlist',
                log_type='warning',
            )
            return
        org_result = org_fn(mirrored_playlist_id=mirrored_id, automation_id=automation_id)
        status = org_result.get('status', 'unknown') if isinstance(org_result, dict) else 'unknown'
        reason = org_result.get('reason', '') if isinstance(org_result, dict) else ''
        log_type = 'success' if status == 'started' else 'warning'
        detail = f' ({reason})' if reason and status != 'started' else ''
        deps.update_automation_progress(
            automation_id,
            log_line=f'Organize download {status} for {failed} missing track(s){detail}',
            log_type=log_type,
        )
        return

    if wishlist_added <= 0:
        if failed > 0:
            deps.update_automation_progress(
                automation_id,
                log_line=f'{failed} missing but none added to wishlist — check logs',
                log_type='warning',
            )
        return

    proc_fn = deps.process_wishlist_automatically
    if not proc_fn:
        return
    is_busy = deps.is_wishlist_actually_processing
    if is_busy and is_busy():
        deps.update_automation_progress(
            automation_id,
            log_line=f'Added {wishlist_added} to wishlist; download worker already running',
            log_type='info',
        )
        return
    proc_fn(automation_id=automation_id)
    deps.update_automation_progress(
        automation_id,
        log_line=f'Started wishlist download for {wishlist_added} track(s)',
        log_type='success',
    )


def _source_artist_names(value):
    """the mirrored playlist's own artist names riding on a sync track (#2222),
    as plain strings. None when the track carries none."""
    if not isinstance(value, (list, tuple)):
        value = [value] if value else []
    names = []
    for entry in value:
        name = entry.get('name') if isinstance(entry, dict) else entry
        if isinstance(name, str) and name.strip() and name.strip() not in names:
            names.append(name.strip())
    return names or None


def _track_isrc(t):
    """the matched recording's isrc on a sync track: top level (deezer,
    tidal, itunes) or under external_ids (spotify). None when absent."""
    if not isinstance(t, dict):
        return None
    ext = t.get('external_ids')
    value = t.get('isrc') or (ext.get('isrc') if isinstance(ext, dict) else None)
    value = str(value or '').strip().upper()
    return value or None


async def _database_only_find_track(spotify_track, candidate_pool=None):
    """Database-only track matcher used when no media server is connected.

    Patched onto sync_service._find_track_in_media_server. Accepts
    ``candidate_pool`` for interface parity with the real matcher (sync_service
    calls it with candidate_pool=...); the DB path queries the library directly
    via check_track_exists, so it doesn't need the per-artist candidate cache —
    but it MUST accept the kwarg or sync raises "unexpected keyword argument
    'candidate_pool'". Module-level (not a nested closure) so it's importable
    and unit-tested.
    """
    logger.info(f"Database-only search for: '{spotify_track.name}' by {spotify_track.artists}")
    try:
        from database.music_database import MusicDatabase
        from core.settings import config_manager

        db = MusicDatabase()
        active_server = config_manager.get_active_media_server()
        original_title = spotify_track.name
        spotify_id = getattr(spotify_track, 'id', '') or ''

        # the discovered id first, then the playlist's own id: Find & Add files its
        # match under the latter, which a wing-it stub never equals (#1289)
        from core.sync.match_overrides import (
            cached_match_is_stale, drop_stale_cached_match, match_lookup_ids)
        # every name the artist goes by (#2222), same as the media matcher
        from core.sync.identity_match import (
            identity_cache_rows, known_artist_names, sync_artist_names)
        _source_names = sync_artist_names(spotify_track) or [str(a) for a in spotify_track.artists or []]
        _known_names = []

        def _known_artists():
            if not _known_names:
                _known_names.extend(known_artist_names(db, spotify_track) or _source_names)
            return _known_names

        def _cache_row_stale(**gate):
            # the source's own names first, the library's other names only
            # when those call it stale
            if not cached_match_is_stale(db, artists=_source_names, **gate):
                return False
            return cached_match_is_stale(db, artists=_known_artists(), **gate)

        for _match_id in match_lookup_ids(spotify_track):
            # --- Sync match cache fast-path ---
            try:
                cached = db.read_sync_match_cache(_match_id, active_server)
                if cached:
                    db_track_check = db.get_track_by_server_id(
                        cached['server_track_id'], active_server)
                    if db_track_check:
                        # #1721: same unchecked-cache trap as the media-server
                        # matcher — an auto-match cached by an older, buggier
                        # matcher (the pre-fix #1715 fallback) would pin the
                        # wrong song forever. Revalidate auto-shaped rows;
                        # a proven-stale row is dropped and matching falls
                        # through to the durable manual match / fresh matcher.
                        if _cache_row_stale(
                            title=original_title,
                            album=getattr(spotify_track, 'album', None),
                            server_source=active_server,
                            cached_track_id=cached['server_track_id'],
                            cached_track_row=db_track_check,
                            threshold=0.80,
                        ):
                            logger.info(
                                f"Sync cache stale for '{original_title}' — cached track "
                                f"{cached['server_track_id']} no longer matches under "
                                f"current rules; dropping the cached pairing")
                            drop_stale_cached_match(db, _match_id, active_server)
                        else:
                            class DatabaseTrackCached:
                                def __init__(self, db_t):
                                    self.ratingKey = db_t.id
                                    self.title = db_t.title
                                    self.id = db_t.id
                            logger.debug(f"Sync cache hit: '{original_title}' → server track {cached['server_track_id']}")
                            return DatabaseTrackCached(db_track_check), cached['confidence']
                    else:
                        logger.warning(f"Sync cache stale for '{original_title}' — track gone")
            except Exception as e:
                logger.debug("sync match cache fast-path failed: %s", e)
            # --- End cache fast-path ---

            # Durable manual library match (#787) — survives a library rescan (the
            # sync_match_cache above does not), so a user's Find & Add pairing keeps
            # sticking across auto-syncs instead of being re-matched from scratch (#895
            # follow-up). Self-heals a stale library id via the stored file path.
            try:
                from core.profile_context import get_current_profile_id
                m = db.find_manual_library_match_by_source_track_id(
                    get_current_profile_id(), str(_match_id), active_server)
                if m:
                    # the stored id is a catalogue id; every match path here
                    # answers with the server's id (#1417 records it)
                    from core.sync.match_overrides import manual_match_server_id
                    lib_id = m.get('library_track_id')
                    sid = manual_match_server_id(db, lib_id, active_server, m.get('library_track_id_kind'))
                    dt = db.get_track_by_server_id(sid, active_server) if sid else None
                    if not dt and m.get('library_file_path'):
                        new_id = db.find_track_id_by_file_path(m['library_file_path'])
                        sid = manual_match_server_id(db, new_id, active_server) if new_id else None
                        dt = db.get_track_by_server_id(sid, active_server) if sid else None
                    if dt:
                        class DatabaseTrackDurable:
                            def __init__(self, db_t):
                                self.ratingKey = db_t.id
                                self.title = db_t.title
                                self.id = db_t.id
                        logger.debug(f"Durable manual match hit: '{original_title}' → {lib_id}")
                        return DatabaseTrackDurable(dt), 1.0
            except Exception as e:
                logger.debug("durable manual match fast-path failed: %s", e)

        # the same song saved under another provider's id (#2222), same as
        # the media matcher
        try:
            _tried_ids = {str(i) for i in match_lookup_ids(spotify_track)}
            for cached in identity_cache_rows(db, original_title, _known_artists(), active_server):
                if str(cached.get('spotify_track_id')) in _tried_ids:
                    continue
                cached_row = db.get_track_by_server_id(cached['server_track_id'], active_server)
                if not cached_row:
                    continue
                if _cache_row_stale(
                        title=original_title, album=getattr(spotify_track, 'album', None),
                        server_source=active_server, cached_track_id=cached['server_track_id'],
                        cached_track_row=cached_row, threshold=0.80):
                    continue

                class DatabaseTrackIdentity:
                    def __init__(self, db_t):
                        self.ratingKey = db_t.id
                        self.title = db_t.title
                        self.id = db_t.id
                logger.info(f"Sync cache hit by title + artist for '{original_title}' → server track "
                            f"{cached['server_track_id']} (saved under source id {cached.get('spotify_track_id')})")
                return DatabaseTrackIdentity(cached_row), cached['confidence']
        except Exception as e:
            logger.debug("sync match cache identity lookup failed: %s", e)

        # exact spotify id (#1885), same as the media matcher. not cached,
        # see the note there
        try:
            from core.profile_context import get_current_profile_id
            from itertools import chain
            from core.sync.provider_match import honorable_isrc_rows, honorable_provider_rows
            # this matcher is patched onto sync_service, so the sync's own
            # profile wins over the ambient one
            try:
                from services.sync_service import _sync_profile_id
                _profile_id = _sync_profile_id.get()
            except Exception:
                _profile_id = None
            _profile_id = _profile_id or get_current_profile_id()
            # the spotify id's rows, then the isrc's (#2222)
            provider_row = next(chain(
                honorable_provider_rows(db, spotify_track, active_server, _profile_id),
                honorable_isrc_rows(db, spotify_track, active_server, _profile_id)), None)
            if provider_row is not None:
                def _pv(name):
                    return (provider_row.get(name) if isinstance(provider_row, dict)
                            else getattr(provider_row, name, None))

                class DatabaseTrackProvider:
                    def __init__(self):
                        self.ratingKey = _pv('id')
                        self.title = _pv('title')
                        self.id = _pv('id')
                        self.artist = _pv('artist_name') or ''
                        self.album = _pv('album_title') or ''

                logger.debug(f"Provider-ID match for '{original_title}' → {_pv('id')}")
                return DatabaseTrackProvider(), 1.0
        except Exception as e:
            logger.debug("provider-id match failed: %s", e)

        # an exact soundcloud upload is that one file: only the id-keyed legs
        # above may answer, never a library track with the same names
        from core.wishlist.soundcloud_exact import is_exact_id
        if any(is_exact_id(_id) for _id in match_lookup_ids(spotify_track)):
            logger.info(f"No id match for exact upload '{original_title}'; skipping the name matcher")
            return None, 0.0

        # Try each artist, then the playlist's own names for them (#2222). a
        # song nobody has by its title gets a second round by its length, same
        # as the media matcher
        from core.library2.same_cut import find_same_cut
        _names = list(sync_artist_names(spotify_track) or spotify_track.artists)
        _length = getattr(spotify_track, 'duration_ms', None)
        for artist, by_length in ([(name, False) for name in _names]
                                  + [(name, True) for name in _names if _length]):
            if isinstance(artist, str):
                artist_name = artist
            elif isinstance(artist, dict) and 'name' in artist:
                artist_name = artist['name']
            else:
                artist_name = str(artist)

            # #2331: the copy on the playlist's album wins
            from core.discovery.album_pref import album_name as _album_name
            _sync_album = _album_name(getattr(spotify_track, 'album', None)) or None

            def _look(title, name, by_length=by_length, album=_sync_album):
                if by_length:
                    return find_same_cut(db, title, name, _length, server_source=active_server, album=album)
                return db.check_track_exists(
                    title, name, confidence_threshold=0.80, server_source=active_server, prefer_album=album)

            db_track, confidence = _look(original_title, artist_name)

            if not (db_track and confidence >= 0.80):
                # #785: file/CSV playlists keep raw "Artist - Title" titles (unlike
                # YouTube, cleaned at ingest), which don't match the clean library
                # title. Retry with the canonical form (best-of, conservative).
                try:
                    from core.text.source_title import canonical_source_track
                    _canon_title, _canon_artist = canonical_source_track(original_title, artist_name)
                    if (_canon_title, _canon_artist) != (original_title, artist_name):
                        _alt_track, _alt_conf = _look(_canon_title, _canon_artist)
                        if _alt_track and _alt_conf > confidence:
                            db_track, confidence = _alt_track, _alt_conf
                except Exception as _canon_err:
                    logger.debug("canonical retry failed: %s", _canon_err)

            if db_track and confidence >= 0.80:
                logger.info(f"Database match: '{db_track.title}' (confidence: {confidence:.2f})")
                # #2235: no server id yet means nothing to send and nothing
                # to cache; the sync reports it as not on the server
                from core.sync.server_placement import server_item_id
                if server_item_id(db_track) is None:
                    from services.sync_service import NotOnServerTrack
                    logger.info(f"'{db_track.title}' is in the library but {active_server} "
                                f"has no id for it yet; it can't go on the playlist")
                    return NotOnServerTrack(db_track), confidence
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

                class DatabaseTrackMock:
                    def __init__(self, db_track):
                        self.ratingKey = db_track.id
                        self.title = db_track.title
                        self.id = db_track.id

                return DatabaseTrackMock(db_track), confidence

        logger.warning(f"No database match found for: '{original_title}'")
        return None, 0.0

    except Exception as e:
        logger.error(f"Database search error: {e}")
        return None, 0.0



def _record_library_membership(tracks_json, match_details) -> None:
    """Persist the sync matcher's per-track verdict onto mirrored playlist rows.

    Only mirrored playlists carry ``db_track_id`` (added by the sync_playlist
    handler), so every other caller of run_sync_task falls straight through.

    ``match_details[i]['index']`` indexes ``tracks_json`` directly: the
    conversion to SpotifyTrack objects is a plain 1:1 enumerate with an
    unconditional append, so nothing is dropped between the two. The index is
    still bounds-checked, because a silent off-by-one here would mark the WRONG
    tracks as owned and look entirely plausible.
    """
    if not match_details:
        return
    try:
        from database.music_database import get_database
        db = get_database()
        checked_at = int(time.time())
        written = 0
        for detail in match_details:
            idx = detail.get('index')
            if not isinstance(idx, int) or idx < 0 or idx >= len(tracks_json):
                continue
            db_track_id = (tracks_json[idx] or {}).get('db_track_id')
            if not db_track_id:
                continue
            found = detail.get('status') == 'found' or detail.get('owned_in_library') is True
            db.update_mirrored_track_extra_data(db_track_id, {
                'in_library': found,
                # which library row: the next sync's skip checks it still
                # exists, or a deleted file was never noticed (#1417)
                'library_track_id': ((detail.get('matched_track') or {}).get('id') or None) if found else None,
                # the sync matches by the server's id (review 5 W2-WB-2)
                'library_track_id_kind': 'server' if found else None,
                # Stamped so the count can say WHEN it was true. The flag is a
                # cache: deleting files outside SoulSync will not update it
                # until the next sync, and a number that cannot say how old it
                # is invites more trust than it has earned.
                'library_checked_at': checked_at,
                # the sync's verdict, so the mirror's library check
                # (core/playlists/library_check) leaves it alone
                'library_checked_via': 'sync',
                # on the server playlist, or why not (#2235). None when the
                # sync couldn't read the playlist back, so an old answer
                # never outlives the run that could have changed it
                'server_placement': detail.get('server_placement') if found else None,
                'server_placement_with': detail.get('folded_into') if found else None,
            })
            written += 1
        if written:
            logger.info(f"[Sync] Recorded library membership for {written} mirrored tracks")
    except Exception as e:  # noqa: BLE001 - never fail a completed sync over bookkeeping
        logger.warning(f"Failed to record library membership: {e}")

def _fingerprint_sync_id(playlist_id, resync_entry_id):
    """The sync id a scheduled run reads this playlist's fingerprint under.

    A re-sync from history runs as ``resync_<entry>_<ts>``, but the scheduled
    run checks the playlist's own id (``auto_mirror_<id>``), recorded on the
    history entry. Falls back to ``playlist_id`` when that can't be read."""
    if not resync_entry_id:
        return playlist_id
    try:
        from database.music_database import MusicDatabase
        entry = MusicDatabase().get_sync_history_entry(resync_entry_id)
        if entry and entry.get('playlist_id'):
            return str(entry['playlist_id'])
    except Exception as e:  # noqa: BLE001 - bookkeeping must never fail a sync
        logger.debug("resync fingerprint lookup failed: %s", e)
    return playlist_id


def _mirror_id_from_sync_id(playlist_id):
    """the mirror's row id behind a sync id. the pipeline syncs as
    auto_mirror_<id>, older callers pass the bare id. None for anything else."""
    text = str(playlist_id or '')
    if text.startswith('auto_mirror_'):
        text = text[len('auto_mirror_'):]
    return int(text) if text.isdigit() else None


def _sync_mirror_row(playlist_id, profile_id):
    try:
        mirror_id = _mirror_id_from_sync_id(playlist_id)
        if mirror_id is None:
            return None
        from database.music_database import get_database
        getter = getattr(get_database(), 'get_mirrored_playlist', None)
        return getter(mirror_id, profile_id=profile_id) if getter else None
    except Exception:
        return None


def _sync_cover_is_users(playlist_id, profile_id) -> bool:
    """the cover is the user's own pick, so it pushes every sync: a user
    playlist's, a custom cover on any playlist (custom_cover), or a cover the
    user just changed or restored that the server hasn't had yet (#2281)."""
    row = _sync_mirror_row(playlist_id, profile_id)
    return bool(row) and (row.get('source') == 'soulsync' or bool(row.get('custom_cover'))
                          or bool(row.get('cover_push_pending')))


def _sync_cover_row_image(playlist_id, profile_id, passed):
    """the cover to push. a caller can hand over the source's poster even when
    the user put their own on (or restored it), so the row wins when there is one."""
    row = _sync_mirror_row(playlist_id, profile_id)
    if row and (row.get('source') == 'soulsync' or row.get('custom_cover')
                or row.get('cover_push_pending')):
        return row.get('image_url') or passed
    return passed


def _sync_cover_pushed(playlist_id) -> None:
    mirror_id = _mirror_id_from_sync_id(playlist_id)
    if mirror_id is None:
        return
    try:
        from database.music_database import get_database
        clear = getattr(get_database(), 'clear_mirrored_playlist_cover_push_pending', None)
        if clear:
            clear(mirror_id)
    except Exception as e:
        logger.debug("[PLAYLIST IMAGE] couldn't clear the push flag for %s: %s", mirror_id, e)


def run_sync_task(*args, **kwargs):
    """The actual sync function that runs in the background thread.

    Holds the background workers paused for the whole run, the way a library
    scan does: they write in bursts all day, and a sync queued behind every
    one of them (a 75-track playlist took 20+ minutes next to them)."""
    from core import background_pause
    with background_pause.paused_for("playlist sync"):
        return _run_sync_task(*args, **kwargs)


def _run_sync_task(
    playlist_id,
    playlist_name,
    tracks_json,
    automation_id=None,
    profile_id=1,
    playlist_image_url='',
    deps: SyncDeps = None,
    sync_mode: str = 'reconcile',  # #1289: safer default (preserves server edits)
    skip_wishlist_add: bool = False,
    organize_by_playlist: bool = False,
    user_initiated: bool | None = None,
    is_request_list: bool = False,
    auto_remove_fulfilled: bool = False,
):
    """The actual sync function that runs in the background thread."""
    sync_states = deps.sync_states
    sync_lock = deps.sync_lock
    sync_service = deps.sync_service

    task_start_time = time.time()
    logger.info(f"[TIMING] _run_sync_task STARTED for playlist '{playlist_name}' at {time.strftime('%H:%M:%S')}")
    logger.info(f"Received {len(tracks_json)} tracks from frontend")

    # Record sync history start (skip for re-syncs triggered from history)
    _is_resync = playlist_id.startswith('resync_')
    _resync_entry_id = None
    sync_batch_id = f"sync_{playlist_id}_{int(time.time())}"
    if _is_resync:
        # Extract the original entry ID from resync_{entryId}_{timestamp}
        try:
            _resync_entry_id = int(playlist_id.split('_')[1])
        except (IndexError, ValueError):
            pass
    else:
        deps.record_sync_history_start(
            batch_id=sync_batch_id,
            playlist_id=playlist_id,
            playlist_name=playlist_name,
            tracks=tracks_json,
            is_album_download=False,
            album_context=None,
            artist_context=None,
            playlist_folder_mode=False,
            source_page='sync',
            # Whose sync this is, so the history stays per-profile and a later
            # re-add reproduces the same owner + Quality Profile (P1-04). The
            # per-track stamp is derived inside record_sync_history_start from
            # ``tracks``; that derivation used to live only in web_server, so
            # this path recorded NULL (R2-06).
            profile_id=profile_id,
        )

    try:
        # Recreate a Playlist object from the JSON data sent by the frontend
        # This avoids needing to re-fetch it from Spotify
        logger.info("Converting JSON tracks to SpotifyTrack objects...")

        # Store original track data with full album objects (for wishlist with cover art).
        # Shared with the sync-detail "re-add to wishlist" action so both build the
        # IDENTICAL payload (album→dict + images, artists→dicts). Copy-safe.
        from core.sync.wishlist_readd import build_original_tracks_map
        original_tracks_map = build_original_tracks_map(tracks_json)

        tracks = []
        for i, t in enumerate(tracks_json):
            # Handle album field - extract name if it's a dictionary
            raw_album = t.get('album', '')
            if isinstance(raw_album, dict) and 'name' in raw_album:
                album_name = raw_album['name']
            elif isinstance(raw_album, str):
                album_name = raw_album
            else:
                album_name = str(raw_album)
            
            # Extract image URL from album data if available
            _track_image = ''
            if isinstance(raw_album, dict):
                _imgs = raw_album.get('images', [])
                if _imgs and isinstance(_imgs, list) and len(_imgs) > 0:
                    _track_image = _imgs[0].get('url', '') if isinstance(_imgs[0], dict) else ''
            if not _track_image:
                _track_image = t.get('image_url', '')

            # Create SpotifyTrack objects with proper default values for missing fields
            track = SpotifyTrack(
                id=t.get('id', ''),
                name=t.get('name', ''),
                artists=t.get('artists', []),
                album=album_name,
                duration_ms=t.get('duration_ms', 0),
                popularity=t.get('popularity', 0),
                preview_url=t.get('preview_url'),
                external_urls=t.get('external_urls'),
                image_url=_track_image or None,
                source_track_id=t.get('source_track_id') or None,
                source_artists=_source_artist_names(t.get('source_artists')),
                isrc=_track_isrc(t),
            )
            tracks.append(track)
            if i < 3:  # Log first 3 tracks for debugging
                logger.info(f"  Track {i+1}: '{track.name}' by {track.artists}")
        
        logger.info(f"Created {len(tracks)} SpotifyTrack objects")
        
        playlist = SpotifyPlaylist(
            id=playlist_id, 
            name=playlist_name, 
            description=None,  # Not needed for sync
            owner="web_user",  # Placeholder  
            public=False,      # Default
            collaborative=False,  # Default
            tracks=tracks, 
            total_tracks=len(tracks)
        )
        logger.info(f"Created SpotifyPlaylist object: '{playlist.name}' with {playlist.total_tracks} tracks")

        first_callback_time = [None]  # Use list to allow modification in nested function
        
        def progress_callback(progress):
            """Callback to update the shared state."""
            if first_callback_time[0] is None:
                first_callback_time[0] = time.time()
                first_callback_duration = (first_callback_time[0] - task_start_time) * 1000
                logger.info(f"⏱️ [TIMING] FIRST progress callback at {time.strftime('%H:%M:%S')} (took {first_callback_duration:.1f}ms from start)")

            logger.info(f"PROGRESS CALLBACK: {progress.current_step} - {progress.current_track}")
            logger.error(f"   Progress: {progress.progress}% ({progress.matched_tracks}/{progress.total_tracks} matched, {progress.failed_tracks} failed)")

            with sync_lock:
                current_status = sync_states.get(playlist_id, {}).get("status")
                if current_status == "cancelled":
                    return
                sync_states[playlist_id] = {
                    "status": "syncing",
                    "playlist_name": playlist_name,
                    "progress": progress.__dict__ # Convert dataclass to dict
                }
                logger.info(f"   Updated sync_states for {playlist_id}")

            # Update automation progress card
            if automation_id:
                step = getattr(progress, 'current_step', '')
                track = getattr(progress, 'current_track', '')
                pct = getattr(progress, 'progress', 0)
                matched = getattr(progress, 'matched_tracks', 0)
                failed = getattr(progress, 'failed_tracks', 0)
                total = getattr(progress, 'total_tracks', 0)
                log_type = 'success' if 'matched' in step.lower() or 'found' in step.lower() else 'info'
                if 'not found' in step.lower() or 'failed' in step.lower():
                    log_type = 'error'
                deps.update_automation_progress(automation_id, progress=pct,
                    phase=f'Syncing: {step}',
                    processed=matched + failed, total=total,
                    current_item=track,
                    log_line=f'{track} — {step}' if track else step, log_type=log_type)
                
    except Exception as setup_error:
        logger.error(f"SETUP ERROR in _run_sync_task: {setup_error}")
        import traceback
        traceback.print_exc()
        with sync_lock:
            sync_states[playlist_id] = {
                "status": "error",
                "playlist_name": playlist_name,
                "error": f"Setup error: {str(setup_error)}"
            }
        if automation_id:
            deps.update_automation_progress(automation_id, status='error', progress=100,
                phase='Error', log_line=f'Setup error: {str(setup_error)}', log_type='error')
        return

    try:
        logger.info("Setting up sync service...")
        logger.info(f"   sync_service available: {sync_service is not None}")
        
        if sync_service is None:
            raise Exception("sync_service is None - not initialized properly")
            
        # Check sync service components
        logger.info(f"   spotify_client: {sync_service.spotify_client is not None}")
        _ms_engine = getattr(sync_service, '_engine', None)
        logger.info(f"   plex_client: {(_ms_engine.client('plex') if _ms_engine else None) is not None}")
        logger.info(f"   jellyfin_client: {(_ms_engine.client('jellyfin') if _ms_engine else None) is not None}")
        
        # Check media server connection before starting
        from core.settings import config_manager
        active_server = config_manager.get_active_media_server()
        logger.info(f"   Active media server: {active_server}")
        
        media_client, server_type = sync_service._get_active_media_client()
        logger.info(f"   Media client available: {media_client is not None}")
        
        if media_client:
            is_connected = media_client.is_connected()
            logger.info(f"   Media client connected: {is_connected}")
        
        # Check database access
        try:
            from database.music_database import MusicDatabase
            db = MusicDatabase()
            logger.debug(f"   Database initialized: {db is not None}")
        except Exception as db_error:
            logger.error(f"   Database initialization failed: {db_error}")
        
        logger.info("Attaching progress callback...")
        # Attach the progress callback
        sync_service.set_progress_callback(progress_callback, playlist.name)
        logger.info(f"Progress callback attached for playlist: {playlist.name}")

        # CRITICAL FIX: Add database-only fallback for web context
        # If media client is not connected, patch the sync service to use database-only matching
        if media_client is None or not media_client.is_connected():
            logger.info("Media client not connected - patching sync service for database-only matching")
            
            # Patch the matcher to the module-level database-only implementation
            # (importable + unit-tested; accepts candidate_pool for parity).
            sync_service._find_track_in_media_server = _database_only_find_track
            logger.info("Patched sync service to use database-only matching")

        sync_start_time = time.time()
        setup_duration = (sync_start_time - task_start_time) * 1000
        logger.info(f"⏱️ [TIMING] Setup completed at {time.strftime('%H:%M:%S')} (took {setup_duration:.1f}ms)")
        logger.info("Starting actual sync process with run_async()...")

        # Attach original tracks map to sync_service for wishlist with album images
        sync_service._original_tracks_map = original_tracks_map

        # skip_wishlist_add skips wishlisting entirely for this sync. Its
        # callers: organize-by-playlist (batch failure handling covers the
        # missing tracks separately) and pipeline runs whose resolved
        # wishlist skip is on (#1689). Wing It mode no longer forces a
        # blanket skip — the per-track is_stub_id()/should_wishlist_stub()
        # gate in sync_service now decides per track instead.
        with sync_lock:
            is_wing_it = sync_states.get(playlist_id, {}).get('wing_it', False)
        sync_service._skip_unmatched_wishlist = skip_wishlist_add
        sync_service._skip_wishlist = is_wing_it
        if skip_wishlist_add:
            logger.info(
                "Skipping sync-time wishlist for '%s' — wishlist adds are "
                "disabled for this sync",
                playlist_name,
            )

        # #993 — the source cover is pushed only to a BRAND-NEW playlist. Capture
        # whether the target already exists on the media server BEFORE the sync
        # creates/updates it (after the sync it always exists, so this must be read
        # now). An already-present playlist keeps its current cover — the art we set
        # on a prior sync, or one the user set by hand. Resolve the SAME server +
        # client the cover push below uses (deps.config_manager, not the module-level
        # one) so the check and the upload always agree, and default to "pre-existed"
        # on any error so an unverifiable case never stomps an existing cover.
        _playlist_preexisted = True
        playlist_image_url = _sync_cover_row_image(playlist_id, profile_id, playlist_image_url)
        # Only probe when a cover might actually be pushed below (there IS a source
        # cover, and the mode isn't one that always preserves the existing image) —
        # otherwise the extra playlist-list call is wasted.
        if playlist_image_url and sync_mode not in ('reconcile', 'append'):
            try:
                _cover_server = deps.config_manager.get_active_media_server()
                _cover_engine = deps.media_server_engine
                _cover_client = _cover_engine.client(_cover_server) if _cover_engine else None
                if _cover_server == 'navidrome' and _cover_client is not None:
                    # the playlist is the profile's user's when they have a login (#1265)
                    from services.sync_service import navidrome_client_for_profile
                    _cover_client = navidrome_client_for_profile(profile_id, _cover_client)
                elif _cover_server == 'plex' and _cover_client is not None:
                    from services.sync_service import plex_client_for_profile
                    _cover_client = plex_client_for_profile(profile_id, _cover_client)
                elif _cover_server in ('jellyfin', 'emby') and _cover_client is not None:
                    from services.sync_service import jellyfin_client_for_profile
                    _cover_client = jellyfin_client_for_profile(profile_id, _cover_client)
                if _cover_client is not None and hasattr(_cover_client, 'get_playlist_by_name'):
                    _playlist_preexisted = bool(_cover_client.get_playlist_by_name(playlist_name))
            except Exception as _pre_err:
                logger.debug(f"[PLAYLIST IMAGE] pre-sync existence check failed (assuming pre-existed): {_pre_err}")

        with sync_lock:
            if sync_states.get(playlist_id, {}).get("status") == "cancelled":
                logger.info(f"Sync for {playlist_id} was cancelled before sync_playlist call")
                return

        # Run the sync (this is a blocking call within this thread)
        sync_kwargs = {
            'download_missing': False,
            'profile_id': profile_id,
            'sync_mode': sync_mode,
            # only a caller that says so overrides the wishlist ignore-list
            # (#874), as in 3.6.1. reading "no automation id" as a click let
            # the nightly playlist pipeline and every sync-page sync re-queue
            # tracks the user had removed.
            'user_initiated': bool(user_initiated),
        }
        if is_request_list:
            sync_kwargs['is_request_list'] = is_request_list
        if auto_remove_fulfilled:
            sync_kwargs['auto_remove_fulfilled'] = auto_remove_fulfilled
        result = deps.run_async(sync_service.sync_playlist(playlist, **sync_kwargs))

        # Clear progress callback immediately to prevent race condition where a
        # late-firing progress callback overwrites the "finished" state below
        if sync_service:
            sync_service.clear_progress_callback(playlist.name)

        sync_duration = (time.time() - sync_start_time) * 1000
        total_duration = (time.time() - task_start_time) * 1000
        logger.info(f"⏱️ [TIMING] Sync completed at {time.strftime('%H:%M:%S')} (sync: {sync_duration:.1f}ms, total: {total_duration:.1f}ms)")
        logger.info(f"Sync process completed! Result type: {type(result)}")
        logger.info(f"   Result details: matched={getattr(result, 'matched_tracks', 'N/A')}, total={getattr(result, 'total_tracks', 'N/A')}")

        # Update final state on completion
        # Convert result to JSON-serializable dict (datetime/errors can't be emitted via SocketIO)
        # Exclude match_details (large) but include a summary of unmatched tracks
        result_dict = {
            k: (v.isoformat() if hasattr(v, 'isoformat') else v)
            for k, v in result.__dict__.items()
            if k != 'match_details'
        }
        # Include unmatched track names so the frontend can show which tracks failed
        match_details = getattr(result, 'match_details', None)
        if match_details:
            unmatched_summary = [
                {'name': d.get('name', ''), 'artist': d.get('artist', ''), 'image_url': d.get('image_url', '')}
                for d in match_details if d.get('status') == 'not_found'
            ]
            if unmatched_summary:
                result_dict['unmatched_tracks'] = unmatched_summary
        # A result carrying errors did not reach the server (a refused or
        # unverified playlist write). It used to land as "finished" with
        # 0 matched, so the pipeline counted it as a clean sync.
        sync_errors = [str(e) for e in (getattr(result, 'errors', None) or [])]
        sync_error = '; '.join(sync_errors)
        with sync_lock:
            current_status = sync_states.get(playlist_id, {}).get("status")
            if current_status == "cancelled":
                logger.info(f"Sync for {playlist_id} was cancelled - not setting finished")
                return
            sync_states[playlist_id] = {
                "status": "error" if sync_errors else "finished",
                "playlist_name": playlist_name,
                "progress": result_dict,
                "result": result_dict
            }
            if sync_errors:
                sync_states[playlist_id]["error"] = '; '.join(sync_errors)
        if sync_errors:
            logger.warning(f"Sync for {playlist_id} ended with errors: {'; '.join(sync_errors)}")
        else:
            logger.info(f"Sync finished for {playlist_id} - state updated")
        # Set playlist poster image if available (Plex, Jellyfin, Emby).
        # Don't log the URL itself — it may carry an auth token (Plex
        # X-Plex-Token / Jellyfin X-Emby-Token / Subsonic auth) that we
        # don't want persisted to app.log.
        _synced = getattr(result, 'synced_tracks', 0)
        logger.info(f"[PLAYLIST IMAGE] has_image={bool(playlist_image_url)}, synced_tracks={_synced}")
        # A user playlist's cover is the owner's explicit choice — there is no
        # upstream poster — so it pushes on every sync. same for a mirror's
        # generated cover, the user picked it over the source's. The first-sync-only /
        # preserve-existing rules below protect SOURCE posters (#993, #792,
        # #811): re-pushing those would clobber a cover the user set by hand
        # on the server.
        _cover_is_users = _sync_cover_is_users(playlist_id, profile_id)
        # An uploaded cover is a path on this server ("/api/user-playlists/<id>/
        # cover"): make it absolute so the clients can fetch it. Same-host is
        # the common case; a server on another box degrades to today's
        # best-effort False.
        _push_image_url = playlist_image_url
        # the row's image_url is NULL for a cover-less playlist, and .get()
        # hands that None straight through — guard it, or every such sync
        # dies here on AttributeError.
        _cover_local_path = None
        if _push_image_url and _push_image_url.startswith('/'):
            _port = int(os.environ.get('SOULSYNC_WEB_BIND_PORT', '8008'))
            _push_image_url = f"http://127.0.0.1:{_port}{_push_image_url.split('?')[0]}"
            # a SoulSync-local cover also exists as a file: Plex fetches URLs
            # itself, so 127.0.0.1 breaks when it runs in another container —
            # hand Plex the file instead (mkdir=False: this is a probe). the
            # others get it too: with a login or a PIN on, this server asking
            # its own address isn't signed in and gets a 401.
            if playlist_image_url.startswith('/api/user-playlists/'):
                try:
                    from core.playlists import user_playlists as _up
                    _cm = deps.config_manager
                    _base = getattr(_cm, 'base_dir', None) if _cm else None
                    _mirror_id = _mirror_id_from_sync_id(playlist_id)
                    _cand = _up.cover_path(_mirror_id, str(_base) if _base else None,
                                           mkdir=False) if _mirror_id is not None else ''
                    if _cand and os.path.isfile(_cand):
                        _cover_local_path = _cand
                except Exception:
                    _cover_local_path = None
        # Modes that edit a playlist in place (reconcile #792, append #811) must NOT
        # push the source image, and neither does a sync of a playlist that already
        # exists (#993) — either re-clobbers a user's custom poster. The source cover
        # is pushed only to a brand-new playlist (a genuine first mirror); after that
        # its cover is left alone. A one-off retroactive backfill is future work.
        if sync_errors:
            logger.info("[PLAYLIST IMAGE] sync failed — skipping image upload")
        elif sync_mode in ('reconcile', 'append') and not _cover_is_users:
            logger.info(f"[PLAYLIST IMAGE] {sync_mode} mode — preserving existing playlist image")
        elif playlist_image_url and _synced > 0 and _playlist_preexisted and not _cover_is_users:
            logger.info("[PLAYLIST IMAGE] playlist already existed — leaving its current cover untouched (#993)")
        elif playlist_image_url and _synced > 0:
            ok = False
            try:
                active_server = deps.config_manager.get_active_media_server()
                logger.info(f"[PLAYLIST IMAGE] active_server={active_server}")
                _engine = deps.media_server_engine
                if active_server == 'plex' and _engine and _engine.client('plex'):
                    from services.sync_service import plex_client_for_profile
                    _px = plex_client_for_profile(profile_id, _engine.client('plex'))
                    ok = _px.set_playlist_image(playlist_name, _push_image_url,
                                                local_path=_cover_local_path)
                    logger.info(f"[PLAYLIST IMAGE] Plex upload result: {ok}")
                elif active_server in ('jellyfin', 'emby') and _engine and _engine.client('jellyfin'):
                    from services.sync_service import jellyfin_client_for_profile
                    _jf = jellyfin_client_for_profile(profile_id, _engine.client('jellyfin'))
                    ok = _jf.set_playlist_image(playlist_name, _push_image_url,
                                                local_path=_cover_local_path)
                    logger.info(f"[PLAYLIST IMAGE] Jellyfin upload result: {ok}")
                elif active_server == 'navidrome' and _engine and _engine.client('navidrome'):
                    # Subsonic has no playlist-cover field, but Navidrome's native
                    # API accepts a multipart upload (same creds). See
                    # NavidromeClient.set_playlist_image.
                    from services.sync_service import navidrome_client_for_profile
                    _nd = navidrome_client_for_profile(profile_id, _engine.client('navidrome'))
                    ok = _nd.set_playlist_image(playlist_name, _push_image_url,
                                                local_path=_cover_local_path)
                    logger.info(f"[PLAYLIST IMAGE] Navidrome upload result: {ok}")
            except Exception as img_err:
                logger.error(f"[PLAYLIST IMAGE] Exception: {img_err}")
            if ok:
                _sync_cover_pushed(playlist_id)

        # Record sync history completion with per-track data
        try:
            matched = getattr(result, 'matched_tracks', 0)
            failed = getattr(result, 'failed_tracks', 0)
            synced = getattr(result, 'synced_tracks', 0)
            db = MusicDatabase()
            target_batch_id = sync_batch_id
            if _is_resync and _resync_entry_id:
                db.refresh_sync_history_entry(_resync_entry_id, matched, synced, failed)
                # For re-sync, get the batch_id from the original entry
                try:
                    entry = db.get_sync_history_entry(_resync_entry_id)
                    if entry:
                        target_batch_id = entry.get('batch_id', sync_batch_id)
                except Exception as e:
                    logger.debug("resync history lookup failed: %s", e)
            else:
                db.update_sync_history_completion(sync_batch_id, matched, synced, failed)

            # Save per-track match details from sync service
            match_details = getattr(result, 'match_details', None)
            if match_details:
                try:
                    track_results_json = json.dumps(match_details, default=str)
                    saved = db.update_sync_history_track_results(target_batch_id, track_results_json)
                    logger.info(f"[Sync History] Saved {len(match_details)} track results for batch {target_batch_id} (saved={saved})")
                except Exception as json_err:
                    logger.error(f"[Sync History] Failed to serialize track results: {json_err}")
            else:
                logger.warning(f"[Sync History] No match_details on SyncResult for batch {target_batch_id}")
        except Exception as e:
            logger.warning(f"Failed to record sync history completion: {e}")

        # Record which tracks are actually IN THE LIBRARY, per track.
        #
        # The matcher has just answered this for every track, correctly — it
        # handles the collaboration and casing differences that defeat a SQL
        # join ("Taylor Swift feat. HAIM" against a library holding "Taylor
        # Swift", "Empire of the Sun" against "Empire Of The Sun"). That answer
        # used to be summarised into counts and thrown away, so the library page
        # was left re-deriving it from string equality and undercounting badly.
        #
        # Written here rather than recomputed on read because recomputing is not
        # affordable: normalising names at query time turns the lookup into a
        # full scan of the tracks table PER track (measured — it does not
        # finish). Counting a stored flag costs nothing extra, since the batch
        # status query already scans these rows for `discovered`.
        _record_library_membership(tracks_json, getattr(result, 'match_details', None))

        if automation_id:
            matched = getattr(result, 'matched_tracks', 0)
            total = getattr(result, 'total_tracks', 0)
            failed = getattr(result, 'failed_tracks', 0)
            wishlist_added = getattr(result, 'wishlist_added_count', 0) or 0
            summary = (
                f'{matched}/{total} in library, {failed} missing'
                + (f', {wishlist_added} added to wishlist' if wishlist_added else '')
            )
            if sync_errors:
                deps.update_automation_progress(automation_id, status='error', progress=100,
                    phase='Sync failed',
                    log_line=f'Sync failed ({summary}): {"; ".join(sync_errors)}',
                    log_type='error')
            else:
                deps.update_automation_progress(automation_id, status='finished', progress=100,
                    phase='Sync complete',
                    log_line=f'Done: {summary}',
                    log_type='success')
            _post_sync_automation_followup(
                deps,
                automation_id=automation_id,
                playlist_id=playlist_id,
                skip_wishlist_add=skip_wishlist_add,
                organize_by_playlist=organize_by_playlist,
                result=result,
            )

        if sync_errors:
            # The server playlist write failed. The library membership above
            # and the automation's downloads still ran: the sync service keeps
            # going on purpose ("still wishlist what is missing"), and 3.6.1
            # started those downloads too. What a failed write must not do is
            # look like a success: no fingerprint, no playlist_synced event,
            # no saved sync status.
            logger.error("SYNC FAILED for %s: %s", playlist_id, sync_error)
            if deps.invalidate_sync_fingerprint:
                deps.invalidate_sync_fingerprint(
                    _fingerprint_sync_id(playlist_id, _resync_entry_id))
            return

        # Emit playlist_synced event for automation engine
        try:
            if deps.automation_engine:
                from core.automation.owners import owned
                # the playlist's owner, whoever's thread ran the sync
                deps.automation_engine.emit('playlist_synced', owned({
                    'playlist_name': playlist_name,
                    'total_tracks': str(getattr(result, 'total_tracks', 0)),
                    'matched_tracks': str(getattr(result, 'matched_tracks', 0)),
                    'synced_tracks': str(getattr(result, 'synced_tracks', 0)),
                    'failed_tracks': str(getattr(result, 'failed_tracks', 0)),
                }, profile_id))
        except Exception as e:
            logger.debug("playlist_synced emit failed: %s", e)

        # Save sync status with match counts and track hash for smart-skip on next scheduled sync
        import hashlib as _hl
        _track_ids_str = ','.join(sorted(t.get('id', '') for t in tracks_json))
        _tracks_hash = _hl.md5(_track_ids_str.encode()).hexdigest()
        _mirror_tracks_hash = None
        if str(playlist_id).startswith('auto_mirror_'):
            try:
                _mp_id = int(str(playlist_id).replace('auto_mirror_', '', 1))
                from database.music_database import MusicDatabase
                _mtracks = MusicDatabase().get_mirrored_playlist_tracks(_mp_id)
                _mids = ','.join(
                    sorted(t.get('source_track_id', '') or '' for t in _mtracks if t.get('source_track_id'))
                )
                _mirror_tracks_hash = _hl.md5(_mids.encode()).hexdigest() if _mids else ''
            except Exception as e:
                logger.debug("mirror_tracks_hash for sync status: %s", e)
        snapshot_id = getattr(playlist, 'snapshot_id', None)
        # Remember which Quality Profile this run used, so the next scheduled
        # run can tell "nothing changed" from "same tracks, new profile" (P1-03).
        _synced_quality_profile_id = None
        for _t in tracks_json or []:
            if isinstance(_t, dict) and _t.get('quality_profile_id') is not None:
                _synced_quality_profile_id = _t['quality_profile_id']
                break
        _status_kwargs = dict(
            matched_tracks=getattr(result, 'matched_tracks', 0),
            total_tracks=getattr(result, 'total_tracks', 0),
            discovered_tracks=len(tracks_json),
            tracks_hash=_tracks_hash,
            quality_profile_id=_synced_quality_profile_id,
            # the mode it ran in, so the next scheduled run sees a mode
            # change as a change (#1704)
            sync_mode=sync_mode,
            # matched but not on the server playlist (#2235): the next
            # scheduled run must not skip while any are left
            unplaced_tracks=getattr(result, 'unplaced_tracks', 0) or 0,
        )
        if _mirror_tracks_hash is not None:
            _status_kwargs['mirror_tracks_hash'] = _mirror_tracks_hash
        deps.update_and_save_sync_status(playlist_id, playlist_name, playlist.owner, snapshot_id, **_status_kwargs)

    except Exception as e:
        logger.error(f"SYNC FAILED for {playlist_id}: {e}")
        import traceback
        traceback.print_exc()
        with sync_lock:
            current_status = sync_states.get(playlist_id, {}).get("status")
            if current_status == "cancelled":
                logger.info(f"Sync for {playlist_id} was cancelled - ignoring exception {e}")
                return
            sync_states[playlist_id] = {
                "status": "error",
                "playlist_name": playlist_name,
                "error": str(e)
            }
        if automation_id:
            deps.update_automation_progress(automation_id, status='error', progress=100,
                phase='Error', log_line=f'Sync failed: {str(e)}', log_type='error')
    finally:
        logger.info(f"Cleaning up progress callback for {playlist.name}")
        # Clean up the callback
        if sync_service:
            sync_service.clear_progress_callback(playlist.name)
            # Clean up original tracks map
            if hasattr(sync_service, '_original_tracks_map'):
                del sync_service._original_tracks_map
        logger.info(f"Cleanup completed for {playlist_id}")
