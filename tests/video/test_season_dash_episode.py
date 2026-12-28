"""'[SubsPlease] Show S2 - 05 (1080p)' is episode 5 of season 2, not a pack of
seasons 2 to 5."""

import json

import pytest

from core.video.download_monitor import _episode_row, _read_pack
from core.video.importer import plan_import
from core.video.quality_eval import evaluate_release
from core.video.quality_profile import default_profile
from core.video.release_parse import parse_release
from core.video.season_pack import map_pack

SHOW = "[SubsPlease] Spy x Family S2 - %s (1080p) [ABCD1234].mkv"


def _scope(name):
    p = parse_release(name)
    return p["season"], p["season_end"], p["episode"], p["is_season_pack"], p["is_series_pack"]


@pytest.mark.parametrize("name,season,episode", [
    (SHOW % "05", 2, 5),
    (SHOW % "05v2", 2, 5),
    ("[Erai-raws] Show S2 – 11 [1080p][Multiple Subtitle]", 2, 11),
    ("[Group] Show S1 - 112 [1080p]", 1, 112),
    ("[Group] Show S2 - 05 - 1080p", 2, 5),
    ("[Group] Show S2 - 05.1080p.WEB", 2, 5),
    ("Ergo Proxy S01 - 03 VF-VOSTFR [1080p].mkv", 1, 3),
    ("Show S05 - 03 1080p WEB x264-GRP", 5, 3),
    ("[Group] Show S2 - 05 (BD 1080p).mkv", 2, 5),
])
def test_one_episode(name, season, episode):
    assert _scope(name) == (season, None, episode, False, False)


@pytest.mark.parametrize("name", [
    "Show S01 - 05 1080p BluRay x265-GRP",
    "Show S01-05 1080p", "Show S01-S05 1080p", "Show S01 - S05 1080p",
    "[Group] Show S01 - S05 [1080p]", "[Group] Show S01-05 [1080p]",
    "[Group] Show S01 - 05 COMPLETE [1080p]", "[Group] Show S01 - 05 [Batch]",
    "[Group] Show S01 - 05 [BD 1080p]", "[Group] Show S1 - 5 [1080p]",
    "[Group] Show S01 - 05 + OVA [1080p]", "[Group] Show S01-S05 - 12 [1080p]",
    "[ www.Site.com ] Show S01 - 05 1080p WEB",
])
def test_seasons_1_to_5(name):
    assert _scope(name) == (1, 5, None, False, True)


@pytest.mark.parametrize("name", [
    "[Group] Show S2 - 1080p.mkv", "[Group] Show S2 - 480 DVDRip [x264].mkv"])
def test_a_resolution_is_not_an_episode(name):
    assert _scope(name) == (2, None, None, True, False)


@pytest.mark.parametrize("numbers", ["01-12", "01 ~ 12", "01 to 12", "01+02", "01 & 02"])
def test_several_episodes_are_not_the_first_one(numbers):
    assert parse_release("[Group] Show S2 - %s [1080p]" % numbers)["episode"] is None


def _reason(name, scope, season=None, episode=None, absolute=None, alt=None):
    return evaluate_release(
        parse_release(name), default_profile(), scope=scope, want_season=season,
        want_episode=episode, want_title="Spy x Family", want_absolute=absolute,
        want_alt=alt)["rejected"]


def test_search_takes_it_for_that_episode_only():
    assert _reason(SHOW % "05", "episode", 2, 5) is None
    assert _reason(SHOW % "05", "episode", 1, 5, absolute=5) == "Wrong season"
    assert _reason(SHOW % "05", "series") == "Not a complete-series pack"


def test_search_takes_a_season_with_absolute_numbers():
    assert _reason(SHOW % "30", "episode", 2, 5, absolute=30) is None
    assert _reason(SHOW % "29", "episode", 2, 5, absolute=30) == "Wrong episode"
    # tmdb has one long season where the scene has two
    assert _reason(SHOW % "30", "episode", 1, 30, absolute=30, alt=(2, 5)) is None


def _import(name, season, episode, there=()):
    ctx = {"scope": "episode", "title": "Spy x Family", "season": season, "episode": episode}
    dl = {"kind": "show", "title": "Spy x Family", "release_title": name,
          "target_dir": "/tv", "search_ctx": json.dumps(ctx)}
    return plan_import(dl, "/dl/" + name, list_dir=lambda d: list(there))


@pytest.mark.parametrize("season,episode", [(2, 5), (1, 30), (2, 17)])
def test_import_files_it_as_the_episode_it_was_chosen_for(season, episode):
    out = _import(SHOW % "05", season, episode)
    assert out["action"] == "import" and "S%02dE%02d" % (season, episode) in out["dest"]["path"]


def test_import_never_replaces_a_file_by_a_dash_number():
    # 'S2 - 30' in the folder can be S02E05 by its absolute number
    assert _import("Spy x Family S02E30 1080p WEB.mkv", 2, 30, [SHOW % "30"])["action"] == "import"


def test_a_pack_numbered_another_way_still_imports():
    name = SHOW % "05"
    pack = map_pack([{"path": name, "size_bytes": 10 ** 9}], want_season=1, numbering={(2, 5): (1, 30)})
    assert list(pack["claimed"]) == [(1, 30)]
    row = _episode_row({"title": "Spy x Family", "target_dir": "/tv"}, 1, 30, name, 10 ** 9)
    assert plan_import(row, name, list_dir=lambda d: [])["action"] == "import"


def test_the_rest_of_a_pack_still_goes_by_absolute_numbers():
    files = [{"path": n, "size_bytes": 10 ** 9} for n in (
        "[Group] Show S1 - 03 [1080p].mkv", "[Group] Show - 26 [1080p].mkv")]
    out = _read_pack(None, {}, files, {"absolute_map": {3: (1, 3), 26: (2, 1)}})
    assert sorted(out["claimed"]) == [(1, 3), (2, 1)]
