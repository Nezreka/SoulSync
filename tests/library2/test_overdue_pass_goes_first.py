"""The hourly scheduled runs (catalogue backfill, wishlist reconcile) took
15-40 minutes each while musicbrainz shed load, so the run queue was never
empty and the long passes, which only went on when it was, got no turn for
hours. A pass kept waiting an hour now goes before the scheduled runs."""

import threading
import time

from core.repair_worker import RepairWorker


def _worker():
    w = RepairWorker.__new__(RepairWorker)
    w.enabled = True
    w._held = False
    w.db = object()
    w._unfinished_loaded = True
    w._unfinished = {}
    w._force_run_lock = threading.Lock()
    w._force_run_queue = []
    w._background_runs = set()
    w._scheduled_runs = set()
    w._side_lane = None
    ran = []
    w._run_job = lambda job_id, **k: ran.append(job_id)
    w.get_job_config = lambda job_id: {"enabled": True}
    return w, ran


def test_a_pass_due_for_an_hour_goes_before_the_scheduled_runs():
    w, ran = _worker()
    w._unfinished = {"album_completeness": (time.monotonic() - 3700, None)}
    w._force_run_queue = ["album_catalogue_backfill", "monitoring_list_reconcile"]
    w._background_runs = {"album_catalogue_backfill", "monitoring_list_reconcile"}
    assert w._overdue_pass_first() is True
    assert ran == ["album_completeness"]
    assert w._force_run_queue == ["album_catalogue_backfill", "monitoring_list_reconcile"]


def test_a_pass_due_for_less_than_an_hour_waits_its_turn():
    w, ran = _worker()
    w._unfinished = {"album_completeness": (time.monotonic() - 600, None)}
    w._force_run_queue = ["monitoring_list_reconcile"]
    w._background_runs = {"monitoring_list_reconcile"}
    assert w._overdue_pass_first() is False
    assert ran == []


def test_a_run_someone_asked_for_still_goes_first():
    w, ran = _worker()
    w._unfinished = {"album_completeness": (time.monotonic() - 7200, None)}
    w._force_run_queue = ["dead_file_cleaner"]          # a Run Now click
    assert w._overdue_pass_first() is False
    assert ran == []


def test_a_held_or_paused_worker_starts_nothing():
    w, ran = _worker()
    w._unfinished = {"album_completeness": (time.monotonic() - 7200, None)}
    w._held = True
    assert w._overdue_pass_first() is False
    w._held, w.enabled = False, False
    assert w._overdue_pass_first() is False
    assert ran == []


def test_runs_an_automation_timer_queued_do_not_count_as_asked_for():
    """the timers queue through run_repair_job_now, not as background runs:
    taken for Run Now clicks, they kept the pass waiting all morning"""
    w, ran = _worker()
    w._unfinished = {"mbid_mismatch_detector": (time.monotonic() - 7200, None)}
    w._force_run_queue = ["cache_evictor", "album_catalogue_backfill"]
    w._scheduled_runs = {"cache_evictor", "album_catalogue_backfill"}
    assert w._overdue_pass_first() is True
    assert ran == ["mbid_mismatch_detector"]


def test_run_job_now_marks_a_scheduled_run_and_a_click_unmarks_it(monkeypatch):
    w, _ran = _worker()
    w._jobs = {"cache_evictor": object()}
    w._force_run_scopes = {}
    monkeypatch.setattr(w, "_ensure_jobs_loaded", lambda: None, raising=False)
    assert w.run_job_now("cache_evictor", scheduled=True)
    assert w._scheduled_runs == {"cache_evictor"}
    assert w.run_job_now("cache_evictor")          # someone clicked Run Now
    assert w._scheduled_runs == set()
