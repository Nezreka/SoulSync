"""/api/database/bundle: everything in one file, and putting it back.

the download is prepared (every database snapshotted) and then streamed as
one zip. the upload comes in pieces, is checked, says what it would change,
and only then is staged for the next start (core/backup_bundle.py).

admin only, like every other database route. every write is a json POST or
a PUT, which a browser won't send from another site without asking first,
and the api answers that ask without cookies.
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request

from core import backup_bundle as bundle
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("backup.bundle")

bp = Blueprint("database_bundle", __name__)

SOULSYNC_VERSION = ""


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"database_bundle.configure: unknown dep {name!r}")
        g[name] = value


def create_blueprint():
    return bp


def _refused(e: bundle.BundleError):
    return jsonify({"success": False, "error": str(e), **e.extra}), e.status


def _json_body():
    """the body of a write, or None when it isn't json (a form posted from
    another site is never json)"""
    if not request.is_json:
        return None
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _needs_json():
    return jsonify({"success": False, "error": "Send this as JSON."}), 415


@bp.route("/api/database/bundle", methods=["GET"])
@admin_only
def bundle_status():
    """the download being prepared, the upload in progress, a staged restore,
    and what the last start put back"""
    return jsonify({"success": True, **bundle.status()})


@bp.route("/api/database/bundle/export", methods=["POST"])
@admin_only
def bundle_export_start():
    body = _json_body()
    if body is None:
        return _needs_json()
    try:
        job = bundle.start_export(bool(body.get("include_key")), SOULSYNC_VERSION or "")
    except bundle.BundleError as e:
        return _refused(e)
    return jsonify({"success": True, "export": job}), 202


@bp.route("/api/database/bundle/export", methods=["DELETE"])
@admin_only
def bundle_export_discard():
    try:
        return jsonify({"success": True, "discarded": bundle.discard_export()})
    except bundle.BundleError as e:
        return _refused(e)


@bp.route("/api/database/bundle/export/<job_id>/download", methods=["GET"])
@admin_only
def bundle_export_download(job_id):
    try:
        chunks = bundle.stream_export(job_id)
    except bundle.BundleError as e:
        return _refused(e)
    response = Response(chunks, mimetype="application/zip", direct_passthrough=True)
    response.headers["Content-Disposition"] = f'attachment; filename="{bundle.export_filename()}"'
    # a whole library, maybe with its key: never kept by a browser or a proxy
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Accel-Buffering"] = "no"
    return response


@bp.route("/api/database/bundle/upload", methods=["POST"])
@admin_only
def bundle_upload_start():
    body = _json_body()
    if body is None:
        return _needs_json()
    try:
        return jsonify({"success": True, "upload": bundle.start_upload(body.get("size"), body.get("filename"))})
    except bundle.BundleError as e:
        return _refused(e)


@bp.route("/api/database/bundle/upload/<upload_id>", methods=["PUT"])
@admin_only
def bundle_upload_chunk(upload_id):
    """one piece, raw, at ?offset=. the body is read straight to the file"""
    length = request.content_length
    if length is None:
        return jsonify({"success": False, "error": "A piece came without its length."}), 411
    try:
        out = bundle.write_chunk(upload_id, request.args.get("offset"), length, request.stream.read)
    except bundle.BundleError as e:
        return _refused(e)
    return jsonify({"success": True, "upload": out})


@bp.route("/api/database/bundle/upload/<upload_id>", methods=["DELETE"])
@admin_only
def bundle_upload_discard(upload_id):
    try:
        return jsonify({"success": True, "discarded": bundle.discard_upload(upload_id)})
    except bundle.BundleError as e:
        return _refused(e)


@bp.route("/api/database/bundle/upload/<upload_id>/check", methods=["POST"])
@admin_only
def bundle_upload_check(upload_id):
    if _json_body() is None:
        return _needs_json()
    try:
        return jsonify({"success": True, "upload": bundle.start_check(upload_id, SOULSYNC_VERSION or "")}), 202
    except bundle.BundleError as e:
        return _refused(e)


@bp.route("/api/database/bundle/upload/<upload_id>/apply", methods=["POST"])
@admin_only
def bundle_upload_apply(upload_id):
    """put it back. {"confirm": true}: the admin saw what changes"""
    body = _json_body()
    if body is None:
        return _needs_json()
    if body.get("confirm") is not True:
        return jsonify({"success": False, "error": "Confirm the restore first."}), 400
    try:
        result = bundle.apply(upload_id)
    except bundle.BundleError as e:
        return _refused(e)
    if result.get("single") == "music":
        return _hot_restore_music(result["backup"])
    if result.get("single") == "video":
        return _stage_video(result["backup"])
    return jsonify({"success": True, **result})


def _hot_restore_music(name: str):
    """a music database on its own takes the restore that already exists:
    checked, a copy of now kept, swapped in while running"""
    from api import database_admin
    answer = database_admin.restore_backup_endpoint(name)
    response, code = (answer if isinstance(answer, tuple) else (answer, 200))
    data = response.get_json(silent=True) or {}
    data.update(single="music", backup=name)
    return jsonify(data), code


def _stage_video(name: str):
    """a video database on its own is staged the way the video side does it"""
    from core.video.backup_restore import stage_restore
    res = stage_restore(name)
    if not res.get("ok"):
        return jsonify({"success": False, "single": "video", "backup": name, "error": res.get("error")}), 400
    return jsonify({"success": True, "single": "video", "backup": name, "staged": True, "restart_needed": True})


@bp.route("/api/database/bundle/staged", methods=["DELETE"])
@admin_only
def bundle_staged_cancel():
    if not bundle.cancel_staged():
        return jsonify({"success": False, "error": "No restore is staged."}), 404
    return jsonify({"success": True})
