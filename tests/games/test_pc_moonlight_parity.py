"""Tests for PC / Steam (Moonlight / Sunshine / Apollo) parity upgrades:
- Wake-on-LAN wait-until-awake polling (_wake_moonlight fast-path + sleep->wake)
- Smart /resume vs /launch detection when a game is already running (+ fallback)
- Native bridge Moonlight rumble, Guide button (SPECIAL_FLAG), quit reasons,
  and mouse/keyboard passthrough wiring.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.games import moonlight_protocol as ML
from core.games.remote_hosts import RemoteHostManager
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_manager(tmp_path: Path) -> tuple[GamesDatabase, GamesSettings, RemoteHostManager]:
    db = GamesDatabase(str(tmp_path / "games.db"))
    settings = GamesSettings(db)
    mgr = RemoteHostManager(db, settings)
    return db, settings, mgr


def _insert_paired_pc(db: GamesDatabase) -> str:
    host_id = "pc-test-host"
    creds = {
        "identity": {"cert_pem": "CERT", "key_pem": "KEY", "uniqueid": "0123456789abcdef"},
        "server_cert_pem": "SERVER_CERT",
        "server_cert_sha256": "a" * 64,
    }
    meta = {"https_port": 47984, "app_version": "7.1.431.0", "gfe_version": "3.23.0.74"}
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO game_remote_hosts
               (id, kind, name, host, port, mac_address, paired, credentials_json, metadata_json)
               VALUES (?, 'moonlight', 'Gaming PC', '192.168.1.99', 47989, 'aa:bb:cc:dd:ee:ff', 1, ?, ?)""",
            (host_id, json.dumps(creds), json.dumps(meta)),
        )
        conn.commit()
    return host_id


class _FakeBridgeProc:
    def __init__(self):
        self.stdin = MagicMock()
        self.stdout = MagicMock()
        self.stdout.readline.return_value = json.dumps({"ready": True, "kind": "moonlight"}) + "\n"
        self.stderr = iter([])

    def poll(self):
        return None

    def terminate(self):
        pass

    def kill(self):
        pass

    def wait(self, timeout=None):
        return 0


