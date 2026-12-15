"""Regression tests for the P1a hostile-review fixes.

Each test pins one review finding: credential scrubbing (H1), IGDB
platform-aware matching (H2) and platform-scoped multiplayer fields
(M1), merge-not-clobber re-runs (M2), upsert + per-game isolation
(M3), art-cache tmp collisions and OSError surfacing (M4), call-time
credentials (M5), the ScreenScraper capability skip (L1), sniffed art
types (L3), schema-version monotonicity (L4), and the importer's
already-present verification (L7).
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from core.games import settings as settings_module
from core.games.artcache import ArtFetchError, GamesArtCache
from core.games.enrichment import GamesEnrichment
from core.games.errors import NetworkError
from core.games.igdb import IGDBClient
from core.games.screenscraper import ScreenScraperClient
from core.games.service import GamesLibrary
from database import games_database as games_db_module
from database.games_database import GamesDatabase
from tests.games.conftest import make_rom_bytes, rom_bytes_for
from tests.games.fake_http import PNG_BYTES, FakeHTTP, FakeResponse
from tests.games.test_games_igdb import FakeClock, _raw_game, _wired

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
    def __init__(self, matches=None, error=None):
        self.enabled = True
        self._matches = matches or {}
        self._error = error

    def match_game(self, title, system=None):
        if self._error is not None:
            raise self._error
        return self._matches.get(title)


class StubScreenScraper:
    def __init__(self, by_hash=None, by_name=None):
        self.enabled = True
        self._by_hash = by_hash
        self._by_name = by_name

    @staticmethod
    def supports_system(system):
        return True

    def lookup_by_hash(self, system, **kwargs):
        return self._by_hash

    def lookup_by_name(self, system, rom_name, region=None):
        return self._by_name


def _game_id(lib: GamesLibrary, name: str) -> int:
    return lib.db.search_games(name)[0]["id"]


def _enrichment(lib, tmp_path, igdb, screenscraper, http=None) -> GamesEnrichment:
    return GamesEnrichment(
        lib.db,
        lib.settings,
        igdb=igdb,
        screenscraper=screenscraper,
        art_cache=GamesArtCache(tmp_path / "art", http=http or FakeHTTP()),
    )


# ── H1: credentials never reach an error string, result, or DB row ──

_CREDENTIALED_URL = (
    "/api2/jeuInfos.php?softname=SoulSync&output=json&ssid=someuser"
    "&sspassword=somepass&devid=dev42&devpassword=devpass&systemeid=4"
)


class _RaisingHTTP:
    def request(self, method, url, **kwargs):
        raise ConnectionError(
            f"HTTPSConnectionPool: Max retries exceeded with url: {_CREDENTIALED_URL}"
        )


def _raising_ss_client() -> ScreenScraperClient:
    return ScreenScraperClient(
        "someuser", "somepass", dev_id="dev42", dev_password="devpass",
        http=_RaisingHTTP(), sleeper=lambda seconds: None, min_interval=0,
    )


def test_screenscraper_transport_error_never_carries_credentials() -> None:
    with pytest.raises(NetworkError) as caught:
        _raising_ss_client().lookup_by_hash("snes", md5="a" * 32)
    message = str(caught.value)
    assert "somepass" not in message
    assert "devpass" not in message
    assert "sspassword" not in message  # the query string went wholesale


def test_enrichment_persists_no_credentials_from_a_transport_failure(
    library: GamesLibrary, tmp_path: Path
) -> None:
    service = _enrichment(library, tmp_path, StubIGDB({}), _raising_ss_client())
    game_id = _game_id(library, "Alpha Quest")
    result = service.enrich_game(game_id)
    assert result["state"] == "failed"
    stored = library.db.get_metadata(game_id)
    surfaces = " ".join(result["errors"]) + " " + (stored["enrichment_error"] or "")
    assert "somepass" not in surfaces
    assert "devpass" not in surfaces
    assert "screenscraper" in surfaces  # the failure itself is still recorded


# ── H2 + M1: platform-aware IGDB matching and multiplayer fields ────

def _igdb_client(games: list[dict]) -> IGDBClient:
    http, clock = FakeHTTP(), FakeClock()
    _wired(http, FakeResponse(200, json_data=games))
    return IGDBClient(
        "cid", "sekret", http=http, clock=clock, sleeper=clock.sleep, min_interval=0
    )


def test_match_prefers_the_catalog_platform_over_igdb_rank() -> None:
    genesis = _raw_game(id=201, name="Aladdin", slug="aladdin",
                        platforms=[29], alternative_names=[])
    snes = _raw_game(id=202, name="Aladdin", slug="aladdin",
                     platforms=[19], alternative_names=[])
    client = _igdb_client([genesis, snes])  # Genesis ranked first by IGDB
    assert client.match_game("Aladdin", system="snes")["igdb_id"] == 202
    # No system (or an unmapped one) keeps the plain name-only behavior.
    assert client.match_game("Aladdin")["igdb_id"] == 201
    assert client.match_game("Aladdin", system="gamecube")["igdb_id"] == 201


def test_multiplayer_fields_scope_to_the_catalog_platform() -> None:
    raw = _raw_game(platforms=[19, 29], multiplayer_modes=[
        {"platform": 29, "offlinemax": 4, "offlinecoop": True, "splitscreen": True},
        {"platform": 19, "offlinemax": 2},
    ])
    match = _igdb_client([raw]).match_game("Alpha Quest", system="snes")
    assert match["max_players_offline"] == 2  # the SNES mode, not Genesis' 4
    assert match["coop"] is False
    assert match["splitscreen"] is False


def test_online_only_coop_does_not_set_the_local_coop_flag() -> None:
    raw = _raw_game(multiplayer_modes=[{"onlinemax": 4, "onlinecoop": True}])
    (game,) = _igdb_client([raw]).search_games("Alpha Quest")
    assert game["coop"] is False
    assert game["max_players_online"] == 4


def test_modes_without_platform_attribution_fall_back_to_all_modes() -> None:
    raw = _raw_game(multiplayer_modes=[{"offlinemax": 3, "offlinecoop": True}])
    match = _igdb_client([raw]).match_game("Alpha Quest", system="snes")
    assert match["max_players_offline"] == 3
    assert match["coop"] is True


# ── M2: re-runs merge, never clobber or downgrade ────────────────────

def test_upsert_metadata_merges_instead_of_blanking(
    library: GamesLibrary,
) -> None:
    game_id = _game_id(library, "Alpha Quest")
    db = library.db
    db.upsert_metadata(game_id, {
        "name": "Alpha Quest", "summary": "Rich summary",
        "developer": "Dev House", "rating": 87.5,
        "enrichment_state": "enriched",
    })
    # A sparse re-match produces Nones for what it did not find.
    db.upsert_metadata(game_id, {
        "name": "Alpha Quest", "summary": None, "developer": None,
        "rating": None, "enrichment_state": "enriched",
    })
    stored = db.get_metadata(game_id)
    assert stored["summary"] == "Rich summary"
    assert stored["developer"] == "Dev House"
    assert stored["rating"] == 87.5
    # A non-empty value still overwrites, and bookkeeping always moves
    # (including an error being cleared back to None).
    db.upsert_metadata(game_id, {"summary": "New summary",
                                 "enrichment_error": "boom",
                                 "enrichment_state": "failed"})
    db.upsert_metadata(game_id, {"enrichment_error": None,
                                 "enrichment_state": "enriched"})
    stored = db.get_metadata(game_id)
    assert stored["summary"] == "New summary"
    assert stored["enrichment_error"] is None
    assert stored["enrichment_state"] == "enriched"


def test_rerun_never_downgrades_art_source(
    library: GamesLibrary, tmp_path: Path
) -> None:
    http = FakeHTTP()
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    http.add("GET", "raw.githubusercontent.com", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    game_id = _game_id(library, "Alpha Quest")
    hit = {"screenscraper_id": 1, "name": "Alpha Quest",
           "art": {"boxart": "https://ss.example/box.png"}}
    first = _enrichment(library, tmp_path, StubIGDB({}),
                        StubScreenScraper(by_hash=hit), http)
    assert first.enrich_game(game_id)["art"]["boxart"] == "screenscraper"

    # Second run: ScreenScraper misses, libretro has the boxart. The
    # record must stay with the higher-priority source.
    second = _enrichment(library, tmp_path, StubIGDB({}),
                         StubScreenScraper(), http)
    result = second.enrich_game(game_id)
    assert result["art"]["boxart"] == "screenscraper"
    art = {row["kind"]: row for row in library.db.list_art(game_id)}
    assert art["boxart"]["source"] == "screenscraper"
    assert art["boxart"]["source_url"] == "https://ss.example/box.png"


def test_enriched_at_stamps_only_on_an_enriching_run(
    library: GamesLibrary, tmp_path: Path
) -> None:
    game_id = _game_id(library, "Alpha Quest")
    failing = _enrichment(
        library, tmp_path,
        StubIGDB(error=NetworkError("down")), StubScreenScraper())
    assert failing.enrich_game(game_id)["state"] == "failed"
    assert library.db.get_metadata(game_id)["enriched_at"] is None

    good = _enrichment(library, tmp_path,
                       StubIGDB({"Alpha Quest": _METADATA}), StubScreenScraper())
    assert good.enrich_game(game_id)["state"] == "enriched"
    stamp = library.db.get_metadata(game_id)["enriched_at"]
    assert stamp is not None

    assert failing.enrich_game(game_id)["state"] == "failed"
    # The failed re-run did not restamp enriched_at.
    assert library.db.get_metadata(game_id)["enriched_at"] == stamp


# ── M3: one game's outright failure never aborts the catalog run ─────

class _ExplodingIGDB(StubIGDB):
    def match_game(self, title, system=None):
        if title == "Beta Saga":
            raise RuntimeError("blew up in a way nobody typed")
        return self._matches.get(title)


def test_enrich_catalog_isolates_an_outright_failure(
    library: GamesLibrary, tmp_path: Path
) -> None:
    service = _enrichment(
        library, tmp_path,
        _ExplodingIGDB({"Alpha Quest": _METADATA}), StubScreenScraper())
    summary = service.enrich_catalog()
    assert summary == {"attempted": 3, "enriched": 1, "no_match": 1, "failed": 1}
    beta = library.db.get_metadata(_game_id(library, "Beta Saga"))
    assert beta["enrichment_state"] == "failed"
    assert "blew up" in beta["enrichment_error"]


# ── M4: art cache tmp collisions + OSError surfacing ─────────────────

def test_concurrent_fetches_of_one_url_do_not_collide(tmp_path: Path) -> None:
    barrier = threading.Barrier(2)

    class SlowResponse(FakeResponse):
        def iter_content(self, chunk_size: int = 65536):
            barrier.wait(timeout=10)  # both fetches mid-stream together
            yield from super().iter_content(chunk_size)

    http = FakeHTTP()
    http.add("GET", "img.example", SlowResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    cache = GamesArtCache(tmp_path / "art", http=http)
    results: dict[int, object] = {}

    def fetch(slot: int) -> None:
        try:
            results[slot] = cache.fetch("https://img.example/box.png")
        except Exception as error:  # collected, asserted below
            results[slot] = error

    threads = [threading.Thread(target=fetch, args=(slot,)) for slot in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert results[0] == results[1]
    assert isinstance(results[0], Path)
    assert results[0].read_bytes() == PNG_BYTES
    assert list((tmp_path / "art").rglob("*.tmp")) == []


def test_replace_failure_surfaces_as_art_fetch_error(
    tmp_path: Path, monkeypatch
) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    cache = GamesArtCache(tmp_path / "art", http=http)

    def boom(src, dst):
        raise OSError("read-only filesystem")

    monkeypatch.setattr("os.replace", boom)
    with pytest.raises(ArtFetchError):
        cache.fetch("https://img.example/box.png")


# ── M5: credentials are read at call time ────────────────────────────

def test_credentials_saved_after_build_take_effect_without_restart(
    tmp_path: Path, dat_path: Path
) -> None:
    http = FakeHTTP()
    http.add("POST", "id.twitch.tv", FakeResponse(
        200, json_data={"access_token": "tok1", "expires_in": 3600}))
    http.add("POST", "api.igdb.com",
             FakeResponse(200, json_data=[_raw_game()]))
    http.add("GET", "screenscraper.fr", FakeResponse(200, json_data={
        "response": {"jeu": {
            "id": 12345,
            "noms": [{"region": "us", "text": "Alpha Quest"}],
            "medias": [{"type": "box-2D", "region": "us",
                        "url": "https://ss.example/box.png"}],
        }},
    }))
    http.add("GET", "ss.example", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/png"}))
    lib = GamesLibrary(
        str(tmp_path / "games_library.db"),
        art_cache_dir=tmp_path / "art", http=http,
    )
    lib.ingest_dat(dat_path)
    game_id = _game_id(lib, "Alpha Quest")

    first = lib.enrich_game(game_id)  # builds + caches the service
    assert first["state"] == "no_match"
    assert any("not configured" in note for note in first["notes"])

    lib.db.set_setting(settings_module.KEY_IGDB_CLIENT_ID, "cid")
    lib.db.set_setting(settings_module.KEY_IGDB_CLIENT_SECRET, "sekret")
    lib.db.set_setting(settings_module.KEY_SS_USER, "someuser")
    lib.db.set_setting(settings_module.KEY_SS_PASSWORD, "somepass")

    second = lib.enrich_game(game_id)  # same process, same objects
    assert second["state"] == "enriched"
    assert second["metadata"] is True
    assert second["art"].get("boxart") == "screenscraper"


# ── L1: an unmapped ScreenScraper system is a skip, not an error ────

def test_unmapped_screenscraper_system_is_a_skip_not_an_error(
    library: GamesLibrary, tmp_path: Path
) -> None:
    db = library.db
    system_id = db.upsert_system("gamecube", "Nintendo GameCube")
    db.replace_system_catalog(system_id, [{
        "name": "Cube Game (USA)", "region": "USA", "revision": None,
        "roms": [{"name": "Cube Game (USA).iso", "size": 100,
                  "crc32": "a" * 8, "md5": "b" * 32, "sha1": "c" * 40}],
    }])
    game_id = db.search_games("Cube")[0]["id"]
    configured_ss = ScreenScraperClient(
        "someuser", "somepass", http=FakeHTTP(), min_interval=0)
    service = _enrichment(library, tmp_path, StubIGDB({}), configured_ss)
    result = service.enrich_game(game_id)
    assert result["state"] == "no_match"
    assert result["errors"] == []
    assert any("no system mapping" in note for note in result["notes"])
    assert db.get_metadata(game_id)["enrichment_error"] is None


# ── L3: the sniff decides, not the Content-Type ──────────────────────

def test_ftyp_body_is_not_an_image(tmp_path: Path) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example", FakeResponse(
        200, content=b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64,
        headers={"Content-Type": "image/avif"}))
    cache = GamesArtCache(tmp_path / "art", http=http)
    assert cache.fetch("https://img.example/box.avif") is None
    assert list((tmp_path / "art").rglob("*.*")) == []


def test_extension_comes_from_magic_bytes_not_content_type(
    tmp_path: Path,
) -> None:
    http = FakeHTTP()
    http.add("GET", "img.example/png", FakeResponse(
        200, content=PNG_BYTES, headers={"Content-Type": "image/jpeg"}))
    http.add("GET", "img.example/jpg", FakeResponse(
        200, content=b"\xff\xd8\xff\xe0" + b"\x00" * 64,
        headers={"Content-Type": "image/png"}))
    cache = GamesArtCache(tmp_path / "art", http=http)
    assert cache.fetch("https://img.example/png").suffix == ".png"
    assert cache.fetch("https://img.example/jpg").suffix == ".jpg"


# ── L4: init never stamps a lower schema version ─────────────────────

def _user_version(path: Path) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def test_init_never_stamps_a_lower_schema_version(tmp_path: Path) -> None:
    path = tmp_path / "games_library.db"
    GamesDatabase(str(path))
    assert _user_version(path) == games_db_module.SCHEMA_VERSION

    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA user_version = 99")  # a newer DB than this code
    conn.commit()
    conn.close()
    games_db_module._initialized_paths.discard(str(path.resolve()))
    GamesDatabase(str(path))  # older code opens it: version must survive
    assert _user_version(path) == 99


# ── L7: already-present means the COPY verifies ──────────────────────

def test_wrong_bytes_at_the_canonical_path_are_not_recorded_owned(
    library: GamesLibrary, tmp_path: Path
) -> None:
    source = tmp_path / "loose"
    source.mkdir()
    (source / "one.sfc").write_bytes(rom_bytes_for("Alpha Quest (USA)"))
    library_root = tmp_path / "library"
    library_root.mkdir()
    wrong = make_rom_bytes(42, 65536)
    dest = library_root / "Alpha Quest (USA).sfc"
    dest.write_bytes(wrong)  # right name, wrong bytes, placed by hand

    report = library.import_folder(source, library_root)
    assert report.imported == []
    assert report.already_present == []
    assert len(report.failed) == 1
    assert "does not match the verified hashes" in report.failed[0][1]
    assert dest.read_bytes() == wrong  # untouched, per the P0 rule

    game_id = _game_id(library, "Alpha Quest")
    assert library.game_is_owned(game_id) is False
    rom_id = library.db.roms_for_game(game_id)[0]["id"]
    assert library.db.owned_file_for_rom(rom_id) is None
