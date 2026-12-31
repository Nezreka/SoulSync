"""the guide's seasonal channels: every Christmas film you own, every
Christmas episode of every show, Hallmark Christmas and so on, for the
holidays people put on TV for. a holiday's channels are on the guide around
its day and gone after it (an admin can keep them all year, or turn them
off). every one that airs films has a version for kids beside it: the same
films without the ones rated above PG.

what belongs to a holiday is read from what the library knows: a film's or
episode's title and description, when an episode first aired, and a short
list of films that are holiday films without saying so (Die Hard). a title
says it with few words ("Santa's Little Helper"), a description needs the
holiday's own name, and a word with other meanings ("a holiday in Spain",
"Detective Valentine") only counts for an episode that aired around the day.

``build`` works from the guide's own frozen catalog of one view, so a
channel never names a film or show that view can't see.
"""

from __future__ import annotations

import datetime as _dt
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from core.content_filter import cap_age, title_allowed
from database.packed_rows import packed_rows

MODES = ("season", "always", "off")
MIN_POOL = 3            # what a channel needs to be on the guide (channels.MIN_POOL)
MIN_OWN = 6             # films and episodes each get their own channel from here
MAX_EPISODES = 2000
KIDS_CAP = cap_age("PG")  # what a version for kids lets through, as a kids profile's PG does
VERSION = 2             # the day keeps its channels: a change in what they are is a new number

Day = _dt.date


# ── the days ─────────────────────────────────────────────────────────────

def easter(year: int) -> Day:
    """western Easter Sunday (the anonymous Gregorian computus)"""
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return Day(year, month, day + 1)


def thanksgiving(year: int) -> Day:
    """the fourth Thursday of November"""
    first = Day(year, 11, 1)
    return Day(year, 11, 1 + (3 - first.weekday()) % 7 + 21)


def _hebrew_new_year(year: int) -> int:
    """1 Tishri of a Hebrew year as a date ordinal"""
    def elapsed(y: int) -> int:
        months = (235 * y - 234) // 19
        day = months * 29 + (12084 + 13753 * months) // 25920
        return day + 1 if (3 * (day + 1)) % 7 < 3 else day
    last, this, following = elapsed(year - 1), elapsed(year), elapsed(year + 1)
    late = 2 if following - this == 356 else 1 if this - last == 382 else 0
    return -1373427 + this + late


def hanukkah(year: int) -> Day:
    """the first evening of Hanukkah in a year (24 Kislev)"""
    hebrew = year + 3761
    start = _hebrew_new_year(hebrew)
    long_cheshvan = (_hebrew_new_year(hebrew + 1) - start) % 10 == 5
    return Day.fromordinal(start + 30 + (30 if long_cheshvan else 29) + 23)


# ── the holidays ─────────────────────────────────────────────────────────

def _words(*parts: str) -> re.Pattern:
    return re.compile(r"(?<![\w'])(?:" + "|".join(parts) + r")(?!\w)", re.I)


@dataclass(frozen=True)
class Holiday:
    key: str
    name: str
    #: its day in a year, and the days its channels are on before and after it
    day: Callable[[int], Day]
    before: int
    after: int
    #: words that say it in a title, and in a description
    title: re.Pattern
    story: re.Pattern
    #: words with other meanings: only for an episode that aired around the day
    aired: Optional[re.Pattern] = None
    #: taken out before anything is matched ("Easter Island")
    never: Optional[re.Pattern] = None
    #: parts of words the database is asked for first
    probes: Tuple[str, ...] = ()
    #: films of the day that don't say so
    films: FrozenSet[Tuple[str, int]] = field(default_factory=frozenset)
    #: a genre that belongs to the day whatever the film says
    genre: Optional[str] = None

    def window(self, year: int) -> Tuple[Day, Day]:
        at = self.day(year)
        return at - _dt.timedelta(days=self.before), at + _dt.timedelta(days=self.after)

    def near(self, day: Day) -> Optional[Day]:
        """the holiday's day whose channels are on this day, or None"""
        for year in (day.year - 1, day.year, day.year + 1):
            start, end = self.window(year)
            if start <= day <= end:
                return self.day(year)
        return None


def _films(*rows: Tuple[str, int]) -> FrozenSet[Tuple[str, int]]:
    return frozenset((_plain(t), y) for t, y in rows)


def _plain(title: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(title or "").lower().replace("&", "and"))


