"""The routes behind the library's Interactive Search outside the library:
an entity search without text, and the library track a failed download is for."""

from __future__ import annotations

from contextlib import closing

import pytest

pytest.importorskip("flask")

import web_server  # noqa: E402
from core.runtime_state import download_tasks  # noqa: E402
from tests.downloads.test_inspector_routes import _hit, _Source, env  # noqa: E402,F401


def _library_track(db) -> int:
    with closing(db._get_connection()) as conn:
        artist = conn.execute("INSERT INTO lib2_artists(name) VALUES('Mazzy Star')").lastrowid
        album = conn.execute(
            "INSERT INTO lib2_albums(primary_artist_id, title) VALUES(?, 'So Tonight That I Might See')",
            (artist,)).lastrowid
        track = conn.execute(
            "INSERT INTO lib2_tracks(album_id, title, duration) VALUES(?, 'Fade Into You', 238000)",
            (album,)).lastrowid
        conn.commit()
    return track


def test_a_failed_download_names_its_library_track(env):  # noqa: F811
    track_id = _library_track(env['db'])
    client = env['client']
    download_tasks['linked'] = {'status': 'failed', 'track_info': {
        'name': 'Fade Into You', 'source_info': f'{{"lib2_track_id": {track_id}}}'}}
    download_tasks['entity'] = {'status': 'failed', 'track_info': {'lib2_entity': {'track_id': track_id}}}
    download_tasks['gone'] = {'status': 'failed', 'track_info': {'source_info': {'lib2_track_id': 99999}}}
    download_tasks['plain'] = {'status': 'failed', 'track_info': {'name': 'Fade Into You'}}

    def library_track(task):
        return client.get(f'/api/downloads/task/{task}/library-track').get_json()['track_id']

    assert library_track('linked') == track_id
    assert library_track('entity') == track_id
    assert library_track('gone') is None
    assert library_track('plain') is None
    assert client.get('/api/downloads/task/nope/library-track').status_code == 404


def test_an_entity_search_asks_what_an_automatic_download_asks(env, monkeypatch):  # noqa: F811
    from core.downloads.track_hint import current_track_hint

    track_id = _library_track(env['db'])
    hints = []

    class _HintedSource(_Source):
        async def search(self, query, timeout=20):
            hints.append(current_track_hint())
            return await super().search(query, timeout)

    source = _HintedSource(lambda: [
        _hit(),
        _hit(username='bob', filename='Mazzy Star/Live/03 - Fade Into You (Live).flac', title=None),
    ])

    class _Orch:
        def client(self, name):
            return source

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())

    body = env['client'].post('/api/search', json={
        'source': 'soulseek', 'lib2_track_id': track_id}).get_json()

    assert len(body['queries']) > 1
    assert sorted(source.queries) == sorted(body['queries'])
    assert body['target'] == {'title': 'Fade Into You', 'album': 'So Tonight That I Might See',
                              'artists': ['Mazzy Star'], 'duration_ms': 238_000}
    assert all(hint and hint['album'] == 'So Tonight That I Might See' for hint in hints)
    # every query found the same two files: they show once each
    verdicts = {row['username']: row['decision'] for row in body['results']}
    assert len(body['results']) == 2
    assert verdicts['alice']['accepted'] is True
    assert verdicts['bob'] == {**verdicts['bob'], 'accepted': False, 'code': 'version_conflict'}


