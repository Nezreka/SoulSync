"""following a playlist link from another soulsync server
(core/player/playlist_follows.py): the Shared tab of the playlists page.

* POST /api/playlist-follows/preview: what a pasted link is. makes nothing
* POST /api/playlist-follows: follow it. a mirror becomes a playlist here
* POST /api/playlist-follows/copy: its songs as a playlist of your own, once.
  nothing is followed, and nothing ties the copy to where it came from
* GET /api/playlist-covers/<key>: the picture of another server's playlist,
  asked for by this server and kept here (core/player/shared_covers.py)
* POST /api/playlist-follows/<id>/sync: read it again now. a mirror refreshes
  the way every mirrored playlist does (and daily without asking)
* DELETE /api/playlist-follows/<id>: let it go
* GET /api/playlist-follows/<id>/songs: a stream follow's songs, as they are
  there right now
* GET /api/playlist-follows/<id>/songs/<song>: how one plays, like
  /api/player/playable. its sound is at .../songs/<song>/sound

a paired device lists and plays them. following, syncing and letting go are for
someone signed in: a device's token doesn't get to send this server somewhere.
songs streamed from elsewhere are for profiles that may search music, like the
ones found online (api/player_missing.py), and never for one that hides
explicit music: nobody here can check them.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request, send_file

from core.connect.device_access import device_playback
from core.permissions import can, enforcing, requires
from core.player import follow_origin as O
from core.player import playlist_follows as F
from core.player import shared_covers as COVERS
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.playlist_follows")

bp = Blueprint("playlist_follows", __name__)

get_database = None
config_manager = None
automation_engine = None
get_automation_deps = None

WORDS = {
    O.UNREACHABLE: (502, "Couldn't reach that server. Check the link, and that the server is up."),
    O.CLAIMED: (403, "Another server follows this link. Ask for a link of your own."),
    O.CLOCK: (502, "Your server's clock is off, so the other one can't check who's asking. Set it right and try again."),
    O.GONE: (404, "This link has ended. Ask for a new one."),
    F.UNREADABLE: (500, "This server can't read the link it kept any more. Stop following it and add it again."),
}


def configure(*, get_database, config_manager, automation_engine=None, get_automation_deps=None):
    globals().update(get_database=get_database, config_manager=config_manager,
                     automation_engine=automation_engine, get_automation_deps=get_automation_deps)


def create_blueprint():
    return bp


def _identity():
    from core.connect.server_key import server_identity
    return server_identity(get_database(), config_manager)


def _no(status, words, why="follow"):
    return jsonify({"success": False, "error": why, "message": words}), status


def _not_read(e: O.NotRead):
    status, words = WORDS.get(e.why, WORDS[O.UNREACHABLE])
    return _no(status, words, e.why)


def _streams() -> bool:
    from api.content_guard import hide_explicit_profile
    return not hide_explicit_profile() and (not enforcing() or can(None, "music.search"))


def _no_streams():
    return _no(403, "This link plays from the other server, and your profile only plays what's in this library.",
               "not_allowed")


def _mine(follow_id):
    return F.get(get_database(), follow_id, int(get_current_profile_id()))


def _streamed(follow_id):
    """(the follow, None), or (None, the answer to give)"""
    row = _mine(follow_id)
    if row is None or row["mode"] != "stream":
        return None, _no(404, "You don't follow that playlist.", "not_found")
    return (row, None) if _streams() else (None, _no_streams())


def _view(row):
    return {k: row[k] for k in ("id", "name", "mode", "origin", "origin_fingerprint", "playlist_id", "state",
                                "track_count", "last_synced_at", "created_at")} | {
        "claimed": bool(row["claimed"]), "cover": COVERS.address(row["follow_key"])}


def _look():
    """(server, token, its list, is the claim ours) for the pasted link. None
    when it isn't one, raises NotRead. a claimed link is asked again signed: it
    may be ours, from someone else here or from before"""
    body = request.get_json(silent=True)
    origin, token = O.parse_link(body.get("url") if isinstance(body, dict) else None)
    if token is None or origin is None:
        return None
    # a link out of the catalog is a stranger's: it never leads home, whoever follows it
    home = body.get("from_catalog") is not True and F.may_ask_home(get_database(), get_current_profile_id())
    try:
        return origin, token, O.read_list(origin, token, home=home), False
    except O.NotRead as e:
        if e.why != O.CLAIMED:
            raise
    return origin, token, O.read_list(origin, token, identity=_identity(), home=home), True


_NO_LINK = "That isn't a playlist link. Paste the whole link, with the server's address in it."


@bp.route("/api/playlist-follows", methods=["GET"])
@requires("music.access")
@device_playback
def list_follows():
    rows = F.for_profile(get_database(), int(get_current_profile_id()))
    return jsonify({"success": True, "follows": [_view(r) for r in rows]})


@bp.route("/api/playlist-follows/preview", methods=["POST"])
@requires("music.access")
@device_playback
def preview_follow():
    try:
        seen = _look()
    except O.NotRead as e:
        return _not_read(e)
    if seen is None:
        return _no(400, _NO_LINK, "bad_link")
    origin, token, found, _ours = seen
    already = F.by_key(get_database(), int(get_current_profile_id()), O.link_key(origin, token))
    home = F.may_ask_home(get_database(), get_current_profile_id())
    return jsonify({"success": True, "preview": {
        "cover": COVERS.remember(origin, token, home=home) if found["cover"] else None,
        "name": found["name"], "mode": found["mode"], "count": len(found["songs"]), "source": found["source"],
        "origin": origin, "origin_fingerprint": found["server"], "following": already["id"] if already else None,
        "allowed": found["mode"] == "mirror" or _streams()}})


@bp.route("/api/playlist-follows", methods=["POST"])
@requires("music.access")
@device_playback
def create_follow():
    db, pid = get_database(), int(get_current_profile_id())
    try:
        seen = _look()
        if seen is None:
            return _no(400, _NO_LINK, "bad_link")
        origin, token, found, ours = seen
        if found["mode"] == "stream" and not _streams():
            return _no_streams()
        if request.get_json(silent=True).get("claim") is True and not ours:
            O.claim(origin, token, _identity(), home=F.may_ask_home(db, pid))
            ours = True
    except O.NotRead as e:
        return _not_read(e)
    try:
        row = F.add(db, pid, origin=origin, token=token, found=found, claimed=ours)
    except RuntimeError:
        logger.exception("a followed link couldn't be encrypted")
        return _no(500, "This server couldn't keep the link safe, so nothing was followed.")
    if row["mode"] == "mirror" and not row["playlist_id"]:
        playlist_id = _make_playlist(db, pid, row["follow_key"], found)
        if playlist_id is None:
            F.remove(db, row)
            return _no(500, "Couldn't make the playlist here. Try again.")
        F.set_playlist(db, row["id"], playlist_id)
        row = _mine(row["id"])
    return jsonify({"success": True, "follow": _view(row)}), 201


@bp.route("/api/playlist-follows/copy", methods=["POST"])
@requires("music.access")
@device_playback
def copy_list():
    from core.playlists import user_playlists as UP
    from core.playlists.auto_identify import request_if_unmatched
    from core.playlists.sources.base import to_mirror_track_dict
    from core.playlists.sources.shared import detail
    db, pid = get_database(), int(get_current_profile_id())
    try:
        seen = _look()
    except O.NotRead as e:
        return _not_read(e)
    if seen is None:
        return _no(400, _NO_LINK, "bad_link")
    origin, token, found, _ours = seen
    got = detail(O.link_key(origin, token), found)
    try:
        playlist = UP.keep_list(db, pid, got.meta.name, [to_mirror_track_dict(t) for t in got.tracks],
                                got.meta.description)
    except UP.UserPlaylistError as e:
        return _no(400, str(e), "empty")
    if found["cover"]:
        # a file of its own: the copy keeps it whatever happens over there
        COVERS.remember(origin, token, home=F.may_ask_home(db, pid))
        picture = COVERS.picture(db, O.link_key(origin, token))
        if picture is not None:
            try:
                with open(picture, "rb") as fh:
                    UP.set_cover_upload(db, playlist, fh)
            except (OSError, RuntimeError, UP.UserPlaylistError):
                logger.warning("a copied playlist goes without its picture", exc_info=True)
    request_if_unmatched(playlist["id"], db.get_mirrored_playlist_tracks(playlist["id"], profile_id=pid))
    return jsonify({"success": True, "playlist": {"id": int(playlist["id"]), "name": playlist["name"],
                                                  "track_count": int(playlist.get("track_count") or 0)}}), 201


@bp.route("/api/playlist-covers/<key>", methods=["GET"])
@requires("music.access")
@device_playback
def cover(key):
    path = COVERS.picture(get_database(), str(key))
    if path is None:
        answer = jsonify({"success": False, "error": "no_cover"})
        answer.headers["Cache-Control"] = "no-store"
        return answer, 404
    response = send_file(path, mimetype="image/jpeg", max_age=3600)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


def _make_playlist(db, pid, key, found):
    """the playlist here, the first time. from then on it's refreshed like any"""
    from core.playlists.auto_identify import request_if_unmatched
    from core.playlists.sources.base import to_mirror_track_dict
    from core.playlists.sources.shared import detail
    got = detail(key, found)
    try:
        playlist_id = db.mirror_playlist(source=F.SOURCE, source_playlist_id=key, name=got.meta.name,
                                         tracks=[to_mirror_track_dict(t) for t in got.tracks], profile_id=pid,
                                         description=got.meta.description, image_url=got.meta.image_url)
    except ValueError:
        return None
    if playlist_id is None:
        return None
    request_if_unmatched(playlist_id, db.get_mirrored_playlist_tracks(playlist_id, profile_id=pid))
    if automation_engine:
        automation_engine.emit("mirrored_playlist_created", {
            "playlist_name": got.meta.name, "source": F.SOURCE, "track_count": str(len(got.tracks))})
    return playlist_id


