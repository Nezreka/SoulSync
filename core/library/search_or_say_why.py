"""search a service for a match by hand, and say why when it couldn't be asked.

a missing discogs token, a key last.fm refused and a source that is down all
came back as an empty list, and the match window said "No results" about an
artist that has a page there (#3185).
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List

from core import settings_i18n
from core.lookup_failures import BUSY, REFUSED, UNREACHABLE, watch_lookup_failures

NOT_SET_UP = "not_set_up"

#: these need the user's own key or login before they answer a search. spotify
#: isn't here: without a login another source answers for it
_NEEDS_ACCOUNT = {"discogs": "Discogs", "lastfm": "Last.fm", "genius": "Genius", "tidal": "Tidal", "qobuz": "Qobuz"}
_LABELS = {**_NEEDS_ACCOUNT, "spotify": "Spotify", "itunes": "iTunes", "deezer": "Deezer",
           "musicbrainz": "MusicBrainz", "audiodb": "AudioDB", "amazon": "Amazon Music",
           "jiosaavn": "JioSaavn", "bandcamp": "Bandcamp"}

_SAID = {
    NOT_SET_UP: ("notSetUp", "{service} isn't set up yet, so it couldn't be searched. "
                             "You can add it in Settings > Connections."),
    REFUSED: ("refused", "{service} didn't accept the saved key or login, so it couldn't be searched. "
                         "Check it in Settings > Connections."),
    BUSY: ("busy", "{service} gets too many requests right now. Try again in a minute."),
    UNREACHABLE: ("unreachable", "{service} couldn't be reached. Try again in a moment."),
}


class CouldNotSearch(Exception):
    """the service was never asked, or didn't answer. ``why``: not_set_up,
    refused, busy or unreachable."""

    def __init__(self, service: str, why: str):
        self.service, self.why = service, why
        super().__init__(_sentence(service, why))


def _sentence(service: str, why: str) -> str:
    if service == "lastfm" and why == REFUSED:
        # last.fm tells more: since december it wants a pro subscription
        from core.lastfm_client import LASTFM_READS_PRO_MESSAGE, PRO_READS_CODE, _configured_key, key_rejection
        if (key_rejection(_configured_key()) or {}).get("code") == PRO_READS_CODE:
            return settings_i18n.text("settings.server.match.lastfmPro", LASTFM_READS_PRO_MESSAGE)
    key, english = _SAID[why]
    label = _LABELS.get(service, service)
    return settings_i18n.text(f"settings.server.match.{key}", english.format(service=label), service=label)


def search_or_say_why(search: Callable[[str, str, str], List[Dict[str, Any]]], service: str, entity_type: str,
                      query: str, *, configured: Callable[[str], bool]) -> List[Dict[str, Any]]:
    """``search``'s hits. an empty list means the service was asked and has
    nothing; raises CouldNotSearch otherwise. it is asked without a key too: a
    pasted discogs id is read without one."""
    missing = service in _NEEDS_ACCOUNT and not configured(service)
    with watch_lookup_failures() as asked:
        try:
            hits = search(service, entity_type, query)
        except Exception:
            if missing:
                raise CouldNotSearch(service, NOT_SET_UP) from None
            if asked.count > 0:
                raise CouldNotSearch(service, _reason(service, asked.why)) from None
            raise
    if hits:
        return hits
    if missing:
        raise CouldNotSearch(service, NOT_SET_UP)
    if asked.count > 0:
        raise CouldNotSearch(service, _reason(service, asked.why))
    return hits or []


def _reason(service: str, why: str) -> str:
    # no key that could be refused: itunes says 403 when it is asked too often
    if why == REFUSED and service not in _NEEDS_ACCOUNT and service != "spotify":
        return BUSY
    return why or UNREACHABLE
