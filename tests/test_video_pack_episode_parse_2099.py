"""Regression tests for Blade Runner 2099 Season 1 & general season-pack episode parsing:

1. Spelled-out 'Season 1 Episode 1', 'Ep 02', '1x02' in release_parse.
2. Bare 'E01'..'E08' inside a season pack (inheriting parent folder season or want_season,
   never guessing season 1 without season context).
3. Year-in-title shows ('Blade Runner 2099' airing 2026, '1923' airing 2022, '1883' airing 2021)
   are not rejected by tv_year_mismatch during search (quality_eval) or import (importer),
   while genuine wrong-year collisions ('Dark Matter 2015' vs 'Dark Matter 2024') are still rejected.
"""

from __future__ import annotations

import json

from core.video.import_folder import guess
from core.video.importer import plan_import
from core.video.quality_eval import evaluate_release, tv_year_mismatch
from core.video.quality_profile import default_profile
from core.video.release_parse import parse_release, search_title
from core.video.season_pack import classify_file, episode_keys_for, map_pack

_BIG = 900 * 1024 * 1024


def _f(path, size=_BIG):
    return {"path": path, "size_bytes": size}


def test_parse_release_reads_season_episode_words_and_nxnn():
    p = parse_release("Blade Runner 2099 (2026) Season 1 Episode 1- Hades - PrimeWire.mp4")
    assert p["season"] == 1
    assert p["episode"] == 1
    assert p["is_season_pack"] is False
    assert p["year"] == 2026

    p_span = parse_release("Blade Runner 2099 Season 1 Episodes 1-2 1080p WEB-DL.mkv")
    assert p_span["season"] == 1
    assert p_span["episode"] == 1
    assert p_span["episode_end"] == 2

    p_nx = parse_release("Blade.Runner.2099.1x04.1080p.WEB-DL.mkv")
    assert p_nx["season"] == 1
    assert p_nx["episode"] == 4

    p_nx_span = parse_release("Show.02x03-04.720p.mkv")
    assert p_nx_span["season"] == 2
    assert p_nx_span["episode"] == 3
    assert p_nx_span["episode_end"] == 4

    # Aspect ratios and resolutions must never match NxNN.
    p_ar = parse_release("Classic.Movie.1995.1920x1080.4x3.16x9.BluRay.mkv")
    assert p_ar["season"] is None and p_ar["episode"] is None

    # Clean title extraction stops before Episode / 1x04 (and keeps title year when release year present).
    assert search_title("Blade Runner 2099 (2026) Season 1 Episode 1") == "Blade Runner 2099"
    assert search_title("The Wire Season 1 Episode 1") == "The Wire"
    assert search_title("The.Wire.1x04.1080p") == "The Wire"


def test_season_pack_maps_blade_runner_2099_bare_exx_and_spelled_out_packs():
    # Exact pattern from packs 14318 & 14333: bare E01..E08 inside Season 1 pack.
    bare_files = [_f(f"/dl/Blade.Runner.2099.S01/Blade Runner 2099  E0{n}.mkv") for n in range(1, 9)]
    out_bare = map_pack(bare_files, want_season=1, root="/dl/Blade.Runner.2099.S01")
    assert sorted(out_bare["claimed"]) == [(1, n) for n in range(1, 9)]
    assert out_bare["skipped"] == []

    # Exact pattern from pack 14330: Season 1 Episode 1..8.
    spelled_files = [
        _f(f"/dl/BR2099/Blade Runner 2099 (2026) Season 1 Episode {n}- Title {n} - PrimeWire.mp4")
        for n in range(1, 9)
    ]
    out_spelled = map_pack(spelled_files, want_season=1, root="/dl/BR2099")
    assert sorted(out_spelled["claimed"]) == [(1, n) for n in range(1, 9)]
    assert out_spelled["skipped"] == []


def test_bare_exx_never_guesses_season_without_context_and_respects_subfolders():
    # Without want_season or a season parent folder, bare E01 must NOT guess season 1.
    assert episode_keys_for("Blade Runner 2099  E01.mkv") == []

    # With a Season 2 parent folder (e.g. inside a whole-series pack), inherit season 2.
    assert episode_keys_for("/dl/Show/Season 2/Show E03.mkv") == [(2, 3)]
    assert episode_keys_for("/dl/Show/S03/Show E01E02.mkv") == [(3, 1), (3, 2)]

    # Sample detection still catches samples after bare E01, while title words before E01 pass.
    assert classify_file("/d/Bonus Family E01.mkv", _BIG) is None
    assert classify_file("/d/Blade Runner 2099 E01.sample.mkv", _BIG) is not None


def test_import_folder_guess_maps_bare_exx_inside_season_folder():
    entry = {
        "name": "Blade Runner 2099 S01 1080p",
        "path": "/import/Blade Runner 2099 S01 1080p",
        "is_dir": True,
        "files": [
            _f("/import/Blade Runner 2099 S01 1080p/Blade Runner 2099  E01.mkv"),
            _f("/import/Blade Runner 2099 S01 1080p/Blade Runner 2099  E02.mkv"),
        ],
    }
    g = guess(entry)
    assert g["kind"] == "show"
    assert g["season"] == 1
    assert g["episodes"] == [[1, 1], [1, 2]]


def test_year_in_title_shows_pass_search_and_import_while_wrong_year_still_rejects():
    # Show title contains '2099' while first-air year is 2026.
    assert tv_year_mismatch(2099, 2026, want_title="Blade Runner 2099") is False
    assert tv_year_mismatch(1923, 2022, want_title="1923") is False
    assert tv_year_mismatch(1883, 2021, want_title="1883") is False

    # Genuine wrong-year collisions are STILL rejected.
    assert tv_year_mismatch(2015, 2024, want_title="Dark Matter") is True
    assert tv_year_mismatch(2015, 2026, want_title="Blade Runner 2099") is True

    # Search quality_eval accepts a clean Blade.Runner.2099.S01.1080p.WEB-DL pack.
    profile = default_profile()
    parsed_pack = parse_release("Blade.Runner.2099.S01.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb")
    ev = evaluate_release(
        parsed_pack,
        profile,
        scope="season",
        want_season=1,
        want_year=2026,
        want_title="Blade Runner 2099",
    )
    assert ev["accepted"] is True, ev

    # End-to-end plan_import accepts all three Blade Runner 2099 filenames for S01E01.
    probe = {"ok": True, "height": 1080, "width": 1920, "duration_sec": 3200, "codec": "h264"}
    for fname in (
        "Blade Runner 2099  E01.mkv",
        "Blade Runner 2099 (2026) Season 1 Episode 1- Hades - PrimeWire.mp4",
        "Blade.Runner.2099.S01E01.1080p.WEB-DL.mkv",
    ):
        dl = {
            "kind": "show",
            "title": "Blade Runner 2099",
            "year": 2026,
            "release_title": fname,
            "size_bytes": _BIG,
            "target_dir": "/lib/tv",
            "search_ctx": json.dumps({
                "scope": "episode",
                "title": "Blade Runner 2099",
                "year": 2026,
                "season": 1,
                "episode": 1,
                "episode_title": "Hades",
            }),
        }
        plan = plan_import(
            dl,
            f"/dl/{fname}",
            probe=probe,
            list_dir=lambda _p: [],
            want_titles=["Blade Runner 2099"],
        )
        assert plan["action"] == "import", (fname, plan)
