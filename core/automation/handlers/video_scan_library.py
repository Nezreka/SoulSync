"""Automation handler: ``video_scan_library`` action.

The VIDEO twin of music's ``scan_library``. It does two things, in order:

  1. Tells the active media server (Plex/Jellyfin) to rescan ONLY the
     user's selected VIDEO sections (the movie + TV libraries chosen in
     Settings) — never the music library.
  2. Reads the server's current state into ``video.db`` so freshly-added
     media shows up as owned on the video side.

Both run through injected seams (``server_refresh`` / ``run_video_scan``)
so the handler stays a pure function: production lazily binds the real
``core.video`` functions; tests pass fakes and never spin up Flask, a DB,
or a media-server client.

ISOLATION NOTE: this handler lives on the SHARED automation side, so it
is allowed to import ``core.video`` — the isolation contract only forbids
``core/video`` and ``api/video`` from importing the MUSIC side, not the
other way round. Video core stays import-clean; the bridge lives here.

Like ``scan_library``, the handler owns its own progress reporting
(``_manages_own_progress: True``) so the engine doesn't stomp the live
phase string with a generic 'completed' label.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("automation.video_scan_library")

from core.automation.deps import AutomationDeps


def _anime_counts(result: Dict[str, Any]) -> Dict[str, int]:
    """the anime a scan counted apart (only while an anime library is
    usable): {anime, anime_episodes}, else {}"""
    if 'anime' not in result:
        return {}
    return {'anime': int(result.get('anime', 0) or 0),
            'anime_episodes': int(result.get('anime_episodes', 0) or 0)}


def _shows_said(shows: int, episodes: int, anime: Dict[str, int]) -> str:
    """'94 shows, 1200 episodes', and with anime counted apart
    '94 shows, 1200 episodes, 41 anime, 900 anime episodes'"""
    said = f'{shows} shows, {episodes} episodes'
    if anime:
        said += f", {anime['anime']} anime, {anime['anime_episodes']} anime episodes"
    return said


def _default_server_refresh(media_type: str = "all") -> Dict[str, Any]:
    """Production wiring: nudge the media server to rescan its video sections.
    ``media_type`` scopes it to the Movie or TV section; 'all' nudges both."""
    from core.video.sources import refresh_video_server_sections
    return refresh_video_server_sections(media_type)


def _default_linked_refresh(media_type: str, item: Any = None) -> Optional[str]:
    """with plex and jellyfin linked: the other server looks too, unless it has the
    download already. returns its name, None when nothing is linked."""
    from core.video.sources import refresh_linked_server
    return refresh_linked_server(media_type, item)


def _default_run_video_scan(mode: str, media_type: str = "all") -> Dict[str, Any]:
    """Production wiring: read the server into video.db (blocking). ``media_type``
    scopes it to one library ('movie' / 'show'); 'all' does both."""
    from api.video import get_video_db
    from core.video.scanner import get_video_scanner
    from core.video.sources import scan_video_source
    return get_video_scanner(get_video_db()).scan_sync(scan_video_source, mode, media_type)


def auto_video_scan_library(
    config: Dict[str, Any],
    deps: AutomationDeps,
    *,
    server_refresh: Optional[Callable[[], Dict[str, Any]]] = None,
    run_video_scan: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Trigger a server-side video rescan, then mirror the result into video.db.

    ``config['media_type']`` scopes the scan to one library — 'movie' or 'show'
    (TV); 'all' (default) does both. Movies and TV are independent libraries, so
    the Movie scan never touches TV and vice-versa.

    Returns one of:
      - ``{'status': 'completed', '_manages_own_progress': True, 'movies': .., 'shows': .., 'episodes': ..}``
      - ``{'status': 'skipped', 'reason': '...'}`` (another scan was already running)
      - ``{'status': 'error', 'error': '...', '_manages_own_progress': True}``
    """
    server_refresh = server_refresh or _default_server_refresh
    run_video_scan = run_video_scan or _default_run_video_scan

    automation_id = config.get('_automation_id')
    # 'full' is the safe default — upsert everything, never prune. 'deep' prunes
    # what the server no longer has; only use it when the config asks explicitly.
    mode = config.get('mode') or 'full'
    media_type = config.get('media_type') or 'all'
    lib_label = {'movie': 'Movie', 'show': 'TV'}.get(media_type, 'video')

    try:
        deps.update_progress(
            automation_id,
            phase=f'Asking media server to rescan {lib_label} sections...',
            progress=10,
            log_line=f'Triggering server-side {lib_label} scan',
            log_type='info',
        )

        # Step 1 — best-effort server nudge, scoped to the same library we're about
        # to read. A server that can't be triggered (none configured, or an adapter
        # without refresh support) is surfaced as a warning, NOT a hard failure: the
        # read below still mirrors whatever the server currently reports.
        refresh = server_refresh(media_type) or {}
        if not refresh.get('ok'):
            deps.update_progress(
                automation_id,
                log_line='Server scan trigger unavailable: ' + str(refresh.get('error') or 'unknown'),
                log_type='warning',
            )
        else:
            sections = refresh.get('sections')
            detail = str(sections) + ' video section(s)' if sections else 'selected video section(s)'
            deps.update_progress(
                automation_id,
                progress=30,
                log_line='Server rescanning ' + detail,
                log_type='success',
            )

        # Step 2 — read the server into video.db (blocking; mirrors music's
        # scan handler blocking until the scan resolves).
        deps.update_progress(
            automation_id,
            phase=f'Reading {lib_label} library into SoulSync...',
            progress=45,
        )
        result = run_video_scan(mode, media_type) or {}
        state = result.get('state')
        # Singleton scanner already busy with another scan (e.g. the Movie + TV
        # deep scans firing close together) — skip cleanly, don't error.
        if state == 'in_progress':
            deps.update_progress(
                automation_id, status='finished', phase='Skipped',
                log_line='Another video scan is already running — skipping this run',
                log_type='info',
            )
            return {'status': 'skipped', 'reason': 'a video scan is already running',
                    '_manages_own_progress': True}
        if state == 'error':
            err = result.get('error') or 'Video library scan failed'
            deps.update_progress(
                automation_id,
                status='error',
                phase='Error',
                log_line=err,
                log_type='error',
            )
            return {'status': 'error', 'error': err, '_manages_own_progress': True}

        movies = int(result.get('movies', 0) or 0)
        shows = int(result.get('shows', 0) or 0)
        episodes = int(result.get('episodes', 0) or 0)
        anime = _anime_counts(result)
        # Summary names only the scanned library so a TV scan doesn't read "0 movies".
        if media_type == 'movie':
            summary = f'Movie library scanned: {movies} movies'
        elif media_type == 'show':
            summary = f'TV library scanned: {_shows_said(shows, episodes, anime)}'
        else:
            summary = f'Video library scanned: {movies} movies, {_shows_said(shows, episodes, anime)}'
        deps.update_progress(
            automation_id,
            status='finished',
            progress=100,
            phase='Complete',
            log_line=summary,
            log_type='success',
        )
        return {
            'status': 'completed',
            '_manages_own_progress': True,
            'movies': movies,
            'shows': shows,
            'episodes': episodes,
            **anime,
        }

    except Exception as e:  # noqa: BLE001 — automation handlers must never raise into the engine
        deps.update_progress(
            automation_id,
            status='error',
            phase='Error',
            log_line=str(e),
            log_type='error',
        )
        return {'status': 'error', 'error': str(e), '_manages_own_progress': True}


