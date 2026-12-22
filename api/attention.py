"""what waits on a person, in one small answer for the dashboard's list.

    GET /api/attention
        {success, review: {quarantine, unverified}, imports, issues, replies}

each used to live on its own page (Downloads > Review, Import, Issues), so
finding out whether anything needed you meant opening all of them. a part the
caller may not act on is left out, and so is one that couldn't be read: the
list says nothing about it rather than claiming there is nothing. music
requests keep their own counts (the sidebar already has them live).

only what is stuck without someone. a wishlist track that keeps failing is
retried by itself, and maintenance findings can wait for ever.
"""

from __future__ import annotations

from flask import Blueprint, jsonify

from core.permissions import can, enforcing, signed_in
from core.profile_context import get_current_profile_id, is_admin_request
from utils.logging_config import get_logger

logger = get_logger("api.attention")

# injected by configure()
get_database = None


def configure(**deps):
    g = globals()
    for name, value in deps.items():
        if name not in g:
            raise KeyError(f"attention.configure: unknown dep {name!r}")
        g[name] = value


bp = Blueprint("attention_api", __name__)


def _may(permission: str) -> bool:
    return not enforcing() or can(None, permission)


def _review() -> dict:
    from api.quarantine import _get_quarantine_dir
    from core.imports.quarantine import count_quarantine_entries
    return {
        "quarantine": count_quarantine_entries(_get_quarantine_dir()),
        # the same rows the Downloads page lists under Review
        "unverified": get_database().count_library_history_unverified(
            exclude_download_sources=("acoustid_scan",)),
    }


def _imports() -> int:
    from core.imports.inbox import count_stuck_imports
    return count_stuck_imports(get_database())


@bp.route("/api/attention", methods=["GET"])
@signed_in
def attention():
    pid = get_current_profile_id()
    admin = bool(is_admin_request())
    if pid is None and not admin:
        return jsonify({"success": False, "error": "Sign in first."}), 401

    out = {"success": True}

    def part(name, read):
        try:
            out[name] = read()
        except Exception as e:  # noqa: BLE001 - one part never hides the rest
            logger.warning("attention: %s could not be read: %s", name, e)

    # the review queue is the whole server's, so it is the admin's to clear
    if admin:
        part("review", _review)
    if _may("music.import"):
        part("imports", _imports)
    if pid is not None:
        # an admin or a moderator answers reports; anyone else hears back
        if admin or (enforcing() and can(None, "requests.moderate")):
            part("issues", lambda: get_database().get_issue_counts(
                is_admin=True, profile_id=pid).get("open", 0))
        else:
            part("replies", lambda: get_database().issue_threads.unread_count(pid))
    return jsonify(out)


def create_blueprint():
    return bp
