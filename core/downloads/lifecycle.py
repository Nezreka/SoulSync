"""Batch lifecycle: start workers, on-completion accounting, completion check.

Three deeply-coupled functions:

- `start_next_batch_of_downloads(batch_id, deps)` — launches workers up to
  the batch's max_concurrent. Skips cancelled tasks, sets searching status,
  submits to the executor, decrement-safe on submit failures (no ghost
  workers).

- `on_download_completed(batch_id, task_id, success, deps)` — called when
  a single track download finishes (good or bad). Tracks failed/cancelled
  tracks for wishlist replay, decrements active count, then runs the full
  batch-completion check — which is its own beast: stuck-task detection
  (searching > 10min → not_found, post_processing > 5min → completed),
  M3U regeneration, repair worker hand-off, album consistency pass,
  wishlist failed-tracks processing.

- `check_batch_completion_v2(batch_id, deps)` — same completion check
  but called from the V2 atomic cancel path (which bypasses
  on_download_completed). Duplicate logic preserved verbatim.

Lifted verbatim from web_server.py. Dependencies injected via
`LifecycleDeps` since the surface is wide (15+ callbacks/refs).
"""

from __future__ import annotations

from utils.logging_config import get_logger
import os
import shutil
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from core.downloads.prioritize import (
    batch_wake_sort_key,
    should_defer_batch_start,
    top_promoted_batch_id,
)
from core.downloads.history import record_sync_history_completion
from core.runtime_state import (
    add_activity_item,
    download_batches,
    download_tasks,
    tasks_lock,
)

logger = get_logger("downloads.lifecycle")


# A task that has been in 'post_processing' longer than this is treated as stuck.
# Post-processing (AcoustID + quality + import) is serialized, so a large batch
# legitimately backs up — keep this generous so genuinely-slow imports aren't
# cut off mid-flight (the old 5-min cutoff falsely "completed" queued tasks).
_POST_PROCESSING_STUCK_TIMEOUT = 1800  # 30 minutes

# Maximum number of atomic album publish attempts before forcing the batch to
# 'error' phase. Each attempt is spaced by the 30s healing loop. 3 attempts =
# ~90 seconds of retries before we give up and unblock wishlist processing (#1277).
_ATOMIC_PUBLISH_MAX_ATTEMPTS = 3


def _resolve_stuck_post_processing_status(task: dict) -> str:
    """Decide the terminal status for a task stuck in post_processing.

    Only call it 'completed' if the import actually produced a file on disk
    (``final_file_path`` is set at the end of successful post-processing). Without
    a real file, force-completing is a lie — the task shows as a downloaded track
    that isn't anywhere. Mark those 'failed' so they're retryable and honest.
    """
    final_path = task.get('final_file_path')
    if final_path and os.path.exists(final_path):
        return 'completed'
    return 'failed'


def _safe_batch_dirname(batch_id: str) -> str:
    safe = ''.join(ch if ch.isalnum() or ch in ('-', '_') else '_' for ch in str(batch_id or 'batch'))
    return safe or 'batch'


_ALBUM_BUNDLE_CLEANED_SOURCES = ('soulseek', 'torrent', 'usenet')


def _settle_deferred_wishlist(batch_id: str, batch: dict, pubmap: dict) -> int:
    """Remove the wishlist rows deferred by this batch's staged tracks.

    Only reachable from a SUCCESSFUL publish, and each row is still checked
    against a file that exists at its final path — the roster says what the
    batch intended to publish, the filesystem says what it did.

    The roster is cleared whether or not every entry cleared, so a later healing
    pass over an already-published batch cannot replay removals. Anything left
    unremoved stays on the wishlist, which is the self-healing direction: the
    already-owned cleanup clears a track that really is in the library, and
    nothing clears one that is not.
    """
    pending = batch.get('_wishlist_pending') or []
    if not pending:
        return 0
    try:
        from core.wishlist.resolution import remove_published_wishlist_entries
        removed = remove_published_wishlist_entries(pending, pubmap or {}, batch_id=batch_id)
        logger.info("[Atomic Publish] Batch %s: cleared %d/%d deferred wishlist entries",
                    batch_id, removed, len(pending))
        return removed
    except Exception as e:  # noqa: BLE001 — a publish that worked must not be undone by this
        logger.error("[Atomic Publish] Batch %s: deferred wishlist removal failed "
                     "(entries stay on the wishlist): %s", batch_id, e, exc_info=True)
        return 0
    finally:
        batch['_wishlist_pending'] = []


def _publish_atomic_album(batch_id: str, batch: dict, deps=None) -> bool:
    """#999 atomic album publishing (opt-in): if this batch staged its tracks
    (private mirror, so Plex never saw a partial album), move them into the live
    library NOW — before the batch_complete/scan emit below — then repoint each
    track's DB path and remap the consistency roster to the published paths.

    No-op for every normal download: the batch is only ever marked ``_atomic_active``
    by the pipeline redirect, which itself only fires when the opt-in flag is on
    AND it's a fresh whole-album batch. Any failure leaves the staged files where
    they are (quarantine) and is logged — never a partial library publish."""
    if not batch.get('_atomic_active'):
        return True
    staging_root = batch.get('_atomic_staging_root')
    transfer_dir = batch.get('_atomic_transfer_dir')
    if not staging_root or not transfer_dir or not os.path.isdir(staging_root):
        return True
    try:
        from core.downloads.atomic_album_publish import to_final_path
        from core.imports.file_ops import safe_move_file
        from database.music_database import MusicDatabase

        db = MusicDatabase()

        # Repoint one file, returning how many library rows moved with it --
        # the publish's proof that the catalogue knows where the file went
        # (L2-002). Shared with the startup recovery (#1289); the reasoning for
        # why a zero is evidence on this branch lives with the helper.
        from core.downloads.atomic_recovery import make_db_path_updater
        _db_update = make_db_path_updater(db)

        # never on top of a file that reached the album's folder while this
        # batch was downloading (core/downloads/atomic_recovery.py)
        from core.downloads.atomic_recovery import publish_without_overwriting
        result = publish_without_overwriting(staging_root, transfer_dir, safe_move_file, _db_update)
        if result.get('superseded'):
            logger.warning(
                "[Atomic Publish] Batch %s: %d track(s) were already in the library; those "
                "staged copies went to the recycle bin and the library's files were kept",
                batch_id, result['superseded'])

        # Remap the consistency roster (staged -> final) so the album-consistency
        # pass later in this block operates on the now-published files.
        pubmap = {s: f for s, f in result.get('published', [])}
        for fi in (batch.get('_consistency_files') or []):
            if fi.get('path') in pubmap:
                fi['path'] = pubmap[fi['path']]

        # Each task recorded where its import landed, which for a staged batch
        # is the staging path this publish just emptied. Everything downstream
        # reads that field and would be pointing at a file that no longer
        # exists: playlist materialization collects it to build the playlist
        # folder (core/playlists/materialize_service.py), the downloads API
        # reports it, and the stuck-task resolver checks it for existence.
        for _task_id in (batch.get('queue') or []):
            _task = download_tasks.get(_task_id)
            if not _task:
                continue
            _final = _task.get('final_file_path')
            if _final in pubmap:
                _task['final_file_path'] = pubmap[_final]
                continue
            # Healing for a failed rollback on an earlier attempt: the file is
            # live at its published path while this task still points at the
            # (now gone) staging path, and this retry's pubmap only covers
            # files it moved itself. Recompute where the publish puts this
            # staged path and remap — but ONLY if a file actually exists there,
            # so a genuinely missing file keeps its old pointer for the stuck
            # resolver instead of gaining a fabricated one.
            _expected = to_final_path(_final, staging_root, transfer_dir) if _final else None
            if _expected and _expected != _final and os.path.isfile(_expected) and not os.path.exists(_final):
                logger.warning(
                    "[Atomic Publish] Batch %s: task %s still points at missing staged path %s; "
                    "file found at published path %s — remapping",
                    batch_id, _task_id, _final, _expected)
                _task['final_file_path'] = _expected

        # Per-track work registered the STAGING album folder with the repair
        # worker (now emptied by the publish above), so track-number repair would
        # scan nothing. Re-register the PUBLISHED album folder(s) so the post-batch
        # repair pass runs on the real files, same as a non-atomic album.
        repair_worker = getattr(deps, 'repair_worker', None) if deps is not None else None
        if repair_worker is not None and pubmap:
            for _folder in {os.path.dirname(f) for f in pubmap.values()}:
                try:
                    repair_worker.register_folder(batch_id, _folder)
                except Exception as _reg_err:
                    logger.debug("[Atomic Publish] repair re-register failed for %s: %s",
                                 _folder, _reg_err)

        failures = result.get('failed', [])
        if failures:
            stuck = result.get('rollback_failed', [])
            logger.error(
                "[Atomic Publish] Batch %s NOT published: %d file(s) failed (%s); "
                "everything rolled back to staging for retry%s",
                batch_id, len(failures), failures[0][1] if failures else "unknown",
                f"; {len(stuck)} could not be rolled back" if stuck else "")
            return False
        logger.info("[Atomic Publish] Batch %s: published %d file(s)",
                    batch_id, len(pubmap))

        # #1289: the album is live NOW, so this is the first moment the wishlist
        # rows for its tracks are safe to delete. Per-track completion deferred
        # them here precisely so that a batch which never reached this line
        # leaves every request intact and retryable.
        _settle_deferred_wishlist(batch_id, batch, pubmap)
        return True
    except Exception as e:
        logger.error("[Atomic Publish] Batch %s publish failed (staged files kept): %s",
                     batch_id, e, exc_info=True)
        return False


