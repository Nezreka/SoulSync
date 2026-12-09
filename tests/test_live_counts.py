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


def test_counts_far_too_old_are_not_shown():
    """the bell opened after a long quiet spell: no numbers (and no eta made
    from them) until the fresh ones are in"""
    now = [0.0]
    gate = threading.Event()
    gate.set()
    lc = LiveCounts(lambda: (gate.wait(5), 5)[1], "t", clock=lambda: now[0])
    lc.get(max_age=45)
    lc.settle()
    now[0] += 45 * 11
    gate.clear()
    assert lc.get(max_age=45) is None
    gate.set()
    lc.settle()
    assert lc.get(max_age=45) == 5


def test_a_late_background_count_never_covers_newer_exact_counts():
    now = [0.0]
    gate = threading.Event()
    vals = iter(["old", "exact"])
    lc = LiveCounts(lambda: (gate.wait(5), next(vals))[1], "t", clock=lambda: now[0])
    lc.get(max_age=45)                         # background count starts at 0
    now[0] = 1.0
    gate.set()
    # an exact ask started after it, so it wins even if the old one lands last
    lc._compute = lambda: "exact"
    assert lc.get(0) == "exact"
    lc._store("old", 0.0)                      # the old count landing late
    assert lc.get(max_age=45) == "exact"
    lc.settle()


def test_a_wedged_count_doesnt_block_the_next_one_forever():
    from core.background_work import live_counts as LC
    now = [0.0]
    hang, calls = threading.Event(), []
    lc = LiveCounts(lambda: (calls.append(1), hang.wait(5), 1)[2], "t", clock=lambda: now[0])
    lc.get(max_age=45)
    now[0] += 60
    lc.get(max_age=45)
    assert len(calls) == 1                     # still counting: not twice
    now[0] += LC.WEDGED_SECONDS + 1
    lc.get(max_age=45)
    time.sleep(0.2)
    assert len(calls) == 2                     # taken as wedged: a new one
    hang.set()
    lc.settle()


def test_a_long_count_isnt_stale_the_moment_it_lands():
    """a count that took a minute is as old as when it landed, so the next
    ask doesn't start another straight away"""
    now = [0.0]
    calls = []

    def compute():
        calls.append(1)
        now[0] += 60                           # the count itself took a minute
        return len(calls)
    lc = LiveCounts(compute, "t", clock=lambda: now[0])
    lc.get(max_age=45)
    lc.settle()
    now[0] += 1
    assert lc.get(max_age=45) == 1
    lc.settle()
    assert len(calls) == 1


def test_a_replaced_wedged_count_doesnt_clear_the_one_after_it():
    from core.background_work import live_counts as LC
    now = [0.0]
    first, second, calls = threading.Event(), threading.Event(), []

    def compute():
        calls.append(1)
        (first if len(calls) == 1 else second).wait(5)
        return len(calls)
    lc = LiveCounts(compute, "t", clock=lambda: now[0])
    lc.get(max_age=45)                         # run 1 starts and hangs
    now[0] += LC.WEDGED_SECONDS + 1
    lc.get(max_age=45)                         # taken as wedged: run 2 starts
    time.sleep(0.2)
    first.set()                                # the wedged one finally ends
    time.sleep(0.2)
    lc.get(max_age=45)                         # run 2 still counting: no third
    time.sleep(0.2)
    assert len(calls) == 2
    second.set()
    lc.settle()


def test_settle_is_safe_when_no_count_ever_started(monkeypatch):
    from core.background_work import live_counts as LC

    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    lc = LiveCounts(lambda: 3, "t")
    monkeypatch.setattr(LC.threading, "Thread", NoThread)
    lc.get(max_age=45)
    monkeypatch.undo()
    lc.settle()                                # nothing to wait for, no error


def test_a_thread_that_wont_start_doesnt_stop_later_counts(monkeypatch):
    from core.background_work import live_counts as LC

    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")
    lc = LiveCounts(lambda: 3, "t")
    monkeypatch.setattr(LC.threading, "Thread", NoThread)
    assert lc.get(max_age=45) is None
    monkeypatch.undo()
    lc.get(max_age=45)
    lc.settle()
    assert lc.get(max_age=45) == 3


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
        running, paused, waiting = True, False, None
        current = {"track_id": 0}   # working (no song to look up)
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
