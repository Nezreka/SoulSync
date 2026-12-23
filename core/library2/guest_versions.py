"""Two songs on one album under one title.

A compilation has "Enter Sandman" by three bands, a soundtrack its theme by
the film's singer and by the radio's: :func:`two_songs` tells them apart, by
the release's own tracklist first, then by who sings them. Everything that
looks for a song's row on an album by its title asks it.

The rest of this module is about songs that differ only by their guest.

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
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional

from utils.logging_config import get_logger

logger = get_logger("library2.guest_versions")

_BARE_GUEST = re.compile(r"\s+(?:featuring|feat|ft)\b\.?\s+(\S.*)$", re.IGNORECASE)


class Song(NamedTuple):
    """a song as a row, a payload or a tracklist entry names it"""
    title: Any
    ids: Dict[str, str]
    singers: List[str]
    on_disk: bool = False


def _singers(names: Iterable[Any]) -> List[str]:
    from core.imports.compilation import is_various_artists_name
    return [str(n) for n in names if str(n or "").strip() and not is_various_artists_name(str(n))]


def listed_song(entry: Mapping[str, Any]) -> Song:
    """a tracklist entry as a song"""
    from core.library2.provider_ids import source_ids_from_values
    names = [a.get("name") if isinstance(a, dict) else a for a in entry.get("artists") or ()]
    return Song(entry.get("title") or entry.get("name"), source_ids_from_values(
        spotify_id=entry.get("spotify_id"), musicbrainz_id=entry.get("musicbrainz_id"),
        external_ids=entry.get("external_ids"), isrc=entry.get("isrc")), _singers(names))


def album_songs(conn: Any, album_id: Any) -> Dict[int, Song]:
    """the album's track rows as songs, by track id"""
    from core.library2.artist_merges import _alias_names
    from core.library2.provider_ids import source_ids_from_values
    singers: Dict[int, List[str]] = {}
    for track_id, name, aliases in conn.execute(
            "SELECT x.track_id, ar.name, ar.aliases FROM lib2_track_artists x"
            " JOIN lib2_tracks t ON t.id=x.track_id JOIN lib2_artists ar ON ar.id=x.artist_id"
            " WHERE t.album_id=? ORDER BY x.position", (int(album_id),)):
        singers.setdefault(int(track_id), []).extend([name, *_alias_names(aliases)])
    return {int(r["id"]): Song(r["title"], source_ids_from_values(
        spotify_id=r["spotify_id"], musicbrainz_id=r["musicbrainz_id"], external_ids=r["external_ids"],
        isrc=r["isrc"]), _singers(singers.get(int(r["id"]), ())), bool(r["on_disk"]))
        for r in conn.execute(
            "SELECT t.id, t.title, t.spotify_id, t.musicbrainz_id, t.external_ids, t.isrc,"
            " EXISTS(SELECT 1 FROM lib2_track_files f WHERE f.track_id=t.id AND"
            "  COALESCE(f.file_state,'active')='active') AS on_disk FROM lib2_tracks t WHERE t.album_id=?",
            (int(album_id),))}


def _strangers(one: Song, two: Song) -> bool:
    """both say who sings, and no name is on both"""
    from core.library2.release_credit import credited_to
    return bool(one.singers and two.singers) and not any(
        credited_to(name, (), other.singers) for song, other in ((one, two), (two, one)) for name in song.singers)


def entry_of(song: Song, entries: List[Mapping[str, Any]]) -> Optional[int]:
    """which entry of a tracklist the song is: of those with its title the one
    with its id, else the only one its singer is on. None: the list can't say"""
    from core.library2.importer import dedup_title_key
    key = dedup_title_key(song.title)
    named = [(i, listed) for i, listed in enumerate(map(listed_song, entries))
             if key and dedup_title_key(listed.title) == key]
    for fits in ([i for i, listed in named if song.ids.items() & listed.ids.items()],
                 [i for i, listed in named if not _strangers(song, listed)]):
        if len(fits) == 1:
            return fits[0]
    return None


def two_songs(one: Song, two: Song, lists: Iterable[List[Mapping[str, Any]]] = ()) -> Optional[bool]:
    """are ``one`` and ``two``, of one title on one release, two songs?

    Its tracklist decides: two entries are two songs, one entry is one, and a
    title it has once is never two, whoever a source credits it to. With no
    list to ask they are two when no singer is on both and they are different
    tracks at the same provider or two files on disk; one when they share an
    id. None: nothing says, the caller's own rule stands."""
    from core.library2.importer import dedup_title_key
    key, lists = dedup_title_key(one.title), list(lists)
    said = [a == b for a, b in ((entry_of(one, tracks), entry_of(two, tracks)) for tracks in lists)
            if a is not None and b is not None]
    if said:
        return not all(said)
    if one.ids.items() & two.ids.items():
        return False
    if any(dedup_title_key(e.get("title") or e.get("name")) == key for tracks in lists for e in tracks):
        return None
    apart = bool((one.ids.keys() & two.ids.keys()) - {"isrc"}) or (one.on_disk and two.on_disk)
    return True if apart and _strangers(one, two) else None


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


__all__ = ["Song", "album_has_both", "album_songs", "differ_by_guest", "entry_of", "guests", "is_other_song",
           "listed_song", "names_both", "other_versions", "stored_lists_name_both", "two_songs"]
