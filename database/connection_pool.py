"""Reuse SQLite connections instead of opening a new one for every database call.

``MusicDatabase._get_connection`` used to open, set up and close a connection per
call (about 2.5k call sites). Every fresh connection parses the whole schema
before its first statement (about 2 ms with this schema), and closing the last
open connection checkpoints and deletes the -wal and -shm, which the next call
then creates again. A loop that makes one call per item pays for all of it every
time, against 0.004 ms for the query itself.

This keeps a few idle connections per database file and hands out a thin proxy
around one, so the callers' existing code (``conn.close()``, ``with conn:``,
``conn.cursor()``, never closing at all) keeps its meaning:

- close() ends the caller's use of the connection: pending cursors are closed, an
  open transaction is rolled back (what closing a connection did), and the
  connection goes back to the pool. Using the proxy afterwards raises
  ``sqlite3.ProgrammingError`` like a closed connection does.
- ``with conn:`` still only commits or rolls back; it never closed the connection.
- A proxy that is garbage collected without close() returns its connection only
  when no cursor made through it is still alive. Every cursor made through the
  proxy holds the proxy, so a cursor that outlives the caller's ``conn`` keeps
  its connection, and the connection goes back once the last cursor is gone
  (#2221: before that, ``with conn: cursor = conn.cursor()`` dropped conn first
  and lost the connection on every call). The finalizer never takes the pool lock: it rolls back an open
  transaction and queues the connection, and the next acquire or close puts it
  back. Garbage collection runs on whatever thread allocates, including one
  inside ``with _lock:``, and a finalizer that took the (non-reentrant) lock
  there deadlocked that thread on itself and every request behind it (Nov 3
  2026, all 32 request threads stuck on acquire's lock).
- A connection is handed to one caller at a time. It is reused only while the
  database file is still the same file (a restored or replaced file is reopened),
  and only after what a caller can leave behind is undone: an open transaction,
  TEMP tables, views and triggers, row_factory, text_factory, foreign_keys,
  busy_timeout, analysis_limit, isolation_level, and the authorizer, progress
  and trace hooks. Anything else a caller changes on a connection it gets from
  here (an ATTACHed database, another PRAGMA) would outlive the call; nothing in
  the code base does. create_function re-registers the same function, so it is
  harmless.
- One thing can't be undone: the last inserted id. After an INSERT that inserted
  nothing (OR IGNORE, ON CONFLICT), ``cursor.lastrowid`` is 0 on a new connection
  and somebody else's row on a reused one. Look at ``rowcount`` first, or read the
  id back by its key.
- The pool is small and shared by all threads (MAX_IDLE per file, MAX_IDLE_TOTAL
  across files, least recently used file evicted first), so it costs a few open
  file descriptors and some memory however many threads the server runs: up to
  6 MB for a video connection, under 1 MB for a games or image index one. Pooled
  connections are opened with check_same_thread=False because they move between
  threads; each is used by one thread at a time, which is what SQLite's serialized
  mode (``sqlite3.threadsafety == 3``) requires.

``SOULSYNC_DB_POOL=0`` turns it off. In-memory and URI databases are never pooled.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import weakref
from collections import OrderedDict, deque
from time import perf_counter
from typing import Any, Callable, List, Optional

from database import timings

ENABLED = os.environ.get("SOULSYNC_DB_POOL", "1").strip().lower() not in ("0", "false", "no", "off")
try:
    MAX_IDLE = max(1, int(os.environ.get("SOULSYNC_DB_POOL_MAX", "8")))
except ValueError:
    MAX_IDLE = 8
# across every file: a process that opens many databases (the test suite makes
# hundreds of temp ones) must not keep 8 idle connections to each of them. room
# for the four the app keeps open: music, video, games and the image index. with
# 16 they pushed each other's out, and music reopened three times as often
try:
    MAX_IDLE_TOTAL = max(1, int(os.environ.get("SOULSYNC_DB_POOL_MAX_TOTAL", "32")))
except ValueError:
    MAX_IDLE_TOTAL = 32

# a wal that grew in a busy moment is cut back to this once it has been folded in.
# kept connections need it: the file only goes away when the last one closes
WAL_LIMIT_BYTES = 64 * 1024 * 1024

_lock = threading.Lock()
# least recently returned file first, so the cap evicts the one nobody is using
_idle: "OrderedDict[str, List[_Slot]]" = OrderedDict()

# PRAGMAs a caller sets on its connection that would otherwise carry over to the
# next one: insert_or_update_media_track drops busy_timeout to 10s, the planner
# stats refresh sets analysis_limit
_RESET_PRAGMAS = ("busy_timeout", "analysis_limit")
# what a connection was left with: temp objects, foreign keys, then _RESET_PRAGMAS
_STATE_SQL = (
    "SELECT EXISTS(SELECT 1 FROM sqlite_temp_master WHERE type IN ('table', 'view', 'trigger')), "
    + ", ".join(f"(SELECT * FROM pragma_{name})" for name in ("foreign_keys", *_RESET_PRAGMAS)))

# every proxy handed out and not yet given back, so the lock watchdog can name
# the thread sitting on an open write transaction instead of dumping every stack
_checked_out: "weakref.WeakSet[PooledConnection]" = weakref.WeakSet()

# plain counters for diagnostics and tests; not locked on purpose, approximate is fine
stats = {"hits": 0, "misses": 0, "discarded": 0, "kept_by_cursor": 0, "overflow_closed": 0,
         "deferred": 0, "gate_reused": 0, "gc_collected": 0, "reclaimed": 0}

# how many new connections may be set up at once, across every file. a slow
# opener (a locked file, a stuck mount) must not stall everyone else, so a
# thread that waits longer than OPEN_GATE_WAIT seconds opens anyway.
try:
    MAX_OPENING = max(1, int(os.environ.get("SOULSYNC_DB_POOL_OPENING", "2")))
except ValueError:
    MAX_OPENING = 2
OPEN_GATE_WAIT = 0.5
_open_gate = threading.BoundedSemaphore(MAX_OPENING)

# database file -> what runs on a connection just before it commits, with how
# long the transaction has been open (field_history.stamp says who wrote what).
# it must not raise and must not commit
before_commit: "dict[str, Callable[[sqlite3.Connection, float], None]]" = {}

# connections their proxies' finalizers dropped, waiting to be put back outside
# the lock. deque.append/popleft are atomic, so a finalizer can push here from
# anywhere, even from inside a ``with _lock:`` block on its own thread
_deferred: "deque[tuple]" = deque()

# A deferred slot is temporarily neither queued nor idle while another thread
# resets it. A discard must account for that open file handle too.
_reset_done = threading.Condition(_lock)
_resetting: dict[object, str] = {}


class _Slot:
    """A connection and what it must still look like to be handed out again."""

    __slots__ = ("raw", "ident", "row_factory", "isolation_level", "text_factory", "pragmas")

    def __init__(self, raw: sqlite3.Connection, ident: Optional[tuple]):
        self.raw = raw
        self.ident = ident
        self.row_factory = raw.row_factory
        self.isolation_level = raw.isolation_level
        self.text_factory = raw.text_factory
        self.pragmas = {name: raw.execute(f"PRAGMA {name}").fetchone()[0] for name in _RESET_PRAGMAS}


def _file_ident(path: str) -> Optional[tuple]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _poolable_path(path: Any) -> Optional[str]:
    if not ENABLED:
        return None
    p = os.fspath(path) if path is not None else ""
    if not p or p == ":memory:" or p.startswith("file:") or p.startswith(":"):
        return None
    return p


def use_wal(conn: sqlite3.Connection) -> None:
    """wal mode, and commits that don't wait for the disk.

    The mode is in the file: setting it takes a lock, reading it doesn't.
    ``synchronous`` isn't, every new connection starts at FULL. NORMAL is safe
    with wal only: a power cut can cost the last seconds, never the file. A
    share that can't do wal keeps FULL."""
    mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    if mode != "wal":
        mode = str(conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]).lower()
    if mode == "wal":
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute(f"PRAGMA journal_size_limit = {WAL_LIMIT_BYTES}")


