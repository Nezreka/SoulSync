"""where each profile is in each thing it plays, for the /player app.

one row per (profile, item type, item id). item_type is a plain string
('track', 'episode', 'movie', 'audiobook', 'podcast_episode', 'youtube', ...)
so a new kind of thing plugs in without a schema change. item_id is text for
the same reason: some ids are ints, some are asins or youtube ids.

the table has a profile_id column on purpose: deleting a profile sweeps every
table that has one (MusicDatabase.delete_profile), so a gone profile's
positions go with it.

meta is a small display snapshot the player hands in (title, art, where the
card links to) so the continue rails can draw a card without a lookup per
type. artwork must be a source url: /api/image-cache links expire and are
dropped here rather than stored.
"""

from __future__ import annotations

import json
import math
import re
import time
from typing import Any, Dict, Iterable, List, Optional

TABLE = "watch_progress"

ITEM_TYPE_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
ITEM_ID_MAX = 200
# ten days. nothing anyone plays is longer, and it keeps junk numbers out
SECONDS_MAX = 864000.0
CONTINUE_DEFAULT = 50
CONTINUE_MAX = 100

META_KEYS = ("title", "subtitle", "artwork", "backdrop", "href", "parent_id", "parent_title")
META_VALUE_MAX = 500

_ready: set = set()


class ProgressError(ValueError):
    """a request the store won't take. the message is safe to show."""


# ── validation ───────────────────────────────────────────────────────────

def clean_item_type(value: Any) -> str:
    text = str(value or "").strip().lower()
    if not ITEM_TYPE_RE.match(text):
        raise ProgressError("item_type must be a short lowercase name like 'movie' or 'track'")
    return text


def clean_item_id(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        raise ProgressError("item_id is required")
    text = str(value).strip()
    if not text:
        raise ProgressError("item_id is required")
    if len(text) > ITEM_ID_MAX:
        raise ProgressError("item_id is too long")
    return text


def clean_seconds(value: Any, name: str, *, allow_none: bool = False) -> Optional[float]:
    if value is None or value == "":
        if allow_none:
            return None
        raise ProgressError(f"{name} is required")
    if isinstance(value, bool):
        raise ProgressError(f"{name} must be a number of seconds")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ProgressError(f"{name} must be a number of seconds") from None
    if not math.isfinite(number) or number < 0:
        raise ProgressError(f"{name} must be zero or more seconds")
    return min(number, SECONDS_MAX)


def clean_meta(value: Any) -> Optional[Dict[str, str]]:
    """keep the known display keys as short strings. image-cache links
    expire, so an artwork or backdrop pointing at one is dropped."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ProgressError("meta must be an object")
    out: Dict[str, str] = {}
    for key in META_KEYS:
        raw = value.get(key)
        if raw is None or isinstance(raw, (dict, list, bool)):
            continue
        text = str(raw).strip()[:META_VALUE_MAX]
        if not text:
            continue
        if key in ("artwork", "backdrop") and (
            "/api/image-cache" in text or text.lower().startswith(("file://", "content://"))
        ):
            continue
        out[key] = text
    return out or None


# a youtube video is watched this far in, the players' own mark for a movie
# or episode (WATCHED_AT in the web engine, 92% in the app). its watched state
# lives only here, so a save past the mark must not reopen it
VIDEO_WATCHED_AT = 0.92
WATCHED_AT_TYPES = frozenset({"youtube"})


def is_effectively_finished(position: float, duration: Optional[float],
                            item_type: Optional[str] = None) -> bool:
    """close enough to the end to count as done: the last 5%, but never more
    than five minutes of it (a 20 hour book isn't done an hour early).
    youtube goes by the players' 92% mark instead."""
    if not duration or duration <= 0:
        return False
    if item_type in WATCHED_AT_TYPES and position >= duration * VIDEO_WATCHED_AT:
        return True
    tail = min(duration * 0.05, 300.0)
    return position >= duration - tail


# ── schema ───────────────────────────────────────────────────────────────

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
                position_seconds REAL NOT NULL DEFAULT 0,
                duration_seconds REAL,
                finished INTEGER NOT NULL DEFAULT 0,
                meta_json TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY (profile_id, item_type, item_id)
            )""")
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{TABLE}_continue "
            f"ON {TABLE} (profile_id, finished, updated_at DESC)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS player_continue_dismissals (
                profile_id INTEGER NOT NULL,
                item_type TEXT NOT NULL,
                item_id TEXT NOT NULL,
                dismissed_at REAL NOT NULL,
                PRIMARY KEY (profile_id, item_type, item_id)
            )""")
        # left open at their very end by save() before it had the last word
        conn.execute(
            f"UPDATE {TABLE} SET finished = 1 WHERE finished = 0 AND duration_seconds > 0 "
            "AND position_seconds >= duration_seconds - MIN(duration_seconds * 0.05, 300.0)")
        conn.commit()
    _ready.add(key)


