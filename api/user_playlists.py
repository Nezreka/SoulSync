"""user playlist endpoints - the playlists people make inside soulsync.

create, list for the add-to-playlist picker, add / remove / reorder tracks,
plus the parts only an owned playlist has: cover, description, duplicate.
everything else (rename, delete, identify, sync, auto-sync) goes through the
mirrored-playlist routes, because a user playlist is a mirrored playlist.

these are the owner's own lists, so every by-id route is scoped to the
active profile, admin included: an admin adding a song from search should
never land it in someone else's playlist.

a playlist can be shared with other profiles (core/playlists/collab.py). the
by-id routes ask the profile's role on it: songs need editor, everything
else about the playlist needs the owner, and a profile with no role gets a
404 exactly like a playlist that isn't there.
"""

import os

from flask import Blueprint, g, jsonify, request, send_file
from core.connect.device_access import device_playback

from core.playlists import auto_identify
from core.playlists import collab
from core.playlists import user_playlists as up
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger
from core.permissions import requires

logger = get_logger("web_server")

# injected by configure()
get_database = None
config_manager = None


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"user_playlists.configure: unknown dep {name!r}")
        g[name] = value


bp = Blueprint('user_playlists', __name__)


def create_blueprint():
    return bp


def _own_user_playlist(database, playlist_id):
    """the playlist if it's a user playlist of the active profile, else None.
    a foreign or non-user playlist reads exactly like a missing one."""
    playlist = database.get_mirrored_playlist(playlist_id, profile_id=get_current_profile_id())
    return playlist if up.is_user_playlist(playlist) else None


def _playlist_for(database, playlist_id, need, *, curated_ok=False):
    """(playlist, role, None) when the active profile may do ``need`` ('read',
    'edit' or 'own') on this user playlist, else (None, role, error response).
    not a member: 404, like a missing playlist. a member without the role: 403.
    ``curated_ok``: a curated mirror's songs are edited here too (#2506)."""
    playlist = database.get_mirrored_playlist(playlist_id)
    editable = up.is_editable(playlist) if curated_ok else up.is_user_playlist(playlist)
    if not editable:
        return None, None, _not_found()
    role = collab.role_of(database, playlist, get_current_profile_id())
    if role is None:
        return None, None, _not_found()
    if not collab.allows(role, need):
        message = ("Only the owner can change that" if need == 'own'
                   else "You can play this playlist but not change it")
        return None, role, (jsonify({"error": message, "role": role}), 403)
    return playlist, role, None


def _own_playlist_for_cover(database, playlist_id):
    """any playlist of the active profile: a cover can go on a mirror or a
    request list too, not just a user playlist (#2280)."""
    return database.get_mirrored_playlist(playlist_id, profile_id=get_current_profile_id())


def _cover_base_dir():
    base = getattr(config_manager, "base_dir", None) if config_manager else None
    return str(base) if base else None


def _identify_soon(playlist_id):
    """songs went in: identify them in the background so the playlist is
    always ready to sync. best effort, never fails the request."""
    try:
        auto_identify.request(int(playlist_id))
    except Exception as e:  # noqa: BLE001
        logger.debug(f"could not queue identify for user playlist {playlist_id}: {e}")


def _not_found():
    return jsonify({"error": "Playlist not found"}), 404


@bp.route('/api/user-playlists', methods=['GET'])
@requires("music.access")
def list_user_playlists():
    try:
        database = get_database()
        rows = up.list_playlists(database, get_current_profile_id())
        # playlists made before they identified themselves, or whose last pass
        # got cut short, catch up here. counting is two indexed queries each,
        # and a playlist that is all identified costs nothing more
        for row in rows:
            try:
                discovered, total = database.get_mirrored_playlist_discovery_counts(row['id'])
                if total and discovered < total:
                    _identify_soon(row['id'])
            except Exception as e:  # noqa: BLE001
                logger.debug(f"could not count user playlist {row['id']}: {e}")
        return jsonify({"playlists": rows})
    except Exception as e:
        logger.error(f"Error listing user playlists: {e}")
        return jsonify({"error": "Failed to load playlists"}), 500


