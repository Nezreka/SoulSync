"""Post-processing worker for completed downloads.

The verification workflow that runs AFTER a slskd transfer reports as
'Succeeded' but BEFORE the task is marked completed in the UI. Locates
the file on disk (with retries + multiple search strategies), routes
it through metadata enhancement and the import pipeline, and finally
calls the batch lifecycle completion callback.

Lifted verbatim from web_server.py's `_run_post_processing_worker`.
The single function is intentionally kept as one ~400-line block to
preserve byte-for-byte parity with the original — refactoring into
smaller helpers gets its own follow-up PR.

Dependencies are passed in via `PostProcessDeps` since the function
needs ~9 callbacks/refs and direct injection beats hidden imports.
"""

from __future__ import annotations

from utils.logging_config import get_logger
import os
import shutil
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from core.imports.album_naming import resolve_album_group as _resolve_album_group
from core.imports.context import (
    get_import_clean_album,
    get_import_clean_title,
    get_import_context_album,
    get_import_context_artist,
    get_import_original_search,
    normalize_import_context,
)
from core.imports.filename import extract_track_number_from_filename
from core.metadata import enrichment as metadata_enrichment
from core.runtime_state import (
    download_tasks,
    matched_context_lock,
    matched_downloads_context,
    tasks_lock,
)

logger = get_logger("downloads.post_processing")


_AUDIO_EXTENSIONS = {
    '.flac', '.ape', '.wav', '.alac', '.dsf', '.dff', '.aiff', '.aif',
    '.opus', '.ogg', '.m4a', '.aac', '.mp3', '.wma',
}


def context_track_number(original_search: dict, found_file: Optional[str]) -> int:
    """the track number a download's context carries, else the one its file
    name shows. 0 when neither says.

    the context's number used to default to 1 and then `== 1` was read as
    "missing", so a REAL track 1 had its number taken from its file name: the
    first track of an album, saved as "21 Guns.flac", became track 21. only a
    number that is absent (or not a real one) sends this to the file name."""
    raw = (original_search or {}).get('track_number')
    if isinstance(raw, bool):
        raw = None
    try:
        number = int(raw) if raw is not None else 0
    except (TypeError, ValueError):
        number = 0
    if number >= 1:
        return number
    if found_file:
        number = extract_track_number_from_filename(found_file)
        logger.warning("[Verification] missing track_number; extracted from filename=%r -> %s",
                       os.path.basename(found_file), number)
        return number if isinstance(number, int) and number >= 1 else 0
    return 0


def _is_audio_file(path: str) -> bool:
    return Path(str(path or '')).suffix.lower() in _AUDIO_EXTENSIONS


