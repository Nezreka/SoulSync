"""songs of a queue that aren't in the library (core/player/missing_songs.py).

- ``POST /api/player/music/missing``: find one by name, ready to play
- ``GET /api/player/music/missing/<key>``: its sound, with range support

a whole song is for profiles that may search music. one that may only play it
hears clips, where the server streams clips. the player setting "play songs
you don't have" turns it off.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.permissions import can, enforcing, refusal, requires
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("player_missing")

bp = Blueprint("player_missing", __name__)

_deps: dict = {}


def configure(*, config_manager, deezer, proxy, serve_file):
    _deps.update(config_manager=config_manager, deezer=deezer, proxy=proxy, serve_file=serve_file)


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


@bp.route("/api/player/music/missing", methods=["POST"])
@requires("music.access")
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
    if not settings.get(get_player_database(), get_current_profile_id())["play_missing_songs"]:
        return jsonify({"success": False, "error": "off"}), 409
    cfg = _deps["config_manager"]
    clips_first, clips_only = is_deezer_preview_source(cfg), _clips_only()
    if clips_only and not clips_first and not _clean():
        return refusal("music.search")
    try:
        db = _db()
        maybe_prune(db, cfg.get)
        found = missing_songs.find(db, song, deezer=_deps["deezer"], clean=_clean(),
                                   clips_first=clips_first, clips_only=clips_only)
    except Exception:  # noqa: BLE001 - one song, the queue goes on
        logger.exception("couldn't look for a missing song")
        found = None
    if not found:
        return jsonify({"success": False, "error": "not_found"}), 404
    return jsonify({"success": True, **found, "url": f"/api/player/music/missing/{found['key']}"})


@bp.route("/api/player/music/missing/<key>", methods=["GET"])
@requires("music.access")
def missing_song_audio(key):
    from core.player import missing_songs
    answer = missing_songs.audio(_db(), key, deezer=_deps["deezer"], proxy=_deps["proxy"],
                                 serve_file=_deps["serve_file"], clean=_clean(), clips_only=_clips_only())
    if answer is None:
        return jsonify({"success": False, "error": "not_found"}), 404
    return answer
