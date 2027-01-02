"""the /player progress store and its routes.

the store runs on a throwaway sqlite file; the routes on a bare flask app with
only the player blueprint, so nothing here reaches the shared session db or
starts a worker.
"""

from __future__ import annotations


import pytest
from flask import Flask

import api.player as player_api
from core.player import progress


@pytest.fixture
def db(tmp_path):
    from database.player_database import PlayerDatabase
    return PlayerDatabase(str(tmp_path / "player.db"))


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    # home's library rows read the video side: none here (test_home_libraries.py has them)
    monkeypatch.setattr(player_api, "_home_libraries", lambda: [])
    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    return app.test_client()


def _as(client, profile_id):
    with client.session_transaction() as sess:
        sess["profile_id"] = profile_id


# ── store ────────────────────────────────────────────────────────────────

def test_save_then_get_round_trips(db):
    row = progress.save(db, 2, "movie", 42, 600, 6000, meta={"title": "Heat"})
    assert row["item_id"] == "42"
    assert row["position_seconds"] == 600
    assert row["duration_seconds"] == 6000
    assert row["finished"] is False
    assert row["meta"] == {"title": "Heat"}
    assert progress.get(db, 2, "movie", "42") == row


def test_near_the_end_counts_as_finished(db):
    assert progress.save(db, 1, "episode", "e1", 1390, 1440)["finished"] is True
    # scrubbing back reopens it
    assert progress.save(db, 1, "episode", "e1", 100)["finished"] is False


def test_a_player_that_says_not_finished_is_not_believed_at_the_end(db):
    # a tv switched off in the credits: the last word is a save with finished=false
    assert progress.save(db, 1, "episode", "e1", 1441, 1489, finished=False)["finished"] is True
    assert progress.continue_list(db, 1) == []
    # it still says so earlier than the rule does
    assert progress.save(db, 1, "movie", "m1", 5600, 6000, finished=True)["finished"] is True
    assert progress.save(db, 1, "movie", "m1", 3000, 6000, finished=False)["finished"] is False


def test_titles_left_open_at_their_end_are_closed_once(tmp_path):
    from database.player_database import PlayerDatabase
    path = str(tmp_path / "player.db")
    old = PlayerDatabase(path)
    progress.save(old, 1, "movie", "half", 3000, 6000, now=100)
    progress.save(old, 1, "movie", "end", 3000, 6000, now=100)
    progress.save(old, 1, "audiobook", "hour-left", 68400, 72000, now=100)
    progress.save(old, 1, "movie", "no-length", 5000, now=100)
    with old._get_connection() as conn:
        conn.execute("UPDATE watch_progress SET position_seconds = 5990 WHERE item_id = 'end'")
        conn.commit()
    progress._ready.clear()     # the next start
    again = PlayerDatabase(path)
    assert {r["item_id"] for r in progress.continue_list(again, 1)} == {"half", "hour-left", "no-length"}
    row = progress.get(again, 1, "movie", "end")
    assert row["finished"] is True and row["updated_at"] == progress.get(again, 1, "movie", "half")["updated_at"]


def test_the_credits_mark_a_title_watched_once(client, monkeypatch):
    marked, places = [], []
    monkeypatch.setattr(player_api.watched, "mark", lambda t, i: marked.append((t, i)) or True)
    monkeypatch.setattr(player_api.watched, "sync_progress", lambda t, i, p, d: places.append(p))
    monkeypatch.setattr(player_api, "_may_see_title", lambda t, i: True)
    _as(client, 2)

    def at(seconds):
        body = {"item_type": "episode", "item_id": "7", "position_seconds": seconds,
                "duration_seconds": 1000, "finished": False}
        assert client.put("/api/player/progress", json=body).status_code == 200

    for seconds in (900, 960, 970, 980, 990):
        at(seconds)
    assert marked == [("episode", "7")] and places == [900]
    # watched again from the start: that's another time
    for seconds in (30, 960, 970):
        at(seconds)
    assert marked == [("episode", "7")] * 2


