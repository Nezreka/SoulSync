"""Library and provider credits with different artist separators (#3137)."""

import pytest

from core.subsonic import on_the_fly as otf


@pytest.mark.parametrize("library, source", [
    ("北星; Mira", "北星 & Mira"),
    ("北星 & Mira", "北星, Mira"),
    ("北星  &  Mira", "北星"),
])
def test_search_skips_owned_credit_before_applying_limit(mdb, library, source):
    def search(query, limit):
        return [
            {"artist": source, "title": "Orbit"},
            {"artist": source, "title": "Orbit (Live)"},
        ]

    with mdb._get_connection() as conn:
        songs = otf.search_unowned(
            conn, mdb, "Orbit", limit=1, owned_pairs={(library, "Orbit")},
            external_search=search,
        )
    assert [song["title"] for song in songs] == ["Orbit (Live)"]


def test_similar_songs_skip_owned_credit_but_keep_unspaced_ampersand(mdb):
    with mdb._get_connection() as conn:
        conn.executemany(
            """INSERT INTO discovery_pool
               (deezer_track_id, source, track_name, artist_name, album_name,
                duration_ms, track_data_json, artist_genres, profile_id)
               VALUES (?, 'deezer', 'Orbit', ?, 'Sky', 120000, '{}', '["ambient"]', 1)""",
            [("101", "North & Mira"), ("102", "North&Mira")],
        )
        conn.commit()
        songs = otf.similar_unowned(
            conn, mdb, seed_artist_name="", seed_genres=["ambient"],
            owned_pairs={("North; Mira", "Orbit")},
        )
    assert [song["artist"] for song in songs] == ["North&Mira"]


@pytest.mark.parametrize("artist", ["AT&T", "AT& T", "AT &T"])
def test_ampersand_needs_space_on_both_sides(artist):
    seen = otf._Seen([("AT", "Orbit")])
    assert seen.add(artist, "Orbit")
    assert not seen.add(artist, "Orbit")
