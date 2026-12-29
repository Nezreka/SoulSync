"""songs of a queue that aren't in the library (core/player/missing_songs.py).

- ``POST /api/player/music/missing``: find one by name, ready to play
- ``GET /api/player/music/missing/<key>``: its sound, with range support
- ``GET /api/player/token-stream/missing/<key>?ct=``: the same, for a player
  that can't send headers. the answer's ``stream_url`` has the token in it

one a playlist keeps out of the library is on this server (core/playlists/apart.py),
and a friend whose music is in this library's lists is asked next, whatever is
switched off here (core/friends/merged_play.py).

a whole song is for profiles that may search music. one that may only play it
hears clips, where the server streams clips. the player setting "play songs
you don't have" turns it off. the server's own logins at a music service are
the admin's, and everyone's when they're shared (core/player/own_login.py).
"""

from __future__ import annotations

from flask import Blueprint, g, jsonify, request, send_file

from core.connect.device_access import device_playback
from core.permissions import can, enforcing, public, refusal, requires
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("player_missing")

bp = Blueprint("player_missing", __name__)

# what a token for one of these is made for (api/player_stream.py)
TOKEN_TYPE = "missing"

_deps: dict = {}


def configure(*, config_manager, deezer, proxy, serve_file, own_logins=None):
    _deps.update(config_manager=config_manager, deezer=deezer, proxy=proxy, serve_file=serve_file,
                 own_logins=own_logins)


def create_blueprint():
    return bp


def _db():
    from database.music_database import get_database
    return get_database()


def _clean() -> bool:
    from api.content_guard import hide_explicit_profile
    return hide_explicit_profile()


def _clips_only() -> bool:
    """a clean profile, or one that may not search: never a whole song"""
    from api.content_guard import hide_explicit_profile
    return hide_explicit_profile() or (enforcing() and not can(None, "music.search"))


def lists_unowned() -> bool:
    """an artist's page shows this listener the releases nobody has here too:
    they play them, and may hear whole songs. never a visitor or a clean profile"""
    from core.player import settings
    from database.player_database import get_player_database
    if int(getattr(g, "profile_id", None) or 0) < 0 or _clips_only():
        return False
    return bool(settings.get(get_player_database(), get_current_profile_id())["play_missing_songs"])


def _own_logins():
    """the server's own logins, or None when this listener may not use them"""
    from core.player.own_login import SETTING
    from core.playlists.account_isolation import refusal_for_request
    logins = _deps.get("own_logins")
    if logins is None or not _deps["config_manager"].get(SETTING, True):
        return None
    # a visitor (a friend's, or one with a link) is below zero and in no table
    if int(getattr(g, "profile_id", None) or 0) < 0 or refusal_for_request("deezer"):     # the same for each
        return None
    return logins


def _listener(device=None):
    """who a login plays for. ``device``: the one a signed address was made for"""
    from api.player_stream import _request_device_id
    return get_current_profile_id(), device or _request_device_id()


def _mp3_only():
    """safari can't seek in a flac"""
    from core.player.song_convert import wants_mp4
    return wants_mp4(request)


@bp.route("/api/player/music/missing", methods=["POST"])
@requires("music.access")
@device_playback
def find_missing_song():
    from core.player import missing_songs, settings
    from core.search.stream import is_deezer_preview_source
    from core.subsonic.on_the_fly import maybe_prune
    from database.player_database import get_player_database
    body = request.get_json(silent=True) or {}
    song = {k: str(body.get(k) or "").strip()[:300] for k in ("title", "artist", "album")}
    if not song["title"] or not song["artist"]:
        return jsonify({"success": False, "error": "title and artist are required"}), 400
    try:
        song["duration_ms"] = max(0, int(body.get("duration_ms") or 0))
    except (TypeError, ValueError):
        song["duration_ms"] = 0
    found = _kept_apart(song, body) or _at_a_friends(song, body)
    if found:
        return _found(found)
    if not settings.get(get_player_database(), get_current_profile_id())["play_missing_songs"]:
        return jsonify({"success": False, "error": "off"}), 409
    cfg = _deps["config_manager"]
    clips_first, clips_only = is_deezer_preview_source(cfg), _clips_only()
    if clips_only and not clips_first and not _clean():
        return refusal("music.search")
    try:
        db = _db()
        maybe_prune(db, cfg.get)
        logins, who, mp3 = _own_logins(), _listener(), _mp3_only()
        found = missing_songs.find(db, song, deezer=_deps["deezer"], clean=_clean(),
                                   clips_first=clips_first, clips_only=clips_only,
                                   own=logins and (lambda song: logins.find(song, who=who, mp3=mp3)))
    except Exception:  # noqa: BLE001 - one song, the queue goes on
        logger.exception("couldn't look for a missing song")
        found = None
    if not found:
        return jsonify({"success": False, "error": "not_found"}), 404
    return _found(found)