@bp.route("/api/playlist-follows/<int:follow_id>/sync", methods=["POST"])
@requires("music.access")
@device_playback
def sync_follow(follow_id):
    """an answer either way: the follow says itself how it went (state)"""
    row = _mine(follow_id)
    if row is None:
        return _no(404, "You don't follow that playlist.", "not_found")
    problem = None
    if row["mode"] == "mirror":
        deps = get_automation_deps() if get_automation_deps else None
        if deps is None:
            return _no(503, "SoulSync is still starting. Try again in a moment.", "starting")
        from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
        done = auto_refresh_mirrored({"playlist_id": row["playlist_id"], "user_initiated": True}, deps)
        problem = next(iter(done.get("_error_messages") or []), None)
    else:
        try:
            F.read(get_database(), row, _identity)
        except O.NotRead as e:
            problem = WORDS.get(e.why, WORDS[O.UNREACHABLE])[1]
    row = _mine(follow_id)
    if row is None:
        return _no(404, "You don't follow that playlist.", "not_found")
    if row["state"] in WORDS:
        problem = WORDS[row["state"]][1]
    return jsonify({"success": True, "follow": _view(row), "problem": problem})


@bp.route("/api/playlist-follows/<int:follow_id>", methods=["DELETE"])
@requires("music.access")
@device_playback
def remove_follow(follow_id):
    row = _mine(follow_id)
    if row is None:
        return _no(404, "You don't follow that playlist.", "not_found")
    F.remove(get_database(), row)
    return jsonify({"success": True})


