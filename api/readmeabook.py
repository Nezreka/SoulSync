"""ReadMeABook audiobook requests (#2592): status and a manual check.

the settings themselves (readmeabook.*) go through the settings page like any
other section. this answers what the card shows: the last poll, what came of
the requests handled, and a check-now button. admin only.
"""

from __future__ import annotations

from flask import Blueprint, jsonify

from core.profile_context import admin_only

_deps = {"get_database": None, "config_manager": None}


def configure(*, get_database, config_manager) -> None:
    _deps.update(get_database=get_database, config_manager=config_manager)


def test_readmeabook():
    """(ok, message) for Settings' Test button"""
    from core.readmeabook.client import ReadMeABook
    from core.readmeabook.sync import settings
    cfg = settings(_deps["config_manager"])
    if not cfg["url"] or not cfg["token"]:
        return False, "Add the ReadMeABook URL and an admin API token first."
    answer = ReadMeABook(cfg["url"], cfg["token"]).test()
    if not answer["ok"]:
        return False, answer["error"]
    waiting = (answer.get("counts") or {}).get("active")
    return True, "Connected to ReadMeABook" + (f": {waiting} active requests" if waiting is not None else "")


def start_poller() -> None:
    from core.readmeabook.sync import start
    start(_deps["get_database"], _deps["config_manager"])


def create_blueprint() -> Blueprint:
    bp = Blueprint("readmeabook", __name__)

    @bp.route("/api/readmeabook/status", methods=["GET"])
    @admin_only
    def readmeabook_status():
        from core.readmeabook import sync
        return jsonify({"success": True, **sync.status,
                        "handled": sync.handled(_deps["get_database"](), limit=20)})

    @bp.route("/api/readmeabook/check", methods=["POST"])
    @admin_only
    def readmeabook_check():
        """one poll now, instead of waiting for the next round"""
        from core.readmeabook import sync
        out = sync.poll_once(_deps["get_database"](), _deps["config_manager"])
        return jsonify({"success": out["error"] is None, "error": out["error"],
                        "taken": out["taken"], "skipped": out["skipped"]})

    return bp
