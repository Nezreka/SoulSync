"""Renewable mixes (plan phase 7): recipes, their rules, keep-this-one."""

from __future__ import annotations

import json
import random
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from core.personalized import recipe_library
from core.personalized import recipes as R
from core.personalized.recipe_library import Library, Pool
from core.personalized.recipes import Recipe, build_mix, quotas, replace_failing
from database.music_database import MusicDatabase


@pytest.fixture(autouse=True)
def _all_the_time_it_needs(monkeypatch):
    """a save answers without its songs when the build takes longer than this.
    on a busy machine every test that looks at them did"""
    monkeypatch.setattr(R, 'BUILD_WAIT', 60.0)


def T(artist, title='x', **kw):
    return {'name': title, 'artists': [{'name': artist}], **kw}


def _names(tracks):
    return [t['artists'][0]['name'] for t in tracks]


# ---------------------------------------------------------------------------
# the recipe
# ---------------------------------------------------------------------------

def test_a_recipe_is_cleaned_and_clamped():
    r = Recipe.from_dict({'name': ' Late Metal ', 'seeds': ['Tool', 'tool', '', 'Soen'],
                          'year_from': 2020, 'year_to': 1990, 'length': 500,
                          'mix': {'library': 2, 'discovery': 1, 'trending': 1}, 'schedule': 'hourly'})
    assert r.name == 'Late Metal' and r.seeds == ['Tool', 'Soen']
    assert (r.year_from, r.year_to) == (1990, 2020)
    assert r.length == R.MAX_LENGTH
    assert r.mix == {'library': 0.5, 'discovery': 0.25, 'trending': 0.25}
    assert r.schedule == 'weekly'


def test_nonsense_is_not_a_recipe():
    with pytest.raises(ValueError):
        Recipe.from_dict({'name': '', 'seeds': ['Tool']})
    with pytest.raises(ValueError):
        Recipe.from_dict({'name': 'Empty'})


def test_tags_and_related_artists_are_cleaned_deduped_and_capped():
    r = Recipe.from_dict({'name': 'x', 'tags': [' Prog ', 'prog', '', 't'],
                          'related_artists': ['Soen', 'soen', '']})
    assert r.tags == ['Prog', 't'] and r.related_artists == ['Soen']
    capped = Recipe.from_dict({'name': 'x', 'seeds': ['a'],
                               'tags': [f't{i}' for i in range(25)]})
    assert capped.tags == [f't{i}' for i in range(10)]


def test_tags_or_related_artists_alone_make_a_recipe():
    assert Recipe.from_dict({'name': 'x', 'tags': ['metal']}).tags == ['metal']
    assert Recipe.from_dict({'name': 'x', 'related_artists': ['Soen']}).related_artists == ['Soen']


def test_tags_and_related_artists_survive_a_round_trip():
    r = Recipe.from_dict({'name': 'x', 'tags': ['metal'], 'related_artists': ['Soen']})
    again = Recipe.from_dict(r.to_dict())
    assert (again.tags, again.related_artists) == (['metal'], ['Soen'])


def test_quotas_sum_to_the_length():
    for length in (10, 13, 37, 100):
        r = Recipe(name='x', seeds=['a'], length=length,
                   mix={'library': 0.6, 'discovery': 0.3, 'trending': 0.1})
        q = quotas(r)
        assert sum(q.values()) == length
    assert quotas(Recipe(name='x', seeds=['a'], length=10,
                         mix={'library': 1.0, 'discovery': 0.0, 'trending': 0.0})) == {
        'library': 10, 'discovery': 0, 'trending': 0}


# ---------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------

def test_one_song_per_artist_across_every_source():
    r = Recipe(name='x', seeds=['a'], length=10, mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    pools = {'library': [T('A', '1'), T('A', '2'), T('B')] + [T(f'L{i}') for i in range(10)],
             'discovery': [T('a', '3'), T('B', '4')] + [T(f'D{i}') for i in range(10)]}
    mix, reserve = build_mix(pools, r)
    names = [n.casefold() for n in _names(mix + reserve)]
    assert len(names) == len(set(names))
    assert len(mix) == 10


def test_a_short_source_hands_its_share_to_the_others():
    r = Recipe(name='x', seeds=['a'], length=10, mix={'library': 0.2, 'discovery': 0.8, 'trending': 0})
    pools = {'library': [T(f'L{i}') for i in range(20)], 'discovery': [T('D0'), T('D1')]}
    mix, _ = build_mix(pools, r)
    assert len(mix) == 10
    assert sum(1 for t in mix if t['mix_source'] == 'discovery') == 2
    assert sum(1 for t in mix if t['mix_source'] == 'library') == 8


def test_the_mix_is_as_long_as_the_pools_allow_and_no_longer():
    r = Recipe(name='x', seeds=['a'], length=20)
    mix, reserve = build_mix({'library': [T('A'), T('B')]}, r)
    assert len(mix) == 2 and reserve == []


def test_a_reserve_is_kept_by_new_artists():
    r = Recipe(name='x', seeds=['a'], length=10, mix={'library': 1, 'discovery': 0, 'trending': 0})
    mix, reserve = build_mix({'library': [T(f'L{i}') for i in range(30)]}, r)
    assert len(reserve) == r.reserve_size == 3
    assert not set(_names(reserve)) & set(_names(mix))


def test_sources_are_woven_not_played_in_blocks():
    r = Recipe(name='x', seeds=['a'], length=10, mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    mix, _ = build_mix({'library': [T(f'L{i}') for i in range(10)],
                        'discovery': [T(f'D{i}') for i in range(10)]}, r)
    sources = [t['mix_source'] for t in mix]
    assert max(len(run) for run in ''.join(s[0] for s in sources).replace('ld', 'l d').replace(
        'dl', 'd l').split()) <= 2


def test_skipped_artists_never_appear():
    r = Recipe(name='x', seeds=['a'], length=5)
    mix, reserve = build_mix({'library': [T('Nickelback'), T('A'), T('B')]}, r,
                             skip_artist=lambda a: a == 'nickelback')
    assert 'Nickelback' not in _names(mix + reserve)


def test_a_failing_track_is_swapped_in_place_for_a_reserve_track():
    mix = [T('A', id='1'), T('B', id='2'), T('C', id='3')]
    reserve = [T('B', id='9'), T('D', id='4'), T('E', id='5')]
    out, left, n = replace_failing(mix, reserve, lambda t: t.get('id') == '2')
    # B's reserve track would repeat nobody (B is the one leaving), so it fits
    assert n == 1 and _names(out) == ['A', 'B', 'C'] and out[1]['id'] == '9'
    out, left, n = replace_failing(mix, [T('A', id='7'), T('D', id='4')], lambda t: t.get('id') == '3')
    assert _names(out) == ['A', 'B', 'D'], 'a reserve track by an artist already in the mix was used'
    assert [t['id'] for t in left] == ['7']


# ---------------------------------------------------------------------------
# against a real database
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _fresh_library_rows():
    # the artists are read once for two minutes; every test starts clean
    recipe_library._kept.clear()
    yield
    recipe_library._kept.clear()


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / 'm.db'))
    conn = d._get_connection()
    cur = conn.cursor()
    lib = [(1, 'Tool', 'sp-tool', '["progressive metal"]', 2019),
           (2, 'Deftones', 'sp-def', '["alternative metal"]', 2020),
           (3, 'Adele', 'sp-ad', '["pop"]', 2015)]
    for aid, name, sp, genres, year in lib:
        # Library v2 catalogue: a track is owned when it has a file row
        cur.execute("INSERT INTO lib2_artists (id, name, name_key, spotify_id, genres) VALUES (?,?,?,?,?)",
                    (aid, name, name.lower(), sp, genres))
        cur.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, origin) "
                    "VALUES (?,?,?,?,'library')", (aid * 10, f'{name} LP', aid, year))
        for t in range(3):
            track_id = cur.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?,?)",
                                   (f'{name} {t}', aid * 10)).lastrowid
            cur.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?,?,1)",
                        (track_id, f'/m/{aid}-{t}.flac'))
    cur.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, "
                "similarity_rank, profile_id) VALUES ('sp-tool', 'Soen', 1, 1)")
    for i, (artist, pop, genres, rel) in enumerate([
            ('Soen', 40, '["progressive metal"]', '2021-01-01'),
            ('Karnivool', 90, '["progressive metal"]', '2013-05-01'),
            ('Taylor Swift', 99, '["pop"]', '2022-01-01')]):
        cur.execute(
            "INSERT INTO discovery_pool (spotify_track_id, track_name, artist_name, album_name, "
            "popularity, release_date, artist_genres, profile_id, source, track_data_json) "
            "VALUES (?,?,?,?,?,?,?,1,'spotify',?)",
            # Soen's blob is empty: the track is rebuilt from the columns
            (f'dp{i}', f'{artist} song', artist, 'Al', pop, rel, genres,
             '{}' if artist == 'Soen' else json.dumps(
                 {'id': f'dp{i}', 'name': f'{artist} song', 'artists': [{'name': artist}]})))
    conn.commit()
    conn.close()
    return d


