"""the update pauses the repair and loudness workers for its database
writes; that hold also covered the reconciles and the ANALYZE run after the
scan (5-15 minutes on a 1.2M-file library, after every hourly update), so a
repair job sat still for a quarter of every hour."""

from core import background_pause
from core.database_update_worker import DatabaseUpdateWorker, _SCAN_HOLD


def _worker(seen):
    w = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
    w.callbacks = {'finished': [], 'error': [], 'progress_updated': [],
                   'phase_changed': [], 'artist_processed': []}
    w.post_scan_hook = lambda _w: seen.append(("hook", background_pause.holders().get(_SCAN_HOLD, 0)))

    class _Db:
        def refresh_planner_stats(self):
            seen.append(("analyze", background_pause.holders().get(_SCAN_HOLD, 0)))
    w.database = _Db()
    w.callbacks['finished'].append(
        lambda *a: seen.append(("finished", background_pause.holders().get(_SCAN_HOLD, 0))))
    return w


def test_post_scan_work_runs_without_the_hold_and_finished_has_it_back():
    seen = []
    background_pause.hold(_SCAN_HOLD)
    try:
        _worker(seen)._emit_finished(1, 2, 3, 4, 5)
    finally:
        background_pause.release(_SCAN_HOLD)
    assert seen == [("hook", 0), ("analyze", 0), ("finished", 1)]
    assert background_pause.holders().get(_SCAN_HOLD, 0) == 0


def test_without_a_hold_nothing_is_taken():
    seen = []
    _worker(seen)._emit_finished(1, 2, 3, 4, 5)
    assert seen == [("hook", 0), ("analyze", 0), ("finished", 0)]