def test_long_items_are_not_finished_an_hour_early(db):
    twenty_hours = 72000
    assert progress.save(db, 1, "audiobook", "b1", twenty_hours - 3600, twenty_hours)["finished"] is False
    assert progress.save(db, 1, "audiobook", "b1", twenty_hours - 200, twenty_hours)["finished"] is True


def test_save_keeps_stored_duration_and_meta_when_omitted(db):
    progress.save(db, 1, "track", "t1", 10, 200, meta={"title": "Song"})
    row = progress.save(db, 1, "track", "t1", 20)
    assert row["duration_seconds"] == 200
    assert row["meta"] == {"title": "Song"}


def test_position_is_clamped_to_duration(db):
    assert progress.save(db, 1, "track", "t1", 999, 200)["position_seconds"] == 200


def test_image_cache_artwork_is_not_stored(db):
    row = progress.save(db, 1, "movie", "m", 5, 100, meta={
        "title": "X", "artwork": "/api/image-cache/abc?sig=1", "backdrop": "https://img/b.jpg",
        "junk": "dropped"})
    assert row["meta"] == {"title": "X", "backdrop": "https://img/b.jpg"}


def test_finish_moves_the_position_to_the_end(db):
    progress.save(db, 1, "movie", "m", 100, 5000)
    row = progress.finish(db, 1, "movie", "m")
    assert row["finished"] is True
    assert row["position_seconds"] == 5000


def test_continue_is_unfinished_started_and_newest_first(db):
    progress.save(db, 1, "movie", "old", 50, 5000, now=100)
    progress.save(db, 1, "episode", "new", 50, 1500, now=300)
    progress.save(db, 1, "movie", "mid", 50, 5000, now=200)
    progress.save(db, 1, "movie", "done", 4990, 5000, now=400)
    progress.save(db, 1, "movie", "unstarted", 0, 5000, now=500)
    assert [r["item_id"] for r in progress.continue_list(db, 1)] == ["new", "mid", "old"]
    assert [r["item_id"] for r in progress.continue_list(db, 1, ["movie"])] == ["mid", "old"]
    assert [r["item_id"] for r in progress.continue_list(db, 1, limit=1)] == ["new"]


def test_continue_limit_is_capped(db):
    assert progress.clamp_limit(10_000) == progress.CONTINUE_MAX
    assert progress.clamp_limit("nope") == progress.CONTINUE_DEFAULT
    assert progress.clamp_limit(0) == 1


@pytest.mark.parametrize("item_type", ["", "1movie", "movie; drop", "x" * 40, None])
def test_bad_item_types_are_refused(db, item_type):
    with pytest.raises(progress.ProgressError):
        progress.save(db, 1, item_type, "1", 5)


@pytest.mark.parametrize("position", [-1, float("nan"), float("inf"), "abc", True, None])
def test_bad_positions_are_refused(db, position):
    with pytest.raises(progress.ProgressError):
        progress.save(db, 1, "movie", "1", position)


def test_remove(db):
    progress.save(db, 1, "movie", "m", 10, 100)
    assert progress.remove(db, 1, "movie", "m") is True
    assert progress.remove(db, 1, "movie", "m") is False
    assert progress.get(db, 1, "movie", "m") is None


def test_a_deleted_profile_is_swept_from_player_db(db):
    from core.player import favorites
    progress.save(db, 3, "movie", "m", 10, 100)
    progress.save(db, 4, "movie", "m", 10, 100)
    favorites.put(db, 3, ["genre-comedy"])
    from core.player import home_layout
    home_layout.put(db, 3, {"rows": []}, "tv-livingroom")
    from core.player import watchlist
    watchlist.add(db, 3, "movie", "41")
    assert db.delete_profile_data(3) == 4
    assert watchlist.list_items(db, 3) == []
    assert progress.get(db, 3, "movie", "m") is None
    assert favorites.get(db, 3) == []
    assert progress.get(db, 4, "movie", "m") is not None


