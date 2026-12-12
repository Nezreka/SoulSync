"""A torrent/usenet release grabbed straight from search is imported.

before: the basic search sent these down the direct route (no batch, no task),
and nothing ever imported them: the status sweep only covers soulseek and the
streaming sources, the usenet monitor only imports request-bound grabs, and the
torrent plugin only collects the audio files. the release sat in the client.

now the dispatched release is adopted into a one-task batch and post-processing
imports every audio file of it (core/downloads/release_pick.py). the client
chain tests run each adapter's own parser on a response shaped like the real
API, then the plugin's real completion step, then the import.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.downloads import post_processing as pp
from core.downloads import release_pick as rp
from core.downloads.release_import import ReleaseFile
from core.runtime_state import download_batches, download_tasks, matched_downloads_context, tasks_lock


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _release(tmp_path: Path, name: str, files) -> Path:
    folder = tmp_path / 'client' / name
    folder.mkdir(parents=True)
    for f in files:
        (folder / f).write_bytes(b'fLaC' + f.encode())
    return folder


def _reader(tags=None):
    """read_release_file stand-in: tags by file name, title from the stem"""
    tags = tags or {}

    def read(path):
        name = os.path.basename(path)
        t = tags.get(name, {})
        return ReleaseFile(str(path), t.get('title', Path(path).stem), t.get('artist', ''),
                           t.get('album', ''), t.get('track_number', 0), t.get('disc_number', 0),
                           t.get('duration_ms', 0), bool(t))
    return read


class _Pipeline:
    """process_release_file stand-in: files a simple download into
    <library>/<album>/<name> like the simple branch, or refuses a file"""

    def __init__(self, library: Path, refuse=()):
        self.library = library
        self.refuse = set(refuse)
        self.calls = []

    def __call__(self, key, ctx, path):
        self.calls.append((key, dict(ctx), path))
        assert key in matched_downloads_context        # registered while it runs
        name = os.path.basename(path)
        if name in self.refuse:
            ctx['_quarantine_entry_id'] = 7
            ctx['_quarantine_reject_reason'] = 'Quality filter: below the profile'
            return
        sr = ctx['search_result']
        dest = self.library / (sr.get('album') or '') / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(path, dest)
        ctx['_final_path'] = str(dest)
        ctx['_pipeline_import_succeeded'] = True


def _copy(transfer):
    def copy(src, _dir):
        return pp._copy_release_audio_to_transfer(src, str(transfer))
    return copy


def _plain_context(username='torrent', **plan_kw):
    ctx = {
        'search_result': {'username': username, 'filename': 'tok||Artist - Album (2020) [FLAC]',
                          'is_simple_download': True},
        'profile_id': 3, 'library_owner_id': None, 'batch_id': 'b-1', 'task_id': 't-1',
    }
    ctx[rp.RELEASE_PICK_KEY] = rp.release_pick_plan(
        None, release_artist='Artist', release_album='Album', **plan_kw)
    return ctx


# ---------------------------------------------------------------------------
# the plan
# ---------------------------------------------------------------------------

def test_plain_and_album_grabs_import_the_whole_release_a_track_grab_its_track():
    assert rp.release_pick_plan(None)['mode'] == rp.MODE_WHOLE
    album = rp.release_pick_plan({'album_id': 4, 'track_id': None}, album_tracks=[{'track_title': 'A'}])
    assert album['mode'] == rp.MODE_WHOLE and album['lib2_album_tracks'] == [{'track_title': 'A'}]
    track = rp.release_pick_plan({'album_id': 4, 'track_id': 9}, album_tracks=[{'track_title': 'A'}])
    assert track['mode'] == rp.MODE_REQUESTED and track['lib2_album_tracks'] == []


def test_only_torrent_and_usenet_are_release_picks():
    assert rp.is_release_pick_source('torrent') and rp.is_release_pick_source('USENET')
    for source in ('soulseek-user', 'youtube', 'lidarr', '', None):
        assert not rp.is_release_pick_source(source)


# ---------------------------------------------------------------------------
# adoption into a batch
# ---------------------------------------------------------------------------

def test_a_dispatched_release_becomes_a_watched_one_task_batch():
    started = []
    ctx = _plain_context()
    ctx.pop('task_id'), ctx.pop('batch_id')
    batch_id, task_id = rp.adopt_release_grab(
        download_id='dl-9', username='torrent', filename='tok||Artist - Album (2020) [FLAC]', size=500,
        context=ctx, profile_id=3, start_monitoring=started.append)
    try:
        with tasks_lock:
            task = dict(download_tasks[task_id])
            batch = dict(download_batches[batch_id])
        assert started == [batch_id]
        assert task['status'] == 'downloading' and task['download_id'] == 'dl-9'
        assert task['username'] == 'torrent' and task['filename'].startswith('tok||')
        assert batch['queue'] == [task_id] and batch['release_pick'] is True
        assert batch['playlist_name'] == 'Artist - Album (2020) [FLAC]'
        assert ctx['task_id'] == task_id and ctx['batch_id'] == batch_id
    finally:
        with tasks_lock:
            download_tasks.pop(task_id, None)
            download_batches.pop(batch_id, None)


# ---------------------------------------------------------------------------
# importing the whole release
# ---------------------------------------------------------------------------

def test_a_plain_pick_imports_every_file_as_is(tmp_path):
    rel = _release(tmp_path, 'Artist - Album (2020) [FLAC]', ['01 One.flac', '02 Two.flac', 'cover.flac'])
    library, transfer = tmp_path / 'library', tmp_path / 'library'
    pipe = _Pipeline(library)
    tags = {'01 One.flac': {'title': 'One', 'artist': 'Artist', 'album': 'Album', 'track_number': 1}}
    result = rp.import_whole_release('ctx', _plain_context(), [str(p) for p in rel.iterdir()], str(transfer),
                                     process_file=pipe, copy_file=_copy(transfer), read_file=_reader(tags))
    assert result.total == 3 and result.imported == 3 and result.ok and result.complete
    assert (library / 'Album' / '01 One.flac').exists()
    for _key, ctx, _path in pipe.calls:
        sr = ctx['search_result']
        assert sr['is_simple_download'] is True and sr['username'] == 'torrent'
        assert ctx['batch_id'] == 'b-1' and 'task_id' not in ctx      # only the release task reports
        assert ctx['profile_id'] == 3 and ctx['track_info']['_simple_download'] is True
    first = pipe.calls[0][1]['search_result']
    assert (first['title'], first['artist'], first['album']) == ('One', 'Artist', 'Album')
    untagged = pipe.calls[1][1]['search_result']
    assert untagged['title'] == 'Two' and untagged['artist'] == 'Artist'      # release fills the gaps
    assert all(Path(p).exists() for p in rel.iterdir())                        # originals stay for seeding
    assert not any(k.startswith('ctx::release-file') for k in matched_downloads_context)
    # every copy went through the hidden staging folder, never the library root,
    # and no emptied copy folder is left behind
    assert all('.release-copies' in Path(path).parts for _k, _c, path in pipe.calls)
    copies = library / '.soulsync_atomic_staging' / '.release-copies'
    assert not copies.exists() or not any(copies.iterdir())


def test_an_album_grab_imports_only_the_files_of_its_tracks(tmp_path):
    rel = _release(tmp_path, 'Artist - Album', ['01 Intro.flac', '02 Song.flac', '99 Bonus Remix.flac'])
    library = tmp_path / 'library'
    pipe = _Pipeline(library)
    tracks = [
        {'track_id': 1, 'track_title': 'Intro', 'track_number': 1, 'artist_name': 'Artist', 'album_name': 'Album'},
        {'track_id': 2, 'track_title': 'Song', 'track_number': 2, 'artist_name': 'Artist', 'album_name': 'Album'},
    ]
    ctx = _plain_context()
    ctx[rp.RELEASE_PICK_KEY] = rp.release_pick_plan(
        {'album_id': 5, 'track_id': None, 'artist_name': 'Artist'}, album_tracks=tracks,
        album_name='Album', release_artist='Artist')
    tags = {'01 Intro.flac': {'title': 'Intro', 'track_number': 1},
            '02 Song.flac': {'title': 'Song', 'track_number': 2},
            '99 Bonus Remix.flac': {'title': 'Totally Different Thing', 'track_number': 9}}
    result = rp.import_whole_release('ctx', ctx, [str(p) for p in rel.iterdir()], str(library),
                                     process_file=pipe, copy_file=_copy(library), read_file=_reader(tags))
    assert result.imported == 2
    assert [name for name, _ in result.left_out] == ['99 Bonus Remix.flac']
    assert result.ok and result.complete            # a left-out file is not a failure
    titles = {c[1]['lib2_entity']['track_title'] for c in pipe.calls}
    assert titles == {'Intro', 'Song'}              # never filed under a wrong track
    assert result.summary() == 'imported 2 of 3; 1 left out: 99 Bonus Remix.flac: names none of the album tracks'


def test_a_file_gone_from_the_client_and_a_refused_file_are_reported(tmp_path):
    rel = _release(tmp_path, 'R', ['a.flac', 'b.flac', 'c.flac'])
    library = tmp_path / 'library'
    pipe = _Pipeline(library, refuse={'b.flac'})
    files = [str(p) for p in sorted(rel.iterdir())]
    os.remove(files[2])                              # the client removed it after seeding
    result = rp.import_whole_release('ctx', _plain_context(), files, str(library),
                                     process_file=pipe, copy_file=_copy(library), read_file=_reader())
    assert result.imported == 1 and result.ok and not result.complete
    reasons = dict(result.failed)
    assert reasons['c.flac'] == 'the file was gone from the client'
    assert reasons['b.flac'] == 'Quality filter: below the profile'
    assert not (library / 'b.flac').exists()         # the refused copy never stays loose in the library
    staged = library / '.soulsync_atomic_staging' / '.release-copies'
    assert not list(staged.rglob('b.flac'))          # nor in staging: the client still has the original
    assert 'not imported' in result.summary()


def test_a_refused_copy_whose_original_vanished_is_kept_for_the_recycle_bin(tmp_path):
    rel = _release(tmp_path, 'R', ['only.flac'])
    library = tmp_path / 'library'
    original = rel / 'only.flac'

    def refuse_and_lose_original(key, ctx, path):
        os.remove(original)                          # the client dropped it meanwhile
        ctx['_quarantine_reject_reason'] = 'Audio guard: too short'

    result = rp.import_whole_release('ctx', _plain_context(), [str(original)], str(library),
                                     process_file=refuse_and_lose_original, copy_file=_copy(library),
                                     read_file=_reader())
    assert not result.ok
    left = list((library / '.soulsync_atomic_staging' / '.release-copies').rglob('only.flac'))
    assert len(left) == 1                            # the only copy left: never deleted here


def test_an_import_that_raises_is_that_files_failure_not_the_releases(tmp_path):
    rel = _release(tmp_path, 'R', ['a.flac', 'b.flac'])
    library = tmp_path / 'library'
    good = _Pipeline(library)

    def flaky(key, ctx, path):
        if path.endswith('a.flac'):
            raise RuntimeError('tag write exploded')
        good(key, ctx, path)

    result = rp.import_whole_release('ctx', _plain_context(), [str(p) for p in rel.iterdir()], str(library),
                                     process_file=flaky, copy_file=_copy(library), read_file=_reader())
    assert result.imported == 1 and dict(result.failed)['a.flac'] == 'tag write exploded'
    assert not (library / 'a.flac').exists()


# ---------------------------------------------------------------------------
# the post-processing hook
# ---------------------------------------------------------------------------

class _Deps:
    def __init__(self, library: Path, refuse=()):
        self.process_release_file = _Pipeline(library, refuse)
        self.post_process_with_verification = None
        self.completed = []
        self.docker_resolve_path = lambda p: p
        self.download_orchestrator = None

    def mark_task_completed(self, task_id, _info):
        download_tasks[task_id]['status'] = 'completed'

    def on_download_completed(self, batch_id, task_id, ok):
        self.completed.append((batch_id, task_id, ok))


@pytest.fixture
def task():
    with tasks_lock:
        download_tasks['t-1'] = {'status': 'post_processing', 'username': 'torrent', 'track_info': {}}
    yield download_tasks['t-1']
    with tasks_lock:
        download_tasks.pop('t-1', None)


def test_the_hook_imports_the_release_and_completes_the_task(tmp_path, task, monkeypatch):
    import core.runtime_state as runtime_state
    feed = []
    monkeypatch.setattr(runtime_state, 'add_activity_item', lambda *a, **k: feed.append(a))
    task['filename'] = 'tok||Artist - Album'
    rel = _release(tmp_path, 'Artist - Album', ['1.flac', '2.flac', 'notes.txt'])
    deps = _Deps(tmp_path / 'library')
    matched_downloads_context['torrent::tok'] = ctx = _plain_context()
    handled = pp._finish_whole_release_pick('t-1', 'b-1', task, 'torrent::tok', ctx,
                                            [str(p) for p in rel.iterdir()], str(tmp_path / 'library'),
                                            deps, 'dl-1')
    assert handled is True
    assert task['status'] == 'completed' and task['release_summary'] == 'imported 2 of 2'
    assert deps.completed == [('b-1', 't-1', True)]
    assert 'torrent::tok' not in matched_downloads_context
    assert feed == [("", "Release Imported", "Artist - Album: imported 2 of 2", "Now")]


def test_nothing_imported_fails_the_task_with_the_reason(tmp_path, task):
    rel = _release(tmp_path, 'R', ['x.flac'])
    deps = _Deps(tmp_path / 'library', refuse={'x.flac'})
    handled = pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context(),
                                            [str(p) for p in rel.iterdir()], str(tmp_path / 'library'),
                                            deps, 'dl-1')
    assert handled and task['status'] == 'failed'
    assert task['error_message'].startswith('Not imported:') and 'Quality filter' in task['error_message']
    assert deps.completed == [('b-1', 't-1', False)]


def test_a_release_with_no_audio_is_not_imported(tmp_path, task):
    deps = _Deps(tmp_path / 'library')
    assert pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context(), ['/x/readme.nfo'],
                                         str(tmp_path), deps, 'dl-1')
    assert task['status'] == 'failed' and 'no audio files in the torrent release' in task['error_message']


def test_other_release_tasks_keep_the_requested_track_import(tmp_path, task):
    deps = _Deps(tmp_path)
    requested = _plain_context()
    requested[rp.RELEASE_PICK_KEY]['mode'] = rp.MODE_REQUESTED
    for ctx in (requested, {'search_result': {}}, None):
        assert pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', ctx, ['/a.flac'],
                                             str(tmp_path), deps, 'dl-1') is False
    assert task['status'] == 'post_processing' and deps.completed == []


@pytest.mark.parametrize('refuse, removed', [((), True), ({'2.flac'}, False)])
def test_usenet_job_is_removed_only_when_every_file_imported(tmp_path, monkeypatch, refuse, removed):
    with tasks_lock:
        download_tasks['t-1'] = task = {'status': 'post_processing', 'username': 'usenet', 'track_info': {}}
    calls = []
    monkeypatch.setattr(pp, '_remove_imported_usenet_job', calls.append)
    try:
        rel = _release(tmp_path, 'R', ['1.flac', '2.flac'])
        deps = _Deps(tmp_path / 'library', refuse=refuse)
        pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context('usenet'),
                                      [str(p) for p in rel.iterdir()], str(tmp_path / 'library'), deps, 'nzo-1')
        assert calls == (['nzo-1'] if removed else [])
    finally:
        with tasks_lock:
            download_tasks.pop('t-1', None)


# ---------------------------------------------------------------------------
# each client, end to end: its API response -> its parser -> plugin completion
# -> the whole-release import
# ---------------------------------------------------------------------------

def _qbit():
    from core.torrent_clients.qbittorrent import QBittorrentAdapter
    a = QBittorrentAdapter.__new__(QBittorrentAdapter)
    a._url, a._username, a._password, a._category, a._save_path = 'http://q', 'u', 'p', 'soulsync', ''
    return a


def _transmission():
    from core.torrent_clients.transmission import TransmissionAdapter
    a = TransmissionAdapter.__new__(TransmissionAdapter)
    a._url, a._username, a._password, a._category, a._save_path = 'http://t', '', '', 'soulsync', ''
    a._session_id = None
    return a


def _deluge():
    from core.torrent_clients.deluge import DelugeAdapter
    a = DelugeAdapter.__new__(DelugeAdapter)
    a._url, a._password, a._category, a._save_path = 'http://d', 'p', 'soulsync', ''
    return a


def _torrent_api_response(client, save_dir: Path, name: str):
    """a finished, seeding torrent as each client's API reports it"""
    if client == 'qbittorrent':
        return _qbit(), {'hash': 'h1', 'name': name, 'state': 'stalledUP', 'progress': 1.0,
                         'size': 2048, 'downloaded': 2048, 'dlspeed': 0, 'upspeed': 10,
                         'num_seeds': 3, 'num_leechs': 0, 'eta': 8640000,
                         'save_path': str(save_dir), 'content_path': str(save_dir / name)}
    if client == 'transmission':
        return _transmission(), {'hashString': 'h1', 'name': name, 'status': 6, 'percentDone': 1.0,
                                 'totalSize': 2048, 'downloadedEver': 2048, 'rateDownload': 0,
                                 'rateUpload': 10, 'peersSendingToUs': 0, 'peersGettingFromUs': 1,
                                 'eta': -1, 'downloadDir': str(save_dir), 'errorString': ''}
    return _deluge(), {'hash': 'h1', 'name': name, 'state': 'Seeding', 'progress': 100.0,
                       'total_size': 2048, 'total_done': 2048, 'download_payload_rate': 0,
                       'upload_payload_rate': 10, 'num_seeds': 2, 'num_peers': 0, 'eta': 0,
                       'save_path': str(save_dir)}


