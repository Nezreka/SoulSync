"""a profile's watchlist kept in step with its own plex, jellyfin or emby
account (#2845).

each profile links its own account per service (never the admin's list for
everyone): plex by its own plex sign-in (the account token, kept encrypted),
jellyfin and emby by the user its profile is set to. a link has a direction:

- import: what changes on the service comes here (the default)
- export: what changes here goes there
- both

titles are matched by tmdb id, never by name. a title you don't own is saved
here by its tmdb id; nothing is downloaded, requested or watched on the
video side for it.

how a sync decides, the safe way: each side's last seen list is kept (the
snapshots). a title that appeared on a side since then was added there, one
that's gone was removed there, and only those changes move, in the
directions the link allows. so a title you removed doesn't come back, a
first sync is the union of both lists (it never removes), and a side that
can't be read changes nothing. a list that shrank all at once (an empty plex
watchlist, a wiped list here) holds its removals until you confirm with
Sync anyway.

the services only do what they can: plex's watchlist holds any title;
jellyfin and emby have favorites, which only hold titles on that server, so
a title it doesn't have waits (pending) and goes over when the server has it.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from utils.logging_config import get_logger

logger = get_logger("player.watchlist_sync")

LINKS = "player_watchlist_links"
STATE = "player_watchlist_sync_state"
SERVICES = ("plex", "jellyfin")
DIRECTIONS = ("import", "export", "both")
DEFAULT_DIRECTION = "import"
AUTO_EVERY = 30 * 60          # a linked list is read this often
LOOP_EVERY = 60               # how often the worker looks for one that's due
NUDGE_DELAY = 4.0             # an edit here goes over this soon after (export)
# a side whose removals are more than this, and more than half its last list,
# waits for Sync anyway (an empty or wiped list is an accident far more often)
MASS_REMOVAL = 10

Key = Tuple[str, int]          # (movie|show, tmdb id)

_ready: set = set()


class SyncError(ValueError):
    pass


@dataclass
class Title:
    kind: str
    tmdb: int
    title: str = ""
    year: Optional[int] = None
    poster: str = ""
    key: str = ""             # the service's own id (plex rating key, jellyfin item id)

    @property
    def ident(self) -> Key:
        return (self.kind, self.tmdb)


@dataclass
class Plan:
    local_add: List[Title] = field(default_factory=list)
    local_remove: List[Title] = field(default_factory=list)
    remote_add: List[Title] = field(default_factory=list)
    remote_remove: List[Title] = field(default_factory=list)
    held_local_removals: int = 0     # waiting for Sync anyway
    held_remote_removals: int = 0
    warnings: List[str] = field(default_factory=list)

    def summary(self) -> Dict[str, Any]:
        def brief(ts):
            return [{"kind": t.kind, "tmdb_id": t.tmdb, "title": t.title, "year": t.year} for t in ts]
        return {
            "to_watchlist": brief(self.local_add),
            "off_watchlist": brief(self.local_remove),
            "to_service": brief(self.remote_add),
            "off_service": brief(self.remote_remove),
            "held": self.held_local_removals + self.held_remote_removals,
            "warnings": list(self.warnings),
        }


# ── storage ──────────────────────────────────────────────────────────────────

def ensure_schema(db: Any) -> None:
    key = str(getattr(db, "database_path", id(db)))
    if key in _ready:
        return
    with db._get_connection() as conn:
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {LINKS} (
                profile_id INTEGER NOT NULL,
                service TEXT NOT NULL,
                direction TEXT NOT NULL DEFAULT 'import',
                auto INTEGER NOT NULL DEFAULT 1,
                account_name TEXT,
                token_enc TEXT,
                token_source TEXT,
                last_run REAL,
                last_ok REAL,
                last_error TEXT,
                last_counts TEXT,
                synced_once INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                PRIMARY KEY (profile_id, service)
            )""")
        # side: local | remote | pending. remote rows keep the service's id
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS {STATE} (
                profile_id INTEGER NOT NULL,
                service TEXT NOT NULL,
                side TEXT NOT NULL,
                kind TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                remote_key TEXT,
                PRIMARY KEY (profile_id, service, side, kind, tmdb_id)
            )""")
        conn.commit()
    _ready.add(key)


def _clean_service(service: Any) -> str:
    s = str(service or "").strip().lower()
    if s not in SERVICES:
        raise SyncError(f"service must be one of {', '.join(SERVICES)}")
    return s


def _link_row(r) -> Dict[str, Any]:
    counts = None
    if r[10]:
        try:
            counts = json.loads(r[10])
        except (TypeError, ValueError):
            counts = None
    return {
        "profile_id": r[0], "service": r[1], "direction": r[2], "auto": bool(r[3]),
        "account_name": r[4], "token_enc": r[5], "token_source": r[6],
        "last_run": r[7], "last_ok": r[8], "last_error": r[9], "last_counts": counts,
        "synced_once": bool(r[11]),
    }


_LINK_COLS = ("profile_id, service, direction, auto, account_name, token_enc, token_source, "
              "last_run, last_ok, last_error, last_counts, synced_once")


def get_link(db: Any, profile_id: int, service: str) -> Optional[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        r = conn.execute(f"SELECT {_LINK_COLS} FROM {LINKS} WHERE profile_id = ? AND service = ?",
                         (int(profile_id), _clean_service(service))).fetchone()
    return _link_row(r) if r else None


def list_links(db: Any, profile_id: Optional[int] = None) -> List[Dict[str, Any]]:
    ensure_schema(db)
    with db._get_connection() as conn:
        if profile_id is None:
            rows = conn.execute(f"SELECT {_LINK_COLS} FROM {LINKS}").fetchall()
        else:
            rows = conn.execute(f"SELECT {_LINK_COLS} FROM {LINKS} WHERE profile_id = ?",
                                (int(profile_id),)).fetchall()
    return [_link_row(r) for r in rows]


def connect(db: Any, profile_id: int, service: str, *, account_name: str = "",
            token_enc: Optional[str] = None, token_source: Optional[str] = None) -> Dict[str, Any]:
    """link (or re-link) a profile's account. a re-link to a different account
    starts over (its snapshots belong to the old one); direction and auto stay"""
    service = _clean_service(service)
    ensure_schema(db)
    old = get_link(db, profile_id, service)
    with db._get_connection() as conn:
        if old is None:
            conn.execute(
                f"INSERT INTO {LINKS} (profile_id, service, direction, auto, account_name, token_enc, "
                "token_source, created_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)",
                (int(profile_id), service, DEFAULT_DIRECTION, account_name or None, token_enc,
                 token_source, time.time()))
        else:
            if (old.get("account_name") or "") != (account_name or ""):
                _clear_state(conn, profile_id, service)
                conn.execute(f"UPDATE {LINKS} SET synced_once = 0, last_counts = NULL, last_error = NULL "
                             "WHERE profile_id = ? AND service = ?", (int(profile_id), service))
            conn.execute(
                f"UPDATE {LINKS} SET account_name = ?, token_enc = ?, token_source = ? "
                "WHERE profile_id = ? AND service = ?",
                (account_name or None, token_enc, token_source, int(profile_id), service))
        conn.commit()
    return get_link(db, profile_id, service)


def update(db: Any, profile_id: int, service: str, *, direction: Any = None, auto: Any = None) -> Dict[str, Any]:
    service = _clean_service(service)
    link = get_link(db, profile_id, service)
    if link is None:
        raise SyncError("connect the account first")
    sets, args = [], []
    if direction is not None:
        d = str(direction).strip().lower()
        if d not in DIRECTIONS:
            raise SyncError(f"direction must be one of {', '.join(DIRECTIONS)}")
        sets.append("direction = ?")
        args.append(d)
        if d != link["direction"]:
            # a new direction is shown before it runs: the worker waits for
            # a sync the person started (Sync now, after the preview)
            sets.append("synced_once = 0")
    if auto is not None:
        sets.append("auto = ?")
        args.append(1 if bool(auto) else 0)
    if sets:
        with db._get_connection() as conn:
            conn.execute(f"UPDATE {LINKS} SET {', '.join(sets)} WHERE profile_id = ? AND service = ?",
                         (*args, int(profile_id), service))
            conn.commit()
    return get_link(db, profile_id, service)


def disconnect(db: Any, profile_id: int, service: str) -> bool:
    """forget the link, its token and its snapshots. the watchlist itself stays"""
    service = _clean_service(service)
    ensure_schema(db)
    with db._get_connection() as conn:
        n = conn.execute(f"DELETE FROM {LINKS} WHERE profile_id = ? AND service = ?",
                         (int(profile_id), service)).rowcount
        _clear_state(conn, profile_id, service)
        conn.commit()
    return n > 0


def forget_profile(db: Any, profile_id: int) -> None:
    """a deleted profile's links and snapshots go with it"""
    ensure_schema(db)
    with db._get_connection() as conn:
        conn.execute(f"DELETE FROM {LINKS} WHERE profile_id = ?", (int(profile_id),))
        conn.execute(f"DELETE FROM {STATE} WHERE profile_id = ?", (int(profile_id),))
        conn.commit()


