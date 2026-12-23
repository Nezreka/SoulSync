"""Who a mix is about, and where the songs you don't have come from
(core/personalized/recipe_circle, and the discovery side of the recipes)."""

from __future__ import annotations

import json
import random
import sqlite3
import threading
import time
from datetime import date, timedelta

import pytest

from core import lastfm_fallback
from core.discovery import feedback, genre_blocks
from core.personalized import recipe_circle as C
from core.personalized import recipe_library
from core.personalized import recipes as R
from core.personalized.recipe_library import Library, Pool
from core.personalized.recipes import Recipe
from database.music_database import MusicDatabase

DISCOVERY = {'library': 0, 'discovery': 1, 'trending': 0}
LIBRARY = {'library': 1, 'discovery': 0, 'trending': 0}


@pytest.fixture(autouse=True)
def _fresh():
    recipe_library._kept.clear()
    yield
    recipe_library._kept.clear()


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / 'm.db'))


@pytest.fixture()
def online(monkeypatch):
    """the outside world: who is like whom, a genre's artists, their songs"""
    world = {'like': {}, 'genre': {}, 'asked': []}

    def similar_artists(name, limit=30, **k):
        world['asked'].append(('like', name))
        return [{'name': n} for n in world['like'].get(name.casefold(), [])], 'x'

    def tag_top_artists(tag, limit=30, **k):
        world['asked'].append(('genre', tag))
        return [{'name': n} for n in world['genre'].get(tag.casefold(), [])], 'x'

    def deezer_top_songs(name, limit=20):
        world['asked'].append(('songs', name))
        return [{'id': f'{name}-{i}', 'source': 'deezer', 'name': f'{name} hit {i}', 'artists': [{'name': name.title()}],
                 'album': {'id': '1', 'name': 'Al', 'images': []}, 'duration_ms': 200_000, 'popularity': 90 - i}
                for i in range(8)]
    monkeypatch.setattr(C, 'ONLINE', True)
    monkeypatch.setattr(lastfm_fallback, 'similar_artists', similar_artists)
    monkeypatch.setattr(lastfm_fallback, 'tag_top_artists', tag_top_artists)
    monkeypatch.setattr(lastfm_fallback, 'deezer_top_songs', deezer_top_songs)
    return world


def _artist(db, aid, name, genres='[]', songs=(), album='LP', album_genres=None, **ids):
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres, spotify_id, external_ids) "
                     "VALUES (?,?,?,?,?,?)", (aid, name, name.lower(), genres, ids.get('spotify'),
                                              json.dumps({k: v for k, v in ids.items() if k != 'spotify'})))
        if songs:
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, origin, genres) "
                         "VALUES (?,?,?,2000,'library',?)", (aid * 10, album, aid, album_genres or '[]'))
        for n, song in enumerate(songs):
            title, known = song if isinstance(song, tuple) else (song, None)
            tid = conn.execute("INSERT INTO lib2_tracks (title, album_id, duration, enrichment) VALUES (?,?,200000,?)",
                               (title, aid * 10, json.dumps({'lastfm': {'playcount': known}} if known else {}))).lastrowid
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?,?,1)",
                         (tid, f'/m/{aid}-{n}.flac'))
        conn.commit()


def _like(db, source, names, profile_id=1):
    with db._get_connection() as conn:
        for rank, name in enumerate(names, 1):
            name, spotify = name if isinstance(name, tuple) else (name, None)
            conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similar_artist_spotify_id, "
                         "similarity_rank, profile_id) VALUES (?,?,?,?,?)", (source, name, spotify, rank, profile_id))
        conn.commit()


def _found(db, songs):
    """discovery pool rows: (artist, title, popularity, genres, day)"""
    with db._get_connection() as conn:
        for n, (artist, title, pop, genres, *day) in enumerate(songs):
            conn.execute("INSERT INTO discovery_pool (deezer_track_id, track_name, artist_name, album_name, popularity,"
                         " release_date, artist_genres, profile_id, source, track_data_json, duration_ms)"
                         " VALUES (?,?,?,'Al',?,?,?,1,'deezer','{}',200000)",
                         (f'{artist}{n}', title, artist, pop, day[0] if day else '2020-01-01', genres))
        conn.commit()


