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
    """the picker answers these, less the ones the profile may not play"""
    from core.analysis import sonic
    from core.radio import smart
    monkeypatch.setattr(sonic, "in_index", lambda db, tid: bool(ids))
    monkeypatch.setattr(smart, "pick", lambda db, seeds, *, allow, **k: [{"id": i} for i in ids if i in allow(ids)])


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


def test_a_radio_that_is_going_carries_on_from_the_last_songs(mdb, lib, monkeypatch):
    from core.radio import smart
    seen = {}

    def pick(db, seeds, **k):
        seen.update(k, seeds=seeds)
        return []
    monkeypatch.setattr(smart, "pick", pick)
    out = _run(mdb, lib["Geyser"], hide_explicit=False, recent=[lib["Kyoto"], lib["ICU"]],
               exclude=[lib["Nobody"]])
    assert seen["seeds"] == [lib["Kyoto"], lib["ICU"], lib["Geyser"]] and seen["anchor"] == lib["Geyser"]
    assert seen["exclude"] == [lib["Nobody"]]
    # the top-up doesn't bring back what's queued either
    assert sorted(t["title"] for t in out["tracks"]) == ["Two Slow Dancers", "Washing Machine Heart"]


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
    from core.radio import smart

    def boom(*a, **k):
        raise RuntimeError("no analysis tables yet")
    monkeypatch.setattr(smart, "pick", boom)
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
    with app.test_request_context("/api/player/music/radio/5?count=7&recent=9,8,x&exclude=1,2"):
        fn = AP.music_track_radio
        while hasattr(fn, "__wrapped__"):
            fn = fn.__wrapped__
        resp = fn(5)
    body = resp.get_json()
    assert body["success"] is True and body["kind"] == "sonic"
    assert seen == {"tid": 5, "scope": "shared", "hide_explicit": True, "count": 7,
                    "recent": [9, 8], "exclude": [1, 2], "profile_id": 1}


# ── sonic adventure ──────────────────────────────────────────────────────

def _path(monkeypatch, ids):
    from core.analysis import sonic
    monkeypatch.setattr(sonic, "sonic_adventure",
                        lambda db, a, b, **k: [{"track_id": i, "step": n} for n, i in enumerate(ids)])


def _go(mdb, a, b, **kw):
    with mdb._get_connection() as conn:
        return radio.adventure(conn, mdb, a, b, scope="shared", **kw)


def test_an_adventure_walks_from_one_song_to_the_other(mdb, lib, monkeypatch):
    _path(monkeypatch, [lib["Geyser"], lib["Nobody"], lib["Kyoto"], lib["ICU"]])
    out = _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=False)
    assert out["kind"] == "adventure" and out["reason"] is None
    assert [t["title"] for t in out["tracks"]] == ["Geyser", "Nobody", "Kyoto", "ICU"]
    assert out["tracks"][2]["artist"] == "Phoebe Bridgers"


def test_a_step_this_profile_may_not_play_is_left_out(mdb, lib, monkeypatch):
    _path(monkeypatch, [lib["Geyser"], lib["Explicit"], lib["NoFile"], lib["Kyoto"], lib["ICU"]])
    out = _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=True)
    assert [t["title"] for t in out["tracks"]] == ["Geyser", "Kyoto", "ICU"]


def test_an_end_it_may_not_play_is_no_adventure(mdb, lib, monkeypatch):
    _path(monkeypatch, [lib["Geyser"], lib["Explicit"]])
    out = _go(mdb, lib["Geyser"], lib["Explicit"], hide_explicit=True)
    assert out == {"kind": "none", "reason": "not_playable", "tracks": []}


def test_songs_the_analysis_hasnt_reached_say_so(mdb, lib, monkeypatch):
    _path(monkeypatch, [])
    out = _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=False)
    assert out == {"kind": "none", "reason": "not_analysed", "tracks": []}


def test_the_adventure_route_wires_scope_and_steps(mdb, lib, monkeypatch):
    import api.player as AP
    seen = {}

    def fake(conn, db, a, b, **kw):
        seen.update(kw, a=a, b=b)
        return {"kind": "adventure", "reason": None, "tracks": []}
    monkeypatch.setattr(radio, "adventure", fake)
    monkeypatch.setattr("core.player.sources.music._scope", lambda: "shared")
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    from flask import Flask
    app = Flask(__name__)
    fn = AP.music_sonic_adventure
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    with app.test_request_context("/api/player/music/adventure?from=3&to=9&steps=10&avoid=4,5"):
        body = fn().get_json()
    assert body["success"] is True and body["kind"] == "adventure"
    assert seen == {"a": 3, "b": 9, "scope": "shared", "hide_explicit": True, "steps": 10,
                    "avoid": [4, 5], "profile_id": 1}
    with app.test_request_context("/api/player/music/adventure?from=3"):
        resp = fn()
    assert resp[1] == 400