def test_download_task_search_runs_query_ladder_and_verdicts_for_non_library_task(env, monkeypatch):  # noqa: F811
    from core.downloads.track_hint import current_track_hint

    hints = []

    class _HintedSource(_Source):
        async def search(self, query, timeout=20):
            hints.append(current_track_hint())
            return await super().search(query, timeout)

    source = _HintedSource(lambda: [
        _hit(),
        _hit(username='bob', filename='Mazzy Star/Live/03 - Fade Into You (Live).flac', title=None),
    ])

    class _Orch:
        def client(self, name):
            return source

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())
    download_tasks['plain-t'] = {
        'status': 'failed',
        'track_info': {
            'name': 'Fade Into You',
            'artists': [{'name': 'Mazzy Star'}],
            'album': {'name': 'So Tonight That I Might See'},
            'duration_ms': 238_000,
            'quality_profile_id': 7,
        },
    }

    resp = env['client'].post('/api/search', json={
        'source': 'soulseek', 'download_task_id': 'plain-t'})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert len(body['queries']) > 1
    assert body['target'] == {'title': 'Fade Into You', 'album': 'So Tonight That I Might See',
                              'artists': ['Mazzy Star'], 'duration_ms': 238_000}
    assert body['quality_profile_id'] == 7
    assert all(hint and hint['album'] == 'So Tonight That I Might See' for hint in hints)
    verdicts = {row['username']: row['decision'] for row in body['results']}
    assert verdicts['alice']['accepted'] is True
    assert verdicts['bob']['accepted'] is False and verdicts['bob']['code'] == 'version_conflict'


def test_download_task_search_errors(env):  # noqa: F811
    assert env['client'].post('/api/search', json={'download_task_id': 'missing'}).status_code == 404
    download_tasks['nameless'] = {'status': 'failed', 'track_info': {}}
    assert env['client'].post('/api/search', json={'download_task_id': 'nameless'}).status_code == 400


def test_wishlist_track_search_returns_verdicts_and_404_when_absent(env, monkeypatch):  # noqa: F811
    source = _Source(lambda: [
        _hit(),
        _hit(username='bob', filename='Mazzy Star/Live/03 - Fade Into You (Live).flac', title=None),
    ])

    class _Orch:
        def client(self, name):
            return source

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())
    assert env['client'].post('/api/search', json={'wishlist_track_id': 'sp-fade'}).status_code == 404

    assert env['db'].add_to_wishlist({
        'id': 'sp-fade', 'name': 'Fade Into You',
        'artists': [{'name': 'Mazzy Star'}],
        'album': {'name': 'So Tonight That I Might See'},
        'duration_ms': 238_000,
    }, source_type='review', profile_id=1)

    resp = env['client'].post('/api/search', json={
        'source': 'soulseek', 'wishlist_track_id': 'sp-fade'})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['target'] == {'title': 'Fade Into You', 'album': 'So Tonight That I Might See',
                              'artists': ['Mazzy Star'], 'duration_ms': 238_000}
    verdicts = {row['username']: row['decision'] for row in body['results']}
    assert verdicts['alice']['accepted'] is True
    assert verdicts['bob']['accepted'] is False and verdicts['bob']['code'] == 'version_conflict'


# ── #2751: one interactive search for a song, wherever it opens ─────────


def _soulseek_only(monkeypatch, source):
    class _Orch:
        def client(self, name):
            return source

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())


def test_a_retyped_title_and_artist_are_what_the_search_asks_and_judges(env, monkeypatch):  # noqa: F811
    source = _Source(lambda: [_hit(), _hit(
        username='bob', artist='Hope Sandoval', filename='Hope Sandoval/Bavarian Fruit Bread/01 - Fade Into You.flac')])
    _soulseek_only(monkeypatch, source)
    download_tasks['typo'] = {
        'status': 'failed',
        'error_message': 'Downloaded, but quarantined (integrity check failed)',
        'track_info': {'name': 'Fade Into Yuo', 'artists': [{'name': 'Various Artists'}],
                       'album': {'name': 'Hits'}, 'duration_ms': 1000},
    }

    body = env['client'].post('/api/search', json={
        'source': 'soulseek', 'download_task_id': 'typo',
        'name': 'Fade Into You', 'artist': 'Mazzy Star'}).get_json()

    # a new title is another song: its length goes; a new artist drops the album
    assert body['target'] == {'title': 'Fade Into You', 'album': '', 'artists': ['Mazzy Star']}
    assert any('Fade Into You' in q for q in body['queries'])
    assert all('Yuo' not in q and 'Various' not in q for q in source.queries)
    verdicts = {row['username']: row['decision'] for row in body['results']}
    assert verdicts['alice']['accepted'] is True
    assert verdicts['bob']['accepted'] is False
    # the failed task says why it needs a hand, above the results
    assert body['note'] == 'Downloaded, but quarantined (integrity check failed)'