def _make(db, **kw):
    recipe = Recipe.from_dict({'name': 'Prog', 'length': 10, **kw})
    return R.save_recipe(db, 1, recipe)


def test_a_seeded_recipe_draws_on_the_library_and_the_seeds_circle(db):
    rid = _make(db, seeds=['Tool'], mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    payload = R.get_or_build(db, 1, rid)
    by_source = {}
    for t in payload['tracks']:
        by_source.setdefault(t['mix_source'], []).append(t['artists'][0]['name'])
    assert by_source == {'library': ['Tool'], 'discovery': ['Soen']}   # the seed, and its circle
    assert payload['explanation']['kind'] == 'listened'
    assert payload['explanation']['seeds'][0]['name'] == 'Tool'


def test_seeds_and_genres_together_widen_it(db):
    rid = _make(db, seeds=['Tool'], genres=['progressive metal'],
                mix={'library': 0.5, 'discovery': 0.3, 'trending': 0.2})
    names = set(_names(R.get_or_build(db, 1, rid)['tracks']))
    assert names == {'Tool', 'Soen', 'Karnivool'}
    assert 'Taylor Swift' not in names and 'Adele' not in names


def test_trending_is_the_pools_most_popular_in_the_genre(db):
    rid = _make(db, genres=['pop'], mix={'library': 0, 'discovery': 0, 'trending': 1})
    payload = R.get_or_build(db, 1, rid)
    assert _names(payload['tracks']) == ['Taylor Swift']
    assert payload['explanation']['kind'] == 'genre'


def test_years_narrow_every_source(db):
    rid = _make(db, genres=['metal'], year_from=2020, year_to=2022,
                mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    names = _names(R.get_or_build(db, 1, rid)['tracks'])
    assert 'Deftones' in names and 'Soen' in names
    assert 'Tool' not in names and 'Karnivool' not in names


def test_years_narrow_the_library_pool(db):
    r = Recipe.from_dict({'name': 'x', 'genres': ['metal'], 'year_from': 2020, 'year_to': 2022})
    pool = R.library_pool(db, r, 1, [], random.Random(0))
    assert set(_names(pool)) == {'Deftones'}    # only Deftones' LP sits in 2020


def test_only_your_own_plays_pick_the_library_track(db):
    # someone else's heavy rotation must not decide which of an artist's
    # tracks your mix plays
    def play(title, pile, times):
        with db._get_connection() as conn:
            tid = conn.execute("SELECT id FROM lib2_tracks WHERE title = ?", (title,)).fetchone()[0]
            for n in range(times):
                conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, "
                             "lib2_track_id, profile_id) VALUES (?, ?, 'Deftones', ?, ?, ?)",
                             (f'k{title}{pile}{n}', title, f'2026-01-0{n + 1} 00:00:00', tid, pile))
            conn.commit()
    play('Deftones 1', 1, 2)
    play('Deftones 2', 2, 6)
    r = Recipe.from_dict({'name': 'x', 'genres': ['metal'], 'year_from': 2020, 'year_to': 2022})
    pool = R.library_pool(db, r, 1, [], random.Random(0))
    assert [t['name'] for t in pool] == ['Deftones 1']


def test_tags_narrow_every_source(db):
    rid = _make(db, tags=['progressive metal'],
                mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    names = set(_names(R.get_or_build(db, 1, rid)['tracks']))
    assert names == {'Tool', 'Soen', 'Karnivool'}   # the only artists tagged that way


def test_related_artists_feed_the_circle(db):
    rid = _make(db, related_artists=['Deftones'],
                mix={'library': 1.0, 'discovery': 0, 'trending': 0})
    names = _names(R.get_or_build(db, 1, rid)['tracks'])
    assert set(names) == {'Deftones'}    # related artists behave like seeds


def test_related_artist_ids_resolve_to_names(db):
    rid = _make(db, related_artists=['sp-def'],    # Deftones' local spotify id
                mix={'library': 1.0, 'discovery': 0, 'trending': 0})
    names = _names(R.get_or_build(db, 1, rid)['tracks'])
    assert set(names) == {'Deftones'}
    unknown = _make(db, related_artists=['sp-nobody'],
                    mix={'library': 1.0, 'discovery': 0, 'trending': 0})
    assert R.get_or_build(db, 1, unknown)['tracks'] == []   # unknown ids stay names


def test_narrow_years_broaden_until_the_mix_fills(db):
    rid = _make(db, seeds=['Tool'], year_from=2020, year_to=2020, length=10,
                mix={'library': 1.0, 'discovery': 0, 'trending': 0})
    payload = R.get_or_build(db, 1, rid)
    assert _names(payload['tracks']) == ['Tool']   # 2019 sits outside 2020 until widened
    assert payload['broadened'] == ['year_range']


def test_broadening_serves_the_fullest_variant(db):
    rid = _make(db, seeds=['Tool'], genres=['pop'], year_from=2020, year_to=2020, length=10,
                mix={'library': 1.0, 'discovery': 0, 'trending': 0})
    payload = R.get_or_build(db, 1, rid)
    # widening the years finds Tool+Adele (2); dropping genres afterwards would
    # shrink back to Tool alone (1) — the fuller variant wins
    assert len(payload['tracks']) == 2
    assert set(_names(payload['tracks'])) == {'Tool', 'Adele'}
    assert payload['broadened'] == ['year_range']


def test_recipe_explanations_carry_the_actual_source_mix(db):
    rid = _make(db, seeds=['Tool'], mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    payload = R.get_or_build(db, 1, rid)
    mix = payload['explanation']['source_mix']
    assert mix == {'library': 0.5, 'discovery': 0.5, 'trending': 0.0}


def test_a_recipe_saved_before_tags_existed_is_not_treated_as_edited(db):
    rid = _make(db, seeds=['Tool'])
    row = R.get_recipe(db, 1, rid)
    legacy = {k: v for k, v in row['recipe'].items() if k not in ('tags', 'related_artists')}
    payload = R.get_or_build(db, 1, rid)
    assert not R.is_stale(dict(payload, recipe=legacy), row, R._fingerprints(db, 1))


def test_blocked_artists_are_never_in_a_mix(db):
    db.add_blocklist_entry(1, 'artist', 'Soen')
    rid = _make(db, seeds=['Tool'], mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    assert 'Soen' not in _names(R.get_or_build(db, 1, rid)['tracks'])


def test_it_renews_on_schedule_and_when_the_recipe_changes(db):
    rid = _make(db, genres=['metal'], schedule='daily')
    first = R.get_or_build(db, 1, rid)
    assert R.get_or_build(db, 1, rid)['generated_at'] == first['generated_at']
    row = R.get_recipe(db, 1, rid)
    fp = R._fingerprints(db, 1)
    assert not R.is_stale(first, row, fp)
    later = datetime.fromisoformat(first['generated_at']) + timedelta(days=1)
    assert R.is_stale(first, row, fp, now=later)
    manual = dict(row, recipe=dict(row['recipe'], schedule='manual'))
    assert not R.is_stale(dict(first, recipe=manual['recipe']), manual, fp,
                          now=later + timedelta(days=90))
    R.save_recipe(db, 1, Recipe.from_dict(dict(row['recipe'], length=12)), rid)
    assert R.get_or_build(db, 1, rid)['recipe']['length'] == 12


def test_a_daily_mix_renews_when_the_day_turns_not_on_age(db):
    """built at 11pm it used to stay yesterday's mix until 7pm the next day"""
    rid = _make(db, genres=['metal'], schedule='daily')
    first = R.get_or_build(db, 1, rid)
    row = R.get_recipe(db, 1, rid)
    fp = R._fingerprints(db, 1)
    late = datetime(2026, 10, 27, 23, 0).astimezone()
    built_late = dict(first, generated_at=late.isoformat())
    assert R.is_stale(built_late, row, fp, now=late + timedelta(hours=2))
    early = datetime(2026, 10, 27, 1, 0).astimezone()
    built_early = dict(first, generated_at=early.isoformat())
    assert not R.is_stale(built_early, row, fp, now=early + timedelta(hours=21))


def test_a_track_the_wishlist_gave_up_on_is_replaced(db):
    rid = _make(db, genres=['metal'], length=10, mix={'library': 0, 'discovery': 1, 'trending': 0})
    first = R.get_or_build(db, 1, rid)
    # force a known reserve so the swap is visible
    payload = dict(first, reserve=[T('Mastodon', 'Oblivion', id='zz')])
    db.save_curated_playlist(R._key(rid), payload, 1)
    victim = first['tracks'][0]
    conn = db._get_connection()
    conn.execute("INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, retry_count) "
                 "VALUES (?, '{}', 3)", (victim['id'],))
    conn.commit()
    conn.close()
    after = R.get_or_build(db, 1, rid)
    assert after['tracks'][0]['name'] == 'Oblivion'
    assert after['replaced'] == 1 and after['reserve'] == []


def test_keep_this_one_makes_a_normal_playlist(db):
    rid = _make(db, genres=['metal'])
    pid = R.keep(db, 1, rid)
    assert pid
    conn = db._get_connection()
    row = conn.execute("SELECT name, source, profile_id FROM mirrored_playlists WHERE id = ?",
                       (pid,)).fetchone()
    count = conn.execute("SELECT COUNT(*) FROM mirrored_playlist_tracks WHERE playlist_id = ?",
                         (pid,)).fetchone()[0]
    conn.close()
    assert row['source'] == 'soulsync_mix' and row['profile_id'] == 1
    assert row['name'].startswith('Prog (')
    assert count == len(R.get_or_build(db, 1, rid)['tracks'])


def test_recipes_are_per_profile(db):
    other = db.create_profile(name='sam')
    rid = _make(db, genres=['metal'])
    assert R.get_recipe(db, other, rid) is None
    assert R.get_or_build(db, other, rid) is None
    assert not R.delete_recipe(db, other, rid)
    assert R.delete_recipe(db, 1, rid)
    assert R.list_recipes(db, 1) == []


def test_a_source_set_to_nothing_gives_nothing_even_when_short():
    r = Recipe(name='x', seeds=['a'], length=10, mix={'library': 1.0, 'discovery': 0.0, 'trending': 0.0})
    mix, reserve = build_mix({'library': [T('A')], 'trending': [T(f'P{i}') for i in range(20)]}, r)
    assert _names(mix) == ['A'] and reserve == []


def test_seeds_only_trending_stays_in_the_seeds_circle(db):
    rid = _make(db, seeds=['Tool'], mix={'library': 0, 'discovery': 0, 'trending': 1})
    assert _names(R.get_or_build(db, 1, rid)['tracks']) == ['Soen']


# ---------------------------------------------------------------------------
# the routes
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(db, monkeypatch):
    import web_server
    import api.discover_routes as routes

    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: db)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: db)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_the_recipe_routes(client, db):
    assert client.post('/api/discover/recipes', json={'name': ''}).status_code == 400
    made = client.post('/api/discover/recipes', json={
        'name': 'Prog', 'seeds': ['Tool'], 'length': 10,
        'mix': {'library': 0.5, 'discovery': 0.5, 'trending': 0}}).get_json()['mix']
    assert made['key'] == f"recipe_{made['recipe_id']}"
    assert set(_names(made['tracks'])) == {'Tool', 'Soen'}
    rid = made['recipe_id']

    listed = client.get('/api/discover/recipes').get_json()['mixes']
    assert [m['name'] for m in listed] == ['Prog']

    upd = client.put(f'/api/discover/recipes/{rid}', json={
        'name': 'Prog II', 'seeds': ['Tool'], 'length': 10,
        'mix': {'library': 1, 'discovery': 0, 'trending': 0}}).get_json()['mix']
    assert upd['name'] == 'Prog II' and _names(upd['tracks']) == ['Tool']
    assert client.put('/api/discover/recipes/999', json={'name': 'x', 'seeds': ['a']}).status_code == 404

    assert client.post(f'/api/discover/recipes/{rid}/refresh').get_json()['success']
    kept = client.post(f'/api/discover/recipes/{rid}/keep', json={'name': 'Keeper'}).get_json()
    assert kept['success'] and kept['playlist_id']

    assert client.delete(f'/api/discover/recipes/{rid}').get_json()['success']
    assert client.delete(f'/api/discover/recipes/{rid}').status_code == 404
    assert client.get('/api/discover/recipes').get_json()['mixes'] == []


@pytest.fixture()
def slow_build(monkeypatch):
    """a build that waits for you, on a big library"""
    go = threading.Event()
    real = R.generate

    def generate(*a, **k):
        assert go.wait(20)
        return real(*a, **k)

    monkeypatch.setattr(R, 'generate', generate)
    monkeypatch.setattr(R, 'BUILD_WAIT', 0.05)
    yield go
    go.set()


def _wait_built(rid):
    deadline = time.time() + 20
    while R.is_building(1, rid) and time.time() < deadline:
        time.sleep(0.01)
    assert not R.is_building(1, rid)


def test_a_slow_build_never_holds_up_the_save(client, db, slow_build):
    """the browser gave up after 10 seconds, the save looked failed, and trying
    again made a second copy"""
    body = {'name': 'Prog', 'seeds': ['Tool'], 'length': 10,
            'mix': {'library': 0.5, 'discovery': 0.5, 'trending': 0}}
    made = client.post('/api/discover/recipes', json=body).get_json()
    assert made['success'] and made['mix']['building'] and made['mix']['tracks'] == []
    rid = made['mix']['recipe_id']

    # the list says so too, and doesn't start a second build to answer
    [listed] = client.get('/api/discover/recipes').get_json()['mixes']
    assert (listed['name'], listed['building'], listed['tracks']) == ('Prog', True, [])

    slow_build.set()
    _wait_built(rid)
    [listed] = client.get('/api/discover/recipes').get_json()['mixes']
    assert not listed['building'] and set(_names(listed['tracks'])) == {'Tool', 'Soen'}


def test_an_edited_mix_keeps_its_songs_while_it_rebuilds(client, db, slow_build):
    slow_build.set()
    body = {'name': 'Prog', 'seeds': ['Tool'], 'length': 10,
            'mix': {'library': 0.5, 'discovery': 0.5, 'trending': 0}}
    rid = client.post('/api/discover/recipes', json=body).get_json()['mix']['recipe_id']
    _wait_built(rid)
    slow_build.clear()
    upd = client.put(f'/api/discover/recipes/{rid}', json={
        **body, 'mix': {'library': 1, 'discovery': 0, 'trending': 0}}).get_json()
    assert upd['success'] and upd['mix']['building']
    [listed] = client.get('/api/discover/recipes').get_json()['mixes']
    assert listed['building'] and set(_names(listed['tracks'])) == {'Tool', 'Soen'}
    slow_build.set()
    _wait_built(rid)
    [listed] = client.get('/api/discover/recipes').get_json()['mixes']
    assert not listed['building'] and _names(listed['tracks']) == ['Tool']


def test_a_recipe_that_fails_to_build_is_still_saved(client, db, monkeypatch):
    """it is in the list already, so the save has to say yes"""
    real = R.generate
    monkeypatch.setattr(R, 'generate', lambda *a, **k: 1 / 0)
    made = client.post('/api/discover/recipes', json={'name': 'Prog', 'seeds': ['Tool']}).get_json()
    assert made['success'] and not made['mix']['building']
    monkeypatch.setattr(R, 'generate', real)
    [listed] = client.get('/api/discover/recipes').get_json()['mixes']
    assert _names(listed['tracks'])


def test_a_new_block_takes_its_tracks_out_of_a_listed_mix(client, db):
    client.post('/api/discover/recipes', json={
        'name': 'Prog', 'seeds': ['Tool'], 'length': 10,
        'mix': {'library': 0.5, 'discovery': 0.5, 'trending': 0}})
    db.add_blocklist_entry(1, 'artist', 'Soen')
    mix = client.get('/api/discover/recipes').get_json()['mixes'][0]
    assert _names(mix['tracks']) == ['Tool']


# ── the upgrades: exclude, deep cuts, new sources, starters, day and hour ──

def test_excluded_genres_never_appear_and_take_their_sub_genres(db):
    rid = _make(db, genres=['metal'], exclude_tags=['progressive metal'],
                mix={'library': 0.5, 'discovery': 0.5, 'trending': 0})
    names = set(_names(R.get_or_build(db, 1, rid)['tracks']))
    assert names == {'Deftones'}, "Tool, Soen and Karnivool are progressive metal"
    rid = _make(db, genres=['metal', 'pop'], exclude_tags=['metal'],
                mix={'library': 1, 'discovery': 0, 'trending': 0})
    assert set(_names(R.get_or_build(db, 1, rid)['tracks'])) == {'Adele'}, "metal takes alternative metal"


def test_an_exclusion_is_never_relaxed_to_fill_a_mix(db):
    rid = _make(db, genres=['metal'], exclude_tags=['metal'], year_from=2050, year_to=2060,
                mix={'library': 1, 'discovery': 0, 'trending': 0})
    payload = R.get_or_build(db, 1, rid)
    assert not any(n in ('Tool', 'Deftones') for n in _names(payload['tracks']))


def test_deep_cuts_skip_the_song_you_always_play(db):
    with db._get_connection() as conn:
        tids = {t: conn.execute("SELECT id FROM lib2_tracks WHERE title = ?", (t,)).fetchone()[0]
                for t in ('Tool 0', 'Tool 1', 'Tool 2')}
        for title, times in (('Tool 0', 9), ('Tool 1', 4), ('Tool 2', 1)):
            for n in range(times):
                conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, "
                             "profile_id) VALUES (?, ?, 'Tool', ?, ?, 1)",
                             (f'{title}{n}', title, f'2026-01-0{n % 9 + 1} 00:00:00', tids[title]))
        conn.commit()
    plain = Recipe.from_dict({'name': 'x', 'seeds': ['Tool']})
    deep = Recipe.from_dict({'name': 'x', 'seeds': ['Tool'], 'deep_cuts': True})
    assert [t['name'] for t in R.library_pool(db, plain, 1, ['tool'], random.Random(0))] == ['Tool 0']
    assert [t['name'] for t in R.library_pool(db, deep, 1, ['tool'], random.Random(0))] == ['Tool 2']


def test_deep_cuts_prefer_the_less_popular_from_discovery(db):
    pool = Pool(db, 1)
    deep = Recipe.from_dict({'name': 'x', 'genres': ['progressive metal'], 'deep_cuts': True})
    plain = Recipe.from_dict({'name': 'x', 'genres': ['progressive metal']})
    got = [t['artists'][0]['name'] for t in R.discovery_pool(db, deep, [], set(), pool, random.Random(0))]
    assert got == ['Soen', 'Karnivool']   # popularity 40 before 90
    assert len(R.discovery_pool(db, plain, [], set(), pool, random.Random(0))) == 2


def test_new_releases_are_the_last_sixty_days_newest_first(db):
    pool = Pool(db, 1)
    r = Recipe.from_dict({'name': 'x', 'genres': ['progressive metal', 'pop'], 'mix': {'new_releases': 1}})
    got = R.new_releases_pool(r, set(), pool, [], today='2022-02-15')
    assert [t['artists'][0]['name'] for t in got] == ['Taylor Swift']   # 2022-01-01 only
    assert R.new_releases_pool(r, set(), pool, [], today='2030-01-01') == []


def test_recent_listening_brings_artists_you_play_but_not_the_songs(db):
    now = R._now().strftime('%Y-%m-%d %H:%M:%S')
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM lib2_tracks WHERE title = 'Adele 0'").fetchone()[0]
        conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, profile_id) "
                     "VALUES ('a0', 'Adele 0', 'Adele', ?, ?, 1)", (now, tid))
        conn.commit()
    r = Recipe.from_dict({'name': 'Recent', 'mix': {'recent': 1}})
    got = R.recent_pool(db, r, 1, [], random.Random(0))
    assert [t['artists'][0]['name'] for t in got] == ['Adele']
    assert got[0]['name'] != 'Adele 0', "not the song you just played"


