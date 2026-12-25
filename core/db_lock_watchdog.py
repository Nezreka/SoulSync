"""Name the thread that is holding the SQLite write lock.

WAL gives SQLite exactly one writer. When something takes that write lock and
then does slow work — a provider call, a filesystem walk, an unfinished
transaction in a thread that went away — every other writer in the process
waits out its full ``busy_timeout`` and fails with ``database is locked``. The
log then fills with *victims*: notifications, automations, UI preferences,
repair jobs, the acquisition sweep. None of them names the holder, which is why
this failure mode can be investigated repeatedly without an answer.

This watchdog closes that gap. It periodically asks SQLite for the write lock
with a short timeout and writes nothing:

- got it → the database is healthy, say nothing;
- refused → someone is holding it. Dump every thread's stack.

The holder is in that dump, parked on whatever line it is blocked on. One
occurrence is then enough to identify it, instead of another round of guessing
from the victim list.

Deliberately quiet: a dump is rate-limited, and a healthy installation never
logs anything from here at all.
"""

from __future__ import annotations

import sqlite3
import sys
import re
import threading
import time
import traceback
from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

logger = get_logger("db_lock_watchdog")

# Long enough that a normal short write (a status update, a heartbeat) is never
# mistaken for a stuck holder, short enough that the probe itself never becomes
# one of the waiters it is trying to explain.
PROBE_TIMEOUT_MS = 2000
PROBE_INTERVAL_SECONDS = 15
# One dump per five minutes. A wedged database stays wedged for minutes, and
# the first dump already contains the answer; repeating it every 15s would bury
# the log it is meant to make readable.
DUMP_COOLDOWN_SECONDS = 300
# a held lock asks the pool for abandoned transactions at most this often: it
# runs a full garbage collection, which a big heap pays for in seconds
RECLAIM_EVERY_SECONDS = 60


def probe_write_lock(database: Any, *, timeout_ms: int = PROBE_TIMEOUT_MS) -> bool:
    """Return True iff the write lock is obtainable right now.

    ``BEGIN IMMEDIATE`` asks for the writer lock without writing anything, so
    this is a pure observation: it commits nothing and rolls back at once.
    """
    try:
        conn = database._get_connection()
    except Exception as exc:  # noqa: BLE001 - a probe never breaks the app
        logger.debug("write-lock probe could not connect: %s", exc)
        return True
    try:
        conn.execute(f"PRAGMA busy_timeout = {int(timeout_ms)}")
        conn.execute("BEGIN IMMEDIATE")
        conn.rollback()
        return True
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc).lower() or "busy" in str(exc).lower():
            return False
        logger.debug("write-lock probe failed: %s", exc)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("write-lock probe failed: %s", exc)
        return True
    finally:
        try:
            conn.close()
        except Exception as close_exc:  # noqa: BLE001
            logger.debug("write-lock probe close failed: %s", close_exc)


LOOP_PROBE_TIMEOUT_SECONDS = 2.0


def probe_shared_loop(*, timeout: float = LOOP_PROBE_TIMEOUT_SECONDS) -> bool:
    """True iff the shared async loop runs a no-op within ``timeout``.

    Most of the app reaches clients through that one loop (utils.async_helpers);
    a coroutine that blocks it (a thread lock, a sync call) stalls every page
    that needs it. On Oct 31 2026 the Downloads page took two minutes with
    nothing in the log to say why."""
    try:
        import asyncio
        from utils.async_helpers import AsyncCallTimeout, run_async
    except Exception:  # noqa: BLE001 - no loop to watch
        return True
    try:
        run_async(asyncio.sleep(0), timeout=timeout)
        return True
    except AsyncCallTimeout:
        return False
    except Exception as exc:  # noqa: BLE001 - a probe never breaks the app
        logger.debug("shared loop probe failed: %s", exc)
        return True


def report_blocked_loop(*, log: Optional[Callable[..., None]] = None) -> None:
    emit = log or (lambda message: logger.error("%s", message))
    emit(
        f"The shared async loop did not run a no-op within {LOOP_PROBE_TIMEOUT_SECONDS:g}s, "
        "so every page and worker waiting on it is stalled. The blocker is the "
        "SoulSyncAsyncLoop thread's stack below (a coroutine doing blocking work):\n"
        + format_thread_stacks()
    )


