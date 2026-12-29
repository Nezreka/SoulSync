"""Game Issues API: the music and video /issues contract, games-scoped.

Any profile with Games reports a problem with a game and sees, follows and
withdraws its own; an admin or a moderator (requests.moderate) sees them
all with the reporter's name, answers and resolves them. The lifecycle,
threads and rules are the shared ones (core/issues/service.py); the game's
state when it was reported is kept with the report.
"""

from __future__ import annotations

from flask import g, jsonify, request

from core.issues import service as issue_service
from core.issues.activity import fix_action
from core.issues.messages import text as _message
from core.permissions import signed_in
from utils.logging_config import get_logger

logger = get_logger("games_api.issues")

ENTITY_TYPES = ("game",)

# category -> label. games have one kind of item, so every one applies
CATEGORIES = {
    "wont_start": "Won't start or a black screen",
    "controls": "The controller or buttons don't work",
    "performance": "Slow, stutters or the sound is out of sync",
    "graphics": "Graphics glitches",
    "saves": "Saves or Instant Resume don't work",
    "wrong_game": "Wrong game, region or version",
    "discs": "Missing or wrong discs",
    "wrong_metadata": "Wrong details or artwork",
    "other": "Something else",
}


def _err(key, fallback, **params):
    """An API error in the request's language."""
    return _message("issues.server.errors." + key, fallback, **params)


def _is_admin() -> bool:
    return bool(getattr(g, "is_admin", getattr(g, "profile_id", 1) == 1))


def _manages() -> bool:
    """an admin, or a moderator: answers and tidies everyone's issues"""
    if _is_admin():
        return True
    try:
        from core import permissions as P
        ctx = {"is_admin": False, "perms": getattr(g, "perms", None) or {}}
        return bool(P.can(ctx, "requests.moderate"))
    except Exception:  # noqa: BLE001 - can't tell: not a moderator
        logger.debug("moderator check failed", exc_info=True)
        return False


def _pid() -> int:
    return int(getattr(g, "profile_id", 1) or 1)


def _notify(profile_id, message, kind="info"):
    from core.profile_notify import notify_profile
    notify_profile(profile_id, message, kind, link="games-issues")


def _store():
    from . import get_games_library
    return get_games_library().db.issues


def _side():
    db = _store()

    def create(pid, entity_type, entity_id, category, title, description, snapshot, priority, name):
        return db.create_issue(pid, entity_type, entity_id, category, title, description=description,
                               snapshot_data=snapshot, priority=priority, reporter_name=name or None)

    return issue_service.IssueSide(get=db.get_issue, create=create, update=db.update_issue,
                                   store=db.issue_threads, notify=_notify, categories=tuple(CATEGORIES),
                                   strip_reporter_for_members=True, side="games")


def _snapshot(game_id) -> dict:
    """the game when it was reported: enough to see what was reported even
    after it's replaced or removed"""
    try:
        from . import get_games_library
        lib = get_games_library()
        d = lib.game_detail(int(game_id)) or {}
        files = [r.get("owned_file") for r in d.get("roms") or [] if r.get("owned_file")]
        return {
            "name": d.get("name"), "system": d.get("system"), "system_name": d.get("system_name"),
            "region": d.get("region"), "revision": d.get("revision"), "owned": d.get("owned"),
            "disc_count": d.get("disc_count"), "discs_owned": d.get("discs_owned"),
            "files": [{"path": f.get("path"), "size": f.get("size")} for f in files][:12],
            "cover_url": (d.get("metadata") or {}).get("cover_url"),
        }
    except Exception as ex:  # noqa: BLE001 - a snapshot failure never blocks the report
        logger.exception("game issue snapshot failed for %s", game_id)
        return {"_snapshot_error": str(ex)}


