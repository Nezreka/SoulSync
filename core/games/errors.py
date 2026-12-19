"""Typed errors for the games metadata clients (P1a).

The video enrichment clients taught the codebase a lesson (see
core/video/enrichment/clients.py): a failed upstream call must surface
as an error the caller records and retries, never as an empty result
that gets mistaken for "the source has nothing". Games clients follow
it — every failure mode below is raised, not returned as None. None
from a client means exactly one thing: the source answered and has no
such game.
"""

from __future__ import annotations

import re

# Transport exceptions (requests/urllib3) embed the full request URL in
# their message — and the games clients put credentials IN that URL
# (ScreenScraper's ssid/sspassword/devpassword query params). Any error
# string built from a transport exception must pass through redact()
# before it is raised, logged, or persisted: a credential must never
# land in an error message, a log line, or the DB's enrichment_error.
_URL_QUERY_RE = re.compile(r"(https?://[^\s'\"\)\]]+)\?[^\s'\"\)\]]*")
_PATH_QUERY_RE = re.compile(r"(/[^\s'\"\)\]]*)\?[^\s'\"\)\]]*")
_SECRET_PAIR_RE = re.compile(
    r"\b(ssid|sspassword|devid|devpassword|client_secret|access_token|password)"
    r"=[^&\s'\"\)\]]+",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    """Strip URL query strings and credential values from ``text``.

    Query strings go wholesale (they are where GET clients carry
    credentials), and any surviving ``key=value`` credential pair is
    blanked individually as a second wall.
    """
    text = _URL_QUERY_RE.sub(r"\1?<redacted>", str(text))
    text = _PATH_QUERY_RE.sub(r"\1?<redacted>", text)
    return _SECRET_PAIR_RE.sub(r"\1=<redacted>", text)


class GamesClientError(Exception):
    """Base for every games metadata-client failure."""


class NotConfiguredError(GamesClientError):
    """The service's credentials are not set up (see core/games/settings.py)."""


class AuthError(GamesClientError):
    """The service rejected the credentials (bad key, expired grant, …)."""


class HttpError(GamesClientError):
    """The service answered with an HTTP failure status."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NetworkError(GamesClientError):
    """The service could not be reached at all (DNS, timeout, reset)."""