def _clear_state(conn, profile_id: int, service: str) -> None:
    conn.execute(f"DELETE FROM {STATE} WHERE profile_id = ? AND service = ?", (int(profile_id), service))


def load_state(db: Any, profile_id: int, service: str) -> Tuple[Set[Key], Dict[Key, str], Set[Key]]:
    """(last local list, last remote list with keys, pending exports)"""
    ensure_schema(db)
    local: Set[Key] = set()
    remote: Dict[Key, str] = {}
    pending: Set[Key] = set()
    with db._get_connection() as conn:
        rows = conn.execute(f"SELECT side, kind, tmdb_id, remote_key FROM {STATE} "
                            "WHERE profile_id = ? AND service = ?", (int(profile_id), service)).fetchall()
    for side, kind, tmdb, key in rows:
        ident = (kind, int(tmdb))
        if side == "local":
            local.add(ident)
        elif side == "remote":
            remote[ident] = key or ""
        elif side == "pending":
            pending.add(ident)
    return local, remote, pending


def _save_state(conn, profile_id: int, service: str, *, local: Optional[Iterable[Key]] = None,
                remote: Optional[Dict[Key, str]] = None, pending: Optional[Iterable[Key]] = None) -> None:
    """replace the sides given; a side passed as None keeps what it had"""
    for side, rows in (("local", local), ("remote", remote), ("pending", pending)):
        if rows is None:
            continue
        conn.execute(f"DELETE FROM {STATE} WHERE profile_id = ? AND service = ? AND side = ?",
                     (int(profile_id), service, side))
        if side == "remote":
            data = [(int(profile_id), service, side, k[0], int(k[1]), v) for k, v in rows.items()]
        else:
            data = [(int(profile_id), service, side, k[0], int(k[1]), None) for k in rows]
        if data:
            conn.executemany(f"INSERT INTO {STATE} (profile_id, service, side, kind, tmdb_id, remote_key) "
                             "VALUES (?, ?, ?, ?, ?, ?)", data)


