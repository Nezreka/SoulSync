"""smart playlists: rules over the library that keep a playlist filled. every
rule is asked of a small library where the right answer is known by name."""

import json
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from core.analysis import sonic
from core.library2 import song_facts, song_search
from core.playlists import smart as S
from core.playlists import smart_rules as R
from core.playlists import user_playlists as up
from database.music_database import MusicDatabase

NOW = datetime.now(timezone.utc)
# id: title, artist, album, year, genres, format, bitrate, minutes, added days ago, bpm, key, explicit
SONGS = {
    1: ("Enter Sandman", "Metallica", "Black Album", 1991, ["Heavy Metal"], "flac", 900, 5.5, 400, 123.0, "9A", 0),
    2: ("Freya", "The Sword", "Age of Winters", 2006, ["Doom Metal"], "mp3", 320, 4.6, 10, 140.0, "8A", 0),
    3: ("Teardrop", "Massive Attack", "Mezzanine", 1998, ["Trip Hop"], "flac", 850, 5.5, 200, 77.5, "9A", 0),
    4: ("Angel", "Massive Attack", "Mezzanine", 1998, ["Trip Hop"], "flac", 860, 6.3, 200, 78.0, "10A", 0),
    5: ("Loser", "Beck", "Mellow Gold", 1994, ["Alternative Rock", "Hip Hop"], "mp3", 192, 3.9, 5, 85.0, None, 1),
    6: ("Björk Song", "Björk", "Debut", 1993, [], "opus", 128, 4.0, 90, None, None, 0),
    7: ("Teardrop (Remastered 2019)", "Massive Attack", "Collected", 2006, ["Trip Hop"], "flac", 990, 5.5, 3, 77.5, "9A", 0),
    8: ("Not Here", "Beck", "Mellow Gold", 1994, ["Alternative Rock"], None, None, 3.0, 1, None, None, 0),
}


def _stamp(days):
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture(autouse=True)
def no_threads(monkeypatch):
    monkeypatch.setattr(song_facts, "BACKGROUND", False)
    monkeypatch.setattr(S, "BACKGROUND", False)


@pytest.fixture()
def mdb(tmp_path):
    return _library(tmp_path)


@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    """one library for the tests that only read it"""
    return _library(tmp_path_factory.mktemp("shelf"))


def _library(folder):
    db = MusicDatabase(database_path=str(folder / "music.db"))
    from core.analysis.sonic import ensure_tables
    ensure_tables(db)
    artists, albums = {}, {}
    with db._get_connection() as conn:
        for tid, (title, artist, album, year, genres, fmt, rate, minutes, ago, bpm, key, bad) in SONGS.items():
            if artist not in artists:
                from core.text.normalize import artist_name_key
                artists[artist] = len(artists) + 1
                conn.execute("INSERT INTO lib2_artists (id, name, name_key, genres) VALUES (?,?,?,?)",
                             (artists[artist], artist, artist_name_key(artist),
                              json.dumps(["Art Pop"] if artist == "Björk" else [])))
            if album not in albums:
                albums[album] = len(albums) + 1
                conn.execute("INSERT INTO lib2_albums (id, title, primary_artist_id, year, genres, label) "
                             "VALUES (?,?,?,?,?,?)", (albums[album], album, artists[artist], year, json.dumps(genres),
                                                      "Virgin" if artist == "Massive Attack" else None))
            conn.execute("INSERT INTO lib2_tracks (id, title, album_id, duration, explicit, added_at, bpm) "
                         "VALUES (?,?,?,?,?,?,?)",
                         (tid, title, albums[album], int(minutes * 60000), bad, _stamp(ago), None))
            conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id) VALUES (?,?)", (tid, artists[artist]))
            if fmt:
                conn.execute("INSERT INTO lib2_track_files (track_id, path, format, bitrate, is_primary, file_state, "
                             "added_at) VALUES (?,?,?,?,1,'active',?)",
                             (tid, f"/m/{tid}.{fmt}", fmt.upper(), rate, _stamp(ago)))
            if bpm:
                conn.execute("INSERT INTO lib2_music_analysis (track_id, bpm, camelot, analyzed_at) VALUES (?,?,?,0)",
                             (tid, bpm, key))
        # Freya is a guest spot for Metallica too
        conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id, role) VALUES (2, 1, 'featured')")
        conn.commit()
    return db


def _play(db, tid, days_ago, times=1, profile_id=1):
    with db._get_connection() as conn:
        for n in range(times):
            conn.execute("INSERT INTO listening_history (track_id, title, artist, played_at, server_source, "
                         "profile_id, lib2_track_id) VALUES (?,?,?,?,'test',?,?)",
                         (f"t{tid}", SONGS[tid][0], SONGS[tid][1],
                          (NOW - timedelta(days=days_ago, minutes=n)).strftime("%Y-%m-%d %H:%M:%S"), profile_id, tid))
        conn.commit()


def _ids(db, *rules, match="all", profile_id=1, **more):
    spec = R.clean({"match": match, "rules": list(rules), "sort": "title", **more})
    return {t["lib2_track_id"] for t in S.fill(db, spec, profile_id)["tracks"]}