# ── post-download chain (video twin of music's scan_library → start_database_update) ──
# Split into two stages so the calendar/library reflect a download promptly, mirroring
# the music side: tell the server to rescan, WAIT until its scan queue is actually idle
# (a big library can take 10-20 min — a fixed wait would read too early), then fire
# 'video_library_scan_completed'; stage 2 listens for that and reads the fresh state.

def _default_scan_status(media_type: str = "all"):
    """Production wiring: True/False if the active server is/ isn't scanning, or None
    when it can't report (so the caller falls back to a fixed wait)."""
    from core.video.sources import video_server_scan_in_progress
    return video_server_scan_in_progress(media_type)


def _default_latest_completed(media_type: str):
    """The newest completed grab of a type — the probe target for the smart skip."""
    from api.video import get_video_db
    return get_video_db().latest_completed_download(media_type)


def _default_server_has_item(media_type: str, item) -> bool:
    """Does the active server already have this specific grab indexed?"""
    from core.video.sources import video_server_has_item
    return video_server_has_item(media_type, item)


def wait_for_server_scan(scan_status, sleep, *, grace_seconds: int = 15,
                         interval_seconds: int = 10, cap_seconds: int = 3600,
                         fallback_seconds: int = 120) -> int:
    """Block until the media server's scan queue goes idle, then return ~seconds waited.

    ``scan_status()`` returns True (scanning), False (idle) or None (can't tell). After
    a short grace — so the just-triggered scan has time to register as running — poll
    every ``interval_seconds`` until idle or ``cap_seconds`` (a generous backstop for a
    huge library). If the server can't report its state, fall back to a fixed
    ``fallback_seconds`` wait — exactly the old behaviour. ``sleep`` is injected and
    elapsed is counted from the sleeps, so tests never actually block."""
    grace = max(0, grace_seconds)
    if grace:
        sleep(grace)
    waited = grace
    try:
        status = scan_status()
    except Exception:   # noqa: BLE001 - status is best-effort
        status = None
    if status is None:
        extra = max(0, fallback_seconds - waited)
        if extra:
            sleep(extra)
        return waited + extra
    while status is True and waited < cap_seconds:
        sleep(interval_seconds)
        waited += interval_seconds
        try:
            status = scan_status()
        except Exception:   # noqa: BLE001
            status = None
        if status is None:   # lost the ability to tell — stop waiting, don't hang
            break
    return waited


