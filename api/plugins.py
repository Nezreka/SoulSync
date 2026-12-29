"""User Plugin SDK HTTP API blueprint (Phase 5.1 & 5.2)."""

from __future__ import annotations

import base64
import os
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from flask import Blueprint, jsonify, request

from core.mcp import plugin_dev
from core.permissions import requires
from core.plugins import installer, slots, store
from core.plugins.host import BrokenPluginError, PluginError, SafeModeError, get_plugin_host, is_safe_mode
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.plugins")

bp = Blueprint("plugins", __name__)

_deps: Dict[str, Any] = {
    "get_database": None,
    "config_manager": None,
    "plugins_root": None,
}


def configure(
    *,
    get_database: Callable[[], Any],
    config_manager: Any = None,
    plugins_root: Optional[str | Path] = None,
) -> None:
    _deps["get_database"] = get_database
    _deps["config_manager"] = config_manager
    _deps["plugins_root"] = Path(plugins_root) if plugins_root else None


def create_blueprint() -> Blueprint:
    return bp


def _db() -> Any:
    getter = _deps.get("get_database")
    if getter is None:
        from database.music_database import get_database
        return get_database()
    return getter()


def get_plugins_root() -> Path:
    configured = _deps.get("plugins_root")
    if configured is not None:
        return configured
    data_dir = os.environ.get("SOULSYNC_DATA_DIR") or "data"
    return Path(data_dir) / "plugins"


@bp.route("/api/plugins", methods=["GET"])
@admin_only
def list_installed_plugins():
    return jsonify({
        "safe_mode": is_safe_mode(),
        "plugins": store.list_plugins(_db()),
    })


def _archive_bytes_from_body(body: Dict[str, Any]) -> bytes:
    raw_b64 = body.get("archive_base64")
    if isinstance(raw_b64, str) and raw_b64:
        return base64.b64decode(raw_b64)
    github_url = body.get("github_url")
    if isinstance(github_url, str) and github_url.strip():
        return installer.fetch_github_zipball(github_url.strip(), ref=str(body.get("ref") or "HEAD"))
    raise ValueError("archive_base64 or github_url is required")


@bp.route("/api/plugins/inspect", methods=["POST"])
@admin_only
def inspect_plugin_archive():
    """Step 1 of 2-step install: validate archive safety & show capability diff."""
    body = request.get_json(silent=True) or {}
    try:
        zip_bytes = _archive_bytes_from_body(body)
        report = installer.inspect_archive(zip_bytes, db=_db())
        return jsonify({"success": True, **report})
    except (ValueError, installer.InstallError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400


@bp.route("/api/plugins/install", methods=["POST"])
@admin_only
def install_plugin_archive():
    """Step 2 of 2-step install: atomic folder swap and registration."""
    body = request.get_json(silent=True) or {}
    try:
        zip_bytes = _archive_bytes_from_body(body)
        result = installer.install_from_archive(
            _db(),
            get_plugins_root(),
            zip_bytes,
            source_url=body.get("source_url") or body.get("github_url"),
            enable=bool(body.get("enable", False)),
        )
        return jsonify({"success": True, **result}), 201
    except (ValueError, installer.InstallError) as exc:
        return jsonify({"success": False, "error": str(exc)}), 400


@bp.route("/api/plugins/<plugin_id>/check-update", methods=["POST"])
@admin_only
def check_plugin_update(plugin_id: str):
    """Check a GitHub-installed plugin for a newer version and capability diff."""
    try:
        result = installer.check_for_update(_db(), plugin_id)
        return jsonify({"success": True, **result})
    except installer.InstallError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400


@bp.route("/api/plugins/<plugin_id>/enabled", methods=["POST"])
@admin_only
def set_plugin_enabled(plugin_id: str):
    body = request.get_json(silent=True) or {}
    enabled = bool(body.get("enabled", False))
    rec = store.set_plugin_enabled(_db(), plugin_id, enabled)
    if rec is None:
        return jsonify({"error": "Plugin not found"}), 404
    if not enabled:
        get_plugin_host().stop_plugin(plugin_id)
    return jsonify({"success": True, "plugin": rec})


@bp.route("/api/plugins/<plugin_id>/settings", methods=["GET", "PUT"])
@admin_only
def plugin_admin_settings(plugin_id: str):
    db = _db()
    if request.method == "GET":
        return jsonify({"plugin_id": plugin_id, "settings": store.load_admin_settings(db, plugin_id)})
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("settings"), dict):
        return jsonify({"error": "settings object is required"}), 400
    store.save_admin_settings(db, plugin_id, body["settings"])
    return jsonify({"success": True})


@bp.route("/api/plugins/<plugin_id>/user-settings", methods=["GET", "PUT"])
@requires("music.access")
def plugin_profile_user_settings(plugin_id: str):
    db = _db()
    pid = str(get_current_profile_id() or "default")
    if request.method == "GET":
        return jsonify({"plugin_id": plugin_id, "settings": store.load_user_settings(db, plugin_id, pid)})
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("settings"), dict):
        return jsonify({"error": "settings object is required"}), 400
    store.save_user_settings(db, plugin_id, pid, body["settings"])
    return jsonify({"success": True})


@bp.route("/api/plugins/slots/<slot>", methods=["GET"])
@requires("music.access")
def get_plugin_slot_sections(slot: str):
    """Collect declarative UI sections from enabled plugins for a native UI slot."""
    pid = str(get_current_profile_id() or "default")
    sections = slots.collect_ui_slot(_db(), slot, profile_id=pid)
    return jsonify({"slot": slot, "safe_mode": is_safe_mode(), "sections": sections})


@bp.route("/api/plugins/<plugin_id>/action", methods=["POST"])
@requires("music.access")
def post_plugin_action(plugin_id: str):
    body = request.get_json(silent=True) or {}
    action_name = str(body.get("action") or "").strip()
    if not action_name:
        return jsonify({"error": "action is required"}), 400
    pid = str(get_current_profile_id() or "default")
    try:
        result = slots.invoke_plugin_action(
            _db(), plugin_id, action_name, body.get("payload"), profile_id=pid
        )
        return jsonify({"success": True, "result": result})
    except SafeModeError as exc:
        return jsonify({"success": False, "error": str(exc)}), 503
    except PluginError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    except BrokenPluginError as exc:
        return jsonify({"success": False, "error": str(exc)}), 502


@bp.route("/api/plugins/dev-key", methods=["POST", "DELETE"])
@admin_only
def manage_plugin_dev_key():
    """Mint (24h TTL) or revoke opt-in Plugin Developer Keys for Dual MCP mode."""
    db = _db()
    if request.method == "DELETE":
        revoked = plugin_dev.revoke_all_dev_keys(db)
        return jsonify({"success": True, "revoked": revoked})
    created = plugin_dev.mint_dev_key(db, created_by=str(get_current_profile_id() or "admin"))
    return jsonify({"success": True, **created}), 201