def rule(field, op, value=None):
    return {"field": field, "op": op, "value": value}


# 7 is 3 again (a remaster) and 8 has no file: neither is ever a second song
EVERY = {1, 2, 3, 4, 5, 6}


@pytest.mark.parametrize("asked, want", [
    (rule("genre", "is", ["metal"]), {1, 2}),                        # whole words, any sub-genre
    (rule("genre", "is", ["Trip Hop", "doom metal"]), {2, 3, 4}),    # any of them
    (rule("genre", "is", ["art pop"]), {6}),                         # the album says nothing: the artist's
    (rule("genre", "is_not", ["metal"]), {3, 4, 5, 6}),
    (rule("genre", "is", ["hop"]), {3, 4, 5}),
    (rule("genre", "is", ["tal"]), set()),                           # not part of a word
    (rule("artist", "is", ["massive attack"]), {3, 4}),
    (rule("artist", "is", ["Metallica"]), {1, 2}),                   # and the song it guests on
    (rule("artist", "is_not", ["Metallica", "Beck"]), {3, 4, 6}),
    (rule("artist", "has", ["bjork"]), {6}),
    (rule("album", "is", ["mezzanine"]), {3, 4}),
    (rule("album", "has_not", ["mezz"]), {1, 2, 5, 6, 7}),           # the remaster is on another album
    (rule("title", "has", ["tear"]), {3}),
    (rule("title", "has", ["bjork"]), {6}),
    (rule("title", "starts", ["an", "lo"]), {4, 5}),
    (rule("title", "is", ["angel"]), {4}),
    (rule("title", "has_not", ["teardrop"]), EVERY - {3}),
    (rule("title", "has", ["100%"]), set()),                         # a typed % is a letter
    (rule("label", "is", ["virgin"]), {3, 4}),
    (rule("label", "is_not", ["virgin"]), {1, 2, 5, 6}),             # no label known isn't Virgin
    (rule("year", "between", [1990, 1994]), {1, 5, 6}),
    (rule("year", "between", [1994, 1990]), {1, 5, 6}),
    (rule("year", "at_least", 2000), {2, 7}),
    (rule("year", "is", 1998), {3, 4}),
    (rule("added", "within", 30), {2, 5, 7}),
    (rule("added", "not_within", 30), {1, 3, 4, 6}),
    (rule("length", "at_least", 5.5), {1, 3, 4}),
    (rule("length", "at_most", 4), {5, 6}),
    (rule("bpm", "between", [77, 78]), {3, 4}),
    (rule("bpm", "is", 77), {3}),                                    # 77.5 reads as 77
    (rule("bpm", "at_least", 1), {1, 2, 3, 4, 5}),                   # unknown is never a number
    (rule("key", "is", ["9a"]), {1, 3}),
    (rule("key", "is_not", ["9A"]), {2, 4, 5, 6}),
    (rule("format", "is", ["FLAC"]), {1, 3, 4}),
    (rule("format", "is_not", ["flac", "mp3"]), {6}),
    (rule("lossless", "is", True), {1, 3, 4}),
    (rule("lossless", "is", False), {2, 5, 6}),
    (rule("bitrate", "at_most", 192), {5, 6}),
    (rule("explicit", "is", False), EVERY - {5}),
])
def test_each_rule_finds_its_songs(shelf, asked, want):
    got = _ids(shelf, asked)
    # one of the two Teardrops, whichever the order brings first
    assert {3 if t == 7 and 7 not in want else t for t in got} == want


def test_what_was_played_is_the_owners_plays(mdb):
    _play(mdb, 1, 2, times=5)
    _play(mdb, 3, 100, times=2)
    assert _ids(mdb, rule("plays", "at_least", 2)) == {1, 3}
    assert _ids(mdb, rule("plays", "at_least", 3)) == {1}
    assert _ids(mdb, rule("plays", "is", 2)) == {3}
    assert _ids(mdb, rule("plays", "between", [1, 4])) == {3}
    # never played is played at most 0 times, and it has no row to count
    assert _ids(mdb, rule("plays", "at_most", 0)) == {2, 4, 5, 6}
    assert _ids(mdb, rule("last_played", "never")) == {2, 4, 5, 6}
    assert _ids(mdb, rule("last_played", "within", 30)) == {1}
    assert _ids(mdb, rule("last_played", "not_within", 30)) - {7} == {2, 3, 4, 5, 6}
    day = (NOW - timedelta(days=50)).strftime("%Y-%m-%d")
    assert _ids(mdb, rule("last_played", "before", day)) == {3}
    assert _ids(mdb, rule("last_played", "after", day)) == {1}
    # plays of an artist reach the songs of theirs nobody played
    assert _ids(mdb, rule("artist_plays", "at_least", 2)) == {1, 3, 4}
    assert _ids(mdb, rule("artist_plays", "at_most", 0)) == {2, 5, 6}


