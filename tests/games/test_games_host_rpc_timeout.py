"""A game host that stops answering (Dolphin hung on End) held every server
request thread that asked it anything: 42 of 48 were stuck. Each request now
waits only so long, and a hung host is stopped, not asked again."""

from __future__ import annotations

import subprocess
import sys
import time

import core.games.emu_host as emu_host
from core.games.emu_host import EmuHostHandle

# answers its first request, then hangs; answers "late" requests much later
_HOST = r"""
import sys, time
n = 0
for line in sys.stdin:
    n += 1
    if n == 1:
        print('{"ok": true, "n": 1}', flush=True)
    elif n == 2:
        time.sleep(1.5)  # hung past the time limit, then answers
        print('{"ok": true, "n": 2}', flush=True)
    else:
        print('{"ok": true, "n": %d}' % n, flush=True)
"""


def _handle(monkeypatch):
    proc = subprocess.Popen([sys.executable, "-c", _HOST], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    h = EmuHostHandle(session_id="s" * 32, system_code="gc", core_id="dolphin", core_path="x",
                      rom_launch_path="y", native_proc=proc)
    assert h.is_native
    # up and answering first: python itself takes longer to start on a busy
    # machine than the short limits a hang is measured with
    assert h.send_rpc("stats") == {"ok": True, "n": 1}
    monkeypatch.setattr(emu_host, "_RPC_DEFAULT_TIMEOUT_S", 0.5)
    monkeypatch.setitem(emu_host._RPC_TIMEOUT_S, "stop", 0.5)
    return h, proc


def test_a_hung_host_costs_a_request_seconds_not_a_thread(monkeypatch):
    h, proc = _handle(monkeypatch)
    try:
        t = time.monotonic()
        res = h.send_rpc("stats")
        assert res["ok"] is False and res["timed_out"]
        assert time.monotonic() - t < 1.2
        assert h.hung_since is not None
        # while it's hung, nothing more waits on it
        t = time.monotonic()
        assert h.send_rpc("stats")["timed_out"]
        assert time.monotonic() - t < 0.4
        # its late answer comes: dropped, and the host answers again, each
        # request reading its own answer
        deadline = time.monotonic() + 3
        while h.hung_since is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert h.hung_since is None
        assert h.send_rpc("stats") == {"ok": True, "n": 3}
    finally:
        proc.kill()


def test_a_hung_host_is_ended_and_saves_nothing(monkeypatch):
    h, proc = _handle(monkeypatch)
    # the save hangs: no state comes back, not placeholder bytes that would
    # replace the last real Instant Resume
    assert h.capture_state_bytes() == b""
    t = time.monotonic()
    h.stop()
    assert time.monotonic() - t < 4
    assert proc.poll() is not None


_FILE_HOST = r"""
import json, sys
for line in sys.stdin:
    req = json.loads(line)
    if req["cmd"] == "save_state":
        if not req.get("path"):
            print(json.dumps({"ok": False, "error": "expected a path"}), flush=True)
            continue
        open(req["path"], "wb").write(b"S" * 4096)
        print(json.dumps({"ok": True, "size": 4096}), flush=True)
    elif req["cmd"] == "load_state":
        ok = bool(req.get("path")) and open(req["path"], "rb").read() == b"L" * 10
        print(json.dumps({"ok": ok}), flush=True)
    else:
        print(json.dumps({"ok": True}), flush=True)
"""


def test_states_go_through_a_file_not_the_pipe(tmp_path):
    """a GameCube state is 160 MB: 213 MB of base64 on one pipe line hung End"""
    proc = subprocess.Popen([sys.executable, "-c", _FILE_HOST], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    h = EmuHostHandle(session_id="f" * 32, system_code="gc", core_id="dolphin", core_path="x",
                      rom_launch_path="y", native_proc=proc, hls_dir=tmp_path)
    try:
        assert h.capture_state_bytes() == b"S" * 4096
        assert h.load_state_bytes(b"L" * 10) is True
        # the files passed through are gone
        assert not list(tmp_path.glob("state_*"))
    finally:
        proc.kill()
