"""The words the Whisper subtitles status prints from the server: the model
blurbs, the server summary line and the engine notes, read in the language of
the current request.

``core/video/subtitles/providers/whisper.py`` and ``ai/hardware.py`` keep their
English text (workers and tests read it); the API relabels a copy on the way out.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from core.settings_i18n import text

PREFIX = 'settings.server.whisper.'

_CARD_PROBLEM = re.compile(
    r"^your NVIDIA card is visible, but (.+?) isn't installed, so the CPU does the work$"
)
_CUDA_PROBLEM = "the CUDA libraries aren't installed, so the CPU does the work"


def _slug(value: str) -> str:
    out = ''.join(ch if ch.isalnum() else '_' for ch in str(value)).strip('_')
    return out.lower() or 'x'


def _t(key: str, fallback: str, lang: str | None = None, **params: Any) -> str:
    return text(PREFIX + key, fallback, lang=lang, **params)


def _localize_problem(problem: Any, lang: str | None) -> Any:
    if not isinstance(problem, str) or not problem:
        return problem
    if problem == _CUDA_PROBLEM:
        return _t('cudaProblem.cuda', problem, lang)
    m = _CARD_PROBLEM.match(problem)
    if m:
        return _t('cudaProblem.card', problem, lang, missing=m.group(1))
    return problem


def localize_status(payload: Dict[str, Any], lang: str | None = None) -> Dict[str, Any]:
    """A copy of the whisper status payload in `lang` (None = the request's)."""
    out = dict(payload)
    models = {}
    for name, m in (payload.get('models') or {}).items():
        if not isinstance(m, dict):
            models[name] = m
            continue
        m2 = dict(m)
        if m.get('blurb'):
            m2['blurb'] = _t('blurbs.%s' % _slug(name), m['blurb'], lang)
        models[name] = m2
    if 'models' in payload:
        out['models'] = models

    hw = payload.get('hardware')
    if isinstance(hw, dict):
        hw2 = dict(hw)
        if hw.get('cuda_problem'):
            hw2['cuda_problem'] = _localize_problem(hw['cuda_problem'], lang)
        if not hw.get('cuda') and isinstance(hw.get('summary'), str):
            gb = int(round((hw.get('memory_bytes') or 0) / 1e9))
            arm = ' (ARM)' if str(hw.get('arch') or '').startswith(('arm', 'aarch')) else ''
            cores = int(hw.get('cores') or 1)
            if gb:
                hw2['summary'] = _t(
                    'hwSummary',
                    'CPU%s, %d cores, %d GB' % (arm, cores, gb),
                    lang,
                    arm=arm,
                    cores=cores,
                    gb=gb,
                )
            else:
                hw2['summary'] = _t(
                    'hwSummaryNoMem',
                    'CPU%s, %d cores' % (arm, cores),
                    lang,
                    arm=arm,
                    cores=cores,
                )
        out['hardware'] = hw2

    if payload.get('engine_hint'):
        out['engine_hint'] = _t('engineMissing', payload['engine_hint'], lang)
    return out


__all__ = ['localize_status']
