"""Two songs on one album that differ only by their guest.

"To the Wilder" and "To the Wilder feat. Elle Fanning" are tracks 1 and 13 of
the same soundtrack; AURORA's deluxe album has "Some Type Of Skin" twice the
same way (#2949, #2950). Everywhere else a "(feat. X)" is only a spelling: one
source writes the guest in the title, another in the artist list, and the
library treats both as one song on purpose (``dedup_title_key``).

So the credit counts only when the album itself says so: its tracks or its
provider tracklist name the song both ways. Nothing here guesses from the
titles alone.
"""

from __future__ import annotations

import re
from typing import Any, FrozenSet, Iterable, List

from utils.logging_config import get_logger

logger = get_logger("library2.guest_versions")

_BARE_GUEST = re.compile(r"\s+(?:featuring|feat|ft)\b\.?\s+(\S.*)$", re.IGNORECASE)


def guests(title: Any) -> FrozenSet[str]:
    """the guests a title names, in brackets or as a bare "feat. X" tail"""
    from core.library2.importer import _FEAT_IN_TITLE_RE, normalize_name
    from core.matching.artist_credit import split_names
    text = str(title or "")
    credits = _FEAT_IN_TITLE_RE.findall(text)
    tail = _BARE_GUEST.search(_FEAT_IN_TITLE_RE.sub("", text))
    if tail:
        credits.append(tail.group(1))
    return frozenset(key for credit in credits for name in split_names(credit)
                     if (key := normalize_name(name)))


def differ_by_guest(one: Any, two: Any) -> bool:
    """the same song title, but only one names a guest, or they name different
    ones. "(feat. A & B)" and "(feat. A)" are one song spelled two ways."""
    a, b = guests(one), guests(two)
    if a == b or a & b:
        return False
    from core.library2.importer import dedup_title_key
    key = dedup_title_key(one)
    return bool(key) and key == dedup_title_key(two)


def names_both(titles: Iterable[Any], one: Any, two: Any) -> bool:
    """``titles`` (one album's) hold a song for each of the two spellings"""
    from core.library2.importer import dedup_title_key
    key, a, b = dedup_title_key(one), guests(one), guests(two)
    found_one = found_two = False
    for title in titles:
        if dedup_title_key(title) != key:
            continue
        named = guests(title)
        found_one = found_one or named == a or bool(named & a)
        found_two = found_two or named == b or bool(named & b)
    return found_one and found_two


def _tracklists(conn: Any, album_id: int) -> List[List[str]]:
    """the titles of each provider tracklist stored for the album"""
    from core.library2.title_heals import _tracklists as stored
    return [[str(entry.get("title") or entry.get("name") or "") for entry in tracks]
            for tracks in stored(conn, album_id)]


def stored_lists_name_both(conn: Any, album_id: Any, one: Any, two: Any) -> bool:
    """a provider tracklist stored for the album has a song for each"""
    return differ_by_guest(one, two) and any(
        names_both(titles, one, two) for titles in _tracklists(conn, int(album_id)))


def album_has_both(conn: Any, album_id: Any, one: Any, two: Any) -> bool:
    """``one`` and ``two`` are two songs of this album, not two spellings.

    One tracklist naming both is the proof. Without a tracklist the album's
    own rows are read, and there the two must sit in different places: the
    same song can have a second row under another spelling."""
    if not album_id or not differ_by_guest(one, two):
        return False
    lists = _tracklists(conn, int(album_id))
    if lists:
        return any(names_both(titles, one, two) for titles in lists)
    slots: dict = {}
    for title, disc, number in conn.execute(
            "SELECT title, COALESCE(disc_number, 1), track_number FROM lib2_tracks "
            "WHERE album_id=? AND title IS NOT NULL AND track_number IS NOT NULL", (int(album_id),)):
        slots.setdefault((disc, number), str(title))
    return names_both(slots.values(), one, two)


def is_other_song(database: Any, title: Any, track: Any) -> bool:
    """``track`` (a library row) is the album's other version of ``title``,
    so owning it is not owning ``title``. Never raises."""
    owned = getattr(track, "title", None)
    if not differ_by_guest(title, owned):
        return False
    try:
        from contextlib import closing
        with closing(database._get_connection()) as conn:
            return album_has_both(conn, getattr(track, "album_id", None), title, owned)
    except Exception as exc:  # noqa: BLE001 - no proof is the old behaviour
        logger.debug("guest version check for %r skipped: %s", title, exc)
        return False


def other_versions(database: Any, title: Any, album: Any) -> List[str]:
    """the titles an album of this name gives the same song with other guests
    (or none), when it holds ``title`` too. [] for nearly every song."""
    from contextlib import closing

    from core.library2.importer import dedup_title_key
    key = dedup_title_key(title)
    if not key or not str(album or "").strip():
        return []
    found: List[str] = []
    with closing(database._get_connection()) as conn:
        for (album_id,) in conn.execute(
                "SELECT id FROM lib2_albums WHERE LOWER(title)=LOWER(?) LIMIT 20", (str(album).strip(),)).fetchall():
            lists = _tracklists(conn, album_id) or [[str(r[0]) for r in conn.execute(
                "SELECT title FROM lib2_tracks WHERE album_id=? AND title IS NOT NULL", (album_id,))]]
            for other in {t for titles in lists for t in titles if dedup_title_key(t) == key}:
                if other not in found and album_has_both(conn, album_id, title, other):
                    found.append(other)
    return found


__all__ = ["album_has_both", "differ_by_guest", "guests", "is_other_song", "names_both", "other_versions",
           "stored_lists_name_both"]