def _who(tracks):
    return [t['artists'][0]['name'] for t in tracks]


def _mix(db, **kw):
    return R.generate(db, 1, 1, Recipe.from_dict({'name': 'x', 'length': 10, **kw}), seed='s')


# ── the circle ──

def test_the_seeds_take_turns(db):
    _artist(db, 1, 'One', spotify='s1')
    _artist(db, 2, 'Two', deezer='d2')
    _like(db, 's1', ['A1', 'A2', 'A3'])
    _like(db, 'd2', ['B1', 'A1', 'B2'])
    got = C.around(db, ['One', 'Two'])
    assert [a.name for a in got] == ['a1', 'b1', 'a2', 'a3', 'b2']
    assert (got[0].seed, got[1].seed) == ('one', 'two') and all(a.near for a in got)


def test_further_out_takes_more_than_one_link(db):
    _artist(db, 1, 'One', spotify='s1')
    _like(db, 's1', [('Near', 'n1'), ('Close', 'n2')])
    _like(db, 'n1', ['Both', 'Only near', 'One'])
    _like(db, 'n2', ['Both', 'Only close'])
    got = C.around(db, ['One'])
    assert [(a.name, a.near) for a in got] == [('near', True), ('close', True), ('both', False)]


def test_who_says_they_are_like_the_seed_counts_too(db):
    """nobody ever looked up the seed, but the library's artists name it"""
    _artist(db, 1, 'Fan', spotify='f1')
    _like(db, 'f1', ['Somebody', 'The Seed'])
    assert [a.name for a in C.around(db, ['the seed'])] == ['fan']


def test_a_removed_profiles_leftovers_are_not_read(db):
    _artist(db, 1, 'One', spotify='s1')
    _like(db, 'gone1', [('Two', 't2')], profile_id=99)
    _like(db, 't2', ['Somebody'])
    assert C.around(db, ['two']) == []


def test_a_seed_nobody_knows_here_is_looked_up_and_the_known_one_is_not(db, online):
    _artist(db, 1, 'One', spotify='s1')
    _like(db, 's1', [f'S{i}' for i in range(C.FEW)])
    online['like']['new'] = ['N1', 'S0', 'New']
    got = C.similar(db, ['One', 'New'])
    assert got['new'] == ['N1', 'S0'], "never like itself"
    assert online['asked'] == [('like', 'new')]


def test_asking_stops_at_the_time_and_a_failure_is_no_answer(monkeypatch):
    monkeypatch.setattr(C, 'ONLINE', True)
    hold = threading.Event()

    def what(name):
        if name == 'slow':
            hold.wait(10)
        return 1 / 0 if name == 'broken' else name.upper()
    t = time.monotonic()
    try:
        assert C.ask(what, ['a', 'slow', 'broken', 'b'], time.monotonic() + 0.4) == {'a': 'A', 'b': 'B'}
        assert time.monotonic() - t < 5
        assert C.ask(what, ['a'], time.monotonic() - 1) == {}
    finally:
        hold.set()


# ── songs you don't have ──

def test_a_seed_nobody_here_has_heard_of_still_makes_a_whole_mix(db, online):
    online['like']['fela'] = [f'Afro {i}' for i in range(14)]
    got = _mix(db, seeds=['Fela'], mix=DISCOVERY)
    assert len(got['tracks']) == 10 and _who(got['tracks'])[0] == 'Fela'
    assert got['tracks'][0]['why'] == {'kind': 'seed'}
    assert {t['why']['kind'] for t in got['tracks'][1:]} == {'similar'} and got['tracks'][1]['why']['to'] == 'Fela'
    assert all(t['id'] and t['source'] == 'deezer' and t['owned'] is False for t in got['tracks'])


