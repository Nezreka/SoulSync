"""Settings > System > Tasks (core/tasks.py, api/system_tasks.py): every
background worker with its state, what it's on, its last run and whether it
looks stuck against its own normal, and the controls it already has."""

from __future__ import annotations

import inspect
import threading
import time

import pytest
from flask import Flask

from core import outage, tasks
from core.item_clock import ItemClock, item_timing


# ── the item clock ──

class Worker:
    current_item = ItemClock()

    def __init__(self):
        self.running = True
        self.paused = False
        self.thread = None
        self.current_item = None


def test_item_clock_times_items(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, 'time', lambda: now[0])
    w = Worker()
    assert item_timing(w)['since'] is None
    w.current_item = {'type': 'artist', 'name': 'A'}
    assert item_timing(w)['since'] == 1000.0
    now[0] = 1004.0
    w.current_item = {'type': 'artist', 'name': 'A'}   # same item: same clock
    assert item_timing(w)['since'] == 1000.0
    now[0] = 1010.0
    w.current_item = None
    t = item_timing(w)
    assert t['since'] is None and t['last_done_at'] == 1010.0 and t['avg_seconds'] == 10.0
    assert w.current_item is None


def test_item_clock_reads_none_on_a_bare_instance():
    w = Worker.__new__(Worker)
    assert w.current_item is None


@pytest.mark.parametrize('module_name,cls_name', [
    ('core.musicbrainz_worker', 'MusicBrainzWorker'), ('core.spotify_worker', 'SpotifyWorker'),
    ('core.itunes_worker', 'iTunesWorker'), ('core.deezer_worker', 'DeezerWorker'),
    ('core.tidal_worker', 'TidalWorker'), ('core.qobuz_worker', 'QobuzWorker'),
    ('core.lastfm_worker', 'LastFMWorker'), ('core.genius_worker', 'GeniusWorker'),
    ('core.audiodb_worker', 'AudioDBWorker'), ('core.discogs_worker', 'DiscogsWorker'),
    ('core.amazon_worker', 'AmazonWorker'), ('core.jiosaavn_worker', 'JioSaavnWorker'),
    ('core.similar_artists_worker', 'SimilarArtistsWorker'),
    ('core.bandcamp_worker', 'BandcampWorker'), ('core.soulid_worker', 'SoulIDWorker'),
    ('core.video.enrichment.worker', 'VideoEnrichmentWorker'),
    ('core.video.enrichment.backfill', 'VideoBackfillWorker'),
])
def test_every_queue_worker_has_the_clock(module_name, cls_name):
    import importlib
    cls = getattr(importlib.import_module(module_name), cls_name)
    assert isinstance(cls.__dict__.get('current_item'), ItemClock)


# ── stuck ──

def test_item_stuck_against_its_own_normal():
    now = 100_000.0
    assert not tasks.item_stuck(now - 500, None, now)          # under the floor
    assert tasks.item_stuck(now - 700, None, now)              # over it
    assert not tasks.item_stuck(now - 700, 60.0, now)          # a slow worker: 20 x 60s
    assert tasks.item_stuck(now - 1300, 60.0, now)


def test_run_stuck_against_its_last_run():
    now = 100_000.0
    assert not tasks.run_stuck(now - 1000, 100, now)           # floor 30 min
    assert tasks.run_stuck(now - 2000, 100, now)
    assert not tasks.run_stuck(now - 7000, 3000, now)          # 3 x its last
    assert tasks.run_stuck(now - 9100, 3000, now)
    assert not tasks.run_stuck(now - 5 * 3600, None, now)      # no normal: 6 h
    assert tasks.run_stuck(now - 7 * 3600, None, now)


# ── the rows ──

@pytest.fixture
def getters():
    saved = dict(tasks._getters)
    tasks._getters.clear()
    yield tasks._getters
    tasks._getters.clear()
    tasks._getters.update(saved)


def _service(worker):
    from core.enrichment.services import EnrichmentService
    return EnrichmentService(id='deezer', display_name='Deezer', worker_getter=lambda: worker)


