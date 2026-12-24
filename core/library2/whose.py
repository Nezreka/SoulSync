"""Whose is it? The album or song a source found by its title is often another
artist's of the same name.

iamalex' "1998" got the release of Binary Finary, and with it five songs nobody
owns, the year 1999 and Binary Finary as a second artist of the song on disk.
One song in three carried the isrc of a stranger's song (#2974).

A release is the library's album when one of these says so, each enough alone:

- it names the album's artist, by id or by name (``could_be``: an alias,
  another script, one name inside a credit line). a song on it by them counts
  too: a film's album is the composer's,
- the songs on disk are on it, at least half of them: the same title and
  length, or the same place and length when the titles are written another way.
  that is the release whatever its artist is called there.

A song is the library's when it names its artist, or has the isrc of the file
and its length. The row's own isrc says nothing about a song on disk: it may
have come with another match.

It is somebody else's (``OTHER``) when it says who it is by and all of it says
no. In between is ``NAMED``, for albums: it names somebody else and the songs
can't be compared, or only a guest of the album's songs is on it. That keeps a
new match off and never takes an old one away. ``UNKNOWN``: nothing to go by
yet, or its songs would tell and weren't asked for.
"""

from __future__ import annotations

import json
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Tuple

SAME, OTHER, NAMED, UNKNOWN = "same", "other", "named", "unknown"

#: two sources give one recording lengths this far apart at most (ms)
LENGTH = 3000
#: a lone title track has to be this close. its title is why the release was
#: found, and a cover of it is often about as long
TITLE_TRACK_LENGTH = 1000

Ids = Mapping[str, FrozenSet[str]]


class Song(NamedTuple):
    title_key: str
    length: int
    place: Tuple[int, int]


class HeldAlbum(NamedTuple):
    """what the library holds of an album"""
    #: the album's artist, with every name of theirs. none under Various Artists
    names: Tuple[str, ...]
    #: who else its songs and files name
    guests: Tuple[str, ...]
    #: the artist's ids, by service
    ids: Ids
    title_key: str
    #: its songs on disk
    songs: Tuple[Song, ...]


class HeldSong(NamedTuple):
    """what the library holds of a song"""
    #: its album's artist with every name of theirs, and who the song and its
    #: files name
    names: Tuple[str, ...]
    ids: Ids
    #: its files' isrc, the row's own only while there is no file
    codes: FrozenSet[str]
    length: int


def _json(raw: Any) -> Dict[str, Any]:
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else raw
    except (TypeError, ValueError):
        value = None
    return value if isinstance(value, dict) else {}


