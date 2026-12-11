"""Sign in with Plex: the pin flow, who maps to which profile, and the routes.

plex.tv is never called: the pin calls are monkeypatched requests, and the
routes run against stubbed plex_signin seams. Mapping rules (module doc of
core/security/plex_signin.py): no access to this server = no entry; the
server owner = admin; a linked plex user = their profile; anyone else = a new
profile when allowed, request-only unless the admin says otherwise.
"""

from __future__ import annotations

import json
import os
import tempfile
from uuid import uuid4

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-plexsignin-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'p.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.security import plex_signin  # noqa: E402
from core.security.plex_signin import PlexAccount  # noqa: E402


@pytest.fixture(autouse=True)
def _signup_not_moved():
    """the old sign-up path these tests pin, on an install whose settings
    haven't moved to the sign-up template yet (#2166); the moved path is
    tests/test_permissions_followups.py's"""
    from tests.permissions_fixtures import signup_not_moved
    yield from signup_not_moved(web_server.get_database())


def _uid():
    return uuid4().hex[:8]


# -- the pin calls --

class _Resp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self._data


def test_start_pin_builds_plex_auth_url(monkeypatch):
    seen = {}

    def fake_post(url, params=None, headers=None, timeout=None):
        seen.update(url=url, params=params, headers=headers)
        return _Resp({'id': 4242, 'code': 'abc123'})

    monkeypatch.setattr(plex_signin.requests, 'post', fake_post)
    pin = plex_signin.start_pin('soulsync-test')
    assert pin['id'] == 4242
    assert pin['url'].startswith('https://app.plex.tv/auth#?')
    assert 'clientID=soulsync-test' in pin['url'] and 'code=abc123' in pin['url']
    assert seen['headers']['X-Plex-Client-Identifier'] == 'soulsync-test'
    assert seen['params'] == {'strong': 'true'}


def test_check_pin_returns_the_token_only_once_approved(monkeypatch):
    replies = iter([{'authToken': None}, {'authToken': 'acct-token'}])
    monkeypatch.setattr(plex_signin.requests, 'get', lambda *a, **k: _Resp(next(replies)))
    assert plex_signin.check_pin('soulsync-test', 4242) is None
    assert plex_signin.check_pin('soulsync-test', 4242) == 'acct-token'


# -- who maps to which profile --

def test_no_access_to_this_server_means_no_entry():
    db = web_server.get_database()
    r = plex_signin.sign_in(db, PlexAccount('1', 'stranger', None),
                            allow_create=True, default_can_download=False)
    assert r.profile_id is None and 'access' in r.error


def test_the_server_owner_is_the_admin():
    db = web_server.get_database()
    r = plex_signin.sign_in(db, PlexAccount('9', 'owner', 'srv', owns_server=True),
                            allow_create=False, default_can_download=False)
    assert r.profile_id == 1 and r.error is None


def test_an_account_plex_says_is_not_the_owner_never_gets_admin():
    db = web_server.get_database()
    r = plex_signin.sign_in(db, PlexAccount('9', f'Notowner{_uid()}', 'srv', owns_server=False),
                            allow_create=True, default_can_download=False)
    assert r.profile_id != 1 and not db.get_profile(r.profile_id)['is_admin']


def test_signing_in_again_lands_on_the_same_profile_and_refreshes_the_token():
    db = web_server.get_database()
    plex_id = str(int(uuid4().int % 10**9))
    first = plex_signin.sign_in(db, PlexAccount(plex_id, f'Again{_uid()}', 'old-token'),
                                allow_create=True, default_can_download=False)
    again = plex_signin.sign_in(db, PlexAccount(plex_id, 'renamed', 'new-token'),
                                allow_create=False, default_can_download=False)
    assert again.profile_id == first.profile_id and not again.created
    assert db.get_profile_plex_home_user(first.profile_id)['token'] == 'new-token'


