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
from utils.logging_config import get_logger

logger = get_logger("api.bootstrap")

bp = Blueprint("bootstrap_contract", __name__)

_version = "dev"


def configure(*, version: str = "dev") -> None:
    global _version
    _version = str(version or "dev")


def create_blueprint() -> Blueprint:
    return bp


def _public_key() -> str:
    """the key the server signs with. an app that knows it can tell this very
    server at another address (``/api/devices/whoami``) from one that only says so"""
    try:
        from core.connect.server_key import server_identity
        from core.settings import config_manager
        from database.music_database import get_database
        return server_identity(get_database(), config_manager).public_key
    except Exception as exc:  # noqa: BLE001 - the app asks again another time
        logger.warning("the server's key can't be read: %s", exc)
        return ""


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
        key=_public_key(),
    ))
    resp.headers["Cache-Control"] = "no-store"
    return resp
