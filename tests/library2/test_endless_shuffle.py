"""shuffle without an end (core/library2/song_shuffle.py, songs/shuffle?after=):
every song that matches the view once, a batch at a time, then a new round."""

from __future__ import annotations

import pytest
from flask import Flask

from core.library2 import queries as Q
from core.library2 import song_shuffle
from core.library2.schema import ensure_library_v2_schema
from core.library2.song_shuffle import _Order, next_songs
from tests import lib2_seed


HAVE: list[int] = []   # the songs with a file


@pytest.fixture
def lib(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "shuffle.db"))
    ensure_library_v2_schema(c)
    HAVE[:] = [lib2_seed.track(c, f"Artist {i % 7}", f"Album {i % 9}", f"{'ABCD'[i % 4]} song {i}",
                              path=f"/m/{i}.{'flac' if i % 3 else 'mp3'}") for i in range(230)]
    for i in range(40):
        lib2_seed.track(c, "Nobody", "Wishlist", f"A wanted {i}", owned=False)
    c.commit()
    return c


def _round(c, *, seed="s", count=30, **kw):
    """every batch of one round"""
    batches, after = [], ""
    while after is not None:
        ids, after = next_songs(c, seed=seed, after=after, count=count, **kw)
        batches.append(ids)
        assert len(batches) < 100
    return batches


def _ids(batches):
    return [i for b in batches for i in b]


def test_the_order_has_every_id_once_and_a_way_back():
    order = _Order("seed", 6)
    ids = order.ids(range(order.size))
    assert sorted(ids.tolist()) == list(range(order.size))
    assert ids.tolist() != list(range(order.size))
    assert order.places(ids).tolist() == list(range(order.size))


def test_a_round_plays_every_song_once_in_batches(lib):
    batches = _round(lib)
    assert sorted(_ids(batches)) == sorted(HAVE)
    assert [len(b) for b in batches[:-1]] == [30] * (len(batches) - 1)


def test_another_seed_is_another_order_and_the_same_one_is_the_same(lib):
    assert _ids(_round(lib)) == _ids(_round(lib))
    assert _ids(_round(lib)) == _ids(_round(lib, count=7))
    assert _ids(_round(lib)) != _ids(_round(lib, seed="t"))
    # shuffled: hardly ever a song right after the one before it in the library
    a = _ids(_round(lib))
    assert sum(y == x + 1 for x, y in zip(a, a[1:], strict=False)) < 10


@pytest.mark.parametrize("view", [
    {"letter": "b"}, {"quality": "lossless"}, {"letter": "c", "quality": "lossless"},
    {"search": "song 1"}, {"search": "b"}, {"search": "Artist 3", "letter": "d"},
])
@pytest.mark.parametrize("walk", [song_shuffle.WALK_MAX, 0])
def test_a_filtered_view_plays_exactly_what_it_shows(lib, monkeypatch, view, walk):
    # walked or listed: the same songs in the same order
    walked = _ids(_round(lib, count=11, **view))
    monkeypatch.setattr(song_shuffle, "WALK_MAX", walk)
    got = _ids(_round(lib, count=11, **view))
    shown = [s["track_id"] for s in Q.list_songs(lib, limit=500, **view)["songs"]]
    assert sorted(got) == sorted(shown) and shown
    assert got == walked


def test_dupes_are_the_songs_with_copies(lib):
    twice = [lib2_seed.track(lib, "Artist 1", album, "Same song") for album in ("One", "Two")]
    lib.commit()
    assert sorted(_ids(_round(lib, dupes=True))) == sorted(twice)


def test_one_artist_with_the_songs_they_guest_on(lib):
    guest = lib2_seed.track(lib, "Someone else", "Theirs", "A duet", credit="Artist 3")
    lib.commit()
    artist = lib2_seed.artist(lib, "Artist 3")
    want = [t for i, t in enumerate(HAVE) if i % 7 == 3] + [guest]
    assert sorted(_ids(_round(lib, artist_id=artist, count=9))) == sorted(want)


def test_only_what_the_profile_may_play_and_full_batches_of_it(lib):
    ok = set(HAVE[::3])
    batches = _round(lib, count=10, allow=lambda ids: set(ids) & ok)
    assert sorted(_ids(batches)) == sorted(ok)
    assert all(len(b) == 10 for b in batches[:-1])


def test_songs_that_come_and_go_during_a_round_move_nobody_else(lib):
    first, after = next_songs(lib, seed="s", count=50)
    before = _ids(_round(lib))[50:]
    lib.execute("DELETE FROM lib2_track_files WHERE track_id = ?", (before[10],))
    new = [lib2_seed.track(lib, "Late", "Arrival", f"New {i}") for i in range(1000)]
    lib.commit()
    rest = []
    while after is not None:
        ids, after = next_songs(lib, seed="s", after=after, count=50)
        rest += ids
    assert [i for i in rest if i not in new] == [i for i in before if i != before[10]]
    assert not set(rest) & set(first)
    # the ones past the range it started with are in the next round
    assert set(new) <= set(_ids(_round(lib, seed="next", count=500)))


