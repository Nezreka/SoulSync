"""Per-task download worker.

Runs as a background thread (one per task) that:
1. Tries source-reuse (use the batch's last good slskd peer if available)
2. Tries staging-match (file already in staging folder, no download needed)
3. Generates smart search queries via the matching engine + legacy fallbacks
4. Iterates queries sequentially against the soulseek client
5. For each query: validates results, attempts download with fallback candidates
6. If hybrid mode: falls back to remaining configured sources
7. On total failure: marks task not_found + records search diagnostics
8. On any uncaught exception: marks failed + emergency worker-slot recovery

Lifted verbatim from web_server.py's `_download_track_worker`. The helpers
this calls into (try_source_reuse, store_batch_source, try_staging_match,
get_valid_candidates, attempt_download_with_candidates, on_download_completed,
recover_worker_slot) are passed via `TaskWorkerDeps` since each is itself
a large web_server.py helper that will get its own lift in subsequent PRs.
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from typing import Any, Callable, Optional

from core.runtime_state import download_batches, download_tasks, tasks_lock
from core.spotify_client import Track as SpotifyTrack
from core.download_plugins.types import track_candidates
from utils.logging_config import get_logger
from utils.log_context import with_job

# Must live under the soulsync.* namespace — handlers only attach there. The
# old bare getLogger(__name__) ("core.downloads.task_worker") had no handler,
# so the entire [Modal Worker] story — search queries, retry walks, candidate
# decisions — never reached app.log.
logger = get_logger("downloads.task_worker")


def _notify_acquisition_retry_exhausted(track_info: Any, error: str) -> bool:
    """Notify persistent Acquisition state; ordinary tasks are a no-op."""
    if not isinstance(track_info, dict):
        return False
    try:
        from core.acquisition.pipeline_callback import (
            notify_pipeline_retry_exhausted,
        )
        return notify_pipeline_retry_exhausted(track_info, error=error)
    except Exception:
        logger.exception(
            "[Modal Worker] Could not persist Acquisition retry exhaustion")
        return False


def _resolve_worker_source(username):
    """Logical source bucket for a candidate's username (Soulseek peers all
    collapse to 'soulseek'; streaming sources keep their name). Mirrors the
    monitor's resolver — imported lazily to avoid an import cycle."""
    try:
        from core.downloads.monitor import _resolve_download_source
        return _resolve_download_source(username)
    except Exception:
        return 'soulseek'


def _blocked_sources(task_id) -> list:
    """the cooled sources that had this track this run and could not start
    it (#2414), in the order they were met"""
    with tasks_lock:
        return list((download_tasks.get(task_id) or {}).get('_cooldown_blocked') or ())


def _source_blocked(task_id, source) -> bool:
    from core.downloads.source_cooldown import canonical
    name = canonical(source)
    return bool(name) and name in _blocked_sources(task_id)


def _holding_for_cooled(task_id) -> bool:
    """best-quality mode held out for a better file on a cooling source"""
    with tasks_lock:
        return (download_tasks.get(task_id) or {}).get('_cooldown_hold') is not None


def _single_source_cooling(deps, task_id) -> bool:
    """single-source mode and that one source is the cooled one that had it"""
    mode = str(getattr(deps.download_orchestrator, 'mode', '') or '').lower()
    return mode != 'hybrid' and _source_blocked(task_id, mode)


def _cand_user_file(candidate):
    """Read (username, filename) from a candidate that may be a TrackResult
    object or a plain dict (tests / cached raw rows)."""
    if isinstance(candidate, dict):
        return candidate.get('username'), candidate.get('filename')
    return getattr(candidate, 'username', None), getattr(candidate, 'filename', None)


def _youtube_ytsearch_fallback(deps, query, track, tracks_result, profile_id=None):
    """ytsearch after a YouTube Music catalog batch that the matcher rejected.

    Catalog ``filter=songs`` misses remixes/lives that only exist as videos.
    One extra YouTube search. Skipped when this result set was not a catalog
    batch (empty catalog already fell through to ytsearch inside search()).
    """
    if not any(
        getattr(t, 'username', None) == 'youtube'
        and (getattr(t, '_source_metadata', None) or {}).get('catalog')
        for t in (tracks_result or [])
    ):
        return None
    orch = getattr(deps, 'download_orchestrator', None)
    if orch is None or not hasattr(orch, 'client'):
        return None
    try:
        youtube = orch.client('youtube')
    except Exception:
        return None
    if youtube is None or not hasattr(youtube, 'search'):
        return None
    try:
        extra, _ = deps.run_async(youtube.search(query, timeout=30, use_catalog=False))
    except TypeError:
        extra, _ = deps.run_async(youtube.search(query, timeout=30))
    except Exception as e:
        logger.debug("YouTube ytsearch fallback skipped: %s", e)
        return None
    if not extra:
        return None
    logger.info(
        "YouTube catalog missed the matcher; ytsearch returned %d rows",
        len(extra),
    )
    return deps.get_valid_candidates(extra, track, query, profile_id) or None


def _hybrid_source_order(orch) -> list:
    """the hybrid source order, most wanted first."""
    order = list(getattr(orch, 'hybrid_order', None) or [])
    if not order:
        primary = getattr(orch, 'hybrid_primary', 'soulseek')
        secondary = getattr(orch, 'hybrid_secondary', '')
        order = [primary, secondary] if secondary and secondary != primary else [primary]
    return order


def _source_key(orch, name) -> str:
    """one spelling per source, so 'deezer_dl' and 'deezer' count as one."""
    try:
        norm = getattr(orch, '_normalize_source_name', None)
        canon = norm(name) if callable(norm) else None
    except Exception:
        canon = None
    return str(canon or name or '').lower()


def _primary_only_exclusions(orch, exclude):
    """(primary, exclude) for one query in hybrid priority mode (#2330).

    search_with_fallback runs the whole chain per query, so when soulseek
    found nothing for query 1, youtube got query 1 and its download started
    before soulseek ever saw queries 2..n. the query loop searches only the
    first usable source now. the hybrid fallback after the loop gives every
    later source all the queries. primary is None when nothing could be
    picked, and the exclusions come back unchanged (the old chain search)."""
    exclude = list(exclude or [])
    try:
        blocked = {str(s).lower() for s in exclude if s}
        order = _hybrid_source_order(orch)
        primary = None
        for name in order:
            if not name or str(name).lower() in blocked:
                continue
            client = orch.client(name)
            if not client:
                continue
            if hasattr(client, 'is_configured') and not client.is_configured():
                continue
            primary = name
            break
        if primary is None:
            return None, exclude
        primary_key = _source_key(orch, primary)
        rest = [n for n in order
                if n and str(n).lower() not in blocked
                and _source_key(orch, n) != primary_key]
        chain = getattr(orch, '_resolve_source_chain', None)
        if callable(chain):
            for n in chain() or []:
                if (n and n not in rest and str(n).lower() not in blocked
                        and _source_key(orch, n) != primary_key):
                    rest.append(n)
        return primary, exclude + rest
    except Exception as exc:
        logger.debug("[Modal Worker] primary-only hybrid pick failed: %s", exc)
        return None, exclude


async def _search_fallback_source(client, query, track_hint, profile_id, **how):
    """Direct hybrid retries carry the same identity/profile as the main search."""
    from core.downloads.track_hint import track_hint_context
    from core.quality.source_map import quality_profile_context

    with track_hint_context(track_hint), quality_profile_context(profile_id):
        return await client.search(query, timeout=20, **how)


class _SoulseekSilence:
    """whether Soulseek was asked for this song and nobody had a word for any of
    the queries (#3212)"""

    def __init__(self):
        self.asked = self.answers = 0

    def heard(self, results) -> None:
        self.asked += 1
        self.answers += sum(1 for r in results or ()
                            if _resolve_worker_source(getattr(r, 'username', '')) == 'soulseek')

    def __bool__(self) -> bool:
        return self.asked > 0 and not self.answers


def _asks_soulseek(orch, excluded) -> bool:
    """does a search through the orchestrator reach Soulseek"""
    try:
        mode = getattr(orch, 'mode', '')
        if mode != 'hybrid':
            return mode == 'soulseek'
        return 'soulseek' not in {str(s).lower() for s in excluded or ()} and any(
            _source_key(orch, name) == 'soulseek' for name in _hybrid_source_order(orch))
    except Exception as exc:  # noqa: BLE001 - then the extra search isn't made
        logger.debug("[Modal Worker] could not tell whether soulseek was asked: %s", exc)
        return False


