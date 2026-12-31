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
    e.games = str(data / "games_library.db")
    e.saves = str(data / "games_saves")
    e.avatars = str(tmp_path / "storage" / "avatars")
    e.covers = str(tmp_path / "storage" / "playlist_covers")
    # the music path goes in through the bundle's own lookup, never the env:
    # the app's workers read DATABASE_PATH on every call and would open (and
    # migrate, and lock) this test's database
    monkeypatch.setattr(boot, "music_db_path", lambda: e.music)
    for var, value in (("VIDEO_DATABASE_PATH", e.video),
                       ("PLAYER_DATABASE_PATH", e.player), ("AUDIOBOOK_DATABASE_PATH", e.books),
                       ("GAMES_DATABASE_PATH", e.games),
                       ("SOULSYNC_AVATAR_DIR", e.avatars), ("SOULSYNC_PLAYLIST_COVER_DIR", e.covers)):
        monkeypatch.setenv(var, value)
    monkeypatch.setattr("core.data_dir.games_saves_dir", lambda: e.saves)
    monkeypatch.setattr(bb, "games_saves_dir", lambda: e.saves)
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


def with_games(env, saves=None, folder="", known=0):
    """the games side in use, with these in-game saves: {name: bytes}"""
    from database.games_database import SCHEMA_VERSION
    _db(env.games, ("game_settings",), int(SCHEMA_VERSION),
        [("game_settings", "marker", "original"), ("game_settings", "saves_folder", folder)])
    conn = sqlite3.connect(env.games)
    conn.execute("CREATE TABLE game_saves (id INTEGER PRIMARY KEY)")
    conn.executemany("INSERT INTO game_saves VALUES (?)", [(n,) for n in range(known)])
    conn.commit()
    conn.close()
    put(folder or env.saves, saves or {})


def put(folder, files):
    for name, data in files.items():
        path = os.path.join(folder, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)


def files_in(folder):
    out = {}
    for d, _dirs, names in os.walk(folder):
        for n in names:
            with open(os.path.join(d, n), "rb") as f:
                out[os.path.relpath(os.path.join(d, n), folder).replace(os.sep, "/")] = f.read()
    return out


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


# ── the games side ────────────────────────────────────────────────────────

ZELDA = "sram/profile_1/game_5.srm"
CARD = "sram/profile_1/Jak and Daxter.ps2"
VMU = "bios_staging/dc/dc/vmu_save_A1.bin"


def test_the_games_database_and_the_saves_come_back(env):
    with_games(env, {ZELDA: b"three hearts", CARD: b"card", VMU: b"crazy taxi",
                     "states/profile_1/game_5/manual_slot0_1.state": b"big"})
    old = time.time() - 90_000
    os.utime(os.path.join(env.saves, *ZELDA.split("/")), (old, old))
    path, _ = make_bundle(env)
    with zipfile.ZipFile(path) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert manifest["format_version"] == 2, "an older SoulSync is told to update first"
        assert {"databases/games.db", "saves/games_saves.zip"} <= {m["path"] for m in manifest["members"]}
        with zipfile.ZipFile(io.BytesIO(zf.read("saves/games_saves.zip"))) as saves:
            assert set(saves.namelist()) == {ZELDA, CARD, VMU}, "save states stay out: they're large"
    # played on since, and a game that wasn't there then
    _set(env.games, "game_settings", "marker", "changed")
    put(env.saves, {ZELDA: b"game over", VMU: b"wiped", "sram/profile_1/game_9.srm": b"another game's",
                    "states/profile_1/game_5/manual_slot0_2.state": b"newer"})
    st = upload(path)
    assert st["state"] == "ready", st
    saves = st["plan"]["saves"]
    assert (saves["label"], saves["incoming"], saves["current"], saves["note"]) == ("In-game saves", 3, 4, None)
    assert [d["name"] for d in st["plan"]["databases"]][-1] == "games"
    bb.apply(st["id"])
    assert bb.staged_status()["summary"]["saves"] is True
    assert files_in(env.saves)[ZELDA] == b"game over", "nothing changes until the start"

    result = boot.apply_staged_bundle()
    assert result["ok"] is True and result["restored"][-1] == "game_saves"
    assert _get(env.games, "game_settings", "marker") == "original"
    now = files_in(env.saves)
    aside = [n for n in os.listdir(env.saves) if n.startswith("saves.pre-restore_")]
    assert len(aside) == 1 and aside[0] in result["kept"]
    assert {n: d for n, d in now.items() if not n.startswith("saves.")} == {
        ZELDA: b"three hearts", CARD: b"card", VMU: b"crazy taxi",
        "states/profile_1/game_5/manual_slot0_1.state": b"big",
        "states/profile_1/game_5/manual_slot0_2.state": b"newer"}
    # the save of a game the restored database doesn't know: kept, but no other game starts with it
    assert now[f"{aside[0]}/sram/profile_1/game_9.srm"] == b"another game's"
    assert now[f"{aside[0]}/{ZELDA}"] == b"game over" and now[f"{aside[0]}/{VMU}"] == b"wiped"
    assert abs(os.path.getmtime(os.path.join(env.saves, *ZELDA.split("/"))) - old) < 3
    assert not [n for n in os.listdir(env.saves) if n.startswith("saves.restore_")]


