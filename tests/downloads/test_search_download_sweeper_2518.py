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

    # the loop's own clock: patching the shared time module let any leaked
    # worker's sleep count as a pass and stop the loop before it swept
    import threading
    import time as _real_time
    import types
    clock = types.SimpleNamespace(sleep=one_pass, time=_real_time.time,
                                  monotonic=_real_time.monotonic)
    monkeypatch.setattr(web_server, "time", clock)
    monkeypatch.setattr(web_server, "_download_sweep_lock", threading.Lock())
    monkeypatch.setattr(web_server, "_taskless_attempts", {})
    monkeypatch.setattr(web_server, "_taskless_first_seen", {})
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


# ── round 2: retries back off and give up, idle means idle ──

@pytest.fixture
def clean_taskless(monkeypatch):
    monkeypatch.setattr(web_server, "_taskless_attempts", {})
    monkeypatch.setattr(web_server, "_taskless_first_seen", {})
    monkeypatch.setattr(web_server, "matched_downloads_context", {})
    monkeypatch.setattr(web_server, "processed_download_ids", set())
    monkeypatch.setattr(web_server, "_last_sweep_transfers", [])
    monkeypatch.setattr(web_server, "_last_sweep_listing", {"slskd": True, "streaming": True})
    activity = []
    monkeypatch.setattr(web_server, "add_activity_item", lambda *a, **k: activity.append(a))
    return activity


