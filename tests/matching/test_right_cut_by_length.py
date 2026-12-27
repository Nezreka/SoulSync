"""AcoustID says what a file sounds like. Whether that is the song that was
asked for is told by the title it heard, and where the title isn't the same
one, by the length.

The names are made up, the shapes are not: a file called "Song (Ultra Slowed)"
that ran as long as the slowed one, an a cappella taken for the song, "Song 2"
for "Song".
"""

from __future__ import annotations

import pytest

from core.library2.version_words import names_another_version
from core.matching.audio_verification import Decision, evaluate
from core.text.title_match import another_version, another_number


def _heard(wanted, heard, file_s=None, wanted_s=None, artist="Nova Vale", **more):
    return evaluate(wanted, artist, [{"title": heard, "artist": artist, "score": 0.97}],
                    fingerprint_score=0.97, file_duration_s=file_s, expected_duration_s=wanted_s, **more)


# ── the titles ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("one, other", [
    ("Glass Harbour (Ultra Slowed)", "Glass Harbour (Slowed)"),
    ("Glass Harbour (Slowed)", "Glass Harbour - Super Slowed"),
    ("Glass Harbour (Sped Up)", "Glass Harbour (Mega Sped Up)"),
])
def test_how_much_it_was_slowed_makes_another_cut(one, other):
    assert another_version(one, other) and another_version(other, one)


@pytest.mark.parametrize("one, other", [
    ("Glass Harbour (Slowed)", "Glass Harbour - Slowed"),
    ("Glass Harbour (Slowed)", "Glass Harbour (Slowed Version)"),
    ("Glass Harbour (feat. Mira) (Slowed)", "Glass Harbour (Slowed)"),
    ("Glass Harbour (Live)", "Glass Harbour (Live at the Pier)"),
    ("Glass Harbour (KITE Version)", "Glass Harbour (KITE Ver.)"),
    ("Glass Harbour (Speed Up)", "Glass Harbour - Sped Up"),
])
def test_the_same_cut_spelled_another_way(one, other):
    assert not another_version(one, other) and not another_version(other, one)


@pytest.mark.parametrize("one, other", [
    ("Paper Lanterns", "Paper Lanterns 2"),
    ("Paper Lanterns 2 (Slowed)", "Paper Lanterns (Slowed)"),
    ("Paper Lanterns", "Paper Lanterns, Pt. 2"),
    ("Paper Lanterns", "Paper Lanterns Pt. II"),
    ("Paper Lanterns, Pt. 1", "Paper Lanterns, Pt. 2"),
])
def test_one_of_a_row_of_songs(one, other):
    assert another_number(one, other) and another_number(other, one)
    assert names_another_version(one, other) and names_another_version(other, one)


@pytest.mark.parametrize("one, other", [
    ("Paper Lanterns, Pt. 2", "Paper Lanterns (Part II)"),
    ("Paper Lanterns", "Paper Lanterns (2011 Remaster)"),
    ("Paper Lanterns", "Paper Lanterns - Remastered 2009"),
    ("Paper Lanterns", 'Paper Lanterns (From "Tidewater 2")'),
    ("Paper Lanterns", "Paper Lanterns (feat. Blok 3)"),
    ("Session, Vol. 53", "Session, Vol. 53/66"),
    ("Paper Lanterns", "Paper Lanterns (Pt. 1)"),
    ("Paper Lanterns", "Paper Lanterns (From The Pier Vol. 2)"),
    ("Track 8", "Paper Lanterns"),                   # a name in place of none
])
def test_a_number_that_says_nothing_about_the_song(one, other):
    assert not another_number(one, other) and not another_number(other, one)


# ── the length settles it ────────────────────────────────────────────────────

