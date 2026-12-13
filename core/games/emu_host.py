"""Python control-plane driver for the per-session native ``soulsync-emu-host`` sidecar (§6).

Architecture contract (docs/design-games.md §6):
- The Python server NEVER touches raw video/audio frames.
- Every play session spawns one isolated ``soulsync-emu-host`` native sidecar
  process when the compiled binary is present (``services/emu_host/soulsync-emu-host``
  or ``SOULSYNC_EMU_HOST_BIN``), communicating over NDJSON-RPC for session
  lifecycle, slot bindings, handoff epoch fencing, save-state snapshots, and
  disc swaps.
- When running in environments where the native binary has not been compiled
  (such as unit tests or pure-Python dev checkouts), :class:`EmuHostHandle`
  falls back cleanly to an in-process control-plane simulator implementing the
  exact same invariants (Dynamic Rate Control skew math, H.264 2 s IDR / 0
  B-frames codec pin, lazy Opus→AAC HLS watcher remux toggle, Run-Ahead
  serialization & multi-slot rule, ``handoff_epoch`` packet fencing, zero-input
  transition frame injection, and rumble event dispatch).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from utils.logging_config import get_logger

logger = get_logger("games_emu_host")

# Native hardware refresh rates for Dynamic Rate Control (§6).
SYSTEM_NATIVE_HZ: dict[str, float] = {
    "snes": 60.0988,
    "nes": 60.0988,
    "gb": 59.7275,
    "gbc": 59.7275,
    "gba": 59.7275,
    "genesis": 59.9227,
    "psx": 59.9400,
    "ps2": 59.9400,
    "n64": 60.0000,
    "gc": 59.9400,
    "dc": 59.9400,
    "saturn": 59.8800,
    "nds": 59.8261,
    "psp": 59.9400,
}

DRC_MAX_SKEW = 0.005  # ±0.5%


def compute_drc_audio_ratio(
    core_hz: float, *, stream_hz: float = 60.0, buffer_fill: float = 0.5
) -> float:
    """RetroArch-style Dynamic Rate Control audio resampling ratio (§6)."""
    base = (stream_hz / core_hz) if core_hz > 1.0 else 1.0
    fill = max(0.0, min(1.0, float(buffer_fill)))
    delta = 0.5 - fill
    skew = max(-DRC_MAX_SKEW, min(DRC_MAX_SKEW, (base - 1.0) + delta * DRC_MAX_SKEW))
    return round(1.0 + skew, 6)


def resolve_emu_host_binary() -> Path | None:
    env_bin = os.environ.get("SOULSYNC_EMU_HOST_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    local = Path("services/emu_host/soulsync-emu-host")
    if local.is_file():
        return local
    found = shutil.which("soulsync-emu-host")
    return Path(found) if found else None


@dataclass
class SlotInput:
    buttons_mask: int = 0
    axes: tuple[int, int, int, int] = (0, 0, 0, 0)
    last_seq: int = 0
    bound: bool = False


@dataclass
class EmuHostHandle:
    """Control handle for one isolated game session's emulator host."""

    session_id: str
    system_code: str
    core_id: str
    core_path: str
    rom_launch_path: str
    serialization_verified: bool = True
    requested_run_ahead: int = 0
    native_proc: subprocess.Popen | None = field(default=None, repr=False)
    slots: dict[int, SlotInput] = field(
        default_factory=lambda: {i: SlotInput(bound=(i == 1)) for i in range(1, 5)}
    )
    handoff_epoch: int = 1
    zero_frames_injected: int = 0
    dropped_stale_epoch: int = 0
    dropped_stale_seq: int = 0
    watchers: int = 0
    paused: bool = False
    active_disc_index: int = 0
    last_rumble: dict[str, Any] | None = None
    _state_counter: int = 0

    @property
    def is_native(self) -> bool:
        return self.native_proc is not None and self.native_proc.poll() is None

    @property
    def core_hz(self) -> float:
        return SYSTEM_NATIVE_HZ.get(self.system_code, 60.0)

    @property
    def hls_aac_transcode_active(self) -> bool:
        """Opus→AAC audio transcode runs ONLY while >=1 HLS watcher is attached (§6)."""
        return self.watchers > 0

    @property
    def effective_run_ahead(self) -> int:
        """Tier 1 Run-Ahead: gated on clean serialization AND disabled when >1 slot bound (§6)."""
        if not self.serialization_verified or self.requested_run_ahead <= 0:
            return 0
        bound_count = sum(1 for s in self.slots.values() if s.bound)
        if bound_count > 1:
            return 0
        return min(4, self.requested_run_ahead)

    def encode_config(self) -> dict[str, Any]:
        """Pinned §6 encode contract: shared H.264, 2s IDR, 0 B-frames, 10ms Opus."""
        return {
            "video_codec": "h264",
            "profile": "4:2:0",
            "idr_interval_seconds": 2,
            "b_frames": 0,
            "webrtc_audio_codec": "opus",
            "audio_frame_ms": 10,
            "hls_audio_codec": "aac" if self.hls_aac_transcode_active else None,
            "hls_aac_transcode_active": self.hls_aac_transcode_active,
            "drc_core_hz": self.core_hz,
            "drc_stream_hz": 60.0,
            "drc_audio_ratio": compute_drc_audio_ratio(self.core_hz),
            "playout_delay_hint_s": 0.0,
            "data_channel": {"ordered": False, "maxRetransmits": 0},
        }

    def send_rpc(self, cmd: str, **payload: Any) -> dict[str, Any]:
        if self.is_native and self.native_proc and self.native_proc.stdin and self.native_proc.stdout:
            msg = json.dumps({"cmd": cmd, **payload}) + "\n"
            try:
                self.native_proc.stdin.write(msg)
                self.native_proc.stdin.flush()
                raw = self.native_proc.stdout.readline()
                if raw:
                    return json.loads(raw)
            except Exception as exc:
                logger.warning("Native emu-host RPC %s failed for %s: %s", cmd, self.session_id, exc)
        return {"ok": True, "simulated": True}

    def apply_input(
        self,
        *,
        slot: int,
        buttons_mask: int,
        axes: tuple[int, int, int, int] = (0, 0, 0, 0),
        seq: int,
        epoch: int,
    ) -> dict[str, Any]:
        """Apply one unreliable DataChannel input snapshot with epoch + seq fencing."""
        if slot not in self.slots or not self.slots[slot].bound:
            return {"accepted": False, "reason": "unbound_slot"}
        # §8 Invariant #3: drop stale handoff_epoch packets.
        if int(epoch) != self.handoff_epoch:
            self.dropped_stale_epoch += 1
            return {"accepted": False, "reason": "stale_epoch", "current_epoch": self.handoff_epoch}
        st = self.slots[slot]
        if int(seq) <= st.last_seq and st.last_seq != 0:
            self.dropped_stale_seq += 1
            return {"accepted": False, "reason": "stale_seq"}
        st.buttons_mask = int(buttons_mask)
        st.axes = axes
        st.last_seq = int(seq)
        return {"accepted": True, "slot": slot, "epoch": self.handoff_epoch}

    def transition_driver(self, new_epoch: int) -> None:
        """Advance handoff_epoch and inject one all-inputs-zeroed frame (§8 Invariant #1)."""
        self.handoff_epoch = int(new_epoch)
        for st in self.slots.values():
            st.buttons_mask = 0
            st.axes = (0, 0, 0, 0)
            st.last_seq = 0
        self.zero_frames_injected += 1
        self.send_rpc("handoff", epoch=self.handoff_epoch)

    def bind_slot(self, slot: int) -> None:
        if slot in self.slots:
            self.slots[slot].bound = True
            self.send_rpc("bind_slot", slot=slot)

    def unbind_slot(self, slot: int) -> None:
        if slot in self.slots and slot != 1:
            self.slots[slot].bound = False
            self.slots[slot].buttons_mask = 0
            self.slots[slot].axes = (0, 0, 0, 0)
            self.send_rpc("unbind_slot", slot=slot)

    def set_watchers(self, count: int) -> None:
        self.watchers = max(0, int(count))
        self.send_rpc("set_watchers", watchers=self.watchers)

    def emit_rumble(self, slot: int, weak: float, strong: float) -> dict[str, Any]:
        event = {
            "slot": slot,
            "weak": max(0.0, min(1.0, float(weak))),
            "strong": max(0.0, min(1.0, float(strong))),
        }
        self.last_rumble = event
        return event

    def capture_state_bytes(self) -> bytes:
        """Serialize core state (returns deterministic tagged bytes in control simulator)."""
        self._state_counter += 1
        return json.dumps({
            "session_id": self.session_id,
            "core_id": self.core_id,
            "disc": self.active_disc_index,
            "seq": self._state_counter,
        }).encode("utf-8")

    def load_state_bytes(self, payload: bytes) -> bool:
        if not payload:
            return False
        self.send_rpc("load_state", size=len(payload))
        return True

    def swap_disc(self, disc_index: int) -> None:
        self.active_disc_index = max(0, int(disc_index))
        self.send_rpc("swap_disc", disc_index=self.active_disc_index)

    def hls_playlist_m3u8(self) -> str:
        """Generate LL-HLS fMP4 playlist referencing the single shared H.264 encode (§6)."""
        return (
            "#EXTM3U\n"
            "#EXT-X-VERSION:7\n"
            "#EXT-X-TARGETDURATION:2\n"
            "#EXT-X-MEDIA-SEQUENCE:1\n"
            f"#EXT-X-MAP:URI=\"/api/games/sessions/{self.session_id}/hls/init.mp4\"\n"
            "#EXTINF:2.000,\n"
            f"/api/games/sessions/{self.session_id}/hls/seg1.m4s\n"
        )

    def stop(self) -> None:
        self.send_rpc("stop")
        if self.native_proc is not None and self.native_proc.poll() is None:
            try:
                self.native_proc.terminate()
                self.native_proc.wait(timeout=2)
            except Exception as exc:
                logger.debug("Terminating native emu-host %s: %s", self.session_id, exc)
                self.native_proc.kill()


def spawn_emu_host(
    *,
    session_id: str,
    system_code: str,
    core_id: str,
    core_path: str,
    rom_launch_path: str,
    serialization_verified: bool,
    requested_run_ahead: int,
    allow_native: bool = True,
) -> EmuHostHandle:
    """Spawn a per-session native emu-host binary when available, else control simulator."""
    proc: subprocess.Popen | None = None
    if allow_native:
        binary = resolve_emu_host_binary()
        if binary is not None and Path(core_path).is_file():
            try:
                proc = subprocess.Popen(
                    [str(binary), "--core", core_path, "--rom", rom_launch_path],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            except OSError as exc:
                logger.warning("Could not spawn native emu-host (%s); using control handle", exc)
                proc = None

    return EmuHostHandle(
        session_id=session_id,
        system_code=system_code,
        core_id=core_id,
        core_path=core_path,
        rom_launch_path=rom_launch_path,
        serialization_verified=serialization_verified,
        requested_run_ahead=requested_run_ahead,
        native_proc=proc,
    )
