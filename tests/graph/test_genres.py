"""one name for a genre, however a service spells it"""

import pytest

from core.graph import genres as G


@pytest.mark.parametrize("tag, genre", [
    ("Rap", "Hip-Hop"), ("hip hop", "Hip-Hop"), ("Hip-Hop/Rap", "Hip-Hop"), ("R&B/Soul", "R&B"), ("rnb", "R&B"),
    ("Drum'n'Bass", "Drum & Bass"), ("drum and bass", "Drum & Bass"), ("trap latino", "Latin"), ("Lo-Fi Beats", "Lo-fi"),
    ("lo-fi house", "House"), ("New Wave", "New Wave"), ("punk rock", "Punk"), ("Électronique electro", "Electronic"),
    ("K-Pop", "K-Pop"), ("Singer/Songwriter", "Folk"), ("Vaporwave", "Vaporwave"),
])
def test_a_tag_finds_its_genre(tag, genre):
    assert G.genre_of(tag) == genre


def test_a_tag_nobody_knows_keeps_its_name():
    assert G.genre_of("tuvan throat") == "Tuvan Throat"
    assert G.genre_of("  ") is None
    assert G.genre_of("x" * 60) is None


def test_the_first_tag_counts_unless_a_later_one_says_more_about_the_same():
    assert G.pick(["Electronic", "synthwave"]) == "Synthwave"
    assert G.pick(["Electronic", "country"]) == "Electronic"
    assert G.pick(["Jazz", "metal"]) == "Jazz"
    assert G.pick([]) is None and G.pick(None) is None


def test_a_long_list_goes_by_the_most():
    assert G.pick(["electro", "metal", "nu metal", "metalcore", "pop"]) == "Metal"


def test_a_christmas_album_makes_no_christmas_singer():
    assert G.pick(["Christmas", "Soul"]) == "R&B"
    assert G.pick(["Christmas"]) == "Holiday"


def test_a_small_genre_goes_to_its_parent_and_the_rest_to_other():
    genres = ["Electronic"] * 9 + ["IDM"] * 2 + ["Tuvan Throat"] + [None]
    placed = G.places(genres, least=6)
    assert placed == ["Electronic"] * 11 + ["Other", None]
