"""profile housekeeping: the admin audit log, "sign out everywhere", invite
links and avatar images (sept 25 2026).

identity is the session's (core.profile_context); who may touch whom is
core.permissions.may_manage_profile, same as the rest of the profile api.
"""

from __future__ import annotations

import hashlib
import io
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request, send_file, session

from core.connect.device_access import device_playback
from core.permissions import may_manage_profile
from core.profile_context import admin_only, admin_or_api_key, get_current_profile_id
from core.security.rate_limit import TargetedLimiter
from core.security.step_up import recent_auth
from utils.logging_config import get_logger
from core.permissions import own_or_admin, public, signed_in

logger = get_logger("api.profile_admin")

bp = Blueprint("profile_admin", __name__)

get_database = None
config_manager = None
_require_login_enabled = lambda: False  # noqa: E731 - injected

# invite tokens are 24 random bytes, unguessable; the limiter is for the
# endpoint's sake, not the token's
_invite_limiter = TargetedLimiter(max_attempts=20, window_seconds=300, max_client_attempts=40)

AVATAR_MAX_BYTES = 3 * 1024 * 1024
AVATAR_SIDE = 512


def configure(*, get_database, config_manager, require_login_enabled):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    globals()["_require_login_enabled"] = require_login_enabled


def create_blueprint():
    return bp


def _actor():
    pid = get_current_profile_id()
    row = get_database().get_profile(pid) if pid is not None else None
    return pid, (row or {}).get("name") or "", bool(row and (row.get("is_admin") or int(pid) == 1))


def audit(action, target_id=None, target_name=None, detail=None, actor=None):
    """one line in the admin log. never fails the action it records."""
    try:
        pid, name, _ = actor or _actor()
        get_database().add_profile_audit(actor_id=pid, actor_name=name, action=action,
                                         target_id=target_id, target_name=target_name, detail=detail)
    except Exception:  # noqa: BLE001
        logger.debug("audit write failed", exc_info=True)


# ── audit log ────────────────────────────────────────────────────────────

@bp.route("/api/profiles/audit", methods=["GET"])
@admin_only
def list_audit():
    try:
        limit = int(request.args.get("limit", 100))
        offset = int(request.args.get("offset", 0))
    except (TypeError, ValueError):
        limit, offset = 100, 0
    return jsonify({"success": True, "entries": get_database().list_profile_audit(limit, offset)})


# ── sign out everywhere ──────────────────────────────────────────────────

@bp.route("/api/profiles/<int:profile_id>/sign-out-everywhere", methods=["POST"])
@own_or_admin
def sign_out_everywhere(profile_id):
    """every browser signed in as this profile loses it. yourself: this
    browser stays signed in. someone else: admin only (profile 1 by itself)."""
    db = get_database()
    pid, name, is_admin = _actor()
    if pid is None or not may_manage_profile(pid, is_admin, profile_id):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    target = db.get_profile(profile_id)
    if not target:
        return jsonify({"success": False, "error": "Profile not found"}), 404
    epoch = db.bump_profile_session_epoch(
        profile_id, keep_device_id=session.get("device_id") if int(profile_id) == int(pid) else None)
    if epoch is None:
        return jsonify({"success": False, "error": "Could not sign out"}), 500
    from core.security.session_epoch import forget
    forget(profile_id)
    if int(profile_id) == int(pid):
        session["profile_epoch"] = epoch
    audit("signed_out_everywhere", profile_id, target.get("name"), actor=(pid, name, is_admin))
    return jsonify({"success": True})


# ── signed-in devices ────────────────────────────────────────────────────

@bp.route("/api/profiles/<int:profile_id>/devices", methods=["GET"])
@own_or_admin
def list_devices(profile_id):
    """browsers signed in as this profile (yourself, or an admin)."""
    pid, _name, is_admin = _actor()
    if pid is None or not may_manage_profile(pid, is_admin, profile_id):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    rows = get_database().list_profile_devices(profile_id)
    here = session.get("device_id")
    for r in rows:
        r["current"] = r["id"] == here
    return jsonify({"success": True, "devices": rows})


