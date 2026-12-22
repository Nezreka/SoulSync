"""right after a start the stats page was rebuilt and every cached deezer album
read, minutes each on a large library, while the startup waited for the disk"""

import threading
import time

import pytest

from core.listening_stats_worker import ListeningStatsWorker


class _Config:
    def get(self, key, default=None):
        return False if key == 'listening_stats.enabled' else default


class _Db:
    def __init__(self, stored):
        self.stored = stored

    def get_metadata(self, key):
        return self.stored if key == 'stats_cache_all' else None


@pytest.mark.parametrize("stored, delay, built", [
    (None, 900.0, True),            # nothing to show yet: at once
    ('{"overview": {}}', 900.0, False),
    ('{"overview": {}}', 0.1, True),    # its time comes
])
def test_a_stored_stats_cache_serves_first(monkeypatch, stored, delay, built):
    import core.listening_stats_worker as module
    monkeypatch.setattr(module, "interruptible_sleep", lambda event, seconds: event.wait(min(seconds, 0.01)))
    worker = ListeningStatsWorker(_Db(stored), _Config())
    worker.REBUILD_AFTER_START_SECONDS = delay
    builds = []
    worker._build_stats_cache = lambda owners=None: builds.append(1)
    worker._scrobble_new_events = lambda: None
    thread = threading.Thread(target=worker._run, daemon=True)
    thread.start()
    deadline = time.time() + (5 if built else 1)
    while time.time() < deadline and not builds:
        time.sleep(0.02)
    worker.should_stop = True
    worker._stop_event.set()
    thread.join(timeout=5)
    assert len(builds) == int(built)


def test_the_genre_backfill_waits(monkeypatch):
    import core.metadata.cache as cache
    started = []

    class Timer:
        def __init__(self, delay, target):
            started.append((delay, target))

        def start(self):
            started.append("started")

    class Cache:
        def backfill_deezer_album_genres(self):
            raise AssertionError("read at once")

    monkeypatch.setattr(threading, "Timer", Timer)
    monkeypatch.setattr(cache, "_cache_instance", Cache())
    monkeypatch.setattr(cache, "_backfill_done", False)
    cache.get_metadata_cache()
    cache.get_metadata_cache()
    assert started[0][0] >= 600 and started[1:] == ["started"]
