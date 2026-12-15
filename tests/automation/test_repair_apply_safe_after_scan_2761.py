"""#2761: a scheduled maintenance job can apply its safe fixes after its scan,
the same rule Fix all safe uses (never a destructive type). off by default;
a bulk fix already running is waited for, never a failure."""

from __future__ import annotations

import threading
import time

from core.automation.handlers.run_repair import auto_run_repair_job
from core.repair_worker import RepairWorker
from tests.automation.test_handlers_maintenance import _build_deps


def _recorder():
    calls = []

    def run(job_id, **kw):
        calls.append((job_id, kw))
        return True
    return calls, run


def test_the_option_asks_for_the_safe_fixes_and_is_off_by_default():
    calls, run = _recorder()
    auto_run_repair_job({'job_id': 'missing_cover_art'}, _build_deps(run_repair_job_now=run))
    auto_run_repair_job({'job_id': 'missing_cover_art', 'apply_safe_fixes': True},
                        _build_deps(run_repair_job_now=run))
    assert calls == [('missing_cover_art', {'respect_enabled': True}),
                     ('missing_cover_art', {'respect_enabled': True, 'then_fix_safe': True})]


def _worker(answers):
    w = RepairWorker.__new__(RepairWorker)
    asked = []

    def start_bulk_fix(**kw):
        asked.append(kw)
        return answers.pop(0)
    w.start_bulk_fix = start_bulk_fix
    w._sleep_or_stop = lambda s: False
    return w, asked


def _wait(asked, n):
    for _ in range(200):
        if len(asked) >= n:
            return
        time.sleep(0.01)


def test_it_waits_for_a_running_bulk_fix_then_applies_only_safe_ones():
    w, asked = _worker([{'started': False, 'already_running': True},
                        {'started': True, 'total': 28}])
    w._apply_safe_after_scan('missing_cover_art', wait_seconds=0)
    _wait(asked, 2)
    assert asked == [{'job_id': 'missing_cover_art', 'safe_only': True}] * 2


def test_the_flag_is_one_run_only():
    w = RepairWorker.__new__(RepairWorker)
    w._force_run_lock = threading.Lock()
    w._force_run_queue, w._force_run_scopes, w._background_runs = [], {}, set()
    w._fix_safe_after = set()
    w._jobs = {'missing_cover_art': object()}
    w._ensure_jobs_loaded = lambda: None
    assert w.run_job_now('missing_cover_art', then_fix_safe=True)
    assert w._fix_safe_after == {'missing_cover_art'}
    assert w.run_job_now('dead_file_cleaner') is False   # unknown job: nothing flagged
    assert w._fix_safe_after == {'missing_cover_art'}
