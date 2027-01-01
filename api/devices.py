"""listen anywhere, the server side of pairing (PAIRING_SPEC.md): this
server's identity, paired devices, invite codes and the address list.

admin routes are @admin_only. the routes a paired device calls carry a
device mark (core.connect.device_access) as well as their inventory mark.
"""

from __future__ import annotations

import functools
import json
import time

from flask import Blueprint, g, jsonify, request

from core.connect.device_access import device_pick, device_playback
from core.devices_i18n import _t
from core.permissions import device_only, public, signed_in
from core.security.rate_limit import AttemptLimiter, TargetedLimiter
from core.profile_context import admin_only
from core.security.step_up import recent_auth
from utils.logging_config import get_logger

logger = get_logger("api.devices")

bp = Blueprint("devices", __name__)

get_database = None
config_manager = None
_require_login_enabled = lambda: False  # noqa: E731 - injected


def configure(*, get_database, config_manager, require_login_enabled=None):
    globals()["get_database"] = get_database
    globals()["config_manager"] = config_manager
    if require_login_enabled is not None:
        globals()["_require_login_enabled"] = require_login_enabled
    try:  # the rendezvous is best-effort: it self-gates on having a certificate
        from core.connect import rendezvous

        rendezvous.start(get_database, config_manager)
    except Exception:  # noqa: BLE001 - pairing must never break app setup
        logger.debug("connect rendezvous start failed", exc_info=True)


def create_blueprint():
    return bp


def _identity():
    from core.connect.server_key import server_identity
    return server_identity(get_database(), config_manager)


# ── this server ──────────────────────────────────────────────────────────

@bp.route("/api/devices/identity", methods=["GET"])
@admin_only
def server_identity_view():
    """the server fingerprint for Settings: lookup ID, fingerprint and
    public key. never the secret."""
    from core.connect.server_key import public_view
    try:
        return jsonify({"success": True, **public_view(_identity())})
    except Exception as exc:  # noqa: BLE001 - a damaged key file says so
        logger.error("server identity unavailable: %s", exc)
        return jsonify({"success": False, "error": _t(
            "errors.identityUnreadable",
            "The server identity could not be read. "
            "Check the server_key file next to the database.")}), 500


def _pairing(code):
    """the pairing payload for a code: what the QR carries. the addresses
    are this server's, home ones first, the browser's own among them."""
    from core.connect.addresses import pairing_link, pairing_payload, payload_text, warnings
    ident = _identity()
    addrs = _addresses()
    payload = pairing_payload(lookup_id=ident.lookup_id, fingerprint=ident.fingerprint,
                              addresses=addrs, code=code)
    # qr_text is what the QR shows: a soulsync:// link a phone camera opens
    return {"payload": payload, "payload_text": payload_text(payload),
            "qr_text": pairing_link(payload), "warnings": warnings(addrs)}


# ── paired devices (admin) ───────────────────────────────────────────────

def _audit(action, detail=None, target_id=None, target_name=None, actor=None):
    try:
        from api.profile_admin import audit
        audit(action, target_id, target_name, detail, actor=actor)
    except Exception:  # noqa: BLE001 - the log never fails the action
        logger.debug("device audit failed", exc_info=True)


@bp.route("/api/devices", methods=["GET"])
@admin_only
def list_devices():
    """every paired device, and the ones still waiting for their pick."""
    from core.connect import device_tokens as T
    now = time.time()
    rows = [T.public_row(r, now) for r in T.list_devices(get_database(), now=now)]
    return jsonify({"success": True, "devices": rows})


@bp.route("/api/devices/<int:device_id>", methods=["PATCH"])
@admin_only
def rename_device(device_id):
    """{name}: the name the device list shows."""
    from core.connect import device_tokens as T
    name = str((request.get_json(silent=True) or {}).get("name") or "").strip()
    if not name:
        return jsonify({"success": False, "error": _t("errors.giveName", "Give it a name")}), 400
    if not T.rename(get_database(), device_id, name):
        return jsonify({"success": False, "error": _t("errors.notFound", "Not found")}), 404
    return jsonify({"success": True})


@bp.route("/api/devices/<int:device_id>", methods=["DELETE"])
@admin_only
def revoke_device(device_id):
    """unpair one device, at once: its next request is refused."""
    from core.connect import device_tokens as T
    db = get_database()
    row = T.get(db, device_id)
    if not row or not T.revoke(db, device_id):
        return jsonify({"success": False, "error": _t("errors.notFoundOrUnpaired",
                                                       "Not found or already unpaired")}), 404
    _drop_app_passwords(db, [device_id])
    _audit("device_unpaired", detail=row.get("name"), target_id=row.get("profile_id"))
    return jsonify({"success": True})


# a list this long is every device of a very big house, not a mistake
MAX_UNPAIR = 2000


@bp.route("/api/devices/unpair", methods=["POST"])
@admin_only
def revoke_devices():
    """{ids}: unpair these, at once. ones already gone are left out of the
    count, so two admins clearing the same list both get an answer."""
    from core.connect import device_tokens as T
    ids = (request.get_json(silent=True) or {}).get("ids")
    if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
        return jsonify({"success": False, "error": _t("errors.pickDevices",
                                                       "Pick the devices to unpair")}), 400
    if len(ids) > MAX_UNPAIR:
        return jsonify({"success": False, "error": _t(
            "errors.unpairLimit", "Unpair {{max}} at a time at most", max=MAX_UNPAIR)}), 400
    db = get_database()
    gone = T.revoke_many(db, ids)
    _drop_app_passwords(db, [d["id"] for d in gone])
    if gone:
        names = ", ".join(str(d.get("name") or "Device") for d in gone[:5])
        more = f" and {len(gone) - 5} more" if len(gone) > 5 else ""
        _audit("devices_unpaired", detail=f"{len(gone)} device(s): {names}{more}")
    return jsonify({"success": True, "revoked": len(gone)})


@bp.route("/api/devices/profiles/<int:profile_id>/revoke", methods=["POST"])
@admin_only
def revoke_profile_devices(profile_id):
    """unpair every device of one profile."""
    from core.connect import device_tokens as T
    db = get_database()
    ids = [d["id"] for d in T.list_devices(db) if d.get("profile_id") == profile_id]
    n = T.revoke_for_profile(db, profile_id)
    _drop_app_passwords(db, ids)
    if n:
        _audit("devices_unpaired", detail=f"{n} device(s)", target_id=profile_id,
               target_name=(db.get_profile(profile_id) or {}).get("name"))
    return jsonify({"success": True, "revoked": n})


