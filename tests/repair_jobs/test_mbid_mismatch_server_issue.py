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


def _scan(db, monkeypatch, failures, waits=(0, 0), stop=None, changes=None):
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
    context.album_changes = changes
    return detector.MbidMismatchDetectorJob().scan(context), asked


def test_a_passing_failure_is_asked_again_and_the_run_completes(db, monkeypatch):
    result, asked = _scan(db, monkeypatch, {"0": 1, "1": 2})
    assert sorted(asked) == ["0", "0", "1", "1", "1", "2"]
    assert not result.stopped_early and result.errors == 0 and result.scanned == 3


def test_a_lasting_outage_still_stops_the_run(db, monkeypatch):
    monkeypatch.setattr(detector, "UNANSWERED_IN_A_ROW", 2)
    result, asked = _scan(db, monkeypatch, {"0": 99, "1": 99, "2": 99})
    assert len(asked) == 6 and sorted(set(asked)) == ["0", "1"]   # "2" never asked
    assert result.errors == 2 and "retry" in result.stopped_early


def test_one_recording_never_answered_is_passed_over(db, monkeypatch):
    """every turn stopped at the same unanswered track and the next walked
    the same chunk to it again: no progress for hours"""
    result, asked = _scan(db, monkeypatch, {"0": 99})
    assert asked.count("0") == 3 and "1" in asked and "2" in asked
    assert result.errors == 1 and result.scanned == 3
    # it went through the library: the worker starts a run that "stopped
    # early" again every half hour
    assert not result.stopped_early


def test_the_next_run_looks_at_the_album_passed_over_again(db, monkeypatch):
    """the pass counts as done, the album without an answer as not looked at"""
    from core.library2.album_changes import AlbumChanges
    with db._get_connection() as conn:
        track(conn, "Artist", "Other", "Song 7", path="/music/7.flac", musicbrainz_id="7" * 36)
        conn.commit()
        albums = dict(conn.execute("SELECT title, id FROM lib2_albums").fetchall())
    monkeypatch.setattr("core.library2.album_changes.album_signatures",
                        lambda conn, **kw: {a: b"same" for a in albums.values()})
    changes = AlbumChanges(db, "mbid_mismatch_detector")
    result, _asked = _scan(db, monkeypatch, {"1": 99}, changes=changes)
    assert not result.stopped_early and changes.wanted(albums["Other"])
    # the rest of this pass, after a turn, does without it as well
    assert changes.left()._wanted == set()
    changes.record_run()
    again = AlbumChanges(db, "mbid_mismatch_detector")
    assert again.reason == "changed albums only" and again._wanted == {albums["Album"]}


def test_ids_a_mirror_does_not_have_do_not_start_the_run_again(db, monkeypatch):
    from core.library2 import mb_recordings

    def not_there(*a, **k):
        raise mb_recordings.NoAnswer("The recording id is not on the configured mirror; ask again later.")
    monkeypatch.setattr(mb_recordings, "recording_answer", not_there)
    result, _asked = _scan(db, monkeypatch, {})
    assert result.errors == 3 and result.scanned == 3 and not result.stopped_early


def test_a_stop_is_heard_during_the_wait(db, monkeypatch):
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    result, asked = _scan(db, monkeypatch, {"0": 99, "1": 99, "2": 99}, waits=(60,), stop=stop)
    assert len(asked) == 1 and result.errors == 0


def test_a_turn_ends_between_tracks_not_at_the_end_of_the_chunk(db, monkeypatch):
    """with MusicBrainz shedding load each track took seconds, and the turn
    was only looked at after the whole chunk: a 45-minute turn ran for hours
    with the other jobs queued behind it"""
    asked = []

    def lookup(mbid, includes=None, raise_on_error=False):
        asked.append(mbid[0])
        return {"title": f"Song {mbid[0]}", "artist-credit": []}

    monkeypatch.setattr(detector.MbidMismatchDetectorJob, "_scan_album_releases", lambda *a: None)
    context = JobContext(db=db, transfer_folder="/music", config_manager=None,
                         mb_client=SimpleNamespace(get_recording=lookup))
    context.slice_ends = 0.0
    context.slice_over = lambda: bool(asked)     # the turn is over once a track was asked
    result = detector.MbidMismatchDetectorJob().scan(context)
    assert asked == ["0"]
    assert result.unfinished and "Turn over" in result.stopped_early
    assert result.errors == 0
