"""the remote bridge answers every command with one line, in order. a command
that timed out must not leave its late answer for the next one to read, and
a session status poll never waits behind another command."""

from __future__ import annotations

import io
import threading
import time

from core.games.remote_hosts import RemoteBridgeSession


class _Proc:
    """a bridge whose answers the test hands out by hand"""

    def __init__(self):
        self.stdin = io.StringIO()
        self.stdout = None
        self.stderr = None

    def poll(self):
        return None


def _session():
    s = RemoteBridgeSession(session_id="s1", host_id="h1", kind="chiaki", host_name="PS5",
                            host_addr="10.0.0.2", host_profile_id=1)
    s.native_bridge = True
    s.proc = _Proc()
    return s


def test_a_late_answer_is_not_read_as_the_next_commands():
    s = _session()
    timed_out = s.send_rpc("stats", timeout=0.05)
    assert timed_out.get("timed_out")
    s._answers.put('{"ok": true, "which": "stats"}')      # the stats answer, come late
    s._answers.put('{"ok": true, "which": "offer"}')
    assert s.send_rpc("webrtc_offer", timeout=1)["which"] == "offer"
    s._answers.put('{"ok": true, "which": "ice"}')
    assert s.send_rpc("webrtc_ice", timeout=1)["which"] == "ice"


def test_a_bridge_that_ends_says_so_to_every_command():
    s = _session()
    s._answers.put(None)
    assert "exited" in s.send_rpc("stats", timeout=1)["error"]
    assert "exited" in s.send_rpc("stats", timeout=1)["error"]


def test_the_status_poll_never_waits_behind_another_command():
    s = _session()
    held = threading.Event()
    release = threading.Event()

    def offer():
        with s._rpc_lock:
            held.set()
            release.wait(2)
    t = threading.Thread(target=offer)
    t.start()
    held.wait(1)
    started = time.monotonic()
    assert s.refresh_stats() is None
    assert time.monotonic() - started < 0.2
    release.set()
    t.join()


def test_the_status_poll_asks_at_most_every_few_seconds():
    s = _session()
    s._answers.put('{"ok": true, "upstream_connected": true, "quit_reason": ""}')
    assert s.refresh_stats()["upstream_connected"] is True
    assert s.upstream_connected is True
    asked = s.proc.stdin.getvalue().count('"stats"')
    assert s.refresh_stats() is None                     # too soon: what it last heard stands
    assert s.proc.stdin.getvalue().count('"stats"') == asked
    s._stats_at -= s.STATS_EVERY_S
    s._answers.put('{"ok": true, "upstream_connected": false, "quit_reason": "Remote disconnected", '
                   '"quit_reason_detail": "User closed", "quit_reason_code": "remote_disconnected"}')
    s.refresh_stats()
    assert s.upstream_connected is False
    assert s.quit_reason == "Remote disconnected (User closed)"
    assert s.public()["quit_reason_code"] == "remote_disconnected"


def test_the_bridges_log_is_read_so_it_never_stalls_on_a_full_pipe():
    s = _session()
    lines = "".join(f"[chiaki][I] line {i} {'x' * 60}\n" for i in range(500))   # far past a 4 KB pipe
    s.proc.stdout = io.StringIO("")
    s.proc.stderr = io.StringIO(lines + "[chiaki][E] Senkusha failed\n")
    s.start_reader()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and (not s.log_tail or "Senkusha" not in s.log_tail[-1]):
        time.sleep(0.01)
    assert s.log_tail[-1] == "[chiaki][E] Senkusha failed"
    assert len(s.log_tail) == 200
