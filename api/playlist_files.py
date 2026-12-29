"""playlists out of files (#3156): many at once, a zip, and a watched folder.

POST /api/import/playlist-files         read them, save nothing: the page shows
                                        what's in and saves the picked ones
                                        through /api/mirror-playlist
GET  /api/import/playlist-folder        the watched folder and how it's doing
POST /api/import/playlist-folder        {on, path}. an empty path is SoulSync's own
POST /api/import/playlist-folder/look   look now

the folder is the server's, so its routes are for admins.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.library2.migration_gate import defer_or_start
from core.permissions import requires
from core.playlists import file_folder, file_lists
from core.profile_context import admin_only, get_current_profile_id
from core.settings import config_manager
from database.music_database import get_database
from utils.logging_config import get_logger

logger = get_logger("api.playlist_files")

bp = Blueprint("playlist_files", __name__)

#: flask itself stops at a thousand parts, without saying why
MAX_FILES = 500


def create_blueprint():
    return bp


@bp.route("/api/import/playlist-files", methods=["POST"])
@requires("music.playlist_sync")
def read_playlist_files():
    uploads = [f for f in request.files.getlist("file") if f and f.filename]
    if not uploads:
        return jsonify({"success": False, "error": "no file uploaded"}), 400
    if len(uploads) > MAX_FILES:
        return jsonify({"success": False, "error": f"that's more than {MAX_FILES} files"}), 400
    playlists, unreadable = [], []
    for upload in uploads:
        found = file_lists.read_any(upload.filename, upload.stream)
        if found.get("newpipe"):
            if len(uploads) == 1:
                return jsonify({"success": True, "newpipe": True, "playlists": [], "unreadable": []})
            unreadable.append({"file": upload.filename, "error": "it's a NewPipe backup. Import it on its own"})
            continue
        playlists.extend(found["playlists"])
        unreadable.extend(found["unreadable"])
    logger.info("read %d playlists out of %d files, %d unreadable", len(playlists), len(uploads), len(unreadable))
    return jsonify({"success": True, "unreadable": unreadable, "playlists": [
        {"id": p["key"], "file": p["file"], "name": p["name"], "track_count": len(p["tracks"]),
         "tracks": p["tracks"]} for p in playlists]})


def _status():
    service = file_folder.get_service()
    if service is None:
        return jsonify({"success": False, "error": "SoulSync is still starting. Try again in a moment."}), 503
    return jsonify({"success": True, **service.status()})


@bp.route("/api/import/playlist-folder", methods=["GET"])
@admin_only
def get_playlist_folder():
    return _status()


@bp.route("/api/import/playlist-folder", methods=["POST"])
@admin_only
def set_playlist_folder():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("on"), bool) \
            or not isinstance(body.get("path", ""), str):
        return jsonify({"success": False, "error": "on (true or false) and path (text) are needed"}), 400
    path = body.get("path", "").strip()
    if body["on"]:
        folder = file_folder.resolve(path)
        wrong = file_folder.refused(folder, config_manager) or file_folder.not_writable(folder)
        if wrong:
            return jsonify({"success": False, "error": wrong}), 400
    config_manager.set(file_folder.KEY, {
        "on": body["on"], "path": path, "profile_id": int(get_current_profile_id() or 1)})
    service = file_folder.get_service()
    if service is not None:
        if body["on"]:
            service.problem = None
            # not while music is off, or the library is being upgraded
            defer_or_start(service, get_database())
            service.nudge()
        else:
            service.stop()
    return _status()


@bp.route("/api/import/playlist-folder/look", methods=["POST"])
@admin_only
def look_into_playlist_folder():
    service = file_folder.get_service()
    if service is not None:
        service.nudge()
    return _status()
