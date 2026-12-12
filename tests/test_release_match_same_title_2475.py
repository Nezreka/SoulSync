"""#2475 part 2: a MusicBrainz release group with a digital album (27 songs)
and its vinyl (12 + 12). both are named the same and score the same, and the
vinyl came first, so a digital download got the vinyl's date, discs and
label. the synced release's song count, then a digital release, now decides."""
from core.musicbrainz_service import MusicBrainzService

TITLE = "Guild Wars 2: Heart of Thorns (Original Soundtrack)"


def _release(mbid, count, *formats):
    return {"id": mbid, "title": TITLE, "score": 100, "track-count": count,
            "media": [{"format": f} for f in formats],
            "artist-credit": [{"artist": {"name": "Maclaine Diemer"}}]}


VINYL = _release("4b0f422f", 24, '12" Vinyl', '12" Vinyl')
DIGITAL = _release("0858bfd4", 27, "Digital Media")


def _pick(results, track_count=None):
    service = object.__new__(MusicBrainzService)
    match, _ = service._score_release_candidates(TITLE, "Maclaine Diemer", results, track_count=track_count)
    return match["id"]


def test_the_synced_song_count_picks_the_release():
    assert _pick([VINYL, DIGITAL], track_count=27) == "0858bfd4"
    assert _pick([DIGITAL, VINYL], track_count=24) == "4b0f422f"


def test_without_a_count_a_digital_release_wins_a_tie():
    assert _pick([VINYL, DIGITAL]) == "0858bfd4"


def test_it_only_breaks_ties():
    better = {**VINYL, "score": 100}
    worse = {**DIGITAL, "score": 60}
    assert _pick([better, worse], track_count=27) == "4b0f422f"


def test_a_total_reads_as_a_whole_count():
    from core.metadata.source import _whole_count
    assert _whole_count(27) == 27
    assert _whole_count("3/12") == 12
    assert _whole_count(None) is None and _whole_count("0") is None and _whole_count("x") is None