def test_a_failing_import_backs_off_then_gives_up(clean_taskless, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(web_server.time, "time", lambda: clock["t"])
    key = "user::bad.flac"
    web_server.matched_downloads_context[key] = {"search_result": {"title": "Bad"}}
    assert web_server._taskless_import_gate(key) == "go"       # attempt 1
    assert web_server._taskless_import_gate(key) == "wait"     # a sweep later: too soon
    seen = []
    for _ in range(6):
        clock["t"] += 3600
        seen.append(web_server._taskless_import_gate(key))
    assert seen == ["go", "go", "go", "go", "give_up", "give_up"]
    web_server._give_up_taskless_import(key)
    assert key not in web_server.matched_downloads_context
    assert key in web_server.processed_download_ids
    assert clean_taskless and clean_taskless[0][1] == "Download Not Imported"


def test_a_transfer_slskd_failed_is_dropped(clean_taskless):
    key = "user::gone.flac"
    web_server.matched_downloads_context[key] = {"search_result": {}}
    web_server._drop_failed_taskless_transfer(key, "completed, errored")
    assert key not in web_server.matched_downloads_context


def test_a_batch_task_is_never_dropped_by_the_sweep(clean_taskless):
    key = "user::task.flac"
    web_server.matched_downloads_context[key] = {"task_id": "t1"}
    web_server._drop_failed_taskless_transfer(key, "errored")
    assert key in web_server.matched_downloads_context


def test_a_vanished_transfer_stops_the_sweep(clean_taskless):
    key = "user::cleared.flac"
    web_server.matched_downloads_context[key] = {"search_result": {"username": "user"}}
    assert web_server._taskless_download_waiting(now=1000.0) is True       # first seen
    assert web_server._taskless_download_waiting(now=1000.0 + 31 * 60) is False
    assert key not in web_server.matched_downloads_context


def test_a_listed_transfer_keeps_waiting(clean_taskless, monkeypatch):
    key = web_server._make_context_key("user", "slow.flac")
    web_server.matched_downloads_context[key] = {"search_result": {"username": "user"}}
    monkeypatch.setattr(web_server, "_last_sweep_transfers", [{"username": "user", "filename": "slow.flac"}])
    web_server._taskless_download_waiting(now=1000.0)
    assert web_server._taskless_download_waiting(now=1000.0 + 31 * 60) is True


def test_an_unread_client_never_counts_as_vanished(clean_taskless, monkeypatch):
    key = "user::offline.flac"
    web_server.matched_downloads_context[key] = {"search_result": {"username": "user"}}
    monkeypatch.setattr(web_server, "_last_sweep_listing", {"slskd": False, "streaming": True})
    web_server._taskless_download_waiting(now=1000.0)
    assert web_server._taskless_download_waiting(now=1000.0 + 31 * 60) is True


def test_torrent_and_usenet_grabs_belong_to_the_client_monitor(clean_taskless):
    web_server.matched_downloads_context["torrent::x"] = {"search_result": {"username": "torrent"}}
    web_server.matched_downloads_context["usenet::y"] = {"search_result": {"username": "usenet"}}
    assert web_server._taskless_download_waiting(now=1000.0) is False


def test_a_status_poll_never_waits_behind_a_sweep(clean_taskless, monkeypatch):
    import inspect

    monkeypatch.setattr(web_server, "_last_sweep_transfers", [{"username": "u", "filename": "f"}])
    monkeypatch.setattr(web_server, "download_orchestrator", object())
    calls = []
    monkeypatch.setattr(web_server, "_sweep_completed_downloads", lambda: calls.append(1) or [])

    class Busy:
        def acquire(self, timeout=None):
            return False

        def release(self):
            raise AssertionError("never acquired")

    monkeypatch.setattr(web_server, "_download_sweep_lock", Busy())
    route = inspect.unwrap(web_server.get_download_status)
    with web_server.app.test_request_context("/api/downloads/status"):
        resp = route()
    assert resp.get_json() == {"transfers": [{"username": "u", "filename": "f"}]}
    assert calls == []


# ── round 3: the right transfer, the card, no folder walk while waiting ──

def test_a_failed_older_transfer_never_drops_a_newer_grab(clean_taskless):
    key = "user::same.flac"
    web_server.matched_downloads_context[key] = {"search_result": {}, "_transfer_id": "new-b"}
    web_server._drop_failed_taskless_transfer(key, "errored", transfer_id="old-a")
    assert key in web_server.matched_downloads_context
    web_server._drop_failed_taskless_transfer(key, "errored", transfer_id="new-b")
    assert key not in web_server.matched_downloads_context


def test_giving_up_marks_the_card_not_imported(clean_taskless, monkeypatch):
    marked = []
    monkeypatch.setattr(web_server.direct_download_state, "mark_status",
                        lambda did, status, **kw: marked.append((did, status, kw.get("error"))))
    key = "user::card.flac"
    web_server.matched_downloads_context[key] = {"search_result": {"title": "Card"}, "_transfer_id": "t-9",
                                                 "_context_failure_msg": "tag write failed"}
    web_server._give_up_taskless_import(key)
    assert marked == [("t-9", "failed", "Not imported: tag write failed")]


def test_a_retry_waiting_out_its_backoff_is_skipped(clean_taskless, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(web_server.time, "time", lambda: clock["t"])
    key = "user::later.flac"
    assert web_server._taskless_retry_pending(key) is False       # never tried
    web_server._taskless_import_gate(key)
    assert web_server._taskless_retry_pending(key) is True        # inside the 30 s
    clock["t"] += 31
    assert web_server._taskless_retry_pending(key) is False


def test_a_new_grab_starts_with_a_clean_retry_record(clean_taskless, monkeypatch):
    monkeypatch.setattr(web_server, "get_current_profile_id", lambda: 1)
    monkeypatch.setattr(web_server, "_selected_library_owner", lambda: None)
    key = "user::again.flac"
    web_server._taskless_attempts[key] = (5, 0.0)                 # an earlier grab gave up
    web_server._register_matched_download_context(key, {"search_result": {}})
    assert key not in web_server._taskless_attempts
    assert web_server._taskless_import_gate(key) == "go"


def test_an_imported_download_forgets_its_retry_record(clean_taskless):
    web_server._taskless_attempts["user::done.flac"] = (1, 0.0)
    web_server._taskless_first_seen["user::done.flac"] = 1.0
    web_server._taskless_download_waiting(now=2000.0)              # its context is gone
    assert "user::done.flac" not in web_server._taskless_attempts
    assert "user::done.flac" not in web_server._taskless_first_seen
