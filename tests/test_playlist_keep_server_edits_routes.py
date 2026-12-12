"""#2561: the "keep changes made in your music apps" switch through the real
app. only your own playlists have it: a mirror follows its source.

heavy (imports web_server once), so it lives in its own module."""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-server-edits-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'server_edits_routes.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')


@pytest.fixture
def client():
    return web_server.app.test_client()


def test_a_my_playlist_switch_saves_and_reads_back(client):
    pid = client.post('/api/user-playlists', json={'name': 'Kept from apps'}).get_json()['id']
    r = client.patch(f'/api/mirrored-playlists/{pid}/preferences', json={'keep_server_edits': True})
    assert r.status_code == 200
    assert r.get_json()['playlist']['keep_server_edits'] is True
    r = client.patch(f'/api/mirrored-playlists/{pid}/preferences', json={'keep_server_edits': 'maybe'})
    assert r.status_code == 400


def test_a_mirror_refuses_it(client):
    db = web_server.get_database()
    db.mirror_playlist(source='spotify', source_playlist_id='edits-sp1', name='Theirs',
                       tracks=[{'track_name': 'One', 'artist_name': 'Artist'}], profile_id=1)
    mirror = next(p for p in db.get_mirrored_playlists(profile_id=1)
                  if p['source_playlist_id'] == 'edits-sp1')
    r = client.patch(f"/api/mirrored-playlists/{mirror['id']}/preferences",
                     json={'keep_server_edits': True})
    assert r.status_code == 400
