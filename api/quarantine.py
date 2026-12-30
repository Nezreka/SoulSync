"""Quarantine review endpoints - lifted from web_server.py.

the /api/quarantine family plus /api/review-queue/summary: list, stream,
play, A/B compare, audit, file tags, approve (one-click re-import),
recover-to-staging, delete, and clear. the two play-session helpers live
in api/verification.py - the other half of the review queue.

function bodies are byte-identical to the originals; only the decorator
changed and the two rebindable boot globals became getters at their two
call sites inside compare-stream.
"""

import os
import threading
import time

from flask import Blueprint, jsonify, request

from api.verification import _audio_file_duration_ms, _set_review_play_session
from core.runtime_state import download_tasks, tasks_lock
from core.search import stream as _search_stream
from utils.async_helpers import run_async
from utils.logging_config import get_logger
from core.database_i18n import (
    db_text as _msg,
    localize_approve_error,
    plural_form,
)
from core.permissions import requires
from core.profile_context import admin_only

logger = get_logger("api.quarantine")

# injected by configure()
config_manager = None
docker_resolve_path = None
_serve_audio_file_with_range = None
_AUDIO_MIME_TYPES = None
_post_process_matched_download = None
_post_process_matched_download_with_verification = None
_download_orchestrator = None
_matching_engine = None
get_database = None
_automation_engine = None
_web_scan_manager = None


def configure(*, config_manager_, docker_resolve_path_,
              serve_audio_file_with_range, audio_mime_types,
              post_process_matched_download,
              post_process_matched_download_with_verification,
              download_orchestrator_getter, matching_engine_getter,
              get_database_, automation_engine_getter,
              web_scan_manager_getter):
    global config_manager, docker_resolve_path, _serve_audio_file_with_range
    global _AUDIO_MIME_TYPES, _post_process_matched_download
    global _post_process_matched_download_with_verification
    global _download_orchestrator, _matching_engine
    global get_database, _automation_engine, _web_scan_manager
    config_manager = config_manager_
    docker_resolve_path = docker_resolve_path_
    _serve_audio_file_with_range = serve_audio_file_with_range
    _AUDIO_MIME_TYPES = audio_mime_types
    _post_process_matched_download = post_process_matched_download
    _post_process_matched_download_with_verification = (
        post_process_matched_download_with_verification)
    _download_orchestrator = download_orchestrator_getter
    _matching_engine = matching_engine_getter
    get_database = get_database_
    # Rebindable at boot like the orchestrator pair, so the approve path sees
    # the live objects rather than whatever was None when this ran.
    _automation_engine = automation_engine_getter
    _web_scan_manager = web_scan_manager_getter


bp = Blueprint('quarantine', __name__)


@bp.before_request
def _admin_manages_this():
    """The quarantine is the admin's to change (Nov 13 2026). Reading stays open: the
    pages that show it are not admin pages."""
    from flask import jsonify as _jsonify, request as _request
    from core.profile_context import is_admin_request
    if _request.method in ("POST", "PUT", "PATCH", "DELETE") and not _request.path.endswith(("/play", "/compare-stream")) and not is_admin_request():
        return _jsonify({"success": False, "error": _msg('quarantine.errors.adminAccess', "Admin access required")}), 403
    return None


