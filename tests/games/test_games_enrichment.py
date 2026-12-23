"""Tests for catalog enrichment, owned/missing, and catalog search (P1a).

Everything is stubbed or faked: IGDB/ScreenScraper are stub clients,
art downloads ride the fake HTTP transport, and the library is the P0
synthetic SNES set. The behaviors pinned here are the plan's: metadata
and art land in the games DB, failures are recorded with reasons (never
swallowed), ScreenScraper-by-hash is primary with the name lookup and
then libretro packs behind it, and owned means the game's full rom
set was filed by the importer (Boulder's rule — these synthetic games
are single-rom, so one filing settles each).
"""

from __future__ import annotations

import json
from pathlib import Path

from core.games import libretro
from core.games.artcache import GamesArtCache
from core.games.enrichment import GamesEnrichment, clean_title, title_variants
from core.games.errors import HttpError, NetworkError
from core.games.service import GamesLibrary
from tests.games.conftest import rom_bytes_for
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse

_METADATA = {
    "igdb_id": 1234,
    "name": "Alpha Quest",
    "slug": "alpha-quest",
    "summary": "A quest, alphabetically first.",
    "genres": ["Role-playing (RPG)"],
    "release_date": "1995-01-01",
    "developer": "Dev House",
    "publisher": "Pub House",
    "rating": 87.5,
    "max_players_offline": 2,
    "max_players_online": None,
    "coop": True,
    "splitscreen": False,
    "cover_url": "https://igdb.example/cover.jpg",
}


class StubIGDB:
    def __init__(self, matches: dict | None = None, error: Exception | None = None):
        self.enabled = True
        self._matches = matches or {}
        self._error = error

    def match_game(self, title: str, system: str | None = None):
        if self._error is not None:
            raise self._error
        return self._matches.get(title)


class StubScreenScraper:
    def __init__(self, by_hash=None, by_name=None, error: Exception | None = None):
        self.enabled = True
        self._by_hash = by_hash
        self._by_name = by_name
        self._error = error
        self.hash_calls = 0
        self.name_calls = 0

    @staticmethod
    def supports_system(system: str) -> bool:
        return True

    def lookup_by_hash(self, system: str, **kwargs):
        self.hash_calls += 1
        if self._error is not None:
            raise self._error
        return self._by_hash

    def lookup_by_name(self, system: str, rom_name: str, region=None):
        self.name_calls += 1
        if self._error is not None:
            raise self._error
        return self._by_name


def _game_id(lib: GamesLibrary, name: str) -> int:
    return lib.db.search_games(name)[0]["id"]


def _enrichment(
    lib: GamesLibrary, tmp_path: Path, igdb, screenscraper, http: FakeHTTP
) -> GamesEnrichment:
    return GamesEnrichment(
        lib.db,
        lib.settings,
        igdb=igdb,
        screenscraper=screenscraper,
        art_cache=GamesArtCache(tmp_path / "art", http=http),
    )


def _ss_hit() -> dict:
    return {
        "screenscraper_id": 12345,
        "name": "Alpha Quest",
        "art": {
            "boxart": "https://ss.example/box.png",
            "screenshot": "https://ss.example/shot.png",
        },
    }


def test_clean_title_strips_dat_groups() -> None:
    assert clean_title("Beta Saga (Europe) (Rev 1)") == "Beta Saga"
    assert clean_title("Alpha Quest (USA)") == "Alpha Quest"
    assert clean_title("Some Game [t] (Japan)") == "Some Game"


