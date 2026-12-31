"""ReadMeABook audiobook requests (#2592): status and a manual check.

the settings themselves (readmeabook.*) go through the settings page like any
other section. this answers what the card shows: the last poll, what came of
the requests handled, and a check-now button. admin only.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.profile_context import admin_only

from core.security_i18n import read_text as _rt, localize_readmeabook_error as _localize_rmab_error

_deps = {"get_database": None, "config_manager": None}


def configure(*, get_database, config_manager) -> None:
    _deps.update(get_database=get_database, config_manager=config_manager)


def test_readmeabook():
    """(ok, message) for Settings' Test button: the connection, and what
    soulsync would take by the poller's own rule (#2606). read only"""
    from core.readmeabook.sync import describe_preview, preview, settings
    cfg = settings(_deps["config_manager"])
    if not cfg["url"] or not cfg["token"]:
        return False, _rt('errors.addConfigFirst', "Add the ReadMeABook URL and an admin API token first.")
    p = preview(_deps["get_database"](), _deps["config_manager"])
    if not p["ok"]:
        return False, _localize_rmab_error(p["error"]) or _rt('errors.couldNotReach', 'Could not reach ReadMeABook')
    return True, describe_preview(p, cfg)


def start_poller() -> None:
    from core.readmeabook.sync import start
    start(_deps["get_database"], _deps["config_manager"])


def create_blueprint() -> Blueprint:
    bp = Blueprint("readmeabook", __name__)

    @bp.route("/api/readmeabook/status", methods=["GET"])
    @admin_only
    def readmeabook_status():
        from core.readmeabook import sync
        out = {"success": True, **sync.status,
               "handled": sync.handled(_deps["get_database"](), limit=20)}
        if out.get("error"):
            out["error"] = _localize_rmab_error(out["error"])
        return jsonify(out)

    @bp.route("/api/readmeabook/check", methods=["POST"])
    @admin_only
    def readmeabook_check():
        """one poll now, instead of waiting for the next round"""
        from core.readmeabook import sync
        out = sync.poll_once(_deps["get_database"](), _deps["config_manager"])
        return jsonify({"success": out["error"] is None,
                        "error": _localize_rmab_error(out["error"]),
                        "taken": out["taken"], "held": out.get("held", 0), "skipped": out["skipped"]})

    @bp.route("/api/readmeabook/users", methods=["GET"])
    @admin_only
    def readmeabook_users():
        """the ReadMeABook users seen, who each files as and how (#2604)"""
        from core.readmeabook import sync
        return jsonify({"success": True,
                        "users": sync.users(_deps["get_database"](), _deps["config_manager"])})

    @bp.route("/api/readmeabook/users/<rmab_user_id>", methods=["PUT"])
    @admin_only
    def readmeabook_map_user(rmab_user_id):
        """map a ReadMeABook user to a profile ({profile_id}), or null to take
        the mapping off. their held requests are filed on the next poll"""
        from core.readmeabook import sync
        body = request.get_json(silent=True) or {}
        raw = body.get("profile_id")
        try:
            pid = int(raw) if raw not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": _rt('errors.badProfileId', "profile_id must be a profile's id or null")}), 400
        try:
            sync.set_mapping(_deps["get_database"](), _deps["config_manager"], rmab_user_id, pid)
        except sync.MappingError as e:
            return jsonify({"success": False, "error": _localize_rmab_error(str(e))}), 400
        return jsonify({"success": True})

    @bp.route("/api/readmeabook/users/<rmab_user_id>/reconcile", methods=["POST"])
    @admin_only
    def readmeabook_reconcile(rmab_user_id):
        """move a mapped user's earlier requests to their profile ({apply: true});
        without apply it only says what would happen"""
        from core.readmeabook import sync
        body = request.get_json(silent=True) or {}
        out = sync.reconcile(_deps["get_database"](), _deps["config_manager"], rmab_user_id,
                             apply=body.get("apply") is True)
        if out.get("error"):
            out["error"] = _localize_rmab_error(out["error"])
        return jsonify({"success": out["error"] is None, **out}), (200 if out["error"] is None else 400)

    return bp
