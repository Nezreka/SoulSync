"""one spotify playlist can come in from your account (kept by its id) or from
a pasted link (kept by a hash of the link). it is still one playlist: it used
to be mirrored twice, with two schedules and two copies on the server."""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-two-ways-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 's.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.playlists.source_refs import normalize_mirrored_source_ref, spotify_twin_ref  # noqa: E402

SONGS = [{'track_name': 't1', 'artist_name': 'a', 'source_track_id': '1'},
         {'track_name': 't2', 'artist_name': 'a', 'source_track_id': '2'}]


def _url(sid):
    return f'https://open.spotify.com/playlist/{sid}'


def _hash(sid):
    return normalize_mirrored_source_ref('spotify_public', _url(sid)).source_playlist_id


@pytest.fixture
def client():
    return web_server.app.test_client()


def _from_account(client, sid, tracks=SONGS):
    r = client.post('/api/mirror-playlist', json={
        'source': 'spotify', 'source_playlist_id': sid, 'name': 'Mine',
        'description': 'songs for the car', 'tracks': tracks})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['playlist_id']


def _from_link(client, sid, tracks=SONGS):
    r = client.post('/api/mirror-playlist', json={
        'source': 'spotify_public', 'source_playlist_id': _hash(sid), 'name': 'Mine',
        'description': _url(sid), 'tracks': tracks})
    assert r.status_code == 200, r.get_json()
    return r.get_json()['playlist_id']


def _rows(client, *ids):
    return [p for p in client.get('/api/mirrored-playlists').get_json() if p['id'] in ids]


def test_a_link_to_a_playlist_your_account_already_mirrors(client):
    sid = 'AAAAAAAAAAAAAAAAAAAAA1'
    first = _from_account(client, sid)
    # a pasted link can carry fewer songs; the mirror keeps its own
    assert _from_link(client, sid, SONGS[:1]) == first
    assert len(client.get(f'/api/mirrored-playlists/{first}').get_json()['tracks']) == 2


def test_an_account_playlist_already_mirrored_from_its_link(client):
    sid = 'BBBBBBBBBBBBBBBBBBBBB2'
    first = _from_link(client, sid)
    assert _from_account(client, sid) == first
    # still refreshable: the link it reads from is untouched
    [row] = _rows(client, first)
    assert row['source'] == 'spotify_public' and row['description'] == _url(sid)


def test_the_list_names_the_other_key(client):
    """the import tabs read this to say Open instead of Import"""
    account, link = 'CCCCCCCCCCCCCCCCCCCCC3', 'DDDDDDDDDDDDDDDDDDDDD4'
    a, b = _from_account(client, account), _from_link(client, link)
    rows = {r['id']: r for r in _rows(client, a, b)}
    assert (rows[a]['twin_source'], rows[a]['twin_source_playlist_id']) == ('spotify_public', _hash(account))
    assert (rows[b]['twin_source'], rows[b]['twin_source_playlist_id']) == ('spotify', link)


def test_importing_the_same_way_twice_still_updates(client):
    sid = 'EEEEEEEEEEEEEEEEEEEEE5'
    first = _from_account(client, sid)
    assert _from_account(client, sid, SONGS[:1]) == first
    assert len(client.get(f'/api/mirrored-playlists/{first}').get_json()['tracks']) == 1


def test_what_has_no_other_way_in():
    sid = 'FFFFFFFFFFFFFFFFFFFFF6'
    assert spotify_twin_ref('deezer', sid) is None
    assert spotify_twin_ref('spotify', 'spotify:liked-songs') is None
    album = 'https://open.spotify.com/album/' + sid
    assert spotify_twin_ref(
        'spotify_public', normalize_mirrored_source_ref('spotify_public', album).source_playlist_id, album) is None
    # a request list copied from either keeps the link but is its own list
    assert spotify_twin_ref('spotify', f'{sid}_req_1a2b3c4d', '') is None
    assert spotify_twin_ref('spotify_public', f'{_hash(sid)}_req_1a2b3c4d', _url(sid)) is None