# a busy server: more than this share of one core, averaged over a tick
BUSY_CPU_FRACTION = 0.7
BUSY_TOP_THREADS = 8
BUSY_MIN_WINDOW_SECONDS = 5.0


def thread_cpu_snapshot() -> Optional[Dict[int, float]]:
    """{native thread id: cpu seconds so far} for this process, or None
    without psutil."""
    try:
        import psutil
        return {t.id: t.user_time + t.system_time for t in psutil.Process().threads()}
    except Exception:  # noqa: BLE001 - diagnostics only
        return None


def format_busy_threads(before: Dict[int, float], after: Dict[int, float],
                        elapsed: float) -> Optional[str]:
    """The threads that used the CPU between two snapshots, busiest first,
    each with its share of a core and the line it is on now; None when the
    process as a whole stayed under BUSY_CPU_FRACTION.

    Pages that take milliseconds on their own took seconds live (Oct 31 2026):
    one process runs every request and dozens of background threads, and they
    share the GIL. This says which threads are taking it."""
    # a sliver of a second (the first tick after start) makes any CPU look
    # like thousands of percent of a core
    if elapsed < BUSY_MIN_WINDOW_SECONDS:
        return None
    used = {tid: after[tid] - before.get(tid, 0.0) for tid in after}
    total = sum(v for v in used.values() if v > 0)
    if total / elapsed < BUSY_CPU_FRACTION:
        return None
    names = {th.native_id: th.name for th in threading.enumerate() if th.native_id}
    idents = {th.native_id: th.ident for th in threading.enumerate() if th.native_id}
    frames = sys._current_frames()
    lines = []
    for tid, cpu in sorted(used.items(), key=lambda kv: -kv[1])[:BUSY_TOP_THREADS]:
        if cpu <= 0:
            break
        where = ""
        frame = frames.get(idents.get(tid))
        if frame is not None:
            # straight from the frame: traceback.extract_stack read every
            # frame's source line, and linecache then kept each whole file
            code = frame.f_code
            where = f" at {code.co_filename.rsplit('SoulSync', 1)[-1]}:{frame.f_lineno} {code.co_name}"
        lines.append(f"  {names.get(tid, f'thread {tid}')}: {cpu / elapsed * 100:.0f}% of a core{where}")
    return (f"The server used {total / elapsed * 100:.0f}% of a core over the last "
            f"{elapsed:.0f}s; busiest threads:\n" + "\n".join(lines))


def format_thread_stacks() -> str:
    """Every live thread with its stack, newest frame last."""
    names: Dict[int, str] = {t.ident: t.name for t in threading.enumerate() if t.ident}
    blocks = []
    for thread_id, frame in sorted(sys._current_frames().items()):
        name = names.get(thread_id, "unknown")
        stack = "".join(traceback.format_stack(frame))
        blocks.append(f"--- thread {name} ({thread_id}) ---\n{stack}")
    return "\n".join(blocks)


DUMP_KEEP = 5
_emitter: Optional[threading.Thread] = None


def _dump_dir():
    """next to app.log: the folder of the soulsync file handler, else logs/"""
    from pathlib import Path
    import logging
    for handler in logging.getLogger("soulsync").handlers:
        base = getattr(handler, "baseFilename", None)
        if base:
            return Path(base).parent
    return Path("logs")


def write_dump(text: str, folder=None) -> Optional[str]:
    """the report as its own file, db-lock-<time>.txt, keeping the newest
    DUMP_KEEP. plain file i/o: no logging lock, no handler, nothing the
    wedge it describes can hold up (#2627). None when it can't be written."""
    try:
        folder = folder if folder is not None else _dump_dir()
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / time.strftime("db-lock-%Y%m%d-%H%M%S.txt")
        path.write_text(text, encoding="utf-8", errors="replace")
        for old in sorted(folder.glob("db-lock-*.txt"))[:-DUMP_KEEP]:
            try:
                old.unlink()
            except OSError as exc:
                logger.debug("old lock dump not removed: %s", exc)
        return str(path)
    except Exception as exc:  # noqa: BLE001 - diagnostics never break the app
        logger.debug("lock dump not written: %s", exc)
        return None