def probe_present_libraries(candidates, has_item, sleep, *, grace_seconds: int = 120,
                            interval_seconds: int = 15):
    """Which libraries does the server ALREADY have the newest grab for?

    ``candidates`` = [(scope, item), …]. A freshly-dropped file takes ~1-2 min to show
    up even with the server's auto-scan ON, so we POLL: check each candidate, and give
    the server up to ``grace_seconds`` (re-checking every ``interval_seconds``) to
    ingest before giving up on it. Returns the set of scopes confirmed present (→ skip
    their crawl); anything still missing when grace expires stays out (→ gets crawled).
    A probe that errors is treated as 'not present' (conservative). ``sleep`` injected."""
    pending = list(candidates or [])
    present = set()
    waited = 0
    while True:
        still = []
        for scope, item in pending:
            try:
                if has_item(scope, item):
                    present.add(scope)
                    continue
            except Exception:   # noqa: BLE001, S110 - uncertainty → keep probing, then scan
                pass
            still.append((scope, item))
        pending = still
        if not pending or waited >= grace_seconds:
            return present
        sleep(interval_seconds)
        waited += interval_seconds


_LIB = {'movie': 'Movie', 'show': 'TV'}


def auto_video_scan_server(
    config: Dict[str, Any],
    deps: AutomationDeps,
    *,
    server_refresh: Optional[Callable[..., Dict[str, Any]]] = None,
    sleep: Optional[Callable[[float], None]] = None,
    emit: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    scan_status: Optional[Callable[..., Any]] = None,
    latest_completed: Optional[Callable[[str], Any]] = None,
    server_has_item: Optional[Callable[[str, Any], bool]] = None,
    linked_refresh: Optional[Callable[..., Optional[str]]] = None,
) -> Dict[str, Any]:
    """Stage 1: get the server to index our new downloads, then fire
    'video_library_scan_completed' so the DB-update twin reads the fresh state.

    SMART SKIP (``skip_if_present``, default on): scanning is expensive, and many
    servers auto-ingest new files. So per library, we first probe whether the server
    already has the NEWEST grab of that type (from download history) — if it does, it
    already picked everything up, and we skip that library's crawl. Only libraries the
    server is missing get the (expensive) rescan + poll-until-idle. We always emit so
    stage 2 still READS the new items into video.db. (Video twin of music's scan_library.)

    a skipped library is only skipped on the video server: a second server that is
    linked to it is still told, unless it has the download too (#3177)."""
    if linked_refresh is None:      # a test that stands in for the server stands in for both
        linked_refresh = _default_linked_refresh if server_refresh is None else (lambda *_a: None)
    server_refresh = server_refresh or _default_server_refresh
    sleep = sleep or time.sleep
    emit = emit or deps.engine.emit
    scan_status = scan_status or _default_scan_status
    latest_completed = latest_completed or _default_latest_completed
    server_has_item = server_has_item or _default_server_has_item
    automation_id = config.get('_automation_id')
    media_type = config.get('media_type') or 'all'
    skip_if_present = config.get('skip_if_present', True)
    try:
        fallback = int(config.get('debounce_seconds') or 120)
    except (TypeError, ValueError):
        fallback = 120
    try:
        cap = int(config.get('max_wait_minutes') or 60) * 60
    except (TypeError, ValueError):
        cap = 3600
    try:
        _pg = config.get('probe_grace_minutes')   # 0 is valid (probe once, no wait)
        grace = max(0, int(float(_pg if _pg is not None else 2) * 60))
    except (TypeError, ValueError):
        grace = 120
    try:
        # Which libraries actually need the expensive crawl? Skip any the server already
        # has the newest grab for (it auto-ingested → nothing to find). Fresh drops take
        # ~1-2 min to appear even with auto-scan ON, so POLL the probe over a grace
        # window instead of checking once immediately (which would always miss).
        scopes = ['movie', 'show'] if media_type == 'all' else \
            ([media_type] if media_type in ('movie', 'show') else ['movie', 'show'])
        present = set()
        if skip_if_present:
            candidates = []
            for sc in scopes:
                try:
                    latest = latest_completed(sc)
                except Exception:   # noqa: BLE001
                    latest = None
                if latest:
                    candidates.append((sc, latest))
            if candidates:
                deps.update_progress(automation_id, progress=15,
                                     phase='Checking whether the server already has the new downloads…',
                                     log_line='Probing the server (giving its auto-scan time to ingest)…',
                                     log_type='info')
                present = probe_present_libraries(candidates, server_has_item, sleep,
                                                  grace_seconds=grace)
                for sc in present:
                    deps.update_progress(
                        automation_id, log_line=f'{_LIB[sc]} library: server already has the newest grab — skipping its scan',
                        log_type='info')
                    linked = linked_refresh(sc, dict(candidates).get(sc))
                    if linked:
                        deps.update_progress(
                            automation_id, log_type='info',
                            log_line=f'{_LIB[sc]} library: {linked.capitalize()} looks for it too')
        to_scan = [sc for sc in scopes if sc not in present]

        waited, server_name = 0, ''
        if to_scan:
            scan_scope = 'all' if set(to_scan) == {'movie', 'show'} else to_scan[0]
            lib_label = _LIB.get(scan_scope, 'video')
            deps.update_progress(automation_id, phase=f'Asking media server to rescan {lib_label}…', progress=20,
                                 log_line=f'Triggering server-side {lib_label} scan', log_type='info')
            refresh = server_refresh(scan_scope) or {}
            if not refresh.get('ok'):
                deps.update_progress(automation_id,
                                     log_line='Server scan trigger unavailable: ' + str(refresh.get('error') or 'unknown'),
                                     log_type='warning')
            if refresh.get('linked'):
                deps.update_progress(automation_id, log_type='info',
                                     log_line=f"{str(refresh['linked']).capitalize()} looks for it too")
            server_name = refresh.get('server') or ''
            deps.update_progress(automation_id, phase='Waiting for the server to finish indexing…', progress=55)
            waited = wait_for_server_scan(lambda: scan_status(scan_scope), sleep,
                                          fallback_seconds=fallback, cap_seconds=cap)
        else:
            deps.update_progress(automation_id, progress=55,
                                 log_line='Server already has all the new downloads — no scan needed',
                                 log_type='success')

        # Always emit with the ORIGINAL scope so stage 2 reads everything we grabbed.
        emit('video_library_scan_completed', {'server': server_name, 'media_type': media_type})
        done = (f'Server scan finished (~{waited}s) — updating the database' if to_scan
                else 'Skipped server scan — updating the database')
        deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                             log_line=done, log_type='success')
        return {'status': 'completed', '_manages_own_progress': True,
                'scanned': to_scan, 'skipped': [s for s in scopes if s not in to_scan]}
    except Exception as e:  # noqa: BLE001
        deps.update_progress(automation_id, status='error', phase='Error', log_line=str(e), log_type='error')
        return {'status': 'error', 'error': str(e), '_manages_own_progress': True}


