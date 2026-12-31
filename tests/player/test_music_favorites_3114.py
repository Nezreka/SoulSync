"""albums and artists marked as favorites: one mark for the player and the
music apps, for what's in the library and what isn't (#3114)."""

from __future__ import annotations

import pytest
from flask import Flask, g

from core.discovery import favorite_seeds
from core.player import music_favorites as M
from core.subsonic import catalogue as C
from core.subsonic import store as S
from tests.subsonic.conftest import Seed, mdb, seed  # noqa: F401 - fixtures


@pytest.fixture
def lib(seed):  # noqa: F811
    band = seed.artist("Band")
    here = seed.album(band, "Here", year=2019)
    seed.track(here, "One")
    gone = seed.album(band, "Not Here", year=2021)
    seed._x("UPDATE lib2_albums SET image_url = 'https://img.example/x.jpg' WHERE id = ?", (gone,))
    return {"band": band, "here": here, "gone": gone}


def test_in_the_library_or_not_it_is_listed_and_says_so(mdb, lib):  # noqa: F811
    for kind, item in (("album", lib["here"]), ("album", lib["gone"]), ("artist", lib["band"])):
        M.put(mdb, 1, kind, item, True)
    M.put(mdb, 1, "album", lib["here"], True)   # twice is once
    said = M.listed(mdb, 1)
    albums = {a["title"]: a for a in said["albums"]}
    assert {t: a["here"] for t, a in albums.items()} == {"Here": True, "Not Here": False}
    assert albums["Not Here"]["remote_image_url"] == "https://img.example/x.jpg"
    assert albums["Here"]["image_url"].startswith(f"/api/library/v2/artwork/album/{lib['here']}")
    assert [(a["name"], a["albums"], a["here"]) for a in said["artists"]] == [("Band", 1, True)]
    assert M.ids(mdb, 1) == {"album": [lib["gone"], lib["here"]], "artist": [lib["band"]]}
    M.put(mdb, 1, "album", lib["here"], False)
    assert [a["title"] for a in M.listed(mdb, 1)["albums"]] == ["Not Here"]


def test_a_star_from_a_music_app_is_the_same_mark(mdb, lib):  # noqa: F811
    S.star(mdb, 1, "al", lib["here"])
    assert [a["id"] for a in M.listed(mdb, 1)["albums"]] == [lib["here"]]
    M.put(mdb, 1, "album", lib["here"], False)
    assert S.stars(mdb, 1) == []


def test_everyone_has_their_own(mdb, lib):  # noqa: F811
    M.put(mdb, 1, "album", lib["here"], True)
    assert M.listed(mdb, 2) == {"albums": [], "artists": []}


def test_marking_wishes_for_nothing(mdb, lib):  # noqa: F811
    M.put(mdb, 1, "album", lib["gone"], True)
    with mdb._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_monitor_rules").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0] == 0


def test_what_the_library_never_heard_of_until_it_has_it(mdb, seed, lib):  # noqa: F811
    new = C._remember(mdb, "album", 501, name="Elsewhere", artist_name="Band", artist_provider_id="77",
                      release_date="2024-03-01", image_url="https://img.example/e.jpg")
    known = C._remember(mdb, "album", 502, name="here", artist_name="Band", artist_provider_id="77")
    who = C._remember(mdb, "artist", 88, name="Stranger")
    for kind, row in (("album", new), ("album", known), ("artist", who)):
        M.put(mdb, 1, kind, row["id"], True, catalogue=True)
    M.put(mdb, 1, "album", lib["here"], True)
    said = M.listed(mdb, 1)
    assert [(a["title"], a["id"], a["here"]) for a in said["albums"]] == [
        ("Here", lib["here"], True), ("Elsewhere", None, False)]   # the starred copy of "Here" is it
    assert said["albums"][1]["catalogue_id"] == new["id"] and said["albums"][1]["year"] == 2024
    assert [(a["name"], a["id"]) for a in said["artists"]] == [("Stranger", None)]
    # the library learns of it: the same mark, on the library's album now
    here = seed.album(lib["band"], "Elsewhere", year=2024)
    assert M.listed(mdb, 1)["albums"][1]["id"] == here


def test_what_a_profile_may_not_see_is_not_listed(mdb, lib, monkeypatch):  # noqa: F811
    M.put(mdb, 1, "album", lib["here"], True)
    monkeypatch.setattr("core.profile_visibility.explicit_hidden", lambda kind, ids, **k: set(ids))
    assert M.listed(mdb, 1)["albums"] == []


def test_a_mark_is_the_lightest_taste_signal(mdb, lib):  # noqa: F811
    favorite_seeds.clear_cache()
    assert favorite_seeds.favorite_artist_units(mdb, 1, admin_navidrome="") == {}
    M.put(mdb, 1, "album", lib["gone"], True)   # and it counts at once
    outside = C._remember(mdb, "artist", 88, name="Stranger")
    M.put(mdb, 1, "artist", outside["id"], True, catalogue=True)
    assert favorite_seeds.favorite_artist_units(mdb, 1, admin_navidrome="") == {"Band": 1.0, "Stranger": 1.0}


@pytest.mark.parametrize("kind,item", [("track", 1), ("album", "x"), (None, 1), ("album", None)])
def test_only_albums_and_artists(mdb, kind, item):  # noqa: F811
    with pytest.raises(M.FavoriteError):
        M.put(mdb, 1, kind, item, True)


@pytest.fixture
def client(mdb, monkeypatch):  # noqa: F811
    import api.player as player
    who = {"pid": 1}
    monkeypatch.setattr(player, "get_database", lambda: mdb)
    monkeypatch.setattr(player, "get_current_profile_id", lambda: who["pid"])
    app = Flask(__name__)

    @app.before_request
    def _stamp():
        g.is_admin = False

    app.register_blueprint(player.bp)
    c = app.test_client()
    c.who = who
    return c


def test_over_the_wire(client, mdb, lib, monkeypatch):  # noqa: F811
    url = "/api/player/music/favorites"
    assert client.put(url, json={"kind": "album", "id": lib["gone"], "on": True}).get_json() == {"success": True}
    assert client.get(f"{url}/ids").get_json() == {"success": True, "album": [lib["gone"]], "artist": []}
    assert [a["title"] for a in client.get(url).get_json()["albums"]] == ["Not Here"]
    assert client.put(url, json={"kind": "album", "id": 99999}).status_code == 404
    assert client.put(url, json={"kind": "song", "id": 1}).status_code == 400
    assert client.put(url, json=["x"]).status_code == 400
    row = C._remember(mdb, "album", 501, name="Elsewhere", artist_name="Band")
    monkeypatch.setattr(C, "tracklist", lambda db, r: [{"title": "A", "artist": None, "track": 1, "disc": 1,
                                                        "duration_ms": 1000, "provider_id": "9"}])
    got = client.get(f"{url}/catalogue/{row['id']}").get_json()["album"]
    assert got["tracks"] == [{"title": "A", "artist": "Band", "track_number": 1, "disc_number": 1, "duration_ms": 1000}]
    assert client.get(f"{url}/catalogue/999").status_code == 404
    client.who["pid"] = None
    assert client.get(url).status_code in (401, 403)
