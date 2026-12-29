"""Localized display text for the repair jobs and the finding-type catalog.

The job classes (``core/repair_jobs/*.py``) and ``FINDING_TYPE_META`` hold the
English text the Tools page shows: job names, descriptions, help paragraphs, a
finding type's label, its fix verb and the bulk-confirm sentence. The shared
catalogs carry the same English under ``tools.server.*`` (generated from the
classes by the tools page's key list) plus the translations, and this module
resolves them in the language of the current request.

* No request context (a worker, a script, a test): the English text the class
  carries, byte for byte — the source language.
* A key the catalogs do not carry (a brand-new job, an untranslated one): the
  class text, so a new job never renders as a raw key path.
* Ids, `_section_*` keys and everything the code branches on stay raw — only
  the text the person reads goes through here.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Mapping, Optional

from core.i18n import lookup, request_config_dir, request_language, translate

_SPLIT = re.compile(r'[^A-Za-z0-9]+')


def camel(slug: Any) -> str:
    """`dead_file_cleaner` → `deadFileCleaner`, the key segment the catalogs use."""
    parts = [p for p in _SPLIT.split(str(slug)) if p]
    if not parts:
        return ''
    return parts[0] + ''.join(p[:1].upper() + p[1:] for p in parts[1:])


def _text(key: str, fallback: str, **params: Any) -> str:
    """`translate(key)` when the catalogs know it, else the English fallback."""
    lang = request_language()
    config_dir = request_config_dir()
    if lookup(lang, key, config_dir=config_dir) is None:
        return fallback
    return translate(lang, key, config_dir=config_dir, **params)


def job_name(job_id: str, job: Any = None, fallback: Optional[str] = None) -> str:
    fallback = getattr(job, 'display_name', '') or fallback or ''
    if not fallback:
        fallback = str(job_id).replace('_', ' ').title()
    return _text(f'tools.server.jobs.{camel(job_id)}.name', fallback)


def job_description(job_id: str, job: Any = None) -> str:
    fallback = getattr(job, 'description', '') or ''
    return _text(f'tools.server.jobs.{camel(job_id)}.description', fallback)


def job_help(job_id: str, job: Any = None) -> str:
    fallback = getattr(job, 'help_text', '') or ''
    return _text(f'tools.server.jobs.{camel(job_id)}.help', fallback)


def finding_label(slug: str, meta: Optional[Mapping[str, Any]] = None) -> str:
    fallback = (meta or {}).get('label') or str(slug).replace('_', ' ').title()
    return _text(f'tools.server.findingTypes.{camel(slug)}.label', fallback)


def finding_verb(slug: str, meta: Optional[Mapping[str, Any]] = None,
                 fallback: str = 'Fix') -> str:
    verb = (meta or {}).get('verb') or ''
    if not verb:
        return _text('tools.server.fixFallbackVerb', fallback)
    return _text(f'tools.server.findingTypes.{camel(slug)}.verb', verb)


def finding_confirm(slug: str, meta: Optional[Mapping[str, Any]] = None) -> str:
    fallback = (meta or {}).get('confirm') or ''
    if not fallback:
        return ''
    return _text(f'tools.server.findingTypes.{camel(slug)}.confirm', fallback)


def setting_section_title(key: str, title: str) -> str:
    """`_section_release_types` → its English title, translated; other keys raw."""
    if not str(key).startswith('_section_'):
        return title
    return _text(f'tools.server.settingSections.{camel(key[len("_section_"):])}', title)


def localized_settings(settings: Any) -> Any:
    """A copy of a settings dict whose `_section_*` titles are translated.

    Values and keys are copied only where a title changes, so the payload shape
    and every stored value stay exactly what the worker reads.
    """
    if not isinstance(settings, Mapping):
        return settings
    out: Dict[str, Any] = dict(settings)
    for key, value in settings.items():
        if str(key).startswith('_section_') and isinstance(value, str):
            out[key] = setting_section_title(str(key), value)
    return out


def auto_fix_opposite_note(label: str) -> str:
    """The note `set_auto_fix` sends when the opposite direction was switched off."""
    fallback = (f'{label} stopped fixing itself: it goes the other way, '
                f'and the two would undo each other.')
    return _text('tools.server.autoFixOppositeNote', fallback, label=label)
