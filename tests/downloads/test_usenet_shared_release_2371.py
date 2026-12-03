"""#2371: one usenet release, one client job.

several tracks of one album that fell back to usenet per track all picked the
same album NZB, and each submitted it: SABnzbd downloaded the album once per
track (<job>, <job>.1, <job>.2 ...). the first track submits now and the rest
follow its job; Remove Completed waits for the last of them to import, and a
cancel of one track leaves the job running for the others.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from types import SimpleNamespace

import pytest

import core.download_plugins.usenet as usenet
from core.acquisition.grabs import ensure_acquisition_grabs_schema, record_grab, update_grab
from core.download_plugins.usenet import UsenetDownloadPlugin

NZB = 'https://indexer.invalid/album.nzb'


@pytest.fixture
def grabs_db(tmp_path, monkeypatch):
    path = tmp_path / 'grabs.db'

    def conn():
        c = sqlite3.connect(str(path))
        ensure_acquisition_grabs_schema(c)
        return c
    monkeypatch.setattr(usenet, '_grabs_conn', conn)
    return conn


@pytest.fixture
def release(tmp_path):
    folder = tmp_path / 'Artist - Album'
    folder.mkdir()
    for n in (1, 2, 3):
        (folder / f'0{n} - Track {n}.flac').write_bytes(b'fLaC' + b'\0' * 64)
    return folder


class _Client:
    def __init__(self, folder, *, refuse=False, gate=None):
        self.folder = folder
        self.submitted = []
        self.removed = []
        self.refuse = refuse
        self.gate = gate

    def is_configured(self):
        return True

    async def add_nzb(self, url):
        if self.gate is not None:
            self.gate.wait(5)
        self.submitted.append(url)
        return None if self.refuse else f'SABnzbd_nzo_{len(self.submitted)}'

    async def get_status(self, job_id):
        return SimpleNamespace(state='completed', progress=1.0, downloaded=1, download_speed=0,
                               size=1, error=None, save_path=str(self.folder), incomplete_path=None)

    async def remove(self, job_id, delete_files=False):
        self.removed.append(job_id)
        return True


def _plugin(monkeypatch, client):
    monkeypatch.setattr(usenet, 'get_active_usenet_adapter', lambda: client)
    monkeypatch.setattr(usenet, 'run_async', asyncio.run)
    monkeypatch.setattr(usenet.time, 'sleep', lambda *_: None)
    plugin = UsenetDownloadPlugin()
    for did in ('t1', 't2', 't3'):
        plugin.active_downloads[did] = {'id': did, 'state': 'Initializing', 'job_id': None}
    return plugin


def _grab(conn_factory, download_id, job='SABnzbd_nzo_1', status=None, ready=False):
    c = conn_factory()
    record_grab(c, download_id, 'usenet', title='Artist - Album',
                context={'flow': 'track', **({'removal_ready': True} if ready else {})})
    update_grab(c, download_id, external_job_id=job, status=status)
    c.commit()
    c.close()


# ── submit once ───────────────────────────────────────────────────────────────

def test_three_tracks_of_one_release_send_it_to_the_client_once(monkeypatch, release):
    gate = threading.Event()
    client = _Client(release, gate=gate)
    plugin = _plugin(monkeypatch, client)
    threads = [threading.Thread(target=plugin._download_thread, args=(did, NZB))
               for did in ('t1', 't2', 't3')]
    for t in threads:
        t.start()
    gate.set()   # the first submit lands only once all three are asking
    for t in threads:
        t.join(10)

    assert client.submitted == [NZB]
    rows = [plugin.active_downloads[d] for d in ('t1', 't2', 't3')]
    assert {r['job_id'] for r in rows} == {'SABnzbd_nzo_1'}
    for r in rows:
        assert r['state'] == 'Completed, Succeeded'
        # every track sees the whole release; post-processing picks its own
        assert len(r['audio_files']) == 3


def test_a_track_that_asks_after_the_download_finished_reuses_it(monkeypatch, release):
    client = _Client(release)
    plugin = _plugin(monkeypatch, client)
    plugin._download_thread('t1', NZB)
    plugin._download_thread('t2', NZB)
    assert client.submitted == [NZB]
    assert plugin.active_downloads['t2']['state'] == 'Completed, Succeeded'


def test_another_release_is_its_own_job(monkeypatch, release):
    client = _Client(release)
    plugin = _plugin(monkeypatch, client)
    plugin._download_thread('t1', NZB)
    plugin._download_thread('t2', 'https://indexer.invalid/other.nzb')
    assert len(client.submitted) == 2


def test_a_refused_nzb_fails_its_followers_and_is_not_remembered(monkeypatch, release):
    gate = threading.Event()
    client = _Client(release, refuse=True, gate=gate)
    plugin = _plugin(monkeypatch, client)
    threads = [threading.Thread(target=plugin._download_thread, args=(did, NZB))
               for did in ('t1', 't2')]
    for t in threads:
        t.start()
    gate.set()
    for t in threads:
        t.join(10)
    assert client.submitted == [NZB]
    assert plugin.active_downloads['t1']['state'] == 'Completed, Errored'
    assert plugin.active_downloads['t2']['state'] == 'Completed, Errored'
    # a later request tries the client again
    client.refuse = False
    plugin._download_thread('t3', NZB)
    assert client.submitted == [NZB, NZB]


# ── remove completed waits for the last track ─────────────────────────────────

def test_the_job_is_removed_only_once_every_track_imported(grabs_db, monkeypatch, release):
    client = _Client(release)
    monkeypatch.setattr(usenet, 'get_active_usenet_adapter', lambda: client)
    monkeypatch.setattr(usenet, 'run_async', asyncio.run)
    monkeypatch.setattr(usenet, '_remove_completed_mode', lambda: 'files')
    for did in ('t1', 't2', 't3'):
        _grab(grabs_db, did)
    assert usenet.remove_imported_usenet_job('t1') is False
    assert usenet.remove_imported_usenet_job('t2') is False
    assert client.removed == []
    assert usenet.remove_imported_usenet_job('t3') is True
    assert client.removed == ['SABnzbd_nzo_1']


def test_a_track_that_never_imported_keeps_the_job(grabs_db, monkeypatch, release):
    # the job holds the only copy of the track that didn't import
    client = _Client(release)
    monkeypatch.setattr(usenet, 'get_active_usenet_adapter', lambda: client)
    monkeypatch.setattr(usenet, 'run_async', asyncio.run)
    monkeypatch.setattr(usenet, '_remove_completed_mode', lambda: 'files')
    _grab(grabs_db, 't1')
    _grab(grabs_db, 't2', status='completed')   # downloaded, import failed
    assert usenet.remove_imported_usenet_job('t1') is False
    assert client.removed == []


def test_a_cancelled_or_failed_track_does_not_hold_the_job(grabs_db, monkeypatch, release):
    client = _Client(release)
    monkeypatch.setattr(usenet, 'get_active_usenet_adapter', lambda: client)
    monkeypatch.setattr(usenet, 'run_async', asyncio.run)
    monkeypatch.setattr(usenet, '_remove_completed_mode', lambda: 'files')
    _grab(grabs_db, 't1')
    _grab(grabs_db, 't2', status='cancelled')
    _grab(grabs_db, 't3', status='failed')
    assert usenet.remove_imported_usenet_job('t1') is True


# ── cancel lets go, the job stays ─────────────────────────────────────────────

def test_cancelling_one_track_leaves_the_shared_job_for_the_others(grabs_db, monkeypatch, release):
    client = _Client(release)
    plugin = _plugin(monkeypatch, client)
    for did in ('t1', 't2'):
        _grab(grabs_db, did)
        plugin.active_downloads[did].update(job_id='SABnzbd_nzo_1', state='InProgress, Downloading')
    assert asyncio.run(plugin.cancel_download('t1', remove=True)) is True
    assert client.removed == []


def test_cancelling_the_last_track_on_a_job_still_removes_it(grabs_db, monkeypatch, release):
    client = _Client(release)
    plugin = _plugin(monkeypatch, client)
    _grab(grabs_db, 't1')
    _grab(grabs_db, 't2', status='cancelled')
    plugin.active_downloads['t1'].update(job_id='SABnzbd_nzo_1', state='InProgress, Downloading')
    assert asyncio.run(plugin.cancel_download('t1', remove=True)) is True
    assert client.removed == ['SABnzbd_nzo_1']