def _cleanup_private_album_bundle_staging(batch_id: str, batch: dict) -> None:
    """Best-effort cleanup for album-bundle private staging copies.

    Fires when a batch reaches a terminal state. SoulSync's per-batch
    copy lives at ``storage/album_bundle_staging/<batch_id>/`` —
    safe to remove because by the time the batch is "complete" the
    per-track workers have already claimed their files out of staging
    via ``try_staging_match`` and moved them to the Transfer dir.

    Pre-fix this only ran for torrent / usenet bundles because the
    comment was "slskd keeps its own completed folders" — but the
    Soulseek bundle path ALSO copies files into the private staging
    dir (``soulseek_client.py:1599``), so slskd bundle copies were
    leaking forever. Coverage extended to all three bundle-capable
    sources.
    """
    if not batch.get('album_bundle_private_staging'):
        return
    if (batch.get('album_bundle_source') or '').lower() not in _ALBUM_BUNDLE_CLEANED_SOURCES:
        return

    staging_path = batch.get('album_bundle_staging_path')
    if not staging_path:
        return

    path = Path(staging_path)
    expected_name = _safe_batch_dirname(batch_id)
    if path.name != expected_name:
        logger.warning(
            "[Album Bundle] Refusing to clean private staging path with unexpected name: %s",
            staging_path,
        )
        return
    if not path.exists():
        return
    if not path.is_dir():
        logger.warning("[Album Bundle] Refusing to clean non-directory staging path: %s", staging_path)
        return

    try:
        shutil.rmtree(path)
        logger.info("[Album Bundle] Cleaned private staging folder for batch %s: %s", batch_id, staging_path)
    except Exception as exc:
        logger.warning("[Album Bundle] Could not clean private staging folder %s: %s", staging_path, exc)


# A task in one of these left nothing in the release it still needs.
_REMOVE_COMPLETED_TASK_STATUSES = ('completed', 'already_owned')


def _remove_completed_album_bundle(batch_id: str, batch: dict, tasks_snapshot: dict) -> bool:
    """Remove Completed for a usenet album grab, at the end of its batch.

    Only when EVERY task of the batch finished completed (or already owned):
    one failed, not-found or cancelled track keeps the job and its files in
    the client, so the release is still there for a retry or a manual import.
    The staged copies are deleted with the batch, so the client's folder is
    the only copy left. Best-effort; the setting itself is read by the usenet
    plugin (off means nothing happens)."""
    if (batch.get('album_bundle_source') or '').lower() != 'usenet':
        return False
    job_id = batch.get('album_bundle_client_job')
    if not job_id:
        return False
    statuses = [str((task or {}).get('status') or '') for task in (tasks_snapshot or {}).values()]
    queue = batch.get('queue') or []
    if not statuses or len(statuses) < len(queue):
        return False
    left = [s for s in statuses if s not in _REMOVE_COMPLETED_TASK_STATUSES]
    label = batch.get('album_bundle_client_job_label') or ''
    if left:
        logger.info("[Album Bundle] Kept usenet job %s for batch %s: %d of %d track(s) "
                    "did not import", label or job_id, batch_id, len(left), len(statuses))
        return False
    from core.download_plugins.usenet import remove_imported_album_job
    return remove_imported_album_job(str(job_id), label=label)


# Audio a stranded bundle might still be holding. Same list the auto-import
# worker uses; kept local so this module doesn't import the import pipeline.
_ORPHAN_RESCUE_AUDIO_EXTS = {
    '.mp3', '.flac', '.ogg', '.opus', '.m4a', '.aac', '.wav', '.wma',
    '.aiff', '.aif', '.ape',
}


def _dir_holds_audio(path: Path) -> bool:
    try:
        for child in path.rglob('*'):
            if child.is_file() and child.suffix.lower() in _ORPHAN_RESCUE_AUDIO_EXTS:
                return True
    except OSError:
        # Unreadable is not the same as empty. Say yes so the caller keeps it.
        return True
    return False


def _rescue_orphan_staging_dir(entry: Path, rescue_root: str) -> bool:
    """Move a stranded bundle into the recycle bin instead of deleting it.

    Lands at ``<rescue_root>/album_bundle_orphans/<batch dir>/`` and every audio
    file is written into the quarantine manifest, so the files show up in the
    Downloads recycle bin and can be restored like anything else. Returns True
    when the dir was moved off the staging root.
    """
    try:
        from core.library.deleted_quarantine import record_deleted_entry

        dest_parent = Path(rescue_root) / 'album_bundle_orphans'
        dest_parent.mkdir(parents=True, exist_ok=True)
        dest = dest_parent / entry.name
        # A previous rescue of the same batch id would collide; keep both.
        suffix = 1
        while dest.exists():
            dest = dest_parent / f"{entry.name}__{suffix}"
            suffix += 1
        shutil.move(str(entry), str(dest))
        for child in dest.rglob('*'):
            if child.is_file() and child.suffix.lower() in _ORPHAN_RESCUE_AUDIO_EXTS:
                original = str(entry / child.relative_to(dest))
                record_deleted_entry(rescue_root, str(child), original, 'album_bundle_orphan')
        logger.warning(
            "[Album Bundle Sweep] Stranded album bundle %s still had audio in it. "
            "Moved to the recycle bin at %s instead of deleting it.", entry.name, dest,
        )
        return True
    except Exception as exc:
        logger.warning(
            "[Album Bundle Sweep] Could not rescue orphan staging dir %s: %s. "
            "Leaving it on disk rather than deleting it.", entry, exc,
        )
        return False


def sweep_orphan_album_bundle_staging(
    staging_root: str,
    *,
    active_batch_ids: Optional[set] = None,
    rescue_root: Optional[str] = None,
) -> int:
    """Remove orphan per-batch dirs from album-bundle staging.

    An orphan is a ``<staging_root>/<dirname>`` subdir whose ``dirname``
    matches no batch_id in the current ``download_batches`` runtime
    state. Happens when:

    - The app crashed mid-bundle (cleanup never fired).
    - A batch errored on a non-completion code path.
    - A pre-extension Soulseek bundle (where cleanup was gated to
      torrent/usenet) left a copy behind.

    Intended to run ONCE at server startup, before any new batch can
    register an active staging dir. That guarantees ``active_batch_ids``
    is genuinely empty / pre-existing; we don't race a starting batch.

    Returns the count of dirs removed. Safe-by-design:
    - Only touches subdirs of the configured staging root.
    - Each candidate goes through the same ``_safe_batch_dirname``
      name-guard as the per-batch cleanup, so escape-via-symlink
      isn't possible.
    - Refuses to act on non-directories.
    - ``shutil.rmtree`` errors are logged, not raised — sweep must
      not crash app startup over a permission glitch.
    """
    if not staging_root:
        return 0
    root = Path(staging_root)
    if not root.exists() or not root.is_dir():
        return 0

    active = active_batch_ids if active_batch_ids is not None else set()
    # Normalize active batch ids to their on-disk dirname form so the
    # set lookup matches what's actually on disk.
    active_dirnames = {_safe_batch_dirname(bid) for bid in active if bid}

    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError as exc:
        logger.warning("[Album Bundle Sweep] Could not list staging root %s: %s", staging_root, exc)
        return 0

    for entry in entries:
        if not entry.is_dir():
            continue
        # The directory name MUST match what _safe_batch_dirname
        # produces — anything else was hand-created and we leave it
        # alone. Defensive against stray dirs the user might have
        # placed in the staging root.
        if entry.name != _safe_batch_dirname(entry.name):
            continue
        if entry.name in active_dirnames:
            continue
        # An orphan dir can still be holding finished audio: an atomic-album
        # batch that stalled downloaded its tracks here and never got to move
        # them into the library. rmtree destroyed those on the next start, and
        # a user who went looking found their album gone with one INFO line to
        # explain it (#1210). Quarantine instead, the way every other delete
        # path in this app already does.
        if rescue_root and _dir_holds_audio(entry):
            if _rescue_orphan_staging_dir(entry, rescue_root):
                removed += 1
            continue
        try:
            shutil.rmtree(entry)
            removed += 1
            logger.info("[Album Bundle Sweep] Removed orphan staging dir: %s", entry)
        except OSError as exc:
            logger.warning("[Album Bundle Sweep] Could not remove orphan staging dir %s: %s", entry, exc)

    if removed:
        logger.info("[Album Bundle Sweep] Cleaned %d orphan staging dir(s) under %s", removed, staging_root)
    return removed


