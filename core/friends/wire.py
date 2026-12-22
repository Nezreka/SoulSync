"""how two linked servers talk: https straight to the friend's connect port,
its certificate pinned, every request signed by the server that sends it.

the pin comes out of a sealed answer or an earlier contact, so a request
never leaves for a server that isn't the friend. the friend's addresses are
only ever ``<ip>.<their id>.connect.ssync.net`` names; the ip is read off the
name here, so nothing asks a dns server and a router that refuses home
addresses in dns answers (rebind protection) doesn't get in the way.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import time
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

from core.connect import dns_labels
from core.connect.identity import b64url_decode, canonical_request_string

PEER = "/api/friend-servers/peer"
LINK_PATH = PEER + "/link"
CONTACT_PATH = PEER + "/contact"
UNLINK_PATH = PEER + "/unlink"

LABEL = "soulsync-friend-v1"
ZONES = (".connect.ssync.net", ".staging.connect.ssync.net")
MAX_ADDRESSES = 12
MAX_BODY = 32 * 1024
# a stolen request is only good at the server it was signed for, over a
# connection pinned to that server: the time is a sanity check, not the lock
MAX_SKEW = 24 * 3600


def _split(url: Any, lookup_id: str) -> Optional[Tuple[str, int, str]]:
    """(ip, port, host) of a friend's address; None when it isn't one of
    that friend's own names, or points back at this machine."""
    try:
        parts = urlsplit(str(url or ""))
        host, port = parts.hostname or "", parts.port or 443
    except ValueError:
        return None
    if parts.scheme != "https" or parts.username or parts.password or parts.query or parts.path.strip("/"):
        return None
    label, _, rest = host.partition(".")
    if not any(rest == str(lookup_id)[:32] + zone for zone in ZONES):
        return None
    try:
        ip = ipaddress.ip_address(dns_labels.decode_label(label)[1])
    except ValueError:
        return None
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
        return None
    return str(ip), port, host


def clean_addresses(raw: Any, lookup_id: str) -> List[str]:
    out: List[str] = []
    for url in raw if isinstance(raw, list) else []:
        if isinstance(url, str) and url not in out and _split(url, lookup_id):
            out.append(url)
    return out[:MAX_ADDRESSES]


# ── signing ──────────────────────────────────────────────────────────────

def _message(to_id: str, path: str, stamp: str, nonce: str, body: bytes, method: str = "POST") -> str:
    return f"{LABEL}\n{to_id}\n" + canonical_request_string(method, path, stamp, nonce, body)


def sign(identity, to_id: str, path: str, body: bytes = b"", *, method: str = "POST") -> Dict[str, str]:
    """section 1's headers. what is signed also names who it is for, so one
    friend can't pass our request on to another."""
    import secrets
    stamp, nonce = str(int(time.time())), secrets.token_urlsafe(16)
    return {"X-Server-Id": identity.lookup_id, "X-Server-Timestamp": stamp, "X-Server-Nonce": nonce,
            "X-Server-Signature": identity.sign(_message(to_id, path, stamp, nonce, body, method))}


def signed_by(headers: Mapping[str, str], public_key: str, my_id: str, path: str, body: bytes,
              *, method: str = "POST", now: Optional[float] = None) -> bool:
    """this request was signed by ``public_key``, for this server."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        raw = b64url_decode(str(public_key or ""))
        if hashlib.sha256(raw).hexdigest() != headers.get("X-Server-Id"):
            return False
        stamp, nonce = str(headers.get("X-Server-Timestamp") or ""), str(headers.get("X-Server-Nonce") or "")
        if abs((time.time() if now is None else now) - int(stamp)) > MAX_SKEW:
            return False
        Ed25519PublicKey.from_public_bytes(raw).verify(
            b64url_decode(str(headers.get("X-Server-Signature") or "")),
            _message(my_id, path, stamp, nonce, body, method).encode("utf-8"))
    except (InvalidSignature, ValueError, TypeError):
        return False
    return True


# ── dialling ─────────────────────────────────────────────────────────────

class Unreachable(Exception):
    """none of the friend's addresses answered as the friend."""


