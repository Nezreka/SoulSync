"""the guide's holiday channels (core/player/seasons.py)."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from core.player import seasons as S
from core.player.guide import channels as C


# ── the days ─────────────────────────────────────────────────────────────

def test_the_days_that_move_are_the_real_ones():
    assert [str(S.easter(y)) for y in (2024, 2025, 2026, 2027, 2038)] == [
        "2024-03-31", "2025-04-20", "2026-04-05", "2027-03-28", "2038-04-25"]
    assert [str(S.thanksgiving(y)) for y in (2023, 2024, 2025, 2026)] == [
        "2023-11-23", "2024-11-28", "2025-11-27", "2026-11-26"]
    # the first evening
    assert [str(S.hanukkah(y)) for y in (2022, 2023, 2024, 2025, 2026, 2027)] == [
        "2022-12-18", "2023-12-07", "2024-12-25", "2025-12-14", "2026-12-04", "2027-12-24"]


@pytest.mark.parametrize("day,on", [
    ("2026-12-22", ["christmas"]),
    ("2026-12-29", ["newyear", "christmas"]),        # the one still to come first
    ("2027-01-02", ["newyear", "christmas"]),
    ("2027-01-07", []),
    ("2026-11-20", ["thanksgiving", "christmas"]),
    ("2026-12-05", ["christmas", "hanukkah"]),
    ("2026-10-01", ["halloween"]),
    ("2026-11-02", []),
    ("2026-02-14", ["valentines"]),
    ("2026-06-01", []),
])
def test_a_holiday_is_on_around_its_day(day, on):
    assert [h.key for h in S.on_now(date.fromisoformat(day), "season")] == on


def test_always_and_off():
    assert S.on_now(date(2026, 6, 1), "off") == []
    order = [h.key for h in S.on_now(date(2026, 6, 1), "always")]
    assert len(order) == len(S.HOLIDAYS) and order[0] == "july4" and order[-1] == "easter"


def test_the_next_one_is_named():
    assert S.upcoming(date(2026, 12, 22)) == {"key": "newyear", "name": "New Year's", "from": "2026-12-27"}
    assert S.upcoming(date(2026, 6, 1))["name"] == "Fourth of July"
    assert S.upcoming(date(2026, 12, 31))["from"] == "2027-02-01"


# ── what belongs ─────────────────────────────────────────────────────────

XMAS, HALLOWEEN = S.BY_KEY["christmas"], S.BY_KEY["halloween"]


@pytest.mark.parametrize("key,title,year,story,yes", [
    ("christmas", "Christmas at Castle Hart", 2021, None, True),
    ("christmas", "Die Hard", 1988, "A cop takes on robbers in a tower.", True),
    ("christmas", "Die Hard", 2020, "Another film by that name.", False),
    ("christmas", "Tidings for the Season", 2025, "She embraces the holiday spirit and romance blooms.", True),
    ("christmas", "Morris from America", 2016, "A 13-year-old rapper (Markees Christmas) in Germany.", False),
    ("christmas", "The Ruins", 2008, "A leisurely Mexican holiday takes a turn for the worse.", False),
    ("christmas", "Santa Fe Trail", 1940, "Soldiers on the frontier.", False),
    ("halloween", "Halloween", 1978, None, True),
    ("halloween", "Terrifier", 2018, "On Halloween night a clown follows two friends.", True),
    ("easter", "Ready Player One", 2018, "A race to find his Easter Egg.", False),
    ("easter", "Hop", 2011, None, True),
    ("valentines", "Blue Valentine", 2010, "A marriage falls apart.", False),
    ("newyear", "Lunar New Year Love Story", 2024, "A family in Taipei.", False),
])
def test_films(key, title, year, story, yes):
    assert S.film_belongs(S.BY_KEY[key], title, year, story) is yes


@pytest.mark.parametrize("key,title,story,aired,yes", [
    ("christmas", "Father Christmas", None, "2020-05-01", True),        # a title says it whenever it aired
    ("christmas", "Holiday", "The team swaps bodies.", "1999-07-01", False),
    ("christmas", "1000 Joules", "The division's annual holiday toy drive.", "2018-12-06", True),
    ("christmas", "Kill the Alligator", "Homer takes the family on holiday to Florida.", "2018-12-06", False),
    ("christmas", "Good Santa", "Gifts for everyone.", None, True),
    ("halloween", "Treehouse of Horror XX", None, "2009-10-18", True),
    ("halloween", "Catfight", 'Drinks with her co-star from "Halloween," Jamie Lee.', "2015-12-01", False),
    ("halloween", "Party", "Things get spooky.", "2019-10-20", True),
    ("halloween", "Party", "Things get spooky.", "2019-03-20", False),
    ("thanksgiving", "Family Ties", "Turkey's president demands an answer.", "2017-11-15", False),
    ("thanksgiving", "I Bob Your Pardon", "They set out to save a turkey.", "2018-11-18", True),
    ("valentines", "Raising Hell", "Hiding from Valentine, the team looks for Magnus.", "2016-02-02", False),
    ("valentines", "I Love Lisa", "She sends him a Valentine card.", "1993-02-11", True),
    ("easter", "Giants", "From Egypt to Easter Island.", "2020-04-03", False),
    ("newyear", "Ultimatum", "Everyone posts their New Year’s resolutions.", "2011-01-20", True),
])
def test_episodes(key, title, story, aired, yes):
    assert S.episode_belongs(S.BY_KEY[key], title, story, aired) is yes


# ── the channels ─────────────────────────────────────────────────────────

MOVIE = ["id", "title", "year", "content_rating", "rating", "genre_ids", "studio"]
SHOW = ["id", "title", "content_rating", "genre_ids"]


@pytest.fixture
def library():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE movies (id INTEGER, title TEXT, year INTEGER, overview TEXT, has_file INTEGER);
        CREATE TABLE shows (id INTEGER, runtime_minutes INTEGER);
        CREATE TABLE episodes (id INTEGER, show_id INTEGER, season_number INTEGER, episode_number INTEGER,
            title TEXT, overview TEXT, air_date TEXT, runtime_minutes INTEGER, still_url TEXT, has_file INTEGER);
        INSERT INTO shows VALUES (1, 30), (2, 22), (3, 45);
    """)
    movies = []
    for i in range(1, 9):
        studio = "Hallmark Media" if i <= 3 else "Crown Media Productions" if i == 4 else "Pixar"
        movies.append([i, f"Weihnachten {i}", 1980 if i == 8 else 2020, "TV-G" if i <= 6 else "R", 6.0,
                       [1, 2] if i <= 6 else [2], studio])
        conn.execute("INSERT INTO movies VALUES (?, ?, ?, ?, 1)",
                     (i, f"Christmas {i}", 1980 if i == 8 else 2020, None))
    # owned, but this view can't see it
    conn.execute("INSERT INTO movies VALUES (50, 'Christmas Secret', 2020, NULL, 1)")
    movies.append([9, "Heat", 1995, "R", 8.3, [], None])
    conn.execute("INSERT INTO movies VALUES (9, 'Heat', 1995, 'A thief and a cop.', 1)")
    shows = [[1, "Family", "TV-PG", [3]], [2, "Grown", "TV-MA", []]]
    for show in (1, 2, 3):
        for n in range(1, 5):
            conn.execute("INSERT INTO episodes VALUES (?, ?, ?, ?, ?, NULL, '2019-12-10', ?, ?, 1)",
                         (show * 100 + n, show, 0 if n == 4 else n, 1, f"Xmas {n}", 0 if n == 1 else 40,
                          "x" if n == 2 else None))
    conn.execute("INSERT INTO episodes VALUES (199, 1, 9, 9, 'Christmas gone', NULL, NULL, 40, NULL, 0)")
    return conn, {"fields": {"movie": MOVIE, "show": SHOW}, "genres": {"1": "Romance", "2": "Comedy", "3": "Animation"},
                  "movies": movies, "shows": shows}


