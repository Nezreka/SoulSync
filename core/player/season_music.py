"""the guide's seasonal music: a channel of nothing but Christmas songs, one of
Halloween songs and so on, on the guide the same days as the holiday's films
(core/player/seasons.py, and its setting).

what a Christmas song is comes from core/holiday_music.py, the one place that
knows, hand flags included, with one thing stricter: the only tag that counts
is the album's main genre, never the artist's. one Christmas record is enough
for a service to call a pop singer "Holiday", and all of her songs would be on
a channel of nothing but Christmas music.

the other holidays go by what the song is called, the album's genre (Irish
music for St. Patrick's Day) and a short list of songs of the day that don't
say so (Monster Mash). an album's name only counts where it means the music on
it ("Halloween Party"): a mixtape called "Thanksgiving's Eve" has no
Thanksgiving songs. Easter and Thanksgiving have no channel: there is hardly
any music of theirs, only songs with the word in the title.

owned songs only, in the caller's library scope, like every music channel.
only what might belong is read in full: the names of 350k songs are looked
through in a few seconds, off the request.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from core import holiday_music as H
from core.player import seasons as S
from core.player.music_channels import owned_where, spread
from database.packed_rows import packed_rows

MIN_SONGS = 12          # one holiday album is a channel
MAX_SONGS = 600         # a day and a half of music, so a day isn't the same few hours twice
PER_ARTIST = 20
MIN_SECONDS = 60
_PAGE = 50_000
# holiday_music's "never" is about these: it knows Christmas and Hanukkah songs
_HOLIDAY_MUSIC = ("christmas", "hanukkah")


@dataclass(frozen=True)
class Songs:
    """what a holiday's music is, on top of the words its films go by"""
    #: more words in a song's or album's title
    words: Optional[re.Pattern] = None
    #: parts of those words, looked for first
    probes: Tuple[str, ...] = ()
    #: an album's title that says what is on it
    album: Optional[re.Pattern] = None
    #: the album's main genre
    genre: Optional[re.Pattern] = None
    #: (song, artist) of the day; no artist: whoever sings it
    songs: FrozenSet[Tuple[str, str]] = field(default_factory=frozenset)


def _base(title: Any) -> str:
    """a song's name without "(Live)", "[feat. X]" or " - Remastered 2009" """
    return re.split(r" [(\[]| - ", str(title or "").strip().lower(), maxsplit=1)[0]


def _who(artist: Any) -> str:
    return re.sub(r"^the(?=.)", "", S._plain(artist))


def _songs(*rows: Any) -> FrozenSet[Tuple[str, str]]:
    pairs = [(r, "") if isinstance(r, str) else r for r in rows]
    return frozenset((S._plain(_base(song)), _who(artist)) for song, artist in pairs)