# ── the device itself ────────────────────────────────────────────────────

def _device():
    """this request's device row (set by web_server's device gate), or None."""
    dev = g.get("device_auth") and g.get("device")
    return dev or None


def _no_device():
    return jsonify({"success": False, "error": "device_token_required",
                    "message": _t("pairing.deviceOnly", "This is for paired devices.")}), 401


@bp.route("/api/devices/me", methods=["GET"])
@device_only
@device_pick
def device_me():
    """who this device is: its name, whether it has picked a profile (and
    how long it has left to), and the server it is paired with."""
    dev = _device()
    if dev is None:
        return _no_device()
    from core.connect import device_tokens as T
    from core.connect import rendezvous as R
    from core.connect.server_key import public_view
    db = get_database()
    row = T.get(db, dev["id"]) or {}
    out = T.public_row(row)
    out.pop("last_ip", None)
    profile_info = None
    pid = row.get("profile_id")
    if pid is not None:
        try:
            prof = db.get_profile(int(pid))
            if prof:
                profile_info = {
                    "id": int(prof["id"]),
                    "name": prof.get("name") or "",
                    "avatar_color": prof.get("avatar_color"),
                    "avatar_url": prof.get("avatar_url"),
                    # the Guest (core/guest.py): the app hides what it can't do
                    "guest": bool(prof.get("is_guest")),
                }
        except Exception:  # noqa: BLE001
            profile_info = None
    return jsonify({
        "success": True,
        "device": out,
        "profile": profile_info,
        "server": public_view(_identity()),
        "addresses": R.current_addresses(get_database, config_manager),
        # a tunnel or proxy address. the app checks /api/devices/whoami
        # answers for this server's key before it sends its token there
        "public_url": _public_url(),
    })


def _public_url() -> str | None:
    from core.connect.addresses import configured
    url = configured(config_manager.get)["remote_url"] or ""
    return url if url.startswith("https://") else None


@bp.route("/api/devices/me/profiles", methods=["GET"])
@device_only
@device_pick
def device_pick_list():
    """the profiles this device may pick, and what each asks for."""
    dev = _device()
    if dev is None:
        return _no_device()
    if dev.get("profile_id") is not None:
        return jsonify({"success": False, "error": "device_already_picked",
                        "message": _t("pairing.alreadyPicked",
                                      "This device already has its profile.")}), 409
    from core.connect.pick import pick_list
    profiles = pick_list(get_database(), dev.get("kind") or "", login_mode=bool(_require_login_enabled()))
    for p in profiles:
        own, _, version = str(p.get("avatar_url") or "").partition("?")
        if own == f"/api/profiles/{p['id']}/avatar":
            # that one is for a device with a profile; this is the same picture
            p["avatar_url"] = f"/api/devices/me/profiles/{p['id']}/avatar" + (f"?{version}" if version else "")
    return jsonify({"success": True, "profiles": profiles, "sign_in": _sign_in_view(profiles)})


@bp.route("/api/devices/me/profiles/<int:profile_id>/avatar", methods=["GET"])
@device_only
@device_pick
def device_pick_avatar(profile_id):
    """the picture of a profile on this device's pick list. anyone else's is
    "not found", the same as a profile with no picture."""
    dev = _device()
    if dev is None:
        return _no_device()
    if dev.get("profile_id") is not None:
        return jsonify({"success": False, "error": "device_already_picked",
                        "message": _t("pairing.alreadyPicked",
                                      "This device already has its profile.")}), 409
    from api.profile_admin import avatar_response
    from core.connect.pick import pick_list
    listed = pick_list(get_database(), dev.get("kind") or "", login_mode=bool(_require_login_enabled()))
    if not any(p.get("id") == profile_id for p in listed):
        return jsonify({"success": False, "error": _t("pairing.noAvatar", "No avatar")}), 404
    return avatar_response(profile_id)


def _sign_in_view(profiles):
    """how this device gets a profile (#2846), beside its pick list"""
    from core.connect.pick import sign_in_view
    from core.security.oidc_only import is_on
    return sign_in_view(login_mode=bool(_require_login_enabled()), sso_only=bool(is_on(config_manager)),
                        guest=any(p.get("guest") for p in profiles))


def _profile_out(profile):
    return {
        "id": int(profile["id"]),
        "name": profile.get("name"),
        "avatar_color": profile.get("avatar_color"),
        "avatar_url": profile.get("avatar_url"),
        "guest": bool(profile.get("is_guest")),
    }


@bp.route("/api/devices/me/sign-in", methods=["POST"])
@device_only
@device_pick
def device_sign_in():
    """{username, password}: the device signs in as that account (#2846), the
    web's own sign-in (api/login.py) with its lockout and its one answer for
    a wrong name or password, so nobody learns who is on the server. a device
    at its pick takes the account; a device already on a profile switches to it."""
    from core.security.oidc_only import is_on
    if is_on(config_manager):
        return jsonify({"success": False, "error": "sso_only",
                        "message": _t(
                            "pairing.ssoOnly",
                            "This server signs in with single sign-on only. "
                            "Ask the admin for an invite code made for your account.")}), 403
    dev = _device()
    if dev is None:
        return _no_device()
    body = request.get_json(silent=True) or {}
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    if not username or not password:
        return jsonify({"success": False, "error": _t(
            "pairing.credentialsRequired", "Username and password required")}), 400
    from api.login import login_limiter
    ip, now = request.remote_addr or "unknown", time.time()
    locked, retry_after = login_limiter.is_locked(ip, username, now)
    if locked:
        return (jsonify({"success": False, "error": _t(
            "pairing.tooManyAttempts", "Too many attempts. Wait a moment and try again.")}),
                429, {"Retry-After": str(retry_after)})
    db = get_database()
    found = db.get_profile_by_name(username)
    profile = db.get_profile(found["id"]) if found else None
    if profile and profile.get("disabled") and not profile.get("is_admin"):
        profile = None
    if not profile or profile.get("is_guest") or not db.verify_profile_password(profile["id"], password):
        login_limiter.record_failure(ip, username, now)
        return jsonify({"success": False, "error": _t(
            "pairing.invalidCredentials", "Invalid username or password")}), 401
    login_limiter.record_success(ip, username)
    from core.connect.pick import may_use
    # past the password, saying why is fine: it's their own account
    if not may_use(db, profile, dev.get("kind") or ""):
        return jsonify({"success": False, "error": "not_allowed",
                        "message": _t(
                            "pairing.accountNotAllowed",
                            "This account isn't allowed to use SoulSync apps. Ask the admin.")}), 403
    from core.connect import device_tokens as T
    if dev.get("profile_id") is None:
        if not T.pick_profile(db, dev["id"], profile["id"]):
            return jsonify({"success": False, "error": "device_pick_expired",
                            "message": _t(
                                "pairing.signInExpired",
                                "No one signed in in time. Pair this device again.")}), 409
        _audit("device_paired", detail=dev.get("name"), target_id=profile["id"], target_name=profile.get("name"))
    elif not T.switch_profile(db, dev["id"], profile["id"]):
        return jsonify({"success": False, "error": "switch_failed",
                        "message": _t(
                            "pairing.switchFailed",
                            "Could not switch profile on this device.")}), 409
    return jsonify({"success": True, "profile": _profile_out(profile)})


