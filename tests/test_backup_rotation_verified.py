"""the rotation after a backup read every backup again with quick_check
before deciding what to delete: on a 20 GB database that is tens of minutes
of disk reads, even when nothing was to be deleted, and the first file it
read was the backup safe_backup had verified a moment before."""

import os
import time

from core import db_integrity as dbi


def _files(tmp_path, n):
    paths = []
    for i in range(n):
        p = tmp_path / f"music.db.backup_202612{i + 1:02d}_010203"
        p.write_bytes(b"x")
        os.utime(p, (time.time() + i, time.time() + i))
        paths.append(str(p))
    return paths          # oldest first


def test_nothing_to_delete_checks_nothing(tmp_path):
    checked = []
    paths = _files(tmp_path, 5)
    assert dbi.prune_backups(paths, 5, health_check=lambda p: checked.append(p) or True) == []
    assert checked == []


def test_the_backup_just_verified_is_not_read_again(tmp_path):
    checked = []
    paths = _files(tmp_path, 7)
    newest = paths[-1]
    out = dbi.prune_backups(paths, 5, health_check=lambda p: checked.append(p) or True,
                            verified=newest)
    assert checked == []
    assert out == paths[:2]


def test_a_broken_newer_backup_still_protects_the_verified_one(tmp_path):
    checked = []
    paths = _files(tmp_path, 7)
    verified = paths[-2]          # a newer one exists and fails its check
    out = dbi.prune_backups(paths, 5, health_check=lambda p: checked.append(p) or False,
                            verified=verified)
    assert checked == [paths[-1]]
    assert verified not in out and out == paths[:2]


def test_rotate_passes_the_verified_backup_on(tmp_path, monkeypatch):
    db = tmp_path / "music.db"
    db.write_bytes(b"x")
    paths = _files(tmp_path, 6)
    checked = []
    monkeypatch.setattr(dbi, "is_healthy", lambda p, **k: checked.append(p) or True)
    monkeypatch.setattr(dbi, "list_backups", lambda _db: list(paths))
    removed = dbi.rotate_backups(str(db), 5, verified=paths[-1])
    assert removed == paths[:1]
    assert checked == []
