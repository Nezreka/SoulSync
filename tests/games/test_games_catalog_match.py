"""a title from IGDB, the watchlist or the Get dialog lands on the catalog
game it is, never a stub with no ROMs: a stub never verifies and its wish
is never fulfilled (Twisted Metal downloaded and verified fourteen times; a
second "gamecube" system failed every GameCube download)."""

from __future__ import annotations

import pytest

from core.games.catalog_match import canonical_system, repair_stub_wishes, resolve_catalog_game, title_key
from core.games.search import _not_the_game_itself, _PC_RELEASE_RE, is_nkit
from core.games.service import GamesLibrary


def _rom(name):
    return {"name": name, "size": 10, "sha1": (str(abs(hash(name))) * 8)[:40]}


@pytest.fixture()
def lib(tmp_path):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    gc = lib.db.upsert_system("gc", "Nintendo GameCube")
    names = [
        "Legend of Zelda, The - The Wind Waker (USA, Canada)",
        "Legend of Zelda, The - The Wind Waker (Europe) (En,Fr,De,Es,It)",
        "Legend of Zelda, The - Ocarina of Time & Master Quest (USA, Canada)",
        "Nickelodeon SpongeBob SquarePants - Battle for Bikini Bottom (USA)",
        "Resident Evil 4 (USA) (Disc 1)",
        "Resident Evil 4 (USA) (Disc 2)",
        "Resident Evil 4 (USA) (Preview Disc)",
        "Mario Kart - Double Dash!! (USA)",
    ]
    lib.db.replace_system_catalog(gc, [{"name": n, "region": "USA", "roms": [_rom(n + ".iso")]} for n in names])
    return lib


def _name(lib, gid):
    with lib.db.connect() as conn:
        return conn.execute("SELECT name FROM games WHERE id = ?", (gid,)).fetchone()[0]


@pytest.mark.parametrize("igdb,expected", [
    ("The Legend of Zelda: The Wind Waker", "Legend of Zelda, The - The Wind Waker (USA, Canada)"),
    ("The Legend of Zelda: Ocarina of Time - Master Quest",
     "Legend of Zelda, The - Ocarina of Time & Master Quest (USA, Canada)"),
    ("SpongeBob SquarePants: Battle for Bikini Bottom",
     "Nickelodeon SpongeBob SquarePants - Battle for Bikini Bottom (USA)"),
    ("Resident Evil 4", "Resident Evil 4 (USA) (Disc 1)"),
    ("Mario Kart: Double Dash!!", "Mario Kart - Double Dash!! (USA)"),
])
def test_an_igdb_title_finds_its_catalog_game(lib, igdb, expected):
    # IGDB's "gamecube" is the catalog's "gc"
    gid = resolve_catalog_game(lib.db, igdb, "gamecube", region_prefs=["usa", "europe"])
    assert gid is not None and _name(lib, gid) == expected


def test_no_catalog_game_is_no_match(lib):
    assert resolve_catalog_game(lib.db, "Super Mario Sunshine", "gc") is None
    assert canonical_system("gamecube") == "gc" and canonical_system("ps1") == "psx"
    assert title_key("Legend of Zelda, The - Wind Waker (USA)") == title_key("The Legend of Zelda: Wind Waker")


def test_a_stub_wish_moves_onto_its_catalog_game(lib):
    # an old stub in a second "gamecube" system, wished, with a download in flight
    alias = lib.db.upsert_system("gamecube", "Nintendo GameCube")
    with lib.db.connect() as conn:
        stub = conn.execute("INSERT INTO games (system_id, name, catalog_source) VALUES (?, ?, 'wishlist')",
                            (alias, "The Legend of Zelda: The Wind Waker")).lastrowid
        conn.commit()
    wish = lib.add_wishlist_item(stub)
    out = repair_stub_wishes(lib.db, region_prefs=["usa"])
    assert out["moved"] == 1 and out["systems_merged"] == 1
    with lib.db.connect() as conn:
        gid = conn.execute("SELECT game_id FROM game_wishlist WHERE id = ?", (wish["id"],)).fetchone()[0]
        systems = [r[0] for r in conn.execute("SELECT code FROM game_systems")]
    assert _name(lib, gid) == "Legend of Zelda, The - The Wind Waker (USA, Canada)"
    assert "gamecube" not in systems
    # a second pass has nothing to do
    assert repair_stub_wishes(lib.db)["moved"] == 0


@pytest.mark.parametrize("title", [
    "SpongeBob Squarepants - Battle for Bikini Bottom (PC)",
    "Tony Hawk's Pro Skater 3 HD [Ru, En] RePack By R.G. Mechanics",
    "Some.Game-PLAZA",
])
def test_a_pc_release_is_refused(title):
    assert _PC_RELEASE_RE.search(title)


def test_a_game_titled_like_a_scene_group_is_not():
    assert not _PC_RELEASE_RE.search("Plaza (Japan)")
    assert not _PC_RELEASE_RE.search("Super Smash Bros. Melee (USA)")


def test_a_demo_is_not_the_game_unless_one_is_wished():
    assert _not_the_game_itself("Legend of Zelda, The - Majora's Mask (USA) (Demo) (Kiosk)", "Majora's Mask")
    assert _not_the_game_itself("Resident Evil 4 (USA) (Preview Disc)", "Resident Evil 4")
    assert not _not_the_game_itself("Final Fantasy X (USA)", "Final Fantasy X")
    assert not _not_the_game_itself("Doom (Beta)", "Doom (Beta)")
    assert is_nkit("Super Mario Sunshine (USA).nkit.rvz") and not is_nkit("Super Mario Sunshine (USA).rvz")
