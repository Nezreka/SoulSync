"""a radio started from one song: the songs that sound like it, only ones
this profile may play, the artist's songs while the analysis hasn't reached
the seed, and never an empty answer when the artist has other songs"""

import random

import pytest

from core.player import playlists as P
from core.player import radio
from core.subsonic import library as L


@pytest.fixture
def mdb(tmp_path, monkeypatch):
    from core.library_scope import invalidate_library_scope_cache
    from database.music_database import MusicDatabase
    d = MusicDatabase(str(tmp_path / "library.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: d)
    invalidate_library_scope_cache()
    L.forget_snapshots()
    P._forget_matches()
    yield d
    P._forget_matches()
    L.forget_snapshots()
    invalidate_library_scope_cache()


def _x(db, sql, params=()):
    with db._get_connection() as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return cur.lastrowid


def _song(db, album, title, n, *, explicit=0, file=True):
    tid = _x(db, "INSERT INTO lib2_tracks (album_id, title, track_number, duration, explicit) "
                 "VALUES (?, ?, ?, 200000, ?)", (album, title, n, explicit))
    if file:
        _x(db, "INSERT INTO lib2_track_files (track_id, path, format, is_primary, file_state) "
               "VALUES (?, ?, 'flac', 1, 'active')", (tid, f"/m/{tid}.flac"))
    return tid


@pytest.fixture
def lib(mdb):
    a1 = _x(mdb, "INSERT INTO lib2_artists (name) VALUES ('Mitski')")
    a2 = _x(mdb, "INSERT INTO lib2_artists (name) VALUES ('Phoebe Bridgers')")
    al1 = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title, year) VALUES (?, 'Be the Cowboy', 2018)", (a1,))
    al2 = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title, year) VALUES (?, 'Punisher', 2020)", (a2,))
    out = {"mitski": a1, "phoebe": a2}
    for n, t in enumerate(("Geyser", "Nobody", "Two Slow Dancers", "Washing Machine Heart"), 1):
        out[t] = _song(mdb, al1, t, n)
    for n, t in enumerate(("Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite",
                           "Halloween", "Moon Song", "ICU", "I Know The End"), 1):
        out[t] = _song(mdb, al2, t, n)
    out["Explicit"] = _song(mdb, al2, "Explicit One", 9, explicit=1)
    out["NoFile"] = _song(mdb, al2, "Gone", 10, file=False)
    return out


def _sonic(monkeypatch, ids):
    from core.analysis import sonic
    monkeypatch.setattr(sonic, "similar_tracks",
                        lambda db, tid, **k: [{"track_id": i, "score": 0.9} for i in ids])


def _run(mdb, seed, **kw):
    with mdb._get_connection() as conn:
        return radio.track_radio(conn, mdb, seed, scope="shared", rng=random.Random(1), **kw)


def test_the_songs_that_sound_like_it_in_order(mdb, lib, monkeypatch):
    order = ["Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite", "Halloween",
             "Moon Song", "ICU", "I Know The End", "Nobody"]
    _sonic(monkeypatch, [lib[t] for t in order])
    out = _run(mdb, lib["Geyser"], hide_explicit=False)
    assert out["kind"] == "sonic"
    assert [t["title"] for t in out["tracks"]] == order
    assert out["seed"]["title"] == "Geyser" and out["seed"]["artist"] == "Mitski"
    first = out["tracks"][0]
    assert first["album"] == "Punisher" and first["artist_id"] == lib["phoebe"] and first["duration_ms"] == 200000


def test_only_songs_this_profile_may_play(mdb, lib, monkeypatch):
    sonic = [lib[t] for t in ("Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite", "Halloween",
                              "Moon Song", "ICU", "I Know The End")]
    _sonic(monkeypatch, [lib["Explicit"], lib["NoFile"], lib["Geyser"], *sonic])
    out = _run(mdb, lib["Geyser"], hide_explicit=True)
    ids = [t["track_id"] for t in out["tracks"]]
    assert lib["Explicit"] not in ids and lib["NoFile"] not in ids
    assert lib["Geyser"] not in ids  # the seed is never queued again after itself
    assert ids == sonic


def test_an_unanalysed_song_gets_its_artists_songs(mdb, lib, monkeypatch):
    _sonic(monkeypatch, [])
    out = _run(mdb, lib["Geyser"], hide_explicit=False)
    assert out["kind"] == "artist"
    assert sorted(t["title"] for t in out["tracks"]) == ["Nobody", "Two Slow Dancers", "Washing Machine Heart"]


def test_a_thin_sonic_answer_is_topped_up_from_the_artist(mdb, lib, monkeypatch):
    _sonic(monkeypatch, [lib["Kyoto"], lib["ICU"]])
    out = _run(mdb, lib["Geyser"], hide_explicit=False)
    titles = [t["title"] for t in out["tracks"]]
    assert titles[:2] == ["Kyoto", "ICU"] and out["kind"] == "artist"
    assert {"Nobody", "Two Slow Dancers", "Washing Machine Heart"} <= set(titles)


def test_the_count_caps_the_list(mdb, lib, monkeypatch):
    _sonic(monkeypatch, [lib[t] for t in ("Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite",
                                          "Halloween", "Moon Song", "ICU", "I Know The End")])
    assert len(_run(mdb, lib["Geyser"], hide_explicit=False, count=3)["tracks"]) == 3


def test_a_broken_index_still_answers_from_the_artist(mdb, lib, monkeypatch):
    from core.analysis import sonic

    def boom(*a, **k):
        raise RuntimeError("no analysis tables yet")
    monkeypatch.setattr(sonic, "similar_tracks", boom)
    out = _run(mdb, lib["Kyoto"], hide_explicit=False)
    assert out["kind"] == "artist" and len(out["tracks"]) >= 7


def test_a_song_nobody_can_play_is_an_empty_radio(mdb, lib, monkeypatch):
    _sonic(monkeypatch, [])
    out = _run(mdb, 999999, hide_explicit=False)
    assert out == {"kind": "none", "seed": None, "tracks": []}


def test_the_route_answers_for_a_device(mdb, lib, monkeypatch):
    """the route wires scope, explicit and count through"""
    import api.player as AP
    _sonic(monkeypatch, [lib["Kyoto"]])
    seen = {}

    def fake(conn, db, tid, **kw):
        seen.update(kw, tid=tid)
        return {"kind": "sonic", "seed": None, "tracks": []}
    monkeypatch.setattr(radio, "track_radio", fake)
    monkeypatch.setattr("core.player.sources.music._scope", lambda: "shared")
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    from flask import Flask
    app = Flask(__name__)
    with app.test_request_context("/api/player/music/radio/5?count=7"):
        fn = AP.music_track_radio
        while hasattr(fn, "__wrapped__"):
            fn = fn.__wrapped__
        resp = fn(5)
    body = resp.get_json()
    assert body["success"] is True and body["kind"] == "sonic"
    assert seen == {"tid": 5, "scope": "shared", "hide_explicit": True, "count": 7}
