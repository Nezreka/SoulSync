"""auth proxy profiles (core/security/proxy_signin.py).

the proxy's user header signs a browser in as its linked profile, from a
trusted peer only (never X-Forwarded-For). linked once by an admin or by the
person with their password or pin; auto-create (off by default) uses the
sign-up template or a group's template; admin only through an explicit admin
groups setting; a profile is never rewritten from a later header; a session
lasts only while the proxy keeps naming the same user.
"""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-proxyprof-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 'p.db'))
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.security import devices, oidc_only, proxy_signin, session_epoch  # noqa: E402
from tests import auth_upgrades_fixtures as F  # noqa: E402

PROXY = '10.0.0.9'
STRANGER = '192.168.1.50'


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    devices._reset_for_tests()
    session_epoch._reset_for_tests()
    proxy_signin._reset_for_tests()
    monkeypatch.delenv(oidc_only.OVERRIDE_ENV, raising=False)
    oidc_only.reload_override_for_tests()
    import api.login as login_api
    login_api.reauth_limiter.reset()
    snap = F.snapshot(web_server)
    yield
    F.restore(web_server, snap)
    proxy_signin._reset_for_tests()


@pytest.fixture
def client():
    # conftest presets an admin session on every test client: a proxy test
    # starts from a browser nobody signed in yet
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
    return c


def _config(monkeypatch, **over):
    values = {'security__auth_proxy_header': 'Remote-User', 'security__auth_proxy_trusted': '10.0.0.0/24',
              'security__require_login': True, 'security__auth_proxy_auto_create': False,
              'security__auth_proxy_groups_header': 'Remote-Groups', 'security__auth_proxy_admin_groups': '',
              'security__auth_proxy_group_templates': [], 'security__auth_proxy_logout_url': '',
              'security__oidc_only': False}
    values.update(over)
    return F.patch_config(monkeypatch, web_server, **values)


def _get(client, path, user, addr=PROXY, groups=None, **headers):
    h = {'Remote-User': user, **headers} if user else dict(headers)
    if groups is not None:
        h['Remote-Groups'] = groups
    return client.get(path, headers=h, environ_base={'REMOTE_ADDR': addr})


def _who(client):
    with client.session_transaction() as s:
        return s.get('profile_id'), s.get('proxy_user'), s.get('login_authenticated')


def _db():
    return web_server.get_database()


def test_a_linked_user_goes_straight_in(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    assert proxy_signin.link(_db(), pid, 'alice').ok
    r = _get(client, '/api/profiles/current', 'alice')
    assert r.status_code == 200
    assert _who(client) == (pid, 'alice', True)


def test_a_header_from_an_untrusted_peer_signs_no_one_in(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'alice')
    _get(client, '/api/profiles/current', 'alice', addr=STRANGER)
    assert _who(client)[0] is None


def test_x_forwarded_for_cannot_make_a_stranger_trusted(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'alice')
    _get(client, '/api/profiles/current', 'alice', addr=STRANGER, **{'X-Forwarded-For': PROXY})
    assert _who(client)[0] is None


def test_no_trusted_list_means_no_one(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_trusted='')
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'alice')
    _get(client, '/api/profiles/current', 'alice')
    assert _who(client)[0] is None


def test_an_unlinked_user_makes_nothing_by_default(client, monkeypatch):
    _config(monkeypatch)
    before = len(_db().get_all_profiles())
    _get(client, '/api/profiles/current', 'stranger-' + F.uid())
    assert _who(client)[0] is None
    assert len(_db().get_all_profiles()) == before


def test_auto_create_makes_a_member_on_the_sign_up_template(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_auto_create=True)
    name = 'newbie-' + F.uid()
    _get(client, '/api/profiles/current', name, groups='admins')
    pid, user, _ = _who(client)
    assert pid and user == name
    prof = _db().get_profile(pid)
    # a group called admins is just a group until the admin names it
    assert not prof['is_admin']
    assert _db().get_profile_proxy_user(pid) == name


def test_an_admin_group_needs_the_explicit_setting(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_auto_create=True, security__auth_proxy_admin_groups='soulsync-admins')
    _get(client, '/api/profiles/current', 'boss-' + F.uid(), groups='users, soulsync-admins')
    assert _db().get_profile(_who(client)[0])['is_admin']


def test_a_group_maps_to_its_template(client, monkeypatch):
    db = _db()
    tid = db.list_permission_templates()[-1]['id']
    _config(monkeypatch, security__auth_proxy_auto_create=True,
            security__auth_proxy_group_templates=[{'group': 'kids', 'template_id': tid}])
    _get(client, '/api/profiles/current', 'kid-' + F.uid(), groups='kids')
    pid = _who(client)[0]
    assert db.get_permission_inputs(pid).get('template_id') == tid


def test_a_profile_is_never_rewritten_by_a_later_header(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_admin_groups='soulsync-admins')
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'carol')
    _get(client, '/api/profiles/current', 'carol', groups='soulsync-admins')
    assert _who(client)[0] == pid
    assert not _db().get_profile(pid)['is_admin']


def test_a_different_user_ends_the_session(client, monkeypatch):
    _config(monkeypatch)
    a = F.member(web_server)
    b = F.member(web_server)
    proxy_signin.link(_db(), a, 'amy')
    proxy_signin.link(_db(), b, 'ben')
    _get(client, '/api/profiles/current', 'amy')
    assert _who(client)[0] == a
    _get(client, '/api/profiles/current', 'ben')
    assert _who(client)[:2] == (b, 'ben')


def test_no_header_ends_a_proxy_session(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'amy')
    _get(client, '/api/profiles/current', 'amy')
    assert _who(client)[0] == pid
    _get(client, '/api/profiles/current', None)
    assert _who(client)[0] is None