def test_charts_feed_a_recipe_that_fits(db, monkeypatch):
    from core.discovery import charts as C
    monkeypatch.setattr(C, 'refresh_if_stale', lambda *a, **k: False)
    with db._get_connection() as conn:
        C.store(conn, 'us', 'songs', 'deezer', [
            {'rank': 1, 'title': 'Hit', 'artist': 'Taylor Swift', 'album': 'A', 'image': None, 'deezer_id': '1'},
            {'rank': 2, 'title': 'Riff', 'artist': 'Karnivool', 'album': 'B', 'image': None, 'deezer_id': '2'}],
            None, day='2026-12-01')
        conn.commit()
    anything = Recipe.from_dict({'name': 'Top', 'mix': {'charts': 1}})
    assert [t['name'] for t in R.charts_pool(db, anything, 1, [])] == ['Hit', 'Riff']
    prog = Recipe.from_dict({'name': 'x', 'genres': ['progressive metal'], 'mix': {'charts': 1}})
    assert [t['name'] for t in R.charts_pool(db, prog, 1, [])] == ['Riff']


def test_recent_or_charts_alone_make_a_recipe_but_nothing_doesnt():
    assert Recipe.from_dict({'name': 'x', 'mix': {'charts': 1}}).mix['charts'] == 1.0
    assert Recipe.from_dict({'name': 'x', 'mix': {'recent': 1}}).mix['recent'] == 1.0
    with pytest.raises(ValueError):
        Recipe.from_dict({'name': 'x', 'mix': {'library': 1}})


