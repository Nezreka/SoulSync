"""explore: corners of music to walk into, ranked for whoever is looking.

the cards are core/discovery/explore_cards.py, plus a few drawn for this
profile from the taste map (core/discovery/taste_map.py): artists around one
you play a lot, artists you don't have, and ones you own and never played.
every card opens as a mix in the player (core/player/discovery.py, the
``explore-`` keys), so a phone or a tv plays it like any other: your own songs
by its artists, and the best known ones of those you don't have.

how close a card is to you comes from what you play. that's worked out here,
from this server's own history, and never leaves it. what was shown, opened
and hidden is kept in player.db, so a card you keep passing by steps back.
"""

from __future__ import annotations

import random
import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple

from core.discovery import explore_cards as E
from core.discovery import taste_map as T
from core.text.normalize import artist_name_key
from utils.logging_config import get_logger

logger = get_logger("player.explore")

TABLE = "player_explore"
PREFIX = "explore-"
SHELF = 12                  # cards on the music page's shelf
SONGS = 48
EACH = 6                    # songs of one artist in a mix
AROUND = 11                 # artists beside the one a mix is around
HIDE_DAYS = 30
FEWEST_PLAYED = 5           # artists played before the page draws cards of its own
WAIT_S = 6.0                # for the best known songs of artists you don't have
_TASTE_TTL = 600.0

_MBID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_AROUND_RE = re.compile(rf"^around-({_MBID})$")


class Taste(NamedTuple):
    chart: Optional[T.TasteMap]
    weights: Dict[int, float]           # map place -> how much it counts
    played: Dict[str, int]              # artist name key -> plays
    genres: Dict[str, float]            # only read when there's no map


_tastes: Dict[Any, Tuple[float, Taste]] = {}
_shelves: Dict[Any, Tuple[float, List[int]]] = {}
_lock = threading.Lock()


def _db_key(db: Any) -> str:
    return str(getattr(db, "database_path", id(db)))


def taste_of(db: Any, profile_id: int) -> Taste:
    """what this profile plays, kept ten minutes"""
    from core.listening_scope import listening_owner
    chart = T.current()
    key = (_db_key(db), int(profile_id), id(chart))
    with _lock:
        had = _tastes.get(key)
    if had and time.monotonic() - had[0] < _TASTE_TTL:
        return had[1]
    try:
        with db._get_connection() as conn:
            plays = T.plays_of(conn, listening_owner(db, profile_id))
    except Exception:  # noqa: BLE001 - no history is no taste yet
        logger.debug("couldn't read what profile %s plays", profile_id, exc_info=True)
        plays = []
    played: Dict[str, int] = {}
    for name, total, _lately in plays:
        k = artist_name_key(name)
        if k:
            played[k] = played.get(k, 0) + total
    weights = T.weigh(chart, plays) if chart else {}
    genres: Dict[str, float] = {}
    if not weights:
        from core.discovery.genre_blocks import artist_genres
        most = {n.casefold(): total for n, total, _l in sorted(plays, key=lambda p: -p[1])[:100]}
        for name, found in artist_genres(db, most).items():
            for g in found:
                genres[g] = genres.get(g, 0.0) + most.get(name, 0) / len(found)
    out = Taste(chart, weights, played, genres)
    with _lock:
        if len(_tastes) >= 128:
            _tastes.clear()
        _tastes[key] = (time.monotonic(), out)
    return out


# ── shown, opened, hidden ────────────────────────────────────────────────

_ready: set = set()


