"""The feature picker's server words: every feature's name and one line, the
group headings and the two presets speak the request's language, and outside a
request they keep today's English byte for byte.

These keys (`customize.catalog.*`) are relabelled server-side at the boundary —
there is no frontend `t()` call site — so these checks are what keeps a new
feature from shipping English-only.
"""

from __future__ import annotations

import json
from pathlib import Path

from flask import Flask, g

from core import ui_features, ui_features_i18n

REPO = Path(__file__).resolve().parents[1]
LOCALES = REPO / 'webui' / 'src' / 'i18n' / 'locales'
APP = Flask(__name__)

PREFIX = 'customize.catalog.'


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
    path = LOCALES / lang / 'customize.json'
    return _flatten(json.loads(path.read_text(encoding='utf-8')))


def _as(lang: str):
    ctx = APP.test_request_context('/')
    ctx.push()
    g.soulsync_lang = lang
    return ctx


def _payload():
    return {
        'success': True,
        'features': ui_features.FEATURES,
        'groups': ui_features.GROUPS,
        'presets': [{'id': k, **ui_features.PRESET_LABELS[k], 'off': v}
                    for k, v in ui_features.PRESETS.items()],
        'off': [],
    }


def test_every_catalog_word_has_a_russian_twin():
    en = {k: v for k, v in _catalog('en').items() if k.startswith(PREFIX)}
    ru = {k: v for k, v in _catalog('ru').items() if k.startswith(PREFIX)}
    assert en, 'the catalog carries no customize.catalog.* keys'
    assert set(en) == set(ru)


def test_every_feature_group_and_preset_has_its_words_in_the_catalog():
    en = _catalog('en')
    for feature in ui_features.FEATURES:
        fid = feature['id']
        assert en.get(PREFIX + f'features.{fid}.label') == feature['label'], fid
        assert en.get(PREFIX + f'features.{fid}.desc') == feature['desc'], fid
    for group in ui_features.GROUPS:
        assert en.get(PREFIX + f'groups.{group["id"]}') == group['label'], group['id']
    for pid, words in ui_features.PRESET_LABELS.items():
        assert en.get(PREFIX + f'presets.{pid}.label') == words['label'], pid
        assert en.get(PREFIX + f'presets.{pid}.desc') == words['desc'], pid


def test_outside_a_request_the_words_stay_english():
    body = ui_features_i18n.localize_payload(_payload())
    discover = next(f for f in body['features'] if f['id'] == 'discover')
    assert discover['label'] == 'Discover'
    assert discover['desc'] == 'Picks, mixes and new music made from what you play.'
    assert body['groups'][0]['label'] == 'Music'
    assert body['presets'][0]['label'] == 'Everything'


def test_the_request_language_relabels_a_copy():
    ctx = _as('ru')
    try:
        original = _payload()
        body = ui_features_i18n.localize_payload(original)
    finally:
        ctx.pop()
    discover = next(f for f in body['features'] if f['id'] == 'discover')
    assert discover['label'] == 'Находки'
    assert discover['desc'] == 'Подборки, миксы и новая музыка по вашему прослушиванию.'
    assert body['groups'][-1]['label'] == 'Для тех, кто любит настраивать'
    assert body['presets'][0]['label'] == 'Всё'
    # the English catalogue itself is never touched
    assert original['features'][0] is ui_features.FEATURES[0]
    assert original['features'][0]['label'] == 'Discover'


def test_ids_pages_and_values_are_never_translated():
    ctx = _as('ru')
    try:
        body = ui_features_i18n.localize_payload(_payload())
    finally:
        ctx.pop()
    assert [f['id'] for f in body['features']] == [f['id'] for f in ui_features.FEATURES]
    assert [f.get('pages') for f in body['features']] == [f.get('pages') for f in ui_features.FEATURES]
    assert [g['id'] for g in body['groups']] == [g['id'] for g in ui_features.GROUPS]
    assert [p['id'] for p in body['presets']] == list(ui_features.PRESETS)
    assert [p['off'] for p in body['presets']] == list(ui_features.PRESETS.values())


def test_an_unknown_language_falls_back_to_english():
    ctx = _as('de')
    try:
        body = ui_features_i18n.localize_payload(_payload())
    finally:
        ctx.pop()
    assert body['features'][0]['label'] == 'Discover'
