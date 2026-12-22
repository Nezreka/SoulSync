"""the built-in Guest profile (core/guest.py): made once, turned off and on
but never deleted, never a pin or password, the last tile on a device's
pick list, and it plays without leaving a record or changing anything."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip("web_server")

from core import guest as G  # noqa: E402
from core.connect import device_tokens as T  # noqa: E402


@pytest.fixture
def db():
    return web_server.get_database()


def _drop_guest(db):
    conn = db._get_connection()
    try:
        G.ensure_column(conn.cursor())
        ids = [r[0] for r in conn.execute("SELECT id FROM profiles WHERE is_guest = 1")]
        conn.execute("DELETE FROM metadata WHERE key = 'guest_profile_v1'")
        conn.commit()
    finally:
        conn.close()
    for pid in ids:
        conn = db._get_connection()
        try:
            conn.execute("UPDATE profiles SET is_guest = 0 WHERE id = ?", (pid,))
            conn.commit()
        finally:
            conn.close()
        db.delete_profile(pid)
    G.forget()


@pytest.fixture
def guest(db):
    _drop_guest(db)
    web_server._login_limiter.reset()
    T._reset_for_tests()
    db.set_permission_policy_raw("{}")
    pid = G.ensure_guest(db, login_required=False)
    assert pid
    yield pid
    _drop_guest(db)


def _as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s["profile_id"] = pid
    return c


def test_made_once_on_with_no_pin_and_every_library(db, guest):
    p = db.get_profile(guest)
    assert p["is_guest"] and not p["disabled"] and not p["has_pin"] and not p["is_admin"]
    assert G.ensure_guest(db, login_required=False) == guest  # a second start leaves it
    from core import permission_store
    from core.permissions import can
    ctx = permission_store.context_for(db, guest)
    assert can(ctx, "movies.access") and can(ctx, "tv.access") and can(ctx, "music.access")
    for perm in ("chat.use", "video.wishlist", "music.wishlist", "account.connect"):
        assert not can(ctx, perm), perm
    assert ctx["perms"]["movies.get"] == "none" and ctx["perms"]["music.get"] == "none"


def test_off_when_signing_in_is_required(db):
    _drop_guest(db)
    try:
        pid = G.ensure_guest(db, login_required=True)
        assert db.get_profile(pid)["disabled"]
    finally:
        _drop_guest(db)


def test_a_profile_already_named_guest_keeps_its_name(db):
    _drop_guest(db)
    other = db.create_profile("Guest", "#123456", is_admin=False)
    try:
        pid = G.ensure_guest(db, login_required=False)
        assert db.get_profile(other)["name"] == "Guest" and not db.get_profile(other)["is_guest"]
        assert db.get_profile(pid)["name"] == "Guests"
    finally:
        _drop_guest(db)
        db.delete_profile(other)


def test_never_deleted_and_never_a_pin(db, guest):
    assert db.delete_profile(guest) is False
    admin = _as(1)
    r = admin.delete(f"/api/profiles/{guest}")
    assert r.status_code == 409 and r.get_json()["error"] == "guest_kept"
    assert admin.post(f"/api/profiles/{guest}/set-pin", json={"pin": "1234"}).status_code == 409
    assert admin.post(f"/api/profiles/{guest}/set-password", json={"password": "longpassword1"}).status_code == 409
    assert db.get_profile(guest) and not db.get_profile(guest)["has_pin"]


def test_last_on_a_devices_list_and_picked_without_a_pin(db, guest):
    token, _ = T.create(db, name="Living room")
    c = web_server.app.test_client()
    listed = c.get("/api/devices/me/profiles", headers={"X-Device-Token": token}).get_json()["profiles"]
    assert listed[-1]["id"] == guest and listed[-1]["guest"] and listed[-1]["needs"] is None
    r = c.post("/api/devices/me/profile", headers={"X-Device-Token": token}, json={"profile_id": guest})
    assert r.status_code == 200
    assert T.find(db, token)["profile_id"] == guest


def test_turned_off_it_is_not_offered(db, guest):
    db.update_profile(guest, disabled=1)
    G.forget()
    token, _ = T.create(db, name="Living room")
    listed = web_server.app.test_client().get(
        "/api/devices/me/profiles", headers={"X-Device-Token": token}).get_json()["profiles"]
    assert guest not in {p["id"] for p in listed}


def test_plays_record_nothing(db, guest):
    from core.personalized.listening_privacy import in_private_session
    assert in_private_session(db, guest)
    assert not in_private_session(db, 1)
    c = _as(guest)
    r = c.put("/api/player/progress", json={"item_type": "movie", "item_id": "1", "position_seconds": 300,
                                            "duration_seconds": 6000})
    assert r.status_code == 200 and r.get_json()["guest"] is True
    got = c.get("/api/player/progress?item_type=movie&item_id=1").get_json()
    assert not got.get("progress")
    assert c.post("/api/player/watched", json={"item_type": "movie", "item_id": "1"}).get_json()["guest"]


def test_changes_nothing_else(db, guest):
    c = _as(guest)
    for method, path, body in (
            ("post", "/api/player/notes/movie/1", {"text": "hi"}),
            ("post", "/api/player/watchlist", {"item_type": "movie", "item_id": "1"}),
            ("post", "/api/player/parties", {"item_type": "movie", "item_id": "1"}),
            ("post", "/api/player/music/request-track", {"title": "x"}),
            ("post", "/api/profiles/me/listening-privacy", {"private_session": False})):
        r = getattr(c, method)(path, json=body)
        assert r.status_code == 403, path
        assert r.get_json()["error"] == "guest_plays_only", path


def test_the_gate_lets_playing_through(db, guest):
    c = _as(guest)
    r = c.post("/api/player/presence", json={"session": "s1", "item_type": "movie", "item_id": "1",
                                             "position": 10, "duration": 100, "playing": True})
    assert r.status_code != 403 or r.get_json().get("error") != "guest_plays_only"


def test_other_profiles_are_untouched(db, guest):
    assert G.write_verdict("PUT", "/api/player/progress") == "drop"
    assert G.write_verdict("GET", "/api/player/notes/movie/1") is None
    assert not G.is_guest(1)
    r = _as(1).put("/api/player/progress", json={"item_type": "movie", "item_id": "987654",
                                                 "position_seconds": 5, "duration_seconds": 100})
    assert "guest" not in (r.get_json() or {})


def test_sign_in_as_guest_only_when_on(db, guest):
    c = web_server.app.test_client()
    assert c.get("/api/auth/guest/available").get_json()["enabled"] is True
    r = c.post("/api/auth/guest")
    assert r.status_code == 200 and r.get_json()["profile"]["id"] == guest
    with c.session_transaction() as s:
        assert s["profile_id"] == guest
    # and a guest can sign out again
    assert c.post("/api/auth/logout").status_code != 403

    db.update_profile(guest, disabled=1)
    c2 = web_server.app.test_client()
    assert c2.get("/api/auth/guest/available").get_json()["enabled"] is False
    assert c2.post("/api/auth/guest").status_code == 403


def test_a_device_knows_it_is_the_guest(db, guest):
    token, _ = T.create(db, name="Living room")
    c = web_server.app.test_client()
    h = {"X-Device-Token": token}
    assert c.post("/api/devices/me/profile", headers=h, json={"profile_id": guest}).status_code == 200
    assert c.get("/api/devices/me", headers=h).get_json()["profile"]["guest"] is True
    r = c.post("/api/devices/me/switch-profile", headers=h, json={"profile_id": guest})
    assert r.get_json()["profile"]["guest"] is True


# ── sign-in and the guest (chat, dec 2: "can't enable password login, guest
# wouldn't be able to login") ─────────────────────────────────────────────


def _sign_in_ready(monkeypatch, db, guest):
    """every real profile has a password, the guest has nothing (as it never
    does), and the settings write lands in a dict, not the test config"""
    values = {"security.require_login": False}
    cm = web_server.config_manager
    real_get = cm.get
    monkeypatch.setattr(cm, "get", lambda k, d=None: values[k] if k in values else real_get(k, d))
    real_set = cm.set
    monkeypatch.setattr(cm, "set", lambda k, v, *a, **kw: values.__setitem__(k, v)
                        if k.startswith("security.") else real_set(k, v, *a, **kw))
    real_methods = type(db).profile_sign_in_methods

    def methods(self, pid):
        if int(pid) == int(guest):
            return real_methods(self, pid)
        return {"password": True, "plex": False, "oidc": False}
    _ways(monkeypatch, db, methods)
    monkeypatch.setattr(type(db), "profile_has_password", lambda self, pid: True)
    return values


def _ways(monkeypatch, db, methods):
    """stand in for both reads: one profile's ways in, and everyone's at once
    (the settings gate's, #2816), so profiles other tests left don't count"""
    monkeypatch.setattr(type(db), "profile_sign_in_methods", methods)
    monkeypatch.setattr(type(db), "all_profile_sign_in_methods",
                        lambda self: {int(p["id"]): methods(self, p["id"]) for p in self.get_all_profiles()})


def test_the_guest_never_blocks_sign_in(db, guest):
    from core.security.login_provisioning import (
        SignInWays, members_without_a_way_in, profiles_without_oidc)
    profiles = [{"id": 1, "name": "Admin"}, {"id": guest, "name": "Guest", "is_guest": True},
                {"id": 7, "name": "Bare"}]
    none = {"password": False, "plex": False, "oidc": False}
    # a real profile with no password is still named, the guest isn't
    assert members_without_a_way_in(profiles, lambda pid: none, SignInWays()) == [{"id": 7, "name": "Bare"}]
    assert guest not in [m["id"] for m in profiles_without_oidc(profiles, lambda pid: none)]


def test_turning_sign_in_on_turns_the_guest_off(db, guest, monkeypatch):
    values = _sign_in_ready(monkeypatch, db, guest)
    r = _as(1).post("/api/settings", json={"security": {"require_login": True}})
    body = r.get_json()
    assert r.status_code == 200 and body["success"], body
    assert values["security.require_login"] is True
    assert body["guest_turned_off"] == "Guest"
    assert db.get_profile(guest)["disabled"]

    # and off again offers it back
    admin = _as(1)
    with admin.session_transaction() as s:
        s["login_authenticated"] = True
    monkeypatch.setattr("core.security.step_up.request_refusal", lambda *a, **k: None)
    r = admin.post("/api/settings", json={"security": {"require_login": False}})
    body = r.get_json()
    assert r.status_code == 200 and body["guest_offer"] == {"id": guest, "name": "Guest"}, body
    assert db.get_profile(guest)["disabled"]  # offered, not turned on behind the admin's back


def test_a_guest_turned_off_first_doesnt_block_sign_in(db, guest, monkeypatch):
    """#2447: Guest turned off on People, then Require sign-in. a switched-off
    guest is still the guest: never named, never needs a password"""
    values = _sign_in_ready(monkeypatch, db, guest)
    db.update_profile(guest, disabled=1)
    r = _as(1).post("/api/settings", json={"security": {"require_login": True}})
    body = r.get_json()
    assert r.status_code == 200 and body["success"], body
    assert values["security.require_login"] is True
    assert db.get_profile(guest)["disabled"]


def test_a_real_profile_with_no_password_still_blocks_sign_in(db, guest, monkeypatch):
    _sign_in_ready(monkeypatch, db, guest)
    bare = db.create_profile("NoPassword-guesttest", "#123456", is_admin=False)
    real = type(db).profile_sign_in_methods

    def methods(self, pid):
        if int(pid) == int(bare):
            return {"password": False, "plex": False, "oidc": False}
        return real(self, pid)
    _ways(monkeypatch, db, methods)
    try:
        r = _as(1).post("/api/settings", json={"security": {"require_login": True}})
        body = r.get_json()
        assert r.status_code == 400
        assert [m["id"] for m in body["stranded"]] == [bare]
        assert "NoPassword-guesttest" in body["error"] and "Guest" not in body["error"]
        assert not db.get_profile(guest)["disabled"]  # a refused save leaves the guest alone
    finally:
        db.delete_profile(bare)


def test_follow_login_mode_leaves_a_guest_the_admin_turned_on(db, guest):
    # sign-in already on and staying on: the admin's guest choice stands
    assert G.follow_login_mode(db, before=True, after=True) == {}
    assert not db.get_profile(guest)["disabled"]
