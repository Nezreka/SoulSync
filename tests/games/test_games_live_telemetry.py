"""the play screen's HUD shows the game host's own numbers beside the
browser's, and the log has them every few seconds, so "it runs slow" says
whether the server or the stream is behind."""

from __future__ import annotations

import time

from core.games.service import GamesLibrary


class _Host:
    is_native = True

    def __init__(self):
        self.frames = 0

    def send_rpc(self, cmd, **_):
        assert cmd == "stats"
        self.frames += 30
        return {"ok": True, "frames_emulated": self.frames, "frames_encoded": self.frames - 2,
                "drc_core_fps": 59.94, "frame_ms": 6.1, "readback_ms": 2.9, "encode_ms": 4.4,
                "frame_budget_ms": 16.68, "frames_skipped": 0, "encoder": "h264_nvenc",
                "renderer": "NVIDIA GeForce GTX 1080/PCIe/SSE2 / OpenGL 3.3.0", "paused": False,
                "waiting_for_viewer": False, "webrtc_connected": True,
                "keyframes_sent": 2, "keyframe_kb": 21.6, "intra_refresh": True,
                "rate": {"target_kbps": 6000, "ceiling_kbps": 8000},
                "audio_clock": {"gaps": 3, "drops": 0, "lag_ms": 4.0}}


def _lib(tmp_path):
    return GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")


def test_the_hosts_numbers_ride_on_the_telemetry(tmp_path, monkeypatch):
    lib = _lib(tmp_path)
    sessions = lib.sessions
    host = _Host()
    monkeypatch.setattr(sessions, "get_host", lambda sid: host)
    monkeypatch.setattr(sessions, "get_session", lambda sid: {"telemetry": {}})
    monkeypatch.setattr(sessions.db, "connect", lambda: _NullConn())
    first = sessions.update_telemetry("s1", {"rtt_ms": 3, "fps": 59.1})
    # the first sample has no rate yet; the second one has it
    assert first["host"]["emu_fps"] is None and first["host"]["encoder"] == "h264_nvenc"
    time.sleep(0.5)
    second = sessions.update_telemetry("s1", {"rtt_ms": 3, "fps": 59.1})
    assert second["host"]["emu_fps"] > 0 and second["host"]["sent_fps"] > 0
    assert second["host"]["target_fps"] == 59.94 and second["host"]["frame_ms"] == 6.1
    assert second["rtt_ms"] == 3
    # the stream's answers ride along: the bitrate under loss, keyframes, sound gaps
    assert second["host"]["bitrate_kbps"] == 6000 and second["host"]["bitrate_ceiling_kbps"] == 8000
    assert second["host"]["keyframes_sent"] == 2 and second["host"]["intra_refresh"] is True
    assert second["host"]["audio_gaps"] == 3


def test_an_older_host_without_the_stream_numbers_still_reports(tmp_path, monkeypatch):
    lib = _lib(tmp_path)
    sessions = lib.sessions
    host = _Host()
    old = host.send_rpc
    host.send_rpc = lambda cmd, **k: {key: v for key, v in old(cmd, **k).items()
                                       if key not in ("rate", "audio_clock", "keyframes_sent")}
    monkeypatch.setattr(sessions, "get_host", lambda sid: host)
    stats = sessions.host_stats("s1")
    assert stats["encoder"] == "h264_nvenc"
    assert stats["bitrate_kbps"] is None and stats["audio_gaps"] is None


def test_a_session_off_the_host_has_no_host_numbers(tmp_path, monkeypatch):
    lib = _lib(tmp_path)
    monkeypatch.setattr(lib.sessions, "get_host", lambda sid: None)
    assert lib.sessions.host_stats("nope") is None


class _NullConn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        return self

    def commit(self):
        pass