def test_profile_delete_route_sweeps_player_db(monkeypatch):
    import api.profiles as profiles_api
    swept = []

    class Fake:
        def delete_profile_data(self, pid):
            swept.append(pid)
            return 0

    import database.player_database as pdb
    monkeypatch.setattr(pdb, "get_player_database", lambda: Fake())
    profiles_api._sweep_player_profile_data(9)
    assert swept == [9]


def test_player_db_sits_beside_the_music_db_unless_told(monkeypatch):
    from database.player_database import default_path
    monkeypatch.delenv("PLAYER_DATABASE_PATH", raising=False)
    monkeypatch.setenv("DATABASE_PATH", "/app/data/music_library.db")
    assert default_path().replace("\\", "/") == "/app/data/player.db"
    monkeypatch.setenv("PLAYER_DATABASE_PATH", "/x/p.db")
    assert default_path() == "/x/p.db"


# ── routes ───────────────────────────────────────────────────────────────

def test_put_get_finish_delete_over_http(client):
    _as(client, 3)
    res = client.put("/api/player/progress", json={
        "item_type": "episode", "item_id": "77", "position_seconds": 300,
        "duration_seconds": 1500, "meta": {"title": "Pilot"}})
    assert res.status_code == 200, res.get_json()
    assert res.get_json()["progress"]["position_seconds"] == 300

    got = client.get("/api/player/progress?item_type=episode&item_id=77").get_json()
    assert got["progress"]["meta"] == {"title": "Pilot"}

    rail = client.get("/api/player/continue").get_json()["items"]
    assert [r["item_id"] for r in rail] == ["77"]

    fin = client.post("/api/player/progress/finish", json={"item_type": "episode", "item_id": "77"})
    assert fin.get_json()["progress"]["finished"] is True
    assert client.get("/api/player/continue").get_json()["items"] == []

    gone = client.delete("/api/player/progress?item_type=episode&item_id=77").get_json()
    assert gone["removed"] is True
    assert client.get("/api/player/progress?item_type=episode&item_id=77").get_json()["progress"] is None


def test_continue_filters_by_comma_separated_types(client):
    _as(client, 3)
    for item_type, item_id in (("movie", "a"), ("episode", "b"), ("track", "c")):
        client.put("/api/player/progress", json={
            "item_type": item_type, "item_id": item_id, "position_seconds": 60, "duration_seconds": 1000})
    rail = client.get("/api/player/continue?item_type=movie,episode").get_json()["items"]
    assert sorted(r["item_id"] for r in rail) == ["a", "b"]


def test_continue_ignores_accidental_brief_taps(client):
    _as(client, 3)
    client.put("/api/player/progress", json={
        "item_type": "movie", "item_id": "brief", "position_seconds": 5, "duration_seconds": 1000})
    client.put("/api/player/progress", json={
        "item_type": "movie", "item_id": "real", "position_seconds": 60, "duration_seconds": 1000})
    rail = client.get("/api/player/continue").get_json()["items"]
    assert [r["item_id"] for r in rail] == ["real"]


def test_bad_input_is_a_400_with_a_message(client):
    _as(client, 3)
    res = client.put("/api/player/progress", json={"item_type": "movie", "item_id": "1",
                                                   "position_seconds": -5})
    assert res.status_code == 400
    assert "seconds" in res.get_json()["error"]
    res = client.put("/api/player/progress", json={"item_type": "movie", "item_id": "1",
                                                   "position_seconds": 5, "finished": "yes"})
    assert res.status_code == 400


def test_a_profile_never_sees_or_touches_another_profiles_rows(client):
    _as(client, 2)
    client.put("/api/player/progress", json={
        "item_type": "movie", "item_id": "shared", "position_seconds": 900, "duration_seconds": 6000})

    _as(client, 5)
    # same item, nothing stored for this profile
    assert client.get("/api/player/progress?item_type=movie&item_id=shared").get_json()["progress"] is None
    assert client.get("/api/player/continue").get_json()["items"] == []
    # a profile_id in the body is ignored: the session decides
    client.put("/api/player/progress", json={
        "profile_id": 2, "item_type": "movie", "item_id": "shared", "position_seconds": 10,
        "duration_seconds": 6000})
    assert client.delete("/api/player/progress?item_type=movie&item_id=shared&profile_id=2").get_json()["removed"] is True
    client.post("/api/player/progress/finish", json={"profile_id": 2, "item_type": "movie", "item_id": "shared"})

    _as(client, 2)
    mine = client.get("/api/player/progress?item_type=movie&item_id=shared").get_json()["progress"]
    assert mine["position_seconds"] == 900
    assert mine["finished"] is False
    assert [r["item_id"] for r in client.get("/api/player/continue").get_json()["items"]] == ["shared"]