def test_weekday_and_hour_are_kept_only_where_they_mean_something():
    r = Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'schedule': 'weekly', 'weekday': 4, 'hour': 9})
    assert (r.weekdays, r.hour) == ([4], 9)
    r = Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'schedule': 'daily', 'weekday': 4, 'hour': 7})
    assert (r.weekdays, r.hour) == ([], 7)
    r = Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'schedule': 'manual', 'hour': 7})
    assert r.hour is None
    assert Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'weekday': 9, 'hour': 30}).weekdays == []


def test_a_recipe_can_renew_on_several_days():
    r = Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'weekdays': [4, 0, 4, 9, 'x'], 'hour': 9})
    assert r.weekdays == [0, 4]
    assert r.to_dict()['weekday'] == 0, "an app that knows one day still gets one"
    # an app that knows only one day sends one back
    assert Recipe.from_dict({'name': 'x', 'seeds': ['A'], 'weekday': 3}).weekdays == [3]
    wed = datetime(2026, 12, 2, 12, 0).astimezone()
    due = R.last_due(wed, 'weekly', [0, 4], 9)
    assert (due.weekday(), due.day, due.hour) == (0, 30, 9), "monday is nearer than last friday"
    early = datetime(2026, 11, 30, 8, 0).astimezone()          # monday, before nine
    due = R.last_due(early, 'weekly', [0, 4], 9)
    assert (due.weekday(), due.day) == (4, 27), "today's hasn't come yet"


