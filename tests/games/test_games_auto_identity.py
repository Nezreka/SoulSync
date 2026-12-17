"""Identity checks and fallback behavior for automatic game searches."""

from functools import partial
from types import SimpleNamespace

import pytest

from core.games import search


@pytest.mark.parametrize("game,system,release,expected", [
    ("X", "gb", "Tetris (USA)", False),
    ("星のカービィ", "gb", "テトリス (Japan)", False),
    ("星のカービィ", "gb", "星のカービィ (Japan)", True),
    ("Pokemon Red", "gb", "Pokémon Red (USA)", True),
    ("Final Fantasy VII", "psx", "Final Fantasy 7 (USA)", True),
    ("Final Fantasy VII", "psx", "Final Fantasy VIII (USA)", False),
    ("Tekken", "psx", "Tekken.III", False),
    ("Tekken 2", "ps2", "Tekken PlayStation 2", False),
    ("Metal Gear Solid Snake", "psx", "Metal Gear Solid Ghost", False),
    ("Mario World", "snes", "Super Mario World (USA)", False),
    ("Tetris", "gb", "Tetris Game Boy Advance", False),
    ("Tetris", "gb", "Tetris Game Boy", True),
    ("Tetris", "gb", "Tetris GB GBC", False),
    ("Tetris", "gb", "Tetris GB II", False),
    ("Tetris", "gb", "Kirby GB No-Intro", False),
    ("Tetris", "gb", "Tetris GB No-Intro", True),
    ("Tekken", "psx", "Tekken PSX Redump", True),
    ("Tetris", "nes", "Tetris.sfc", False),
    ("Tetris", "nes", "Super Famicom ROM Set", False),
    ("Tetris", "snes", "Super Famicom ROM Set", True),
    ("Tetris", "gb", "Game Boy Color ROM Set", False),
    ("Tetris", "gb", "Tetris (USA).gb", True),
    ("Namco Museum Collection", "psx", "Namco Museum Collection (USA)", True),
])
def test_auto_identity(game, system, release, expected):
    candidate = search.GameSearchCandidate(source="torrent", release_title=release, ref_key="one")
    result, = search.evaluate_and_rank_candidates([candidate], game_name=game, system_code=system)
    assert result.accepted == expected, result.reject_reason


def test_prowlarr_falls_back_after_rejected_and_previously_tried_hits(monkeypatch):
    class Client:
        def is_configured(self):
            return True

        def _get_indexers_sync(self):
            return []

        def _search_sync(self, query, categories, *args):
            if query == "Tetris" and not categories:
                title, guid = "Tetris (USA) GB", "good"
            elif "Intro" in query:
                title, guid = "Kirby GB", "unrelated"
            else:
                title, guid = "Tetris (USA) GB", "tried"
            return [SimpleNamespace(title=title, protocol="torrent", guid=guid, download_url=guid)]

    monkeypatch.setattr(search, "search_prowlarr", partial(search.search_prowlarr, prowlarr_client=Client()))
    results = search.search_all_sources(game_name="Tetris", system_code="gb", sources=["torrent"],
                                        tried_refs={"torrent:tried"})
    assert [c.ref_key for c in results["accepted"]] == ["torrent:good"]
    assert {c.ref_key for c in results["rejected"]} == {"torrent:tried", "torrent:unrelated"}


def test_soulseek_retries_after_wrong_platform(monkeypatch):
    queries = []

    class Peer:
        def post(self, url, json, **kwargs):
            queries.append(json["searchText"])
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: json)

        def get(self, url, **kwargs):
            folder = "GBC" if len(queries) == 1 else "GB"
            files = [{"filename": f"{folder}/Tetris (USA).zip"}]
            return SimpleNamespace(ok=True, json=lambda: [{"username": "peer", "files": files}])

    clock = iter(range(100))
    monkeypatch.setattr(search, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))
    monkeypatch.setattr(search, "_slskd_conn", lambda: ("http://test", {}))
    monkeypatch.setattr(search, "reserve_search_slot", lambda *args, **kwargs: 0)
    monkeypatch.setattr(search, "search_soulseek", partial(search.search_soulseek, http_session=Peer()))
    results = search.search_all_sources(game_name="Tetris", system_code="gb", sources=["soulseek"])
    assert not results["errors"]
    assert queries == ["Tetris", "Tetris GB"]
    assert [c.filename for c in results["accepted"]] == ["GB/Tetris (USA).zip"]


def test_individual_game_beats_a_full_set_from_a_preferred_source():
    pack = search.GameSearchCandidate("torrent", "GB No-Intro Full Set", "pack", seeders=100)
    single = search.GameSearchCandidate("soulseek", "Tetris", "single", filename="Tetris.gb")
    ranked = search.evaluate_and_rank_candidates(
        [pack, single], game_name="Tetris", system_code="gb", source_priority=["torrent", "usenet", "soulseek"]
    )
    assert [c.ref_key for c in ranked if c.accepted] == ["single", "pack"]


@pytest.mark.parametrize("title,alternate", [
    ("Final Fantasy 7", "Final Fantasy VII"),
    ("Final Fantasy VII", "Final Fantasy 7"),
])
def test_literal_indexer_can_find_other_numeral_spelling(monkeypatch, title, alternate):
    class Client:
        def is_configured(self):
            return True

        def _get_indexers_sync(self):
            return []

        def _search_sync(self, query, *args):
            if query != alternate:
                return []
            return [SimpleNamespace(title=alternate + " PSX", protocol="torrent", download_url="found")]

    monkeypatch.setattr(search, "search_prowlarr", partial(search.search_prowlarr, prowlarr_client=Client()))
    results = search.search_all_sources(game_name=title, system_code="psx", sources=["torrent"])
    assert [c.ref_key for c in results["accepted"]] == ["torrent:found"]
