"""compacting a database next to where it lives, in a process of its own (#3140)."""

from __future__ import annotations

import os
import sqlite3
import subprocess

import pytest

from core.maintenance import compact as C


def _db(folder, name="library.db"):
    path = str(folder / name)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, b BLOB)")
    conn.executemany("INSERT INTO t(b) VALUES(?)", ((os.urandom(4000),) for _ in range(1000)))
    conn.commit()
    conn.execute("DELETE FROM t WHERE id > 250")
    conn.commit()
    return path, conn


def test_it_gets_smaller_with_the_server_still_connected(tmp_path):
    path, server = _db(tmp_path)
    said = C.compact(path)
    assert said["size_before"] > 3_000_000 > 1_500_000 > said["size_after"]
    assert os.path.getsize(path) == said["size_after"]         # nothing left behind in the wal
    assert server.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 250
    assert server.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    server.close()


def test_incremental_vacuum_is_on_afterwards(tmp_path):
    path, server = _db(tmp_path)
    server.close()
    C.compact(path, incremental=True)
    conn = sqlite3.connect(path)
    assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    conn.close()


def test_the_temp_copy_stays_on_the_database_s_own_disk(tmp_path, monkeypatch):
    path, server = _db(tmp_path)
    server.close()
    seen = {}

    def run(cmd, **kwargs):
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess(cmd, 0, '{"size_before": 2, "size_after": 1}', "")

    monkeypatch.setattr(C.subprocess, "run", run)
    assert C.compact(path) == {"size_before": 2, "size_after": 1}
    assert {seen[k] for k in ("SQLITE_TMPDIR", "TMPDIR", "TMP", "TEMP")} == {str(tmp_path)}


def test_it_says_what_went_wrong(tmp_path):
    bad = tmp_path / "not-a.db"
    bad.write_bytes(b"hello " * 500)
    with pytest.raises(RuntimeError, match="not a database"):
        C.compact(str(bad))


def test_the_room_it_needs_is_twice_what_is_in_it(tmp_path):
    path, conn = _db(tmp_path)
    whole = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
    assert 0 < C.room_needed(conn) < whole
    C.compact(path)
    assert C.room_needed(conn) == 2 * os.path.getsize(path)
    conn.close()
