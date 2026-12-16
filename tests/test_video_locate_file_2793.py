"""#2793: "I have this" can point at a file SoulSync hasn't indexed.

locate registers a file in a library folder where it is (nothing on disk
changes); import runs a file from the import or download folders through the
download importer, keeping the original unless the user asked for a move.
"""

from __future__ import annotations

import json
import os

import pytest

from core.video import importer, locate_file
from core.video.locate_file import LocateError


class _Config:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


def _db(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    movies = tmp_path / "movies"
    movies.mkdir()
    tv = tmp_path / "tv"
    tv.mkdir()
    db.set_setting("movies_path", str(movies))
    db.set_setting("tv_path", str(tv))
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    db.set_setting("import_folder_path", str(incoming))
    return db


def _file(path, size=1234):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"\0" * size)
    return str(path)


NO_CONFIG = _Config()


# ── browsing stays inside the allowed folders ─────────────────────────────────

def test_browse_lists_roots_then_folders_and_videos_only(tmp_path):
    db = _db(tmp_path)
    _file(tmp_path / "movies" / "Paper Tiger (2026)" / "Paper.Tiger.2026.1080p.mkv")
    _file(tmp_path / "movies" / "notes.txt")
    top = locate_file.browse(db, "movie", "locate", "", NO_CONFIG)
    assert [d["path"] for d in top["dirs"]] == [os.path.abspath(str(tmp_path / "movies"))]
    inside = locate_file.browse(db, "movie", "locate", str(tmp_path / "movies"), NO_CONFIG)
    assert [d["name"] for d in inside["dirs"]] == ["Paper Tiger (2026)"]
    assert inside["files"] == []                       # a .txt is not a video
    assert inside["parent"] is None                     # the root has no way up
    deeper = locate_file.browse(db, "movie", "locate", str(tmp_path / "movies" / "Paper Tiger (2026)"),
                                NO_CONFIG)
    assert [f["name"] for f in deeper["files"]] == ["Paper.Tiger.2026.1080p.mkv"]


def test_browse_refuses_a_folder_outside_the_roots(tmp_path):
    db = _db(tmp_path)
    with pytest.raises(LocateError):
        locate_file.browse(db, "movie", "locate", str(tmp_path), NO_CONFIG)
    with pytest.raises(LocateError):
        # .. climbs out of the library folder
        locate_file.browse(db, "movie", "locate", str(tmp_path / "movies" / ".."), NO_CONFIG)
    with pytest.raises(LocateError):
        # the import folder is no library folder
        locate_file.browse(db, "movie", "locate", str(tmp_path / "incoming"), NO_CONFIG)


# ── locate: register in place ─────────────────────────────────────────────────

def test_register_in_place_writes_the_library_row_and_leaves_the_file(tmp_path):
    db = _db(tmp_path)
    path = _file(tmp_path / "movies" / "Paper Tiger (2026)" / "Paper.Tiger.2026.1080p.WEB-DL.mkv")
    before = os.stat(path)
    out = locate_file.register(db, {"kind": "movie", "tmdb_id": 4242, "title": "Paper Tiger",
                                    "year": 2026, "path": path}, NO_CONFIG)
    assert out["success"] and out["kind"] == "movie"
    conn = db._get_connection()
    try:
        row = conn.execute("SELECT m.tmdb_id, m.has_file, f.relative_path FROM movies m "
                           "JOIN media_files f ON f.movie_id = m.id").fetchone()
    finally:
        conn.close()
    assert row["tmdb_id"] == 4242 and row["has_file"] == 1
    assert os.path.abspath(row["relative_path"]) == os.path.abspath(path)
    after = os.stat(path)                               # not moved, renamed or rewritten
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    # twice is a no-op, not a second copy
    again = locate_file.register(db, {"kind": "movie", "tmdb_id": 4242, "path": path}, NO_CONFIG)
    assert again.get("already") is True