def _reject_non_audio_found_file(found_file: Optional[str], file_location: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    if found_file and not _is_audio_file(found_file):
        logger.warning(
            "[Post-Processing] Ignoring non-audio candidate found during file search: %s",
            found_file,
        )
        return None, None
    return found_file, file_location


def _found_file_matches_expected(found_file: Optional[str],
                                 expected_final_path: Optional[str]) -> bool:
    """Only the import pipeline's recorded destination proves transfer identity."""
    if not found_file or not expected_final_path:
        return False
    return os.path.normcase(os.path.realpath(found_file)) == os.path.normcase(
        os.path.realpath(expected_final_path)
    )


def _release_audio_match_score(path: str, expected_title: str, expected_artist: str) -> float:
    from core.downloads.release_import import read_release_file, release_match_score
    return release_match_score(read_release_file(path), {
        'name': expected_title, 'artists': [{'name': expected_artist}],
    })


def _track_title_from_task(track_info: Any, context: Optional[dict]) -> str:
    if isinstance(track_info, dict):
        title = track_info.get('name') or track_info.get('title')
        if title:
            return str(title)
    return get_import_clean_title(context or {}, default='')


def _copy_release_audio_to_transfer(source_path: str, transfer_dir: str) -> Optional[str]:
    """Copy a release's track out of the client's folder for its import.

    Into its own folder under ``<library>/.soulsync_atomic_staging/.release-copies``,
    never the library root: the import tags it there and its last step into
    Artist/Album is a rename on the same filesystem, so the media server and
    the folder watcher only ever see the finished file at its final path. The
    original keeps seeding; the copy keeps its name (track numbers are read
    from it)."""
    import tempfile
    from core.downloads.atomic_album_publish import release_copies_dir

    try:
        src = Path(source_path)
        if not src.exists() or not src.is_file():
            return None
        parent = release_copies_dir(transfer_dir)
        if parent:
            dest = Path(tempfile.mkdtemp(prefix="copy-", dir=parent)) / src.name
        else:
            # staging unusable (logged with the folder and its owner): the old
            # direct copy, so the download still goes through
            dest_dir = Path(transfer_dir)
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / src.name
            counter = 1
            while dest.exists():
                dest = dest_dir / f"{src.stem}_release_{counter}{src.suffix}"
                counter += 1
        shutil.copy2(src, dest)
        from core.downloads.atomic_album_publish import note_copy
        note_copy(str(dest), str(src))
        return str(dest)
    except Exception as exc:
        logger.warning("[Post-Processing] Could not copy release audio into the library's staging folder: %s", exc)
        return None


def _discard_unused_release_copy(copy_path: Optional[str]) -> bool:
    """Remove the copy of a torrent/usenet track the import did not take.

    The requested track is COPIED out of the release into the music library
    folder's root and handed to the import, which moves it into place. When
    the import does not move it (the library's own file was kept, the
    existing file could not be measured, the artist context was missing, the
    import raised), the copy stayed where it was: a loose file in the library
    root, picked up by the media server, and a requeue added ``_release_1``,
    ``_release_2`` beside it. The release folder still has the original, so
    the copy is ours to remove. True when one was removed."""
    removed = False
    try:
        if copy_path and os.path.isfile(copy_path):
            os.remove(copy_path)
            logger.info("[Post-Processing] Removed the release copy the import did not use: %s",
                        os.path.basename(copy_path))
            removed = True
    except OSError as exc:
        logger.warning("[Post-Processing] Could not remove unused release copy %s: %s", copy_path, exc)
    from core.downloads.atomic_album_publish import drop_release_copy_folder
    drop_release_copy_folder(copy_path)
    return removed


def _remove_imported_usenet_job(download_id: str) -> None:
    """Best-effort Remove Completed for a single-track usenet grab."""
    try:
        from core.download_plugins.usenet import remove_imported_usenet_job
        remove_imported_usenet_job(download_id)
    except Exception as exc:  # noqa: BLE001 - client cleanup never breaks an import
        logger.warning("[Post-Processing] Remove completed failed for %s: %s", download_id, exc)


def _forget_settled_usenet_download(download_orchestrator: Any, download_id: Optional[str]) -> None:
    """Drop a settled Usenet row from ``active_downloads`` once post-processing is done with it."""
    if not download_id or download_orchestrator is None or not hasattr(download_orchestrator, 'client'):
        return
    try:
        plugin = download_orchestrator.client('usenet')
        forget = getattr(plugin, 'forget_completed_download', None)
        if callable(forget):
            forget(str(download_id))
    except Exception as exc:  # noqa: BLE001 - memory hygiene never disturbs post-processing
        logger.debug("[Post-Processing] Usenet active_downloads cleanup skipped for %s: %s",
                     download_id, exc)


@dataclass
class PostProcessDeps:
    """Bundle of dependencies the post-processing worker needs.

    Constructed per-call by the route layer so client / config refs are
    always live (no caching of pre-init Spotify clients etc).
    """
    config_manager: Any
    download_orchestrator: Any
    run_async: Callable
    docker_resolve_path: Callable[[str], str]
    extract_filename: Callable[[str], str]
    make_context_key: Callable[..., str]
    find_completed_file: Callable
    enhance_file_metadata: Callable
    wipe_source_tags: Callable[[str], bool]
    post_process_with_verification: Callable
    mark_task_completed: Callable[[str, Optional[dict]], None]
    on_download_completed: Callable[[str, str, bool], None]
    process_release_file: Optional[Callable] = None


def _finish_whole_release_pick(task_id, batch_id, task, context_key, context, audio_files,
                               transfer_dir, deps, download_id) -> bool:
    """A torrent/usenet release grabbed straight from search imports every
    audio file it holds (core/downloads/release_pick.py). True when this
    handled the task; False leaves every other release task to the
    requested-track import below."""
    from core.downloads.release_pick import (
        DONE_KEY, MODE_WHOLE, RELEASE_PICK_KEY, claim_release, import_whole_release, torrent_hash_for,
    )

    plan = (context or {}).get(RELEASE_PICK_KEY)
    if not isinstance(plan, dict) or plan.get('mode') != MODE_WHOLE:
        return False
    audio_files = [deps.docker_resolve_path(path) for path in audio_files if _is_audio_file(path)]
    result = None
    if not audio_files:
        result_ok, message = False, f"Not imported: no audio files in the {task.get('username')} release"
    elif deps.process_release_file is None:
        result_ok, message = False, "Not imported: the release importer isn't wired"
    else:
        # the seeding sweep leaves this torrent alone while its files copy
        claim = torrent_hash_for(deps.download_orchestrator, download_id) if task.get('username') == 'torrent' else None
        with claim_release(claim):
            result = import_whole_release(
                context_key, context, audio_files, transfer_dir,
                process_file=deps.process_release_file,
                copy_file=_copy_release_audio_to_transfer)
        result_ok = result.ok
        message = result.summary() if result_ok else f"Not imported: {result.summary()}"
    with matched_context_lock:
        matched_downloads_context.pop(context_key, None)
    try:
        # the release's outcome where every import outcome is told: how many
        # songs came in, and why any did not
        from core.downloads.release_pick import release_display_name
        from core.runtime_state import add_activity_item
        add_activity_item("", "Release Imported" if result_ok else "Release Not Imported",
                          f"{release_display_name(task.get('filename'))}: {message}", "Now")
    except Exception as activity_error:  # noqa: BLE001 - the feed is a courtesy
        logger.debug("[Post-Processing] release activity skipped: %s", activity_error)
    with tasks_lock:
        if task_id in download_tasks:
            # settled for good: the monitor and the status fallback never
            # post-process this release again
            download_tasks[task_id][DONE_KEY] = True
            download_tasks[task_id]['release_summary'] = message
            download_tasks[task_id]['release_partial'] = bool(result is not None and result.partial)
            if result_ok:
                deps.mark_task_completed(task_id, download_tasks[task_id].get('track_info'))
            else:
                download_tasks[task_id]['status'] = 'failed'
                download_tasks[task_id]['error_message'] = message
    if (result is not None and result.ok and result.complete and not result.left_out
            and task.get('username') == 'usenet' and download_id):
        # Remove Completed only when every file of the release imported and
        # none was left out: otherwise the client's folder is the only copy
        _remove_imported_usenet_job(download_id)
    if task.get('username') == 'usenet' and download_id:
        _forget_settled_usenet_download(deps.download_orchestrator, download_id)
    deps.on_download_completed(batch_id, task_id, result_ok)
    return True


def _get_task_context(make_context_key, username, filename, task_id):
    """Resolve this task's post-processing context.

    Writers store the context under the task-scoped key only when another
    task already claimed the plain ``username::path`` key (see the collision
    note in candidates.py); every other write still uses the legacy key.
    Try the scoped key first, then fall back to the legacy key so legacy
    contexts keep working unchanged. Returns (resolved_key, context) so the
    caller deletes/logs the entry it actually read.
    """
    scoped_key = make_context_key(username, filename, task_id) if task_id else None
    legacy_key = make_context_key(username, filename)
    with matched_context_lock:
        if scoped_key is not None:
            context = matched_downloads_context.get(scoped_key)
            if context is not None:
                return scoped_key, context
        return legacy_key, matched_downloads_context.get(legacy_key)


def run_post_processing_worker(task_id: str, batch_id: str, deps: PostProcessDeps) -> None:
    """NEW VERIFICATION WORKFLOW: Post-processing worker that only sets 'completed'
    status after successful file verification and processing. This matches sync.py's
    reliability.
    """
    try:
        logger.info(f"[Post-Processing] Starting verification for task {task_id}")

        # Retrieve task details from global state
        with tasks_lock:
            if task_id not in download_tasks:
                logger.warning(f"[Post-Processing] Task {task_id} not found in download_tasks")
                return
            task = download_tasks[task_id].copy()

        # Check if task was cancelled or already completed during post-processing
        if task['status'] == 'cancelled':
            logger.warning(f"[Post-Processing] Task {task_id} was cancelled, skipping verification")
            return
        if task.get('_release_pick_done'):
            # a release picked from search was imported once already; a
            # second pass would run the requested-track path on a context
            # that's gone and overwrite the real outcome
            logger.info(f"[Post-Processing] Release pick {task_id} already settled, skipping")
            return
        if task['status'] == 'completed' or task.get('stream_processed'):
            logger.info(f"[Post-Processing] Task {task_id} already completed by stream processor, skipping verification")
            return

        # RACE GUARD: the monitor sets status -> 'post_processing' immediately
        # before submitting this worker. If the status is now anything else, the
        # browser-poll post-processor already took ownership of this task — e.g.
        # it quarantined the file and requeued the next-best candidate (status
        # -> 'searching', source identity cleared). Bail WITHOUT marking failed
        # or notifying batch completion: otherwise we clobber that in-flight
        # retry with a bogus "missing file or source information" failure while a
        # parallel attempt is importing the song.
        if task['status'] != 'post_processing':
            logger.info(
                f"[Post-Processing] Task {task_id} no longer in 'post_processing' "
                f"(now '{task['status']}') — another path took over, skipping"
            )
            return

        # Extract file information for verification
        track_info = task.get('track_info', {})
        task_filename = task.get('filename') or track_info.get('filename')
        task_username = task.get('username') or track_info.get('username')

        if not task_filename or not task_username:
            logger.warning(f"[Post-Processing] Missing filename or username for task {task_id}")
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['status'] = 'failed'
                    download_tasks[task_id]['error_message'] = 'Post-processing failed: missing file or source information from Soulseek transfer'
            deps.on_download_completed(batch_id, task_id, False)
            return

        download_dir = deps.docker_resolve_path(deps.config_manager.get('soulseek.download_path', './downloads'))
        transfer_dir = deps.docker_resolve_path(deps.config_manager.get('soulseek.transfer_path', './Transfer'))
        # an own-library profile's batch lands in that profile's folder (#1199);
        # everyone else keeps the folder resolved above, untouched
        try:
            from core.imports.paths import import_owner_id, library_root_for_profile
            transfer_dir = library_root_for_profile(import_owner_id({'batch_id': batch_id})) or transfer_dir
        except Exception as _root_err:  # noqa: BLE001 - the shared folder is the fallback
            logger.debug(f"[Post-Processing] per-profile root lookup failed: {_root_err}")

        # The importer records the actual destination before moving a file.
        # Guessing its name here ignores user templates and unknown numbering.
        task_basename = deps.extract_filename(task_filename)
        # Resolve this task's context: task-scoped key first (only written on
        # a peer/path collision), then the legacy key.
        context_key, context = _get_task_context(
            deps.make_context_key, task_username, task_filename, task_id)

        logger.info(f"[Post-Processing] Looking up context with key: {context_key}")

        with matched_context_lock:
            # Debug: Show all available context keys
            available_keys = list(matched_downloads_context.keys())
            logger.info(f"[Post-Processing] Available context keys: {available_keys[:10]}...")  # Show first 10 keys

        if context:
            logger.info(f"[Post-Processing] Found context for key: {context_key}")
        else:
            logger.warning(f"[Post-Processing] No context found for key: {context_key}")
            # Try fuzzy matching with similar keys containing the filename
            # SAFETY: Constrain to same Soulseek username to prevent cross-album
            # metadata contamination during mass downloads (e.g., two albums both
            # having "01 - Intro.flac" would match the wrong context without this)
            with matched_context_lock:
                similar_keys = [k for k in matched_downloads_context.keys()
                                if k.startswith(f"{task_username}::") and task_basename in k]
                if task_id:
                    # A task-scoped key stamped with another task's id is never
                    # this task's context — drop those before the ambiguity
                    # check below, which would otherwise refuse a safe match.
                    def _key_task_id(key):
                        _ctx = matched_downloads_context.get(key)
                        return _ctx.get('task_id') if isinstance(_ctx, dict) else None
                    similar_keys = [k for k in similar_keys
                                    if _key_task_id(k) in (None, task_id)]
            if len(similar_keys) > 1:
                # jadux's wrong-metadata report: with 49 wishlist album batches
                # in flight, guessing `similar_keys[0]` can hand this task ANOTHER
                # track's context — whose metadata then gets written into a file.
                # Ambiguity → refuse; a no-context completion never writes tags.
                logger.warning(
                    f"[Post-Processing] {len(similar_keys)} candidate contexts for "
                    f"'{task_basename}' from {task_username} — ambiguous, refusing to guess"
                )
                similar_keys = []
            if similar_keys:
                # Exactly one candidate from the same uploader — safe to use
                fuzzy_key = similar_keys[0]
                context = matched_downloads_context.get(fuzzy_key)
                logger.info(f"[Post-Processing] Found context using fuzzy key matching: {fuzzy_key}")
            else:
                logger.warning(f"[Post-Processing] No similar keys found containing '{task_basename}'")
                # Show a sample of what keys actually exist for debugging
                sample_keys = list(matched_downloads_context.keys())[:5]
                logger.info(f"[Post-Processing] Sample of existing keys: {sample_keys}")

        # A routed artist's files belong in the audiobook folder, not the music library.
        from core.audiobook_routing import routed_root_for_context
        from core.imports.paths import lidarr_root_for_context
        # #2332: an album a secondary library rule matches lands in that folder
        from core.library_rules import secondary_root_for_context
        _shared_dir = deps.docker_resolve_path(deps.config_manager.get('soulseek.transfer_path', './Transfer'))
        transfer_dir = (routed_root_for_context(context) or lidarr_root_for_context(context)
                        or (secondary_root_for_context(context) if transfer_dir == _shared_dir else None)
                        or transfer_dir)

        expected_final_path = (context or {}).get('_final_processed_path')

        # RESILIENT FILE-FINDING LOOP: Try up to 3 times with delays
        found_file = None
        file_location = None
        release_album = None
        usenet_job_download_id = None

        # CRITICAL FIX: For YouTube downloads, the filename in task is 'id||title' (metadata),
        # but the actual file on disk is the remuxed/transcoded audio (e.g. Title.mp3).
        # We must ask the client for the real path.
        # Torrent/usenet also use opaque "url||display" filenames. Their completed
        # job may contain a full release, so choose the best matching audio file
        # and copy it to transfer before importing instead of moving the client's
        # original completed download.
        if (task.get('username') == 'youtube' or '||' in str(task_filename)) and not found_file:
            logger.info(f"[Post-Processing] Detected engine-backed download task: {task_id}")
            try:
                # Query the download orchestrator for the status which contains the real file path
                # CRITICAL FIX: Use the actual download_id designated by the client, not the internal task_id
                actual_download_id = task.get('download_id') or task_id
                status = deps.run_async(deps.download_orchestrator.get_download_status(actual_download_id))
                if status and task.get('username') in ('torrent', 'usenet'):
                    if context:
                        from core.library2.download_catalogue import hydrate_download_album
                        hydrate_download_album(context)
                    audio_files = list(getattr(status, 'audio_files', None) or [])
                    if not audio_files and getattr(status, 'file_path', None):
                        audio_files = [status.file_path]
                    if _finish_whole_release_pick(task_id, batch_id, task, context_key, context,
                                                  audio_files, transfer_dir, deps, actual_download_id):
                        return
                    expected_title = _track_title_from_task(track_info, context)
                    expected_artist = ''
                    if isinstance(track_info, dict):
                        artists = track_info.get('artists', [])
                        if isinstance(artists, list) and artists:
                            first_artist = artists[0]
                            expected_artist = first_artist.get('name', '') if isinstance(first_artist, dict) else str(first_artist)
                        elif isinstance(artists, str):
                            expected_artist = artists
                    if not expected_artist and context:
                        artist_ctx = get_import_context_artist(context)
                        expected_artist = artist_ctx.get('name', '') if isinstance(artist_ctx, dict) else ''

                    from core.downloads.release_import import (
                        profile_formats, read_release_file, select_requested_file,
                    )
                    from core.quality.selection import load_profile_by_id
                    release_files = [read_release_file(deps.docker_resolve_path(path))
                                     for path in audio_files if _is_audio_file(path)]
                    expected_track = dict(track_info) if isinstance(track_info, dict) else {}
                    expected_track['name'] = expected_title
                    if not expected_track.get('artists'):
                        expected_track['artists'] = [{'name': expected_artist}]
                    selected = select_requested_file(
                        release_files, expected_track,
                        profile_formats(load_profile_by_id(expected_track.get('quality_profile_id'))))
                    if selected:
                        logger.info("[Post-Processing] Matched %s release file for %r: %s",
                                    task.get('username'), expected_title, selected.path)
                        copied_path = _copy_release_audio_to_transfer(selected.path, transfer_dir)
                        if copied_path:
                            found_file = copied_path
                            file_location = 'download'
                            release_album = (release_files, selected)
                            if task.get('username') == 'usenet':
                                # Remove Completed runs after the import
                                # below, and only if it (and every other album
                                # track the profile takes) imported.
                                usenet_job_download_id = actual_download_id
                    if not found_file:
                        with tasks_lock:
                            if task_id in download_tasks:
                                download_tasks[task_id]['status'] = 'failed'
                                download_tasks[task_id]['error_message'] = (
                                    f"No matching audio file found in {task.get('username')} release"
                                )
                        if task.get('username') == 'usenet':
                            _forget_settled_usenet_download(deps.download_orchestrator, actual_download_id)
                        deps.on_download_completed(batch_id, task_id, False)
                        return

                if status and status.file_path and not found_file and task.get('username') not in ('torrent', 'usenet'):
                    real_path = status.file_path
                    if os.path.exists(real_path):
                        # Determine if it's in download or transfer directory
                        real_path_obj = Path(real_path)
                        download_dir_obj = Path(download_dir)
                        transfer_dir_obj = Path(transfer_dir)

                        # Use absolute path comparison
                        try:
                            if download_dir_obj.resolve() in real_path_obj.resolve().parents:
                                file_location = 'download'
                            elif transfer_dir_obj.resolve() in real_path_obj.resolve().parents:
                                file_location = 'transfer'
                            else:
                                file_location = 'absolute'
                        except:  # noqa: E722  -- byte-faithful to original (catches even KeyboardInterrupt)
                            # Fallback if resolve fails (e.g. permission or path issues)
                            file_location = 'absolute'

                        if file_location:
                            # We found the file! Use the absolute path if it confuses the joining logic,
                            # but usually we want just the filename if location is 'download'/'transfer'
                            # CRITICAL FIX: Always use the absolute real_path.
                            # Stripping to basename causes FileNotFoundError because post-processing
                            # runs with CWD as project root, not download dir.
                            found_file = real_path

                            logger.info(f"[Post-Processing] Resolved actual YouTube filename: {found_file} (Location: {file_location})")
                    else:
                        logger.warning(f"[Post-Processing] Engine status reported path but file missing: {real_path}")
                else:
                    if not found_file:
                        logger.warning(f"[Post-Processing] Engine status returned no file_path for task {task_id}")
            except Exception as e:
                logger.error(f"[Post-Processing] Failed to retrieve engine task status: {e}")

        _file_search_max_retries = 5
        for retry_count in range(_file_search_max_retries):
            # If we already resolved the file (e.g. via YouTube status), skip searching
            if found_file:
                logger.info(f"[Post-Processing] Skipping search loop, file already resolved: {found_file}")
                break

            # Check if stream processor already completed this task while we were waiting
            with tasks_lock:
                if task_id in download_tasks:
                    if download_tasks[task_id].get('stream_processed') or download_tasks[task_id]['status'] == 'completed':
                        logger.info(f"[Post-Processing] Task {task_id} was completed by stream processor during file search - done")
                        return

            logger.warning(f"[Post-Processing] Attempt {retry_count + 1}/{_file_search_max_retries} to find file")
            logger.info(f"[Post-Processing] Original filename: {task_basename}")
            if expected_final_path:
                logger.info(f"[Post-Processing] Recorded import destination: {expected_final_path}")
            else:
                logger.warning("[Post-Processing] No recorded import destination available")

            # Strategy 1: Try with original filename in both downloads and transfer
            logger.info("[Post-Processing] Strategy 1: Searching with original filename...")
            found_file, file_location = deps.find_completed_file(download_dir, task_filename, transfer_dir)
            found_file, file_location = _reject_non_audio_found_file(found_file, file_location)

            if found_file:
                logger.info(f"[Post-Processing] Strategy 1 SUCCESS: Found file with original filename in {file_location}: {found_file}")
            else:
                logger.error("[Post-Processing] Strategy 1 FAILED: Original filename not found in either location")

            # Strategy 2: the exact destination the importer recorded. A
            # transfer-folder hit from Strategy 1's fuzzy basename search only
            # counts if it IS that file — under heavy concurrency the finder
            # can pair this task with a neighbour's already-imported track.
            if not found_file and expected_final_path:
                logger.info("[Post-Processing] Strategy 2: Checking recorded import destination...")
                if os.path.isfile(expected_final_path):
                    found_file, file_location = _reject_non_audio_found_file(expected_final_path, 'transfer')
                    if found_file:
                        logger.info(f"[Post-Processing] Strategy 2 SUCCESS: Found recorded import: {found_file}")
                    else:
                        logger.error("[Post-Processing] Strategy 2 FAILED: Recorded import is not an audio file")
                else:
                    logger.error("[Post-Processing] Strategy 2 FAILED: Recorded import destination does not exist yet")
            elif not found_file:
                logger.warning("[Post-Processing] Strategy 2 SKIPPED: No recorded import destination available")

            if (found_file and file_location == 'transfer'
                    and not _found_file_matches_expected(found_file, expected_final_path)):
                logger.warning(
                    "[Post-Processing] Transfer file '%s' is not this task's recorded import '%s' "
                    "— ignoring fuzzy match",
                    found_file, expected_final_path,
                )
                found_file = None
                file_location = None

            if found_file:
                logger.warning(f"[Post-Processing] FILE FOUND after {retry_count + 1} attempts in {file_location}: {found_file}")
                break
            else:
                logger.error(f"[Post-Processing] All search strategies failed on attempt {retry_count + 1}/{_file_search_max_retries}")
                if retry_count < _file_search_max_retries - 1:  # Don't sleep on final attempt
                    logger.info("[Post-Processing] Waiting 5 seconds before next attempt...")
                    time.sleep(5)

        if not found_file:
            # CRITICAL: Before marking as failed, check if stream processor already handled this
            # The /api/downloads/status polling endpoint processes files independently and may have
            # already moved/renamed/tagged the file successfully while we were searching
            with tasks_lock:
                if task_id in download_tasks:
                    if download_tasks[task_id].get('stream_processed') or download_tasks[task_id]['status'] == 'completed':
                        logger.error(f"[Post-Processing] Task {task_id} was completed by stream processor - not marking as failed")
                        return
                    download_tasks[task_id]['status'] = 'failed'
                    # slskd reported the transfer complete, but the finder never located
                    # the file under the configured download folder. Name the folder we
                    # searched and the two real causes — "still being written" (timing)
                    # or "SoulSync's download path doesn't match slskd's" (the classic
                    # standalone config mismatch) — so the user can self-diagnose instead
                    # of getting an opaque "not found". (Discord: Shdjfgatdif.)
                    _searched_name = os.path.basename((task_filename or '').replace('\\', '/')) or task_filename
                    download_tasks[task_id]['error_message'] = (
                        f"slskd reported '{_searched_name}' downloaded, but it never appeared "
                        f"under the download folder ({download_dir}) after {_file_search_max_retries} "
                        f"checks. Either it's still being written, or SoulSync's download path "
                        f"doesn't match slskd's download directory — they must point at the same folder."
                    )
            deps.on_download_completed(batch_id, task_id, False)
            return

        # Handle file found in transfer folder - already completed by stream processor
        if file_location == 'transfer':
            logger.info(f"[Post-Processing] File found in music library folder - already completed by stream processor: {found_file}")

            # Check if metadata enhancement was completed
            metadata_enhanced = False
            with tasks_lock:
                if task_id in download_tasks:
                    metadata_enhanced = download_tasks[task_id].get('metadata_enhanced', False)

            if not metadata_enhanced:
                logger.warning("[Post-Processing] File in music library folder missing metadata enhancement - completing now")
                # Attempt to complete metadata enhancement using context
                if context and expected_final_path:
                    try:
                        context = normalize_import_context(context)
                        # Extract required data from context
                        original_search = get_import_original_search(context)
                        artist_context = get_import_context_artist(context)
                        album_context = get_import_context_album(context)

                        if artist_context and album_context:
                            # CRITICAL FIX: Create album_info dict with proper structure for metadata enhancement
                            # This must match the format used in main stream processor to ensure consistency

                            # the context's own number, the file name's only when
                            # the context has none (context_track_number)
                            track_number = context_track_number(original_search, found_file)
                            if track_number < 1:
                                logger.warning("[Verification] Unknown track number for %r",
                                               os.path.basename(found_file) if found_file else None)

                            # Get clean track name
                            clean_track_name = get_import_clean_title(context, default=original_search.get('title', 'Unknown Track'))
                            album_name = get_import_clean_album(context, default=album_context.get('name', 'Unknown Album'))
                            album_image_url = album_context.get('image_url')
                            if not album_image_url and album_context.get('images'):
                                album_images = album_context.get('images', [])
                                if album_images and isinstance(album_images[0], dict):
                                    album_image_url = album_images[0].get('url')

                            album_info = {
                                'is_album': True,  # CRITICAL: Mark as album track
                                'album_name': album_name,
                                'track_number': track_number,  # CORRECTED TRACK NUMBER
                                'disc_number': original_search.get('disc_number', 1),
                                'clean_track_name': clean_track_name,
                                'album_image_url': album_image_url,
                                'confidence': 0.9,
                                'source': 'verification_worker_corrected',
                                'album_type': album_context.get('album_type') or context.get('album_type') or '',
                                'record_type': album_context.get('record_type') or context.get('record_type') or '',
                                'is_compilation': album_context.get('is_compilation') or context.get('is_compilation') or False,
                            }

                            # Apply album grouping for consistency with stream processor path.
                            # Only for singles/auto-detected — explicit album downloads already
                            # have the correct Spotify name and re-grouping would mangle it.
                            if not context.get("is_album_download", False):
                                try:
                                    raw_album_ctx = original_search.get('album')
                                    if isinstance(raw_album_ctx, str):
                                        original_album_ctx = raw_album_ctx
                                    elif isinstance(raw_album_ctx, dict) and 'name' in raw_album_ctx:
                                        original_album_ctx = raw_album_ctx['name']
                                    else:
                                        original_album_ctx = None
                                    consistent_album_name = _resolve_album_group(artist_context, album_info, original_album_ctx)
                                    album_info['album_name'] = consistent_album_name
                                except Exception as group_err:
                                    logger.error(f"[Verification] Album grouping failed, using raw name: {group_err}")
                            else:
                                logger.info(f"[Verification] Explicit album download - preserving album name: '{album_info['album_name']}'")

                            logger.info(f"[Verification] Created proper album_info - track_number: {track_number}, album: {album_info['album_name']}")

                            logger.info(f"[Post-Processing] Attempting metadata enhancement for: {found_file}")
                            from core.library2.validation import import_reference
                            reference = import_reference(context)
                            if reference:
                                context['_metadata_reference'] = reference
                            logger.warning(f"[Metadata Input] Verification worker - artist: '{artist_context.get('name', 'MISSING')}' (id: {artist_context.get('id', 'MISSING')})")
                            logger.warning(f"[Metadata Input] Verification worker - album: '{album_info.get('album_name', 'MISSING')}', track#: {album_info.get('track_number', 'MISSING')}, source: {album_info.get('source', 'unknown')}")
                            enhancement_success = deps.enhance_file_metadata(found_file, context, artist_context, album_info)

                            if enhancement_success:
                                with tasks_lock:
                                    if task_id in download_tasks:
                                        download_tasks[task_id]['metadata_enhanced'] = True
                                logger.info(f"[Post-Processing] Successfully completed metadata enhancement for: {os.path.basename(found_file)}")
                            else:
                                logger.info(f"[Post-Processing] Metadata enhancement returned False for: {os.path.basename(found_file)}")
                        else:
                            logger.warning("[Post-Processing] Missing artist or album in context")
                            logger.info(f"[Post-Processing] artist_context: {artist_context is not None}, album_context: {album_context is not None}")
                            # Wipe source tags even without full enhancement — prevents
                            # Soulseek uploader's MusicBrainz IDs from causing album splits
                            if found_file and os.path.exists(found_file):
                                deps.wipe_source_tags(found_file)
                    except Exception as enhancement_error:
                        logger.error(f"[Post-Processing] Error during metadata enhancement: {enhancement_error}\n{traceback.format_exc()}")
                        if found_file and os.path.exists(found_file):
                            deps.wipe_source_tags(found_file)
                else:
                    # No context / expected name → the found file's identity is
                    # unverifiable. A transfer-folder file has already been
                    # through the import pipeline, so even a "harmless" tag wipe
                    # here can hit a NEIGHBORING track's finished file (jadux).
                    # No identity, no writes.
                    logger.warning("[Post-Processing] Cannot verify transfer file identity "
                                   "(missing context or expected filename) - skipping all tag writes")
            else:
                logger.info("[Post-Processing] File already has metadata enhancement completed")

            metadata_status = 'unknown'
            if _found_file_matches_expected(found_file, expected_final_path):
                try:
                    from database.music_database import get_database
                    from core.library2.validation import refresh_imported_metadata
                    metadata_status = refresh_imported_metadata(get_database(), [found_file],
                                                                fill_blanks=True)
                except Exception as exc:
                    logger.warning('Final metadata read failed for %s: %s', found_file, exc)
            with tasks_lock:
                if task_id in download_tasks:
                    track_info = download_tasks[task_id].get('track_info')
                    # #1289: this branch completes a task the stream processor
                    # already imported, and it was the one success path that
                    # never recorded where the file went. The wishlist removal
                    # downstream now needs that path as proof, and without it a
                    # genuinely published track would be kept on the wishlist
                    # and downloaded twice.
                    download_tasks[task_id].setdefault('final_file_path', found_file)
                    download_tasks[task_id]['metadata_status'] = metadata_status
                    deps.mark_task_completed(task_id, track_info)

            # Clean up context now that both stream processor and verification worker are done
            with matched_context_lock:
                if context_key in matched_downloads_context:
                    del matched_downloads_context[context_key]
                    logger.info(f"[Verification] Cleaned up context after successful verification: {context_key}")

            deps.on_download_completed(batch_id, task_id, True)
            return

        # File found in downloads folder - attempt post-processing
        try:
            # Rebuild the context key using the same function that stored it
            # (task-scoped key first, then the legacy key).
            context_key, context = _get_task_context(
                deps.make_context_key, task_username, task_filename, task_id)

            if context:
                logger.info(f"[Post-Processing] Found matched context, running full post-processing for: {context_key}")
                if release_album:
                    context.pop('_pipeline_import_succeeded', None)  # this attempt's outcome only
                # Run the existing post-processing logic with verification
                deps.post_process_with_verification(context_key, context, found_file, task_id, batch_id)
                if release_album:
                    if not context.get('_pipeline_import_succeeded'):
                        _discard_unused_release_copy(found_file)
                    else:
                        # the import moved it out, or kept the library's own
                        # file and left it: either way the copy and its
                        # staging folder go (the release still has the original)
                        from core.downloads.atomic_album_publish import discard_unused_copy
                        discard_unused_copy(found_file, original=release_album[1].path)
                album_tracks_ok = True
                if release_album and context.get('_pipeline_import_succeeded') and deps.process_release_file:
                    # The requested track is done and its task completed. The
                    # profile may also want the album's other tracks from it.
                    from core.downloads.release_import import import_album_tracks
                    try:
                        import_album_tracks(context_key, context, *release_album, transfer_dir,
                                            deps.process_release_file, _copy_release_audio_to_transfer)
                    except Exception as album_error:  # the completed request must stay completed
                        album_tracks_ok = False
                        logger.error(f"[Post-Processing] Album tracks import failed: {album_error}")
                if usenet_job_download_id and context.get('_pipeline_import_succeeded'):
                    # Remove Completed: the release is done with only when the
                    # request imported and no album track it offered failed.
                    if album_tracks_ok and not context.get('_album_tracks_incomplete'):
                        _remove_imported_usenet_job(usenet_job_download_id)
                    else:
                        logger.info("[Post-Processing] Kept usenet job for %s: not every "
                                    "album track from its release imported", task_id)
                    _forget_settled_usenet_download(deps.download_orchestrator, usenet_job_download_id)
            else:
                # No matched context - just mark as completed since file exists
                #
                # #1289: "the file exists" here means it exists in the DOWNLOADS
                # folder. Nothing imported it: it is untagged, unrenamed, and in
                # a directory no media server scans. Reporting success is still
                # right for the task — the transfer did finish — but it is not a
                # satisfied wishlist request, so no final_file_path is recorded
                # and the removal guard keeps the track retryable.
                logger.warning(f"[Post-Processing] No matched context, marking as completed "
                               f"WITHOUT import (file stays in the downloads folder): "
                               f"{os.path.basename(found_file)}")
                with tasks_lock:
                    if task_id in download_tasks:
                        track_info = download_tasks[task_id].get('track_info')
                        deps.mark_task_completed(task_id, track_info)

                # Clean up context if it exists (might be leftover from stream processor)
                with matched_context_lock:
                    if context_key in matched_downloads_context:
                        del matched_downloads_context[context_key]
                        logger.info(f"[Verification] Cleaned up leftover context: {context_key}")

                # Call completion callback since there's no other post-processing to handle it
                deps.on_download_completed(batch_id, task_id, True)

        except Exception as processing_error:
            logger.error(f"[Post-Processing] Processing failed for task {task_id}: {processing_error}")
            with tasks_lock:
                if task_id in download_tasks:
                    download_tasks[task_id]['status'] = 'failed'
                    download_tasks[task_id]['error_message'] = f"Post-processing failed: {str(processing_error)}"
            deps.on_download_completed(batch_id, task_id, False)

    except Exception as e:
        logger.error(f"[Post-Processing] Critical error in post-processing worker for task {task_id}: {e}")
        with tasks_lock:
            if task_id in download_tasks:
                download_tasks[task_id]['status'] = 'failed'
                download_tasks[task_id]['error_message'] = f"Critical post-processing error: {str(e)}"
        deps.on_download_completed(batch_id, task_id, False)


# Re-export the metadata helper so callers can wrap it in a callback without
# importing from core.metadata directly.
__all__ = [
    'PostProcessDeps',
    'run_post_processing_worker',
    'metadata_enrichment',
]
