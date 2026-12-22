"""A counter that moves whenever "which artists are in the library" can change.

The artist grid works out library membership (files, monitoring, wanted
tracks, through album and track credits) on every page and every scroll: ~1s
on a 29k-artist, 311k-track library (Oct 31 2026). The answer only changes
when one of the tables below does, so triggers bump one counter on any such
change and the page keeps its member list until the counter moves.

Never stale by design: a write that could change membership bumps the counter
in the same transaction as the write. A bump that changes nothing costs one
extra recompute, never a wrong page.

Except where that recompute takes many seconds. On a 1.2M-track library the
member list takes one to three minutes, and while downloads or a reconcile run
the counter never stands still, so every page waited for a new one. There
``cached_member_ids`` answers with the last list and a background thread works
out the next (``SLOW_S``), and the list is kept on disk for the first page
after a restart.
"""

from __future__ import annotations

import threading
import time
from contextlib import closing
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

from utils.logging_config import get_logger

logger = get_logger("library2.member_version")

STATE = "lib2_member_state"

_BUMP = f"UPDATE {STATE} SET version = version + 1 WHERE id = 1"

# (table, event) pairs whose rows feed library_artist_ids_sql
_WATCHED = (
    ("lib2_track_files", "INSERT"),
    ("lib2_track_files", "DELETE"),
    ("lib2_track_files", "UPDATE OF path, file_state, owner_profile_id, track_id"),
    ("lib2_tracks", "INSERT"),
    ("lib2_tracks", "DELETE"),
    ("lib2_tracks", "UPDATE OF album_id, monitored"),
    ("lib2_albums", "INSERT"),
    ("lib2_albums", "DELETE"),
    ("lib2_albums", "UPDATE OF primary_artist_id, monitored"),
    ("lib2_artists", "INSERT"),
    ("lib2_artists", "DELETE"),
    ("lib2_artists", "UPDATE OF monitored, canonical_artist_id"),
    ("lib2_track_artists", "INSERT"),
    ("lib2_track_artists", "DELETE"),
    ("lib2_track_artists", "UPDATE"),
    # the release-artist arm's joint-album claim can rest on a primary album
    # credit (sql_util.co_lead_sql, #2142)
    ("lib2_album_artists", "INSERT"),
    ("lib2_album_artists", "DELETE"),
    ("lib2_album_artists", "UPDATE"),
    ("lib2_monitor_rules", "INSERT"),
    ("lib2_monitor_rules", "DELETE"),
    ("lib2_monitor_rules", "UPDATE"),
    ("lib2_wanted_tracks", "INSERT"),
    ("lib2_wanted_tracks", "DELETE"),
    ("lib2_wanted_tracks", "UPDATE"),
)


def _trigger_name(table: str, event: str) -> str:
    return f"trg_member_version_{table}_{event.split()[0].lower()}"


def ensure_schema(cursor: Any) -> None:
    """The counter row and its triggers. Bounded DDL, safe at every start.
    Never raises: without it the grid computes membership every time, as it
    always did."""
    try:
        cursor.execute(f"CREATE TABLE IF NOT EXISTS {STATE} ("
                       "id INTEGER PRIMARY KEY CHECK (id = 1), "
                       "version INTEGER NOT NULL DEFAULT 0)")
        cursor.execute(f"INSERT OR IGNORE INTO {STATE}(id) VALUES (1)")
        for table, event in _WATCHED:
            exists = cursor.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            if not exists:
                continue
            cursor.execute(
                f"CREATE TRIGGER IF NOT EXISTS {_trigger_name(table, event)} "
                f"AFTER {event} ON {table} BEGIN {_BUMP}; END")
    except Exception as exc:  # noqa: BLE001
        logger.error("library member counter failed (will retry next start): %s", exc)


def current_version(conn: Any) -> Optional[int]:
    """The counter, or None when it isn't there (membership is then computed
    every time)."""
    try:
        row = conn.execute(f"SELECT version FROM {STATE} WHERE id = 1").fetchone()
    except Exception:  # noqa: BLE001 - no table yet
        return None
    return int(row[0]) if row else None


T = TypeVar("T")

_cache_lock = threading.Lock()
# (file identity, key) -> (counter it was computed at, answer)
_cache: Dict[Tuple[str, Any], Tuple[int, Any]] = {}


def _db_file(conn: Any) -> str:
    try:
        for row in conn.execute("PRAGMA database_list"):
            if row[1] == "main":
                return str(row[2] or "")
    except Exception:  # noqa: BLE001, S110 - unknown file: never shared
        pass
    return ""


def _file_ident(conn: Any) -> Optional[str]:
    """The database file's identity, or None (no file: never shared). A
    restored or replaced database restarts the counter, and must not match
    answers cached from the old file."""
    db_file = _db_file(conn)
    if not db_file:
        return None
    try:
        import os
        st = os.stat(db_file)
    except OSError:
        return None
    return f"{db_file}|{st.st_dev}|{st.st_ino}"  # as the connection pool tells files apart


