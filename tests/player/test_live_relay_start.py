"""#2664 #2666 #2668: the relay writes where the app may write, the tune
waits for the first playlist, and a failure is a json answer."""

from __future__ import annotations

import os

from core.player.live import relay


class _Proc:
    def __init__(self, code=None):
        self.code = code
        self.terminated = False

    def poll(self):
        return self.code

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


CH = {"id": "c1", "source_id": "m3u", "display_name": "BBC America", "stream_url": "http://x/1"}


def test_the_cache_is_beside_the_player_database_not_the_working_dir(monkeypatch, tmp_path):
    import database.player_database as pdb
    monkeypatch.setattr(pdb, "default_path", lambda: str(tmp_path / "data" / "player.db"))
    root = relay.default_cache_root()
    assert os.path.isabs(root)
    assert root == os.path.join(str(tmp_path / "data"), "player-cache", "live")


def test_ready_once_the_playlist_is_there(tmp_path):
    def spawn(ch, work_dir):
        open(os.path.join(work_dir, "stream.m3u8"), "w").close()
        return _Proc()
    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=spawn)
    sup.join(CH, "v")
    assert sup.wait_ready("c1", timeout=1)["ready"] is True


def test_a_relay_that_ends_first_is_a_failure_and_frees_the_tuner(tmp_path):
    proc = _Proc(code=1)
    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=lambda ch, d: proc)
    sup.join(CH, "v")
    state = sup.wait_ready("c1", timeout=1, poll=0.01)
    assert state["failed"] is True and state["ready"] is False
    assert sup.active_sessions() == []


def test_still_starting_at_the_timeout(tmp_path):
    sup = relay.LiveRelaySupervisor(cache_root=str(tmp_path), spawner=lambda ch, d: _Proc())
    sup.join(CH, "v")
    state = sup.wait_ready("c1", timeout=0.05, poll=0.01)
    assert state == {"ready": False, "failed": False, "message": "Still starting."}


def test_a_tune_that_cannot_write_answers_json(monkeypatch):
    from flask import Flask

    import api.live as live_api

    class Sup:
        def join(self, ch, viewer):
            raise PermissionError(13, "Permission denied", "cache")

    monkeypatch.setattr(live_api.store, "get_channel", lambda db, cid: dict(CH, enabled=1))
    monkeypatch.setattr(live_api, "_db", lambda: None)
    monkeypatch.setattr(live_api, "_group_rule", lambda: None)  # no group rule: every channel (#2696)
    monkeypatch.setattr(live_api.relay, "get_supervisor", lambda: Sup())
    app = Flask(__name__)
    app.register_blueprint(live_api.create_live_blueprint())

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id = 1
        g.is_admin = True

    body = app.test_client().post(f"/api/live/tune/{CH['id']}")
    assert body.status_code == 500
    data = body.get_json()
    assert data["error"] == "relay_failed"
    assert "<" not in data["message"]
