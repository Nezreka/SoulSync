"""a playlist that only loaded in part never becomes what its mirror holds.

the songs that didn't load left the mirror, with their matches, and came back
as new ones the next time. tidal and deezer say so now, and a refresh keeps
the songs it has.
"""

from types import SimpleNamespace

import pytest
import requests

from core import deezer_client, deezer_throttle, tidal_client
from core.automation.handlers import refresh_mirrored
from core.deezer_client import DeezerClient
from core.deezer_download_client import DeezerDownloadClient
from core.playlists.sources.base import NormalizedTrack, PlaylistDetail, PlaylistMeta
from core.playlists.sources.deezer import DeezerPlaylistSource
from core.playlists.sources.tidal import TidalPlaylistSource
from core.tidal_client import COLLECTION_PLAYLIST_ID, TidalClient, Track


def _http(status):
    return requests.exceptions.HTTPError(response=SimpleNamespace(status_code=status))


# ── tidal ────────────────────────────────────────────────────────────

class _Answer:
    status_code = 200
    text = ''

    def __init__(self, body=None, status=200):
        self._body, self.status_code = body, status

    def raise_for_status(self):
        pass

    def json(self):
        if self._body is None:
            raise ValueError('not json')
        return self._body


def _tidal(monkeypatch, pages, batch=None):
    """``pages``: what each page read brings, an exception is raised"""
    client = TidalClient.__new__(TidalClient)
    client.base_url = 'https://tidal.test/v2'
    client.access_token = 'x'
    client._login_refused = False
    client.session = SimpleNamespace(get=lambda *_a, **_k: _Answer({'data': {'id': 'p', 'attributes': {'name': 'P'}}}))
    monkeypatch.setattr(client, '_ensure_valid_token', lambda: True)
    monkeypatch.setattr(client, '_get_account_country', lambda: 'SE')
    monkeypatch.setattr(tidal_client.time, 'sleep', lambda _s: None)
    left = list(pages)

    def page(_playlist_id, _cursor=None):
        now = left.pop(0)
        if isinstance(now, Exception):
            raise now
        return now
    monkeypatch.setattr(client, '_get_playlist_tracks_page', page)
    monkeypatch.setattr(client, '_get_tracks_batch', batch or (
        lambda ids: [Track(id=i, name=i, artists=['a']) for i in ids]))
    return client


def _page(ids, more=None):
    return {'data': [{'type': 'tracks', 'id': str(i)} for i in ids],
            'links': {'meta': {'nextCursor': more}}}


def test_tidal_a_whole_playlist_is_complete(monkeypatch):
    got = _tidal(monkeypatch, [_page([1, 2], 'c'), _page([3])]).get_playlist('p')
    assert [t.id for t in got.tracks] == ['1', '2', '3']
    assert got.incomplete is False


@pytest.mark.parametrize('second', [RuntimeError('boom'), None, _http(503)])
def test_tidal_a_page_that_never_came_says_so(monkeypatch, second):
    got = _tidal(monkeypatch, [_page([1, 2], 'c'), second]).get_playlist('p')
    assert [t.id for t in got.tracks] == ['1', '2']
    assert got.incomplete is True


def test_tidal_rate_limited_to_the_end_says_so(monkeypatch):
    got = _tidal(monkeypatch, [_page([1], 'c')] + [_http(429)] * 4).get_playlist('p')
    assert [t.id for t in got.tracks] == ['1']
    assert got.incomplete is True


def test_tidal_an_empty_last_page_is_the_end(monkeypatch):
    got = _tidal(monkeypatch, [_page([1], 'c'), {'data': []}]).get_playlist('p')
    assert got.incomplete is False


@pytest.mark.parametrize('error, incomplete', [
    (requests.exceptions.ConnectTimeout(), True), (_http(500), True), (_http(429), True), (_http(401), True),
    # tidal's own answer: they aren't there, and won't be the next time
    (_http(404), False), (_http(400), False),
])
def test_tidal_songs_that_failed_to_load(monkeypatch, error, incomplete):
    def batch(ids):
        if '0' in ids:
            raise error
        return [Track(id=i, name=i, artists=['a']) for i in ids]
    got = _tidal(monkeypatch, [_page(range(25))], batch).get_playlist('p')
    assert len(got.tracks) == 5
    assert got.unavailable_tracks == 20
    assert got.incomplete is incomplete


def test_tidal_a_lost_connection_is_not_an_empty_batch(monkeypatch):
    client = _tidal(monkeypatch, [])

    def dead(*_a, **_k):
        raise requests.exceptions.ConnectionError()
    client.session = SimpleNamespace(get=dead)
    with pytest.raises(requests.exceptions.ConnectionError):
        TidalClient._get_tracks_batch.__wrapped__(client, ['1'])


def _favorites(monkeypatch, answers, batch=None):
    client = _tidal(monkeypatch, [], batch)
    left = list(answers)

    def get(*_a, **_k):
        now = left.pop(0)
        if isinstance(now, Exception):
            raise now
        return now
    monkeypatch.setattr(tidal_client.requests, 'get', get)
    monkeypatch.setattr(client, '_iter_collection_resource_ids',
                        lambda *a: TidalClient._iter_collection_resource_ids.__wrapped__(client, *a))
    return client.get_playlist(COLLECTION_PLAYLIST_ID)


def _liked(ids, more=None):
    return _Answer({'data': [{'type': 'tracks', 'id': str(i)} for i in ids], 'links': {'next': more}})


def test_tidal_favorites_complete(monkeypatch):
    got = _favorites(monkeypatch, [_liked([1], '/n'), _liked([2])])
    assert [t.id for t in got.tracks] == ['1', '2']
    assert got.incomplete is False


