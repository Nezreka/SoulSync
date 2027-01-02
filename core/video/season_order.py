"""A show in the library in another season order (#3224).

Futurama is 8 seasons on TMDB and 7 on its DVDs, Money Heist is cut in 2 or
in 5. A show can be kept in one of the orders TMDB or TVDB has for it: its
episodes, files and wishes all carry that order's numbers then, and the media
server is told to read the show the same way.

Three numbers for one episode, and every function here says which it means:

- ``tmdb``: TMDB's own. it never changes, so the order is kept by it
- ``here``: what the library uses, the order's number
- ``release``: what a release of it is named by, TVDB's aired order where
  TVDB is known and TMDB's otherwise

The order belongs to the show, not to a row: a media server can give a show a
new id, and it can sit in two libraries. It lives in ``show_season_orders`` by
TMDB id and counts while the library has the show.

This module is the numbers. ``season_order_files`` is the files,
``season_order_run`` changes a show from one order to another.
"""
from __future__ import annotations

import datetime as _dt
import json
import sqlite3
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from utils.logging_config import get_logger

logger = get_logger("video.season_order")

Number = Tuple[int, int]

#: how long an order is trusted to still lack an episode: a day when TMDB just
#: gained one, a week for one it never had (the last season of a DVD cut)
REREAD_NEW = _dt.timedelta(days=1)
REREAD_LATE = _dt.timedelta(days=7)


class Row(NamedTuple):
    here: Number
    tmdb: Number
    release: Number
    day: str
    listed: bool      # False: the order doesn't have it, it counts on from the one before


class Order:
    """a show's order, read once and asked both ways"""

    def __init__(self, order_id: str, name: str, rows: Sequence[Row],
                 seasons: Optional[Dict[int, str]] = None, tmdb_id: Any = None, *,
                 before: Optional[dict] = None, run: Optional[dict] = None,
                 read_at: Optional[str] = None, newer: bool = False):
        self.id, self.name, self.tmdb_id = str(order_id), str(name or ""), tmdb_id
        self.rows = sorted(rows, key=lambda r: r.here)
        self.seasons = {int(k): str(v) for k, v in (seasons or {}).items()}
        self.before, self.run, self.read_at, self.newer = before or {}, run, read_at, bool(newer)
        self._by_tmdb = {r.tmdb: r for r in self.rows}
        self._by_here = {r.here: r for r in self.rows}
        # two episodes can share a release number (a double bill TVDB has as
        # one): the first of them is the one a file of it is
        self._by_release: Dict[Number, Row] = {}
        for r in self.rows:
            self._by_release.setdefault(r.release, r)

    def here(self, tmdb: Any) -> Optional[Number]:
        r = self._by_tmdb.get(_num(tmdb))
        return r.here if r else None

    def tmdb(self, here: Any) -> Optional[Number]:
        r = self._by_here.get(_num(here))
        return r.tmdb if r else None

    def release(self, here: Any) -> Optional[Number]:
        r = self._by_here.get(_num(here))
        return r.release if r else None

    def from_release(self, release: Any) -> Optional[Number]:
        r = self._by_release.get(_num(release))
        return r.here if r else None

    def season(self, number: Any) -> List[Row]:
        return [r for r in self.rows if r.here[0] == int(number)]

    def absolute(self, here: Any) -> Optional[int]:
        """the episode's number when the whole show is counted as it aired,
        which is what an anime release is named by. specials have none"""
        r = self._by_here.get(_num(here))
        if not r or r.tmdb[0] < 1:
            return None
        return 1 + sum(1 for o in self.rows if 0 < o.tmdb[0] and o.tmdb < r.tmdb)

    def as_seasons(self) -> List[dict]:
        """its seasons in the shape of TMDB's own list"""
        out = []
        for n in sorted({r.here[0] for r in self.rows}):
            rows = self.season(n)
            out.append({"season_number": n, "title": self.seasons.get(n) or ("Specials" if n == 0 else "Season %d" % n),
                        "overview": None, "poster_url": None, "episode_count": len(rows), "episode_total": len(rows),
                        "air_date": min((r.day for r in rows if r.day), default=None)})
        return out

    def release_map(self) -> Dict[Number, Number]:
        """{release number: here}, what a pack is translated by"""
        return {k: r.here for k, r in self._by_release.items()}


def _num(value: Any) -> Optional[Number]:
    try:
        return int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError):
        return None


