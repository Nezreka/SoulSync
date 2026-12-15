"""GET /api/batch: the page shell's first GETs in one streamed request.

admins only. each url must answer exactly what the browser would have got
asking for it itself: same session, same gates, same refusals. the route only
runs the shell's own status GETs (SHELL_URLS, exactly, query and all), never
a write or another route, on a bounded pool, and answers "skipped" for what
it can't finish in time.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-batch-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'batch.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

import api.early_batch as eb  # noqa: E402
from api.early_batch import SHELL_URLS, allowed_url  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def client():
    return web_server.app.test_client()


@pytest.fixture
def member(client):
    pid = web_server.get_database().create_profile(name=f'b_{os.urandom(3).hex()}')
    with client.session_transaction() as sess:
        sess['profile_id'] = pid
    return pid


@pytest.fixture
def second_admin(client):
    pid = web_server.get_database().create_profile(name=f'a_{os.urandom(3).hex()}', is_admin=True)
    with client.session_transaction() as sess:
        sess['profile_id'] = pid
    return pid


def _lines(response):
    text = response.get_data(as_text=True)
    return {row['url']: row for row in (json.loads(line) for line in text.splitlines() if line)}


def _batch(client, *urls, **kw):
    return client.get('/api/batch', query_string=[('u', u) for u in urls], **kw)


def _wait_for_free_slots():
    deadline = time.monotonic() + 5
    while eb._slots._value < eb.WORKERS and time.monotonic() < deadline:
        time.sleep(0.02)
    return eb._slots._value


def _help_check_settled(client, timeout=20.0):
    """/api/help/status starts its background check on first ask and says
    refreshing until it ends: a batch and a direct call either side of the
    end answer differently (dev ci, dec 10). ask, then wait it out"""
    from core.help import health
    client.get('/api/help/status')
    deadline = time.monotonic() + timeout
    while health._bg_running.is_set() and time.monotonic() < deadline:
        time.sleep(0.05)


def test_each_url_answers_what_a_direct_get_answers(client):
    urls = ['/api/watchlist/count', '/api/auth/plex/available', '/api/help/status',
            '/api/notifications/history?limit=50']
    _help_check_settled(client)
    response = _batch(client, *urls)
    assert response.status_code == 200
    assert response.mimetype == 'application/x-ndjson'
    rows = _lines(response)
    assert set(rows) == set(urls)
    for url in urls:
        direct = client.get(url)
        assert rows[url]['status'] == direct.status_code
        assert rows[url]['headers']['content-type'] == direct.headers['Content-Type']
        assert json.loads(rows[url]['body']) == direct.get_json()


def test_a_member_is_refused_the_whole_batch(client, member):
    response = _batch(client, '/api/watchlist/count')
    assert response.status_code == 403
    assert b'"status"' not in response.get_data()


def test_the_session_is_the_callers(client, second_admin):
    rows = _lines(_batch(client, '/api/profiles/me/features'))
    direct = client.get('/api/profiles/me/features')
    assert rows['/api/profiles/me/features']['status'] == direct.status_code == 200
    assert json.loads(rows['/api/profiles/me/features']['body']) == direct.get_json()


def _with_config(monkeypatch, **overrides):
    real_get = web_server.config_manager.get
    monkeypatch.setattr(web_server.config_manager, 'get',
                        lambda k, d=None: overrides[k] if k in overrides else real_get(k, d))


def test_login_required_holds_the_batch_where_it_holds_a_direct_call(client, monkeypatch):
    _with_config(monkeypatch, **{'security.require_login': True})
    web_server._login_limiter.reset()
    with client.session_transaction() as sess:
        sess.clear()
    direct = client.get('/api/watchlist/count')
    batch = _batch(client, '/api/watchlist/count')
    assert direct.status_code == 401
    assert batch.status_code == 401
    assert b'"status"' not in batch.get_data()


def test_a_locked_launch_pin_holds_the_batch_too(client, monkeypatch):
    _with_config(monkeypatch, **{'security.require_login': False,
                                 'security.require_pin_on_launch': True})
    with client.session_transaction() as sess:
        sess.clear()
    direct = client.get('/api/watchlist/count')
    batch = _batch(client, '/api/watchlist/count')
    assert direct.status_code == 401
    assert batch.status_code == 401
    assert b'"status"' not in batch.get_data()


@pytest.mark.parametrize('url', [
    '/api/batch',
    '/api/settings',
    '/api/setup/status',
    '/status',
    '/api/notifications/history',            # the shell's url has its query
    '/api/notifications/history?limit=5000',  # and only that query
    '/api/watchlist/count?x=1',
    '/api/watchlist/count/../../settings',
    '/api/watchlist%2fcount',
    '/static/early-data.js',
    '/',
    'http://evil.example/api/watchlist/count',
    '//evil.example/api/watchlist/count',
    '',
    None,
])
def test_only_the_shells_exact_urls_run(url):
    assert allowed_url(url) is False


def test_skipped_urls_get_no_line_and_a_url_runs_once(client, monkeypatch):
    calls = []
    real = eb.run_one
    monkeypatch.setattr(eb, 'run_one',
                        lambda app, environ, url: calls.append(url) or real(app, environ, url))
    rows = _lines(_batch(client, '/api/batch', '/', '/api/settings', '/api/watchlist/count',
                         '/api/watchlist/count', '/api/notifications/history?limit=9'))
    assert set(rows) == {'/api/watchlist/count'}
    assert calls == ['/api/watchlist/count']


def test_the_shell_asks_the_batch_for_exactly_what_it_runs():
    # webui/static/early-data.js SHELL and SHELL_URLS are one list in two
    # places: a url only on the page would never be answered here
    source = (ROOT / 'webui' / 'static' / 'early-data.js').read_text(encoding='utf-8')
    block = re.search(r'var SHELL = \[(.*?)\];', source, re.S).group(1)
    urls = re.findall(r"'([^']+)'", block)
    assert len(urls) == len(set(urls)) >= 20
    assert set(urls) == set(SHELL_URLS)


def test_only_gets_run(client, monkeypatch):
    seen = []
    real = web_server.app.wsgi_app

    def spy(environ, start_response):
        seen.append((environ['REQUEST_METHOD'], environ['PATH_INFO'], environ.get('CONTENT_LENGTH')))
        return real(environ, start_response)

    monkeypatch.setattr(web_server.app, 'wsgi_app', spy)
    _batch(client, '/api/watchlist/count')
    subs = [s for s in seen if s[1] != '/api/batch']
    assert subs == [('GET', '/api/watchlist/count', '0')]


def test_writes_are_refused_by_the_route_itself(client):
    assert client.post('/api/batch', query_string={'u': '/api/watchlist/count'}).status_code == 405


def test_no_urls_is_an_empty_stream(client):
    response = client.get('/api/batch')
    assert response.status_code == 200 and response.get_data() == b''


def test_a_url_that_fails_is_skipped_and_the_rest_still_answer(client, monkeypatch):
    real = eb.run_one
    monkeypatch.setattr(eb, 'run_one', lambda app, environ, url: (
        eb.skipped(url) if url == '/api/weather' else real(app, environ, url)))
    rows = _lines(_batch(client, '/api/weather', '/api/watchlist/count'))
    assert rows['/api/weather'] == {'url': '/api/weather', 'status': 0, 'skipped': True}
    assert rows['/api/watchlist/count']['status'] == 200


def test_compression_never_wraps_a_line(client):
    rows = _lines(_batch(client, '/api/watchlist/count', headers={'Accept-Encoding': 'gzip, br'}))
    json.loads(rows['/api/watchlist/count']['body'])


def _hang(release):
    def run_one(app, environ, url):
        release.wait(30)
        return {'url': url, 'status': 200, 'headers': {}, 'body': '{}'}
    return run_one


def test_a_hung_url_is_answered_skipped_at_the_deadline(client, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(eb, 'run_one', _hang(release))
    monkeypatch.setattr(eb, 'DEADLINE_S', 0.3)
    try:
        started = time.monotonic()
        rows = _lines(_batch(client, '/api/weather'))
        assert time.monotonic() - started < 5
        assert rows['/api/weather'] == {'url': '/api/weather', 'status': 0, 'skipped': True}
    finally:
        release.set()
    # the thread gives its slot back once the call ends
    assert _wait_for_free_slots() == eb.WORKERS


def test_hung_batches_never_grow_the_threads_and_the_rest_are_skipped(client, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(eb, 'run_one', _hang(release))
    monkeypatch.setattr(eb, 'DEADLINE_S', 0.2)
    urls = sorted(SHELL_URLS)[:8]
    try:
        for _ in range(4):
            rows = _lines(_batch(client, *urls))
            assert set(rows) == set(urls)
            assert all(row['status'] == 0 and row.get('skipped') for row in rows.values())
        # four batches of eight hung urls: still at most the pool's threads
        live = [t for t in threading.enumerate() if t.name.startswith('early-batch')]
        assert len(live) <= eb.WORKERS
        # every slot is held by a hung call, so a fifth batch runs nothing
        calls = []
        monkeypatch.setattr(eb, 'run_one', lambda app, environ, url: calls.append(url))
        rows = _lines(_batch(client, '/api/watchlist/count'))
        assert calls == []
        assert rows['/api/watchlist/count']['skipped'] is True
    finally:
        release.set()
    assert _wait_for_free_slots() == eb.WORKERS


def test_the_page_starts_its_early_calls_before_any_stylesheet(client):
    # early-data.js is inlined at the top of <head>: a script placed after a
    # stylesheet waits for it, which is the wait this exists to skip
    html = client.get('/').get_data(as_text=True)
    early = html.find('window.SoulSyncEarlyData')
    assert early != -1, 'early-data.js is not inlined'
    assert early < html.find('rel="stylesheet"')
    assert html.find('window.SOULSYNC_BOOT_PROFILE =') < early
    assert html.find('window.SOULSYNC_PROFILE_GATE =') < early


def test_the_boot_profile_carries_the_permissions_early_data_checks(client, member):
    from core.security.session_profile import EARLY_DATA_PERMISSIONS
    html = client.get('/').get_data(as_text=True)
    boot = json.loads(re.search(r'window\.SOULSYNC_BOOT_PROFILE = (.*);', html).group(1))
    assert boot['id'] == member
    assert set(boot['can']) == set(EARLY_DATA_PERMISSIONS)
    assert all(isinstance(v, bool) for v in boot['can'].values())
    # every permission early-data.js names is one the page is told about
    source = (ROOT / 'webui' / 'static' / 'early-data.js').read_text(encoding='utf-8')
    block = re.search(r'var NEEDS = \{(.*?)\};', source, re.S).group(1)
    named = {perm for alt in re.findall(r"\['([^']+)'\]", block) for perm in alt.split('|')}
    assert named and named <= set(EARLY_DATA_PERMISSIONS)


def test_early_data_needs_match_the_routes_requires():
    # each route early-data.js names in NEEDS requires what NEEDS says
    from core.permissions import declared_access
    source = (ROOT / 'webui' / 'static' / 'early-data.js').read_text(encoding='utf-8')
    block = re.search(r'var NEEDS = \{(.*?)\};', source, re.S).group(1)
    needs = dict(re.findall(r"'(/api/[^']+)': \['([^']+)'\]", block))
    adapter = web_server.app.url_map.bind('localhost')
    for path, need in needs.items():
        endpoint, _ = adapter.match(path, method='GET')
        access = declared_access(web_server.app.view_functions[endpoint])
        assert access and access[0] in ('perm', 'perm_any'), (path, access)
        declared = access[1] if isinstance(access[1], str) else '|'.join(access[1])
        assert set(declared.split('|')) == set(need.split('|')), (path, declared, need)


def test_the_web_tests_check_the_gate_against_the_servers_rules():
    # webui/src/test/early-data.test.ts reads this copy; when the server's
    # rules move, write it again from client_gate_rules()
    from core.security.session_profile import client_gate_rules
    copy = json.loads((ROOT / 'webui' / 'src' / 'test' / 'gate-rules.json').read_text(encoding='utf-8'))
    assert copy == json.loads(json.dumps(client_gate_rules()))
