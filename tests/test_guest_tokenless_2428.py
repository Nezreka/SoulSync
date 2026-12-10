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


def _tokenless(monkeypatch, profiles, setup_done=True):
    db = web_server.get_database()
    monkeypatch.setattr(db, "get_all_profiles", lambda: [dict(p) for p in profiles])
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    monkeypatch.setattr(web_server, "_setup_finished", lambda: setup_done)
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


# ── #2578: setup on a fresh install ──────────────────────────────────────────

def test_the_guest_does_not_count_until_setup_is_finished():
    assert counted_profiles([ADMIN, GUEST_ON], setup_done=False) == 1
    assert counted_profiles([ADMIN, GUEST_ON], setup_done=True) == 2
    # a real second profile still counts during setup
    assert counted_profiles([ADMIN, MEMBER, GUEST_ON], setup_done=False) == 2


def test_setup_saves_on_a_fresh_install_with_the_guest_on(monkeypatch):
    """the reporter's fresh docker install: the guest is on from first boot,
    and setup's first save came back 401 profile_required"""
    assert _tokenless(monkeypatch, [ADMIN, GUEST_ON], setup_done=False).status_code != 401


def test_after_setup_the_guest_on_still_means_a_pick(monkeypatch):
    r = _tokenless(monkeypatch, [ADMIN, GUEST_ON], setup_done=True)
    assert r.status_code == 401 and r.get_json().get("profile_required")


def test_setup_finished_reads_the_flag_or_an_old_install(monkeypatch):
    vals = {}
    monkeypatch.setattr(web_server.config_manager, "get", lambda k, d=None: vals.get(k, d))
    assert web_server._setup_finished() is False
    vals["download_source.mode"] = "hybrid"          # an install from before the wizard
    assert web_server._setup_finished() is True
    vals["setup.in_progress"] = True                 # the wizard running again
    assert web_server._setup_finished() is False
    vals["setup.completed"] = True
    assert web_server._setup_finished() is True
