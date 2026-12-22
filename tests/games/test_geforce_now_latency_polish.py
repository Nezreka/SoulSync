"""Tests for Phase 4 GeForce NOW latency polish:
- Content-aware bitrate ceilings (2D retro vs 3D native vs 3D enhanced vs wired LAN max)
- Session manager content-aware launch bitrate + extended per-frame telemetry forwarding
- Custom keyboard/gamepad controller profile persistence via GET/POST /api/games/controllers
"""

from __future__ import annotations

from core.games.settings import (
    ENHANCED_3D_BITRATE_KBPS,
    HIGH_STREAM_KBPS,
    NATIVE_3D_BITRATE_KBPS,
    RETRO_2D_BITRATE_KBPS,
    RETRO_2D_HIGH_KBPS,
)
from tests.games.test_games_session_control import _app


def test_content_aware_stream_bitrate_ceilings(tmp_path, monkeypatch):
    _, lib, _, _ = _app(tmp_path, monkeypatch)
    s = lib.settings

    for res in (720, 1080, 1440):
        s.update({"stream_resolution": res, "high_quality_stream": False, "enhanced_graphics": False})
        assert s.stream_bitrate_for("nes") == RETRO_2D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("snes") == RETRO_2D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("gba") == RETRO_2D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("nds") == RETRO_2D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("ps2") == NATIVE_3D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("gc") == NATIVE_3D_BITRATE_KBPS[res]

        s.update({"enhanced_graphics": True})
        assert s.stream_bitrate_for("snes") == RETRO_2D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("ps2") == ENHANCED_3D_BITRATE_KBPS[res]
        assert s.stream_bitrate_for("dreamcast") == ENHANCED_3D_BITRATE_KBPS[res]

        # Wired LAN max quality raises 3D to 16/35/55 Mbps while keeping 2D retro compact.
        s.update({"high_quality_stream": True})
        assert s.stream_bitrate_for("snes") == RETRO_2D_HIGH_KBPS[res]
        assert s.stream_bitrate_for("ps2") == HIGH_STREAM_KBPS[res]
        assert s.stream_bitrate_for("xbox360") == HIGH_STREAM_KBPS[res]


def test_session_manager_uses_content_aware_bitrate_and_forwards_pipeline_stats(tmp_path, monkeypatch):
    _, lib, games, _ = _app(tmp_path, monkeypatch)
    game_id = next(iter(games.values()))
    lib.settings.update({"stream_resolution": 1080, "high_quality_stream": False, "enhanced_graphics": True})
    from core.games.cores import get_core_spec

    fake_core = tmp_path / "bsnes_libretro.dll"
    fake_core.write_bytes(b"stub-core")
    monkeypatch.setattr(
        lib.cores,
        "resolve_core_for_game",
        lambda gid, sc: {
            "spec": get_core_spec("bsnes"),
            "installed_path": str(fake_core),
            "version_hash": "deadbeef",
            "serialization_verified": True,
            "override": None,
        },
    )

    fake_rom = tmp_path / "kirby.sfc"
    fake_rom.write_bytes(b"fake-rom")
    monkeypatch.setattr(lib.sessions, "_resolve_launch_target", lambda gid, sc: (str(fake_rom), 1))

    captured: list[dict] = []
    import core.games.sessions as SESS

    orig_spawn = SESS.spawn_emu_host

    def spy_spawn(**kwargs):
        captured.append(dict(kwargs))
        return orig_spawn(**kwargs)

    monkeypatch.setattr(SESS, "spawn_emu_host", spy_spawn)

    started = lib.sessions.start_session(game_id=game_id, host_profile_id=1)
    sid = started["session"]["id"]
    # Fixture game in _app is SNES (2D retro) -> 10 Mbps at 1080p, not 15 Mbps.
    assert captured[-1]["bitrate_kbps"] == RETRO_2D_BITRATE_KBPS[1080]
    assert started["session"]["bitrate_kbps"] == RETRO_2D_BITRATE_KBPS[1080]
    assert started["session"]["is_2d"] is True

    # Verify pixel_scale flag on webrtc/offer forwards only when client declares it
    # (web player sends pixel_scale=True; Android TV/Roku omit it to keep full 4x scale).
    rpc_calls: list[dict] = []
    host = lib.sessions._hosts[sid]
    monkeypatch.setattr(type(host), "is_native", property(lambda self: True))
    monkeypatch.setattr(
        host,
        "send_rpc",
        lambda cmd, **kw: rpc_calls.append({"cmd": cmd, **kw}) or {"ok": True, "sdp": "v=0\r\n", "type": "answer"},
    )
    lib.sessions.negotiate_webrtc_offer(sid, sdp="v=0\r\n", pixel_scale=True)
    assert rpc_calls[-1].get("pixel_scale") is True
    lib.sessions.negotiate_webrtc_offer(sid, sdp="v=0\r\n", pixel_scale=False)
    assert "pixel_scale" not in rpc_calls[-1]

    # Verify host_stats() propagates the new per-frame timing, codec, and 2D/resolution fields.
    monkeypatch.setattr(
        host,
        "send_rpc",
        lambda cmd, **kw: {
            "ok": True,
            "frames_emulated": 60,
            "frames_encoded": 60,
            "drc_core_fps": 60.0988,
            "frame_ms": 2.1,
            "readback_ms": 0.4,
            "scale_ms": 0.35,
            "encode_ms": 1.8,
            "emu_to_send_ms": 2.6,
            "frame_budget_ms": 16.64,
            "frames_skipped": 0,
            "video_codec": "hevc",
            "encoder": "hevc_nvenc",
            "renderer": "software",
            "stream_width": 768,
            "stream_height": 672,
            "is_2d": True,
            "paused": False,
            "waiting_for_viewer": False,
            "webrtc_connected": True,
        },
    )
    hs = lib.sessions.host_stats(sid)
    assert hs is not None
    assert hs["scale_ms"] == 0.35
    assert hs["emu_to_send_ms"] == 2.6
    assert hs["video_codec"] == "hevc"
    assert hs["stream_width"] == 768
    assert hs["stream_height"] == 672
    assert hs["is_2d"] is True

    lib.sessions.end_session(sid)


def test_controller_profile_custom_keyboard_mapping_roundtrip(tmp_path, monkeypatch):
    client, _, _, _ = _app(tmp_path, monkeypatch)

    saved = client.post(
        "/api/games/controllers",
        json={
            "name": "snes custom",
            "system_code": "snes",
            "mapping": {"keys": {"KeyJ": 0, "KeyK": 8}, "gamepad": {"0": 8}},
            "rumble_enabled": True,
        },
    )
    assert saved.status_code == 200
    prof = saved.get_json()["profile"]
    assert prof["system_code"] == "snes"
    assert prof["mapping"]["keys"] == {"KeyJ": 0, "KeyK": 8}

    listed = client.get("/api/games/controllers")
    assert listed.status_code == 200
    profiles = listed.get_json()["profiles"]
    assert any(p["system_code"] == "snes" and p["mapping"]["keys"]["KeyJ"] == 0 for p in profiles)
