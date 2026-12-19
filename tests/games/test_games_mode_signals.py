"""what the games side tells the background work governor: how many games
stream now, and when one emulates slow (core/background_work, game mode)."""

from __future__ import annotations

import pytest

from core.games import sessions as S
from core.games.service import GamesLibrary


class _Host:
    def __init__(self, *, native=True, paused=False):
        self.is_native = native
        self.paused = paused


@pytest.fixture
def lib(tmp_path):
    return GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")


def test_only_running_unpaused_emulators_count(lib):
    before = S.streaming_session_count()
    with lib.sessions._lock:
        lib.sessions._hosts.update({
            "a": _Host(),                    # playing
            "b": _Host(paused=True),         # paused: not emulating
            "c": _Host(native=False),        # no emulator process behind it
        })
    assert lib.sessions.streaming_count() == 1
    assert S.streaming_session_count() == before + 1
    with lib.sessions._lock:
        lib.sessions._hosts.clear()
    assert S.streaming_session_count() == before


def _host(emu, target=59.94, **extra):
    return {"emu_fps": emu, "target_fps": target, "paused": False, "waiting_for_viewer": False, **extra}


def test_a_slow_game_tells_the_governor_once_in_a_while(lib, monkeypatch):
    told = []
    monkeypatch.setattr(S, "_tell_governor_slow", lambda sid, emu, target: told.append((sid, emu)))
    s = lib.sessions
    s._check_slow("s1", _host(43.0))
    assert told == [("s1", 43.0)]
    s._check_slow("s1", _host(33.0))
    assert len(told) == 1, "every telemetry post told it again"
    s._check_slow("s2", _host(3.7))
    assert len(told) == 2, "another session has its own clock"
    s._slow_reported["s1"] -= S.SLOW_REPORT_EVERY_S + 1
    s._check_slow("s1", _host(33.0))
    assert len(told) == 3


def test_a_game_at_speed_or_paused_tells_it_nothing(lib, monkeypatch):
    told = []
    monkeypatch.setattr(S, "_tell_governor_slow", lambda *a: told.append(a))
    s = lib.sessions
    s._check_slow("s1", _host(59.4))         # 99%
    s._check_slow("s1", _host(54.0))         # just over 90%
    s._check_slow("s1", _host(None))         # the first sample has no rate yet
    s._check_slow("s1", _host(2.0, paused=True))
    s._check_slow("s1", _host(0.0, waiting_for_viewer=True))
    s._check_slow("s1", _host(20.0, target=None))
    assert told == []


def test_telling_the_governor_reaches_its_stall_hold(monkeypatch):
    from core.background_work import governor as G

    calls = []

    class Gov:
        def report_stall(self, kind="player"):
            calls.append(kind)
    monkeypatch.setattr(G, "get_governor", lambda: Gov())
    S._tell_governor_slow("abcdef123", 30.0, 59.94)
    assert calls == ["game"]


def test_telemetry_with_a_slow_host_reaches_the_check(lib, monkeypatch):
    seen = []
    s = lib.sessions
    monkeypatch.setattr(s, "get_session", lambda sid: {"telemetry": {}})
    monkeypatch.setattr(s, "host_stats", lambda sid: _host(30.0))
    monkeypatch.setattr(s, "_check_slow", lambda sid, host: seen.append(host["emu_fps"]))
    monkeypatch.setattr(s.db, "connect", lambda: _NullConn())
    s.update_telemetry("s1", {"fps": 30})
    assert seen == [30.0]


class _NullConn:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, *a, **k):
        return self

    def commit(self):
        pass


def test_the_emulator_runs_above_normal_on_windows_only(monkeypatch):
    import sys
    import types

    from core.games import emu_host

    set_to = []

    class _Proc:
        def __init__(self, pid):
            self.pid = pid

        def nice(self, value):
            set_to.append((self.pid, value))
    fake = types.SimpleNamespace(Process=_Proc, ABOVE_NORMAL_PRIORITY_CLASS=0x8000)
    monkeypatch.setitem(sys.modules, "psutil", fake)
    monkeypatch.setattr(emu_host, "_ON_WINDOWS", True)
    emu_host._raise_priority(42)
    assert set_to == [(42, 0x8000)]
    monkeypatch.setattr(emu_host, "_ON_WINDOWS", False)
    emu_host._raise_priority(43)
    assert set_to == [(42, 0x8000)], "linux needs root to raise a process"
    # a process that ended already: it just runs at normal priority
    monkeypatch.setattr(emu_host, "_ON_WINDOWS", True)
    fake.Process = lambda pid: (_ for _ in ()).throw(RuntimeError("gone"))
    emu_host._raise_priority(44)