def _candidate_ordering(track_info: Optional[dict] = None):
    """Return ``(quality_first, targets)`` for the active search mode + toggle.

    The candidate walk is ordered by the user's profile quality rank
    (best→worst) instead of confidence-first when EITHER:
      - best-quality search mode is active (always quality-first), OR
      - priority mode and the ``rank_candidates_by_quality`` toggle is on
        (opt-in; default off keeps the byte-for-byte confidence-first walk).

    When ``track_info`` carries its own ``quality_profile_id`` (a wishlist row
    — see ``add_to_wishlist``/``core/downloads/master.py``), THAT profile's
    search_mode/rank_candidates_by_quality/ranked_targets are used instead of
    the global default, so per-item profile assignment actually changes
    download-time candidate ordering. Falls back to the global profile when
    absent (manual downloads, staging imports — unaffected).

    Quality-first ordering also makes the version-mismatch force-import pick
    the highest-quality candidate, because that fallback accepts the
    first-tried (= best-ordered) quarantined entry.

    Fails closed to confidence-first ordering on any error so a profile/DB
    hiccup never blocks a download. See
    docs/superpowers/specs/2026-06-14-best-quality-search-mode-design.md.
    """
    try:
        from core.quality.selection import targets_from_profile, load_profile_by_id

        profile_id = track_info.get('quality_profile_id') if track_info else None
        profile = load_profile_by_id(profile_id)
        if profile.get('search_mode') == 'best_quality' or profile.get('rank_candidates_by_quality'):
            targets, _ = targets_from_profile(profile)
            return True, targets
    except Exception as exc:
        logger.debug("[Modal Worker] quality ordering unavailable: %s", exc)
    return False, None


# a task keeps the candidates it found for a retry until its whole batch is
# cleaned up. a popular track can pass hundreds of peers' copies, and a long
# residual batch kept every one for every finished task (#2242). a retry walks
# a handful at most; the best fifty are plenty
CACHED_CANDIDATES_KEPT = 50


def _seed_from_preflight_pool(task_id, batch_id, track):
    """A quarantine retry with nothing cached of its own takes its candidates
    from what the batch's album search already found: the other files in the
    same folder, other peers' copies. An album-bundle track never searched on
    its own, so its retry went straight to fresh queries that found nothing,
    while the right cut sat in the folder it came from (#2001)."""
    from core.downloads.soulseek_identity import _duration_fit, match_track
    with tasks_lock:
        task = download_tasks.get(task_id)
        batch = download_batches.get(batch_id) or {}
        if not task or task.get('cached_candidates'):
            return
        pool = list(batch.get('preflight_pool') or [])
    if not pool:
        return
    target = {'name': getattr(track, 'name', ''), 'artists': list(getattr(track, 'artists', None) or []),
              'duration_ms': getattr(track, 'duration_ms', None)}
    fits = [c for c in pool if match_track(target, c).matches]
    fits.sort(key=lambda c: _duration_fit(target, c))
    if not fits:
        return
    # the album search never scored these: the identity check above is their
    # evidence. without a confidence the download path crashed on its log line
    # and every retry failed ("'TrackResult' object has no attribute
    # 'confidence'")
    for candidate in fits:
        if getattr(candidate, 'confidence', None) is None:
            try:
                candidate.confidence = 0.9
            except AttributeError:
                pass
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is not None and not task.get('cached_candidates'):
            task['cached_candidates'] = fits[:CACHED_CANDIDATES_KEPT]
    logger.info("[Modal Worker] Retry: %d candidate(s) from the album search for task %s",
                min(len(fits), 50), task_id)


def _try_cached_candidates(task_id, batch_id, track, deps):
    """Retry fast path: attempt the already-found candidates before searching.

    Quarantine retries reuse candidates because the connection worked and only
    the content was bad. Slow-transfer retries do the same, but retain the best
    crawling source at the end as a last resort. Returns True if a download was
    started; False to fall through to a fresh search.
    """
    with tasks_lock:
        task = download_tasks.get(task_id)
        if not task:
            return False
        cached = list(task.get('cached_candidates') or [])
        used = set(task.get('used_sources') or ())
        exhausted = {str(s).lower() for s in (task.get('exhausted_download_sources') or ())}
        slow_fallback_key = task.get('_slow_fallback_source_key')
        task_track_info = task.get('track_info')
        used_release_sources = set(task.get('used_release_sources') or ())

    from core.download_plugins.release_identity import release_sources, candidate_endpoint_id
    remaining = []
    slow_fallback = None
    for c in cached:
        uname, fname = _cand_user_file(c)
        if not uname or not fname:
            continue
        source_key = f"{uname}_{fname}"
        if not any(
                f'{_cand_user_file(s)[0]}_{_cand_user_file(s)[1]}' not in used
                and candidate_endpoint_id(s) not in used_release_sources
                for s in release_sources(c)):
            if source_key == slow_fallback_key:
                slow_fallback = c
            continue
        if _resolve_worker_source(uname).lower() in exhausted:
            continue
        remaining.append(c)

    # The hybrid chain may have moved on from Soulseek altogether since the
    # slow source was retained; an exhausted source is not a last resort.
    if slow_fallback is not None and _resolve_worker_source(
            _cand_user_file(slow_fallback)[0]).lower() not in exhausted:
        remaining.append(slow_fallback)

    if not remaining:
        return False

    logger.info(
        f"[Modal Worker] Retry: trying {len(remaining)} cached "
        f"candidate(s) before re-searching (task {task_id})"
    )
    _qf, _qt = _candidate_ordering(task_track_info)
    return deps.attempt_download_with_candidates(
        task_id, remaining, track, batch_id, quality_first=_qf, quality_targets=_qt,
    )


def _try_source_video(task_id, batch_id, track, deps):
    """a song from a YouTube playlist that no catalogue knows: its own video
    first (#2306). True when a download started; False to search as usual
    (not a stub, no video known, YouTube not set up, or the video failed)."""
    from core.downloads import source_video
    with tasks_lock:
        task = download_tasks.get(task_id) or {}
        track_info = task.get('track_info')
        tried = bool(task.get('_source_video_tried'))
        if task:
            task['_source_video_tried'] = True
    if tried or not source_video.stub_id_of(track_info):
        return False
    client = source_video.youtube_client(deps)
    if client is None:
        return False
    db = None
    try:
        from database.music_database import get_database
        db = get_database()
    except Exception:  # noqa: BLE001
        db = None
    video_id = source_video.video_id_for(track_info, db)
    if not video_id:
        return False
    logger.info(f"[Modal Worker] '{getattr(track, 'name', '')}' is a YouTube playlist's own song: "
                f"taking its video {video_id} before searching (task {task_id})")
    try:
        return bool(deps.attempt_download_with_candidates(
            task_id, [source_video.candidate_for(video_id, track_info)], track, batch_id))
    except Exception as e:  # noqa: BLE001 - the usual search still runs
        logger.info(f"[Modal Worker] the playlist's own video failed for task {task_id}: {e}")
        return False


def _try_friend_copy(task_id, batch_id, track, deps):
    """a song picked at a friend's server, and they said yes: their copy first
    (core/friends/copies_filing.py). True when it started, else search as usual"""
    with tasks_lock:
        task = download_tasks.get(task_id) or {}
        track_info = task.get('track_info')
        tried = bool(task.get('_friend_copy_tried'))
        if task:
            task['_friend_copy_tried'] = True
    if tried:
        return False
    try:
        from core.friends.copies_filing import pinned_candidate
        candidate = pinned_candidate(track_info)
        return candidate is not None and bool(deps.attempt_download_with_candidates(
            task_id, [candidate], track, batch_id))
    except Exception as e:  # noqa: BLE001 - the usual search still runs
        logger.info(f"[Modal Worker] the friend's copy failed for task {task_id}: {e}")
        return False


def _private_album_bundle_staging_miss_reason(batch_id: Optional[str], deps: Any) -> Optional[str]:
    """Return a user-facing miss reason when per-track search should stop.

    Torrent / usenet album batches first download one private staged release,
    then each track claims the matching staged file. If that claim fails after
    the release is already staged, falling through to the normal per-track
    search only retries release-level sources N times and can keep re-adding
    the same torrent/NZB. For those two sources we treat the staged release as
    authoritative for this pass.

    Soulseek is deliberately NOT short-circuited. A Soulseek album bundle stages
    whichever single folder scored best, and ``album_bundle_partial`` only
    reflects whether the files found IN that folder downloaded — not whether the
    folder actually contained every track the album needs. So a track the album
    needs but that wasn't in the chosen folder would otherwise be marked
    not_found with no fallback (#743). Unlike torrent/usenet, Soulseek per-track
    search is a genuine per-file network search — it doesn't re-add a release —
    so letting these misses fall through to the normal per-track flow (and, in
    hybrid mode, onward to the next source) is correct and cheap.
    """
    if not batch_id:
        return None

    batch = download_batches.get(batch_id)
    if not isinstance(batch, dict):
        return None

    source = (batch.get('album_bundle_source') or '').lower()
    mode = (getattr(deps.download_orchestrator, 'mode', '') or '').lower()
    hybrid_first = ''
    if mode == 'hybrid':
        order = getattr(deps.download_orchestrator, 'hybrid_order', None) or []
        if order:
            hybrid_first = str(order[0] or '').lower()
        else:
            hybrid_first = str(getattr(deps.download_orchestrator, 'hybrid_primary', '') or '').lower()
    if (
        batch.get('album_bundle_private_staging')
        and batch.get('album_bundle_state') == 'staged'
        and not batch.get('album_bundle_partial')
        and source in ('torrent', 'usenet')
        and (mode == source or (mode == 'hybrid' and hybrid_first == source))
    ):
        return f'Track was not found in the staged {source} album release'

    return None


