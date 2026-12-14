"""The server comparison (core/library/server_reconcile.py, #2722 #2723).

Admin only: it lists files and paths, reads the whole server, and links.

  GET  /api/library/reconcile                 the latest comparison, its history, the census
  POST /api/library/reconcile/compare         compare both sides now
  POST /api/library/reconcile/census          read every track the server has (background)
  GET  /api/library/reconcile/unlinked        SoulSync tracks with no link to the server
  GET  /api/library/reconcile/server-only     the server's tracks SoulSync has no link to
  POST /api/library/reconcile/propose         what each chosen track is on the server
  POST /api/library/reconcile/link            link the confident ones
"""

from __future__ import annotations

from typing import Any, Callable, Optional

from flask import Blueprint, jsonify, request

from core.library import server_reconcile as SR
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("api.library_reconcile")

bp = Blueprint("library_reconcile", __name__)

_state: dict = {"get_database": None, "engine": None}


def configure(*, get_database: Callable[[], Any],
              media_server_engine_getter: Optional[Callable[[], Any]] = None) -> None:
    _state.update(get_database=get_database, engine=media_server_engine_getter)


def create_blueprint():
    return bp


def _db():
    return _state["get_database"]()


def _server():
    getter = _state.get("engine")
    engine = getter() if getter else None
    if engine is None:
        return "", None
    try:
        return str(engine.active_server or "").lower(), engine.active_client()
    except Exception as exc:  # noqa: BLE001
        logger.debug("active media server unavailable: %s", exc)
        return "", None


def _int(name: str, default: int, top: int) -> int:
    try:
        return max(0, min(top, int(request.args.get(name, default))))
    except (TypeError, ValueError):
        return default


@bp.route("/api/library/reconcile", methods=["GET"])
@admin_only
def reconcile_overview():
    server, _client = _server()
    db = _db()
    snaps = SR.history(db, server)
    latest = next((s for s in snaps if s.get("server_side")), None)
    return jsonify({"success": True, "server": server, "latest": latest, "history": snaps[:20],
                    "notes": SR.NOTES, **SR.census_status(db, server)})


@bp.route("/api/library/reconcile/compare", methods=["POST"])
@admin_only
def reconcile_compare():
    server, client = _server()
    if not server:
        return jsonify({"success": False, "error": "No media server is selected."}), 400
    return jsonify({"success": True, "snapshot": SR.compare(_db(), server, client)})


@bp.route("/api/library/reconcile/census", methods=["POST"])
@admin_only
def reconcile_census():
    server, client = _server()
    if not server or client is None:
        return jsonify({"success": False, "error": "No media server is connected."}), 400
    return jsonify({"success": True, **SR.start_census(_db(), server, client)})


@bp.route("/api/library/reconcile/census", methods=["GET"])
@admin_only
def reconcile_census_status():
    server, _client = _server()
    return jsonify({"success": True, **SR.census_status(_db(), server)})


@bp.route("/api/library/reconcile/unlinked", methods=["GET"])
@admin_only
def reconcile_unlinked():
    server, _client = _server()
    if not server:
        return jsonify({"success": False, "error": "No media server is selected."}), 400
    return jsonify({"success": True, "server": server, **SR.unlinked(
        _db(), server, offset=_int("offset", 0, 10 ** 7), limit=_int("limit", 100, 500),
        folder=str(request.args.get("folder") or ""), query=str(request.args.get("q") or "").strip())})


@bp.route("/api/library/reconcile/server-only", methods=["GET"])
@admin_only
def reconcile_server_only():
    server, _client = _server()
    if not server:
        return jsonify({"success": False, "error": "No media server is selected."}), 400
    return jsonify({"success": True, "server": server, **SR.server_only(
        _db(), server, offset=_int("offset", 0, 10 ** 7), limit=_int("limit", 100, 500),
        query=str(request.args.get("q") or "").strip())})


def _ids(body) -> list:
    raw = body.get("track_ids")
    if not isinstance(raw, list):
        return []
    out = []
    for v in raw[:500]:
        try:
            out.append(int(v))
        except (TypeError, ValueError):
            continue
    return out


@bp.route("/api/library/reconcile/propose", methods=["POST"])
@admin_only
def reconcile_propose():
    server, _client = _server()
    if not server:
        return jsonify({"success": False, "error": "No media server is selected."}), 400
    body = request.get_json(silent=True) or {}
    res = SR.propose(_db(), server, _ids(body))
    if res.get("error"):
        return jsonify({"success": False, **res}), 409
    return jsonify({"success": True, **res})


@bp.route("/api/library/reconcile/link", methods=["POST"])
@admin_only
def reconcile_link():
    server, _client = _server()
    if not server:
        return jsonify({"success": False, "error": "No media server is selected."}), 400
    body = request.get_json(silent=True) or {}
    pairs = body.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        return jsonify({"success": False, "error": "pairs must be a list of {track_id, server_id}"}), 400
    return jsonify({"success": True, **SR.link(_db(), server, [p for p in pairs[:500] if isinstance(p, dict)])})
