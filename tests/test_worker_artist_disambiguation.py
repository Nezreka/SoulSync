"""Per-worker same-name artist disambiguation (#868).

When several artists of a name come back, each enrichment worker takes the one
with the library's own releases, not whichever the source ranked first. The rule
is ``core.library2.whose_artist``'s; here each worker asks it through its own
client, in the shapes that one answers with.
"""

from __future__ import annotations

import importlib
import types
from contextlib import closing

import pytest

from core.library2.provider_writes import write_provider_enrichment
from database.music_database import MusicDatabase
from tests.lib2_seed import RowDb, track

# The owned library: the RIGHT "Rone" made these.
OWNED = ['Tohu Bohu', 'Creatures', 'Mirapolis']
#: a Spotify id is never all digits, an iTunes one always is
WRONG, RIGHT = '1', '2'
ALBUMS = {WRONG: ['Mixtape Vol 1', 'Random Single'], RIGHT: ['Tohu Bohu (Deluxe)', 'Creatures']}


class _Client:
    """two Rones, the wrong one ranked first. every service by its own names"""

    def __init__(self, service):
        self.service = service

    def id(self, page):
        return page.rjust(22, 's') if self.service == 'spotify' else page

    def _page(self, page):
        return {'id': self.id(page), 'name': 'Rone'}

    def search_artists(self, _name, limit=5, **_k):
        found = [self._page(WRONG), self._page(RIGHT)]
        return [types.SimpleNamespace(**one) for one in found] if self.service in (
            'spotify', 'itunes', 'deezer', 'discogs', 'jiosaavn') else found

    def get_artist_albums(self, page, **_k):
        return [types.SimpleNamespace(name=title) for title in ALBUMS.get(str(page).strip('s'), [])]

    def get_artist_albums_list(self, page):
        return [{'title': title} for title in ALBUMS.get(page, [])]

    def get_artist(self, page):
        titles = ALBUMS.get(str(page), [])
        return {**self._page(str(page)), 'albums': {'total': len(titles), 'items': [{'title': one} for one in titles]}}

    get_artist_info = _fetch_and_cache_artist = get_artist


@pytest.fixture
def library(tmp_path):
    path = str(tmp_path / 'music.db')
    with closing(MusicDatabase(path)._get_connection()) as conn:
        for title in OWNED:
            track(conn, 'Rone', title, f'{title} Song', duration=200_000)
        conn.commit()
    return RowDb(path)


def _process(library, service, cls):
    worker = object.__new__(type('Worker', (getattr(importlib.import_module(f'core.{service}_worker'), cls),),
                                 {'client': _Client(service)}))
    worker.db, worker.retry_days, worker.name_similarity_threshold = library, 30, 0.80
    worker.stats = {'matched': 0, 'not_found': 0, 'pending': 0, 'errors': 0}
    worker._update_artist = lambda _artist_id, page: found.append(page['id'] if isinstance(page, dict) else page.id)
    found = []
    worker._process_item({'type': 'artist', 'id': 1, 'name': 'Rone'})
    return [str(page).strip('s') for page in found], worker.stats


@pytest.mark.parametrize('service, cls', [
    ('spotify', 'SpotifyWorker'), ('itunes', 'iTunesWorker'), ('deezer', 'DeezerWorker'),
    ('qobuz', 'QobuzWorker'), ('discogs', 'DiscogsWorker')])
def test_a_worker_takes_the_artist_with_the_owned_releases(library, service, cls):
    found, stats = _process(library, service, cls)
    assert found == [RIGHT] and stats['matched'] == 1


@pytest.mark.parametrize('service, cls', [
    ('tidal', 'TidalWorker'), ('jiosaavn', 'JioSaavnWorker'), ('genius', 'GeniusWorker')])
