"""#2486: Deezer as the metadata source.

Deezer can list one artist twice (Main and again as Featured), and the tags
got every name twice. and /track/<id> gives the album no artist, so the
song's singer stood in as album artist and one album split in two."""
from core.deezer_client import DeezerClient, Track, contributor_names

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


def test_an_unreadable_album_keeps_the_songs_artist():
    data = _client(None)._build_enhanced_track({
        "id": 5, "title": "Song", "artist": {"name": "Singer"}, "album": {"id": 7, "title": "A"}})
    assert data["album"]["artists"] == ["Singer"]
