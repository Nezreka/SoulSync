"""Imported games get their details and art right away, and catalog names
IGDB spells differently still match.

FFX/X-2 and FFXI sat with no art: the Import page never looked a game up
(only the library grid did, when it next listed it), and IGDB knows them
as "Final Fantasy X/X-2 HD Remaster" and "Final Fantasy XI: Ultimate
Collection" where the catalog has "Final Fantasy X + X-2 - HD Remaster"
and "Final Fantasy XI - Online - Ultimate Collection".
"""
from __future__ import annotations

import hashlib
import pytest

from core.games.service import GamesLibrary
from tests.games.fake_http import FakeHTTP, FakeResponse
from tests.games.test_games_igdb import FakeClock, _client, _raw_game

X360, PS3 = 12, 9


def _search_replies(http, by_query: dict) -> None:
    http.add("POST", "id.twitch.tv",
             FakeResponse(200, json_data={"access_token": "t", "expires_in": 3600}))

    def games(call):
        body = call.get("data", b"")
        body = body.decode() if isinstance(body, bytes) else str(body)
        for q, rows in by_query.items():
            if f'search "{q}"' in body:
                return FakeResponse(200, json_data=rows)
        return FakeResponse(200, json_data=[])
    http.add("POST", "api.igdb.com", games)


def test_the_same_words_with_other_punctuation_match():
    http, clock = FakeHTTP(), FakeClock()
    ffx = _raw_game(id=7, name="Final Fantasy X/X-2 HD Remaster",
                    slug="final-fantasy-x-slash-x-2-hd-remaster", alternative_names=[],
                    platforms=[{"id": PS3}])
    _search_replies(http, {"Final Fantasy X + X-2 - HD Remaster": [ffx]})
    got = _client(http, clock).match_game("Final Fantasy X + X-2 - HD Remaster", system="ps3")
    assert got["igdb_id"] == 7


def test_an_inner_part_the_catalog_adds_matches_on_its_platform():
    http, clock = FakeHTTP(), FakeClock()
    uc = _raw_game(id=11, name="Final Fantasy XI: Ultimate Collection",
                   slug="final-fantasy-xi-ultimate-collection", alternative_names=[],
                   platforms=[{"id": X360}])
    online = _raw_game(id=12, name="Final Fantasy XI Online", slug="final-fantasy-xi-online",
                       alternative_names=[], platforms=[{"id": X360}])
    # the whole name finds nothing; the head finds the family
    _search_replies(http, {"Final Fantasy XI": [online, uc]})
    got = _client(http, clock).match_game(
        "Final Fantasy XI - Online - Ultimate Collection", system="xbox360")
    assert got["igdb_id"] == 11


def test_a_shortened_name_is_never_taken_off_its_platform():
    http, clock = FakeHTTP(), FakeClock()
    uc = _raw_game(id=11, name="Final Fantasy XI: Ultimate Collection",
                   slug="final-fantasy-xi-ultimate-collection", alternative_names=[],
                   platforms=[{"id": 6}])   # PC only
    _search_replies(http, {"Final Fantasy XI": [uc]})
    assert _client(http, clock).match_game(
        "Final Fantasy XI - Online - Ultimate Collection", system="xbox360") is None


def test_the_first_and_last_parts_are_never_dropped():
    http, clock = FakeHTTP(), FakeClock()
    # "Zelda - Ocarina of Time" is not "Zelda"
    zelda = _raw_game(id=3, name="Legend of Zelda", slug="legend-of-zelda",
                      alternative_names=[], platforms=[{"id": 4}])
    _search_replies(http, {"Legend of Zelda": [zelda], "Legend of Zelda - Ocarina of Time": [zelda]})
    assert _client(http, clock).match_game("Legend of Zelda - Ocarina of Time", system="n64") is None


# -- the import looks up what it filed --------------------------------------

DATA = b"PS2-DISC" * 512


@pytest.fixture()
def lib(tmp_path, monkeypatch):
    lib = GamesLibrary(str(tmp_path / "games.db"), art_cache_dir=tmp_path / "art")
    ps2 = lib.db.upsert_system("ps2", "Sony PlayStation 2", dat_source="redump")
    lib.db.replace_system_catalog(ps2, [{"name": "Freekstyle (USA)", "region": "USA", "roms": [{
        "name": "Freekstyle (USA).bin", "size": len(DATA),
        "sha1": hashlib.sha1(DATA).hexdigest(), "md5": hashlib.md5(DATA).hexdigest()}]}])
    monkeypatch.setattr(lib, "ensure_system_dat", lambda *_a, **_k: None)
    asked: list = []
    monkeypatch.setattr(lib, "_enrichment_available", lambda: True)
    monkeypatch.setattr(lib, "_queue_auto_enrich",
                        lambda ids, **kw: asked.append((list(ids), kw)))
    lib._asked = asked
    return lib


def test_an_import_looks_up_the_games_it_filed(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "freek.bin").write_bytes(DATA)
    report = lib.import_folder(src, tmp_path / "library", "ps2")
    gid = report.new_game_ids
    assert len(gid) == 1
    assert lib._asked == [(gid, {"limit": None})]
    # a second import files nothing new and asks for nothing
    lib._asked.clear()
    again = lib.import_folder(src, tmp_path / "library", "ps2")
    assert again.new_game_ids == [] and lib._asked == []


def test_opening_an_owned_game_nothing_looked_up_asks(lib, tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "freek.bin").write_bytes(DATA)
    report = lib.import_folder(src, tmp_path / "library", "ps2")
    gid = report.new_game_ids[0]
    lib._asked.clear()
    lib.game_detail(gid)
    assert lib._asked == [([gid], {})]



def test_the_import_page_route_looks_up_what_it_filed(lib, tmp_path):
    src = tmp_path / "inbox"
    src.mkdir()
    (src / "freek.bin").write_bytes(DATA)
    lib.settings.update({"library_folder": str(tmp_path / "library"), "import_folder": str(src)})
    out = lib.run_import(src, "ps2")
    assert out["counts"]["imported"] == 1
    assert len(lib._asked) == 1 and lib._asked[0][1] == {"limit": None}