@dataclass
class LifecycleDeps:
    """Bundle of cross-cutting deps the batch lifecycle needs."""
    config_manager: Any
    automation_engine: Any
    download_monitor: Any
    repair_worker: Any
    mb_worker: Any
    is_shutting_down: Callable[[], bool]
    get_batch_lock: Callable[[str], Any]                    # (batch_id) -> threading.Lock
    submit_download_track_worker: Callable                  # (task_id, batch_id) -> None (submits to executor)
    submit_failed_to_wishlist: Callable[[str], None]                  # async — submits to executor
    submit_failed_to_wishlist_with_auto_completion: Callable[[str], None]  # async — submits to executor
    process_failed_to_wishlist: Callable[[str], None]                 # sync — direct call (used by v2 path)
    process_failed_to_wishlist_with_auto_completion: Callable[[str], None]  # sync — direct call (used by v2 path)
    get_track_artist_name: Callable
    check_and_remove_from_wishlist: Callable
    regenerate_batch_m3u: Callable
    youtube_playlist_states: dict
    tidal_discovery_states: dict
    deezer_discovery_states: dict
    spotify_public_discovery_states: dict
    ensure_wishlist_track_format: Callable | None = None
    ensure_spotify_track_format: Callable | None = None
    # Returns the cap on TOTAL active workers across every batch, or None when
    # no global gate applies (a source that is not rate-limited the way
    # Soulseek is). Optional so a caller that has not been updated keeps the
    # old per-batch behaviour rather than losing its limit entirely.
    get_global_max_concurrent: Callable[[], int | None] | None = None

    def __post_init__(self) -> None:
        if self.ensure_wishlist_track_format is None:
            self.ensure_wishlist_track_format = self.ensure_spotify_track_format
        if self.ensure_spotify_track_format is None:
            self.ensure_spotify_track_format = self.ensure_wishlist_track_format

        if self.ensure_wishlist_track_format is None:
            raise ValueError("LifecycleDeps requires a wishlist track format helper")


# ---------------------------------------------------------------------------
# is_music_batch helper
# ---------------------------------------------------------------------------

# a finished batch is dropped this long after anyone last looked at it.
# counting from completion alone pulled tasks out from under a user still
# picking candidates for the not-found rows in an open modal.
TERMINAL_BATCH_GRACE_SECONDS = 300


def stamp_batches_watched(batch_ids, now: Optional[float] = None) -> None:
    """mark batches as on screen right now. caller holds tasks_lock.

    a wishlist run is split into sibling batches but the modal polls one id,
    so the stamp covers every sibling of the same run."""
    now = time.time() if now is None else now
    wanted = {b for b in (batch_ids or ()) if b in download_batches}
    if not wanted:
        return
    run_ids = {download_batches[b].get('wishlist_run_id') for b in wanted} - {None}
    for bid, batch in download_batches.items():
        if bid in wanted or (run_ids and batch.get('wishlist_run_id') in run_ids):
            batch['_watched_at'] = now


_IN_FLIGHT_TASK_STATES = ('searching', 'downloading', 'queued', 'post_processing')


def batch_has_in_flight_tasks(batch: dict) -> bool:
    """a finished batch can still be moving: a manual candidate pick on one of
    its not-found rows restarts that task. caller holds tasks_lock.

    tasks already counted done (_completed_task_ids) don't hold it, same as the
    healer's active count, so a zombie status can't pin a batch forever."""
    done = batch.get('_completed_task_ids') or set()
    for tid in batch.get('queue') or ():
        task = download_tasks.get(tid)
        if task and tid not in done and task.get('status') in _IN_FLIGHT_TASK_STATES:
            return True
    return False


def terminal_batch_is_stale(batch: dict, now: float) -> bool:
    """true once a finished batch has gone unwatched for the grace window
    and nothing in it is still downloading."""
    completed = batch.get('completion_time')
    if not completed:
        return False
    if batch_has_in_flight_tasks(batch):
        return False
    last_seen = max(completed, batch.get('_watched_at') or 0)
    return now - last_seen > TERMINAL_BATCH_GRACE_SECONDS


def is_music_batch(batch_id: str, batch: Optional[dict] = None) -> bool:
    """Determine if a batch belongs to the music download pipeline.

    Batches that manage their own lifecycle (such as podcast downloads)
    must not be picked up by music download workers, batch healers,
    or the music wishlist failure processor.
    """
    if batch_id == "podcasts":
        return False
    if batch is None:
        batch = download_batches.get(batch_id, {})
    if not isinstance(batch, dict):
        return True
    if batch.get("is_music") is False or batch.get("managed_externally") is True:
        return False
    if batch.get("source_page") == "Podcasts" or batch.get("batch_type") == "podcast":
        return False
    return True


# ---------------------------------------------------------------------------
# start_next_batch_of_downloads
# ---------------------------------------------------------------------------

def start_next_batch_of_downloads(batch_id: str, deps: LifecycleDeps) -> None:
    """Start the next batch of downloads up to the concurrent limit (like GUI)."""
    # ENHANCED: Use batch-specific lock to prevent race conditions when multiple threads
    # try to start workers for the same batch concurrently
    batch_lock = deps.get_batch_lock(batch_id)

    with batch_lock:
        # Prevent starting new tasks if shutting down
        if deps.is_shutting_down():
            logger.info(f"[Batch Manager] Server shutting down - skipping new tasks for batch {batch_id}")
            return

        with tasks_lock:
            if batch_id not in download_batches:
                return

            batch = download_batches[batch_id]
            if not is_music_batch(batch_id, batch):
                logger.info(f"[Batch Manager] Skipping worker dispatch for non-music batch {batch_id}")
                return

            max_concurrent = batch['max_concurrent']
            queue = batch['queue']
            queue_index = batch['queue_index']
            active_count = batch['active_count']

            # THE GLOBAL GATE (#1166).
            #
            # max_concurrent is PER BATCH, and so is the lock above, so nothing
            # stopped two batches each starting "1 of 1" at the same moment. A
            # wishlist that groups tracks into ten album batches therefore ran
            # ten Soulseek searches against a configured limit of one — each
            # batch honestly logging Active: 1/1 while the real total was ten.
            # That is what floods Soulseek and earns a rate-limit.
            #
            # The cap is on the SUM across every batch. Batches are not turned
            # away, only held: a blocked one starts nothing now and is woken by
            # on_download_completed when any batch anywhere frees a slot.
            global_max = None
            if deps.get_global_max_concurrent is not None:
                try:
                    global_max = deps.get_global_max_concurrent()
                except Exception as gate_error:  # noqa: BLE001
                    # A broken gate must not stop downloads entirely; fall back
                    # to the per-batch limit, which is the old behaviour.
                    logger.error(f"[Batch Lock] Global concurrency gate failed, using per-batch limit: {gate_error}")
                    global_max = None

            logger.info(f"[Batch Lock] Starting workers for {batch_id}: active={active_count}, max={max_concurrent}, queue_pos={queue_index}/{len(queue)}, global_max={global_max}")

            if should_defer_batch_start(batch_id, download_batches, download_tasks):
                logger.info(
                    "[Batch Lock] %s yielding to a user-prioritized batch",
                    batch_id,
                )
                return

            # Start downloads up to the concurrent limit
            while active_count < max_concurrent and queue_index < len(queue):
                if global_max is not None:
                    total_active = sum(
                        b.get('active_count', 0)
                        for bid, b in download_batches.items()
                        if is_music_batch(bid, b)
                    )
                    if total_active >= global_max:
                        logger.info(
                            f"[Batch Lock] {batch_id} holding at the GLOBAL limit "
                            f"({total_active}/{global_max} active across all batches) — "
                            f"{len(queue) - queue_index} still queued"
                        )
                        break
                task_id = queue[queue_index]

                # CRITICAL V2 FIX: Skip cancelled tasks instead of trying to restart them
                if task_id in download_tasks:
                    current_status = download_tasks[task_id]['status']
                    if current_status == 'cancelled':
                        logger.warning(f"[Batch Lock] Skipping cancelled task {task_id} (queue position {queue_index + 1})")
                        download_batches[batch_id]['queue_index'] += 1
                        queue_index += 1
                        continue  # Skip to next task without consuming worker slot

                    # IMPORTANT: Set status to 'searching' BEFORE starting worker (like GUI)
                    # Must be done INSIDE the lock to prevent race conditions with status polling
                    download_tasks[task_id]['status'] = 'searching'
                    download_tasks[task_id]['status_change_time'] = time.time()
                    logger.info(f"[Batch Manager] Set task {task_id} status to 'searching'")
                else:
                    logger.warning(f"[Batch Lock] Task {task_id} not found in download_tasks - skipping")
                    download_batches[batch_id]['queue_index'] += 1
                    queue_index += 1
                    continue

                # CRITICAL FIX: Submit to executor BEFORE incrementing counters to prevent ghost workers
                try:
                    # Submit to executor first - this can fail
                    deps.submit_download_track_worker(task_id, batch_id)

                    # Only increment counters AFTER successful submit
                    download_batches[batch_id]['active_count'] += 1
                    download_batches[batch_id]['queue_index'] += 1

                    logger.info(f"[Batch Lock] Started download {queue_index + 1}/{len(queue)} - Active: {active_count + 1}/{max_concurrent}")

                    # Update local counters for next iteration
                    active_count += 1
                    queue_index += 1

                except Exception as submit_error:
                    logger.error(f"[Batch Lock] CRITICAL: Failed to submit task {task_id} to executor: {submit_error}")
                    logger.info("[Batch Lock] Worker slot NOT consumed - preventing ghost worker")

                    # Reset task status since worker never started
                    if task_id in download_tasks:
                        download_tasks[task_id]['status'] = 'failed'
                        logger.error(f"[Batch Lock] Set task {task_id} status to 'failed' due to submit failure")

                    # Don't increment counters - no worker was actually started
                    # This prevents the "ghost worker" issue where active_count is incremented but no actual worker runs
                    break  # Stop trying to start more workers if executor is failing

            logger.info(f"[Batch Lock] Finished starting workers for {batch_id}: final_active={download_batches[batch_id]['active_count']}, max={max_concurrent}")


