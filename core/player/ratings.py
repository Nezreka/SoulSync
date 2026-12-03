"""your rating: half stars, 0.5 to 5, one per profile per title.

kept as a whole number of half stars (1-10) so nothing ever rounds twice.

where it lives:

  * songs and albums: the music apps' own table (subsonic_ratings in the
    music db, core/subsonic/store.py). a music app's 4 stars and the
    player's 4 stars are the same row, so there's one rating whichever app
    set it. ``rating`` there stays whole stars for the music apps (3.5 shows
    as 4 in them), ``rating10`` keeps the half
  * everything else: player_ratings in player.db

who may see a title is the caller's call (api/player_reviews.py), the same
rules as comments. the guest never gets here.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any, Deque, Dict, Iterable, List, Optional, Tuple

TABLE = "player_ratings"
KINDS = ("movie", "show", "season", "episode", "album", "track", "audiobook", "podcast_episode", "youtube")
# the player's kind -> the music apps' kind
MUSIC = {"album": "al", "track": "tr"}
MUSIC_BACK = {v: k for k, v in MUSIC.items()}

# a person can rate a lot in a sitting (going down a list), not thousands
PER_HOUR = 600

_ready: set = set()
_music_ready: set = set()
_recent: Dict[int, Deque[float]] = {}
_recent_lock = threading.Lock()


class RatingError(ValueError):
    pass


def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {TABLE} (
                profile_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                rating10 INTEGER NOT NULL,
                rated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, item_type, item_id)
            )""")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_item ON {TABLE} (item_type, item_id)")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_when ON {TABLE} (profile_id, rated_at)")
        conn.commit()
    _ready.add(key)


def _ensure_music(mdb: Any) -> None:
    key = str(getattr(mdb, "database_path", id(mdb)))
    if key in _music_ready:
        return
    from core.subsonic import store as S
    with mdb._get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS subsonic_ratings (
                profile_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                item_id INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                rated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (profile_id, kind, item_id)
            )""")
        S.ensure_half_stars(cur)
        conn.commit()
    _music_ready.add(key)


# ── values ───────────────────────────────────────────────────────────────

def kind_of(item_type: Any, item_id: Any) -> Tuple[str, str]:
    kind = str(item_type or "")
    ident = str(item_id or "").strip()[:200]
    if kind not in KINDS or not ident:
        raise RatingError("that isn't something you can rate")
    if kind in MUSIC and not ident.isdigit():
        raise RatingError("that isn't something you can rate")
    return kind, ident


def to_half(stars: Any) -> int:
    """0.5-5 stars in half steps -> 1-10. 0 or None: 0 (clear)"""
    if stars is None:
        return 0
    if isinstance(stars, bool) or not isinstance(stars, (int, float)) or stars != stars:
        raise RatingError("a rating is a number of stars, 0.5 to 5")
    if stars == 0:
        return 0
    half = stars * 2
    if half != int(half) or not 1 <= half <= 10:
        raise RatingError("a rating is 0.5 to 5 stars, in half stars")
    return int(half)


def to_stars(half: Any) -> Optional[float]:
    try:
        n = int(half)
    except (TypeError, ValueError):
        return None
    return n / 2 if 1 <= n <= 10 else None


def whole_stars(half: int) -> int:
    """what a music app shows: half stars round up (3.5 -> 4)"""
    return max(1, min(5, (int(half) + 1) // 2))


# ── the limit ────────────────────────────────────────────────────────────

def _allow(profile_id: int, now: float) -> bool:
    with _recent_lock:
        q = _recent.setdefault(int(profile_id), deque())
        while q and q[0] < now - 3600:
            q.popleft()
        if len(q) >= PER_HOUR:
            return False
        q.append(now)
        return True


def reset_limits() -> None:
    with _recent_lock:
        _recent.clear()


# ── one rating ───────────────────────────────────────────────────────────

def set_rating(db: Any, mdb: Any, profile_id: int, item_type: Any, item_id: Any, stars: Any, *,
               now: Optional[float] = None) -> Optional[float]:
    """set (or with 0/None clear) a profile's rating; returns the stars now"""
    kind, ident = kind_of(item_type, item_id)
    half = to_half(stars)
    t = time.time() if now is None else now
    if not _allow(profile_id, t):
        raise RatingError("that's a lot of rating for one hour. take a break and come back")
    if kind in MUSIC:
        _ensure_music(mdb)
        with mdb._get_connection() as conn:
            if half == 0:
                conn.execute("DELETE FROM subsonic_ratings WHERE profile_id = ? AND kind = ? AND item_id = ?",
                             (int(profile_id), MUSIC[kind], int(ident)))
            else:
                conn.execute(
                    "INSERT OR REPLACE INTO subsonic_ratings (profile_id, kind, item_id, rating, rating10, rated_at) "
                    "VALUES (?, ?, ?, ?, ?, datetime(?, 'unixepoch'))",
                    (int(profile_id), MUSIC[kind], int(ident), whole_stars(half), half, t))
            conn.commit()
        return to_stars(half)
    ensure_schema(db)
    with db._get_connection() as conn:
        if half == 0:
            conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
                         (int(profile_id), kind, ident))
        else:
            conn.execute(
                f"INSERT INTO {TABLE} (profile_id, item_type, item_id, rating10, rated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(profile_id, item_type, item_id) DO UPDATE SET rating10 = excluded.rating10, "
                "rated_at = excluded.rated_at", (int(profile_id), kind, ident, half, t))
        conn.commit()
    return to_stars(half)


