"""#2599: a backup folder on a NAS. the backup was made and then checked in
place over NFS, and SQLite's integrity check (pages read all over the file)
sat for an hour on an 8 GB backup; the rotation read every old backup the
same way. now a backup bound for another drive is made and checked beside
the database, moved over in one pass and read back, and carries a record of
its check so the rotation doesn't read it again."""

from __future__ import annotations

import json
import os
import sqlite3

import pytest

from core import db_integrity as dbi


@pytest.fixture()
def drives(tmp_path, monkeypatch):
    """the database's own folder and a 'nas' folder that counts as another drive"""
    home = tmp_path / "db"
    nas = tmp_path / "nas"
    home.mkdir()
    nas.mkdir()
    src = home / "music_library.db"
    conn = sqlite3.connect(src)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(500)])
    conn.commit()
    conn.close()
    nas_dir = os.path.normcase(str(nas))
    monkeypatch.setattr(dbi, "_same_drive", lambda a, b: nas_dir not in (os.path.normcase(a), os.path.normcase(b)))
    return home, nas, src


def _checks(monkeypatch):
    """every full integrity check, by file"""
    seen = []
    real = dbi.quick_check

    def counted(path, **kw):
        seen.append(os.path.basename(path))
        return real(path, **kw)
    monkeypatch.setattr(dbi, "quick_check", counted)
    return seen


def test_a_nas_backup_is_checked_beside_the_database_then_moved(drives, monkeypatch):
    home, nas, src = drives
    seen = _checks(monkeypatch)
    stages = []
    dst = nas / "music_library.db.backup_20261210_221304"
    dbi.safe_backup(str(src), str(dst), progress=lambda st, d, t: stages.append(st))
    # the result's check ran on the staged copy, never on the nas file
    assert dst.name not in seen and any(n.endswith(".staging") for n in seen)
    assert dst.exists() and sqlite3.connect(dst).execute("SELECT COUNT(*) FROM t").fetchone()[0] == 500
    assert "transfer" in stages and "confirm" in stages
    # nothing left behind on either side
    assert not any(n.endswith((".staging", ".partial")) for n in os.listdir(home))
    assert not (nas / (dst.name + ".partial")).exists()
    record = json.loads((nas / (dst.name + ".verified")).read_text())
    assert record["size"] == dst.stat().st_size and len(record["sha256"]) == 64


def test_a_copy_that_doesnt_read_back_the_same_is_dropped(drives, monkeypatch):
    home, nas, src = drives
    real_sha = dbi._sha256
    monkeypatch.setattr(dbi, "_sha256", lambda p: "0" * 64 if p.endswith(".partial") else real_sha(p))
    dst = nas / "music_library.db.backup_20261210_221304"
    with pytest.raises(OSError):
        dbi.safe_backup(str(src), str(dst))
    assert os.listdir(nas) == []
    assert not any(n.endswith(".staging") for n in os.listdir(home))


def test_no_room_beside_the_database_makes_it_in_place(drives, monkeypatch):
    home, nas, src = drives
    monkeypatch.setattr(dbi, "room_for", lambda path, need, **k: "Not enough free space")
    seen = _checks(monkeypatch)
    dst = nas / "music_library.db.backup_20261210_221304"
    dbi.safe_backup(str(src), str(dst))
    assert dst.exists() and dst.name in seen


def test_the_rotation_trusts_a_backups_check_record(drives, monkeypatch):
    home, nas, src = drives
    monkeypatch.setattr(dbi, "backup_folder", lambda config=None: str(nas))
    for stamp in ("20261201_000000", "20261202_000000", "20261203_000000"):
        dbi.safe_backup(str(src), str(nas / f"music_library.db.backup_{stamp}"))
    seen = _checks(monkeypatch)
    removed = dbi.rotate_backups(str(src), 2)
    assert [os.path.basename(p) for p in removed] == ["music_library.db.backup_20261201_000000"]
    assert seen == []  # no backup on the nas was read through again
    assert not (nas / "music_library.db.backup_20261201_000000.verified").exists()


def test_a_backup_that_changed_since_its_check_is_checked_again(drives, monkeypatch):
    home, nas, src = drives
    dst = nas / "music_library.db.backup_20261201_000000"
    dbi.safe_backup(str(src), str(dst))
    with open(dst, "ab") as f:
        f.write(b"\0" * 10)
    seen = _checks(monkeypatch)
    dbi.backup_is_healthy(str(dst))
    assert seen == [dst.name]


def test_a_stale_staging_copy_is_swept(drives):
    home, nas, src = drives
    stale = home / ".music_library.db.backup_20261101_000000.staging"
    stale.write_bytes(b"half")
    mine = home / ".other.db.backup_20261101_000000.staging"
    mine.write_bytes(b"not ours")
    dbi.safe_backup(str(src), str(nas / "music_library.db.backup_20261210_221304"))
    assert not stale.exists() and mine.exists()


def test_a_nas_backup_is_restored_from_a_local_copy(drives, monkeypatch):
    home, nas, src = drives
    dst = nas / "music_library.db.backup_20261210_221304"
    dbi.safe_backup(str(src), str(dst))
    with dbi.readable_copy(str(dst), str(src)) as readable:
        assert os.path.dirname(readable) == str(home)
        assert dbi.is_healthy(readable)
    assert not any(n.endswith(".restore-check") for n in os.listdir(home))
    # an old backup still in wal mode is read in place: its -wal holds part of it
    (nas / (dst.name + "-wal")).write_bytes(b"x" * 10)
    with dbi.readable_copy(str(dst), str(src)) as readable:
        assert readable == str(dst)


def test_a_backup_on_the_same_drive_is_used_as_it_is(drives):
    home, nas, src = drives
    dst = home / "music_library.db.backup_20261210_221304"
    dbi.safe_backup(str(src), str(dst))
    assert not (home / (dst.name + ".partial")).exists()
    with dbi.readable_copy(str(dst), str(src)) as readable:
        assert readable == str(dst)


def test_sparse_transfer_preserves_mixed_zero_runs_including_the_last_block(tmp_path, monkeypatch):
    import hashlib

    block = dbi._ZERO_BLOCK
    monkeypatch.setattr(dbi, "_TRANSFER_CHUNK", 4 * len(block))
    chunk = b"x" * len(block)
    data = block + chunk + block * 3 + chunk + block * 2
    src, dst = tmp_path / "in", tmp_path / "out"
    src.write_bytes(data)
    digest = dbi._transfer(str(src), str(dst), lambda *_: None)
    assert digest == hashlib.sha256(data).hexdigest()
    assert dst.read_bytes() == data
    assert not (tmp_path / "out.partial").exists()


def test_sparse_transfer_skips_only_full_blocks_and_falls_back_for_a_stream():
    from io import BytesIO
    block = dbi._ZERO_BLOCK
    out = BytesIO()
    assert dbi._write_transfer_chunk(out, block + b"after") == len(block)
    assert dbi._write_transfer_chunk(out, block[:-1]) == 0
    assert out.getvalue() == block + b"after" + block[:-1]
    out = BytesIO()
    out.seekable = lambda: False
    assert dbi._write_transfer_chunk(out, block) == 0
    assert out.getvalue() == block
