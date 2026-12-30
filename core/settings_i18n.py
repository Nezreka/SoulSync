"""The words the Settings page's server side prints: connection-test results and
MetaSync API errors, read in the language of the current request.

The same shape ``core/chat_i18n.py`` and ``core/repair_i18n.py`` use for their
own catalogs, but the language can be passed explicitly: ``/api/settings/verify``
runs its tests in a thread pool, where there is no request context to read the
language from.

* No request context (a worker, a script, a test): the English fallback.
* An explicit ``lang``: that language, whatever the current request speaks.
* A string this module does not know: the fallback is returned unchanged, so
  nothing renders as a raw key path.
"""

from __future__ import annotations

from typing import Any

from core.i18n import lookup, request_config_dir, request_language, translate

PREFIX = 'settings.server.'


def text(key: str, fallback: str, lang: str | None = None, **params: Any) -> str:
    """`translate(key)` in `lang` (None = the current request's language); the English
    fallback when the catalogs have no such key."""
    language = lang or request_language()
    config_dir = request_config_dir()
    if lookup(language, key, config_dir=config_dir) is None:
        return fallback
    return translate(language, key, config_dir=config_dir, **params)


__all__ = ['text']
