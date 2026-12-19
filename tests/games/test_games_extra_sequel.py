"""a wish for the first game in a series ("Twisted Metal") grabbed Twisted
Metal III: every word of the wanted title was in it. a release with a sequel
number right after the wanted words is a later game."""

import pytest

from core.games.search import _extra_sequel, _title_matches_game


@pytest.mark.parametrize("release", [
    "Twisted Metal III (USA) (Rev 1).chd",
    "Twisted Metal III (USA).7z",
    "Twisted Metal 4 (USA)",
])
def test_a_later_game_is_not_the_first(release):
    assert _extra_sequel(release, "Twisted Metal")
    assert not _title_matches_game(release, "Twisted Metal", "psx")


@pytest.mark.parametrize("release,wanted", [
    ("Twisted Metal (USA).chd", "Twisted Metal"),
    ("Twisted Metal 2 (USA)", "Twisted Metal 2"),
    ("Tekken (USA) (Disc 2)", "Tekken"),
    ("Twisted Metal - Small Brawl (USA)", "Twisted Metal"),
    ("Final Fantasy (USA)", "Final Fantasy"),
])
def test_the_game_itself_and_its_tags_still_match(release, wanted):
    assert not _extra_sequel(release, wanted)
