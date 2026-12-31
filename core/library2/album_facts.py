"""Whose cover and release date an album keeps (#2951).

An album refresh asks every provider in turn, and each one that knew the album
wrote its date and its cover over the last one's. Discogs is asked last, so a
2019 EP became 2023 (its purple vinyl reissue) with a photo of the sleeve.
Genres got an order for this in #2487 (``genre_source``); these are the rules
for the other two:

* a cover follows the cover art order downloads use (Settings > Metadata). A
  source outside it only fills an album that has no cover.
* a date follows the metadata source order, and who wrote it is kept in
  ``date_source``. A Discogs or MusicBrainz release is one pressing, so its
  date is that pressing's: it only fills an album that has none, unless that
  source is the main one. A date nobody is recorded for (the import's own, or
  written before this) gives way to the main source, or to an earlier date.
* an album came out once. A later year is a reissue's or an upload's, whoever
  says it and however often: it never replaces an earlier one. One re-tag made
  a 1977 album one of this year because the main source had put it up again.

This goes for an enrich and a Full Retag alike. Only a retag from one provider
somebody picked takes that one's cover, whatever the cover order says. An
album pinned to a release by hand has that release's date.

The rules are in docs/library-v2-data-flow.md, "Which field a provider may replace".
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date
from typing import Any, List, Optional, Sequence
from urllib.parse import urlsplit

# where each source's covers live, by the end of the host name
_COVER_HOSTS = (
    ("discogs.com", "discogs"), ("scdn.co", "spotify"), ("spotifycdn.com", "spotify"),
    ("dzcdn.net", "deezer"), ("deezer.com", "deezer"), ("mzstatic.com", "itunes"),
    ("coverartarchive.org", "caa"), ("archive.org", "caa"), ("theaudiodb.com", "audiodb"),
    ("qobuz.com", "qobuz"), ("tidal.com", "tidal"), ("genius.com", "genius"),
)
_ONE_PRESSING = frozenset({"discogs", "musicbrainz"})


def cover_source(url: Any) -> Optional[str]:
    """who a stored cover came from, by its address. None for a media
    server's, an uploaded one, or a host nobody here writes"""
    try:
        host = (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return None
    return next((name for end, name in _COVER_HOSTS if host == end or host.endswith("." + end)), None)


def _art_name(provider: Any) -> str:
    name = str(provider or "").strip().lower()
    return "caa" if name == "musicbrainz" else name


def cover_order() -> List[str]:
    """the cover art order downloads use, or the metadata order when none is set"""
    from core.metadata.art_sources import ART_CAPABLE_SOURCES, effective_art_order
    try:
        from core.settings import config_manager
        order = effective_art_order(config_manager.get("metadata_enhancement.album_art_order"),
                                    prefer_caa_art=bool(config_manager.get("metadata_enhancement.prefer_caa_art")))
    except Exception:  # noqa: BLE001 - no settings: the metadata order
        order = []
    if order:
        return list(order)
    from core.library2.provider_adapters import configured_source_order
    names = [_art_name(name) for name in configured_source_order()]
    return [name for name in dict.fromkeys(names) if name in ART_CAPABLE_SOURCES]


def takes_cover(current: Any, provider: Any, order: Optional[Sequence[str]] = None) -> bool:
    """may ``provider``'s cover replace the album's ``current`` one?"""
    if not str(current or "").strip():
        return True
    order = cover_order() if order is None else order
    name, has = _art_name(provider), cover_source(current)
    if name not in order:
        return bool(name) and name == has
    return has not in order or order.index(name) <= order.index(has)


def _no_date(value: str) -> bool:
    """nothing, or what a source writes for it: 0, 1900-01-01"""
    return not value[:4].isdigit() or int(value[:4]) <= 1900


def takes_date(current: Any, written_by: Any, provider: Any, incoming: Any,
               order: Optional[Sequence[str]] = None) -> bool:
    """may ``provider``'s ``incoming`` date replace the album's ``current`` one?"""
    current, incoming = str(current or "").strip(), str(incoming or "").strip()
    name, has = str(provider or "").strip().lower(), str(written_by or "").strip().lower()
    if _no_date(current):
        return True
    # one that isn't out yet can still be put off
    if incoming[:4] > current[:4] and current <= date.today().isoformat():
        return False
    if name == has:
        return True
    if order is None:
        from core.library2.provider_adapters import configured_source_order
        order = configured_source_order()
    main = bool(order) and name == order[0]
    if main:
        return True
    if name in _ONE_PRESSING or name not in order:
        return False
    if not has:
        # the same date to the day, or an earlier one. a later one is a reissue
        return incoming.startswith(current) or incoming[:len(current)] < current[:len(incoming)]
    return has not in order or has in _ONE_PRESSING and has != order[0] or order.index(name) <= order.index(has)


def _pinned_to(row: Any, provider: Any) -> bool:
    """somebody chose this source's release for the album"""
    keys = row.keys()
    return bool("canonical_locked" in keys and row["canonical_locked"]
                and str(row["canonical_source"] or "").lower() == str(provider or "").strip().lower())


def keep_better(conn: Any, album_id: int, metadata: Any, provider: Any, *, any_cover: bool = False) -> Any:
    """``metadata`` without the cover and date this album has better ones for"""
    row = conn.execute("SELECT * FROM lib2_albums WHERE id=?", (int(album_id),)).fetchone()
    if row is None:
        return metadata
    keys = row.keys()
    changes = {}
    if not any_cover and getattr(metadata, "image_url", None) and not takes_cover(row["image_url"], provider):
        changes["image_url"] = None
    current = str(row["release_date"] or row["year"] or "")
    if row["year"] and str(row["year"]) < current[:4]:
        current = str(row["year"])  # the two disagree: it was out by then
    incoming = getattr(metadata, "release_date", None) or getattr(metadata, "year", None)
    written_by = row["date_source"] if "date_source" in keys else None
    if incoming and not _pinned_to(row, provider) and not takes_date(current, written_by, provider, incoming):
        changes.update(release_date=None, year=None)
    return replace(metadata, **changes) if changes else metadata


def record_date_source(conn: Any, album_id: int, provider: Any) -> None:
    if provider and "date_source" in {r[1] for r in conn.execute("PRAGMA table_info(lib2_albums)")}:
        conn.execute("UPDATE lib2_albums SET date_source=? WHERE id=?",
                     (str(provider).strip().lower(), int(album_id)))


__all__ = ["cover_order", "cover_source", "keep_better", "record_date_source", "takes_cover", "takes_date"]
