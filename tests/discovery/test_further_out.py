"""Further out: artists two steps from your taste, via your recommendations."""

from __future__ import annotations

import pytest

from core.discovery import further_out as F
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / 'm.db'))
    with d._get_connection() as conn:
        # first step: profile 1's library artist Tool points at Soen and Karnivool
        for name, occ in (('Soen', 3), ('Karnivool', 2)):
            conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, "
                         "occurrence_count, profile_id) VALUES ('sp-tool', ?, 1, ?, 1)", (name, occ))
        conn.execute("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, "
                     "occurrence_count, profile_id) VALUES ('sp-x', 'Other Profile Rec', 1, 1, 2)")
        conn.commit()
    return d


class Rec:
    def __init__(self, name):
        self.similar_artist_name = name


def _first_step(names):
    return lambda database, profile_id, limit: [Rec(n) for n in names]


SIMILAR = {
    'Soen': [{'name': 'Leprous', 'popularity': 40}, {'name': 'Caligula\'s Horse', 'popularity': 20},
             {'name': 'Karnivool'}, {'name': 'Tool'}, {'name': 'Soen'}],
    'Karnivool': [{'name': 'Leprous', 'popularity': 40, 'deezer_id': 'dz-lep'}, {'name': 'Dead Letter Circus', 'popularity': 70}],
}


def _fill(db, monkeypatch, similar=SIMILAR, pid=1):
    monkeypatch.setattr(F, '_first_step', _first_step(list(similar)))
    return F.refresh(db, pid, lambda name, limit: similar.get(name, []))


def test_it_fans_out_from_your_recommendations_and_says_via_whom(db, monkeypatch):
    _fill(db, monkeypatch)
    got = F.read(db, 1, 0.5, owned=lambda names: set())
    by = {a['artist_name']: a for a in got}
    assert by['Leprous']['via'] == ['Soen', 'Karnivool']
    assert by['Leprous']['deezer_artist_id'] == 'dz-lep', "ids from either fetch fill in"
    assert 'Soen' not in by and 'Karnivool' not in by, "already recommended: not further out"


def test_what_you_own_or_watch_never_shows(db, monkeypatch):
    _fill(db, monkeypatch)
    got = F.read(db, 1, 1.0, owned=lambda names: {'tool'})
    assert 'Tool' not in {a['artist_name'] for a in got}
    monkeypatch.setattr(db, 'get_watchlist_artists', lambda profile_id=1: [type('W', (), {'artist_name': "Caligula's Horse"})()])
    got = F.read(db, 1, 1.0, owned=lambda names: set())
    assert "Caligula's Horse" not in {a['artist_name'] for a in got}


def test_the_safe_end_wants_two_recommendations_to_agree(db, monkeypatch):
    _fill(db, monkeypatch)
    safe = [a['artist_name'] for a in F.read(db, 1, 0.0, owned=lambda n: set())]
    assert safe == ['Leprous']
    wild = [a['artist_name'] for a in F.read(db, 1, 1.0, owned=lambda n: set())]
    assert set(wild) >= {'Leprous', "Caligula's Horse", 'Dead Letter Circus'}
    assert wild[0] == "Caligula's Horse", "the adventurous end leads with the least popular"


def test_the_dial_sets_the_reach():
    assert F.shelf_size(0) == F.SHELF_MIN and F.shelf_size(1) == F.SHELF_MAX
    assert F.SHELF_MIN < F.shelf_size(0.5) < F.SHELF_MAX


def test_it_is_per_profile(db, monkeypatch):
    _fill(db, monkeypatch, pid=1)
    assert F.read(db, 2, 1.0, owned=lambda n: set()) == []


def test_every_lookup_failing_keeps_the_last_good_set(db, monkeypatch):
    _fill(db, monkeypatch)
    monkeypatch.setattr(F, '_first_step', _first_step(['Soen', 'Karnivool']))

    def down(name, limit):
        raise ConnectionError('musicmap is down')
    assert F.refresh(db, 1, down) == 0
    assert any(a['artist_name'] == 'Leprous' for a in F.read(db, 1, 1.0, owned=lambda n: set()))


def test_a_fresh_fetch_replaces_the_old_set_whole(db, monkeypatch):
    _fill(db, monkeypatch)
    _fill(db, monkeypatch, similar={'Soen': [{'name': 'Haken'}]})
    names = {a['artist_name'] for a in F.read(db, 1, 1.0, owned=lambda n: set())}
    assert names == {'Haken'}


def test_refresh_if_stale_runs_once_a_week_and_not_while_paused(db, monkeypatch):
    started = []
    monkeypatch.setattr(F.threading, 'Thread', lambda target, name, daemon: type('T', (), {'start': lambda self: started.append(name)})())
    assert F.refresh_if_stale(db, 1, lambda: (lambda n, l: [])) is True
    F._running.clear()
    with db._get_connection() as conn:
        conn.execute("INSERT INTO discover_further_out_fetches (profile_id, fetched_at) VALUES (1, ?)", (F.time.time(),))
        conn.commit()
    assert F.refresh_if_stale(db, 1, lambda: (lambda n, l: [])) is False, "fresh: nothing to do"
    assert F.refresh_if_stale(db, 3, lambda: None) is False, "the similar artists worker is paused"
    assert started == ['further-out-1']


@pytest.fixture()
def client(db, monkeypatch):
    import api.discover_routes as routes
    import web_server
    monkeypatch.setattr('database.music_database.get_database', lambda *a, **k: db)
    monkeypatch.setattr(routes, 'get_database', lambda *a, **k: db)
    monkeypatch.setattr('core.profile_context.get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, 'get_current_profile_id', lambda: 1)
    monkeypatch.setattr(routes, '_profile_dial', lambda: 1.0)
    monkeypatch.setattr(routes, '_get_active_discovery_source', lambda: 'deezer')
    monkeypatch.setattr(F, 'refresh_if_stale', lambda *a, **k: False)
    web_server.app.config['TESTING'] = True
    return web_server.app.test_client()


def test_the_route_labels_each_pick_via_and_hides_blocked_ones(client, db, monkeypatch):
    _fill(db, monkeypatch)
    body = client.get('/api/discover/further-out').get_json()
    assert body['success'] and body['source'] == 'deezer'
    lep = next(a for a in body['artists'] if a['artist_name'] == 'Leprous')
    assert lep['artist_id'] == 'dz-lep'
    assert lep['explanation']['kind'] == 'via'
    assert [s['name'] for s in lep['explanation']['seeds']] == ['Soen', 'Karnivool']
    db.add_blocklist_entry(1, 'artist', 'Leprous')
    names = {a['artist_name'] for a in client.get('/api/discover/further-out').get_json()['artists']}
    assert 'Leprous' not in names
