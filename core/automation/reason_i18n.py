"""Localized skip reasons for automation runs.

A skipped run stores its reason in ``last_result`` in English: the engine's own
guard (a paused side, a migration holding the writer) or the handler's words
("Scan already being tracked"). The shared catalogs carry the same English
under ``automations.server.skip.*`` plus their translations, and this module
resolves a stored reason in the language of the current request.

* The DB keeps the English reason — only the payload the API hands out is
  translated, the way the repair-job catalog (core/repair_i18n.py) works.
* No request context (a worker, a script, a test): the stored English.
* A reason this module does not know (a new one, a handler's own dynamic
  sentence, an error's ``str(e)``): returned unchanged, so nothing renders as
  a raw key path and error text is never touched.
* Only ``status: skipped`` reasons are localised. ``status: error`` text is a
  diagnostic (last_error), not UI copy.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from core.i18n import lookup, request_config_dir, request_language, translate

PREFIX = 'automations.server.skip.'

# Fixed sentences: English stored → key segment in the catalogs.
_FIXED: Dict[str, str] = {
    'Album Completeness findings are unavailable': 'albumCompletenessUnavailable',
    'Database update already running': 'databaseUpdateAlreadyRunning',
    'Duplicate cleaner already running': 'duplicateCleanerAlreadyRunning',
    'Library maintenance is unavailable': 'libraryMaintenanceUnavailable',
    'Library migration in progress': 'libraryMigrationInProgress',
    'More downloads still running, the last one scans': 'moreDownloadsStillRunning',
    'Requires a successful Album Completeness scan': 'requiresAlbumCompletenessScan',
    'Scan already being tracked': 'scanAlreadyTracked',
    'Target album is not in the library': 'targetAlbumNotInLibrary',
    'a video scan is already running': 'videoScanAlreadyRunning',
    'already started by the request api': 'alreadyStartedByRequestApi',
    'already_running': 'alreadyRunning',
    'monitoring list reconcile job is disabled': 'monitoringReconcileDisabled',
    'repair worker unavailable': 'repairWorkerUnavailable',
    'every maintenance job is switched off in Tools': 'everyMaintenanceJobOff',
    'music is off on this server': 'musicOffOnServer',
    'its owner is unknown': 'ownerUnknown',
    "its owner's profile doesn't include playlist sync": 'ownerNoPlaylistSync',
    "its owner's profile doesn't include their own automations": 'ownerNoOwnAutomations',
    "it isn't a personal automation": 'notPersonalAutomation',
    "its owner's rights couldn't be read": 'ownerRightsUnreadable',
}

_SIDES = {'music': 'sideMusic', 'video': 'sideVideo', 'games': 'sideGames'}
_FEATURES = {
    'audiobooks': 'featureAudiobooks',
    'podcasts': 'featurePodcasts',
    'video': 'featureVideo',
    'games': 'featureGames',
    'music': 'featureMusic',
}


def _text(key: str, fallback: str, **params: Any) -> str:
    """`translate(key)` when the catalogs know it, else the English fallback."""
    lang = request_language()
    config_dir = request_config_dir()
    if lookup(lang, key, config_dir=config_dir) is None:
        return fallback
    return translate(lang, key, config_dir=config_dir, **params)


def _word(key: str, fallback: str) -> str:
    return _text(PREFIX + key, fallback)


def _plural_form(lang: str, count: int) -> str:
    """The i18next form for a count, for the languages the server speaks.

    Russian follows CLDR (one/few/many); anything else gets one/other.
    """
    if str(lang).split('-')[0].lower() in ('ru', 'uk', 'be'):
        mod10, mod100 = count % 10, count % 100
        if mod10 == 1 and mod100 != 11:
            return 'one'
        if 2 <= mod10 <= 4 and not 12 <= mod100 <= 14:
            return 'few'
        return 'many'
    return 'one' if count == 1 else 'other'


_TRACKS_UNCHANGED = re.compile(r'^All (?P<count>\d+) tracks unchanged since last sync$')
_NO_IDENTIFIED = re.compile(
    r'^No identified tracks to sync \((?P<count>\d+) tracks need identification first\)$'
)
_PAUSED = re.compile(r'^(?P<side>music|video|games) automations are paused$')
_ACTION_RUNNING = re.compile(r'^(?P<action>.+) already running$')
_ACTION_IS_RUNNING = re.compile(r'^(?P<action>.+) is already running$')
_JOB_RETIRED = re.compile(
    r"^'(?P<name>.+)' was retired; the Library now does its work continuously$"
)
_JOB_OFF_IN_TOOLS = re.compile(r'^(?P<name>.+) is switched off in Tools$')
_FEATURE_HIDDEN = re.compile(
    r'^(?P<feature>audiobooks|podcasts|video|games|music) is hidden for everyone and paused$'
)


def localize_reason(reason: Any) -> Any:
    """The stored skip reason in the request language (unchanged when unknown)."""
    if not isinstance(reason, str) or not reason:
        return reason
    key = _FIXED.get(reason)
    if key:
        return _text(PREFIX + key, reason)

    m = _PAUSED.match(reason)
    if m:
        side = _word(_SIDES[m.group('side')], m.group('side'))
        return _text(
            PREFIX + 'paused',
            '{side} automations are paused',
            side=side,
        )

    for pattern, key in (
        (_ACTION_IS_RUNNING, 'actionIsAlreadyRunning'),
        (_ACTION_RUNNING, 'actionAlreadyRunning'),
    ):
        m = pattern.match(reason)
        if m:
            return _text(PREFIX + key, reason, action=m.group('action'))

    m = _JOB_RETIRED.match(reason)
    if m:
        return _text(
            PREFIX + 'jobRetired',
            "'{name}' was retired; the Library now does its work continuously",
            name=m.group('name'),
        )

    m = _JOB_OFF_IN_TOOLS.match(reason)
    if m:
        return _text(PREFIX + 'jobSwitchedOffInTools', reason, name=m.group('name'))

    m = _FEATURE_HIDDEN.match(reason)
    if m:
        feature = _word(_FEATURES[m.group('feature')], m.group('feature'))
        return _text(PREFIX + 'featureHiddenPaused', reason, feature=feature)

    for pattern, key, fallback in (
        (
            _TRACKS_UNCHANGED,
            'allTracksUnchanged',
            'All {count} tracks unchanged since last sync',
        ),
        (
            _NO_IDENTIFIED,
            'noIdentifiedTracks',
            'No identified tracks to sync ({count} tracks need identification first)',
        ),
    ):
        m = pattern.match(reason)
        if not m:
            continue
        count = int(m.group('count'))
        lang = request_language()
        form = _plural_form(lang, count)
        message = _text(PREFIX + f'{key}_{form}', fallback.format(count=count), count=count)
        return message

    return reason


def localize_result(result: Any) -> Any:
    """Translate the skip reason inside a ``last_result`` dict (skipped only)."""
    if not isinstance(result, dict):
        return result
    if str(result.get('status') or '') != 'skipped':
        return result
    reason = result.get('reason')
    if not isinstance(reason, str) or not reason:
        return result
    localized = localize_reason(reason)
    if localized == reason:
        return result
    out = dict(result)
    out['reason'] = localized
    return out


__all__ = ['localize_reason', 'localize_result', 'PREFIX']

if __name__ == '__main__':  # pragma: no cover - manual probe
    print(localize_reason('music automations are paused'))
    print(localize_reason('All 12 tracks unchanged since last sync'))
