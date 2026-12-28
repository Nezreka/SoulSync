"""the cache trim deleted chunk after chunk with no gap: each commit freed the
write lock for less time than a waiting writer sleeps between two tries, so
everyone else ran into "database is locked" for minutes."""

from __future__ import annotations

import sqlite3

from core.metadata import cache as cache_module
from core.metadata.cache import _delete_ids_in_chunks


class _Conn(sqlite3.Connection):
    pass


def _table(rows):
    conn = sqlite3.connect(":memory:", factory=_Conn)
    conn.execute("CREATE TABLE t(id INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    conn.commit()
    return conn


def _run(conn, ids, seconds_per_row):
    """delete with a clock that charges each row; returns (removed, rests, chunk sizes)."""
    now, rests, sizes, left = [0.0], [], [], [conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]]
    ticks = [0]

    def clock():
        ticks[0] += 1
        if ticks[0] % 2 == 0:  # the end of a chunk
            count = conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
            sizes.append(left[0] - count)
            now[0] += sizes[-1] * seconds_per_row
            left[0] = count
        return now[0]

    def sleep(seconds):
        assert not conn.in_transaction  # resting with the lock held helps nobody
        rests.append(seconds)

    return _delete_ids_in_chunks(conn, "t", ids, clock=clock, sleep=sleep), rests, sizes


def test_every_chunk_is_followed_by_a_rest_a_waiting_writer_can_use():
    removed, rests, sizes = _run(_table(1200), list(range(1200)), 0.0)
    assert removed == 1200 and sizes == [25, 50, 100, 200, 200, 200, 200, 200, 25]
    assert len(rests) == 8 and all(r >= 0.15 for r in rests)  # none after the last


def test_slow_chunks_shrink_and_rest_as_long_as_they_took():
    removed, rests, sizes = _run(_table(2000), list(range(2000)), 0.1)  # 2.5 s per 25
    assert removed == 2000
    assert sizes[:4] == [25, 12, 6, 5] and max(sizes[3:]) <= 5
    assert abs(rests[0] - 2.5) < 1e-6 and abs(rests[1] - 1.2) < 1e-6


def test_the_rest_and_the_chunk_have_limits():
    _removed, rests, sizes = _run(_table(1100), list(range(1100)), 1.0)
    assert max(rests) == cache_module._REST_MAX_SECONDS
    assert min(sizes[:-1]) == cache_module._CHUNK_MIN_ROWS  # the last one is what is left


def test_nothing_to_delete_does_not_wait():
    assert _run(_table(3), [], 0.0) == (0, [], [])


def test_very_slow_chunks_go_down_to_a_handful_of_rows():
    """on a loaded disk one chunk of 25 rows held the lock 30 s+: the
    smallest chunk (reached by the shrinking above) is a few rows"""
    assert cache_module._CHUNK_MIN_ROWS <= 5


def test_the_first_chunk_is_small_whatever_came_before():
    """the first chunk of a delete held the lock 17 s on a loaded disk when it
    was 500 rows: every delete starts small and grows only while quick"""
    _removed, _rests, sizes = _run(_table(3000), list(range(3000)), 0.0)
    assert sizes[0] == cache_module._CHUNK_START_ROWS <= 25
    assert max(sizes) == cache_module._MAINTENANCE_CHUNK      # quick chunks still grow to the cap
