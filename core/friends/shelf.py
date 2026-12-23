"""what each friend's server has to copy, kept here as a plain list.

only for a friend the admin set to be searched for the wishlist. the list
comes over whole and is searched at home, so a friend never learns what
anyone here is looking for until a copy is asked for.

films and episodes are found by their tmdb id, songs by their title (the
music side then checks artist, length and version like any other source).
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Any, Dict, Iterable, List, Mapping, Optional

from core.friends import store as S
from utils.logging_config import get_logger

logger = get_logger("friend_shelf")

PATH = "/api/player/copy/shelf/"
KINDS = ("movie", "episode", "track")
CHECK_EVERY = 6 * 3600.0
# a list is only added to between these; a changed or deleted file shows at the next whole one
WHOLE_EVERY = {"movie": 86400.0, "episode": 86400.0, "track": 7 * 86400.0}
MAX_PAGE_BYTES = 8 * 1024 * 1024
MAX_PAGES = 5000


def ensure_tables(cursor) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS friend_shelves (
            friend_id INTEGER PRIMARY KEY,
            auto INTEGER NOT NULL DEFAULT 0,
            mode TEXT NOT NULL DEFAULT 'off',
            kinds TEXT NOT NULL DEFAULT '[]',
            checked_at REAL NOT NULL DEFAULT 0,
            state TEXT NOT NULL DEFAULT '{}'
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS friend_shelf (
            friend_id INTEGER NOT NULL,
            kind TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            tmdb_id INTEGER,
            season INTEGER,
            episode INTEGER,
            title_key TEXT NOT NULL DEFAULT '',
            data TEXT NOT NULL,
            seen REAL NOT NULL,
            PRIMARY KEY (friend_id, kind, item_id)
        )
    """)
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_shelf_tmdb ON friend_shelf (kind, tmdb_id, season, episode)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_friend_shelf_title ON friend_shelf (kind, title_key)")


_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


def title_key(title: Any) -> str:
    """a song's title without its brackets, accents and marks: "Yes! I Am
    (Remastered)" -> "yes i am". wide on purpose, the matcher decides"""
    text = unicodedata.normalize("NFKD", str(title or "")).casefold().replace("&", " and ")
    text = "".join(c for c in text if not unicodedata.combining(c))
    bare = _NOT_WORD.sub(" ", _BRACKETS.sub(" ", text).split(" - ")[0]).strip()
    return (bare or _NOT_WORD.sub(" ", text).strip())[:200]


# ── the friends to look at ───────────────────────────────────────────────

def _shelves(db) -> Dict[int, Dict[str, Any]]:
    with db._get_connection() as conn:
        rows = conn.execute("SELECT * FROM friend_shelves").fetchall()
    out = {}
    for r in rows:
        row = dict(r)
        for key, blank in (("kinds", []), ("state", {})):
            try:
                row[key] = json.loads(row[key])
            except ValueError:
                row[key] = blank
        out[int(row["friend_id"])] = row
    return out


def settings(db, friend_id: int) -> Dict[str, Any]:
    """{auto, mode, kinds}: does the wishlist search this friend, and what it
    lets us copy as far as we last heard (off / ask / auto)"""
    row = _shelves(db).get(int(friend_id))
    if row is None:
        return {"auto": False, "mode": "off", "kinds": []}
    return {"auto": bool(row["auto"]), "mode": row["mode"], "kinds": row["kinds"]}


def _changed() -> None:
    """the music side keeps its source order: the friends join or leave it"""
    try:
        from core import download_orchestrator as D
        if D._default_orchestrator is not None:
            D._default_orchestrator.refresh_friends()
    except Exception:  # noqa: BLE001 - it reads it again with the next settings change
        logger.debug("source order not refreshed", exc_info=True)


def set_auto(db, friend_id: int, on: bool) -> None:
    with db._get_connection() as conn:
        conn.execute("INSERT INTO friend_shelves (friend_id, auto) VALUES (?, ?) "
                     "ON CONFLICT(friend_id) DO UPDATE SET auto = excluded.auto, checked_at = 0",
                     (int(friend_id), 1 if on else 0))
        if not on:
            conn.execute("DELETE FROM friend_shelf WHERE friend_id = ?", (int(friend_id),))
            conn.execute("UPDATE friend_shelves SET state = '{}' WHERE friend_id = ?", (int(friend_id),))
        conn.commit()
    _changed()


