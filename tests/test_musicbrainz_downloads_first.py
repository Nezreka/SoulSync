"""a finished download's musicbrainz lookups go before the background jobs'.

every caller shares one request per second. a song being imported needs
several, and queued with each background job for each of them."""

from __future__ import annotations

import threading
import time

import pytest

import core.musicbrainz_client as mb

INTERVAL = 0.05


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setattr(mb, "_server_rate_states", {})
    monkeypatch.setattr(mb, "_last_api_call_time", 0)
    monkeypatch.setattr(mb, "_first_in_line_waiting", 0, raising=False)
    monkeypatch.setattr(mb, "_BACKGROUND_RECHECK", 0.005, raising=False)


def _run(names):
    """start the waiters while the slot is closed; the order they got it in"""
    order = []

    def wait():
        mb._wait_for_musicbrainz_slot(INTERVAL)
        order.append((threading.current_thread().name, time.monotonic()))

    threads = [threading.Thread(target=wait, name=name) for name in names]
    # nobody gets to the slot before all have started: on a busy machine
    # that alone took longer than the slot stays closed
    with mb._api_call_lock:
        for t in threads:
            t.start()
            time.sleep(0.005)
        mb._rate_state("")["cooldown_until"] = time.monotonic() + 0.3
    for t in threads:
        t.join(10)
    assert len(order) == len(names)
    return order


IMPORTS = ["PostProcessWorker_0", "PostProcessWorker_1", "AlbumBundleWorker_2"]
JOBS = [f"repair_{n}" for n in range(6)]


@pytest.mark.parametrize("names", [JOBS + IMPORTS, IMPORTS + JOBS, JOBS[:3] + IMPORTS + JOBS[3:]],
                         ids=["jobs came first", "imports came first", "in the middle"])
def test_imports_go_before_background_jobs(names):
    order = _run(names)
    assert {name for name, _at in order[:3]} == set(IMPORTS)


def test_the_pace_stays():
    order = _run(["repair_0", "repair_1", "PostProcessWorker_0", "PostProcessWorker_1"])
    times = [at for _name, at in order]
    assert times[-1] - times[0] >= INTERVAL * 3 * 0.9


def test_a_background_job_is_not_shut_out(monkeypatch):
    monkeypatch.setattr(mb, "_BACKGROUND_MAX_WAIT", 0.2)
    stop = threading.Event()

    def imports():
        while not stop.is_set():
            mb._wait_for_musicbrainz_slot(0.01)

    busy = [threading.Thread(target=imports, name=f"PostProcessWorker_{n}") for n in range(4)]
    for t in busy:
        t.start()
    got = threading.Event()
    background = threading.Thread(
        target=lambda: (mb._wait_for_musicbrainz_slot(0.01), got.set()), name="repair")
    background.start()
    try:
        assert got.wait(8)
    finally:
        stop.set()
        for t in [*busy, background]:
            t.join(10)


def test_nothing_is_left_waiting_after_an_error(monkeypatch):
    def broken(_base_url):
        raise RuntimeError("no state")
    monkeypatch.setattr(mb, "_rate_state", broken)
    failed = []

    def wait():
        try:
            mb._wait_for_musicbrainz_slot(INTERVAL)
        except RuntimeError:
            failed.append(1)
    t = threading.Thread(target=wait, name="PostProcessWorker_0")
    t.start()
    t.join(10)
    assert failed and mb._first_in_line_waiting == 0