def register_routes(bp):
    from . import games_access_gate

    @bp.route("/issues", methods=["GET"])
    @signed_in
    def games_issues_list():
        denied = games_access_gate()
        if denied is not None:
            return denied
        q = request.args
        db = _store()
        issues = db.get_issues(_pid(), status=q.get("status") or None, category=q.get("category") or None,
                               entity_type=q.get("entity_type") or None, limit=q.get("limit", 100),
                               offset=q.get("offset", 0), is_admin=_manages())
        for i in issues:
            i["fix_action"] = fix_action(i.get("category") or "")
            if not _manages():
                i.pop("reporter_name", None)
        counts = db.get_issue_counts(_manages(), _pid())
        status = q.get("status")
        total = counts.get(status, len(issues)) if status and status != "all" else counts.get("total", len(issues))
        return jsonify({"success": True, "issues": issues, "total": total})

    @bp.route("/issues", methods=["POST"])
    @signed_in
    def games_issues_create():
        denied = games_access_gate()
        if denied is not None:
            return denied
        body = request.get_json(silent=True) or {}
        entity_type = body.get("entity_type") or "game"
        entity_id = body.get("entity_id")
        category = body.get("category")
        if entity_type not in ENTITY_TYPES:
            return jsonify({"success": False, "error": _err("badEntityTypeShort", "bad entity_type")}), 400
        if category not in CATEGORIES:
            return jsonify({"success": False, "error": _err("badCategory", "bad category")}), 400
        if entity_id in (None, ""):
            return jsonify({"success": False, "error": _err("titleAndEntityRequired", "title and entity_id required")}), 400
        payload, code = issue_service.report(
            _side(), actor=_pid(), actor_name=getattr(g, "profile_name", None) or "", is_admin=_manages(),
            entity_type=entity_type, entity_id=str(entity_id), category=category, body=body,
            snapshot=lambda: _snapshot(entity_id))
        if code == 400:
            payload["error"] = _err("titleAndEntityRequired", "title and entity_id required")
        return jsonify(payload), code

    @bp.route("/issues/<int:issue_id>", methods=["GET"])
    @signed_in
    def games_issues_get(issue_id):
        payload, code = issue_service.detail(_side(), actor=_pid(), is_admin=_manages(), issue_id=issue_id)
        if code == 404:
            payload["error"] = _err("notFoundShort", "not found")
        return jsonify(payload), code

    @bp.route("/issues/<int:issue_id>", methods=["PUT"])
    @signed_in
    def games_issues_update(issue_id):
        issue = _store().get_issue(issue_id)
        if not issue:
            return jsonify({"success": False, "error": _err("notFoundShort", "not found")}), 404
        if not _manages() and issue["profile_id"] != _pid():
            return jsonify({"success": False, "error": _err("forbidden", "forbidden")}), 403
        payload, code = issue_service.triage(
            _side(), actor=_pid(), actor_name=getattr(g, "profile_name", None) or "", is_admin=_manages(),
            issue_id=issue_id, body=request.get_json(silent=True) or {})
        if code == 403:
            payload["error"] = _err("forbidden", "forbidden")
        return jsonify(payload), code

    @bp.route("/issues/bulk", methods=["POST"])
    @signed_in
    def games_issues_bulk():
        body = request.get_json(silent=True) or {}
        payload, code = issue_service.bulk(
            _side(), actor=_pid(), actor_name=getattr(g, "profile_name", None) or "", is_admin=_manages(),
            ids=body.get("ids"), body=body, delete=_store().delete_issue)
        return jsonify(payload), code

    @bp.route("/issues/<int:issue_id>/comments", methods=["POST"])
    @signed_in
    def games_issues_comment(issue_id):
        payload, code = issue_service.comment(
            _side(), actor=_pid(), actor_name=getattr(g, "profile_name", None) or "", is_admin=_manages(),
            issue_id=issue_id, body=request.get_json(silent=True) or {})
        return jsonify(payload), code

    @bp.route("/issues/<int:issue_id>", methods=["DELETE"])
    @signed_in
    def games_issues_delete(issue_id):
        db = _store()
        issue = db.get_issue(issue_id)
        if not issue:
            return jsonify({"success": False, "error": _err("notFoundShort", "not found")}), 404
        if not _manages() and issue["profile_id"] != _pid():
            return jsonify({"success": False, "error": _err("forbidden", "forbidden")}), 403
        return jsonify({"success": db.delete_issue(issue_id)})

    @bp.route("/issues/counts", methods=["GET"])
    @signed_in
    def games_issues_counts():
        db = _store()
        counts = db.get_issue_counts(_manages(), _pid())
        counts["updates"] = 0 if _manages() else db.issue_threads.unread_count(_pid())
        return jsonify({"success": True, "counts": counts})

    @bp.route("/issues/categories", methods=["GET"])
    @signed_in
    def games_issues_categories():
        return jsonify({"categories": [{"key": k, "label": v, "applies": list(ENTITY_TYPES)}
                                       for k, v in CATEGORIES.items()]})