def ensure_schema(pdb: Any) -> None:
    key = _db_key(pdb)
    if key in _ready:
        return
    with pdb._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                profile_id INTEGER NOT NULL,
                card TEXT NOT NULL,
                shown_on TEXT,
                days INTEGER NOT NULL DEFAULT 0,
                opened_on TEXT,
                hidden_until TEXT,
                PRIMARY KEY (profile_id, card)
            )""")
        conn.commit()
    _ready.add(key)


def seen_by(pdb: Any, profile_id: int) -> Dict[str, E.Seen]:
    ensure_schema(pdb)
    with pdb._get_connection() as conn:
        return {r[0]: E.Seen(r[1], int(r[2] or 0), r[3], r[4]) for r in conn.execute(
            f"SELECT card, shown_on, days, opened_on, hidden_until FROM {TABLE} WHERE profile_id = ?",
            (int(profile_id),)).fetchall()}


def note(pdb: Any, profile_id: int, *, shown: Sequence[str] = (), opened: Optional[str] = None,
         hidden: Optional[str] = None, today: Optional[date] = None) -> None:
    """what somebody did with the hand-picked cards. the ones drawn for them
    change by themselves, so nothing is kept about those"""
    ensure_schema(pdb)
    today = today or date.today()
    day = today.isoformat()
    with pdb._get_connection() as conn:
        for card in dict.fromkeys(shown):
            if card in E.BY_ID:
                # once a day, however often the page is looked at
                conn.execute(
                    f"INSERT INTO {TABLE} (profile_id, card, shown_on, days) VALUES (?, ?, ?, 1) "
                    "ON CONFLICT(profile_id, card) DO UPDATE SET days = days + (shown_on IS NOT excluded.shown_on), "
                    "shown_on = excluded.shown_on", (int(profile_id), card, day))
        if opened in E.BY_ID:
            conn.execute(
                f"INSERT INTO {TABLE} (profile_id, card, opened_on) VALUES (?, ?, ?) "
                "ON CONFLICT(profile_id, card) DO UPDATE SET opened_on = excluded.opened_on, days = 0",
                (int(profile_id), opened, day))
        if hidden in E.BY_ID:
            conn.execute(
                f"INSERT INTO {TABLE} (profile_id, card, hidden_until) VALUES (?, ?, ?) "
                "ON CONFLICT(profile_id, card) DO UPDATE SET hidden_until = excluded.hidden_until",
                (int(profile_id), hidden, (today + timedelta(days=HIDE_DAYS)).isoformat()))
        conn.commit()


def bring_back(pdb: Any, profile_id: int, card: Optional[str] = None) -> None:
    """undo of hide: one card, or all of them"""
    ensure_schema(pdb)
    with pdb._get_connection() as conn:
        conn.execute(f"UPDATE {TABLE} SET hidden_until = NULL WHERE profile_id = ?" + (" AND card = ?" if card else ""),
                     (int(profile_id), card) if card else (int(profile_id),))
        conn.commit()


# ── the artists of the cards, as the library has them ────────────────────

class Here(NamedTuple):
    id: int
    name: str
    image: bool
    owned: bool


def in_library(db: Any, names: Iterable[str]) -> Dict[str, Here]:
    """name key -> the library's own artist, one that has music first"""
    from core.library2.sql_util import owned_sql
    keys = sorted({k for k in map(artist_name_key, names) if k})
    out: Dict[str, Here] = {}
    with db._get_connection() as conn:
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            for key, aid, name, image, owned in conn.execute(
                    f"SELECT a.name_key, a.id, a.name, COALESCE(a.image_url, '') != '', ({owned_sql('artist', 'a')}) "
                    f"FROM lib2_artists a WHERE a.name_key IN ({','.join('?' * len(part))}) ORDER BY a.id", part):
                had = out.get(key)
                if had is None or (owned and not had.owned):
                    out[key] = Here(int(aid), name, bool(image), bool(owned))
    return out


_reading: Set[Any] = set()


def _behind(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="explore-shelf", daemon=True).start()


def _owned_places(db: Any, chart: T.TasteMap, *, wait: bool = True) -> Optional[List[int]]:
    """where on the map the artists you own are. read again every half hour,
    behind whoever asks: on a big library that takes seconds, and after a
    restart half a minute. None: never read yet, and nobody wanted to ``wait``"""
    from core.library2.sql_util import ambient_scope, owned_sql
    key = (_db_key(db), id(chart), str(ambient_scope()))
    # whose library it is comes from the request, and a thread has none
    sql = f"SELECT a.name, a.musicbrainz_id FROM lib2_artists a WHERE {owned_sql('artist', 'a')}"

    def read() -> List[int]:
        with db._get_connection() as conn:
            rows = conn.execute(sql).fetchall()
        # by its id and by its name: an id that isn't on the map can still be a name you have
        places = sorted({at for n, m in rows for at in (chart.find(n, m), chart.find(n)) if at is not None})
        with _lock:
            if len(_shelves) >= 32:
                _shelves.clear()
            _shelves[key] = (time.monotonic(), places)
        return places

    def again() -> None:
        try:
            read()
        except Exception:  # noqa: BLE001 - the ones from before stay
            logger.debug("couldn't read whose music you own", exc_info=True)
        finally:
            with _lock:
                _reading.discard(key)

    with _lock:
        had = _shelves.get(key)
        fresh = had is not None and time.monotonic() - had[0] < 1800
        start = not fresh and (had is not None or not wait) and key not in _reading
        if start:
            _reading.add(key)
    if start:
        _behind(again)
    if had is not None:
        return had[1]
    return read() if wait else None


