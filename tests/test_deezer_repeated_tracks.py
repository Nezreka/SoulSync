"""Deezer lists some albums' tracks twice, the second time under other ids."""

from unittest.mock import MagicMock

import pytest

from core import deezer_client as DC


def _track(track_id, position, isrc, disc=1):
    return {"id": track_id, "title": f"song {position}", "isrc": isrc, "duration": 200,
            "track_position": position, "disk_number": disc, "artist": {"id": 1, "name": "A"}}


@pytest.fixture
def tracklist(monkeypatch):
    monkeypatch.setattr(DC, "get_metadata_cache", lambda: MagicMock(get_entity=lambda *a, **k: None))

    def ids(tracks):
        client = object.__new__(DC.DeezerClient)
        monkeypatch.setattr(client, "_api_get", lambda path, params=None: (
            {"data": tracks} if path.endswith("/tracks") else {"id": 280987, "title": "Paseo De Gracia"}),
            raising=False)
        result = client.get_album_tracks("280987")
        assert result["total"] == len(result["items"])
        return [t["id"] for t in result["items"]]
    return ids


def test_a_repeated_tracklist_is_listed_once(tracklist):
    # ids and isrcs as deezer sends them for album 280987
    assert tracklist([_track(2889841, 1, "ES5020900047"), _track(3567673, 1, "ES5020900047"),
                      _track(2889842, 2, "ES5020900043"), _track(3567674, 2, "ES5020900043")]) == ["2889841", "2889842"]


def test_the_same_recording_elsewhere_on_the_album_stays(tracklist):
    assert tracklist([_track(1, 1, "X"), _track(2, 9, "X"), _track(3, 1, "X", disc=2)]) == ["1", "2", "3"]


def test_two_songs_at_one_position_stay(tracklist):
    assert tracklist([_track(1, 1, "X"), _track(2, 1, "Y")]) == ["1", "2"]


def test_without_an_isrc_nothing_is_dropped(tracklist):
    assert tracklist([_track(1, 1, ""), _track(2, 1, ""), _track(3, 1, None)]) == ["1", "2", "3"]