def test_christmas_channels_come_from_what_this_view_sees(library):
    conn, catalog = library
    got = {c["id"]: c for c in S.build(conn, catalog, date(2026, 12, 22))}
    assert list(got) == ["season-christmas-movies", "season-christmas-tv", "season-christmas-hallmark",
                         "season-christmas-romance", "season-christmas-kids",
                         # then a version for kids of each channel with films
                         "season-christmas-movies-kids", "season-christmas-hallmark-kids",
                         "season-christmas-romance-kids"]
    assert got["season-christmas-movies"]["movies"] == list(range(1, 9))       # not 50, not Heat
    assert got["season-christmas-movies"]["blurb"] == "8 films"
    assert got["season-christmas-hallmark"]["movies"] == [1, 2, 3, 4]
    tv = got["season-christmas-tv"]
    # not the show it can't see, nor the episode with no file; specials last
    assert [e[0] for e in tv["episodes"]] == [101, 102, 103, 104, 201, 202, 203, 204]
    assert tv["blurb"] == "8 episodes from 2 shows"
    assert tv["episodes"][0] == [101, 1, 1, 1800, "Xmas 1", 0, 1]              # the show's length stands in
    assert tv["episodes"][1] == [102, 2, 1, 2400, "Xmas 2", 1, 1]
    kids = got["season-christmas-kids"]
    assert kids["movies"] == [1, 2, 3, 4, 5, 6] and {e[6] for e in kids["episodes"]} == {1}
    assert kids["blurb"] == "6 films · 4 episodes from 1 show · PG and under"


