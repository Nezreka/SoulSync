"""copies a friend's server takes from here: a title or a song that ends up in
their own library.

separate from streaming, and off until the admin turns it on for that friend.
"ask" puts each one on the Requests page; "auto" lets it start. either way
this side decides everything: which libraries, which ages (the share's own
rules, core/friends/sharing.py), how many a day, how many at once and how fast.

a copy goes out at the speed someone would watch it: two hours for a two hour
movie, four times that for a song. it is one paced answer with ranges, so a
restart on either side carries on where it stopped. people streaming from here
come first (``rate``).

what the friend is told about a file: what it is, its size and its quality.
never its name or where it is.
"""

from __future__ import annotations

import os
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional

from utils.logging_config import get_logger

logger = get_logger("friend_copies")

OFF, ASK, AUTO = "off", "ask", "auto"
MODES = (OFF, ASK, AUTO)
KINDS = ("movie", "episode", "track")
MAX_DAY = 5000
DAY_DEFAULT = {"movie": 3, "episode": 20, "track": 200}       # 0 is no limit

ASKED, ALLOWED, REFUSED, DONE = "asked", "allowed", "refused", "done"
OPEN = (ASKED, ALLOWED)

TOTAL_KEY = "friends.copy_total_kbps"      # every copy together, 0 is no limit
TOTAL_DEFAULT = 20_000
AT_ONCE_KEY = "friends.copies_at_once"     # every friend together
AT_ONCE_DEFAULT = 3
PER_FRIEND = 1                             # of video, and one song next to it
SONG_SPEED = 4.0
UNKNOWN_KBPS = {"movie": 8000, "episode": 5000, "track": 1000}
SLOWEST_KBPS = 1000                        # a tiny file isn't worth hours
ASK_AGAIN = 7 * 86400.0                    # a no holds this long
PAGE = 1000
MAX_WANT = 40                              # an answer is 32 KB at most
QUIET = 90.0                               # a copy that sent nothing in this long isn't running

DAY = 86400.0


