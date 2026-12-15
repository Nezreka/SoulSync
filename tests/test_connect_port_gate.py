"""the remote access port (core/connect/rendezvous.py) is open to the
internet. a browser that comes in with no paired device must not get the
profile picker or open a profile there, unless signing in is required. paired
apps, pairing itself and the home address are unchanged."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402
from core.connect.rendezvous import CONNECT_ENVIRON_KEY, mark_connect  # noqa: E402

REMOTE = {CONNECT_ENVIRON_KEY: True}


@pytest.fixture(autouse=True)
def _login_off(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    T._reset_for_tests()


def _anon():
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c


def test_a_browser_gets_no_picker_and_opens_no_profile():
    c = _anon()
    r = c.get("/", environ_overrides=REMOTE, headers={"Accept": "text/html", "Sec-Fetch-Mode": "navigate"})
    assert r.status_code == 403 and b"Require login" in r.data
    r = c.get("/api/profiles", environ_overrides=REMOTE)
    assert r.status_code == 403 and r.get_json()["error"] == "remote_browser_needs_login"
    r = c.post("/api/profiles/select", json={"profile_id": 1}, environ_overrides=REMOTE)
    assert r.status_code == 403
    with c.session_transaction() as s:
        assert "profile_id" not in s


def test_a_signed_in_cookie_doesnt_get_round_it():
    c = _anon()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    assert c.get("/api/profiles", environ_overrides=REMOTE).status_code == 403


def test_home_is_unchanged():
    assert _anon().get("/api/profiles").status_code != 403


def test_paired_apps_and_pairing_still_work():
    db = web_server.get_database()
    token, _ = T.create(db, name="Phone")
    c = _anon()
    r = c.get("/api/devices/me", headers={"X-Device-Token": token}, environ_overrides=REMOTE)
    assert r.status_code == 200
    # pairing asks without a token
    r = c.post("/api/devices/redeem", json={}, environ_overrides=REMOTE)
    assert r.get_json().get("error") != "remote_browser_needs_login"


def test_with_sign_in_required_a_browser_gets_the_sign_in_flow(monkeypatch):
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: True)
    r = _anon().get("/api/profiles", environ_overrides=REMOTE)
    assert (r.get_json() or {}).get("error") != "remote_browser_needs_login"


def test_the_listener_marks_its_requests():
    seen = {}

    def app(environ, start_response):
        seen.update(environ)
        return []
    mark_connect(app)({}, lambda *a: None)
    assert seen[CONNECT_ENVIRON_KEY] is True


def test_the_apps_reachability_probe_still_reads_as_reachable():
    """a new phone checks each address with a tokenless GET /api/devices/me
    and counts a 2xx or a 401 as "here" (CandidateAddressRacer); a 403 made
    pairing say no address worked"""
    r = _anon().get("/api/devices/me", environ_overrides=REMOTE)
    assert r.status_code in (200, 401)


@pytest.mark.parametrize("path", [
    "/api/player/cast-stream/movie/5?ct=x.y",
    "/api/player/token-stream/movie/5?ct=x.y",
    "/api/player/token-transcode/movie/5?ct=x.y",
])
def test_a_signed_stream_link_reaches_its_route_from_away(path):
    """a roku away from home plays from a bare signed url: the remote port
    lets it reach the route, which refuses the junk token itself (401), not
    the port's browser refusal (403)"""
    r = _anon().get(path, environ_overrides=REMOTE)
    assert r.status_code == 401, (r.status_code, r.get_data(as_text=True)[:200])
