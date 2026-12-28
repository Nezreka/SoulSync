"""#2588: backups can go to a folder the admin picks (another drive, a NAS,
a mounted folder in docker). unset, they go beside each database as before.
backups made before stay listed, restorable and deletable; a picked folder
that is gone is refused, never a silent fallback to the database's drive."""

from __future__ import annotations

import os
import sqlite3

import pytest
from flask import Flask

import core.profile_context as profile_context
from api import database_admin
from core import db_integrity as dbi


class _Cfg:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


@pytest.fixture()
def env(tmp_path, monkeypatch):
    cfg = _Cfg()
    import core.settings
    monkeypatch.setattr(core.settings, "config_manager", cfg)
    db = tmp_path / "data" / "music_library.db"
    db.parent.mkdir()
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE t (x)")
    c.execute("INSERT INTO t VALUES (1)")
    c.commit()
    c.close()
    monkeypatch.setenv("DATABASE_PATH", str(db))
    other = tmp_path / "nas"
    other.mkdir()
    return cfg, str(db), str(other)


def test_unset_is_beside_the_database_as_before(env):
    cfg, db, _ = env
    assert dbi.backup_folder() is None
    assert dbi.new_backup_path(db, "20261210_120000") == db + ".backup_20261210_120000"


def test_a_picked_folder_gets_new_backups_and_old_ones_stay_found(env):
    cfg, db, nas = env
    dbi.safe_backup(db, db + ".backup_20261201_000000")           # made before
    cfg.values[dbi.BACKUP_FOLDER_KEY] = nas
    new = dbi.new_backup_path(db, "20261210_120000")
    assert os.path.dirname(new) == nas
    dbi.safe_backup(db, new)
    names = [os.path.basename(p) for p in dbi.list_backups(db)]
    assert names == ["music_library.db.backup_20261201_000000", "music_library.db.backup_20261210_120000"]
    assert dbi.find_backup(db, "music_library.db.backup_20261201_000000") == db + ".backup_20261201_000000"
    assert dbi.find_backup(db, "music_library.db.backup_20261210_120000") == new
    assert dbi.find_backup(db, "../music_library.db.backup_20261210_120000") is None
    # rotation counts both places as one set
    dbi.rotate_backups(db, 1)
    assert [os.path.basename(p) for p in dbi.list_backups(db)] == ["music_library.db.backup_20261210_120000"]


def test_a_picked_folder_that_is_gone_is_refused_not_fallen_back_from(env):
    cfg, db, nas = env
    cfg.values[dbi.BACKUP_FOLDER_KEY] = os.path.join(nas, "unplugged")
    with pytest.raises(OSError, match="can't be used"):
        dbi.new_backup_path(db, "20261210_120000")


@pytest.fixture()
def client(env, monkeypatch):
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(database_admin.bp)
    return app.test_client()


def test_the_setting_checks_the_folder_before_saving(env, client):
    cfg, db, nas = env
    r = client.post("/api/database/backups/folder", json={"folder": os.path.join(nas, "nope")})
    assert r.status_code == 400 and "doesn't exist" in r.get_json()["error"]
    assert dbi.BACKUP_FOLDER_KEY not in cfg.values
    r = client.post("/api/database/backups/folder", json={"folder": "relative/path"})
    assert r.status_code == 400
    r = client.post("/api/database/backups/folder", json={"folder": nas}).get_json()
    assert r["success"] and r["folder"] == nas
    r = client.post("/api/database/backups/folder", json={"folder": ""}).get_json()
    assert r["success"] and r["folder"] == ""             # beside the database again


def test_a_manual_backup_lands_in_the_picked_folder_and_restores_from_it(env, client, monkeypatch):
    cfg, db, nas = env
    cfg.values[dbi.BACKUP_FOLDER_KEY] = nas
    monkeypatch.setattr("core.backup_companions.companion_databases", lambda: [])
    r = client.post("/api/database/backup")
    assert r.status_code == 200, r.get_json()
    made = [n for n in os.listdir(nas) if dbi._BACKUP_NAME.search(n)]
    assert len(made) == 1
    listed = client.get("/api/database/backups").get_json()["backups"]
    assert [b["filename"] for b in listed] == made


def test_async_music_backup_is_invisible_until_verified_and_keeps_the_lock(env, client, monkeypatch):
    import threading
    from core import backup_jobs
    cfg, db, nas = env
    cfg.values[dbi.BACKUP_FOLDER_KEY] = nas
    real = dbi.is_healthy
    verifying, release = threading.Event(), threading.Event()

    def check(path):
        if path != db:
            verifying.set()
            assert release.wait(10)
        return real(path)

    def companions(stamp, keep):
        assert dbi.backup_lock.locked()
        return []

    monkeypatch.setattr(dbi, "is_healthy", check)
    monkeypatch.setattr("core.backup_companions.backup_companions", companions)
    headers = {"Prefer": "respond-async"}
    response = client.post("/api/database/backup", headers=headers)
    assert response.status_code == 202
    ident = response.get_json()["job_id"]
    url = "/api/database/backup/status/" + ident
    try:
        assert verifying.wait(10)
        assert client.get(url).get_json()["stage"] == "verify"
        assert dbi.list_backups(db) == []
        assert client.post("/api/database/backup", headers=headers).status_code == 409
        assert backup_jobs.status("video", ident) is None
        assert backup_jobs.start("video", lambda report: {})[1] == 409
    finally:
        release.set()
    assert dbi.backup_lock.acquire(timeout=10)
    dbi.backup_lock.release()
    job = client.get(url).get_json()
    assert not job["pending"] and job["result"]["success"]
    path, = dbi.list_backups(db)
    assert dbi.is_healthy(path) and os.path.exists(path + ".verified")
    assert not any(name.endswith(".partial") for name in os.listdir(nas))


def test_atomic_verification_failure_keeps_existing_snapshot_and_cleans_partial(env, monkeypatch):
    from core import backup_jobs
    _, db, _ = env
    good = db + ".backup_20260501_010100"
    failed = db + ".backup_20260502_010100"
    backup_jobs.snapshot(db, good, gentle=True)
    with pytest.raises(FileExistsError):
        backup_jobs.snapshot(db, good, gentle=True)
    monkeypatch.setattr(dbi, "is_healthy", lambda path: path == db)
    with pytest.raises(dbi.DBIntegrityError):
        backup_jobs.snapshot(db, failed, gentle=True)
    assert dbi.list_backups(db) == [good]
    assert dbi.quick_check(good) == "ok"
    assert not os.path.exists(failed + ".partial")
    assert not os.path.exists(failed + ".verified")


def test_a_background_backup_that_fails_says_why():
    """the reason was in the answer before; as a job it only said to read the log"""
    from core import backup_jobs, db_integrity as dbi

    def full(_report):
        raise OSError("Not enough room in the backup folder.")

    answer, code = backup_jobs.start("video", full)
    assert code == 202 and dbi.backup_lock.acquire(timeout=10)
    dbi.backup_lock.release()
    job = backup_jobs.status("video", answer["job_id"])
    assert job["result"] == {"success": False, "error": "Not enough room in the backup folder."}
