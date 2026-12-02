"""One indexer that turns down a grab with a 429 rests on its own.

The others keep working: searches leave it out, grabs take the same release
from another indexer, and it comes back when the rest is over.
"""

from __future__ import annotations

import asyncio
import time
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import pytest

from core import prowlarr_throttle as pt


@pytest.fixture(autouse=True)
def _clean():
    pt._reset_for_tests()
    yield
    pt._reset_for_tests()


@pytest.mark.parametrize('url,expected', [
    ('http://prowlarr:9696/12/download?apikey=k&link=abc', 12),
    ('https://p.example/prowlarr/7/download?file=x', 7),
    ('http://prowlarr:9696/api/v1/download?indexerId=5&link=x', 5),
    ('https://indexer.example/getnzb/abc.nzb?apikey=k', None),
    ('magnet:?xt=urn:btih:abc', None),
    ('', None),
    (None, None),
])
def test_indexer_from_a_download_link(url, expected):
    assert pt.indexer_id_from_url(url) == expected


def test_a_rest_ends_and_only_that_indexer_rests(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(pt.time, 'time', lambda: now[0])
    assert pt.note_indexer_rate_limited(3, '120') == 120
    assert pt.is_indexer_resting(3) and not pt.is_indexer_resting(4)
    assert pt.status()['resting_indexers'] == {'3': 1_000_120}
    now[0] += 121
    assert not pt.is_indexer_resting(3) and pt.resting_indexers() == {}


@pytest.mark.parametrize('retry_after,secs', [
    (None, pt.DEFAULT_INDEXER_REST_SECONDS),
    ('nonsense', pt.DEFAULT_INDEXER_REST_SECONDS),
    ('5', 60),                       # never under a minute
    ('999999', 24 * 3600),           # never over a day
    ('600', 600),
])
def test_rest_length(retry_after, secs):
    assert pt.note_indexer_rate_limited(1, retry_after) == secs


def test_retry_after_as_an_http_date():
    when = datetime.now(timezone.utc) + timedelta(minutes=30)
    secs = pt.note_indexer_rate_limited(1, format_datetime(when, usegmt=True))
    assert 1700 < secs <= 1800


def test_a_longer_rest_is_never_cut_short():
    pt.note_indexer_rate_limited(1, '3600')
    pt.note_indexer_rate_limited(1, '60')
    assert pt.resting_indexers()[1] > time.time() + 3000


def test_a_bad_indexer_id_is_ignored():
    assert pt.note_indexer_rate_limited(None) is None
    assert pt.note_indexer_rate_limited('x') is None
    assert pt.resting_indexers() == {}


# ── searches ─────────────────────────────────────────────────────────────────

def test_searches_leave_a_resting_indexer_out():
    from core.prowlarr_client import ProwlarrClient
    client = ProwlarrClient.__new__(ProwlarrClient)
    client._api_get = lambda path, **kw: [
        {'indexerId': 8, 'disabledTill': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}]
    pt.note_indexer_rate_limited(3, '600')
    assert client._backed_off_indexer_ids() == {3, 8}
    client._api_get = lambda path, **kw: None   # status unreadable: the rests still count
    assert client._backed_off_indexer_ids() == {3}


class _Resp:
    def __init__(self, status, headers=None, data=None):
        self.status_code = status
        self.ok = 200 <= status < 300
        self.headers = headers or {}
        self._data = data

    def json(self):
        return self._data


def _client():
    from core.prowlarr_client import ProwlarrClient
    client = ProwlarrClient.__new__(ProwlarrClient)
    client._url = 'http://prowlarr:9696'
    client._api_key = 'k'
    client.is_configured = lambda: True
    return client


def test_a_search_429_from_one_indexer_rests_it(monkeypatch):
    import core.prowlarr_client as pc
    monkeypatch.setattr(pc.http_requests, 'get', lambda *a, **k: _Resp(429, {'Retry-After': '300'}))
    _client()._api_get('search', params=[('query', 'x'), ('indexerIds', 4)])
    assert pt.is_indexer_resting(4)
    # and only that one: the healthy indexers aren't paused for it
    assert pt.status()['cooldown_remaining'] == 0
    # a search across several indexers can't say which one: none rests
    pt._reset_for_tests()
    _client()._api_get('search', params=[('query', 'x'), ('indexerIds', 4), ('indexerIds', 5)])
    assert pt.resting_indexers() == {}
    assert pt.status()['cooldown_remaining'] > 0   # so every search waits a bit


# ── grabs ────────────────────────────────────────────────────────────────────

def test_an_nzb_grab_429_rests_the_indexer_and_says_why(monkeypatch):
    from core.usenet_clients import nzb_fetch

    class _Session:
        max_redirects = 5

        def get(self, *a, **k):
            resp = _Resp(429, {'Retry-After': '900'})
            resp.__enter__ = lambda s=resp: s
            return _Ctx(resp)

        def close(self):
            pass

    monkeypatch.setattr(nzb_fetch, '_session', lambda: _Session())
    with pytest.raises(nzb_fetch.NzbFetchError, match='too many downloads'):
        nzb_fetch.fetch_nzb('http://prowlarr:9696/6/download?apikey=k&link=z')
    assert pt.is_indexer_resting(6)


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    def __enter__(self):
        return self.resp

    def __exit__(self, *a):
        return False


class _Adapter:
    def __init__(self):
        self.added = []

    async def add_torrent(self, url, category=None, save_path=None):
        self.added.append(url)
        return 'id'

    async def add_torrent_file(self, *a, **k):
        raise AssertionError('no payload to add')


def test_a_torrent_grab_429_rests_the_indexer_and_is_not_handed_to_the_client(monkeypatch):
    import requests
    from core.torrent_clients import base
    monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp(429, {'Retry-After': '900'}))
    url = 'http://prowlarr:9696/9/download?apikey=k&link=z'
    adapter = _Adapter()
    assert asyncio.run(base.add_torrent_smart(adapter, url)) is None
    assert pt.is_indexer_resting(9) and adapter.added == []
    # with the release's magnet there is still a way in that skips the indexer
    adapter = _Adapter()
    assert asyncio.run(base.add_torrent_smart(adapter, url, fallback_magnet='magnet:?xt=urn:btih:ab')) == 'id'
    assert adapter.added == ['magnet:?xt=urn:btih:ab']


def test_an_ordinary_failed_fetch_still_hands_the_link_over(monkeypatch):
    import requests
    from core.torrent_clients import base
    monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp(500))
    adapter = _Adapter()
    url = 'http://prowlarr:9696/9/download?apikey=k&link=z'
    assert asyncio.run(base.add_torrent_smart(adapter, url)) == 'id'
    assert adapter.added == [url] and not pt.is_indexer_resting(9)
