"""Tests for core.db_integrity — the post-incident backup-integrity hardening.

Incident: a WAL-mode DB corrupted on an interrupted write; the backup routine
never checked integrity and rotated oldest-by-mtime, so every rolling backup
copied the corruption and evicted the last good one. These tests pin the
guarantees that make that impossible.
"""

from __future__ import annotations

import os
import sqlite3

import pytest

from core.db_integrity import (
    DBIntegrityError,
    is_healthy,
    prune_backups,
    quick_check,
    safe_backup,
)


def _make_db(path, rows=50):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    c.executemany("INSERT INTO t (v) VALUES (?)", [(f"row-{i}",) for i in range(rows)])
    c.commit()
    c.close()


def _corrupt_file(path):
    """Physically scribble over the middle of a DB file so SQLite sees a
    malformed image (mirrors real page damage)."""
    size = os.path.getsize(path)
    with open(path, "r+b") as f:
        f.seek(size // 2)
        f.write(b"\x00\xff\x00\xff" * 512)


# ── quick_check / is_healthy ───────────────────────────────────────────────

def test_quick_check_ok_on_healthy_db(tmp_path):
    db = str(tmp_path / "good.db")
    _make_db(db)
    assert quick_check(db) == "ok"
    assert is_healthy(db) is True


def test_missing_file_raises(tmp_path):
    with pytest.raises(DBIntegrityError):
        quick_check(str(tmp_path / "nope.db"))
    assert is_healthy(str(tmp_path / "nope.db")) is False


def test_corrupt_db_is_unhealthy(tmp_path):
    db = str(tmp_path / "bad.db")
    _make_db(db, rows=2000)   # big enough that midpoint hits real pages
    _corrupt_file(db)
    # Either quick_check returns a non-'ok' string OR it raises — both mean bad.
    assert is_healthy(db) is False


# ── safe_backup ────────────────────────────────────────────────────────────

def test_safe_backup_of_healthy_db_succeeds(tmp_path):
    src = str(tmp_path / "src.db"); dst = str(tmp_path / "dst.db")
    _make_db(src)
    safe_backup(src, dst)
    assert os.path.exists(dst)
    assert is_healthy(dst)
    # data really copied
    c = sqlite3.connect(dst)
    assert c.execute("SELECT count(*) FROM t").fetchone()[0] == 50
    c.close()


def test_safe_backup_refuses_corrupt_source(tmp_path):
    """The core fix: never produce a backup from a corrupt DB."""
    src = str(tmp_path / "src.db"); dst = str(tmp_path / "dst.db")
    _make_db(src, rows=2000)
    _corrupt_file(src)
    with pytest.raises(DBIntegrityError):
        safe_backup(src, dst)
    # No poisoned backup left behind.
    assert not os.path.exists(dst)


# ── prune_backups (never evict the last good one) ──────────────────────────

def test_prune_keeps_newest_and_deletes_oldest(tmp_path):
    paths = []
    for i in range(7):
        p = str(tmp_path / f"b{i}.db")
        _make_db(p)               # all healthy
        os.utime(p, (1000 + i, 1000 + i))  # b0 oldest ... b6 newest
        paths.append(p)
    to_delete = prune_backups(paths, max_keep=5)
    # 7 - 5 = 2 oldest deleted
    assert set(to_delete) == {str(tmp_path / "b0.db"), str(tmp_path / "b1.db")}


def test_prune_never_deletes_last_healthy_even_when_newer_are_corrupt(tmp_path):
    """The incident scenario: the newest backups are all corrupt. Pruning to
    max_keep must NOT delete the one older healthy backup."""
    healthy = str(tmp_path / "old_good.db")
    _make_db(healthy)
    os.utime(healthy, (1000, 1000))   # oldest

    corrupt = []
    for i in range(6):
        p = str(tmp_path / f"new_bad{i}.db")
        _make_db(p, rows=2000)
        _corrupt_file(p)
        os.utime(p, (2000 + i, 2000 + i))  # all newer than healthy
        corrupt.append(p)

    all_paths = [healthy] + corrupt   # 7 total, max_keep 5 -> delete 2
    to_delete = prune_backups(all_paths, max_keep=5)

    assert len(to_delete) == 2
    # The single healthy (oldest) backup must be protected despite being oldest.
    assert healthy not in to_delete
    # Only corrupt ones get deleted.
    assert all(p in corrupt for p in to_delete)


def test_prune_noop_under_limit(tmp_path):
    paths = []
    for i in range(3):
        p = str(tmp_path / f"b{i}.db"); _make_db(p); paths.append(p)
    assert prune_backups(paths, max_keep=5) == []


# ── empty files (a backup interrupted before its first page) ───────────────

def test_empty_file_is_not_a_healthy_backup(tmp_path):
    # SQLite answers quick_check 'ok' for a 0-byte file
    empty = tmp_path / "music_library.db.backup_x"
    empty.write_bytes(b"")
    assert is_healthy(str(empty)) is False


def test_prune_does_not_protect_empty_backups_over_a_real_one(tmp_path):
    real = str(tmp_path / "real.db")
    _make_db(real)
    os.utime(real, (1000, 1000))
    empties = []
    for i in range(5):
        p = tmp_path / f"empty{i}.db"
        p.write_bytes(b"")
        os.utime(p, (2000 + i, 2000 + i))
        empties.append(str(p))
    to_delete = prune_backups([real] + empties, max_keep=5)
    assert real not in to_delete


def test_failed_backup_leaves_no_empty_file(tmp_path, monkeypatch):
    src = str(tmp_path / "src.db")
    _make_db(src)
    dst = tmp_path / "dst.db"
    real_connect = sqlite3.connect

    class _Breaks:
        def backup(self, _dst):
            raise sqlite3.OperationalError("database is locked")

        def close(self):
            pass

    monkeypatch.setattr(sqlite3, "connect",
                        lambda path, *a, **k: _Breaks() if path == src else real_connect(path, *a, **k))
    with pytest.raises(sqlite3.OperationalError):
        safe_backup(src, str(dst), verify_source=False)
    assert not dst.exists()


def test_a_watched_backup_reports_its_stages_and_bytes(tmp_path, monkeypatch):
    """The startup page shows these (#1062 review, point 4): the copy in steps,
    its bytes growing to the database's size."""
    import core.db_integrity as integrity
    monkeypatch.setattr(integrity, "_BACKUP_STEP_PAGES", 2)
    src = str(tmp_path / "src.db"); dst = str(tmp_path / "dst.db")
    _make_db(src, rows=2000)
    heard = []

    safe_backup(src, dst, progress=lambda stage, done, total: heard.append((stage, done, total)))

    assert [s for s, *_ in heard if s != "copy"] == ["check", "verify"]
    copies = [(done, total) for s, done, total in heard if s == "copy" and total]
    assert len(copies) > 1
    assert copies[-1][0] == copies[-1][1] == os.path.getsize(src)
    assert [d for d, _ in copies] == sorted(d for d, _ in copies)
    assert is_healthy(dst)


def test_a_stepped_backup_finishes_while_another_connection_writes(tmp_path, monkeypatch):
    """#2585: copied in steps, any write between two steps started the backup
    over; an 8 GB export under normal background writes never finished. one
    snapshot is held across the steps now: no restart, and the copy is whole"""
    import os
    import threading
    import time

    import core.db_integrity as dbi

    src = str(tmp_path / "src.db")
    c = sqlite3.connect(src)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE t (x BLOB)")
    c.executemany("INSERT INTO t VALUES (?)", [(os.urandom(2000),) for _ in range(5000)])
    c.commit()
    c.close()
    monkeypatch.setattr(dbi, "_BACKUP_STEP_PAGES", 16)

    stop = threading.Event()

    def writer():
        w = sqlite3.connect(src, timeout=30)
        while not stop.is_set():
            w.execute("INSERT INTO t VALUES (?)", (os.urandom(2000),))
            w.commit()
            time.sleep(0.001)
        w.close()

    seen = []

    def progress(stage, done, total):
        if stage == "copy" and total:
            seen.append(done)
            if len(seen) > 5000:
                raise RuntimeError("the backup kept starting over")

    th = threading.Thread(target=writer)
    th.start()
    try:
        dbi.safe_backup(src, str(tmp_path / "copy.db"), progress=progress)
    finally:
        stop.set()
        th.join(10)
    assert seen == sorted(seen), "the copy went backwards: it restarted"
    out = sqlite3.connect(str(tmp_path / "copy.db"))
    assert out.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert out.execute("SELECT count(*) FROM t").fetchone()[0] >= 5000
    out.close()
