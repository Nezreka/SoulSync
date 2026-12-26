"""The listening poll read every Plex track as an object, every half hour, to
find the played ones: 313,000 songs took the server from 0.7 to 2.9 GB, and
python kept most of it (#2936). It asks for the played ones now, a page at a
time. A small Plex answers here, through the real plexapi."""

from __future__ import annotations

import gc
import re
import weakref
from urllib.parse import unquote
from xml.etree import ElementTree as ET

import pytest
from plexapi.audio import Track
from plexapi.exceptions import BadRequest
from plexapi.library import MusicSection

from core.plex_client import PlexClient

_FIELD = ('<Field key="track.viewCount" title="Plays" type="integer"/>'
          '<Field key="track.userRating" title="Rating" type="integer"/>')
_META = ('<MediaContainer size="0" totalSize="0"><Meta>'
         '<Type key="/library/sections/1/all?type=10" type="track" title="Tracks" active="1">{field}</Type>'
         '<FieldType type="integer"><Operator key="=" title="is"/>'
         '<Operator key="&gt;&gt;=" title="is greater than"/></FieldType>'
         '</Meta></MediaContainer>')


class Plex:
    """a music section of ``total`` songs, every tenth one played"""
    _baseurl, _token, friendlyName = 'http://plex', 't', 'Home'

    def __init__(self, total, *, knows_plays=True, broken_at=None):
        self.total, self.broken_at, self.asked = total, broken_at, []
        self.meta = _META.format(field=_FIELD if knows_plays else '')
        self.library = self

    def _track(self, i):
        plays = f'viewCount="{i % 7 + 1}"' if i % 10 == 0 else ''
        stars = 'userRating="8.0"' if i == 3 else 'userRating="0.0"'
        return (f'<Track ratingKey="{i}" key="/library/metadata/{i}" type="track" title="t{i}" {plays} {stars}>'
                f'<Media id="{i}"><Part id="{i}" key="/p/{i}" file="/music/{i}.flac"/></Media></Track>')

    def query(self, key, headers=None, params=None, **_kw):
        key = unquote(key)
        headers = headers or {}
        if 'type=10' not in key or 'includeMeta=1' in key and 'X-Plex-Container-Start' not in headers:
            return ET.fromstring(self.meta)
        start, size = (int(headers[f'X-Plex-Container-{k}']) for k in ('Start', 'Size'))
        self.asked.append((key, start, size))
        if self.broken_at is not None and start >= self.broken_at:
            raise TimeoutError('read timed out')
        ids = [i for i in range(self.total) if not re.search(r'viewCount>>=0', key) or i % 10 == 0]
        rows = ''.join(self._track(i) for i in ids[start:start + size])
        return ET.fromstring(f'<MediaContainer size="{size}" totalSize="{len(ids)}">{rows}</MediaContainer>')

    def playlists(self):
        return []


def _client(plex, monkeypatch, page=50):
    client = PlexClient.__new__(PlexClient)
    client.server, client._all_libraries_mode, client._scan_retries = plex, False, 1
    client.music_library = MusicSection(plex, ET.fromstring('<Directory key="1" type="artist" title="Music"/>'))
    client.ensure_connection = lambda: True
    client._WALK_PAGE = page
    monkeypatch.setattr('core.plex_client.time.sleep', lambda *_a: None)
    return client


@pytest.fixture
def alive(monkeypatch):
    """the most track objects there were at once"""
    seen, most = weakref.WeakSet(), [0]
    real = Track._loadData

    def load(self, data):
        seen.add(self)
        most[0] = max(most[0], len(seen))
        return real(self, data)
    # a weakset needs hash and eq that don't read half-built tracks
    monkeypatch.setattr(Track, '__hash__', object.__hash__, raising=False)
    monkeypatch.setattr(Track, '__eq__', object.__eq__, raising=False)
    monkeypatch.setattr(Track, '_loadData', load)
    gc.collect()
    return most


def test_the_poll_asks_plex_for_played_tracks_only(monkeypatch):
    plex = Plex(1200)
    counts = _client(plex, monkeypatch).get_track_play_counts()
    assert counts == {str(i): i % 7 + 1 for i in range(0, 1200, 10)}
    assert all('track.viewCount>>=0' in key for key, _s, _n in plex.asked)
    assert [s for _k, s, _n in plex.asked] == [0, 50, 100]      # 120 played ones, not 1,200


def test_a_server_without_that_filter_is_read_whole_a_page_at_a_time(monkeypatch, alive):
    plex = Plex(1200, knows_plays=False)
    counts = _client(plex, monkeypatch).get_track_play_counts()
    assert counts == {str(i): i % 7 + 1 for i in range(0, 1200, 10)}
    assert not any('viewCount' in key for key, _s, _n in plex.asked)
    assert 50 <= alive[0] < 600         # a few pages waiting for the collector, never the library


def test_ratings_are_read_from_every_track(monkeypatch):
    """the cleaner deletes by these: no filter decides what it hears about"""
    plex = Plex(120)
    signals = _client(plex, monkeypatch).get_curation_signals()['Home']
    assert {r['path'] for r in signals} == {f'/music/{i}.flac' for i in range(120)}
    assert next(r for r in signals if r['path'] == '/music/3.flac')['rating'] == 4.0
    assert not any('>>=' in key for key, _s, _n in plex.asked)


def test_a_page_that_stays_unreadable_is_no_answer_not_a_part(monkeypatch):
    client = _client(Plex(1200, broken_at=50), monkeypatch)
    assert client.get_track_play_counts() == {}
    assert client.get_curation_signals() == {}


def test_one_slow_page_is_asked_again_alone(monkeypatch):
    plex = Plex(120)
    real, failed = plex.query, []

    def flaky(key, headers=None, **kw):
        if (headers or {}).get('X-Plex-Container-Start') == '50' and not failed:
            failed.append(1)
            raise TimeoutError('read timed out')
        return real(key, headers=headers, **kw)
    plex.query = flaky
    signals = _client(plex, monkeypatch).get_curation_signals()['Home']
    assert len(signals) == 120 and failed
    assert [s for _k, s, _n in plex.asked] == [0, 50, 100]


def test_every_music_library_is_read_in_all_libraries_mode(monkeypatch):
    client = _client(Plex(120), monkeypatch)
    one = client.music_library
    two = MusicSection(client.server, ET.fromstring('<Directory key="2" type="artist" title="Kids"/>'))
    client._all_libraries_mode, client.music_library = True, None
    client.server.sections = lambda: [one, two]
    assert len(client.get_track_play_counts()) == 12
    assert {key.split('/all')[0] for key, _s, _n in client.server.asked} == {
        '/library/sections/1', '/library/sections/2'}


def test_libraries_that_cannot_be_listed_leave_the_ratings_alone(monkeypatch):
    """an empty answer would read as "nobody rated anything\""""
    client = _client(Plex(120), monkeypatch)
    client._all_libraries_mode, client.music_library = True, None

    def down():
        raise BadRequest('down')
    client.server.sections = down
    assert client.get_curation_signals() == {}
    assert client.get_track_play_counts() == {}
