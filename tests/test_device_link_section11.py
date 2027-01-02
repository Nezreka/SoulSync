"""link a device by the code on its screen (DESIGN-CONNECT section 11).

presence: the welcome's ``features`` turns short codes on, a claim waits for
its own claim_ok / claim_failed, approve and deny go out as the doc says.
answer: the grant rides inside the seal, bound to the session hash; answers
without it are the v0 bytes. routes: who may claim (admins; everyone with
"Use music apps" only when the setting is on), every failed claim reads the
same and counts, approval mints a normal grant, and a grant minted for a
profile joins the device as that profile with no pick (11.5)."""

from __future__ import annotations

import threading
import time
from uuid import uuid4

import pytest

from core.connect import answer, sealing
from core.connect import device_link as L
from core.connect.identity import ServerIdentity, b64url_decode, b64url_encode
from core.connect.presence import PresenceClient
from core.connect.rendezvous import build_address_list

SESSION = "cd" * 32


def make_client() -> PresenceClient:
    identity = ServerIdentity(key=bytes([5] * 32).hex())
    return PresenceClient(
        "https://connect.ssync.net",
        identity,
        registrations_provider=lambda: [],
        is_live=lambda code_hash: False,
        address_provider=lambda observed: build_address_list(
            identity, observed_public_ip=observed, lan_ips=["192.168.1.50"], port=8008
        ),
        cert_fingerprint_provider=lambda: "ef" * 32,
    )


class FakeWS:
    def __init__(self, on_send=None):
        self.sent: list[dict] = []
        self.on_send = on_send

    def send(self, payload: str) -> None:
        import json

        msg = json.loads(payload)
        self.sent.append(msg)
        if self.on_send:
            self.on_send(msg)


# ── presence ─────────────────────────────────────────────────────────────

def test_short_codes_need_the_feature_in_the_welcome():
    client = make_client()
    client._ws = FakeWS()  # noqa: SLF001
    client._dispatch({"type": "welcome", "observed_ip": "203.0.113.7"})  # noqa: SLF001
    assert not client.device_codes_available()
    assert client.claim("ABC123", timeout=0.1) is None
    assert client._ws.sent == []  # noqa: SLF001 - nothing sent without the flag
    client._dispatch({"type": "welcome", "features": ["device_codes"]})  # noqa: SLF001
    assert client.device_codes_available()
    client._on_close(None, 1000, "")  # noqa: SLF001
    assert not client.device_codes_available()


def test_a_claim_waits_for_its_own_reply():
    client = make_client()

    def answer_it(msg):
        if msg["type"] == "claim":
            # an unrelated reply first: it must not wake this claim
            threading.Timer(0.05, client._dispatch, args=({"type": "claim_ok", "request_id": "other"},)).start()
            threading.Timer(0.1, client._dispatch, args=({
                "type": "claim_ok", "request_id": msg["request_id"], "device_name": "Living room TV",
                "app": "SoulSync Player", "device_pubkey": "k", "session_hash": SESSION},)).start()

    client._ws = FakeWS(answer_it)  # noqa: SLF001
    client._dispatch({"type": "welcome", "features": ["device_codes"]})  # noqa: SLF001
    reply = client.claim("ABC123", timeout=2)
    sent = client._ws.sent[-1]  # noqa: SLF001
    assert sent["type"] == "claim" and sent["short_code"] == "ABC123" and len(sent["request_id"]) == 32
    assert reply["device_name"] == "Living room TV" and reply["request_id"] == sent["request_id"]


def test_a_failed_or_silent_claim_is_none():
    client = make_client()

    def fail_it(msg):
        threading.Timer(0.05, client._dispatch,
                        args=({"type": "claim_failed", "request_id": msg["request_id"]},)).start()

    client._ws = FakeWS(fail_it)  # noqa: SLF001
    client._dispatch({"type": "welcome", "features": ["device_codes"]})  # noqa: SLF001
    assert client.claim("ABC123", timeout=2) is None
    client._ws = FakeWS()  # noqa: SLF001 - the service never answers
    t0 = time.monotonic()
    assert client.claim("ABC123", timeout=0.2) is None
    assert time.monotonic() - t0 < 2
    assert client._claims == {}  # noqa: SLF001 - nothing left waiting


