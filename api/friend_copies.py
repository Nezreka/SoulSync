"""copies between two friends' servers.

* going out (core/friends/copies_out.py): what a friend may take, its asks and
  the bytes, /api/player/copy/* and /api/friend-servers/peer/copies, and the
  admin's yes or no on the Requests page, /api/friend-copies.
* coming in (core/friends/copies_in.py): a title picked on a friend's page and
  searching a friend for the wishlist, /api/friend-servers/<id>/copies.
"""

from __future__ import annotations

import mimetypes
import re
import time

from flask import Blueprint, Response, jsonify, request, stream_with_context

from core.connect.device_access import device_playback
from core.friends import copies_in as IN
from core.friends import copies_out as OUT
from core.friends import sharing as SH
from core.friends import shelf as SHELF
from core.friends import store as S
from core.friends import wire as W
from core.permissions import public, signed_in
from core.profile_context import admin_only
from utils.logging_config import get_logger

logger = get_logger("api.friend_copies")

bp = Blueprint("friend_copies", __name__)

get_database = None


def configure(*, get_database):
    globals()["get_database"] = get_database


def create_blueprint():
    return bp


def _no(status: int, code: str, words: str = "", wait: float = 0):
    out = jsonify({"success": False, "error": code, **({"message": words} if words else {}),
                   **({"wait": round(wait)} if wait else {})})
    return (out, status, {"Retry-After": str(max(1, round(wait)))}) if wait else (out, status)


# ── a friend's server ────────────────────────────────────────────────────

@bp.route("/api/player/copy/shelf/<kind>", methods=["GET"])
@signed_in
@device_playback
def copy_shelf(kind):
    """a page of what the friend may copy (?after= the last id it has), or
    'about': whether it may at all, and what there is"""
    friend = SH.current()
    if friend is None:
        return _no(404, "not_found")
    mode = OUT.mode_of(friend["share"])
    if mode == OUT.OFF:
        return _no(403, "no_copies")
    from core.permissions import can
    kinds = [k for k, row in (("movie", "movies.access"), ("episode", "tv.access"), ("track", "music.access"))
             if can(None, row)]
    if kind == "about":
        return jsonify({"success": True, "copies": mode, "kinds": kinds})
    if request.args.get("of"):
        # ?of=<id>[&season=]: a whole show, season or album, or one title
        try:
            season = request.args.get("season")
            got = OUT.shelf_of(kind, int(request.args["of"]), int(season) if season not in (None, "") else None)
        except ValueError:
            return _no(400, "bad_request")
        return jsonify({"success": True, **got, "copies": mode})
    if kind not in kinds:
        return _no(404, "not_found")
    try:
        after = int(request.args.get("after") or 0)
    except ValueError:
        return _no(400, "bad_request")
    return jsonify({"success": True, **OUT.shelf(kind, after)})


def _asked_range(header, size: int):
    """(start, end) of one bytes= range; None when it isn't satisfiable"""
    m = re.fullmatch(r"bytes=(\d+)-(\d*)", str(header or "").strip())
    if not m:
        return 0, size - 1
    start, end = int(m.group(1)), int(m.group(2)) if m.group(2) else size - 1
    return (start, min(end, size - 1)) if start < size and start <= end else None


@bp.route("/api/player/copy/file/<copy_id>", methods=["GET"])
@signed_in
@device_playback
def copy_file(copy_id):
    """the bytes of a copy the admin said yes to, at watching speed"""
    import os
    friend, db = SH.current(), get_database()
    copy = OUT.get(db, copy_id) if friend else None
    if copy is None or copy["lookup_id"] != friend["lookup_id"]:
        return _no(404, "gone")
    if OUT.mode_of(friend["share"]) == OUT.OFF:
        return _no(403, "no_copies")
    if copy["state"] == OUT.ASKED:
        return _no(409, "waiting", wait=120)
    if copy["state"] != OUT.ALLOWED:
        return _no(403, "refused")
    # the share may have changed since the yes: looked up again, as the friend
    item = OUT.one(copy["kind"], copy["item_id"])
    path = _path_of(copy["kind"], item) if item else None
    if path is None:
        return _no(404, "gone")
    try:
        stat = os.stat(path)
    except OSError:
        return _no(503, "unreadable", wait=600)
    tag = f'"{stat.st_size:x}-{int(stat.st_mtime):x}"'
    span = _asked_range(request.headers.get("Range"), stat.st_size)
    if span is None or stat.st_size <= 0:
        return Response(status=416, headers={"Content-Range": f"bytes */{stat.st_size}", "ETag": tag})
    # another file since the first half: from the start again
    if request.headers.get("If-Range") and request.headers["If-Range"] != tag:
        span = (0, stat.st_size - 1)
    try:
        OUT.admit(db, copy, friend["share"])
    except OUT.Busy as exc:
        return _no(429, exc.code, wait=exc.wait)
    start, end = span
    headers = {"Content-Length": str(end - start + 1), "Accept-Ranges": "bytes", "ETag": tag,
               "Cache-Control": "no-store"}
    if start or end < stat.st_size - 1:
        headers["Content-Range"] = f"bytes {start}-{end}/{stat.st_size}"
    want = OUT.play_kbps(copy["kind"], stat.st_size, item.get("seconds"))
    return Response(stream_with_context(OUT.send(db, copy, path, start, end, want)),
                    status=206 if "Content-Range" in headers else 200, headers=headers,
                    content_type=mimetypes.guess_type(path)[0] or "application/octet-stream")