@bp.route('/api/user-playlists', methods=['POST'])
@device_playback
@requires("music.access")
def create_user_playlist():
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        is_req = bool(data.get('is_request_list'))
        playlist_id = up.create_playlist(
            database, get_current_profile_id(), data.get('name'), is_request_list=is_req
        )
        result = {"success": True, "id": playlist_id}
        # the picker's "new playlist" makes it and adds the song in one go
        if data.get('tracks'):
            result.update(up.add_tracks(
                database, _own_user_playlist(database, playlist_id), data['tracks'],
                actor=get_current_profile_id(),
            ))
            _identify_soon(playlist_id)
        return jsonify(result)
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error creating user playlist: {e}")
        return jsonify({"error": "Failed to create playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/tracks', methods=['POST'])
@device_playback
@requires("music.access")
def add_user_playlist_tracks(playlist_id):
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'edit', curated_ok=True)
        if refused:
            return refused
        tracks = data.get('tracks')
        if not isinstance(tracks, list):
            return jsonify({"error": "tracks must be a list"}), 400
        at = data.get('at')
        if at is not None:
            try:
                at = int(at)
            except (TypeError, ValueError):
                return jsonify({"error": "at must be a position"}), 400
            if at < 1:
                return jsonify({"error": "at must be a position"}), 400
        result = up.add_tracks(
            database, playlist, tracks, allow_duplicates=data.get('allow_duplicates') is True,
            actor=get_current_profile_id(), at=at,
        )
        if result.get('added'):
            _identify_soon(playlist_id)
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error adding to user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to add to playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/suggestions', methods=['GET'])
@device_playback
@requires("music.access")
def user_playlist_suggestions(playlist_id):
    """#2550: songs to add, ones that sound like the playlist's and ones by
    artists like its own, in your library and out of it, each with its reason.
    ?page=1 and on goes further down. reads only, never fetches"""
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'edit', curated_ok=True)
        if refused:
            return refused
        from core.playlists.suggestions import suggest
        from core.radio.smart import visible_to_me
        return jsonify({"success": True, **suggest(
            database, playlist, get_current_profile_id(), page=request.args.get('page', 0, type=int) or 0,
            allow=visible_to_me(database))})
    except Exception as e:
        logger.error(f"Error suggesting songs for user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to suggest songs"}), 500


def _tracks_arg(data):
    tracks = data.get('tracks')
    return tracks if isinstance(tracks, list) else None


@bp.route('/api/user-playlists/<int:playlist_id>/tracks/remove', methods=['POST'])
@device_playback
@requires("music.access")
def remove_matching_user_playlist_tracks(playlist_id):
    """the picker's untick: drop these songs wherever they are in the list."""
    data = request.get_json(silent=True) or {}
    tracks = _tracks_arg(data)
    if tracks is None:
        return jsonify({"error": "tracks must be a list"}), 400
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'edit')
        if refused:
            return refused
        return jsonify({"success": True, **up.remove_matching(
            database, playlist, tracks, actor=get_current_profile_id())})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error removing songs from user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to remove from playlist"}), 500


@bp.route('/api/user-playlists/membership', methods=['POST'])
@requires("music.access")
def user_playlist_membership():
    """which of your playlists already have these songs, for the picker's ticks."""
    data = request.get_json(silent=True) or {}
    tracks = _tracks_arg(data)
    if tracks is None:
        return jsonify({"error": "tracks must be a list"}), 400
    try:
        result = up.membership(get_database(), get_current_profile_id(), tracks)
        # json object keys are strings either way; say so rather than let it happen
        return jsonify({
            "success": True,
            "total": result['total'],
            "playlists": {str(k): v for k, v in result['playlists'].items()},
        })
    except Exception as e:
        logger.error(f"Error checking user playlist membership: {e}")
        return jsonify({"error": "Failed to check your playlists"}), 500


@bp.route('/api/user-playlists/liked', methods=['POST'])
@device_playback
@requires("music.access")
def like_songs():
    data = request.get_json(silent=True) or {}
    tracks = _tracks_arg(data)
    if tracks is None:
        return jsonify({"error": "tracks must be a list"}), 400
    try:
        result = up.like(get_database(), get_current_profile_id(), tracks)
        if result.get('added'):
            _identify_soon(result['id'])
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error liking songs: {e}")
        return jsonify({"error": "Failed to like"}), 500


@bp.route('/api/user-playlists/liked/remove', methods=['POST'])
@device_playback
@requires("music.access")
def unlike_songs():
    data = request.get_json(silent=True) or {}
    tracks = _tracks_arg(data)
    if tracks is None:
        return jsonify({"error": "tracks must be a list"}), 400
    try:
        return jsonify({"success": True, **up.unlike(get_database(), get_current_profile_id(), tracks)})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error unliking songs: {e}")
        return jsonify({"error": "Failed to unlike"}), 500


