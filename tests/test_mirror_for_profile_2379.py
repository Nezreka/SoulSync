"""#2379: an admin (session or admin-scope api key) may make and read a
mirrored playlist for another profile; nobody else may.

POST /api/mirror-playlist takes profile_id in the body or X-Profile-Id, and
GET /api/mirrored-playlists (+ /list) take ?profile_id or X-Profile-Id. a
member always gets their own. the shared helper (api.helpers
acting_profile_id) now counts an admin-scope key as an admin with Require
login on too; the podcast and audiobook routes ride the same helper, so they
are pinned here as well, and the music watchlist (which doesn't) is pinned to
ignore a member's header.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from uuid import uuid4

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-mirror-2379-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'mirror2379.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

from api import auth  # noqa: E402

web_server = pytest.importorskip('web_server')


def _hash(raw):
    return hashlib.sha256(raw.encode()).hexdigest()


ADMIN_RAW, READ_RAW = 'sk_test-2379-admin', 'sk_test-2379-read'
ADMIN = {'X-API-Key': ADMIN_RAW}
READ = {'X-API-Key': READ_RAW}
KEYS = [
    {'id': 'a2379', 'key_hash': _hash(ADMIN_RAW), 'label': 'frontend', 'scope': 'admin'},
    {'id': 'r2379', 'key_hash': _hash(READ_RAW), 'label': 'dash', 'scope': 'read'},
]


def _config(monkeypatch, *, login=False):
    store = [dict(k) for k in KEYS]
    real_get = web_server.config_manager.get

    def fake_get(name, default=None):
        if name == 'api_keys':
            return store
        if name == 'security.require_login':
            return login
        return real_get(name, default)

    monkeypatch.setattr(web_server.config_manager, 'get', fake_get)
    monkeypatch.setattr(web_server.config_manager, 'set', lambda *a, **k: None)
    now = auth.datetime.now(auth.timezone.utc)
    with auth._usage_lock:
        auth._last_persisted_usage.update({k['key_hash']: now for k in KEYS})


@pytest.fixture
def keys(monkeypatch):
    _config(monkeypatch, login=False)
    yield
    with auth._usage_lock:
        auth._last_persisted_usage.clear()


@pytest.fixture
def login_mode(monkeypatch):
    _config(monkeypatch, login=True)
    yield
    with auth._usage_lock:
        auth._last_persisted_usage.clear()


def _db():
    return web_server.get_database()


def _new_profile(prefix):
    return _db().create_profile(name=f'{prefix}_{uuid4().hex[:8]}')


@pytest.fixture
def member():
    pid = _new_profile('m2379')
    yield pid
    _db().delete_profile(pid)


@pytest.fixture
def second_member():
    pid = _new_profile('m2379b')
    yield pid
    _db().delete_profile(pid)


def _client(pid=None, **extra):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        if pid is not None:
            s['profile_id'] = pid
            s['login_authenticated'] = True
        s.update(extra)
    return c


def _body(source_id, **extra):
    return {
        'source': 'spotify',
        'source_playlist_id': source_id,
        'name': f'mirror {source_id}',
        'tracks': [{'track_name': 't1', 'artist_name': 'a', 'source_track_id': '1'}],
        **extra,
    }


def _owner(playlist_id):
    return int(_db().get_mirrored_playlist(playlist_id)['profile_id'])


def _sid():
    return f'sp-2379-{uuid4().hex[:10]}'


def _refused_for_scope(resp):
    try:
        code = json.loads(resp.data)['error']['code']
    except (ValueError, KeyError, TypeError):
        return False
    return resp.status_code == 403 and code == 'INSUFFICIENT_SCOPE'


def _mirror_ids(resp):
    return {p['id'] for p in resp.get_json()}


def _list_ids(resp):
    return {p['id'] for p in resp.get_json()['playlists']}


# ── creating for another profile ─────────────────────────────────────────────

def test_admin_session_creates_for_a_named_profile(keys, member):
    r = _client(1).post('/api/mirror-playlist', json=_body(_sid(), profile_id=member))
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member


def test_admin_session_with_nothing_named_keeps_its_own(keys):
    r = _client(1).post('/api/mirror-playlist', json=_body(_sid()))
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == 1


@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_admin_key_creates_for_a_named_profile(request, mode, member):
    """with Require login on the key has no session; it still counts as admin"""
    request.getfixturevalue(mode)
    c = _client()
    r = c.post('/api/mirror-playlist', json=_body(_sid(), profile_id=member), headers=ADMIN)
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member

    r = c.post('/api/mirror-playlist', json=_body(_sid()),
               headers={**ADMIN, 'X-Profile-Id': str(member)})
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member

    # nothing named: profile 1, as before
    r = c.post('/api/mirror-playlist', json=_body(_sid()), headers=ADMIN)
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == 1


@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_member_always_gets_their_own(request, mode, member, second_member):
    request.getfixturevalue(mode)
    c = _client(member)
    r = c.post('/api/mirror-playlist', json=_body(_sid(), profile_id=second_member))
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member

    r = c.post('/api/mirror-playlist', json=_body(_sid()),
               headers={'X-Profile-Id': str(second_member)})
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member

    # junk from a member is ignored, never an error: it's their own either way
    r = c.post('/api/mirror-playlist', json=_body(_sid(), profile_id='abc'))
    assert r.status_code == 200, r.get_json()
    assert _owner(r.get_json()['playlist_id']) == member


def test_read_key_cannot_create_or_read(keys, member):
    c = _client()
    assert _refused_for_scope(
        c.post('/api/mirror-playlist', json=_body(_sid(), profile_id=member), headers=READ))
    assert _refused_for_scope(
        c.get(f'/api/mirrored-playlists?profile_id={member}', headers=READ))
    assert _refused_for_scope(
        c.get(f'/api/mirrored-playlists/list?profile_id={member}', headers=READ))


def test_signed_out_in_login_mode_cannot_create(login_mode, member):
    c = _client()
    r = c.post('/api/mirror-playlist', json=_body(_sid(), profile_id=member))
    assert r.status_code in (401, 403)


@pytest.mark.parametrize('bad', ['abc', '0', '-2', 0, -3, True, 1.5, '2.5', [2]])
def test_admin_naming_a_non_integer_profile_is_a_400(keys, bad):
    sid = _sid()
    r = _client(1).post('/api/mirror-playlist', json=_body(sid, profile_id=bad))
    assert r.status_code == 400, r.get_json()
    assert r.get_json()['success'] is False
    assert _db().get_mirrored_playlist_by_source('spotify', sid, 1) is None


def test_admin_key_bad_header_is_a_400(keys):
    r = _client().post('/api/mirror-playlist', json=_body(_sid()),
                       headers={**ADMIN, 'X-Profile-Id': 'two'})
    assert r.status_code == 400


def test_admin_naming_an_unknown_profile_is_a_404(keys):
    sid = _sid()
    r = _client().post('/api/mirror-playlist', json=_body(sid, profile_id=987654), headers=ADMIN)
    assert r.status_code == 404, r.get_json()
    assert _db().get_mirrored_playlist_by_source('spotify', sid, 987654) is None
    assert _db().get_mirrored_playlist_by_source('spotify', sid, 1) is None


def test_admin_naming_a_turned_off_profile_is_a_400(keys, member):
    _db().update_profile(member, disabled=1)
    sid = _sid()
    r = _client(1).post('/api/mirror-playlist', json=_body(sid, profile_id=member))
    assert r.status_code == 400, r.get_json()
    assert _db().get_mirrored_playlist_by_source('spotify', sid, member) is None


def test_admin_naming_the_guest_is_a_400(keys, member):
    from core import guest
    with _db()._get_connection() as conn:
        guest.ensure_column(conn.cursor())
        conn.execute("UPDATE profiles SET is_guest = 1 WHERE id = ?", (member,))
        conn.commit()
    guest.forget()
    try:
        sid = _sid()
        r = _client(1).post('/api/mirror-playlist', json=_body(sid, profile_id=member))
        assert r.status_code == 400, r.get_json()
        assert _db().get_mirrored_playlist_by_source('spotify', sid, member) is None
    finally:
        with _db()._get_connection() as conn:
            conn.execute("UPDATE profiles SET is_guest = 0 WHERE id = ?", (member,))
            conn.commit()
        guest.forget()


# ── reading another profile's mirrors ────────────────────────────────────────

@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_admin_key_reads_a_named_profiles_mirrors(request, mode, member):
    request.getfixturevalue(mode)
    c = _client()
    theirs = c.post('/api/mirror-playlist', json=_body(_sid(), profile_id=member),
                    headers=ADMIN).get_json()['playlist_id']
    mine = c.post('/api/mirror-playlist', json=_body(_sid()), headers=ADMIN).get_json()['playlist_id']

    for path in (f'/api/mirrored-playlists?profile_id={member}', '/api/mirrored-playlists'):
        hdrs = ADMIN if '?' in path else {**ADMIN, 'X-Profile-Id': str(member)}
        got = _mirror_ids(c.get(path, headers=hdrs))
        assert theirs in got and mine not in got, path
    got = _list_ids(c.get(f'/api/mirrored-playlists/list?profile_id={member}', headers=ADMIN))
    assert theirs in got and mine not in got

    own = _mirror_ids(c.get('/api/mirrored-playlists', headers=ADMIN))
    assert mine in own and theirs not in own


def test_member_reads_only_their_own(keys, member, second_member):
    theirs = _client(1).post('/api/mirror-playlist',
                             json=_body(_sid(), profile_id=second_member)).get_json()['playlist_id']
    c = _client(member)
    mine = c.post('/api/mirror-playlist', json=_body(_sid())).get_json()['playlist_id']
    for resp in (c.get(f'/api/mirrored-playlists?profile_id={second_member}'),
                 c.get('/api/mirrored-playlists', headers={'X-Profile-Id': str(second_member)})):
        got = _mirror_ids(resp)
        assert mine in got and theirs not in got
    got = _list_ids(c.get(f'/api/mirrored-playlists/list?profile_id={second_member}'))
    assert mine in got and theirs not in got


def test_admin_read_of_unknown_or_junk_profile_is_refused(keys):
    c = _client(1)
    assert c.get('/api/mirrored-playlists?profile_id=987654').status_code == 404
    assert c.get('/api/mirrored-playlists?profile_id=abc').status_code == 400
    assert c.get('/api/mirrored-playlists/list?profile_id=987654').status_code == 404


# ── the shared helper, and the other routes that use it ──────────────────────

def _ctx(path, headers=None):
    return web_server.app.test_request_context(path, headers=headers or {})


def test_helper_admin_key_counts_as_admin_in_login_mode(login_mode, member):
    from flask import g, request
    from api.helpers import acting_profile_id, may_name_profile
    with _ctx('/api/podcasts/watchlist', {**ADMIN, 'X-Profile-Id': str(member)}):
        auth.apply_api_key_request_context()
        assert may_name_profile(request) is True
        assert acting_profile_id(request) == member
        assert acting_profile_id(request, str(member)) == member
        assert g.profile_id == 1


def test_helper_read_key_outside_v1_never_names_a_profile(login_mode, member):
    from flask import request
    from api.helpers import acting_profile_id, may_name_profile
    with _ctx('/api/podcasts/watchlist', {**READ, 'X-Profile-Id': str(member)}):
        auth.apply_api_key_request_context()
        assert may_name_profile(request) is False
        assert acting_profile_id(request, str(member)) == 1


def test_helper_read_key_on_v1_unchanged(login_mode, member):
    """the /api/v1 exemption predates #2379 and stays exactly as it was"""
    from flask import request
    from api.helpers import acting_profile_id
    with _ctx('/api/v1/podcasts', {**READ, 'X-Profile-Id': str(member)}):
        auth.apply_api_key_request_context()
        assert acting_profile_id(request) == member