def test_register_an_episode_needs_season_and_episode(tmp_path):
    db = _db(tmp_path)
    path = _file(tmp_path / "tv" / "Show" / "Season 01" / "Show.S01E02.mkv")
    with pytest.raises(LocateError):
        locate_file.register(db, {"kind": "show", "tmdb_id": 7, "path": path}, NO_CONFIG)
    out = locate_file.register(db, {"kind": "show", "tmdb_id": 7, "title": "Show", "season": 1,
                                    "episode": 2, "path": path}, NO_CONFIG)
    assert out["kind"] == "episode"
    conn = db._get_connection()
    try:
        ep = conn.execute("SELECT season_number, episode_number, has_file FROM episodes").fetchone()
    finally:
        conn.close()
    assert (ep["season_number"], ep["episode_number"], ep["has_file"]) == (1, 2, 1)


def test_register_refuses_a_file_outside_the_library_folders(tmp_path):
    db = _db(tmp_path)
    path = _file(tmp_path / "incoming" / "Paper.Tiger.2026.mkv")
    with pytest.raises(LocateError):
        locate_file.register(db, {"kind": "movie", "tmdb_id": 4242, "path": path}, NO_CONFIG)
    assert db._get_connection().execute("SELECT COUNT(*) FROM media_files").fetchone()[0] == 0


def test_register_refuses_a_file_another_title_owns(tmp_path):
    """the reporter's case the other way round: a file that is already Bill
    Burr's must not quietly become Paper Tiger too"""
    db = _db(tmp_path)
    path = _file(tmp_path / "movies" / "Bill Burr Paper Tiger (2019)" / "paper.tiger.mkv")
    locate_file.register(db, {"kind": "movie", "tmdb_id": 1111, "title": "Bill Burr: Paper Tiger",
                              "path": path}, NO_CONFIG)
    with pytest.raises(LocateError, match="Bill Burr"):
        locate_file.register(db, {"kind": "movie", "tmdb_id": 4242, "path": path}, NO_CONFIG)
    seen = locate_file.preview(db, {"kind": "movie", "tmdb_id": 4242, "path": path}, NO_CONFIG)
    assert seen["blocked"] and "Bill Burr" in seen["blocked"]


def test_preview_lists_existing_copies_and_reads_the_episode_from_the_name(tmp_path):
    db = _db(tmp_path)
    first = _file(tmp_path / "movies" / "A (2026)" / "A.2026.720p.mkv", size=10)
    locate_file.register(db, {"kind": "movie", "tmdb_id": 5, "title": "A", "path": first}, NO_CONFIG)
    second = _file(tmp_path / "movies" / "A (2026)" / "A.2026.2160p.mkv", size=20)
    seen = locate_file.preview(db, {"kind": "movie", "tmdb_id": 5, "path": second}, NO_CONFIG)
    assert not seen["blocked"] and len(seen["copies"]) == 1
    assert any("nothing is replaced" in w for w in seen["warnings"])
    ep = _file(tmp_path / "tv" / "Show" / "Show.S03E04.1080p.mkv")
    guessed = locate_file.preview(db, {"kind": "show", "tmdb_id": 7, "path": ep}, NO_CONFIG)
    assert (guessed["season"], guessed["episode"]) == (3, 4)


# ── import: through the download importer, original kept by default ───────────

def test_start_import_hands_the_importer_this_title_and_keeps_the_original(tmp_path):
    db = _db(tmp_path)
    src = _file(tmp_path / "incoming" / "Paper.Tiger.2026.1080p.mkv")
    seen = {}

    def run(_db, entry, ident):
        seen["entry"], seen["ident"] = entry, ident
        return {"status": "completed"}

    out = locate_file.start_import(db, {"kind": "movie", "tmdb_id": 4242, "title": "Paper Tiger",
                                        "path": src}, NO_CONFIG,
                                   spawn=lambda fn: fn(), run=run)
    assert out["status"] == "importing"
    assert seen["entry"]["path"] == os.path.abspath(src) and seen["entry"]["main"] == os.path.abspath(src)
    assert seen["ident"]["tmdb_id"] == 4242 and seen["ident"]["picked"] is True
    assert seen["ident"]["transfer"] == "keep"
    assert os.path.abspath(seen["ident"]["target_dir"]).startswith(os.path.abspath(str(tmp_path)))


