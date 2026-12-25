"""Python control-plane driver for the per-session native ``soulsync-emu-host`` sidecar (§6).

Architecture contract (docs/design-games.md §6):
- The Python server NEVER touches raw video/audio frames.
- Every play session spawns one isolated ``soulsync-emu-host`` native sidecar
  process when the compiled binary is present (``services/emu_host/soulsync-emu-host``,
  ``/usr/local/bin/soulsync-emu-host``, or ``SOULSYNC_EMU_HOST_BIN``), communicating
  over NDJSON-RPC for session lifecycle, WebRTC SDP/ICE negotiation, slot bindings,
  handoff epoch fencing, save-state snapshots, SRAM flushing, and disc swaps.
- When running in environments where the native binary has not been compiled
  (such as unit tests or pure-Python dev checkouts), :class:`EmuHostHandle`
  falls back cleanly to an in-process control-plane simulator implementing the
  exact same invariants.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core import child_processes
from core.games.xenia_profiles import Roster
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
_SAFE_HLS_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+\.(m3u8|mp4|m4s)$")


def compute_drc_audio_ratio(
    core_hz: float, *, stream_hz: float = 60.0, buffer_fill: float = 0.5
) -> float:
    """RetroArch-style Dynamic Rate Control audio resampling ratio (§6)."""
    base = (stream_hz / core_hz) if core_hz > 1.0 else 1.0
    fill = max(0.0, min(1.0, float(buffer_fill)))
    delta = 0.5 - fill
    skew = max(-DRC_MAX_SKEW, min(DRC_MAX_SKEW, (base - 1.0) + delta * DRC_MAX_SKEW))
    return round(1.0 + skew, 6)


# the host's own folder in the repo; a built Windows host sits in
# bin/windows-x86_64 with the DLLs it needs beside it
_HOST_DIR = Path(__file__).resolve().parents[2] / "services" / "emu_host"
# how long the host may take to load a core and a game and say it's ready. one
# that can't says so at once, so this is for a slow start: the first one after a
# restart reads 150 MB of libraries, from a disk that may be busy
HOST_READY_TIMEOUT_S = 60.0


def _host_names() -> tuple[str, ...]:
    return ("soulsync-emu-host.exe",) if sys.platform == "win32" else ("soulsync-emu-host",)


def resolve_emu_host_binary() -> Path | None:
    """The native host: SOULSYNC_EMU_HOST_BIN, then the repo's build, then PATH."""
    env_bin = os.environ.get("SOULSYNC_EMU_HOST_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    for name in _host_names():
        # the bundled build first: the compiler's own output beside the
        # source has no DLLs next to it and can't start on Windows
        for folder in (_HOST_DIR / "bin" / "windows-x86_64", _HOST_DIR / "bin", _HOST_DIR):
            local = folder / name
            if local.is_file():
                return local
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


@dataclass
class SlotInput:
    buttons_mask: int = 0
    axes: tuple[int, int, int, int] = (0, 0, 0, 0)
    last_seq: int = 0
    bound: bool = False


# how long one answer from the host may take. a host that doesn't answer
# (Dolphin hung on End) held every request thread that asked it anything:
# 42 of 48 were stuck and the rest of the server was turned away
_RPC_TIMEOUT_S = {"save_state": 45.0, "load_state": 45.0, "webrtc_offer": 20.0, "stop": 10.0}
_RPC_DEFAULT_TIMEOUT_S = 8.0


def _rpc_timeout(cmd: str) -> float:
    return _RPC_TIMEOUT_S.get(cmd, _RPC_DEFAULT_TIMEOUT_S)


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
    hls_dir: Path | None = None
    watch_rtc: bool = False
    player_rtc: bool = False
    roster: Roster | None = None
    native_proc: subprocess.Popen | None = field(default=None, repr=False)
    # why this session isn't on the native host, in words for the play page
    # ("" when it is): no host on this server, no core file, or the host's
    # own start error
    unavailable_reason: str = ""
    # the file the game's own save is in while it runs (saves.ready_save)
    save_file: Path | None = None
    # what tells whether somebody saved since this game was left: that file, or
    # the memory all games share that a save state brings back with it
    saved_in: Path | None = None
    # when its Instant Resume state went in (time.monotonic), None without one
    resumed_at: float | None = None
    _rpc_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _stderr_tail: deque = field(default_factory=lambda: deque(maxlen=40), repr=False)
    # the host's answers, read by one thread so a request can stop waiting
    _answers: queue.Queue = field(default_factory=queue.Queue, repr=False)
    _reader: threading.Thread | None = field(default=None, repr=False)
    _late_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    # answers still owed to requests that stopped waiting: they're dropped
    # when they come, so the next request never reads one of them
    _late: int = 0
    # since when the host hasn't answered (None: it answers)
    hung_since: float | None = None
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
    # stop() was called: its end is no crash
    _ended_here: bool = False
    _stderr_drain: threading.Thread | None = None

    @property
    def is_native(self) -> bool:
        return self.native_proc is not None and self.native_proc.poll() is None

    @property
    def has_stopped(self) -> bool:
        """there was a real host behind this session, and it went down by itself"""
        return self.native_proc is not None and not self._ended_here and self.native_proc.poll() is not None

    def why_unavailable(self) -> str:
        """why there's no game to stream, in words. a host that crashed under its
        session says that: it can go down between two requests, and the player
        read that the game host isn't installed"""
        if self._ended_here:
            return self.unavailable_reason or "This game has ended."
        if not self.unavailable_reason and self.has_stopped:
            if self._stderr_drain is not None:
                self._stderr_drain.join(1.0)  # its last words, before they're quoted
            self.unavailable_reason = _host_exit_reason(self.native_proc, self._stderr_tail)
            logger.warning("emu-host for %s stopped: %s", self.session_id[:8], self.unavailable_reason)
        return self.unavailable_reason or NO_HOST_REASON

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
            "native_host": self.is_native,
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

    def _ensure_reader(self) -> None:
        if self._reader is not None or self.native_proc is None or self.native_proc.stdout is None:
            return
        out = self.native_proc.stdout

        def read() -> None:
            while True:
                try:
                    line = out.readline()
                except (OSError, ValueError):
                    line = ""
                if not line:
                    self._answers.put(None)
                    return
                with self._late_lock:
                    if self._late > 0:
                        # the answer to a request that gave up: the host is
                        # answering again
                        self._late -= 1
                        if self._late == 0:
                            self.hung_since = None
                        continue
                self._answers.put(line)

        self._reader = threading.Thread(target=read, name=f"emu-host-rpc-{self.session_id[:8]}", daemon=True)
        self._reader.start()

    def send_rpc(self, cmd: str, **payload: Any) -> dict[str, Any]:
        # one request and its answer at a time: the page's stats poll, its
        # input and its ICE arrive on different server threads, and two
        # interleaved would each read the other's answer. none waits past its
        # time limit: a host that stops answering costs a request a few
        # seconds, never a server thread for good
        timeout = _rpc_timeout(cmd)
        if not self._rpc_lock.acquire(timeout=timeout):
            return {"ok": False, "error": "The game host is busy.", "timed_out": True}
        try:
            if self.is_native and self.native_proc and self.native_proc.stdin and self.native_proc.stdout:
                if self.hung_since is not None and cmd != "stop":
                    return {"ok": False, "error": "The game host isn't answering.", "timed_out": True}
                self._ensure_reader()
                msg = json.dumps({"cmd": cmd, **payload}) + "\n"
                try:
                    self.native_proc.stdin.write(msg)
                    self.native_proc.stdin.flush()
                    try:
                        raw = self._answers.get(timeout=timeout)
                    except queue.Empty:
                        with self._late_lock:
                            self._late += 1
                            if self.hung_since is None:
                                self.hung_since = time.monotonic()
                        logger.warning("emu-host for %s didn't answer %s within %.0f s",
                                       self.session_id[:8], cmd, timeout)
                        return {"ok": False, "error": "The game host isn't answering.", "timed_out": True}
                    if raw:
                        return json.loads(raw)
                    self._answers.put(None)  # its output ended: every later request sees that too
                except Exception as exc:
                    logger.warning("Native emu-host RPC %s failed for %s: %s", cmd, self.session_id, exc)
            if self.has_stopped:
                self.why_unavailable()  # said once, with its last words
        finally:
            self._rpc_lock.release()
        if self.native_proc is not None:
            # never "ok" for a host that's gone: a disc said to be swapped, a
            # state said to be loaded, in a game that isn't running
            return {"ok": False, "stopped": True, "error": self.unavailable_reason or "The game host stopped."}
        return {"ok": True, "simulated": True}

    def native_stats(self) -> dict[str, Any]:
        if self.is_native:
            return self.send_rpc("stats")
        return {
            "ok": True,
            "native": False,
            "simulated": True,
            "handoff_epoch": self.handoff_epoch,
            "watchers": self.watchers,
            "hls_aac_transcode": self.hls_aac_transcode_active,
            "run_ahead_effective": self.effective_run_ahead,
        }

    def negotiate_webrtc_offer(
        self,
        sdp: str,
        sdp_type: str = "offer",
        ice_servers: list[dict[str, Any]] | None = None,
        audio_sync: bool = True,
        native_sync: bool = False,
        port_range: tuple[int, int] | None = None,
        wan: bool = False,
        pixel_scale: bool = False,
    ) -> dict[str, Any]:
        """Forward browser WebRTC SDP offer to the native sidecar (libdatachannel)."""
        if not self.is_native:
            return {
                "ok": False,
                "simulated": True,
                "error": self.why_unavailable(),
                "reason": reason_code(self.why_unavailable()),
            }
        return self.send_rpc(
            "webrtc_offer",
            sdp=sdp,
            type=sdp_type,
            ice_servers=ice_servers or [],
            # false: the sound in a stream of its own, no lip sync holding the picture back
            audio_sync=bool(audio_sync),
            native_sync=bool(native_sync and audio_sync),
            # the published UDP range to stream from (#2852); an older host ignores it
            **({"port_range": list(port_range)} if port_range else {}),
            **({"wan": True} if wan else {}),
            **({"pixel_scale": True} if pixel_scale else {}),
        )

    def add_webrtc_ice(self, candidate: str, mid: str = "") -> dict[str, Any]:
        if not self.is_native:
            return {"ok": True, "simulated": True}
        return self.send_rpc("webrtc_ice", candidate=candidate, mid=mid)

    def pause(self) -> bool:
        ok = bool(self.send_rpc("pause").get("ok"))
        self.paused = self.paused or ok
        return ok

    def resume(self) -> bool:
        ok = bool(self.send_rpc("resume").get("ok"))
        self.paused = self.paused and not ok
        return ok

    def save_sram(self) -> dict[str, Any]:
        return self.send_rpc("save_sram")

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
        if self.is_native:
            self.send_rpc(
                "input",
                slot=slot,
                buttons_mask=int(buttons_mask),
                axes=list(axes),
                seq=int(seq),
                epoch=int(epoch),
            )
        return {"accepted": True, "slot": slot, "epoch": self.handoff_epoch}

    def transition_driver(self, new_epoch: int, guest: int = 0) -> None:
        """Advance handoff_epoch and inject one all-inputs-zeroed frame (§8 Invariant #1)."""
        self.handoff_epoch = int(new_epoch)
        for st in self.slots.values():
            st.buttons_mask = 0
            st.axes = (0, 0, 0, 0)
            st.last_seq = 0
        self.zero_frames_injected += 1
        self.send_rpc("handoff", epoch=self.handoff_epoch, guest=guest)

    def bind_slot(self, slot: int, profile: int = 0) -> None:
        if slot in self.slots:
            self.slots[slot].bound = True
            self.slots[slot].last_seq = 0
            self.send_rpc("bind_slot", slot=slot, profile=profile)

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
        """Serialize core state (real libretro bytes when native, tagged bytes without a host: tests)."""
        if self.is_native:
            # through a file, not the pipe: a GameCube state is 160 MB, 213 MB
            # of base64 on one line, and reading it hung End on Zelda
            path = self._state_file("save")
            if path is not None:
                try:
                    res = self.send_rpc("save_state", path=str(path))
                    if res.get("ok") and path.is_file():
                        return path.read_bytes()
                except OSError as exc:
                    logger.warning("Reading the saved state for %s failed: %s", self.session_id[:8], exc)
                finally:
                    path.unlink(missing_ok=True)
            else:
                res = self.send_rpc("save_state")
                if res.get("ok") and res.get("data_b64"):
                    try:
                        return base64.b64decode(res["data_b64"])
                    except Exception as exc:
                        logger.warning("Failed decoding native save state for %s: %s", self.session_id, exc)
            # no state from a real host: nothing, never placeholder bytes
            # that would replace the last real Instant Resume
            return b""
        if self.native_proc is not None or self.unavailable_reason:
            return b""  # the same for a host that has stopped, or never started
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
        if self.is_native:
            path = self._state_file("load")
            if path is None:
                res = self.send_rpc("load_state", data_b64=base64.b64encode(payload).decode("ascii"))
                return bool(res.get("ok"))
            try:
                path.write_bytes(payload)
                return bool(self.send_rpc("load_state", path=str(path)).get("ok"))
            except OSError as exc:
                logger.warning("Writing the state to load for %s failed: %s", self.session_id[:8], exc)
                return False
            finally:
                path.unlink(missing_ok=True)
        return self.native_proc is None

    def _state_file(self, what: str) -> Path | None:
        """a file in the session's own folder to pass a state through"""
        if self.hls_dir is None or not self.hls_dir.is_dir():
            return None
        return self.hls_dir / f"state_{what}_{time.monotonic_ns()}.bin"

    def swap_disc(self, disc_index: int) -> bool:
        """False: the core didn't take the disc, and the old one is still in"""
        disc = max(0, int(disc_index))
        res = self.send_rpc("swap_disc", disc_index=disc)
        if res.get("ok"):
            self.active_disc_index = disc
        else:
            logger.warning("emu-host for %s: disc %d not swapped in: %s", self.session_id[:8], disc + 1, res.get("error"))
        return bool(res.get("ok"))

    def hls_playlist_m3u8(self, timeout: float = 5.0) -> str | None:
        """Wait for the muxer's first complete segment without inventing sequence numbers."""
        if self.hls_dir is None:
            return None
        deadline = time.monotonic() + timeout
        while True:
            try:
                playlist = self._live_playlist()
                if playlist:
                    return playlist
            except OSError:
                # The muxer may rotate a segment between reading and checking it.
                pass
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(remaining, 0.1))

    def _live_playlist(self) -> str | None:
        assert self.hls_dir is not None
        raw = (self.hls_dir / "index.m3u8").read_text(encoding="utf-8")
        # The last watcher leaving closes the muxer. Its final playlist remains
        # on disk until a new watcher gets a fresh segment.
        if not raw.startswith("#EXTM3U") or "#EXT-X-ENDLIST" in raw:
            return None
        base = f"/api/games/sessions/{self.session_id}/hls"
        lines = []
        has_init = has_media = False
        for line in raw.splitlines():
            line = line.strip()
            is_map = line.startswith('#EXT-X-MAP:URI="') and line.endswith('"')
            if not is_map and (not line or line.startswith("#")):
                lines.append(line)
                continue
            name = Path(line[len('#EXT-X-MAP:URI="'):-1] if is_map else line).name
            path = self.resolve_hls_segment(name)
            if path is None or not path.stat().st_size:
                return None
            if is_map:
                has_init = True
                lines.append(f'#EXT-X-MAP:URI="{base}/{name}"')
            else:
                has_media = True
                lines.append(f"{base}/{name}")
        return "\n".join(lines) + "\n" if has_init and has_media else None

    def resolve_hls_segment(self, filename: str) -> Path | None:
        """Safely resolve a single HLS segment or init file inside ``self.hls_dir``."""
        if self.hls_dir is None or not _SAFE_HLS_NAME_RE.match(filename):
            return None
        root = self.hls_dir.resolve()
        candidate = (root / filename).resolve()
        if candidate.parent != root or not candidate.is_file():
            return None
        return candidate

    def stop(self) -> None:
        self._ended_here = True
        # a host that isn't answering won't answer stop either: end it
        if self.hung_since is None:
            self.send_rpc("stop")
        if self.native_proc is not None and self.native_proc.poll() is None:
            try:
                self.native_proc.terminate()
                self.native_proc.wait(timeout=2)
            except Exception as exc:
                logger.debug("Terminating native emu-host %s: %s", self.session_id, exc)
                self.native_proc.kill()
        if self.hls_dir is not None and self.hls_dir.is_dir():
            shutil.rmtree(self.hls_dir, ignore_errors=True)


