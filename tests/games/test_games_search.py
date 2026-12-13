"""Tests for P2 Games search strategy, cartridge-vs-disc rules, region ranking, and Soulseek parsing."""

from __future__ import annotations

from core.games.search import (
    GameSearchCandidate,
    build_search_queries,
    evaluate_and_rank_candidates,
    parse_slskd_responses,
)
from core.games.systems import allows_set_extraction, is_disc_system, is_system_excluded


def test_cartridge_builds_single_and_set_queries_while_disc_is_single_only() -> None:
    snes_q = build_search_queries(
        "Super Mario World (USA)",
        "snes",
        system_name="Super Nintendo Entertainment System",
        region_preferences=["USA", "World"],
    )
    assert any(q["is_set_query"] for q in snes_q)
    assert any(not q["is_set_query"] for q in snes_q)

    for disc_code in ("psx", "ps2", "gc", "dc", "saturn"):
        assert is_disc_system(disc_code)
        assert not allows_set_extraction(disc_code)
        disc_q = build_search_queries(
            "Metal Gear Solid (USA)",
            disc_code,
            region_preferences=["USA"],
            prefer_chd=True,
        )
        assert disc_q
        assert all(not q["is_set_query"] for q in disc_q)
        assert any("CHD" in q["query"] for q in disc_q)

    assert is_system_excluded("xbox")
    assert not allows_set_extraction("xbox")


def test_disc_system_rejects_redump_full_sets() -> None:
    candidates = [
        GameSearchCandidate(
            source="torrent",
            release_title="Sony PlayStation Redump Complete Set 2026",
            ref_key="t:redump",
            download_url="magnet:?xt=urn:btih:111",
            seeders=50,
            is_set_pack=True,
        ),
        GameSearchCandidate(
            source="torrent",
            release_title="Metal Gear Solid (USA) PS1 CHD",
            ref_key="t:mgs",
            download_url="magnet:?xt=urn:btih:222",
            seeders=10,
        ),
    ]
    ranked = evaluate_and_rank_candidates(
        candidates,
        game_name="Metal Gear Solid (USA)",
        system_code="psx",
        region_preferences=["USA", "Europe"],
    )
    accepted = [c for c in ranked if c.accepted]
    rejected = [c for c in ranked if not c.accepted]
    assert [c.ref_key for c in accepted] == ["t:mgs"]
    assert len(rejected) == 1
    assert "disc" in (rejected[0].reject_reason or "").lower()


def test_region_preference_order_controls_ranking() -> None:
    candidates = [
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (Japan)",
            ref_key="s:jp",
            username="u1",
            filename="Alpha Quest (Japan).sfc",
            peer_score=10.0,
        ),
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (Europe)",
            ref_key="s:eu",
            username="u2",
            filename="Alpha Quest (Europe).sfc",
            peer_score=10.0,
        ),
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (USA)",
            ref_key="s:us",
            username="u3",
            filename="Alpha Quest (USA).sfc",
            peer_score=10.0,
        ),
    ]
    eu_first = evaluate_and_rank_candidates(
        candidates,
        game_name="Alpha Quest (USA)",
        system_code="snes",
        region_preferences=["Europe", "USA", "Japan"],
    )
    assert [c.ref_key for c in eu_first if c.accepted][:3] == ["s:eu", "s:us", "s:jp"]

    us_first = evaluate_and_rank_candidates(
        candidates,
        game_name="Alpha Quest (USA)",
        system_code="snes",
        region_preferences=["USA", "Europe", "Japan"],
    )
    assert [c.ref_key for c in us_first if c.accepted][:3] == ["s:us", "s:eu", "s:jp"]


def test_iso_to_chd_upgrade_rejects_iso_and_picks_chd() -> None:
    candidates = [
        GameSearchCandidate(
            source="torrent",
            release_title="Silent Hill (USA) PS1 ISO",
            ref_key="t:iso",
            download_url="magnet:?xt=urn:btih:iso",
            seeders=40,
        ),
        GameSearchCandidate(
            source="soulseek",
            release_title="Silent Hill (USA) CHD",
            ref_key="s:chd",
            username="retro",
            filename="Silent Hill (USA).chd",
            peer_score=8.0,
        ),
    ]
    ranked = evaluate_and_rank_candidates(
        candidates,
        game_name="Silent Hill (USA)",
        system_code="psx",
        upgrade_reason="iso_to_chd",
    )
    accepted = [c for c in ranked if c.accepted]
    rejected = [c for c in ranked if not c.accepted]
    assert [c.ref_key for c in accepted] == ["s:chd"]
    assert rejected[0].ref_key == "t:iso"
    assert "CHD" in (rejected[0].reject_reason or "")


def test_rejects_unsafe_executables_and_bad_dump_tags() -> None:
    candidates = [
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (USA)",
            ref_key="s:exe",
            username="shady",
            filename="Alpha Quest (USA).exe",
        ),
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (USA) [b1]",
            ref_key="s:bad",
            username="old",
            filename="Alpha Quest (USA) [b1].sfc",
        ),
        GameSearchCandidate(
            source="soulseek",
            release_title="Alpha Quest (USA) [h1]",
            ref_key="s:hack",
            username="mod",
            filename="Alpha Quest (USA) [h1].sfc",
        ),
    ]
    ranked = evaluate_and_rank_candidates(
        candidates, game_name="Alpha Quest (USA)", system_code="snes",
    )
    assert all(not c.accepted for c in ranked)


def test_parse_slskd_responses_filters_extensions_and_scores_peers() -> None:
    responses = [
        {
            "username": "fast_peer",
            "hasFreeUploadSlot": True,
            "uploadSpeed": 2_000_000,
            "queueLength": 0,
            "files": [
                {"filename": "ROMs\\SNES\\Alpha Quest (USA).sfc", "size": 65536},
                {"filename": "ROMs\\SNES\\readme.txt", "size": 200},
                {"filename": "ROMs\\SNES\\installer.exe", "size": 9999},
            ],
        },
        {
            "username": "queued_peer",
            "hasFreeUploadSlot": False,
            "uploadSpeed": 100_000,
            "queueLength": 80,
            "files": [
                {"filename": "SNES/Alpha Quest (USA).zip", "size": 40000},
            ],
        },
    ]
    parsed = parse_slskd_responses(responses, "snes")
    assert len(parsed) == 2
    by_user = {c.username: c for c in parsed}
    assert set(by_user) == {"fast_peer", "queued_peer"}
    assert by_user["fast_peer"].peer_score > by_user["queued_peer"].peer_score
