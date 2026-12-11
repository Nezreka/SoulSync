"""#2607: the wizard's last step, lock = password, on a fresh install.

set-password, then turn login mode on. a read of the admin's password that
failed (a busy database) used to come back as "no password", so the second
call said "set an admin password before enabling login mode" right after the
first one had set it, and the wizard went round in circles. both calls now
say what really happened."""

from __future__ import annotations

import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-2607-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'w.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')


@pytest.fixture
def fresh():
    """a fresh install mid-setup, the guest on (the suite's own config)"""
    cm = web_server.config_manager
    cm.set('security.require_login', False)
    db = web_server.get_database()
    db.set_profile_password(1, '')
    from core.guest import ensure_guest
    ensure_guest(db, login_required=False)
    c = web_server.app.test_client()
    c.post('/api/settings', json={'setup': {'in_progress': True}})
    yield c, db, cm
    cm.set('security.require_login', False)


def test_the_wizards_password_lock_goes_through(fresh):
    c, db, cm = fresh
    assert c.put('/api/profiles/1', json={'name': 'Tobias', 'avatar_color': '#10b981'}).status_code == 200
    r = c.post('/api/profiles/1/set-password', json={'password': 'longpassword1'})
    assert r.status_code == 200 and r.get_json() == {'success': True, 'has_password': True}
    assert db.profile_password_state(1) is True
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]
    assert cm.get('security.require_login') is True


def test_a_failed_read_isnt_called_a_missing_password(fresh, monkeypatch):
    c, db, cm = fresh
    # set through the route, as the wizard does (that counts as proof it's you)
    assert c.post('/api/profiles/1/set-password', json={'password': 'longpassword1'}).status_code == 200
    monkeypatch.setattr(type(db), 'profile_password_state', lambda self, pid: None)
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 503
    body = r.get_json()
    assert body['success'] is False
    assert 'Set an admin password' not in body['error']
    assert not cm.get('security.require_login')


def test_no_password_still_refuses_login_mode(fresh):
    c, db, cm = fresh
    r = c.post('/api/settings', json={'security': {'require_login': True}})
    assert r.status_code == 400
    assert r.get_json()['error'] == 'Set an admin password before enabling login mode.'
    assert not cm.get('security.require_login')


def test_set_password_says_so_when_it_didnt_stick(fresh, monkeypatch):
    c, db, cm = fresh
    monkeypatch.setattr(type(db), 'set_profile_password', lambda self, pid, pw: True)
    r = c.post('/api/profiles/1/set-password', json={'password': 'longpassword1'})
    assert r.status_code == 503
    body = r.get_json()
    assert body['success'] is False and body['has_password'] is False