def searched(db) -> List[int]:
    """the friends the wishlist searches, oldest link first"""
    on = {fid for fid, row in _shelves(db).items() if row["auto"] and row["mode"] != "off"}
    return [f["id"] for f in S.every(db) if f["state"] == S.LINKED and f["id"] in on] if on else []


def forget(db, friend_id: int) -> None:
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_shelf WHERE friend_id = ?", (int(friend_id),))
        conn.execute("DELETE FROM friend_shelves WHERE friend_id = ?", (int(friend_id),))
        conn.commit()
    _changed()


def drop(db, friend_id: int, kind: str, item_id: Any) -> None:
    """the friend says it is gone"""
    with db._get_connection() as conn:
        conn.execute("DELETE FROM friend_shelf WHERE friend_id = ? AND kind = ? AND item_id = ?",
                     (int(friend_id), kind, item_id))
        conn.commit()


# ── keeping the list ─────────────────────────────────────────────────────

class Refused(Exception):
    """the friend answered, and it is a no"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def ask(friend: Mapping[str, Any], path: str) -> Dict[str, Any]:
    """a small json answer of the friend's. raises Refused, wire.Unreachable"""
    from core.friends import links as F
    from core.friends import wire as W
    resp, _used = W.fetch(F._identity(), to_id=friend["lookup_id"], addresses=friend["addresses"],
                          pin=friend["cert_fingerprint"], path=path)
    try:
        raw = resp.read(MAX_PAGE_BYTES + 1)
        status = resp.status
    except Exception as exc:  # noqa: BLE001 - the line dropped half way
        raise W.Unreachable(type(exc).__name__) from None
    finally:
        resp.release_conn()
    try:
        answer = json.loads(raw) if len(raw) <= MAX_PAGE_BYTES else None
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise Refused("not_supported" if status == 404 else "bad_answer")
    if status != 200:
        raise Refused(str(answer.get("error") or status))
    return answer


def _int(value: Any) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _keep(db, friend_id: int, kind: str, rows: Iterable[Any], now: float) -> int:
    values = []
    for r in rows:
        ident = _int(r.get("id")) if isinstance(r, dict) else None
        if ident is None:
            continue
        values.append((friend_id, kind, ident, _int(r.get("tmdb_id")), _int(r.get("season")), _int(r.get("episode")),
                       title_key(r.get("title")) if kind == "track" else "",
                       json.dumps(r, separators=(",", ":"))[:4000], now))
    if values:
        with db._get_connection() as conn:
            conn.executemany(
                "INSERT INTO friend_shelf (friend_id, kind, item_id, tmdb_id, season, episode, title_key, data, seen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(friend_id, kind, item_id) DO UPDATE SET "
                "tmdb_id = excluded.tmdb_id, season = excluded.season, episode = excluded.episode, "
                "title_key = excluded.title_key, data = excluded.data, seen = excluded.seen", values)
            conn.commit()
    return len(values)


