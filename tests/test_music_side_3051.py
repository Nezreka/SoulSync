"""music turned off for the whole server (#3051): its workers and automations
stop, work sent to it is refused, and the other sides don't notice."""

from __future__ import annotations

import os
import re
import tempfile
import threading
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-music-side-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'music_side.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

from core import music_side, sides  # noqa: E402
from core import ui_features as uf  # noqa: E402
import core.video.download_monitor as _monitor  # noqa: E402

with _monitor._lock:   # see test_sides_routes_2783: the real one never starts here
    _monitor._started = True

web_server = pytest.importorskip('web_server')

SWITCH = '/api/profiles/me/features/background'
OFF = {'side': 'music', 'on': False}
ON = {'side': 'music', 'on': True}


def _client(pid=1):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s['profile_id'] = pid
    return c


@pytest.fixture
def db():
    return web_server.get_database()


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    """the switch nudges the real sides; here a test applies them itself"""
    monkeypatch.setattr(uf, '_nudge_sides', sides.forget)
    yield
    d = web_server.get_database()
    for side in sides.EXTRA_SIDES:
        uf.set_side(d, side, True)
    uf.set_side(d, 'music', True)
    sides.forget()


@pytest.fixture
def music_off(db):
    assert _client().post(SWITCH, json=OFF).status_code == 200
    assert sides.is_off('music')


# ── the switch ───────────────────────────────────────────────────────────────

def test_the_switch_turns_it_off_and_on_for_everyone(db):
    body = _client().post(SWITCH, json=OFF).get_json()
    assert body['success'] and body['background']['music']['off'] is True
    assert sides.off_sides() == ['music']
    assert _client().get('/api/sides').get_json()['sides']['music']['on'] is False
    body = _client().post(SWITCH, json=ON).get_json()
    assert body['background']['music']['off'] is False
    assert sides.off_sides() == []


def test_a_member_cant_flip_it(db):
    pid = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    try:
        assert _client(pid).post(SWITCH, json=OFF).status_code == 403
        assert not uf.music_off(db)
    finally:
        db.delete_profile(pid)


def test_one_part_always_stays_on(db):
    for side in ('video', 'audiobooks', 'podcasts'):
        uf.set_side(db, side, False)
    assert _client().post(SWITCH, json=OFF).status_code == 200
    r = _client().post(SWITCH, json={'side': 'games', 'on': False})
    assert r.status_code == 409 and r.get_json()['last'] is True
    assert not uf.side_off(db, 'games')
    # and however the last one goes off, music is back rather than nothing
    uf.set_paused(db, 'games', True)
    uf._set_latched(db, 'games', True)
    assert uf.side_off(db, 'games') and not uf.side_off(db, 'music')


def test_music_only_turns_music_on(db, music_off):
    r = _client().post(SWITCH, json={'music_only': True})
    assert r.status_code == 200
    assert sides.off_sides() == list(sides.EXTRA_SIDES)


def test_music_only_on_the_server_wins(db, music_off, monkeypatch):
    monkeypatch.setenv(sides.MUSIC_ONLY_ENV, '1')
    sides.forget()
    assert not sides.is_off('music')


def test_the_question_counts_who_listens(db):
    listens = db.create_profile(name=f'm_{os.urandom(3).hex()}', allowed_sides='both')
    before = uf.background_state(db, asking=1)['music']['others']
    watches = db.create_profile(name=f'm_{os.urandom(3).hex()}', allowed_sides='video')
    try:
        assert before >= 1
        assert uf.background_state(db, asking=1)['music']['others'] == before
    finally:
        db.delete_profile(listens)
        db.delete_profile(watches)


# ── what each profile sees ───────────────────────────────────────────────────

def test_the_music_pages_leave_the_menu_and_podcasts_keep_theirs(db, music_off):
    body = _client().get('/api/profiles/me/features').get_json()
    assert 'music' in body['sides_off']
    assert {'library', 'discover', 'sync', 'dashboard'} <= set(body['hidden_pages'])
    assert not {'podcasts', 'audiobooks', 'watchlist', 'active-downloads', 'settings'} & set(body['hidden_pages'])
    assert body['audio_menu'] is True


def test_the_audio_menu_goes_when_nothing_is_left_in_it(db, music_off):
    uf.set_side(db, 'podcasts', False)
    uf.set_side(db, 'audiobooks', False)
    sides.forget()
    assert _client().get('/api/profiles/me/features').get_json()['audio_menu'] is False


def test_a_member_isnt_offered_switches_for_music_parts(db, music_off):
    pid = db.create_profile(name=f'm_{os.urandom(3).hex()}', allowed_sides='both')
    try:
        body = _client(pid).get('/api/profiles/me/features').get_json()
        assert 'discover' not in body['offered'] and 'podcasts' in body['offered']
    finally:
        db.delete_profile(pid)


