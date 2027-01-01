"""the DJ: what each of its modes puts where, what it never picks, and what it
says when there's nothing to put"""

import random
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from core.analysis import sonic
from core.player import dj
from core.player import playlists as P
from core.subsonic import library as L


class Lib:
    """artist ``a`` has one album with songs a * 100 + n. ``sound[a]`` is the
    way all of their songs sound"""

    def __init__(self, db):
        self.db = db

    def run(self, sql, params=()):
        with self.db._get_connection() as conn:
            conn.execute(sql, params)
            conn.commit()

    def artist(self, a, name=None, songs=4, year=2001, genres='["house"]', titles=None, ms=200000, **album):
        from core.text.normalize import artist_name_key
        name = name or f"Artist {a}"
        self.run("INSERT INTO lib2_artists (id, name, name_key, spotify_id) VALUES (?,?,?,?)",
                 (a, name, artist_name_key(name), f"sp{a}"))
        self.run("INSERT INTO lib2_albums (id, title, primary_artist_id, genres, year, album_type, original_release_date) "
                 "VALUES (?,?,?,?,?,?,?)", (a, f"Album {a}", a, genres, year, album.get("kind", "album"), album.get("first")))
        for n in range(songs):
            t = a * 100 + n
            self.run("INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (?,?,?,?)",
                     (t, titles[n] if titles else f"Song {t}", a, ms))
            self.run("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) VALUES (?,?,1,'active')",
                     (t, f"/m/{t}.flac"))

    def similar(self, a, *others):
        for rank, b in enumerate(others, 1):
            self.run("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, profile_id) "
                     "VALUES (?,?,?,1)", (f"sp{a}", f"Artist {b}", rank))

    def sounds(self, sound, feel=None):
        ids, vecs, artist, feels = [], [], [], []
        rng = np.random.default_rng(0)
        with self.db._get_connection() as conn:
            rows = conn.execute("SELECT t.id, al.primary_artist_id FROM lib2_tracks t "
                                "JOIN lib2_albums al ON al.id = t.album_id ORDER BY t.id").fetchall()
        for tid, a in rows:
            if a in sound:
                ids.append(tid)
                vecs.append(np.asarray(sound[a], float) + rng.normal(0, 0.01, len(sound[a])))
                artist.append(a)
                feels.append([float((feel or {}).get(tid, (feel or {}).get(a, 0.0)))] * len(sonic.FEEL))
        v = np.array(vecs, np.float32)
        v /= np.linalg.norm(v, axis=1, keepdims=True)
        sonic._index = sonic.Index(np.array(ids, np.int64), v, np.full(len(ids), np.nan, np.float32),
                                   [None] * len(ids), np.array(artist, np.int64), [f"song {t}" for t in ids],
                                   np.array(feels, np.float32))
        sonic._index_db, sonic._stale_since = sonic._library_of(self.db), None


@pytest.fixture
def lib(tmp_path, monkeypatch):
    from core import holiday_music
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    # nobody has to listen to a song that isn't there
    monkeypatch.setattr(dj, "analyse_missing", lambda *a, **k: None)
    summer = holiday_music.policy
    monkeypatch.setattr(holiday_music, "policy", lambda database=None, **k: summer(database, today=date(2026, 7, 4)))
    sonic.reset()
    invalidate_library_scope_cache()
    L.forget_snapshots()
    P._forget_matches()
    yield Lib(db)
    sonic.reset()
    P._forget_matches()
    L.forget_snapshots()
    invalidate_library_scope_cache()


def ask(lib, mode, queue, n=1, **kw):
    with lib.db._get_connection() as conn:
        return dj.picks(conn, lib.db, mode, queue, scope="shared", hide_explicit=kw.pop("hide_explicit", False),
                        rng=random.Random(n), **kw)


