"""play on through the real app: a TV waits on its inbox and so reads as
online; a phone of the same profile lists it, sees what it plays (its
presence beats carry the device) and sends it commands. another profile's
phone can't see or drive it, and a browser has no inbox."""

from __future__ import annotations

from uuid import uuid4

import pytest

web_server = pytest.importorskip("web_server")

from core.connect import device_tokens as T  # noqa: E402
from core.player import presence, remote  # noqa: E402


@pytest.fixture
def db():
    return web_server.get_database()


@pytest.fixture(autouse=True)
def _clean():
    T._reset_for_tests()
    remote._reset_for_tests()
    yield
    remote._reset_for_tests()


def _device(db, name, profile_id):
    token, did = T.create(db, name=name, platform="android", app="player", kind=T.KIND_PLAYER)
    assert T.pick_profile(db, did, profile_id)
    return token, did


def _h(token):
    return {"X-Device-Token": token}


@pytest.fixture
def screens(db):
    other = db.create_profile("remote_other_%s" % uuid4().hex[:6], "#123456", None, is_admin=False)
    tv = _device(db, "Living room TV", 1)
    phone = _device(db, "Phone", 1)
    stranger = _device(db, "Their phone", other)
    yield {"tv": tv, "phone": phone, "stranger": stranger}
    for _, did in (tv, phone, stranger):
        T.revoke(db, did)
    db.delete_profile(other)


def test_a_waiting_tv_is_listed_and_driven(screens):
    c = web_server.app.test_client()
    tv_token, tv_id = screens["tv"]
    phone_token, phone_id = screens["phone"]
    # not waiting yet: not there
    assert c.get("/api/player/remote/targets", headers=_h(phone_token)).get_json()["targets"] == []
    assert c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token)).get_json()["commands"] == []
    targets = c.get("/api/player/remote/targets", headers=_h(phone_token)).get_json()["targets"]
    assert [t["device_id"] for t in targets] == [str(tv_id)]
    # the tv never lists itself
    assert c.get("/api/player/remote/targets", headers=_h(tv_token)).get_json()["targets"] == []

    r = c.post(f"/api/player/remote/{tv_id}/command", headers=_h(phone_token),
               json={"action": "play_item", "args": {"item_type": "movie", "item_id": "42", "position_ms": 61000}})
    assert r.status_code == 200
    got = c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token)).get_json()["commands"]
    assert got[0]["action"] == "play_item" and got[0]["args"]["item_id"] == "42"
    assert got[0]["args"]["position_ms"] == 61000


def test_the_phone_sees_what_the_tv_plays(screens):
    c = web_server.app.test_client()
    tv_token, tv_id = screens["tv"]
    phone_token, _ = screens["phone"]
    c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token))
    beat = {"session": "tv-" + uuid4().hex[:6], "item_type": "movie", "item_id": "42",
            "position": 120, "duration": 6000, "playing": True, "meta": {"title": "Dune"}}
    assert c.post("/api/player/presence", headers=_h(tv_token), json=beat).status_code == 200
    try:
        now = c.get("/api/player/remote/targets", headers=_h(phone_token)).get_json()["targets"][0]["now"]
        assert now["title"] == "Dune" and now["playing"] is True and now["position"] >= 120
    finally:
        presence.stop(1, beat["session"])


def test_an_episode_on_the_tv_says_its_show(screens):
    """bring it back to the phone needs the show, for next episode and progress"""
    c = web_server.app.test_client()
    tv_token, _ = screens["tv"]
    phone_token, _ = screens["phone"]
    c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token))
    beat = {"session": "tv-" + uuid4().hex[:6], "item_type": "episode", "item_id": "401",
            "position": 30, "duration": 3000, "playing": False,
            "meta": {"title": "Good News About Hell", "parent_id": "40"}}
    assert c.post("/api/player/presence", headers=_h(tv_token), json=beat).status_code == 200
    try:
        now = c.get("/api/player/remote/targets", headers=_h(phone_token)).get_json()["targets"][0]["now"]
        assert now["parent_id"] == "40" and now["item_type"] == "episode"
    finally:
        presence.stop(1, beat["session"])


def test_another_profile_cant_see_or_drive_it(screens):
    c = web_server.app.test_client()
    tv_token, tv_id = screens["tv"]
    stranger_token, _ = screens["stranger"]
    c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token))
    assert c.get("/api/player/remote/targets", headers=_h(stranger_token)).get_json()["targets"] == []
    r = c.post(f"/api/player/remote/{tv_id}/command", headers=_h(stranger_token), json={"action": "pause"})
    assert r.status_code == 404
    assert c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token)).get_json()["commands"] == []


def test_a_bad_command_is_refused(screens):
    c = web_server.app.test_client()
    tv_token, tv_id = screens["tv"]
    phone_token, _ = screens["phone"]
    c.get("/api/player/remote/inbox?wait=0", headers=_h(tv_token))
    r = c.post(f"/api/player/remote/{tv_id}/command", headers=_h(phone_token), json={"action": "rm -rf"})
    assert r.status_code == 400


def test_a_browser_has_no_inbox():
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    assert c.get("/api/player/remote/inbox?wait=0").status_code == 403
