"""a friend's place, for the people here: ``/api/friends/<id>/api/...``
(core/friends/place.py)."""

from __future__ import annotations

import json
import time

from flask import Blueprint, Response, jsonify, request, stream_with_context

from core.connect.device_access import device_playback
from core.friends import place as P
from core.friends import sharing as SH
from core.friends import store as S
from core.friends import wire as W
from core.permissions import public, signed_in
from core.profile_context import admin_only, get_current_profile_id
from utils.logging_config import get_logger

logger = get_logger("api.friend_place")

bp = Blueprint("friend_place", __name__)

get_database = None
config_manager = None
SHOW_NAMES_KEY = "friends.tell_who_watches"


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _pid():
    pid = get_current_profile_id()
    return int(pid) if pid is not None else None


# ── where you can go ─────────────────────────────────────────────────────

@bp.route("/api/friends", methods=["GET"])
@signed_in
@device_playback
def my_friends():
    """the friends' places this profile may visit, for the server switcher"""
    from core.friends.links import view
    now = time.time()
    places = []
    for row in P.visible_to(get_database(), _pid()):
        seen = view(row, now=now)
        places.append({"id": row["id"], "name": row["name"], "online": seen["online"],
                       "base": f"/api/friends/{row['id']}"})
    return jsonify({"success": True, "friends": places})


@bp.route("/api/friend-servers/<int:friend_id>/visitors", methods=["GET"])
@admin_only
def friend_visitors(friend_id):
    db = get_database()
    if S.get(db, friend_id) is None:
        return jsonify({"success": False, "error": "Not found"}), 404
    from core.guest import is_guest
    people = [{"id": p["id"], "name": p["name"], "is_admin": bool(p.get("is_admin"))}
              for p in db.get_all_profiles() if not is_guest(p["id"])]
    return jsonify({"success": True, "profiles": people, "visitors": sorted(P.visitors(db, friend_id)),
                    "tell_names": bool(config_manager.get(SHOW_NAMES_KEY, True))})


@bp.route("/api/friend-servers/<int:friend_id>/visitors", methods=["PUT"])
@admin_only
def friend_visitors_save(friend_id):
    """{profiles: [ids], tell_names?}: who here sees this friend's place"""
    db = get_database()
    if S.get(db, friend_id) is None:
        return jsonify({"success": False, "error": "Not found"}), 404
    body = request.get_json(silent=True) or {}
    known = {p["id"] for p in db.get_all_profiles()}
    try:
        wanted = [int(p) for p in body.get("profiles") or []]
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "profiles is a list of ids"}), 400
    if not set(wanted) <= known:
        return jsonify({"success": False, "error": "One of those people isn't here any more."}), 400
    P.set_visitors(db, friend_id, wanted)
    if "tell_names" in body:
        config_manager.set(SHOW_NAMES_KEY, bool(body["tell_names"]))
    return jsonify({"success": True, "visitors": sorted(P.visitors(db, friend_id))})


# ── a visit ──────────────────────────────────────────────────────────────

def _nowhere():
    return jsonify({"success": False, "error": "not_found"}), 404


@bp.route("/api/friends/<int:friend_id>/<path:rest>", methods=["GET", "HEAD", "POST", "PUT", "DELETE"])
@signed_in
@device_playback
def visit(friend_id, rest):
    """the friend's routes fetched from it, where you are in its titles kept here"""
    db = get_database()
    row = P.may_visit(db, _pid(), friend_id)
    if row is None:
        return _nowhere()
    path = "/" + rest
    if path in P.KEPT:
        return _kept(row, path)
    if request.method not in ("GET", "HEAD") or not _shared(path):
        return _nowhere()
    return _theirs(row, path)


@bp.route("/api/friends/<int:friend_id>/api/player/token-<path:rest>", methods=["GET", "HEAD"])
@public
def visit_by_token(friend_id, rest):
    """a player that sends no headers (roku's video node) plays from the signed
    address the friend handed out: its ?ct= token, scoped to one title and
    expiring, is the credential, as it is for this server's own titles. the
    friend checks it; nothing here is opened without one"""
    row = S.get(get_database(), friend_id)
    path = "/api/player/token-" + rest
    if row is None or row["state"] != S.LINKED or not request.args.get("ct") or not _shared(path):
        return _nowhere()
    return _theirs(row, path)


def _shared(path: str) -> bool:
    from flask import current_app
    try:
        rule, _args = current_app.url_map.bind("localhost").match(path, method="GET", return_rule=True)
    except Exception:  # noqa: BLE001 - no such route here either
        return False
    return rule.rule in SH.ROUTES