# ---------------------------------------------------------------------------
# on_download_completed
# ---------------------------------------------------------------------------

# Statuses that mean "this task will not do any more work". `already_owned` is
# here because a task that stood down against a sibling that already has the
# file has genuinely finished — leaving it out let a deduped task hold its batch
# in 'downloading' forever, since the batch waits for every queue entry to reach
# a terminal state.
_FINISHED_TASK_STATUSES = ('completed', 'failed', 'cancelled', 'not_found',
                           'already_owned',
                           # waits for a cooled source (#2414): the batch is
                           # done with it, the track retries on its own
                           'waiting_source')


def _wake_waiting_batches(finished_batch_id: str, deps: LifecycleDeps) -> None:
    """Offer a just-freed worker slot to the batches the global gate is holding.

    Without this the cap would turn a concurrency bug into a stall, which is
    worse: a freed slot was only ever offered back to the batch that freed it,
    which is fine when every batch has its own limit and useless when they share
    one.

    Called on BOTH completion paths. The batch finishing its LAST task returns
    early — and that is exactly when a slot frees and somebody else should get
    it, so waking only on the "more work to do" path misses the common case
    entirely. (It did; a test caught it.)

    Each woken batch re-checks the cap itself under its own lock, so this is a
    nudge rather than a decision. The list is built under tasks_lock and the
    calls made outside it: start_next_batch_of_downloads takes the batch lock
    and THEN tasks_lock, so calling it while holding tasks_lock inverts that
    order — the deadlock this codebase has already been bitten by.
    """
    if deps.get_global_max_concurrent is None:
        with tasks_lock:
            has_promoted_batch = (
                top_promoted_batch_id(download_batches, download_tasks) is not None
            )
        if not has_promoted_batch:
            return

    waiting = []
    try:
        with tasks_lock:
            for other_id, other in download_batches.items():
                if other_id == finished_batch_id:
                    continue
                if not is_music_batch(other_id, other):
                    continue
                if other.get('phase') in ('complete', 'error', 'cancelled', 'failed'):
                    continue
                if other.get('queue_index', 0) < len(other.get('queue', [])):
                    waiting.append(other_id)
    except Exception as scan_error:  # noqa: BLE001
        logger.error(f"[Batch Manager] Could not scan for waiting batches: {scan_error}")
        return

    # STOP AS SOON AS THE LIMIT REFILLS. One slot freed, so usually one batch
    # can take it — waking the other thirty-seven would have each of them
    # acquire two locks only to find the limit full and log about it. Re-reading
    # the total between wakes keeps a completion O(batches that can actually
    # start) instead of O(all batches).
    try:
        global_max = deps.get_global_max_concurrent()
    except Exception:  # noqa: BLE001
        global_max = None

    waiting.sort(
        key=lambda bid: batch_wake_sort_key(bid, download_batches.get(bid, {}))
    )
    for other_id in waiting:
        if global_max is not None:
            with tasks_lock:
                total_active = sum(
                    b.get('active_count', 0)
                    for bid, b in download_batches.items()
                    if is_music_batch(bid, b)
                )
            if total_active >= global_max:
                break
        try:
            start_next_batch_of_downloads(other_id, deps)
        except Exception as wake_error:  # noqa: BLE001
            logger.error(f"[Batch Manager] Error waking batch {other_id}: {wake_error}")


def _adopt_loose_tracks(cons_files, tag: str, album_context=None) -> None:
    """the non-album-batch half of the consistency pass. file i/o only, no
    network, non-fatal: a failure here must never hold up batch completion.

    a pinned edition wins, same as the album path: the per-track tagger
    already wrote the release the user chose, and the siblings may predate
    the pin. adopting from them would undo the choice."""
    try:
        from core.album_consistency import adopt_sibling_tags_for_loose_tracks
        from core.metadata.common import get_file_lock
        from core.metadata.musicbrainz_tags import selected_release_id
        if selected_release_id(album_context):
            logger.info(f"{tag} Loose track(s) keep the pinned release; not adopting folder tags")
            return
        outcome = adopt_sibling_tags_for_loose_tracks(cons_files, file_lock_fn=get_file_lock)
        if outcome.get('written'):
            logger.info(f"{tag} {outcome['written']}/{outcome['total_files']} loose track(s) "
                        f"adopted the album tags already on disk")
        elif outcome.get('gated'):
            logger.info(f"{tag} {outcome['gated']} loose track(s) left alone: album tag differs from the folder's")
    except Exception as cons_err:
        logger.error(f"{tag} Loose-track adoption failed (non-fatal): {cons_err}")


# a batch that downloaded something while others were still going. the last
# batch to finish scans for it. CALLED UNDER tasks_lock, like its reader.
_scan_owed = False


def _other_music_batches_pending(batch_id: str) -> bool:
    """any other music batch still queued or running. CALLED UNDER tasks_lock."""
    for other_id, other in download_batches.items():
        if other_id == batch_id or not isinstance(other, dict):
            continue
        if not is_music_batch(other_id, other):
            continue
        if other.get('phase') not in ('complete', 'error', 'cancelled', 'failed'):
            return True
    return False


def _credit_name(value) -> str:
    """A name out of a dict-or-string artist/album value."""
    if isinstance(value, dict):
        value = value.get('name')
    return str(value).strip() if value else ''


def _batch_event_credits(batch: dict, queue: list) -> dict:
    """artist / title / album for the batch_complete event.

    An album batch carries its artist and album in the batch's own contexts.
    The wishlist's catch-all batches ("Wishlist (Auto - Albums)", singles and
    residual tracks) carry neither, so the notification could not say what
    arrived. Fall back to the tracks that actually finished: one artist is
    named, several read "A, B +2", and title / album are filled only when
    exactly one track finished (a list of titles would not fit a notification).
    CALLED UNDER tasks_lock.
    """
    artist = _credit_name(batch.get('artist_context'))
    album = _credit_name(batch.get('album_context'))
    title = ''

    done = [download_tasks[tid].get('track_info') or {} for tid in queue
            if tid in download_tasks and download_tasks[tid].get('status') == 'completed']
    if len(done) == 1:
        title = _credit_name(done[0].get('name'))
        album = album or _credit_name(done[0].get('album'))
    if not artist and done:
        names = []
        for info in done:
            artists = info.get('artists')
            first = artists[0] if isinstance(artists, list) and artists else info.get('artist')
            name = _credit_name(first)
            if name and name not in names:
                names.append(name)
        if names:
            artist = ', '.join(names[:2]) + (f' +{len(names) - 2}' if len(names) > 2 else '')
    return {'artist': artist, 'title': title, 'album': album}


