"""The Tools page's server-side strings: the job catalog and the finding-type
catalog follow the request's language, and every string the classes hold has a
catalog entry in both locales.

`tools.server.*` keys have no `t()` call site in the frontend — the collector
never writes them, they are generated from the Python classes — so the
completeness check is what keeps a new job from shipping English-only.
"""

from __future__ import annotations

from flask import Flask, g

from core import i18n, repair_i18n
from core.repair_jobs import get_all_jobs
from core.repair_worker import FINDING_TYPE_META

_app = Flask(__name__)


def _jobs():
    return get_all_jobs()


def test_english_output_is_the_class_text_byte_for_byte():
    for job_id, cls in _jobs().items():
        job = cls()
        assert repair_i18n.job_name(job_id, job) == job.display_name, job_id
        assert repair_i18n.job_description(job_id, job) == job.description, job_id
        assert repair_i18n.job_help(job_id, job) == job.help_text, job_id


def test_every_job_and_finding_type_key_exists_in_both_locales():
    for job_id, cls in _jobs().items():
        job = cls()
        camel = repair_i18n.camel(job_id)
        for field in ('name', 'description', 'help'):
            key = f'tools.server.jobs.{camel}.{field}'
            en = i18n.lookup('en', key)
            ru = i18n.lookup('ru', key)
            assert en is not None, key
            assert ru is not None, key
            assert ru != en, key
        for setting_key in (job.default_settings or {}):
            if str(setting_key).startswith('_section_'):
                key = 'tools.server.settingSections.' + repair_i18n.camel(
                    str(setting_key)[len('_section_'):])
                assert i18n.lookup('en', key) is not None, key
                assert i18n.lookup('ru', key) is not None, key

    for slug, meta in FINDING_TYPE_META.items():
        camel = repair_i18n.camel(slug)
        for field in ('label', 'verb', 'confirm'):
            if field == 'label' or (meta.get(field)):
                key = f'tools.server.findingTypes.{camel}.{field}'
                en = i18n.lookup('en', key)
                ru = i18n.lookup('ru', key)
                assert en is not None, key
                assert ru is not None, key
                assert ru != en, key

    for key in ('tools.server.autoFixOppositeNote', 'tools.server.fixFallbackVerb'):
        assert i18n.lookup('en', key) is not None, key
        assert i18n.lookup('ru', key) is not None, key
        assert i18n.lookup('ru', key) != i18n.lookup('en', key), key


# The client builds these keys from the raw config key / option value, so a new
# setting or option in a job class silently falls back to English unless the
# catalog carries it. Brand options are the same word in both locales.
_BRAND_OPTIONS = {'Bandcamp', 'Deezer', 'Discogs', 'Qobuz', 'Spotify', 'Tidal'}


def test_every_setting_label_and_option_key_exists_and_is_translated():
    for job_id, cls in _jobs().items():
        job = cls()
        for key in (job.default_settings or {}):
            if str(key).startswith('_section_') or key == 'deep_audio_verify':
                continue  # sections use settingSections.*; that one has a client override
            full = 'tools.server.settings.' + repair_i18n.camel(key)
            en = i18n.lookup('en', full)
            ru = i18n.lookup('ru', full)
            assert en is not None, f'{job_id}: {full}'
            assert ru is not None, f'{job_id}: {full}'
            assert ru != en, f'{job_id}: {full}'
        for key, options in (getattr(job, 'setting_options', None) or {}).items():
            for option in options or []:
                if isinstance(option, (bool, int, float)):
                    continue  # booleans use settingOptions.true/false; numbers print as-is
                full = 'tools.server.settingOptions.' + repair_i18n.camel(str(option))
                en = i18n.lookup('en', full)
                ru = i18n.lookup('ru', full)
                assert en is not None, f'{job_id}.{key}: {full}'
                assert ru is not None, f'{job_id}.{key}: {full}'
                if en not in _BRAND_OPTIONS:
                    assert ru != en, f'{job_id}.{key}: {full}'
    for option in ('true', 'false'):
        key = f'tools.server.settingOptions.{option}'
        assert i18n.lookup('en', key) is not None, key
        assert i18n.lookup('ru', key) is not None, key
        assert i18n.lookup('ru', key) != i18n.lookup('en', key), key


def test_in_a_russian_request_the_catalog_is_translated():
    job_id = 'dead_file_cleaner'
    job = _jobs()[job_id]()
    with _app.test_request_context('/'):
        g.soulsync_lang = 'ru'
        assert repair_i18n.job_name(job_id, job) == 'Очистка недоступных файлов'
        assert repair_i18n.finding_label('missing_lyrics', FINDING_TYPE_META['missing_lyrics']) == (
            'Текст песни отсутствует')
        assert repair_i18n.finding_verb(
            'native_duplicate_tracks', FINDING_TYPE_META['native_duplicate_tracks']) == (
            'Оставить лучшую')
        assert repair_i18n.setting_section_title(
            '_section_release_types', 'Release Types') == 'Типы релизов'


def test_an_unknown_job_falls_back_to_its_name_and_a_missing_key_to_english():
    # the English text is the fallback: a class attribute the catalogs do not
    # know yet renders as the class text, never as a raw key path
    class _Bare:
        display_name = 'Brand New Job'
        description = 'Does the new thing'
        help_text = 'Read me'

    assert repair_i18n.job_name('brand_new_job', _Bare()) == 'Brand New Job'
    assert repair_i18n.job_description('brand_new_job', _Bare()) == 'Does the new thing'
    assert repair_i18n.job_help('brand_new_job', _Bare()) == 'Read me'
    with _app.test_request_context('/'):
        g.soulsync_lang = 'ru'
        assert repair_i18n.job_name('brand_new_job', _Bare()) == 'Brand New Job'


def test_the_auto_fix_note_keeps_its_english_and_translates():
    note = repair_i18n.auto_fix_opposite_note('Keep Best')
    assert note == ('Keep Best stopped fixing itself: it goes the other way, '
                    'and the two would undo each other.')
    with _app.test_request_context('/'):
        g.soulsync_lang = 'ru'
        note_ru = repair_i18n.auto_fix_opposite_note('Оставить лучшую')
        assert note_ru.startswith('Оставить лучшую')


def test_settings_section_titles_are_translated_in_the_payload_only():
    settings = {'_section_release_types': 'Release Types', 'include_eps': True}
    assert repair_i18n.localized_settings(settings) == settings  # no request: English
    with _app.test_request_context('/'):
        g.soulsync_lang = 'ru'
        out = repair_i18n.localized_settings(settings)
        assert out == {'_section_release_types': 'Типы релизов', 'include_eps': True}
    # the dict handed in is never mutated
    assert settings['_section_release_types'] == 'Release Types'