def auto_video_update_database(
    config: Dict[str, Any],
    deps: AutomationDeps,
    *,
    run_video_scan: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2: read the (now-rescanned) server into video.db — INCREMENTAL by default
    (newest-first, stop after N consecutive known). Video twin of start_database_update.

    ``media_type`` scopes it to the Movie or TV library ('all' does both). When fired by
    the post-download chain it inherits the scope of the scan that ran (carried on the
    event), so a TV-only rescan updates only TV."""
    run_video_scan = run_video_scan or _default_run_video_scan
    automation_id = config.get('_automation_id')
    mode = config.get('mode') or 'incremental'
    media_type = (config.get('media_type')
                  or (config.get('_event_data') or {}).get('media_type')
                  or 'all')
    lib_label = {'movie': 'Movie', 'show': 'TV'}.get(media_type, 'video')
    # 'deep'/'full' re-read the whole library; 'incremental' only grabs new items.
    phase = (f'Re-reading the {lib_label} library from the server…' if mode in ('deep', 'full')
             else f'Reading new {lib_label} media into SoulSync…')
    try:
        deps.update_progress(automation_id, phase=phase, progress=40)
        result = run_video_scan(mode, media_type) or {}
        if result.get('state') == 'in_progress':
            deps.update_progress(automation_id, status='finished', phase='Skipped',
                                 log_line='Another video scan is already running — skipping this run',
                                 log_type='info')
            return {'status': 'skipped', 'reason': 'a video scan is already running',
                    '_manages_own_progress': True}
        if result.get('state') == 'error':
            err = result.get('error') or 'Video database update failed'
            deps.update_progress(automation_id, status='error', phase='Error', log_line=err, log_type='error')
            return {'status': 'error', 'error': err, '_manages_own_progress': True}
        movies = int(result.get('movies', 0) or 0)
        shows = int(result.get('shows', 0) or 0)
        episodes = int(result.get('episodes', 0) or 0)
        anime = _anime_counts(result)
        if media_type == 'movie':
            summary = f'Video database updated: {movies} movies'
        elif media_type == 'show':
            summary = f'Video database updated: {_shows_said(shows, episodes, anime)}'
        else:
            summary = f'Video database updated: {movies} movies, {_shows_said(shows, episodes, anime)}'
        deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                             log_line=summary, log_type='success')
        try:      # 'Video Database Updated' event trigger (chain: → overlays/collections)
            deps.engine.emit('video_database_update_completed',
                             {'media_type': media_type, 'mode': mode,
                              'movies': movies, 'shows': shows, 'episodes': episodes, **anime})
        except Exception:   # noqa: BLE001 - the event is a nicety
            logger.exception('video update-completed emit failed')
        return {'status': 'completed', '_manages_own_progress': True,
                'movies': movies, 'shows': shows, 'episodes': episodes, **anime}
    except Exception as e:  # noqa: BLE001
        deps.update_progress(automation_id, status='error', phase='Error', log_line=str(e), log_type='error')
        return {'status': 'error', 'error': str(e), '_manages_own_progress': True}