# ── rows ─────────────────────────────────────────────────────────────────

def _iso(epoch: Optional[float]) -> Optional[str]:
    if epoch is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + "Z"


def row_to_dict(row: Any) -> Dict[str, Any]:
    meta = None
    if row["meta_json"]:
        try:
            meta = json.loads(row["meta_json"])
        except (TypeError, ValueError):
            meta = None
    return {
        "item_type": row["item_type"],
        "item_id": row["item_id"],
        "position_seconds": float(row["position_seconds"] or 0),
        "duration_seconds": float(row["duration_seconds"]) if row["duration_seconds"] is not None else None,
        "finished": bool(row["finished"]),
        "meta": meta,
        "updated_at": _iso(row["updated_at"]),
    }


def _select(conn, profile_id: int, item_type: str, item_id: str):
    return conn.execute(
        f"SELECT * FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
        (int(profile_id), item_type, item_id)).fetchone()


def get(db: Any, profile_id: int, item_type: Any, item_id: Any) -> Optional[Dict[str, Any]]:
    item_type, item_id = clean_item_type(item_type), clean_item_id(item_id)
    ensure_schema(db)
    with db._get_connection() as conn:
        row = _select(conn, profile_id, item_type, item_id)
    return row_to_dict(row) if row else None


LOOKUP_MAX = 500


def lookup(db: Any, profile_id: int, item_type: Any, item_ids: Any) -> Dict[str, Dict[str, Any]]:
    """this profile's rows for many items of one type at once (an album's
    tracks, a show's episodes), keyed by item id. unknown ids are left out."""
    item_type = clean_item_type(item_type)
    if not isinstance(item_ids, (list, tuple)):
        raise ProgressError("item_ids must be a list")
    if len(item_ids) > LOOKUP_MAX:
        raise ProgressError(f"at most {LOOKUP_MAX} item_ids at a time")
    ids = sorted({clean_item_id(i) for i in item_ids})
    if not ids:
        return {}
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM {TABLE} WHERE profile_id = ? AND item_type = ? "
            f"AND item_id IN (%s)" % ",".join("?" for _ in ids),
            [int(profile_id), item_type, *ids]).fetchall()
    return {r["item_id"]: row_to_dict(r) for r in rows}


def save(db: Any, profile_id: int, item_type: Any, item_id: Any, position: Any,
         duration: Any = None, *, finished: Optional[bool] = None, meta: Any = None,
         now: Optional[float] = None) -> Dict[str, Any]:
    """upsert this profile's position. finished follows the position, so
    scrubbing back from the end reopens it. a caller can say it's finished
    earlier (at the credits), never that the end isn't: the app and the roku
    sent finished=false all the way through, and a tv switched off in the
    credits left the title in continue watching for good.
    a missing duration or meta keeps what was stored."""
    item_type, item_id = clean_item_type(item_type), clean_item_id(item_id)
    position = clean_seconds(position, "position_seconds")
    duration = clean_seconds(duration, "duration_seconds", allow_none=True)
    meta = clean_meta(meta)
    ensure_schema(db)
    stamp = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        old = _select(conn, profile_id, item_type, item_id)
        if duration is None and old is not None:
            duration = old["duration_seconds"]
        if duration:
            position = min(position, duration)
        done = bool(finished) or is_effectively_finished(position, duration, item_type)
        meta_json = json.dumps(meta) if meta else (old["meta_json"] if old is not None else None)
        conn.execute(
            f"""INSERT INTO {TABLE} (profile_id, item_type, item_id, position_seconds,
                    duration_seconds, finished, meta_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id, item_type, item_id) DO UPDATE SET
                    position_seconds = excluded.position_seconds,
                    duration_seconds = excluded.duration_seconds,
                    finished = excluded.finished,
                    meta_json = excluded.meta_json,
                    updated_at = excluded.updated_at""",
            (int(profile_id), item_type, item_id, position, duration, 1 if done else 0,
             meta_json, stamp))
        conn.commit()
        row = _select(conn, profile_id, item_type, item_id)
    return row_to_dict(row)


