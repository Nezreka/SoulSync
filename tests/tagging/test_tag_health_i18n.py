"""The Tag Health card and the Managed library preset speak the request's language.

The category labels come from ``TAG_HEALTH_JOBS`` and the preset's words from
``MANAGED_LIBRARY_PRESET_SETTINGS`` (English, read by the score code and the
tests); the API relabels a copy of the payload through
``core/metadata/tag_health_i18n.py``. These keys (``tagHealth.server.*``) have
no frontend `t()` call site, so these checks are what keeps a new category or a
new preset setting from shipping English-only.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from flask import Flask, g

from core.metadata import managed_library_preset, tag_health, tag_health_i18n

REPO = Path(__file__).resolve().parents[2]
LOCALES = REPO / 'webui' / 'src' / 'i18n' / 'locales'
APP = Flask(__name__)

PREFIX = 'tagHealth.server.'
_SPLIT = re.compile(r'[^A-Za-z0-9]+')


def _camel(slug: str) -> str:
    parts = [p for p in _SPLIT.split(str(slug)) if p]
    return parts[0] + ''.join(p[:1].upper() + p[1:] for p in parts[1:])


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
    path = LOCALES / lang / 'tagHealth.json'
    return _flatten(json.loads(path.read_text(encoding='utf-8')))


def _as(lang: str):
    ctx = APP.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def _health_payload():
    return {
        'score': 64,
        'grade': 'D',
        'badge': 'needs_attention',
        'total_albums': 558,
        'total_tracks': 4484,
        'open_issue_count': 832,
        'summary': '753 files out of sync with library tags, 79 missing lyrics',
        'categories': [
            {
                'key': 'out_of_sync_tags',
                'job_id': 'library_retag',
                'label': 'files out of sync with library tags',
                'count': 753,
                'fix_action': 'retag_files',
            },
            {
                'key': 'missing_lyrics',
                'job_id': 'missing_lyrics',
                'label': 'missing lyrics',
                'count': 79,
                'fix_action': 'fill_lyrics',
            },
        ],
    }


def test_every_catalog_word_has_a_russian_twin():
    en = {k: v for k, v in _catalog('en').items() if k.startswith(PREFIX)}
    ru = {k: v for k, v in _catalog('ru').items() if k.startswith(PREFIX)}
    assert en, 'the catalog carries no tagHealth.server.* keys'
    assert set(en) == set(ru)


def test_every_category_and_setting_has_its_words_in_the_catalog():
    en = _catalog('en')
    for _job_id, (cat_key, label, _weight, _fix) in tag_health.TAG_HEALTH_JOBS.items():
        assert en.get(PREFIX + f'categories.{_camel(cat_key)}') == label, cat_key
    assert en.get(PREFIX + 'noOpenIssues') == 'No open tag issues'
    for spec in managed_library_preset.MANAGED_LIBRARY_PRESET_SETTINGS:
        seg = _camel(spec.key)
        assert en.get(PREFIX + f'preset.settings.{seg}.label') == spec.label, spec.key
        assert en.get(PREFIX + f'preset.settings.{seg}.description') == spec.description, spec.key


def test_outside_a_request_the_words_stay_english():
    body = tag_health_i18n.localize_tag_health(_health_payload())
    assert body['categories'][0]['label'] == 'files out of sync with library tags'
    assert body['summary'] == '753 files out of sync with library tags, 79 missing lyrics'
    empty = tag_health_i18n.localize_tag_health(
        {'categories': [], 'summary': 'No open tag issues'}
    )
    assert empty['summary'] == 'No open tag issues'


def test_the_request_language_relabels_a_copy():
    ctx = _as('ru')
    try:
        original = _health_payload()
        body = tag_health_i18n.localize_tag_health(original)
        preset = managed_library_preset.describe_managed_library_preset(None)
        localized = tag_health_i18n.localize_preset(preset)
    finally:
        ctx.pop()
    assert body['categories'][0]['label'] == 'вне синхронизации с тегами библиотеки'
    assert body['summary'] == (
        '753 вне синхронизации с тегами библиотеки, 79 без текста песни'
    )
    assert localized['title'] == 'Управляемая библиотека'
    assert localized['settings'][0]['label'] == 'Согласованность тегов альбома'
    # the payload from the score code and the preset list themselves stay English
    assert original['categories'][0]['label'] == 'files out of sync with library tags'
    assert preset['settings'][0]['label'] == 'Album tag consistency'


def test_ids_and_codes_are_never_translated():
    ctx = _as('ru')
    try:
        body = tag_health_i18n.localize_tag_health(_health_payload())
        preset = tag_health_i18n.localize_preset(
            managed_library_preset.describe_managed_library_preset(None)
        )
    finally:
        ctx.pop()
    assert [c['key'] for c in body['categories']] == ['out_of_sync_tags', 'missing_lyrics']
    assert [c['job_id'] for c in body['categories']] == ['library_retag', 'missing_lyrics']
    assert [c['fix_action'] for c in body['categories']] == ['retag_files', 'fill_lyrics']
    assert body['badge'] == 'needs_attention'
    assert body['grade'] == 'D'
    assert [s['key'] for s in preset['settings']] == [
        s.key for s in managed_library_preset.MANAGED_LIBRARY_PRESET_SETTINGS
    ]
    assert [s['target_value'] for s in preset['settings']] == [
        s.value for s in managed_library_preset.MANAGED_LIBRARY_PRESET_SETTINGS
    ]


def test_an_unknown_language_falls_back_to_english():
    ctx = _as('de')
    try:
        body = tag_health_i18n.localize_tag_health(_health_payload())
    finally:
        ctx.pop()
    assert body['categories'][0]['label'] == 'files out of sync with library tags'
