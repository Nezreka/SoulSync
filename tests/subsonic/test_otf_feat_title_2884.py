"""#2884: a song you don't own with "(feat. X)" in its title never played
when the right upload left the credit out (the artist's own channel did)."""

from core.subsonic.on_the_fly import _best_candidate

TITLE, ARTIST, MS = "Sunset Kiss (feat. Polyphia)", "BABYMETAL, Polyphia", 213000
LIVE = {"title": "BABYMETAL - Sunset Kiss (feat. Polyphia) (LIVE FROM THE O2)",
        "channel": "BABYMETAL", "duration": 215}
STUDIO = {"title": "Sunset Kiss", "channel": "BABYMETAL", "duration": 214}
RESULTS = [
    LIVE,
    {"title": "Sunset Kiss (LIVE FROM SAITAMA SUPER ARENA)", "channel": "", "duration": 274},
    {"title": "Grammy Nominated with Babymetal", "channel": "Polyphia and 2 more", "duration": 71},
    {"title": "Brand New Day (OFFICIAL Live MV)", "channel": "", "duration": 309},
    STUDIO,
]


def test_the_upload_without_the_credit_is_the_song():
    assert _best_candidate(RESULTS, TITLE, ARTIST, MS) is STUDIO


def test_a_live_take_stays_out_either_way():
    assert _best_candidate([LIVE], TITLE, ARTIST, MS) is None
    live_bare = {"title": "Sunset Kiss (Live)", "channel": "BABYMETAL", "duration": 214}
    assert _best_candidate([live_bare], TITLE, ARTIST, MS) is None


def test_the_whole_title_wins_over_the_bare_one():
    whole = {"title": "BABYMETAL - Sunset Kiss (feat. Polyphia)", "channel": "x", "duration": 214}
    assert _best_candidate([STUDIO, whole], TITLE, ARTIST, MS) is whole


def test_a_title_without_a_credit_is_unchanged():
    other = {"title": "Sunset Kisses", "channel": "BABYMETAL", "duration": 214}
    assert _best_candidate([other], "Sunset Kiss", "BABYMETAL", MS) is other   # substring, as before
    assert _best_candidate([STUDIO], "Sunrise Kiss", "BABYMETAL", MS) is None