def _record(db: Any, profile_id: int, service: str, *, ok: bool, error: Optional[str],
            counts: Optional[Dict[str, Any]], synced: bool = False) -> None:
    now = time.time()
    with db._get_connection() as conn:
        conn.execute(
            f"UPDATE {LINKS} SET last_run = ?, last_ok = CASE WHEN ? THEN ? ELSE last_ok END, "
            "last_error = ?, last_counts = COALESCE(?, last_counts), "
            "synced_once = CASE WHEN ? THEN 1 ELSE synced_once END WHERE profile_id = ? AND service = ?",
            (now, 1 if ok else 0, now, error, json.dumps(counts) if counts is not None else None,
             1 if synced else 0, int(profile_id), service))
        conn.commit()


# ── the decision ─────────────────────────────────────────────────────────────

def plan(direction: str, local: Dict[Key, Title], remote: Dict[Key, Title],
         base_local: Set[Key], base_remote: Dict[Key, str], pending: Set[Key] = frozenset(),
         *, can_remove_remote: bool = True, force: bool = False) -> Plan:
    """what moves, from what changed on each side since the snapshots"""
    p = Plan()
    imports = direction in ("import", "both")
    exports = direction in ("export", "both")
    L, R = set(local), set(remote)
    added_here, removed_here = L - base_local, base_local - L
    added_there, removed_there = R - set(base_remote), set(base_remote) - R

    if imports:
        for k in sorted(added_there - L - (removed_here if exports else set())):
            p.local_add.append(remote[k])
        gone = sorted((removed_there & L) - added_here)
        if gone and not force and _mass(len(gone), len(base_remote), len(R)):
            p.held_local_removals = len(gone)
            p.warnings.append(f"{len(gone)} titles left the service's list at once; "
                              "nothing was removed here. Sync anyway to remove them.")
        else:
            p.local_remove.extend(local[k] for k in gone)

    if exports:
        for k in sorted(((added_here | pending) & L) - R - (removed_there if imports else set())):
            p.remote_add.append(local[k])
        if can_remove_remote:
            gone = sorted((removed_here & R) - added_there)
            if gone and not force and _mass(len(gone), len(base_local), len(L)):
                p.held_remote_removals = len(gone)
                p.warnings.append(f"{len(gone)} titles left this watchlist at once; "
                                  "nothing was removed from the service. Sync anyway to remove them.")
            else:
                p.remote_remove.extend(remote[k] for k in gone)
    return p


