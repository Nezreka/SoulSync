"""#1306 (zikasak): non-latin titles matched anything.

five matchers normalized with ``[^a-z0-9 ]``. a japanese or hebrew title
folded to "" and two empty strings compare as 1.0, so track number repair
matched 君のいない夜を越えて to על הסף at 100% and renumbered the file. (It
renamed "01-01 - x" to "10-01 - x" too; file names are Library
Reorganize's now.)
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.repair_jobs import track_number_repair as tnr
from core.text.fold import fold_title, title_similarity

JA = "君のいない夜を越えて (オルゴールVer)"
HE = "על הסף"


def test_fold_keeps_every_script_and_latin_behaves_as_before():
    assert fold_title(JA) == "君のいない夜を越えて"
    assert fold_title(HE) == "על הסף"
    assert fold_title("Beyoncé - Halo (Remastered)") == "beyonce halo"
    assert title_similarity(JA, HE) == 0.0
    assert title_similarity("", "") == 0.0          # nothing is not a match
    assert title_similarity("君のいない夜を越えて", JA) == 1.0


def test_track_repair_matches_the_right_non_latin_track():
    rows = [{"id": 1, "title": JA}]
    entries = [{"title": HE, "track_number": 10, "disc_number": 1},
               {"title": "君のいない夜を越えて", "track_number": 1, "disc_number": 1}]
    assert tnr._match_titles(rows, entries, 0.8) == {1: (1, 1)}
    assert tnr._match_titles(rows, entries[:1], 0.8) == {}


def test_provider_name_match_needs_real_overlap():
    from core.metadata.source import _names_match
    assert _names_match("君の名は", "君の名は")
    assert not _names_match("君の名は", "夜に駆ける")
    assert not _names_match("君の名は", HE)


def test_bandcamp_picks_nothing_for_unrelated_non_latin_candidates():
    from core.bandcamp_client import _best_match
    cand = SimpleNamespace(name="夜に駆ける", artists=["YOASOBI"])
    assert _best_match([cand], "MY FIRST STORY", "君のいない夜を越えて") is None
    right = SimpleNamespace(name="君のいない夜を越えて", artists=["MY FIRST STORY"])
    assert _best_match([cand, right], "MY FIRST STORY", "君のいない夜を越えて") is right


def test_video_title_gate_no_longer_waves_through_everything_for_non_latin_titles():
    from core.video.release_parse import normalize_title, titles_match
    assert normalize_title("君の名は。") == "君の名は"
    assert normalize_title("The Dark Knight") == "dark knight"        # latin unchanged
    assert not titles_match("Some.Other.Movie.2016.1080p.BluRay-GRP", "君の名は。")
    assert titles_match("Some.Other.Movie.2016.1080p.BluRay-GRP", ["君の名は。", "Some Other Movie"])
