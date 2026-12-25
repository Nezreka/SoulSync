"""Tests for PS5 Remote Play upgrades, Linux bridge build fix, and emu_host CUDA zero-copy."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.games import host_install
from core.games.remote_hosts import RemoteHostManager
from core.games.settings import (
    DEFAULT_REMOTE_PLAY_QUALITY,
    REMOTE_PLAY_QUALITY_KBPS,
    GamesSettings,
    resolve_remote_play_bitrate_kbps,
)
from database.games_database import GamesDatabase

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_manager(tmp_path: Path) -> tuple[GamesDatabase, GamesSettings, RemoteHostManager]:
    db = GamesDatabase(str(tmp_path / "games.db"))
    settings = GamesSettings(db)
    mgr = RemoteHostManager(db, settings)
    return db, settings, mgr


def _insert_paired_ps5(db: GamesDatabase, *, host_type: str = "PS5") -> str:
    host_id = "ps5-test-host"
    creds = {
        "rp_key": "0123456789abcdef0123456789abcdef",
        "regist_key": "a1b2c3d4",
        "psn_account_id": "AAAAAAAAAAA=",
    }
    meta = {"host_type": host_type}
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO game_remote_hosts
               (id, kind, name, host, port, mac_address, paired, credentials_json, metadata_json)
               VALUES (?, 'chiaki', 'PS5 Living Room', '192.168.1.50', 9295, 'aabbccddeeff', 1, ?, ?)""",
            (host_id, json.dumps(creds), json.dumps(meta)),
        )
        conn.commit()
    return host_id


class TestRemotePlayLanQualitySetting:
    def test_resolve_bitrate_lan_modes(self):
        assert resolve_remote_play_bitrate_kbps("auto", client_is_lan=True, prefer_hevc=True) == 30000
        assert resolve_remote_play_bitrate_kbps("auto", client_is_lan=True, prefer_hevc=False) == 15000
        assert resolve_remote_play_bitrate_kbps("standard", client_is_lan=True, prefer_hevc=True) == 15000
        assert resolve_remote_play_bitrate_kbps("high", client_is_lan=True, prefer_hevc=False) == 30000
        assert resolve_remote_play_bitrate_kbps("max", client_is_lan=True, prefer_hevc=False) == 50000
        assert resolve_remote_play_bitrate_kbps("invalid", client_is_lan=True, prefer_hevc=False) == 15000

    def test_resolve_bitrate_wan_never_exceeds_caps(self):
        # Even with High (30 Mbps) or Max (50 Mbps), WAN stays within remote cap.
        assert resolve_remote_play_bitrate_kbps("max", client_is_lan=False, prefer_hevc=True, remote_cap_kbps=8000) == 8000
        assert resolve_remote_play_bitrate_kbps("high", client_is_lan=False, prefer_hevc=True, remote_cap_kbps=None) == 10000
        assert resolve_remote_play_bitrate_kbps("auto", client_is_lan=False, prefer_hevc=True, remote_cap_kbps=6000) == 6000

    def test_auto_never_streams_below_the_resolutions_own_rate(self):
        """a 1440p pc stream was 25 Mbps (55 with high quality) before the
        quality setting: auto keeps that, the named qualities are what they say"""
        assert resolve_remote_play_bitrate_kbps(
            "auto", client_is_lan=True, prefer_hevc=False, base_kbps=25000) == 25000
        assert resolve_remote_play_bitrate_kbps(
            "auto", client_is_lan=True, prefer_hevc=True, base_kbps=55000) == 55000
        assert resolve_remote_play_bitrate_kbps(
            "standard", client_is_lan=True, prefer_hevc=False, base_kbps=25000) == 15000
        assert resolve_remote_play_bitrate_kbps(
            "auto", client_is_lan=False, prefer_hevc=False, base_kbps=25000) == 10000

    def test_stream_base_follows_height_and_high_quality(self, tmp_path: Path):
        _db, settings, mgr = _make_manager(tmp_path)
        assert mgr._stream_base_kbps(1440) == 25000
        assert mgr._stream_base_kbps(2160) == 25000
        assert mgr._stream_base_kbps(1080) == 15000
        assert mgr._stream_base_kbps(480) is None
        settings.update({"high_quality_stream": True})
        assert mgr._stream_base_kbps(1440) == 55000

    def test_settings_persistence_and_play_settings_payload(self, tmp_path: Path):
        _, settings, _ = _make_manager(tmp_path)
        assert settings.remote_play_quality == DEFAULT_REMOTE_PLAY_QUALITY
        assert settings.play_settings()["remote_play_quality"] == "auto"

        for mode in ("standard", "high", "max", "auto"):
            written = settings.update({"remote_play_quality": mode})
            assert "remote_play_quality" in written
            assert settings.remote_play_quality == mode
            assert settings.play_settings()["remote_play_quality"] == mode

        settings.update({"remote_play_quality": "4k_ultra_bogus"})
        assert settings.remote_play_quality == "auto"
        assert REMOTE_PLAY_QUALITY_KBPS == {"standard": 15000, "high": 30000, "max": 50000}

    @pytest.mark.parametrize(
        "quality,prefer_hevc,bridge_hevc,client_is_lan,remote_cap,expected_kbps",
        [
            ("auto", True, True, True, None, 30000),
            ("auto", False, True, True, None, 15000),
            ("auto", True, False, True, None, 15000),
            ("standard", True, True, True, None, 15000),
            ("high", False, False, True, None, 30000),
            ("max", True, True, True, None, 50000),
            ("max", True, True, False, 8000, 8000),
            ("high", True, True, False, None, 10000),
        ],
    )
    def test_start_session_passes_resolved_bitrate_and_caps_1080p60(
        self,
        tmp_path: Path,
        quality: str,
        prefer_hevc: bool,
        bridge_hevc: bool,
        client_is_lan: bool,
        remote_cap: int | None,
        expected_kbps: int,
    ):
        db, settings, mgr = _make_manager(tmp_path)
        settings.update({"remote_play_quality": quality, "stream_resolution": 1440})
        host_id = _insert_paired_ps5(db)

        captured_argv: list[str] = []

        class _FakeProc:
            def __init__(self):
                self.stdin = MagicMock()
                self.stdout = MagicMock()
                self.stdout.readline.return_value = json.dumps({"ready": True, "kind": "chiaki"}) + "\n"
                self.stderr = iter([])

            def poll(self):
                return None

            def terminate(self):
                pass

            def kill(self):
                pass

            def wait(self, timeout=None):
                return 0

        def _fake_popen(argv, **kwargs):
            captured_argv.extend(argv)
            return _FakeProc()

        with (
            patch("core.games.bridge_install.resolve_bridge_binary", return_value=Path("/fake/bridge")),
            patch(
                "core.games.bridge_install.probe_caps",
                return_value={"webrtc": True, "chiaki": True, "moonlight": True, "hevc": bridge_hevc},
            ),
            patch("core.player.hwaccel.remote_cap_kbps", return_value=remote_cap),
            patch("core.games.remote_hosts.subprocess.Popen", side_effect=_fake_popen),
        ):
            sess = mgr.start_session(
                host_id,
                host_profile_id=1,
                height=1440,
                fps=120,
                client_is_lan=client_is_lan,
                prefer_hevc=prefer_hevc,
            )

        try:
            assert sess["height"] == 1080
            assert sess["width"] == 1920
            assert sess["fps"] == 60
            assert sess["bitrate_kbps"] == expected_kbps

            idx_br = captured_argv.index("--bitrate-kbps")
            assert int(captured_argv[idx_br + 1]) == expected_kbps
            idx_h = captured_argv.index("--height")
            assert int(captured_argv[idx_h + 1]) == 1080
            idx_fps = captured_argv.index("--fps")
            assert int(captured_argv[idx_fps + 1]) == 60
        finally:
            mgr.end_session(sess["session_id"])