class TestMoonlightWakeAndResume:
    def test_wake_moonlight_fast_path_skips_wol_when_already_awake(self, tmp_path: Path):
        db, _, mgr = _make_manager(tmp_path)
        host_id = _insert_paired_pc(db)
        live = {"online": True, "current_game": 0, "app_version": "7.1.431.0"}

        with (
            patch.object(ML, "probe_sunshine_host", return_value=live) as mock_probe,
            patch.object(mgr, "wake_host") as mock_wake,
        ):
            info = mgr._wake_moonlight(host_id, "192.168.1.99", http_port=47989, uniqueid="0123456789abcdef")

        assert info == live
        mock_probe.assert_called_once()
        mock_wake.assert_not_called()

    def test_wake_moonlight_sends_wol_and_polls_until_sunshine_answers(self, tmp_path: Path):
        db, _, mgr = _make_manager(tmp_path)
        host_id = _insert_paired_pc(db)
        mgr.PC_WAKE_WAIT_S = 10.0
        mgr.PC_SETTLE_S = 0.0
        live = {"online": True, "current_game": 0, "app_version": "7.1.431.0"}
        probes = [
            ML.MoonlightError("offline"),
            ML.MoonlightError("booting"),
            live,
        ]

        with (
            patch.object(ML, "probe_sunshine_host", side_effect=probes) as mock_probe,
            patch.object(mgr, "wake_host", return_value={"ok": True}) as mock_wake,
            patch("core.games.remote_hosts.time.sleep") as mock_sleep,
        ):
            info = mgr._wake_moonlight(host_id, "192.168.1.99", http_port=47989, uniqueid="0123456789abcdef")

        assert info == live
        assert mock_probe.call_count == 3
        mock_wake.assert_called_once_with(host_id)
        assert mock_sleep.call_count == 2

    def test_start_session_resumes_running_app_and_falls_back_to_launch_on_error(self, tmp_path: Path):
        db, _, mgr = _make_manager(tmp_path)
        host_id = _insert_paired_pc(db)
        apps = [
            {"id": "100", "title": "Desktop", "hdr_supported": False},
            {"id": "200", "title": "Steam Big Picture", "hdr_supported": True},
        ]
        live = {
            "online": True,
            "current_game": 200,
            "app_version": "7.1.431.0",
            "gfe_version": "3.23.0.74",
            "server_codec_mode_support": 257,
        }
        launched_calls: list[dict] = []

        def fake_launch(*args, **kwargs):
            launched_calls.append({"app_id": args[2], "resume": kwargs.get("resume")})
            return {
                "app_id": args[2],
                "session_url": "rtsp://192.168.1.99:48010",
                "rikey": "00" * 16,
                "rikeyid": 42,
            }

        with (
            patch("core.games.bridge_install.resolve_bridge_binary", return_value=Path("/fake/bridge")),
            patch(
                "core.games.bridge_install.probe_caps",
                return_value={"webrtc": True, "moonlight": True, "chiaki": True, "hevc": True},
            ),
            patch.object(ML, "probe_sunshine_host", return_value=live),
            patch.object(ML, "fetch_applist", return_value=apps),
            patch.object(ML, "launch_app", side_effect=fake_launch),
            patch("core.games.remote_hosts.subprocess.Popen", return_value=_FakeBridgeProc()),
        ):
            # No explicit app_id while app 200 is already running -> selects 200 and resumes it!
            s1 = mgr.start_session(host_id, host_profile_id=1, wake=False)
            assert s1["app_id"] == "200"
            assert s1["app_title"] == "Steam Big Picture"
            assert launched_calls[-1] == {"app_id": "200", "resume": True}
            mgr.end_session(s1["session_id"])

            # Explicit different app_id (100 while 200 is running) -> resume=False
            s2 = mgr.start_session(host_id, host_profile_id=1, app_id="100", app_title="Desktop", wake=False)
            assert s2["app_id"] == "100"
            assert launched_calls[-1] == {"app_id": "100", "resume": False}
            mgr.end_session(s2["session_id"])

        # Fallback: if /resume fails with MoonlightError, retry once with /launch (resume=False).
        fallback_calls: list[bool] = []

        def fake_launch_resume_fails(*args, **kwargs):
            r = bool(kwargs.get("resume"))
            fallback_calls.append(r)
            if r:
                raise ML.MoonlightError("Resume rejected because app exited")
            return {
                "app_id": args[2],
                "session_url": "rtsp://192.168.1.99:48010",
                "rikey": "00" * 16,
                "rikeyid": 43,
            }

        with (
            patch("core.games.bridge_install.resolve_bridge_binary", return_value=Path("/fake/bridge")),
            patch(
                "core.games.bridge_install.probe_caps",
                return_value={"webrtc": True, "moonlight": True, "chiaki": True, "hevc": True},
            ),
            patch.object(ML, "probe_sunshine_host", return_value=live),
            patch.object(ML, "launch_app", side_effect=fake_launch_resume_fails),
            patch("core.games.remote_hosts.subprocess.Popen", return_value=_FakeBridgeProc()),
        ):
            s3 = mgr.start_session(host_id, host_profile_id=1, app_id="200", app_title="Steam Big Picture", wake=False)
            assert fallback_calls == [True, False]
            mgr.end_session(s3["session_id"])


class TestMoonlightBridgeSourceWiring:
    def test_moonlight_bridge_wires_rumble_guide_quit_reasons_and_mouse_keyboard(self):
        src = (REPO_ROOT / "services" / "remote_bridge" / "src" / "main.cpp").read_text(encoding="utf-8")
        # Rumble advertised on arrival + cl.rumble wired with source="moonlight"
        assert "LI_CCAP_ANALOG_TRIGGERS | LI_CCAP_RUMBLE" in src
        assert "cl.rumble =" in src
        assert '{"source", "moonlight"}' in src

        # Guide / Steam overlay button. the touchpad's press is a playstation controller's own, an xbox one's Misc button
        assert "if (buttons & BIT_PS) btn |= SPECIAL_FLAG;" in src
        assert "if (buttons & BIT_TOUCHPAD) btn |= now.kind ? TOUCHPAD_FLAG : MISC_FLAG;" in src

        # Stage failure & connection termination populate quit_reason
        assert "cl.stageFailed =" in src
        assert "LiGetStageName(stage)" in src
        assert "ML_ERROR_NO_VIDEO_TRAFFIC" in src
        assert "ML_ERROR_PROTECTED_CONTENT" in src

        # Mouse & keyboard DataChannel messages wired to moonlight-common-c
        assert "LiSendMouseMoveEvent(dx, dy)" in src
        assert "LiSendMousePositionEvent(x, y, rw, rh)" in src
        assert "LiSendMouseButtonEvent(down ? BUTTON_ACTION_PRESS : BUTTON_ACTION_RELEASE, a)" in src
        assert "LiSendHighResScrollEvent(dy)" in src
        assert "LiSendHighResHScrollEvent(dx)" in src
        assert "0x8000 | (vk & 0xFF)" in src
        assert "LiSendKeyboardEvent2(key_code" in src
