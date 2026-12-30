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


def test_one_wrong_word_does_not_decide_a_genre():
    # as this library had them: a tag nobody else agrees with
    assert G.voted(["Electronic"], [["Rock"]], [["Rock"]] * 30 + [["Pop"]] * 4) == "Rock"
    assert G.voted(["Electronic", "Alternative rock"], [["Alternative"]], [["Alternative"]] * 9) == "Alternative"
    assert G.voted(["Holiday", "Art pop"], [["Pop"]], [["Electronic", "Pop"]] * 25 + [["Pop/Rock"]] * 15) == "Pop"
    assert G.voted(["Electronic"], [["Hip-Hop/Rap"]], [["Rap"]] * 15) == "Hip-Hop"


def test_what_is_really_electronic_stays_so():
    assert G.voted(["Electronic"], [["Electronic"]], [["Electronic"]] * 6) == "Electronic"
    assert G.voted(["Electronic"]) == "Electronic"
    # and a closer word is taken over a broad one
    assert G.voted(["Electronic"], [["Dance"]], [["House"]] * 3) == "House"


def test_the_closer_word_is_not_lost_among_broad_ones():
    assert G.voted(["Lo-fi"], [["Hip-Hop/Rap"]], [["Hip Hop"]] * 3 + [["Electronic"]]) == "Lo-fi"
    assert G.voted(["Electro"], [["Dance"]], [["Dance"], ["House"], ["Electronic"]] * 6) == "House"
    # a wrong particular word loses against a whole shelf
    assert G.voted(["Gospel"], [["Electronic"], ["Rock"]], [["Electronic"]] * 23) == "Electronic"


def test_nobody_says_anything():
    assert G.voted([], [], [[], [""]]) is None
    assert G.voted(["Christmas"], [], [["Holiday"]]) == "Holiday"