@bp.route("/api/devices/me/sign-out", methods=["POST"])
@device_only
@device_playback
def device_sign_out():
    """the device leaves its account and is back at sign-in (#2846); pairing stays"""
    dev = _device()
    if dev is None:
        return _no_device()
    from core.connect import device_tokens as T
    if not T.sign_out(get_database(), dev["id"]):
        return jsonify({"success": False, "error": _t("pairing.notSignedIn", "Not signed in")}), 409
    return jsonify({"success": True, "seconds_to_sign_in": T.PICK_WINDOW})


@bp.route("/api/devices/me/profile", methods=["POST"])
@device_only
@device_pick
def device_pick_profile():
    """{profile_id, pin?, password?}: the pick. the same checks as the
    profile picker (api.user_profiles.check_profile_pick), and a pinned
    profile always asks for its pin here. once only."""
    dev = _device()
    if dev is None:
        return _no_device()
    if dev.get("profile_id") is not None:
        return jsonify({"success": False, "error": "device_already_picked",
                        "message": _t("pairing.alreadyPicked",
                                      "This device already has its profile.")}), 409
    body = request.get_json(silent=True) or {}
    try:
        profile_id = int(body.get("profile_id") or 0)
    except (TypeError, ValueError):
        profile_id = 0
    db = get_database()
    profile = db.get_profile(profile_id) if profile_id else None
    from core.connect.pick import may_use
    # a profile that isn't on this device's list reads as not there at all
    if not profile or not may_use(db, profile, dev.get("kind") or ""):
        return jsonify({"success": False, "error": _t("pairing.profileNotFound",
                                                       "Profile not found")}), 404
    from api.user_profiles import check_profile_pick
    refused, _pin_checked = check_profile_pick(
        db, profile, pin=str(body.get("pin") or ""), password=str(body.get("password") or ""),
        ip=request.remote_addr or "unknown", now=time.time(),
        is_new_sign_in=True, always_ask_pin=True)
    if refused is not None:
        return refused
    from core.connect import device_tokens as T
    if not T.pick_profile(db, dev["id"], profile_id):
        return jsonify({"success": False, "error": "device_pick_expired",
                        "message": _t(
                            "pairing.pickExpired",
                            "No profile was picked in time. Pair this device again.")}), 409
    _audit("device_paired", detail=dev.get("name"), target_id=profile_id, target_name=profile.get("name"))
    return jsonify({"success": True, "profile": {"id": profile_id, "name": profile.get("name")}})


@bp.route("/api/devices/me/switch-profiles", methods=["GET"])
@device_only
@device_playback
def device_switch_profiles():
    """List household profiles a live paired device may switch to (with PIN/password requirements)."""
    dev = _device()
    if dev is None:
        return _no_device()
    from core.connect.pick import pick_list
    db = get_database()
    current_pid = dev.get("profile_id")
    login_mode = bool(_require_login_enabled())
    profiles = pick_list(db, dev.get("kind") or "", login_mode=login_mode)
    if login_mode and current_pid is not None and not any(p.get("id") == current_pid for p in profiles):
        # the account it's signed in as; anyone else signs in themselves (#2846)
        me = db.get_profile(current_pid)
        if me:
            profiles.insert(0, {**_profile_out(me), "needs": None})
    for p in profiles:
        p["active"] = (p.get("id") == current_pid)
    return jsonify({"success": True, "profiles": profiles, "sign_in": _sign_in_view(profiles)})


@bp.route("/api/devices/me/switch-profile", methods=["POST"])
@device_only
@device_playback
def device_switch_profile():
    """Switch a live paired device to another household profile (enforces PIN/password via check_profile_pick)."""
    dev = _device()
    if dev is None:
        return _no_device()
    body = request.get_json(silent=True) or {}
    try:
        profile_id = int(body.get("profile_id") or 0)
    except (TypeError, ValueError):
        profile_id = 0
    db = get_database()
    profile = db.get_profile(profile_id) if profile_id else None
    from core.connect.pick import may_use
    if not profile or not may_use(db, profile, dev.get("kind") or ""):
        return jsonify({"success": False, "error": _t("pairing.profileNotFound",
                                                       "Profile not found")}), 404
    from api.user_profiles import check_profile_pick
    refused, _pin_checked = check_profile_pick(
        db, profile, pin=str(body.get("pin") or ""), password=str(body.get("password") or ""),
        ip=request.remote_addr or "unknown", now=time.time(),
        is_new_sign_in=True, always_ask_pin=True)
    if refused is not None:
        return refused
    from core.connect import device_tokens as T
    if not T.switch_profile(db, dev["id"], profile_id):
        return jsonify({"success": False, "error": "switch_failed",
                        "message": _t(
                            "pairing.switchFailed",
                            "Could not switch profile on this device.")}), 409
    return jsonify({
        "success": True,
        "profile": {
            "id": profile_id,
            "name": profile.get("name"),
            "avatar_color": profile.get("avatar_color"),
            "avatar_url": profile.get("avatar_url"),
            "guest": bool(profile.get("is_guest")),
        },
    })


# ── invite codes (admin) ─────────────────────────────────────────────────

# failed redemptions per address: 10 a minute (PAIRING_SPEC.md 2)
_redeem_limiter = AttemptLimiter(max_attempts=10, window_seconds=60)


def _code_db_secret():
    return get_database(), _identity().key


