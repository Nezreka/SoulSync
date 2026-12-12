"""Games library service — the entry point the rest of SoulSync calls.

Wraps the catalog database and the identity machinery (DAT ingestion,
hash scanning, import/organize) behind one object, the way the other
sides expose their libraries. P0 surface: ingest a DAT, scan a folder,
import a folder. P1a adds the catalog-enrichment surface: setup state,
IGDB/ScreenScraper enrichment, and catalog search. P1b adds the read
models the manager UI consumes (dashboard, library pages, game detail)
and the settings-driven import runner; the Flask routes in api/games
are thin adapters over this layer.
"""

from __future__ import annotations

from pathlib import Path

from core.games import dat as dat_module
from core.games.artcache import default_art_cache_dir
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
        """True when the game's full rom set is filed in the library."""
        return self.db.game_is_owned(game_id)

    # ── read models for the manager UI (P1b) ────────────────────────────
    @property
    def art_cache_dir(self) -> Path:
        """The directory the art cache writes to (routes serve from it)."""
        if self._art_cache_dir is not None:
            return Path(self._art_cache_dir)
        return default_art_cache_dir()

    def dashboard(self) -> dict:
        """Per-system catalog/owned/completeness + recent imports.

        Completeness counts fully-owned games only (Boulder's owned
        rule); partially filed games are reported as their own count,
        never folded into owned.
        """
        systems = []
        totals = {"games": 0, "owned_games": 0, "partial_games": 0, "roms": 0}
        for system in self.db.list_systems():
            counts = self.db.catalog_counts(system["id"])
            stats = self.db.system_stats(system["id"])
            games = stats["games"]
            systems.append({
                "code": system["code"],
                "name": system["name"],
                "dat_source": system["dat_source"],
                "games": games,
                "roms": counts["roms"],
                "owned_games": stats["owned_games"],
                "partial_games": stats["partial_games"],
                "completeness": round(stats["owned_games"] / games, 4) if games else 0.0,
            })
            totals["games"] += games
            totals["roms"] += counts["roms"]
            totals["owned_games"] += stats["owned_games"]
            totals["partial_games"] += stats["partial_games"]
        totals["completeness"] = (
            round(totals["owned_games"] / totals["games"], 4) if totals["games"] else 0.0
        )
        return {
            "systems": systems,
            "totals": totals,
            "recently_imported": self.db.recent_imports(limit=20),
        }

    def library_page(
        self,
        query: str = "",
        system: str | None = None,
        *,
        owned: bool | None = None,
        page: int = 1,
        per_page: int = 48,
    ) -> dict:
        """One page of the library grid, with boxart paths resolved.

        Same row shape as search_catalog, paged: ``items`` plus the
        total match count and page math the grid renders from.
        """
        system_id = None
        if system is not None:
            system_id = self.db.system_id_for_code(system)
            if system_id is None:
                return {"items": [], "total": 0, "page": page, "per_page": per_page, "pages": 0}
        page = max(1, int(page))
        per_page = max(1, min(200, int(per_page)))
        total = self.db.count_search_games(query, system_id=system_id, owned=owned)
        items = self.db.search_games(
            query,
            system_id=system_id,
            limit=per_page,
            offset=(page - 1) * per_page,
            owned=owned,
        )
        for item in items:
            boxart = self.db.art_for(item["id"], "boxart")
            item["boxart_path"] = boxart["local_path"] if boxart else None
        pages = (total + per_page - 1) // per_page if total else 0
        return {
            "items": items,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": pages,
        }

    def game_detail(self, game_id: int) -> dict | None:
        """Everything the detail page shows for one catalog game.

        The catalog entry, its layer-2 metadata, its recorded art, and
        its roms each with owned status — owned follows the full-set
        rule, with roms_owned/roms_total carrying partial progress.
        None when the game does not exist.
        """
        game = self.db.get_game(game_id)
        if game is None:
            return None
        roms = []
        roms_owned = 0
        for rom in self.db.roms_for_game(game_id):
            owned_file = self.db.owned_file_for_rom(rom["id"])
            if owned_file is not None:
                roms_owned += 1
            roms.append({**rom, "owned": owned_file is not None, "owned_file": owned_file})
        roms_total = len(roms)
        metadata = self.db.get_metadata(game_id)
        return {
            **game,
            "owned": roms_total > 0 and roms_owned == roms_total,
            "roms_owned": roms_owned,
            "roms_total": roms_total,
            "enrichment_state": (metadata or {}).get("enrichment_state", "pending"),
            "metadata": metadata,
            "art": self.db.list_art(game_id),
            "roms": roms,
        }

    def run_import(self, source_folder: str | Path, system: str = "snes") -> dict:
        """Import a folder into the settings' library folder, as a dict.

        The JSON-ready form of the import report the routes return.
        Raises ValueError when no library folder is configured or the
        source folder is not a directory.
        """
        library_root = self.settings.library_folder
        if not library_root:
            raise ValueError("no games library folder is configured")
        source = Path(source_folder)
        if not source.is_dir():
            raise ValueError(f"import folder is not a directory: {source_folder}")
        report = import_folder(self.db, source, library_root, system)

        def skipped_entry(result: ScanResult) -> dict:
            return {
                "source": str(result.path),
                "entry": result.entry_name,
                "status": result.status,
                "reason": result.reason,
            }

        return {
            "system": system,
            "library_folder": library_root,
            "imported": [
                {"source": str(src), "filed_as": str(dest)} for src, dest in report.imported
            ],
            "already_present": [str(dest) for dest in report.already_present],
            "skipped": [skipped_entry(result) for result in report.skipped],
            "failed": [
                {**skipped_entry(result), "error": error} for result, error in report.failed
            ],
            "counts": {
                "imported": len(report.imported),
                "already_present": len(report.already_present),
                "skipped": len(report.skipped),
                "failed": len(report.failed),
            },
        }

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
