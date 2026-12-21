"""oidc upgrades: a public client (pkce S256, no secret), signing out at the
provider (end_session_endpoint + id_token_hint), admin groups behind their
own switch, and step-up with a fresh sign-in at the provider.

the provider is fake (tests/auth_upgrades_fixtures.py): discovery is
stubbed and the token endpoint records what soulsync sent.
"""

from __future__ import annotations

import os
import tempfile
import time
from urllib.parse import parse_qs, urlparse

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-oidcup-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 'o.db'))
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.security import devices, oidc_only, oidc_session, oidc_signin, session_epoch  # noqa: E402
from core.security.oidc_signin import Flow, OidcError, OidcSettings  # noqa: E402
from tests import auth_upgrades_fixtures as F  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    oidc_signin.forget_discovery()
    oidc_session._reset_for_tests()
    devices._reset_for_tests()
    session_epoch._reset_for_tests()
    monkeypatch.setattr(oidc_signin, 'discover', lambda issuer, now=None: F.DOC)
    monkeypatch.delenv(oidc_only.OVERRIDE_ENV, raising=False)
    oidc_only.reload_override_for_tests()
    import api.login as login_api
    login_api.oidc_start_limiter.reset()
    login_api.reauth_limiter.reset()
    snap = F.snapshot(web_server)
    yield
    F.restore(web_server, snap)
    oidc_session._reset_for_tests()
    devices._reset_for_tests()


@pytest.fixture
def client():
    return web_server.app.test_client()


def _config(monkeypatch, **over):
    values = {'security__oidc_signin': True, 'security__oidc_issuer': F.ISSUER,
              'security__oidc_client_id': 'soulsync', 'security__oidc_client_secret': 's3cret',
              'security__oidc_signin_auto_create': True, 'security__oidc_required_group': '',
              'security__oidc_signin_default_can_download': False, 'security__require_login': True,
              'security__plex_signin': False}
    values.update(over)
    return F.patch_config(monkeypatch, web_server, **values)


def _install(monkeypatch, provider):
    monkeypatch.setattr(oidc_signin.requests, 'post', provider.post)
    monkeypatch.setattr(oidc_signin.requests, 'get', provider.get)
    return provider


def _go(client, provider, start='/api/auth/oidc/start'):
    r = client.get(start)
    assert r.status_code == 302, r.get_data(as_text=True)
    q = parse_qs(urlparse(r.headers['Location']).query)
    provider.nonce = q['nonce'][0]
    return q, client.get(f"/api/auth/oidc/callback?code=c&state={q['state'][0]}")


def _settings(**over):
    values = dict(issuer=F.ISSUER, client_id='soulsync', client_secret='s3cret')
    values.update(over)
    return OidcSettings(**values)


# -- public client --

class _Cfg:
    def __init__(self, **v):
        self.v = v

    def get(self, k, d=None):
        return self.v.get(k, d)


def test_a_confidential_client_still_needs_its_secret():
    cfg = _Cfg(**{'security.oidc_signin': True, 'security.oidc_issuer': F.ISSUER,
                  'security.oidc_client_id': 'soulsync'})
    assert oidc_signin.read_settings(cfg) is None


def test_a_public_client_needs_no_secret_and_never_sends_one():
    cfg = _Cfg(**{'security.oidc_signin': True, 'security.oidc_issuer': F.ISSUER,
                  'security.oidc_client_id': 'soulsync', 'security.oidc_public_client': True,
                  'security.oidc_client_secret': 'left-over'})
    s = oidc_signin.read_settings(cfg)
    assert s is not None and s.public_client and s.client_secret == ''


def test_a_public_client_refuses_a_provider_without_s256():
    doc = dict(F.DOC)
    doc.pop('code_challenge_methods_supported')
    with pytest.raises(OidcError):
        oidc_signin.start(_settings(public_client=True, client_secret=''), doc, 'https://a/cb')
    doc['code_challenge_methods_supported'] = ['plain']
    with pytest.raises(OidcError):
        oidc_signin.start(_settings(public_client=True, client_secret=''), doc, 'https://a/cb')
    url, _flow = oidc_signin.start(_settings(public_client=True, client_secret=''), F.DOC, 'https://a/cb')
    q = parse_qs(urlparse(url).query)
    assert q['code_challenge_method'] == ['S256'] and q['code_challenge'][0]


def test_the_exchange_for_a_public_client_sends_pkce_and_no_secret(monkeypatch):
    p = _install(monkeypatch, F.Provider('pub-1'))
    flow = Flow(state='s', nonce='n', verifier='v' * 50, redirect_uri='https://a/cb', started_at=time.time())
    oidc_signin.exchange_code(_settings(public_client=True, client_secret=''), F.DOC, 'code', flow)
    call = p.calls[-1]
    assert call['auth'] is None
    assert call['data']['client_id'] == 'soulsync' and 'client_secret' not in call['data']
    assert call['data']['code_verifier'] == 'v' * 50


