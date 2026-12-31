"""Server-side Settings words of part two: the People permission catalogue (labels,
help lines, group headings, mode words, refusal messages), the BIOS checklist and
the Whisper subtitles status speak the request's language, and outside a request
they keep today's English byte for byte.

These keys (`settings.server.people.*`, `settings.server.bios.*`,
`settings.server.whisper.*`) have no `t()` call site in the frontend — they are
relabelled server-side at the API boundary — so these checks are what keeps a new
sentence from shipping English-only.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Flask, g

from core import i18n, people_i18n
from core import permissions as P
from core.games import bios_i18n
from core.video.subtitles import whisper_i18n
from core.video.subtitles.providers import whisper as W

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / 'webui' / 'src' / 'i18n' / 'locales'
APP = Flask(__name__)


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


def _slug(value: str) -> str:
    out = ''.join(ch if ch.isalnum() else '_' for ch in str(value)).strip('_')
    return out.lower() or 'x'


def test_the_en_and_ru_catalogs_carry_the_same_keys():
    en, ru = _catalog('en'), _catalog('ru')
    assert en and set(en) == set(ru)
    assert all(isinstance(value, str) and value for value in en.values())
    assert all(isinstance(value, str) and value for value in ru.values())
    same = sorted(key for key in en if en[key] == ru[key])
    # console names, a couple of BIOS lines and the reach guide's tool names are
    # product names both ways; one placeholder-only template has no words at all
    allowed_same = (
        'settings.server.bios.systems.',
        'settings.server.bios.files.',
        'settings.server.devices.reach.guidance.cloudflareTunnel.title',
        'settings.server.devices.reach.guidance.tailscale.title',
        'settings.server.devices.addresses.itemWhy',
    )
    for key in same:
        assert key.startswith(allowed_same), key


def test_every_key_the_people_catalogue_needs_exists_in_both_catalogs():
    en, ru = _catalog('en'), _catalog('ru')
    payload = P.catalogue_payload(anime=True)
    keys = set()
    for cat in payload['categories']:
        keys.add(f'settings.server.people.cats.{cat["id"]}.label')
        keys.add(f'settings.server.people.cats.{cat["id"]}.help')
    for row in payload['rows']:
        rid = _slug(row['id'].replace('.', '_'))
        keys.add(f'settings.server.people.rows.{rid}.label')
        keys.add(f'settings.server.people.rows.{rid}.help')
        if row.get('group'):
            keys.add(f'settings.server.people.groups.{_slug(row["group"])}')
    for word in ('Auto-approve', 'Require approval', 'Requests off', 'Follow only'):
        assert word in people_i18n.MODE_WORDS
    keys.update({
        'settings.server.people.modes.download',
        'settings.server.people.modes.ask',
        'settings.server.people.modes.none',
        'settings.server.people.rowValues.podcasts_get.download',
        'settings.server.people.rowValues.podcasts_get.ask',
        'settings.server.people.rowValues.podcasts_get.none',
        'settings.server.people.ratingAny',
    })
    for leaf in people_i18n.ERROR_KEYS.values():
        keys.add(f'settings.server.people.errors.{leaf}')
    assert len(keys) >= 180, len(keys)
    for key in sorted(keys):
        assert key in en, key
        assert key in ru, key
        assert i18n.lookup('en', key) is not None, key
        assert i18n.lookup('ru', key) is not None, key


def test_the_bios_and_whisper_keys_exist_in_both_catalogs():
    en, ru = _catalog('en'), _catalog('ru')
    for code in ('psx', 'ps2', 'ps3', 'nds', 'gba', 'saturn', 'segacd', 'dc'):
        assert f'settings.server.bios.systems.{code}' in en, code
        assert f'settings.server.bios.systems.{code}' in ru, code
    for key in ('settings.server.bios.files.scph5501_bin', 'settings.server.bios.files.ps3updat_pup'):
        assert key in en and key in ru, key
    for name in W.WHISPER_MODELS:
        key = f'settings.server.whisper.blurbs.{_slug(name)}'
        assert key in en and key in ru, key
    for key in ('hwSummary', 'engineMissing', 'cudaProblem.cuda', 'cudaProblem.card'):
        assert f'settings.server.whisper.{key}' in en, key
        assert f'settings.server.whisper.{key}' in ru, key


def test_the_catalogue_keeps_english_outside_a_request_and_translates_inside():
    payload = P.catalogue_payload(anime=True)
    assert people_i18n.localize_catalogue(payload) == payload

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        out = people_i18n.localize_catalogue(payload)
    finally:
        ctx.pop()
    assert [c['id'] for c in out['categories']] == [c['id'] for c in payload['categories']]
    assert [r['id'] for r in out['rows']] == [r['id'] for r in payload['rows']]

    rows = {r['id']: r for r in out['rows']}
    assert rows['movies.access']['label'] == ru['settings.server.people.rows.movies_access.label']
    assert rows['movies.access']['help'] == ru['settings.server.people.rows.movies_access.help']
    assert rows['movies.get']['value_labels']['download'] == ru['settings.server.people.modes.download']
    assert rows['podcasts.get']['value_labels']['none'] == (
        ru['settings.server.people.rowValues.podcasts_get.none'])
    assert rows['tv.max_rating']['value_labels']['any'] == ru['settings.server.people.ratingAny']
    assert rows['games.max_rating']['value_labels']['any'] == ru['settings.server.people.ratingAny']
    assert rows['tv.max_rating']['value_labels']['G'] == 'TV-Y7'  # a code, never a word

    cats = {c['id']: c for c in out['categories']}
    assert cats['general']['label'] == ru['settings.server.people.cats.general.label']

    # a copy: the catalogue itself is never relabelled in place
    assert P.CATALOGUE['movies.access'].label == 'Movies'


def test_a_refusal_message_speaks_the_request_language():
    message = 'SoulSync needs at least one admin.'
    assert people_i18n.error_message(message) == message
    assert people_i18n.error_message('some unknown refusal') == 'some unknown refusal'

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        assert people_i18n.error_message(message) == ru['settings.server.people.errors.lastAdmin']
    finally:
        ctx.pop()


def test_the_bios_checklist_speaks_the_request_language():
    payload = {
        'configured': False,
        'folder_reachable': False,
        'needs_organize': False,
        'systems': [{
            'system': 'psx',
            'system_name': 'Sony PlayStation',
            'subfolder': 'PSX',
            'status': 'missing',
            'files': [{
                'filename': 'scph5501.bin',
                'description': 'PlayStation BIOS (North America v3.0 — or any verified retail PS1 BIOS)',
                'required': True,
                'status': 'missing',
            }],
        }],
        'warnings': [{'system': 'psx', 'system_name': 'Sony PlayStation', 'status': 'missing'}],
    }
    assert bios_i18n.localize_checklist(payload) == payload

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        out = bios_i18n.localize_checklist(payload)
    finally:
        ctx.pop()
    assert out['systems'][0]['system_name'] == ru['settings.server.bios.systems.psx']
    assert out['systems'][0]['files'][0]['description'] == ru['settings.server.bios.files.scph5501_bin']
    assert out['warnings'][0]['system_name'] == ru['settings.server.bios.systems.psx']
    assert out['systems'][0]['files'][0]['filename'] == 'scph5501.bin'


def test_the_whisper_status_speaks_the_request_language():
    model = W.WHISPER_MODELS['small']
    payload = {
        'enabled': True,
        'model': 'small',
        'models': {'small': {'label': 'small', 'blurb': model['blurb'], 'installed': False}},
        'hardware': {
            'summary': 'CPU, 8 cores, 16 GB',
            'cuda': False,
            'gpu': None,
            'cores': 8,
            'memory_bytes': 16_000_000_000,
            'arch': 'x86_64',
            'cuda_problem': "the CUDA libraries aren't installed, so the CPU does the work",
        },
        'engine_hint': 'the faster-whisper package is missing on the server',
        'recommended': 'small',
    }
    assert whisper_i18n.localize_status(payload) == payload

    ru = _catalog('ru')
    ctx = _as('ru')
    try:
        out = whisper_i18n.localize_status(payload)
    finally:
        ctx.pop()
    assert out['models']['small']['blurb'] == ru['settings.server.whisper.blurbs.small']
    assert out['models']['small']['label'] == 'small'
    assert out['hardware']['cuda_problem'] == ru['settings.server.whisper.cudaProblem.cuda']
    assert out['engine_hint'] == ru['settings.server.whisper.engineMissing']
    assert out['hardware']['summary'] == (
        ru['settings.server.whisper.hwSummary'].replace('{{arm}}', '').replace('{{cores}}', '8')
        .replace('{{gb}}', '16'))
