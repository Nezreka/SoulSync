"""/api/database/bundle: admin only, json or PUT for every write, and the
whole round trip through the routes (download, upload in pieces, check,
confirm, staged)."""

from __future__ import annotations

import io
import os
import time
import zipfile

import pytest
from flask import Flask

import core.profile_context as profile_context
from api import database_bundle as routes
from core import backup_bundle as bb
from core import backup_bundle_boot as boot
from core import db_integrity as dbi

from tests.test_backup_bundle import _get, _set, env  # noqa: F401 - the fixture

ROUTES = [
    ("GET", "/api/database/bundle"),
    ("POST", "/api/database/bundle/export"),
    ("DELETE", "/api/database/bundle/export"),
    ("GET", "/api/database/bundle/export/abc/download"),
    ("POST", "/api/database/bundle/upload"),
    ("PUT", "/api/database/bundle/upload/abc?offset=0"),
    ("DELETE", "/api/database/bundle/upload/abc"),
    ("POST", "/api/database/bundle/upload/abc/check"),
    ("POST", "/api/database/bundle/upload/abc/apply"),
    ("DELETE", "/api/database/bundle/staged"),
]


@pytest.fixture()
def client(env, monkeypatch):  # noqa: F811
    app = Flask(__name__)
    app.register_blueprint(routes.create_blueprint())
    routes.configure(SOULSYNC_VERSION="9.9.9+test")
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    return app.test_client()


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_route_is_admin_only(client, monkeypatch, method, path):
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    r = client.open(path, method=method, json={}, data=None)
    assert r.status_code == 403


def test_every_route_declares_admin_for_the_inventory():
    app = Flask(__name__)
    app.register_blueprint(routes.create_blueprint())
    rules = [r for r in app.url_map.iter_rules() if r.rule.startswith("/api/database/bundle")]
    assert len(rules) == len(ROUTES)
    for rule in rules:
        assert getattr(app.view_functions[rule.endpoint], "_soulsync_access", None) == ("admin", None), rule


@pytest.mark.parametrize("path", ["/api/database/bundle/export", "/api/database/bundle/upload",
                                  "/api/database/bundle/upload/abc/check", "/api/database/bundle/upload/abc/apply"])
def test_a_form_post_from_another_site_is_refused(client, path):
    r = client.post(path, data={"include_key": "1", "size": "10", "confirm": "true"})
    assert r.status_code == 415
    assert bb.export_status() is None and bb.upload_status() is None


def _wait(client, part, states, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/database/bundle").get_json()[part]
        if st and st["state"] not in states:
            return st
        time.sleep(0.05)
    raise AssertionError("still waiting")


def _download(client, include_key=False):
    r = client.post("/api/database/bundle/export", json={"include_key": include_key})
    assert r.status_code == 202, r.get_json()
    job = _wait(client, "export", ("preparing",))
    assert job["state"] == "ready"
    r = client.get(f"/api/database/bundle/export/{job['id']}/download")
    assert r.status_code == 200 and r.mimetype == "application/zip"
    assert r.headers["Cache-Control"] == "no-store"
    assert "attachment" in r.headers["Content-Disposition"]
    assert r.is_streamed
    return r.get_data()


def _upload(client, data, piece=200 * 1024):
    r = client.post("/api/database/bundle/upload", json={"size": len(data), "filename": "b.zip"})
    assert r.status_code == 200, r.get_json()
    up = r.get_json()["upload"]
    assert up["chunk_size"] == bb.UPLOAD_CHUNK
    for offset in range(0, len(data), piece):
        r = client.put(f"/api/database/bundle/upload/{up['id']}?offset={offset}",
                       data=data[offset:offset + piece], content_type="application/octet-stream")
        assert r.status_code == 200, r.get_json()
    r = client.post(f"/api/database/bundle/upload/{up['id']}/check", json={})
    assert r.status_code == 202
    return _wait(client, "upload", ("checking",))


def test_the_whole_round_trip_through_the_routes(client, env):  # noqa: F811
    data = _download(client)
    assert zipfile.ZipFile(io.BytesIO(data)).testzip() is None
    _set(env.music, "metadata", "marker", "changed")
    st = _upload(client, data)
    assert st["state"] == "ready" and st["plan"]["kind"] == "bundle"
    r = client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={})
    assert r.status_code == 400, "not without the confirm"
    r = client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={"confirm": True})
    assert r.status_code == 200 and r.get_json()["restart_needed"] is True
    status = client.get("/api/database/bundle").get_json()
    assert status["staged"]["summary"]["databases"][0] == "Music" and status["upload"] is None
    assert boot.apply_staged_bundle()["ok"] is True
    assert _get(env.music, "metadata", "marker") == "original"
    assert client.get("/api/database/bundle").get_json()["last_restore"]["ok"] is True


