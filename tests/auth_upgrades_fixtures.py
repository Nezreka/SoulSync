"""shared bits for the auth upgrade tests (step-up, per-profile keys, oidc
public client and sign-out, auth proxy profiles). no provider and no proxy
is ever real: discovery and the token endpoint are stubbed, and the proxy
is a header plus REMOTE_ADDR on the test client."""

from __future__ import annotations

import base64
import json
import time
from uuid import uuid4

import requests

ISSUER = 'https://id.example.test'
DOC = {
    'issuer': ISSUER,
    'authorization_endpoint': f'{ISSUER}/authorize',
    'token_endpoint': f'{ISSUER}/api/oidc/token',
    'userinfo_endpoint': f'{ISSUER}/api/oidc/userinfo',
    'end_session_endpoint': f'{ISSUER}/logout',
    'code_challenge_methods_supported': ['S256'],
}


def uid():
    return uuid4().hex[:8]


def identity(sub):
    return f'{ISSUER}|{sub}'


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()  # noqa: E731
    return f"{enc({'alg': 'RS256', 'typ': 'JWT'})}.{enc(claims)}.c2ln"


class Resp:
    def __init__(self, data, status=200):
        self._data = data
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'HTTP {self.status_code}')

    def json(self):
        return self._data


class Provider:
    """a fake provider. records every token call so a test can see what
    soulsync sent (a secret or not)"""

    def __init__(self, sub, groups=None, username=None, auth_time='now'):
        self.sub = sub
        self.groups = groups
        self.username = username or f'user-{sub}'
        self.nonce = None
        self.auth_time = auth_time
        self.calls = []
        self.last_id_token = None

    def post(self, url, data=None, auth=None, timeout=None, headers=None):
        self.calls.append({'url': url, 'data': dict(data or {}), 'auth': auth})
        claims = {'iss': ISSUER, 'aud': 'soulsync', 'sub': self.sub, 'exp': time.time() + 300,
                  'iat': time.time(), 'nonce': self.nonce, 'preferred_username': self.username}
        if self.auth_time == 'now':
            claims['auth_time'] = time.time()
        elif self.auth_time is not None:
            claims['auth_time'] = self.auth_time
        if self.groups is not None:
            claims['groups'] = list(self.groups)
        self.last_id_token = jwt(claims)
        return Resp({'access_token': 'at-0', 'id_token': self.last_id_token, 'expires_in': 3600,
                     'refresh_token': 'rt-0', 'token_type': 'Bearer'})

    def get(self, url, timeout=None, headers=None):
        info = {'sub': self.sub, 'preferred_username': self.username}
        if self.groups is not None:
            info['groups'] = list(self.groups)
        return Resp(info)


def patch_config(monkeypatch, web_server, **values):
    """config_manager.get answers these first. keys look like security_x for
    security.x, so callers can pass them as keywords"""
    real_get = web_server.config_manager.get
    table = {k.replace('__', '.'): v for k, v in values.items()}
    monkeypatch.setattr(web_server.config_manager, 'get',
                        lambda k, d=None: table[k] if k in table else real_get(k, d))
    return table


def snapshot(web_server):
    with web_server.get_database()._get_connection() as conn:
        cols = {c[1] for c in conn.execute('PRAGMA table_info(profiles)').fetchall()}
        pick = [c for c in ('password_hash', 'pin_hash', 'oidc_identity', 'session_epoch', 'proxy_user',
                            'is_admin', 'disabled') if c in cols]
        rows = conn.execute(f"SELECT id, {', '.join(pick)} FROM profiles").fetchall()
        return pick, {r['id']: tuple(r[c] for c in pick) for r in rows}


def restore(web_server, snap):
    """the worker's database is shared with other test modules: put profiles
    back, drop the ones a test made and every per-profile key"""
    pick, rows = snap
    with web_server.get_database()._get_connection() as conn:
        for pid, values in rows.items():
            conn.execute(f"UPDATE profiles SET {', '.join(c + ' = ?' for c in pick)} WHERE id = ?",
                         (*values, pid))
        keep = ','.join(str(int(i)) for i in rows) or '0'
        conn.execute(f'DELETE FROM profiles WHERE id NOT IN ({keep})')
        try:
            conn.execute('DELETE FROM profile_api_keys')
        except Exception:  # noqa: BLE001 - table not made yet
            pass
        conn.commit()


def signed_in(client, web_server, pid, *, fresh=False):
    """a browser signed in as pid (a device row, like any sign-in)"""
    db = web_server.get_database()
    device = 'dev-' + uid()
    assert db.add_profile_device(device, pid, 'test', '127.0.0.1')
    with client.session_transaction() as s:
        s['login_authenticated'] = True
        s['profile_id'] = pid
        s['profile_epoch'] = (db.get_profile(pid) or {}).get('session_epoch', 0)
        s['device_id'] = device
        s['device_owner'] = pid
        if fresh:
            s['reauth_at'] = time.time()
            s['reauth_pid'] = pid
    return device


def member(web_server, name=None, **cols):
    db = web_server.get_database()
    pid = db.create_profile(name=name or ('M-' + uid()))
    if cols:
        db.update_profile(pid, **cols)
    return pid
