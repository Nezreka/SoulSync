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

# conftest marks the video download monitor started so no test spawns it,
# but only once the first test sets up. web_server boots at import, here at
# collection, and its side workers would start the real monitor first
import core.video.download_monitor as _monitor  # noqa: E402

with _monitor._lock:
    _monitor._started = True

web_server = pytest.importorskip('web_server')


def _client(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s['profile_id'] = pid
    return c


@pytest.fixture(autouse=True)
def _no_real_video_download_monitor(monkeypatch):
    """turning video off and on here runs the side's workers. the video
    download monitor must never really start in the test process (conftest
    marks it started for the whole suite): its start and stop are stand-ins,
    and the mark is put back exactly as it was."""
    import threading

    import core.video.download_monitor as monitor
    mark = monitor._started
    monkeypatch.setattr(monitor, "ensure_started", lambda *a, **k: None)
    monkeypatch.setattr(monitor, "stop", lambda timeout=5.0: True)
    yield
    with monitor._lock:
        monitor._started = mark
    alive = [t.name for t in threading.enumerate()
             if t.name == "video-download-monitor" and t.is_alive()]
    assert alive == [], f"a real video download monitor ran in the test process: {alive}"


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
    # the profiles that can sign in: a disabled one another test left in the
    # shared database is turned away by the session gate before any route
    yield [p for p in people if not p.get('disabled')]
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
    assert state == {'paused': True, 'everyone_hid': True, 'off': True, 'others': 0}


def test_showing_it_again_in_a_picker_only_changes_that_view(db, video_off):
    """review M1: a member un-hiding video in their own picker turned the
    server side back on, mid free up space too. only the admin's switch does"""
    for p in video_off:
        c = _client(p['id'])
        assert c.post('/api/profiles/me/features', json={'off': []}).get_json()['success']
        sides.forget()
        assert sides.is_off('video'), p
        assert 'video' not in uf.load_off(db, p['id'], p)
    assert uf.background_state(db)['video']['off'] is True
    # the admin's switch turns it back on, at once
    c = _client(1)
    r = c.post('/api/profiles/me/features/background', json={'feature': 'video', 'paused': False})
    assert r.status_code == 200
    sides.forget()
    assert not sides.is_off('video')


def test_turning_it_back_on_waits_out_free_up_space(db, video_off):
    """review M1: unpausing while free up space or a restore runs is refused"""
    sides.maintenance_job.set()
    try:
        r = _client(1).post('/api/profiles/me/features/background',
                            json={'feature': 'video', 'paused': False})
        assert r.status_code == 409 and r.get_json()['busy'] is True
        sides.forget()
        assert sides.is_off('video')
        # pausing is never refused
        assert _client(1).post('/api/profiles/me/features/background',
                               json={'feature': 'games', 'paused': True}).status_code == 200
        uf.set_paused(db, 'games', False)
    finally:
        sides.maintenance_job.clear()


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


def test_everyone_learns_which_sides_are_off(db, video_off):
    """the web player's nav drops an off side's sections, a member's too"""
    member = next((p['id'] for p in video_off if not p.get('is_admin')), None)
    for pid in [1] + ([member] if member else []):
        assert _client(pid).get('/api/profiles/me/features').get_json()['sides_off'] == ['video']
    saved = sides._check
    sides.set_check(None)
    try:
        assert _client(1).get('/api/profiles/me/features').get_json()['sides_off'] == []
    finally:
        sides.set_check(saved)


def test_reads_answer_turned_off_even_when_the_code_was_loaded(db, video_off):
    """video was on at this app's boot, so its real routes are loaded: off,
    they answer just as a side that booted off does"""
    c = _client(1)
    r = c.get('/api/video/wishlist/counts')
    assert r.status_code == 200
    assert r.get_json()['side_off'] == 'video' and r.get_json()['total'] == 0
    r = c.get('/api/video/search?q=alien')
    assert r.get_json() == {'results': [], 'query': 'alien', 'side_off': 'video'}
    r = c.get('/api/video/library?kind=movies')
    assert r.status_code == 404 and r.get_json()['side_off'] == 'video'
    # never the music side's own
    assert 'side_off' not in (c.get('/api/profiles/me/features').get_json() or {})
    saved = sides._check
    sides.set_check(None)
    try:
        assert 'side_off' not in (c.get('/api/video/wishlist/counts').get_json() or {})
    finally:
        sides.set_check(saved)


def test_setup_run_again_can_still_save_the_video_side(db, video_off):
    """review M2: setup run again on a finished install, through the real
    saves: the wizard's settings save opens the gate, its video saves get
    through, completing closes it. no flag set by hand."""
    cm = web_server.config_manager
    was = cm.get('setup.completed', False)
    cm.set('setup.completed', True)
    c = _client(1)
    try:
        assert c.post('/api/video/scan', json={}).status_code == 409
        # the wizard's first save (onboarding/plan.ts buildSettingsPatch)
        r = c.post('/api/settings', json={'setup': {'in_progress': True}})
        assert r.status_code == 200, r.get_json()
        assert c.post('/api/video/scan', json={}).status_code != 409
        # and read it: setup's pages load the side's settings before it's on
        assert 'side_off' not in (c.get('/api/video/wishlist/counts').get_json() or {})
        # a run left open closes on its own after an hour
        cm.set('setup.rerun_at', web_server.time.time() - web_server.SETUP_RERUN_S - 5)
        assert c.post('/api/video/scan', json={}).status_code == 409
        c.post('/api/settings', json={'setup': {'in_progress': True}})
        assert c.post('/api/video/scan', json={}).status_code != 409
        # finishing closes it at once
        assert c.post('/api/setup/complete', json={}).status_code == 200
        assert c.post('/api/video/scan', json={}).status_code == 409
        # a member can't open it: settings are admin only
        member = next((p for p in video_off if not p.get('is_admin')), None)
        if member:
            _client(member['id']).post('/api/settings', json={'setup': {'in_progress': True}})
            assert c.post('/api/video/scan', json={}).status_code == 409
    finally:
        cm.set('setup.in_progress', False)
        cm.set('setup.rerun_at', 0)
        cm.set('setup.completed', was)


def test_the_apps_can_ask_which_sides_run(db, video_off):
    body = _client(1).get('/api/sides').get_json()
    assert body['success']
    s = body['sides']
    assert s['music']['label'] == 'Music' and s['music']['on'] is True
    assert s['video']['on'] is False and s['games']['on'] is True
    # an admin sees the workers too, so they can see nothing of it runs
    assert all(not w['running'] for w in s['video']['workers'])
    member = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    uf.save_admin_off(db, member, ['video'])
    mine = _client(member).get('/api/sides').get_json()['sides']
    assert 'workers' not in mine['video']


# ── music only (#2973) ───────────────────────────────────────────────────────

SWITCH = '/api/profiles/me/features/background'
ALL = ['video', 'audiobooks', 'podcasts', 'games']


@pytest.fixture
def member(db):
    """someone who uses every side"""
    pid = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    yield pid
    if uf.music_only(db):
        uf.set_music_only(db, False)
    db.delete_profile(pid)
    sides.forget()
    sides.apply()


def _features(pid):
    return _client(pid).get('/api/profiles/me/features').get_json()


def test_music_only_is_one_switch_whoever_still_uses_a_side(db, member):
    before = _features(1)['music_only']
    assert before['on'] is False and before['fixed'] is False and before['others'] >= 1
    assert 'music_only' not in _features(member)

    r = _client(1).post(SWITCH, json={'music_only': True})
    assert r.status_code == 200 and r.get_json()['music_only']['on'] is True
    assert sides.off_sides() == ALL
    mine = _features(member)
    assert mine['sides_off'] == ALL
    # gone from their menu and their own switches, though they never hid it
    assert mine['off'] == []
    assert {'games-dashboard', 'podcasts', 'audiobooks'} <= set(mine['hidden_pages'])
    assert 'video-dashboard' in _features(1)['hidden_pages']
    assert 'discover' not in mine['hidden_pages']
    assert not set(ALL) & set(mine['offered']) and 'discover' in mine['offered']
    # nothing of a side runs: its workers, its automations, its api
    sides.apply()
    assert not [w.name for s in ALL for w in sides.workers(s) if w.running and w.stop]
    for action in ('video_extto_fresh_refresh', 'games_seeding_sweep', 'video_import_lists'):
        assert uf.background_paused(db, uf.feature_for_automation({'action_type': action}))
    assert _client(1).post('/api/games/settings', json={}).status_code == 409

    r = _client(1).post(SWITCH, json={'music_only': False})
    assert r.get_json()['music_only']['on'] is False
    assert sides.off_sides() == [] and _features(member)['hidden_pages'] == []


def test_music_only_is_an_admins_switch(db, member):
    assert _client(member).post(SWITCH, json={'music_only': True}).status_code == 403
    assert not uf.music_only(db)


def test_switching_it_back_leaves_off_what_was_off_before(db, video_off, member):
    uf.save_admin_off(db, member, ['video'])
    c = _client(1)
    assert sides.off_sides() == ['video']
    c.post(SWITCH, json={'music_only': True})
    c.post(SWITCH, json={'music_only': True})        # twice is once
    assert sides.off_sides() == ALL
    c.post(SWITCH, json={'music_only': False})
    assert sides.off_sides() == ['video']


def test_one_side_back_on_leaves_the_others_off(db, member):
    c = _client(1)
    c.post(SWITCH, json={'music_only': True})
    try:
        r = c.post(SWITCH, json={'feature': 'podcasts', 'paused': False}).get_json()
        assert r['music_only']['on'] is False and r['background']['podcasts']['off'] is False
        assert sides.off_sides() == ['video', 'audiobooks', 'games']
        # music only again, and back: podcasts was the one that was on
        c.post(SWITCH, json={'music_only': True})
        c.post(SWITCH, json={'music_only': False})
        assert sides.off_sides() == ['video', 'audiobooks', 'games']
    finally:
        for side in ALL:
            uf.set_paused(db, side, False)


def test_an_admin_turns_one_side_off_for_everyone(db, member):
    """#3051: one switch per side, whoever still uses it"""
    c = _client(1)
    before = _features(1)['background']['games']
    assert before['off'] is False and before['others'] >= 1
    try:
        r = c.post(SWITCH, json={'side': 'games', 'on': False})
        assert r.status_code == 200
        assert r.get_json()['background']['games'] == {
            'paused': True, 'everyone_hid': False, 'off': True, 'others': 0}
        assert sides.off_sides() == ['games']
        mine = _features(member)
        # gone for them, and their own choice is still what it was
        assert mine['off'] == [] and 'games-dashboard' in mine['hidden_pages']
        assert 'games' not in mine['offered']
        assert _client(member).post('/api/games/settings', json={}).status_code in (403, 409)
        assert c.post('/api/games/settings', json={}).status_code == 409
        assert uf.background_paused(db, uf.feature_for_automation({'action_type': 'games_seeding_sweep'}))
        sides.apply()
        assert not [w.name for w in sides.workers('games') if w.running and w.stop]
        assert db.list_profile_audit(1, 0)[0]['action'] == 'side_turned_off'
    finally:
        c.post(SWITCH, json={'side': 'games', 'on': True})
    assert sides.off_sides() == [] and _features(member)['hidden_pages'] == []


def test_turned_on_again_it_shows_for_the_admin_who_did_it(db, member):
    """hiding it was how it used to go off: on again, they'd not see it"""
    c = _client(1)
    uf.save_off(db, 1, ['podcasts', 'stats'])
    uf.save_off(db, member, ['podcasts'])
    try:
        c.post(SWITCH, json={'side': 'podcasts', 'on': False})
        c.post(SWITCH, json={'side': 'podcasts', 'on': True})
        assert uf.load_off(db, 1) == ['stats']
        assert uf.load_off(db, member) == ['podcasts']      # their own business
        assert sides.off_sides() == []
    finally:
        uf.reset(db, 1)
        uf.set_paused(db, 'podcasts', False)


@pytest.mark.parametrize('body', [{'side': 'discover', 'on': False}, {'side': 'games'},
                                  {'side': 'games', 'on': 'no'}])
def test_only_a_side_and_a_yes_or_no(db, body):
    assert _client(1).post(SWITCH, json=body).status_code == 400
    assert sides.off_sides() == []


def test_a_member_cant_turn_a_side_off(db, member):
    assert _client(member).post(SWITCH, json={'side': 'games', 'on': False}).status_code == 403
    assert sides.off_sides() == []


def test_music_only_waits_out_free_up_space(db, member):
    c = _client(1)
    c.post(SWITCH, json={'music_only': True})
    sides.maintenance_job.set()
    try:
        r = c.post(SWITCH, json={'music_only': False})
        assert r.status_code == 409 and r.get_json()['busy'] is True
    finally:
        sides.maintenance_job.clear()
    assert uf.music_only(db)


@pytest.mark.parametrize('value', ['1', 'true', ' Yes '])
def test_the_server_can_be_set_to_music_only_from_outside(db, member, monkeypatch, value):
    kept = {k: db.get_metadata(k) for k in (uf._PAUSED_KEY, uf._LATCH_KEY)}
    monkeypatch.setenv('SOULSYNC_MUSIC_ONLY', value)
    sides.forget()
    assert sides.off_sides() == ALL
    c = _client(1)
    assert _features(1)['music_only'] == {'on': True, 'fixed': True, 'others': 0}
    # no switch here changes it, and the answers say why
    for body in ({'music_only': False}, {'feature': 'video', 'paused': False}, {'side': 'video', 'on': True}):
        r = c.post(SWITCH, json=body)
        assert r.status_code == 409 and r.get_json()['fixed'] is True
        assert 'SOULSYNC_MUSIC_ONLY' in r.get_json()['error']
    assert 'SOULSYNC_MUSIC_ONLY' in c.post('/api/video/scan', json={}).get_json()['error']
    # taken out again, everything is as it was
    monkeypatch.delenv('SOULSYNC_MUSIC_ONLY')
    sides.forget()
    assert sides.off_sides() == []
    assert {k: db.get_metadata(k) for k in kept} == kept


@pytest.fixture
def setup_flags():
    """setup run again: put back what finishing it writes"""
    cm = web_server.config_manager
    keys = {'setup.completed': False, 'setup.in_progress': False, 'setup.rerun_at': 0, 'setup.purposes': None}
    was = {k: cm.get(k, d) for k, d in keys.items()}
    cm.set('setup.completed', True)
    yield cm
    for k, v in was.items():
        cm.set(k, v)


def test_setup_run_again_turns_on_the_side_it_was_told_to_use(db, video_off, member, setup_flags):
    c = _client(1)
    # an answer without it leaves it off
    c.post('/api/setup/complete', json={'purposes': ['music', 'games']})
    assert sides.off_sides() == ['video']
    c.post(SWITCH, json={'music_only': True})
    c.post('/api/setup/complete', json={'purposes': ['music', 'youtube']})
    sides.forget()
    assert sides.off_sides() == ['audiobooks', 'podcasts', 'games']
    # and the admin sees it again, they had hidden it to turn it off
    assert 'video-dashboard' not in _features(1)['hidden_pages']
    for side in ALL:
        uf.set_paused(db, side, False)


def test_setup_leaves_a_server_set_to_music_only_alone(db, member, setup_flags, monkeypatch):
    monkeypatch.setenv('SOULSYNC_MUSIC_ONLY', '1')
    sides.forget()
    c = _client(1)
    # the page knows, so setup doesn't ask what it's for
    assert 'window.SOULSYNC_MUSIC_ONLY = true' in c.get('/').get_data(as_text=True)
    # while setup runs an off side answers anyway. never here
    c.post('/api/settings', json={'setup': {'in_progress': True}})
    assert c.post('/api/video/scan', json={}).status_code == 409
    import api.video
    opened = []
    kept = db.get_metadata(uf._PAUSED_KEY)
    with monkeypatch.context() as m:
        m.setattr(api.video, 'get_video_db', lambda: opened.append(1))
        assert c.post('/api/setup/complete', json={'purposes': ['music', 'video']}).status_code == 200
    assert opened == []
    assert db.get_metadata(uf._PAUSED_KEY) == kept
    assert sides.off_sides() == ALL
    monkeypatch.delenv('SOULSYNC_MUSIC_ONLY')
    sides.forget()
    assert 'window.SOULSYNC_MUSIC_ONLY = false' in c.get('/').get_data(as_text=True)


@pytest.mark.parametrize('value', ['', '0', 'false', 'no'])
def test_set_to_nothing_it_does_nothing(monkeypatch, value):
    monkeypatch.setenv('SOULSYNC_MUSIC_ONLY', value)
    assert sides.music_only_env() is False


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
    assert uf.feature_for_automation({'action_type': 'process_wishlist'}) == 'music'
    assert uf.feature_for_automation({'action_type': 'backup_database'}) is None


def test_every_side_worker_web_server_starts_is_registered():
    """what web_server starts for a side goes through core.sides, so an off
    side starts none of it and switching it starts or stops all of it"""
    names = {w.name for w in sides.workers()}
    for expected in ('video repair worker', 'skip markers', 'preview thumbnails',
                     'video download monitor', 'video import folder', 'video folder watch',
                     'games download monitor', 'audiobook download monitor'):
        assert expected in names, expected
    assert all(w.side in sides.SIDES for w in sides.workers())


def _record_chores(monkeypatch):
    """the two jobs a video turn-on runs, recorded instead of run"""
    import api.video
    import core.automation.migrate_repair_jobs as mig
    import core.video.notifications as notes
    calls = []
    fake_db = object()
    monkeypatch.setattr(api.video, 'get_video_db', lambda: fake_db)
    monkeypatch.setattr(notes, 'migrate_connections', lambda db: calls.append(('secrets', db)))
    monkeypatch.setattr(mig, 'ensure_repair_job_automations',
                        lambda engine, db, cfg, video_db=None: calls.append(('seed', video_db)) or {})
    if web_server.automation_engine is None:
        monkeypatch.setattr(web_server, 'automation_engine', object())
    return calls, fake_db


def test_the_video_turn_on_jobs_encrypt_secrets_and_seed_repair_automations(monkeypatch):
    calls, fake_db = _record_chores(monkeypatch)
    web_server._video_turn_on_chores()
    assert calls == [('secrets', fake_db), ('seed', fake_db)]


def test_a_failed_secret_migration_still_seeds(monkeypatch):
    calls, fake_db = _record_chores(monkeypatch)
    import core.video.notifications as notes

    def boom(db):
        raise RuntimeError('locked')
    monkeypatch.setattr(notes, 'migrate_connections', boom)
    web_server._video_turn_on_chores()
    assert calls == [('seed', fake_db)]


def test_turning_video_on_live_runs_its_turn_on_jobs(db, video_off, monkeypatch):
    calls, fake_db = _record_chores(monkeypatch)
    chores = next(w for w in sides.workers('video') if w.name == 'video turn-on chores')
    assert not chores.running        # off: nothing ran
    for p in video_off:
        uf.reset(db, p['id'])
    uf.set_paused(db, 'video', False)
    sides.forget()
    sides.apply()
    assert ('secrets', fake_db) in calls and ('seed', fake_db) in calls
    assert chores.running


def test_the_tv_and_phone_apps_can_read_which_sides_run():
    """a device token reaches only routes marked for devices: the roku and
    android apps read /api/sides to hide an off side's tabs"""
    from core.connect.device_access import PLAYBACK, device_access
    view = web_server.app.view_functions['sides_api.sides_state']
    assert device_access(view) == PLAYBACK
