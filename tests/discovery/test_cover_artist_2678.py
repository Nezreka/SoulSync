"""#2678: a cover by a different artist with a similar-looking name took the song"""
from types import SimpleNamespace

from core.discovery.scoring import _discovery_score_candidates


def _t(name, artists, ms):
    return SimpleNamespace(name=name, artists=artists, duration_ms=ms)


def test_a_cover_by_an_artist_who_only_looks_alike_is_not_the_song():
    cover = _t("December Will Be Magic Again (feat. Emily Weaver)", ["Kathleen Bielawski"], 322920)
    match, confidence, _ = _discovery_score_candidates(
        "December Will Be Magic Again", "Kate Bush", 292000, [cover])
    assert match is None and confidence == 0.0


def test_the_original_still_wins_beside_the_cover():
    cover = _t("December Will Be Magic Again (feat. Emily Weaver)", ["Kathleen Bielawski"], 322920)
    original = _t("December Will Be Magic Again", ["Kate Bush"], 292000)
    match, _, _ = _discovery_score_candidates(
        "December Will Be Magic Again", "Kate Bush", 292000, [cover, original])
    assert match is original


def test_a_spelling_variant_of_the_same_artist_still_matches():
    for source, found in [("The Beatles", "Beatles"), ("AC/DC", "ACDC"), ("Beyonce", "Beyoncé"),
                          ("Kendrick Lamar", "Kendrick Lamar, SZA")]:
        match, _, _ = _discovery_score_candidates(
            "Song", source, 200000, [_t("Song", [found], 200000)])
        assert match is not None, (source, found)
