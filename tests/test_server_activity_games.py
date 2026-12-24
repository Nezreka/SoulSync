"""game streams in server activity: a live game shows like a video stream
(who, device, game and system, box art, state, how long, the host's live
numbers), and Stop runs the player's own Exit (end_session: the state is
saved and the host stopped through its own stop, so the memory card is
written), admin only, and the game drops off once it ends."""

from __future__ import annotations

import hashlib
import inspect
import re
import time

import pytest
from flask import Flask, g

import core.server_activity as sa
from core.games.sessions import GamesSessionManager
from core.server_activity import games as gm
from core.server_activity import live
from core.server_activity import soulsync as ss
from tests.games.test_games_profiles_and_onboarding import _make_games_app
from tests.games.test_games_session_control import _session
from tests.sa_helpers import sa_env  # noqa: F401 - fixture

KIRBY = "Kirby Super Star (USA)"


class _Host:
    """a game host as the session manager sees it: its stats rpc, its save,
    its stop. records every call in order."""

    is_native = True
    native_proc = None
    unavailable_reason = None
    has_stopped = False

    def __init__(self, *, waiting=False, paused=False):
        self.calls: list[str] = []
        self.frames = 0
        self.waiting = waiting
        self.paused = paused

    def send_rpc(self, cmd, **_):
        self.calls.append(cmd)
        if cmd != "stats":
            return {"ok": True}
        self.frames += 30
        return {"ok": True, "frames_emulated": self.frames, "frames_encoded": self.frames - 1,
                "drc_core_fps": 60.0988, "frame_ms": 6.1, "frame_budget_ms": 16.64, "frames_skipped": 0,
                "encoder": "h264_nvenc", "renderer": "NVIDIA GeForce RTX 3080/PCIe/SSE2 / OpenGL 4.6",
                "paused": self.paused, "waiting_for_viewer": self.waiting, "webrtc_connected": not self.waiting,
                "rate": {"target_kbps": 9000, "ceiling_kbps": 12000, "fixed": False}}

    def capture_state_bytes(self):
        self.calls.append("capture_state")
        return b"KIRBY-STATE"

    def save_sram(self):
        self.calls.append("save_sram")
        return {"ok": True}

    def pause(self):
        self.calls.append("pause")
        self.paused = True

    def stop(self):
        # EmuHostHandle.stop sends the host its stop rpc (it writes the
        # memory card / sram), then ends the process
        self.send_rpc("stop")
        self.calls.append("host_stopped")

    def encode_config(self):
        return {"native_host": True}


@pytest.fixture
def games(sa_env, tmp_path, monkeypatch):  # noqa: F811 - the fixture above
    _app, lib, ids = _make_games_app(tmp_path, monkeypatch)
    sa_env.games_lib = lib
    monkeypatch.setattr(ss, "_profiles", lambda: {7: {"name": "Boulder", "avatar_url": "/api/profiles/7/avatar"}})

    def start(sid="s-kirby", host=None, **row):
        _session(lib, ids[KIRBY], sid, host=7)
        if row:
            with lib.db.connect() as conn:
                for k, v in row.items():
                    conn.execute(f"UPDATE game_sessions SET {k} = ? WHERE id = ?", (v, sid))  # noqa: S608
                conn.commit()
        h = host or _Host()
        with lib.sessions._lock:
            lib.sessions._hosts[sid] = h
        return h

    return lib, ids, start


def _game(out):
    found = [s for s in out["sessions"] if s["kind"] == "game"]
    return found[0] if len(found) == 1 else found


# ── it shows ────────────────────────────────────────────────────────────────