class TestBridgeSourceAndLinuxBuild:
    def test_linux_bridge_build_includes_expat_and_lf_endings(self):
        script = (REPO_ROOT / "services" / "remote_bridge" / "build-linux.sh").read_bytes()
        assert b"\r\n" not in script, "build-linux.sh must keep LF line endings"
        text = script.decode("utf-8")
        assert "libexpat1-dev" in text
        assert "zlib1g-dev" in text

    def test_remote_bridge_chiaki_event_safety_and_features(self):
        src = (REPO_ROOT / "services" / "remote_bridge" / "src" / "main.cpp").read_text(encoding="utf-8")
        # Rumble, adaptive triggers, touchpad, and motion wired into Chiaki bridge
        assert "CHIAKI_EVENT_RUMBLE" in src
        assert "CHIAKI_EVENT_TRIGGER_EFFECTS" in src
        assert "CHIAKI_EVENT_MOTION_RESET" in src
        assert "chiaki_controller_state_start_touch" in src
        assert "chiaki_controller_state_set_touch_pos" in src
        assert "chiaki_controller_state_stop_touch" in src
        assert "chiaki_ctrl_state_.gyro_x" in src
        assert "chiaki_ctrl_state_.accel_x" in src
        assert "chiaki_ctrl_state_.orient_w" in src

        # Verify on_chiaki_event never calls chiaki_session_* directly outside run_pin_helper lambdas
        m = re.search(r"void on_chiaki_event\(ChiakiEvent \*event\) \{(.*?)\n    \}\n\n    void run_pin_helper", src, re.S)
        assert m is not None
        body = m.group(1)
        body_no_comments = re.sub(r"//.*", "", body)
        body_no_helpers = re.sub(r"run_pin_helper\(\[this\]\(\) \{.*?\}\);", "", body_no_comments, flags=re.S)
        assert "chiaki_session_" not in body_no_helpers

    def test_remote_bridge_analog_triggers_and_ps5_haptics_sink(self):
        src = (REPO_ROOT / "services" / "remote_bridge" / "src" / "main.cpp").read_text(encoding="utf-8")
        core = (REPO_ROOT / "services" / "remote_bridge" / "src" / "bridge_core.hpp").read_text(encoding="utf-8")
        # v2 binary input packet (26 bytes, version 0x02) carries full 0..255 analog L2/R2.
        assert "data[1] == 0x02u && size >= 26" in core
        assert "l2 = data[24];" in core
        assert "r2 = data[25];" in core
        assert "chiaki_ctrl_state_.l2_state = l2;" in src
        assert "chiaki_ctrl_state_.r2_state = r2;" in src

        # Native PS5 DualSense haptics sink registered with non-null header_cb and frame_cb.
        assert "chiaki_session_set_haptics_sink(&chiaki_session_, &hsink);" in src
        assert "hsink.header_cb = &UpstreamSession::chiaki_haptics_header_trampoline;" in src
        assert "hsink.frame_cb = &UpstreamSession::chiaki_haptics_frame_trampoline;" in src

        # Verify on_chiaki_haptics_frame converts PCM to calibrated, frequency-split
        # rumble JSON over 3-packet (~30 ms) RMS windows and never calls chiaki_session_*.
        mh = re.search(
            r"void on_chiaki_haptics_frame\(const uint8_t \*buf, size_t buf_size\) \{(.*?)\n    \}\n\n    void on_chiaki_event",
            src,
            re.S,
        )
        assert mh is not None
        hbody = re.sub(r"//.*", "", mh.group(1))
        assert '"haptics"' in hbody
        assert "haptics_acc_packets_ < 3" in hbody
        assert "haptics_lp_l_" in hbody
        assert "std::pow(norm, 1.45)" in hbody
        assert "std::max<uint64_t>(12ULL" not in hbody
        assert "chiaki_session_" not in hbody


