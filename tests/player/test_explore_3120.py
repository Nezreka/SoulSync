"""explore in the player (#3120): cards you can walk into, closest to what you
play first, and each one opens as a mix"""

from datetime import date, datetime

import pytest
from flask import Flask, g

pytest.importorskip("numpy")

import api.player as player_api
from core.discovery import explore_cards as E
from core.discovery import taste_map as T
from core.player import discovery as D
from core.player import explore as X
from tests.discovery.test_taste_map_3120 import JAZZ, ROCK, chart
from tests.player.test_discover_playlists import _play, _x, mdb  # noqa: F401

NOON = datetime(2026, 12, 29, 12, 0)
METAL = "movement-british-metal"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(X, "_behind", lambda job: job())     # no thread outlives a test
    for kept in (X._tastes, X._shelves, X._reading):
        kept.clear()
    monkeypatch.setattr(T, "current", lambda: None)
    # nothing here asks a service: what was asked for is listed instead
    monkeypatch.setattr("core.personalized.recipe_circle.best_known", lambda names, until=None: {})
    monkeypatch.setattr("core.lastfm_fallback.deezer_artist_picture", lambda name, remembered_only=False: "")


@pytest.fixture
def pdb(tmp_path, monkeypatch):
    from database.player_database import PlayerDatabase
    d = PlayerDatabase(str(tmp_path / "player.db"))
    monkeypatch.setattr("database.player_database.get_player_database", lambda: d)
    return d


@pytest.fixture
def on_the_map(monkeypatch):
    p = chart(ROCK, JAZZ)
    c = T.TasteMap(p["vectors"], p["mbids"], p["listeners"], ROCK + JAZZ)
    monkeypatch.setattr(T, "current", lambda: c)
    return c


def own(db, name, songs=3, file=True):
    aid = _x(db, "INSERT INTO lib2_artists (name, name_key) VALUES (?, ?)", (name, X.artist_name_key(name)))
    al = _x(db, "INSERT INTO lib2_albums (primary_artist_id, title) VALUES (?, 'Album')", (aid,))
    ids = []
    for n in range(songs):
        tid = _x(db, "INSERT INTO lib2_tracks (album_id, title, track_number, duration) VALUES (?, ?, ?, 180000)",
                 (al, f"{name} {n}", n + 1))
        if file:
            _x(db, "INSERT INTO lib2_track_files (track_id, path, format, is_primary, file_state) "
                   "VALUES (?, ?, 'flac', 1, 'active')", (tid, f"/m/{tid}.flac"))
        ids.append(tid)
    return aid, ids


def plays(db, name, tid=None, times=4, profile_id=1):
    for _ in range(times):
        _play(db, tid, name, profile_id)


def by_id(feed):
    return {c["id"]: c for c in feed["cards"]}


def test_every_card_can_be_told_apart():
    assert len(E.BY_ID) == len(E.CARDS)
    names = dict(E.GENRES)
    for c in E.CARDS:
        assert D.KEY_RE.match("explore-" + c.id) and c.kind in E.KINDS
        assert len(set(c.artists)) == 8 and c.genres and c.when
        assert set(c.genres) <= set(names) and set(c.when) <= {"morning", "afternoon", "evening", "night", "weekend"}
        assert not set(c.title + c.blurb) & set("\u2014\u2013"), c.id
    assert {g for c in E.CARDS for g in c.genres} == set(names) == set(E.GENRE_WORDS)


def test_what_you_play_decides_what_is_near(mdb, pdb, on_the_map, monkeypatch):  # noqa: F811
    for n in ("Iron Maiden", "Judas Priest", "Saxon"):
        plays(mdb, n)
    feed = X.feed(mdb, pdb, 1, now=NOON)
    cards = by_id(feed)
    assert feed["knows_you"] is True and cards[METAL]["ring"] == "near"
    assert cards["label-blue-note"]["ring"] == "new"
    ids = list(cards)
    assert ids.index(METAL) < ids.index("label-blue-note")
    # another profile's plays are another page
    monkeypatch.setattr("core.listening_scope.listening_owner", lambda db, pid: pid)
    assert by_id(X.feed(mdb, pdb, 2, now=NOON))[METAL]["ring"] == "new"