@bp.route("/api/devices/codes", methods=["GET"])
@admin_only
def list_codes():
    """codes still waiting to be used. never the codes themselves."""
    from core.connect import invite_codes as C
    return jsonify({"success": True, "codes": C.live_codes(get_database())})


@bp.route("/api/devices/codes", methods=["POST"])
@admin_only
@recent_auth
def create_code():
    """{note?} -> the code, shown this once, with its pairing payload."""
    from core.connect import invite_codes as C
    from core.profile_context import get_current_profile_id
    db, secret = _code_db_secret()
    note = str((request.get_json(silent=True) or {}).get("note") or "")
    try:
        code, row = C.create(db, secret, created_by=get_current_profile_id(), note=note)
    except C.TooManyLive:
        return jsonify({"success": False, "error": _t(
            "pairing.codesWaiting", "{{max}} codes are already waiting. "
            "Cancel one or let it run out.", max=C.MAX_LIVE)}), 409
    C.sweep(db)
    try:  # tell the rendezvous, when it is running, so the code is live there too
        from core.connect import rendezvous

        rendezvous.register_created(row["code_hash"], int(row["seconds_left"]))
    except Exception:  # noqa: BLE001
        logger.debug("connect rendezvous register failed", exc_info=True)
    _audit("device_code_created", detail=note.strip()[:80] or None)
    _remember_browser_address()
    out = {"success": True, "code": C.display(code), **row}
    out.update(_pairing(C.display(code)))
    out["connect"] = _connect_view()
    return jsonify(out), 201


@bp.route("/api/devices/codes/<int:code_id>", methods=["DELETE"])
@admin_only
def cancel_code(code_id):
    from core.connect import invite_codes as C
    if not C.cancel(get_database(), code_id):
        return jsonify({"success": False, "error": _t(
            "pairing.codeNotFound", "Not found, used or already cancelled")}), 404
    return jsonify({"success": True})


def _remember_browser_address():
    """the admin's browser reached this server at a home ip: in docker that
    is the host's address, the one a phone can use (#2328)."""
    try:
        from urllib.parse import urlsplit

        from core.connect import rendezvous

        rendezvous.remember_lan_hint(urlsplit(request.host_url).hostname, config_manager)
    except Exception:  # noqa: BLE001
        logger.debug("could not keep the browser address", exc_info=True)


def _connect_view():
    """whether a phone can find this server with a code right now, and the
    addresses it will try (#2328)."""
    from core.connect import rendezvous as RV
    try:
        status = RV.pairing_status(get_database, config_manager)
    except Exception as exc:  # noqa: BLE001
        logger.debug("pairing status failed", exc_info=True)
        status = {"state": "off", "ready": False,
                  "words": _t("pairing.statusUnavailable",
                              "Pairing status unavailable: {{exc}}", exc=exc),
                  "error": None, "listening": False, "listener_error": None, "tls_port": None}
    try:
        targets = RV.app_targets(config_manager)
    except Exception:  # noqa: BLE001
        targets = []
    return {**status, "targets": targets, "upnp": RV.upnp_status(config_manager)}


# ── redemption (the app, with its code) ──────────────────────────────────

def _secure_enough() -> bool:
    """https, or plain http from this machine or the home network. a code
    or a token never crosses the internet in the clear."""
    from core.connect.addresses import is_home_address
    if request.is_secure:
        return True
    ip = request.remote_addr or ""
    return ip.startswith("127.") or ip == "::1" or is_home_address(ip)


_local_lookup_limiter = AttemptLimiter(max_attempts=10, window_seconds=60)


def _home_network_request() -> bool:
    """this machine or the home network, https or not: the local pairing routes
    answer nothing to the internet."""
    from core.connect.addresses import is_home_address
    ip = request.remote_addr or ""
    return ip.startswith("127.") or ip == "::1" or is_home_address(ip)


@bp.route("/api/devices/local/hello", methods=["GET"])
@public
def local_hello():
    """an app on the home network probing for this server, to pair without the
    connect service. home network only; nothing secret, just the fingerprint."""
    if not _home_network_request():
        return jsonify({"success": False, "error": "home_network_only"}), 403
    from core.connect import rendezvous
    try:
        hello = rendezvous.local_hello(get_database, config_manager)
    except Exception:  # noqa: BLE001
        logger.debug("local pairing hello failed", exc_info=True)
        hello = None
    if hello is None:
        return jsonify({"success": False, "error": "not_ready",
                        "message": _t(
                            "pairing.notReady",
                            "This server is still setting up pairing.")}), 503
    return jsonify({"success": True, **hello})


@bp.route("/api/devices/local/lookup", methods=["POST"])
@public
def local_lookup():
    """{selector, reply_key} -> {sealed}: the sealed answer the connect service
    would relay, for an app on the home network (core/connect/rendezvous.py
    local_answer). the app verifies it the same way; it still redeems the code
    over the pinned https the answer sets up. every failure reads the same."""
    if not _home_network_request():
        return jsonify({"success": False, "error": "home_network_only"}), 403
    ip = request.remote_addr or "unknown"
    now = time.time()
    locked, retry = _local_lookup_limiter.is_locked(ip, now)
    if locked:
        return (jsonify({"success": False, "error": "rate_limited", "retry_after_seconds": retry}),
                429, {"Retry-After": str(retry)})
    body = request.get_json(silent=True) or {}
    from core.connect import rendezvous
    from core.connect.identity import b64url_decode, b64url_encode
    sealed = None
    try:
        reply_key = b64url_decode(str(body.get("reply_key") or ""))
        sealed = rendezvous.local_answer(get_database, config_manager, str(body.get("selector") or ""), reply_key)
    except Exception:  # noqa: BLE001 - a malformed request is a failed lookup
        logger.debug("local pairing lookup failed", exc_info=True)
    if sealed is None:
        _local_lookup_limiter.record_failure(ip, now)
        return jsonify({"success": False, "error": "lookup_failed"}), 404
    return jsonify({"success": True, "sealed": b64url_encode(sealed)})


