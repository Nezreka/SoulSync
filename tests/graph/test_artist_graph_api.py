"""the map's routes: ready or not yet, for this profile, without who it blocked"""

import json
from contextlib import closing

import flask
import pytest

from api import artist_graph as api
from core.graph import genre_shelf, kept_map
from database.music_database import MusicDatabase
from tests.graph import world


@pytest.fixture()
def db(tmp_path, monkeypatch):
    database = MusicDatabase(str(tmp_path / "music.db"))
    monkeypatch.setattr(api, "get_database", lambda: database)
    monkeypatch.setattr(api, "get_current_profile_id", lambda: 1)
    monkeypatch.setattr(api, "_picture", lambda url: url)
    monkeypatch.setattr("core.discovery.taste_map.current", world.chart)
    monkeypatch.setattr(kept_map, "folder", lambda: tmp_path / "discovery")
    kept_map.forget()
    for shop in (api._watchlists, api._genres):
        shop.forget()
        monkeypatch.setattr(shop, "patience", 30)
    with closing(database._get_connection()) as conn:
        world.library(conn)
        conn.commit()
    yield database
    kept_map.forget()
    for shop in (api._watchlists, api._genres):
        shop.forget()


@pytest.fixture()
def client(db):
    app = flask.Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    return app.test_client()


def _block(db, name):
    db.add_blocklist_entry(1, "artist", name)


def test_the_map_is_being_made_then_it_is_there(client, db, monkeypatch):
    monkeypatch.setattr(kept_map, "_start", lambda *a, **k: None)
    assert client.get("/api/graph/map").get_json() == {"state": "building", "done": 0}
    kept_map.make(db, "shared")
    answer = client.get("/api/graph/map", headers={"Accept-Encoding": "gzip"})
    assert answer.headers["Content-Encoding"] == "gzip"
    plain = client.get("/api/graph/map").get_json()
    assert plain["state"] == "ready" and len(plain["artists"]["id"]) == 21 and "signature" not in plain
    again = client.get("/api/graph/map", headers={"If-None-Match": answer.headers["ETag"]})
    assert again.status_code == 304 and not again.data


def test_a_profile_with_rules_sees_only_its_own_part(client, db, monkeypatch):
    kept_map.make(db, "shared")
    ids = client.get("/api/graph/map").get_json()["artists"]["id"]
    monkeypatch.setattr(api, "_seen", lambda conn, artists: {a for a in artists if a in ids[:9]})
    some = client.get("/api/graph/map").get_json()
    assert some["artists"]["id"] == ids[:9]
    shown = client.get("/api/graph/map/new").get_json()
    assert all(b < 9 for one in shown["artists"] for b in one["by"])
    asked = client.get(f"/api/graph/map/pictures?id={ids[0]}&id={ids[-1]}").get_json()
    assert set(asked["ids"]) == {str(ids[0])}


def test_the_missing_ones_leave_out_who_is_blocked(client, db):
    kept_map.make(db, "shared")
    before = {a["name"] for a in client.get("/api/graph/map/new").get_json()["artists"]}
    assert "Iron Hammer" in before
    _block(db, "Iron Hammer")
    after = {a["name"] for a in client.get("/api/graph/map/new").get_json()["artists"]}
    assert after == before - {"Iron Hammer"}
    like = client.get("/api/graph/map/like?name=Iron%20Anvil").get_json()["artists"]
    assert "Iron Hammer" not in {a["name"] for a in like} and "Iron Bell" in {a["name"] for a in like}


def test_the_missing_ones_know_who_is_watched(client, db):
    kept_map.make(db, "shared")
    with closing(db._get_connection()) as conn:
        world.watch(conn, "Blue Horn")
        conn.commit()
    found = {a["name"]: a for a in client.get("/api/graph/map/new").get_json()["artists"]}
    assert found["Blue Horn"]["watched"] and not found["Blue Ivory"]["watched"]


def test_who_is_like_somebody_says_which_ones_are_yours(client, db):
    found = client.get("/api/graph/map/like?name=Soft%20Attic").get_json()["artists"]
    mine = {a["name"] for a in found if a["id"]}
    assert mine == set(world.LOFI[1:7]) and set(world.LOFI[7:]) <= {a["name"] for a in found}
    assert client.get("/api/graph/map/like").status_code == 400
    assert client.get("/api/graph/map/like?name=Nobody%20Ever").get_json() == {"artists": []}


def test_the_watchlist_map_follows_the_watchlist(client, db):
    assert client.get("/api/graph/watchlist").get_json()["state"] == "empty"
    with closing(db._get_connection()) as conn:
        world.watch(conn, "Iron Anvil")
        conn.commit()
    client.get("/api/graph/watchlist")          # the old one, while this is drawn
    for job in list(api._watchlists._jobs.values()):
        assert job.done.wait(30)
    found = client.get("/api/graph/watchlist").get_json()
    assert found["state"] == "ready" and {a["name"] for a in found["artists"] if a["watched"]} == {"Iron Anvil"}


def test_exploring_asks_a_service_only_about_strangers(client, db, monkeypatch):
    asked = []
    monkeypatch.setattr(api, "_ask_a_service", lambda name: asked.append(name))
    found = client.get("/api/graph/explore?name=blue%20alto").get_json()
    assert found["state"] == "ready" and found["name"] == "Blue Alto" and not asked
    assert client.get("/api/graph/explore?name=Zzz").get_json() == {"state": "unknown", "name": "Zzz"}
    assert asked == ["Zzz"]
    assert client.get("/api/graph/explore").status_code == 400


