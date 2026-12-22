"""the shared radio picker: what it draws from, what it leaves out, and that it
never comes back shorter than the plain one"""

from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timedelta

import numpy as np
import pytest

from core.analysis import sonic
from core.radio import smart
from database.music_database import MusicDatabase

NOW = datetime(2026, 6, 10, 20, 0, 0)


class _Lib:
    """artists 1..n, each with one album of ``songs`` playable songs. song ids
    are artist * 100 + n; the sound of artist ``a`` points along ``sound[a]``"""

    def __init__(self, db):
        self.db = db

    def run(self, sql, params=()):
        with self.db._get_connection() as conn:
            conn.execute(sql, params)
            conn.commit()

    def artist(self, a, name=None, songs=6, genres='["house"]', titles=None):
        from core.text.normalize import artist_name_key
        name = name or f"Artist {a}"
        self.run("INSERT INTO lib2_artists (id, name, name_key, spotify_id) VALUES (?,?,?,?)",
                 (a, name, artist_name_key(name), f"sp{a}"))
        self.run("INSERT INTO lib2_albums (id, title, primary_artist_id, genres) VALUES (?,?,?,?)",
                 (a, f"Album {a}", a, genres))
        for n in range(songs):
            t = a * 100 + n
            self.run("INSERT INTO lib2_tracks (id, title, album_id, duration) VALUES (?,?,?,200000)",
                     (t, titles[n] if titles else f"Song {t}", a))
            self.run("INSERT INTO lib2_track_files (track_id, path, is_primary, file_state) VALUES (?,?,1,'active')",
                     (t, f"/m/{t}.flac"))

    def similar(self, a, *others):
        for rank, b in enumerate(others, 1):
            self.run("INSERT INTO similar_artists (source_artist_id, similar_artist_name, similarity_rank, profile_id) "
                     "VALUES (?,?,?,1)", (f"sp{a}", f"Artist {b}", rank))

    def played(self, t, when, times=1):
        for n in range(times):
            self.run("INSERT INTO listening_history (track_id, title, artist, played_at, lib2_track_id, profile_id) "
                     "VALUES (?,?,?,?,?,1)", (str(t), "x", "y", (when - timedelta(minutes=n)).isoformat(" "), t))


@pytest.fixture
def lib(tmp_path):
    sonic.reset()
    yield _Lib(MusicDatabase(str(tmp_path / "m.db")))
    sonic.reset()


def _index(lib, sound, noise=0.05):
    """a sonic index where every song of an artist points the same way"""
    ids, vecs, artist = [], [], []
    rng = np.random.default_rng(0)
    with lib.db._get_connection() as conn:
        for tid, a in conn.execute("SELECT t.id, al.primary_artist_id FROM lib2_tracks t "
                                   "JOIN lib2_albums al ON al.id = t.album_id ORDER BY t.id"):
            if a in sound:
                ids.append(tid)
                vecs.append(np.asarray(sound[a], float) + rng.normal(0, noise, len(sound[a])))
                artist.append(a)
    v = np.array(vecs, np.float32)
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    sonic._index = sonic.Index(np.array(ids, np.int64), v, np.full(len(ids), np.nan, np.float32),
                               [None] * len(ids), np.array(artist, np.int64), [f"song {t}" for t in ids])
    sonic._index_db, sonic._stale_since = sonic._library_of(lib.db), None


def _pick(lib, seeds, n=1, **kw):
    return smart.pick(lib.db, seeds, rng=random.Random(n), now=kw.pop("now", NOW), **kw)


def _artists(rows):
    return [r["artist_id"] for r in rows]


def test_similar_artists_and_songs_that_sound_like_it_both_get_in(lib):
    for a in range(1, 12):
        lib.artist(a)
    lib.similar(1, 2, 3)
    _index(lib, {1: [1, 0, 0], 4: [1, 0.1, 0], 5: [1, 0, 0.1], **{a: [0, 0, 1] for a in range(6, 12)}})
    got = [a for n in range(8) for a in _artists(_pick(lib, [100], n, limit=10))]
    # 2 and 3 have no sound yet and are there on who they are
    assert got.count(2) and got.count(3)
    # 4 and 5 are nobody's similar artist and are there on how they sound
    assert got.count(4) + got.count(5) > got.count(6) + got.count(7) + got.count(8)


