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
  that is the release whatever its artist is called there. one or two songs are
  enough when every one of them is at its place, as long to the second, and
  only its script keeps the title from being read (#3209).

A song is the library's when it names its artist, or has the isrc of the file
and its length. The row's own isrc says nothing about a song on disk: it may
have come with another match.

And it has to be the recording on disk (``its_recording``): the artist's own
remix, live take or instrumental has all the right names, and one re-tag wrote
the titles and lengths of those over hundreds of songs. A source's song
that names a version neither the file nor its album does is another recording,
and so is one of another length once a second source has the file's.

It is somebody else's (``OTHER``) when it says who it is by and all of it says
no. In between is ``NAMED``, for albums: it names somebody else and the songs
can't be compared, or only a guest of the album's songs is on it. That keeps a
new match off and never takes an old one away. ``UNKNOWN``: nothing to go by
yet, or its songs would tell and weren't asked for.

The rules are in docs/library-v2-data-flow.md, "Is this really it?".
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, Optional, Tuple

from core.matching.recording_length import SAME_RECORDING_MS, same_length
from utils.logging_config import get_logger

logger = get_logger("library2.whose")

SAME, OTHER, NAMED, UNKNOWN = "same", "other", "named", "unknown"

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
    #: what its file says it is called. empty while there is no file: then
    #: nothing is known that a source could contradict
    title: str = ""
    #: the words of its album's title and kind. "(Live)" on a live album is
    #: the album's word, not another recording
    album_words: FrozenSet[str] = frozenset()
    #: a source has this song at this length. without one the file itself may
    #: be the odd one out: three services with 2:48 for a file of 2:58 are not
    #: three wrong matches
    vouched: bool = False


def json_object(raw: Any) -> Dict[str, Any]:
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
    ids: Dict[str, set] = {str(service): {str(value)} for service, value in json_object(external_ids).items() if value}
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
        tags = json_object(raw)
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
        "SELECT t.track_artist, t.isrc, t.duration, t.enrichment, t.title, al.title, al.album_type,"
        f"      al.secondary_types, {_ARTIST}"
        "  FROM lib2_tracks t"
        "  JOIN lib2_albums al ON al.id=t.album_id"
        "  LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id WHERE t.id=?", (track_id,)).fetchone()
    if song is None:
        return None
    track_artist, code, length, claims, title, *album = tuple(song)[:8]
    artist = tuple(song)[8:]
    names, ids = _artist(conn, artist)
    files = [json_object(raw) for (raw,) in conn.execute(
        "SELECT tags_json FROM lib2_track_files WHERE track_id=? AND COALESCE(file_state,'active')='active'"
        " ORDER BY COALESCE(is_primary,0) DESC, id", (track_id,))]
    names += [track_artist, *(tags.get(key) for tags in files for key in ("artist", "albumartist"))]
    codes = {plausible_isrc(value) for value in ([tags.get("isrc") for tags in files] if files else [code])}
    held = HeldSong(real_names(names), ids, frozenset(codes - {None}),
                    next((number(tags.get("duration_ms")) for tags in files if tags.get("duration_ms")), 0)
                    or number(length),
                    next((str(tags["title"]) for tags in files if tags.get("title")), str(title or ""))
                    if files else "", _album_words(*album))
    return held._replace(vouched=any(vouches(held, claim) for claim in json_object(claims).values()))


def vouches(song: HeldSong, claim: Any) -> bool:
    """does what a source said about its match (``enrichment``) confirm the
    file's length? only a match that is the recording on disk does. the plain
    song says nothing about the length of its remix, nor the other way round"""
    return isinstance(claim, dict) and its_recording(
        song, claim.get("title"), None, claim.get("duration_ms")) is True


def _album_words(title: Any, *kinds: Any) -> FrozenSet[str]:
    from core.matching.album_context_title import album_context_markers
    words = {word.removesuffix("s") for text in (title, *kinds) for word in re.findall(r"\w+", str(text or "").casefold())}
    return frozenset(words | ({"live"} if album_context_markers(str(title or "")) else set()))


def _names_a_version(song: HeldSong, title: str) -> bool:
    """does ``title`` say it is a version that neither the file nor its album
    speaks of? "(Instrumental)" of a song the file calls by its plain name"""
    from core.text.title_match import recording_version_markers
    known = song.album_words | {word.removesuffix("s") for word in re.findall(r"\w+", song.title.casefold())}
    return any(marker.removesuffix("s") not in known
               for marker in recording_version_markers(title) - recording_version_markers(song.title))


