"""#2486: Deezer as the metadata source.

Deezer can list one artist twice (Main and again as Featured), and the tags
got every name twice. and /track/<id> gives the album no artist, so the
song's singer stood in as album artist and one album split in two."""
import pytest

import core.deezer_client as _dz
from core.deezer_client import DeezerClient, Track, contributor_names


@pytest.fixture(autouse=True)
def _empty_cache(monkeypatch):
    """hermetic: no test reads the real metadata cache"""
    class Empty:
        def get_entity(self, *_a):
            return None
    monkeypatch.setattr(_dz, "get_metadata_cache", lambda: Empty())

AUTOMOTIVO = [
    {"id": 182144827, "name": "glichery", "role": "Main"},
    {"id": 155230742, "name": "Staarz", "role": "Main"},
    {"id": 112988802, "name": "Bibi Babydoll", "role": "Main"},
    {"id": 155230742, "name": "Staarz", "role": "Featured"},
    {"id": 112988802, "name": "Bibi Babydoll", "role": "Featured"},
    {"id": 182144827, "name": "glichery", "role": "Featured"},
]


def test_each_contributor_once_in_deezers_order():
    assert contributor_names(AUTOMOTIVO, "glichery") == ["glichery", "Staarz", "Bibi Babydoll"]
    # no id: by name, any case
    assert contributor_names([{"name": "A"}, {"name": "a"}, {"name": "B"}], "A") == ["A", "B"]
    assert contributor_names([], "Solo") == ["Solo"]
    assert contributor_names([{"id": 1, "name": "Solo"}], "Solo") == ["Solo"]


def test_the_search_result_track_dedupes_too():
    track = Track.from_deezer_track({"id": 1, "title": "Automotivo (REMIX)", "artist": {"name": "glichery"},
                                     "album": {"id": 9, "title": "X"}, "contributors": AUTOMOTIVO})
    assert track.artists == ["glichery", "Staarz", "Bibi Babydoll"]


def _client(album_raw):
    client = object.__new__(DeezerClient)
    client.get_album_raw = lambda album_id: album_raw
    return client


def test_the_album_artist_is_the_albums_own(monkeypatch):
    client = _client({"id": 966660241, "artist": {"id": 66097182, "name": "Maclaine Diemer"}})
    data = client._build_enhanced_track({
        "id": 5, "title": "Tarir, the Forgotten City", "artist": {"name": "Lena Raine"},
        "album": {"id": 966660241, "title": "Guild Wars 2: Heart of Thorns"},
        "contributors": [{"id": 1, "name": "Lena Raine"}]})
    assert data["artists"] == ["Lena Raine"]
    assert data["album"]["artists"] == ["Maclaine Diemer"]


def test_a_cached_album_costs_no_rate_limit_slot(monkeypatch):
    """get_album_raw waits for a throttle slot before its cache check: a
    cached album (any cached album, a search's too) is read straight from the
    cache, and deezer is only asked on a miss"""
    import core.deezer_client as dz

    class Cache:
        def get_entity(self, source, kind, eid):
            return {"id": 7, "title": "A", "artist": {"name": "Album Artist"}} if eid == "7" else None

    monkeypatch.setattr(dz, "get_metadata_cache", lambda: Cache())
    asked = []
    client = object.__new__(DeezerClient)
    client.get_album_raw = lambda album_id: asked.append(album_id) or {"artist": {"name": "Fetched"}}
    hit = client._build_enhanced_track({"id": 1, "title": "S", "artist": {"name": "Singer"},
                                        "album": {"id": 7, "title": "A"}})
    assert hit["album"]["artists"] == ["Album Artist"] and asked == []
    miss = client._build_enhanced_track({"id": 2, "title": "S", "artist": {"name": "Singer"},
                                         "album": {"id": 8, "title": "B"}})
    assert miss["album"]["artists"] == ["Fetched"] and asked == ["8"]


def test_two_different_artists_with_one_name_both_stay():
    two = [{"id": 1, "name": "Ghost"}, {"id": 2, "name": "Ghost"}, {"id": 1, "name": "Ghost"}]
    assert contributor_names(two, "Ghost") == ["Ghost", "Ghost"]


def test_an_entry_without_an_id_is_the_named_artist_again():
    """deezer listing staarz with an id and again without one: once"""
    either = [{"id": 1, "name": "glichery"}, {"id": 2, "name": "Staarz"}, {"name": "staarz"}]
    assert contributor_names(either, "glichery") == ["glichery", "Staarz"]
    first = [{"name": "Staarz"}, {"id": 2, "name": "Staarz"}, {"id": 3, "name": "Bibi"}]
    assert contributor_names(first, "Staarz") == ["Staarz", "Bibi"]


def test_an_unreadable_album_keeps_the_songs_artist():
    data = _client(None)._build_enhanced_track({
        "id": 5, "title": "Song", "artist": {"name": "Singer"}, "album": {"id": 7, "title": "A"}})
    assert data["album"]["artists"] == ["Singer"]