def _mass(removals: int, base: int, now: int) -> bool:
    """a list that emptied, or lost more than MASS_REMOVAL and half of itself"""
    if now == 0 and base >= 3:
        return True
    return removals > MASS_REMOVAL and removals * 2 > base


# ── the local side ───────────────────────────────────────────────────────────

class Library:
    """the video library's tmdb ids for library titles and back"""

    def __init__(self, video_db_provider: Optional[Callable[[], Any]] = None):
        self._provider = video_db_provider

    def _conn(self):
        if self._provider is None:
            from api.video import get_video_db
            return get_video_db()._get_connection()
        return self._provider()._get_connection()

    def tmdb_for(self, kind: str, library_ids: Iterable[Any]) -> Dict[int, int]:
        ids = [int(i) for i in library_ids if str(i).isdigit()]
        if not ids:
            return {}
        table = "movies" if kind == "movie" else "shows"
        out: Dict[int, int] = {}
        conn = self._conn()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for lib, tmdb in conn.execute(
                        f"SELECT id, tmdb_id FROM {table} WHERE id IN ({q}) AND tmdb_id IS NOT NULL", chunk):
                    if tmdb:
                        out[int(lib)] = int(tmdb)
        finally:
            conn.close()
        return out

    def library_for(self, kind: str, tmdb_ids: Iterable[Any]) -> Dict[int, int]:
        """{tmdb id: library id}; a title the library has twice gets its first row"""
        ids = sorted({int(t) for t in tmdb_ids})
        if not ids:
            return {}
        table = "movies" if kind == "movie" else "shows"
        out: Dict[int, int] = {}
        conn = self._conn()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for lib, tmdb in conn.execute(
                        f"SELECT id, tmdb_id FROM {table} WHERE tmdb_id IN ({q}) ORDER BY id DESC", chunk):
                    out[int(tmdb)] = int(lib)   # DESC: the lowest id is written last
        finally:
            conn.close()
        return out

    def library_ids_all(self, kind: str, tmdb: int) -> List[int]:
        table = "movies" if kind == "movie" else "shows"
        conn = self._conn()
        try:
            return [int(r[0]) for r in conn.execute(f"SELECT id FROM {table} WHERE tmdb_id = ?", (int(tmdb),))]
        finally:
            conn.close()

    def titles(self, kind: str, library_ids: Iterable[int]) -> Dict[int, Tuple[str, Optional[int]]]:
        ids = [int(i) for i in library_ids]
        if not ids:
            return {}
        table = "movies" if kind == "movie" else "shows"
        out: Dict[int, Tuple[str, Optional[int]]] = {}
        conn = self._conn()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for lib, title, year in conn.execute(
                        f"SELECT id, title, year FROM {table} WHERE id IN ({q})", chunk):
                    out[int(lib)] = (title or "", int(year) if year else None)
        finally:
            conn.close()
        return out


def local_titles(db: Any, profile_id: int, library: Library) -> Dict[Key, Title]:
    """the profile's movies and shows by tmdb id. a library title the library
    can't name a tmdb id for can't be matched, so it stays out of the sync"""
    from core.player import watchlist
    out: Dict[Key, Title] = {}
    by_kind: Dict[str, List[Dict[str, Any]]] = {}
    for it in watchlist.list_items(db, profile_id):
        if it["item_type"] in ("movie", "show"):
            by_kind.setdefault(it["item_type"], []).append(it)
    for kind, items in by_kind.items():
        lib_ids = [it["item_id"] for it in items if watchlist.tmdb_of(it["item_id"]) is None]
        tmdb_of_lib = library.tmdb_for(kind, lib_ids) if lib_ids else {}
        names = library.titles(kind, tmdb_of_lib.keys()) if tmdb_of_lib else {}
        for it in items:
            meta = it.get("meta") or {}
            t = watchlist.tmdb_of(it["item_id"])
            if t is not None:
                year = meta.get("subtitle")
                out[(kind, t)] = Title(kind, t, meta.get("title") or "",
                                       int(year) if str(year or "").isdigit() else None, meta.get("artwork") or "")
                continue
            lib = int(it["item_id"]) if str(it["item_id"]).isdigit() else None
            t = tmdb_of_lib.get(lib) if lib is not None else None
            if t:
                name, year = names.get(lib, ("", None))
                out.setdefault((kind, t), Title(kind, t, name, year))
    return out