HOLIDAYS: Tuple[Holiday, ...] = (
    Holiday(
        "valentines", "Valentine's Day", lambda y: Day(y, 2, 14), 13, 1,
        title=_words(r"valentine'?s'? day", r"valentines", r"galentine'?s?(?: day)?", r"bloody valentine",
                     r"funny valentine", r"be my valentine"),
        story=_words(r"valentine'?s'? day", r"galentine'?s?"),
        aired=_words(r"(?:a|an|be|her|his|my|your|their|of|secret|happy)(?: [\w-]+)? valentines?",
                     r"valentine (?:day|cards?|dance|gifts?|party|special|dates?|dinner)", r"cupid(?:'s)?"),
        probes=("valentine", "cupid", "galentine"), genre="romance"),
    Holiday(
        "stpatricks", "St. Patrick's Day", lambda y: Day(y, 3, 17), 7, 1,
        title=_words(r"(?:st\.?|saint) patrick'?s day", r"(?:st\.?|saint) padd?y'?s(?: day)?", r"leprechauns?"),
        story=_words(r"(?:st\.?|saint) patrick'?s day", r"(?:st\.?|saint) padd?y'?s day"),
        probes=("patrick", "paddy", "leprechaun"),
        films=_films(("The Luck of the Irish", 2001), ("Darby O'Gill and the Little People", 1959),
                     ("The Quiet Man", 1952), ("The Boondock Saints", 1999), ("The Commitments", 1991),
                     ("Waking Ned", 1998), ("Waking Ned Devine", 1998), ("The Secret of Roan Inish", 1995),
                     ("Song of the Sea", 2014), ("The Secret of Kells", 2009), ("Wolfwalkers", 2020),
                     ("Once", 2007), ("Sing Street", 2016), ("The Banshees of Inisherin", 2022))),
    Holiday(
        "easter", "Easter", easter, 14, 1,
        title=_words(r"easter", r"peter cottontail"),
        story=_words(r"easter (?:sunday|monday|weekend|bunny|egg hunts?|dinner|brunch|lunch|parade|party|play|"
                     r"service|holidays?|break|special|basket|celebrations?)",
                     r"(?:at|on|for|this|celebrates?|celebrating) easter"),
        aired=_words(r"easter"), never=_words(r"easter islands?", r"easter eggs?(?! hunt)"),
        probes=("easter", "cottontail"),
        films=_films(("Hop", 2011), ("Peter Rabbit", 2018), ("Rise of the Guardians", 2012), ("Easter Parade", 1948),
                     ("The Ten Commandments", 1956), ("The Prince of Egypt", 1998), ("Ben-Hur", 1959),
                     ("The Passion of the Christ", 2004), ("Here Comes Peter Cottontail", 1971))),
    Holiday(
        "july4", "Fourth of July", lambda y: Day(y, 7, 4), 6, 1,
        title=_words(r"(?:4th|fourth) of july", r"july (?:4th|fourth|the fourth)", r"independence day"),
        story=_words(r"(?:4th|fourth) of july", r"july (?:4th|fourth)", r"independence day (?:weekend|party|parade|"
                     r"celebrations?|holiday|fireworks)"),
        probes=("of july", "july 4", "july fourth", "july the", "independence day"),
        films=_films(("Independence Day", 1996), ("Independence Day: Resurgence", 2016), ("The Patriot", 2000),
                     ("The Sandlot", 1993), ("Jaws", 1975), ("Born on the Fourth of July", 1989),
                     ("National Treasure", 2004), ("1776", 1972), ("Yankee Doodle Dandy", 1942), ("Hamilton", 2020),
                     ("Captain America: The First Avenger", 2011), ("Live Free or Die Hard", 2007),
                     ("I Know What You Did Last Summer", 1997), ("Top Gun", 1986), ("Rocky IV", 1985),
                     ("Team America: World Police", 2004), ("Air Force One", 1997), ("Miracle", 2004))),
    Holiday(
        "halloween", "Halloween", lambda y: Day(y, 10, 31), 30, 1,
        title=_words(r"halloween\w*", r"trick'?[- ]?(?:or|r)'?[- ]treat\w*", r"all hallow'?s?'? eve", r"hocus pocus",
                     r"jack-?o'?-?lanterns?", r"treehouse of horrors?", r"great pumpkin", r"samhain"),
        story=_words(r"halloween\w*", r"trick[- ]or[- ]treat\w*", r"all hallow'?s?'? eve", r"samhain"),
        aired=_words(r"spook(?:y|ier|iest|tacular\w*)", r"costume (?:party|contest|ball)", r"haunted houses?", r"jack-?o'?-?lanterns?",
                     r"pumpkins?"),
        probes=("hallow", "trick", "hocus", "lantern", "treehouse of", "pumpkin", "samhain", "spook", "costume",
                "haunted"),
        films=_films(("The Nightmare Before Christmas", 1993), ("Casper", 1995), ("Beetlejuice", 1988),
                     ("Beetlejuice Beetlejuice", 2024), ("The Addams Family", 1991), ("Addams Family Values", 1993),
                     ("Ernest Scared Stupid", 1991), ("Monster House", 2006), ("ParaNorman", 2012),
                     ("Practical Magic", 1998), ("Sleepy Hollow", 1999), ("Corpse Bride", 2005),
                     ("Frankenweenie", 2012), ("Goosebumps", 2015), ("The Witches", 1990), ("Twitches", 2005),
                     ("The Crow", 1994), ("Donnie Darko", 2001), ("Arsenic and Old Lace", 1944),
                     ("Hotel Transylvania", 2012), ("The Monster Squad", 1987), ("Young Frankenstein", 1974),
                     ("The Rocky Horror Picture Show", 1975), ("Coraline", 2009), ("Trick 'r Treat", 2007),
                     ("Spooky Buddies", 2011), ("The Haunted Mansion", 2003), ("Haunted Mansion", 2023))),
    Holiday(
        "thanksgiving", "Thanksgiving", thanksgiving, 13, 3,
        title=_words(r"thanksgiving", r"friendsgiving", r"turkey day"),
        story=_words(r"thanksgiving", r"friendsgiving"),
        aired=_words(r"turkey (?:trot|dinner|drive|bowl|hunt)", r"(?:a|the|holiday|real|perfect|frozen|roast) turkeys?"),
        probes=("sgiving", "turkey"),
        films=_films(("Planes, Trains & Automobiles", 1987), ("Planes, Trains and Automobiles", 1987),
                     ("Addams Family Values", 1993), ("Dutch", 1991), ("Free Birds", 2013),
                     ("Home for the Holidays", 1995), ("Pieces of April", 2003), ("Hannah and Her Sisters", 1986),
                     ("The Ice Storm", 1997), ("Krisha", 2015), ("Tower Heist", 2011), ("You've Got Mail", 1998))),
    Holiday(
        "hanukkah", "Hanukkah", hanukkah, 5, 8,
        title=_words(r"c?hann?ukk?ah?", r"dreidels?", r"menorahs?"),
        story=_words(r"c?hann?ukk?ah?"),
        probes=("nukah", "nukkah", "nuka", "nnuka", "dreidel", "menorah"),
        films=_films(("Eight Crazy Nights", 2002), ("An American Tail", 1986), ("Full-Court Miracle", 2003),
                     ("The Hebrew Hammer", 2003))),
    Holiday(
        "christmas", "Christmas", lambda y: Day(y, 12, 25), 40, 12,
        title=_words(r"christmas\w*", r"x-?mas", r"santa(?:s|'s)?", r"yule(?:tide)?", r"mistletoe",
                     r"nutcrackers?", r"grinch\w*", r"scrooge\w*", r"jingle (?:bells?|all)", r"kris kringle",
                     r"rudolph the", r"frosty the", r"sleigh(?: \w+)?", r"silent night", r"home for the holidays",
                     r"(?:the )?holiday special", r"happy holidays", r"holiday (?:spirit|cheer|party|season)",
                     r"saint nick", r"father frost", r"navidad", r"weihnacht\w*"),
        story=_words(r"christmas\w*", r"x-?mas", r"santa claus(?:es)?", r"santa's", r"yuletide",
                     r"the holidays", r"holiday (?:season|spirit|cheer|magic|party|tradition|traditions|special|"
                     r"decorations?|shopping)", r"navidad", r"weihnacht\w*"),
        # not a holiday in Spain: "on holiday", "their holiday", "a holiday with"
        aired=_words(r"(?<!on )(?<!their )(?<!his )(?<!her )(?<!summer )(?<!billie )holidays?"
                     r"(?! (?:in|to|with|at|from|home|resort|inn|abroad)\b)",
                     r"santas?", r"north pole", r"mistletoe", r"gift exchange", r"gingerbread", r"reindeers?",
                     r"carol(?:ing|ers)"),
        never=_words(r"santa (?:barbara|fe|clarita|cruz|monica|ana|maria|rosa|anita|catalina|muerte|marta|sangre|"
                     r"clara|lucia|teresa|cecilia|paula|ynez|elena)"),
        probes=("christmas", "xmas", "x-mas", "santa", "yule", "mistletoe", "nutcracker", "grinch", "scrooge",
                "jingle", "kringle", "rudolph", "frosty", "sleigh", "silent night", "holiday", "saint nick",
                "north pole", "gift exchange", "gingerbread", "reindeer", "caroling", "carolers", "navidad",
                "weihnacht", "father frost"),
        films=_films(("Die Hard", 1988), ("Die Hard 2", 1990), ("Lethal Weapon", 1987), ("Edward Scissorhands", 1990),
                     ("Batman Returns", 1992), ("Trading Places", 1983), ("Klaus", 2019), ("Holidate", 2020),
                     ("Rise of the Guardians", 2012), ("Iron Man 3", 2013), ("Kiss Kiss Bang Bang", 2005),
                     ("Carol", 2015), ("Little Women", 1994), ("Little Women", 2019), ("Rent", 2005),
                     ("The Ref", 1994), ("Meet Me in St. Louis", 1944), ("The Shop Around the Corner", 1940),
                     ("While You Were Sleeping", 1995), ("The Long Kiss Goodnight", 1996), ("Better Watch Out", 2017),
                     ("The Best Man Holiday", 2013), ("Jack Frost", 1998), ("Mixed Nuts", 1994),
                     ("Just Friends", 2005), ("Reindeer Games", 2000), ("Babes in Toyland", 1961),
                     ("The Bishop's Wife", 1947), ("The Preacher's Wife", 1996), ("Holiday Inn", 1942),
                     ("The Apartment", 1960), ("Unaccompanied Minors", 2006), ("Deck the Halls", 2006),
                     ("The Lion in Winter", 1968), ("Last Holiday", 2006), ("Rare Exports", 2010),
                     ("Anna and the Apocalypse", 2018), ("In Bruges", 2008), ("The Snowman", 1982),
                     ("Prancer", 1989), ("The Holdovers", 2023), ("Elf", 2003), ("Gremlins", 1984),
                     ("Bad Santa 2", 2016), ("Happiest Season", 2020), ("Tangerine", 2015),
                     ("Harry Potter and the Sorcerer's Stone", 2001),
                     ("Harry Potter and the Philosopher's Stone", 2001))),
    Holiday(
        "newyear", "New Year's", lambda y: Day(y, 12, 31), 4, 2,
        title=_words(r"new year'?s'?(?: eve| day)?(?!\w)", r"happy (?:\S+ )?new year", r"auld lang syne",
                     r"rockin'? eve", r"hogmanay"),
        story=_words(r"new year'?s'? (?:eve|day|party|bash|celebrations?|resolutions?)",
                     r"(?:ring|rings|ringing|bring|see|sees) in the new year", r"auld lang syne", r"hogmanay"),
        aired=_words(r"new year"), never=_words(r"(?:lunar|chinese|jewish) new year(?:'s)?"),
        probes=("new year", "lang syne", "hogmanay", "rockin"),
        films=_films(("When Harry Met Sally...", 1989), ("New Year's Eve", 2011), ("The Poseidon Adventure", 1972),
                     ("Poseidon", 2006), ("Ghostbusters II", 1989), ("Strange Days", 1995), ("Snowpiercer", 2013),
                     ("Four Rooms", 1995), ("The Hudsucker Proxy", 1994), ("200 Cigarettes", 1999),
                     ("Trading Places", 1983), ("The Apartment", 1960), ("Bridget Jones's Diary", 2001),
                     ("About Time", 2013), ("Sleepless in Seattle", 1993), ("Holiday Inn", 1942),
                     ("About Fate", 2022), ("Highball", 1997), ("Entrapment", 1999))),
)
BY_KEY = {h.key: h for h in HOLIDAYS}


