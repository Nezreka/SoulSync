"""free up the space of a side that's off (#2783): what it removes, that a
database goes only after a verified backup, that the media and anything
soulsync didn't make stay, and that it refuses while the side is on."""

from __future__ import annotations

import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core import sides_space


@pytest.fixture
def video_side(tmp_path, monkeypatch):
    """a video side in a temp folder: its database with a library row, chapter
    pictures, preview thumbnails in soulsync's folder, a stranger's file in
    that folder, and a movie on disk."""
    db_path = tmp_path / "db" / "video_library.db"
    monkeypatch.setenv("VIDEO_DATABASE_PATH", str(db_path))
    cache = tmp_path / "cache"
    monkeypatch.setenv("SOULSYNC_IMAGE_CACHE_DIR", str(cache))
    from database.video_database import VideoDatabase
    VideoDatabase(str(db_path))
    with closing(sqlite3.connect(str(db_path))) as conn, conn:
        conn.execute("INSERT INTO movies (title) VALUES ('Heat')")
        conn.execute("INSERT INTO video_settings (key, value) VALUES ('movies_path', '/media/movies')")
    chapters = cache / "chapters" / "ab" / "abcdef"
    chapters.mkdir(parents=True)
    (chapters / "1.webp").write_bytes(b"x" * 500)
    thumbs = cache / "preview_thumbnails"
    (thumbs / "cd" / "cdef.trickplay" / "320 - 10x10").mkdir(parents=True)
    (thumbs / "cd" / "cdef.trickplay" / "320 - 10x10" / "0.jpg").write_bytes(b"y" * 700)
    (thumbs / "notes.txt").write_text("not ours")
    media = tmp_path / "media" / "Heat (1995)"
    media.mkdir(parents=True)
    (media / "Heat (1995).mkv").write_bytes(b"m" * 1000)
    # a set saved beside the video: jellyfin's too, never touched
    (media / "Heat (1995).trickplay" / "320 - 10x10").mkdir(parents=True)
    (media / "Heat (1995).trickplay" / "320 - 10x10" / "0.jpg").write_bytes(b"j")
    return {"db": db_path, "cache": cache, "media": media, "thumbs": thumbs}


def test_the_plan_lists_what_video_can_free_with_sizes(video_side):
    plan = sides_space.plan("video")
    by_id = {i["id"]: i for i in plan["items"]}
    assert set(by_id) == {"chapter_pictures", "preview_thumbnails", "database"}
    assert by_id["chapter_pictures"]["bytes"] == 500
    assert by_id["preview_thumbnails"]["bytes"] == 700
    assert by_id["database"]["bytes"] > 0
    # the database is never ticked for you
    assert by_id["database"]["default"] is False and by_id["chapter_pictures"]["default"] is True


def test_podcasts_have_nothing_to_free():
    plan = sides_space.plan("podcasts")
    assert plan["items"] == [] and "music database" in plan["note"]


def test_it_refuses_while_the_side_is_on(video_side):
    with pytest.raises(PermissionError):
        sides_space.free_up("video", ["chapter_pictures"], side_is_off=lambda s: False)
    assert (video_side["cache"] / "chapters").exists()


def test_unknown_items_are_refused(video_side):
    with pytest.raises(ValueError):
        sides_space.free_up("video", ["../../etc"], side_is_off=lambda s: True)


