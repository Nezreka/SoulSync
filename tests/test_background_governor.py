"""heavy background work steps aside for streams, and comes back after."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import datetime

import pytest

from core.background_work.governor import HEAVY, MEDIUM, NETWORK, RESUME_AFTER, Governor, Pressure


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


def test_a_quiet_machine_runs_everything():
    gov, _, _ = make(Pressure(cpu=10))
    gov.refresh()
    assert gov.gate("music", HEAVY) is None
    assert gov.gate("loud", MEDIUM) is None


def test_a_cpu_conversion_pauses_heavy_work_but_not_the_rest():
    gov, box, _ = make(Pressure(cpu=30, playing=1, transcodes=1, cpu_transcodes=1))
    gov.refresh()
    assert gov.gate("music", HEAVY) == "a stream is being converted on the cpu"
    assert gov.gate("loud", MEDIUM) is None
    assert gov.gate("enrich", NETWORK) is None


def test_a_gpu_conversion_leaves_room():
    gov, _, _ = make(Pressure(cpu=20, playing=1, transcodes=1, cpu_transcodes=0))
    gov.refresh()
    assert gov.gate("music", HEAVY) is None


def test_one_song_playing_doesnt_stop_anything():
    """the old marker job waited for nobody playing at all"""
    gov, _, _ = make(Pressure(cpu=15, playing=1))
    gov.refresh()
    assert gov.gate("markers", HEAVY) is None


def test_busy_cpu_pauses_and_resumes_only_after_room_for_a_while():
    gov, box, clock = make(Pressure(cpu=70, playing=2))
    gov.refresh()
    assert gov.gate("music", HEAVY) == "streams need the cpu"
    box["p"] = Pressure(cpu=20, playing=2)
    gov.refresh()
    assert gov.gate("music", HEAVY), "it came straight back: it would flap"
    clock.t += RESUME_AFTER - 1
    gov.refresh()
    assert gov.gate("music", HEAVY)
    clock.t += 2
    gov.refresh()
    assert gov.gate("music", HEAVY) is None


def test_room_that_comes_and_goes_restarts_the_wait():
    gov, box, clock = make(Pressure(cpu=70))
    gov.refresh()
    box["p"] = Pressure(cpu=20)
    gov.refresh()
    clock.t += RESUME_AFTER - 2
    box["p"] = Pressure(cpu=45)  # under the pause line, over the resume line
    gov.refresh()
    box["p"] = Pressure(cpu=20)
    clock.t += 5
    gov.refresh()
    assert gov.gate("music", HEAVY), "the wait should start over"


def test_our_own_work_doesnt_count_against_itself():
    gov, _, _ = make(Pressure(cpu=90, background_cpu=70))
    gov.refresh()
    assert gov.gate("music", HEAVY) is None


def test_a_buffering_player_pauses_heavy_work():
    gov, _, _ = make(Pressure(cpu=5, playing=1))
    gov.report_stall()
    assert gov.gate("music", HEAVY) == "a player was buffering"


def test_scans_and_syncs_hold_decoding_work_not_the_network():
    gov, _, _ = make(Pressure(cpu=5, holders=["sync"]))
    gov.refresh()
    assert gov.gate("loud", MEDIUM) == "a scan or a sync is running"
    assert gov.gate("enrich", NETWORK) is None


def test_idle_mode_waits_for_nobody_playing():
    gov, _, _ = make(Pressure(cpu=5, playing=1), mode="idle")
    gov.refresh()
    assert gov.gate("music", HEAVY) == "someone is playing something"


def test_night_mode_and_always_mode():
    day, _, _ = make(Pressure(cpu=5), mode="night", hour=14)
    day.refresh()
    assert day.gate("music", HEAVY) == "waiting for the night (1 to 7 am)"
    night, _, _ = make(Pressure(cpu=95, cpu_transcodes=1), mode="night", hour=3)
    night.refresh()
    assert night.gate("music", HEAVY) is None
    always, _, _ = make(Pressure(cpu=95, cpu_transcodes=1), mode="always")
    always.refresh()
    assert always.gate("music", HEAVY) is None


def test_an_unknown_mode_is_smart():
    gov, _, _ = make(Pressure(), mode="banana")
    assert gov.mode() == "smart"


# ── a real process, paused on the spot ─────────────────────────────────────

psutil = pytest.importorskip("psutil")


def test_a_running_job_is_suspended_and_resumed_and_its_pause_isnt_its_timeout():
    from core.background_work import proc

    gov, box, clock = make(Pressure(cpu=5))
    gov.refresh()
    started = threading.Event()
    result = {}

    def job():
        started.set()
        result["r"] = proc.run([sys.executable, "-c", "import time; time.sleep(1.5); print('done')"],
                               job="t", cost=HEAVY, timeout=3.0, governor=gov)

    t = threading.Thread(target=job, daemon=True)
    t.start()
    started.wait(2)
    deadline = time.time() + 5
    while not gov._registered and time.time() < deadline:
        time.sleep(0.02)
    pid = next(iter(gov._registered))
    try:
        box["p"] = Pressure(cpu=5, cpu_transcodes=1)  # a stream starts converting
        gov.refresh()
        assert gov.is_suspended(pid)
        if sys.platform != "win32":  # windows reports a suspended process as running
            assert psutil.Process(pid).status() == psutil.STATUS_STOPPED
        time.sleep(3.5)  # longer than its timeout, all of it paused
        assert t.is_alive(), "the pause counted toward its timeout"
        box["p"] = Pressure(cpu=5)
        gov.refresh()
        clock.t += RESUME_AFTER + 1
        gov.refresh()
        assert not gov.is_suspended(pid)
        t.join(10)
    finally:
        try:  # never leave a frozen process behind
            psutil.Process(pid).resume()
            psutil.Process(pid).kill()
        except Exception:  # noqa: BLE001, S110 - it finished
            pass
    assert result["r"].returncode == 0 and b"done" in result["r"].stdout
    assert not gov._registered


def test_a_job_that_runs_too_long_is_ended():
    from core.background_work import proc

    gov, _, _ = make(Pressure(cpu=5))
    gov.refresh()
    with pytest.raises(subprocess.TimeoutExpired):
        proc.run([sys.executable, "-c", "import time; time.sleep(5)"], job="t", timeout=0.5, governor=gov)
    assert not gov._registered


def test_a_heartbeat_that_says_buffering_pauses_heavy_work(monkeypatch):
    from core.background_work import governor as G
    from core.player import presence

    gov, _, _ = make(Pressure(cpu=5, playing=1))
    gov.refresh()
    G.set_governor(gov)
    beat = {"session": "s1", "item_type": "movie", "item_id": "7", "playing": True, "position": 10}
    presence.beat(1, dict(beat))
    assert gov.gate("music", HEAVY) is None
    presence.beat(1, dict(beat, buffering=True))
    assert gov.gate("music", HEAVY) == "a player was buffering"
    presence.forget_profile(1)
