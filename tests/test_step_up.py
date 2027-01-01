"""step-up: confirm it's you before the big stuff (core/security/step_up.py).

every gated route answers 403 reauth_required until the session proves it
with the password (or pin, or a fresh oidc sign-in) within the window, and
the proof expires. a profile with nothing to prove with isn't asked. a
per-profile key is refused, an admin key from settings isn't asked.
"""

from __future__ import annotations

import os
import tempfile
import time

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-stepup-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 's.db'))
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.security import devices, oidc_only, session_epoch, step_up  # noqa: E402
from tests import auth_upgrades_fixtures as F  # noqa: E402

GEN = '/api/v1/api-keys-internal/generate'


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    devices._reset_for_tests()
    session_epoch._reset_for_tests()
    monkeypatch.delenv(oidc_only.OVERRIDE_ENV, raising=False)
    oidc_only.reload_override_for_tests()
    import api.login as login_api
    login_api.reauth_limiter.reset()
    snap = F.snapshot(web_server)
    keys_before = list(web_server.config_manager.get('api_keys', []) or [])
    yield
    F.restore(web_server, snap)
    web_server.config_manager.set('api_keys', keys_before)
    devices._reset_for_tests()
    session_epoch._reset_for_tests()


@pytest.fixture
def client():
    return web_server.app.test_client()


def _admin_with_password(client, *, fresh=False):
    db = web_server.get_database()
    db.set_profile_password(1, 'adminpw1')
    F.signed_in(client, web_server, 1, fresh=fresh)


# -- the pure decision --

class _Db:
    def __init__(self, profile, oidc=False):
        self.profile = profile
        self.oidc = oidc

    def get_profile(self, pid, raise_errors=False):
        return self.profile

    def profile_sign_in_methods(self, pid):
        return {'password': bool(self.profile.get('has_password')), 'plex': False, 'oidc': self.oidc}


class _Cfg:
    def __init__(self, **values):
        self.values = {'security.step_up_minutes': 15, **values}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _decide(profile, sess, *, cfg=None, oidc=False, now=None, **kw):
    with web_server.app.test_request_context('/'):
        out = step_up.refusal(db=_Db(profile, oidc), config_manager=cfg or _Cfg(), sess=sess,
                              profile_id=profile['id'] if profile else None, now=now, **kw)
        if out is None:
            return None
        resp, status = out
        return status, resp.get_json()


def test_a_profile_with_nothing_to_prove_with_is_not_asked():
    assert _decide({'id': 5}, {}) is None


def test_a_password_profile_is_asked_and_offered_the_password():
    status, body = _decide({'id': 5, 'has_password': True, 'has_pin': True}, {})
    assert status == 403 and body['error'] == 'reauth_required'
    # a password beats a pin: the 4 digits are never offered next to it
    assert body['reauth']['methods'] == ['password']


def test_a_pin_only_profile_is_offered_the_pin():
    status, body = _decide({'id': 5, 'has_pin': True}, {})
    assert body['reauth']['methods'] == ['pin']


def test_a_fresh_proof_passes_and_an_old_one_does_not():
    now = time.time()
    prof = {'id': 5, 'has_password': True}
    assert _decide(prof, {'reauth_at': now - 60, 'reauth_pid': 5}, now=now) is None
    status, _ = _decide(prof, {'reauth_at': now - 16 * 60, 'reauth_pid': 5}, now=now)
    assert status == 403
    # the window is the setting
    assert _decide(prof, {'reauth_at': now - 16 * 60, 'reauth_pid': 5}, now=now,
                   cfg=_Cfg(**{'security.step_up_minutes': 30})) is None


def test_a_proof_for_another_profile_does_not_count():
    status, _ = _decide({'id': 5, 'has_password': True}, {'reauth_at': time.time(), 'reauth_pid': 6})
    assert status == 403


def test_a_proof_from_the_future_does_not_count():
    now = time.time()
    status, _ = _decide({'id': 5, 'has_password': True}, {'reauth_at': now + 3600, 'reauth_pid': 5}, now=now)
    assert status == 403


