"""the friend server routes on the real app: who may call them, and from where."""

from __future__ import annotations

import json

import pytest

web_server = pytest.importorskip("web_server")

from core.connect import invite_codes as C  # noqa: E402
from core.connect import rendezvous as RV  # noqa: E402
from core.connect.identity import ServerIdentity  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY  # noqa: E402
from core.friends import links as F  # noqa: E402
from core.friends import store as S  # noqa: E402
from core.friends import wire as W  # noqa: E402
import api.friend_servers as api  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}
FRIEND = ServerIdentity(key=bytes([7] * 32).hex())


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(RV, "server_links_available", lambda: True)
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    api._stranger_limiter.reset()
    db = web_server.get_database()
    yield
    for row in S.every(db):
        S.remove(db, row["id"])
    for row in C.live_codes(db, purpose=F.PURPOSE):
        C.cancel(db, row["id"], purpose=F.PURPOSE)


def _client(profile=1):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        if profile:
            s["profile_id"] = profile
    return c


def _signed(path, payload, client=None, env=REMOTE, who=FRIEND):
    body = json.dumps(payload).encode()
    headers = W.sign(who, F._identity().lookup_id, path, body)
    return (client or _client(None)).post(path, data=body, headers=headers, environ_overrides=env,
                                          content_type="application/json")


def _their_hello(**extra):
    zone = f"{FRIEND.lookup_id[:32]}.connect.ssync.net"
    return {"v": 1, "name": "Alex's  place\n", "public_key": FRIEND.public_key, "cert_fingerprint": "cd" * 32,
            "addresses": [f"https://203-0-113-9.{zone}:8443", "https://example.com"], **extra}


def test_a_friend_links_with_the_code_over_the_connect_port_only():
    r = _client().post("/api/friend-servers/codes")
    assert r.status_code == 201, r.data
    code = r.get_json()["code"]
    assert "code" not in json.dumps(_client().get("/api/friend-servers").get_json()["codes"])
    # it isn't among the device codes, and can't pair a device
    assert r.get_json()["id"] not in [x["id"] for x in _client().get("/api/devices/codes").get_json()["codes"]]
    assert _client(None).post("/api/devices/redeem", json={"code": code, "name": "x"}).status_code == 404

    ask = _their_hello(code=code, find_secret="ab" * 32)
    assert _signed(W.LINK_PATH, ask, env={}).status_code == 404         # the web port
    r = _signed(W.LINK_PATH, ask)
    assert r.status_code == 200, r.data
    out = r.get_json()
    assert S.valid_hex64(out["find_secret"]) and out["public_key"] == F._identity().public_key
    friends = _client().get("/api/friend-servers").get_json()["friends"]
    assert [f["name"] for f in friends] == ["Alex's place"]
    row = S.every(web_server.get_database())[0]
    assert len(row["addresses"]) == 1 and S.secret_of(row, "their_secret") == "ab" * 32
    assert _signed(W.LINK_PATH, ask).status_code == 404                 # used up

    assert _signed(W.CONTACT_PATH, _their_hello()).get_json()["ok"] is True
    assert _signed(W.UNLINK_PATH, {"v": 1}).get_json() == {"ok": True}
    r = _signed(W.CONTACT_PATH, _their_hello())
    assert (r.status_code, r.get_json()["error"]) == (403, "not_linked")
    row_id = row["id"]
    assert _client().get("/api/friend-servers").get_json()["friends"][0]["state"] == "ended"
    assert _client().delete(f"/api/friend-servers/{row_id}").status_code == 200
    assert _client().get("/api/friend-servers").get_json()["friends"] == []


def test_the_peer_routes_work_when_signing_in_is_required(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: True)
    r = _signed(W.CONTACT_PATH, _their_hello())
    assert (r.status_code, r.get_json()["error"]) == (403, "not_linked")    # the route's own answer


def test_a_guessing_address_has_to_wait():
    codes = [_signed(W.LINK_PATH, _their_hello(code=C.new_code(), find_secret="ab" * 32)).status_code
             for _ in range(11)]
    assert codes == [404] * 10 + [429]


def test_junk_is_refused_before_anything_reads_it():
    c = _client(None)
    assert c.post(W.CONTACT_PATH, data=b"[]", environ_overrides=REMOTE).status_code == 400
    assert c.post(W.CONTACT_PATH, data=b"x" * (W.MAX_BODY + 1), environ_overrides=REMOTE).status_code == 413


def test_only_an_admin_sees_or_changes_links():
    db = web_server.get_database()
    pid = db.create_profile(name="Friend link member")
    try:
        c = _client(pid)
        for method, path in (("get", ""), ("post", "/codes"), ("delete", "/codes/1"), ("post", "/find"),
                             ("post", "/link"), ("post", "/1/check"), ("delete", "/1")):
            assert getattr(c, method)("/api/friend-servers" + path).status_code == 403, path
    finally:
        db.delete_profile(pid)


def test_linking_waits_for_the_service(monkeypatch):
    monkeypatch.setattr(RV, "server_links_available", lambda: False)
    assert _client().get("/api/friend-servers").get_json()["available"] is False
    assert _client().post("/api/friend-servers/codes").status_code == 503
    assert _client().post("/api/friend-servers/find", json={"code": "x"}).status_code == 503