def _day(value: Any) -> str:
    from core.video.numbering import _day as day
    return day(value)


# ── kept in the database ─────────────────────────────────────────────────────

def _pack(rows: Iterable[Row]) -> str:
    return json.dumps([[*r.here, *r.tmdb, *r.release, r.day, int(r.listed)] for r in rows],
                      separators=(",", ":"))


def _unpack(raw: Any) -> List[Row]:
    return [Row((a, b), (c, d), (e, f), day, bool(listed))
            for a, b, c, d, e, f, day, listed in json.loads(raw or "[]")]


def _from_db(r: Any) -> Order:
    return Order(r["order_id"], r["name"], _unpack(r["rows"]), json.loads(r["seasons"] or "{}"),
                 r["tmdb_id"], before=json.loads(r["before"] or "{}"),
                 run=json.loads(r["run"]) if r["run"] else None,
                 read_at=r["read_at"], newer=bool(r["newer"]))


def current(db: Any, tmdb_id: Any, conn: Any = None) -> Optional[Order]:
    """the order a show is kept in, None for the usual one. never raises: a
    search or an import must not stop over it"""
    try:
        tmdb_id = int(tmdb_id)
    except (TypeError, ValueError):
        return None
    own = conn is None
    try:
        conn = conn or db._get_connection()
        row = conn.execute(
            "SELECT * FROM show_season_orders o WHERE tmdb_id=? AND order_id<>'' "
            "AND EXISTS (SELECT 1 FROM shows s WHERE s.tmdb_id=o.tmdb_id)", (tmdb_id,)).fetchone()
        return _from_db(row) if row else None
    except (AttributeError, sqlite3.Error, TypeError, ValueError, KeyError, IndexError):
        logger.debug("season order of %s unreadable", tmdb_id, exc_info=True)
        return None
    finally:
        if own and conn is not None:
            conn.close()


def stored(db: Any, tmdb_id: Any) -> Optional[Order]:
    """the row as it is, also while the usual order is being put back (its id
    is '' then)"""
    conn = db._get_connection()
    try:
        row = conn.execute("SELECT * FROM show_season_orders WHERE tmdb_id=?", (int(tmdb_id),)).fetchone()
        return _from_db(row) if row else None
    finally:
        conn.close()


def of_show(db: Any, show_id: Any) -> Optional[Order]:
    """``current`` for a show by its library id"""
    try:
        conn = db._get_connection()
        try:
            row = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (int(show_id),)).fetchone()
        finally:
            conn.close()
    except (AttributeError, sqlite3.Error, TypeError, ValueError):
        return None
    return current(db, row[0]) if row and row[0] else None


def still(db: Any, show_id: Any, order: Optional[Order]) -> bool:
    """whether a show is numbered as it was when ``order`` was looked up (None
    for the usual one), and nobody is changing it. a list of episodes takes a
    while to fetch: it's written down only when this still holds"""
    try:
        conn = db._get_connection()
        try:
            row = conn.execute("SELECT o.* FROM show_season_orders o JOIN shows s ON s.tmdb_id=o.tmdb_id "
                               "WHERE s.id=?", (int(show_id),)).fetchone()
        finally:
            conn.close()
        if not row:
            return order is None
        now = _from_db(row)
        return not now.run and order is not None and (now.id, now.rows) == (order.id, order.rows)
    except (AttributeError, sqlite3.Error, TypeError, ValueError, KeyError, IndexError):
        logger.debug("season order of show %s unreadable", show_id, exc_info=True)
        return order is None


def save(conn: Any, order: Order) -> None:
    conn.execute(
        "INSERT INTO show_season_orders (tmdb_id, order_id, name, rows, seasons, before, run, read_at, newer) "
        "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(tmdb_id) DO UPDATE SET order_id=excluded.order_id, "
        "name=excluded.name, rows=excluded.rows, seasons=excluded.seasons, before=excluded.before, "
        "run=excluded.run, read_at=excluded.read_at, newer=excluded.newer",
        (int(order.tmdb_id), order.id, order.name, _pack(order.rows), json.dumps(order.seasons),
         json.dumps(order.before), json.dumps(order.run) if order.run else None,
         order.read_at or _now(), int(order.newer)))


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


# ── which episode gets which number ──────────────────────────────────────────