def test_a_profile_key_is_refused_even_with_nothing_to_prove():
    status, body = _decide({'id': 5}, {}, profile_key=True)
    assert status == 403 and body['error'] == 'reauth_unavailable'


def test_an_admin_key_from_settings_is_not_asked():
    assert _decide({'id': 1, 'has_password': True}, {}, admin_key=True) is None


def test_oidc_only_never_takes_the_password():
    cfg = _Cfg(**{'security.oidc_only': True, 'security.require_login': True})
    status, body = _decide({'id': 5, 'has_password': True}, {}, cfg=cfg)
    # no oidc link and oidc only: nothing it may prove with, so refused
    assert status == 403 and body['error'] == 'reauth_unavailable'


def test_the_window_is_held_to_one_to_sixty_minutes():
    assert step_up.window_minutes(lambda k, d=None: 0) == 1
    assert step_up.window_minutes(lambda k, d=None: 999) == 60
    assert step_up.window_minutes(lambda k, d=None: 'junk') == step_up.DEFAULT_MINUTES
    assert step_up.window_minutes(None) == 15


# -- the wiring: every route that has to ask, asks --

GATED = [
    ('POST', '/api/v1/api-keys-internal/generate'),
    ('POST', '/api/v1/api-keys'),
    ('POST', '/api/profiles/me/api-keys'),
    ('GET', '/api/database/backups/<filename>/download'),
    ('GET', '/api/database/encryption-key/download'),
    ('POST', '/api/database/backups/<filename>/restore'),
    ('POST', '/api/database/companions/<name>/restore'),
    ('POST', '/api/video/backups/restore'),
    ('GET', '/api/video/backups/<name>/download'),
    ('DELETE', '/api/profiles/<int:profile_id>'),
    ('DELETE', '/api/v1/profiles/<int:profile_id>'),
    ('POST', '/api/profiles/invites'),
    ('POST', '/api/devices/codes'),
    ('POST', '/api/devices/link/<claim_id>/approve'),
    ('POST', '/api/devices/music-apps'),
    ('POST', '/api/profiles/<int:profile_id>/set-pin'),
    ('POST', '/api/profiles/<int:profile_id>/set-password'),
    ('POST', '/api/profiles/<int:profile_id>/set-recovery'),
    ('PUT', '/api/profiles/<int:profile_id>/proxy-user'),
    ('GET', '/api/profiles/me/oidc-connect/start'),
    ('POST', '/api/profiles/me/plex-connect/start'),
]


@pytest.mark.parametrize('method,rule', GATED)
def test_every_sensitive_route_is_marked(method, rule):
    found = [r for r in web_server.app.url_map.iter_rules() if r.rule == rule and method in r.methods]
    assert found, f'{method} {rule} is not a route any more'
    view = web_server.app.view_functions[found[0].endpoint]
    assert step_up.requires_step_up(view), f'{method} {rule} does not ask you to confirm it is you'


# -- through the app --

def test_making_an_admin_key_asks_then_works_after_the_password(client):
    _admin_with_password(client)
    r = client.post(GEN, json={'label': 'x'})
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'
    assert r.get_json()['reauth']['methods'] == ['password']
    bad = client.post('/api/auth/reauth', json={'password': 'nope'})
    assert bad.status_code == 401
    assert client.post(GEN, json={'label': 'x'}).status_code == 403
    ok = client.post('/api/auth/reauth', json={'password': 'adminpw1'})
    assert ok.status_code == 200, ok.get_json()
    r = client.post(GEN, json={'label': 'x'})
    assert r.status_code == 201, r.get_json()


def test_the_proof_expires(client, monkeypatch):
    _admin_with_password(client)
    assert client.post('/api/auth/reauth', json={'password': 'adminpw1'}).status_code == 200
    with client.session_transaction() as s:
        s['reauth_at'] = time.time() - 16 * 60
    assert client.post(GEN, json={'label': 'x'}).status_code == 403


