"""following a playlist link from another server (core/player/
playlist_follows.py): the Shared tab of the playlists page.

* looking before following: POST /api/playlist-follows/preview reads the
  link off its origin — its name, its kind, its songs — and creates
  nothing.
* following: POST /api/playlist-follows. a mirror follow is built here
  as a mirrored playlist and kept in step; a stream follow is read and
  played from the origin as it's asked for. claiming the link (this
  server holding its machine door) is the follower's choice, offered at
  the follow.
* keeping up: POST /api/playlist-follows/<id>/sync asks the origin
  again. a plain no from the origin ends the follow (a mirror's playlist
  and downloads stay); a server that can't be reached only marks it.
* playing a stream follow: GET /api/playlist-follows/<id>/play/<n>
  relays the song from the origin, through a visit opened there.

a paired device may list the follows, read a stream follow's songs
and play them — no more. previewing, following, syncing and
unfollowing are the signed-in web's alone: a playback-scoped token
must not make this server reach out to a pasted origin, keep or drop
a standing follow, or — following with a claim — speak with the
server's connect identity.
"""

from __future__ import annotations

import sqlite3
import time

from flask import Blueprint, Response, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import signed_in
from core.player import playlist_follows as F
from core.profile_context import get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.playlist_follows")

bp = Blueprint("playlist_follows", __name__)

get_database = None
config_manager = None


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _identity():
    from core.connect.server_key import server_identity
    return server_identity(get_database(), config_manager)


def _pid():
    pid = get_current_profile_id()
    return int(pid) if pid is not None else None


def _view(row):
    return {"id": row["id"], "name": row["name"], "mode": row["mode"], "origin": row["origin"],
            "origin_fingerprint": row["origin_fingerprint"], "claimed": bool(row["claimed"]),
            "playlist_id": row["playlist_id"], "state": row["state"], "track_count": row["track_count"],
            "last_synced_at": row["last_synced_at"], "created_at": row["created_at"]}


def _mine(follow_id):
    pid = _pid()
    if pid is None:
        return None
    return F.get(get_database(), follow_id, profile_id=pid)


def _no(status, words):
    return jsonify({"success": False, "error": "follow", "message": words}), status


def _ask(origin, token, identity=None):
    """(status, the origin's list) from one ask of the origin's door,
    signed when an identity is given. raises F.Unreachable"""
    return F.fetch_tracks(origin, token, identity)


def _answer_for(status, meta):
    """the answer to give for an ask that didn't bring the list back"""
    if status == 404:
        return _no(404, "That link doesn't work from here. It may have ended, "
                        "or another server has claimed it.")
    return _no(502, "That server answered oddly. Try again in a moment.")


def _look(origin, token):
    """(the origin's list) for a link, or the answer to give instead:
    a plain no from the origin, or a couldn't-reach-it"""
    try:
        status, meta = _ask(origin, token)
    except F.Unreachable:
        return None, _no(502, "Couldn't reach that server. Check the link, and that it's up.")
    if status != 200 or meta is None:
        return None, _answer_for(status, meta)
    return meta, None


@bp.route("/api/playlist-follows", methods=["GET"])
@signed_in
@device_playback
def list_follows():
    pid = _pid()
    rows = F.for_profile(get_database(), pid) if pid is not None else []
    return jsonify({"success": True, "follows": [_view(r) for r in rows]})


@bp.route("/api/playlist-follows/preview", methods=["POST"])
@signed_in
def preview_follow():
    body = request.get_json(silent=True) or {}
    origin, token = F.parse_link(body.get("url"))
    if token is None:
        return _no(400, "That doesn't look like a playlist link. Paste the whole link.")
    if origin is None:
        return _no(400, "That's just the code from a link — paste the whole link, "
                        "so we know which server to ask.")
    meta, answer = _look(origin, token)
    if answer is not None:
        return answer
    return jsonify({"success": True, "preview": {"name": meta.get("name") or "", "mode": meta.get("mode"),
                                                 "count": int(meta.get("count") or 0),
                                                 "source": meta.get("source"),
                                                 "origin": origin,
                                                 "origin_fingerprint": meta.get("server")}})