def test_an_unchanged_retype_leaves_the_song_as_it_is(env, monkeypatch):  # noqa: F811
    _soulseek_only(monkeypatch, _Source(lambda: [_hit()]))
    download_tasks['same'] = {'status': 'failed', 'track_info': {
        'name': 'Fade Into You', 'artists': [{'name': 'Mazzy Star'}, {'name': 'Hope Sandoval'}],
        'album': {'name': 'So Tonight That I Might See'}, 'duration_ms': 238_000}}
    body = env['client'].post('/api/search', json={
        'source': 'soulseek', 'download_task_id': 'same',
        'name': 'Fade Into You', 'artist': 'Mazzy Star, Hope Sandoval'}).get_json()
    assert body['target'] == {'title': 'Fade Into You', 'album': 'So Tonight That I Might See',
                              'artists': ['Mazzy Star', 'Hope Sandoval'], 'duration_ms': 238_000}
    assert 'note' not in body


def _deezer_hit(track_id, title, **over):
    return _hit(username='deezer_dl', filename=f'{track_id}||Mazzy Star - {title}', title=title,
                _source_metadata={'source': 'deezer', 'track_id': str(track_id)}, **over)


def test_a_pasted_link_searches_its_own_source_for_what_it_names(env, monkeypatch):  # noqa: F811
    """#932 kept (#2751): the exact track the link names goes first, marked,
    over the source's own search results, and isn't shown twice."""
    exact = _deezer_hit(3135556, 'Fade Into You (2010 Remaster)')

    class _Deezer(_Source):
        def get_track_result(self, track_id):
            fetched.append(track_id)
            return exact

    fetched = []
    deezer = _Deezer(lambda: [
        _deezer_hit(999, 'Fade Into You'),
        # the same track found by text, under a thinner name: shown once, as fetched
        _deezer_hit(3135556, 'Fade Into You', bitrate=128, quality='mp3'),
    ])
    asked = []

    class _Orch:
        def client(self, name):
            asked.append(name)
            return deezer if name == 'deezer' else None

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())
    monkeypatch.setattr(web_server, '_list_available_download_sources',
                        lambda: ('hybrid', [{'id': 'deezer', 'label': 'Deezer'}]))
    resolved = []
    monkeypatch.setattr(web_server, '_resolve_link_track_query',
                        lambda src, eid, kind='track', prefer_title='':
                        resolved.append((src, eid, kind, prefer_title)) or ('Mazzy Star Fade Into You', eid, None))
    download_tasks['linked-t'] = {'status': 'failed', 'track_info': {
        'name': 'Fade Into You', 'artists': [{'name': 'Mazzy Star'}], 'duration_ms': 238_000}}

    body = env['client'].post('/api/search', json={
        'download_task_id': 'linked-t', 'name': 'https://www.deezer.com/en/track/3135556'}).get_json()

    assert resolved == [('deezer', '3135556', 'track', 'Fade Into You')]
    assert fetched == ['3135556']
    assert body['queries'] == ['Mazzy Star Fade Into You']
    assert deezer.queries == ['Mazzy Star Fade Into You'] and set(asked) == {'deezer'}
    rows = body['results']
    assert [(r['filename'], r.get('linked', False)) for r in rows] == [
        ('3135556||Mazzy Star - Fade Into You (2010 Remaster)', True),
        ('999||Mazzy Star - Fade Into You', False),
    ]
    # still judged against the song the task is for
    assert rows[0]['decision']['accepted'] is True

    monkeypatch.setattr(web_server, '_list_available_download_sources', lambda: ('soulseek', []))
    resp = env['client'].post('/api/search', json={
        'download_task_id': 'linked-t', 'name': 'https://www.deezer.com/en/track/3135556'})
    assert resp.status_code == 400 and "isn't connected" in resp.get_json()['error']