def finish(db: Any, profile_id: int, item_type: Any, item_id: Any, duration: Any = None,
           *, meta: Any = None, now: Optional[float] = None) -> Dict[str, Any]:
    """mark it played through. the position goes to the end when the length
    is known, so the next play starts over instead of in the credits."""
    item_type, item_id = clean_item_type(item_type), clean_item_id(item_id)
    duration = clean_seconds(duration, "duration_seconds", allow_none=True)
    ensure_schema(db)
    if duration is None:
        with db._get_connection() as conn:
            old = _select(conn, profile_id, item_type, item_id)
        if old is not None and old["duration_seconds"] is not None:
            duration = float(old["duration_seconds"])
    return save(db, profile_id, item_type, item_id, duration or 0, duration,
                finished=True, meta=meta, now=now)


def dismiss(db: Any, profile_id: int, item_type: Any, item_id: Any, *, show_id: Any = None) -> None:
    """Hide this profile's card without deleting the resume point or marking it watched.
    a show has one card, so its episode takes the show along (``show_id``): the
    episode before it would only take its place."""
    kind, iid = clean_item_type(item_type), clean_item_id(item_id)
    ensure_schema(db)
    gone = [(kind, iid)] + ([("show", clean_item_id(show_id))] if show_id else [])
    stamp = time.time()
    with db._get_connection() as conn:
        conn.executemany("""
            INSERT INTO player_continue_dismissals (profile_id, item_type, item_id, dismissed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(profile_id, item_type, item_id) DO UPDATE SET dismissed_at = excluded.dismissed_at
            """, [(int(profile_id), k, i, stamp) for k, i in gone])
        conn.commit()


def shows_of(conn: Any, episode_ids: Iterable[Any]) -> Dict[str, tuple]:
    """episode id -> (show id, show title), as the video library has them."""
    ids = [int(i) for i in episode_ids if str(i).isdigit()][:LOOKUP_MAX]
    if not ids:
        return {}
    return {str(r[0]): (str(r[1]), r[2] or "") for r in conn.execute(
        "SELECT e.id, e.show_id, s.title FROM episodes e JOIN shows s ON s.id = e.show_id "
        f"WHERE e.id IN ({','.join('?' * len(ids))})", ids)}


def show_of(video_db: Any, episode_id: Any) -> Optional[str]:
    try:
        with video_db._get_connection() as conn:
            return shows_of(conn, [episode_id]).get(str(episode_id), (None, ""))[0]
    except Exception:  # noqa: BLE001 - the episode's own card goes in any case
        return None


def dismissed_at(db: Any, profile_id: int) -> Dict[tuple, float]:
    ensure_schema(db)
    with db._get_connection() as conn:
        return {(kind, iid): stamp for kind, iid, stamp in conn.execute(
            "SELECT item_type, item_id, dismissed_at FROM player_continue_dismissals "
            "WHERE profile_id = ? AND item_type IN ('movie', 'episode', 'show')", (int(profile_id),))}


def visible_server_cards(items, dismissed):
    """Dashboard show cards use the playable episode id, just like the player rail."""
    def gone(row):
        show = row.get("kind") == "show"
        keys = [("episode" if show else row.get("kind"), str(row.get("id")))]
        if show and row.get("show_id"):
            keys.append(("show", str(row["show_id"])))
        return any(_hidden(dismissed, key, row.get("last_viewed_at")) for key in keys)
    return [row for row in items if not gone(row)]


def _hidden(dismissed, key, viewed_at):
    return key in dismissed and _parse_ts(viewed_at) <= dismissed[key]


def remove(db: Any, profile_id: int, item_type: Any, item_id: Any) -> bool:
    item_type, item_id = clean_item_type(item_type), clean_item_id(item_id)
    ensure_schema(db)
    with db._get_connection() as conn:
        cur = conn.execute(
            f"DELETE FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
            (int(profile_id), item_type, item_id))
        conn.commit()
        return bool(cur.rowcount)