_HALF = "COALESCE(rating10, rating * 2)"


def mine(db: Any, mdb: Any, profile_id: int, item_type: Any, item_ids: Iterable[Any]) -> Dict[str, float]:
    """{item id: stars} for the ones this profile rated"""
    kind = str(item_type or "")
    if kind not in KINDS:
        raise RatingError("that isn't something you can rate")
    ids = list(dict.fromkeys(str(i).strip() for i in item_ids if str(i).strip()))[:2000]
    if not ids:
        return {}
    out: Dict[str, float] = {}
    if kind in MUSIC:
        nums = [int(i) for i in ids if i.isdigit()]
        if not nums:
            return {}
        _ensure_music(mdb)
        with mdb._get_connection() as conn:
            for i in range(0, len(nums), 500):
                chunk = nums[i:i + 500]
                for iid, half in conn.execute(
                        f"SELECT item_id, {_HALF} FROM subsonic_ratings WHERE profile_id = ? AND kind = ? "
                        "AND item_id IN (%s)" % ",".join("?" for _ in chunk),
                        [int(profile_id), MUSIC[kind], *chunk]).fetchall():
                    s = to_stars(half)
                    if s:
                        out[str(iid)] = s
        return out
    ensure_schema(db)
    with db._get_connection() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            for iid, half in conn.execute(
                    f"SELECT item_id, rating10 FROM {TABLE} WHERE profile_id = ? AND item_type = ? "
                    "AND item_id IN (%s)" % ",".join("?" for _ in chunk), [int(profile_id), kind, *chunk]).fetchall():
                s = to_stars(half)
                if s:
                    out[str(iid)] = s
    return out


def get_rating(db: Any, mdb: Any, profile_id: int, item_type: Any, item_id: Any) -> Optional[float]:
    kind, ident = kind_of(item_type, item_id)
    return mine(db, mdb, profile_id, kind, [ident]).get(ident)


# ── the server's score ───────────────────────────────────────────────────

def _rows_for(db: Any, mdb: Any, kind: str, ids: List[str]) -> List[Tuple[str, int, int]]:
    """(item id, profile id, half stars) for every rating of these titles"""
    rows: List[Tuple[str, int, int]] = []
    if kind in MUSIC:
        nums = [int(i) for i in ids if i.isdigit()]
        if not nums:
            return rows
        _ensure_music(mdb)
        with mdb._get_connection() as conn:
            for i in range(0, len(nums), 500):
                chunk = nums[i:i + 500]
                rows += [(str(a), int(b), int(c)) for a, b, c in conn.execute(
                    f"SELECT item_id, profile_id, {_HALF} FROM subsonic_ratings WHERE kind = ? "
                    "AND item_id IN (%s)" % ",".join("?" for _ in chunk), [MUSIC[kind], *chunk]).fetchall()
                    if c is not None]
        return rows
    ensure_schema(db)
    with db._get_connection() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            rows += [(str(a), int(b), int(c)) for a, b, c in conn.execute(
                f"SELECT item_id, profile_id, rating10 FROM {TABLE} WHERE item_type = ? "
                "AND item_id IN (%s)" % ",".join("?" for _ in chunk), [kind, *chunk]).fetchall()]
    return rows


def _summary(halves: List[int]) -> Dict[str, Any]:
    dist = {str(h / 2).rstrip("0").rstrip("."): 0 for h in range(1, 11)}
    for h in halves:
        if 1 <= h <= 10:
            dist[str(h / 2).rstrip("0").rstrip(".")] += 1
    count = sum(dist.values())
    total = sum(h for h in halves if 1 <= h <= 10)
    return {"average": round(total / count / 2, 2) if count else None, "count": count,
            "distribution": dist}


