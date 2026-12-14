"""#2690 / #2689: the music wishlist page reads compact rows (only what it
draws), can page and filter on the server, and gets artist photos in their
own bounded request. the default answer is unchanged for everyone else."""

from __future__ import annotations

import json

import pytest

import core.wishlist.routes as routes_module
from core.wishlist.routes import artist_images_for_names, get_wishlist_tracks
from core.wishlist.selection import compact_wishlist_track, filter_wishlist_tracks
from tests.wishlist.test_routes import _build_runtime


def _heavy(i, *, artist="Blondie", album="Parallel Lines", retries=0, single=False):
    """a stored provider row as the issue's are: the album object with its
    whole tracklist and market lists"""
    markets = ["US", "GB", "DE", "FR", "JP", "BR", "CA", "AU", "MX", "ES"] * 18
    album_obj = {
        "name": album, "album_type": "single" if single else "album", "total_tracks": 1 if single else 12,
        "artists": [{"name": artist, "id": "a1", "external_urls": {"spotify": "x" * 60}}],
        "images": [{"url": f"/api/library/v2/artwork/album/{i}", "height": 640},
                   {"url": f"/api/library/v2/artwork/album/{i}", "height": 300},
                   {"url": f"https://cdn.example/{i}.jpg", "height": 64}],
        "available_markets": markets,
        "tracks": {"items": [{"name": f"t{n}", "available_markets": markets, "id": f"x{n}"}
                             for n in range(12)]},
    }
    sd = {"name": f"Song {i}", "artists": [{"name": artist, "id": "a1"}], "album": album_obj,
          "available_markets": markets}
    return {"id": f"t{i}", "spotify_track_id": f"t{i}", "name": f"Song {i}", "artist_name": artist,
            "spotify_data": sd, "track_data": sd, "album": album_obj, "retry_count": retries,
            "last_attempted": None, "failure_reason": "Not found" if retries else None,
            "source_info": {"lib2_track_id": 900 + i, "upgrade_check": i == 2, "original_quality": "MP3 128",
                            "playlist_name": "x" * 50}}


def test_a_compact_row_keeps_exactly_what_the_page_draws():
    row = compact_wishlist_track(_heavy(2))
    assert row["id"] == "t2" and row["spotify_track_id"] == "t2"
    sd = row["spotify_data"]
    assert sd["name"] == "Song 2" and sd["artists"] == [{"name": "Blondie"}]
    assert sd["album"] == {"name": "Parallel Lines",
                           "images": [{"url": "/api/library/v2/artwork/album/2"},
                                      {"url": "https://cdn.example/2.jpg"}],   # first two different
                           "artists": [{"name": "Blondie"}]}
    assert row["source_info"] == {"upgrade_check": True, "original_quality": "MP3 128", "lib2_track_id": 902}
    assert row["retry_count"] == 0 and "failure_reason" in row and "last_attempted" in row
    assert "track_data" not in row and "available_markets" not in json.dumps(row)


def test_compact_is_a_small_fraction_of_the_full_rows():
    rows = [_heavy(i) for i in range(200)]
    full = len(json.dumps(rows))
    small = len(json.dumps([compact_wishlist_track(r) for r in rows]))
    assert small * 20 < full, (small, full)


def test_a_string_payload_and_a_bare_album_name_still_compact():
    row = {"id": 1, "spotify_data": json.dumps({"name": "x", "album": "Bare", "artists": ["Solo"]}),
           "source_info": "not json"}
    out = compact_wishlist_track(row)
    assert out["spotify_data"] == {"name": "x", "artists": [{"name": "Solo"}], "album": "Bare"}
    assert "source_info" not in out


def test_filters_search_names_failing_and_one_artist():
    rows = [_heavy(1, artist="Blondie", album="Parallel Lines"),
            _heavy(2, artist="Prince", album="Purple Rain", retries=3),
            _heavy(3, artist="Guest", album="Purple Rain"),
            _heavy(4, artist="Blondie", album="Eat to the Beat", retries=5)]
    rows[2]["spotify_data"]["album"]["artists"] = [{"name": "Prince"}]       # a guest on Prince's album
    ids = lambda xs: [r["id"] for r in xs]  # noqa: E731
    assert ids(filter_wishlist_tracks(rows, q="purple")) == ["t2", "t3"]
    assert ids(filter_wishlist_tracks(rows, q="SONG 4")) == ["t4"]
    assert ids(filter_wishlist_tracks(rows, failing=True)) == ["t2", "t4"]
    assert ids(filter_wishlist_tracks(rows, artist="prince")) == ["t2", "t3"]   # lead or album artist
    assert ids(filter_wishlist_tracks(rows, artist="blondie", failing=True)) == ["t4"]


