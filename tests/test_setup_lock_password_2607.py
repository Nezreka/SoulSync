"""#2607: the wizard's last step, lock = password, on a fresh install.

set-password, then turn login mode on. a read of the admin's password that
failed (a busy database) used to come back as "no password", so the second
call said "set an admin password before enabling login mode" right after the
first one had set it, and the wizard went round in circles. both calls now
say what really happened.

hermetic: the suite's shared database, so the admin's password is put back,
the config writes land in a dict, and other tests' profiles don't count"""

from __future__ import annotations

import pytest

web_server = pytest.importorskip('web_server')


def _admin(db):
    """the admin's password and sign-out epoch (a password change moves the
    epoch on, which signs out every later test's session)"""
    conn = db._get_connection()
    try:
        row = conn.execute('SELECT password_hash, session_epoch FROM profiles WHERE id = 1').fetchone()
        return (row[0], row[1] or 0) if row else (None, 0)
    finally:
        conn.close()


def _put_admin(db, password_hash, epoch):
    from core.security import session_epoch
    conn = db._get_connection()
    try:
        conn.execute('UPDATE profiles SET password_hash = ?, session_epoch = ? WHERE id = 1',
                     (password_hash, epoch))
        conn.commit()
    finally:
        conn.close()
    session_epoch.forget(1)


@pytest.fixture
def fresh(monkeypatch):
    """the admin, signed in on a fresh install, login mode off, no password"""
    db = web_server.get_database()
    before_hash, before_epoch = _admin(db)
    _put_admin(db, None, before_epoch)
    web_server._login_limiter.reset()

    values = {'security.require_login': False}
    cm = web_server.config_manager
    real_get, real_set = cm.get, cm.set
    monkeypatch.setattr(cm, 'get', lambda k, d=None: values[k] if k in values else real_get(k, d))
    monkeypatch.setattr(cm, 'set', lambda k, v, *a, **kw: values.__setitem__(k, v)
                        if k.startswith('security.') else real_set(k, v, *a, **kw))
    # only the admin's own password is the question here: every other
    # profile the suite made has a way in
    real_methods = type(db).profile_sign_in_methods
    monkeypatch.setattr(type(db), 'profile_sign_in_methods',
                        lambda self, pid: real_methods(self, pid) if int(pid) == 1
                        else {'password': True, 'plex': False, 'oidc': False})
    # the one read for everybody goes by the same answers
    monkeypatch.setattr(type(db), 'all_profile_sign_in_methods', lambda self: {
        p['id']: self.profile_sign_in_methods(p['id']) for p in self.get_all_profiles()})
    monkeypatch.setattr('core.security.step_up.request_refusal', lambda *a, **k: None)

    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s.clear()
        s['profile_id'] = 1
        s['login_authenticated'] = True
        s['profile_epoch'] = before_epoch

    def again():
        """the session after a password change moved the epoch on"""
        with c.session_transaction() as s:
            s['profile_epoch'] = _admin(db)[1]
    c.again = again
    yield c, db, values
    _put_admin(db, before_hash, before_epoch)


def test_the_wizards_password_lock_goes_through(fresh):
    c, db, values = fresh
    r = c.post('/api/profiles/1/set-password', json={'password': 'longpassword1'})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]
    assert r.get_json() == {'success': True, 'has_password': True}
    assert db.profile_password_state(1) is True
    c.again()
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]
    assert values['security.require_login'] is True


def test_a_failed_read_isnt_called_a_missing_password(fresh, monkeypatch):
    c, db, values = fresh
    # the busy database: both reads fail
    monkeypatch.setattr(type(db), 'profile_has_password', lambda self, pid: False)
    monkeypatch.setattr(type(db), 'profile_password_state', lambda self, pid: None)
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 503, r.get_data(as_text=True)[:200]
    body = r.get_json()
    assert body['success'] is False
    assert 'Set an admin password' not in body['error']
    assert values['security.require_login'] is False


def test_a_read_that_recovers_goes_through(fresh, monkeypatch):
    c, db, values = fresh
    monkeypatch.setattr(type(db), 'profile_has_password', lambda self, pid: False)
    monkeypatch.setattr(type(db), 'profile_password_state', lambda self, pid: True)
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]


def test_no_password_still_refuses_login_mode(fresh):
    c, db, values = fresh
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 400, r.get_data(as_text=True)[:200]
    assert r.get_json()['error'] == 'Set an admin password before enabling login mode.'
    assert values['security.require_login'] is False


def test_set_password_says_so_when_it_didnt_stick(fresh, monkeypatch):
    c, db, values = fresh
    monkeypatch.setattr(type(db), 'set_profile_password', lambda self, pid, pw: True)
    r = c.post('/api/profiles/1/set-password', json={'password': 'longpassword1'})
    assert r.status_code == 503, r.get_data(as_text=True)[:200]
    body = r.get_json()
    assert body['success'] is False and body['has_password'] is False
