"""smart playlist endpoints: rules over your library that keep a playlist
filled (core/playlists/smart.py).

a smart playlist is a mirrored playlist, so rename, delete, sync, cover and
the rest go through the mirrored-playlist routes. these are its rules: what
can be asked, a live preview, and saving them. always the active profile's
own, admin included, like its other playlists.
"""

from flask import Blueprint, jsonify, request

from core.permissions import requires
from core.playlists import smart
from core.playlists.user_playlists import UserPlaylistError
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("web_server")

# injected by configure()
get_database = None

PREVIEW_SONGS = 60


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"smart_playlists.configure: unknown dep {name!r}")
        g[name] = value


bp = Blueprint('smart_playlists', __name__)


def create_blueprint():
    return bp


def _mine(database, playlist_id):
    playlist = database.get_mirrored_playlist(playlist_id, profile_id=get_current_profile_id())
    return playlist if smart.is_smart(playlist) else None


def _refused(exc):
    """what's wrong with the rules, for the person editing them"""
    return jsonify({"success": False, "error": str(exc)}), 400


def _failed(what, exc):
    logger.error(f"Error {what} a smart playlist: {exc}")
    return jsonify({"success": False, "error": "That didn't work. Try again in a moment"}), 500


def _shown(track):
    from core.metadata import normalize_image_url
    return {**track, "image_url": normalize_image_url(track.get("image_url")) or None}


@bp.route('/api/smart-playlists/options', methods=['GET'])
@requires("music.access")
def smart_playlist_options():
    """the rules there are, and what this library has to pick from"""
    try:
        database, pid = get_database(), get_current_profile_id()
        return jsonify({"success": True, **smart.about(), "playlists": smart.playlists_to_pick(database, pid),
                        **smart.offers(database, pid)})
    except Exception as e:  # noqa: BLE001
        return _failed("reading the options of", e)


@bp.route('/api/smart-playlists/preview', methods=['POST'])
@requires("music.access")
def preview_smart_playlist():
    """the songs these rules find now. saves nothing"""
    from core.playlists.smart_rules import clean
    try:
        found = smart.fill(get_database(), clean(request.get_json(silent=True)), get_current_profile_id(),
                           limit=PREVIEW_SONGS)
        return jsonify({"success": True, **found, "tracks": [_shown(t) for t in found["tracks"]]})
    except smart.NotReady as e:
        return jsonify({"success": True, "waiting": e.progress, "tracks": [], "total": None, "total_ms": None})
    except smart.RuleError as e:
        return _refused(e)
    except Exception as e:  # noqa: BLE001
        return _failed("previewing", e)


@bp.route('/api/smart-playlists', methods=['POST'])
@requires("music.access")
def create_smart_playlist():
    data = request.get_json(silent=True) or {}
    try:
        return jsonify({"success": True, **smart.create(
            get_database(), get_current_profile_id(), data.get("name"), data.get("rules"),
            live=data.get("live") is not False)})
    except (smart.RuleError, UserPlaylistError) as e:
        return _refused(e)
    except Exception as e:  # noqa: BLE001
        return _failed("making", e)


@bp.route('/api/smart-playlists/<int:playlist_id>', methods=['GET'])
@requires("music.access")
def get_smart_playlist(playlist_id):
    try:
        database = get_database()
        playlist = _mine(database, playlist_id)
        if not playlist:
            return jsonify({"success": False, "error": "Playlist not found"}), 404
        smart.refresh_soon(database, get_current_profile_id())
        kept = smart.get(database, playlist_id) or {}
        return jsonify({"success": True, "id": playlist_id, "name": playlist["name"],
                        "track_count": playlist.get("track_count") or 0, **kept,
                        "sounds_like": smart.songs_named(database, (kept.get("rules") or {}).get("sounds_like") or [],
                                                         get_current_profile_id())})
    except Exception as e:  # noqa: BLE001
        return _failed("reading", e)


@bp.route('/api/smart-playlists/<int:playlist_id>', methods=['PUT'])
@requires("music.access")
def update_smart_playlist(playlist_id):
    """any of its name, its rules, and whether it keeps itself up to date"""
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist = _mine(database, playlist_id)
        if not playlist:
            return jsonify({"success": False, "error": "Playlist not found"}), 404
        live = data.get("live")
        return jsonify({"success": True, "playlist_id": playlist_id, **smart.update(
            database, playlist, name=data.get("name"), raw=data.get("rules"),
            live=live if isinstance(live, bool) else None)})
    except (smart.RuleError, UserPlaylistError) as e:
        return _refused(e)
    except Exception as e:  # noqa: BLE001
        return _failed("saving", e)


@bp.route('/api/smart-playlists/<int:playlist_id>/refresh', methods=['POST'])
@requires("music.access")
def refresh_smart_playlist(playlist_id):
    try:
        database = get_database()
        playlist = _mine(database, playlist_id)
        if not playlist:
            return jsonify({"success": False, "error": "Playlist not found"}), 404
        return jsonify({"success": True, **smart.refresh(database, playlist, even_off=True)})
    except Exception as e:  # noqa: BLE001
        return _failed("checking", e)