def test_a_link_the_source_cant_fetch_still_puts_its_track_first(env, monkeypatch):  # noqa: F811
    tidal = _Source(lambda: [
        _deezer_hit(7, 'Fade Into You', size=40_000_000, bitrate=1411),
        _deezer_hit(42, 'Fade Into You', size=10_000_000, bitrate=320, quality='mp3'),
    ])

    class _Orch:
        def client(self, name):
            return tidal if name == 'tidal' else None

    monkeypatch.setattr(web_server, 'download_orchestrator', _Orch())
    monkeypatch.setattr(web_server, '_list_available_download_sources',
                        lambda: ('hybrid', [{'id': 'tidal', 'label': 'Tidal'}]))
    monkeypatch.setattr(web_server, '_resolve_link_track_query',
                        lambda src, eid, kind='track', prefer_title='': ('Mazzy Star Fade Into You', eid, None))
    download_tasks['tidal-t'] = {'status': 'failed', 'track_info': {
        'name': 'Fade Into You', 'artists': [{'name': 'Mazzy Star'}]}}

    rows = env['client'].post('/api/search', json={
        'download_task_id': 'tidal-t', 'name': 'https://tidal.com/browse/track/42'}).get_json()['results']

    assert rows[0]['filename'].startswith('42||') and rows[0]['linked'] is True
    assert len(rows) == 2 and not rows[1].get('linked')


def test_a_held_request_is_searched_as_its_requester(env, monkeypatch):  # noqa: F811
    from core.download_plugins import candidate_store

    _soulseek_only(monkeypatch, _Source(lambda: [_hit()]))
    bound = []
    real_binding = candidate_store.candidate_binding

    def spy(profile_id, *a, **k):
        bound.append(profile_id)
        return real_binding(profile_id, *a, **k)

    monkeypatch.setattr(candidate_store, 'candidate_binding', spy)
    held = {'name': 'Fade Into You', 'artists': [{'name': 'Mazzy Star'}],
            'album': {'name': 'So Tonight That I Might See'}, 'duration_ms': 238_000}
    calls = []

    def held_pick(data):
        calls.append(dict(data))
        if data.get('track_id') != 'held-1':
            return None, None, (web_server.jsonify({'success': False, 'error': 'nope'}), 404)
        return 7, held, None

    monkeypatch.setattr(web_server, '_held_request_pick', held_pick)

    resp = env['client'].post('/api/requests/music/pick/search', json={
        'profile_id': 7, 'track_id': 'held-1', 'source': 'soulseek'})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['target']['title'] == 'Fade Into You' and body['results'][0]['decision']['accepted']
    assert bound == [7]
    assert env['client'].post('/api/requests/music/pick/search', json={
        'profile_id': 7, 'track_id': 'gone'}).status_code == 404


# ── review fixes (#2751) ────────────────────────────────────────────────


def _two_artist_wish(db):
    assert db.add_to_wishlist({
        'id': 'sp-duo', 'name': 'Fade Into You',
        'artists': [{'name': 'Mazzy Star'}, {'name': 'Hope Sandoval'}],
        'album': {'name': 'So Tonight That I Might See'}, 'track_number': 4,
        'duration_ms': 238_000,
    }, source_type='review', profile_id=1)


def test_an_untouched_edit_search_leaves_a_multi_artist_wish_as_it_is(env, monkeypatch):  # noqa: F811
    """end to end: the window starts Edit search from the row's own names
    (every artist joined); sending them back is no retype, for the search or
    for the pick, so the download keeps its album, track number and ids."""
    _soulseek_only(monkeypatch, _Source(lambda: [_hit()]))
    _two_artist_wish(env['db'])
    client = env['client']

    first = client.post('/api/search', json={'source': 'soulseek', 'wishlist_track_id': 'sp-duo'}).get_json()
    assert first['edit'] == {'name': 'Fade Into You', 'artist': 'Mazzy Star, Hope Sandoval'}
    assert first['retype'] is True and first['linked_query'] is False

    again = client.post('/api/search', json={
        'source': 'soulseek', 'wishlist_track_id': 'sp-duo', **first['edit']}).get_json()
    assert again['target'] == first['target'] and again['queries'] == first['queries']

    pick = client.post('/api/wishlist/inspect/download', json={
        'track_id': 'sp-duo', **first['edit'],
        'candidate': {'username': 'alice', 'filename': 'Mazzy Star/x/04 - Fade Into You.flac'},
    }).get_json()
    info = download_tasks[pick['task_id']]['track_info']
    assert info['artist_name'] == 'Mazzy Star'
    assert [a['name'] for a in info['artists']] == ['Mazzy Star', 'Hope Sandoval']
    assert info['album_name'] == 'So Tonight That I Might See' and info['track_number'] == 4
    assert info['id'] == 'sp-duo' and info['duration_ms'] == 238_000


