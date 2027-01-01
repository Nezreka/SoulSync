"""The words the feature picker's server side prints: every feature's name and
one line, the group headings and the two presets, read in the language of the
current request.

Same boundary shape as ``core/people_i18n.py``: the catalogue itself stays
English inside ``core/ui_features.py`` (one list, read by the config code, the
tests and the API), and the payload the API hands the page is relabelled on a
copy, so nothing stored or cached changes language. Ids, pages and the off
lists are never touched.
"""

from __future__ import annotations

from typing import Any, Dict, List

from core.settings_i18n import text

PREFIX = 'customize.catalog.'


def _t(key: str, fallback: str, lang: str | None = None) -> str:
    return text(PREFIX + key, fallback, lang=lang)


def _features(items: List[Dict[str, Any]], lang: str | None) -> List[Dict[str, Any]]:
    out = []
    for f in items:
        fid = str(f.get('id') or '')
        row = dict(f)
        if 'label' in f:
            row['label'] = _t('features.%s.label' % fid, str(f['label']), lang)
        if 'desc' in f:
            row['desc'] = _t('features.%s.desc' % fid, str(f['desc']), lang)
        out.append(row)
    return out


def _groups(items: List[Dict[str, Any]], lang: str | None) -> List[Dict[str, Any]]:
    out = []
    for g in items:
        gid = str(g.get('id') or '')
        row = dict(g)
        if 'label' in g:
            row['label'] = _t('groups.%s' % gid, str(g['label']), lang)
        out.append(row)
    return out


def _presets(items: List[Dict[str, Any]], lang: str | None) -> List[Dict[str, Any]]:
    out = []
    for p in items:
        pid = str(p.get('id') or '')
        row = dict(p)
        if 'label' in p:
            row['label'] = _t('presets.%s.label' % pid, str(p['label']), lang)
        if 'desc' in p:
            row['desc'] = _t('presets.%s.desc' % pid, str(p['desc']), lang)
        out.append(row)
    return out


def localize_payload(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the picker payload with the feature labels, their descriptions,
    the group headings and the preset words in `lang` (None = the request's
    language). Ids, pages, off lists and everything else stay as they are."""
    out = dict(payload)
    if isinstance(out.get('features'), list):
        out['features'] = _features(out['features'], lang)
    if isinstance(out.get('groups'), list):
        out['groups'] = _groups(out['groups'], lang)
    if isinstance(out.get('presets'), list):
        out['presets'] = _presets(out['presets'], lang)
    return out
