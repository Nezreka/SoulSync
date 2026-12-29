"""Compressed backups (Settings > System > Backups): with the option on, every
rolling backup of the music database but the newest is packed once it has
passed its check. The newest stays a plain file; a packed one is unpacked
beside the database to be checked and restored. Off (the default), nothing
changes."""

from __future__ import annotations

import contextlib
import gzip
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
    c.executemany("INSERT INTO t VALUES (?)", [("row %d" % i,) for i in range(2000)])
    c.commit()
    c.close()
    monkeypatch.setenv("DATABASE_PATH", str(db))
    monkeypatch.setattr(dbi, "_PACK_MAX_PAUSE_SECONDS", 0.0)
    return cfg, str(db)


def _backups(db, stamps):
    made = []
    for i, stamp in enumerate(stamps):
        path = f"{db}.backup_{stamp}"
        dbi.safe_backup(db, path)
        with open(path + ".meta.json", "w") as f:
            f.write('{"version": "3.7.5"}')
        os.utime(path, (1_000_000 + i * 100, 1_000_000 + i * 100))
        made.append(path)
    return made


def _names(db):
    return [os.path.basename(p) for p in dbi.list_backups(db)]


def test_off_by_default_nothing_is_packed(env):
    cfg, db = env
    _backups(db, ["20261201_000000", "20261202_000000"])
    assert dbi.backups_compressed() is False
    assert dbi.compress_older_backups(db) == []
    assert dbi.compress_older_backups_soon(db) is None
    assert not any(n.endswith(".gz") for n in _names(db))


def test_every_backup_but_the_newest_is_packed_and_unpacks_to_the_same_bytes(env):
    cfg, db = env
    old, mid, new = _backups(db, ["20261201_000000", "20261202_000000", "20261203_000000"])
    original = open(old, "rb").read()
    old_mtime = os.path.getmtime(old)
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    packed = dbi.compress_older_backups(db)
    assert packed == [old + ".gz", mid + ".gz"]
    assert _names(db) == [os.path.basename(old) + ".gz", os.path.basename(mid) + ".gz",
                          os.path.basename(new)]
    # the plain files and their sidecars went; the version note moved along
    assert not os.path.exists(old) and not os.path.exists(old + dbi._VERIFIED)
    assert os.path.exists(old + ".gz.meta.json") and not os.path.exists(old + ".meta.json")
    assert gzip.open(old + ".gz").read() == original
    assert os.path.getmtime(old + ".gz") == old_mtime
    assert dbi.unpacked_size(old + ".gz") == len(original)
    assert dbi.backup_is_healthy(old + ".gz")
    # a second run has nothing left to do
    assert dbi.compress_older_backups(db) == []


