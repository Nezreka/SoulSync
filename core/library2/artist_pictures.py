"""Whose picture an artist keeps (#3027).

The first source that had one won for good, whatever it was: Deezer answered
before anybody else and had a game cover for one artist and a stand-in for
another, with Spotify's own photo of both an id away.

With an order set (Settings > Metadata > Preferred artist picture sources) a
listed source replaces the picture of one listed after it, of one that isn't
listed, and of the media server. Who a picture came from is read off its
address, so it counts for the ones already in the library too. With no order,
the default, everything stays as it was. A picture somebody chose is locked and
none of this touches it.
"""

from __future__ import annotations

from typing import Any, List, Optional, Sequence

from core.library2.album_facts import cover_source

ORDER_KEY = "metadata_enhancement.artist_art_order"

# the ones with pictures of artists. apple and amazon have none, theirs is the
# cover of an album
SOURCES = ("spotify", "deezer", "audiodb", "discogs", "tidal", "qobuz", "genius")


def picture_order(config_manager: Any = None) -> List[str]:
    """the sources in the person's order, [] when none is set"""
    if config_manager is None:
        try:
            from core.settings import config_manager
        except Exception:  # noqa: BLE001 - no settings: no order
            return []
    raw = config_manager.get(ORDER_KEY, None)
    names = [str(name or "").strip().lower() for name in raw] if isinstance(raw, (list, tuple)) else []
    return [name for name in dict.fromkeys(names) if name in SOURCES]


def takes_picture(current: Any, provider: Any, *, fills: bool = False,
                  order: Optional[Sequence[str]] = None) -> bool:
    """may ``provider``'s picture take the place of the ``current`` one?
    ``fills``: a writer that only fills an artist without one, as the
    enrichment workers do, unless the order says more"""
    if not str(current or "").strip():
        return True
    order = picture_order() if order is None else order
    if not order:
        return not fills
    name, has = str(provider or "").strip().lower(), cover_source(current)
    if name in order:
        return has not in order or order.index(name) <= order.index(has)
    return not fills and has not in order


def available_sources() -> List[str]:
    """the ones this install can ask, for the settings page"""
    from core.metadata.registry import get_client_for_source
    found = []
    for name in SOURCES:
        try:
            if name in ("audiodb", "genius"):       # asked by their own workers
                usable = name == "audiodb" or _has_genius()
            else:
                client = get_client_for_source(name)
                # spotify answers without an account too, and is only handed out when it does
                usable = client is not None and (name in ("spotify", "deezer") or bool(client.is_authenticated()))
        except Exception:  # noqa: BLE001 - one that can't say isn't offered
            usable = False
        if usable:
            found.append(name)
    return found


def _has_genius() -> bool:
    from core.settings import config_manager
    return bool(config_manager.get("genius.access_token", ""))


__all__ = ["ORDER_KEY", "SOURCES", "available_sources", "picture_order", "takes_picture"]
