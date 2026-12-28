"""Offline soak for guide retention, Discover churn and WAL copy pacing.

Run with python -m scripts.benchmark_sustained --cycles 12 --days 31.
Uses synthetic rows and a temporary database. Never imports web_server.
"""
import argparse
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from core import backup_jobs, db_integrity
from core.background_work import governor
from core.diagnostics.memory_tracker import process_sample
from core.player.guide import schedule


def browse(start, days, caches):
    from api import discover_routes as routes

    clock = schedule.GuideClock("UTC")
    pool = [{"key": str(n), "title": str(n), "seconds": 240} for n in range(128)]
    for day in range(start, start + days):
        at = (20000 + day) * schedule.DAY_MS
        for channel, cache in caches.items():
            programs = schedule.programs_in_window(channel, pool, at, at + 3600000, {}, clock, cache)
            assert programs and len(cache) <= schedule._MAX_DAYS
        for n in range(12):
            key = routes.shelf_key("bench", f"/shelf/{day}", n, None, "en")
            routes._remember_shelf(key, (bytes([n]) * 160000, 200, "application/json"))
    counts = routes.shelf_counts()
    assert counts["shelves"] <= routes._MAX_SHELVES
    assert counts["shelf_bytes"] <= routes._MAX_SHELF_BYTES


def copy_benchmark(folder):
    db = str(folder / "wal.db")
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE items(id INTEGER PRIMARY KEY, data BLOB)")
        writer.executemany("INSERT INTO items VALUES (?, zeroblob(4096))", ((n,) for n in range(4096)))
        writer.commit()
        writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        times = {"idle": [], "normal": []}
        for index, label in enumerate(("normal", "idle", "idle", "normal", "normal", "idle")):
            dst = str(folder / f"copy-{index}.db")
            baseline = writer.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            writes = []

            def progress(stage, done, total, writes=writes):
                if stage == "copy" and 0 < done < total:
                    writer.execute("INSERT INTO items(data) VALUES ('during snapshot')")
                    writer.commit()
                    writes.append(done)

            monitor = governor.never_pauses() if label == "idle" else None
            if monitor:
                monitor.refresh()
            with patch.object(governor, "current_governor", return_value=monitor), \
                    patch.object(db_integrity, "_GENTLE_STEP_PAGES", 256):
                start = time.perf_counter()
                backup_jobs.snapshot(db, dst, gentle=True, progress=progress)
                times[label].append(round(1000 * (time.perf_counter() - start)))
            with closing(sqlite3.connect(dst)) as copy:
                assert copy.execute("SELECT COUNT(*) FROM items").fetchone()[0] == baseline
                assert copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            assert writes and writes == sorted(set(writes))
        print(json.dumps({"snapshot_ms": times}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cycles", type=int, default=12)
    parser.add_argument("--days", type=int, default=31)
    parser.add_argument("--idle-seconds", type=float, default=1)
    args = parser.parse_args()
    if args.cycles < 1 or args.days < 1 or args.idle_seconds < 0:
        parser.error("Use positive cycles and days and a non-negative idle interval")
    caches = {f"music-{i}": {} for i in range(12)}
    with TemporaryDirectory() as tmp:
        copy_benchmark(Path(tmp))
    for cycle in range(args.cycles):
        browse(cycle * args.days, args.days, caches)
        time.sleep(args.idle_seconds)
        print(json.dumps({"cycle": cycle + 1, "days_cached": sum(map(len, caches.values())),
                          **process_sample()}), flush=True)


if __name__ == "__main__":
    main()
