"""the notification pane's live strip never waits on a job's counts.

opening the bell took ~20 s on a 300k-song library: /api/background-work/live
worked out three COUNT(*)s over whole tables inline whenever its 45 s cache
ran out (12 s on a busy night), and every poll behind it waited too. the strip
now gets the last counts at once and stale ones are counted in the background.
"""
import threading
import time

from core.background_work.live_counts import LiveCounts


def _slow(gate, calls, value):
    def compute():
        calls.append(threading.current_thread().name)
        gate.wait(5)
        return value
    return compute


def test_the_strip_never_counts_on_the_asking_thread():
    gate, calls = threading.Event(), []
    lc = LiveCounts(_slow(gate, calls, (1, 2, 3)), "t")
    t = time.monotonic()
    assert lc.get(max_age=45) is None          # nothing yet, and no wait for it
    assert time.monotonic() - t < 0.5
    gate.set()
    lc.settle()
    assert lc.get(max_age=45) == (1, 2, 3)
    assert calls and all(n != threading.current_thread().name for n in calls)


def test_one_count_at_a_time_however_often_the_strip_asks():
    gate, calls = threading.Event(), []
    lc = LiveCounts(_slow(gate, calls, 1), "t")
    for _ in range(20):
        lc.get(max_age=45)
    gate.set()
    lc.settle()
    assert len(calls) == 1


def test_stale_counts_show_while_fresh_ones_are_counted():
    now = [100.0]
    vals = iter([1, 2])
    gate = threading.Event()
    gate.set()

    def compute():
        gate.wait(5)
        return next(vals)
    lc = LiveCounts(compute, "t", clock=lambda: now[0])
    lc.get(max_age=45)
    lc.settle()
    assert lc.get(max_age=45) == 1
    now[0] += 60                               # older than max_age
    gate.clear()
    assert lc.get(max_age=45) == 1             # the old ones, at once
    gate.set()
    lc.settle()
    assert lc.get(max_age=45) == 2


def test_exact_counts_are_still_counted_on_the_spot():
    calls = []
    lc = LiveCounts(lambda: calls.append(1) or len(calls), "t")
    assert lc.get(0) == 1 and lc.get(0) == 2


def test_a_failed_count_keeps_the_last_ones():
    state = {"fail": False}

    def compute():
        if state["fail"]:
            raise RuntimeError("db busy")
        return 7
    now = [0.0]
    lc = LiveCounts(compute, "t", clock=lambda: now[0])
    lc.get(max_age=45)
    lc.settle()
    state["fail"] = True
    now[0] += 60
    lc.get(max_age=45)
    lc.settle()
    assert lc.get(max_age=45) == 7


def test_the_live_route_answers_at_once_while_a_job_is_still_counting(monkeypatch):
    """the strip's music lane with a song-analysis count that takes seconds:
    the lane comes back right away, without numbers until they're in"""
    import api.background_work as bw
    from core.analysis import worker as aw
    from core.library2 import loudness_worker as lw

    gate = threading.Event()

    class Worker:
        running, paused, waiting, current = True, False, None, None
        stats = {"started": time.time(), "analyzed": 0}

        def __init__(self):
            self._counts = LiveCounts(self._count_now, "test-analysis")

        def _count_now(self):
            gate.wait(5)
            return 10, 0, 100

        status = aw.MusicAnalysisWorker.status
        _count = aw.MusicAnalysisWorker._count

        def enabled(self):
            return True

        def write_mode(self):
            return "new"

    w = Worker()
    monkeypatch.setattr(aw, "get_worker", lambda: w)
    monkeypatch.setattr(lw, "get_worker", lambda: None)
    t = time.monotonic()
    lane = bw.music_lane()
    assert time.monotonic() - t < 0.5, "the strip waited on the count"
    assert lane["jobs"][0]["total"] is None
    gate.set()
    w._counts.settle()
    assert bw.music_lane()["jobs"][0]["total"] == 100
