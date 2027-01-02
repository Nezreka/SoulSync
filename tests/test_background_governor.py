"""heavy background work steps aside for streams, and comes back after."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import datetime
from types import SimpleNamespace

import pytest

from core.background_work import governor
from core.background_work.governor import HEAVY, MEDIUM, NETWORK, RESUME_AFTER, STEADY_AFTER, Governor, Pressure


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
    assert gov.gate("music", HEAVY) == "a stream is being converted on the CPU"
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
    assert gov.gate("music", HEAVY) == "streams need the CPU"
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
            # the os applies the stop a beat later on a busy box (a flaky CI run)
            deadline = time.monotonic() + 2.0
            while psutil.Process(pid).status() != psutil.STATUS_STOPPED and time.monotonic() < deadline:
                time.sleep(0.02)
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


def _sleeper(seconds=30):
    return subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({seconds})"])


def test_stopping_the_server_ends_a_frozen_job_and_it_isnt_a_failure():
    """a suspended ffmpeg was left frozen on stop or reload (on windows it
    keeps the video file open)"""
    from core.background_work import proc

    gov, box, _ = make(Pressure(cpu=5, cpu_transcodes=1))  # paused from the start
    gov.refresh()
    result = {}

    def job():
        try:
            proc.run([sys.executable, "-c", "import time; time.sleep(30)"], job="t", cost=HEAVY,
                     timeout=60, governor=gov)
        except BaseException as exc:  # noqa: BLE001
            result["exc"] = exc

    t = threading.Thread(target=job, daemon=True)
    t.start()
    deadline = time.time() + 5
    while not gov._suspended and time.time() < deadline:
        time.sleep(0.02)
    pid = next(iter(gov._suspended))
    pr = psutil.Process(pid)
    try:
        gov.stop()
        t.join(10)
        assert not t.is_alive(), "the job is still waiting on a frozen process"
        assert not pr.is_running() or pr.status() == psutil.STATUS_ZOMBIE
        assert isinstance(result.get("exc"), proc.Stopped)
        assert isinstance(result["exc"], InterruptedError), "jobs treat it as not the file's fault"
    finally:
        try:
            pr.kill()
        except Exception:  # noqa: BLE001, S110 - it's gone, as it should be
            pass
    # nothing new starts once it's stopped
    with pytest.raises(proc.Stopped):
        proc.run([sys.executable, "-c", "pass"], job="t", governor=gov)


def test_the_server_shutdown_stops_the_governor():
    """web_server's shutdown (and its atexit) has to call it, not just have it"""
    import ast
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "web_server.py").read_text(encoding="utf-8")
    fn = next(n for n in ast.walk(ast.parse(src))
              if isinstance(n, ast.FunctionDef) and n.name == "_shutdown_runtime_components")
    calls = {c.func.id for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)}
    assert "_governor_shutdown" in calls


def test_shutdown_reaches_the_running_governor_and_never_makes_one():
    from core.background_work import governor as G

    G.set_governor(None)
    G.shutdown()
    assert G._governor is None
    gov, _, _ = make(Pressure(cpu=5))
    G.set_governor(gov)
    G.shutdown()
    assert gov.stopped


def test_a_pid_that_unregistered_is_never_suspended():
    """its process ended and the pid can belong to someone else now"""
    gov, _, _ = make(Pressure(cpu=5))
    p = _sleeper()
    try:
        gov.register("t", p.pid, HEAVY)
        gov.unregister("t", p.pid)
        gov._suspend([p.pid])  # a refresh that looked before the unregister
        assert not gov.is_suspended(p.pid)
        if sys.platform != "win32":
            assert psutil.Process(p.pid).status() != psutil.STATUS_STOPPED
    finally:
        p.kill()
        p.wait(5)


# ── #2630: a pause never parks work forever ──