def test_a_live_game_shows_like_a_video_stream(games):
    lib, ids, start = games
    lib.db.record_art(ids[KIRBY], "boxart", "igdb", None, "/cache/" + "a" * 64 + ".jpg")
    start(host_client_kind="android_tv", disc_count=2)
    live.poll()
    time.sleep(0.3)
    out = live.poll()   # the second sample has the frame rates
    s = _game(out)
    assert s["server"] == "soulsync" and s["session_key"] == "game:s-kirby" and s["id"] == "game:s-kirby"
    assert s["title"] == KIRBY and s["subtitle"] == "SNES"
    assert s["user"] == "Boulder" and s["user_id"] == "7" and s["user_avatar"] == "/api/profiles/7/avatar"
    assert s["player"]["device"] == "Android TV" and s["player"]["product"] == "SoulSync Games"
    assert s["thumb"] == "/api/games/art/" + "a" * 64
    assert s["state"] == "playing" and s["activity"] == "gaming"
    assert s["started_at"] and s["started_at"] > 1_700_000_000
    game = s["game"]
    assert game["system"] == "SNES" and game["system_name"] == "Super Nintendo"
    assert game["disc"] == "Disc 1 of 2"
    st = game["stats"]
    assert st["emu_fps"] > 0 and st["sent_fps"] > 0 and st["target_fps"] == 60.1
    assert st["encoder"] == "NVENC" and st["gpu"] == "NVIDIA GeForce RTX 3080"
    assert s["bandwidth_kbps"] == 9000 and st["bitrate_kbps"] == 9000
    assert game["line"].startswith(f"{st['emu_fps']:g} of 60.1 fps · sending ")
    assert game["line"].endswith("· NVENC · NVIDIA GeForce RTX 3080")
    assert s["link"] == {"kind": "game", "id": ids[KIRBY], "system": "snes", "source": "library"}
    assert s["controls"] == {"stop": True, "message": False, "stop_note": None}
    # it counts in the pulse beside video and music
    assert out["summary"]["streams"] == 1 and out["summary"]["gaming"] == 1
    assert out["summary"]["total_bandwidth_kbps"] == 9000
    assert out["ok"] is True


def test_paused_and_waiting_for_the_viewer(games):
    _lib, _ids, start = games
    start("s-paused", state="paused")
    start("s-waiting", host=_Host(waiting=True))
    by_id = {s["id"]: s for s in live.poll()["sessions"] if s["kind"] == "game"}
    assert by_id["game:s-paused"]["state"] == "paused"
    assert by_id["game:s-waiting"]["state"] == "waiting"
    out = live.poll()
    assert out["summary"]["paused"] == 1 and out["summary"]["waiting"] == 1


def test_a_host_the_core_paused_reads_paused():
    sess = {"id": "x", "state": "playing", "game_name": "Zelda", "system_code": "n64", "game_id": 3}
    assert gm.normalize(sess, host={"paused": True})["state"] == "paused"
    assert gm.normalize(sess, host=None)["state"] == "playing"
    assert gm.normalize(sess, host=None)["game"]["line"] is None


def test_games_stay_out_of_the_play_log(games):
    _lib, _ids, start = games
    start()
    live.poll()
    live.writer.flush()
    from core.server_activity import store
    assert store.query("SELECT COUNT(*) AS n FROM server_plays")[0]["n"] == 0


def test_no_game_host_means_no_games_query(games, monkeypatch):
    lib, _ids, _start = games
    monkeypatch.setattr(lib.sessions, "list_sessions",
                        lambda **k: (_ for _ in ()).throw(AssertionError("asked the games db")))
    assert gm.sessions() == [] and gm.is_active() is False
    assert [s for s in live.poll()["sessions"] if s["kind"] == "game"] == []


def test_the_sampler_wakes_for_a_game_alone(games):
    _lib, _ids, start = games
    assert live.sampler_tick(False, None) is None
    start()
    assert live.sampler_tick(False, None)["summary"]["gaming"] == 1


def test_the_host_is_asked_once_while_the_player_polls(games):
    lib, _ids, start = games
    host = start()
    lib.sessions.host_stats("s-kirby")          # the play screen's 1 s telemetry
    time.sleep(0.3)
    lib.sessions.host_stats("s-kirby")          # now with its frame rates
    live.poll()
    assert host.calls.count("stats") == 2


# ── stop is the player's own exit ───────────────────────────────────────────