def test_approve_and_deny_messages():
    client = make_client()
    client._ws = FakeWS()  # noqa: SLF001
    client.approve("r1", "ABC123", b"\x01\x02")
    client.deny("ABC123")
    assert client._ws.sent == [  # noqa: SLF001
        {"type": "approve", "request_id": "r1", "short_code": "ABC123", "sealed_answer": b64url_encode(b"\x01\x02")},
        {"type": "deny", "short_code": "ABC123"},
    ]


# ── the sealed answer ─────────────────────────────────────────────────────

def test_the_grant_rides_inside_a_seal_bound_to_the_session_hash():
    client = make_client()
    dev_sk, dev_pk = sealing.generate_reply_keypair()
    sealed = client.seal_for_device(SESSION, dev_pk, "ABCD0123EFGH4567")
    payload = answer.open_answer(dev_sk, SESSION, sealed)
    assert payload["grant"] == "ABCD0123EFGH4567"
    assert payload["code_hash"] == SESSION
    with pytest.raises(ValueError):  # bound to the session hash, nothing else
        answer.open_answer(dev_sk, "ab" * 32, sealed)


def test_answers_without_a_grant_have_no_grant_field():
    identity = ServerIdentity(key=bytes([5] * 32).hex())
    plain = answer.build_payload(identity, SESSION, ["https://a"], "ef" * 32)
    assert "grant" not in plain
    assert answer.build_payload(identity, SESSION, ["https://a"], "ef" * 32, grant=None) == plain


# ── the short code ────────────────────────────────────────────────────────

def test_short_codes_read_like_the_invite_codes():
    assert L.normalize("abc-123") == "ABC123"
    assert L.normalize(" a b c 1 2 3 ") == "ABC123"
    assert L.normalize("IL0-O12") == "110012"
    assert L.normalize("ABC12") is None
    assert L.normalize("ABC1234") is None
    assert L.normalize("ABU123") is None  # U isn't in the alphabet
    assert L.normalize(None) is None
    assert L.display("ABC123") == "ABC-123"


# ── the routes ───────────────────────────────────────────────────────────

web_server = pytest.importorskip("web_server")

import api.devices as devices_api  # noqa: E402
from core.connect import device_tokens as T  # noqa: E402
from core.connect import invite_codes as C  # noqa: E402
from core.connect import rendezvous as RV  # noqa: E402


class FakeService:
    def __init__(self):
        self.available = True
        self.claims: list[str] = []
        self.approved: list[tuple] = []
        self.denied: list[str] = []
        self.dev_sk, self.dev_pk = sealing.generate_reply_keypair()
        self.live = {"ABC123"}

    def claim(self, code):
        self.claims.append(code)
        if code not in self.live:
            return None
        return {"type": "claim_ok", "request_id": "req-" + code, "device_name": "Living room TV",
                "app": "SoulSync Player", "device_pubkey": b64url_encode(self.dev_pk), "session_hash": SESSION}

    def approve(self, request_id, short_code, session_hash, device_public_raw, grant):
        self.approved.append((request_id, short_code, session_hash, device_public_raw, grant))
        return True


@pytest.fixture
def service(monkeypatch):
    fake = FakeService()
    monkeypatch.setattr(RV, "device_codes_available", lambda: fake.available)
    monkeypatch.setattr(RV, "claim_short_code", fake.claim)
    monkeypatch.setattr(RV, "approve_short_code", fake.approve)
    monkeypatch.setattr(RV, "deny_short_code", fake.denied.append)
    L._reset_for_tests()
    devices_api._redeem_limiter.reset()
    db = web_server.get_database()
    with db._get_connection() as conn:
        conn.execute("UPDATE device_invite_codes SET cancelled_at = CURRENT_TIMESTAMP WHERE used_at IS NULL")
        conn.commit()
    yield fake
    L._reset_for_tests()
    web_server.config_manager.set(L.SETTING_OWN_DEVICES, False)


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = pid
    return c


@pytest.fixture
def member():
    db = web_server.get_database()
    pid = db.create_profile("link_member_%s" % uuid4().hex[:6], "#123456", None, is_admin=False)
    yield pid
    db.delete_profile(pid)


def _redeem(grant):
    return web_server.app.test_client().post(
        "/api/devices/redeem", json={"code": grant, "name": "Living room TV", "app": "player"},
        environ_base={"REMOTE_ADDR": "192.168.1.20"})


