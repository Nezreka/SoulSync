"""'shuffle my library' (the app's home screen widget): songs from all over
the library in a random order, read by primary key so a 300k-track library
answers at once. only songs with a live file here; never one twice."""

from __future__ import annotations

import random

from core.library2.queries import shuffle_song_ids, song_rows
from core.library2.schema import ensure_library_v2_schema
from tests import lib2_seed


def _library(tmp_path, owned=60, missing=20):
    c = lib2_seed.row_conn(str(tmp_path / "shuffle.db"))
    ensure_library_v2_schema(c)
    have = [lib2_seed.track(c, f"Artist {i % 7}", f"Album {i % 9}", f"Song {i}", owned=True)
            for i in range(owned)]
    gone = [lib2_seed.track(c, "Nobody", "Wishlist", f"Wanted {i}", owned=False) for i in range(missing)]
    return c, set(have), set(gone)


def test_only_owned_songs_never_twice(tmp_path):
    c, have, gone = _library(tmp_path)
    ids = shuffle_song_ids(c, count=40, rng=random.Random(1))
    assert len(ids) == 40 and len(set(ids)) == 40
    assert set(ids) <= have and not set(ids) & gone


def test_spread_across_the_library_and_random(tmp_path):
    c, have, _ = _library(tmp_path)
    a = shuffle_song_ids(c, count=30, rng=random.Random(1))
    b = shuffle_song_ids(c, count=30, rng=random.Random(2))
    assert a != b
    # not just the low ids: picks reach the top of the id range too
    assert max(a) > sorted(have)[len(have) // 2]


def test_a_small_library_gives_what_it_has(tmp_path):
    c, have, _ = _library(tmp_path, owned=5, missing=0)
    ids = shuffle_song_ids(c, count=150, rng=random.Random(3))
    assert set(ids) == have


def test_rows_come_back_in_the_shuffled_order(tmp_path):
    c, _, _ = _library(tmp_path)
    ids = shuffle_song_ids(c, count=10, rng=random.Random(4))
    rows = song_rows(c, ids)
    assert [r["track_id"] for r in rows] == ids


def test_an_empty_library(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "empty.db"))
    ensure_library_v2_schema(c)
    assert shuffle_song_ids(c, count=10) == []


def test_a_seed_gives_the_same_songs_all_day(tmp_path):
    c, have, gone = _library(tmp_path)
    a = shuffle_song_ids(c, count=20, seed="music|Mon Dec 21 2026")
    assert a == shuffle_song_ids(c, count=20, seed="music|Mon Dec 21 2026")
    assert len(set(a)) == 20 and set(a) <= have
    assert a != shuffle_song_ids(c, count=20, seed="music|Tue Dec 22 2026")


def test_a_song_that_arrives_moves_only_itself(tmp_path):
    # the guide is built again many times a day: a download in between must not
    # change what the music channel has been airing
    c, _, _ = _library(tmp_path)
    before = shuffle_song_ids(c, count=20, seed="music|Mon Dec 21 2026")
    new = lib2_seed.track(c, "Late", "Arrival", "New song", owned=True)
    after = shuffle_song_ids(c, count=20, seed="music|Mon Dec 21 2026")
    assert [i for i in after if i != new] == before[:len(after) - (new in after)]


def test_guide_rows_match_full_rows_without_copy_counts(tmp_path):
    from core.library2.queries import guide_song_rows
    from core.player.guide.assembly import music_pool_tracks
    c, have, _ = _library(tmp_path)
    try:
        c.execute("UPDATE lib2_tracks SET track_artist='Guest' WHERE id % 2 = 1")
        assert guide_song_rows(c, []) == []
        for seed in ("today", "tomorrow"):
            ids = shuffle_song_ids(c, count=30, seed=seed)
            assert set(ids) <= have
            expected = music_pool_tracks(song_rows(c, ids))
            seen = []
            c.set_trace_callback(seen.append)
            rows = guide_song_rows(c, ids)
            c.set_trace_callback(None)
            assert music_pool_tracks(rows) == expected
            assert len(seen) == 1 and "lib2_track_files" not in seen[0]
            assert set(rows[0]) == {"id", "title", "artist_name", "duration", "album_id"}
    finally:
        c.close()