def _mark_batch_complete(batch_id: str, batch: dict, deps: LifecycleDeps, *,
                         queue: list, finished_count: int, tag: str) -> dict:
    """Flip a finished batch to 'complete' and do the bookkeeping that has to
    happen under tasks_lock: the phase itself, sync history, the activity line,
    the batch_complete event, the discovery-state phases and the monitor.
    Returns what the out-of-lock half needs: the m3u rows and a snapshot of
    this batch's tasks. CALLED UNDER tasks_lock.

    NOTE: the private staging rmtree deliberately lives in
    _run_batch_completion_side_effects (the out-of-lock half): it is
    synchronous file I/O that used to run here under the global lock.

    one function for both completion paths. check_batch_completion_v2 (the
    cancel and batch-healing path) used to carry its own copy of this block
    and that copy had no sync-history write and no m3u regen, so a sync whose
    last track was cancelled sat in the history as "In progress" forever."""
    batch['phase'] = 'complete'
    batch['completion_time'] = time.time()  # Track when batch completed

    # Sync history: read download_tasks here, under the lock; the write is the
    # first thing the out-of-lock half does. writing here held tasks_lock (and
    # every downloads page) for as long as the db write lock was busy
    from core.downloads.history import build_sync_history_completion
    history_payload = build_sync_history_completion(batch_id, batch)

    # Add activity for batch completion
    playlist_name = batch.get('playlist_name', 'Unknown Playlist')
    failed_count = len(batch.get('permanently_failed_tracks', []))
    successful_downloads = finished_count - failed_count
    add_activity_item("", "Download Batch Complete", f"'{playlist_name}' - {successful_downloads} tracks downloaded", "Now")

    # Emit batch_complete event for automation engine (only if something downloaded).
    # #1615: a wishlist run is one batch per album, and each one fired its own
    # library scan. the scan now waits for the last music batch, which also
    # pays the scan an earlier batch owed even when it downloaded nothing.
    global _scan_owed
    more_pending = _other_music_batches_pending(batch_id)
    if successful_downloads > 0 or (_scan_owed and not more_pending):
        _scan_owed = more_pending
        try:
            if deps.automation_engine:
                _credits = _batch_event_credits(batch, queue)
                from core.automation.owners import owned
                # the batch's profile; a batch that downloaded nothing and
                # only pays an earlier batch's scan is the install's
                deps.automation_engine.emit('batch_complete', owned({
                    'playlist_name': playlist_name,
                    'artist': _credits['artist'],
                    'title': _credits['title'],
                    'album': _credits['album'],
                    'total_tracks': str(len(queue)),
                    'completed_tracks': str(successful_downloads),
                    'failed_tracks': str(failed_count),
                    'more_batches_pending': 'true' if more_pending else 'false',
                }, batch.get('profile_id') if successful_downloads > 0 else None))
        except Exception as e:
            logger.debug("batch_complete emit failed: %s", e)

    # Update the discovery-state phase for the playlist source this batch came from
    playlist_id = batch.get('playlist_id')
    for prefix, states, label in (
        ('youtube_', deps.youtube_playlist_states, 'YouTube'),
        ('tidal_', deps.tidal_discovery_states, 'Tidal'),
        ('deezer_', deps.deezer_discovery_states, 'Deezer'),
        ('spotify_public_', deps.spotify_public_discovery_states, 'Spotify Public'),
    ):
        if playlist_id and playlist_id.startswith(prefix):
            key = playlist_id.replace(prefix, '')
            if key in states:
                states[key]['phase'] = 'download_complete'
                logger.info(f"{tag} Updated {label} playlist {key} to download_complete phase")

    logger.info(f"{tag} Batch {batch_id} complete - stopping monitor")
    deps.download_monitor.stop_monitoring(batch_id)

    # what the out-of-lock half reads: the m3u rows and this batch's tasks as
    # they are right now, so it never has to touch download_tasks unlocked
    m3u_tracks = []
    tasks_snapshot = {}
    for tid in queue:
        task = download_tasks.get(tid)
        if task is None:
            continue
        tasks_snapshot[tid] = dict(task)
        # already_owned: another batch fetched this exact recording (the
        # cross-batch dedup); it is in the playlist all the same
        if task.get('status') in ('completed', 'already_owned'):
            ti = task.get('track_info', {})
            artists = ti.get('artists', [])
            artist_str = artists[0] if isinstance(artists, list) and artists else ''
            if isinstance(artist_str, dict):
                artist_str = artist_str.get('name', '')
            m3u_tracks.append({
                'name': ti.get('name', ''),
                'artist': artist_str,
                'duration_ms': ti.get('duration_ms', 0),
            })

    if is_music_batch(batch_id, batch):
        # Mark that wishlist processing is starting (prevents premature cleanup)
        batch['wishlist_processing_started'] = True
    else:
        batch['wishlist_processing_complete'] = True

    return {'m3u_tracks': m3u_tracks, 'tasks_snapshot': tasks_snapshot,
            'successful_downloads': successful_downloads,
            'history_payload': history_payload}


def _run_batch_completion_side_effects(batch_id: str, batch: dict, deps: LifecycleDeps,
                                       outcome: dict, *, tag: str) -> None:
    """The slow half of a completed batch: the album-bundle staging rmtree, m3u
    regen, playlist folders, the track-number repair hand-off and the album
    consistency pass. File i/o and MusicBrainz lookups, so it runs OUTSIDE
    tasks_lock: it used to run inside it, and every status poll and every
    other batch's completion callback waited on a rate-limited MusicBrainz
    search and a tag rewrite of every file in the album. Nothing here needs
    the lock: the batch is already 'complete' and the tasks it reads are a
    snapshot taken under it."""
    tasks_snapshot = outcome.get('tasks_snapshot') or {}

    # sync history, built under the lock in _mark_batch_complete
    try:
        from core.downloads.history import write_sync_history_completion
        from database.music_database import MusicDatabase
        write_sync_history_completion(MusicDatabase(), batch_id, outcome.get('history_payload'))
    except Exception as _hist_err:  # noqa: BLE001 — the batch is already complete
        logger.warning(f"{tag} Could not write sync history: {_hist_err}")

    # ALBUM-BUNDLE STAGING CLEANUP: the synchronous shutil.rmtree of the
    # private staging tree. Runs here — outside the global lock — instead of
    # in _mark_batch_complete, so a large staging tree can't stall the
    # monitor ticks or other batches' completions.
    try:
        _cleanup_private_album_bundle_staging(batch_id, batch)
    except Exception as _stage_err:  # noqa: BLE001 — best-effort, batch is already complete
        logger.warning(f"{tag} Album-bundle staging cleanup failed (non-fatal): {_stage_err}")

    # Remove Completed for a usenet album grab: only now, with every track's
    # outcome known (and never while any task could still read the release)
    try:
        _remove_completed_album_bundle(batch_id, batch, tasks_snapshot)
    except Exception as _rc_err:  # noqa: BLE001 — best-effort, batch is already complete
        logger.warning(f"{tag} Remove Completed for the album grab failed (non-fatal): {_rc_err}")

    # post-download playlist sync: note which playlists this batch fed. db
    # lookups, so it lives out here and not under tasks_lock
    if outcome.get('successful_downloads', 0) > 0:
        try:
            from core.playlists.library_check import check_after_downloads
            from core.sync.post_download_sync import register_completed_playlist_batch
            from database.music_database import MusicDatabase
            _db = MusicDatabase()
            check_after_downloads(_db, register_completed_playlist_batch(
                batch, tasks_snapshot=tasks_snapshot, database=_db))
        except Exception as reg_err:  # noqa: BLE001 - best-effort, batch is already complete
            logger.debug("register_completed_playlist_batch failed: %s", reg_err)

    # M3U REGENERATION: Regenerate M3U with real library paths now that
    # all post-processing (tagging, moving, DB writes) is complete.
    # The frontend M3U save may fire too early — this ensures paths resolve.
    if deps.config_manager.get('m3u_export.enabled', False):
        try:
            if outcome.get('m3u_tracks'):
                deps.regenerate_batch_m3u(batch, outcome['m3u_tracks'])
        except Exception as m3u_err:
            logger.error(f"[M3U] Error regenerating M3U on batch complete: {m3u_err}")

    # PLAYLIST MATERIALIZE: one path-independent reconcile — drop this
    # batch's newly-resolved tracks into the right Playlists/<name>/
    # folders. Covers an organize-by-playlist download AND a late
    # wishlist arrival (via each track's playlist provenance). Built
    # from the batch's own captured paths — non-fatal, derived view.
    try:
        from core.playlists.materialize_service import reconcile_batch_playlists
        from database.music_database import MusicDatabase
        for _pl_name, _mat in reconcile_batch_playlists(MusicDatabase(), batch, tasks_snapshot, deps.config_manager):
            logger.info(
                f"[Playlist Folder] Rebuilt '{_mat.playlist_dir}': "
                f"{_mat.linked} linked, {_mat.copied} copied, "
                f"{_mat.unchanged} unchanged, {_mat.removed_stale} stale removed"
                + (" (symlinks unsupported here → copied)" if _mat.fellback else "")
            )
    except Exception as _mat_err:
        logger.error(f"[Playlist Folder] Materialize failed (non-fatal): {_mat_err}")

    # REPAIR: Scan all album folders from this batch for track number issues
    if deps.repair_worker:
        deps.repair_worker.process_batch(batch_id)

    # ALBUM CONSISTENCY: Picard-style post-batch pass — pick ONE MusicBrainz
    # release and overwrite album-level tags on all files to guarantee consistency.
    # This is the safety net: even if per-track MB lookups drifted (different cache
    # keys, API hiccups), this pass forces every file to share the same release MBID,
    # album artist ID, release group ID, etc. — preventing Navidrome album splits.
    _cons_files = list(batch.get('_consistency_files') or [])
    cons_tag = f"[Album Consistency{' V2' if 'V2' in tag else ''}]"
    if batch.get('is_album_download') and _cons_files and len(_cons_files) >= 2:
        _cons_album = batch.get('album_context', {})
        _cons_artist = batch.get('artist_context', {})
        _cons_album_name = _cons_album.get('name', '') if isinstance(_cons_album, dict) else ''
        _cons_artist_name = _cons_artist.get('name', '') if isinstance(_cons_artist, dict) else ''
        if _cons_album_name and _cons_artist_name:
            try:
                _cons_mb_svc = deps.mb_worker.mb_service if deps.mb_worker else None
                if _cons_mb_svc and deps.config_manager.get('musicbrainz.embed_tags', True):
                    from core.album_consistency import run_album_consistency
                    from core.metadata.musicbrainz_tags import selected_release_id
                    from core.metadata.common import get_file_lock
                    _cons_barcode = _cons_album.get('upc') or _cons_album.get('barcode') if isinstance(_cons_album, dict) else None
                    _cons_result = run_album_consistency(
                        file_infos=_cons_files,
                        album_name=_cons_album_name,
                        artist_name=_cons_artist_name,
                        mb_service=_cons_mb_svc,
                        total_discs=_cons_album.get('total_discs', 1),
                        release_mbid=selected_release_id(_cons_album),
                        file_lock_fn=get_file_lock,
                        barcode=_cons_barcode,
                        total_tracks=_cons_album.get('total_tracks', 0),
                    )
                    if _cons_result.get('success'):
                        logger.info(f"{cons_tag} {_cons_result['tags_written']}/{_cons_result['total_files']} files "
                              f"harmonized to release {_cons_result.get('release_mbid', '')[:8]}...")
                    elif _cons_result.get('error'):
                        logger.error(f"{cons_tag} Skipped: {_cons_result['error']}")
            except Exception as cons_err:
                logger.error(f"{cons_tag} Failed (non-fatal): {cons_err}")
    elif _cons_files:
        # not an album batch (a search pick, a wishlist track, the one
        # missing song): the file still has to join whatever album is
        # already in its folder, or navidrome shows two albums
        _adopt_loose_tracks(_cons_files, cons_tag, batch.get('album_context'))

    # a track whose own musicbrainz lookup failed (a 503) has no release id
    # while the rest of its album has one, and the pass above asks musicbrainz
    # again, so it fails just when it is needed (jojo5568). the answer is in
    # the album's other files: no network
    if _cons_files:
        from core.album_consistency import fill_album_release_ids
        fill_album_release_ids([fi.get('path') for fi in _cons_files], cons_tag)

    # LIDARR HANDOFF (lidarr_download.import_through_lidarr): Lidarr imports
    # the batch into the library. Last, because it identifies each file by the
    # album tags the consistency pass above has just made agree.
    try:
        from core.downloads.lidarr_handoff import hand_batch_to_lidarr
        hand_batch_to_lidarr(batch_id, batch, tasks_snapshot)
    except Exception as _handoff_err:  # noqa: BLE001 — the batch is already complete
        logger.warning(f"{tag} Lidarr handoff failed (files stay in the Lidarr imports folder): {_handoff_err}")


