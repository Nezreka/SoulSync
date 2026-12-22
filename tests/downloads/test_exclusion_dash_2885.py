"""#2885: a title word starting with "-" reached slskd as a word to exclude,
so "メルト -MIKU EXPO …" left out every file with MIKU in its name."""

from types import SimpleNamespace

from core.downloads.master import _album_search_queries
from core.downloads.search_queries import automatic_search_queries, strip_exclusion_dashes
from core.matching_engine import MusicMatchingEngine


def _excludes(query: str) -> bool:
    return any(word.startswith('-') and len(word) > 1 for word in query.split())


def test_no_track_query_excludes_a_title_word():
    track = SimpleNamespace(
        name="メルト -MIKU EXPO 2014 in INDONESIA Live-",
        artists=["ryo (supercell)"],
        album="HATSUNE MIKU EXPO 2014 IN INDONESIA (Live)",
        duration_ms=284000,
        id="t1",
    )
    queries = automatic_search_queries(MusicMatchingEngine(), track)
    assert queries
    assert not [q for q in queries if _excludes(q)], queries
    assert any("MIKU EXPO" in q for q in queries)


def test_no_album_query_excludes_a_title_word():
    queries = _album_search_queries("Kalafina", "Kalafina LIVE -THE BEST 2015-", "2015")
    assert queries and not [q for q in queries if _excludes(q)], queries


def test_a_lone_dash_between_words_stays():
    assert strip_exclusion_dashes("Artist - Title") == "Artist - Title"
    assert strip_exclusion_dashes("Song -Blue Forest Version-") == "Song Blue Forest Version-"
    assert strip_exclusion_dashes("x --y") == "x y"
    assert strip_exclusion_dashes("") == ""