def _emit_detached(messages) -> bool:
    """log on a thread of its own, so a log handler that blocks (a console
    pipe nobody reads, a full disk) can't take the watchdog down with it.
    False when the last report's thread is still stuck in logging."""
    global _emitter
    if _emitter is not None and _emitter.is_alive():
        return False

    def run():
        for message in messages:
            logger.error("%s", message)
    _emitter = threading.Thread(target=run, name="DbLockReport", daemon=True)
    _emitter.start()
    return True


def report_blocked_writer(*, log: Optional[Callable[..., None]] = None, dump_dir=None,
                          db_path: Any = None) -> Optional[str]:
    """Say why writes are failing: who holds a transaction, and every thread's
    stack. Answers the dump file's path when there is one.

    The full stack dump goes to its own file first (``write_dump``), and the
    log gets the holder, the open transactions and where the file is, from a
    thread of its own. In five multi-hour wedges the report was due and never
    appeared (#2627): a few hundred KB of stacks to a console nobody drained
    can block in the handler, and then the file handler never sees it either.
    ``log`` (tests) gets the whole report the old way. ``db_path`` is the
    database whose lock was refused: a long job on another one isn't named."""
    header = (f"SQLite write lock is held longer than {PROBE_TIMEOUT_MS}ms, so every "
              "other writer in this process is queued behind it.\n")
    holders = format_open_transactions(db_path)
    stacks = ("Dumping all thread stacks: the holder is the thread parked inside a "
              "database call, or inside a network/filesystem call it made after writing:\n"
              + format_thread_stacks())
    # the dump runs to hundreds of lines and reports get pasted in pieces, the
    # piece with the answer usually missing (#2000). one short line says it
    summary = summarize_holder(db_path)
    if log is not None:
        log(header + holders + stacks)
        log(summary)
        return None
    blocked_note = ""
    if _emitter is not None and _emitter.is_alive():
        blocked_note = ("Logging is blocked: the last lock report is still waiting on a log "
                        "handler (console or log file), so the app stalls on every log line.\n")
    path = write_dump(header + blocked_note + holders + stacks + "\n" + summary + "\n", dump_dir)
    if path is None:
        _emit_detached([header + holders + stacks, summary])
        return None
    _emit_detached([header + holders + f"All thread stacks: {path}", summary])
    return path


def _innermost_app_frame(thread_name: str) -> str:
    """the deepest frame of a SoulSync file in that thread's stack"""
    idents = {t.name: t.ident for t in threading.enumerate() if t.ident}
    frame = sys._current_frames().get(idents.get(thread_name))
    if frame is None:
        return "its stack is gone"
    # lookup_lines=False: only file, line and function are needed, and reading
    # the source lines made linecache keep every file of the stack
    for entry in reversed(traceback.StackSummary.extract(traceback.walk_stack(frame), lookup_lines=False)[::-1]):
        path = entry.filename.replace("\\", "/")
        if "/site-packages/" in path or "/lib/python" in path:
            continue
        if path.endswith("connection_pool.py"):
            continue
        short = path.split("/app/", 1)[-1].rsplit("SoulSync/", 1)[-1]
        return f"{short}:{entry.lineno} in {entry.name}"
    return "no SoulSync frame"


_TEMP_WRITE = re.compile(r"^\s*(CREATE\s+TEMP(ORARY)?\s|DROP\s+TABLE\s+(IF\s+EXISTS\s+)?temp\.|"
                         r"(INSERT(\s+OR\s+\w+)?\s+INTO|DELETE\s+FROM|UPDATE)\s+temp\.)", re.I)


def _temp_only_start(holder: Dict[str, Any]) -> bool:
    """the transaction was begun by a write to a TEMP table"""
    return bool(holder.get("in_transaction", True) and holder.get("began_with")
                and _TEMP_WRITE.match(str(holder["began_with"])))


