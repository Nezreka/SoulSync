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


def test_different_indexer_urls_for_same_release_submit_once(monkeypatch, release):
    """Two tracks picking the same structured release from different indexers
    (or fresh Prowlarr tokens) share one client job via release_identity."""
    gate = threading.Event()
    client = _Client(release, gate=gate)
    plugin = _plugin(monkeypatch, client)
    title = 'Example_Artist-Example_Album-WEB-FLAC-2023-GROUP'
    for did in ('t1', 't2'):
        plugin.active_downloads[did].update(
            release_title=title,
            display_name=title,
            size=314_572_800,
            categories=[{'id': 3040}],
        )

    url_a = 'https://indexer-a.invalid/download?id=111'
    url_b = 'https://indexer-b.invalid/download?id=222'
    t1 = threading.Thread(target=plugin._download_thread, args=('t1', url_a))
    t2 = threading.Thread(target=plugin._download_thread, args=('t2', url_b))
    t1.start()
    t2.start()
    gate.set()
    t1.join(10)
    t2.join(10)

    assert len(client.submitted) == 1
    assert plugin.active_downloads['t1']['job_id'] == 'SABnzbd_nzo_1'
    assert plugin.active_downloads['t2']['job_id'] == 'SABnzbd_nzo_1'
    assert plugin.active_downloads['t1']['state'] == 'Completed, Succeeded'
    assert plugin.active_downloads['t2']['state'] == 'Completed, Succeeded'


class _InspectableClient(_Client):
    def __init__(self, folder, existing):
        super().__init__(folder)
        self.existing = list(existing)

    async def get_all(self):
        return list(self.existing)


def test_existing_active_or_on_disk_client_job_is_adopted_without_resubmitting(
    grabs_db, monkeypatch, release, tmp_path
):
    title = 'Example_Artist-Example_Album-WEB-FLAC-2023-GROUP'
    size = 314_572_800
    _grab(grabs_db, 'before', job='SABnzbd_nzo_existing')
    _grab(grabs_db, 'long ago', job='SABnzbd_nzo_stale', status='completed')

    # 1. Active downloading job in client -> adopted without add_nzb
    live_job = SimpleNamespace(
        id='SABnzbd_nzo_existing',
        name=f'{title}.nzb',
        state='downloading',
        size=size,
        save_path=None,
        removed_by_user=False,
    )
    client = _InspectableClient(release, [live_job])
    plugin = _plugin(monkeypatch, client)
    plugin.active_downloads['t1'].update(
        release_title=title, display_name=title, size=size, categories=[{'id': 3040}],
    )
    plugin._download_thread('t1', 'https://indexer.invalid/fresh.nzb')
    assert client.submitted == []
    assert plugin.active_downloads['t1']['job_id'] == 'SABnzbd_nzo_existing'
    assert plugin.active_downloads['t1']['state'] == 'Completed, Succeeded'

    # 2. Completed history job whose save_path was deleted from disk -> NOT adopted
    usenet._shared_jobs.clear()
    gone_dir = tmp_path / 'deleted_folder'
    stale_history_job = SimpleNamespace(
        id='SABnzbd_nzo_stale',
        name=title,
        state='completed',
        size=size,
        save_path=str(gone_dir),
        removed_by_user=False,
    )
    client2 = _InspectableClient(release, [stale_history_job])
    plugin2 = _plugin(monkeypatch, client2)
    plugin2.active_downloads['t1'].update(
        release_title=title, display_name=title, size=size, categories=[{'id': 3040}],
    )
    plugin2._download_thread('t1', 'https://indexer.invalid/fresh2.nzb')
    assert client2.submitted == ['https://indexer.invalid/fresh2.nzb']
    assert plugin2.active_downloads['t1']['job_id'] == 'SABnzbd_nzo_1'


TITLE = 'Example_Artist-Example_Album-WEB-FLAC-2023-GROUP'
SIZE = 314_572_800


def _job(job_id, state='downloading', folder=None):
    return SimpleNamespace(id=job_id, name=TITLE, state=state, size=SIZE,
                           save_path=str(folder) if folder else None, removed_by_user=False)


def _asks_for(monkeypatch, client):
    usenet._shared_jobs.clear()
    plugin = _plugin(monkeypatch, client)
    plugin.active_downloads['t1'].update(release_title=TITLE, display_name=TITLE, size=SIZE,
                                         categories=[{'id': 3040}])
    plugin._download_thread('t1', NZB)
    return plugin.active_downloads['t1']


def test_a_job_another_program_sent_is_never_followed(grabs_db, monkeypatch, release):
    """Lidarr on the same client has the same release: following its job would
    let Remove Completed or a cancel take Lidarr's files."""
    client = _InspectableClient(release, [_job('lidarrs')])
    assert _asks_for(monkeypatch, client)['job_id'] == 'SABnzbd_nzo_1'
    assert client.submitted == [NZB]


def test_a_job_that_is_being_cancelled_is_not_followed(grabs_db, monkeypatch, release):
    _grab(grabs_db, 'before', job='going', status='cancel_pending')
    client = _InspectableClient(release, [_job('going')])
    assert _asks_for(monkeypatch, client)['job_id'] == 'SABnzbd_nzo_1'


def test_a_finished_job_with_nothing_left_in_its_folder_is_downloaded_again(
        grabs_db, monkeypatch, release, tmp_path):
    """an importer moved the files and left the folder: following that job
    failed on every retry"""
    _grab(grabs_db, 'before', job='emptied', status='completed')
    emptied = tmp_path / 'emptied'
    emptied.mkdir()
    (emptied / 'cover.jpg').write_bytes(b'x')
    client = _InspectableClient(release, [_job('emptied', 'completed', emptied)])
    assert _asks_for(monkeypatch, client)['job_id'] == 'SABnzbd_nzo_1'

    # with the songs still there it's used
    client = _InspectableClient(release, [_job('emptied', 'completed', release)])
    assert _asks_for(monkeypatch, client)['job_id'] == 'emptied'
    assert client.submitted == []


def test_an_album_keeps_the_job_while_a_track_still_needs_it(grabs_db, monkeypatch, release):
    client = _Client(release)
    monkeypatch.setattr(usenet, 'get_active_usenet_adapter', lambda: client)
    monkeypatch.setattr(usenet, 'run_async', asyncio.run)
    monkeypatch.setattr(usenet, '_remove_completed_mode', lambda: 'history')
    c = grabs_db()
    record_grab(c, 'the album', 'usenet', title='Artist - Album', context={'flow': 'album_bundle'})
    update_grab(c, 'the album', external_job_id='SABnzbd_nzo_1', status='completed')
    c.commit()
    c.close()
    _grab(grabs_db, 't1')
    assert usenet.remove_imported_album_job('SABnzbd_nzo_1') is False
    assert client.removed == []

    # the album's own row doesn't hold it back
    c = grabs_db()
    update_grab(c, 't1', status='failed')
    c.commit()
    c.close()
    assert usenet.remove_imported_album_job('SABnzbd_nzo_1') is True
    assert client.removed == ['SABnzbd_nzo_1']
