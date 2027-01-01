"""The one of a source's answers that is the library's own album or song.

A worker searches by artist and title and gets a list. ``pick`` gives back the
closest one that ``whose`` says is the library's, or none: no match is
recoverable, a stranger's one ends up in ids, isrc, years, credits and the
tracklist. A release whose credits don't tell is asked for its songs first, and
a live cut or a remix isn't the song. ``on_its_album`` finds a song on the
release its album is matched to, and ``refuses`` doubts an id stored already.

``Ours.named`` does the same for a caller that has names and no library row.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

import re
from contextlib import closing
from core.acceleration import ratio as sequence_ratio
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from core.library2.whose import (
    OTHER, SAME, UNKNOWN, HeldAlbum, HeldSong, held_album, held_song, its_recording, number, real_names,
    whose_album, whose_song,
)
from core.matching.recording_length import same_length

#: a source is asked for the songs of this many releases per album
ASKED = 2

#: a release's id -> its songs, as the source sends them
Songs = Callable[[Any], Optional[Iterable[Any]]]


class Hit(NamedTuple):
    """what a source's record says"""
    title: str
    artists: Tuple[Any, ...]
    code: Optional[str]
    #: in ms
    length: int
    record: Any


def field(record: Any, *names: str) -> Any:
    """the first of ``names`` a record has, a dict's or a client object's"""
    for name in names:
        value = record.get(name) if isinstance(record, Mapping) else getattr(record, name, None)
        if value not in (None, "", [], {}):
            return value
    return None


def _length(record: Any) -> int:
    """``duration_ms``, or ``duration`` in seconds or as Tidal writes it (PT3M36S)"""
    length = number(field(record, "duration_ms"))
    if length:
        return length
    value = field(record, "duration")
    if isinstance(value, str) and value.startswith("PT"):
        return sum(int(float(count) * each) for unit, each in (("H", 3600000), ("M", 60000), ("S", 1000))
                   for count in re.findall(rf"([\d.]+){unit}", value))
    try:
        return max(0, int(float(value or 0) * 1000))
    except (TypeError, ValueError):
        return 0


def read(record: Any) -> Hit:
    """title, artists, isrc and length of a source's own record: the dict it
    sends, or a client's object"""
    from core.library2.tag_cache import plausible_isrc
    title, version = str(field(record, "title", "name") or ""), str(field(record, "version") or "")
    if version and version.casefold() not in title.casefold():
        title = f"{title} ({version})"
    artists: List[Any] = []
    for name in ("artists", "contributors", "artist", "performer"):
        value = field(record, name)
        artists += value if isinstance(value, (list, tuple)) else [value] if value else []
    ids = field(record, "artist_ids")
    if isinstance(ids, (list, tuple)) and len(ids) == len(artists):
        artists = [{"id": artist_id, "name": artist} if isinstance(artist, str) else artist
                   for artist_id, artist in zip(ids, artists, strict=True)]
    code = field(record, "isrc") or field(field(record, "external_ids") or {}, "isrc")
    if isinstance(code, Mapping):
        code = code.get("value") or code.get("id")
    return Hit(title, tuple(artists), plausible_isrc(code), _length(record), record)


def said(record: Any, its_id: Any) -> Dict[str, Any]:
    """what a source says its match for a song is, kept with the match
    (``enrichment``): title, length, isrc and who it is by. without it nobody
    can tell later whether it is the recording on disk"""
    hit = read(record)
    artists = [{"id": str(field(one, "id")), "name": str(field(one, "name"))} for one in hit.artists
               if not isinstance(one, str) and field(one, "id") and field(one, "name")]
    return {"provider_entity_id": str(its_id), "title": hit.title, "duration_ms": hit.length, "isrc": hit.code,
            "artists": list({one["id"]: one for one in artists}.values())}