@bp.route("/api/profiles/<int:profile_id>/devices/<device_id>", methods=["DELETE"])
@own_or_admin
def revoke_device(profile_id, device_id):
    """sign one browser out. (this one too, if you pick it.)"""
    pid, name, is_admin = _actor()
    if pid is None or not may_manage_profile(pid, is_admin, profile_id):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    db = get_database()
    label = (db.get_profile_device(device_id) or {}).get("label") or ""
    if not db.revoke_profile_device(profile_id, device_id):
        return jsonify({"success": False, "error": "Not found"}), 404
    from core.security.devices import forget
    forget(device_id)
    if int(profile_id) != int(pid):
        audit("device_signed_out", profile_id, (db.get_profile(profile_id) or {}).get("name"),
              detail=label or None, actor=(pid, name, is_admin))
    return jsonify({"success": True})


# ── invites ──────────────────────────────────────────────────────────────

_PRESET_KEYS = ("allowed_sides", "can_download", "allowed_pages", "hide_explicit", "max_rating",
                "request_limit", "request_limit_days")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _now_sql(delta_hours: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=delta_hours)).strftime("%Y-%m-%d %H:%M:%S")


class _BadPreset(ValueError):
    pass


def _clean_preset(raw):
    """an invite's access. new invites name a template ({"template_id": n},
    #2166): the person joins following it. old ones carry the profile columns
    and keep working (the boot mapping turns them into template + changes)."""
    raw = raw if isinstance(raw, dict) else {}
    if raw.get("template_id") is not None:
        try:
            tid = int(raw["template_id"])
        except (TypeError, ValueError):
            raise _BadPreset("Pick a template") from None
        if not get_database().get_permission_template(tid):
            raise _BadPreset("That template is gone. Pick another one.")
        return {"template_id": tid}
    out = {}
    for k in _PRESET_KEYS:
        if k in raw:
            out[k] = raw[k]
    if out.get("allowed_sides") not in (None, "music", "video", "both"):
        out.pop("allowed_sides")
    if out.get("max_rating") not in (None, "G", "PG", "PG-13", "R"):
        out.pop("max_rating")
    return out


@bp.route("/api/profiles/invites", methods=["GET"])
@admin_or_api_key
def list_invites():
    now = _now_sql()
    rows = get_database().list_profile_invites()
    for r in rows:
        r["state"] = ("used" if r.get("used_at") else "revoked" if r.get("revoked_at")
                      else "expired" if str(r.get("expires_at") or "") <= now else "open")
    return jsonify({"success": True, "invites": rows})


@bp.route("/api/profiles/invites", methods=["POST"])
@admin_or_api_key
@recent_auth
def create_invite():
    """{preset, note?, expires_hours?} -> {token, path}. the token is shown
    once; only its hash is stored."""
    body = request.get_json(silent=True) or {}
    try:
        hours = max(1, min(720, int(body.get("expires_hours") or 168)))
    except (TypeError, ValueError):
        hours = 168
    try:
        preset = _clean_preset(body.get("preset"))
    except _BadPreset as exc:
        return jsonify({"success": False, "error": str(exc)}), 400
    token = secrets.token_urlsafe(24)
    pid, name, is_admin = _actor()
    iid = get_database().create_profile_invite(
        token_hash=_hash(token), created_by=pid, preset=preset,
        note=(str(body.get("note") or "").strip()[:200] or None), expires_at=_now_sql(hours))
    if not iid:
        return jsonify({"success": False, "error": "Could not create the invite"}), 500
    audit("invite_created", detail=f"expires in {hours}h", actor=(pid, name, is_admin))
    return jsonify({"success": True, "id": iid, "token": token, "path": f"/invite/{token}",
                    "expires_hours": hours}), 201


@bp.route("/api/profiles/invites/<int:invite_id>", methods=["DELETE"])
@admin_or_api_key
def revoke_invite(invite_id):
    ok = get_database().revoke_profile_invite(invite_id)
    if ok:
        audit("invite_revoked", detail=f"invite {invite_id}")
    return (jsonify({"success": True}) if ok else
            (jsonify({"success": False, "error": "Not found, used or already revoked"}), 404))