def test_nobody_is_asked_when_the_pool_has_enough(db, online):
    _artist(db, 1, 'One', spotify='s1')
    names = [f'P{i}' for i in range(40)]
    _like(db, 's1', names)
    _found(db, [(n, f'{n} song', 50, '[]') for n in names])
    assert len(_mix(db, seeds=['One'], mix=DISCOVERY)['tracks']) == 10
    assert not [a for a in online['asked'] if a[0] == 'songs' and a[1] != 'one']


def test_an_asked_song_has_no_year_so_a_mix_with_years_goes_without(db, online):
    online['like']['fela'] = ['Afro 1']
    got = _mix(db, seeds=['Fela'], mix=DISCOVERY, year_from=1970, year_to=1979)
    assert not [a for a in online['asked'] if a[0] == 'songs'] or got['broadened'] == ['year_range']


def test_an_artist_you_have_or_blocked_is_never_asked_for(db, online):
    _artist(db, 1, 'Afro 1', songs=['Mine'])
    _artist(db, 2, 'Afro 2', genres='["afrobeat"]')
    db.add_blocklist_entry(1, 'artist', 'Afro 3')
    online['like']['fela'] = [f'Afro {i}' for i in range(1, 6)]
    got = _mix(db, seeds=['Fela'], mix=DISCOVERY, exclude_tags=['afrobeat'])
    assert set(_who(got['tracks'])) == {'Fela', 'Afro 4', 'Afro 5'}
    assert {n for k, n in online['asked'] if k == 'songs'} == {'fela', 'afro 4', 'afro 5'}


