"""discord status (/api/player/discord*): what you're playing, on your Discord
profile. see core/playback/discord_status.py.
"""

from __future__ import annotations

from flask import Blueprint, Response, g, jsonify, request

from core.permissions import public, requires, self_only
from core.playback import discord_status as discord
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("discord_status")

bp = Blueprint("discord_status", __name__)


def create_blueprint():
    return bp


def _player_db():
    from database.player_database import get_player_database
    return get_player_database()


def _config():
    from core.settings import config_manager
    return config_manager


def _admin() -> bool:
    return bool(getattr(g, "is_admin", False))


def _me():
    """(profile id, None), or (None, the answer for somebody without one)"""
    from core.guest import is_guest
    from database.music_database import get_database
    pid = get_current_profile_id()
    if pid is None:
        return None, (jsonify({"success": False, "error": "signed_out"}), 401)
    if is_guest(pid, get_database()):
        return None, (jsonify({"success": False, "error": "guest",
                               "message": "The Guest profile can't show what it plays."}), 403)
    return int(pid), None


def _bad(message: str, status: int = 400):
    return jsonify({"success": False, "error": message, "message": message}), status


def _state(pid: int):
    return jsonify({"success": True, **discord.state(_player_db(), _config(), pid, is_admin=_admin())})


@bp.route("/api/player/discord", methods=["GET"])
@requires("music.access")
@self_only
def discord_get():
    """{on, ready, helper_connected}, and for an admin {here, here_found,
    here_problem, application_id, built_in}. ``ready``: there's an
    application ID to use"""
    pid, no = _me()
    return no or _state(pid)


@bp.route("/api/player/discord", methods=["PUT"])
@requires("music.access")
@self_only
def discord_put():
    """{on, here, new_link, application_id}. ``here`` (the server's own
    Discord) and ``application_id`` are an admin's"""
    pid, no = _me()
    if no:
        return no
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return _bad("Nothing to change.")
    if ("here" in body or "application_id" in body) and not _admin():
        return _bad("Only an admin can change that.", 403)
    for key in ("on", "here", "new_link"):
        if key in body and not isinstance(body[key], bool):
            return _bad(f"{key} must be true or false.")
    try:
        if "application_id" in body:
            discord.set_application_id(_config(), body["application_id"])
        if body.get("on") is False:
            discord.turn_off(_player_db(), pid)
        elif any(k in body for k in ("on", "here", "new_link")):
            if not discord.application_id(_config()):
                return _bad("Discord status needs an application ID first.", 409)
            discord.turn_on(_player_db(), pid, here=body.get("here"), new_link=body.get("new_link", False))
    except discord.DiscordError as e:
        return _bad(str(e))
    return _state(pid)


@bp.route("/api/player/discord/helper.py", methods=["GET"])
@requires("music.access")
@self_only
def discord_helper():
    """the file for the computer this profile's Discord is on, filled in.
    ``server``: the address the browser has this server at"""
    pid, no = _me()
    if no:
        return no
    row = discord.get(_player_db(), pid)
    app_id = discord.application_id(_config())
    if not row or not app_id:
        return _bad("Turn Discord status on first.", 409)
    try:
        text = discord.helper_file(request.args.get("server") or request.host_url, row["token"], app_id)
    except discord.DiscordError as e:
        return _bad(str(e))
    return Response(text, mimetype="text/x-python", headers={
        "Content-Disposition": 'attachment; filename="soulsync_discord.py"', "Cache-Control": "no-store"})


@bp.route("/api/player/discord/link", methods=["GET"])
@requires("music.access")
@self_only
def discord_own_link():
    """for the desktop app, which tells discord by itself: ``path`` is this
    profile's link and ``app`` the application ID. both empty when the status
    is off, or on the server's own discord already"""
    pid, no = _me()
    if no:
        return no
    row = discord.get(_player_db(), pid)
    app_id = discord.application_id(_config())
    on = bool(row and app_id and not row["here"])
    res = jsonify({"success": True, "path": discord.link_path(row["token"]) if on else "", "app": app_id if on else ""})
    res.headers["Cache-Control"] = "no-store"
    return res


@bp.route(discord.PREFIX + "<token>.json", methods=["GET"])
@public
def discord_link(token):
    """what the helper asks for: {song: {title, artist, album, cover,
    duration, position} or null}. no session here, the secret says whose"""
    from database.music_database import get_database
    row = discord.by_token(_player_db(), token)
    if not row:
        return jsonify({"error": "unknown link"}), 404
    discord.note_heard(row["profile_id"])
    res = jsonify({"song": discord.song_for(get_database(), row["profile_id"])})
    res.headers["Cache-Control"] = "no-store"
    return res