def test_a_stranger_is_looked_up_once_and_kept(client, db, monkeypatch):
    from core.graph.who import Who
    from core.watchlist_scanner import WatchlistScanner
    monkeypatch.setattr(api, "_ask_a_service", lambda name: Who("New Band", ids={"spotify": "nb"}, filed=("nb",)))
    monkeypatch.setattr("core.metadata.registry.get_spotify_client", lambda *a, **k: object())
    monkeypatch.setattr(WatchlistScanner, "__init__", lambda self, **k: None)
    monkeypatch.setattr(WatchlistScanner, "_fetch_similar_artists_from_musicmap",
                        lambda self, name, limit: [{"name": "Their Friend", "spotify_id": "tf"}])
    found = client.get("/api/graph/explore?name=New%20Band").get_json()
    assert [a["name"] for a in found["artists"]] == ["New Band", "Their Friend"]
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT source_artist_id FROM similar_artists").fetchone()[0] == "nb"


def test_genres_come_as_a_list_and_one_at_a_time(client, db, monkeypatch):
    with closing(db._get_connection()) as conn:
        for name in world.METAL:
            world.cached(conn, name, "metal")
        for name in world.JAZZ:
            world.cached(conn, name, "jazz")
        conn.commit()
        genre_shelf.build(conn)
    names = [g["name"] for g in client.get("/api/graph/genres").get_json()["genres"]]
    assert sorted(names) == ["Jazz", "Metal"]
    found = client.get("/api/graph/genre?name=Metal").get_json()
    assert found["total"] == 10 and found["mine"] == 7
    assert client.get("/api/graph/genre?name=Polka").get_json()["state"] == "unknown"
    with closing(db._get_connection()) as conn:
        from core.discovery.genre_blocks import ensure_table
        ensure_table(conn)
        conn.execute("INSERT INTO discovery_genre_blocks (profile_id, genre) VALUES (1, 'jazz')")
        conn.commit()
    assert [g["name"] for g in client.get("/api/graph/genres").get_json()["genres"]] == ["Metal"]


def test_pictures_are_asked_for_by_id_or_name(client, db):
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_artists SET image_url = '/library/1.jpg' WHERE name = 'Iron Anvil'")
        anvil = conn.execute("SELECT id FROM lib2_artists WHERE name = 'Iron Anvil'").fetchone()[0]
        world.cached(conn, "Iron Jaw", image="https://p/jaw.jpg")
        conn.commit()
    found = client.get(f"/api/graph/map/pictures?id={anvil}&id=x&name=Iron%20Jaw&name=Nobody").get_json()
    assert found == {"ids": {str(anvil): "/library/1.jpg"}, "names": {"Iron Jaw": "https://p/jaw.jpg", "Nobody": None}}


def test_a_preview_by_name_is_only_ever_that_artist(client, monkeypatch):
    class Found:
        def __init__(self, id, name):
            self.id, self.name = id, name

    class Deezer:
        def search_artists(self, name, limit):
            return [Found(1, "Iron Jaw Tribute"), Found(2, "Iron Jaw")]

        def get_artist_top_tracks(self, artist, limit):
            return [{"name": "Silent"}, {"name": f"Hit of {artist}", "preview_url": "https://p/x.mp3", "artists": ["Iron Jaw"]}]
    monkeypatch.setattr("api.source_playlists._get_deezer_client", lambda: Deezer())
    assert client.get("/api/graph/map/preview?name=iron%20jaw").get_json()["track"] == "Hit of 2"
    assert client.get("/api/graph/map/preview?deezer=7").get_json()["track"] == "Hit of 7"
    assert client.get("/api/graph/map/preview?name=Somebody").get_json() == {"success": False, "reason": "no_preview"}
    assert client.get("/api/graph/map/preview").status_code == 400


def test_the_card_says_what_the_watchlist_calls_need(client, db):
    with closing(db._get_connection()) as conn:
        anvil = conn.execute("SELECT id FROM lib2_artists WHERE name = 'Iron Anvil'").fetchone()[0]
        world.cached(conn, "Iron Jaw", "metal", entity="77")
        conn.commit()
    mine = client.get(f"/api/graph/map/artist?id={anvil}").get_json()
    assert mine["songs"] == 1 and mine["genre"] == "Metal" and not mine["watched"]
    assert mine["watch"] == {"source": "spotify", "id": "sp-Iron Anvil"}
    # theirs is filed under another id than the library's: that one has to go
    with closing(db._get_connection()) as conn:
        world.watch(conn, "Iron Anvil", deezer_artist_id="5")
        conn.commit()
    watched = client.get(f"/api/graph/map/artist?id={anvil}").get_json()
    assert watched["watched"] and watched["watch"] == {"source": "deezer", "id": "5"}
    other = client.get("/api/graph/map/artist?name=iron%20jaw").get_json()
    assert other["id"] is None and other["songs"] == 0 and other["watch"] == {"source": "deezer", "id": "77"}
    assert client.get("/api/graph/map/artist?name=Nobody%20Ever").status_code == 404
    assert client.get("/api/graph/map/artist").status_code == 400


def test_the_map_says_who_is_watched_now(client, db):
    assert client.get("/api/graph/map/watched").get_json() == {"ids": []}
    kept_map.make(db, "shared")
    with closing(db._get_connection()) as conn:
        world.watch(conn, "iron ANVIL")
        world.watch(conn, "Not In The Library")
        conn.commit()
        anvil = conn.execute("SELECT id FROM lib2_artists WHERE name = 'Iron Anvil'").fetchone()[0]
    assert client.get("/api/graph/map/watched").get_json() == {"ids": [anvil]}
