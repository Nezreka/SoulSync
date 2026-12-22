"""#2846: in login mode a device signs in as an account; it never lists the server's profiles.

The reporter's 50+ profile tiles came from the device pick list, which named
every profile even when every person signs in with their own password.
"""

from __future__ import annotations

import time
from uuid import uuid4

import pytest
from werkzeug.security import generate_password_hash

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402


@pytest.fixture
def db():
    return web_server.get_database()


@pytest.fixture(autouse=True)
def _clean_limits(db):
    web_server._login_limiter.reset()
    T._reset_for_tests()
    db.set_permission_policy_raw("{}")
    yield
    web_server._login_limiter.reset()


@pytest.fixture
def login_mode(monkeypatch):
    real_get = web_server.config_manager.get
    state = {"on": True}
    monkeypatch.setattr(web_server.config_manager, "get",
                        lambda k, d=None: state["on"] if k == "security.require_login" else real_get(k, d))
    return state


def _template(db, slug):
    return next(t for t in db.list_permission_templates() if t.get("slug") == slug)


@pytest.fixture
def people(db):
    made = []

    def make(slug, password):
        name = "si_%s_%s" % (slug, uuid4().hex[:6])
        pid = db.create_profile(name, "#123456", None, is_admin=False)
        assert db.set_profile_permission_layers(pid, _template(db, slug)["id"], "{}")
        from core import permission_store
        permission_store.recompute(db, [pid])
        db.set_profile_password(pid, password)
        made.append(pid)
        return {"id": pid, "name": name, "password": password}

    out = {"ann": make("adult", "annpass11"), "bob": make("adult", "bobpass22"), "kid": make("kids", "kidpass33")}
    yield out
    for pid in made:
        db.delete_profile(pid)


def _anon():
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c


def _dev(token):
    return {"X-Device-Token": token}


def _sign_in(token, username, password):
    return _anon().post("/api/devices/me/sign-in", headers=_dev(token),
                        json={"username": username, "password": password})


def test_a_device_in_login_mode_sees_sign_in_not_the_directory(db, people, login_mode):
    token, _ = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    body = _anon().get("/api/devices/me/profiles", headers=_dev(token)).get_json()
    names = {p["name"] for p in body["profiles"]}
    assert not names & {people["ann"]["name"], people["bob"]["name"]}
    assert all(p["guest"] for p in body["profiles"])  # only the Guest, when it's on
    assert body["sign_in"]["required"] is True and body["sign_in"]["methods"] == ["password"]
    # the household picker (login off) still lists people
    login_mode["on"] = False
    body = _anon().get("/api/devices/me/profiles", headers=_dev(token)).get_json()
    assert people["ann"]["name"] in {p["name"] for p in body["profiles"]}
    assert body["sign_in"]["required"] is False


def test_a_device_signs_in_as_an_account(db, people, login_mode):
    token, did = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    ann = people["ann"]
    r = _sign_in(token, ann["name"], ann["password"])
    assert r.status_code == 200 and r.get_json()["profile"]["id"] == ann["id"]
    assert T.get(db, did)["profile_id"] == ann["id"]
    assert _anon().get("/api/devices/me", headers=_dev(token)).status_code == 200


def test_a_wrong_name_or_password_reads_the_same_and_locks_out(db, people, login_mode):
    token, did = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    wrong_pass = _sign_in(token, people["ann"]["name"], "nope")
    no_such = _sign_in(token, "nobody_" + uuid4().hex[:6], "nope")
    assert wrong_pass.status_code == no_such.status_code == 401
    assert wrong_pass.get_json() == no_such.get_json()
    assert T.get(db, did)["profile_id"] is None
    for _ in range(12):
        r = _sign_in(token, people["ann"]["name"], "nope")
    assert r.status_code == 429
    assert _anon().post("/api/devices/me/sign-in", headers=_dev(token), json={}).status_code in (400, 429)


def test_an_account_without_apps_or_turned_off_cannot_sign_in(db, people, login_mode):
    # a music app: the Kids template has music apps off. told after the password, nothing picked
    token, did = T.create(db, name="Kid phone", kind=T.KIND_MUSIC)
    kid = people["kid"]
    r = _sign_in(token, kid["name"], kid["password"])
    assert r.status_code == 403 and r.get_json()["error"] == "not_allowed"
    assert T.get(db, did)["profile_id"] is None
    # a turned-off account reads as a wrong password
    db.update_profile(people["bob"]["id"], disabled=1)
    assert _sign_in(token, people["bob"]["name"], people["bob"]["password"]).status_code == 401
    assert T.get(db, did)["profile_id"] is None


def test_switching_account_takes_that_account_s_password_and_lists_only_me(db, people, login_mode):
    token, did = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    ann, bob = people["ann"], people["bob"]
    assert _sign_in(token, ann["name"], ann["password"]).status_code == 200
    listed = _anon().get("/api/devices/me/switch-profiles", headers=_dev(token)).get_json()
    named = [p for p in listed["profiles"] if not p.get("guest")]
    assert [p["id"] for p in named] == [ann["id"]] and named[0]["active"] is True
    # bob takes bob's password, not ann's
    assert _sign_in(token, bob["name"], ann["password"]).status_code == 401
    assert T.get(db, did)["profile_id"] == ann["id"]
    assert _sign_in(token, bob["name"], bob["password"]).status_code == 200
    assert T.get(db, did)["profile_id"] == bob["id"]


def test_sign_out_puts_the_device_back_at_sign_in(db, people, login_mode):
    token, did = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    ann = people["ann"]
    assert _sign_in(token, ann["name"], ann["password"]).status_code == 200
    r = _anon().post("/api/devices/me/sign-out", headers=_dev(token))
    assert r.status_code == 200
    row = T.get(db, did)
    assert row["profile_id"] is None and row["pick_deadline"] > time.time()
    # signed out: playback is closed, sign-in is open
    assert _anon().get("/api/devices/me/switch-profiles", headers=_dev(token)).status_code in (401, 403)
    assert _sign_in(token, ann["name"], ann["password"]).status_code == 200


def test_sso_only_servers_say_so(db, people, login_mode, monkeypatch):
    import core.security.oidc_only as oidc_only
    monkeypatch.setattr(oidc_only, "is_on", lambda cfg=None: True)
    token, _ = T.create(db, name="Odin", kind=T.KIND_PLAYER)
    r = _sign_in(token, people["ann"]["name"], people["ann"]["password"])
    assert r.status_code == 403 and r.get_json()["error"] == "sso_only"
