"""A music library folder taken out on purpose (#2827, core.library2.removed_root).

Settings asks about a folder the moment it's removed, Tools lists the ones
removed before that. Both preview first and reconcile only after a confirm.
One job at a time, in a background thread, polled through /status. The
reconcile checks every file again itself: the preview only says what to
expect.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Dict, Optional

from flask import Blueprint, jsonify, request

from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("removed_root")

get_database: Optional[Callable[[], Any]] = None

_lock = threading.Lock()
_state: Dict[str, Any] = {
    "status": "idle",        # idle | running | done | error
    "action": None,          # preview | reconcile
    "root": None,
    "checked": 0,
    "total": 0,
    "result": None,
    "error": None,
    "started_at": None,
    "finished_at": None,
    "stop": False,
}


def configure(*, get_database_: Callable[[], Any]) -> None:
    global get_database
    get_database = get_database_


def _public_state() -> Dict[str, Any]:
    with _lock:
        return {k: v for k, v in _state.items() if k != "stop"}


def _root_from_request():
    body = request.get_json(silent=True) or {}
    root = body.get("root")
    if not isinstance(root, str) or not root.strip():
        return None, (jsonify({"success": False, "error": "Which folder?"}), 400)
    from core.library2.removed_root import StillConfigured, check_root
    try:
        return check_root(root), None
    except StillConfigured as exc:
        return None, (jsonify({"success": False, "error": str(exc), "configured": True}), 409)
    except ValueError as exc:
        return None, (jsonify({"success": False, "error": str(exc)}), 400)


def _start(action: str, root: str, work):
    with _lock:
        if _state["status"] == "running":
            return jsonify({"success": False,
                            "error": "A removed folder check is already running"}), 409
        _state.update({"status": "running", "action": action, "root": root, "checked": 0,
                       "total": 0, "result": None, "error": None, "started_at": time.time(),
                       "finished_at": None, "stop": False})

    def progress(done: int, total: int) -> None:
        with _lock:
            _state["checked"], _state["total"] = int(done), int(total)

    def should_stop() -> bool:
        with _lock:
            return bool(_state["stop"])

    def run() -> None:
        try:
            result = work(progress, should_stop)
            with _lock:
                _state["result"] = result
                _state["status"] = "done"
        except Exception as exc:  # noqa: BLE001 - shown where it was asked
            logger.error("removed folder %s failed: %s", action, exc, exc_info=True)
            with _lock:
                _state["status"] = "error"
                _state["error"] = str(exc)
        finally:
            with _lock:
                _state["finished_at"] = time.time()

    threading.Thread(target=run, daemon=True, name=f"RemovedFolder-{action}").start()
    return jsonify({"success": True, "action": action, "root": root})


def create_blueprint() -> Blueprint:
    bp = Blueprint("removed_root", __name__)

    @bp.route("/api/library/removed-folders", methods=["GET"])
    @admin_only
    def removed_folders_list():
        from core.library2.removed_root import removed_folders
        return jsonify({"success": True, "folders": removed_folders(get_database())})

    @bp.route("/api/library/removed-folders/count", methods=["GET"])
    @admin_only
    def removed_folders_count():
        from core.library2.removed_root import count_under
        return jsonify({"success": True,
                        **count_under(get_database(), request.args.get("root", ""))})

    @bp.route("/api/library/removed-folders/status", methods=["GET"])
    @admin_only
    def removed_folders_status():
        return jsonify(_public_state())

    @bp.route("/api/library/removed-folders/preview", methods=["POST"])
    @admin_only
    def removed_folders_preview():
        from core.library2.removed_root import preview
        root, error = _root_from_request()
        if error:
            return error
        database = get_database()
        return _start("preview", root, lambda progress, _stop: preview(
            database, root, progress=progress))

    @bp.route("/api/library/removed-folders/reconcile", methods=["POST"])
    @admin_only
    def removed_folders_reconcile():
        from core.library2.removed_root import reconcile
        root, error = _root_from_request()
        if error:
            return error
        database = get_database()
        return _start("reconcile", root, lambda progress, stop: reconcile(
            database, root, progress=progress, should_stop=stop))

    @bp.route("/api/library/removed-folders/stop", methods=["POST"])
    @admin_only
    def removed_folders_stop():
        with _lock:
            if _state["status"] != "running":
                return jsonify({"success": False, "error": "Nothing is running"}), 409
            _state["stop"] = True
        return jsonify({"success": True})

    return bp
