"""reach from anywhere through the real app: the card's state, saving a
tunnel address only when it proves it leads here, the public whoami, the
app's public_url, and a tunnel request held to the connect port's rules."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from api import remote_access as RA  # noqa: E402
from core.connect import addresses as A  # noqa: E402
from core.connect import device_tokens as T  # noqa: E402
from core.connect import public_url as P  # noqa: E402
from core.connect import reachability as R  # noqa: E402
from core.connect import tailnet as TN  # noqa: E402
from core.connect.server_key import server_identity  # noqa: E402

TUNNEL = {"Cf-Connecting-Ip": "198.51.100.23", "Cf-Ray": "8f00000000000000-LAX"}


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = pid
    return c


def _anon():
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    cm = web_server.config_manager
    before = (cm.get(A.REMOTE_KEY, ""), cm.get(P.VERIFIED_KEY, {}))
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    R._reset_for_tests()
    TN._set_for_tests(None)
    T._reset_for_tests()
    yield
    cm.set(A.REMOTE_KEY, before[0] or "")
    cm.set(P.VERIFIED_KEY, before[1] or {})
    R._reset_for_tests()
    TN._set_for_tests(None)


def _me():
    return server_identity(web_server.get_database(), web_server.config_manager)


def test_the_card_state_reads_for_an_admin_only():
    r = _as(1).get("/api/devices/remote-access")
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["verdict"]["state"] in ("blocked", "unknown")
    assert body["tailscale"]["state"] == "missing"
    assert {"docker", "os"} <= set(body["env"])
    from core.permissions import declared_access
    for view in (RA.remote_access_view, RA.check_tunnel, RA.forget_tunnel, RA.phone_test):
        assert declared_access(view) == ("admin", None)
    assert declared_access(RA.whoami) == ("public", None)


def test_a_good_tunnel_is_saved_and_a_bad_one_is_not(monkeypatch):
    calls = []

    def fake_check(url, identity):
        calls.append(url)
        if "good" in url:
            return {"ok": True, "code": "ok", "words": "answered as this server"}
        return {"ok": False, "code": "other_server", "words": "a different SoulSync"}
    monkeypatch.setattr(P, "check", fake_check)
    cm = web_server.config_manager

    r = _as(1).post("/api/devices/remote-access/tunnel", json={"url": "https://bad.example.com"})
    assert r.status_code == 200 and r.get_json()["saved"] is False
    assert cm.get(A.REMOTE_KEY, "") in ("", None)

    r = _as(1).post("/api/devices/remote-access/tunnel", json={"url": "https://good.example.com/"})
    body = r.get_json()
    assert body["saved"] is True and cm.get(A.REMOTE_KEY) == "https://good.example.com"
    assert body["tunnel"]["check"]["ok"] is True
    assert calls == ["https://bad.example.com", "https://good.example.com"]

    r = _as(1).delete("/api/devices/remote-access/tunnel")
    assert r.status_code == 200 and not cm.get(A.REMOTE_KEY)


def test_whoami_is_public_and_signed_by_this_server():
    web_server.config_manager.set(A.REMOTE_KEY, "https://music.example.com")
    r = _anon().get("/api/devices/whoami", query_string={"c": "a" * 24})
    assert r.status_code == 200
    body = r.get_json()
    assert body["public_url"] == "https://music.example.com"
    assert P.verify(_me().public_key_bytes, body, "a" * 24)
    assert _anon().get("/api/devices/whoami", query_string={"c": "short"}).status_code == 400


def test_whoami_answers_with_no_profile_picked_on_a_many_profile_server():
    """a phone and the tunnel check have no profile: the picker gate must
    leave whoami open, or a server with more than one profile fails the check"""
    db = web_server.get_database()
    extra = db.create_profile("whoami-second", "#123456", is_admin=False)
    try:
        assert len(db.get_all_profiles()) > 1
        assert _anon().get("/api/devices/whoami", query_string={"c": "d" * 24}).status_code == 200
        assert _anon().get("/api/devices/whoami", query_string={"c": "d" * 24},
                           headers=TUNNEL).status_code == 200
    finally:
        db.delete_profile(extra)


def test_the_check_against_the_real_whoami_route(monkeypatch):
    """the server's own fetch, routed back into the app: end to end."""
    client = _anon()

    def fetch(url, params=None, **_kw):
        path = url.split("example.com", 1)[1]
        resp = client.get(path, query_string=params, headers=TUNNEL)

        class Resp:
            status_code = resp.status_code
            text = resp.get_data(as_text=True)
            headers = dict(resp.headers)

            def json(self):
                return resp.get_json()
        return Resp()
    out = P.check("https://music.example.com", _me(), fetch=fetch)
    assert out["ok"], out


def test_the_app_learns_the_public_url():
    web_server.config_manager.set(A.REMOTE_KEY, "https://music.example.com")
    token, _ = T.create(web_server.get_database(), name="Phone")
    r = _anon().get("/api/devices/me", headers={"X-Device-Token": token})
    assert r.status_code == 200 and r.get_json()["public_url"] == "https://music.example.com"
    web_server.config_manager.set(A.REMOTE_KEY, "http://music.example.com")
    r = _anon().get("/api/devices/me", headers={"X-Device-Token": token})
    assert r.get_json()["public_url"] is None


# ── the tunnel is the internet ───────────────────────────────────────────

def test_a_browser_through_the_tunnel_gets_no_picker():
    r = _anon().get("/api/profiles", headers=TUNNEL)
    assert r.status_code == 403 and r.get_json()["error"] == "remote_browser_needs_login"
    r = _anon().get("/", headers={**TUNNEL, "Accept": "text/html", "Sec-Fetch-Mode": "navigate"})
    assert r.status_code == 403 and b"Require login" in r.data


def test_home_pairing_doesnt_answer_through_the_tunnel():
    r = _anon().get("/api/devices/local/hello", headers=TUNNEL)
    assert r.status_code == 403
    assert r.get_json()["error"] == "remote_browser_needs_login"


def test_apps_and_checks_still_get_through_the_tunnel():
    token, _ = T.create(web_server.get_database(), name="Phone")
    assert _anon().get("/api/devices/me", headers={**TUNNEL, "X-Device-Token": token}).status_code == 200
    assert _anon().get("/api/devices/whoami", query_string={"c": "b" * 24}, headers=TUNNEL).status_code == 200


def test_the_phone_check_through_the_tunnel_counts_as_outside():
    probe = R.start()
    r = _anon().get(R.PROBE_PATH + probe["nonce"], headers=TUNNEL,
                    environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert r.status_code == 200
    hit = R.view(probe["nonce"])["hits"][-1]
    assert hit["ip"] == "198.51.100.23" and hit["from_home"] is False


def test_with_sign_in_required_the_tunnel_gets_the_sign_in_flow(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: True)
    r = _anon().get("/api/profiles", headers=TUNNEL)
    assert (r.get_json() or {}).get("error") != "remote_browser_needs_login"


def test_a_phone_test_link_on_the_tailnet():
    TN._set_for_tests({"state": "running", "ips": ["100.101.102.103"], "dns_name": "box.ts.net",
                       "peers": [], "peer_count": 0})
    r = _as(1).post("/api/devices/remote-access/phone-test")
    urls = r.get_json()["probe"]["urls"]
    assert urls["tailscale"].startswith("http://100.101.102.103:")