@dataclass
class TaskWorkerDeps:
    """Bundle of cross-cutting deps the per-task download worker needs."""
    download_orchestrator: Any
    matching_engine: Any
    run_async: Callable
    try_source_reuse: Callable                    # (task_id, batch_id, track) -> bool
    store_batch_source: Callable                  # (batch_id, username, filename) -> None
    try_staging_match: Callable                   # (task_id, batch_id, track) -> bool
    get_valid_candidates: Callable                # (results, spotify_track, query, profile_id=None) -> list
    attempt_download_with_candidates: Callable    # (task_id, candidates, track, batch_id) -> bool
    on_download_completed: Callable               # (batch_id, task_id, success) -> None
    recover_worker_slot: Callable                 # (batch_id, task_id) -> None
    try_version_mismatch_fallback: Optional[Callable] = None  # (title, artist, task_id, batch_id) -> bool
    # (results, spotify_track, query, profile_id=None) -> [(row, Decision)]. When
    # set, the worker keeps why each hit was taken or passed over (decision_log).
    evaluate_candidates: Optional[Callable] = None
    try_waiting_file: Optional[Callable] = None   # (task_id, batch_id, track) -> bool, waiting_file.py


def _judge(deps, results, track, query, profile_id, pool):
    """get_valid_candidates, keeping every Decision in ``pool`` when the deps
    can explain. The accepted rows are the same list either way."""
    evaluate = getattr(deps, 'evaluate_candidates', None)
    if evaluate is None:
        return deps.get_valid_candidates(results, track, query, profile_id)
    pairs = evaluate(results, track, query, profile_id)
    pool.extend(pairs)
    return [row for row, decision in pairs if decision.accepted]


def _attempt_with_tier_fallthrough(deps, task_id, batch_id, track, results, candidates,
                                   query, profile_id, pool, *, quality_first, quality_targets):
    """Attempt *candidates*, then the lower quality tiers of the same *results*.

    The quality filter only hands back the best tier present, so one dead peer
    on that tier used to shadow every other file in the result set: a lone
    unreachable MP3 320 hid five good FLACs and the track went not_found (#1304).
    When nothing in the winning tier starts, re-judge the results without the
    rows already offered, which lets the next tier win. Same filter, same
    profile, so nothing below the user's ladder gets in that a fresh search
    with those rows wouldn't have let in. Each pass offers at least one new
    row, so this ends.
    """
    offered = set()
    while True:
        if deps.attempt_download_with_candidates(
            task_id, candidates, track, batch_id,
            quality_first=quality_first, quality_targets=quality_targets,
        ):
            return True
        offered.update(_cand_user_file(c) for c in candidates)
        with tasks_lock:
            task = download_tasks.get(task_id)
            if not task or task.get('status') == 'cancelled':
                return False
            if quality_first and task.get('_cooldown_hold') is not None:
                # the best file waits on a cooling source (#2414): a lower
                # tier is exactly what best-quality mode must not take
                return False
            used = set(task.get('used_sources') or ())
        remaining = [r for r in (results or [])
                     if _cand_user_file(r) not in offered
                     and '{}_{}'.format(*_cand_user_file(r)) not in used]
        if not remaining:
            return False
        candidates = [c for c in _judge(deps, remaining, track, query, profile_id, pool)
                      if _cand_user_file(c) not in offered]
        if not candidates:
            return False
        logger.info(f"[Modal Worker] Nothing in the top quality tier started, "
                    f"trying {len(candidates)} candidate(s) from the next tier (task {task_id})")
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['cached_candidates'] = candidates[:CACHED_CANDIDATES_KEPT]


def _record_decision(deps, task_id, pool, outcome, track, profile_id, merge=False,
                   provenance=None):
    if getattr(deps, 'evaluate_candidates', None) is None:
        return
    from core.downloads import decision_log
    decision_log.record(task_id, pool, outcome=outcome, track=track,
                        quality_profile_id=profile_id, merge=merge,
                        provenance=provenance)


# A sibling may only be skipped against once it has actually OBTAINED the file
# AND finished with it. 'searching'/'downloading' is a promise, not a file, and
# 'post_processing' is only a file on disk — the integrity, quality and AcoustID
# gates that run after it can still quarantine, requeue or fail that owner. A
# task that stood down against either is stranded with nothing and no retry
# (L2-003), so only genuinely terminal, successful owners count.
_SIBLING_OWNED_STATUSES = frozenset({'completed', 'already_owned'})


def _dedup_provider_identity(track_info: Any) -> Optional[tuple]:
    """``(namespace, id)`` naming the exact recording, or ``None``.

    Metadata alone cannot tell a remaster from its original — same title, same
    artist, same album title, different recording. When both sides carry an id
    in the SAME namespace it is authoritative in both directions: equal ids are
    the same recording, different ids are not.
    """
    from core.downloads.origin import _parse_source_info

    if not isinstance(track_info, dict):
        return None
    source_info = _parse_source_info(track_info.get('source_info'))
    lib2_id = source_info.get('lib2_track_id') or track_info.get('lib2_track_id')
    if lib2_id not in (None, ''):
        return ('lib2', str(lib2_id))
    source = str(source_info.get('source') or track_info.get('source') or '').strip().lower()
    provider_id = (track_info.get('provider_track_id')
                   or source_info.get('track_id')
                   or track_info.get('id'))
    if source and provider_id not in (None, ''):
        return (source, str(provider_id))
    return None


def _dedup_profile_id(track_info: Any) -> Optional[int]:
    """The quality profile this request was made under, if it declared one."""
    from core.downloads.origin import _parse_source_info

    if not isinstance(track_info, dict):
        return None
    raw = track_info.get('quality_profile_id')
    if raw in (None, ''):
        raw = _parse_source_info(track_info.get('source_info')).get('quality_profile_id')
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _dedup_int(track_info: Any, key: str) -> Optional[int]:
    if not isinstance(track_info, dict):
        return None
    raw = track_info.get(key)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _same_recording(mine: Any, theirs: Any) -> bool:
    """Do these two ``track_info`` payloads name the same recording?

    Provider identity decides when both sides speak the same namespace. Only
    when they don't do we fall back to metadata, and then the title/artist/album
    triple has to be backed by duration and disc/track agreement — the triple on
    its own conflates every alternate take of a song.
    """
    from core.downloads.status import track_info_identity
    from core.wishlist.soundcloud_exact import exact_id_of, is_exact_track

    # an exact SoundCloud upload is only ever itself
    if is_exact_track(mine) != is_exact_track(theirs):
        return False
    if is_exact_track(mine):
        return exact_id_of(mine) == exact_id_of(theirs)

    mine_id = _dedup_provider_identity(mine)
    theirs_id = _dedup_provider_identity(theirs)
    if mine_id and theirs_id and mine_id[0] == theirs_id[0]:
        return mine_id[1] == theirs_id[1]

    # Both sides go through track_info_identity, so the artist normalisation is
    # identical. Building one side out of the SpotifyTrack's first artist only
    # (as this used to) made every collaboration credit a false negative.
    if track_info_identity(mine) != track_info_identity(theirs):
        return False

    # another length is a different recording (radio edit, live version,
    # extended mix) and must not be deduped away
    from core.matching.recording_length import durations_compatible
    if not durations_compatible(_dedup_int(mine, 'duration_ms'), _dedup_int(theirs, 'duration_ms')):
        return False

    for key in ('disc_number', 'track_number'):
        a, b = _dedup_int(mine, key), _dedup_int(theirs, key)
        if a and b and a != b:
            return False
    return True


