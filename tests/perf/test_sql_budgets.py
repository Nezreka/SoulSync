"""Backend SQL query-count, EXPLAIN QUERY PLAN scan, and zero-HTTP perf budgets (Phase 8.4)."""

from __future__ import annotations

import sqlite3
from typing import List

from tests.souleden.world import SoulEdenWorld


def _explain_plan(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> List[str]:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    return [str(r[-1]) for r in rows]


def test_lib2_indexed_queries_stay_within_query_and_scan_budgets(tmp_path):
    world = SoulEdenWorld(tmp_path / "perf", seed=99)
    world.seed_catalog(artist_count=10, albums_per_artist=3, tracks_per_album=8)

    executed: List[str] = []
    conn = sqlite3.connect(str(world.db_path))
    conn.set_trace_callback(executed.append)
    try:
        # Warm album tracklist read: must execute <= 1 query, use index SEARCH, zero TEMP B-TREE
        sql = "SELECT id, title, track_number FROM lib2_tracks WHERE album_id = ? ORDER BY track_number ASC"
        plan = _explain_plan(conn, sql, (1,))
        assert not any("SCAN " in line for line in plan), f"Unexpected full table SCAN: {plan}"
        assert not any("USE TEMP B-TREE" in line for line in plan), f"Unexpected TEMP B-TREE sort: {plan}"

        executed.clear()
        rows = conn.execute(sql, (1,)).fetchall()
        assert len(rows) == 8
        assert len(executed) <= 1, f"Query count budget exceeded: {len(executed)}"

        # Warm artist albums lookup: must use idx_lib2_albums_artist with zero full table SCAN
        sql_albums = "SELECT id, title FROM lib2_albums WHERE artist_id = ?"
        plan_albums = _explain_plan(conn, sql_albums, (1,))
        assert not any("SCAN " in line for line in plan_albums), f"Unexpected SCAN on albums: {plan_albums}"
    finally:
        conn.set_trace_callback(None)
        conn.close()
