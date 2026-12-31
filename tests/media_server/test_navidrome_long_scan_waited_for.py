"""A Navidrome scan of a large library takes 45 minutes to 3 hours. At 30
minutes the scan manager took it for done ("Scan timed out - assuming
complete") while Navidrome still said it was scanning: the completion work
and a follow-up scan went to a server still busy with the first one. A server
that says it is scanning is now waited for (up to 6 hours, read once a minute
after the first 5); one that can't say keeps the 30 minute cap."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from core.web_scan_manager import WebScanManager


class _Timer:
    captured: dict = {}

    def __init__(self, delay, fn):
        type(self).captured.update(delay=delay, fn=fn)
        self.daemon = True

    def start(self):
        pass

    def cancel(self):
        pass


@pytest.fixture()
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(time, "time", lambda: now[0])
    monkeypatch.setattr(threading, "Timer", _Timer)
    _Timer.captured.clear()
    return now


class _Server:
    def __init__(self):
        self.scanning = True
        self.reads = 0

    def get_scan_state(self):
        self.reads += 1
        return {"scanning": self.scanning,
                "last_scan": "old" if self.scanning else "new"}

    def is_library_scanning(self):
        return self.scanning


def _run(client, now):
    fired = []
    mgr = WebScanManager(media_server_engine=SimpleNamespace(client=lambda n: client), delay_seconds=60)
    mgr._current_server_type = "navidrome"
    mgr._scan_in_progress = True
    mgr._scan_start_time = time.time()
    mgr._scan_baseline = {"scanning": False, "last_scan": "old"}
    mgr.add_scan_completion_callback(lambda: fired.append(round(now[0] - 1_000_000.0)))
    mgr._start_periodic_completion_check()
    return mgr, fired


def _until(now, seconds):
    end = now[0] + seconds
    while now[0] < end:
        now[0] += _Timer.captured["delay"]
        _Timer.captured["fn"]()


def test_a_scan_still_running_at_30_minutes_is_waited_for(clock):
    server = _Server()
    mgr, fired = _run(server, clock)
    _until(clock, 2 * 3600)                 # two hours, still scanning
    assert fired == [] and mgr._scan_in_progress
    server.scanning = False
    _until(clock, 60)
    assert len(fired) == 1 and 2 * 3600 <= fired[0] <= 2 * 3600 + 120
    assert mgr._last_scan_result["outcome"] == "success"


def test_a_long_scan_is_read_once_a_minute(clock):
    server = _Server()
    _run(server, clock)
    assert _Timer.captured["delay"] == WebScanManager.EXACT_POLL_SECONDS
    _until(clock, 3600)
    assert _Timer.captured["delay"] == WebScanManager.LONG_SCAN_POLL_SECONDS
    assert server.reads < 3600 / 10 / 2     # far fewer than one read every 10 s


def test_a_scan_past_the_cap_ends_as_a_timeout_without_the_update(clock):
    server = _Server()
    mgr, fired = _run(server, clock)
    _until(clock, WebScanManager.EXACT_SCAN_CAP_SECONDS + 120)
    assert fired == []
    assert mgr._last_scan_result["outcome"] == "timeout"


def test_an_unreadable_state_keeps_the_30_minute_cap(clock):
    class Mute(_Server):
        def get_scan_state(self):
            return None
    mgr, fired = _run(Mute(), clock)
    _until(clock, 1800 + 120)
    assert fired and fired[0] <= 1800 + 120


def test_a_busy_server_that_misses_a_few_reads_is_not_done(clock):
    class Busy(_Server):
        silent = False

        def get_scan_state(self):
            if self.silent:
                raise TimeoutError("busy")
            return super().get_scan_state()
    server = Busy()
    mgr, fired = _run(server, clock)
    _until(clock, 3600)
    server.silent = True
    _until(clock, 5 * 60)
    assert fired == [] and mgr._scan_in_progress
    server.silent = False
    _until(clock, 3600)
    assert fired == [] and mgr._scan_in_progress
    server.silent = True                    # it's gone: not waited for all day
    _until(clock, 15 * 60)
    assert len(fired) == 1