# ── the cards drawn for you ──────────────────────────────────────────────

def _listed(names: Sequence[str]) -> str:
    names = list(dict.fromkeys(names))[:3]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if names else ""


def _dial(db: Any, profile_id: int) -> float:
    try:
        from core.discovery.adventurousness import profile_level
        from core.settings import config_manager
        return profile_level(db, profile_id, config_manager)
    except Exception:  # noqa: BLE001 - the middle of the dial
        return 0.5


def _new_to_you(db: Any, profile_id: int, taste: Taste, *, wait: bool = True) -> List[T.Pick]:
    if not taste.chart or len(taste.weights) < FEWEST_PLAYED:
        return []
    own = _owned_places(db, taste.chart, wait=wait)
    if own is None:
        return []
    return taste.chart.around(taste.weights, 16, leave_out=own, adventurous=_dial(db, profile_id))


def _never_played(db: Any, profile_id: int, taste: Taste, *, wait: bool = True) -> List[T.Pick]:
    if not taste.chart or len(taste.weights) < FEWEST_PLAYED:
        return []
    own = _owned_places(db, taste.chart, wait=wait)
    if own is None:
        return []
    heard = [at for at in map(taste.chart.find, taste.played) if at is not None]
    return taste.chart.around(taste.weights, 16, leave_out=heard, only=own)


def _yours(db: Any, profile_id: int, taste: Taste, *, wait: bool = True) -> List[Tuple[str, str, str, str, List[str]]]:
    """(id, title, blurb, ring, artists)"""
    out: List[Tuple[str, str, str, str, List[str]]] = []
    fresh = _new_to_you(db, profile_id, taste, wait=wait)
    if len(fresh) >= 4:
        out.append(("new", "New to you", f"Because you play {_listed([p.because for p in fresh])}", "new",
                    [p.name for p in fresh]))
    shelf = _never_played(db, profile_id, taste, wait=wait)
    if len(shelf) >= 4:
        out.append(("unheard", "On your shelf, never played", "You own these, and they fit what you play", "step",
                    [p.name for p in shelf]))
    if taste.chart and len(taste.weights) >= FEWEST_PLAYED:
        for at in list(taste.weights)[:4]:
            near = taste.chart.around({at: 1.0}, AROUND)
            if len(near) >= 4:
                name = taste.chart.names[at]
                out.append((f"around-{taste.chart.mbid(at)}", f"Around {name}",
                            f"With {_listed([p.name for p in near])}", "near", [name, *(p.name for p in near)]))
    return out


# ── the page ─────────────────────────────────────────────────────────────

def _face(name: str, here: Dict[str, Here]) -> Optional[str]:
    from core.lastfm_fallback import deezer_artist_picture
    mine = here.get(artist_name_key(name))
    if mine and mine.image:
        return f"/api/library/v2/artwork/artist/{mine.id}?size=thumb"
    return deezer_artist_picture(name, remembered_only=True)


def _shown(id: str, title: str, blurb: str, kind: str, where: str, genres: Sequence[str], artists: Sequence[str],
           here: Dict[str, Here], *, suits: bool = False) -> Dict[str, Any]:
    faces: List[str] = []
    for a in artists:
        url = _face(a, here)
        if url and url not in faces:
            faces.append(url)
        if len(faces) == 4:
            break
    have = sum(1 for a in artists if (here.get(artist_name_key(a)) or Here(0, "", False, False)).owned)
    return {"id": id, "key": PREFIX + id, "title": title, "blurb": blurb, "kind": kind, "kind_label": E.KINDS[kind],
            "ring": where, "genres": list(genres), "artists": list(artists)[:8], "artist_count": len(artists),
            "have": have, "tiles": faces, "suits_now": suits}


