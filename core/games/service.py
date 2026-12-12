"""Games library service — the entry point the rest of SoulSync calls.

Wraps the catalog database and the identity machinery (DAT ingestion,
hash scanning, import/organize) behind one object, the way the other
sides expose their libraries. P0 surface: ingest a DAT, scan a folder,
import a folder. P1a adds the catalog-enrichment surface: setup state,
IGDB/ScreenScraper enrichment, and catalog search. Routes are a later
phase; callers pass folders explicitly until then.
"""

from __future__ import annotations

from pathlib import Path

from core.games import dat as dat_module
from core.games.enrichment import GamesEnrichment
from core.games.importer import ImportReport, import_folder
from core.games.scanner import ScanResult, scan_folder
from core.games.settings import GamesSettings
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_service")


class GamesLibrary:
    """The games pillar's service layer (docs/design-games.md §11)."""

    def __init__(
        self,
        database_path: str | None = None,
        *,
        art_cache_dir: str | Path | None = None,
        http=None,
    ):
        self.db = GamesDatabase(database_path)
        self._art_cache_dir = art_cache_dir
        self._http = http
        self._enrichment: GamesEnrichment | None = None

    # ── credentials / setup ─────────────────────────────────────────────
    @property
    def settings(self) -> GamesSettings:
        return GamesSettings(self.db)

    def setup_state(self) -> dict:
        """The finish-setup verdict (required IGDB + ScreenScraper setup)."""
        return self.settings.setup_state()

    # ── enrichment (P1a) ────────────────────────────────────────────────
    @property
    def enrichment(self) -> GamesEnrichment:
        """The enrichment service, built lazily (clients + art cache)."""
        if self._enrichment is None:
            self._enrichment = GamesEnrichment(
                self.db,
                self.settings,
                art_cache_dir=self._art_cache_dir,
                http=self._http,
            )
        return self._enrichment

    def enrich_game(self, game_id: int) -> dict:
        """One enrichment attempt for a catalog game (metadata + art)."""
        return self.enrichment.enrich_game(game_id)

    def enrich_catalog(self, system: str | None = None, *, force: bool = False) -> dict:
        """Enrichment attempts across the catalog; returns state counts."""
        return self.enrichment.enrich_catalog(system, force=force)

    def game_metadata(self, game_id: int) -> dict | None:
        """A game's layer-2 metadata record, or None if never attempted."""
        return self.db.get_metadata(game_id)

    def game_art(self, game_id: int) -> list[dict]:
        """A game's recorded art (kind → cached local file + source)."""
        return self.db.list_art(game_id)

    # ── catalog search (P1a) ────────────────────────────────────────────
    def search_catalog(self, query: str, system: str | None = None) -> list[dict]:
        """Catalog games matching a name search, owned/missing included.

        Each hit: the catalog game (name, region, revision, system), an
        ``owned`` flag, its enrichment state, and its cached boxart path
        when art has landed — the shape the library/search UI consumes.
        """
        system_id = None
        if system is not None:
            system_id = self.db.system_id_for_code(system)
            if system_id is None:
                return []
        hits = self.db.search_games(query, system_id=system_id)
        for hit in hits:
            boxart = self.db.art_for(hit["id"], "boxart")
            hit["boxart_path"] = boxart["local_path"] if boxart else None
        return hits

    def game_is_owned(self, game_id: int) -> bool:
        """True when a verified copy of the game is filed in the library."""
        return self.db.game_is_owned(game_id)

    def ingest_dat(self, dat_path: str | Path, system: str | None = None) -> dict:
        """Parse a DAT file and replace that system's catalog with it.

        The system is derived from the DAT header unless ``system``
        overrides it. Returns the stored counts plus the system code.
        """
        parsed = dat_module.parse_dat(dat_path)
        code = system or parsed.system_code
        system_id = self.db.upsert_system(code, parsed.system_name)
        games = [
            {
                "name": game.name,
                "region": game.region,
                "revision": game.revision,
                "roms": [
                    {
                        "name": rom.name,
                        "size": rom.size,
                        "crc32": rom.crc32,
                        "md5": rom.md5,
                        "sha1": rom.sha1,
                    }
                    for rom in game.roms
                ],
            }
            for game in parsed.games
        ]
        game_count, rom_count = self.db.replace_system_catalog(system_id, games)
        logger.info(
            "Ingested DAT %s as %s: %d games, %d roms", dat_path, code, game_count, rom_count,
        )
        return {"system": code, "games": game_count, "roms": rom_count}

    def scan(self, folder: str | Path, system: str = "snes") -> list[ScanResult]:
        """Identify/classify every ROM file under a folder."""
        return scan_folder(self.db, folder, system)

    def import_folder(
        self, source_folder: str | Path, library_root: str | Path, system: str = "snes"
    ) -> ImportReport:
        """File every verified dump from a folder into the library."""
        return import_folder(self.db, source_folder, library_root, system)

    def catalog_counts(self, system: str = "snes") -> dict:
        """Known-universe size for a system (games/roms in the catalog)."""
        system_id = self.db.system_id_for_code(system)
        if system_id is None:
            return {"games": 0, "roms": 0}
        return self.db.catalog_counts(system_id)