def test_a_song_played_from_another_copy_isnt_unplayed(mdb):
    trip = rule("genre", "is", ["trip hop"])
    _play(mdb, 3, 5)                                          # the album's Teardrop, not the best of's
    assert _ids(mdb, trip, rule("last_played", "never")) == {4}
    assert _ids(mdb, trip, rule("plays", "at_most", 0)) == {4}
    assert _ids(mdb, trip, rule("last_played", "not_within", 30)) == {4}
    assert _ids(mdb, trip, rule("last_played", "not_within", 2)) == {3, 4} or \
        _ids(mdb, trip, rule("last_played", "not_within", 2)) == {7, 4}


def test_ratings_likes_and_playlists(mdb):
    with mdb._get_connection() as conn:
        for tid, half in ((1, 9), (3, 6)):
            conn.execute("INSERT INTO subsonic_ratings (profile_id, kind, item_id, rating, rating10) "
                         "VALUES (1, 'song', ?, ?, ?)", (tid, half // 2, half))
        conn.commit()
    assert _ids(mdb, rule("rating", "at_least", 4.5)) == {1}
    assert _ids(mdb, rule("rating", "between", [3, 4])) == {3}
    assert _ids(mdb, rule("rating", "at_most", 0)) - {7} == {2, 4, 5, 6}
    liked = up.liked_playlist(mdb, 1, create=True)
    up._write(mdb, liked, [{"track_name": "Angel", "artist_name": "Massive Attack"}])
    assert _ids(mdb, rule("liked", "is", True)) == {4}
    assert _ids(mdb, rule("liked", "is", False)) - {7} == {1, 2, 3, 5, 6}
    pid = up.create_playlist(mdb, 1, "Party")
    up._write(mdb, mdb.get_mirrored_playlist(pid), [{"track_name": "Loser", "artist_name": "Beck"}])
    assert _ids(mdb, rule("playlist", "in", [pid])) == {5}
    assert _ids(mdb, rule("playlist", "not_in", pid)) - {7} == {1, 2, 3, 4, 6}
    # the best of's Teardrop isn't a way round it
    up._write(mdb, mdb.get_mirrored_playlist(pid), [{"track_name": "Teardrop", "artist_name": "Massive Attack"}])
    assert _ids(mdb, rule("playlist", "not_in", pid)) == {1, 2, 4, 5, 6}


def test_groups_all_and_any(shelf):
    nineties = rule("year", "between", [1990, 1999])
    either = {"match": "any", "rules": [rule("genre", "is", ["metal"]), rule("genre", "is", ["rock"])]}
    assert _ids(shelf, nineties, either) == {1, 5}
    assert _ids(shelf, nineties, rule("genre", "is", ["metal"]), match="any") - {7} == {1, 2, 3, 4, 5, 6}


def test_limits_caps_and_one_of_each_song(shelf):
    spec = R.clean({"rules": [rule("year", "at_least", 1900)], "sort": "added", "limit": 50})
    out = S.fill(shelf, spec, 1)
    # the newest Teardrop is the remaster; the first one stays out
    assert [t["lib2_track_id"] for t in out["tracks"]] == [7, 5, 2, 6, 4, 1]
    assert out["total"] == 7 and out["total_ms"] == sum(int(SONGS[t][7] * 60000) for t in (1, 2, 3, 4, 5, 6, 7))
    spec = R.clean({**spec, "per_artist": 1, "reverse": True, "limit": 3})
    assert [t["lib2_track_id"] for t in S.fill(shelf, spec, 1)["tracks"]] == [1, 3, 6]
    # a live cut is asked for by name, so it is not folded into the studio one
    assert S._version("Angel (Live)") != S._version("Angel")
    assert S._version("Angel (2006 Digital Remaster)") == S._version("Angel - Remastered 2006") == S._version("Angel")


@pytest.fixture(scope="module")
def played(tmp_path_factory):
    db = _library(tmp_path_factory.mktemp("played"))
    _play(db, 1, 2, times=5)
    _play(db, 3, 100, times=2)
    with db._get_connection() as conn:
        conn.execute("INSERT INTO subsonic_ratings (profile_id, kind, item_id, rating, rating10) VALUES (1,'song',5,5,10)")
        conn.commit()
    return db


@pytest.mark.parametrize("sort, reverse, want", [
    ("title", False, [4, 6, 1, 2, 5, 3]), ("title", True, [7, 5, 2, 1, 6, 4]),
    ("artist", False, [5, 6, 3, 4, 1, 2]), ("year", False, [2, 7, 4, 5, 6, 1]),
    ("length", False, [4, 1, 3, 2, 6, 5]), ("bpm", False, [2, 1, 5, 4, 3, 6]), ("bpm", True, [3, 4, 5, 1, 2, 6]),
    ("plays", False, [1, 3, 2, 4, 5, 6]), ("last_played", False, [1, 3, 2, 4, 5, 6]),
    ("rating", False, [5, 1, 2, 3, 4, 6]),
])
def test_what_picks_the_songs(played, sort, reverse, want):
    spec = R.clean({"rules": [rule("year", "at_least", 1900)], "sort": sort, "reverse": reverse})
    got = [t["lib2_track_id"] for t in S.fill(played, spec, 1)["tracks"]]
    assert got == want


def test_a_shuffled_one_only_moves_what_has_to(mdb):
    spec = R.clean({"rules": [rule("year", "at_least", 1900)], "limit": 4, "seed": 3})
    first = [t["lib2_track_id"] for t in S.fill(mdb, spec, 1)["tracks"]]
    assert first == [t["lib2_track_id"] for t in S.fill(mdb, spec, 1)["tracks"]]
    orders = {tuple(t["lib2_track_id"] for t in S.fill(mdb, {**spec, "seed": s}, 1)["tracks"]) for s in range(12)}
    assert len(orders) > 6                                   # shuffle again is another order
    # one of them was played: it leaves, one comes in at the end, the rest stay
    unplayed = R.clean({**spec, "rules": [rule("last_played", "never")]})
    before = [t["lib2_track_id"] for t in S.fill(mdb, unplayed, 1)["tracks"]]
    _play(mdb, before[1], 0)
    after = [t["lib2_track_id"] for t in S.fill(mdb, unplayed, 1)["tracks"]]
    assert after[:3] == [before[0], *before[2:]] and len(after) == 4 and before[1] not in after
    assert len({S._version(SONGS[t][0]) for t in after}) == 4


@pytest.fixture()
def heard(shelf, monkeypatch):
    sound = {1: [1, 0, 0], 2: [0.9, 0.3, 0], 3: [0, 1, 0], 4: [0, 0.95, 0.2], 5: [0.2, 0.7, 0.5]}
    v = np.array(list(sound.values()), np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    n = len(sound)
    idx = sonic.Index(np.array(list(sound)), v, np.full(n, np.nan, np.float32), [None] * n,
                      np.array([hash(SONGS[t][1]) % 1000 for t in sound]), [SONGS[t][0] for t in sound], None)
    monkeypatch.setattr(sonic, "get_index", lambda _db: idx)
    return shelf


def test_songs_that_sound_like_these(heard):
    spec = R.clean({"sounds_like": [3], "limit": 3})
    assert [t["lib2_track_id"] for t in S.fill(heard, spec, 1)["tracks"]] == [3, 4, 5]
    # with rules, only songs that fit them, and the seed too only when it fits
    spec = R.clean({"sounds_like": [3], "rules": [rule("genre", "is", ["metal"])]})
    assert [t["lib2_track_id"] for t in S.fill(heard, spec, 1)["tracks"]] == [2, 1]
    with pytest.raises(R.RuleError, match="hasn't listened"):
        S.fill(heard, R.clean({"sounds_like": [6]}), 1)


@pytest.mark.parametrize("bad, says", [
    ({}, "Add a rule"),
    ({"rules": [rule("nope", "is", 1)]}, "doesn't know"),
    ({"rules": [rule("year", "at_least", "x")]}, "needs a number"),
    ({"rules": [rule("year", "at_least", float("nan"))]}, "between"),
    ({"rules": [rule("rating", "at_least", 6)]}, "between 0 and 5"),
    ({"rules": [rule("year", "has", 1990)]}, "asked that way"),
    ({"rules": [rule("artist", "is", ["", " "])]}, "is empty"),
    ({"rules": [rule("added", "after", "soon")]}, "needs a date"),
    ({"rules": [rule("added", "within", 0)]}, "days"),
    ({"rules": [rule("key", "is", ["13C"])]}, "8A"),
    ({"rules": [rule("playlist", "in", ["x"])]}, "Pick a playlist"),
    ({"rules": [{"rules": [{"rules": [rule("year", "is", 1990)]}]}]}, "another group"),
    ({"rules": [rule("year", "is", 1990)] * 31}, "more than 30"),
])
def test_rules_that_cant_run_say_why(bad, says):
    with pytest.raises(R.RuleError, match=says):
        R.clean(bad)


# ── keeping one ──

def _titles(db, pid):
    return [t["track_name"] for t in db.get_mirrored_playlist_tracks(pid)]


def test_one_fills_itself_and_stays_filled(mdb):
    made = S.create(mdb, 1, "  Unplayed   metal ", {"rules": [rule("genre", "is", ["metal"]), rule("plays", "at_most", 0)],
                                                   "sort": "title"})
    pid = made["playlist_id"]
    playlist = mdb.get_mirrored_playlist(pid)
    assert playlist["name"] == "Unplayed metal" and S.is_smart(playlist) and made["count"] == 2
    assert _titles(mdb, pid) == ["Enter Sandman", "Freya"]
    # each row names its library song, so it plays and syncs without a search
    extra = json.loads(mdb.get_mirrored_playlist_tracks(pid)[0]["extra_data"])
    assert (extra["library_track_id"], extra["library_track_id_kind"]) == (1, "lib2")
    changed = S.get(mdb, pid)["changed_at"]
    assert S.refresh(mdb, playlist) == {"changed": False, "count": 2, "added": 0, "removed": 0}
    assert S.get(mdb, pid)["changed_at"] == changed          # nothing new, nothing written
    _play(mdb, 1, 0)
    assert S.refresh(mdb, playlist) == {"changed": True, "count": 1, "added": 0, "removed": 1}
    _play(mdb, 2, 0)
    # rules nothing fits any more is an empty playlist, not a failed one
    assert S.refresh_all(mdb) == {"checked": 1, "changed": 1, "failed": 0, "waiting": 0}
    assert _titles(mdb, pid) == [] and S.get(mdb, pid)["problem"] is None


def test_turned_off_it_stays_as_it_is(mdb):
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"]), rule("last_played", "never")]})["playlist_id"]
    S.update(mdb, mdb.get_mirrored_playlist(pid), live=False)
    _play(mdb, 1, 0)
    assert S.refresh_all(mdb)["checked"] == 0
    assert S.refresh(mdb, mdb.get_mirrored_playlist(pid))["changed"] is False and len(_titles(mdb, pid)) == 2
    assert S.update(mdb, mdb.get_mirrored_playlist(pid), live=True)["removed"] == 1


def test_new_rules_and_a_new_name(mdb):
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"])]})["playlist_id"]
    out = S.update(mdb, mdb.get_mirrored_playlist(pid), name="Trip", raw={"rules": [rule("genre", "is", ["trip hop"])]})
    assert out["changed"] and mdb.get_mirrored_playlist(pid)["name"] == "Trip"
    assert {t.split(" (")[0] for t in _titles(mdb, pid)} == {"Teardrop", "Angel"}
    with pytest.raises(R.RuleError):
        S.update(mdb, mdb.get_mirrored_playlist(pid), raw={"rules": []})
    assert S.get(mdb, pid)["rules"]["rules"][0]["value"] == ["trip hop"]


def test_a_playlist_it_names_can_go_and_its_songs_stay(mdb):
    party = up.create_playlist(mdb, 1, "Party")
    up._write(mdb, mdb.get_mirrored_playlist(party), [{"track_name": "Loser", "artist_name": "Beck"}])
    pid = S.create(mdb, 1, "Smart", {"rules": [rule("playlist", "in", party)]})["playlist_id"]
    # never from one that fills itself: two of them would chase each other
    with pytest.raises(R.RuleError, match="fills itself"):
        S.create(mdb, 1, "Loop", {"rules": [rule("playlist", "in", pid)]})
    # nor from someone else's
    with pytest.raises(R.RuleError, match="you can open"):
        S.create(mdb, 2, "Theirs", {"rules": [rule("playlist", "in", party)]})
    mdb.delete_mirrored_playlist(party)
    assert "gone" in S.refresh(mdb, mdb.get_mirrored_playlist(pid))["problem"]
    assert _titles(mdb, pid) == ["Loser"] and "gone" in S.get(mdb, pid)["problem"]
    assert S.refresh_all(mdb)["failed"] == 1


def test_its_rules_go_with_it(mdb):
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"])]})["playlist_id"]
    mdb.delete_mirrored_playlist(pid)
    assert S.get(mdb, pid) is None


def test_it_holds_only_what_its_owner_may_see(mdb):
    kid = mdb.create_profile("Kid")
    from core import permission_store as store
    from core import permissions as P
    real = store.context_for
    rock = R.clean({"rules": [rule("genre", "is", ["rock"])]})
    assert [t["lib2_track_id"] for t in S.fill(mdb, rock, 1)["tracks"]] == [5]

    def ctx(db, pid, **perms):
        return P.make_context(pid, perms={**P.admin_map(), "music.hide_explicit": False, **perms}) if pid == kid \
            else real(db, pid)
    for perms, want in (({}, 1), ({"music.hide_explicit": True}, 0), ({"music.access": False}, 0)):
        store.context_for = lambda db, pid, perms=perms: ctx(db, pid, **perms)
        try:
            out, named = S.fill(mdb, rock, kid), S.songs_named(mdb, [5, 999], kid)
        finally:
            store.context_for = real
        # the count tells no more than the songs do
        assert (len(out["tracks"]), out["total"]) == (want, want), perms
        assert [x["id"] for x in named] == [5] * want, perms      # nor does asking for one by its id


# ── the facts under it ──

def test_facts_follow_every_change(mdb):
    lossless = rule("lossless", "is", True)
    assert _ids(mdb, lossless) == {1, 3, 4}
    with mdb._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET format='flac' WHERE track_id=2")            # upgraded
        conn.execute("UPDATE lib2_track_files SET file_state='missing_confirmed' WHERE track_id=1")
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=4")
        conn.execute("INSERT INTO lib2_track_files (track_id, path, format, is_primary, file_state) "
                     "VALUES (8, '/m/8.flac', 'flac', 1, 'active')")
        conn.commit()
    assert _ids(mdb, lossless) == {2, 3, 8}
    with mdb._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET genres='[\"Jazz\"]', year=1960 WHERE title='Mezzanine'")
        conn.execute("UPDATE lib2_artists SET genres='[\"Jazz\"]' WHERE name='Björk'")
        conn.execute("UPDATE lib2_music_analysis SET bpm=99 WHERE track_id=2")
        conn.execute("INSERT INTO lib2_music_analysis (track_id, bpm, analyzed_at) VALUES (6, 99, 0)")
        conn.execute("UPDATE lib2_tracks SET explicit=1 WHERE id=6")
        conn.commit()
    assert _ids(mdb, rule("genre", "is", ["jazz"])) == {3, 6}
    assert _ids(mdb, rule("year", "at_most", 1960)) == {3}
    assert _ids(mdb, rule("bpm", "is", 99)) == {2, 6}
    assert _ids(mdb, rule("explicit", "is", True)) == {5, 6}
    with mdb._get_connection() as conn:
        conn.execute("DELETE FROM lib2_tracks WHERE id=5")
        conn.commit()
    assert _ids(mdb, rule("explicit", "is", True)) == {6}


def test_a_song_listed_before_it_was_downloaded_was_added_when_its_file_came(mdb):
    with mdb._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET added_at=? WHERE id=3", (_stamp(900),))
        # one brought over from the old library knows its own date; its file row is only as old as the move
        conn.execute("UPDATE lib2_tracks SET added_at=?, legacy_track_id=77 WHERE id=5", (_stamp(900),))
        conn.commit()
    got = _ids(mdb, rule("added", "within", 250))
    assert 3 in got and 5 not in got


def test_nothing_is_read_until_someone_asks(mdb):
    with mdb._get_connection() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE name LIKE '%lib2_song_facts%'")}
    assert names == set()


def test_a_big_library_is_read_behind_the_page_and_goes_on_where_it_stopped(mdb, monkeypatch):
    asked = []
    monkeypatch.setattr(song_facts, "SMALL", 3)
    monkeypatch.setattr(song_facts, "_BATCH", 2)
    monkeypatch.setattr(song_facts, "_in_background", asked.append)
    with pytest.raises(S.NotReady) as told:
        S.fill(mdb, R.clean({"rules": [rule("year", "is", 1998)]}), 1)
    assert told.value.progress == 0 and asked == [mdb]
    made = S.create(mdb, 1, "90s", {"rules": [rule("year", "is", 1998)]})
    assert made["waiting"] == 0 and S.refresh_all(mdb)["waiting"] == 1
    real, reads = song_facts._facts, []

    def once(conn, songs):
        reads.append([int(s["id"]) for s in songs])
        if len(reads) == 2:
            raise RuntimeError("restart")
        return real(conn, songs)
    monkeypatch.setattr(song_facts, "_facts", once)
    with pytest.raises(RuntimeError):
        song_facts._fill(mdb, gate=False)
    assert song_facts.ready(mdb) == {"ready": False, "progress": 0.25}
    assert song_facts._fill(mdb, gate=False) is True
    assert reads == [[1, 2], [3, 4], [3, 4], [5, 6], [7, 8], []]
    assert song_facts.ready(mdb)["ready"] and S.refresh_all(mdb)["changed"] == 1


def test_titles_are_found_with_and_without_the_search_index(mdb):
    want = _ids(mdb, rule("title", "has", ["sandman", "bjork"]))
    assert want == {1, 6}
    assert song_search.rebuild(mdb)
    with mdb._get_connection() as conn:
        assert song_search.ready(conn)
    assert _ids(mdb, rule("title", "has", ["sandman", "bjork"])) == want
    assert _ids(mdb, rule("title", "is", ["angel"])) == {4}
    with mdb._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET title='Sandman Two' WHERE id=2")   # not in the index yet
        conn.commit()
    assert _ids(mdb, rule("title", "has", ["sandman"])) == {1, 2}


# ── how it's reached ──

def _client(db, monkeypatch, profile_id=1):
    from flask import Flask

    import api.smart_playlists as routes
    monkeypatch.setattr(routes, "get_database", lambda: db)
    monkeypatch.setattr(routes, "get_current_profile_id", lambda: profile_id)
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return app.test_client()


def test_the_routes(mdb, monkeypatch):
    client = _client(mdb, monkeypatch)
    offers = client.get("/api/smart-playlists/options").get_json()
    assert offers["ready"] and offers["songs"] == 7 and offers["years"] == [1991, 2006] and offers["with_bpm"] == 6
    assert offers["genres"][0] == {"name": "Trip-Hop", "songs": 3} and {"name": "Art Pop", "songs": 1} in offers["genres"]
    assert offers["decades"] == [{"year": 1990, "songs": 5}, {"year": 2000, "songs": 2}]
    assert offers["formats"][0] == {"name": "flac", "songs": 4}
    # every field the editor draws can be asked every way it offers
    kinds = {"text": ["a"], "names": ["a"], "genre": ["a"], "flag": True, "playlist": None}
    party = up.create_playlist(mdb, 1, "Party")
    for f in offers["fields"]:
        for op in f["ops"]:
            value = {"between": [1, 2], "within": 3, "not_within": 3, "after": "2020-01-01", "before": "2020-01-01",
                     "at_least": 2, "at_most": 2, "never": None}.get(op, kinds.get(f["kind"], 2))
            value = {"year": 1990, "key": ["8A"], "format": ["mp3"], "playlist": [party]}.get(f["id"], value) \
                if op in ("is", "is_not", "in", "not_in") else [1990, 1995] if (f["id"], op) == ("year", "between") \
                else 1990 if f["id"] == "year" else value
            got = client.post("/api/smart-playlists/preview", json={"rules": [rule(f["id"], op, value)]})
            assert got.status_code == 200, (f["id"], op, got.get_json())
    seen = client.post("/api/smart-playlists/preview", json={"rules": [rule("genre", "is", ["metal"])], "sort": "title"})
    assert [t["track_name"] for t in seen.get_json()["tracks"]] == ["Enter Sandman", "Freya"] and seen.get_json()["total"] == 2
    bad = client.post("/api/smart-playlists/preview", json={"rules": []})
    assert bad.status_code == 400 and "Add a rule" in bad.get_json()["error"]
    assert client.post("/api/smart-playlists", json={"name": " ", "rules": {"rules": [rule("year", "is", 1998)]}}).status_code == 400

    made = client.post("/api/smart-playlists", json={"name": "Trip", "rules": {"rules": [rule("year", "is", 1998)]}}).get_json()
    pid = made["playlist_id"]
    assert made["count"] == 2
    one = client.get(f"/api/smart-playlists/{pid}").get_json()
    assert (one["name"], one["live"], one["track_count"]) == ("Trip", True, 2) and one["rules"]["rules"][0]["field"] == "year"
    assert client.put(f"/api/smart-playlists/{pid}", json={"live": False}).get_json()["success"]
    assert client.get(f"/api/smart-playlists/{pid}").get_json()["live"] is False
    assert client.post(f"/api/smart-playlists/{pid}/refresh").get_json()["changed"] is False
    # what the editor names: playlists a rule can use (not the smart ones), and the songs it sounds like
    assert client.get("/api/smart-playlists/options").get_json()["playlists"] == [{"id": party, "name": "Party"}]
    spec = {"rules": [rule("year", "is", 1998)], "sounds_like": [5]}
    monkeypatch.setattr(S, "_by_sound", lambda *a, **k: [])
    assert client.put(f"/api/smart-playlists/{pid}", json={"rules": spec}).get_json()["success"]
    one = client.get(f"/api/smart-playlists/{pid}").get_json()
    assert one["rules"]["sounds_like"] == [5] and [(x["id"], x["title"]) for x in one["sounds_like"]] == [(5, "Loser")]
    # someone else's, or a playlist that isn't one, reads as missing
    for who, which in ((1, party), (2, pid)):
        client = _client(mdb, monkeypatch, profile_id=who)
        for method, path in (("get", ""), ("put", ""), ("post", "/refresh")):
            assert getattr(client, method)(f"/api/smart-playlists/{which}{path}", json={}).status_code == 404


def test_a_restricted_profile_is_offered_no_counts(mdb, monkeypatch):
    monkeypatch.setattr(S, "_checker", lambda conn, pid, db: (lambda ids: set()))
    offers = S.offers(mdb, 2)
    assert offers["songs"] is None and {"name": "Trip-Hop"} in offers["genres"]
    monkeypatch.undo()
    assert S.offers(mdb, 1)["genres"][0]["songs"] == 3        # the next one asking isn't left without


class _Deps:
    playlist_source_registry = None

    def __init__(self, db):
        self.db, self.said = db, []

    def get_database(self):
        return self.db

    def update_progress(self, _id, **kw):
        self.said.append(kw.get("log_line"))


def test_a_refresh_of_every_playlist_fills_it_from_its_rules(mdb):
    from core.automation.handlers.refresh_mirrored import _refresh_playlists
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"]), rule("last_played", "never")]})["playlist_id"]
    _play(mdb, 1, 0)
    deps = _Deps(mdb)
    assert _refresh_playlists([mdb.get_mirrored_playlist(pid)], mdb, deps, None, False) == (1, [])
    assert _titles(mdb, pid) == ["Freya"] and '"Metal": 0 in, 1 out (1 songs)' in deps.said
    _play(mdb, 2, 0)
    # nothing fits now: that's its answer, the last song doesn't linger
    assert _refresh_playlists([mdb.get_mirrored_playlist(pid)], mdb, deps, None, False) == (1, []) and _titles(mdb, pid) == []


def test_the_automation_checks_its_own_profiles_or_everybodys(mdb, monkeypatch):
    from core.automation.handlers import refresh_smart_playlists as H
    from core.automation_engine import SYSTEM_AUTOMATIONS
    kid = mdb.create_profile("Kid")
    for pid in (1, kid):
        S.create(mdb, pid, "Metal", {"rules": [rule("genre", "is", ["metal"])]})
    asked = []
    monkeypatch.setattr(S, "refresh_all", lambda db, profile_id=None, older_than_s=0:
                        asked.append(profile_id) or {"checked": 1, "changed": 0, "failed": 0, "waiting": 0})
    spec = next(a for a in SYSTEM_AUTOMATIONS if a["action_type"] == "refresh_smart_playlists")
    for who in (1, kid):
        monkeypatch.setattr(H, "get_background_profile", lambda who=who: who)
        H.auto_refresh_smart_playlists({}, _Deps(mdb))
        assert H.auto_refresh_smart_playlists(spec["action_config"], _Deps(mdb))["status"] == "completed"
    # "everybody's" is an admin's to ask
    assert asked == [1, None, kid, kid]


def test_made_your_own_keeps_what_you_did(mdb):
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"])], "sort": "title"})["playlist_id"]
    with mdb._get_connection() as conn:
        conn.execute("UPDATE mirrored_playlists SET curated=1 WHERE id=?", (pid,))
        conn.commit()
    playlist = mdb.get_mirrored_playlist(pid)
    up.add_tracks(mdb, playlist, [{"track_name": "Loser", "artist_name": "Beck"}])
    up.remove_track(mdb, playlist, 1)
    assert S.refresh(mdb, mdb.get_mirrored_playlist(pid))["changed"] is False
    assert _titles(mdb, pid) == ["Freya", "Loser"]
    _play(mdb, 2, 0)
    S.update(mdb, mdb.get_mirrored_playlist(pid), raw={"rules": [rule("genre", "is", ["metal", "trip hop"]),
                                                                rule("last_played", "never")], "sort": "title"})
    got = _titles(mdb, pid)
    assert "Loser" in got and "Angel" in got and not {"Freya", "Enter Sandman"} & set(got)


def test_the_player_lists_it_as_yours_to_change(mdb):
    from core.player.playlists import list_for
    pid = S.create(mdb, 1, "Metal", {"rules": [rule("genre", "is", ["metal"])]})["playlist_id"]
    row = next(p for shelf in list_for(mdb, 1).values() for p in shelf if p["id"] == pid)
    assert row["smart"] is True and row["track_count"] == 2


def test_asked_from_several_threads_at_once_the_facts_are_made_once(tmp_path, monkeypatch):
    """the page asks for its counts and its preview together, and both find
    nothing there yet"""
    real, triggers, made = sonic.ensure_tables, song_facts._triggers, []

    def slowly():
        made.append(1)
        time.sleep(0.1)
        return triggers()
    monkeypatch.setattr(song_facts, "_triggers", slowly)
    for n in range(4):
        folder = tmp_path / str(n)
        folder.mkdir()
        db = _library(folder)
        go, failed, built = threading.Barrier(6), [], []

        def together(db, go=go):
            real(db)
            go.wait(20)
        monkeypatch.setattr(sonic, "ensure_tables", together)

        def ask(db=db, failed=failed, built=built):
            try:
                built.append(song_facts.ready(db))
            except Exception as exc:  # noqa: BLE001
                failed.append(exc)

        threads = [threading.Thread(target=ask) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        monkeypatch.setattr(sonic, "ensure_tables", real)
        assert not failed and len(built) == 6 and len(made) == n + 1
        assert _ids(db, rule("genre", "is", ["metal"])) == {1, 2}


@pytest.fixture()
def slow_fill(monkeypatch):
    """what happens to a playlist while its rules are being asked"""
    meanwhile = []
    real = S.fill

    def fill(*a, **k):
        found = real(*a, **k)
        while meanwhile:
            meanwhile.pop()()
        return found
    monkeypatch.setattr(S, "fill", fill)
    return meanwhile


def _metal_after_a_new_rule(db, meanwhile):
    pid = S.create(db, 1, "Metal", {"rules": [rule("genre", "is", ["doom metal"])]})["playlist_id"]
    with db._get_connection() as conn:
        conn.execute("UPDATE smart_playlists SET spec_json = ? WHERE playlist_id = ?",
                     (json.dumps(R.clean({"rules": [rule("genre", "is", ["metal"])]})), pid))
        conn.commit()
    before = db.get_mirrored_playlist(pid)
    return pid, before


def test_deleted_while_it_refreshes_it_stays_deleted(mdb, slow_fill):
    pid, before = _metal_after_a_new_rule(mdb, slow_fill)
    slow_fill.append(lambda: mdb.delete_mirrored_playlist(pid))
    assert S.refresh(mdb, before)["changed"] is False
    assert not [p for p in mdb.get_mirrored_playlists(1) if p["name"] == "Metal"]


def test_deleted_at_the_very_last_moment_it_stays_deleted_too(mdb, monkeypatch):
    pid, before = _metal_after_a_new_rule(mdb, None)
    real = mdb.mirror_playlist

    def write(**kw):
        mdb.delete_mirrored_playlist(pid)
        return real(**kw)
    monkeypatch.setattr(mdb, "mirror_playlist", write)
    assert S.refresh(mdb, before)["changed"] is False
    assert not [p for p in mdb.get_mirrored_playlists(1) if p["name"] == "Metal"]


def test_renamed_while_it_refreshes_it_keeps_the_new_name(mdb, slow_fill):
    pid, before = _metal_after_a_new_rule(mdb, slow_fill)
    slow_fill.append(lambda: S.update(mdb, before, name="Heavy"))
    assert S.refresh(mdb, before)["changed"] is True
    now = mdb.get_mirrored_playlist(pid)
    assert now["name"] == "Heavy" and now["track_count"] == 2


def test_made_your_own_while_it_refreshes_your_song_stays(mdb, slow_fill):
    pid, before = _metal_after_a_new_rule(mdb, slow_fill)

    def mine():
        with mdb._get_connection() as conn:
            conn.execute("UPDATE mirrored_playlists SET curated = 1 WHERE id = ?", (pid,))
            conn.commit()
        up.add_tracks(mdb, mdb.get_mirrored_playlist(pid), [{"title": "Mine", "artist": "Me"}])
    slow_fill.append(mine)
    S.refresh(mdb, before)
    assert "Mine" in [t["track_name"] for t in mdb.get_mirrored_playlist_tracks(pid)]
