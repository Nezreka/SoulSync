"""The orphan scan keeps only what it needs of a large library."""

from __future__ import annotations

import sqlite3

import pytest

from core.repair_jobs import orphan_file_detector as detector
from core.repair_jobs.base import JobContext
from database.music_database import MusicDatabase
from tests.lib2_seed import track


@pytest.fixture
def library(tmp_path):
    db = MusicDatabase(str(tmp_path / "music.db"))
    root = tmp_path / "lib"
    with db._get_connection() as conn:
        for n in range(30):
            folder = root / "Artist" / f"Album {n}"
            folder.mkdir(parents=True)
            (folder / f"01 - Song {n}.mp3").write_bytes(b"x")
            # tracked under another mount
            track(conn, "Artist", f"Album {n}", f"Song {n}", path=f"/other/Artist/Album {n}/01 - Song {n}.mp3")
        conn.commit()
    return db, root


def _scan(db, root, **kw):
    findings = []
    context = JobContext(db=db, transfer_folder=str(root), config_manager=None,
                         create_finding=lambda **f: findings.append(f) or True, **kw)
    return detector.OrphanFileDetectorJob().scan(context), findings


def test_tracked_files_need_neither_tags_nor_titles(library, monkeypatch):
    db, root = library

    def never(*_a, **_k):
        raise AssertionError("read for a library whose paths are all known")
    monkeypatch.setattr(detector, "_read_identity", never, raising=False)
    monkeypatch.setattr(detector, "_known_titles", never, raising=False)
    monkeypatch.setattr("core.library2.maintenance_subjects.active_file_subject_chunks", never)
    result, findings = _scan(db, root)
    assert result.scanned == 30 and result.errors == 0 and not findings


def test_only_the_titles_in_question_are_kept(library):
    db, root = library
    moved = root / "Artist" / "Renamed"
    moved.mkdir()
    (moved / "07 - Song 3 (feat. X).mp3").write_bytes(b"x")     # an owned track, by its name
    (moved / "08 - Nobody's Song.mp3").write_bytes(b"x")
    titles, clean = detector._known_titles(db, {"song 3 (feat. x)", "nobody's song"},
                                           {"song 3", "nobody's song"})
    assert titles == set()
    assert ("song 3", "artist") in clean and {title for title, _artist in clean} == {"song 3"}
    result, findings = _scan(db, root)
    assert result.scanned == 32
    assert [f["title"] for f in findings] == ["Orphan file: 08 - Nobody's Song.mp3"]


def test_album_and_name_give_the_same_answer_as_every_depth(library):
    db, _root = library
    every, short = detector.known_file_suffixes(db), detector.known_file_suffixes(db, detector.ALBUM_AND_NAME)
    assert len(short) == 30 < len(every)
    for path in ("/m/Artist/Album 1/01 - Song 1.mp3", "/m/Else/Album 1/01 - Song 1.mp3",
                 "/m/Artist/Other/01 - Song 1.mp3", "01 - Song 1.mp3", "Album 2/01 - song 2.MP3"):
        assert detector.is_tracked_path(path, short) == detector.is_tracked_path(path, every), path


def test_the_walk_reports_progress_and_hears_a_stop(library, monkeypatch):
    db, root = library
    folder = root / "Artist" / "Album 0"
    for n in range(1200):
        (folder / f"{n}.mp3").write_bytes(b"")
    walked = []
    result, _ = _scan(db, root, update_progress=lambda done, total: walked.append((done, total)),
                      should_stop=lambda: bool(walked))
    assert walked == [(1000, 1000)] and result.scanned < 1300