def test_the_version_for_kids_is_the_same_channel_without_what_is_above_pg(library):
    conn, catalog = library
    for row, rating in zip(catalog["movies"], ["G", "PG", "TV-PG", "U", "PG-13", "TV-14", None, "Not Rated"], strict=False):
        row[3] = rating
    got = {c["id"]: c for c in S.build(conn, catalog, date(2026, 12, 22))}
    assert got["season-christmas-movies"]["movies"] == list(range(1, 9))
    kids = got["season-christmas-movies-kids"]
    # any country's rating; a film nobody rated isn't on it
    assert kids["movies"] == [1, 2, 3, 4] and kids["episodes"] == []
    assert (kids["name"], kids["blurb"]) == ("Christmas movies for kids", "4 films · PG and under")
    assert "season-christmas-romance-kids" not in got        # four are too few for that one
    assert "season-christmas-tv-kids" not in got             # the episodes are on Christmas for kids


def test_every_holiday_has_them(library):
    conn, catalog = library
    conn.execute("UPDATE movies SET title = '4th of July ' || id WHERE id < 9")
    conn.execute("UPDATE episodes SET title = 'Independence Day' WHERE show_id = 1")
    assert [c["id"] for c in S.build(conn, catalog, date(2026, 7, 2))] == [
        "season-july4-all", "season-july4-kids"]
    conn.execute("UPDATE episodes SET title = 'Independence Day' WHERE show_id = 2")
    assert [c["id"] for c in S.build(conn, catalog, date(2026, 7, 2))] == [
        "season-july4-movies", "season-july4-tv", "season-july4-kids", "season-july4-movies-kids"]


def test_a_view_with_nothing_above_pg_has_no_doubles(library):
    conn, catalog = library
    catalog["movies"] = [r for r in catalog["movies"] if r[3] == "TV-G"]
    catalog["shows"] = catalog["shows"][:1]
    assert [c["id"] for c in S.build(conn, catalog, date(2026, 12, 22))] == [
        "season-christmas-all", "season-christmas-hallmark", "season-christmas-romance", "season-christmas-kids"]


def test_a_thin_holiday_is_one_channel_and_an_empty_one_is_none(library):
    conn, catalog = library
    conn.execute("UPDATE episodes SET title = 'Easter Sunday' WHERE id IN (101, 102)")
    conn.execute("UPDATE movies SET title = 'Hop', year = 2011 WHERE id = 1")
    assert [(c["id"], c["name"], c["blurb"]) for c in S.build(conn, catalog, date(2026, 4, 1))] == [
        ("season-easter-all", "Easter", "1 film · 2 episodes from 1 show")]
    assert S.build(conn, catalog, date(2026, 7, 4)) == []
    assert S.build(conn, catalog, date(2026, 6, 1)) == []
    assert S.build(conn, catalog, date(2026, 12, 22), "off") == []


def test_a_love_story_is_a_valentines_film(library):
    conn, catalog = library
    for row in catalog["movies"][:6]:
        row[4] = 7.5
    got = S.build(conn, catalog, date(2026, 2, 10))
    assert got[0]["movies"] == [1, 2, 3, 4, 5, 6]


# ── on the guide ─────────────────────────────────────────────────────────

def _catalog():
    movies = [{"id": i, "title": f"M{i}", "year": 2000, "runtime_seconds": 6000, "has_poster": True,
               "has_backdrop": False} for i in range(1, 5)]
    shows = [{"id": 1, "title": "Show", "has_poster": True, "has_backdrop": True, "episodes": []}]
    return {"movies": movies, "shows": shows, "youtube": []}


def test_a_season_channel_airs_films_and_episodes_the_catalog_only_samples():
    c = C.season_channel({"id": "season-x-all", "name": "X", "blurb": "b", "movies": [1, 2, 77],
                          "episodes": [[9, 2, 3, 1500, "Pilot", 1, 1], [10, 1, 1, 1500, "No show", 0, 5]]}, _catalog())
    assert [i["key"] for i in c["pool"]] == ["movie:1", "movie:2", "episode:9"]
    assert c["pool"][2]["subtitle"] == "S2 E3 · Pilot" and c["kind"] == "season"
    assert C.season_channel({"id": "t", "name": "T", "movies": [1, 2], "episodes": []}, _catalog()) is None


