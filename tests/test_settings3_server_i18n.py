"""Server-side Settings words of part three: the Devices verdicts and pairing
answers, the Tasks list, the database maintenance and backups, the plugins
permissions and errors, the sign-in/security refusals, the weather conditions
and the API key/log-level messages speak the request's language, and outside a
request they keep today's English byte for byte.

These keys (`settings.server.devices.*`, `.tasks.*`, `.activity.*`,
`.database.*`, `.settings.*`, `.plugins.*`, `.security.*`, `.weather.*`,
`.readmeabook.*`) are relabelled server-side at the boundary — no frontend
`t()` call site — so these checks are what keeps a new sentence from shipping
English-only.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Flask, g

from core import database_i18n, devices_i18n, plugins_i18n, security_i18n, tasks_i18n
from core.connect import remote_guide

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / 'webui' / 'src' / 'i18n' / 'locales'
APP = Flask(__name__)

AREAS = ('devices', 'tasks', 'activity', 'database', 'settings', 'plugins',
         'security', 'weather', 'readmeabook')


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


def _as(lang: str):
    ctx = APP.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def test_the_part_three_areas_carry_the_same_keys_in_both_catalogs():
    en, ru = _catalog('en'), _catalog('ru')
    for area in AREAS:
        prefix = f'settings.server.{area}.'
        en_keys = {key for key in en if key.startswith(prefix)}
        ru_keys = {key for key in ru if key.startswith(prefix)}
        assert en_keys, area
        assert en_keys == ru_keys, area
        assert all(isinstance(en[key], str) and en[key] for key in en_keys), area
        assert all(isinstance(ru[key], str) and ru[key] for key in ru_keys), area
    assert len([key for key in en if key.startswith('settings.server.devices.')]) >= 200
    assert len([key for key in en if key.startswith('settings.server.tasks.')]) >= 60
    assert len([key for key in en if key.startswith('settings.server.database.')]) >= 70


def test_the_task_and_activity_words_keep_english_outside_a_request():
    assert tasks_i18n.task_text('labels.libraryMaintenance', 'Library maintenance') == (
        'Library maintenance')
    assert tasks_i18n.task_text('controls.stop', 'Stop') == 'Stop'
    assert tasks_i18n.activity_text('errors.clearPlayLogFailed', "Couldn't clear the play log.") == (
        "Couldn't clear the play log.")
    message = "Jellyfin couldn't show the message (403)."
    assert tasks_i18n.activity_error(message) == message
    assert tasks_i18n.activity_error('some unknown refusal') == 'some unknown refusal'


def test_the_task_and_activity_words_speak_the_request_language():
    ru = _catalog('ru')
    message = "Jellyfin couldn't show the message (403)."
    ctx = _as('ru')
    try:
        assert tasks_i18n.task_text('labels.libraryMaintenance', 'Library maintenance') == (
            ru['settings.server.tasks.labels.libraryMaintenance'])
        assert tasks_i18n.task_text('controls.stop', 'Stop') == (
            ru['settings.server.tasks.controls.stop'])
        assert tasks_i18n.activity_text(
            'errors.clearPlayLogFailed', "Couldn't clear the play log.") == (
            ru['settings.server.activity.errors.clearPlayLogFailed'])
        assert tasks_i18n.activity_error(message) == (
            ru['settings.server.activity.errors.jellyfinShowFailed'].replace('{{code}}', '403'))
    finally:
        ctx.pop()


def test_the_database_words_speak_the_request_language():
    assert database_i18n.db_text('backups.sayHowMany', 'Say how many backups to keep.') == (
        'Say how many backups to keep.')
    message = 'Backup failed. See the server log.'
    assert database_i18n.localize_backup_error(message) == message
    assert database_i18n.localize_backup_error('something else') == 'something else'

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        assert database_i18n.db_text('backups.sayHowMany', 'Say how many backups to keep.') == (
            ru['settings.server.database.backups.sayHowMany'])
        assert database_i18n.localize_backup_error(message) == (
            ru['settings.server.database.errors.backupFailed'])
        # a sentence nothing knows stays as it came
        assert database_i18n.localize_backup_error('something else') == 'something else'
    finally:
        ctx.pop()


def test_the_devices_verdict_speaks_the_request_language():
    plain = remote_guide.verdict(
        router={'ip': '100.64.0.1'},
        public_ip=None,
        upnp={},
        probe=None,
        tailscale={'state': 'off'},
        tunnel=None,
        remote_url='',
    )
    assert plain['state'] == 'blocked'
    assert plain['title'] == 'No, not from outside your home'

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        out = remote_guide.verdict(
            router={'ip': '100.64.0.1'},
            public_ip=None,
            upnp={},
            probe=None,
            tailscale={'state': 'off'},
            tunnel=None,
            remote_url='',
        )
    finally:
        ctx.pop()
    # the verdict code the page branches on never changes language
    assert out['state'] == 'blocked'
    assert out['title'] == ru['settings.server.devices.reach.blocked.title']
    assert out['reasons'][0]['id'] == 'cgnat'
    assert out['reasons'][0]['words'] == ru['settings.server.devices.reach.reasons.cgnat'].replace(
        '{{router_ip}}', '100.64.0.1')


def test_the_plugin_and_signin_words_speak_the_request_language():
    assert plugins_i18n._t('errors.api.notHere', "That plugin isn't here") == (
        "That plugin isn't here")
    refusal = "Couldn't reach the sign-in provider. Try again in a moment."
    assert security_i18n.localize_signin_error(refusal) == refusal
    assert security_i18n.localize_signin_error('some unknown refusal') == 'some unknown refusal'

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        assert plugins_i18n._t('errors.api.notHere', "That plugin isn't here") == (
            ru['settings.server.plugins.errors.api.notHere'])
        assert security_i18n.localize_signin_error(refusal) == (
            ru['settings.server.security.signIn.providerUnreachable'])
        assert security_i18n.localize_signin_error("The provider's issuer must use https") == (
            ru['settings.server.security.signIn.providerMustUseHttps'].replace(
                '{{what}}', 'issuer'))
    finally:
        ctx.pop()


def test_the_weather_conditions_speak_the_request_language():
    from api import sidebar_weather as W

    assert W.condition_text(0) == 'Clear sky'
    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        assert W.condition_text(0) == ru['settings.server.weather.conditions.clearSky']
        assert W.condition_text('nope') == ru['settings.server.weather.conditions.unknown']
    finally:
        ctx.pop()
    assert W.condition_text('nope') == 'Unknown'


def test_a_known_code_is_never_a_word():
    # prefixes and ids are plain codes, the catalog only carries their sentences
    en, ru = _catalog('en'), _catalog('ru')
    for key in en:
        if key.startswith('settings.server.devices.'):
            # every devices key has a Russian value unless it is a brand both ways
            if en[key] == ru[key]:
                assert key in (
                    'settings.server.devices.reach.guidance.cloudflareTunnel.title',
                    'settings.server.devices.reach.guidance.tailscale.title',
                    'settings.server.devices.addresses.itemWhy',
                ), key
    assert devices_i18n.PREFIX == 'settings.server.devices.'