def on_now(day: Day, mode: str) -> List[Holiday]:
    """the holidays whose channels are on, the nearest one still to come first"""
    if mode == "off":
        return []
    if mode == "always":
        def next_day(h: Holiday) -> Day:
            return min(d for d in (h.day(day.year), h.day(day.year + 1)) if d >= day)
        return sorted(HOLIDAYS, key=next_day)
    found = [(h, h.near(day)) for h in HOLIDAYS]
    here = [(h, at) for h, at in found if at is not None]
    return [h for h, at in sorted(here, key=lambda x: (x[1] < day, abs((x[1] - day).days)))]


def upcoming(day: Day) -> Optional[Dict[str, Any]]:
    """the next holiday whose channels aren't on yet: {name, from}"""
    ahead = []
    for h in HOLIDAYS:
        if h.near(day) is not None:
            continue
        starts = [h.window(y)[0] for y in (day.year, day.year + 1)]
        ahead.append((min(s for s in starts if s > day), h))
    if not ahead:
        return None
    start, h = min(ahead, key=lambda x: x[0])
    return {"key": h.key, "name": h.name, "from": start.isoformat()}


# ── what belongs to a holiday ────────────────────────────────────────────

# a cast credit ("rapper (Markees Christmas)") and a short quote ("her co-star
# from "Halloween,"") name a person or a film, not the day
_CREDIT = re.compile(r"\([A-Z][\w.'-]*(?: [A-Z][\w.'-]*)+\)")
_QUOTED = re.compile(r"[\"“][^\"”]{1,40}[\"”]")


