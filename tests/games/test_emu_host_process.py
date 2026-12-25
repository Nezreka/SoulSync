"""The game host process (core/games/emu_host.py): finding it on every
server, knowing at once whether it started, never stalling on its stderr,
one request at a time, and saying why a session can't stream.

A small Python script stands in for soulsync-emu-host: it speaks the same
NDJSON on stdin/stdout, so every path is a real process, not a mock.
"""

from __future__ import annotations

import random
import sys
import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.games import emu_host
from core.games.emu_host import (
    NO_CORE_REASON,
    NO_HOST_REASON,
    resolve_emu_host_binary,
    spawn_emu_host,
)

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the fake host is a shebang script (POSIX)"
)

# the fake host's behaviours, picked by the core file's name
FAKE_HOST = r'''
import json, sys, time
args = sys.argv[1:]
core = args[args.index("--core") + 1] if "--core" in args else ""
mode = core.rsplit("/", 1)[-1]
if mode.startswith("fail"):
    print(json.dumps({"ok": False, "error": "failed to load core: bad core"}), flush=True)
    sys.exit(2)
if mode.startswith("args"):
    open(core + ".args.json", "w").write(json.dumps(args))
if mode.startswith("xenia"):
    from pathlib import Path
    settings = Path("config/4D530A81.config.toml")
    Path(core + ".settings").write_text(settings.read_text() if settings.exists() else "none")
if mode.startswith("refuse3d"):
    print(json.dumps({"ok": False, "error": "retro_load_game returned false",
                      "caps": {"hw_render": ["opengl"]}}), flush=True)
    sys.exit(2)
if mode.startswith("refuse"):
    print(json.dumps({"ok": False, "error": "retro_load_game returned false"}), flush=True)
    sys.exit(2)
if mode.startswith("crash"):
    sys.stderr.write("segfault in core init\n")
    sys.stderr.flush()
    sys.exit(139)
if mode.startswith("silent"):
    time.sleep(60)
if mode.startswith("noisy"):
    sys.stderr.write(("x" * 199 + "\n") * 1000)   # 200 KB, well past a pipe's buffer
    sys.stderr.flush()
print(json.dumps({"ok": True, "ready": True}), flush=True)
for line in sys.stdin:
    req = json.loads(line)
    if req.get("cmd") == "stop":
        print(json.dumps({"ok": True, "stopped": True}), flush=True)
        break
    if req.get("cmd") == "fall over":
        sys.stderr.write("out of memory\n")
        sys.exit(1)
    time.sleep(0.002)    # long enough for interleaved requests to cross
    print(json.dumps({"ok": True, "echo": req.get("tag")}), flush=True)
'''


@pytest.fixture
def fake_host(tmp_path, monkeypatch):
    script = tmp_path / "soulsync-emu-host"
    # env, not sys.executable: a #! line can't hold a path with spaces
    script.write_text("#!/usr/bin/env python3\n" + FAKE_HOST)
    script.chmod(0o755)
    monkeypatch.setenv("SOULSYNC_EMU_HOST_BIN", str(script))
    monkeypatch.setattr(emu_host, "HOST_READY_TIMEOUT_S", 3.0)
    return script


def _core(tmp_path: Path, name: str) -> str:
    core = tmp_path / name
    core.write_bytes(b"core")
    return str(core)


def _spawn(tmp_path: Path, core: str, system_code: str = "snes", core_id: str = "snes9x"):
    return spawn_emu_host(
        session_id="s" * 32,
        system_code=system_code,
        core_id=core_id,
        core_path=core,
        rom_launch_path=str(tmp_path / "game.sfc"),
        serialization_verified=True,
        requested_run_ahead=0,
    )


def _stop(h) -> None:
    if h.native_proc is not None and h.native_proc.poll() is None:
        h.send_rpc("stop")
        h.native_proc.wait(timeout=5)


def test_xenia_title_settings_are_scoped_to_the_host_profile(fake_host, tmp_path):
    core = _core(tmp_path, "xenia.so")
    for profile in ("dad", "kids", "unconfigured"):
        system = tmp_path / profile
        if profile != "unconfigured":
            config = system / "Xenia-Edge" / "config"
            config.mkdir(parents=True)
            (config / "4D530A81.config.toml").write_text(profile)
        host = spawn_emu_host(
            session_id=profile, system_code="xbox360", core_id="xenia_edge",
            core_path=core, rom_launch_path=str(tmp_path / "game.iso"), system_dir=system,
            serialization_verified=False, requested_run_ahead=0,
        )
        try:
            assert host.is_native
            assert Path(core + ".settings").read_text() == ("none" if profile == "unconfigured" else profile)
        finally:
            _stop(host)