def _found(found):
    return jsonify({"success": True, **found, "url": f"/api/player/music/missing/{found['key']}",
                    "stream_url": _signed(found["key"])})


def _smaller(body):
    from core.player.song_convert import SMALLER
    kbps = body.get("kbps")
    return kbps if isinstance(kbps, int) and kbps in SMALLER else 0


def _kept_apart(song, body):
    """the file a playlist of this profile keeps out of the library.
    ``apart``: its number, picked in a list"""
    from core.playlists import apart
    try:
        return apart.offer(_db(), get_current_profile_id(), song, asked=body.get("apart"), clean=_clean(),
                           mp4=_mp3_only(), kbps=_smaller(body))
    except Exception:  # noqa: BLE001 - then it's looked for like any other
        logger.exception("couldn't look among the songs kept out of the library")
        return None


def _at_a_friends(song, body):
    """a friend's file of it. ``friend``: {id, song}, picked in a list"""
    from core.friends import merged_play
    try:
        return merged_play.offer(_db(), _deps["config_manager"], get_current_profile_id(), song,
                                 asked=body.get("friend"), clean=_clean(), mp4=_mp3_only(),
                                 kbps=_smaller(body))
    except Exception:  # noqa: BLE001 - then it's looked for like any other
        logger.exception("couldn't ask a friend for a song")
        return None


def _signed(key):
    """the address for a player that only loads an url (roku's video node):
    the token says who plays what, and ends with the device it was made for"""
    from urllib.parse import quote

    from api.player_stream import _request_device_id, _sign_cast_token
    pid = getattr(g, "profile_id", None)
    if not pid:
        return None
    device = _request_device_id()
    # the device again as the part: whoever plays it is then who asked for it
    ct = _sign_cast_token(int(pid), TOKEN_TYPE, key, None if device is None else str(device), device_id=device)
    return f"/api/player/token-stream/missing/{key}?ct={quote(ct, safe='')}"


@bp.route("/api/player/token-stream/missing/<key>", methods=["GET"])
@public
def missing_song_by_token(key):
    from api.player_stream import _play_as, _verify_cast_token
    who = _verify_cast_token(request.args.get("ct", ""), TOKEN_TYPE, key)
    if who is None or who[0] <= 0 or not _play_as(who[0], TOKEN_TYPE, key):
        return jsonify({"success": False, "error": "invalid_cast_token"}), 401
    # what it may do now, not when the address was made
    if enforcing() and not can(None, "music.access"):
        return refusal("music.access")
    return _sound(key, int(who[1]) if who[1] else None)


@bp.route("/api/player/music/missing/<key>", methods=["GET"])
@requires("music.access")
@device_playback
def missing_song_audio(key):
    return _sound(key)


def _sound(key, device=None):
    from core.friends import merged_play
    from core.player import missing_songs
    from core.playlists import apart
    if apart.is_ours(key):
        file = apart.sound(_db(), get_current_profile_id(), key, clean=_clean())
        if file is None:
            return jsonify({"success": False, "error": "not_found"}), 404
        return send_file(file[0], mimetype=file[1], conditional=True, as_attachment=False)
    if merged_play.is_ours(key):
        answer = merged_play.sound(_db(), _deps["config_manager"], get_current_profile_id(), key,
                                   request.headers.get("Range"))
        return answer or (jsonify({"success": False, "error": "not_found"}), 404)
    logins = _own_logins()

    def own(key):
        return logins.sound(key, who=_listener(device), mp3=_mp3_only(), head=request.method == "HEAD",
                            range_header=request.headers.get("Range"))

    answer = missing_songs.audio(_db(), key, deezer=_deps["deezer"], proxy=_deps["proxy"],
                                 serve_file=_deps["serve_file"], clean=_clean(), clips_only=_clips_only(),
                                 own=logins and own)
    if answer is None:
        return jsonify({"success": False, "error": "not_found"}), 404
    return answer
