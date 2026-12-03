"""GET /api/batch: the page shell's first GETs in one streamed request.

each url must answer exactly what the browser would have got asking for it
itself: same session, same gates, same refusals. the route only runs the
shell's own status GETs (SHELL_PATHS), never a write or another route.
"""

from __future__ import annotations

import json
import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-batch-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'batch.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from api.early_batch import MAX_URLS, SHELL_PATHS, allowed_url  # noqa: E402


@pytest.fixture
def client():
    return web_server.app.test_client()


@pytest.fixture
def member(client):
    pid = web_server.get_database().create_profile(name=f'b_{os.urandom(3).hex()}')
    with client.session_transaction() as sess:
        sess['profile_id'] = pid
    return pid


def _lines(response):
    text = response.get_data(as_text=True)
    return {row['url']: row for row in (json.loads(line) for line in text.splitlines() if line)}


def test_each_url_answers_what_a_direct_get_answers(client):
    urls = ['/api/watchlist/count', '/api/auth/plex/available', '/api/help/status']
    response = client.get('/api/batch', query_string=[('u', u) for u in urls])
    assert response.status_code == 200
    assert response.mimetype == 'application/x-ndjson'
    rows = _lines(response)
    assert set(rows) == set(urls)
    for url in urls:
        direct = client.get(url)
        assert rows[url]['status'] == direct.status_code
        assert rows[url]['type'].startswith('application/json')
        assert json.loads(rows[url]['body']) == direct.get_json()


def test_a_query_string_reaches_the_route(client):
    rows = _lines(client.get('/api/batch', query_string={'u': '/api/notifications/history?limit=3'}))
    direct = client.get('/api/notifications/history?limit=3')
    assert json.loads(rows['/api/notifications/history?limit=3']['body']) == direct.get_json()
    assert rows['/api/notifications/history?limit=3']['status'] == 200


def test_a_member_gets_the_refusals_a_direct_get_gets(client, member):
    # admin only, both ways round
    rows = _lines(client.get('/api/batch', query_string=[('u', '/api/server-activity'), ('u', '/api/watchlist/count')]))
    assert rows['/api/server-activity']['status'] == client.get('/api/server-activity').status_code == 403
    assert rows['/api/watchlist/count']['status'] == 200


def test_the_session_is_the_callers(client, member):
    rows = _lines(client.get('/api/batch', query_string={'u': '/api/profiles/me/permissions'}))
    direct = client.get('/api/profiles/me/permissions')
    assert rows['/api/profiles/me/permissions']['status'] == direct.status_code == 200
    assert json.loads(rows['/api/profiles/me/permissions']['body']) == direct.get_json()


def test_a_session_with_no_profile_gets_what_a_direct_call_gets(client):
    # whatever the session gates say to a browser nobody signed in to, the
    # batch is held at the same door (the outer request passes them first)
    with client.session_transaction() as sess:
        sess.clear()
    direct = client.get('/api/watchlist/count')
    batch = client.get('/api/batch', query_string={'u': '/api/watchlist/count'})
    if direct.status_code in (401, 403):
        assert batch.status_code == direct.status_code
    else:
        assert _lines(batch)['/api/watchlist/count']['status'] == direct.status_code


@pytest.mark.parametrize('url', [
    '/api/batch',
    '/api/settings',
    '/api/setup/status',
    '/status',
    '/api/watchlist/count/../../settings',
    '/api/watchlist%2fcount',
    '/api/batch?u=/status',
    '/static/early-data.js',
    '/',
    'http://evil.example/api/x',
    '//evil.example/api/x',
    '/api//settings',
    '/api/../static/x',
    '/api/%2e%2e/static/x',
    '/api/a\\b',
    '/api/x#y',
    '/api/x\n',
    '/api/' + 'x' * 600,
    '',
    None,
])
def test_urls_outside_the_api_are_never_run(url):
    assert allowed_url(url) is False


def test_skipped_urls_get_no_line(client):
    rows = _lines(client.get('/api/batch', query_string=[
        ('u', '/api/batch'), ('u', '/'), ('u', '/api/settings'), ('u', '/api/watchlist/count')]))
    assert set(rows) == {'/api/watchlist/count'}


def test_the_shell_asks_the_batch_for_nothing_it_refuses():
    # webui/static/early-data.js SHELL must stay inside SHELL_PATHS, or its
    # urls quietly fall back to one request each
    import re
    from pathlib import Path
    source = (Path(__file__).resolve().parents[1] / 'webui' / 'static' / 'early-data.js').read_text(encoding='utf-8')
    block = re.search(r'var SHELL = \[(.*?)\];', source, re.S).group(1)
    urls = re.findall(r"'([^']+)'", block)
    assert len(urls) >= 20
    assert all(allowed_url(u) for u in urls), [u for u in urls if not allowed_url(u)]
    assert {u.split('?')[0] for u in urls} == set(SHELL_PATHS)


def test_only_gets_run(client, monkeypatch):
    seen = []
    real = web_server.app.wsgi_app

    def spy(environ, start_response):
        seen.append((environ['REQUEST_METHOD'], environ['PATH_INFO'], environ.get('CONTENT_LENGTH')))
        return real(environ, start_response)

    monkeypatch.setattr(web_server.app, 'wsgi_app', spy)
    client.get('/api/batch', query_string={'u': '/api/watchlist/count'})
    subs = [s for s in seen if s[1] != '/api/batch']
    assert subs == [('GET', '/api/watchlist/count', '0')]


def test_writes_are_refused_by_the_route_itself(client):
    assert client.post('/api/batch', query_string={'u': '/api/watchlist/count'}).status_code == 405


def test_too_many_urls_is_a_400(client):
    urls = [f'/api/watchlist/count?n={i}' for i in range(MAX_URLS + 1)]
    assert client.get('/api/batch', query_string=[('u', u) for u in urls]).status_code == 400


def test_no_urls_is_an_empty_stream(client):
    response = client.get('/api/batch')
    assert response.status_code == 200 and response.get_data() == b''


def test_a_failing_url_does_not_sink_the_rest(client, monkeypatch):
    import api.early_batch as eb
    real = eb.run_one
    monkeypatch.setattr(eb, 'run_one', lambda app, environ, url: (
        {'url': url, 'status': 0} if url == '/api/weather' else real(app, environ, url)))
    rows = _lines(client.get('/api/batch', query_string=[('u', '/api/weather'), ('u', '/api/watchlist/count')]))
    assert rows['/api/weather']['status'] == 0
    assert rows['/api/watchlist/count']['status'] == 200


def test_compression_never_wraps_a_line(client):
    rows = _lines(client.get('/api/batch', query_string={'u': '/api/watchlist/count'},
                             headers={'Accept-Encoding': 'gzip, br'}))
    json.loads(rows['/api/watchlist/count']['body'])


def test_the_page_starts_its_early_calls_before_any_stylesheet(client):
    # early-data.js is inlined at the top of <head>: a script placed after a
    # stylesheet waits for it, which is the wait this exists to skip
    html = client.get('/').get_data(as_text=True)
    early = html.find('window.SoulSyncEarlyData')
    assert early != -1, 'early-data.js is not inlined'
    assert early < html.find('rel="stylesheet"')
    assert html.find('window.SOULSYNC_BOOT_PROFILE =') < early
    assert html.find('window.SOULSYNC_PROFILE_GATE =') < early