NO_HOST_REASON = (
    "This server can't run games yet: the game host isn't installed. "
    "An admin can install it in Games settings, under Emulation & BIOS (the Docker image has it built in)."
)
NO_CORE_REASON = "The emulator core for this system isn't downloaded. Get it in Games settings."

_SYSTEM_WORDS = {
    "ps2": "PlayStation 2", "n64": "Nintendo 64", "dc": "Dreamcast",
    "ps3": "PS3", "xbox": "Xbox", "xbox360": "Xbox 360",
    "gc": "GameCube", "psp": "PSP",
}


def needs_3d_reason(system_code: str) -> str:
    """the words for a 3D system on a host that can't render one"""
    name = _SYSTEM_WORDS.get(str(system_code or "").lower(), "This system's")
    games = f"{name} games" if name != "This system's" else "This system's games"
    return (f"{games} draw in 3D, and this server's game host can't render 3D yet. "
            "Update the game host in Games settings, under Emulation & BIOS, when a new one is out.")


# the host's words when a core wouldn't take the game
_LOAD_REFUSED = "retro_load_game returned false"


def reason_code(reason: str) -> str:
    if not reason or reason == NO_HOST_REASON:
        return "no_host"
    if reason == NO_CORE_REASON:
        return "no_core"
    if "can't render 3D" in reason:
        return "needs_3d"
    return "host_failed"


