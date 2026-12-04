"""the triage prompt's help link token (core/help/triage.py), through the
real app and its gates. it opens GET /api/help/* and nothing else: every
other route, every other method, raw logs and the token's own routes refuse
it before any view runs. it lasts an hour, one at a time, never with another
credential. and every response says its request id."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import uuid

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-helplink-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 'helplink.db'))
os.environ.setdefault('SOULSYNC_TEST_DB_READY', '1')

web_server = pytest.importorskip('web_server')

from core.help import triage  # noqa: E402

APP = web_server.app
_DUMMY = {"int": "1", "float": "1.5", "path": "x/y", "uuid": str(uuid.uuid4()), "any": "x"}


@pytest.fixture
def token():
    raw, _ = triage.mint()
    yield raw
    triage.revoke()


@pytest.fixture
def client():
    c = APP.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c


@pytest.fixture
def login_mode(monkeypatch):
    """sign-in required and nobody signed in: only the token can get in"""
    real_get = web_server.config_manager.get

    def get(name, default=None):
        if name == 'security.require_login':
            return True
        return real_get(name, default)

    monkeypatch.setattr(web_server.config_manager, 'get', get)


def _url(rule) -> str:
    def fill(m):
        conv = (m.group(1) or "string").split("(")[0]
        return _DUMMY.get(conv, "x")
    return re.sub(r"<(?:([a-z]+(?:\([^)]*\))?):)?[^>]+>", fill, rule.rule)


def _code(resp):
    try:
        return json.loads(resp.data).get("error")
    except (ValueError, AttributeError):
        return None


def _allowed(path, method):
    return triage.path_allowed(method, path)


def test_the_token_reaches_nothing_but_help_gets(client, token):
    """every route the app has, every method it takes, with a live token"""
    reached = set()
    checked = 0
    for rule in APP.url_map.iter_rules():
        path = _url(rule)
        for method in sorted((rule.methods or set()) - {"OPTIONS"}):
            if _allowed(path, method):
                reached.add((method, rule.rule))
                continue
            resp = client.open(f"{path}?help_token={token}", method=method)
            checked += 1
            # a HEAD answer has no body to read the code from
            assert resp.status_code == 403 and (method == "HEAD" or _code(resp) == "help_token_scope"), (
                method, rule.rule, resp.status_code)
    assert checked > 500    # it really did walk the app
    # and the only things it may reach are the help sheet's reads
    assert reached and all(m in ("GET", "HEAD") and r.startswith("/api/help/") for m, r in reached)
    assert not any(r.startswith(("/api/help/triage", "/api/help/client-errors")) for _m, r in reached)
    assert ("GET", "/api/help/problems") in reached and ("GET", "/api/help/bundle") in reached


@pytest.mark.parametrize("path", ["/api/help/../settings", "/api/help//x", "/api/help/./logs",
                                  "/api/helpx/logs", "/api/v1/library/stats", "/", "/static/x.js"])
def test_paths_near_help_are_refused(client, token, path):
    resp = client.get(f"{path}?help_token={token}")
    assert resp.status_code == 403 and _code(resp) == "help_token_scope"


def test_the_token_signs_in_to_help_and_nowhere_else(client, token, login_mode):
    # without it, the login gate
    assert client.get("/api/help/problems").status_code == 401
    ok = client.get(f"/api/help/problems?help_token={token}")
    assert ok.status_code == 200 and "problems" in ok.get_json()
    assert client.get(f"/api/help/events?level=ERROR&help_token={token}").status_code == 200
    assert client.get("/api/help/logs", headers={"X-Help-Token": token}).status_code == 200
    # the same token on a settings read
    assert client.get(f"/api/settings?help_token={token}").status_code == 403


def test_raw_logs_and_writes_are_refused(client, token, login_mode):
    r = client.get(f"/api/help/logs/download?name=app&raw=1&help_token={token}")
    assert r.status_code == 403
    r = client.get(f"/api/help/logs/download-all?raw=true&help_token={token}")
    assert r.status_code == 403
    for method, path in (("POST", "/api/help/problems/0123456789ab/review"),
                         ("DELETE", "/api/help/problems/0123456789ab/review"),
                         ("POST", "/api/help/triage"), ("GET", "/api/help/triage"),
                         ("DELETE", "/api/help/triage"), ("POST", "/api/help/client-errors"),
                         ("POST", "/api/help/bundle")):
        resp = client.open(f"{path}?help_token={token}", method=method)
        assert resp.status_code == 403, (method, path)


def test_an_hour_then_it_stops(client, login_mode):
    raw, _ = triage.mint(now=time.time() - triage.TTL_SECONDS - 1)
    try:
        resp = client.get(f"/api/help/problems?help_token={raw}")
        assert resp.status_code == 401 and _code(resp) == "help_token_expired"
    finally:
        triage.revoke()


def test_one_at_a_time_and_revoke(client, login_mode):
    first, _ = triage.mint()
    second, _ = triage.mint()
    try:
        assert client.get(f"/api/help/problems?help_token={first}").status_code == 401
        assert client.get(f"/api/help/problems?help_token={second}").status_code == 200
        triage.revoke()
        assert client.get(f"/api/help/problems?help_token={second}").status_code == 401
    finally:
        triage.revoke()


@pytest.mark.parametrize("bad", ["", "hl_", "hl_wrong", "sk_" + "a" * 40, "x" * 200])
def test_a_made_up_token_is_refused(client, token, login_mode, bad):
    if not bad:
        assert client.get("/api/help/problems?help_token=").status_code == 401   # the login gate
        return
    assert client.get(f"/api/help/problems?help_token={bad}").status_code == 401


@pytest.mark.parametrize("headers,query", [
    ({"X-API-Key": "sk_whatever"}, ""), ({}, "&api_key=sk_whatever"),
    ({"Authorization": "Bearer something"}, ""), ({"X-Device-Token": "sdt_x"}, ""),
])
def test_never_with_another_credential(client, token, headers, query):
    resp = client.get(f"/api/help/problems?help_token={token}{query}", headers=headers)
    assert resp.status_code == 400 and _code(resp) == "help_token_one_credential"


def test_it_is_never_the_admin_key(token):
    from api import auth
    assert token.startswith(triage.PREFIX) and not token.startswith("sk_")
    with APP.test_request_context(f"/api/v1/library/stats?api_key={token}"):
        assert auth.matched_api_key() is None


def test_the_prompt_carries_links_with_the_token(client, monkeypatch):
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    # signed in as the admin profile: a bare session only counts as the admin
    # while there's one profile, and earlier tests can leave more behind
    with client.session_transaction() as sess:
        sess["profile_id"] = 1
    try:
        resp = client.post("/api/help/triage")
        data = resp.get_json()
        assert "text" in data, (resp.status_code, data)   # what refused it, if anything
        text = data["text"]
        tokens = set(re.findall(r"help_token=(hl_[\w-]+)", text))
        assert len(tokens) == 1
        raw = tokens.pop()
        assert triage.verify(raw)
        assert "/api/help/problems?help_token=" in text and "/api/help/health?" in text
        assert "SoulSync " in text and data["expires_at"].endswith("Z")
        # admin key never in it
        assert "sk_" not in text and "api_key" not in text
        assert client.get("/api/help/triage").get_json()["active"] is True
        assert client.delete("/api/help/triage").status_code == 200
        assert not triage.verify(raw)
    finally:
        triage.revoke()


def test_the_token_is_blanked_in_the_logs():
    from utils.logging_config import redact
    line = "Slow request: GET /api/help/problems?help_token=hl_abcdefghijklmnop -> 200"
    assert "hl_abcdefghijklmnop" not in redact(line)


# ---------------------------------------------------------------- request ids
def test_every_response_says_its_request_id(client):
    a = client.get("/api/help/status")
    b = client.get("/api/help/status")
    assert re.fullmatch(r"[0-9a-f]{12}", a.headers["X-Request-ID"])
    assert a.headers["X-Request-ID"] != b.headers["X-Request-ID"]
    # a proxy's id is kept when it's a sane one, replaced when it isn't
    assert client.get("/api/help/status", headers={"X-Request-ID": "edge-42"}).headers["X-Request-ID"] == "edge-42"
    assert client.get("/api/help/status", headers={"X-Request-ID": "a b<"}).headers["X-Request-ID"] != "a b<"


def test_the_request_id_is_set_while_the_request_runs_and_cleared_after():
    from flask import g

    from utils import log_context
    with APP.test_request_context("/api/help/status", headers={"X-Request-ID": "probe-1"}):
        APP.preprocess_request()
        assert log_context.request_id() == "probe-1" == g.request_id
    # the teardown put it back
    assert log_context.request_id() is None
