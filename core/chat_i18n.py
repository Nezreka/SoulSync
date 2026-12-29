"""The words the chat API hands out when it refuses a request: error messages
read in the language of the current request.

The payloads the React chat page shows (``{"error": "..."}``) are translated
at the boundary; the wire, the archive and the protocol keep their English.
The same shape ``core/issues/messages.py`` and ``core/repair_i18n.py`` use for
their own catalogs.

* No request context (a worker, a script, a test): the English fallback.
* A string this module does not know: the fallback is returned unchanged, so
  nothing renders as a raw key path.
"""

from __future__ import annotations

from typing import Any

from core.i18n import lookup, request_config_dir, request_language, translate

PREFIX = 'chat.server.'


def text(key: str, fallback: str, **params: Any) -> str:
    """`translate(key)` when the catalogs know it, else the English fallback."""
    lang = request_language()
    config_dir = request_config_dir()
    if lookup(lang, key, config_dir=config_dir) is None:
        return fallback
    return translate(lang, key, config_dir=config_dir, **params)


__all__ = ['text']
