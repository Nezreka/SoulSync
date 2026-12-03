"""per-profile api keys (core/security/profile_keys.py, web_server._profile_key_gate).

a key acts as the profile that made it, held to its scope and never above
that profile's rights, at creation and on every request. the guards are
proved to bite: a scope above the profile, a member's admin key, another
profile named in a header, a key in the url, /api/v1 for a member key, a
write with a read key, an ask with a playback key, a turned-off profile.
"""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-pkeys-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 'k.db'))
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.connect.device_access import PLAYBACK, device_access  # noqa: E402
from core.security import devices, oidc_only, profile_keys as PK, session_epoch  # noqa: E402
from tests import auth_upgrades_fixtures as F  # noqa: E402

GATE_CODES = {'api_key_invalid', 'api_key_scope', 'api_key_above_profile', 'api_key_in_url',
              'page_not_allowed'}
READ_ROUTE = '/api/player/progress'            # GET, a paired-app route
WRITE_ROUTE = '/api/player/progress/lookup'    # POST, a paired-app route
ASK_ROUTE = '/api/player/music/request-track'  # POST, asks for something


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    devices._reset_for_tests()
    session_epoch._reset_for_tests()
    PK._reset_for_tests()
    monkeypatch.delenv(oidc_only.OVERRIDE_ENV, raising=False)
    oidc_only.reload_override_for_tests()
    snap = F.snapshot(web_server)
    yield
    F.restore(web_server, snap)


@pytest.fixture
def client():
    return web_server.app.test_client()


def _db():
    return web_server.get_database()


def _key(pid, scope):
    raw, row = PK.create(_db(), pid, 'test', scope)
    return raw, row


def _gate_code(resp):
    body = resp.get_json(silent=True) or {}
    return body.get('error') if body.get('error') in GATE_CODES else None


def _h(raw, **extra):
    return {'X-API-Key': raw, **extra}


# -- what a profile may hold --

def test_a_member_may_hold_member_scopes_but_never_admin():
    pid = F.member(web_server)
    scopes = PK.scopes_for(_db(), _db().get_profile(pid))
    assert PK.READ in scopes and PK.PLAYBACK in scopes
    assert PK.ADMIN not in scopes


def test_an_admin_may_hold_every_scope():
    assert PK.scopes_for(_db(), _db().get_profile(1)) == list(PK.SCOPES)


def test_the_guest_and_a_turned_off_member_hold_nothing():
    off = F.member(web_server, disabled=1)
    assert PK.scopes_for(_db(), _db().get_profile(off)) == []
    assert PK.scopes_for(_db(), {'id': 99, 'is_guest': True}) == []


def test_only_the_hash_is_stored():
    pid = F.member(web_server)
    raw, row = _key(pid, PK.READ)
    assert raw.startswith('spk_')
    with _db()._get_connection() as conn:
        stored = [tuple(r) for r in conn.execute('SELECT * FROM profile_api_keys').fetchall()]
    assert all(raw not in [str(v) for v in r] for r in stored)
    assert PK.find(_db(), raw)['id'] == row['id']


# -- making one through the app --

def test_a_member_cannot_make_keys_until_the_admin_allows_it(client, monkeypatch):
    pid = F.member(web_server)
    F.signed_in(client, web_server, pid, fresh=True)
    F.patch_config(monkeypatch, web_server, security__profile_api_keys=False)
    r = client.post('/api/profiles/me/api-keys', json={'scope': 'read'})
    assert r.status_code == 403
    F.patch_config(monkeypatch, web_server, security__profile_api_keys=True)
    r = client.post('/api/profiles/me/api-keys', json={'scope': 'read', 'label': 'mine'})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()['key'].startswith('spk_')
    # shown once: the list never has it
    keys = client.get('/api/profiles/me/api-keys').get_json()['keys']
    assert keys and 'key' not in keys[0] and keys[0]['scope'] == 'read'


def test_a_member_asking_for_an_admin_key_is_refused(client, monkeypatch):
    pid = F.member(web_server)
    F.signed_in(client, web_server, pid, fresh=True)
    F.patch_config(monkeypatch, web_server, security__profile_api_keys=True)
    r = client.post('/api/profiles/me/api-keys', json={'scope': 'admin'})
    assert r.status_code == 403 and r.get_json()['code'] == 'api_key_above_profile'
    with _db()._get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM profile_api_keys WHERE profile_id = ?', (pid,)).fetchone()[0] == 0


def test_making_a_key_asks_you_to_confirm_it_is_you(client, monkeypatch):
    _db().set_profile_password(1, 'adminpw1')
    F.signed_in(client, web_server, 1)
    r = client.post('/api/profiles/me/api-keys', json={'scope': 'read'})
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'


def test_a_key_cannot_make_keys(client):
    raw, _ = _key(1, PK.ADMIN)
    r = client.post('/api/profiles/me/api-keys', json={'scope': 'read'}, headers=_h(raw))
    assert r.status_code in (401, 403)
    with _db()._get_connection() as conn:
        assert conn.execute('SELECT COUNT(*) FROM profile_api_keys').fetchone()[0] == 1


def test_you_revoke_only_your_own(client):
    a = F.member(web_server)
    b = F.member(web_server)
    _, row = _key(b, PK.READ)
    F.signed_in(client, web_server, a)
    assert client.delete(f"/api/profiles/me/api-keys/{row['id']}").status_code == 404
    assert PK.list_for(_db(), b)


# -- using one --