def test_the_rotation_counts_packed_backups_like_plain_ones(env):
    cfg, db = env
    old, mid, new = _backups(db, ["20261201_000000", "20261202_000000", "20261203_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    removed = dbi.rotate_backups(db, 2)
    assert removed == [old + ".gz"]
    assert _names(db) == [os.path.basename(mid) + ".gz", os.path.basename(new)]
    assert not any(n.startswith(os.path.basename(old)) for n in os.listdir(os.path.dirname(db)))


def test_a_packed_backup_is_unpacked_beside_the_database_to_be_read(env):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    with dbi.readable_copy(old + ".gz", db) as readable:
        assert readable != old + ".gz" and os.path.dirname(readable) == os.path.dirname(db)
        assert dbi.is_healthy(readable)
        with contextlib.closing(sqlite3.connect(readable)) as c:
            assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 2000
    assert not os.path.exists(readable)


def test_no_room_to_unpack_is_said_and_nothing_is_left(env, monkeypatch):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    monkeypatch.setattr(dbi, "room_for", lambda path, need, **_k: "Not enough free space.")
    with pytest.raises(OSError, match="Not enough free space"):
        with dbi.readable_copy(old + ".gz", db):
            pass
    assert [n for n in os.listdir(os.path.dirname(db)) if n.endswith(".restore-check")] == []


def test_a_pack_that_does_not_read_back_leaves_the_plain_backup(env, monkeypatch):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    original = open(old, "rb").read()
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    real_open = gzip.open

    def damaged(path, mode="rb", *a, **k):
        handle = real_open(path, mode, *a, **k)
        if "r" in mode:
            first = handle.read
            handle.read = lambda n=-1: first(n)[:-1] if n else b""
        return handle
    monkeypatch.setattr(gzip, "open", damaged)
    assert dbi.compress_older_backups(db) == []
    assert open(old, "rb").read() == original
    assert dbi.backup_is_healthy(old)
    assert [n for n in os.listdir(os.path.dirname(db)) if ".gz" in n] == []


def test_kept_and_unchecked_backups_stay_plain(env):
    cfg, db = env
    kept, bad, _new = _backups(db, ["20261201_000000", "20261202_000000", "20261203_000000"])
    dbi.pin_backup(kept, "Free up space")
    os.remove(bad + dbi._VERIFIED)
    with open(bad, "r+b") as f:
        f.seek(0)
        f.write(b"not a database at all" * 10)
    os.utime(bad, (1_000_100, 1_000_100))      # still the middle one by date
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    assert dbi.compress_older_backups(db) == []
    assert os.path.exists(kept) and os.path.exists(bad)


def test_a_swap_cut_short_by_a_restart_drops_the_spare_plain_copy(env):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_backup(old)
    # as if the restart came between the packed file and the plain one's removal
    dbi.safe_backup(db, old)
    os.utime(old, (1_000_000, 1_000_000))
    dbi.compress_older_backups(db)
    assert not os.path.exists(old) and os.path.exists(old + ".gz")


def test_a_packed_backup_without_its_record_is_not_taken_as_healthy(env):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    os.remove(old + ".gz" + dbi._VERIFIED)
    assert dbi.backup_is_healthy(old + ".gz") is False
    assert dbi.unpacked_size(old + ".gz") == os.path.getsize(old + ".gz") * 10


@pytest.fixture()
def client(env, monkeypatch):
    monkeypatch.setattr(profile_context, "is_admin_request", lambda: True)
    app = Flask(__name__)
    app.register_blueprint(database_admin.bp)
    return app.test_client()


def test_the_setting_is_read_and_set_and_starts_packing(env, client, monkeypatch):
    cfg, db = env
    started = []
    monkeypatch.setattr(dbi, "compress_older_backups_soon", lambda path: started.append(path))
    assert client.get("/api/database/backups/compress").get_json()["compress"] is False
    r = client.post("/api/database/backups/compress", json={"compress": True}).get_json()
    assert r["success"] and r["compress"] is True and started == [db]
    assert cfg.values[dbi.BACKUPS_COMPRESS_KEY] is True
    r = client.post("/api/database/backups/compress", json={"compress": False}).get_json()
    assert r["compress"] is False and started == [db]
    assert client.post("/api/database/backups/compress", json={"compress": "yes"}).status_code == 400


def test_the_list_shows_packed_backups_and_what_they_unpack_to(env, client):
    cfg, db = env
    old, new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    listed = client.get("/api/database/backups").get_json()["backups"]
    assert [b["filename"] for b in listed] == [os.path.basename(new), os.path.basename(old) + ".gz"]
    assert "compressed" not in listed[0]
    assert listed[1]["compressed"] is True and listed[1]["unpacked_mb"] > 0
    assert listed[1]["version"] == "3.7.5"
    # and it can be deleted by its name
    r = client.delete(f"/api/database/backups/{os.path.basename(old)}.gz")
    assert r.status_code == 200 and not os.path.exists(old + ".gz")
    assert not os.path.exists(old + ".gz.meta.json")


def test_a_restore_reads_a_packed_backup_through_its_unpacked_copy(env, client, monkeypatch):
    """the restore's own checks run on the unpacked copy: here the one that
    refuses a backup from a newer SoulSync, before anything is touched"""
    import core.security.step_up as step_up
    monkeypatch.setattr(step_up, "_request_refusal", lambda: None)
    monkeypatch.setattr(database_admin, "SOULSYNC_VERSION", "3.7.5", raising=False)
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    with sqlite3.connect(old) as c:
        c.execute("PRAGMA user_version = 99")
    os.remove(old + dbi._VERIFIED)
    os.remove(old + ".meta.json")
    os.utime(old, (1_000_000, 1_000_000))
    with open(old + dbi._VERIFIED, "w") as f:
        f.write('{"size": %d}' % os.path.getsize(old))
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    assert dbi.compress_older_backups(db) == [old + ".gz"]
    before = open(db, "rb").read()
    r = client.post(f"/api/database/backups/{os.path.basename(old)}.gz/restore")
    assert r.status_code == 409 and r.get_json().get("newer_schema"), r.get_json()
    assert open(db, "rb").read() == before
    assert [n for n in os.listdir(os.path.dirname(db)) if n.endswith(".restore-check")] == []


def test_an_unpack_that_differs_from_its_record_is_refused(env):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    dbi.compress_older_backups(db)
    import json
    record = json.load(open(old + ".gz" + dbi._VERIFIED))
    record["unpacked_sha256"] = "0" * 64
    json.dump(record, open(old + ".gz" + dbi._VERIFIED, "w"))
    with pytest.raises(OSError, match="does not unpack"):
        with dbi.readable_copy(old + ".gz", db):
            pass
    assert [n for n in os.listdir(os.path.dirname(db)) if n.endswith(".restore-check")] == []


def test_an_unpack_stops_past_the_size_it_was_given(env, tmp_path):
    cfg, db = env
    big = tmp_path / "big.gz"
    with gzip.open(big, "wb") as f:
        f.write(b"\0" * (3 * 1024 * 1024))
    with pytest.raises(OSError, match="more than expected"):
        dbi.decompress_backup(str(big), str(tmp_path / "out"), max_bytes=1024 * 1024)


def test_one_cut_short_before_its_record_is_packed_again(env):
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    original = open(old, "rb").read()
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    with open(old + ".gz", "wb") as f:
        f.write(b"half a file")
    os.utime(old + ".gz", (1_000_000, 1_000_000))
    assert dbi.compress_older_backups(db) == [old + ".gz"]
    assert gzip.open(old + ".gz").read() == original and not os.path.exists(old)


def test_a_packed_backup_never_looks_newer_than_it_is(env, monkeypatch):
    # cut off right after the swap it was the newest, and the real one got packed
    cfg, db = env
    old, _new = _backups(db, ["20261201_000000", "20261202_000000"])
    swap, dates = os.replace, []
    monkeypatch.setattr(dbi.os, "replace", lambda a, b: (
        dates.append(os.path.getmtime(a)) if a.endswith(dbi._PARTIAL) else None, swap(a, b)))
    dbi.compress_backup(old, gentle=False)
    assert dates == [1_000_000]


def test_a_restore_gets_its_turn_between_two_backups(env, monkeypatch):
    # they take tens of minutes each on a large library
    cfg, db = env
    _backups(db, ["20261201_000000", "20261202_000000", "20261203_000000"])
    cfg.values[dbi.BACKUPS_COMPRESS_KEY] = True
    free = []
    monkeypatch.setattr(dbi.time, "sleep", lambda seconds: free.append(
        dbi.backup_lock.locked()) if seconds == dbi._PACK_REST_SECONDS else None)
    dbi.compress_older_backups_soon(db).join(30)
    assert [n.endswith(".gz") for n in _names(db)] == [True, True, False]
    assert free and not any(free)


def test_a_backup_without_its_record_still_unpacks_when_it_packed_well(env):
    # moved to another folder by hand, a database of mostly free pages: more
    # than ten times its packed size
    cfg, db = env
    big = f"{db}.backup_20261201_000000"
    with open(big, "wb") as f:
        f.write(b"0" * 3_000_000)
    dbi.compress_backup(big, gentle=False)
    os.remove(big + ".gz" + dbi._VERIFIED)
    assert os.path.getsize(big + ".gz") * 10 < 3_000_000
    with dbi.readable_copy(big + ".gz", db) as copy:
        assert os.path.getsize(copy) == 3_000_000