def test_saves_go_where_the_restored_games_look_for_them(env, monkeypatch):
    nas = os.path.join(str(env.tmp), "nas")
    with_games(env, {ZELDA: b"three hearts"}, folder=nas)
    path, _ = make_bundle(env)
    # the same server: the folder picked in the games settings
    put(nas, {ZELDA: b"game over"})
    st = upload(path)
    assert st["plan"]["saves"]["target"] == nas and st["plan"]["saves"]["note"] is None
    bb.apply(st["id"])
    assert boot.apply_staged_bundle()["ok"] is True
    assert files_in(nas)[ZELDA] == b"three hearts"
    # a new one, without that folder: its own, and the games look there
    import shutil
    shutil.rmtree(nas)
    monkeypatch.setattr(boot, "stamp", lambda: "20300101_000000")  # two starts are never in one second
    st = upload(path)
    assert st["plan"]["saves"]["target"] == env.saves and nas in st["plan"]["saves"]["note"]
    bb.apply(st["id"])
    assert boot.apply_staged_bundle()["ok"] is True
    assert files_in(env.saves) == {ZELDA: b"three hearts"}
    assert _get(env.games, "game_settings", "saves_folder") is None
    assert _get(env.games, "game_settings", "marker") == "original"


def test_a_saves_folder_gone_by_the_start_changes_nothing(env):
    nas = os.path.join(str(env.tmp), "nas")
    with_games(env, {ZELDA: b"three hearts"}, folder=nas)
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    st = upload(path)
    bb.apply(st["id"])
    os.rename(nas, nas + "-away")
    result = boot.apply_staged_bundle()
    assert result["ok"] is False and nas in result["error"]
    assert _get(env.music, "metadata", "marker") == "changed" and not os.path.exists(nas)


def test_a_backup_from_before_anything_was_saved_sets_these_saves_aside(env):
    """game 5 there is another game than game 5 here"""
    with_games(env)
    path, _ = make_bundle(env)
    put(env.saves, {ZELDA: b"three hearts"})
    st = upload(path)
    assert (st["plan"]["saves"]["incoming"], st["plan"]["saves"]["current"]) == (0, 1)
    bb.apply(st["id"])
    assert boot.apply_staged_bundle()["ok"] is True
    [kept] = files_in(env.saves).items()
    assert kept[0].startswith("saves.pre-restore_") and kept[0].endswith(ZELDA) and kept[1] == b"three hearts"


@pytest.mark.parametrize("how", ["folder away", "files away", "one locked"])
def test_saves_that_could_not_be_read_are_said_and_left_alone(env, how, monkeypatch):
    nas = os.path.join(str(env.tmp), "nas")
    with_games(env, {ZELDA: b"three hearts", CARD: b"card"}, folder=nas if how == "folder away" else "", known=2)
    if how == "folder away":
        os.rename(nas, nas + "-away")
    elif how == "files away":
        os.rename(os.path.join(env.saves, "sram"), os.path.join(env.saves, "elsewhere"))
    else:
        import builtins
        real = builtins.open

        def held(path, *a, **k):
            if str(path).endswith(".ps2"):
                raise PermissionError("a game is running")
            return real(path, *a, **k)
        monkeypatch.setattr(builtins, "open", held)
    bb.start_export(False, "x")
    st = _wait(bb.export_status, ("preparing",))
    monkeypatch.undo() if how == "one locked" else None
    assert st["state"] == "ready"
    if how == "one locked":
        assert "Without 1 in-game save that couldn't be read" in st["note"] and CARD in st["note"]
        return
    assert "The in-game saves aren't in it" in st["note"]
    data = b"".join(bb.stream_export(st["id"]))
    path = os.path.join(str(env.tmp), "b.zip")
    with open(path, "wb") as f:
        f.write(data)
    with zipfile.ZipFile(path) as zf:
        assert "saves/games_saves.zip" not in zf.namelist()
        assert "The in-game saves aren't in it" in zf.read("README.txt").decode()
    put(env.saves, {ZELDA: b"played on"})
    st = upload(path)
    assert st["state"] == "ready" and st["plan"]["saves"] is None
    bb.apply(st["id"])
    assert boot.apply_staged_bundle()["ok"] is True
    assert files_in(env.saves)[ZELDA] == b"played on"


