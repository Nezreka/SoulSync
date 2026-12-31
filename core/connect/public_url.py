"""proving an https address leads to this very server (a cloudflare tunnel,
or any proxy in front of SoulSync).

``GET /api/devices/whoami?c=<challenge>`` answers with an Ed25519 signature
by the server's own key over a fixed label, the caller's challenge and the
public address this server has saved. two callers:

* this server, before it saves a tunnel address: it fetches the address
  itself and checks the signature against its own key. a lookalike host
  can't sign, so "it answered" means "it answered as us".
* the app, before it sends its device token through that address: it
  checks the signature against the key it pinned at pairing, and that the
  signed address is the one it dialed. a host that relays to the real
  server under another name fails that second check.

the signed message can't be mistaken for anything else the key signs: the
presence headers and the sealed answer have their own shapes, and this one
starts with its own label.

tunnel requests reach SoulSync from cloudflared on this machine, so they
look like home visits. ``via_cloudflare`` is how web_server tells them apart
and holds them to the same rules as the connect port.
"""

from __future__ import annotations

import re
import secrets
import time
from typing import Any, Callable, Dict, Mapping, Optional

from core.devices_i18n import _t

WHOAMI_PATH = "/api/devices/whoami"
LABEL = "soulsync-whoami-v1"
_CHALLENGE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
VERIFIED_KEY = "connect.public_url_verified"


def clean_challenge(raw: Any) -> Optional[str]:
    text = str(raw or "")
    return text if _CHALLENGE.match(text) else None


def new_challenge() -> str:
    return secrets.token_urlsafe(24)


def message(challenge: str, public_url: str) -> bytes:
    return f"{LABEL}\n{challenge}\n{public_url or ''}".encode("utf-8")


def answer(identity, challenge: str, public_url: str) -> Dict[str, Any]:
    """what /api/devices/whoami says. the fingerprint is public (it is in
    the certificate logs); the full lookup id and the key stay out."""
    return {"soulsync_whoami": 1, "c": challenge, "fingerprint": identity.fingerprint,
            "public_url": public_url or "", "sig": identity.sign(message(challenge, public_url))}


def verify(public_key_raw: bytes, body: Any, challenge: str) -> bool:
    """the body is a whoami answer to this challenge, signed by this key."""
    if not isinstance(body, dict) or body.get("soulsync_whoami") != 1:
        return False
    if body.get("c") != challenge:
        return False
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    from core.connect.identity import b64url_decode
    try:
        sig = b64url_decode(str(body.get("sig") or ""))
        Ed25519PublicKey.from_public_bytes(public_key_raw).verify(
            sig, message(challenge, str(body.get("public_url") or "")))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


# ── the server checking a tunnel address ─────────────────────────────────

def _words_for_status(url: str, status: int, body_text: str, headers: Mapping[str, str]) -> Dict[str, Any]:
    low = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    if status == 530 and "1033" in body_text:
        return {"code": "tunnel_down", "words": _t(
            "reach.tunnel.down",
            "Cloudflare has {{url}}, but the tunnel isn't connected. Start cloudflared on this "
            "server (or its container) and check again.",
            url=url)}
    if status in (502, 504) or (status == 530 and "1016" in body_text):
        return {"code": "tunnel_no_origin", "words": _t(
            "reach.tunnel.noOrigin",
            "The tunnel is up but can't reach SoulSync. Check the public hostname's service: "
            "HTTP to this server's web port (like localhost:8008, or soulsync:8008 in Docker).")}
    if low.get("cf-mitigated") == "challenge" or (status == 403 and "challenge" in body_text.lower()):
        return {"code": "challenge", "words": _t(
            "reach.tunnel.challenge",
            "Cloudflare showed a bot check instead of SoulSync. Apps can't solve it: turn off "
            "Bot Fight Mode for this hostname, or skip it for /api/ and /rest/.")}
    if status in (401, 403) or "cloudflareaccess.com" in low.get("location", ""):
        return {"code": "blocked", "words": _t(
            "reach.tunnel.blocked",
            "{{url}} answered with a sign-in or a block ({{status}}). Something in front of "
            "SoulSync (Cloudflare Access, a firewall rule) turned the check away. Let "
            "/api/devices/ and /rest/ through, or the app can't get in either.",
            url=url, status=status)}
    return {"code": "not_soulsync", "words": _t(
        "reach.tunnel.notSoulsync",
        "Something answered at {{url}} (status {{status}}), but it isn't SoulSync. Check the "
        "public hostname points at this server's web port.",
        url=url, status=status)}


