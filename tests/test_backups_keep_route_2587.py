"""#2587: Settings > System > Backups sets one number of backups kept, for
manual and scheduled backups alike. admin only, 1 to 50."""

from __future__ import annotations

import pytest
from flask import Flask

import core.profile_context as profile_context
from api import database_admin
from core import db_integrity as dbi


class _Cfg:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture()
def setup(monkeypatch):
    cfg = _Cfg()
    import core.settings
    monkeypatch.setattr(core.settings, "config_manager", cfg)
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(database_admin.bp)
    return app.test_client(), cfg


def test_it_reads_and_sets_the_number_kept(setup):
    client, cfg = setup
    assert client.get("/api/database/backups/keep").get_json()["keep"] == 5
    r = client.post("/api/database/backups/keep", json={"keep": 3}).get_json()
    assert r["success"] and r["keep"] == 3
    assert cfg.values[dbi.BACKUPS_KEEP_KEY] == 3 and dbi.backups_to_keep(cfg) == 3


@pytest.mark.parametrize("bad", [0, 51, "x", None])
def test_out_of_range_is_refused_and_nothing_changes(setup, bad):
    client, cfg = setup
    r = client.post("/api/database/backups/keep", json={"keep": bad})
    assert r.status_code == 400 and dbi.BACKUPS_KEEP_KEY not in cfg.values


def test_only_an_admin_may(setup, monkeypatch):
    client, _ = setup
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: False)
    assert client.post("/api/database/backups/keep", json={"keep": 3}).status_code == 403