@pytest.fixture
def one_enrichment(monkeypatch):
    holder = {}
    monkeypatch.setattr('core.enrichment.services.all_services',
                        lambda: [_service(holder.get('w'))])
    return holder


def _row(payload, task_id):
    return next(r for r in payload['tasks'] if r['id'] == task_id)


def test_enrichment_states(getters, one_enrichment):
    w = Worker()
    one_enrichment['w'] = w
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['state'] == 'idle'
    assert row['controls'] == [{'label': 'Pause', 'method': 'POST', 'url': '/api/enrichment/deezer/pause'}]
    w.current_item = {'type': 'album', 'name': 'OK Computer'}
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['state'] == 'running' and row['detail'] == 'album: OK Computer'
    w.paused = True
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['state'] == 'paused'
    assert row['controls'][0]['url'] == '/api/enrichment/deezer/resume'


def test_enrichment_failed_when_its_thread_died(getters, one_enrichment):
    w = Worker()
    w.thread = threading.Thread(target=lambda: None)
    w.thread.start()
    w.thread.join()
    one_enrichment['w'] = w
    assert _row(tasks.collect(), 'enrichment:deezer')['state'] == 'failed'


def test_enrichment_not_started(getters, one_enrichment):
    one_enrichment['w'] = None
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['state'] == 'failed' and row['controls'] == []


def test_enrichment_stuck_on_one_item(getters, one_enrichment):
    w = Worker()
    one_enrichment['w'] = w
    w.current_item = {'type': 'artist', 'name': 'Slow'}
    w.__dict__['_item_clock_since'] = time.time() - 3600
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['stuck'] is True and row['running_for'] >= 3599


def test_enrichment_waiting_on_a_paused_service(getters, one_enrichment):
    one_enrichment['w'] = Worker()
    outage.get('deezer').trip('could not connect')
    row = _row(tasks.collect(), 'enrichment:deezer')
    assert row['state'] == 'paused'
    assert row['waiting_on']['service'] == 'deezer'
    assert row['detail'] == 'waiting for Deezer'


class Repair:
    def __init__(self):
        self.enabled = True
        self.running = True
        self.thread = None
        self._current_job_id = None
        self._current_job_name = None
        self._current_job_started = None
        self._current_progress = {}
        self.last = None

    def _get_last_run(self, job_id):
        return self.last


def test_repair_running_job_with_stop_and_stuck(getters, monkeypatch):
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    r = Repair()
    getters['repair_worker'] = lambda: r
    r._current_job_id = 'dead_file_cleaner'
    r._current_job_name = 'Dead files'
    r._current_job_started = time.time() - 4000
    r._current_progress = {'scanned': 5, 'total': 10}
    r.last = {'finished_at': '2026-12-01 10:00:00', 'duration_seconds': 600}
    row = _row(tasks.collect(), 'repair')
    assert row['state'] == 'running'
    assert row['detail'] == 'Dead files (5 of 10)'
    assert row['normal_seconds'] == 600
    assert row['stuck'] is True   # 4000s against a 600s last run
    assert row['controls'] == [{'label': 'Stop', 'method': 'POST',
                                'url': '/api/repair/jobs/dead_file_cleaner/stop'}]
    r.last = {'finished_at': '2026-12-01 10:00:00', 'duration_seconds': 3600}
    assert _row(tasks.collect(), 'repair')['stuck'] is False


def test_repair_off_offers_resume(getters, monkeypatch):
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    r = Repair()
    r.enabled = False
    getters['repair_worker'] = lambda: r
    row = _row(tasks.collect(), 'repair')
    assert row['state'] == 'paused' and row['controls'][0]['url'] == '/api/repair/resume'