@pytest.mark.parametrize("stuck", [False, True])
@pytest.mark.parametrize("where", ["same drive", "other drive"])
def test_saves_that_do_not_go_in_put_everything_back(env, monkeypatch, where, stuck):
    with_games(env, {ZELDA: b"three hearts", VMU: b"crazy taxi"})
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    put(env.saves, {ZELDA: b"game over", VMU: b"wiped"})
    before = files_in(env.saves)
    st = upload(path)
    bb.apply(st["id"])
    if where == "other drive":
        real_replace = os.replace

        def across(src, dst):
            if str(src).endswith(bb.SAVES_STAGED):
                raise OSError("not on the same drive")
            return real_replace(src, dst)
        monkeypatch.setattr(boot.os, "replace", across)
    real = boot._move

    def flaky(src, dst):
        if dst == os.path.join(env.saves, *VMU.split("/")) and (stuck or "saves.restore_" in src):
            raise OSError("disk said no")
        return real(src, dst)
    monkeypatch.setattr(boot, "_move", flaky)
    result = boot.apply_staged_bundle()
    monkeypatch.undo()
    assert result["ok"] is False and "put back" in result["error"]
    assert _get(env.music, "metadata", "marker") == "changed"
    now = files_in(env.saves)
    if stuck:  # the old one couldn't go back either: it's never deleted
        assert now[ZELDA] == b"game over" and b"wiped" in now.values()
    else:
        assert now == before and not [n for n in os.listdir(env.saves) if n.startswith("saves.")]
    assert not [n for n in os.listdir(env.saves) if n.startswith("saves.restore_")]


def test_a_swap_of_the_saves_onto_another_drive(env, monkeypatch):
    with_games(env, {ZELDA: b"three hearts"})
    path, _ = make_bundle(env)
    put(env.saves, {ZELDA: b"game over"})
    st = upload(path)
    bb.apply(st["id"])
    real = os.replace

    def across(src, dst):
        if str(src).endswith(bb.SAVES_STAGED):
            raise OSError("not on the same drive")
        return real(src, dst)
    monkeypatch.setattr(boot.os, "replace", across)
    assert boot.apply_staged_bundle()["ok"] is True
    assert files_in(env.saves)[ZELDA] == b"three hearts"
    assert not os.path.exists(boot.staged_dir())


def test_saves_without_room_on_their_drive_change_nothing(env, monkeypatch):
    """they're copied over before the first database is moved"""
    with_games(env, {ZELDA: b"three hearts"})
    path, _ = make_bundle(env)
    _set(env.music, "metadata", "marker", "changed")
    put(env.saves, {ZELDA: b"game over"})
    st = upload(path)
    bb.apply(st["id"])
    moves = []
    with monkeypatch.context() as m:
        real = os.replace
        m.setattr(boot.os, "replace", lambda s, d: real(s, d) if boot.STAGED not in str(s) or boot.PLAN in str(s)
                  else (_ for _ in ()).throw(OSError("not on the same drive")))
        m.setattr(boot.shutil, "copytree", lambda *_a, **_k: (_ for _ in ()).throw(OSError("no space left")))
        m.setattr(boot, "_move", lambda s, d: moves.append((s, d)))
        result = boot.apply_staged_bundle()
    assert result["ok"] is False and "no space left" in result["error"] and moves == []
    assert _get(env.music, "metadata", "marker") == "changed" and files_in(env.saves) == {ZELDA: b"game over"}


