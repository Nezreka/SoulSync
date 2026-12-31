"""Library Repair Worker endpoints, lifted out of web_server.py.

The thin HTTP surface over core/repair_worker.py: status, job control, findings
listing/resolution, history. The worker itself is built and started by
web_server at boot (it owns the progress-callback wiring and the automation
event bridge); this module only needs to READ that singleton, so it takes a
getter — the worker can legitimately be None when initialization failed, and
every handler already answers that case itself.
"""

from __future__ import annotations

import threading
import time

from flask import Blueprint, jsonify, request

from utils.logging_config import get_logger
from core.permissions import requires
from core.profile_context import admin_only

logger = get_logger("api.repair")

bp = Blueprint("repair", __name__)


@bp.before_request
def _admin_manages_this():
    """Running repair jobs and acting on findings is the admin's to change (Nov 13 2026). Reading stays open: the
    pages that show it are not admin pages."""
    from flask import jsonify as _jsonify, request as _request
    from core.profile_context import is_admin_request
    if _request.method in ("POST", "PUT", "PATCH", "DELETE") and not is_admin_request():
        return _jsonify({"success": False, "error": "Admin access required"}), 403
    return None

_worker_getter = lambda: None   # noqa: E731 - replaced by configure()
# web_server helpers a couple of handlers call (injected — importing web_server
# from here would be circular): artist-image URL fixup for findings artwork, and
# the metadata cache used when resolving a finding re-enriches.
fix_artist_image_url = None
get_metadata_cache = None


def configure(*, worker_getter, image_url_fixer, metadata_cache):
    global _worker_getter, fix_artist_image_url, get_metadata_cache
    _worker_getter = worker_getter
    fix_artist_image_url = image_url_fixer
    get_metadata_cache = metadata_cache


def _repair_worker():
    return _worker_getter()


def _safe_int(val, default=0):
    try:
        if val is None or val == '' or str(val).strip().lower() in ('undefined', 'null', 'nan'):
            return default
        return int(val)
    except (TypeError, ValueError):
        return default


def create_blueprint():
    return bp


_VIEW_KEYS = ('job_id', 'status', 'severity', 'finding_type', 'q',
              'group_by', 'group_artist', 'group_album')


def _view_filters(data) -> dict:
    """The filters of the view a selection was made in (``scope`` in the
    body). Fix Selected and Dismiss Selected act only on ids that view still
    lists, checked here, not trusted from the client (review 5 W3-TT)."""
    scope = data.get('scope') if isinstance(data, dict) else None
    if not isinstance(scope, dict):
        scope = {}
    return {key: (scope.get(key) or None) for key in _VIEW_KEYS}


# --- Repair Worker API Endpoints ---

