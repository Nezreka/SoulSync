"""Skip reasons: the engine and handlers store English, the API speaks the
request's language, and every known reason has a catalog entry in both locales.

`automations.server.skip.*` keys have no `t()` call site in the frontend (the
reasons are resolved server-side at the API boundary), so the completeness
check here is what keeps a new reason from shipping English-only.
"""

from __future__ import annotations

import json

from flask import Flask, g

from core import i18n
from core.automation import api as automation_api
from core.automation import reason_i18n

_app = Flask(__name__)


def _ru():
    ctx = _app.test_request_context('/')
    ctx.push()
    g.soulsync_lang = 'ru'
    return ctx


def test_every_fixed_reason_key_exists_in_both_locales():
    for english, key in reason_i18n._FIXED.items():
        full = reason_i18n.PREFIX + key
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert en == english, full
        assert ru != en, full


def test_every_template_key_exists_in_both_locales():
    keys = ['paused', 'sideMusic', 'sideVideo', 'sideGames', 'actionAlreadyRunning',
            'actionIsAlreadyRunning', 'jobRetired', 'jobSwitchedOffInTools',
            'featureHiddenPaused', 'featureAudiobooks', 'featurePodcasts', 'featureVideo',
            'featureGames', 'featureMusic']
    for key in keys:
        full = reason_i18n.PREFIX + key
        en = i18n.lookup('en', full)
        ru = i18n.lookup('ru', full)
        assert en is not None, full
        assert ru is not None, full
        assert ru != en, full
    for base in ('allTracksUnchanged', 'noIdentifiedTracks'):
        for form in ('one', 'other'):
            full = f'{reason_i18n.PREFIX}{base}_{form}'
            assert i18n.lookup('en', full) is not None, full
        for form in ('one', 'few', 'many', 'other'):
            full = f'{reason_i18n.PREFIX}{base}_{form}'
            assert i18n.lookup('ru', full) is not None, full


def test_english_is_the_stored_reason_byte_for_byte():
    samples = [
        'music automations are paused',
        'Duplicate cleaner already running',
        'Scan already being tracked',
        'scan_library already running',
        'scan_library is already running',
        "All 12 tracks unchanged since last sync",
        'No identified tracks to sync (3 tracks need identification first)',
        "'quality_check' was retired; the Library now does its work continuously",
        'Lossy Converter is switched off in Tools',
        'podcasts is hidden for everyone and paused',
    ]
    for reason in samples:
        assert reason_i18n.localize_reason(reason) == reason


def test_a_russian_request_translates_the_known_reasons():
    ctx = _ru()
    try:
        assert reason_i18n.localize_reason('music automations are paused') == (
            'Автоматизации музыки на паузе')
        assert reason_i18n.localize_reason('Duplicate cleaner already running') == (
            'Очистка дубликатов уже выполняется')
        assert reason_i18n.localize_reason('scan_library already running') == (
            'scan_library уже выполняется')
        assert reason_i18n.localize_reason('scan_library is already running') == (
            'scan_library уже выполняется')
        assert reason_i18n.localize_reason(
            "'quality_check' was retired; the Library now does its work continuously") == (
            'Задача «quality_check» упразднена: библиотека теперь работает непрерывно')
        assert reason_i18n.localize_reason('Lossy Converter is switched off in Tools') == (
            'Lossy Converter отключена в «Инструментах»')
        assert reason_i18n.localize_reason('podcasts is hidden for everyone and paused') == (
            'подкасты скрыта для всех и поставлена на паузу')
    finally:
        ctx.pop()


def test_counted_reasons_decline_in_russian():
    ctx = _ru()
    try:
        assert reason_i18n.localize_reason('All 1 tracks unchanged since last sync') == (
            'С прошлой синхронизации без изменений остался 1 трек')
        assert reason_i18n.localize_reason('All 3 tracks unchanged since last sync') == (
            'С прошлой синхронизации без изменений осталось 3 трека')
        assert reason_i18n.localize_reason('All 12 tracks unchanged since last sync') == (
            'С прошлой синхронизации без изменений осталось 12 треков')
        assert reason_i18n.localize_reason(
            'No identified tracks to sync (2 tracks need identification first)') == (
            'Нет опознанных треков для синхронизации (сначала нужно опознать 2 трека)')
    finally:
        ctx.pop()


def test_an_unknown_reason_is_left_alone_in_every_language():
    ctx = _ru()
    try:
        assert reason_i18n.localize_reason('Something nobody has seen yet') == (
            'Something nobody has seen yet')
        # error text is a diagnostic, never a reason the catalogs know
        assert reason_i18n.localize_reason("database is locked") == 'database is locked'
        assert reason_i18n.localize_reason('') == ''
        assert reason_i18n.localize_reason(None) is None
    finally:
        ctx.pop()


def test_only_skipped_results_are_touched_and_the_input_is_not_mutated():
    skipped = {'status': 'skipped', 'reason': 'Scan already being tracked'}
    ctx = _ru()
    try:
        out = reason_i18n.localize_result(skipped)
        assert out['reason'] == 'Сканирование уже отслеживается'
        assert skipped['reason'] == 'Scan already being tracked'  # untouched
        assert reason_i18n.localize_result({'status': 'error', 'reason': 'Timed out'}) == {
            'status': 'error', 'reason': 'Timed out'}
        assert reason_i18n.localize_result({'status': 'completed', 'reason': 'x'}) == {
            'status': 'completed', 'reason': 'x'}
        assert reason_i18n.localize_result(None) is None
    finally:
        ctx.pop()


def test_the_list_payload_carries_the_translated_skip_reason():
    """The stored row keeps English; only the hydrated payload is translated."""
    row = {
        'id': 7,
        'name': 'Auto-Process Wishlist',
        'trigger_type': 'schedule',
        'trigger_config': '{}',
        'action_type': 'process_wishlist',
        'action_config': '{}',
        'notify_type': None,
        'notify_config': '{}',
        'then_actions': '[]',
        'last_result': json.dumps({'status': 'skipped', 'reason': 'music automations are paused'}),
        'owned_by': None,
    }
    assert automation_api._hydrate_automation(dict(row))['last_result']['reason'] == (
        'music automations are paused')
    ctx = _ru()
    try:
        hydrated = automation_api._hydrate_automation(dict(row))
        assert hydrated['last_result']['reason'] == (
            'Автоматизации музыки на паузе')
    finally:
        ctx.pop()
    # the row the caller keeps still holds the English
    assert json.loads(row['last_result'])['reason'] == 'music automations are paused'


def test_the_history_payload_translates_the_skipped_summary_and_reason():
    """A skipped run's summary is the same words as its reason; both follow the
    request language, the stored row stays English."""
    stored = {'status': 'skipped', 'reason': 'music automations are paused'}
    entry = {
        'id': 1,
        'status': 'skipped',
        'summary': 'music automations are paused',
        'result_json': json.dumps(stored),
        'log_lines': None,
    }

    class _DB:
        def get_automation_run_history(self, automation_id, limit=50, offset=0):
            return {'history': [dict(entry)], 'total': 1}

    english = automation_api.get_history(_DB(), 1, limit=5, offset=0)['history'][0]
    assert english['summary'] == 'music automations are paused'
    assert english['result_json']['reason'] == 'music automations are paused'

    ctx = _ru()
    try:
        out = automation_api.get_history(_DB(), 1, limit=5, offset=0)['history'][0]
        assert out['summary'] == 'Автоматизации музыки на паузе'
        assert out['result_json']['reason'] == 'Автоматизации музыки на паузе'
    finally:
        ctx.pop()