def test_start_import_refuses_a_file_outside_the_sources_and_a_bad_library(tmp_path):
    db = _db(tmp_path)
    outside = _file(tmp_path / "elsewhere" / "x.mkv")
    with pytest.raises(LocateError):
        locate_file.start_import(db, {"kind": "movie", "tmdb_id": 1, "path": outside}, NO_CONFIG,
                                 spawn=lambda fn: fn(), run=lambda *a: {})
    src = _file(tmp_path / "incoming" / "x.mkv")
    with pytest.raises(LocateError):
        locate_file.start_import(db, {"kind": "movie", "tmdb_id": 1, "path": src,
                                      "library": str(tmp_path / "elsewhere")}, NO_CONFIG,
                                 spawn=lambda fn: fn(), run=lambda *a: {})
    with pytest.raises(LocateError):
        locate_file.start_import(db, {"kind": "movie", "tmdb_id": 1, "path": src, "transfer": "nuke"},
                                 NO_CONFIG, spawn=lambda fn: fn(), run=lambda *a: {})


def test_download_folder_is_an_import_source(tmp_path):
    db = _db(tmp_path)
    dl_dir = tmp_path / "downloads"
    src = _file(dl_dir / "Movie.2020.mkv")
    config = _Config({"soulseek.download_path": str(dl_dir)})
    called = []
    locate_file.start_import(db, {"kind": "movie", "tmdb_id": 1, "path": src}, config,
                             spawn=lambda fn: fn(), run=lambda *a: called.append(a) or {})
    assert called


class _FS:
    def __init__(self):
        self.copied, self.moved, self.linked, self.removed = [], [], [], []

    def list_dir(self, path):
        return []

    def makedirs(self, path):
        pass

    def copy(self, src, dst):
        self.copied.append((src, dst))

    def move(self, src, dst):
        self.moved.append((src, dst))

    def link(self, src, dst):
        self.linked.append((src, dst))

    def remove(self, path):
        self.removed.append(path)


def _manual_dl(transfer):
    return {"kind": "movie", "title": "The Matrix", "year": 1999, "source": "import",
            "release_title": "The Matrix 1999 1080p BluRay", "size_bytes": 2_000_000_000,
            "target_dir": "/lib/movies",
            "search_ctx": json.dumps({"scope": "movie", "title": "The Matrix", "year": 1999,
                                      "transfer": transfer})}


def test_keep_hardlinks_and_never_reclaims_the_original():
    fs = _FS()
    patch = importer.run_import(_manual_dl("keep"), "/in/matrix.mkv", fs=fs,
                                settings={"transfer_mode": "move"})
    assert patch["status"] == "completed"
    assert fs.linked and not fs.moved and not fs.copied
    assert "_cleanup_source" not in patch               # the original stays


def test_keep_copies_when_the_disk_cannot_link():
    class NoLink(_FS):
        def link(self, src, dst):
            raise OSError(18, "Invalid cross-device link")
    fs = NoLink()
    patch = importer.run_import(_manual_dl("keep"), "/in/matrix.mkv", fs=fs)
    assert fs.copied and "_cleanup_source" not in patch


def test_move_moves_even_when_the_setting_says_copy():
    fs = _FS()
    patch = importer.run_import(_manual_dl("move"), "/in/matrix.mkv", fs=fs,
                                settings={"transfer_mode": "copy"})
    assert fs.moved and not fs.copied and "_cleanup_source" not in patch