def test_an_admin_links_a_device_and_it_still_picks(service):
    view = _as(1).get("/api/devices/link").get_json()
    assert view["available"] and view["allowed"] and not view["binds_profile"]
    assert len(view["fingerprint"]) == 12  # the device's Verify step checks against it
    r = _as(1).post("/api/devices/link/claim", json={"code": "abc-123"})
    assert r.status_code == 200, r.get_json()
    claim = r.get_json()["claim"]
    assert claim["device_name"] == "Living room TV" and claim["code"] == "ABC-123"
    assert service.claims == ["ABC123"]
    r = _as(1).post(f"/api/devices/link/{claim['claim_id']}/approve")
    assert r.status_code == 200, r.get_json()
    request_id, short, session, pub, grant = service.approved[0]
    assert (request_id, short, session, pub) == ("req-ABC123", "ABC123", SESSION, service.dev_pk)
    assert C.normalize(grant)  # a normal 16-character invite code
    body = _redeem(grant).get_json()
    assert body["success"] and "profile" not in body and body["pick_seconds"] == T.PICK_WINDOW
    # one claim, one approve
    assert _as(1).post(f"/api/devices/link/{claim['claim_id']}/approve").status_code == 404


def test_members_cannot_link_until_the_setting_is_on(service, member):
    refused = _as(member).get("/api/devices/link").get_json()
    assert not refused["allowed"] and refused["fingerprint"] is None
    assert _as(member).post("/api/devices/link/claim", json={"code": "ABC123"}).status_code == 403
    assert service.claims == []
    assert _as(member).put("/api/devices/link/settings", json={"own_devices": True}).status_code == 403
    assert _as(1).put("/api/devices/link/settings", json={"own_devices": True}).status_code == 200
    view = _as(member).get("/api/devices/link").get_json()
    assert view["allowed"] and view["binds_profile"]


def test_with_the_setting_on_the_device_joins_as_whoever_approved_it(service, member):
    _as(1).put("/api/devices/link/settings", json={"own_devices": True})
    claim = _as(member).post("/api/devices/link/claim", json={"code": "ABC123"}).get_json()["claim"]
    assert claim["binds_profile"]
    # another profile can't approve someone else's claim
    assert _as(1).post(f"/api/devices/link/{claim['claim_id']}/approve").status_code == 404
    assert _as(member).post(f"/api/devices/link/{claim['claim_id']}/approve").status_code == 200
    grant = service.approved[-1][4]
    body = _redeem(grant).get_json()
    assert body["profile"]["id"] == member and body["pick_seconds"] == 0
    row = T.get(web_server.get_database(), body["device_id"])
    assert row["profile_id"] == member and T.state_of(row, time.time()) == T.LIVE


def test_a_normal_code_never_binds_a_profile(service):
    r = _as(1).post("/api/devices/codes", json={})
    body = _redeem(r.get_json()["code"]).get_json()
    assert "profile" not in body and body["pick_seconds"] == T.PICK_WINDOW


def test_every_failed_claim_reads_the_same_and_five_lock_it(service):
    a = _as(1).post("/api/devices/link/claim", json={"code": "ZZZ999"})
    b = _as(1).post("/api/devices/link/claim", json={"code": "not a code"})
    assert a.status_code == b.status_code == 404
    assert a.get_json() == b.get_json()
    for _ in range(3):
        _as(1).post("/api/devices/link/claim", json={"code": "ZZZ999"})
    locked = _as(1).post("/api/devices/link/claim", json={"code": "ABC123"})
    assert locked.status_code == 429
    assert service.claims.count("ABC123") == 0


def test_deny_tells_the_service_and_drops_the_claim(service):
    claim = _as(1).post("/api/devices/link/claim", json={"code": "ABC123"}).get_json()["claim"]
    assert _as(1).post(f"/api/devices/link/{claim['claim_id']}/deny").status_code == 200
    assert service.denied == ["ABC123"]
    assert _as(1).post(f"/api/devices/link/{claim['claim_id']}/approve").status_code == 404
    assert service.approved == []


def test_nothing_to_claim_when_the_service_doesnt_offer_it(service):
    service.available = False
    view = _as(1).get("/api/devices/link").get_json()
    assert not view["available"] and view["words"]
    assert _as(1).post("/api/devices/link/claim", json={"code": "ABC123"}).status_code == 503
    assert service.claims == []


def test_a_claim_with_a_bad_device_key_fails_like_any_other(service, monkeypatch):
    monkeypatch.setattr(RV, "claim_short_code", lambda code: {
        "type": "claim_ok", "request_id": "r", "device_name": "x", "app": "y",
        "device_pubkey": "short", "session_hash": SESSION})
    assert _as(1).post("/api/devices/link/claim", json={"code": "ABC123"}).status_code == 404


