"""the file -> finding map is read from sqlite as one row.

python's sqlite module hands the GIL back for every row it steps. a whole
pass over a quarter of a million pending findings, in a process whose other
threads were busy, waited for the GIL once per row and took minutes instead
of the two seconds sqlite needs. the pairs now come back as one json row.
"""

from __future__ import annotations

import json
import sqlite3

from core.library2 import validation


class _CountingConn:
    def __init__(self, conn):
        self._conn = conn
        self.rows = []

    def execute(self, sql, *args):
        cursor = self._conn.execute(sql, *args)
        if "repair_findings" in sql and "COUNT(*)" not in sql and "MAX(id)" not in sql:
            fetched = cursor.fetchall()
            self.rows.append(len(fetched))
            return iter(fetched) if not fetched else _Rows(fetched)
        return cursor

    def __getattr__(self, name):
        return getattr(self._conn, name)


class _Rows(list):
    def fetchone(self):
        return self[0] if self else None


def _db():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, "
                 "details_json TEXT, status TEXT DEFAULT 'pending')")
    rows = [{"validation": {"file_id": 1}},
            {"library_v2": {"file_id": "2 "}, "validation": {"file_id": 3}},
            {"library_v2": {"file_id": "Ünï"}},
            {"other": 1}]
    for details in rows:
        conn.execute("INSERT INTO repair_findings (details_json) VALUES (?)", (json.dumps(details),))
    conn.execute("INSERT INTO repair_findings (details_json) VALUES ('not json file_id')")
    conn.execute("INSERT INTO repair_findings (details_json, status) VALUES (?, 'resolved')",
                 (json.dumps({"validation": {"file_id": 9}}),))
    return conn


def test_the_map_is_the_same_and_read_as_one_row():
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = _CountingConn(_db())
    links = validation._json_file_links(conn)
    assert links == {"1": {1}, "2": {2}, "3": {2}, "Ünï": {3}}
    assert conn.rows == [1]


def test_new_findings_are_read_as_one_row_too():
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    raw = _db()
    conn = _CountingConn(raw)
    validation._json_file_links(conn)
    for file_id in (7, 8):
        raw.execute("INSERT INTO repair_findings (details_json) VALUES (?)",
                    (json.dumps({"validation": {"file_id": file_id}}),))
    links = validation._json_file_links(conn)
    assert links["7"] == {7} and links["8"] == {8}
    assert conn.rows == [1, 1]


def test_no_pending_findings_is_an_empty_map():
    validation._JSON_LINKS.update(key=None, at=0.0, links={}, counted=0.0)
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE repair_findings (id INTEGER PRIMARY KEY, "
                 "details_json TEXT, status TEXT DEFAULT 'pending')")
    assert validation._json_file_links(conn) == {}
