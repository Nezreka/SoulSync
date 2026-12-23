"""playing the paired PS5 or PC from the tv and phone apps: an admin's own
device, or one on a profile it's shared with, never with the switch off, and
only playing (never pairing, adding, removing, installing, or learning the
console's address)."""

from __future__ import annotations

import json

import pytest
from flask import g

from tests.games.test_remote_playstation_start import _paired_ps5


@pytest.fixture
def tv(tmp_path, monkeypatch):
    """a client acting as a paired tv: what web_server's device gate puts on g"""
    client, lib, ps5, _argvs = _paired_ps5(tmp_path, monkeypatch)
    from core.games import bridge_install as BI
    monkeypatch.setattr(BI, "status", lambda: {"installed": True, "caps": {"webrtc": True, "chiaki": True, "moonlight": True}})
    who = {"profile": 1, "admins": {1}}

    class _DB:
        def get_profile(self, pid):
            return {"id": pid, "is_admin": pid in who["admins"]}

        def get_all_profiles(self):
            return [{"id": i, "name": f"P{i}", "is_admin": i in who["admins"]} for i in (1, 7, 8)]
    import database.music_database as MDB
    monkeypatch.setattr(MDB, "get_database", lambda: _DB())

    @client.application.before_request
    def _device():
        g.device_auth, g.device = True, {"id": 5, "platform": "android_tv"}
        g.profile_id, g.is_admin = who["profile"], False
    return client, lib, ps5, who


def _routes(host, sid="remote-x"):
    s = f"/api/games/remote/sessions/{sid}"
    return [("get", f"/api/games/remote/hosts/{host}/apps"), ("post", f"/api/games/remote/hosts/{host}/sessions"),
            ("get", s), ("get", f"{s}/webrtc/ice-config"), ("post", f"{s}/webrtc/offer"),
            ("post", f"{s}/webrtc/ice"), ("post", f"{s}/end")]


def test_the_switch_turns_every_tv_off_even_the_first_admins(tv):
    client, lib, ps5, _ = tv
    assert lib.settings.remote_play_devices is True
    lib.settings.update({"remote_play_devices": False})
    lib.remote_hosts.set_players(ps5["id"], {1: ""}, admins={1})
    assert client.get("/api/games/remote/player").get_json() == {"hosts": []}
    for method, path in _routes(ps5["id"]):
        r = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403 and r.get_json()["code"] == "remote_play_admin_only", path


def test_an_admins_tv_plays_with_the_switch_on(tv):
    client, lib, ps5, _ = tv
    lib.settings.update({"remote_play_devices": True})
    body = client.get("/api/games/remote/player").get_json()
    assert body["hosts"] == [{"id": ps5["id"], "kind": "chiaki", "name": "PS5-672", "model": "PS5", "can_play": True}]
    assert "192.168" not in json.dumps(body) and "11:22" not in json.dumps(body)
    r = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={"wake": False})
    assert r.status_code == 201, r.get_data(as_text=True)
    sid = r.get_json()["session"]["session_id"]
    assert client.get(f"/api/games/remote/sessions/{sid}").status_code == 200
    assert client.get(f"/api/games/remote/sessions/{sid}/webrtc/ice-config").status_code == 200
    assert client.post(f"/api/games/remote/sessions/{sid}/end", json={}).status_code == 200


def test_anyone_elses_tv_never_does(tv):
    client, lib, ps5, who = tv
    lib.settings.update({"remote_play_devices": True})
    r = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={"wake": False})
    sid = r.get_json()["session"]["session_id"]
    who["profile"] = 7
    assert client.get("/api/games/remote/player").get_json() == {"hosts": []}
    for method, path in _routes(ps5["id"], sid):
        r = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        assert r.status_code == 403, path
    # a second admin has their own, not the first one's running game
    who["profile"], who["admins"] = 8, {1, 8}
    assert client.get("/api/games/remote/player").get_json()["hosts"]
    assert client.get(f"/api/games/remote/sessions/{sid}").get_json()["code"] == "not_your_session"


def test_a_missing_bridge_says_so_instead_of_offering_play(tv, monkeypatch):
    client, lib, _ps5, _ = tv
    from core.games import bridge_install as BI
    lib.settings.update({"remote_play_devices": True})
    monkeypatch.setattr(BI, "status", lambda: {"installed": True, "caps": {"moonlight": True, "chiaki": False}})
    assert client.get("/api/games/remote/player").get_json()["hosts"][0]["can_play"] is False


def test_a_size_that_is_no_number_is_said_in_words(tv):
    client, lib, ps5, _ = tv
    lib.settings.update({"remote_play_devices": True})
    for name, value in (("fps", "fast"), ("height", [1080]), ("bitrate_kbps", {"a": 1})):
        r = client.post(f"/api/games/remote/hosts/{ps5['id']}/sessions", json={name: value})
        assert r.status_code == 400 and r.get_json()["error"] == f"{name} has to be a number."
