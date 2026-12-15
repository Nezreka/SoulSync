"""a Tidal Favorite Tracks of 5000 songs went to someone's wishlist overnight:
identify made a mirror of it on the way (_ensure_tidal_mirror), and "sync
all playlists" syncs every mirror. a mirror made that way starts out of the
automatic sync until its owner turns it on; one they made stays in."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

_TRACKS = [{'track_name': 't1', 'artist_name': 'a', 'source_track_id': '1'}]


@pytest.fixture
def db(tmp_path, monkeypatch):
    test_db = str(tmp_path / "test_music.db")
    monkeypatch.setenv("DATABASE_PATH", test_db)
    from database.music_database import MusicDatabase
    return MusicDatabase(test_db)


def _auto(db, pid):
    return db.get_mirrored_playlist(pid)['auto_sync']


def test_a_mirror_identify_made_starts_out_and_keeps_its_owners_choice(db):
    made = db.mirror_playlist('tidal', 'mine', 'Mine', _TRACKS)
    implied = db.mirror_playlist('tidal', 'tidal-favorites', 'Favorite Tracks', _TRACKS, auto_sync=False)
    assert _auto(db, made) == 1 and _auto(db, implied) == 0
    # a refresh doesn't put it back in
    db.mirror_playlist('tidal', 'tidal-favorites', 'Favorite Tracks', _TRACKS)
    assert _auto(db, implied) == 0
    assert db.update_mirrored_playlist_preferences(implied, profile_id=1, auto_sync=True) == 'ok'
    assert _auto(db, implied) == 1
    # identify running again on it later never takes it back out
    db.mirror_playlist('tidal', 'tidal-favorites', 'Favorite Tracks', _TRACKS, auto_sync=False)
    assert _auto(db, implied) == 1


def test_sync_all_and_the_pipeline_leave_it_out():
    from core.automation.handlers.sync_playlist import auto_sync_playlist
    from core.playlists.pipeline import _resolve_pipeline_playlists

    rows = [{'id': 1, 'name': 'Road Trip', 'auto_sync': 1},
            {'id': 2, 'name': 'Favorite Tracks', 'auto_sync': 0}]
    mock_db = MagicMock()
    mock_db.get_mirrored_playlists.return_value = rows
    deps = MagicMock()
    deps.get_database = lambda: mock_db
    deps.load_sync_status_file.return_value = {}
    deps.get_sync_states.return_value = {}
    deps.config_manager.get.return_value = None
    import core.automation.handlers.sync_playlist as sp
    started = []
    real = sp._sync_single_mirrored_playlist
    sp._sync_single_mirrored_playlist = lambda cfg, d, pl=None, done_event=None: (
        started.append(pl['name']) or {'status': 'skipped'})
    try:
        res = auto_sync_playlist({'all': True}, deps)
        import time
        for _ in range(100):
            if started:
                break
            time.sleep(0.02)
    finally:
        sp._sync_single_mirrored_playlist = real
    assert res['playlist_count'] == '1' and started == ['Road Trip']
    assert [p['name'] for p in _resolve_pipeline_playlists(mock_db, None, True, profile_id=1)] == ['Road Trip']
