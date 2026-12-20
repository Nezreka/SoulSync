"""home pairing never waits on Let's Encrypt.

reported Dec 2 2026 (Android 0.6.2 over tailscale): GET /api/devices/local/hello
said 503 not_ready, nothing listened on 8443, and the server log was full of
ACME 429s for ssync.net. local_hello returned None until the first public
certificate, and the https listener only started after it, so a server stuck
behind Let's Encrypt's weekly limit could not pair at all, not even at home.

now the server makes a self-signed certificate on the same key at first start,
serves 8443 with it and every sealed answer pins it. the app only trusts the
pin, so it works from anywhere on it (public address, presence, upnp). a
browser from outside still needs Require sign-in (the port gate, unchanged)
and the public certificate, and Settings says only the part that's missing.
a 429 is waited out until its retry time, kept on disk, instead of asked
again every 10 minutes forever."""
from __future__ import annotations

import datetime
import hashlib
import json
import re
import socket
import ssl
import time
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from flask import Flask

from core.connect import acme, answer, rendezvous as RV, sealing
from core.connect.acme import AcmeClient, CertificateStore, RateLimited, ensure_certificate, retry_until
from core.connect.identity import ServerIdentity
from tests.test_connect_certs import FakeCA, Resp, make_broker

DNS_ID = "abc123"
LIVE_HASH = "ab" * 32
NOW = 1_800_000_000.0


def spki(cert: x509.Certificate) -> bytes:
    return cert.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


class FakeCA429(FakeCA):
    """Let's Encrypt with ssync.net's weekly bucket empty: newOrder says 429."""

    def __init__(self, *, retry_after=None, detail=None):
        super().__init__()
        self.retry_after = retry_after
        self.detail = detail or (
            'too many certificates (50) already issued for "ssync.net" in the last 168h0m0s, '
            "retry after 2027-01-01 12:00:00 UTC: see https://letsencrypt.org/docs/rate-limits/"
        )

    def post(self, url, data=None, headers=None):
        if url.endswith("/order"):
            self.orders += 1
            h = {"Retry-After": self.retry_after} if self.retry_after is not None else {}
            return self._resp(429, {"type": "urn:ietf:params:acme:error:rateLimited",
                                    "detail": self.detail, "status": 429}, h)
        return super().post(url, data, headers)


# -- the local certificate -------------------------------------------------------


def test_the_local_certificate_is_on_the_public_key_and_kept(tmp_path):
    store = CertificateStore(tmp_path)
    assert store.local_fingerprint() == ""
    assert store.ensure_local_certificate(DNS_ID) is True
    leaf = store.local_leaf()
    # the same key the public certificate gets, so the app's key pin carries over
    assert spki(leaf) == store.load_key().public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert san.get_values_for_type(x509.DNSName) == [f"*.{DNS_ID}.connect.ssync.net"]
    first = store.local_fingerprint()
    assert store.ensure_local_certificate(DNS_ID) is False
    assert store.local_fingerprint() == first
    # a restart (a new store on the same folder) keeps it too
    assert CertificateStore(tmp_path).ensure_local_certificate(DNS_ID) is False


def test_the_local_certificate_is_remade_near_its_end_on_the_same_key(tmp_path):
    store = CertificateStore(tmp_path)
    store.ensure_local_certificate(DNS_ID)
    first, first_key = store.local_fingerprint(), spki(store.local_leaf())
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=acme.LOCAL_CERT_DAYS - 10)
    assert store.ensure_local_certificate(DNS_ID, now=later) is True
    assert store.local_fingerprint() != first
    assert spki(store.local_leaf()) == first_key
    # another name (a new identity) gets a new one
    assert store.ensure_local_certificate("ffff00") is True


def test_the_public_certificate_wins_once_it_is_issued_and_keeps_the_key(tmp_path):
    identity = ServerIdentity(key=bytes([11] * 32).hex())
    store = CertificateStore(tmp_path)
    store.ensure_local_certificate(DNS_ID)
    assert store.serving() == ("local", store.local_chain_path)
    assert store.serving_fingerprint() == store.local_fingerprint()
    assert store.fingerprint() == ""  # the public one, what presence and upnp use
    local_key = spki(store.local_leaf())

    broker, _ = make_broker(identity)
    assert ensure_certificate(store, dns_id_value=DNS_ID, broker=broker, directory_url="https://ca.test/directory",
                              http=FakeCA(), account_key=ec.generate_private_key(ec.SECP256R1())) is True
    assert store.serving() == ("public", store.chain_path)
    assert store.serving_fingerprint() == store.fingerprint() != store.local_fingerprint()
    # a phone paired on the local one learned this key, and accepts the public one by it
    assert spki(store.leaf()) == local_key


# -- 429s ------------------------------------------------------------------------