def test_a_thin_list_of_similar_artists_asks_theirs_too(lib):
    for a in range(1, 6):
        lib.artist(a)
    lib.similar(1, 2)
    lib.similar(2, 1, 3)
    out = _artists(_pick(lib, [100], limit=12))
    assert 3 in out and 4 not in out


def test_the_seed_and_its_other_copies_stay_out(lib):
    lib.artist(1, titles=["Pulse", "Pulse (Remastered 2020)", "Other", "Third", "Fourth", "Fifth"])
    lib.artist(2)
    lib.similar(1, 2)
    for n in range(6):
        titles = [r["title"] for r in _pick(lib, [100], n, limit=20)]
        assert not [t for t in titles if t.startswith("Pulse")]


def test_a_song_played_today_mostly_sits_out(lib):
    lib.artist(1)
    lib.artist(2, songs=8)
    lib.similar(1, 2)
    lib.played(200, NOW - timedelta(hours=3))
    got = [r["id"] for n in range(60) for r in _pick(lib, [100], n, limit=2)]
    others = [got.count(200 + n) for n in range(1, 8)]
    assert got.count(200) < min(others)


@pytest.mark.parametrize("plays, days, low, high", [
    (0, 9999.0, 1.0, 1.0),         # never played: no opinion
    (5, 0.2, 0.0, 0.3),            # an hour ago
    (5, 3.0, 0.5, 0.9),            # this week
    (5, 15.0, 1.0, 1.4),           # known, neither fresh nor forgotten
    (5, 90.0, 1.5, 2.5),           # an old favourite gone quiet
    (1, 90.0, 1.0, 1.3),           # played once is not a favourite
])
def test_what_your_plays_do_to_a_songs_chances(plays, days, low, high):
    assert low <= smart.listening_factor(plays, days) <= high


def test_a_blocked_artist_never_plays(lib):
    for a in (1, 2, 3):
        lib.artist(a)
    lib.similar(1, 2, 3)
    _index(lib, {1: [1, 0], 2: [1, 0.05], 3: [1, 0.1]})
    lib.db.add_blocklist_entry(1, "artist", "Artist 2")
    for n in range(10):
        out = _artists(_pick(lib, [100], n, limit=10))
        assert 2 not in out and 3 in out


def test_only_songs_the_profile_may_play(lib):
    for a in (1, 2, 3):
        lib.artist(a)
    lib.similar(1, 2, 3)
    _index(lib, {1: [1, 0], 2: [1, 0.05], 3: [1, 0.1]})
    out = _pick(lib, [100], limit=20, allow=lambda ids: {i for i in ids if i >= 300})
    assert out and {r["artist_id"] for r in out} == {3}


def test_christmas_songs_wait_for_december_unless_you_start_from_one(lib, monkeypatch):
    from datetime import date

    import core.holiday_music as H
    lib.artist(1)
    lib.artist(2, titles=["Jingle Bells", "Winter", "Spring", "Summer", "Autumn", "Rain"])
    lib.artist(3, titles=["Silent Night", "a", "b", "c", "d", "e"])
    lib.similar(1, 2)
    lib.similar(3, 2)
    summer = H.Policy(mode="season", today=date(2026, 6, 10))
    monkeypatch.setattr(H, "policy", lambda *a, **k: summer)
    plain = [r["title"] for n in range(12) for r in _pick(lib, [100], n, limit=10)]
    assert "Jingle Bells" not in plain
    from_one = [r["title"] for n in range(12) for r in _pick(lib, [300], n, limit=10)]
    assert "Jingle Bells" in from_one


def test_no_artist_twice_in_a_row_and_none_takes_over(lib):
    for a in range(1, 9):
        lib.artist(a, songs=12)
    lib.similar(1, *range(2, 9))
    for n in range(6):
        out = _artists(_pick(lib, [100], n, limit=16))
        assert all(x != y for x, y in zip(out, out[1:], strict=False))
        assert max(out.count(a) for a in set(out)) <= 2