def _close_quietly(raw: sqlite3.Connection) -> None:
    try:
        raw.close()
    except sqlite3.Error:
        pass


# A statement slower than this is logged with its SQL and the code that ran
# it, once per statement per SLOW_SQL_REPEAT_SECONDS. Most SQL is built inside
# functions, where no static sweep can plan it; this finds the slow ones as
# they run (Oct 31 2026: a 126s query on a loop had sat in a worker unseen).
SLOW_SQL_SECONDS = 1.0
SLOW_SQL_REPEAT_SECONDS = 600.0
_slow_sql_seen: dict = {}
_slow_sql_lock = threading.Lock()


def _note_slow(sql: Any, elapsed: float) -> None:
    if elapsed < SLOW_SQL_SECONDS:
        return
    text = " ".join(str(sql or "").split())
    key = text[:300]
    now = perf_counter()
    with _slow_sql_lock:
        last = _slow_sql_seen.get(key)
        if last is not None and now - last < SLOW_SQL_REPEAT_SECONDS:
            return
        _slow_sql_seen[key] = now
        if len(_slow_sql_seen) > 2000:
            _slow_sql_seen.clear()
    try:
        import traceback
        here = __file__.replace("\\", "/").rsplit("/", 1)[-1]
        caller = next((f for f in reversed(traceback.extract_stack()[:-2])
                       if not f.filename.replace("\\", "/").endswith(here)), None)
        where = (f"{caller.filename.replace(chr(92), '/').rsplit('SoulSync/', 1)[-1]}:"
                 f"{caller.lineno} {caller.name}") if caller else "?"
        from utils.logging_config import get_logger
        get_logger("slow_sql").warning("slow query %.1fs at %s: %s", elapsed, where, text[:600])
    except Exception:  # noqa: BLE001, S110 - a diagnostic never breaks a query
        pass


