"""Shared audio-verification decision core: normalize() + evaluate().

One place for normalization + the PASS/SKIP/FAIL decision used by BOTH import-time
verification and the library AcoustID scan, so the two paths can't drift apart.
"""

import pytest

from core.matching.audio_verification import normalize, similarity, evaluate, Decision


def _rec(title, artist, duration=None):
    return {"title": title, "artist": artist, "duration": duration}


def test_cross_script_vocal_credit_clean_match_passes():
    # Sawano / 澤野弘之 <Vocal: ...> — <> stripped, alias bridges the artist,
    # title matches too -> clean PASS (must never FAIL/quarantine).
    out = evaluate(
        "Call Your Name", "Sawano Hiroyuki",
        [_rec("call your name", "澤野弘之 <Vocal: mpi & CASG>")],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["澤野弘之"],
    )
    assert out.decision == Decision.PASS


def test_cross_script_ipa_title_skips_not_fails():
    # AcoustID returns an IPA-transcribed title that can't string-match, but the
    # artist bridges cross-script -> SKIP (import anyway), never FAIL.
    out = evaluate(
        "Attack on Titan", "Sawano Hiroyuki",
        [_rec("ətˈæk 0N tάɪtn", "澤野弘之")],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["澤野弘之"],
    )
    assert out.decision == Decision.SKIP


def test_clean_cross_script_match_passes():
    out = evaluate(
        "Xl-Tt", "Sawano Hiroyuki",
        [_rec("xl-tt", "澤野弘之")],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["澤野弘之"],
    )
    assert out.decision == Decision.PASS


def test_genuine_wrong_song_fails():
    out = evaluate(
        "Yellow", "Coldplay",
        [_rec("Rich Interlude", "Kendrick Lamar")],
        fingerprint_score=0.85,
    )
    assert out.decision == Decision.FAIL


def test_no_recordings_skips():
    out = evaluate("Whatever", "Someone", [], fingerprint_score=0.9)
    assert out.decision == Decision.SKIP


def test_normalize_strips_paren_bracket_angle_and_keeps_cjk():
    assert normalize("澤野弘之 <Vocal: MIKA KOBAYASHI>") == "澤野弘之"
    assert normalize("Clarity (Live at X) [Remastered]") == "clarity"
    assert normalize("Attack on Titan <TV Size>") == "attack on titan"


@pytest.mark.parametrize("title,canonical", [
    ("(Nice Dream)", "nice dream"),
    ("[Rhubarb]", "rhubarb"),
    ("[untitled]", "untitled"),
    ("(Fork and Knife)", "fork and knife"),
    ("(levitation)", "levitation"),
    ("-", "-"),
])
def test_whole_title_is_not_erased_by_annotation_stripping(title, canonical):
    assert normalize(title) == canonical
    assert similarity(title, title) == 1.0


def test_whole_title_matches_unwrapped_candidate():
    assert similarity("(Nice Dream)", "Nice Dream") == 1.0
    assert similarity("[Rhubarb]", "Rhubarb") == 1.0
    assert normalize("[Rhubarb] - Remastered 2011") == "rhubarb"
    assert similarity("[Rhubarb] - Remastered 2011", "Rhubarb") == 1.0
    assert similarity("-", "&") == 0.0


def test_whole_title_finding_passes_when_artist_and_title_match():
    out = evaluate("(Nice Dream)", "Radiohead",
                   [_rec("(Nice Dream)", "Radiohead")], fingerprint_score=0.979)
    assert out.decision == Decision.PASS


def test_whole_title_fix_does_not_accept_a_different_artist_or_song():
    wrong_artist = evaluate("(Exchange)", "Massive Attack",
                            [_rec("Exchange", "Zao")], fingerprint_score=1.0)
    wrong_song = evaluate("&", "Pinegrove",
                          [_rec("Need 2", "Pinegrove")], fingerprint_score=0.998)
    assert wrong_artist.decision == Decision.FAIL
    assert wrong_song.decision == Decision.FAIL


def test_whole_title_fix_keeps_version_gate():
    out = evaluate("[Rhubarb] - Instrumental", "Aphex Twin",
                   [_rec("[Rhubarb]", "Aphex Twin")], fingerprint_score=0.99)
    assert out.decision == Decision.FAIL