def its_recording(song: HeldSong, title: Any, code: Any = None, length: Any = 0) -> Optional[bool]:
    """is a source's song the recording that is on disk? None when that can't
    be told, which is not a no: nothing on disk, nothing to compare, the file's
    own isrc with another length, or a length that nobody else confirms.

    a plain title for a file that names its version tells nothing either:
    MusicBrainz leaves the "(Live)" off the songs of a live album"""
    if not song.title:
        return None
    title = str(title or "")
    near = same_length(length, song.length)
    another = _names_a_version(song, title)
    if code and code in song.codes and not (another and near is False):
        return True if near is not False else None
    if another or near is False:
        return False if another or song.vouched else None
    from core.text.title_match import another_version
    return True if near and not another_version(song.title, title or song.title) else None


def cached(conn: Any, question: str, about: tuple) -> List[Any]:
    """rows of the caches of what the sources answered. a catalogue on its own
    has none"""
    try:
        return conn.execute(question, about).fetchall()
    except sqlite3.OperationalError as exc:
        logger.debug("no answers cached: %s", exc)
        return []


def cached_answer(conn: Any, service: str, its_id: str) -> Dict[str, Any]:
    """what the cache of a source's answers holds for a song's id"""
    if service == "musicbrainz":
        rows = cached(conn, "SELECT metadata_json FROM musicbrainz_cache WHERE entity_type='recording'"
                            " AND musicbrainz_id=? AND metadata_json IS NOT NULL LIMIT 1", (its_id,))
        found = json_object(rows[0][0]) if rows else {}
        artists = [part.get("artist") for part in found.get("artist-credit") or () if isinstance(part, dict)]
        return {"title": found.get("title"), "duration_ms": found.get("length"),
                "artists": [{"id": one.get("id"), "name": one.get("name")} for one in artists if one]}
    return next(({"title": title, "duration_ms": length, "isrc": isrc, "artists": [{"id": artist_id, "name": name}]}
                 for title, length, isrc, artist_id, name in cached(
                     conn, "SELECT name, duration_ms, isrc, artist_id, artist_name FROM metadata_cache_entities"
                           " WHERE source=? AND entity_type='track' AND entity_id=? LIMIT 1", (service, its_id))), {})


def answers(conn: Any, track_id: int) -> Dict[str, Any]:
    """what each source says its match for a song is: its answer on the song
    (``enrichment``), else the one in the cache. a match found by name leaves
    nothing but its id on the song, and would never be looked at"""
    from core.library2.worker_support import stored_provider_ids
    claims, ids = map(json_object, conn.execute(
        "SELECT enrichment, external_ids FROM lib2_tracks WHERE id=?", (track_id,)).fetchone())
    stored = stored_provider_ids(conn, "track", track_id)
    for service in {*ids, "musicbrainz"}:
        its_id, claim = stored(service), claims.get(service)
        if its_id and not (isinstance(claim, dict) and (claim.get("title") or claim.get("duration_ms"))):
            claims[service] = {**cached_answer(conn, service, its_id), "provider_entity_id": its_id}
    return claims