def test_a_memory_pause_lifts_when_memory_does_not_wait_for_a_quiet_cpu():
    gov, box, clock = make(Pressure(cpu=45, free_memory=0.03))
    gov.refresh()
    assert gov.gate("markers", HEAVY) == "the server is low on memory"
    box["p"] = Pressure(cpu=45, free_memory=0.30)   # busy, but under the pause line
    gov.refresh()
    assert gov.gate("markers", HEAVY), "it came straight back: it would flap"
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    assert gov.gate("markers", HEAVY) is None


def test_a_cpu_pause_still_waits_for_real_room():
    gov, box, clock = make(Pressure(cpu=70))
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    gov.refresh()
    clock.t += RESUME_AFTER + 1
    gov.refresh()
    assert gov.gate("markers", HEAVY) == "the server is busy"


def test_a_server_that_is_always_a_little_busy_goes_on_after_a_while():
    """#3223: 45% all day is under the line that pauses and over the one that
    resumes. one spike stopped the intros there until the next start"""
    gov, box, clock = make(Pressure(cpu=70))
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    gov.refresh()
    clock.t += STEADY_AFTER - 1
    gov.refresh()
    assert gov.gate("markers", HEAVY) == "the server is busy"
    clock.t += 2
    gov.refresh()
    assert gov.gate("markers", HEAVY) is None


def test_another_spike_starts_that_wait_over():
    gov, box, clock = make(Pressure(cpu=70))
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    gov.refresh()
    clock.t += STEADY_AFTER - 10
    box["p"] = Pressure(cpu=70)
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    gov.refresh()
    clock.t += 20
    gov.refresh()
    assert gov.gate("markers", HEAVY) == "the server is busy"


def test_the_next_pause_has_its_own_wait():
    gov, box, clock = make(Pressure(cpu=70))
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    gov.refresh()
    clock.t += STEADY_AFTER + 1
    gov.refresh()
    box["p"] = Pressure(cpu=70)
    gov.refresh()
    box["p"] = Pressure(cpu=45)
    clock.t += 2
    gov.refresh()
    assert gov.gate("markers", HEAVY) == "the server is busy"


def test_a_job_paused_too_long_is_ended_and_left_for_later():
    from core.background_work import proc

    gov, box, _ = make(Pressure(cpu=5, free_memory=0.02))   # paused from the start
    gov.refresh()
    started = time.monotonic()
    with pytest.raises(proc.Parked) as info:
        proc.run([sys.executable, "-c", "import time; time.sleep(30)"], job="t", cost=HEAVY,
                 timeout=900, governor=gov, max_suspended=1.0)
    assert isinstance(info.value, InterruptedError)   # every job reads that as "later"
    assert time.monotonic() - started < 15
    assert not gov._registered


def test_a_conversion_nobody_watches_does_not_hold_back_work(monkeypatch):
    """finished or paused, it's still a session but costs nothing"""
    from core.player import hls_vod

    def sampled(converting):
        monkeypatch.setattr(hls_vod, "get_hls_manager", lambda: SimpleNamespace(
            active_count=lambda: 3, converting_count=lambda: converting))
        p = governor._default_sample(set(), 0.0)
        return p.transcodes, p.cpu_transcodes
    idle, busy = sampled(0), sampled(1)
    assert busy == (idle[0] + 1, idle[1] + 1)


@pytest.mark.parametrize("pressure,mode,waits", [
    (Pressure(playing=1, cpu=10), "smart", False),
    (Pressure(holders=["scan"]), "smart", False),
    (Pressure(cpu_transcodes=1), "smart", True),
    (Pressure(playing=1, cpu=95), "smart", True),
    (Pressure(games=1), "smart", True),
    (Pressure(cpu_transcodes=1, at=10), "smart", False),
    (Pressure(cpu_transcodes=1), "always", False),
])
def test_scan_batches_yield_briefly_to_playback_without_waiting_on_themselves(monkeypatch, pressure, mode, waits):
    monitor, _, _ = make(pressure, mode=mode)
    monitor.refresh()
    monkeypatch.setattr(governor, "current_governor", lambda: monitor)
    sleeps = []
    monkeypatch.setattr(governor.time, "sleep", sleeps.append)
    governor.yield_scan_batch()
    assert sleeps == ([0.05] if waits else [])
