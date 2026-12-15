"""Mirrored playlist lifecycle pipeline.

This module is the playlist-domain home for the all-in-one mirrored
playlist pipeline:

    refresh source -> discover metadata -> sync to server -> process wishlist

Automation remains one caller, but the orchestration itself lives here so a
future playlist-card "Run Pipeline" button can call the same command.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

from core.profile_context import get_background_profile
from core.playlists.user_playlists import pipeline_runs


DISCOVERY_TIMEOUT_SECONDS = 3600
# Grace period after a discovery timeout: the worker runs on a daemon thread
# and can't be force-cancelled, so the phase joins it for this long before
# handing off to sync. Tests shrink both constants via monkeypatch.
DISCOVERY_TIMEOUT_GRACE_SECONDS = 120


RefreshFn = Callable[[Dict[str, Any], Any], Dict[str, Any]]
SyncOneFn = Callable[[Dict[str, Any], Any], Dict[str, Any]]
SyncAndWishlistFn = Callable[..., Dict[str, int]]


def resolve_pipeline_skip_wishlist(data: Dict[str, Any], config_manager=None) -> bool:
    """Decide whether a pipeline run skips the wishlist phase (#1455).

    An explicit ``skip_wishlist`` in the request data is a per-click manual
    override and always wins. Otherwise the global
    ``playlist_sync.wishlist_missing_tracks`` toggle decides (default True =
    today's behavior: missing tracks are wishlisted).
    """
    explicit = data.get('skip_wishlist', None)
    if explicit is not None:
        return bool(explicit)
    if config_manager is None:
        return False
    return not config_manager.get('playlist_sync.wishlist_missing_tracks', True)


def run_mirrored_playlist_pipeline(*args: Any, **kwargs: Any) -> Dict[str, Any]:
    """Run REFRESH -> DISCOVER -> SYNC -> WISHLIST with the background workers
    paused for all of it, not just the sync step: discovery's provider lookups
    write the metadata cache, and queued behind the enrichment workers a
    playlist sat in "identifying" for many minutes (Oct 31 2026)."""
    from core import background_pause
    with background_pause.paused_for("playlist sync"):
        return _run_mirrored_playlist_pipeline(*args, **kwargs)


def _run_mirrored_playlist_pipeline(
    config: Dict[str, Any],
    deps: Any,
    *,
    refresh_fn: RefreshFn,
    sync_one_fn: SyncOneFn,
    sync_and_wishlist_fn: SyncAndWishlistFn,
) -> Dict[str, Any]:
    """Run REFRESH -> DISCOVER -> SYNC -> WISHLIST in sequence.

    ``deps`` intentionally uses duck typing. Today it is ``AutomationDeps``;
    a future web/UI runner can provide the same small surface without becoming
    an automation.
    """
    if hasattr(deps.state, 'try_start_pipeline'):
        if not deps.state.try_start_pipeline():
            return {
                'status': 'skipped',
                'reason': 'playlist_pipeline is already running',
                '_manages_own_progress': True,
            }
    else:
        deps.state.set_pipeline_running(True)
    automation_id = config.get('_automation_id')
    trigger_source = config.get('_trigger_source') or (
        'manual' if str(automation_id or '').startswith('mirrored_') else 'automation'
    )
    fns = dict(refresh_fn=refresh_fn, sync_one_fn=sync_one_fn,
               sync_and_wishlist_fn=sync_and_wishlist_fn)
    try:
        try:
            groups = _all_profile_groups(config, deps, automation_id)
        except Exception as e:  # noqa: BLE001 - pipeline callers should receive status dicts
            deps.update_progress(automation_id, status='error', progress=100,
                                 phase='Pipeline error',
                                 log_line=f"Couldn't list every profile's playlists: {e}",
                                 log_type='error')
            return {'status': 'error', 'error': str(e), '_manages_own_progress': True}
        if groups is not None:
            return _run_all_profiles(config, deps, groups, automation_id=automation_id,
                                     trigger_source=trigger_source, **fns)
        # decided once: the refresh step mustn't re-ask (and re-log) it
        config = {**config, 'all_profiles': False}
        return _run_pipeline_once(config, deps, automation_id=automation_id,
                                  trigger_source=trigger_source, **fns)
    finally:
        deps.state.set_pipeline_running(False)


def _run_pipeline_once(
    config: Dict[str, Any],
    deps: Any,
    *,
    automation_id: Any,
    trigger_source: str,
    refresh_fn: RefreshFn,
    sync_one_fn: SyncOneFn,
    sync_and_wishlist_fn: SyncAndWishlistFn,
    finish: bool = True,
) -> Dict[str, Any]:
    """One pass over one owner's playlists. ``finish=False`` is a single
    profile inside an all-profiles run: the run's own last line and status
    come from the caller."""
    pipeline_start = time.time()
    history_playlists: List[Dict[str, Any]] = []
    before_snapshots: Dict[int, Dict[str, Any]] = {}

    try:
        db = deps.get_database()
        playlist_id = config.get('playlist_id')
        process_all = config.get('all', False)
        skip_wishlist = config.get('skip_wishlist', False)
        # refresh from source: pull the new track list and discover what's new,
        # nothing pushed to the server, nothing downloaded (#1413)
        refresh_only = bool(config.get('refresh_only', False))
        # Owner of this run. The manual UI trigger passes it explicitly so a
        # background thread never falls back to admin (P0-01); scheduled
        # automations keep the historic default.
        owner_profile_id = config.get('profile_id')

        playlist_ids = config.get('playlist_ids')
        playlists = _resolve_pipeline_playlists(
            db, playlist_id, process_all, profile_id=owner_profile_id,
            playlist_ids=playlist_ids,
        )
        if playlists is None:
            return {'status': 'error', 'error': 'No playlist specified'}

        playlists = _filter_refreshable_playlists(playlists)
        if not playlists:
            return {'status': 'error', 'error': 'No refreshable playlists found'}
        history_playlists = list(playlists)
        before_snapshots = {
            int(pl['id']): _playlist_history_snapshot(db, pl)
            for pl in history_playlists
            if pl.get('id')
        }

        deps.update_progress(
            automation_id,
            progress=2,
            phase=f'Pipeline: {len(playlists)} playlist(s)',
            log_line=f'Starting pipeline for: {_summarize_playlist_names(playlists)}',
            log_type='info',
        )

        refreshed, refresh_errors, refresh_messages = _run_refresh_phase(
            config,
            deps,
            automation_id,
            refresh_fn=refresh_fn,
        )

        discovery_phase = _run_discovery_phase(
            deps,
            automation_id,
            db=db,
            playlist_id=playlist_id,
            process_all=process_all,
            profile_id=owner_profile_id,
            playlist_ids=playlist_ids,
        )
        # M13/M14: the discovery outcome is honest, not always 'completed'.
        discovery_status = discovery_phase.get('status', 'completed')
        discovery_error = discovery_phase.get('error', '')
        if discovery_status == 'completed':
            tracks_discovered = 'completed'
        elif discovery_status == 'timed_out':
            tracks_discovered = f'timed_out: {discovery_error}'
        else:
            tracks_discovered = f'failed: {discovery_error}'

        if refresh_only:
            deps.update_progress(
                automation_id,
                progress=90,
                log_line='Refresh only: nothing pushed to the server or downloaded',
                log_type='info',
            )
            sync_summary = {'synced': 0, 'skipped': 0, 'errors': 0, 'wishlist_queued': 0}
        else:
            sync_summary = sync_and_wishlist_fn(
                deps,
                automation_id,
                [pl for pl in playlists if pl.get('id')],
                sync_one_fn=lambda pl: sync_one_fn(
                    {'playlist_id': str(pl['id']), '_automation_id': None,
                     'user_initiated': bool(config.get('user_initiated')),
                     # #1689: the resolved skip must also stop the sync
                     # itself from wishlisting missing tracks as it goes;
                     # the wishlist-phase skip alone left the adds running.
                     'skip_wishlist_add': bool(skip_wishlist),
                     # the pipeline's own mode (#1704), a mirror's own beats it
                     'sync_mode': config.get('sync_mode') or None},
                    deps,
                ),
                sync_id_for_fn=lambda pl: f"auto_mirror_{pl['id']}",
                skip_wishlist=skip_wishlist,
                progress_start=56,
                progress_end=85,
                sync_phase_label='Phase 3/4: Syncing to server...',
                sync_phase_start_log='Phase 3: Sync',
                wishlist_phase_label='Phase 4/4: Processing wishlist...',
                wishlist_phase_start_log='Phase 4: Wishlist',
            )

        duration = int(time.time() - pipeline_start)
        # M13/M14: the final status reflects a failed/timed-out discovery
        # phase instead of claiming a clean success.
        skipped = sync_summary.get('skipped', 0)
        if discovery_status == 'completed':
            final_log_line = f'Pipeline finished in {duration // 60}m {duration % 60}s'
            final_log_type = 'success'
        else:
            final_log_line = (f'Pipeline finished in {duration // 60}m {duration % 60}s '
                              f'— discovery {discovery_status}: {discovery_error}')
            final_log_type = 'warning'
        # #1549: surface unidentified tracks instead of claiming 100% clean.
        if skipped > 0:
            final_log_line += f' — {skipped} track{"s" if skipped != 1 else ""} need identification'
            final_log_type = 'warning'
        # imported here: core.automation.handlers imports this module
        from core.automation.handlers._pipeline_shared import (
            apply_refresh_errors, apply_sync_errors)
        result_errors: Dict[str, Any] = {}
        final_log_line, final_log_type = apply_sync_errors(
            sync_summary, result_errors, final_log_line, final_log_type)
        final_log_line, final_log_type = apply_refresh_errors(
            refresh_errors, refresh_messages, result_errors, final_log_line, final_log_type)
        if finish:
            deps.update_progress(
                automation_id,
                status='finished',
                progress=100,
                phase='Refreshed from source' if refresh_only else 'Pipeline complete',
                log_line=final_log_line,
                log_type=final_log_type,
            )
        else:
            deps.update_progress(automation_id, log_line=final_log_line, log_type='info')

        result = {
            'status': 'completed',
            '_manages_own_progress': True,
            'playlists_refreshed': str(refreshed),
            'tracks_discovered': tracks_discovered,
            'discovery_error': discovery_error,
            'tracks_synced': str(sync_summary['synced']),
            'sync_skipped': str(sync_summary['skipped']),
            'wishlist_queued': str(sync_summary['wishlist_queued']),
            'duration_seconds': str(duration),
            **result_errors,
        }
        try:
            _record_playlist_pipeline_history(
                db,
                history_playlists,
                before_snapshots,
                result,
                status='completed',
                started_at=pipeline_start,
                finished_at=time.time(),
                trigger_source=trigger_source,
            )
        except Exception as history_error:  # noqa: BLE001 - history should never fail a successful pipeline
            deps.logger.debug(f"[Pipeline] History recording failed: {history_error}")
        return result

    except Exception as e:  # noqa: BLE001 - pipeline callers should receive status dicts
        try:
            if history_playlists:
                _record_playlist_pipeline_history(
                    db,
                    history_playlists,
                    before_snapshots,
                    {'status': 'error', 'error': str(e), '_manages_own_progress': True},
                    status='error',
                    started_at=pipeline_start,
                    finished_at=time.time(),
                    trigger_source=trigger_source,
                )
        except Exception as history_error:  # noqa: BLE001 - history should never mask pipeline errors
            deps.logger.debug(f"[Pipeline] History recording failed after error: {history_error}")
        if finish:
            deps.update_progress(
                automation_id,
                status='error',
                progress=100,
                phase='Pipeline error',
                log_line=f'Pipeline failed: {e}',
                log_type='error',
            )
        else:
            deps.update_progress(automation_id, log_line=f'Pipeline failed: {e}', log_type='warning')
        return {'status': 'error', 'error': str(e), '_manages_own_progress': True}


def _all_profile_groups(config: Dict[str, Any], deps: Any, automation_id: Any):
    """The per-profile groups when this run covers every profile (#2378),
    else None (a normal run). A member's automation with the flag set runs
    on its owner's own mirrors, as if the flag weren't there."""
    if not (config.get('all') and config.get('all_profiles')):
        return None
    from core.playlists.all_profiles import all_profiles_owner, profile_groups
    db = deps.get_database()
    owner = all_profiles_owner(db, config)
    if owner is None:
        deps.update_progress(
            automation_id,
            log_line="Every profile is for an admin's automation: running this owner's playlists only",
            log_type='skip',
        )
        return None
    return profile_groups(db, owner, automation_id)


def _profile_line(group: Dict[str, Any], result: Dict[str, Any] | None) -> str:
    name = group['name']
    if group.get('skipped'):
        return f"{name}: skipped, {group['skipped']}"
    left_out = len(group.get('left_out') or [])
    tail = f", {left_out} left out" if left_out else ''
    if result is None or result.get('error') == 'No refreshable playlists found':
        return f"{name}: nothing to run{tail}"
    if result.get('status') != 'completed':
        return f"{name}: failed, {result.get('error') or result.get('reason') or 'unknown error'}{tail}"
    parts = [f"{result.get('playlists_refreshed', '0')} refreshed",
             f"{result.get('tracks_synced', '0')} synced"]
    errors = int(result.get('sync_errors') or 0) + int(result.get('refresh_errors') or 0)
    if errors:
        parts.append(f"{errors} failed")
    return f"{name}: " + ', '.join(parts) + tail


def _run_all_profiles(
    config: Dict[str, Any],
    deps: Any,
    groups: List[Dict[str, Any]],
    *,
    automation_id: Any,
    trigger_source: str,
    refresh_fn: RefreshFn,
    sync_one_fn: SyncOneFn,
    sync_and_wishlist_fn: SyncAndWishlistFn,
) -> Dict[str, Any]:
    """Run the pipeline once per profile, each as that profile: its refresh
    reads with its own source logins, its syncs write as it (#2378). One
    profile failing never stops the next."""
    from core.profile_context import reset_background_profile, set_background_profile

    start = time.time()
    lines: List[str] = []
    failures: List[str] = []
    totals = {'playlists_refreshed': 0, 'tracks_synced': 0, 'sync_skipped': 0,
              'wishlist_queued': 0, 'sync_errors': 0, 'refresh_errors': 0}
    ran = 0
    deps.update_progress(
        automation_id,
        progress=1,
        phase=f'Pipeline: {len(groups)} profile(s)',
        log_line=f'Every profile: {len(groups)} profile(s)',
        log_type='info',
    )
    for group in groups:
        name = group['name']
        if group.get('skipped'):
            deps.update_progress(automation_id, log_line=f"{name}: skipped, {group['skipped']}",
                                 log_type='skip')
            lines.append(_profile_line(group, None))
            continue
        for pl_name, reason in group.get('left_out') or []:
            deps.update_progress(automation_id, log_line=f'{name}: left out "{pl_name}", {reason}',
                                 log_type='skip')
        ids = [pl['id'] for pl in group['playlists'] if pl.get('id')]
        if not ids:
            lines.append(_profile_line(group, None))
            continue
        deps.update_progress(automation_id, log_line=f'{name}: {len(ids)} playlist(s)',
                             log_type='info')
        sub = dict(config)
        sub.update(all=False, all_profiles=False, playlist_id=None, playlist_ids=ids,
                   profile_id=group['profile_id'])
        token = set_background_profile(group['profile_id'])
        try:
            result = _run_pipeline_once(
                sub, deps, automation_id=automation_id, trigger_source=trigger_source,
                refresh_fn=refresh_fn, sync_one_fn=sync_one_fn,
                sync_and_wishlist_fn=sync_and_wishlist_fn, finish=False)
        except Exception as e:  # noqa: BLE001 - one profile never stops the next
            result = {'status': 'error', 'error': str(e)}
        finally:
            reset_background_profile(token)
        lines.append(_profile_line(group, result))
        if result.get('status') == 'completed':
            ran += 1
            for key in totals:
                try:
                    totals[key] += int(result.get(key) or 0)
                except (TypeError, ValueError):
                    pass
            if result.get('error'):
                failures.append(f"{name}: {result['error']}")
        elif result.get('error') != 'No refreshable playlists found':
            failures.append(f"{name}: {result.get('error') or 'unknown error'}")

    duration = int(time.time() - start)
    summary = '; '.join(lines)
    deps.update_progress(
        automation_id,
        status='finished',
        progress=100,
        phase='Pipeline complete',
        log_line=f'Every profile in {duration // 60}m {duration % 60}s: {summary}',
        # the history card shows this line: one profile's errors must not
        # hide behind another's success
        log_type='error' if failures else 'success',
    )
    result: Dict[str, Any] = {
        'status': 'completed',
        '_manages_own_progress': True,
        'profiles': summary,
        'profiles_run': str(ran),
        'duration_seconds': str(duration),
        **{key: str(value) for key, value in totals.items()},
    }
    if failures:
        result['error'] = '; '.join(failures)
    return result


def _pipeline_history_timestamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _playlist_history_snapshot(db: Any, playlist: Dict[str, Any]) -> Dict[str, Any]:
    playlist_id = int(playlist['id'])
    current = db.get_mirrored_playlist(playlist_id) or playlist
    counts = db.get_mirrored_playlist_status_counts(playlist_id)
    return {
        'playlist_id': playlist_id,
        'name': current.get('name') or playlist.get('name') or '',
        'source': current.get('source') or playlist.get('source') or '',
        'track_count': int(counts.get('total') or current.get('track_count') or 0),
        'discovered_count': int(counts.get('discovered') or 0),
        'wishlisted_count': int(counts.get('wishlisted') or 0),
        'in_library_count': int(counts.get('in_library') or 0),
    }


def _playlist_history_summary(before: Dict[str, Any], after: Dict[str, Any], status: str) -> str:
    before_tracks = int(before.get('track_count') or 0)
    after_tracks = int(after.get('track_count') or 0)
    track_delta = after_tracks - before_tracks
    before_discovered = int(before.get('discovered_count') or 0)
    after_discovered = int(after.get('discovered_count') or 0)
    discovered_delta = after_discovered - before_discovered
    parts = [status.capitalize()]
    parts.append(f"{before_tracks} -> {after_tracks} tracks")
    if track_delta:
        parts.append(f"{track_delta:+d} tracks")
    if discovered_delta:
        parts.append(f"{discovered_delta:+d} discovered")
    return ' | '.join(parts)


def _record_playlist_pipeline_history(
    db: Any,
    playlists: List[Dict[str, Any]],
    before_snapshots: Dict[int, Dict[str, Any]],
    result: Dict[str, Any],
    *,
    status: str,
    started_at: float,
    finished_at: float,
    trigger_source: str,
) -> None:
    if not hasattr(db, 'insert_playlist_pipeline_run_history'):
        return
    duration = max(0, finished_at - started_at)
    for playlist in playlists:
        if not playlist.get('id'):
            continue
        playlist_id = int(playlist['id'])
        before = before_snapshots.get(playlist_id, {})
        after = _playlist_history_snapshot(db, playlist)
        db.insert_playlist_pipeline_run_history(
            playlist_id=playlist_id,
            playlist_name=after.get('name') or playlist.get('name') or '',
            source=after.get('source') or playlist.get('source') or '',
            profile_id=int(playlist.get('profile_id') or 1),
            trigger_source=trigger_source,
            started_at=_pipeline_history_timestamp(started_at),
            finished_at=_pipeline_history_timestamp(finished_at),
            duration_seconds=duration,
            status=status,
            summary=_playlist_history_summary(before, after, status),
            before_json=json.dumps(before),
            after_json=json.dumps(after),
            result_json=json.dumps(result),
            log_lines=None,
        )


def _resolve_pipeline_playlists(
    db: Any,
    playlist_id: Any,
    process_all: bool,
    *,
    profile_id: Any = None,
    playlist_ids: Any = None,
) -> List[Dict[str, Any]] | None:
    if playlist_ids:
        # one profile's share of an all-profiles run (#2378), read fresh so
        # discovery sees what the refresh just wrote
        found = []
        for pid in playlist_ids:
            playlist = (
                db.get_mirrored_playlist(int(pid), profile_id=int(profile_id))
                if profile_id
                else db.get_mirrored_playlist(int(pid))
            )
            if playlist:
                found.append(playlist)
        return found
    if process_all:
        # automations never save profile_id, so "all" falls back to the profile
        # the engine is running this as (the automation's owner), not admin
        owner = profile_id or get_background_profile()
        rows = db.get_mirrored_playlists(int(owner)) if owner else db.get_mirrored_playlists()
        # one its owner left out of automatic sync (identify made it) waits
        return [p for p in rows if str(p.get('auto_sync', 1)) != '0']
    if playlist_id:
        playlist = (
            db.get_mirrored_playlist(int(playlist_id), profile_id=int(profile_id))
            if profile_id
            else db.get_mirrored_playlist(int(playlist_id))
        )
        return [playlist] if playlist else []
    return None


def _filter_refreshable_playlists(playlists: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [pl for pl in playlists if pipeline_runs(pl)]


def _summarize_playlist_names(playlists: List[Dict[str, Any]]) -> str:
    pl_names = ', '.join(p.get('name', '?') for p in playlists[:3])
    if len(playlists) > 3:
        pl_names += f' (+{len(playlists) - 3} more)'
    return pl_names


def _run_refresh_phase(
    config: Dict[str, Any],
    deps: Any,
    automation_id: Any,
    *,
    refresh_fn: RefreshFn,
) -> tuple[int, int, List[str]]:
    deps.update_progress(
        automation_id,
        progress=3,
        phase='Phase 1/4: Refreshing playlists...',
        log_line='Phase 1: Refresh',
        log_type='info',
    )

    refresh_config = dict(config)
    refresh_config['_automation_id'] = None
    # Phase 2 below runs the discovery worker with proper progress
    # emission — refresh shouldn't run it too. Without this flag, LB
    # / Last.fm sources double-discover (5+ minutes silent block on
    # the refresh side, then again in Phase 2) and the UI sits on
    # "Refreshing:" the whole time.
    refresh_config['skip_discovery'] = True
    refresh_result = refresh_fn(refresh_config, deps)
    refreshed = int(refresh_result.get('refreshed', 0))
    refresh_errors = int(refresh_result.get('errors', 0))
    refresh_messages = list(refresh_result.get('_error_messages') or [])

    deps.update_progress(
        automation_id,
        progress=25,
        phase='Phase 1/4: Refresh complete',
        log_line=f'Phase 1 done: {refreshed} refreshed, {refresh_errors} errors',
        log_type='success' if refresh_errors == 0 else 'warning',
    )
    return refreshed, refresh_errors, refresh_messages


def _run_discovery_phase(
    deps: Any,
    automation_id: Any,
    *,
    db: Any,
    playlist_id: Any,
    process_all: bool,
    profile_id: Any = None,
    playlist_ids: Any = None,
) -> Dict[str, Any]:
    """Run the discovery phase; returns a phase-result dict.

    ``status`` is one of ``'completed'``, ``'timed_out'``, ``'failed'``.
    On timeout the phase joins the (daemon) worker for
    ``DISCOVERY_TIMEOUT_GRACE_SECONDS`` before returning — sync must not
    start while discovery can still be mutating playlist metadata. A worker
    exception is recorded in the result and logged at error level, never
    reported as success.
    """
    deps.update_progress(
        automation_id,
        progress=26,
        phase='Phase 2/4: Identifying metadata...',
        log_line='Phase 2: Identify',
        log_type='info',
    )

    disc_playlists = _resolve_pipeline_playlists(
        db, playlist_id, process_all, profile_id=profile_id, playlist_ids=playlist_ids
    ) or []
    disc_playlists = [p for p in disc_playlists if p]

    disc_done = threading.Event()
    disc_errors: List[str] = []

    def _disc_wrapper(pls):
        try:
            deps.run_playlist_discovery_worker(pls, automation_id=None)
        except Exception as e:  # noqa: BLE001 - recorded into the phase result below
            deps.logger.error(f"[Pipeline] Discovery error: {e}")
            disc_errors.append(str(e))
        finally:
            disc_done.set()

    worker = threading.Thread(
        target=_disc_wrapper,
        args=(disc_playlists,),
        daemon=True,
        name='pipeline-discover',
    )
    worker.start()

    timed_out = False
    poll_start = time.time()
    while not disc_done.wait(timeout=3):
        elapsed = int(time.time() - poll_start)
        deps.update_progress(
            automation_id,
            progress=min(26 + elapsed // 4, 54),
            phase=f'Phase 2/4: Identifying... ({elapsed}s)',
        )
        if elapsed > DISCOVERY_TIMEOUT_SECONDS:
            timed_out = True
            deps.update_progress(
                automation_id,
                log_line='Identification timed out after 1 hour',
                log_type='warning',
            )
            break

    if timed_out:
        # M13: don't hand off to sync while the worker can still be mutating
        # playlist metadata — join with a grace period first. The thread is
        # daemon so it can't be force-cancelled; if it's still alive after
        # the grace period the phase is still reported timed-out.
        disc_done.wait(timeout=DISCOVERY_TIMEOUT_GRACE_SECONDS)
        still_running = not disc_done.is_set()
        deps.update_progress(
            automation_id,
            progress=55,
            phase='Phase 2/4: Identification timed out',
            log_line='Phase 2: identification timed out' + (
                ' (worker still running after grace period)' if still_running else ''),
            log_type='error',
        )
        return {
            'status': 'timed_out',
            'error': 'Discovery timed out after 1 hour',
            'worker_still_running': still_running,
        }

    if disc_errors:
        # M14: the worker raised — record it; never report success.
        error = disc_errors[0]
        deps.update_progress(
            automation_id,
            progress=55,
            phase='Phase 2/4: Identification failed',
            log_line=f'Phase 2 failed: identification error: {error}',
            log_type='error',
        )
        return {'status': 'failed', 'error': error}

    deps.update_progress(
        automation_id,
        progress=55,
        phase='Phase 2/4: Identification complete',
        log_line='Phase 2 done: identification complete',
        log_type='success',
    )
    return {'status': 'completed', 'error': ''}