@bp.route('/api/user-playlists/from-mirror/<int:mirror_id>', methods=['POST'])
@requires("music.access")
def copy_mirror_to_user_playlist(mirror_id):
    """make a mirrored playlist yours: an editable copy in My Playlists. the
    mirror itself is untouched and keeps syncing from its source."""
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        profile_id = get_current_profile_id()
        mirror = database.get_mirrored_playlist(mirror_id, profile_id=profile_id)
        if not mirror or up.is_user_playlist(mirror):
            return _not_found()
        result = up.copy_mirror(database, mirror, profile_id, data.get('name'))
        # the mirror's matches came across; this only finishes what it hadn't
        _identify_soon(result['id'])
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error copying mirror {mirror_id} to a user playlist: {e}")
        return jsonify({"error": "Failed to copy the playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/tracks/<int:position>', methods=['DELETE'])
@requires("music.access")
def remove_user_playlist_track(playlist_id, position):
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'edit', curated_ok=True)
        if refused:
            return refused
        count = up.remove_track(database, playlist, position, actor=get_current_profile_id())
        return jsonify({"success": True, "track_count": count})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error removing from user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to remove track"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/tracks/batch', methods=['POST'])
@device_playback
@requires("music.access")
def edit_user_playlist_songs(playlist_id):
    """several songs at once: {action: remove|top|bottom|copy|move, songs:
    [{position, key}], to?, allow_duplicates?}. key is the row's
    source_track_id, so a page that's behind never hits the wrong song. a copy
    only reads this playlist (any you can open: a mirror too), the rest edit it."""
    from core.playlists import bulk_edit
    data = request.get_json(silent=True) or {}
    action = data.get('action')
    songs = data.get('songs')
    if action not in bulk_edit.ACTIONS:
        return jsonify({"error": "Unknown action"}), 400
    if not isinstance(songs, list):
        return jsonify({"error": "songs must be a list"}), 400
    try:
        database = get_database()
        me = get_current_profile_id()
        if action == 'copy':
            playlist = database.get_mirrored_playlist(playlist_id)
            role = collab.role_of(database, playlist, me)
            if role is None:
                return _not_found()
        else:
            playlist, role, refused = _playlist_for(database, playlist_id, 'edit', curated_ok=True)
            if refused:
                return refused
        dest = None
        if action in ('copy', 'move'):
            try:
                to = int(data.get('to'))
            except (TypeError, ValueError):
                return jsonify({"error": "Pick a playlist"}), 400
            dest, _role, refused = _playlist_for(database, to, 'edit', curated_ok=True)
            if refused:
                return refused
        hide = False
        if role in collab.MEMBER_ROLES:
            from core.player.sources.music import hides_explicit
            hide = bool(hides_explicit())
        result = bulk_edit.edit(
            database, playlist, action, songs, dest=dest,
            allow_duplicates=data.get('allow_duplicates') is True, actor=me, hide_explicit=hide,
        )
        if dest and result['undo']:
            _identify_soon(dest['id'])
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error editing songs of user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to change the playlist"}), 500


@bp.route('/api/user-playlists/undo', methods=['POST'])
@device_playback
@requires("music.access")
def undo_user_playlist_edit():
    """put the last batch edit back: {undo: the token it answered with}. 409
    when the playlist changed since, and nothing is touched."""
    from core.playlists import bulk_edit
    data = request.get_json(silent=True) or {}
    try:
        ids = bulk_edit.undo(get_database(), data.get('undo'), get_current_profile_id())
        return jsonify({"success": True, "playlists": ids})
    except bulk_edit.Changed as e:
        return jsonify({"error": str(e)}), 409
    except Exception as e:
        logger.error(f"Error undoing a playlist edit: {e}")
        return jsonify({"error": "Failed to undo"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/order', methods=['PUT'])
@device_playback
@requires("music.access")
def reorder_user_playlist(playlist_id):
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'edit', curated_ok=True)
        if refused:
            return refused
        order = data.get('order')
        if not isinstance(order, list):
            return jsonify({"error": "order must be a list"}), 400
        up.reorder_tracks(database, playlist, order, actor=get_current_profile_id())
        return jsonify({"success": True})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error reordering user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to reorder playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>', methods=['PATCH'])
@device_playback
@requires("music.access")
def update_user_playlist(playlist_id):
    """the name and the description of a playlist of yours, either or both."""
    data = request.get_json(silent=True) or {}
    if 'description' not in data and 'name' not in data:
        return jsonify({"error": "Nothing to update"}), 400
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'own')
        if refused:
            return refused
        result = {}
        if 'name' in data:
            result["name"] = up.rename_playlist(database, playlist, data['name'])
        if 'description' in data:
            result["description"] = up.set_description(database, playlist, data['description'])
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error updating user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to update playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>', methods=['DELETE'])
@device_playback
@requires("music.access")
def delete_user_playlist(playlist_id):
    """a playlist of yours goes, its songs' files stay. taking the files with
    it is the main app's (/api/mirrored-playlists/<id>?files=)."""
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'own')
        if refused:
            return refused
        up.delete_playlist(database, playlist, _cover_base_dir())
        return jsonify({"success": True})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error deleting user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to delete playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/duplicate', methods=['POST'])