class _Cfg:
    def get(self, name, default=None):
        if name == "api_keys":
            return [{"key_hash": hashlib.sha256(b"sk_admin").hexdigest(), "label": "ext"}]
        return default


@pytest.fixture
def client(games, monkeypatch):
    from api import server_activity as routes

    monkeypatch.setattr("core.settings.config_manager", _Cfg(), raising=False)
    app = Flask(__name__)
    app.soulsync = {"config_manager": _Cfg()}
    who = {"admin": True}

    @app.before_request
    def _profile():
        g.profile_id, g.is_admin = (1, True) if who["admin"] else (7, False)

    app.register_blueprint(routes.create_blueprint())
    return app.test_client(), who


def test_stop_saves_then_ends_the_way_exit_does(games, client, monkeypatch):
    lib, _ids, start = games
    c, _who = client
    host = start()
    ended = []
    real = GamesSessionManager.end_session
    monkeypatch.setattr(GamesSessionManager, "end_session",
                        lambda self, sid, **kw: ended.append(sid) or real(self, sid, **kw))
    r = c.post("/api/server-activity/stop", json={"session_key": "game:s-kirby", "message": "bedtime"})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert ended == ["s-kirby"]
    # the state is captured before the host is told to stop, never killed first
    assert host.calls.index("capture_state") < host.calls.index("stop") < host.calls.index("host_stopped")
    # the player picks up here next time: Instant Resume holds the host's state
    resume = lib.saves.latest_instant_resume(7, _ids[KIRBY], current_core_id="bsnes",
                                             current_core_version_hash="v1")
    assert resume["loaded"] is True and resume["payload"] == b"KIRBY-STATE"
    sess = lib.sessions.get_session("s-kirby")
    assert sess["state"] == "ended"          # what the player's poll turns into "Session ended."
    assert lib.sessions.get_host("s-kirby") is None


def test_the_stopped_game_drops_off(games, client):
    _lib, _ids, start = games
    c, _who = client
    start()
    assert _game(live.get_activity(max_age=0, stale_ok=0))
    assert c.post("/api/server-activity/stop", json={"session_key": "game:s-kirby"}).status_code == 200
    out = live.get_activity(max_age=0, stale_ok=0)
    assert [s for s in out["sessions"] if s["kind"] == "game"] == []
    # stopping it again says it's gone, and doesn't end anything twice
    again = c.post("/api/server-activity/stop", json={"session_key": "game:s-kirby"})
    assert again.status_code == 400 and "no longer active" in again.get_json()["error"]


def test_a_member_cannot_stop_a_game(games, client):
    lib, _ids, start = games
    c, who = client
    host = start()
    who["admin"] = False
    r = c.post("/api/server-activity/stop", json={"session_key": "game:s-kirby"})
    assert r.status_code == 403
    assert lib.sessions.get_session("s-kirby")["state"] == "playing"
    assert "stop" not in host.calls and "capture_state" not in host.calls


def test_a_game_takes_no_message(games):
    _lib, _ids, start = games
    start()
    res = sa.message_session("game:s-kirby", "hi")
    assert res["ok"] is False and "game" in res["error"].lower()


def test_odd_keys_end_nothing(games):
    lib, _ids, start = games
    start()
    for key in ("game:", "game:nope", "game:../s-kirby"):
        assert live.stop_session(key)["ok"] is False
    assert lib.sessions.get_session("s-kirby")["state"] == "playing"


def test_stop_has_no_kill_path_of_its_own():
    """the guard on the wiring: gm.stop reaches the game only through
    end_session (the /end route's call), never the host directly"""
    src = inspect.getsource(gm.stop)
    body = src.split('"""', 2)[2]
    assert re.search(r"^\s+m\.end_session\(sid\)\s*$", body, re.M)
    for banned in ("get_host", "_hosts", ".kill(", ".terminate(", "host.stop", "pause_or_park", "send_rpc"):
        assert banned not in body, banned
    route = inspect.getsource(live.stop_session)
    assert re.search(r"^\s+res = gm\.stop\(key\)\s*$", route, re.M)
