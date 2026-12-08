"""#2518: a search download (no batch task) was only imported while a browser
polled /api/downloads/status. the downloads page stopped polling it, so a
finished search download sat in the download folder: never imported, never
off the wishlist, no library scan. the server sweeps on its own now, while
such a download is waiting, and never on top of a browser's poll."""
import pytest

web_server = pytest.importorskip("web_server")


@pytest.fixture
def sweeper(monkeypatch):
    calls = []
    monkeypatch.setattr(web_server, "_sweep_completed_downloads", lambda: calls.append(1) or [])
    monkeypatch.setattr(web_server, "download_orchestrator", object())
    monkeypatch.setattr(web_server, "matched_downloads_context", {})
    monkeypatch.setattr(web_server, "processed_download_ids", set())
    passes = {"n": 0}

    def one_pass(_seconds):
        passes["n"] += 1
        if passes["n"] > 1:
            monkeypatch.setattr(web_server, "IS_SHUTTING_DOWN", True)

    monkeypatch.setattr(web_server.time, "sleep", one_pass)
    monkeypatch.setattr(web_server, "IS_SHUTTING_DOWN", False)
    return calls


def test_a_waiting_search_download_is_swept_with_no_page_open(sweeper):
    web_server.matched_downloads_context["user::a.flac"] = {"search_result": {"is_simple_download": True}}
    web_server._downloads_sweeper_loop()
    assert sweeper                      # swept every pass while it waits


def test_nothing_waiting_means_no_sweep(sweeper):
    web_server._downloads_sweeper_loop()
    assert sweeper == []


def test_batch_tasks_are_left_to_the_download_monitor(sweeper):
    web_server.matched_downloads_context["user::b.flac"] = {"task_id": "t1", "batch_id": "b1"}
    web_server._downloads_sweeper_loop()
    assert sweeper == []


def test_an_already_imported_download_is_not_swept_again(sweeper):
    web_server.matched_downloads_context["user::c.flac"] = {"search_result": {}}
    web_server.processed_download_ids.add("user::c.flac")
    web_server._downloads_sweeper_loop()
    assert sweeper == []


def test_a_browser_poll_in_progress_is_not_doubled(sweeper):
    web_server.matched_downloads_context["user::d.flac"] = {"search_result": {}}
    assert web_server._download_sweep_lock.acquire(blocking=False)
    try:
        web_server._downloads_sweeper_loop()
    finally:
        web_server._download_sweep_lock.release()
    assert sweeper == []