# ── a stream follow, played ──────────────────────────────────────────────

@bp.route("/api/playlist-follows/<int:follow_id>/songs", methods=["GET"])
@requires("music.access")
@device_playback
def follow_songs(follow_id):
    row, answer = _streamed(follow_id)
    if row is None:
        return answer
    try:
        found = F.read(get_database(), row, _identity)
    except O.NotRead as e:
        return _not_read(e)
    songs = [{k: s[k] for k in ("id", "title", "artist", "album", "duration_ms")} for s in found["songs"]]
    return jsonify({"success": True, "follow": _view(_mine(follow_id) or row), "description": found["description"],
                    "songs": songs})


@bp.route("/api/playlist-follows/<int:follow_id>/songs/<int:song_id>", methods=["GET"])
@requires("music.access")
@device_playback
def follow_song(follow_id, song_id):
    row, answer = _streamed(follow_id)
    if row is None:
        return answer
    try:
        found = F.song(get_database(), row, str(song_id))
    except O.NotRead as e:
        return _not_read(e)
    if found is None:
        return _no(404, "That song isn't in the playlist any more.", "not_found")
    return jsonify({"success": True, "url": f"/api/playlist-follows/{follow_id}/songs/{song_id}/sound",
                    "mime": found["mime"], "duration": found["duration"], "loudness": found["loudness"],
                    "from": row["origin"]})


@bp.route("/api/playlist-follows/<int:follow_id>/songs/<int:song_id>/sound", methods=["GET"])
@requires("music.access")
@device_playback
def follow_sound(follow_id, song_id):
    row, answer = _streamed(follow_id)
    if row is None:
        return answer
    try:
        got = F.sound(get_database(), row, str(song_id), request.headers.get("Range"))
    except O.NotRead as e:
        return _not_read(e)
    if got is None:
        return _no(404, "That song isn't in the playlist any more.", "not_found")
    from core.player.relay import passed_on
    resp, mime = got
    out = passed_on(resp, mime)
    # what another server calls its files is never taken for a page of ours
    out.headers["Content-Type"] = mime
    out.headers["X-Content-Type-Options"] = "nosniff"
    out.headers["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return out
