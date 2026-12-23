"""review L1 (#2783): a side's loop that doesn't stop within its join timeout
(a pass in flight) used to be forgotten by stop(), so is_running said no and
a quick off and on started a second loop beside it. now the old loop stays
the running one until it's gone, and the next start waits for it."""

from __future__ import annotations

import importlib
import threading
import time

import pytest

from core import sides


def _blocker():
    entered, release = threading.Event(), threading.Event()

    def block(*_a, **_k):
        entered.set()
        release.wait(10)

    return entered, release, block


def _setup_download_monitor(mp, block):
    mod = importlib.import_module("core.video.download_monitor")
    # conftest marks it started for the whole suite so nothing spawns it; this
    # test starts its own stand-in loop and puts the mark back after
    mp.setattr(mod, "_started", False)
    mp.setattr(mod, "_thread", None)
    mp.setattr(mod, "_run", lambda db_provider, stop_event=None: block())
    mp.setattr("core.video.subtitles.worker.ensure_started", lambda *_a, **_k: None)
    mp.setattr("core.video.subtitles.ai.queue.ensure_started", lambda *_a, **_k: None)
    mp.setattr("core.video.subtitles.worker.stop", lambda timeout=0: True)
    mp.setattr("core.video.subtitles.ai.queue.stop", lambda timeout=0: True)
    return mod, lambda: mod.ensure_started(lambda: None, wake=False)


def _setup_subtitle_worker(mp, block):
    mod = importlib.import_module("core.video.subtitles.worker")
    mp.setattr(mod, "_run", lambda db_provider, stop_event=None: block())
    return mod, lambda: mod.ensure_started(lambda: None)


def _setup_ai_queue(mp, block):
    mod = importlib.import_module("core.video.subtitles.ai.queue")
    mp.setattr(mod, "_loop", lambda db_provider, stop_event=None: block())
    return mod, lambda: mod.ensure_started(lambda: None)


def _setup_import_folder(mp, block):
    mod = importlib.import_module("core.video.import_folder")
    mp.setattr(mod, "recover_interrupted", lambda db: block())
    mp.setattr(mod, "AUTO_INTERVAL", 3600)
    return mod, lambda: mod.ensure_started(lambda: None)


def _setup_folder_watch(mp, block):
    mod = importlib.import_module("core.video.folder_watch")

    class _Watch:
        def __init__(self, _p):
            pass

        def sync(self):
            block()

        def tick(self):
            pass

        def stop(self):
            pass

    mp.setattr(mod, "VideoFolderWatch", _Watch)
    return mod, lambda: mod.ensure_started(lambda: None)


def _setup_readmeabook(mp, block):
    mod = importlib.import_module("core.readmeabook.sync")
    mp.setattr(mod, "settings", lambda config: block() or {"interval": 3600, "enabled": False})
    return mod, lambda: mod.start(lambda: None, {})


SETUPS = {
    "video download monitor": _setup_download_monitor,
    "subtitle wanted loop": _setup_subtitle_worker,
    "ai subtitle queue": _setup_ai_queue,
    "video import folder": _setup_import_folder,
    "video folder watch": _setup_folder_watch,
    "readmeabook poller": _setup_readmeabook,
}


@pytest.fixture(autouse=True)
def _clean_sides():
    """no check here: every side is on. the app's own check and workers
    (web_server imported by another file in this process) come back after,
    or every later test sees a server with no sides registered"""
    saved, workers = sides._check, list(sides._workers)
    sides._reset_for_tests()
    yield
    sides._reset_for_tests()
    sides._workers.extend(workers)
    sides.set_check(saved)


@pytest.mark.parametrize("name", list(SETUPS))
def test_a_quick_off_and_on_never_runs_two_loops(name, monkeypatch):
    entered, release, block = _blocker()
    mod, start = SETUPS[name](monkeypatch, block)
    try:
        start()
        assert entered.wait(5)
        first = mod._thread
        # off: the pass in flight outlives the join
        assert mod.stop(timeout=0.05) is False
        assert mod.is_running(), "a loop still in its pass must count as running"
        # on again at once: no second loop beside it
        start()
        assert mod._thread is first
        alive = [t for t in threading.enumerate() if t.name == first.name and t.is_alive()]
        assert len(alive) == 1
        # the pass ends, the old loop goes, and the next start makes a new one
        release.set()
        first.join(5)
        assert not mod.is_running()
        entered.clear()
        release.clear()
        start()
        assert entered.wait(5)
        assert mod._thread is not first and mod.is_running()
    finally:
        release.set()
        mod.stop(timeout=5)
        deadline = time.monotonic() + 5
        while mod.is_running() and time.monotonic() < deadline:
            time.sleep(0.05)