def test_lookup_returns_only_this_profiles_rows_by_id(client):
    _as(client, 2)
    for item_id in ("a", "b"):
        client.put("/api/player/progress", json={
            "item_type": "podcast_episode", "item_id": item_id, "position_seconds": 30,
            "duration_seconds": 3000})
    _as(client, 3)
    client.put("/api/player/progress", json={
        "item_type": "podcast_episode", "item_id": "c", "position_seconds": 30, "duration_seconds": 3000})
    _as(client, 2)
    res = client.post("/api/player/progress/lookup", json={
        "item_type": "podcast_episode", "item_ids": ["a", "b", "c", "zzz"]}).get_json()
    assert sorted(res["progress"]) == ["a", "b"]


def test_lookup_refuses_bad_lists(client):
    _as(client, 2)
    assert client.post("/api/player/progress/lookup", json={
        "item_type": "track", "item_ids": "a"}).status_code == 400
    assert client.post("/api/player/progress/lookup", json={
        "item_type": "track", "item_ids": [str(i) for i in range(501)]}).status_code == 400


def test_signed_out_is_refused(client, monkeypatch):
    monkeypatch.setattr(player_api, "get_current_profile_id", lambda: None)
    assert client.get("/api/player/continue").status_code == 401
    assert client.put("/api/player/progress", json={}).status_code == 401


def test_every_player_route_declares_its_access():
    from core.permissions import declared_access

    app = Flask(__name__)
    app.register_blueprint(player_api.create_blueprint())
    rules = [r for r in app.url_map.iter_rules() if r.rule.startswith("/api/player/")]
    own = [r for r in rules if "/progress" in r.rule or r.rule.endswith("/continue")
           or ("/favorites" in r.rule and "/music/" not in r.rule) or r.rule.endswith("/home-layout")
           or "/page-layout/" in r.rule
           or r.rule.endswith("/watchlist") or "/watchlist/sync" in r.rule or r.rule == "/api/player/watched"
           or r.rule.endswith("/settings") or "/presence" in r.rule
           or "/note" in r.rule or "/guide/channels" in r.rule or "/guide/lineup" in r.rule
           or "/guide/schedule" in r.rule or r.rule.endswith("/guide/seasons/config")
           or "/guide/reminders" in r.rule or "/parties" in r.rule
           or "/downloads" in r.rule or "/admin/users" in r.rule or r.rule.endswith("/player/setup")
           or "/commercials" in r.rule or "/issues" in r.rule or "/notifications" in r.rule
           or "/eq-curves" in r.rule or r.rule.endswith("/headphones")
           or "/player/skins" in r.rule]
    music = [r for r in rules if r.rule.endswith("/music-channels") or r.rule.endswith("/music/listening")]
    discover = [r for r in rules if "/discover-playlists" in r.rule or "/player/explore" in r.rule]
    playlists = [r for r in rules if r not in discover and ("/playlists" in r.rule or r.rule.endswith("/top") or "/music/radio/" in r.rule or "/music/dj" in r.rule or "/music/apart/" in r.rule or r.rule.endswith("/music/adventure") or r.rule.endswith("/request-track") or "/music/favorites" in r.rule
                                                                  or r.rule.endswith("/more"))]
    year = [r for r in rules if "/player/year" in r.rule]
    library = [r for r in rules if r not in own and r not in year and r not in music and r not in playlists and r not in discover]
    # library includes POST /playable (#2525): which owned titles can play here
    # and the guide's holiday channels, made from the titles this profile sees
    # playlists includes pinning one and putting them in your own order
    # own includes the watchlist sync's 8 (#2845), when those channels are on (2),
    # the equalizer's curves and headphones (3, #3059), the skins people share (2)
    # and a listening party's doorbell (#3121)
    # playlists includes folders (3) and the favorites of the music side (3, #3114),
    # bringing in what a playlist keeps out of the library (#3121) and an
    # artist's page asking which ones have their songs, and the DJ's two (#3194)
    assert len(own) == 90 and len(library) == 17 and len(music) == 2 and len(playlists) == 20
    # soulsync's discovery playlists: the manager's discover gate, the same as its discover page
    assert len(discover) == 5       # and explore's two (#3120)
    for rule in discover:
        assert declared_access(app.view_functions[rule.endpoint]) == ("perm", "music.discover"), rule.rule
    for rule in music:
        assert declared_access(app.view_functions[rule.endpoint]) == ("perm", "music.library"), rule.rule
    # your year, and saving it as a playlist: who may see the stats page
    assert len(year) == 2
    for rule in year:
        assert declared_access(app.view_functions[rule.endpoint]) == ("perm", "music.stats"), rule.rule
    # playlists, an artist's top songs, radio from a song and what's under an
    # album: the music side's own gate
    for rule in playlists:
        assert declared_access(app.view_functions[rule.endpoint]) == ("perm", "music.access"), rule.rule
    # your own rows: self only
    for rule in own:
        assert declared_access(app.view_functions[rule.endpoint]) == ("self", None), rule.rule
    # library reads ride the video side's own access rows
    for rule in library:
        assert declared_access(app.view_functions[rule.endpoint]) == (
            "perm_any", ("movies.access", "tv.access", "anime.access")), rule.rule