@bp.route("/api/playlist-follows", methods=["POST"])
@signed_in
def create_follow():
    body = request.get_json(silent=True) or {}
    origin, token = F.parse_link(body.get("url"))
    if token is None:
        return _no(400, "That doesn't look like a playlist link. Paste the whole link.")
    if origin is None:
        return _no(400, "That's just the code from a link — paste the whole link, "
                        "so we know which server to ask.")
    db = get_database()
    pid = _pid()
    if pid is None:
        return _no(404, "There's no such follow.")
    key = F.follow_key(origin, token)
    already = F.by_key(db, pid, key)
    if already is not None:
        return jsonify({"success": True, "follow": _view(already)})
    want_claim = bool(body.get("claim"))
    try:
        status, meta = _ask(origin, token)
    except F.Unreachable:
        return _no(502, "Couldn't reach that server. Check the link, and that it's up.")
    claimed = False
    if (status != 200 or meta is None) and want_claim:
        # the door may already be ours: a claim this server holds from an
        # earlier follow answers no unsigned ask, but claiming again is
        # told it holds it, and then the list opens to our signature
        try:
            took, _payload = F.claim_at_origin(origin, token, _identity())
            if took == 200:
                claimed = True
                status, meta = _ask(origin, token, _identity())
        except F.Unreachable:
            return _no(502, "Couldn't reach that server to claim the link. Try again in a moment.")
    if status != 200 or meta is None:
        return _answer_for(status, meta)
    mode = str(meta.get("mode") or "")
    if mode not in ("mirror", "stream"):
        return _no(400, "That link isn't a playlist link.")
    if want_claim and not claimed:
        try:
            status, _payload = F.claim_at_origin(origin, token, _identity())
        except F.Unreachable:
            return _no(502, "Couldn't reach that server to claim the link. Try again in a moment.")
        if status != 200:
            return _no(409, "Another server has already claimed that link, "
                            "so its list isn't ours to follow.")
        claimed = True
    try:
        row = F.add(db, pid, origin=origin, token=token, mode=mode,
                    name=str(meta.get("name") or ""), source=meta.get("source"),
                    origin_fingerprint=meta.get("server"), claimed=claimed, playlist_id=None,
                    follow_key=key, track_count=int(meta.get("count") or 0))
    except sqlite3.IntegrityError:
        # two asks to follow the same link at once (a double-tap is
        # enough): the other ask won the insert, and its follow is the
        # answer to this one too — not a failure to land on
        already = F.by_key(db, pid, key)
        if already is None:
            raise
        return jsonify({"success": True, "follow": _view(already)})
    except RuntimeError:
        # the link's token couldn't be sealed (no encryption key at
        # hand): words a person can act on, and nothing was followed
        return _no(500, "This server couldn't keep that link safe, so nothing was followed.")
    if mode == "mirror":
        outcome, _meta = F.sync(db, row, _identity())
        if outcome == "gone":           # it ended between the look and the follow
            F.remove(db, row["id"])
            return _no(404, "That link doesn't work from here. It may have just ended.")
        row = F.get(db, row["id"])
    return jsonify({"success": True, "follow": _view(row)}), 201


@bp.route("/api/playlist-follows/<int:follow_id>/sync", methods=["POST"])
@signed_in
def sync_follow(follow_id):
    row = _mine(follow_id)
    if row is None:
        return _no(404, "There's no such follow.")
    outcome, _meta = F.sync(get_database(), row, _identity())
    if outcome == "gone":
        F.remove(get_database(), follow_id)
        return jsonify({"success": True, "gone": True})
    return jsonify({"success": True, "follow": _view(F.get(get_database(), follow_id))})


@bp.route("/api/playlist-follows/<int:follow_id>/tracks", methods=["GET"])
@signed_in
@device_playback
def follow_tracks(follow_id):
    """a stream follow's songs, read off the origin as they're asked for"""
    row = _mine(follow_id)
    if row is None:
        return _no(404, "There's no such follow.")
    if row["mode"] != "stream":
        return _no(400, "A mirrored follow lives here as a playlist of its own.")
    token = F.token_of(row)
    if token is None:
        return _no(502, "This follow's link can't be read any more.")
    try:
        status, meta = F.fetch_tracks(row["origin"], token, _identity() if row["claimed"] else None)
    except F.Unreachable:
        F.update(get_database(), follow_id, state="unreachable")
        return _no(502, "Couldn't reach that server just now.")
    if status == 404:
        if row["claimed"] and F.link_alive(row["origin"], token) is not False:
            # the same doubt as sync's: a claimed follow's signed ask can
            # be refused for reasons that aren't an ending, and the
            # browser door — which no claim closes — is the witness
            F.update(get_database(), follow_id, state="unreachable")
            return _no(502, "Couldn't reach that server just now.")
        F.remove(get_database(), follow_id)
        return _no(404, "That link doesn't work any more, so the follow has ended.")
    if status != 200 or meta is None:
        F.update(get_database(), follow_id, state="unreachable")
        return _no(502, "That server answered oddly. Try again in a moment.")
    F.update(get_database(), follow_id, name=meta.get("name") or row["name"], state="ok",
             track_count=int(meta.get("count") or 0), last_synced_at=time.time())
    # the list on the tab is this one, read just now: a visit opened over
    # an older list must not be the thing a pressed position names
    F.drop_visit(follow_id)
    return jsonify({"success": True, "name": meta.get("name") or "", "tracks": meta.get("tracks") or []})


@bp.route("/api/playlist-follows/<int:follow_id>/play/<int:position>", methods=["GET"])
@signed_in
@device_playback
def play_follow(follow_id, position):
    """one song of a stream follow, relayed from the origin as it comes"""
    row = _mine(follow_id)
    if row is None:
        return _no(404, "There's no such follow.")
    if row["mode"] != "stream":
        return _no(400, "A mirrored follow plays from here, not from its origin.")
    try:
        origin, address = F.stream_address(get_database(), row, position)
        resp = F.relay(origin, address, request.headers.get("Range"))
    except F.FollowError as e:
        return _no(e.status, e.words)
    except F.Unreachable:
        return _no(502, "Couldn't reach that server just now.")
    headers = {}
    for name in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
        if resp.headers.get(name):
            headers[name] = resp.headers[name]

    def body():
        try:
            yield from resp.iter_content(64 * 1024)
        finally:
            resp.close()

    return Response(body(), status=resp.status_code, headers=headers)


@bp.route("/api/playlist-follows/<int:follow_id>", methods=["DELETE"])
@signed_in
def remove_follow(follow_id):
    if _mine(follow_id) is None:
        return _no(404, "There's no such follow.")
    F.remove(get_database(), follow_id)
    return jsonify({"success": True})
