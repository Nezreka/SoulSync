"""A new finding is added to the file -> finding map without reading every
pending finding again: a job filing findings one by one rebuilt the whole map
(49k findings, 93 MB of json, 2.5 s) for each one it filed."""

import json
import sqlite3

import pytest

from core.library2 import validation


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setitem(validation._JSON_LINKS, 'key', None)
    monkeypatch.setitem(validation._JSON_LINKS, 'links', {})
    c = sqlite3.connect(':memory:')
    c.execute("CREATE TABLE repair_findings(id INTEGER PRIMARY KEY, status TEXT, details_json TEXT)")
    return c


def _add(conn, fid, file_id, status='pending'):
    conn.execute("INSERT INTO repair_findings VALUES(?,?,?)",
                 (fid, status, json.dumps({'library_v2': {'file_id': file_id}})))
    conn.commit()


def _count_full_reads(conn, monkeypatch):
    reads = []
    real = validation._add_json_links

    def spy(links, rows):
        rows = list(rows)
        reads.append(len(rows))
        return real(links, rows)
    monkeypatch.setattr(validation, '_add_json_links', spy)
    return reads


def test_a_new_finding_reads_only_itself(conn, monkeypatch):
    for i in range(1, 6):
        _add(conn, i, 100 + i)
    reads = _count_full_reads(conn, monkeypatch)
    validation._json_file_links(conn)
    _add(conn, 6, 200)
    links = validation._json_file_links(conn)
    assert reads == [5, 1]
    assert links['200'] == {6} and links['101'] == {1}


def test_a_finding_put_back_still_rebuilds(conn, monkeypatch):
    _add(conn, 1, 101)
    _add(conn, 2, 102, status='resolved')
    reads = _count_full_reads(conn, monkeypatch)
    validation._json_file_links(conn)
    conn.execute("UPDATE repair_findings SET status='pending' WHERE id=2")
    validation.forget_pending_count()  # what the repair worker's reopen paths call
    conn.commit()
    links = validation._json_file_links(conn)
    assert reads == [1, 2] and links['102'] == {2}


def test_after_the_ttl_the_whole_map_is_read_again(conn, monkeypatch):
    _add(conn, 1, 101)
    reads = _count_full_reads(conn, monkeypatch)
    validation._json_file_links(conn)
    validation._JSON_LINKS['at'] -= validation._JSON_LINKS_TTL + 1
    _add(conn, 2, 102)
    validation._json_file_links(conn)
    assert reads == [1, 2]


class _InTx:
    """a connection with a write transaction open"""

    def __init__(self, conn):
        self._conn = conn
        self.in_transaction = True

    def execute(self, *a):
        return self._conn.execute(*a)


def test_a_map_only_old_is_not_rebuilt_inside_a_write_transaction(conn, monkeypatch):
    _add(conn, 1, 101)
    reads = _count_full_reads(conn, monkeypatch)
    validation._json_file_links(conn)
    validation._JSON_LINKS['at'] -= validation._JSON_LINKS_TTL + 1
    validation._json_file_links(_InTx(conn))
    assert reads == [1]                      # kept, no whole pass under the lock
    validation._json_file_links(conn)
    assert reads == [1, 1]                   # the next call outside rebuilds it


def test_inside_transactions_only_it_is_still_rebuilt_eventually(conn, monkeypatch):
    _add(conn, 1, 101)
    reads = _count_full_reads(conn, monkeypatch)
    validation._json_file_links(conn)
    validation._JSON_LINKS['at'] -= 3 * validation._JSON_LINKS_TTL + 1
    validation._json_file_links(_InTx(conn))
    assert reads == [1, 1]