@bp.route('/api/quarantine/clear', methods=['POST'])
@admin_only
def clear_quarantine():
    """Delete all files and folders inside the ss_quarantine directory."""
    from core.library.cleanup import clear_quarantine_folder
    try:
        result = clear_quarantine_folder(_get_quarantine_dir())
        if not result["existed"]:
            return jsonify({"success": True, "message": _msg('quarantine.messages.alreadyEmpty', "Quarantine folder is already empty.")})
        for err in result["errors"]:
            logger.error(f"[Quarantine] Failed to remove {err['entry']}: {err['error']}")
        removed_files = result["removed"]

        logger.info(f"[Quarantine] Cleared {removed_files} item(s) from quarantine folder")
        cleared = _msg(f'quarantine.messages.cleared_{plural_form(removed_files)}',
                       f"Quarantine cleared ({removed_files} item{'s' if removed_files != 1 else ''} removed).",
                       count=removed_files)
        return jsonify({"success": True, "message": cleared})
    except Exception as e:
        logger.error(f"[Quarantine] Error clearing quarantine: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _get_quarantine_dir():
    return os.path.join(
        docker_resolve_path(config_manager.get('soulseek.download_path', './downloads')),
        'ss_quarantine',
    )


@bp.route('/api/quarantine/list', methods=['GET'])
@requires("music.access")
def list_quarantine():
    """Return all quarantined files with sidecar metadata."""
    try:
        limit = None
        offset = 0
        raw_limit = request.args.get('limit')
        raw_offset = request.args.get('offset')
        if raw_limit is not None:
            if not (raw_limit.isascii() and raw_limit.isdigit() and len(raw_limit) <= 10):
                return jsonify({"success": False, "error": _msg('quarantine.errors.limitNonNegative', "limit must be a non-negative integer")}), 400
            limit = int(raw_limit)
            if limit < 1:
                return jsonify({"success": False, "error": _msg('quarantine.errors.limitAtLeastOne', "limit must be at least 1")}), 400
            # Clamp rather than error: client paging advances by the returned
            # length, so a clamped page is safe and still makes progress.
            if limit > 500:
                limit = 500
        if raw_offset is not None:
            if not (raw_offset.isascii() and raw_offset.isdigit() and len(raw_offset) <= 10):
                return jsonify({"success": False, "error": _msg('quarantine.errors.offsetNonNegative', "offset must be a non-negative integer")}), 400
            offset = int(raw_offset)
        paginated = limit is not None or raw_offset is not None
        if paginated:
            from core.imports.quarantine import (
                count_quarantine_entries, list_quarantine_entries)
            entries = list_quarantine_entries(
                _get_quarantine_dir(), limit=limit, offset=offset)
            # One entry exists per .quarantined file, so the listdir-only
            # count equals the full (unpaged) list length.
            total = count_quarantine_entries(_get_quarantine_dir())
        else:
            from core.imports.quarantine import list_quarantine_entries
            entries = list_quarantine_entries(_get_quarantine_dir())
            total = len(entries)
        from core.imports.quarantine_library import annotate_quarantine_library
        annotate_quarantine_library(entries, _get_quarantine_dir(), config_manager)
        payload = {"success": True, "entries": entries, "total": total}
        if paginated:
            payload["offset"] = offset
        if limit is not None:
            payload["limit"] = limit
        return jsonify(payload)
    except Exception as e:
        logger.error(f"[Quarantine] Error listing entries: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/ids', methods=['GET'])
@requires("music.access")
def quarantine_ids():
    """The ids of everything held, or with ``trigger`` / ``approvable=1`` of
    that part. "Delete all <kind>" and "Approve all" work from this one look at
    the folder: paging the whole list for it read the library for every entry
    before anything showed, and gave up when a file came in meanwhile (#3104)."""
    try:
        from core.imports.quarantine import quarantine_entry_ids
        ids = quarantine_entry_ids(
            _get_quarantine_dir(), trigger=str(request.args.get('trigger') or ''),
            approvable=str(request.args.get('approvable', '')).lower() in ('1', 'true', 'yes'))
        return jsonify({"success": True, "ids": ids})
    except Exception as e:
        logger.error(f"[Quarantine] Error listing ids: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/in-library', methods=['POST'])
@admin_only
def quarantine_ids_in_library():
    """Which of these entries (500 at most) hold a song the library has. A few
    at a time, so the page can say how far it is and a slow machine answers."""
    body = request.get_json(silent=True)
    ids = body.get('ids') if isinstance(body, dict) else None
    if not isinstance(ids, list) or len(ids) > 500 or not all(isinstance(i, str) for i in ids):
        return jsonify({"success": False, "error": "ids must be a list of at most 500"}), 400
    try:
        from core.imports.quarantine import quarantine_entries_by_id
        from core.imports.quarantine_library import annotate_quarantine_library
        entries = quarantine_entries_by_id(_get_quarantine_dir(), ids)
        annotate_quarantine_library(entries, _get_quarantine_dir(), config_manager)
        return jsonify({"success": True, "ids": [e['id'] for e in entries if e.get('library_status') == 'present']})
    except Exception as e:
        logger.error(f"[Quarantine] Error looking entries up in the library: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/review-queue/summary', methods=['GET'])
@requires("music.access")
def review_queue_summary():
    """counts for the review badge, cheap enough to poll.

    the page used to load the quarantine list once and never again, so the
    number at the top was whatever it was when you last opened the tab. this is
    a listdir plus one indexed count, so the badge can just ride the downloads
    poll and the dashboard can show it too.
    """
    try:
        from core.imports.quarantine import count_quarantine_entries
        from database.music_database import MusicDatabase

        # "auto-reject Review items older than N days" (off by default)
        from core.downloads.near_misses import auto_reject_old_throttled
        auto_reject_old_throttled(config_manager, qdir=_get_quarantine_dir())
        quarantined = count_quarantine_entries(_get_quarantine_dir())
        # what the Downloads page shows, so the badge and the list agree
        unverified = MusicDatabase().count_library_history_unverified(
            exclude_download_sources=('acoustid_scan',))
        return jsonify({
            "success": True,
            "quarantine": quarantined,
            "unverified": unverified,
            "total": quarantined + unverified,
        })
    except Exception as e:
        logger.error(f"[ReviewQueue] Error building summary: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


def _settle_after_delete(track_infos):
    """#2519: a deleted entry whose song the library has (another version went
    in) clears its wishlist row and asks for one scan. off the request: the
    owned check reads the library."""
    if not track_infos:
        return

    def run():
        try:
            from core.imports.quarantine_settle import settle_deleted
            from core.wishlist.resolution import check_and_remove_track_from_wishlist_by_metadata
            scan_manager = _web_scan_manager() if callable(_web_scan_manager) else None
            settle_deleted(
                track_infos,
                database=get_database(),
                active_server=config_manager.get_active_media_server(),
                remove_owned=lambda ti, path: check_and_remove_track_from_wishlist_by_metadata(
                    ti, matched_path=path),
                request_scan=(lambda why: scan_manager.request_scan(why, scope="downloads"))
                if scan_manager else None,
            )
        except Exception as exc:  # noqa: BLE001 - the delete already happened
            logger.warning(f"[Quarantine] settling deleted entries failed: {exc}")

    threading.Thread(target=run, name="quarantine-settle", daemon=True).start()


@bp.route('/api/quarantine/<entry_id>', methods=['DELETE'])
@admin_only
def delete_quarantine_item(entry_id):
    """Delete a quarantined file + sidecar.

    With ``?siblings=1``, every other entry sharing its group key goes too
    (#1208). One rejected track can pile up a hundred candidates, and clearing
    them a row at a time - each with its own confirm - is not a review workflow.
    Same grouping the UI folds rows by, and the same one approve already uses
    for its sibling cleanup.
    """
    try:
        from core.imports.quarantine import delete_quarantine_entry
        want_siblings = str(request.args.get('siblings', '')).lower() in ('1', 'true', 'yes')
        # Read the siblings BEFORE deleting: the group key is looked up THROUGH
        # this entry, so once its sidecar is gone the group is unfindable.
        sibling_ids = []
        if want_siblings:
            from core.imports.quarantine import find_quarantine_siblings
            try:
                sibling_ids = find_quarantine_siblings(_get_quarantine_dir(), entry_id)
            except Exception as sib_exc:
                logger.warning(f"[Quarantine] Sibling lookup for {entry_id} failed: {sib_exc}")
        from core.imports.quarantine_settle import track_infos_for
        track_infos = track_infos_for(_get_quarantine_dir(), [entry_id] + list(sibling_ids))
        ok = delete_quarantine_entry(_get_quarantine_dir(), entry_id)
        if not ok:
            return jsonify({"success": False, "error": _msg('quarantine.errors.entryNotFound', "Entry not found")}), 404
        deleted = 1
        for sib_id in sibling_ids:
            try:
                if delete_quarantine_entry(_get_quarantine_dir(), sib_id):
                    deleted += 1
            except Exception as sib_exc:
                logger.warning(f"[Quarantine] Failed deleting sibling {sib_id}: {sib_exc}")
        _settle_after_delete(track_infos)
        if deleted > 1:
            logger.info(f"[Quarantine] Deleted {entry_id} + {deleted - 1} sibling candidate(s)")
        return jsonify({"success": True, "deleted": deleted})
    except Exception as e:
        logger.error(f"[Quarantine] Error deleting {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/delete', methods=['POST'])
@admin_only
def delete_quarantine_items():
    """Delete the listed entries, and only those.

    The review menu's "Delete all Not confirmed" and the like: the page picks
    the entries from the full list, shows how many in its confirm, and sends
    exactly those ids. Anything quarantined in the meantime stays.
    """
    body = request.get_json(silent=True)
    ids = body.get('ids') if isinstance(body, dict) else None
    if not isinstance(ids, list):
        return jsonify({"success": False, "error": "ids must be a list"}), 400
    from core.imports.quarantine import delete_quarantine_entries
    # an id is a file name in the quarantine folder, never a path
    safe = [entry_id for entry_id in ids
            if isinstance(entry_id, str) and entry_id not in ('', '.', '..')
            and os.path.basename(entry_id) == entry_id]
    from core.imports.quarantine_settle import track_infos_for
    track_infos = track_infos_for(_get_quarantine_dir(), safe)
    try:
        deleted, missing = delete_quarantine_entries(_get_quarantine_dir(), safe)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[Quarantine] Failed deleting listed entries: {exc}")
        return jsonify({"success": False, "error": str(exc)}), 500
    _settle_after_delete(track_infos)
    missing += len(ids) - len(safe)
    logger.info(f"[Quarantine] Deleted {deleted} of {len(ids)} listed entries")
    return jsonify({"success": True, "deleted": deleted, "missing": missing})


def _after_approved_import(context, batch):
    """What a finished batch does for its tracks, for one approved later.

    An approval can come long after its batch finished (or a restart dropped
    it), so no batch completion runs for it: the media server never heard of
    the file, and the playlist the track was downloaded for was never pushed
    again, so an approved playlist track waited for the playlist's next full
    sync (#1976). Only after the pipeline produced a real final file and no
    rejection flag."""
    try:
        from core.imports.pipeline import import_rejection_reason
        final_path = context.get('_final_processed_path') or context.get('_final_path')
        if not final_path or not os.path.isfile(final_path) or import_rejection_reason(context) is not None:
            return
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Quarantine] post-approval check failed: %s", exc)
        return
    # the playlist it was downloaded for: synced again once the scan and the
    # database update below have the track (the same chain a batch uses)
    try:
        from core.sync.post_download_sync import register_completed_playlist_batch
        snapshot = {'approved': {'status': 'completed', 'track_info': context.get('track_info') or {}}}
        register_completed_playlist_batch(batch or {}, tasks_snapshot=snapshot)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[Quarantine] post-approval playlist sync not queued: %s", exc)
    try:
        automation_engine = _automation_engine()
        web_scan_manager = _web_scan_manager()
        auto_scan_on = (
            automation_engine is None
            or automation_engine.is_event_action_enabled('batch_complete', 'scan_library')
        )
        if web_scan_manager and auto_scan_on:
            web_scan_manager.request_scan("Quarantine approval completed", scope="downloads")
    except Exception as scan_exc:  # noqa: BLE001
        logger.warning("[Quarantine] Post-approval media scan failed: %s", scan_exc)


def _lift_doubted_copies(context):
    """the user says this copy is the song: the other copies of it blocked
    only for a doubt (AcoustID couldn't confirm, shorter than expected) can be
    picked again (#2865, #2848). fail-open, the approve goes on either way"""
    try:
        from core.imports.context import get_import_clean_artist, get_import_clean_title
        from core.imports.context import get_import_context_artist, get_import_original_search
        artist_ctx = get_import_context_artist(context)
        artist = get_import_clean_artist(
            context, default=(artist_ctx.get("name", "") if isinstance(artist_ctx, dict) else ""))
        title = get_import_clean_title(context, default=get_import_original_search(context).get("title", ""))
        lifted = get_database().lift_soft_quarantine_blocks(artist, title)
        if lifted:
            logger.info(f"[Quarantine] Approved {artist} - {title}: let {lifted} doubted copies back in")
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[Quarantine] lifting doubted copies skipped: {exc}")


@bp.route('/api/quarantine/<entry_id>/approve', methods=['POST'])
@admin_only
def approve_quarantine_item(entry_id):
    """One-click approve: restore the file and re-run post-process with the
    quarantine gates skipped for this explicit user-approved pass."""
    try:
        from core.imports.quarantine import approve_quarantine_entry_detailed
        # Restore inside the soulseek download dir so existing path-resolution
        # logic finds it. Unique subdir keeps it from re-mingling with active
        # transfers.
        restore_dir = os.path.join(
            docker_resolve_path(config_manager.get('soulseek.download_path', './downloads')),
            'Transfer',
        )
        _req = request.get_json(silent=True) or {}
        # #876: capture the sibling alternatives BEFORE approving — the approve
        # restores (moves) this entry's file out of quarantine, after which its
        # own group_key can no longer be looked up by id. Read-only here; the
        # actual deletion happens only after the re-import is safely kicked off.
        _sibling_ids = []
        if _req.get('remove_siblings'):
            from core.imports.quarantine import find_quarantine_siblings
            try:
                _sibling_ids = find_quarantine_siblings(_get_quarantine_dir(), entry_id)
            except Exception as sib_exc:
                logger.warning(f"[Quarantine] Sibling lookup for {entry_id} failed: {sib_exc}")
        # the song may have a file by now: the retry found another copy while
        # this one waited (#3040). the review asks, anybody else gets the
        # better one of the two
        from core.imports.approve_over_copy import CHOICES, REPLACE, apply_choice, compare, library_copy
        from core.imports.quarantine import (
            get_quarantine_entry_context, get_quarantine_entry_stream_info)
        _choice = _req.get('library_copy') if _req.get('library_copy') in CHOICES else None
        _held = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        _held_context = get_quarantine_entry_context(_get_quarantine_dir(), entry_id) if _held else None
        _copy = library_copy(get_database(), config_manager, _held_context) if _held_context else None
        if _copy and _choice is None:
            _both = compare(_copy, _held[0], _held[1], _held_context)
            if _req.get('ask'):
                return jsonify({"success": False, "needs_choice": True, **_both})
            if not _both['better']:
                return jsonify({
                    "success": False, "kept_library_copy": True, **_both,
                    "error": _msg('quarantine.errors.libraryCopyNotBetter',
                                  "Your library already has this song, and this copy isn't better"),
                })
            _choice = REPLACE
        result, err_msg, err_status = approve_quarantine_entry_detailed(
            _get_quarantine_dir(), entry_id, restore_dir
        )
        if result is None:
            return jsonify({
                "success": False,
                "error": localize_approve_error(err_msg) if err_msg else _msg('quarantine.errors.approveFailed', "Approve failed"),
            }), err_status
        restored_path, context, trigger = result
        _lift_doubted_copies(context)
        # User approval means "import this file"; skip all quarantine gates
        # for this one restored pass so multi-reason failures do not loop.
        context['_skip_quarantine_check'] = 'all'
        context['_approved_quarantine_trigger'] = trigger
        apply_choice(context, _copy, _choice)
        # Acquisition tracks: the approve resolves this track by hand, so the
        # persistent retry walk must not be resumable after a restart.
        try:
            from core.acquisition.pipeline_callback import notify_quarantine_approved
            notify_quarantine_approved(context)
        except Exception as _acq_journal_exc:
            logger.debug(f"[Quarantine] acquisition retry journal close skipped: {_acq_journal_exc}")
        # If the caller (download-modal chooser) passed the originating task, run
        # the re-import through the verification WRAPPER with that task_id so the
        # task is marked completed on success — otherwise the modal row stays
        # stuck on "Quarantined" even though the file imported. The sidecar
        # context lost task_id/batch_id (the wrapper pops them before quarantine),
        # so we re-supply them here. Manager-tab approvals (no task_id) keep the
        # original inner-pipeline path.
        _task_id = (_req.get('task_id') or '').strip() or None
        _batch_id = None
        if _task_id:
            with tasks_lock:
                _t = download_tasks.get(_task_id)
                if isinstance(_t, dict):
                    _batch_id = _t.get('batch_id')
        else:
            # Manager-tab approve: no task_id in the request. Find the task that
            # owns this quarantine entry so the re-import marks it completed in
            # the downloads list without waiting for the batch to finish.
            with tasks_lock:
                for _tid, _t in download_tasks.items():
                    if isinstance(_t, dict) and _t.get('quarantine_entry_id') == entry_id:
                        _task_id = _tid
                        _batch_id = _t.get('batch_id')
                        break
        if _task_id:
            context['task_id'] = _task_id
            if _batch_id:
                context['batch_id'] = _batch_id
        context_key = f"approve_{entry_id}_{int(time.time())}"
        # the batch the track came in with, while it's still in memory: a
        # playlist sync batch keeps its playlist there, not on the track
        try:
            from core.runtime_state import download_batches
            _batch = dict(download_batches.get(_batch_id) or {}) if _batch_id else {}
        except Exception:  # noqa: BLE001 - no batch is just less provenance
            _batch = {}

        def _reprocess():
            if _task_id:
                _post_process_matched_download_with_verification(
                    context_key, context, restored_path, _task_id, _batch_id,
                )
            else:
                _post_process_matched_download(context_key, context, restored_path)
            _after_approved_import(context, _batch)
        threading.Thread(target=_reprocess, daemon=True).start()
        logger.info(f"[Quarantine] Approved {entry_id} (original_trigger={trigger}, bypass=all, task={_task_id}) → re-running pipeline")
        # #876: once one alternative for a song is accepted, the other
        # quarantined attempts at the SAME intended target are redundant
        # failed downloads of a track the user now owns. Delete the siblings
        # captured above (scoped to the quarantine manager via `remove_siblings`
        # — the download-modal chooser passes no flag and is unaffected).
        removed_siblings = []
        if _sibling_ids:
            from core.imports.quarantine import delete_quarantine_entry
            try:
                for sib_id in _sibling_ids:
                    if delete_quarantine_entry(_get_quarantine_dir(), sib_id):
                        removed_siblings.append(sib_id)
                if removed_siblings:
                    logger.info(f"[Quarantine] Auto-removed {len(removed_siblings)} sibling alternative(s) of {entry_id}: {removed_siblings}")
            except Exception as sib_exc:
                logger.warning(f"[Quarantine] Sibling cleanup for {entry_id} failed: {sib_exc}")
        # Cancel any still-running quarantine-retry task for the same track so
        # the engine doesn't keep fetching new candidates after the user has
        # already accepted one. Match by track title from the restored context.
        cancelled_retry_task = None
        try:
            ti = context.get('track_info') if isinstance(context.get('track_info'), dict) else {}
            _approved_name = (ti.get('name') or '').strip().lower()
            if _approved_name:
                with tasks_lock:
                    for _tid, _t in download_tasks.items():
                        if not _t.get('_quarantine_retry'):
                            continue
                        if _t.get('status') in ('completed', 'cancelled', 'failed'):
                            continue
                        _tti = _t.get('track_info') if isinstance(_t.get('track_info'), dict) else {}
                        if (_tti.get('name') or '').strip().lower() == _approved_name:
                            _t['status'] = 'cancelled'
                            _t['_quarantine_approved_alternative'] = True
                            cancelled_retry_task = _tid
                            logger.info(f"[Quarantine] Cancelled in-flight retry task {_tid} for '{_approved_name}' (user approved alternative)")
                            break
        except Exception as _crt_exc:
            logger.debug(f"[Quarantine] Retry-cancel scan failed: {_crt_exc}")
        return jsonify({
            "success": True,
            "trigger_bypassed": "all",
            "original_trigger": trigger,
            "removed_siblings": removed_siblings,
            "cancelled_retry_task": cancelled_retry_task,
        })
    except Exception as e:
        logger.error(f"[Quarantine] Error approving {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/<entry_id>/stream', methods=['GET'])
@requires("music.access")
def stream_quarantine_item(entry_id):
    """Stream a quarantined audio file in-app (range-supported) so the user can
    listen before deciding to approve, search again, or delete it. The file
    lives in the quarantine dir with a `.quarantined` suffix, so the real audio
    extension (and thus Content-Type) is recovered from the sidecar."""
    try:
        from core.imports.quarantine import get_quarantine_entry_stream_info
        info = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        if info is None:
            return jsonify({"error": _msg('quarantine.errors.fileNotFound', "Quarantined file not found")}), 404
        file_path, extension = info
        mimetype = _AUDIO_MIME_TYPES.get(extension, 'audio/mpeg')
        return _serve_audio_file_with_range(file_path, mimetype_override=mimetype)
    except Exception as e:
        logger.error(f"[Quarantine] Error streaming {entry_id}: {e}")
        return jsonify({"error": str(e)}), 500


def _get_quarantine_entry(entry_id):
    from core.imports.quarantine import list_quarantine_entries
    for entry in list_quarantine_entries(_get_quarantine_dir()):
        if entry.get('id') == entry_id:
            return entry
    return None


@bp.route('/api/quarantine/<entry_id>/play', methods=['POST'])
@requires("music.access")
def play_quarantine_item(entry_id):
    """Load a quarantined file into the media player (review queue ▶)."""
    try:
        from core.imports.quarantine import get_quarantine_entry_stream_info
        info = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        if info is None:
            return jsonify({"success": False, "error": _msg('quarantine.errors.fileNotFound', "Quarantined file not found")}), 404
        file_path, extension = info
        entry = _get_quarantine_entry(entry_id) or {}
        title = entry.get('expected_track') or entry.get('original_filename') or os.path.basename(file_path)
        play_title = _msg('quarantine.labels.quarantinedTitle', "{{title}} (quarantined)", title=title)
        _set_review_play_session(
            file_path, play_title, entry.get('expected_artist'), '',
            mimetype=_AUDIO_MIME_TYPES.get(extension, 'audio/mpeg'))
        return jsonify({"success": True, "track_info": {
            "title": play_title,
            "artist": entry.get('expected_artist') or '',
            "album": '',
        }})
    except Exception as e:
        logger.error(f"[Quarantine] Play failed for {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/<entry_id>/compare-stream', methods=['POST'])
@requires("music.access")
def compare_stream_quarantine_item(entry_id):
    """Stream-search the EXPECTED track for a quarantined file (A/B compare),
    using the quarantined file's duration to guide candidate ranking."""
    try:
        from core.imports.quarantine import get_quarantine_entry_stream_info
        entry = _get_quarantine_entry(entry_id)
        if not entry:
            return jsonify({"success": False, "error": _msg('quarantine.errors.quarantineEntryNotFound', "Quarantine entry not found")}), 404
        track_name = entry.get('expected_track') or ''
        artist_name = entry.get('expected_artist') or ''
        if not track_name:
            return jsonify({"success": False,
                            "error": _msg('quarantine.errors.noExpectedMetadata', "Entry has no expected-track metadata")}), 400
        info = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        duration_ms = _audio_file_duration_ms(info[0]) if info else 0
        result = _search_stream.stream_search_track(
            track_name=track_name,
            artist_name=artist_name,
            album_name='',
            duration_ms=duration_ms,
            config_manager=config_manager,
            download_orchestrator=_download_orchestrator(),
            matching_engine=_matching_engine(),
            run_async=run_async,
        )
        if result is None:
            return jsonify({"success": False,
                            "error": _msg('quarantine.errors.noStreamCandidate', "No suitable stream candidate found")}), 404
        result['title'] = track_name
        result['artist'] = artist_name
        return jsonify({"success": True, "result": result})
    except Exception as e:
        logger.error(f"[Quarantine] Compare-stream failed for {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/<entry_id>/entry', methods=['GET'])
@requires("music.access")
def get_quarantine_audit_entry(entry_id):
    """Synthesize a library_history-shaped entry from a quarantine sidecar so
    the review queue opens the SAME Audit Trail modal for quarantined files
    (they were never imported, so no history row exists). ``id`` is None on
    purpose — the modal fetches tags/lyrics through ``_file_tags_url``."""
    try:
        from core.imports.quarantine import (
            get_quarantine_entry_context, get_quarantine_entry_stream_info)
        entry = _get_quarantine_entry(entry_id)
        if not entry:
            return jsonify({"success": False, "error": _msg('quarantine.errors.quarantineEntryNotFound', "Quarantine entry not found")}), 404
        ctx = get_quarantine_entry_context(_get_quarantine_dir(), entry_id)
        info = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        osr = ctx.get('original_search_result') if isinstance(ctx.get('original_search_result'), dict) else {}
        username = (osr.get('username') or '') if isinstance(osr, dict) else ''
        streaming = ('tidal', 'youtube', 'qobuz', 'hifi', 'deezer_dl',
                     'lidarr', 'soundcloud', 'amazon', 'friend', 'plugin')
        ti = ctx.get('track_info') if isinstance(ctx.get('track_info'), dict) else {}
        album_raw = ti.get('album', '')
        album_name = album_raw.get('name', '') if isinstance(album_raw, dict) else str(album_raw or '')
        synthetic = {
            'id': None,
            'event_type': 'download',
            'title': entry.get('expected_track') or entry.get('original_filename') or '',
            'artist_name': entry.get('expected_artist') or '',
            'album_name': album_name,
            'created_at': entry.get('timestamp') or '',
            'thumb_url': entry.get('thumb_url') or '',
            'file_path': info[0] if info else '',
            'quality': ctx.get('_audio_quality') or '',
            'download_source': username if username in streaming else ('soulseek' if username else ''),
            'source_filename': entry.get('source_filename') or '',
            'source_artist': (osr.get('artist') or '') if isinstance(osr, dict) else '',
            'source_track_title': (osr.get('title') or osr.get('name') or '') if isinstance(osr, dict) else '',
            'acoustid_result': 'fail' if entry.get('trigger') == 'acoustid' else None,
            'verification_status': None,
            '_quarantined': True,
            '_quarantine_reason': entry.get('reason') or '',
            '_file_tags_url': f"/api/quarantine/{entry_id}/file-tags",
        }
        return jsonify({"success": True, "entry": synthetic})
    except Exception as e:
        logger.error(f"[Quarantine] Audit entry failed for {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@bp.route('/api/quarantine/<entry_id>/file-tags', methods=['GET'])
@requires("music.access")
def get_quarantine_file_tags(entry_id):
    """Embedded tags of a quarantined file — feeds the Audit modal's Tags /
    Lyrics tabs. mutagen detects the format from content, so the swapped
    `.quarantined` extension is no obstacle."""
    try:
        from core.imports.quarantine import get_quarantine_entry_stream_info
        from core.library.file_tags import read_embedded_tags
        info = get_quarantine_entry_stream_info(_get_quarantine_dir(), entry_id)
        if info is None:
            return jsonify({'success': False, 'error': _msg('quarantine.errors.fileNotFound', "Quarantined file not found")}), 404
        result = read_embedded_tags(info[0])
        return jsonify({'success': True, **result})
    except Exception as e:
        logger.error(f"[Quarantine] File-tags failed for {entry_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500



@bp.route('/api/quarantine/<entry_id>/recover', methods=['POST'])
@admin_only
def recover_quarantine_item(entry_id):
    """Fallback for legacy thin sidecars: move file into Staging so the user
    can manually finish via the existing Import flow."""
    try:
        from core.acquisition.recovery import recover_quarantine_entry_to_staging
        from core.imports.staging import get_staging_path
        recovery = recover_quarantine_entry_to_staging(
            get_database()._get_connection,
            quarantine_dir=_get_quarantine_dir(),
            staging_dir=get_staging_path(),
            entry_id=entry_id,
        )
        if not recovery:
            return jsonify({"success": False, "error": _msg('quarantine.errors.entryNotFound', "Entry not found")}), 404
        return jsonify({
            "success": True,
            "staged_path": recovery.staged_path,
            "recovery": recovery.to_public_dict(),
        })
    except Exception as e:
        logger.error(f"[Quarantine] Error recovering {entry_id}: {e}")
        return jsonify({"success": False, "error": str(e)}), 500



def create_blueprint() -> Blueprint:
    return bp
