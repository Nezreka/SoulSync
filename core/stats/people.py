"""who a play's artist line names, for counting (#3119).

listenbrainz and some servers send a song by several people as one line ("A, B,
C"), and counted by that line one artist was four entries in the top list. the
cut is the kernel's (``decide_credit``) with one more proof: a name you also
play on its own, or own, that a comma follows starts a list. "Tyler, The
Creator" stays one name, and so does whatever the keep-whole setting names.

a play counts once for everybody it names, so the artists' plays add up to more
than the total.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

from core.library2.artist_lookup import credit_knowledge
from core.library2.title_match import title_fold
from core.matching.artist_credit import decide_credit, name_key, sure_parts, tokens
from utils.logging_config import get_logger

logger = get_logger("stats.people")

# a line means the same for a while: the page asks for every range, and the
# library behind the answer changes slowly
_TTL = 600.0
_books: Dict[Any, Tuple[float, "_Book"]] = {}
_lock = threading.Lock()


class _Book:
    """what each line named, kept per database"""

    def __init__(self, conn):
        self.alone = {name_key(r[0]) for r in conn.execute(
            "SELECT DISTINCT artist FROM listening_history WHERE artist IS NOT NULL AND artist != ''")
            if len(tokens(r[0])[0]) < 2}
        self.lines: Dict[str, Tuple[str, ...]] = {}
        self._known: Dict[Tuple[str, str], bool] = {}

    def _ask(self, knows, what: str, name: str) -> bool:
        key = (what, name_key(name))
        if key not in self._known:
            self._known[key] = bool(knows[what](name))
        return self._known[key]

    def people(self, line: str, knows) -> Tuple[str, ...]:
        if line not in self.lines:
            self.lines[line] = self._decide(line, knows)
        return self.lines[line]

    def _decide(self, line: str, knows) -> Tuple[str, ...]:
        if len(tokens(line)[0]) < 2:
            return (line,)

        def artist(name):
            return name_key(name) in self.alone or self._ask(knows, "is_artist", name)

        def act(name):
            # a match by name gave some credit lines an id of their own: with
            # everybody in it known, a comma is still a list
            if not self._ask(knows, "is_act", name):
                return False
            first, *rest = _by_comma(name)
            return not (rest and artist(first) and all(self._ask(knows, "is_named", r) for r in rest))

        def named(name):
            return self._ask(knows, "is_named", name)

        leads = []
        for part in sure_parts(line):
            first, *rest = _by_comma(part)
            if rest and not act(part) and (artist(first) or act(first)):
                leads.append(first)
        return decide_credit(line, known=leads, is_act=act, is_artist=artist, is_named=named).names or (line,)


def _by_comma(name: str) -> List[str]:
    """the name cut at its commas, everything else left as written"""
    names, seps = tokens(name)
    out = names[:1] or [name]
    for (kind, raw), piece in zip(seps, names[1:], strict=True):
        if kind == "comma":
            out.append(piece)
        else:
            out[-1] += raw + piece
    return out


def forget() -> None:
    with _lock:
        _books.clear()


def people_of(database: Any, conn: Any, lines: Iterable[Any]) -> Dict[str, Tuple[str, ...]]:
    """{line: the people it names, the main one first}"""
    wanted = {str(line) for line in lines if line}
    path, now = str(getattr(database, "database_path", "") or id(database)), time.monotonic()
    with _lock:
        at, book = _books.get(path, (0.0, None))
    if book is None or now - at >= _TTL:
        book = _Book(conn)
        with _lock:
            _books[path] = (now, book)
    knows = credit_knowledge(conn)
    return {line: book.people(line, knows) for line in wanted}


class Tally:
    """plays added up per person. a name shows the way most plays spell it"""

    def __init__(self, people: Dict[str, Tuple[str, ...]]):
        self._people = people
        self.plays: Counter = Counter()
        self._spelled: Dict[str, Counter] = {}
        self.first: Dict[str, str] = {}
        self.lines: Dict[str, set] = {}

    def add(self, line: Any, plays: int, first_played: Optional[str] = None) -> None:
        for person in dict.fromkeys(self._people.get(str(line), (str(line),))):
            key = name_key(person) or person
            self.plays[key] += plays
            self._spelled.setdefault(key, Counter())[person] += plays
            self.lines.setdefault(key, set()).add(str(line))
            if first_played and first_played < self.first.get(key, "~"):
                self.first[key] = first_played

    def name(self, key: str) -> str:
        spelled = self._spelled[key]
        most = max(spelled.values())
        return min(n for n, plays in spelled.items() if plays == most)

    def top(self, limit: Optional[int] = None) -> List[Tuple[str, str, int]]:
        """[(key, name, plays)], most played first, ties by name"""
        rows = [(key, self.name(key), plays) for key, plays in self.plays.items()]
        return sorted(rows, key=lambda r: (-r[2], r[1].casefold()))[:limit]


def fold_songs(rows: Iterable[Dict[str, Any]], people: Dict[str, Tuple[str, ...]],
               limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """one entry a song: the plays of the same library song, and those with the
    same title and main artist, are the same song whatever source sent them.

    rows: ``title, artist, album, plays, lib2_track_id`` and optionally
    ``first_played, last_played, duration_ms``. the most played spelling shows."""
    parent: Dict[Any, Any] = {}

    def root(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    kept = []
    for row in rows:
        line = str(row.get("artist") or "")
        text = ("song", title_fold(row.get("title")), name_key(people.get(line, (line,))[0]))
        if row.get("lib2_track_id"):
            parent[root(text)] = root(("track", row["lib2_track_id"]))
        kept.append((text, row))
    songs: Dict[Any, Dict[str, Any]] = {}
    most: Dict[Any, int] = {}
    for text, row in kept:
        key, plays = root(text), int(row.get("plays") or 0)
        song = songs.get(key)
        if song is None:
            songs[key], most[key] = dict(row), plays
            continue
        merged = {
            "plays": song["plays"] + plays,
            "lib2_track_id": max(filter(None, (song.get("lib2_track_id"), row.get("lib2_track_id"))), default=None),
        }
        for field, pick in (("first_played", min), ("last_played", max), ("duration_ms", max)):
            if field in row:
                merged[field] = pick(filter(None, (song.get(field), row.get(field))), default=None)
        if plays > most[key]:
            most[key] = plays
            song.update({k: row.get(k) for k in ("title", "artist", "album")})
        song.update(merged)
    ranked = sorted(songs.values(), key=lambda s: (-s["plays"], str(s.get("artist") or "").casefold(),
                                                   str(s.get("title") or "").casefold()))
    return ranked[:limit]


def fold_albums(rows: Iterable[Tuple[str, str, int]], people: Dict[str, Tuple[str, ...]],
                limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """(album, artist line, plays) to one entry an album. a guest on one of its
    songs doesn't make it another album, it's then named after its main artist"""
    albums: Dict[Any, Dict[str, Any]] = {}
    most: Dict[Any, int] = {}
    for album, line, plays in rows:
        lead = people.get(str(line or ""), (str(line or ""),))[0]
        key = (title_fold(album), name_key(lead))
        entry = albums.setdefault(key, {"name": album, "artist": line, "plays": 0})
        if title_fold(entry["artist"]) != title_fold(line):
            entry["artist"] = lead
        entry["plays"] += plays
        if plays > most.get(key, 0):
            most[key], entry["name"] = plays, album
    return sorted(albums.values(), key=lambda a: (-a["plays"], str(a["name"]).casefold()))[:limit]


__all__ = ["Tally", "fold_albums", "fold_songs", "forget", "people_of"]
