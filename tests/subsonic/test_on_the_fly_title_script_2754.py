"""#2754 point 5: the other direction of #2515. the catalogue's title is
romanized ("METALI!!") and the artist's official upload is titled in its own
script ("メタり！！"): the artist's channel and a length within 2 s pin it down.
and an upload with "English" in its title (english lyrics, english subs) is
the song itself: only an english version is another take."""
from core.subsonic.on_the_fly import _best_candidate

TITLE, ARTIST, MS = "METALI!! (feat. Tom Morello)", "BABYMETAL, Tom Morello", 208000

OFFICIAL = {"title": "BABYMETAL - メタり！！ (feat. Tom Morello) (OFFICIAL)", "channel": "BABYMETAL",
            "duration": 208, "id": "a"}
LIVE = {"title": "BABYMETAL – メタり！！ (feat. Tom Morello) (OFFICIAL Live Music Video)", "channel": "BABYMETAL",
        "duration": 281, "id": "b"}
LYRICS = {"title": "BABYMETAL - METALI!! (feat. Tom Morello) - Romaji, Japanese, English Lyrics.",
          "channel": "Babymetal Tube", "duration": 209, "id": "c"}


def test_the_artists_upload_in_its_own_script_is_picked():
    assert _best_candidate([OFFICIAL, LIVE], TITLE, ARTIST, MS)["id"] == "a"


def test_english_lyrics_is_the_song_itself():
    assert _best_candidate([LYRICS], TITLE, ARTIST, MS)["id"] == "c"
    # the search as it came: one of the two plays, the live take never
    assert _best_candidate([OFFICIAL, LIVE, LYRICS], TITLE, ARTIST, MS)["id"] in ("a", "c")


def test_an_english_version_is_still_another_take():
    entries = [{"title": "Song (English Ver.)", "channel": "Artist", "duration": 200, "id": "e"}]
    assert _best_candidate(entries, "Song", "Artist", 200000) is None


def test_the_other_script_is_never_a_fan_channel_or_another_length():
    fan = dict(OFFICIAL, channel="jrock uploads")
    longer = dict(OFFICIAL, duration=212)
    assert _best_candidate([fan], TITLE, ARTIST, MS) is None
    assert _best_candidate([longer], TITLE, ARTIST, MS) is None


def test_two_different_titles_that_fit_are_too_close_to_call():
    other = dict(OFFICIAL, title="BABYMETAL - ギミチョコ！！ (OFFICIAL)", id="z", duration=207)
    assert _best_candidate([OFFICIAL, other], TITLE, ARTIST, MS) is None


def test_a_live_take_in_its_own_script_is_still_refused():
    live = dict(LIVE, duration=208)
    assert _best_candidate([live], TITLE, ARTIST, MS) is None
