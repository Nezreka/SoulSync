"""Games library service — the entry point the rest of SoulSync calls.

Wraps the catalog database and the identity machinery (DAT ingestion,
hash scanning, import/organize) behind one object, the way the other
sides expose their libraries. P0 surface is deliberately small: ingest
a DAT, scan a folder, import a folder. Settings wiring and routes are
later phases; callers pass folders explicitly until then.
"""

from __future__ import annotations

from pathlib import Path

from core.games import dat as dat_module
from core.games.importer import ImportReport, import_folder
from core.games.scanner import ScanResult, scan_folder
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_service")


class GamesLibrary:
    """The games pillar's identity layer (docs/design-games.md §11 P0)."""

    def __init__(self, database_path: str | None = None):
        self.db = GamesDatabase(database_path)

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