def _copy(mdb, lib, title):
    """the same song on another release (a deluxe edition)"""
    al = _x(mdb, "INSERT INTO lib2_albums (primary_artist_id, title, year) VALUES (?, 'Punisher (Deluxe)', 2021)",
            (lib["phoebe"],))
    return _song(mdb, al, title, 1)


def test_a_song_on_two_releases_is_in_the_radio_once(mdb, lib, monkeypatch):
    kyoto2 = _copy(mdb, lib, "Kyoto")
    order = ["Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite", "Halloween",
             "Moon Song", "ICU", "I Know The End"]
    _sonic(monkeypatch, [lib["Kyoto"], kyoto2, *[lib[t] for t in order[1:]]])
    titles = [t["title"] for t in _run(mdb, lib["Geyser"], hide_explicit=False)["tracks"]]
    assert titles == order


def test_the_seeds_other_copy_is_not_queued_after_it(mdb, lib, monkeypatch):
    kyoto2 = _copy(mdb, lib, "Kyoto")
    rest = ["Garden Song", "Savior Complex", "Chinese Satellite", "Halloween", "Moon Song", "ICU",
            "I Know The End", "Nobody"]
    _sonic(monkeypatch, [kyoto2, *[lib[t] for t in rest]])
    titles = [t["title"] for t in _run(mdb, lib["Kyoto"], hide_explicit=False)["tracks"]]
    assert "Kyoto" not in titles and titles == rest


def test_an_adventure_has_each_song_once_and_ends_on_the_destination(mdb, lib, monkeypatch):
    kyoto2 = _copy(mdb, lib, "Kyoto")
    icu2 = _copy(mdb, lib, "ICU")
    _path(monkeypatch, [lib["Geyser"], lib["Kyoto"], kyoto2, icu2, lib["Nobody"], lib["ICU"]])
    out = _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=False)
    assert [t["title"] for t in out["tracks"]] == ["Geyser", "Kyoto", "Nobody", "ICU"]
    assert out["tracks"][-1]["track_id"] == lib["ICU"]


def test_an_adventure_analyses_its_two_songs_when_the_job_hasnt(mdb, lib, monkeypatch):
    """the start and the end are analysed on the spot when the background job
    hasn't reached them; nothing else is (at most two per request)"""
    from core.analysis import sonic
    from core.analysis import worker as W
    done = []
    monkeypatch.setattr(sonic, "in_index", lambda db, tid: tid in done)
    monkeypatch.setattr(W, "analyze_now", lambda db, tid, **k: done.append(tid) or True)
    _path(monkeypatch, [lib["Geyser"], lib["Kyoto"], lib["ICU"]])
    out = _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=False)
    assert out["kind"] == "adventure"
    assert done == [lib["Geyser"], lib["ICU"]]
    # already in the index: nothing analysed again
    _go(mdb, lib["Geyser"], lib["ICU"], hide_explicit=False)
    assert done == [lib["Geyser"], lib["ICU"]]


def test_a_radio_analyses_its_seed_but_never_a_song_the_profile_cant_play(mdb, lib, monkeypatch):
    from core.analysis import sonic
    from core.analysis import worker as W
    done = []
    monkeypatch.setattr(sonic, "in_index", lambda db, tid: False)
    monkeypatch.setattr(W, "analyze_now", lambda db, tid, **k: done.append(tid) or True)
    _sonic(monkeypatch, [])
    _run(mdb, lib["Geyser"], hide_explicit=False)
    assert done == [lib["Geyser"]]
    done.clear()
    _run(mdb, lib["Explicit"], hide_explicit=True)
    assert done == []


# ── from an album, an artist, a playlist ─────────────────────────────────

def _set(mdb, kind, ref, **kw):
    seed = kw.pop("rng", 1)
    with mdb._get_connection() as conn:
        return radio.set_radio(conn, mdb, kind, ref, scope="shared", rng=random.Random(seed), **kw)


def _seeds_seen(monkeypatch, answer=()):
    from core.analysis import sonic
    from core.radio import smart
    seen = {}

    def pick(db, seeds, *, allow, **k):
        seen.update(k, seeds=list(seeds))
        return [{"id": i} for i in answer if i in allow(answer)]
    monkeypatch.setattr(sonic, "in_index", lambda db, tid: True)
    monkeypatch.setattr(smart, "pick", pick)
    return seen


def _titles(out):
    return [t["title"] for t in out["tracks"]]