def mark_many(db: Any, profile_id: int, item_type: Any, item_ids: Iterable[Any],
              watched: bool, *, now: Optional[float] = None) -> int:
    """mark a whole channel or year watched (or not) in one transaction.
    watched works like finish() on each: the place goes to the end when the
    length is known, the length and meta stay. unwatched drops the row like
    remove(), so the video starts over. returns how many ids it took."""
    item_type = clean_item_type(item_type)
    ids = list(dict.fromkeys(clean_item_id(i) for i in item_ids))
    if not ids:
        return 0
    ensure_schema(db)
    stamp = time.time() if now is None else float(now)
    with db._get_connection() as conn:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            if watched:
                conn.executemany(
                    f"""INSERT INTO {TABLE} (profile_id, item_type, item_id, position_seconds,
                            duration_seconds, finished, meta_json, updated_at)
                        VALUES (?, ?, ?, 0, NULL, 1, NULL, ?)
                        ON CONFLICT(profile_id, item_type, item_id) DO UPDATE SET
                            position_seconds = COALESCE({TABLE}.duration_seconds, 0),
                            finished = 1,
                            updated_at = excluded.updated_at""",
                    [(int(profile_id), item_type, i, stamp) for i in chunk])
            else:
                conn.execute(
                    f"DELETE FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id IN (%s)"
                    % ",".join("?" for _ in chunk),
                    [int(profile_id), item_type, *chunk])
        conn.commit()
    return len(ids)


def finished_ids(db: Any, profile_id: int, item_type: Any) -> List[str]:
    """Return all item_ids marked finished=1 for this profile and item_type."""
    item_type = clean_item_type(item_type)
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_id FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND finished = 1",
            (int(profile_id), item_type),
        ).fetchall()
    return [str(r[0]) for r in rows]


def positions(db: Any, profile_id: Optional[int], item_type: str,
              item_ids: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """item id -> {position_seconds, duration_seconds, finished} for every id
    this profile has a row for. no cap like lookup: a channel page asks about
    every video it lists, so it reads 500 ids a query."""
    if profile_id is None:
        return {}
    ids = [str(i) for i in dict.fromkeys(item_ids) if i not in (None, "")]
    if not ids:
        return {}
    ensure_schema(db)
    out: Dict[str, Dict[str, Any]] = {}
    with db._get_connection() as conn:
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for r in conn.execute(
                    f"SELECT item_id, position_seconds, duration_seconds, finished FROM {TABLE} "
                    f"WHERE profile_id = ? AND item_type = ? AND item_id IN (%s)"
                    % ",".join("?" for _ in chunk),
                    [int(profile_id), item_type, *chunk]):
                out[str(r[0])] = {"position_seconds": float(r[1] or 0),
                                  "duration_seconds": r[2], "finished": bool(r[3])}
    return out


def clamp_limit(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return CONTINUE_DEFAULT
    return max(1, min(number, CONTINUE_MAX))


def continue_list(db: Any, profile_id: int, item_types: Optional[List[str]] = None,
                  limit: Any = CONTINUE_DEFAULT) -> List[Dict[str, Any]]:
    """started and not finished, most recently touched first."""
    types = [clean_item_type(t) for t in (item_types or []) if str(t or "").strip()]
    ensure_schema(db)
    sql = (f"SELECT * FROM {TABLE} WHERE profile_id = ? AND finished = 0 "
           f"AND position_seconds > 0 AND NOT EXISTS (SELECT 1 FROM player_continue_dismissals d "
           f"WHERE d.profile_id = {TABLE}.profile_id AND d.item_type = {TABLE}.item_type "
           f"AND d.item_id = {TABLE}.item_id AND d.dismissed_at >= {TABLE}.updated_at)")
    params: List[Any] = [int(profile_id)]
    if types:
        sql += " AND item_type IN (%s)" % ",".join("?" for _ in types)
        params.extend(types)
    else:
        # a friend's server's titles (f3_movie: core/friends/place.py) are on
        # that friend's rail, never on this server's
        sql += " AND item_type NOT GLOB 'f[0-9]*_*'"
    sql += " ORDER BY updated_at DESC LIMIT ?"
    params.append(clamp_limit(limit))
    with db._get_connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(r) for r in rows]


def _parse_ts(raw: Any) -> float:
    """Parse an ISO / SQLite UTC timestamp string into unix epoch seconds."""
    if not raw:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    if not text:
        return 0.0
    try:
        from datetime import datetime, timezone
        clean = text.replace(" ", "T")
        if clean.endswith("Z"):
            clean = clean[:-1] + "+00:00"
        dt = datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return 0.0


def finished_at(db: Any, profile_id: int) -> Dict[tuple, float]:
    """(item_type, item_id) -> updated_at of every movie and episode this
    profile finished in the player, for merge_media_server_continue."""
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id, updated_at FROM {TABLE} WHERE profile_id = ? "
            "AND finished = 1 AND item_type IN ('movie', 'episode')",
            (int(profile_id),),
        ).fetchall()
    return {(str(r[0]), str(r[1])): float(r[2] or 0.0) for r in rows}