def test_without_the_map_the_genres_of_what_you_play_do_it(mdb, pdb):  # noqa: F811
    _x(mdb, "INSERT INTO lib2_artists (name, name_key, genres) VALUES ('Some band', ?, '[\"Heavy Metal\"]')",
       (X.artist_name_key("Some band"),))
    plays(mdb, "Some band")
    cards = by_id(X.feed(mdb, pdb, 1, now=NOON))
    assert cards[METAL]["ring"] == "near" and cards["label-blue-note"]["ring"] == "new"


def test_a_house_that_never_played_anything_still_has_cards(mdb, pdb):  # noqa: F811
    feed = X.feed(mdb, pdb, 1, now=NOON)
    assert feed["knows_you"] is False and len(feed["cards"]) == len(E.CARDS)
    assert {g["id"] for g in feed["genres"]} == dict(E.GENRES).keys()


def test_a_card_passed_by_steps_back_and_an_opened_one_doesnt(pdb):
    rows = [(c, 0.3, "step") for c in E.CARDS[:10]]
    today = NOON.date()

    def order():
        return [c.id for c, _f, _r in E.rank(rows, X.seen_by(pdb, 1), profile_id=1, now=NOON)]
    first = order()
    # looked at today: the page keeps its order while you're on it
    X.note(pdb, 1, shown=first, today=today)
    assert order() == first
    X.note(pdb, 1, shown=first[:2], today=date(2026, 12, 27))
    X.note(pdb, 1, shown=first[2:], today=date(2026, 12, 1))
    X.note(pdb, 1, opened=first[1], today=date(2026, 12, 28))
    assert order()[-1] == first[0] and order()[0] == first[1]
    # somebody else's looking doesn't change yours
    assert X.seen_by(pdb, 2) == {}


def test_hidden_is_gone_for_a_month_and_can_come_back(pdb):
    rows = [(c, 0.3, "step") for c in E.CARDS[:3]]
    X.note(pdb, 1, hidden=E.CARDS[0].id, today=NOON.date())

    def there(now):
        return E.CARDS[0].id in [c.id for c, _f, _r in E.rank(rows, X.seen_by(pdb, 1), profile_id=1, now=now)]
    assert not there(NOON) and there(datetime(2027, 1, 30))
    X.bring_back(pdb, 1, E.CARDS[0].id)
    assert there(NOON)


def test_looking_twice_in_a_day_counts_once(pdb):
    for _ in range(3):
        X.note(pdb, 1, shown=[METAL, "not-a-card"], today=NOON.date())
    X.note(pdb, 1, shown=[METAL], today=date(2026, 12, 30))
    assert X.seen_by(pdb, 1)[METAL].days == 2 and list(X.seen_by(pdb, 1)) == [METAL]


def test_the_cards_drawn_for_you(mdb, pdb, on_the_map):  # noqa: F811
    for n in (*ROCK[:4], JAZZ[0]):
        _aid, ids = own(mdb, n)
        plays(mdb, n, ids[0])
    for n in JAZZ[1:]:
        own(mdb, n)
    cards = by_id(X.feed(mdb, pdb, 1, now=NOON))
    # never played, and it fits
    assert set(cards["unheard"]["artists"]) == set(JAZZ[1:])
    around = cards[f"around-{on_the_map.mbid(on_the_map.find('Iron Maiden'))}"]
    assert around["title"] == "Around Iron Maiden" and set(around["artists"]) == set(ROCK)
    # only two metal bands aren't here: too few for a card of new ones
    assert "new" not in cards


