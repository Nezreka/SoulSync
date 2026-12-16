"""free up the space of a side that's off (#2783): what it removes, that a
database goes only after a verified backup, that the media and anything
soulsync didn't make stay, and that it refuses while the side is on."""

from __future__ import annotations

import sqlite3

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
    with sqlite3.connect(str(db_path)) as conn:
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
    with sqlite3.connect(str(video_side["db"])) as conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1


def test_the_database_goes_only_after_a_backup_and_comes_back_empty(video_side):
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    assert r["errors"] == [] and r["removed"] == ["database"] and len(r["backups"]) == 1
    backup = video_side["db"].parent / r["backups"][0]
    assert backup.exists()
    # the backup holds what was there, and it's in the list the Backups page restores from
    with sqlite3.connect(str(backup)) as conn:
        assert conn.execute("SELECT title FROM movies").fetchall() == [("Heat",)]
    from core.video.backup_restore import list_backups
    assert r["backups"][0] in [b["name"] for b in list_backups()]
    # an empty library in its place: reads get nothing, not an error
    with sqlite3.connect(str(video_side["db"])) as conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM video_settings WHERE key = 'movies_path'").fetchone()[0] == 0
    assert (video_side["media"] / "Heat (1995).mkv").exists()


def test_a_failed_backup_keeps_the_database(video_side, monkeypatch):
    def broken(src, dst, **kw):
        raise OSError("disk full")
    monkeypatch.setattr("core.db_integrity.safe_backup", broken)
    r = sides_space.free_up("video", ["database"], side_is_off=lambda s: True)
    assert r["removed"] == [] and "disk full" in r["errors"][0]["error"]
    with sqlite3.connect(str(video_side["db"])) as conn:
        assert conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0] == 1


def test_audiobooks_database_goes_after_a_backup_and_isnt_made_again(tmp_path, monkeypatch):
    path = tmp_path / "audiobooks.db"
    monkeypatch.setenv("AUDIOBOOK_DATABASE_PATH", str(path))
    from core import audiobook_database
    monkeypatch.setattr(audiobook_database, "_default_db", None)
    with sqlite3.connect(str(path)) as conn:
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
    with sqlite3.connect(str(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 0


def test_music_has_no_space_to_free():
    with pytest.raises(ValueError):
        sides_space.plan("music")