def test_a_piece_out_of_order_says_where_to_carry_on(client):
    r = client.post("/api/database/bundle/upload", json={"size": 100, "filename": "b.zip"})
    up = r.get_json()["upload"]
    r = client.put(f"/api/database/bundle/upload/{up['id']}?offset=10", data=b"x" * 10)
    assert r.status_code == 409 and r.get_json()["received"] == 0


def test_a_refused_upload_says_why(client, env):  # noqa: F811
    data = _download(client)
    with zipfile.ZipFile(io.BytesIO(data)) as zin:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as zout:
            for n in zin.namelist():
                body = zin.read(n)
                if n == "databases/player.db":
                    body = body[:-1] + bytes([body[-1] ^ 1])
                zout.writestr(n, body)
    st = _upload(client, out.getvalue())
    assert st["state"] == "refused" and "checksum" in st["error"]
    r = client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={"confirm": True})
    assert r.status_code == 409
    assert not os.path.exists(boot.staged_dir())


def test_a_single_music_database_takes_the_hot_restore(client, env, monkeypatch):  # noqa: F811
    single = os.path.join(str(env.tmp), "one.db")
    dbi.safe_backup(env.music, single)
    with open(single, "rb") as f:
        data = f.read()
    seen = []

    def hot(name):
        from flask import jsonify
        seen.append(name)
        return jsonify({"success": True, "restored_from": name})

    import api.database_admin as dba
    monkeypatch.setattr(dba, "restore_backup_endpoint", hot)
    st = _upload(client, data)
    r = client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={"confirm": True})
    body = r.get_json()
    assert r.status_code == 200 and body["single"] == "music" and seen == [body["backup"]]
    assert os.path.exists(os.path.join(env.data, body["backup"]))


def test_a_single_video_database_is_staged_the_video_way(client, env):  # noqa: F811
    import core.video.backup_restore as vbr
    single = os.path.join(str(env.tmp), "one.db")
    dbi.safe_backup(env.video, single)
    with open(single, "rb") as f:
        data = f.read()
    st = _upload(client, data)
    assert st["plan"]["name"] == "video" and st["plan"]["hot"] is False
    r = client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={"confirm": True})
    assert r.status_code == 200 and r.get_json()["restart_needed"] is True
    assert vbr.pending_restore()


def test_cancel_the_staged_restore(client, env):  # noqa: F811
    assert client.delete("/api/database/bundle/staged").status_code == 404
    st = _upload(client, _download(client))
    client.post(f"/api/database/bundle/upload/{st['id']}/apply", json={"confirm": True})
    assert client.delete("/api/database/bundle/staged").status_code == 200
    assert client.get("/api/database/bundle").get_json()["staged"] is None


def test_the_blueprint_is_registered_in_the_app():
    src = open(os.path.join(os.path.dirname(__file__), "..", "web_server.py"), encoding="utf-8").read()
    assert "\napp.register_blueprint(_bp_dbb())" in src
    assert "\n_cfg_dbb(SOULSYNC_VERSION=SOULSYNC_VERSION)" in src