# ── favorites ────────────────────────────────────────────────────────────

def test_favorites_round_trip_per_profile_in_order(client):
    _as(client, 2)
    res = client.put("/api/player/guide/favorites", json={"channels": ["genre-comedy", "kids", "Genre-Comedy"]})
    assert res.get_json()["channels"] == ["genre-comedy", "kids"]
    assert client.get("/api/player/guide/favorites").get_json()["channels"] == ["genre-comedy", "kids"]
    _as(client, 3)
    assert client.get("/api/player/guide/favorites").get_json()["channels"] == []
    client.put("/api/player/guide/favorites", json={"channels": ["network-hbo"]})
    _as(client, 2)
    assert client.get("/api/player/guide/favorites").get_json()["channels"] == ["genre-comedy", "kids"]


def test_favorites_refuse_junk(client):
    _as(client, 2)
    assert client.put("/api/player/guide/favorites", json={"channels": "kids"}).status_code == 400
    assert client.put("/api/player/guide/favorites", json={"channels": ["x y"]}).status_code == 400
    assert client.put("/api/player/guide/favorites",
                      json={"channels": [f"c{i}" for i in range(101)]}).status_code == 400


# ── home layout ──────────────────────────────────────────────────────────

def test_home_layout_is_per_profile_and_checked(client):
    _as(client, 3)
    first = client.get("/api/player/home-layout").get_json()
    assert first["scope"] is None and first["layout"]["rows"][0]["id"] == "continue"
    assert first["catalog"]["version"] == first["layout"]["version"] == 1
    layout = {"billboard": False, "rows": [{"id": "top-movies", "style": "ranked", "on": True},
                                           {"id": "genre:movie:Sci-Fi & Fantasy", "style": "large"}]}
    saved = client.put("/api/player/home-layout", json={"layout": layout, "device": "*"}).get_json()
    assert saved["layout"]["rows"][1] == {"id": "genre:movie:Sci-Fi & Fantasy", "style": "large", "on": True}
    # the rows it left out come back after, off (favorite channels on: it
    # only shows when the profile starred channels)
    assert all(not r["on"] for r in saved["layout"]["rows"][2:] if r["id"] != "favorite-channels")
    assert next(r for r in saved["layout"]["rows"] if r["id"] == "favorite-channels")["on"] is True
    assert saved["scope"] == "all"
    got = client.get("/api/player/home-layout?device=tv-livingroom").get_json()
    assert got["scope"] == "all" and got["layout"]["billboard"] is False
    # another profile has its own
    _as(client, 4)
    assert client.get("/api/player/home-layout").get_json()["scope"] is None
    # bad shapes are refused
    bad = [{"layout": {"rows": [{"id": "continue", "style": "huge"}]}},
           {"layout": {"rows": [{"id": "not-a-row"}]}},
           {"layout": {"rows": [{"id": "A B"}]}},
           {"layout": {"rows": [{"id": "continue"}] * 61}},
           {"layout": {"rows": []}, "device": "../etc"}]
    for body in bad:
        assert client.put("/api/player/home-layout", json=body).status_code == 400, body


