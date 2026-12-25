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


def test_a_brand_new_install_is_not_set_up_yet(monkeypatch, tmp_path):
    """with the real settings of an install that has no config.json: they came
    with a download source, which read as a finished setup, so nobody who
    installed it with python was ever shown the guide"""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "music_library.db"))
    monkeypatch.setenv("SOULSYNC_CONFIG_PATH", str(tmp_path / "config.json"))
    from core.settings import ConfigManager
    cfg = ConfigManager(str(tmp_path / "config.json"))
    monkeypatch.setattr(web_server, "config_manager", cfg)
    assert web_server._setup_finished() is False
    cfg.set("setup.completed", True)
    assert web_server._setup_finished() is True


# ── #2598: the wizard's later saves ──────────────────────────────────────────

class _Config:
    """config_manager on a dict: what the settings save writes, readable"""

    def __init__(self, vals):
        self.vals = vals

    def get(self, key, default=None):
        return self.vals.get(key, default)

    def set(self, key, value):
        self.vals[key] = value

    def batch(self):
        import contextlib
        return contextlib.nullcontext()

    def __getattr__(self, name):  # anything else the save touches: a no-op
        return lambda *a, **k: None


def test_the_wizards_first_save_keeps_setup_open_for_the_rest(monkeypatch):
    """#2598: the ready step's first save wrote the download source, which
    read as a finished setup, so the guest counted again and the saves after
    it (quality preset, profile, libraries, complete) got 401
    profile_required. the save says setup is under way, and the next tokenless
    save still goes through"""
    vals = {}
    monkeypatch.setattr(web_server, "config_manager", _Config(vals))
    db = web_server.get_database()
    monkeypatch.setattr(db, "get_all_profiles", lambda: [dict(p) for p in (ADMIN, GUEST_ON)])
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    r = c.post("/api/settings", json={"download_source": {"mode": "hybrid"},
                                      "setup": {"in_progress": True}})
    assert r.status_code != 401, r.get_data(as_text=True)[:200]
    assert vals.get("download_source.mode") == "hybrid"
    assert vals.get("setup.in_progress") is True
    assert web_server._setup_finished() is False
    assert c.get("/api/automations").status_code != 401


def test_a_finished_setup_isnt_reopened_by_a_settings_save(monkeypatch):
    vals = {"setup.completed": True}
    monkeypatch.setattr(web_server, "config_manager", _Config(vals))
    c = web_server.app.test_client()
    monkeypatch.setattr(web_server, "_require_login_enabled", lambda: False)
    db = web_server.get_database()
    monkeypatch.setattr(db, "get_all_profiles", lambda: [dict(ADMIN)])
    c.post("/api/settings", json={"setup": {"in_progress": True}})
    # setup run again on a finished install marks its saves for an hour
    # (#2783), but the install stays finished: the guest still counts
    assert vals.get("setup.rerun_at")
    assert web_server._setup_finished() is True