def test_where_nobody_lists_the_releases_the_songs_say_it(library, service, cls):
    """these can't list what is on a page, so until a song is matched there
    nobody can tell the two Rones apart"""
    assert _process(library, service, cls) == ([], {'matched': 0, 'not_found': 1, 'pending': 0, 'errors': 0})
    with closing(library._get_connection()) as conn:
        for track_id, title in conn.execute('SELECT id, title FROM lib2_tracks').fetchall():
            write_provider_enrichment(
                conn, entity_type='track', entity_id=track_id, service=service, provider_id=f't{track_id}',
                payload={'provider_entity_id': f't{track_id}', 'title': title, 'duration_ms': 200_000, 'isrc': None,
                         'artists': [{'id': RIGHT, 'name': 'Rone'}]})
        conn.commit()
    found, stats = _process(library, service, cls)
    assert found == [RIGHT] and stats['matched'] == 1


def _mb_service(owned_release_groups):
    from core.musicbrainz_service import MusicBrainzService
    s = object.__new__(MusicBrainzService)
    s._check_cache = lambda *a, **k: None
    s._save_to_cache = lambda *a, **k: None
    s._calculate_similarity = lambda a, b: 1.0
    s.mb_client = types.SimpleNamespace(
        search_artist=lambda name, limit=5, strict=True, raise_on_error=False: [
            {'id': 'wrong_mbid', 'name': 'Rone', 'score': 100},  # ranked first
            {'id': 'right_mbid', 'name': 'Rone', 'score': 90},
        ],
        browse_artist_release_groups=lambda mbid, limit=100, raise_on_error=False: (
            owned_release_groups.get(mbid) or {}).get('release-groups'),
    )
    return s


def test_musicbrainz_picks_artist_overlapping_owned_catalog():
    rg = {
        'wrong_mbid': {'release-groups': [{'title': 'Other Stuff'}]},
        'right_mbid': {'release-groups': [{'title': 'Tohu Bohu'}, {'title': 'Creatures'}]},
    }
    result = _mb_service(rg).match_artist('Rone', owned_titles=OWNED)
    assert result is not None
    assert result['mbid'] == 'right_mbid'


def test_musicbrainz_without_owned_titles_keeps_legacy_behavior():
    """No owned titles → highest-confidence (name-order first) candidate, unchanged."""
    rg = {'wrong_mbid': {'release-groups': []}, 'right_mbid': {'release-groups': []}}
    result = _mb_service(rg).match_artist('Rone')  # no owned_titles
    assert result['mbid'] == 'wrong_mbid'  # the top-confidence pick


def test_musicbrainz_cache_hit_used_when_catalog_overlaps():
    """A cached mbid whose catalog overlaps the owned albums is trusted (no re-resolve)."""
    rg = {'cached_mbid': {'release-groups': [{'title': 'Tohu Bohu'}, {'title': 'Creatures'}]}}
    s = _mb_service(rg)
    s._check_cache = lambda *a, **k: {'musicbrainz_id': 'cached_mbid', 'confidence': 95}
    s.mb_client.search_artist = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("must not re-search when the cached match fits the library"))
    result = s.match_artist('Rone', owned_titles=OWNED)
    assert result['mbid'] == 'cached_mbid'
    assert result['cached'] is True


def test_musicbrainz_stale_cache_is_bypassed_and_re_resolved():
    """A cached mbid with ZERO owned-catalog overlap (wrong same-name artist) is
    bypassed → fresh disambiguated resolve. This is what makes a re-match work for
    MB despite the 90-day cache TTL (#868)."""
    rg = {
        'cached_wrong': {'release-groups': [{'title': 'Unrelated'}]},   # the stale cache
        'wrong_mbid': {'release-groups': [{'title': 'Other Stuff'}]},
        'right_mbid': {'release-groups': [{'title': 'Tohu Bohu'}, {'title': 'Creatures'}]},
    }
    s = _mb_service(rg)
    s._check_cache = lambda *a, **k: {'musicbrainz_id': 'cached_wrong', 'confidence': 95}
    result = s.match_artist('Rone', owned_titles=OWNED)
    assert result['mbid'] == 'right_mbid'   # re-resolved + disambiguated
    assert result.get('cached') is not True
