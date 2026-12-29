"""#3159 (SeadogsBooty): folders finished before "clear finished folders" was
switched on kept their music in the import folder: 934 files on one server.
going over them again may only ever take a file the library provably has."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import types

import pytest

import web_server
from core.auto_import_worker import AutoImportWorker
from core.imports import finished_cleanup as fc
from tests.imports.test_approve_over_copy_3040 import _in_library, home, lib  # noqa: F401
from tests.library2.test_two_libraries_upgrade import _tone

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")

ISRC = "USABC2500001"
LAME = ("-c:a", "libmp3lame", "-b:a", "128k")
REAL_THREAD = threading.Thread


@pytest.fixture
def left(home, monkeypatch):  # noqa: F811
    """an import folder with "B" by "A" in it, imported long ago"""
    staging = home.tmp / "Staging"
    staging.mkdir()
    settings = {"soulseek.download_path": str(home.tmp / "downloads"), "soulseek.transfer_path": home.lib.shared}
    config = types.SimpleNamespace(get=lambda key, default=None: settings.get(key, default),
                                   get_active_media_server=lambda: "soulsync")
    monkeypatch.setattr("core.quality.selection.load_profile_by_id", lambda _id: {})
    worker = AutoImportWorker(home.db, staging_path=str(staging), config_manager=config)
    with home.db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET isrc=?, track_number=1 WHERE id=?", (ISRC, home.track))
        conn.commit()

    def staged(name="01 - One.mp3", *args, folder="B", isrc=ISRC):
        path = str(staging / folder / name)
        _tone(path, *(args or (LAME if name.endswith(".mp3") else ())),
              *(("-metadata", f"{'TSRC' if name.endswith('.mp3') else 'ISRC'}={isrc}") if isrc else ()))
        return path

    def record(status="completed", folder="B", matches=(), **over):
        row = {"folder_name": folder, "folder_path": str(staging / folder), "folder_hash": "long ago",
               "status": status, "album_name": "B", "artist_name": "A",
               "match_data": json.dumps({"matches": list(matches), "unmatched_files": []}), **over}
        with home.db._get_connection() as conn:
            conn.execute(f"INSERT INTO auto_import_history({','.join(row)}) VALUES({','.join('?' * len(row))})",
                         tuple(row.values()))
            conn.commit()

    def sql(statement, *params):
        with home.db._get_connection() as conn:
            rows = [dict(r) for r in conn.execute(statement, params).fetchall()]
            conn.commit()
        return rows

    return types.SimpleNamespace(
        home=home, db=home.db, staging=staging, worker=worker, staged=staged, record=record, sql=sql,
        look=lambda **how: fc.look(home.db, worker, str(staging), config, **how),
        clear=lambda *files, **how: fc.clear(home.db, worker, str(staging), config, files, **how))


def _said(folders):
    return {f["name"]: f["why"] or "clear" for folder in folders for f in folder["files"]}


def test_a_song_the_library_has_goes_and_its_folder_with_it(left):
    theirs = _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    (left.staging / "B" / "cover.jpg").write_bytes(b"x")
    left.record()
    (folder,) = left.look()
    assert folder["artist"] == "A" and folder["album"] == "B"
    (song,) = folder["files"]
    assert song["clear"] is True and song["library"]["path"] == theirs and song["size"] == os.path.getsize(mine)
    assert song["quality"]["format"] == "MP3" and os.path.exists(mine)  # looking changes nothing

    steps = []
    said = left.clear(mine, progress=lambda done, total: steps.append((done, total)))
    assert (said["cleared"], said["bytes"], said["folders"], said["kept"]) == (1, song["size"], 1, [])
    assert steps[-1] == (1, 1)
    assert not (left.staging / "B").exists() and left.staging.exists() and os.path.exists(theirs)
    # the history keeps its row, and what became of the rest
    (row,) = left.sql("SELECT status, match_data FROM auto_import_history")
    note = json.loads(row["match_data"])["cleanup"]
    assert row["status"] == "completed" and note["cleared"] == ["01 - One.mp3"] and note["bytes"] == song["size"]


def _unreadable(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    (left.staging / "B").mkdir()
    (left.staging / "B" / "01 - One.mp3").write_bytes(b"no music" * 900)


def _not_in_the_library(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged(isrc="USABC2599999")


def _on_another_release(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged()
    left.sql("UPDATE lib2_albums SET title='B (Deluxe)'")


def _two_songs_fit(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged()
    (track,) = left.sql("SELECT * FROM lib2_tracks WHERE id=?", left.home.track)
    left.sql("INSERT INTO lib2_tracks(album_id, title, track_number, isrc) VALUES(?, 'One (reprise)', 9, ?)",
             track["album_id"], ISRC)
    left.sql("INSERT INTO lib2_track_files(track_id, path, format, is_primary, file_state)"
             " SELECT MAX(id), '/music/reprise.mp3', 'mp3', 1, 'active' FROM lib2_tracks")


def _the_library_plays_it(left):
    mine = left.staged()
    left.sql("INSERT INTO lib2_track_files(track_id, path, format, is_primary, file_state)"
             " VALUES(?,?,'mp3',1,'active')", left.home.track, mine)


def _the_library_plays_it_by_another_name(left):
    mine = left.staged()
    link = os.path.join(left.home.lib.shared, "A", "B", "01 - One.mp3")
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.link(mine, link)
    left.sql("INSERT INTO lib2_track_files(track_id, path, format, is_primary, file_state)"
             " VALUES(?,?,'mp3',1,'active')", left.home.track, link)


def _the_librarys_file_is_gone(left):
    os.remove(_in_library(left.home, "01 - One.mp3", *LAME))
    left.staged()


def _only_the_downloads_have_it(left):
    os.remove(_in_library(left.home, "01 - One.mp3", *LAME))
    _tone(str(left.home.tmp / "downloads" / "A" / "B" / "01 - One.mp3"), *LAME)
    left.staged()


def _the_librarys_file_is_broken(left):
    path = _in_library(left.home, "01 - One.mp3", *LAME)
    with open(path, "wb") as handle:
        handle.write(b"no music" * 900)
    left.staged()


def _another_length(left):
    _in_library(left.home, "01 - One.mp3", *LAME, "-af", "apad=pad_dur=5")
    left.staged()


def _lossless_over_a_lossy_copy(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged("01 - One.flac")


def _more_detail(left):
    _in_library(left.home, "01 - One.flac")
    left.staged("01 - One.flac", "-ar", "96000")


def _more_bitrate(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged("01 - One.mp3", "-c:a", "libmp3lame", "-b:a", "320k")


def _in_somebody_elses_library(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.sql("UPDATE lib2_track_files SET owner_profile_id=7")
    left.staged()


@pytest.mark.parametrize("setup, why", [
    (_unreadable, fc.UNREADABLE), (_not_in_the_library, fc.UNKNOWN), (_on_another_release, fc.OTHER_RELEASE),
    (_two_songs_fit, fc.UNCLEAR), (_the_library_plays_it, fc.IN_USE),
    (_the_library_plays_it_by_another_name, fc.IN_USE), (_the_librarys_file_is_gone, fc.GONE),
    (_only_the_downloads_have_it, fc.GONE), (_the_librarys_file_is_broken, fc.BROKEN),
    (_another_length, fc.LENGTH), (_lossless_over_a_lossy_copy, fc.BETTER), (_more_detail, fc.BETTER),
    (_more_bitrate, fc.BETTER), (_in_somebody_elses_library, fc.UNKNOWN),
])
def test_what_cannot_be_proved_stays_even_when_picked(left, setup, why):
    setup(left)
    left.record()
    (folder,) = left.look()
    (song,) = folder["files"]
    assert (song["clear"], song["why"]) == (False, why)
    said = left.clear(song["file"])
    assert said["cleared"] == 0 and [k["why"] for k in said["kept"]] == [why]
    assert os.path.exists(song["file"])


@pytest.mark.parametrize("status", ["partial", "pending_review", "needs_identification", "failed",
                                    "rejected", "approved", "processing", "retried"])
def test_only_a_finished_folder_is_looked_at(left, status):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record(created_at="2026-01-01 00:00:00")
    left.record(status, created_at="2026-02-01 00:00:00")
    assert left.look() == [] and left.clear(mine)["cleared"] == 0 and os.path.exists(mine)


def test_a_folder_that_is_being_imported_is_left_alone(left, monkeypatch):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record()
    ((candidate,), _problems) = left.worker.enumerate_candidates(str(left.staging))
    monkeypatch.setattr(left.worker, "_snapshot_active", lambda: [{"folder_hash": candidate.folder_hash}])
    assert left.look() == [] and left.clear(mine)["cleared"] == 0 and os.path.exists(mine)


def test_a_file_without_ids_goes_by_what_the_import_wrote_down(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged(isrc=None)
    left.record(matches=[{"track_name": "One", "track_number": 1, "file": "01 - One.mp3",
                          "import_status": "skipped_owned"}])
    assert _said(left.look()) == {"01 - One.mp3": "clear"}
    # the library's song was retitled since: then it's not known anymore
    left.sql("UPDATE lib2_tracks SET title='Two'")
    assert _said(left.look()) == {"01 - One.mp3": fc.UNKNOWN}


@pytest.mark.parametrize("match", [
    {"track_name": "One", "track_number": 1, "file": "01 - One.mp3", "import_status": "failed"},
    {"track_name": "One", "track_number": 2, "file": "01 - One.mp3", "import_status": "skipped_owned"},
])
def test_a_record_that_does_not_say_owned_proves_nothing(left, match):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged(isrc=None)
    left.record(matches=[match])
    assert _said(left.look()) == {"01 - One.mp3": fc.UNKNOWN}


def test_the_same_name_on_two_discs_proves_nothing(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    left.staged(folder="B/CD1", isrc=None)
    left.staged("01 - One.mp3", "-ar", "22050", folder="B/CD2", isrc=None)
    left.record(matches=[{"track_name": "One", "track_number": 1, "file": "01 - One.mp3",
                          "import_status": "skipped_owned"}])
    folders = left.look()
    assert [f["why"] for folder in folders for f in folder["files"]] == [fc.UNKNOWN] * 2


def test_the_library_is_asked_again_right_before_a_file_goes(left):
    theirs = _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record()
    assert _said(left.look()) == {"01 - One.mp3": "clear"}
    os.remove(theirs)
    said = left.clear(mine)
    assert said["cleared"] == 0 and said["kept"][0]["why"] == fc.GONE and os.path.exists(mine)


def test_what_stays_is_not_imported_as_a_new_folder(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    unknown = left.staged("02 - Two.mp3", isrc="USABC2599999")
    unpicked = left.staged("03 - One again.mp3")
    left.record()
    assert _said(left.look()) == {"01 - One.mp3": "clear", "02 - Two.mp3": fc.UNKNOWN,
                                  "03 - One again.mp3": "clear"}
    said = left.clear(mine, unknown)
    assert (said["cleared"], said["folders"]) == (1, 0)
    assert not os.path.exists(mine) and os.path.exists(unknown) and os.path.exists(unpicked)
    ((candidate,), _problems) = left.worker.enumerate_candidates(str(left.staging))
    assert left.worker._is_already_processed(candidate) is True
    # and it can be gone over again, which adds to the note
    assert left.clear(unpicked)["cleared"] == 1
    (row,) = left.sql("SELECT match_data FROM auto_import_history")
    assert json.loads(row["match_data"])["cleanup"]["cleared"] == ["01 - One.mp3", "03 - One again.mp3"]
    # but a song that's new in there is still seen
    left.staged("04 - New.mp3", isrc="USABC2512345")
    ((candidate,), _problems) = left.worker.enumerate_candidates(str(left.staging))
    assert left.worker._is_already_processed(candidate) is False


def test_a_folder_with_something_else_in_it_stays(left):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    (left.staging / "B" / "booklet.pdf").write_bytes(b"x")
    left.record()
    said = left.clear(mine)
    assert (said["cleared"], said["folders"]) == (1, 0) and (left.staging / "B" / "booklet.pdf").exists()


def test_a_file_from_somewhere_else_cannot_be_picked(left):
    theirs = _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record()
    said = left.clear(theirs, str(left.staging / ".." / "B" / "x.mp3"))
    assert said["cleared"] == 0 and os.path.exists(theirs) and os.path.exists(mine)


def test_a_file_that_cannot_be_deleted_is_said(left, monkeypatch):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record()
    monkeypatch.setattr("core.imports.file_ops.clear_finished_staging", lambda *_a: [])
    said = left.clear(mine)
    assert said["cleared"] == 0 and said["kept"][0]["why"] == fc.FAILED


# -- the two routes --------------------------------------------------------------

@pytest.fixture
def ask(left, monkeypatch):
    import api.import_routes as routes
    from core.imports import jobs
    # ``home`` runs threads on the spot, and the pool wants real ones
    monkeypatch.setattr(threading, "Thread", REAL_THREAD)
    monkeypatch.setattr(jobs, "import_jobs", jobs.ImportJobs())
    monkeypatch.setattr(routes, "auto_import_worker", left.worker)
    monkeypatch.setattr(routes, "get_database", lambda: left.db)
    monkeypatch.setattr("core.imports.staging.get_staging_path", lambda: str(left.staging))
    client = web_server.app.test_client()

    def run(what, body=None):
        answer = client.post(f"/api/import/finished/{what}", json=body or {})
        if answer.status_code != 202:
            return answer.status_code, answer.get_json()
        for _ in range(200):
            job = client.get(f"/api/import/jobs/{answer.get_json()['job_id']}").get_json()
            if job["state"] == "complete":
                return job["status"], job
            time.sleep(0.05)
        raise AssertionError("the job never ended")
    return run


def test_the_page_looks_and_clears_through_jobs(left, ask):
    _in_library(left.home, "01 - One.mp3", *LAME)
    mine = left.staged()
    left.record()
    status, job = ask("look")
    assert status == 200 and job["progress"] == {"done": 1, "total": 1}
    assert _said(job["result"]["folders"]) == {"01 - One.mp3": "clear"}
    status, job = ask("clear", {"files": [mine]})
    assert status == 200 and job["result"]["cleared"] == 1 and not os.path.exists(mine)


@pytest.mark.parametrize("files", [None, [], "B", [1], [""]])
def test_clearing_needs_files_picked_by_name(left, ask, files):
    assert ask("clear", {"files": files})[0] == 400


def test_somebody_who_may_not_import_may_not_clean_up_either():
    from core.permissions import declared_access
    for name in ("import_finished_look", "import_finished_clear"):
        view = web_server.app.view_functions[f"import_routes.{name}"]
        assert declared_access(view) == declared_access(web_server.app.view_functions["import_routes.import_job_status"])
