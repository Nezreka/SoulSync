"""your own api keys, and the auth proxy username on a profile.

/api/profiles/me/api-keys: a profile's own keys (core/security/profile_keys.py).
making one asks you to confirm it's you, and the scope can't be more than
the profile may do. admins can see and revoke anyone's from the people editor.

/api/profiles/<id>/proxy-user: the auth proxy username that signs in as a
profile (core/security/proxy_signin.py), set by an admin.
"""

from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from core.permissions import own_or_admin, self_only, signed_in
from core.profile_context import admin_only, get_current_profile_id
from core.security.step_up import recent_auth
from utils.logging_config import get_logger

logger = get_logger("api.profile_keys")

bp = Blueprint("profile_keys", __name__)

get_database = None
config_manager = None


def configure(*, get_database, config_manager):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager


def create_blueprint():
    return bp


def _audit(action, target_id=None, target_name=None, detail=None):
    from api.profile_admin import audit
    audit(action, target_id, target_name, detail)


def _me():
    """the signed-in profile, or None. a key or a paired device is never
    the person at the keyboard"""
    if getattr(g, "profile_key", None) is not None or getattr(g, "device_auth", False):
        return None
    pid = get_current_profile_id()
    if pid is None:
        return None
    return get_database().get_profile(int(pid))


@bp.route("/api/profiles/me/api-keys", methods=["GET"])
@self_only
def my_keys():
    """your keys (never the keys themselves), the scopes you may pick, and
    whether you may make one"""
    from core.security import profile_keys as PK
    me = _me()
    if not me:
        return jsonify({"success": False, "error": "Sign in first."}), 401
    db = get_database()
    may, why = PK.may_make_keys(me, config_manager.get)
    return jsonify({"success": True, "keys": PK.list_for(db, int(me["id"])),
                    "scopes": PK.scopes_for(db, me) if may else [], "can_create": may,
                    "reason": why or None})


@bp.route("/api/profiles/me/api-keys", methods=["POST"])
@self_only
@recent_auth
def make_my_key():
    """{label, scope} -> the key, shown this once"""
    from core.security import profile_keys as PK
    me = _me()
    if not me:
        return jsonify({"success": False, "error": "Sign in first."}), 401
    db = get_database()
    may, why = PK.may_make_keys(me, config_manager.get)
    if not may:
        return jsonify({"success": False, "error": why}), 403
    body = request.get_json(silent=True) or {}
    scope = body.get("scope")
    if scope not in PK.SCOPES:
        return jsonify({"success": False, "error": "Pick a scope: " + ", ".join(PK.SCOPES)}), 400
    if scope not in PK.scopes_for(db, me):
        # never more than the profile may do
        return jsonify({"success": False, "error": "This profile can't have a key that does that.",
                        "code": "api_key_above_profile"}), 403
    try:
        raw, row = PK.create(db, int(me["id"]), str(body.get("label") or ""), scope)
    except OverflowError as e:
        return jsonify({"success": False, "error": str(e)}), 409
    _audit("api_key_created", int(me["id"]), me.get("name"), f"{scope}: {row['label'] or row['key_prefix']}")
    out = PK.public_view(row)
    out["key"] = raw
    return jsonify({"success": True, **out}), 201


@bp.route("/api/profiles/me/api-keys/<key_id>", methods=["DELETE"])
@self_only
def revoke_my_key(key_id):
    from core.security import profile_keys as PK
    me = _me()
    if not me:
        return jsonify({"success": False, "error": "Sign in first."}), 401
    if not PK.revoke(get_database(), int(me["id"]), key_id):
        return jsonify({"success": False, "error": "Key not found"}), 404
    _audit("api_key_revoked", int(me["id"]), me.get("name"))
    return jsonify({"success": True})


@bp.route("/api/profiles/<int:profile_id>/api-keys", methods=["GET"])
@admin_only
def profile_keys_admin(profile_id):
    from core.security import profile_keys as PK
    return jsonify({"success": True, "keys": PK.list_for(get_database(), profile_id)})


@bp.route("/api/profiles/<int:profile_id>/api-keys/<key_id>", methods=["DELETE"])
@admin_only
def revoke_profile_key_admin(profile_id, key_id):
    from core.security import profile_keys as PK
    db = get_database()
    if not PK.revoke(db, profile_id, key_id):
        return jsonify({"success": False, "error": "Key not found"}), 404
    _audit("api_key_revoked", profile_id, (db.get_profile(profile_id) or {}).get("name"))
    return jsonify({"success": True})


@bp.route("/api/profiles/<int:profile_id>/proxy-user", methods=["GET"])
@admin_only
def get_proxy_user(profile_id):
    return jsonify({"success": True, "user": get_database().get_profile_proxy_user(profile_id)})


