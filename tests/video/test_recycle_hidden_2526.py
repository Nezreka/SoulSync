"""#2526: the video recycle bin was a visible ``ss_recycle`` folder inside the
TV library, so Plex and SoulSync both indexed it as a show, "Ss Recycle".

Now the bin is a hidden ``.ss_recycle`` with ignore files for Plex, Jellyfin
and Navidrome; an old ``ss_recycle`` moves over without losing anything (and
stays listed if it can't); every SoulSync scan skips its own folders; and
rows a media server already made out of them are forgotten, never the files."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from core.video import recycle
from core.video.scanner import VideoLibraryScanner
from database.video_database import VideoDatabase


@pytest.fixture()
def db(tmp_path):
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    d.set_setting("movies_path", str(tmp_path / "Movies"))
    d.set_setting("tv_path", str(tmp_path / "TV"))
    recycle._MIGRATED.clear()
    return d


def _settings(**kw):
    from core.video import organization
    return organization.normalize({**organization.default_settings(), **kw})


def _mk(p: Path, content=b"x"):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


# --- the bin itself -------------------------------------------------------------

def test_the_bin_is_hidden_and_tells_media_servers_to_skip_it(db, tmp_path):
    f = _mk(tmp_path / "TV" / "Show" / "Season 1" / "Show S01E01.mkv")
    res = recycle.discard(str(f), _settings(), db, reason="test")
    assert res["recycled"]
    trash = tmp_path / "TV" / ".ss_recycle"
    assert Path(res["trash_path"]).parent == trash
    assert (trash / ".plexignore").read_text() == "*\n"
    assert (trash / ".ignore").exists() and (trash / ".ndignore").exists()
    assert not (tmp_path / "TV" / "ss_recycle").exists()
    names = {e["name"] for e in recycle.list_entries(_settings(), db)}
    assert not names & {".plexignore", ".ignore", ".ndignore"}
    assert len(names) == 1


def test_a_custom_recycle_folder_never_gets_ignore_files(db, tmp_path):
    custom = tmp_path / "Movies"   # a bin pointed at a library root, the worst case
    f = _mk(tmp_path / "Movies" / "Heat (1995)" / "Heat.mkv")
    recycle.discard(str(f), _settings(recycle_path=str(custom)), db)
    assert not (custom / ".plexignore").exists()


# --- moving the old bin ------------------------------------------------------------

def _legacy_entry(tmp_path, name="20260101_120000_old.mkv", original=None):
    old = tmp_path / "TV" / "ss_recycle"
    _mk(old / name, b"old")
    manifest = {name: {"original_path": original or str(tmp_path / "TV" / "Show" / "old.mkv"),
                       "reason": "upgrade", "deleted_at": "2026-01-01T12:00:00"}}
    (old / ".soulsync_recycle.json").write_text(json.dumps(manifest))
    return old


def test_the_old_bin_moves_into_the_hidden_one_and_restores_where_it_was(db, tmp_path):
    _legacy_entry(tmp_path)
    entries = recycle.list_entries(_settings(), db)
    assert not (tmp_path / "TV" / "ss_recycle").exists()
    new = tmp_path / "TV" / ".ss_recycle"
    assert (new / "20260101_120000_old.mkv").exists()
    assert (new / ".plexignore").exists()
    [e] = [e for e in entries if e["name"] == "20260101_120000_old.mkv"]
    assert e["original_path"].endswith("old.mkv")
    out = recycle.restore_entry(e["trash_dir"], e["name"], _settings(), db)
    assert out["success"] and (tmp_path / "TV" / "Show" / "old.mkv").read_bytes() == b"old"


def test_both_bins_merge_without_losing_an_entry(db, tmp_path):
    _legacy_entry(tmp_path, name="20260101_120000_same.mkv")
    new = tmp_path / "TV" / ".ss_recycle"
    _mk(new / "20260101_120000_same.mkv", b"new")
    entries = recycle.list_entries(_settings(), db)
    assert not (tmp_path / "TV" / "ss_recycle").exists()
    names = sorted(e["name"] for e in entries)
    # the stamp stays first, like _move_to_trash's own same-second clash, so
    # the entry keeps its age and the purge window still reads it
    assert names == ["20260101_120000_(2)_same.mkv", "20260101_120000_same.mkv"]
    moved = [e for e in entries if e["name"] == "20260101_120000_(2)_same.mkv"][0]
    assert moved["reason"] == "upgrade"   # the manifest came along
    assert (new / "20260101_120000_(2)_same.mkv").read_bytes() == b"old"
    assert recycle._stamp_epoch("20260101_120000_(2)_same.mkv") == recycle._stamp_epoch(
        "20260101_120000_same.mkv")


def test_a_clashing_folder_entry_is_listed_restored_and_purged(db, tmp_path):
    # a whole recycled show folder in both bins under the same name
    old = tmp_path / "TV" / "ss_recycle"
    name = "20260101_120000_Show (2020)"
    _mk(old / name / "Season 1" / "Show S01E01.mkv", b"old ep")
    (old / ".soulsync_recycle.json").write_text(json.dumps(
        {name: {"original_path": str(tmp_path / "TV" / "Show (2020)"), "reason": "delete"}}))
    _mk(tmp_path / "TV" / ".ss_recycle" / name / "Season 1" / "Show S01E02.mkv", b"new ep")
    entries = recycle.list_entries(_settings(), db)
    moved = [e for e in entries if e["name"] == "20260101_120000_(2)_Show (2020)"]
    assert len(moved) == 1 and moved[0]["is_folder"] and moved[0]["reason"] == "delete"
    out = recycle.restore_entry(moved[0]["trash_dir"], moved[0]["name"], _settings(), db)
    assert out["success"]
    assert (tmp_path / "TV" / "Show (2020)" / "Season 1" / "Show S01E01.mkv").read_bytes() == b"old ep"
    other = [e for e in recycle.list_entries(_settings(), db) if e["name"] == name][0]
    assert recycle.purge_entry(other["trash_dir"], name, _settings(), db)["success"]
    assert not (tmp_path / "TV" / ".ss_recycle" / name).exists()


def test_two_readers_at_once_move_the_old_bin_once(db, tmp_path, monkeypatch):
    import threading
    import time as _time
    _legacy_entry(tmp_path, name="20260101_120000_a.mkv")
    _mk(tmp_path / "TV" / ".ss_recycle" / "20260101_130000_b.mkv")
    real_move = recycle.shutil.move
    moves = []

    def slow_move(src, dst):
        moves.append(src)
        _time.sleep(0.2)       # the second reader arrives mid-move
        return real_move(src, dst)
    monkeypatch.setattr(recycle.shutil, "move", slow_move)
    roots = [str(tmp_path / "TV")]
    threads = [threading.Thread(target=recycle.migrate_legacy_bins, args=(roots,)) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert len(moves) == 1
    assert (tmp_path / "TV" / ".ss_recycle" / "20260101_120000_a.mkv").read_bytes() == b"old"
    assert not (tmp_path / "TV" / "ss_recycle").exists()


def test_an_entry_that_cannot_move_stays_listed(db, tmp_path, monkeypatch):
    _legacy_entry(tmp_path, name="20260101_120000_stuck.mkv")
    _mk(tmp_path / "TV" / ".ss_recycle" / "20260101_130000_other.mkv")

    def fail(*a, **k):
        raise OSError("busy")
    monkeypatch.setattr(recycle.shutil, "move", fail)
    names = {e["name"] for e in recycle.list_entries(_settings(), db)}
    assert "20260101_120000_stuck.mkv" in names
    assert (tmp_path / "TV" / "ss_recycle" / "20260101_120000_stuck.mkv").exists()


# --- telling our folders apart --------------------------------------------------------

@pytest.mark.parametrize("path,want", [
    ("/tv/ss_recycle/20260101_x/Show S01E01.mkv", True),
    ("/tv/.ss_recycle/20260101_x.mkv", True),
    ("D:\\TV\\ss_recycle\\20260101_Show\\ep.mkv", True),
    ("/music/.soulsync_atomic_staging/b/x.flac", True),
    ("/tv/Recycle Bin Comedy/S01/ep.mkv", False),
    ("/tv/Show/ss_recycle.mkv", False),   # the file's own name isn't a folder
    ("", False),
])
def test_in_soulsync_folder(path, want):
    assert recycle.in_soulsync_folder(path) is want


def test_a_show_is_ours_only_when_every_episode_is_in_the_bin():
    def show(*paths):
        # judged by its paths here (the title alone is #2643's test)
        return {"server_id": "s", "title": "Some Show", "seasons": [{"season_number": 1, "episodes": [
            {"episode_number": i, "file": {"relative_path": p}} for i, p in enumerate(paths, 1)]}]}
    assert recycle.item_in_soulsync_folder(show("/tv/ss_recycle/a.mkv", "/tv/ss_recycle/b.mkv"))
    assert not recycle.item_in_soulsync_folder(show("/tv/ss_recycle/a.mkv", "/tv/Real/b.mkv"))
    assert not recycle.item_in_soulsync_folder({"server_id": "m", "files": []})


def test_disk_scans_skip_soulsync_folders():
    from core.video.disk_source import _SKIP_DIRS
    from core.video.home_videos import _SKIP_DIR
    for name in ("ss_recycle", ".ss_recycle", "ss_quarantine"):
        assert _SKIP_DIRS.match(name), name
        assert _SKIP_DIR.match(name), name
    assert not _SKIP_DIRS.match("Recycle Bin Comedy")


# --- the scanner ----------------------------------------------------------------------

class _Source:
    server_name = "plex"

    def __init__(self, shows, movies=()):
        self._shows, self._movies = shows, list(movies)

    def iter_movies(self, incremental=False, since=None):
        return iter(self._movies)

    def iter_shows(self, incremental=False, since=None):
        return iter(self._shows)


def _show(sid, title, path):
    return {"server_id": sid, "title": title, "seasons": [{"season_number": 1, "episodes": [
        {"episode_number": 1, "title": "E1", "file": {"relative_path": path}}]}]}


def test_a_scan_never_adds_the_bin_as_a_show(db, monkeypatch):
    shows = [_show("s1", "Real Show", "/tv/Real Show/S01E01.mkv"),
             _show("s2", "Ss Recycle", "/tv/ss_recycle/20260101_x/S01E01.mkv")]
    written = []
    real = db.upsert_show_tree

    def spy(server, show, **kw):
        written.append(show["title"])
        return real(server, show, **kw)
    monkeypatch.setattr(db, "upsert_show_tree", spy)
    VideoLibraryScanner(db).scan_sync(lambda: _Source(shows))
    assert written == ["Real Show"]   # never written, not written then cleaned
    titles = {r[0] for r in db._get_connection().execute("SELECT title FROM shows")}
    assert titles == {"Real Show"}


def test_a_bin_show_already_in_the_library_is_forgotten_and_its_files_kept(db, tmp_path):
    bin_file = _mk(tmp_path / "TV" / "ss_recycle" / "20260101_x" / "S01E01.mkv", b"keep me")
    db.upsert_show_tree("plex", _show("s2", "Ss Recycle", str(bin_file)))
    db.upsert_show_tree("plex", _show("s1", "Real Show", "/tv/Real Show/S01E01.mkv"))
    found = db.titles_in_soulsync_folders()
    assert len(found["show"]) == 1 and found["movie"] == []
    # an incremental scan (no prune) still cleans it up
    VideoLibraryScanner(db).scan_sync(lambda: _Source([]), mode="incremental")
    titles = {r[0] for r in db._get_connection().execute("SELECT title FROM shows")}
    assert titles == {"Real Show"}
    assert bin_file.read_bytes() == b"keep me"


def test_a_scan_never_adds_a_recycled_movie(db, monkeypatch):
    movies = [{"server_id": "m1", "title": "Heat", "file": {"relative_path": "/m/Heat (1995)/Heat.mkv"}},
              {"server_id": "m2", "title": "Heat", "file": {
                  "relative_path": "/m/.ss_recycle/20260101_120000_Heat (1995)/Heat.mkv"}}]
    written = []
    real = db.upsert_movie

    def spy(server, item, **kw):
        written.append(item["server_id"])
        return real(server, item, **kw)
    monkeypatch.setattr(db, "upsert_movie", spy)
    VideoLibraryScanner(db).scan_sync(lambda: _Source([], movies))
    assert written == ["m1"]


# --- per file (round 2): a kept title's copy in the bin -----------------------

def test_a_kept_movie_keeps_only_its_real_file(db, monkeypatch):
    movies = [{"server_id": "m1", "title": "Heat", "files": [
        {"relative_path": "/m/Heat (1995)/Heat 2160p.mkv"},
        {"relative_path": "/m/.ss_recycle/20260101_120000_Heat 1080p.mkv"}]}]
    seen = []
    real = db.upsert_movie

    def spy(server, item, **kw):
        seen.append([f["relative_path"] for f in item.get("files") or []])
        return real(server, item, **kw)
    monkeypatch.setattr(db, "upsert_movie", spy)
    VideoLibraryScanner(db).scan_sync(lambda: _Source([], movies))
    assert seen == [["/m/Heat (1995)/Heat 2160p.mkv"]]


def test_an_episode_only_in_the_bin_is_not_the_shows(db, monkeypatch):
    show = {"server_id": "s1", "title": "Real Show", "seasons": [{"season_number": 1, "episodes": [
        {"episode_number": 1, "title": "E1", "file": {"relative_path": "/tv/Real Show/S01E01.mkv"}},
        {"episode_number": 2, "title": "E2",
         "file": {"relative_path": "/tv/ss_recycle/20260101_120000_S01E02.mkv"}}]}]}
    seen = []
    real = db.upsert_show_tree

    def spy(server, item, **kw):
        seen.append([e["episode_number"] for s in item["seasons"] for e in s["episodes"]])
        return real(server, item, **kw)
    monkeypatch.setattr(db, "upsert_show_tree", spy)
    VideoLibraryScanner(db).scan_sync(lambda: _Source([show]))
    assert seen == [[1]]


def test_a_bin_copy_row_of_a_kept_title_is_forgotten_and_the_real_one_stays(db, tmp_path):
    binned = _mk(tmp_path / "Movies" / ".ss_recycle" / "20260101_120000_Heat.mkv", b"keep me")
    db.upsert_movie("plex", {"server_id": "m1", "title": "Heat", "files": [
        {"relative_path": "/m/Heat (1995)/Heat.mkv"}, {"relative_path": str(binned)}]})
    VideoLibraryScanner(db).scan_sync(lambda: _Source([]), mode="incremental")
    conn = db._get_connection()
    try:
        paths = [r[0] for r in conn.execute("SELECT relative_path FROM media_files")]
        has_file = conn.execute("SELECT has_file FROM movies WHERE title='Heat'").fetchone()[0]
    finally:
        conn.close()
    assert paths == ["/m/Heat (1995)/Heat.mkv"]
    assert has_file == 1
    assert binned.read_bytes() == b"keep me"


def test_strip_leaves_a_clean_item_alone():
    item = {"server_id": "m", "title": "A", "file": {"relative_path": "/m/A/A.mkv"}}
    assert recycle.strip_soulsync_files(item) == item


# ── #2643: plex's "ss recycle" show, files paths that don't name the bin ──────

@pytest.mark.parametrize("title,want", [
    ("ss recycle", True), ("Ss Recycle", True), ("ss_recycle", True), (".ss_recycle", True),
    ("SS Quarantine", True), ("Recycle", False), ("The Recycle Man", False), ("", False), (None, False),
])
def test_a_title_named_after_the_bin(title, want):
    assert recycle.is_soulsync_folder_title(title) is want


def test_a_scan_skips_the_bin_show_whatever_its_paths_say(db, monkeypatch):
    shows = [_show("s1", "Real Show", "/tv/Real Show/S01E01.mkv"),
             _show("s2", "ss recycle", "Jujutsu Kaisen/S01E01.mkv")]
    VideoLibraryScanner(db).scan_sync(lambda: _Source(shows))
    assert {r[0] for r in db._get_connection().execute("SELECT title FROM shows")} == {"Real Show"}


def test_a_bin_show_left_from_before_is_forgotten_after_a_scan(db):
    db.upsert_show_tree("plex", _show("s2", "ss recycle", "Jujutsu Kaisen/S01E01.mkv"))
    db.upsert_show_tree("plex", _show("s1", "Real Show", "/tv/Real Show/S01E01.mkv"))
    found = db.titles_in_soulsync_folders()
    assert len(found["show"]) == 1
    db.drop_title_rows("show", found["show"])
    assert {r[0] for r in db._get_connection().execute("SELECT title FROM shows")} == {"Real Show"}
