"""Wishlist processing helpers."""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from contextlib import AbstractContextManager
from types import SimpleNamespace
from typing import Any, Callable, Dict, Iterable, List, Optional

from core.downloads.history import ALBUM_PREFIXES
from core.downloads.origin import HAND_PICKED_ID_PREFIXES, is_wishlist_batch_label
from core.downloads.queued_tracks import pack_tracks
from core.wishlist.payloads import build_failed_track_wishlist_context
from core.wishlist.selection import filter_wishlist_tracks_by_category, sanitize_and_dedupe_wishlist_tracks
from core.wishlist.service import get_wishlist_service, wishlist_rows_for_sweep as _rows_for_sweep
from core.wishlist.state import get_wishlist_cycle, set_wishlist_cycle
from utils.logging_config import get_logger


module_logger = get_logger("wishlist.processing")
logger = module_logger


# Album-bundle is wasteful for single-track wishlist items (downloads
# the entire album to claim one file), so the bundle path only engages
# when an album has ``N`` or more missing tracks in the wishlist. Default
# 2 catches the "this user is missing several tracks from one album"
# case while keeping single-track-per-album items on the cheaper
# per-track flow. Configurable via ``wishlist.album_bundle_min_tracks``
# for users who want different behaviour.
_DEFAULT_ALBUM_BUNDLE_MIN_TRACKS = 2


def _resolve_album_bundle_threshold() -> int:
    """Return the configured min-tracks-per-album threshold for the
    wishlist album-bundle grouper. Falls back to the default when the
    config key is missing or carries garbage — same defensive shape as
    the rest of the config-driven knobs in core/."""
    try:
        from core.settings import config_manager
        raw = config_manager.get('wishlist.album_bundle_min_tracks',
                                 _DEFAULT_ALBUM_BUNDLE_MIN_TRACKS)
        value = int(raw)
        if value >= 1:
            return value
    except Exception:  # noqa: S110 — defensive config-read fallback; uses default below
        pass
    return _DEFAULT_ALBUM_BUNDLE_MIN_TRACKS


@dataclass
class WishlistAutoProcessingRuntime:
    """Dependencies needed to run automatic wishlist processing outside the controller."""

    processing_guard: Callable[[], AbstractContextManager[bool]]
    is_actually_processing: Callable[[], bool]
    app_context_factory: Callable[[], AbstractContextManager[Any]]
    get_profiles_database: Callable[[], Any]
    get_music_database: Callable[[], Any]
    download_batches: Dict[str, Dict[str, Any]]
    tasks_lock: Any
    update_automation_progress: Callable[..., Any]
    automation_engine: Any
    missing_download_executor: Any
    run_full_missing_tracks_process: Callable[..., Any]  # (batch_id, playlist_id, tracks, serialize=False)
    get_batch_max_concurrent: Callable[[], int]
    get_active_server: Callable[[], str]
    current_time_fn: Callable[[], float]
    profile_id: int = 1
    logger: Any = module_logger
    # Dedicated pool for the inline-blocking per-album bundle downloads.
    # Album-bundle batches block their worker thread for the whole search +
    # download; running them on the shared ``missing_download_executor`` lets a
    # burst of album batches (e.g. a big Album-Completeness "Fix all" → wishlist)
    # starve the per-track flow AND the user's manual "Download Wishlist" (#740).
    # Routing them here keeps the shared pool free. Falls back to the shared
    # executor when unset (older callers / tests) — see the submit site below.
    album_bundle_executor: Any = None


def remove_completed_tracks_from_wishlist(
    batch: Dict[str, Any],
    download_tasks: Dict[str, Dict[str, Any]],
    remove_from_wishlist: Callable[[Dict[str, Any]], Any],
    *,
    logger=logger,
) -> int:
    """Remove completed batch tasks from the wishlist."""
    removed_count = 0
    for task_id in batch.get('queue', []):
        if task_id in download_tasks:
            task = download_tasks[task_id]
            if task.get('status') == 'completed':
                try:
                    track_info = task.get('track_info', {})
                    context = {'track_info': track_info, 'original_search_result': track_info}
                    # #1289: same proof the per-track callback needs. 'completed'
                    # is a task state, not a library state — the verification
                    # worker's no-context branch completes a task whose file
                    # never left the downloads folder, and an atomic batch's
                    # tasks complete while their files are still staged (those
                    # were already settled by the publish itself).
                    remove_from_wishlist(context, published_path=task.get('final_file_path'),
                                         quiet_refusal=True)
                    removed_count += 1
                except Exception as exc:
                    logger.error(f"[Wishlist Processing] Error removing completed track from wishlist: {exc}")
    return removed_count


def _tag_wishlist_owner(tracks, profile_id) -> None:
    """Mark each wishlist track with the profile it belongs to and the library
    that profile fills. A run spanning several profiles dispatches each one's
    tracks under its own profile -- which is also where its downloads land
    (#1199): the batch's library follows its profile -- and deduplicates per
    library, never across two of them."""
    from core.library_scope import library_scope_for_profile, owner_for_scope
    library = owner_for_scope(library_scope_for_profile(profile_id))
    for track in tracks or []:
        if isinstance(track, dict):
            track['_wishlist_profile_id'] = profile_id
            track['_wishlist_library'] = library
            # what upstream's per-owner steps read (H10 batching, the S13
            # backoff clear)
            track['profile_id'] = profile_id


# stamped on every batch of a whole-wishlist run, automatic or "Download now"
# (#2242): while one of them is live another whole run would queue every album
# a second time. a scoped run (picked tracks, one playlist) never carries it
FULL_RUN_KEY = 'wishlist_full_run'
_TERMINAL_BATCH_PHASES = frozenset({'complete', 'error', 'cancelled', 'failed'})


def live_full_wishlist_batches(download_batches) -> list:
    """ids of the live batches of a whole-wishlist run. caller holds tasks_lock"""
    return [
        bid for bid, row in download_batches.items()
        if isinstance(row, dict) and row.get(FULL_RUN_KEY)
        and row.get('phase') not in _TERMINAL_BATCH_PHASES
    ]


def make_wishlist_batch_row(
    *,
    playlist_id: str,
    playlist_name: str,
    track_count: int,
    max_concurrent: int,
    profile_id: int,
    phase: str,
    run_id: str | None = None,
    is_album: bool = False,
    album_context: Optional[Dict[str, Any]] = None,
    artist_context: Optional[Dict[str, Any]] = None,
    extra_fields: Optional[Dict[str, Any]] = None,
    tracks: Optional[list] = None,
) -> Dict[str, Any]:
    """Single source of truth for a wishlist ``download_batches`` row.

    ``tracks`` are the wishlist rows this batch downloads. The row keeps only
    their keys and indexes (``wishlist_rows``), so the download window can show
    this batch's songs before its tasks exist instead of the whole wishlist
    (#2782).

    The auto and manual wishlist flows used to build this ~20-field dict in four
    separate places, which let their batch shapes silently drift apart. They now
    all go through here so every wishlist batch has an IDENTICAL field shape; the
    genuinely per-flow differences (initial ``phase``, the auto-only
    ``auto_initiated`` / ``current_cycle`` fields, album vs residual contexts) are
    explicit arguments / ``extra_fields``.

    NOTE: this builds the row only — it does NOT decide grouping, batch-id
    allocation, or dispatch (parallel-submit vs serial), which legitimately
    differ between the flows and stay in their callers.
    """
    row: Dict[str, Any] = {
        'phase': phase,
        'playlist_id': playlist_id,
        'playlist_name': playlist_name,
        'queue': [],
        'active_count': 0,
        'max_concurrent': max_concurrent,
        'queue_index': 0,
        'analysis_total': track_count,
        'analysis_processed': 0,
        'analysis_results': [],
        'permanently_failed_tracks': [],
        'cancelled_tracks': set(),
        'force_download_all': True,
        'profile_id': profile_id,
        'is_album_download': is_album,
        'album_context': album_context,
        'artist_context': artist_context,
        'wishlist_run_id': run_id,
    }
    if tracks is not None:
        row['wishlist_rows'] = wishlist_batch_rows(tracks)
    if extra_fields:
        row.update(extra_fields)
    return row


def wishlist_batch_rows(tracks: list) -> list:
    """The wishlist rows a batch holds, as ``{"key", "index"}``: the key is
    the row's ``spotify_track_id`` (what ``/api/wishlist/tracks`` returns), the
    index is the row's place in the run, the ``track_index`` its tasks get."""
    rows = []
    for i, track in enumerate(tracks or []):
        if not isinstance(track, dict):
            continue
        key = track.get('spotify_track_id') or track.get('id')
        if not key:
            continue
        index = track.get('_original_index', i)
        rows.append({'key': str(key), 'index': index if isinstance(index, int) else i})
    return rows


