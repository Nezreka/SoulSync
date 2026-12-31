"""Automation handler: ``video_refresh_airing_schedules`` action.

Keeps the TV calendar honest. The "Wishlist Episodes Airing Today" automation reads the
LOCAL ``episodes`` table — which is only refreshed from TMDB on initial enrichment, a manual
re-match, or lazily when you open a show's page. So a newly-announced or rescheduled episode
can sit unknown indefinitely, and the airing automation misses it.

This runs daily (a couple hours before the airing run) and re-pulls each still-airing
watchlist show's season/episode schedule from TMDB (air dates, stills, overviews) so the
calendar is current when the airing automation reads it.

Scope: the EFFECTIVE watchlist's continuing LIBRARY shows (follows ∪ airing library shows,
skipping ended/canceled — they'll never air again, and skipping tmdb-only follows, which have
no episodes table to refresh). Like the other video handlers it owns its progress reporting
(``_manages_own_progress``); the show fetch + per-show refresh are injected seams, so the
handler is a pure function tests drive with fakes.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from core.automation.deps import AutomationDeps

from core.automation.handlers.video_run_guard import VideoRunGuard
from utils.logging_config import get_logger

logger = get_logger("automation.video_refresh_airing_schedules")

# Overlap guard: the engine skips a run while this is True (busy).
_RUN_GUARD = VideoRunGuard(timeout_seconds=7200)  # refresh can take a while


def is_refresh_already_running() -> bool:
    """Guard for the engine: True if a refresh run is in progress."""
    return _RUN_GUARD()



def _default_fetch_shows() -> List[Dict[str, Any]]:
    """Production wiring: the still-airing watchlist shows that live in the library."""
    from api.video import get_video_db
    from core.profile_context import get_current_profile_id
    from core.video.sources import resolve_video_server
    from core.automation.handlers.video_profile_fanout import extra_profiles
    try:
        pid = int(get_current_profile_id() or 1)
    except Exception:
        pid = 1
    db = get_video_db()
    server = resolve_video_server()
    shows = db.watchlist_continuing_shows(server, profile_id=pid)
    # the watchlist is per-profile: the admin-owned run also refreshes the
    # shows other profiles follow, each show once.
    try:
        others = extra_profiles(pid, db.watchlist_profile_ids(['show']))
    except Exception:   # noqa: BLE001 - can't list followers: refresh the owner's like before
        others = []
    seen = {s.get('library_id') for s in shows}
    for other in others:
        for s in db.watchlist_continuing_shows(server, profile_id=other) or []:
            if s.get('library_id') not in seen:
                seen.add(s.get('library_id'))
                shows.append(s)
    # while an anime library is usable each show says whether it is anime
    # (the library page's anime side), so the result counts anime apart
    try:
        if shows and db.anime_side_on():
            anime = db.anime_side_refs(show_ids=[s.get('library_id') for s in shows])['ids']
            for s in shows:
                s['anime'] = s.get('library_id') in anime
    except Exception:   # noqa: BLE001 - unmarked shows are counted together, as before
        logger.debug('anime side not read', exc_info=True)
    return shows


def _stamp_refresh() -> bool:
    """Stamp the receipt: the calendar reads this to say whether the window it
    is drawing is current. Returns False if the stamp could not be written."""
    try:
        from api.video import get_video_db
        get_video_db().mark_airing_schedule_refreshed()
        return True
    except Exception:   # noqa: BLE001 - a missing receipt must not fail the run
        return False


def _default_refresh_show(library_id: Any) -> Dict[str, Any]:
    """Re-pull a library show's TMDB season/episode schedule (the lazy on-view backfill,
    invoked deliberately). Re-matches + cascades episodes, so air dates/stills refresh.

    ``with_ratings=False`` — we only need schedules, and the per-show OMDb ratings call
    would burn the daily quota across a whole watchlist. ``recent_seasons_only=True`` —
    new episodes only land in the current season, so this pulls just the latest season(s)
    instead of every season of every airing show every night (one API call per season, per
    show, on settled history that never changes) — the difference between ~1 and ~5+ calls
    per show, which matters a lot at hundreds of airing shows."""
    from core.video.enrichment.engine import get_video_enrichment_engine
    return get_video_enrichment_engine().refresh_show_art(
        library_id, with_ratings=False, recent_seasons_only=True) or {}


def auto_video_refresh_airing_schedules(
    config: Dict[str, Any],
    deps: AutomationDeps,
    *,
    fetch_shows: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    refresh_show: Optional[Callable[[Any], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Refresh the TMDB episode schedule for every still-airing watchlist library show, so
    the airing automation's calendar read is current.

    Returns ``{'status': 'completed', 'refreshed': int, 'failed': int, 'shows': int, ...}``.
    When the shows say whether they are anime (``anime``, while an anime library
    is usable) anime is counted apart (``anime``, ``anime_refreshed``) and
    ``shows`` / ``refreshed`` leave it out."""
    with _RUN_GUARD:
        fetch_shows = fetch_shows or _default_fetch_shows
        refresh_show = refresh_show or _default_refresh_show
        automation_id = config.get('_automation_id')
        try:
            deps.update_progress(automation_id, phase='Finding shows to refresh…', progress=8,
                                 log_line='Reading your watchlist for still-airing shows', log_type='info')
            shows = fetch_shows() or []
            total = len(shows)
            if not total:
                # Nothing to refresh means the calendar is trivially current — stamp
                # it, otherwise "empty watchlist" degrades into "stale" forever.
                _stamp_refresh()
                deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                                     log_line='No airing shows on your watchlist to refresh', log_type='success')
                return {'status': 'completed', 'refreshed': 0, 'failed': 0, 'shows': 0,
                        '_manages_own_progress': True}

            split = any('anime' in s for s in shows)
            refreshed = failed = anime_refreshed = 0
            for i, s in enumerate(shows):
                title = s.get('title') or ('show %s' % s.get('library_id'))
                deps.update_progress(
                    automation_id, phase='Refreshing TV schedules…', progress=10 + int(i / total * 85),
                    log_line="Pulling the latest episodes for '%s'  (%d/%d)" % (title, i + 1, total),
                    log_type='info')
                try:
                    ok = bool((refresh_show(s.get('library_id')) or {}).get('ok'))
                except Exception:   # noqa: BLE001 - one show failing must not stop the rest
                    ok = False
                if ok and s.get('anime'):
                    anime_refreshed += 1
                elif ok:
                    refreshed += 1
                else:
                    failed += 1

            # Stamp the receipt if anything got fresher. A run that failed every show
            # has not made the calendar any truer — no stamp. (The zero-show early
            # return above stamps: nothing to refresh is trivially current.)
            if (refreshed or anime_refreshed) and not _stamp_refresh():
                deps.update_progress(automation_id, log_type='warning',
                                     log_line='Schedules refreshed, but the calendar '
                                              'freshness stamp could not be written')
            done = 'Refreshed %d show schedule(s)' % refreshed
            if split:
                done += ' and %d anime schedule(s)' % anime_refreshed
            if failed:
                done += ' · %d failed' % failed
            deps.update_progress(automation_id, status='finished', progress=100, phase='Complete',
                                 log_line=done, log_type='success')
            out = {'status': 'completed', 'refreshed': refreshed, 'failed': failed, 'shows': total,
                   '_manages_own_progress': True}
            if split:
                n_anime = sum(1 for s in shows if s.get('anime'))
                out.update({'shows': total - n_anime, 'anime': n_anime, 'anime_refreshed': anime_refreshed})
            return out
        except Exception as e:  # noqa: BLE001
            deps.update_progress(automation_id, status='error', phase='Error', log_line=str(e), log_type='error')
            return {'status': 'error', 'error': str(e), '_manages_own_progress': True}