def test_a_turned_off_profile_is_not_signed_in(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server, disabled=1)
    proxy_signin.link(_db(), pid, 'off')
    _get(client, '/api/profiles/current', 'off')
    assert _who(client)[0] is None


def test_oidc_only_signs_no_one_in_through_the_proxy(client, monkeypatch):
    _config(monkeypatch, security__oidc_only=True)
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'amy')
    _get(client, '/api/profiles/current', 'amy')
    assert _who(client)[0] is None


def test_one_user_one_profile_and_never_the_guest():
    a = F.member(web_server)
    b = F.member(web_server)
    assert proxy_signin.link(_db(), a, 'dup').ok
    res = proxy_signin.link(_db(), b, 'dup')
    assert not res.ok and res.status == 409
    guest = F.member(web_server)
    with _db()._get_connection() as conn:
        conn.execute('UPDATE profiles SET is_guest = 1 WHERE id = ?', (guest,))
        conn.commit()
    assert not proxy_signin.link(_db(), guest, 'g').ok


# -- linking yourself --

def test_you_link_yourself_with_your_password(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    _db().set_profile_password(pid, 'memberpw1')
    F.signed_in(client, web_server, pid)
    status = _get(client, '/api/auth/proxy', 'dora').get_json()
    assert status['active'] and status['user'] == 'dora' and status['can_link'] and not status['linked']
    h = {'Remote-User': 'dora'}
    r = client.post('/api/auth/proxy/link', json={'password': 'wrong'}, headers=h,
                    environ_base={'REMOTE_ADDR': PROXY})
    assert r.status_code == 401 and _db().get_profile_proxy_user(pid) is None
    r = client.post('/api/auth/proxy/link', json={'password': 'memberpw1'}, headers=h,
                    environ_base={'REMOTE_ADDR': PROXY})
    assert r.status_code == 200, r.get_json()
    assert _db().get_profile_proxy_user(pid) == 'dora'


def test_a_link_from_an_untrusted_peer_is_refused(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    _db().set_profile_password(pid, 'memberpw1')
    F.signed_in(client, web_server, pid)
    r = client.post('/api/auth/proxy/link', json={'password': 'memberpw1'}, headers={'Remote-User': 'eve'},
                    environ_base={'REMOTE_ADDR': STRANGER})
    assert r.status_code == 400 and _db().get_profile_proxy_user(pid) is None


def test_a_profile_with_nothing_to_prove_cannot_self_link(client, monkeypatch):
    _config(monkeypatch)
    pid = F.member(web_server)
    F.signed_in(client, web_server, pid)
    r = client.post('/api/auth/proxy/link', json={}, headers={'Remote-User': 'open'},
                    environ_base={'REMOTE_ADDR': PROXY})
    assert r.status_code == 400 and _db().get_profile_proxy_user(pid) is None


# -- the admin links --

def test_the_admin_link_needs_an_admin_and_a_fresh_proof(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_header='')
    db = _db()
    pid = F.member(web_server)
    db.set_profile_password(1, 'adminpw1')
    F.signed_in(client, web_server, 1)
    r = client.put(f'/api/profiles/{pid}/proxy-user', json={'user': 'frank'})
    assert r.status_code == 403 and r.get_json()['error'] == 'reauth_required'
    assert db.get_profile_proxy_user(pid) is None
    client.post('/api/auth/reauth', json={'password': 'adminpw1'})
    r = client.put(f'/api/profiles/{pid}/proxy-user', json={'user': 'frank'})
    assert r.status_code == 200 and db.get_profile_proxy_user(pid) == 'frank'
    other = web_server.app.test_client()
    F.signed_in(other, web_server, pid)
    assert other.put(f'/api/profiles/{pid}/proxy-user', json={'user': 'x'}).status_code == 403


# -- signing out --

def test_signing_out_of_a_proxy_session_goes_to_the_proxy(client, monkeypatch):
    _config(monkeypatch, security__auth_proxy_logout_url='https://auth.example/logout')
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'gail')
    _get(client, '/api/profiles/current', 'gail')
    r = client.post('/api/auth/logout', headers={'Remote-User': 'gail'}, environ_base={'REMOTE_ADDR': PROXY})
    assert r.get_json()['logout_url'] == 'https://auth.example/logout'


@pytest.mark.parametrize('url,ok', [
    ('https://auth.example/logout', True), ('/outpost/sign_out', True), ('http://a.b/x?rd=1', True),
    ('javascript:alert(1)', False), ('//evil.example/', False), ('auth.example', False),
    ('https://a.b/x y', False), ('', False),
])
def test_only_a_plain_sign_out_address_is_used(url, ok):
    assert (proxy_signin.logout_url(lambda k, d=None: url) is not None) is ok


def test_oidc_only_never_reaches_a_sign_in(monkeypatch):
    """the step itself, not the later oidc-only sweep that would also end it"""
    from types import SimpleNamespace
    pid = F.member(web_server)
    proxy_signin.link(_db(), pid, 'amy')
    values = {'security.auth_proxy_header': 'Remote-User', 'security.auth_proxy_trusted': '10.0.0.0/24',
              'security.oidc_only': True, 'security.require_login': True}
    cfg = SimpleNamespace(get=lambda k, d=None: values.get(k, d))
    req = SimpleNamespace(headers={'Remote-User': 'amy'}, environ={'REMOTE_ADDR': PROXY})
    signed = []
    proxy_signin.apply(req, {}, _db(), cfg, sign_in=signed.append, sign_out=lambda: None)
    assert signed == []
    values['security.oidc_only'] = False
    proxy_signin.apply(req, {}, _db(), cfg, sign_in=signed.append, sign_out=lambda: None)
    assert signed == [pid]
