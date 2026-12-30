"""the web calls of plugins and the key for writing one (api/plugins.py, core/mcp/plugin_dev.py)"""

from __future__ import annotations

import io
import json

import pytest

web_server = pytest.importorskip("web_server")

from core.mcp import plugin_dev  # noqa: E402
from core.plugins import background, host, places, store  # noqa: E402
from tests.plugins.conftest import manifest, zipped  # noqa: E402
from tests.test_friend_place import _client  # noqa: E402

CODE = "def section(ctx, place, about):\n    return {'items': [{'title': 'hi ' + ctx.mine['name']}]}\n"
WANTS = ["can:sections"]


@pytest.fixture
def server(tmp_path, monkeypatch):
    db = web_server.get_database()
    monkeypatch.setattr(store, "root", lambda: tmp_path / "plugins")
    monkeypatch.setattr(host, "safe_mode", lambda: False)
    monkeypatch.setattr(background, "start", lambda: None)
    door = {"locked": True}
    monkeypatch.setattr("core.security.step_up.needs_proof", lambda *_a: door["locked"])
    monkeypatch.setattr("core.security.step_up._request_refusal", lambda: None)
    db.plugins_test_door = door
    places._reset_for_tests()
    yield db
    host.stop_all()
    for p in store.every(db):
        store.forget(db, p["id"])
    plugin_dev.revoke(db)
    background._wanted = None


def _upload(client, **more):
    m = manifest(can=["sections"], places=["home"], personal_settings=[{"key": "name", "type": "text"}],
                 settings=[{"key": "token", "type": "secret"}], **more)
    raw = zipped({"plugin.json": json.dumps(m), "main.py": CODE})
    return client.post("/api/plugins/look", data={"file": (io.BytesIO(raw), "demo.zip")}).get_json()


def test_from_the_upload_to_a_row_in_the_player(server):
    c = _client()
    assert c.get("/api/player/plugins").get_json()["plugins"] == []
    seen = _upload(c)
    assert seen["success"] and seen["wants"][0]["what"] == WANTS[0]
    assert c.post("/api/plugins/install", json={"look": seen["look"]}).status_code == 400
    made = c.post("/api/plugins/install", json={"look": seen["look"], "allow": WANTS})
    assert made.status_code == 201 and made.get_json()["plugin"]["is_on"] is True
    [me] = c.get("/api/player/plugins").get_json()["plugins"]
    assert me["places"] == ["home"] and me["settings"] is True
    assert c.put("/api/player/plugins/demo/settings", json={"settings": {"name": "June"}}).get_json()["fields"][0][
        "value"] == "June"
    out = c.get("/api/player/plugins/rows?place=home").get_json()
    assert out["sections"][0]["items"][0]["title"] == "hi June"
    assert c.get("/api/player/plugins/rows?place=cellar").status_code == 400
    assert c.put("/api/player/plugins/demo/settings", json={"on": False}).status_code == 200
    assert c.get("/api/player/plugins").get_json()["plugins"][0]["off"] is True
    assert c.put("/api/player/plugins/demo/settings", json={"on": True}).status_code == 200
    assert c.put("/api/player/plugins/demo/settings", json={"spots": {"home": False}}).status_code == 200
    assert c.get("/api/player/plugins").get_json()["plugins"][0]["spots"]["home"] is False
    assert c.put("/api/player/plugins/demo/settings", json={"spots": {"everywhere": False}}).status_code == 400
    assert c.put("/api/player/plugins/demo/settings", json={"spots": {"home": "no"}}).status_code == 400
    assert c.put("/api/player/plugins/demo/settings", json={"on": True}).status_code == 200
    # the one for everybody has a switch of its own, this isn't a second way to it
    assert c.put("/api/plugins/demo/settings", json={"on": False}).status_code == 400
    c.put("/api/plugins/demo/settings", json={"settings": {"token": "abc123"}})
    assert "abc123" not in c.get("/api/plugins/demo/settings").get_data(as_text=True)
    # what it may do can be taken back
    c.put("/api/plugins/demo/allow", json={"what": WANTS[0], "yes": False})
    assert c.get("/api/player/plugins/rows?place=home").get_json()["sections"] == []
    assert c.put("/api/plugins/demo/allow", json={"what": "can:everything", "yes": True}).status_code == 400
    c.put("/api/plugins/demo/allow", json={"what": WANTS[0], "yes": True})
    assert c.put("/api/plugins/demo/on", json={"on": False}).get_json()["plugin"]["is_on"] is False
    assert c.get("/api/player/plugins").get_json()["plugins"] == []
    assert c.delete("/api/plugins/demo").status_code == 200 and c.delete("/api/plugins/demo").status_code == 404
    assert c.get("/api/plugins").get_json()["plugins"] == []