def test_an_albums_radio_opens_with_one_of_its_songs_and_counts_them_alike(mdb, lib, monkeypatch):
    punisher = ["Kyoto", "Garden Song", "Savior Complex", "Chinese Satellite", "Halloween", "Moon Song",
                "ICU", "I Know The End"]
    seen = _seeds_seen(monkeypatch, [lib[t] for t in ("Geyser", "Nobody", "Two Slow Dancers")])
    with mdb._get_connection() as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (lib["Kyoto"],)).fetchone()[0]
    out = _set(mdb, "album", album, hide_explicit=True, count=20)
    # every song of it this profile may play, and each as much as the next
    assert sorted(seen["seeds"]) == sorted(lib[t] for t in punisher) and seen["even"] is True
    assert out["seed"]["track_id"] == seen["seeds"][0] and out["kind"] == "sonic"
    assert _titles(out)[:3] == ["Geyser", "Nobody", "Two Slow Dancers"]
    openers = {_set(mdb, "album", album, hide_explicit=True, rng=n)["seed"]["title"] for n in range(20)}
    assert len(openers) > 3


def test_a_thin_radio_from_an_album_goes_on_with_its_own_songs(mdb, lib, monkeypatch):
    _sonic(monkeypatch, [])
    with mdb._get_connection() as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (lib["Geyser"],)).fetchone()[0]
    out = _set(mdb, "album", album, hide_explicit=False)
    assert out["kind"] == "artist"
    assert sorted([out["seed"]["title"], *_titles(out)]) == ["Geyser", "Nobody", "Two Slow Dancers",
                                                             "Washing Machine Heart"]


def test_an_artists_radio_starts_from_what_you_play_most_of_theirs(mdb, lib, monkeypatch):
    seen = _seeds_seen(monkeypatch)
    monkeypatch.setattr(radio, "ARTIST_TOP", 2)
    _x(mdb, "UPDATE lib2_tracks SET play_count = 9 WHERE id IN (?, ?)", (lib["ICU"], lib["Kyoto"]))
    _set(mdb, "artist", lib["phoebe"], hide_explicit=False)
    assert sorted(seen["seeds"]) == sorted([lib["ICU"], lib["Kyoto"]])


def _playlist(mdb, *titles, profile=1):
    return mdb.mirror_playlist("spotify", f"x{titles}", "Mixed", [
        {"track_name": t, "artist_name": a, "album_name": "", "position": n}
        for n, (t, a) in enumerate(titles)], profile_id=profile)


def test_a_playlists_radio_is_this_profiles_and_leaves_blocked_artists_out(mdb, lib, monkeypatch):
    seen = _seeds_seen(monkeypatch)
    pid = _playlist(mdb, ("Geyser", "Mitski"), ("Kyoto", "Phoebe Bridgers"), ("Not Here", "Nobody Known"))
    _set(mdb, "playlist", pid, hide_explicit=False)
    assert sorted(seen["seeds"]) == sorted([lib["Geyser"], lib["Kyoto"]])
    _x(mdb, "UPDATE lib2_artists SET name_key = 'mitski' WHERE id = ?", (lib["mitski"],))
    mdb.add_blocklist_entry(1, "artist", "Mitski")
    _set(mdb, "playlist", pid, hide_explicit=False)
    assert seen["seeds"] == [lib["Kyoto"]]
    # someone else's playlist has no radio here
    assert _set(mdb, "playlist", pid, hide_explicit=False, profile_id=2) == {
        "kind": "none", "seed": None, "tracks": []}


def test_a_broken_index_still_answers_with_the_albums_songs(mdb, lib, monkeypatch):
    from core.radio import smart

    def boom(*a, **k):
        raise RuntimeError("no analysis tables yet")
    monkeypatch.setattr(smart, "pick", boom)
    with mdb._get_connection() as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id = ?", (lib["Geyser"],)).fetchone()[0]
    assert len(_set(mdb, "album", album, hide_explicit=False)["tracks"]) == 3


def test_the_set_route_wires_the_profile_through(mdb, lib, monkeypatch):
    import api.player as AP
    seen = {}

    def fake(conn, db, kind, ref, **kw):
        seen.update(kw, kind=kind, ref=ref)
        return {"kind": "sonic", "seed": None, "tracks": []}
    monkeypatch.setattr(radio, "set_radio", fake)
    monkeypatch.setattr("core.player.sources.music._scope", lambda: "shared")
    monkeypatch.setattr("core.player.sources.music.hides_explicit", lambda: True)
    monkeypatch.setattr(AP, "_profile", lambda: 4)
    from flask import Flask
    app = Flask(__name__)
    fn = AP.music_set_radio
    while hasattr(fn, "__wrapped__"):
        fn = fn.__wrapped__
    with app.test_request_context("/api/player/music/radio/album/5?count=7"):
        assert fn("album", 5).get_json() == {"success": True, "kind": "sonic", "seed": None, "tracks": []}
    assert seen == {"kind": "album", "ref": 5, "scope": "shared", "hide_explicit": True, "count": 7, "profile_id": 4}
    with app.test_request_context("/api/player/music/radio/movie/5"):
        assert fn("movie", 5)[1] == 400
