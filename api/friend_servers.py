"""friend servers (core/friends/links.py): linking this server with a
friend's.

* the admin's side, Settings > Devices: GET /api/friend-servers, codes, find,
  link, check, unlink.
* the friend's server's side, /api/friend-servers/peer/*: signed by its key
  and answered on the connect port only, where the certificate it pinned is
  the one in front of it.
"""

from __future__ import annotations

import json
import time

from flask import Blueprint, jsonify, request

from core.friends import links as F
from core.friends import merged_library as ML
from core.friends import store as S
from core.friends import wire as W
from core.permissions import public, requires
from core.profile_context import admin_only
from core.security.rate_limit import AttemptLimiter
from core.security.step_up import recent_auth
from utils.logging_config import get_logger

logger = get_logger("api.friend_servers")

bp = Blueprint("friend_servers", __name__)

get_database = None
config_manager = None

_stranger_limiter = AttemptLimiter(max_attempts=10, window_seconds=60)


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _refused(exc: F.LinkError):
    return jsonify({"success": False, "error": exc.words or exc.code, "code": exc.code}), exc.status


def _audit(action, detail=None):
    from api.devices import _audit as write
    write(action, detail=detail)


def _unavailable():
    """linking waits for the service to offer it (DESIGN-CONNECT 12.10)."""
    from core.connect import rendezvous as RV
    if RV.server_links_available():
        return None
    return jsonify({"success": False, "code": "unavailable",
                    "error": "Linking servers isn't available right now."}), 503


# ── the admin ────────────────────────────────────────────────────────────

@bp.route("/api/friend-servers", methods=["GET"])
@admin_only
def list_friends():
    from core.connect import invite_codes as C
    from core.connect import rendezvous as RV
    db, now = get_database(), time.time()
    return jsonify({"success": True, "available": RV.server_links_available(),
                    "fingerprint": F._identity().fingerprint,
                    "friends": [F.view(r, now=now) for r in S.every(db)],
                    "codes": C.live_codes(db, purpose=F.PURPOSE)})


@bp.route("/api/friend-servers/codes", methods=["POST"])
@admin_only
@recent_auth
def create_code():
    """a code for a friend's admin. shown this once; it links one server."""
    from core.connect import invite_codes as C
    from core.connect import rendezvous as RV
    from core.profile_context import get_current_profile_id
    off = _unavailable()
    if off is not None:
        return off
    db = get_database()
    try:
        code, row = C.create(db, F._identity().key, created_by=get_current_profile_id(), note="Friend server",
                             purpose=F.PURPOSE)
    except C.TooManyLive:
        return jsonify({"success": False, "error": f"{C.MAX_LIVE} codes are already waiting. "
                        "Cancel one or let it run out."}), 409
    RV.register_created(row["code_hash"], int(row["seconds_left"]))
    _audit("friend_code_created")
    return jsonify({"success": True, "id": row["id"], "code": C.display(code), "seconds_left": row["seconds_left"],
                    "fingerprint": F._identity().fingerprint}), 201


@bp.route("/api/friend-servers/codes/<int:code_id>", methods=["DELETE"])
@admin_only
def cancel_code(code_id):
    from core.connect import invite_codes as C
    if not C.cancel(get_database(), code_id, purpose=F.PURPOSE):
        return jsonify({"success": False, "error": "Not found, used or already cancelled"}), 404
    return jsonify({"success": True})


@bp.route("/api/friend-servers/find", methods=["POST"])
@admin_only
def find_friend():
    """{code} -> {find_id, fingerprint}: whose code this is, to compare
    before linking. nothing is used up yet."""
    off = _unavailable()
    if off is not None:
        return off
    try:
        found = F.look_for((request.get_json(silent=True) or {}).get("code"))
    except F.LinkError as exc:
        return _refused(exc)
    return jsonify({"success": True, **found})


@bp.route("/api/friend-servers/link", methods=["POST"])
@admin_only
@recent_auth
def link_friend():
    """{find_id}: link with the server just found."""
    try:
        row = F.link((request.get_json(silent=True) or {}).get("find_id"))
    except F.LinkError as exc:
        return _refused(exc)
    _audit("friend_server_linked", detail=row["name"])
    return jsonify({"success": True, "friend": F.view(row)}), 201


@bp.route("/api/friend-servers/<int:friend_id>/check", methods=["POST"])
@admin_only
def check_friend(friend_id):
    """say hello now instead of at the next round."""
    if S.get(get_database(), friend_id) is None:
        return jsonify({"success": False, "error": "Not found"}), 404
    reached = F.contact(friend_id)
    row = S.get(get_database(), friend_id)
    return jsonify({"success": True, "reached": reached, "friend": F.view(row) if row else None})


@bp.route("/api/friend-servers/<int:friend_id>", methods=["DELETE"])
@admin_only
def unlink_friend(friend_id):
    row = S.get(get_database(), friend_id)
    if row is None or not F.unlink(friend_id):
        return jsonify({"success": False, "error": "Not found"}), 404
    _audit("friend_server_unlinked", detail=row["name"])
    return jsonify({"success": True})


