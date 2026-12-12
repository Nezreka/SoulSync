"""everything in one file: the download is a whole, checked zip with a
manifest; an upload is refused before anything is touched when any file is
wrong; a good one is staged and swapped in at the start, all or nothing,
with what was there kept."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import time
import zipfile

import pytest
from cryptography.fernet import Fernet

from core import backup_bundle as bb
from core import backup_bundle_boot as boot
from core import db_integrity as dbi

MUSIC_SCHEMA = 7


def _db(path, tables, version, rows=()):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    for t in tables:
        conn.execute(f"CREATE TABLE IF NOT EXISTS {t} (key TEXT PRIMARY KEY, value TEXT)")
    for t, k, v in rows:
        conn.execute(f"INSERT OR REPLACE INTO {t} (key, value) VALUES (?, ?)", (k, v))
    conn.execute(f"PRAGMA user_version = {int(version)}")
    conn.commit()
    conn.close()


def _set(path, table, key, value):
    conn = sqlite3.connect(path)
    conn.execute(f"INSERT OR REPLACE INTO {table} (key, value) VALUES (?, ?)", (key, value))
    conn.commit()
    conn.close()


def _get(path, table, key):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = conn.execute(f"SELECT value FROM {table} WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


class Env:
    pass


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from database.video_database import SCHEMA_VERSION
    data = tmp_path / "data"
    data.mkdir()
    e = Env()
    e.tmp = tmp_path
    e.data = str(data)
    e.music = str(data / "music_library.db")
    e.video = str(data / "video_library.db")
    e.player = str(data / "player.db")
    e.books = str(data / "audiobooks.db")
    e.avatars = str(tmp_path / "storage" / "avatars")
    e.covers = str(tmp_path / "storage" / "playlist_covers")
    # the music path goes in through the bundle's own lookup, never the env:
    # the app's workers read DATABASE_PATH on every call and would open (and
    # migrate, and lock) this test's database
    monkeypatch.setattr(boot, "music_db_path", lambda: e.music)
    for var, value in (("VIDEO_DATABASE_PATH", e.video),
                       ("PLAYER_DATABASE_PATH", e.player), ("AUDIOBOOK_DATABASE_PATH", e.books),
                       ("SOULSYNC_AVATAR_DIR", e.avatars), ("SOULSYNC_PLAYLIST_COVER_DIR", e.covers)):
        monkeypatch.setenv(var, value)
    os.makedirs(e.avatars)
    os.makedirs(e.covers)
    with open(os.path.join(e.avatars, "profile-1.webp"), "wb") as f:
        f.write(b"avatar-one")
    with open(os.path.join(e.covers, "user-3.webp"), "wb") as f:
        f.write(b"cover-three")
    e.key = Fernet.generate_key()
    with open(os.path.join(e.data, ".encryption_key"), "wb") as f:
        f.write(e.key)
    token = Fernet(e.key).encrypt(b"plex-token").decode()
    config = json.dumps({"plex": {"token": token, "url": "http://x"}})
    _db(e.music, ("metadata", "lib2_artists"), MUSIC_SCHEMA,
        [("metadata", "app_config", config), ("metadata", "marker", "original")])
    # a little bulk, so the zip has to come out in more than one piece
    conn = sqlite3.connect(e.music)
    conn.execute("CREATE TABLE blobs (b BLOB)")
    conn.executemany("INSERT INTO blobs VALUES (?)", [(os.urandom(64 * 1024),) for _ in range(48)])
    conn.commit()
    conn.close()
    _db(e.video, ("movies", "video_settings"), int(SCHEMA_VERSION), [("video_settings", "marker", "original")])
    _db(e.player, ("prefs",), 3, [("prefs", "marker", "original")])
    _db(e.books, ("books",), 2, [("books", "marker", "original")])
    bb._reset_for_tests()
    yield e
    bb._reset_for_tests()


def _wait(get, states, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = get()
        if st and st["state"] not in states:
            return st
        time.sleep(0.05)
    raise AssertionError(f"still {get()}")


def make_bundle(env, include_key=False, name="backup.zip"):
    job = bb.start_export(include_key, "9.9.9+test")
    st = _wait(bb.export_status, ("preparing",))
    assert st["state"] == "ready", st
    chunks = list(bb.stream_export(job["id"]))
    path = os.path.join(str(env.tmp), name)
    with open(path, "wb") as f:
        for c in chunks:
            f.write(c)
    return path, chunks


def rezip(src, dst, change=None, drop=(), add=None, manifest_edit=None):
    """a copy of a bundle with some files changed and the manifest kept
    honest about them (unless manifest_edit says otherwise)"""
    change, add = change or {}, add or {}
    with zipfile.ZipFile(src) as zin:
        manifest = json.loads(zin.read("manifest.json"))
        out = {n: zin.read(n) for n in zin.namelist() if n != "manifest.json" and n not in drop}
    out.update(change)
    out.update(add)
    for m in list(manifest["members"]):
        if m["path"] in drop:
            manifest["members"].remove(m)
        elif m["path"] in change:
            m["size"] = len(change[m["path"]])
            m["sha256"] = hashlib.sha256(change[m["path"]]).hexdigest()
    if manifest_edit:
        manifest_edit(manifest)
    with zipfile.ZipFile(dst, "w") as zout:
        for n, data in out.items():
            zout.writestr(n, data)
        zout.writestr("manifest.json", json.dumps(manifest))
    return dst


def upload(path):
    """send a file in pieces and check it. returns the upload's state"""
    size = os.path.getsize(path)
    up = bb.start_upload(size, os.path.basename(path))
    piece = 256 * 1024
    with open(path, "rb") as f:
        offset = 0
        while offset < size:
            data = f.read(piece)
            stream = io.BytesIO(data)
            bb.write_chunk(up["id"], offset, len(data), stream.read)
            offset += len(data)
    bb.start_check(up["id"], "9.9.9+test")
    return _wait(bb.upload_status, ("checking",))