def _run_wishlist_cycle(
    runtime,
    *,
    playlist_id: str,
    cycle: str,
    tracks: list,
    run_id: str,
    auto_initiated: bool,
    first_batch_id: Optional[str] = None,
    batch_extra_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """THE single wishlist orchestration engine — both the auto timer and the
    manual trigger call this, so a manual scan runs the exact same code path as
    an auto scan (group → per-album + residual batches → register → dispatch).

    Per-flow differences are arguments, not separate code:
      * ``auto_initiated`` stamps the auto-only fields (auto_initiated /
        auto_processing_timestamp / current_cycle, which also drives the
        once-per-run cycle toggle on completion) and selects the auto vs manual
        display-name + log style.
      * ``first_batch_id`` lets the manual flow reuse its synchronously-created
        placeholder batch so the modal's existing poll target stays valid.

    Album batches block their worker for the whole search+download, so they run
    on the dedicated album pool; the residual per-track batch runs on the shared
    pool. Returns a summary dict (submitted ids + album / residual counts).
    """
    logger = runtime.logger
    from core.wishlist.album_grouping import group_wishlist_tracks_by_album

    # stopped while the manual run was still preparing: the placeholder is
    # about to be rebuilt as the first album batch, which would quietly undo
    # the cancel and start the downloads anyway
    if first_batch_id is not None:
        with runtime.tasks_lock:
            placeholder = runtime.download_batches.get(first_batch_id) or {}
            if placeholder.get('phase') == 'cancelled':
                logger.info(f"[Manual-Wishlist] {first_batch_id} was stopped before dispatch")
                return {'submitted': [], 'album_batches': 0, 'residual_count': 0}

    extra_fields = dict(batch_extra_fields or {})
    # every wishlist batch is force_download_all, so the download master skips
    # its own library check. the batch checks each track against the library
    # just before it would download it: on the timer that covers what the
    # cycle-start sweep (#2221) didn't reach; a run started by hand or through
    # /api/v1/wishlist/process has no sweep at all, and downloaded a second
    # copy of a song the library already owned (#2445). upgrade wishes are
    # never checked (owning it is the point)
    extra_fields.setdefault('check_owned_before_download', True)
    if auto_initiated:
        extra_fields.update({
            'auto_initiated': True,
            'auto_processing_timestamp': runtime.current_time_fn(),
            'current_cycle': cycle,
        })

    # Reuse the caller-provided placeholder id for the FIRST batch created; every
    # other batch gets a fresh uuid.
    _reuse_id = first_batch_id

    def _alloc_id() -> str:
        nonlocal _reuse_id
        if _reuse_id is not None:
            bid, _reuse_id = _reuse_id, None
            return bid
        return str(uuid.uuid4())

    album_executor = runtime.album_bundle_executor or runtime.missing_download_executor
    submitted: list = []
    album_batch_total = 0
    residual_total = 0

    # H10: one batch set per OWNER profile. A track wishlisted by profile 2
    # must download into profile 2's library — stamping every batch with the
    # runtime's profile (the auto flow hardcodes 1) put other profiles'
    # tracks in the wrong library forever, because the scoped success DELETE
    # only clears the profiles that own the published path (#1199).
    owner_groups: dict[Any, list] = {}
    for track in tracks:
        owner = (track.get('_wishlist_profile_id') or track.get('profile_id')
                 or runtime.profile_id)
        owner_groups.setdefault(owner, []).append(track)

    for owner_profile_id, owner_tracks in owner_groups.items():
        # Albums cycle splits into per-album bundles; singles keep the single
        # per-track batch shape (Spotify already classifies them away from albums).
        grouping = (
            group_wishlist_tracks_by_album(
                owner_tracks, min_tracks_per_album=_resolve_album_bundle_threshold(),
            )
            if cycle == 'albums' else None
        )

        album_groups = grouping.album_groups if grouping else []
        for album_idx, group in enumerate(album_groups):
            album_batch_id = _alloc_id()
            album_name = group.album_context.get('name', 'Unknown')
            batch_name = (
                f"Wishlist (Auto - Album: {album_name})" if auto_initiated
                else f"Wishlist (Album: {album_name})"
            )
            with runtime.tasks_lock:
                runtime.download_batches[album_batch_id] = make_wishlist_batch_row(
                    playlist_id=playlist_id,
                    playlist_name=batch_name,
                    track_count=len(group.tracks),
                    max_concurrent=runtime.get_batch_max_concurrent(),
                    profile_id=owner_profile_id,
                    phase='queued',
                    run_id=run_id,
                    is_album=True,
                    album_context=group.album_context,
                    artist_context=group.artist_context,
                    extra_fields=extra_fields,
                    tracks=group.tracks,
                )
            if auto_initiated:
                logger.info(
                    f"[Auto-Wishlist] Album sub-batch {album_idx + 1}/{len(album_groups)}: "
                    f"'{album_name}' by '{group.artist_context.get('name')}' "
                    f"({len(group.tracks)} tracks) → {album_batch_id} "
                    f"[run {run_id[:8]}] [profile {owner_profile_id}]"
                )
            else:
                logger.info(
                    f"[Manual-Wishlist] Album sub-batch {album_idx + 1}/{len(album_groups)}: "
                    f"'{album_name}' ({len(group.tracks)} tracks) → {album_batch_id} "
                    f"[profile {owner_profile_id}]"
                )
            submitted.append(album_batch_id)
            album_batch_total += 1
            # Album bundles block their worker for the whole search+download →
            # dedicated pool (falls back to the shared pool when unset). serialize=True
            # makes the worker actually HOLD its pool slot until the album drains, so
            # only a few albums are in flight at once instead of every album flooding
            # the shared download pool with 'searching' tracks (#740 / Sokhi).
            # it waits for one of the album pool's workers, maybe for hours:
            # its tracks wait packed, not as dicts (#2242)
            album_executor.submit(
                runtime.run_full_missing_tracks_process,
                album_batch_id, playlist_id, pack_tracks(group.tracks), True,
            )

        residual_tracks = grouping.residual_tracks if grouping is not None else owner_tracks
        residual_count = len(residual_tracks) if residual_tracks else 0
        if residual_tracks:
            # #1548: group residual tracks by their source playlist so a
            # playlist sync's missing tracks download as a playlist-named
            # batch (firing batch_complete for the scanner) instead of
            # vanishing into the generic residual bucket.
            playlist_groups: dict[str, list] = {}
            generic_residual: list = []
            for track in residual_tracks:
                playlist_name = None
                if track.get('source_type') == 'playlist':
                    source_info = track.get('source_info') or {}
                    if isinstance(source_info, dict):
                        playlist_name = source_info.get('playlist_name')
                if playlist_name:
                    playlist_groups.setdefault(playlist_name, []).append(track)
                else:
                    generic_residual.append(track)

            # Playlist-named batches first, then the generic residual.
            batch_groups: list[tuple[str, list]] = [
                (name, tracks) for name, tracks in playlist_groups.items()
            ]
            if generic_residual:
                generic_name = (
                    f"Wishlist (Auto - {cycle.capitalize()})" if auto_initiated
                    else "Wishlist (Residual)"
                )
                batch_groups.append((generic_name, generic_residual))

            for batch_name, batch_tracks in batch_groups:
                batch_id = _alloc_id()
                batch_count = len(batch_tracks)
                is_playlist_batch = batch_name not in (
                    f"Wishlist (Auto - {cycle.capitalize()})",
                    "Wishlist (Residual)",
                )
                batch_extra = dict(extra_fields or {})
                if is_playlist_batch:
                    source_playlist_id = None
                    for _tr in batch_tracks:
                        _si = _tr.get('source_info') or {}
                        # skip the 'wishlist' sentinel, or an early track's
                        # would hide a later track's real ref
                        if isinstance(_si, dict):
                            _cleaned_ref = _clean_requeue_playlist_ref(
                                _si.get('playlist_id'))
                            if _cleaned_ref is not None:
                                source_playlist_id = _cleaned_ref
                                break
                    mirrored_playlist_id = None
                    try:
                        _music_db = getattr(runtime, 'get_music_database', None)
                        if callable(_music_db):
                            _mdb = _music_db()
                            _resolved = _mdb.resolve_mirrored_playlist_assignment(
                                playlist_ref=source_playlist_id,
                                playlist_name=batch_name,
                                profile_id=owner_profile_id,
                            )
                            if _resolved and _resolved.get('id'):
                                mirrored_playlist_id = _resolved['id']
                    except Exception as res_err:
                        logger.debug("Could not resolve mirrored playlist for wishlist batch: %s", res_err)
                    batch_extra.update({
                        'is_playlist_batch': True,
                        'source_playlist_name': batch_name,
                        'source_playlist_id': source_playlist_id,
                        'mirrored_playlist_id': mirrored_playlist_id,
                    })

                with runtime.tasks_lock:
                    runtime.download_batches[batch_id] = make_wishlist_batch_row(
                        playlist_id=playlist_id,
                        playlist_name=batch_name,
                        track_count=batch_count,
                        max_concurrent=runtime.get_batch_max_concurrent(),
                        profile_id=owner_profile_id,
                        phase='queued',
                        run_id=run_id,
                        extra_fields=batch_extra,
                        tracks=batch_tracks,
                    )
                submitted.append(batch_id)
                residual_total += batch_count
                runtime.missing_download_executor.submit(
                    runtime.run_full_missing_tracks_process,
                    batch_id, playlist_id, pack_tracks(batch_tracks),
                )
                # #1548: playlist-named batches get their own log; the generic
                # residual keeps the old message so existing tests pass.
                if auto_initiated:
                    if is_playlist_batch:
                        logger.info(
                            f"Starting wishlist playlist batch {batch_id} '{batch_name}' "
                            f"with {batch_count} tracks [run {run_id[:8]}] [profile {owner_profile_id}]"
                        )
                    else:
                        logger.info(
                            f"Starting wishlist residual batch {batch_id} with {batch_count} tracks "
                            f"({'singles' if cycle == 'singles' else 'unbucketed albums'}) "
                            f"[run {run_id[:8]}] [profile {owner_profile_id}]"
                        )
                else:
                    if is_playlist_batch:
                        logger.info(
                            f"[Manual-Wishlist] Playlist batch {batch_id} '{batch_name}' "
                            f"with {batch_count} tracks [profile {owner_profile_id}]"
                        )
                    else:
                        logger.info(
                            f"[Manual-Wishlist] Residual per-track batch {batch_id} "
                            f"with {batch_count} tracks [profile {owner_profile_id}]"
                        )
            # Skip the old single-residual-batch block below.
            continue

    return {
        'submitted': submitted,
        'album_batches': album_batch_total,
        'residual_count': residual_total,
    }


def start_direct_track_download_batch(
    runtime: "WishlistManualDownloadRuntime",
    tracks: list[Dict[str, Any]],
) -> tuple[Dict[str, Any], int]:
    """Dispatch transient track payloads through the shared download pipeline.

    Unlike ``start_manual_wishlist_download_batch`` this entry point never
    reads from or writes to the Wishlist. It exists for an explicit scoped
    Automatic Search, where the click is a one-shot acquisition intent rather
    than a request to monitor the track persistently.
    """
    try:
        if not tracks:
            return {"success": False, "error": "No tracks supplied"}, 400

        batch_id = str(uuid.uuid4())
        with runtime.tasks_lock:
            runtime.download_batches[batch_id] = make_wishlist_batch_row(
                playlist_id="library_v2_search",
                playlist_name="Library Automatic Search",
                track_count=0,
                max_concurrent=runtime.get_batch_max_concurrent(),
                profile_id=runtime.profile_id,
                phase='analysis',
                extra_fields={
                    'requeue_failed_to_wishlist': False,
                    'transient_search': True,
                },
            )

        runtime.missing_download_executor.submit(
            _prepare_and_run_direct_track_batch,
            runtime,
            batch_id,
            list(tracks),
        )
        return {"success": True, "batch_id": batch_id}, 200
    except Exception as exc:
        runtime.logger.error(f"Error starting direct track download process: {exc}")
        return {"success": False, "error": str(exc)}, 500


def _prepare_and_run_direct_track_batch(
    runtime: "WishlistManualDownloadRuntime",
    batch_id: str,
    tracks: list[Dict[str, Any]],
) -> None:
    """Background hand-off for a Wishlist-free scoped Automatic Search."""
    try:
        direct_tracks, duplicates = sanitize_and_dedupe_wishlist_tracks(tracks)
        if duplicates:
            runtime.logger.info(
                f"[Library Search] Removed {duplicates} duplicate transient payload(s)"
            )
        for index, track in enumerate(direct_tracks):
            track['_original_index'] = index

        if not direct_tracks:
            with runtime.tasks_lock:
                batch = runtime.download_batches.get(batch_id)
                if batch is not None:
                    batch['phase'] = 'complete'
                    batch['error'] = 'No tracks to search'
            return

        runtime.add_activity_item(
            "", "Automatic Search Started", f"{len(direct_tracks)} track(s)", "Now"
        )
        # Bundle multi-track selections from the same album into a single
        # album download while dropping 1-track / single clicks into the
        # per-track residual batch (mirrors start_manual_wishlist_download_batch).
        _run_wishlist_cycle(
            runtime,
            playlist_id='library_v2_search',
            cycle='albums',
            tracks=direct_tracks,
            run_id=str(uuid.uuid4()),
            auto_initiated=False,
            first_batch_id=batch_id,
            batch_extra_fields={
                'requeue_failed_to_wishlist': False,
                'transient_search': True,
            },
        )
    except Exception as exc:
        runtime.logger.error(f"Error preparing direct track batch {batch_id}: {exc}")
        with runtime.tasks_lock:
            batch = runtime.download_batches.get(batch_id)
            if batch is not None:
                batch['phase'] = 'error'
                batch['error'] = str(exc)


def add_cancelled_tracks_to_failed_tracks(
    batch: Dict[str, Any],
    download_tasks: Dict[str, Dict[str, Any]],
    permanently_failed_tracks: list[Dict[str, Any]],
    *,
    logger=logger,
) -> int:
    """Promote cancelled-but-missing tasks into the failed-track list.

    Every cancelled track is promoted — no cap. An earlier max_process=100
    slice silently dropped cancelled tracks past the first 100 queue
    entries, so they missed the M11 attempt stamp: a track cancelled in a
    big batch never escalated retry backoff and burned a fresh search every
    cycle. The per-track work here is cheap dict-building; the expensive
    wishlist re-add downstream is already capped (M11) with universal
    stamping.
    """
    cancelled_tracks = batch.get('cancelled_tracks', set())
    if not cancelled_tracks:
        return 0

    processed_count = 0
    for task_id in batch.get('queue', []):
        if task_id not in download_tasks:
            continue
        task = download_tasks[task_id]
        track_index = task.get('track_index', 0)
        if track_index not in cancelled_tracks:
            continue

        if task.get('status', 'unknown') == 'completed':
            continue

        original_track_info = task.get('track_info', {})
        cancelled_track_info = build_failed_track_wishlist_context(
            original_track_info,
            track_index=track_index,
            retry_count=0,
            failure_reason='Download cancelled',
            candidates=task.get('cached_candidates', []),
        )

        if any(t.get('table_index') == track_index for t in permanently_failed_tracks):
            continue

        permanently_failed_tracks.append(cancelled_track_info)
        processed_count += 1
        logger.error(
            f"[Wishlist Processing] Added cancelled missing track {cancelled_track_info['track_name']} to failed list for wishlist"
        )

    return processed_count


def record_failed_attempt(wishlist_service, track_data, failure_reason, profile_id,
                          *, logger=logger) -> bool:
    """Stamp one failed cycle attempt on the track's wishlist row
    (retry_count + 1, last_attempted = now).

    Runs for fresh adds AND duplicate-skips — the duplicate-skip IS the
    repeat-failure signal (javiavid: retry_count stayed 0 forever because the
    only increment path, mark_track_download_result, had no callers; that also
    left the 3.1.1 failing badge/filter dead on the music side). Best-effort:
    a stamp failure never disturbs wishlist processing.

    Wing It stubs used to be skipped here because they could never be on the
    wishlist to stamp. With wishlist.wing_it_guesses they can, and a stub that is
    NOT stamped keeps retry_count at 0 forever — which means retry_backoff never
    escalates it and every cycle burns a fresh search on a track that has failed
    for months, the exact waste that module exists to stop. Stamping is now
    unconditional; a stub that isn't on the wishlist simply updates no row."""
    sp_id = track_data.get('id') if isinstance(track_data, dict) else None
    if not sp_id:
        return False
    try:
        return bool(wishlist_service.mark_track_download_result(
            str(sp_id), False, error_message=str(failure_reason or '') or None,
            profile_id=profile_id))
    except Exception as e:
        logger.debug("wishlist attempt stamp failed for %s: %s", sp_id, e)
        return False


def bundle_failure_counts_as_attempt(reason: str) -> bool:
    """Whether a terminal album-bundle failure says anything about the release.

    A Prowlarr search that did not complete (an indexer down and held back by
    Prowlarr, a timeout, a 5xx) never looked at a release, so counting it
    would push every wishlist track of the batch into the retry backoff for
    something that is not theirs. Those tracks are simply tried again on the
    next cycle, when the search can run.
    """
    from core.prowlarr_client import SEARCH_FAILED_PREFIX
    return not str(reason or '').startswith(SEARCH_FAILED_PREFIX)


def record_failed_attempts_for_tracks(wishlist_service, tracks, failure_reason, profile_id,
                                      *, logger=logger) -> int:
    """Stamp one failed attempt on every track of a batch that failed as a whole.

    A terminal album-bundle failure (e.g. a Usenet release SABnzbd aborts)
    ends the batch before any per-track task exists, so
    ``add_failed_tracks_to_wishlist`` never sees these tracks and never calls
    ``record_failed_attempt``. They keep ``retry_count = 0`` and
    ``last_attempted = NULL``, which the retry backoff reads as "never tried":
    the same dead release is fetched again on every wishlist cycle.

    Tracks that are not on the wishlist update no row, so this is safe for
    any batch. Best-effort, returns the number of tracks it stamped.
    """
    stamped = 0
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        sp_id = track.get('id') or track.get('spotify_track_id')
        if not sp_id:
            continue
        try:
            if record_failed_attempt(
                    wishlist_service, {**track, 'id': sp_id}, failure_reason, profile_id):
                stamped += 1
        except Exception:
            logger.debug("attempt stamp failed for %s", sp_id, exc_info=True)
    return stamped


def recover_uncaptured_failed_tracks(
    batch: Dict[str, Any],
    download_tasks: Dict[str, Dict[str, Any]],
    permanently_failed_tracks: list[Dict[str, Any]],
    *,
    logger=logger,
) -> int:
    """Recover tasks force-marked failed/not_found so wishlist processing does not skip them."""
    recovered_count = 0
    for task_id in batch.get('queue', []):
        if task_id not in download_tasks:
            continue
        task = download_tasks[task_id]
        if task.get('status') not in ('failed', 'not_found'):
            continue

        track_index = task.get('track_index', 0)
        if any(t.get('table_index') == track_index for t in permanently_failed_tracks):
            continue

        original_track_info = task.get('track_info', {})
        recovered_track_info = build_failed_track_wishlist_context(
            original_track_info,
            track_index=track_index,
            retry_count=task.get('retry_count', 0),
            failure_reason=task.get('error_message', 'Download failed'),
            candidates=task.get('cached_candidates', []),
        )
        recovered_track_info['upgrade_settled'] = bool(task.get('upgrade_settled'))
        permanently_failed_tracks.append(recovered_track_info)
        recovered_count += 1
        logger.error(
            f"[Wishlist Processing] Recovered uncaptured failed track for wishlist: {recovered_track_info['track_name']}"
        )

    return recovered_count


def resolve_wishlist_source_type_for_batch(batch: Dict[str, Any]) -> str:
    """Pick the wishlist ``source_type`` for failed tracks coming out of a
    download batch.

    Album-context batches must produce ``'album'`` provenance — the legacy
    hardcoded ``'playlist'`` mislabels every album-batch failure, breaks
    the wishlist UI's source filter, and makes ``by_source_type`` stats
    look like all wishlist work came from playlists.
    """
    return 'album' if batch.get('is_album_download') else 'playlist'


def build_wishlist_source_context(batch: Dict[str, Any], current_time: datetime | None = None) -> Dict[str, Any]:
    """Build the source_context payload used when adding failed tracks back to the wishlist."""
    current_time = current_time or datetime.now()
    playlist_id = batch.get('source_playlist_ref') or batch.get('playlist_id')
    context = {
        'playlist_name': batch.get('playlist_name', 'Unknown Playlist'),
        'playlist_id': playlist_id,
        'added_from': 'webui_modal',
        'timestamp': current_time.isoformat(),
    }
    if batch.get('mirrored_playlist_id') is not None:
        context['mirrored_playlist_id'] = batch.get('mirrored_playlist_id')
    if batch.get('organize_by_playlist'):
        context['organize_by_playlist'] = True
    # tracks that keep the batch pair are album downloads, and
    # derive_download_origin reads is_album_download when they finish. a
    # track whose own playlist wins drops these again (the resolver below)
    if batch.get('is_album_download'):
        context['is_album_download'] = True
        from core.wishlist.library_match import asks_for_its_edition
        if asks_for_its_edition(batch):
            context['this_edition'] = True
        album_ctx = batch.get('album_context')
        if isinstance(album_ctx, dict):
            context['album_context'] = album_ctx
        artist_ctx = batch.get('artist_context')
        if isinstance(artist_ctx, dict):
            context['artist_context'] = artist_ctx
    return context


# refs the wishlist stamps on its own batches. never a real playlist
_WISHLIST_SENTINEL_REFS = frozenset({'wishlist', 'wishlist_manual'})
# names that aren't a playlist: the bare label and the builder's default.
# the generated batch labels all start 'Wishlist (' and are checked below
_WISHLIST_PLACEHOLDER_NAMES = frozenset({'wishlist', 'unknown playlist'})


def _clean_requeue_playlist_ref(value: Any) -> Optional[Any]:
    """a stored playlist ref, or None when it's nothing real. a positive int
    stays an int: registration reads an int as a mirrored playlist id and a
    digit string as an upstream one"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        if value <= 0:
            return None
        return value
    if not isinstance(value, str):
        return None
    ref = value.strip()
    if not ref or ref.casefold() in _WISHLIST_SENTINEL_REFS:
        return None
    return ref


# batch playlist_ids that name no playlist: made-up ids for hand-picked
# songs and albums (the lists come from origin.py and history.py so they
# can't drift), plus the redownload, label, resync, itunes link and wing it
# ids, and the fixed ones below
_SYNTHETIC_BATCH_PLAYLIST_ID_PREFIXES = HAND_PICKED_ID_PREFIXES + ALBUM_PREFIXES + (
    'redownload_', 'lbl_album_', 'resync_', 'ituneslink_', 'wing_it_',
)
_SYNTHETIC_BATCH_PLAYLIST_IDS = frozenset({'playback_queue', 'legacy_modal', 'library_v2_search'})


def _clean_direct_playlist_batch_ref(value: Any) -> Optional[Any]:
    """a direct playlist download's batch playlist_id, or None. that batch
    only stamps its real id there, so it counts, the made-up ids don't"""
    ref = _clean_requeue_playlist_ref(value)
    if ref is None:
        return None
    text = str(ref)
    if text in _SYNTHETIC_BATCH_PLAYLIST_IDS or text.startswith(
            _SYNTHETIC_BATCH_PLAYLIST_ID_PREFIXES):
        return None
    return ref


def _is_generated_batch_label(name: Any) -> bool:
    """a placeholder or a label the wishlist made up ('Wishlist (Album: X)',
    'Wishlist (Auto - ...)', 'Wishlist (Residual)'). a real playlist that
    just starts 'Wishlist (' isn't one"""
    if not isinstance(name, str):
        return True
    folded = name.strip().casefold()
    if not folded or folded in _WISHLIST_PLACEHOLDER_NAMES:
        return True
    return is_wishlist_batch_label(folded)


def _batch_own_playlist_name(batch: Dict[str, Any]) -> Optional[str]:
    """a residual playlist batch's own name, or None. dispatch grouped the
    batch by it, so it's the tracks' real playlist even when it reads like a
    label ('Wishlist (2024)'). bare placeholders and the generated labels
    still don't count"""
    if not batch.get('is_playlist_batch'):
        return None
    name = batch.get('source_playlist_name')
    if not isinstance(name, str):
        return None
    name = name.strip()
    if not name or _is_generated_batch_label(name):
        return None
    return name


def _clean_requeue_playlist_name(value: Any) -> Optional[str]:
    """a track's stored playlist name, or None when it's a placeholder or a
    wishlist label. a playlist really named 'Wishlist ...' loses its name
    here but keeps its ref, and registration goes by the ref"""
    if not isinstance(value, str):
        return None
    name = value.strip()
    folded = name.casefold()
    if not folded or folded in _WISHLIST_PLACEHOLDER_NAMES:
        return None
    if folded.startswith('wishlist ('):
        return None
    return name


def resolve_failed_track_requeue_provenance(
    batch: Dict[str, Any],
    track_data: Any,
    current_time: datetime | None = None,
    *,
    batch_context: Optional[Dict[str, Any]] = None,
) -> tuple[str, Dict[str, Any]]:
    """the (source_type, source_context) one failed track goes back on the
    wishlist with.

    the batch pair describes the batch, not the track. a playlist song that
    failed inside a wishlist album batch went back as 'Wishlist (Album: X)'
    with playlist_id 'wishlist', the re-add overwrote its row, and when it
    finally downloaded nothing knew which playlist to re-sync (#1981). so a
    track that carries its own playlist keeps it, and drops the batch's
    album flags (derive_download_origin would read it as hand-picked).

    a batch that already resolved a playlist of its own (a real ref, or a
    name with a mirrored id) wins over the track's older one. either way a
    key with nothing real in it is removed, never left holding the sentinel,
    because grouping and registration read the pair together.

    batch_context: the batch pair built once for every track of a batch.
    """
    source_type = resolve_wishlist_source_type_for_batch(batch)
    if batch_context is not None:
        context = dict(batch_context)
    else:
        context = build_wishlist_source_context(batch, current_time=current_time)
    # the wishlist's own batch forces nothing: a wish that named its edition
    # keeps saying so when it fails again (#2974)
    from core.wishlist.library_match import names_its_edition
    if isinstance(track_data, dict) and names_its_edition(track_data):
        context['this_edition'] = True
    # names are stored stripped, the next cycle groups by the exact text
    if isinstance(context.get('playlist_name'), str):
        context['playlist_name'] = context['playlist_name'].strip()

    # does the batch have a playlist of its own? a real ref on either source
    # field, or a direct download's real playlist_id. an album batch's
    # playlist_id never counts, album flows stamp ids no list can cover
    batch_ref = (
        _clean_requeue_playlist_ref(batch.get('source_playlist_id'))
        or _clean_requeue_playlist_ref(batch.get('source_playlist_ref'))
        or (None if batch.get('is_album_download')
            else _clean_direct_playlist_batch_ref(batch.get('playlist_id')))
    )
    if batch_ref is not None:
        # the builder doesn't read source_playlist_id, so its ref can be the
        # sentinel. use the batch's real one then
        if batch.get('is_album_download') or \
                _clean_direct_playlist_batch_ref(context.get('playlist_id')) is None:
            context['playlist_id'] = batch_ref
        # a real ref beside a generated label is the other bad pairing. a
        # real name stands, it came with the ref
        context_name = context.get('playlist_name')
        if context_name is None or (
                _clean_requeue_playlist_name(context_name) is None
                and _is_generated_batch_label(context_name)):
            context.pop('playlist_name', None)
        return source_type, context
    if batch.get('is_playlist_batch') and (
        _clean_requeue_playlist_name(batch.get('source_playlist_name')) is not None
        or _clean_requeue_playlist_name(batch.get('playlist_name')) is not None
        or _batch_own_playlist_name(batch) is not None
    ) and batch.get('mirrored_playlist_id') is not None:
        # resolved by name at dispatch, with a mirrored id behind it. drop a
        # dead ref, keep a real name
        if _clean_direct_playlist_batch_ref(context.get('playlist_id')) is None:
            context.pop('playlist_id', None)
        if _clean_requeue_playlist_name(context.get('playlist_name')) is None:
            own_name = _batch_own_playlist_name(batch)
            if own_name is not None:
                context['playlist_name'] = own_name
            else:
                context.pop('playlist_name', None)
        return source_type, context

    if not isinstance(track_data, dict) or track_data.get('source_type') != 'playlist':
        return source_type, context

    source_info = track_data.get('source_info')
    if isinstance(source_info, str):
        try:
            source_info = json.loads(source_info)
        except (ValueError, TypeError, RecursionError):
            source_info = {}
    if not isinstance(source_info, dict):
        return source_type, context

    playlist_id = _clean_requeue_playlist_ref(source_info.get('playlist_id'))
    playlist_name = _clean_requeue_playlist_name(source_info.get('playlist_name'))
    if playlist_id is None and playlist_name is None:
        return source_type, context

    if playlist_name is not None:
        context['playlist_name'] = playlist_name
    else:
        context.pop('playlist_name', None)
    if playlist_id is not None:
        context['playlist_id'] = playlist_id
    else:
        context.pop('playlist_id', None)
    # the batch's mirrored id and album flags belong to the batch, not this
    # track. registration finds the track's playlist by its ref or name
    context.pop('mirrored_playlist_id', None)
    context.pop('is_album_download', None)
    context.pop('this_edition', None)
    context.pop('album_context', None)
    context.pop('artist_context', None)
    return 'playlist', context


def _wishlist_run_has_siblings_still_active(
    download_batches: Dict[str, Dict[str, Any]],
    run_id: str,
    completing_batch_id: str,
) -> bool:
    """Return True if any sibling batch sharing ``run_id`` is still
    pre-terminal.

    Used by ``finalize_auto_wishlist_completion`` to gate the run-
    level cycle toggle. The caller already holds ``tasks_lock``.

    The completing batch may or may not have its phase flipped to
    'complete' yet by the time we land here; either way we skip it
    in the sibling scan since we're handling its completion now."""
    terminal_phases = {'complete', 'error', 'cancelled'}
    for sibling_id, sibling in download_batches.items():
        if sibling_id == completing_batch_id:
            continue
        if not isinstance(sibling, dict):
            continue
        if sibling.get('wishlist_run_id') != run_id:
            continue
        if sibling.get('phase') in terminal_phases:
            continue
        return True
    return False


def finalize_auto_wishlist_completion(
    batch_id: str,
    completion_summary: Dict[str, Any],
    *,
    download_batches: Dict[str, Dict[str, Any]],
    tasks_lock,
    reset_processing_state: Callable[[], None],
    add_activity_item: Callable[[Any, Any, Any, Any], Any],
    automation_engine,
    db_factory: Callable[[], Any],
    logger=logger,
) -> Dict[str, Any]:
    """Finalize auto wishlist processing after a batch finishes.

    For wishlist runs that split into multiple sub-batches (Phase
    1c.2.1: per-album bundle dispatch), the cycle toggle + state
    reset only fire when the LAST sibling sub-batch of the same
    ``wishlist_run_id`` completes. Earlier completions just record
    their per-batch summary and return without toggling.

    Back-compat: legacy single-batch runs (no ``wishlist_run_id``
    field on the batch) keep the original toggle-immediately
    behavior — the gate treats a missing run_id as "lone batch"."""
    tracks_added = completion_summary.get('tracks_added', 0)
    total_failed = completion_summary.get('total_failed', 0)
    # INFO, not ERROR: this is the normal end of every sub-batch, and "0 added
    # to wishlist" is the healthy case (nothing failed, so nothing to re-queue).
    # At ERROR it fired several times per cycle and made a working wishlist run
    # read as a string of failures.
    logger.info(
        f"[Auto-Wishlist] Background processing complete: {tracks_added} added to wishlist, {total_failed} failed"
    )

    if tracks_added > 0:
        add_activity_item("", "Wishlist Updated", f"{tracks_added} failed tracks added to wishlist", "Now")

    # Run-level gate: if siblings of the same wishlist run are still
    # active, defer cycle toggle + state reset until they finish.
    with tasks_lock:
        run_id = ''
        toggle_cycle = True
        run_owners = set()
        if batch_id in download_batches:
            completing_batch = download_batches[batch_id]
            run_id = completing_batch.get('wishlist_run_id') or ''
            toggle_cycle = completing_batch.get('toggle_wishlist_cycle', True) is not False
            # whose wishlists this run worked through: each sibling batch is
            # one profile's
            run_owners.add(completing_batch.get('profile_id'))
            if run_id:
                run_owners.update(b.get('profile_id') for b in download_batches.values()
                                  if isinstance(b, dict) and b.get('wishlist_run_id') == run_id)
        siblings_active = bool(run_id) and _wishlist_run_has_siblings_still_active(
            download_batches, run_id, batch_id,
        )
    if siblings_active:
        logger.info(
            f"[Auto-Wishlist] Sub-batch {batch_id[:8]} done; waiting on sibling sub-batches "
            f"of run {run_id[:8]} before toggling cycle"
        )
        return completion_summary

    if toggle_cycle:
        try:
            with tasks_lock:
                if batch_id in download_batches:
                    current_cycle = download_batches[batch_id].get('current_cycle', 'albums')
                else:
                    current_cycle = 'albums'

            next_cycle = 'singles' if current_cycle == 'albums' else 'albums'

            db = db_factory()
            with db._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                        INSERT OR REPLACE INTO metadata (key, value, updated_at)
                        VALUES ('wishlist_cycle', ?, CURRENT_TIMESTAMP)
                    """,
                    (next_cycle,),
                )
                conn.commit()

            logger.info(f"[Auto-Wishlist] Cycle toggled after completion: {current_cycle} → {next_cycle}")
        except Exception as cycle_error:
            logger.error(f"[Auto-Wishlist] Error toggling cycle: {cycle_error}")
    else:
        logger.info('[Auto-Wishlist] Scoped run complete; global cycle left unchanged')

    reset_processing_state()

    try:
        if automation_engine:
            from core.automation.owners import owned
            automation_engine.emit('wishlist_processing_completed', owned({
                'tracks_processed': str(total_failed),
                'tracks_found': str(tracks_added),
                'tracks_failed': str(total_failed - tracks_added),
            }, run_owners))
    except Exception as e:
        logger.debug("emit wishlist_processing_completed failed: %s", e)

    return completion_summary


def remove_tracks_already_in_library(
    wishlist_service,
    profiles_database,
    music_database,
    active_server: str,
    *,
    logger=logger,
    skip_track_fn: Callable[[dict[str, Any]], bool] | None = None,
    log_prefix: str = "[Auto-Wishlist]",
    incremental: bool = False,
    time_budget_s: float | None = None,
    max_rows: int | None = None,
    recheck_after_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
    progress: dict | None = None,
) -> int:
    """Remove wishlist entries that are already present in the library.

    Every row it checks and keeps is stamped ``owned_checked_at`` (#2221).
    ``incremental`` checks only rows never checked or last checked more than
    ``recheck_after_s`` ago, never-checked first, then oldest. ``max_rows`` and
    ``time_budget_s`` stop it early; what it did not reach is next cycle's,
    and a wishlist batch checks its own unchecked tracks before downloading
    them (``check_batch_tracks_owned``), so stopping early never sends an
    owned track to download. Without them it checks every row, as before.
    ``progress``, when given, is filled with ``checked``, ``due`` and ``total``.
    """
    from core.library import manual_library_match as _mlm

    started = clock()
    all_profiles = profiles_database.get_all_profiles()
    # Carry (profile_id, track) so the match check can be profile-scoped.
    cleanup_tracks: list[tuple[int, dict]] = []
    for profile in all_profiles:
        pid = profile["id"]
        for t in _rows_for_sweep(wishlist_service, pid):
            cleanup_tracks.append((pid, t))
    total_rows = len(cleanup_tracks)

    if incremental:
        cleanup_tracks = _rows_due_for_owned_check(
            music_database, cleanup_tracks,
            recheck_after_s if recheck_after_s is not None else owned_sweep_limits()[2])

    from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope

    # #2060: a wish for a BETTER copy is about a track that has its file.
    # Owning it is the premise, not a reason to drop the wish: this sweep took
    # every upgrade out again before it was tried, so none ever happened.
    upgrade_wishes = _live_upgrade_wishes(music_database, cleanup_tracks, logger)

    # one read of each profile's manual matches for the whole sweep, instead
    # of up to ~45 lookups per row that nearly always find nothing (#2221)
    match_indexes: dict = {}

    cleanup_removed = 0
    checked = 0
    kept_ids: list = []
    stopped_early = False
    for profile_id, track in cleanup_tracks:
        if max_rows is not None and checked >= max_rows:
            stopped_early = True
            break
        if time_budget_s is not None and clock() - started >= time_budget_s:
            stopped_early = True
            break
        if skip_track_fn and skip_track_fn(track):
            continue
        if id(track) in upgrade_wishes:
            continue
        if profile_id not in match_indexes:
            match_indexes[profile_id] = _mlm.ManualMatchIndex.load(music_database, profile_id)
        # this runs as a background job, so "already in the library" has to be
        # asked through the wishlist owner's library, not the job's (#1199): an
        # own-library profile's wishlist entry is not cleared by the admin
        # owning the track
        _scope_token = set_library_scope(library_scope_for_profile(profile_id))
        try:
            outcome = _check_one_owned(
                wishlist_service, music_database, _mlm, profile_id, track, active_server,
                logger=logger, log_prefix=log_prefix, match_index=match_indexes[profile_id])
        finally:
            reset_library_scope(_scope_token)
        checked += 1
        if outcome == 'removed':
            cleanup_removed += 1
        elif outcome == 'kept' and track.get('wishlist_id') is not None:
            kept_ids.append(track['wishlist_id'])

    _stamp_owned_checked(music_database, kept_ids, logger)
    if progress is not None:
        progress.update({'checked': checked, 'due': len(cleanup_tracks), 'total': total_rows,
                         'stopped_early': stopped_early})
    if incremental or stopped_early:
        left = len(cleanup_tracks) - checked
        logger.info(
            f"{log_prefix} Library sweep checked {checked} of {total_rows} wishlist row(s) "
            f"in {clock() - started:.1f}s"
            + (f", {left} left for later cycles (each batch checks its own tracks before downloading)"
               if stopped_early and left > 0 else ""))
    return cleanup_removed


_DEFAULT_OWNED_SWEEP_SECONDS = 60.0
_DEFAULT_OWNED_SWEEP_MAX_ROWS = 5000
_DEFAULT_OWNED_RECHECK_HOURS = 24.0
# a batch's own owned checks stop after this long: the rest stay in the
# wishlist for the next cycles, and the batch downloads what it checked
_DEFAULT_BATCH_OWNED_CHECK_SECONDS = 300.0
# kept rows are stamped in groups this size as the batch goes, so a restart
# keeps what was checked
_OWNED_STAMP_EVERY = 50


def owned_sweep_limits() -> tuple[float, int, float]:
    """``(time budget s, max rows, recheck after s)`` for the cycle-start
    library sweep (#2221). config: ``wishlist.owned_sweep_seconds``,
    ``wishlist.owned_sweep_max_rows``, ``wishlist.owned_recheck_hours``."""
    def _num(key, default, cast):
        try:
            from core.settings import config_manager
            value = cast(config_manager.get(key, default))
            return value if value > 0 else default
        except Exception:  # noqa: BLE001 - garbage config falls back to the default
            return default
    return (_num('wishlist.owned_sweep_seconds', _DEFAULT_OWNED_SWEEP_SECONDS, float),
            _num('wishlist.owned_sweep_max_rows', _DEFAULT_OWNED_SWEEP_MAX_ROWS, int),
            _num('wishlist.owned_recheck_hours', _DEFAULT_OWNED_RECHECK_HOURS, float) * 3600.0)


_DEFAULT_MAX_TRACKS_PER_CYCLE = 300


def max_tracks_per_cycle() -> int:
    """how many tracks one automatic wishlist cycle takes
    (``wishlist.max_tracks_per_cycle``, 0 = no cap)"""
    try:
        from core.settings import config_manager
        value = int(config_manager.get('wishlist.max_tracks_per_cycle',
                                       _DEFAULT_MAX_TRACKS_PER_CYCLE))
        return max(0, value)
    except Exception:  # noqa: BLE001 - garbage config falls back to the default
        return _DEFAULT_MAX_TRACKS_PER_CYCLE


# how many turns in a row a category holding nothing but retries gives up to
# the other one, which still has never-tried tracks; on the next turn it plays
RETRY_ONLY_TURNS_DEFERRED = 3
_deferred_turns: Dict[str, int] = {}


def _never_tried(track) -> bool:
    try:
        return int(track.get('retry_count') or 0) == 0
    except (TypeError, ValueError, AttributeError):
        return False


def pick_wishlist_turn(stored_cycle: str, due_tracks: list, *,
                       deferred: Optional[Dict[str, int]] = None,
                       limit: int = RETRY_ONLY_TURNS_DEFERRED,
                       category_filter=filter_wishlist_tracks_by_category) -> str:
    """the category an automatic cycle plays: the stored turn, unless every
    due track in it has failed before while the other category still holds
    never-tried ones; then the other category plays instead, at most
    ``limit`` turns in a row, so the retries still come round.

    the turns alternate albums/singles whatever is in them: with thousands
    of never-tried album tracks queued and only failed singles left, every
    singles turn was a batch of retries that took 2-4 hours to fail again
    while the albums waited (dec 16: 3 hours, 3 downloads)."""
    if stored_cycle not in ('albums', 'singles'):
        return stored_cycle
    deferred = _deferred_turns if deferred is None else deferred
    other = 'singles' if stored_cycle == 'albums' else 'albums'
    this_tracks, _ = category_filter(due_tracks, stored_cycle)
    if this_tracks and not any(_never_tried(t) for t in this_tracks):
        other_tracks, _ = category_filter(due_tracks, other)
        if any(_never_tried(t) for t in other_tracks) and deferred.get(stored_cycle, 0) < limit:
            deferred[stored_cycle] = deferred.get(stored_cycle, 0) + 1
            return other
    deferred[stored_cycle] = 0
    return stored_cycle


def turn_candidates(tracks: list, automation_id, release_filter=None) -> list:
    """the tracks a scheduled run would really search: the release types it
    skips (#2685) are left out, or a category of never-tried compilations the
    run skips anyway took the turn from the retries and played nothing"""
    if automation_id is None:
        return tracks
    try:
        from core.settings import config_manager as _cfg
        from core.wishlist import release_filter as _rf
        kept, _ = _rf.split(tracks, _rf.rules_for(_cfg, release_filter))
        return kept
    except Exception as exc:  # noqa: BLE001 - the turn rule just sees every track
        logger.debug("release filter for the wishlist turn skipped: %s", exc)
        return tracks


_held_retry_turns: Dict[str, int] = {}


# retries one scheduled turn plays next to never-tried tracks, its own or the
# ones the other category has waiting for it to end
RETRIES_PER_CONTESTED_TURN = 20


def hold_retries_behind_fresh(category: str, tracks: list, *,
                              held: Optional[Dict[str, int]] = None,
                              limit: int = RETRY_ONLY_TURNS_DEFERRED,
                              cap: int = RETRIES_PER_CONTESTED_TURN) -> list:
    """the tracks a scheduled turn plays: when it mixes never-tried tracks
    with retries, the never-tried ones plus the ``cap`` least-tried retries,
    at most ``limit`` turns in a row; the next turn plays everything.

    pick_wishlist_turn only skips a turn made of nothing but retries: one
    new single among a hundred failed ones made the turn play all of them,
    two to three hours of retries for the sake of one new track. with no
    retries at all the turn was one track long and the next half hour idle,
    over a thousand retries waiting."""
    held = _held_retry_turns if held is None else held
    fresh = [t for t in tracks if _never_tried(t)]
    retries = [t for t in tracks if not _never_tried(t)]
    if fresh and len(retries) > cap and held.get(category, 0) < limit:
        held[category] = held.get(category, 0) + 1
        kept = {id(t) for t in cap_cycle_tracks(retries, cap)} if cap > 0 else set()
        return [t for t in tracks if _never_tried(t) or id(t) in kept]
    held[category] = 0
    return tracks


def cap_retries_while_fresh_waits(tracks: list, other_tracks: list, *,
                                  cap: int = RETRIES_PER_CONTESTED_TURN) -> list:
    """every never-tried track of this turn plus its ``cap`` least-tried
    retries, while the other category holds never-tried tracks; otherwise the
    turn unchanged. the order is kept.

    a deferred retry turn still has to play in the end, and it played whole:
    85-105 hard singles at ~30 minutes each held the downloads about three
    hours for 3 songs, with ~490 never-tried album tracks waiting. the
    retries left out come first next time, having been tried less."""
    if not any(_never_tried(t) for t in other_tracks):
        return tracks
    retries = [t for t in tracks if not _never_tried(t)]
    if len(retries) <= cap:
        return tracks
    kept = {id(t) for t in cap_cycle_tracks(retries, cap)}
    return [t for t in tracks if _never_tried(t) or id(t) in kept]


def cap_cycle_tracks(tracks: list, cap: int) -> list:
    """the ``cap`` least-tried tracks (ties keep their order); all of them
    when ``cap`` is 0 or they fit"""
    if not cap or len(tracks) <= cap:
        return tracks
    def _tries(track):
        try:
            return int(track.get('retry_count') or 0)
        except (TypeError, ValueError, AttributeError):
            return 0
    return sorted(tracks, key=_tries)[:cap]


def batch_owned_check_seconds() -> float:
    """how long one wishlist batch spends on its own owned checks
    (``wishlist.batch_owned_check_seconds``)"""
    try:
        from core.settings import config_manager
        value = float(config_manager.get('wishlist.batch_owned_check_seconds',
                                         _DEFAULT_BATCH_OWNED_CHECK_SECONDS))
        return value if value > 0 else _DEFAULT_BATCH_OWNED_CHECK_SECONDS
    except Exception:  # noqa: BLE001 - garbage config falls back to the default
        return _DEFAULT_BATCH_OWNED_CHECK_SECONDS


def _owned_check_cutoff(recheck_after_s: float) -> str:
    """the naive-utc CURRENT_TIMESTAMP text a stamp has to be newer than to
    count as fresh"""
    from datetime import timedelta, timezone
    return (datetime.now(timezone.utc).replace(tzinfo=None)
            - timedelta(seconds=recheck_after_s)).strftime('%Y-%m-%d %H:%M:%S')


def _owned_stamps(music_database, profile_ids=None, row_ids=None) -> dict:
    reader = getattr(music_database, 'get_wishlist_owned_checked', None)
    if not callable(reader):
        return {}
    stamps: dict = {}
    try:
        if row_ids is not None:
            got = reader(row_ids=row_ids)
            if isinstance(got, dict):
                stamps.update(got)
        for pid in profile_ids or ():
            got = reader(profile_id=pid)
            if isinstance(got, dict):
                stamps.update(got)
    except Exception as exc:  # noqa: BLE001 - no stamps reads as "never checked"
        module_logger.debug("owned_checked_at read failed: %s", exc)
        return {}
    return stamps


def _rows_due_for_owned_check(music_database, cleanup_tracks, recheck_after_s):
    """the rows an incremental sweep looks at: never checked first, then the
    ones checked longest ago; a row checked within ``recheck_after_s`` is left
    out. one read of the stamps per profile."""
    stamps = _owned_stamps(music_database, profile_ids=sorted({pid for pid, _t in cleanup_tracks}))
    cutoff = _owned_check_cutoff(recheck_after_s)
    due = []
    for order, (pid, track) in enumerate(cleanup_tracks):
        stamp = stamps.get(track.get('wishlist_id'))
        if stamp and str(stamp) >= cutoff:
            continue
        due.append((stamp is not None, str(stamp or ''), order, pid, track))
    due.sort(key=lambda d: d[:3])
    return [(pid, track) for _seen, _stamp, _order, pid, track in due]


def _stamp_owned_checked(music_database, row_ids, logger) -> None:
    stamp = getattr(music_database, 'stamp_wishlist_owned_checked', None)
    if not row_ids or not callable(stamp):
        return
    try:
        stamp(row_ids)
    except Exception as exc:  # noqa: BLE001 - an unstamped row is only checked again
        logger.debug("owned_checked_at stamp failed: %s", exc)


class BatchOwnedChecker:
    """The owned check for a wishlist batch's own tracks, just before they
    download (#2221). The cycle-start sweep stops at its time budget, and a
    wishlist batch is force_download_all (it skips the master's own library
    check), so a track the sweep did not reach is checked here. A track whose
    row was checked within ``recheck_after_s`` is not checked again; an
    upgrade wish (#2060) is never checked (owning it is the premise).

    Stamps and manual matches are read once for the batch; ``check`` is the
    per-track step, ``finish`` stamps the rows it kept.
    """

    def __init__(self, music_database, profile_id: int, tracks: list, active_server: str, *,
                 recheck_after_s: float | None = None, logger=logger,
                 log_prefix: str = "[Wishlist Batch]", budget_s: float | None = None,
                 clock=None):
        from core.library import manual_library_match as _mlm
        self._mlm = _mlm
        self.db = music_database
        self.profile_id = profile_id
        self.active_server = active_server
        self.logger = logger
        self.log_prefix = log_prefix
        if recheck_after_s is None:
            recheck_after_s = owned_sweep_limits()[2]
        row_ids = [t.get('wishlist_id') for t in (tracks or [])
                   if isinstance(t, dict) and t.get('wishlist_id') is not None]
        self._stamps = _owned_stamps(music_database, row_ids=row_ids) if row_ids else {}
        self._cutoff = _owned_check_cutoff(recheck_after_s)
        self._service = get_wishlist_service()
        self._index = _mlm.ManualMatchIndex.load(music_database, profile_id)
        self._kept: list = []
        self.checked = 0
        self.owned = 0
        # None: no budget (the callers that check a whole list at once)
        self._budget_s = budget_s
        self._clock = clock or time.monotonic
        self._started: float | None = None
        self.deferred = 0

    def _needs_check(self, track) -> bool:
        from core.library2.upgrade_attempts import is_upgrade_wish
        if not isinstance(track, dict):
            return False
        stamp = self._stamps.get(track.get('wishlist_id'))
        if stamp and str(stamp) >= self._cutoff:
            return False
        return not is_upgrade_wish(track.get('source_info'))

    def should_defer(self, track) -> bool:
        """this track still needs its check and the batch's time for checks
        is spent: leave it in the wishlist for a later cycle. checked one by
        one at 3-6 s each on a busy library, a cycle of 6,800 tracks spent
        hours checking before its first download (dec 11)"""
        if self._budget_s is None or self._started is None:
            return False
        if self._clock() - self._started < self._budget_s:
            return False
        if not self._needs_check(track):
            return False
        self.deferred += 1
        return True

    def check(self, track) -> tuple[bool, Any]:
        """``(owned, library track or None)``. owned tracks lose their
        wishlist row like the sweep removes it."""
        from core.library2.upgrade_attempts import is_upgrade_wish
        from core.library_scope import library_scope_for_profile, reset_library_scope, set_library_scope
        if not isinstance(track, dict):
            return False, None
        stamp = self._stamps.get(track.get('wishlist_id'))
        if stamp and str(stamp) >= self._cutoff:
            return False, None
        if is_upgrade_wish(track.get('source_info')):
            return False, None
        self.checked += 1
        if self._started is None:
            self._started = self._clock()
        found: list = []
        token = set_library_scope(library_scope_for_profile(self.profile_id))
        try:
            outcome = _check_one_owned(
                self._service, self.db, self._mlm, self.profile_id, track, self.active_server,
                logger=self.logger, log_prefix=self.log_prefix, match_index=self._index, found=found)
        finally:
            reset_library_scope(token)
        if outcome in ('removed', 'owned'):
            self.owned += 1
            return True, (found[0] if found else None)
        if outcome == 'kept' and track.get('wishlist_id') is not None:
            self._kept.append(track['wishlist_id'])
            if len(self._kept) >= _OWNED_STAMP_EVERY:
                _stamp_owned_checked(self.db, self._kept, self.logger)
                self._kept = []
        return False, None

    def finish(self) -> None:
        _stamp_owned_checked(self.db, self._kept, self.logger)
        self._kept = []
        if self.checked:
            self.logger.info(f"{self.log_prefix} Checked {self.checked} track(s) against the library "
                             f"before download, {self.owned} already owned")
        if self.deferred:
            self.logger.info(f"{self.log_prefix} {self.deferred} track(s) left in the wishlist for a "
                             f"later cycle: this batch's time for library checks is spent")


def check_batch_tracks_owned(music_database, profile_id: int, tracks: list, active_server: str,
                             **kwargs) -> dict:
    """``{id(track): library track}`` for the tracks of ``tracks`` the library
    already owns, via :class:`BatchOwnedChecker`."""
    checker = BatchOwnedChecker(music_database, profile_id, tracks, active_server, **kwargs)
    owned: dict = {}
    try:
        for track in tracks or []:
            is_owned, db_track = checker.check(track)
            if is_owned:
                owned[id(track)] = db_track
    finally:
        checker.finish()
    return owned


def _live_upgrade_wishes(music_database, cleanup_tracks, logger) -> set:
    """``id()`` of the rows that ask for a better copy of a track whose file is
    still below its quality profile. A row whose track has since been upgraded
    (or whose profile no longer asks for more) is an ordinary owned track
    again and is swept like any other. Empty on any error: the sweep then
    behaves as it always did."""
    try:
        from core.library2.upgrade_attempts import is_upgrade_wish
        from core.library2.wishlist_mirror import upgrade_candidate_track_ids
        from core.library_scope import (
            library_scope_for_profile, reset_library_scope, set_library_scope,
        )
        by_profile: dict = {}
        for profile_id, track in cleanup_tracks:
            track_id = is_upgrade_wish(track.get('source_info'))
            if track_id:
                by_profile.setdefault(profile_id, []).append((track_id, track))
        live: set = set()
        for profile_id, wishes in by_profile.items():
            token = set_library_scope(library_scope_for_profile(profile_id))
            try:
                conn = music_database._get_connection()
                try:
                    still = set(upgrade_candidate_track_ids(
                        conn, profile_id=profile_id,
                        track_ids=sorted({track_id for track_id, _track in wishes})))
                finally:
                    conn.close()
            finally:
                reset_library_scope(token)
            live.update(id(track) for track_id, track in wishes if track_id in still)
        return live
    except Exception as exc:  # noqa: BLE001 - the sweep must still run
        logger.debug("upgrade-wish check skipped: %s", exc)
        return set()


def _check_one_owned(wishlist_service, music_database, _mlm, profile_id, track, active_server, *,
                     logger, log_prefix, match_index=None, found: list | None = None) -> str:
    """one wishlist entry against the library, inside that profile's library
    scope (the caller sets it). ``'removed'`` when owned and its row removed,
    ``'owned'`` when owned but the row was not removed, ``'kept'`` when not
    owned (or not checkable: no title, artist or id), ``'error'`` when the
    check itself failed. ``match_index`` answers the manual-match lookups
    from memory (#2221); ``found`` gets the owned library track appended."""
    track_name = track.get('name', '')
    artists = track.get('artists', [])
    spotify_track_id = track.get('spotify_track_id') or track.get('id')
    track_album = track.get('album', {}).get('name') if isinstance(track.get('album'), dict) else track.get('album')

    if not track_name or not artists or not spotify_track_id:
        return 'kept'

    try:
        # an exact soundcloud upload isn't owned because a song by that name is
        from core.wishlist.soundcloud_exact import is_exact_id
        if is_exact_id(spotify_track_id):
            return 'kept'

        # Manual match check — skip fuzzy search if user already linked this track.
        manual_match = _mlm.get_match_for_track(match_index or music_database, profile_id, track,
                                                default_source='wishlist')
        if manual_match and _mlm.match_is_live(music_database, manual_match):
            if found is not None:
                found.append(None)
            try:
                from core.wishlist.removal_guard import REASON_MANUAL_MATCH
                removed = wishlist_service.mark_track_download_result(
                    spotify_track_id, success=True, profile_id=profile_id,
                    profile_ids=[profile_id],
                    audit={'reason': REASON_MANUAL_MATCH})
                if removed:
                    logger.info(f"{log_prefix} [Manual Match] Skipped already-matched track: '{track_name}'")
                    # matched by hand to another row: nothing gets downloaded here either
                    from core.repair_jobs.acoustid_redownload_watch import note_wishlist_owned_elsewhere
                    note_wishlist_owned_elsewhere(music_database, track)
                    return 'removed'
            except Exception as _mlm_err:
                logger.error(f"{log_prefix} [Manual Match] Error removing track: {_mlm_err}")
            return 'owned'

        from core.wishlist.library_match import find_owned_match, wishlist_row_requires_album
        from core.wishlist.removal_guard import REASON_ALREADY_OWNED

        match = find_owned_match(
            music_database, track_name, artists, track_album, active_server,
            strict_identity=True, require_album=wishlist_row_requires_album(track),
            duration_ms=track.get('duration_ms'), log=logger, log_prefix=log_prefix)
        from core.sync.owned_placement import owned_recording, refused
        if match and refused(music_database, profile_id, track, match[0], active_server):
            match = None    # "not this one", said the user: the right song is still wanted
        elif not match and not wishlist_row_requires_album(track):
            # the same recording under another name (#2946 asks this of a sync)
            same = owned_recording(music_database, track)
            if same and not refused(music_database, profile_id, track, same, active_server):
                match = (same, 0.9, same.artist_name)
    except Exception as check_error:  # noqa: BLE001 - one row must not stop the sweep
        logger.warning(f"{log_prefix} Library check failed for '{track_name}': {check_error}")
        return 'error'

    if not match:
        return 'kept'
    db_track, confidence, matched_artist_name = match
    if found is not None:
        found.append(db_track)
    try:
        removed = wishlist_service.mark_track_download_result(
            spotify_track_id, success=True, profile_id=profile_id,
            profile_ids=[profile_id],
            audit={'reason': REASON_ALREADY_OWNED,
                   'final_path': getattr(db_track, 'file_path', '') or ''})
        if removed:
            logger.info(f"{log_prefix} Removed already-owned track: '{track_name}' by {matched_artist_name}")
            from core.library2.owned_elsewhere import remember
            remember(music_database, profile_id, track.get('source_info'),
                     getattr(db_track, 'file_path', ''))
            # an automatic AcoustID re-download dropped here never reaches a
            # download to judge: the original comes back
            from core.repair_jobs.acoustid_redownload_watch import note_wishlist_owned_elsewhere
            note_wishlist_owned_elsewhere(music_database, track)
            return 'removed'
    except Exception as remove_error:
        logger.error(f"{log_prefix} Error removing track from wishlist: {remove_error}")
    return 'owned'


@dataclass
class WishlistManualDownloadRuntime:
    """Dependencies needed to start a manual wishlist download batch outside the controller."""

    get_music_database: Callable[[], Any]
    download_batches: Dict[str, Dict[str, Any]]
    tasks_lock: Any
    missing_download_executor: Any
    run_full_missing_tracks_process: Callable[..., Any]  # (batch_id, playlist_id, tracks, serialize=False)
    get_batch_max_concurrent: Callable[[], int]
    add_activity_item: Callable[[Any, Any, Any, Any], Any]
    active_server: str
    profile_id: int
    logger: Any = module_logger
    # Dedicated album-bundle pool, shared with the auto flow via
    # _run_wishlist_cycle. Falls back to missing_download_executor when unset.
    album_bundle_executor: Any = None


def start_manual_wishlist_download_batch(
    runtime: WishlistManualDownloadRuntime,
    *,
    track_ids=None,
    category: str | None = None,
    force_download_all: bool = False,
    lidarr_whole_album: Optional[bool] = None,
) -> tuple[Dict[str, Any], int]:
    """Submit a manual wishlist batch.

    The batch entry is created synchronously so the frontend can start polling
    status immediately. The slow library-cleanup pass and master-worker hand-off
    run in the background, freeing the request handler from a 30s+ block on
    per-track DB checks for large wishlists.
    """
    logger = runtime.logger

    try:
        batch_id = str(uuid.uuid4())
        playlist_id = "wishlist"
        playlist_name = "Wishlist"
        # no track ids: the whole wishlist (or one category of it)
        full_run = not track_ids

        with runtime.tasks_lock:
            # #2242: a second whole-wishlist run on top of one still going
            # queued every album again (218 batches, the same tracks twice)
            if full_run:
                live = live_full_wishlist_batches(runtime.download_batches)
                if live:
                    logger.info("[Manual-Wishlist] A wishlist run is still going "
                                f"({len(live)} batch(es) left); not starting another")
                    return {"success": False, "already_running": True,
                            "error": "The wishlist is already downloading.",
                            "retry_after": 30}, 409
            # analysis_total starts at 0; the bg job updates it after cleanup
            # finishes and the real track count is known.
            runtime.download_batches[batch_id] = make_wishlist_batch_row(
                playlist_id=playlist_id,
                playlist_name=playlist_name,
                track_count=0,
                max_concurrent=runtime.get_batch_max_concurrent(),
                profile_id=runtime.profile_id,
                phase='analysis',
                extra_fields={FULL_RUN_KEY: True} if full_run else None,
            )

        runtime.missing_download_executor.submit(
            _prepare_and_run_manual_wishlist_batch,
            runtime,
            batch_id,
            track_ids,
            category,
            lidarr_whole_album,
        )

        return {"success": True, "batch_id": batch_id}, 200

    except Exception as e:
        logger.error(f"Error starting wishlist download process: {e}")
        import traceback

        traceback.print_exc()
        return {"success": False, "error": str(e)}, 500


def _prepare_and_run_manual_wishlist_batch(
    runtime: WishlistManualDownloadRuntime,
    batch_id: str,
    track_ids,
    category: str | None,
    lidarr_whole_album: Optional[bool] = None,
) -> None:
    """Background worker for the manual wishlist batch — does the slow cleanup
    + sanitize + filter + master-worker hand-off off the request thread."""
    logger = runtime.logger

    try:
        wishlist_service = get_wishlist_service()
        db = runtime.get_music_database()
        manual_profile_id = runtime.profile_id

        logger.info("[Manual-Wishlist] Cleaning duplicate tracks before download...")
        duplicates_removed = db.remove_wishlist_duplicates(profile_id=manual_profile_id)
        if duplicates_removed > 0:
            logger.warning(f"[Manual-Wishlist] Removed {duplicates_removed} duplicate tracks")

        # NOTE: We deliberately do NOT call remove_tracks_already_in_library here.
        # Wishlist tracks are already known-missing (force_download_all=True is set on
        # the batch). The library check duplicates the work the master worker would
        # skip, and on large wishlists costs ~1s per track in serial DB lookups.
        # The standalone /api/wishlist/cleanup endpoint still runs that pass when
        # users explicitly ask for maintenance.
        #
        # H9 resolved the owned-track re-download loop for the AUTOMATIC cycle
        # (unattended: surviving owned rows re-downloaded every hour with no
        # user present). The manual flow keeps its force semantics on purpose:
        # the user explicitly asked for these tracks, and the ownership check
        # is fuzzy enough to false-positive — silently dropping an explicitly
        # chosen track is worse than a redundant download. See
        # test_start_manual_wishlist_download_batch_does_not_run_library_cleanup.

        # a profile that asks first (no download rights) keeps a wishlist of
        # requests. an admin working in its library (E-12) downloads what was
        # approved; the rest waits on the Requests page, which is where the
        # requester hears about it -- same rule as the scheduled run
        from core.library2.mirror_outbox import profile_asks_first
        waiting = 0
        if profile_asks_first(db, manual_profile_id):
            raw_wishlist_tracks = wishlist_service.get_wishlist_tracks_for_download(
                profile_id=manual_profile_id, approved_only=True)
            try:
                waiting = max(0, int(wishlist_service.get_wishlist_count(profile_id=manual_profile_id) or 0)
                              - len(raw_wishlist_tracks or []))
            except Exception:  # noqa: BLE001 - the count only words the message
                waiting = 0
            logger.info("[Manual-Wishlist] Profile %s asks first: approved requests only (%s waiting)",
                        manual_profile_id, waiting)
        else:
            raw_wishlist_tracks = wishlist_service.get_wishlist_tracks_for_download(profile_id=manual_profile_id)
        if not raw_wishlist_tracks:
            logger.warning("[Manual-Wishlist] No tracks in wishlist after cleanup — marking batch complete")
            # an asks-first profile's wishlist is requests: say why nothing
            # started instead of claiming the wishlist is empty
            error = (f"{waiting} request{'s' if waiting != 1 else ''} waiting for approval "
                     "on the Requests page" if waiting else 'No tracks in wishlist')
            with runtime.tasks_lock:
                if batch_id in runtime.download_batches:
                    runtime.download_batches[batch_id]['phase'] = 'complete'
                    runtime.download_batches[batch_id]['error'] = error
            return

        wishlist_tracks, duplicates_found = sanitize_and_dedupe_wishlist_tracks(raw_wishlist_tracks)
        if duplicates_found > 0:
            logger.warning(f"[Manual-Wishlist] Found and removed {duplicates_found} duplicate tracks during sanitization")
        logger.info(f"[Manual-Wishlist] Sanitized {len(wishlist_tracks)} tracks from wishlist service")

        # #705: don't burn a search+timeout on tracks that aren't out yet
        # (watchlist scans add announced albums on purpose). They stay in the
        # wishlist and start processing the cycle after their release date
        # passes. An explicit track selection overrides the gate — the user
        # asked for those specifically.
        if not track_ids:
            from core.metadata.release_dates import split_released_unreleased
            wishlist_tracks, _unreleased = split_released_unreleased(wishlist_tracks)
            if _unreleased:
                logger.info(
                    f"[Manual-Wishlist] Skipping {len(_unreleased)} unreleased track(s) "
                    f"(future release date) — they'll be searched once released")

        if track_ids:
            track_lookup = {}
            for track in wishlist_tracks:
                spotify_track_id = track.get('spotify_track_id') or track.get('id')
                if spotify_track_id and spotify_track_id not in track_lookup:
                    track_lookup[spotify_track_id] = track

            filtered_tracks = []
            seen_track_ids = set()
            for frontend_index, tid in enumerate(track_ids):
                if tid in track_lookup and tid not in seen_track_ids:
                    track = track_lookup[tid]
                    track['_original_index'] = frontend_index
                    filtered_tracks.append(track)
                    seen_track_ids.add(tid)

            wishlist_tracks = filtered_tracks
            logger.info(f"[Manual-Wishlist] Filtered to {len(wishlist_tracks)} specific tracks by ID (preserving frontend display order)")
        else:
            if category:
                wishlist_tracks, _ = filter_wishlist_tracks_by_category(wishlist_tracks, category)
                logger.info(f"[Manual-Wishlist] Filtered to {len(wishlist_tracks)} tracks for category: {category}")
            for i, track in enumerate(wishlist_tracks):
                track['_original_index'] = i
        # a picked selection keeps each track's row in the modal: renumbering it
        # after a track was dropped (a duplicate, one already gone) moved every
        # later status up a row (#1925)

        runtime.add_activity_item("", "Wishlist Download Started", f"{len(wishlist_tracks)} tracks", "Now")

        if not wishlist_tracks:
            # Nothing to download — clear out the placeholder batch.
            with runtime.tasks_lock:
                if batch_id in runtime.download_batches:
                    runtime.download_batches[batch_id]['analysis_total'] = 0
                    runtime.download_batches[batch_id]['phase'] = 'complete'
            return

        # Run the selection through the SHARED engine — the exact code path the
        # auto timer uses (group → album bundles + per-track residual → parallel
        # dispatch on the album / shared pools). cycle='albums' bundles whatever
        # forms an album and drops the rest (singles / ungroupable) into the
        # per-track residual, so this single call covers the whole selection.
        # The placeholder batch_id is reused as the first sub-batch so the
        # modal's existing poll target stays valid.
        result = _run_wishlist_cycle(
            runtime,
            playlist_id='wishlist',
            cycle='albums',
            tracks=wishlist_tracks,
            run_id=str(uuid.uuid4()),
            auto_initiated=False,
            first_batch_id=batch_id,
            # "Whole album via Lidarr" from the dialog; None = the default
            batch_extra_fields={
                **({'lidarr_whole_album': bool(lidarr_whole_album)}
                   if lidarr_whole_album is not None else {}),
                **({FULL_RUN_KEY: True} if not track_ids else {}),
            } or None,
        )
        logger.info(
            f"[Manual-Wishlist] Dispatched {result['album_batches']} album batch(es) + "
            f"{result['residual_count']} residual track(s) via the shared engine"
        )

    except Exception as exc:
        logger.error(f"Error preparing manual wishlist batch {batch_id}: {exc}")
        import traceback

        traceback.print_exc()
        with runtime.tasks_lock:
            if batch_id in runtime.download_batches:
                runtime.download_batches[batch_id]['phase'] = 'error'
                runtime.download_batches[batch_id]['error'] = str(exc)


def cleanup_wishlist_against_library(
    wishlist_service,
    music_database,
    profile_id: int,
    active_server: str,
    *,
    logger=logger,
) -> tuple[Dict[str, Any], int]:
    """Remove wishlist tracks that already exist in the library for one profile."""
    try:
        logger.info("[Wishlist Cleanup] Starting wishlist cleanup process...")

        wishlist_tracks = _rows_for_sweep(wishlist_service, profile_id)
        if not wishlist_tracks:
            return {"success": True, "message": "No tracks in wishlist to clean up", "removed_count": 0}, 200

        logger.info(f"[Wishlist Cleanup] Found {len(wishlist_tracks)} tracks in wishlist")

        if not _claim_cleanup():
            return {"success": False,
                    "error": "A wishlist cleanup is already running, try again in a minute"}, 409
        progress: dict = {}
        try:
            removed_count = remove_tracks_already_in_library(
                wishlist_service,
                SimpleNamespace(get_all_profiles=lambda: [{"id": profile_id}]),
                music_database,
                active_server,
                logger=logger,
                log_prefix="[Wishlist Cleanup]",
                progress=progress,
                **_bounded_sweep_kwargs(),
            )
        finally:
            _release_cleanup()

        checked = int(progress.get('checked') or 0)
        left = max(0, int(progress.get('due') or 0) - checked)
        logger.info(f"[Wishlist Cleanup] Completed cleanup: {removed_count} tracks removed from wishlist")
        message = f"Wishlist cleanup completed: {removed_count} tracks removed"
        if progress.get('stopped_early') and left:
            message += f" ({checked} checked, run it again for the other {left})"
        return {
            "success": True,
            "message": message,
            "removed_count": removed_count,
            "processed_count": checked,
            "remaining_count": left,
        }, 200

    except Exception as e:
        logger.error(f"Error in wishlist cleanup: {e}")
        import traceback

        traceback.print_exc()
        return {"success": False, "error": str(e)}, 500


def _bare_scope_track_id(value: Any) -> str:
    return str(value or '').split('::', 1)[0].strip()


def _normalize_track_scope(track_ids: Iterable[Any]) -> set[str]:
    return {
        normalized
        for value in track_ids
        if (normalized := str(value or '').strip())
    }


def _track_scope_identities(track: Dict[str, Any]) -> set[str]:
    nested = track.get('track_data') or track.get('spotify_data') or {}
    if not isinstance(nested, dict):
        nested = {}
    candidates = {
        str(value).strip()
        for value in (
        track.get('track_id'),
        track.get('spotify_track_id'),
        track.get('id'),
        nested.get('id'),
        )
        if value
    }
    album = nested.get('album') if isinstance(nested, dict) else None
    album_id = album.get('id') if isinstance(album, dict) else None
    if album_id:
        candidates.update(
            f'{_bare_scope_track_id(value)}::{album_id}'
            for value in tuple(candidates)
            if _bare_scope_track_id(value)
        )
    return candidates


def _tracks_in_scope(
    tracks: Iterable[Dict[str, Any]], track_ids: set[str]
) -> List[Dict[str, Any]]:
    """Resolve composite scope exactly; accept legacy bare ids only uniquely."""
    rows = list(tracks)
    identities = [_track_scope_identities(track) for track in rows]
    exact = {value for value in track_ids if '::' in value}
    bare = {value for value in track_ids if '::' not in value}
    bare_matches: Dict[str, List[int]] = {value: [] for value in bare}
    for index, row_ids in enumerate(identities):
        row_bases = {_bare_scope_track_id(value) for value in row_ids}
        for value in bare & row_bases:
            bare_matches[value].append(index)
    unique_indexes = {
        indexes[0] for indexes in bare_matches.values() if len(indexes) == 1
    }
    return [
        track
        for index, (track, row_ids) in enumerate(zip(rows, identities, strict=True))
        if row_ids & exact or index in unique_indexes
    ]


def process_wishlist_automatically(
    runtime: WishlistAutoProcessingRuntime,
    automation_id=None,
    *,
    apply_backoff=None,
    track_ids: Optional[Iterable[str]] = None,
    profile_ids: Optional[Iterable[int]] = None,
    category: Optional[str] = None,
    release_filter: Optional[str] = None,
):
    """Run automatic Wishlist processing, optionally within an exact scope.

    ``category`` 'albums' or 'singles' (a Process Wishlist action set to one)
    processes only that category on every run and leaves the shared
    albums/singles cycle alone; 'all' or unset keeps the alternating cycle
    (#2686).

    ``release_filter`` overrides the Wishlist's release-type setting for this
    run ('all', 'watchlist' or 'custom'; core/wishlist/release_filter). Only
    a scheduled run is filtered: one you start yourself takes everything.

    ``track_ids`` is used by a single-playlist Pipeline run. In that mode the
    processor reads and dispatches only matching Wishlist rows, skips global
    duplicate cleanup, processes every category, and leaves the timer's global
    album/single cycle untouched.

    ``apply_backoff`` gates the progressive retry-backoff filter below; unset,
    it defaults to on for scheduled runs (``automation_id`` present, including
    a playlist scope) and off for the manual "Process Wishlist Now" trigger.
    """
    logger = runtime.logger
    scoped = track_ids is not None
    fixed_category = category if category in ('albums', 'singles') and not scoped else None
    requested_track_ids = _normalize_track_scope(track_ids or ())
    requested_profile_ids = {
        int(profile_id) for profile_id in (profile_ids or ())
        if str(profile_id).strip().lstrip('-').isdigit()
    }
    log_source = 'Playlist scope' if scoped else 'Timer'
    logger.info(
        f"[Auto-Wishlist] {log_source} triggered - starting automatic wishlist processing..."
    )

    try:
        # CRITICAL FIX: Use smart stuck detection BEFORE acquiring lock
        # This prevents deadlock and handles stuck flags (2-hour timeout)
        if runtime.is_actually_processing():
            logger.info("[Auto-Wishlist] Already processing (verified with stuck detection), skipping.")
            return

        with runtime.processing_guard() as acquired:
            if not acquired:
                logger.info("[Auto-Wishlist] Already processing (race condition check), skipping.")
                return

            with runtime.app_context_factory():
                wishlist_service = get_wishlist_service()

                # Check if wishlist has tracks across all profiles
                database = runtime.get_profiles_database()
                # a profile without download rights keeps a wishlist of
                # requests: the scheduler only downloads the rows an admin
                # approved (it used to grab every profile's whole list).
                # "download rights" is music.get under the global policy
                # (#2166 follow-up 24), not the cached column, so a policy
                # cap holds for every member
                from core.library2.mirror_outbox import music_asks_first
                all_profiles = database.get_all_profiles()
                if scoped:
                    scoped_profile_ids = requested_profile_ids or {int(runtime.profile_id)}
                    all_profiles = [
                        profile for profile in all_profiles
                        if int(profile['id']) in scoped_profile_ids
                    ]
                    if len(scoped_profile_ids) == 1:
                        runtime.profile_id = next(iter(scoped_profile_ids))
                approved_only = {p['id']: music_asks_first(database, p) for p in all_profiles}

                def _count(p):
                    if approved_only[p['id']]:
                        return wishlist_service.get_wishlist_count(profile_id=p['id'], approved_only=True)
                    return wishlist_service.get_wishlist_count(profile_id=p['id'])

                def _tracks(p):
                    if approved_only[p['id']]:
                        tracks = wishlist_service.get_wishlist_tracks_for_download(profile_id=p['id'],
                                                                                   approved_only=True)
                    else:
                        tracks = wishlist_service.get_wishlist_tracks_for_download(profile_id=p['id'])
                    # A6: remembered so a multi-profile playlist scope
                    # can dispatch each profile's tracks under its own
                    # profile_id instead of collapsing everything onto
                    # whatever runtime.profile_id happens to be set to.
                    _tag_wishlist_owner(tracks, p['id'])
                    return tracks

                raw_wishlist_tracks = []
                if scoped:
                    if not requested_track_ids or not all_profiles:
                        logger.info('[Auto-Wishlist] Empty playlist scope; nothing to process')
                        return
                    for profile in all_profiles:
                        raw_wishlist_tracks.extend(
                            _tracks_in_scope(_tracks(profile), requested_track_ids)
                        )
                    count = len(raw_wishlist_tracks)
                else:
                    count = sum(_count(p) for p in all_profiles)
                logger.info(f"[Auto-Wishlist] Wishlist count check: {count} tracks found across {len(all_profiles)} profiles")
                runtime.update_automation_progress(automation_id, progress=10, phase='Checking wishlist',
                                                   log_line=f'{count} tracks across {len(all_profiles)} profiles', log_type='info')
                if count == 0:
                    logger.info("ℹ️ [Auto-Wishlist] No tracks in wishlist for auto-processing.")
                    return

                logger.info(f"[Auto-Wishlist] Found {count} tracks in wishlist, starting automatic processing...")

                # Age alone does not prove a download is dead. The batch healer
                # owns recovery using task/worker state; keep blocking while the
                # batch is non-terminal, including slow downloads and held queues.
                playlist_id = "wishlist"
                with runtime.tasks_lock:
                    for _batch_id, batch_data in runtime.download_batches.items():
                        batch_playlist_id = batch_data.get('playlist_id')
                        if (batch_playlist_id in ['wishlist', 'wishlist_manual'] and
                                batch_data.get('phase') not in ['complete', 'error', 'cancelled', 'failed']):
                            logger.info(
                                f"Wishlist processing already active in another batch "
                                f"({batch_playlist_id}), skipping automatic start"
                            )
                            return

                # CRITICAL: Clean duplicates BEFORE fetching tracks to prevent count mismatches
                # This prevents the "11 tracks shown but 12 counted" bug
                music_database = runtime.get_music_database()

                if not scoped:
                    logger.info("[Auto-Wishlist] Cleaning duplicate tracks before processing...")
                    for profile in all_profiles:
                        duplicates_removed = music_database.remove_wishlist_duplicates(profile_id=profile['id'])
                        if duplicates_removed > 0:
                            logger.warning(f"[Auto-Wishlist] Removed {duplicates_removed} duplicate tracks from profile {profile['id']}")

                # Cycle-start library sweep (H9): drop wishlist rows for tracks
                # the library already owns BEFORE the batch is built. Every
                # wishlist batch sets force_download_all=True, so the master
                # worker skips its general ownership check; without this an
                # owned track (hand-imported, row survived a completion-hook
                # miss) re-downloads every cycle.
                # #2221: it used to check EVERY row, every cycle, before any
                # batch: hours on a 13.5k wishlist against a 1.13M track
                # library, so nothing downloaded and the processing flag sat
                # set. now it checks rows never checked (or not for a day)
                # first, inside a time budget, and stamps them; each batch
                # checks whatever of its own tracks the sweep did not reach
                # before it downloads them (check_owned_before_download).
                # A sweep failure must not abort the cycle.
                try:
                    _budget_s, _max_rows, _recheck_s = owned_sweep_limits()
                    _owned_removed = remove_tracks_already_in_library(
                        wishlist_service,
                        database,
                        music_database,
                        runtime.get_active_server(),
                        logger=logger,
                        log_prefix="[Auto-Wishlist]",
                        incremental=True,
                        time_budget_s=_budget_s,
                        max_rows=_max_rows,
                        recheck_after_s=_recheck_s,
                    )
                    if _owned_removed:
                        logger.warning(
                            f"[Auto-Wishlist] Removed {_owned_removed} already-owned track(s) before processing")
                except Exception as _sweep_err:
                    logger.warning(f"[Auto-Wishlist] Library sweep failed, continuing without it: {_sweep_err}")
                runtime.update_automation_progress(automation_id, progress=25, phase='Preparing wishlist',
                                                   log_line='Ran library sweep — owned tracks removed before batch',
                                                   log_type='info')

                # Get wishlist tracks for processing - combine all profiles.
                # a scoped run read its rows before the sweep: read them again,
                # or the tracks it just removed as owned are still sent, and the
                # force_download_all batch downloads them again (review 5 R5-J-1)
                raw_wishlist_tracks = []
                for profile in all_profiles:
                    tracks = _tracks(profile)
                    if scoped:
                        tracks = _tracks_in_scope(tracks, requested_track_ids)
                    raw_wishlist_tracks.extend(tracks)
                if not raw_wishlist_tracks:
                    logger.warning("No tracks returned from wishlist service.")
                    return

                # SANITIZE: Ensure consistent data format from wishlist service
                wishlist_tracks, duplicates_found = sanitize_and_dedupe_wishlist_tracks(raw_wishlist_tracks)
                if duplicates_found > 0:
                    logger.warning(f"[Auto-Wishlist] Found and removed {duplicates_found} duplicate tracks during sanitization")
                logger.info(f"[Auto-Wishlist] Sanitized {len(wishlist_tracks)} tracks from wishlist service")

                # #705: skip tracks with a future release date — searching for
                # them burns a full search+timeout per track, every cycle, for
                # files that can't exist yet. They stay in the wishlist and
                # join the cycle automatically once their date passes.
                from core.metadata.release_dates import split_released_unreleased
                wishlist_tracks, _unreleased = split_released_unreleased(wishlist_tracks)
                if _unreleased:
                    logger.info(
                        f"[Auto-Wishlist] Skipping {len(_unreleased)} unreleased track(s) "
                        f"(future release date) — they'll be searched once released")

                # Progressive retry backoff (javiavid): repeatedly-failing tracks
                # earn a growing cooldown (4h → 24h → 7d) instead of burning a
                # search every hourly cycle forever. SCHEDULED work only — the
                # manual "Process Wishlist Now" button retries everything (the
                # click is the override, like Sonarr's manual search). Callers
                # may state intent via apply_backoff; otherwise a present
                # automation_id marks the run as scheduled — including a
                # playlist-scoped Pipeline trigger, which is scheduled work
                # too, not a manual override.
                _backoff = apply_backoff if apply_backoff is not None else (automation_id is not None)
                # "The user asked for this run" — the same condition that skips
                # backoff. Named because the empty-category branch below needs it too.
                _is_user_initiated = not _backoff

                if _backoff:
                    from datetime import datetime as _dt, timezone as _tz

                    from core.wishlist.retry_backoff import (
                        get_active_retry_profile, split_due_for_retry)
                    # NAIVE UTC on purpose: last_attempted is SQLite's naive-UTC
                    # CURRENT_TIMESTAMP and the parser yields naive datetimes —
                    # an aware 'now' would TypeError on comparison.
                    _retry_profile = get_active_retry_profile(music_database)
                    wishlist_tracks, _cooling = split_due_for_retry(
                        wishlist_tracks, _dt.now(_tz.utc).replace(tzinfo=None),
                        profile=_retry_profile)
                    if _cooling:
                        _profile_label = _retry_profile.get('label') or 'Standard'
                        logger.info(
                            f"[Auto-Wishlist] {len(_cooling)} track(s) cooling down after "
                            f"repeated failures ({_profile_label} retry profile) — "
                            f"skipped this cycle")
                        runtime.update_automation_progress(
                            automation_id, log_line=(
                                f'{len(_cooling)} repeatedly-failing track(s) on backoff '
                                f'cooldown ({_profile_label} profile) — retried later '
                                f'automatically'),
                            log_type='info')

                # A playlist run must cover every one of its tracks in this
                # invocation. The timer retains its alternating category cycle.
                current_cycle = 'playlist' if scoped else (fixed_category or get_wishlist_cycle(
                    lambda: music_database
                ))
                if not scoped and not fixed_category and _backoff:
                    _turn = pick_wishlist_turn(
                        current_cycle, turn_candidates(wishlist_tracks, automation_id, release_filter))
                    if _turn != current_cycle:
                        logger.info(
                            f"[Auto-Wishlist] {current_cycle} turn holds only retries while "
                            f"{_turn} has never-tried tracks: playing {_turn} this cycle "
                            f"({_deferred_turns.get(current_cycle, 0)}/{RETRY_ONLY_TURNS_DEFERRED} "
                            f"turns deferred)")
                        current_cycle = _turn
                filtered_tracks = wishlist_tracks
                if not scoped:
                    filtered_tracks, _ = filter_wishlist_tracks_by_category(
                        wishlist_tracks, current_cycle
                    )
                if not scoped and automation_id is not None:
                    # the release types a scheduled run retries (#2685): the
                    # rest stay wished, unsearched and uncounted
                    from core.settings import config_manager as _cfg
                    from core.wishlist import release_filter as _rf
                    filtered_tracks, _left_out = _rf.split(
                        filtered_tracks, _rf.rules_for(_cfg, release_filter))
                    if _left_out:
                        _said = ', '.join(f'{n} {why}' for why, n in sorted(_left_out.items()))
                        logger.info(f"[Auto-Wishlist] Release types this run skips: {_said}")
                        runtime.update_automation_progress(
                            automation_id, log_line=f'Skipped by release type: {_said}', log_type='info')
                if not scoped and not fixed_category and _backoff:
                    _all = len(filtered_tracks)
                    filtered_tracks = hold_retries_behind_fresh(current_cycle, filtered_tracks)
                    if len(filtered_tracks) < _all:
                        logger.info(
                            f"[Auto-Wishlist] {current_cycle} turn: {sum(map(_never_tried, filtered_tracks))} "
                            f"never-tried track(s) and the {RETRIES_PER_CONTESTED_TURN} least-tried retries "
                            f"play, {_all - len(filtered_tracks)} retries wait "
                            f"({_held_retry_turns.get(current_cycle, 0)}/{RETRY_ONLY_TURNS_DEFERRED} turns held)")
                    _waiting, _ = filter_wishlist_tracks_by_category(
                        turn_candidates(wishlist_tracks, automation_id, release_filter),
                        'singles' if current_cycle == 'albums' else 'albums')
                    _all = len(filtered_tracks)
                    filtered_tracks = cap_retries_while_fresh_waits(filtered_tracks, _waiting)
                    if len(filtered_tracks) < _all:
                        logger.info(
                            f"[Auto-Wishlist] {current_cycle} turn: {_all - len(filtered_tracks)} more "
                            f"retries wait (at most {RETRIES_PER_CONTESTED_TURN} a turn while the other "
                            "category has never-tried tracks)")

                logger.info(f"[Auto-Wishlist] Current cycle: {current_cycle}")
                logger.info(f"[Auto-Wishlist] Filtered {len(filtered_tracks)}/{len(wishlist_tracks)} tracks for '{current_cycle}' category")
                runtime.update_automation_progress(automation_id, progress=40, phase=f'Processing {current_cycle}',
                                                   log_line=f'Cycle: {current_cycle} — {len(filtered_tracks)} tracks to process', log_type='info')

                # If no tracks in this category, skip to next cycle immediately
                if len(filtered_tracks) == 0 and fixed_category:
                    # an action set to one category waits for its own turn:
                    # it never switches, and never moves the shared cycle
                    logger.info(f"[Auto-Wishlist] No {fixed_category} tracks to process")
                    runtime.update_automation_progress(
                        automation_id, log_line=f'No {fixed_category} tracks to process', log_type='info')
                    return
                if len(filtered_tracks) == 0 and not scoped:
                    next_cycle = 'singles' if current_cycle == 'albums' else 'albums'

                    # A SCHEDULED run can afford to wait for its next tick, but
                    # a user click must never be a silent no-op: Zombiehamser
                    # pressed "process wishlist" against 674 tracks and got no
                    # batch and "no active work" because the hidden cycle
                    # happened to sit on the empty category (#1196). One click =
                    # one real attempt, so try the other category right now.
                    _other, _ = filter_wishlist_tracks_by_category(wishlist_tracks, next_cycle)
                    # a scheduled run idles a whole tick (30 min) on an empty
                    # category, so it never hunts for retries (#1196). but when
                    # one category is reduced to retries on cooldown and the
                    # other still has never-tried tracks, that idle came every
                    # other turn: a scheduled run plays the other category's
                    # never-tried tracks instead, and only those
                    if not _is_user_initiated:
                        _other = [t for t in turn_candidates(_other, automation_id, release_filter)
                                  if _never_tried(t)]
                    if _other:
                        logger.info(
                            f"[Auto-Wishlist] No {current_cycle} tracks — "
                            f"{'user-initiated' if _is_user_initiated else 'scheduled'} run, "
                            f"switching to {next_cycle} ({len(_other)} track(s)) instead of idling")
                        set_wishlist_cycle(lambda: music_database, next_cycle)
                        current_cycle = next_cycle
                        filtered_tracks = _other
                    else:
                        logger.info(f"ℹ️ [Auto-Wishlist] No {current_cycle} tracks in wishlist, toggling cycle and scheduling next run")
                        set_wishlist_cycle(lambda: music_database, next_cycle)
                        logger.info(f"[Auto-Wishlist] Cycle toggled: {current_cycle} → {next_cycle}")
                        runtime.update_automation_progress(
                            automation_id, log_line=(
                                f'No {current_cycle} tracks this cycle — switched to '
                                f'{next_cycle} for the next run'),
                            log_type='info')
                        return

                # Use filtered tracks for processing — stamp original index
                wishlist_tracks = filtered_tracks

                # one cycle takes at most this many tracks, the least tried
                # first: the other category's turn only comes when this
                # cycle's batch is done, and a singles cycle of 6,861 tracks
                # (mostly ones that failed before) kept the albums from
                # downloading for days at ~80 attempts an hour (dec 11). the
                # rest stay in the wishlist for the next turn of this category
                if not scoped:
                    wishlist_tracks = cap_cycle_tracks(wishlist_tracks, max_tracks_per_cycle())
                    if len(wishlist_tracks) < len(filtered_tracks):
                        logger.info(f"[Auto-Wishlist] {current_cycle}: taking the {len(wishlist_tracks)} "
                                    f"least-tried of {len(filtered_tracks)} tracks this cycle")

                # A manual run is the user saying "the source is back, try
                # again". Selection already ignored backoff for these, but the
                # stored counters were left untouched, so the NEXT scheduled
                # cycle still saw retry_count=4 and sat the track out for
                # another 7 days — tracks that failed during an outage stayed
                # stranded long after it ended (#1196, Zombiehamser: 634 of 674
                # stuck at retry 3-4). Clearing the clock for the tracks this
                # run is about to attempt makes the recovery real.
                #
                # S13: the clear is scoped to the cycle-filtered tracks and to
                # each track's owning profile. The old version ran before the
                # cycle filter with profile_id=None, so one click cleared the
                # retry clock for every profile's rows — including categories
                # this cycle never attempts.
                if _is_user_initiated:
                    try:
                        _backoff_ids: dict = {}
                        for _t in wishlist_tracks:
                            _tid = (_t.get('spotify_track_id')
                                    or _t.get('track_id') or _t.get('id'))
                            if not _tid:
                                continue
                            _pid = _t.get('profile_id') or runtime.profile_id
                            _backoff_ids.setdefault(_pid, []).append(_tid)
                        _cleared = 0
                        for _pid, _ids in _backoff_ids.items():
                            _cleared += music_database.reset_wishlist_retry_backoff(
                                _ids, profile_id=_pid)
                        if _cleared:
                            logger.info(
                                f"[Auto-Wishlist] Manual run — cleared retry backoff on "
                                f"{_cleared} previously-failing track(s)")
                    except Exception:
                        # bookkeeping must never stop the actual run
                        logger.exception("[Auto-Wishlist] Could not clear retry backoff")

                for i, track in enumerate(wishlist_tracks):
                    track['_original_index'] = i

                # Reify one "wishlist run" id (the completion handler gates the
                # once-per-run cycle toggle on it) and hand off to the SHARED
                # wishlist engine — the same code path the manual trigger uses.
                wishlist_run_id = str(uuid.uuid4())
                _track_profiles = {
                    int(t.get('_wishlist_profile_id') or runtime.profile_id) for t in wishlist_tracks
                }
                _cycle_extra = {
                    'wishlist_scope': 'playlist',
                    'toggle_wishlist_cycle': False,
                } if scoped else {FULL_RUN_KEY: True}
                if fixed_category:
                    # one category every run: the shared cycle stays where it is
                    _cycle_extra['toggle_wishlist_cycle'] = False
                _runtime_profile = runtime.profile_id
                if len(_track_profiles) == 1:
                    # one profile's tracks: dispatched under THAT profile, which
                    # is also the library they land in (#1199) -- not under
                    # whichever profile the runtime was built for
                    runtime.profile_id = next(iter(_track_profiles))
                if len(_track_profiles) > 1:
                    # A6: tracks in this playlist scope span more than one
                    # wishlist profile. _run_wishlist_cycle stamps every batch
                    # it creates with the single runtime.profile_id in effect
                    # at call time, so each profile's tracks get their own
                    # cycle run (own batches, own profile_id, own quality
                    # settings) instead of merging into one dispatch that
                    # would land entirely under whichever profile
                    # runtime.profile_id last happened to be.
                    grouped_by_profile: Dict[int, list] = {}
                    for track in wishlist_tracks:
                        group_id = int(track.get('_wishlist_profile_id') or runtime.profile_id)
                        grouped_by_profile.setdefault(group_id, []).append(track)
                    _cycle_result = {'submitted': [], 'album_batches': 0, 'residual_count': 0}
                    for group_profile_id, group_tracks in grouped_by_profile.items():
                        runtime.profile_id = group_profile_id
                        group_result = _run_wishlist_cycle(
                            runtime,
                            playlist_id=playlist_id,
                            cycle=current_cycle,
                            tracks=group_tracks,
                            run_id=wishlist_run_id,
                            auto_initiated=True,
                            batch_extra_fields=_cycle_extra,
                        )
                        _cycle_result['submitted'].extend(group_result.get('submitted') or [])
                        _cycle_result['album_batches'] += group_result['album_batches']
                        _cycle_result['residual_count'] += group_result['residual_count']
                else:
                    _cycle_result = _run_wishlist_cycle(
                        runtime,
                        playlist_id=playlist_id,
                        cycle=current_cycle,
                        tracks=wishlist_tracks,
                        run_id=wishlist_run_id,
                        auto_initiated=True,
                        batch_extra_fields=_cycle_extra,
                    )
                runtime.profile_id = _runtime_profile

                _summary_parts: list[str] = []
                if _cycle_result['album_batches']:
                    _summary_parts.append(f"{_cycle_result['album_batches']} album batch(es)")
                if _cycle_result['residual_count']:
                    _summary_parts.append(f"{_cycle_result['residual_count']} per-track")
                _summary_text = ', '.join(_summary_parts) or 'no batches'
                runtime.update_automation_progress(
                    automation_id, progress=50,
                    phase=f'Downloading {len(wishlist_tracks)} tracks',
                    log_line=f'Started: {_summary_text} for cycle {current_cycle}',
                    log_type='success',
                )

    except Exception as e:
        logger.error(f"Error in automatic wishlist processing: {e}")
        import traceback

        traceback.print_exc()
        runtime.update_automation_progress(automation_id, log_line=f'Error: {str(e)}', log_type='error')
        raise


# jadux's stall: every DB-update completion fires a cleanup, and on a big
# wishlist (3450 tracks) one pass takes HOURS (per-track fuzzy matching), so
# they stacked until every worker of the shared pool was grinding cleanups and
# completed downloads queued behind them forever. One cleanup at a time —
# a request that arrives while one is running is SKIPPED (the next DB update
# will fire another against fresher state; nothing is lost by not stacking).
#
# #2625: the button and the after-update run share this guard (a manual run
# used to stack on an automatic one), and both are bounded: one run checks
# the rows checked longest ago inside the owned-sweep time and row limits,
# so the rest roll to the next update or click. a whole pass on a 6k
# wishlist took hours and starved every other writer.
_auto_cleanup_lock = threading.Lock()
_auto_cleanup_running = False


def _claim_cleanup() -> bool:
    global _auto_cleanup_running
    with _auto_cleanup_lock:
        if _auto_cleanup_running:
            return False
        _auto_cleanup_running = True
        return True


def _release_cleanup() -> None:
    global _auto_cleanup_running
    with _auto_cleanup_lock:
        _auto_cleanup_running = False


def _bounded_sweep_kwargs() -> dict:
    """one bounded pass: every row is due (recheck 0, the library just
    changed), never-checked first then oldest, inside the owned-sweep limits"""
    budget_s, max_rows, _recheck_s = owned_sweep_limits()
    return {'incremental': True, 'time_budget_s': budget_s, 'max_rows': max_rows,
            'recheck_after_s': 0.0}


def automatic_wishlist_cleanup_after_db_update(
    *,
    wishlist_service=None,
    profiles_database=None,
    music_database=None,
    active_server: str | None = None,
    logger=logger,
) -> int:
    """Remove wishlist entries that already exist in the library after a DB update.

    Overlap-guarded: only one cleanup runs at a time; concurrent requests are
    skipped (returning 0), never queued."""
    if not _claim_cleanup():
        logger.info("[Auto Cleanup] Previous cleanup still running, skipping this one")
        return 0
    try:
        return _automatic_wishlist_cleanup_inner(
            wishlist_service=wishlist_service,
            profiles_database=profiles_database,
            music_database=music_database,
            active_server=active_server,
            logger=logger,
        )
    finally:
        _release_cleanup()


def _automatic_wishlist_cleanup_inner(
    *,
    wishlist_service=None,
    profiles_database=None,
    music_database=None,
    active_server: str | None = None,
    logger=logger,
) -> int:
    try:
        from core.settings import config_manager
        from database.music_database import MusicDatabase, get_database

        wishlist_service = wishlist_service or get_wishlist_service()
        profiles_database = profiles_database or get_database()
        music_database = music_database or MusicDatabase()
        active_server = active_server or config_manager.get_active_media_server()

        logger.info("[Auto Cleanup] Starting automatic wishlist cleanup after database update...")

        all_profiles = profiles_database.get_all_profiles()
        wishlist_tracks = []
        for profile in all_profiles:
            wishlist_tracks.extend(_rows_for_sweep(wishlist_service, profile["id"]))

        if not wishlist_tracks:
            logger.warning("[Auto Cleanup] No tracks in wishlist to clean up")
            return 0

        logger.info(f"[Auto Cleanup] Found {len(wishlist_tracks)} tracks in wishlist")

        removed_count = remove_tracks_already_in_library(
            wishlist_service,
            profiles_database,
            music_database,
            active_server,
            logger=logger,
            log_prefix="[Auto Cleanup]",
            **_bounded_sweep_kwargs(),
        )

        logger.info(f"[Auto Cleanup] Completed automatic cleanup: {removed_count} tracks removed from wishlist")
        return removed_count

    except Exception as e:
        logger.error(f"[Auto Cleanup] Error in automatic wishlist cleanup: {e}")
        import traceback

        traceback.print_exc()
        return 0


__all__ = [
    "remove_completed_tracks_from_wishlist",
    "add_cancelled_tracks_to_failed_tracks",
    "recover_uncaptured_failed_tracks",
    "build_wishlist_source_context",
    "resolve_failed_track_requeue_provenance",
    "finalize_auto_wishlist_completion",
    "automatic_wishlist_cleanup_after_db_update",
    "WishlistAutoProcessingRuntime",
    "WishlistManualDownloadRuntime",
    "process_wishlist_automatically",
    "start_direct_track_download_batch",
    "start_manual_wishlist_download_batch",
    "cleanup_wishlist_against_library",
    "remove_tracks_already_in_library",
]