@pytest.mark.parametrize('second', [
    RuntimeError('gone'), _Answer({}, 500), _Answer(None), [_Answer({}, 429)] * 5,
])
def test_tidal_favorites_cut_short(monkeypatch, second):
    rest = second if isinstance(second, list) else [second]
    got = _favorites(monkeypatch, [_liked([1], '/n'), *rest])
    assert [t.id for t in got.tracks] == ['1']
    assert got.incomplete is True


def test_tidal_favorites_with_songs_that_failed_to_load(monkeypatch):
    def batch(ids):
        if '0' in ids:
            raise requests.exceptions.ReadTimeout()
        return [Track(id=i, name=i, artists=['a']) for i in ids]
    got = _favorites(monkeypatch, [_liked(range(21))], batch)
    assert [t.id for t in got.tracks] == ['20']
    assert got.incomplete is True


# ── deezer ───────────────────────────────────────────────────────────

QUOTA = {'error': {'type': 'Exception', 'message': 'Quota limit exceeded', 'code': 4}}


def _song(i):
    return {'id': i, 'title': f't{i}', 'artist': {'name': 'a'}, 'album': {}, 'duration': 1}


def _deezer_answers(monkeypatch, total, pages):
    left = [{'id': 9, 'title': 'P', 'nb_tracks': total, 'tracks': {'data': [_song(1)]}}, *pages]
    monkeypatch.setattr(deezer_throttle, 'wait_for_slot', lambda *_a, **_k: True)
    monkeypatch.setattr(deezer_throttle, 'note_quota_exceeded', lambda *_a, **_k: None)
    return SimpleNamespace(get=lambda *_a, **_k: SimpleNamespace(
        ok=True, status_code=200, raise_for_status=lambda: None, json=lambda now=left.pop(0): now)), left


def _deezer(monkeypatch, total, pages):
    client = DeezerClient.__new__(DeezerClient)
    client.session, left = _deezer_answers(monkeypatch, total, pages)
    monkeypatch.setattr(deezer_client, 'resolve_album_track_positions', lambda *_a, **_k: {})
    return client, left


def test_deezer_waits_out_the_quota(monkeypatch):
    client, left = _deezer(monkeypatch, 2, [QUOTA, QUOTA, {'data': [_song(2)]}])
    got = client.get_playlist(9)
    assert [t['id'] for t in got['tracks']] == ['1', '2']
    assert got['incomplete'] is False
    assert left == []


def test_deezer_says_when_it_stayed_refused(monkeypatch):
    client, left = _deezer(monkeypatch, 2, [QUOTA, QUOTA, QUOTA, 'never asked'])
    got = client.get_playlist(9)
    assert [t['id'] for t in got['tracks']] == ['1']
    assert got['incomplete'] is True
    assert left == ['never asked']


def test_deezer_songs_it_counts_but_never_lists(monkeypatch):
    client, _left = _deezer(monkeypatch, 5, [{'data': []}])
    assert client.get_playlist(9)['incomplete'] is False


def _signed_in(monkeypatch, pages):
    client = DeezerDownloadClient.__new__(DeezerDownloadClient)
    client._session, left = _deezer_answers(monkeypatch, 2, pages)
    return client, left


def test_deezer_signed_in_waits_out_the_quota(monkeypatch):
    client, left = _signed_in(monkeypatch, [QUOTA, {'data': [_song(2)]}])
    assert [t['id'] for t in client.get_playlist_tracks('9')['tracks']] == ['1', '2']
    assert left == []


def test_deezer_signed_in_never_hands_over_half(monkeypatch):
    client, left = _signed_in(monkeypatch, [QUOTA, QUOTA, QUOTA, 'never asked'])
    assert client.get_playlist_tracks('9') is None
    assert left == ['never asked']


# ── the mirror ───────────────────────────────────────────────────────

@pytest.mark.parametrize('incomplete', [True, False])
def test_the_sources_pass_it_on(incomplete):
    tidal = SimpleNamespace(is_authenticated=lambda: True, get_playlist=lambda _id: tidal_client.Playlist(
        id='p', name='P', tracks=[Track(id='1', name='t', artists=['a'])], incomplete=incomplete))
    assert TidalPlaylistSource(lambda: tidal).refresh_playlist('p').incomplete is incomplete
    deezer = SimpleNamespace(get_playlist=lambda _id: {'id': 9, 'name': 'P', 'tracks': [], 'incomplete': incomplete})
    assert DeezerPlaylistSource(lambda: deezer).refresh_playlist('9').incomplete is incomplete


@pytest.mark.parametrize('incomplete', [True, False])
def test_a_refresh_keeps_the_songs(monkeypatch, incomplete):
    detail = PlaylistDetail(
        meta=PlaylistMeta(source='deezer', source_playlist_id='9', name='P'),
        tracks=[NormalizedTrack(position=0, track_name='t', artist_name='a')], incomplete=incomplete)
    monkeypatch.setattr(refresh_mirrored, '_fetch_detail', lambda *_a, **_k: detail)
    stored = []
    monkeypatch.setattr(refresh_mirrored, '_commit_refresh', lambda pl, *_a, **_k: stored.append(pl['id']) or 1)
    said = []
    deps = SimpleNamespace(update_progress=lambda _id, **k: said.append(k.get('log_line')),
                           playlist_source_registry=None)

    done, errors = refresh_mirrored._refresh_playlists(
        [{'id': 1, 'name': 'Mine', 'source': 'deezer', 'source_playlist_id': '9'}], None, deps, 'a', True)

    if incomplete:
        assert (done, stored) == (0, [])
        assert errors == ["Mine: only part of it loaded, so your songs were kept. it's read again next time"]
    else:
        assert (done, stored, errors) == (1, [1], [])