def test_the_song_it_started_from_keeps_pulling(lib):
    """five songs further on, the radio is still the one that was started"""
    for a in range(1, 9):
        lib.artist(a, songs=12)
    sound = {1: [1, 0, 0], 2: [1, 0.1, 0], 3: [0, 1, 0], 4: [0, 1, 0.1], 5: [0, 0, 1], 6: [0, 0.1, 1]}
    _index(lib, sound)

    def share(**kw):
        got = [a for n in range(10) for a in _artists(_pick(lib, [300, 301, 302, 303, 304], n, limit=6, **kw))]
        return sum(a in (1, 2) for a in got) / len(got)
    assert share(anchor=100) > share()


def test_a_set_of_songs_counts_them_all_and_not_their_average(lib):
    """a playlist of two styles gets both, and nothing from halfway between"""
    for a in range(1, 9):
        lib.artist(a, songs=12)
    _index(lib, {1: [1, 0, 0], 2: [0, 1, 0], 3: [1, 0.05, 0], 4: [0.05, 1, 0],
                 5: [1, 1, 0], 6: [0, 0, 1], 7: [0, 0, 1], 8: [0, 0, 1]})
    seeds = [100, 101, 102, 103, 200, 201, 202]

    def got(**kw):
        return [a for n in range(20) for a in _artists(_pick(lib, seeds, n, limit=6, **kw))]
    both = got(even=True)
    assert both.count(3) > both.count(5) and both.count(4) > both.count(5)
    # the second style is nearly half of it, not a footnote to the last played
    assert both.count(4) > 2 * got().count(4)


def test_one_christmas_song_in_a_playlist_isnt_a_christmas_playlist(lib, monkeypatch):
    from datetime import date

    import core.holiday_music as H
    lib.artist(1, titles=["Jingle Bell Rock", "Winter", "Spring", "Summer", "Autumn", "Rain"])
    lib.artist(2, titles=["Jingle Bells", "Silent Night", "a", "b", "c", "d"])
    lib.similar(1, 2)
    monkeypatch.setattr(H, "policy", lambda *a, **k: H.Policy(mode="season", today=date(2026, 6, 10)))

    def titles(seeds):
        return {r["title"] for n in range(12) for r in _pick(lib, seeds, n, limit=10, even=True)}
    assert "Jingle Bells" not in titles([100, 101, 102, 103])
    assert "Jingle Bells" in titles([100])


def test_a_start_nobody_knows_is_empty(lib):
    lib.artist(1)
    assert _pick(lib, [999]) == [] and _pick(lib, []) == [] and _pick(lib, ["nope"]) == []


def test_flow_orders_by_sound_and_spreads_what_it_cant_hear():
    vecs = np.array([[1, 0], [0.9, 0.44], [0.6, 0.8], [0, 1]], np.float32)
    idx = sonic.Index(np.array([1, 2, 3, 4]), vecs, np.full(4, np.nan, np.float32), [None] * 4,
                      np.array([10, 20, 30, 40]), list("abcd"))
    rows = [{"id": i, "artist_id": i * 10} for i in (4, 3, 2)]
    assert [r["id"] for r in smart.flow(rows, idx, 1)] == [2, 3, 4]
    assert smart.flow(rows, None, 1) == rows
    one = [{"id": n, "artist_id": 1} for n in range(3)] + [{"id": n, "artist_id": n} for n in (7, 8)]
    order = [r["artist_id"] for r in smart.flow(one, None)]
    assert order == [1, 7, 1, 8, 1]


# ── radio_tracks: never shorter than the plain one ──────────────────────────

class _Plain:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def get_radio_tracks(self, track_id, limit=20, exclude_ids=None):
        self.calls.append((track_id, limit, exclude_ids))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_the_plain_picker_fills_what_is_missing(monkeypatch):
    monkeypatch.setattr(smart, "pick", lambda *a, **k: [{"id": 5}, {"id": 6}])
    db = _Plain({"success": True, "tracks": [{"id": 7}, {"id": 8}]})
    out = smart.radio_tracks(db, [1, 2], limit=4, exclude=[9], allow=lambda ids: {i for i in ids if i != 8})
    assert [t["id"] for t in out["tracks"]] == [5, 6, 7] and "partial" not in out
    assert db.calls == [(1, 2, [9, 2, 5, 6])]