def _statement_starts(cur: sqlite3.Cursor, sql: Any, started: float) -> Any:
    """note on the cursor's proxy that a statement is running, and forget a
    transaction that ended since its last one (commit() goes straight to the
    connection). returns the proxy, or None for a cursor outside the pool."""
    proxy = getattr(cur, "_pool_proxy", None)
    if proxy is None:
        return None
    try:
        in_tx = cur.connection.in_transaction
        object.__setattr__(proxy, "_in_tx", in_tx)
        if not in_tx:
            object.__setattr__(proxy, "_tx_since", None)
        object.__setattr__(proxy, "_running", (started, sql))
        # the thread using it now: a connection handed to a worker belongs to
        # the worker, and reclaim_abandoned only frees one whose user is gone
        user = threading.current_thread()
        if proxy._owner_thread() is not user:
            object.__setattr__(proxy, "_owner_thread", weakref.ref(user))
    except Exception:  # noqa: BLE001 - bookkeeping never breaks a query
        return None
    return proxy


_COMMITS = ("COMMIT", "END")


def _about_to_commit(proxy: Any) -> None:
    """a transaction is about to be committed: run the file's hook"""
    hook = before_commit.get(proxy._path)
    raw = proxy._slot.raw
    if hook is not None and raw.in_transaction:
        since = proxy._tx_since
        hook(raw, perf_counter() - since if since is not None else 0.0)