def test_a_daily_hour_renews_once_that_hour_passes():
    local = datetime(2026, 12, 2, 10, 0).astimezone()
    due = R.last_due(local, 'daily', None, 7)
    assert (due.hour, due.day) == (7, 2)
    due = R.last_due(datetime(2026, 12, 2, 5, 0).astimezone(), 'daily', None, 7)
    assert (due.hour, due.day) == (7, 1)


def test_a_weekday_renews_on_that_day():
    wed = datetime(2026, 12, 2, 12, 0).astimezone()   # a wednesday
    due = R.last_due(wed, 'weekly', [4], 9)               # friday 9:00
    assert due.weekday() == 4 and due < wed and (wed - due).days == 5
    assert R.last_due(wed, 'weekly', [], 9) is None


def test_a_set_day_drives_staleness(db):
    rid = _make(db, seeds=['Tool'], schedule='weekly', weekday=0, hour=6)
    row = R.get_recipe(db, 1, rid)
    fp = R._fingerprints(db, 1)
    monday_7 = datetime(2026, 11, 30, 7, 0).astimezone()
    built_sunday = {'v': R.PAYLOAD_VERSION, 'blocked': fp[0], 'taste': fp[1], 'recipe': row['recipe'],
                    'generated_at': datetime(2026, 11, 29, 20, 0).astimezone().isoformat()}
    assert R.is_stale(built_sunday, row, fp, now=monday_7)
    built_monday = dict(built_sunday, generated_at=datetime(2026, 11, 30, 6, 30).astimezone().isoformat())
    assert not R.is_stale(built_monday, row, fp, now=monday_7)


def test_a_recipe_saved_before_the_upgrades_is_not_treated_as_edited(db):
    rid = _make(db, seeds=['Tool'])
    payload = R.get_or_build(db, 1, rid)
    old_shape = {k: v for k, v in payload['recipe'].items()
                 if k not in ('exclude_tags', 'deep_cuts', 'weekday', 'weekdays', 'hour', 'sounds_like',
                              'bpm_from', 'bpm_to')}
    old_shape['mix'] = {k: v for k, v in old_shape['mix'].items() if k in ('library', 'discovery', 'trending')}
    payload = dict(payload, recipe=old_shape)
    assert not R.is_stale(payload, R.get_recipe(db, 1, rid), R._fingerprints(db, 1))


def test_starters_come_from_your_listening_and_each_is_a_recipe(db):
    plain = R.starters(db, 1)
    assert [s['key'] for s in plain] == ['top-charts'], "nothing listened yet: only the chart starter"
    now = R._now().strftime('%Y-%m-%d %H:%M:%S')
    with db._get_connection() as conn:
        for n, artist in enumerate(['Tool', 'Tool', 'Deftones']):
            conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, profile_id) "
                         "VALUES (?, 'x', ?, ?, 1)", (f's{n}', artist, now))
        conn.commit()
    got = R.starters(db, 1)
    keys = [s['key'] for s in got]
    assert {'discover-weekly', 'release-radar', 'deep-cuts', 'recent-favourites', 'library-blend', 'top-charts'} <= set(keys)
    weekly = next(s for s in got if s['key'] == 'discover-weekly')['recipe']
    assert weekly['seeds'][0] == 'Tool' and weekly['weekday'] == 0
    for s in got:
        R.Recipe.from_dict(s['recipe'])


def test_the_automation_renews_every_recipe_of_its_profile(db, monkeypatch):
    from core.automation.handlers import refresh_recipes as H
    from core.automation.handlers.refresh_recipes import auto_refresh_mix_recipes
    monkeypatch.setattr(H, 'get_background_profile', lambda: 1)
    a = _make(db, seeds=['Tool'])
    b = _make(db, genres=['pop'])
    calls = []
    monkeypatch.setattr(R, 'get_or_build', lambda d, pid, rid, force=False: calls.append((pid, rid, force)) or {'ok': 1})

    class Deps:
        def get_database(self):
            return db
    out = auto_refresh_mix_recipes({'profile_id': 1}, Deps())
    assert out == {'status': 'completed', 'renewed': 2, 'failed': 0, 'profile_id': 1}
    assert calls == [(1, a, True), (1, b, True)]
    calls.clear()
    auto_refresh_mix_recipes({'profile_id': 1, 'recipe_id': b}, Deps())
    assert calls == [(1, b, True)]


def test_a_blocked_artist_never_seeds_a_starter(client, db):
    now = R._now().strftime('%Y-%m-%d %H:%M:%S')
    with db._get_connection() as conn:
        for n, artist in enumerate(['Tool', 'Tool', 'Deftones']):
            conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, profile_id) "
                         "VALUES (?, 'x', ?, ?, 1)", (f'b{n}', artist, now))
        conn.commit()
    db.add_blocklist_entry(1, 'artist', 'Tool')
    starters = client.get('/api/discover/recipes/starters').get_json()['starters']
    seeds = {s for st in starters for s in st['recipe'].get('seeds', [])}
    assert 'Deftones' in seeds and 'Tool' not in seeds


