"""a file added to the import folder by mistake can be taken out again (#3184)"""

import os
import time
import types

import pytest

from core.auto_import_worker import AutoImportWorker, _ActiveImport
from core.imports import staging_remove
from core.library import deleted_quarantine


@pytest.fixture
def place(tmp_path):
    staging, transfer = tmp_path / "Staging", tmp_path / "Music"
    staging.mkdir()
    transfer.mkdir()

    def put(rel, text="x"):
        path = staging / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return str(path)

    def remove(*files, worker=None):
        return staging_remove.remove(worker, str(staging), str(transfer), files)

    return types.SimpleNamespace(staging=staging, transfer=transfer, put=put, remove=remove, tmp=tmp_path)


def _deleted(place):
    return deleted_quarantine.list_entries(str(place.transfer))["entries"]


def test_the_wrong_file_goes_and_can_be_put_back(place):
    wrong, right = place.put("wrong.flac"), place.put("right.flac")
    assert place.remove(wrong) == {"removed": 1, "kept": []}
    assert not os.path.exists(wrong) and os.path.exists(right)
    entry, = _deleted(place)
    assert entry["source"] == staging_remove.SOURCE
    deleted_quarantine.restore_entries(str(place.transfer), [entry["id"]])
    assert os.path.exists(wrong)


def test_an_album_takes_its_folder_along_and_leaves_the_rest(place):
    songs = [place.put(f"Artist/Album/0{n}.flac") for n in (1, 2)]
    place.put("Artist/Album/cover.jpg")
    other = place.put("Artist/Other/01.flac")
    assert place.remove(*songs)["removed"] == 2
    assert not (place.staging / "Artist" / "Album").exists()
    assert os.path.exists(other) and place.staging.is_dir()
    # the same file name twice is two files in the deleted ones
    again = place.put("Artist/Album/01.flac")
    assert place.remove(again)["removed"] == 1
    assert len(_deleted(place)) == 3


def test_only_music_inside_the_import_folder_can_go(place):
    outside = place.tmp / "library.flac"
    outside.write_text("x")
    note = place.put("Artist/notes.txt")
    up = os.path.join(str(place.staging), "..", "library.flac")
    answer = place.remove(str(outside), up, note, str(place.staging), str(place.staging / "gone.flac"))
    assert answer["removed"] == 0
    assert {k["why"] for k in answer["kept"]} == {staging_remove.GONE} and len(answer["kept"]) == 5
    assert outside.exists() and os.path.exists(note)


def test_a_link_out_of_the_import_folder_does_not_take_its_target(place):
    outside = place.tmp / "library.flac"
    outside.write_text("x")
    link = place.staging / "link.flac"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("no links here")
    assert place.remove(str(link))["removed"] == 0
    assert outside.exists()


def test_what_is_being_imported_stays(place):
    song, free = place.put("Album/01.flac"), place.put("free.flac")
    worker = types.SimpleNamespace(files_in_work=lambda: [song])
    answer = place.remove(song, free, worker=worker)
    assert answer == {"removed": 1, "kept": [{"name": "01.flac", "why": staging_remove.IMPORTING}]}
    assert os.path.exists(song)


def test_the_worker_knows_which_files_it_is_on():
    import threading
    worker = AutoImportWorker.__new__(AutoImportWorker)
    worker._active_lock, worker._active_imports = threading.Lock(), {}
    worker._register_active(types.SimpleNamespace(folder_hash="h", name="Album", audio_files=["a.flac", "b.flac"]))
    assert worker.files_in_work() == ["a.flac", "b.flac"]
    # the page's own list of running imports stays as it was
    assert "files" not in worker._snapshot_active()[0]
    worker._unregister_active("h")
    assert worker.files_in_work() == []
    assert _ActiveImport(folder_hash="h", folder_name="n").files == ()


def test_a_file_that_will_not_move_is_named_and_the_others_still_go(place, monkeypatch):
    stuck, fine = place.put("stuck.flac"), place.put("fine.flac")
    real = deleted_quarantine.quarantine_mover

    def mover(transfer, source):
        move = real(transfer, source)

        def go(path):
            if path.endswith("stuck.flac"):
                raise PermissionError("in use")
            move(path)
        return go

    monkeypatch.setattr(deleted_quarantine, "quarantine_mover", mover)
    assert place.remove(stuck, fine) == {
        "removed": 1, "kept": [{"name": "stuck.flac", "why": staging_remove.FAILED}]}
    assert os.path.exists(stuck)


@pytest.fixture
def ask(place, monkeypatch):
    import web_server
    from core.downloads import near_misses
    from core.imports import staging
    monkeypatch.setattr(staging, "get_staging_path", lambda *a, **k: str(place.staging))
    monkeypatch.setattr(near_misses, "transfer_folder", lambda *a, **k: str(place.transfer))
    client = web_server.app.test_client()

    def run(files):
        answer = client.post("/api/import/staging/remove", json={"files": files})
        if answer.status_code >= 400:
            return answer.status_code, answer.get_json()
        for _ in range(200):
            job = client.get(f"/api/import/jobs/{answer.get_json()['job_id']}").get_json()
            if job["state"] == "complete":
                return job["status"], job["result"]
            time.sleep(0.05)
        raise AssertionError("the job never ended")
    return run


def test_the_page_removes_through_a_job(place, ask):
    wrong = place.put("wrong.flac")
    status, answer = ask([wrong])
    assert status == 200 and answer["success"] and answer["removed"] == 1
    assert not os.path.exists(wrong)


@pytest.mark.parametrize("files", [None, [], "B", [1], [""]])
def test_it_needs_files_picked_by_name(ask, files):
    assert ask(files)[0] == 400


def test_it_needs_the_same_permission_as_dismissing():
    import web_server
    from core.permissions import declared_access
    views = web_server.app.view_functions
    assert declared_access(views["import_routes.import_staging_remove"]) == \
        declared_access(views["import_routes.import_finished_clear"])
