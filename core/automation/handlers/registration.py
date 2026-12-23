"""One-stop registration of every extracted automation handler.

``web_server`` builds the deps once at startup and calls
:func:`register_all` here. Each new handler module gets one line in
this file when it lands.
"""

from __future__ import annotations

from core.automation.deps import AutomationDeps
from core.automation.handlers.process_wishlist import auto_process_wishlist
from core.automation.handlers.metasync_charts import auto_refresh_metasync_charts
from core.automation.handlers.scan_watchlist import auto_scan_watchlist
from core.automation.handlers.audiobook_process_wishlist import auto_process_audiobook_wishlist
from core.automation.handlers.audiobook_scan_watchlist import auto_scan_audiobook_watchlist
from core.automation.handlers.audiobook_scan_library import auto_scan_audiobook_library
from core.automation.handlers.audiobook_purge_recycle import auto_purge_audiobook_recycle
from core.automation.handlers.scan_watchlist_podcasts import auto_scan_watchlist_podcasts
from core.automation.handlers.scan_library import auto_scan_library
from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
from core.automation.handlers.refresh_recipes import auto_refresh_mix_recipes
from core.automation.handlers.refresh_smart_playlists import auto_refresh_smart_playlists
from core.automation.handlers.sync_playlist import auto_sync_playlist
from core.automation.handlers.sync_downloaded_playlists import auto_sync_downloaded_playlists
from core.automation.handlers.discover_playlist import auto_discover_playlist
from core.automation.handlers.playlist_pipeline import auto_playlist_pipeline
from core.automation.handlers.personalized_pipeline import auto_personalized_pipeline
from core.automation.handlers.lastfm_import import auto_import_lastfm_listening
from core.automation.handlers.listenbrainz_import import auto_import_listenbrainz_listening
from core.automation.handlers.library_cleanup import auto_library_cleanup
from core.automation.handlers.database_update import (
    auto_start_database_update, auto_deep_scan_library,
)
from core.automation.handlers.duplicate_cleaner import auto_run_duplicate_cleaner
from core.automation.handlers.quality_scanner import auto_start_quality_scan
from core.automation.handlers.run_repair import auto_run_repair_job
from core.automation.handlers.apply_quality_upgrades import auto_apply_quality_upgrades
from core.automation.handlers.maintenance import (
    auto_clear_quarantine,
    auto_cleanup_wishlist,
    auto_update_discovery_pool,
    auto_backup_database,
    auto_backup_video_database,
    auto_refresh_beatport_cache,
)
from core.automation.handlers.download_cleanup import (
    auto_clean_search_history,
    auto_clean_completed_downloads,
    auto_full_cleanup,
)
from core.automation.handlers.run_script import auto_run_script
from core.automation.handlers.deezer_signin import auto_check_deezer_signin
from core.automation.handlers.search_and_download import auto_search_and_download
from core.automation.handlers.complete_incomplete_albums import auto_complete_incomplete_albums
from core.automation.handlers.video_auto_wishlist_airing import auto_video_add_airing_episodes_all_profiles, is_airing_already_running
from core.automation.handlers.video_refresh_airing_schedules import auto_video_refresh_airing_schedules, is_refresh_already_running
from core.automation.handlers.video_reenrich_stale import auto_video_reenrich_stale, is_reenrich_already_running
from core.automation.handlers.video_clean_youtube import auto_video_clean_youtube_episodes
from core.automation.handlers.video_purge_recycle import auto_video_purge_recycle_bin
from core.automation.handlers.video_profile_fanout import run_per_profile
from core.automation.handlers.video_scan_watchlist_people import auto_video_scan_watchlist_people
from core.automation.handlers.video_scan_watchlist_studios import auto_video_scan_watchlist_studios
from core.automation.handlers.video_scan_watchlist_channels import auto_video_scan_watchlist_channels
from core.automation.handlers.video_process_youtube_wishlist import auto_video_process_youtube_wishlist
from core.automation.handlers.video_scan_watchlist_playlists import auto_video_scan_watchlist_playlists
from core.automation.handlers.video_process_wishlist import auto_video_process_wishlist, is_running
from core.automation.handlers.video_rss_sync import auto_video_rss_sync
from core.automation.handlers.player_notify import auto_player_notify
from core.automation.handlers.video_extto_fresh import auto_video_extto_fresh_refresh
from core.automation.handlers.video_import_lists import auto_video_import_lists
from core.automation.handlers.video_seeding_sweep import auto_video_seeding_sweep
from core.automation.handlers.seeding_sweep import auto_seeding_sweep
from core.automation.handlers.video_apply_overlays import auto_video_apply_overlays
from core.automation.handlers.video_clean_plex_images import auto_video_clean_plex_images
from core.automation.handlers.video_sync_collections import auto_video_sync_collections
from core.automation.handlers.video_run_repair import auto_video_run_repair_job
from core.automation.handlers.games_automation import (
    auto_games_audit_health,
    auto_games_sync_dats,
    auto_games_backup_saves,
    auto_games_clean_downloads,
    auto_games_clean_wishlist,
    auto_games_process_wishlist,
    auto_games_scan_watchlist,
    auto_games_seeding_sweep,
    is_running as is_games_automation_running,
)
from core.automation.handlers.video_scan_library import (
    auto_video_scan_library, auto_video_scan_server, auto_video_update_database,
)
from core.automation.handlers.progress_callbacks import (
    progress_init,
    progress_finish,
    record_history,
    register_library_scan_completed_emitter,
)


