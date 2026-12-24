"""Who may stop or change a game session, and who a request plays as.

Any signed-in profile could end or park anyone's game, and a profile_id in
the body let one profile start a game as another (on their saves). Now a
request is its signed-in profile (an admin may act for someone), a session is
ended or parked by its host or an admin, and its in-game controls also allow
whoever is driving it.
"""

from __future__ import annotations

import json

from flask import g

from tests.games.test_games_profiles_and_onboarding import _make_games_app


def _session(lib, game_id: int, sid: str, host: int, driver: int | None = None) -> None:
    assert lib.sessions  # this server's own: one from before it started is over
    with lib.db.connect() as conn:
        conn.execute(
            "INSERT INTO game_sessions (id, game_id, system_code, core_id, core_version_hash, "
            "host_profile_id, host_client_kind, state, handoff_state, handoff_epoch, driver_profile_id, "
            "active_disc_index, disc_count, run_ahead_active, cpu_cost_pct, gpu_encode_pct, "
            "bitrate_kbps, slots_json, viewers_json, telemetry_json) "
            "VALUES (?, ?, 'snes', 'bsnes', 'v1', ?, 'desktop', 'playing', 'HOST_DRIVING', 1, ?, "
            "0, 1, 0, 10, 8, 18000, '{}', '[]', '{}')",
            (sid, game_id, host, driver if driver is not None else host),
        )
        conn.commit()


def _app(tmp_path, monkeypatch):
    app, lib, games = _make_games_app(tmp_path, monkeypatch)
    who = {"profile": 7, "admin": False}

    @app.before_request
    def _profile():
        g.profile_id = who["profile"]
        g.is_admin = who["admin"]

    return app.test_client(), lib, games, who


def test_someone_elses_session_cannot_be_ended_or_parked(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    kirby = games["Kirby Super Star (USA)"]
    _session(lib, kirby, "s-host7", host=7)
    who["profile"] = 8
    for action in ("end", "park", "pause"):
        res = client.post(f"/api/games/sessions/s-host7/{action}", json={})
        assert res.status_code == 403, action
        assert res.get_json()["code"] == "not_your_session"
    assert lib.sessions.get_session("s-host7")["state"] == "playing"
    # its host can
    who["profile"] = 7
    assert client.post("/api/games/sessions/s-host7/end", json={}).status_code == 200
    assert lib.sessions.get_session("s-host7")["state"] == "ended"


def test_a_player_who_left_early_says_so(tmp_path, monkeypatch):
    client, lib, games, _who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-slow", host=7)
    lib.sessions._joined.add("s-slow")
    park = lambda body: client.post("/api/games/sessions/s-slow/park", json=body).get_json()["session"]["state"]  # noqa: E731
    assert park({"left_early": True}) == "playing"
    assert park({}) == "parked"


def test_an_admin_can_end_anyones_session(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-kid", host=9)
    who["profile"], who["admin"] = 1, True
    assert client.post("/api/games/sessions/s-kid/end", json={}).status_code == 200


def test_the_driver_may_pause_but_not_end(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    _session(lib, games["Kirby Super Star (USA)"], "s-handoff", host=7, driver=8)
    who["profile"] = 8
    assert client.post("/api/games/sessions/s-handoff/pause", json={}).status_code != 403
    assert client.post("/api/games/sessions/s-handoff/end", json={}).status_code == 403


def test_a_body_profile_id_is_ignored_unless_admin(tmp_path, monkeypatch):
    from api.games.sessions import _profile_id

    app, _lib, _games = _make_games_app(tmp_path, monkeypatch)
    with app.test_request_context("/"):
        g.profile_id, g.is_admin = 7, False
        assert _profile_id({"profile_id": 1}) == 7
        g.is_admin = True
        assert _profile_id({"profile_id": 3}) == 3
        assert _profile_id({"profile_id": "x"}) == 7


def test_the_cap_answer_lists_whats_running(tmp_path, monkeypatch):
    client, lib, games, who = _app(tmp_path, monkeypatch)
    lib.settings.update({"max_concurrent_sessions": 1})
    _session(lib, games["Kirby Super Star (USA)"], "s-mine", host=7)
    # a host for it, so it isn't taken for a ghost
    from core.games.emu_host import EmuHostHandle

    lib.sessions._hosts["s-mine"] = EmuHostHandle(
        session_id="s-mine", system_code="snes", core_id="bsnes", core_path="", rom_launch_path=""
    )
    res = client.post("/api/games/sessions/start", json={"game_id": games["Mortal Kombat II (USA)"]})
    assert res.status_code == 429
    body = res.get_json()
    assert body["code"] == "concurrency_limit"
    assert [(s["id"], s["mine"], s["can_control"]) for s in body["sessions"]] == [("s-mine", True, True)]
    assert json.dumps(body)  # all plain data