# ── the download ──────────────────────────────────────────────────────────

def test_the_download_is_one_checked_zip_with_a_manifest(env):
    # a write still in the -wal, not checkpointed: the snapshot must have it
    keep = sqlite3.connect(env.music)
    keep.execute("PRAGMA wal_autocheckpoint=0")
    keep.execute("INSERT OR REPLACE INTO metadata (key, value) VALUES ('fresh', 'in the wal')")
    keep.commit()
    try:
        path, chunks = make_bundle(env)
    finally:
        keep.close()
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format"] == "soulsync-backup" and manifest["format_version"] == 1
        assert manifest["app_version"] == "9.9.9+test" and manifest["created"]
        paths = {m["path"]: m for m in manifest["members"]}
        assert set(paths) == {"databases/music.db", "databases/video.db", "databases/player.db",
                              "databases/audiobooks.db", "artwork/avatars/profile-1.webp",
                              "artwork/playlist_covers/user-3.webp"}
        for p, m in paths.items():
            data = zf.read(p)
            assert len(data) == m["size"] and hashlib.sha256(data).hexdigest() == m["sha256"], p
        assert paths["databases/music.db"]["schema_version"] == MUSIC_SCHEMA
        assert paths["databases/player.db"]["schema_version"] == 3
        assert "encryption_key" not in zf.namelist()
        assert manifest["key"]["included"] is False and manifest["key"]["encrypted_settings"] == 1
        assert "NOT in this file" in zf.read("README.txt").decode()
        music = os.path.join(str(env.tmp), "unz.db")
        with open(music, "wb") as f:
            f.write(zf.read("databases/music.db"))
    assert _get(music, "metadata", "fresh") == "in the wal"
    assert dbi.quick_check(music) == "ok"
    # streamed in pieces, never the whole thing at once
    assert len(chunks) > 5 and max(len(c) for c in chunks) < 3 * bb.READ_CHUNK
    # the snapshots are gone once it is sent
    assert not [n for n in os.listdir(env.data) if n.startswith(bb.EXPORT_PREFIX)]
    assert bb.export_status() is None


def test_the_key_goes_in_only_when_ticked(env):
    path, _ = make_bundle(env, include_key=True)
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert zf.read("encryption_key") == env.key
        assert manifest["key"]["included"] is True
        assert "IS in this file" in zf.read("README.txt").decode()


