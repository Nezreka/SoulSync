"""A second lane of the repair worker, for a job that mostly waits.

The worker runs one job at a time, so a job that asks a web service about
every song kept the disk and database jobs waiting for days while it used
next to nothing itself. A job that says so (``RepairJob.runs_beside``) runs
here instead, next to whatever the worker is doing.

It is the same worker in every other respect: one queue, one set of switches,
the same run and the same history. Only what describes the running job is its
own. It stands still when the worker does (a library scan, a sync, the switch
turned off) and while the worker runs a job that moves or rewrites files.
"""

from __future__ import annotations

import threading

from core.repair_worker import RepairWorker
from utils.logging_config import get_logger

logger = get_logger("repair_worker")


class SideLane(RepairWorker):
    # nothing here waits for its turn; it only ends one to be seen in the history
    SLICE_SECONDS = 6 * 3600

    def __init__(self, main: RepairWorker):
        # not RepairWorker's: whatever is not set here is the main worker's
        self._main = main
        self._current_job_id = None
        self._current_job_name = None
        self._current_job_started = None
        self._current_progress = {'scanned': 0, 'total': 0, 'percent': 0}
        self._cancel_current_job = threading.Event()
        self._lock_retries = {}
        self._unfinished = {}
        self._unfinished_loaded = False
        self._release_pairs = None
        self._moving = (None, False)
        self._side_lane = None
        self.thread = None

    def __getattr__(self, name):
        # only asked for what this object does not have
        if name == '_main':
            raise AttributeError(name)
        return getattr(self._main, name)

    @property
    def enabled(self):
        return self._main.enabled

    @enabled.setter
    def enabled(self, value):
        self._main.enabled = value

    @property
    def should_stop(self):
        return self._main.should_stop

    @property
    def _held(self):
        return self._main._held or self._files_are_moving()

    def _files_are_moving(self) -> bool:
        job_id = self._main._current_job_id
        if job_id is None:
            return False
        run = (job_id, getattr(self._main, '_current_job_started', None))
        if self._moving[0] != run:
            job = self._main._jobs.get(job_id)
            self._moving = (run, bool(getattr(job, 'writes_library_files', False)
                                      and self._main._job_runs_live(job)))
        return self._moving[1]

    def _mine(self, job_id: str) -> bool:
        return self._main.runs_beside(job_id)

    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True, name="repair-side-lane")
        self.thread.start()

    def _run(self):
        while not self._stop_event.is_set():
            try:
                # (the main thread loads the jobs)
                if self._main._jobs and not self._held:
                    queued = self._take_queued()
                    if queued:
                        job_id, background, run_scope = queued
                        self._run_job(job_id, forced=True, background=background, run_scope=run_scope)
                        continue
                    if self._maybe_continue_pass():
                        continue
                if self._sleep_or_stop(5):
                    break
            except Exception as e:  # noqa: BLE001 - the lane outlives a failed job
                logger.error("Error in the repair worker's side lane: %s", e, exc_info=True)
                self._current_job_id = None
                self._current_job_name = None
                if self._sleep_or_stop(30):
                    break