@bp.route("/api/friend-servers/<int:friend_id>/share", methods=["GET"])
@admin_only
def friend_share(friend_id):
    """what this friend gets from here, and the libraries there are to give"""
    from core.friends import sharing
    from core.player import libraries as libs
    from database.player_database import get_player_database
    row = S.get(get_database(), friend_id)
    if row is None:
        return jsonify({"success": False, "error": "Not found"}), 404
    every = [{"id": lib["id"], "kind": lib["kind"], "name": lib["name"]}
             for lib in libs.libraries(get_player_database()) if lib["kind"] in ("movie", "show")]
    return jsonify({"success": True, "share": sharing.share_of(get_database(), row["lookup_id"]),
                    "libraries": every, "ages": list(sharing.AGES)})


@bp.route("/api/friend-servers/<int:friend_id>/share", methods=["PUT"])
@admin_only
def friend_share_save(friend_id):
    """{libraries, music, max_rating, max_kbps, streams}: in place at the friend's next request"""
    from core.friends import sharing
    from core.player import libraries as libs
    from database.player_database import get_player_database
    db = get_database()
    row = S.get(db, friend_id)
    if row is None or row["state"] != S.LINKED:
        return jsonify({"success": False, "error": "Not found"}), 404
    try:
        share = sharing.clean(request.get_json(silent=True), libs.libraries(get_player_database()))
    except sharing.ShareError as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    sharing.save_share(db, row["lookup_id"], share)
    _audit("friend_server_share", detail=f"{row['name']}: {len(share['libraries'])} libraries"
                                        + (", music" if share["music"] else ""))
    return jsonify({"success": True, "share": share})


# ── the friend's server ──────────────────────────────────────────────────

def _peer(answer):
    """one signed request from another server: the connect port only, a size
    limit, and an address that keeps failing has to wait."""
    from core.connect.rendezvous import CONNECT_ENVIRON_KEY
    if not request.environ.get(CONNECT_ENVIRON_KEY):
        return jsonify({"ok": False, "error": "not_found"}), 404
    ip, now = request.remote_addr or "unknown", time.time()
    locked, retry = _stranger_limiter.is_locked(ip, now)
    if locked:
        return jsonify({"ok": False, "error": "rate_limited"}), 429, {"Retry-After": str(retry)}
    if request.content_length is None or request.content_length > W.MAX_BODY:
        return jsonify({"ok": False, "error": "bad_request"}), 413
    body = request.get_data(cache=False)
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        _stranger_limiter.record_failure(ip, now)
        return jsonify({"ok": False, "error": "bad_request"}), 400
    try:
        return jsonify(answer(request.headers, body, data) or {"ok": True})
    except F.LinkError as exc:
        _stranger_limiter.record_failure(ip, now)
        return jsonify({"ok": False, "error": exc.code}), exc.status


@bp.route("/api/friend-servers/peer/link", methods=["POST"])
@public
def peer_link():
    """a friend's server with a code this admin made. the answer is this
    server's name, addresses and the secret that finds it again."""
    def answer(headers, body, data):
        out = F.accept(headers, body, data)
        try:
            from api.profile_admin import audit
            audit("friend_server_linked", None, None, F.clean_name(data.get("name"), headers.get("X-Server-Id")),
                  actor=(None, "a friend's server", False))
        except Exception:  # noqa: BLE001 - the log never fails the link
            logger.debug("friend link audit failed", exc_info=True)
        return out
    return _peer(answer)


@bp.route("/api/friend-servers/peer/contact", methods=["POST"])
@public
def peer_contact():
    return _peer(F.hello_from)


@bp.route("/api/friend-servers/peer/unlink", methods=["POST"])
@public
def peer_unlink():
    return _peer(lambda headers, body, _data: F.unlinked_by(headers, body))


# ── merged friend libraries mode (Phase 4.1) ─────────────────────────────

@bp.route("/api/friend-servers/<int:friend_id>/merge-music", methods=["POST"])
@admin_only
def set_friend_merge_music(friend_id: int):
    """Per-friend opt-in toggle to merge a friend's music into local library search."""
    body = request.get_json(silent=True) or {}
    enabled = bool(body.get("merge_music", False))
    result = ML.set_merge_music(get_database(), friend_id, enabled)
    _audit("friend_server_merge_music", detail=f"link={friend_id} merge_music={enabled}")
    return jsonify({"success": True, **result})


@bp.route("/api/friend-servers/merged/search", methods=["GET"])
@requires("music.access")
def search_merged_friend_music():
    """Search merged opted-in friend library tracks (local-wins deduplication)."""
    q = (request.args.get("q") or "").strip()
    include_unavailable = request.args.get("include_unavailable", "0") in ("1", "true")
    try:
        limit = int(request.args.get("limit", 50))
    except (TypeError, ValueError):
        limit = 50
    items = ML.merged_search(
        get_database(),
        local_tracks=(),
        query=q,
        include_unavailable=include_unavailable,
        limit=limit,
    )
    return jsonify({"success": True, "query": q, "count": len(items), "items": items})
