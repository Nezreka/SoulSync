"""#2377: a mirrored apple music (itunes_link) track is identified by its apple
id when itunes is the metadata source.

apple's search misses tracks that /lookup?id= finds. an id the configured
store doesn't carry falls back to the normal search, never fails discovery.
"""

from __future__ import annotations

import json

import pytest

from core import itunes_client as ic
from core.discovery import playlist as dp
from core.discovery.direct_match import direct_source_match, prefetch_direct_matches
from tests.discovery.test_discovery_playlist import _build_deps, _playlist, _track

ENGEL = {
    'wrapperType': 'track', 'kind': 'song', 'trackId': 1406275328,
    'trackName': 'Engel', 'artistId': 77, 'artistName': 'Rasmus Seebach',
    'collectionName': 'Rasmus Seebach', 'trackCount': 11, 'trackTimeMillis': 215000,
}
ARTIST = {'wrapperType': 'artist', 'artistId': 77, 'artistName': 'Rasmus Seebach'}


class _Cache:
    def __init__(self):
        self.entities = {}

    def get_entity(self, source, kind, eid):
        return self.entities.get((source, kind, str(eid)))

    def store_entity(self, source, kind, eid, raw):
        self.entities[(source, kind, str(eid))] = raw

    def store_entities_bulk(self, source, kind, items, **kw):
        for eid, raw in items:
            self.store_entity(source, kind, eid, raw)

    def __getattr__(self, _name):
        return lambda *a, **k: None


class _Resp:
    status_code = 200

    def __init__(self, results):
        self._results = results

    def json(self):
        return {'results': self._results}


class _Session:
    """apple's /lookup: answers the ids the store has, artists included."""

    def __init__(self, store):
        self.store = store            # {id: raw}
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(dict(params or {}))
        ids = str(params.get('id', '')).split(',')
        return _Resp([self.store[i] for i in ids if i in self.store])


class _ITunes(ic.iTunesClient):
    def __init__(self, store=None, country='DK'):
        super().__init__(country=country)
        self.session = _Session(store if store is not None else
                                {'1406275328': ENGEL, '77': ARTIST})
        self.search_calls = []

    def search_tracks(self, query, limit=20, country=None):
        self.search_calls.append(query)
        return []

    def track_lookups(self):
        """the /lookup calls that asked for tracks, not artists"""
        return [c for c in self.session.calls if c['id'] != '77']


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    cache = _Cache()
    monkeypatch.setattr(ic, 'get_metadata_cache', lambda: cache)
    monkeypatch.setattr(ic, '_track_misses', {})
    return cache


# ── the helper ───────────────────────────────────────────────────────────────

def test_itunes_link_mirror_with_itunes_source_uses_the_id():
    client = _ITunes()
    match = direct_source_match('itunes_link', 'itunes', False, '1406275328',
                                fallback_client=client)
    assert match.id == '1406275328'
    assert match.name == 'Engel'
    assert match.artists == ['Rasmus Seebach']
    # home store only, no hunt through other stores
    assert client.track_lookups() == [{'id': '1406275328', 'country': 'DK'}]


def test_an_id_the_store_lacks_falls_back():
    client = _ITunes(store={})
    assert direct_source_match('itunes_link', 'itunes', False, '1406275328',
                               fallback_client=client) is None
    # one call, the configured store, never the fallback stores
    assert [c['country'] for c in client.session.calls] == ['DK']


def test_a_miss_is_remembered():
    client = _ITunes(store={})
    direct_source_match('itunes_link', 'itunes', False, '1406275328', fallback_client=client)
    direct_source_match('itunes_link', 'itunes', False, '1406275328', fallback_client=client)
    assert len(client.session.calls) == 1


def test_non_numeric_or_missing_ids_cost_nothing():
    client = _ITunes()
    for bad in ('', None, 'mirrored_12', 'pl.u-abc', '14062a75328'):
        assert direct_source_match('itunes_link', 'itunes', False, bad,
                                   fallback_client=client) is None
    assert client.session.calls == []


