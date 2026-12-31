"""#1721 (kevin2xk): on a real database, what the card and the detail modal say
about where a mirrored playlist's tracks stand.

- the card's wishlisted count asked only for the playlist's own id, but sync
  files a deezer-identified track under the deezer id, so it read 0.
- the card's "need a match" count is what the wing it pool lists for it.
- the detail endpoint stamps each track with its status, plus the totals.
"""

from __future__ import annotations

import json
import random

from api.mirrored_playlists import _stamp_track_statuses
from database.music_database import MusicDatabase

STUB = {"discovered": True, "provider": "wing_it_fallback", "wing_it_fallback": True,
        "matched_data": {"id": "wing_it_ab12cd34", "name": "x"}}


def _db(tmp_path):
    return MusicDatabase(database_path=str(tmp_path / "m.db"))


def _playlist(db, profile_id=1, source_id="pl1"):
    with db._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO mirrored_playlists (source, source_playlist_id, name, profile_id) VALUES (?,?,?,?)",
            ("spotify_public", source_id, "Reading Soundtrack", profile_id))
        conn.commit()
        return cur.lastrowid


def _track(db, pid, pos, sid, extra):
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO mirrored_playlist_tracks (playlist_id, position, track_name, artist_name, "
            "source_track_id, extra_data) VALUES (?,?,?,?,?,?)",
            (pid, pos, f"Track {pos}", "Artist", sid, json.dumps(extra) if extra is not None else None))
        conn.commit()


def _wish(db, track_id, profile_id=1):
    with db._get_connection() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(wishlist_tracks)")}
        if "profile_id" in cols:
            conn.execute("INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, profile_id) VALUES (?,?,?)",
                         (track_id, "{}", profile_id))
        else:
            conn.execute("INSERT INTO wishlist_tracks (spotify_track_id, spotify_data) VALUES (?,?)",
                         (track_id, "{}"))
        conn.commit()


def _seed(db):
    pid = _playlist(db)
    _track(db, pid, 1, "sp1", {"discovered": True, "matched_data": {"id": "dz1"},
                               "in_library": True, "library_checked_at": 1})
    # wishlisted under the deezer id sync filed it under, not the spotify id
    _track(db, pid, 2, "sp2", {"discovered": True, "matched_data": {"id": "dz2"},
                               "in_library": False, "library_checked_at": 1})
    _track(db, pid, 3, "sp3", {**STUB, "in_library": False, "library_checked_at": 1})
    _track(db, pid, 4, "sp4", {"discovered": True, "matched_data": {"id": "dz4"},
                               "in_library": False, "library_checked_at": 1})
    _track(db, pid, 5, "sp5", None)
    _wish(db, "dz2")
    return pid


def test_card_counts_find_the_deezer_filed_wishlist_row_and_the_guesses(tmp_path):
    db = _db(tmp_path)
    pid = _seed(db)
    counts = db.get_all_mirrored_playlist_status_counts(profile_id=1)[pid]
    assert counts["wishlisted"] == 1
    assert counts["needs_match"] == 1
    assert counts["needs_match"] == db.get_wing_it_pool_stats(playlist_id=pid)["wing_it"]
    assert db.get_mirrored_playlist_status_counts(pid)["wishlisted"] == 1


def test_a_playlist_with_nothing_to_fix_counts_zero(tmp_path):
    db = _db(tmp_path)
    pid = _playlist(db)
    _track(db, pid, 1, "sp1", {"discovered": True, "matched_data": {"id": "dz1"}})
    counts = db.get_all_mirrored_playlist_status_counts(profile_id=1)[pid]
    assert counts["needs_match"] == 0 and counts["wishlisted"] == 0


def test_detail_stamps_every_track_and_the_totals(tmp_path):
    db = _db(tmp_path)
    pid = _seed(db)
    playlist = db.get_mirrored_playlist(pid)
    playlist["tracks"] = db.get_mirrored_playlist_tracks(pid)
    _stamp_track_statuses(db, playlist)

    assert [t["status"] for t in playlist["tracks"]] == [
        "in_library", "wishlisted", "needs_match", "missing", "unchecked"]
    assert playlist["status_counts"] == {"in_library": 1, "apart": 0, "wishlisted": 1, "needs_match": 1,
                                         "missing": 1, "unchecked": 1}


def test_another_profiles_wishlist_does_not_count(tmp_path):
    db = _db(tmp_path)
    with db._get_connection() as conn:
        has_profile = "profile_id" in {r[1] for r in conn.execute("PRAGMA table_info(wishlist_tracks)")}
    assert has_profile
    pid = _playlist(db)
    _track(db, pid, 1, 'spX', {'discovered': True, 'matched_data': {'id': 'dzX'}})
    _wish(db, "dzX", profile_id=2)
    assert db.get_all_mirrored_playlist_status_counts(profile_id=1)[pid]['wishlisted'] == 0
    assert db.get_mirrored_playlist_status_counts(pid)['wishlisted'] == 0
    assert db.get_wishlisted_ids(["dzX"], profile_id=1) == set()
    assert db.get_wishlisted_ids(["dzX"], profile_id=2) == {"dzX"}
    assert db.get_wishlisted_ids([]) == set()