_WISHLIST_BATCH_IDS = ('wishlist', 'wishlist_manual')


def stamp_wishlist_failure_now(batch: dict, track_info: dict, *, start=None) -> bool:
    """Count a wishlist track's failed attempt the moment its task fails.

    The attempt used to be stamped only when the whole batch finished
    (``add_failed_tracks_to_wishlist``), so a restart in the middle of a
    batch lost every failure it had seen: those tracks still read as never
    tried, and a cycle taking the least-tried tracks first picked them again
    ahead of tracks that had never had a turn (dec 11). The row is already on
    the wishlist for a wishlist batch, so the stamp can happen now; the batch
    end skips a track marked ``attempt_stamped``. Other batches keep the
    batch-end stamp (their rows are added there, add-then-stamp). The write
    runs off the caller's thread: this is called with tasks_lock held."""
    if not isinstance(batch, dict) or batch.get('playlist_id') not in _WISHLIST_BATCH_IDS:
        return False
    if batch.get('requeue_failed_to_wishlist', True) is False:
        return False
    track_data = track_info.get('track_data') or {}
    if not isinstance(track_data, dict) or not track_data.get('id'):
        return False
    track_info['attempt_stamped'] = True
    profile_id = batch.get('profile_id', 1)
    reason = track_info.get('failure_reason', '')

    def _stamp():
        try:
            from core.wishlist.processing import record_failed_attempt
            from core.wishlist.service import get_wishlist_service
            record_failed_attempt(get_wishlist_service(), track_data, reason, profile_id)
        except Exception as e:  # noqa: BLE001 - best effort, like the batch-end stamp
            logger.debug("early wishlist attempt stamp failed: %s", e)

    if start is not None:
        start(_stamp)
    else:
        threading.Thread(target=_stamp, name='wishlist-attempt-stamp', daemon=True).start()
    return True


def on_download_completed(batch_id: str, task_id: str, success: bool, deps: LifecycleDeps) -> None:
    """Handle a finished task, then offer the freed slot to whoever is waiting.

    A wrapper, because the slot has to be offered on EVERY exit path and always
    with tasks_lock released. The inner function returns early when its batch
    finishes its last task — which is exactly when a slot frees and somebody
    else should get it — and it does so from deep inside the lock. Waking from
    in there deadlocks the engine outright: threading.Lock is not reentrant and
    the wake needs the same lock. Both mistakes were made on the way here; the
    first was caught by a test that failed, the second by one that hung.

    `finally`, not a trailing call: the lock is released by the time the inner
    function has returned, and a slot may have freed even if it raised.
    """
    near_misses = _take_near_misses(batch_id, task_id, success)
    try:
        _on_download_completed(batch_id, task_id, success, deps)
    finally:
        _wake_waiting_batches(batch_id, deps)
        if near_misses:
            _clear_near_misses(near_misses)


def _take_near_misses(batch_id: str, task_id: str, success: bool) -> list:
    """The quarantined near-misses a finished task leaves for clearing:
    its earlier candidates when it imported, everything when an automatic
    upgrade gave up (the current file stays). Taken off the task under the
    lock; the files move after it, outside the lock."""
    try:
        from core.downloads import near_misses
        with tasks_lock:
            task = download_tasks.get(task_id)
            if task is None:
                return []
            imported = bool(success) and task.get('status') in ('completed', 'post_processing')
            return near_misses.take_entries_to_clear(
                task, download_batches.get(batch_id), imported)
    except Exception as exc:  # noqa: BLE001 - review cleanup never blocks a completion
        logger.debug("near-miss lookup for %s failed: %s", task_id, exc)
        return []


def _clear_near_misses(entry_ids: list) -> None:
    try:
        from core.downloads import near_misses
        near_misses.clear_after_task(entry_ids)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not clear near-misses %s: %s", entry_ids, exc)