def number(listed: Dict[Number, Number], episodes: Dict[Number, Any],
           release: Optional[Dict[Number, Number]] = None) -> List[Row]:
    """every TMDB episode's place in an order. ``listed`` is {tmdb: here} as
    the order has it, ``episodes`` {tmdb: air date} of the whole show.

    an order often lacks the newest episodes, or one that was never on a disc.
    it counts on from the episode before it, or goes to the end of that season
    when the next number is taken. a season the order knows nothing of becomes
    the one after its last. specials keep their own number."""
    place: Dict[Number, Number] = {}
    taken = set()
    for t in sorted(listed):
        if listed[t] not in taken:
            place[t] = listed[t]
            taken.add(listed[t])
    known = set(place)
    for t in episodes:
        if t[0] == 0 and t not in place and t not in taken:
            place[t] = t
            taken.add(t)
    whole_new = {t[0] for t in episodes if t[0] > 0} - {t[0] for t in known}
    opened: Dict[int, int] = {}
    last: Optional[Number] = None
    for t in sorted(episodes):
        if t in place:
            last = place[t] if t[0] > 0 else last
            continue
        if t[0] == 0:
            at = (0, 1 + max(e for s, e in taken if s == 0))
        else:
            if t[0] in whole_new:
                if t[0] not in opened:
                    opened[t[0]] = 1 + max([s for s, _e in taken] + [0])
                    last = (opened[t[0]], 0)
            elif last is None:
                last = (min([s for s, _e in taken if s > 0] or [1]), 0)
            at = (last[0], last[1] + 1)
            if at in taken:
                at = (at[0], 1 + max(e for s, e in taken if s == at[0]))
            last = at
        place[t] = at
        taken.add(at)
    return [Row(here, t, (release or {}).get(t, t), _day(episodes.get(t)), t in known)
            for t, here in place.items()]


def _clients(db: Any) -> Dict[str, Any]:
    from core.video.enrichment.clients import build_clients
    return build_clients(db)


def whole_show(clients: Dict[str, Any], tmdb_id: int) -> Dict[Number, dict]:
    """{(season, episode): episode} as TMDB numbers the show. raises when TMDB
    doesn't answer: half a list would leave the rest without a place"""
    tmdb = clients["tmdb"]
    out: Dict[Number, dict] = {}
    for n in tmdb.season_numbers(tmdb_id):
        for e in (tmdb.season_episodes(tmdb_id, n) or {}).get("episodes") or []:
            if e.get("episode_number") is not None:
                out[(int(n), int(e["episode_number"]))] = e
    return out


def release_numbers(db: Any, clients: Dict[str, Any], tvdb_id: Any,
                    episodes: Dict[Number, Any]) -> Dict[Number, Number]:
    """{tmdb: release} where TVDB numbers an episode another way. {} without
    TVDB: releases are then taken to follow TMDB, as they are everywhere else"""
    tvdb = clients.get("tvdb")
    if not tvdb_id or tvdb is None or not getattr(tvdb, "enabled", False):
        return {}
    from core.video.numbering import align, tvdb_regular
    try:
        theirs = tvdb_regular(db, tvdb_id, tvdb)
        return align([(t, day) for t, day in episodes.items() if t[0] > 0], theirs) if theirs else {}
    except Exception:   # noqa: BLE001 - the order itself doesn't need it
        logger.info("TVDB's numbers for %s aren't there right now", tvdb_id, exc_info=True)
        return {}


def read(db: Any, tmdb_id: int, tvdb_id: Any, order_id: str,
         clients: Optional[Dict[str, Any]] = None) -> Optional[Order]:
    """an order from the picker as the library would use it, or None when it
    holds nothing of this show. raises when TMDB or TVDB doesn't answer."""
    from core.video import pack_numbering as pn
    clients = clients or _clients(db)
    episodes = whole_show(clients, int(tmdb_id))
    days = {t: e.get("air_date") for t, e in episodes.items()}
    names: Dict[int, str] = {}
    if str(order_id).startswith(pn.TVDB_PREFIX):
        tvdb, kind = clients["tvdb"], str(order_id)[len(pn.TVDB_PREFIX):]
        about = next((o for o in tvdb.season_orders(tvdb_id) if o["type"] == kind), None)
        got = pn.build_tvdb(about, tvdb.order_episodes(tvdb_id, kind), tvdb.order_episodes(tvdb_id, "official"),
                            {t: (d, None) for t, d in days.items()}) if about else None
    else:
        group = clients["tmdb"].episode_group(order_id)
        got = pn.build(group)
        names = pn.season_names(group)
    if not got:
        return None
    listed: Dict[Number, Number] = {}
    for os, oe, ts, te in got["map"]:
        if (ts, te) in episodes:
            listed.setdefault((ts, te), (os, oe))
    if not any(t[0] > 0 for t in listed):
        return None
    rows = number(listed, days, release_numbers(db, clients, tvdb_id, days))
    return Order(str(order_id), got["name"], rows, names, int(tmdb_id), read_at=_now())