def ensure_tables(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS friend_copies (
            id TEXT PRIMARY KEY,
            lookup_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            subtitle TEXT NOT NULL DEFAULT '',
            quality TEXT NOT NULL DEFAULT '',
            size INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL,
            asked_at REAL NOT NULL,
            decided_at REAL,
            decided_by TEXT,
            started_at REAL,
            done_at REAL,
            sent INTEGER NOT NULL DEFAULT 0
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_copies_friend ON friend_copies (lookup_id, kind, item_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_copies_state ON friend_copies (state, asked_at)")


# ── the share's part of it ───────────────────────────────────────────────

def clean(raw: Mapping[str, Any]) -> Dict[str, Any]:
    """{copies, copy_day} out of a saved share or a form. raises ValueError
    with words to show"""
    mode = raw.get("copies", OFF)
    if mode not in MODES:
        raise ValueError("Pick off, ask or automatic for copies.")
    given = raw.get("copy_day")
    day = dict(DAY_DEFAULT)
    if given is not None:
        if not isinstance(given, Mapping):
            raise ValueError("The daily limits are numbers.")
        for kind in KINDS:
            if kind not in given:
                continue
            try:
                day[kind] = int(given[kind])
            except (TypeError, ValueError):
                raise ValueError("The daily limits are numbers.") from None
            if not 0 <= day[kind] <= MAX_DAY:
                raise ValueError(f"A daily limit is 0 (none) to {MAX_DAY}.")
    return {"copies": mode, "copy_day": day}


def mode_of(share: Mapping[str, Any]) -> str:
    mode = share.get("copies")
    return mode if mode in MODES else OFF


def _day_limit(share: Mapping[str, Any], kind: str) -> int:
    try:
        return max(0, int((share.get("copy_day") or {}).get(kind, DAY_DEFAULT[kind])))
    except (TypeError, ValueError, AttributeError):
        return DAY_DEFAULT[kind]


def _config():
    from core.settings import config_manager
    return config_manager


def _number(key: str, default: int, top: int) -> int:
    try:
        return max(0, min(top, int(_config().get(key, default))))
    except (TypeError, ValueError):
        return default


def limits() -> Dict[str, int]:
    """this server's own limits, over every friend together"""
    return {"total_kbps": _number(TOTAL_KEY, TOTAL_DEFAULT, 1_000_000),
            "at_once": max(1, _number(AT_ONCE_KEY, AT_ONCE_DEFAULT, 10))}


def set_limits(raw: Mapping[str, Any]) -> Dict[str, int]:
    changes = {}
    for name, key, low, top in (("total_kbps", TOTAL_KEY, 0, 1_000_000), ("at_once", AT_ONCE_KEY, 1, 10)):
        if name not in raw:
            continue
        try:
            value = int(raw[name])
        except (TypeError, ValueError):
            raise ValueError("Those limits are numbers.") from None
        if not low <= value <= top or (name == "total_kbps" and 0 < value < 1000):
            raise ValueError("The speed is 1 Mbps or more, or no limit." if name == "total_kbps"
                             else "1 to 10 copies at once.")
        changes[key] = value
    for key, value in changes.items():
        _config().set(key, value)
    return limits()


# ── what there is to copy ────────────────────────────────────────────────
# read inside the friend's own request, where its share decides what is there

_VIDEO_SQL = {
    "movie": ("SELECT m.id, m.title, m.year, m.tmdb_id, m.imdb_id, NULL, NULL, NULL, m.runtime_minutes, {file} "
              "FROM movies m JOIN media_files f ON f.movie_id = m.id WHERE {where} ORDER BY m.id, f.size_bytes DESC"),
    "episode": ("SELECT e.id, s.title, s.year, s.tmdb_id, s.imdb_id, e.season_number, e.episode_number, e.title, "
                "COALESCE(e.runtime_minutes, s.runtime_minutes), {file} FROM episodes e JOIN shows s ON s.id = e.show_id "
                "JOIN media_files f ON f.episode_id = e.id WHERE {where} ORDER BY e.id, f.size_bytes DESC"),
}
_FILE = ("f.relative_path, f.size_bytes, f.resolution, f.release_source, f.video_codec, f.audio_codec, "
         "f.dynamic_range, f.audio_channels, f.atmos, f.runtime_seconds, f.audio_languages")
_FILE_KEYS = ("path", "size", "resolution", "source", "video", "audio", "hdr", "channels", "atmos", "seconds",
              "languages")
_ID = {"movie": "m.id", "episode": "e.id"}


def _hidden() -> frozenset:
    from core.friends.sharing import current
    friend = current()
    return friend["hidden"] if friend else frozenset()


def _video_rows(kind: str, where: str, args: Iterable[Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """titles this visitor may have, each with its best file outside the
    libraries that aren't shared"""
    from api.video import get_video_db
    from core.player import libraries as libs
    from core.profile_visibility import visible_ids
    from core.video.season_order import tmdb_number
    from database.player_database import get_player_database
    db = get_video_db()
    sql = _VIDEO_SQL[kind].format(file=_FILE, where=where)
    conn = db._get_connection()
    try:
        raw = conn.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), tuple(args)).fetchall()
    finally:
        conn.close()
    ok = visible_ids(kind, {r[0] for r in raw}, video_db=db)
    hidden = _hidden()
    where_is = libs.resolver(get_player_database(), db) if hidden else None
    shelf = "movie" if kind == "movie" else "show"
    out: Dict[int, Dict[str, Any]] = {}
    for r in raw:
        if r[0] in out or r[0] not in ok:
            continue
        file = dict(zip(_FILE_KEYS, r[9:], strict=True))
        if not file["path"] or str(file["path"]).lower().endswith(".strm"):
            continue
        if where_is is not None and where_is.library_of(shelf, file["path"]) in hidden:
            continue
        seconds = float(file["seconds"] or 0) or float(r[8] or 0) * 60.0
        # two servers talk about an episode in TMDB's numbers, whatever order
        # either keeps the show in (#3224)
        season, episode = (r[5], r[6]) if kind == "movie" else tmdb_number(db, r[3], r[5], r[6])
        out[r[0]] = {"id": r[0], "title": r[1] or "", "year": r[2], "tmdb_id": r[3], "imdb_id": r[4],
                     "season": season, "episode": episode, "name": r[7], "seconds": seconds or None, "file": file}
    return list(out.values())


_SONG_SQL = ("SELECT t.id, t.title, COALESCE(NULLIF(t.track_artist, ''), ar.name), ar.name, al.title, al.year, "
             "t.track_number, t.disc_number, t.duration, t.isrc, t.musicbrainz_id, "
             "f.path, f.size, f.format, f.bitrate, f.sample_rate, f.bit_depth "
             "FROM lib2_tracks t JOIN lib2_albums al ON al.id = t.album_id "
             "LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
             "JOIN lib2_track_files f ON f.track_id = t.id AND COALESCE(f.import_status, 'imported') = 'imported' "
             "AND f.file_state = 'active' WHERE {where} "
             "ORDER BY t.id, CASE WHEN f.quality_tier = 'lossless' THEN 0 ELSE 1 END, COALESCE(f.bitrate, 0) DESC")
_SONG_KEYS = ("id", "title", "artist", "album_artist", "album", "year", "track", "disc", "duration_ms", "isrc", "mbid")


def _song_rows(where: str, args: Iterable[Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    from core.profile_visibility import visible_ids
    from database.music_database import get_database
    with get_database()._get_connection() as conn:
        raw = conn.execute(_SONG_SQL.format(where=where) + (f" LIMIT {int(limit)}" if limit else ""),
                           tuple(args)).fetchall()
        ok = visible_ids("track", {r[0] for r in raw}, music_conn=conn, require_owned=True)
    out: Dict[int, Dict[str, Any]] = {}
    for r in raw:
        if r[0] in out or r[0] not in ok or not r[11]:
            continue
        row = dict(zip(_SONG_KEYS, r[:11], strict=True))
        row["seconds"] = (row["duration_ms"] or 0) / 1000.0 or None
        row["file"] = {"path": r[11], "size": r[12], "format": r[13], "bitrate": r[14], "sample_rate": r[15],
                       "bit_depth": r[16]}
        out[r[0]] = row
    return list(out.values())


def _public(kind: str, row: Mapping[str, Any]) -> Dict[str, Any]:
    """a row as the friend gets it: no file name, no folder"""
    file = row["file"]
    ext = os.path.splitext(str(file["path"]))[1].lower()
    out = {k: v for k, v in row.items() if k not in ("file", "seconds") and v not in (None, "")}
    out["size"] = int(file.get("size") or 0)
    out["ext"] = ext if re.fullmatch(r"\.[a-z0-9]{1,5}", ext) else ""
    if row.get("seconds"):
        out["seconds"] = round(float(row["seconds"]))
    if kind == "track":
        out["quality"] = {k: file[k] for k in ("format", "bitrate", "sample_rate", "bit_depth") if file.get(k)}
    else:
        if not file.get("source"):
            # the scan rarely knows where a copy came from; its name often says
            from core.video.release_parse import parse_release
            file = {**file, "source": parse_release(os.path.basename(str(file["path"]).replace("\\", "/"))).get("source")}
        out["quality"] = {k: file[k] for k in ("resolution", "source", "video", "audio", "hdr", "channels",
                                               "atmos", "languages") if file.get(k)}
    return out


MAX_OF = 2000


def shelf_of(what: str, ident: int, season: Optional[int] = None) -> Dict[str, Any]:
    """every episode of a show or season, every song of an album: {kind, rows}.
    for a copy of the whole thing"""
    if what == "show":
        where, args = "e.show_id = ?", [int(ident)]
        if season is not None:
            where, args = where + " AND e.season_number = ?", [*args, int(season)]
        kind, rows = "episode", _video_rows("episode", where, args, MAX_OF)
    elif what == "album":
        kind, rows = "track", _song_rows("t.album_id = ?", (int(ident),), MAX_OF)
    elif what in KINDS:
        found = one(what, ident)
        kind, rows = what, [found] if found else []
    else:
        raise ValueError("unknown kind")
    return {"kind": kind, "rows": [_public(kind, r) for r in rows]}


def shelf(kind: str, after: int = 0, limit: int = PAGE) -> Dict[str, Any]:
    """one page of everything there is to copy, by id: {rows, next}. ``next``
    is None on the last page. read by the friend's server to keep a list at
    its end, so what it is looking for is never asked here"""
    if kind not in KINDS:
        raise ValueError("unknown kind")
    after, limit = int(after), max(1, min(PAGE, int(limit)))
    ids = _next_ids(kind, after, limit)
    if not ids:
        return {"rows": [], "next": None}
    column = "t.id" if kind == "track" else _ID[kind]
    where = f"{column} BETWEEN ? AND ?"
    rows = _song_rows(where, (ids[0], ids[-1])) if kind == "track" else _video_rows(kind, where, (ids[0], ids[-1]))
    return {"rows": [_public(kind, r) for r in rows], "next": ids[-1] if len(ids) == limit else None}


def _next_ids(kind: str, after: int, limit: int) -> List[int]:
    """the next ids that have a file, straight off an index"""
    if kind == "track":
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            got = conn.execute("SELECT DISTINCT track_id FROM lib2_track_files WHERE track_id > ? "
                               "ORDER BY track_id LIMIT ?", (after, limit)).fetchall()
    else:
        from api.video import get_video_db
        column = "movie_id" if kind == "movie" else "episode_id"
        conn = get_video_db()._get_connection()
        try:
            got = conn.execute(f"SELECT DISTINCT {column} FROM media_files WHERE {column} > ? "  # noqa: S608
                               f"ORDER BY {column} LIMIT ?", (after, limit)).fetchall()
        finally:
            conn.close()
    return [int(r[0]) for r in got]


def one(kind: str, item_id: Any) -> Optional[Dict[str, Any]]:
    """one title or song this visitor may copy, with its file; None otherwise"""
    try:
        ident = int(item_id)
    except (TypeError, ValueError):
        return None
    if kind == "track":
        rows = _song_rows("t.id = ?", (ident,))
    elif kind in KINDS:
        rows = _video_rows(kind, f"{_ID[kind]} = ?", (ident,))
    else:
        return None
    return rows[0] if rows else None


def _words(kind: str, row: Mapping[str, Any]) -> Dict[str, str]:
    """what the admin reads on the Requests page"""
    if kind == "movie":
        return {"title": str(row["title"]), "subtitle": str(row["year"] or "")}
    if kind == "episode":
        number = f"S{int(row['season'] or 0):02d}E{int(row['episode'] or 0):02d}"
        return {"title": str(row["title"]), "subtitle": " · ".join(x for x in (number, row.get("name")) if x)}
    return {"title": str(row["title"]), "subtitle": " · ".join(str(x) for x in (row["artist"], row["album"]) if x)}


def _quality_words(kind: str, row: Mapping[str, Any]) -> str:
    f = row["file"]
    if kind == "track":
        return " ".join(x for x in (str(f.get("format") or "").upper(),
                                    f"{int(f['bitrate'])} kbps" if f.get("bitrate") and not f.get("bit_depth") else "")
                        if x)
    return " ".join(str(x) for x in (f.get("resolution"), f.get("hdr")) if x)


# ── asking ───────────────────────────────────────────────────────────────

def _row(raw) -> Dict[str, Any]:
    return dict(raw)


def _find(conn, lookup_id: str, kind: str, item_id: int) -> Optional[Dict[str, Any]]:
    r = conn.execute("SELECT * FROM friend_copies WHERE lookup_id = ? AND kind = ? AND item_id = ? "
                     "ORDER BY asked_at DESC LIMIT 1", (lookup_id, kind, int(item_id))).fetchone()
    return _row(r) if r else None


def get(db, copy_id: str) -> Optional[Dict[str, Any]]:
    with db._get_connection() as conn:
        r = conn.execute("SELECT * FROM friend_copies WHERE id = ?", (str(copy_id),)).fetchone()
    return _row(r) if r else None


def want(db, friend: Mapping[str, Any], share: Mapping[str, Any], items: Iterable[Any], *,
         now: Optional[float] = None) -> List[Dict[str, Any]]:
    """the friend's server asks for these: [{kind, id}] -> their states, in
    order. asking again for the same one is the same ask. runs as the friend
    (its share decides what exists)"""
    now = time.time() if now is None else now
    mode = mode_of(share)
    if mode == OFF:
        raise PermissionError("no_copies")
    out, fresh = [], []
    for item in list(items)[:MAX_WANT]:
        kind, item_id = (item.get("kind"), item.get("id")) if isinstance(item, Mapping) else (None, None)
        row = one(kind, item_id) if kind in KINDS else None
        if row is None:
            out.append({"kind": kind, "item": item_id, "state": "gone"})
            continue
        with db._get_connection() as conn:
            was = _find(conn, friend["lookup_id"], kind, row["id"])
            if was is None or was["state"] == DONE or (
                    was["state"] == REFUSED and now - float(was["decided_at"] or 0) > ASK_AGAIN):
                was = {"id": secrets.token_urlsafe(15), "lookup_id": friend["lookup_id"], "kind": kind,
                       "item_id": row["id"], **_words(kind, row), "quality": _quality_words(kind, row),
                       "size": int(row["file"].get("size") or 0),
                       "state": ALLOWED if mode == AUTO else ASKED, "asked_at": now}
                conn.execute("INSERT INTO friend_copies (id, lookup_id, kind, item_id, title, subtitle, quality, size, "
                             "state, asked_at) VALUES (:id, :lookup_id, :kind, :item_id, :title, :subtitle, :quality, "
                             ":size, :state, :asked_at)", was)
                conn.commit()
                fresh.append(was)
            elif was["state"] == ASKED and mode == AUTO:
                # it was asked before the admin made it automatic
                conn.execute("UPDATE friend_copies SET state = ?, decided_at = ? WHERE id = ?",
                             (ALLOWED, now, was["id"]))
                conn.commit()
                was["state"] = ALLOWED
        out.append({**_public(kind, row), **_said(was), "kind": kind, "item": row["id"]})
    waiting = [w for w in fresh if w["state"] == ASKED]
    if waiting:
        _tell(friend, waiting)
    return out


def _said(row: Mapping[str, Any]) -> Dict[str, Any]:
    return {"copy": row["id"], "state": row["state"]}


def states(db, friend: Mapping[str, Any], copy_ids: Iterable[Any]) -> List[Dict[str, Any]]:
    ids = [str(i) for i in copy_ids][:MAX_WANT]
    out = []
    for i in ids:
        row = get(db, i)
        ours = row is not None and row["lookup_id"] == friend["lookup_id"]
        out.append(_said(row) if ours else {"copy": i, "state": "gone"})
    return out


def finished(db, friend: Mapping[str, Any], copy_ids: Iterable[Any], *, now: Optional[float] = None) -> None:
    """the friend has these, or doesn't want them any more. one that never
    started was only an ask, and goes"""
    now = time.time() if now is None else now
    mine = [(str(i), friend["lookup_id"], *OPEN) for i in list(copy_ids)[:MAX_WANT]]
    which = "id = ? AND lookup_id = ? AND state IN (?, ?)"
    with db._get_connection() as conn:
        conn.executemany(f"DELETE FROM friend_copies WHERE {which} AND started_at IS NULL", mine)  # noqa: S608
        conn.executemany(f"UPDATE friend_copies SET state = ?, done_at = ? WHERE {which}",  # noqa: S608
                         [(DONE, now, *m) for m in mine])
        conn.commit()


def _tell(friend: Mapping[str, Any], asked: List[Mapping[str, Any]]) -> None:
    """a note for the admins: one, however many were asked for"""
    try:
        from core.profile_notify import notify_profile
        from database.music_database import get_database
        first = asked[0]
        what = first["title"] if len(asked) == 1 else f"{first['title']} and {len(asked) - 1} more"
        for p in get_database().get_all_profiles():
            if p.get("is_admin"):
                notify_profile(p["id"], f"{friend['name']} would like a copy of {what}.", "info", link="/requests")
    except Exception:  # noqa: BLE001 - a note never fails the ask
        logger.debug("copy ask note failed", exc_info=True)


# ── the admin ────────────────────────────────────────────────────────────

def decide(db, copy_ids: Iterable[Any], allow: bool, *, by: str = "", now: Optional[float] = None) -> int:
    now = time.time() if now is None else now
    n = 0
    with db._get_connection() as conn:
        for i in copy_ids:
            n += conn.execute("UPDATE friend_copies SET state = ?, decided_at = ?, decided_by = ? "
                              "WHERE id = ? AND state = ?",
                              (ALLOWED if allow else REFUSED, now, by[:60], str(i), ASKED)).rowcount or 0
        conn.commit()
    return n


def stop(db, copy_id: str, *, by: str = "", now: Optional[float] = None) -> bool:
    """the admin ends one that was allowed; the next piece isn't sent"""
    now = time.time() if now is None else now
    with db._get_connection() as conn:
        n = conn.execute("UPDATE friend_copies SET state = ?, decided_at = ?, decided_by = ? WHERE id = ? "
                         "AND state = ?", (REFUSED, now, by[:60], str(copy_id), ALLOWED)).rowcount
        conn.commit()
    return bool(n)


def waiting_count(db) -> int:
    with db._get_connection() as conn:
        # a whole show or album is one thing to answer, as the page draws it
        return int(conn.execute(
            "SELECT COUNT(DISTINCT lookup_id || '|' || kind || '|' || CASE kind WHEN 'episode' THEN title "
            "WHEN 'track' THEN subtitle ELSE id END) FROM friend_copies WHERE state = ?", (ASKED,)).fetchone()[0])


def listing(db, *, history: int = 50) -> Dict[str, Any]:
    """the Requests page: what waits for an answer, what is going out, what was"""
    from core.friends import store as S
    names = {r["lookup_id"]: (r["id"], r["name"]) for r in S.every(db)}
    with db._get_connection() as conn:
        def rows(where, args, limit):
            return [_row(r) for r in conn.execute(
                f"SELECT * FROM friend_copies WHERE {where} LIMIT {int(limit)}", args).fetchall()]  # noqa: S608
        asked = rows("state = ? ORDER BY asked_at", (ASKED,), 500)
        going = rows("state = ? ORDER BY COALESCE(started_at, asked_at) DESC", (ALLOWED,), 200)
        past = rows("state IN (?, ?) ORDER BY COALESCE(done_at, decided_at) DESC", (DONE, REFUSED), history)
    live = _others("")

    def seen(r):
        fid, name = names.get(r["lookup_id"], (None, "A friend"))
        out = {k: r[k] for k in ("id", "kind", "item_id", "title", "subtitle", "quality", "size", "state", "asked_at",
                                 "decided_at", "started_at", "done_at", "sent")}
        on = live.get(r["id"])
        out.update(friend={"id": fid, "name": name}, art=_art(r), sending=on is not None,
                   kbps=int(on["kbps"]) if on else None,
                   sent=max(int(r["sent"] or 0), int(on["pos"]) if on else 0))
        return out
    return {"asked": [seen(r) for r in asked], "going": [seen(r) for r in going], "past": [seen(r) for r in past]}


def _art(row: Mapping[str, Any]) -> Optional[str]:
    if row["kind"] == "movie":
        return f"/api/video/poster/movie/{row['item_id']}"
    if row["kind"] == "episode":
        try:
            from api.video import get_video_db
            conn = get_video_db()._get_connection()
            try:
                r = conn.execute("SELECT show_id FROM episodes WHERE id = ?", (row["item_id"],)).fetchone()
            finally:
                conn.close()
            return f"/api/video/poster/show/{r[0]}" if r else None
        except Exception:  # noqa: BLE001 - a row without a picture
            return None
    try:
        from database.music_database import get_database
        with get_database()._get_connection() as conn:
            r = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (row["item_id"],)).fetchone()
        return f"/api/library/v2/artwork/album/{r[0]}" if r else None
    except Exception:  # noqa: BLE001
        return None


def forget(db, lookup_id: str) -> None:
    """unlinked: what was asked or running ends with it"""
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_copies WHERE lookup_id = ?", (lookup_id,))
        conn.commit()


# ── sending ──────────────────────────────────────────────────────────────

class Busy(Exception):
    """not now: {code} and how long to wait"""

    def __init__(self, code: str, wait: float):
        super().__init__(code)
        self.code, self.wait = code, max(5.0, float(wait))


_lock = threading.Lock()
_live: Dict[str, Dict[str, Any]] = {}       # copy id -> {lookup_id, want, kbps, at}
_away = {"at": 0.0, "kbps": 0}


def _started_today(conn, lookup_id: str, kind: str, now: float) -> List[float]:
    return [float(r[0]) for r in conn.execute(
        "SELECT started_at FROM friend_copies WHERE lookup_id = ? AND kind = ? AND started_at > ? ORDER BY started_at",
        (lookup_id, kind, now - DAY)).fetchall()]


def admit(db, copy: Mapping[str, Any], share: Mapping[str, Any], *, now: Optional[float] = None) -> None:
    """may this copy send bytes now. raises Busy: the day's number is reached,
    or the places are taken. a copy already started carries on"""
    now = time.time() if now is None else now
    if copy["started_at"] is None:
        most = _day_limit(share, copy["kind"])
        with db._get_connection() as conn:
            today = _started_today(conn, copy["lookup_id"], copy["kind"], now)
        if most and len(today) >= most:
            raise Busy("daily_limit", today[len(today) - most] + DAY - now)
    others = _others(copy["id"])
    song = copy["kind"] == "track"
    if sum(1 for v in others.values()
           if v["lookup_id"] == copy["lookup_id"] and v["song"] == song) >= PER_FRIEND:
        raise Busy("one_at_a_time", 20)
    if len(others) >= limits()["at_once"]:
        raise Busy("busy", 60)


def _others(copy_id: str) -> Dict[str, Dict[str, Any]]:
    now = time.monotonic()
    with _lock:
        for k in [k for k, v in _live.items() if now - v["at"] > QUIET]:
            del _live[k]
        return {k: dict(v) for k, v in _live.items() if k != copy_id}


def play_kbps(kind: str, size: int, seconds: Optional[float]) -> int:
    """the speed someone would watch it at; four times that for a song"""
    base = size * 8 / 1000.0 / seconds if size and seconds else UNKNOWN_KBPS[kind]
    return int(max(SLOWEST_KBPS, base * (SONG_SPEED if kind == "track" else 1.0)))


def _away_kbps() -> int:
    """what people away from home are streaming off this server right now"""
    now = time.monotonic()
    if now - _away["at"] < 10 and _away["at"]:
        return _away["kbps"]
    kbps = 0
    try:
        from core.server_activity import soulsync as ss
        for s in ss.sessions(time.time())[0]:
            if s["connection"].get("remote") and s.get("state") == "playing":
                kbps += int(s.get("bandwidth_kbps") or 0) or 4000
    except Exception:  # noqa: BLE001 - nobody to make room for
        logger.debug("remote streams unreadable", exc_info=True)
    _away.update(at=now, kbps=kbps)
    return kbps


def rate(want_kbps: int, *, total: int, away: int, others: Iterable[int]) -> int:
    """how fast a copy goes right now. what people stream from here comes off
    the total first, and the copies share the rest by what each wants. they
    never stop altogether: a quarter is always left for them"""
    if not total:
        return int(want_kbps / 4 if away else want_kbps)
    room = max(total - away, total / 4)
    return int(max(250, min(want_kbps, room * want_kbps / (want_kbps + sum(others)))))


def send(db, copy: Mapping[str, Any], path: str, start: int, end: int, want_kbps: int, *,
         sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic) -> Iterator[bytes]:
    """the bytes start..end (inclusive), paced. an admin ending the copy, or
    the link, stops it within a few seconds"""
    cid = copy["id"]
    with _lock:
        _live[cid] = {"lookup_id": copy["lookup_id"], "song": copy["kind"] == "track", "want": want_kbps,
                      "kbps": 0, "at": time.monotonic(), "pos": start}
    if copy["started_at"] is None:
        _write(db, "UPDATE friend_copies SET started_at = ? WHERE id = ? AND started_at IS NULL", (time.time(), cid))
    total = limits()["total_kbps"]
    pos, looked, saved = start, clock(), clock()
    due = clock()
    try:
        with open(path, "rb") as f:
            f.seek(start)
            while pos <= end:
                now = clock()
                if now - looked > 5:
                    looked = now
                    held = get(db, cid)
                    if held is None or held["state"] != ALLOWED:
                        return
                    total = limits()["total_kbps"]
                kbps = rate(want_kbps, total=total, away=_away_kbps(),
                            others=[v["want"] for v in _others(cid).values()])
                # a quarter second at a time: smooth for whoever else is on the line
                piece = f.read(min(end - pos + 1, max(16 * 1024, kbps * 1000 // 8 // 4)))
                if not piece:
                    return
                yield piece
                pos += len(piece)
                with _lock:
                    if cid in _live:
                        _live[cid].update(kbps=kbps, at=time.monotonic(), pos=pos)
                due = max(due, clock() - 1.0) + len(piece) * 8 / 1000.0 / kbps
                if clock() - saved > 15:
                    saved = clock()
                    _write(db, "UPDATE friend_copies SET sent = MAX(sent, ?) WHERE id = ?", (pos, cid))
                wait = due - clock()
                if wait > 0:
                    sleep(min(wait, 5.0))
    finally:
        with _lock:
            _live.pop(cid, None)
        _write(db, "UPDATE friend_copies SET sent = MAX(sent, ?) WHERE id = ?", (pos, cid))


def _write(db, sql: str, args: tuple) -> None:
    try:
        with db._get_connection() as conn:
            conn.execute(sql, args)
            conn.commit()
    except Exception:  # noqa: BLE001 - the numbers are for show, the copy goes on
        logger.debug("friend copy note not saved", exc_info=True)


def _reset_for_tests() -> None:
    with _lock:
        _live.clear()
    _away.update(at=0.0, kbps=0)


__all__ = ["OFF", "ASK", "AUTO", "MODES", "KINDS", "DAY_DEFAULT", "ASKED", "ALLOWED", "REFUSED", "DONE", "Busy",
           "ensure_tables", "clean", "mode_of", "limits", "set_limits", "shelf", "one", "want", "states", "finished",
           "decide", "stop", "waiting_count", "listing", "forget", "get", "admit", "play_kbps", "rate",
           "send"]