def test_home_layout_per_screen(client):
    _as(client, 3)
    shared = {"billboard": True, "rows": [{"id": "continue", "style": "wide"}]}
    tv = {"billboard": False, "rows": [{"id": "top-movies", "style": "ranked"}]}
    client.put("/api/player/home-layout", json={"layout": shared, "device": "*"})
    client.put("/api/player/home-layout", json={"layout": tv, "device": "tv-livingroom"})
    on_tv = client.get("/api/player/home-layout?device=tv-livingroom").get_json()
    on_phone = client.get("/api/player/home-layout?device=phone-abcdefgh").get_json()
    assert on_tv["scope"] == "device" and on_tv["layout"]["billboard"] is False
    assert on_phone["scope"] == "all" and on_phone["layout"]["rows"][0]["id"] == "continue"
    # the tv shares its layout with every screen: it follows the shared one after
    client.put("/api/player/home-layout",
               json={"layout": tv, "device": "*", "from_device": "tv-livingroom"})
    assert client.get("/api/player/home-layout?device=tv-livingroom").get_json()["scope"] == "all"
    assert client.get("/api/player/home-layout?device=phone-abcdefgh").get_json()["layout"]["billboard"] is False
    # this screen back to shared; then everything back to the default
    client.put("/api/player/home-layout", json={"layout": shared, "device": "tv-livingroom"})
    client.delete("/api/player/home-layout?device=tv-livingroom")
    assert client.get("/api/player/home-layout?device=tv-livingroom").get_json()["scope"] == "all"
    client.delete("/api/player/home-layout")
    assert client.get("/api/player/home-layout?device=tv-livingroom").get_json()["scope"] is None


def test_the_layout_contract_cleans_what_it_hands_out():
    from core.player import home_layout as hl
    out = hl.normalize({"billboard": False, "rows": [
        {"id": "continue", "style": "ranked"},        # continue can't be ranked
        {"id": "top-movies", "style": "wide", "on": True},
        {"id": "top-movies", "style": "large"},        # a duplicate
        {"id": "gone-row"},                            # a row this build doesn't have
        {"id": "genre:show:Comedy", "style": "ranked", "on": False}]})
    assert out["rows"][:3] == [{"id": "continue", "style": "wide", "on": True},
                               {"id": "top-movies", "style": "wide", "on": True},
                               {"id": "genre:show:Comedy", "style": "ranked", "on": False}]
    assert len(out["rows"]) == len(hl.ROWS) + 1
    assert hl.normalize("junk") == hl.default_layout()
    cat = hl.catalog()
    assert [r["id"] for r in cat["rows"]] == [r[0] for r in hl.ROWS]
    assert {st["id"] for st in cat["styles"]} == {"standard", "large", "wide", "ranked"}
    assert all(r["style"] in r["styles"] for r in cat["rows"])


# ── watchlist ────────────────────────────────────────────────────────────

