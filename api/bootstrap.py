"""what this server can do, for the apps (#3142).

GET /api/health/bootstrap -> core/api_contract.py. for a paired device and
anybody signed in: an app asks once it's paired. strangers get nothing, the
version of a server isn't theirs to know.
"""

from __future__ import annotations

from flask import Blueprint, current_app, jsonify

from core.api_contract import build_bootstrap_payload
from core.connect.device_access import device_playback
from core.permissions import signed_in

bp = Blueprint("bootstrap_contract", __name__)

_version = "dev"


def configure(*, version: str = "dev") -> None:
    global _version
    _version = str(version or "dev")


def create_blueprint() -> Blueprint:
    return bp


@bp.route("/api/health/bootstrap", methods=["GET"])
@signed_in
@device_playback
def get_health_bootstrap():
    from core import sides
    off = set(sides.off_sides())
    resp = jsonify(build_bootstrap_payload(
        (rule.rule for rule in current_app.url_map.iter_rules()),
        server_version=_version,
        sides={side: side not in off for side in sides.SIDES},
    ))
    resp.headers["Cache-Control"] = "no-store"
    return resp