_ON_WINDOWS = os.name == "nt"


def _raise_priority(pid: int) -> None:
    """the emulator a step above everything else on a windows server
    (ABOVE_NORMAL): a background job's ffmpeg never takes its core. not on
    linux, where raising a process takes root"""
    if not _ON_WINDOWS:
        return
    try:
        import psutil
        psutil.Process(pid).nice(psutil.ABOVE_NORMAL_PRIORITY_CLASS)
    except Exception as exc:  # noqa: BLE001 - it runs at normal priority, as before
        logger.debug("emu-host %s keeps normal priority: %s", pid, exc)


def _drain_stderr(proc: subprocess.Popen, tail: deque, session_id: str) -> None:
    """The host's stderr (its own lines, FFmpeg's, the WebRTC library's) into
    the log, kept moving: an unread pipe fills and the host stalls mid-game"""
    stream = proc.stderr
    if stream is None:
        return
    try:
        for line in stream:
            text = line.rstrip()
            if text:
                tail.append(text)
                logger.debug("emu-host %s: %s", session_id[:8], text)
    except (OSError, ValueError):
        pass


# the host's own code for a game that was closed from inside, by its "Quit" for
# one, and what it says then (kClosedItself in services/emu_host/src/main.cpp)
CLOSED_ITSELF, CLOSED_WORDS = 40, "the game closed itself:"