def _path_of(kind: str, item):
    stored = item["file"]["path"]
    if kind == "track":
        from core.library.path_resolver import resolve_library_file_path
        from core.settings import config_manager
        return resolve_library_file_path(stored, config_manager=config_manager)
    from api.video import get_video_db
    from core.video.path_resolver import resolve_video_file_path, video_base_dirs
    return resolve_video_file_path(stored, video_base_dirs(get_video_db()), size_bytes=item["file"]["size"])


@bp.route("/api/friend-servers/peer/copies", methods=["POST"])
@public
def peer_copies():
    """{want?: [{kind, id}], check?: [copy ids], done?: [copy ids]}: ask for
    copies, hear where they stand, say which are finished or not wanted"""
    from api.friend_servers import _peer
    from core.friends import links as F

    def answer(headers, body, data):
        from flask import g

        from database.player_database import get_player_database
        db = get_database()
        row = F.signed_friend(headers, "/api/friend-servers/peer/copies", body)
        done = data.get("done") if isinstance(data.get("done"), list) else []
        if done:
            OUT.finished(db, row, done)
        out = {"ok": True}
        try:
            row, share, hidden, perms = SH.rights(row, player_db=get_player_database(), db=db)
            if OUT.mode_of(share) == OUT.OFF:
                raise SH.Turned(403, "no_copies")
        except SH.Turned as exc:
            return {**out, "copies": OUT.OFF, "why": exc.code}
        SH.become(g, row, share, hidden, perms)
        out["copies"] = OUT.mode_of(share)
        if isinstance(data.get("want"), list):
            out["want"] = OUT.want(db, row, share, data["want"])
        if isinstance(data.get("check"), list):
            out["check"] = OUT.states(db, row, data["check"])
        return out
    return _peer(answer)


# ── the admin here: copies going out ─────────────────────────────────────

def _me() -> str:
    from core.profile_context import get_current_profile_id
    profile = get_database().get_profile(get_current_profile_id()) or {}
    return str(profile.get("name") or "")


@bp.route("/api/friend-copies", methods=["GET"])
@admin_only
def copies_out():
    """the Requests page: friends' asks, what is going out, what was"""
    return jsonify({"success": True, **OUT.listing(get_database())})


@bp.route("/api/friend-copies/decide", methods=["POST"])
@admin_only
def copies_decide():
    """{ids, allow}"""
    body = request.get_json(silent=True) or {}
    ids = body.get("ids")
    if not isinstance(ids, list) or not ids or not isinstance(body.get("allow"), bool):
        return _no(400, "bad_request", "Say which ones, and yes or no.")
    n = OUT.decide(get_database(), ids[:500], body["allow"], by=_me())
    return jsonify({"success": True, "changed": n})


@bp.route("/api/friend-copies/<copy_id>/stop", methods=["POST"])
@admin_only
def copies_stop(copy_id):
    if not OUT.stop(get_database(), copy_id, by=_me()):
        return _no(404, "not_found", "That copy isn't running.")
    return jsonify({"success": True})


@bp.route("/api/friend-servers/copy-limits", methods=["GET"])
@admin_only
def copy_limits():
    return jsonify({"success": True, **OUT.limits()})


@bp.route("/api/friend-servers/copy-limits", methods=["PUT"])
@admin_only
def copy_limits_save():
    """{total_kbps?, at_once?}: every friend together"""
    try:
        return jsonify({"success": True, **OUT.set_limits(request.get_json(silent=True) or {})})
    except ValueError as exc:
        return _no(400, "bad_request", str(exc))


# ── the admin here: copies coming in ─────────────────────────────────────

def _friend_or_none(friend_id):
    row = S.get(get_database(), friend_id)
    return row if row is not None and row["state"] == S.LINKED else None


def _turned(exc):
    return _no(502 if exc.code in ("offline", "out_of_date") else 409, exc.code, exc.message)


_about: dict = {}


