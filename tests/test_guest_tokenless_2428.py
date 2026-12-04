"""a single-user install's tokenless calls keep working with the built-in
guest switched off: 3.7.1 made the guest on first boot, the profile count
became 2, and every call without a session or token got 401 (#2428)."""

from __future__ import annotations

import pytest

from core.security.session_profile import counted_profiles

web_server = pytest.importorskip("web_server")

ADMIN = {"id": 1, "is_admin": True, "disabled": False, "is_guest": False}
GUEST_OFF = {"id": 2, "is_admin": False, "disabled": True, "is_guest": True}
GUEST_ON = dict(GUEST_OFF, disabled=False)
MEMBER = {"id": 3, "is_admin": False, "disabled": False, "is_guest": False}


def test_a_switched_off_guest_is_not_counted():
    assert counted_profiles([ADMIN, GUEST_OFF]) == 1
    assert counted_profiles([ADMIN, GUEST_ON]) == 2      # on: the picker shows
    assert counted_profiles([ADMIN, MEMBER, GUEST_OFF]) == 2
    assert counted_profiles([]) == 0


def _tokenless(monkeypatch, profiles):
    db = web_server.get_database()
    monkeypatch.setattr(db, "get_all_profiles", lambda: [dict(p) for p in profiles])
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c.get("/api/automations")


def test_tokenless_calls_work_with_only_a_switched_off_guest(monkeypatch):
    assert _tokenless(monkeypatch, [ADMIN, GUEST_OFF]).status_code != 401


def test_a_real_second_profile_still_needs_a_pick(monkeypatch):
    r = _tokenless(monkeypatch, [ADMIN, MEMBER, GUEST_OFF])
    assert r.status_code == 401 and r.get_json().get("profile_required")
    r = _tokenless(monkeypatch, [ADMIN, GUEST_ON])
    assert r.status_code == 401