def _blocked(db: Any, profile_id: int):
    from core.discovery.blocked import BlockedArtists
    return BlockedArtists.load(db, int(profile_id))


def _without(names: Sequence[str], blocked: Any) -> List[str]:
    if blocked.is_empty:
        return list(names)
    blocked.prime(names)
    return [n for n in names if not blocked.hides({"artist_name": n})]


def feed(db: Any, pdb: Any, profile_id: int, *, now: Optional[datetime] = None,
         most: Optional[int] = None) -> Dict[str, Any]:
    """every card this profile gets, in its order. the page sorts them by
    genre and by how close they are itself: it has them all. ``most``: only the
    first of them, for a shelf between others: only their artists are looked up
    in the library, and it never waits for the list of everything you own"""
    now = now or datetime.now()             # the clock of the house, not utc
    T.keep_fresh()
    taste = taste_of(db, profile_id)
    blocked = _blocked(db, profile_id)
    rows = []
    for card in E.CARDS:
        places = [at for at in map(taste.chart.find, card.artists) if at is not None] if taste.chart else []
        fit = (taste.chart.fit(taste.weights, places) if taste.weights and places
               else E.genre_fit(card, taste.genres))
        played = sum(1 for a in card.artists if taste.played.get(artist_name_key(a), 0) >= 2)
        rows.append((card, fit, E.ring(fit, played)))
    order = E.rank(rows, seen_by(pdb, profile_id), profile_id=int(profile_id), now=now)
    drawn: List[Tuple[Tuple[Any, ...], List[str], bool]] = []
    for i, t, b, w, names in _yours(db, profile_id, taste, wait=most is None):
        names = _without(names, blocked)
        if len(names) >= 4:
            drawn.append(((i, t, b, "yours", w, ()), names, False))
    for card, _fit, where in order:
        if most is not None and len(drawn) >= most:
            break
        artists = _without(card.artists, blocked)
        if len(artists) >= 3:               # a blocked genre takes its corners along
            drawn.append(((card.id, card.title, card.blurb, card.kind, where, card.genres), artists, E.suits(card, now)))
    drawn = drawn[:most]
    here = in_library(db, [n for _about, names, _suits in drawn for n in names])
    cards = [_shown(*about, names, here, suits=suits) for about, names, suits in drawn]
    _warm([a for c in cards if len(c["tiles"]) < 4 for a in c["artists"][:4]
           if not (here.get(artist_name_key(a)) and here[artist_name_key(a)].image)])
    held = {g for c in cards for g in c["genres"]}
    return {"day_part": E.day_part(now), "weekend": now.weekday() >= 5, "knows_you": bool(taste.played),
            "genres": [{"id": g, "name": n} for g, n in E.GENRES if g in held], "cards": cards}


_warming = [False]


def _warm(names: Sequence[str]) -> None:
    """faces for the artists you don't have, looked up once behind the page"""
    from core.lastfm_fallback import deezer_artist_picture
    names = [n for n in dict.fromkeys(names) if deezer_artist_picture(n, remembered_only=True) is None]
    if not names or not T.ONLINE:
        return
    with _lock:
        if _warming[0]:
            return
        _warming[0] = True

    def run() -> None:
        try:
            for name in names:
                deezer_artist_picture(name)
        except Exception:  # noqa: BLE001 - a card without a face is still a card
            logger.debug("explore faces failed", exc_info=True)
        finally:
            _warming[0] = False
    threading.Thread(target=run, name="explore-faces", daemon=True).start()