def test_composite_release_wishlist_keys_match_mirror_counts_and_detail(tmp_path):
    """allow_duplicate_tracks (on by default) stores rows as <track_id>::<album_id>.
    Both the card counts and the detail modal must recognise them as wishlisted
    without false-matching sibling prefixes or other profiles."""
    db = _db(tmp_path)
    pid = _playlist(db)
    # reported shape: Spotify track wishlisted under <sp_id>::<album_id>
    _track(db, pid, 1, "3DLFA7givSJaZW4Y1RknHK",
           {"discovered": True, "matched_data": {"id": "3DLFA7givSJaZW4Y1RknHK", "album": {"id": "6vF06pQIoQkel9nEQUV8lq"}},
            "in_library": False, "library_checked_at": 1})
    # hostile shape: Deezer numeric matched_data.id stored as JSON int, composite key in wishlist
    _track(db, pid, 2, "sp_dz",
           {"discovered": True, "matched_data": {"id": 2536320111, "album": {"id": 510870091}},
            "in_library": False, "library_checked_at": 1})
    # hostile shape: source_track_id with underscore must not wildcard-match another id
    _track(db, pid, 3, "sp_wild",
           {"discovered": True, "matched_data": {"id": "dz_wild"},
            "in_library": False, "library_checked_at": 1})
    # hostile shape: prefix sibling in wishlist must not match shorter id
    _track(db, pid, 4, "abc",
           {"discovered": True, "matched_data": {"id": "abc"},
            "in_library": False, "library_checked_at": 1})

    _wish(db, "3DLFA7givSJaZW4Y1RknHK::6vF06pQIoQkel9nEQUV8lq")
    _wish(db, "2536320111::510870091")
    _wish(db, "spXwild::alb1")
    _wish(db, "abcd::alb1")
    _wish(db, "abc:single_colon")

    counts_batch = db.get_all_mirrored_playlist_status_counts(profile_id=1)[pid]
    counts_one = db.get_mirrored_playlist_status_counts(pid)
    assert counts_batch["wishlisted"] == 2
    assert counts_one["wishlisted"] == 2

    playlist = db.get_mirrored_playlist(pid)
    playlist["tracks"] = db.get_mirrored_playlist_tracks(pid)
    _stamp_track_statuses(db, playlist)
    assert [t["status"] for t in playlist["tracks"]] == [
        "wishlisted", "wishlisted", "missing", "missing",
    ]
    assert playlist["status_counts"]["wishlisted"] == 2
    assert playlist["status_counts"]["missing"] == 2

    # exact composite lookup stays album-specific, bare lookup matches any release
    assert db.get_wishlisted_ids(["2536320111"], profile_id=1) == {"2536320111"}
    assert db.get_wishlisted_ids(["2536320111::510870091"], profile_id=1) == {"2536320111::510870091"}
    assert db.get_wishlisted_ids(["2536320111::other_alb"], profile_id=1) == set()
    assert db.get_wishlisted_ids(["abc", "sp_wild"], profile_id=1) == set()
    assert db.get_wishlisted_ids(["2536320111"], profile_id=2) == set()


def test_wishlisted_id_lookup_seeks_the_index_never_scans(tmp_path):
    """follow-up to #2788: the bare-or-composite lookup must stay an index seek
    per asked id. folding the stored key into a bare id in sql read every
    wishlist row (a SCAN with no profile, the whole profile with one)."""
    db = _db(tmp_path)
    for n in range(300):
        _wish(db, f"id{n}::alb{n}", profile_id=1 + n % 3)
    _wish(db, "dz2::alb9")
    _wish(db, "plain")
    with db._get_connection() as conn:
        conn.execute("ANALYZE")
        conn.commit()
    seen = []
    original = db._get_connection

    def traced():
        conn = original()
        conn.set_trace_callback(seen.append)
        return conn

    db._get_connection = traced
    assert db.get_wishlisted_ids(["dz2", "plain", "nope"]) == {"dz2", "plain"}
    assert db.get_wishlisted_ids(["dz2", "plain"], profile_id=1) == {"dz2", "plain"}
    db._get_connection = original
    lookups = [sql for sql in seen if "FROM json_each" in sql and "wishlist_tracks" in sql]
    assert len(lookups) == 2
    with original() as conn:
        for sql in lookups:
            plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql)]
            assert not any(step.startswith("SCAN wt") for step in plan), plan
            assert any("spotify_track_id" in step for step in plan), plan


def test_the_list_counts_the_wishlist_the_way_one_playlist_does(tmp_path):
    """the list starts from the wishlist, one playlist from its songs."""
    rng, db = random.Random(7), _db(tmp_path)
    keys = ["a", "a::al1", "ab", "a::al1::x", "9", "9::al2", "wing_it_1", "x%_", "::al3", "É::b"]
    for key in keys:
        if rng.random() < 0.7:
            _wish(db, key)
    _wish(db, "only-theirs", profile_id=2)
    ids = [*keys, "al1", "a::", "b", "", None, "only-theirs", 9, "é"]
    playlists = [_playlist(db, source_id=f"pl{n}") for n in range(12)]
    for pid in playlists:
        for pos in range(12):
            _track(db, pid, pos, rng.choice(ids), rng.choice([
                None, {}, {"matched_data": None}, {"matched_data": {"id": rng.choice(ids)}}]))
    with db._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlist_tracks SET extra_data='{not json' WHERE id % 11 = 0")
        conn.commit()

    listed = db.get_all_mirrored_playlist_status_counts(1)

    each = {pid: db.get_mirrored_playlist_status_counts(pid)["wishlisted"] for pid in playlists}
    assert {pid: listed[pid]["wishlisted"] for pid in playlists} == each
    assert sum(each.values()) > 20
