"""Query budgets and result parity for catalog, IGDB and detail reads."""
from contextlib import closing
from itertools import product

import pytest

from core.games.service import GamesLibrary


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    lib = GamesLibrary(str(tmp_path / "games.db"))
    monkeypatch.setattr(lib, "_enrichment_available", lambda: False)
    with closing(lib.db.connect()) as conn, conn:
        conn.executescript("""
            INSERT INTO game_systems(id,code,name) VALUES (1,'psx','Console'),(2,'nes','Cart');
            INSERT INTO games(id,system_id,name,disc_set,disc_number,catalog_source) VALUES
                (1,1,'Set (Disc 1)','Set',1,'dat'),(2,1,'Set (Disc 2)','Set',2,'dat'),
                (3,2,'Cart 100%_A',NULL,0,'dat'),(4,2,'Unfiled',NULL,0,'wishlist'),
                (5,2,'Fulfilled',NULL,0,'wishlist'),(6,1,'Empty',NULL,0,'dat');
            INSERT INTO game_roms(id,game_id,name,alt_group) VALUES
                (1,1,'one',NULL),(2,2,'two',NULL),(3,3,'a.nes','a'),(4,3,'a.unh','a'),
                (5,5,'five',NULL),(6,4,'six',NULL);
            INSERT INTO game_owned_files(rom_id,path,size,sha1) VALUES
                (2,'two',2,'second'),(3,'a.nes',3,'cart'),(5,'five',5,'fifth');
            INSERT INTO game_metadata(game_id,igdb_id,age_rating,enrichment_state,cover_url) VALUES
                (2,22,'M','pending','cover'),(3,33,'E','enriched',NULL),(5,55,NULL,'pending',NULL);
            INSERT INTO game_art(game_id,kind,source,local_path) VALUES
                (3,'boxart','test','ref:cart'),(5,'screenshot','test','snap'),(5,'title_screen','test','title');
        """)
    return lib


def count_connections(db, monkeypatch):
    opened = []
    connect = db.connect

    def counted():
        opened.append(1)
        return connect()

    monkeypatch.setattr(db, "connect", counted)
    return opened


def test_filter_counts_and_single_console_match_the_grid(catalog):
    db = catalog.db
    for query, system, owned, ages in product(
        ("", "%_", "Set"), (1, 2, None), (True, False, None), ([], ["E"], [None], [None, "M"], None)
    ):
        kw = dict(system_id=system, owned=owned, age_ratings=ages)
        rows = db.search_games(query, **kw)
        assert db.count_search_games(query, **kw) == len(rows)
    assert [g["id"] for g in db.search_games("%_")] == [3]
    assert {g["id"] for g in db.search_games("", owned=False)} == {1, 6}
    assert {g["id"] for g in db.search_games("", owned=True)} == {3, 5}
    assert db.all_system_stats() == {
        1: dict(games=2, owned_games=0, partial_games=1),
        2: dict(games=2, owned_games=2, partial_games=0),
    }
    for sid, stats in db.all_system_stats().items():
        assert db.system_stats(sid) == stats
        assert db.catalog_rom_counts()[sid] == db.catalog_counts(sid)["roms"]


def test_cards_and_search_do_not_open_one_connection_per_title(catalog, monkeypatch):
    db = catalog.db
    with closing(db.connect()) as conn, conn:
        conn.executemany("INSERT INTO games(id,system_id,name) VALUES (?,1,?)",
                         [(i, f"Game {i}") for i in range(10, 220)])
    opened = count_connections(db, monkeypatch)
    page = catalog.library_page(per_page=200)
    assert len(page["items"]) == 200
    assert page["items"][0]["boxart_path"] == "ref:cart"
    assert len(opened) <= 4
    opened.clear()
    assert len(catalog.search_catalog("Game")) == 100
    assert len(opened) <= 3
    opened.clear()
    cards = {r["game_id"]: r for r in catalog.recent_import_groups()}
    assert cards[2]["cover_url"] == "cover"
    assert cards[3]["boxart_path"] == "ref:cart"
    assert cards[5]["snap_path"] == "title"
    assert len(opened) <= 2


def test_match_progress_preserves_whole_sets_and_enrichment(catalog, monkeypatch):
    db = catalog.db
    db.add_wishlist_item(2)
    queued = []
    monkeypatch.setattr(catalog, "_enrichment_available", lambda: True)
    monkeypatch.setattr(catalog, "_queue_auto_enrich", lambda ids, **kw: queued.extend(ids))
    opened = count_connections(db, monkeypatch)
    hits = [{"igdb_id": i, "name": str(i)} for i in (22, 33, 55, 99)]
    rows = catalog._hydrate_igdb_hits(hits * 25)
    assert len(opened) <= 4
    assert [(r["owned"], r["roms_owned"], r["roms_total"]) for r in rows[:4]] == [
        (False, 1, 2), (True, 1, 1), (True, 1, 1), (False, 0, 0)]
    assert rows[0]["wishlisted"] and set(queued) == {5}
    db.record_owned_file(1, "one", 1, "first")
    queued.clear()
    assert catalog._hydrate_igdb_hits(hits[:1])[0]["owned"]
    assert queued == [1]


def test_many_roms_keep_dat_order_and_file_fields(catalog, monkeypatch):
    db = catalog.db
    with closing(db.connect()) as conn, conn:
        conn.executemany("INSERT INTO game_roms(id,game_id,name) VALUES (?,3,?)",
                         [(i, f"part{i}") for i in range(10, 160)])
    expected = []
    for row in db.roms_for_game(3):
        owned = db.owned_file_for_rom(row["id"])
        expected.append(dict(row, disc_number=0, owned_file=owned, owned=bool(owned)))
    opened = count_connections(db, monkeypatch)
    assert catalog.game_detail(3)["roms"] == expected
    assert len(opened) < 25