#: the holidays with music of their own
MUSIC: Dict[str, Songs] = {
    "christmas": Songs(probes=H._LIKE_WORDS),
    "valentines": Songs(words=S._words(r"valentine'?s?"),
                        album=S._words(r"love (?:songs|ballads)", r"valentine'?s day"),
                        probes=("valentine", "love songs", "love ballads")),
    "hanukkah": Songs(album=S.BY_KEY["hanukkah"].title),
    "newyear": Songs(album=S._words(r"new year'?s'? eve \w+")),
    "stpatricks": Songs(genre=re.compile(r"\b(?:irish|celtic)\b", re.I),
                        songs=_songs("Danny Boy", "Whiskey in the Jar", "The Wild Rover", "Molly Malone",
                                     "The Irish Rover", "Galway Girl", "I'm Shipping Up to Boston")),
    "july4": Songs(
        words=S._words(r"america,? the beautiful", r"star[- ]spangled banner", r"god bless (?:america|the u\.?s\.?a\.?)",
                       r"yankee doodle\w*", r"stars and stripes forever", r"battle hymn of the republic",
                       r"this land is your land"),
        probes=("the beautiful", "spangled", "god bless", "yankee doodle", "stars and stripes", "battle hymn",
                "this land is"),
        songs=_songs("Born in the U.S.A.", "Party in the U.S.A.", "R.O.C.K. in the U.S.A.", "Surfin' U.S.A.",
                     "Back in the U.S.A.", "American Pie", ("Living in America", "James Brown"),
                     ("American Girl", "Tom Petty and the Heartbreakers"), ("American Girl", "Tom Petty"),
                     ("Firework", "Katy Perry"), ("Only in America", "Brooks & Dunn"),
                     ("America", "Neil Diamond"), ("America", "Simon & Garfunkel"),
                     ("Courtesy of the Red, White and Blue", "Toby Keith"), ("Pink Houses", "John Mellencamp"))),
    "halloween": Songs(album=S.BY_KEY["halloween"].title, songs=_songs(
        "Monster Mash", "This Is Halloween", "Spooky Scary Skeletons", "Somebody's Watching Me",
        "Werewolves of London", "The Purple People Eater", "Purple People Eater", "I Put a Spell on You",
        "Season of the Witch", "Dead Man's Party", "The Time Warp",
        ("Ghostbusters", "Ray Parker Jr."), ("Ghostbusters", "Ray Parker, Jr."), ("Thriller", "Michael Jackson"),
        ("Superstition", "Stevie Wonder"), ("Psycho Killer", "Talking Heads"), ("Witchy Woman", "Eagles"),
        ("Black Magic Woman", "Santana"), ("Bad Moon Rising", "Creedence Clearwater Revival"),
        ("Highway to Hell", "AC/DC"), ("(Don't Fear) The Reaper", "Blue Öyster Cult"),
        ("(Don't Fear) The Reaper", "Blue Oyster Cult"),
        ("Disturbia", "Rihanna"), ("Heads Will Roll", "Yeah Yeah Yeahs"))),
}


def on_now(day: _dt.date, mode: str, music_mode: str = H.DEFAULT_MODE) -> List[S.Holiday]:
    """the holidays with their music on the guide: the films' days and setting,
    and no Christmas music for someone who turned holiday music off"""
    return [h for h in S.on_now(day, mode)
            if h.key in MUSIC and (music_mode != "never" or h.key not in _HOLIDAY_MUSIC)]


def _named(h: S.Holiday, text: Any, artist: Any, *patterns: Optional[re.Pattern]) -> bool:
    """a title says it, and not by its artist's name"""
    name = S._clean(h, H._without_names(text, artist))
    return any(p.search(name) for p in patterns if p)


def _says_hanukkah(text: Any, artist: Any) -> bool:
    other = S.BY_KEY["hanukkah"]
    return _named(other, text, artist, other.title)


def album_belongs(h: S.Holiday, album: Any, artist: Any, genres: Any) -> bool:
    """what an album says goes for every song on it. ``genres``: its own, as
    the library keeps them (a json list)"""
    more, main = MUSIC[h.key], H._genre_list(genres)[:1]
    if h.key == "christmas":
        # holiday_music knows Hanukkah songs too: they have their own channel
        return H.album_says_holiday(album, main, artist=artist) and not _says_hanukkah(album, artist)
    return _named(h, album, artist, more.album) or bool(more.genre and any(more.genre.search(g) for g in main))


def belongs(h: S.Holiday, song: Dict[str, Any], flags: Optional[Dict[Tuple[str, str], bool]] = None) -> bool:
    """song: title, album, artist, genres (the album's)"""
    title, album, artist = song.get("title"), song.get("album"), song.get("artist")
    if h.key == "christmas":
        if _says_hanukkah(title, artist) or _says_hanukkah(album, artist):
            return False
        # a flag set by hand first, then the titles and main genres
        return H.resolve(title, album, artist, H._genre_list(song.get("genres"))[:1], flags)[0]
    more = MUSIC[h.key]
    if _named(h, title, artist, h.title, more.words):
        return True
    name = S._plain(_base(title))
    if (name, "") in more.songs or (name, _who(artist)) in more.songs:
        return True
    return album_belongs(h, album, artist, song.get("genres"))