def cached(conn: Any, key: Any, compute: Callable[[Any], T]) -> Optional[T]:
    """``compute(conn)``, reused while the counter stands still, or None when
    there is no counter (or no file to key it by): the caller then works it out
    itself. ``key`` must name everything else the answer depends on. The
    counter is read BEFORE computing, so a write landing mid-compute leaves an
    older number behind and the next read recomputes."""
    version = current_version(conn)
    ident = _file_ident(conn) if version is not None else None
    if ident is None:
        return None
    full_key = (ident, key)
    with _cache_lock:
        hit = _cache.get(full_key)
        if hit and hit[0] == version:
            return hit[1]
    value = compute(conn)
    with _cache_lock:
        _cache[full_key] = (version, value)
    return value


#: a member list that took longer than this is served while the next is built
SLOW_S = 3.0
# a rebuild takes at most a tenth of the time between rebuilds, and a list is
# never left older than the maximum while somebody looks at it
_COST_FACTOR = 10.0
_MAX_AGE_S = 1800.0
_KEPT_GROUP = "members"


class _Slow:
    __slots__ = ("version", "ids", "at", "cost")

    def __init__(self, version: Optional[int], ids: List[int], at: float, cost: float):
        self.version, self.ids, self.at, self.cost = version, ids, at, cost


_slow: Dict[Tuple[str, str], _Slow] = {}
_refreshing: set = set()
_cold: Dict[Tuple[str, str], threading.Lock] = {}


def _select_ids(conn: Any, member_sql: str) -> List[int]:
    return [int(row[0]) for row in conn.execute(member_sql) if row[0] is not None]


def _store(conn: Any) -> Any:
    return SimpleNamespace(database_path=_db_file(conn))


def _measure(conn: Any, full_key: Tuple[str, str]) -> List[int]:
    """Work the list out and keep it, with what it cost when that was a lot."""
    version = current_version(conn)
    began = time.monotonic()
    ids = _select_ids(conn, full_key[1])
    cost = time.monotonic() - began
    with _cache_lock:
        if cost > SLOW_S:
            _cache.pop(full_key, None)
            _slow[full_key] = _Slow(version, ids, time.monotonic(), cost)
        else:
            _slow.pop(full_key, None)
            _cache[full_key] = (version, ids)
    if cost > SLOW_S:
        from core.discovery import shelf_store
        shelf_store.save(_store(conn), _KEPT_GROUP, full_key, {"ids": ids, "cost": cost})
    return ids


def _spawn(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="lib2-members-refresh", daemon=True).start()


def _refresh_in_background(full_key: Tuple[str, str]) -> None:
    with _cache_lock:
        if full_key in _refreshing:
            return
        _refreshing.add(full_key)

    def run():
        try:
            from database.music_database import get_database
            with closing(get_database()._get_connection()) as conn:
                if _file_ident(conn) == full_key[0]:
                    _measure(conn, full_key)
        except Exception as exc:  # noqa: BLE001 - the kept list stays until the next try
            logger.debug("member list refresh failed: %s", exc)
        finally:
            with _cache_lock:
                _refreshing.discard(full_key)

    _spawn(run)


def _slow_answer(full_key: Tuple[str, str], version: int) -> Optional[List[int]]:
    with _cache_lock:
        hit = _slow.get(full_key)
    if hit is None:
        return None
    if hit.version != version and \
            time.monotonic() - hit.at >= min(_MAX_AGE_S, hit.cost * _COST_FACTOR):
        _refresh_in_background(full_key)
    return hit.ids


def _kept_on_disk(conn: Any, full_key: Tuple[str, str]) -> None:
    """The list the last process worked out, as one that is due a refresh."""
    from core.discovery import shelf_store
    kept = shelf_store.load(_store(conn), _KEPT_GROUP, full_key)
    try:
        ids, cost = [int(i) for i in kept["ids"]], float(kept["cost"])
    except (KeyError, TypeError, ValueError):
        return
    with _cache_lock:
        _slow.setdefault(full_key, _Slow(None, ids, float("-inf"), cost))


def cached_member_ids(conn: Any, member_sql: str) -> Optional[List[int]]:
    """The ids ``member_sql`` selects, reused while the counter stands still,
    or None when there is no counter (or no file to key it by): the caller
    then runs the SQL itself. A list that takes over ``SLOW_S`` to work out is
    reused after the counter moved too, and renewed behind the caller."""
    version = current_version(conn)
    ident = _file_ident(conn) if version is not None else None
    if ident is None:
        return None
    full_key = (ident, member_sql)

    def known() -> Optional[List[int]]:
        with _cache_lock:
            hit = _cache.get(full_key)
        if hit and hit[0] == version:
            return hit[1]
        return _slow_answer(full_key, version)

    ids = known()
    if ids is not None:
        return ids
    # one first pass at a time: the rest wait and read what it kept
    with _cache_lock:
        cold = _cold.setdefault(full_key, threading.Lock())
    with cold:
        ids = known()
        if ids is None:
            _kept_on_disk(conn, full_key)
            ids = known()
        return ids if ids is not None else _measure(conn, full_key)


def clear() -> None:
    with _cache_lock:
        _cache.clear()
        _slow.clear()


__all__ = ["STATE", "cached", "cached_member_ids", "clear", "current_version", "ensure_schema"]