def test_running_automation_against_its_history(getters, monkeypatch):
    from core.automation import progress
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    started = time.time() - 7200

    class Db:
        def get_automation_run_history(self, aid, limit=5):
            return {'history': [{'status': 'completed', 'duration_seconds': 60},
                                {'status': 'completed', 'duration_seconds': 120},
                                {'status': 'error', 'duration_seconds': 5}]}

    getters['database'] = lambda: Db()
    from datetime import datetime, timezone
    monkeypatch.setattr(progress, 'get_running_progress', lambda: {
        '7': {'status': 'running', 'automation_name': 'Nightly sync', 'phase': 'Syncing',
              'current_item': 'Mix 1',
              'started_at': datetime.fromtimestamp(started, timezone.utc).isoformat()},
        '8': {'status': 'finished', 'automation_name': 'Done one'},
    })
    payload = tasks.collect()
    row = _row(payload, 'automation:7')
    assert row['detail'] == 'Syncing: Mix 1'
    assert row['normal_seconds'] == 90
    assert row['stuck'] is True
    assert not any(r['id'] == 'automation:8' for r in payload['tasks'])


def test_database_update_heartbeat(getters, monkeypatch):
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    state = {'status': 'running', 'phase': 'Reading artists', 'processed': 1, 'total': 4,
             'last_progress_at': time.time()}
    getters['db_update_state'] = lambda: state
    row = _row(tasks.collect(), 'database-update')
    assert row['state'] == 'running' and not row['stuck']
    assert row['controls'][0]['url'] == '/api/database/update/stop'
    state['last_progress_at'] = time.time() - 1000
    assert _row(tasks.collect(), 'database-update')['stuck'] is True


def test_stuck_watchlist_flag_offers_clear(getters, monkeypatch):
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    old = time.time() - 2000
    getters['flags'] = lambda: {'wishlist': {'active': False},
                                'watchlist': {'active': True, 'since': old, 'alive_at': old}}
    payload = tasks.collect()
    row = _row(payload, 'watchlist')
    assert row['stuck'] is True
    assert row['controls'] == [{'label': 'Clear stuck', 'method': 'POST',
                                'url': '/api/system/tasks/clear-stuck'}]
    assert _row(payload, 'wishlist')['controls'] == []


def test_a_broken_source_leaves_the_rest(getters, monkeypatch):
    def boom():
        raise RuntimeError('nope')

    monkeypatch.setattr('core.enrichment.services.all_services', boom)
    getters['db_update_state'] = lambda: {'status': 'idle'}
    payload = tasks.collect()
    assert any(r['id'] == 'database-update' for r in payload['tasks'])
    assert {s['service'] for s in payload['services']} >= {'musicbrainz', 'deezer'}


# ── a side that's off for the whole server (#2973) ──

@pytest.fixture
def video_rows(getters, monkeypatch):
    """the movies & tv rows alone, one idle and one at work"""
    from core import sides
    saved = sides._check
    rows = {'idle': tasks._row(id='video-scan', label='Video library scan', side='video',
                               group='Library', state='idle'),
            'running': tasks._row(id='video-repair', label='Video maintenance', side='video',
                                  group='Maintenance', state='running')}
    asked = []

    def scan(now):
        asked.append('scan')
        return [rows['idle'], rows['running']]

    monkeypatch.setattr(tasks, '_SOURCES', (scan,))
    monkeypatch.setattr(tasks, '_VIDEO_MODULES', {scan: 'core.sides'})
    yield {'asked': asked, 'scan': scan}
    sides.set_check(saved)


def _ids():
    return [r['id'] for r in tasks.collect()['tasks']]


def test_a_side_thats_off_has_no_idle_rows(video_rows):
    from core import sides
    assert _ids() == ['video-scan', 'video-repair']
    sides.set_check(lambda side: side == 'video')
    # what is still finishing its last run is told, nothing else
    assert _ids() == ['video-repair']
    sides.set_check(lambda side: side == 'games')
    assert _ids() == ['video-scan', 'video-repair']


