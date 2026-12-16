"""a side that's off, through the real app (#2783): the switch in the picker's
card turns it off for the server, work sent to it gets a 409 while reads
still answer, the apps can ask which sides run, free up space refuses while
it's on, and health stays quiet about it."""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-sides-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'sides.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

from core import sides  # noqa: E402
from core import ui_features as uf  # noqa: E402

web_server = pytest.importorskip('web_server')


def _client(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s['profile_id'] = pid
    return c


@pytest.fixture
def db():
    return web_server.get_database()


@pytest.fixture
def video_off(db):
    """every profile hides movies & tv and an admin paused it: off for real"""
    people = [p for p in db.get_all_profiles() if not p.get('is_guest')]
    for p in people:
        uf.save_admin_off(db, p['id'], ['video'])
    uf.set_paused(db, 'video', True)
    sides.forget()
    sides.apply()
    yield people
    for p in people:
        uf.reset(db, p['id'])
    uf.set_paused(db, 'video', False)
    sides.forget()
    sides.apply()


def test_the_switches_turn_the_side_off_for_the_server(db, video_off):
    assert uf.side_off(db, 'video')
    assert sides.is_off('video')
    assert not sides.is_off('games')
    state = uf.background_state(db)['video']
    assert state == {'paused': True, 'everyone_hid': True, 'off': True}


def test_one_profile_showing_it_again_turns_it_back_on(db, video_off):
    c = _client(1)
    assert c.post('/api/profiles/me/features', json={'off': []}).get_json()['success']
    sides.forget()
    assert not sides.is_off('video')


def test_work_gets_a_409_and_reads_still_answer(db, video_off):
    c = _client(1)
    r = c.post('/api/video/scan', json={})
    assert r.status_code == 409
    body = r.get_json()
    assert body['side_off'] == 'video' and 'Movies & TV is off' in body['error']
    # a read answers, empty or not: other pages and the apps keep working
    assert c.get('/api/video/wishlist/counts').status_code != 409
    # music and the other sides are untouched
    assert c.post('/api/games/settings', json={}).status_code != 409
    assert c.post('/api/profiles/me/features/background',
                  json={'feature': 'video', 'paused': True}).status_code == 200


def test_setup_run_again_can_still_save_the_video_side(db, video_off):
    web_server.config_manager.set('setup.in_progress', True)
    try:
        assert _client(1).post('/api/video/scan', json={}).status_code != 409
    finally:
        web_server.config_manager.set('setup.in_progress', False)


def test_the_apps_can_ask_which_sides_run(db, video_off):
    body = _client(1).get('/api/sides').get_json()
    assert body['success']
    s = body['sides']
    assert s['music'] == {'label': 'Music', 'on': True}
    assert s['video']['on'] is False and s['games']['on'] is True
    # an admin sees the workers too, so they can see nothing of it runs
    assert all(not w['running'] for w in s['video']['workers'])
    member = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    uf.save_admin_off(db, member, ['video'])
    mine = _client(member).get('/api/sides').get_json()['sides']
    assert 'workers' not in mine['video']


def test_free_up_space_is_admin_only_and_refused_while_on(db):
    member = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    assert _client(member).get('/api/sides/video/space').status_code == 403
    c = _client(1)
    assert c.get('/api/sides/music/space').status_code == 404
    plan = c.get('/api/sides/video/space').get_json()
    assert plan['success'] and plan['off'] is False
    r = c.post('/api/sides/video/space', json={'items': ['chapter_pictures']})
    assert r.status_code == 409
    assert c.post('/api/sides/video/space', json={}).status_code == 400


def test_health_is_quiet_about_an_off_side(db, video_off):
    from core.help import health
    out = health.check_video()
    assert [(f['id'], f['severity']) for f in out] == [('video.off', 'ok')]


def test_games_automations_pause_with_the_games_side():
    assert uf.feature_for_automation({'action_type': 'games_process_wishlist'}) == 'games'
    assert uf.feature_for_automation({'action_type': 'process_wishlist'}) is None


def test_every_side_worker_web_server_starts_is_registered():
    """what web_server starts for a side goes through core.sides, so an off
    side starts none of it and switching it starts or stops all of it"""
    names = {w.name for w in sides.workers()}
    for expected in ('video repair worker', 'skip markers', 'preview thumbnails',
                     'video download monitor', 'video import folder', 'video folder watch',
                     'games download monitor', 'audiobook download monitor'):
        assert expected in names, expected
    assert all(w.side in sides.SIDES for w in sides.workers())
