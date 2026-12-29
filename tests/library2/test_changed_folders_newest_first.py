"""The folders added since the last scan are found from the newest file rows,
without reading the whole table (added_at has no index: 42 s per scan on a
library of 1.2M files)."""

import sqlite3

from core.library2 import scan_paths as sp


def _db(rows):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, path TEXT,"
                 " added_at TEXT, updated_at TEXT, file_state TEXT)")
    conn.executemany("INSERT INTO lib2_track_files (path, added_at, updated_at, file_state)"
                     " VALUES (?, ?, ?, ?)", rows)
    return conn


def test_new_rows_at_the_end_are_found_and_the_walk_stops_early():
    old = [(f"/m/Old{i}/A/1.flac", "2026-01-01 00:00:00", "2026-01-01 00:00:00", "active")
           for i in range(sp.OLDER_RUN_STOP + 50)]
    new = [("/m/New/A/1.flac", "2026-12-27 21:00:00", "2026-12-27 21:00:00", "active"),
           ("/m/New/A/2.flac", "2026-12-27 21:00:01", "2026-12-27 21:00:01", "active"),
           ("/m/Gone/A/1.flac", "2026-12-27 21:00:02", "2026-12-27 21:00:02", "deleted")]
    conn = _db(old + new)
    seen = []
    conn.set_trace_callback(seen.append)
    assert sp.changed_folders(conn, "2026-12-27 20:00:00", added_only=True) == ["/m/New/A"]
    # the walk stopped: a row far below the run was never needed
    assert not any("added_at >=" in q for q in seen)


def test_a_row_with_an_older_date_among_the_new_ones_does_not_stop_the_walk():
    rows = [("/m/Old/A/1.flac", "2026-01-01 00:00:00", "2026-01-01 00:00:00", "active"),
            ("/m/First/A/1.flac", "2026-12-27 21:00:00", None, "active"),
            ("/m/Kept/A/1.flac", "2025-05-05 00:00:00", None, "active"),   # imported with its own date
            ("/m/Second/A/1.flac", "2026-12-27 21:05:00", None, "active")]
    conn = _db(rows)
    assert sp.changed_folders(conn, "2026-12-27 20:00:00", added_only=True) == [
        "/m/Second/A", "/m/First/A"]


def test_updated_rows_still_count_without_added_only():
    rows = [("/m/Touched/A/1.flac", "2026-01-01 00:00:00", "2026-12-27 21:00:00", "active"),
            ("/m/New/A/1.flac", "2026-12-27 21:00:00", "2026-12-27 21:00:00", "active")]
    conn = _db(rows)
    assert sp.changed_folders(conn, "2026-12-27 20:00:00") == ["/m/New/A", "/m/Touched/A"]


def test_the_limit_still_tells_too_many_apart():
    rows = [(f"/m/N{i}/A/1.flac", "2026-12-27 21:00:00", None, "active") for i in range(40)]
    conn = _db(rows)
    assert len(sp.changed_folders(conn, "2026-12-27 20:00:00", limit=26, added_only=True)) == 26