@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_helper_member_with_any_key_like_header_stays_own(request, mode, member, second_member):
    """a member session that sends a wrong key or a header gets nothing extra"""
    request.getfixturevalue(mode)
    from flask import g
    from flask import request as freq
    from api.helpers import acting_profile_id, may_name_profile
    with _ctx('/api/podcasts/watchlist', {'X-API-Key': 'sk_not-a-key',
                                          'X-Profile-Id': str(second_member)}):
        assert auth.apply_api_key_request_context() is False
        g.profile_id = member
        g.is_admin = False
        assert may_name_profile(freq) is False
        assert acting_profile_id(freq, second_member) == member


def _follow_podcast(pid):
    url = f'https://example.invalid/feed-{uuid4().hex[:8]}.xml'
    assert _db().add_watchlist_podcast(url, f'pod {url}', profile_id=pid)
    return url


def _podcast_urls(resp):
    return {p['feed_url'] for p in resp.get_json()['podcasts']}


def test_podcast_watchlist_admin_key_reads_named_profile_in_login_mode(login_mode, member):
    theirs = _follow_podcast(member)
    mine = _follow_podcast(1)
    c = _client()
    got = _podcast_urls(c.get(f'/api/podcasts/watchlist?profile_id={member}', headers=ADMIN))
    assert theirs in got and mine not in got
    got = _podcast_urls(c.get('/api/podcasts/watchlist', headers={**ADMIN, 'X-Profile-Id': str(member)}))
    assert theirs in got and mine not in got