@bp.route("/api/profiles/<int:profile_id>/proxy-user", methods=["PUT"])
@admin_only
@recent_auth
def set_proxy_user(profile_id):
    """{user}: the auth proxy username that signs in as this profile. empty
    or null unlinks it"""
    from core.security import proxy_signin
    db = get_database()
    body = request.get_json(silent=True) or {}
    raw = body.get("user")
    if raw in (None, ""):
        result = proxy_signin.unlink(db, profile_id)
        action = "proxy_user_unlinked"
    else:
        result = proxy_signin.link(db, profile_id, str(raw))
        action = "proxy_user_linked"
    if not result.ok:
        return jsonify({"success": False, "error": result.error}), result.status
    _audit(action, profile_id, (db.get_profile(profile_id) or {}).get("name"))
    return jsonify({"success": True, "user": db.get_profile_proxy_user(profile_id)})


# ── a personal library on the shared pool (#2652) ─────────────────────────

@bp.route("/api/profiles/<int:profile_id>/personal-library", methods=["GET"])
@own_or_admin
def get_personal_library(profile_id):
    """what a profile sees of the shared library: {mode, tracks, by_reason}.
    the profile itself or an admin. ?ids=1 adds its track ids and file
    paths, for tools that build per-person views elsewhere"""
    from core.library.personal_library import summary, track_ids
    from core.profile_context import is_admin_request
    me = get_current_profile_id()
    if not is_admin_request() and (me is None or int(me) != int(profile_id)):
        return jsonify({"success": False, "error": "Only the profile itself or an admin"}), 403
    db = get_database()
    out = {"success": True, **summary(db, profile_id)}
    if request.args.get("ids") == "1":
        ids = track_ids(db, profile_id)
        out["track_ids"] = ids
        paths = []
        with db._get_connection() as conn:
            for at in range(0, len(ids), 400):
                chunk = ids[at:at + 400]
                paths += [{"track_id": r[0], "path": r[1]} for r in conn.execute(
                    "SELECT track_id, path FROM lib2_track_files WHERE owner_profile_id IS NULL "
                    "AND COALESCE(file_state, 'active') = 'active' AND track_id IN (%s)"
                    % ",".join("?" * len(chunk)), chunk)]
        out["files"] = paths
    return jsonify(out)


@bp.route("/api/profiles/<int:profile_id>/personal-library", methods=["PUT"])
@admin_only
def set_personal_library(profile_id):
    """{mode: personal|all, played_days?, grace_days?}: an admin sets what a
    profile on the shared library sees. files are never touched"""
    from core.library.personal_library import rebuild_soon, save
    if int(profile_id) <= 1:
        return jsonify({"success": False, "error": "The admin always sees the whole library"}), 400
    db = get_database()
    profile = db.get_profile(int(profile_id)) or {}
    if not profile:
        return jsonify({"success": False, "error": "Profile not found"}), 404
    body = request.get_json(silent=True) or {}
    changes = {k: body[k] for k in ("played_days", "grace_days") if k in body}
    if body.get("mode") in ("personal", "all"):
        changes["profiles"] = {str(int(profile_id)): body["mode"]}
    conf = save(db, changes)
    if conf["profiles"].get(str(int(profile_id))) == "personal":
        rebuild_soon(int(profile_id), force=True)
    _audit("personal_library_changed", profile_id, profile.get("name"), body.get("mode"))
    from core.library.personal_library import summary
    return jsonify({"success": True, **summary(db, profile_id)})


@bp.route("/api/profiles/<int:profile_id>/personal-library/rebuild", methods=["POST"])
@admin_only
def rebuild_personal_library(profile_id):
    from core.library.personal_library import rebuild, summary
    db = get_database()
    res = rebuild(db, int(profile_id))
    return jsonify({"success": True, **res, **summary(db, profile_id)})


# ── play the best copy of a recording (#2679) ───────────────────────────────

def _best_copy_body(db):
    from core.library2.best_copy import load
    out = {"success": True, **load(db)}
    try:
        with db._get_connection() as conn:
            row = conn.execute("SELECT COUNT(DISTINCT group_key), COUNT(*) FROM lib2_recording_twins").fetchone()
        out.update(recordings=int(row[0] or 0), tracks=int(row[1] or 0))
    except Exception:  # noqa: BLE001 - not built yet
        out.update(recordings=0, tracks=0)
    return out


@bp.route("/api/library/best-copy", methods=["GET"])
@signed_in
def get_best_copy():
    """{enabled, recordings, tracks}: whether the best copy of a recording
    plays, and how many recordings sit on more than one release"""
    return jsonify(_best_copy_body(get_database()))


@bp.route("/api/library/best-copy", methods=["PUT"])
@admin_only
def set_best_copy():
    """{enabled}: turning it on builds the recording groups in the background"""
    from core.library2.best_copy import save
    body = request.get_json(silent=True) or {}
    db = get_database()
    save(db, {"enabled": body.get("enabled") is True})
    return jsonify(_best_copy_body(db))

