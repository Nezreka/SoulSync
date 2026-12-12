"""#2538: a signed-in session outlasts the browser closing.

the session cookie used to go out with no Expires, so it was a browser-session
cookie. security.session_days (30 by default) makes a signed-in session a
permanent cookie that slides with each visit; 0 keeps the old behaviour."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask, session

from core.security import session_lifetime as SL
from core.security.auth_settings import check_auth_settings


def _app(settings):
    app = Flask(__name__)
    app.secret_key = "test"
    app.config["SESSION_COOKIE_NAME"] = "soulsync_session"
    SL.apply(app, lambda key, default=None: settings.get(key, default))

    @app.route("/login")
    def login():
        session["profile_id"] = 7
        return "ok"

    @app.route("/page")
    def page():
        return "page"

    @app.route("/logout")
    def logout():
        session.clear()
        return "bye"

    return app


def _set_cookie(resp):
    return [h for h in resp.headers.getlist("Set-Cookie") if h.startswith("soulsync_session=")]


def _expires(header):
    for part in header.split(";"):
        part = part.strip()
        if part.lower().startswith("expires="):
            return datetime.strptime(part[8:], "%a, %d %b %Y %H:%M:%S GMT").replace(tzinfo=timezone.utc)
    return None


# -- the setting --

@pytest.mark.parametrize("raw, want", [
    (None, 30), ("junk", 30), (True, 30), (-5, 0), (0, 0), (7, 7), ("14", 14), (9999, 365),
])
def test_session_days_is_held_to_its_range(raw, want):
    get = (lambda k, d=None: d) if raw is None else (lambda k, d=None: raw)
    assert SL.session_days(get) == want


def test_session_days_survives_a_broken_config():
    def boom(*_a):
        raise RuntimeError("db gone")
    assert SL.session_days(boom) == SL.DEFAULT_DAYS
    assert SL.session_days(None) == SL.DEFAULT_DAYS


@pytest.mark.parametrize("raw", [-1, 366, "30", 1.5, True, None])
def test_a_save_refuses_junk(raw):
    assert check_auth_settings({"session_days": raw})


@pytest.mark.parametrize("raw", [0, 1, 30, 365])
def test_a_save_takes_a_whole_number_of_days(raw):
    assert check_auth_settings({"session_days": raw}) is None


# -- the cookie --

def test_sign_in_sets_a_cookie_that_lasts_the_setting():
    client = _app({}).test_client()
    resp = client.get("/login")
    [header] = _set_cookie(resp)
    exp = _expires(header)
    assert exp is not None, header
    want = datetime.now(timezone.utc) + timedelta(days=30)
    assert abs((exp - want).total_seconds()) < 120


def test_the_lifetime_slides_with_each_visit():
    client = _app({"security.session_days": 7}).test_client()
    client.get("/login")
    resp = client.get("/page")
    [header] = _set_cookie(resp)
    want = datetime.now(timezone.utc) + timedelta(days=7)
    assert abs((_expires(header) - want).total_seconds()) < 120


def test_zero_keeps_the_browser_session_cookie():
    client = _app({"security.session_days": 0}).test_client()
    [header] = _set_cookie(client.get("/login"))
    assert _expires(header) is None
    assert "max-age" not in header.lower()


def test_turning_it_to_zero_takes_effect_without_a_restart():
    settings = {}
    client = _app(settings).test_client()
    assert _expires(_set_cookie(client.get("/login"))[0]) is not None
    settings["security.session_days"] = 0
    [header] = _set_cookie(client.get("/page"))
    assert _expires(header) is None


def test_an_anonymous_visitor_gets_no_cookie():
    client = _app({}).test_client()
    assert _set_cookie(client.get("/page")) == []


def test_signing_out_still_ends_it():
    client = _app({}).test_client()
    client.get("/login")
    [header] = _set_cookie(client.get("/logout"))
    # the cookie is deleted: emptied with an expiry in the past
    exp = _expires(header)
    assert exp is not None and exp < datetime.now(timezone.utc)


# -- the real app: a password sign-in --

def test_a_real_sign_in_outlasts_the_browser(monkeypatch):
    # conftest points the app at a throwaway database
    web_server = pytest.importorskip("web_server")
    assert isinstance(web_server.app.session_interface, SL._LifetimeSessionInterface)
    db = web_server.get_database()
    name = "Stay" + uuid.uuid4().hex[:8]
    pid = db.create_profile(name=name)
    db.set_profile_password(pid, "secretpw")
    real_get = web_server.config_manager.get
    days = {"v": 30}
    monkeypatch.setattr(web_server.config_manager, "get",
                        lambda k, d=None: True if k == "security.require_login"
                        else days["v"] if k == SL.SETTING else real_get(k, d))
    web_server._login_limiter.reset()
    client = web_server.app.test_client()

    r = client.post("/api/auth/login", json={"username": name, "password": "secretpw"})
    assert r.status_code == 200, r.get_data(as_text=True)
    [header] = _set_cookie(r)
    want = datetime.now(timezone.utc) + timedelta(days=30)
    assert abs((_expires(header) - want).total_seconds()) < 120

    # 0: back to a browser-session cookie on the next sign-in
    client.post("/api/auth/logout")
    days["v"] = 0
    r = client.post("/api/auth/login", json={"username": name, "password": "secretpw"})
    assert r.status_code == 200
    [header] = _set_cookie(r)
    assert _expires(header) is None