def sync(db, friend: Mapping[str, Any], *, now: Optional[float] = None, whole: bool = False,
         pause=time.sleep) -> Dict[str, Any]:
    """bring one friend's list up to date: what is new since last time, or all
    of it when that is due. {mode, kinds, rows}"""
    now = time.time() if now is None else now
    fid = int(friend["id"])
    row = _shelves(db).get(fid) or {"state": {}}
    try:
        about = ask(friend, PATH + "about")
        mode = about.get("copies") if about.get("copies") in ("ask", "auto") else "off"
        kinds = [k for k in KINDS if k in (about.get("kinds") or [])]
    except Refused as exc:
        logger.info("friend %s: nothing to copy (%s)", friend["name"], exc.code)
        mode, kinds = "off", []
    state = {k: v for k, v in (row.get("state") or {}).items() if k in kinds}
    count = 0
    for kind in kinds:
        have = state.get(kind) or {}
        all_of_it = whole or now - float(have.get("whole_at") or 0) >= WHOLE_EVERY[kind]
        after = 0 if all_of_it else int(have.get("last") or 0)
        for _page in range(MAX_PAGES):
            page = ask(friend, f"{PATH}{kind}?after={after}")
            count += _keep(db, fid, kind, page.get("rows") or [], now)
            following = _int(page.get("next"))
            last = max([after] + [i for i in (_int(r.get("id")) for r in page.get("rows") or []) if i])
            if following is None or following <= after:
                after = last
                break
            after = following
            pause(0.2)          # a library page after page is work for them
        if all_of_it:
            with db._get_connection() as conn:
                conn.execute("DELETE FROM friend_shelf WHERE friend_id = ? AND kind = ? AND seen < ?", (fid, kind, now))
                conn.commit()
        state[kind] = {"last": after, "whole_at": now if all_of_it else have.get("whole_at")}
    with db._get_connection() as conn:
        for kind in KINDS:
            if kind not in kinds:
                conn.execute("DELETE FROM friend_shelf WHERE friend_id = ? AND kind = ?", (fid, kind))
        conn.execute("UPDATE friend_shelves SET mode = ?, kinds = ?, checked_at = ?, state = ? WHERE friend_id = ?",
                     (mode, json.dumps(kinds), now, json.dumps(state), fid))
        conn.commit()
    _changed()
    return {"mode": mode, "kinds": kinds, "rows": count}


def step(db, *, now: Optional[float] = None) -> None:
    """the keeper's round: the friends whose list is due"""
    from core.friends import wire as W
    now = time.time() if now is None else now
    due = {fid for fid, r in _shelves(db).items() if r["auto"] and now - float(r["checked_at"]) >= CHECK_EVERY}
    for friend in S.every(db) if due else []:
        if friend["id"] not in due or friend["state"] != S.LINKED:
            continue
        try:
            got = sync(db, friend, now=now)
            logger.info("friend %s: %s new or changed to copy", friend["name"], got["rows"])
        except (W.Unreachable, Refused) as exc:
            # again in half an hour
            logger.info("friend %s: list not read (%s)", friend["name"], exc)
            with db._get_connection() as conn:
                conn.execute("UPDATE friend_shelves SET checked_at = ? WHERE friend_id = ?",
                             (now - CHECK_EVERY + 1800, friend["id"]))
                conn.commit()


# ── searching it ─────────────────────────────────────────────────────────

def _found(db, where: str, args: tuple, limit: int) -> List[Dict[str, Any]]:
    friends = searched(db)
    if not friends:
        return []
    marks = ",".join("?" * len(friends))
    with db._get_connection() as conn:
        rows = conn.execute(f"SELECT friend_id, data FROM friend_shelf WHERE friend_id IN ({marks}) AND {where} "  # noqa: S608
                            f"LIMIT {int(limit)}", (*friends, *args)).fetchall()
    out = []
    for r in rows:
        try:
            out.append({**json.loads(r[1]), "friend_id": int(r[0])})
        except ValueError:
            continue
    return out


def videos(db, kind: str, tmdb_id: Any, season: Any = None, episode: Any = None) -> List[Dict[str, Any]]:
    tmdb = _int(tmdb_id)
    if tmdb is None:
        return []
    if kind == "movie":
        return _found(db, "kind = 'movie' AND tmdb_id = ?", (tmdb,), 20)
    if _int(season) is None or _int(episode) is None:
        return []
    return _found(db, "kind = 'episode' AND tmdb_id = ? AND season = ? AND episode = ?",
                  (tmdb, _int(season), _int(episode)), 20)


def songs(db, title: Any, limit: int = 60) -> List[Dict[str, Any]]:
    key = title_key(title)
    return _found(db, "kind = 'track' AND title_key = ?", (key,), limit) if key else []


__all__ = ["ensure_tables", "title_key", "settings", "set_auto", "searched", "forget", "drop", "Refused", "ask",
           "sync", "step", "videos", "songs"]
