""""don't count plays from this playlist" through the real app.

a play the web player says came from a playlist with the switch on never
reaches listening history, so it never reaches stats, taste, mixes or a
scrobble, and now-playing tells last.fm / listenbrainz nothing. a play from
anywhere else, or from a playlist with the switch off, counts as always.

heavy (imports web_server once), so it lives in its own module like the other
route tests.
"""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-private-plays-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'private_plays_routes.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')


@pytest.fixture
def client():
    return web_server.app.test_client()


@pytest.fixture
def db():
    return web_server.get_database()


@pytest.fixture
def queued(monkeypatch):
    """now-playing sends, counted instead of sent"""
    calls = []
    monkeypatch.setattr('core.playback.now_playing.queue_now_playing',
                        lambda *a, **k: calls.append(a) or 1)
    return calls


def _as(client, pid):
    with client.session_transaction() as sess:
        sess['profile_id'] = pid


def _rows(db, artist):
    conn = db._get_connection()
    try:
        return conn.execute("SELECT id, scrobble_eligible FROM listening_history WHERE artist = ?",
                            (artist,)).fetchall()
    finally:
        conn.close()


def _log(client, artist, playlist_id=None):
    body = {'track': {'title': f'{artist} song', 'artist': artist, 'album': 'A'}, 'duration_ms': 200000}
    if playlist_id is not None:
        body['context'] = {'type': 'playlist', 'id': playlist_id}
    return client.post('/api/library/log-play', json=body).get_json()


def _now_playing(client, artist, playlist_id=None):
    body = {'track': {'title': f'{artist} song', 'artist': artist, 'album': 'A'}, 'duration_ms': 200000}
    if playlist_id is not None:
        body['context'] = {'type': 'playlist', 'id': playlist_id}
    return client.post('/api/library/now-playing', json=body).get_json()


def _sleep_playlist(client, name):
    pid = client.post('/api/user-playlists', json={'name': name}).get_json()['id']
    r = client.patch(f'/api/mirrored-playlists/{pid}/preferences', json={'private_plays': True})
    assert r.status_code == 200 and r.get_json()['playlist']['private_plays'] is True
    return pid


def test_a_play_from_the_playlist_stays_out_of_history_and_scrobbles(client, db, queued):
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    _as(client, kim)
    pid = _sleep_playlist(client, f'sleep {os.urandom(3).hex()}')
    artist = f'sleep-{os.urandom(3).hex()}'

    out = _log(client, artist, pid)
    assert out.get('skipped') is True and out.get('private') is True and 'play_id' not in out
    assert _rows(db, artist) == []
    # nothing to mark for scrobbling, and now-playing says nothing either
    assert _now_playing(client, artist, pid)['queued'] == 0
    assert queued == []

    # the same song from anywhere else counts
    out = _log(client, artist)
    assert out['success'] is True and out.get('play_id')
    assert len(_rows(db, artist)) == 1
    assert _now_playing(client, artist)['queued'] == 1


def test_turning_the_switch_off_counts_plays_again(client, db, queued):
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    _as(client, kim)
    pid = _sleep_playlist(client, f'sleep {os.urandom(3).hex()}')
    client.patch(f'/api/mirrored-playlists/{pid}/preferences', json={'private_plays': False})
    artist = f'back-{os.urandom(3).hex()}'
    assert _log(client, artist, pid).get('play_id')
    assert len(_rows(db, artist)) == 1


def test_a_member_of_the_playlist_is_kept_out_too(client, db, queued):
    from core.playlists import collab
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    sam = db.create_profile(name=f'sam_{os.urandom(3).hex()}')
    _as(client, kim)
    pid = _sleep_playlist(client, f'sleep {os.urandom(3).hex()}')
    collab.add_member(db, db.get_mirrored_playlist(pid), kim, sam, 'viewer')
    _as(client, sam)
    artist = f'member-{os.urandom(3).hex()}'
    assert _log(client, artist, pid).get('private') is True
    assert _rows(db, artist) == []


def test_someone_elses_playlist_id_changes_nothing(client, db, queued):
    """a made-up context can't be used to ask about a playlist you can't open."""
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    bob = db.create_profile(name=f'bob_{os.urandom(3).hex()}')
    _as(client, kim)
    pid = _sleep_playlist(client, f'sleep {os.urandom(3).hex()}')
    _as(client, bob)
    artist = f'bob-{os.urandom(3).hex()}'
    assert _log(client, artist, pid).get('play_id')
    assert len(_rows(db, artist)) == 1


def test_a_mirrored_playlist_takes_the_switch_too(client, db, queued):
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    _as(client, kim)
    pid = db.mirror_playlist(source='spotify', source_playlist_id=f'sp{os.urandom(3).hex()}',
                             name='Lullabies', tracks=[{'track_name': 'A', 'artist_name': 'B'}],
                             profile_id=kim)
    r = client.patch(f'/api/mirrored-playlists/{pid}/preferences', json={'private_plays': True})
    assert r.status_code == 200
    artist = f'mirror-{os.urandom(3).hex()}'
    assert _log(client, artist, pid).get('private') is True
    assert _rows(db, artist) == []


def test_a_private_session_keeps_now_playing_quiet(client, db, queued):
    """the web player's now-playing used to skip the private check."""
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    _as(client, kim)
    client.post('/api/profiles/me/listening-privacy', json={'private_session': True})
    assert _now_playing(client, f'quiet-{os.urandom(3).hex()}')['queued'] == 0
    assert queued == []


@pytest.mark.parametrize('context_type', ['quarantine', 'review'])
def test_quarantine_and_review_playback_never_records_stats_or_scrobbles(
    client, db, queued, context_type
):
    """Playing or comparing a track in quarantine/review verifies the file —
    it must never land in listening_history, stats, or now-playing scrobbles."""
    kim = db.create_profile(name=f'kim_{os.urandom(3).hex()}')
    _as(client, kim)
    artist = f'{context_type}-{os.urandom(3).hex()}'
    body = {
        'track': {'title': f'{artist} song', 'artist': artist, 'album': 'A'},
        'duration_ms': 200000,
        'context': {'type': context_type},
    }
    out = client.post('/api/library/log-play', json=body).get_json()
    assert out.get('skipped') is True and out.get('private') is True and 'play_id' not in out
    assert _rows(db, artist) == []
    assert client.post('/api/library/now-playing', json=body).get_json()['queued'] == 0
    assert queued == []