def test_a_home_user_link_is_not_proof_of_who_someone_is():
    """mom links her profile to the kid's home user so playlists land there.
    the kid signing in with plex must NOT become mom: any profile can point
    that link at any unprotected home user, so it proves nothing"""
    db = web_server.get_database()
    kid_id = str(int(uuid4().int % 10**9))
    mom = db.create_profile(name=f'Mom{_uid()}', can_download=True)
    db.set_profile_plex_home_user(mom, kid_id, 'Kid', 'kid-server-token')
    r = plex_signin.sign_in(db, PlexAccount(kid_id, f'Kid{_uid()}', 'kid-token'),
                            allow_create=True, default_can_download=False)
    assert r.profile_id != mom and r.created
    assert not db.get_profile(r.profile_id)['can_download']


def test_never_an_admin_profile_except_through_the_owner_check():
    db = web_server.get_database()
    plex_id = str(int(uuid4().int % 10**9))
    boss = db.create_profile(name=f'Boss{_uid()}', is_admin=True)
    db.set_profile_plex_account(boss, plex_id)
    r = plex_signin.sign_in(db, PlexAccount(plex_id, 'boss', 'tok'),
                            allow_create=True, default_can_download=False)
    assert r.profile_id is None and 'admin' in r.error


def test_a_turned_off_profile_cannot_sign_in():
    db = web_server.get_database()
    plex_id = str(int(uuid4().int % 10**9))
    pid = db.create_profile(name=f'Off{_uid()}')
    db.set_profile_plex_account(pid, plex_id)
    db.update_profile(pid, disabled=1)
    r = plex_signin.sign_in(db, PlexAccount(plex_id, 'off', 'tok'),
                            allow_create=True, default_can_download=False)
    assert r.profile_id is None and 'turned off' in r.error


def test_a_new_plex_user_gets_a_request_only_profile_linked_to_them():
    db = web_server.get_database()
    plex_id = str(int(uuid4().int % 10**9))
    name = f'Friend{_uid()}'
    r = plex_signin.sign_in(db, PlexAccount(plex_id, name, 'friend-token'),
                            allow_create=True, default_can_download=False)
    assert r.created and r.profile_id
    profile = db.get_profile(r.profile_id)
    assert profile['name'] == name and not profile['is_admin'] and not profile['can_download']
    assert db.get_profile_plex_home_user(r.profile_id) == {'id': plex_id, 'title': name, 'token': 'friend-token'}
    assert db.get_profile_by_plex_account(plex_id)['id'] == r.profile_id


def test_a_taken_name_gets_a_number():
    db = web_server.get_database()
    name = f'Taken{_uid()}'
    db.create_profile(name=name)
    r = plex_signin.sign_in(db, PlexAccount(str(int(uuid4().int % 10**9)), name, 'tok'),
                            allow_create=True, default_can_download=True)
    assert db.get_profile(r.profile_id)['name'] == f'{name} 2'
    assert db.get_profile(r.profile_id)['can_download']


def test_no_new_profiles_when_the_admin_says_so():
    db = web_server.get_database()
    r = plex_signin.sign_in(db, PlexAccount(str(int(uuid4().int % 10**9)), 'newbie', 'tok'),
                            allow_create=False, default_can_download=False)
    assert r.profile_id is None and 'linked' in r.error


# -- the routes --

@pytest.fixture
def client():
    return web_server.app.test_client()


def _config(monkeypatch, **over):
    values = {'security.require_login': True, 'security.plex_signin': True,
              'security.plex_signin_auto_create': True, 'security.plex_signin_default_can_download': False}
    values.update(over)
    real_get = web_server.config_manager.get
    monkeypatch.setattr(web_server.config_manager, 'get',
                        lambda k, d=None: values[k] if k in values else real_get(k, d))
    web_server._login_limiter.reset()
    import api.login as login_api
    login_api.plex_start_limiter.reset()
    monkeypatch.setattr(login_api, '_PLEX_CHECK_MIN_INTERVAL', 0)


