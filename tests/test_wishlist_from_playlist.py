"""a playlist's sync put 5000 songs on someone's wishlist; there was no
way to take them off but one at a time. its songs come off together, and
nothing else does."""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_music.db")
    monkeypatch.setenv("DATABASE_PATH", test_db)
    from database.music_database import MusicDatabase
    return MusicDatabase(test_db)


def _wish(db, tid, playlist_id, profile=1, source_type='playlist'):
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, source_type, source_info, profile_id) "
            "VALUES (?, '{}', ?, ?, ?)",
            (tid, source_type, json.dumps({'playlist_id': playlist_id, 'playlist_name': 'x'}), profile))
        conn.commit()


def test_only_that_playlists_songs_for_that_profile(db):
    _wish(db, 'a', 'auto_mirror_7')
    _wish(db, 'b', 7)                 # an older row, the bare id
    _wish(db, 'c', 'auto_mirror_77')  # another playlist
    _wish(db, 'd', 'auto_mirror_7', profile=2)
    _wish(db, 'e', 'auto_mirror_7', source_type='album')
    with db._get_connection() as conn:
        conn.execute("INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, source_type, source_info, profile_id) "
                     "VALUES ('f', '{}', 'playlist', 'not json', 1)")
        conn.commit()
    assert sorted(db.wishlist_ids_from_mirror(7, 1)) == ['a', 'b']