def merge_media_server_continue(
    items: List[Dict[str, Any]],
    video_db: Any,
    watcher_rows: Optional[int],
    item_types: Optional[List[str]] = None,
    limit: Any = CONTINUE_DEFAULT,
    finished_here: Optional[Dict[tuple, float]] = None,
    dismissed: Optional[Dict[tuple, float]] = None,
) -> List[Dict[str, Any]]:
    """Merge Plex/Jellyfin in-progress movies and episodes (view_offset_ms > 0)
    into SoulSync's Continue Watching rail, and drop local rows that were
    finished on Plex/Jellyfin more recently.

    ``finished_here`` ((item_type, item_id) -> when it was finished in the
    player, from finished_at()): a server resume point older than that is not
    brought back. a watched mark the server never took (or a later sync undid)
    kept pulling a finished episode back into the rail."""
    finished_here = finished_here or {}
    dismissed = dismissed or {}
    cap = clamp_limit(limit)
    if video_db is None:
        return items[:cap]
    types = {clean_item_type(t) for t in (item_types or []) if str(t or "").strip()}
    want_movies = (not types) or ("movie" in types)
    want_episodes = (not types) or ("episode" in types)
    if not want_movies and not want_episodes:
        return items[:cap]

    merged: Dict[tuple, tuple] = {}
    for row in items:
        # Ignore <15s accidental opens on movies/episodes/youtube so brief test taps
        # never crowd out real Plex/SoulSync Continue Watching progress.
        itype = row.get("item_type")
        pos_s = float(row.get("position_seconds") or 0.0)
        if itype in ("movie", "episode", "youtube") and 0.0 < pos_s < 15.0:
            continue
        key = (itype, str(row.get("item_id")))
        merged[key] = (_parse_ts(row.get("updated_at")), row)

    try:
        with video_db._get_connection() as conn:
            # 1. Check if any local movie/episode in Continue Watching was finished on Plex/Jellyfin later
            for key in list(merged.keys()):
                itype, iid = key
                if itype not in ("movie", "episode"):
                    continue
                try:
                    int_id = int(iid)
                except (TypeError, ValueError):
                    continue
                local_ts = merged[key][0]
                if watcher_rows is not None:
                    r = conn.execute(
                        "SELECT play_count, view_offset_ms, last_viewed_at FROM video_watch_state "
                        "WHERE profile_id = ? AND kind = ? AND item_id = ?",
                        (int(watcher_rows), itype, int_id),
                    ).fetchone()
                else:
                    tbl = "movies" if itype == "movie" else "episodes"
                    r = conn.execute(
                        f"SELECT play_count, view_offset_ms, last_viewed_at FROM {tbl} WHERE id = ?",
                        (int_id,),
                    ).fetchone()
                if r:
                    pc = int(r[0] or 0)
                    off = int(r[1] or 0)
                    srv_ts = _parse_ts(r[2])
                    if pc > 0 and off == 0 and srv_ts > local_ts:
                        merged.pop(key, None)

            # the players save an episode's place without its show, and then a show had a
            # card for every episode somebody had looked into
            mine = shows_of(conn, [iid for itype, iid in merged if itype == "episode"])
            for key, (sid, show_title) in ((("episode", e), show) for e, show in mine.items()):
                ts, row = merged[key]
                meta = dict(row.get("meta") or {})
                meta["parent_id"] = sid
                meta.setdefault("parent_title", show_title)
                merged[key] = (ts, {**row, "meta": meta})

            # 2. Pull in-progress movies from Plex/Jellyfin
            if want_movies:
                if watcher_rows is not None:
                    m_rows = conn.execute(
                        """SELECT m.id, m.title, m.year, m.runtime_minutes, m.has_file,
                                  w.view_offset_ms, w.last_viewed_at
                           FROM video_watch_state w
                           JOIN movies m ON m.id = w.item_id
                           WHERE w.profile_id = ? AND w.kind = 'movie'
                             AND w.view_offset_ms > 0 AND m.has_file = 1
                           ORDER BY w.last_viewed_at DESC LIMIT ?""",
                        (int(watcher_rows), cap),
                    ).fetchall()
                else:
                    m_rows = conn.execute(
                        """SELECT id, title, year, runtime_minutes, has_file,
                                  view_offset_ms, last_viewed_at
                           FROM movies
                           WHERE view_offset_ms > 0 AND has_file = 1
                           ORDER BY last_viewed_at DESC LIMIT ?""",
                        (cap,),
                    ).fetchall()
                seen_movie_titles = set()
                for r in m_rows:
                    mid, title, year, runtime_min, _hf, offset_ms, viewed_at = r
                    pos_s = float(offset_ms or 0) / 1000.0
                    dur_s = float(runtime_min * 60) if runtime_min else None
                    if pos_s < 10.0 or is_effectively_finished(pos_s, dur_s):
                        continue
                    # Collapse duplicate 4K/HD copies of the same movie on Plex
                    tkey = (str(title or "").strip().lower(), year)
                    if tkey in seen_movie_titles:
                        continue
                    seen_movie_titles.add(tkey)
                    if _hidden(dismissed, ("movie", str(mid)), viewed_at):
                        continue
                    if finished_here.get(("movie", str(mid)), 0.0) >= _parse_ts(viewed_at):
                        continue
                    srv_ts = _parse_ts(viewed_at)
                    key = ("movie", str(mid))
                    if key in merged and merged[key][0] >= srv_ts:
                        continue
                    merged[key] = (
                        srv_ts,
                        {
                            "item_type": "movie",
                            "item_id": str(mid),
                            "position_seconds": pos_s,
                            "duration_seconds": dur_s,
                            "finished": False,
                            "meta": {
                                "title": title or "Movie",
                                "subtitle": str(year) if year else "",
                                "artwork": f"/api/video/poster/movie/{mid}?w=342",
                                "backdrop": f"/api/video/backdrop/movie/{mid}?w=780",
                                "href": f"/player/movies/{mid}",
                            },
                            "updated_at": _iso(srv_ts) if srv_ts else None,
                        },
                    )

            # 3. Pull in-progress episodes from Plex/Jellyfin
            if want_episodes:
                if watcher_rows is not None:
                    e_rows = conn.execute(
                        """SELECT e.id, e.show_id, s.title, e.season_id, e.season_number,
                                  e.episode_number, e.title, e.runtime_minutes,
                                  se.poster_url IS NOT NULL, w.view_offset_ms, w.last_viewed_at
                           FROM video_watch_state w
                           JOIN episodes e ON e.id = w.item_id
                           JOIN shows s ON s.id = e.show_id
                           LEFT JOIN seasons se ON se.id = e.season_id
                           WHERE w.profile_id = ? AND w.kind = 'episode'
                             AND w.view_offset_ms > 0 AND e.has_file = 1
                           ORDER BY w.last_viewed_at DESC LIMIT ?""",
                        (int(watcher_rows), cap),
                    ).fetchall()
                else:
                    e_rows = conn.execute(
                        """SELECT e.id, e.show_id, s.title, e.season_id, e.season_number,
                                  e.episode_number, e.title, e.runtime_minutes,
                                  se.poster_url IS NOT NULL, e.view_offset_ms, e.last_viewed_at
                           FROM episodes e
                           JOIN shows s ON s.id = e.show_id
                           LEFT JOIN seasons se ON se.id = e.season_id
                           WHERE e.view_offset_ms > 0 AND e.has_file = 1
                           ORDER BY e.last_viewed_at DESC LIMIT ?""",
                        (cap,),
                    ).fetchall()
                for r in e_rows:
                    eid, sid, show_title, season_id, snum, enum, ep_title, runtime_min, has_se_poster, offset_ms, viewed_at = r
                    pos_s = float(offset_ms or 0) / 1000.0
                    dur_s = float(runtime_min * 60) if runtime_min else None
                    if pos_s < 10.0 or is_effectively_finished(pos_s, dur_s):
                        continue
                    srv_ts = _parse_ts(viewed_at)
                    key = ("episode", str(eid))
                    if key in merged and merged[key][0] >= srv_ts:
                        continue
                    if _hidden(dismissed, key, srv_ts) or finished_here.get(key, 0.0) >= srv_ts:
                        continue
                    art = (
                        f"/api/video/poster/season/{season_id}?w=342"
                        if has_se_poster and season_id
                        else f"/api/video/poster/show/{sid}?w=342"
                    )
                    merged[key] = (
                        srv_ts,
                        {
                            "item_type": "episode",
                            "item_id": str(eid),
                            "position_seconds": pos_s,
                            "duration_seconds": dur_s,
                            "finished": False,
                            "meta": {
                                "title": ep_title or f"Episode {enum}",
                                "subtitle": f"{show_title} · S{snum} E{enum}",
                                "artwork": art,
                                "backdrop": f"/api/video/backdrop/show/{sid}?w=780",
                                "href": f"/player/tv/{sid}?season={snum}",
                                "parent_id": str(sid),
                                "parent_title": show_title or "",
                            },
                            "updated_at": _iso(srv_ts) if srv_ts else None,
                        },
                    )

                # 4. Plex-style "On Deck / Next Up": recently finished episode N -> next unwatched owned episode N+1
                #    Use ep_rn = 1 per show BEFORE LIMIT so one show with 50 unwatched episodes never crowds out other shows.
                if watcher_rows is not None:
                    nd_rows = conn.execute(
                        """WITH last_w AS (
                               SELECT e.show_id, e.season_number, e.episode_number, w.last_viewed_at,
                                      ROW_NUMBER() OVER (
                                          PARTITION BY e.show_id
                                          ORDER BY w.last_viewed_at DESC, e.season_number DESC, e.episode_number DESC
                                      ) AS rn
                               FROM video_watch_state w
                               JOIN episodes e ON e.id = w.item_id
                               WHERE w.profile_id = ? AND w.kind = 'episode'
                                 AND w.play_count > 0 AND w.last_viewed_at IS NOT NULL AND e.season_number > 0
                           ),
                           candidates AS (
                               SELECT e2.id, e2.show_id, s.title AS show_title, e2.season_id, e2.season_number,
                                      e2.episode_number, e2.title, e2.runtime_minutes,
                                      se.poster_url IS NOT NULL AS has_se_poster, lw.last_viewed_at,
                                      ROW_NUMBER() OVER (
                                          PARTITION BY e2.show_id
                                          ORDER BY e2.season_number ASC, e2.episode_number ASC
                                      ) AS ep_rn
                               FROM last_w lw
                               JOIN shows s ON s.id = lw.show_id
                               JOIN episodes e2 ON e2.show_id = lw.show_id
                               LEFT JOIN seasons se ON se.id = e2.season_id
                               LEFT JOIN video_watch_state w2
                                   ON w2.profile_id = ? AND w2.kind = 'episode' AND w2.item_id = e2.id
                               WHERE lw.rn = 1 AND e2.has_file = 1 AND e2.season_number > 0
                                 AND COALESCE(w2.play_count, 0) = 0
                                 AND (e2.season_number > lw.season_number
                                      OR (e2.season_number = lw.season_number AND e2.episode_number > lw.episode_number))
                           )
                           SELECT id, show_id, show_title, season_id, season_number, episode_number,
                                  title, runtime_minutes, has_se_poster, last_viewed_at
                           FROM candidates
                           WHERE ep_rn = 1
                           ORDER BY last_viewed_at DESC
                           LIMIT ?""",
                        (int(watcher_rows), int(watcher_rows), cap),
                    ).fetchall()
                else:
                    nd_rows = conn.execute(
                        """WITH last_w AS (
                               SELECT show_id, season_number, episode_number, last_viewed_at,
                                      ROW_NUMBER() OVER (
                                          PARTITION BY show_id
                                          ORDER BY last_viewed_at DESC, season_number DESC, episode_number DESC
                                      ) AS rn
                               FROM episodes
                               WHERE play_count > 0 AND last_viewed_at IS NOT NULL AND season_number > 0
                           ),
                           candidates AS (
                               SELECT e2.id, e2.show_id, s.title AS show_title, e2.season_id, e2.season_number,
                                      e2.episode_number, e2.title, e2.runtime_minutes,
                                      se.poster_url IS NOT NULL AS has_se_poster, lw.last_viewed_at,
                                      ROW_NUMBER() OVER (
                                          PARTITION BY e2.show_id
                                          ORDER BY e2.season_number ASC, e2.episode_number ASC
                                      ) AS ep_rn
                               FROM last_w lw
                               JOIN shows s ON s.id = lw.show_id
                               JOIN episodes e2 ON e2.show_id = lw.show_id
                               LEFT JOIN seasons se ON se.id = e2.season_id
                               WHERE lw.rn = 1 AND e2.has_file = 1 AND e2.season_number > 0
                                 AND COALESCE(e2.play_count, 0) = 0
                                 AND (e2.season_number > lw.season_number
                                      OR (e2.season_number = lw.season_number AND e2.episode_number > lw.episode_number))
                           )
                           SELECT id, show_id, show_title, season_id, season_number, episode_number,
                                  title, runtime_minutes, has_se_poster, last_viewed_at
                           FROM candidates
                           WHERE ep_rn = 1
                           ORDER BY last_viewed_at DESC
                           LIMIT ?""",
                        (cap,),
                    ).fetchall()
                seen_on_deck_shows = set()
                for r in nd_rows:
                    eid, sid, show_title, season_id, snum, enum, ep_title, runtime_min, has_se_poster, viewed_at = r
                    if sid in seen_on_deck_shows:
                        continue
                    seen_on_deck_shows.add(sid)
                    srv_ts = _parse_ts(viewed_at)
                    key = ("episode", str(eid))
                    if key in merged:
                        # begun already. it's still what comes next, so it is the show's card
                        # and not an older one you never finished
                        if merged[key][0] < srv_ts:
                            merged[key] = (srv_ts, merged[key][1])
                        continue
                    # never offer as up next an episode already finished in the player
                    if key in finished_here or _hidden(dismissed, key, srv_ts):
                        continue
                    dur_s = float(runtime_min * 60) if runtime_min else None
                    art = (
                        f"/api/video/poster/season/{season_id}?w=342"
                        if has_se_poster and season_id
                        else f"/api/video/poster/show/{sid}?w=342"
                    )
                    merged[key] = (
                        srv_ts,
                        {
                            "item_type": "episode",
                            "item_id": str(eid),
                            "position_seconds": 0.0,
                            "duration_seconds": dur_s,
                            "finished": False,
                            "meta": {
                                "title": ep_title or f"Episode {enum}",
                                "subtitle": f"{show_title} · Up Next S{snum} E{enum}",
                                "artwork": art,
                                "backdrop": f"/api/video/backdrop/show/{sid}?w=780",
                                "href": f"/player/tv/{sid}?season={snum}",
                                "parent_id": str(sid),
                                "parent_title": show_title or "",
                            },
                            "updated_at": _iso(srv_ts) if srv_ts else None,
                        },
                    )
    except Exception as exc:  # noqa: BLE001 - never break Continue Watching if video DB is unavailable
        import logging
        logging.getLogger("player.progress").debug("media server continue merge skipped: %s", exc)

    ranked = sorted(merged.values(), key=lambda pair: pair[0], reverse=True)
    # Collapse duplicate episodes of the same show so each show appears once (most recent wins)
    deduped: List[Dict[str, Any]] = []
    seen_shows: set = set()
    for ts, row in ranked:
        if row.get("item_type") == "episode":
            pid_str = (row.get("meta") or {}).get("parent_id")
            if pid_str:
                if pid_str in seen_shows:
                    continue
                seen_shows.add(pid_str)
                if dismissed.get(("show", str(pid_str)), 0.0) >= ts:
                    continue
        deduped.append(row)
        if len(deduped) >= cap:
            break
    return deduped