def test_watchlist_store(db, monkeypatch):
    from core.player import watchlist
    # only THIS thread's clock is scripted: watchlist.time is the time module
    # itself, and a worker another test left running that asks the time would
    # use one of the three values up (StopIteration, in whichever test ran next)
    import threading
    real_time, me = watchlist.time.time, threading.get_ident()
    times = iter([100.0, 200.0, 300.0])
    monkeypatch.setattr(watchlist.time, "time",
                        lambda: next(times) if threading.get_ident() == me else real_time())
    watchlist.add(db, 1, "movie", "41")
    watchlist.add(db, 1, "youtube", "dQw4w9WgXcQ",
                  {"title": "A video", "artwork": "https://i.ytimg.com/vi/x/hq.jpg",
                   "backdrop": "/api/image-cache/abc"})
    # adding again keeps its place, refreshes the meta
    again = watchlist.add(db, 1, "movie", "41", {"title": "Alien"})
    assert again["added_at"] == 100.0 and again["meta"] == {"title": "Alien"}
    items = watchlist.list_items(db, 1)
    assert [(i["item_type"], i["item_id"]) for i in items] == [("youtube", "dQw4w9WgXcQ"), ("movie", "41")]
    # image-cache links expire: never kept
    assert "backdrop" not in items[0]["meta"]
    assert watchlist.list_items(db, 2) == []
    assert watchlist.remove(db, 1, "movie", "41") is True
    assert watchlist.remove(db, 1, "movie", "41") is False
    with pytest.raises(watchlist.WatchlistError):
        watchlist.add(db, 1, "track", "1")


def test_watchlist_is_capped(db, monkeypatch):
    from core.player import watchlist
    monkeypatch.setattr(watchlist, "MAX_ITEMS", 2)
    watchlist.add(db, 1, "movie", "1")
    watchlist.add(db, 1, "movie", "2")
    with pytest.raises(watchlist.WatchlistError):
        watchlist.add(db, 1, "movie", "3")
    # one already on it still saves
    watchlist.add(db, 1, "movie", "2", {"title": "x"})


def test_watchlist_over_http_is_per_profile(client):
    _as(client, 3)
    assert client.put("/api/player/watchlist", json={"item_type": "show", "item_id": 9}).status_code == 200
    assert [i["item_id"] for i in client.get("/api/player/watchlist").get_json()["items"]] == ["9"]
    assert client.put("/api/player/watchlist", json={"item_type": "album", "item_id": 1}).status_code == 400
    _as(client, 4)
    assert client.get("/api/player/watchlist").get_json()["items"] == []
    assert client.delete("/api/player/watchlist?item_type=show&item_id=9").get_json()["removed"] is False
    _as(client, 3)
    assert client.delete("/api/player/watchlist?item_type=show&item_id=9").get_json()["removed"] is True


def test_watched_toggle_for_youtube_podcast_audiobook(client):
    _as(client, 3)
    # Mark single youtube, audiobook, and batch podcast episodes watched
    res_yt = client.post("/api/player/watched", json={"item_type": "youtube", "item_id": "abc123", "watched": True})
    assert res_yt.status_code == 200 and res_yt.get_json()["state"] is True
    res_ab = client.post("/api/player/watched", json={"item_type": "audiobook", "item_id": "book-7", "watched": True})
    assert res_ab.status_code == 200 and res_ab.get_json()["state"] is True
    res_pod = client.post("/api/player/watched", json={
        "item_type": "podcast_episode", "item_ids": ["ep-1", "ep-2"], "watched": True})
    assert res_pod.status_code == 200 and res_pod.get_json()["count"] == 2

    assert client.get("/api/player/watched?item_type=youtube").get_json()["ids"] == ["abc123"]
    assert client.get("/api/player/watched?item_type=audiobook").get_json()["ids"] == ["book-7"]
    assert sorted(client.get("/api/player/watched?item_type=podcast_episode").get_json()["ids"]) == ["ep-1", "ep-2"]

    # Unmark one podcast episode and youtube video
    client.post("/api/player/watched", json={"item_type": "podcast_episode", "item_id": "ep-1", "watched": False})
    client.post("/api/player/watched", json={"item_type": "youtube", "item_id": "abc123", "watched": False})
    assert client.get("/api/player/watched?item_type=podcast_episode").get_json()["ids"] == ["ep-2"]
    assert client.get("/api/player/watched?item_type=youtube").get_json()["ids"] == []


