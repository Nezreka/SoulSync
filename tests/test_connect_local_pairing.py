"""pairing on the home network without the connect service: the server hands
an app the same sealed answer the service would relay, found by a one-way
selector of the code's hash. the code stays the authorisation: a wrong
selector, a bad key or no certificate gets nothing, the answer only opens
with the right code_hash, and the routes answer nothing outside the home."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from flask import Flask

from core.connect import answer, rendezvous, sealing
from core.connect.identity import ServerIdentity, b64url_decode, b64url_encode

LIVE_HASH = "ab" * 32


@pytest.fixture
def server(monkeypatch):
    identity = ServerIdentity(key=bytes([3] * 32).hex())
    store = SimpleNamespace(fingerprint=lambda: "ef" * 32, serving_fingerprint=lambda: "ef" * 32,
                            serving=lambda: ("public", None))
    monkeypatch.setattr(rendezvous, "_identity_and_store", lambda gd, cm: (identity, store))
    monkeypatch.setattr(rendezvous, "_registrations", lambda db: [(LIVE_HASH, 540)])
    monkeypatch.setattr(rendezvous, "_lan_ips_with_hint", lambda cm=None: ["192.168.1.50"])
    monkeypatch.setattr(rendezvous, "_best_public_ip", lambda observed=None: None)
    monkeypatch.setattr(rendezvous, "connect_tls_port", lambda cm=None: 8443)
    return SimpleNamespace(identity=identity, store=store)


def test_selector_is_stable_and_reveals_neither_the_code_nor_its_hash():
    sel = rendezvous.local_selector(LIVE_HASH)
    assert sel == rendezvous.local_selector(LIVE_HASH) and len(sel) == 32
    assert sel not in LIVE_HASH
    assert sel != rendezvous.local_selector("cd" * 32)


def test_the_answer_is_the_rendezvous_answer_and_opens_with_the_code(server):
    app_sk, app_pk = sealing.generate_reply_keypair()
    sealed = rendezvous.local_answer(lambda: None, None, rendezvous.local_selector(LIVE_HASH), app_pk)
    payload = answer.open_answer(app_sk, LIVE_HASH, sealed)
    assert payload["code_hash"] == LIVE_HASH
    assert payload["lookup_id"] == server.identity.lookup_id
    assert payload["cert_fingerprint"] == "ef" * 32
    assert any("192-168-1-50" in a for a in payload["addresses"])


def test_the_answer_does_not_open_without_the_code(server):
    app_sk, app_pk = sealing.generate_reply_keypair()
    sealed = rendezvous.local_answer(lambda: None, None, rendezvous.local_selector(LIVE_HASH), app_pk)
    with pytest.raises(Exception):
        answer.open_answer(app_sk, "cd" * 32, sealed)


def test_nothing_for_a_wrong_selector_a_bad_key_or_no_certificate(server):
    _, app_pk = sealing.generate_reply_keypair()
    assert rendezvous.local_answer(lambda: None, None, rendezvous.local_selector("cd" * 32), app_pk) is None
    assert rendezvous.local_answer(lambda: None, None, rendezvous.local_selector(LIVE_HASH), b"x" * 31) is None
    assert rendezvous.local_answer(lambda: None, None, "", app_pk) is None
    server.store.fingerprint = lambda: None
    server.store.serving_fingerprint = lambda: ""
    server.store.serving = lambda: ("", None)
    assert rendezvous.local_answer(lambda: None, None, rendezvous.local_selector(LIVE_HASH), app_pk) is None
    assert rendezvous.local_hello(lambda: None, None) is None


def test_hello_says_what_it_is(server):
    hello = rendezvous.local_hello(lambda: None, None)
    assert hello["soulsync"] is True and hello["fingerprint"] == server.identity.fingerprint
    assert hello["https_port"] == 8443


@pytest.fixture
def client(server, monkeypatch):
    import api.devices as devices

    app = Flask(__name__)
    app.register_blueprint(devices.bp)
    # monkeypatch, so the module global is put back (a bare assignment leaked a
    # None database into every later devices test in the run)
    monkeypatch.setattr(devices, "get_database", lambda: None)
    return app.test_client()


def test_the_routes_answer_the_home_network(client):
    _, app_pk = sealing.generate_reply_keypair()
    home = {"REMOTE_ADDR": "192.168.1.20"}
    r = client.get("/api/devices/local/hello", environ_base=home)
    assert r.status_code == 200 and r.get_json()["soulsync"] is True
    r = client.post("/api/devices/local/lookup", environ_base=home,
                    json={"selector": rendezvous.local_selector(LIVE_HASH), "reply_key": b64url_encode(app_pk)})
    assert r.status_code == 200 and b64url_decode(r.get_json()["sealed"])


def test_the_routes_answer_nothing_from_the_internet(client):
    _, app_pk = sealing.generate_reply_keypair()
    away = {"REMOTE_ADDR": "203.0.113.9"}
    assert client.get("/api/devices/local/hello", environ_base=away).status_code == 403
    r = client.post("/api/devices/local/lookup", environ_base=away,
                    json={"selector": rendezvous.local_selector(LIVE_HASH), "reply_key": b64url_encode(app_pk)})
    assert r.status_code == 403 and "sealed" not in r.get_json()


def test_wrong_selectors_are_throttled(client):
    _, app_pk = sealing.generate_reply_keypair()
    home = {"REMOTE_ADDR": "192.168.1.77"}
    codes = []
    for i in range(12):
        r = client.post("/api/devices/local/lookup", environ_base=home,
                        json={"selector": "%032x" % i, "reply_key": b64url_encode(app_pk)})
        codes.append(r.status_code)
    assert codes[0] == 404 and codes[-1] == 429


def test_a_signed_out_app_reaches_the_local_routes_and_nothing_else_opens():
    from core.security.session_profile import no_profile_request_is_blocked
    assert not no_profile_request_is_blocked("/api/devices/local/hello", "GET")
    assert not no_profile_request_is_blocked("/api/devices/local/lookup", "POST")
    assert no_profile_request_is_blocked("/api/devices/local/lookup", "GET")
    assert no_profile_request_is_blocked("/api/devices/list", "GET")


def test_the_selector_is_pinned_with_the_apps():
    # the app computes the same value (soulsync-mobile-app PairingCodeTest)
    code_hash = "f6bae887878e96e428a1474ff1ce607b038e1a689dab35a7c72840b3fb610586"  # K7M9P2X4Q8RTW3ZA
    assert rendezvous.local_selector(code_hash) == "997cb600e8a39daa31823a2e0d26d96a"
