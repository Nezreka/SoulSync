"""The words Settings > System prints about background work and Server Activity:
task labels, detail lines, stuck reasons, control captions and the errors the
routes hand back, read in the language of the current request.

Same shape as ``core/settings_i18n.py``: the ids, states, groups and endpoints
stay as they are (the page branches on them) and only the words a person reads
go through the catalog. ``group`` is an id the page looks its own title up by,
so it is never wrapped here.

* No request context (a worker, a script, a test): the English fallback.
* An explicit key or string the catalog does not carry: the fallback unchanged.
"""

from __future__ import annotations

import re
from typing import Any, Dict

from core.settings_i18n import text

TASKS_PREFIX = 'settings.server.tasks.'
ACTIVITY_PREFIX = 'settings.server.activity.'

#: English refusal messages from core/server_activity, mapped to their catalog leaf
ACTIVITY_ERROR_KEYS: Dict[str, str] = {
    'no session': 'errors.noSession',
    "Jellyfin isn't configured.": 'errors.jellyfinNotConfigured',
    'server unavailable': 'errors.serverUnavailable',
    'that stream is no longer active': 'errors.streamNotActive',
    "A game can't show a message.": 'errors.gameCannotMessage',
    "Plex can't show a message without stopping the stream.": 'errors.plexCannotMessage',
    'write a message first': 'errors.messageRequired',
    'Stopping a stream needs Plex Pass on the server.': 'errors.plexPassNeeded',
    'Plex refused: stopping a stream needs Plex Pass on the server.': 'errors.plexRefusedPass',
    "Plex couldn't stop the stream.": 'errors.plexStopFailed',
    "Couldn't reach Jellyfin.": 'errors.jellyfinUnreachable',
    'upload speed must be a number of Mbps': 'errors.uploadMustBeNumber',
    'upload speed is too large': 'errors.uploadTooLarge',
    'retention must be a whole number of days': 'errors.retentionWholeDays',
    "retention can't be negative": 'errors.retentionNegative',
    'stop presets must be a list of messages': 'errors.presetsNotList',
    'settings must be an object': 'errors.settingsNotObject',
}

_JELLYFIN_SHOW = re.compile(r"^Jellyfin couldn't show the message \((\d+)\)\.$")
_JELLYFIN_STOP = re.compile(r"^Jellyfin couldn't stop the stream \((\d+)\)\.$")


def task_text(key: str, fallback: str, **params: Any) -> str:
    """``tasks`` words: Tasks view rows, background-work lanes, route refusals."""
    return text(TASKS_PREFIX + key, fallback, **params)


def activity_text(key: str, fallback: str, lang: str | None = None, **params: Any) -> str:
    """``activity`` words: Server Activity errors."""
    return text(ACTIVITY_PREFIX + key, fallback, lang=lang, **params)


def activity_error(message: str, lang: str | None = None) -> str:
    """The translated Server Activity error for a known English message; anything
    else as it came."""
    leaf = ACTIVITY_ERROR_KEYS.get(message)
    if leaf:
        return text(ACTIVITY_PREFIX + leaf, message, lang=lang)
    m = _JELLYFIN_SHOW.match(message)
    if m:
        return text(ACTIVITY_PREFIX + 'errors.jellyfinShowFailed', message,
                    lang=lang, code=m.group(1))
    m = _JELLYFIN_STOP.match(message)
    if m:
        return text(ACTIVITY_PREFIX + 'errors.jellyfinStopFailed', message,
                    lang=lang, code=m.group(1))
    return message


__all__ = ['TASKS_PREFIX', 'ACTIVITY_PREFIX', 'task_text', 'activity_text',
           'activity_error', 'ACTIVITY_ERROR_KEYS']