@pytest.mark.parametrize("held", [1, 5])
def test_locked_database_is_never_copied_before_a_failed_rename(tmp_path, monkeypatch, held):
    src = tmp_path / "video.db"
    dst = tmp_path / "video.db.pre-restore"
    src.write_bytes(b"intact")
    real = os.replace
    attempts = []

    def busy(source, target):
        attempts.append(1)
        if len(attempts) <= held:
            raise PermissionError("database in use")
        real(source, target)

    monkeypatch.setattr(boot.time, "sleep", lambda _: None)
    monkeypatch.setattr(boot.os, "replace", busy)
    monkeypatch.setattr(boot.shutil, "move", lambda *_: pytest.fail("copied an open database"))
    if held == 1:
        boot._move(str(src), str(dst))
        assert not src.exists() and dst.read_bytes() == b"intact"
    else:
        with pytest.raises(PermissionError):
            boot._move(str(src), str(dst))
        assert src.read_bytes() == b"intact" and not dst.exists()


def test_a_folder_in_use_is_never_taken_apart(tmp_path, monkeypatch):
    """windows won't rename a folder with an open file in it. moved the slow
    way it was copied, then deleted up to that file"""
    src = tmp_path / "sram"
    put(str(src), {"a.srm": b"one", "b.srm": b"two"})

    tries = []

    def busy(*a):
        tries.append(a)
        raise PermissionError("a file in it is open")
    monkeypatch.setattr(boot.time, "sleep", lambda _s: None)
    monkeypatch.setattr(boot.os, "replace", busy)
    monkeypatch.setattr(boot.shutil, "move", lambda *_a: pytest.fail("taken apart"))
    with pytest.raises(PermissionError):
        boot._move(str(src), str(tmp_path / "kept"))
    assert files_in(str(src)) == {"a.srm": b"one", "b.srm": b"two"} and len(tries) == 5
    # another drive is the one reason to copy
    monkeypatch.undo()
    monkeypatch.setattr(boot, "_same_drive", lambda *_a: False)
    monkeypatch.setattr(boot.os, "replace", busy)
    boot._move(str(src), str(tmp_path / "kept"))
    assert files_in(str(tmp_path / "kept")) == {"a.srm": b"one", "b.srm": b"two"} and not src.exists()


def _saves_zip(names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n in names:
            z.writestr(n, b"x")
    return out.getvalue()


@pytest.mark.parametrize("inner", [
    _saves_zip(["../../music_library.db"]), _saves_zip(["sram/../../music_library.db"]),
    _saves_zip(["/etc/passwd"]), _saves_zip(["config/config.json"]), _saves_zip(["sram"]), b"not a zip"])
def test_a_saves_zip_that_is_not_one_is_refused(env, inner):
    with_games(env, {ZELDA: b"three hearts"})
    path, _ = make_bundle(env)
    bad = rezip(path, os.path.join(str(env.tmp), "bad.zip"), change={"saves/games_saves.zip": inner})
    st = upload(bad)
    assert st["state"] == "refused" and "in-game saves in the backup can't be read" in st["error"], st
    assert "Nothing was changed" in st["error"]


def test_a_save_named_like_windows_can_not_is_left_out_and_said(env, monkeypatch):
    with_games(env, {ZELDA: b"three hearts"})
    path, _ = make_bundle(env)
    mixed = rezip(path, os.path.join(str(env.tmp), "mixed.zip"),
                  change={"saves/games_saves.zip": _saves_zip([ZELDA, "sram/profile_1/Zelda: Four Swords.srm"])})
    monkeypatch.setattr("core.backup_companions._ON_WINDOWS", True)
    st = upload(mixed)
    assert st["state"] == "ready" and st["plan"]["saves"]["incoming"] == 1
    assert "1 can't be put on this system" in st["plan"]["saves"]["note"]


def test_a_newer_games_database_is_refused(env):
    with_games(env)
    path, _ = make_bundle(env)
    os.remove(env.games)  # a new server: nothing here to compare it with but the code
    conn = sqlite3.connect(os.path.join(str(env.tmp), "g.db"))
    conn.execute("CREATE TABLE game_settings (key TEXT PRIMARY KEY, value TEXT)")
    conn.execute("PRAGMA user_version = 9999")
    conn.commit()
    conn.close()
    with open(os.path.join(str(env.tmp), "g.db"), "rb") as f:
        newer = rezip(path, os.path.join(str(env.tmp), "newer.zip"), change={"databases/games.db": f.read()})
    st = upload(newer)
    assert st["state"] == "refused" and "games database in it is from a newer SoulSync" in st["error"]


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