def test_other_sources_and_clients_never_use_the_id():
    client = _ITunes()
    # the metadata source isn't itunes
    assert direct_source_match('itunes_link', 'deezer', False, '1406275328',
                               fallback_client=client) is None
    assert direct_source_match('itunes_link', 'spotify', True, '1406275328',
                               fallback_client=client) is None
    # authed spotify searches spotify, even with itunes picked somewhere
    assert direct_source_match('itunes_link', 'itunes', True, '1406275328',
                               fallback_client=client) is None
    # other playlists' ids aren't apple ids
    for source in ('youtube', 'deezer', 'spotify', 'tidal', 'soulsync'):
        assert direct_source_match(source, 'itunes', False, '1406275328',
                                   fallback_client=client) is None
    assert client.session.calls == []
    # a client that isn't the itunes one never gets the id, even one that
    # would answer it
    class _Other:
        calls = []

        def get_tracks_by_ids(self, ids):
            self.calls.append(ids)
            return {i: object() for i in ids}

    other = _Other()
    assert direct_source_match('itunes_link', 'itunes', False, '1406275328',
                               fallback_client=other) is None
    prefetch_direct_matches('itunes_link', 'itunes', False, ['1406275328'], fallback_client=other)
    assert other.calls == []


def test_only_the_songs_asked_for_come_back():
    class _Chatty(_Session):
        def get(self, url, params=None, timeout=None):
            resp = super().get(url, params, timeout)
            resp._results = resp._results + [_song(999), {'wrapperType': 'collection',
                                                           'collectionId': 1406275328}]
            return resp

    client = _ITunes()
    client.session = _Chatty({'1406275328': ENGEL, '77': ARTIST})
    found = client.get_tracks_by_ids(['1406275328'])
    assert list(found) == ['1406275328']


def test_a_failed_lookup_falls_back():
    class _Down(_ITunes):
        def get_tracks_by_ids(self, ids):
            raise RuntimeError('apple down')

    assert direct_source_match('itunes_link', 'itunes', False, '1406275328',
                               fallback_client=_Down()) is None


def test_the_network_failing_falls_back():
    client = _ITunes()

    def boom(*a, **k):
        raise ConnectionError('offline')

    client.session.get = boom
    assert direct_source_match('itunes_link', 'itunes', False, '1406275328',
                               fallback_client=client) is None


# ── batching ─────────────────────────────────────────────────────────────────

def _song(n):
    return {'wrapperType': 'track', 'kind': 'song', 'trackId': n, 'trackName': f'Song {n}',
            'artistId': 77, 'artistName': 'Rasmus Seebach', 'collectionName': 'X'}


def test_prefetch_batches_fifty_ids_a_call_then_reads_the_cache():
    ids = [str(1000 + n) for n in range(120)]
    store = {i: _song(int(i)) for i in ids[:-1]}     # the last one isn't in this store
    store['77'] = ARTIST
    client = _ITunes(store=store)

    prefetch_direct_matches('itunes_link', 'itunes', False, ids + ['mirrored_1', ''],
                            fallback_client=client)

    lookups = client.track_lookups()
    assert [len(c['id'].split(',')) for c in lookups] == [50, 50, 20]
    assert all(c['country'] == 'DK' for c in lookups)

    # every track's own match is now free, the miss included
    for i in ids[:-1]:
        assert direct_source_match('itunes_link', 'itunes', False, i,
                                   fallback_client=client).id == i
    assert direct_source_match('itunes_link', 'itunes', False, ids[-1],
                               fallback_client=client) is None
    assert len(client.track_lookups()) == 3


def test_prefetch_skips_what_it_cant_use():
    client = _ITunes()
    prefetch_direct_matches('deezer', 'itunes', False, ['1406275328'], fallback_client=client)
    prefetch_direct_matches('itunes_link', 'deezer', False, ['1406275328'], fallback_client=client)
    prefetch_direct_matches('itunes_link', 'itunes', True, ['1406275328'], fallback_client=client)
    prefetch_direct_matches('itunes_link', 'itunes', False, ['abc', None], fallback_client=client)
    prefetch_direct_matches('itunes_link', 'itunes', False, ['1406275328'], fallback_client=object())
    assert client.session.calls == []


def test_prefetch_never_raises():
    class _Down(_ITunes):
        def get_tracks_by_ids(self, ids):
            raise RuntimeError('apple down')

    prefetch_direct_matches('itunes_link', 'itunes', False, ['1'], fallback_client=_Down())


# ── through the real identification workers ──────────────────────────────────

def _written(deps):
    (_tid, extra), = deps._db.extra_data_writes
    return extra if isinstance(extra, dict) else json.loads(extra)


SECOND = dict(_song(1406275399), trackName='Under Overfladen')


