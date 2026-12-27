"""discover.pool_keep_days: how long a song stays in the discovery pool."""

import pytest

from core.discovery import pool_retention as pr
from database.music_database import MusicDatabase


class _Cfg:
    def __init__(self, value=None):
        self.values = {} if value is None else {pr.POOL_KEEP_DAYS_KEY: value}

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.mark.parametrize('stored, days', [
    (None, 365), (90, 90), ('90', 90), (0, 30), (-5, 30), (99999, 3650), ('soon', 365), ([], 365),
])
def test_days(stored, days):
    assert pr.pool_keep_days(_Cfg(stored)) == days


def test_only_songs_past_the_window_go(tmp_path):
    db = MusicDatabase(database_path=str(tmp_path / 'music.db'))
    for age in (10, 89, 91, 200, 400):
        assert db.add_to_discovery_pool({
            'spotify_track_id': f't{age}', 'track_name': f'Song {age}', 'artist_name': 'A', 'album_name': 'B',
            'duration_ms': 1000, 'release_date': '2026-01-01', 'track_data_json': {}}, source='spotify')
        with db._get_connection() as conn:
            conn.execute("UPDATE discovery_pool SET added_date = datetime('now', ?) WHERE spotify_track_id = ?",
                         (f'-{age} days', f't{age}'))
            conn.commit()

    def left():
        with db._get_connection() as conn:
            return {r[0] for r in conn.execute("SELECT spotify_track_id FROM discovery_pool")}

    assert db.cleanup_old_discovery_tracks(pr.pool_keep_days(_Cfg())) == 1
    assert left() == {'t10', 't89', 't91', 't200'}
    assert db.cleanup_old_discovery_tracks(pr.pool_keep_days(_Cfg(90))) == 2
    assert left() == {'t10', 't89'}