def number(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def real_names(values: Iterable[Any], but: Iterable[str] = ()) -> Tuple[str, ...]:
    """each name once, Various Artists left out"""
    from core.imports.compilation import is_various_artists_name
    kept = dict.fromkeys(str(value).strip() for value in values if str(value or "").strip())
    return tuple(name for name in kept if name not in but and not is_various_artists_name(name))


_ARTIST = "ar.id, ar.name, ar.aliases, ar.spotify_id, ar.musicbrainz_id, ar.external_ids"


def _artist(conn: Any, row: Iterable[Any]) -> Tuple[List[Any], Ids]:
    """every name and id of the artist (``_ARTIST``), none of Various Artists"""
    from core.imports.compilation import is_various_artists_name
    from core.library2.artist_id_names import _alias_group_names
    from core.library2.artist_merges import _alias_names
    artist_id, name, aliases, spotify_id, musicbrainz_id, external_ids = row
    if artist_id is None or is_various_artists_name(name):
        return [], {}
    ids: Dict[str, set] = {str(service): {str(value)} for service, value in _json(external_ids).items() if value}
    for service, value in (("spotify", spotify_id), ("musicbrainz", musicbrainz_id)):
        if value:
            ids.setdefault(service, set()).add(str(value))
    return ([name, *_alias_names(aliases), *_alias_group_names(conn, artist_id)],
            {service: frozenset(values) for service, values in ids.items()})


def held_album(conn: Any, album_id: Any) -> Optional[HeldAlbum]:
    """the library's side of an album, None when there is no such album"""
    from core.library2.importer import dedup_title_key
    album = conn.execute(
        f"SELECT al.title, {_ARTIST} FROM lib2_albums al"
        "  LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE al.id=?", (album_id,)).fetchone()
    if album is None:
        return None
    title, *artist = tuple(album)
    names, ids = _artist(conn, artist)
    guests: List[Any] = []
    songs: Dict[int, Song] = {}
    for track_id, song, length, disc, place, track_artist, raw in conn.execute(
            "SELECT t.id, t.title, t.duration, t.disc_number, t.track_number, t.track_artist, f.tags_json"
            "  FROM lib2_tracks t JOIN lib2_track_files f ON f.track_id=t.id"
            " WHERE t.album_id=? AND COALESCE(f.file_state,'active')='active' ORDER BY t.id, f.id",
            (album_id,)):
        # the file first: what the row says can be the other release's
        tags = _json(raw)
        songs.setdefault(int(track_id), Song(
            dedup_title_key(song), number(tags.get("duration_ms")) or number(length),
            (number(tags.get("disc_number")) or number(disc) or 1,
             number(tags.get("track_number")) or number(place))))
        guests += [track_artist, tags.get("artist"), tags.get("albumartist")]
    own = real_names(names)
    return HeldAlbum(own, real_names(guests, own), ids, dedup_title_key(title), tuple(songs.values()))


def held_song(conn: Any, track_id: Any) -> Optional[HeldSong]:
    """the library's side of a song, None when there is no such song"""
    from core.library2.tag_cache import plausible_isrc
    song = conn.execute(
        f"SELECT t.track_artist, t.isrc, t.duration, {_ARTIST} FROM lib2_tracks t"
        "  JOIN lib2_albums al ON al.id=t.album_id"
        "  LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE t.id=?", (track_id,)).fetchone()
    if song is None:
        return None
    track_artist, code, length, *artist = tuple(song)
    names, ids = _artist(conn, artist)
    files = [_json(raw) for (raw,) in conn.execute(
        "SELECT tags_json FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')='active'"
        " ORDER BY COALESCE(is_primary,0) DESC, id", (track_id,))]
    names += [track_artist, *(tags.get(key) for tags in files for key in ("artist", "albumartist"))]
    codes = {plausible_isrc(value) for value in ([tags.get("isrc") for tags in files] if files else [code])}
    return HeldSong(real_names(names), ids, frozenset(codes - {None}),
                    next((number(tags.get("duration_ms")) for tags in files if tags.get("duration_ms")), 0)
                    or number(length))


def _credits(artists: Iterable[Any]) -> Tuple[List[Tuple[str, str]], bool]:
    """(name, id) of whatever a source sends, names or dicts, and whether it
    said Various Artists. those are nobody"""
    from core.imports.compilation import is_various_artists_name
    out, various = [], False
    for artist in [artists] if isinstance(artists, (str, Mapping)) else artists or ():
        name, artist_id = (artist.get("name"), artist.get("id")) if isinstance(artist, Mapping) \
            else (getattr(artist, "name", artist), getattr(artist, "provider_id", None))
        name = str(name or "").strip()
        if is_various_artists_name(name):
            various = True
        elif (name or artist_id) and name.casefold() != "unknown artist":
            out.append((name, str(artist_id or "")))
    return out, various


def _is_credited(name: str, said: List[str], conn: Any) -> bool:
    """the whole of ``name`` is: as it is, inside a credit line, billed longer
    ("... and Chorus"), or its parts one by one"""
    from core.library2.artist_id_names import _keys, _segments, distinct_markers, names_agree
    if any(names_agree(part, name, conn) for other in said for part in (other, *_segments(other))):
        return True
    if any(long_.startswith(short + " ") for other in said if distinct_markers(other) == distinct_markers(name)
           for short in _keys(name) if " " in short for long_ in _keys(other)):
        return True
    parts = _segments(name)
    return bool(parts) and all(any(names_agree(one, part, conn) for other in said
                                   for one in (other, *_segments(other))) for part in parts)


def _named(names: Iterable[str], credits: Iterable[Tuple[str, str]], conn: Any) -> Optional[bool]:
    """is one of ``names`` credited? None when that can't be told: no name at
    all, all of it in another script, or one half of a duo without the other
    ("Fred V" for Fred V & Grafix, #2456)"""
    from core.library2.artist_id_names import _fold, could_be
    from core.library2.musicbrainz_identity import nothing_to_read
    names, said = list(names), list(dict.fromkeys(name for name, _id in credits if name))
    if {_fold(name) for name in names} & {_fold(name) for name in said}:
        return True
    if any(_is_credited(name, said, conn) for name in names):
        return True
    if any(could_be(other, name, conn) for other in said for name in names):
        return None
    return False if any(not nothing_to_read(name, other) for other in said for name in names) else None


def _holds_the_songs(album: HeldAlbum, tracks: List[Mapping[str, Any]], *, title_track: int) -> Optional[bool]:
    """are at least half of the songs on disk on the release? None when that
    can't be compared. ``title_track``: how close a lone one has to be"""
    from core.library2.importer import dedup_title_key
    by_title: Dict[str, List[int]] = {}
    by_place: Dict[Tuple[int, int], int] = {}
    for track in tracks:
        length = number(track.get("duration_ms"))
        by_title.setdefault(dedup_title_key(track.get("title") or track.get("name")), []).append(length)
        by_place[(number(track.get("disc_number")) or 1, number(track.get("track_number")))] = length
    songs = album.songs
    if not by_title or not songs:
        return None
    apart = [min((abs(song.length - length) for length in by_title.get(song.title_key, ())
                  if song.length and length), default=None) for song in songs]
    fits = [(song, off) for song, off in zip(songs, apart, strict=True) if off is not None and off <= LENGTH]
    if len(fits) * 2 >= len(songs) and (len(fits) > 1 or any(
            off <= title_track or not _title_track(song, album.title_key) for song, off in fits)):
        return True
    in_place = sum(1 for song in songs if song.length and song.place[1] and by_place.get(song.place)
                   and abs(song.length - by_place[song.place]) <= LENGTH)
    if in_place >= 3 and in_place * 2 >= len(songs):
        return True
    unsure = sum(1 for song, off in zip(songs, apart, strict=True) if off is None and song.title_key in by_title)
    return None if unsure and (len(fits) + unsure) * 2 >= len(songs) else False


def _title_track(song: Song, title_key: str) -> bool:
    short, long_ = sorted((song.title_key, title_key), key=len)
    return long_.startswith(short)


def whose_album(album: HeldAlbum, service: str, artists: Iterable[Any] = (),
                tracks: Optional[Iterable[Mapping[str, Any]]] = None, conn: Any = None) -> str:
    """``artists``: who the source credits the release to, names or ``{"name",
    "id"}``. ``tracks``: its songs with title, duration_ms, their place and
    artists, None when they weren't asked for"""
    asked, tracks = tracks is not None, list(tracks or ())
    credits, various = _credits(artists)
    for track in tracks:
        credits += _credits(track.get("artist_credits") or track.get("artists") or ())[0]
    ours = album.ids.get(str(service or "").lower(), frozenset())
    if any(artist_id in ours for _name, artist_id in credits):
        return SAME
    if album.names:
        own = _named(album.names, credits, conn)
    else:
        own = False if any(name for name, _id in credits) else None
    if own:
        return SAME
    songs = _holds_the_songs(album, tracks, title_track=LENGTH if own is None else TITLE_TRACK_LENGTH)
    if songs:
        return SAME
    guest = _named(album.guests, credits, conn) if album.guests else own
    if songs is False:
        return OTHER if own is False and guest is False else NAMED
    would_tell = bool(album.songs) and not asked
    if own is False and not guest:
        # a compilation can be anybody's at the source
        return UNKNOWN if would_tell and not album.names else NAMED
    if would_tell:
        return UNKNOWN
    return SAME if guest or various and not album.names else UNKNOWN


def whose_song(song: HeldSong, service: str, artists: Iterable[Any] = (), code: Any = None,
               length: Any = 0, conn: Any = None) -> str:
    """``artists``: who the source credits it to. ``code``: its isrc.
    ``length`` in ms"""
    credits, _various = _credits(artists)
    ours = song.ids.get(str(service or "").lower(), frozenset())
    if any(artist_id in ours for _name, artist_id in credits):
        return SAME
    named = _named(song.names, credits, conn) if song.names else None
    if named:
        return SAME
    length = number(length)
    near = abs(length - song.length) <= LENGTH if length and song.length else None
    if code and code in song.codes and near is not False:
        return SAME
    if named is None:
        return SAME if near else UNKNOWN
    return OTHER


__all__ = ["HeldAlbum", "HeldSong", "LENGTH", "NAMED", "OTHER", "SAME", "Song", "UNKNOWN",
           "held_album", "held_song", "number", "real_names", "whose_album", "whose_song"]
