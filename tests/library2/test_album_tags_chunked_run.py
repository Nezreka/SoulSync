"""Album Tag Consistency reads the library a chunk of albums at a time.

It asked for every file's full subject at once: on a 1.2M-file library that is
past the memory a container has, before the first album is compared. The split
passes do compare albums across the whole library, so they keep a few fields
per file, and only of files whose album title another album has too.
"""
from types import SimpleNamespace

import pytest

from core.library2 import maintenance_subjects
from core.repair_jobs.album_tag_consistency import AlbumTagConsistencyJob
from core.repair_jobs.base import JobContext
from tests.repair_jobs.test_album_tag_consistency_reporting import _make_flac


@pytest.fixture
def library(imported_conn, legacy_db, tmp_path):
    conn = imported_conn

    def album(artist, title, tracks, folder):
        row = conn.execute('SELECT id FROM lib2_artists WHERE name=?', (artist,)).fetchone()
        artist_id = row[0] if row else conn.execute(
            'INSERT INTO lib2_artists(name) VALUES(?)', (artist,)).lastrowid
        album_id = conn.execute('INSERT INTO lib2_albums(primary_artist_id,title,year) VALUES(?,?,2020)',
                                (artist_id, title)).lastrowid
        where = tmp_path / folder
        where.mkdir(parents=True, exist_ok=True)
        for number, tags in tracks:
            track = conn.execute('INSERT INTO lib2_tracks(album_id,title,track_number) VALUES(?,?,?)',
                                 (album_id, f'{title} {number}', number)).lastrowid
            path = where / f'{album_id}-{number}.flac'
            _make_flac(path, {'title': f'{title} {number}', 'artist': artist, 'date': '2020', **tags})
            conn.execute('INSERT INTO lib2_track_files(track_id,path) VALUES(?,?)', (track, str(path)))
        return album_id

    made = SimpleNamespace(conn=conn, db=legacy_db, root=tmp_path)
    # one album whose files disagree
    made.mixed = album('One', 'Mixed', [(1, {'album': 'Mixed', 'albumartist': 'One'}),
                                        (2, {'album': 'Mixed (Deluxe)', 'albumartist': 'One'})], 'One/Mixed')
    # one release held as two albums of the same artist, far apart in the list
    made.first = album('Two', 'Parted', [(1, {'album': 'Parted', 'albumartist': 'Two'})], 'Two/a')
    album('Three', 'Alone', [(1, {'album': 'Alone', 'albumartist': 'Three'}),
                             (2, {'album': 'Alone', 'albumartist': 'Three'})], 'Three/Alone')
    made.second = album('Two', 'Parted', [(2, {'album': 'Parted CD2', 'albumartist': 'Two'})], 'Two/b')
    # a compilation filed under each performer
    made.pieces = [album(f'Guest {n}', 'Sampler', [(n, {'album': 'Sampler'})], 'Various/Sampler')
                   for n in (1, 2, 3)]
    conn.commit()
    return made


def _scan(library):
    findings, progress = [], []
    result = AlbumTagConsistencyJob().scan(JobContext(
        db=library.db, config_manager=SimpleNamespace(get=lambda _k, default=None: default),
        transfer_folder=str(library.root),
        create_finding=lambda **kw: findings.append(kw) or True,
        update_progress=lambda done, total: progress.append((done, total))))
    return result, findings, progress


def test_a_chunked_run_finds_what_the_single_read_found(library, monkeypatch):
    whole, findings, _ = _scan(library)
    assert whole.errors == 0
    assert {tuple(f['details'].get('album_ids') or [library.mixed]) for f in findings} == {
        (library.mixed,), (library.first, library.second), tuple(library.pieces)}

    monkeypatch.setattr(maintenance_subjects, 'SUBJECT_CHUNK_FILES', 1)
    chunked, again, progress = _scan(library)
    assert again == findings
    assert chunked.scanned == whole.scanned
    # the bar counts files and only moves forward
    assert progress == sorted(progress)
    assert progress[-1][0] == progress[-1][1]


def test_no_read_holds_more_than_a_chunk(library, monkeypatch):
    sizes = []
    real = maintenance_subjects.track_metadata_contexts

    def counted(conn, ids, **kwargs):
        sizes.append(len(ids))
        return real(conn, ids, **kwargs)

    monkeypatch.setattr(maintenance_subjects, 'track_metadata_contexts', counted)
    monkeypatch.setattr(maintenance_subjects, 'SUBJECT_CHUNK_FILES', 2)
    result, findings, _ = _scan(library)
    assert result.errors == 0 and len(findings) == 3
    assert max(sizes) <= 2


def test_stop_is_heard_between_chunks(library, monkeypatch):
    monkeypatch.setattr(maintenance_subjects, 'SUBJECT_CHUNK_FILES', 1)
    reads = []
    real = maintenance_subjects.track_metadata_contexts
    monkeypatch.setattr(maintenance_subjects, 'track_metadata_contexts',
                        lambda conn, ids, **kw: reads.append(1) or real(conn, ids, **kw))
    AlbumTagConsistencyJob().scan(JobContext(
        db=library.db, config_manager=SimpleNamespace(get=lambda _k, default=None: default),
        transfer_folder=str(library.root), should_stop=lambda: bool(reads)))
    assert len(reads) == 1


def test_files_are_opened_without_the_write_lock(library, monkeypatch):
    """A file never read is read once and its snapshot stored; the write lock
    that takes must be gone before the next file is opened."""
    import sqlite3

    from core.library2 import tag_cache
    path = library.conn.execute('PRAGMA database_list').fetchone()[2]
    free = []
    real = tag_cache.read_tag_snapshot

    def read(file_path, *args, **kwargs):
        other = sqlite3.connect(path, timeout=0)
        try:
            other.execute('BEGIN IMMEDIATE')
            other.rollback()
            free.append(True)
        except sqlite3.OperationalError:
            free.append(False)
        finally:
            other.close()
        return real(file_path, *args, **kwargs)

    monkeypatch.setattr(tag_cache, 'read_tag_snapshot', read)
    _scan(library)
    assert len(free) > 2 and all(free)