@pytest.mark.parametrize('client', ['qbittorrent', 'transmission', 'deluge'])
def test_a_finished_torrent_from_each_client_is_imported(tmp_path, task, client):
    from core.download_plugins.torrent import TorrentDownloadPlugin
    name = 'Artist - Album (2020) [FLAC]'
    rel = _release(tmp_path, name, ['01 A.flac', '02 B.flac'])
    adapter, raw = _torrent_api_response(client, rel.parent, name)
    status = adapter._parse_status(raw)
    assert status.state in ('completed', 'seeding') and status.save_path == str(rel.parent)

    plugin = TorrentDownloadPlugin()
    plugin.active_downloads['dl-1'] = {
        'id': 'dl-1', 'filename': 'tok||' + name, 'username': 'torrent', 'display_name': name,
        'state': 'InProgress, Downloading', 'progress': 99.0, 'size': 2048, 'transferred': 2000,
        'speed': 0, 'file_path': None, 'audio_files': [], 'torrent_hash': None, 'error': None}
    plugin._finalize_download('dl-1', status.save_path, status.name)
    row = plugin.active_downloads['dl-1']
    assert row['state'] == 'Completed, Succeeded' and len(row['audio_files']) == 2

    deps = _Deps(tmp_path / 'library')
    assert pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context(), row['audio_files'],
                                         str(tmp_path / 'library'), deps, 'dl-1')
    assert task['status'] == 'completed' and deps.completed == [('b-1', 't-1', True)]
    assert {c[1]['search_result']['filename'] for c in deps.process_release_file.calls} == {'01 A.flac', '02 B.flac'}