def test_dismiss_preserves_progress_and_is_scoped_to_signed_in_profile(client, db):
    _as(client, 1)
    for pid in (1, 2):
        progress.save(db, pid, "movie", 9230, 120, 6000, now=100)
    url = "/api/player/progress?item_type=movie&item_id=9230&dismiss=1&profile_id=2"
    for _ in range(2):
        assert client.delete(url).get_json() == {"success": True, "removed": True, "dismissed": True}
    assert progress.get(db, 1, "movie", 9230)["position_seconds"] == 120
    assert progress.continue_list(db, 1) == []
    assert len(progress.continue_list(db, 2)) == 1
    assert progress.dismissed_at(db, 2) == {}
    stamp = progress.dismissed_at(db, 1)[("movie", "9230")]
    progress.save(db, 1, "movie", 9230, 240, 6000, now=stamp + 1)
    assert progress.continue_list(db, 1)[0]["position_seconds"] == 240


def test_an_episodes_card_takes_its_show_along(client, db, monkeypatch):
    _as(client, 1)
    monkeypatch.setattr(progress, "show_of", lambda _db, eid: "5" if str(eid) == "71" else None)
    for kind, iid in (("episode", 71), ("episode", 72), ("movie", 71)):
        assert client.delete(f"/api/player/progress?item_type={kind}&item_id={iid}&dismiss=1").get_json()["dismissed"]
    assert set(progress.dismissed_at(db, 1)) == {("episode", "71"), ("show", "5"), ("episode", "72"), ("movie", "71")}
    assert progress.dismissed_at(db, 2) == {}


def test_server_only_dismissal_without_a_local_progress_row(client, db):
    _as(client, 1)
    assert client.delete("/api/player/progress?item_type=movie&item_id=9230&dismiss=1").get_json()["dismissed"]
    assert progress.get(db, 1, "movie", 9230) is None
    hidden = progress.dismissed_at(db, 1)
    card = {"kind": "movie", "id": 9230, "last_viewed_at": "2020-01-01"}
    other = {"kind": "show", "id": 9230}
    assert progress.visible_server_cards([card, other], hidden) == [other]
    assert progress.visible_server_cards([card], progress.dismissed_at(db, 2)) == [card]
    card["last_viewed_at"] = hidden[("movie", "9230")] + 1
    assert progress.visible_server_cards([card], hidden) == [card]


def test_dismissal_filters_dashboard_by_session_profile(db, monkeypatch):
    from flask import Blueprint
    from types import SimpleNamespace
    from api.video import dashboard

    app = Flask(__name__)
    app.secret_key = "test"
    app.register_blueprint(player_api.create_blueprint())
    video = Blueprint("dashboard_test", __name__)
    dashboard.register_routes(video)
    app.register_blueprint(video, url_prefix="/api/video")
    client = app.test_client()
    card = {"kind": "movie", "id": 9230, "last_viewed_at": "2025-01-01"}
    vdb = SimpleNamespace(continue_watching=lambda **kwargs: [card])
    monkeypatch.setattr(player_api, "player_db", lambda: db)
    monkeypatch.setattr("database.player_database.get_player_database", lambda: db)
    monkeypatch.setattr("api.video.get_video_db", lambda: vdb)
    monkeypatch.setattr("api.video.kids.video_cap", lambda: None)
    monkeypatch.setattr("core.video.sources.resolve_video_server", lambda: "plex")
    monkeypatch.setattr("core.video.watch_scope.current_watcher", lambda: SimpleNamespace(rows=None))
    url = "/api/video/dashboard/continue-watching"
    _as(client, 1)
    assert client.get(url).get_json()["items"] == [card]
    assert client.delete("/api/player/progress?item_type=movie&item_id=9230&dismiss=1").status_code == 200
    assert client.get(url).get_json()["items"] == []
    _as(client, 2)
    assert client.get(url).get_json()["items"] == [card]
