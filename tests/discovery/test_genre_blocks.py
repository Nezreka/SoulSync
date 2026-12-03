"""blocked genres: never recommended, never hiding what you own."""

from __future__ import annotations

import pytest

from core.discovery import genre_blocks as gb
from core.discovery.blocked import ARTISTS, WORKS, BlockedArtists, hide_blocked, prime_genres
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / 'm.db'))


def _lib_artist(db, name, genres):
    from core.library2.importer import normalize_name
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_artists (name, name_key, genres) VALUES (?, ?, ?)",
                 (name, normalize_name(name), genres))
    conn.commit()
    conn.close()


def _similar(db, name, genres, source='x'):
    conn = db._get_connection()
    conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, genres, profile_id) "
                 "VALUES (?, ?, ?, 1)", (source, name, genres))
    conn.commit()
    conn.close()


def test_a_genre_blocks_its_sub_genres_by_whole_words():
    metal = gb.normalize('Metal')
    assert gb.matches(metal, gb.normalize('Black Metal'))
    assert gb.matches(metal, gb.normalize('heavy-metal'))
    assert not gb.matches(metal, gb.normalize('Metalcore')), 'a word inside a word'
    assert gb.matches(gb.normalize('hip hop'), gb.normalize('Hip-Hop/Rap'))
    assert gb.normalize('R&B') == 'r and b'


def test_genres_read_from_any_shape():
    assert gb.genre_list('["Rock", "Pop"]') == ['Rock', 'Pop']
    assert gb.genre_list('rock, pop') == ['rock', 'pop']
    assert gb.genre_list([{'name': 'Jazz'}, 'Soul']) == ['Jazz', 'Soul']
    assert gb.genre_list(None) == []


def test_blocks_are_per_profile_and_case_blind(db):
    other = db.create_profile(name='sam')
    assert gb.add_block(db, 1, 'Country')
    assert gb.add_block(db, 1, '  country ')  # the same one, once
    assert gb.add_block(db, other, 'Jazz')
    assert gb.list_blocks(db, 1) == ['Country']
    assert BlockedArtists.load(db, 1).genres == frozenset({'country'})
    assert BlockedArtists.load(db, other).genres == frozenset({'jazz'})
    assert not gb.add_block(db, 1, ' - ')
    assert gb.remove_block(db, 1, 'COUNTRY')
    assert BlockedArtists.load(db, 1).is_empty


def test_an_artist_genres_come_from_the_library_first(db):
    _lib_artist(db, 'Metallica', '["Metal"]')
    # a stray row in the similar-artist cache never outvotes the library
    _similar(db, 'Metallica', '["Hip-Hop/Rap"]')
    found = gb.artist_genres(db, ['Metallica', 'Nobody'])
    assert found == {'metallica': {'metal'}, 'nobody': set()}


def test_the_similar_artist_cache_needs_most_rows_to_agree(db):
    for src in ('a', 'b', 'c'):
        _similar(db, 'Tool', '["Metal"]', src)
    _similar(db, 'Tool', '["Hip-Hop/Rap"]', 'd')
    _similar(db, 'Solo', '["Country"]')
    found = gb.artist_genres(db, ['Tool', 'Solo'])
    assert found['tool'] == {'metal'}
    assert found['solo'] == {'country'}


def test_discovery_hides_a_blocked_genre_but_never_what_you_own(db):
    gb.add_block(db, 1, 'metal')
    _lib_artist(db, 'Tool', '["Progressive Metal"]')
    blocked = BlockedArtists.load(db, 1)
    payload = {'artists': [{'artist_name': 'Tool'}, {'artist_name': 'Four Tet', 'genres': ['IDM']}],
               'tracks': [{'artist_name': 'X', 'genres': ['Black Metal']},
                          {'artist_name': 'Tool', 'in_library': True},
                          {'artist_name': 'Y', 'genres': ['Jazz']}],
               'count': 2}
    spec = {'artists': ARTISTS, 'tracks': WORKS}
    prime_genres(blocked, payload, spec)
    assert 'tool' in blocked.artist_genres
    hide_blocked(payload, spec, blocked)
    assert [a['artist_name'] for a in payload['artists']] == ['Four Tet']
    assert [t['artist_name'] for t in payload['tracks']] == ['Tool', 'Y']


def test_an_artist_without_genre_data_passes(db):
    gb.add_block(db, 1, 'metal')
    blocked = BlockedArtists.load(db, 1)
    assert not blocked.blocks_genre({'artist_name': 'Unknown Band'})


def test_a_block_changes_the_fingerprint(db):
    before = BlockedArtists.load(db, 1).fingerprint()
    gb.add_block(db, 1, 'metal')
    assert BlockedArtists.load(db, 1).fingerprint() != before


def test_a_generated_playlist_skips_the_genre_unless_it_is_made_from_you(db):
    from core.personalized.manager import PersonalizedPlaylistManager
    from core.personalized.types import Track
    gb.add_block(db, 1, 'metal')
    _lib_artist(db, 'Tool', '["Metal"]')
    mgr = PersonalizedPlaylistManager(db, deps=None)
    tracks = [Track(track_name='Schism', artist_name='Tool', spotify_track_id='1'),
              Track(track_name='Song', artist_name='Four Tet', spotify_track_id='2')]
    assert [t.artist_name for t in mgr._drop_blocked(tracks, 1, 'discovery_shuffle')] == ['Four Tet']
    assert len(mgr._drop_blocked(tracks, 1, 'daily_mix')) == 2


pytest.importorskip("flask")


@pytest.fixture()
def client(db, monkeypatch):
    import web_server
    import api.discover_routes as routes

    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: db)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: db)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    routes.invalidate_discover_shelf_cache()
    web_server.app.config['TESTING'] = True
    yield web_server.app.test_client()
    routes.invalidate_discover_shelf_cache()


def test_the_routes(client, db):
    gb._COMMON.clear()
    _lib_artist(db, 'Tool', '["Metal"]')
    _lib_artist(db, 'Slayer', '["Metal", "Thrash"]')
    assert client.post('/api/discover/genre-blocks', json={'genre': 'Thrash'}).get_json()['genres'] == ['Thrash']
    assert client.post('/api/discover/genre-blocks', json={'genre': ''}).status_code == 400
    body = client.get('/api/discover/genre-blocks?suggest=1').get_json()
    assert body['genres'] == ['Thrash'] and body['suggestions'][0] == 'Metal'
    assert client.delete('/api/discover/genre-blocks', json={'genre': 'thrash'}).get_json()['removed']
    assert gb.list_blocks(db, 1) == []


def test_a_decorated_discover_route_hides_the_genre(client, db, monkeypatch):
    gb.add_block(db, 1, 'metal')
    _lib_artist(db, 'Tool', '["Metal"]')
    monkeypatch.setattr('core.discovery.stations.build_stations', lambda db, pid: [
        {'name': 'Tool', 'with': [], 'related': []},
        {'name': 'Four Tet', 'with': [], 'related': []}])
    body = client.get('/api/discover/stations').get_json()
    assert [s['name'] for s in body['stations']] == ['Four Tet']
