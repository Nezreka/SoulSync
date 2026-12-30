"""a column a later release added, found missing by two first requests at once."""

import sqlite3
import threading
from pathlib import Path

import pytest

from core.db_columns import add_columns

ROOT = Path(__file__).resolve().parents[1]


def _columns(conn, table="t"):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def test_only_what_is_missing_is_added():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (id INTEGER, a TEXT)")
    for _ in range(2):
        add_columns(conn, "t", [("a", "TEXT"), ("b", "INTEGER NOT NULL DEFAULT 1")])
    assert _columns(conn) == ["id", "a", "b"]
    add_columns(conn.cursor(), "t", [("c", "TEXT")])
    assert _columns(conn)[-1] == "c"


class _LookedTooEarly:
    """read the table's columns before the other request added its one"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, *args):
        return self.conn.execute("SELECT 0, 'id'" if sql.startswith("PRAGMA") else sql, *args)


def test_the_other_request_was_first():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (id INTEGER, a TEXT)")
    add_columns(_LookedTooEarly(conn), "t", [("a", "TEXT"), ("b", "TEXT")])
    assert _columns(conn) == ["id", "a", "b"]


def test_any_other_trouble_is_still_one():
    conn = sqlite3.connect(":memory:")
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        add_columns(conn, "nowhere", [("a", "TEXT")])


def test_the_players_first_requests_at_once(tmp_path):
    """what a browser does on a new server: social, notes and libraries, each
    twice, all at the same moment"""
    from core.player import libraries, notes, social

    class Db:
        database_path = str(tmp_path / "new.db")

        def _get_connection(self):
            return sqlite3.connect(self.database_path, timeout=20)

    for turn in range(5):
        Db.database_path = str(tmp_path / f"new{turn}.db")
        start, wrong = threading.Barrier(6), []

        def ask(ensure, start=start, wrong=wrong):
            start.wait()
            try:
                ensure(Db())
            except Exception as e:  # noqa: BLE001 - any is a 500 for somebody
                wrong.append(repr(e))

        asks = [threading.Thread(target=ask, args=(m.ensure_schema,))
                for m in (social, notes, libraries) for _ in range(2)]
        for t in asks:
            t.start()
        for t in asks:
            t.join()
        assert not wrong


def test_the_players_tables_all_go_this_way():
    """these make themselves on a request. share_links and playlist_catalog are
    made when the database opens, by one at a time"""
    at_start = {"share_links.py", "playlist_catalog.py"}
    bare = [str(p.relative_to(ROOT)) for p in (ROOT / "core" / "player").rglob("*.py")
            if "ADD COLUMN" in p.read_text(encoding="utf-8") and p.name not in at_start]
    assert not bare, f"use core.db_columns.add_columns: {bare}"