def test_no_room_no_download(env, monkeypatch):
    monkeypatch.setattr(dbi, "room_for", lambda *_a, **_k: "Not enough free space.")
    with pytest.raises(bb.BundleError) as e:
        bb.start_export(False, "x")
    assert e.value.status == 507
    assert not [n for n in os.listdir(env.data) if n.startswith(bb.EXPORT_PREFIX)]
    assert dbi.backup_lock.acquire(blocking=False)
    dbi.backup_lock.release()


def test_a_download_waits_for_a_running_backup(env):
    assert dbi.backup_lock.acquire(blocking=False)
    try:
        with pytest.raises(bb.BundleError) as e:
            bb.start_export(False, "x")
        assert e.value.status == 409
    finally:
        dbi.backup_lock.release()


def test_a_damaged_database_makes_no_download(env):
    size = os.path.getsize(env.video)
    with open(env.video, "r+b") as f:
        f.seek(size // 2)
        f.write(b"\x00garbage" * 400)
    with open(env.video, "r+b") as f:
        f.write(b"this is not sqlite")
    bb.start_export(False, "x")
    st = _wait(bb.export_status, ("preparing",))
    assert st["state"] == "failed" and "video database failed its integrity check" in st["error"]
    assert not [n for n in os.listdir(env.data) if n.startswith(bb.EXPORT_PREFIX)]
    assert dbi.backup_lock.acquire(blocking=False), "the lock is let go after a failure"
    dbi.backup_lock.release()


def test_a_download_cut_off_can_be_fetched_again(env):
    job = bb.start_export(False, "x")
    _wait(bb.export_status, ("preparing",))
    gen = bb.stream_export(job["id"])
    next(gen)
    next(gen)
    gen.close()
    assert bb.export_status()["state"] == "ready"
    # and one never started at all
    bb.stream_export(job["id"])
    assert bb.export_status()["state"] == "ready"
    data = b"".join(bb.stream_export(job["id"]))
    assert zipfile.ZipFile(io.BytesIO(data)).testzip() is None


# ── the upload, refused ───────────────────────────────────────────────────

def _no_upload_left(env):
    assert not [n for n in os.listdir(env.data) if n.startswith(bb.UPLOAD_PREFIX)]
    assert not os.path.exists(boot.staged_dir())


def test_a_file_that_does_not_match_its_checksum_is_refused(env):
    path, _ = make_bundle(env)
    with zipfile.ZipFile(path) as zf:
        music = bytearray(zf.read("databases/music.db"))
    music[-100] ^= 0xFF
    bad = os.path.join(str(env.tmp), "bad.zip")
    # the manifest still has the old checksum
    rezip(path, bad, manifest_edit=None, add={"databases/music.db": bytes(music)})
    st = upload(bad)
    assert st["state"] == "refused" and "doesn't match its checksum" in st["error"]
    _no_upload_left(env)
    assert _get(env.music, "metadata", "marker") == "original"


def test_a_backup_from_a_newer_soulsync_is_refused(env):
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    conn = sqlite3.connect(env.music)
    conn.execute(f"PRAGMA user_version = {MUSIC_SCHEMA - 2}")
    conn.commit()
    conn.close()
    st = upload(path)
    assert st["state"] == "refused" and "newer SoulSync" in st["error"]
    _no_upload_left(env)


def test_a_newer_video_database_is_refused_against_the_video_schema(env):
    from database.video_database import SCHEMA_VERSION
    conn = sqlite3.connect(env.video)
    conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION) + 3}")
    conn.commit()
    conn.close()
    path, _ = make_bundle(env)
    st = upload(path)
    assert st["state"] == "refused" and "video database in it is from a newer SoulSync" in st["error"]


