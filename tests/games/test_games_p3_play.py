"""P3 tests: BIOS hash checklist, zero-bundled Cores manager, version-tagged saves &
Instant Resume fallback, DRC, Run-Ahead multi-slot rule, multi-disc .m3u launch,
and concurrency limits.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games.bios import BiosNotReadyError, check_system_bios, stage_verified_bios
from core.games.cores import CoreNotInstalledError, GamesCoreManager
from core.games.emu_host import compute_drc_audio_ratio
from core.games.saves import CORE_MISMATCH_TOAST
from core.games.service import GamesLibrary
from core.games.sessions import ConcurrencyLimitError
from tests.games.conftest import CORE_MAGIC, rom_bytes_for


class _FakeCoreHttp:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.urls: list[str] = []

    def get(self, url: str, timeout: int = 60):
        self.urls.append(url)
        return SimpleNamespace(content=self.payload, raise_for_status=lambda: None)


def _zip_core(filename: str, content: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(filename, CORE_MAGIC + content)
    return buf.getvalue()


def test_bios_checklist_unreachable_missing_wrong_and_verified(tmp_path: Path) -> None:
    # Cartridge systems need no BIOS.
    assert check_system_bios("snes", None)["status"] == "not_required"
    assert check_system_bios("snes", None)["ready"] is True

    # Unconfigured / unreachable BIOS folder reports folder_unreachable (never claims each file missing).
    unreach = check_system_bios("psx", tmp_path / "does-not-exist")
    assert unreach["status"] == "folder_unreachable"
    assert unreach["ready"] is False

    # Configured folder with missing file -> missing.
    bios_root = tmp_path / "BIOS"
    (bios_root / "PSX").mkdir(parents=True)
    missing = check_system_bios("psx", bios_root)
    assert missing["status"] == "missing"
    assert missing["ready"] is False

    # Wrong bytes at expected filename -> present_but_wrong, staging refuses!
    (bios_root / "PSX" / "scph5501.bin").write_bytes(b"wrong bios bytes")
    wrong = check_system_bios("psx", bios_root)
    assert wrong["status"] == "present_but_wrong"
    assert wrong["ready"] is False
    with pytest.raises(BiosNotReadyError):
        stage_verified_bios("psx", bios_root, tmp_path / "stage")


def test_bios_smart_detection_root_alt_names_rom_signature_zip_and_upload(
    tmp_path: Path, library: GamesLibrary
) -> None:
    from core.games.bios import organize_bios_folder, upload_user_bios_files

    bios_root = tmp_path / "BIOS"
    bios_root.mkdir()
    library.settings.update({"bios_folder": str(bios_root)})

    # Authentic 512 KiB PS1 BIOS dropped in root with arbitrary filename
    ps1_bytes = b"Sony Computer Entertainment Inc." + b"\x00" * (512 * 1024 - 32)
    (bios_root / "SCPH-1001_USA.BIN").write_bytes(ps1_bytes)

    # Authentic 4 MiB PS2 BIOS dropped inside a .zip archive in root
    ps2_bytes = b"\x00" * 1024 + b"RESET\x00" + b"\x00" * 64 + b"ROMDIR\x00"
    ps2_bytes = ps2_bytes + b"\x00" * (4 * 1024 * 1024 - len(ps2_bytes))
    ps2_zip_buf = io.BytesIO()
    with zipfile.ZipFile(ps2_zip_buf, "w") as zf:
        zf.writestr("Sony PlayStation 2 BIOS (USA) (v01.60).bin", ps2_bytes)
    (bios_root / "ps2_bios_pack.zip").write_bytes(ps2_zip_buf.getvalue())

    # Unrecognized extra file is surfaced in diagnostics
    (bios_root / "readme.txt").write_bytes(b"not a bios")

    checklist = library.bios_checklist()
    by_sys = {s["system"]: s for s in checklist["systems"]}
    assert by_sys["psx"]["status"] == "verified"
    assert by_sys["psx"]["ready"] is True
    assert by_sys["ps2"]["status"] == "verified"
    assert by_sys["ps2"]["ready"] is True
    assert checklist["needs_organize"] is True
    assert any(u["filename"] == "readme.txt" for u in checklist["unrecognized_files"])

    # Organize moves loose verified files (no leftover duplicate in root) and extracts from zips
    org = organize_bios_folder(library.settings)
    assert org["count"] == 2
    assert (bios_root / "PSX" / "scph5501.bin").is_file()
    assert not (bios_root / "SCPH-1001_USA.BIN").exists()
    assert (bios_root / "PS2" / "scph39001.bin").is_file()

    # Staging copies the verified PS2 BIOS cleanly under canonical name
    staged = stage_verified_bios("ps2", bios_root, tmp_path / "stage_ps2")
    assert len(staged) == 1
    assert staged[0].name == "scph39001.bin"
    # where the PS2 core reads it: <system>/pcsx2/bios, not the folder's top
    assert staged[0] == tmp_path / "stage_ps2" / "pcsx2" / "bios" / "scph39001.bin"

    # Upload endpoint helper verifies valid dumps and rejects bad ones with MD5
    up_res = upload_user_bios_files(
        library.settings,
        [("my_ps2.bin", ps2_bytes), ("garbage.bin", b"not real bios")],
    )
    assert len(up_res["accepted"]) == 1
    assert up_res["accepted"][0]["system"] == "ps2"
    assert len(up_res["rejected"]) == 1
    assert up_res["rejected"][0]["md5"] is not None


def test_cores_manager_zero_bundled_one_click_install_and_arch_floor(
    tmp_path: Path, library: GamesLibrary
) -> None:
    http = _FakeCoreHttp(_zip_core("bsnes_libretro.so", b"FAKE-ELF-CORE-V1"))
    mgr = GamesCoreManager(library.db, library.settings, cores_dir=tmp_path / "cores", http=http)

    # Zero cores bundled by default — all report missing.
    listed = mgr.list_cores()
    assert all(c["status"] == "missing" for c in listed)

    # Launching without installing raises CoreNotInstalledError pointing to Settings.
    alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")
    with pytest.raises(CoreNotInstalledError, match="Settings"):
        mgr.resolve_core_for_game(alpha["id"], "snes")

    # One-click install downloads from buildbot and records SHA256 version_hash.
    installed = mgr.install_core("bsnes")
    assert installed["status"] == "installed"
    assert installed["version_hash"] is not None
    assert len(http.urls) == 1

    # LRPS2 enforces x86-64 architecture floor.
    with pytest.raises(ValueError, match="x86_64"):
        mgr.install_core("lrps2", machine="aarch64")


def test_session_launch_instant_resume_core_update_mismatch_and_concurrency_cap(
    tmp_path: Path, library: GamesLibrary
) -> None:
    lib_dir = tmp_path / "library"
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "alpha.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    (src_dir / "beta.sfc").write_bytes(rom_bytes_for("Beta Saga (Europe) (Rev 1)"))
    library.settings.update({
        "library_folder": str(lib_dir),
        "cores_folder": str(tmp_path / "cores"),
        "saves_folder": str(tmp_path / "saves"),
        "max_concurrent_sessions": 1,
        "turn_url": "turn:coturn.local:3478",
        "turn_username": "player",
        "turn_credential": "super-secret-turn",
    })
    library.import_folder(src_dir, lib_dir, "snes")

    http_v1 = _FakeCoreHttp(_zip_core("bsnes_libretro.so", b"BSNES-CORE-VERSION-1"))
    library._http = http_v1
    library._cores = None
    library.cores.install_core("bsnes")

    # TURN credential is write-only in play_settings() (never leaked).
    play_cfg = library.settings.play_settings()
    assert play_cfg["turn_credential_configured"] is True
    assert "super-secret-turn" not in str(play_cfg)

    games = {g["name"]: g for g in library.db.list_games()}
    alpha = games["Alpha Quest (USA)"]
    beta = games["Beta Saga (Europe) (Rev 1)"]

    # Start session -> pinned H.264 2s IDR 0 B-frames + DRC + Tier 1 Run-Ahead active!
    started = library.sessions.start_session(alpha["id"], host_profile_id=1, client_kind="desktop")
    sess1 = started["session"]
    assert sess1["state"] == "playing"
    assert sess1["run_ahead_active"] == 2
    assert started["encode"]["video_codec"] == "h264"
    assert started["encode"]["idr_interval_seconds"] == 2
    assert started["encode"]["b_frames"] == 0
    assert started["encode"]["hls_aac_transcode_active"] is False

    # DRC audio skew stays within ±0.5% for GBA 59.7275 Hz and SNES 60.0988 Hz.
    assert 0.995 <= compute_drc_audio_ratio(59.7275) <= 1.005
    assert 0.995 <= compute_drc_audio_ratio(60.0988) <= 1.005

    # Concurrency cap = 1 blocks a second simultaneous session.
    with pytest.raises(ConcurrencyLimitError):
        library.sessions.start_session(beta["id"], host_profile_id=1)

    # Write durable SRAM + park session (creates Instant Resume snapshot, frees concurrency slot).
    library.sessions.get_host(sess1["id"]).save_file.write_bytes(b"DURABLE-SRAM-DATA")
    parked = library.sessions.pause_or_park(sess1["id"], park=True)
    assert parked["state"] == "parked"

    # Continue Playing with SAME core version -> Instant Resume loads state!
    resumed = library.sessions.start_session(alpha["id"], host_profile_id=1, instant_resume=True)
    assert resumed["resumed_from"] == "instant_resume"
    assert resumed["toast"] is None
    library.sessions.end_session(resumed["session"]["id"])

    # Now user updates bsnes core to V2 -> core_version_hash changes!
    library.cores._http = _FakeCoreHttp(_zip_core("bsnes_libretro.so", b"BSNES-CORE-VERSION-2"))
    library.cores.install_core("bsnes")

    # Launching after core update skips foreign state cleanly and boots from SRAM with toast!
    after_update = library.sessions.start_session(alpha["id"], host_profile_id=1, instant_resume=True)
    assert after_update["resumed_from"] == "sram_after_core_update"
    assert after_update["toast"] == CORE_MISMATCH_TOAST
    assert library.saves.read_sram(1, alpha["id"]) == b"DURABLE-SRAM-DATA"
    parked2 = library.sessions.pause_or_park(after_update["session"]["id"], park=True)
    assert parked2["state"] == "parked"

    # a core that refuses the state (the N64 core before its first frame,
    # on an older host) starts from the in-game save and says so: the
    # session used to report "instant_resume" over a fresh boot
    import core.games.emu_host as emu_host_mod

    refused = pytest.MonkeyPatch()
    refused.setattr(emu_host_mod.EmuHostHandle, "load_state_bytes", lambda self, payload: False)
    try:
        cold = library.sessions.start_session(alpha["id"], host_profile_id=1, instant_resume=True)
    finally:
        refused.undo()
    assert cold["resumed_from"] == "sram"
    assert cold["toast"] and "started fresh" in cold["toast"]
    library.sessions.end_session(cold["session"]["id"])


def test_webrtc_signaling_and_hls_segment_serving(
    tmp_path: Path, library: GamesLibrary, monkeypatch
) -> None:
    from flask import Flask
    import api.games as games_api_mod

    src_dir = tmp_path / "src"
    lib_dir = tmp_path / "lib"
    src_dir.mkdir()
    (src_dir / "alpha.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    library.settings.update({
        "library_folder": str(lib_dir),
        "cores_folder": str(tmp_path / "cores"),
        "saves_folder": str(tmp_path / "saves"),
        "igdb_client_id": "id",
        "igdb_client_secret": "sec",
        "screenscraper_user": "usr",
        "screenscraper_password": "pwd",
    })
    library.import_folder(src_dir, lib_dir, "snes")
    library._http = _FakeCoreHttp(_zip_core("bsnes_libretro.so", b"BSNES-V1"))
    library._cores = None
    library.cores.install_core("bsnes")

    alpha = {g["name"]: g for g in library.db.list_games()}["Alpha Quest (USA)"]
    started = library.sessions.start_session(alpha["id"], host_profile_id=1, client_kind="desktop")
    sid = started["session"]["id"]

    # Attach a real temporary HLS directory with init.mp4 + seg_00000.m4s + index.m3u8
    hls_dir = tmp_path / "hls_live"
    hls_dir.mkdir()
    (hls_dir / "init.mp4").write_bytes(b"FTYP-INIT-MP4")
    (hls_dir / "seg_00000.m4s").write_bytes(b"MOOF-MDAT-SEG0")
    (hls_dir / "secret.txt").write_bytes(b"DO-NOT-SERVE")
    (hls_dir / "index.m3u8").write_text(
        '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:2.0,\nseg_00000.m4s\n',
        encoding="utf-8",
    )
    host = library.sessions.get_host(sid)
    assert host is not None
    host.hls_dir = hls_dir
    manifest = hls_dir / "index.m3u8"
    live = manifest.read_text()
    manifest.unlink()
    assert host.hls_playlist_m3u8(timeout=0) is None
    manifest.write_text(live + "#EXT-X-ENDLIST\n")
    assert host.hls_playlist_m3u8(timeout=0) is None
    manifest.write_text(live.replace("seg_00000", "seg_00001"))
    assert host.hls_playlist_m3u8(timeout=0) is None
    manifest.write_text(live.replace("#EXTM3U", "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0"))
    assert "#EXT-X-MEDIA-SEQUENCE:0" in host.hls_playlist_m3u8(timeout=0)

    app = Flask(__name__)
    app.secret_key = "test"
    monkeypatch.setattr(games_api_mod, "_games_library", library)
    monkeypatch.setattr("core.permissions.is_auth_required", lambda: False, raising=False)
    app.register_blueprint(games_api_mod.create_games_blueprint(), url_prefix="/api/games")
    client = app.test_client()

    cfg = client.get(f"/api/games/sessions/{sid}/webrtc/ice-config")
    assert cfg.status_code == 200
    assert cfg.get_json()["webrtc"]["data_channel"]["ordered"] is False
    # a session on the simulator says why, so the page never guesses
    assert cfg.get_json()["native_host"] is False
    assert cfg.get_json()["reason"] in ("no_host", "no_core", "needs_3d", "host_failed")
    assert cfg.get_json()["unavailable_reason"]

    bad_offer = client.post(f"/api/games/sessions/{sid}/webrtc/offer", json={})
    assert bad_offer.status_code == 400

    sim_offer = client.post(
        f"/api/games/sessions/{sid}/webrtc/offer",
        json={"sdp": "v=0\r\n", "type": "offer"},
    )
    assert sim_offer.status_code == 503
    assert sim_offer.get_json()["simulated"] is True

    # the Android app's sound in a stream of its own: the ask reaches the host
    seen = {}
    real = host.negotiate_webrtc_offer

    def spy(sdp, sdp_type="offer", ice_servers=None, audio_sync=True, native_sync=False, port_range=None):
        seen["native_sync"] = native_sync
        seen["audio_sync"] = audio_sync
        return real(sdp, sdp_type, ice_servers=ice_servers, audio_sync=audio_sync, native_sync=native_sync,
                    port_range=port_range)

    monkeypatch.setattr(host, "negotiate_webrtc_offer", spy)
    client.post(f"/api/games/sessions/{sid}/webrtc/offer", json={"sdp": "v=0\r\n", "audio_sync": False})
    assert seen["audio_sync"] is False
    client.post(f"/api/games/sessions/{sid}/webrtc/offer", json={"sdp": "v=0\r\n"})
    assert seen == {"audio_sync": True, "native_sync": False}
    client.post(f"/api/games/sessions/{sid}/webrtc/offer", json={"sdp": "v=0\r\n", "native_sync": True})
    assert seen == {"audio_sync": True, "native_sync": True}

    ice = client.post(
        f"/api/games/sessions/{sid}/webrtc/ice",
        json={"candidate": "candidate:1 1 UDP 1 127.0.0.1 9 typ host", "sdpMid": "0"},
    )
    assert ice.status_code == 200

    m3u8 = client.get(f"/api/games/sessions/{sid}/hls/index.m3u8")
    assert m3u8.status_code == 200
    body = m3u8.data.decode("utf-8")
    assert f'/api/games/sessions/{sid}/hls/init.mp4' in body
    assert f'/api/games/sessions/{sid}/hls/seg_00000.m4s' in body

    init_resp = client.get(f"/api/games/sessions/{sid}/hls/init.mp4")
    assert init_resp.status_code == 200 and init_resp.data == b"FTYP-INIT-MP4"

    seg_resp = client.get(f"/api/games/sessions/{sid}/hls/seg_00000.m4s")
    assert seg_resp.status_code == 200 and seg_resp.data == b"MOOF-MDAT-SEG0"

    # Non-media extension & path traversal refused
    assert client.get(f"/api/games/sessions/{sid}/hls/secret.txt").status_code == 404
    assert client.get(f"/api/games/sessions/{sid}/hls/..%2Fsecret.txt").status_code == 404

    library.sessions.end_session(sid)