@bp.route("/api/devices/redeem", methods=["POST"])
@public
def redeem_code():
    """{code, name, platform?, app?} -> a device token, shown this once.
    the code is burnt and the device starts unprofiled: it picks its
    profile next, within 15 minutes. every failure reads the same."""
    from core.connect import device_tokens as T
    from core.connect import invite_codes as C
    from core.connect.server_key import public_view
    if not _secure_enough():
        return jsonify({"success": False, "error": "https_required",
                        "message": _t(
                            "pairing.httpsRequired",
                            "Pair over https, or from your home network.")}), 403
    ip = request.remote_addr or "unknown"
    now = time.time()
    locked, retry = _redeem_limiter.is_locked(ip, now)
    if locked:
        return (jsonify({"success": False, "error": "rate_limited",
                         "message": _t(
                             "pairing.tooManyWrongCodes",
                             "Too many wrong codes. Wait a minute and try again."),
                         "retry_after_seconds": retry}), 429, {"Retry-After": str(retry)})
    body = request.get_json(silent=True) or {}
    db, secret = _code_db_secret()
    outcome, code_id = C.redeem(db, secret, body.get("code"), now=now)
    if outcome != C.REDEEMED:
        _redeem_limiter.record_failure(ip, now)
        return jsonify({"success": False, "error": "unknown_or_expired_code",
                        "message": _t(
                            "pairing.unknownCode",
                            "That code isn't valid. Ask for a new one.")}), 404
    app_name = str(body.get("app") or "").strip()
    kind = T.KIND_PLAYER if app_name.lower() == T.KIND_PLAYER else T.KIND_MUSIC
    token, device_id = T.create(db, name=str(body.get("name") or ""), platform=str(body.get("platform") or ""),
                                app=app_name, kind=kind, ip=ip, invite_code_id=code_id, now=now)
    C.mark_device(db, code_id, device_id)
    joined = _join_granted_profile(db, code_id, device_id, kind, now)
    try:  # the service drops the registration the moment a code is redeemed
        from core.connect import rendezvous

        normalized = C.normalize(body.get("code"))
        if normalized:
            rendezvous.report_redeemed(C.code_hash(normalized))
    except Exception:  # noqa: BLE001
        logger.debug("connect rendezvous redeemed report failed", exc_info=True)
    T.sweep_expired(db, now=now)
    _audit("device_code_used", detail=str(body.get("name") or "")[:80] or None,
           actor=(None, "a device", False))
    out = {"success": True, "token": token, "device_id": device_id,
           "pick_seconds": T.PICK_WINDOW, "server": public_view(_identity())}
    if joined is not None:
        # a linked device's grant named its profile (DESIGN-CONNECT 11.5): no pick
        out["profile"] = joined
        out["pick_seconds"] = 0
    return jsonify(out), 201


def _join_granted_profile(db, code_id, device_id, kind, now):
    """bind a new device to the profile its grant was minted for, when that
    profile may still use this kind of app. None leaves the normal pick"""
    from core.connect import device_tokens as T
    from core.connect import invite_codes as C
    from core.connect.pick import may_use
    try:
        profile_id = C.profile_for(db, code_id)
        if profile_id is None:
            return None
        profile = db.get_profile(profile_id)
        if not profile or profile.get("is_guest") or not may_use(db, profile, kind):
            return None
        if not T.pick_profile(db, device_id, profile_id, now=now):
            return None
    except Exception:  # noqa: BLE001 - the device can still pick on its own
        logger.debug("linked device profile bind failed", exc_info=True)
        return None
    return {"id": profile_id, "name": profile.get("name"), "avatar_color": profile.get("avatar_color"),
            "avatar_url": profile.get("avatar_url"), "guest": False}


# ── link a device by the code on its screen (DESIGN-CONNECT 11) ──────────

# wrong pins and passwords a phone sends to approve another device. by the
# phone, not its address: that one changes with every network
_link_proof_limiter = TargetedLimiter(max_attempts=10, window_seconds=300)


def _link_proof_methods(db, profile):
    """what a phone has to send along to approve: [] when there's nothing to
    ask, ["password"] or ["pin"], None when only a browser can do it (single
    sign-on opens a page of its own)"""
    from core.security import step_up
    if not step_up.needs_proof(db, profile):
        return []
    ways = [m for m in step_up.methods_for(db, profile, config_manager) if m != step_up.OIDC]
    return ways or None


def _link_proof_refusal():
    """a paired phone has no session to have confirmed anything in, so it sends
    the pin or password with the approval. None when it may go on"""
    from core.security import step_up
    db = get_database()
    profile, _is_admin, _own = _link_caller()
    if not profile:
        return _link_refused()
    ways = _link_proof_methods(db, profile)
    if ways == []:
        return None
    if ways is None:
        return jsonify({"success": False, "error": "browser_only",
                        "message": _t(
                            "pairing.proofBrowserOnly",
                            "You sign in through another page, so approve this one in a browser.")}), 403
    who, target, now = f"device:{_device()['id']}", f"<link:{int(profile['id'])}>", time.time()
    locked, retry = _link_proof_limiter.is_locked(who, target, now)
    if locked:
        return (jsonify({"success": False, "error": "rate_limited",
                         "message": _t("pairing.tooManyAttempts",
                                       "Too many attempts. Wait a moment and try again."),
                         "retry_after_seconds": retry}), 429, {"Retry-After": str(retry)})
    body = request.get_json(silent=True) or {}
    right = step_up.prove(db, profile, ways, password=body.get("password"), pin=body.get("pin"))
    if right:
        _link_proof_limiter.record_success(who, target)
        return None
    if right is None:
        return jsonify({"success": False, "error": "proof_required", "methods": ways,
                        "message": _t("pairing.proofRequired", "Confirm it's you first.")}), 403
    _link_proof_limiter.record_failure(who, target, now)
    return jsonify({"success": False, "error": "proof_wrong", "methods": ways,
                    "message": _t("pairing.proofWrong", "That isn't right. Try again.")}), 403


def _confirmed(view_fn):
    """recent_auth for a browser, the pin or password in the body for a phone"""
    in_a_browser = recent_auth(view_fn)

    @functools.wraps(in_a_browser)
    def wrapper(*args, **kwargs):
        if _device() is None:
            return in_a_browser(*args, **kwargs)
        refused = _link_proof_refusal()
        return refused if refused is not None else view_fn(*args, **kwargs)
    return wrapper


def _link_caller():
    """(profile, is_admin, own_devices) for the signed-in caller.

    a paired phone counts as its profile here, an admin's too: what it links
    can't do more than the phone itself, which may already switch to anybody
    with their pin. a music app never links anything"""
    from core.connect import device_link as L
    from core.connect import device_tokens as T
    from core.profile_context import get_current_profile_id, is_admin_request
    pid = get_current_profile_id()
    profile = get_database().get_profile(pid) if pid is not None else None
    is_admin = is_admin_request()
    dev = _device()
    if dev is not None:
        if dev.get("kind") != T.KIND_PLAYER:
            profile = None
        is_admin = bool(profile and (profile.get("is_admin") or int(profile["id"]) == 1))
    return profile, is_admin, L.own_devices_on(config_manager.get)