def test_normalize_strips_version_and_featuring():
    assert normalize("In My Feelings - Instrumental") == "in my feelings"
    assert normalize("Song feat. Someone") == "song"


def test_normalize_keeps_plain_text():
    assert normalize("Sawano Hiroyuki") == "sawano hiroyuki"


def test_empty_expected_artist_does_not_fail():
    # Old scanner treated a missing expected artist as artist-match=1.0
    # (compare title only). The unified core must not FAIL a track just
    # because the DB has no artist value.
    out = evaluate("Some Track", "", [_rec("Some Track", "Whoever")],
                   fingerprint_score=0.95)
    assert out.decision == Decision.PASS


@pytest.mark.parametrize("title,expected_artist,acoustid_artist", [
    ("On & On", "Cartoon", "Jéja, Cartoon & Daniel Levi"),
    ("You", "Regard", "Regard, Troye Sivan & Tate McRae"),
    ("i'm so tired...", "Lauv", "Lauv & Troye Sivan"),
    ("Heartbreak Anthem", "Galantis", "Galantis, David Guetta & Little Mix"),
    # Hostile: band containing '&' inside a larger collab credit stays intact
    ("Thing Called Love", "Above & Beyond", "Above & Beyond, Mat Zo, Richard Bedford & Justine Suissa"),
])
def test_multi_artist_credit_passes_without_aliases(title, expected_artist, acoustid_artist):
    # Multi-artist credit splitting must run even when no aliases exist and
    # must not pay for a MusicBrainz alias lookup when the credit already matches.
    alias_calls = []
    out = evaluate(
        title, expected_artist,
        [_rec(title, acoustid_artist)],
        fingerprint_score=0.95,
        aliases_provider=lambda: alias_calls.append(1) or [],
    )
    assert out.decision == Decision.PASS
    assert out.artist_sim == 1.0
    assert alias_calls == []


def test_multi_artist_credit_does_not_pass_wrong_artist_or_wrong_version():
    # Hostile: multi-artist credit that does NOT contain expected artist still fails.
    wrong_artist = evaluate(
        "Suited", "Shekhinah",
        [_rec("Suited", "Pepe Ahlqvist & The Rolling Tumbleweed")],
        fingerprint_score=0.95,
    )
    assert wrong_artist.decision == Decision.FAIL

    # Version gate still rejects instrumental/live mismatches on collabs.
    wrong_version = evaluate(
        "On & On", "Cartoon",
        [_rec("On & On (Instrumental)", "Jéja, Cartoon & Daniel Levi")],
        fingerprint_score=0.95,
    )
    assert wrong_version.decision == Decision.FAIL


def test_multi_artist_credit_combines_with_cross_script_aliases():
    out = evaluate(
        "YAMANAIAME", "Hiroyuki Sawano",
        [_rec("YAMANAIAME", "澤野弘之, Aimer")],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["澤野弘之"],
    )
    assert out.decision == Decision.PASS
    assert out.artist_sim == 1.0


# follow-up to #2788: a name in a multi-artist credit that comes close but not
# close enough no longer raises the artist score. on the aliases path it used
# to, and that kept these correct files at SKIP. none may become a FAIL (a
# quarantine that is never retried); nothing here may become a PASS either.
@pytest.mark.parametrize("expected_artist, credit", [
    ("Adele", "Glee Cast, Lea Michele, Naya Rivera & Adele Adkins"),
    ("Beyonce", "Jay-Z, Kendrick Lamar, Pharrell Williams & Beyonce Knowles Carter"),
    ("Taylor", "Ed Sheeran, Future, Kendrick Lamar & Taylor Swift Band"),
])
def test_near_miss_credit_on_the_aliases_path_stays_skip(expected_artist, credit):
    out = evaluate(
        "Someone Like You", expected_artist,
        [_rec("Someone Like You", credit)],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["\u30a2\u30c7\u30eb"],
    )
    assert out.decision == Decision.SKIP


def test_a_credit_with_no_near_name_still_fails_on_the_aliases_path():
    out = evaluate(
        "Someone Like You", "Coldplay",
        [_rec("Someone Like You", "Khalil Turk, Ahmad Zahir & Googoosh")],
        fingerprint_score=0.95,
        aliases_provider=lambda: ["\u30b3\u30fc\u30eb\u30c9\u30d7\u30ec\u30a4"],
    )
    assert out.decision == Decision.FAIL
