"""REST API for AI Subtitles Phase 2 (Auto-Sync) & Phase 3 (Translation)."""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import requires_any
from core.profile_context import admin_only
from core.sides import lazy_module

# the video side's, loaded on the first call (#2783)
autosync = lazy_module("core.video.subtitles.autosync")
sync_preview = lazy_module("core.video.subtitles.sync_preview")
translate = lazy_module("core.video.subtitles.translate")

bp = Blueprint("subtitle_tools_api", __name__)
VIEWER_SECTIONS = ("movies.access", "tv.access", "anime.access")


@bp.route("/api/video/subtitles/capabilities", methods=["GET"])
@device_playback
@requires_any(*VIEWER_SECTIONS)
def subtitle_capabilities():
    return jsonify({
        "success": True,
        "ffsubsync": autosync.ffsubsync_available(),
        "translators": translate.available_translators(),
    })


def _require_srt_path(raw: str) -> str:
    path = str(raw or "").strip()
    if not path or not path.lower().endswith(".srt"):
        raise ValueError("srt_path must point to a .srt file.")
    return path


@bp.route("/api/video/subtitles/sync/preview", methods=["POST"])
@admin_only
def subtitle_sync_preview():
    body = request.get_json(silent=True) or {}
    video_path = str(body.get("video_path") or "").strip() or None
    offset_ms = body.get("offset_ms")
    try:
        srt_path = _require_srt_path(body.get("srt_path", ""))
        res = sync_preview.preview_sync(
            srt_path,
            video_path=video_path,
            offset_ms=int(offset_ms) if offset_ms is not None else None,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, **res})


@bp.route("/api/video/subtitles/sync/apply", methods=["POST"])
@admin_only
def subtitle_sync_apply():
    body = request.get_json(silent=True) or {}
    synced_srt = body.get("synced_srt")
    offset_ms = body.get("offset_ms")
    try:
        srt_path = _require_srt_path(body.get("srt_path", ""))
        res = sync_preview.apply_sync(
            srt_path,
            synced_srt=str(synced_srt) if synced_srt is not None else None,
            offset_ms=int(offset_ms) if offset_ms is not None else None,
        )
    except (FileNotFoundError, ValueError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, **res})


@bp.route("/api/video/subtitles/translate", methods=["POST"])
@admin_only
def subtitle_translate():
    body = request.get_json(silent=True) or {}
    source_lang = str(body.get("source_lang") or "en").strip()
    target_lang = str(body.get("target_lang") or "").strip()
    if not target_lang:
        return jsonify({"success": False, "error": "target_lang is required."}), 400
    try:
        srt_path = _require_srt_path(body.get("srt_path", ""))
        out_path = translate.translate_subtitle_file(
            srt_path, source_lang=source_lang, target_lang=target_lang
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, "path": out_path, "target_lang": target_lang})