def _find_owning_sibling(task_id: str, track: SpotifyTrack):
    """The task in ANOTHER batch that already owns this exact recording.

    Returns ``(other_task_id, other_task)``, or ``(None, None)``.

    Two concurrently-running batches routinely contain the same song (a
    playlist and the artist's album, two playlists sharing a hit). Both used to
    download and import it; the second import lands as "already owned" and
    leaves a second Completed row with no AcoustID badge, which reads as a
    failure.

    CROSS-batch only, deliberately. A task with no batch is a one-off the user
    asked for by hand — a re-download to get a better rip, say — and silently
    turning that into "you already have it" would take away an action they
    explicitly took. Within one batch the queue is the caller's own list, so a
    repeat there is also their choice.

    Three things must hold before we stand a task down (L2-003): the sibling has
    to name the SAME recording (``_same_recording``), it has to have finished
    successfully with a file to show for it, and it has to have been fetched
    under the same quality profile — otherwise a deliberate upgrade request
    silently inherits the low-quality copy it was meant to replace.
    """
    with tasks_lock:
        own = download_tasks.get(task_id) or {}
        own_batch = own.get('batch_id')
        if not own_batch:
            return None, None
        # a forced re-download or an upgrade asked for a new copy on purpose.
        # another batch's copy is the one it's meant to replace.
        if (download_batches.get(own_batch) or {}).get('force_download_all'):
            return None, None
        from core.imports.upgrade_intent import CONTEXT_KEY as _UPGRADE_INTENT_KEY
        if own.get(_UPGRADE_INTENT_KEY):
            return None, None
        mine = own.get('track_info')
        if not isinstance(mine, dict):
            mine = {
                'name': getattr(track, 'name', ''),
                'artists': list(getattr(track, 'artists', None) or []),
                'album': getattr(track, 'album', ''),
                'duration_ms': getattr(track, 'duration_ms', 0),
            }
        from core.downloads.status import track_info_identity
        if not track_info_identity(mine)[0] and not _dedup_provider_identity(mine):
            # No title and no id is not an identity — it would match every other
            # untitled row.
            return None, None
        my_profile = _dedup_profile_id(mine)
        # A copy in someone else's library is not this library's copy (E-06):
        # the sibling has to be filling the same one.
        from core.library_scope import batch_library_owner
        my_library = batch_library_owner(download_batches.get(own_batch) or {})
        for other_id, other in download_tasks.items():
            if other_id == task_id or other.get('batch_id') == own_batch:
                continue
            if batch_library_owner(download_batches.get(other.get('batch_id')) or {}) != my_library:
                continue
            if other.get('status') not in _SIBLING_OWNED_STATUSES:
                continue
            if not (other.get('file_path') or other.get('filename')):
                # Terminal but with nothing on disk to point at — treating that
                # as ownership hands this task a success it has no file for.
                continue
            if _dedup_profile_id(other.get('track_info')) != my_profile:
                continue
            if _same_recording(mine, other.get('track_info')):
                return other_id, other
    return None, None


LOGIN_WAIT_POLL_SECONDS = 5.0


def _wait_for_soulseek_login(task_id: str, deps: Any, exclude: list) -> str:
    """Hold a task while slskd is logged out of Soulseek.

    Returns ``'search'`` (go ahead), ``'skip'`` (search without Soulseek:
    another source comes first, or the wait ran past its deadline and a
    next source exists) or ``'gone'`` (the task was cancelled or removed
    while it waited). Waiting spends no query and no retry: the task sits
    in ``searching`` with "Waiting for Soulseek login" and picks up where
    it was once slskd is back.
    """
    import time as _time
    from core import soulseek_session

    orchestrator = getattr(deps, 'download_orchestrator', None)
    while True:
        plan = soulseek_session.search_plan(orchestrator, exclude)
        with tasks_lock:
            task = download_tasks.get(task_id)
            if task is None or task.get('status') == 'cancelled':
                return 'gone'
            if plan != 'wait':
                soulseek_session.should_wait(task)   # clears a finished wait's mark
                if task.get('_soulseek_login_gave_up') and soulseek_session.is_logged_out():
                    return 'skip'
                return plan
            waiting = soulseek_session.should_wait(task)
            gave_up = bool(task.get('_soulseek_login_gave_up'))
        if not waiting:
            # past the deadline: the next source, when there is one
            mode = str(getattr(orchestrator, 'mode', '') or '').lower()
            return 'skip' if gave_up and mode == 'hybrid' else 'search'
        _time.sleep(LOGIN_WAIT_POLL_SECONDS)


@with_job("dl", lambda task_id, *a, **k: task_id, unique=False)
def download_track_worker(task_id: str, batch_id: Optional[str], deps: TaskWorkerDeps) -> None:
    """Run one task under the library its batch fills (#1199).

    Everything below asks the catalogue -- the cross-batch dedup, source reuse,
    the staging match -- and all of it has to answer for the library this file
    is going into, not for whoever happens to own the pool thread.
    """
    # a retry of a track that waited for a cooled source (#2414) runs as
    # that wait: its start may go ahead of the source's queue
    from core.downloads.source_cooldown import wait_ticket
    with tasks_lock:
        _wait_id = (download_tasks.get(task_id) or {}).get('_source_wait_id')
    with wait_ticket(_wait_id):
        if not batch_id:
            return _download_track_worker(task_id, batch_id, deps)
        from core.library_scope import batch_scope, library_scope
        with tasks_lock:
            batch = dict(download_batches.get(batch_id) or {})
        with library_scope(batch_scope(batch)):
            return _download_track_worker(task_id, batch_id, deps)


