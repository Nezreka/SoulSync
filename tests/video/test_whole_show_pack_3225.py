"""#3225 (Thibs): Grab whole show went episode by episode for anime, though the
manual search found the whole show as one pack. and a batch that names its
episodes instead of a season ("001-148") was never the whole show."""

from __future__ import annotations

import pytest

from api.video.downloads import _evaluate_hits, _judge_kwargs, _manual_results
from core.video import quality_profile
from core.video.release_parse import episode_run_end, extract_title, parse_release
from core.video.season_plan import season_plan


@pytest.mark.parametrize("name, last, title", [
    ("[Judas] Hunter x Hunter (2011) (001-148) [BD 1080p][HEVC x265 10bit]", 148, "Hunter x Hunter"),
    ("[Judas] Hunter x Hunter (001-148) [BD 1080p]", 148, "Hunter x Hunter"),
    ("Hunter.x.Hunter.001-148.1080p.BluRay", 148, "Hunter x Hunter"),
    ("[Group] Frieren - 01 ~ 28 (BD 1080p)", 28, "Frieren"),
    ("[Group] Frieren E01-E28 1080p", 28, "Frieren"),
    ("Frieren Episodes 1-28 1080p", 28, "Frieren"),
    ("[Group] Frieren - 13-28 [1080p]", None, None),             # its second half
    ("Frieren S01 - 28 1080p", None, "Frieren"),                 # episode 28
    ("Frieren 1x01-12", None, "Frieren"),
    ("Apollo 1 - 1967", None, None),
    ("Frieren 1-1080p", None, None),
    ("Frieren.DDP5.1-28.mkv", None, None),
])
def test_a_batch_names_its_episodes(name, last, title):
    assert episode_run_end(parse_release(name)) == last
    if title:
        assert extract_title(name).strip(" -(") == title


def _hit(title):
    return {"title": title, "filename": title, "username": "nyaa", "size_bytes": 60 * 1024 ** 3,
            "protocol": "torrent", "seeders": 30}


def _search(names, episodes, scope="series"):
    body = {"title": "Frieren", "titles": ["Frieren"], "year": 2023, "tmdb_id": 9, "episodes": episodes}
    return {r["title"]: r for r in _manual_results(
        [_hit(n) for n in names], quality_profile.normalize({}), scope, None, None, body)["results"]}


def test_a_batch_up_to_the_last_episode_is_the_whole_show():
    full, half = "[Group] Frieren - 01-28 [BD 1080p x265]", "[Group] Frieren - 01-16 [BD 1080p x265]"
    got = _search([full, half], 28)
    assert got[full]["accepted"] and got[full]["is_series_pack"] and got[full]["scope_fit"] == 2
    assert not got[half]["accepted"] and "complete-series" in got[half]["rejected"]


@pytest.mark.parametrize("episodes", [None, 0, "x"])
def test_without_a_count_nobody_can_tell(episodes):
    name = "[Group] Frieren - 01-28 [BD 1080p x265]"
    assert not _search([name], episodes)[name]["accepted"]


def test_only_a_search_for_the_whole_show_counts_episodes():
    assert "show_episodes" not in _judge_kwargs({"episodes": 28}, "season")
    name = "[Group] Frieren - 01-28 [BD 1080p x265]"
    row = _evaluate_hits([_hit(name)], quality_profile.normalize({}), "season", 1, None, blocked=frozenset(),
                         blocked_users=frozenset(), want_title=["Frieren"], show_episodes=28)[0]
    assert not row["is_series_pack"] and not row["accepted"]


def test_anime_follows_the_preference_when_somebody_asks():
    assert season_plan("prefer_packs", 148, 3, series_type="anime") == ["pack", "episodes"]
    assert season_plan("packs_only", 148, 3, series_type="anime") == ["pack"]
    assert season_plan("prefer_episodes", 148, 3, series_type="anime") == ["episodes", "pack"]


def test_the_background_search_still_keeps_anime_apart():
    from core.automation.handlers.video_process_wishlist import season_pack_requests
    rows = [{"show_tmdb_id": 9, "show_title": "Frieren", "season_number": 1, "episode_number": n,
             "air_date": "2023-10-01", "season_last_air": "2023-12-01"} for n in range(1, 9)]
    assert season_pack_requests(rows, [])
    assert not season_pack_requests([{**r, "series_type": "anime"} for r in rows], [])
