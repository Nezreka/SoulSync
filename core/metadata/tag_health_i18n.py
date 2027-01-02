"""The words the Tag Health card and the Managed library preset print on the
server: every issue category's plain label, the summary line, and the preset's
own title, description and per-setting texts, read in the language of the
current request.

Same boundary shape as ``core/ui_features_i18n.py``: the English text stays in
``core/metadata/tag_health.py`` (``TAG_HEALTH_JOBS``) and in
``managed_library_preset.py`` (the settings list), read by the score code and
the tests, and the payload the API hands to Settings is relabelled on a copy —
so nothing cached (``library_tag_health`` caches its answer for 30s) changes
language.

* Ids, ``key``, ``job_id``, ``fix_action`` and the ``badge`` code stay raw —
  only what a person reads goes through here.
* A catalog that does not carry a key: the English text, so a brand-new
  category or setting never renders as a raw key path.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

from core.settings_i18n import text

PREFIX = 'tagHealth.server.'

_SPLIT = re.compile(r'[^A-Za-z0-9]+')


def _camel(slug: Any) -> str:
    """`out_of_sync_tags` → `outOfSyncTags`, the key segment the catalogs use."""
    parts = [p for p in _SPLIT.split(str(slug)) if p]
    if not parts:
        return ''
    return parts[0] + ''.join(p[:1].upper() + p[1:] for p in parts[1:])


def _t(key: str, fallback: str, lang: str | None = None) -> str:
    return text(PREFIX + key, fallback, lang=lang)


def category_label(cat_key: str, fallback: str, lang: str | None = None) -> str:
    return _t('categories.%s' % _camel(cat_key), fallback, lang)


def localize_tag_health(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the tag-health payload with the category labels (and the
    summary built from them) in `lang` (None = the request's language)."""
    out = dict(payload)
    cats = out.get('categories')
    if isinstance(cats, list):
        new: List[Dict[str, Any]] = []
        for c in cats:
            if not isinstance(c, dict):
                continue
            row = dict(c)
            if 'label' in c:
                row['label'] = category_label(str(c.get('key') or ''), str(c['label']), lang)
            new.append(row)
        out['categories'] = new
        if new:
            out['summary'] = ', '.join(f"{c.get('count')} {c.get('label')}" for c in new[:4])
    if not out.get('categories') and isinstance(out.get('summary'), str):
        out['summary'] = _t('noOpenIssues', out['summary'], lang)
    return out


def localize_preset(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the Managed library preset payload with its title, its
    description and each setting's label and description in `lang`."""
    out = dict(payload)
    if isinstance(out.get('title'), str):
        out['title'] = _t('preset.title', out['title'], lang)
    if isinstance(out.get('description'), str):
        out['description'] = _t('preset.description', out['description'], lang)
    settings = out.get('settings')
    if isinstance(settings, list):
        new: List[Dict[str, Any]] = []
        for item in settings:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            seg = _camel(item.get('key') or '')
            if seg:
                if 'label' in item:
                    row['label'] = _t('preset.settings.%s.label' % seg, str(item['label']), lang)
                if 'description' in item:
                    row['description'] = _t(
                        'preset.settings.%s.description' % seg, str(item['description']), lang
                    )
            new.append(row)
        out['settings'] = new
    return out


__all__ = ['category_label', 'localize_preset', 'localize_tag_health']