def test_a_card_opens_as_a_mix_of_yours_and_theirs(mdb, pdb, monkeypatch):  # noqa: F811
    aid, ids = own(mdb, "Iron Maiden", songs=9)
    asked = []

    def best_known(names, until=None):
        asked.extend(names)
        return {n: [{"id": f"{n}-1", "source": "deezer", "name": f"{n} hit", "artists": [{"name": n}],
                     "album": {"name": "Hits", "images": []}, "duration_ms": 200000, "explicit": n == "Saxon"}]
                for n in names}
    monkeypatch.setattr("core.personalized.recipe_circle.best_known", best_known)
    out = D.detail(mdb, 1, f"explore-{METAL}", scope=None, hide_explicit=False)
    assert out["name"] == "New wave of British heavy metal" and out["section"] == "explore"
    assert "Iron Maiden" not in asked and len(asked) == 7
    mine = [s for s in out["songs"] if s["artist"] == "Iron Maiden"]
    assert len(mine) == X.EACH and {s["track_id"] for s in mine} <= set(ids)
    theirs = [s for s in out["songs"] if s["artist"] == "Saxon"]
    assert theirs[0]["unplayable"] == "missing"
    # the artists take turns
    assert len({s["artist"] for s in out["songs"][:8]}) == 8
    row = {a["name"]: a for a in out["artists"]}
    assert row["Iron Maiden"]["artist_id"] == aid and row["Saxon"]["artist_id"] is None
    # one that says explicit isn't offered to somebody who hides those
    clean = D.detail(mdb, 1, f"explore-{METAL}", scope=None, hide_explicit=True)
    assert next(s for s in clean["songs"] if s["artist"] == "Saxon")["unplayable"] == "explicit"


def test_the_ones_you_miss_go_on_the_wishlist(mdb, pdb, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.personalized.recipe_circle.best_known", lambda names, until=None: {
        "Saxon": [{"id": "77", "source": "deezer", "name": "Wheels of Steel", "artists": [{"name": "Saxon"}],
                   "album": {"id": "5", "name": "Wheels of Steel", "images": []}, "duration_ms": 1}]})
    wished = []
    monkeypatch.setattr("core.wishlist.routes.add_album_track_to_wishlist",
                        lambda runtime, **k: (wished.append(k) or {"success": True}, 200))
    out = D.get_missing(mdb, 1, f"explore-{METAL}", scope=None, hide_explicit=False, runtime=None)
    assert out["added"] == 1 and wished[0]["track"]["id"] == "77" and wished[0]["album"]["name"] == "Wheels of Steel"


def test_around_somebody_you_dont_have(mdb, pdb, on_the_map):  # noqa: F811
    key = f"explore-around-{on_the_map.mbid(on_the_map.find('Lee Morgan'))}"
    out = D.detail(mdb, 1, key, scope=None, hide_explicit=False)
    assert out["name"] == "Around Lee Morgan" and out["artists"][0]["name"] == "Lee Morgan"
    assert out["artists"][1]["key"].startswith("explore-around-")
    for nobody in ("explore-around-00000000-0000-0000-0000-000000000000", "explore-nope", "explore-", "explore-new"):
        assert D.detail(mdb, 1, nobody, scope=None, hide_explicit=False) is None


def test_a_blocked_artist_is_on_no_card(mdb, pdb, monkeypatch):  # noqa: F811
    from core.discovery.blocked import BlockedArtists
    own(mdb, "Saxon")
    monkeypatch.setattr(BlockedArtists, "load", classmethod(lambda cls, db, pid: cls(names={"saxon"}, ids={})))
    assert "Saxon" not in by_id(X.feed(mdb, pdb, 1, now=NOON))[METAL]["artists"]
    out = D.detail(mdb, 1, f"explore-{METAL}", scope=None, hide_explicit=False)
    assert all(a["name"] != "Saxon" for a in out["artists"]) and all(s["artist"] != "Saxon" for s in out["songs"])