def test_a_blocked_genre_never_makes_the_mix_and_the_reserve_fills_in(db):
    from core.discovery import genre_blocks
    genre_blocks.add_block(db, 1, 'pop')
    rid = _make(db, genres=['pop', 'progressive metal'], mix={'library': 0, 'discovery': 0, 'trending': 1})
    names = _names(R.get_or_build(db, 1, rid)['tracks'])
    assert 'Taylor Swift' not in names
    assert names, "the mix still fills from what isn't blocked"


def test_release_radar_has_your_own_artists_new_music(db):
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET release_date = '2026-11-20' WHERE id = 10")   # Tool LP
        conn.execute("INSERT INTO discovery_pool (spotify_track_id, track_name, artist_name, album_name, popularity, "
                     "release_date, artist_genres, profile_id, source, track_data_json) VALUES "
                     "('dpd', 'Deftones new', 'Deftones', 'New', 50, '2026-11-25', '[\"alternative metal\"]', 1, "
                     "'spotify', '{}')")
        conn.commit()
    r = Recipe.from_dict({'name': 'Radar', 'seeds': ['Tool', 'Deftones'], 'mix': {'new_releases': 1}})
    got = R.new_releases_pool(r, {'tool', 'deftones'}, Pool(db, 1), ['tool', 'deftones'],
                              today='2026-12-02', lib=Library(db, 1))
    names = [(t['artists'][0]['name'], t['name']) for t in got]
    assert names[0] == ('Deftones', 'Deftones new'), "newest first, an owned artist the recipe is about"
    assert ('Tool', 'Tool 0') in names, "your own new album counts"
    # an owned artist the recipe isn't about stays out of the pool's side
    other = Recipe.from_dict({'name': 'x', 'seeds': ['Tool'], 'mix': {'new_releases': 1}})
    got = R.new_releases_pool(other, {'tool', 'deftones'}, Pool(db, 1), ['tool'], today='2026-12-02')
    assert all(t['artists'][0]['name'] != 'Deftones' for t in got)


def test_a_chart_recipe_on_a_fresh_install_fetches_the_chart_while_it_builds(db, monkeypatch):
    from core.discovery import charts as C
    fetched = []

    def refresh(database, region, kind, http=None):
        fetched.append((region, kind))
        with database._get_connection() as conn:
            C.store(conn, region, kind, 'deezer', [
                {'rank': 1, 'title': 'Hit', 'artist': 'Taylor Swift', 'album': 'A', 'image': None, 'deezer_id': '1'}],
                None)
            conn.commit()
        return True
    monkeypatch.setattr(C, 'refresh', refresh)
    monkeypatch.setattr(C, 'refresh_if_stale', lambda *a, **k: False)
    r = Recipe.from_dict({'name': 'Top', 'mix': {'charts': 1}})
    assert [t['name'] for t in R.charts_pool(db, r, 1, [])] == ['Hit']
    assert len(fetched) == 1


def test_an_empty_mix_tries_again_in_hours_not_tomorrow(db):
    rid = _make(db, seeds=['Tool'], schedule='daily')
    row = R.get_recipe(db, 1, rid)
    fp = R._fingerprints(db, 1)
    now = datetime(2026, 12, 2, 12, 0).astimezone()
    empty = {'v': R.PAYLOAD_VERSION, 'blocked': fp[0], 'taste': fp[1], 'recipe': row['recipe'], 'tracks': [],
             'generated_at': (now - timedelta(hours=4)).isoformat()}
    assert R.is_stale(empty, row, fp, now=now)
    assert not R.is_stale(dict(empty, tracks=[{'name': 'x'}]), row, fp, now=now)
    assert not R.is_stale(dict(empty, generated_at=(now - timedelta(hours=1)).isoformat()), row, fp, now=now)


def test_a_set_hour_keeps_its_wall_clock_across_daylight_saving():
    import os
    import time as _time
    if not hasattr(_time, 'tzset'):
        pytest.skip('needs tzset (posix)')
    old = os.environ.get('TZ')
    os.environ['TZ'] = 'America/New_York'
    _time.tzset()
    try:
        # the sunday after the nov 1 2026 fall-back, asking for saturday 06:00
        now = datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc)
        due = R.last_due(now, 'weekly', [5], 6)
        assert due.astimezone(timezone.utc).hour == 10, "saturday oct 31 was still EDT: 06:00 is 10:00 utc, not 11"
        assert due.astimezone().hour == 6
        summer = R.last_due(datetime(2026, 7, 6, 12, 0, tzinfo=timezone.utc), 'weekly', [5], 6)
        assert summer.astimezone(timezone.utc).hour == 10 and summer.astimezone().hour == 6
    finally:
        if old is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = old
        _time.tzset()


def test_a_non_admin_automation_cannot_renew_another_profiles_recipes(db, monkeypatch):
    from core.automation.handlers import refresh_recipes as H
    calls = []
    monkeypatch.setattr(R, 'list_recipes', lambda d, pid: calls.append(pid) or [])

    class Deps:
        def get_database(self):
            return db
    monkeypatch.setattr(H, 'get_background_profile', lambda: 2)
    monkeypatch.setattr(H, 'is_admin_profile', lambda pid, database=None: False)
    assert H.auto_refresh_mix_recipes({'profile_id': 1}, Deps())['profile_id'] == 2
    monkeypatch.setattr(H, 'is_admin_profile', lambda pid, database=None: True)
    assert H.auto_refresh_mix_recipes({'profile_id': 1}, Deps())['profile_id'] == 1
    assert calls == [2, 1]


# ---------------------------------------------------------------------------
# a renewed mix is a new one
# ---------------------------------------------------------------------------

def _shelf(db, artists, songs=3, genres='["krautrock"]', year=1974, first=100):
    """``artists`` owned artists with ``songs`` songs each: {name: [track ids]}"""
    out = {}
    with db._get_connection() as conn:
        for n, name in enumerate(artists):
            aid = first + n
            conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (?,?,?,?)",
                         (aid, name, name.lower(), genres))
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, origin) "
                         "VALUES (?,?,?,?,'library')", (aid * 10, f'{name} LP', aid, year))
            for t in range(songs):
                tid = conn.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?,?)",
                                   (f'{name} song {t}', aid * 10)).lastrowid
                conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?,?,1)",
                             (tid, f'/m/{aid}-{t}.flac'))
                out.setdefault(name, []).append(tid)
        conn.commit()
    return out


def _songs(payload):
    return [t['name'] for t in payload['tracks']]


ONLY_LIBRARY = {'library': 1, 'discovery': 0, 'trending': 0}


def test_a_renewed_mix_has_other_artists_when_there_are_enough(db):
    _shelf(db, [f'K{i}' for i in range(20)])
    rid = _make(db, genres=['krautrock'], mix=ONLY_LIBRARY)
    first = R.get_or_build(db, 1, rid)
    second = R.get_or_build(db, 1, rid, force=True)
    assert len(first['tracks']) == len(second['tracks']) == 10
    assert not set(_names(first['tracks'])) & set(_names(second['tracks']))


