"""P4 & P5 tests: Handoff FSM + all 5 mandatory invariants, Co-op IGDB gating & Run-Ahead
multi-slot disable, Spectating + lazy Opus->AAC HLS, Permissions, LRPS2 spike, and
P5 Client Capability Matrix (including Roku watch+manage-only exclusion).
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from flask import Flask

import api.games as gamesapi
from core.games.clients import ClientCapabilityError
from core.games.lrps2_spike import run_lrps2_spike
from core.games.service import GamesLibrary
from core.games.sessions import (
    HANDOFF_GUEST_DRIVING,
    HANDOFF_HELP_OPEN,
    HANDOFF_HOST_DRIVING,
    HANDOFF_PARKED,
    HANDOFF_PREFLIGHT_LOCKED,
    SessionPermissionError,
)
from tests.games.conftest import CORE_MAGIC, rom_bytes_for


class _FakeHttp:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def get(self, url: str, timeout: int = 60):
        return SimpleNamespace(content=self.payload, raise_for_status=lambda: None)


def _zip_core(name: str, data: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(name, CORE_MAGIC + data)
    return buf.getvalue()


def _boot_ready_library(tmp_path: Path, library: GamesLibrary) -> tuple[GamesLibrary, dict]:
    lib_dir = tmp_path / "library"
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "alpha.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    library.settings.update({
        "igdb_client_id": "id",
        "igdb_client_secret": "sec",
        "screenscraper_user": "u",
        "screenscraper_password": "p",
        "library_folder": str(lib_dir),
        "cores_folder": str(tmp_path / "cores"),
        "saves_folder": str(tmp_path / "saves"),
    })
    library.import_folder(src_dir, lib_dir, "snes")
    library._http = _FakeHttp(_zip_core("bsnes_libretro.so", b"BSNES-CORE"))
    library._cores = None
    library.cores.install_core("bsnes")
    alpha = next(g for g in library.db.list_games() if g["name"] == "Alpha Quest (USA)")
    return library, alpha


def test_p4_gate_full_handoff_flow_all_five_invariants_and_idle_park(
    tmp_path: Path, library: GamesLibrary
) -> None:
    """P4 Gate: request -> preflight -> drive -> reclaim/idle return -> insurance restore."""
    lib, alpha = _boot_ready_library(tmp_path, library)
    started = lib.sessions.start_session(alpha["id"], host_profile_id=1)
    sid = started["session"]["id"]
    host = lib.sessions.get_host(sid)
    assert host is not None

    # 1. HOST_DRIVING -> HELP_OPEN
    s1 = lib.sessions.open_help(sid, requester_profile_id=1)
    assert s1["handoff_state"] == HANDOFF_HELP_OPEN
    assert s1["driver_profile_id"] == 1

    # 2. HELP_OPEN -> PREFLIGHT_LOCKED (first acceptor profile 2 wins; profile 3 rejected)
    s2 = lib.sessions.begin_preflight(sid, guest_profile_id=2)
    assert s2["handoff_state"] == HANDOFF_PREFLIGHT_LOCKED
    with pytest.raises(ValueError, match="not open"):
        lib.sessions.begin_preflight(sid, guest_profile_id=3)

    # High-latency guest (>120ms) gets rejected as watch-only!
    too_slow = lib.sessions.complete_preflight(
        sid, guest_profile_id=2, controller_confirmed=True, rtt_ms=180.0
    )
    assert too_slow["accepted"] is False
    assert too_slow["latency"]["grade"] == "watch_only"
    assert too_slow["session"]["handoff_state"] == HANDOFF_HOST_DRIVING

    # Retry with good latency + Press A confirmed -> GUEST_DRIVING!
    lib.sessions.open_help(sid, requester_profile_id=1)
    lib.sessions.begin_preflight(sid, guest_profile_id=2)
    ok = lib.sessions.complete_preflight(
        sid, guest_profile_id=2, controller_confirmed=True, rtt_ms=18.0
    )
    assert ok["accepted"] is True
    assert ok["session"]["handoff_state"] == HANDOFF_GUEST_DRIVING
    assert ok["session"]["driver_profile_id"] == 2
    assert ok["session"]["handoff_epoch"] == 2
    # Invariant #1: zero-input transition frame injected!
    assert host.zero_frames_injected == 1
    # Invariant #4 + #5: RAM-buffered insurance checkpoint saved!
    assert len(ok["session"]["insurance_checkpoints"]) == 1

    # Invariant #3: stale epoch (epoch=1) packet from previous driver is DROPPED!
    stale = lib.sessions.process_input_packet(
        sid, profile_id=2, slot=1, buttons_mask=0x01, seq=1, epoch=1
    )
    assert stale["accepted"] is False
    assert stale["reason"] == "stale_epoch"
    assert host.dropped_stale_epoch == 1

    # Current epoch (epoch=2) packet from guest is ACCEPTED!
    live_in = lib.sessions.process_input_packet(
        sid, profile_id=2, slot=1, buttons_mask=0x01, seq=1, epoch=2
    )
    assert live_in["accepted"] is True

    # Invariant #2: Host reclaim threshold — resting thumb (30% stick, or 60% < 120ms) does NOT reclaim.
    resting = lib.sessions.process_input_packet(
        sid, profile_id=1, slot=1, buttons_mask=0, axes=(10000, 0, 0, 0), axis_held_ms=500, epoch=2
    )
    assert resting["reclaimed"] is False
    brief = lib.sessions.process_input_packet(
        sid, profile_id=1, slot=1, buttons_mask=0, axes=(25000, 0, 0, 0), axis_held_ms=50, epoch=2
    )
    assert brief["reclaimed"] is False

    # Idle warning at 45s, auto-return to host at 60s!
    warn = lib.sessions.check_guest_idle(sid, idle_seconds=45.0, host_present=True)
    assert warn["action"] == "warning"
    assert "15 s" in warn["message"]
    ret = lib.sessions.check_guest_idle(sid, idle_seconds=60.0, host_present=True)
    assert ret["action"] == "returned_to_host"
    assert ret["session"]["handoff_state"] == HANDOFF_HOST_DRIVING
    assert ret["session"]["handoff_epoch"] == 3
    assert host.zero_frames_injected == 2

    # Second handoff -> host reclaims instantly with a digital button press!
    lib.sessions.open_help(sid, requester_profile_id=1)
    lib.sessions.begin_preflight(sid, guest_profile_id=3)
    lib.sessions.complete_preflight(sid, guest_profile_id=3, controller_confirmed=True, rtt_ms=15.0)
    reclaim = lib.sessions.process_input_packet(
        sid, profile_id=1, slot=1, buttons_mask=0x04, epoch=4
    )
    assert reclaim["reclaimed"] is True
    assert reclaim["session"]["handoff_state"] == HANDOFF_HOST_DRIVING
    # Ring buffer kept BOTH insurance checkpoints (up to 3)!
    assert len(reclaim["session"]["insurance_checkpoints"]) == 2

    # Host restores insurance checkpoint #1 (pre-first-handoff)!
    restored = lib.sessions.restore_insurance(sid, host_profile_id=1, index=1)
    assert restored["loaded"] is True

    # Guest idle when host is GONE parks the session cleanly!
    lib.sessions.open_help(sid, requester_profile_id=1)
    lib.sessions.begin_preflight(sid, guest_profile_id=2)
    lib.sessions.complete_preflight(sid, guest_profile_id=2, controller_confirmed=True, rtt_ms=15.0)
    parked = lib.sessions.check_guest_idle(sid, idle_seconds=65.0, host_present=False)
    assert parked["action"] == "parked"
    assert parked["session"]["handoff_state"] == HANDOFF_PARKED
    assert parked["session"]["state"] == "parked"


def test_p4_coop_igdb_gating_run_ahead_disable_and_lazy_hls_watcher_transcode(
    tmp_path: Path, library: GamesLibrary
) -> None:
    lib, alpha = _boot_ready_library(tmp_path, library)

    # 1-player game refuses co-op join (Watch / Handoff only).
    lib.db.upsert_metadata(alpha["id"], {"max_players_offline": 1, "coop": 0, "enrichment_state": "enriched"})
    s1 = lib.sessions.start_session(alpha["id"], host_profile_id=1)
    sid1 = s1["session"]["id"]
    assert s1["session"]["coop_available"] is False
    with pytest.raises(ValueError, match="single-player"):
        lib.sessions.join_coop_slot(sid1, profile_id=2)
    lib.sessions.end_session(sid1)

    # Multiplayer game allows remote P2 to join slot 2 and AUTO-DISABLES Run-Ahead (§6 multi-slot rule)!
    lib.db.upsert_metadata(alpha["id"], {"max_players_offline": 2, "coop": 1, "enrichment_state": "enriched"})
    s2 = lib.sessions.start_session(alpha["id"], host_profile_id=1)
    sid2 = s2["session"]["id"]
    host = lib.sessions.get_host(sid2)
    assert host is not None
    assert s2["session"]["run_ahead_active"] == 2
    assert host.hls_aac_transcode_active is False

    # Joining watcher activates Opus->AAC transcode; leaving turns it back off!
    watch = lib.sessions.join_watcher(sid2, profile_id=4, client_kind="roku")
    assert watch["can_request_control"] is False  # Roku is watch+manage only
    assert watch["can_join_coop"] is False
    assert host.hls_aac_transcode_active is True
    lib.sessions.leave_watcher(sid2, profile_id=4)
    assert host.hls_aac_transcode_active is False

    # Restricted profile cannot join co-op.
    lib.sessions.set_permissions(5, {"can_join_coop": False})
    with pytest.raises(SessionPermissionError):
        lib.sessions.join_coop_slot(sid2, profile_id=5)

    # Permitted remote profile joins P2 -> Run-Ahead drops to 0!
    joined = lib.sessions.join_coop_slot(sid2, profile_id=2, client_kind="android_tv")
    assert joined["slot"] == 2
    assert joined["session"]["run_ahead_active"] == 0
    assert host.effective_run_ahead == 0

    # P2 leaving leaves session running cleanly and restores Run-Ahead!
    after_leave = lib.sessions.leave_coop_slot(sid2, slot=2, actor_profile_id=2)
    assert after_leave["state"] == "playing"
    assert after_leave["run_ahead_active"] == 2
    lib.sessions.end_session(sid2)


def test_lrps2_spike_and_p5_roku_exclusion_routes(tmp_path: Path, library: GamesLibrary) -> None:
    lib, alpha = _boot_ready_library(tmp_path, library)

    # LRPS2 spike defers cleanly on ARM64; viable on x86_64 with Vulkan ICD + render node + core.
    arm_res = run_lrps2_spike(lib.cores, machine="aarch64")
    assert arm_res["viable"] is False
    assert "x86-64" in arm_res["verdict"]

    dri = tmp_path / "dri"
    dri.mkdir()
    (dri / "renderD128").write_text("", encoding="utf-8")
    icd = tmp_path / "icd"
    icd.mkdir()
    (icd / "nvidia_icd.json").write_text("{}", encoding="utf-8")
    lib.cores.install_core("lrps2", machine="x86_64")
    x86_res = run_lrps2_spike(lib.cores, machine="x86_64", dri_dir=dri, vulkan_icd_dirs=(icd,))
    assert x86_res["viable"] is True
    assert x86_res["single_host_only"] is True

    # P5 Client Capability routes & Roku play exclusion.
    gamesapi._games_library = lib
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    c = app.test_client()
    try:
        clients = c.get("/api/games/clients").get_json()["clients"]
        by_kind = {row["client_kind"]: row for row in clients}
        assert by_kind["desktop"]["play"] is True
        assert by_kind["android_phone"]["play"] is True
        assert by_kind["android_tv"]["play"] is True
        assert by_kind["roku"]["play"] is False
        assert by_kind["roku"]["watch"] is True
        assert by_kind["roku"]["manage"] is True

        # Roku attempting to start a play session is refused 403.
        roku_play = c.post("/api/games/sessions/start", json={"game_id": alpha["id"], "client_kind": "roku"})
        assert roku_play.status_code == 403
        assert roku_play.get_json()["code"] == "client_excluded"

        # Desktop starts a session; Roku joins as HLS watcher and fetches manifest!
        desk = c.post("/api/games/sessions/start", json={"game_id": alpha["id"], "client_kind": "desktop"})
        assert desk.status_code == 201
        sid = desk.get_json()["session"]["id"]
        roku_watch = c.post(f"/api/games/sessions/{sid}/watch/join", json={"profile_id": 9, "client_kind": "roku"})
        assert roku_watch.status_code == 200
        hls = c.get(f"/api/games/sessions/{sid}/hls/index.m3u8")
        assert hls.status_code == 503
        assert hls.headers["Retry-After"] == "1"
        c.post(f"/api/games/sessions/{sid}/end", json={})
    finally:
        gamesapi._games_library = None


def test_watch_rtc_separate_signaling_and_permissions(tmp_path, library, monkeypatch):
    lib, game = _boot_ready_library(tmp_path, library)
    monkeypatch.setattr(gamesapi, "_games_library", lib)
    app = Flask(__name__)
    app.register_blueprint(gamesapi.create_games_blueprint(), url_prefix="/api/games")
    client = app.test_client()
    res = client.post("/api/games/sessions/start", json={"game_id": game["id"], "client_kind": "desktop"})
    sid = res.get_json()["session"]["id"]
    host = lib.sessions.get_host(sid)
    base = f"/api/games/sessions/{sid}/watch"
    body = {"token": "a" * 32, "action": "offer", "sdp": "v=0"}
    try:
        host.watch_rtc = False
        assert client.post(base + "/join", json={"prefer_rtc": True}).get_json()["watch_ice"] is None
        assert host.watchers == 1
        host.watch_rtc = True
        calls = []
        monkeypatch.setattr(host, "send_rpc", lambda cmd, **kw: calls.append((cmd, kw)) or {"ok": True})
        assert client.post(base + "/rtc", json=body).status_code == 403
        assert client.post(base + "/join", json={"prefer_rtc": True}).get_json()["watch_ice"] is not None
        assert host.watchers == 0
        client.post(base + "/join", json={"profile_id": 9, "client_kind": "roku"})
        assert host.watchers == 1
        assert client.post(base + "/rtc", json={**body, "sdp": "m=application 9"}).status_code == 400
        assert client.post(base + "/rtc", json={**body, "profile_id": 9}).status_code == 200
        assert calls[-1][0] == "watch_rtc"
        assert calls[-1][1]["viewer"] == "1:" + body["token"]
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(lambda pid: lib.sessions.join_watcher(sid, profile_id=pid, prefer_rtc=True), [3, 4]))
        assert {v["profile_id"] for v in lib.sessions.get_session(sid)["viewers"]} == {1, 3, 4, 9}
        assert host.watchers == 1
        monkeypatch.setattr(lib.sessions, "get_permissions", lambda pid: {"can_watch": False})
        assert client.post(base + "/rtc", json={**body, "action": "renew"}).status_code == 403
        assert calls[-1][1]["action"] == "close"
    finally:
        lib.sessions.end_session(sid)


def test_prepared_coop_seats_survive_disconnects(tmp_path, library):
    from core.games.xenia_profiles import prepare

    lib, game = _boot_ready_library(tmp_path, library)
    lib.db.upsert_metadata(game["id"], {"max_players_offline": 4, "coop": 1})
    sid = lib.sessions.start_session(game["id"], host_profile_id=1)["session"]["id"]
    host = lib.sessions.get_host(sid)
    host.roster = prepare(tmp_path, "4D530A81", "Dad", {3: "Kids", 7: "Sibling"}, 4)
    join = lib.sessions.join_coop_slot
    try:
        assert join(sid, profile_id=7)["slot"] == 3
        assert join(sid, profile_id=3)["slot"] == 2
        lib.sessions.leave_coop_slot(sid, slot=2, actor_profile_id=3)
        with pytest.raises(ValueError, match="reserved"):
            join(sid, profile_id=8, slot=2)
        assert join(sid, profile_id=8)["slot"] == 4
        assert join(sid, profile_id=3)["slot"] == 2
    finally:
        lib.sessions.end_session(sid)