def _open_invite(token):
    """(invite, error_response). counts every lookup against the limiter."""
    ip = request.remote_addr or "unknown"
    now = time.time()
    locked, retry = _invite_limiter.is_locked(ip, "invite", now)
    if locked:
        return None, (jsonify({"success": False, "error": "Too many attempts"}), 429, {"Retry-After": str(retry)})
    inv = get_database().get_profile_invite_by_hash(_hash(token or ""))
    if not invite_is_open(inv):
        _invite_limiter.record_failure(ip, "invite", now)
        return None, (jsonify({"success": False, "error": "This invite link isn't valid any more"}), 404)
    return inv, None


def invite_is_open(inv) -> bool:
    return bool(inv and not inv.get("used_at") and not inv.get("revoked_at")
                and str(inv.get("expires_at") or "") > _now_sql())


def reopen_invite(token):
    """the invite behind a raw token if it can still be used, else None. for
    the oidc callback, which already counted its lookup on the way out"""
    inv = get_database().get_profile_invite_by_hash(_hash(token or ""))
    return inv if invite_is_open(inv) else None


def _oidc_only_on() -> bool:
    from core.security.oidc_only import is_on
    return is_on(config_manager)


@bp.route("/api/invite/<token>", methods=["GET"])
@public
def read_invite(token):
    """what the invite page shows before someone accepts: nothing private.
    while sign-in is oidc only (#1839) the page sends the person to the
    provider instead of asking for a password, and shows (once) why the
    last round trip didn't work"""
    inv, err = _open_invite(token)
    if err:
        return err
    preset = inv.get("preset") or {}
    sides, can_download = _invite_access(preset)
    oidc = _oidc_only_on()
    out = {"success": True, "note": inv.get("note"), "expires_at": inv.get("expires_at"),
           "sides": sides, "can_download": can_download,
           "password_required": bool(_require_login_enabled()) and not oidc,
           "oidc": oidc}
    if oidc:
        from core.security import oidc_signin
        settings = oidc_signin.read_settings(config_manager)
        out["oidc_label"] = settings.button_label if settings else oidc_signin.DEFAULT_BUTTON_LABEL
        out["error"] = session.pop("oidc_invite_error", None)
    return jsonify(out)


def _template_perms(db, template_id):
    """a template's full map, or None when it's gone or unreadable."""
    import json

    from core import permissions as P
    try:
        row = db.get_permission_template(int(template_id))
        if not row:
            return None
        return P.clean_layer(json.loads(row.get("perms") or "{}"), fill=P.TEMPLATE_DEFAULTS)
    except Exception:  # noqa: BLE001 - gone or unreadable reads the same
        logger.warning("invite template %s unreadable", template_id, exc_info=True)
        return None


def _invite_access(preset):
    """(sides, can_download) for the invite page's one line."""
    if preset.get("template_id") is not None:
        perms = _template_perms(get_database(), preset["template_id"]) or {}
        music = bool(perms.get("music.access"))
        # anime alone opens the video side, once its rows count (until then
        # they read as tv's)
        from core import permission_store
        anime = bool(perms.get("anime.access")) and permission_store.anime_rows_live(get_database())
        video = bool(perms.get("movies.access") or perms.get("tv.access") or anime)
        sides = "both" if music and video else "video" if video else "music"
        return sides, perms.get("music.get") == "download"
    return preset.get("allowed_sides") or "music", bool(preset.get("can_download", True))


def _join_template(db, new_id, template_id):
    """put a profile made from an invite on its template, no personal
    changes, and write its columns from the template. a template deleted
    since the link was made falls back to the one new people start as.
    False when neither is there: the profile keeps the small start it was
    made with (music only, asks first)."""
    from core import permission_store as store
    tid = template_id if _template_perms(db, template_id) is not None else store.signup_template_id(db)
    if tid is None or _template_perms(db, tid) is None:
        logger.warning("invite: no template for profile %s, it keeps the small start", new_id)
        return False
    if tid != template_id:
        logger.info("invite: template %s is gone, profile %s starts as %s", template_id, new_id, tid)
    if not db.set_profile_permission_layers(int(new_id), int(tid), "{}"):
        return False
    store.recompute(db, [int(new_id)])
    return True