def test_pages_add_up_to_the_whole_list_and_the_total_counts_every_match():
    tracks = [_heavy(i, retries=3 if i % 2 else 0) for i in range(25)]
    runtime, *_ = _build_runtime(tracks=tracks)
    whole, _ = get_wishlist_tracks(runtime, category="albums", compact=True, images=False)
    assert whole["total"] == 25 and len(whole["tracks"]) == 25
    pages, offset = [], 0
    while True:
        page, status = get_wishlist_tracks(runtime, category="albums", limit=10, offset=offset,
                                           compact=True, images=False)
        assert status == 200 and page["total"] == 25 and page["offset"] == offset
        if not page["tracks"]:
            break
        pages += page["tracks"]
        offset += 10
    assert [t["id"] for t in pages] == [t["id"] for t in whole["tracks"]]
    failing, _ = get_wishlist_tracks(runtime, category="albums", failing=True, limit=5, compact=True)
    assert failing["total"] == 12 and len(failing["tracks"]) == 5


def test_without_the_new_options_the_answer_is_as_before():
    runtime, *_ = _build_runtime(tracks=[_heavy(1), _heavy(2)])
    payload, status = get_wishlist_tracks(runtime)
    assert status == 200 and payload["total"] == 2
    row = payload["tracks"][0]
    assert "track_data" in row and "available_markets" in row["spotify_data"]   # the full stored row
    assert payload["hidden_rows"] == 0


def test_images_off_skips_the_artist_photo_lookups(monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("artist photos were looked up")
    monkeypatch.setattr(routes_module, "_lib2_artist_ids_for_tracks", boom)
    monkeypatch.setattr(routes_module, "_lib2_artists_by_name", boom)
    monkeypatch.setattr(routes_module, "_lib2_artist_image_urls", boom)
    runtime, *_ = _build_runtime(tracks=[_heavy(1)])
    payload, status = get_wishlist_tracks(runtime, compact=True, images=False)
    assert status == 200 and payload["artist_images"] == {} and len(payload["tracks"]) == 1


def test_artist_photos_for_some_names_only(monkeypatch):
    seen = {}

    def fake_enrich(tracks, db, *, artists=True):
        seen["rows"] = [t["id"] for t in tracks]
        names = {t["artist_name"].lower() for t in tracks}
        return ({n: f"/photo/{n}" for n in names} | {"someone else": "/x"},
                {n: f"https://cdn/{n}" for n in names})
    monkeypatch.setattr(routes_module, "_enrich_wishlist_images", fake_enrich)
    runtime, *_ = _build_runtime(tracks=[_heavy(1, artist="Blondie"), _heavy(2, artist="Prince"),
                                         _heavy(3, artist="Cher")])
    payload, status = artist_images_for_names(runtime, ["blondie", "PRINCE"])
    assert status == 200
    assert seen["rows"] == ["t1", "t2"]                     # only their rows are resolved
    assert payload["artist_images"] == {"blondie": "/photo/blondie", "prince": "/photo/prince"}
    assert payload["artist_images_fallback"]["prince"] == "https://cdn/prince"
    empty, _ = artist_images_for_names(runtime, [])
    assert empty["artist_images"] == {}


def test_the_artist_photo_request_is_bounded(monkeypatch):
    asked = {}
    monkeypatch.setattr(routes_module, "_enrich_wishlist_images",
                        lambda tracks, db, **_: (asked.setdefault("n", len(tracks)) and {}, {}) or ({}, {}))
    runtime, *_ = _build_runtime(tracks=[_heavy(i, artist=f"A{i}") for i in range(400)])
    artist_images_for_names(runtime, [f"a{i}" for i in range(400)])
    assert asked["n"] == routes_module.ARTIST_IMAGES_MAX_NAMES


@pytest.mark.parametrize("args", [{"offset": 1000}, {"q": "nothing like this"}])
def test_past_the_end_or_no_match_is_an_empty_page_not_an_error(args):
    runtime, *_ = _build_runtime(tracks=[_heavy(1)])
    payload, status = get_wishlist_tracks(runtime, compact=True, **args)
    assert status == 200 and payload["tracks"] == []