def _link_refused():
    return jsonify({"success": False, "error": "not_allowed",
                    "message": _t(
                        "pairing.askAdmin",
                        "Ask an admin to link this device.")}), 403


@bp.route("/api/devices/link", methods=["GET"])
@signed_in
@device_playback
def link_view():
    """can this person link a device right now: the service has to offer
    short codes, and the caller has to be allowed to claim one"""
    from core.connect import device_link as L
    from core.connect import rendezvous as RV
    profile, is_admin, own = _link_caller()
    allowed = L.may_claim(get_database(), profile, is_admin=is_admin, own_devices=own)
    available = RV.device_codes_available()
    words = None
    if not available:
        words = _t(
            "pairing.linkUnavailableLong",
            "Linking with a code isn't available right now. This server has to be connected "
            "to connect.ssync.net, and the service has to support it.")
    try:  # the device's Verify step checks against this (DESIGN-CONNECT 6)
        fingerprint = _identity().fingerprint if allowed else None
    except Exception:  # noqa: BLE001 - a damaged key file: the page still loads
        fingerprint = None
    # a phone asks for the pin or password itself, and has to know which
    ways = _link_proof_methods(get_database(), profile) if allowed and _device() is not None else []
    return jsonify({"success": True, "available": available, "allowed": allowed, "words": words,
                    "proof": "browser" if ways is None else (ways[0] if ways else None),
                    "fingerprint": fingerprint,
                    "binds_profile": L.binds_profile(own_devices=own),
                    "profile_name": (profile or {}).get("name"), "own_devices": own,
                    "is_admin": bool(is_admin)})


@bp.route("/api/devices/link/claim", methods=["POST"])
@signed_in
@device_playback
def link_claim():
    """{code} -> who is asking: the device name and app from the service,
    to approve or deny. every failure reads the same"""
    from core.connect import device_link as L
    from core.connect import rendezvous as RV
    profile, is_admin, own = _link_caller()
    db = get_database()
    if not L.may_claim(db, profile, is_admin=is_admin, own_devices=own):
        return _link_refused()
    if not RV.device_codes_available():
        return jsonify({"success": False, "error": "unavailable",
                        "message": _t(
                            "pairing.linkUnavailableShort",
                            "Linking with a code isn't available right now.")}), 503
    pid = int(profile["id"])
    now = time.time()
    locked, retry = L.failed_claims_locked(pid, now)
    if locked:
        return (jsonify({"success": False, "error": "rate_limited",
                         "message": _t(
                             "pairing.claimRateLimited",
                             "Too many codes that didn't work. Try again later."),
                         "retry_after_seconds": retry}), 429, {"Retry-After": str(retry)})
    code = L.normalize((request.get_json(silent=True) or {}).get("code"))
    reply = RV.claim_short_code(code) if code else None
    if reply is None or not L.valid_reply(reply):
        L.record_failed_claim(pid, now)
        return jsonify({"success": False, "error": "claim_failed",
                        "message": _t(
                            "pairing.claimFailed",
                            "That code didn't work. Check the code on the device's screen, "
                            "or start again there for a new one.")}), 404
    view = L.remember(reply, code, claimer_id=pid, bind=L.binds_profile(own_devices=own), now=now)
    return jsonify({"success": True, "claim": view, "profile_name": profile.get("name")})


@bp.route("/api/devices/link/<claim_id>/approve", methods=["POST"])
@signed_in
@device_playback
@_confirmed
def link_approve(claim_id):
    """mint the grant and send the sealed answer the device opens"""
    from core.connect import device_link as L
    from core.connect import invite_codes as C
    from core.connect import rendezvous as RV
    from core.connect.identity import b64url_decode
    profile, is_admin, own = _link_caller()
    db = get_database()
    if not L.may_claim(db, profile, is_admin=is_admin, own_devices=own):
        return _link_refused()
    row = L.take(claim_id, int(profile["id"]))
    if row is None:
        return jsonify({"success": False, "error": "gone",
                        "message": _t(
                            "pairing.requestExpired",
                            "That request ran out. Start again on the device.")}), 404
    db, secret = _code_db_secret()
    try:
        grant, _code_row = C.create(db, secret, created_by=int(profile["id"]),
                                    note=f"linked: {row['device_name']}"[:80],
                                    profile_id=int(profile["id"]) if row["bind"] else None)
    except C.TooManyLive:
        RV.deny_short_code(row["short_code"])
        return jsonify({"success": False, "error": "too_many_codes",
                        "message": _t(
                            "pairing.codesWaitingRetry",
                            "{{max}} codes are already waiting. Cancel one and try again.",
                            max=C.MAX_LIVE)}), 409
    if not RV.approve_short_code(row["request_id"], row["short_code"], row["session_hash"],
                                 b64url_decode(row["device_pubkey"]), grant):
        return jsonify({"success": False, "error": "unavailable",
                        "message": _t(
                            "pairing.connectionLost",
                            "Lost the connection to connect.ssync.net. "
                            "Start again on the device.")}), 503
    by = f", from {_device().get('name') or 'a phone'}" if _device() is not None else ""
    _audit("device_linked", detail=f"{row['device_name']} ({row['app'] or 'app'}){by}"[:120])
    return jsonify({"success": True, "device_name": row["device_name"], "binds_profile": row["bind"]})


@bp.route("/api/devices/link/<claim_id>/deny", methods=["POST"])
@signed_in
@device_playback
def link_deny(claim_id):
    from core.connect import device_link as L
    from core.connect import rendezvous as RV
    profile, _is_admin, _own = _link_caller()
    row = L.take(claim_id, int((profile or {}).get("id") or 0))
    if row is not None:
        RV.deny_short_code(row["short_code"])
    return jsonify({"success": True})


@bp.route("/api/devices/link/settings", methods=["PUT"])
@admin_only
def link_settings():
    """{own_devices: bool}: may every profile link its own devices"""
    from core.connect import device_link as L
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get("own_devices"), bool):
        return jsonify({"success": False, "error": "own_devices is true or false"}), 400
    config_manager.set(L.SETTING_OWN_DEVICES, body["own_devices"])
    _audit("device_link_setting", detail="profiles link their own devices: "
           + ("on" if body["own_devices"] else "off"))
    return jsonify({"success": True, "own_devices": body["own_devices"]})