def test_the_seasonal_ones_come_first_and_move_nobodys_number():
    base = [{"id": "a", "kind": "genre"}, {"id": "b", "kind": "network"}, {"id": "c", "kind": "music"}]
    plain = {c["id"]: c["number"] for c in C.number_channels(base)}
    season = [{"id": "s1", "kind": "season"}, {"id": "s2", "kind": "season"}]
    with_them = C.number_channels(base + season)
    assert [(c["id"], c["number"]) for c in with_them] == [("s1", 11), ("s2", 12), ("b", 101), ("a", 102), ("c", 103)]
    assert {c["id"]: c["number"] for c in with_them if c["kind"] != "season"} == plain


# ── the routes ───────────────────────────────────────────────────────────

@pytest.fixture
def guide(library, tmp_path, monkeypatch):
    from flask import Flask

    import api.player as player_api
    from core.player import guide_day
    from database.player_database import PlayerDatabase
    conn, catalog = library
    db = PlayerDatabase(str(tmp_path / "player.db"))
    state = {"view": (True, True, True, None), "admin": True, "catalog": catalog, "day": "2026-12-22", "builds": 0}

    class Kept:
        """the library's connection, closed after every read by the route"""
        def __getattr__(self, name):
            return getattr(conn, name)

        def close(self):
            state["builds"] += 1

    monkeypatch.setattr(player_api, "player_db", lambda: db)
    monkeypatch.setattr(player_api, "get_video_db", lambda: type("V", (), {"_get_connection": lambda _s: Kept()})())
    monkeypatch.setattr(player_api, "_video_view", lambda: state["view"])
    monkeypatch.setattr(player_api, "_is_player_admin", lambda: state["admin"])
    monkeypatch.setattr(player_api, "_read_catalog", lambda *a, **k: None)
    monkeypatch.setattr(player_api, "shape_video_catalog", lambda _raw, movies, shows, _yt, cap, _anime=frozenset(): {
        **state["catalog"], "movies": [m for m in state["catalog"]["movies"] if movies and (cap is None or m[3] == cap)],
        "shows": state["catalog"]["shows"] if shows and cap is None else []})
    monkeypatch.setattr(guide_day, "today", lambda *_a: state["day"])
    app = Flask(__name__)
    app.secret_key = "t"
    app.register_blueprint(player_api.create_blueprint())
    client = app.test_client()
    with client.session_transaction() as s:
        s["profile_id"] = 1
    return client, state


def _ids(client):
    r = client.get("/api/player/guide/seasons")
    assert r.status_code == 200
    return [c["id"] for c in r.get_json()["channels"]]


def test_the_route_answers_for_this_view_and_keeps_the_days_answer(guide):
    client, state = guide
    first = _ids(client)
    assert "season-christmas-tv" in first and state["builds"] == 1
    assert _ids(client) == first and state["builds"] == 1                    # kept, not made again
    # a kids cap has its own: only what it sees
    state["view"] = (True, True, True, "TV-G")
    kids = client.get("/api/player/guide/seasons").get_json()["channels"]
    assert {i for c in kids for i in c["movies"]} == {1, 2, 3, 4, 5, 6} and not any(c["episodes"] for c in kids)
    # and the day moves on
    state.update(view=(True, True, True, None), day="2027-01-20")
    assert _ids(client) == []


def test_only_an_admin_says_when_they_are_on(guide):
    client, state = guide
    assert client.get("/api/player/guide/seasons/config").get_json() == {
        "success": True, "mode": "season", "on": ["Christmas"],
        "next": {"key": "newyear", "name": "New Year's", "from": "2026-12-27"}, "can_edit": True}
    assert client.put("/api/player/guide/seasons/config", json={"mode": "sometimes"}).status_code == 400
    assert client.put("/api/player/guide/seasons/config", json={}).status_code == 400
    r = client.put("/api/player/guide/seasons/config", json={"mode": "off"})
    assert r.status_code == 200 and r.get_json()["on"] == [] and _ids(client) == []
    state["admin"] = False
    assert client.put("/api/player/guide/seasons/config", json={"mode": "always"}).status_code == 403
    assert client.get("/api/player/guide/seasons/config").get_json()["mode"] == "off"


def test_a_failed_read_is_a_guide_without_them(guide, monkeypatch):
    client, _state = guide
    monkeypatch.setattr(S, "build", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("locked")))
    assert _ids(client) == []