def _download_track_worker(task_id: str, batch_id: Optional[str], deps: TaskWorkerDeps) -> None:
    """Enhanced download worker that matches the GUI's exact retry logic.

    Implements sequential query retry, fallback candidates, and download
    failure retry.
    """
    try:
        # Retrieve task details from global state
        with tasks_lock:
            _task_missing = task_id not in download_tasks
            if not _task_missing:
                task = download_tasks[task_id].copy()
        if _task_missing:
            logger.warning(f"[Modal Worker] Task {task_id} not found in download_tasks")
            # The task was deleted between dispatch and this worker running (cleanup,
            # dedup, or an atomic cancel). Every OTHER worker exit frees the batch
            # slot via on_download_completed; this path must too, or the reserved
            # slot leaks — active_count stays inflated, the next queued task never
            # starts, and the batch can never reach active_count==0 to complete, so
            # it wedges in 'downloading' forever (healing loops every 30s without
            # progress; enough leaks exhaust the shared worker pool). Call it OUTSIDE
            # tasks_lock: the callback re-acquires it and tasks_lock is non-reentrant.
            # on_download_completed is idempotent (_completed_task_ids dedup), so this
            # is a no-op if the slot was already freed.
            if batch_id:
                deps.on_download_completed(batch_id, task_id, False)
            return

        # Cancellation Checkpoint 1: Before doing anything
        _cancelled_before_start = False
        _free_legacy_slot = False
        with tasks_lock:
            if task_id not in download_tasks:
                logger.info(f"[Modal Worker] Task {task_id} was deleted before starting")
                return
            if download_tasks[task_id]['status'] == 'cancelled':
                _cancelled_before_start = True
                logger.warning(f"[Modal Worker] Task {task_id} cancelled before starting")
                # V2 FIX: Don't call _on_download_completed for cancelled V2 tasks
                # V2 system handles worker slot freeing in atomic cancel function
                task_playlist_id = download_tasks[task_id].get('playlist_id')
                if task_playlist_id:
                    logger.warning(f"[Modal Worker] V2 task {task_id} cancelled - worker slot already freed by V2 system")
                elif batch_id:
                    # Legacy system - use old completion callback (fired OUTSIDE the
                    # lock below).
                    logger.warning(f"[Modal Worker] Legacy task {task_id} cancelled - using legacy completion callback")
                    _free_legacy_slot = True
        if _cancelled_before_start:
            # Free the legacy slot OUTSIDE tasks_lock: on_download_completed
            # re-acquires it, and tasks_lock is a plain non-reentrant Lock — calling
            # it in-lock deadlocked the worker WHILE HOLDING the global lock, which
            # freezes the entire download subsystem. Idempotent (_completed_task_ids
            # dedup), so it's a no-op if the slot was already freed by atomic cancel.
            if _free_legacy_slot:
                deps.on_download_completed(batch_id, task_id, False)
            return

        track_data = task['track_info']

        # One provenance per automatic worker run: every decision this run
        # records carries the same search_mode/searched_at/policy_run_id.
        from core.downloads.provenance import new_provenance
        _provenance = new_provenance('automatic')
        track_name = track_data.get('name', 'Unknown Track')

        logger.info(f"[Modal Worker] Task {task_id} starting search for track: '{track_name}'")

        # Recreate a SpotifyTrack object for the matching engine
        # Handle both string format and Spotify API format for artists
        raw_artists = track_data.get('artists', [])
        processed_artists = []
        for artist in raw_artists:
            if isinstance(artist, str):
                processed_artists.append(artist)
            elif isinstance(artist, dict) and 'name' in artist:
                processed_artists.append(artist['name'])
            else:
                processed_artists.append(str(artist))

        # Handle album field - extract name if it's a dictionary
        raw_album = track_data.get('album', '')
        if isinstance(raw_album, dict) and 'name' in raw_album:
            album_name = raw_album['name']
        elif isinstance(raw_album, str):
            album_name = raw_album
        else:
            album_name = str(raw_album)

        from core.downloads.track_hint import track_isrc
        track = SpotifyTrack(
            id=track_data.get('id', ''),
            name=track_data.get('name', ''),
            artists=processed_artists,
            album=album_name,
            duration_ms=track_data.get('duration_ms') or 0,
            popularity=track_data.get('popularity', 0),
            isrc=track_isrc(track_data),
        )
        logger.info(f"[Modal Worker] Starting download task for: {track.name} by {track.artists[0] if track.artists else 'Unknown'}")

        # An exact SoundCloud upload is that one file: everything below matches
        # by title and artist, so it takes its own path before any of it.
        from core.wishlist.soundcloud_exact import is_exact_track
        if is_exact_track(track_data):
            from core.downloads.soundcloud_exact_task import run_exact_soundcloud_task
            return run_exact_soundcloud_task(task_id, batch_id, track_data, track, deps)

        # === CROSS-BATCH DEDUP: has a sibling batch already obtained this file? ===
        _owner_id, _owner = _find_owning_sibling(task_id, track)
        if _owner_id:
            logger.info(
                "[Modal Worker] Task %s: '%s' is already owned by task %s — "
                "skipping the download instead of importing a second copy",
                task_id, track.name, _owner_id)
            with tasks_lock:
                if task_id in download_tasks:
                    _row = download_tasks[task_id]
                    _row['status'] = 'already_owned'
                    _row['_dedup_owned_by'] = _owner_id
                    # Inherit the owner's outcome. Without this the row shows a
                    # blank quality and an empty verification badge, which reads
                    # as "this one failed" for a track that is present and fine.
                    # final_file_path too: the playlist folder, its M3U and
                    # the post-download sync read it for this playlist's track
                    for _field in ('verification_status', 'quality', 'file_path',
                                   'final_file_path', 'download_source'):
                        if _owner.get(_field) is not None:
                            _row[_field] = _owner[_field]
            if batch_id:
                deps.on_download_completed(batch_id, task_id, True)
            return

        # Initialize task state tracking (like GUI's parallel_search_tracking)
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['status'] = 'searching'  # Now actively being processed
                download_tasks[task_id]['current_query_index'] = 0
                download_tasks[task_id]['current_candidate_index'] = 0
                download_tasks[task_id]['retry_count'] = 0
                download_tasks[task_id]['candidates'] = []
                # cooled sources that had the track this run (#2414), and in
                # best-quality mode how good the best of them was
                download_tasks[task_id]['_cooldown_blocked'] = []
                download_tasks[task_id].pop('_cooldown_hold', None)
                # CRITICAL: Preserve used_sources from previous retry attempts (don't reset to empty set)
                # If this is a retry, the monitor will have already marked failed sources
                if 'used_sources' not in download_tasks[task_id]:
                    download_tasks[task_id]['used_sources'] = set()
                # Else: keep existing used_sources to avoid retrying same failed hosts

        # Cached-first retry. Verified-bad and observably slow downloads both
        # already have useful candidates to walk before issuing another search,
        # and the queries that produced them need not run again. Other retry
        # paths start a new search generation.
        with tasks_lock:
            _t = download_tasks.get(task_id, {})
            is_quarantine_retry = bool(_t.pop('_quarantine_retry', False))
            cached_first = is_quarantine_retry or bool(_t.get('_slow_fallback_source_key'))
            if not cached_first:
                _t.pop('searched_queries', None)
        if is_quarantine_retry:
            try:
                _seed_from_preflight_pool(task_id, batch_id, track)
            except Exception as _seed_err:  # noqa: BLE001 - a missed seed just means a fresh search
                logger.debug("preflight pool seed failed for %s: %s", task_id, _seed_err)
        # its file may be here already, waiting for AcoustID to answer again
        waits = getattr(deps, 'try_waiting_file', None)
        if waits is not None and waits(task_id, batch_id, track):
            return
        if not cached_first and (_try_friend_copy(task_id, batch_id, track, deps)
                                 or _try_source_video(task_id, batch_id, track, deps)):
            with tasks_lock:
                used_filename = download_tasks.get(task_id, {}).get('filename')
                used_username = download_tasks.get(task_id, {}).get('username')
            if used_filename and used_username:
                deps.store_batch_source(batch_id, used_username, used_filename)
            return
        if cached_first and _try_cached_candidates(task_id, batch_id, track, deps):
            if getattr(deps, 'evaluate_candidates', None) is not None:
                from core.downloads import decision_log
                decision_log.note_retry_winner(task_id)
            with tasks_lock:
                used_filename = download_tasks.get(task_id, {}).get('filename')
                used_username = download_tasks.get(task_id, {}).get('username')
            if used_filename and used_username:
                deps.store_batch_source(batch_id, used_username, used_filename)
            return

        # === SOURCE REUSE: Check batch's last good source before searching ===
        # Retry candidates were already validated for this exact track. Walk
        # them first so a slow retry cannot be intercepted by the batch folder's
        # broader source-reuse matching.
        if deps.try_source_reuse(task_id, batch_id, track):
            # Store source for next worker (cascading reuse)
            with tasks_lock:
                used_filename = download_tasks.get(task_id, {}).get('filename')
                used_username = download_tasks.get(task_id, {}).get('username')
            if used_filename and used_username:
                deps.store_batch_source(batch_id, used_username, used_filename)
            return

        # === STAGING CHECK: Check staging folder for existing file before searching ===
        if deps.try_staging_match(task_id, batch_id, track):
            return
        staging_miss_reason = _private_album_bundle_staging_miss_reason(batch_id, deps)
        if staging_miss_reason:
            logger.warning(
                "[Modal Worker] %s for '%s'; skipping redundant per-track %s search",
                staging_miss_reason,
                track.name,
                getattr(deps.download_orchestrator, 'mode', 'release-source'),
            )
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['status'] = 'not_found'
                    download_tasks[task_id]['error_message'] = staging_miss_reason
            if batch_id:
                deps.on_download_completed(batch_id, task_id, False)
            return

        # 1. Generate multiple search queries (like GUI's generate_smart_search_queries)
        artist_name = track.artists[0] if track.artists else None
        track_name = track.name
        from core.downloads.search_queries import automatic_search_queries, linked_artist_names
        search_queries = automatic_search_queries(
            deps.matching_engine, track, linked_artist_names(artist_name))
        # Where we're about to look, for the live status payload (#1156). The
        # chain label is what the orchestrator will actually walk; the hybrid
        # fallback loop below overwrites it with the specific source it tries.
        _mode = (getattr(deps.download_orchestrator, 'mode', '') or '').lower()
        if _mode == 'hybrid':
            _order = list(getattr(deps.download_orchestrator, 'hybrid_order', None) or [])
            if not _order:
                _order = [str(getattr(deps.download_orchestrator, 'hybrid_primary', '') or 'soulseek')]
            _chain_label = ' → '.join(str(s) for s in _order if s) or 'soulseek'
        else:
            _chain_label = _mode or 'soulseek'
        # Expose the query count so the quarantine-retry budget (exhaustive mode)
        # can size each source's budget as query_count × retries_per_query.
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['query_count'] = len(search_queries)
                download_tasks[task_id]['current_source'] = _chain_label
        logger.info(f"[Modal Worker] Generated {len(search_queries)} smart search queries for '{track.name}': {search_queries}")
        logger.info(f"[Modal Worker] About to start search loop for task {task_id} (track: '{track.name}')")

        # Best-quality search mode: the orchestrator already pooled candidates
        # across every source for each query, so order the candidate walk by the
        # user's profile quality rank (best→worst). Computed once per task.
        _best_quality, _quality_targets = _candidate_ordering(track_data)
        # The item's own quality profile, if it has one (wishlist rows carry it).
        # Ordering above already honours it; the Soulseek quality FILTER didn't,
        # so per-item profiles changed what survived import but not what was
        # considered in the first place (#1150). None = app-wide default.
        _profile_id = track_data.get('quality_profile_id') if isinstance(track_data, dict) else None
        from core.quality.selection import load_search_mode
        _search_mode = load_search_mode(_profile_id)
        _pooled_search = _search_mode == 'best_quality'
        # the song itself, for sources that can search better than a query
        # string (deezer by id / by title + the track's own artist, #1582).
        # one dict per task: a source caches what it found in it
        from core.downloads.track_hint import hint_from_track
        _track_hint = hint_from_track(track_data) if isinstance(track_data, dict) else None

        # 2. Sequential Query Search (matches GUI's start_search_worker_parallel logic)
        search_diagnostics = []  # Track what happened per query for detailed error messages
        all_raw_results = []  # Collect raw results across queries for candidate review modal
        decision_pool = []  # (row, Decision) for everything judged, when deps can explain
        # Sources whose per-source quarantine-retry budget is spent (exhaustive
        # mode). The monitor sets this when a source gives up; we exclude those
        # sources from the hybrid search so the chain falls through to the next
        # source instead of re-fetching the same exhausted one (e.g. Soulseek
        # keeps returning fresh wrong peers — once its budget is gone, switch to
        # HiFi/Tidal/…). See monitor.requeue_quarantined_task_for_retry.
        #
        # On a cached-first retry we do NOT exclude a source just because it was
        # searched once: the first run only ran ONE query before starting a
        # download, so the later queries (e.g. "artist + album") have never hit
        # that source yet and may surface the correct upload. Instead we remember
        # which QUERIES already ran (``searched_queries``) and skip re-running
        # only those — their candidates are walked via the cached-first path
        # above. The not-yet-searched queries still search the same source, so
        # every query is exhausted per source before the chain switches sources.
        # Fresh / dead-connection runs cleared searched_queries above, so they
        # search everything again.
        with tasks_lock:
            _t = download_tasks.get(task_id, {})
            _exhausted_sources = [str(s) for s in (_t.get('exhausted_download_sources') or ())]
            _searched_queries = (
                set(_t.get('searched_queries') or ()) if cached_first else set()
            )
        _exclude_for_hybrid_album = None
        # hybrid priority mode: each query goes to the first source only, and
        # the hybrid fallback below runs every query on the next sources
        # (#2330). records which queries each source has had.
        _primary_only = (
            not _pooled_search
            and getattr(deps.download_orchestrator, 'mode', '') == 'hybrid'
        )
        _ran_on = {}
        _silence = _SoulseekSilence()

        def _by_artists_alone() -> bool:
            """no title query got a single answer from Soulseek: ask once more for
            the two artists and pick the song out of what they made together
            (#3212). True when it started, or the task is gone"""
            from core.downloads.search_queries import ARTISTS_ALONE_RESPONSES, artists_alone_query
            wide = artists_alone_query(track)
            client = deps.download_orchestrator.client('soulseek') if wide else None
            if not client or wide.casefold() in {q.casefold() for q in search_queries}:
                return False
            with tasks_lock:
                if task_id not in download_tasks or download_tasks[task_id]['status'] == 'cancelled':
                    return True
                download_tasks[task_id]['current_query'] = wide
                download_tasks[task_id].pop('search_live', None)
            logger.info(f"[Modal Worker] Nobody on Soulseek answered for '{track.name}', asking for the artists alone: '{wide}'")
            try:
                found, folders = deps.run_async(_search_fallback_source(
                    client, wide, _track_hint, _profile_id, response_limit=ARTISTS_ALONE_RESPONSES))
                found = track_candidates(found, folders)
                fitting = _judge(deps, found, track, wide, _profile_id, decision_pool) if found else []
            except Exception as exc:  # noqa: BLE001 - one search more, the chain goes on without it
                logger.warning(f"[Modal Worker] The search for the artists alone failed: {exc}")
                return False
            if not fitting:
                search_diagnostics.append(f'"{wide}" (the artists alone): '
                                          + (f'{len(found)} results but none is the song' if found else 'no results found'))
                return False
            with tasks_lock:
                if task_id not in download_tasks or download_tasks[task_id]['status'] == 'cancelled':
                    return True
                download_tasks[task_id]['cached_candidates'] = fitting[:CACHED_CANDIDATES_KEPT]
            if not _attempt_with_tier_fallthrough(
                    deps, task_id, batch_id, track, found, fitting, wide, _profile_id, decision_pool,
                    quality_first=_best_quality, quality_targets=_quality_targets):
                search_diagnostics.append(f'"{wide}" (the artists alone): {len(fitting)} passed filters '
                                          'but download failed to start')
                return False
            _record_decision(deps, task_id, decision_pool, 'chosen', track, _profile_id, cached_first,
                             provenance=_provenance)
            with tasks_lock:
                used = dict(download_tasks.get(task_id) or {})
            if used.get('filename') and used.get('username'):
                deps.store_batch_source(batch_id, used['username'], used['filename'])
            return True

        for query_index, query in enumerate(search_queries):
            # Cancellation check before each query
            with tasks_lock:
                if task_id not in download_tasks:
                    logger.debug(f"[Modal Worker] Task {task_id} was deleted during query {query_index + 1}")
                    return
                if download_tasks[task_id]['status'] == 'cancelled':
                    logger.debug(f"[Modal Worker] Task {task_id} cancelled during query {query_index + 1}")
                    # Don't call _on_download_completed for cancelled tasks as it can stop monitoring
                    return
                download_tasks[task_id]['current_query_index'] = query_index
                download_tasks[task_id]['current_query'] = query
                # each query gets a fresh live ticker
                download_tasks[task_id].pop('search_live', None)

            # Cached-first: a query already run last generation has its candidates
            # sitting in cache (walked above) — re-searching it is the wasteful
            # repeat the cached-first design removes. Skip it; the not-yet-run
            # queries below still search this source.
            if cached_first and query in _searched_queries:
                logger.debug(
                    f"[Modal Worker] Skipping already-searched query '{query}' "
                    f"(candidates served from cache) for task {task_id}"
                )
                continue

            logger.debug(f"[Modal Worker] Query {query_index + 1}/{len(search_queries)}: '{query}'")
            logger.debug(f"About to call soulseek search for task {task_id}")

            try:
                # Hybrid + album-context batches must skip torrent / usenet during
                # the per-track loop — they're release-level sources, can't match
                # individual tracks meaningfully, and album-bundle handling only
                # fires in single-source mode (see core/downloads/master.py). The
                # exclusion lets the hybrid chain fall through to per-track-
                # compatible sources (soulseek / streaming) instead of attempting
                # N redundant Prowlarr searches that all download the same album
                # torrent and rely on the auto-import sweep to clean up.
                _exclude_for_hybrid_album = None
                try:
                    _b = None
                    if batch_id:
                        from core.runtime_state import download_batches as _db
                        _b = _db.get(batch_id)
                    from core.downloads.album_bundle_dispatch import per_track_exclusions
                    from core.downloads.master import _resolve_album_bundle_sources
                    from core.settings import config_manager as _cfg
                    _exclude_for_hybrid_album = per_track_exclusions(
                        _b, _cfg.get,
                        hybrid=getattr(deps.download_orchestrator, 'mode', '') == 'hybrid',
                        bundle_sources=_resolve_album_bundle_sources(_cfg),
                    )
                except Exception as _exc_filter_err:
                    logger.debug("[Modal Worker] album-source-exclusion check failed: %s", _exc_filter_err)
                # Fold in budget-exhausted sources (per-source quarantine retry).
                _exclude_sources = list(_exhausted_sources)
                # a cooled source that already had this track and could not
                # start it (#2414): the next queries go to the next sources
                for _cooled in _blocked_sources(task_id):
                    if _cooled not in _exclude_sources:
                        _exclude_sources.append(_cooled)
                if _exclude_for_hybrid_album:
                    _exclude_sources.extend(_exclude_for_hybrid_album)
                # slskd logged out of Soulseek (a server ban, a reconnect):
                # wait for the login instead of spending this query, or leave
                # Soulseek out when another source comes first. A task that
                # waited past the deadline moves on to its next source.
                _login = _wait_for_soulseek_login(task_id, deps, _exclude_sources)
                if _login == 'gone':
                    return
                if _login == 'skip' and 'soulseek' not in _exclude_sources:
                    _exclude_sources.append('soulseek')
                _query_primary = None
                if _primary_only:
                    _query_primary, _exclude_sources = _primary_only_exclusions(
                        deps.download_orchestrator, _exclude_sources)
                # Live search ticker (#1156): slskd's poller fires this on every
                # response tick — the hook existed through the whole plugin chain
                # but the download path never passed one.
                #
                # NO tasks_lock in here, and that is load-bearing: this callback
                # runs ON the shared async-loop thread (utils/async_helpers runs
                # one loop for the whole process), and other threads hold
                # tasks_lock while BLOCKING on that loop (candidates.py's
                # cancel-after-start does run_async inside the lock). The loop
                # waiting on the lock while the lock-holder waits on the loop
                # deadlocks every download in the process. Single dict-item
                # writes are atomic under the GIL; the worst race is a tick
                # landing on a task that just went terminal, which the status
                # builder ignores (live_detail is only built for live states).
                def _search_progress(found_tracks, _found_albums, response_count, _q=query):
                    try:
                        _t = download_tasks.get(task_id)
                        if _t is not None and _t.get('status') == 'searching':
                            _t['search_live'] = {
                                'responses': response_count,
                                'results': len(found_tracks or []),
                            }
                    except Exception as _tick_exc:
                        logger.debug("[Modal Worker] search ticker failed: %s", _tick_exc)

                # Perform search with timeout
                _search_kwargs = {
                    'timeout': 30,
                    'exclude_sources': _exclude_sources or None,
                    'progress_callback': _search_progress,
                    'search_mode': _search_mode,
                }
                # Upstream's delta: an assigned item profile decides whether
                # hybrid search stops at the first source or pools every source
                # for best-quality selection. Passed conditionally so the old
                # call shape (and light-weight test doubles) still work for a
                # default-profile task.
                if _profile_id is not None:
                    _search_kwargs['quality_profile_id'] = _profile_id
                if _track_hint:
                    _search_kwargs['track_hint'] = _track_hint
                tracks_result, _albums_result = deps.run_async(
                    deps.download_orchestrator.search(query, **_search_kwargs)
                )
                if _query_primary:
                    _ran_on.setdefault(
                        _source_key(deps.download_orchestrator, _query_primary),
                        set()).add(query)
                # files inside soulseek folder groups are candidates too (#2228)
                tracks_result = track_candidates(tracks_result, _albums_result)
                if _asks_soulseek(deps.download_orchestrator, _exclude_sources):
                    _silence.heard(tracks_result)
                logger.debug(f"Search completed for task {task_id}, got {len(tracks_result) if tracks_result else 0} results")

                # CRITICAL: Check cancellation immediately after search returns
                with tasks_lock:
                    if task_id not in download_tasks:
                        logger.info(f"[Modal Worker] Task {task_id} was deleted after search returned")
                        return
                    # Remember this query ran so a later quarantine retry skips
                    # re-searching it (its candidates are walked via cached-first).
                    # Recorded regardless of result count: re-running a query is
                    # deterministic, so a query that returned nothing won't return
                    # anything new next time either.
                    _sq = download_tasks[task_id].get('searched_queries')
                    if not isinstance(_sq, set):
                        _sq = set()
                    _sq.add(query)
                    download_tasks[task_id]['searched_queries'] = _sq
                    # Final per-source split for this query (#1156) — best-quality
                    # pools mix every source into one list, and the split is the
                    # "soulseek 12 · youtube 3" narration the live view shows.
                    try:
                        _by_source = {}
                        for _r in (tracks_result or []):
                            _bucket = _resolve_worker_source(getattr(_r, 'username', ''))
                            _by_source[_bucket] = _by_source.get(_bucket, 0) + 1
                        _live = {'results': len(tracks_result or [])}
                        # keep the ticker's peer count — the split replaces the
                        # running totals, not the fact that N peers answered
                        _prev_live = download_tasks[task_id].get('search_live')
                        if isinstance(_prev_live, dict) and _prev_live.get('responses') is not None:
                            _live['responses'] = _prev_live['responses']
                        if _by_source:
                            _live['by_source'] = _by_source
                        download_tasks[task_id]['search_live'] = _live
                    except Exception as _live_exc:
                        logger.debug("[Modal Worker] search_live split failed: %s", _live_exc)
                    if download_tasks[task_id]['status'] == 'cancelled':
                        logger.warning(f"[Modal Worker] Task {task_id} cancelled after search returned - ignoring results")
                        # Don't call _on_download_completed for cancelled tasks as it can stop monitoring
                        # The cancellation endpoint already handles batch management properly
                        return

                if tracks_result:
                    result_count = len(tracks_result)
                    # Validate candidates using GUI's get_valid_candidates logic
                    candidates = _judge(deps, tracks_result, track, query, _profile_id, decision_pool)
                    if not candidates:
                        # Catalog-first YouTube can return official songs that
                        # all fail the matcher (obscure remix, live, etc.).
                        # ytsearch still finds those as videos.
                        extra = _youtube_ytsearch_fallback(
                            deps, query, track, tracks_result, _profile_id)
                        if extra:
                            candidates = extra
                    if candidates:
                        logger.debug(f"[Modal Worker] Found {len(candidates)} valid candidates for query '{query}'")

                        # CRITICAL: Check cancellation before processing candidates
                        with tasks_lock:
                            if task_id not in download_tasks:
                                logger.info(f"[Modal Worker] Task {task_id} was deleted before processing candidates")
                                return
                            if download_tasks[task_id]['status'] == 'cancelled':
                                logger.warning(f"[Modal Worker] Task {task_id} cancelled before processing candidates")
                                # Don't call _on_download_completed for cancelled tasks as it can stop monitoring
                                return
                            # Store candidates for retry fallback (like GUI). A
                            # later quarantine retry walks these via cached-first
                            # and skips re-searching this query (searched_queries).
                            download_tasks[task_id]['cached_candidates'] = candidates[:CACHED_CANDIDATES_KEPT]

                        # Try to download with these candidates
                        success = _attempt_with_tier_fallthrough(
                            deps, task_id, batch_id, track, tracks_result, candidates,
                            query, _profile_id, decision_pool,
                            quality_first=_best_quality, quality_targets=_quality_targets,
                        )
                        if success:
                            _record_decision(deps, task_id, decision_pool, 'chosen', track, _profile_id, cached_first, provenance=_provenance)
                            # Download initiated successfully - let the download monitoring system handle completion
                            if batch_id:
                                logger.info(f"[Modal Worker] Download initiated successfully for task {task_id} - monitoring will handle completion")
                            # Store this source for batch reuse
                            with tasks_lock:
                                used_filename = download_tasks.get(task_id, {}).get('filename')
                                used_username = download_tasks.get(task_id, {}).get('username')
                            if used_filename and used_username:
                                deps.store_batch_source(batch_id, used_username, used_filename)
                            return  # Success, exit the worker
                        else:
                            if _pooled_search and _holding_for_cooled(task_id):
                                # best-quality mode: the best file is on a
                                # cooling source. later queries could only
                                # offer worse ones, so wait for it (#2414)
                                search_diagnostics.append(
                                    f'"{query}": the best file is on a cooling source, waiting for it')
                                break
                            if _single_source_cooling(deps, task_id):
                                # the one source has it but is cooling down: the
                                # other queries would only find it again (#2414)
                                search_diagnostics.append(
                                    f'"{query}": {len(candidates)} passed filters, waiting for the source')
                                break
                            with tasks_lock:
                                _why = list((download_tasks.get(task_id) or {}).get('start_failures') or ())
                            search_diagnostics.append(
                                f'"{query}": {result_count} results, {len(candidates)} passed filters '
                                f'but download failed to start'
                                + (f' (why: {"; ".join(_why[:2])})' if _why else ''))
                    else:
                        search_diagnostics.append(f'"{query}": {result_count} results but none passed quality/artist filters')
                        # Strip SoundCloud preview snippets before caching for the
                        # review modal — the user can't pick something useful from
                        # a 30s preview clip, and clicking one bypasses validation
                        # and downloads it anyway.
                        from core.downloads.validation import filter_soundcloud_previews
                        _filtered_raw = filter_soundcloud_previews(tracks_result[:20], track)
                        all_raw_results.extend(_filtered_raw)
                else:
                    search_diagnostics.append(f'"{query}": no results found')

            except Exception as e:
                logger.debug(f"[Modal Worker] Search failed for query '{query}': {e}")
                search_diagnostics.append(f'"{query}": search error — {e}')
                continue

        if _silence and not (cached_first and _searched_queries) and _by_artists_alone():
            return

        # === HYBRID FALLBACK: If primary source failed, try remaining sources directly ===
        # The orchestrator's hybrid search stops at the first source with results, even if
        # those results all fail quality filtering. Try remaining sources individually.
        #
        # Best-quality mode already searched EVERY source per query (the pool), so this
        # block would only re-search the same sources — skip it there.
        if not _pooled_search and getattr(deps.download_orchestrator, 'mode', '') == 'hybrid':
            try:
                orch = deps.download_orchestrator
                hybrid_order = _hybrid_source_order(orch)

                # Resolve via the orchestrator's generic accessor — the
                # legacy per-source attrs were dropped in the registry
                # refactor, so getattr(orch, 'soulseek', None) etc. all
                # silently returned None and the fallback never fired.
                source_clients = {name: orch.client(name) for name in hybrid_order}

                # The orchestrator tried sources in order but stopped at the first with results.
                # We don't know which it stopped at, so try ALL sources except the first
                # (which was definitely tried). If the first was skipped (unconfigured),
                # the orchestrator would have tried the second — but trying it again is
                # harmless (streaming sources return fast).
                _exhausted_lower = {s.lower() for s in _exhausted_sources}
                remaining_sources = [
                    s for s in hybrid_order[1:]
                    if s in source_clients and source_clients[s]
                    and s.lower() not in _exhausted_lower
                    and s.lower() not in (_exclude_for_hybrid_album or [])
                ]
                if remaining_sources:
                    logger.warning(f"[Hybrid Fallback] Primary source had no valid matches. Trying fallback sources: {remaining_sources}")

                for fallback_source in remaining_sources:
                    fb_client = source_clients[fallback_source]
                    if hasattr(fb_client, 'is_configured') and not fb_client.is_configured():
                        continue
                    if _source_blocked(task_id, fallback_source):
                        continue

                    # every source gets every query (#2330): the query loop
                    # only searched the first source, so this is where the
                    # next ones see queries 2..n. a query this source already
                    # had in the loop (it was first then) is not run again.
                    _had = _ran_on.get(_source_key(orch, fallback_source), set())
                    fb_queries = [q for q in search_queries if q not in _had]
                    _fb_silence = _SoulseekSilence()
                    for fb_query in fb_queries:
                        if _source_blocked(task_id, fallback_source):
                            # it had the track and is cooling down (#2414)
                            break
                        try:
                            logger.warning(f"[Hybrid Fallback] Trying {fallback_source}: '{fb_query}'")
                            with tasks_lock:
                                if task_id not in download_tasks or download_tasks[task_id]['status'] == 'cancelled':
                                    return
                                download_tasks[task_id]['current_source'] = fallback_source
                                download_tasks[task_id]['current_query'] = fb_query
                                download_tasks[task_id].pop('search_live', None)
                            fb_results, _fb_albums = deps.run_async(_search_fallback_source(
                                fb_client, fb_query, _track_hint, _profile_id))
                            fb_results = track_candidates(fb_results, _fb_albums)
                            if _source_key(orch, fallback_source) == 'soulseek':
                                _fb_silence.heard(fb_results)
                            with tasks_lock:
                                if task_id not in download_tasks or download_tasks[task_id]['status'] == 'cancelled':
                                    return
                            if not fb_results:
                                search_diagnostics.append(
                                    f'{fallback_source} "{fb_query}": no results found')
                                continue
                            fb_candidates = _judge(deps, fb_results, track, fb_query, _profile_id, decision_pool)
                            if not fb_candidates:
                                extra = _youtube_ytsearch_fallback(
                                    deps, fb_query, track, fb_results, _profile_id)
                                if extra:
                                    fb_candidates = extra
                            if not fb_candidates:
                                # these used to reach the review modal through
                                # the per-query chain, keep them there
                                search_diagnostics.append(
                                    f'{fallback_source} "{fb_query}": {len(fb_results)} results '
                                    f'but none passed quality/artist filters')
                                from core.downloads.validation import filter_soundcloud_previews
                                all_raw_results.extend(
                                    filter_soundcloud_previews(fb_results[:20], track))
                            if fb_candidates:
                                logger.warning(f"[Hybrid Fallback] {fallback_source} found {len(fb_candidates)} valid candidates!")
                                with tasks_lock:
                                    if task_id not in download_tasks or download_tasks[task_id]['status'] == 'cancelled':
                                        return
                                    download_tasks[task_id]['cached_candidates'] = fb_candidates[:CACHED_CANDIDATES_KEPT]
                                success = _attempt_with_tier_fallthrough(
                                    deps, task_id, batch_id, track, fb_results, fb_candidates,
                                    fb_query, _profile_id, decision_pool,
                                    quality_first=_best_quality, quality_targets=_quality_targets,
                                )
                                if success:
                                    _record_decision(deps, task_id, decision_pool, 'chosen', track, _profile_id, cached_first, provenance=_provenance)
                                    return
                        except Exception as e:
                            logger.error(f"[Hybrid Fallback] {fallback_source} search failed: {e}")
                            continue

                    if _fb_silence and not _had and _by_artists_alone():
                        return

                    logger.warning(f"[Hybrid Fallback] {fallback_source} returned no valid candidates")

            except Exception as e:
                logger.error(f"[Hybrid Fallback] Error in fallback logic: {e}")

        # If we get here, all search queries and hybrid fallbacks failed
        logger.warning(f"[Modal Worker] No valid candidates found for '{track.name}' after trying all {len(search_queries)} queries.")

        # Last-resort: quarantine retry with no new candidates — the retry search
        # exhausted all sources.  If the setting is enabled, accept the best
        # already-quarantined candidate rather than leaving the track missing.
        if is_quarantine_retry and deps.try_version_mismatch_fallback:
            _fallback_artist = track.artists[0] if track.artists else ''
            if deps.try_version_mismatch_fallback(track.name, _fallback_artist, task_id, batch_id):
                return  # fallback re-dispatched; batch completion handled by reprocess thread

        # a cooled source had it and nothing else did (#2414): wait for that
        # source instead of failing. the batch hears the task is done, the
        # track retries by itself when the source is free (source_waits.py)
        _waiting_on = _blocked_sources(task_id)
        if _waiting_on:
            from core.downloads.source_waits import park
            if park(task_id, batch_id, _waiting_on[0]):
                if batch_id:
                    deps.on_download_completed(batch_id, task_id, False)
                return

        _record_decision(
            deps, task_id, decision_pool,
            'download_failed' if any(d.accepted for _, d in decision_pool) else 'nothing_passed',
            track, _profile_id, cached_first, provenance=_provenance,
        )
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['status'] = 'not_found'
                _diag_summary = ' | '.join(search_diagnostics) if search_diagnostics else 'no queries attempted'
                download_tasks[task_id]['error_message'] = f'No match found for "{track_name}" by {artist_name or "Unknown"} after {len(search_queries)} queries. Breakdown: {_diag_summary}'
                # a file DID download, it was quarantined, and the retry found no
                # other copy. saying "no match found" hid the file waiting in
                # quarantine (#2001)
                _quarantined = download_tasks[task_id].get('last_quarantine_reason')
                if _quarantined:
                    download_tasks[task_id]['status'] = 'failed'
                    download_tasks[task_id]['error_message'] = (
                        f'Downloaded, but quarantined ({_quarantined}). No other copy passed, '
                        f'the file is waiting in Downloads, Quarantine.')
                # Store raw results so the user can review what Soulseek returned
                if all_raw_results and not download_tasks[task_id].get('cached_candidates'):
                    download_tasks[task_id]['cached_candidates'] = all_raw_results

        _notify_acquisition_retry_exhausted(
            track_data,
            f'No match found after {len(search_queries)} shared-pipeline queries',
        )

        # Notify batch manager that this task completed (failed) - THREAD SAFE
        if batch_id:
            try:
                deps.on_download_completed(batch_id, task_id, False)
            except Exception as completion_error:
                logger.error(f"Error in batch completion callback for {task_id}: {completion_error}")

    except Exception as e:
        track_name_safe = locals().get('track_name', 'unknown')  # Safe fallback for track_name
        logger.error(f"CRITICAL ERROR in download task for '{track_name_safe}' (task_id: {task_id}): {e}")
        traceback.print_exc()

        # Update task status safely with timeout
        try:
            lock_acquired = tasks_lock.acquire(timeout=2.0)
            if lock_acquired:
                try:
                    if task_id in download_tasks:
                        download_tasks[task_id]['status'] = 'failed'
                        download_tasks[task_id]['error_message'] = f'Unexpected error during download: {type(e).__name__}: {e}'
                        logger.error(f"[Exception Recovery] Set task {task_id} status to 'failed'")
                finally:
                    tasks_lock.release()
            else:
                logger.error(f"[Exception Recovery] Could not acquire lock to update task {task_id} status")
        except Exception as status_error:
            logger.error(f"Error updating task status in exception handler: {status_error}")

        task_info = locals().get('track_data')
        _notify_acquisition_retry_exhausted(
            task_info,
            f'Unexpected shared-pipeline retry error: {type(e).__name__}',
        )

        # Notify batch manager that this task completed (failed) - THREAD SAFE with RECOVERY
        if batch_id:
            try:
                deps.on_download_completed(batch_id, task_id, False)
                logger.error(f"[Exception Recovery] Successfully freed worker slot for task {task_id}")
            except Exception as completion_error:
                logger.error(f"[Exception Recovery] Error in batch completion callback for {task_id}: {completion_error}")
                # CRITICAL: If batch completion fails, we need to manually recover the worker slot
                try:
                    logger.error(f"[Exception Recovery] Attempting manual worker slot recovery for batch {batch_id}")
                    deps.recover_worker_slot(batch_id, task_id)
                except Exception as recovery_error:
                    logger.error(f"[Exception Recovery] FATAL: Could not recover worker slot: {recovery_error}")
