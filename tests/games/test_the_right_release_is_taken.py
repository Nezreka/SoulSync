"""Releases the ranker refused though they were the wanted game, and who may
pick one: games.get answers for the release search as it does for Get."""

from __future__ import annotations

import pytest
from flask import Flask, g

from core.games.search import GameSearchCandidate as Cand
from core.games.search import detect_set_pack, evaluate_and_rank_candidates


def verdict(title: str, game: str, system: str, **more) -> tuple[bool, str | None]:
    [got] = evaluate_and_rank_candidates([Cand(source="torrent", ref_key="r", release_title=title, seeders=5, **more)],
                            game_name=game, system_code=system, region_preferences=["USA", "Europe"])
    return got.accepted, got.reject_reason


@pytest.mark.parametrize(("title", "game", "system"), [
    # the catalog's own names
    ("Legend of Zelda, The - Oracle of Ages (USA) (GB Compatible)",
     "Legend of Zelda, The - Oracle of Ages (USA) (GB Compatible)", "gbc"),
    ("Pokemon - Gold Version (USA, Europe) (SGB Enhanced) (GB Compatible)",
     "Pokemon - Gold Version (USA, Europe) (SGB Enhanced) (GB Compatible)", "gbc"),
    ("Pokemon - Red Version (USA, Europe) (SGB Enhanced)", "Pokemon - Red Version (USA, Europe) (SGB Enhanced)", "gb"),
    # a scene group's name is this game's name
    ("Rune - Viking Warlord (USA) PS2", "Rune - Viking Warlord (USA)", "ps2"),
    ("Chronos Twins (USA) GBA", "Chronos Twins (USA)", "gba"),
    ("Darksiders (USA) [PS3] BLUS30242", "Darksiders (USA)", "ps3"),
    # a compilation is the game
    ("Namco.Museum.Collection.USA.PSX", "Namco Museum Collection (USA)", "psx"),
    ("Sonic_Mega_Collection_(USA)_GameCube.rvz", "Sonic Mega Collection (USA)", "gc"),
])
def test_the_right_release_is_not_refused(title: str, game: str, system: str, monkeypatch) -> None:
    monkeypatch.setattr("core.games.search._can_verify_rvz", lambda: True)
    assert verdict(title, game, system) == (True, None)


@pytest.mark.parametrize(("title", "game", "system"), [
    ("Rune-RUNE", "Rune - Viking Warlord (USA)", "ps2"),
    ("Darksiders-RELOADED", "Darksiders (USA)", "ps3"),
    ("Metroid Fusion (USA) GBA", "Metroid Fusion (USA)", "gbc"),
    ("Tetris (World) (Game Boy)", "Tetris DX (World) (SGB Enhanced) (GB Compatible)", "gbc"),
    ("Final Fantasy X HD Remaster PC game nosTEAM", "Final Fantasy X (USA)", "ps3"),
])
def test_a_wrong_one_still_is(title: str, game: str, system: str) -> None:
    assert verdict(title, game, system)[0] is False


def test_a_pack_with_the_games_name_in_it_is_still_a_pack() -> None:
    assert not detect_set_pack("Namco.Museum.Collection", game_name="Namco Museum Collection (USA)")
    assert detect_set_pack("Namco.Museum.Complete.Collection.Pack", game_name="Namco Museum (USA)")


@pytest.mark.parametrize(("mode", "said"), [("ask", "asks_first"), ("off", None), ("download", None)])
def test_picking_a_release_is_getting_a_game(mode: str, said: str | None, monkeypatch) -> None:
    from api.games import library as routes

    app = Flask(__name__)
    refuses = {"ask": {"download"}, "off": {"download", "ask"}, "download": set()}[mode]
    monkeypatch.setattr("core.permissions.map_refuses", lambda name, level: name == "games.get" and level in refuses)
    monkeypatch.setattr("core.permissions.refusal", lambda name: ("no", 403))
    with app.test_request_context("/"):
        g.perms = {"games.get": mode}
        got = routes._may_pick_releases()
    if mode == "download":
        assert got is None
    else:
        assert got[1] == 403
        if said:
            assert got[0].get_json()["code"] == said
