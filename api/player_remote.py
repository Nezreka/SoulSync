"""play on (/api/player/remote/*): a phone drives another SoulSync screen.

a screen waits on ``/inbox`` while its app is open (a long poll, the device's
own token); a phone lists the screens it may drive (``/targets``: the same
profile's, or every one for an admin) and sends one a command
(``/<device_id>/command``). what a screen is playing comes from its presence
beats. see core/player/remote.py.

a browser drives another of the same profile's the same way (``/browsers``):
what plays in its other tabs and computers, their queue, and orders for them.
nobody else's, admins included. see core/player/browsers.py.
"""

from __future__ import annotations

import time

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_playback
from core.permissions import self_only
from core.player import remote
from utils.logging_config import get_logger

logger = get_logger("player_remote")

bp = Blueprint("player_remote", __name__)


def create_blueprint():
    return bp


def _db():
    from database.music_database import get_database
    return get_database()


def _me():
    pid = getattr(g, "profile_id", None)
    return (int(pid) if pid is not None else None), bool(getattr(g, "is_admin", False))


def _my_device_id():
    dev = getattr(g, "device", None) or {}
    return str(dev["id"]) if dev.get("id") is not None else None


def _may_drive(row, pid, is_admin) -> bool:
    if not row or row.get("revoked_at"):
        return False
    return is_admin or (row.get("profile_id") is not None and int(row["profile_id"]) == pid)


def _now_playing(device_id: str, now: float):
    """the newest presence beat this screen sent, if it's still fresh"""
    from core.player import presence
    best = None
    for s in presence.everyone(now=now):
        if str(getattr(s, "device_id", "") or "") != device_id:
            continue
        if best is None or s.seen > best.seen:
            best = s
    if best is None:
        return None
    meta = getattr(best, "meta", None) or {}
    position = float(best.position or 0.0)
    if best.playing:
        position += max(0.0, now - best.seen)
    if best.duration:
        position = min(position, float(best.duration))
    return {
        "item_type": best.item_type, "item_id": str(best.item_id),
        "title": meta.get("title") or "", "subtitle": meta.get("subtitle"),
        "artwork": meta.get("artwork"), "parent_id": meta.get("parent_id"),
        "position": position, "duration": best.duration, "playing": bool(best.playing),
    }


@bp.route("/api/player/remote/targets", methods=["GET"])
@device_playback
@self_only
def remote_targets():
    """the screens this profile may drive: online ones first, what each plays"""
    pid, is_admin = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    from core.connect import device_tokens as T
    mine = _my_device_id()
    now = time.time()
    out = []
    for row in T.list_devices(_db(), now=now):
        did = str(row.get("id"))
        if did == mine or not _may_drive(row, pid, is_admin):
            continue
        if not remote.online(did, now=now):
            continue
        out.append({"device_id": did, "name": row.get("name") or "", "platform": row.get("platform"),
                    "is_tv": True, "online": True, "now": _now_playing(did, now)})
    return jsonify({"success": True, "targets": out})


@bp.route("/api/player/remote/inbox", methods=["GET"])
@device_playback
@self_only
def remote_inbox():
    """this screen's long poll for commands (a paired device only)"""
    did = _my_device_id()
    if did is None:
        return jsonify({"success": False, "error": "device_only",
                        "message": "Only a paired screen has an inbox."}), 403
    try:
        wait = float(request.args.get("wait", remote.MAX_WAIT))
    except (TypeError, ValueError):
        wait = remote.MAX_WAIT
    return jsonify({"success": True, "commands": remote.wait(did, wait)})


@bp.route("/api/player/remote/<device_id>/command", methods=["POST"])
@device_playback
@self_only
def remote_command(device_id):
    """{action, args}: drive one of this profile's screens"""
    pid, is_admin = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    from core.connect import device_tokens as T
    try:
        row = T.get(_db(), int(device_id))
    except (TypeError, ValueError):
        row = None
    # a screen this profile may not drive reads as not there at all
    if not _may_drive(row, pid, is_admin) or not remote.online(str(device_id)):
        return jsonify({"success": False, "error": "not_found",
                        "message": "That screen isn't available."}), 404
    body = request.get_json(silent=True) or {}
    try:
        cmd = remote.send(str(device_id), str(body.get("action") or ""), body.get("args"))
    except remote.RemoteError as e:
        return jsonify({"success": False, "error": "bad_command", "message": str(e)}), 400
    return jsonify({"success": True, "command": cmd})


# ── your other browsers ──────────────────────────────────────────────────

def _not_there():
    return jsonify({"success": False, "error": "not_found",
                    "message": "That browser isn't playing any more."}), 404


@bp.route("/api/player/remote/browsers", methods=["GET"])
@device_playback
@self_only
def remote_browsers():
    """?session=, ?key=: this profile's browsers with something playing or
    paused, without the one that asks. ``key`` marks tabs of the same browser"""
    from core.player import browsers
    pid, _ = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    return jsonify({"success": True, "browsers": browsers.listing(
        pid, mine=request.args.get("session") or "", key=request.args.get("key") or "")})


@bp.route("/api/player/remote/browsers/<session>", methods=["GET"])
@device_playback
@self_only
def remote_browser(session):
    """one of them with its queue; ``queue`` is null until it said what's in it"""
    from core.player import browsers
    pid, _ = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    try:
        return jsonify({"success": True, "browser": browsers.look(
            pid, session, key=request.args.get("key") or "")})
    except browsers.NotThere:
        return _not_there()


@bp.route("/api/player/remote/browsers/<session>/command", methods=["POST"])
@device_playback
@self_only
def remote_browser_command(session):
    """{action, args}: play, pause, toggle, next, prev, stop, seek {ms},
    volume {percent}, jump {index, item_id}"""
    from core.player import browsers
    pid, _ = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    body = request.get_json(silent=True) or {}
    try:
        cmd = browsers.tell(pid, session, str(body.get("action") or ""), body.get("args"))
    except browsers.NotThere:
        return _not_there()
    except remote.RemoteError as e:
        return jsonify({"success": False, "error": "bad_command", "message": str(e)}), 400
    return jsonify({"success": True, "command": cmd})


@bp.route("/api/player/remote/browsers/<session>/orders", methods=["GET"])
@self_only
def remote_browser_orders(session):
    """the browser itself, nudged: what it was told to do. each comes once"""
    from core.player import browsers
    pid, _ = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    try:
        return jsonify({"success": True, "orders": browsers.orders(pid, session)})
    except browsers.NotThere:
        return _not_there()


@bp.route("/api/player/remote/browsers/<session>/queue", methods=["PUT"])
@self_only
def remote_browser_queue(session):
    """the browser itself: {items, index, first, total, fixed}, while somebody
    looks at its queue"""
    from core.player import browsers
    pid, _ = _me()
    if pid is None:
        return jsonify({"success": False, "error": "signed_out"}), 401
    try:
        browsers.say(pid, session, request.get_json(silent=True))
    except browsers.NotThere:
        return _not_there()
    except ValueError as e:
        return jsonify({"success": False, "error": "bad_queue", "message": str(e)}), 400
    return jsonify({"success": True})