def create_from_invite(db, inv, *, name, color, pin_hash, password=None):
    """spend the invite, then make its profile with the invite's access.
    (new id, None) or (None, why). the spend comes first, so two tabs (or a
    tab and an oidc round trip) can't both use it"""
    if db.get_profile_by_name(name):
        return None, "That name is taken"
    if not db.claim_profile_invite(inv["id"], 0):
        return None, "This invite link isn't valid any more"
    preset = inv.get("preset") or {}
    if preset.get("template_id") is not None:
        # made small (music only, asks first) and only then widened to the
        # template, so a failure in between never leaves it wide open
        new_id = db.create_profile(name, color, pin_hash, is_admin=False, can_download=False)
        if not new_id:
            return None, "Could not create the profile"
        _join_template(db, new_id, preset["template_id"])
        return _finish_invite_profile(db, inv, new_id, name, password)
    new_id = db.create_profile(name, color, pin_hash, is_admin=False,
                               allowed_pages=preset.get("allowed_pages"),
                               can_download=bool(preset.get("can_download", True)),
                               allowed_sides=preset.get("allowed_sides"))
    if not new_id:
        return None, "Could not create the profile"
    extra = {k: preset[k] for k in ("hide_explicit", "max_rating", "request_limit", "request_limit_days")
             if k in preset}
    if extra:
        db.update_profile(new_id, **extra)
    return _finish_invite_profile(db, inv, new_id, name, password)


def _finish_invite_profile(db, inv, new_id, name, password):
    if password:
        db.set_profile_password(new_id, password)
    # record who used it (claimed with 0 first so the spend came before the create)
    try:
        conn = db._get_connection()
        conn.execute("UPDATE profile_invites SET used_by = ? WHERE id = ?", (new_id, inv["id"]))
        conn.commit()
        conn.close()
    except Exception:  # noqa: BLE001
        logger.debug("invite used_by write failed", exc_info=True)
    audit("invite_used", new_id, name, actor=(new_id, name, False))
    return new_id, None


def _invite_fields(body):
    """(name, color, pin_hash, error_response) from the invite page's form"""
    name = str(body.get("name") or "").strip()[:40]
    if not name:
        return None, None, None, (jsonify({"success": False, "error": "Pick a name"}), 400)
    pin = str(body.get("pin") or "")
    if pin and not (pin.isdigit() and 4 <= len(pin) <= 20):
        return None, None, None, (jsonify({"success": False, "error": "A PIN is 4 to 20 digits"}), 400)
    pin_hash = None
    if pin:
        from werkzeug.security import generate_password_hash
        pin_hash = generate_password_hash(pin, method="pbkdf2:sha256")
    color = str(body.get("avatar_color") or "#6366f1")[:20]
    return name, color, pin_hash, None


@bp.route("/api/invite/<token>/accept", methods=["POST"])
@public
def accept_invite(token):
    """{name, avatar_color?, pin?, password?}: makes the profile with the
    invite's access and signs this browser in as it. the invite is spent
    before the profile exists, so two tabs can't both use it.

    while sign-in is oidc only (#1839) nothing is made here: the answer is
    the provider's address. the profile is made, linked to the account that
    signs in there and signed in when the browser comes back, and only then
    is the invite spent, so giving up at the provider leaves it usable"""
    inv, err = _open_invite(token)
    if err:
        return err
    db = get_database()
    body = request.get_json(silent=True) or {}
    name, color, pin_hash, bad = _invite_fields(body)
    if bad:
        return bad
    if db.get_profile_by_name(name):
        return jsonify({"success": False, "error": "That name is taken"}), 409
    if _oidc_only_on():
        from api.login import oidc_start_url
        url, error = oidc_start_url("invite", pending={
            "token": token, "name": name, "color": color, "pin_hash": pin_hash})
        if error:
            return jsonify({"success": False, "error": error}), 502
        return jsonify({"success": True, "oidc": True, "url": url})
    password = str(body.get("password") or "")
    if _require_login_enabled() and len(password) < 6:
        return jsonify({"success": False, "error": "Choose a password of at least 6 characters"}), 400
    new_id, error = create_from_invite(db, inv, name=name, color=color, pin_hash=pin_hash,
                                       password=password or None)
    if error == "That name is taken":
        return jsonify({"success": False, "error": error}), 409
    if error == "Could not create the profile":
        return jsonify({"success": False, "error": error}), 500
    if error:
        return jsonify({"success": False, "error": error}), 404
    session["profile_id"] = new_id
    session["profile_epoch"] = 0
    from core.security.devices import start_device
    start_device(session, db.add_profile_device, new_id, request.headers.get("User-Agent", ""),
                 request.remote_addr or "", revoke_row=db.revoke_profile_device)
    session["device_owner"] = new_id
    if _require_login_enabled():
        session["login_authenticated"] = True
    # an admin minted this link: it opens the launch lock for the person it
    # was made for, or the invite would lead to a locked door
    session["launch_pin_verified"] = True
    return jsonify({"success": True, "profile_id": new_id}), 201