def test_a_damaged_database_in_the_backup_is_refused(env):
    path, _ = make_bundle(env)
    with zipfile.ZipFile(path) as zf:
        player = bytearray(zf.read("databases/player.db"))
    player[:18] = b"this is not sqlite"
    player[len(player) // 2:len(player) // 2 + 400] = b"\x00" * 400
    bad = rezip(path, os.path.join(str(env.tmp), "bad.zip"), change={"databases/player.db": bytes(player)})
    st = upload(bad)
    assert st["state"] == "refused" and "player database in the backup failed its integrity check" in st["error"]
    _no_upload_left(env)


@pytest.mark.parametrize("how", ["extra", "traversal", "missing", "no_manifest"])
def test_a_zip_that_is_not_what_its_manifest_says_is_refused(env, how):
    path, _ = make_bundle(env)
    bad = os.path.join(str(env.tmp), "bad.zip")
    if how == "extra":
        rezip(path, bad, add={"databases/evil.py": b"x"})
    elif how == "traversal":
        # an honest checksum: only the name gives it away
        def edit(m):
            m["members"].append({"path": "../../evil", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest()})
        rezip(path, bad, add={"../../evil": b"x"}, manifest_edit=edit)
    elif how == "missing":
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(bad, "w") as zout:
            for n in zin.namelist():
                if n != "databases/video.db":
                    zout.writestr(n, zin.read(n))
    else:
        with zipfile.ZipFile(path) as zin, zipfile.ZipFile(bad, "w") as zout:
            for n in zin.namelist():
                if n != "manifest.json":
                    zout.writestr(n, zin.read(n))
    st = upload(bad)
    assert st["state"] == "refused", st
    said = {"extra": "doesn't list", "traversal": "names a file it shouldn't",
            "missing": "is missing from the backup", "no_manifest": "has no manifest"}[how]
    assert said in st["error"]
    for where in (env.data, str(env.tmp)):
        assert not os.path.exists(os.path.join(where, "evil"))
    _no_upload_left(env)


def test_no_room_for_the_upload_is_refused_before_a_byte(env, monkeypatch):
    monkeypatch.setattr(dbi, "room_for", lambda *_a, **_k: "Not enough free space.")
    with pytest.raises(bb.BundleError) as e:
        bb.start_upload(10 ** 9, "big.zip")
    assert e.value.status == 507 and "Nothing was uploaded" in str(e.value)
    _no_upload_left(env)


def test_no_room_to_unpack_is_refused(env, monkeypatch):
    path, _ = make_bundle(env)
    size = os.path.getsize(path)
    real = dbi.room_for
    # room for the zip, not for what is in it
    monkeypatch.setattr(dbi, "room_for", lambda p, need, **k: None if need == size else "Not enough free space.")
    st = upload(path)
    monkeypatch.setattr(dbi, "room_for", real)
    assert st["state"] == "refused" and "Not enough free space" in st["error"]
    _no_upload_left(env)


def test_pieces_out_of_order_or_cut_off_are_refused(env):
    up = bb.start_upload(100, "x.zip")
    with pytest.raises(bb.BundleError) as e:
        bb.write_chunk(up["id"], 50, 10, io.BytesIO(b"x" * 10).read)
    assert e.value.status == 409 and e.value.extra["received"] == 0
    with pytest.raises(bb.BundleError):
        bb.write_chunk(up["id"], 0, 101, io.BytesIO(b"x" * 101).read)
    # says 40, sends 30: what came is dropped
    with pytest.raises(bb.BundleError) as e:
        bb.write_chunk(up["id"], 0, 40, io.BytesIO(b"x" * 30).read)
    assert e.value.extra["received"] == 0
    assert os.path.getsize(bb._upload["part"]) == 0
    out = bb.write_chunk(up["id"], 0, 40, io.BytesIO(b"y" * 40).read)
    assert out["received"] == 40 and out["state"] == "uploading"
    with pytest.raises(bb.BundleError):
        bb.start_check(up["id"], "x")


def test_something_that_is_not_a_backup_is_refused(env):
    junk = os.path.join(str(env.tmp), "junk.bin")
    with open(junk, "wb") as f:
        f.write(b"hello" * 1000)
    st = upload(junk)
    assert st["state"] == "refused" and "isn't a SoulSync backup" in st["error"]


# ── the key ───────────────────────────────────────────────────────────────

def _new_key(env):
    other = Fernet.generate_key()
    with open(os.path.join(env.data, ".encryption_key"), "wb") as f:
        f.write(other)
    return other


def test_the_same_servers_key_opens_the_logins(env):
    path, _ = make_bundle(env)
    st = upload(path)
    assert st["state"] == "ready" and st["plan"]["key"]["status"] == "matches"


def test_without_its_key_on_another_server_the_restore_says_so(env):
    path, _ = make_bundle(env)
    _new_key(env)
    st = upload(path)
    assert st["state"] == "ready"
    assert st["plan"]["key"]["status"] == "missing" and st["plan"]["key"]["warn"] is True
    bb.apply(st["id"])
    plan = boot.read_plan()
    assert not [i for i in plan["items"] if i["kind"] == "key"], "no key in the backup, the server keeps its own"


def test_a_key_in_the_backup_comes_back_with_it(env):
    path, _ = make_bundle(env, include_key=True)
    other = _new_key(env)
    st = upload(path)
    assert st["plan"]["key"]["status"] == "included"
    bb.apply(st["id"])
    assert boot.apply_staged_bundle()["ok"] is True
    with open(os.path.join(env.data, ".encryption_key"), "rb") as f:
        assert f.read() == env.key
    kept = [n for n in os.listdir(env.data) if n.startswith(".encryption_key.pre-restore_")]
    assert len(kept) == 1
    with open(os.path.join(env.data, kept[0]), "rb") as f:
        assert f.read() == other


def test_a_key_that_does_not_open_its_own_logins_is_refused(env):
    path, _ = make_bundle(env, include_key=True)
    bad = rezip(path, os.path.join(str(env.tmp), "bad.zip"), change={"encryption_key": Fernet.generate_key()})
    st = upload(bad)
    assert st["state"] == "refused" and "doesn't open the logins" in st["error"]


# ── staged, and swapped in at the start ───────────────────────────────────

def test_a_full_restore_round_trip(env):
    path, _ = make_bundle(env)
    for p, t in ((env.music, "metadata"), (env.video, "video_settings"), (env.player, "prefs"),
                 (env.books, "books")):
        _set(p, t, "marker", "changed")
    with open(os.path.join(env.avatars, "profile-1.webp"), "wb") as f:
        f.write(b"new avatar")
    st = upload(path)
    assert st["state"] == "ready", st
    plan = st["plan"]
    assert [d["name"] for d in plan["databases"]] == ["music", "video", "player", "audiobooks"]
    music = plan["databases"][0]
    assert music["incoming"]["schema_version"] == MUSIC_SCHEMA and music["current"]["schema_version"] == MUSIC_SCHEMA
    assert music["current"]["size"] > 0 and music["current"]["modified"]
    assert {a["name"]: a["incoming"] for a in plan["artwork"]} == {"avatars": 1, "playlist_covers": 1}
    assert plan["app_version"] == "9.9.9+test" and plan["created"]

    out = bb.apply(st["id"])
    assert out == {"staged": True, "restart_needed": True, "cancelled_video_restore": False}
    assert bb.staged_status()["summary"]["databases"] == ["Music", "Video", "Player", "Audiobooks"]
    assert not [n for n in os.listdir(env.data) if n.startswith(bb.UPLOAD_PREFIX)], "the upload is cleaned up"
    # nothing changes until the start
    assert _get(env.music, "metadata", "marker") == "changed"

    result = boot.apply_staged_bundle()
    assert result["ok"] is True
    for p, t in ((env.music, "metadata"), (env.video, "video_settings"), (env.player, "prefs"),
                 (env.books, "books")):
        assert _get(p, t, "marker") == "original", p
        kept = [n for n in os.listdir(env.data)
                if n.startswith(os.path.basename(p) + ".pre-restore_") and not n.endswith(("-wal", "-shm"))]
        assert len(kept) == 1, p
        assert _get(os.path.join(env.data, kept[0]), t, "marker") == "changed", "what was there is kept"
    with open(os.path.join(env.avatars, "profile-1.webp"), "rb") as f:
        assert f.read() == b"avatar-one"
    assert any(n.startswith("avatars.pre-restore_") for n in os.listdir(os.path.dirname(env.avatars)))
    assert not os.path.exists(boot.staged_dir()) and bb.staged_status() is None
    assert bb.last_restore()["ok"] is True
    assert boot.apply_staged_bundle() is None, "and only once"


def test_the_old_databases_log_leaves_with_it(env):
    """a crash can leave a -wal beside the database. swapped in under it, the
    restored file would have the old log replayed on top of it"""
    import shutil
    path, _ = make_bundle(env)
    conn = sqlite3.connect(env.music)
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("UPDATE metadata SET value = 'changed' WHERE key = 'marker'")
    conn.commit()
    stash = os.path.join(str(env.tmp), "stash")
    os.makedirs(stash)
    for side in ("-wal", "-shm"):
        shutil.copyfile(env.music + side, os.path.join(stash, side))
    st = upload(path)
    bb.apply(st["id"])
    conn.close()
    # what a crash leaves: the log, never checkpointed
    for side in ("-wal", "-shm"):
        shutil.copyfile(os.path.join(stash, side), env.music + side)
    assert boot.apply_staged_bundle()["ok"] is True
    assert _get(env.music, "metadata", "marker") == "original"
    assert dbi.quick_check(env.music) == "ok"
    assert [n for n in os.listdir(env.data) if n.startswith("music_library.db.pre-restore_") and n.endswith("-wal")]


def test_a_staged_full_restore_replaces_a_staged_video_restore(env):
    import core.video.backup_restore as vbr
    path, _ = make_bundle(env)
    with open(vbr._pending_path(), "wb") as f:
        f.write(b"x")
    st = upload(path)
    assert st["plan"]["video_restore_pending"] is True
    assert bb.apply(st["id"])["cancelled_video_restore"] is True
    assert not vbr.pending_restore()


def test_a_swap_that_fails_halfway_puts_everything_back(env, monkeypatch):
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    _set(env.video, "video_settings", "marker", "changed")
    st = upload(path)
    bb.apply(st["id"])
    real = boot._move
    calls = {"n": 0}

    def flaky(src, dst):
        # the video database's staged file can't be moved in
        if src.endswith(os.path.join("databases", "video.db")):
            raise OSError("disk said no")
        calls["n"] += 1
        return real(src, dst)

    monkeypatch.setattr(boot, "_move", flaky)
    result = boot.apply_staged_bundle()
    assert result["ok"] is False and "put back" in result["error"]
    assert calls["n"] > 0, "the music database had gone in before it failed"
    assert _get(env.music, "metadata", "marker") == "changed"
    assert _get(env.video, "video_settings", "marker") == "changed"
    assert not [n for n in os.listdir(env.data) if ".pre-restore_" in n], "nothing left aside"
    assert not os.path.exists(boot.staged_dir()), "not tried again at every start"
    assert [n for n in os.listdir(env.data) if n.startswith(boot.STAGED + ".failed_")]


def test_a_staging_that_never_finished_is_not_applied(env):
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    st = upload(path)
    bb.apply(st["id"])
    os.remove(os.path.join(boot.staged_dir(), boot.PLAN))
    result = boot.apply_staged_bundle()
    assert result["ok"] is False and "incomplete" in result["error"]
    assert _get(env.music, "metadata", "marker") == "changed"


def test_a_staged_database_that_changed_since_its_check_is_not_applied(env):
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    st = upload(path)
    bb.apply(st["id"])
    with open(os.path.join(boot.staged_dir(), "databases", "player.db"), "ab") as f:
        f.write(b"tail")
    result = boot.apply_staged_bundle()
    assert result["ok"] is False and "player" in result["error"]
    assert _get(env.music, "metadata", "marker") == "changed"
    assert not [n for n in os.listdir(env.data) if ".pre-restore_" in n]


def test_a_plan_pointing_outside_the_staged_folder_is_not_applied(env):
    path, _ = make_bundle(env)
    st = upload(path)
    bb.apply(st["id"])
    plan = boot.read_plan()
    # the live video database, from outside the staged folder
    plan["items"][0]["staged"] = "../video_library.db"
    with open(os.path.join(boot.staged_dir(), boot.PLAN), "w") as f:
        json.dump(plan, f)
    result = boot.apply_staged_bundle()
    assert result["ok"] is False and "outside" in result["error"]
    assert os.path.exists(env.video) and not [n for n in os.listdir(env.data) if ".pre-restore_" in n]


def test_old_pre_restore_copies_are_pruned_to_three(env):
    for ts in ("20200101_000000", "20200102_000000", "20200103_000000", "20200104_000000"):
        with open(f"{env.music}.pre-restore_{ts}", "wb") as f:
            f.write(b"old")
    path, _ = make_bundle(env)
    st = upload(path)
    bb.apply(st["id"])
    boot.apply_staged_bundle()
    kept = sorted(n for n in os.listdir(env.data) if n.startswith("music_library.db.pre-restore_")
                  and not n.endswith(("-wal", "-shm")))
    assert len(kept) == 3 and "music_library.db.pre-restore_20200101_000000" not in kept


def test_cancel_a_staged_restore(env):
    path, _ = make_bundle(env)
    st = upload(path)
    bb.apply(st["id"])
    assert bb.cancel_staged() is True
    assert boot.apply_staged_bundle() is None


# ── one database file on its own ──────────────────────────────────────────

def test_a_single_music_database_goes_in_as_a_backup(env):
    single = os.path.join(str(env.tmp), "music_library.db.backup_20260101_000000")
    dbi.safe_backup(env.music, single)
    st = upload(single)
    assert st["state"] == "ready" and st["plan"]["kind"] == "single" and st["plan"]["name"] == "music"
    assert st["plan"]["hot"] is True and st["plan"]["key"]["status"] == "matches"
    out = bb.apply(st["id"])
    assert out["single"] == "music"
    assert out["backup"] in [os.path.basename(p) for p in dbi.list_backups(env.music)]


def test_a_single_database_of_another_kind_is_refused(env):
    single = os.path.join(str(env.tmp), "other.db")
    _db(single, ("something",), 1)
    st = upload(single)
    assert st["state"] == "refused" and "isn't a music or video database" in st["error"]


# ── wired in before anything opens the database ───────────────────────────

def test_the_start_applies_a_staged_restore_before_the_settings_open_the_database(tmp_path):
    import subprocess
    import sys
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    with open(os.path.join(root, "web_server.py"), encoding="utf-8") as f:
        src = f.read()
    call = src.find("\n_apply_staged_bundle()")
    settings = src.find("\nfrom core.settings import config_manager")
    assert call != -1 and settings != -1 and call < settings
    # everything imported above the call, in a fresh python: none of it may
    # open the settings (and so the music database) first
    imports = [ln for ln in src[:call].splitlines() if ln.startswith(("from ", "import "))]
    probe = "\n".join(imports + ["import sys", "print('core.settings' in sys.modules)"])
    env = dict(os.environ, DATABASE_PATH=str(tmp_path / "m.db"), VIDEO_DATABASE_PATH=str(tmp_path / "v.db"),
               SOULSYNC_CONFIG_PATH=str(tmp_path / "c.json"))
    out = subprocess.run([sys.executable, "-c", probe], cwd=root, env=env, capture_output=True,
                         text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().splitlines()[-1] == "False"


# ── #2589: cancelling a download while it is being prepared ──────────────────

def test_a_download_being_prepared_can_be_cancelled(env, monkeypatch):
    """the reporter's export sat preparing on an 8 GB database and there was
    no way out but a restart. cancel stops it at its next step, removes its
    own copies, frees the backup lock; the databases are left as they were"""
    import threading

    from core import db_integrity as dbi

    started, go_on = threading.Event(), threading.Event()
    real = dbi.safe_backup

    def slow_backup(path, snap, progress=None, **kw):
        def held(stage, done, total):
            if stage == "copy" and done:
                started.set()
                go_on.wait(5)
            progress(stage, done, total)
        return real(path, snap, progress=held, **kw)

    monkeypatch.setattr(dbi, "_BACKUP_STEP_PAGES", 1)
    monkeypatch.setattr(dbi, "safe_backup", slow_backup)
    before = _get(env.music, "metadata", "marker") if os.path.exists(env.music) else None
    job = bb.start_export(False, "9.9.9+test")
    assert started.wait(10)
    folder = os.path.join(env.data, bb.EXPORT_PREFIX + job["id"])
    assert os.path.isdir(folder)

    assert bb.discard_export() is True
    assert bb.export_status()["state"] == "cancelling"
    with pytest.raises(bb.BundleError):
        bb.start_export(False, "9.9.9+test")            # not a second one on top
    go_on.set()
    end = time.time() + 20
    while bb.export_status() is not None and time.time() < end:
        time.sleep(0.05)
    assert bb.export_status() is None
    assert not os.path.exists(folder)
    assert dbi.backup_lock.acquire(blocking=False)       # free for the next backup
    dbi.backup_lock.release()
    if before is not None:
        assert _get(env.music, "metadata", "marker") == before
    # and a new download works after it
    monkeypatch.setattr(dbi, "safe_backup", real)
    bb.start_export(False, "9.9.9+test")
    assert _wait(bb.export_status, ("preparing",))["state"] == "ready"
    bb.discard_export()