def test_looking_at_the_tasks_never_loads_an_off_side(video_rows, monkeypatch):
    from core import sides
    sides.set_check(lambda side: True)
    monkeypatch.setattr(tasks, '_VIDEO_MODULES', {video_rows['scan']: 'core.video.never_loaded'})
    assert _ids() == [] and video_rows['asked'] == []


def test_every_video_source_names_the_module_it_reads():
    for source in tasks._SOURCES:
        body = inspect.getsource(source)
        module = tasks._VIDEO_MODULES.get(source)
        assert (module is not None) == ("side='video'" in body), source.__name__
        if module:
            package, name = module.rsplit('.', 1)
            assert f'from {package} import {name}' in body or f'from {module} import' in body, module


def test_analysis_child_status(monkeypatch):
    from core.sample import isolated

    class Child:
        pid = 4242

        def poll(self):
            return None

    monkeypatch.setattr(isolated, '_CHILD', Child())
    monkeypatch.setattr(isolated, '_BUSY', ('song.flac', time.time() - 5))
    st = isolated.status()
    assert st['alive'] and st['pid'] == 4242 and st['current'] == 'song.flac'
    rows = tasks._analysis_child(time.time())
    assert rows[0]['state'] == 'running' and rows[0]['detail'] == 'song.flac'


def test_analysis_status_never_waits_on_the_lock():
    from core.sample import isolated
    src = inspect.getsource(isolated.status)
    assert '_LOCK' not in src.split('"""')[-1]


# ── the routes ──

@pytest.fixture
def client(monkeypatch):
    from api import system_tasks
    app = Flask(__name__)
    app.secret_key = 'x'
    app.register_blueprint(system_tasks.create_blueprint())
    monkeypatch.setattr('core.profile_context.is_admin_request', lambda: True)
    return app.test_client()


def test_tasks_route(client, getters, monkeypatch):
    monkeypatch.setattr('core.enrichment.services.all_services', lambda: [])
    body = client.get('/api/system/tasks').get_json()
    assert body['success'] is True
    assert isinstance(body['tasks'], list) and body['services']


def test_resume_route(client):
    outage.get('musicbrainz').trip('could not connect')
    res = client.post('/api/rate-monitor/outages/musicbrainz/resume')
    assert res.status_code == 200
    assert res.get_json()['resumed'] is True
    assert outage.get('musicbrainz').snapshot()['paused'] is False
    assert client.post('/api/rate-monitor/outages/nope/resume').status_code == 404


def test_outages_route(client):
    outage.get('lastfm').trip('timed out')
    body = client.get('/api/rate-monitor/outages').get_json()
    lastfm = next(s for s in body['services'] if s['service'] == 'lastfm')
    assert lastfm['paused'] and lastfm['reason'] == 'timed out'


def test_clear_stuck_route(client):
    from api import system_tasks
    calls = []
    system_tasks._recover_stuck = lambda: calls.append(1) or True
    try:
        body = client.post('/api/system/tasks/clear-stuck').get_json()
    finally:
        system_tasks._recover_stuck = None
    assert body == {'success': True, 'cleared': True} and calls == [1]


@pytest.mark.parametrize('method,path', [
    ('get', '/api/system/tasks'),
    ('post', '/api/system/tasks/clear-stuck'),
    ('get', '/api/rate-monitor/outages'),
    ('post', '/api/rate-monitor/outages/musicbrainz/resume'),
])
def test_routes_are_admin_only(client, monkeypatch, method, path):
    monkeypatch.setattr('core.profile_context.is_admin_request', lambda: False)
    outage.get('musicbrainz').trip('could not connect')
    assert getattr(client, method)(path).status_code == 403
    assert outage.get('musicbrainz').snapshot()['paused'] is True


def test_web_server_wires_the_tasks_blueprint():
    import pathlib
    src = pathlib.Path('web_server.py').read_text(encoding='utf-8')
    assert 'app.register_blueprint(_create_tasks_blueprint())' in src
    assert 'recover_stuck=lambda: check_and_recover_stuck_flags(),' in src
    # the rate monitor carries every breaker
    assert "payload['outages'] = _outages" in src