def test_a_pin_is_refused_when_the_profile_has_a_password(client):
    db = web_server.get_database()
    from werkzeug.security import generate_password_hash
    db.update_profile(1, pin_hash=generate_password_hash('1234', method='pbkdf2:sha256'))
    _admin_with_password(client)
    r = client.post('/api/auth/reauth', json={'pin': '1234'})
    assert r.status_code == 400
    assert client.post(GEN, json={'label': 'x'}).status_code == 403


def test_a_sign_in_drops_the_proof(client):
    _admin_with_password(client, fresh=True)
    assert client.post(GEN, json={'label': 'x'}).status_code == 201
    r = client.post('/api/auth/login', json={'username': web_server.get_database().get_profile(1)['name'],
                                             'password': 'adminpw1'})
    assert r.status_code in (200, 403), r.get_json()
    with client.session_transaction() as s:
        assert 'reauth_at' not in s


def test_the_status_says_what_to_ask_for(client):
    _admin_with_password(client)
    body = client.get('/api/auth/reauth').get_json()
    assert body['needed'] is True and body['fresh'] is False and body['methods'] == ['password']
    client.post('/api/auth/reauth', json={'password': 'adminpw1'})
    body = client.get('/api/auth/reauth').get_json()
    assert body['fresh'] is True and body['expires_in'] > 0


def test_a_security_setting_change_asks(client):
    _admin_with_password(client)
    before = web_server.config_manager.get('security.step_up_minutes', 15)
    r = client.post('/api/settings', json={'security': {'step_up_minutes': 30}})
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'
    assert web_server.config_manager.get('security.step_up_minutes', 15) == before


def test_a_security_section_with_nothing_changed_does_not_ask(client):
    _admin_with_password(client)
    current = web_server.config_manager.get('security.step_up_minutes', None)
    body = {'security': {'oidc_client_secret': web_server.config_manager.REDACTED_SENTINEL}}
    if current is not None:
        body['security']['step_up_minutes'] = current
    r = client.post('/api/settings', json=body)
    assert r.status_code == 200, r.get_json()


def test_a_bad_auth_setting_is_refused_with_words(client):
    _admin_with_password(client, fresh=True)
    r = client.post('/api/settings', json={'security': {'auth_proxy_logout_url': 'javascript:alert(1)'}})
    assert r.status_code == 400 and 'sign-out address' in r.get_json()['error']
    r = client.post('/api/settings', json={'security': {'step_up_minutes': 0}})
    assert r.status_code == 400


def test_making_someone_an_admin_asks(client):
    _admin_with_password(client)
    pid = F.member(web_server)
    r = client.put(f'/api/profiles/{pid}/permissions', json={'is_admin': True})
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'
    assert not web_server.get_database().get_profile(pid)['is_admin']
    r = client.put(f'/api/profiles/{pid}', json={'is_admin': True})
    assert r.status_code == 403
    assert not web_server.get_database().get_profile(pid)['is_admin']


def test_your_first_password_counts_as_proof(client):
    db = web_server.get_database()
    pid = F.member(web_server)
    F.signed_in(client, web_server, pid)
    assert client.post(f'/api/profiles/{pid}/set-password', json={'password': 'memberpw1'}).status_code == 200
    with client.session_transaction() as s:
        assert s.get('reauth_pid') == pid
    # a second change is a change to an existing password: that one asks
    with client.session_transaction() as s:
        s.pop('reauth_at')
    r = client.post(f'/api/profiles/{pid}/set-password', json={'password': 'other-pw2'})
    assert r.status_code == 403
    assert db.verify_profile_password(pid, 'memberpw1')


def test_a_wrong_password_flood_is_throttled(client):
    _admin_with_password(client)
    for _ in range(10):
        client.post('/api/auth/reauth', json={'password': 'nope'})
    r = client.post('/api/auth/reauth', json={'password': 'adminpw1'})
    assert r.status_code == 429
