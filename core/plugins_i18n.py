"""The words Settings > Plugins prints from the server: what a plugin may do, why
an install stopped, and what the routes answer, read in the language of the
current request.

The permission ids (``can:...``, ``asks:...``) and every error code stay as they
are — the page branches on them — and only the sentence a person reads goes
through the catalog.

* No request context (a worker, a script, a test): the English fallback.
* An explicit key or string the catalog does not carry: the fallback unchanged.
"""

from __future__ import annotations

from typing import Any

from core.settings_i18n import text

PREFIX = 'settings.server.plugins.'


def _t(leaf: str, fallback: str, lang: str | None = None, **params: Any) -> str:
    """``leaf`` is the key under PREFIX; the parameters go to the catalog line
    as ``{{name}}`` (``leaf``, not ``key``: a message may fill a ``{{key}}``)."""
    return text(PREFIX + leaf, fallback, lang=lang, **params)


__all__ = ['PREFIX', '_t']
