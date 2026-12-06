"""coming from lidarr (/api/lidarr-import/*): bring a lidarr setup in.

admin only. reads lidarr's api (never changes lidarr): see core/lidarr_import.py.
the lidarr address and key are the download source's (Settings > Downloads >
Lidarr) unless the request names another, which is used for that call only
and never stored.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.lidarr_import import LidarrImportError, import_artists, plan_folders, preview, reader_from_config
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("lidarr_import_api")

bp = Blueprint("lidarr_import", __name__)


def create_blueprint():
    return bp


def _config():
    from core.settings import config_manager
    return config_manager


def _reader(body):
    return reader_from_config(_config(), (body or {}).get("url"), (body or {}).get("api_key"))


@bp.route("/api/lidarr-import/preview", methods=["POST"])
@admin_only
def lidarr_import_preview():
    """{url?, api_key?}: lidarr's root folders, artists and missing albums, and
    what soulsync can see of them"""
    try:
        return jsonify({"success": True, **preview(_reader(request.get_json(silent=True)), _config())})
    except LidarrImportError as e:
        return jsonify({"success": False, "error": str(e)}), 400


@bp.route("/api/lidarr-import/apply", methods=["POST"])
@admin_only
def lidarr_import_apply():
    """{folders: [{path, read_only}], artists: none|monitored|all, url?, api_key?}"""
    body = request.get_json(silent=True) or {}
    folders = body.get("folders") if isinstance(body.get("folders"), list) else []
    which = body.get("artists", "monitored")
    if which not in ("none", "monitored", "all"):
        return jsonify({"success": False, "error": "artists is none, monitored or all"}), 400
    cfg = _config()
    out = {"success": True}
    try:
        reader = _reader(body) if which != "none" else None
    except LidarrImportError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    plan = plan_folders(folders, cfg)
    if plan["added"]:
        with cfg.batch():
            cfg.set("library.music_paths", plan["music_paths"])
            cfg.set("library.read_only_paths", plan["read_only_paths"])
        try:
            from core.library_rules import request_media_scan
            out["scan"] = request_media_scan(f"{len(plan['added'])} folder(s) added from Lidarr")
        except Exception as e:  # noqa: BLE001 - the folders are saved; a scan can be run by hand
            logger.debug("scan after lidarr import failed: %s", e)
            out["scan"] = False
    out["folders"] = {"added": plan["added"], "refused": plan["refused"]}
    if reader is not None:
        from database.music_database import get_database
        try:
            out["artists"] = import_artists(reader, get_database(), profile_id=get_current_profile_id() or 1,
                                            monitored_only=which == "monitored")
        except LidarrImportError as e:
            out["artists"] = {"error": str(e)}
    return jsonify(out)