def check(url: str, identity, *, fetch: Optional[Callable[..., Any]] = None,
          timeout: float = 10.0) -> Dict[str, Any]:
    """fetch the address's whoami with a fresh challenge and check the
    answer is signed by this server's key. {ok, code, words, ms?}."""
    from core.connect.addresses import clean_url
    from core.connect.reachability import _failed

    clean, why = clean_url(url)
    if why or not clean:
        return {"ok": False, "code": "bad_url",
                "words": why or _t("addresses.typeAddress", "Type the address first.")}
    if not clean.startswith("https://"):
        return {"ok": False, "code": "not_https", "words": _t(
            "reach.tunnel.httpsOnly",
            "Use the https:// address. A tunnel or proxy gives you one; plain http would send "
            "everything readable across the internet.")}
    if fetch is None:
        import requests
        fetch = requests.get
    challenge = new_challenge()
    started = time.monotonic()
    try:
        resp = fetch(clean + WHOAMI_PATH, params={"c": challenge}, timeout=timeout,
                     headers={"Accept": "application/json"}, allow_redirects=False)
    except Exception as exc:  # noqa: BLE001 - every failure gets words
        out = _failed(exc, clean)
        if out["code"] == "unreachable":
            out["words"] = _t(
                "reach.tunnel.unreachable",
                "Couldn't connect to {{url}}. Check the name is right and the tunnel "
                "is running.",
                url=clean)
        return out
    ms = int((time.monotonic() - started) * 1000)
    status = int(getattr(resp, "status_code", 0) or 0)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = None
    if status == 200 and isinstance(body, dict) and body.get("soulsync_whoami") == 1:
        if verify(identity.public_key_bytes, body, challenge):
            return {"ok": True, "code": "ok", "elapsed_ms": ms, "url": clean,
                    "words": _t("reach.tunnel.answered",
                                "{{url}} answered as this server in {{ms}} ms.",
                                url=clean, ms=ms)}
        other = str(body.get("fingerprint") or "")[:12]
        if other:
            words = _t("reach.tunnel.otherServerFp",
                       "{{url}} leads to a different SoulSync (fingerprint {{fingerprint}}). "
                       "Point the tunnel at this server.",
                       url=clean, fingerprint=other)
        else:
            words = _t("reach.tunnel.otherServer",
                       "{{url}} leads to a different SoulSync. Point the tunnel at this server.",
                       url=clean)
        return {"ok": False, "code": "other_server", "words": words}
    try:
        text = resp.text[:2000] if isinstance(getattr(resp, "text", ""), str) else ""
    except Exception:  # noqa: BLE001
        text = ""
    out = _words_for_status(clean, status, text, getattr(resp, "headers", {}) or {})
    return {"ok": False, **out}


# ── tunnel requests ──────────────────────────────────────────────────────

def via_cloudflare(headers: Mapping[str, str]) -> bool:
    """a request cloudflare passed on: cloudflared adds these to every one.
    a home visitor could add them by hand, but that only gets it treated
    more strictly, never less."""
    return bool(headers.get("Cf-Connecting-Ip") or headers.get("Cf-Ray"))


def client_ip(remote_addr: str, headers: Mapping[str, str]) -> str:
    """who is really asking. through the tunnel the socket is cloudflared's
    (this machine or the docker network), so its own header is the visitor;
    only believed when the socket is a home one, never from the internet."""
    from core.connect.addresses import is_home_address

    ip = remote_addr or ""
    near = ip.startswith("127.") or ip == "::1" or is_home_address(ip)
    forwarded = str(headers.get("Cf-Connecting-Ip") or "").strip()
    if near and forwarded and len(forwarded) <= 64:
        return forwarded
    return ip


__all__ = ["WHOAMI_PATH", "LABEL", "VERIFIED_KEY", "clean_challenge", "new_challenge", "message",
           "answer", "verify", "check", "via_cloudflare", "client_ip"]
