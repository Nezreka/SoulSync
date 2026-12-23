"""Candidate fallback download logic.

`attempt_download_with_candidates(task_id, candidates, track, batch_id, deps)`
is the function the search/match pipeline calls once it has a sorted list of
Soulseek candidates for a track. It walks validated candidates in
correctness-band / peer-availability order and starts the first one that:

1. Hasn't been tried for this task already (`used_sources` dedup).
2. Isn't blacklisted (user-flagged bad match).
3. Doesn't trigger a cancellation race (checked at three points).

When a candidate accepts:

- Stores rich post-processing context in `matched_downloads_context` keyed by
  `make_context_key(username, filename)` — clean Spotify metadata, album
  context (real or synthesized), `is_album_download` flag, batch/task IDs.
- For tracks with clean Spotify data, resolves track_number / disc_number
  from (1) track_info → (2) track object → (3) Spotify API call, with album
  metadata backfilled from the API response when local context is incomplete.
- Updates the task with the assigned `download_id`, falls through with a
  "searching" reset on failure so the next attempt finds a clean state.

On cancellation mid-download, attempts to cancel the active Soulseek transfer
and notifies the lifecycle via `on_download_completed(success=False)` so the
worker slot frees up.

Lifted verbatim from web_server.py. Wide dependency surface
(download_orchestrator, spotify_client, lifecycle callback, context-key helper,
status updater, DB) all injected via `CandidatesDeps`.
"""

from __future__ import annotations

import re
from copy import copy
from utils.logging_config import get_logger
import os
from dataclasses import dataclass
from typing import Any, Callable

from core.downloads.track_metadata_backfill import hydrate_download_metadata
from core.imports.context import has_real_album_name
from core.download_plugins.release_identity import (
    candidate_release_key, candidate_release_id, candidate_endpoint_id,
    dedupe_release_candidates, release_sources,
)
from core.downloads.peer_observation import peer_availability_key, peer_speed
from core.text.normalize import normalize_key
from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)

logger = get_logger("downloads.candidates")


def preferred_version_stamp(candidate, preferred_version):
    """Whether this pick is a version we went after on purpose, and what to
    measure its length against.

    Returns ``(version, duration_ms)``. ``version`` is ``''`` for every ordinary
    download, so nothing is written to the context and the import gates run
    exactly as they always have.

    It fills in only when the user asked for a version (Settings → prefer a
    version) AND the matching engine confirmed this file is that version OF
    THIS SONG. Carrying the label is not enough — "Song Two (Extended Mix)" can
    still be walked to as a fallback candidate, and loosening the import gates
    for a file the preference never chose is exactly the wrong trade.

    Downstream it does two jobs, both because the file is deliberately a
    different recording than the source describes:
      - the source's duration belongs to the other cut (an extended mix runs
        minutes past the radio edit Spotify listed), so integrity would
        quarantine a file we went looking for;
      - AcoustID's version gate compares the source title's version against the
        fingerprinted recording's, and would call the difference a wrong song.

    ``duration_ms`` is the length the peer advertised, which still catches a
    truncated transfer. None means the peer advertised nothing, so there's no
    honest reference and the duration leg gets skipped rather than guessed at.

    Pure helper. No I/O, no config reads — the caller passes the preference in.
    """
    if not preferred_version:
        return '', None
    picked = getattr(candidate, 'version_type', 'original')
    if picked != preferred_version or picked == 'original':
        return '', None
    if not getattr(candidate, 'preferred_version_hit', False):
        return '', None
    advertised = getattr(candidate, 'duration', None)
    try:
        advertised = int(advertised) if advertised else None
    except (TypeError, ValueError):
        advertised = None
    return picked, (advertised if advertised and advertised > 0 else None)


def _preferred_version_hit(r):
    """1 when the matching engine stamped this file as the version the user
    asked for, 0 otherwise.

    Nothing stamps it on any other flow, so the term is 0 for every candidate
    and the orders below are byte-for-byte what they were.
    """
    return 1 if getattr(r, 'preferred_version_hit', False) else 0


# Soulseek candidates whose confidence is within this of the band leader are
# equally likely to be the right file; a normal pathname's noise (a year, a
# format tag) moves the score more than this.
_CONFIDENCE_BAND_WIDTH = 0.08

# Streaming plugins identify themselves via ``TrackResult.username``. Soulseek
# peers use the sharing username, so they are everything else. The set is
# source_policy's, shared with validation, so the two can't drift again.
from core.downloads.source_policy import STREAMING_SOURCE_NAMES as _STREAMING_USERNAMES  # noqa: E402


def _candidate_source_name(r) -> str:
    """Map a search hit onto a hybrid-chain source id."""
    name = (getattr(r, 'username', None) or '').lower()
    if name in _STREAMING_USERNAMES:
        return name
    return 'soulseek'


def _is_mixed_source_pool(candidates) -> bool:
    """True when the walk contains more than one download source."""
    sources = {
        _candidate_source_name(c)
        for c in candidates
        if getattr(c, 'username', None)
    }
    return len(sources) > 1


def _source_order_index(r, source_order) -> int:
    """Position in the user's hybrid chain. Unknown sources sort last."""
    if not source_order:
        return 0
    name = _candidate_source_name(r)
    try:
        return list(source_order).index(name)
    except ValueError:
        return len(source_order)


def _priority_sort_key(r):
    """Today's confidence-first key: never download a high-quality WRONG file."""
    return (
        getattr(r, 'confidence', 0) or 0,
        # confidence caps at 1.0, so same-song copies tie; the album's own
        # release goes first (#1866)
        getattr(r, 'album_match', 0) or 0,
        getattr(r, 'quality_score', 0) or 0,
        getattr(r, 'upload_speed', 0) or 0,
        -(getattr(r, 'queue_length', 0) or 0),
        getattr(r, 'free_upload_slots', 0) or 0,
        getattr(r, 'size', 0) or 0,
    )


def _quality_first_sort_key(r, targets, source_order=None):
    """Best-quality key: the user's profile quality rank dominates; all the
    priority-mode signals (confidence, speed, …) become tiebreakers.

    Every candidate reaching this point already passed match filtering, so it
    is "correct enough" — ordering by quality among correct candidates is safe.
    Candidates with no usable quality info, or that match no target, sort last
    (never dropped). Lower target index = better target, so it's negated to fit
    the descending (reverse=True) sort.

    After target index, the hybrid chain order breaks ties so "YouTube first"
    actually prefers YouTube when two hits satisfy the same rung (Opus 256 vs
    Opus 256), without letting a later-source FLAC outrank a first-source hit
    that matches a higher-priority target.
    """
    from core.quality.model import rank_candidate

    aq = getattr(r, 'audio_quality', None)
    if aq is None or not targets:
        target_idx, tier = (len(targets) if targets else 0), 0.0
    else:
        try:
            target_idx, tier = rank_candidate(aq, targets)
        except Exception:
            target_idx, tier = len(targets), 0.0
    src = _source_order_index(r, source_order)
    return (-target_idx, -src, tier) + _priority_sort_key(r)


def _interleave_by_peer(rows):
    """Round-robin *rows* (already best-first) across their usernames."""
    by_peer = {}
    for row in rows:
        by_peer.setdefault(row.username, []).append(row)
    ordered = []
    while by_peer:
        for peer in list(by_peer):
            ordered.append(by_peer[peer].pop(0))
            if not by_peer[peer]:
                del by_peer[peer]
    return ordered