def _admin_here() -> bool:
    """an admin's browser, or a phone or tv paired to an admin's profile"""
    from api.player import _is_player_admin
    return _is_player_admin()


@bp.route("/api/friend-servers/<int:friend_id>/copies", methods=["GET"])
@signed_in
@device_playback
def friend_copying(friend_id):
    """may titles be copied from this friend: {copies: off|ask|auto, kinds},
    and does our wishlist search it. asked of the friend, kept ten minutes.
    an admin's, on their phone and tv too: the button on a friend's titles"""
    if not _admin_here():
        return _no(403, "admin_only", "Only an admin can copy from a friend.")
    row = _friend_or_none(friend_id)
    if row is None:
        return _no(404, "not_found")
    kept = _about.get(friend_id)
    if kept is None or time.monotonic() - kept[0] > 600 or request.args.get("fresh"):
        try:
            said = SHELF.ask(row, SHELF.PATH + "about")
            answer = {"copies": said.get("copies") if said.get("copies") in ("ask", "auto") else "off",
                      "kinds": [k for k in SHELF.KINDS if k in (said.get("kinds") or [])]}
        except SHELF.Refused:
            answer = {"copies": "off", "kinds": []}
        except W.Unreachable:
            return _no(502, "friend_offline", f"{row['name']} isn't answering right now.")
        kept = _about[friend_id] = (time.monotonic(), answer)
    return jsonify({"success": True, **kept[1], "auto": SHELF.settings(get_database(), friend_id)["auto"]})


@bp.route("/api/friend-servers/<int:friend_id>/search", methods=["PUT"])
@admin_only
def friend_search(friend_id):
    """{auto: bool}: search this friend for what is on the wishlist"""
    on = (request.get_json(silent=True) or {}).get("auto")
    if _friend_or_none(friend_id) is None:
        return _no(404, "not_found")
    if not isinstance(on, bool):
        return _no(400, "bad_request")
    SHELF.set_auto(get_database(), friend_id, on)
    IN.wake()
    return jsonify({"success": True, "auto": on})


@bp.route("/api/friend-servers/<int:friend_id>/copies", methods=["POST"])
@signed_in
@device_playback
def friend_copy(friend_id):
    """{kind: movie|episode|track|show|album, id, season?}: copy it to this
    library. what is here already is left out. {asked, started, have}. an
    admin's, like the route above"""
    if not _admin_here():
        return _no(403, "admin_only", "Only an admin can copy from a friend.")
    row, body = _friend_or_none(friend_id), request.get_json(silent=True) or {}
    if row is None:
        return _no(404, "not_found")
    what, ident, season = body.get("kind"), body.get("id"), body.get("season")
    if what not in ("movie", "episode", "track", "show", "album") or not str(ident or "").isdigit() \
            or not (season is None or isinstance(season, int)):
        return _no(400, "bad_request")
    from core.friends.copies_filing import already_here
    try:
        path = f"{SHELF.PATH}{what}?of={int(ident)}" + (f"&season={season}" if season is not None else "")
        got = SHELF.ask(row, path)
    except W.Unreachable:
        return _no(502, "friend_offline", f"{row['name']} isn't answering right now.")
    except SHELF.Refused as exc:
        return _no(409, "off", f"{row['name']} doesn't let you copy right now." if exc.code == "no_copies"
                   else f"{row['name']} doesn't have it any more.")
    kind, rows = got.get("kind"), [r for r in got.get("rows") or [] if isinstance(r, dict) and r.get("id")]
    if kind not in SHELF.KINDS or not rows:
        return _no(404, "gone", f"{row['name']} doesn't have it any more.")
    have = already_here(kind, rows)
    wanted = [r["id"] for r in rows if r["id"] not in have]
    if not wanted:
        return jsonify({"success": True, "asked": 0, "started": 0, "refused": 0, "have": len(have)})
    try:
        pulls = IN.request(get_database(), friend_id, kind, wanted, by=_me() or "admin")
    except IN.Turned as exc:
        return _turned(exc)
    states = [p["state"] for p in pulls]
    return jsonify({"success": True, "asked": states.count(IN.ASKED), "refused": states.count(IN.REFUSED),
                    "started": sum(s in (IN.READY, *IN.MOVING) for s in states), "have": len(have)})


@bp.route("/api/friend-copies/in", methods=["GET"])
@admin_only
def copies_in():
    """copies asked for here: {waiting, going, past}"""
    return jsonify({"success": True, **IN.listing(get_database())})


@bp.route("/api/friend-copies/in/<ref>/cancel", methods=["POST"])
@admin_only
def copies_in_cancel(ref):
    if not IN.cancel(ref, db=get_database()):
        return _no(404, "not_found")
    return jsonify({"success": True})