@requires("music.access")
def duplicate_user_playlist(playlist_id):
    """a copy of your own, or of one shared with you: the copy is yours."""
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist, _role, refused = _playlist_for(database, playlist_id, 'read')
        if refused:
            return refused
        result = up.duplicate_playlist(
            database, playlist, data.get('name'), base_dir=_cover_base_dir(),
            profile_id=get_current_profile_id(),
        )
        _identify_soon(result['id'])
        return jsonify({"success": True, **result})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error duplicating user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to duplicate playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/cover', methods=['POST'])
@requires("music.access")
def upload_user_playlist_cover(playlist_id):
    """multipart 'file': any image pillow reads, re-encoded to a square webp."""
    f = request.files.get('file')
    if not f:
        return jsonify({"error": "No image"}), 400
    try:
        database = get_database()
        playlist = _own_playlist_for_cover(database, playlist_id)
        if not playlist:
            return _not_found()
        image_url = up.set_cover_upload(
            database, playlist, f, base_dir=_cover_base_dir(),
        )
        return jsonify({"success": True, "image_url": image_url})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error uploading cover for user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to set cover"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/cover', methods=['PUT'])
@requires("music.access")
def set_user_playlist_cover(playlist_id):
    """JSON: {"image_url": "<http(s) url>"} or {"from_track": <1-based position>}."""
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist = _own_playlist_for_cover(database, playlist_id)
        if not playlist:
            return _not_found()
        if 'image_url' in data:
            image_url = up.set_cover_url(database, playlist, data.get('image_url'))
        elif 'from_track' in data:
            image_url = up.set_cover_from_track(database, playlist, data.get('from_track'))
        else:
            return jsonify({"error": "Give an image_url or a from_track position"}), 400
        return jsonify({"success": True, "image_url": image_url})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error setting cover for user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to set cover"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/cover', methods=['DELETE'])
@requires("music.access")
def clear_user_playlist_cover(playlist_id):
    try:
        database = get_database()
        playlist = _own_playlist_for_cover(database, playlist_id)
        if not playlist:
            return _not_found()
        up.clear_cover(database, playlist, base_dir=_cover_base_dir())
        return jsonify({"success": True})
    except up.UserPlaylistError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error clearing cover for user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to clear cover"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/cover', methods=['GET'])
@requires("music.access")
# the app shows this on the Playlists tab: without the mark a paired device
# was refused and Vibes drew an empty square (Dec 5)
@device_playback
def get_user_playlist_cover(playlist_id):
    # Reads are NOT owner-scoped: the media-server sync fetches this URL with
    # no session (and Plex fetches it server-side), so get_current_profile_id()
    # would fall back to the admin and 404 every non-admin playlist's cover.
    # Same posture as the avatar endpoint: the file serves, everything else
    # about the playlist stays behind the profile gate.
    try:
        database = get_database()
        playlist = database.get_mirrored_playlist(playlist_id)
        # a mirror with a generated cover keeps its file here too
        if not (up.is_user_playlist(playlist) or (playlist or {}).get('custom_cover')):
            return _not_found()
        path = up.cover_path(playlist_id, _cover_base_dir())
        if not os.path.isfile(path):
            return jsonify({"error": "No cover"}), 404
        resp = send_file(path, mimetype="image/webp", max_age=3600)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp
    except Exception as e:
        logger.error(f"Error serving cover for user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to load cover"}), 500


# ── sharing (core/playlists/collab.py) ───────────────────────────────────


