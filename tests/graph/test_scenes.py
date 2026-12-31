"""the smaller maps: your watchlist, a genre, and outward from one artist"""

import json
from contextlib import closing

import numpy as np
import pytest

from core.graph import genre_shelf, scenes
from core.graph.who import look_up, picture_of
from core.graph.workshop import Workshop
from database.music_database import MusicDatabase
from tests.graph import world


@pytest.fixture()
def conn(tmp_path):
    with closing(MusicDatabase(str(tmp_path / "music.db"))._get_connection()) as conn:
        yield conn


def _apart(found):
    at = np.array([(a["x"], a["y"]) for a in found["artists"]])
    size = np.array([a["size"] for a in found["artists"]])
    far = np.sqrt(((at[:, None] - at[None]) ** 2).sum(2)) - size[:, None] - size[None]
    np.fill_diagonal(far, 99)
    return far.min()


def _names(found, *roles):
    return {a["name"] for a in found["artists"] if not roles or a["role"] in roles}


# ── somebody ────────────────────────────────────────────────────────────────

def test_an_artist_is_found_wherever_they_are_known(conn):
    ids = world.library(conn, have=1)
    world.watch(conn, "Watched Only", itunes_artist_id="55")
    world.cached(conn, "Cached Only", "techno", entity="9", image="https://p/9.jpg")
    chart = world.chart()
    assert look_up(conn, "iron anvil", chart=chart).artist == ids["Iron Anvil"]
    assert look_up(conn, artist=ids["Blue Alto"]).name == "Blue Alto"
    watched = look_up(conn, "watched only")
    assert watched.name == "Watched Only" and watched.watched and watched.ids == {"itunes": "55"}
    cached = look_up(conn, "CACHED ONLY")
    assert cached.name == "Cached Only" and cached.genre == "Techno" and cached.image == "https://p/9.jpg"
    assert look_up(conn, "Soft Jar", chart=chart).known >= 0
    assert look_up(conn, "Nobody Ever", chart=chart) is None and look_up(conn, " ") is None


def test_a_picture_is_their_photo_or_one_of_their_covers(conn):
    world.cached(conn, "With Photo", image="https://p/1.jpg")
    world.cached(conn, "On Deezer", entity="42")
    conn.execute("INSERT INTO metadata_cache_entities (entity_type, entity_id, source, name, artist_name, image_url, raw_json) "
                 "VALUES ('album', 'a1', 'itunes', 'LP', 'Only Covers', 'https://p/lp.jpg', '{}')")
    assert picture_of(conn, "with photo") == "https://p/1.jpg"
    assert "42" in picture_of(conn, "On Deezer")
    assert picture_of(conn, "Only Covers") == "https://p/lp.jpg"
    assert picture_of(conn, "Nobody") is None


# ── the watchlist ───────────────────────────────────────────────────────────

def test_the_watchlist_shows_who_you_watch_and_who_is_like_them(conn):
    world.watch(conn, "Iron Anvil", spotify_artist_id="sp1")
    second = world.watch(conn, "Not Matched Yet")
    world.watch(conn, "Theirs", profile=2)
    world.similar(conn, "sp1", "Iron Bell", "Somebody Else")
    world.similar(conn, str(second), "Friend Of Theirs", image_url="https://p/f.jpg")
    owned = world.own(conn, "Iron Bell", "metal")
    found = scenes.watchlist(conn, 1, chart=world.chart())
    assert found["watched"] == 2 and _names(found, "watched") == {"Iron Anvil", "Not Matched Yet"}
    like = _names(found, "like")
    assert {"Iron Bell", "Somebody Else", "Friend Of Theirs"} <= like and "Theirs" not in like
    assert set(world.METAL[1:]) <= like and _apart(found) > -.1
    by_name = {a["name"]: a for a in found["artists"]}
    assert by_name["Iron Bell"]["id"] == owned and by_name["Friend Of Theirs"]["pic"] == "https://p/f.jpg"
    assert found["genres"][by_name["Iron Anvil"]["genre"]] == "Metal"       # from the company they keep


def test_an_empty_watchlist_says_so(conn):
    assert scenes.watchlist(conn, 1)["state"] == "empty"