_WINDOWS_EXIT = {
    0xC0000135: "a DLL it needs is missing (rebuild with build-windows.ps1, or reinstall the game host)",
    0xC000007B: "a DLL it loaded is the wrong kind (32-bit beside 64-bit)",
    0xC0000005: "it crashed (access violation)",
    0xC0000409: "it crashed (stack buffer overrun)",
}


def _whole(path: str | Path) -> str:
    """a path from the server's own folder, made whole for a host that runs
    from its own (a UNC share or a drive path is already whole)"""
    return os.path.abspath(str(path))


def _core_renders_3d(core_id: str) -> bool:
    from core.games.cores import get_core_spec

    spec = get_core_spec(core_id)
    return bool(spec and spec.renders_3d)


def _host_renderers(first_line: str) -> list[str]:
    """a host with 3D rendering says so in its answer ({"caps": {"hw_render": [...]}})"""
    try:
        got = json.loads(first_line) if first_line else None
    except ValueError:
        return []
    caps = got.get("caps") if isinstance(got, dict) else None
    renderers = caps.get("hw_render") if isinstance(caps, dict) else None
    return renderers if isinstance(renderers, list) else []


def host_has_vulkan() -> bool:
    binary = resolve_emu_host_binary()
    if not binary:
        return False
    try:
        probe = subprocess.run(
            [str(binary.resolve()), "--caps"], stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0 and "vulkan" in _host_renderers(probe.stdout)


_VULKAN_CACHE: dict[tuple[str, float], bool] = {}


def host_vulkan_cached() -> bool:
    """host_has_vulkan, asked once per game host build: the cores list asks on
    every load and the probe starts the host"""
    binary = resolve_emu_host_binary()
    if not binary:
        return False
    try:
        key = (str(binary), binary.stat().st_mtime)
    except OSError:
        return False
    known = _VULKAN_CACHE.get(key)
    if known is None:
        known = host_has_vulkan()
        _VULKAN_CACHE.clear()
        _VULKAN_CACHE[key] = known
    return known


def _host_has_3d(first_line: str) -> bool:
    return bool(_host_renderers(first_line))


def _host_exit_reason(proc: subprocess.Popen, tail: deque, first_line: str = "") -> str:
    """the host stopped: its own error line, else its last words, else the code"""
    detail = ""
    if first_line:
        try:
            got = json.loads(first_line)
            if isinstance(got, dict) and got.get("error"):
                detail = str(got["error"])
        except ValueError:
            detail = first_line.strip()
    if not detail and tail:
        detail = tail[-1]
    code = proc.poll()
    if code == CLOSED_ITSELF:
        # and what its emulator told the player, if it did
        said = next((line.partition(CLOSED_WORDS)[2].strip() for line in reversed(tail) if CLOSED_WORDS in line), "")
        return f"The game closed itself: {said}" if said else "The game closed itself."
    msg = "The game host stopped"
    if code is not None:
        msg += f" (exit {code})"
        # Windows' own codes, in words (unsigned, as Popen reports them)
        # before its last line: a crash writes none, and that one is about
        # something that went well
        detail = _WINDOWS_EXIT.get(code & 0xFFFFFFFF, detail)
    return f"{msg}: {detail}" if detail else msg + "."


def _await_ready(proc: subprocess.Popen, timeout: float) -> tuple[bool, str, bool]:
    """the host's first line, which says it's up (or why not): (ready, the
    line, timed out). an empty line that isn't a timeout is the host ending"""
    box: dict[str, str] = {}

    def read() -> None:
        try:
            box["line"] = proc.stdout.readline() if proc.stdout else ""
        except (OSError, ValueError):
            box["line"] = ""

    t = threading.Thread(target=read, name="emu-host-ready", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return False, "", True
    line = box.get("line", "")
    try:
        got = json.loads(line) if line else {}
    except ValueError:
        got = {}
    return bool(isinstance(got, dict) and got.get("ok") and got.get("ready")), line, False


def spawn_emu_host(
    *,
    session_id: str,
    system_code: str,
    core_id: str,
    core_path: str,
    rom_launch_path: str,
    serialization_verified: bool,
    requested_run_ahead: int,
    system_dir: str | Path | None = None,
    save_dir: str | Path | None = None,
    sram_path: str | Path | None = None,
    allow_native: bool = True,
    stream_height: int | None = None,
    bitrate_kbps: int | None = None,
    high_quality: bool = False,
    core_options: dict[str, str] | None = None,
    roster: Roster | None = None,
    runs_ahead_itself: bool = False,
) -> EmuHostHandle:
    """Spawn a per-session native emu-host binary when available, else control simulator."""
    proc: subprocess.Popen | None = None
    hls_dir: Path | None = None
    reason = ""
    tail: deque = deque(maxlen=40)
    if allow_native:
        binary = resolve_emu_host_binary()
        if binary is None:
            reason = NO_HOST_REASON
        elif not Path(core_path).is_file():
            reason = NO_CORE_REASON
        if binary is not None and Path(core_path).is_file():
            hls_dir = Path(tempfile.mkdtemp(prefix=f"soulsync_hls_{session_id[:12]}_"))
            # Xenia Edge reads config/<disc title ID>.config.toml relative to
            # its working directory. Keep controller sign-ins per SoulSync
            # profile, never in the shared host installation.
            work_dir = binary.resolve().parent
            if core_id == "xenia_edge" and system_dir:
                xenia_dir = Path(system_dir).resolve() / "Xenia-Edge"
                if roster is not None:
                    work_dir = roster.directory.resolve()
                elif (xenia_dir / "config").is_dir():
                    work_dir = xenia_dir
            # every path whole: the host normally runs from its own folder (its DLLs sit
            # beside it), where a relative one points nowhere. the PS2 core
            # looked for its BIOS under the host's folder and refused FF X
            cmd = [
                str(binary.resolve()),
                "--core", _whole(core_path),
                "--rom", _whole(rom_launch_path),
                "--hls-dir", str(hls_dir),
                # a core that runs ahead by itself is never saved and loaded
                # around its frames: that leaves the game black. a host too old
                # to know the word skips it, and the game runs without
                "--own-run-ahead" if runs_ahead_itself else "--run-ahead",
                str(max(0, int(requested_run_ahead))),
            ]
            if system_dir:
                cmd.extend(["--system-dir", _whole(system_dir)])
            if save_dir:
                cmd.extend(["--save-dir", _whole(save_dir)])
            if sram_path:
                cmd.extend(["--sram-path", _whole(sram_path)])
            if stream_height:
                cmd.extend(["--scale-height", str(int(stream_height))])
            if high_quality:
                cmd.append("--high-quality")
            if bitrate_kbps:
                cmd.extend(["--bitrate-kbps", str(int(bitrate_kbps))])
            if core_options:
                # the core's settings for this session (core/games/core_options.py)
                options_file = hls_dir / "core_options.json"
                options_file.write_text(json.dumps(core_options), encoding="utf-8")
                cmd.extend(["--options", str(options_file)])
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    cwd=str(work_dir),
                    # one that hangs when its server is killed ends with the next
                    env=child_processes.env(),
                    # no console window flashing up on a Windows server
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    # Ctrl+C in the server's terminal is the server's: it puts
                    # its games away itself (sessions.keep_places)
                    start_new_session=os.name != "nt",
                )
            except OSError as exc:
                logger.warning("Could not spawn native emu-host (%s); using control handle", exc)
                reason = f"The game host couldn't start: {exc}"
                proc = None
            if proc is not None:
                _raise_priority(proc.pid)
                drain = threading.Thread(
                    target=_drain_stderr, args=(proc, tail, session_id),
                    name=f"emu-host-stderr-{session_id[:8]}", daemon=True,
                )
                drain.start()
                timeout = max(180, HOST_READY_TIMEOUT_S) if core_id == "rpcs3" else HOST_READY_TIMEOUT_S
                ready, first, timed_out = _await_ready(proc, timeout)
                if not ready:
                    if not timed_out:
                        # it answered (its own error line) or its output ended: it's on its way out
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        # its last stderr words read before they're quoted
                        drain.join(2.0)
                        reason = _host_exit_reason(proc, tail, first)
                        # a 3D core refuses the game on a host that has no 3D
                        # to give it: say that, not the core's bare refusal
                        if core_id == "xenia_edge" and "vulkan" not in _host_renderers(first):
                            reason = "Xbox 360 requires a Vulkan-enabled game host and Vulkan 1.1 GPU driver."
                        elif _LOAD_REFUSED in reason and _core_renders_3d(core_id) and not _host_has_3d(first):
                            reason = needs_3d_reason(system_code)
                    else:
                        proc.kill()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            pass
                        reason = (
                            f"The game host didn't start within {int(timeout)} s."
                            + (f" Last: {tail[-1]}" if tail else "")
                        )
                    logger.warning("emu-host for %s failed to start: %s", session_id[:8], reason)
                    proc = None
            if proc is None and hls_dir is not None:
                shutil.rmtree(hls_dir, ignore_errors=True)
                hls_dir = None

    caps = (json.loads(first).get("caps") or {}) if proc is not None else {}
    return EmuHostHandle(
        session_id=session_id,
        system_code=system_code,
        core_id=core_id,
        core_path=core_path,
        rom_launch_path=rom_launch_path,
        serialization_verified=serialization_verified,
        requested_run_ahead=requested_run_ahead,
        hls_dir=hls_dir,
        native_proc=proc,
        watch_rtc=bool(caps.get("watch_rtc")),
        player_rtc=bool(caps.get("player_rtc")),
        roster=roster if proc is not None else None,
        unavailable_reason=reason if proc is None else "",
        _stderr_tail=tail,
        _stderr_drain=drain if proc is not None else None,
    )
