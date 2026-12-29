"""Chat API errors the server owns speak the request's language while a test or
a script outside a request keeps the English fallback.

`chat.server.*` keys have no `t()` call site in the frontend (the errors are
resolved server-side at the API boundary), so these checks are what keep a new
sentence from shipping English-only.
"""

from __future__ import annotations

import re
from pathlib import Path

from flask import Flask, g

from core import i18n
from core.chat_i18n import text

_APP = Flask(__name__)
_SRC = Path(__file__).resolve().parents[1] / 'api' / 'chat.py'


def _as(lang: str):
    ctx = _APP.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def _error_keys() -> list[str]:
    body = _SRC.read_text(encoding='utf-8')
    return sorted(set(re.findall(r'_err\(\s*"([A-Za-z0-9]+)"', body)))


def test_every_error_key_exists_in_both_locales():
    keys = _error_keys()
    assert len(keys) >= 60, len(keys)
    for key in keys:
        full = 'chat.server.errors.' + key
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert ru != en, full


def test_the_plain_text_labels_exist_in_both_locales():
    for segment in ('overlay', 'file', 'reply', 'edit', 'np', 'want'):
        full = 'chat.server.plainWhat.' + segment
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert ru != en, full


def test_an_error_is_translated_at_the_api_boundary():
    ctx = _as('ru')
    try:
        assert text('chat.server.errors.notInRoom', 'Not in that room') == 'Вы не в этой комнате'
        assert text(
            'chat.server.errors.joinRoom', "Could not join room 'x'", room='x'
        ) == 'Не удалось войти в комнату «x»'
        assert text(
            'chat.server.errors.connectFailed', 'Couldn\'t connect to x', user='x'
        ).startswith('Не удалось подключиться к x')
    finally:
        ctx.pop()
    ctx = _as('en')
    try:
        assert text('chat.server.errors.notInRoom', 'Not in that room') == 'Not in that room'
    finally:
        ctx.pop()


def test_no_request_context_keeps_the_english():
    assert text('chat.server.errors.notInRoom', 'Not in that room') == 'Not in that room'
    assert text('chat.server.errors.noSuchThing', 'Fallback text') == 'Fallback text'