def test_somebody_blocked_is_on_no_map(conn):
    world.watch(conn, "Iron Anvil", spotify_artist_id="sp1")
    world.similar(conn, "sp1", "Iron Bell", "Iron Crown", "Some Rapper")
    conn.execute("UPDATE similar_artists SET genres = '[\"rap\"]' WHERE similar_artist_name = 'Some Rapper'")

    def hides(who):
        return who.name == "Iron Bell" or "rap" in who.tags
    chart = world.chart()
    found = scenes.watchlist(conn, 1, chart=chart, hides=hides)
    assert not {"Iron Bell", "Some Rapper"} & _names(found) and "Iron Crown" in _names(found)
    assert max(found["links"]["a"] + found["links"]["b"]) < len(found["artists"])
    outward = scenes.explore(conn, look_up(conn, "Iron Anvil", chart=chart), chart=chart, hides=hides)
    assert not {"Iron Bell", "Some Rapper"} & _names(outward)
    rows = [{"name": n, "key": n.casefold(), "tags": ["metal"]} for n in world.METAL]
    assert "Iron Bell" not in _names(scenes.genre(conn, "Metal", scenes.genre_people(rows), hides=hides))


def test_the_watchlist_is_drawn_again_when_it_changed(conn):
    before = scenes.watchlist_mark(conn, 1)
    world.watch(conn, "Theirs", profile=2)
    assert scenes.watchlist_mark(conn, 1) == before
    world.watch(conn, "Iron Anvil")
    assert scenes.watchlist_mark(conn, 1) != before


# ── outward from one artist ─────────────────────────────────────────────────

def test_exploring_works_for_somebody_nobody_ever_asked_about(conn):
    """it used to need a row filed under the artist, and found nothing for most"""
    chart = world.chart()
    found = scenes.explore(conn, look_up(conn, "Iron Anvil", chart=chart), chart=chart)
    assert found["state"] == "ready" and found["artists"][0]["role"] == "center"
    assert _names(found, "ring1") == set(world.METAL[1:]) or set(world.METAL[1:]) <= _names(found)
    assert _apart(found) > -.05


def test_the_second_ring_stands_behind_who_led_there(conn):
    world.cached(conn, "Center", "rock", source="spotify", entity="c")
    world.similar(conn, "c", "North", "South")
    conn.execute("UPDATE similar_artists SET similar_artist_spotify_id = 'n' WHERE similar_artist_name = 'North'")
    world.similar(conn, "n", "Far North", "South", "Center")
    found = scenes.explore(conn, look_up(conn, "Center"))
    who = {a["name"]: a for a in found["artists"]}
    assert _names(found, "ring1") == {"North", "South"} and _names(found, "ring2") == {"Far North"}
    north, far = (np.array([who[n]["x"], who[n]["y"]]) for n in ("North", "Far North"))
    assert np.hypot(*far) > np.hypot(*north) and np.dot(far, north) / np.hypot(*far) / np.hypot(*north) > .99
    pairs = {(found["artists"][a]["name"], found["artists"][b]["name"])
             for a, b in zip(found["links"]["a"], found["links"]["b"], strict=True)}
    assert ("Center", "North") in pairs and ("North", "Far North") in pairs


def test_a_crowded_first_ring_stands_in_two_rows_and_nobody_touches(conn):
    world.cached(conn, "Center", "rock", source="spotify", entity="c")
    ring = [f"Near {i}" for i in range(24)]
    world.similar(conn, "c", *ring)
    conn.execute("UPDATE similar_artists SET similar_artist_spotify_id = 'n3' WHERE similar_artist_name = 'Near 3'")
    world.similar(conn, "n3", *[f"Far {i}" for i in range(12)])
    found = scenes.explore(conn, look_up(conn, "Center"))
    first = [np.hypot(a["x"], a["y"]) for a in found["artists"] if a["role"] == "ring1"]
    far = [np.hypot(a["x"], a["y"]) for a in found["artists"] if a["role"] == "ring2"]
    assert len({round(r, 1) for r in first}) == 2 and max(first) < min(far)
    assert _apart(found) > -.05
    # nobody knows what they play: they have the colour of the artist they came from
    assert {a["genre"] for a in found["artists"]} == {found["genres"].index("Rock")}


def test_nobody_like_them_is_an_empty_map(conn):
    world.cached(conn, "Alone", "rock")
    assert scenes.explore(conn, look_up(conn, "Alone")) == {"state": "empty", "kind": "explore", "name": "Alone"}


# ── genres ──────────────────────────────────────────────────────────────────

@pytest.fixture()
def shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(genre_shelf, "folder", lambda: tmp_path)
    return tmp_path


def _fill(conn):
    for name in world.METAL:
        world.cached(conn, name, "thrash metal", "metal")
    for i in range(6):
        world.similar(conn, f"s{i}", world.JAZZ[i], image_url=f"https://p/{i}.jpg", genres=json.dumps(["Jazz", "Soul"]))
    for i in range(8):
        world.cached(conn, f"Speaker {i}", "Self Development")