def _post(ip: str, port: int, host: str, pin: str, path: str, body: bytes, headers: Dict[str, str],
          timeout: float) -> Tuple[int, bytes]:
    """one pinned https request. the certificate is checked by its
    fingerprint and nothing else, before a byte of the request is sent."""
    import urllib3
    with urllib3.HTTPSConnectionPool(
            ip, port, server_hostname=host, assert_hostname=False, cert_reqs="CERT_NONE",
            assert_fingerprint=pin, retries=False, maxsize=1,
            timeout=urllib3.Timeout(connect=min(5.0, timeout), read=timeout)) as pool:
        resp = pool.request("POST", path, body=body, redirect=False, preload_content=False,
                            headers={**headers, "Host": f"{host}:{port}", "Content-Type": "application/json",
                                     "Accept": "application/json"})
        try:
            return resp.status, resp.read(MAX_BODY + 1)
        finally:
            resp.release_conn()


_pools: Dict[Tuple[str, int, str, str], Any] = {}


def _pool(ip: str, port: int, host: str, pin: str):
    """one pinned connection pool per address: a stream asks for many pieces"""
    import urllib3
    key = (ip, port, host, pin)
    found = _pools.get(key)
    if found is None:
        found = _pools[key] = urllib3.HTTPSConnectionPool(
            ip, port, server_hostname=host, assert_hostname=False, cert_reqs="CERT_NONE",
            assert_fingerprint=pin, retries=False, maxsize=8, block=False,
            timeout=urllib3.Timeout(connect=5.0, read=60.0))
    return found


def fetch(identity, *, to_id: str, addresses: List[str], pin: str, path: str,
          headers: Optional[Dict[str, str]] = None) -> Tuple[Any, str]:
    """a signed GET at the friend, its answer left to stream: (response, the
    address that answered, best first next time). raises Unreachable"""
    if not pin:
        raise Unreachable("no certificate fingerprint")
    last = "no usable address"
    for url in clean_addresses(addresses, to_id):
        ip, port, host = _split(url, to_id)  # type: ignore[misc]
        try:
            resp = _pool(ip, port, host, pin).request(
                "GET", path, redirect=False, preload_content=False,
                headers={**(headers or {}), **sign(identity, to_id, path, b"", method="GET"),
                         "Host": f"{host}:{port}"})
        except Exception as exc:  # noqa: BLE001 - try the next address
            last = type(exc).__name__
            continue
        return resp, url
    raise Unreachable(last)


def send(identity, *, to_id: str, addresses: List[str], pin: str, path: str, payload: Dict[str, Any],
         timeout: float = 15.0) -> Tuple[int, Dict[str, Any]]:
    """(status, answer) from the first address where the friend answers.
    raises Unreachable."""
    if not pin:
        raise Unreachable("no certificate fingerprint")
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    last = "no usable address"
    for url in clean_addresses(addresses, to_id):
        ip, port, host = _split(url, to_id)  # type: ignore[misc] - clean_addresses kept only these
        try:
            status, raw = _post(ip, port, host, pin, path, body, sign(identity, to_id, path, body), timeout)
            answer = json.loads(raw) if len(raw) <= MAX_BODY else None
        except Exception as exc:  # noqa: BLE001 - refused, timed out, another certificate, not json: try the next
            last = type(exc).__name__
            continue
        if isinstance(answer, dict):
            return status, answer
        last = "not a SoulSync answer"
    raise Unreachable(last)


__all__ = ["fetch", "PEER", "LINK_PATH", "CONTACT_PATH", "UNLINK_PATH", "MAX_BODY", "clean_addresses", "sign",
           "signed_by", "Unreachable", "send"]
