"""The words the issues API hands out: fix-action labels, timeline sentences
and error messages, read in the language of the current request.

The DB keeps its English (a thread stores "marked this fixed" as the event's
body; the fix labels are plain sentences in ``FIX_ACTIONS``). Only the payload
the API returns is translated, the way the repair-job catalog
(``core/repair_i18n.py``) and the automation skip reasons
(``core/automation/reason_i18n.py``) work for their own catalogs.

* No request context (a worker, a script, a test): the stored English.
* A string this module does not know: returned unchanged, so nothing renders
  as a raw key path.
"""

from __future__ import annotations

from typing import Any, Dict

from core.i18n import lookup, request_config_dir, request_language, translate

PREFIX = 'issues.server.'

# category -> key segment of FIX_ACTIONS' label
_FIX_KEYS: Dict[str, str] = {
    'wrong_track': 'reidentifyTrack',
    'wrong_album': 'reidentify',
    'suspect_album_tag': 'reidentifyTrack',
    'wrong_artist': 'reidentify',
    'wrong_metadata': 'editDetails',
    'wrong_cover': 'pickNewCover',
    'audio_quality': 'findBetterCopy',
    'missing_tracks': 'wishlistMissingTracks',
    'incomplete_album': 'wishlistMissingTracks',
    'duplicate_tracks': 'findDuplicates',
    # video
    'wrong_match': 'fixTheMatch',
    'wrong_poster': 'pickNewPoster',
    'bad_quality': 'searchForUpgrade',
    'missing_content': 'wishlistMissingEpisodes',
    'duplicate': 'reviewCopies',
}

# the timeline's stored English sentences -> key segment
_EVENT_KEYS: Dict[str, str] = {
    'reopened this': 'reopened',
    'is working on this': 'workingOnIt',
    'marked this fixed': 'markedFixed',
    'closed this without a change': 'closedWithoutChange',
    'changed the category': 'changedCategory',
}

# the status and priority words an event names
_STATUS_KEYS: Dict[str, str] = {
    'open': 'open',
    'in_progress': 'inProgress',
    'resolved': 'resolved',
    'dismissed': 'dismissed',
}
_PRIORITY_KEYS: Dict[str, str] = {'low': 'low', 'normal': 'normal', 'high': 'high'}


def text(key: str, fallback: str, **params: Any) -> str:
    """`translate(key)` when the catalogs know it, else the English fallback."""
    lang = request_language()
    config_dir = request_config_dir()
    if lookup(lang, key, config_dir=config_dir) is None:
        return fallback
    return translate(lang, key, config_dir=config_dir, **params)


def fix_action_label(category: str, label: str) -> str:
    """The one-click fix's label, in the request's language."""
    segment = _FIX_KEYS.get(category or '')
    if not segment:
        return label
    return text(PREFIX + 'fix.' + segment, label)


def localize_event(body: str) -> str:
    """A thread's timeline line, read in the request's language.

    The stored line stays English; this only shapes what the API returns.
    Anything else (a comment a person typed, an unknown event) is untouched.
    """
    line = str(body or '')
    segment = _EVENT_KEYS.get(line)
    if segment:
        return text(PREFIX + 'events.' + segment, line)
    if line.startswith('set the status to '):
        status = line[len('set the status to '):]
        return text(PREFIX + 'events.statusSet', line, status=_status_word(status))
    if line.startswith('set the priority to '):
        priority = line[len('set the priority to '):]
        return text(PREFIX + 'events.prioritySet', line, priority=_priority_word(priority))
    return line


def _status_word(status: str) -> str:
    """The status name as the page words it; English keeps the raw value it
    always showed (the event line read "set the status to in_progress")."""
    if request_language() == 'en':
        return status
    segment = _STATUS_KEYS.get(status)
    return text('issues.statuses.' + segment, status) if segment else status


def _priority_word(priority: str) -> str:
    if request_language() == 'en':
        return priority
    segment = _PRIORITY_KEYS.get(priority)
    return text('issues.priorities.' + segment, priority) if segment else priority


__all__ = ['fix_action_label', 'localize_event', 'text']