def test_not_where_anybody_in_the_network_is_the_admin(server):
    c = _client()
    seen = _upload(c)
    server.plugins_test_door["locked"] = False
    for path, body in (("install", {"look": seen["look"], "allow": WANTS}), ("dev-key", {})):
        r = c.post(f"/api/plugins/{path}", json=body)
        assert r.status_code == 409 and r.get_json()["code"] == "needs_pin", path
    assert store.every(server) == [] and c.get("/api/plugins").get_json()["needs_pin"] is True
    assert plugin_dev.until(server) is None


def test_only_an_admin_gets_near_it(server):
    pid = server.create_profile("Member")
    c = _client(pid)
    try:
        for method, path in (("get", ""), ("post", "/look"), ("post", "/install"), ("post", "/newer"), ("put", "/safe-mode"),
                             ("post", "/dev-key"), ("delete", "/dev-key"), ("delete", "/demo"), ("put", "/demo/on"),
                             ("put", "/demo/allow"), ("post", "/demo/look"), ("get", "/demo/log"),
                             ("get", "/demo/settings"), ("put", "/demo/settings")):
            assert getattr(c, method)(f"/api/plugins{path}", json={} if method != "get" else None).status_code == 403, path
        assert c.get("/api/player/plugins").status_code == 200
    finally:
        server.delete_profile(pid)


def test_what_runs_code_here_asks_who_you_are_again():
    from core.security.step_up import requires_step_up
    rules = {r.rule: web_server.app.view_functions[r.endpoint] for r in web_server.app.url_map.iter_rules()
             if r.rule.startswith("/api/plugins")}
    assert {r for r, v in rules.items() if requires_step_up(v)} == {
        "/api/plugins/install", "/api/plugins/dev-key", "/api/plugins/<ident>/allow"}
    from core.permissions import declared_access
    mine = [r for r in web_server.app.url_map.iter_rules() if r.rule.startswith("/api/player/plugins")]
    assert len(mine) == 6
    for r in mine:
        assert declared_access(web_server.app.view_functions[r.endpoint]) == ("perm", "music.plugins"), r.rule


# ── a plugin written by an assistant ─────────────────────────────────────

def _stranger():
    """the suite's own client is signed in as the admin"""
    from flask.testing import FlaskClient
    return FlaskClient(web_server.app, web_server.app.response_class)


def _mcp(key, method, **params):
    return _stranger().post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                            headers={"Authorization": f"Bearer {key}", "MCP-Protocol-Version": "2025-11-25"})


def _tool(key, name, **args):
    r = _mcp(key, "tools/call", name=name, arguments=args)
    assert r.status_code == 200 and "result" in r.get_json(), (r.status_code, r.get_data(as_text=True)[:300])
    out = r.get_json()["result"]
    text = out["content"][0]["text"]
    return out.get("isError", False), (json.loads(text) if text.startswith("{") else text)


def test_the_key_opens_six_tools_and_no_other_door(server):
    c = _client()
    made = c.post("/api/plugins/dev-key").get_json()
    key = made["key"]
    names = [t["name"] for t in _mcp(key, "tools/list").get_json()["result"]["tools"]]
    assert names == ["plugin_docs", "plugin_list", "plugin_files", "plugin_write", "plugin_try", "plugin_log"]
    plain = _stranger()
    for path in ("/api/v1/system/status", "/api/v1/library/artists"):
        assert plain.get(path, headers={"Authorization": f"Bearer {key}"}).status_code in (401, 403), path
    from api import auth
    for path, method in (("/api/plugins", "POST"), ("/mcp", "GET"), ("/api/v1/system/status", "POST")):
        with web_server.app.test_request_context(path, method=method, headers={"Authorization": f"Bearer {key}"}):
            assert auth.request_has_valid_api_key() is False, path
    again = c.post("/api/plugins/dev-key").get_json()["key"]
    assert _mcp(key, "tools/list").status_code in (401, 404), "a new one ends the one before"
    assert c.get("/api/plugins").get_json()["dev_key_until"]
    c.delete("/api/plugins/dev-key")
    assert _mcp(again, "tools/list").status_code in (401, 404)
    with server._get_connection() as conn:
        conn.execute("INSERT INTO plugin_dev_keys VALUES (?, 1)", (plugin_dev._hash("sk_plugin_old"),))
        conn.commit()
    assert _mcp("sk_plugin_old", "tools/list").status_code in (401, 404), "a day is over"


