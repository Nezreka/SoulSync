"""#3061: a decade's card counted songs of every source and ones you own, and
the mix behind it, which asks the source in use alone, opened with nothing."""
from __future__ import annotations

import random
from contextlib import closing

import pytest

import core.metadata_service as metadata_service
from core.personalized_playlists import PersonalizedPlaylistsService
from database.music_database import MusicDatabase


@pytest.fixture
def pool(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    active = {"source": "deezer"}
    monkeypatch.setattr(metadata_service, "get_primary_source", lambda *a, **k: active["source"])

    def add(source, year, songs, *, artists=30, profile=1, start=0):
        with closing(db._get_connection()) as conn:
            conn.executemany(
                f"INSERT INTO discovery_pool ({source}_track_id, track_name, artist_name, album_name, source, "
                "release_date, profile_id, track_data_json) VALUES (?,?,?,?,?,?,?,'{}')",
                [(f"{source}{profile}{year}{n}", f"song {n}", f"artist {n % artists}", f"album {n}", source,
                  f"{year}-05-01", profile) for n in range(start, start + songs)])
            conn.commit()

    service = PersonalizedPlaylistsService(db)
    service.rng = random.Random(3)
    return service, add, active


def _opens_with(service):
    return {c["year"]: len(service.get_decade_playlist(c["year"], limit=50)) for c in service.decade_cards()}


def _says(service):
    return {c["year"]: c["track_count"] for c in service.decade_cards()}


def test_a_card_counts_the_source_its_mix_opens_with(pool):
    service, add, _ = pool
    add("spotify", 1965, 400)
    add("deezer", 1975, 30)
    add("deezer", 1985, 900, artists=300)
    assert _says(service) == {1970: 30, 1980: 50}
    assert _opens_with(service) == _says(service)


def test_a_decade_that_is_mostly_one_artist_says_what_it_keeps(pool):
    service, add, _ = pool
    add("deezer", 1965, 40, artists=1)
    says = _says(service)
    assert 0 < says[1960] < 40 and _opens_with(service) == says


def test_signed_out_of_spotify_the_pool_it_filled_still_shows(pool):
    """the source in use became the stand-in, the songs stayed spotify's"""
    service, add, _ = pool
    add("spotify", 1965, 60)
    add("itunes", 1965, 12)
    assert _opens_with(service) == {1960: 50}


def test_the_source_in_use_wins_when_it_has_songs(pool):
    service, add, active = pool
    add("spotify", 1965, 60)
    add("deezer", 1995, 12)
    assert _says(service) == {1990: 12}
    active["source"] = "spotify"
    assert _says(service) == {1960: 50}


def test_another_profiles_songs_never_choose_the_source(pool):
    service, add, _ = pool
    add("spotify", 1965, 60, profile=2)
    assert service._get_active_source() == "deezer" and service.decade_cards() == []


def test_songs_you_own_are_not_counted(pool, monkeypatch):
    service, add, _ = pool
    add("deezer", 1965, 400)
    with closing(service.database._get_connection()) as conn:
        ids = tuple(r[0] for r in conn.execute("SELECT id FROM discovery_pool ORDER BY id LIMIT 380"))
    import core.personalized_playlists as module
    monkeypatch.setattr(module, "_owned_pool_ids", lambda conn: (1.0, ids))
    assert _says(service) == {1960: 20} == _opens_with(service)


def test_the_page_gets_an_id_for_every_source(pool, monkeypatch):
    """deezer and itunes songs came with no id at all"""
    flask = pytest.importorskip("flask")
    import api.discover_routes as routes
    import core.personalized_playlists as module
    service, add, _ = pool
    add("deezer", 1965, 12)
    # the app has one of these for good, and an earlier test can have made it
    monkeypatch.setattr(module, "_personalized_playlists_instance", service)
    monkeypatch.setattr(routes, "get_database", lambda: service.database)
    monkeypatch.setattr(routes, "_spotify_client", lambda: None)
    app = flask.Flask(__name__)
    ask = routes.get_discover_decade_playlist
    while hasattr(ask, "__wrapped__"):
        ask = ask.__wrapped__
    with app.test_request_context():
        tracks = ask(1960).get_json()["tracks"]
    assert len(tracks) == 12 and all(t["id"].startswith("deezer") for t in tracks)
