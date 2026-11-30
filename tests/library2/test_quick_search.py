"""The search box's music answer (core/library2/quick_search.py).

the player searched through the library's page readers: 11s for artists, 5s
for albums, 2s for songs on the live library, before any load. the quick read
answers the same question (what you own that matches) from the names alone.
"""

import pytest

from core.library2.quick_search import quick_search
from core.library2.schema import ensure_library_v2_schema
from tests import lib2_seed


@pytest.fixture()
def conn(tmp_path):
    c = lib2_seed.row_conn(str(tmp_path / "quick.db"))
    ensure_library_v2_schema(c)
    for artist, album, title, owned in (
        ("Radiohead", "OK Computer", "Paranoid Android", True),
        ("Radiohead", "Kid A", "Idioteque", True),
        ("Radiohead Tribute Band", "Covers", "Creep", True),
        ("The Radiohead Collective", "Live", "Airbag", True),
        ("Björk", "Post", "Army of Me", True),
        ("Nobody Owns Me", "Wishlist Only", "Radiohead Mentioned", False),
    ):
        lib2_seed.track(c, artist, album, title, owned=owned)
    c.commit()
    yield c
    c.close()


def test_an_exact_name_leads_then_prefix_then_the_rest(conn):
    names = [a["name"] for a in quick_search(conn, "radiohead")["artists"]]
    assert names == ["Radiohead", "Radiohead Tribute Band", "The Radiohead Collective"]


def test_an_artists_albums_come_up_by_its_name(conn):
    titles = {a["title"] for a in quick_search(conn, "radiohead")["albums"]}
    assert {"OK Computer", "Kid A"} <= titles


def test_only_what_you_own(conn):
    out = quick_search(conn, "nobody")
    assert out["artists"] == [] and out["albums"] == []
    songs = [s["title"] for s in quick_search(conn, "radiohead")["songs"]]
    assert "Radiohead Mentioned" not in songs


def test_counts_are_what_you_own(conn):
    top = quick_search(conn, "radiohead")["artists"][0]
    assert (top["album_count"], top["track_count"]) == (2, 2)
    album = next(a for a in quick_search(conn, "kid a")["albums"] if a["title"] == "Kid A")
    assert album["tracks_present"] == 1 and album["artist_name"] == "Radiohead"


def test_accents_fold_both_ways(conn):
    assert [a["name"] for a in quick_search(conn, "bjork")["artists"]] == ["Björk"]
    assert [s["title"] for s in quick_search(conn, "army")["songs"]] == ["Army of Me"]


def test_an_empty_query_reads_nothing(conn):
    assert quick_search(conn, "   ") == {"artists": [], "albums": [], "songs": []}