def test_a_blank_artist_searches_the_title_alone(env, monkeypatch):  # noqa: F811
    source = _Source(lambda: [_hit()])
    _soulseek_only(monkeypatch, source)
    _two_artist_wish(env['db'])
    body = env['client'].post('/api/search', json={
        'source': 'soulseek', 'wishlist_track_id': 'sp-duo',
        'name': 'Fade Into You', 'artist': ''}).get_json()
    assert body['queries'] == ['Fade Into You'] and source.queries == ['Fade Into You']
    # still judged against the song
    assert body['results'][0]['decision']['accepted'] is True


def test_a_library_track_search_takes_no_retype(env, monkeypatch):  # noqa: F811
    """its grab imports into that library track, so a retyped song would be
    filed under it: only a pasted link (the same song, on its source) counts."""
    source = _Source(lambda: [_hit()])
    _soulseek_only(monkeypatch, source)
    track_id = _library_track(env['db'])
    plain = env['client'].post('/api/search', json={
        'source': 'soulseek', 'lib2_track_id': track_id}).get_json()
    retyped = env['client'].post('/api/search', json={
        'source': 'soulseek', 'lib2_track_id': track_id,
        'name': 'Another Song', 'artist': 'Someone Else'}).get_json()
    assert retyped['retype'] is False
    assert retyped['target'] == plain['target'] and retyped['queries'] == plain['queries']


def test_a_blacklisted_or_failed_file_is_refused_in_the_verdict(env, monkeypatch):  # noqa: F811
    _soulseek_only(monkeypatch, _Source(lambda: [
        _hit(), _hit(username='bob', filename='Mazzy Star/b/04 - Fade Into You.flac'),
        _hit(username='carol', filename='Mazzy Star/c/04 - Fade Into You.flac', size=12_345),
    ]))
    env['db'].add_to_blacklist('Fade Into You', 'Mazzy Star',
                               'Mazzy Star/b/04 - Fade Into You.flac', 'bob')
    from core.downloads import failed_blocklist
    monkeypatch.setattr(failed_blocklist, 'is_blocked',
                        lambda db, service, artist, title, size: size == 12_345)
    download_tasks['bl-t'] = {'status': 'failed', 'track_info': {
        'name': 'Fade Into You', 'artists': [{'name': 'Mazzy Star'}], 'duration_ms': 238_000}}
    body = env['client'].post('/api/search', json={
        'source': 'soulseek', 'download_task_id': 'bl-t'}).get_json()
    verdicts = {row['username']: row['decision'] for row in body['results']}
    assert verdicts['alice']['accepted'] is True
    assert verdicts['bob'] == {**verdicts['bob'], 'accepted': False, 'code': 'blacklisted'}
    # a person may try this one again (failed_blocklist.unblock_candidate)
    assert verdicts['carol'] == {**verdicts['carol'], 'accepted': False, 'code': 'quarantined'}


def test_a_failed_tasks_own_finds_are_marked_when_blacklisted(env):  # noqa: F811
    """#2751: the window shows /candidates at once; a find you blacklisted is
    marked like any hit, so it is refused instead of failing quietly."""
    download_tasks['cached-t'] = {'status': 'failed', 'track_info': {'name': 'Fade Into You'},
                                  'cached_candidates': [
                                      _hit(), _hit(username='bob', filename='Mazzy Star/b.flac')]}
    env['db'].add_to_blacklist('Fade Into You', 'Mazzy Star', 'Mazzy Star/b.flac', 'bob')
    rows = {r['username']: r for r in
            env['client'].get('/api/downloads/task/cached-t/candidates').get_json()['candidates']}
    assert 'decision' not in rows['alice']
    assert rows['bob']['decision']['accepted'] is False
    assert rows['bob']['decision']['code'] == 'blacklisted'