def test_caches_go_and_media_and_strangers_files_stay(video_side):
    r = sides_space.free_up("video", ["chapter_pictures", "preview_thumbnails"], side_is_off=lambda s: True)
    assert r["errors"] == [] and r["freed_bytes"] == 1200
    assert not (video_side["cache"] / "chapters").exists()
    assert not (video_side["thumbs"] / "cd" / "cdef.trickplay").exists()
    assert (video_side["thumbs"] / "notes.txt").read_text() == "not ours"
    assert (video_side["media"] / "Heat (1995).mkv").stat().st_size == 1000
    assert (video_side["media"] / "Heat (1995).trickplay" / "320 - 10x10" / "0.jpg").exists()
    # the database wasn't asked for
    with closing(sqlite3.connect(str(video_side["db"]))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1


def test_the_database_goes_only_after_a_backup_and_comes_back_empty(video_side):
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    assert r["errors"] == [] and r["removed"] == ["database"] and len(r["backups"]) == 1
    backup = video_side["db"].parent / r["backups"][0]
    assert backup.exists()
    # the backup holds what was there, and it's in the list the Backups page restores from
    with closing(sqlite3.connect(str(backup))) as conn, conn:
        assert conn.execute("SELECT title FROM movies").fetchall() == [("Heat",)]
    from core.video.backup_restore import list_backups
    assert r["backups"][0] in [b["name"] for b in list_backups()]
    # an empty library in its place: reads get nothing, not an error
    with closing(sqlite3.connect(str(video_side["db"]))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM video_settings WHERE key = 'movies_path'").fetchone()[0] == 0
    assert (video_side["media"] / "Heat (1995).mkv").exists()


def test_a_failed_backup_keeps_the_database(video_side, monkeypatch):
    def broken(src, dst, **kw):
        raise OSError("disk full")
    monkeypatch.setattr("core.db_integrity.safe_backup", broken)
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    assert r["removed"] == [] and "disk full" in r["errors"][0]["error"]
    with closing(sqlite3.connect(str(video_side["db"]))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1


def test_audiobooks_database_goes_after_a_backup_and_isnt_made_again(tmp_path, monkeypatch):
    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    from core import audiobook_database
    monkeypatch.setattr(audiobook_database, "_default_db", None)
    with closing(sqlite3.connect(str(path))) as conn, conn:
        conn.execute("CREATE TABLE books (title TEXT)")
        conn.execute("INSERT INTO books VALUES ('Dune')")
    r = sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)
    assert r["errors"] == [] and len(r["backups"]) == 1
    assert not path.exists()
    assert (tmp_path / r["backups"][0]).exists()
    # no file: the audiobook side reads as never used, its monitor stays asleep
    assert not audiobook_database.subsystem_in_use(str(path))


def test_games_database_and_art_go_and_saves_stay(tmp_path, monkeypatch):
    path = tmp_path / "games_library.db"
    monkeypatch.setenv("GAMES_DATABASE_PATH", str(path))
    art = tmp_path / "games_art"
    monkeypatch.setenv("GAMES_ART_CACHE_DIR", str(art))
    from database.games_database import GamesDatabase
    GamesDatabase(str(path))
    art.mkdir()
    (art / ("a" * 64 + ".png")).write_bytes(b"p" * 300)
    saves = tmp_path / "saves"
    saves.mkdir()
    (saves / "zelda.srm").write_bytes(b"s")
    r = sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    assert r["errors"] == [] and len(r["backups"]) == 1
    assert not art.exists()
    assert (saves / "zelda.srm").exists()
    assert path.exists()   # an empty one, so the games pages read nothing
    with closing(sqlite3.connect(str(path))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 0


def test_music_has_no_space_to_free():
    with pytest.raises(ValueError):
        sides_space.plan("music")


# ── the backup is kept for good, and comes back with one button ──────────────

def _make_backups(db_path, n, stamp_base=20260101):
    """n ordinary rolling backups of db_path, oldest first"""
    import shutil
    out = []
    for i in range(n):
        dest = f"{db_path}.backup_{stamp_base + i}_120000"
        shutil.copy2(str(db_path), dest)
        out.append(dest)
    return out


def test_rotation_never_removes_the_backup_free_up_made(video_side):
    from core.db_integrity import backup_pin, list_backups, rotate_backups
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    kept = str(video_side["db"].parent / r["backups"][0])
    assert backup_pin(kept)["reason"] == "before Free up space"
    # months of scheduled backups later: newer ones, rotated to keep 2
    _make_backups(video_side["db"], 6, stamp_base=20990101)
    rotate_backups(str(video_side["db"]), 2)
    left = list_backups(str(video_side["db"]))
    assert kept in left
    # it isn't counted either: the newest two rolling ones are still there
    assert len([p for p in left if backup_pin(p) is None]) == 2
    # the video Backups page shows it for what it is
    from core.video.backup_restore import list_backups as page
    row = next(b for b in page() if b["name"] == r["backups"][0])
    assert row["pinned"] is True and row["label"].startswith("before Free up space, ")


def test_a_hand_deleted_kept_backup_takes_its_marker_along(video_side):
    from core.db_integrity import remove_backup
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    kept = str(video_side["db"].parent / r["backups"][0])
    remove_backup(kept)
    import os
    assert not os.path.exists(kept + ".keep.json")


@pytest.fixture
def games_side(tmp_path, monkeypatch):
    path = tmp_path / "games_library.db"
    monkeypatch.setenv("GAMES_DATABASE_PATH", str(path))
    monkeypatch.setenv("GAMES_ART_CACHE_DIR", str(tmp_path / "art"))
    from database.games_database import GamesDatabase
    GamesDatabase(str(path))
    with closing(sqlite3.connect(str(path))) as conn, conn:
        conn.execute("INSERT INTO game_settings (key, value) VALUES ('saves_folder', '/saves')")
    return path


def test_games_restore_puts_the_backup_back_with_no_restart(games_side):
    r = sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    with closing(sqlite3.connect(str(games_side))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM game_settings WHERE key='saves_folder'").fetchone()[0] == 0
    kept = sides_space.kept_backups("games")
    assert [b["name"] for b in kept] == r["backups"]
    assert kept[0]["label"].startswith("before Free up space, ")
    out = sides_space.restore("games", kept[0]["name"], side_is_off=lambda s: True)
    assert out["restored"] == kept[0]["name"] and out["set_aside"]
    with closing(sqlite3.connect(str(games_side))) as conn, conn:
        assert conn.execute("SELECT value FROM game_settings WHERE key='saves_folder'").fetchone()[0] == "/saves"
    # the empty one it replaced is set aside, and the backup is still kept
    assert (games_side.parent / out["set_aside"]).exists()
    assert [b["name"] for b in sides_space.kept_backups("games")] == r["backups"]


def test_restore_refuses_while_on_and_unknown_names(games_side):
    sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    name = sides_space.kept_backups("games")[0]["name"]
    with pytest.raises(PermissionError):
        sides_space.restore("games", name, side_is_off=lambda s: False)
    with pytest.raises(ValueError):
        sides_space.restore("games", "../../music_library.db", side_is_off=lambda s: True)
    with pytest.raises(ValueError):
        sides_space.restore("video", name, side_is_off=lambda s: True)


def test_a_failed_swap_leaves_the_database_as_it_was(games_side, monkeypatch):
    sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    name = sides_space.kept_backups("games")[0]["name"]
    with closing(sqlite3.connect(str(games_side))) as conn, conn:
        conn.execute("INSERT INTO game_settings (key, value) VALUES ('marker', 'now')")

    def broken(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(sides_space.shutil, "copy2", broken)
    with pytest.raises(RuntimeError):
        sides_space.restore("games", name, side_is_off=lambda s: True)
    with closing(sqlite3.connect(str(games_side))) as conn, conn:
        assert conn.execute("SELECT value FROM game_settings WHERE key='marker'").fetchone()[0] == "now"


def test_audiobooks_restore_brings_the_file_back(tmp_path, monkeypatch):
    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    from core import audiobook_database
    monkeypatch.setattr(audiobook_database, "_default_db", None)
    with closing(sqlite3.connect(str(path))) as conn, conn:
        conn.execute("CREATE TABLE books (title TEXT)")
        conn.execute("INSERT INTO books VALUES ('Dune')")
    sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)
    assert not path.exists()
    name = sides_space.kept_backups("audiobooks")[0]["name"]
    out = sides_space.restore("audiobooks", name, side_is_off=lambda s: True)
    assert out["set_aside"] is None
    with closing(sqlite3.connect(str(path))) as conn, conn:
        assert conn.execute("SELECT title FROM books").fetchall() == [("Dune",)]


# ── review M1: a turn-on during a slow backup ─────────────────────────────────

def test_a_turn_on_during_the_backup_waits_and_the_database_stays(video_side, monkeypatch):
    """the backup can take minutes. the side turned back on meanwhile: its
    workers wait for free up space to finish, and the database isn't deleted"""
    import threading
    import time

    from core import sides

    sides._reset_for_tests()
    state = {"off": True}
    sides.set_check(lambda side: side == "video" and state["off"])
    started = []
    sides.register("video", "fake monitor", lambda: started.append(time.monotonic()))
    sides.apply()   # off: nothing starts
    assert started == []

    in_backup, release = threading.Event(), threading.Event()
    real_backup = sides_space._backup

    def slow_backup(path):
        in_backup.set()
        assert release.wait(10)
        return real_backup(path)

    monkeypatch.setattr(sides_space, "_backup", slow_backup)
    out = {}
    t = threading.Thread(target=lambda: out.update(
        sides_space.free_up("video", ["database"], side_is_off=sides.is_off)))
    t.start()
    assert in_backup.wait(10)
    # an admin turns it back on mid backup
    state["off"] = False
    turn_on = threading.Thread(target=lambda: sides.changed(wait=True))
    turn_on.start()
    time.sleep(0.3)
    assert started == [], "a worker started while the database was being freed"
    assert turn_on.is_alive()
    done_at = time.monotonic()
    release.set()
    t.join(10)
    turn_on.join(10)
    try:
        assert started and started[0] >= done_at
        assert out["removed"] == [] and "turned back on" in out["errors"][0]["error"]
        with closing(sqlite3.connect(str(video_side["db"]))) as conn, conn:
            assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1
    finally:
        sides._reset_for_tests()


def test_free_up_and_restore_refuse_while_another_one_runs(video_side):
    from core import sides
    assert sides.maintenance.acquire(timeout=1)
    try:
        sides_space_timeout = sides_space._held
        with pytest.raises(PermissionError):
            sides_space_timeout()
    finally:
        sides.maintenance.release()
    assert not sides.maintenance_running()


# ── review L2: a restore closes every thread's audiobook connection ─────────

def test_audiobooks_restore_reaches_a_thread_that_had_the_old_file_open(tmp_path, monkeypatch):
    """the audiobook db keeps a connection per thread. a worker thread that
    had the file open must not keep writing to the one set aside (linux) or
    block the swap (windows): after the restore it reads the restored file"""
    import queue
    import threading

    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    from core import audiobook_database
    monkeypatch.setattr(audiobook_database, "_default_db", None)
    db = audiobook_database.get_audiobook_db()

    jobs: "queue.Queue" = queue.Queue()
    answers: "queue.Queue" = queue.Queue()

    def worker():
        while True:
            fn = jobs.get()
            if fn is None:
                return
            try:
                answers.put(fn())
            except Exception as e:  # noqa: BLE001
                answers.put(e)

    t = threading.Thread(target=worker, daemon=True)
    t.start()

    def on_worker(fn):
        jobs.put(fn)
        got = answers.get(timeout=10)
        if isinstance(got, Exception):
            raise got
        return got

    # a long-lived holder (a monitor, a poller) keeps the object it got
    held = {}

    def write(value):
        held["db"] = audiobook_database.get_audiobook_db()
        conn = held["db"]._connect()
        conn.execute("CREATE TABLE IF NOT EXISTS marks (x TEXT)")
        conn.execute("INSERT INTO marks VALUES (?)", (value,))
        conn.commit()

    def read():
        conn = held["db"]._connect()
        return [r[0] for r in conn.execute("SELECT x FROM marks").fetchall()]

    try:
        on_worker(lambda: write("before"))
        r = sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)
        assert r["errors"] == [], r
        # what was in it is gone. the file itself may be back already, empty: any
        # thread left over from another test that asks for the database makes one
        if path.exists():
            with closing(sqlite3.connect(str(path))) as conn:
                assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'marks'").fetchone() is None
        # the worker opens the (new, empty) file again and writes to it
        on_worker(lambda: write("stray"))
        name = sides_space.kept_backups("audiobooks")[0]["name"]
        sides_space.restore("audiobooks", name, side_is_off=lambda s: True)
        # the worker's next read is the restored file, not what it had open
        assert on_worker(read) == ["before"]
        with closing(sqlite3.connect(str(path))) as conn, conn:
            assert [r[0] for r in conn.execute("SELECT x FROM marks")] == ["before"]
        assert db is not None
    finally:
        jobs.put(None)
        t.join(5)
        current = audiobook_database._default_db
        if current is not None:
            current.close_all()


@pytest.mark.parametrize("asks_for", ["the shared handle", "one it kept"])
@pytest.mark.parametrize("moment", ["the old one is out", "the new one lands", "Free up space deletes it"])
def test_a_thread_that_opens_it_in_the_middle_waits(tmp_path, monkeypatch, moment, asks_for):
    """Dec 23, on ci: a worker asked for the audiobook database while a restore
    had it set aside. that made an empty one there. its -wal lay beside the
    restored file next, which then read as the empty one, or went along with the
    file set aside, which did"""
    import threading

    from core import audiobook_database
    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    monkeypatch.setattr(audiobook_database, "_default_db", None)

    def tables(file=path):
        with closing(sqlite3.connect(str(file))) as conn:
            return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    audiobook_database.get_audiobook_db()._connect().execute("CREATE TABLE marks (x TEXT)")
    if moment != "Free up space deletes it":
        sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)
        # there is a new one since, with something of its own
        audiobook_database.get_audiobook_db()._connect().execute("CREATE TABLE later (x TEXT)")
    kept = audiobook_database.get_audiobook_db()
    whole = tables() - {"marks", "later"}
    assert whole

    def ask():
        db = kept if asks_for == "one it kept" else audiobook_database.get_audiobook_db()
        db._connect().execute("SELECT 1 FROM sqlite_master").fetchall()

    asking = threading.Thread(target=ask, daemon=True)
    replace, unlink = os.replace, Path.unlink

    def now(when, file):
        if when == moment and str(file) == str(path):
            asking.start()
            asking.join(0.5)

    def replacing(src, dst):
        now("the new one lands", dst)
        replace(src, dst)
        now("the old one is out", src)

    def unlinking(file, **kwargs):
        unlink(file, **kwargs)
        now("Free up space deletes it", file)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", replacing)
        m.setattr(Path, "unlink", unlinking)
        if moment == "Free up space deletes it":
            assert sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)["errors"] == []
        else:
            name = sides_space.kept_backups("audiobooks")[0]["name"]
            done = sides_space.restore("audiobooks", name, side_is_off=lambda s: True)
    asking.join(10)
    assert asking.ident and not asking.is_alive()
    if moment != "Free up space deletes it":
        assert "marks" in tables() and "later" in tables(tmp_path / done["set_aside"])
    elif asks_for == "the shared handle":
        assert tables() == whole   # asked for again, so it's there again, complete
    audiobook_database.get_audiobook_db().close_all()
    kept.close_all()


def test_a_restore_that_cant_finish_puts_the_old_one_back(tmp_path, monkeypatch):
    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    from core import audiobook_database
    monkeypatch.setattr(audiobook_database, "_default_db", None)
    audiobook_database.get_audiobook_db()
    sides_space.free_up("audiobooks", ["database"], side_is_off=lambda s: True)
    audiobook_database.get_audiobook_db()._connect().execute("CREATE TABLE later (x TEXT)")
    replace = os.replace

    def refused(src, dst):
        if str(src).endswith(".restoring"):
            raise PermissionError("in use")
        replace(src, dst)

    with monkeypatch.context() as m:
        m.setattr(os, "replace", refused)
        with pytest.raises(RuntimeError, match="as it was"):
            sides_space.restore("audiobooks", sides_space.kept_backups("audiobooks")[0]["name"],
                                side_is_off=lambda s: True)
    with closing(sqlite3.connect(str(path))) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name='later'").fetchone()
    assert not list(tmp_path.glob("*.pre-restore_*")) and not list(tmp_path.glob("*.restoring"))
    audiobook_database.get_audiobook_db().close_all()


def test_a_restore_copies_before_it_moves_anything(games_side, monkeypatch):
    """a library's backup takes seconds to copy. nothing was in its place then"""
    sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    name = sides_space.kept_backups("games")[0]["name"]
    db_path = Path(sides_space._games_db_path())
    assert db_path.exists()
    copy = shutil.copy2

    def slow_copy(src, dst):
        assert db_path.exists() and not list(db_path.parent.glob("*.pre-restore_*"))
        copy(src, dst)

    with monkeypatch.context() as m:
        m.setattr(shutil, "copy2", slow_copy)
        sides_space.restore("games", name, side_is_off=lambda s: True)

    def full(src, dst):
        Path(dst).write_bytes(b"half")
        raise OSError("no space left")

    before = db_path.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(shutil, "copy2", full)
        with pytest.raises(RuntimeError, match="as it was"):
            sides_space.restore("games", name, side_is_off=lambda s: True)
    assert db_path.read_bytes() == before and not Path(f"{db_path}.restoring").exists()


def test_a_restore_turned_on_mid_check_changes_nothing(games_side):
    """review M1: the side is asked again right before the swap; turned back
    on by then, the database it has stays"""
    sides_space.free_up("games", ["database"], side_is_off=lambda s: True)
    name = sides_space.kept_backups("games")[0]["name"]
    asked = []

    def off_then_on(side):
        asked.append(side)
        return len(asked) == 1     # off when it starts, on by the swap

    with pytest.raises(PermissionError):
        sides_space.restore("games", name, side_is_off=off_then_on)
    assert len(asked) == 2
    assert not Path(f"{sides_space._games_db_path()}.restoring").exists()
    with closing(sqlite3.connect(str(games_side))) as conn, conn:
        assert conn.execute("SELECT COUNT(*) FROM game_settings WHERE key='saves_folder'").fetchone()[0] == 0


def test_a_kept_connection_is_closed_before_the_video_database_goes(video_side, monkeypatch):
    """it keeps its connections open, and windows doesn't delete an open file.
    they're kept under the path as pathlib writes it, so a VIDEO_DATABASE_PATH
    with a double slash in it has to find them too"""
    from database import connection_pool
    from database.video_database import VideoDatabase
    path = str(video_side["db"])
    spelled = f"{video_side['db'].parent}//{video_side['db'].name}"
    monkeypatch.setenv("VIDEO_DATABASE_PATH", spelled)
    VideoDatabase(spelled).connect().close()
    assert connection_pool._idle.get(path)
    kept = []
    real = Path.unlink

    def unlink(self, *a, **kw):
        if self.name == "video_library.db":
            kept.append(len(connection_pool._idle.get(path, [])))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", unlink)
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    assert r["errors"] == [] and r["removed"] == ["database"]
    assert kept == [0]