def add_local(db: Any, profile_id: int, t: Title, library: Library) -> None:
    """put a title on the list: under its library id when the library has it,
    else by its tmdb id with what the service said about it"""
    from core.player import watchlist
    lib = library.library_for(t.kind, [t.tmdb]).get(t.tmdb)
    if lib is not None:
        watchlist.add(db, profile_id, t.kind, str(lib))
        return
    meta = {"title": t.title or None, "subtitle": str(t.year) if t.year else None,
            "artwork": t.poster or None, "href": f"/player/title/{t.kind}/{t.tmdb}"}
    watchlist.add(db, profile_id, t.kind, watchlist.tmdb_item_id(t.tmdb), meta)


def remove_local(db: Any, profile_id: int, t: Title, library: Library) -> None:
    from core.player import watchlist
    watchlist.remove_title(db, profile_id, t.kind, t.tmdb, library.library_ids_all(t.kind, t.tmdb))


# ── a run ────────────────────────────────────────────────────────────────────

_run_locks: Dict[Tuple[int, str], threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(profile_id: int, service: str) -> threading.Lock:
    with _locks_guard:
        return _run_locks.setdefault((int(profile_id), service), threading.Lock())


def run(db: Any, profile_id: int, service: str, *, remote_for: Callable[[Dict[str, Any]], Any],
        library: Optional[Library] = None, dry_run: bool = False, force: bool = False) -> Dict[str, Any]:
    """read both lists, decide, apply. dry_run only says what would move.
    remote_for(link) gives the service's list (core.player.watchlist_remotes)"""
    service = _clean_service(service)
    link = get_link(db, profile_id, service)
    if link is None:
        raise SyncError("connect the account first")
    library = library or Library()
    lock = _lock_for(profile_id, service)
    if not lock.acquire(blocking=False):
        return {"status": "busy"}
    try:
        try:
            remote_side = remote_for(link)
            remote = {t.ident: t for t in remote_side.fetch()}
            local = local_titles(db, profile_id, library)
        except Exception as e:  # noqa: BLE001 - a side that can't be read changes nothing
            msg = _plain_error(e)
            logger.warning("watchlist sync %s for profile %s couldn't read: %s", service, profile_id, msg)
            if not dry_run:
                _record(db, profile_id, service, ok=False, error=msg, counts=None)
            return {"status": "error", "error": msg}
        base_local, base_remote, pending = load_state(db, profile_id, service)
        p = plan(link["direction"], local, remote, base_local, base_remote, pending,
                 can_remove_remote=bool(getattr(remote_side, "can_remove", True)), force=force)
        if dry_run:
            return {"status": "preview", "first_sync": not link["synced_once"], **p.summary(),
                    "counts": {"here": len(local), "there": len(remote)}}
        return _apply(db, profile_id, service, link, p, local, remote, base_local, base_remote,
                      remote_side, library)
    finally:
        lock.release()


def _apply(db, profile_id, service, link, p: Plan, local, remote, base_local, base_remote,
           remote_side, library) -> Dict[str, Any]:
    errors: List[str] = []
    now_local = dict(local)
    now_remote = {k: t.key for k, t in remote.items()}
    still_pending: Set[Key] = set()
    unavailable = 0
    added_there = 0

    for t in p.local_add:
        try:
            add_local(db, profile_id, t, library)
            now_local[t.ident] = t
        except Exception as e:  # noqa: BLE001
            errors.append(f"couldn't add {t.title or t.tmdb}: {_plain_error(e)}")
    for t in p.local_remove:
        try:
            remove_local(db, profile_id, t, library)
            now_local.pop(t.ident, None)
        except Exception as e:  # noqa: BLE001
            errors.append(f"couldn't remove {t.title or t.tmdb}: {_plain_error(e)}")
    for t in p.remote_add:
        try:
            key = remote_side.add(t)
        except Exception as e:  # noqa: BLE001
            errors.append(f"couldn't add {t.title or t.tmdb} to {service}: {_plain_error(e)}")
            still_pending.add(t.ident)
            continue
        if key:
            now_remote[t.ident] = str(key)
            added_there += 1
        else:
            unavailable += 1          # the service doesn't have it: tried again next time
            still_pending.add(t.ident)
    for t in p.remote_remove:
        try:
            remote_side.remove(t)
            now_remote.pop(t.ident, None)
        except Exception as e:  # noqa: BLE001
            errors.append(f"couldn't remove {t.title or t.tmdb} from {service}: {_plain_error(e)}")

    with db._get_connection() as conn:
        _save_state(conn, profile_id, service,
                    # a held side keeps its old snapshot so its removals are asked again
                    local=None if p.held_remote_removals else set(now_local),
                    remote=None if p.held_local_removals else now_remote,
                    pending=still_pending & set(now_local))
        conn.commit()
    counts = {
        "added_here": len(p.local_add), "removed_here": len(p.local_remove),
        "added_there": added_there, "not_on_service": unavailable,
        "removed_there": len(p.remote_remove), "waiting": len(still_pending & set(now_local)),
        "held": p.held_local_removals + p.held_remote_removals,
        "here": len(now_local), "there": len(now_remote),
    }
    error = "; ".join(errors[:3]) if errors else None
    warning = " ".join(p.warnings) or None
    _record(db, profile_id, service, ok=not errors, error=error or warning, counts=counts, synced=True)
    logger.info("watchlist sync %s profile %s: %s", service, profile_id, counts)
    return {"status": "ok" if not errors else "partial", "counts": counts,
            "warnings": p.warnings, "errors": errors}


def _plain_error(e: Exception) -> str:
    text = str(e) or type(e).__name__
    return text[:300]


# ── the worker: auto syncs, and an edit here going over soon after ───────────

class Worker:
    def __init__(self, db_provider: Callable[[], Any], remote_for: Callable[[Dict[str, Any]], Any],
                 enabled: Callable[[], bool]):
        self._db = db_provider
        self._remote_for = remote_for
        self._enabled = enabled
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._nudged: Dict[int, float] = {}
        self._nudge_lock = threading.Lock()

    @property
    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="watchlist-sync", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)

    def nudge(self, profile_id: int) -> None:
        with self._nudge_lock:
            self._nudged[int(profile_id)] = time.time() + NUDGE_DELAY
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.clear()
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the worker never dies of a bad link
                logger.exception("watchlist sync pass failed")
            with self._nudge_lock:
                soonest = min(self._nudged.values(), default=None)
            wait = LOOP_EVERY if soonest is None else max(0.5, min(LOOP_EVERY, soonest - time.time()))
            self._wake.wait(wait)

    def tick(self, now: Optional[float] = None) -> int:
        """run what's due; returns how many ran"""
        now = time.time() if now is None else now
        if not self._enabled():
            return 0
        with self._nudge_lock:
            due_nudges = {p for p, at in self._nudged.items() if at <= now}
            for p in due_nudges:
                self._nudged.pop(p, None)
        db = self._db()
        ran = 0
        for link in list_links(db):
            if not link["synced_once"]:
                continue   # its first sync (or first in a new direction) is the person's, after the preview
            nudged = link["profile_id"] in due_nudges and link["direction"] in ("export", "both")
            stale = link["auto"] and (now - (link["last_run"] or 0)) >= AUTO_EVERY
            if not (nudged or stale):
                continue
            try:
                run(db, link["profile_id"], link["service"], remote_for=self._remote_for)
                ran += 1
            except Exception:  # noqa: BLE001
                logger.exception("watchlist sync %s for profile %s failed", link["service"], link["profile_id"])
        return ran


_worker: Optional[Worker] = None
_worker_lock = threading.Lock()


def get_worker() -> Optional[Worker]:
    return _worker


def ensure_started(db_provider: Callable[[], Any]) -> Worker:
    """start the worker once (web_server at boot)"""
    global _worker
    from core.player import watchlist_remotes
    with _worker_lock:
        if _worker is None:
            _worker = Worker(db_provider, watchlist_remotes.remote_for, watchlist_remotes.sync_allowed)
        _worker.start()
        return _worker


def stop() -> None:
    w = _worker
    if w is not None:
        w.stop()


def nudge(profile_id: int) -> None:
    """an edit to the list here: a link that exports takes it over soon"""
    w = _worker
    if w is not None and w.running:
        w.nudge(profile_id)