class TestEmuHostCudaZeroCopyPlumbing:
    def test_host_install_fingerprint_includes_cuda_gl_interop(self, tmp_path: Path):
        assert "src/cuda_gl_interop.hpp" in host_install.SOURCE_FILES
        header = REPO_ROOT / "services" / "emu_host" / "src" / "cuda_gl_interop.hpp"
        text = header.read_text(encoding="utf-8")
        # Runtime dynamic loading only — zero compile-time CUDA SDK header dependency.
        assert "#include <cuda.h>" not in text
        assert "nvcuda.dll" in text
        assert "libcuda.so.1" in text
        assert "SOULSYNC_EMU_ZERO_COPY" in text

        # Fingerprint stability and sensitivity to cuda_gl_interop.hpp edits.
        base_fp = host_install.source_fingerprint()
        assert len(base_fp) == 16
        copy_dir = tmp_path / "emu_host"
        for rel in host_install.SOURCE_FILES:
            dst = copy_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((host_install.HOST_DIR / rel).read_bytes())
        assert host_install.source_fingerprint(copy_dir) == base_fp
        (copy_dir / "src/cuda_gl_interop.hpp").write_bytes(b"// mutated\n")
        assert host_install.source_fingerprint(copy_dir) != base_fp

    def test_sessions_telemetry_forwards_zero_copy_fields(self, tmp_path: Path):
        from core.games.sessions import GamesSessionManager

        db = GamesDatabase(str(tmp_path / "games.db"))
        settings = GamesSettings(db)
        mgr = GamesSessionManager(db, settings, MagicMock(), MagicMock())
        fake_host = MagicMock()
        fake_host.is_native = True
        fake_host.send_rpc.return_value = {
            "frames_emulated": 120,
            "frames_encoded": 120,
            "drc_core_fps": 60.0,
            "frame_ms": 3.2,
            "readback_ms": 0.25,
            "scale_ms": 0.0,
            "encode_ms": 2.4,
            "emu_to_send_ms": 2.7,
            "frame_budget_ms": 16.67,
            "frames_skipped": 0,
            "video_codec": "h264",
            "encoder": "h264_nvenc",
            "renderer": "NVIDIA GeForce GTX 1080",
            "stream_width": 1920,
            "stream_height": 1080,
            "is_2d": False,
            "zero_copy_requested": True,
            "zero_copy_active": True,
            "zero_copy_frames": 119,
            "rate": {"target_kbps": 14000, "ceiling_kbps": 14000, "fixed": False},
            "audio_clock": {"gaps": 0, "lag_ms": 0.0, "drops": 0, "expired_packets": 0},
        }
        mgr._hosts["sess-zc"] = fake_host
        out = mgr.host_stats("sess-zc")
        assert out is not None
        assert out["zero_copy_requested"] is True
        assert out["zero_copy_active"] is True
        assert out["zero_copy_frames"] == 119
        assert out["readback_ms"] == 0.25