def library_to_tmdb(library: Dict[Number, Any], episodes: Dict[Number, Any]) -> Dict[Number, Number]:
    """{library number: tmdb number} for a show in its usual order. both sides
    are {number: air date}.

    the library mostly has TMDB's numbers, but a server that follows TVDB, or
    an anime split into its seasons, has others: the day an episode aired
    says which it is. one without a day is taken by its number, unless its
    season is plainly cut another way."""
    from core.video.numbering import align
    out: Dict[Number, Number] = {}
    for special in (False, True):
        ours = {k: _day(d) for k, d in library.items() if (k[0] == 0) == special}
        theirs = {k: _day(d) for k, d in episodes.items() if (k[0] == 0) == special}
        same = {k for k, day in ours.items() if k in theirs and day and theirs[k] == day}
        out.update({k: k for k in same})
        left = [(k, d) for k, d in ours.items() if k not in same]
        pairs = align(left, [(k, d) for k, d in theirs.items() if k not in same])
        moved = {k for k, t in pairs.items() if k != t and ours[k] and theirs[t]}
        out.update({k: t for k, t in pairs.items() if k == t or k in moved})
        used, cut = set(out.values()), {s for s, _e in moved}
        for k, _d in left:
            if k not in out and k in theirs and k not in used and k[0] not in cut:
                out[k] = k
                used.add(k)
    return out


# ── what the rest of the video side asks ─────────────────────────────────────

def file_under(order: Order, season: int, episodes: Sequence[dict], *,
               by: str = "tmdb") -> Dict[int, List[dict]]:
    """one season's episodes as TMDB (``by="tmdb"``) or a release catalogue
    (``by="release"``) numbers them, under the library's numbers: {season:
    episodes}. one the order has no place for is left out"""
    where = order.here if by == "tmdb" else order.from_release
    out: Dict[int, List[dict]] = {}
    for e in episodes or []:
        at = where((season, e.get("episode_number")))
        if at:
            out.setdefault(at[0], []).append(dict(e, season_number=at[0], episode_number=at[1]))
    return out


def tmdb_number(db: Any, tmdb_id: Any, season: Any, episode: Any) -> Number:
    """what to ask TMDB for: an episode's number there. the number given for a
    show in its usual order, or one the order doesn't have"""
    order = current(db, tmdb_id)
    return (order.tmdb((season, episode)) if order else None) or (season, episode)


def release_absolute(db: Any, tmdb_id: Any, season: Any, episode: Any) -> Optional[int]:
    """the number a release counts the episode by, for a show in another
    order. None says to count as usual"""
    order = current(db, tmdb_id)
    return order.absolute((season, episode)) if order else None


def release_season(db: Any, tmdb_id: Any, season: Any) -> Optional[List[int]]:
    """the seasons a season's episodes are released in, for a show in another
    order. None for the usual one"""
    order = current(db, tmdb_id)
    if not order:
        return None
    return sorted({r.release[0] for r in order.season(season)}) or None


def still_follows(order: Order, episodes: Iterable[Tuple[Any, Any]]) -> bool:
    """whether a show the media server just listed is really numbered by its
    order: [(number, air date)]. one taken out of the library and added again
    months later comes back in its usual numbers."""
    days = {r.tmdb: r.day for r in order.rows}
    order_says = tmdb_says = 0
    for at, day in episodes:
        at, day = _num(at), _day(day)
        if not at or not day:
            continue
        row = order._by_here.get(at)
        here, there = bool(row) and row.day == day, days.get(at) == day
        order_says += here and not there
        tmdb_says += there and not here
    return bool(order_says) or not tmdb_says