def test_a_confidential_exchange_still_authenticates(monkeypatch):
    p = _install(monkeypatch, F.Provider('conf-1'))
    flow = Flow(state='s', nonce='n', verifier='v' * 50, redirect_uri='https://a/cb', started_at=time.time())
    oidc_signin.exchange_code(_settings(), F.DOC, 'code', flow)
    assert p.calls[-1]['auth'] == ('soulsync', 's3cret')


def test_a_public_client_signs_in_end_to_end(client, monkeypatch):
    _config(monkeypatch, security__oidc_public_client=True, security__oidc_client_secret='')
    p = _install(monkeypatch, F.Provider('pub-' + F.uid()))
    _q, done = _go(client, p)
    assert done.status_code == 302
    with client.session_transaction() as s:
        assert s.get('login_authenticated') and s.get('profile_id')
    assert 'client_secret' not in p.calls[0]['data'] and p.calls[0]['auth'] is None


# -- signing out at the provider --

def test_the_sign_out_address_carries_the_hint():
    url = oidc_signin.end_session_url(_settings(), F.DOC, 'the.id.token', 'https://music.example/')
    q = parse_qs(urlparse(url).query)
    assert url.startswith(F.ISSUER + '/logout?')
    assert q['id_token_hint'] == ['the.id.token'] and q['client_id'] == ['soulsync']
    assert q['post_logout_redirect_uri'] == ['https://music.example/']


def test_no_sign_out_address_without_an_endpoint_a_token_or_https():
    doc = dict(F.DOC)
    doc.pop('end_session_endpoint')
    assert oidc_signin.end_session_url(_settings(), doc, 't', 'https://a/') is None
    assert oidc_signin.end_session_url(_settings(), F.DOC, '', 'https://a/') is None
    doc['end_session_endpoint'] = 'http://id.example.test/logout'
    assert oidc_signin.end_session_url(_settings(), doc, 't', 'https://a/') is None
    assert oidc_signin.end_session_url(_settings(logout_at_provider=False), F.DOC, 't', 'https://a/') is None


def test_signing_out_after_oidc_goes_to_the_provider(client, monkeypatch):
    _config(monkeypatch)
    p = _install(monkeypatch, F.Provider('out-' + F.uid()))
    _go(client, p)
    with client.session_transaction() as s:
        device = s['device_id']
    # kept encrypted, never in the clear
    with web_server.get_database()._get_connection() as conn:
        stored = conn.execute('SELECT oidc_id_token FROM profile_devices WHERE id = ?', (device,)).fetchone()[0]
    assert stored and stored != p.last_id_token
    r = client.post('/api/auth/logout')
    url = r.get_json().get('logout_url')
    assert url, r.get_json()
    q = parse_qs(urlparse(url).query)
    assert q['id_token_hint'] == [p.last_id_token]
    assert q['post_logout_redirect_uri'][0].endswith('/')