def _theirs(row, path: str):
    from core.connect.server_key import server_identity
    query = request.query_string.decode("latin-1")
    full = path + (f"?{query}" if query else "")
    pid = _pid()
    profile = get_database().get_profile(pid) if pid is not None else None
    ask = {"X-Friend-Viewer": P.viewer_name(profile, tell=bool(config_manager.get(SHOW_NAMES_KEY, True))),
           "Accept": request.headers.get("Accept", "*/*")}
    if request.headers.get("Range"):
        ask["Range"] = request.headers["Range"]
    try:
        resp, used = W.fetch(server_identity(get_database(), config_manager), to_id=row["lookup_id"],
                             addresses=row["addresses"], pin=row["cert_fingerprint"], path=full, headers=ask)
    except W.Unreachable as exc:
        logger.info("friend %s didn't answer for %s: %s", row["lookup_id"][:12], path, exc)
        return jsonify({"success": False, "error": "friend_offline",
                        "message": f"{row['name']} isn't answering right now."}), 502
    _first(row, used)
    headers = {k: v for k, v in resp.headers.items() if k.lower() in P.PASS_HEADERS}

    def body():
        try:
            for chunk in resp.stream(256 * 1024):
                yield chunk
        finally:
            resp.release_conn()
    return Response(stream_with_context(body()), status=resp.status, headers=headers)


def _first(row, used: str) -> None:
    """the address that answered goes first next time"""
    if row["addresses"] and row["addresses"][0] != used and used in row["addresses"]:
        S.update(get_database(), row["id"], addresses=[used] + [a for a in row["addresses"] if a != used])


# ── kept here, under the friend's own item types ─────────────────────────

def _kept(row, path: str):
    """where you are in the friend's titles: this server's progress table,
    under f3_movie for its movies, so it never mixes with this server's own
    and the friend never hears of it. no media server and no social feed are
    told: they know only this server's titles"""
    from core.player import progress as PR
    from database.player_database import get_player_database
    fid, pid, db = row["id"], _pid(), get_player_database()
    body = request.get_json(silent=True) if request.method != "GET" else None
    body = body if isinstance(body, dict) else {}
    args = request.args

    def kt(value):
        return P.kept_type(fid, value)
    try:
        if path == "/api/player/progress" and request.method == "GET":
            out = {"progress": PR.get(db, pid, kt(args.get("item_type")), args.get("item_id"))}
        elif path == "/api/player/progress" and request.method == "PUT":
            finished = body.get("finished")
            out = {"progress": PR.save(db, pid, kt(body.get("item_type")), body.get("item_id"),
                                       body.get("position_seconds"), body.get("duration_seconds"),
                                       finished=finished if isinstance(finished, bool) else None,
                                       meta=body.get("meta"))}
        elif path == "/api/player/progress" and request.method == "DELETE":
            kind, iid = kt(args.get("item_type")), args.get("item_id")
            if args.get("dismiss") == "1":
                PR.dismiss(db, pid, kind, iid)
                out = {"removed": True, "dismissed": True}
            else:
                out = {"removed": PR.remove(db, pid, kind, iid)}
        elif path == "/api/player/progress/lookup" and request.method == "POST":
            out = {"progress": PR.lookup(db, pid, kt(body.get("item_type")), body.get("item_ids"))}
        elif path == "/api/player/progress/finish" and request.method == "POST":
            out = {"progress": PR.finish(db, pid, kt(body.get("item_type")), body.get("item_id"),
                                         body.get("duration_seconds"), meta=body.get("meta")), "watched": True}
        elif path == "/api/player/continue" and request.method == "GET":
            wanted = [t for t in (args.get("item_type") or "movie,episode").split(",") if t.strip()]
            out = {"items": PR.continue_list(db, pid, [kt(t) for t in wanted], args.get("limit"))}
        elif path == "/api/player/watched" and request.method == "GET":
            out = {"item_type": args.get("item_type"), "ids": PR.finished_ids(db, pid, kt(args.get("item_type")))}
        elif path == "/api/player/watched" and request.method == "POST":
            ids = body.get("item_ids") or ([body["item_id"]] if body.get("item_id") is not None else [])
            out = {"count": PR.mark_many(db, pid, kt(body.get("item_type")), ids, body.get("watched", True) is not False)}
        else:
            return _nowhere()
    except PR.ProgressError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    return jsonify({"success": True, **_their_types(out, fid)})


def _their_types(value, fid):
    if isinstance(value, dict):
        out = {k: _their_types(v, fid) for k, v in value.items()}
        if isinstance(out.get("item_type"), str):
            out["item_type"] = P.their_type(out["item_type"], fid) or out["item_type"]
        return out
    if isinstance(value, list):
        return [_their_types(v, fid) for v in value]
    return value
