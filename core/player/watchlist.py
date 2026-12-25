"""a profile's watchlist: things to watch later, kept in player.db so every
screen of the profile has the same list.

an item is a kind and an id, like a progress row: a movie or a show by its
library id, a youtube video by its video id. meta (title, artwork) rides
along for kinds the player can't look up from its catalog (youtube), with
the same rules as progress meta (no expiring image-cache links).

the list holds what you put on it. what a profile may see is still the
catalog's call: a client draws only the items its catalog has (a kids
profile never sees a title over its cap, even one on its list).

a movie or show you don't own is saved by its tmdb id, item_id "tmdb:<id>"
(#2845: a plex watchlist holds titles no library has). saving one never asks
for it, downloads it or watches it on the video side. once the library has
it, the list hands it out under its library id (resolve_owned).
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from core.player.progress import ProgressError, clean_item_id, clean_item_type, clean_meta

TABLE = "player_watchlist"
KINDS = ("movie", "show", "youtube")
MAX_ITEMS = 1000

_ready: set = set()

TMDB_PREFIX = "tmdb:"


def tmdb_item_id(tmdb_id: Any) -> str:
    """the item_id of a title saved by its tmdb id"""
    n = int(tmdb_id)
    if n <= 0:
        raise WatchlistError("a tmdb id is a positive number")
    return f"{TMDB_PREFIX}{n}"


def tmdb_of(item_id: Any) -> Optional[int]:
    """the tmdb id in a "tmdb:<id>" item_id, else None (a library id)"""
    text = str(item_id or "")
    if not text.startswith(TMDB_PREFIX):
        return None
    try:
        n = int(text[len(TMDB_PREFIX):])
    except ValueError:
        return None
    return n if n > 0 else None


class WatchlistError(ValueError):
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
                meta_json TEXT,
                added_at REAL NOT NULL,
                PRIMARY KEY (profile_id, item_type, item_id)
            )""")
        conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_recent ON {TABLE} (profile_id, added_at DESC)")
        conn.commit()
    _ready.add(key)


def _clean(item_type: Any, item_id: Any) -> tuple:
    try:
        kind = clean_item_type(item_type)
        ident = clean_item_id(item_id)
    except ProgressError as e:
        raise WatchlistError(str(e)) from e
    if kind not in KINDS:
        raise WatchlistError(f"a watchlist holds {', '.join(KINDS)}")
    if ident.startswith(TMDB_PREFIX):
        if kind not in ("movie", "show") or tmdb_of(ident) is None:
            raise WatchlistError("a title saved by tmdb id is a movie or show with a number, like tmdb:603")
        ident = tmdb_item_id(tmdb_of(ident))
    return kind, ident


def _row(r) -> Dict[str, Any]:
    meta = None
    if r[2]:
        try:
            meta = json.loads(r[2])
        except (TypeError, ValueError):
            meta = None
    return {"item_type": r[0], "item_id": r[1], "meta": meta, "added_at": r[3]}


def list_items(db: Any, profile_id: int) -> List[Dict[str, Any]]:
    """newest first"""
    ensure_schema(db)
    with db._get_connection() as conn:
        rows = conn.execute(
            f"SELECT item_type, item_id, meta_json, added_at FROM {TABLE} "
            "WHERE profile_id = ? ORDER BY added_at DESC LIMIT ?",
            (int(profile_id), MAX_ITEMS)).fetchall()
    return [_row(r) for r in rows]


def add(db: Any, profile_id: int, item_type: Any, item_id: Any, meta: Any = None) -> Dict[str, Any]:
    kind, ident = _clean(item_type, item_id)
    try:
        cleaned = clean_meta(meta)
    except ProgressError as e:
        raise WatchlistError(str(e)) from e
    ensure_schema(db)
    now = time.time()
    with db._get_connection() as conn:
        count = conn.execute(f"SELECT COUNT(*) FROM {TABLE} WHERE profile_id = ?", (int(profile_id),)).fetchone()[0]
        exists = conn.execute(f"SELECT 1 FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
                              (int(profile_id), kind, ident)).fetchone()
        if not exists and count >= MAX_ITEMS:
            raise WatchlistError(f"a watchlist holds at most {MAX_ITEMS} titles")
        # already on it: keep its place, refresh what it shows
        conn.execute(
            f"INSERT INTO {TABLE} (profile_id, item_type, item_id, meta_json, added_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(profile_id, item_type, item_id) DO UPDATE SET meta_json = excluded.meta_json",
            (int(profile_id), kind, ident, json.dumps(cleaned) if cleaned else None, now))
        conn.commit()
        row = conn.execute(
            f"SELECT item_type, item_id, meta_json, added_at FROM {TABLE} "
            "WHERE profile_id = ? AND item_type = ? AND item_id = ?", (int(profile_id), kind, ident)).fetchone()
    return _row(row)


def resolve_owned(items: List[Dict[str, Any]],
                  library_ids: Callable[[str, Iterable[int]], Dict[int, int]]) -> List[Dict[str, Any]]:
    """hand a title saved by tmdb id out under its library id once the
    library has it (the clients draw library titles from their catalog), and
    say which tmdb title it is. a title already on the list by its library id
    keeps that row only. library_ids(kind, tmdb ids) -> {tmdb id: library id};
    when it can't answer, the rows go out as they are."""
    wanted: Dict[str, set] = {}
    for it in items:
        t = tmdb_of(it.get("item_id"))
        if t and it.get("item_type") in ("movie", "show"):
            wanted.setdefault(it["item_type"], set()).add(t)
    if not wanted:
        return items
    owned: Dict[Tuple[str, int], int] = {}
    for kind, ids in wanted.items():
        try:
            for t, lib in (library_ids(kind, ids) or {}).items():
                owned[(kind, int(t))] = int(lib)
        except Exception:  # noqa: BLE001 - the list still goes out
            return items
    present = {(it.get("item_type"), str(it.get("item_id"))) for it in items}
    out: List[Dict[str, Any]] = []
    for it in items:
        t = tmdb_of(it.get("item_id"))
        lib = owned.get((it.get("item_type"), t)) if t else None
        if lib is None:
            out.append(dict(it, tmdb_id=t) if t else it)
            continue
        if (it["item_type"], str(lib)) in present:
            continue   # on the list twice: the library row stands
        present.add((it["item_type"], str(lib)))
        out.append(dict(it, item_id=str(lib), tmdb_id=t))
    return out


def remove_title(db: Any, profile_id: int, kind: str, tmdb_id: int, library_ids: Iterable[Any] = ()) -> int:
    """take a movie or show off the list however it was saved: by its tmdb
    id and under any of its library ids. returns the rows removed"""
    ids = [tmdb_item_id(tmdb_id)] + [str(i) for i in library_ids]
    ensure_schema(db)
    with db._get_connection() as conn:
        n = 0
        for ident in ids:
            n += conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
                              (int(profile_id), kind, ident)).rowcount
        conn.commit()
    return n


def remove(db: Any, profile_id: int, item_type: Any, item_id: Any) -> bool:
    kind, ident = _clean(item_type, item_id)
    ensure_schema(db)
    with db._get_connection() as conn:
        n = conn.execute(f"DELETE FROM {TABLE} WHERE profile_id = ? AND item_type = ? AND item_id = ?",
                         (int(profile_id), kind, ident)).rowcount
        conn.commit()
    return n > 0