# ── a paired phone approves one too ──────────────────────────────────────

def _phone(pid, kind=None):
    """a phone that picked this profile, and how it talks to the server"""
    db = web_server.get_database()
    token, device_id = T.create(db, name="Hall phone", platform="Android", app="player", kind=kind or T.KIND_PLAYER)
    assert T.pick_profile(db, device_id, pid)
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()

    def ask(method, path, **body):
        return c.open(path, method=method, json=body, headers={"X-Device-Token": token})
    return ask


@pytest.fixture
def boss():
    """an admin with a pin, who isn't profile 1"""
    from werkzeug.security import generate_password_hash
    db = web_server.get_database()
    pid = db.create_profile("link_boss_%s" % uuid4().hex[:6], "#123456", is_admin=True,
                            pin_hash=generate_password_hash("4821"))
    devices_api._link_proof_limiter.reset()
    yield pid
    db.delete_profile(pid)


def test_an_admins_phone_links_a_tv_with_their_pin(service, boss):
    ask = _phone(boss)
    view = ask("GET", "/api/devices/link").get_json()
    assert view["allowed"] and view["proof"] == "pin" and not view["binds_profile"]
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    approve = f"/api/devices/link/{claim['claim_id']}/approve"
    first = ask("POST", approve)
    assert first.status_code == 403 and first.get_json()["error"] == "proof_required"
    wrong = ask("POST", approve, pin="1111")
    assert wrong.status_code == 403 and wrong.get_json()["error"] == "proof_wrong"
    assert service.approved == []
    # a wrong one doesn't use the code up
    assert ask("POST", approve, pin="4821").status_code == 200
    body = _redeem(service.approved[0][4]).get_json()
    assert body["success"] and "profile" not in body


def test_ten_wrong_pins_stop_the_phone_wherever_it_is(service, boss):
    ask = _phone(boss)
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    approve = f"/api/devices/link/{claim['claim_id']}/approve"
    for _ in range(10):
        assert ask("POST", approve, pin="0000").status_code == 403
    late = ask("POST", approve, pin="4821")
    assert late.status_code == 429 and int(late.headers["Retry-After"]) > 0
    assert service.approved == []


def test_a_phone_can_say_no(service, boss):
    ask = _phone(boss)
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    assert ask("POST", f"/api/devices/link/{claim['claim_id']}/deny").status_code == 200
    assert service.denied == ["ABC123"]


def test_a_members_phone_waits_for_the_setting_too(service, member):
    ask = _phone(member)
    view = ask("GET", "/api/devices/link").get_json()
    assert not view["allowed"] and view["fingerprint"] is None and view["proof"] is None
    assert ask("POST", "/api/devices/link/claim", code="ABC-123").status_code == 403
    assert ask("PUT", "/api/devices/link/settings", own_devices=True).status_code == 403
    _as(1).put("/api/devices/link/settings", json={"own_devices": True})
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    # no pin, no password: nothing to ask, as on the web
    assert ask("POST", f"/api/devices/link/{claim['claim_id']}/approve").status_code == 200
    assert _redeem(service.approved[-1][4]).get_json()["profile"]["id"] == member


def test_a_music_app_links_nothing(service, boss):
    ask = _phone(boss, kind=T.KIND_MUSIC)
    assert not ask("GET", "/api/devices/link").get_json()["allowed"]
    assert ask("POST", "/api/devices/link/claim", code="ABC-123").status_code == 403
    assert service.claims == []


def test_single_sign_on_only_goes_to_a_browser(service, boss, monkeypatch):
    from core.security import step_up
    monkeypatch.setattr(step_up, "methods_for", lambda *a, **k: [step_up.OIDC])
    ask = _phone(boss)
    assert ask("GET", "/api/devices/link").get_json()["proof"] == "browser"
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    r = ask("POST", f"/api/devices/link/{claim['claim_id']}/approve", pin="4821")
    assert r.status_code == 403 and r.get_json()["error"] == "browser_only"
    assert service.approved == []


def test_the_log_says_which_phone_let_it_in(service, boss):
    ask = _phone(boss)
    claim = ask("POST", "/api/devices/link/claim", code="ABC-123").get_json()["claim"]
    ask("POST", f"/api/devices/link/{claim['claim_id']}/approve", pin="4821")
    log = _as(1).get("/api/profiles/audit").get_json()["entries"]
    lines = [e for e in log if e["action"] == "device_linked"]
    assert lines and "Hall phone" in lines[0]["detail"]
