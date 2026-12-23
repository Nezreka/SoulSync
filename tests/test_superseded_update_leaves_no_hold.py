"""An update whose ANALYZE ran past the stall watchdog's 300 s was given up
on while it still worked: the watchdog released the scan hold for it, the
update then took the hold back after its post-scan work, and its 'finished'
was ignored as a superseded run's. Nobody released that hold, and the repair
worker (and the lyrics lane waiting on it) sat held for hours."""

import threading

from core import background_pause
from core import database_update_worker as dbw
from core.database_update_worker import DatabaseUpdateWorker, _SCAN_HOLD


def _worker(seen, *, during_analyze=None, current=None):
    w = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
    w.callbacks = {'finished': [], 'error': [], 'progress_updated': [],
                   'phase_changed': [], 'artist_processed': [], 'heartbeat': []}
    w.post_scan_hook = None
    if current is not None:
        w.scan_hold_current = current

    class _Db:
        def refresh_planner_stats(self):
            if during_analyze:
                during_analyze()
    w.database = _Db()
    w.callbacks['finished'].append(lambda *a: seen.append("finished"))
    return w


def _held():
    return background_pause.holders().get(_SCAN_HOLD, 0)


def test_a_run_given_up_on_during_its_analyze_does_not_take_the_hold_back():
    state = {"current": True}

    def watchdog_gives_up():
        # the stall watchdog: the run no longer owns the state, its hold is
        # released for it (here already lent out, so nothing to release)
        state["current"] = False
        background_pause.release(_SCAN_HOLD)

    background_pause.hold(_SCAN_HOLD)          # the run's own hold
    seen = []
    _worker(seen, during_analyze=watchdog_gives_up,
            current=lambda: state["current"])._emit_finished(1, 2, 3, 4, 5)
    # its 'finished' is ignored as a superseded run's: nobody releases
    assert seen == ["finished"]
    assert _held() == 0


def test_a_superseded_run_does_not_release_its_successors_hold():
    background_pause.hold(_SCAN_HOLD)          # the successor's hold
    try:
        _worker([], current=lambda: False)._emit_finished(1, 2, 3, 4, 5)
        assert _held() == 1
    finally:
        background_pause.release(_SCAN_HOLD)
    assert _held() == 0


def test_the_current_run_lends_and_takes_back_as_before():
    seen = []
    background_pause.hold(_SCAN_HOLD)
    try:
        w = _worker(seen, current=lambda: True,
                    during_analyze=lambda: seen.append(("analyze", _held())))
        w._emit_finished(1, 2, 3, 4, 5)
        assert seen == [("analyze", 0), "finished"]
        assert _held() == 1
    finally:
        background_pause.release(_SCAN_HOLD)


def test_the_post_scan_work_keeps_the_heartbeat_going(monkeypatch):
    beats = []
    monkeypatch.setattr(dbw, "heartbeat_sink", lambda: beats.append(1))
    started = threading.Event()

    real_wait = threading.Event.wait

    def fast_wait(self, timeout=None):
        # the ticker waits 30 s between beats: make that instant here
        if timeout == 30:
            started.set()
            return real_wait(self, 0.01)
        return real_wait(self, timeout)

    monkeypatch.setattr(threading.Event, "wait", fast_wait)

    def slow_analyze():
        started.wait(2)
        real_wait(threading.Event(), 0.2)

    _worker([], during_analyze=slow_analyze)._emit_finished(1, 2, 3, 4, 5)
    assert beats, "no heartbeat while the ANALYZE ran"


def test_a_step_that_hangs_is_still_noticed(monkeypatch):
    """the beat after a scan ends after a while: a step that hangs for good
    would otherwise keep the update "running", and every later one refused"""
    beats = []
    monkeypatch.setattr(dbw, "heartbeat_sink", lambda: beats.append(1))
    monkeypatch.setattr(DatabaseUpdateWorker, "FINISH_BEAT_SECONDS", -1)
    real_wait = threading.Event.wait
    waits = []

    def fast_wait(self, timeout=None):
        if timeout == 30:
            waits.append(1)
            return real_wait(self, 0.01)
        return real_wait(self, timeout)

    monkeypatch.setattr(threading.Event, "wait", fast_wait)
    _worker([], during_analyze=lambda: real_wait(threading.Event(), 0.2))._emit_finished(1, 2, 3, 4, 5)
    assert waits and not beats
