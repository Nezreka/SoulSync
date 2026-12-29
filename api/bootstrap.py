"""Unauthenticated capability-flagged bootstrap contract endpoint (Phase 8.1)."""

from __future__ import annotations

from typing import Any, Dict

from flask import Blueprint, jsonify, make_response

from core.api_contract import build_bootstrap_payload
from core.permissions import public

bp = Blueprint("bootstrap_contract", __name__)

_deps: Dict[str, Any] = {
    "config_manager": None,
    "version": "dev",
}


def configure(*, config_manager: Any = None, version: str = "dev") -> None:
    _deps["config_manager"] = config_manager
    _deps["version"] = str(version or "dev")


def create_blueprint() -> Blueprint:
    return bp


@bp.route("/api/health/bootstrap", methods=["GET"])
@public
def get_health_bootstrap():
    """Capability-flagged bootstrap contract for Web, Android, TV, Roku & Desktop."""
    cfg = _deps.get("config_manager")
    mcp_enabled = False
    if cfg is not None:
        try:
            mcp_enabled = bool(cfg.get("mcp.enabled", False))
        except Exception:
            mcp_enabled = False

    sides_state: Dict[str, bool] = {}
    try:
        from core import sides
        off = set(sides.off_sides())
        for side_name in ("music", "movies", "tv", "anime", "audiobooks", "podcasts", "games"):
            sides_state[side_name] = side_name not in off
    except Exception:
        sides_state = {}

    payload = build_bootstrap_payload(
        server_version=_deps.get("version", "dev"),
        sides_state=sides_state,
        mcp_enabled=mcp_enabled,
    )
    resp = make_response(jsonify(payload), 200)
    resp.headers["Cache-Control"] = "no-store"
    return resp