def _on_download_completed(batch_id: str, task_id: str, success: bool, deps: LifecycleDeps) -> None:
    """Called when a download completes to start the next one in queue."""
    batch_done = False
    completion = None
    is_auto_batch = False
    with tasks_lock:
        if batch_id not in download_batches:
            logger.warning(f"[Batch Manager] Batch {batch_id} not found for completed task {task_id}")
            return

        # Guard against double-calling: track which tasks have already been completed
        # This prevents active_count from being decremented multiple times for the same task
        # (e.g. status polling and post-processing both observe the same terminal task)
        # NOTE: On duplicate calls, we skip decrement/tracking but STILL check batch completion.
        # This is critical because the first call may see the task in 'post_processing' (not finished),
        # and the second call (from post-processing worker) arrives after the task is truly 'completed'.
        # Without the fallthrough, batch_complete would never be emitted.
        completed_tasks = download_batches[batch_id].setdefault('_completed_task_ids', set())
        _is_duplicate_completion = task_id in completed_tasks
        if _is_duplicate_completion:
            logger.info(f"[Batch Manager] Task {task_id} already completed — skipping decrement, still checking batch completion")
            # Set terminal status so the monitor loop stops re-processing this task
            if task_id in download_tasks and download_tasks[task_id].get('status') in ('downloading', 'queued'):
                download_tasks[task_id]['status'] = 'completed'
            # Fall through to batch completion check below (don't return)
        else:
            completed_tasks.add(task_id)

        if not _is_duplicate_completion:
            # Track failed/cancelled tasks in batch state (replicating sync.py)
            if not success and task_id in download_tasks:
                task = download_tasks[task_id]
                task_status = task.get('status', 'unknown')

                # Build track_info structure matching sync.py's permanently_failed_tracks format
                original_track_info = task.get('track_info', {})

                # Ensure wishlist track has proper structure for wishlist service
                wishlist_track_data = deps.ensure_wishlist_track_format(original_track_info)

                track_info = {
                    'download_index': task.get('track_index', 0),
                    'table_index': task.get('track_index', 0),
                    'track_name': original_track_info.get('name', 'Unknown Track'),
                    'artist_name': deps.get_track_artist_name(original_track_info),
                    'retry_count': task.get('retry_count', 0),
                    'track_data': wishlist_track_data,
                    'spotify_track': wishlist_track_data,  # Backward-compatible alias for older callers
                    # a failed download keeps the task's own reason (tidal said no,
                    # the transfer stalled, ...). a bare 'Download failed' left the
                    # wishlist saying "keeps failing" with nothing to go on.
                    # a not found used to store a bare 'No matching track found',
                    # so the wishlist couldn't say which searches ran or what they
                    # turned up (#1981). the task's own words follow it now. the
                    # prefix stays, the wishlist files rows by it
                    'failure_reason': 'Download cancelled' if task_status == 'cancelled' else (
                        ('No matching track found' + (f". {task['error_message']}" if task.get('error_message') else ''))
                        if task_status == 'not_found' else (task.get('error_message') or 'Download failed')),
                    'candidates': task.get('cached_candidates', []),  # Include search results if available
                    'upgrade_settled': bool(task.get('upgrade_settled')),
                }

                if task_status == 'cancelled':
                    download_batches[batch_id]['cancelled_tracks'].add(task.get('track_index', 0))
                    logger.warning(f"[Batch Manager] Added cancelled track to batch tracking: {track_info['track_name']}")
                    add_activity_item("", "Download Cancelled", f"'{track_info['track_name']}'", "Now")
                elif task_status in ('failed', 'not_found'):
                    stamp_wishlist_failure_now(download_batches[batch_id], track_info)
                    download_batches[batch_id]['permanently_failed_tracks'].append(track_info)
                    if task_status == 'not_found':
                        logger.info(f"[Batch Manager] Added not-found track to batch tracking: {track_info['track_name']}")
                        add_activity_item("", "Not Found", f"'{track_info['track_name']}'", "Now")
                    else:
                        logger.error(f"[Batch Manager] Added failed track to batch tracking: {track_info['track_name']}")
                        add_activity_item("", "Download Failed", f"'{track_info['track_name']}'", "Now")

                    try:
                        if deps.automation_engine:
                            from core.automation.owners import owned
                            _owner = (download_tasks.get(task_id) or {}).get('profile_id') \
                                or download_batches[batch_id].get('profile_id')
                            deps.automation_engine.emit('download_failed', owned({
                                'artist': track_info.get('artist_name', ''),
                                'title': track_info.get('track_name', ''),
                                'reason': track_info.get('failure_reason', 'Unknown'),
                            }, _owner))
                    except Exception as e:
                        logger.debug("download_failed emit failed: %s", e)

            # WISHLIST REMOVAL: Handle successful downloads for wishlist removal
            if success and task_id in download_tasks:
                try:
                    task = download_tasks[task_id]
                    track_info = task.get('track_info', {})
                    logger.info(f"[Batch Manager] Successful download - checking wishlist removal for task {task_id}")

                    # Add activity for successful download
                    track_name = track_info.get('name', 'Unknown Track')

                    # Safely extract artist name (handle both list and string formats)
                    artists = track_info.get('artists', [])
                    if isinstance(artists, list) and len(artists) > 0:
                        first_artist = artists[0]
                        artist_name = first_artist.get('name', 'Unknown Artist') if isinstance(first_artist, dict) else str(first_artist)
                    elif isinstance(artists, str):
                        artist_name = artists
                    else:
                        artist_name = 'Unknown Artist'

                    add_activity_item("", "Download Complete", f"'{track_name}' by {artist_name}", "Now")

                    # Try to remove from wishlist using track info
                    if track_info:
                        # Create a context-like structure for the wishlist removal function
                        context = {
                            'track_info': track_info,
                            'original_search_result': track_info,  # fallback
                        }
                        # #1289: this context is built from track_info alone, so
                        # it never carried any evidence the download actually
                        # reached the library — which is how a file still in the
                        # downloads folder (the verification worker's no-context
                        # branch) and a file still in atomic staging both got
                        # their wishlist rows deleted. final_file_path is set by
                        # the importer only when a file really landed; the guard
                        # in check_and_remove_from_wishlist refuses without it.
                        deps.check_and_remove_from_wishlist(
                            context,
                            published_path=task.get('final_file_path'),
                            batch_id=batch_id,
                            quiet_refusal=True,
                        )
                except Exception as wishlist_error:
                    logger.error(f"[Batch Manager] Error checking wishlist removal for successful download: {wishlist_error}")

            # Decrement active count
            old_active = download_batches[batch_id]['active_count']
            download_batches[batch_id]['active_count'] -= 1
            new_active = download_batches[batch_id]['active_count']

            (logger.info if success else logger.warning)(f"[Batch Manager] Task {task_id} completed ({'success' if success else 'failed/cancelled'}). Active workers: {old_active} → {new_active}/{download_batches[batch_id]['max_concurrent']}")

        # ENHANCED: Always check batch completion after any task completes (including duplicate calls)
        # This ensures completion is detected even when mixing normal downloads with cancelled tasks
        logger.info(f"[Batch Manager] Checking batch completion after task {task_id} completed")

        # FIXED: Check if batch is truly complete (all tasks finished, not just workers freed)
        batch = download_batches[batch_id]
        all_tasks_started = batch['queue_index'] >= len(batch['queue'])
        no_active_workers = batch['active_count'] == 0

        # Count actually finished tasks (completed, failed, or cancelled)
        # CRITICAL: Don't include 'post_processing' as finished - it's still in progress (unless stuck)!
        # CRITICAL: Don't include 'searching' as finished - task is being retried (unless stuck)!
        finished_count = 0
        retrying_count = 0
        queue = batch.get('queue', [])
        current_time = time.time()
        for queue_task_id in queue:
            if queue_task_id in download_tasks:
                task = download_tasks[queue_task_id]
                task_status = task['status']

                # STUCK DETECTION: Force fail tasks that have been in transitional states too long
                if task_status == 'searching':
                    task_age = current_time - task.get('status_change_time', current_time)
                    if task_age > 600:  # 10 minutes
                        logger.info(f"⏰ [Stuck Detection] Task {queue_task_id} stuck in searching for {task_age:.0f}s - forcing not_found")
                        task['status'] = 'not_found'
                        task['error_message'] = f'Search stuck for {int(task_age // 60)} minutes with no results — timed out'
                        finished_count += 1
                    else:
                        retrying_count += 1
                elif task_status == 'post_processing':
                    task_age = current_time - task.get('status_change_time', current_time)
                    if task_age > _POST_PROCESSING_STUCK_TIMEOUT:
                        new_status = _resolve_stuck_post_processing_status(task)
                        if new_status == 'completed':
                            logger.info(f"⏰ [Stuck Detection] Task {queue_task_id} stuck in post_processing for {task_age:.0f}s but file exists — completing")
                            task['status'] = 'completed'
                        else:
                            logger.warning(f"⏰ [Stuck Detection] Task {queue_task_id} stuck in post_processing for {task_age:.0f}s with no output file — marking failed")
                            task['status'] = 'failed'
                            task['error_message'] = 'Post-processing timed out without producing a file'
                        finished_count += 1
                    else:
                        retrying_count += 1
                elif task_status in _FINISHED_TASK_STATUSES:
                    finished_count += 1
            else:
                # Task ID in queue but not in download_tasks - treat as completed to prevent blocking
                logger.warning(f"[Orphaned Task] Task {queue_task_id} in queue but not in download_tasks - counting as finished")
                finished_count += 1

        all_tasks_truly_finished = finished_count >= len(queue)
        has_retrying_tasks = retrying_count > 0

        if all_tasks_started and no_active_workers and all_tasks_truly_finished and not has_retrying_tasks:
            logger.info(f"[Batch Manager] Batch {batch_id} truly complete - all {finished_count}/{len(queue)} tasks finished - processing failed tracks to wishlist")
        elif all_tasks_started and no_active_workers and has_retrying_tasks:
            logger.warning(f"[Batch Manager] Batch {batch_id}: all workers free but {retrying_count} tasks retrying - continuing monitoring")
        elif all_tasks_started and no_active_workers:
            # This used to incorrectly mark batch as complete!
            logger.info(f"[Batch Manager] Batch {batch_id}: all workers free but only {finished_count}/{len(queue)} tasks finished - continuing monitoring")

        if all_tasks_started and no_active_workers and all_tasks_truly_finished and not has_retrying_tasks:

            # Check if this is an auto-initiated batch
            is_auto_batch = batch.get('auto_initiated', False)

            # Terminal batches must not publish again after exhaustion or cancellation.
            if batch.get('phase') not in ('complete', 'error', 'cancelled', 'failed'):
                # #999 atomic album publish (opt-in, no-op unless staged): move
                # the staged album into the live library BEFORE anything is
                # marked complete, so Plex sees the whole album at once.
                #
                # L2-002: the publish decides whether this batch IS complete. A
                # failed publish leaves staged files in place for retry. We allow
                # up to _ATOMIC_PUBLISH_MAX_ATTEMPTS retries (spaced by the 30s
                # healing loop) before forcing 'error' so the batch never blocks
                # wishlist processing permanently (#1277).
                if not _publish_atomic_album(batch_id, batch, deps):
                    attempts = batch.get('_atomic_publish_attempts', 0) + 1
                    batch['_atomic_publish_attempts'] = attempts
                    if attempts < _ATOMIC_PUBLISH_MAX_ATTEMPTS:
                        logger.error(
                            "[Batch Manager] Batch %s: atomic album publish failed "
                            "(attempt %d/%d) — staged files kept for retry on next "
                            "healing pass", batch_id, attempts, _ATOMIC_PUBLISH_MAX_ATTEMPTS)
                        return
                    # Max attempts reached — force to error so wishlist isn't blocked
                    # forever. Staged files stay on disk; the user can recover manually.
                    logger.error(
                        "[Batch Manager] Batch %s: atomic album publish failed "
                        "%d times — forcing 'error' phase to unblock wishlist. "
                        "Staged files left in place for manual recovery.",
                        batch_id, attempts)
                    batch['phase'] = 'error'
                    batch['completion_time'] = time.time()
                    from database.music_database import MusicDatabase
                    try:
                        record_sync_history_completion(MusicDatabase(), batch_id, batch)
                    except Exception as _hist_err:
                        logger.warning("[Batch Manager] Could not write sync history on "
                                       "publish-failed error: %s", _hist_err)
                    return

                completion = _mark_batch_complete(
                    batch_id, batch, deps, queue=queue, finished_count=finished_count,
                    tag='[Batch Manager]')
            else:
                logger.warning(f"[Batch Manager] Batch {batch_id} already marked complete - skipping duplicate processing")

            batch_done = True

    if batch_done:
        if completion is not None:
            # the slow half runs with the lock released
            _run_batch_completion_side_effects(batch_id, batch, deps, completion, tag='[Batch Manager]')
            if is_music_batch(batch_id, batch):
                # Process wishlist outside of the lock to prevent threading issues
                if is_auto_batch:
                    # For auto-initiated batches, handle completion and schedule next cycle
                    deps.submit_failed_to_wishlist_with_auto_completion(batch_id)
                else:
                    # For manual batches, use standard wishlist processing
                    deps.submit_failed_to_wishlist(batch_id)
            else:
                logger.info(f"[Batch Manager] Skipping wishlist processing for non-music batch {batch_id}")
        return  # Don't start next batch if we're done

    # Start next downloads in queue
    logger.info(f"[Batch Manager] Starting next batch for {batch_id}")
    start_next_batch_of_downloads(batch_id, deps)