def extend(db: Any, order: Order, fetched: Dict[int, Any], tvdb_id: Any = None) -> Order:
    """the order with the episodes TMDB has gained since it was read.
    ``fetched`` is {tmdb season: {"episodes": [...]}}.

    nothing that has a number gets another one here: files would have to move,
    and only you start that. when the order itself has changed the sheet says
    so (``newer``)."""
    days = {(int(s), int(e["episode_number"])): e.get("air_date") for s, data in (fetched or {}).items()
            for e in (data or {}).get("episodes") or [] if e.get("episode_number") is not None}
    new = {t: d for t, d in days.items() if order.here(t) is None}
    late = [r for r in order.rows if not r.listed and r.tmdb[0] > 0]
    if not new and not late:
        return order
    fresh, due = None, True
    try:
        read_at = _dt.datetime.strptime(str(order.read_at), "%Y-%m-%d %H:%M:%S")
        due = (_dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None) - read_at
               > (REREAD_NEW if new else REREAD_LATE))
    except ValueError:
        pass
    if due:
        try:
            fresh = read(db, order.tmdb_id, tvdb_id, order.id)
        except Exception:   # noqa: BLE001 - asked again tomorrow
            logger.info("season order %s of %s couldn't be read again", order.id, order.tmdb_id, exc_info=True)
    if not new and fresh is None:
        return order
    listed = {r.tmdb: r.here for r in order.rows}
    release = {r.tmdb: r.release for r in order.rows}
    if fresh:
        taken = set(listed.values())
        for r in fresh.rows:
            if r.tmdb not in listed and r.listed and r.here not in taken:
                listed[r.tmdb] = r.here
            release.setdefault(r.tmdb, r.release)
    was = {r.tmdb: r for r in order.rows}
    there = {r.tmdb for r in fresh.rows if r.listed} if fresh else set()
    all_days = {**{r.tmdb: r.day for r in order.rows}, **days}
    rows = [r._replace(listed=was[r.tmdb].listed if r.tmdb in was else r.tmdb in there)
            for r in number(listed, all_days, release)]
    newer = order.newer
    if fresh:
        now = {r.tmdb: r.here for r in rows}
        newer = any(r.listed and now.get(r.tmdb) != r.here for r in fresh.rows)
    out = Order(order.id, order.name, rows, order.seasons, order.tmdb_id, before=order.before, run=order.run,
                read_at=_now() if fresh else order.read_at, newer=newer)
    conn = db._get_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        kept = conn.execute("SELECT * FROM show_season_orders WHERE tmdb_id=?", (int(order.tmdb_id),)).fetchone()
        now = _from_db(kept) if kept else None
        if not now or now.run or (now.id, now.rows) != (order.id, order.rows):
            # changed by hand while TMDB was asked: that one counts
            conn.rollback()
            return order
        save(conn, out)
        conn.commit()
    finally:
        conn.close()
    return out


def sync_episodes(db: Any, show_id: int, order: Order, fetched: Dict[int, Any], tvdb_id: Any = None) -> Optional[Dict[Number, dict]]:
    """write a show's TMDB seasons into the library under its order's numbers,
    and what each is released as. {here: episode} as written, the shape
    settle_episodes takes. None when the order was changed meanwhile."""
    order = extend(db, order, fetched, tvdb_id)
    if not still(db, show_id, order):
        return None
    whole = {n: {r.tmdb for r in order.season(n)} for n in {r.here[0] for r in order.rows}}
    listed: Dict[Number, dict] = {}
    for snum, data in sorted((fetched or {}).items()):
        eps = (data or {}).get("episodes") or []
        theirs = {(int(snum), int(e["episode_number"])) for e in eps if e.get("episode_number") is not None}
        for gnum, group in file_under(order, int(snum), eps).items():
            # TMDB's words and poster are for its own season: only when the
            # order has just the same episodes in this one
            own = bool(theirs) and whole.get(gnum) == theirs
            db.backfill_episodes(show_id, gnum, group, data.get("overview") if own else None,
                                 data.get("poster_url") if own else None, overwrite_air_date=True)
            listed.update({(gnum, int(e["episode_number"])): e for e in group})
    note_releases(db, show_id, order)
    return listed


def note_releases(db: Any, show_id: int, order: Order) -> None:
    """write down what each episode is released as: search and subtitles ask
    for that number (episode_scene_numbers, as a split anime season has)"""
    by_season: Dict[int, Dict[int, Number]] = {}
    for r in order.rows:
        seen = by_season.setdefault(r.here[0], {})
        if r.release != r.here:
            seen[r.here[1]] = r.release
    for season, moved in by_season.items():
        db.set_scene_numbers(show_id, season, moved)
