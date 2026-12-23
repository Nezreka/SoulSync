"""The presence client — DESIGN-CONNECT v0 sections 3 and 4.

SoulSync's persistent outgoing connection to connect.ssync.net, run in
a background thread (websocket-client). It:

* authenticates with the server's own Ed25519 identity (signed headers
  over a single-use challenge nonce, exactly as the service verifies);
* says hello, negotiates protocol version 1, and learns its observed
  public IP from the welcome;
* registers every live invite code (by code_hash, from the device
  invite store), and re-registers them all on every reconnect —
  registrations are connection-scoped;
* answers lookups: for a code that is still live it builds the sealed
  answer (address list built fresh, certificate fingerprint from the
  provider) and relays it; for anything else it answers lookup_failed,
  and the service turns that into the same generic error as every
  other failure;
* reports redemptions so the service drops the registration at once;
* claims, approves and denies device-started short codes (section 11)
  when the service advertises ``device_codes`` in its welcome;
* keeps the friend servers' link hashes registered and answers lookups
  for them (section 12) when the welcome advertises ``server_links``;
* reconnects with backoff (1s doubling to 60s, with jitter) — except
  when displaced: if another connection for the same lookup_id takes
  over, this copy stands down for good and logs why (a restored backup
  running alongside the original is the usual cause).

The invite store is reached through two callables so this module
stays independent of the database: ``registrations_provider()`` ->
[(code_hash, ttl_seconds)] and ``is_live(code_hash)`` -> bool.
:mod:`core.connect.rendezvous` wires them to the device invite codes.
"""
from __future__ import annotations

import json
import logging
import random
import secrets
import threading
import time

import requests
import websocket

from . import answer as connect_answer
from .identity import ServerIdentity, b64url_decode, b64url_encode

log = logging.getLogger("soulsync.connect.presence")

PROTOCOL_VERSIONS = [1]
DISPLACED_CLOSE_CODE = 4000
# section 11: the feature flag the service puts in its welcome
FEATURE_DEVICE_CODES = "device_codes"
# section 12: long-lived link registrations for friend servers
FEATURE_SERVER_LINKS = "server_links"
# how long a claim waits for claim_ok / claim_failed
CLAIM_TIMEOUT = 10.0


class _Busy(Exception):
    """the service's 429, with how long it asked us to stay away"""

    def __init__(self, resp):
        super().__init__("rate limited")
        try:
            self.wait = float((resp.json().get("error") or {}).get("retry_after_seconds") or 0)
        except Exception:  # noqa: BLE001 - a 429 without our envelope still means wait
            self.wait = 0.0
        self.wait = min(max(self.wait, 0.0), 600.0)


def _pause(backoff: float, asked_to_wait: float = 0.0) -> float:
    """how long to stay away before the next try. after a service restart
    every server comes back at once, so the wait it asked for gets a wide
    spread on top: all of them returning on the same second would fill the
    next window too"""
    if asked_to_wait:
        return max(asked_to_wait, backoff) + random.uniform(0, 60.0)
    return backoff + random.uniform(0, backoff / 2)


