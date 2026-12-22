"""another copy of a song you have: found by itself or picked by hand, it takes
the old file's place, and is never a file the song already came from."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask, g

from core.library import redownload as rd
from database.music_database import MusicDatabase
from tests import lib2_seed

SONG = {"name": "Song", "artist": "Artist"}


@pytest.fixture()
def start(tmp_path, monkeypatch):
    """start(body) over a library with one song. .tid .batches .tasks .submitted"""
    path = str(tmp_path / "m.db")
    db = MusicDatabase(path)
    conn = lib2_seed.row_conn(path)
    tid = lib2_seed.track(conn, "Artist", "Album", "Song", path="/music/Song.flac")
    conn.commit()
    conn.close()
    run = SimpleNamespace(tid=tid, db=db, batches={}, tasks={}, submitted=[])
    monkeypatch.setattr(rd, "download_batches", run.batches)
    monkeypatch.setattr(rd, "download_tasks", run.tasks)
    monkeypatch.setattr("core.downloads.cancel.download_tasks", run.tasks)
    monkeypatch.setattr(rd, "get_database", lambda: db)
    monkeypatch.setattr(rd, "_resolve_library_file_path", lambda p: p)
    monkeypatch.setattr(rd, "download_monitor", Mock())
    monkeypatch.setattr(rd, "_download_track_worker", "the worker")
    monkeypatch.setattr(rd, "missing_download_executor",
                        SimpleNamespace(submit=lambda *a: run.submitted.append(a)))
    app = Flask(__name__)

    def post(body, profile=1):
        with app.test_request_context(json=body):
            g.profile_id, g.is_admin = profile, profile == 1
            got = rd.redownload_start(tid)
        return got if isinstance(got, tuple) else (got, 200)
    run.post = post
    return run


def test_the_worker_looks_for_it_and_never_takes_the_one_you_have(start):
    for user, name in (("peer", "a/Song.flac"), ("tidal", "77||Song")):
        start.db.record_track_download(file_path="/music/Song.flac", source_service=user, source_username=user,
                                       source_filename=name, track_title="Song", track_artist="Artist")
    got, status = start.post({"auto": True, "metadata": SONG})
    answer = got.get_json()
    assert (status, answer["success"]) == (200, True)
    task, batch = start.tasks[answer["task_id"]], start.batches[answer["batch_id"]]
    assert start.submitted == [("the worker", answer["task_id"], answer["batch_id"])]
    assert task["used_sources"] == {"peer_a/Song.flac", "tidal_77||Song"}
    # nobody looked at it, so it's checked like any download
    assert task["_user_manual_pick"] is False
    assert task["_redownload_context"]["old_file_path"] == "/music/Song.flac"
    assert (batch["force_replace"], batch["force_download_all"]) == (True, True)
    # nothing found: the library still has the song, so it isn't wished for
    assert batch["requeue_failed_to_wishlist"] is False


def test_it_is_judged_by_the_songs_own_quality_profile(start, monkeypatch):
    monkeypatch.setattr("core.quality.selection.profile_id_for_library_track",
                        lambda _db, track_id, explicit=None: 40 + track_id)
    answer = start.post({"auto": True, "metadata": SONG})[0].get_json()
    assert start.tasks[answer["task_id"]]["track_info"]["quality_profile_id"] == 40 + start.tid


def test_a_file_you_picked_is_still_that_file(start):
    pick = {"username": "peer", "filename": "Song.flac"}
    answer = start.post({"metadata": SONG, "candidate": pick})[0].get_json()
    task, batch = start.tasks[answer["task_id"]], start.batches[answer["batch_id"]]
    assert task["_user_manual_pick"] is True and task["used_sources"] == set()
    assert (batch["force_replace"], batch["force_download_all"]) == (True, False)
    assert batch["requeue_failed_to_wishlist"] is True
    assert start.submitted[0][0] != "the worker"
    # keeping the old file is keeping it
    task["status"] = "completed"
    answer = start.post({"metadata": SONG, "candidate": pick, "delete_old_file": False})[0].get_json()
    assert start.batches[answer["batch_id"]]["force_replace"] is False


@pytest.mark.parametrize("body", [{"metadata": SONG}, {"auto": "yes", "metadata": SONG}, {"auto": True}])
def test_it_needs_a_file_or_a_song_to_look_for(start, body):
    got, status = start.post(body)
    assert status == 400 and start.tasks == {}


PICK = {"metadata": SONG, "candidate": {"username": "peer", "filename": "Song.flac"}}


@pytest.mark.parametrize("body", [PICK, {"auto": True, "metadata": SONG}])
def test_only_an_admin_replaces_a_song_of_the_shared_library(start, body):
    got, status = start.post(body, profile=7)
    assert status == 403
    assert got.get_json()["error"] == "Only an admin can replace a song in the shared library"
    assert (start.tasks, start.batches, start.submitted) == ({}, {}, [])
    # another copy beside the old one takes nothing away
    assert start.post({**body, "delete_old_file": False}, profile=7)[1] == 200


def test_a_library_of_your_own_is_yours_to_change(start, monkeypatch):
    monkeypatch.setattr("core.library2.sql_util.owner_clause", lambda column: "")
    with start.db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET owner_profile_id = 7")
        conn.commit()
    assert start.post(PICK, profile=7)[1] == 200
    assert start.post(PICK, profile=8)[1] == 403


@pytest.mark.parametrize("status, again", [
    ("queued", 409), ("downloading", 409), ("failed", 200), ("cancelled", 200), ("completed", 200)])
def test_one_at_a_time(start, status, again):
    """a second one took over the first one's batch, and nobody followed that any more"""
    first = start.post(PICK)[0].get_json()
    start.tasks[first["task_id"]]["status"] = status
    before = start.batches[first["batch_id"]]
    got, code = start.post(PICK)
    assert code == again
    assert (start.batches[first["batch_id"]] is before) is (again == 409)
    assert len(start.submitted) == (1 if again == 409 else 2)
    if again == 409:
        assert "already being replaced" in got.get_json()["error"]