def test_a_genre_the_tags_dont_know_goes_by_who_plays_it(db, online):
    _artist(db, 1, 'Slowdive', genres='["alternative"]', songs=['Alison'])
    _artist(db, 2, 'Adele', genres='["pop"]', songs=['Hello'])
    online['genre']['shoegaze'] = ['Slowdive', 'Ride']
    got = _mix(db, genres=['shoegaze'], mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    assert set(_who(got['tracks'])) == {'Slowdive', 'Ride'}
    # and one the tags do know is not looked up
    online['asked'].clear()
    for n in range(20):
        _artist(db, 10 + n, f'R{n}', genres='["krautrock"]', songs=['x'])
    recipe_library._kept.clear()
    _mix(db, genres=['krautrock'], mix=LIBRARY)
    assert online['asked'] == []


def test_only_that_artists_songs_not_the_nearest_names(monkeypatch):
    answers = {'search/artist': {'data': [{'id': 7, 'name': 'Tool Academy'}]},
               'artist/7/top': {'data': [
                   {'id': 1, 'title': 'Wrong', 'artist': {'name': 'Tool Academy'}, 'album': {}},
                   {'id': 2, 'title': 'Right', 'artist': {'name': 'TOOL'}, 'duration': 200, 'rank': 640_000,
                    'album': {'id': 5, 'title': 'Lateralus', 'cover_xl': 'c'}}]}}
    monkeypatch.setattr(lastfm_fallback, '_deezer_get', lambda e, p=None: answers.get(e))
    [song] = lastfm_fallback.deezer_top_songs('Tool')
    assert (song['name'], song['id'], song['source'], song['duration_ms'], song['popularity']) == (
        'Right', '2', 'deezer', 200_000, 64)
    assert song['album'] == {'id': '5', 'name': 'Lateralus', 'images': [{'url': 'c'}]}


def test_how_fast_an_unheard_song_is_isnt_known(db):
    _found(db, [('Soen', 'One', 40, '["metal"]')])
    recipe = Recipe.from_dict({'name': 'x', 'genres': ['metal'], 'bpm_from': 170})
    pool = Pool(db, 1)
    assert R.discovery_pool(db, recipe, [], set(), pool, random.Random(0)) == []
    assert R.trending_pool(recipe, set(), pool) == []
    assert R.new_releases_pool(recipe, set(), pool, [], today='2020-01-02') == []


def test_a_blocked_genre_is_passed_over_before_the_reading_stops(db, monkeypatch):
    """the first forty were all of it, and the mix came out empty"""
    monkeypatch.setattr(R, '_ARTISTS_AT_ONCE', 10)
    _found(db, [*((f'Bad {i}', 'x', 99, '["metal", "nu metal"]') for i in range(60)),
                *((f'Good {i}', 'x', 10, '["metal"]') for i in range(12))])
    genre_blocks.add_block(db, 1, 'nu metal')
    got = _mix(db, genres=['metal'], mix={'library': 0, 'discovery': 0, 'trending': 1})
    assert len(got['tracks']) == 10 and all(n.startswith('Good') for n in _who(got['tracks']))


def test_a_new_album_of_a_blocked_genre_and_a_song_you_said_not_now_to_stay_out(db):
    day = (R._now() - timedelta(days=5)).strftime('%Y-%m-%d')
    _found(db, [('Bad', 'New one', 90, '["metal", "nu metal"]', day), ('Good', 'New too', 50, '["metal"]', day)])
    genre_blocks.add_block(db, 1, 'nu metal')
    assert _who(_mix(db, genres=['metal'], mix={'new_releases': 1})['tracks']) == ['Good']

    feedback.record(db, 1, 'not_now', {'type': 'track', 'name': 'New too', 'artist_name': 'Good'})
    assert _mix(db, genres=['metal'], mix=DISCOVERY)['tracks'] == []


def test_a_blocked_genre_never_takes_your_own_songs(db):
    _artist(db, 1, 'Deftones', '["metal", "nu metal"]', ['Digital Bath'])
    genre_blocks.add_block(db, 1, 'nu metal')
    assert _who(_mix(db, genres=['metal'], mix=LIBRARY)['tracks']) == ['Deftones']


def test_never_these_genres_goes_by_the_album_too(db):
    _artist(db, 1, 'Ulver', '["metal"]', ['a'], album_genres='["metal", "black metal"]')
    _artist(db, 2, 'Opeth', '["metal"]', ['b'], album_genres='["metal"]')
    got = _mix(db, genres=['metal'], mix=LIBRARY, exclude_tags=['black metal'])
    assert _who(got['tracks']) == ['Opeth']


def test_no_christmas_songs_in_july_unless_the_recipe_asks(db, monkeypatch):
    from core import holiday_music

    class July(date):
        @classmethod
        def today(cls):
            return date(2026, 7, 10)
    monkeypatch.setattr(holiday_music, 'date', July)
    monkeypatch.setattr(holiday_music, '_saved_settings', lambda config=None: {
        'mode': 'season', 'season_start': '11-15', 'season_end': '01-06', 'write_tag': False})
    _artist(db, 1, 'Low', '["slowcore", "christmas"]', ['Just Like Christmas'], album='Christmas')
    _artist(db, 2, 'Codeine', '["slowcore"]', ['Loss Leader'])
    assert _who(_mix(db, genres=['slowcore'], mix=LIBRARY)['tracks']) == ['Codeine']
    assert 'Low' in _who(_mix(db, genres=['slowcore', 'christmas'], mix=LIBRARY)['tracks'])


def test_an_artist_spelled_two_ways_is_one_artist(db):
    _found(db, [('MGMT', 'Kids', 80, '["indie"]'), ('Mgmt', 'Time', 70, '["indie"]')])
    got = _mix(db, genres=['indie'], mix=DISCOVERY)
    assert len(got['tracks']) == 1


def test_reading_an_artists_songs_never_walks_the_profile(db):
    """that index is most of a 240k table: three seconds for sixty artists"""
    seen = []
    with db._get_connection() as conn:       # a new database has it from its second start
        conn.execute('CREATE INDEX IF NOT EXISTS idx_discovery_pool_artist_name_lower ON discovery_pool '
                     '(LOWER(artist_name))')
        conn.commit()
    pool = Pool(db, 1)
    real = db._get_connection

    class Spy:
        def __enter__(self):
            self.conn = real()
            return self

        def __exit__(self, *a):
            self.conn.close()

        def execute(self, sql, args=()):
            seen.append(' '.join(r[3] for r in self.conn.execute('EXPLAIN QUERY PLAN ' + sql, args)))
            return self.conn.execute(sql, args)
    db._get_connection = Spy
    try:
        pool.by_artists(['a'])
        pool.artists()
    finally:
        db._get_connection = real
    assert 'idx_discovery_pool_artist_name_lower' in seen[0]
    assert 'COVERING INDEX idx_discovery_pool_shelf' in seen[1]


def test_the_pool_is_read_without_the_index_too(db):
    _found(db, [('Soen', 'One', 40, '["metal"]')])
    with db._get_connection() as conn:
        conn.execute('DROP INDEX IF EXISTS idx_discovery_pool_shelf')
        conn.execute('DROP INDEX IF EXISTS idx_discovery_pool_artist_name_lower')
        conn.commit()
        with pytest.raises(sqlite3.OperationalError):
            conn.execute('SELECT 1 FROM discovery_pool INDEXED BY idx_discovery_pool_shelf')
    assert [(a.name, a.popularity) for a in Pool(db, 1).artists()] == [('Soen', 40)]
    assert [r['track_name'] for r in Pool(db, 1).by_artists(['SOEN'])] == ['One']


# ── which song of an artist ──

def test_the_song_itself_comes_before_a_live_take_of_it(db):
    _found(db, [('Soen', 'Martyrs (Live in Milan)', 95, '["metal"]'), ('Soen', 'Lotus - Instrumental', 94, '["metal"]'),
                ('Soen', 'Lucidity', 60, '["metal"]')])
    for seed in 'abcdef':
        got = R.generate(db, 1, 1, Recipe.from_dict({'name': 'x', 'genres': ['metal'], 'mix': DISCOVERY}), seed=seed)
        assert [t['name'] for t in got['tracks']] == ['Lucidity']


def test_of_two_you_play_as_much_it_is_the_song_not_the_live_take(db):
    _artist(db, 1, 'Muse', '["rock"]', ['Uno (Live)', 'Uno', 'Hysteria'])
    with db._get_connection() as conn:
        tids = {t: i for i, t in conn.execute("SELECT id, title FROM lib2_tracks")}
        for title in ('Uno (Live)', 'Uno'):
            for n in range(3):
                conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, "
                             "profile_id) VALUES (?, ?, 'Muse', ?, ?, 1)",
                             (f'{title}{n}', title, f'2026-01-0{n + 1} 00:00:00', tids[title]))
        conn.commit()
    recipe = Recipe.from_dict({'name': 'x', 'genres': ['rock'], 'mix': LIBRARY})
    for seed in range(8):
        assert [t['name'] for t in R.library_pool(db, recipe, 1, [], random.Random(seed))] == ['Uno']