class PresenceClient:
    def __init__(
        self,
        service_url: str,
        identity: ServerIdentity,
        *,
        registrations_provider,
        is_live,
        address_provider,
        cert_fingerprint_provider,
        links_provider=None,
        is_link=None,
        on_link_registered=None,
    ):
        """service_url is the https base (e.g. https://connect.ssync.net).
        address_provider(observed_public_ip) -> list[str];
        cert_fingerprint_provider() -> lowercase hex SHA-256 of the
        server's TLS certificate.
        links_provider() -> [link_hash]; is_link(link_hash) -> bool;
        on_link_registered(link_hash): friend servers (section 12)."""
        self._http_base = service_url.rstrip("/")
        self._ws_base = "wss://" + self._http_base.split("://", 1)[1]
        self._identity = identity
        self._registrations_provider = registrations_provider
        self._is_live = is_live
        self._address_provider = address_provider
        self._cert_fingerprint_provider = cert_fingerprint_provider
        self._links_provider = links_provider or (lambda: [])
        self._is_link = is_link or (lambda _hash: False)
        self._on_link_registered = on_link_registered or (lambda _hash: None)
        self.observed_public_ip: str | None = None
        self._ws: websocket.WebSocketApp | None = None
        self._send_lock = threading.Lock()
        self._stopped = threading.Event()
        self._displaced = False
        self._thread: threading.Thread | None = None
        # for Settings > Devices: is the service reachable right now, and if
        # not, the last reason in words (#2328)
        self.connected = False
        self.welcomed = False
        self.last_error: str | None = None
        # what the service said it can do, from its welcome (section 11.8)
        self.features: list[str] = []
        # claims waiting on their reply: request_id -> [Event, reply]
        self._claims: dict[str, list] = {}
        self._claims_lock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="connect-presence", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        if self._ws is not None:
            self._ws.close()

    def _run_loop(self) -> None:
        backoff = 1.0
        while not self._stopped.is_set():
            asked_to_wait = 0.0
            try:
                self._connect_once()
            except _Busy as exc:
                self.connected = False
                self.last_error = "The pairing service is busy. SoulSync tries again by itself."
                asked_to_wait = exc.wait
                log.warning("connect presence: the service asked to wait %.0fs", exc.wait)
            except Exception as exc:  # noqa: BLE001 - the loop must survive any transport failure
                self.connected = False
                self.last_error = _words(exc)
                log.exception("connect presence: connection attempt failed")
            if self._displaced:
                log.error(
                    "connect presence: another copy of this server connected and displaced this one; "
                    "standing down. is a restored backup running?"
                )
                return
            if self._stopped.is_set():
                return
            if self.welcomed:
                # a connection that worked and dropped: back to short waits.
                # the first is spread out, a service restart drops everyone at
                # the same moment
                self.welcomed, backoff = False, 1.0
                time.sleep(random.uniform(1.0, 10.0))
                continue
            time.sleep(_pause(backoff, asked_to_wait))
            backoff = min(backoff * 2, 60.0)

    def _connect_once(self) -> None:
        resp = requests.get(f"{self._http_base}/v1/presence/challenge", timeout=10)
        if resp.status_code == 429:
            raise _Busy(resp)
        resp.raise_for_status()
        nonce = resp.json()["nonce"]
        headers = self._identity.sign_request("GET", "/v1/presence", b"", nonce=nonce)
        headers["X-Server-Pubkey"] = self._identity.public_key
        header_lines = [f"{k}: {v}" for k, v in headers.items()]
        self._ws = websocket.WebSocketApp(
            f"{self._ws_base}/v1/presence",
            header=header_lines,
            on_open=self._on_open,
            on_message=self._on_message,
            on_close=self._on_close,
            on_error=self._on_error,
        )
        self._ws.run_forever(ping_interval=30, ping_timeout=10)

    # -- websocket callbacks -------------------------------------------------

    def _on_open(self, ws) -> None:
        self._send({"type": "hello", "versions": PROTOCOL_VERSIONS})

    def _on_close(self, ws, code, reason) -> None:
        self.connected = False
        self.features = []
        if code == DISPLACED_CLOSE_CODE:
            self._displaced = True

    def _on_error(self, ws, error) -> None:
        self.connected = False
        self.last_error = _words(error)
        log.warning("connect presence: websocket error: %s", error)

    def _on_message(self, ws, message: str) -> None:
        try:
            data = json.loads(message)
        except ValueError:
            return
        self._dispatch(data)

    # -- protocol ---------------------------------------------------------

    def _dispatch(self, data: dict) -> None:
        mtype = data.get("type")
        if mtype == "welcome":
            self.observed_public_ip = data.get("observed_ip")
            feats = data.get("features")
            self.features = [str(f) for f in feats] if isinstance(feats, list) else []
            self.connected = self.welcomed = True
            self.last_error = None
            self._register_all()
            self._register_links()
        elif mtype == "link_registered":
            try:
                self._on_link_registered(str(data.get("link_hash") or ""))
            except Exception:  # noqa: BLE001 - the connection outlives a failed bookkeeping step
                log.exception("connect presence: link registration not recorded")
        elif mtype == "lookup":
            self._send(self.handle_lookup(data))
        elif mtype in ("claim_ok", "claim_failed"):
            self._claim_reply(data)
        elif mtype == "error":
            log.warning("connect presence: service error: %s", data.get("error", {}).get("code"))

    def _register_all(self) -> None:
        for code_hash_hex, ttl_seconds in self._registrations_provider():
            self._send({"type": "register", "code_hash": code_hash_hex, "ttl_seconds": ttl_seconds})

    def _register_links(self) -> None:
        if not self.server_links_available():
            return
        try:
            hashes = list(self._links_provider())
        except Exception:  # noqa: BLE001 - codes still work without the links
            log.exception("connect presence: friend links not registered")
            return
        for link_hash in hashes:
            self.register_link(link_hash)

    def _answers(self, hash_hex: str) -> bool:
        """a live code first, then a link (12.5)"""
        if self._is_live(hash_hex):
            return True
        try:
            return bool(self._is_link(hash_hex))
        except Exception:  # noqa: BLE001
            log.exception("connect presence: link lookup failed")
            return False

    def handle_lookup(self, data: dict) -> dict:
        """Build the reply to one lookup prompt: a sealed answer for a
        live code or a friend's link, lookup_failed for anything else."""
        request_id = data.get("request_id", "")
        failed = {"type": "lookup_failed", "request_id": request_id}
        code_hash_hex = data.get("code_hash", "")
        if not self._answers(code_hash_hex):
            return failed
        try:
            app_public = b64url_decode(data.get("reply_key", ""))
            if len(app_public) != 32:
                return failed
        except Exception:  # noqa: BLE001 - a malformed key is a failed lookup
            return failed
        sealed = connect_answer.build_sealed_answer(
            self._identity,
            code_hash_hex,
            self._address_provider(self.observed_public_ip),
            self._cert_fingerprint_provider(),
            app_public,
        )
        return {"type": "answer", "request_id": request_id, "sealed": b64url_encode(sealed)}

    def state(self) -> dict:
        """where this connection stands, for Settings > Devices."""
        if self._displaced:
            return {"state": "displaced", "error": None}
        if self.connected:
            return {"state": "connected", "error": None}
        return {"state": "connecting", "error": self.last_error}

    # -- outbound API used by the rest of SoulSync ---------------------------

    def register_code(self, code_hash_hex: str, ttl_seconds: int) -> None:
        """Register one freshly minted code. If the connection is down
        this is a no-op by design: the reconnect re-registers every
        live code from the store."""
        self._send({"type": "register", "code_hash": code_hash_hex, "ttl_seconds": ttl_seconds})

    def report_redeemed(self, code_hash_hex: str) -> None:
        self._send({"type": "redeemed", "code_hash": code_hash_hex})

    # -- section 12: friend server links -------------------------------------

    def server_links_available(self) -> bool:
        return bool(self.connected and FEATURE_SERVER_LINKS in self.features)

    def register_link(self, link_hash_hex: str) -> None:
        """no-op while disconnected or when the service doesn't do links:
        the next welcome that does registers every one"""
        if self.server_links_available():
            self._send({"type": "register_link", "request_id": secrets.token_hex(16), "link_hash": link_hash_hex})

    def unregister_link(self, link_hash_hex: str) -> None:
        if self.server_links_available():
            self._send({"type": "unregister_link", "link_hash": link_hash_hex})

    # -- section 11: device-started short codes ------------------------------

    def device_codes_available(self) -> bool:
        return bool(self.connected and FEATURE_DEVICE_CODES in self.features)

    def claim(self, short_code: str, *, timeout: float = CLAIM_TIMEOUT) -> dict | None:
        """claim a waiting device's short code. the claim_ok reply (with its
        request_id) when the service bound it to this server; None for
        claim_failed, no answer in time, or no connection. every failure is
        the same None, like the service's own generic claim_failed."""
        if not self.device_codes_available():
            return None
        request_id = secrets.token_hex(16)
        waiter = [threading.Event(), None]
        with self._claims_lock:
            self._claims[request_id] = waiter
        try:
            self._send({"type": "claim", "request_id": request_id, "short_code": short_code})
            waiter[0].wait(timeout)
        finally:
            with self._claims_lock:
                self._claims.pop(request_id, None)
        reply = waiter[1]
        if not isinstance(reply, dict) or reply.get("type") != "claim_ok":
            return None
        return reply

    def _claim_reply(self, data: dict) -> None:
        with self._claims_lock:
            waiter = self._claims.get(str(data.get("request_id") or ""))
        if waiter is not None:
            waiter[1] = data
            waiter[0].set()

    def seal_for_device(self, session_hash_hex: str, device_public_raw: bytes, grant: str) -> bytes:
        """the sealed answer for a linked device (11.3, 11.4): the normal
        answer, bound to the session hash in place of a code hash, carrying
        the grant inside the seal"""
        return connect_answer.build_sealed_answer(
            self._identity,
            session_hash_hex,
            self._address_provider(self.observed_public_ip),
            self._cert_fingerprint_provider(),
            device_public_raw,
            grant=grant,
        )

    def approve(self, request_id: str, short_code: str, sealed: bytes) -> None:
        """hand the service the sealed answer for the device's next poll"""
        self._send({"type": "approve", "request_id": request_id, "short_code": short_code,
                    "sealed_answer": b64url_encode(sealed)})

    def deny(self, short_code: str) -> None:
        self._send({"type": "deny", "short_code": short_code})

    def _send(self, payload: dict) -> None:
        ws = self._ws
        if ws is None:
            return
        with self._send_lock:
            try:
                ws.send(json.dumps(payload))
            except Exception:  # noqa: BLE001 - a dead socket is the reconnect loop's problem
                log.debug("connect presence: send failed (connection down?)", exc_info=True)


def _words(exc) -> str:
    """an error as one short line, never a traceback."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return text[:200]
