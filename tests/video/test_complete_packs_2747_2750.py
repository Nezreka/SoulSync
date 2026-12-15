"""#2747 / #2750: french complete-series packs (INTEGRALE, any case) are
series packs, their title ends at the word, and the other languages' words
and season ranges read the same way. names from Thibs' screenshots."""

from __future__ import annotations

import pytest

from core.video.quality_eval import evaluate_release
from core.video.release_parse import extract_title, parse_release, titles_match

KAAMELOTT = [
    "Kaamelott.2005.INTEGRALE.DC.Bonus.VOF.1080p.BluRay.x265.DDP.5.1-NOTAG",
    "Kaamelott FRENCH 1080p INTEGRALE BluRay DTS MA x265-GH",
    "Kaamelott Integrale (Livres I a VI + Bonus) FRENCH [1080p] BDRIP HEVC-H265 10bits",
    "Kaamelott.Integrale.1080p.BluRay.Remux.DTS-HD.MA.5.1.AVC-PATOMiEL",
]


@pytest.mark.parametrize("name", KAAMELOTT + [
    "Hilda.2018.iNTEGRALE.MULTi.1080p.WEB.EAC3.5.1.x264-FW",
    "Code.Geass.Lelouch.Of.The.Rebellion.2006.INTEGRALE.VFF.1080p.WEBRip.AAC.2.0.x265-Amen",
    "Show L'Intégrale 720p WEB x264-GRP",
    "Breaking Bad Serie Completa 1080p WEB x264-GRP",
    "Dark Die komplette Serie German 1080p WEB x264-GRP",
    "Show Série Complète FRENCH 1080p WEB x264-GRP",
])
def test_complete_series_words_make_a_series_pack(name):
    p = parse_release(name)
    assert p["is_series_pack"] is True and p["is_season_pack"] is False
    assert p["episode"] is None


@pytest.mark.parametrize("name", KAAMELOTT)
def test_every_kaamelott_pack_is_kaamelott(name):
    # the 'Livres I a VI' one was left out as another title (#2747)
    assert titles_match(name, ["Kaamelott"], 2005)
    assert extract_title(name).split()[0] == "Kaamelott"


def test_a_series_search_accepts_the_integrale_pack():
    from core.video import quality_profile
    profile = quality_profile.normalize({})
    v = evaluate_release(parse_release("Hilda.2018.iNTEGRALE.MULTi.1080p.WEB.EAC3.5.1.x264-FW"),
                         profile, scope="series", want_title="Hilda", want_year=2018)
    assert v["accepted"], v["rejected"]


@pytest.mark.parametrize("name, first, last", [
    ("The Wire S01-S05 1080p BluRay x265-GRP", 1, 5),
    ("Show.S01.to.S03.1080p.WEB.x264-GRP", 1, 3),
    ("The Wire Saisons 1 à 5 FRENCH 1080p BluRay x264-GRP", 1, 5),
    ("Show Season 1 to 3 720p HDTV x264-GRP", 1, 3),
    ("Show Saison 1 - Saison 4 MULTi 1080p WEB x264-GRP", 1, 4),
])
def test_season_ranges_are_series_packs(name, first, last):
    p = parse_release(name)
    assert p["is_series_pack"] is True
    assert (p["season"], p["season_end"]) == (first, last)


@pytest.mark.parametrize("name", [
    "Fallout.S02.COMPLETE.MULTi.1080p.WEB.x264-GRP",
    "Show Saison 2 INTEGRALE FRENCH 1080p WEB x264-GRP",
])
def test_one_season_complete_is_that_season(name):
    p = parse_release(name)
    assert p["is_season_pack"] is True and p["is_series_pack"] is False
    assert p["season"] == 2


def test_an_episode_stays_an_episode():
    p = parse_release("Show.S01E05.INTEGRALE.1080p.WEB.x264-GRP")
    assert p["episode"] == 5 and not p["is_series_pack"]
    # a dash after one season word is an episode number, not a run of seasons
    assert not parse_release("Show Season 2 - 05 1080p WEB x264-GRP")["is_series_pack"]