def _at(out):
    """{where: [artists]}"""
    got = {}
    for p in out["picks"]:
        got.setdefault(p["at"], []).append(p["track"]["track_id"] // 100)
    return got


def test_a_bridge_is_near_both_songs_and_not_just_one(lib):
    for a in range(1, 6):
        lib.artist(a)
    # 3 is halfway, 4 sits right next to the first song and 5 next to the second
    lib.sounds({1: [1, 0, 0], 2: [0, 1, 0], 3: [1, 1, 0], 4: [1, 0.05, 0], 5: [0.05, 1, 0]})
    out = ask(lib, "bridge", [100, 200])
    assert _at(out) == {0: [3]} and out["planned"] == 1 and out["reason"] is None
    assert out["picks"][0]["mode"] == "bridge" and out["holds"] is False


def test_a_bridge_is_by_somebody_else_unless_there_is_nobody(lib):
    lib.artist(1)
    lib.artist(2)
    lib.sounds({1: [1, 0], 2: [0, 1]})
    assert set(_at(ask(lib, "bridge", [100, 200]))[0]) <= {1, 2}
    lib.artist(3)
    lib.sounds({1: [1, 0], 2: [0, 1], 3: [-1, 0.5]})
    assert _at(ask(lib, "bridge", [100, 200])) == {0: [3]}


def test_who_its_by_and_its_genre_count_next_to_the_sound(lib):
    """a show tune sat between two rappers because it was the nearest by sound"""
    lib.artist(1, genres='["hip hop"]')
    lib.artist(2, genres='["hip hop"]')
    lib.artist(3, genres='["show tunes"]')
    lib.artist(4, genres='["hip hop"]')
    lib.sounds({1: [1, 0, 0], 2: [0, 1, 0], 3: [1, 1, 0], 4: [1, 1, 0.3]})
    assert _at(ask(lib, "bridge", [100, 200])) == {0: [4]}
    assert _at(ask(lib, "twin", [100], last=True)) != {0: [3]}


def test_every_gap_gets_one_and_no_song_comes_twice(lib):
    for a in range(1, 9):
        lib.artist(a)
    lib.sounds({a: [1, a / 50, 0] for a in range(1, 9)})
    for mode in ("bridge", "twin", "surprise"):
        out = ask(lib, mode, [100, 200, 300, 400])
        assert [p["at"] for p in out["picks"]] == [0, 1, 2], mode
        ids = [p["track"]["track_id"] for p in out["picks"]]
        assert len(set(ids)) == 3 and not {100, 200, 300, 400} & set(ids), mode
        # what comes after the last one isn't known here, so its turn is later
        assert out["planned"] == 3, mode


def test_the_last_song_of_all_gets_one_too_but_has_nothing_to_bridge_to(lib):
    for a in range(1, 5):
        lib.artist(a)
    lib.sounds({a: [1, a / 50] for a in range(1, 5)})
    assert list(_at(ask(lib, "twin", [100, 200], last=True))) == [0, 1]
    assert ask(lib, "bridge", [100, 200], last=True)["planned"] == 1
    alone = ask(lib, "bridge", [100], last=True)
    assert (alone["picks"], alone["reason"], alone["planned"]) == ([], "no_next", 0)
    assert "nothing comes after" in alone["message"].lower()


def test_a_sound_alike_is_by_somebody_else_and_the_nearest(lib):
    for a in range(1, 5):
        lib.artist(a)
    lib.sounds({1: [1, 0], 2: [1, 0.1], 3: [1, 0.9], 4: [0, 1]})
    for n in range(5):
        assert _at(ask(lib, "twin", [100], n, last=True)) == {0: [2]}


def test_a_song_that_was_on_today_lets_the_next_best_go_first(lib):
    for a in range(1, 4):
        lib.artist(a, songs=1)
    lib.sounds({1: [1, 0], 2: [1, 0.1], 3: [1, 0.2]})
    lib.run("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, profile_id) "
            "VALUES ('200','x','y',?,200,1)",
            ((datetime.now(timezone.utc) - timedelta(hours=2)).replace(tzinfo=None).isoformat(" "),))
    assert _at(ask(lib, "twin", [100], last=True)) == {0: [3]}


def test_two_in_a_row_leaves_the_ones_that_are_two_already(lib):
    for a in range(1, 4):
        lib.artist(a)
    # 1, 2, 2, 3: only the first and the last are on their own
    assert _at(ask(lib, "double", [100, 200, 201, 300], last=True)) == {0: [1], 3: [3]}
    # the one that just played was theirs too
    assert _at(ask(lib, "double", [100, 200], recent=[101], last=True)) == {1: [2]}
    out = ask(lib, "double", [100, 101], last=True)
    assert (out["picks"], out["reason"], out["planned"]) == ([], "already", 2)


def test_on_a_compilation_its_the_one_who_plays_the_song(lib):
    lib.artist(1, name="Various Artists", titles=["A", "B", "C", "D"])
    lib.artist(2)
    lib.run("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (100, 2, 'primary', 0)")
    for mode in ("double", "artist"):
        assert set(_at(ask(lib, mode, [100], last=True))[0]) == {2}, mode


def test_staying_with_an_artist_stops_when_their_songs_are_gone(lib):
    lib.artist(1, songs=3)
    lib.artist(2)
    out = ask(lib, "artist", [200], start=100)
    assert sorted(p["track"]["track_id"] for p in out["picks"]) == [101, 102] and out["holds"] is True
    assert {p["at"] for p in out["picks"]} == {0}
    gone = ask(lib, "artist", [200], start=100, exclude=[101, 102])
    assert (gone["picks"], gone["reason"]) == ([], "no_more")


def test_a_mood_is_how_it_feels_not_only_how_near_it_is(lib):
    for a in range(1, 8):
        lib.artist(a, songs=2)
    # all about as near. 2 to 4 feel like it, 5 to 7 are the other way round
    lib.sounds({a: [1, a / 100] for a in range(1, 8)}, feel={1: 1.5, 2: 1.4, 3: 1.6, 4: 1.5, 5: -1.5, 6: -1.5, 7: -1.5})
    got = [a for n in range(20) for a in _at(ask(lib, "mood", [100], n, start=100, count=3))[0]]
    assert sum(a in (2, 3, 4) for a in got) > 0.85 * sum(a != 1 for a in got)


def test_the_years_are_the_songs_own(lib):
    lib.artist(1, year=1994)
    lib.artist(2, year=1995)
    lib.artist(3, year=2012)
    lib.artist(4, year=1994, first="1971-03-01")     # a reissue
    lib.artist(5, year=1993, kind="compilation")
    for n in range(8):
        assert set(_at(ask(lib, "era", [100], n, start=100, count=8))[0]) <= {1, 2}
    # a song on a reissue came out when it first came out
    lib.artist(6, year=1972)
    assert set(_at(ask(lib, "era", [400], start=400, count=8))[0]) <= {4, 6}
    out = ask(lib, "era", [500], start=500)
    assert (out["picks"], out["reason"]) == ([], "no_year")


def test_what_never_gets_picked(lib):
    for a in range(1, 9):
        lib.artist(a, songs=2)
    lib.artist(20, songs=2, genres='["christmas"]', titles=["Silent Night", "Jingle Bells"])
    lib.artist(21, songs=2, titles=["Loud (Intro)", "Way Out (Outro)"], ms=70000)
    lib.artist(22, songs=2)
    lib.run("UPDATE lib2_tracks SET explicit = 1 WHERE album_id = 22")
    lib.artist(23, songs=2)
    lib.run("DELETE FROM lib2_track_files WHERE track_id IN (2300, 2301)")
    lib.artist(24, songs=2)
    lib.db.add_blocklist_entry(1, "artist", "Artist 24")
    every = [*range(1, 9), 20, 21, 22, 23, 24]
    # the ones that must not come are the nearest of all
    lib.sounds({a: [1, (0 if a >= 20 else a / 20), 0] for a in every})
    for mode in dj.IDS:
        for n in range(6):
            out = ask(lib, mode, [100, 200], n, start=100, last=True, hide_explicit=True)
            assert not {a for got in _at(out).values() for a in got} & {20, 21, 22, 23, 24}, mode
            # every song knows its year except when nobody put one in
            assert out["picks"], mode


def test_christmas_stays_in_when_thats_what_is_playing(lib):
    for a in (1, 2, 3):
        lib.artist(a, genres='["christmas"]', titles=[f"Christmas {a}{n}" for n in range(4)])
    lib.sounds({1: [1, 0], 2: [1, 0.1], 3: [1, 0.2]})
    assert ask(lib, "twin", [100], last=True)["picks"]


def test_a_copy_of_a_song_in_the_queue_is_that_song(lib):
    lib.artist(1, titles=["Pulse", "Pulse (Remastered 2020)", "Other", "Third"])
    lib.artist(2)
    for n in range(8):
        ids = [p["track"]["track_id"] for p in ask(lib, "artist", [100], n, start=100)["picks"]]
        assert sorted(ids) == [102, 103]


def test_another_version_of_what_comes_later_is_no_sound_alike(lib):
    lib.artist(1)
    lib.artist(2, songs=2, titles=["Pulse", "Pulse (Remastered 2020)"])
    lib.artist(3)
    lib.sounds({1: [1, 0], 2: [1, 0.01], 3: [1, 1]})
    for mode in ("twin", "bridge"):
        for n in range(6):
            assert _at(ask(lib, mode, [100, 200], n)) == {0: [3]}, mode


def test_a_song_nobody_listened_to_goes_by_similar_artists(lib):
    for a in range(1, 4):
        lib.artist(a)
    lib.similar(1, 2)
    for mode in ("twin", "bridge", "mood"):
        for n in range(6):
            got = _at(ask(lib, mode, [100, 300], n, start=100, last=True))
            assert set(got[0]) <= ({1, 2} if mode == "mood" else {2}), mode


def test_songs_further_on_wait_until_they_were_listened_to(lib):
    """the first gap can't wait, the third can: by then it was listened to"""
    for a in range(1, 6):
        lib.artist(a)
    lib.sounds({1: [1, 0], 2: [1, 0.1], 3: [1, 0.2], 5: [1, 0.3]})
    out = ask(lib, "twin", [100, 200, 400, 300], last=True)
    assert out["planned"] == 1 and [p["at"] for p in out["picks"]] == [0]
    assert ask(lib, "twin", [400, 300], last=True)["planned"] >= 1


def test_somebody_elses_song_is_no_start(lib):
    lib.artist(1)
    for mode in dj.IDS:
        out = ask(lib, mode, [999], start=999, last=True)
        assert (out["picks"], out["reason"]) == ([], "not_playable"), mode


def test_surprise_does_something_else_every_time_and_says_what(lib):
    for a in range(1, 9):
        lib.artist(a)
    lib.sounds({a: [1, a / 50] for a in range(1, 9)})
    seen = {p["mode"] for n in range(12) for p in ask(lib, "surprise", [100, 200, 300], n)["picks"]}
    assert seen == {"bridge", "twin", "double", "mood", "era"}


def test_the_words_are_the_same_on_every_player():
    assert [m["id"] for m in dj.MODES] == ["bridge", "twin", "double", "mood", "artist", "era", "surprise"]
    assert all(m["name"] and m["about"].endswith(".") for m in dj.MODES)
    assert {m["id"] for m in dj.MODES if "queue waits" in m["about"]} == dj.HOLDS


# ── the addresses ────────────────────────────────────────────────────────

@pytest.fixture
def client(lib, monkeypatch):
    import web_server
    from api import player as api
    monkeypatch.setattr(api, "get_database", lambda: lib.db)
    return web_server.app.test_client()


def test_the_players_ask_which_modes_there_are(client):
    got = client.get("/api/player/music/dj").get_json()
    assert got["success"] and got["modes"] == dj.MODES and got["queue_max"] == dj.QUEUE_MAX


def test_the_players_ask_for_songs(client, lib):
    for a in range(1, 5):
        lib.artist(a)
    lib.sounds({a: [1, a / 50] for a in range(1, 5)})
    got = client.get("/api/player/music/dj/twin?queue=100,200&last=1").get_json()
    assert got["success"] and [p["at"] for p in got["picks"]] == [0, 1] and got["planned"] == 2
    row = got["picks"][0]["track"]
    assert set(row) == {"track_id", "title", "artist", "duration_ms", "album_id", "album", "artist_id"}
    held = client.get("/api/player/music/dj/artist?start=100&queue=200&count=2").get_json()
    assert held["holds"] and {p["track"]["artist"] for p in held["picks"]} == {"Artist 1"} and len(held["picks"]) == 2


@pytest.mark.parametrize("path", ["/api/player/music/dj/techno?queue=1", "/api/player/music/dj/twin",
                                  "/api/player/music/dj/twin?queue=abc"])
def test_what_it_doesnt_understand(client, path):
    assert client.get(path).status_code == 400