def test_signing_out_without_oidc_goes_nowhere_else(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    F.signed_in(client, web_server, pid)
    assert 'logout_url' not in client.post('/api/auth/logout').get_json()


def test_the_provider_sign_out_can_be_turned_off(client, monkeypatch):
    _config(monkeypatch, security__oidc_logout_at_provider=False)
    p = _install(monkeypatch, F.Provider('off-' + F.uid()))
    _go(client, p)
    assert 'logout_url' not in client.post('/api/auth/logout').get_json()


# -- admin groups --

def test_a_group_never_makes_an_admin_while_the_switch_is_off(client, monkeypatch):
    _config(monkeypatch, security__oidc_admin_groups='admins')
    p = _install(monkeypatch, F.Provider('g-' + F.uid(), groups=['admins']))
    _go(client, p)
    with client.session_transaction() as s:
        pid = s['profile_id']
    assert not web_server.get_database().get_profile(pid)['is_admin']


def test_an_admin_group_makes_a_new_profile_an_admin_when_switched_on(client, monkeypatch):
    _config(monkeypatch, security__oidc_admin_groups_enabled=True, security__oidc_admin_groups='admins, ops')
    p = _install(monkeypatch, F.Provider('g-' + F.uid(), groups=['ops']))
    _go(client, p)
    with client.session_transaction() as s:
        pid = s['profile_id']
    assert web_server.get_database().get_profile(pid)['is_admin']


def test_another_group_is_not_an_admin_group(client, monkeypatch):
    _config(monkeypatch, security__oidc_admin_groups_enabled=True, security__oidc_admin_groups='admins')
    p = _install(monkeypatch, F.Provider('g-' + F.uid(), groups=['admins-lite', 'music']))
    _go(client, p)
    with client.session_transaction() as s:
        pid = s['profile_id']
    assert not web_server.get_database().get_profile(pid)['is_admin']


def _again(monkeypatch, sub, groups, **cfg):
    _config(monkeypatch, **cfg)
    p = _install(monkeypatch, F.Provider(sub, groups=groups))
    oidc_signin.forget_discovery()
    _go(web_server.app.test_client(), p)


def test_joining_an_admin_group_later_makes_an_admin_and_leaving_it_doesnt_undo_that(client, monkeypatch):
    """#2903: the group is read at every sign-in, only with the switch on,
    and only ever upwards"""
    _config(monkeypatch)
    sub = 'later-' + F.uid()
    p = _install(monkeypatch, F.Provider(sub, groups=['music']))
    _go(client, p)
    with client.session_transaction() as s:
        pid = s['profile_id']
    client.post('/api/auth/logout')

    def admin():
        return bool(web_server.get_database().get_profile(pid)['is_admin'])
    on = {'security__oidc_admin_groups_enabled': True, 'security__oidc_admin_groups': 'admins'}
    _again(monkeypatch, sub, ['admins'], security__oidc_admin_groups='admins')
    assert not admin()   # the switch is off
    _again(monkeypatch, sub, ['music'], **on)
    assert not admin()   # not in the group yet
    _again(monkeypatch, sub, ['admins'], **on)
    assert admin()
    _again(monkeypatch, sub, ['music'], **on)
    assert admin()       # left the group: taken away in People, not here


# -- step-up with a fresh sign-in --

def _linked_admin(client, monkeypatch, **cfg):
    _config(monkeypatch, **cfg)
    sub = 'adm-' + F.uid()
    db = web_server.get_database()
    db.set_profile_password(1, 'adminpw1')
    db.set_profile_oidc_identity(1, F.identity(sub))
    F.signed_in(client, web_server, 1)
    return sub


def test_step_up_with_oidc_forces_a_real_sign_in(client, monkeypatch):
    sub = _linked_admin(client, monkeypatch)
    p = _install(monkeypatch, F.Provider(sub))
    q, done = _go(client, p, start='/api/auth/oidc/reauth/start')
    assert q['prompt'] == ['login']
    # room for a consent screen after the password (#2541), never 0
    assert q['max_age'] == [str(oidc_signin.FLOW_MAX_AGE)] and q['max_age'] != ['0']
    assert done.status_code == 200, done.get_data(as_text=True)
    with client.session_transaction() as s:
        assert s.get('reauth_pid') == 1


def test_step_up_refuses_a_token_without_auth_time(client, monkeypatch):
    sub = _linked_admin(client, monkeypatch)
    p = _install(monkeypatch, F.Provider(sub, auth_time=None))
    _q, done = _go(client, p, start='/api/auth/oidc/reauth/start')
    assert done.status_code == 400
    with client.session_transaction() as s:
        assert 'reauth_at' not in s


def test_step_up_refuses_an_old_sign_in(client, monkeypatch):
    sub = _linked_admin(client, monkeypatch)
    p = _install(monkeypatch, F.Provider(sub, auth_time=time.time() - 3600))
    _q, done = _go(client, p, start='/api/auth/oidc/reauth/start')
    assert done.status_code == 400
    with client.session_transaction() as s:
        assert 'reauth_at' not in s


def test_step_up_refuses_another_account(client, monkeypatch):
    _linked_admin(client, monkeypatch)
    p = _install(monkeypatch, F.Provider('someone-else-' + F.uid()))
    _q, done = _go(client, p, start='/api/auth/oidc/reauth/start')
    assert done.status_code == 400
    with client.session_transaction() as s:
        assert 'reauth_at' not in s
        # and nobody got signed in as someone else
        assert s.get('profile_id') == 1


def test_oidc_only_step_up_never_takes_the_password(client, monkeypatch):
    _config(monkeypatch, security__oidc_only=True)
    sub = 'only-' + F.uid()
    db = web_server.get_database()
    db.set_profile_password(1, 'adminpw1')
    db.set_profile_oidc_identity(1, F.identity(sub))
    _go(client, _install(monkeypatch, F.Provider(sub)))
    with client.session_transaction() as s:
        assert s.get('profile_id') == 1
    r = client.post('/api/auth/reauth', json={'password': 'adminpw1'})
    assert r.status_code == 400
    assert r.get_json()['methods'] == ['oidc']


def test_connecting_oidc_to_your_profile_asks_first(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    web_server.get_database().set_profile_password(pid, 'memberpw1')
    F.signed_in(client, web_server, pid)
    r = client.get('/api/profiles/me/oidc-connect/start')
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'
    assert client.post('/api/auth/reauth', json={'password': 'memberpw1'}).status_code == 200
    assert client.get('/api/profiles/me/oidc-connect/start').status_code == 302
