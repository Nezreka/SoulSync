"""#2748: a season search lists the season's packs and its single episodes
together. ranked by quality alone, a REPACK or a language tag lifted one
episode over the whole season that was asked for (Thibs, Fallout S02). the
pack's shape now comes right after meeting the profile."""

from __future__ import annotations

import pytest

from core.video import quality_profile
from core.video.release_parse import parse_release
from core.video.release_rank import scope_fit

GB = 1024 ** 3


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    # a throwaway video db: the ranking reads custom formats from it
    import api.video as videoapi
    from database.video_database import VideoDatabase
    monkeypatch.setattr(videoapi, "_video_db", VideoDatabase(database_path=str(tmp_path / "v.db")))


def _hit(name, gb, user="u"):
    return {"title": name, "filename": name + ".mkv", "size_bytes": int(gb * GB), "username": user}


def _rank(hits, scope, season=None):
    from api.video.downloads import _evaluate_hits
    profile = quality_profile.normalize({"prefer_repack": True})
    return _evaluate_hits(hits, profile, scope, season, None, blocked=frozenset(),
                          blocked_users=frozenset(), want_title="Fallout",
                          season_episodes=(scope == "season"))


EP = "Fallout.S02E04.REPACK.MULTi.VFF.1080p.WEBrip.10.bits.EAC3.5.1.x265-TyHD"
PACK = "Fallout.S02.MULTi.VFF.1080p.WEBrip.10.bits.EAC3.5.1.x265-TyHD"
SERIES = "Fallout.S01-S02.MULTi.1080p.WEB.H265-GRP"


def test_a_season_search_puts_the_season_pack_over_its_episodes():
    out = _rank([_hit(EP, 0.9, "a"), _hit(PACK, 7.7, "b")], "season", 2)
    assert [r["title"] for r in out] == [PACK, EP]
    assert out[0]["accepted"] and out[1]["accepted"]
    # the episode still out-qualifies the pack (repack): the shape decided
    assert out[1]["rank"][1] > out[0]["rank"][1]
    assert out[0]["breakdown"][0] == {"group": "scope", "points": 0,
                                      "label": "Season pack: what you searched for"}


def test_a_series_search_puts_complete_packs_first():
    out = _rank([_hit("Fallout.S02E04.1080p.WEB.H265-GRP", 1, "a"),
                 _hit("Fallout.S02.1080p.WEB.H265-GRP", 8, "b"),
                 _hit("Fallout.INTEGRALE.MULTi.720p.WEB.H265-GRP", 12, "c")], "series")
    assert out[0]["title"].startswith("Fallout.INTEGRALE")


def test_scope_fit_reads_the_shape():
    assert scope_fit(parse_release(PACK), "season", 2) == 2
    assert scope_fit(parse_release(SERIES), "season", 2) == 1
    assert scope_fit(parse_release(EP), "season", 2) == 0
    assert scope_fit(parse_release(EP), "episode", 2) is None
    assert scope_fit(parse_release("Fallout.S02.1080p"), "series") == 1


def test_a_one_season_shows_complete_season_is_the_whole_show():
    # Chernobyl has one season: its S01 COMPLETE is the complete series
    from api.video.downloads import _evaluate_hits
    profile = quality_profile.normalize({})
    hit = _hit("Chernobyl.S01.COMPLETE.1080p.WEB.H265-GRP", 9, "a")

    def judge(census):
        return _evaluate_hits([hit], profile, "series", None, None, blocked=frozenset(),
                              blocked_users=frozenset(), want_title="Chernobyl",
                              census=census)[0]
    one = judge({(1, n): False for n in range(1, 6)})
    assert one["accepted"], one["rejected"]
    # a show with more seasons: season 1 alone is not the whole show
    two = judge({(s, 1): False for s in (1, 2)})
    assert two["rejected"] == "Not a complete-series pack"
    # a special season 0 doesn't make it two seasons
    assert judge({(0, 1): False, (1, 1): False})["accepted"]


def test_a_user_retry_keeps_the_pack_first_across_sources(monkeypatch):
    # the retry merges every source's ranked rows; a re-sort by rank alone
    # put the better episode back over the season pack
    import core.automation.handlers.video_process_wishlist as vpw
    from core.video import wishlist_search
    rows = _rank([_hit(EP, 0.9, "a"), _hit(PACK, 7.7, "b")], "season", 2)
    by_src = {"torrent": [r for r in rows if r["title"] == EP],
              "usenet": [r for r in rows if r["title"] == PACK]}
    monkeypatch.setattr(vpw, "_search_one_source",
                        lambda src, it, mt: ([dict(c) for c in by_src.get(src, [])], None))
    merged, _ = wishlist_search._all_source_search({"title": "Fallout"}, "episode")
    assert [r["title"] for r in merged] == [PACK, EP]