def test_a_read_key_reads_as_its_profile(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    r = client.get(READ_ROUTE, headers=_h(raw))
    assert _gate_code(r) is None, r.get_json()


def test_a_read_key_cannot_write(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    r = client.post(WRITE_ROUTE, json={}, headers=_h(raw))
    assert r.status_code == 403 and _gate_code(r) == 'api_key_scope'


def test_a_playback_key_plays_but_cannot_ask(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.PLAYBACK)
    assert _gate_code(client.post(WRITE_ROUTE, json={}, headers=_h(raw))) is None
    r = client.post(ASK_ROUTE, json={}, headers=_h(raw))
    assert r.status_code == 403 and _gate_code(r) == 'api_key_scope'


def test_a_requests_key_may_ask(client):
    pid = F.member(web_server)
    if PK.REQUESTS not in PK.scopes_for(_db(), _db().get_profile(pid)):
        pytest.skip('a fresh member here may not ask')
    raw, _ = _key(pid, PK.REQUESTS)
    assert _gate_code(client.post(ASK_ROUTE, json={}, headers=_h(raw))) is None


def test_a_member_key_gets_nothing_outside_the_app_routes(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.REQUESTS)
    for path in ('/api/v1/system/status', '/api/settings', '/api/profiles', '/api/v1/api-keys'):
        r = client.get(path, headers=_h(raw))
        assert r.status_code == 403, (path, r.status_code, r.get_json())


def test_an_admin_profiles_admin_key_is_that_admin(client):
    raw, _ = _key(1, PK.ADMIN)
    r = client.get('/api/v1/system/status', headers=_h(raw))
    assert r.status_code == 200, r.get_json()
    r = client.get('/api/settings', headers=_h(raw))
    assert r.status_code == 200


def test_a_member_key_never_names_another_profile(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    r = client.get(READ_ROUTE, headers=_h(raw, **{'X-Profile-Id': '1'}))
    assert r.status_code == 403
    r = client.get(READ_ROUTE + '?profile_id=1', headers=_h(raw))
    assert r.status_code == 403
    # its own id is fine
    assert _gate_code(client.get(READ_ROUTE, headers=_h(raw, **{'X-Profile-Id': str(pid)}))) is None


def test_a_key_in_the_address_is_refused(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    r = client.get(READ_ROUTE + '?api_key=' + raw)
    assert r.status_code == 400 and r.get_json()['error'] == 'api_key_in_url'


def test_an_unknown_or_revoked_key_is_refused(client):
    pid = F.member(web_server)
    raw, row = _key(pid, PK.READ)
    assert client.get(READ_ROUTE, headers=_h('spk_' + 'x' * 40)).status_code == 401
    assert PK.revoke(_db(), pid, row['id'])
    r = client.get(READ_ROUTE, headers=_h(raw))
    assert r.status_code == 401 and r.get_json()['error'] == 'api_key_invalid'


def test_a_key_stops_when_its_profile_is_turned_off(client):
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    _db().update_profile(pid, disabled=1)
    assert client.get(READ_ROUTE, headers=_h(raw)).status_code == 401


def test_an_admin_key_stops_when_its_profile_stops_being_an_admin(client):
    pid = F.member(web_server, is_admin=1)
    raw, _ = _key(pid, PK.ADMIN)
    assert client.get('/api/v1/system/status', headers=_h(raw)).status_code == 200
    _db().update_profile(pid, is_admin=0)
    r = client.get('/api/v1/system/status', headers=_h(raw))
    assert r.status_code == 403 and r.get_json()['error'] == 'api_key_above_profile'


def test_deleting_the_profile_deletes_its_keys():
    pid = F.member(web_server)
    raw, _ = _key(pid, PK.READ)
    assert _db().delete_profile(pid)
    assert PK.find(_db(), raw) is None


def test_a_key_cannot_do_step_up_actions(client):
    raw, _ = _key(1, PK.ADMIN)
    r = client.post('/api/v1/api-keys-internal/generate', json={}, headers=_h(raw))
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_unavailable'


def test_an_admin_key_from_settings_still_works(client):
    from api import key_store
    raw, record = key_store.create_key(web_server.config_manager, 'old', 'admin')
    try:
        assert client.get('/api/v1/system/status', headers={'X-API-Key': raw}).status_code == 200
    finally:
        key_store.revoke_key(web_server.config_manager, record['id'])


# -- the tripwire: a new asking route can't slip into playback --

def test_every_app_route_that_asks_is_classified():
    seen = []
    for rule in web_server.app.url_map.iter_rules():
        view = web_server.app.view_functions.get(rule.endpoint)
        if device_access(view) != PLAYBACK:
            continue
        text = rule.rule.lower()
        if 'request' not in text and 'wish' not in text:
            continue
        for method in rule.methods - {'HEAD', 'OPTIONS'}:
            pair = (method, rule.rule)
            seen.append(pair)
            assert pair in PK.ASKS or pair in PK.NOT_ASKS, f'{pair} asks? list it in ASKS or NOT_ASKS'
    assert seen


def test_the_decision_on_its_own():
    member = {'id': 7}
    row = {'scope': PK.READ}
    allowed = [PK.READ, PK.PLAYBACK]
    assert PK.decide(row, member, allowed, PLAYBACK, 'GET', '/api/player/x', '/api/player/x')[0] == PK.OK
    assert PK.decide(row, member, allowed, None, 'GET', '/api/library/x', '/api/library/x')[0] == 403
    assert PK.decide(row, member, allowed, PLAYBACK, 'GET', '/rest/ping', '/rest/<path:name>')[0] == 403
    assert PK.decide({'scope': 'root'}, member, allowed, PLAYBACK, 'GET', '/a', '/a')[0] == 403
    assert PK.decide({'scope': PK.ADMIN}, member, allowed, PLAYBACK, 'GET', '/a', '/a')[1] == 'api_key_above_profile'
    assert PK.decide(None, member, allowed, PLAYBACK, 'GET', '/a', '/a')[0] == 401
