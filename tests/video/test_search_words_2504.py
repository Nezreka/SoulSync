"""#2504: a title with a colon searched as the word "avengers:".

Release names never carry a colon ("Avengers.Endgame.2019"), and Soulseek
and most indexers match whole words, so "Avengers: Endgame 2019" found
nothing while "Avengers Endgame 2019" found 31. Every query the video
search sends now drops the punctuation releases never carry.
"""
import pytest

from core.video.prowlarr_search import build_strategies
from core.video.slskd_search import build_query, search_words


@pytest.mark.parametrize("title,words", [
    ("Avengers: Endgame", "Avengers Endgame"),
    ("Re:Zero kara Hajimeru Isekai Seikatsu", "Re Zero kara Hajimeru Isekai Seikatsu"),
    ("Mission: Impossible - Dead Reckoning Part One", "Mission Impossible - Dead Reckoning Part One"),
    ("Star Wars: Episode IV – A New Hope", "Star Wars Episode IV – A New Hope"),
    ("Who Framed Roger Rabbit?", "Who Framed Roger Rabbit"),
    ("Face/Off", "Face Off"),
    ("Spider-Man: No Way Home", "Spider-Man No Way Home"),
    ("Mr. Robot", "Mr. Robot"),
    ("Ocean's Eleven", "Ocean's Eleven"),
    ("Law & Order: SVU", "Law & Order SVU"),
    ("“Weird Al” Yankovic", "Weird Al Yankovic"),
    ("進撃の巨人: The Final Season", "進撃の巨人 The Final Season"),
    ("進撃の巨人：The Final Season", "進撃の巨人 The Final Season"),     # fullwidth colon
    ("名探偵コナン（劇場版）", "名探偵コナン 劇場版"),
    ("!!!", "!!!"),                                                          # all punctuation: as it is
    ("", ""),
    (None, ""),
])
def test_search_words(title, words):
    assert search_words(title) == words


def test_the_soulseek_and_wishlist_query_has_no_colon():
    assert build_query("movie", "Avengers: Endgame", year=2019) == "Avengers Endgame 2019"
    assert build_query("episode", "Re:Zero", season=1, episode=3) == "Re Zero S01E03"


def test_every_prowlarr_strategy_searches_words():
    strat = build_strategies("movie", "Avengers: Endgame", year=2019, tmdb_id=299534,
                             alt_titles=["Avengers: Endgame (Marvel)"])
    queries = [q for _t, q, _x in strat]
    assert queries and all(":" not in q for q in queries)
    assert ("search", "Avengers Endgame 2019", []) in strat


def test_a_typed_query_drops_the_colon_too():
    from api.video.downloads import custom_query
    assert custom_query({"query": "Avengers: Endgame 2019"}) == "Avengers Endgame 2019"
    assert custom_query({"query": "  "}) is None


def test_the_ext_to_manual_search_drops_the_colon_too():
    import inspect

    import api.video.downloads as d
    src = inspect.getsource(d)
    assert "extto_search(custom_query(body) or title" not in src
    assert "extto_search(typed or title" not in src