# Parenthesised/bracketed featuring credits: "(feat. X)", "[featuring Y]".
_FEAT_PAREN_RE = re.compile(
    r'\s*[\(\[]\s*(?:feat\.?|featuring)\b[^)\]]*[\)\]]?',
    re.IGNORECASE,
)
# Trailing credits: "Song feat. Z". Stops at ( or [ so "(Live)" survives.
_FEAT_TRAILING_RE = re.compile(
    r'\s+(?:feat\.?|featuring)\b[^\(\[]*$',
    re.IGNORECASE,
)

# The cross-source dedupe buckets peer-advertised durations (ms) into 10s
# windows; peers round differently, and a 10s span never hides a different cut.
_DEDUPE_DURATION_BUCKET_MS = 10000


def _strip_featuring(text: str) -> str:
    """Remove featuring credits from *text* for fingerprinting only.

    Only `feat.` / `featuring` segments go — every other parenthetical stays,
    because a ``(Live)`` or ``(Remix)`` suffix is still useful signal and the
    edition distinction also rides on the ``version_type`` part of the key.
    """
    return _FEAT_TRAILING_RE.sub('', _FEAT_PAREN_RE.sub('', text or ''))


def _identity_key(candidate):
    """Fingerprint the recording a candidate claims to be, or None.

    ``(normalized artist, normalized title, version/edition, 10s duration
    bucket)``. Two rows with the same key are the same recording advertised
    on two sources, so the later (worse-ranked) one is redundant.

    Returns None when the candidate carries no usable identity — such rows
    are never collapsed, whatever else they match.
    """
    if _candidate_source_name(candidate) in ('torrent', 'usenet'):
        return candidate_release_key(candidate)
    artist = getattr(candidate, 'artist', None) or ''
    title = getattr(candidate, 'title', None) or ''
    try:
        duration_ms = float(getattr(candidate, 'duration', 0) or 0)
    except (TypeError, ValueError):
        duration_ms = 0
    if not artist or not title or duration_ms <= 0:
        return None
    norm_artist = normalize_key(_strip_featuring(artist))
    norm_title = normalize_key(_strip_featuring(title))
    if not norm_artist or not norm_title:
        # A fingerprint of nothing would collapse distinct rows onto each
        # other; treat it as missing identity instead.
        return None
    version = getattr(candidate, 'version_type', None) or 'original'
    return (
        norm_artist,
        norm_title,
        str(version).lower(),
        int(duration_ms // _DEDUPE_DURATION_BUCKET_MS),
    )


def dedupe_cross_source_pool(ranked):
    """Collapse same-recording sightings in an already-ranked pool.

    Best-quality mode fans out across every chain source, so the same file
    surfaces once per source. Ranking already put the best sighting first —
    this only drops the redundant ones so the worker never retries the same
    recording on a second source. Rows without a usable identity are always
    kept. Ordering otherwise untouched.
    """
    from core.downloads import source_cooldown

    def _cooling(row) -> bool:
        name = source_cooldown.canonical(getattr(row, 'username', None))
        return bool(name) and source_cooldown.blocked(name) is not None

    # key -> whether the sighting kept for it is on a cooling source (#2414).
    # then the next sighting from a free source is kept too: the walk takes it
    # when it is as good, instead of the track waiting for the cooling one
    seen, out = {}, []
    for row in dedupe_release_candidates(ranked):
        if _candidate_source_name(row) in ('torrent', 'usenet'):
            out.append(row)
            continue
        key = _identity_key(row)
        if key is None:
            out.append(row)
            continue
        if key not in seen:
            out.append(row)
            seen[key] = _cooling(row)
        elif seen[key] and not _cooling(row):
            out.append(row)
            seen[key] = False
    return out


def _fallback_rank(row, targets) -> tuple:
    """``(1, 0.0)`` for a file the quality profile asked for; ``(0, quality)``
    for one it only takes as a fallback.

    Among the files the profile asked for, the peer decides: they are all
    acceptable, so the one that will actually arrive goes first. A fallback
    pool is different. Nothing in it is what was asked for, it is everything
    there was, and there the peer decided too: with a FLAC-24 profile and
    fallback on, an MP3 128 from a peer with a free slot was downloaded ahead
    of a FLAC 16 from a busy one, and the import then accepted it "via
    fallback". The better file leads; the peer only orders equals."""
    if not targets:
        return (1, 0.0)
    try:
        from core.quality.model import rank_candidate
        index, tier = rank_candidate(row.audio_quality, targets)
    except Exception:  # noqa: BLE001 - a row with no stated quality is ordered as before
        return (1, 0.0)
    return (1, 0.0) if index < len(targets) else (0, float(tier or 0.0))


def order_candidates(candidates, *, quality_first=False, targets=None,
                     source_order=None, peer_speeds=None, peer_occupancy=None):
    """Return *candidates* ordered best-first for the download walk.

    ``quality_first=False`` (priority mode) → confidence bands for Soulseek
    peers, preserving ordinary confidence order elsewhere.
    ``quality_first=True`` (best-quality mode) → the user's
    profile quality rank dominates, confidence/peer signals break ties.

    Mixed-source pools (YouTube + Soulseek from best-quality search) always
    use the profile rank. The legacy ``quality_score`` puts FLAC at 1.0 and
    Opus at 0.3, so a confidence-first walk would download Soulseek even when
    YouTube itag 774 matches the top target.

    The asked-for version leads BOTH keys. A preference picks the RECORDING,
    and a different recording is a different song, while confidence and quality
    both rank files OF THE SAME song — so neither gets to outvote it. This is
    also the sort that decides what actually downloads: the matching engine
    ranks the preferred version first and this used to re-sort it straight back
    down, so the setting looked applied and changed nothing.

    Ordering only. The quality profile filters upstream, so a preferred version
    that fails the user's quality ladder never arrives here to be ordered — the
    preference chooses between candidates the profile already accepted.
    """
    rows = list(candidates)
    peer_speeds = peer_speeds or {}
    peer_occupancy = peer_occupancy or {}
    use_quality = quality_first or _is_mixed_source_pool(rows)
    all_soulseek = bool(rows) and all(
        getattr(row, 'username', None)
        and _candidate_source_name(row) == 'soulseek' for row in rows
    )
    if quality_first and all_soulseek and targets:
        # Keep the user's quality ladder intact; peer availability only
        # reorders equivalent files on the same rung and quality tier.
        from core.quality.model import rank_candidate

        groups = {}
        for row in rows:
            try:
                target_index, tier = rank_candidate(row.audio_quality, targets)
            except Exception:
                target_index, tier = len(targets), 0.0
            key = (_preferred_version_hit(row), -target_index, tier)
            groups.setdefault(key, []).append(row)
        # Best-quality only: collapse the same recording across sources so
        # the walk doesn't retry it once per source. Ranking (which sighting
        # survives) is untouched.
        return dedupe_cross_source_pool(
            [row for key in sorted(groups, reverse=True)
             for row in order_candidates(
                 groups[key], peer_speeds=peer_speeds,
                 peer_occupancy=peer_occupancy,
             )])
    if all_soulseek and not use_quality:
        # Confidence differences smaller than a normal pathname's noise do
        # not justify ignoring a much better peer. Keep correctness bands in
        # order, then interleave peers within each band so one uploader with
        # many hits cannot monopolise the retry walk.
        ordered = []
        remaining = sorted(rows, key=lambda row: (
            _preferred_version_hit(row), getattr(row, 'confidence', 0) or 0,
        ), reverse=True)
        while remaining:
            leader = getattr(remaining[0], 'confidence', 0) or 0
            preferred = _preferred_version_hit(remaining[0])
            band = [row for row in remaining if _preferred_version_hit(row) == preferred
                    and leader - (getattr(row, 'confidence', 0) or 0) <= _CONFIDENCE_BAND_WIDTH]
            band_ids = {id(row) for row in band}
            remaining = [row for row in remaining if id(row) not in band_ids]
            band.sort(key=lambda row: _fallback_rank(row, targets) + peer_availability_key(
                row, peer_speeds.get(row.username),
                occupancy=peer_occupancy.get(row.username, 0),
            ) + (
                getattr(row, 'quality_score', 0) or 0,
                getattr(row, 'confidence', 0) or 0,
            ), reverse=True)
            ordered.extend(_interleave_by_peer(band))
        return ordered
    if use_quality:
        key = lambda r: (
            (_preferred_version_hit(r),)
            + _quality_first_sort_key(r, targets or [], source_order)
        )
        ranked = sorted(rows, key=key, reverse=True)
        if quality_first:
            # STRICT gate on the best-quality flag: mixed-source priority
            # pools also take use_quality but keep every source's sighting.
            ranked = dedupe_cross_source_pool(ranked)
        return ranked
    else:
        key = lambda r: (_preferred_version_hit(r),) + _priority_sort_key(r)
        return sorted(rows, key=key, reverse=True)


def _acquisition_task_ref(task):
    """(import_id, track_id) for acquisition-dispatched tasks, else None."""
    try:
        from core.acquisition.retry_state import acquisition_task_ref
        return acquisition_task_ref(task.get('track_info'))
    except Exception:
        return None


def _prepare_scheduled_acquisition(
        task_id, batch_id, profile_id, track_info, candidate, deps):
    """Prepare a wishlist-worker correlation before its client dispatch.

    Roadmap 3 (docs/library-v2.md §5.5): a wishlist-worker dispatch
    correlates observationally into the acquisition contract
    (trigger=scheduled). A lib2 mirror keeps its exact entity; an ordinary
    wishlist task gets an explicitly namespaced legacy-shadow identity.

    Acquisition-native dispatches (``_acquisition_import_id``) already carry
    their full persistent bookkeeping and must not be double-booked. When the
    plugin registry cannot identify the source, the walk is Soulseek's
    (ADR-08: never guess a source family from heuristics beyond the registry).
    Fail-open: correlation must never break or delay the download it describes.
    """
    try:
        # Acquisition/Library-v2 is admin-profile only (ADR-01). Other
        # profiles keep their independent legacy wishlist behavior.
        if int(profile_id or 1) != 1:
            return None
        if not isinstance(track_info, dict):
            return None
        if track_info.get('_acquisition_import_id'):
            return None
        from core.downloads.origin import _parse_source_info
        source_info = _parse_source_info(track_info.get('source_info'))
        source = 'soulseek'
        try:
            spec = deps.download_orchestrator.registry.get_spec(candidate.username)
            if spec is not None:
                source = spec.name
        except Exception as exc:
            logger.debug("Candidate source classification failed: %s", exc)
        from core.acquisition import manual_grab
        return manual_grab.try_prepare_scheduled_grab(
            lib2_context={
                'track_id': source_info.get('lib2_track_id'),
                'album_id': source_info.get('lib2_album_id'),
                'quality_profile_id': source_info.get('quality_profile_id'),
            } if source_info.get('lib2_track_id') else None,
            target_context=track_info,
            search_result={
                'username': candidate.username,
                'filename': candidate.filename,
                'size': getattr(candidate, 'size', None),
                'title': getattr(candidate, 'title', None),
                'artist': getattr(candidate, 'artist', None),
                'album': getattr(candidate, 'album', None),
                'quality': getattr(candidate, 'quality', None),
                'bitrate': getattr(candidate, 'bitrate', None),
                'sample_rate': getattr(candidate, 'sample_rate', None),
                'bit_depth': getattr(candidate, 'bit_depth', None),
            },
            source=source,
            task_id=task_id,
            batch_id=batch_id,
        )
    except Exception as exc:  # noqa: BLE001 - observational bookkeeping only
        logger.debug("scheduled grab correlation skipped: %s", exc)
        return None


def _persist_acquisition_used_sources(task_id, used_sources):
    """Journal an acquisition walk's used_sources before the download starts.

    Only rows the requeue path already opened are touched (no-op before the
    first quarantine). Failing open is mandatory: the journal must never
    break or delay an actual download attempt.
    """
    try:
        from core.acquisition.retry_state import update_retry_progress
        from database.music_database import get_database
        conn = get_database()._get_connection()
        try:
            update_retry_progress(
                conn, task_id,
                used_sources=used_sources,
                last_progress='attempting next candidate',
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("acquisition retry journal update skipped: %s", exc)


@dataclass
class CandidatesDeps:
    """Bundle of cross-cutting deps the candidate-fallback logic needs."""
    download_orchestrator: Any
    spotify_client: Any
    run_async: Callable[..., Any]
    get_database: Callable[[], Any]
    update_task_status: Callable
    # Builds context keys; accepts an optional task_id that scopes the key to
    # one task (see _make_context_key in web_server.py).
    make_context_key: Callable[..., str]
    on_download_completed: Callable


_UNSET_BASIS = object()


def _cooldown_quality_rank(row, targets) -> tuple:
    """how good a file is for the best-quality hold below (#2414): higher is
    better. no profile targets ranks every file the same, so nothing waits."""
    if not targets:
        return (0, 0.0)
    try:
        from core.quality.model import rank_candidate
        index, tier = rank_candidate(getattr(row, 'audio_quality', None), targets)
    except Exception:  # noqa: BLE001 - a file with no stated quality ranks last
        index, tier = len(targets), 0.0
    return (-index, float(tier or 0.0))


def _hold_for_cooled(task_id, rank) -> None:
    """best-quality mode: the best file is on a cooling source. remember how
    good it was, so nothing worse is taken instead and the track waits"""
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is None:
            return
        held = task.get('_cooldown_hold')
        if held is None or tuple(rank) > tuple(held):
            task['_cooldown_hold'] = tuple(rank)


def _note_start_failure(task_id, why):
    """Why a matched candidate didn't start, kept on the task (#1981): the row
    said "No specific failure reason was recorded" because nothing was. The
    first few are enough to say what went wrong."""
    with tasks_lock:
        task = download_tasks.get(task_id)
        if task is None:
            return
        notes = task.setdefault('start_failures', [])
        if why not in notes and len(notes) < 6:
            notes.append(why)


def attempt_download_with_candidates(task_id, candidates, track, batch_id=None,
                                     deps: CandidatesDeps = None, *,
                                     quality_first=False, quality_targets=None):
    """
    Attempts to download with fallback candidate logic (matches GUI's retry_parallel_download_with_fallback).
    Returns True if successful, False if all candidates fail.

    ``quality_first`` (best-quality search mode) orders the walk by the user's
    profile quality rank instead of confidence bands; ``quality_targets`` is
    the profile target list used for that ranking.
    """
    # Sort only validated candidates. Soulseek priority mode uses correctness
    # bands and peer availability; best-quality mode keeps the profile ladder
    # dominant. Mixed-source pools retain their source/profile ordering.
    source_order = None
    orch = getattr(deps, 'download_orchestrator', None) if deps else None
    if orch is not None:
        source_order = list(getattr(orch, 'hybrid_order', None) or [])
    if not source_order:
        try:
            from core.settings import config_manager
            source_order = list(
                config_manager.get('download_source.hybrid_order') or []
            )
        except Exception:  # noqa: BLE001 - ranking still works without chain order
            source_order = None

    from core.downloads.size_limit import filter_music_candidates
    expected_duration_ms = (track.get('duration_ms') if isinstance(track, dict)
                            else getattr(track, 'duration_ms', None))
    # a pinned task (basic search: the user picked this exact file) skips the
    # size/duration filter. it exists to drop bad SEARCH results, and dropping
    # the one file the user chose would fail the download for no reason
    with tasks_lock:
        _pinned = bool((download_tasks.get(task_id) or {}).get('_pinned_candidate'))
    if not _pinned:
        _before = len(candidates)
        candidates = filter_music_candidates(candidates, expected_duration_ms=expected_duration_ms)
        if _before and not candidates:
            _note_start_failure(task_id, 'every match was over the size limit or the wrong length')

    with tasks_lock:
        active_peer_occupancy = {}
        for active in download_tasks.values():
            peer = active.get('username')
            if (peer and peer.lower() not in _STREAMING_USERNAMES
                    and active.get('status') in ('queued', 'downloading')):
                active_peer_occupancy[peer] = active_peer_occupancy.get(peer, 0) + 1
    observed_peer_speeds = {
        candidate.username: peer_speed(candidate.username)
        for candidate in candidates
        if getattr(candidate, 'username', None)
    }
    candidates = order_candidates(
        candidates, quality_first=quality_first, targets=quality_targets,
        source_order=source_order, peer_speeds=observed_peer_speeds,
        peer_occupancy=active_peer_occupancy,
    )
    
    with tasks_lock:
        task = download_tasks.get(task_id)
        if not task:
            return False
        slow_fallback_key = task.get('_slow_fallback_source_key')
        if slow_fallback_key:
            # The monitor kept this accepted-but-slow source as a failsafe.
            # Try every alternative first, then permit this already-used source
            # once at the very end if nothing else accepts the transfer.
            candidates.sort(
                key=lambda c: f"{c.username}_{c.filename}" == slow_fallback_key
            )
        # for the live status payload (#1156): "candidate 2/14"
        task['candidate_count'] = len(candidates)
        used_sources = task.get('used_sources', set())
        # User-initiated manual picks (candidates modal) bypass quarantine
        # gates downstream. The user already accepted the risk by choosing
        # the file; we trust their selection over AcoustID disagreement so
        # repeated manual picks don't loop back into quarantine.
        user_manual_pick = bool(task.get('_user_manual_pick', False))
        acquisition_walk_ref = _acquisition_task_ref(task)
        from core.imports.upgrade_intent import CONTEXT_KEY as _UPGRADE_INTENT_KEY
        server_upgrade_intent = task.get(_UPGRADE_INTENT_KEY)
        # The inspector's "grab anyway" on a below-profile row: the user saw
        # the quality and took it, for this one grab. Interactive Search can
        # also opt in to keeping AcoustID on (`_manual_skip_acoustid=False`);
        # legacy callers that don't send it keep the existing bypass.
        quality_overridden = user_manual_pick and bool(task.get('_override_quality', False))
        manual_skip_acoustid = bool(task.get('_manual_skip_acoustid', True))

    # what an upgrade has to beat, worked out once on the first candidate
    upgrade_basis = _UNSET_BASIS
    upgrade_refusals = 0
    # Endpoint fallback happens WITHIN each ranked release slot. A failed
    # fetch may use another indexer, without spending extra candidate slots.
    walk = []
    for i, row in enumerate(candidates):
        for source in release_sources(row):
            if source is not row:
                source = copy(source)
                # Validation scored the release root. Endpoint alternatives
                # represent its identical content and inherit that decision.
                for field in ('confidence', 'version_type', 'preferred_version_hit',
                              'soulseek_match_evidence'):
                    if hasattr(row, field):
                        setattr(source, field, getattr(row, field))
            walk.append((i, source))
    for candidate_index, candidate in walk:
        # Check cancellation before each attempt
        with tasks_lock:
            if task_id not in download_tasks:
                logger.info(f"[Modal Worker] Task {task_id} was deleted during candidate {candidate_index + 1}")
                return False
            if download_tasks[task_id]['status'] == 'cancelled':
                logger.warning(f"[Modal Worker] Task {task_id} cancelled during candidate {candidate_index + 1}")
                # Don't call _on_download_completed for cancelled tasks as it can stop monitoring
                return False
            download_tasks[task_id]['current_candidate_index'] = candidate_index
            _held = download_tasks[task_id].get('_cooldown_hold') if quality_first else None

        # best-quality mode (#2414): a better file waits on a cooling source.
        # an equal or better one elsewhere may go now; a worse one may not,
        # the track waits for the better file instead
        if _held is not None and _cooldown_quality_rank(candidate, quality_targets) < tuple(_held):
            logger.info("[Modal Worker] Not taking %s: a better file waits on a cooling source",
                        getattr(candidate, 'filename', '?'))
            _note_start_failure(task_id, 'a better file waits on a cooling source')
            return False

        release_id = candidate_release_id(candidate)
        endpoint_id = candidate_endpoint_id(candidate)
        with tasks_lock:
            task = download_tasks.get(task_id) or {}
            rejected_releases = task.get('failed_release_ids') or ()
            attempted_endpoints = task.get('used_release_sources') or ()
        if release_id and release_id in rejected_releases:
            _note_start_failure(task_id, 'its release already failed')
            continue
        if endpoint_id and endpoint_id in attempted_endpoints:
            _note_start_failure(task_id, 'already tried')
            continue
        # its indexer turned down a download with a 429 and is resting: the
        # same release from another indexer comes next in this walk
        _indexer = (getattr(candidate, '_source_metadata', None) or {}).get('indexer_id')
        if _indexer is not None:
            from core.prowlarr_throttle import is_indexer_resting
            if is_indexer_resting(_indexer):
                _note_start_failure(task_id, 'its indexer is resting after too many downloads')
                continue

        # Create source key to avoid duplicate attempts (like GUI)
        source_key = f"{candidate.username}_{candidate.filename}"
        is_slow_fallback = source_key == slow_fallback_key
        if source_key in used_sources and not is_slow_fallback:
            logger.info(f"[Modal Worker] Skipping already tried source: {source_key}")
            _note_start_failure(task_id, 'already tried')
            continue

        # Blacklist check — skip sources the user has flagged as bad matches
        try:
            _bl_db = deps.get_database()
            if _bl_db.is_blacklisted(candidate.username, candidate.filename):
                logger.info(f"[Modal Worker] Skipping blacklisted source: {source_key}")
                _note_start_failure(task_id, 'blacklisted')
                continue
        except Exception as e:
            logger.debug("blacklist check failed: %s", e)

        # Failed-download blocklist — skip files that terminally failed import
        # before (quarantine retries exhausted). Fail-open, like the check above.
        try:
            from core.downloads.failed_blocklist import is_candidate_blocked, unblock_candidate
            if user_manual_pick:
                # picked by hand is a retry of this very file
                unblock_candidate(deps.get_database(), candidate)
            elif is_candidate_blocked(deps.get_database(), candidate):
                logger.info(f"[Modal Worker] Skipping failed-blocklisted file: {source_key}")
                _note_start_failure(task_id, 'on the failed-download blocklist')
                continue
        except Exception as e:
            logger.debug("failed-blocklist check failed: %s", e)
        
        # #2060: an upgrade only starts a download that can be better than the
        # file it would replace. Fail-open: a check that cannot be made is not
        # a refusal, the import still measures what arrives.
        if server_upgrade_intent is not None and not user_manual_pick:
            try:
                from core.library2 import upgrade_attempts
                if upgrade_basis is _UNSET_BASIS:
                    _basis_conn = deps.get_database()._get_connection()
                    try:
                        upgrade_basis = upgrade_attempts.upgrade_basis(
                            _basis_conn, server_upgrade_intent.track_id)
                    finally:
                        _basis_conn.close()
                refusal = upgrade_attempts.candidate_refusal(
                    upgrade_basis, candidate, streaming_sources=_STREAMING_USERNAMES)
            except Exception as e:
                logger.debug("upgrade candidate check failed: %s", e)
                upgrade_basis, refusal = None, None
            if refusal:
                logger.info("[Modal Worker] Skipping %s for the upgrade: %s", source_key, refusal)
                _note_start_failure(task_id, refusal)
                upgrade_refusals += 1
                continue

        # a source with a download cooldown that can't start a track now
        # (#2414): skip it without spending the candidate. the task remembers
        # the source, so it can wait for it when nothing else has the track.
        from core.downloads import source_cooldown
        _cooled = source_cooldown.canonical(getattr(candidate, 'username', None))
        if _cooled:
            _refusal = source_cooldown.blocked(_cooled)
            if _refusal is not None:
                from core.downloads.source_waits import note_blocked
                logger.info("[Modal Worker] Skipping %s: %s", source_key, _refusal.describe())
                note_blocked(task_id, _cooled, _refusal)
                if quality_first:
                    _hold_for_cooled(task_id, _cooldown_quality_rank(candidate, quality_targets))
                continue

        evidence = getattr(candidate, 'soulseek_match_evidence', None)
        identity_note = f", title via {evidence.source}" if evidence else ''
        logger.info(
            "[Modal Worker] Trying candidate %d/%d: %s (Confidence: %.2f%s)",
            candidate_index + 1, len(candidates), candidate.filename,
            float(getattr(candidate, 'confidence', None) or 0.0), identity_note,
        )
        
        try:
            # Update task status to downloading
            deps.update_task_status(task_id, 'downloading')

            # Prepare download - check if we have explicit album context from artist page
            track_info = {}
            task_profile_id = 1
            with tasks_lock:
                if task_id in download_tasks:
                    raw_track_info = download_tasks[task_id].get('track_info')
                    track_info = raw_track_info if isinstance(raw_track_info, dict) else {}
                    task_profile_id = download_tasks[task_id].get('profile_id', 1) or 1

            # Use explicit album/artist context if available (from artist album downloads)
            has_explicit_context = track_info and track_info.get('_is_explicit_album_download', False)

            if has_explicit_context:
                # Use the real Spotify album/artist data from the UI
                explicit_album = track_info.get('_explicit_album_context', {})
                explicit_artist = track_info.get('_explicit_artist_context', {})
                # Normalize artist context if it's a plain string (e.g. from wishlist spotify_data)
                if isinstance(explicit_artist, str):
                    explicit_artist = {'name': explicit_artist}

                spotify_artist_context = {
                    'id': explicit_artist.get('id', 'explicit_artist'),
                    'name': explicit_artist.get('name', track.artists[0] if track.artists else 'Unknown'),
                    'genres': explicit_artist.get('genres', [])
                }
                # Handle both image_url formats (direct string or images array)
                album_image_url = None
                if explicit_album.get('image_url'):
                    # Backend API returns image_url as direct string
                    album_image_url = explicit_album.get('image_url')
                elif explicit_album.get('images'):
                    # Fallback: images array format from Spotify API
                    album_image_url = explicit_album.get('images', [{}])[0].get('url')

                spotify_album_context = {
                    'id': explicit_album.get('id', 'explicit_album'),
                    'name': explicit_album.get('name', track.album),
                    'release_date': explicit_album.get('release_date', ''),
                    'image_url': album_image_url,
                    'total_tracks': explicit_album.get('total_tracks', 0),
                    'total_discs': explicit_album.get('total_discs', 1),
                    'album_type': explicit_album.get('album_type', 'album'),
                    'album_type_locked': bool(explicit_album.get('album_type_locked')),
                    # the release's runtime: $albumtype's store rule (5 tracks, 44 min is an album)
                    'duration_ms': explicit_album.get('duration_ms') or 0,
                    'artists': explicit_album.get('artists', [{'name': spotify_artist_context.get('name', '')}]),
                    # #2068: the album's explicit flag, for $explicit in a folder.
                    # the batch works it out over every track (_album_explicit)
                    'explicit': (explicit_album.get('explicit')
                                 if explicit_album.get('explicit') is not None
                                 else track_info.get('_album_explicit')),
                }
                logger.info(f"[Explicit Context] Using real album data: '{spotify_album_context['name']}' ({spotify_album_context['album_type']}, {spotify_album_context['total_discs']} disc(s))")
            else:
                # Fallback to generic context for playlists/wishlists
                # Extract album metadata from track_info if available (discovery enriches tracks with full album objects)
                fallback_album = track_info.get('album', {}) if track_info else {}
                if isinstance(fallback_album, str):
                    fallback_album = {'name': fallback_album}
                elif not isinstance(fallback_album, dict):
                    fallback_album = {}
                fallback_image_url = None
                fallback_images = fallback_album.get('images', [])
                if fallback_album.get('image_url'):
                    fallback_image_url = fallback_album['image_url']
                elif fallback_images and isinstance(fallback_images, list) and len(fallback_images) > 0:
                    fallback_image_url = fallback_images[0].get('url') if isinstance(fallback_images[0], dict) else None
                spotify_artist_context = {'id': 'from_sync_modal', 'name': track.artists[0] if track.artists else 'Unknown', 'genres': []}
                # Preserve album-level artists for consistent folder naming. left
                # empty when the track's album carries none: the source backfill
                # below fills the album's real credit, and only then does the
                # track artist stand in (#1385: a soundtrack filed under whichever
                # singer's song was downloaded)
                _fallback_album_artists = fallback_album.get('artists', []) or []
                spotify_album_context = {
                    'id': fallback_album.get('id', 'from_sync_modal'),
                    'name': fallback_album.get('name', '') or track.album,
                    'release_date': fallback_album.get('release_date', ''),
                    'image_url': fallback_image_url,
                    # 'album' only after the backfill below, so a search track
                    # that sent no type gets its album's real one (#1605)
                    'album_type': fallback_album.get('album_type') or None,
                    'album_type_locked': bool(fallback_album.get('album_type_locked')),
                    'duration_ms': fallback_album.get('duration_ms') or 0,
                    'total_tracks': fallback_album.get('total_tracks', 0),
                    'total_discs': fallback_album.get('total_discs', 1),
                    'artists': _fallback_album_artists
                }

            # #915: parity with Reorganize / manual Enrich. If the album context is lean
            # (no release_date) and the user's PRIMARY metadata source isn't Spotify, hydrate
            # it from that source — the same place a reorganize reads — so the download's
            # $year folder, release_date and album_type match instead of dropping the year /
            # defaulting to YYYY-01-01 and forcing a manual reorganize afterwards.
            try:
                from core.downloads.track_metadata_backfill import backfill_album_context_from_source
                from core.metadata import registry as _meta_registry
                from core.metadata.album_tracks import get_album_for_source as _get_album_for_source
                backfill_album_context_from_source(
                    spotify_album_context, _meta_registry.get_primary_source(), _get_album_for_source,
                    album_source=(track_info or {}).get('source') or (track_info or {}).get('_source'),
                )
            except Exception as _bf_err:  # noqa: BLE001 — never let backfill break a download
                logger.debug("[Context] primary-source album backfill skipped: %s", _bf_err)
            if not spotify_album_context.get('album_type'):
                spotify_album_context['_album_type_known'] = False
                spotify_album_context['album_type'] = 'album'
            if not spotify_album_context.get('artists'):
                # a wishlist album with no credit falls back to ONE singer for
                # the whole album, so a failed lookup still keeps one folder (#1616)
                _fb_album_artist = (track_info or {}).get('_fallback_album_artist') or (
                    track.artists[0] if track.artists else '')
                if _fb_album_artist:
                    spotify_album_context['artists'] = [{'name': _fb_album_artist}]

            download_payload = candidate.__dict__

            username = download_payload.get('username')
            filename = download_payload.get('filename')
            size = download_payload.get('size', 0)

            if not username or not filename:
                logger.error("[Modal Worker] Invalid candidate data: missing username or filename")
                continue

            # PROTECTION: Check if there's already an active download for this task
            current_download_id = None
            with tasks_lock:
                if task_id in download_tasks:
                    current_download_id = download_tasks[task_id].get('download_id')
            
            if current_download_id:
                logger.info(f"[Modal Worker] Task {task_id} already has active download {current_download_id} - skipping new download attempt")
                logger.info("[Modal Worker] This prevents race condition where multiple retries start overlapping downloads")
                continue

            # Initiate download
            logger.info(f"[Modal Worker] Starting download: {username} / {os.path.basename(filename)}")
            acq_markers = None
            if not user_manual_pick:
                acq_markers = _prepare_scheduled_acquisition(
                    task_id, batch_id, task_profile_id, track_info,
                    candidate, deps)
            if (
                not acq_markers
                and not user_manual_pick
                and not acquisition_walk_ref
                and int(task_profile_id or 1) == 1
            ):
                from core.acquisition.manual_grab import correlation_enforcement_enabled
                enforced = correlation_enforcement_enabled()
                from core.acquisition.correlation_coverage import (
                    record_correlation_outcome_fail_open,
                )
                record_correlation_outcome_fail_open(
                    "scheduled",
                    "blocked" if enforced else "unprepared_dispatched",
                )
                if enforced:
                    logger.error(
                        "[Modal Worker] Acquisition preparation is required; "
                        "candidate dispatch blocked for task %s",
                        task_id,
                    )
                    with tasks_lock:
                        if task_id in download_tasks:
                            download_tasks[task_id]['status'] = 'searching'
                    continue
            # Consume the candidate only after every local/acquisition gate
            # has prepared successfully, but still before external dispatch.
            # A transient preparation failure remains retryable; the lock and
            # active-download check continue to prevent overlapping picks.
            used_sources_snapshot = None
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['used_sources'].add(source_key)
                    # Upstream (#1604): one attempt per indexer endpoint of a
                    # release, so a renewed signed URL is not retried.
                    if endpoint_id:
                        download_tasks[task_id].setdefault(
                            'used_release_sources', set()).add(endpoint_id)
                    # A new transfer starts a new observed-speed window; only
                    # the retained slow fallback keeps its exemption.
                    download_tasks[task_id].pop('_observed_speed_tracker', None)
                    if not is_slow_fallback:
                        download_tasks[task_id].pop('_observed_speed_exempt', None)
                    logger.info(
                        "[Modal Worker] Marked prepared source as used: %s",
                        source_key,
                    )
                    if acquisition_walk_ref:
                        used_sources_snapshot = set(
                            download_tasks[task_id]['used_sources']
                        )
            if used_sources_snapshot is not None:
                _persist_acquisition_used_sources(task_id, used_sources_snapshot)
            # Upstream's delta: the ladder that judges this transfer is the
            # ITEM's. `track_info['quality_profile_id']` is a quality_profiles
            # row — deliberately NOT `task_profile_id`, which is the USER
            # profile that owns the task. Two different namespaces.
            _download_kwargs = {}
            if track_info.get('quality_profile_id') is not None:
                _download_kwargs['quality_profile_id'] = track_info['quality_profile_id']
            if username in ('torrent', 'lidarr'):
                # one song from an album torrent downloads just that song, and
                # one song from a Lidarr album is that song, not track 1
                _wanted_title = str(track_info.get('name') or '').strip()
                if _wanted_title:
                    _artists = track_info.get('artists') or []
                    _first = _artists[0] if isinstance(_artists, list) and _artists else _artists
                    _download_kwargs['wanted_track'] = {
                        'title': _wanted_title,
                        'artist': (_first.get('name', '') if isinstance(_first, dict)
                                   else str(_first or '')),
                    }
            try:
                download_id = deps.run_async(
                    deps.download_orchestrator.download(
                        username, filename, size, **_download_kwargs))
            except Exception:
                from core.acquisition.manual_grab import fail_prepared_correlated_grab
                fail_prepared_correlated_grab(
                    acq_markers, "legacy client dispatch raised")
                raise

            if download_id:
                from core.acquisition.manual_grab import bind_correlated_grab_transfer
                bind_correlated_grab_transfer(acq_markers, download_id)
                if is_slow_fallback:
                    with tasks_lock:
                        if task_id in download_tasks:
                            download_tasks[task_id].pop('_slow_fallback_source_key', None)
                            download_tasks[task_id].pop('_slow_fallback_speed_bps', None)
                            download_tasks[task_id]['_observed_speed_exempt'] = True
                    logger.warning(
                        "[Observed Speed] Alternatives exhausted for task %s — "
                        "continuing with retained slow candidate %s",
                        task_id, source_key,
                    )
                # Store context for post-processing with complete Spotify metadata (GUI PARITY)
                context_key = deps.make_context_key(username, filename)
                with matched_context_lock:
                    if context_key in matched_downloads_context:
                        # Another task is already using this peer/path. Stamp
                        # the key with this task's id so the two contexts can't
                        # overwrite each other; readers try the task-scoped key
                        # first and fall back to the legacy key.
                        existing = matched_downloads_context[context_key]
                        if not (isinstance(existing, dict)
                                and existing.get('task_id') == task_id):
                            context_key = deps.make_context_key(username, filename, task_id)
                            logger.info(
                                "[Context] Peer/path already claimed by task %s — "
                                "storing task %s context under scoped key",
                                existing.get('task_id') if isinstance(existing, dict) else '?',
                                task_id,
                            )
                    # Create WebUI equivalent of GUI's SpotifyBasedSearchResult data structure
                    enhanced_payload = download_payload.copy()
                    
                    # Extract clean Spotify metadata from track object (same as GUI)
                    has_clean_spotify_data = track and hasattr(track, 'name') and hasattr(track, 'album')
                    if has_clean_spotify_data:
                        # Use clean Spotify metadata (matches GUI's SpotifyBasedSearchResult)
                        enhanced_payload['spotify_clean_title'] = track.name
                        enhanced_payload['spotify_clean_album'] = track.album
                        enhanced_payload['spotify_clean_artist'] = track.artists[0] if track.artists else enhanced_payload.get('artist', '')
                        # Preserve all artists for metadata tagging
                        enhanced_payload['artists'] = [{'name': artist} for artist in track.artists] if track.artists else []
                        logger.info(f"[Context] Using clean Spotify metadata - Album: '{track.album}', Title: '{track.name}'")
                        
                        # Resolve track_number / disc_number and hydrate
                        # lean album context. Extracted to
                        # track_metadata_backfill.hydrate_download_metadata
                        # — see that module for the precedence chain.
                        # Why the extract: the inline pre-fix coupled
                        # album-backfill to the "track_number missing"
                        # branch. When wishlist payloads carried a poisoned
                        # default-1 track_number (older routes.py used
                        # ``.get('track_number', 1)``) the API call short-
                        # circuited and the lean album_context (no
                        # release_date / total_tracks for Deezer-sourced
                        # discovery matches) survived untouched, producing
                        # folders without a year subfolder.
                        resolved = hydrate_download_metadata(
                            track, track_info, spotify_album_context, deps.spotify_client,
                        )
                        if resolved.track_number is not None:
                            enhanced_payload['track_number'] = resolved.track_number
                            enhanced_payload['disc_number'] = resolved.disc_number
                            logger.info(
                                f"[Context] Added track_number from {resolved.source}: "
                                f"{resolved.track_number}, disc_number: {resolved.disc_number}"
                            )
                        else:
                            enhanced_payload.setdefault('track_number', 0)
                            enhanced_payload.setdefault('disc_number', 1)
                            logger.warning("[Context] No track_number found from any source")
                        
                        # Determine if this should be treated as album download
                        # First check if we have explicit album context from artist page
                        if has_explicit_context:
                            is_album_context = True
                            logger.info("[Context] Using explicit album context flag from artist page")
                        else:
                            # Fall back to guessing based on clean data
                            is_album_context = (
                                has_real_album_name(track.album)
                                and track.album.lower() != track.name.lower()  # Album different from track
                            )
                    else:
                        # Fallback to original data
                        enhanced_payload['spotify_clean_title'] = enhanced_payload.get('title', '')
                        enhanced_payload['spotify_clean_album'] = enhanced_payload.get('album', '')
                        enhanced_payload['spotify_clean_artist'] = enhanced_payload.get('artist', '')
                        # Preserve existing artists array if available, otherwise create from single artist
                        if 'artists' not in enhanced_payload and enhanced_payload.get('artist'):
                            enhanced_payload['artists'] = [{'name': enhanced_payload['artist']}]
                        enhanced_payload['track_number'] = track_info.get('track_number', 1)  # Fallback when no clean Spotify data
                        is_album_context = False
                        logger.warning(f"[Context] Using fallback data - no clean Spotify metadata available, track_number={enhanced_payload['track_number']}")
                    
                    matched_downloads_context[context_key] = {
                        "spotify_artist": spotify_artist_context,
                        "spotify_album": spotify_album_context,
                        "original_search_result": enhanced_payload,
                        "is_album_download": is_album_context,  # Critical fix: Use actual album context
                        "has_clean_spotify_data": has_clean_spotify_data,  # Flag for post-processing
                        "task_id": task_id,  # Add task_id for completion callbacks
                        "batch_id": batch_id,  # Add batch_id for completion callbacks
                        "track_info": track_info,  # Add track_info for playlist folder mode
                        "_download_username": username,  # Source username for AcoustID skip logic
                    }
                    # #1199: the library the batch fills rides with the file --
                    # the verification wrapper pops batch_id before the import
                    # asks where the file goes. A plain dict read, no lock.
                    from core.library_scope import BATCH_OWNER_KEY
                    from core.runtime_state import download_batches
                    _batch = download_batches.get(batch_id) or {}
                    if BATCH_OWNER_KEY in _batch:
                        matched_downloads_context[context_key][BATCH_OWNER_KEY] = _batch[BATCH_OWNER_KEY]
                        matched_downloads_context[context_key].setdefault('profile_id', _batch.get('profile_id'))
                    from core.imports.upgrade_intent import attach_upgrade_intent
                    attach_upgrade_intent(
                        matched_downloads_context[context_key],
                        server_upgrade_intent,
                    )
                    if acq_markers:
                        # Survives quarantine sidecars; pipeline_callback
                        # closes the correlated grab on success/quarantine.
                        matched_downloads_context[context_key][
                            '_acquisition_grab_download_id'] = acq_markers['download_id']
                    # an as-is download from basic search: the simple
                    # post-processing branch keys on search_result, which
                    # this handoff never wrote, so the file would have been
                    # retagged and moved like an enriched one
                    _simple = track_info.get('_simple_search_result') if track_info.get('_simple_download') else None
                    if isinstance(_simple, dict):
                        matched_downloads_context[context_key]['search_result'] = dict(_simple)
                    # what the peer or source said the file's length is. when
                    # the track's own length isn't known, the integrity check
                    # measures against this, so a transfer cut short is still
                    # caught (core/imports/file_integrity.py)
                    try:
                        _listed_ms = int(getattr(candidate, 'duration', 0) or 0)
                    except (TypeError, ValueError):
                        _listed_ms = 0
                    if _listed_ms > 0:
                        matched_downloads_context[context_key]['_advertised_duration_ms'] = _listed_ms
                    try:
                        from core.matching_engine import MusicMatchingEngine
                        _took, _adv_ms = preferred_version_stamp(
                            candidate, MusicMatchingEngine._preferred_version())
                        if _took:
                            matched_downloads_context[context_key]['_preferred_version_taken'] = _took
                            matched_downloads_context[context_key]['_preferred_version_duration_ms'] = _adv_ms
                            logger.info(
                                "[Context] Took preferred version '%s' on purpose — length checked "
                                "against the peer's %s, and AcoustID may report it as '%s'",
                                _took,
                                f"{_adv_ms}ms" if _adv_ms else "(none advertised)",
                                _took,
                            )
                    except Exception as _pref_err:
                        logger.debug("[Context] preferred-version stamp skipped: %s", _pref_err)

                    if user_manual_pick:
                        # The user explicitly picked this candidate via the
                        # candidates modal — trust their metadata judgement
                        # over AcoustID disagreement so manual picks don't
                        # loop back into quarantine. On a quality override
                        # (grab anyway) the quality/bit-depth gates are
                        # skipped too: the user knowingly took a
                        # below-profile file, so quarantining it for the
                        # profile it just overrode would be wrong.
                        skip_checks = []
                        if manual_skip_acoustid:
                            skip_checks.append('acoustid')
                        if quality_overridden:
                            skip_checks.extend(['quality', 'bit_depth'])
                        if skip_checks:
                            matched_downloads_context[context_key]['_skip_quarantine_check'] = (
                                'acoustid' if skip_checks == ['acoustid'] else skip_checks
                            )
                        matched_downloads_context[context_key]['_user_manual_pick'] = True
                        logger.info(
                            "[Context] User manual pick — bypassing %s for "
                            "task=%s username=%s filename=%s",
                            ", ".join(skip_checks) if skip_checks else "no quarantine checks",
                            task_id, username, os.path.basename(filename),
                        )
                    elif track_info and track_info.get('_skip_acoustid'):
                        # Issue #797 — the album-download request had the
                        # per-request "Skip AcoustID verification" toggle on.
                        # Bypass only the AcoustID gate (same as a manual
                        # pick); integrity + bit-depth still run.
                        matched_downloads_context[context_key]['_skip_quarantine_check'] = 'acoustid'
                        logger.info(
                            "[Context] Skip-AcoustID toggle — bypassing AcoustID for "
                            "task=%s filename=%s",
                            task_id, os.path.basename(filename),
                        )

                    logger.info(f"[Context] Set is_album_download: {is_album_context} (has clean data: {has_clean_spotify_data})")
                
                # Update task with successful download info
                _cancelled_after_start = False
                _cancel_after_start = None  # (download_id, username) to cancel outside the lock
                with tasks_lock:
                    if task_id in download_tasks:
                        # PHASE 3: Final cancellation check after download started (GUI PARITY)
                        if download_tasks[task_id]['status'] == 'cancelled':
                            _cancelled_after_start = True
                            # Capture the cancel intent under the lock; the actual
                            # cancel call does slskd network I/O and must run
                            # OUTSIDE tasks_lock (see below).
                            _cancel_after_start = (download_id, username)
                            logger.warning(f"[Modal Worker] Task {task_id} cancelled after download {download_id} started - will cancel download outside the lock")
                        else:
                            # Store download information - use real download ID from download_orchestrator
                            # CRITICAL FIX: Trust the download ID returned by download_orchestrator.download()
                            download_tasks[task_id]['download_id'] = download_id
                            download_tasks[task_id]['username'] = username
                            download_tasks[task_id]['filename'] = filename
                            download_tasks[task_id]['release_id'] = release_id
                            # what won, for the live status payload (#1156) —
                            # the peer's queue/slot stats explain a 'Queued,
                            # Remotely' better than any status word can
                            try:
                                download_tasks[task_id]['picked_candidate'] = {
                                    'quality': getattr(candidate, 'quality', '') or '',
                                    'bitrate': getattr(candidate, 'bitrate', None),
                                    'size': getattr(candidate, 'size', None),
                                    # the file's own names: a give-up blocks it by them
                                    'artist': getattr(candidate, 'artist', None),
                                    'title': getattr(candidate, 'title', None),
                                    'confidence': round(float(getattr(candidate, 'confidence', 0) or 0), 2),
                                    'queue_length': getattr(candidate, 'queue_length', None),
                                    'free_upload_slots': getattr(candidate, 'free_upload_slots', None),
                                    'upload_speed': getattr(candidate, 'upload_speed', None),
                                }
                            except Exception as _picked_exc:
                                logger.debug("picked_candidate detail failed: %s", _picked_exc)

                if _cancelled_after_start:
                    # Cancel the download OUTSIDE tasks_lock: cancel_download
                    # performs slskd network I/O, and holding the global lock
                    # across it serialized the 1s monitor ticks behind every
                    # cancellation. on_download_completed re-acquires the lock
                    # and tasks_lock is non-reentrant, so it stays out too.
                    if _cancel_after_start is not None:
                        cancel_download_id, cancel_username = _cancel_after_start
                        try:
                            logger.info(
                                f"[CancelTrigger:candidates.worker_cancelled_during_download] "
                                f"download_id={cancel_download_id} username={cancel_username} task_id={task_id}"
                            )
                            deps.run_async(deps.download_orchestrator.cancel_download(cancel_download_id, cancel_username, remove=True))
                            logger.warning(f"Successfully cancelled active download {cancel_download_id}")
                            from core.acquisition.pipeline_callback import notify_correlated_grab_cancelled
                            notify_correlated_grab_cancelled(cancel_download_id)
                        except Exception as cancel_error:
                            logger.error(f"Failed to cancel active download {cancel_download_id}: {cancel_error}")
                    if batch_id:
                        deps.on_download_completed(batch_id, task_id, success=False)
                    return False

                logger.info(f"[Modal Worker] Download started successfully for '{filename}'. Download ID: {download_id}")
                with tasks_lock:
                    # another source had a better copy after all
                    if task_id in download_tasks:
                        download_tasks[task_id].pop('upgrade_settled', None)
                return True  # Success!
            else:
                from core.acquisition.manual_grab import fail_prepared_correlated_grab
                fail_prepared_correlated_grab(
                    acq_markers, "legacy client rejected the dispatch")
                logger.error(f"[Modal Worker] Failed to start download for '{filename}'")
                _note_start_failure(task_id, f"{candidate.username}: the download client refused it")
                # Reset status back to searching for next attempt
                with tasks_lock:
                    if task_id in download_tasks:
                        download_tasks[task_id]['status'] = 'searching'
                continue
                
        except Exception as e:
            from core.downloads.source_cooldown import SourceCoolingDown
            if isinstance(e, SourceCoolingDown):
                # another worker took the source between the look above and
                # the claim at dispatch. the candidate was never tried: give
                # it back, so a later run can still use it
                from core.downloads.source_waits import note_blocked
                logger.info("[Modal Worker] %s: %s", source_key, e.describe())
                note_blocked(task_id, e.source, e)
                if quality_first:
                    _hold_for_cooled(task_id, _cooldown_quality_rank(candidate, quality_targets))
                with tasks_lock:
                    if task_id in download_tasks:
                        download_tasks[task_id].get('used_sources', set()).discard(source_key)
                        download_tasks[task_id]['status'] = 'searching'
                continue
            import traceback
            logger.error(f"[Modal Worker] Error attempting download for '{candidate.filename}': {e}")
            _note_start_failure(task_id, f"{getattr(candidate, 'username', '?')}: {str(e)[:120]}")
            traceback.print_exc()
            # Reset status back to searching for next attempt
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['status'] = 'searching'
            continue

    # All candidates failed
    logger.error(f"[Modal Worker] All {len(candidates)} candidates failed for '{track.name}'")
    # #2725: an automatic upgrade whose search turned up only copies no
    # better than the file is done for now: its row leaves the Wishlist and
    # the track waits longer, instead of the same search every Wishlist run
    if server_upgrade_intent is not None and upgrade_refusals and not user_manual_pick:
        try:
            from core.library2 import upgrade_attempts
            _conn = deps.get_database()._get_connection()
            try:
                removed = upgrade_attempts.settle_refused(_conn, server_upgrade_intent.track_id)
                _conn.commit()
            finally:
                _conn.close()
            logger.info("[Modal Worker] Upgrade for '%s' found nothing better: %d wishlist row(s) "
                        "step aside until its next turn", track.name, removed)
            # the end of the batch puts failed songs back on the Wishlist, and
            # undid this a few minutes later (#2957)
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['upgrade_settled'] = True
        except Exception as e:  # noqa: BLE001 - the next run asks again, as before
            logger.debug("upgrade attempt settle failed: %s", e)
    return False