# ── addresses and the reachability check ─────────────────────────────────

def _addresses():
    from core.connect.addresses import address_list
    return address_list(config_manager.get, request_host_url=request.host_url)


def _server_payload():
    from core.connect import reachability as R
    from core.connect import rendezvous as RV
    from core.connect.addresses import configured, warnings
    from core.connect.server_key import public_view
    addrs = _addresses()
    conf = configured(config_manager.get)
    return {**public_view(_identity()), "addresses": addrs, **conf, "warnings": warnings(addrs),
            "probe": _probe_view(R.latest(), conf["remote_url"]), "guidance": R.guidance(),
            "upnp": RV.upnp_status(config_manager), "connect": _connect_view()}


def _probe_view(probe, remote_url):
    if not probe:
        return None
    return {**probe, "url": (remote_url.rstrip("/") + probe["path"]) if remote_url else None}


@bp.route("/api/devices/server", methods=["GET"])
@admin_only
def server_view():
    """this server for Settings > Devices: fingerprint, addresses (local
    first), the saved remote and extra addresses, plain-http warnings, the
    last reachability probe and the guidance for getting in from outside."""
    _remember_browser_address()
    return jsonify({"success": True, **_server_payload()})


@bp.route("/api/devices/addresses", methods=["PUT"])
@admin_only
def save_addresses():
    """{remote_url, custom_urls}: blank remote clears it."""
    from core.connect.addresses import CUSTOM_KEY, MAX_CUSTOM, REMOTE_KEY, clean_url
    body = request.get_json(silent=True) or {}
    remote, why = clean_url(body.get("remote_url"))
    if why:
        return jsonify({"success": False, "error": _t(
            "addresses.remotePrefix", "Remote address: {{why}}", why=why)}), 400
    raw = body.get("custom_urls") or []
    if not isinstance(raw, list):
        return jsonify({"success": False, "error": _t(
            "addresses.extraSendList", "Extra addresses: send a list")}), 400
    custom = []
    for item in raw:
        url, why = clean_url(item)
        if why:
            return jsonify({"success": False, "error": _t(
                "addresses.itemWhy", "{{item}}: {{why}}", item=item, why=why)}), 400
        if url and url not in custom and url != remote:
            custom.append(url)
    if len(custom) > MAX_CUSTOM:
        return jsonify({"success": False, "error": _t(
            "addresses.extraLimit", "At most {{max}} extra addresses", max=MAX_CUSTOM)}), 400
    config_manager.set(REMOTE_KEY, remote or "")
    config_manager.set(CUSTOM_KEY, custom)
    return jsonify({"success": True, **_server_payload()})


@bp.route("/api/devices/upnp", methods=["PUT"])
@admin_only
def save_upnp():
    """{enabled: bool}: toggle automatic UPnP IGD / NAT-PMP port forwarding."""
    from core.connect import rendezvous as RV
    body = request.get_json(silent=True) or {}
    enabled = bool(body.get("enabled", False))
    RV.set_upnp_enabled(enabled, get_database, config_manager)
    return jsonify({"success": True, **_server_payload()})


@bp.route("/api/devices/reachability", methods=["POST"])
@admin_only
def check_reachability():
    """a new one-time probe, and the server fetching its own remote address
    with it. result is None when no remote address is saved."""
    from core.connect import reachability as R
    from core.connect.addresses import configured
    remote = configured(config_manager.get)["remote_url"]
    probe = R.start()
    result = R.self_check(remote, probe["nonce"]) if remote else None
    probe = R.view(probe["nonce"]) or probe
    return jsonify({"success": True, "result": result, "probe": _probe_view(probe, remote),
                    "guidance": R.guidance()})


@bp.route("/api/devices/reachability", methods=["GET"])
@admin_only
def reachability_status():
    """the newest probe and who has fetched it (a phone on mobile data)."""
    from core.connect import reachability as R
    from core.connect.addresses import configured
    return jsonify({"success": True,
                    "probe": _probe_view(R.latest(), configured(config_manager.get)["remote_url"])})


@bp.route("/api/devices/reachability/<nonce>", methods=["GET"])
@public
def reachability_probe(nonce):
    """the one-time URL. the nonce is the only thing it gives back, so it
    proves this very server answered and tells nobody anything else."""
    from core.connect import reachability as R
    from core.connect.public_url import client_ip
    known = R.record_hit(nonce, client_ip(request.remote_addr or "", request.headers),
                         self_marker=request.headers.get(R.SELF_HEADER, ""))
    if not known:
        return jsonify({"success": False, "error": "unknown_probe"}), 404
    if "text/html" in (request.headers.get("Accept") or ""):
        return ("<!doctype html><meta name=viewport content='width=device-width'>"
                "<title>SoulSync</title><p style='font:18px system-ui;padding:24px'>"
                + _t("reach.probePage", "SoulSync answered. You can close this page.") + "</p>")
    return jsonify({"success": True, "soulsync_probe": nonce})


# ── music apps (admin): the Subsonic api's app passwords and settings ────

def _drop_app_passwords(db, device_ids):
    """an unpaired music app's password goes with it."""
    try:
        from core.subsonic import store as S
        for did in device_ids:
            S.drop_app_password(db, did)
    except Exception:  # noqa: BLE001 - the device is already refused; this is tidying
        logger.debug("dropping app passwords failed", exc_info=True)


