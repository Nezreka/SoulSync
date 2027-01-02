"""shuffle my library for a profile: only songs it may play. a kids profile's
library shuffle handed it a song on an explicit album, the stream refused
it (403) and the app's queue stopped dead"""

import random

import pytest

from core.player import playlists as P
from core.subsonic import library as L


@pytest.fixture
def mdb(tmp_path, monkeypatch):
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    d = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: d)
    invalidate_library_scope_cache()
    L.forget_snapshots()
    yield d
    L.forget_snapshots()
    invalidate_library_scope_cache()


def _x(db, sql, params=()):
    with db._get_connection() as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid


@pytest.fixture
def lib(mdb):
    ar = _x(mdb, "INSERT INTO lib2_artists (name) VALUES ('St. Lucia')")
    clean = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title, explicit) VALUES (?, 'Utopia I', 0)", (ar,))
    dirty = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title, explicit) VALUES (?, 'Utopia (Deluxe)', 1)", (ar,))
    out = {"clean": [], "dirty": [], "nofile": []}
    for n in range(12):
        # Clean tracks on a clean album AND clean tracks (explicit=0) on an explicit album are playable.
        # Explicit tracks (explicit=1) and untagged tracks (explicit=None) on an explicit album are blocked.
        for key, album, explicit in (
            ("clean", clean, 0),
            ("clean", dirty, 0),
            ("dirty", dirty, None),
            ("dirty", dirty, 1),
            ("dirty", clean, 1),
        ):
            tid = _x(mdb, "INSERT INTO lib2_tracks (album_id, title, track_number, duration, explicit) "
                          "VALUES (?, ?, ?, 1000, ?)", (album, f"{key}{n}{explicit}", n, explicit))
            _x(mdb, "INSERT INTO lib2_track_files (track_id, path, format, is_primary, file_state) "
                    "VALUES (?, ?, 'flac', 1, 'active')", (tid, f"/m/{tid}.flac"))
            out[key].append(tid)
        out["nofile"].append(_x(mdb, "INSERT INTO lib2_tracks (album_id, title, track_number, duration) "
                                     "VALUES (?, ?, 99, 1000)", (clean, f"gone{n}")))
    return out


def _shuffle(mdb, **kw):
    with mdb._get_connection() as conn:
        return P.playable_shuffle(conn, 500, scope="shared", rng=random.Random(4), **kw)


def test_a_profile_that_hides_explicit_gets_no_explicit_song(mdb, lib):
    got = _shuffle(mdb, hide_explicit=True)
    assert got, "the shuffle came back empty"
    # a song flagged explicit, or on an album flagged explicit, never comes back
    assert not set(got) & set(lib["dirty"])
    assert set(got) <= set(lib["clean"])


def test_everyone_else_gets_the_whole_library_but_never_a_song_without_a_file(mdb, lib):
    got = _shuffle(mdb, hide_explicit=False)
    assert set(got) & set(lib["dirty"])
    assert not set(got) & set(lib["nofile"])


def test_the_count_is_held(mdb, lib):
    with mdb._get_connection() as conn:
        got = P.playable_shuffle(conn, 5, scope="shared", hide_explicit=True, rng=random.Random(1))
    assert len(got) <= 5 and set(got) <= set(lib["clean"])
