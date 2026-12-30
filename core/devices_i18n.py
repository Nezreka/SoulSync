"""The words Settings > Devices prints from the server: reachability verdicts
and guidance, pairing and music-app messages, address validation, friend
servers and worker responses, read in the language of the current request.

Error codes, ids, states and the recommendation the page branches on stay as
they are; only the sentences a person reads go through the catalog.

* No request context (a worker, a script, a test): the English fallback.
* A key the catalog does not carry: the fallback unchanged.
"""

from __future__ import annotations

from typing import Any

from core.settings_i18n import text

PREFIX = 'settings.server.devices.'


def _t(key: str, fallback: str, **params: Any) -> str:
    return text(PREFIX + key, fallback, **params)


__all__ = ['PREFIX', '_t']
