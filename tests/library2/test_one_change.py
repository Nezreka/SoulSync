"""A repair walks the library while the server writes beside it (#2974). On one
start 161 artists kept a stranger's id: each was read, somebody else wrote, and
sqlite refused the change without waiting."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from core.library2.artist_identity_repair import _each


@pytest.fixture
def two(tmp_path):
    """one database, the repair's connection and somebody else's"""
    path = str(tmp_path / "library.db")
    with closing(sqlite3.connect(path, timeout=0.05)) as mine, closing(sqlite3.connect(path, timeout=0.05)) as theirs:
        mine.execute("PRAGMA journal_mode=WAL")
        mine.execute("CREATE TABLE artists(name TEXT)")
        mine.execute("INSERT INTO artists VALUES('Barry White')")
        mine.commit()
        yield mine, theirs


def names(conn):
    return [name for (name,) in conn.execute("SELECT name FROM artists")]


def test_whoever_writes_beside_it_waits(two):
    mine, theirs = two
    waited = []

    def work():
        assert names(mine) == ["Barry White"]
        try:
            theirs.execute("INSERT INTO artists VALUES('Sade')")
            theirs.commit()
        except sqlite3.OperationalError as exc:
            theirs.rollback()
            waited.append(str(exc))
        mine.execute("UPDATE artists SET name='Lucky White' WHERE name='Barry White'")
        return "done"

    assert _each(mine, "artist #1", work) == "done"
    assert waited == ["database is locked"]
    assert not mine.in_transaction and names(theirs) == ["Lucky White"]     # stored, nobody has to wait on


def test_a_lock_that_stays_shut_is_not_the_rows_fault(two):
    mine, theirs = two
    theirs.execute("BEGIN IMMEDIATE")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        _each(mine, "artist #1", lambda: mine.execute("UPDATE artists SET name='x'"))
    theirs.rollback()
    assert not mine.in_transaction and names(mine) == ["Barry White"]


@pytest.mark.parametrize("callers", [True, False], ids=["in the caller's transaction", "on its own"])
def test_a_failure_takes_back_its_own_row_and_nothing_else(two, callers):
    mine, theirs = two
    if callers:
        mine.execute("INSERT INTO artists VALUES('Sade')")

    def work():
        mine.execute("UPDATE artists SET name='half done'")
        raise ValueError("broken")

    assert _each(mine, "artist #1", work) is None
    assert mine.in_transaction is callers
    assert names(mine) == ["Barry White", "Sade"][:1 + callers] and names(theirs) == ["Barry White"]
    mine.commit()
    assert names(theirs) == names(mine)
