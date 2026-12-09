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
    assert names == ["(2)_20260101_120000_same.mkv", "20260101_120000_same.mkv"]
    moved = [e for e in entries if e["name"].startswith("(2)_")][0]
    assert moved["reason"] == "upgrade"   # the manifest came along
    assert (new / "(2)_20260101_120000_same.mkv").read_bytes() == b"old"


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
        return {"server_id": "s", "title": "Ss Recycle", "seasons": [{"season_number": 1, "episodes": [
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