@bp.route('/api/repair/status', methods=['GET'])
@requires("music.access")
def repair_status():
    """Get repair worker status"""
    try:
        if _repair_worker() is None:
            return jsonify({
                'enabled': False,
                'running': False,
                'paused': True,
                'idle': False,
                'current_item': None,
                'current_job': None,
                'findings_pending': 0,
                'stats': {'scanned': 0, 'repaired': 0, 'skipped': 0, 'errors': 0, 'pending': 0},
                'progress': {}
            }), 200

        status = _repair_worker().get_stats()
        return jsonify(status), 200
    except Exception as e:
        logger.error(f"Error getting repair status: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/toggle', methods=['POST'])
@admin_only
def repair_toggle():
    """Toggle master enable/disable"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        new_state = _repair_worker().toggle()
        logger.info("Repair worker %s via UI", "enabled" if new_state else "disabled")
        return jsonify({'enabled': new_state}), 200
    except Exception as e:
        logger.error(f"Error toggling repair worker: {e}")
        return jsonify({'error': str(e)}), 500

# Backward compat aliases
@bp.route('/api/repair/pause', methods=['POST'])
@admin_only
def repair_pause():
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400
        _repair_worker().pause()
        return jsonify({'status': 'paused'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/resume', methods=['POST'])
@admin_only
def repair_resume():
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400
        _repair_worker().resume()
        return jsonify({'status': 'running'}), 200
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/jobs', methods=['GET'])
@requires("music.access")
def repair_jobs_list():
    """Get all jobs with config and last run info"""
    try:
        if _repair_worker() is None:
            return jsonify({'jobs': []}), 200
        jobs = _repair_worker().get_all_job_info()
        return jsonify({'jobs': jobs}), 200
    except Exception as e:
        logger.error(f"Error getting repair jobs: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/jobs/<job_id>/toggle', methods=['POST'])
@admin_only
def repair_job_toggle(job_id):
    """Enable/disable a specific job"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        enabled = data.get('enabled')

        if enabled is None:
            # Toggle — get current state and flip it
            config = _repair_worker().get_job_config(job_id)
            enabled = not config.get('enabled', False)

        _repair_worker().set_job_enabled(job_id, enabled)
        logger.info("Repair job %s %s via UI", job_id, "enabled" if enabled else "disabled")
        return jsonify({'job_id': job_id, 'enabled': enabled}), 200
    except Exception as e:
        logger.error(f"Error toggling repair job {job_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/jobs/<job_id>/settings', methods=['PUT'])
@admin_only
def repair_job_settings(job_id):
    """Update job interval and/or settings"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        interval_hours = data.get('interval_hours')
        settings = data.get('settings')

        _repair_worker().set_job_settings(job_id, interval_hours=interval_hours, settings=settings)
        logger.info("Repair job %s settings updated via UI", job_id)
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error updating repair job settings {job_id}: {e}")
        return jsonify({'error': str(e)}), 500

_MAX_SCOPED_TRACKS = 50000


def _track_file_paths(db, track_ids):
    """The live file paths of the given catalogue tracks, sorted."""
    import json
    ids = sorted({int(t) for t in track_ids})
    if not ids:
        return []
    conn = db._get_connection()
    try:
        return [row[0] for row in conn.execute(
            "SELECT DISTINCT path FROM lib2_track_files"
            " WHERE track_id IN (SELECT value FROM json_each(?))"
            " AND path IS NOT NULL AND TRIM(path)<>''"
            " AND COALESCE(file_state,'active')='active' ORDER BY path",
            (json.dumps(ids),))]
    finally:
        conn.close()


@bp.route('/api/repair/jobs/<job_id>/run', methods=['POST'])
@admin_only
def repair_job_run(job_id):
    """Trigger immediate run of a specific job.

    Optional JSON body ``{"artist_id": 1, "artist_name": "..."}`` resolves a
    Library-v2 artist to an exact file allowlist, ``{"album_id": 1}`` and
    ``{"track_id": 1}`` one album or one song. A job that can't keep to it is
    refused, it would run library-wide."""
    try:
        worker = _repair_worker()
        from core.repair_jobs.cache_evictor import worker_cannot_take_it
        if job_id == 'cache_evictor' and worker_cannot_take_it(worker):
            # #2478: during a library upgrade the worker isn't started yet or
            # is held for it, and a queued run would wait for the whole
            # upgrade. the cache cleanup never touches the catalogue, so it
            # runs now (the cache only, see run_cleanup_now)
            from core.repair_jobs.cache_evictor import run_cleanup_now
            database = getattr(worker, 'db', None)
            if database is None:
                from database.music_database import get_database
                database = get_database()
            started = run_cleanup_now(database)
            return jsonify({'success': True, 'job_id': job_id, 'direct': True,
                            'already_running': not started}), 200
        if worker is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        body = request.get_json(silent=True) or {}
        artist_name = str(body.get('artist_name') or '').strip()
        artist_id = body.get('artist_id')
        scope, title = None, None
        release = next((kind for kind in ('track', 'album') if body.get(f'{kind}_id') is not None), None)
        track_ids = body.get('track_ids')
        if track_ids is not None:
            # a hand-picked list of catalogue tracks (e.g. the suspects of a
            # check): their live files become the run's exact file scope.
            # Only for jobs that honour a file scope (run_job_now refuses
            # the others), never widened to the library
            if not isinstance(track_ids, list) or len(track_ids) > _MAX_SCOPED_TRACKS:
                return jsonify({'error': f'track_ids must be a list of at most '
                                         f'{_MAX_SCOPED_TRACKS} ids'}), 400
            paths = _track_file_paths(_repair_worker().db, track_ids)
            if not paths:
                # nothing to scope to: some jobs read an empty allowlist as
                # "no scope", so it is refused here, never queued
                return jsonify({'error': 'none of these tracks has a live file'}), 400
            scope = {'file_paths': paths}
            title = f"{len(paths)} listed files"
        elif release:
            from core.repair_jobs.base import build_release_file_scope
            title, scope = build_release_file_scope(_repair_worker().db, release, body[f'{release}_id'])
        elif artist_id is not None:
            from core.repair_jobs.base import build_artist_file_scope
            scope = build_artist_file_scope(_repair_worker().db, artist_id, artist_name)
            artist_name = scope['artist_name']
        elif artist_name:
            scope = {'artist_name': artist_name}
        # E-14: a run started by hand covers the library the caller has
        # selected. Only where there is more than one to choose between.
        from core.library_scope import any_own_library_exists, current_library_scope
        if any_own_library_exists():
            scope = dict(scope or {})
            scope['library'] = current_library_scope()
        _repair_worker().run_job_now(job_id, scope=scope)
        logger.info("Repair job %s triggered manually via UI%s", job_id,
                    f" (scope: {title or artist_name})" if title or artist_name else "")
        return jsonify({
            'success': True,
            'job_id': job_id,
            'scoped_to': title or artist_name or None,
            'scope_files': len(scope.get('file_paths', [])) if scope else None,
        }), 200
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.error(f"Error running repair job {job_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/jobs/<job_id>/stop', methods=['POST'])
@admin_only
def repair_job_stop(job_id):
    """Stop a running (or queued) job — signals its scan loop to unwind (#970)."""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        outcome = _repair_worker().stop_current_job(job_id)
        logger.info("Repair job %s stop requested via UI: %s", job_id, outcome)
        return jsonify({'success': True, 'job_id': job_id, **outcome}), 200
    except Exception as e:
        logger.error(f"Error stopping repair job {job_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings', methods=['GET'])
@requires("admin.tools")
def repair_findings_list():
    """Get paginated findings with filters"""
    try:
        if _repair_worker() is None:
            return jsonify({'items': [], 'total': 0, 'page': 0, 'limit': 50}), 200

        job_id = request.args.get('job_id')
        status = request.args.get('status')
        severity = request.args.get('severity')
        finding_type = request.args.get('finding_type')
        sort = request.args.get('sort')
        q = request.args.get('q')
        page = _safe_int(request.args.get('page'), 0)
        limit = _safe_int(request.args.get('limit'), 50)

        # one album's (or artist's) rows by the grid's own key, for the
        # album tray (review 5 W3-TU-1); only sent when asked for
        group = {}
        if request.args.get('group_by'):
            group = {'group_by': request.args.get('group_by'),
                     'group_artist': request.args.get('group_artist'),
                     'group_album': request.args.get('group_album')}

        result = _repair_worker().get_findings(
            job_id=job_id, status=status, severity=severity,
            page=page, limit=limit, finding_type=finding_type,
            sort=sort, q=q, **group
        )

        # Fix Plex/Jellyfin relative thumb URLs in finding details
        for item in result.get('items', []):
            # the row's own pictures (core.repair_worker.attach_finding_art)
            for key in ('album_thumb_url', 'artist_thumb_url'):
                if item.get(key):
                    item[key] = fix_artist_image_url(item[key])
            details = item.get('details')
            if details and isinstance(details, dict):
                for key in ('album_thumb_url', 'artist_thumb_url'):
                    if details.get(key):
                        details[key] = fix_artist_image_url(details[key])

        return jsonify(result), 200
    except Exception as e:
        logger.error(f"Error getting repair findings: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/cover', methods=['GET'])
@requires("admin.tools")
def repair_finding_cover(finding_id):
    """#2169: a cover finding's library, files and folder as they are now,
    the found cover and its source, and what Apply Art would do in each"""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        state = _repair_worker().cover_finding_state(finding_id)
        if state is None:
            return jsonify({'success': False, 'error': 'Not a cover finding for an album in the library'}), 404
        return jsonify({'success': True, **state}), 200
    except Exception as e:
        logger.error(f"Error reading cover state for finding {finding_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/cover-image', methods=['GET'])
@requires("admin.tools")
def repair_finding_cover_image(finding_id):
    """the cover in one place (library, files or folder), for the tiles"""
    from flask import Response
    try:
        if _repair_worker() is None:
            return '', 404
        data = _repair_worker().cover_finding_image(finding_id, request.args.get('place') or '')
        if not data:
            return '', 404
        mime = ('image/png' if data[:8] == b'\x89PNG\r\n\x1a\n'
                else 'image/webp' if data[8:12] == b'WEBP' else 'image/jpeg')
        response = Response(data, mimetype=mime)
        # what is on disk now: never a cached answer from before an apply
        response.headers['Cache-Control'] = 'no-store'
        return response
    except Exception as e:
        logger.error(f"Error reading cover image for finding {finding_id}: {e}")
        return '', 404

@bp.route('/api/repair/findings/<int:finding_id>/keep-best-preview', methods=['GET'])
@requires("admin.tools")
def repair_finding_keep_best_preview(finding_id):
    """#2172: what Keep Best would do for a duplicate finding, nothing
    changed. ``action`` is the fix action it would send (keep_best,
    file-<id>, with :confirmed / :move / :nomove)"""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        preview = _repair_worker().duplicate_finding_preview(
            finding_id, request.args.get('action') or 'keep_best')
        if preview is None:
            return jsonify({'success': False, 'error': 'Not a duplicate finding'}), 404
        return jsonify(preview), 200
    except Exception as e:
        logger.error(f"Error previewing Keep Best for finding {finding_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/findings/keep-best-summary', methods=['GET'])
@requires("admin.tools")
def repair_findings_keep_best_summary():
    """#2179: what a bulk Keep Best over the open duplicate findings would
    do, before it runs: how many go through and how many need you, why,
    with moving playlist entries off and on. ``ids`` narrows it to a
    selection (comma separated)"""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        ids = [int(part) for part in (request.args.get('ids') or '').split(',') if part.strip().isdigit()]
        summary = _repair_worker().keep_best_summary(
            job_id=request.args.get('job_id') or None,
            severity=request.args.get('severity') or None,
            finding_ids=ids or None)
        if summary is None:
            return jsonify({'success': False, 'error': 'Could not read the duplicate findings'}), 500
        return jsonify({'success': True, **summary}), 200
    except Exception as e:
        logger.error(f"Error summarising Keep Best: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/findings/counts', methods=['GET'])
@requires("admin.tools")
def repair_findings_counts():
    """Get findings counts by status"""
    try:
        if _repair_worker() is None:
            return jsonify({'pending': 0, 'resolved': 0, 'dismissed': 0, 'total': 0}), 200

        counts = _repair_worker().get_findings_counts()
        return jsonify(counts), 200
    except Exception as e:
        logger.error(f"Error getting findings counts: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/groups', methods=['GET'])
@requires("admin.tools")
def repair_findings_groups():
    """Findings folded to one row per TYPE — what the inbox renders.

    The flat list meant paging 30-at-a-time through thousands of rows with no
    way to see that most of them were one safe, one-click type.
    """
    try:
        if _repair_worker() is None:
            return jsonify({'groups': []}), 200
        # the inbox's job and severity filters: each row counts what its
        # bulk buttons act on (review 5 W3-TT)
        groups = _repair_worker().get_finding_groups(
            job_id=request.args.get('job_id') or None,
            severity=request.args.get('severity') or None)
        for group in groups:
            if group.get('art'):
                group['art'] = [fix_artist_image_url(url) for url in group['art']]
        return jsonify({'groups': groups}), 200
    except Exception as e:
        logger.error(f"Error grouping repair findings: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/albums', methods=['GET'])
@requires("admin.tools")
def repair_findings_albums():
    """Findings folded to one row per album (or artist), worst audio first.

    Nobody reviews an upgrade backlog one track at a time - the decision is
    "re-rip this album" or "everything by them is a bad rip". This is that
    unit, carrying the artwork already stored on the finding so the grid can
    render without a lookup per row.
    """
    try:
        if _repair_worker() is None:
            return jsonify({'groups': []}), 200
        group_by = request.args.get('group_by') or 'album'
        if group_by not in ('album', 'artist'):
            return jsonify({'error': 'group_by must be album or artist'}), 400
        groups = _repair_worker().get_finding_albums(
            group_by=group_by,
            job_id=request.args.get('job_id'),
            status=request.args.get('status') or 'pending',
            finding_type=request.args.get('finding_type'),
            q=request.args.get('q'),
            limit=_safe_int(request.args.get('limit'), 200),
        )
        # Same relative-thumb repair the flat list does; a Plex/Jellyfin path
        # is not loadable from the browser as stored.
        for g in groups:
            for key in ('album_thumb_url', 'artist_thumb_url'):
                if g.get(key):
                    g[key] = fix_artist_image_url(g[key])
        return jsonify({'groups': groups}), 200
    except Exception as e:
        logger.error(f"Error grouping repair findings by album: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/album-action', methods=['POST'])
@admin_only
def repair_findings_album_action():
    """Resolve Album / Dismiss All for one album (or artist) group.

    the server decides which findings belong to the group, so an id the
    client sends from another album is refused, not acted on (review 5
    W3-TU-1).
    """
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400
        data = request.get_json(silent=True) or {}
        action = data.get('action')
        group_by = data.get('group_by') or 'album'
        if action not in ('fix', 'dismiss'):
            return jsonify({'error': 'action must be fix or dismiss'}), 400
        if group_by not in ('album', 'artist'):
            return jsonify({'error': 'group_by must be album or artist'}), 400
        ids = data.get('ids')
        if ids is not None:
            if not isinstance(ids, list):
                return jsonify({'error': 'ids must be a list'}), 400
            try:
                ids = [int(i) for i in ids]
            except (TypeError, ValueError):
                return jsonify({'error': 'ids must be numbers'}), 400
        result = _repair_worker().album_group_action(
            action, group_by, data.get('artist'), data.get('album'),
            finding_ids=ids, job_id=data.get('job_id') or None,
            finding_type=data.get('finding_type') or None)
        return jsonify({'success': not result.get('error'), **result}), 200
    except Exception as e:
        logger.error(f"Error running album action: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/undo', methods=['POST'])
@admin_only
def repair_finding_undo(finding_id):
    """Put back the tags a fix changed, from the before values kept on the
    finding, and reopen it."""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        result = _repair_worker().undo_finding(finding_id)
        return jsonify(result), 200 if result.get('success') else 400
    except Exception as e:
        logger.error(f"Error undoing finding {finding_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ── Filled tags: what SoulSync wrote into files on its own, and its undo ──

def _tag_fill_db():
    worker = _repair_worker()
    return getattr(worker, 'db', None) if worker is not None else None


@bp.route('/api/repair/tag-fills', methods=['GET'])
@requires("admin.tools")
def repair_tag_fills():
    """The blank tags filled lately: the fill setting, totals over ``days``
    (default 7) and the most recent runs."""
    try:
        db = _tag_fill_db()
        if db is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        from core.library2 import tag_fill
        from core.settings import config_manager
        data = tag_fill.summary(db, days=_safe_int(request.args.get('days'), 7),
                                limit=_safe_int(request.args.get('limit'), 20))
        return jsonify({'success': True, 'mode': tag_fill.fill_mode(config_manager),
                        'undo': tag_fill.undo_state(), **data}), 200
    except Exception as e:
        logger.error(f"Error reading filled tags: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/repair/tag-fills/files', methods=['GET'])
@requires("admin.tools")
def repair_tag_fill_files():
    """Every file one run filled (``run``), each with its tags before and after."""
    try:
        db = _tag_fill_db()
        run = (request.args.get('run') or '').strip()
        if db is None or not run:
            return jsonify({'success': False, 'error': 'run is required'}), 400
        from core.library2 import tag_fill
        return jsonify({'success': True, 'files': tag_fill.batch_files(
            db, run, limit=_safe_int(request.args.get('limit'), 500))}), 200
    except Exception as e:
        logger.error(f"Error reading filled tags for a run: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/repair/tag-fills/<int:fill_id>/undo', methods=['POST'])
@admin_only
def repair_tag_fill_undo(fill_id):
    """Put one file's filled tags back to blank. They are not filled again."""
    try:
        db = _tag_fill_db()
        if db is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        from core.library2 import tag_fill
        result = tag_fill.undo_fill(db, fill_id)
        return jsonify(result), 200 if result.get('success') else 400
    except Exception as e:
        logger.error(f"Error undoing filled tags {fill_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/repair/tag-fills/undo-run', methods=['POST'])
@admin_only
def repair_tag_fill_undo_run():
    """Undo every file one run filled, in the background (``{"run": id}``)."""
    try:
        db = _tag_fill_db()
        run = str((request.get_json(silent=True) or {}).get('run') or '').strip()
        if db is None or not run:
            return jsonify({'success': False, 'error': 'run is required'}), 400
        from core.library2 import tag_fill
        result = tag_fill.start_undo_batch(db, run)
        return jsonify(result), 202 if result.get('success') else 400
    except Exception as e:
        logger.error(f"Error undoing a fill run: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/repair/tag-fills/run', methods=['POST'])
@admin_only
def repair_tag_fill_run():
    """Fill now: the next idle moment of the repair worker runs a pass."""
    try:
        worker = _repair_worker()
        if worker is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        from core.library2 import tag_fill
        from core.settings import config_manager
        mode = tag_fill.fill_mode(config_manager)
        if mode == 'off':
            return jsonify({'success': False, 'error': 'Fill empty tags automatically is off'}), 400
        worker.request_tag_fill()
        return jsonify({'success': True, 'mode': mode}), 202
    except Exception as e:
        logger.error(f"Error starting a fill pass: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/reopen', methods=['POST'])
@admin_only
def repair_finding_reopen(finding_id):
    """Put a resolved/dismissed finding back to pending — the undo half of
    dismiss, which is otherwise permanent by design."""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        ok = _repair_worker().reopen_finding(finding_id)
        if not ok:
            return jsonify({'success': False,
                            'error': 'Finding not found or already pending'}), 404
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error reopening finding {finding_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/findings/reopen-all', methods=['POST'])
@admin_only
def repair_findings_reopen_all():
    """Bulk reopen dismissed findings, optionally filtered by
    job_id and/or finding_type. The bulk undo for dismiss. Only
    dismissed rows are touched; resolved findings are never reopened."""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        data = request.get_json(silent=True) or {}
        job_id = data.get('job_id')
        finding_type = data.get('finding_type')
        count = _repair_worker().reopen_findings_bulk(
            job_id=job_id, finding_type=finding_type,
            severity=data.get('severity') or None)
        return jsonify({'success': True, 'reopened': count}), 200
    except Exception as e:
        logger.error(f"Error bulk reopening findings: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/finding-types', methods=['GET'])
@requires("admin.tools")
def repair_finding_types():
    """The finding-type catalog: label, verb, fixable, destructive, job_ids.

    One source of truth for what the UI may offer per type. The client used
    to carry its own list, which drifted: nine backend-fixable types had no
    button and two unfixable ones had a button that could only ever fail.
    """
    try:
        if _repair_worker() is None:
            return jsonify({'types': []}), 200
        return jsonify({'types': _repair_worker().get_finding_type_catalog()}), 200
    except Exception as e:
        logger.error(f"Error getting finding type catalog: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/auto-fix', methods=['POST'])
@admin_only
def repair_set_auto_fix():
    """#2789: switch one finding type's "Fix automatically". body
    {finding_type, auto_fix}. a decision or a destructive type can't be
    switched on (400). answers with the catalog as it is now"""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False, 'error': 'Repair worker not initialized'}), 400
        data = request.get_json(silent=True) or {}
        finding_type = str(data.get('finding_type') or '').strip()
        on = data.get('auto_fix')
        if not finding_type or not isinstance(on, bool):
            return jsonify({'success': False, 'error': 'finding_type and auto_fix (true or false) are required'}), 400
        result = _repair_worker().set_auto_fix(finding_type, on)
        if not result.get('success'):
            return jsonify(result), 400
        return jsonify({**result, 'types': _repair_worker().get_finding_type_catalog()}), 200
    except Exception as e:
        logger.error(f"Error switching auto-fix: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@bp.route('/api/repair/cache-health', methods=['GET'])
@requires("music.access")
def repair_cache_health():
    """Get metadata cache health stats for the repair dashboard"""
    try:
        cache = get_metadata_cache()
        return jsonify(cache.get_health_stats()), 200
    except Exception as e:
        logger.error(f"Error getting cache health: {e}")
        return jsonify({}), 500

@bp.route('/api/repair/findings/<int:finding_id>/fix', methods=['POST'])
@admin_only
def repair_finding_fix(finding_id):
    """Execute the actual fix action for a finding"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        fix_action = data.get('fix_action')  # e.g. 'staging' or 'delete' for orphan files
        if data.get('bulk'):
            # Fix Selected: only a row the view it was picked from still lists
            # (the library on screen and every filter), never a stale one
            # from another library or album (review 5 W3-TT)
            if not _repair_worker().ids_in_view([finding_id], **_view_filters(data)):
                return jsonify({'success': False, 'refused': True,
                                'error': 'Not in the list you picked it from any more'}), 409
        # This route is the single-finding fix, so it is the one place
        # that may declare a fix explicit — and only when the caller
        # does not declare itself bulk: a "Fix Selected" loop posts here
        # once per id but is a bulk run. The distinction decides whether
        # the album completeness fixer may wishlist other artists'
        # tracks.
        result = _repair_worker().fix_finding(
            finding_id, fix_action=fix_action, explicit=not bool(data.get('bulk')))
        return jsonify(result), 200 if result.get('success') else 400
    except Exception as e:
        logger.error(f"Error fixing finding {finding_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/resolve', methods=['POST'])
@admin_only
def repair_finding_resolve(finding_id):
    """Resolve a finding with optional action"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        action = data.get('action')
        success = _repair_worker().resolve_finding(finding_id, action)
        return jsonify({'success': success}), 200
    except Exception as e:
        logger.error(f"Error resolving finding {finding_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/<int:finding_id>/dismiss', methods=['POST'])
@admin_only
def repair_finding_dismiss(finding_id):
    """Dismiss a finding"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        success = _repair_worker().dismiss_finding(finding_id)
        return jsonify({'success': success}), 200
    except Exception as e:
        logger.error(f"Error dismissing finding {finding_id}: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/bulk-fix', methods=['POST'])
@admin_only
def repair_findings_bulk_fix():
    """Bulk fix all pending fixable findings matching filters"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        job_id = data.get('job_id') or None
        severity = data.get('severity') or None
        finding_ids = data.get('ids') or None
        fix_action = data.get('fix_action') or None

        result = _repair_worker().bulk_fix_findings(
            job_id=job_id, severity=severity, finding_ids=finding_ids,
            fix_action=fix_action
        )
        return jsonify({
            'success': True,
            'fixed': result.get('fixed', 0),
            'failed': result.get('failed', 0),
            'skipped': result.get('skipped', 0),
            'other_artist_skipped': result.get('other_artist_skipped', 0),
            'total': result.get('total', 0),
            'errors': result.get('errors', [])
        }), 200
    except Exception as e:
        logger.error(f"Error bulk fixing findings: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/bulk-fix-start', methods=['POST'])
@admin_only
def repair_findings_bulk_fix_start():
    """Start a background bulk-fix run (Fix All at library scale).

    The synchronous /bulk-fix endpoint runs its loop inside the request,
    which times out the browser at thousands of findings while the server
    quietly keeps working. This returns immediately; poll
    /api/repair/bulk-fix/status for progress."""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        result = _repair_worker().start_bulk_fix(
            job_id=data.get('job_id') or None,
            severity=data.get('severity') or None,
            finding_ids=data.get('ids') or None,
            fix_action=data.get('fix_action') or None,
            finding_type=data.get('finding_type') or None,
            safe_only=bool(data.get('safe_only')),
        )
        # An unscoped fix_action is a caller bug, not a transient failure —
        # 400 so it can never look like "nothing matched".
        if result.get('invalid'):
            return jsonify(result), 400
        return jsonify(result), 200
    except Exception as e:
        logger.error(f"Error starting background bulk fix: {e}")
        return jsonify({'started': False, 'error': str(e)}), 500

@bp.route('/api/repair/bulk-fix/status', methods=['GET'])
@requires("admin.tools")
def repair_bulk_fix_status():
    """Progress of the current (or most recent) background bulk fix."""
    try:
        if _repair_worker() is None:
            return jsonify({'running': False}), 200
        return jsonify(_repair_worker().get_bulk_fix_status()), 200
    except Exception as e:
        logger.error(f"Error getting bulk fix status: {e}")
        return jsonify({'running': False, 'error': str(e)}), 500

@bp.route('/api/repair/bulk-fix/stop', methods=['POST'])
@admin_only
def repair_bulk_fix_stop():
    """Stop a running background bulk fix after its current item."""
    try:
        if _repair_worker() is None:
            return jsonify({'success': False}), 400
        _repair_worker().stop_bulk_fix()
        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f"Error stopping bulk fix: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ── Path Mismatch moves (#2829): what a group fix would move, the journal
# of what fixes moved, undo, and moving back what older runs took out of a
# library. One job at a time in a background thread, polled through status.

_moves_lock = threading.Lock()
_moves_state = {'status': 'idle', 'action': None, 'checked': 0, 'total': 0,
                'waiting': None, 'result': None, 'error': None, 'stop': False}


def _moves_public():
    with _moves_lock:
        return {k: v for k, v in _moves_state.items() if k != 'stop'}


def _moves_start(action, work):
    with _moves_lock:
        if _moves_state['status'] == 'running':
            return jsonify({'success': False, 'error': 'A move job is already running'}), 409
        _moves_state.update(status='running', action=action, checked=0, total=0,
                            waiting=None, result=None, error=None, stop=False)

    def progress(done, total):
        with _moves_lock:
            _moves_state.update(checked=int(done), total=int(total), waiting=None)

    def say(words):
        with _moves_lock:
            _moves_state['waiting'] = words

    def should_stop():
        with _moves_lock:
            return bool(_moves_state['stop'])

    def run():
        try:
            result = work(progress, should_stop, say)
            with _moves_lock:
                _moves_state.update(status='done', result=result)
        except Exception as exc:  # noqa: BLE001 - shown where it was asked
            logger.error("path move %s failed: %s", action, exc, exc_info=True)
            with _moves_lock:
                _moves_state.update(status='error', error=str(exc))

    threading.Thread(target=run, daemon=True, name=f'PathMoves-{action}').start()
    return jsonify({'success': True, 'action': action})


def _moves_db():
    worker = _repair_worker()
    return worker.db if worker is not None else None


@bp.route('/api/repair/path-mismatch/scope', methods=['POST'])
@admin_only
def repair_path_mismatch_scope():
    """Counts by source and destination folder for the findings a Path
    Mismatch group fix would take. Read only."""
    worker = _repair_worker()
    if worker is None:
        return jsonify({'error': 'Repair worker not initialized'}), 400
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(worker.path_mismatch_scope(
            job_id=data.get('job_id') or None, severity=data.get('severity') or None,
            finding_ids=data.get('ids') or None)), 200
    except Exception as e:  # noqa: BLE001
        logger.error("Error reading path mismatch scope: %s", e, exc_info=True)
        return jsonify({'error': str(e)}), 500


@bp.route('/api/repair/path-moves', methods=['GET'])
@admin_only
def repair_path_moves():
    """The journal's batches, newest first, and the move job's state."""
    from core.library.path_moves import list_batches
    db = _moves_db()
    if db is None:
        return jsonify({'error': 'Repair worker not initialized'}), 400
    return jsonify({'batches': list_batches(db), 'job': _moves_public()}), 200


@bp.route('/api/repair/path-moves/status', methods=['GET'])
@admin_only
def repair_path_moves_status():
    return jsonify(_moves_public()), 200


@bp.route('/api/repair/path-moves/<batch_id>/undo', methods=['POST'])
@admin_only
def repair_path_moves_undo(batch_id):
    from core.library.path_moves import list_batches, undo_batch
    db = _moves_db()
    if db is None:
        return jsonify({'error': 'Repair worker not initialized'}), 400
    if batch_id not in {b['batch_id'] for b in list_batches(db, limit=500)}:
        return jsonify({'success': False, 'error': 'No such batch'}), 404
    worker = _repair_worker()
    return _moves_start('undo', lambda progress, _stop, say: undo_batch(
        db, batch_id, config_manager=getattr(worker, '_config_manager', None),
        progress=progress, say=say))


@bp.route('/api/repair/path-moves/past', methods=['GET'])
@admin_only
def repair_path_moves_past():
    """Files older Path Mismatch fixes moved out of a library folder, from
    the fixed findings. Read only."""
    from core.library.path_moves import past_moves
    db = _moves_db()
    if db is None:
        return jsonify({'error': 'Repair worker not initialized'}), 400
    try:
        return jsonify(past_moves(db, getattr(_repair_worker(), '_config_manager', None))), 200
    except Exception as e:  # noqa: BLE001
        logger.error("Error reading past path moves: %s", e, exc_info=True)
        return jsonify({'error': str(e)}), 500


@bp.route('/api/repair/path-moves/past/restore', methods=['POST'])
@admin_only
def repair_path_moves_restore():
    """Move those back, each checked again. ``from_roots`` narrows it to
    files that came out of these folders."""
    from core.library.path_moves import restore_past_moves
    db = _moves_db()
    if db is None:
        return jsonify({'error': 'Repair worker not initialized'}), 400
    data = request.get_json(silent=True) or {}
    roots = data.get('from_roots')
    if roots is not None and (not isinstance(roots, list)
                              or not all(isinstance(r, str) and r for r in roots)):
        return jsonify({'success': False, 'error': 'from_roots must be a list of folders'}), 400
    worker = _repair_worker()
    return _moves_start('restore', lambda progress, stop, say: restore_past_moves(
        db, getattr(worker, '_config_manager', None), from_roots=roots,
        progress=progress, should_stop=stop, say=say))


@bp.route('/api/repair/findings/bulk', methods=['POST'])
@admin_only
def repair_findings_bulk():
    """Bulk resolve or dismiss findings"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        finding_ids = data.get('ids', [])
        action = data.get('action', 'dismiss')
        finding_type = data.get('finding_type')

        # Whole-group dismiss from the findings inbox. Scoped by TYPE rather
        # than by id, because the alternative is shipping thousands of ids to
        # the browser only to post them straight back.
        if not finding_ids and finding_type:
            if action != 'dismiss':
                return jsonify({'error': 'Only dismiss is supported for a type-scoped bulk'}), 400
            # the inbox's job / severity filters, so Dismiss all reaches only
            # the rows its row counted (review 5 W3-TT)
            count = _repair_worker().dismiss_findings_by_type(
                finding_type, job_id=data.get('job_id') or None,
                severity=data.get('severity') or None)
            return jsonify({'success': True, 'updated': count}), 200

        if not finding_ids:
            return jsonify({'error': 'No finding IDs provided'}), 400
        if not isinstance(finding_ids, list):
            return jsonify({'error': 'ids must be a list'}), 400

        # only ids the view they were picked in still lists: the library on
        # screen plus every filter (review 5 W3-TT)
        allowed = _repair_worker().ids_in_view(finding_ids, **_view_filters(data))
        refused = len({str(i) for i in finding_ids}) - len(allowed)
        count = _repair_worker().bulk_update_findings(allowed, action) if allowed else 0
        return jsonify({'success': True, 'updated': count, 'refused': max(0, refused)}), 200
    except Exception as e:
        logger.error(f"Error bulk updating findings: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/findings/clear', methods=['POST'])
@admin_only
def repair_findings_clear():
    """Clear (delete) findings, optionally filtered by job_id and/or status"""
    try:
        if _repair_worker() is None:
            return jsonify({'error': 'Repair worker not initialized'}), 400

        data = request.get_json(silent=True) or {}
        job_id = data.get('job_id')
        status = data.get('status')
        # severity / finding_type / q were missing here, so "clear findings
        # matching current filters" ignored three of the five filters the list
        # view offers and deleted the wider set (#1142).
        severity = data.get('severity')
        finding_type = data.get('finding_type')
        q = data.get('q')

        # a drilled-in album or artist card is a filter too (review 5 W3-TT-2)
        group = {}
        if data.get('group_by'):
            group = {'group_by': data.get('group_by'),
                     'group_artist': data.get('group_artist'),
                     'group_album': data.get('group_album')}
        count = _repair_worker().clear_findings(
            job_id=job_id, status=status, severity=severity,
            finding_type=finding_type, q=q, **group)
        return jsonify({'success': True, 'deleted': count}), 200
    except Exception as e:
        logger.error(f"Error clearing findings: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/history', methods=['GET'])
@requires("admin.tools")
def repair_history():
    """Get job run history"""
    try:
        if _repair_worker() is None:
            return jsonify({'runs': []}), 200

        job_id = request.args.get('job_id')
        limit = _safe_int(request.args.get('limit'), 50)
        runs = _repair_worker().get_history(job_id=job_id, limit=limit)
        return jsonify({'runs': runs}), 200
    except Exception as e:
        logger.error(f"Error getting repair history: {e}")
        return jsonify({'error': str(e)}), 500

@bp.route('/api/repair/progress', methods=['GET'])
@admin_only
def repair_job_progress():
    """Get current repair job progress states (for initial page load)"""
    try:
        if _repair_worker() is None:
            return jsonify({}), 200
        lock = getattr(_repair_worker(), '_progress_lock_ref', None)
        states = getattr(_repair_worker(), '_progress_states_ref', None)
        if lock is None or states is None:
            return jsonify({}), 200
        with lock:
            result = {}
            for jid, state in states.items():
                cp = dict(state)
                cp['log'] = list(state['log'])
                result[jid] = cp
        return jsonify(result), 200
    except Exception as e:
        logger.error(f"Error getting repair progress: {e}")
        return jsonify({'error': str(e)}), 500

