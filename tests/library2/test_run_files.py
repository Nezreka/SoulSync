"""a job that opens every song reads them a chunk of albums at a time.

the missing lyrics check kept every song's details for as long as it ran: 6 GB
on a library of 312k songs, for days.
"""

import gc
import weakref
from contextlib import closing

import pytest

from core.library2 import maintenance_subjects as ms
from core.repair_jobs.base import JobContext, RunFiles
from tests.library2.test_native_duplicate_review import library, copy  # noqa: F401


class _Song(dict):
    """a dict something can hold a weak reference to"""


def _context(library, **kw):
    return JobContext(db=library[0], config_manager=library[1], transfer_folder=str(library[3]), **kw)


@pytest.fixture
def six(library, monkeypatch):
    monkeypatch.setattr(ms, "SUBJECT_CHUNK_FILES", 2)
    return [copy(library, title=f"S{n}", album=f"A{n}", isrc=None) for n in range(6)]


def test_one_chunk_at_a_time(library, six, monkeypatch):
    alive, most, real = [], [], ms.active_file_subjects

    def read(*args, **kw):
        songs = [_Song(s) for s in real(*args, **kw)]
        alive.extend(weakref.ref(s) for s in songs)
        gc.collect()        # the last chunk is gone before this one is read
        most.append(sum(1 for ref in alive if ref() is not None))
        return songs

    monkeypatch.setattr(ms, "active_file_subjects", read)
    files = RunFiles(_context(library), read)
    assert files.total == 6
    seen = []
    for song in files:
        seen.append(song["file_id"])
        del song
    assert sorted(seen) == sorted(f for _t, f, _p in six) and files.failed is None
    assert most == [2, 2, 2]


def test_the_total_counts_only_the_kind_of_file_asked_for(library, six):
    with closing(library[0]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET path = replace(path, '.flac', '.mp3') WHERE id = ?", (six[0][1],))
        conn.commit()
    files = RunFiles(_context(library), ms.active_file_subjects, extensions={".mp3"})
    assert files.total == 1 and [s["file_id"] for s in files] == [six[0][1]]


def test_a_run_for_one_album_reads_only_that(library, six):
    context = _context(library)
    context.scope = {"file_paths": [str(six[3][2])]}
    files = RunFiles(context, ms.active_file_subjects)
    assert files.total == 1 and [s["file_id"] for s in files] == [six[3][1]]
    # nothing in reach isn't "everything"
    context.scope = {"file_paths": []}
    nothing = RunFiles(context, ms.active_file_subjects)
    assert nothing.total == 0 and list(nothing) == []


def test_missing_files_only_when_asked_for(library, six):
    with closing(library[0]._get_connection()) as conn:
        conn.execute("UPDATE lib2_track_files SET file_state = 'missing_suspected' WHERE id = ?", (six[1][1],))
        conn.commit()
    assert RunFiles(_context(library), ms.active_file_subjects).total == 5
    both = RunFiles(_context(library), ms.active_file_subjects, include_missing=True)
    assert both.total == 6 and len(list(both)) == 6


def test_a_read_that_breaks_halfway_is_kept_not_raised(library, six, monkeypatch):
    calls, real = [], ms.active_file_subjects

    def read(*args, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("database is locked")
        return real(*args, **kw)

    monkeypatch.setattr(ms, "active_file_subjects", read)
    files = RunFiles(_context(library), read)
    assert len(list(files)) == 2 and "locked" in str(files.failed)


def test_albums_come_whole(library, six):
    for n in range(3):
        copy(library, title=f"Extra {n}", album="A0", isrc=None)
    albums = dict(RunFiles(_context(library), ms.active_file_subjects).albums())
    assert sorted(len(songs) for songs in albums.values()) == [1, 1, 1, 1, 1, 4]
