"""A pooled connection must behave like the fresh connection every caller used to get."""

from __future__ import annotations

import gc
import time
import sqlite3
import threading

import pytest

from database import connection_pool as cp
from database.music_database import MusicDatabase


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "pool.db"))


def _hits():
    return cp.stats["hits"]


def test_close_then_acquire_reuses_the_connection(db):
    c1 = db._get_connection()
    raw1 = c1._slot.raw
    c1.close()
    before = _hits()
    c2 = db._get_connection()
    assert c2._slot.raw is raw1
    assert _hits() == before + 1
    c2.close()


def test_two_checkouts_at_once_are_two_connections(db):
    a, b = db._get_connection(), db._get_connection()
    assert a._slot.raw is not b._slot.raw
    a.execute("CREATE TABLE IF NOT EXISTS t1(x)")
    a.commit()
    b.execute("INSERT INTO t1 VALUES (1)")           # b's write is not a's transaction
    assert a.execute("SELECT COUNT(*) FROM t1").fetchone()[0] == 0
    b.commit()
    a.close()
    b.close()


def test_use_after_close_raises_like_a_closed_connection(db):
    c = db._get_connection()
    c.close()
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 1")
    c.close()                                          # closing twice stays harmless
    other = db._get_connection()                        # and must not touch the reused one
    assert other.execute("SELECT 1").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        c.execute("SELECT 2")
    other.close()


def test_uncommitted_work_is_discarded_on_close(db):
    c = db._get_connection()
    c.execute("CREATE TABLE IF NOT EXISTS t2(x)")
    c.commit()
    c.execute("INSERT INTO t2 VALUES (1)")
    c.close()                                          # closing a connection rolled this back
    c2 = db._get_connection()
    assert c2.execute("SELECT COUNT(*) FROM t2").fetchone()[0] == 0
    assert not c2.in_transaction
    c2.close()


def test_with_commits_and_does_not_close(db):
    c = db._get_connection()
    c.execute("CREATE TABLE IF NOT EXISTS t3(x)")
    with c as same:
        assert same is c                               # the proxy, never the raw connection
        c.execute("INSERT INTO t3 VALUES (1)")
    assert c.execute("SELECT COUNT(*) FROM t3").fetchone()[0] == 1   # still usable
    c.close()
    with pytest.raises(ValueError):
        with db._get_connection() as conn:
            conn.execute("INSERT INTO t3 VALUES (2)")
            raise ValueError("boom")
    gc.collect()
    c3 = db._get_connection()
    assert c3.execute("SELECT COUNT(*) FROM t3").fetchone()[0] == 1   # rolled back
    c3.close()


def test_a_never_closed_connection_comes_back_on_gc(db, monkeypatch):
    from database import connection_pool as cp
    # other tests' leftover connections must not fill the pool and push this
    # one out, and their finalizers bump the shared counters, so only this
    # connection is looked at
    monkeypatch.setattr(cp, "MAX_IDLE_TOTAL", 10_000)
    c = db._get_connection()
    raw = c._slot.raw
    c.execute("SELECT 1").fetchone()
    del c
    gc.collect()
    # it went back rather than being kept for a cursor: idle again, or already
    # handed to someone else (background threads a previous test left running
    # can take it first)
    # another test's leftover thread can be mid-way through draining the
    # deferred queue, holding this connection between the queue and the idle
    # pool for a moment, so look again for a short while before deciding
    deadline = time.monotonic() + 3.0
    while True:
        gc.collect()
        cp._drain_deferred()
        with cp._lock:
            idle = any(s.raw is raw for bucket in cp._idle.values() for s in bucket)
        taken = any(proxy._slot.raw is raw for proxy in list(cp._checked_out))
        if idle or taken or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert idle or taken
    raw.execute("SELECT 1")      # never closed


def test_a_live_cursor_keeps_its_connection_out_of_the_pool(db):
    c = db._get_connection()
    c.execute("CREATE TABLE IF NOT EXISTS t4(x)")
    c.executemany("INSERT INTO t4 VALUES (?)", [(i,) for i in range(5)])
    c.commit()
    raw = c._slot.raw
    cur = c.execute("SELECT x FROM t4 ORDER BY x")
    del c                                              # gc'd with the cursor still in use
    gc.collect()
    other = db._get_connection()
    assert other._slot.raw is not raw
    assert [r[0] for r in cur] == [0, 1, 2, 3, 4]       # the cursor still works
    other.close()