def test_the_same_artists_come_back_with_another_song(db):
    _shelf(db, [f'K{i}' for i in range(10)], songs=3)
    rid = _make(db, genres=['krautrock'], mix=ONLY_LIBRARY)
    seen = []
    for _ in range(3):
        got = R.get_or_build(db, 1, rid, force=True)
        assert len(got['tracks']) == 10, "resting songs never leave a mix short"
        assert not set(_songs(got)) & set(seen), "a song from the last mixes"
        seen += _songs(got)
    # three songs each and the fourth mix: it repeats rather than shrinks
    assert len(R.get_or_build(db, 1, rid, force=True)['tracks']) == 10


def test_the_seeds_are_in_every_mix(db):
    _shelf(db, [f'K{i}' for i in range(20)])
    rid = _make(db, seeds=['K3'], genres=['krautrock'], mix=ONLY_LIBRARY)
    got = [R.get_or_build(db, 1, rid, force=True) for _ in range(3)]
    theirs = [next(t['name'] for t in p['tracks'] if t['artists'][0]['name'] == 'K3') for p in got]
    assert len(set(theirs)) == 3, "with another song of theirs each time"


def test_what_trends_moves_on_too(db):
    with db._get_connection() as conn:
        for i in range(20):
            conn.execute("INSERT INTO discovery_pool (spotify_track_id, track_name, artist_name, album_name, popularity,"
                         " release_date, artist_genres, profile_id, source, track_data_json) "
                         "VALUES (?,?,?,'Al',?,'2020-01-01','[\"zouk\"]',1,'spotify','{}')",
                         (f'z{i}', f'Z{i} hit', f'Z{i}', 90 - i))
        conn.commit()
    rid = _make(db, genres=['zouk'], mix={'library': 0, 'discovery': 0, 'trending': 1})
    first, second = (_songs(R.get_or_build(db, 1, rid, force=True)) for _ in range(2))
    assert first == [f'Z{i} hit' for i in range(10)]
    assert second == [f'Z{i} hit' for i in range(10, 20)]


def test_blocking_an_artist_takes_them_out_and_leaves_the_rest_alone(db):
    _shelf(db, [f'K{i}' for i in range(30)])
    rid = _make(db, genres=['krautrock'], mix=ONLY_LIBRARY)
    R.get_or_build(db, 1, rid)
    before = R.get_or_build(db, 1, rid, force=True)
    gone = _names(before['tracks'])[4]
    db.add_blocklist_entry(1, 'artist', gone)
    after = R.get_or_build(db, 1, rid)
    assert gone not in _names(after['tracks']) and len(after['tracks']) == 10
    assert set(_songs(before)) - set(_songs(after)) == {f'{gone} song {n}' for n in range(3)} & set(_songs(before))


def test_an_edit_is_not_a_renewal(db):
    _shelf(db, [f'K{i}' for i in range(30)])
    rid = _make(db, genres=['krautrock'], mix=ONLY_LIBRARY)
    before = R.get_or_build(db, 1, rid, force=True)
    R.save_recipe(db, 1, Recipe.from_dict({'name': 'Prog', 'genres': ['krautrock'], 'mix': ONLY_LIBRARY,
                                           'length': 12}), rid)
    after = R.get_or_build(db, 1, rid)
    assert len(after['tracks']) == 12
    # and one more genre only adds to it
    R.save_recipe(db, 1, Recipe.from_dict({'name': 'Prog', 'genres': ['krautrock', 'pop'], 'mix': ONLY_LIBRARY,
                                           'length': 100}), rid)
    assert set(_songs(before)) <= set(_songs(R.get_or_build(db, 1, rid)))
    assert set(_songs(before)) <= set(_songs(after)), "two songs longer, not twelve new ones"


def test_a_renewal_by_the_clock_is_a_new_mix(db):
    _shelf(db, [f'K{i}' for i in range(20)])
    rid = _make(db, genres=['krautrock'], mix=ONLY_LIBRARY)
    first = R.get_or_build(db, 1, rid)
    old = dict(first, generated_at=(R._now() - timedelta(days=8)).isoformat(timespec='seconds'))
    R._store(db, 1, rid, old)
    second = R.get_or_build(db, 1, rid)
    assert second['generated_at'] != old['generated_at']
    assert not set(_names(first['tracks'])) & set(_names(second['tracks']))


# ---------------------------------------------------------------------------
# which library songs it reads
# ---------------------------------------------------------------------------

def test_an_artist_without_genres_is_read_by_the_albums(db):
    _shelf(db, ['Nameless'], genres='[]')
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET genres = '[\"krautrock\"]' WHERE title = 'Nameless LP'")
        conn.commit()
    r = Recipe.from_dict({'name': 'x', 'genres': ['krautrock']})
    assert _names(R.library_pool(db, r, 1, [], random.Random(0))) == ['Nameless']


def test_a_song_on_a_compilation_counts_for_who_sings_it(db):
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (50, 'Various Artists', 'various', '[]')")
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (51, 'Guest', 'guest', '[\"zouk\"]')")
        conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, origin) VALUES (500, 'Now 1', 50, 1999, 'library')")
        tid = conn.execute("INSERT INTO lib2_tracks (title, album_id) VALUES ('One off', 500)").lastrowid
        conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, '/m/now.flac', 1)", (tid,))
        conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, 51, 'primary', 0)", (tid,))
        conn.commit()
    r = Recipe.from_dict({'name': 'x', 'genres': ['zouk']})
    got = R.library_pool(db, r, 1, [], random.Random(0))
    assert [(t['artists'][0]['name'], t['library_track_id']) for t in got] == [('Guest', tid)]


def test_an_artist_with_no_song_here_is_never_read(db):
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (60, 'Ghost', 'ghost', '[\"zouk\"]')")
        conn.commit()
    assert 'Ghost' not in [a.name for a in Library(db, 1).artists()]


def test_it_stops_reading_once_there_is_enough(db, monkeypatch):
    _shelf(db, [f'K{i}' for i in range(30)])
    monkeypatch.setattr(R, '_ARTISTS_AT_ONCE', 5)
    asked = []
    real = Library.by_artists
    monkeypatch.setattr(Library, 'by_artists', lambda self, ids: real(self, asked.append(list(ids)) or asked[-1]))
    r = Recipe.from_dict({'name': 'x', 'genres': ['krautrock']})
    assert len(R.library_pool(db, r, 1, [], random.Random(0), need=8)) == 10
    assert len(asked) == 2


def test_a_profile_that_may_not_hear_explicit_songs_gets_none(db, monkeypatch):
    from core import profile_visibility as V
    ids = _shelf(db, ['K0'])['K0']
    monkeypatch.setattr(V, 'checker_for', lambda conn, pid, database: (lambda asked: {ids[2]}))
    r = Recipe.from_dict({'name': 'x', 'genres': ['krautrock']})
    assert [t['library_track_id'] for t in R.library_pool(db, r, 1, [], random.Random(0))] == [ids[2]]


# ---------------------------------------------------------------------------
# tempo, and songs it should sound like
# ---------------------------------------------------------------------------

