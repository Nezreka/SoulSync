"""Background worker for the automatic watchlist artist scan.

`process_watchlist_scan_automatically(automation_id, profile_id, deps)` is
the orchestrator the automation engine schedules (or the user manually
triggers) to scan watchlisted artists for new releases. Strict 1:1 lift
of the original web_server.py helper.

Parity note:
The original mutated `watchlist_auto_scanning`,
`watchlist_auto_scanning_timestamp`, and `watchlist_scan_state` as
module globals (with a leading `global` decl). Here those names are
exposed through the `WatchlistAutoScanDeps` proxy as Python properties,
so the lifted body keeps the same `name = value` / `name[key] = value`
shape. The property setters fan writes back to web_server.py via
callback pairs so external sentinel checks (id() comparison in the
automation handler) still detect a state-dict swap.

The only line that drops out of byte parity is the original `global`
declaration itself — Python doesn't need it here since the names are
now `deps.X` attribute accesses.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

logger = logging.getLogger(__name__)


def _start_scan_heartbeat(deps, interval: float = 60.0):
    """H7: tick the scan heartbeat while the scan thread is alive.

    The stuck detector (web_server.check_and_recover_stuck_flags /
    is_watchlist_actually_scanning) only resets the scan flag when the
    heartbeat itself is stale — so a healthy multi-hour scan (whose
    mandatory per-artist sleeps exceed the 900s stuck timeout) is never
    reset mid-run, which used to start a second overlapping scan.
    Returns a ``stop()`` callable; the heartbeat must never kill a scan.
    """
    stop_event = threading.Event()

    def _loop():
        while not stop_event.wait(interval):
            try:
                with deps.watchlist_timer_lock:
                    if deps.watchlist_auto_scanning:
                        deps.watchlist_auto_scanning_heartbeat = time.time()
            except Exception as _hb_err:
                logger.debug("watchlist heartbeat tick failed: %s", _hb_err)

    thread = threading.Thread(target=_loop, daemon=True, name="watchlist-scan-heartbeat")
    thread.start()

    def _stop():
        stop_event.set()

    return _stop


@dataclass
class WatchlistAutoScanDeps:
    """Bundle of cross-cutting deps the watchlist auto-scan needs.

    The three watchlist globals (auto_scanning flag, timestamp, and
    scan_state dict) are exposed as Python properties so the lifted
    function body can write to them with `name = value` syntax —
    the property setters fan the writes back to web_server.py.
    """
    app: Any  # Flask app for app_context()
    spotify_client: Any
    automation_engine: Any
    watchlist_timer_lock: Any  # threading.Lock
    is_watchlist_actually_scanning: Callable[[], bool]
    pause_enrichment_workers: Callable[[str], dict]
    resume_enrichment_workers: Callable[[dict, str], None]
    update_automation_progress: Callable
    add_activity_item: Callable
    _get_auto_scanning: Callable[[], bool]
    _set_auto_scanning: Callable[[bool], None]
    _get_auto_scanning_timestamp: Callable[[], float]
    _set_auto_scanning_timestamp: Callable[[float], None]
    _get_auto_scanning_heartbeat: Callable[[], float]
    _set_auto_scanning_heartbeat: Callable[[float], None]
    _get_watchlist_scan_state: Callable[[], dict]
    _set_watchlist_scan_state: Callable[[dict], None]
    get_deezer_client: Any = None  # () -> DeezerClient | None (label-phase cover/track resolution)

    @property
    def watchlist_auto_scanning(self) -> bool:
        return self._get_auto_scanning()

    @watchlist_auto_scanning.setter
    def watchlist_auto_scanning(self, value: bool) -> None:
        self._set_auto_scanning(value)

    @property
    def watchlist_auto_scanning_timestamp(self) -> float:
        return self._get_auto_scanning_timestamp()

    @watchlist_auto_scanning_timestamp.setter
    def watchlist_auto_scanning_timestamp(self, value: float) -> None:
        self._set_auto_scanning_timestamp(value)

    @property
    def watchlist_auto_scanning_heartbeat(self) -> float:
        return self._get_auto_scanning_heartbeat()

    @watchlist_auto_scanning_heartbeat.setter
    def watchlist_auto_scanning_heartbeat(self, value: float) -> None:
        self._set_auto_scanning_heartbeat(value)

    @property
    def watchlist_scan_state(self) -> dict:
        return self._get_watchlist_scan_state()

    @watchlist_scan_state.setter
    def watchlist_scan_state(self, value: dict) -> None:
        self._set_watchlist_scan_state(value)


def process_watchlist_scan_automatically(automation_id=None, profile_id=None, deps: WatchlistAutoScanDeps = None):
    """Main automatic scanning logic that runs in background thread.

    Args:
        automation_id: ID of the automation triggering this scan
        profile_id: If provided, only scan this profile's watchlist (manual trigger).
                    If None, scan all profiles (scheduled automation).
    """
    scope_label = f"profile {profile_id}" if profile_id else "all profiles"
    logger.info(f"[Auto-Watchlist] Timer triggered - starting automatic watchlist scan ({scope_label})...")

    _ew_state = {}
    _stop_heartbeat = None

    try:
        # CRITICAL FIX: Use smart stuck detection BEFORE acquiring lock
        # This prevents deadlock and handles stuck flags (2-hour timeout)
        if deps.is_watchlist_actually_scanning():
            logger.info("[Auto-Watchlist] Already scanning (verified with stuck detection), skipping.")
            return

        with deps.watchlist_timer_lock:
            # Re-check inside lock to handle race conditions
            if deps.watchlist_auto_scanning:
                logger.info("[Auto-Watchlist] Already scanning (race condition check), skipping.")
                return

            # Set flag and timestamp
            import time
            deps.watchlist_auto_scanning = True
            deps.watchlist_auto_scanning_timestamp = time.time()
            deps.watchlist_auto_scanning_heartbeat = time.time()
            logger.info(f"[Auto-Watchlist] Flag set at timestamp {deps.watchlist_auto_scanning_timestamp}")

        # H7: heartbeat so the stuck detector can tell a live multi-hour scan
        # from a dead one — without it the 900s stuck timeout fires mid-scan
        # (mandatory per-artist sleeps exceed it) and a second scan starts on
        # top of the first. Stopped in the finally below.
        _stop_heartbeat = _start_scan_heartbeat(deps)

        # Use app context for database operations
        with deps.app.app_context():
            from core.watchlist_scanner import get_watchlist_scanner
            from database.music_database import get_database

            database = get_database()

            # Determine which profiles to scan
            if profile_id:
                # Manual trigger — scan only the triggering profile
                scan_profiles = [{'id': profile_id}]
            else:
                # Scheduled automation — scan all profiles
                scan_profiles = database.get_all_profiles()

            watchlist_count = sum(database.get_watchlist_count(profile_id=p['id']) for p in scan_profiles)
            profile_label = f"profile {profile_id}" if profile_id else f"{len(scan_profiles)} profiles"
            logger.info(f"[Auto-Watchlist] Watchlist count check: {watchlist_count} artists found ({profile_label})")

            if watchlist_count == 0:
                logger.warning("ℹ️ [Auto-Watchlist] No artists in watchlist for auto-scanning.")
                with deps.watchlist_timer_lock:
                    deps.watchlist_auto_scanning = False
                    deps.watchlist_auto_scanning_timestamp = 0
                return

            if not deps.spotify_client or not deps.spotify_client.is_authenticated():
                logger.info("ℹ️ [Auto-Watchlist] Spotify client not available or not authenticated.")
                with deps.watchlist_timer_lock:
                    deps.watchlist_auto_scanning = False
                    deps.watchlist_auto_scanning_timestamp = 0
                return

            logger.info(f"[Auto-Watchlist] Found {watchlist_count} artists in watchlist, starting automatic scan...")
            deps.update_automation_progress(automation_id, progress=5, phase='Loading watchlist',
                                         log_line=f'{watchlist_count} artists ({profile_label})', log_type='info')

            # Get list of artists to scan
            watchlist_artists = []
            for p in scan_profiles:
                watchlist_artists.extend(database.get_watchlist_artists(profile_id=p['id']))
            scanner = get_watchlist_scanner(deps.spotify_client)
            all_profiles = scan_profiles  # Used later for discovery pool population

            for p in scan_profiles:
                try:
                    filled = scanner.backfill_watchlist_artist_images(p['id'])
                    if filled:
                        logger.info(f"Backfilled {filled} watchlist artist images for profile {p['id']}")
                except Exception as img_err:
                    logger.error(f"Image backfill error for profile {p['id']}: {img_err}")

            # Initialize detailed progress tracking (same as manual scan)
            deps.watchlist_scan_state = {
                'status': 'scanning',
                'started_at': datetime.now(),
                'total_artists': len(watchlist_artists),
                'current_artist_index': 0,
                'current_artist_name': '',
                'current_artist_image_url': '',
                'current_phase': 'starting',
                'albums_to_check': 0,
                'albums_checked': 0,
                'current_album': '',
                'current_album_image_url': '',
                'current_track_name': '',
                'tracks_found_this_scan': 0,
                'tracks_added_this_scan': 0,
                'recent_wishlist_additions': [],
                'results': [],
                'summary': {},
                'error': None,
                'cancel_requested': False,
                # #933: stamp these so this scan lands in the History modal too —
                # the scanner fills scan_track_events; persist_scan_run reads both.
                'scan_run_id': datetime.now().strftime('%Y%m%d-%H%M%S'),
                'scan_track_events': [],
            }

            scan_results = []

            # Pause enrichment workers during scan to reduce API contention
            _ew_state = deps.pause_enrichment_workers('auto-watchlist scan')

            def _scan_progress(event_type, payload):
                if event_type == 'scan_started':
                    deps.update_automation_progress(
                        automation_id,
                        progress=5,
                        phase='Loading watchlist',
                        log_line=f"{len(watchlist_artists)} artists ({profile_label})",
                        log_type='info',
                    )
                elif event_type == 'matching_sources':
                    # The phase BEFORE any artist is scanned: every artist is
                    # matched against every other metadata provider, one lookup
                    # each. For a few hundred artists that is the longest part of
                    # the run, and the card used to sit on 'Loading watchlist' at
                    # 5% for all of it, which reads as a hang (#1240).
                    done = payload.get('artists_done', 0)
                    artists_total = max(1, payload.get('artists_total', 1))
                    src_no = payload.get('source_number', 1)
                    src_total = max(1, payload.get('source_total', 1))
                    # the whole matching phase occupies the 5-10% band, so the
                    # artist loop still owns 10-95 and nothing goes backwards
                    within = (done / artists_total) / src_total
                    pct = 5 + (((src_no - 1) / src_total) + within) * 5
                    deps.update_automation_progress(
                        automation_id,
                        progress=pct,
                        phase=(f"Matching to {payload.get('source', '')} "
                               f"({done}/{artists_total} artists)"),
                        processed=done,
                        total=artists_total,
                    )
                elif event_type == 'artist_started':
                    total = max(1, payload.get('total_artists', len(watchlist_artists)))
                    idx = payload.get('artist_index', 1)
                    artist_name = payload.get('artist_name', '')
                    # 10-95, because 5-10 now belongs to the source-matching
                    # phase that runs before this loop. Leaving this at 5 would
                    # send the bar BACKWARDS from 10% to 5% the moment the first
                    # artist started.
                    pct = 10 + ((idx - 1) / total) * 85
                    deps.update_automation_progress(
                        automation_id,
                        progress=pct,
                        phase=f'Scanning: {artist_name} ({idx}/{total})',
                        current_item=artist_name,
                        processed=idx - 1,
                        total=total,
                    )
                elif event_type == 'artist_completed':
                    artist_name = payload.get('artist_name', '')
                    new_tracks = payload.get('new_tracks_found', 0)
                    added = payload.get('tracks_added_to_wishlist', 0)
                    if new_tracks > 0:
                        # "New Release Found", for the profile watching this
                        # artist (one event per watch row)
                        try:
                            if deps.automation_engine:
                                from core.automation.owners import owned
                                from core.notify.variables import new_release_vars
                                deps.automation_engine.emit('watchlist_new_release', owned({
                                    'artist': artist_name,
                                    'new_tracks': str(new_tracks),
                                    'added_to_wishlist': str(added),
                                    **new_release_vars(payload.get('found')),
                                }, payload.get('owner_profile_id') or payload.get('profile_id')))
                        except Exception as e:
                            logger.debug("watchlist_new_release emit failed: %s", e)
                        deps.update_automation_progress(
                            automation_id,
                            log_line=f'{artist_name} — {new_tracks} new, {added} added',
                            log_type='success',
                        )
                    else:
                        deps.update_automation_progress(
                            automation_id,
                            log_line=f'{artist_name} — no new tracks',
                            log_type='skip',
                        )
                elif event_type == 'artist_error':
                    artist_name = payload.get('artist_name', '')
                    error_message = payload.get('error_message', 'error')
                    deps.update_automation_progress(
                        automation_id,
                        log_line=f'{artist_name} — error: {error_message[:60]}',
                        log_type='error',
                    )
                elif event_type == 'cancelled':
                    deps.update_automation_progress(
                        automation_id,
                        progress=100,
                        phase='Cancelled by user',
                        log_line='Scan cancelled by user',
                        log_type='warning',
                    )
                elif event_type == 'scan_completed':
                    deps.update_automation_progress(
                        automation_id,
                        progress=95,
                        phase='Scan complete',
                        log_line=(
                            f"Scanned {payload.get('successful_scans', 0)} artists — "
                            f"{payload.get('new_tracks_found', 0)} new tracks, "
                            f"{payload.get('tracks_added_to_wishlist', 0)} added to wishlist"
                        ),
                        log_type='success' if payload.get('new_tracks_found', 0) > 0 else 'info',
                    )

            scan_results = scanner.scan_watchlist_artists(
                watchlist_artists,
                scan_state=deps.watchlist_scan_state,
                progress_callback=_scan_progress,
                cancel_check=lambda: deps.watchlist_scan_state.get('cancel_requested'),
            )

            # Label phase — SAME shared helper as the manual scan, so the
            # scheduled automation ALSO grabs new label releases (additive, no
            # split path) and shows them in the same live state.
            _lbl_tracks = 0
            if not deps.watchlist_scan_state.get('cancel_requested', False):
                try:
                    from core.automation.handlers.scan_watchlist_labels import run_label_scan_phase
                    _lbl_prof = profile_id or (scan_profiles[0]['id'] if scan_profiles else 1)
                    _lbl_tracks = run_label_scan_phase(
                        deps.watchlist_scan_state, database=database,
                        get_deezer=getattr(deps, 'get_deezer_client', None), profile_id=_lbl_prof)
                except Exception as _lbl_err:
                    logger.error(f"[Auto-Watchlist] label phase failed: {_lbl_err}")

            # Update state with results (skip if cancelled — already set by cancel handler)
            was_cancelled = deps.watchlist_scan_state.get('cancel_requested', False)
            if not was_cancelled:
                successful_scans = [r for r in scan_results if r.success]
                total_new_tracks = sum(r.new_tracks_found for r in successful_scans)
                total_added_to_wishlist = sum(r.tracks_added_to_wishlist for r in successful_scans)

                deps.watchlist_scan_state['status'] = 'completed'
                deps.watchlist_scan_state['results'] = scan_results
                deps.watchlist_scan_state['completed_at'] = datetime.now()
                try:
                    _labels_scanned = len(database.get_watchlist_labels() or [])
                except Exception:
                    # a label COUNT for the summary must never abort an otherwise
                    # successful artist scan — labels are additive (mirrors the
                    # defensive label phase above).
                    _labels_scanned = 0
                deps.watchlist_scan_state['summary'] = {
                    'total_artists': len(scan_results),
                    'successful_scans': len(successful_scans),
                    'new_tracks_found': total_new_tracks + _lbl_tracks,
                    'tracks_added_to_wishlist': total_added_to_wishlist + _lbl_tracks,
                    'labels_scanned': _labels_scanned,
                    'label_tracks_added': _lbl_tracks,
                }

                logger.info(f"Automatic watchlist scan completed: {len(successful_scans)}/{len(scan_results)} artists scanned successfully")
                logger.info(f"Found {total_new_tracks} new tracks, added {total_added_to_wishlist} to wishlist")
                deps.update_automation_progress(automation_id, progress=95, phase='Scan complete',
                                             log_line=f'Scanned {len(successful_scans)} artists — {total_new_tracks} new tracks, {total_added_to_wishlist} added to wishlist',
                                             log_type='success' if total_new_tracks > 0 else 'info')
            else:
                total_new_tracks = deps.watchlist_scan_state.get('summary', {}).get('new_tracks_found', 0)
                total_added_to_wishlist = deps.watchlist_scan_state.get('summary', {}).get('tracks_added_to_wishlist', 0)
                logger.warning("Automatic watchlist scan cancelled — skipping post-scan steps")

            # #933: record this run in the History ledger — same helper the manual
            # scan uses, so scheduled scans show up alongside manual ones.
            try:
                from core.watchlist.scan_history import persist_scan_run
                persist_scan_run(
                    database, deps.watchlist_scan_state,
                    profile_id=profile_id, was_cancelled=was_cancelled,
                )
            except Exception as _hist_err:
                logger.error(f"Failed to persist watchlist scan run: {_hist_err}")

            # Post-scan steps — skip if cancelled
            if not was_cancelled:
                # Populate discovery pool from similar artists (per-profile)
                logger.info("Starting discovery pool population...")
                deps.watchlist_scan_state['current_phase'] = 'populating_discovery_pool'
                deps.update_automation_progress(automation_id, progress=96, phase='Populating discovery pool',
                                             log_line='Building discovery pool from similar artists...', log_type='info')
                try:
                    def _discovery_progress(event_type, message):
                        if event_type == 'artist':
                            deps.update_automation_progress(automation_id, phase=f'Discovery pool: {message}',
                                                         log_line=message, log_type='info',
                                                         current_item=message)
                        elif event_type == 'phase':
                            deps.update_automation_progress(automation_id, phase=message,
                                                         log_line=message, log_type='info')
                        elif event_type == 'success':
                            deps.update_automation_progress(automation_id,
                                                         log_line=message, log_type='success')
                        elif event_type == 'skip':
                            deps.update_automation_progress(automation_id,
                                                         log_line=message, log_type='info')

                    for p in all_profiles:
                        scanner.populate_discovery_pool(profile_id=p['id'], progress_callback=_discovery_progress)
                    logger.info("Discovery pool population complete")
                except Exception as discovery_error:
                    logger.error(f"Error populating discovery pool: {discovery_error}")
                    import traceback
                    traceback.print_exc()
                    deps.update_automation_progress(automation_id,
                                                 log_line=f'Discovery pool error: {discovery_error}', log_type='error')

                # Update ListenBrainz playlists cache
                logger.info("Starting ListenBrainz playlists update...")
                deps.watchlist_scan_state['current_phase'] = 'updating_listenbrainz'
                deps.update_automation_progress(automation_id, progress=97, phase='Updating ListenBrainz',
                                             log_line='Fetching ListenBrainz playlists...', log_type='info')
                try:
                    from core.listenbrainz_manager import ListenBrainzManager
                    db = get_database()
                    db_path = str(db.database_path)
                    lb_profiles = db.get_profiles_with_listenbrainz()
                    if lb_profiles:
                        for lb_prof in lb_profiles:
                            lb_manager = ListenBrainzManager(db_path, profile_id=lb_prof['id'], token=lb_prof['token'], base_url=lb_prof['base_url'])
                            lb_result = lb_manager.update_all_playlists()
                            if lb_result.get('success'):
                                summary = lb_result.get('summary', {})
                                logger.info(f"ListenBrainz update complete for profile {lb_prof['id']}: {summary}")
                                deps.update_automation_progress(automation_id,
                                                             log_line=f'ListenBrainz (profile {lb_prof["id"]}): playlists updated', log_type='success')
                    else:
                        lb_manager = ListenBrainzManager(db_path)
                        lb_result = lb_manager.update_all_playlists()
                        if lb_result.get('success'):
                            summary = lb_result.get('summary', {})
                            logger.info(f"ListenBrainz update complete (global): {summary}")
                            deps.update_automation_progress(automation_id,
                                                         log_line='ListenBrainz: playlists updated', log_type='success')
                        else:
                            logger.error(f"ListenBrainz update had issues: {lb_result.get('error', 'Unknown error')}")
                            deps.update_automation_progress(automation_id,
                                                         log_line=f'ListenBrainz: {lb_result.get("error", "Unknown error")}', log_type='error')
                except Exception as lb_error:
                    logger.error(f"Error updating ListenBrainz: {lb_error}")
                    import traceback
                    traceback.print_exc()
                    deps.update_automation_progress(automation_id,
                                                 log_line=f'ListenBrainz error: {lb_error}', log_type='error')

                # Update current seasonal playlist (weekly refresh)
                logger.info("Starting seasonal content update...")
                deps.watchlist_scan_state['current_phase'] = 'updating_seasonal'
                deps.update_automation_progress(automation_id, progress=98, phase='Updating seasonal content',
                                             log_line='Checking seasonal playlists...', log_type='info')
                try:
                    from core.seasonal_discovery import get_seasonal_discovery_service
                    seasonal_service = get_seasonal_discovery_service(deps.spotify_client, database)

                    # Only update the current active season
                    current_season = seasonal_service.get_current_season()
                    if current_season:
                        if seasonal_service.should_populate_seasonal_content(current_season, days_threshold=7):
                            logger.info(f"Updating {current_season} seasonal content...")
                            deps.update_automation_progress(automation_id,
                                                         log_line=f'Updating {current_season} seasonal content...', log_type='info')
                            seasonal_service.populate_seasonal_content(current_season)
                            seasonal_service.curate_seasonal_playlist(current_season)
                            logger.info(f"{current_season.capitalize()} seasonal content updated")
                            deps.update_automation_progress(automation_id,
                                                         log_line=f'{current_season.capitalize()} seasonal content updated', log_type='success')
                        else:
                            logger.info(f"{current_season.capitalize()} seasonal content recently updated, skipping")
                            deps.update_automation_progress(automation_id,
                                                         log_line=f'{current_season.capitalize()} seasonal content up to date', log_type='info')
                    else:
                        logger.warning("ℹ️ No active season at this time")
                        deps.update_automation_progress(automation_id,
                                                     log_line='No active season', log_type='info')
                except Exception as seasonal_error:
                    logger.error(f"Error updating seasonal content: {seasonal_error}")
                    import traceback
                    traceback.print_exc()
                    deps.update_automation_progress(automation_id,
                                                 log_line=f'Seasonal error: {seasonal_error}', log_type='error')

                # Generate Last.fm radio playlists (weekly refresh)
                logger.info("Starting Last.fm radio generation...")
                deps.watchlist_scan_state['current_phase'] = 'generating_lastfm_radio'
                deps.update_automation_progress(automation_id, progress=99, phase='Generating Last.fm radio',
                                             log_line='Building Last.fm radio playlists...', log_type='info')
                try:
                    scanner._generate_lastfm_radio_playlists()
                    logger.info("Last.fm radio generation complete")
                    deps.update_automation_progress(automation_id,
                                                 log_line='Last.fm radio playlists updated', log_type='success')
                except Exception as lastfm_error:
                    logger.error(f"Error generating Last.fm radio playlists: {lastfm_error}")
                    deps.update_automation_progress(automation_id,
                                                 log_line=f'Last.fm radio error: {lastfm_error}', log_type='error')

                # Sync Spotify library cache
                logger.info("Syncing Spotify library cache...")
                try:
                    for p in all_profiles:
                        scanner.sync_spotify_library_cache(profile_id=p['id'])
                    logger.info("Spotify library cache sync complete")
                    deps.update_automation_progress(automation_id,
                                                 log_line='Spotify library cache synced', log_type='info')
                except Exception as lib_error:
                    logger.error(f"Error syncing Spotify library: {lib_error}")
                    deps.update_automation_progress(automation_id,
                                                 log_line=f'Library cache error: {lib_error}', log_type='error')

                # Add activity for watchlist scan completion
                if total_added_to_wishlist > 0:
                    deps.add_activity_item("", "Watchlist Scan Complete", f"{total_added_to_wishlist} new tracks added to wishlist", "Now")

                try:
                    if deps.automation_engine:
                        from core.automation.owners import owned
                        # one profile's scan is theirs; an all-profiles scan
                        # is the admin's (stamped as the system run's owner)
                        deps.automation_engine.emit('watchlist_scan_completed', owned({
                            'artists_scanned': str(len(scan_results)),
                            'new_tracks_found': str(total_new_tracks),
                            'tracks_added': str(total_added_to_wishlist),
                        }, profile_id))
                except Exception as e:
                    logger.debug("watchlist_scan_completed emit failed: %s", e)

    except Exception as e:
        logger.error(f"Error in automatic watchlist scan: {e}")
        import traceback
        traceback.print_exc()
        deps.update_automation_progress(automation_id, log_line=f'Error: {str(e)}', log_type='error')

        deps.watchlist_scan_state['status'] = 'error'
        deps.watchlist_scan_state['error'] = str(e)
        raise  # re-raise so automation wrapper returns error status

    finally:
        # H7: stop the heartbeat — a dead scan must go stale so the stuck
        # detector can still recover it.
        if _stop_heartbeat is not None:
            try:
                _stop_heartbeat()
            except Exception as _hb_stop_err:
                logger.debug("watchlist heartbeat stop failed: %s", _hb_stop_err)
        # Resume enrichment workers if we paused them
        deps.resume_enrichment_workers(_ew_state, 'auto-watchlist scan')

        # Clear one-time rescan cutoff after full scan cycle
        try:
            scanner._clear_rescan_cutoff()
        except Exception:  # noqa: S110 — finally-block cleanup, logger may be torn down
            pass

        # Always reset flag
        with deps.watchlist_timer_lock:
            deps.watchlist_auto_scanning = False
            deps.watchlist_auto_scanning_timestamp = 0

    logger.info("Automatic watchlist scanning complete")
