"""#2797: daily (talk) shows are released under the host's short name and the
air date ('Jimmy.Kimmel.2026.12.15...'), never the TMDB title. The search
asks for those names and for the date by id, and the matcher takes a short
name only for the right show on the right day."""

from __future__ import annotations

import pytest

from core.video.prowlarr_search import build_strategies
from core.video.quality_eval import _scope_ok
from core.video.release_parse import daily_short_names, parse_release

CASES = [
    ("Jimmy Kimmel Live!", "Jimmy Kimmel",
     "Jimmy.Kimmel.2026.12.15.Robert.Downey.Jr.720p.WEB.h264-EDITH"),
    ("Late Night with Seth Meyers", "Seth Meyers",
     "Seth.Meyers.2026.12.15.Tracy.Morgan.1080p.WEB.h264-JOAN"),
    ("The Tonight Show Starring Jimmy Fallon", "Jimmy Fallon",
     "Jimmy.Fallon.2026.12.15.Kevin.Hart.1080p.WEB.H264-JEBAITED"),
]


@pytest.mark.parametrize("title,short,_release", CASES)
def test_the_short_scene_name_is_derived(title, short, _release):
    assert daily_short_names(title) == [short]


def test_a_plain_title_has_no_short_name():
    assert daily_short_names("The Daily Show") == []
    assert daily_short_names("Breaking Bad") == []
    assert daily_short_names("Seth Live") == []          # one word left is no host's name


@pytest.mark.parametrize("title,short,_release", CASES)
def test_the_search_asks_for_the_short_name_on_the_air_date(title, short, _release):
    strat = build_strategies("episode", title, season=25, episode=51, tvdb_id=71256,
                             tmdb_id=1489, air_date="2026-12-15", series_type="daily")
    queries = [q for kind, q, _ in strat if kind == "search"]
    assert "%s 2026.12.15" % short in queries
    tv = [extra for kind, _, extra in strat if kind == "tvsearch"][0]
    # newznab's daily form, not TMDB's S25E51
    assert ("season", 2026) in tv and ("ep", "12/15") in tv
    assert ("tvdbid", 71256) in tv and ("tmdbid", 1489) in tv


def test_a_standard_show_keeps_its_numbering_and_gets_no_short_names():
    strat = build_strategies("episode", "Jimmy Kimmel Live!", season=25, episode=51,
                             tvdb_id=71256, air_date="2026-12-15")
    tv = [extra for kind, _, extra in strat if kind == "tvsearch"][0]
    assert ("season", 25) in tv and ("ep", 51) in tv
    assert not any(q.startswith("Jimmy Kimmel 2026") for _k, q, _e in strat)


def _check(release, title, date="2026-12-15"):
    return _scope_ok(parse_release(release), "episode", 25, 51, want_title=[title],
                     want_date=date)[1]


@pytest.mark.parametrize("title,_short,release", CASES)
def test_the_short_name_release_is_this_episode(title, _short, release):
    assert _check(release, title) is None


def test_the_short_name_is_only_taken_on_the_wanted_day():
    why = _check("Seth.Meyers.2026.12.14.Someone.1080p.WEB.h264-JOAN", "Late Night with Seth Meyers")
    assert why is not None


def test_another_show_sharing_a_name_is_still_the_wrong_title():
    # Seth Meyers' short name must not let another Seth show through, same day or not
    why = _check("Seth.Rogen.Show.2026.12.15.1080p.WEB.h264-X", "Late Night with Seth Meyers")
    assert why and "Wrong title" in why
    why = _check("Jimmy.Fallon.2026.12.15.Kevin.Hart.1080p.WEB.H264-JEBAITED", "Jimmy Kimmel Live!")
    assert why and "Wrong title" in why
