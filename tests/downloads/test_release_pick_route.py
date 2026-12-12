"""/api/download: a torrent/usenet pick from the basic search is adopted into a
one-task batch the monitor watches, with its release plan on the context, and
gets no bare quick-download card (the batch is its card)."""

from __future__ import annotations

import pytest

web_server = pytest.importorskip('web_server')

from core.downloads import release_pick as rp  # noqa: E402
from core.runtime_state import download_batches, download_tasks, matched_downloads_context, tasks_lock  # noqa: E402


class _Orchestrator:
    def __init__(self):
        self.calls = []

    async def download(self, username, filename, size=0):
        self.calls.append((username, filename, size))
        return f'dl-{len(self.calls)}'

    class registry:  # noqa: N801 - mirrors the real attribute
        @staticmethod
        def get_spec(_name):
            return None


@pytest.fixture
def route(monkeypatch):
    orch = _Orchestrator()
    watched, cards = [], []
    monkeypatch.setattr(web_server, 'download_orchestrator', orch)
    monkeypatch.setattr(web_server.download_monitor, 'start_monitoring', watched.append)
    monkeypatch.setattr(web_server, '_track_quick_download', lambda *a, **k: cards.append(a))
    monkeypatch.setattr(web_server, 'add_activity_item', lambda *a, **k: None)
    monkeypatch.setattr(web_server, 'check_download_permission', lambda: None)
    client = web_server.app.test_client()
    with client.session_transaction() as s:
        s['profile_id'] = 1
    before_batches = set(download_batches)
    yield client, orch, watched, cards
    with tasks_lock:
        for bid in set(download_batches) - before_batches:
            for tid in download_batches[bid].get('queue', []):
                download_tasks.pop(tid, None)
            download_batches.pop(bid, None)
    for key in [k for k in matched_downloads_context if k.startswith(('torrent::', 'usenet::'))]:
        matched_downloads_context.pop(key, None)


def _context_for(username, filename):
    return matched_downloads_context[web_server._make_context_key(username, filename)]


@pytest.mark.parametrize('username', ['torrent', 'usenet'])
def test_a_release_track_result_becomes_a_watched_batch(route, username):
    client, orch, watched, cards = route
    filename = 'tok123||Artist - Album (2020) [FLAC]'
    resp = client.post('/api/download', json={
        'result_type': 'track', 'username': username, 'filename': filename, 'size': 900,
        'title': 'Album', 'artist': 'Artist'})
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] and body.get('batch_id')
    assert orch.calls == [(username, filename, 900)]
    assert watched == [body['batch_id']] and cards == []
    with tasks_lock:
        (task_id,) = download_batches[body['batch_id']]['queue']
        task = dict(download_tasks[task_id])
    assert task['status'] == 'downloading' and task['download_id'] == 'dl-1'
    assert task['username'] == username and task['filename'] == filename
    ctx = _context_for(username, filename)
    assert ctx[rp.RELEASE_PICK_KEY]['mode'] == rp.MODE_WHOLE
    assert ctx['task_id'] == task_id and ctx['batch_id'] == body['batch_id']


def test_a_release_album_result_becomes_a_watched_batch(route):
    client, orch, watched, cards = route
    filename = 'albtok||Artist - Album (2020) [FLAC]'
    resp = client.post('/api/download', json={
        'result_type': 'album', 'album_title': 'Album',
        'tracks': [{'username': 'torrent', 'filename': filename, 'size': 900,
                    'title': 'Album', 'artist': 'Artist'}]})
    assert resp.status_code == 200 and resp.get_json()['success']
    assert len(watched) == 1 and cards == []
    ctx = _context_for('torrent', filename)
    plan = ctx[rp.RELEASE_PICK_KEY]
    assert plan['mode'] == rp.MODE_WHOLE and plan['release_album'] == 'Album'
    with tasks_lock:
        batch = download_batches[watched[0]]
    assert batch['release_pick'] is True and batch['playlist_name'] == 'Album'


def test_a_soulseek_pick_still_takes_the_pinned_path(route, monkeypatch):
    client, orch, watched, cards = route
    dispatched = []
    monkeypatch.setattr(web_server._pinned_batch, 'dispatch_pinned_batch',
                        lambda batch_id, task_ids, deps: dispatched.append(batch_id))
    resp = client.post('/api/download', json={
        'result_type': 'track', 'username': 'someuser', 'filename': 'Music/A/01 x.flac', 'size': 5,
        'title': 'x', 'artist': 'A'})
    assert resp.status_code == 200 and dispatched and orch.calls == []


def test_a_members_release_grab_resolves_under_the_members_binding(route, monkeypatch):
    """the member's candidate token is only good under the member's binding:
    the dispatch must run in the request, not in an admin background worker"""
    from core.download_plugins.candidate_store import CandidateStore, candidate_binding

    import os

    client, orch, watched, cards = route
    member = web_server.get_database().create_profile(name=f'member_{os.urandom(3).hex()}')
    assert member and member != 1
    store = CandidateStore()
    with candidate_binding(member, result_kind='track'):
        token = store.put('magnet:?xt=urn:btih:abc', result_kind='track')
    with candidate_binding(1, result_kind='track'):
        assert store.resolve(token) is None           # the admin can't use it
    resolved = []

    async def download(username, filename, size=0):
        resolved.append(store.resolve(filename.split('||', 1)[0]))
        return 'dl-m'

    monkeypatch.setattr(orch, 'download', download)
    try:
        with client.session_transaction() as s:
            s['profile_id'] = member
        resp = client.post('/api/download', json={
            'result_type': 'track', 'username': 'torrent', 'filename': f'{token}||Artist - Album',
            'size': 9, 'title': 'Album', 'artist': 'Artist'})
        body = resp.get_json()
        assert resp.status_code == 200 and body['success'] and body.get('batch_id')
        assert resolved == ['magnet:?xt=urn:btih:abc']
        with tasks_lock:
            batch = download_batches[body['batch_id']]
        assert batch.get('profile_id') == member
    finally:
        web_server.get_database().delete_profile(member)


def test_an_adoption_failure_after_dispatch_never_500s_or_grabs_twice(route, monkeypatch):
    client, orch, watched, cards = route

    def boom(**_kw):
        raise RuntimeError('batch store broke')

    monkeypatch.setattr(rp, 'adopt_release_grab', boom)
    resp = client.post('/api/download', json={
        'result_type': 'track', 'username': 'torrent', 'filename': 'tok9||R', 'size': 1,
        'title': 'R', 'artist': 'A'})
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] and 'Import page' in body['warning']
    assert orch.calls == [('torrent', 'tok9||R', 1)]         # one grab, not a retry
    resp = client.post('/api/download', json={
        'result_type': 'album', 'album_title': 'R',
        'tracks': [{'username': 'torrent', 'filename': 'tok10||R', 'size': 1, 'title': 'R', 'artist': 'A'}]})
    body = resp.get_json()
    assert resp.status_code == 200 and body['success'] and body['warning'] and 'batch_id' not in body


def test_an_album_release_response_names_its_batch(route):
    client, orch, watched, cards = route
    resp = client.post('/api/download', json={
        'result_type': 'album', 'album_title': 'Album',
        'tracks': [{'username': 'usenet', 'filename': 'nz||Artist - Album', 'size': 3,
                    'title': 'Album', 'artist': 'Artist'}]})
    body = resp.get_json()
    assert body['batch_id'] == watched[0] and body['batch_ids'] == watched