def _sab():
    from core.usenet_clients.sabnzbd import SABnzbdAdapter
    a = SABnzbdAdapter.__new__(SABnzbdAdapter)
    a._url, a._api_key, a._category = 'http://s', 'k', 'soulsync'
    return a


def _nzbget():
    from itertools import count

    from core.usenet_clients.nzbget import NZBGetAdapter
    a = NZBGetAdapter.__new__(NZBGetAdapter)
    a._id_counter, a._url, a._username, a._password, a._category = count(1), 'http://n', 'u', 'p', 'soulsync'
    return a


@pytest.mark.parametrize('client', ['sabnzbd', 'nzbget'])
def test_a_finished_usenet_job_from_each_client_is_imported(tmp_path, monkeypatch, client):
    from core.download_plugins.usenet import UsenetDownloadPlugin
    name = 'Artist - Album (2020) [FLAC]'
    rel = _release(tmp_path, name, ['01 A.flac', '02 B.flac'])
    if client == 'sabnzbd':
        status = _sab()._parse_history_slot({
            'nzo_id': 'SABnzbd_nzo_1', 'name': name, 'status': 'Completed', 'category': 'soulsync',
            'bytes': 2048, 'storage': str(rel), 'path': str(rel), 'fail_message': ''})
    else:
        status = _nzbget()._parse_history({
            'NZBID': 12, 'Name': name, 'Status': 'SUCCESS/UNPACK', 'Category': 'soulsync',
            'FileSizeMB': 2, 'FinalDir': '', 'DestDir': str(rel)})
    assert status.state == 'completed' and status.save_path == str(rel)

    plugin = UsenetDownloadPlugin()
    monkeypatch.setattr(plugin, '_persist_terminal_grab', lambda *a, **k: None)
    plugin.active_downloads['dl-1'] = {
        'id': 'dl-1', 'filename': 'tok||' + name, 'username': 'usenet', 'display_name': name,
        'state': 'InProgress, Downloading', 'progress': 99.0, 'size': 2048, 'transferred': 2000,
        'speed': 0, 'file_path': None, 'audio_files': [], 'error': None}
    plugin._finalize_download('dl-1', status.save_path)
    row = plugin.active_downloads['dl-1']
    assert row['state'] == 'Completed, Succeeded' and len(row['audio_files']) == 2

    removed = []
    monkeypatch.setattr(pp, '_remove_imported_usenet_job', removed.append)
    with tasks_lock:
        download_tasks['t-1'] = task = {'status': 'post_processing', 'username': 'usenet', 'track_info': {}}
    try:
        deps = _Deps(tmp_path / 'library')
        assert pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context('usenet'),
                                             row['audio_files'], str(tmp_path / 'library'), deps, 'dl-1')
        assert task['status'] == 'completed' and removed == ['dl-1']
    finally:
        with tasks_lock:
            download_tasks.pop('t-1', None)