def _stub_plex(monkeypatch, *, approve_after=1, account=None):
    calls = {'checks': 0}
    monkeypatch.setattr(plex_signin, 'client_identifier', lambda cm: 'soulsync-test')
    monkeypatch.setattr(plex_signin, 'start_pin', lambda cid, forward_url='': {'id': 77, 'url': 'https://app.plex.tv/auth#?x'})

    def check(cid, pin_id):
        calls['checks'] += 1
        assert pin_id == 77
        return 'acct-token' if calls['checks'] > approve_after else None

    monkeypatch.setattr(plex_signin, 'check_pin', check)
    monkeypatch.setattr(plex_signin, 'server_machine_id', lambda plex: 'machine-1')
    acct = account or PlexAccount(str(int(uuid4().int % 10**9)), f'Routed{_uid()}', 'route-token')
    monkeypatch.setattr(plex_signin, 'resolve_account', lambda token, machine: acct)
    # a plain account, no plex home to pick from (#2612), and no call to plex.tv
    from core.security import plex_home
    monkeypatch.setattr(plex_home, 'home_users', lambda token, account=None: [])
    return acct


_GATED = '/api/profiles/me/connections'


def test_available_follows_the_setting(client, monkeypatch):
    _config(monkeypatch, **{'security.plex_signin': False})
    assert client.get('/api/auth/plex/available').get_json()['enabled'] is False
    _config(monkeypatch)
    assert client.get('/api/auth/plex/available').get_json()['enabled'] is True


def test_turned_off_means_no_flow(client, monkeypatch):
    _config(monkeypatch, **{'security.plex_signin': False})
    assert client.post('/api/auth/plex/start').status_code == 403
    assert client.post('/api/auth/plex/check').status_code == 403


def test_full_flow_pending_then_signed_in(client, monkeypatch):
    _config(monkeypatch)
    acct = _stub_plex(monkeypatch, approve_after=1)
    assert client.get(_GATED).status_code == 401

    start = client.post('/api/auth/plex/start')
    assert start.status_code == 200 and start.get_json()['url'].startswith('https://app.plex.tv/')

    pending = client.post('/api/auth/plex/check').get_json()
    assert pending == {'success': True, 'pending': True}
    assert client.get(_GATED).status_code == 401

    done = client.post('/api/auth/plex/check').get_json()
    assert done['success'] and done['pending'] is False and done['created'] is True
    assert done['profile']['name'] == acct.username
    assert client.get(_GATED).status_code == 200  # signed in for real


