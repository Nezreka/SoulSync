"""One 503 from MusicBrainz does not end a library-wide MBID run."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from core.repair_jobs import mbid_mismatch_detector as detector
from core.repair_jobs.base import JobContext
from database.music_database import MusicDatabase
from tests.lib2_seed import track


@pytest.fixture
def db(tmp_path):
    database = MusicDatabase(str(tmp_path / "music.db"))
    with database._get_connection() as conn:
        for i in range(3):
            track(conn, "Artist", "Album", f"Song {i}", path=f"/music/{i}.flac", musicbrainz_id=f"{i}" * 36)
        conn.commit()
    return database


def _scan(db, monkeypatch, failures, waits=(0, 0), stop=None):
    """`failures`: how often each recording id fails before it answers"""
    asked = []

    def lookup(mbid, includes=None, raise_on_error=False):
        asked.append(mbid[0])
        if asked.count(mbid[0]) <= failures.get(mbid[0], 0):
            raise RuntimeError("503 Service Temporarily Unavailable")
        return {"title": f"Song {mbid[0]}", "artist-credit": []}

    monkeypatch.setattr(detector, "SERVER_ISSUE_WAITS", waits)
    monkeypatch.setattr(detector.MbidMismatchDetectorJob, "_scan_album_releases", lambda *a: None)
    context = JobContext(db=db, transfer_folder="/music", config_manager=None,
                         mb_client=SimpleNamespace(get_recording=lookup))
    if stop:
        context.stop_event = stop
    return detector.MbidMismatchDetectorJob().scan(context), asked


def test_a_passing_failure_is_asked_again_and_the_run_completes(db, monkeypatch):
    result, asked = _scan(db, monkeypatch, {"0": 1, "1": 2})
    assert sorted(asked) == ["0", "0", "1", "1", "1", "2"]
    assert not result.stopped_early and result.errors == 0 and result.scanned == 3


def test_a_lasting_outage_still_stops_the_run(db, monkeypatch):
    result, asked = _scan(db, monkeypatch, {"0": 99, "1": 99, "2": 99})
    assert len(asked) == 3 and len(set(asked)) == 1
    assert result.errors == 1 and "retry" in result.stopped_early


def test_a_stop_is_heard_during_the_wait(db, monkeypatch):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    result, asked = _scan(db, monkeypatch, {"0": 99, "1": 99, "2": 99}, waits=(60,), stop=stop)
    assert len(asked) == 1 and result.errors == 0