def summarize_holder(db_path: Any = None) -> str:
    """One line: the oldest open transaction, its thread and where it is."""
    try:
        from database.connection_pool import open_transactions
        holders = open_transactions(path=db_path)
    except Exception as exc:  # noqa: BLE001 - diagnostics never break the app
        return f"Write lock holder: unknown ({exc})"
    if not holders:
        return ("Write lock holder: not on a pooled connection (a dedicated "
                "connection or another process has the file)")
    # a transaction begun by a TEMP table write holds no lock on the database:
    # named as the holder, it hid the one that did (a progress count building
    # temp tables was blamed for 4-minute holds it never had)
    oldest = next((h for h in holders if not _temp_only_start(h)), holders[0])
    if oldest.get("waiting"):
        # no pooled transaction has got past its first statement: that one is
        # waiting for the lock, or is the write holding it (#2579)
        return (f"Write lock holder: no open transaction; {oldest['thread']} has been on "
                f"its first write {oldest['age_s']}s (waiting for the lock, or the write "
                f"holding it): {oldest.get('running') or 'a statement'} "
                f"at {_innermost_app_frame(oldest['thread'])}")
    what = (f"transaction open {oldest['age_s']}s" if oldest.get("in_transaction", True)
            else f"running {oldest.get('running') or 'a statement'} for {oldest['age_s']}s")
    return (f"Write lock holder, most likely: {oldest['thread']} ({what}) "
            f"at {_innermost_app_frame(oldest['thread'])}")


def _holder_line(h: Dict[str, Any]) -> str:
    """one open transaction (or a lone writing statement) and what it is doing"""
    if h.get("waiting"):
        line = f"  {h['thread']}: on its first write {h['age_s']}s (waiting, or holding) on {h['path']}"
    elif h.get("in_transaction", True):
        line = f"  {h['thread']}: open {h['age_s']}s on {h['path']}"
        if h.get("began_with"):
            # a transaction begun by a TEMP table write holds no database lock
            line += f", began with: {h['began_with']}"
    else:
        line = f"  {h['thread']}: no transaction, running {h['age_s']}s on {h['path']}"
    if h.get("running"):
        line += f"; running {h.get('running_s')}s: {h['running']}"
    return line


def format_open_transactions(db_path: Any = None) -> str:
    """The pooled connections holding a transaction open right now, oldest
    first. The oldest one is almost always the holder; its thread's stack
    below says what it is doing while it holds it."""
    try:
        from database.connection_pool import open_transactions
        holders = open_transactions(path=db_path)
    except Exception as exc:  # noqa: BLE001 - diagnostics never break the app
        return f"Open transactions: unavailable ({exc})\n"
    if not holders:
        return ("Open transactions: none on pooled connections (the holder opened "
                "its own connection, or another process has the file)\n")
    lines = [_holder_line(h) for h in holders]
    return ("Open transactions, oldest first (the holder is among them; a writer still "
            "waiting for the lock shows here too, its stack below is parked in execute):\n"
            + "\n".join(lines) + "\n")