@bp.route("/api/devices/music-apps", methods=["GET"])
@admin_only
def music_apps_view():
    """for "Set up a music app": the profiles that may use one, this
    server's addresses, the media server switches and the transcoder."""
    from core.connect.pick import pick_list
    from core.subsonic import bridge as B
    from core.subsonic import on_the_fly as OTF
    from core.subsonic import transcode as X
    db = get_database()
    profiles = [{"id": p["id"], "name": p["name"]} for p in pick_list(db, "music", login_mode=False)]
    active = None
    try:
        active = config_manager.get_active_media_server()
    except Exception:  # noqa: BLE001
        active = None
    servers = [{"id": s, "name": B.SOURCE_NAMES[s], "on": B.enabled(config_manager.get, s),
                "active": s == active} for s in B.SOURCES]
    return jsonify({"success": True, "profiles": profiles, "addresses": _addresses(),
                    "bridge": servers, "transcode_format": str(config_manager.get("music_apps.transcode_format",
                                                                                   "mp3") or "mp3"),
                    "transcode_slots": X.clamp_jobs(config_manager.get("music_apps.transcode_slots",
                                                                       X.MAX_JOBS)),
                    "slots_range": [X.MIN_JOBS, X.MOST_JOBS],
                    "formats": list(X.DEFAULT_CHOICES), "ffmpeg": bool(X.ffmpeg()),
                    "on_the_fly_enabled": OTF.enabled(config_manager.get),
                    "on_the_fly_ttl_days": OTF.ttl_days(config_manager.get),
                    "on_the_fly_promote_wishlist": OTF.promote_wishlist(config_manager.get),
                    "show_daily_mixes": bool(config_manager.get("music_apps.show_daily_mixes", True)),
                    "show_missing_album_tracks": bool(
                        config_manager.get("music_apps.show_missing_album_tracks", False)),
                    "show_unowned_catalogue": bool(
                        config_manager.get("music_apps.show_unowned_catalogue", False))})


@bp.route("/api/devices/music-apps", methods=["POST"])
@admin_only
@recent_auth
def set_up_music_app():
    """{profile_id, name?} -> a music app, paired to that profile at once:
    the server address, the username, an app password and an api key, all
    shown this once (and in the QR). the app shows up under Paired devices
    and is unpaired from there."""
    from core.connect import device_tokens as T
    from core.connect.addresses import payload_text
    from core.connect.pick import may_use
    from core.subsonic import store as S
    body = request.get_json(silent=True) or {}
    try:
        profile_id = int(body.get("profile_id") or 0)
    except (TypeError, ValueError):
        profile_id = 0
    db = get_database()
    profile = db.get_profile(profile_id) if profile_id else None
    if not profile or not may_use(db, profile, T.KIND_MUSIC):
        return jsonify({"success": False, "error": _t(
            "musicApps.pickProfile", "Pick a profile that may use music apps")}), 400
    name = str(body.get("name") or "").strip()[:80] or "Music app"
    token, device_id = T.create(db, name=name, platform="", app="Music app", kind=T.KIND_MUSIC,
                                ip=request.remote_addr or "")
    if not T.pick_profile(db, device_id, profile_id):
        T.revoke(db, device_id)
        return jsonify({"success": False, "error": _t(
            "musicApps.setupFailed", "Couldn't set the app up. Try again.")}), 500
    password = S.new_app_password()
    S.save_app_password(db, device_id, profile_id, password, config_manager._encrypt_value)
    addresses = _addresses()
    server = next((a["url"] for a in addresses if a["kind"] == "remote"), None) or (
        addresses[0]["url"] if addresses else request.host_url.rstrip("/"))
    username = profile.get("name") or ""
    qr = payload_text({"type": "soulsync-music-app", "server": server, "username": username,
                       "password": password, "apiKey": token})
    _audit("music_app_set_up", detail=name, target_id=profile_id, target_name=username)
    return jsonify({"success": True, "device_id": device_id, "name": name, "server": server,
                    "addresses": addresses, "username": username, "password": password,
                    "api_key": token, "qr_text": qr}), 201


@bp.route("/api/devices/music-apps/settings", methods=["PUT"])
@admin_only
def save_music_app_settings():
    """{bridge: {plex|jellyfin|navidrome: bool}, transcode_format?, transcode_slots?}"""
    from core.subsonic import bridge as B
    from core.subsonic import on_the_fly as OTF
    from core.subsonic import transcode as X
    body = request.get_json(silent=True) or {}
    bridge = body.get("bridge") or {}
    if not isinstance(bridge, dict):
        return jsonify({"success": False, "error": _t(
            "musicApps.bridgeNotObject", "bridge: send an object")}), 400
    for source, on in bridge.items():
        if source not in B.SOURCES:
            return jsonify({"success": False, "error": _t(
                "musicApps.unknownServer", "Unknown media server: {{source}}", source=source)}), 400
        config_manager.set(B.setting_key(source), bool(on))
    fmt = body.get("transcode_format")
    if fmt is not None:
        if fmt not in X.DEFAULT_CHOICES:
            return jsonify({"success": False, "error": _t(
                "musicApps.pickFormat", "Pick mp3, opus or aac")}), 400
        config_manager.set("music_apps.transcode_format", fmt)
    slots = body.get("transcode_slots")
    if slots is not None:
        if isinstance(slots, bool) or not isinstance(slots, int) or not X.MIN_JOBS <= slots <= X.MOST_JOBS:
            return jsonify({"success": False, "error": _t(
                "musicApps.slotsRange", "Songs converted at once: pick {{min}} to {{max}}",
                min=X.MIN_JOBS, max=X.MOST_JOBS)}), 400
        config_manager.set("music_apps.transcode_slots", slots)
    if "on_the_fly_enabled" in body:
        config_manager.set("music_apps.on_the_fly_enabled", bool(body["on_the_fly_enabled"]))
    if "on_the_fly_ttl_days" in body:
        ttl = body["on_the_fly_ttl_days"]
        if isinstance(ttl, bool) or not isinstance(ttl, int) or not OTF.MIN_TTL_DAYS <= ttl <= OTF.MAX_TTL_DAYS:
            return jsonify({"success": False, "error": _t(
                "musicApps.ttlRange", "Keep temporary files for: pick {{min}} to {{max}} days",
                min=OTF.MIN_TTL_DAYS, max=OTF.MAX_TTL_DAYS)}), 400
        config_manager.set("music_apps.on_the_fly_ttl_days", ttl)
    if "show_daily_mixes" in body:
        config_manager.set("music_apps.show_daily_mixes", bool(body["show_daily_mixes"]))
    if "show_unowned_catalogue" in body:
        config_manager.set("music_apps.show_unowned_catalogue", bool(body["show_unowned_catalogue"]))
    if "show_missing_album_tracks" in body:
        config_manager.set("music_apps.show_missing_album_tracks", bool(body["show_missing_album_tracks"]))
    if "on_the_fly_promote_wishlist" in body:
        config_manager.set("music_apps.on_the_fly_promote_wishlist", bool(body["on_the_fly_promote_wishlist"]))
    _audit("music_apps_settings", detail=json.dumps({"bridge": bridge, "format": fmt, "slots": slots,
                                                     "otf": body.get("on_the_fly_enabled")},
                                                    sort_keys=True)[:200])
    return music_apps_view()
