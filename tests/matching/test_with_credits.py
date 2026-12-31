""""(with X)" in a title is a guest credit, like "(feat. X)", in the matching
and in the searches. A title whose own words are in the bracket is not."""

from types import SimpleNamespace as NS

import pytest

from core.downloads.soulseek_identity import match_track
from core.downloads.staging import _staging_title_variants
from core.matching_engine import MusicMatchingEngine
from core.text.title_match import strip_with_credits

BAR = 0.63
engine = MusicMatchingEngine()


def want(name, artist, album="", seconds=200):
    return NS(id="x", name=name, artists=[artist], album=album, duration_ms=seconds * 1000, popularity=0)


def soulseek(w, filename, seconds=200):
    return engine.calculate_slskd_match_confidence(w, NS(
        username="peer", filename=filename, size=30_000_000, bitrate=None, duration=seconds * 1000,
        quality="flac", artist=None, title=None, album=None))


def store(wanted, found, artist="The Kid LAROI"):
    return engine.score_track_match(wanted, [artist], 200_000, found, [artist], 200_000)[0]


@pytest.mark.parametrize("title,bare", [
    ("STAY (with Justin Bieber)", "STAY"),
    ("Stay [with Justin Bieber]", "Stay"),
    ("Die For You (With The Weeknd)", "Die For You"),
    ("Heartbreak Anthem (with David Guetta & Little Mix)", "Heartbreak Anthem"),
    ("Slide (with H.E.R.)", "Slide"),
    ("Song (with A Boogie wit da Hoodie)", "Song"),
    ("Stay (with Justin Bieber) [Live]", "Stay [Live]"),
    ("Stay (with Justin Bieber) - Remix", "Stay - Remix"),
])
def test_a_guest_in_brackets_comes_off(title, bare):
    assert strip_with_credits(title) == bare
    assert engine.clean_title(title) == engine.clean_title(bare)


@pytest.mark.parametrize("title", [
    "Dancing with Myself",
    "Dancing With a Stranger",
    "I Can't Live (with or without you)",
    "Alone (With You)",
    "Getting By (With a Little Help from My Friends)",
    "Slow Dancing (with the lights on)",
    "Christmas (With Love)",
    "Yours (with all my heart)",
    "One (with strings)",
    "One (with the San Francisco Symphony Orchestra)",
    "Hallelujah (with Choir)",
    "Song (with X, Live in London)",
    "(with Nobody)",
    "Without You",
])
def test_the_songs_own_words_stay(title):
    assert strip_with_credits(title) == title


def test_a_credited_title_matches_the_plain_one():
    w = want("STAY (with Justin Bieber)", "The Kid LAROI")
    assert soulseek(w, "The Kid LAROI\\Stay\\01 - The Kid LAROI - Stay.flac") >= BAR
    assert store("STAY (with Justin Bieber)", "STAY") >= 0.9
    assert store("STAY", "Stay [with Justin Bieber]") >= 0.9
    assert match_track({"name": "STAY (with Justin Bieber)", "artists": ["The Kid LAROI"], "album": "Stay"},
                       {"filename": "The Kid LAROI\\Stay\\01 - Stay.flac"}).matches
    assert set(_staging_title_variants("STAY (with Justin Bieber)", str.lower)) >= {"stay"}


def test_lookalikes_still_do_not_match():
    w = want("STAY (with Justin Bieber)", "The Kid LAROI")
    # another song, another cut, and the guest's own song of the same name
    assert soulseek(w, "The Kid LAROI\\F Love\\02 - Without You.flac") < BAR
    assert soulseek(w, "Justin Bieber\\Justice\\04 - Stay Alive.flac") < BAR
    assert store("STAY (with Justin Bieber)", "STAY (with Justin Bieber) [Live]") < 0.6
    assert store("STAY (with Justin Bieber)", "STAY (Remix)") < 0.7
    # words of the title are not dropped to make a match
    assert store("Alone (With You)", "Alone") < 0.9
    assert store("One (with strings)", "One") < 0.9


def test_the_searches_leave_the_guest_out():
    queries = engine.generate_download_queries(want("STAY (with Justin Bieber)", "The Kid LAROI"))
    assert queries[0].lower() == "the kid laroi stay"
    assert not any("bieber" in q.lower() for q in queries)
    assert any("myself" in q.lower() for q in
               engine.generate_download_queries(want("Dancing with Myself", "Billy Idol")))
    assert any("without you" in q.lower() for q in
               engine.generate_download_queries(want("Lost (with or without you)", "An Artist")))

@pytest.mark.parametrize("title,bare", [
    ("P5hng Me A*wy (Mike Shinoda Reanimation) [feat. Stephen Richards]", "P5hng Me A*wy (Mike Shinoda Reanimation)"),
    ("Song [ft. X] [Live]", "Song [Live]"),
    ("Song [Featuring X & Y] - Remix", "Song - Remix"),
    ("Song[feat X]", "Song"),
])
def test_a_guest_in_square_brackets_is_in_no_query(title, bare):
    """#3033: the cleaned queries said "featured stephen richards" and found nothing"""
    assert engine.clean_title(title) == engine.clean_title(bare)
    assert not any("featured" in query.lower() for query in engine.generate_download_queries(want(title, "Linkin Park"))[:3])


def test_a_word_that_starts_like_a_guest_credit_stays():
    assert engine.clean_title("Song [Featurette]") == "song featurette"
