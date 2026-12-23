"""more mixes read straight off what you play, next to on repeat and rewind
(core/personalized/for_you.py). every song is one you own.

- the moment: what you play at this time of this day, a tuesday morning or a
  saturday night, and as many again that go with it.
- eras: a style and a decade you've been in lately, with the songs of it you
  haven't got to.
- rediscover: old favourites you haven't played in a year.
- best of: an artist you're on right now, their biggest songs and your own.
- never played: songs you own by the artists you love and have never heard.

each draw holds for the day (the moment) or the week (the rest), so a mix is
the same one when you come back to it, and another one after that.
"""

from __future__ import annotations

import json
import math
import random
import re
import zlib
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from core.personalized.sound_mixes import Drawer, mix_track, seed_of, sonic_index, week_of
from utils.logging_config import get_logger

logger = get_logger("personalized.moments")

SIZE = 50
MIN_TRACKS = 12
LATELY_DAYS = 120            # the listening the moment and the eras are read from

PERIODS = ((5, "morning"), (12, "afternoon"), (17, "evening"), (22, "night"))
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
A_HABIT_DAYS, A_HABIT_ARTISTS, A_HABIT_SONGS = 3, 3, 8

ERAS = 3
ERA_FROM, ERA_EACH = 120, 15      # artists an era draws from, and songs of each
AN_ERA_ARTISTS, AN_ERA_SONGS = 3, 5

OLD_PLAYS, OLD_DAYS = 3, 365

BEST_OF, BEST_OF_FROM, BEST_OF_SIZE = 3, 10, 30
LOVED, LOVED_EACH = 40, 40     # artists whose unheard songs "never played" draws from

# what files say where a style should be
_NO_STYLE = frozenset({"other", "unknown", "various", "soundtrack", "compilation", "live", "misc", "music", "pop/rock"})

Song = Dict[str, Any]


class Slot(NamedTuple):
    """a time of the week, on the server's clock"""
    day: int                 # 0 monday. two at night still belongs to the day before
    period: str

    @property
    def weekend(self) -> bool:
        return self.day >= 5

    @property
    def text(self) -> str:
        return f"{DAYS[self.day]} {self.period}"


def slot_of(local: datetime) -> Slot:
    at = local - timedelta(hours=PERIODS[0][0])
    period = next((name for start, name in reversed(PERIODS) if local.hour >= start), "night")
    return Slot(at.weekday(), period)


def slot_now(now: Optional[datetime] = None) -> Slot:
    return slot_of(_local(now) if now else datetime.now())


def _local(utc: datetime) -> datetime:
    """a stored (utc, no zone) time on the server's clock"""
    return utc.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)


def _when(text: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(text)[:19].replace("T", " "))
    except ValueError:
        return None


