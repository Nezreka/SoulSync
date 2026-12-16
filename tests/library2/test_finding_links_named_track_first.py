"""A finding that names its native track and carries the on-disk path finds
its file among that track's files: the whole-library basename probe
(``path LIKE '%/name'``, a full scan of lib2_track_files) ran for every
finding of a path-mapped library, and was most of Library Re-tag's time."""
import sqlite3


class _Conn(sqlite3.Connection):
    statements: list

import pytest

from core.library2 import maintenance_sync as ms


@pytest.fixture
def conn(monkeypatch):
    c = sqlite3.connect(":memory:", factory=_Conn)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, primary_artist_id INTEGER);
        CREATE TABLE lib2_album_artists (album_id INTEGER, artist_id INTEGER, role TEXT);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
                                       file_state TEXT, owner_profile_id INTEGER);
        INSERT INTO lib2_albums VALUES (1, 7);
        INSERT INTO lib2_album_artists VALUES (1, 7, 'primary');
        INSERT INTO lib2_tracks VALUES (10, 1), (11, 1);
        INSERT INTO lib2_track_files VALUES
            (100, 10, '/media/A/01 Song.flac', 'active', NULL),
            (101, 10, '/media/A/01 Song.mp3', 'active', NULL),
            (110, 11, '/media/A/02 Other.flac', 'active', NULL);
    """)
    # the stored path is the media server's view; the job saw /data/...
    monkeypatch.setattr("core.library2.paths.resolve_lib2_path",
                        lambda path, config_manager=None: path.replace("/media/", "/data/"))
    statements = []
    c.set_trace_callback(statements.append)
    c.statements = statements
    return c


def _links(conn, **kw):
    return ms._resolve_links(conn, entity_type="track", entity_id="lib2:10",
                             file_path="/data/A/01 Song.flac", details={},
                             config_manager=None, **kw)


def test_the_named_tracks_file_is_found_without_a_library_scan(conn):
    links = _links(conn)
    assert links["files"] == [100] and links["direct_files"] == [100]
    assert links["tracks"] == [10] and links["albums"] == [1] and links["artists"] == [7]
    assert not [s for s in conn.statements if "LIKE" in s]


def test_a_track_with_files_elsewhere_is_not_probed_for(conn):
    # the job saw the file under another spelling (the host's view of a
    # container mount): the library probe could only find another track's file
    conn.execute("INSERT INTO lib2_track_files VALUES (120, 11, '/media/B/01 Song.flac', 'active', NULL)")
    links = ms._resolve_links(conn, entity_type="track", entity_id="lib2:10",
                              file_path="/data/B/01 Song.flac", details={}, config_manager=None)
    assert links["files"] == [100, 101]
    assert not [s for s in conn.statements if "LIKE" in s]


def test_a_track_without_files_still_probes_the_library(conn):
    conn.execute("INSERT INTO lib2_tracks VALUES (12, 1)")
    links = ms._resolve_links(conn, entity_type="track", entity_id="lib2:12",
                              file_path="/data/A/02 Other.flac", details={}, config_manager=None)
    assert links["files"] == [110]
    assert [s for s in conn.statements if "LIKE" in s]


def test_no_match_anywhere_falls_back_to_the_tracks_files(conn):
    links = ms._resolve_links(conn, entity_type="track", entity_id="lib2:10",
                              file_path="/data/Z/gone.flac", details={}, config_manager=None)
    assert links["files"] == [100, 101]
