"""One id that is not a MusicBrainz id must not hold back every play.

An album downloaded from the wishlist carries 'wishlist' where its artist's id
goes. With MusicBrainz as the source that word was stored as the artist's
musicbrainz_id, went out in ``artist_mbids``, and ListenBrainz refused the whole
request. The rows stay queued, so the same request was refused on every pass and
no play was ever scrobbled again."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core import listenbrainz_client as L
from core.imports import side_effects
from core.imports.context import get_provider_source_ids
from core.wishlist.album_grouping import group_wishlist_tracks_by_album
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_artist

REC = "b1a9c0e9-d987-4042-ae91-78d6a3267d69"
ART = "66fc5bf8-daa4-4241-b378-9bc9077939d2"


def _client(monkeypatch, response):
    client = L.ListenBrainzClient.__new__(L.ListenBrainzClient)
    client.base_url = "https://api.listenbrainz.org/1"
    client.token = "tok"
    monkeypatch.setattr(client, "is_authenticated", lambda: True)
    sent = []
    monkeypatch.setattr(client, "_make_request_with_retry",
                        lambda m, url, json=None, **k: sent.append(json) or response)
    return client, sent


class _Refused:
    status_code = 400
    text = '{"code":400,"error":"artist_mbids is not valid"}'

    def __bool__(self):     # what requests.Response does for a 4xx
        return False


def test_a_bad_id_is_left_out_and_every_play_still_goes(monkeypatch):
    client, sent = _client(monkeypatch, SimpleNamespace(status_code=200))
    assert client.submit_listens([
        {"artist": "Tool", "track": "Schism", "timestamp": 1700000000, "additional_info": {
            "recording_mbid": REC, "release_mbid": "wishlist_album", "artist_mbids": ["wishlist", ART],
            "isrc": "USVI20100331"}},
        {"artist": "Soen", "track": "Lotus", "timestamp": 1700000100,
         "additional_info": {"artist_mbids": ["wishlist"], "tracknumber": 2}},
    ])
    assert [p["track_metadata"]["additional_info"] for p in sent[0]["payload"]] == [
        {"recording_mbid": REC, "artist_mbids": [ART], "isrc": "USVI20100331", "submission_client": "SoulSync"},
        {"tracknumber": 2, "submission_client": "SoulSync"},
    ]


def test_a_refused_submit_logs_the_reason(monkeypatch):
    client, _sent = _client(monkeypatch, _Refused())
    said = []
    monkeypatch.setattr(L.logger, "warning", lambda msg, *a: said.append(msg))
    assert client.submit_listens([{"artist": "Tool", "track": "Schism", "timestamp": 1700000000}]) is False
    assert "400" in said[0] and "artist_mbids is not valid" in said[0]


def test_the_wishlist_artist_stand_in_is_not_a_provider_id():
    track = {"id": REC, "name": "A", "artists": [{"name": "Various Artists"}],
             "album": {"id": ART, "name": "Hits", "album_type": "compilation",
                       "artists": [{"name": "Various Artists"}]}}
    groups = group_wishlist_tracks_by_album([{"spotify_data": track}], min_tracks_per_album=1)
    artist = groups.album_groups[0].artist_context
    assert get_provider_source_ids({"source": "musicbrainz", "artist": artist})["artist_id"] == ""


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "m.db"))


def test_the_one_time_purge_frees_the_column_for_the_real_id(db):
    with db._get_connection() as conn:
        bad = seed_artist(conn, server_id="a", name="Various Artists", server_source="soulsync")
        good = seed_artist(conn, server_id="b", name="Tool", server_source="soulsync")
        conn.execute("UPDATE lib2_artists SET musicbrainz_id='wishlist', spotify_id='wishlist', external_ids=? "
                     "WHERE id=?", (json.dumps({"deezer": "wishlist", "itunes": "7"}), bad))
        conn.execute("UPDATE lib2_artists SET musicbrainz_id=? WHERE id=?", (ART, good))
        conn.execute("DROP TABLE IF EXISTS _wishlist_artist_ids_purged")
        db._purge_wishlist_artist_ids(conn.cursor())
        conn.commit()
        rows = {r[0]: r for r in conn.execute(
            "SELECT id, spotify_id, musicbrainz_id, external_ids FROM lib2_artists")}
        assert tuple(rows[bad])[1:3] == (None, None)
        assert json.loads(rows[bad][3]) == {"itunes": "7"}
        assert rows[good][2] == ART
        side_effects._fill_external_id(conn.cursor(), "lib2_artists", bad, "musicbrainz", REC)
        assert conn.execute("SELECT musicbrainz_id FROM lib2_artists WHERE id=?", (bad,)).fetchone()[0] == REC
