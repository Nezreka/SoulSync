"""REST API for segmented HLS VOD transcoding & quality switching (Transcoding Phase 2 & 3)."""

from __future__ import annotations

import os
from typing import Optional

from flask import Blueprint, jsonify, request, send_from_directory

from core.permissions import requires_any
from core.player import hls_vod

bp = Blueprint("hls_vod_api", __name__)
VIEWER_SECTIONS = ("movies.access", "tv.access")


def _video_file_path(kind: str, item_id: int) -> Optional[str]:
    from api.video import get_video_db
    vdb = get_video_db()
    with vdb._get_connection() as conn:
        if kind == "movie":
            row = conn.execute("SELECT file_path FROM movies WHERE id = ?", (int(item_id),)).fetchone()
        elif kind == "episode":
            row = conn.execute("SELECT file_path FROM episodes WHERE id = ?", (int(item_id),)).fetchone()
        else:
            return None
    return str(row["file_path"]) if row and row["file_path"] else None


@bp.route("/api/player/hls/capabilities", methods=["GET"])
@requires_any(*VIEWER_SECTIONS)
def hls_capabilities():
    mgr = hls_vod.get_hls_manager()
    return jsonify({
        "success": True,
        "qualities": [
            {"id": k, "label": v["label"], "max_height": v["max_height"]}
            for k, v in hls_vod.QUALITY_LADDER.items()
        ],
        "active_sessions": mgr.active_count(),
        "hdr_tonemap": True,
    })


@bp.route("/api/player/hls/start", methods=["POST"])
@requires_any(*VIEWER_SECTIONS)
def hls_start():
    body = request.get_json(silent=True) or {}
    kind = str(body.get("kind") or "").strip().lower()
    try:
        item_id = int(body.get("id") or 0)
    except (TypeError, ValueError):
        item_id = 0
    vpath = _video_file_path(kind, item_id) if item_id else None
    if not vpath or not os.path.isfile(vpath):
        return jsonify({"success": False, "error": "Video file not found."}), 404

    probe = body.get("probe") if isinstance(body.get("probe"), dict) else {}
    plan = hls_vod.negotiate_profile(
        probe,
        quality=str(body.get("quality") or "original"),
        client_video_codecs=body.get("video_codecs"),
        client_audio_codecs=body.get("audio_codecs"),
        hdr_supported=bool(body.get("hdr_supported", False)),
        audio_index=int(body.get("audio", 0) or 0),
        burn_sub=body.get("burn_sub"),
    )
    try:
        sess = hls_vod.get_hls_manager().start(
            vpath,
            plan,
            start_s=float(body.get("start_s", 0.0) or 0.0),
            replace_session_id=body.get("replace_session_id"),
        )
    except RuntimeError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    return jsonify({"success": True, "session": sess})


@bp.route("/api/player/hls/<session_id>/<path:filename>", methods=["GET"])
@requires_any(*VIEWER_SECTIONS)
def hls_serve_file(session_id: str, filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        return jsonify({"success": False, "error": "Invalid segment name."}), 400
    work_dir = hls_vod.get_hls_manager().touch(session_id)
    if not work_dir or not os.path.isdir(work_dir):
        return jsonify({"success": False, "error": "Session not found."}), 404
    target = os.path.join(work_dir, filename)
    if not os.path.isfile(target):
        return jsonify({"success": False, "error": "Segment not ready yet."}), 404
    resp = send_from_directory(work_dir, filename)
    if filename.endswith(".m3u8"):
        resp.headers["Content-Type"] = "application/vnd.apple.mpegurl"
        resp.headers["Cache-Control"] = "no-store"
    else:
        resp.headers["Cache-Control"] = "private, max-age=60"
    return resp


@bp.route("/api/player/hls/<session_id>", methods=["DELETE"])
@requires_any(*VIEWER_SECTIONS)
def hls_stop(session_id: str):
    hls_vod.get_hls_manager().stop(session_id)
    return jsonify({"success": True})
