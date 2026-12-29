"""copying the music behind another soulsync's link here (core/player/link_import.py).

* POST /api/link-imports/preview with {url}: what the link is, and if its files
  may be copied. never uses it up
* POST /api/link-imports with {url}: open it and copy what isn't here
* GET /api/link-imports: this profile's copies, the newest first
* POST /api/link-imports/<id>/stop

for whoever may bring in music (music.import), and signed in: a paired device's
token doesn't get to send this server somewhere.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.permissions import requires
from core.player import follow_origin as O
from core.player import link_import as L
from core.player.playlist_follows import may_ask_home
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.link_import")

bp = Blueprint("link_import", __name__)

get_database = None
config_manager = None


def configure(*, get_database, config_manager):
    globals().update(get_database=get_database, config_manager=config_manager)


def create_blueprint():
    return bp


def _no(status, words, why):
    return jsonify({"success": False, "error": why, "message": words}), status


def _not_read(e: O.NotRead):
    if e.why == O.GONE:
        return _no(404, "This link has ended, or somebody has opened it already. Ask for a new one.", e.why)
    return _no(502, "Couldn't reach that server. Check the link, and that the server is up.", O.UNREACHABLE)


def _link():
    """(server, token, may it be one at home)"""
    body = request.get_json(silent=True)
    origin, token = O.parse_link(body.get("url") if isinstance(body, dict) else None)
    return origin, token, may_ask_home(get_database(), get_current_profile_id())


_NO_LINK = "That isn't a share link. Paste the whole link, with the server's address in it."


@bp.route("/api/link-imports/preview", methods=["POST"])
@requires(L.PERMISSION)
def preview():
    origin, token, home = _link()
    if not origin or not token:
        return _no(400, _NO_LINK, "bad_link")
    try:
        card = O.read_card(origin, token, home=home)
    except O.NotRead as e:
        return _not_read(e)
    return jsonify({"success": True, "preview": {**card, "origin": origin}})


@bp.route("/api/link-imports", methods=["POST"])
@requires(L.PERMISSION)
def start():
    origin, token, home = _link()
    if not origin or not token:
        return _no(400, _NO_LINK, "bad_link")
    try:
        row = L.begin(get_database(), int(get_current_profile_id()), origin, token, home=home)
    except O.NotRead as e:
        return _not_read(e)
    except L.CantCopy as e:
        return _no(409, str(e), "no_files")
    except RuntimeError:
        logger.exception("an opened link's key couldn't be encrypted")
        return _no(500, "This server couldn't keep the link safe, so nothing was copied.", "failed")
    return jsonify({"success": True, "copy": L.view(row), "auto": _files_itself()}), 201


def _files_itself() -> bool:
    """does what lands in the import folder get filed without anyone asking"""
    return bool(config_manager.get("auto_import.enabled", False))


@bp.route("/api/link-imports", methods=["GET"])
@requires(L.PERMISSION)
def copies():
    return jsonify({"success": True, "copies": L.listed(get_database(), int(get_current_profile_id())),
                    "auto": _files_itself()})


@bp.route("/api/link-imports/<int:ident>/stop", methods=["POST"])
@requires(L.PERMISSION)
def stop(ident):
    row = L.get(get_database(), ident)
    if row is None or int(row["profile_id"]) != int(get_current_profile_id()):
        return _no(404, "There's no such copy.", "not_found")
    L.stop(get_database(), ident)
    return jsonify({"success": True})
