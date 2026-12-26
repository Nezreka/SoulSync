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
    w._force_run_scopes = {}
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


def _a_day(monkeypatch, passes, *, hours=24):
    """who gets a turn in a day of made-up time: passes that never finish
    (45 minutes a turn) and two hourly runs of 25 minutes"""
    from core import repair_worker as rw
    clock = [100_000.0]
    monkeypatch.setattr(rw.time, "monotonic", lambda: clock[0])
    w, _ = _worker()
    w._force_run_scopes = {}
    w._unfinished = {p: (clock[0] - 4000, None) for p in passes}
    turns = []

    def run(job_id, **_k):
        turns.append(job_id)
        w._unfinished.pop(job_id, None)
        clock[0] += (45 if job_id in passes else 25) * 60
        if job_id in passes:
            w._unfinished[job_id] = (clock[0], None)
    w._run_job = run
    start = timers = clock[0]
    while clock[0] - start < hours * 3600:
        if clock[0] >= timers:
            timers = clock[0] + 3600
            for job_id in ("album_catalogue_backfill", "monitoring_list_reconcile"):
                if job_id not in w._force_run_queue:
                    w._force_run_queue.append(job_id)
                    w._scheduled_runs.add(job_id)
        if w._overdue_pass_first():
            continue
        queued = w._take_queued()
        if queued:
            run(queued[0])
        elif not w._maybe_continue_pass():
            clock[0] += 5
    return turns


def test_three_passes_leave_the_scheduled_runs_every_second_turn(monkeypatch):
    """three passes of 45 minutes: by the time two had their turn the third
    had waited its hour again, so in a day no scheduled run ever started"""
    passes = ["mbid_mismatch_detector", "album_completeness", "album_edition_review"]
    turns = _a_day(monkeypatch, passes)
    for job_id in ("album_catalogue_backfill", "monitoring_list_reconcile", *passes):
        assert turns.count(job_id) >= 6, (job_id, turns)
    # never two passes in a row while a scheduled run waited
    assert not any(a in passes and b in passes for a, b in zip(turns, turns[1:], strict=False)), turns


def test_one_pass_still_gets_its_turns_between_the_scheduled_runs(monkeypatch):
    turns = _a_day(monkeypatch, ["album_completeness"])
    assert turns.count("album_completeness") >= 10
    assert turns.count("monitoring_list_reconcile") >= 10


def test_only_a_person_makes_a_queued_run_an_asked_for_one(monkeypatch):
    """a timer or a job asking for a run that is already waiting must not turn
    it into a Run Now click, and a click is never undone by a timer"""
    w, _ran = _worker()
    w._jobs = {"cache_evictor": object()}
    w._force_run_scopes = {}
    monkeypatch.setattr(w, "_ensure_jobs_loaded", lambda: None, raising=False)
    w.run_job_now("cache_evictor", scheduled=True)
    w.run_job_now("cache_evictor", background=True)
    assert w._scheduled_runs == {"cache_evictor"}
    w.run_job_now("cache_evictor")                  # a click
    w.run_job_now("cache_evictor", scheduled=True)  # and the timer after it
    assert w._scheduled_runs == set()
    w._take_queued()
    w.run_job_now("cache_evictor", background=True)
    w.run_job_now("cache_evictor", scheduled=True)
    assert w._scheduled_runs == {"cache_evictor"}


def test_after_an_overdue_pass_every_run_then_queued_goes_first():
    """three passes due by turns: one is always overdue, and without turn
    about the hourly runs never ran. one queued run per pass was not enough
    (short scoped runs took the slot), nor a 20 min stretch (one daily run
    of 40 min used it up). every run queued when the pass ends goes first"""
    w, ran = _worker()
    long_ago = time.monotonic() - 7200
    w._unfinished = {"mbid_mismatch_detector": (long_ago, None)}
    w._force_run_queue = ["native_enrichment_sweep", "album_catalogue_backfill",
                          "monitoring_list_reconcile"]
    w._scheduled_runs = set(w._force_run_queue)
    assert w._overdue_pass_first() is True        # a pass first
    assert w._overdue_pass_first() is False       # then the queue...
    assert w._take_queued()[0] == "native_enrichment_sweep"
    w._force_run_queue.append("cache_evictor")    # queued since: next round
    w._scheduled_runs.add("cache_evictor")
    assert w._overdue_pass_first() is False       # ...however long it takes
    assert w._take_queued()[0] == "album_catalogue_backfill"
    assert w._overdue_pass_first() is False
    assert w._take_queued()[0] == "monitoring_list_reconcile"
    assert w._overdue_pass_first() is True        # then a pass again
    assert ran == ["mbid_mismatch_detector", "mbid_mismatch_detector"]


def test_a_run_queued_again_does_not_hold_the_pass_twice():
    w, ran = _worker()
    w._unfinished = {"mbid_mismatch_detector": (time.monotonic() - 7200, None)}
    w._force_run_queue = ["monitoring_list_reconcile", "album_catalogue_backfill"]
    w._scheduled_runs = set(w._force_run_queue)
    assert w._overdue_pass_first() is True
    assert w._take_queued()[0] == "monitoring_list_reconcile"
    w._force_run_queue.append("monitoring_list_reconcile")   # its next hour
    w._scheduled_runs.add("monitoring_list_reconcile")
    assert w._take_queued()[0] == "album_catalogue_backfill"
    assert w._overdue_pass_first() is True        # owed are done


def test_an_empty_queue_lets_the_pass_go_on():
    w, ran = _worker()
    w._unfinished = {"mbid_mismatch_detector": (time.monotonic() - 7200, None)}
    w._force_run_queue = ["album_catalogue_backfill"]
    w._scheduled_runs = {"album_catalogue_backfill"}
    assert w._overdue_pass_first() is True
    w._force_run_queue = []
    # nothing waiting: the pass goes on at once
    assert w._overdue_pass_first() is True
    assert ran == ["mbid_mismatch_detector", "mbid_mismatch_detector"]