def song_of(record: Any) -> Dict[str, Any]:
    """a song of a source's tracklist, the way ``whose_album`` reads it"""
    hit = read(record)
    return {"title": hit.title, "duration_ms": hit.length, "artists": hit.artists,
            "credited_as": field(record, "credited_as"),
            "track_number": number(field(record, "track_number", "trackNumber", "track_position")),
            "disc_number": number(field(record, "disc_number", "volumeNumber", "media_number", "disk_number"))}


def _another_version(title: Any, other: str) -> bool:
    """a live cut, a remix, a slowed one of the same name"""
    from core.text.title_match import recording_version_markers
    return recording_version_markers(str(title or "")) != recording_version_markers(other)


def _alike(title: Any, other: str) -> float:
    return sequence_ratio(str(title or "").casefold(), other.casefold())


class Ours:
    """the library's album or song, beside what a source answers"""

    def __init__(self, service: str, held: Any, db: Any = None, songs: Optional[Songs] = None,
                 track_id: Any = None):
        self.service, self.held = service, held
        self._db, self._songs, self._track_id = db, songs, track_id
        self._its_release: Optional[Tuple[Any, List[Any], Tuple[int, int]]] = None

    @classmethod
    def album(cls, db: Any, album_id: Any, service: str, songs: Optional[Songs] = None) -> Ours:
        with closing(db._get_connection()) as conn:
            return cls(service, held_album(conn, album_id), db, songs)

    @classmethod
    def song(cls, db: Any, track_id: Any, service: str, songs: Optional[Songs] = None) -> Ours:
        with closing(db._get_connection()) as conn:
            return cls(service, held_song(conn, track_id), db, songs, track_id)

    @classmethod
    def named(cls, service: str, artists: Iterable[Any], *, codes: Iterable[Any] = (), length: Any = 0) -> Ours:
        from core.library2.tag_cache import plausible_isrc
        return cls(service, HeldSong(real_names(artists), {}, frozenset(map(plausible_isrc, codes)) - {None},
                                     number(length)))

    @property
    def codes(self) -> FrozenSet[str]:
        return self.held.codes if isinstance(self.held, HeldSong) else frozenset()

    def _says(self, hit: Hit, songs: Optional[List[Dict[str, Any]]] = None) -> str:
        if self.held is None:
            return OTHER  # the row is gone

        def ask(conn: Any) -> str:
            if isinstance(self.held, HeldAlbum):
                return whose_album(self.held, self.service, hit.artists, songs, conn)
            return whose_song(self.held, self.service, hit.artists, hit.code, hit.length, conn, hit.title)

        if self._db is None:
            return ask(None)
        with closing(self._db._get_connection()) as conn:
            return ask(conn)

    def _with_its_songs(self, hit: Hit, credits: bool = True) -> str:
        """whose it is, its songs known. what can't be had or compared tells
        nothing. without ``credits`` the songs alone decide"""
        if self._songs is None or not getattr(self.held, "songs", ()):
            return UNKNOWN
        songs = [song_of(record) for record in self._songs(field(hit.record, "id")) or ()]
        if not credits:
            hit, songs = hit._replace(artists=()), [{**song, "artists": ()} for song in songs]
        return self._says(hit, songs) if songs else UNKNOWN

    def _near(self, hit: Hit) -> Optional[bool]:
        """as long as the library's song? None when one side doesn't know"""
        return same_length(getattr(self.held, "length", 0), hit.length)

    def _another_recording(self, hit: Hit) -> bool:
        """another cut or take than the file, whatever release it is on: the
        album may be matched to the edition with the long ones"""
        return isinstance(self.held, HeldSong) and its_recording(
            self.held, hit.title, hit.code, hit.length) is False

    def refuses(self, record: Any) -> bool:
        """is it somebody else's for certain? its songs have the last word, and
        a song on its album's own release is the library's whoever sings it, but
        never another recording"""
        hit = read(record)
        if self._another_recording(hit):
            return True
        said = self._says(hit)
        if said != SAME and isinstance(self.held, HeldAlbum):
            said = self._with_its_songs(hit)
        elif said == OTHER and self._songs is not None:
            _album_id, songs, _place = self._release()
            known, its = {str(field(song, "id") or "") for song in songs}, str(field(record, "id") or "")
            return not (its and its in known and self._is_our_release())
        return said == OTHER

    def pick(self, title: Any, records: Optional[Iterable[Any]], fits: Callable[[str], bool]) -> Any:
        """the closest of ``records`` that is the library's, None when there
        is none. ``fits``: the caller's own check of a title. a song with the
        code of the file needs none"""
        song = isinstance(self.held, HeldSong)

        def far(hit: Hit) -> tuple:
            return (hit.code not in self.codes, _another_version(title, hit.title), -_alike(title, hit.title),
                    self._near(hit) is False)

        unsure = []
        for hit in sorted(map(read, records or ()), key=far):
            other = _another_version(title, hit.title)
            if hit.code not in self.codes:
                if not fits(hit.title) or song and (other or self._near(hit) is False):
                    continue
            said = self._says(hit)
            if said == SAME and (song or not other):
                return hit.record
            if said in (SAME, UNKNOWN):
                unsure.append((hit, not other))
        # another version of the album only when the songs on disk are on it
        return next((hit.record for hit, credits in unsure[:ASKED] if self._with_its_songs(hit, credits) == SAME),
                    None)

    def holds_our_songs(self, record: Any) -> bool:
        """are the songs on disk on this release? whoever it is by"""
        return self._with_its_songs(read(record), credits=False) == SAME

    def its_place(self) -> Tuple[int, int]:
        """the song's disc and number"""
        return self._release()[2]

    def _release(self) -> Tuple[Any, List[Any], Tuple[int, int]]:
        """the song's album, the songs of the release that is matched to, and
        the song's place"""
        if self._its_release is None:
            from core.library2.worker_support import stored_provider_id
            with closing(self._db._get_connection()) as conn:
                row = conn.execute("SELECT album_id, disc_number, track_number FROM lib2_tracks WHERE id=?",
                                   (self._track_id,)).fetchone()
                album_id, disc, place = tuple(row) if row else (None, 0, 0)
                release = stored_provider_id(conn, "album", album_id, self.service) if row else None
            songs = list(self._songs(release) or ()) if release and self._songs else []
            self._its_release = album_id, songs, (number(disc) or 1, number(place))
        return self._its_release

    def its_album(self) -> Tuple[Any, Optional[Ours]]:
        """the song's album, beside the release that is matched to. None in
        place of it when the source has no songs of it"""
        album_id, songs, _place = self._release()
        return album_id, (Ours.album(self._db, album_id, self.service, songs=lambda _release: songs)
                          if songs else None)

    def _is_our_release(self) -> bool:
        _album_id, album = self.its_album()
        return album is not None and album._with_its_songs(read({})) == SAME

    def on_its_album(self, title: Any, fits: Callable[[str], bool]) -> Any:
        """the song on the release its album is matched to, None when it isn't
        there. a stranger's name on it only counts when that release is the
        library's by its songs: the album may be matched to somebody else's"""
        from core.library2.importer import dedup_title_key
        _album_id, songs, place = self._release()

        def close(record: Any) -> tuple:
            hit, song, near = read(record), song_of(record), self._near(read(record))
            there = bool(place[1]) and (song["disc_number"] or 1, song["track_number"]) == place
            same = dedup_title_key(hit.title) == dedup_title_key(title)
            # nearly the title ("Part II" for "Part I") needs the length too
            right = hit.code in self.codes or fits(hit.title) and (
                there and near or not _another_version(title, hit.title) and (same or near is not False))
            return bool(right), hit.code in self.codes, same, there, bool(near), _alike(title, hit.title)

        best = max((song for song in songs if field(song, "id") and not self._another_recording(read(song))),
                   key=close, default=None)
        if best is None or not close(best)[0]:
            return None
        return best if self._says(read(best)) != OTHER or self._is_our_release() else None


__all__ = ["Hit", "Ours", "field", "read", "song_of"]
