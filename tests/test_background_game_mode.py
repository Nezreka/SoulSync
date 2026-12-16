"""game mode: a game streaming from the server keeps heavy and medium
background work off, and a game running slow keeps it off longer."""

from __future__ import annotations

import sys
import threading
import time
import types
from datetime import datetime

from core.background_work import governor as G
from core.background_work.governor import (
    GAME_REASON,
    GAME_SLOW_REASON,
    HEAVY,
    MEDIUM,
    NETWORK,
    RESUME_AFTER,
    STALL_HOLD,
    Governor,
    Pressure,
)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(pressure: Pressure, mode="smart", hour=12):
    clock = Clock()
    box = {"p": pressure}

    def sample(registered, stalled_at):
        p = box["p"]
        p.at = p.at or time.time()
        if stalled_at:
            p.stalled_at = stalled_at
        return p
    gov = Governor(sample=sample, setting=lambda k, d: mode, clock=clock,
                   now=lambda: datetime(2026, 12, 1, hour))
    return gov, box, clock


# ── a game streaming ────────────────────────────────────────────────────────

def test_a_streaming_game_pauses_heavy_and_medium_not_the_network():
    """the emulator is one core and the gpu: the machine's cpu looks quiet"""
    gov, _, _ = make(Pressure(cpu=12, games=1))
    gov.refresh()
    assert gov.gate("music", HEAVY) == GAME_REASON
    assert gov.gate("loud", MEDIUM) == GAME_REASON
    assert gov.gate("enrich", NETWORK) is None


def test_a_game_pauses_work_in_idle_and_night_modes_too():
    gov, _, _ = make(Pressure(cpu=12, games=1), mode="idle")
    gov.refresh()
    assert gov.gate("music", HEAVY) == GAME_REASON
    assert gov.gate("loud", MEDIUM) == GAME_REASON
    # 3 am: night mode would run everything
    gov, _, _ = make(Pressure(cpu=12, games=1), mode="night", hour=3)
    gov.refresh()
    assert gov.gate("music", HEAVY) == GAME_REASON
    assert gov.gate("loud", MEDIUM) == GAME_REASON
    assert gov.gate("enrich", NETWORK) is None


def test_always_mode_never_steps_aside_for_a_game():
    gov, _, _ = make(Pressure(cpu=12, games=1), mode="always")
    gov.refresh()
    assert gov.gate("music", HEAVY) is None
    assert gov.gate("loud", MEDIUM) is None


def test_no_game_no_pause():
    gov, _, _ = make(Pressure(cpu=12, games=0))
    gov.refresh()
    assert gov.gate("music", HEAVY) is None


def test_work_comes_back_only_a_while_after_the_game_ends():
    gov, box, clock = make(Pressure(cpu=12, games=1), mode="night", hour=3)
    gov.refresh()
    box["p"] = Pressure(cpu=12, games=0)
    gov.refresh()
    assert gov.gate("music", HEAVY) == GAME_REASON, "back the moment it ended: it would flap"
    assert gov.gate("loud", MEDIUM) == GAME_REASON
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    assert gov.gate("music", HEAVY) is None
    assert gov.gate("loud", MEDIUM) is None


def test_a_suspended_ffmpeg_resumes_after_the_game():
    class FakeProc:
        def __init__(self):
            self.calls = []

        def suspend(self):
            self.calls.append("suspend")

        def resume(self):
            self.calls.append("resume")

    gov, box, clock = make(Pressure(cpu=12))
    pid = 987654321
    proc = FakeProc()
    G._PROCS[pid] = proc
    try:
        with gov._lock:
            gov._registered.add(pid)
            gov._by_job.setdefault("thumbs", set()).add(pid)
            gov._jobs.setdefault("thumbs", {})["cost"] = HEAVY
        box["p"] = Pressure(cpu=12, games=1)
        gov.refresh()
        assert gov.is_suspended(pid) and proc.calls == ["suspend"]
        box["p"] = Pressure(cpu=12, games=0)
        gov.refresh()
        assert gov.is_suspended(pid)
        clock.t += RESUME_AFTER + 1
        gov.refresh()
        assert not gov.is_suspended(pid) and proc.calls == ["suspend", "resume"]
    finally:
        G._PROCS.pop(pid, None)


# ── a game running slow ─────────────────────────────────────────────────────

def test_a_slow_game_holds_heavy_work_after_it_ends():
    gov, box, clock = make(Pressure(cpu=12, games=1))
    gov.refresh()
    gov.report_stall(kind="game")
    box["p"] = Pressure(cpu=12, games=0)
    gov.refresh()
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    assert gov.gate("music", HEAVY) == GAME_SLOW_REASON
    assert gov.gate("loud", MEDIUM) is None, "only heavy work waits out the slow hold"
    assert gov.status()["pressure"]["stall_kind"] == "game"
    # past the hold, and then the usual wait for room
    box["p"] = Pressure(cpu=12, at=time.time() + STALL_HOLD + 1)
    gov.refresh()
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    assert gov.gate("music", HEAVY) is None


def test_the_slow_hold_counts_in_night_mode_too():
    gov, box, clock = make(Pressure(cpu=12), mode="night", hour=3)
    gov.report_stall(kind="game")
    assert gov.gate("music", HEAVY) == GAME_SLOW_REASON


def test_a_buffering_player_still_says_so():
    gov, _, _ = make(Pressure(cpu=12))
    gov.report_stall()
    assert gov.gate("music", HEAVY) == "a player was buffering"


# ── waiting between items ───────────────────────────────────────────────────

def test_wait_for_room_blocks_until_the_game_ends():
    gov, box, clock = make(Pressure(cpu=12, games=1))
    gov.refresh()
    done = {}

    def worker():
        done["reason"] = gov.wait_for_room("prep", MEDIUM, poll=0.01)
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    time.sleep(0.1)
    assert t.is_alive(), "it went on while the game streamed"
    assert gov.status()["jobs"]["prep"]["waiting"] == GAME_REASON
    box["p"] = Pressure(cpu=12, games=0)
    gov.refresh()
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    t.join(2)
    assert not t.is_alive() and done["reason"] == GAME_REASON
    assert gov.wait_for_room("prep", MEDIUM, poll=0.01) is None


def test_wait_for_room_lets_go_when_the_server_stops():
    gov, _, _ = make(Pressure(cpu=12, games=1))
    gov.refresh()
    t = threading.Thread(target=lambda: gov.wait_for_room("prep", MEDIUM, poll=0.01), daemon=True)
    t.start()
    gov.stop()
    t.join(2)
    assert not t.is_alive()


# ── the sampler counts games ────────────────────────────────────────────────

def test_the_sampler_counts_streaming_games(monkeypatch):
    fake = types.ModuleType("core.games.sessions")
    fake.streaming_session_count = lambda: 2
    monkeypatch.setitem(sys.modules, "core.games.sessions", fake)
    assert G._streaming_games() == 2
    assert G._default_sample(set(), 0.0).games == 2, "the governor's look leaves games out"
    fake.streaming_session_count = lambda: 1 / 0
    assert G._streaming_games() == 0
    monkeypatch.delitem(sys.modules, "core.games.sessions")
    assert G._streaming_games() == 0, "it imported the games side just to count"
    assert "core.games.sessions" not in sys.modules