def test_tempo_uses_what_was_heard_before_the_tag(db):
    ids = _shelf(db, ['Slow', 'Fast', 'Unknown', 'Edge'], songs=1)
    with db._get_connection() as conn:
        from core.analysis.music_analysis import ensure_tables
        ensure_tables(db)
        conn.execute("UPDATE lib2_tracks SET bpm = 175 WHERE id = ?", (ids['Slow'][0],))    # the tag is wrong
        heard = "INSERT INTO lib2_music_analysis (track_id, bpm, analyzed_at) VALUES (?, ?, '2026-12-01')"
        conn.execute(heard, (ids['Slow'][0], 88))
        conn.execute("UPDATE lib2_tracks SET bpm = 172 WHERE id = ?", (ids['Fast'][0],))
        conn.execute(heard, (ids['Edge'][0], 180.4))
        conn.commit()
    r = Recipe.from_dict({'name': 'Run', 'bpm_from': 180, 'bpm_to': 170})
    assert (r.bpm_from, r.bpm_to) == (170, 180)
    assert set(_names(R.library_pool(db, r, 1, [], random.Random(0)))) == {'Fast', 'Edge'}
    # nor is it given up to fill the mix
    rid = _make(db, bpm_from=250, mix=ONLY_LIBRARY)
    assert R.get_or_build(db, 1, rid)['tracks'] == []


def _sounding(monkeypatch, scores):
    from core.analysis import sonic
    from core.radio import smart
    monkeypatch.setattr(smart, 'analyse_missing', lambda *a, **k: None)
    monkeypatch.setattr(sonic, 'match', lambda database, seeds, **k: [
        {'track_id': t, 'score': s, 'because': 0} for t, s in scores.items() if t not in seeds])


def test_songs_it_should_sound_like_lead_the_library(db, monkeypatch):
    ids = _shelf(db, ['Near', 'Nearer', 'Far', 'Pop'], songs=2)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_artists SET genres = '[\"pop\"]' WHERE name = 'Pop'")
        conn.commit()
    _sounding(monkeypatch, {ids['Near'][1]: 0.6, ids['Nearer'][0]: 0.8, ids['Nearer'][1]: 0.9, ids['Pop'][0]: 0.95,
                            ids['Far'][0]: 0.05})
    r = Recipe.from_dict({'name': 'x', 'genres': ['krautrock'], 'sounds_like': [1]})
    got = R.library_pool(db, r, 1, ['tool'], random.Random(0))
    assert [t['library_track_id'] for t in got] == [ids['Nearer'][1], ids['Near'][1]]


def test_before_anything_was_listened_to_their_artists_stand_in(db, monkeypatch):
    _sounding(monkeypatch, {})
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM lib2_tracks WHERE title = 'Tool 0'").fetchone()[0]
    rid = _make(db, sounds_like=[tid], mix={'library': 0.5, 'discovery': 0.5})
    payload = R.get_or_build(db, 1, rid)
    assert set(_names(payload['tracks'])) == {'Tool', 'Soen'}      # and the ones like them
    assert payload['explanation']['seeds'][0]['name'] == 'Tool'


def test_songs_that_are_gone_dont_open_it_to_the_whole_library(db, monkeypatch):
    _sounding(monkeypatch, {})
    rid = _make(db, sounds_like=[99999], mix=ONLY_LIBRARY)
    assert R.get_or_build(db, 1, rid)['tracks'] == []


def test_sound_and_tempo_are_kept_and_make_a_recipe():
    r = Recipe.from_dict({'name': 'x', 'sounds_like': [5, '6', 5, 'no', -1, 7, 8, 9, 10]})
    assert r.sounds_like == [5, 6, 7, 8, 9]
    assert Recipe.from_dict(r.to_dict()) == r
    assert Recipe.from_dict({'name': 'x', 'bpm_from': 120, 'bpm_to': 9000}).bpm_to is None


def test_the_preview_and_playlist_routes(client, db):
    body = {'seeds': ['Tool'], 'length': 10, 'mix': {'library': 0.5, 'discovery': 0.5}, 'seed': 'abc'}
    shown = client.post('/api/discover/recipes/preview', json=body).get_json()['mix']
    assert set(_names(shown['tracks'])) == {'Tool', 'Soen'} and set(shown) == {'tracks', 'counts', 'broadened'}
    assert client.get('/api/discover/recipes').get_json()['mixes'] == []
    assert client.post('/api/discover/recipes/preview', json={'mix': {'library': 1}}).status_code == 400
    # a blocked artist is in no answer, the preview's either
    db.add_blocklist_entry(1, 'artist', 'Soen')
    shown = client.post('/api/discover/recipes/preview', json=body).get_json()['mix']
    assert _names(shown['tracks']) == ['Tool']

    rid = client.post('/api/discover/recipes', json={'name': 'Prog', **body}).get_json()['mix']['recipe_id']
    assert client.delete(f'/api/discover/recipes/{rid}/playlist').status_code == 404
    pid = client.post(f'/api/discover/recipes/{rid}/playlist').get_json()['playlist_id']
    assert db.get_mirrored_playlist(pid)['name'] == 'Prog'
    assert client.get('/api/discover/recipes').get_json()['mixes'][0]['playlist_id'] == pid
    assert client.post(f'/api/discover/recipes/{rid}/refresh').get_json()['mix']['playlist_id'] == pid
    assert client.delete(f'/api/discover/recipes/{rid}/playlist').get_json() == {'success': True, 'playlist_id': pid}
    assert client.get('/api/discover/recipes').get_json()['mixes'][0]['playlist_id'] is None
    assert client.post('/api/discover/recipes/999/playlist').status_code == 400


def test_the_card_says_what_it_had_to_loosen(client, db):
    made = client.post('/api/discover/recipes', json={
        'name': 'x', 'genres': ['metal'], 'year_from': 2021, 'year_to': 2022, 'length': 10,
        'mix': {'library': 1}}).get_json()['mix']
    assert made['broadened'] == ['year_range'] and made['tracks']


def test_what_was_previewed_is_what_is_saved(client, db):
    """a new mix, then "show me others" while changing it"""
    _shelf(db, [f'K{i}' for i in range(40)])
    body = {'name': 'Kosmische', 'genres': ['krautrock'], 'length': 10, 'mix': ONLY_LIBRARY, 'seed': 'first'}
    shown = client.post('/api/discover/recipes/preview', json=body).get_json()['mix']['tracks']
    made = client.post('/api/discover/recipes', json=body).get_json()['mix']
    assert _names(made['tracks']) == _names(shown)
    edit = {**body, 'recipe_id': made['recipe_id']}
    others = client.post('/api/discover/recipes/preview', json={**edit, 'seed': 'second'}).get_json()['mix']['tracks']
    assert _names(others) != _names(shown)
    # nothing else changed, and it's still another draw
    again = client.put(f"/api/discover/recipes/{made['recipe_id']}", json={**body, 'seed': 'second'}).get_json()['mix']
    assert _names(again['tracks']) == _names(others)
    # and without one it stays as it is
    del body['seed']
    kept = client.put(f"/api/discover/recipes/{made['recipe_id']}", json={**body, 'name': 'Other'}).get_json()['mix']
    assert _names(kept['tracks']) == _names(others)


def test_the_card_names_the_songs_it_sounds_like(client, db):
    with db._get_connection() as conn:
        tid = conn.execute("SELECT id FROM lib2_tracks WHERE title = 'Tool 1'").fetchone()[0]
    made = client.post('/api/discover/recipes', json={
        'name': 'x', 'sounds_like': [tid, 987654], 'length': 10}).get_json()['mix']
    assert made['sounds'] == [{'id': tid, 'title': 'Tool 1', 'artist': 'Tool'}]


def test_a_seed_may_be_an_id_you_have(db):
    """"related artists" took one, and that's the same list now"""
    got = R.generate(db, 1, 1, Recipe.from_dict({'name': 'x', 'seeds': ['sp-tool'], 'length': 10}))
    assert 'Tool' in _names(got['tracks']) and 'Soen' in _names(got['tracks'])