def _clean(h: Holiday, text: Any, story: bool = False) -> str:
    t = str(text or "").replace("’", "'").replace("‘", "'")
    if story:
        t = _QUOTED.sub(" ", _CREDIT.sub(" ", t))
    return h.never.sub(" ", t) if h.never else t


def film_belongs(h: Holiday, title: Any, year: Any, story: Any) -> bool:
    plain = _plain(title)
    if isinstance(year, (int, float)) and any((plain, int(year) + d) in h.films for d in (0, 1, -1)):
        return True
    return bool(h.title.search(_clean(h, title)) or h.story.search(_clean(h, story, True)))


def _aired_near(h: Holiday, air_date: Any) -> bool:
    try:
        day = Day.fromisoformat(str(air_date)[:10])
    except ValueError:
        return False
    # a word with other meanings has to have aired close to the day itself
    for year in (day.year - 1, day.year, day.year + 1):
        at = h.day(year)
        if at - _dt.timedelta(days=24) <= day <= at + _dt.timedelta(days=min(h.after, 7)):
            return True
    return False


def episode_belongs(h: Holiday, title: Any, story: Any, air_date: Any) -> bool:
    name, about = _clean(h, title), _clean(h, story, True)
    if h.title.search(name) or h.story.search(about):
        return True
    return bool(h.aired and (h.aired.search(name) or h.aired.search(about)) and _aired_near(h, air_date))