def test_a_song_from_an_earlier_mix_waits_behind_everybodys_new_ones(db):
    _found(db, [('Soen', 'Lotus', 90, '["metal"]'), ('Soen', 'Lucidity', 80, '["metal"]'),
                ('Tesseract', 'King', 90, '["metal"]')])
    recipe = Recipe.from_dict({'name': 'x', 'seeds': ['Opeth'], 'mix': DISCOVERY})
    # an older mix had it, so its artist isn't waiting, only the song
    past = R.Past([[R._song('Soen', 'Lotus')]], [])
    for seed in range(6):
        got = R.discovery_pool(db, recipe, ['soen', 'tesseract'], set(), Pool(db, 1), random.Random(seed), past)
        assert [t['name'] for t in got][-1] == 'Lotus' and len(got) == 3


def test_a_live_take_is_better_than_nothing(db):
    _found(db, [('Soen', 'Martyrs (Live in Milan)', 95, '["metal"]')])
    assert len(_mix(db, genres=['metal'], mix=DISCOVERY)['tracks']) == 1


def test_a_new_song_comes_before_a_newer_live_take(db):
    _found(db, [('Soen', 'Old one (Live)', 50, '["metal"]', '2026-02-01'),
                ('Soen', 'New one', 50, '["metal"]', '2026-01-20'),
                ('Other', 'Newer', 50, '["metal"]', '2026-01-25')])
    recipe = Recipe.from_dict({'name': 'x', 'genres': ['metal'], 'mix': {'new_releases': 1}})
    got = R.new_releases_pool(recipe, set(), Pool(db, 1), [], today='2026-02-02')
    assert [t['name'] for t in got] == ['Newer', 'New one', 'Old one (Live)']


