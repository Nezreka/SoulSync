"""secondary library rules (#2332, core/library_rules.py).

  - GET  /api/secondary-library:        the saved rules, whether they are on,
                                        and the last check of whether the media
                                        server sees the folder. ``libraries`` is
                                        every library in order, the secondary
                                        one first, ``checks`` their last checks.
                                        the other libraries' folders are for
                                        admins only.
  - POST /api/secondary-library/check:  check that again now.
  - POST /api/secondary-library/move:   preview ({"apply": false}, the default)
                                        the owned albums a rule matches in the
                                        main library folder, for the secondary
                                        library or the one "library" names (its
                                        id). {"apply": true, "album_ids": [...]}
                                        moves the albums a preview showed, in the
                                        background; anything the plan would not
                                        move now is refused (409).
  - GET  /api/secondary-library/move:   the running or last move: its progress
                                        and, once done, its result.

moving folders on disk is admin only.
"""

from __future__ import annotations

from flask import Blueprint, jsonify, request

from core.permissions import requires
from core.profile_context import admin_only

bp = Blueprint("secondary_library", __name__)


def create_blueprint():
    return bp


def _is_admin() -> bool:
    try:
        from core.profile_context import is_admin_request
        return bool(is_admin_request())
    except Exception:  # noqa: BLE001 - no request context: not an admin
        return False


@bp.route("/api/secondary-library", methods=["GET"])
@requires("music.access")
def secondary_library_status():
    from core.library_rules import SECONDARY_ID, all_rules, last_check, last_checks
    libraries = all_rules()
    admin = _is_admin()
    shown = []
    for lib in libraries:
        row = {**lib.to_json(), "id": lib.id}
        if not admin and lib.id != SECONDARY_ID:
            row.pop("path", None)
        shown.append(row)
    checks = last_checks()
    if not admin:
        checks = {key: (check if key == SECONDARY_ID
                        else {k: v for k, v in check.items() if k != "folder"})
                  for key, check in checks.items()}
    return jsonify({"success": True, "rules": libraries[0].to_json(), "check": last_check(),
                    "libraries": shown, "checks": checks})


@bp.route("/api/secondary-library/check", methods=["POST"])
@admin_only
def secondary_library_check():
    from core.library_rules import after_scan, hidden_message, last_checks
    result = after_scan()
    if result.get("hidden"):
        result["message"] = hidden_message(result)
    checks = last_checks()
    for check in checks.values():
        if check.get("hidden"):
            check["message"] = hidden_message(check)
    return jsonify({"success": True, "check": result, "checks": checks})


def _inactive(library, problem):
    which = "That library" if library else "The secondary library"
    return jsonify({"success": False, "error": f"{which} is off or has no folder "
                    "and rule yet" + (f" ({problem})" if problem else "") + "."}), 409


@bp.route("/api/secondary-library/move", methods=["POST"])
@admin_only
def secondary_library_move():
    from core.library_rules import NotPreviewed, move_owned, start_move_job
    body = request.get_json(silent=True) or {}
    ids = body.get("album_ids")
    try:
        album_ids = [int(i) for i in ids] if isinstance(ids, list) else None
    except (TypeError, ValueError):
        return jsonify({"success": False, "error": "album_ids must be numbers"}), 400
    library = body.get("library")
    if library is not None and not isinstance(library, str):
        return jsonify({"success": False, "error": "library must be a library id"}), 400
    if body.get("apply") is not True:
        result = move_owned(apply=False, album_ids=album_ids, library=library)
        if not result.get("active"):
            return _inactive(library, result.get("problem"))
        return jsonify({"success": True, **result})
    if not album_ids:
        return jsonify({"success": False, "error": "Name the album_ids the preview showed."}), 400
    try:
        job = start_move_job(album_ids, library=library)
    except NotPreviewed as exc:
        return jsonify({"success": False, "error": str(exc).capitalize() + "."}), 409
    except RuntimeError as exc:
        return jsonify({"success": False, "error": str(exc).capitalize() + "."}), 409
    if not job.get("active"):
        return _inactive(library, job.get("problem"))
    return jsonify({"success": True, "job": job}), 202


@bp.route("/api/secondary-library/move", methods=["GET"])
@admin_only
def secondary_library_move_status():
    from core.library_rules import move_job
    return jsonify({"success": True, "job": move_job()})