@pytest.mark.parametrize("headers,detail,kw,want", [
    ({"Retry-After": "7200"}, "", {}, NOW + 7200),
    ({"Retry-After": "Fri, 15 Jan 2027 08:00:00 GMT"}, "", {},
     datetime.datetime(2027, 1, 15, 8, tzinfo=datetime.timezone.utc).timestamp()),
    ({}, "blah, retry after 2027-01-10 18:54:24 UTC: see", {},
     datetime.datetime(2027, 1, 10, 18, 54, 24, tzinfo=datetime.timezone.utc).timestamp()),
    ({}, "", {"retry_after_seconds": 900}, NOW + 900),
    ({}, "nothing useful", {}, NOW + acme.DEFAULT_RATE_LIMIT_WAIT),
    ({"Retry-After": "1"}, "", {}, NOW + acme.MIN_RATE_LIMIT_WAIT),      # no storms
    ({"Retry-After": "99999999"}, "", {}, NOW + acme.MAX_RATE_LIMIT_WAIT),  # no forever
    ({"Retry-After": "60"}, "retry after 2027-01-10 18:54:24 UTC", {},   # the later one
     datetime.datetime(2027, 1, 10, 18, 54, 24, tzinfo=datetime.timezone.utc).timestamp()),
])
def test_retry_until_reads_every_way_a_429_says_when(headers, detail, kw, want):
    # the dated cases are read on Jan 9 2027, the rest at NOW
    dated = "2027" in detail + str(headers)
    now = datetime.datetime(2027, 1, 9, tzinfo=datetime.timezone.utc).timestamp() if dated else NOW
    assert retry_until(headers, detail, now=now, **kw) == pytest.approx(want)