@pytest.mark.parametrize("wanted, heard, file_s, wanted_s", [
    ("Glass Harbour (Ultra Slowed)", "Glass Harbour (Slowed)", 186, 222),
    ("Glass Harbour (Kite Remix)", "Glass Harbour (Kite extended remix)", 217, 178),
    ("Glass Harbour", "Glass Harbour (a cappella)", 249.6, 244.7),
    ("Glass Harbour (Mira Version)", "Glass Harbour (Oren version)", 162, 151),
    ("Glass Harbour", "Glass Harbour (Italian version)", 200.4, 195),
    ("Paper Lanterns", "Paper Lanterns 2", 308, 299),
    ("Solane", "Solvinke", 227.9, 224),              # alike, but no more than that
])
def test_another_cut_in_another_length_is_the_wrong_file(wanted, heard, file_s, wanted_s):
    out = _heard(wanted, heard, file_s, wanted_s)
    assert out.decision == Decision.FAIL and out.by_length


@pytest.mark.parametrize("wanted, heard, file_s, wanted_s", [
    ("Glass Harbour", "Glass Harbour (music video)", 233.9, 234),
    ("Midnight Runaway Rock Version (Slowed)", "Midnight Runaway (Slowed version)", 128.5, 128.4),
    ("ISLES of The MIDNIGHT RUNAWAY", "The Midnight Runaway", 206, 206),
    ("Mónako", "MONAKO", 267, 262),                  # an accent is a spelling
    ("Ra-Ra-Ra-Ra", "Ra Ra Ra Ra", 490, 480),        # and so is a dash
    ("Glass Harbour", "Glass Harbour", 260, 249),    # the same title: the import checks its length
    ("Glass Harbour (Remastered 2011)", "Glass Harbour", 271.6, 264),
    ("Glass Harbour (feat. Mira)", "Glass Harbour", 173, 169),
])
def test_the_right_file_stays_right(wanted, heard, file_s, wanted_s):
    assert _heard(wanted, heard, file_s, wanted_s).decision == Decision.PASS


@pytest.mark.parametrize("wanted, heard, file_s, wanted_s", [
    ("Paper Lanterns 2 (Slowed)", "Paper Lanterns (Slowed)", 186, 186.9),   # both run as long
    ("Glass Harbour Gorilla", "GLASS HARBOUR XONADA", 75.7, 73),
    ("Glass Harbour (Ultra Slowed)", "Glass Harbour (Slowed)", 186, None),  # nobody knows the length
    ("Solane", "Solvinke", 227.9, None),
])
def test_what_nothing_settles_is_not_confirmed(wanted, heard, file_s, wanted_s):
    assert _heard(wanted, heard, file_s, wanted_s).decision == Decision.SKIP


def test_a_plain_word_in_brackets_alone_is_no_doubt():
    """nobody knows the length and "(music video)" is no other cut"""
    assert _heard("Glass Harbour", "Glass Harbour (music video)", 234).decision == Decision.PASS


def test_the_recording_with_the_very_title_is_the_match():
    """one fingerprint, two recordings: the order they come in is no reason"""
    recs = [{"title": "Glass Harbour (a cappella)", "artist": "Nova Vale", "score": 0.97},
            {"title": "Glass Harbour", "artist": "Nova Vale", "score": 0.97}]
    for order in (recs, recs[::-1]):
        out = evaluate("Glass Harbour", "Nova Vale", order, fingerprint_score=0.97,
                       file_duration_s=250, expected_duration_s=245)
        assert (out.decision, out.matched_title) == (Decision.PASS, "Glass Harbour")


def test_the_length_at_the_sources_only_speaks_against_a_file():
    """the song's matches were picked by the length of its file, so that they
    agree with it says nothing"""
    against = _heard("Paper Lanterns", "Paper Lanterns 2", 308, source_length_s=299)
    assert against.decision == Decision.FAIL and against.by_length
    instrumental = _heard("Glass Harbour (Instrumental)", "Glass Harbour", 200, source_length_s=200)
    assert instrumental.decision == Decision.FAIL and not instrumental.by_length
