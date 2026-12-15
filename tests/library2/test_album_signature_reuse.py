"""Album signatures are kept and reused by the following jobs within a window:
computing them reads every file row (15 min to over an hour on 1.2M files)."""

import sqlite3

from core.library2 import album_changes as ac


def _db():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE lib2_artists (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE lib2_albums (id INTEGER PRIMARY KEY, title TEXT, primary_artist_id INTEGER);
        CREATE TABLE lib2_tracks (id INTEGER PRIMARY KEY, album_id INTEGER, title TEXT);
        CREATE TABLE lib2_track_artists (track_id INTEGER, artist_id INTEGER, role TEXT, position INTEGER);
        CREATE TABLE lib2_track_files (id INTEGER PRIMARY KEY, track_id INTEGER, path TEXT,
                                       file_state TEXT, tags_json TEXT, owner_profile_id INTEGER);
        INSERT INTO lib2_albums VALUES (1, 'A', NULL), (2, 'B', NULL);
        INSERT INTO lib2_tracks VALUES (10, 1, 'x'), (20, 2, 'y');
        INSERT INTO lib2_track_files VALUES (100, 10, '/m/a.flac', 'active', '{"t":1}', 1),
                                            (200, 20, '/m/b.flac', 'active', NULL, 1);
    """)
    return conn


def test_the_next_job_reuses_them_and_the_unread_albums(monkeypatch):
    conn = _db()
    first_unread, again_unread = set(), set()
    first = ac.shared_album_signatures(conn, unread=first_unread, now=1000.0, reuse_s=3600)
    conn.execute("UPDATE lib2_tracks SET title='changed' WHERE id=10")
    calls = []
    real = ac.album_signatures
    monkeypatch.setattr(ac, "album_signatures", lambda *a, **k: calls.append(1) or real(*a, **k))
    again = ac.shared_album_signatures(conn, unread=again_unread, now=2000.0, reuse_s=3600)
    assert again == first and not calls
    assert first_unread == again_unread == {2}


def test_after_the_window_they_are_computed_again():
    conn = _db()
    first = ac.shared_album_signatures(conn, now=1000.0, reuse_s=3600)
    conn.execute("UPDATE lib2_tracks SET title='changed' WHERE id=10")
    later = ac.shared_album_signatures(conn, now=1000.0 + 3601, reuse_s=3600)
    assert later[1] != first[1] and later[2] == first[2]


def test_no_reuse_when_switched_off():
    conn = _db()
    first = ac.shared_album_signatures(conn, now=1000.0, reuse_s=0)
    conn.execute("UPDATE lib2_tracks SET title='changed' WHERE id=10")
    assert ac.shared_album_signatures(conn, now=1001.0, reuse_s=0)[1] != first[1]


def test_a_cache_with_rows_missing_is_not_trusted():
    conn = _db()
    first = ac.shared_album_signatures(conn, now=1000.0, reuse_s=3600)
    conn.execute("DELETE FROM lib2_album_signature_cache WHERE album_id=2")
    conn.execute("UPDATE lib2_tracks SET title='changed' WHERE id=10")
    again = ac.shared_album_signatures(conn, now=1001.0, reuse_s=3600)
    assert again[1] != first[1] and set(again) == {1, 2}


def test_a_job_verdict_in_the_tags_does_not_change_the_album():
    conn = _db()
    before = ac.album_signatures(conn)
    conn.execute("""UPDATE lib2_track_files SET tags_json='{"t":1,"_validation":{"checked_at":"2026-12-10T13:43:48","checks":[]}}' WHERE id=100""")
    after = ac.album_signatures(conn)
    assert after[1] == before[1]
    conn.execute("""UPDATE lib2_track_files SET tags_json='{"t":2,"_validation":{"checked_at":"x"}}' WHERE id=100""")
    assert ac.album_signatures(conn)[1] != before[1]  # a real tag change still counts


def test_a_set_kept_by_an_older_version_is_not_reused():
    conn = _db()
    conn.execute("CREATE TABLE lib2_album_signature_sets (kind INTEGER PRIMARY KEY, computed_at REAL NOT NULL, albums INTEGER NOT NULL)")
    conn.execute("CREATE TABLE lib2_album_signature_cache (kind INTEGER NOT NULL, album_id INTEGER NOT NULL, signature BLOB NOT NULL, unread INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (kind, album_id)) WITHOUT ROWID")
    conn.execute("INSERT INTO lib2_album_signature_sets VALUES (0, 1000.0, 2)")
    conn.executemany("INSERT INTO lib2_album_signature_cache VALUES (0, ?, ?, 0)", [(1, b"old"), (2, b"old")])
    got = ac.shared_album_signatures(conn, now=1001.0, reuse_s=3600)
    assert got[1] != b"old"
    assert conn.execute("SELECT COUNT(*) FROM lib2_album_signature_cache WHERE kind<10").fetchone()[0] == 0


def test_remembering_empty_lookups_does_not_restart_a_whole_pass():
    from core.library2 import album_changes as ac

    class Cfg:
        def __init__(self, s):
            self.s = s

        def get(self, key, default=None):
            return self.s

    seen = []
    orig = ac.AlbumChanges
    try:
        ac.AlbumChanges = lambda db, job, settings, **k: seen.append(ac.settings_key(settings))
        ac.changes_for_run(None, Cfg({}), 'missing_cover_art')
        ac.changes_for_run(None, Cfg({'remember_empty_lookups': True, 'recheck_after_days': 7}),
                           'missing_cover_art')
    finally:
        ac.AlbumChanges = orig
    assert seen[0] == seen[1] == '{}'
