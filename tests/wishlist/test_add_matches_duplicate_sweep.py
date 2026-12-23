"""A song already on the Wishlist from another source (a playlist row with a
provider's track and album ids) was added again by the hourly library
reconcile under its library ids. The add tells rows apart by track and album
id, the cycle's duplicate sweep by song, artist and album name: the sweep
deleted the new row at the next cycle and the next reconcile asked for it
again. 45-65 rows went in and out every hour or two, searched in between."""

from __future__ import annotations

import pytest

from core.library2.mirror_outbox import _execute_op
from core.settings import config_manager
from database.music_database import MusicDatabase


def _track(track_id, album_id, album='Night Drive', name='Window Weather', artist='Glass Harbor'):
    return {'id': track_id, 'name': name, 'artists': [{'name': artist}],
            'album': {'id': album_id, 'name': album}, 'duration_ms': 200_000}


@pytest.fixture
def db(tmp_path, monkeypatch):
    real_get = config_manager.get
    monkeypatch.setattr(config_manager, 'get',
                        lambda key, default=None: True if key == 'wishlist.allow_duplicate_tracks'
                        else real_get(key, default))
    return MusicDatabase(str(tmp_path / 'w.db'))


def _rows(db):
    with db._get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0]


def _reconcile_add(db, payload, user_initiated=False):
    _execute_op(db, "wishlist_add", {"payload": payload, "source_type": "album",
                                     "source_info": {}}, 1, user_initiated)


def test_the_reconcile_leaves_a_song_queued_from_another_source_alone(db):
    db.add_to_wishlist(_track('4060546131', '997014451'), source_type='playlist')
    for _hour in range(3):
        _reconcile_add(db, _track('lib2-track:abc', 'lib2-album:def'))
        assert _rows(db) == 1
        # nothing for the sweep to take out, so nothing comes back
        assert db.remove_wishlist_duplicates(profile_id=1) == 0


def test_the_twin_is_the_row_the_sweep_keeps(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    twin = db.queued_wishlist_twin(_track('t2', 'a2'), 1)
    assert twin is not None and twin['spotify_track_id'].startswith('t1')


def test_names_with_accents_match_whatever_their_case(db):
    db.add_to_wishlist(_track('t1', 'a1', name='Ñandú Azul'), source_type='playlist')
    assert db.queued_wishlist_twin(_track('t2', 'a2', name='ñandú azul'), 1) is not None


def test_another_album_another_song_or_the_same_track_are_no_twin(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    assert db.queued_wishlist_twin(_track('t2', 'a2', album='Live at Dawn'), 1) is None
    assert db.queued_wishlist_twin(_track('t2', 'a2', name='Paper Boats'), 1) is None
    # the row this payload would refresh in place is no twin
    assert db.queued_wishlist_twin(_track('t1', 'a1'), 1) is None


def test_the_same_track_on_another_volume_of_the_same_name_is_a_twin(db):
    """the sweep keys on the album name: X::album-1 and X::album-2 of one
    name were added by the reconcile and swept out at the next cycle"""
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    assert db.queued_wishlist_twin(_track('t1', 'a2'), 1) is not None
    for _hour in range(2):
        _reconcile_add(db, _track('t1', 'a2'))
        assert _rows(db) == 1
        assert db.remove_wishlist_duplicates(profile_id=1) == 0


def test_the_same_track_on_an_album_of_another_name_still_coexists(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    _reconcile_add(db, _track('t1', 'a2', album='Live at Dawn'))
    assert _rows(db) == 2


def test_a_user_asking_for_it_still_gets_the_row(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    _reconcile_add(db, _track('t2', 'a2'), user_initiated=True)
    assert _rows(db) == 2


def test_with_duplicates_off_the_add_decides_as_before(db, monkeypatch):
    monkeypatch.setattr(config_manager, 'get',
                        lambda key, default=None: False if key == 'wishlist.allow_duplicate_tracks'
                        else default)
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    assert db.queued_wishlist_twin(_track('t2', 'a2'), 1) is None


def test_a_batch_reads_the_wishlist_once(db, monkeypatch):
    """each scheduled add read every queued song: a quarter second a song at
    13,600 rows, with a click on the wishlist waiting on the same queue"""
    from database import music_database as mdb
    for i in range(120):
        db.add_to_wishlist(_track(f'q{i}', f'qa{i}', name=f'Song {i}', album=f'Album {i}'), source_type='playlist')
    read = []
    real = mdb._wishlist_duplicate_key
    monkeypatch.setattr(mdb, '_wishlist_duplicate_key', lambda data, allow: read.append(1) or real(data, allow))
    for i in range(60):
        assert db.queued_wishlist_twin(_track(f'x{i}', f'xa{i}', name=f'Song {i}', album=f'Album {i}'), 1) is not None
        assert db.queued_wishlist_twin(_track(f'y{i}', f'ya{i}', name=f'Other {i}'), 1) is None
    # 120 rows once, then the asked song and its one candidate
    assert len(read) <= 120 + 60 * 3, len(read)


def test_what_changed_since_the_wishlist_was_read_counts(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    ask = _track('t2', 'a2')
    assert db.queued_wishlist_twin(ask, 1) is not None
    # gone from the wishlist (downloaded, or taken off it)
    with db._get_connection() as conn:
        conn.execute("DELETE FROM wishlist_tracks")
        conn.commit()
    assert db.queued_wishlist_twin(ask, 1) is None
    # queued again since, and then refreshed under another name
    db.add_to_wishlist(_track('t3', 'a3'), source_type='playlist')
    assert db.queued_wishlist_twin(ask, 1) is not None
    with db._get_connection() as conn:
        conn.execute("UPDATE wishlist_tracks SET spotify_data = json_set(spotify_data, '$.name', 'Paper Boats')")
        conn.commit()
    assert db.queued_wishlist_twin(ask, 1) is None


def test_the_oldest_of_two_twins_and_only_ones_own_wishlist(db):
    db.add_to_wishlist(_track('t1', 'a1'), source_type='playlist')
    db.add_to_wishlist(_track('t2', 'a2'), source_type='playlist')
    with db._get_connection() as conn:
        conn.execute("UPDATE wishlist_tracks SET date_added = '2020-01-01' WHERE spotify_track_id LIKE 't2%'")
        conn.commit()
    assert db.queued_wishlist_twin(_track('t9', 'a9'), 1)['spotify_track_id'].startswith('t2')
    assert db.queued_wishlist_twin(_track('t9', 'a9'), 2) is None