def test_enrich_game_stores_metadata_and_screenscraper_art(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    service = _enrichment(
        library, tmp_path,
        StubIGDB({"Alpha Quest": _METADATA}), StubScreenScraper(by_hash=_ss_hit()),
        http,
    )
    game_id = _game_id(library, "Alpha Quest")
    result = service.enrich_game(game_id)
    assert result["state"] == "enriched"
    assert result["metadata"] is True
    assert result["art"] == {"boxart": "screenscraper", "screenshot": "screenscraper"}

    stored = library.db.get_metadata(game_id)
    assert stored["igdb_id"] == 1234
    assert json.loads(stored["genres"]) == ["Role-playing (RPG)"]
    assert stored["coop"] == 1
    assert stored["max_players_offline"] == 2
    assert stored["enrichment_state"] == "enriched"
    assert stored["enrichment_error"] is None
    assert stored["enriched_at"]

    art = {row["kind"]: row for row in library.db.list_art(game_id)}
    assert art["boxart"]["source"] == "screenscraper"
    assert Path(art["boxart"]["local_path"]).read_bytes() == PNG_BYTES


def test_hash_miss_falls_back_to_name_lookup(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    ss = StubScreenScraper(by_hash=None, by_name=_ss_hit())
    service = _enrichment(library, tmp_path, StubIGDB({}), ss, http)
    result = service.enrich_game(_game_id(library, "Alpha Quest"))
    assert ss.hash_calls == 1 and ss.name_calls == 1
    assert result["art"]["boxart"] == "screenscraper"
    assert any("matched by name" in note for note in result["notes"])


def test_libretro_fallback_when_screenscraper_misses(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "raw.githubusercontent.com", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    service = _enrichment(
        library, tmp_path, StubIGDB({}), StubScreenScraper(), http)
    game_id = _game_id(library, "Alpha Quest")
    result = service.enrich_game(game_id)
    assert result["art"]["boxart"] == "libretro"
    art = {row["kind"]: row for row in library.db.list_art(game_id)}
    expected = libretro.thumbnail_url("snes", "Alpha Quest (USA).sfc", "boxart")
    assert art["boxart"]["source_url"] == expected


def test_igdb_cover_is_the_last_boxart_resort(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "igdb.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/jpeg"}))
    ss = StubScreenScraper()
    ss.enabled = False
    service = _enrichment(
        library, tmp_path, StubIGDB({"Alpha Quest": _METADATA}), ss, http)
    result = service.enrich_game(_game_id(library, "Alpha Quest"))
    assert result["art"] == {"boxart": "igdb"}
    assert result["state"] == "enriched"


def test_failures_are_recorded_with_reasons(
    library: GamesLibrary, tmp_path: Path
) -> None:
    service = _enrichment(
        library, tmp_path,
        StubIGDB(error=HttpError("IGDB answered HTTP 503", 503)),
        StubScreenScraper(error=NetworkError("connection reset")),
        FakeHTTP(),  # libretro unrouted → 404 miss
    )
    game_id = _game_id(library, "Alpha Quest")
    result = service.enrich_game(game_id)
    assert result["state"] == "failed"
    stored = library.db.get_metadata(game_id)
    assert stored["enrichment_state"] == "failed"
    assert "igdb" in stored["enrichment_error"]
    assert "screenscraper" in stored["enrichment_error"]


def test_no_match_is_its_own_state(library: GamesLibrary, tmp_path: Path) -> None:
    service = _enrichment(
        library, tmp_path, StubIGDB({}), StubScreenScraper(), FakeHTTP())
    game_id = _game_id(library, "Alpha Quest")
    result = service.enrich_game(game_id)
    assert result["state"] == "no_match"
    stored = library.db.get_metadata(game_id)
    assert stored["enrichment_state"] == "no_match"
    assert stored["enrichment_error"] is None


def test_failed_rerun_preserves_the_earlier_good_record(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    game_id = _game_id(library, "Alpha Quest")
    good = _enrichment(
        library, tmp_path,
        StubIGDB({"Alpha Quest": _METADATA}), StubScreenScraper(by_hash=_ss_hit()),
        http,
    )
    assert good.enrich_game(game_id)["state"] == "enriched"

    broken = _enrichment(
        library, tmp_path,
        StubIGDB(error=HttpError("IGDB answered HTTP 503", 503)),
        StubScreenScraper(error=NetworkError("connection reset")),
        FakeHTTP(),
    )
    assert broken.enrich_game(game_id)["state"] == "failed"
    stored = library.db.get_metadata(game_id)
    assert stored["igdb_id"] == 1234  # the good record survived the bad run
    assert stored["name"] == "Alpha Quest"
    assert stored["enrichment_state"] == "failed"


def test_enrich_catalog_counts_and_skips_enriched(
    library: GamesLibrary, tmp_path: Path
) -> None:
    service = _enrichment(
        library, tmp_path,
        StubIGDB({"Alpha Quest": _METADATA}), StubScreenScraper(), FakeHTTP())
    first = service.enrich_catalog()
    assert first == {"attempted": 3, "enriched": 1, "no_match": 2, "failed": 0}
    second = service.enrich_catalog()
    # The enriched game is skipped; the two no-match games are retried.
    assert second == {"attempted": 2, "enriched": 0, "no_match": 2, "failed": 0}


def test_owned_vs_missing_against_an_imported_library(
    library: GamesLibrary, tmp_path: Path
) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    library.import_folder(source, tmp_path / "library")

    alpha = library.search_catalog("Alpha")
    assert len(alpha) == 1
    assert alpha[0]["owned"] is True
    assert library.game_is_owned(alpha[0]["id"]) is True

    beta = library.search_catalog("beta")  # case-insensitive
    assert len(beta) == 1
    assert beta[0]["owned"] is False
    assert library.game_is_owned(beta[0]["id"]) is False

    rom_id = library.db.roms_for_game(alpha[0]["id"])[0]["id"]
    owned = library.db.owned_file_for_rom(rom_id)
    assert owned is not None
    assert owned["path"].endswith("Alpha Quest (USA).sfc")


def test_search_catalog_shape_and_boxart_path(
    library: GamesLibrary, tmp_path: Path
) -> None:
    hits = library.search_catalog("KART")
    assert [h["name"] for h in hits] == ["Gamma Kart (Japan)"]
    assert hits[0]["system"] == "snes"
    assert hits[0]["enrichment_state"] == "pending"
    assert hits[0]["boxart_path"] is None

    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    service = _enrichment(
        library, tmp_path, StubIGDB({}),
        StubScreenScraper(by_hash={
            "screenscraper_id": 1, "name": "Gamma Kart",
            "art": {"boxart": "https://ss.example/box.png"},
        }),
        http,
    )
    service.enrich_game(hits[0]["id"])
    hits = library.search_catalog("KART")
    assert hits[0]["boxart_path"] is not None
    assert Path(hits[0]["boxart_path"]).exists()
    assert hits[0]["enrichment_state"] == "enriched"


def test_title_variants_put_the_article_back_and_try_the_colon() -> None:
    assert title_variants("Sims 2, The (USA)") == ["Sims 2, The", "The Sims 2"]
    assert title_variants(
        "Legend of Zelda, The - Ocarina of Time & Master Quest (USA, Canada)"
    ) == [
        "Legend of Zelda, The - Ocarina of Time & Master Quest",
        "The Legend of Zelda - Ocarina of Time & Master Quest",
        "The Legend of Zelda: Ocarina of Time & Master Quest",
    ]
    assert title_variants("Super Mario 64 (USA)") == ["Super Mario 64"]
    # a comma that isn't a trailing article is left alone
    assert title_variants("Hello, A Game (USA)") == ["Hello, A Game"]


def test_igdb_tries_the_article_form_when_the_dat_form_misses(
    library: GamesLibrary, tmp_path: Path
) -> None:
    calls: list[str] = []

    class Recording(StubIGDB):
        def match_game(self, title, system=None):
            calls.append(title)
            return super().match_game(title, system)

    game_id = _game_id(library, "Alpha Quest")
    with library.db.connect() as conn:
        conn.execute("UPDATE games SET name = 'Quest, The (USA)' WHERE id = ?", (game_id,))
        conn.commit()
    ss = StubScreenScraper()
    ss.enabled = False
    service = _enrichment(
        library, tmp_path, Recording({"The Quest": _METADATA}), ss, FakeHTTP())
    result = service.enrich_game(game_id)
    assert calls == ["Quest, The", "The Quest"]
    assert result["metadata"] is True
    assert library.db.get_metadata(game_id)["igdb_id"] == 1234


def test_stored_igdb_cover_fills_boxart_when_the_match_misses(
    library: GamesLibrary, tmp_path: Path
) -> None:
    # a request or download already carried the game's IGDB cover; the DAT
    # name matching nothing must not leave the card blank
    http = FakeHTTP()
    http.add("GET", "igdb.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/jpeg"}))
    game_id = _game_id(library, "Alpha Quest")
    library.db.upsert_metadata(game_id, {"cover_url": "https://igdb.example/stored.jpg"})
    ss = StubScreenScraper()
    ss.enabled = False
    service = _enrichment(library, tmp_path, StubIGDB({}), ss, http)
    result = service.enrich_game(game_id)
    assert result["art"] == {"boxart": "igdb"}
    assert result["state"] == "enriched"
    art = library.db.art_for(game_id, "boxart")
    assert art["source_url"] == "https://igdb.example/stored.jpg"


def test_libretro_names_follow_the_pack_rules() -> None:
    urls = libretro.thumbnail_urls(
        "gc", "Legend of Zelda, The - Ocarina of Time & Master Quest (USA, Canada).iso", "boxart"
    )
    assert len(urls) == 2
    assert "Nintendo_-_GameCube/master/Named_Boxarts/" in urls[0]
    # & is filed as _ in the packs
    assert "Ocarina%20of%20Time%20_%20Master%20Quest%20%28USA%2C%20Canada%29.png" in urls[0]
    # a multi-region release falls back to its first region
    assert urls[1].endswith("Master%20Quest%20%28USA%29.png")
    assert libretro.thumbnail_urls("ps2", "Sims 2, The (USA).iso", "boxart") == [
        libretro.thumbnail_url("ps2", "Sims 2, The (USA).iso", "boxart")
    ]
    assert libretro.thumbnail_urls("nosuch", "Game (USA).bin", "boxart") == []
