"""A read of every file at once is refused when it can't fit in memory.

Each file's full subject is about 12 KB: 1.2M files are 14 GB, and the process
was killed before the job reached its first file, each time it ran.
"""
from types import SimpleNamespace

import pytest

from core.library2 import maintenance_subjects
from core.library2.maintenance_subjects import (
    LibraryTooLarge, active_file_subject_chunks, active_file_subjects,
)
from core.repair_jobs.base import JobContext
from core.repair_jobs.dead_file_cleaner import DeadFileCleanerJob
from core.repair_jobs.filesystem_subjects import filesystem_audio_files

CONFIG = SimpleNamespace(get=lambda _key, default=None: default,
                         get_active_media_server=lambda: "")


@pytest.fixture
def library(imported_conn, legacy_db, tmp_path):
    conn = imported_conn
    conn.execute("DELETE FROM lib2_track_files")
    artist = conn.execute("INSERT INTO lib2_artists(name) VALUES('Artist')").lastrowid
    files = []
    for n in range(3):
        album = conn.execute("INSERT INTO lib2_albums(primary_artist_id,title) VALUES(?,?)",
                             (artist, f"Album {n}")).lastrowid
        track = conn.execute("INSERT INTO lib2_tracks(album_id,title) VALUES(?,?)",
                             (album, f"Song {n}")).lastrowid
        path = tmp_path / f"Album {n}" / f"song{n}.flac"
        path.parent.mkdir()
        path.write_bytes(b"x")
        files.append(conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(?,?)",
                                  (track, str(path))).lastrowid)
    conn.commit()
    return SimpleNamespace(conn=conn, db=legacy_db, files=files, root=tmp_path)


def _context(library, findings=None):
    return JobContext(db=library.db, config_manager=CONFIG, transfer_folder=str(library.root),
                      create_finding=lambda **kw: findings.append(kw) or True)


def test_only_a_read_over_the_limit_is_refused(library, monkeypatch):
    monkeypatch.setattr(maintenance_subjects, "MAX_WHOLE_READ_FILES", 3)
    assert len(active_file_subjects(library.db, CONFIG)) == 3
    monkeypatch.setattr(maintenance_subjects, "MAX_WHOLE_READ_FILES", 2)
    with pytest.raises(LibraryTooLarge):
        active_file_subjects(library.db, CONFIG)
    # named files and chunks are the way to read a large one
    assert len(active_file_subjects(library.db, CONFIG, file_ids=library.files)) == 3
    assert sum(map(len, active_file_subject_chunks(library.db, CONFIG, chunk_files=1))) == 3
    # deleted rows don't count
    library.conn.execute("UPDATE lib2_track_files SET file_state='deleted' WHERE id=?",
                         (library.files[0],))
    library.conn.commit()
    assert len(active_file_subjects(library.db, CONFIG)) == 2


def test_a_run_for_files_that_are_gone_reads_nothing(library, monkeypatch):
    """It read the whole library to find none of them, and was refused on a
    large one."""
    monkeypatch.setattr(maintenance_subjects, "MAX_WHOLE_READ_FILES", 0)
    planned = []
    chunks = active_file_subject_chunks(library.db, CONFIG, on_plan=planned.append,
                                        allowed_paths={str(library.root / "gone.flac")})
    assert list(chunks) == [] and planned == [0]
    # a library without files still gets the single read
    library.conn.execute("DELETE FROM lib2_track_files")
    library.conn.commit()
    assert list(active_file_subject_chunks(library.db, CONFIG, allowed_paths={"/gone.flac"})) == [[]]


def test_indexed_files_are_still_known_on_a_large_library(library, monkeypatch):
    """The disk walk falls back to "nothing is indexed" when it can't read the
    library: a refused read must not turn every owned file into a loose one."""
    monkeypatch.setattr(maintenance_subjects, "MAX_WHOLE_READ_FILES", 2)
    loose = library.root / "Loose" / "new.flac"
    loose.parent.mkdir()
    loose.write_bytes(b"x")
    assert filesystem_audio_files(_context(library)) == [str(loose)]
