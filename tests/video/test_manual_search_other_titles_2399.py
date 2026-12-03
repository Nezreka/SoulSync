"""#2399: other shows in a show's manual search.

Thibs searched Sirens Kiss season 1 and got packs of Dark, Cyberpunk
Edgerunners, Frieren and Fool Night beside it, each saying "You have 9 of 12".
an indexer that can't match a season search by id answers with any show's
season 1, and every one of those was listed as a reject with this show's
coverage on it, so it read like the shows searched before.

a release named for another title is now left out of a title's manual search
and counted instead. typing the name a release goes by brings it back (#2234).
"""

from __future__ import annotations

from tests.video.test_manual_search_show_scope_2233 import (  # noqa: F401 - fixtures
    PACK, SEASON, TITLE, _hit, api, no_formats,
)

DARK = "Dark.S01.COMPLETE.DUAL-AUDIO.1080p.WEB-DL.x264-GRP"
EDGE = "Cyberpunk.Edgerunners.S02.1080p.WEB-DL.DDP5.1.H.264-GRP"


def test_a_season_search_leaves_out_other_shows(api):
    api.state["hits"] = [_hit(PACK, 20), _hit(DARK, 6), _hit(EDGE, 12)]
    out = api.post("/api/video/downloads/search/start", json=SEASON).get_json()
    assert [r["title"] for r in out["results"]] == [PACK]
    assert out["other_titles"] == 2


def test_the_soulseek_poll_leaves_them_out_too(api):
    api.state["hits"] = [_hit(PACK, 20, user="peer"), _hit(DARK, 6, user="peer")]
    out = api.get("/api/video/downloads/search/poll", query_string={
        "id": "x", "scope": "season", "title": TITLE, "season": 2, "tmdb_id": 4242,
        "with_episodes": "1"}).get_json()
    assert [r["title"] for r in out["results"]] == [PACK]
    assert out["other_titles"] == 1


def test_this_shows_own_rejects_still_show(api):
    """only another title is left out: a wrong season of this show stays, with its reason"""
    s1 = "Severed.S01.1080p.WEB-DL.DDP5.1.H.264-GRP"
    api.state["hits"] = [_hit(PACK, 20), _hit(s1, 20)]
    out = api.post("/api/video/downloads/search/start", json=SEASON).get_json()
    rows = {r["title"]: r for r in out["results"]}
    assert set(rows) == {PACK, s1} and rows[s1]["accepted"] is False
    assert out["other_titles"] == 0


def test_typing_a_name_brings_its_releases_back(api):
    api.state["hits"] = [_hit(PACK, 20), _hit(EDGE, 12)]
    out = api.post("/api/video/downloads/search/start",
                   json={**SEASON, "query": "Cyberpunk Edgerunners"}).get_json()
    assert EDGE in [r["title"] for r in out["results"]]
    assert out["other_titles"] == 0


def test_a_search_with_no_title_identity_is_left_as_it_was(api):
    """basic search has no title to hold releases to, so nothing is left out"""
    api.state["hits"] = [_hit(PACK, 20), _hit(DARK, 6)]
    body = {k: v for k, v in SEASON.items() if k != "tmdb_id"}
    out = api.post("/api/video/downloads/search/start", json=body).get_json()
    assert {r["title"] for r in out["results"]} == {PACK, DARK}
    assert out["other_titles"] == 0
