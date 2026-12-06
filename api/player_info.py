"""the info sheet: what an item is and what file it is
(core/player/item_info.py, scrap/ITEM_INFO_CONTRACT.md).

    GET /api/player/info/<item_type>/<item_id>    {title, subtitle, artwork, sections}

the player session or a paired device, as the profile asking: what it may
play is what it may ask about. the full path and the server a file is on
are for admins only.
"""

from __future__ import annotations

from flask import Blueprint, jsonify

from core.connect.device_access import device_playback
from core.permissions import requires_any
from utils.logging_config import get_logger

logger = get_logger("player.info")

bp = Blueprint("player_info", __name__)

SECTIONS = ("music.access", "movies.access", "tv.access", "anime.access", "books.access", "podcasts.access")


def create_blueprint():
    return bp


# a podcast key is often a url: its "//" must reach the route as it is
@bp.route("/api/player/info/<item_type>/<path:item_id>", methods=["GET"], merge_slashes=False)
@requires_any(*SECTIONS)
@device_playback
def item_info(item_type, item_id):
    from api.player import _is_player_admin
    from core.player import item_info as I
    from core.player.playable import Refused
    try:
        out = I.describe(item_type, item_id, admin=_is_player_admin())
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    except Exception:  # noqa: BLE001
        logger.exception("info for %s %s failed", item_type, item_id)
        return jsonify({"success": False, "error": "failed", "message": "Couldn't read this item's info."}), 500
    return jsonify({"success": True, **out})


@bp.route("/api/player/episode/<int:episode_id>/context", methods=["GET"])
@requires_any("tv.access", "anime.access")
@device_playback
def episode_context(episode_id):
    """where an episode sits: its show, season and number. the player's panel
    under the picture shows the rest of the season; not every way into an
    episode knew its show"""
    from core.player import item_info as I
    from core.player.playable import Refused
    try:
        out = I.episode_context(episode_id)
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    return jsonify({"success": True, **out})


@bp.route("/api/player/versions/<kind>/<int:item_id>", methods=["GET"])
@requires_any("movies.access", "tv.access", "anime.access")
@device_playback
def title_versions(kind, item_id):
    """every copy of a movie or episode this profile may play, best first:
    the "Play version" list (core/player/versions.py)"""
    from core.player.playable import Refused, resolve
    if kind not in ("movie", "episode"):
        return jsonify({"success": False, "error": "bad_kind", "message": "Movies and episodes only."}), 400
    try:
        resolve(kind, str(item_id))   # the profile may play it at all (rating, sections)
    except Refused as e:
        return jsonify({"success": False, "error": e.code, "message": e.message}), e.status
    return jsonify({"success": True, "versions": visible_versions(kind, item_id)})


def visible_versions(kind: str, item_id: int):
    """every copy of a movie or episode this profile may play, best first
    (the Play version list, and what auto quality picks from)"""
    from api.player import _library_of, player_db
    from api.video.kids import hidden_libraries, video_cap
    from core.player import item_info as I
    from core.player import libraries as L
    from core.player import versions as V
    from core.profile_context import get_current_profile_id
    vdb = I._video_db()
    try:
        names = {lib["id"]: lib["name"] for lib in L.libraries(player_db())}
        hidden = set(hidden_libraries(video_cap()) or ()) | set(L.hidden_for(player_db(), get_current_profile_id()))
    except Exception:  # noqa: BLE001 - the list still comes back, without library names
        logger.debug("versions: libraries unreadable", exc_info=True)
        names, hidden = {}, set()
    conn = vdb._get_connection()
    try:
        return V.versions(conn, kind, item_id, library_of=_library_of(vdb), library_names=names, hidden=hidden)
    finally:
        conn.close()