def test_writing_one_trying_it_and_a_person_switching_it_on(server):
    key = _client().post("/api/plugins/dev-key").get_json()["key"]
    bad, said = _tool(key, "plugin_docs")
    assert not bad and "plugin.json" in said["guide"] and "def section" in said["guide"]
    files = {"plugin.json": json.dumps(manifest(can=["page", "downloads"])),
             "main.py": "def page(ctx, path):\n    print('here')\n    return 1/0\ndef find(ctx, s):\n    return []\n"
                        "def download(ctx, song, folder):\n    open(folder + '/a.mp3', 'w').write('x')\n"}
    bad, said = _tool(key, "plugin_write", id="demo", files=files)
    assert not bad and said["is_on"] is False
    for _ in range(4):
        bad, said = _tool(key, "plugin_try", id="demo", function="page", args=["x"])
    assert said["ok"] is False and "ZeroDivisionError" in said["broken"] and store.get(server, "demo")["strikes"] == 0
    bad, said = _tool(key, "plugin_try", id="demo", function="download", args=[{"id": 1}, "/somewhere/else"])
    assert said["answer"]["in_the_folder"] == {"a.mp3": 1}
    # the wrong file is left out, the rest stays
    bad, said = _tool(key, "plugin_write", id="demo", files={"main.py": files["main.py"].replace("1/0", "'ok'"),
                                                              "notes.txt": "x"})
    assert said["files"] == ["main.py", "notes.txt", "plugin.json"]
    assert _tool(key, "plugin_try", id="demo", function="page", args=["x"])[1]["answer"] == "ok"
    for name in ("../x.py", "/etc/x"):
        assert _tool(key, "plugin_write", id="demo", files={name: "x"})[0] is True
    assert _client().put("/api/plugins/demo/on", json={"on": True}).get_json()["plugin"]["is_on"] is True
    bad, said = _tool(key, "plugin_write", id="demo", files=files)
    assert bad and "switched on" in str(said)


def test_the_ones_that_come_with_it_need_no_door(server):
    """they are ours. a plugin of somebody else still waits for a pin"""
    c = _client()
    server.plugins_test_door["locked"] = False
    first = c.get("/api/plugins").get_json()
    lights = next(r for r in first["ready"] if r["id"] == "lights")
    assert lights["source"] == "soulsync:lights" and "asks:playing" in [w["what"] for w in lights["wants"]]
    seen = c.post("/api/plugins/look", json={"source": lights["source"]}).get_json()
    made = c.post("/api/plugins/install", json={"look": seen["look"], "allow": [w["what"] for w in seen["wants"]]})
    assert made.status_code == 201
    card = made.get_json()["plugin"]
    assert (card["source"], card["homepage"], card["test"]) == ("soulsync:lights", "", True)
    assert "lights" not in [r["id"] for r in c.get("/api/plugins").get_json()["ready"]]
    said = c.post("/api/plugins/lights/test")
    assert said.status_code == 400 and "need an address" in said.get_json()["error"]
    other = _upload(c)
    assert c.post("/api/plugins/install", json={"look": other["look"], "allow": WANTS}).status_code == 409
    assert c.post("/api/plugins/demo/test").status_code == 404


def test_a_beat_and_a_watched_movie_reach_plugins(server, monkeypatch):
    from core.plugins import players
    told = []
    monkeypatch.setattr(background, "wanted", lambda _event: True)
    monkeypatch.setattr(players, "_tell", lambda _db, who, event, about, **_more: told.append((event, about.get("state"), about["title"])))
    players._reset_for_tests()
    c = _client()
    beat = {"session": "s1", "item_type": "movie", "item_id": "3", "position": 1, "duration": 60, "playing": True,
            "meta": {"title": "Paper Boats"}}
    assert c.post("/api/player/presence", json=beat).status_code == 200
    assert c.delete("/api/player/presence?session=s1").status_code == 200
    for _ in range(2):
        c.post("/api/player/progress/finish", json={"item_type": "youtube", "item_id": "abc", "duration_seconds": 60,
                                                    "meta": {"title": "A video"}})
    assert told == [("playback_changed", "started", "Paper Boats"), ("playback_changed", "stopped", "Paper Boats"),
                    ("played", None, "A video")]