def test_the_phone_and_the_tv_get_a_shelf_of_them(mdb, pdb):  # noqa: F811
    # nothing played yet: nothing to be close to, so no shelf
    assert "explore" not in {s["id"] for s in D.list_for(mdb, 1)}
    plays(mdb, "Saxon")
    X._tastes.clear()
    sections = {s["id"]: s for s in D.list_for(mdb, 1)}
    assert sections["explore"]["label"] == "Explore" and len(sections["explore"]["playlists"]) == X.SHELF
    card = sections["explore"]["playlists"][0]
    assert card["track_count"] is None and card["key"].startswith("explore-")


def test_the_shelf_is_the_start_of_the_page(mdb, pdb, monkeypatch):  # noqa: F811
    plays(mdb, "Saxon")
    X._tastes.clear()
    page = X.feed(mdb, pdb, 1, now=NOON)["cards"]
    asked = []
    real = X.in_library
    monkeypatch.setattr(X, "in_library", lambda db, names: asked.append(len(names)) or real(db, names))
    short = X.feed(mdb, pdb, 1, now=NOON, most=5)["cards"]
    assert short == page[:5] and len(page) > 20
    X.feed(mdb, pdb, 1, now=NOON)
    assert asked[0] * 3 < asked[1], "the shelf looked everybody up"


def test_the_shelf_never_waits_for_everything_you_own(mdb, pdb, on_the_map, monkeypatch):  # noqa: F811
    own(mdb, "Saxon")
    X._shelves.clear()
    jobs = []
    monkeypatch.setattr(X, "_behind", jobs.append)
    saxon = on_the_map.find("Saxon")
    assert X._owned_places(mdb, on_the_map, wait=False) is None and len(jobs) == 1
    assert X._owned_places(mdb, on_the_map, wait=False) is None and len(jobs) == 1, "one reads, once"
    jobs.pop()()
    assert X._owned_places(mdb, on_the_map, wait=False) == [saxon] and jobs == []
    # half an hour later: the same answer at once, and a new look behind it
    ((key, (_at, places)),) = X._shelves.items()
    X._shelves[key] = (X.time.monotonic() - 2000, places)
    own(mdb, "Lee Morgan")
    assert X._owned_places(mdb, on_the_map) == [saxon] and len(jobs) == 1
    jobs.pop()()
    assert set(X._owned_places(mdb, on_the_map)) == {saxon, on_the_map.find("Lee Morgan")}
    # a read that fails doesn't stop the next one
    X._shelves.clear()
    monkeypatch.setattr(mdb, "_get_connection", lambda: 1 / 0)
    assert X._owned_places(mdb, on_the_map, wait=False) is None
    jobs.pop()()
    assert X._owned_places(mdb, on_the_map, wait=False) is None and len(jobs) == 1


@pytest.fixture
def client(mdb, pdb, monkeypatch):  # noqa: F811
    monkeypatch.setattr(player_api, "get_database", lambda: mdb)
    monkeypatch.setattr(player_api, "_profile", lambda: 1)
    app = Flask(__name__)
    app.register_blueprint(player_api.bp)

    @app.before_request
    def who():
        g.profile_id = 1
    with app.test_client() as c:
        yield c


def test_the_routes(client, pdb):
    res = client.get("/api/player/explore").get_json()
    assert res["success"] is True and len(res["cards"]) == len(E.CARDS)
    # looking at the page is not an impression by itself: the page says what was on screen
    assert X.seen_by(pdb, 1) == {}
    assert client.post("/api/player/explore/seen", json={"shown": [METAL], "opened": METAL}).status_code == 200
    assert X.seen_by(pdb, 1)[METAL].opened_on
    assert client.post("/api/player/explore/seen", json={"hidden": METAL}).status_code == 200
    assert METAL not in by_id(client.get("/api/player/explore").get_json())
    assert client.post("/api/player/explore/seen", json={"back": METAL}).status_code == 200
    assert METAL in by_id(client.get("/api/player/explore").get_json())
    for bad in ({"shown": "x"}, {"shown": [1]}, {"opened": 5}):
        assert client.post("/api/player/explore/seen", json=bad).status_code == 400