def test_the_pin_belongs_to_the_browser_that_started_it(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    client.post('/api/auth/plex/start')
    stranger = web_server.app.test_client()
    resp = stranger.post('/api/auth/plex/check')
    assert resp.status_code == 400
    assert stranger.get(_GATED).status_code == 401


def test_an_account_without_access_is_turned_away(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0, account=PlexAccount('123', 'outsider', None))
    client.post('/api/auth/plex/start')
    resp = client.post('/api/auth/plex/check')
    assert resp.status_code == 403
    assert client.get(_GATED).status_code == 401


def test_password_login_still_works_after_the_refactor(client, monkeypatch):
    _config(monkeypatch)
    db = web_server.get_database()
    name = f'Pw{_uid()}'
    pid = db.create_profile(name=name)
    db.set_profile_password(pid, 'secretpw')
    r = client.post('/api/auth/login', json={'username': name, 'password': 'secretpw'})
    assert r.status_code == 200
    assert client.get(_GATED).status_code == 200


def test_starts_are_rate_limited_even_when_they_succeed(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch)
    codes = [client.post('/api/auth/plex/start').status_code for _ in range(10)]
    assert codes[:8] == [200] * 8
    assert codes[8] == 429


def test_polling_faster_than_a_second_never_reaches_plex(client, monkeypatch):
    _config(monkeypatch)
    import api.login as login_api
    monkeypatch.setattr(login_api, '_PLEX_CHECK_MIN_INTERVAL', 60)
    calls = []
    _stub_plex(monkeypatch)
    monkeypatch.setattr(plex_signin, 'check_pin', lambda cid, pin: calls.append(pin))
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    assert client.post('/api/auth/plex/check').get_json() == {'success': True, 'pending': True}
    assert len(calls) == 1


def test_a_blip_from_plex_keeps_waiting_an_expired_pin_starts_over(client, monkeypatch):
    import requests
    _config(monkeypatch)
    _stub_plex(monkeypatch)
    client.post('/api/auth/plex/start')

    def blip(cid, pin):
        raise requests.ConnectionError('plex.tv hiccup')
    monkeypatch.setattr(plex_signin, 'check_pin', blip)
    assert client.post('/api/auth/plex/check').get_json() == {'success': True, 'pending': True}

    class _Gone:
        status_code = 404

    def expired(cid, pin):
        raise requests.HTTPError('404', response=_Gone())
    monkeypatch.setattr(plex_signin, 'check_pin', expired)
    r = client.post('/api/auth/plex/check')
    assert r.status_code == 410 and 'expired' in r.get_json()['error']
    assert client.post('/api/auth/plex/check').status_code == 400  # the pin is gone


# -- reading the account from plex --

class _Res:
    def __init__(self, cid, token, owned, provides='server'):
        self.clientIdentifier, self.accessToken, self.owned, self.provides = cid, token, owned, provides


class _Acct:
    def __init__(self, *, resources, id=555, username='frienduser'):
        self._resources, self.id, self.username = resources, id, username

    def resources(self):
        return self._resources


def _fake_account(monkeypatch, acct):
    import plexapi.myplex
    monkeypatch.setattr(plexapi.myplex, 'MyPlexAccount', lambda token: acct)


def test_resolve_account_takes_this_servers_token_and_its_owned_flag(monkeypatch):
    _fake_account(monkeypatch, _Acct(resources=[
        _Res('other-server', 'nope', True),
        _Res('a-player', 'nope', False, provides='player'),
        _Res('machine-1', 'srv-token', False),
    ]))
    a = plex_signin.resolve_account('acct-token', 'machine-1')
    assert (a.id, a.username, a.server_token, a.owns_server) == ('555', 'frienduser', 'srv-token', False)


def test_resolve_account_the_owner(monkeypatch):
    _fake_account(monkeypatch, _Acct(resources=[_Res('machine-1', 'owner-srv', True)]))
    assert plex_signin.resolve_account('t', 'machine-1').owns_server is True


def test_resolve_account_owning_another_server_is_not_owning_this_one(monkeypatch):
    _fake_account(monkeypatch, _Acct(resources=[_Res('other', 'x', True), _Res('machine-1', 'srv', False)]))
    assert plex_signin.resolve_account('t', 'machine-1').owns_server is False


def test_resolve_account_without_access(monkeypatch):
    _fake_account(monkeypatch, _Acct(resources=[_Res('other', 'x', True)]))
    a = plex_signin.resolve_account('t', 'machine-1')
    assert a.server_token is None and a.owns_server is False


# -- names from outside --

def test_profile_names_from_plex_are_plain_text():
    assert plex_signin.profile_name_for('Boulder_Badge.Dad') == 'Boulder_Badge.Dad'
    assert plex_signin.profile_name_for('<img src=x onerror=1>') == 'img srcx onerror1'
    assert "'" not in plex_signin.profile_name_for("O'Brien")
    assert plex_signin.profile_name_for('') == 'Plex user'
    assert len(plex_signin.profile_name_for('a' * 80)) == 36


# -- racing sign-ins --

def test_two_sign_ins_at_once_make_one_profile():
    import threading
    db = web_server.get_database()
    acct = PlexAccount(str(int(uuid4().int % 10**9)), f'Racer{_uid()}', 'tok')
    results = []
    gate = threading.Barrier(4)

    def go():
        gate.wait()
        results.append(plex_signin.sign_in(db, acct, allow_create=True, default_can_download=False))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({r.profile_id for r in results}) == 1
    assert sum(r.created for r in results) == 1


def test_a_new_profile_gets_the_cleaned_name():
    db = web_server.get_database()
    tag = _uid()
    r = plex_signin.sign_in(db, PlexAccount(str(int(uuid4().int % 10**9)), f'<b>{tag}</b>', 'tok'),
                            allow_create=True, default_can_download=False)
    assert db.get_profile(r.profile_id)['name'] == f'b{tag}b'


def test_a_new_plex_profile_starts_on_finding_and_asking_not_the_machinery():
    db = web_server.get_database()
    r = plex_signin.sign_in(db, PlexAccount(str(int(uuid4().int % 10**9)), f'Pages{_uid()}', 'tok'),
                            allow_create=True, default_can_download=True)
    p = db.get_profile(r.profile_id)
    pages = p['allowed_pages']
    pages = json.loads(pages) if isinstance(pages, str) else pages
    assert set(pages) == set(plex_signin.SIGNUP_PAGES)
    for machinery in ('sync', 'automations', 'import', 'active-downloads', 'tools', 'settings', 'watchlist'):
        assert machinery not in pages
    assert p['home_page'] == 'discover'


def test_signup_pages_are_all_real_pages():
    assert set(plex_signin.SIGNUP_PAGES) <= web_server.VALID_PAGE_IDS
    assert 'settings' not in plex_signin.SIGNUP_PAGES


# -- connect with plex, from my account --

def _member(name=None):
    db = web_server.get_database()
    return db.create_profile(name=name or f'member{_uid()}')


def _signed_in_as(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s['profile_id'] = pid
        s['login_authenticated'] = True
    return c


def test_connect_links_a_shared_friend_to_their_own_profile():
    """a friend the server is shared with signs in with a password and has no
    plex home user to pick. connecting proves their plex account instead"""
    db = web_server.get_database()
    pid = _member()
    plex_id = str(int(uuid4().int % 10**9))
    r = plex_signin.connect_profile(db, pid, PlexAccount(plex_id, 'maxnrose', 'their-server-token'))
    assert r.error is None and r.profile_id == pid
    assert db.get_profile_by_plex_account(plex_id)['id'] == pid
    link = db.get_profile_plex_home_user(pid)
    assert link['token'] == 'their-server-token' and link['title'] == 'maxnrose'
    # and plex sign-in with that account now lands on this profile
    again = plex_signin.sign_in(db, PlexAccount(plex_id, 'maxnrose', 'fresh'),
                                allow_create=False, default_can_download=False)
    assert again.profile_id == pid


def test_connect_refuses_what_it_should():
    db = web_server.get_database()
    pid, other = _member(), _member()
    taken = str(int(uuid4().int % 10**9))
    assert plex_signin.connect_profile(db, other, PlexAccount(taken, 'a', 'tok')).error is None
    # one plex account, one profile
    r = plex_signin.connect_profile(db, pid, PlexAccount(taken, 'a', 'tok'))
    assert r.error and 'another' in r.error and db.get_profile_by_plex_account(taken)['id'] == other
    # no access to this server
    assert 'access' in plex_signin.connect_profile(db, pid, PlexAccount('5', 'b', None)).error
    # the owner's account is the admin's, not a member's
    r = plex_signin.connect_profile(db, pid, PlexAccount('6', 'owner', 'tok', owns_server=True))
    assert r.error and 'owner' in r.error
    assert db.get_profile_plex_home_user(pid) is None
    # the admin connecting the owner account: nothing to do, not an error
    assert plex_signin.connect_profile(db, 1, PlexAccount('6', 'owner', 'tok', owns_server=True)).error is None


def test_connect_moves_their_recorded_plays_into_their_pile():
    db = web_server.get_database()
    pid = _member()
    plex_id = str(int(uuid4().int % 10**9))
    db.insert_listening_events([{
        'track_id': f'rk-{plex_id}', 'title': 'Song', 'artist': f'Band{plex_id}', 'album': '',
        'played_at': '2026-10-06 10:00:00', 'duration_ms': 1, 'server_source': 'plex',
        'profile_id': 0, 'server_account_id': plex_id,
    }])
    plex_signin.connect_profile(db, pid, PlexAccount(plex_id, 'friend', 'tok'))
    conn = db._get_connection()
    try:
        owner = conn.execute("SELECT profile_id FROM listening_history WHERE artist = ?",
                             (f'Band{plex_id}',)).fetchone()[0]
    finally:
        conn.close()
    assert owner == pid


def test_connect_routes_full_flow(monkeypatch):
    _config(monkeypatch)
    acct = _stub_plex(monkeypatch, approve_after=1)
    pid = _member()
    c = _signed_in_as(pid)
    start = c.post('/api/profiles/me/plex-connect/start')
    assert start.status_code == 200 and start.get_json()['url'].startswith('https://app.plex.tv/')
    assert c.post('/api/profiles/me/plex-connect/check').get_json() == {'success': True, 'pending': True}
    done = c.post('/api/profiles/me/plex-connect/check').get_json()
    assert done['success'] and done['pending'] is False and done['title'] == acct.username
    assert web_server.get_database().get_profile_by_plex_account(acct.id)['id'] == pid


def test_connect_pin_belongs_to_the_profile_that_started_it(monkeypatch):
    """two profiles in one browser: the one that started it is the one linked"""
    _config(monkeypatch)
    acct = _stub_plex(monkeypatch, approve_after=0)
    first, second = _member(), _member()
    c = _signed_in_as(first)
    c.post('/api/profiles/me/plex-connect/start')
    with c.session_transaction() as s:
        s['profile_id'] = second
    assert c.post('/api/profiles/me/plex-connect/check').status_code == 400
    assert web_server.get_database().get_profile_by_plex_account(acct.id) is None


def test_connect_needs_a_profile_and_is_rate_limited(monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch)
    nobody = web_server.app.test_client()
    assert nobody.post('/api/profiles/me/plex-connect/start').status_code == 401
    c = _signed_in_as(_member())
    codes = [c.post('/api/profiles/me/plex-connect/start').status_code for _ in range(10)]
    assert codes[:8] == [200] * 8 and codes[8] == 429


# -- plex home: pick who's signing in (#2612) --

_HOME = [
    {'id': '1', 'title': 'Dad', 'thumb': 'https://plex.tv/a', 'protected': True, 'admin': True},
    {'id': '22', 'title': 'Kid', 'thumb': '', 'protected': False, 'admin': False},
]


def _stub_home(monkeypatch, *, pins=None):
    """the approved account is a plex home of Dad (pin 1234, owns the server)
    and Kid. switching hands back that person's own token, and the account
    read from a token is that person: Dad owns the server, Kid doesn't"""
    from core.security import plex_home
    pins = pins if pins is not None else {'1': '1234'}
    switched = []
    monkeypatch.setattr(plex_home, 'home_users', lambda token, account=None: [dict(u) for u in _HOME])

    def switch(token, user_id, pin='', account=None):
        assert token == 'acct-token'
        if pins.get(user_id) and pin != pins[user_id]:
            raise plex_home.WrongPin()
        switched.append((user_id, pin))
        return f'token-{user_id}'
    monkeypatch.setattr(plex_home, 'switch_home_user', switch)
    kid = PlexAccount(str(int(uuid4().int % 10**9)), f'Kid{_uid()}', 'kid-server-token')
    dad = PlexAccount('dad-id', 'Dad', 'dad-server-token', owns_server=True)
    accounts = {'token-22': kid, 'token-1': dad}
    monkeypatch.setattr(plex_signin, 'resolve_account', lambda token, machine: accounts[token])
    plex_home._reset_for_tests()
    return switched, kid


def _approved(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    client.post('/api/auth/plex/start')
    return client.post('/api/auth/plex/check').get_json()


def test_a_plex_home_is_offered_before_anyone_is_signed_in(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    body = client.post('/api/auth/plex/check').get_json()
    assert body['choose'] is True and body['pending'] is False
    # names, pictures and who has a pin: nothing else leaves the server
    assert body['users'] == [
        {'id': '1', 'title': 'Dad', 'thumb': 'https://plex.tv/a', 'protected': True},
        {'id': '22', 'title': 'Kid', 'thumb': '', 'protected': False},
    ]
    assert client.get(_GATED).status_code == 401


def test_picking_a_home_user_signs_in_as_them_not_the_home_admin(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    switched, kid = _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    r = client.post('/api/auth/plex/home', json={'user_id': '22'})
    body = r.get_json()
    assert r.status_code == 200 and body['success'] is True
    assert switched == [('22', '')]
    assert body['profile']['name'] == kid.username
    assert body['profile']['is_admin'] is False
    # their own profile, found again by their own plex identity next time
    profile = web_server.get_database().get_profile_by_plex_account(kid.id)
    assert profile and profile['id'] == body['profile']['id']
    assert client.get(_GATED).status_code == 200


def test_a_home_user_with_a_pin_needs_the_right_one(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    switched, _ = _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    assert client.post('/api/auth/plex/home', json={'user_id': '1'}).status_code == 400
    wrong = client.post('/api/auth/plex/home', json={'user_id': '1', 'pin': '0000'})
    assert wrong.status_code == 403 and 'PIN' in wrong.get_json()['error']
    assert client.get(_GATED).status_code == 401
    right = client.post('/api/auth/plex/home', json={'user_id': '1', 'pin': '1234'})
    assert right.status_code == 200
    # the server's owner is the admin, as with a plain plex sign-in
    assert right.get_json()['profile']['id'] == 1
    assert switched == [('1', '1234')]


def test_wrong_pins_run_out(client, monkeypatch):
    from core.security import plex_home
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    codes = [client.post('/api/auth/plex/home', json={'user_id': '1', 'pin': '0000'}).status_code
             for _ in range(plex_home.MAX_PIN_TRIES)]
    assert codes == [403] * plex_home.MAX_PIN_TRIES
    # used up: even the right pin needs a fresh plex sign-in now
    r = client.post('/api/auth/plex/home', json={'user_id': '1', 'pin': '1234'})
    assert r.status_code == 410 and r.get_json()['expired'] is True
    assert client.get(_GATED).status_code == 401


def test_the_pick_belongs_to_the_browser_plex_approved(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    stranger = web_server.app.test_client()
    r = stranger.post('/api/auth/plex/home', json={'user_id': '22'})
    assert r.status_code == 410
    assert stranger.get(_GATED).status_code == 401


def test_only_someone_from_that_home_can_be_picked(client, monkeypatch):
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    switched, _ = _stub_home(monkeypatch)
    client.post('/api/auth/plex/start')
    client.post('/api/auth/plex/check')
    assert client.post('/api/auth/plex/home', json={'user_id': '999'}).status_code == 400
    assert switched == []


def test_a_one_person_home_signs_straight_in(client, monkeypatch):
    from core.security import plex_home
    _config(monkeypatch)
    _stub_plex(monkeypatch, approve_after=0)
    monkeypatch.setattr(plex_home, 'home_users', lambda token, account=None: [dict(_HOME[1])])
    client.post('/api/auth/plex/start')
    body = client.post('/api/auth/plex/check').get_json()
    assert 'choose' not in body and body['success'] is True
    assert client.get(_GATED).status_code == 200