def test_a_429_from_lets_encrypt_is_kept_and_not_asked_again_early(tmp_path, monkeypatch):
    monkeypatch.setattr(acme.time, "time", lambda: datetime.datetime(
        2027, 1, 1, 9, tzinfo=datetime.timezone.utc).timestamp())
    identity = ServerIdentity(key=bytes([12] * 32).hex())
    store = CertificateStore(tmp_path)
    broker, broker_http = make_broker(identity)
    ca = FakeCA429()
    kw = dict(dns_id_value=DNS_ID, broker=broker, directory_url="https://ca.test/directory", http=ca,
              account_key=ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(RateLimited) as err:
        ensure_certificate(store, **kw)
    noon = datetime.datetime(2027, 1, 1, 12, tzinfo=datetime.timezone.utc).timestamp()
    assert err.value.until == noon and err.value.source == "letsencrypt"
    assert ca.orders == 1 and broker_http.created == []  # no dns-01 spent on it

    # again, and after a restart: still waiting, and nobody is asked
    with pytest.raises(RateLimited):
        ensure_certificate(store, **kw)
    with pytest.raises(RateLimited):
        ensure_certificate(CertificateStore(tmp_path), **kw)
    assert ca.orders == 1

    # once the time comes it asks again, and a success clears the wait
    monkeypatch.setattr(acme.time, "time", lambda: noon + 1)
    assert ensure_certificate(store, **{**kw, "http": FakeCA()}) is True
    assert store.wait() is None and not store.wait_path.exists()


def test_the_broker_saying_slow_down_is_a_rate_limit_too(tmp_path):
    identity = ServerIdentity(key=bytes([13] * 32).hex())

    class Busy:
        def post(self, url, data=None, headers=None):
            return Resp(429, {"error": {"code": "dns01_limit", "message": "10 a day",
                                        "retry_after_seconds": 5000}})

    broker = acme.Dns01Broker("https://connect.ssync.net", identity, Busy())
    before = time.time()
    with pytest.raises(RateLimited) as err:
        broker.create("txt")
    assert err.value.source == "broker"
    assert before + 4990 < err.value.until < time.time() + 5010


def test_a_bad_nonce_is_tried_once_more(tmp_path):
    class NonceOnce(FakeCA):
        bad = 1

        def post(self, url, data=None, headers=None):
            if url.endswith("/account") and self.bad:
                self.bad -= 1
                return self._resp(400, {"type": "urn:ietf:params:acme:error:badNonce", "detail": "stale"})
            return super().post(url, data, headers)

    client = AcmeClient("https://ca.test/directory", ec.generate_private_key(ec.SECP256R1()), NonceOnce())
    client.ensure_account()
    assert client._account_url == "https://ca.test/acct/1"  # noqa: SLF001


# -- the home answers ---------------------------------------------------------------


class FakePresence:
    """never the real connect.ssync.net websocket"""
    made: list = []

    def __init__(self, *a, **k):
        self.kwargs = k
        FakePresence.made.append(self)

    def start(self):
        pass

    def state(self):
        return {"state": "connected", "error": None}


class NoRouter:
    """never the real ssdp"""
    made: list = []

    def __init__(self, port, cert_fingerprint_provider=None, udp_range_provider=None, **_kwargs):
        self.mapping = None
        self.external_port = None
        self.udp_ports = []
        self.fp = cert_fingerprint_provider
        self.udp_range_provider = udp_range_provider
        NoRouter.made.append(self)

    def start(self):
        pass

    def map_once(self):
        pass

    def stop(self):
        pass


class Cfg:
    def __init__(self, **values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture
def server(tmp_path, monkeypatch):
    import core.connect.upnp as upnp

    monkeypatch.delenv("SOULSYNC_CONNECT_DISABLE", raising=False)
    RV._reset_for_tests()
    FakePresence.made, NoRouter.made = [], []
    monkeypatch.setattr(RV, "PresenceClient", FakePresence)
    monkeypatch.setattr(upnp, "UpnpPortMapper", NoRouter)
    identity = ServerIdentity(key=bytes([14] * 32).hex())
    store = CertificateStore(tmp_path)
    monkeypatch.setattr(RV, "_identity_and_store", lambda gd, cm: (identity, store))
    monkeypatch.setattr(RV, "_registrations", lambda db: [(LIVE_HASH, 540)])
    monkeypatch.setattr(RV, "_lan_ips_with_hint", lambda cm=None: ["192.168.1.50"])
    monkeypatch.setattr(RV, "_best_public_ip", lambda observed=None: "203.0.113.9")
    monkeypatch.setattr(RV, "connect_tls_port", lambda cm=None: 8443)
    yield SimpleNamespace(identity=identity, store=store, tmp=tmp_path)
    RV._reset_for_tests()


def _answer(server):
    app_sk, app_pk = sealing.generate_reply_keypair()
    sealed = RV.local_answer(lambda: None, None, RV.local_selector(LIVE_HASH), app_pk)
    return answer.open_answer(app_sk, LIVE_HASH, sealed)


def test_hello_and_the_answer_work_on_the_local_certificate(server):
    assert RV.local_hello(lambda: None, None) is None  # nothing at all yet
    server.store.ensure_local_certificate(RV.dns_id(server.identity))
    hello = RV.local_hello(lambda: None, None)
    assert hello is not None and hello["lookup_id"] == server.identity.lookup_id
    payload = _answer(server)
    assert payload["cert_fingerprint"] == server.store.local_fingerprint()
    # home first, and the public address too: the app pins, so it works away from home
    assert "192-168-1-50" in payload["addresses"][0]
    assert any("203-0-113-9" in a for a in payload["addresses"])
    assert any("203-0-113-9" in a for a in RV.current_addresses(lambda: None, None))


def test_the_public_certificate_takes_over_the_pin(server):
    server.store.ensure_local_certificate(RV.dns_id(server.identity))
    broker, _ = make_broker(server.identity)
    ensure_certificate(server.store, dns_id_value=RV.dns_id(server.identity), broker=broker,
                       directory_url="https://ca.test/directory", http=FakeCA(),
                       account_key=ec.generate_private_key(ec.SECP256R1()))
    payload = _answer(server)
    assert payload["cert_fingerprint"] == server.store.fingerprint()
    assert any("203-0-113-9" in a for a in payload["addresses"])


def test_the_app_reaches_it_from_anywhere_on_the_local_certificate(server):
    """presence (the relay) and the router port come up on the local
    certificate, and both follow the certificate actually served."""
    server.store.ensure_local_certificate(RV.dns_id(server.identity))
    client = RV.start(lambda: None, None)
    assert client is FakePresence.made[0]
    assert client.kwargs["cert_fingerprint_provider"]() == server.store.local_fingerprint()
    cfg = Cfg()
    RV.set_upnp_enabled(True, lambda: None, cfg)
    assert len(NoRouter.made) == 1 and NoRouter.made[0].fp() == server.store.local_fingerprint()
    assert cfg.values[RV.UPNP_CONFIG_KEY] is True


def test_nothing_faces_the_internet_before_any_certificate(server):
    assert RV.start(lambda: None, None) is None and FakePresence.made == []
    RV.set_upnp_enabled(True, lambda: None, Cfg())
    assert NoRouter.made == []


@pytest.mark.parametrize("login,cert,wait,has,lacks", [
    (False, "local", "", ["turn on Require sign-in in Settings > Security", "public certificate"], []),
    (False, "public", "", ["turn on Require sign-in"], ["public certificate"]),
    (True, "local", "asks again in about 3 hours", ["waits for the public certificate", "about 3 hours"],
     ["Require sign-in"]),
    (True, "public", "", [], ["Require sign-in", "public certificate"]),
])
def test_a_browser_from_outside_is_told_only_what_is_missing(login, cert, wait, has, lacks):
    out = RV.browser_from_outside(Cfg(**{"security.require_login": login}), cert, wait)
    assert out["ready"] is (login and cert == "public")
    for text in has:
        assert text in out["words"]
    for text in lacks:
        assert text not in out["words"]


def test_the_cast_token_says_which_certificate_the_port_serves(server):
    """a chromecast checks CA trust, so the app casts from the home http
    origin while the connect port serves the local certificate."""
    import inspect

    import api.player_stream as ps

    assert re.search(r'^\s+"connect_tls": _connect_tls_kind\(\),\s*$',
                     inspect.getsource(ps.create_cast_token), re.M)
    assert ps._connect_tls_kind() == ""  # noqa: SLF001 - no listener
    server.store.ensure_local_certificate(RV.dns_id(server.identity))
    RV._start_https_listener(Flask(__name__), server.store, "127.0.0.1", 0)  # noqa: SLF001
    assert ps._connect_tls_kind() == "local"  # noqa: SLF001


# -- the real listener ----------------------------------------------------------------


def _peer_fingerprint(port: int) -> str:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with ctx.wrap_socket(raw, server_hostname="x") as tls:
            return hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()


def _https_get(port: int, path: str) -> tuple[int, dict]:
    import http.client

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read() or b"{}")
    finally:
        conn.close()


def test_a_429_still_pairs_end_to_end(server, monkeypatch):
    """the report, end to end: Let's Encrypt says 429, and still 8443 opens,
    hello answers over it, the certificate it serves is the one the sealed
    answer tells the app to pin, and presence starts so the app works from
    anywhere. the runtime sleeps until the retry time instead of hammering,
    and Settings says it in words."""
    import api.devices as devices

    ca = FakeCA429(retry_after="10800", detail='too many certificates (50) already issued for "ssync.net"')
    account_key = ec.generate_private_key(ec.SECP256R1())

    def fake_ensure(gd, cm):
        broker, _ = make_broker(server.identity)
        return acme.ensure_certificate(server.store, dns_id_value=RV.dns_id(server.identity), broker=broker,
                                       directory_url="https://ca.test/directory", http=ca, account_key=account_key)

    monkeypatch.setattr(RV, "ensure_certificate", fake_ensure)
    monkeypatch.setattr(RV, "_runtime_thread", object())
    monkeypatch.setattr(devices, "get_database", lambda: None)
    app = Flask(__name__)
    app.register_blueprint(devices.bp)
    cfg = Cfg(**{"security.require_login": True})

    pause, backoff = RV.runtime_step(app, lambda: None, cfg, "127.0.0.1", 0, 15)
    assert 10000 < pause <= 10800 and backoff == 15  # waits out the 429, no 15 second loop
    port = RV._https_server.server_port  # noqa: SLF001
    assert _peer_fingerprint(port) == server.store.local_fingerprint() == _answer(server)["cert_fingerprint"]
    status, body = _https_get(port, "/api/devices/local/hello")
    assert status == 200 and body["soulsync"] is True
    assert len(FakePresence.made) == 1  # the relay, on the local certificate

    st = RV.pairing_status(lambda: None, cfg)
    assert st["ready"] is True and st["home_ready"] is True and st["certificate"] == "local"
    assert "The app works from anywhere now." in st["words"]
    assert "Browser access from outside waits for the public certificate" in st["words"]
    assert "about 3 hours" in st["words"] and "Require sign-in" not in st["words"]
    assert st["browser_ready"] is False
    assert st["public_wait_until"] == pytest.approx(time.time() + 10800, abs=60)

    # the next pass doesn't ask Let's Encrypt again, keeps serving, one relay
    RV.runtime_step(app, lambda: None, cfg, "127.0.0.1", 0, 15)
    assert ca.orders == 1 and RV._https_server.server_port == port  # noqa: SLF001
    assert len(FakePresence.made) == 1

    # the public certificate lands: the listener swaps to it, same key, and the
    # relay's pin follows it
    server.store.clear_wait()
    monkeypatch.setattr(RV, "ensure_certificate", lambda gd, cm: acme.ensure_certificate(
        server.store, dns_id_value=RV.dns_id(server.identity), broker=make_broker(server.identity)[0],
        directory_url="https://ca.test/directory", http=FakeCA(), account_key=account_key))
    RV.runtime_step(app, lambda: None, cfg, "127.0.0.1", 0, 15)
    port = RV._https_server.server_port  # noqa: SLF001
    assert _peer_fingerprint(port) == server.store.fingerprint()
    assert FakePresence.made[0].kwargs["cert_fingerprint_provider"]() == server.store.fingerprint()
    st = RV.pairing_status(lambda: None, cfg)
    assert st["certificate"] == "public" and st["browser_ready"] is True
    assert "Browser" not in st["words"] and "works from anywhere" not in st["words"]
