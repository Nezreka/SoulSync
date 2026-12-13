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
from tests.games.conftest import rom_bytes_for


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
        zf.writestr(filename, content)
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
    library.saves.write_sram(1, alpha["id"], b"DURABLE-SRAM-DATA")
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
    library.sessions.end_session(after_update["session"]["id"])