def test_a_full_answer_never_asks_the_plain_picker(monkeypatch):
    monkeypatch.setattr(smart, "pick", lambda *a, **k: [{"id": 5}, {"id": 6}])
    db = _Plain(RuntimeError("not needed"))
    assert smart.radio_tracks(db, [1], limit=2)["success"] is True
    assert db.calls == []


@pytest.mark.parametrize("plain", [RuntimeError("down"), {"success": False, "error": "down"}])
def test_a_failed_top_up_says_it_is_not_everything(monkeypatch, plain):
    monkeypatch.setattr(smart, "pick", lambda *a, **k: [{"id": 5}])
    out = smart.radio_tracks(_Plain(plain), [1], limit=4)
    assert out["success"] is True and out["partial"] is True and len(out["tracks"]) == 1


def test_a_broken_smart_picker_leaves_the_plain_answer(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no index")
    monkeypatch.setattr(smart, "pick", boom)
    db = _Plain({"success": True, "tracks": [{"id": 7}]})
    assert [t["id"] for t in smart.radio_tracks(db, ["t1"], limit=4)["tracks"]] == [7]
    assert db.calls == [("t1", 4, None)]


def test_only_the_newest_song_is_analysed_and_only_when_asked(monkeypatch):
    done = []
    monkeypatch.setattr(smart, "analyse_missing", lambda db, ids: done.extend(ids))
    monkeypatch.setattr(smart, "pick", lambda *a, **k: [{"id": 5}])
    smart.radio_tracks(_Plain({}), [1, 2], limit=1)
    assert done == []
    smart.radio_tracks(_Plain({}), [1, 2], limit=1, analyse=True)
    assert done == [1]
    smart.radio_tracks(_Plain({}), [3], limit=1, analyse=True, allow=lambda ids: set())
    assert done == [1]


def test_less_of_a_kind_of_music_plays_less_of_it(lib):
    from core.discovery.feedback import record
    lib.artist(1)
    lib.artist(2, genres='["country"]')
    lib.artist(3, genres='["dub"]')
    for a in (11, 12, 13):
        lib.artist(a, genres='["country"]', songs=1)
        lib.run("UPDATE lib2_artists SET genres = '[\"country\"]' WHERE id = ?", (a,))
    lib.similar(1, 2, 3)

    def plays():
        got = [a for n in range(80) for a in _artists(_pick(lib, [100], n, limit=2))]
        return got.count(2) / got.count(3)
    before = plays()
    for a in (11, 12, 13):
        record(lib.db, 1, "less", {"type": "artist", "name": f"Artist {a}"})
    assert plays() < 0.9 * before
    # a radio you start in that genre is still all of it
    got = {a for n in range(20) for a in _artists(_pick(lib, [200], n, limit=4))}
    assert 2 in got


@pytest.fixture
def listening(monkeypatch):
    """an analysis that takes until ``go`` is set"""
    from core.analysis import worker
    asked, go = [], threading.Event()
    monkeypatch.setattr(sonic, "in_index", lambda db, tid: False)
    monkeypatch.setattr(worker, "analyze_now", lambda db, tid: asked.append(tid) or go.wait(20))
    yield asked, go
    go.set()
    deadline = time.time() + 20
    while smart._listening and time.time() < deadline:
        time.sleep(0.01)


def test_a_radio_doesnt_wait_for_a_slow_analysis(listening):
    """a busy server takes a minute for a song, and the player gives up after ten seconds"""
    asked, go = listening
    t = time.monotonic()
    smart.analyse_missing("lib", [1, 2, 3], wait_s=0.3)
    assert time.monotonic() - t < 5
    assert sorted(asked) == [1, 2]                      # both at once, and no more than two
    smart.analyse_missing("lib", [1], wait_s=0.1)
    assert sorted(asked) == [1, 2], "asked again it joins the one that's on it"
    smart.analyse_missing("lib", [4, 5], wait_s=0.1)
    smart.analyse_missing("lib", [6, 7], wait_s=0.1)
    assert sorted(asked) == [1, 2, 4, 5], "a few at a time, over all requests"
    go.set()


def test_a_quick_analysis_is_waited_for(listening):
    asked, go = listening
    threading.Timer(0.2, go.set).start()
    t = time.monotonic()
    smart.analyse_missing("lib", [1], wait_s=20)
    assert asked == [1] and 0.1 < time.monotonic() - t < 10 and not smart._listening
