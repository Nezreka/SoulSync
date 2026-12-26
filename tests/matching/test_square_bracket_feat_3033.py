"""#3033: "[feat. X]" went to Soulseek as the word "featured" and found nothing."""

from types import SimpleNamespace

import pytest

from core.matching_engine import MusicMatchingEngine


def _queries(name, album="Hybrid Theory (20th Anniversary Edition)"):
    return MusicMatchingEngine().generate_download_queries(SimpleNamespace(
        id="x", duration_ms=278000, artists=["Linkin Park"], album=album, name=name))


@pytest.mark.parametrize("credit", ["[feat. Stephen Richards]", "[ft. Stephen Richards]",
                                    "[featuring Stephen Richards]", "(feat. Stephen Richards)"])
def test_no_query_carries_the_guest(credit):
    queries = _queries(f"P5hng Me A*wy (Mike Shinoda Reanimation) {credit}")
    assert queries
    for query in queries:
        assert "featur" not in query and "stephen" not in query.lower(), query


def test_both_brackets_read_the_same():
    clean = MusicMatchingEngine().clean_title
    assert clean("Song [feat. X]") == clean("Song (feat. X)") == clean("Song") == "song"


def test_other_square_brackets_stay():
    clean = MusicMatchingEngine().clean_title
    assert "remix" in clean("Song [Feature Remix]") and "live" in clean("Song [Live]")