# ── the channels ─────────────────────────────────────────────────────────

def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _likes(columns: Sequence[str], probes: Sequence[str]) -> Tuple[str, List[str]]:
    sql = " OR ".join(f"{c} LIKE ?" for c in columns for _ in probes)
    return sql, [f"%{p}%" for _ in columns for p in probes]


def _catalog_titles(catalog: Dict[str, Any], kind: str, rows_key: str) -> Dict[int, Dict[str, Any]]:
    fields = (catalog.get("fields") or {}).get(kind) or []
    names = {str(k): str(v) for k, v in (catalog.get("genres") or {}).items()}
    out = {}
    for row in catalog.get(rows_key) or []:
        got = dict(zip(fields, row, strict=False))
        got["genres"] = {names.get(str(i), "").lower() for i in got.get("genre_ids") or []}
        out[int(got["id"])] = got
    return out


def _kid_safe(title: Dict[str, Any]) -> bool:
    """rated PG or lower, any country's rating. an unrated film isn't: nobody
    has said it's fine"""
    return title_allowed(title.get("content_rating"), KIDS_CAP)


def _hallmark(film: Dict[str, Any]) -> bool:
    studio = str(film.get("studio") or "").lower()
    return "hallmark" in studio or "crown media" in studio


def _channels_of(h: Holiday, films: List[Dict[str, Any]], episodes: List[list],
                 shows: Dict[int, Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    kids: List[Dict[str, Any]] = []

    def for_kids(movies: List[Dict[str, Any]], eps: List[list]) -> tuple:
        return [f for f in movies if _kid_safe(f)], [e for e in eps if _kid_safe(shows[e[6]])]

    # a view with nothing above PG in it (a kids profile) already has the
    # versions for kids: they would all be on the guide twice
    all_safe = for_kids(films, episodes) == (films, episodes)

    def put(part: str, name: str, movies: List[Dict[str, Any]], eps: List[list], need: int = MIN_POOL,
            to: Optional[List[Dict[str, Any]]] = None) -> None:
        if len(movies) + len(eps) < need:
            return
        if movies and to is None and part != "all" and not all_safe:
            put(f"{part}-kids", f"{name} for kids", *for_kids(movies, eps), need, kids)
        blurb = " · ".join(b for b in (
            _count(len(movies), "film", "films") if movies else "",
            f"{_count(len(eps), 'episode', 'episodes')} from {_count(len({e[6] for e in eps}), 'show', 'shows')}"
            if eps else "") if b)
        (out if to is None else to).append({
            "id": f"season-{h.key}-{part}", "name": name, "holiday": h.key,
            "blurb": blurb if to is None else f"{blurb} · PG and under",
            "movies": [m["id"] for m in movies], "episodes": eps})

    if len(films) >= MIN_OWN and len(episodes) >= MIN_OWN:
        put("movies", f"{h.name} movies", films, [])
        put("tv", f"{h.name} episodes", [], episodes)
    else:
        put("all", h.name, films, episodes)

    def of(genre: str) -> List[Dict[str, Any]]:
        return [f for f in films if genre in f["genres"]]

    if h.key == "christmas":
        put("hallmark", "Hallmark Christmas", [f for f in films if _hallmark(f)], [])
        put("romance", "Christmas romance", of("romance"), [], MIN_OWN)
        put("cartoons", "Christmas cartoons", of("animation"),
            [e for e in episodes if "animation" in shows[e[6]]["genres"]], MIN_OWN)
        put("classics", "Christmas classics", [f for f in films if (f.get("year") or 9999) < 1990], [], MIN_OWN)
    # films and episodes together, then each channel's own version. last, so the
    # others keep their numbers; every id ends in -kids, which is what puts a
    # channel on the Kids tab (web, app and roku)
    put("kids", f"{h.name} for kids", *for_kids(films, episodes), MIN_OWN, out)
    return out + kids


def build(conn: Any, catalog: Dict[str, Any], day: Day, mode: str = "season") -> List[Dict[str, Any]]:
    """the seasonal channels of one view's catalog on a day: [{id, name,
    holiday, blurb, movies: [ids], episodes: [[id, season, episode, seconds,
    title, has_still, show_id]]}]"""
    holidays = on_now(day, mode)
    if not holidays:
        return []
    films = _catalog_titles(catalog, "movie", "movies")
    shows = _catalog_titles(catalog, "show", "shows")
    probes = sorted({p for h in holidays for p in h.probes})
    stories: Dict[int, tuple] = {}
    if films:
        where, params = _likes(("overview",), probes)
        # the library's own title: the one Settings shows can be in another language
        for ident, title, year, story in packed_rows(
                conn, f"SELECT id, title, year, CASE WHEN {where} THEN overview END "  # noqa: S608 - bound words
                      "FROM movies WHERE has_file = 1", params):
            stories[ident] = (title, year, story)
    rows: List[list] = []
    if shows:
        where, params = _likes(("e.title", "e.overview"), probes)
        rows = packed_rows(
            conn, "SELECT e.id, e.season_number, e.episode_number, "
                  "COALESCE(NULLIF(e.runtime_minutes, 0), s.runtime_minutes) * 60, e.title, "
                  "e.still_url IS NOT NULL AND e.still_url <> '', e.show_id, e.overview, e.air_date "
                  "FROM episodes e JOIN shows s ON s.id = e.show_id "
                  f"WHERE e.has_file = 1 AND ({where})", params)  # noqa: S608 - bound words
        rows = [r for r in rows if r[6] in shows]
        # airing order, so the day's shuffle starts from the same list everywhere
        rows.sort(key=lambda r: (r[6], r[1] == 0, r[1] or 0, r[2] or 0, r[0]))
    out: List[Dict[str, Any]] = []
    for h in holidays:
        mine = [f for i, f in films.items()
                if i in stories and (film_belongs(h, *stories[i])
                                     or (h.genre and h.genre in f["genres"] and (f.get("rating") or 0) >= 7))]
        eps = [r for r in rows if episode_belongs(h, r[4], r[7], r[8])]
        if len(eps) > MAX_EPISODES:
            step = len(eps) / MAX_EPISODES
            eps = [eps[int(i * step)] for i in range(MAX_EPISODES)]
        out += _channels_of(h, mine, [[r[0], r[1], r[2], r[3], r[4] or "", 1 if r[5] else 0, r[6]] for r in eps],
                            shows)
    return out