def shelf(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """the first of them for the music page, and for the app and the tv. a
    profile that never played anything gets none: they'd be close to nothing"""
    from core.player.discovery import _card
    from database.player_database import get_player_database
    if not taste_of(db, profile_id).played:
        return []
    out = []
    for c in feed(db, get_player_database(), profile_id, most=SHELF)["cards"]:
        card = _card(c["key"], c["title"], c["blurb"], "explore", None, owned=c["have"] * 2 >= c["artist_count"])
        card["cover_tiles"] = c["tiles"]
        out.append(card)
    return out


# ── one of them, opened ──────────────────────────────────────────────────

def _find(db: Any, profile_id: int, key: str) -> Optional[Tuple[str, str, List[str]]]:
    """(title, blurb, artists) of a card by its playlist key"""
    id = key[len(PREFIX):] if key.startswith(PREFIX) else ""
    card = E.BY_ID.get(id)
    if card:
        return card.title, card.blurb, list(card.artists)
    around = _AROUND_RE.match(id)
    chart = T.current()
    if around:
        at = chart.find(None, around.group(1)) if chart else None
        if at is None:
            return None
        near = [p.name for p in chart.around({at: 1.0}, AROUND)]
        return f"Around {chart.names[at]}", "Artists the same people play", [chart.names[at], *near]
    if id in ("new", "unheard"):
        taste = taste_of(db, profile_id)
        picks = (_new_to_you if id == "new" else _never_played)(db, profile_id, taste)
        if not picks:
            return None
        return (("New to you", f"Because you play {_listed([p.because for p in picks])}") if id == "new" else
                ("On your shelf, never played", "You own these, and they fit what you play")) + ([p.name for p in picks],)
    return None


def _songs_of(db: Any, artists: Sequence[str], *, day: date, wait_s: float = WAIT_S) -> List[Dict[str, Any]]:
    """yours by these artists, other ones every day, and the best known of
    those you have (almost) nothing by. the artists take turns"""
    from core.personalized import for_you, recipe_circle
    from core.player.discovery import _owned_row
    by: Dict[str, List[Dict[str, Any]]] = {artist_name_key(a): [] for a in artists}
    here = {k: a for k, a in in_library(db, artists).items() if a.owned}
    if here:
        with db._get_connection() as conn:
            rows = for_you._library_by_artists(conn, [], 10 ** 9, [(a.id,) for a in here.values()])
        random.Random(day.toordinal()).shuffle(rows)
        for r in rows:
            mine = by.get(artist_name_key(r["artist"]))
            if mine is not None and len(mine) < EACH and all(r["title"].lower() != x["_title"] for x in mine):
                mine.append({**_owned_row(r), "_title": r["title"].lower()})
    few = [a for a in artists if len(by[artist_name_key(a)]) < 2]
    for name, songs in recipe_circle.best_known(few, time.monotonic() + wait_s).items():
        mine = by[artist_name_key(name)]
        for s in songs:
            if len(mine) >= EACH:
                break
            if all(s["name"].lower() != x["_title"] for x in mine):
                mine.append({"source": "deezer", "deezer_track_id": s["id"], "track_data_json": s,
                             "explicit": s.get("explicit"), "owned": False, "_title": s["name"].lower()})
    return E.take_turns([by[artist_name_key(a)] for a in dict.fromkeys(artists)], SONGS)


def mix(db: Any, profile_id: int, key: str) -> Optional[Dict[str, Any]]:
    """the card as a playlist the player opens, None when there's no such card"""
    from core.player.discovery import _card
    found = _find(db, profile_id, key)
    if not found:
        return None
    title, blurb, artists = found
    songs = _songs_of(db, _without(artists, _blocked(db, profile_id)), day=date.today())
    return _card(key, title, blurb, "explore", songs, owned=False)


def artists_of(db: Any, profile_id: int, key: str) -> List[Dict[str, Any]]:
    """who is on it, for the row above its songs: yours open their page, the
    others open the music around them"""
    found = _find(db, profile_id, key)
    if not found:
        return []
    return for_profile(db, profile_id, found[2])


def for_profile(db: Any, profile_id: int, names: Sequence[str]) -> List[Dict[str, Any]]:
    """people(), without those this profile blocked"""
    return people(db, _without(names, _blocked(db, profile_id)))


def people(db: Any, names: Sequence[str]) -> List[Dict[str, Any]]:
    """each name with its page (yours) and the key of the music around it"""
    here, chart = in_library(db, names), T.current()
    out = []
    for n in names:
        mine = here.get(artist_name_key(n))
        at = chart.find(n) if chart else None
        out.append({"name": n, "artist_id": mine.id if mine and mine.owned else None, "image_url": _face(n, here),
                    "key": f"{PREFIX}around-{chart.mbid(at)}" if at is not None else None})
    return out


__all__ = ["artists_of", "for_profile", "people", "bring_back", "feed", "mix", "note", "shelf"]
