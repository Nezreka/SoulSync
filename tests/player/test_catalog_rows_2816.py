"""#2816: the player's catalog and the resume row read their rows as one
json row each, not one row at a time (every row stepped waited for the GIL
behind the music side's busy threads: the catalog took 525 s, continue
watching 330 s), and the resume row reads every show's next episode at once
on indexes."""

from __future__ import annotations

import sqlite3

import pytest

from database.packed_rows import packed_rows


@pytest.fixture
def vdb(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(str(tmp_path / "video.db"))
    c = sqlite3.connect(str(db.database_path))
    c.executemany("INSERT INTO genres(id, name) VALUES (?, ?)", [(1, "Drama"), (2, "Comedy")])
    c.executemany("INSERT INTO movies(id, title, has_file, runtime_minutes, server_source, server_id, "
                  "tmdb_id, play_count, view_offset_ms, last_viewed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  [(i, f"m{i}", 1, 90, "plex", str(i), 1000 + i, i % 3 == 0, 0, None) for i in range(1, 41)])
    c.executemany("INSERT INTO movie_genres VALUES (?, ?)", [(i, 1 + i % 2) for i in range(1, 41)])
    c.executemany("INSERT INTO media_files(movie_id, relative_path, runtime_seconds, added_at) VALUES (?,?,?,?)",
                  [(i, f"m{i}.mkv", 5400, "2026-01-01") for i in range(1, 41)])
    c.executemany("INSERT INTO shows(id, title, server_source, server_id, runtime_minutes) VALUES (?,?,?,?,?)",
                  [(s, f"s{s}", "plex", f"s{s}", 40) for s in range(1, 13)])
    c.executemany("INSERT INTO show_genres VALUES (?, ?)", [(s, 1) for s in range(1, 13)])
    eid = 0
    for s in range(1, 13):
        for season in (0, 1, 2):
            c.execute("INSERT INTO seasons(id, show_id, season_number) VALUES (?,?,?)", (s * 10 + season, s, season))
            for ep in range(1, 7):
                eid += 1
                owned = not (season == 2 and ep > 4)
                # shows 1-8 started: watched up to some point, show 3 part way into one
                watched = s <= 8 and season == 1 and ep <= s % 6
                c.execute("INSERT INTO episodes(id, show_id, season_id, season_number, episode_number, "
                          "title, has_file, play_count, last_viewed_at, view_offset_ms, still_url) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (eid, s, s * 10 + season, season, ep, f"e{eid}", int(owned), int(watched),
                           f"2026-03-{s:02d} 0{ep}:00" if watched else None,
                           120000 if (s == 3 and season == 2 and ep == 1) else 0,
                           "x.jpg" if ep % 2 else None))
                if watched:
                    c.execute("INSERT INTO video_watch_state VALUES (7, 'episode', ?, 1, ?, 0)",
                              (eid, f"2026-03-{s:02d} 0{ep}:00"))
                if owned:
                    c.execute("INSERT INTO media_files(episode_id, relative_path, runtime_seconds, added_at) "
                              "VALUES (?,?,?,?)", (eid, f"e{eid}.mkv", 2400, f"2026-02-{1 + eid % 27:02d}"))
    c.execute("UPDATE episodes SET last_viewed_at='2026-03-03 09:00' WHERE id IN "
              "(SELECT id FROM episodes WHERE show_id=3 AND season_number=2 AND episode_number=1)")
    c.commit()
    c.close()
    return db


def test_packed_rows_are_the_rows_in_their_order(vdb):
    conn = vdb._get_connection()
    try:
        conn.execute("CREATE TEMP TABLE t(a INTEGER, b TEXT, c REAL)")
        conn.executemany("INSERT INTO t VALUES (?,?,?)", [(3, "x", 1.5), (1, None, None), (2, "y'\"z", 7.0)])
        sql = "SELECT a, b, c, a IS NOT NULL FROM t ORDER BY a DESC LIMIT ?"
        assert packed_rows(conn, sql, (3,)) == [list(r) for r in conn.execute(sql, (3,))]
        assert packed_rows(conn, "SELECT a FROM t WHERE a > 9") == []
    finally:
        conn.close()


class _Counting:
    """a connection that counts the rows it hands to python"""

    def __init__(self, conn):
        self._conn, self.rows = conn, 0

    def execute(self, *a):
        cur = self._conn.execute(*a)
        outer = self

        class _Cur:
            description = cur.description

            def __iter__(self):
                for r in cur:
                    outer.rows += 1
                    yield r

            def fetchall(self):
                got = cur.fetchall()
                outer.rows += len(got)
                return got

            def fetchone(self):
                got = cur.fetchone()
                outer.rows += got is not None
                return got
        return _Cur()


def test_the_catalog_hands_python_a_handful_of_rows_whatever_the_size(vdb):
    from core.player import catalog
    conn = vdb._get_connection()
    try:
        counting = _Counting(conn)
        raw = catalog.read_all(counting, True, True, True)
    finally:
        conn.close()
    assert len(raw["movies"]) == 40 and len(raw["shows"]) == 12
    assert sum(s[10] for s in raw["shows"]) == 12 * 10     # owned episodes counted, no specials (#3031)
    # one json row a read (and a few small ones), not one row a title or an episode
    assert counting.rows < 40, counting.rows


@pytest.mark.parametrize("watcher", [None, 7])
def test_one_read_picks_what_show_next_up_picks(vdb, watcher):
    started = list(range(1, 13))
    conn = vdb._get_connection()
    try:
        together = vdb._next_ups(conn, started, watcher=watcher)
    finally:
        conn.close()
    for s in started:
        one = vdb.show_next_up(s, watcher=watcher)
        got = dict(together[s]) if s in together else None
        if got:
            got.pop("still_url")
        assert got == one, s
    assert together                                         # the fixture has started shows


def _plans(vdb, run):
    seen = []
    real = vdb._get_connection

    def traced():
        c = real()
        c.set_trace_callback(seen.append)
        return c
    vdb._get_connection = traced
    try:
        run()
    finally:
        del vdb._get_connection
    conn = real()
    try:
        out = {}
        for sql in seen:
            if sql.lstrip().upper().startswith(("SELECT", "WITH")) and "episodes" in sql:
                out[sql] = " | ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + sql))
        return out
    finally:
        conn.close()


@pytest.mark.parametrize("watcher", [None, 7])
def test_the_resume_row_reads_episodes_on_indexes(vdb, watcher):
    rows = []
    plans = _plans(vdb, lambda: rows.extend(vdb.continue_watching(server_source="plex", watcher=watcher)))
    assert rows
    per_show = [p for sql, p in plans.items() if "IN (" in sql and sql.lstrip().startswith("WITH")]
    assert per_show, plans
    for p in per_show:
        assert "SEARCH e USING INDEX" in p, p
        if watcher is not None:
            assert "SEARCH ws_e USING" in p and "profile_id=? AND kind=? AND item_id=?" in p, p
    # one read for every show's episodes, not one a show
    assert len(per_show) == 1
