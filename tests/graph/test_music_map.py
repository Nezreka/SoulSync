"""the whole library on one map, and who's missing from it"""

import json
from contextlib import closing

import numpy as np
import pytest

from core.graph import kept_map, music_map
from core.graph.neighbours import Links, fill_in
from core.library_scope import library_scope
from database.music_database import MusicDatabase
from tests import lib2_seed as seed
from tests.graph import world


@pytest.fixture()
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "music.db"))


def _names(found, group):
    return {found["artists"]["name"][i] for i, g in enumerate(found["near"]["group"]) if g == group}


def test_artists_who_sound_alike_share_an_island(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        found = music_map.build(conn, chart=world.chart())
    assert len(found["artists"]["id"]) == 21
    islands = [_names(found, g) for g in range(len(found["near"]["islands"]))]
    assert sorted(map(sorted, islands)) == sorted(sorted(group[:7]) for group in world.SCENES.values())
    assert {i["genre"] for i in found["near"]["islands"]} == {"Metal", "Jazz", "Lo-fi"}
    assert {i["genre"] for i in found["genre"]["islands"]} == {"Metal", "Jazz", "Lo-fi"}


def test_a_library_no_taste_map_knows_goes_by_what_the_services_named(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        for group in world.SCENES.values():
            for name in group[:7]:
                world.similar(conn, f"sp-{name}", *[n for n in group[:7] if n != name])
        found = music_map.build(conn)
    assert len(found["near"]["islands"]) == 3 and len(found["links"]["a"]) == 3 * 21


def test_a_scene_of_two_genres_is_called_by_both(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        for name in world.METAL[4:7]:
            conn.execute("UPDATE lib2_artists SET genres = '[\"punk\"]' WHERE name = ?", (name,))
        found = music_map.build(conn, chart=world.chart())
    called = {i["genre"]: i.get("also") for i in found["near"]["islands"]}
    assert called == {"Metal": "Punk", "Jazz": None, "Lo-fi": None}


def test_somebody_untagged_takes_the_genre_of_their_company(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        world.own(conn, "Iron Hammer")
        found = music_map.build(conn, chart=world.chart())
    at = found["artists"]["name"].index("Iron Hammer")
    assert found["genres"][found["artists"]["genre"][at]] == "Metal" and found["artists"]["guess"][at] == 1


def test_a_tag_nobody_around_shares_is_put_right():
    # eight metal bands, and one of them filed under New Age
    genres = ["New Age"] + ["Metal"] * 8
    links = Links(np.zeros(8, int), np.arange(1, 9), np.ones(8))
    fixed, guessed = fill_in(genres, links)
    assert fixed[0] == "Metal" and guessed[0]
    # but nobody is put away as plain "Electronic"
    assert fill_in(["New Age"] + ["Electronic"] * 8, links)[0][0] == "New Age"


def test_only_the_library_asked_for_is_on_it(db, monkeypatch):
    """review 5 R5-C-4: lib2_artists also holds watched and catalogue-only
    artists, featured guests and other people's own libraries"""
    monkeypatch.setattr("core.library_scope.any_own_library_exists", lambda: True)
    with closing(db._get_connection()) as conn:
        song = seed.track(conn, "Owned Band", "LP", "Song")
        seed.artist(conn, "Catalogue Only")
        conn.execute("INSERT INTO lib2_track_artists (track_id, artist_id, role, position) VALUES (?, ?, 'featured', 1)",
                     (song, seed.artist(conn, "Guest Star")))
        theirs = seed.track(conn, "Their Band", "LP", "Song")
        conn.execute("UPDATE lib2_track_files SET owner_profile_id = 2 WHERE track_id = ?", (theirs,))
        conn.commit()
        with library_scope("shared"):
            assert music_map.build(conn)["artists"]["name"] == ["Owned Band"]
        with library_scope(2):
            assert music_map.build(conn)["artists"]["name"] == ["Their Band"]


def test_two_rows_of_one_name_are_one_artist(db):
    with closing(db._get_connection()) as conn:
        world.own(conn, "Iron Anvil", "metal")
        world.own(conn, "IRON ANVIL", "metal")
        assert len(music_map.build(conn)["artists"]["id"]) == 1


def test_an_empty_library_has_an_empty_map(db):
    with closing(db._get_connection()) as conn:
        found = music_map.build(conn, chart=world.chart())
        assert found["artists"]["id"] == []
        assert music_map.find_missing(conn, found)["islands"] == []


def test_everybody_stays_where_they_were_when_somebody_new_comes(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        first = music_map.build(conn, chart=world.chart())
        new = world.own(conn, "Blue Horn", "jazz")
        again = music_map.build(conn, chart=world.chart(), before=first)
    at = {a: i for i, a in enumerate(again["artists"]["id"])}
    moved = [max(abs(first["near"][k][i] - again["near"][k][at[a]]) for k in "xy")
             for i, a in enumerate(first["artists"]["id"])]
    assert max(moved) < 1.5 and new in at
    hue = {i["genre"]: i["hue"] for i in first["near"]["islands"]}
    assert {i["genre"]: i["hue"] for i in again["near"]["islands"]} == hue


def test_who_is_missing_stands_at_the_island_they_belong_to(db):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        world.similar(conn, "sp-Iron Anvil", "Iron Hammer", "Somebody Else", image_url="https://p/1.jpg",
                      genres=json.dumps(["Thrash metal"]), similar_artist_deezer_id="77")
        world.similar(conn, "sp-Iron Bell", "iron hammer")
        found = music_map.build(conn, chart=world.chart())
        missing = music_map.find_missing(conn, found, chart=world.chart())
    for g, here in enumerate(missing["islands"]):
        genre = found["near"]["islands"][g]["genre"]
        group = {"Metal": world.METAL, "Jazz": world.JAZZ, "Lo-fi": world.LOFI}[genre]
        assert set(group[7:]) <= {w["name"] for w in here}
        assert not {w["key"] for w in here} & {n.casefold() for n in group[:7]}
    metal = next(h for g, h in enumerate(missing["islands"]) if found["near"]["islands"][g]["genre"] == "Metal")
    hammer = next(w for w in metal if w["key"] == "iron hammer")
    assert metal[0] is hammer       # two services and the taste map say so
    assert hammer["image"] == "https://p/1.jpg" and hammer["ids"]["deezer"] == "77" and hammer["genre"] == "Metal"
    shore = music_map.on_the_shore(found, missing["islands"], each=lambda n: 2)
    assert len(shore["artists"]) == 6
    for one in shore["artists"]:
        island = shore["islands"][one["island"]]
        assert np.hypot(one["x"] - island["x"], one["y"] - island["y"]) <= island["r"] + .1


def test_a_profile_that_may_not_see_somebody_never_hears_of_them(db):
    with closing(db._get_connection()) as conn:
        ids = world.library(conn)
        found = music_map.build(conn, chart=world.chart())
        missing = music_map.find_missing(conn, found, chart=world.chart())
    seen = {ids[n] for n in world.JAZZ[:7]} | {ids["Iron Bell"]}
    some = music_map.only(found, seen)
    assert set(some["artists"]["id"]) == seen and some["genres"] == ["Jazz", "Metal"]
    assert max(some["links"]["a"] + some["links"]["b"]) < len(seen)
    tops = {some["artists"]["name"][i] for island in some["near"]["islands"] for i in island["top"]}
    assert tops <= set(world.JAZZ[:7]) | {"Iron Bell"}
    here = music_map.only_missing(found, missing["islands"], seen)
    assert len(here) == len(some["near"]["islands"])
    assert all(b < len(seen) for island in here for w in island for b in w["by"])
    assert not any(w["name"] in world.LOFI for island in here for w in island)


# ── kept ────────────────────────────────────────────────────────────────────

@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(kept_map, "folder", lambda: tmp_path / "discovery")
    monkeypatch.setattr("core.discovery.taste_map.current", world.chart)
    kept_map.forget()
    yield tmp_path / "discovery"
    kept_map.forget()


def test_the_map_is_kept_and_read_back(db, home, monkeypatch):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        conn.commit()
    kept_map.make(db, "shared")
    kept_map.forget()
    monkeypatch.setattr(kept_map, "_start", lambda *a, **k: None)
    state, kept = kept_map.ask(db, "shared")
    assert state == "ready" and len(kept.found["artists"]["id"]) == 21
    assert len(kept.missing["islands"]) == 3
    assert b"signature" not in __import__("gzip").decompress(kept.packed)


def test_asking_never_waits_and_a_failure_is_said(db, home, monkeypatch):
    started = []
    monkeypatch.setattr(kept_map, "_start", lambda *a, **k: started.append(k))
    assert kept_map.ask(db, "shared")[0] == "building" and started == [{"look_first": False}]
    kept = kept_map._map_for("shared")
    kept.failed, kept.error = kept_map.clock.tick(), "no such table"
    assert kept_map.ask(db, "shared")[0] == "failed"


def test_it_is_made_again_only_when_the_library_changed(db, home, monkeypatch):
    with closing(db._get_connection()) as conn:
        world.library(conn)
        conn.commit()
    found = kept_map.make(db, "shared")
    assert not kept_map._changed(db, "shared", found)
    with closing(db._get_connection()) as conn:
        world.own(conn, "Blue Horn", "jazz")
        conn.commit()
    # one more artist waits its half hour, a tenth of a library more doesn't
    assert not kept_map._changed(db, "shared", found)
    now = kept_map.clock.now()
    monkeypatch.setattr(kept_map.clock, "now", lambda: now + kept_map.SETTLE_S + 5, raising=False)
    assert kept_map._changed(db, "shared", found)


def test_every_library_has_its_own(home):
    assert kept_map.scope_name("shared") != kept_map.scope_name(3) != kept_map.scope_name(None)


def test_a_broken_file_counts_as_none(db, home, monkeypatch):
    home.mkdir(parents=True)
    (home / "music-map-shared.json.gz").write_bytes(b"half a fi")
    monkeypatch.setattr(kept_map, "_start", lambda *a, **k: None)
    assert kept_map.ask(db, "shared")[0] == "building"