# ---------------------------------------------------------------------------
# check_batch_completion_v2
# ---------------------------------------------------------------------------

def check_batch_completion_v2(batch_id: str, deps: LifecycleDeps) -> Optional[bool]:
    """V2 SYSTEM: Check if batch is complete after worker slot changes.

    This is needed because V2 atomic cancel bypasses on_download_completed,
    so we need to manually check for batch completion.
    """
    try:
        with tasks_lock:
            if batch_id not in download_batches:
                logger.warning(f"[Completion Check V2] Batch {batch_id} not found")
                return

            batch = download_batches[batch_id]
            all_tasks_started = batch['queue_index'] >= len(batch['queue'])
            no_active_workers = batch['active_count'] == 0

            # Count actually finished tasks (completed, failed, or cancelled)
            finished_count = 0
            retrying_count = 0
            queue = batch.get('queue', [])
            current_time = time.time()

            for task_id in queue:
                if task_id in download_tasks:
                    task = download_tasks[task_id]
                    task_status = task['status']

                    # STUCK DETECTION: Force fail tasks that have been in transitional states too long
                    if task_status == 'searching':
                        task_age = current_time - task.get('status_change_time', current_time)
                        if task_age > 600:  # 10 minutes
                            logger.info(f"⏰ [Stuck Detection V2] Task {task_id} stuck in searching for {task_age:.0f}s - forcing not_found")
                            task['status'] = 'not_found'
                            task['error_message'] = f'Search stuck for {int(task_age // 60)} minutes with no results — timed out'
                            finished_count += 1
                        else:
                            retrying_count += 1
                    elif task_status == 'post_processing':
                        task_age = current_time - task.get('status_change_time', current_time)
                        if task_age > _POST_PROCESSING_STUCK_TIMEOUT:
                            new_status = _resolve_stuck_post_processing_status(task)
                            if new_status == 'completed':
                                logger.info(f"⏰ [Stuck Detection V2] Task {task_id} stuck in post_processing for {task_age:.0f}s but file exists — completing")
                                task['status'] = 'completed'
                            else:
                                logger.warning(f"⏰ [Stuck Detection V2] Task {task_id} stuck in post_processing for {task_age:.0f}s with no output file — marking failed")
                                task['status'] = 'failed'
                                task['error_message'] = 'Post-processing timed out without producing a file'
                            finished_count += 1
                        else:
                            retrying_count += 1
                    elif task_status in _FINISHED_TASK_STATUSES:
                        finished_count += 1
                else:
                    # Task ID in queue but not in download_tasks - treat as completed to prevent blocking
                    logger.warning(f"[Orphaned Task V2] Task {task_id} in queue but not in download_tasks - counting as finished")
                    finished_count += 1

            all_tasks_truly_finished = finished_count >= len(queue)
            has_retrying_tasks = retrying_count > 0

            logger.warning(f"[Completion Check V2] Batch {batch_id}: tasks_started={all_tasks_started}, workers={no_active_workers}, finished={finished_count}/{len(queue)}, retrying={retrying_count}")

            is_auto_batch = False
            completion = None
            if all_tasks_started and no_active_workers and all_tasks_truly_finished and not has_retrying_tasks:
                # Terminal batches must not publish again after exhaustion or cancellation.
                if batch.get('phase') not in ('complete', 'error', 'cancelled', 'failed'):
                    logger.info(f"[Completion Check V2] Batch {batch_id} is complete - marking as finished")

                    # Check if this is an auto-initiated batch
                    is_auto_batch = batch.get('auto_initiated', False)

                    # #999 atomic album publish (opt-in, no-op unless staged):
                    # publish the staged album into the live library before the
                    # batch is marked complete. L2-002: a failed publish must not
                    # produce a Complete batch for an album that is still staged.
                    # After _ATOMIC_PUBLISH_MAX_ATTEMPTS failures, force 'error'
                    # so the batch never blocks wishlist processing (#1277).
                    if not _publish_atomic_album(batch_id, batch, deps):
                        attempts = batch.get('_atomic_publish_attempts', 0) + 1
                        batch['_atomic_publish_attempts'] = attempts
                        if attempts < _ATOMIC_PUBLISH_MAX_ATTEMPTS:
                            logger.error(
                                "[Completion Check V2] Batch %s: atomic album publish "
                                "failed (attempt %d/%d) — staged files kept for retry",
                                batch_id, attempts, _ATOMIC_PUBLISH_MAX_ATTEMPTS)
                            return False
                        logger.error(
                            "[Completion Check V2] Batch %s: atomic album publish "
                            "failed %d times — forcing 'error' phase to unblock wishlist. "
                            "Staged files left in place for manual recovery.",
                            batch_id, attempts)
                        batch['phase'] = 'error'
                        batch['completion_time'] = time.time()
                        from database.music_database import MusicDatabase
                        try:
                            record_sync_history_completion(MusicDatabase(), batch_id, batch)
                        except Exception as _hist_err:
                            logger.warning("[Completion Check V2] Could not write sync "
                                           "history on publish-failed error: %s", _hist_err)
                        return False

                    completion = _mark_batch_complete(
                        batch_id, batch, deps, queue=queue, finished_count=finished_count,
                        tag='[Completion Check V2]')
                else:
                    logger.debug("[Completion Check V2] Batch %s already terminal (%s)", batch_id, batch.get("phase"))
                    return batch.get("phase") == "complete"

        # Process wishlist outside of the lock to prevent threading issues
        if all_tasks_started and no_active_workers and all_tasks_truly_finished and not has_retrying_tasks:
            # the slow half runs with the lock released
            _run_batch_completion_side_effects(batch_id, batch, deps, completion, tag='[Completion Check V2]')
            # Call wishlist processing outside the lock — DIRECT (synchronous) call
            # to match original v2 behavior. The non-v2 path (on_download_completed)
            # uses the async submit_* deps; v2 calls directly because v2 itself runs
            # from a context where blocking is acceptable.
            if is_music_batch(batch_id, batch):
                if is_auto_batch:
                    logger.info("[Completion Check V2] Processing auto-initiated batch completion")
                    deps.process_failed_to_wishlist_with_auto_completion(batch_id)
                else:
                    logger.info("[Completion Check V2] Processing regular batch completion")
                    deps.process_failed_to_wishlist(batch_id)
            else:
                logger.info(f"[Completion Check V2] Skipping wishlist processing for non-music batch {batch_id}")

            return True  # Batch was completed
        else:
            logger.warning(f"[Completion Check V2] Batch {batch_id} not yet complete: finished={finished_count}/{len(queue)}, retrying={retrying_count}, workers={batch['active_count']}")
            return False  # Batch still in progress

    except Exception as e:
        logger.error(f"[Completion Check V2] Error checking batch completion: {e}")
        traceback.print_exc()
        return False
