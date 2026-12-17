"""game music rips carry the game's exact name and console tag: VGMPP / hcs64
packs were grabbed as Twilight Princess, Wind Waker, SSX 3 and RE4"""

import pytest

from core.games.search import GameSearchCandidate, evaluate_and_rank_candidates


def _slsk(path: str) -> GameSearchCandidate:
    base = path.replace("\\", "/").rsplit("/", 1)[-1]
    return GameSearchCandidate(
        source="soulseek", release_title=base.rsplit(".", 1)[0], ref_key=f"soulseek:u:{path}",
        size_bytes=300_000_000, username="u", filename=path,
    )


def _rank(path: str, name: str):
    return evaluate_and_rank_candidates([_slsk(path)], game_name=name, system_code="gc")[0]


@pytest.mark.parametrize("path,name", [
    (r"game_tuner\VGMPP - Nintendo GameCube (2009-09-01)\The Legend of Zelda - Twilight Princess [Zelda no Densetsu - Twilight Princess] (2006)(Nintendo)[NGC][Nintendo AFC].7z",
     "Legend of Zelda, The - Twilight Princess"),
    (r"@@nqvdq\hcs64[MUSIC RIPS ONLY_NOT ROMS][Everything Else]\gcn\s\SSX 3 (2003-10-20)(EA Canada)(Electronic Arts)[GC].7z", "SSX 3"),
    (r"share\Nintendo - Nintendo Music (Tracks)\Super Mario Sunshine (USA).zip", "Super Mario Sunshine"),
])
def test_a_music_rip_is_never_a_game(path, name):
    c = _rank(path, name)
    assert not c.accepted
    assert "non-game media" in (c.reject_reason or "")


@pytest.mark.parametrize("path,name", [
    (r"Roms\GameCube\Super Mario Sunshine [GMSE01].7z", "Super Mario Sunshine"),
    (r"Roms\GameCube\Legend of Zelda, The - Twilight Princess (USA).rvz", "Legend of Zelda, The - Twilight Princess"),
])
def test_a_real_game_still_passes_the_filter(path, name):
    c = _rank(path, name)
    assert "non-game media" not in (c.reject_reason or "")