# ── work sent to it ──────────────────────────────────────────────────────────

MUSIC_WORK = ('/api/wishlist/process', '/api/watchlist/scan', '/api/database/update', '/api/search',
              '/api/v1/wishlist', '/api/user-playlists')


@pytest.mark.parametrize('path', MUSIC_WORK)
def test_music_work_is_refused(music_off, path):
    r = _client().post(path, json={})
    assert r.status_code == 409, r.get_data(as_text=True)[:200]
    assert r.get_json()['side_off'] == 'music'


def test_reads_still_answer(music_off):
    c = _client()
    assert c.get('/api/wishlist/count').status_code == 200
    assert c.get('/api/library/v2/enabled').status_code == 200


def test_only_music_routes_are_refused(music_off):
    """every write the app has: refused with music off is what asks for a
    music permission, plus the few named; nothing of another side's"""
    from core.permissions import declared_access
    refused, passed = set(), set()
    for rule in web_server.app.url_map.iter_rules():
        if not (rule.methods or set()) & {'POST', 'PUT', 'PATCH', 'DELETE'}:
            continue
        access = declared_access(web_server.app.view_functions[rule.endpoint])
        (refused if music_side.refuse('POST', rule.rule, access) else passed).add(rule.rule)
    assert len(refused) > 300
    for other in ('/api/video', '/api/games', '/api/podcasts', '/api/audiobooks', '/api/settings', '/api/profiles',
                  '/api/auth', '/api/chat', '/api/automations', '/api/database/backup', '/api/issues', '/api/live',
                  '/api/clients', '/api/download-clients', '/api/downloads', '/api/player/progress',
                  '/api/player/stream', '/api/player/cast-token', '/api/player/collections', '/seerr'):
        wrong = [p for p in refused if p == other or p.startswith(other + '/')]
        assert wrong == [], wrong
    assert '/api/database/update' in refused and '/api/database/update/stop' in passed
    assert '/api/downloads/cancel_task_v2' in passed


# ── its automations ──────────────────────────────────────────────────────────

def _registered_actions():
    folder = Path(web_server.__file__).resolve().parent / 'core' / 'automation' / 'handlers'
    text = '\n'.join(p.read_text(encoding='utf-8') for p in folder.glob('*.py'))
    return set(re.findall(r"register_action_handler\(\s*['\"]([a-z_0-9]+)['\"]", text))


def test_every_action_belongs_somewhere():
    """a new action is a side's, music's, or the server's: said, not guessed"""
    actions = _registered_actions()
    assert len(actions) > 30
    unsaid = [a for a in actions
              if uf.feature_for_automation({'action_type': a}) is None and a not in music_side.SHARED_ACTIONS]
    assert unsaid == []
    assert not music_side.ACTIONS & music_side.SHARED_ACTIONS


def test_its_automations_pause_and_the_servers_dont(db, music_off, monkeypatch):
    engine = web_server.automation_engine
    if engine is None:
        pytest.skip('no engine here')
    # it has the database of the test that started the server first
    monkeypatch.setattr(engine, 'db', db)
    assert engine.feature_paused({'action_type': 'process_wishlist'}) == 'music is off on this server'
    assert engine.feature_paused({'action_type': 'backup_database'}) is None
    assert engine.feature_paused({'action_type': 'video_scan_library'}) is None
    from api.automations import _of_sides_on
    rows = [{'action_type': a} for a in ('process_wishlist', 'backup_database', 'scan_watchlist_podcasts')]
    assert [r['action_type'] for r in _of_sides_on(rows)] == ['backup_database', 'scan_watchlist_podcasts']


# ── its workers ──────────────────────────────────────────────────────────────

class _Worker:
    def __init__(self):
        self.running, self.thread, self.starts = False, None, 0

    def start(self):
        self.running, self.starts = True, self.starts + 1

    def stop(self):
        self.running = False


@pytest.fixture
def registered():
    """a registration of this test's own, gone again after it"""
    before = list(sides._workers)
    yield
    sides._workers[:] = before


def _apply(only):
    """apply the switches to these workers alone: the app's own stay as they are"""
    everyone, sides._workers[:] = list(sides._workers), only
    try:
        sides.forget()
        sides.apply()
    finally:
        sides._workers[:] = everyone


def test_a_worker_stops_and_comes_back(db, registered):
    w = _Worker()
    w.start()
    mine = music_side.keep('test worker', lambda: w, lambda x: x.start())
    uf.set_side(db, 'music', False)
    _apply([mine])
    assert not w.running
    uf.set_side(db, 'music', True)
    _apply([mine])
    assert w.running and w.starts == 2
    _apply([mine])
    assert w.starts == 2


