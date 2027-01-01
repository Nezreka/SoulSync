"""A whole-library AcoustID pass works a turn at a time: when the turn runs out
it saves its checkpoint and ends the slice, and the next turn carries on from
there. A scoped run (listed files) is never cut into turns."""
from __future__ import annotations

import time
import pytest

from core.repair_jobs.acoustid_scanner import AcoustIDScannerJob
from tests.test_acoustid_scanner import _make_context


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr("core.acoustid_verification._resolve_expected_artist_aliases",
                        lambda name: [])


class _Config:
    def __init__(self):
        self.values = {"features.library_v2": True}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def _setup(tmp_path, monkeypatch, n=6):
    job = AcoustIDScannerJob()
    context = _make_context([(i, f"T{i}", "Artist", str(tmp_path / f"t{i}.flac"), i, "Album", 240000)
                             for i in range(1, n + 1)], tmp_path)
    context.config_manager = _Config()
    context.scope = None
    monkeypatch.setattr(job, "_resolve_path", lambda file_path, _context: file_path)
    seen = []

    def fake_scan_file(fpath, track_id, *args, **kwargs):
        seen.append(track_id)
        if len(seen) == 3:          # the turn runs out after the third track
            context.slice_ends = time.monotonic() - 1

    monkeypatch.setattr(job, "_scan_file", fake_scan_file)
    monkeypatch.setattr(job, "_test_key", lambda *a, **k: True, raising=False)
    return job, context, seen


def test_turn_over_saves_and_the_next_turn_goes_on(tmp_path, monkeypatch):
    job, context, seen = _setup(tmp_path, monkeypatch)
    context.slice_ends = time.monotonic() + 3600
    context.slice_over = lambda: context.slice_ends is not None and time.monotonic() >= context.slice_ends

    first = job.scan(context)
    assert first.unfinished and seen == ["lib2:1", "lib2:2", "lib2:3"]
    assert context.config_manager.values["repair.jobs.acoustid_scanner.checkpoint_id"] == "lib2:3"

    context.slice_ends = time.monotonic() + 3600
    seen.clear()
    second = job.scan(context)
    assert not second.unfinished
    assert seen[0] == "lib2:4"


def test_a_listed_files_run_is_never_cut(tmp_path, monkeypatch):
    job, context, seen = _setup(tmp_path, monkeypatch)
    context.scope = {"file_paths": [str(tmp_path / f"t{i}.flac") for i in range(1, 7)]}
    context.slice_ends = time.monotonic() + 3600
    context.slice_over = lambda: context.slice_ends is not None and time.monotonic() >= context.slice_ends

    result = job.scan(context)
    assert not result.unfinished and len(seen) == 6


def test_the_job_takes_turns():
    assert AcoustIDScannerJob.resumes_by_itself is True


def test_a_pass_cut_by_a_restart_gets_its_turn_back(tmp_path):
    import sqlite3
    import threading
    from types import SimpleNamespace
    from core.repair_worker import RepairWorker
    worker = RepairWorker.__new__(RepairWorker)
    db_path = tmp_path / "w.db"
    worker.db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(db_path))
    worker._jobs = {'acoustid_scanner': AcoustIDScannerJob()}
    worker._unfinished = {}
    worker._config_manager = SimpleNamespace(get=lambda key, default=None: (
        "lib2:500" if key == 'repair.jobs.acoustid_scanner.checkpoint_id' else default))
    worker._lock = threading.Lock()
    worker._load_unfinished_passes()
    assert 'acoustid_scanner' in worker._unfinished
    worker._unfinished = {}
    worker._config_manager = SimpleNamespace(get=lambda key, default=None: default)
    worker._load_unfinished_passes()
    assert worker._unfinished == {}


def test_after_a_restart_the_pass_that_waited_longest_goes_first(tmp_path):
    import sqlite3
    import threading
    from types import SimpleNamespace
    from core.repair_worker import RepairWorker
    db_path = tmp_path / "w.db"
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE TABLE lib2_job_passes (job_id TEXT, pass_started_at TEXT, last_full_at TEXT)")
    conn.executemany("INSERT INTO lib2_job_passes VALUES (?, '2026-12-27 10:00:00', NULL)",
                     [('mbid_mismatch_detector',), ('album_completeness',)])
    conn.execute("CREATE TABLE repair_job_runs (job_id TEXT, started_at TEXT)")
    conn.executemany("INSERT INTO repair_job_runs VALUES (?, ?)", [
        ('mbid_mismatch_detector', '2026-12-27 20:48:42'),
        ('album_completeness', '2026-12-27 21:52:57'),
        ('acoustid_scanner', '2026-12-27 19:42:04')])
    conn.commit()
    conn.close()
    worker = RepairWorker.__new__(RepairWorker)
    worker.db = SimpleNamespace(_get_connection=lambda: sqlite3.connect(db_path))
    sliced = SimpleNamespace(runs_in_slices=True)
    worker._jobs = {'mbid_mismatch_detector': sliced, 'album_completeness': sliced,
                    'acoustid_scanner': AcoustIDScannerJob()}
    worker._unfinished = {}
    worker._config_manager = SimpleNamespace(get=lambda key, default=None: (
        "lib2:500" if key == 'repair.jobs.acoustid_scanner.checkpoint_id' else default))
    worker._lock = threading.Lock()
    worker._load_unfinished_passes()
    assert list(worker._unfinished) == ['acoustid_scanner', 'mbid_mismatch_detector', 'album_completeness']
