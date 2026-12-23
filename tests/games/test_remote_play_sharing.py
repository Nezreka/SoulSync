"""who plays a paired console, and as which PSN account: several pairings on
one console, shared with the profiles an admin picks."""

from __future__ import annotations

import json

import pytest

from core.games import chiaki_protocol as CH
from tests.games.test_remote_playstation_start import _flag, _paired_ps5

DAD, KID = "1234567890123456789", "42"


@pytest.fixture
def house(tmp_path, monkeypatch):
    """a PS5 paired as the admin (1) and again as the kid (7); 8 is nobody's"""
    client, lib, ps5, argvs = _paired_ps5(tmp_path, monkeypatch)
    # each account its own key, as the console gives them
    monkeypatch.setattr(CH, "pair_playstation_host", lambda host, pin, psn, **kw: {
        "paired": True, "host_type": "PS5", "rp_key": "bb" * 16, "regist_key": f"key{pin[:3]}",
        "psn_account_id": CH.normalize_psn_account_id(psn), "host_id": "PS5HOST", "host_name": "PS5-672",
        "mac_address": "112233445566"})
    import database.music_database as MDB

    class _DB:
        def get_profile(self, pid):
            return {"id": pid, "is_admin": pid == 1}

        def get_all_profiles(self):
            return [{"id": i, "name": n, "is_admin": i == 1} for i, n in ((1, "Dad"), (7, "Kid"), (8, "Friend"))]
    monkeypatch.setattr(MDB, "get_database", lambda: _DB())
    from core.games import bridge_install as BI
    monkeypatch.setattr(BI, "status", lambda: {"installed": True, "caps": {"chiaki": True}})
    me = {"profile": 1}

    from flask import g

    @client.application.before_request
    def _who():
        g.profile_id, g.is_admin = me["profile"], me["profile"] == 1
    return client, lib, ps5["id"], argvs, me


def _pair_kid(client, host):
    r = client.post(f"/api/games/remote/hosts/{host}/pair",
                    json={"pin": "77712345", "psn_account_id": KID, "account_name": "Kid's PS4", "another": True})
    assert r.status_code == 200, r.get_data(as_text=True)
    return client.get(f"/api/games/remote/hosts/{host}/access").get_json()


def _share(client, host, *players):
    return client.put(f"/api/games/remote/hosts/{host}/access",
                      json={"players": [{"profile_id": p, "account_id": a} for p, a in players]})


def test_each_profile_signs_in_as_its_own_account(house):
    client, lib, host, argvs, me = house
    access = _pair_kid(client, host)
    assert [a["name"] for a in access["accounts"]] == ["Main account", "Kid's PS4"]
    assert "key777" not in json.dumps(access) and "rp_key" not in json.dumps(access)
    kid = access["accounts"][1]["id"]
    assert _share(client, host, (7, kid)).status_code == 200

    for profile, key in ((1, "a1b2c3d4"), (7, "key777")):
        me["profile"] = profile
        r = client.post(f"/api/games/remote/hosts/{host}/sessions", json={})
        assert r.status_code == 201, r.get_data(as_text=True)
        assert _flag(argvs[-1], "--regist-key") == key
        client.post(f"/api/games/remote/sessions/{r.get_json()['session']['session_id']}/end", json={})
    # the kid's passcode is the kid's, not the admin's
    r = client.post(f"/api/games/remote/hosts/{host}/sessions", json={"login_pin": "1111"})
    assert _flag(argvs[-1], "--login-pin") == "1111"
    client.post(f"/api/games/remote/sessions/{r.get_json()['session']['session_id']}/end", json={})
    me["profile"] = 1
    client.post(f"/api/games/remote/hosts/{host}/sessions", json={})
    assert _flag(argvs[-1], "--login-pin") is None


def test_pairing_the_same_account_twice_renews_it(house):
    client, lib, host, _argvs, _me = house
    _pair_kid(client, host)
    assert len(_pair_kid(client, host)["accounts"]) == 2
    # and the first account paired again stays the first one
    client.post(f"/api/games/remote/hosts/{host}/pair", json={"pin": "11112345", "psn_account_id": DAD, "another": True})
    assert len(lib.remote_hosts.accounts(host)) == 2