def _lists_other_profiles():
    """may this viewer see who else is on the server? not a member in login
    mode (#2162): there they add someone by typing the profile's name."""
    try:
        if bool(getattr(g, "is_admin", False)):
            return True
    except RuntimeError:
        return True
    try:
        login_mode = bool(config_manager.get('security.require_login', False)) if config_manager else False
    except Exception:  # noqa: BLE001 - can't tell, so don't list
        return False
    return not login_mode


def _sharing_payload(database, playlist, role):
    pid = get_current_profile_id()
    out = {
        "success": True,
        "me": pid,
        "role": role,
        "refusal": collab.share_refusal(playlist),
        "private_plays": bool(playlist.get('private_plays')),
        **collab.members(database, playlist),
        "activity": collab.recent_activity(database, playlist, viewer=pid),
    }
    if role == collab.OWNER and out["refusal"] is None:
        listed = _lists_other_profiles()
        out["lists_profiles"] = listed
        out["candidates"] = collab.candidates(database, playlist) if listed else []
    return out


@bp.route('/api/user-playlists/<int:playlist_id>/members', methods=['GET'])
@requires("music.access")
def user_playlist_members(playlist_id):
    """who has this playlist and what changed lately. anyone on it may look."""
    try:
        database = get_database()
        playlist, role, refused = _playlist_for(database, playlist_id, 'read')
        if refused:
            return refused
        return jsonify(_sharing_payload(database, playlist, role))
    except Exception as e:
        logger.error(f"Error reading members of user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to load who has this playlist"}), 500


def _target_profile(database, data, listed):
    """{profile_id} from the list, or {name} where the list is private (an id
    there would let a member walk the ids to see who is on the server)."""
    if listed and data.get('profile_id') is not None:
        return data.get('profile_id')
    name = str(data.get('name') or '').strip()
    if not name:
        return None
    found = database.get_profile_by_name(name) if hasattr(database, 'get_profile_by_name') else None
    return (found or {}).get('id')


@bp.route('/api/user-playlists/<int:playlist_id>/members', methods=['POST'])
@requires("music.access")
def add_user_playlist_member(playlist_id):
    """the owner adds a profile: {profile_id or name, role: editor|viewer}."""
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist, role, refused = _playlist_for(database, playlist_id, 'own')
        if refused:
            return refused
        listed = _lists_other_profiles()
        target = _target_profile(database, data, listed)
        if target is None:
            return jsonify({"error": "No profile by that name"}), 400
        try:
            collab.add_member(database, playlist, get_current_profile_id(), target,
                              data.get('role') or collab.EDITOR)
        except collab.NotAllowed:
            raise
        except collab.CollabError as e:
            # where the profile list is private, a refusal mustn't say more
            # about someone than "not by that name" does
            if not listed:
                return jsonify({"error": "No profile by that name"}), 400
            raise e
        return jsonify(_sharing_payload(database, playlist, role))
    except collab.NotAllowed as e:
        return jsonify({"error": str(e)}), 403
    except collab.CollabError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error sharing user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to share the playlist"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/members/<int:member_id>', methods=['PATCH'])
@requires("music.access")
def set_user_playlist_member_role(playlist_id, member_id):
    data = request.get_json(silent=True) or {}
    try:
        database = get_database()
        playlist, role, refused = _playlist_for(database, playlist_id, 'own')
        if refused:
            return refused
        collab.set_role(database, playlist, get_current_profile_id(), member_id, data.get('role'))
        return jsonify(_sharing_payload(database, playlist, role))
    except collab.NotAllowed as e:
        return jsonify({"error": str(e)}), 403
    except collab.CollabError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error changing a member of user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to change their role"}), 500


@bp.route('/api/user-playlists/<int:playlist_id>/members/<int:member_id>', methods=['DELETE'])
@requires("music.access")
def remove_user_playlist_member(playlist_id, member_id):
    """the owner takes someone off. your own id is leaving."""
    try:
        database = get_database()
        me = get_current_profile_id()
        leaving = int(member_id) == int(me or 1)
        playlist, role, refused = _playlist_for(database, playlist_id, 'read' if leaving else 'own')
        if refused:
            return refused
        if not collab.remove_member(database, playlist, me, member_id):
            return jsonify({"error": "That profile isn't on this playlist"}), 404
        if leaving:
            return jsonify({"success": True, "left": True})
        return jsonify(_sharing_payload(database, playlist, role))
    except collab.NotAllowed as e:
        return jsonify({"error": str(e)}), 403
    except collab.CollabError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        logger.error(f"Error removing a member of user playlist {playlist_id}: {e}")
        return jsonify({"error": "Failed to update the playlist"}), 500
