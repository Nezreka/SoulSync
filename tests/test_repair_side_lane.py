"""a job that mostly waits for a service runs next to the others: one queue,
the same switches, and never while files are being moved."""

import threading
import time

import pytest

from core.repair_jobs.base import JobResult, RepairJob
from core.repair_jobs.missing_lyrics import MissingLyricsJob
from core.repair_worker import RepairWorker
from database.music_database import MusicDatabase


def _until(check, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class _Job(RepairJob):
    default_enabled = True

    def __init__(self, job_id, beside=False, **flags):
        self.job_id = self.display_name = job_id
        self.beside, self.go, self.steps, self.runs = beside, threading.Event(), 0, 0
        for name, value in flags.items():
            setattr(self, name, value)

    def runs_beside(self, settings):
        return self.beside

    def scan(self, context):
        self.runs += 1
        result = JobResult()
        while not self.go.is_set():
            if context.check_stop() or context.wait_if_paused():
                break
            self.steps += 1
            context.update_progress(self.steps, 1000)
            time.sleep(0.01)
        return result


class _Config:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture
def worker(tmp_path, monkeypatch):
    w = RepairWorker(MusicDatabase(str(tmp_path / "music.db")))
    w._config_manager = _Config()
    w.enabled = True
    w._jobs = {"disk": _Job("disk"), "disk2": _Job("disk2"), "ask": _Job("ask", beside=True),
               "move": _Job("move", writes_library_files=True, default_settings={"dry_run": False})}
    for name in ("retire_vanished_findings", "_maybe_fill_tags", "_maybe_queue_findings_followups"):
        monkeypatch.setattr(w, name, lambda *a, **k: None)
    monkeypatch.setattr(w, "library_visibility_preflight", lambda: (True, ""))
    monkeypatch.setattr(RepairWorker, "_sleep_or_stop",
                        lambda self, _s, step=0.02: self._stop_event.wait(0.02))
    w.start()
    yield w
    for job in w._jobs.values():
        job.go.set()
    w.stop()
    assert not w.thread.is_alive() and not w._side_lane.thread.is_alive()


def _running(worker):
    return [j["job_id"] for j in worker.get_stats()["running_jobs"]]


def test_the_waiting_job_runs_next_to_the_others(worker):
    for job_id in ("ask", "disk", "disk2"):
        worker.run_job_now(job_id)
    assert _until(lambda: _running(worker) == ["disk", "ask"])
    stats = worker.get_stats()
    assert stats["current_job"]["job_id"] == "disk" and not stats["idle"]
    assert {j["job_id"] for j in worker.get_all_job_info() if j["is_running"]} == {"disk", "ask"}
    time.sleep(0.2)
    assert worker._jobs["disk2"].runs == 0          # the rest still one at a time
    worker._jobs["disk"].go.set()
    assert _until(lambda: _running(worker) == ["disk2", "ask"])
    assert worker._jobs["ask"].runs == 1


def test_each_is_stopped_by_itself(worker):
    worker.run_job_now("ask")
    worker.run_job_now("disk")
    assert _until(lambda: len(_running(worker)) == 2)
    assert worker.stop_current_job("ask")["was_running"]
    assert _until(lambda: _running(worker) == ["disk"])
    assert worker._get_last_run("ask")["status"] == "cancelled"
    worker.run_job_now("ask")
    assert _until(lambda: len(_running(worker)) == 2)
    worker.stop_current_job("disk")
    assert _until(lambda: _running(worker) == ["ask"])
    assert worker.get_stats()["current_job"]["job_id"] == "ask"


def _stands_still(job):
    time.sleep(0.5)         # a pause is seen within a step
    before = job.steps
    time.sleep(0.3)
    return job.steps == before


def test_a_library_scan_pauses_both(worker):
    worker.run_job_now("ask")
    worker.run_job_now("disk")
    assert _until(lambda: len(_running(worker)) == 2)
    worker.hold_for_foreground()
    assert _stands_still(worker._jobs["ask"]) and _stands_still(worker._jobs["disk"])
    worker.release_foreground()
    steps = worker._jobs["ask"].steps
    assert _until(lambda: worker._jobs["ask"].steps > steps)


def test_it_waits_while_files_are_moved(worker):
    worker.run_job_now("ask")
    assert _until(lambda: worker._jobs["ask"].steps > 3)
    worker.run_job_now("move")
    assert _until(lambda: "move" in _running(worker))
    assert _stands_still(worker._jobs["ask"])
    worker._jobs["move"].go.set()
    steps = worker._jobs["ask"].steps
    assert _until(lambda: worker._jobs["ask"].steps > steps)


def test_only_direct_lyrics_run_beside():
    job = MissingLyricsJob()
    assert job.runs_beside({"save_directly": True})
    assert not job.runs_beside({"save_directly": False}) and not job.runs_beside({})
    assert not RepairJob.runs_beside(job, {"save_directly": True})