@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_podcast_watchlist_member_reads_only_own(request, mode, member, second_member):
    request.getfixturevalue(mode)
    theirs = _follow_podcast(second_member)
    mine = _follow_podcast(member)
    c = _client(member)
    for resp in (c.get(f'/api/podcasts/watchlist?profile_id={second_member}'),
                 c.get('/api/podcasts/watchlist', headers={'X-Profile-Id': str(second_member)})):
        got = _podcast_urls(resp)
        assert mine in got and theirs not in got


def test_podcast_watchlist_read_key_is_refused(keys, member):
    assert _refused_for_scope(
        _client().get(f'/api/podcasts/watchlist?profile_id={member}', headers=READ))


@pytest.mark.parametrize('mode', ['keys', 'login_mode'])
def test_music_watchlist_ignores_a_members_header(request, mode, member, second_member):
    """the music watchlist doesn't use the helper; a member naming someone
    else still reads their own list"""
    request.getfixturevalue(mode)
    tag = uuid4().hex[:8]
    assert _db().add_artist_to_watchlist(f'theirs-{tag}', f'Theirs {tag}', profile_id=second_member)
    assert _db().add_artist_to_watchlist(f'mine-{tag}', f'Mine {tag}', profile_id=member)
    c = _client(member)
    for resp in (c.get(f'/api/watchlist/artists?profile_id={second_member}'),
                 c.get('/api/watchlist/artists', headers={'X-Profile-Id': str(second_member)})):
        body = resp.get_json()
        names = {a.get('artist_name') for a in body.get('artists', [])}
        assert f'Mine {tag}' in names and f'Theirs {tag}' not in names, body