@pytest.mark.parametrize('title,album,second', [
    ('Uno', 'Showbiz', False), ('Demolition Man', '', False), ('Cover Me', '', False), ('Live Forever', '', False),
    ('Mix It Up', '', False), ('Song - 2009 Remaster', '', False), ('May This Be Love', '', False),
    ('Song - Live at Wembley', '', True), ('Song', 'MTV Unplugged', True), ('Song (Club Mix)', '', True),
    ('Song (Demo)', '', True), ('WE (feat. X) - Xcel Energy Center, St Paul, MN. Oct 03 2019', '', True)])
def test_what_is_a_second_choice(title, album, second):
    assert R.is_second_choice(title, album, 200_000) is second


def test_an_artist_you_never_played_is_in_with_a_song_people_know(db):
    _artist(db, 1, 'Muse', '["rock"]', [*(f'B side {i}' for i in range(20)), ('Uno', 900), ('Hysteria', 5000),
                                         ('Starlight (Live)', 99_000)])
    names = {R.generate(db, 1, 1, Recipe.from_dict({'name': 'x', 'genres': ['rock'], 'mix': LIBRARY}), seed=s)
             ['tracks'][0]['name'] for s in 'abcdefgh'}
    assert names == {'Uno', 'Hysteria'}


def test_an_artist_without_genres_goes_by_the_albums_without_reading_everybody(db, monkeypatch):
    _artist(db, 1, 'Kraan', songs=['a'], album_genres='["krautrock"]')
    _artist(db, 2, 'Abba', songs=['b'], album_genres='["pop"]')
    read = []
    real = Library.by_artists
    monkeypatch.setattr(Library, 'by_artists', lambda self, ids: read.extend(ids := list(ids)) or real(self, ids))
    assert _who(_mix(db, genres=['krautrock'], mix=LIBRARY)['tracks']) == ['Kraan']
    assert read == [1]


def test_whose_albums_say_the_genre_isnt_kept_for_the_next_profile(db, monkeypatch):
    """somebody with a library of their own got the answer made for another's"""
    from core.library2 import sql_util
    _artist(db, 1, 'Kraan', songs=['a'], album_genres='["krautrock"]')
    _artist(db, 2, 'Abba', songs=['b'], album_genres='["pop"]')
    whose = ['t.album_id = 10']
    monkeypatch.setattr(sql_util, 'owned_sql', lambda *a, **k: whose[0])
    assert set(Library(db, 1).album_genres()) == {1}
    whose[0] = 't.album_id = 20'
    assert set(Library(db, 2).album_genres()) == {2}


# ── opening the page ──

def test_the_list_never_waits_for_every_mix_that_is_due(db, monkeypatch):
    """each one held the page up on its own"""
    _artist(db, 1, 'Muse', '["rock"]', ['a'])
    ids = [R.save_recipe(db, 1, Recipe.from_dict({'name': f'M{i}', 'genres': ['rock'], 'mix': LIBRARY}))
           for i in range(4)]
    rows = R.list_recipes(db, 1)
    assert all(R.current(db, 1, rows).values())
    for rid in ids:
        old = R.stored(db, 1, rid)
        R._store(db, 1, rid, dict(old, name='before', generated_at=(R._now() - timedelta(days=30)).isoformat()))
    go = threading.Event()
    real = R.generate
    monkeypatch.setattr(R, 'generate', lambda *a, **k: go.wait(20) and real(*a, **k))
    monkeypatch.setattr(R, 'BUILD_WAIT', 0.2)
    try:
        t = time.monotonic()
        got = R.current(db, 1, rows)
        assert time.monotonic() - t < 3
        assert all(R.is_building(1, rid) and got[rid]['name'] == 'before' for rid in ids), "what it had until then"
    finally:
        go.set()
    until = time.monotonic() + 20
    while any(R.is_building(1, rid) for rid in ids) and time.monotonic() < until:
        time.sleep(0.02)
    assert [R.current(db, 1, rows)[rid]['name'] for rid in ids] == ['M0', 'M1', 'M2', 'M3']