def _engel_tracks():
    return [dict(_track(track_id=7, name='Engel', artist='Rasmus Seebach'),
                 source_track_id='1406275328'),
            dict(_track(track_id=8, name='Under Overfladen', artist='Rasmus Seebach'),
                 source_track_id='1406275399')]


def _two_song_store():
    return {'1406275328': ENGEL, '1406275399': SECOND, '77': ARTIST}


def test_identification_stores_the_apple_track_without_searching():
    client = _ITunes(store=_two_song_store())
    deps = _build_deps(tracks_by_playlist={'p1': _engel_tracks()}, spotify_auth=False,
                       discovery_source='itunes', fallback_source='itunes')
    deps.get_metadata_fallback_client = lambda: client

    dp.run_playlist_discovery_worker([_playlist('p1', source='itunes_link')], deps=deps)

    writes = {tid: (e if isinstance(e, dict) else json.loads(e))
              for tid, e in deps._db.extra_data_writes}
    assert writes[7]['matched_data']['id'] == '1406275328'
    assert writes[8]['matched_data']['id'] == '1406275399'
    assert writes[7]['confidence'] == 1.0
    assert client.search_calls == []
    # one batched call for both, each track then read the cache
    assert client.track_lookups() == [{'id': '1406275328,1406275399', 'country': 'DK'}]


def test_identification_searches_when_the_store_lacks_the_id():
    client = _ITunes(store={})
    deps = _build_deps(tracks_by_playlist={'p1': _engel_tracks()[:1]}, spotify_auth=False,
                       discovery_source='itunes', fallback_source='itunes')
    deps.get_metadata_fallback_client = lambda: client

    dp.run_playlist_discovery_worker([_playlist('p1', source='itunes_link')], deps=deps)

    assert client.search_calls        # the old path ran
    assert len(client.session.calls) == 1


def test_identify_button_matches_an_apple_mirror_by_id():
    from core.discovery import youtube as dy
    from tests.discovery.test_discovery_youtube import _build_deps as yt_deps, _seed_state

    states = {}
    _seed_state('mirrored_5', states, tracks=[
        {'name': 'Engel', 'artists': ['Rasmus Seebach'], 'duration_ms': 215000,
         'id': '1406275328', 'db_track_id': 7},
        {'name': 'Under Overfladen', 'artists': ['Rasmus Seebach'], 'duration_ms': 0,
         'id': '1406275399', 'db_track_id': 8}])
    states['mirrored_5']['playlist']['source'] = 'itunes_link'
    client = _ITunes(store=_two_song_store())
    deps = yt_deps(states=states, spotify_auth=False, discovery_source='itunes')
    deps.get_metadata_fallback_client = lambda: client

    dy.run_youtube_discovery_worker('mirrored_5', deps)

    result = states['mirrored_5']['discovery_results'][0]
    assert result['status'] == 'Found'
    assert result['matched_data']['id'] == '1406275328'
    assert states['mirrored_5']['discovery_results'][1]['matched_data']['id'] == '1406275399'
    assert client.search_calls == []
    assert len(client.track_lookups()) == 1     # batched


def test_user_playlist_track_with_an_itunes_origin_matches_by_id():
    """a song added to your own playlist from an itunes result keeps its apple
    id as its origin; identify fetches it the same way"""
    client = _ITunes()
    track = dict(_track(track_id=7, name='Engel', artist='Rasmus Seebach'),
                 extra_data=json.dumps({'origin': {'source': 'itunes', 'id': '1406275328'}}))
    deps = _build_deps(tracks_by_playlist={'p1': [track]}, spotify_auth=False,
                       discovery_source='itunes', fallback_source='itunes')
    deps.get_metadata_fallback_client = lambda: client

    dp.run_playlist_discovery_worker([_playlist('p1', source='soulsync')], deps=deps)

    extra = _written(deps)
    assert extra['matched_data']['id'] == '1406275328'
    assert extra['confidence'] == 1.0
    assert client.search_calls == []


def test_user_playlist_itunes_origin_needs_itunes_as_the_source():
    client = _ITunes()
    assert direct_source_match('itunes', 'deezer', False, '1406275328',
                               fallback_client=client) is None
    assert direct_source_match('itunes', 'itunes', True, '1406275328',
                               fallback_client=client) is None
    assert direct_source_match('itunes', 'itunes', False, 'abc',
                               fallback_client=client) is None
    assert client.session.calls == []
