"""The words the BIOS checklist prints from the server: each system's name and
each BIOS file's description, read in the language of the current request.

The checklist itself (``core/games/bios.py``) stays English — one catalogue read
by the scan, the verifier and the tests; the API relabels a copy on the way out.
"""

from __future__ import annotations

from typing import Any, Dict

from core.settings_i18n import text

PREFIX = 'settings.server.bios.'


def _slug(value: str) -> str:
    out = ''.join(ch if ch.isalnum() else '_' for ch in str(value)).strip('_')
    return out.lower() or 'x'


def _t(key: str, fallback: str, lang: str | None = None) -> str:
    return text(PREFIX + key, fallback, lang=lang)


def localize_system(system: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    copy = dict(system)
    if system.get('system_name'):
        copy['system_name'] = _t('systems.%s' % _slug(system.get('system') or ''), system['system_name'], lang)
    files = []
    for f in system.get('files') or []:
        f2 = dict(f)
        if f.get('description'):
            f2['description'] = _t('files.%s' % _slug(f.get('filename') or ''), f['description'], lang)
        files.append(f2)
    if 'files' in system:
        copy['files'] = files
    return copy


def localize_checklist(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the /api/games/bios payload in `lang` (None = the request's)."""
    out = dict(payload)
    out['systems'] = [localize_system(s, lang) for s in payload.get('systems') or []]
    if 'warnings' in payload:
        out['warnings'] = [localize_system(w, lang) for w in payload.get('warnings') or []]
    return out


__all__ = ['localize_checklist', 'localize_system']
