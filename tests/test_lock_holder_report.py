"""The lock watchdog names the thread holding an open write transaction.

Its dump used to list every thread's stack and leave the reader to guess which
one held the lock; the Oct 31 2026 storm went unexplained that way twice."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing

from core import db_lock_watchdog
from database import connection_pool


def _opener(path):
    return lambda same_thread: sqlite3.connect(path, check_same_thread=same_thread)


def test_an_open_write_names_its_thread(tmp_path):
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.commit()
    setup.close()

    held = threading.Event()
    done = threading.Event()

    def writer():
        conn = connection_pool.acquire(path, _opener(path))
        conn.execute("INSERT INTO t VALUES (1)")  # opens the transaction
        held.set()
        done.wait(5)
        conn.rollback()
        conn.close()

    th = threading.Thread(target=writer, name="quality-backfill-writer")
    th.start()
    try:
        assert held.wait(5)
        holders = connection_pool.open_transactions()
        assert [h["thread"] for h in holders] == ["quality-backfill-writer"]
        assert holders[0]["path"] == "lib.db"
        report = db_lock_watchdog.format_open_transactions()
        assert "quality-backfill-writer" in report and "holder is among them" in report
    finally:
        done.set()
        th.join(5)
    assert connection_pool.open_transactions() == []


def test_a_read_only_connection_is_not_a_holder(tmp_path):
    path = str(tmp_path / "lib.db")
    conn = connection_pool.acquire(path, _opener(path))
    conn.execute("CREATE TABLE IF NOT EXISTS t (x)")
    conn.commit()
    conn.execute("SELECT * FROM t").fetchall()
    assert connection_pool.open_transactions() == []
    conn.close()
    assert "none on pooled connections" in db_lock_watchdog.format_open_transactions()


def test_a_stalled_shared_loop_is_reported_with_every_stack(monkeypatch):
    import asyncio
    import time as _time

    from utils.async_helpers import run_async

    # a coroutine doing blocking work freezes the shared loop
    async def blocker():
        _time.sleep(1.5)

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        pool.submit(run_async, blocker())
        _time.sleep(0.2)
        assert db_lock_watchdog.probe_shared_loop(timeout=0.5) is False
    assert db_lock_watchdog.probe_shared_loop(timeout=2) is True
    seen = []
    db_lock_watchdog.report_blocked_loop(log=seen.append)
    assert "shared async loop" in seen[0] and "--- thread" in seen[0]
    assert asyncio  # imported for the coroutine above


def test_the_watchdog_dumps_once_per_cooldown_for_a_stalled_loop():
    reports = []
    db_lock_watchdog.run_watchdog(
        None, probe=lambda: True, report=lambda: None,
        loop_probe=lambda: False, loop_report=lambda: reports.append(1),
        interval_seconds=0, cooldown_seconds=300, max_iterations=3,
        now=lambda: 1000.0)
    assert reports == [1]


def test_a_busy_server_names_its_busiest_threads():
    import threading as _th
    me = _th.current_thread()
    before = {me.native_id: 1.0, 999999: 5.0}
    after = {me.native_id: 13.0, 999999: 5.5}
    text = db_lock_watchdog.format_busy_threads(before, after, 15.0)
    assert text is not None
    first, second = text.splitlines()[1:3]
    assert me.name in first and "80% of a core" in first and " at " in first
    assert "thread 999999: 3% of a core" in second


def test_a_quiet_server_logs_nothing():
    assert db_lock_watchdog.format_busy_threads({1: 1.0}, {1: 2.0}, 15.0) is None


def test_the_watchdog_reports_busy_threads_once_per_window():
    snaps = iter([{1: 0.0}, {1: 30.0}, {1: 60.0}, {1: 90.0}])
    reports = []
    db_lock_watchdog.run_watchdog(
        None, probe=lambda: True, report=lambda: None, loop_probe=lambda: True,
        cpu_snapshot=lambda: next(snaps), cpu_report=reports.append,
        interval_seconds=0, cooldown_seconds=300, max_iterations=3,
        now=iter([0.0, 15.0, 30.0, 45.0]).__next__)
    assert len(reports) == 1 and "200% of a core" in reports[0]


def test_a_sliver_of_a_window_is_never_reported():
    # the first tick after start: 0.2s of start-up cpu read as 2000% of a core
    assert db_lock_watchdog.format_busy_threads({1: 0.0}, {1: 5.0}, 0.2) is None


def test_a_slow_query_is_logged_with_its_caller_once(tmp_path, monkeypatch):
    import sqlite3 as _sq
    from database import connection_pool as cp
    path = str(tmp_path / "slow.db")
    seed = _sq.connect(path)
    seed.execute("CREATE TABLE t (x)")
    seed.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(2000)])
    seed.commit()
    seed.close()
    lines = []
    monkeypatch.setattr(cp, "SLOW_SQL_SECONDS", 0.0)
    cp._slow_sql_seen.clear()
    import utils.logging_config as lc
    real = lc.get_logger

    class _Catch:
        def warning(self, fmt, *args):
            lines.append(fmt % args)
    monkeypatch.setattr(lc, "get_logger", lambda name: _Catch() if name == "slow_sql" else real(name))
    conn = cp.acquire(path, lambda same: _sq.connect(path, check_same_thread=same))
    try:
        rows = conn.execute("SELECT count(*) FROM t").fetchall()
        conn.cursor().execute("SELECT count(*) FROM t").fetchall()
    finally:
        conn.close()
    assert rows == [(2000,)]
    # only this statement's lines: with the threshold at 0, SQL another thread
    # runs in the window (a background refresh an earlier test started, the pool
    # putting back a dropped connection) is logged too
    mine = [line for line in lines if "SELECT count(*) FROM t" in line]
    assert len(mine) == 1, "the same statement is logged once per window"
    assert "test_lock_holder_report.py" in mine[0]


def test_a_fast_query_logs_nothing(tmp_path, monkeypatch):
    import sqlite3 as _sq
    from database import connection_pool as cp
    path = str(tmp_path / "fast.db")
    lines = []
    import utils.logging_config as lc
    real = lc.get_logger
    monkeypatch.setattr(lc, "get_logger", lambda name: type("C", (), {"warning": lambda s, *a: lines.append(a)})() if name == "slow_sql" else real(name))
    conn = cp.acquire(path, lambda same: _sq.connect(path, check_same_thread=same))
    try:
        conn.execute("SELECT 1").fetchall()
    finally:
        conn.close()
    assert lines == []


def test_the_report_ends_with_one_line_naming_the_holder_and_where_it_is(tmp_path):
    """#2000: the dump runs to hundreds of lines and gets pasted in pieces,
    the piece naming the holder usually missing. one line at the end says it."""
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.commit()
    setup.close()
    held, done = threading.Event(), threading.Event()

    def bulk_fix_writes_then_waits():
        conn = connection_pool.acquire(path, _opener(path))
        conn.execute("INSERT INTO t VALUES (1)")
        held.set()
        done.wait(5)
        conn.rollback()
        conn.close()

    th = threading.Thread(target=bulk_fix_writes_then_waits, name="bulk-fix")
    th.start()
    try:
        assert held.wait(5)
        lines = []
        db_lock_watchdog.report_blocked_writer(log=lines.append)
        last = lines[-1]
        assert last.startswith("Write lock holder, most likely: bulk-fix")
        assert "bulk_fix_writes_then_waits" in last
    finally:
        done.set()
        th.join(5)
    assert "not on a pooled connection" in db_lock_watchdog.summarize_holder()


def test_the_busy_report_reads_no_source_lines():
    """it ran traceback.extract_stack, which read every frame's source line:
    linecache then kept each file of the stack, ~26 MB after a day live."""
    import linecache
    import threading as _th
    me = _th.current_thread()
    linecache.clearcache()
    text = db_lock_watchdog.format_busy_threads({me.native_id: 1.0}, {me.native_id: 13.0}, 15.0)
    assert text is not None and " at " in text
    loaded = [name for name, entry in linecache.cache.items() if len(entry) > 1]
    assert loaded == []


def test_a_transaction_is_aged_from_its_first_write_not_the_checkout(tmp_path):
    """a worker that keeps one connection for minutes showed as a holder of
    minutes (dec 2: the repair worker "open 49 s" on a transaction it had
    just begun), which pointed the reader at a waiter, not the holder"""
    import time as _time

    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.commit()
    setup.close()
    conn = connection_pool.acquire(path, _opener(path))
    try:
        object.__setattr__(conn, "_since", _time.perf_counter() - 300)  # taken 5 minutes ago
        conn.execute("SELECT * FROM t").fetchall()
        conn.execute("INSERT INTO t VALUES (1)")
        (holder,) = connection_pool.open_transactions()
        assert holder["age_s"] < 60
        assert holder["began_with"].startswith("INSERT INTO t")
        assert "began with: INSERT INTO t" in db_lock_watchdog.format_open_transactions()
        conn.commit()
        conn.execute("INSERT INTO t VALUES (2)")  # a new transaction, a new start
        (holder,) = connection_pool.open_transactions()
        assert holder["began_with"] == "INSERT INTO t VALUES (2)"
        conn.rollback()
    finally:
        conn.close()


def _run_blocked(path, sql, name):
    """run ``sql`` on a pooled connection in a thread, parked mid-statement"""
    inside, release = threading.Event(), threading.Event()

    def worker():
        conn = connection_pool.acquire(path, _opener(path))
        try:
            def hold():
                inside.set()
                release.wait(5)
                return 0
            conn.set_progress_handler(hold, 50)
            conn.execute(sql).fetchall()
        finally:
            conn.close()

    th = threading.Thread(target=worker, name=name)
    th.start()
    assert inside.wait(5)
    return th, release


def test_an_autocommit_analyze_is_named_while_it_runs(tmp_path):
    """ANALYZE takes the write lock with no transaction python can see, so
    the hourly planner refresh held every writer for up to 41 s while the
    report blamed its victims (dec 3)"""
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.execute("CREATE INDEX idx_t_x ON t (x)")
    setup.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5000)])
    setup.commit()
    setup.close()
    th, release = _run_blocked(path, "ANALYZE t", "planner-stats")
    try:
        (holder,) = connection_pool.open_transactions()
        assert holder["thread"] == "planner-stats" and holder["in_transaction"] is False
        assert holder["running"] == "ANALYZE t"
        assert "no transaction, running" in db_lock_watchdog.format_open_transactions()
        assert "planner-stats (running ANALYZE t for" in db_lock_watchdog.summarize_holder()
    finally:
        release.set()
        th.join(5)
    assert connection_pool.open_transactions() == []


def test_a_running_read_is_not_a_holder(tmp_path):
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(5000)])
    setup.commit()
    setup.close()
    th, release = _run_blocked(path, "SELECT SUM(x) FROM t", "page-read")
    try:
        assert connection_pool.open_transactions() == []
    finally:
        release.set()
        th.join(5)


def test_a_writer_waiting_on_its_first_write_is_not_named_the_holder(tmp_path):
    """#2579: an import worker keeps one connection for its batch, then waits
    at its first UPDATE. its transaction has no start yet, so it was aged
    from when it took the connection and named the holder (122 s) while the
    real holder, a younger transaction, was listed below it"""
    import time
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("PRAGMA journal_mode=WAL")
    setup.execute("CREATE TABLE t (x)")
    setup.commit()
    setup.close()

    waiter_has_conn = threading.Event()
    holding = threading.Event()
    done = threading.Event()

    def waiter():
        conn = connection_pool.acquire(path, _opener(path))
        waiter_has_conn.set()
        assert holding.wait(5)
        time.sleep(0.6)                                   # its connection is older than the holder's write
        try:
            conn.execute("INSERT INTO t VALUES (2)")       # waits for the holder
            conn.rollback()
        except sqlite3.OperationalError:
            pass
        conn.close()

    def holder():
        assert waiter_has_conn.wait(5)
        time.sleep(0.3)
        conn = connection_pool.acquire(path, _opener(path))
        conn.execute("INSERT INTO t VALUES (1)")
        holding.set()
        done.wait(5)
        conn.rollback()
        conn.close()

    tw = threading.Thread(target=waiter, name="AutoImport_0")
    th = threading.Thread(target=holder, name="real-holder")
    tw.start()
    th.start()
    try:
        assert holding.wait(5)
        deadline = time.monotonic() + 5
        holders = []
        while time.monotonic() < deadline:
            holders = connection_pool.open_transactions()
            if any(h.get("waiting") for h in holders):
                break
            time.sleep(0.05)
        assert [h["thread"] for h in holders] == ["real-holder", "AutoImport_0"]
        assert holders[1]["waiting"] and holders[1]["age_s"] < 1.0
        assert "real-holder" in db_lock_watchdog.summarize_holder()
        assert "AutoImport_0: on its first write" in db_lock_watchdog.format_open_transactions()
    finally:
        done.set()
        th.join(10)
        tw.join(10)


def test_the_report_never_asks_a_connection_another_thread_is_using(tmp_path):
    """#2584: from sqlite 3.51 asking a connection whether it is in a
    transaction waits for the statement running on it, so the watchdog froze
    for as long as the write it was reporting. it reads what the owner thread
    recorded; with the connection out of reach the report still names it"""
    path = str(tmp_path / "lib.db")
    setup = sqlite3.connect(path)
    setup.execute("CREATE TABLE t (x)")
    setup.commit()
    setup.close()
    held, done = threading.Event(), threading.Event()
    box = {}

    def writer():
        conn = connection_pool.acquire(path, _opener(path))
        conn.execute("INSERT INTO t VALUES (1)")
        box["proxy"] = conn
        held.set()
        done.wait(5)
        conn.rollback()
        conn.close()

    th = threading.Thread(target=writer, name="tag-writer")
    th.start()
    try:
        assert held.wait(5)
        proxy = box["proxy"]
        slot = proxy._slot
        object.__setattr__(proxy, "_slot", None)          # the connection out of reach
        try:
            holders = connection_pool.open_transactions()
        finally:
            object.__setattr__(proxy, "_slot", slot)
        assert [h["thread"] for h in holders] == ["tag-writer"] and holders[0]["in_transaction"]
    finally:
        done.set()
        th.join(5)
    assert connection_pool.open_transactions() == []      # the rollback was seen


def test_a_transaction_begun_on_a_temp_table_is_not_named_the_holder(monkeypatch):
    from database import connection_pool
    holders = [
        {"thread": "progress", "age_s": 270.0, "path": "db", "in_transaction": True,
         "began_with": "CREATE TEMP TABLE lib2_q_unresolved(id INTEGER PRIMARY KEY)"},
        {"thread": "writer", "age_s": 9.0, "path": "db", "in_transaction": True,
         "began_with": "UPDATE lib2_tracks SET title=? WHERE id=?"},
    ]
    monkeypatch.setattr(connection_pool, "open_transactions", lambda path=None: holders)
    line = db_lock_watchdog.summarize_holder()
    assert "most likely: writer (transaction open 9.0s)" in line


def test_only_temp_transactions_still_name_the_oldest(monkeypatch):
    from database import connection_pool
    holders = [{"thread": "progress", "age_s": 5.0, "path": "db", "in_transaction": True,
                "began_with": "INSERT INTO temp.lib2_q_album SELECT 1"}]
    monkeypatch.setattr(connection_pool, "open_transactions", lambda path=None: holders)
    assert "most likely: progress" in db_lock_watchdog.summarize_holder()


def test_a_long_job_on_another_database_is_not_blamed(tmp_path):
    """every file has a write lock of its own. the video database is pooled too
    since the sqlite pass, and a scan there can write for minutes: it's older
    than the music write everybody waits for, and has nothing to do with it"""
    from types import SimpleNamespace
    music, video = str(tmp_path / "music.db"), str(tmp_path / "video.db")
    for path in (music, video):
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("CREATE TABLE t (x)")
    held = [threading.Event(), threading.Event()]
    done = threading.Event()

    def write(path, ready):
        conn = connection_pool.acquire(path, _opener(path))
        conn.execute("INSERT INTO t VALUES (1)")
        ready.set()
        done.wait(10)
        conn.close()

    threads = []
    try:
        for path, name, ready in ((video, "video-scan", held[0]), (music, "music-writer", held[1])):
            threads.append(threading.Thread(target=write, args=(path, ready), name=name))
            threads[-1].start()
            assert ready.wait(5)
        lines = []
        db_lock_watchdog.report_blocked_writer(log=lines.append, db_path=music)
        assert lines[-1].startswith("Write lock holder, most likely: music-writer")
        assert "video-scan: open" not in lines[0] and "music-writer: open" in lines[0]
        # and the watchdog says which database it watches
        seen = []
        real = db_lock_watchdog.report_blocked_writer
        db_lock_watchdog.report_blocked_writer = lambda **kw: seen.append(kw)
        try:
            db_lock_watchdog.run_watchdog(SimpleNamespace(database_path=music), probe=lambda: False,
                                          max_iterations=1)
        finally:
            db_lock_watchdog.report_blocked_writer = real
        assert seen == [{"db_path": music}]
    finally:
        done.set()
        for th in threads:
            th.join(5)