def _statement_ends(cur: sqlite3.Cursor, proxy: Any, sql: Any, started: float) -> None:
    """the statement is done. when it opened a transaction, that is when the
    transaction started: the watchdog's age is the transaction's, not the
    connection's (a worker that keeps one connection for minutes showed as a
    holder of minutes)."""
    if proxy is None:
        return
    try:
        object.__setattr__(proxy, "_running", None)
        in_tx = cur.connection.in_transaction
        object.__setattr__(proxy, "_in_tx", in_tx)
        if in_tx:
            if proxy._tx_since is None:
                object.__setattr__(proxy, "_tx_since", started)
                object.__setattr__(proxy, "_tx_sql", " ".join(str(sql or "").split())[:120])
        else:
            if proxy._tx_since is not None:
                timings.record("transaction", proxy._tx_since)
            object.__setattr__(proxy, "_tx_since", None)
    except Exception:  # noqa: BLE001, S110 - bookkeeping never breaks a query
        pass


class _TimedCursor(sqlite3.Cursor):
    """A cursor that reports statements slower than SLOW_SQL_SECONDS. Two
    clock reads a call; the SQL is only formatted for a slow one. It also
    tells its pooled connection when a statement runs and when a transaction
    began, for the lock watchdog."""

    def execute(self, *args: Any, **kwargs: Any) -> "_TimedCursor":
        started = perf_counter()
        sql = args[0] if args else kwargs.get("sql")
        proxy = _statement_starts(self, sql, started)
        if proxy is not None and str(sql or "").lstrip()[:6].upper().startswith(_COMMITS):
            _about_to_commit(proxy)
        try:
            return super().execute(*args, **kwargs)
        finally:
            _statement_ends(self, proxy, sql, started)
            self._sql = sql
            self._exec_s = perf_counter() - started
            _note_slow(self._sql, self._exec_s)

    def executemany(self, *args: Any, **kwargs: Any) -> "_TimedCursor":
        started = perf_counter()
        sql = args[0] if args else kwargs.get("sql")
        proxy = _statement_starts(self, sql, started)
        try:
            return super().executemany(*args, **kwargs)
        finally:
            _statement_ends(self, proxy, sql, started)
            _note_slow(sql, perf_counter() - started)

    def executescript(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        # python commits what is open before it runs a script
        proxy = getattr(self, "_pool_proxy", None)
        if proxy is not None:
            _about_to_commit(proxy)
        return super().executescript(*args, **kwargs)

    def fetchall(self) -> list:
        started = perf_counter()
        try:
            return super().fetchall()
        finally:
            spent = perf_counter() - started
            # the work of a big SELECT can land here rather than in execute
            if spent >= SLOW_SQL_SECONDS:
                _note_slow(getattr(self, "_sql", "?"), spent + getattr(self, "_exec_s", 0.0))


class PooledConnection:
    """What ``_get_connection`` returns. Looks like a sqlite3.Connection to callers."""

    __slots__ = ("_slot", "_path", "_cursors", "_released", "_owner", "_owner_thread", "_since",
                 "_tx_since", "_tx_sql", "_running", "_in_tx", "__weakref__")

    def __init__(self, slot: _Slot, path: str):
        object.__setattr__(self, "_slot", slot)
        object.__setattr__(self, "_path", path)
        object.__setattr__(self, "_cursors", [])
        object.__setattr__(self, "_released", False)
        object.__setattr__(self, "_owner", threading.current_thread().name)
        # the thread itself, weakly, then whichever thread last ran a statement
        # on it: a transaction whose thread has ended is never finished (#2626)
        object.__setattr__(self, "_owner_thread", weakref.ref(threading.current_thread()))
        object.__setattr__(self, "_since", perf_counter())
        # set by _TimedCursor: when the open transaction began and the
        # statement that began it, and the statement running right now
        object.__setattr__(self, "_tx_since", None)
        object.__setattr__(self, "_tx_sql", None)
        object.__setattr__(self, "_running", None)
        # the transaction state as the owner thread last saw it. the watchdog
        # reads this, never the connection: from sqlite 3.51 asking a
        # connection whether it is in a transaction waits for the statement
        # running on it, so the watchdog froze for as long as the very write
        # it was reporting (#2584, found testing the new sqlite)
        object.__setattr__(self, "_in_tx", False)
        try:
            _checked_out.add(self)
        except TypeError:  # pragma: no cover - a WeakSet always takes a slotted proxy
            pass

    # -- delegation ----------------------------------------------------------
    def _raw(self) -> sqlite3.Connection:
        if self._released:
            raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
        return self._slot.raw

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._raw(), name, value)

    def _track(self, cur: sqlite3.Cursor) -> sqlite3.Cursor:
        self._cursors.append(weakref.ref(cur))
        # the cursor keeps its proxy alive. the common shape is
        # `with self._get_connection() as conn: cursor = conn.cursor(); ...; return`,
        # and a function's locals are dropped in order, conn before cursor: the
        # proxy was finalized while its cursor was still alive, so the
        # connection was never reused and every such call opened a fresh one
        # with all its pragmas (#2221: hundreds of ms each on a big database).
        # holding the proxy here means it is finalized after the cursor, with
        # no live cursor left, and its connection goes back to the pool.
        try:
            cur._pool_proxy = self
        except AttributeError:  # a caller's own cursor factory without a __dict__
            pass
        if len(self._cursors) > 64:  # a long-lived connection must not grow this without bound
            self._cursors[:] = [r for r in self._cursors if r() is not None]
        return cur

    def cursor(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        if not args and "factory" not in kwargs:
            args = (_TimedCursor,)
        return self._track(self._raw().cursor(*args, **kwargs))

    def execute(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        return self._track(self._raw().cursor(_TimedCursor)).execute(*args, **kwargs)

    def executemany(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        return self._track(self._raw().cursor(_TimedCursor)).executemany(*args, **kwargs)

    def executescript(self, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
        return self._track(self._raw().cursor(_TimedCursor)).executescript(*args, **kwargs)

    # `with conn:` commits or rolls back and never closed the connection; keep that,
    # and hand back the proxy, not the raw connection sqlite3 would return.
    def __enter__(self) -> "PooledConnection":
        self._raw()
        return self

    def __exit__(self, *exc: Any) -> Optional[bool]:
        try:
            if not exc or exc[0] is None:
                self._raw()
                _about_to_commit(self)
            return self._raw().__exit__(*exc)
        finally:
            self._tx_ended()

    def commit(self) -> None:
        try:
            self._raw()
            _about_to_commit(self)
            self._raw().commit()
        finally:
            self._tx_ended()

    def rollback(self) -> None:
        try:
            self._raw().rollback()
        finally:
            self._tx_ended()

    def _tx_ended(self) -> None:
        """on the owner thread, after commit/rollback: what the watchdog reads"""
        try:
            in_tx = self._slot.raw.in_transaction
        except Exception:  # noqa: BLE001 - a closed connection holds nothing
            in_tx = False
        object.__setattr__(self, "_in_tx", in_tx)
        if not in_tx:
            if self._tx_since is not None:
                timings.record("transaction", self._tx_since)
            object.__setattr__(self, "_tx_since", None)

    # -- release ---------------------------------------------------------------
    def close(self) -> None:
        if self._released:
            return
        for ref in self._cursors:
            cur = ref()
            if cur is not None:
                try:
                    cur.close()
                except sqlite3.Error:
                    pass
        self._cursors.clear()
        self._give_back()

    def _live_cursor(self) -> bool:
        return any(ref() is not None for ref in self._cursors)

    def _give_back(self) -> None:
        object.__setattr__(self, "_released", True)
        _return_slot(self._slot, self._path)
        _drain_deferred()

    def __del__(self) -> None:
        # never the pool lock here: a finalizer runs wherever garbage collection
        # does, including inside another ``with _lock:`` on this same thread
        try:
            if self._released:
                return
            object.__setattr__(self, "_released", True)
            if self._live_cursor():
                # a cursor still needs this connection; it keeps it alive on its own
                stats["kept_by_cursor"] += 1
                return
            raw = self._slot.raw
            try:
                # an abandoned write transaction must not hold the database's
                # write lock until the queue is drained
                if raw.in_transaction:
                    raw.rollback()
            except sqlite3.Error:
                _close_quietly(raw)
                return
            _deferred.append((self._slot, self._path))
            stats["deferred"] += 1
        except Exception:  # noqa: BLE001, S110 - never raise from a finalizer
            pass


def _return_slot(slot: "_Slot", path: str) -> None:
    """Undo what a caller can leave on a connection and put it back in the
    idle pool (or close it). Never called from a finalizer."""
    raw = slot.raw
    try:
        if raw.in_transaction:
            raw.rollback()
        # per-connection hooks a caller may have installed; a fresh connection had none
        raw.set_authorizer(None)
        raw.set_progress_handler(None, 0)
        raw.set_trace_callback(None)
        if raw.isolation_level != slot.isolation_level:
            raise sqlite3.ProgrammingError("isolation_level changed")
        if raw.row_factory is not slot.row_factory:
            raw.row_factory = slot.row_factory
        if raw.text_factory is not slot.text_factory:
            raw.text_factory = slot.text_factory
        # TEMP tables, views and triggers live as long as their connection; callers
        # such as MusicDatabase._temp_key_set rely on them going away with it
        #
        # everything there is to undo, asked in one statement: with other threads
        # busy each statement waits its turn again, and a page that opens the
        # database once per profile spent most of 40 s in these checks (#2816)
        state = raw.execute(_STATE_SQL).fetchone()
        temp = raw.execute(
            "SELECT type, name FROM sqlite_temp_master WHERE type IN ('table', 'view', 'trigger')"
        ).fetchall() if state[0] else ()
        for kind, name in temp:
            if kind == "trigger":
                raw.execute('DROP TRIGGER IF EXISTS temp."%s"' % name.replace('"', '""'))
        for kind, name in temp:
            if kind != "trigger":
                raw.execute('DROP %s IF EXISTS temp."%s"' % (kind.upper(), name.replace('"', '""')))
        if state[1] != 1:
            raw.execute("PRAGMA foreign_keys = ON")
        for name, now in zip(_RESET_PRAGMAS, state[2:], strict=True):
            if now != slot.pragmas[name]:
                raw.execute(f"PRAGMA {name} = {int(slot.pragmas[name])}")
    except sqlite3.Error:
        stats["discarded"] += 1
        _close_quietly(raw)
        return
    evicted: List[_Slot] = []
    with _lock:
        bucket = _idle.setdefault(path, [])
        _idle.move_to_end(path)
        if len(bucket) >= MAX_IDLE:
            evicted.append(slot)
        else:
            bucket.append(slot)
            total = sum(len(b) for b in _idle.values())
            while total > MAX_IDLE_TOTAL:
                oldest_path = next(iter(_idle))
                oldest = _idle[oldest_path]
                evicted.append(oldest.pop(0))
                total -= 1
                if not oldest:
                    del _idle[oldest_path]
    for gone in evicted:
        stats["overflow_closed"] += 1
        _close_quietly(gone.raw)


def _drain_deferred() -> None:
    """Put back the connections finalizers queued. Runs outside the lock; a
    finalizer that fires in here only queues another one."""
    while _deferred:
        token = object()
        with _lock:
            try:
                slot, path = _deferred.popleft()
            except IndexError:
                return
            _resetting[token] = path
        try:
            _return_slot(slot, path)
        except Exception:  # noqa: BLE001 - one bad connection must not stop the rest
            _close_quietly(slot.raw)
        finally:
            with _reset_done:
                del _resetting[token]
                _reset_done.notify_all()


def _take_idle(p: str, ident: Optional[tuple]) -> "Optional[_Slot]":
    """An idle connection for ``p`` that is still the same file, or None."""
    while True:
        with _lock:
            bucket = _idle.get(p)
            slot = bucket.pop() if bucket else None
            if bucket is not None and not bucket:
                del _idle[p]
        if slot is None:
            return None
        if slot.ident is not None and slot.ident == ident:
            return slot
        stats["discarded"] += 1
        _close_quietly(slot.raw)


def acquire(path: Any, opener: Callable[[bool], sqlite3.Connection]):
    """A connection for ``path``: an idle one when it is still valid, else a new
    one from ``opener(check_same_thread)``. Paths that are not poolable get the
    plain connection, opened the way it always was."""
    p = _poolable_path(path)
    if p is None:
        return opener(True)
    started = perf_counter()
    try:
        return _checkout(p, opener)
    finally:
        timings.record("checkout", started)


def _checkout(p, opener):
    _drain_deferred()
    ident = _file_ident(p)
    slot = _take_idle(p, ident)
    if slot is not None:
        stats["hits"] += 1
        return PooledConnection(slot, p)
    # a new connection parses the whole schema (~700 objects, ~8 ms alone).
    # opened all at once they slow each other down: 32 threads opening
    # together took 660 ms each on average and managed half the opens a
    # second of two at a time (#2253). so only a few open at once, and a
    # thread that waited takes a connection someone gave back meanwhile.
    # the gate it took is the one it gives back, even if the module's was swapped
    gate = _open_gate
    waiting = perf_counter()
    gated = gate.acquire(timeout=OPEN_GATE_WAIT)
    try:
        timings.record("open_gate", waiting)
        if gated:
            _drain_deferred()
            slot = _take_idle(p, ident)
            if slot is not None:
                stats["hits"] += 1
                stats["gate_reused"] += 1
                return PooledConnection(slot, p)
        stats["misses"] += 1
        opening = perf_counter()
        try:
            raw = opener(False)
        finally:
            timings.record("open", opening)
    finally:
        if gated:
            gate.release()
    return PooledConnection(_Slot(raw, ident), p)


def _first_write(sql: Any) -> bool:
    """a statement python begins a transaction for (legacy isolation): seen
    running with no transaction yet, it is that transaction's first write"""
    head = str(sql or "").lstrip().split(None, 1)
    return bool(head) and head[0].upper() in ("INSERT", "UPDATE", "DELETE", "REPLACE")


def _reads_only(sql: Any) -> bool:
    """a statement that can't take the write lock outside a transaction"""
    head = str(sql or "").lstrip().split(None, 1)
    return bool(head) and head[0].upper() in ("SELECT", "PRAGMA", "EXPLAIN", "VALUES")


def open_transactions(min_age: float = 0.0, path: Any = None) -> List[dict]:
    """checked-out connections with a transaction open, oldest first: the
    thread that took the connection, how long the transaction has been open
    (since the statement that began it, when a pooled cursor ran it; else
    since the connection was taken), and the file. a write transaction here
    is what every other writer is queued behind.

    ``began_with`` is that first statement: one that only wrote a TEMP table
    holds no lock on the database. ``running_s``/``running`` are the
    statement running now, also listed with no transaction open at all: an
    autocommit statement such as ANALYZE holds the write lock while it runs,
    and sqlite reports no transaction for it (it was invisible here, dec 3).

    ``path`` asks about one database only: every file has a write lock of its
    own, so nothing on another one is what its writers wait for."""
    now = perf_counter()
    wanted = os.fspath(path) if path is not None else None
    found = []
    for proxy in list(_checked_out):
        try:
            if proxy._released or (wanted is not None and proxy._path != wanted):
                continue
            # what the owner thread last saw, never the connection itself (it
            # waits for the statement running on it from sqlite 3.51, #2584)
            in_tx = bool(proxy._in_tx)
            running = proxy._running
        except Exception:  # noqa: BLE001, S112 - a closed or moving connection is not a holder
            continue
        if not in_tx and (running is None or _reads_only(running[1])):
            continue
        # a transaction whose first statement is still running has no start
        # yet: that statement is waiting for the lock, or writing. it used to
        # be aged from when the connection was taken, and an import worker
        # that keeps one connection for a batch showed as the oldest "holder"
        # while it waited at its first UPDATE (#2579). aged by the statement
        # now, and listed after the transactions that already hold one
        waiting = bool(running is not None and proxy._tx_since is None
                       and (in_tx or _first_write(running[1])))
        in_tx = in_tx or waiting
        if waiting:
            age = now - running[0]
        elif in_tx:
            age = now - (proxy._tx_since if proxy._tx_since is not None else proxy._since)
        else:
            age = now - running[0]
        if age < min_age:
            continue
        entry = {"thread": proxy._owner, "age_s": round(age, 1),
                 "path": os.path.basename(proxy._path), "in_transaction": bool(in_tx)}
        if waiting:
            entry["waiting"] = True
        if in_tx and proxy._tx_sql:
            entry["began_with"] = proxy._tx_sql
        if running is not None:
            entry["running_s"] = round(now - running[0], 1)
            entry["running"] = " ".join(str(running[1] or "").split())[:120]
        found.append(entry)
    # the ones that hold something first, oldest first; the waiters after
    return sorted(found, key=lambda h: (bool(h.get("waiting")), -h["age_s"]))


def _owner_alive(proxy: "PooledConnection") -> bool:
    try:
        thread = proxy._owner_thread()
    except Exception:  # noqa: BLE001 - unknown counts as alive: never reclaim on a guess
        return True
    return thread is not None and thread.is_alive()


ABANDONED_MIN_AGE = 60.0


def reclaim_abandoned(min_age: float = ABANDONED_MIN_AGE, *, collect: bool = True) -> List[dict]:
    """Free the write lock from transactions nobody can finish (#2626).

    Two ways a pooled connection keeps a transaction with no one left to end it:

    - its proxy is cyclic garbage (a caught exception's traceback holds the
      frame that held ``conn``). Its finalizer rolls back, but only when the
      garbage collector gets to it, and on a big heap a full collection can be
      hours away. ``gc.collect()`` runs it now.
    - the thread that last used it has ended without closing it.

    Only the second is rolled back here, and only when that thread is gone,
    nothing is running on the connection, and the transaction is at least
    ``min_age`` old. The proxy is closed as it is reclaimed, so any later use
    raises like a closed connection instead of losing writes quietly. A live
    thread's transaction is never touched, however long it is open.

    Returns what was reclaimed (thread, age, first statement) for the log."""
    if collect:
        import gc
        stats["gc_collected"] += gc.collect()
        _drain_deferred()
    now = perf_counter()
    reclaimed: List[dict] = []
    for proxy in list(_checked_out):
        try:
            if proxy._released or not proxy._in_tx or proxy._running is not None:
                continue
            if _owner_alive(proxy):
                continue
            since = proxy._tx_since if proxy._tx_since is not None else proxy._since
            age = now - since
            if age < min_age:
                continue
            entry = {"thread": proxy._owner, "age_s": round(age, 1),
                     "path": os.path.basename(proxy._path), "began_with": proxy._tx_sql}
            object.__setattr__(proxy, "_released", True)
            object.__setattr__(proxy, "_in_tx", False)
            raw = proxy._slot.raw
            try:
                raw.rollback()
            except sqlite3.Error:
                _close_quietly(raw)
            else:
                _return_slot(proxy._slot, proxy._path)
            stats["reclaimed"] += 1
            reclaimed.append(entry)
        except Exception:  # noqa: BLE001, S112 - one odd proxy must not stop the rest
            continue
    return reclaimed


def discard(path: Any) -> None:
    """Close the idle connections for ``path``."""
    p = _poolable_path(path)
    if p is None:
        return
    _drain_deferred()
    with _reset_done:
        # Wait only for resets already in flight for this path. Waiting
        # releases the pool lock. Never wait for new or active borrowers.
        pending = {token for token, name in _resetting.items() if name == p}
        if pending:
            _reset_done.wait_for(lambda: pending.isdisjoint(_resetting))
        bucket = _idle.pop(p, [])
    for slot in bucket:
        _close_quietly(slot.raw)
