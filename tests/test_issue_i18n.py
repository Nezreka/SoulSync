"""Issue words the server owns: fix-action labels, timeline events and API
errors come out in the request's language, while the DB keeps its English.

`issues.server.*` keys have no `t()` call site in the frontend (the labels and
events are resolved server-side at the API boundary), so the completeness
checks here are what keep a new sentence from shipping English-only.
"""

from __future__ import annotations

from flask import Flask, g

from core import i18n
from core.issues import activity, messages, service


_app = Flask(__name__)


def _as(lang):
    ctx = _app.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def _en():
    return _as('en')


def _ru():
    return _as('ru')


def test_every_fix_label_exists_in_both_locales():
    for category, (tool_id, english) in activity.FIX_ACTIONS.items():
        segment = messages._FIX_KEYS[category]
        full = 'issues.server.fix.' + segment
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert en == english, full
        assert ru != en, full


def test_every_category_has_a_fix_key():
    for category in activity.FIX_ACTIONS:
        assert category in messages._FIX_KEYS, category


def test_every_event_exists_in_both_locales():
    for english, segment in messages._EVENT_KEYS.items():
        full = 'issues.server.events.' + segment
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert en == english, full
        assert ru != en, full
    for key in ('statusSet', 'prioritySet'):
        full = 'issues.server.events.' + key
        assert i18n.lookup('en', full) is not None, full
        assert i18n.lookup('ru', full) is not None, full


def test_the_status_and_priority_words_are_in_both_locales():
    for segment in messages._STATUS_KEYS.values():
        full = 'issues.statuses.' + segment
        assert i18n.lookup('en', full) is not None, full
        assert i18n.lookup('ru', full) is not None, full
    for segment in messages._PRIORITY_KEYS.values():
        full = 'issues.priorities.' + segment
        assert i18n.lookup('en', full) is not None, full
        assert i18n.lookup('ru', full) is not None, full


def test_fix_action_speaks_the_request_language():
    ctx = _ru()
    try:
        assert activity.fix_action('wrong_track') == {
            'id': 'reidentify',
            'label': 'Переидентифицировать трек',
        }
        assert activity.fix_action('audio_quality')['label'] == 'Найти копию получше'
    finally:
        ctx.pop()
    ctx = _en()
    try:
        assert activity.fix_action('wrong_track')['label'] == 'Re-identify track'
        assert activity.fix_action('other') is None
    finally:
        ctx.pop()


def test_timeline_events_read_in_russian_and_stay_english_in_the_db():
    ctx = _ru()
    try:
        assert messages.localize_event('marked this fixed') == 'отметил это исправленным'
        assert messages.localize_event('set the priority to high') == 'изменил приоритет на «Высокий»'
        assert messages.localize_event('set the status to in_progress') == (
            'изменил статус на «В работе»'
        )
        assert messages.localize_event('changed the category') == 'сменил категорию'
        # a comment a person typed is left exactly as typed
        assert messages.localize_event('on it') == 'on it'
    finally:
        ctx.pop()
    ctx = _en()
    try:
        note = {'status': 'open', 'priority': 'normal'}
        for line in activity.timeline_events(note, {'priority': 'high'}):
            assert messages.localize_event(line) == line
    finally:
        ctx.pop()


def test_localize_comment_touches_only_events():
    ctx = _ru()
    try:
        event = service.localize_comment({'id': 1, 'kind': 'event', 'body': 'reopened this'})
        assert event['body'] == 'переоткрыл это'
        said = {'id': 2, 'kind': 'comment', 'body': 'reopened this'}
        assert service.localize_comment(said)['body'] == 'reopened this'
    finally:
        ctx.pop()


def test_every_error_key_exists_in_both_locales():
    keys = [
        'adminOnly', 'badCategory', 'badEntityType', 'badEntityTypeShort', 'badPriority',
        'badStatus', 'couldNotFile', 'couldNotUpdate', 'forbidden', 'idsMustBeNumbers',
        'invalidCategory', 'issueNotFound', 'noData', 'notFound', 'notFoundShort',
        'nothingToChange', 'nothingToUpdate', 'ownerFieldsOnly', 'pickIssuesFirst',
        'requiredFields', 'titleAndEntityRequired', 'titleEmpty', 'titleRequired',
        'unknownCategory', 'writeFirst',
    ]
    for key in keys:
        full = 'issues.server.errors.' + key
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert ru != en, full


def test_an_error_is_translated_at_the_api_boundary():
    ctx = _ru()
    try:
        assert service._err('writeFirst', 'Write something first') == 'Сначала напишите что-нибудь'
        assert service._err('issueNotFound', 'Issue not found') == 'Проблема не найдена'
    finally:
        ctx.pop()
    ctx = _en()
    try:
        assert service._err('writeFirst', 'Write something first') == 'Write something first'
    finally:
        ctx.pop()


def test_no_request_context_keeps_the_english():
    assert messages.fix_action_label('wrong_track', 'Re-identify track') == 'Re-identify track'
    assert messages.localize_event('marked this fixed') == 'marked this fixed'
    assert service._err('writeFirst', 'Write something first') == 'Write something first'
