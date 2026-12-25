"""What the library lists: every disc somewhere, the same totals as the owned rule
says, every game a rating cap allows, and a renamed game still yours."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from core.games.service import GamesLibrary
from database.games_database import GamesDatabase


@pytest.fixture
def db(tmp_path: Path) -> GamesDatabase:
    return GamesDatabase(str(tmp_path / "games.db"))


def game(name: str, *roms: str) -> dict:
    return {"name": name, "region": "USA", "roms": [
        {"name": f"{r}.bin", "size": 1, "sha1": f"sha-{r}"} for r in (roms or (name,))]}


def own(db: GamesDatabase, *roms: str) -> None:
    with db.connect() as conn:
        for name in roms:
            rid = conn.execute("SELECT id FROM game_roms WHERE name = ?", (f"{name}.bin",)).fetchone()[0]
            conn.execute("INSERT INTO game_owned_files (rom_id, path, size, sha1, imported_at) "
                         "VALUES (?, ?, 1, ?, '2026-12-01')", (rid, f"/g/{name}.bin", f"sha-{name}"))
        conn.commit()


def names(db: GamesDatabase, **kw) -> list[str]:
    return [g["name"] for g in db.search_games("", **kw)]


def test_a_disc_named_after_its_part_is_in_its_set(db: GamesDatabase) -> None:
    psx = db.upsert_system("psx", "PlayStation", dat_source="redump")
    db.replace_system_catalog(psx, [
        game("Shenmue (USA) (Disc 1)"), game("Shenmue (USA) (Disc 2)"),
        game("Shenmue (USA) (Disc 3) (Passport)"),
        game("Myst (USA) (Disc 1) (Island)"), game("Myst (USA) (Disc 2) (Temple)"),
        game("Demo (USA) (Disc 2)"),
    ])
    assert names(db) == ["Demo (USA) (Disc 2)", "Myst (USA) (Island)", "Shenmue (USA)"]
    sets = {g["name"]: [d["name"] for d in db.disc_set_games(g["id"])] for g in db.search_games("")}
    assert len(sets["Shenmue (USA)"]) == 3 and len(sets["Myst (USA) (Island)"]) == 2
    own(db, "Myst (USA) (Disc 1) (Island)")
    assert names(db, owned=True) == []
    own(db, "Myst (USA) (Disc 2) (Temple)")
    assert names(db, owned=True) == ["Myst (USA) (Island)"]


def test_the_totals_are_the_owned_rules(db: GamesDatabase) -> None:
    psx = db.upsert_system("psx", "PlayStation", dat_source="redump")
    db.replace_system_catalog(psx, [game("One"), game("Two", "Two a", "Two b"), game("None"),
                                    game("Set (Disc 1)"), game("Set (Disc 2)"), game("Half (Disc 1)"),
                                    game("Half (Disc 2)")])
    own(db, "One", "Two a", "Set (Disc 1)", "Set (Disc 2)", "Half (Disc 2)")
    with db.connect() as conn:  # a wish's stand-in is in the library once it's filed
        conn.execute("INSERT INTO games (system_id, name, catalog_source) VALUES (?, 'Wish', 'wishlist')", (psx,))
        conn.commit()
    by_hand = [g for g in db.search_games("")]
    assert db.system_stats(psx) == {
        "games": len(by_hand), "owned_games": sum(g["owned"] for g in by_hand),
        "partial_games": sum(1 for g in by_hand if g["roms_owned"] and not g["owned"])}
    assert db.system_stats(psx) == {"games": 5, "owned_games": 2, "partial_games": 2}
    assert names(db, owned=True) == ["One", "Set"]
    assert names(db, owned=False) == ["Half", "None", "Two"]
    for owned in (True, False, None):
        assert db.count_search_games("", owned=owned) == len(names(db, owned=owned))
        assert db.count_search_games("", psx, owned=owned) == len(names(db, system_id=psx, owned=owned))


def test_a_rating_cap_shows_every_game_it_allows(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    snes = lib.db.upsert_system("snes", "SNES", dat_source="no-intro")
    lib.db.replace_system_catalog(snes, [game(f"Game {i:03}") for i in range(500)])
    for g in lib.db.search_games("", limit=None):
        n = int(g["name"][-3:])
        lib.db.upsert_metadata(g["id"], {"age_rating": None if n == 499 else "E" if n % 2 else "M"})
    got = lib.library_page(allowed=lambda age: age == "E", page=6, per_page=48)
    assert (got["total"], got["pages"], len(got["items"])) == (249, 6, 9)
    assert {i["age_rating"] for i in got["items"]} == {"E"}
    assert lib.library_page(allowed=lambda age: age in (None, "E"))["total"] == 250
    assert lib.library_page(allowed=lambda age: False)["total"] == 0
    assert lib.library_page()["total"] == 500


def test_a_game_the_catalog_renamed_is_still_yours(db: GamesDatabase) -> None:
    gb = db.upsert_system("gb", "Game Boy", dat_source="no-intro")
    db.sync_system_catalog(gb, [game("Pokemon Red", "red"), game("Two", "a", "b"), game("Gone", "gone")])
    own(db, "red", "a", "b")
    ids = {g["name"]: g["id"] for g in db.search_games("")}
    db.add_wishlist_item(ids["Gone"])
    renamed = {"name": "Two (World)", "region": "World", "roms": [
        {"name": "b.bin", "size": 1, "sha1": "sha-a"}, {"name": "a.bin", "size": 1, "sha1": "sha-b"}]}
    db.sync_system_catalog(gb, [
        {"name": "Pokémon Red", "region": "USA", "roms": [{"name": "Pokémon Red.gb", "size": 1, "sha1": "SHA-RED"}]},
        renamed, game("New", "new"), game("Another New", "new2")])
    got = {g["name"]: g for g in db.search_games("")}
    assert got["Pokémon Red"]["id"] == ids["Pokemon Red"] and got["Pokémon Red"]["owned"]
    assert got["Two (World)"]["id"] == ids["Two"] and got["Two (World)"]["owned"]
    assert {r["name"]: r["sha1"] for r in db.roms_for_game(ids["Two"])} == {"b.bin": "sha-a", "a.bin": "sha-b"}
    assert "Pokemon Red" not in got and "Two" not in got
    assert not got["New"]["owned"] and got["Gone"]["id"] == ids["Gone"]


def test_a_rename_that_isnt_certain_is_left_alone(db: GamesDatabase) -> None:
    gb = db.upsert_system("gb", "Game Boy", dat_source="no-intro")
    bare = {"name": "No Hash", "region": None, "roms": [{"name": "x.gb", "size": 1}]}
    db.sync_system_catalog(gb, [game("Twin A", "same"), {**game("Twin B", "same")}, bare])
    before = {g["name"]: g["id"] for g in db.search_games("")}
    db.sync_system_catalog(gb, [game("Twin C", "same"), {**bare, "name": "No Hash 2"}])
    after = {g["name"]: g["id"] for g in db.search_games("")}
    assert {n: after[n] for n in before} == before and len(after) == 5


def test_a_long_wishlist_is_one_read(tmp_path: Path) -> None:
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    snes = lib.db.upsert_system("snes", "SNES", dat_source="no-intro")
    lib.db.replace_system_catalog(snes, [game(f"Game {i:03}") for i in range(200)])
    ids = [g["id"] for g in lib.db.search_games("", limit=None)]
    for gid in ids[:150]:
        lib.db.add_wishlist_item(gid)
    lib.db.create_download({"game_id": ids[3], "system_code": "snes", "source": "torrent", "release_title": "x",
                            "ref_key": "t:1", "client_ref": "x", "status": "downloading"})
    lib.db.record_art(ids[4], "boxart", "igdb", "http://x", "/art/4.png")
    opened: list[int] = []
    real = lib.db.connect
    lib.db.connect = lambda: opened.append(1) or real()
    rows = {r["game_id"]: r for r in lib.acquisition.list_wishlist()}
    assert len(rows) == 150 and [g for g, r in rows.items() if r["active_download"]] == [ids[3]]
    assert rows[ids[4]]["boxart_path"] == "/art/4.png" and rows[ids[5]]["boxart_path"] is None
    assert all(r["effective_regions"] and r["upgrade_reason"] is None for r in rows.values())
    lib.db.delete_download(1)
    opened.clear()
    lib.acquisition.list_wishlist()
    assert len(opened) < 6  # it was seven for every wish


def test_a_database_can_be_removed_with_its_connections_kept(tmp_path: Path) -> None:
    from core import sides_space

    path = tmp_path / "games.db"
    db = GamesDatabase(str(path))
    for _ in range(3):
        db.list_systems()
    sides_space._let_go(str(path))
    for _ in range(25):  # windows refuses this while one of ours is open, and for a virus scanner's quick look
        try:
            path.unlink()
            break
        except PermissionError:
            time.sleep(0.2)
    assert not path.exists()