def test_an_empty_view_and_an_empty_library(lib, tmp_path):
    assert next_songs(lib, seed="s", search="nothing like this") == ([], None)
    c = lib2_seed.row_conn(str(tmp_path / "empty.db"))
    ensure_library_v2_schema(c)
    assert next_songs(c, seed="s") == ([], None)


@pytest.mark.parametrize("after", ["junk", "9", ".5", "99.1", "-1.-1", "5.x", "0"])
def test_a_place_that_makes_no_sense_starts_over(lib, after):
    assert next_songs(lib, seed="s", after=after, count=5) == next_songs(lib, seed="s", count=5)


def test_a_batch_reads_songs_by_their_id_and_stops(lib, monkeypatch):
    # a batch of a 400k library must not read the 400k: the walk is primary
    # key lookups, and it ends at WALK_MAX ids
    seen = []
    lib.set_trace_callback(seen.append)
    next_songs(lib, seed="s", count=5)
    walk = [s for s in seen if "json_each" in s and "lib2_tracks t" in s]
    lib.set_trace_callback(None)
    assert len(walk) == 1
    plan = " ".join(r[3] for r in lib.execute("EXPLAIN QUERY PLAN " + walk[0]))
    assert "SEARCH t USING INTEGER PRIMARY KEY" in plan and "SCAN t" not in plan


# ── the route ────────────────────────────────────────────────────────────

@pytest.fixture
def api(tmp_path, monkeypatch):
    from core.player.sources import music
    from database.music_database import MusicDatabase
    import api.library_v2 as lib2_api
    db = MusicDatabase(str(tmp_path / "music.db"))
    monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: db)
    monkeypatch.setattr(music, "_scope", lambda: "shared")
    monkeypatch.setattr(music, "hides_explicit", lambda: api_state["hide"])
    api_state = {"hide": False}
    app = Flask(__name__)
    lib2_api.register_library_v2_routes(app, get_database=lambda: db, config_get=lambda k, d=None: d)

    @app.before_request
    def _admin():
        from flask import g
        g.profile_id, g.is_admin, g.can_download = 1, True, True

    with db._get_connection() as conn:
        for i in range(30):
            lib2_seed.track(conn, "Artist", "Album", f"{'AB'[i % 2]} song {i}", explicit=int(i % 5 == 0))
        conn.commit()
    return app.test_client(), api_state


URL = "/api/library/v2/songs/shuffle"


def test_the_route_goes_on_until_every_song_was_handed_out(api):
    client, _ = api
    first = client.get(f"{URL}?after=0&count=12").get_json()
    assert set(first) == {"success", "songs", "seed", "next"} and first["success"]
    assert len(first["songs"]) == 12 and first["songs"][0]["file_path"]
    titles, body = [s["title"] for s in first["songs"]], first
    while body["next"] is not None:
        body = client.get(URL, query_string={
            "after": body["next"], "seed": first["seed"], "count": 12}).get_json()
        assert body["seed"] == first["seed"]
        titles += [s["title"] for s in body["songs"]]
    assert len(titles) == len(set(titles)) == 30


def test_the_route_takes_the_views_filters_and_hides_explicit_songs(api):
    client, state = api
    a_songs = {f"A song {i}" for i in range(0, 30, 2)}
    got = client.get(f"{URL}?after=0&count=100&letter=a").get_json()
    assert {s["title"] for s in got["songs"]} == a_songs and got["next"] is None
    state["hide"] = True
    got = client.get(f"{URL}?after=0&count=100&search=song&letter=a").get_json()
    assert {s["title"] for s in got["songs"]} == {f"A song {i}" for i in range(0, 30, 2) if i % 5}


def test_without_after_it_is_the_one_draw_it_was(api):
    client, _ = api
    a = client.get(f"{URL}?count=10&seed=day").get_json()
    assert set(a) == {"success", "songs"} and len(a["songs"]) == 10
    assert a == client.get(f"{URL}?count=10&seed=day").get_json()


@pytest.mark.parametrize("after", ["24.0", "24.123456789", "23.70368744177663"])
def test_a_range_far_too_big_for_the_library_ends(lib, monkeypatch, after):
    """the caller says how big the range is. 24 is 281 trillion places, nearly
    all of them empty, and the walk went past every one"""
    passed = []
    real = _Order.ids
    monkeypatch.setattr(_Order, "ids", lambda self, places: passed.append(len(places)) or real(self, places))
    ids, _ = next_songs(lib, seed="s", after=after, count=50)
    assert sum(passed) <= song_shuffle.PLACES_MAX + song_shuffle._STEP_MAX
    assert set(ids) <= set(HAVE)
    if after == "24.0":
        assert len(ids) == 50


@pytest.mark.parametrize("after", ["\u00b2.5", "5.\u00b2", "9" * 5000 + ".1", "5." + "9" * 40, "-1.2", "5", "."])
def test_nonsense_starts_the_round(lib, after):
    assert next_songs(lib, seed="s", after=after, count=20) == next_songs(lib, seed="s", count=20)
