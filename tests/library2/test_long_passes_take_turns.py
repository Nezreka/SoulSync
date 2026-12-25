"""a pass that takes days works a turn at a time, gives way to the jobs that
are waiting, and goes on by itself, also after a restart."""

import time
from contextlib import closing

import pytest

from core.library2 import album_changes
from core.library2.album_changes import AlbumChanges
from core.repair_jobs.base import JobContext, JobResult, RepairJob
from core.repair_worker import RepairWorker
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401


def _tags_read(library):
    """an album with a file whose tags were never read is not remembered"""
    with closing(library[0]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET tags_json='{\"title\": \"x\"}'")
        conn.commit()


class _Long(RepairJob):
    job_id = "album_completeness"
    display_name = "Long"
    default_enabled = True
    runs_in_slices = True
    seen = None

    def scan(self, context):
        result = JobResult()
        changes = context.album_changes
        for album_id in sorted(changes._signatures):
            if not changes.wanted(album_id):
                continue
            type(self).seen.append(album_id)
            changes.checked([album_id])
            context.slice_ends = 0.0        # the turn is over
            if context.slice_over():
                result.end_slice()
                return result
        return result


@pytest.fixture(autouse=True)
def _any_size(monkeypatch):
    # turns need the per-album memory, which starts at a library size
    monkeypatch.setattr(album_changes, "CHANGED_ONLY_MIN_FILES", 0)


@pytest.fixture
def worker(library):
    for album in ("One", "Two", "Three"):
        copy(library, album=album)
    _tags_read(library)
    _Long.seen = []
    w = RepairWorker(library[0])
    w._jobs = {"album_completeness": _Long()}
    w._jobs_loaded = True
    w.enabled = True
    return w


def test_each_turn_goes_on_where_the_last_one_ended(worker, monkeypatch):
    monkeypatch.setattr(worker, "_ensure_jobs_loaded", lambda: None)
    monkeypatch.setattr(worker, "retire_vanished_findings", lambda *a, **k: None)
    reads, real = [], album_changes.shared_album_signatures
    monkeypatch.setattr(album_changes, "shared_album_signatures",
                        lambda *a, **k: reads.append(1) or real(*a, **k))
    worker._run_job("album_completeness", forced=True)
    while worker._maybe_continue_pass():
        pass
    assert len(_Long.seen) == 3 == len(set(_Long.seen))
    assert len(reads) == 1 and not worker._unfinished
    with closing(worker.db._get_connection()) as conn:
        assert conn.execute("SELECT last_full_at FROM lib2_job_passes").fetchone()[0]


def test_a_restart_goes_on_with_the_pass(worker, library, monkeypatch):
    monkeypatch.setattr(worker, "_ensure_jobs_loaded", lambda: None)
    worker._run_job("album_completeness", forced=True)
    again = RepairWorker(library[0])
    again._jobs, again.enabled = worker._jobs, True
    monkeypatch.setattr(again, "_ensure_jobs_loaded", lambda: None)
    assert again._maybe_continue_pass() is False      # not in the rush of a start
    assert list(again._unfinished) == ["album_completeness"]
    again._unfinished["album_completeness"] = (time.monotonic(), None)
    assert again._maybe_continue_pass() is True
    assert len(set(_Long.seen)) == 2


def test_albums_left_out_are_judged_when_they_qualify(library):
    copy(library, album="One")
    copy(library, album="Two")
    _tags_read(library)
    first = AlbumChanges(library[0], "album_completeness", {})
    one, two = sorted(first._signatures)
    first.only([one])
    assert first.wanted(one) and not first.wanted(two)
    first.record_run()
    later = AlbumChanges(library[0], "album_completeness", {})
    assert not later.wanted(one) and later.wanted(two)