def test_a_host_that_starts_is_native_and_answers(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    try:
        assert h.is_native
        assert h.unavailable_reason == ""
        assert h.send_rpc("stats", tag="a") == {"ok": True, "echo": "a"}
    finally:
        _stop(h)


def test_requests_from_many_threads_each_get_their_own_answer(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    got: dict[int, object] = {}

    class Slow:
        """a random pause after each request goes out: without the lock a
        later writer then reads first and takes the other's answer"""

        def __init__(self, inner):
            self.inner = inner

        def write(self, text):
            return self.inner.write(text)

        def flush(self):
            self.inner.flush()
            time.sleep(random.uniform(0, 0.004))

    h.native_proc.stdin = Slow(h.native_proc.stdin)
    try:
        def ask(i: int) -> None:
            for j in range(5):
                tag = f"{i}-{j}"
                got[(i, j)] = h.send_rpc("stats", tag=tag)["echo"] == tag

        threads = [threading.Thread(target=ask, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert len(got) == 40 and all(got.values())
    finally:
        _stop(h)


def test_a_core_that_fails_to_load_says_why(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "fail_core.so"))
    assert not h.is_native
    assert "failed to load core: bad core" in h.unavailable_reason
    offer = h.negotiate_webrtc_offer("v=0")
    assert offer["ok"] is False and offer["simulated"] is True
    assert offer["reason"] == "host_failed"
    assert "bad core" in offer["error"]
    assert h.hls_dir is None


def test_a_host_that_crashes_without_a_word_is_not_called_slow(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "crash_core.so"))
    assert not h.is_native
    assert h.unavailable_reason.startswith("The game host stopped (exit 139)")
    assert "segfault in core init" in h.unavailable_reason


def test_a_host_that_never_answers_is_stopped(fake_host, tmp_path, monkeypatch):
    monkeypatch.setattr(emu_host, "HOST_READY_TIMEOUT_S", 1.0)
    h = _spawn(tmp_path, _core(tmp_path, "silent_core.so"))
    assert not h.is_native
    assert "didn't start within" in h.unavailable_reason


def test_a_noisy_host_never_stalls_on_its_stderr(fake_host, tmp_path):
    # 200 KB of stderr before it's ready: an unread pipe fills at ~64 KB and
    # the host blocks writing, so it would never say ready
    h = _spawn(tmp_path, _core(tmp_path, "noisy_core.so"))
    try:
        assert h.is_native, h.unavailable_reason
        assert h.send_rpc("stats", tag="n")["echo"] == "n"
        assert h._stderr_tail and h._stderr_tail[-1].startswith("x")
    finally:
        _stop(h)


def test_no_host_on_this_server_says_so(tmp_path, monkeypatch):
    monkeypatch.delenv("SOULSYNC_EMU_HOST_BIN", raising=False)
    monkeypatch.setattr(emu_host, "resolve_emu_host_binary", lambda: None)
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    assert h.unavailable_reason == NO_HOST_REASON
    assert h.negotiate_webrtc_offer("v=0")["reason"] == "no_host"


def test_no_core_file_says_so(fake_host, tmp_path):
    h = _spawn(tmp_path, str(tmp_path / "missing_core.so"))
    assert not h.is_native
    assert h.unavailable_reason == NO_CORE_REASON
    assert h.negotiate_webrtc_offer("v=0")["reason"] == "no_core"


def test_a_host_that_dies_mid_game_is_noticed(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    h.native_proc.kill()
    h.native_proc.wait(timeout=5)
    got = h.send_rpc("stats")
    assert got["ok"] is False and got["error"].startswith("The game host stopped")
    assert h.unavailable_reason.startswith("The game host stopped")
    # nothing of a game that isn't running is said to have worked
    assert h.capture_state_bytes() == b""
    assert h.load_state_bytes(b"state") is False
    assert h.swap_disc(1) is False and h.active_disc_index == 0
    assert h.resume() is False


def test_a_host_that_crashed_between_two_requests_isnt_a_missing_one(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    h.native_proc.kill()
    h.native_proc.wait(timeout=5)
    offer = h.negotiate_webrtc_offer("v=0")
    assert offer["error"].startswith("The game host stopped") and offer["reason"] == "host_failed"


def test_a_windows_crash_is_called_one(monkeypatch):
    crashed = SimpleNamespace(poll=lambda: 0xC0000005)
    said = emu_host._host_exit_reason(crashed, deque(["[emu-host] encoder: h264_nvenc"]))
    assert said == "The game host stopped (exit 3221225477): it crashed (access violation)"


def test_a_game_that_closed_itself_is_no_crash():
    quit_ = SimpleNamespace(poll=lambda: emu_host.CLOSED_ITSELF)
    assert emu_host._host_exit_reason(quit_, deque(["core: Bye", "the game closed itself: "])) == "The game closed itself."
    said = emu_host._host_exit_reason(quit_, deque(["the game closed itself: GBA mode isn't supported.", "[emu-host] done"]))
    assert said == "The game closed itself: GBA mode isn't supported."
    assert emu_host.reason_code(said) == "host_failed"


def test_a_host_s_last_words_are_waited_for(fake_host, tmp_path, monkeypatch):
    # its end was noticed before its last line was read, and the reason stayed
    read = emu_host._drain_stderr
    monkeypatch.setattr(emu_host, "_drain_stderr", lambda proc, *a: (proc.wait(), time.sleep(0.3), read(proc, *a)))
    h = _spawn(tmp_path, _core(tmp_path, "ok_core.so"))
    h.native_proc.stdin.write('{"cmd": "fall over"}\n')
    h.native_proc.stdin.flush()
    h.native_proc.wait(timeout=20)
    assert "out of memory" in h.why_unavailable()


def test_the_windows_build_is_found_beside_its_dlls(tmp_path, monkeypatch):
    monkeypatch.delenv("SOULSYNC_EMU_HOST_BIN", raising=False)
    monkeypatch.setattr(emu_host, "_HOST_DIR", tmp_path)
    monkeypatch.setattr(emu_host.sys, "platform", "win32")
    monkeypatch.setattr(emu_host.shutil, "which", lambda name: None)
    assert resolve_emu_host_binary() is None
    exe = tmp_path / "bin" / "windows-x86_64" / "soulsync-emu-host.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    assert resolve_emu_host_binary() == exe
    # a Linux build in the same folder is not a Windows host
    monkeypatch.setattr(emu_host.sys, "platform", "linux")
    assert resolve_emu_host_binary() is None


def test_the_env_override_wins(tmp_path, monkeypatch):
    custom = tmp_path / "elsewhere" / "host"
    custom.parent.mkdir()
    custom.write_bytes(b"x")
    monkeypatch.setenv("SOULSYNC_EMU_HOST_BIN", str(custom))
    assert resolve_emu_host_binary() == custom



def test_a_3d_core_on_a_host_without_3d_says_so(fake_host, tmp_path):
    """FF X on PS2 showed "binary not present": the host was there, the
    core just can't draw without OpenGL / Vulkan"""
    h = _spawn(tmp_path, _core(tmp_path, "refuse_core.so"), system_code="ps2", core_id="lrps2")
    assert not h.is_native
    assert "PlayStation 2 games draw in 3D" in h.unavailable_reason
    offer = h.negotiate_webrtc_offer("v=0")
    assert offer["reason"] == "needs_3d"


def test_a_2d_core_that_refuses_the_game_keeps_its_own_words(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "refuse_core.so"))
    assert "retro_load_game returned false" in h.unavailable_reason
    assert h.negotiate_webrtc_offer("v=0")["reason"] == "host_failed"


def test_a_host_with_3d_that_still_fails_is_not_called_3d_less(fake_host, tmp_path):
    h = _spawn(tmp_path, _core(tmp_path, "refuse3d_core.so"), system_code="ps2", core_id="lrps2")
    assert "retro_load_game returned false" in h.unavailable_reason
    assert h.negotiate_webrtc_offer("v=0")["reason"] == "host_failed"


def test_every_path_reaches_the_host_whole(fake_host, tmp_path, monkeypatch):
    """the host runs from its own folder: a relative system folder sent the
    PS2 core looking for its BIOS there, and FF X wouldn't load"""
    import json as _json

    core = _core(tmp_path, "args_core.so")
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config" / "bios").mkdir(parents=True)
    h = spawn_emu_host(
        session_id="s" * 32,
        system_code="ps2",
        core_id="lrps2",
        core_path="args_core.so",
        rom_launch_path="roms/game.iso",
        serialization_verified=True,
        requested_run_ahead=0,
        system_dir="config/bios",
        save_dir="config/saves",
        sram_path="config/saves/game.srm",
    )
    try:
        args = _json.loads((tmp_path / "args_core.so.args.json").read_text())
        for flag in ("--core", "--rom", "--system-dir", "--save-dir", "--sram-path"):
            value = args[args.index(flag) + 1]
            assert Path(value).is_absolute(), (flag, value)
        assert args[args.index("--system-dir") + 1] == str(tmp_path / "config" / "bios")
    finally:
        _stop(h)


def test_xenia_uses_prepared_sign_ins_for_this_launch(fake_host, tmp_path):
    from core.games.xenia_profiles import prepare

    system = tmp_path / "console"
    roster = prepare(system, "4D530A81", "Dad", {3: "Kids"}, 4)
    core = _core(tmp_path, "xenia.so")
    host = spawn_emu_host(
        session_id="named", system_code="xbox360", core_id="xenia_edge",
        core_path=core, rom_launch_path=str(tmp_path / "game.iso"), system_dir=system,
        serialization_verified=False, requested_run_ahead=0, roster=roster,
    )
    try:
        assert host.is_native and host.roster is roster
        assert Path(core + ".settings").read_text() == (roster.directory / "config/4D530A81.config.toml").read_text()
    finally:
        _stop(host)