# ── avatars ──────────────────────────────────────────────────────────────

def _avatar_dir() -> str:
    # the data folder's avatars (core/data_dir.py); was storage/avatars in
    # the app folder, which an update or a container recreate replaced
    from core.data_dir import avatar_dir
    d = avatar_dir()
    os.makedirs(d, exist_ok=True)
    return d


def _avatar_path(profile_id: int) -> str:
    return os.path.join(_avatar_dir(), f"profile-{int(profile_id)}.webp")


def store_avatar(profile_id, raw: bytes):
    """any image pillow reads, re-encoded to a 512px webp (so nothing but
    pixels is kept: no metadata, no svg, no scripts), saved as the profile's
    avatar. returns its url, or None when it isn't an image"""
    if not raw or len(raw) > AVATAR_MAX_BYTES:
        return None
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(raw))
        img.verify()
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGBA")
        img = ImageOps.fit(img, (AVATAR_SIDE, AVATAR_SIDE), method=Image.LANCZOS)
        out = io.BytesIO()
        img.save(out, "WEBP", quality=88)
    except Exception:  # noqa: BLE001
        return None
    path = _avatar_path(profile_id)
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(out.getvalue())
    os.replace(tmp, path)
    url = f"/api/profiles/{int(profile_id)}/avatar?v={int(time.time())}"
    get_database().update_profile(profile_id, avatar_url=url)
    return url


@bp.route("/api/profiles/<int:profile_id>/avatar", methods=["POST"])
@own_or_admin
def upload_avatar(profile_id):
    """multipart 'file': any image pillow reads, re-encoded to a 512px webp
    (so nothing but pixels is kept: no metadata, no svg, no scripts)."""
    db = get_database()
    pid, name, is_admin = _actor()
    if pid is None or not may_manage_profile(pid, is_admin, profile_id):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    if not db.get_profile(profile_id):
        return jsonify({"success": False, "error": "Profile not found"}), 404
    f = request.files.get("file")
    if not f:
        return jsonify({"success": False, "error": "No image"}), 400
    raw = f.read(AVATAR_MAX_BYTES + 1)
    if len(raw) > AVATAR_MAX_BYTES:
        return jsonify({"success": False, "error": "That image is over 3 MB"}), 413
    url = store_avatar(profile_id, raw)
    if not url:
        return jsonify({"success": False, "error": "That file isn't an image we can read"}), 400
    if int(profile_id) != int(pid):
        audit("avatar_changed", profile_id, (db.get_profile(profile_id) or {}).get("name"),
              actor=(pid, name, is_admin))
    return jsonify({"success": True, "avatar_url": url})


@bp.route("/api/profiles/<int:profile_id>/avatar", methods=["GET"])
@device_playback
@signed_in
def get_avatar(profile_id):
    return avatar_response(profile_id)


def avatar_response(profile_id: int):
    """the picture itself. who may have it is up to the route that asks (here,
    and api/devices.py for a device still picking its profile)"""
    path = _avatar_path(profile_id)
    if not os.path.isfile(path):
        return jsonify({"success": False, "error": "No avatar"}), 404
    resp = send_file(path, mimetype="image/webp", max_age=3600)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@bp.route("/api/profiles/<int:profile_id>/avatar", methods=["DELETE"])
@own_or_admin
def delete_avatar(profile_id):
    db = get_database()
    pid, name, is_admin = _actor()
    if pid is None or not may_manage_profile(pid, is_admin, profile_id):
        return jsonify({"success": False, "error": "Unauthorized"}), 403
    try:
        os.remove(_avatar_path(profile_id))
    except FileNotFoundError:
        pass
    db.update_profile(profile_id, avatar_url=None)
    return jsonify({"success": True})

