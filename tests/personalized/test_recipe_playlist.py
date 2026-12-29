"""A mix kept as a playlist that renews with it (core/personalized/recipe_playlist)."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from core.personalized import recipe_library
from core.personalized import recipe_playlist as P
from core.personalized import recipes as R
from core.playlists import auto_identify
from core.playlists import user_playlists as UP
from core.playlists.user_playlists import has_upstream
from database.music_database import MusicDatabase

ONLY_LIBRARY = {'library': 1, 'discovery': 0, 'trending': 0}


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    recipe_library._kept.clear()
    asked = []
    monkeypatch.setattr(auto_identify, 'request_if_unmatched', lambda pid, tracks: asked.append(pid) or True)
    yield asked
    recipe_library._kept.clear()


@pytest.fixture()
def db(tmp_path):
    d = MusicDatabase(str(tmp_path / 'm.db'))
    with d._get_connection() as conn:
        conn.execute("INSERT INTO profiles (id, name) VALUES (2, 'Second')")
        for n in range(24):
            aid = 100 + n
            conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (?,?,?,'[\"krautrock\"]')",
                         (aid, f'K{n}', f'k{n}'))
            conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, origin) "
                         "VALUES (?,?,?,1974,'library')", (aid * 10, f'K{n} LP', aid))
            tid = conn.execute("INSERT INTO lib2_tracks (title, album_id) VALUES (?,?)",
                               (f'K{n} song', aid * 10)).lastrowid
            conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?,?,1)",
                         (tid, f'/m/{n}.flac'))
        conn.execute("INSERT INTO discovery_pool (spotify_track_id, deezer_track_id, track_name, artist_name, album_name,"
                     " popularity, release_date, artist_genres, profile_id, source, track_data_json)"
                     " VALUES (NULL, '777', 'New one', 'Soen', 'Al', 40, '2021-01-01', '[\"zouk\"]', 1, 'deezer', '{}')")
        conn.commit()
    return d


def _make(db, profile_id=1, **kw):
    return R.save_recipe(db, profile_id, R.Recipe.from_dict(
        {'name': 'Kosmische', 'length': 10, 'genres': ['krautrock'], 'mix': ONLY_LIBRARY, **kw}))


def _rows(db, playlist_id):
    return [r['track_name'] for r in db.get_mirrored_playlist_tracks(playlist_id)]


def _titles(payload):
    return [t['name'] for t in payload['tracks']]


def test_it_has_the_mix_and_gets_every_new_one(db):
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    first = R.stored(db, 1, rid)
    assert _rows(db, pid) == _titles(first) and len(first['tracks']) == 10
    assert P.follow(db, 1, rid) == pid, "asked twice, still one playlist"
    second = R.get_or_build(db, 1, rid, force=True)
    assert _titles(second) != _titles(first)
    assert _rows(db, pid) == _titles(second)
    assert P.followed(db, 1) == {rid: pid}


def test_one_kept_out_of_the_library_stays_that_way_through_a_new_one(db):
    """what it downloads goes apart (#3121, core/playlists/apart.py)"""
    rid = _make(db)
    pid = P.follow(db, 1, rid, kept_apart=True)
    assert db.get_mirrored_playlist(pid)['kept_apart'] is True
    R.get_or_build(db, 1, rid, force=True)
    assert db.get_mirrored_playlist(pid)['kept_apart'] is True
    assert db.get_mirrored_playlist(P.follow(db, 1, _make(db, name='Other')))['kept_apart'] is False


def test_a_song_you_own_says_which_one_it_is_and_one_you_dont_says_whose_id(db):
    rid = _make(db, genres=['krautrock', 'zouk'], mix={'library': 0.9, 'discovery': 0.1, 'trending': 0})
    pid = P.follow(db, 1, rid)
    extra = {r['track_name']: json.loads(r['extra_data']) if isinstance(r['extra_data'], str) else r['extra_data']
             for r in db.get_mirrored_playlist_tracks(pid)}
    assert extra.pop('New one')['origin'] == {'source': 'deezer', 'id': '777'}
    assert len(extra) == 9
    assert all(e['in_library'] and e['library_track_id_kind'] == 'lib2' for e in extra.values())


def test_a_kept_copy_stays_the_day_it_was(db):
    rid = _make(db)
    copy = R.keep(db, 1, rid)
    was = _rows(db, copy)
    R.get_or_build(db, 1, rid, force=True)
    assert _rows(db, copy) == was
    row = db.get_mirrored_playlist(copy)
    assert P.recipe_of(row) is None and not has_upstream(row)
    assert has_upstream(db.get_mirrored_playlist(P.follow(db, 1, rid)))


def test_one_you_made_your_own_keeps_what_you_did_to_it(db):
    rid = _make(db)
    first = R.get_or_build(db, 1, rid)
    pid = P.follow(db, 1, rid)
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET curated = 1 WHERE id = ?", (pid,))
        conn.commit()
    playlist = db.get_mirrored_playlist(pid)
    UP.add_tracks(db, playlist, [{'title': 'Mine', 'artist': 'Me'}])
    out = _rows(db, pid)[0]
    UP.remove_track(db, db.get_mirrored_playlist(pid), 1)
    # the mix has it again, and doesn't know about yours
    P.renewed(db, 1, rid, first)
    assert 'Mine' in _rows(db, pid) and out not in _rows(db, pid) and len(_rows(db, pid)) == 10


def test_an_empty_mix_never_empties_the_playlist(db, monkeypatch):
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    was = _rows(db, pid)
    real = R.generate
    monkeypatch.setattr(R, 'generate', lambda *a, **k: dict(real(*a, **k), tracks=[]))
    assert R.get_or_build(db, 1, rid, force=True)['tracks'] == []
    assert _rows(db, pid) == was


def test_a_playlist_that_cant_be_written_never_costs_you_the_mix(db, monkeypatch):
    rid = _make(db)
    P.follow(db, 1, rid)

    def broken(*a, **k):
        raise RuntimeError('locked')
    monkeypatch.setattr(P, '_write', broken)
    assert len(R.get_or_build(db, 1, rid, force=True)['tracks']) == 10


def test_a_rename_goes_along_unless_the_playlist_has_its_own_name(db):
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    _save = lambda name: R.save_recipe(db, 1, R.Recipe.from_dict(  # noqa: E731
        {'name': name, 'length': 10, 'genres': ['krautrock'], 'mix': ONLY_LIBRARY}), rid)
    _save('Motorik')
    row = db.get_mirrored_playlist(pid)
    assert row['name'] == 'Motorik' and row['description'] == 'Renews with your Motorik mix'
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET name = 'Driving' WHERE id = ?", (pid,))
        conn.commit()
    assert P.follow(db, 1, rid) == pid      # it's followed already: nothing to do
    _save('Autobahn')
    R.get_or_build(db, 1, rid, force=True)
    assert db.get_mirrored_playlist(pid)['name'] == 'Driving'


def test_letting_go_and_deleting_the_mix_both_leave_the_songs(db):
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    was = _rows(db, pid)
    assert P.let_go(db, 1, rid) == pid and P.let_go(db, 1, rid) is None
    R.get_or_build(db, 1, rid, force=True)
    assert _rows(db, pid) == was
    # kept up again, it's another playlist, and the first is still there
    again = P.follow(db, 1, rid)
    assert again != pid
    assert R.delete_recipe(db, 1, rid)
    assert db.get_mirrored_playlist(pid) and db.get_mirrored_playlist(again)
    assert P.followed(db, 1) == {} and not has_upstream(db.get_mirrored_playlist(again))


def test_the_hourly_check_renews_only_what_came_due(db):
    due, not_yet, unkept = _make(db), _make(db), _make(db)
    pids = {r: P.follow(db, 1, r) for r in (due, not_yet)}
    R.get_or_build(db, 1, unkept)
    was = {r: _rows(db, p) for r, p in pids.items()}
    for rid in (due, unkept):
        old = R.stored(db, 1, rid)
        R._store(db, 1, rid, dict(old, generated_at=(R._now() - timedelta(days=8)).isoformat(timespec='seconds')))
    assert P.refresh_due(db) == {'checked': 2, 'changed': 1, 'failed': 0}
    assert _rows(db, pids[due]) != was[due] and _rows(db, pids[not_yet]) == was[not_yet]
    assert R.is_due(R.stored(db, 1, unkept), R.get_recipe(db, 1, unkept)), "nobody keeps it: it waits for a visit"
    assert P.refresh_due(db, 2) == {'checked': 0, 'changed': 0, 'failed': 0}


def test_each_is_built_as_its_owner(db):
    from core.profile_context import get_current_profile_id
    rid = _make(db, profile_id=2)
    pid = P.follow(db, 2, rid)
    old = R.stored(db, 2, rid)
    R._store(db, 2, rid, dict(old, generated_at=(R._now() - timedelta(days=8)).isoformat(timespec='seconds')))
    seen, real = [], R.generate

    def generate(*a, **k):
        seen.append((a[1], get_current_profile_id()))
        return real(*a, **k)
    R.generate = generate
    try:
        P.refresh_due(db)
    finally:
        R.generate = real
    assert seen == [(2, 2)] and get_current_profile_id() == 1
    assert db.get_mirrored_playlist(pid)['profile_id'] == 2


def test_naming_somebody_elses_mix_gets_you_nothing(db):
    rid = _make(db, profile_id=2)
    R.get_or_build(db, 2, rid)
    assert P.follow(db, 1, rid) is None
    # a mirror made by hand with their recipe's id
    mine = db.mirror_playlist(source=P.SOURCE, source_playlist_id=f'recipe-{rid}', name='Mine',
                              tracks=[{'track_name': 'a', 'artist_name': 'b'}], profile_id=1)
    got = P.refresh(db, db.get_mirrored_playlist(mine))
    assert got['problem'] and _rows(db, mine) == ['a']
    theirs = P.follow(db, 2, rid)
    assert P.refresh_due(db) == {'checked': 2, 'changed': 0, 'failed': 1}
    assert len(_rows(db, theirs)) == 10


def test_the_playlist_pages_refresh_goes_through_the_mix(db):
    from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    old = R.stored(db, 1, rid)
    R._store(db, 1, rid, dict(old, generated_at=(R._now() - timedelta(days=8)).isoformat(timespec='seconds')))
    lines = []

    class Deps:
        playlist_source_registry = None      # nothing upstream is asked

        def get_database(self):
            return db

        def update_progress(self, _id, **kw):
            lines.append(kw.get('log_line'))
    out = auto_refresh_mirrored({'playlist_id': pid}, Deps())
    assert (out['refreshed'], out['errors']) == ('1', '0')
    assert '"Kosmische": 10 in, 10 out (10 songs)' in lines
    assert _rows(db, pid) == _titles(R.stored(db, 1, rid)) != _titles(old)


def test_the_hourly_automation_takes_both_kinds(db, monkeypatch):
    from core.automation.handlers import refresh_smart_playlists as H
    from core.playlists import smart
    monkeypatch.setattr(H, 'get_background_profile', lambda: 1)
    monkeypatch.setattr(smart, 'refresh_all', lambda d, profile_id: {'checked': 1, 'changed': 1, 'failed': 0, 'waiting': 0})
    rid = _make(db)
    P.follow(db, 1, rid)

    class Deps:
        def get_database(self):
            return db
    out = H.auto_refresh_smart_playlists({'all_profiles': True}, Deps())
    assert (out['status'], out['checked'], out['changed'], out['failed']) == ('completed', 2, 1, 0)


def test_a_preview_is_what_you_get(db):
    recipe = R.Recipe.from_dict({'name': 'Kosmische', 'length': 10, 'genres': ['krautrock'], 'mix': ONLY_LIBRARY})
    shown = R.preview(db, 1, recipe, seed='abc')
    assert R.list_recipes(db, 1) == [], "nothing is kept"
    rid = R.save_recipe(db, 1, recipe)
    assert _titles(R.build_soon(db, 1, rid, seed='abc')) == _titles(shown)
    # editing: its own songs, two more of them
    longer = R.Recipe.from_dict({**recipe.to_dict(), 'length': 12})
    assert set(_titles(shown)) < set(_titles(R.preview(db, 1, longer, rid)))
    assert _titles(R.stored(db, 1, rid)) == _titles(shown)
    # somebody else's recipe id is no way to see their mix
    theirs = R.preview(db, 2, recipe, rid)
    assert theirs['past'] == {'songs': [], 'artists': []} and theirs['seed'] != 'abc'


def test_each_song_says_why_its_there(db):
    rid = _make(db, seeds=['K3'])
    by = {t['artists'][0]['name']: t['why'] for t in R.get_or_build(db, 1, rid)['tracks']}
    assert by['K3'] == {'kind': 'seed'}
    assert {w['kind'] for n, w in by.items() if n != 'K3'} == {'library'}


def test_deleted_or_renamed_while_the_mix_is_built_it_stays_that_way(db):
    rid = _make(db)
    pid = P.follow(db, 1, rid)
    was = db.get_mirrored_playlist(pid)
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET name = 'Mine now' WHERE id = ?", (pid,))
        conn.commit()
    new = [t for t in R.get_or_build(db, 1, rid)['tracks']][:4]
    P._write(db, was, new)
    now = db.get_mirrored_playlist(pid)
    assert now['name'] == 'Mine now' and now['track_count'] == 4
    db.delete_mirrored_playlist(pid)
    P._write(db, was, new[:3])
    assert P.followed(db, 1) == {} and not db.get_mirrored_playlist(pid)
