"""Server-side Settings words: connection-test results, MetaSync API errors and
the verify endpoint's own lines speak the request's language, and outside a
request they keep today's English byte for byte.

`settings.server.*` keys have no `t()` call site in the frontend (they are
resolved server-side at the API boundary), so these checks are what keep a new
sentence from shipping English-only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from flask import Flask, g

from core import connection_test, i18n, settings_i18n
from core.settings_i18n import text

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / 'webui' / 'src' / 'i18n' / 'locales'
APP = Flask(__name__)

_CONN_KEY = re.compile(r"_msg\(\s*'([A-Za-z0-9]+)'")
_FULL_KEY = re.compile(r"""['"](settings\.server\.[A-Za-z0-9_.]+)['"]""")


def _flatten(tree: dict, prefix: str = '') -> dict[str, str]:
    out: dict[str, str] = {}
    for key, value in tree.items():
        path = f'{prefix}.{key}' if prefix else key
        if isinstance(value, dict):
            out.update(_flatten(value, path))
        else:
            out[path] = value
    return out


def _catalog(lang: str) -> dict[str, str]:
    path = LOCALES / lang / 'settings.server.json'
    return _flatten(json.loads(path.read_text(encoding='utf-8')))


def _code_keys() -> set[str]:
    keys: set[str] = set()
    conn = (REPO / 'core' / 'connection_test.py').read_text(encoding='utf-8')
    for match in _CONN_KEY.finditer(conn):
        keys.add('settings.server.conn.' + match.group(1))
    for rel in ('api/metasync_settings.py', 'web_server.py'):
        body = (REPO / rel).read_text(encoding='utf-8')
        for match in _FULL_KEY.finditer(body):
            keys.add(match.group(1))
    return keys


def _as(lang: str):
    ctx = APP.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def _no_config(monkeypatch):
    monkeypatch.setattr(connection_test.config_manager, 'get', lambda key, default=None: {})
    monkeypatch.setattr(connection_test.config_manager, 'set', lambda *args, **kwargs: None)


def test_the_en_and_ru_catalogs_carry_the_same_keys():
    en, ru = _catalog('en'), _catalog('ru')
    assert en and set(en) == set(ru)
    assert all(isinstance(value, str) and value for value in en.values())
    assert all(isinstance(value, str) and value for value in ru.values())
    differing = [key for key in en if en[key] != ru[key]]
    # console names, a couple of BIOS lines (part two) and the reach guide's tool
    # names (part three) are product names both ways; one placeholder-only
    # template has no words at all
    same = sorted(set(en) - set(differing))
    allowed = (
        'settings.server.bios.systems.',
        'settings.server.bios.files.',
        'settings.server.devices.reach.guidance.cloudflareTunnel.title',
        'settings.server.devices.reach.guidance.tailscale.title',
        'settings.server.devices.addresses.itemWhy',
    )
    for key in same:
        assert key.startswith(allowed), key


def test_every_key_the_code_uses_exists_in_both_catalogs():
    en, ru = _catalog('en'), _catalog('ru')
    keys = _code_keys()
    assert len(keys) >= 150, len(keys)
    for key in sorted(keys):
        assert key in en, key
        assert key in ru, key
        assert i18n.lookup('en', key) is not None, key
        assert i18n.lookup('ru', key) is not None, key


def test_the_helper_keeps_english_outside_a_request_and_translates_inside():
    assert text('settings.server.conn.unknownService', 'Unknown service.') == 'Unknown service.'
    assert text('settings.server.conn.unknownService', 'Unknown service.', 'ru') == 'Неизвестный сервис.'
    assert text('settings.server.conn.noSuchKey', 'Fallback text') == 'Fallback text'

    ctx = _as('ru')
    try:
        assert text('settings.server.conn.unknownService', 'Unknown service.') == 'Неизвестный сервис.'
        assert text('settings.server.conn.jellyfinConnected', 'Successfully connected to Jellyfin server: x',
                    server='x') == 'Подключено к серверу Jellyfin: x'
    finally:
        ctx.pop()

    ctx = _as('en')
    try:
        assert text('settings.server.conn.unknownService', 'Unknown service.') == 'Unknown service.'
    finally:
        ctx.pop()


def test_a_connection_test_answer_speaks_the_request_language(monkeypatch):
    _no_config(monkeypatch)
    assert connection_test.run_service_test('navidrome', {}) == (
        False, 'Missing Navidrome URL, username, or password.')
    # the thread-pool path passes the language explicitly: no request context
    assert connection_test.run_service_test('navidrome', {}, 'ru') == (
        False, 'Не хватает URL, имени пользователя или пароля Navidrome.')

    ctx = _as('ru')
    try:
        assert connection_test.run_service_test('navidrome', {}) == (
            False, 'Не хватает URL, имени пользователя или пароля Navidrome.')
    finally:
        ctx.pop()
