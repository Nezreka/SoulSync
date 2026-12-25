"""The rules a smart playlist is made of: what may be asked, and how each one
is asked of the library.

A rule is ``{"field", "op", "value"}``. A set of them matches all or any, and
one level of groups lets "90s, and (rock or metal), not played this year" be
said. ``clean`` turns whatever a form sent into a set that can be run, or says
in plain words what is wrong with it. ``compile`` makes one WHERE over
lib2_song_facts, where every rule is a column test or a set of ids, so no rule
walks the catalogue once per song.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from core.library2.song_facts import GENRES

MAX_RULES = 30
MAX_VALUES = 50
MAX_SEEDS = 5
MAX_LENGTH = 1000
DEFAULT_LENGTH = 100


class RuleError(ValueError):
    """a rule that can't be run, said so a person can fix it"""


# kind -> its operators
OPS: Dict[str, Tuple[str, ...]] = {
    "text": ("has", "has_not", "is", "is_not", "starts"),
    "names": ("is", "is_not", "has", "has_not"),
    "genre": ("is", "is_not"),
    "choice": ("is", "is_not"),
    "number": ("at_least", "at_most", "between", "is"),
    "date": ("within", "not_within", "after", "before"),
    "played": ("within", "not_within", "never", "after", "before"),
    "flag": ("is",),
    "playlist": ("in", "not_in"),
}

# field -> (its name, kind, unit). the editor draws itself from this
FIELDS: Dict[str, Tuple[str, str, str]] = {
    "genre": ("Genre", "genre", ""),
    "artist": ("Artist", "names", ""),
    "album": ("Album", "text", ""),
    "title": ("Song title", "text", ""),
    "label": ("Label", "text", ""),
    "year": ("Year", "number", ""),
    "added": ("Added to library", "date", ""),
    "last_played": ("Last played", "played", ""),
    "plays": ("Times played", "number", "plays"),
    "artist_plays": ("Times the artist was played", "number", "plays"),
    "rating": ("Your rating", "number", "stars"),
    "liked": ("In Liked Songs", "flag", ""),
    "playlist": ("Playlist", "playlist", ""),
    "length": ("Length", "number", "minutes"),
    "bpm": ("BPM", "number", "bpm"),
    "key": ("Key", "choice", ""),
    "format": ("File type", "choice", ""),
    "lossless": ("Lossless", "flag", ""),
    "bitrate": ("Bitrate", "number", "kbps"),
    "explicit": ("Explicit", "flag", ""),
}

# what picks the songs when more match than fit
SORTS: Dict[str, str] = {
    "random": "Shuffled",
    "plays": "Most played",
    "last_played": "Last played",
    "added": "Date added",
    "year": "Year",
    "rating": "Your rating",
    "artist": "Artist",
    "title": "Title",
    "length": "Length",
    "bpm": "BPM",
}
_LIMITS = {"year": (1000, 3000), "plays": (0, 10 ** 7), "artist_plays": (0, 10 ** 7), "rating": (0, 5),
           "length": (0, 24 * 60), "bpm": (0, 400), "bitrate": (0, 50000)}
_KEY = re.compile(r"^(1[0-2]|[1-9])[AB]$")


# ── checking what a form sent ─────────────────────────────────────────────

def _number(field: str, value: Any) -> float:
    label = FIELDS[field][0]
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise RuleError(f"{label} needs a number") from None
    low, high = _LIMITS[field]
    if not low <= n <= high:                       # nan fails this too
        raise RuleError(f"{label} has to be between {low} and {high}")
    return int(n) if n == int(n) else round(n, 2)