class Shelf:
    """one profile's listening, read once for all of its mixes"""

    def __init__(self, database: Any, profile_id: int, now: Optional[datetime] = None):
        self.db = database
        self.now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        self.day = _local(self.now).date()
        self.week = week_of(self.day)
        self.drawer = Drawer(database, profile_id, self.now)
        self.profile_id = self.drawer.profile_id
        self._index: Any = False
        self._usable: Dict[int, bool] = {}
        self.lately: List[Tuple[int, datetime]] = []        # (song, when), by artists you haven't blocked
        self.last: Dict[int, str] = {}                      # song -> its last play
        self.this_year: Counter = Counter()                 # song -> plays
        self.names: Dict[Tuple[str, str], str] = {}         # (artist, title) as played -> its last play

    def rng(self, *what: Any) -> random.Random:
        return random.Random(seed_of(self.profile_id, *what))

    @property
    def index(self) -> Any:
        if self._index is False:
            self._index = sonic_index(self.db)
        return self._index

    def read(self, conn: Any) -> "Shelf":
        """every play once: each mix asking for its own took ten times as long"""
        from core.personalized.left_out import ids
        lately, a_year = self.ago(LATELY_DAYS), self.ago(OLD_DAYS)
        count: Counter = Counter()
        plays: List[Tuple[int, datetime]] = []
        # a play you left out of your taste was still heard: not "never", not forgotten
        out = ids(conn)
        for i, t, at, artist, title in conn.execute(
                "SELECT id, lib2_track_id, played_at, artist, title FROM listening_history WHERE profile_id = ?",
                (self.drawer.owner,)):
            at = str(at or "")
            if artist and title and at > self.names.get((artist, title), ""):
                self.names[(artist, title)] = at
            if t is None:
                continue
            t = int(t)
            count[t] += i not in out
            if at > self.last.get(t, ""):
                self.last[t] = at
            if i in out:
                continue
            if at >= a_year:
                self.this_year[t] += 1
                if at >= lately and (when := _when(at)):
                    plays.append((t, when))
        self.drawer.heard_all = True
        self.drawer.heard = {t: (n, max(0.0, (self.now - when).total_seconds() / 86400)) for t, n in count.items()
                             if (when := _when(self.last.get(t)))}
        self.drawer.load(conn, [t for t, _at in plays])
        self.lately = [(t, at) for t, at in plays if self.usable(t)]
        return self

    def ago(self, days: int) -> str:
        return (self.now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")

    def plays(self, track_id: int) -> int:
        return self.drawer.heard.get(track_id, (0, 0.0))[0]

    def usable(self, track_id: int) -> bool:
        ok = self._usable.get(track_id)
        if ok is None:
            ok = self.drawer.usable(track_id)
            if track_id in self.drawer.rows:
                self._usable[track_id] = ok
        return ok

    def songs(self, conn: Any, ids: Iterable[int]) -> List[int]:
        """the ones a mix can have, with their details read"""
        from core.discovery.moods import is_song
        ids = list(ids)
        self.drawer.load(conn, ids)
        return [t for t in ids if self.usable(t) and is_song(self.drawer.rows[t]["title"])]

    def by_artists(self, conn: Any, artists: Iterable[int], decade: Optional[int] = None) -> List[Tuple[int, int]]:
        """(song, artist) of what these artists have here, all of it or a decade's"""
        from core.library2.sql_util import owned_sql
        when, args = "", [json.dumps([a for a in artists if a not in self.drawer.skip])]
        if decade is not None:
            when, args = f"AND {_OUT} BETWEEN ? AND ?", [*args, decade, decade + 9]
        return [(int(t), int(a)) for t, a in conn.execute(
            "SELECT t.id, al.primary_artist_id FROM lib2_albums al JOIN lib2_tracks t ON t.album_id = al.id "
            f"WHERE al.primary_artist_id IN (SELECT value FROM json_each(?)) {when} AND {owned_sql('track', 't')}",
            args)]

    def draw(self, weight: Dict[int, float], rng: random.Random, *, size: int = SIZE, per_artist: int = 3,
             per_album: int = 2) -> List[Song]:
        from core.radio.smart import draw
        rows = self.drawer.rows
        return draw([rows[t] for t in weight], weight, size, rng, artist_cap=per_artist, album_cap=per_album)

    def in_order(self, rows: List[Song]) -> List[Song]:
        from core.radio.smart import flow
        return flow(rows, self.index)

    def fresh(self, track_id: int) -> float:
        """less for what you heard today or this week, more for an old favourite"""
        from core.radio.smart import listening_factor
        return listening_factor(*self.drawer.heard.get(track_id, (0, 9999.0)))


def _some(songs: Iterable[Tuple[int, int]], each: int, rng: random.Random) -> List[int]:
    """at most ``each`` songs of an artist: enough to draw from, without
    reading the details of ten thousand"""
    by: Dict[int, List[int]] = defaultdict(list)
    for t, a in songs:
        by[a].append(t)
    return [t for ts in by.values() for t in (ts if len(ts) <= each else rng.sample(ts, each))]


def _card(key: str, name: str, subtitle: str, rows: Sequence[Song],
          *, i18n: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    if len(rows) < MIN_TRACKS:
        return None
    card = {"key": key, "name": name, "subtitle": subtitle, "tracks": [mix_track(r) for r in rows]}
    if i18n:
        card["i18n"] = i18n
    return card


def _artist_plays(shelf: Shelf) -> Counter:
    """{artist id: plays} lately, credited to the album's artist"""
    return Counter(shelf.drawer.rows[t]["artist_id"] for t, _at in shelf.lately)


# ── this time of the week ───────────────────────────────────────────────────

def _habit(plays: Sequence[Tuple[int, datetime]], rows: Dict[int, Song]) -> bool:
    """often enough to call it one: a few days, not one long evening"""
    return (len({(at - timedelta(hours=PERIODS[0][0])).date() for _t, at in plays}) >= A_HABIT_DAYS
            and len({rows[t]["artist_id"] for t, _at in plays}) >= A_HABIT_ARTISTS
            and len({t for t, _at in plays}) >= A_HABIT_SONGS)


def slot_weights(plays: Sequence[Tuple[int, datetime]], rows: Dict[int, Song], slot: Slot) -> Dict[int, float]:
    """how much each song belongs to this time of the week. the day itself
    counts most, then days like it. an artist you play at any hour says less
    about a tuesday morning than one you only play then"""
    here: Dict[int, float] = defaultdict(float)
    artist_here: Dict[Any, float] = defaultdict(float)
    artist_all: Counter = Counter()
    for t, at in plays:
        artist_all[rows[t]["artist_id"]] += 1
        then = slot_of(at)
        if then.period != slot.period:
            continue
        w = 1.0 if then.day == slot.day else 0.5 if then.weekend == slot.weekend else 0.2
        here[t] += w
        artist_here[rows[t]["artist_id"]] += w
    total_here, total = sum(here.values()), sum(artist_all.values())
    if not total_here:
        return {}
    out = {}
    for t, w in here.items():
        a = rows[t]["artist_id"]
        lift = (artist_here[a] / total_here) / (artist_all[a] / total)
        out[t] = math.sqrt(w * artist_here[a]) * min(4.0, max(0.3, lift))
    return out


def moment(shelf: Shelf, conn: Any) -> Optional[Dict[str, Any]]:
    """half of it what you play now, half what goes with it"""
    from core.radio.smart import pick
    slot = slot_now(shelf.now)
    rows = shelf.drawer.rows
    plays = [(t, _local(at)) for t, at in shelf.lately]
    then = [(t, at, slot_of(at)) for t, at in plays]
    if _habit([(t, at) for t, at, s in then if s == slot], rows):
        name = slot.text
        said = f"What you play on {slot.text}s"
        specific = True
    elif _habit([(t, at) for t, at, s in then if s.period == slot.period and s.weekend == slot.weekend], rows):
        name = f"{'Weekend' if slot.weekend else 'Weekday'} {slot.period}"
        said = f"What you play on {name.lower()}s"
        specific = False
    else:
        return None
    weight = slot_weights(plays, rows, slot)
    rng = shelf.rng("moment", shelf.day, slot.text)
    known = shelf.draw({t: w * shelf.fresh(t) for t, w in weight.items()}, rng, size=SIZE // 2)
    # what it's about: the songs that belong to it most, one per artist
    lead: List[int] = []
    for t in sorted(weight, key=lambda t: -weight[t]):
        if rows[t]["artist_id"] not in {rows[x]["artist_id"] for x in lead}:
            lead.append(t)
        if len(lead) == 5:
            break
    room = SIZE - len(known)
    new = pick(shelf.db, lead, limit=room * 2, exclude=list(weight), profile_id=shelf.profile_id,
               allow=shelf.drawer.allow, rng=rng, now=shelf.now)
    new = sorted(new, key=_second)[:room]        # the song itself before a live take of it
    names = list(dict.fromkeys(rows[t]["artist"] for t in lead))[:3]
    return _card("moment", name, f"{said}: {', '.join(names)} and more", shelf.in_order(known + new),
                 i18n={"kind": "moment", "day": slot.day, "period": slot.period, "weekend": slot.weekend,
                       "specific": specific, "names": names})


# ── a style and a decade ────────────────────────────────────────────────────

def _genres(raw: Any) -> List[str]:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        parsed = str(raw).split(",")
    if isinstance(parsed, str):
        parsed = [parsed]
    return [g for g in dict.fromkeys(str(x).strip().casefold() for x in parsed or [] if x) if g]


def _styled(genre: str) -> str:
    """"alternative metal" -> "Alternative Metal", "r&b" -> "R&B"."""
    return re.sub(r"(^|[\s\-/&])(\w)", lambda m: m.group(1) + m.group(2).upper(), genre)


# the year an album first came out. a compilation's isn't its songs', so it has none
_OUT = ("CASE WHEN al.album_type = 'compilation' THEN NULL ELSE "
        "COALESCE(NULLIF(CAST(substr(al.original_release_date, 1, 4) AS INTEGER), 0), al.year) END")


def _decades(conn: Any, songs: Iterable[int]) -> Dict[int, int]:
    return {int(t): int(y) // 10 * 10 for t, y in conn.execute(
        f"SELECT t.id, {_OUT} AS out FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
        "WHERE t.id IN (SELECT value FROM json_each(?)) AND out BETWEEN 1920 AND 2100", (json.dumps(list(songs)),))}


def _era_name(decade: int, genre: str) -> str:
    return f"{f'{decade % 100:02d}s' if decade < 2000 else f'{decade}s'} {_styled(genre)}"


@lru_cache(maxsize=4096)
def _is_style(genre: str) -> bool:
    from core.holiday_music import genres_say_holiday
    return genre not in _NO_STYLE and not genres_say_holiday([genre])


def _era_key(decade: int, genre: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", genre).strip("-")
    return f"era_{decade}_{slug or format(zlib.crc32(genre.encode()), 'x')}"


def _artist_genres(conn: Any) -> Dict[int, List[str]]:
    return {int(a): found for a, raw in conn.execute(
        "SELECT id, genres FROM lib2_artists WHERE genres IS NOT NULL AND genres NOT IN ('', '[]')")
        if (found := _genres(raw))}


def find_eras(shelf: Shelf, conn: Any, genres: Dict[int, List[str]]) -> List[Tuple[int, str]]:
    """the styles and decades you've been in, the ones that say most first:
    "90s shoegaze" over "2000s rock", which is half of any library"""
    rows = shelf.drawer.rows
    songs = {t for t, _at in shelf.lately}
    decade = _decades(conn, songs)
    heard: Dict[Tuple[int, str], Set[int]] = defaultdict(set)
    for t in songs:
        for g in genres.get(rows[t]["artist_id"], ())[:4] if t in decade else ():
            if _is_style(g):
                heard[(decade[t], g)].add(t)
    common = Counter(g for gs in genres.values() for g in gs)
    total = max(1, len(genres))

    def says(era: Tuple[int, str]) -> float:
        artists = {rows[t]["artist_id"] for t in heard[era]}
        return math.log1p(len(heard[era])) * math.sqrt(min(12, len(artists))) * math.log(1 + total / common[era[1]])

    found = [e for e, ts in heard.items() if len(ts) >= AN_ERA_SONGS
             and len({rows[t]["artist_id"] for t in ts}) >= AN_ERA_ARTISTS]
    out: List[Tuple[int, str]] = []
    for era in sorted(found, key=lambda e: (-says(e), e)):
        # "90s grunge" and "90s alternative rock" are the same songs twice
        if any(e[1] == era[1] or len(heard[e] & heard[era]) > 0.4 * min(len(heard[e]), len(heard[era])) for e in out):
            continue
        out.append(era)
    return out


def era(shelf: Shelf, conn: Any, decade: int, genre: str, genres: Dict[int, List[str]]) -> Optional[Dict[str, Any]]:
    rng = shelf.rng("era", shelf.week, decade, genre)
    plays = _artist_plays(shelf)

    def close(artist: int) -> float:
        return 0.4 + math.log1p(plays.get(artist, 0))
    # who has anything from then, before the songs of any of them
    who = [int(r[0]) for r in conn.execute(
        "SELECT DISTINCT al.primary_artist_id FROM lib2_albums al WHERE al.primary_artist_id IN "
        f"(SELECT value FROM json_each(?)) AND {_OUT} BETWEEN ? AND ? ORDER BY 1",
        (json.dumps([a for a, gs in genres.items() if genre in gs]), decade, decade + 9))]
    turn = {a: rng.random() ** (1.0 / close(a)) for a in who}
    pool = shelf.songs(conn, _some(shelf.by_artists(
        conn, sorted(turn, key=lambda a: -turn[a])[:ERA_FROM], decade), ERA_EACH, rng))
    rows = shelf.drawer.rows
    of = Counter(rows[t]["artist_id"] for t in pool)
    known = _known(rows[t] for t in pool)
    picked = shelf.draw({t: close(rows[t]["artist_id"]) * (0.3 + known[t]) * shelf.fresh(t)
                         * (0.2 if _second(rows[t]) else 1.0) / math.sqrt(of[rows[t]["artist_id"]]) for t in pool}, rng)
    if len({r["artist_id"] for r in picked}) < AN_ERA_ARTISTS:
        return None
    here = set(who)
    names = [n for n, _c in Counter(rows[t]["artist"] for t, _at in shelf.lately
                                    if rows[t]["artist_id"] in here).most_common(2)]
    return _card(_era_key(decade, genre), _era_name(decade, genre),
                 f"More of where {' and '.join(names)} came from" if names else "What you have of it",
                 shelf.in_order(picked),
                 i18n={"kind": "era", "decade": decade, "genre": _styled(genre), "names": names})


def eras(shelf: Shelf, conn: Any) -> List[Dict[str, Any]]:
    genres = _artist_genres(conn)
    out: List[Dict[str, Any]] = []
    for decade, genre in find_eras(shelf, conn, genres)[:ERAS * 3]:
        made = era(shelf, conn, decade, genre, genres)
        if made:
            out.append(made)
        if len(out) == ERAS:
            break
    return out


# ── the songs themselves ────────────────────────────────────────────────────

def _second(row: Song) -> bool:
    from core.personalized.recipes import is_second_choice
    return is_second_choice(row["title"] or "", row.get("album") or "", int(row.get("duration") or 0))


def _known(rows: Iterable[Song]) -> Dict[int, float]:
    """0..1: how well known a song is next to the artist's others"""
    def count(r: Song) -> float:
        try:
            return math.log1p(int(r.get("lastfm_playcount") or 0))
        except (TypeError, ValueError):
            return 0.0
    counts = {int(r["id"]): (r["artist_id"], count(r)) for r in rows}
    top: Dict[Any, float] = {}
    low: Dict[Any, float] = {}
    for a, n in counts.values():
        if n:
            top[a], low[a] = max(top.get(a, n), n), min(low.get(a, n), n)
    # half where nobody counted
    return {t: ((n - low[a]) / (top[a] - low[a]) if top[a] > low[a] else 1.0) if n else (0.0 if a in top else 0.5)
            for t, (a, n) in counts.items()}


def _heard_songs(shelf: Shelf, artists: Iterable[str], since: str = "") -> Set[str]:
    """every song of theirs you played, by name: a play of the copy on another
    album, or one from before the song was in the library, is still that song"""
    from core.personalized.daily_mixes import song_key
    who = {a.casefold() for a in artists}
    return {song_key(a, t) for (a, t), at in shelf.names.items() if at >= since and a.casefold() in who}


def rediscover(shelf: Shelf, conn: Any) -> Optional[Dict[str, Any]]:
    from core.personalized.daily_mixes import song_key
    then = shelf.ago(OLD_DAYS)
    old = shelf.songs(conn, [t for t, at in shelf.last.items() if at < then and shelf.plays(t) >= OLD_PLAYS])
    rows = shelf.drawer.rows
    since = _heard_songs(shelf, {rows[t]["artist"] for t in old}, then)
    weight = {t: math.log1p(shelf.plays(t)) * shelf.drawer.taste.artist_factor(rows[t]["artist"]) for t in old
              if song_key(rows[t]["artist"], rows[t]["title"]) not in since}
    return _card("rediscover", "Rediscover", "Old favourites you haven't played in over a year",
                 shelf.in_order(shelf.draw(weight, shelf.rng("rediscover", shelf.week))),
                 i18n={"kind": "rediscover"})


def best_of(shelf: Shelf, conn: Any, artist_id: int) -> Optional[Dict[str, Any]]:
    """their biggest songs, yours moved up. best first: it's a list, not a mix"""
    from core.personalized.daily_mixes import song_key
    ids = shelf.songs(conn, [t for t, _a in shelf.by_artists(conn, [artist_id])])
    rows = shelf.drawer.rows
    known = _known(rows[t] for t in ids)
    most = max(map(shelf.plays, ids), default=0)
    score = {t: known[t] + (0.8 * math.log1p(shelf.plays(t)) / math.log1p(most) if most else 0.0)
             - (1.0 if _second(rows[t]) else 0.0) for t in ids}
    picked: List[Song] = []
    songs: Set[str] = set()
    for t in sorted(ids, key=lambda t: (-score[t], t)):
        song = song_key(rows[t]["artist"], rows[t]["title"])
        if song not in songs:
            songs.add(song)
            picked.append(rows[t])
        if len(picked) == BEST_OF_SIZE:
            break
    if not picked:
        return None
    name = Counter(r["artist"] for r in picked).most_common(1)[0][0]
    return _card(f"best_{artist_id}", f"Best of {name}", "Their biggest songs, and the ones you play most",
                 picked, i18n={"kind": "bestOf", "artist": name})


def best_ofs(shelf: Shelf, conn: Any) -> List[Dict[str, Any]]:
    plays = _artist_plays(shelf)
    rng = shelf.rng("best of", shelf.week)
    # three of your ten, the ones you play most the likeliest
    turn = {a: rng.random() ** (1.0 / math.log1p(n)) for a, n in sorted(plays.most_common(BEST_OF_FROM))}
    out: List[Dict[str, Any]] = []
    for a in sorted(turn, key=lambda a: -turn[a]):
        made = best_of(shelf, conn, a)
        if made:
            out.append(made)
        if len(out) == BEST_OF:
            break
    return out


def never_played(shelf: Shelf, conn: Any) -> Optional[Dict[str, Any]]:
    from core.personalized.daily_mixes import song_key
    from core.personalized.sound_mixes import artists_of
    of = artists_of(conn, list(shelf.this_year))
    plays: Counter = Counter()
    for t, n in shelf.this_year.items():
        plays[of.get(t)] += n
    del plays[None]
    loved = dict(plays.most_common(LOVED))
    rng = shelf.rng("unplayed", shelf.week)
    pool = shelf.songs(conn, _some(((t, a) for t, a in shelf.by_artists(conn, loved) if not shelf.plays(t)),
                                   LOVED_EACH, rng))
    rows = shelf.drawer.rows
    played = _heard_songs(shelf, {rows[t]["artist"] for t in pool})
    pool = [t for t in pool if not _second(rows[t]) and song_key(rows[t]["artist"], rows[t]["title"]) not in played]
    known = _known(rows[t] for t in pool)
    each = Counter(rows[t]["artist_id"] for t in pool)
    weight = {t: math.log1p(loved[a]) * (0.2 + known[t]) * shelf.drawer.taste.artist_factor(rows[t]["artist"])
              / math.sqrt(each[a]) for t in pool if (a := rows[t]["artist_id"]) in loved}
    return _card("unplayed", "Never Played", "Songs you own by artists you love, and haven't heard once",
                 shelf.in_order(shelf.draw(weight, rng)), i18n={"kind": "neverPlayed"})


# ── the shelf ───────────────────────────────────────────────────────────────

_NAMED = {"moment": moment, "rediscover": rediscover, "unplayed": never_played}
_ERA = re.compile(r"^era_(\d{4})_(.+)$")
_BEST = re.compile(r"^best_(\d+)$")


def is_key(key: str) -> bool:
    return key in _NAMED or bool(_ERA.match(key) or _BEST.match(key))


def name_of(key: str) -> Optional[str]:
    """what to call one that isn't made right now"""
    if m := _ERA.match(key):
        return _era_name(int(m.group(1)), m.group(2).replace("-", " "))
    return "Best of an artist" if _BEST.match(key) else None


def one(database: Any, profile_id: int, key: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """one of them, on the shelf this week or not: a playlist kept from one
    goes on renewing after the shelf has moved on"""
    shelf = Shelf(database, profile_id, now)
    with database._get_connection() as conn:
        shelf.read(conn)
        if key in _NAMED:
            return _NAMED[key](shelf, conn)
        if m := _BEST.match(key):
            return best_of(shelf, conn, int(m.group(1)))
        if m := _ERA.match(key):
            genres = _artist_genres(conn)
            genre = next((g for gs in genres.values() for g in gs
                          if _era_key(int(m.group(1)), g) == key), None)
            return era(shelf, conn, int(m.group(1)), genre, genres) if genre else None
    return None


# (database, profile) -> the keys and names last put on its shelf
_shown: Dict[Tuple[str, int], Dict[str, str]] = {}


def shown(database: Any, profile_id: int) -> Dict[str, str]:
    """{key: name} of what was on the shelf when it was last made, for a list
    that can't wait for one to be"""
    return dict(_shown.get((_where(database), int(profile_id)), {}))


def _where(database: Any) -> str:
    return str(getattr(database, "database_path", id(database)))


def cards(database: Any, profile_id: int, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """all of them that have enough songs. one that fails leaves the others"""
    shelf = Shelf(database, profile_id, now)
    out: List[Dict[str, Any]] = []
    with database._get_connection() as conn:
        shelf.read(conn)
        for make in (moment, rediscover, eras, best_ofs, never_played):
            try:
                made = make(shelf, conn)
            except Exception:  # noqa: BLE001 - the rest of the shelf still counts
                logger.warning("the %s mix failed", make.__name__, exc_info=True)
                continue
            out += made if isinstance(made, list) else [made] if made else []
    _shown[(_where(database), int(profile_id))] = {c["key"]: c["name"] for c in out}
    return out
