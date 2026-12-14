"""The matcher on Boulder's own downloads (Dec 13): Twisted Metal 2 took
Twisted Metal 1, a PlayStation Tomb Raider took a Game Boy Color ROM, and
"Super Mario 64" wished the Europe entry then refused the USA file."""

from __future__ import annotations

from core.games.search import GameSearchCandidate, evaluate_and_rank_candidates
from core.games.service import _catalog_pick_rank


def _cand(title: str, filename: str, size: int, source: str = "soulseek") -> GameSearchCandidate:
    return GameSearchCandidate(
        source=source, release_title=title, filename=filename, size_bytes=size,
        ref_key=f"{source}:{filename}",
    )


def _rank(cands, game: str, system: str):
    return evaluate_and_rank_candidates(
        cands, game_name=game, system_code=system, region_preferences=["USA", "World", "Europe", "Japan"],
    )


def _accepted(ranked) -> list[str]:
    return [c.release_title for c in ranked if c.accepted]


def test_a_numbered_sequel_never_takes_the_original():
    ranked = _rank(
        [
            _cand("Twisted Metal (USA)", r"roms\psx\Twisted Metal (USA).chd", 178_220_447),
            _cand("Twisted Metal 2 (USA)", r"roms\psx\Twisted Metal 2 (USA).chd", 477_447_016),
            _cand("Twisted Metal III (USA)", r"roms\psx\Twisted Metal III (USA).chd", 400_000_000),
        ],
        "Twisted Metal 2 (USA)", "psx",
    )
    assert _accepted(ranked) == ["Twisted Metal 2 (USA)"]
    tm1 = next(c for c in ranked if c.release_title == "Twisted Metal (USA)")
    assert tm1.reject_reason == "release title does not match wanted game"


def test_roman_and_arabic_numbers_are_the_same_sequel():
    ranked = _rank(
        [_cand("Final Fantasy VII (USA) (Disc 1)", "Final Fantasy VII (USA) (Disc 1).chd", 600_000_000)],
        "Final Fantasy 7", "psx",
    )
    assert _accepted(ranked) == ["Final Fantasy VII (USA) (Disc 1)"]


def test_the_original_still_finds_the_original():
    ranked = _rank(
        [
            _cand("Twisted Metal (USA)", r"roms\psx\Twisted Metal (USA).chd", 178_220_447),
            _cand("Twisted Metal 2 (USA)", r"roms\psx\Twisted Metal 2 (USA).chd", 477_447_016),
        ],
        "Twisted Metal (USA)", "psx",
    )
    assert _accepted(ranked) == ["Twisted Metal (USA)"]


def test_a_disc_game_never_takes_a_cartridge_rom():
    # the real one: a 1.6 MB no-intro zip with no platform in its name
    gbc = _cand(
        "Tomb Raider (USA, Europe) (En,Fr,De,Es,It)",
        r"@@mrxla\complete\nointro-hearto-1G1R\Tomb Raider (USA, Europe) (En,Fr,De,Es,It).zip",
        1_639_153,
    )
    disc = _cand("Tomb Raider (USA)", r"roms\psx\Tomb Raider (USA).chd", 230_000_000)
    ranked = _rank([gbc, disc], "Tomb Raider (USA)", "psx")
    assert _accepted(ranked) == ["Tomb Raider (USA)"]
    bad = next(c for c in ranked if c.filename == gbc.filename)
    assert "No-Intro" in bad.reject_reason


def test_a_tiny_file_is_not_a_disc_image_and_a_cartridge_extension_never_is():
    tiny = _cand("Tomb Raider (USA)", "Tomb Raider (USA).zip", 1_500_000)
    cart = _cand("Tomb Raider (USA)", "Tomb Raider (USA).gbc", 50_000_000)
    ranked = _rank([tiny, cart], "Tomb Raider (USA)", "psx")
    reasons = {c.filename: c.reject_reason for c in ranked}
    assert _accepted(ranked) == []
    assert reasons["Tomb Raider (USA).zip"].startswith("too small for a PSX disc image")
    # the platform check knows .gbc first; either way it's never a PSX game
    assert reasons["Tomb Raider (USA).gbc"] in (
        "a cartridge ROM file, not a disc image", "release is for a different platform (wanted PSX)",
    )


def test_cartridge_systems_keep_their_small_files():
    ranked = _rank(
        [_cand("Tomb Raider (USA, Europe)", r"nointro\Tomb Raider (USA, Europe).zip", 1_639_153)],
        "Tomb Raider (USA, Europe)", "gbc",
    )
    assert _accepted(ranked) == ["Tomb Raider (USA, Europe)"]


def _row(gid, name, region, system="n64", revision=None):
    return {"game_id": gid, "name": name, "region": region, "system": system, "revision": revision}


def test_one_title_picks_the_preferred_region_and_the_plain_release():
    prefs = ["usa", "world", "europe", "japan"]
    rows = [
        _row(11025, "Super Mario 64 (Europe) (En,Fr,De)", "Europe"),
        _row(11029, "Super Mario 64 (USA) (LodgeNet)", "USA"),
        _row(11028, "Super Mario 64 (USA)", "USA"),
        _row(11030, "Super Mario 64 (Japan)", "Japan"),
    ]
    best = min(rows, key=lambda r: _catalog_pick_rank(r, None, prefs))
    assert best["game_id"] == 11028


def test_the_preferred_system_wins_over_region():
    prefs = ["usa", "europe"]
    rows = [
        _row(1, "Tomb Raider (USA, Europe)", "USA, Europe", system="gbc"),
        _row(2, "Tomb Raider (Europe)", "Europe", system="psx"),
    ]
    assert min(rows, key=lambda r: _catalog_pick_rank(r, "psx", prefs))["game_id"] == 2


def test_a_revision_loses_to_the_original_release():
    prefs = ["usa"]
    rows = [
        _row(9100, "Tomb Raider (USA) (Rev 1)", "USA", system="psx", revision="1"),
        _row(9099, "Tomb Raider (USA)", "USA", system="psx"),
    ]
    assert min(rows, key=lambda r: _catalog_pick_rank(r, "psx", prefs))["game_id"] == 9099


def test_a_file_named_exactly_like_the_catalog_entry_ranks_first():
    # the repack's peer is far better: only the exact name puts the dump first
    repack = _cand("Twisted Metal 2 [PSX] [USA] repack", "tm2 repack.chd", 470_000_000)
    repack.peer_score = 15.0
    ranked = _rank(
        [repack, _cand("Twisted Metal 2 (USA)", r"roms\psx\Twisted Metal 2 (USA).chd", 477_447_016)],
        "Twisted Metal 2 (USA)", "psx",
    )
    assert ranked[0].filename == r"roms\psx\Twisted Metal 2 (USA).chd"
