"""A streaming download reported Completed is post-processed even when the
size its source estimated is larger than what arrived.

yt-dlp's ``total_bytes_estimate`` is a guess: a YouTube file of 9,592,888
bytes was announced as 10,128,801.94. The monitor waited for the missing
bytes forever, the task stayed 'downloading', and its wishlist batch never
ended - every automatic wishlist run then skipped with "already active".
Soulseek, which knows the exact size, still waits for every byte.
"""

from __future__ import annotations

import threading

import pytest

from core.downloads import monitor as dm


class _Pool:
    def __init__(self):
        self.submitted = []

    def submit(self, fn, *args):
        self.submitted.append(args)


@pytest.fixture
def mon(monkeypatch):
    tasks, batches = {}, {}
    monkeypatch.setattr(dm, 'download_tasks', tasks)
    monkeypatch.setattr(dm, 'download_batches', batches)
    monkeypatch.setattr(dm, 'tasks_lock', threading.Lock())
    monkeypatch.setattr(dm, '_make_context_key', lambda u, f: f"{u}::{f}")
    monkeypatch.setattr(dm, '_orphaned_download_keys', set())
    pool = _Pool()
    monkeypatch.setattr(dm, '_post_processing_pool', lambda: pool)
    monitor = dm.WebUIDownloadMonitor()
    monitor.monitoring = True
    monitor.monitored_batches.add('b1')
    monkeypatch.setattr(monitor, '_should_retry_task', lambda *a, **k: False)
    return monitor, tasks, batches, pool


def _seed(tasks, batches, username, filename):
    tasks['t1'] = {
        'track_info': {'name': 'Some Song'},
        'username': username,
        'filename': filename,
        'download_id': 'dl-1',
        'status': 'downloading',
        'batch_id': 'b1',
    }
    batches['b1'] = {'queue': ['t1']}


def test_streaming_download_with_an_overestimated_size_is_post_processed(mon, monkeypatch):
    monitor, tasks, batches, pool = mon
    _seed(tasks, batches, 'youtube', 'abc123||Some Song')
    live = {'youtube::abc123||Some Song': {
        'state': 'Completed, Succeeded', 'size': 10128801.93939394, 'bytesTransferred': 9592888}}
    monkeypatch.setattr(monitor, '_get_live_transfers', lambda: live)

    monitor._check_all_downloads()

    assert tasks['t1']['status'] == 'post_processing'
    assert pool.submitted == [('t1', 'b1')]


def test_soulseek_still_waits_for_every_byte(mon, monkeypatch):
    monitor, tasks, batches, pool = mon
    _seed(tasks, batches, 'some-peer', r'Artist\Album\01 - Some Song.flac')
    live = {r'some-peer::Artist\Album\01 - Some Song.flac': {
        'state': 'Completed, Succeeded', 'size': 30_000_000, 'bytesTransferred': 29_000_000}}
    monkeypatch.setattr(monitor, '_get_live_transfers', lambda: live)

    monitor._check_all_downloads()

    assert tasks['t1']['status'] == 'downloading'
    assert pool.submitted == []
