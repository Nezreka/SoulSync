"""asking the connect service for a server's sealed answer, the way a paired
app does (DESIGN-CONNECT 3): a hash and a one-time key go out, a sealed
answer comes back that only this process can open. friend servers use it for
the first link (an invite code's hash) and to find each other again (a link
hash, 12.5).
"""

from __future__ import annotations

from typing import Any, Dict

from . import answer, sealing
from .identity import b64url_decode, b64url_encode

UNKNOWN = "unknown_or_expired_code"
RATE_LIMITED = "rate_limited"
NO_SERVICE = "no_service"
BAD_ANSWER = "bad_answer"


class LookupFailed(Exception):
    """``code``: one of the four above. unknown, expired, offline and
    unlinked are one code on purpose, the service never says which."""

    def __init__(self, code: str, retry_after: int = 0):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def _sealed_bytes(encoded: Any) -> bytes:
    text = str(encoded or "").strip()
    if len(text) % 2 == 0 and text and all(c in "0123456789abcdefABCDEF" for c in text):
        return bytes.fromhex(text)
    return b64url_decode(text)


def find(service_url: str, hash_hex: str, *, post=None, timeout: float = 20.0) -> Dict[str, Any]:
    """the verified payload for this hash. raises LookupFailed."""
    if post is None:
        import requests
        post = requests.post
    private, public = sealing.generate_reply_keypair()
    try:
        resp = post(service_url.rstrip("/") + "/v1/lookup",
                    json={"code_hash": hash_hex, "reply_key": b64url_encode(public)}, timeout=timeout)
        body = resp.json()
    except Exception as exc:  # noqa: BLE001 - no internet, a proxy page, a timeout: all "not reached"
        raise LookupFailed(NO_SERVICE) from exc
    if not isinstance(body, dict):
        raise LookupFailed(NO_SERVICE)
    if resp.status_code != 200:
        error = body.get("error") if isinstance(body.get("error"), dict) else {}
        code = error.get("code")
        if code == RATE_LIMITED:
            try:
                wait = int(error.get("retry_after_seconds") or 60)
            except (TypeError, ValueError):
                wait = 60
            raise LookupFailed(RATE_LIMITED, wait)
        raise LookupFailed(UNKNOWN if code == UNKNOWN or resp.status_code == 404 else NO_SERVICE)
    try:
        return answer.open_answer(private, hash_hex, _sealed_bytes(body.get("sealed_answer") or body.get("sealed")))
    except Exception as exc:  # noqa: BLE001 - anything that doesn't open and verify is one failure
        raise LookupFailed(BAD_ANSWER) from exc


__all__ = ["UNKNOWN", "RATE_LIMITED", "NO_SERVICE", "BAD_ANSWER", "LookupFailed", "find"]
