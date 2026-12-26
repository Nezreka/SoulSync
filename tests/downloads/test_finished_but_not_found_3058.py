"""#3058: slskd finished the file, and the card said "stopped reporting" while
the song was imported, or said it was done while nothing was."""
import os
import threading

import pytest

from core import direct_download_state as cards
from core.downloads import file_finder

web_server = pytest.importorskip("web_server")

NAME = "music\\ぐちり\\Mugenhouyou (2023)\\ぐちり - Mugenhouyou - 03 - nitro.flac"
KEY = web_server._make_context_key("rraatz", NAME)


@pytest.fixture
def quick(monkeypatch):
    """the card's poller, run here and now with the client's answers"""
    monkeypatch.setattr(web_server, "processed_download_ids", set())
    monkeypatch.setattr(web_server, "run_async", lambda answer, timeout=None: answer)
    monkeypatch.setattr("time.sleep", lambda _s: None)

    class Now:
        def __init__(self, target, **_k):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(threading, "Thread", Now)

    def follow(answers, download_id="q3058"):
        answers = iter(answers)
        monkeypatch.setattr(web_server, "download_orchestrator", type("O", (), {
            "get_download_status": staticmethod(lambda _id: next(answers, None))})())
        cards.forget(download_id)
        web_server._track_quick_download(download_id, title="nitro", context_key=KEY)
        with cards.tasks_lock:
            return dict(cards.download_tasks[download_id])

    yield follow
    cards.forget("q3058")


class _Status:
    def __init__(self, state, done=10, size=10):
        self.state, self.transferred, self.size, self.progress = state, done, size, 0


def test_a_finished_transfer_finishes_the_card(quick):
    assert quick([_Status("InProgress", 5), _Status("Completed, Succeeded")])["status"] == "completed"


def test_one_that_slskd_cleared_after_we_took_it_is_done_too(quick):
    web_server.processed_download_ids.add(KEY)
    assert quick([])["status"] == "completed"


def test_one_that_is_gone_and_was_never_ours_failed(quick):
    card = quick([])
    assert card["status"] == "failed" and "stopped reporting" in card["error_message"]


def test_the_import_has_the_last_word(quick, monkeypatch):
    """given up as not imported while slskd still lists it as done"""
    def gone(_id):
        cards.mark_status("q3058", "failed", error="Not imported: nothing there")
    seen = []
    real = cards.is_settled
    monkeypatch.setattr(cards, "is_settled", lambda i: (seen.append(1), gone(i), real(i))[2])
    card = quick([_Status("Completed, Succeeded")])
    assert seen and card["error_message"] == "Not imported: nothing there"


def test_a_file_that_never_turns_up_says_so_on_the_card(tmp_path, monkeypatch):
    listing = [{"username": "rraatz", "directories": [{"files": [
        {"id": "t1", "filename": NAME, "state": "Completed, Succeeded", "size": 5, "bytesTransferred": 5}]}]}]
    monkeypatch.setattr(web_server, "run_async", lambda answer, timeout=None: answer)
    monkeypatch.setattr(web_server, "download_orchestrator", type("O", (), {
        "_make_request": staticmethod(lambda *_a: listing),
        "get_all_downloads": staticmethod(lambda: [])})())
    monkeypatch.setattr(web_server, "matched_downloads_context", {KEY: {"search_result": {"title": "nitro"}}})
    monkeypatch.setattr(web_server, "processed_download_ids", set())
    monkeypatch.setattr(web_server, "_download_retry_attempts", {})
    monkeypatch.setattr(web_server, "_status_cache", {"soulseek": {"connected": True}})
    monkeypatch.setattr(web_server, "docker_resolve_path", lambda _p: str(tmp_path))
    monkeypatch.setattr(web_server, "add_activity_item", lambda *a, **k: None)
    said = []
    monkeypatch.setattr(web_server.direct_download_state, "mark_status",
                        lambda i, status, error="", **_k: said.append((i, status, error)))
    for _ in range(web_server._download_retry_max):
        assert not said                    # slskd may still be moving it
        web_server._sweep_completed_downloads()
    assert [(i, s) for i, s, _e in said] == [("t1", "failed")]
    assert str(tmp_path) in said[0][2] and "same folder" in said[0][2]
    assert KEY not in web_server.matched_downloads_context


def test_the_reporters_file_is_found(tmp_path):
    album = tmp_path / "Mugenhouyou (2023)"
    album.mkdir()
    (album / "ぐちり - Mugenhouyou - 03 - nitro.flac").write_bytes(b"x")
    assert file_finder.find_completed_audio_file(str(tmp_path), NAME)[1] == "downloads"


def test_why_not_found_names_the_reason(tmp_path, monkeypatch):
    assert "doesn't exist" in file_finder.why_not_found(str(tmp_path / "gone"))
    (tmp_path / "Album").mkdir()
    assert "same folder" in file_finder.why_not_found(str(tmp_path))

    locked = str(tmp_path / "Album")
    real = os.scandir

    def scandir(path="."):
        if str(path) == locked:
            raise PermissionError(13, "Permission denied", locked)
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    said = file_finder.why_not_found(str(tmp_path))
    assert locked in said and "PUID" in said


def test_a_folder_it_may_not_open_is_logged_once(monkeypatch):
    lines = []
    monkeypatch.setattr(file_finder.logger, "warning", lambda msg, *a: lines.append(msg % a))
    monkeypatch.setattr(file_finder, "_locked_folders_said", set())
    for _ in range(3):
        file_finder._note_locked_folder(PermissionError(13, "Permission denied", "/d/Album"))
    file_finder._note_locked_folder(FileNotFoundError(2, "gone", "/d/Other"))
    assert len(lines) == 1 and "/d/Album" in lines[0]