def summary(db: Any, mdb: Any, item_type: Any, item_id: Any, *,
            skip: Iterable[int] = ()) -> Dict[str, Any]:
    """the server's score for a title: average stars, how many, and how
    many gave each half star. ``skip``: profiles left out (the guest)"""
    kind, ident = kind_of(item_type, item_id)
    leave = {int(p) for p in skip}
    return _summary([h for _i, p, h in _rows_for(db, mdb, kind, [ident]) if p not in leave])


def averages(db: Any, mdb: Any, item_type: Any, item_ids: Iterable[Any], *,
             skip: Iterable[int] = ()) -> Dict[str, Dict[str, Any]]:
    """{item id: {average, count}} for the rated ones, for sorting a library"""
    kind = str(item_type or "")
    if kind not in KINDS:
        raise RatingError("that isn't something you can rate")
    ids = list(dict.fromkeys(str(i).strip() for i in item_ids if str(i).strip()))[:5000]
    leave = {int(p) for p in skip}
    got: Dict[str, List[int]] = {}
    for iid, pid, half in _rows_for(db, mdb, kind, ids):
        if pid not in leave:
            got.setdefault(iid, []).append(half)
    return {i: {"average": round(sum(h) / len(h) / 2, 2), "count": len(h)} for i, h in got.items()}


# ── yours, all of them ───────────────────────────────────────────────────

def list_mine(db: Any, mdb: Any, profile_id: int, *, kind: Optional[str] = None,
              sort: str = "recent", limit: int = 200, offset: int = 0) -> Dict[str, Any]:
    """every rating of this profile, newest first (sort=recent) or highest
    first (sort=rating), for the Your ratings page"""
    if kind not in (None, "") and kind not in KINDS:
        raise RatingError("that isn't something you can rate")
    if sort not in ("recent", "rating", "lowest"):
        raise RatingError("sort is recent, rating or lowest")
    rows: List[Dict[str, Any]] = []
    if kind in (None, "") or kind not in MUSIC:
        ensure_schema(db)
        sql = f"SELECT item_type, item_id, rating10, rated_at FROM {TABLE} WHERE profile_id = ?"
        args: list = [int(profile_id)]
        if kind:
            sql += " AND item_type = ?"
            args.append(kind)
        with db._get_connection() as conn:
            rows += [{"item_type": a, "item_id": str(b), "rating": to_stars(c), "rated_at": float(d or 0)}
                     for a, b, c, d in conn.execute(sql, args).fetchall()]
    if kind in (None, "") or kind in MUSIC:
        try:
            _ensure_music(mdb)
            sql = (f"SELECT kind, item_id, {_HALF}, CAST(strftime('%s', rated_at) AS REAL) FROM subsonic_ratings "
                   "WHERE profile_id = ? AND kind IN ('al', 'tr')")
            args = [int(profile_id)]
            if kind:
                sql += " AND kind = ?"
                args.append(MUSIC[kind])
            with mdb._get_connection() as conn:
                rows += [{"item_type": MUSIC_BACK[a], "item_id": str(b), "rating": to_stars(c),
                          "rated_at": float(d or 0)} for a, b, c, d in conn.execute(sql, args).fetchall()]
        except Exception:  # noqa: BLE001 - the music side unreadable: the rest still lists
            import logging
            logging.getLogger("player.ratings").debug("music ratings unreadable", exc_info=True)
    rows = [r for r in rows if r["rating"]]
    if sort == "rating":
        rows.sort(key=lambda r: (-r["rating"], -r["rated_at"]))
    elif sort == "lowest":
        rows.sort(key=lambda r: (r["rating"], -r["rated_at"]))
    else:
        rows.sort(key=lambda r: -r["rated_at"])
    counts: Dict[str, int] = {}
    for r in rows:
        counts[r["item_type"]] = counts.get(r["item_type"], 0) + 1
    lim = max(1, min(int(limit), 500))
    off = max(0, int(offset))
    return {"total": len(rows), "counts": counts, "ratings": rows[off:off + lim]}


def forget_profile(db: Any, profile_id: int) -> None:
    """player.db's side; the music side goes with the music db's own sweep"""
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ?", (int(profile_id),))
        conn.commit()


__all__ = ["KINDS", "MUSIC", "PER_HOUR", "RatingError", "averages", "ensure_schema", "forget_profile",
           "get_rating", "kind_of", "list_mine", "mine", "reset_limits", "set_rating", "summary",
           "to_half", "to_stars", "whole_stars"]
