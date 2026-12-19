"""#2795: the files search on YouTube shows plain videos, not only what the
YouTube Music catalog lists. A live set that only exists as a video (Yussef
Dayes live from Cape Town) was never shown, because the source only searches
videos when the catalog has nothing at all."""

from __future__ import annotations

import asyncio

from core.search import basic


class _Track:
    def __init__(self, video_id, title, catalog=False):
        self.__dict__.update({
            'username': 'youtube', 'filename': f'{video_id}||{title}', 'title': title,
            'quality_score': 0.5,
            '_source_metadata': {'source': 'youtube', 'catalog': True} if catalog else {},
        })


class _FakeYoutube:
    def __init__(self, catalog, videos):
        self.catalog, self.videos, self.calls = catalog, videos, []

    async def search(self, query, timeout=None, progress_callback=None, *, use_catalog=True):
        self.calls.append(use_catalog)
        if use_catalog and self.catalog:
            return list(self.catalog), []
        return list(self.videos), []


class _Orch:
    def __init__(self, client):
        self._client = client

    def client(self, name):
        return self._client if name == 'youtube' else None


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def test_videos_the_catalog_does_not_list_are_shown_after_the_catalog_hits():
    yt = _FakeYoutube(
        catalog=[_Track('aaaaaaaaaaa', 'Yussef Dayes - Rust', catalog=True)],
        videos=[_Track('aaaaaaaaaaa', 'Yussef Dayes - Rust (Official Audio)'),
                _Track('bbbbbbbbbbb', 'Yussef Dayes - Live from Cape Town')])
    rows = basic.run_basic_search('yussef dayes live from cape town', _Orch(yt), _run,
                                  source='youtube')
    titles = [r['title'] for r in rows]
    assert 'Yussef Dayes - Live from Cape Town' in titles
    assert titles.count('Yussef Dayes - Rust') == 1
    assert 'Yussef Dayes - Rust (Official Audio)' not in titles      # same video once
    assert yt.calls == [True, False]


def test_an_empty_catalog_is_not_searched_twice():
    yt = _FakeYoutube(catalog=[], videos=[_Track('bbbbbbbbbbb', 'Live from Cape Town')])
    rows = basic.run_basic_search('q', _Orch(yt), _run, source='youtube')
    assert [r['title'] for r in rows] == ['Live from Cape Town']
    assert yt.calls == [True]


def test_another_source_is_left_alone():
    class _Other(_FakeYoutube):
        pass
    other = _Other(catalog=[_Track('aaaaaaaaaaa', 'x', catalog=True)], videos=[])

    class _OrchOther(_Orch):
        def client(self, name):
            return self._client if name == 'tidal' else None
    basic.run_basic_search('q', _OrchOther(other), _run, source='tidal')
    assert other.calls == [True]