def _day(value: Any, label: str) -> str:
    try:
        return datetime.strptime(str(value or "")[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise RuleError(f"{label} needs a date") from None


def _words(value: Any, label: str) -> List[str]:
    items = value if isinstance(value, list) else [value]
    out: List[str] = []
    for v in items:
        text = " ".join(str(v if v is not None else "").split())[:200]
        if text and text.casefold() not in {o.casefold() for o in out}:
            out.append(text)
    if not out:
        raise RuleError(f"{label} is empty")
    return out[:MAX_VALUES]


def _clean_rule(raw: Any) -> Dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("field") not in FIELDS:
        raise RuleError("There's a rule here SoulSync doesn't know")
    field = str(raw["field"])
    label, kind, _unit = FIELDS[field]
    op = str(raw.get("op") or OPS[kind][0])
    value = raw.get("value")
    if op not in OPS[kind]:
        raise RuleError(f"{label} can't be asked that way")
    if op == "never":
        return {"field": field, "op": op, "value": None}
    if kind == "number":
        if op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise RuleError(f"{label} needs a from and a to")
            clean: Any = sorted(_number(field, v) for v in value)
        else:
            clean = _number(field, value)
    elif kind in ("date", "played"):
        if op in ("within", "not_within"):
            try:
                clean = int(value)
            except (TypeError, ValueError):
                raise RuleError(f"{label} needs a number of days") from None
            if not 1 <= clean <= 36500:
                raise RuleError(f"{label} needs a number of days")
        else:
            clean = _day(value, label)
    elif kind == "flag":
        clean = value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes")
    elif kind == "playlist":
        ids = value if isinstance(value, list) else [value]
        try:
            clean = sorted({int(v) for v in ids})
        except (TypeError, ValueError):
            raise RuleError("Pick a playlist") from None
        if not clean:
            raise RuleError("Pick a playlist")
    else:
        clean = _words(value, label)
        if field == "key":
            clean = [k.upper() for k in clean]
            if any(not _KEY.match(k) for k in clean):
                raise RuleError("A key looks like 8A or 11B")
        elif field == "format":
            clean = [k.lower().lstrip(".") for k in clean]
    return {"field": field, "op": op, "value": clean}


def _clean_set(raw: Any, *, inside: bool, count: List[int]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise RuleError("Those rules can't be read")
    rules = []
    for item in raw.get("rules") or []:
        if isinstance(item, dict) and "rules" in item:
            if inside:
                raise RuleError("A group can't hold another group")
            group = _clean_set(item, inside=True, count=count)
            if group["rules"]:
                rules.append(group)
            continue
        count[0] += 1
        if count[0] > MAX_RULES:
            raise RuleError(f"That's more than {MAX_RULES} rules")
        rules.append(_clean_rule(item))
    return {"match": "any" if raw.get("match") == "any" else "all", "rules": rules}


def _whole(value: Any, low: int, high: int, what: str) -> Optional[int]:
    if value in (None, "", 0, "0"):
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise RuleError(f"{what} needs a number") from None
    return max(low, min(high, n))


def clean(raw: Any) -> Dict[str, Any]:
    """the spec to store and run. raises RuleError with the reason it can't be"""
    raw = raw if isinstance(raw, dict) else {}
    out = _clean_set(raw, inside=False, count=[0])
    seeds: List[int] = []
    for s in raw.get("sounds_like") or []:
        try:
            tid = int(s)
        except (TypeError, ValueError):
            raise RuleError("Pick the songs it should sound like again") from None
        if tid > 0 and tid not in seeds:
            seeds.append(tid)
    if not out["rules"] and not seeds:
        raise RuleError("Add a rule, or a song it should sound like")
    sort = str(raw.get("sort") or "random")
    try:
        seed = int(raw.get("seed") or 0)
    except (TypeError, ValueError):
        seed = 0
    out.update({
        "sounds_like": seeds[:MAX_SEEDS],
        "sort": sort if sort in SORTS else "random",
        "reverse": bool(raw.get("reverse")),
        # songs in the order they flow into each other, once they're picked
        "flow": bool(raw.get("flow")),
        "limit": _whole(raw.get("limit"), 1, MAX_LENGTH, "How many songs") or DEFAULT_LENGTH,
        "per_artist": _whole(raw.get("per_artist"), 1, MAX_LENGTH, "Songs per artist"),
        "per_album": _whole(raw.get("per_album"), 1, MAX_LENGTH, "Songs per album"),
        "seed": abs(seed) % 100000,
    })
    return out


def fields_used(spec: Dict[str, Any]) -> set:
    out = set()
    for r in spec.get("rules") or []:
        out |= fields_used(r) if "rules" in r else {r["field"]}
    return out


# ── asking the library ────────────────────────────────────────────────────

class Asking:
    """who asks, and when. ``pile`` is whose plays count (listening_owner),
    ``songs_in`` answers which library songs a playlist holds (None: not one
    this profile may use), ``liked`` the same for Liked Songs"""

    def __init__(self, conn, *, profile_id: int, pile: int, songs_in: Callable[[int], Optional[List[int]]],
                 liked: Callable[[], List[int]], now: Optional[datetime] = None):
        self.conn, self.profile_id, self.pile = conn, int(profile_id), int(pile)
        self.songs_in, self.liked = songs_in, liked
        self.now = now or datetime.now(timezone.utc)


def _ids(values: Sequence[int]) -> Tuple[str, List[Any]]:
    return "(SELECT value FROM json_each(?))", [json.dumps([int(v) for v in values])]


def _fold(text: str) -> str:
    from core.library2.song_search import fold
    return " ".join(fold(text).split())


def _like(op: str, text: str) -> str:
    safe = _fold(text).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return {"has": f"%{safe}%", "starts": f"{safe}%"}.get(op, safe)


def _text_tests(expr: str, op: str, values: List[str]) -> Tuple[str, List[Any]]:
    """any of the words, on a folded column. the negatives are turned around
    by the caller, so an unknown value counts as not having it"""
    kind = op.replace("_not", "")
    parts = " OR ".join(f"{expr} LIKE ? ESCAPE '\\'" for _ in values)
    return f"({parts})", [_like(kind, v) for v in values]


def _title(ask: Asking, op: str, values: List[str]) -> Tuple[str, List[Any]]:
    """songs by title. the search index has every title folded; without it
    (still building, words too short for it) the titles are read"""
    from core.library2 import song_search as S
    from core.library2.queries import _fold_sql
    live, args = _text_tests(_fold_sql("t.title"), op, values)
    folded = [_fold(v) for v in values]
    if S.ready(ask.conn) and all(len(f) >= 3 and "%" not in f and "_" not in f for f in folded):
        parts, wants = [], []
        for v in folded:
            # the index narrows it to songs holding the words; what is, starts
            # with or holds them is decided on the title itself
            parts.append(f"SELECT rowid FROM {S.TABLE} WHERE title LIKE ?")
            wants.append(f"%{v}%")
        dirty = f"SELECT track_id FROM {S._DIRTY}"
        return (f"(SELECT t.id FROM lib2_tracks t WHERE (t.id IN ({' UNION '.join(parts)}) "
                f"OR t.id IN ({dirty})) AND {live})", wants + args)
    return f"(SELECT t.id FROM lib2_tracks t WHERE {live})", args


def _artists(ask: Asking, op: str, values: List[str]) -> Tuple[str, List[Any]]:
    """songs by these artists, theirs or as a guest"""
    from core.library2.queries import _fold_sql
    if op.startswith("is"):
        from core.text.normalize import artist_name_key
        keys = json.dumps([artist_name_key(v) for v in values])
        who, args = "SELECT id FROM lib2_artists WHERE name_key IN (SELECT value FROM json_each(?))", [keys]
    else:
        test, args = _text_tests(_fold_sql("name"), op, values)
        who = f"SELECT id FROM lib2_artists WHERE {test}"
    return f"(x.artist_id IN ({who}) OR x.track_id IN (SELECT track_id FROM lib2_track_artists " \
           f"WHERE artist_id IN ({who})))", args + args


def _genre_ids(ask: Asking, values: List[str]) -> List[int]:
    """the genre sets that hold one of these. whole words, so "metal" takes
    "black metal" too, as everywhere in SoulSync"""
    from core.discovery.genre_blocks import matches, normalize
    terms = [t for t in (normalize(v) for v in values) if t]
    out = []
    for gid, text in ask.conn.execute(f"SELECT id, genres FROM {GENRES}"):
        have = [normalize(g) for g in json.loads(text)]
        if any(matches(t, g) for t in terms for g in have):
            out.append(int(gid))
    return out


def _played(ask: Asking, having: str = "", since: Optional[str] = None) -> Tuple[str, List[Any]]:
    args: List[Any] = [ask.pile]
    when = ""
    if since:
        when = " AND played_at >= ?"
        args.append(since)
    group = f" GROUP BY lib2_track_id HAVING {having}" if having else ""
    return (f"(SELECT lib2_track_id FROM listening_history WHERE profile_id = ?{when} "
            f"AND lib2_track_id IS NOT NULL{group})", args)


def _stamp(when: datetime) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _local_midnight(day: str) -> datetime:
    return datetime.strptime(day, "%Y-%m-%d").astimezone()


def _compare(expr: str, op: str, value: Any, *, near: float = 0) -> Tuple[str, List[Any]]:
    if op == "between":
        return f"{expr} BETWEEN ? AND ?", [value[0], value[1] + near]
    if op == "is":
        return f"{expr} BETWEEN ? AND ?", [value, value + near]
    return (f"{expr} >= ?", [value]) if op == "at_least" else (f"{expr} <= ?", [value + near])


def _rule(rule: Dict[str, Any], ask: Asking) -> Tuple[str, List[Any]]:
    field, op, value = rule["field"], rule["op"], rule["value"]
    no = "NOT " if op.endswith("_not") or op.startswith("not_") else ""
    if field == "genre":
        marks, args = _ids(_genre_ids(ask, value))
        return f"x.genre_id {no}IN {marks}", args
    if field == "artist":
        sql, args = _artists(ask, op, value)
        # a song with no artist row isn't by them: NULL has to read as no
        return (f"NOT COALESCE({sql}, 0)" if no else sql), args
    if field == "title":
        sql, args = _title(ask, op, value)
        return f"x.track_id {no}IN {sql}", args
    if field in ("album", "label"):
        from core.library2.queries import _fold_sql
        test, args = _text_tests(_fold_sql("title" if field == "album" else "label"), op, value)
        return f"x.album_id {no}IN (SELECT id FROM lib2_albums WHERE {test})", args
    if field == "year":
        return _compare("x.year", op, value)
    if field == "bpm":
        # 128 means 128-something: tempos are measured to a tenth
        return _compare("x.bpm", op, value, near=0.99)
    if field == "bitrate":
        return _compare("x.bitrate", op, value)
    if field == "length":
        low_high = [int(v * 60000) for v in value] if op == "between" else int(value * 60000)
        return _compare("x.ms", op, low_high, near=59999 if op == "is" else 0)
    if field in ("lossless", "explicit"):
        return f"x.{field} = ?", [int(value)]
    if field == "format":
        marks = ",".join("?" * len(value))
        return f"COALESCE(x.format, '') {no}IN ({marks})", list(value)
    if field == "key":
        marks = ",".join("?" * len(value))
        return f"COALESCE(x.camelot, '') {no}IN ({marks})", list(value)
    if field == "added":
        if op in ("within", "not_within"):
            cut = int((ask.now - timedelta(days=value)).timestamp())
            return f"COALESCE(x.added, 0) {'<' if no else '>='} ?", [cut]
        cut = int(_local_midnight(value).timestamp())
        return f"x.added {'<' if op == 'before' else '>='} ?", [cut]
    if field == "last_played":
        if op == "never":
            sql, args = _played(ask)
            return f"x.track_id NOT IN {sql}", args
        if op in ("within", "not_within"):
            sql, args = _played(ask, since=_stamp(ask.now - timedelta(days=value)))
            return f"x.track_id {no}IN {sql}", args
        since = _stamp(_local_midnight(value))
        sql, args = _played(ask, since=since)
        if op == "after":
            return f"x.track_id IN {sql}", args
        ever, more = _played(ask)
        return f"(x.track_id IN {ever} AND x.track_id NOT IN {sql})", more + args
    if field == "plays":
        return _counted(op, value, lambda having: _played(ask, having), "x.track_id")
    if field == "artist_plays":
        def heard(having: str) -> Tuple[str, List[Any]]:
            return ("(SELECT f.artist_id FROM listening_history h JOIN lib2_song_facts f "
                    "ON f.track_id = h.lib2_track_id WHERE h.profile_id = ? AND f.artist_id IS NOT NULL "
                    f"GROUP BY f.artist_id HAVING {having})", [ask.pile])
        return _counted(op, value, heard, "x.artist_id")
    if field == "rating":
        stars = "SELECT item_id FROM subsonic_ratings WHERE profile_id = ? AND kind = 'song' AND " \
                "COALESCE(rating10, rating * 2)"

        def rated(having: str) -> Tuple[str, List[Any]]:
            return f"({stars} {having.replace('COUNT(*)', '')})", [ask.profile_id]
        doubled = [round(v * 2) for v in value] if op == "between" else round(value * 2)
        return _counted(op, doubled, rated, "x.track_id")
    if field == "liked":
        marks, args = _ids(ask.liked())
        return f"x.track_id {'' if value else 'NOT '}IN {marks}", args
    if field == "playlist":
        songs: List[int] = []
        for pid in value:
            held = ask.songs_in(pid)
            if held is None:
                raise RuleError("One of the playlists in these rules is gone")
            songs.extend(held)
        marks, args = _ids(songs)
        return f"x.track_id {no}IN {marks}", args
    raise RuleError("There's a rule here SoulSync doesn't know")


def _counted(op: str, value: Any, having: Callable[[str], Tuple[str, List[Any]]],
             what: str) -> Tuple[str, List[Any]]:
    """a count held against a number, where most songs have no row to count.
    asked so that a song with none is a zero, and 'at most' finds it"""
    low, high = (value if op == "between" else (value, None) if op == "at_least"
                 else (0, value) if op == "at_most" else (value, value))
    parts: List[str] = []
    args: List[Any] = []
    if low > 0:
        sql, more = having(f"COUNT(*) >= {low}")
        parts.append(f"{what} IN {sql}")
        args += more
    if high is not None:
        sql, more = having(f"COUNT(*) > {high}")
        # an artist we don't know was never played
        parts.append(f"({what} IS NULL OR {what} NOT IN {sql})")
        args += more
    return (f"({' AND '.join(parts)})" if parts else "1"), args


def compile(spec: Dict[str, Any], ask: Asking) -> Tuple[str, List[Any]]:  # noqa: A001 - it is what it does
    """(WHERE over ``lib2_song_facts x``, its arguments)"""
    parts: List[str] = []
    args: List[Any] = []
    for rule in spec.get("rules") or []:
        sql, more = compile(rule, ask) if "rules" in rule else _rule(rule, ask)
        parts.append(sql)
        args += more
    if not parts:
        return "1", []
    joiner = " OR " if spec.get("match") == "any" else " AND "
    return "(" + joiner.join(f"({p})" for p in parts) + ")", args


__all__ = ["RuleError", "Asking", "FIELDS", "OPS", "SORTS", "clean", "compile", "fields_used"]
