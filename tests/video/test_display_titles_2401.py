"""#2401: the titles the library shows, from Thibs' list.

a french film has no french alternative title on tmdb (its original one
already is), and tmdb leaves the french translation's title empty, so
"Les Tontons flingueurs" was never france's name and its working title
"Le terminus des prétentieux" showed instead. the library also only searched
and sorted by the server's title, so a title shown as its french name was
not found by that name and sat where its english one would."""

from __future__ import annotations

import json

import pytest

from core.video import display_titles as dt
from core.video import library_manager as lm
from core.video.enrichment.clients import parse_title_identity
from database.video_database import VideoDatabase

# Crooks in Clover (1963), the shape tmdb sends with alternative_titles and
# translations appended: the french translation is empty, france's only
# alternative title is a working title
TONTONS = {
    "id": 2621, "title": "Crooks in Clover", "original_title": "Les Tontons flingueurs",
    "original_language": "fr", "release_date": "1963-11-27", "origin_country": ["FR"],
    "alternative_titles": {"titles": [
        {"iso_3166_1": "FR", "title": "Le terminus des prétentieux", "type": "working title"},
        {"iso_3166_1": "DE", "title": "Mein Onkel, der Gangster", "type": ""},
    ]},
    "translations": {"translations": [
        {"iso_3166_1": "FR", "iso_639_1": "fr", "data": {"title": ""}},
        {"iso_3166_1": "US", "iso_639_1": "en", "data": {"title": "Crooks in Clover"}},
    ]},
}
# Delusions of Grandeur (1971): a working title and the official one, both french
FOLIE = {
    "id": 2622, "title": "Delusions of Grandeur", "original_title": "La Folie des grandeurs",
    "original_language": "fr", "release_date": "1971-12-08",
    "production_countries": [{"iso_3166_1": "FR", "name": "France"}],
    "alternative_titles": {"titles": [
        {"iso_3166_1": "FR", "title": "Les sombres héros", "type": "working title"},
        {"iso_3166_1": "FR", "title": "La Folie des grandeurs", "type": ""},
    ]},
    "translations": {"translations": []},
}
# The Bet: no french name anywhere but the original
BET = {
    "id": 2623, "title": "The Bet", "original_title": "Le Pari", "original_language": "fr",
    "release_date": "1997-01-01", "origin_country": ["FR"],
    "alternative_titles": {"titles": []}, "translations": {"translations": []},
}


@pytest.mark.parametrize("raw, want", [
    (TONTONS, "Les Tontons flingueurs"),
    (FOLIE, "La Folie des grandeurs"),
    (BET, "Le Pari"),
])
def test_a_french_film_is_its_original_title_in_france(raw, want):
    ident = parse_title_identity("movie", raw)
    assert ident["regional"]["FR"][0] == want
    assert dt.pick("FR", ident["original_name"], ident["regional"]) == want


def test_a_working_title_is_never_a_name():
    for raw in (TONTONS, FOLIE):
        names = [n for ns in parse_title_identity("movie", raw)["regional"].values() for n in ns]
        assert "Le terminus des prétentieux" not in names
        assert "Les sombres héros" not in names


def test_a_country_whose_name_is_the_english_one_shows_it():
    # it was left out as "the english name", so the US showed nothing of its own
    assert parse_title_identity("movie", TONTONS)["regional"]["US"] == ["Crooks in Clover"]
    assert parse_title_identity("movie", TONTONS)["regional"]["DE"] == ["Mein Onkel, der Gangster"]


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(dt, "maybe_backfill", lambda force=False: False)
    lm.forget()
    d = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    for sid, title, tmdb in (("1", "Crooks in Clover", 2621), ("2", "Brazil", 68),
                             ("3", "Delusions of Grandeur", 2622)):
        d.upsert_movie("plex", {"server_id": sid, "title": title, "year": 1970,
                                "tmdb_id": tmdb, "files": []})
    conn = d._get_connection()
    for raw in (TONTONS, FOLIE):
        dt.store(conn, "movie", raw["id"], parse_title_identity("movie", raw))
    conn.commit()
    conn.close()
    yield d
    lm.forget()


def _library(d, **args):
    return [r["title"] for r in d.query_library("movies", **args)["items"]]


def _manager(d, **args):
    return [r["title"] for r in lm.titles(d, "movies", args)["items"]]


@pytest.mark.parametrize("read", [_library, _manager])
def test_the_library_finds_a_title_by_its_french_and_original_names(db, read):
    db.set_setting(dt.SETTING, "FR")
    assert read(db, search="tontons") == ["Crooks in Clover"]
    assert read(db, search="folie des") == ["Delusions of Grandeur"]
    # the server's own name still finds it
    assert read(db, search="crooks") == ["Crooks in Clover"]
    db.set_setting(dt.SETTING, "original")
    assert read(db, search="tontons") == ["Crooks in Clover"]


@pytest.mark.parametrize("read", [_library, _manager])
def test_the_library_sorts_by_the_name_it_shows(db, read):
    assert read(db, sort="title") == ["Brazil", "Crooks in Clover", "Delusions of Grandeur"]
    db.set_setting(dt.SETTING, "FR")
    lm.forget()
    # La Folie, Les Tontons: both after Brazil, in the order france reads them
    assert read(db, sort="title") == ["Brazil", "Delusions of Grandeur", "Crooks in Clover"]
    assert read(db, letter="l") == ["Delusions of Grandeur", "Crooks in Clover"]


def test_names_kept_the_old_way_are_asked_for_again(db):
    # a name stored before #2401: the working title as france's
    conn = db._get_connection()
    conn.execute("UPDATE video_title_names SET regional = ? WHERE tmdb_id = 2621",
                 (json.dumps({"FR": ["Le terminus des prétentieux"]}),))
    # and kept before names carried a version
    conn.execute("DELETE FROM video_settings WHERE key = ?", (dt.NAMES_VERSION_SETTING,))
    conn.commit()
    conn.close()
    asked = []

    def identity(kind, tmdb_id):
        asked.append(tmdb_id)
        raw = {2621: TONTONS, 2622: FOLIE}.get(tmdb_id)
        return parse_title_identity(kind, raw) if raw else {}

    dt.backfill(db, identity=identity)
    assert 2621 in asked
    conn = db._get_connection()
    regional = json.loads(conn.execute(
        "SELECT regional FROM video_title_names WHERE tmdb_id = 2621").fetchone()[0])
    conn.close()
    assert regional["FR"][0] == "Les Tontons flingueurs"
    # once: the next pass asks only about titles still without names
    asked.clear()
    dt.backfill(db, identity=identity)
    assert asked == [68]