def test_only_who_it_is_shared_with(house):
    client, lib, host, _argvs, me = house
    _share(client, host, (7, ""))
    me["profile"] = 8
    assert client.get("/api/games/remote/player").get_json() == {"hosts": []}
    assert client.get("/api/games/remote/player/state").get_json() == {"states": {}}
    assert client.post(f"/api/games/remote/hosts/{host}/sessions", json={}).status_code == 403
    me["profile"] = 7
    body = client.get("/api/games/remote/player").get_json()
    assert [h["id"] for h in body["hosts"]] == [host] and body["can_manage"] is False
    # playing isn't running it
    for method, path in (("get", f"hosts/{host}/access"), ("put", f"hosts/{host}/access"), ("get", "hosts"),
                         ("delete", f"hosts/{host}"), ("post", f"hosts/{host}/pair")):
        r = getattr(client, method)(f"/api/games/remote/{path}", **({} if method == "get" else {"json": {}}))
        assert r.status_code == 403, path


def test_one_screen_and_the_admin_decides(house):
    client, lib, host, _argvs, me = house
    _share(client, host, (7, ""))
    me["profile"] = 7
    kid = client.post(f"/api/games/remote/hosts/{host}/sessions", json={}).get_json()["session"]["session_id"]
    assert client.get("/api/games/remote/player").get_json()["hosts"][0]["playing"]["me"] is True
    me["profile"] = 1
    on = client.get("/api/games/remote/player").get_json()["hosts"][0]["playing"]
    assert (on["by"], on["me"], on["session_id"]) == ("Kid", False, kid)
    r = client.post(f"/api/games/remote/hosts/{host}/sessions", json={})
    assert r.status_code == 409 and r.get_json() == {
        "error": "Kid is playing on it right now.", "code": "in_use", "by": "Kid", "can_take_over": True}
    mine = client.post(f"/api/games/remote/hosts/{host}/sessions", json={"take_over": True})
    assert mine.status_code == 201 and lib.remote_hosts.get_session(kid) is None
    # nobody but an admin takes one over, whatever they ask for
    me["profile"] = 7
    r = client.post(f"/api/games/remote/hosts/{host}/sessions", json={"take_over": True})
    assert r.status_code == 409 and r.get_json()["can_take_over"] is False
    assert client.post(f"/api/games/remote/sessions/{mine.get_json()['session']['session_id']}/end",
                       json={}).status_code == 403


def test_taken_off_the_list_ends_their_stream_and_only_theirs(house):
    client, lib, host, _argvs, me = house
    _share(client, host, (7, ""))
    me["profile"] = 7
    sid = client.post(f"/api/games/remote/hosts/{host}/sessions", json={}).get_json()["session"]["session_id"]
    me["profile"] = 1
    _share(client, host, (7, ""), (8, ""))
    assert lib.remote_hosts.get_session(sid) is not None
    _share(client, host, (8, ""))
    assert lib.remote_hosts.get_session(sid) is None


def test_removing_an_account_takes_its_players_off_not_onto_the_admins(house):
    client, lib, host, _argvs, _me = house
    kid = _pair_kid(client, host)["accounts"][1]["id"]
    _share(client, host, (7, kid), (8, ""))
    assert client.delete(f"/api/games/remote/hosts/{host}/accounts/{kid}").status_code == 200
    assert lib.remote_hosts.players(host) == {8: ""}
    assert _share(client, host, (7, kid)).status_code == 400
    lib.remote_hosts.forget_profile(8)
    assert lib.remote_hosts.may_play(8) is False
    lib.remote_hosts.delete_host(host)
    with lib.db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM game_remote_accounts").fetchone()[0] == 0


def test_state_comes_from_the_console_and_is_not_asked_twice(house, monkeypatch):
    client, _lib, host, _argvs, _me = house
    asked = []

    def discover(timeout=1.0, target=""):
        asked.append(target)
        return [{"host": target, "status": "standby", "running": ""}]
    monkeypatch.setattr(CH, "discover_playstation_hosts", discover)
    for _ in range(3):
        assert client.get("/api/games/remote/player/state").get_json() == {
            "states": {host: {"state": "standby", "running": ""}}}
    assert asked == ["192.168.86.22"]


def test_a_pcs_own_art_and_nothing_that_is_not_a_picture(house, monkeypatch):
    client, lib, _host, _argvs, _me = house
    from core.games import moonlight_protocol as ML
    pc = lib.remote_hosts.add_host(kind="moonlight", host="192.168.86.21", name="PC")
    with lib.db.connect() as conn:
        conn.execute("UPDATE game_remote_hosts SET paired = 1 WHERE id = ?", (pc["id"],))
        conn.commit()
    art = {"1": b"\x89PNG....", "2": b"<html>"}
    monkeypatch.setattr(ML, "fetch_app_art", lambda host, identity, app_id, **kw: art.get(app_id))
    r = client.get(f"/api/games/remote/hosts/{pc['id']}/apps/1/art")
    assert r.status_code == 200 and r.mimetype == "image/png" and r.data == art["1"]
    assert client.get(f"/api/games/remote/hosts/{pc['id']}/apps/2/art").status_code == 404