def length_at_sources(conn: Any, track_id: int, length: Any) -> int:
    """how long the song is at the sources it is matched to: of what they say
    the one nearest to ``length``, 0 when none says. The matches were picked by
    the file's length, so this speaks against a file, never for it"""
    from core.library2.version_words import names_another_version
    from core.library2.worker_support import stored_provider_ids
    row = conn.execute("SELECT title FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
    if row is None:
        return 0
    stored = stored_provider_ids(conn, "track", track_id)
    lengths = [number(claim["duration_ms"]) for service, claim in answers(conn, track_id).items()
               if isinstance(claim, dict) and number(claim.get("duration_ms"))
               and str(claim.get("provider_entity_id") or "") == str(
                   stored(service) or "none")
               and not names_another_version(row[0], claim.get("title"))]
    return min(lengths, key=lambda one: abs(one - number(length)), default=0)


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


def _song_credits(track: Mapping[str, Any]) -> List[Tuple[str, str]]:
    """who a song of a tracklist is by: its artists, and the source's own line"""
    return (_credits(track.get("artist_credits") or track.get("artists") or ())[0]
            + _credits(track.get("credited_as") or ())[0])


def _holds_the_songs(album: HeldAlbum, tracks: List[Mapping[str, Any]], *, title_track: int,
                     conn: Any = None) -> Optional[bool]:
    """are at least half of the songs on disk on the release? None when that
    can't be compared. ``title_track``: how close a lone one has to be"""
    from core.library2.importer import dedup_title_key
    from core.library2.musicbrainz_identity import nothing_to_read
    by_title: Dict[str, List[int]] = {}
    by_place: Dict[Tuple[int, int], Tuple[int, str, Mapping[str, Any]]] = {}
    for track in tracks:
        length, title = number(track.get("duration_ms")), dedup_title_key(track.get("title") or track.get("name"))
        by_title.setdefault(title, []).append(length)
        by_place[(number(track.get("disc_number")) or 1, number(track.get("track_number")))] = (length, title, track)
    songs = album.songs
    if not by_title or not songs:
        return None
    apart = [min((abs(song.length - length) for length in by_title.get(song.title_key, ())
                  if song.length and length), default=None) for song in songs]
    fits = [(song, off) for song, off in zip(songs, apart, strict=True) if off is not None and off <= SAME_RECORDING_MS]
    if len(fits) * 2 >= len(songs) and (len(fits) > 1 or any(
            off <= title_track or not _title_track(song, album.title_key) for song, off in fits)):
        return True
    beside = {song: by_place[song.place] for song in songs if song.place[1] and song.place in by_place
              and same_length(song.length, by_place[song.place][0]) is not False}
    in_place = sum(1 for song in songs if song in beside and same_length(song.length, beside[song][0]))
    if in_place >= 3 and in_place * 2 >= len(songs):
        return True
    # 日本総大将 is "Ruler of Japan" in the us store. at its place, and no other length: that may be it
    foreign = {song for song, (_length, title, _track) in beside.items()
               if song.title_key not in by_title and nothing_to_read(song.title_key, title)}
    if len(tracks) > 1 and all(
            song in foreign and song.length and abs(song.length - beside[song][0]) <= TITLE_TRACK_LENGTH
            and _named((*album.names, *album.guests), _song_credits(beside[song][2]), conn) is not False
            for song in songs):
        return True
    unsure = sum(1 for song, off in zip(songs, apart, strict=True)
                 if off is None and (song.title_key in by_title or song in foreign))
    return None if unsure and (len(fits) + unsure) * 2 >= len(songs) else False


def _title_track(song: Song, title_key: str) -> bool:
    short, long_ = sorted((song.title_key, title_key), key=len)
    return long_.startswith(short)


def whose_album(album: HeldAlbum, service: str, artists: Iterable[Any] = (),
                tracks: Optional[Iterable[Mapping[str, Any]]] = None, conn: Any = None) -> str:
    """``artists``: who the source credits the release to, names or ``{"name",
    "id"}``. ``tracks``: its songs with title, duration_ms, their place,
    artists and ``credited_as``, None when they weren't asked for"""
    asked, tracks = tracks is not None, list(tracks or ())
    credits, various = _credits(artists)
    for track in tracks:
        credits += _song_credits(track)
    ours = album.ids.get(str(service or "").lower(), frozenset())
    if any(artist_id in ours for _name, artist_id in credits):
        return SAME
    if album.names:
        own = _named(album.names, credits, conn)
    else:
        own = False if any(name for name, _id in credits) else None
    if own:
        return SAME
    songs = _holds_the_songs(album, tracks, conn=conn,
                             title_track=SAME_RECORDING_MS if own is None else TITLE_TRACK_LENGTH)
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
               length: Any = 0, conn: Any = None, title: Any = None) -> str:
    """``artists``: who the source credits it to. ``code``: its isrc.
    ``length`` in ms. ``title``: what the source calls it"""
    if its_recording(song, title, code, length) is False:
        return OTHER
    credits, _various = _credits(artists)
    ours = song.ids.get(str(service or "").lower(), frozenset())
    if any(artist_id in ours for _name, artist_id in credits):
        return SAME
    named = _named(song.names, credits, conn) if song.names else None
    if named:
        return SAME
    near = same_length(length, song.length)
    if code and code in song.codes and near is not False:
        return SAME
    if named is None:
        return SAME if near else UNKNOWN
    return OTHER


__all__ = ["HeldAlbum", "HeldSong", "NAMED", "OTHER", "SAME", "Song", "UNKNOWN",
           "held_album", "held_song", "its_recording", "json_object", "number", "real_names",
           "vouches", "whose_album", "whose_song"]