def test_everybody_known_is_on_the_shelf_of_each_of_their_genres(conn, shelf):
    _fill(conn)
    index = genre_shelf.build(conn, world.chart())
    assert {g["name"]: g["count"] for g in index["genres"]} == {"Metal": 10, "Jazz": 6, "R&B": 6}
    metal = genre_shelf.people_of(index, "Metal")
    assert [p["name"] for p in metal] == world.METAL        # best known first
    assert genre_shelf.people_of(index, "Jazz")[0]["pic"].startswith("https://p/")
    assert genre_shelf.people_of(index, "Polka") is None
    again = genre_shelf.build(conn, None)
    assert [p.name for p in shelf.glob("genres-*")] == [again["folder"]]


def test_a_genre_map_has_yours_first_and_says_how_many_there_are(conn, shelf):
    _fill(conn)
    owned = world.own(conn, "Iron Jaw", "metal")
    world.watch(conn, "Iron Isle")
    people = scenes.genre_people(genre_shelf.people_of(genre_shelf.build(conn, world.chart()), "Metal"))
    found = scenes.genre(conn, "Metal", people, chart=world.chart(), most=4)
    assert found["total"] == 10 and found["mine"] == 2
    assert _names(found) == {"Iron Jaw", "Iron Isle", "Iron Anvil", "Iron Bell"}
    who = {a["name"]: a for a in found["artists"]}
    assert who["Iron Jaw"]["id"] == owned and who["Iron Isle"]["watched"]
    assert found["genres"] == ["Thrash Metal"] and _apart(found) > -.1


def test_one_artist_spelled_three_ways_is_on_the_shelf_once(conn, shelf):
    world.cached(conn, "Jay Zed", "rap", entity="1")
    for source, name in (("spotify", "JAY-ZED"), ("itunes", "JAY-ZED"), ("discogs", "Ja\u00ff-Zed")):
        world.cached(conn, name, "hip hop", source=source, entity=f"{source}-id")
    for i in range(5):
        world.cached(conn, f"MC {i}", "rap")
    rap = genre_shelf.people_of(genre_shelf.build(conn), "Hip-Hop")
    assert [p["name"] for p in rap if "ay" in p["name"].casefold()[:3]] == ["JAY-ZED"]     # as most write it


def test_a_corner_of_a_genre_is_only_named_when_enough_of_it_say_so(conn, shelf):
    def called(*tagged):
        chart = world.chart()
        people = [scenes.Who(name, known=chart.find(name), tags=["Rap", *(["boom bap"] if name in tagged else [])])
                  for name in world.METAL + world.JAZZ]
        found = scenes.genre(conn, "Hip-Hop", people, chart=chart)
        return found["islands"][next(a["group"] for a in found["artists"] if a["name"] == world.METAL[0])]

    assert called(*world.METAL[:5])["genre"] == "Boom Bap"
    island = called(world.METAL[4])
    assert island["genre"] is None and len(island["top"]) == 3       # it goes by who's known best there


# ── made in the background ──────────────────────────────────────────────────

def test_a_map_is_made_once_and_remembered():
    made = []
    shop = Workshop("test", patience=5)
    assert shop.ask("a", "1", lambda tell: made.append(1) or {"n": 1}) == ("ready", {"n": 1})
    assert shop.ask("a", "1", lambda tell: made.append(2) or {"n": 2}) == ("ready", {"n": 1})
    assert made == [1]


def test_an_old_map_is_shown_while_the_new_one_is_made():
    import threading
    go = threading.Event()
    shop = Workshop("test", patience=5)
    shop.ask("a", "1", lambda tell: "old")

    def make(tell):
        go.wait(5)
        return "new"
    assert shop.ask("a", "2", make) == ("ready", "old")
    job = shop._jobs["a"]
    go.set()
    assert job.done.wait(5) and shop.ask("a", "2", make) == ("ready", "new")


def test_a_slow_map_says_how_far_and_a_broken_one_why():
    import threading
    go, told = threading.Event(), threading.Event()
    shop = Workshop("test", patience=0)

    def make(tell):
        tell(.4)
        told.set()
        go.wait(5)
        raise ValueError("no such genre")
    shop.ask("a", "1", make)
    assert told.wait(5) and shop.ask("a", "1", make) == ("building", .4)
    job = shop._jobs["a"]
    go.set()
    assert job.done.wait(5) and shop.ask("a", "1", make) == ("failed", "no such genre")
    assert "a" not in shop._jobs        # the next one who asks gets another try