def register_all(deps: AutomationDeps) -> None:
    """Wire every extracted handler to the engine.

    Each ``register_action_handler`` call binds the action name (the
    string the trigger uses to look up its action) to a thin lambda
    that injects ``deps`` and forwards the engine-supplied config.
    Guards stay alongside their handler so duplicate-run prevention
    behaves identically to the pre-extraction code.
    """
    engine = deps.engine

    # Opt-in album completion. The handler independently requires a
    # successful Album Completeness scan event before queueing anything.
    engine.register_action_handler(
        'complete_incomplete_albums',
        lambda config: auto_complete_incomplete_albums(config, deps),
    )

    # Self-guards prevent duplicate runs of the SAME operation, but
    # different operations can run concurrently — wishlist downloads
    # use bandwidth, watchlist scans use API calls, library scans use
    # media-server CPU. Different resources, no contention.
    engine.register_action_handler(
        'process_wishlist',
        lambda config: auto_process_wishlist(config, deps),
        guard_fn=deps.is_wishlist_actually_processing,
    )
    # MetaSync's SIN charts: fetched, stored and matched, never downloaded
    engine.register_action_handler(
        'metasync_refresh_charts',
        lambda config: auto_refresh_metasync_charts(config, deps),
    )
    engine.register_action_handler(
        'scan_watchlist',
        lambda config: auto_scan_watchlist(config, deps),
        guard_fn=deps.is_watchlist_actually_scanning,
    )
    engine.register_action_handler(
        'scan_watchlist_podcasts',
        lambda config: auto_scan_watchlist_podcasts(config, deps),
    )
    engine.register_action_handler(
        'audiobook_process_wishlist',
        lambda config: auto_process_audiobook_wishlist(config, deps),
    )
    engine.register_action_handler(
        'audiobook_scan_watchlist',
        lambda config: auto_scan_audiobook_watchlist(config, deps),
    )
    engine.register_action_handler(
        'audiobook_scan_library',
        lambda config: auto_scan_audiobook_library(config, deps),
    )
    engine.register_action_handler(
        'audiobook_purge_recycle',
        lambda config: auto_purge_audiobook_recycle(config, deps),
    )
    # NOTE: labels are NOT a separate automation kind — the 'scan_watchlist'
    # action (and the manual scan) run a label phase after the artist scan via
    # run_label_scan_phase, so followed labels are covered by the normal
    # watchlist scan with no split path.
    engine.register_action_handler(
        'scan_library',
        lambda config: auto_scan_library(config, deps),
        deps.state.is_scan_library_active,
    )

    # Playlist lifecycle handlers. The pipeline composes refresh +
    # sync + discover (it imports them directly), so all four ship
    # together. The pipeline guard prevents an in-flight pipeline
    # from being re-triggered mid-run.
    engine.register_action_handler(
        'refresh_mirrored',
        lambda config: auto_refresh_mirrored(config, deps),
    )
    # smart playlists checked on any trigger (core/playlists/smart.py)
    engine.register_action_handler(
        'refresh_smart_playlists',
        lambda config: auto_refresh_smart_playlists(config, deps),
    )
    # mix recipes renewed on any trigger (core/personalized/recipes.py)
    engine.register_action_handler(
        'refresh_mix_recipes',
        lambda config: auto_refresh_mix_recipes(config, deps),
    )
    engine.register_action_handler(
        'sync_playlist',
        lambda config: auto_sync_playlist(config, deps),
    )
    engine.register_action_handler(
        'sync_downloaded_playlists',
        lambda config: auto_sync_downloaded_playlists(config, deps),
    )
    engine.register_action_handler(
        'discover_playlist',
        lambda config: auto_discover_playlist(config, deps),
    )
    engine.register_action_handler(
        'playlist_pipeline',
        lambda config: auto_playlist_pipeline(config, deps),
        deps.state.is_pipeline_running,
    )
    # Personalized pipeline shares the pipeline_running flag with the
    # mirrored pipeline so the two can't overlap (single sync queue,
    # single wishlist worker).
    engine.register_action_handler(
        'personalized_pipeline',
        lambda config: auto_personalized_pipeline(config, deps),
        deps.state.is_pipeline_running,
    )
    engine.register_action_handler(
        'import_lastfm_listening',
        lambda config: auto_import_lastfm_listening(config, deps),
        lambda: bool(deps.lastfm_import_worker and deps.lastfm_import_worker.is_running()),
    )
    engine.register_action_handler(
        'import_listenbrainz_listening',
        lambda config: auto_import_listenbrainz_listening(config, deps),
        lambda: bool(deps.listenbrainz_import_worker and deps.listenbrainz_import_worker.is_running()),
    )

    # Database update + deep scan share the db_update_state guard —
    # only one operation can mutate that state at a time.
    engine.register_action_handler(
        'start_database_update',
        lambda config: auto_start_database_update(config, deps),
        lambda: deps.get_db_update_state().get('status') == 'running',
    )
    engine.register_action_handler(
        'deep_scan_library',
        lambda config: auto_deep_scan_library(config, deps),
        lambda: deps.get_db_update_state().get('status') == 'running',
    )
    # The same incremental server-read on an hourly SCHEDULE rather than only after a
    # SoulSync download, so manually-added music appears within the hour instead of
    # waiting for the weekly deep scan. A distinct action_type because the system
    # seeder looks rows up BY action_type — reusing 'start_database_update' would
    # collide with the event-driven 'Auto-Update Database After Scan' row.
    #
    # full_refresh is pinned FIRST so a schedule can never full-refresh hourly by
    # accident; an explicit config still wins for a hand-built automation. Shares
    # the db_update_state guard, so an hourly tick during a long deep scan is
    # skipped rather than queued.
    engine.register_action_handler(
        'start_database_update_hourly',
        lambda config: auto_start_database_update({'full_refresh': False, **config}, deps),
        lambda: deps.get_db_update_state().get('status') == 'running',
    )
    engine.register_action_handler(
        'run_duplicate_cleaner',
        lambda config: auto_run_duplicate_cleaner(config, deps),
        lambda: deps.get_duplicate_cleaner_state().get('status') == 'running',
    )
    engine.register_action_handler(
        'clear_quarantine',
        lambda config: auto_clear_quarantine(config, deps),
    )
    engine.register_action_handler(
        'library_cleanup',
        lambda config: auto_library_cleanup(config, deps),
    )
    engine.register_action_handler(
        'cleanup_wishlist',
        lambda config: auto_cleanup_wishlist(config, deps),
    )
    engine.register_action_handler(
        'update_discovery_pool',
        lambda config: auto_update_discovery_pool(config, deps),
    )
    engine.register_action_handler(
        'start_quality_scan',
        lambda config: auto_start_quality_scan(config, deps),
        lambda: False,  # repair worker dedupes Run-Now requests itself
    )
    # Any music Library Maintenance job, on the repair worker's force-run
    # queue (one job at a time; dedupes repeat requests itself).
    engine.register_action_handler(
        'run_repair_job',
        lambda config: auto_run_repair_job(config, deps),
        lambda: False,
    )
    engine.register_action_handler(
        'apply_quality_upgrades',
        lambda config: auto_apply_quality_upgrades(config, deps),
    )
    engine.register_action_handler(
        'backup_database',
        lambda config: auto_backup_database(config, deps),
    )
    engine.register_action_handler(
        'check_deezer_signin',
        lambda config: auto_check_deezer_signin(config, deps),
    )
    engine.register_action_handler(
        'refresh_beatport_cache',
        lambda config: auto_refresh_beatport_cache(config, deps),
    )
    engine.register_action_handler(
        'clean_search_history',
        lambda config: auto_clean_search_history(config, deps),
    )
    # Video twin — same handler, distinct action_type so the system seeder
    # (keyed on action_type) creates a separate video-owned row.
    engine.register_action_handler(
        'video_clean_search_history',
        lambda config: auto_clean_search_history(config, deps),
    )
    engine.register_action_handler(
        'video_clean_completed_downloads',
        lambda config: auto_clean_completed_downloads(config, deps),
    )
    engine.register_action_handler(
        'video_full_cleanup',
        lambda config: auto_full_cleanup(config, deps),
    )
    # Video DB backup — its OWN handler (video_library.db, not the music DB).
    engine.register_action_handler(
        'video_backup_database',
        lambda config: auto_backup_video_database(config, deps),
    )
    engine.register_action_handler(
        'clean_completed_downloads',
        lambda config: auto_clean_completed_downloads(config, deps),
    )
    engine.register_action_handler(
        'full_cleanup',
        lambda config: auto_full_cleanup(config, deps),
    )
    engine.register_action_handler(
        'run_script',
        lambda config: auto_run_script(config, deps),
    )
    engine.register_action_handler(
        'search_and_download',
        lambda config: auto_search_and_download(config, deps),
    )

    # Video side (isolated app, shared engine). The video twins are tagged
    # owned_by='video' on their automation rows so they never surface on the
    # music automations page; the handlers bridge into core.video.
    engine.register_action_handler(
        'video_scan_library',
        lambda config: auto_video_scan_library(config, deps),
    )
    # Per-library deep scans (the video twin of music's 'Auto-Deep Scan Library',
    # split because Movies and TV are independent libraries). A deep scan READS the
    # server's current state into video.db + prunes what's gone (a full reconcile) —
    # it does NOT tell Plex to rescan its disk, so it runs through the read-only
    # update-database handler in 'deep' mode, not the nudge+read scan-library one.
    # Distinct action types so the seeder (which keys on action_type) sees two
    # separate automations; both reuse the one handler, scoped via media_type.
    engine.register_action_handler(
        'video_deep_scan_movies',
        lambda config: auto_video_update_database({**config, 'media_type': 'movie', 'mode': config.get('mode') or 'deep'}, deps),
    )
    engine.register_action_handler(
        'video_deep_scan_tv',
        lambda config: auto_video_update_database({**config, 'media_type': 'show', 'mode': config.get('mode') or 'deep'}, deps),
    )
    # Post-download chain: scan the server, then (on the scan-done event) update the DB.
    engine.register_action_handler(
        'video_scan_server',
        lambda config: auto_video_scan_server(config, deps),
    )
    engine.register_action_handler(
        'video_update_database',
        lambda config: auto_video_update_database(config, deps),
    )
    # Same incremental update, but on an hourly SCHEDULE (not just after a SoulSync scan) —
    # so manual library additions (which Plex auto-scans) show up within the hour instead of
    # waiting for the weekly deep scan. A distinct action_type because the seeder keys on it.
    engine.register_action_handler(
        'video_update_database_hourly',
        lambda config: auto_video_update_database({'mode': 'incremental', **config}, deps),
    )
    # Sonarr-style: wishlist every episode airing today (for followed shows).
    engine.register_action_handler(
        'video_add_airing_episodes',
        lambda config: auto_video_add_airing_episodes_all_profiles(config, deps),
        guard_fn=is_airing_already_running,
    )
    # Keep the calendar honest: re-pull TMDB episode schedules for still-airing watchlist
    # shows (the airing automation above reads the LOCAL calendar, so it needs this fresh).
    engine.register_action_handler(
        'video_refresh_airing_schedules',
        lambda config: auto_video_refresh_airing_schedules(config, deps),
        guard_fn=is_refresh_already_running,
    )
    # Freshness: rolling re-enrichment of the stalest matched library items (oldest-refreshed
    # first, skipping anything already fresh) so ratings/overviews/art never go out of date.
    engine.register_action_handler(
        'video_reenrich_stale',
        lambda config: auto_video_reenrich_stale(config, deps),
        guard_fn=is_reenrich_already_running,
    )
    # YouTube retention: delete channel episodes outside each channel's keep window (opt-in
    # per channel; default keeps everything). The history row stays so it's not re-downloaded.
    engine.register_action_handler(
        'video_clean_youtube_episodes',
        lambda config: auto_video_clean_youtube_episodes(config, deps),
    )
    # recycle bin retention. used to only run as a side effect of the next
    # delete, so keep-days did nothing on a quiet library.
    engine.register_action_handler(
        'video_purge_recycle_bin',
        lambda config: auto_video_purge_recycle_bin(config, deps),
    )
    # ── Watchlist → Wishlist pipeline ─────────────────────────────────────────
    # Stage 1 — SCANS that fill the wishlist from what you follow.
    # People: wishlist every un-owned movie followed actors/directors made (catalog + upcoming).
    engine.register_action_handler(
        'video_scan_watchlist_people',
        lambda config: run_per_profile(
            lambda d, _pid, _own: auto_video_scan_watchlist_people(config, d), deps, ['person']),
    )
    # Studios: wishlist every un-owned movie a followed studio produced (catalog + upcoming).
    engine.register_action_handler(
        'video_scan_watchlist_studios',
        lambda config: run_per_profile(
            lambda d, _pid, _own: auto_video_scan_watchlist_studios(config, d), deps, ['studio']),
    )
    # Channels: new long-form uploads from followed YouTube channels (forward + last-N net).
    engine.register_action_handler(
        'video_scan_watchlist_channels',
        lambda config: run_per_profile(
            lambda d, _pid, _own: auto_video_scan_watchlist_channels(config, d), deps, ['channel']),
    )
    # Playlists: mirror followed YouTube playlists (whole list + new additions; playlist-as-show).
    engine.register_action_handler(
        'video_scan_watchlist_playlists',
        lambda config: run_per_profile(
            lambda d, _pid, _own: auto_video_scan_watchlist_playlists(config, d), deps, ['playlist']),
    )
    # Stage 2 — PROCESSORS that drain the wishlist by downloading. Movie/episode go through
    # slskd (search → pick best → grab); the guard skips an hourly tick while a drain is still
    # working. YouTube goes through yt-dlp (queue all, a few concurrent).
    engine.register_action_handler(
        'video_process_movie_wishlist',
        lambda config: auto_video_process_wishlist(config, deps, media_type='movie'),
        lambda: is_running('movie'),
    )
    engine.register_action_handler(
        'video_process_episode_wishlist',
        lambda config: auto_video_process_wishlist(config, deps, media_type='episode'),
        lambda: is_running('episode'),
    )
    engine.register_action_handler(
        'video_process_youtube_wishlist',
        lambda config: auto_video_process_youtube_wishlist(config, deps),
    )
    # RSS-speed grabbing: match the indexers' LATEST releases against the wishlist
    # every few minutes — no per-item searching (that stays the drain's job).
    # the player's notifications: what's new since the last look, per profile
    engine.register_action_handler(
        'player_notify_library',
        lambda config: auto_player_notify(config, deps),
        lambda: __import__('core.automation.handlers.player_notify', fromlist=['is_running']).is_running(),
    )
    engine.register_action_handler(
        'video_rss_sync',
        lambda config: auto_video_rss_sync(config, deps),
        lambda: __import__('core.video.rss_sync', fromlist=['is_running']).is_running(),
    )
    # Fresh Releases: pull the EXT.to board + match each release against its
    # detail page, cached by release so an hourly run mostly costs nothing. The
    # tab's Refresh button runs the identical code.
    engine.register_action_handler(
        'video_extto_fresh_refresh',
        lambda config: auto_video_extto_fresh_refresh(config, deps),
        lambda: __import__('core.video.extto_board', fromlist=['is_running']).is_running(),
    )
    # Seeding lifecycle: release completed torrent grabs once ratio/time goals
    # are met (off until goals are set on Settings → Downloads).
    engine.register_action_handler(
        'video_seeding_sweep',
        lambda config: auto_video_seeding_sweep(config, deps),
        lambda: __import__('core.video.seeding', fromlist=['is_running']).is_running(),
    )
    # Music twin of the above — same seed-until-goals tail for music torrent
    # grabs (off until goals are set on Settings → Downloads).
    engine.register_action_handler(
        'seeding_sweep',
        lambda config: auto_seeding_sweep(config, deps),
        lambda: __import__('core.downloads.seeding', fromlist=['is_running']).is_running(),
    )
    # Import lists: recurring auto-add from TMDB/IMDb lists + charts + the Plex
    # account watchlist (per-list seen-set so removals never boomerang back).
    engine.register_action_handler(
        'video_import_lists',
        lambda config: auto_video_import_lists(config, deps),
        lambda: __import__('core.video.import_lists', fromlist=['is_running']).is_running(),
    )
    # Daily overlay refresh — reads the per-scope overlay settings and re-applies
    # only enabled scopes, skipping unchanged items. Guarded so it can't overlap a
    # manual Apply run (shared singleton job).
    engine.register_action_handler(
        'video_apply_overlays',
        lambda config: auto_video_apply_overlays(config, deps),
        lambda: __import__('core.video.overlays.service', fromlist=['status']).status().get('running'),
    )
    # Plex image cleanup (ImageMaid-style, API-only) — reclaims overlay-upload bloat.
    engine.register_action_handler(
        'video_clean_plex_images',
        lambda config: auto_video_clean_plex_images(config, deps),
        lambda: __import__('core.video.overlays.cleanup', fromlist=['status']).status().get('running'),
    )
    # Daily: sync SoulSync-managed collections to the server (add/remove members,
    # art/sort/pin), skipping unchanged; list collections feed missing to wishlist.
    engine.register_action_handler(
        'video_sync_collections',
        lambda config: auto_video_sync_collections(config, deps),
    )
    # Library Maintenance from an automation — queues onto the repair worker's
    # force-run queue (one job at a time; overlap-safe by construction).
    engine.register_action_handler(
        'video_run_repair_job',
        lambda config: auto_video_run_repair_job(config, deps),
    )

    # Games pillar automations (§4): wishlist drain, seeding sweep, watchlist
    # matching, scheduled save backups, and ROM hash-drift / BIOS health audit.
    engine.register_action_handler(
        'games_process_wishlist',
        lambda config: auto_games_process_wishlist(config, deps),
        lambda: is_games_automation_running('wishlist'),
    )
    engine.register_action_handler(
        'games_clean_wishlist',
        lambda config: auto_games_clean_wishlist(config, deps),
        lambda: is_games_automation_running('wishlist_cleanup'),
    )
    engine.register_action_handler(
        'games_seeding_sweep',
        lambda config: auto_games_seeding_sweep(config, deps),
        lambda: is_games_automation_running('seeding'),
    )
    engine.register_action_handler(
        'games_clean_downloads',
        lambda config: auto_games_clean_downloads(config, deps),
        lambda: is_games_automation_running('downloads_cleanup'),
    )
    engine.register_action_handler(
        'games_scan_watchlist',
        lambda config: auto_games_scan_watchlist(config, deps),
        lambda: is_games_automation_running('watchlist'),
    )
    engine.register_action_handler(
        'games_backup_saves',
        lambda config: auto_games_backup_saves(config, deps),
        lambda: is_games_automation_running('saves'),
    )
    engine.register_action_handler(
        'games_sync_dats',
        lambda config: auto_games_sync_dats(config, deps),
        lambda: is_games_automation_running('dats'),
    )
    engine.register_action_handler(
        'games_audit_health',
        lambda config: auto_games_audit_health(config, deps),
        lambda: is_games_automation_running('health'),
    )

    # Progress + history callbacks: the engine invokes these around
    # each handler run. Lift the closures from
    # `web_server._register_automation_handlers` into thin lambdas
    # that delegate into the extracted top-level functions.
    engine.register_progress_callbacks(
        lambda aid, name, action_type: progress_init(aid, name, action_type, deps),
        lambda aid, result: progress_finish(aid, result, deps),
        deps.update_progress,
        lambda aid, result: record_history(aid, result, deps),
    )

    # `library_scan_completed` event: when the media-server scan
    # manager finishes a scan, emit the event so any automation can
    # trigger off it. No-op when no scan manager is configured.
    register_library_scan_completed_emitter(deps)
