"""link a device by the code on its screen (DESIGN-CONNECT section 11).

a TV or phone that doesn't know its server yet asks connect.ssync.net for a
short code and shows it (``XXX-XXX``). someone signed in here types it on
the "Link a device" page; this server claims it over its presence
connection, shows who is asking (device name and app, from the claim_ok),
and on approval mints a fresh, normal device invite code (the grant) and
seals it inside the usual answer, bound to the session hash the service
gave the device. the device opens it, runs Verify, and redeems the grant
at /api/devices/redeem like a typed code.

who may claim (11.6, Boulder Dec 19):

- ``connect.profiles_pair_own_devices`` off (the default): admins only, and
  the grant carries no profile: the device picks one as it always has
- on: any signed-in profile with "Use music apps" may claim, and the grant
  binds the device to the CLAIMER's own profile (admins too), so it skips
  the pick (11.5). nobody can claim onto someone else's profile

claims live in memory for the code's life (10 minutes) and only the
profile that claimed one may approve or deny it. failed claims count
against the claimer: 5 an hour, matching the service's own limit (11.7).
"""

from __future__ import annotations

import secrets
import threading
import time
from typing import Any, Dict, Optional

from core.security.rate_limit import AttemptLimiter

SETTING_OWN_DEVICES = "connect.profiles_pair_own_devices"
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LENGTH = 6
CLAIM_LIFETIME = 10 * 60
_READS_AS = {"I": "1", "L": "1", "O": "0"}

_claims: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()
_failed = AttemptLimiter(max_attempts=5, window_seconds=3600)


def normalize(raw: Any) -> Optional[str]:
    """the 6 symbols someone typed, canonical (uppercase, no dash, I/L as 1,
    O as 0), or None when it can't be a short code"""
    if not isinstance(raw, str):
        return None
    out = []
    for ch in raw.upper():
        if ch in " -\t":
            continue
        ch = _READS_AS.get(ch, ch)
        if ch not in ALPHABET:
            return None
        out.append(ch)
    code = "".join(out)
    return code if len(code) == LENGTH else None


def display(code: str) -> str:
    return f"{code[:3]}-{code[3:]}"


def own_devices_on(config_get) -> bool:
    try:
        return bool(config_get(SETTING_OWN_DEVICES, False))
    except Exception:  # noqa: BLE001 - unreadable reads as off
        return False


def may_claim(db, profile: Optional[Dict[str, Any]], *, is_admin: bool, own_devices: bool) -> bool:
    """admins always; with the setting on, any profile that may use the apps.
    never the guest"""
    if not profile or profile.get("is_guest"):
        return False
    if is_admin:
        return True
    if not own_devices:
        return False
    from core.connect import device_tokens as T
    from core.connect.pick import may_use
    return may_use(db, profile, T.KIND_MUSIC)


def binds_profile(*, own_devices: bool) -> bool:
    """with the setting on, the device joins as whoever approved it"""
    return bool(own_devices)


# ── the claims ───────────────────────────────────────────────────────────

def _sweep(now: float) -> None:
    for cid in [c for c, v in _claims.items() if v["expires_at"] <= now]:
        _claims.pop(cid, None)


def failed_claims_locked(profile_id: int, now: Optional[float] = None) -> tuple[bool, int]:
    now = time.time() if now is None else now
    return _failed.is_locked(str(profile_id), now)


def record_failed_claim(profile_id: int, now: Optional[float] = None) -> None:
    _failed.record_failure(str(profile_id), time.time() if now is None else now)


def remember(reply: Dict[str, Any], short_code: str, *, claimer_id: int, bind: bool,
             now: Optional[float] = None) -> Dict[str, Any]:
    """keep a claim_ok until it's approved, denied or runs out. returns the
    public view, with its claim_id"""
    now = time.time() if now is None else now
    claim_id = secrets.token_urlsafe(18)
    row = {
        "claim_id": claim_id,
        "request_id": str(reply.get("request_id") or ""),
        "short_code": short_code,
        "device_name": str(reply.get("device_name") or "").strip()[:80] or "A device",
        "app": str(reply.get("app") or "").strip()[:80],
        "app_version": str(reply.get("app_version") or "").strip()[:40],
        "device_pubkey": str(reply.get("device_pubkey") or ""),
        "session_hash": str(reply.get("session_hash") or "").lower(),
        "claimer_id": int(claimer_id),
        "bind": bool(bind),
        "expires_at": now + CLAIM_LIFETIME,
    }
    with _lock:
        _sweep(now)
        _claims[claim_id] = row
    return public(row, now)


def take(claim_id: str, claimer_id: int, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """the claim, removed, when it's live and this profile made it"""
    now = time.time() if now is None else now
    with _lock:
        _sweep(now)
        row = _claims.get(str(claim_id or ""))
        if row is None or row["claimer_id"] != int(claimer_id):
            return None
        return _claims.pop(row["claim_id"])


def public(row: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    return {"claim_id": row["claim_id"], "code": display(row["short_code"]),
            "device_name": row["device_name"], "app": row["app"], "app_version": row["app_version"],
            "binds_profile": row["bind"], "seconds_left": max(0, int(row["expires_at"] - now))}


def valid_reply(reply: Dict[str, Any]) -> bool:
    """a claim_ok we can seal an answer for: a 32-byte X25519 key and a
    64-hex session hash"""
    from core.connect.identity import b64url_decode
    try:
        key = b64url_decode(str(reply.get("device_pubkey") or ""))
    except Exception:  # noqa: BLE001
        return False
    h = str(reply.get("session_hash") or "").lower()
    return len(key) == 32 and len(h) == 64 and all(c in "0123456789abcdef" for c in h)


def _reset_for_tests() -> None:
    with _lock:
        _claims.clear()
    global _failed
    _failed = AttemptLimiter(max_attempts=5, window_seconds=3600)


__all__ = ["SETTING_OWN_DEVICES", "LENGTH", "CLAIM_LIFETIME", "normalize", "display", "own_devices_on",
           "may_claim", "binds_profile", "failed_claims_locked", "record_failed_claim", "remember", "take",
           "public", "valid_reply"]