def pick(rows: Sequence[list], most: int = MAX_SONGS) -> Tuple[int, List[list]]:
    """(how many songs there are, the ones the channel airs): one of each song
    an artist has on five albums, and no artist taking the channel over while
    there are others. stable: the same library airs the same songs everywhere"""
    seen, per, first, rest = set(), {}, [], []
    for row in sorted(rows, key=lambda r: spread(r[0])):
        who = _who(str(row[2]).split(", ")[0])      # "A, B": A's song with a guest
        song = (who, S._plain(_base(row[1])) or row[0])
        if song in seen:
            continue
        seen.add(song)
        per[who] = per.get(who, 0) + 1
        (first if per[who] <= PER_ARTIST else rest).append(row)
    return len(seen), (first + rest)[:most]


def _candidates(conn: Any, holidays: Sequence[S.Holiday], flags: Dict[Tuple[str, str], bool]) -> List[int]:
    """the ids of the songs that might belong to one of these holidays"""
    probes = {p for h in holidays for p in (*h.probes, *MUSIC[h.key].probes)}
    named = {name for h in holidays for name, _artist in MUSIC[h.key].songs}
    tags = [g for h in holidays if (g := MUSIC[h.key].genre)]
    flagged = {key.split("|")[0] for (_scope, key), on in flags.items() if on}

    def might(text: str) -> bool:
        low = text.lower()
        return any(p in low for p in probes)

    # what an album says goes for every song on it: read once per album
    albums = set()
    for ident, title, genres, artist in packed_rows(
            conn, "SELECT al.id, al.title, al.genres, ar.name FROM lib2_albums al "
                  "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id"):
        words = f"{title or ''} {genres or ''}"
        if ((might(words) or any(g.search(words) for g in tags))
                and any(album_belongs(h, title, artist, genres) for h in holidays)) \
                or (flagged and H.norm(artist) in flagged):
            albums.add(ident)
    found, last = [], 0
    while True:
        # a page at a time: one answer with every song's name would hold
        # everything else up while it is read
        page = packed_rows(conn, "SELECT id, title, album_id FROM lib2_tracks WHERE id > ? ORDER BY id LIMIT ?",
                           (last, _PAGE))
        for ident, title, album in page:
            if album in albums or (title and (might(title) or S._plain(_base(title)) in named)):
                found.append(ident)
        if len(page) < _PAGE:
            return found
        last = page[-1][0]


def read(conn: Any, holidays: Sequence[S.Holiday], *, hide_explicit: bool = False,
         flags: Optional[Dict[Tuple[str, str], bool]] = None) -> List[Dict[str, Any]]:
    """each holiday's channel, shaped like music_channels.read's with the kind
    ``season``. a holiday with only a few songs has none"""
    if not holidays:
        return []
    flags = H.load_overrides() if flags is None else flags
    owned, clean = owned_where(conn, hide_explicit)
    pools: Dict[str, List[list]] = {h.key: [] for h in holidays}
    wanted = _candidates(conn, holidays, flags)
    for start in range(0, len(wanted), 500):
        chunk = wanted[start:start + 500]
        for ident, title, album_id, ms, album, genres, artist, singer in packed_rows(conn, f"""
            SELECT t.id, t.title, t.album_id, t.duration, al.title, al.genres, COALESCE(ar.name, ''), t.track_artist
            FROM lib2_tracks t
            JOIN lib2_albums al ON al.id = t.album_id
            LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id
            WHERE t.id IN ({",".join("?" for _ in chunk)}) AND {owned}{clean}
        """, chunk):  # noqa: S608 - the fragments are the library's own sql builders
            seconds = int(ms / 1000) if ms else 0
            if seconds < MIN_SECONDS:
                continue
            song = {"title": title, "album": album, "artist": artist, "genres": genres}
            for h in holidays:
                if belongs(h, song, flags):
                    # a compilation's song goes by who sings it, not "Various Artists"
                    pools[h.key].append([ident, title or "", singer or artist, seconds, album_id])
    out = []
    for h in holidays:
        count, tracks = pick(pools[h.key])
        if count >= MIN_SONGS:
            out.append({"id": f"music-season-{h.key}", "name": f"{h.name} music", "kind": "season",
                        "holiday": h.key, "count": count, "tracks": tracks})
    return out