def test_state_a_caller_changed_is_reset(db):
    c = db._get_connection()
    c.row_factory = None
    c.execute("PRAGMA foreign_keys = OFF")
    c.close()
    c2 = db._get_connection()
    assert c2.row_factory is sqlite3.Row
    assert c2.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert c2.execute("SELECT 1 AS a").fetchone()["a"] == 1
    c2.close()


def test_a_connection_can_be_reused_by_another_thread(db):
    c = db._get_connection()
    raw = c._slot.raw
    c.close()
    seen = []

    def work():
        t = db._get_connection()
        seen.append(t._slot.raw)
        assert t.execute("SELECT 1").fetchone()[0] == 1
        t.close()

    th = threading.Thread(target=work)
    th.start()
    th.join()
    assert seen == [raw]


def test_concurrent_checkouts_are_distinct_connections(db):
    barrier = threading.Barrier(4)
    seen, errors = [], []

    def work():
        try:
            c = db._get_connection()
            barrier.wait(timeout=10)                  # all four hold one at the same time
            seen.append(id(c._slot.raw))
            c.execute("SELECT 1").fetchone()
            c.close()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ths = [threading.Thread(target=work) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    assert not errors
    assert len(set(seen)) == 4


def test_the_pool_is_bounded(db, monkeypatch):
    monkeypatch.setattr(cp, "MAX_IDLE", 2)
    held = [db._get_connection() for _ in range(5)]
    raws = [c._slot.raw for c in held]
    for c in held:
        c.close()
    with cp._lock:
        assert len(cp._idle[str(db.database_path)]) == 2
    closed = 0
    for r in raws:
        try:
            r.execute("SELECT 1")
        except sqlite3.ProgrammingError:
            closed += 1
    assert closed == 3                                   # the overflow was really closed


def test_a_replaced_database_file_is_reopened(tmp_path):
    path = tmp_path / "swap.db"
    db = MusicDatabase(str(path))
    c = db._get_connection()
    raw = c._slot.raw
    c.close()
    for suffix in ("", "-wal", "-shm"):
        try:
            (tmp_path / f"swap.db{suffix}").unlink()
        except FileNotFoundError:
            pass
    fresh = sqlite3.connect(path)                        # a restored file: new inode
    fresh.execute("CREATE TABLE marker(x)")
    fresh.commit()
    fresh.close()
    c2 = db._get_connection()
    assert c2._slot.raw is not raw
    assert c2.execute("SELECT name FROM sqlite_master WHERE name='marker'").fetchone()
    c2.close()


def test_the_kill_switch_and_memory_databases_get_plain_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(cp, "ENABLED", False)
    db = MusicDatabase(str(tmp_path / "off.db"))
    c = db._get_connection()
    assert isinstance(c, sqlite3.Connection)
    c.close()
    monkeypatch.setattr(cp, "ENABLED", True)
    assert cp.acquire(":memory:", lambda same_thread: sqlite3.connect(":memory:")).__class__ is sqlite3.Connection
    assert cp.acquire("file:x?mode=memory", lambda same_thread: sqlite3.connect(":memory:")).__class__ is sqlite3.Connection


def test_the_connection_is_set_up_like_before(db):
    c = db._get_connection()
    assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert c.execute("PRAGMA busy_timeout").fetchone()[0] == 30000
    assert c.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert c.execute("SELECT norm_text('Ünï'), unidecode_lower('Ünï')").fetchone() is not None
    c.close()


def test_close_drops_the_threads_idle_connection(db):
    c = db._get_connection()
    raw = c._slot.raw
    c.close()
    db.close()
    c2 = db._get_connection()
    assert c2._slot.raw is not raw
    with pytest.raises(sqlite3.ProgrammingError):
        raw.execute("SELECT 1")                           # the old one was really closed
    c2.close()


def test_hooks_a_caller_installed_do_not_leak(db):
    c = db._get_connection()
    raw = c._slot.raw
    statements = []
    c.set_trace_callback(statements.append)
    c.set_authorizer(lambda *a: sqlite3.SQLITE_DENY)
    c.set_progress_handler(lambda: 1, 1)
    c.close()
    c2 = db._get_connection()
    assert c2._slot.raw is raw                              # cleaned and reused, not thrown away
    assert c2.execute("SELECT 1").fetchone()[0] == 1       # no authorizer, no progress abort
    assert statements == []                                 # no trace callback
    c2.close()


def test_temp_tables_do_not_outlive_the_call(db):
    c = db._get_connection()
    c.execute("CREATE TEMP TABLE staged (v TEXT PRIMARY KEY)")
    c.execute("INSERT INTO staged VALUES ('a')")
    c.close()
    c2 = db._get_connection()
    c2.execute("CREATE TEMP TABLE staged (v TEXT PRIMARY KEY)")   # would raise if it had survived
    assert c2.execute("SELECT COUNT(*) FROM staged").fetchone()[0] == 0
    c2.close()


def test_the_temp_key_helper_can_run_twice_on_one_thread(db):
    for _ in range(3):
        with db._get_connection() as conn:
            cur = conn.cursor()
            MusicDatabase._temp_key_set(cur, "tmp_keys", {"x", "y"})
            assert cur.execute("SELECT COUNT(*) FROM tmp_keys").fetchone()[0] == 2


def test_a_caller_lowered_busy_timeout_does_not_carry_over(db):
    # insert_or_update_media_track drops busy_timeout to 10s on its connection;
    # pooled, every later caller waited 10s on a locked db instead of 30s
    c = db._get_connection()
    fresh = c.execute("PRAGMA busy_timeout").fetchone()[0]
    c.close()
    c = db._get_connection()
    c.cursor().execute("PRAGMA busy_timeout = 10000")
    c.execute("PRAGMA analysis_limit = 400")
    c.close()
    c2 = db._get_connection()
    assert _hits() and c2.execute("PRAGMA busy_timeout").fetchone()[0] == fresh == 30000
    assert c2.execute("PRAGMA analysis_limit").fetchone()[0] == 0
    c2.close()


def test_idle_connections_are_capped_across_files(tmp_path, monkeypatch):
    # hundreds of temp databases in one process must not each keep an idle connection
    monkeypatch.setattr(cp, "MAX_IDLE_TOTAL", 3)
    cp._idle.clear()
    dbs = [MusicDatabase(str(tmp_path / f"{i}.db")) for i in range(6)]
    for d in dbs:
        d._get_connection().close()
    # only these files are looked at: a previous test's leftover threads can
    # return their own connections into the shared pool meanwhile
    ours = [str(d.database_path) for d in dbs]
    with cp._lock:
        kept = [p for p in cp._idle if p in ours and cp._idle[p]]
    assert 1 <= len(kept) <= 3
    # the least recently returned files were the ones let go: what is left is
    # always the newest of them, in order
    assert kept == ours[-len(kept):]
    for d in dbs:
        d.close()


# --- a finalizer never takes the pool lock -----------------------------------
# Nov 3 2026 (SeadogsBooty, all 32 request threads hung): a thread inside
# _give_back's `with _lock:` allocated, garbage collection finalized a dropped
# proxy on that same thread, and its __del__ ran _give_back -> `with _lock:`
# again. the lock is not reentrant, so the thread waited on itself forever and
# every request that wanted a connection queued behind it.

def _finalize_while_holding_the_lock(proxy_holder):
    """drop the last reference to a proxy while this thread holds cp._lock,
    the way a gc pass inside a locked section does. returns True when the
    finalizer came back (False = it deadlocked)."""
    done = threading.Event()

    def run():
        with cp._lock:
            proxy_holder.clear()       # last reference: __del__ runs right here
            gc.collect()
        done.set()

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return done.wait(5)


def _back_in_the_pool(db, raw):
    """the next checkout puts back what a finalizer queued. it isn't always
    the one that gets it: a thread of another test can come first"""
    for _ in range(100):
        db._get_connection().close()
        if any(slot.raw is raw for bucket in list(cp._idle.values()) for slot in list(bucket)):
            return True
        time.sleep(0.05)
    return False


def test_a_connection_finalized_inside_the_pool_lock_does_not_deadlock(db):
    # what earlier tests left as garbage goes back now, not while this one's
    # connection waits: enough of it pushes that one out of the pool
    gc.collect()
    cp._drain_deferred()
    proxy = db._get_connection()
    raw = proxy._slot.raw
    holder = [proxy]
    del proxy

    assert _finalize_while_holding_the_lock(holder), "the finalizer deadlocked on the pool lock"
    # and the connection still goes back to the pool
    assert _back_in_the_pool(db, raw)


def test_an_abandoned_write_transaction_is_rolled_back_at_once(db):
    """the finalizer only queues the connection for the pool, but it must not
    keep the database's write lock until that queue is drained"""
    proxy = db._get_connection()
    proxy.execute("CREATE TABLE IF NOT EXISTS w(x)")
    proxy.commit()
    proxy.execute("BEGIN IMMEDIATE")
    proxy.execute("INSERT INTO w VALUES (1)")
    del proxy
    gc.collect()

    other = sqlite3.connect(db.database_path, timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")          # would raise 'database is locked'
        assert other.execute("SELECT COUNT(*) FROM w").fetchone()[0] == 0
        other.rollback()
    finally:
        other.close()


def _with_block_then_cursor_local(db):
    # the shape of most MusicDatabase readers: the cursor is a local next to
    # conn, and a function drops its locals in order, conn first
    with db._get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        return cursor.fetchone()[0]


def _with_block_then_execute_local(db):
    with db._get_connection() as conn:
        cur = conn.execute("SELECT 1")
        return cur.fetchone()[0]


@pytest.mark.parametrize("call", [_with_block_then_cursor_local, _with_block_then_execute_local])
def test_a_cursor_local_dropped_after_conn_still_returns_the_connection(db, call):
    """#2221: conn was finalized while its cursor was still alive, so the
    connection was never reused and every call opened (and set up) a new one:
    hundreds of ms each on a big database, thousands of times per sweep."""
    call(db)
    before = dict(cp.stats)
    for _ in range(10):
        assert call(db) == 1
    assert cp.stats["misses"] - before["misses"] == 0
    assert cp.stats["kept_by_cursor"] - before["kept_by_cursor"] == 0
    assert cp.stats["hits"] - before["hits"] == 10


def test_executescript_cursor_is_tracked_like_the_others(db):
    c = db._get_connection()
    cur = c.executescript("CREATE TABLE IF NOT EXISTS es(x); INSERT INTO es VALUES (1);")
    assert getattr(cur, "_pool_proxy", None) is c
    c.close()


# ── #2626: a write transaction nobody can finish must not hold the lock ──

def _writer_free(path) -> bool:
    other = sqlite3.connect(str(path), timeout=0)
    try:
        other.execute("BEGIN IMMEDIATE")
        other.rollback()
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        other.close()


def _setup(db):
    c = db._get_connection()
    c.execute("CREATE TABLE IF NOT EXISTS abandoned(x)")
    c.commit()
    c.close()


def test_a_write_held_by_cyclic_garbage_is_freed(db, tmp_path):
    _setup(db)
    gc.disable()
    try:
        class _Holder:
            pass

        def leave_it():
            conn = db._get_connection()
            conn.execute("INSERT INTO abandoned VALUES (1)")
            # a cycle that keeps conn (and its write) until a full collection,
            # like a caught exception's traceback holding the frame
            h = _Holder()
            h.conn = conn
            h.me = h
        leave_it()
        assert not _writer_free(tmp_path / "pool.db")
        assert cp.reclaim_abandoned(min_age=0) == []   # collected, not force-rolled back
        assert _writer_free(tmp_path / "pool.db")
    finally:
        gc.enable()
    c = db._get_connection()
    assert c.execute("SELECT COUNT(*) FROM abandoned").fetchone()[0] == 0
    c.close()


def test_a_write_left_by_a_thread_that_ended_is_rolled_back(db, tmp_path):
    _setup(db)
    held = []

    def worker():
        conn = db._get_connection()
        conn.execute("INSERT INTO abandoned VALUES (1)")
        held.append(conn)          # outlives the thread, never committed
    t = threading.Thread(target=worker, name="GoneWorker")
    t.start()
    t.join()
    assert not _writer_free(tmp_path / "pool.db")
    assert cp.reclaim_abandoned(min_age=60) == []      # too young yet
    got = cp.reclaim_abandoned(min_age=0)
    assert [g["thread"] for g in got] == ["GoneWorker"]
    assert got[0]["began_with"].startswith("INSERT INTO abandoned")
    assert _writer_free(tmp_path / "pool.db")
    with pytest.raises(sqlite3.ProgrammingError):     # loud, never a silent lost write
        held[0].execute("SELECT 1")


def test_a_live_threads_transaction_is_never_touched(db, tmp_path):
    _setup(db)
    conn = db._get_connection()
    conn.execute("INSERT INTO abandoned VALUES (1)")
    try:
        assert cp.reclaim_abandoned(min_age=0) == []
        conn.commit()
        assert conn.execute("SELECT COUNT(*) FROM abandoned").fetchone()[0] == 1
    finally:
        conn.close()


def test_a_connection_handed_to_a_live_worker_is_the_workers(db, tmp_path):
    _setup(db)
    box = []
    go, done = threading.Event(), threading.Event()

    def taker():
        box.append(db._get_connection())     # taken here, this thread then ends
    t = threading.Thread(target=taker)
    t.start()
    t.join()

    def user():
        box[0].execute("INSERT INTO abandoned VALUES (2)")
        go.set()
        done.wait(5)
        box[0].commit()
    u = threading.Thread(target=user)
    u.start()
    go.wait(5)
    try:
        assert cp.reclaim_abandoned(min_age=0) == []
    finally:
        done.set()
        u.join()
    assert box[0].execute("SELECT COUNT(*) FROM abandoned").fetchone()[0] == 1
    box[0].close()


def test_a_kept_connection_does_not_wait_for_the_disk(tmp_path):
    """use_wal: synchronous is per connection, and NORMAL is only safe with wal"""
    conn = sqlite3.connect(tmp_path / "a.db")
    try:
        cp.use_wal(conn)
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_size_limit").fetchone()[0] == cp.WAL_LIMIT_BYTES
    finally:
        conn.close()


def test_without_wal_a_commit_still_waits_for_the_disk():
    """a network share can't do wal (memory can't either). without it NORMAL can
    cost the whole file in a power cut, so it stays at FULL"""
    conn = sqlite3.connect(":memory:")
    try:
        cp.use_wal(conn)
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "memory"
        assert conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    finally:
        conn.close()


def test_there_is_room_for_every_database_the_app_keeps_open():
    """music, video, games and the image index. with 16 for all of them they
    pushed each other's out, and music reopened three times as often"""
    assert cp.MAX_IDLE_TOTAL >= 4 * cp.MAX_IDLE


def test_pool_and_wal_timings_are_bounded_and_anonymous(db, monkeypatch):
    from collections import deque
    from contextlib import closing
    from database import timings

    monkeypatch.setattr(timings, "_samples", {k: deque(maxlen=256) for k in timings._samples})
    with closing(db._get_connection()) as conn:
        with conn:
            conn.execute("INSERT INTO metadata(key,value) VALUES ('private', 'secret')")
        timings.checkpoint(conn, "PASSIVE")
    for _ in range(260):
        db._get_connection().close()
    report = timings.snapshot()
    assert report["checkout"]["samples"] == 256
    assert report["transaction"]["samples"] == 1
    assert report["checkpoint_passive"]["samples"] == 1
    for stage in report.values():
        assert set(stage) == {"samples", "p50_ms", "p95_ms", "max_ms"}
        assert 0 <= stage["p50_ms"] <= stage["p95_ms"] <= stage["max_ms"]


def test_discard_waits_for_a_deferred_reset_on_this_file_only(db, tmp_path, monkeypatch):
    """A concurrent checkout took the last slot out of the queue, but its
    SQLite handle still needs closing before Windows can remove the file."""
    proxy = db._get_connection()
    raw = proxy._slot.raw
    entered, resume, started = threading.Event(), threading.Event(), threading.Event()
    original = cp._return_slot

    def stalled(slot, path):
        if slot.raw is raw:
            entered.set()
            resume.wait(10)
        original(slot, path)

    def discard():
        started.set()
        cp.discard(db.database_path)

    monkeypatch.setattr(cp, "_return_slot", stalled)
    # Drop the last reference on the draining thread, as happens naturally
    # for "with db.connect()" after its function returns.
    holder = [proxy]
    del proxy

    def drain():
        holder.clear()
        cp._drain_deferred()

    worker = threading.Thread(target=drain)
    cleanup = threading.Thread(target=discard)
    other = threading.Thread(target=cp.discard, args=(tmp_path / "other.db",))
    worker.start()
    try:
        assert entered.wait(5)
        cleanup.start()
        assert started.wait(5)
        other.start()
        other.join(3)
        assert not other.is_alive()
        cleanup.join(0.2)
        assert cleanup.is_alive()
    finally:
        resume.set()
        for thread in (worker, cleanup, other):
            if thread.ident is not None:
                thread.join(5)
    assert not worker.is_alive() and not cleanup.is_alive()
    with pytest.raises(sqlite3.ProgrammingError):
        raw.execute("SELECT 1")