def test_one_that_was_off_on_its_own_stays_off(db, registered):
    w = _Worker()
    mine = music_side.keep('test worker', lambda: w, lambda x: x.start())
    _apply([mine])
    assert w.starts == 0
    uf.set_side(db, 'music', False)
    _apply([mine])
    uf.set_side(db, 'music', True)
    _apply([mine])
    assert w.starts == 0


def test_its_own_switch_still_counts(db, registered):
    w = _Worker()
    w.start()
    mine = music_side.keep('test worker', lambda: w, lambda x: x.start(), lambda: False)
    uf.set_side(db, 'music', False)
    _apply([mine])
    uf.set_side(db, 'music', True)
    _apply([mine])
    assert not w.running


def test_it_isnt_started_twice_while_the_old_one_finishes(db, registered, monkeypatch):
    monkeypatch.setattr(music_side, 'STILL_BUSY_S', 0.05)
    done = threading.Event()
    w = _Worker()
    w.start()
    w.thread = threading.Thread(target=done.wait, daemon=True)
    w.thread.start()
    mine = music_side.keep('test worker', lambda: w, lambda x: x.start())
    uf.set_side(db, 'music', False)
    _apply([mine])
    uf.set_side(db, 'music', True)
    _apply([mine])
    assert w.starts == 1 and 'still finishing' in mine.error
    done.set()
    w.thread.join(2)
    _apply([mine])
    assert w.starts == 2 and mine.error == ''


def test_nothing_of_music_starts_while_its_off(db, music_off):
    from core.library2 import migration_gate as gate
    w = _Worker()
    assert gate.defer_or_start(w, db) is False
    assert not w.running and w not in gate._deferred_workers


def test_one_held_for_the_upgrade_waits_on(db, monkeypatch):
    """turned off while a library upgrade held the workers back: they wait,
    and what isn't music's starts"""
    from core.library2 import migration_gate as gate
    monkeypatch.setattr(gate, 'WORKER_STAGGER_SECONDS', 0)
    upgrading = {'on': True}
    monkeypatch.setattr(gate, 'migration_required', lambda d: upgrading['on'])
    monkeypatch.setattr(gate, '_deferred_workers', [])
    monkeypatch.setattr(gate, '_deferred_callbacks', [])
    w, called = _Worker(), []
    gate.defer_or_start(w, db)
    gate.defer_or_call(lambda: called.append(1), db, 'notifications')
    uf.set_side(db, 'music', False)
    upgrading['on'] = False
    gate.start_deferred_workers(db)
    assert called == [1] and not w.running
    uf.set_side(db, 'music', True)
    gate.start_deferred_workers(db)
    assert w.running


def test_every_music_worker_is_in_the_list():
    """what comes through the music workers' gate is on the list the switch
    stops: a worker added there and not here would keep running"""
    listed = {id(get()) for get in web_server._music_workers().values()}
    assert {id(w) for w in web_server._enrichment_workers()} <= listed
    source = Path(web_server.__file__).read_text(encoding='utf-8')
    started = set(re.findall(r"^    defer_or_start\((\w+),", source, re.M)) - {'service'}
    text = source[source.index('def _music_workers'):source.index('def _keep_music_workers')]
    assert [name for name in started if name not in text] == []


# ── everywhere else ──────────────────────────────────────────────────────────

def test_the_ai_isnt_offered_music_tools(music_off):
    from api import mcp
    gone = mcp._side_tools_off()
    left = {t.path for t in mcp.TOOLS if not gone(t)}
    assert '/video/library' in left and '/downloads' in left and '/system/status' in left
    assert not any(p.startswith(('/library', '/wishlist', '/watchlist', '/search', '/request')) for p in left)


def test_health_and_the_task_list_stay_quiet(music_off):
    from core.help import health
    names = [c[0] for c in health._plan()]
    assert 'metadata' not in names and 'video' in names and 'disk' in names
    assert [f['id'] for f in health.check_workers()] == ['music.off']
    from core import tasks
    for source in tasks._MUSIC_SOURCES:
        assert [r for r in tasks._rows_of(source, 0.0) if r['state'] != 'running'] == []


def test_the_web_app_names_the_same_music_pages():
    root = Path(web_server.__file__).parent / 'webui'
    js = (root / 'static/profile-nav.js').read_text(encoding='utf-8')
    ts = (root / 'src/platform/features.ts').read_text(encoding='utf-8')
    names = lambda text: set(re.findall(r"'([a-z-]+)'", text))
    assert names(re.search(r"var MUSIC_PAGES = \[(.*?)\]", js, re.S).group(1)) == set(uf.MUSIC_PAGES)
    assert names(re.search(r"MUSIC_PAGES: .*?\(\[(.*?)\]\)", ts, re.S).group(1)) == set(uf.MUSIC_PAGES)


def test_music_has_no_space_to_free(music_off):
    c = _client()
    assert c.get('/api/sides/music/space').status_code == 404
    assert c.post('/api/sides/music/space', json={'items': ['database']}).status_code == 404
