"""Read-only live download-queue status for Library-v2 rows (docs §73, I6).

Scans the two existing in-flight tracking structures — ``download_tasks``
(batch/wishlist path) and ``matched_downloads_context`` (manual-grab path,
docs §71) — filtered to a caller-supplied set of lib2 track ids. Both already
carry the lib2 track/album id (``track_info.source_info`` /
``lib2_entity``); this module just surfaces it. Terminal/idle tracks are
simply absent from the result — there is no persisted "last known outcome"
here, the existing quality/verification badges already cover completed and
failed results (docs §73.2).

Deliberately dependency-free of ``web_server`` (mirrors ``core/downloads/
status.py``'s ``StatusDeps`` precedent): ``make_context_key`` and
``get_cached_transfer_data`` are injected by the caller.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, Iterable, Optional

from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    processed_download_ids,
    tasks_lock,
)

# Raw download_tasks status -> the four buckets shown on a Library-v2 row.
# Terminal statuses (completed/failed/cancelled/not_found/skipped/
# already_owned) are intentionally absent — they map to no badge at all.
_TASK_STATUS_BUCKET = {
    "pending": "queued",
    "queued": "queued",
    "searching": "searching",
    "downloading": "downloading",
    "post_processing": "processing",
}

# Every bucket an album roll-up reports, so the key set is stable whether or
# not a given album currently has a track in that state.
_ALBUM_BUCKETS = ("queued", "searching", "downloading", "processing")
_BUCKET_PRIORITY = {
    "queued": 1,
    "searching": 2,
    "downloading": 3,
    "processing": 4,
}


def _as_dict(value: Any) -> Dict[str, Any]:
    """A dict, the dict a json string holds, or nothing."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip().startswith("{"):
        try:
            parsed = json.loads(value)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _safe_int(value: Any) -> Optional[int]:
    """``int(value)`` that returns ``None`` instead of raising.

    A single task with a malformed ``lib2_track_id`` (e.g. an empty string)
    must not 500 the whole queue-status endpoint for every other album/track
    (review A8) — it's simply skipped.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _classify_live_state(state: Optional[str]) -> Optional[str]:
    """Best-effort bucket for a raw slskd/streaming transfer state string.

    Manual grabs (the only caller of this) never go through a 'searching'
    phase — the user already picked the candidate — so anything that isn't
    clearly in-progress falls back to 'queued', not 'searching'.
    """
    s = (state or "").lower()
    if any(word in s for word in (
        "completed", "succeeded", "errored", "failed", "cancel", "aborted",
        "rejected", "timedout",
    )):
        return None
    if "progress" in s or "downloading" in s or "grabbing" in s:
        return "downloading"
    if "processing" in s or "extracting" in s or "importing" in s:
        return "processing"
    return "queued"


def get_queue_status(
    track_ids: Iterable[int],
    *,
    make_context_key: Callable[[str, str], str],
    get_cached_transfer_data: Callable[[], Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Live queue status for the given lib2 track ids.

    Returns ``{"tracks": {track_id: {"status", "progress_pct"}}, "albums":
    {album_id: {"active", <bucket counts>, "progress_pct"}}}`` — both keys
    always present, possibly empty. The album roll-up comes from the same
    in-memory scan (no extra DB query) since both tracking structures
    already carry the album id alongside the track id.

    The roll-up used to be a bare active-track count, which the album row
    rendered as "N downloading". Three tracks merely *queued* behind a busy
    slskd therefore claimed to be downloading, and a stalled album was
    indistinguishable from a moving one. Keeping the per-bucket counts here
    costs nothing (the scan already knows each track's bucket) and lets the
    row name the state it is actually in.
    """
    wanted = {int(t) for t in track_ids}
    tracks: Dict[int, Dict[str, Any]] = {}
    albums: Dict[int, Dict[str, Any]] = {}
    progress_totals: Dict[int, int] = {}
    # (status, progress_pct, safe_album_id) per recorded track_id so overlapping
    # batch/retry tasks for the same track keep the furthest-progressed state
    # and never double-count the album roll-up.
    recorded_meta: Dict[int, tuple[str, int, Optional[int]]] = {}
    batch_track_ids: set[int] = set()
    # A correlated manual grab can temporarily exist in BOTH runtime maps. Once its precise batch task
    # reaches a terminal state, that terminal observation must suppress any leaked/stale matched
    # context. Otherwise the context fallback below resurrects a completed/failed track as permanently
    # ``queued`` (the exact state users see after a successful manual grab or a failed Automatic Search).
    terminal_track_ids: set[int] = set()
    if not wanted:
        return {"tracks": {}, "albums": {}}

    live_transfers: Optional[Dict[str, Any]] = None

    def _live_lookup(username: Any, filename: Any) -> Optional[Dict[str, Any]]:
        nonlocal live_transfers
        if not username or not filename:
            return None
        if live_transfers is None:
            live_transfers = get_cached_transfer_data() or {}
        return live_transfers.get(make_context_key(username, filename))

    def _ensure_rollup(album_id: int) -> Dict[str, Any]:
        rollup = albums.get(album_id)
        if rollup is None:
            rollup = albums[album_id] = {
                "active": 0, "progress_pct": 0,
                **{bucket: 0 for bucket in _ALBUM_BUCKETS},
            }
        return rollup

    def _record(track_id: int, album_id: Any, status: str, progress_pct: int) -> None:
        safe_album_id = _safe_int(album_id)
        prev = recorded_meta.get(track_id)
        if prev is not None:
            prev_status, prev_pct, prev_album_id = prev
            new_rank = (_BUCKET_PRIORITY.get(status, 0), progress_pct)
            prev_rank = (_BUCKET_PRIORITY.get(prev_status, 0), prev_pct)
            target_album_id = prev_album_id if prev_album_id is not None else safe_album_id
            if new_rank < prev_rank:
                # Duplicate task is behind the already-recorded state; only
                # backfill album roll-up if the earlier task lacked an album id.
                if prev_album_id is None and safe_album_id is not None:
                    rollup = _ensure_rollup(safe_album_id)
                    rollup["active"] += 1
                    rollup[prev_status] = rollup.get(prev_status, 0) + 1
                    progress_totals[safe_album_id] = (
                        progress_totals.get(safe_album_id, 0) + prev_pct
                    )
                    recorded_meta[track_id] = (prev_status, prev_pct, safe_album_id)
                return
            if new_rank == prev_rank and not (prev_album_id is None and safe_album_id is not None):
                return
            tracks[track_id] = {"status": status, "progress_pct": progress_pct}
            if prev_album_id is not None:
                prev_rollup = _ensure_rollup(prev_album_id)
                prev_rollup[prev_status] = max(0, prev_rollup.get(prev_status, 0) - 1)
                prev_rollup[status] = prev_rollup.get(status, 0) + 1
                progress_totals[prev_album_id] = (
                    progress_totals.get(prev_album_id, 0) - prev_pct + progress_pct
                )
            elif target_album_id is not None:
                rollup = _ensure_rollup(target_album_id)
                rollup["active"] += 1
                rollup[status] = rollup.get(status, 0) + 1
                progress_totals[target_album_id] = (
                    progress_totals.get(target_album_id, 0) + progress_pct
                )
            recorded_meta[track_id] = (status, progress_pct, target_album_id)
            return

        tracks[track_id] = {"status": status, "progress_pct": progress_pct}
        recorded_meta[track_id] = (status, progress_pct, safe_album_id)
        if safe_album_id is None:
            return
        rollup = _ensure_rollup(safe_album_id)
        rollup["active"] += 1
        rollup[status] = rollup.get(status, 0) + 1
        # Mean over every active track, not only the downloading ones: an album with one file at 90%
        # and three still queued is not 90% done, and a bar that says so would be the one lie the row
        # must not tell. Summed and divided once at the end — rounding an incremental mean per track
        # drifts: 60/0/0/0 walks 60→30→20→15 only by luck, and 40/30/0/0 lands on 18, not 17.
        progress_totals[safe_album_id] = (
            progress_totals.get(safe_album_id, 0) + progress_pct
        )

    with tasks_lock:
        tasks_snapshot = list(download_tasks.values())
    for task in tasks_snapshot:
        track_info = _as_dict(task.get("track_info"))
        # a wishlist row hands source_info over as the json text it is stored
        # as, and one such download took the whole artist page's poll down (#2049)
        source_info = _as_dict(track_info.get("source_info"))
        # Bridge-dispatched downloads (Torrent/Usenet bundle-match, manual grab —
        # core.acquisition.main_pipeline_bridge) carry the Library-v2 identity as a top-level
        # "lib2_entity" dict, not "source_info" (review A7). Fall back to it so those get a badge too.
        lib2_entity = _as_dict(track_info.get("lib2_entity"))
        raw_track_id = source_info.get("lib2_track_id")
        raw_album_id = source_info.get("lib2_album_id")
        if raw_track_id is None:
            raw_track_id = lib2_entity.get("track_id")
            raw_album_id = lib2_entity.get("album_id")
        track_id = _safe_int(raw_track_id)
        if track_id is None or track_id not in wanted:
            continue
        bucket = _TASK_STATUS_BUCKET.get(task.get("status"))
        if bucket is None:
            terminal_track_ids.add(track_id)
            continue  # terminal/unknown — omit entirely

        progress_pct = 0
        if bucket == "processing":
            progress_pct = 95
        elif bucket == "downloading":
            live_info = _live_lookup(
                task.get("username") or track_info.get("username"),
                task.get("filename") or track_info.get("filename"),
            )
            if live_info:
                progress_pct = int(live_info.get("percentComplete") or 0)

        batch_track_ids.add(track_id)
        _record(track_id, raw_album_id, bucket, progress_pct)

    with matched_context_lock:
        contexts_snapshot = list(matched_downloads_context.items())
    for context_key, context in contexts_snapshot:
        context = _as_dict(context)
        lib2_entity = _as_dict(context.get("lib2_entity"))
        track_id = _safe_int(lib2_entity.get("track_id"))
        if track_id is None:
            continue
        # A batch-task entry for the same track already won (more precise
        # status machine); don't let a shadow manual-grab context override it.
        if track_id not in wanted or track_id in batch_track_ids or track_id in terminal_track_ids:
            continue

        if context_key in processed_download_ids:
            continue

        search_result = _as_dict(context.get("search_result"))
        live_info = _live_lookup(search_result.get("username"), search_result.get("filename"))
        bucket = "queued"
        progress_pct = 0
        if live_info:
            bucket = _classify_live_state(live_info.get("state"))
            if bucket is None:
                continue
            if bucket == "downloading":
                progress_pct = int(live_info.get("percentComplete") or 0)
            elif bucket == "processing":
                progress_pct = 95

        _record(track_id, lib2_entity.get("album_id"), bucket, progress_pct)

    for album_id, rollup in albums.items():
        rollup["progress_pct"] = round(
            progress_totals.get(album_id, 0) / rollup["active"])

    return {"tracks": tracks, "albums": albums}
