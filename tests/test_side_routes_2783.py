"""a side that's off doesn't load at all (#2783): its routes come from a
manifest as proxies, so its code is never imported until it's turned on.

these pin the manifest to the real blueprints (rebuild it with
SOULSYNC_REBUILD_SIDE_MANIFEST=1 and this file), that a proxy carries the
real view's access marks, runs the blueprint's own hooks when it calls
through, and answers the shared reads with the real route's shape while the
side is off."""

from __future__ import annotations

import json
import os

import pytest
from flask import Flask, g

from core import side_routes, sides
from core.connect.device_access import device_access
from core.permissions import declared_access


@pytest.fixture(scope="module")
def manifest():
    built = side_routes.build_manifest()
    if os.environ.get("SOULSYNC_REBUILD_SIDE_MANIFEST") == "1":
        with open(side_routes.MANIFEST_PATH, "w", encoding="utf-8") as fh:
            json.dump(built, fh, indent=1, sort_keys=True)
            fh.write("\n")
    return built


@pytest.fixture(autouse=True)
def _clean():
    saved = sides._check
    yield
    sides.set_check(saved)
    sides.forget()


def test_the_manifest_matches_the_real_blueprints(manifest):
    """a route added to a side without rebuilding the manifest would be
    missing whenever that side boots off"""
    assert side_routes.load_manifest() == json.loads(json.dumps(manifest)), (
        "rebuild: SOULSYNC_REBUILD_SIDE_MANIFEST=1 python -m pytest tests/test_side_routes_2783.py")
    assert {s: bool(v) for s, v in manifest.items()} == {s: True for s in side_routes.BLUEPRINTS}


def test_every_proxy_carries_the_real_views_marks(manifest):
    """the app-wide gates (device tokens, api key scopes, the route
    inventory) read these off the view: a proxy without them would be a
    hole or a refusal"""
    for side in side_routes.BLUEPRINTS:
        shadow = side_routes._shadow_app(side)
        app = Flask("proxy-marks")
        side_routes.register(app, side, manifest)
        for endpoint, real in shadow.view_functions.items():
            if endpoint == "static":
                continue
            proxy = app.view_functions[endpoint]
            assert declared_access(proxy) == declared_access(real), endpoint
            assert device_access(proxy) == device_access(real), endpoint
            assert getattr(proxy, "_soulsync_access_by_method", None) == \
                side_routes._mark_of(real, "_soulsync_access_by_method"), endpoint
        # the same rules, methods included
        real_rules = {(r.rule, r.endpoint, frozenset(r.methods)) for r in shadow.url_map.iter_rules()
                      if r.endpoint != "static"}
        mine = {(r.rule, r.endpoint, frozenset(r.methods)) for r in app.url_map.iter_rules()
                if r.endpoint != "static"}
        assert mine == real_rules, side


def _proxied_app(side):
    app = Flask("proxied")
    side_routes.register(app, side)

    @app.before_request
    def _admin():
        from core.permissions import admin_map
        g.is_admin, g.profile_id, g.can_download = True, 1, True
        g.perms, g.perms_source = admin_map(), "admin"
    return app


def test_a_proxy_on_an_on_side_calls_the_real_view_with_its_hooks(monkeypatch):
    sides.set_check(lambda s: False)
    calls = []
    shadow = side_routes.load("games")
    before = shadow.before_request_funcs.get("games_api", [])
    assert before, "the games gate is a blueprint hook"
    monkeypatch.setitem(shadow.before_request_funcs, "games_api",
                        [lambda: calls.append("gate")] + list(before))
    r = _proxied_app("games").test_client().get("/api/games/issues/counts")
    assert calls == ["gate"]
    assert r.status_code == 200 and "counts" in r.get_json() and "side_off" not in r.get_json()


def test_a_blueprint_hook_that_refuses_refuses_through_the_proxy(monkeypatch):
    from flask import jsonify
    sides.set_check(lambda s: False)
    shadow = side_routes.load("video")
    monkeypatch.setitem(shadow.before_request_funcs, "video_api",
                        [lambda: (jsonify({"error": "no"}), 403)])
    r = _proxied_app("video").test_client().get("/api/video/requests/counts")
    assert r.status_code == 403 and r.get_json() == {"error": "no"}


def test_an_off_side_answers_without_loading(monkeypatch):
    sides.set_check(lambda s: s == "podcasts")
    monkeypatch.setattr(side_routes, "_loaded", {})
    app = _proxied_app("podcasts")
    c = app.test_client()
    r = c.get("/api/podcasts/watchlist")
    assert r.status_code == 404 and r.get_json()["side_off"] == "podcasts"
    assert c.post("/api/podcasts/watchlist/add", json={}).status_code == 409
    assert not side_routes.loaded("podcasts")


def test_setup_run_again_reaches_an_off_side_through_its_proxy(monkeypatch):
    """setup saves and reads each side's settings before it turns the side on"""
    sides.set_check(lambda s: s == "games")
    monkeypatch.setattr(side_routes, "_loaded", {})
    c = _proxied_app("games").test_client()
    saved = side_routes._bypass
    side_routes.set_bypass(lambda: False)
    try:
        assert c.get("/api/games/issues/counts").get_json()["side_off"] == "games"
        side_routes.set_bypass(lambda: True)
        assert "side_off" not in c.get("/api/games/issues/counts").get_json()
        assert side_routes.loaded("games")
    finally:
        side_routes.set_bypass(saved)


def test_turning_a_side_on_loads_it_on_the_next_request(monkeypatch):
    state = {"off": True}
    sides.set_check(lambda s: state["off"] and s == "games")
    monkeypatch.setattr(side_routes, "_loaded", {})
    seen = []
    side_routes.on_load("games", lambda: seen.append("loaded"))
    try:
        c = _proxied_app("games").test_client()
        assert c.get("/api/games/issues/counts").get_json()["side_off"] == "games"
        assert not side_routes.loaded("games") and seen == []
        state["off"] = False
        sides.forget()
        body = c.get("/api/games/issues/counts").get_json()
        assert "side_off" not in body and side_routes.loaded("games") and seen == ["loaded"]
    finally:
        side_routes._on_load["games"].remove(side_routes._on_load["games"][-1])


# the reads an off side still answers have the real route's keys
web_server = pytest.importorskip("web_server")


@pytest.mark.parametrize("side,rule", sorted(side_routes._OFF_READS))
def test_off_reads_have_the_real_shape(side, rule):
    sides.set_check(lambda s: False)
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s["profile_id"] = 1
    real = c.get(rule)
    assert real.status_code == 200, (rule, real.status_code, real.get_data(as_text=True)[:200])
    body, status = side_routes.off_answer(side, rule, "GET")
    real_body = real.get_json()
    assert status == 200
    if isinstance(real_body, dict):
        assert set(body) - {"side_off"} == set(real_body), rule
        for key, value in real_body.items():
            assert type(body[key]) is type(value) or value is None, (rule, key)
    else:
        assert type(body) is type(real_body), rule
