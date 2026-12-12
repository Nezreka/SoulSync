"""The download monitor starts again after its last batch was cleaned up.

the loop runs while ``monitored_batches`` has a batch. a batch that is gone
from ``download_batches`` before ``stop_monitoring`` ran is dropped by
``_check_all_downloads`` itself, the loop ends, but ``monitoring`` stays
True. every later ``start_monitoring`` sees it running and starts no thread,
so until the next restart no batch is watched: a finished transfer is never
post-processed, an errored one never retried, the task sits on downloading.
"""

import time

import pytest

from core.downloads import monitor as dm
from core.runtime_state import download_batches, download_tasks


@pytest.fixture
def monitor(monkeypatch):
    download_tasks.clear()
    download_batches.clear()
    mon = dm.WebUIDownloadMonitor()
    monkeypatch.setattr(mon, '_get_live_transfers', lambda: {})
    monkeypatch.setattr(mon, '_validate_worker_counts', lambda: None)
    try:
        yield mon
    finally:
        mon.shutdown()
        download_tasks.clear()
        download_batches.clear()


def _wait_until(check, timeout=5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def test_a_new_batch_is_watched_after_the_last_one_was_cleaned_up(monitor):
    # the batch is already gone when the loop looks at it
    monitor.start_monitoring('gone')
    first = monitor.monitor_thread
    assert _wait_until(lambda: not first.is_alive()), "the loop should end with no batch left"

    download_batches['next'] = {'queue': []}
    monitor.start_monitoring('next')

    thread = monitor.monitor_thread
    assert thread is not None and thread.is_alive(), (
        "start_monitoring started no thread, the new batch is never watched"
    )
    assert monitor.monitored_batches == {'next'}


def test_the_running_loop_is_not_doubled(monitor):
    download_batches['a'] = {'queue': []}
    download_batches['b'] = {'queue': []}
    monitor.start_monitoring('a')
    first = monitor.monitor_thread
    monitor.start_monitoring('b')
    assert monitor.monitor_thread is first and first.is_alive()
