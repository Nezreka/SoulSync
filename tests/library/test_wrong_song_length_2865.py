"""#2865: "Wrong song" left the wrong file's length on the track, so every
right copy after it was rejected as truncated and its source blocked for good.

- a wish keeps its own length on the track it creates, so the first file in
  can't become the length every later copy is judged by
- a review reject clears a length the track took from the rejected file
- approving a copy lets back in the copies of that song blocked only for a
  doubt (shorter than expected, AcoustID couldn't confirm; #2848 too)
"""

from __future__ import annotations

import pytest

from database.music_database import MusicDatabase


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def heart(duration_ms=257000):
    # the shape a music-app heart wishes with (_promote_otf)
    return {"id": "140342033", "provider": "deezer", "source": "deezer",
            "name": "Monster", "artists": [{"name": "STARSET"}],
            "duration_ms": duration_ms, "track_number": None, "disc_number": None,
            "album": {"name": "Vessels", "artists": [{"name": "STARSET"}], "images": [],
                      "release_date": "2017"}}


def track_row(db):
    with db._get_connection() as conn:
        return conn.execute("SELECT id, duration FROM lib2_tracks WHERE title='Monster'").fetchone()


def add_file(db, track_id, path):
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?,?,1)", (track_id, path))
        conn.commit()


def set_length(db, track_id, ms):
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET duration=? WHERE id=?", (ms, track_id))
        conn.commit()


def test_a_wish_keeps_its_own_length_on_the_track_it_creates(db):
    assert db.add_to_wishlist(heart(), source_type="music_app")
    assert track_row(db)[1] == 257000


def test_a_wish_without_a_length_leaves_it_empty(db):
    assert db.add_to_wishlist(heart(duration_ms=None), source_type="music_app")
    assert not track_row(db)[1]


def test_a_wish_never_overwrites_a_length_the_track_has(db):
    assert db.add_to_wishlist(heart(), source_type="music_app")
    tid = track_row(db)[0]
    set_length(db, tid, 256320)
    assert db.add_to_wishlist(heart(duration_ms=300000), source_type="music_app") is not None
    assert track_row(db)[1] == 256320


def test_rejecting_the_file_a_length_came_from_clears_it(db, tmp_path):
    assert db.add_to_wishlist(heart(duration_ms=None), source_type="music_app")
    tid = track_row(db)[0]
    live = str(tmp_path / "live.flac")
    add_file(db, tid, live)
    set_length(db, tid, 264320)          # #2465 filled it from the live take
    assert db.delete_track_by_file_path(live, forget_length_ms=264100) == 1
    assert track_row(db)[1] is None


def test_a_length_that_is_not_the_files_stays(db, tmp_path):
    assert db.add_to_wishlist(heart(), source_type="music_app")
    tid = track_row(db)[0]
    live = str(tmp_path / "live.flac")
    add_file(db, tid, live)
    assert db.delete_track_by_file_path(live, forget_length_ms=264320) == 1
    assert track_row(db)[1] == 257000


def test_a_length_stays_while_another_live_file_has_it(db, tmp_path):
    assert db.add_to_wishlist(heart(duration_ms=None), source_type="music_app")
    tid = track_row(db)[0]
    add_file(db, tid, str(tmp_path / "a.flac"))
    add_file(db, tid, str(tmp_path / "b.flac"))
    set_length(db, tid, 264320)
    db.delete_track_by_file_path(str(tmp_path / "a.flac"), forget_length_ms=264320)
    assert track_row(db)[1] == 264320


def test_a_plain_delete_never_touches_the_length(db, tmp_path):
    assert db.add_to_wishlist(heart(duration_ms=None), source_type="music_app")
    tid = track_row(db)[0]
    add_file(db, tid, str(tmp_path / "a.flac"))
    set_length(db, tid, 264320)
    db.delete_track_by_file_path(str(tmp_path / "a.flac"))
    assert track_row(db)[1] == 264320


def blocks(db):
    with db._get_connection() as conn:
        return sorted((r[0], r[1]) for r in conn.execute(
            "SELECT username, trigger FROM quarantine_source_blocks"))


def test_approving_a_copy_lets_back_in_the_copies_blocked_for_a_doubt(db):
    db.add_quarantine_source_block("u1", "13 Monster.flac", "integrity", "STARSET", "Monster")
    db.add_quarantine_source_block("u2", "Monster.flac", "acoustid_unverified", "Starset", "monster ")
    db.add_quarantine_source_block("u3", "Monster (Live).flac", "acoustid", "STARSET", "Monster")
    db.add_quarantine_source_block("u4", "Monster.mp3", "quality", "STARSET", "Monster")
    db.add_quarantine_source_block("u5", "Other.flac", "integrity", "STARSET", "Satellite")
    assert db.lift_soft_quarantine_blocks("STARSET", "Monster") == 2
    # a wrong song and a bad quality stay blocked, and so does another song
    assert blocks(db) == [("u3", "acoustid"), ("u4", "quality"), ("u5", "integrity")]


def test_lifting_needs_both_names(db):
    db.add_quarantine_source_block("u1", "a.flac", "integrity", "", "")
    assert db.lift_soft_quarantine_blocks("", "") == 0
    assert db.lift_soft_quarantine_blocks("STARSET", "") == 0
    assert len(blocks(db)) == 1
