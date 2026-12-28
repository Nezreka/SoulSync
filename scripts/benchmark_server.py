"""Offline server checks. From the checkout run python -m scripts.benchmark_server.

Temporary data only. Compare the same ownership predicates across an index
build, then the same segment writes with and without reusing eviction scans.
"""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from core.library2 import schema
from core.library2.sql_util import ANY_OWNER, owned_sql
from core.player import hls_cast


def _count(db, scope):
    sql = "SELECT COUNT(*) FROM lib2_tracks t WHERE " + owned_sql("track", "t", scope=scope)
    times = []
    for _ in range(5):
        start = perf_counter()
        count = db.execute(sql).fetchone()[0]
        times.append(perf_counter() - start)
    return count, median(times)


def _compare(label, before, after):
    assert before[0] == after[0], label
    print(f"{label:24s} {1000*before[1]:8.2f} ms before  {1000*after[1]:8.2f} ms after  {before[1]/after[1]:.2f}x")


def _moods(db):
    sql = ("SELECT t.album_id, t.mood, COUNT(*) FROM lib2_tracks t "
           "WHERE t.mood IS NOT NULL AND t.mood != '' AND " + owned_sql("track", "t", scope=ANY_OWNER)
           + " GROUP BY t.album_id, t.mood")
    times = []
    for _ in range(5):
        start = perf_counter()
        rows = [tuple(row) for row in db.execute(sql)]
        times.append(perf_counter() - start)
    return rows, median(times)


def ownership(path, n=30000):
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        schema.ensure_library_v2_schema(db, run_backfills=False)
        db.commit()
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("CREATE INDEX IF NOT EXISTS idx_lib2_track_files_active_track ON lib2_track_files(track_id) "
                   "WHERE path IS NOT NULL AND path <> '' AND COALESCE(file_state,'active')='active'")
        db.executemany("INSERT INTO lib2_tracks(id, album_id, title) VALUES (?, ?, 'test')",
                       ((i, i // 10 + 1) for i in range(1, n + 1)))
        blob = '{"artist":"' + 'x' * 1400 + '"}'
        db.executemany("INSERT INTO lib2_track_files(track_id, owner_profile_id, path, format, tags_json) "
                       "VALUES (?, ?, ?, 'flac', ?)",
                       ((i, 2 if i % 4 == 0 else None, f"/{i}.flac" if i % 20 else '  ', blob)
                        for i in range(1, n + 1)))
        db.commit()
        db.execute("ANALYZE")
        before = [_count(db, scope) for scope in (ANY_OWNER, 2)]
        start = perf_counter()
        schema._ensure_live_file_index(db.cursor())
        db.commit()
        print(f"Index build and analysis {(perf_counter()-start)*1000:.2f} ms")
        for label, old, scope in zip(("all owners", "single owner"), before, (ANY_OWNER, 2), strict=True):
            _compare(f"{n} files, {label}", old, _count(db, scope))
        db.execute("UPDATE lib2_tracks SET mood='Happy' WHERE id % 97 = 0")
        moods = _moods(db)
        schema._ensure_track_mood_index(db.cursor())
        db.commit()
        _compare("sparse track moods", moods, _moods(db))


def segments(root, reuse, n=1000):
    h = hls_cast
    source = root.parent / "sample"
    source.write_bytes(b"ts")
    with (patch.object(h, "segment_cache_dir", return_value=root),
          patch.object(h, "_segment_cache_cap_bytes", return_value=2 * n),
          patch.object(h, "_store_oldest", []), patch.object(h, "_store_root_tracked", None),
          patch.object(h, "_store_total_bytes", None)):
        for i in range(n):
            path = h._store_path("sample", i)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"ts")
            os.utime(path, (100000 + i, 100000 + i))
        with h._store_lock:
            h._store_rebuild_total_locked(root)
        times = []
        for i in range(n, n + 25):
            if not reuse:
                h._store_oldest.clear()
            start = perf_counter()
            assert h._store_put("sample", i, source)
            times.append(perf_counter() - start)
        kept = sorted(int(p.stem) for p in root.rglob("*.ts"))
        assert kept == list(range(25, n + 25))
        return kept, sum(times)


if __name__ == "__main__":
    print("SQLite", sqlite3.sqlite_version)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        ownership(folder / "library.db")
        _compare("25 full-cache writes", segments(folder / "before", False), segments(folder / "after", True))