def run_watchdog(
    database: Any,
    *,
    interval_seconds: float = PROBE_INTERVAL_SECONDS,
    cooldown_seconds: float = DUMP_COOLDOWN_SECONDS,
    stop_event: Optional[threading.Event] = None,
    probe: Optional[Callable[[], bool]] = None,
    report: Optional[Callable[[], None]] = None,
    loop_probe: Optional[Callable[[], bool]] = None,
    loop_report: Optional[Callable[[], None]] = None,
    cpu_snapshot: Optional[Callable[[], Optional[Dict[int, float]]]] = None,
    cpu_report: Optional[Callable[[str], None]] = None,
    max_iterations: Optional[int] = None,
    now: Callable[[], float] = time.monotonic,
    reclaim: Optional[Callable[[], list]] = None,
    reclaim_every: float = RECLAIM_EVERY_SECONDS,
) -> int:
    """Watch the write lock forever. Returns how many dumps it emitted.

    ``max_iterations`` bounds the loop for tests; production passes nothing and
    the thread runs for the life of the process.

    ``reclaim`` (the live watchdog: ``connection_pool.reclaim_abandoned``)
    runs first when the lock is refused, at most every ``reclaim_every``
    seconds: a transaction nobody can finish is freed instead of reported
    (#2626), and the report only follows when the lock is still held.
    """
    stop_event = stop_event or threading.Event()
    do_probe = probe or (lambda: probe_write_lock(database))
    do_report = report or (lambda: report_blocked_writer(db_path=getattr(database, "database_path", None)))

    do_loop_probe = loop_probe or (lambda: True)
    do_loop_report = loop_report or (lambda: report_blocked_loop())

    do_cpu_report = cpu_report or (lambda text: logger.warning("%s", text))

    dumps = 0
    last_dump: Optional[float] = None
    last_loop_dump: Optional[float] = None
    last_cpu_report: Optional[float] = None
    last_reclaim: Optional[float] = None
    cpu_before = cpu_snapshot() if cpu_snapshot else None
    cpu_at = now()
    iterations = 0
    while not stop_event.is_set():
        if max_iterations is not None and iterations >= max_iterations:
            break
        iterations += 1
        try:
            blocked = not do_probe()
            if blocked and reclaim is not None:
                moment = now()
                if last_reclaim is None or (moment - last_reclaim) >= reclaim_every:
                    last_reclaim = moment
                    freed = reclaim() or []
                    for entry in freed:
                        logger.warning(
                            "Freed the write lock from %s: its transaction was open %ss and "
                            "the thread that used it has ended (began with: %s)",
                            entry.get("thread"), entry.get("age_s"), entry.get("began_with"))
                    if freed:
                        blocked = not do_probe()
            if blocked:
                moment = now()
                if last_dump is None or (moment - last_dump) >= cooldown_seconds:
                    last_dump = moment
                    dumps += 1
                    do_report()
            if not do_loop_probe():
                moment = now()
                if last_loop_dump is None or (moment - last_loop_dump) >= cooldown_seconds:
                    last_loop_dump = moment
                    dumps += 1
                    do_loop_report()
            if cpu_snapshot is not None:
                moment = now()
                cpu_after = cpu_snapshot()
                if cpu_before is not None and cpu_after is not None:
                    text = format_busy_threads(cpu_before, cpu_after, moment - cpu_at)
                    if text and (last_cpu_report is None
                                 or (moment - last_cpu_report) >= 2 * cooldown_seconds):
                        last_cpu_report = moment
                        do_cpu_report(text)
                cpu_before, cpu_at = cpu_after, moment
        except Exception as exc:  # noqa: BLE001 - diagnostics never break the app
            logger.debug("write-lock watchdog tick skipped: %s", exc)
        if max_iterations is not None and iterations >= max_iterations:
            break
        if stop_event.wait(interval_seconds):
            break
    return dumps


def start_watchdog(database: Any, **kwargs: Any) -> threading.Thread:
    # the live watchdog also watches the shared async loop; tests drive
    # run_watchdog directly and pass their own probes
    kwargs.setdefault("loop_probe", probe_shared_loop)
    kwargs.setdefault("cpu_snapshot", thread_cpu_snapshot)
    if "reclaim" not in kwargs:
        try:
            from database.connection_pool import reclaim_abandoned
            kwargs["reclaim"] = reclaim_abandoned
        except Exception as exc:  # noqa: BLE001 - no pool, nothing to reclaim
            logger.debug("lock watchdog runs without reclaim: %s", exc)
    thread = threading.Thread(
        target=run_watchdog, args=(database,), kwargs=kwargs,
        name="DbLockWatchdog", daemon=True,
    )
    thread.start()
    return thread


__all__ = [
    "DUMP_COOLDOWN_SECONDS",
    "PROBE_INTERVAL_SECONDS",
    "PROBE_TIMEOUT_MS",
    "format_busy_threads",
    "format_open_transactions",
    "format_thread_stacks",
    "probe_shared_loop",
    "probe_write_lock",
    "report_blocked_loop",
    "report_blocked_writer",
    "run_watchdog",
    "start_watchdog",
    "write_dump",
]
