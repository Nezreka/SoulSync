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

import json
import re
import threading
import time
from pathlib import Path
from collections.abc import Callable
from typing import Any

from core.games import dat as dat_module
from core.games.acquisition import GamesAcquisition
from core.games.bios import full_bios_checklist, organize_bios_folder, upload_user_bios_files
from core.games.clients import all_client_capabilities, capabilities_for
from core.games.cores import GamesCoreManager
from core.games.enrichment import GamesEnrichment
from core.games.importer import ImportReport, import_folder
from core.games.lrps2_spike import run_lrps2_spike
from core.games.saves import GamesSaveManager
from core.games.scanner import ScanResult, scan_folder
from core.games.sessions import GamesSessionManager
from core.games.settings import GamesSettings
from core.games.systems import dat_source_for
from core.games.tools import (
    audit_library,
    chdman_status,
    compute_1g1r,
    convert_game_to_chd,
    find_duplicates,
    install_chdman,
    migrate_frontend_library,
)
from core.games.watchlist import GamesWatchlist
from database.games_database import GamesDatabase
from utils.logging_config import get_logger

logger = get_logger("games_service")
_DAT_SYNC_LOCK = threading.Lock()


def _catalog_pick_rank(row: dict, preferred_system: str | None, region_prefs: list[str]) -> tuple:
    """lower is the better pick among one title's catalog entries"""
    system_miss = 0 if (preferred_system and str(row.get("system") or "").lower() == preferred_system.lower()) else 1
    region = str(row.get("region") or "").lower()
    names_regions = [r.strip() for r in region.replace(",", " ").split()] if region else []
    region_rank = min(
        (region_prefs.index(r) for r in names_regions if r in region_prefs),
        default=len(region_prefs) + (0 if "world" in names_regions else 1),
    )
    name = str(row.get("name") or "")
    tagged = 1 if row.get("revision") or re.search(
        r"\((?:Rev|Beta|Proto|Demo|Sample|Kiosk|LodgeNet|Virtual Console|Aftermarket)\b", name, re.IGNORECASE
    ) else 0
    return (system_miss, region_rank, tagged, len(name), int(row.get("game_id") or 0))


def _dat_stem_matches(stem: str, wanted: set[str]) -> bool:
    """a catalog file's name is this console's: exactly, or the name plus a
    dated suffix ("Nintendo - Game Boy (20240101-000000)"). never a longer
    name that only starts the same: gb took gba.dat, and every Game Boy game
    was checked against the GBA catalog"""
    stem = stem.lower()
    for name in wanted:
        if stem == name:
            return True
        if stem.startswith(name):
            rest = stem[len(name):]
            if rest[:1] in {" ", "(", "_", "-", "."} and not rest.lstrip(" _-.")[:1].isalpha():
                return True
    return False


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
        self._acquisition: GamesAcquisition | None = None
        self._watchlist: GamesWatchlist | None = None
        self._cores: GamesCoreManager | None = None
        self._saves: GamesSaveManager | None = None
        self._sessions: GamesSessionManager | None = None
        self._making_sessions = threading.Lock()
        self._remote_hosts = None
        self._file_candidate_cache: dict[str, dict] = {}
        self._download_meta_attempted: set[int] = set()
        self._auto_enrich_queued: set[int] = set()
        self._art_looked_for: dict[int, float] = {}

    # ── credentials / setup ─────────────────────────────────────────────
    @property
    def settings(self) -> GamesSettings:
        return GamesSettings(self.db)

    @property
    def remote_hosts(self):
        """PC/Steam (Moonlight/Sunshine) and PS5/PS4 (Chiaki) remote host manager."""
        if self._remote_hosts is None:
            from core.games.remote_hosts import RemoteHostManager

            self._remote_hosts = RemoteHostManager(self.db, self.settings)
        return self._remote_hosts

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

    def enrich_catalog(
        self, system: str | None = None, *, force: bool = False,
        only_missing: bool = False, game_ids: list[int] | None = None,
    ) -> dict:
        """Enrichment attempts across the catalog; returns state counts.
        ``only_missing`` asks online only for what each record lacks (#2778)."""
        extra: dict = {}
        if only_missing:
            extra["only_missing"] = True
        if game_ids is not None:
            extra["game_ids"] = game_ids
        return self.enrichment.enrich_catalog(system, force=force, **extra)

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
        wish_map = self.db.wishlist_map_for_games([hit["id"] for hit in hits])
        art = self.db.card_art(hit["id"] for hit in hits)
        for hit in hits:
            hit["boxart_path"] = art.get(hit["id"], {}).get("boxart")
            wish = wish_map.get(hit["id"])
            hit["wishlisted"] = wish is not None
            hit["wishlist_id"] = wish["wishlist_id"] if wish else None
            hit["wishlist_status"] = wish["status"] if wish else None
        return hits

    def _hydrate_igdb_hits(self, raw_hits: list[dict], *, preferred_system: str | None = None) -> list[dict]:
        """Cross-reference raw IGDB hits against the local DAT catalog & wishlist."""
        from core.games.igdb import PLATFORM_ID_TO_SYSTEM, PLATFORM_LABELS

        igdb_ids = [int(h["igdb_id"]) for h in raw_hits if h.get("igdb_id") is not None]
        local_by_igdb: dict[int, dict] = {}
        if igdb_ids:
            placeholders = ", ".join("?" for _ in igdb_ids)
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT m.igdb_id, g.id AS game_id, COALESCE(g.disc_set, g.name) AS name, g.region, "
                    "g.revision, s.code AS system "
                    "FROM game_metadata m "
                    "JOIN games g ON g.id = m.game_id "
                    "JOIN game_systems s ON s.id = g.system_id "
                    f"WHERE m.igdb_id IN ({placeholders})",
                    igdb_ids,
                ).fetchall()
            # one title has an entry per region and revision: the one a pick
            # means is the preferred system's, then the preferred region's, then
            # the plain release (no revision, no kiosk/LodgeNet/demo tags).
            # taking the first row wishlisted "Super Mario 64 (Europe)" and then
            # refused the USA file as "a different game"
            best: dict[int, tuple] = {}
            prefs = [p.lower() for p in (self.settings.region_preference_list or [])]
            for row in rows:
                iid = int(row["igdb_id"])
                rank = _catalog_pick_rank(dict(row), preferred_system, prefs)
                if iid not in best or rank < best[iid][0]:
                    best[iid] = (rank, row)
            for iid, (_, row) in best.items():
                local_by_igdb[iid] = {
                    "game_id": int(row["game_id"]),
                    "name": row["name"],
                    "system": row["system"],
                }

        matched_ids = [v["game_id"] for v in local_by_igdb.values()]
        wish_map = self.db.wishlist_map_for_games(matched_ids) if matched_ids else {}
        progress = self.db.catalog_match_progress(matched_ids)
        pending = []

        out: list[dict] = []
        for hit in raw_hits:
            iid = hit.get("igdb_id")
            if iid is None or not hit.get("name"):
                continue
            retro_systems: list[dict] = []
            seen_sys: set[str] = set()
            for pid in hit.get("platforms") or []:
                code = PLATFORM_ID_TO_SYSTEM.get(pid)
                if code and code not in seen_sys:
                    seen_sys.add(code)
                    retro_systems.append({"code": code, "label": PLATFORM_LABELS.get(code, code.upper())})

            local = local_by_igdb.get(int(iid))
            catalog_game_id = local["game_id"] if local else None
            owned = False
            roms_owned = 0
            roms_total = 0
            match = progress.get(catalog_game_id)
            if match:
                roms_total = match["roms_total"]
                roms_owned = match["roms_owned"]
                owned = roms_total > 0 and roms_owned >= roms_total
                if owned and match["enrichment_state"] in (None, "", "pending"):
                    pending.append(match["first_id"])
            wish = wish_map.get(catalog_game_id) if catalog_game_id is not None else None

            out.append({
                "igdb_id": int(iid),
                "name": hit["name"],
                "slug": hit.get("slug"),
                "summary": hit.get("summary"),
                "genres": hit.get("genres") or [],
                "release_date": hit.get("release_date"),
                "developer": hit.get("developer"),
                "publisher": hit.get("publisher"),
                "rating": round(float(hit["rating"]), 1) if hit.get("rating") is not None else None,
                "age_rating": hit.get("age_rating"),
                "max_players_offline": hit.get("max_players_offline"),
                "max_players_online": hit.get("max_players_online"),
                "coop": bool(hit.get("coop")),
                "splitscreen": bool(hit.get("splitscreen")),
                "cover_url": hit.get("cover_url"),
                "systems": retro_systems,
                "catalog_game_id": catalog_game_id,
                "catalog_system": (
                    local["system"]
                    if local
                    else (
                        preferred_system
                        if preferred_system and any(s["code"] == preferred_system for s in retro_systems)
                        else (retro_systems[0]["code"] if retro_systems else None)
                    )
                ),
                "owned": owned,
                "roms_owned": roms_owned,
                "roms_total": roms_total,
                "wishlisted": wish is not None,
                "wishlist_id": wish["wishlist_id"] if wish else None,
            })
        if pending and self._enrichment_available():
            self._queue_auto_enrich(pending, limit=None)
        return out

    def search_igdb(
        self, query: str, system: str | None = None, *, limit: int = 24
    ) -> dict:
        """Live IGDB catalog search cross-referenced against the local DAT catalog."""
        from core.games.igdb import PLATFORM_IDS, plain_error

        igdb = self.enrichment.igdb_client
        if not igdb.enabled:
            return {"results": [], "configured": False, "error": None}

        platform_id = PLATFORM_IDS.get(system) if system else None
        supported_ids = tuple(PLATFORM_IDS.values()) if platform_id is None else None
        try:
            raw_hits = igdb.search_games(
                query,
                platform_id=platform_id,
                platform_ids=supported_ids,
                limit=limit,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("IGDB live search failed for %r: %s", query, exc)
            return {"results": [], "configured": True, "error": plain_error(exc)}

        return {
            "results": self._hydrate_igdb_hits(raw_hits, preferred_system=system),
            "configured": True,
            "error": None,
        }

    def browse_console(self, system: str, *, limit: int = 24) -> dict:
        """Top-rated classic titles for one console via IGDB, merged with local DAT status."""
        from core.games.igdb import PLATFORM_IDS, PLATFORM_LABELS, plain_error

        raw = (system or "").strip().lower()
        alias_to_igdb = {
            "gc": "gamecube",
            "gcn": "gamecube",
            "dc": "dreamcast",
            "ps1": "psx",
            "md": "genesis",
            "megadrive": "genesis",
            "tg16": "pce",
            "x360": "xbox360",
            "playstation3": "ps3",
        }
        code = alias_to_igdb.get(raw, raw)
        platform_id = PLATFORM_IDS.get(code)
        if platform_id is None:
            return {
                "system": code,
                "system_label": code.upper(),
                "results": [],
                "configured": self.enrichment.igdb_client.enabled,
                "error": "IGDB doesn't list this console",
            }
        igdb = self.enrichment.igdb_client
        if not igdb.enabled:
            return {
                "system": code,
                "system_label": PLATFORM_LABELS.get(code, code.upper()),
                "results": [],
                "configured": False,
                "error": None,
            }
        try:
            raw_hits = igdb.browse_platform(platform_id, limit=limit)
        except Exception as exc:  # noqa: BLE001
            logger.warning("IGDB console browse failed for %s: %s", code, exc)
            return {
                "system": code,
                "system_label": PLATFORM_LABELS.get(code, code.upper()),
                "results": [],
                "configured": True,
                "error": plain_error(exc),
            }
        return {
            "system": code,
            "system_label": PLATFORM_LABELS.get(code, code.upper()),
            "results": self._hydrate_igdb_hits(raw_hits, preferred_system=code),
            "configured": True,
            "error": None,
        }

    def console_hub(self, system: str, *, limit: int = 36) -> dict | None:
        """Best-in-class console hub payload for ``/games/<system>``."""
        from core.games.bios import page_bios
        from core.games.igdb import PLATFORM_IDS, PLATFORM_LABELS
        from core.games.systems import get_system_spec

        console_profiles: dict[str, dict[str, Any]] = {
            "snes": {
                "short_name": "Super Nintendo",
                "name": "Super Nintendo Entertainment System",
                "manufacturer": "Nintendo",
                "release_year": 1990,
                "generation": "4th Gen · 16-bit",
                "media_type": "Cartridge",
                "tagline": "Mode 7, pixel-art mastery, and the golden age of 16-bit RPGs and platformers.",
            },
            "nes": {
                "short_name": "NES",
                "name": "Nintendo Entertainment System",
                "manufacturer": "Nintendo",
                "release_year": 1983,
                "generation": "3rd Gen · 8-bit",
                "media_type": "Cartridge",
                "tagline": "The 8-bit legend that defined home console gaming and iconic franchises.",
            },
            "n64": {
                "short_name": "Nintendo 64",
                "name": "Nintendo 64",
                "manufacturer": "Nintendo",
                "release_year": 1996,
                "generation": "5th Gen · 64-bit",
                "media_type": "Cartridge",
                "tagline": "3D camera revolutions, analog control, and four-player couch multiplayer.",
            },
            "gba": {
                "short_name": "Game Boy Advance",
                "name": "Game Boy Advance",
                "manufacturer": "Nintendo",
                "release_year": 2001,
                "generation": "6th Gen · 32-bit Handheld",
                "media_type": "Cartridge",
                "tagline": "Pocket-sized 32-bit powerhouse packed with tactical RPGs and crisp 2D classics.",
            },
            "gbc": {
                "short_name": "Game Boy Color",
                "name": "Game Boy Color",
                "manufacturer": "Nintendo",
                "release_year": 1998,
                "generation": "5th Gen · 8-bit Handheld",
                "media_type": "Cartridge",
                "tagline": "Vibrant 8-bit color adventures built for anywhere play.",
            },
            "gb": {
                "short_name": "Game Boy",
                "name": "Game Boy",
                "manufacturer": "Nintendo",
                "release_year": 1989,
                "generation": "4th Gen · 8-bit Handheld",
                "media_type": "Cartridge",
                "tagline": "The iconic monochrome handheld that brought Tetris, Pokémon, and Zelda everywhere.",
            },
            "nds": {
                "short_name": "Nintendo DS",
                "name": "Nintendo DS",
                "manufacturer": "Nintendo",
                "release_year": 2004,
                "generation": "7th Gen · Dual-Screen Handheld",
                "media_type": "Cartridge",
                "tagline": "Dual screens, touch innovation, and one of the deepest handheld libraries ever made.",
            },
            "gamecube": {
                "short_name": "GameCube",
                "name": "Nintendo GameCube",
                "manufacturer": "Nintendo",
                "release_year": 2001,
                "generation": "6th Gen · 128-bit",
                "media_type": "Optical Mini-DVD",
                "tagline": "Compact cube delivering timeless first-party polish and four-port multiplayer.",
            },
            "genesis": {
                "short_name": "Sega Genesis",
                "name": "Sega Genesis / Mega Drive",
                "manufacturer": "SEGA",
                "release_year": 1988,
                "generation": "4th Gen · 16-bit",
                "media_type": "Cartridge",
                "tagline": "Blast processing, FM synth soundtracks, arcade ports, and high-speed action.",
            },
            "dreamcast": {
                "short_name": "Dreamcast",
                "name": "Sega Dreamcast",
                "manufacturer": "SEGA",
                "release_year": 1998,
                "generation": "6th Gen · 128-bit",
                "media_type": "GD-ROM Optical Disc",
                "tagline": "Ahead-of-its-time arcade-perfect 3D, online pioneering, and bold cult classics.",
            },
            "saturn": {
                "short_name": "Sega Saturn",
                "name": "Sega Saturn",
                "manufacturer": "SEGA",
                "release_year": 1994,
                "generation": "5th Gen · 32-bit",
                "media_type": "CD-ROM Optical Disc",
                "tagline": "2D fighter and shmup royalty with beloved Japanese exclusives and Sega arcade magic.",
            },
            "psx": {
                "short_name": "PlayStation",
                "name": "Sony PlayStation",
                "manufacturer": "Sony",
                "release_year": 1994,
                "generation": "5th Gen · 32-bit",
                "media_type": "CD-ROM Optical Disc",
                "tagline": "Cinematic 3D worlds, sweeping multi-disc JRPGs, and genre-defining survival horror.",
            },
            "ps3": {
                "short_name": "PlayStation 3",
                "name": "Sony PlayStation 3",
                "manufacturer": "Sony",
                "release_year": 2006,
                "generation": "7th Gen · HD",
                "media_type": "Blu-ray Optical Disc",
                "tagline": "HD blockbusters, Blu-ray epics and the birth of Souls. "
                           "Experimental: save in game before exiting, Instant Resume is unavailable.",
            },
            "xbox": {
                "short_name": "Xbox",
                "name": "Microsoft Xbox",
                "manufacturer": "Microsoft",
                "release_year": 2001,
                "generation": "6th Gen · 128-bit",
                "media_type": "DVD-ROM Optical Disc",
                "tagline": "Halo, LAN parties and a hard drive in the box. "
                           "Experimental: save in game before exiting, Instant Resume is unavailable.",
            },
            "xbox360": {
                "short_name": "Xbox 360",
                "name": "Microsoft Xbox 360",
                "manufacturer": "Microsoft",
                "release_year": 2005,
                "generation": "7th Gen · HD",
                "media_type": "DVD-ROM Optical Disc",
                "tagline": "HD shooters, Live Arcade gems and couch co-op classics. "
                           "Experimental: save in game before exiting, Instant Resume is unavailable.",
            },
            "ps2": {
                "short_name": "PlayStation 2",
                "name": "Sony PlayStation 2",
                "manufacturer": "Sony",
                "release_year": 2000,
                "generation": "6th Gen · 128-bit",
                "media_type": "DVD-ROM Optical Disc",
                "tagline": "The best-selling console in history with an unmatched library across every genre.",
            },
            "psp": {
                "short_name": "PSP",
                "name": "Sony PlayStation Portable",
                "manufacturer": "Sony",
                "release_year": 2004,
                "generation": "7th Gen · Handheld",
                "media_type": "UMD Optical Disc",
                "tagline": "Console-grade widescreen 3D gaming, JRPGs, and fighters in your pocket.",
            },
            "sms": {
                "short_name": "Master System",
                "name": "Sega Master System",
                "manufacturer": "SEGA",
                "release_year": 1985,
                "generation": "3rd Gen · 8-bit",
                "media_type": "Cartridge",
                "tagline": "Crisp 8-bit color graphics and classic Sega arcade conversions.",
            },
            "gg": {
                "short_name": "Game Gear",
                "name": "Sega Game Gear",
                "manufacturer": "SEGA",
                "release_year": 1990,
                "generation": "4th Gen · 8-bit Handheld",
                "media_type": "Cartridge",
                "tagline": "Backlit full-color portable gaming from the 16-bit era.",
            },
            "segacd": {
                "short_name": "Sega CD",
                "name": "Sega CD / Mega-CD",
                "manufacturer": "SEGA",
                "release_year": 1991,
                "generation": "4th Gen · 16-bit Add-on",
                "media_type": "CD-ROM Optical Disc",
                "tagline": "CD-quality Red Book audio, scaling hardware, and unforgettable RPGs.",
            },
            "pce": {
                "short_name": "TurboGrafx-16",
                "name": "TurboGrafx-16 / PC Engine",
                "manufacturer": "NEC / Hudson Soft",
                "release_year": 1987,
                "generation": "4th Gen · 16-bit",
                "media_type": "HuCard / CD-ROM",
                "tagline": "Shoot-'em-up heaven with compact HuCards and pioneering CD-ROM classics.",
            },
            "atari2600": {
                "short_name": "Atari 2600",
                "name": "Atari 2600",
                "manufacturer": "Atari",
                "release_year": 1977,
                "generation": "2nd Gen · 8-bit",
                "media_type": "Cartridge",
                "tagline": "The woodgrain pioneer that brought arcade gaming into living rooms worldwide.",
            },
            "neogeo": {
                "short_name": "Neo Geo",
                "name": "SNK Neo Geo AES / MVS",
                "manufacturer": "SNK",
                "release_year": 1990,
                "generation": "4th Gen · 24-bit Arcade",
                "media_type": "Cartridge",
                "tagline": "Uncompromised arcade hardware at home — home to Metal Slug and King of Fighters.",
            },
        }

        raw = (system or "").strip().lower()
        alias_to_canonical = {
            "gc": "gamecube",
            "gcn": "gamecube",
            "dc": "dreamcast",
            "ps1": "psx",
            "md": "genesis",
            "megadrive": "genesis",
            "tg16": "pce",
            "x360": "xbox360",
            "playstation3": "ps3",
        }
        canonical_to_spec = {
            "gamecube": "gc",
            "dreamcast": "dc",
        }

        canonical = alias_to_canonical.get(raw, raw)
        spec_code = canonical_to_spec.get(canonical, canonical)
        spec = get_system_spec(spec_code) or get_system_spec(canonical)

        if canonical not in console_profiles and spec is None and canonical not in PLATFORM_IDS:
            return None

        profile = console_profiles.get(canonical, {})
        # Find local DB system row (might be stored under canonical or spec_code)
        db_sys_code = None
        db_sys_id = None
        for candidate_code in dict.fromkeys([canonical, spec_code, raw]):
            sid = self.db.system_id_for_code(candidate_code)
            if sid is not None:
                db_sys_id = sid
                db_sys_code = candidate_code
                break

        stats = {
            "catalog_games": 0,
            "owned_games": 0,
            "partial_games": 0,
            "roms": 0,
            "completeness": 0.0,
            "wishlisted_count": 0,
            "dat_loaded": db_sys_id is not None,
        }
        owned_items: list[dict[str, Any]] = []
        catalog_items: list[dict[str, Any]] = []

        if db_sys_id is not None and db_sys_code is not None:
            counts = self.db.catalog_counts(db_sys_id)
            s_stats = self.db.system_stats(db_sys_id)
            games_total = int(s_stats["games"])
            owned_total = int(s_stats["owned_games"])
            with self.db.connect() as conn:
                wish_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM game_wishlist w "
                    "JOIN games g ON g.id = w.game_id WHERE g.system_id = ?",
                    (db_sys_id,),
                ).fetchone()
            stats = {
                "catalog_games": games_total,
                "owned_games": owned_total,
                "partial_games": int(s_stats["partial_games"]),
                "roms": int(counts["roms"]),
                "completeness": round(owned_total / games_total, 4) if games_total else 0.0,
                "wishlisted_count": int(wish_row["c"]) if wish_row else 0,
                "dat_loaded": games_total > 0,
            }
            owned_page = self.library_page(system=db_sys_code, owned=True, page=1, per_page=16)
            owned_items = owned_page["items"]
            cat_page = self.library_page(system=db_sys_code, page=1, per_page=24)
            catalog_items = cat_page["items"]

        browse = self.browse_console(canonical, limit=limit)
        igdb_games = browse.get("results") or []

        genre_counts: dict[str, int] = {}
        for g in igdb_games:
            for genre in g.get("genres") or []:
                genre_counts[genre] = genre_counts.get(genre, 0) + 1
        genres = [
            {"name": name, "count": cnt}
            for name, cnt in sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

        cores = self.cores.list_cores(system=spec_code)
        if not cores and canonical != spec_code:
            cores = self.cores.list_cores(system=canonical)

        bios = page_bios(spec_code, self.settings.bios_folder)

        return {
            "console": {
                "code": canonical,
                "spec_code": spec.code if spec else spec_code,
                "name": profile.get("name") or (spec.name if spec else PLATFORM_LABELS.get(canonical, canonical.upper())),
                "short_name": profile.get("short_name") or PLATFORM_LABELS.get(canonical, canonical.upper()),
                "manufacturer": profile.get("manufacturer") or "Retro",
                "release_year": profile.get("release_year"),
                "generation": profile.get("generation") or ("Optical Disc" if (spec and spec.is_disc) else "Cartridge"),
                "media_type": profile.get("media_type") or ("Optical Disc" if (spec and spec.is_disc) else "Cartridge"),
                "tagline": profile.get("tagline") or "",
                "dat_source": spec.dat_source if spec else "no-intro",
                "allows_set_extraction": bool(spec.allows_set_extraction) if spec else True,
                "extensions": list(spec.extensions) if spec else [],
            },
            "stats": stats,
            "owned_items": owned_items,
            "catalog_items": catalog_items,
            "games": igdb_games,
            "genres": genres,
            "igdb_configured": bool(browse.get("configured")),
            "igdb_error": browse.get("error"),
            "cores": cores,
            "bios": bios,
        }

    def search_files(
        self,
        query: str,
        *,
        system: str = "snes",
        sources: list[str] | None = None,
        game_id: int | None = None,
        addons: bool = False,
    ) -> dict:
        """Direct file/release search for games or add-ons across Prowlarr (Torrent/Usenet) and Soulseek.

        For a catalog game the game's own system is searched, whatever the page
        sent: a card linked by name could carry another platform's system (a
        PlayStation Tomb Raider searched as N64 took a Game Boy Color ROM)."""
        from core.games.search import search_all_sources

        game = self.db.get_game(int(game_id)) if game_id is not None else None
        if game is not None:
            system = str(game["system"])

        if addons:
            if not game or system not in ("ps3", "xbox360") or not game.get("title_id"):
                raise ValueError("Scan a base game with a title ID first.")
            query = game["name"]
        configured_order = self.settings.acquisition_sources or ["torrent", "usenet", "soulseek"]
        if sources:
            allowed = {s.strip().lower() for s in sources if s}
            wanted_sources = [s for s in configured_order if s in allowed]
            for s in sources:
                low = s.strip().lower()
                if low and low not in wanted_sources:
                    wanted_sources.append(low)
        else:
            wanted_sources = list(configured_order)

        res = search_all_sources(
            game_name=query,
            addon_title=game["title_id"] if addons else None,
            system_code=system,
            region_preferences=self.settings.region_preference_list,
            disc_format_preference=self.settings.disc_format_preference,
            sources=wanted_sources,
            interactive=True,
            # what already failed verification for this game shows as refused
            tried_refs=self.db.failed_refs_for_game(int(game["id"])) if game is not None else None,
        )
        candidates = res.get("candidates") or []
        if len(self._file_candidate_cache) > 500:
            self._file_candidate_cache.clear()
        public = []
        for c in candidates[:80]:
            # the system it was judged for rides with it, checked again at grab
            self._file_candidate_cache[c.ref_key] = {**c.to_dict(), "_searched_system": system,
                                                       "_addon_game": game_id if addons else None}
            public.append({
                "source": c.source,
                "release_title": c.release_title,
                "ref_key": c.ref_key,
                "size_bytes": c.size_bytes,
                "indexer_name": c.indexer_name,
                "username": c.username,
                "filename": Path(c.filename).name if c.filename else None,
                "seeders": c.seeders,
                "is_set_pack": c.is_set_pack,
                "region": c.region,
                "format_hint": c.format_hint,
                "score": round(float(c.score), 1),
                "accepted": c.accepted,
                "reject_reason": c.reject_reason,
            })
        return {
            "query": query,
            "system": system,
            "sources": wanted_sources,
            "candidates": public,
            "errors": res.get("errors") or [],
        }

    def grab_file_candidate(
        self,
        ref_key: str,
        *,
        system: str,
        title: str,
        game_id: int | None = None,
        metadata: dict | None = None,
    ) -> dict:
        """Grab one candidate returned by ``search_files`` through the configured client."""
        from core.games.acquisition import (
            default_soulseek_grabber,
            default_torrent_grabber,
            default_usenet_grabber,
        )
        from core.games.search import GameSearchCandidate

        raw = self._file_candidate_cache.get(ref_key)
        if not raw:
            raise ValueError("release candidate expired — run Search Files again")
        if raw.get("_addon_game") is not None and raw["_addon_game"] != game_id:
            raise ValueError("Add-on belongs to a different game.")
        cand = GameSearchCandidate.from_dict(raw)
        if not cand.accepted:
            raise ValueError(cand.reject_reason or "release was rejected by quality rules")
        searched = str(raw.get("_searched_system") or "").lower()
        game_row = self.db.get_game(int(game_id)) if game_id is not None else None
        if game_row is not None and searched and searched != str(game_row["system"]).lower():
            raise ValueError(
                f"This release was found searching {searched.upper()}, but {game_row['name']} is a "
                f"{str(game_row['system']).upper()} game. Search again."
            )

        if cand.source == "torrent":
            dispatch = default_torrent_grabber(cand)
        elif cand.source == "usenet":
            dispatch = default_usenet_grabber(cand)
        elif cand.source == "soulseek":
            dispatch = default_soulseek_grabber(cand)
        else:
            raise ValueError(f"unsupported download source: {cand.source}")

        if not dispatch.get("ok"):
            return {
                "outcome": "failed",
                "reason": dispatch.get("error") or "client rejected release",
                "download": None,
            }

        from core.games.systems import get_system_spec

        # a catalog game's own system wins over the page's
        wanted_game = self.db.get_game(int(game_id)) if game_id is not None else None
        if wanted_game is not None:
            system = str(wanted_game["system"])
        spec = get_system_spec(system)
        canonical_system = spec.code if spec is not None else (system or "snes").strip().lower()

        resolved_game_id: int | None = None
        if game_id is not None and self.db.get_game(game_id) is not None:
            resolved_game_id = int(game_id)
        elif title.strip():
            # Ensure a tracking row exists so direct Get-modal grabs for IGDB titles
            # ALWAYS land in game_downloads, show on Downloads -> Games, and get
            # polled, DAT hash-verified, and filed automatically.
            from core.games.catalog_match import resolve_catalog_game

            clean_title = title.strip()
            resolved_game_id = resolve_catalog_game(
                self.db, clean_title, canonical_system,
                region_prefs=self.settings.region_preference_list)
            if resolved_game_id is None:
                from core.games.igdb import PLATFORM_LABELS

                sys_name = (
                    spec.name
                    if spec
                    else PLATFORM_LABELS.get(canonical_system, canonical_system.upper())
                )
                sys_id = self.db.upsert_system(
                    canonical_system,
                    sys_name,
                    dat_source=dat_source_for(canonical_system),
                )
                with self.db.connect() as conn:
                    existing = conn.execute(
                        "SELECT id FROM games WHERE system_id = ? AND name = ?",
                        (sys_id, clean_title),
                    ).fetchone()
                    if existing is not None:
                        resolved_game_id = int(existing["id"])
                    else:
                        cur = conn.execute(
                            "INSERT INTO games (system_id, name, catalog_source) "
                            "VALUES (?, ?, 'wishlist')",
                            (sys_id, clean_title),
                        )
                        resolved_game_id = int(cur.lastrowid)
                        conn.commit()

        download_row = None
        if resolved_game_id is not None:
            if isinstance(metadata, dict):
                meta_fields: dict[str, Any] = {}
                for key in (
                    "igdb_id",
                    "cover_url",
                    "release_date",
                    "developer",
                    "publisher",
                    "summary",
                    "rating",
                ):
                    val = metadata.get(key)
                    if val is not None and val != "":
                        meta_fields[key] = val
                raw_genres = metadata.get("genres")
                if isinstance(raw_genres, list) and raw_genres:
                    meta_fields["genres"] = json.dumps(raw_genres)
                if meta_fields:
                    self.db.upsert_metadata(resolved_game_id, meta_fields)
            wish = None if raw.get("_addon_game") else self.db.get_wishlist_for_game(resolved_game_id)
            download_row = self.db.create_download({
                "wishlist_id": wish["id"] if wish else None,
                "game_id": resolved_game_id,
                "system_code": canonical_system,
                "source": cand.source,
                "release_title": cand.release_title,
                "indexer_id": cand.indexer_id,
                "indexer_name": cand.indexer_name,
                "client_ref": dispatch.get("client_ref"),
                "client_id": dispatch.get("client_id"),
                "download_url": cand.download_url or cand.magnet_url,
                "username": cand.username,
                "filename": cand.filename,
                "size_bytes": cand.size_bytes,
                "is_set_pack": 1 if cand.is_set_pack else 0,
                "upgrade_reason": "addon" if raw.get("_addon_game") else None,
                "status": "downloading",
                "tried_refs_json": json.dumps([cand.ref_key]),
                "ref_key": cand.ref_key,
                "adopted": 1 if dispatch.get("adopted") else 0,
            })
            if wish is not None:
                self.db.update_wishlist_item(wish["id"], {"status": "downloading"})
        return {
            "outcome": "grabbed",
            "reason": f"Sent to {cand.source} client ({cand.release_title})",
            "download": download_row,
            "client_ref": dispatch.get("client_ref"),
        }

    def wishlist_title(
        self,
        *,
        name: str,
        system: str,
        igdb_id: int | None = None,
        cover_url: str | None = None,
        search_now: bool = False,
        region_preference: str | None = None,
        upgrade_policy: str = "verified_and_chd",
    ) -> dict:
        """Add a game to the Games Wishlist, creating a wishlist-only tracking row if no DAT row exists yet."""
        from core.games.igdb import PLATFORM_LABELS
        from core.games.systems import get_system_spec

        from core.games.catalog_match import canonical_system, resolve_catalog_game

        sys_code = (system or "").strip().lower() or "snes"
        if sys_code == "retro":
            sys_code = "snes"
        # the catalog's code (IGDB's "gamecube" is the catalog's "gc"): a
        # second system with no catalog made every download fail to verify
        sys_code = canonical_system(sys_code)
        catalog_id: int | None = None

        if igdb_id is not None:
            with self.db.connect() as conn:
                # a stub (no ROMs) carrying this IGDB id is not the game
                rows = conn.execute(
                    "SELECT g.id, s.code AS system FROM game_metadata m "
                    "JOIN games g ON g.id = m.game_id "
                    "JOIN game_systems s ON s.id = g.system_id "
                    "WHERE m.igdb_id = ? "
                    "AND EXISTS (SELECT 1 FROM game_roms r WHERE r.game_id = g.id)",
                    (int(igdb_id),),
                ).fetchall()
            for r in rows:
                if str(r["system"]).lower() == sys_code:
                    catalog_id = int(r["id"])
                    break
            if catalog_id is None and rows:
                catalog_id = int(rows[0]["id"])

        if catalog_id is None and name:
            # the catalog game the title is, by its words and the region
            # preference (core/games/catalog_match.py)
            catalog_id = resolve_catalog_game(
                self.db, name, sys_code, region_prefs=self.settings.region_preference_list)

        igdb_meta: dict | None = None
        if igdb_id is not None and not cover_url and self.enrichment.igdb_client.enabled:
            try:
                igdb_meta = self.enrichment.igdb_client.get_game(int(igdb_id))
            except Exception:
                igdb_meta = None

        resolved_cover = (cover_url or "").strip() or (igdb_meta or {}).get("cover_url") or None

        if catalog_id is None and name.strip():
            # Create a wishlist-only placeholder row (catalog_source='wishlist', 0 DAT roms)
            # so wishlisting an IGDB title NEVER makes it appear in the user's Library.
            spec_alias = {"gamecube": "gc", "dreamcast": "dc"}.get(sys_code, sys_code)
            spec = get_system_spec(spec_alias) or get_system_spec(sys_code)
            sys_name = spec.name if spec else PLATFORM_LABELS.get(sys_code, sys_code.upper())
            system_id = self.db.upsert_system(
                sys_code, sys_name, dat_source=dat_source_for(spec.code if spec else sys_code)
            )
            clean_name = name.strip()
            with self.db.connect() as conn:
                existing = conn.execute(
                    "SELECT id FROM games WHERE system_id = ? AND name = ?",
                    (system_id, clean_name),
                ).fetchone()
                if existing is not None:
                    catalog_id = int(existing["id"])
                else:
                    cur = conn.execute(
                        "INSERT INTO games (system_id, name, catalog_source) VALUES (?, ?, 'wishlist')",
                        (system_id, clean_name),
                    )
                    catalog_id = int(cur.lastrowid)
                if igdb_id is not None or resolved_cover:
                    conn.execute(
                        "INSERT INTO game_metadata "
                        "(game_id, igdb_id, name, cover_url, developer, publisher, release_date, rating, enrichment_state) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending') "
                        "ON CONFLICT(game_id) DO UPDATE SET "
                        "igdb_id = COALESCE(game_metadata.igdb_id, excluded.igdb_id), "
                        "cover_url = COALESCE(game_metadata.cover_url, excluded.cover_url), "
                        "developer = COALESCE(game_metadata.developer, excluded.developer), "
                        "publisher = COALESCE(game_metadata.publisher, excluded.publisher), "
                        "release_date = COALESCE(game_metadata.release_date, excluded.release_date), "
                        "rating = COALESCE(game_metadata.rating, excluded.rating)",
                        (
                            catalog_id,
                            int(igdb_id) if igdb_id is not None else None,
                            clean_name,
                            resolved_cover,
                            (igdb_meta or {}).get("developer"),
                            (igdb_meta or {}).get("publisher"),
                            (igdb_meta or {}).get("release_date"),
                            (igdb_meta or {}).get("rating"),
                        ),
                    )
                conn.commit()
        elif catalog_id is not None and resolved_cover:
            with self.db.connect() as conn:
                conn.execute(
                    "INSERT INTO game_metadata (game_id, igdb_id, name, cover_url, enrichment_state) "
                    "VALUES (?, ?, ?, ?, 'pending') "
                    "ON CONFLICT(game_id) DO UPDATE SET "
                    "cover_url = COALESCE(game_metadata.cover_url, excluded.cover_url)",
                    (catalog_id, int(igdb_id) if igdb_id is not None else None, name.strip(), resolved_cover),
                )
                conn.commit()

        assert catalog_id is not None
        item = self.add_wishlist_item(
            catalog_id,
            region_preference=region_preference,
            upgrade_policy=upgrade_policy,
        )
        search_res = self.search_wishlist_item(item["id"]) if search_now else None
        return {"mode": "wishlist", "item": item, "search": search_res}

    def company_detail(self, company_ref: str, *, limit: int = 48) -> dict | None:
        """Developer/Publisher studio page payload with parent, subsidiaries, retro games & watchlist state."""
        from core.games.igdb import PLATFORM_ID_TO_SYSTEM, PLATFORM_LABELS, IGDBClient

        clean_ref = (company_ref or "").strip()
        if not clean_ref:
            return None

        igdb_data: dict | None = None
        igdb_error: str | None = None
        client_id = self.settings.igdb_client_id
        client_secret = self.settings.igdb_client_secret
        if client_id and client_secret:
            try:
                igdb_data = IGDBClient(client_id, client_secret).get_company(
                    clean_ref, limit=limit
                )
            except Exception as exc:
                from core.games.igdb import plain_error

                logger.warning("IGDB company lookup failed for %r: %s", clean_ref, exc)
                igdb_error = plain_error(exc)

        company_name = (igdb_data or {}).get("name") or clean_ref
        name_low = company_name.casefold()

        # Check local watchlist status for this company as developer and/or publisher
        watches = self.watchlist.list_watches()
        dev_watch = next(
            (
                w
                for w in watches
                if w.get("kind") == "developer"
                and str(w.get("target") or "").strip().casefold() == name_low
            ),
            None,
        )
        pub_watch = next(
            (
                w
                for w in watches
                if w.get("kind") == "publisher"
                and str(w.get("target") or "").strip().casefold() == name_low
            ),
            None,
        )

        from database.games_database import _ROMS_OWNED_SQL, _ROMS_TOTAL_SQL

        # Build ownership & wishlist lookups from local games_library.db
        owned_by_igdb: dict[int, dict] = {}
        local_company_games: list[dict] = []
        with self.db.connect() as conn:
            wish_rows = conn.execute("SELECT game_id FROM game_wishlist").fetchall()
            wishlisted_ids = {int(r["game_id"]) for r in wish_rows}

            local_rows = conn.execute(
                "SELECT g.id, g.name, g.region, s.code AS system, s.name AS system_name, "
                "m.igdb_id, m.summary, m.release_date, m.developer, m.publisher, "
                "m.rating, m.age_rating, m.genres, m.coop, "
                f"{_ROMS_TOTAL_SQL} AS roms_total, "
                f"{_ROMS_OWNED_SQL} AS roms_owned, "
                "(SELECT a.local_path FROM game_art a WHERE a.game_id = g.id AND a.kind = 'boxart' LIMIT 1) "
                " AS boxart_path "
                "FROM games g "
                "JOIN game_systems s ON s.id = g.system_id "
                "LEFT JOIN game_metadata m ON m.game_id = g.id"
            ).fetchall()

        for r in local_rows:
            d = dict(r)
            roms_total = int(d.get("roms_total") or 0)
            roms_owned = int(d.get("roms_owned") or 0)
            owned = roms_total > 0 and roms_owned >= roms_total
            raw_genres = d.get("genres")
            parsed_genres: list[str] = []
            if isinstance(raw_genres, str) and raw_genres.strip():
                try:
                    loaded = json.loads(raw_genres)
                    if isinstance(loaded, list):
                        parsed_genres = [str(x) for x in loaded if x]
                except ValueError:
                    parsed_genres = [x.strip() for x in raw_genres.split(",") if x.strip()]
            entry = {
                "catalog_game_id": int(d["id"]),
                "name": d["name"],
                "system": str(d["system"]).lower(),
                "system_name": d["system_name"],
                "owned": owned,
                "roms_owned": roms_owned,
                "roms_total": roms_total,
                "wishlisted": int(d["id"]) in wishlisted_ids,
                "boxart_path": d.get("boxart_path"),
                "igdb_id": d.get("igdb_id"),
                "summary": d.get("summary"),
                "release_date": d.get("release_date"),
                "developer": d.get("developer"),
                "publisher": d.get("publisher"),
                "rating": d.get("rating"),
                "age_rating": d.get("age_rating"),
                "coop": bool(d.get("coop")),
                "genres": parsed_genres,
            }
            if d.get("igdb_id") is not None:
                prev = owned_by_igdb.get(int(d["igdb_id"]))
                if prev is None or (owned and not prev["owned"]):
                    owned_by_igdb[int(d["igdb_id"])] = entry

            dev_match = name_low in str(d.get("developer") or "").casefold()
            pub_match = name_low in str(d.get("publisher") or "").casefold()
            if dev_match or pub_match:
                roles: list[str] = []
                if dev_match:
                    roles.append("developer")
                if pub_match:
                    roles.append("publisher")
                entry["company_roles"] = roles
                local_company_games.append(entry)

        if igdb_data is None and not local_company_games:
            return None

        merged_games: list[dict] = []
        seen_igdb: set[int] = set()
        for g in (igdb_data or {}).get("games") or []:
            iid = int(g["igdb_id"])
            seen_igdb.add(iid)
            retro_systems = []
            for pid in g.get("platforms") or []:
                code = PLATFORM_ID_TO_SYSTEM.get(int(pid))
                if code and not any(x["code"] == code for x in retro_systems):
                    retro_systems.append({"code": code, "label": PLATFORM_LABELS.get(code, code.upper())})
            if not retro_systems:
                continue
            local = owned_by_igdb.get(iid)
            primary_sys = local["system"] if local else retro_systems[0]["code"]
            merged_games.append({
                "igdb_id": iid,
                "catalog_game_id": local["catalog_game_id"] if local else None,
                "name": g["name"],
                "summary": g.get("summary"),
                "cover_url": g.get("cover_url"),
                "boxart_path": local["boxart_path"] if local else None,
                "release_date": g.get("release_date"),
                "developer": g.get("developer"),
                "publisher": g.get("publisher"),
                "genres": g.get("genres") or [],
                "rating": g.get("rating"),
                "age_rating": g.get("age_rating"),
                "coop": bool(g.get("coop")),
                "systems": retro_systems,
                "primary_system": primary_sys,
                "primary_system_label": PLATFORM_LABELS.get(primary_sys, primary_sys.upper()),
                "owned": local["owned"] if local else False,
                "roms_owned": local["roms_owned"] if local else 0,
                "roms_total": local["roms_total"] if local else 0,
                "wishlisted": local["wishlisted"] if local else False,
                "roles": g.get("company_roles") or [],
                "franchises": g.get("franchises") or [],
                "backdrop_url": g.get("backdrop_url"),
            })

        for loc in local_company_games:
            if loc.get("igdb_id") and int(loc["igdb_id"]) in seen_igdb:
                continue
            sys_code = loc["system"]
            sys_label = PLATFORM_LABELS.get(sys_code, loc["system_name"] or sys_code.upper())
            merged_games.append({
                "igdb_id": loc.get("igdb_id"),
                "catalog_game_id": loc["catalog_game_id"],
                "name": loc["name"],
                "summary": loc.get("summary"),
                "cover_url": None,
                "boxart_path": loc.get("boxart_path"),
                "release_date": loc.get("release_date"),
                "developer": loc.get("developer"),
                "publisher": loc.get("publisher"),
                "genres": loc.get("genres") or [],
                "rating": loc.get("rating"),
                "age_rating": loc.get("age_rating"),
                "coop": bool(loc.get("coop")),
                "systems": [{"code": sys_code, "label": sys_label}],
                "primary_system": sys_code,
                "primary_system_label": sys_label,
                "owned": loc["owned"],
                "roms_owned": loc["roms_owned"],
                "roms_total": loc["roms_total"],
                "wishlisted": loc["wishlisted"],
                "roles": loc.get("company_roles") or [],
                "franchises": [],
                "backdrop_url": None,
            })

        console_counts: dict[str, dict] = {}
        genre_counts: dict[str, int] = {}
        franchise_counts: dict[str, int] = {}
        ratings: list[float] = []
        years: list[int] = []
        for g in merged_games:
            for s in g["systems"]:
                c = console_counts.setdefault(
                    s["code"], {"code": s["code"], "label": s["label"], "count": 0}
                )
                c["count"] += 1
            for gn in g.get("genres") or []:
                genre_counts[gn] = genre_counts.get(gn, 0) + 1
            for fr in g.get("franchises") or []:
                franchise_counts[fr] = franchise_counts.get(fr, 0) + 1
            if isinstance(g.get("rating"), (int, float)) and g["rating"] > 0:
                ratings.append(float(g["rating"]))
            rd = str(g.get("release_date") or "")
            if len(rd) >= 4 and rd[:4].isdigit():
                years.append(int(rd[:4]))

        developed_count = sum(1 for g in merged_games if "developer" in g["roles"])
        published_count = sum(1 for g in merged_games if "publisher" in g["roles"])
        owned_count = sum(1 for g in merged_games if g["owned"])
        wishlisted_count = sum(1 for g in merged_games if g["wishlisted"])
        total_games = len(merged_games)
        completeness_pct = round((owned_count / total_games) * 100) if total_games else 0
        avg_rating = round(sum(ratings) / len(ratings), 1) if ratings else None
        backdrop_url = (igdb_data or {}).get("backdrop_url") or next(
            (g.get("cover_url") for g in merged_games if g.get("cover_url")), None
        )

        return {
            "company": {
                "igdb_id": (igdb_data or {}).get("igdb_id"),
                "name": company_name,
                "slug": (igdb_data or {}).get("slug"),
                "description": (igdb_data or {}).get("description"),
                "country": (igdb_data or {}).get("country"),
                "founded_year": (igdb_data or {}).get("founded_year"),
                "logo_url": (igdb_data or {}).get("logo_url"),
                "backdrop_url": backdrop_url,
                "parent": (igdb_data or {}).get("parent"),
                "subsidiaries": (igdb_data or {}).get("subsidiaries") or [],
                "websites": (igdb_data or {}).get("websites") or [],
            },
            "watchlist": {
                "developer_watched": dev_watch is not None,
                "developer_watch_id": dev_watch["id"] if dev_watch else None,
                "publisher_watched": pub_watch is not None,
                "publisher_watch_id": pub_watch["id"] if pub_watch else None,
            },
            "stats": {
                "total_games": total_games,
                "developed_count": developed_count,
                "published_count": published_count,
                "owned_games": owned_count,
                "wishlisted_count": wishlisted_count,
                "completeness_pct": completeness_pct,
                "avg_rating": avg_rating,
                "first_release_year": min(years) if years else None,
                "last_release_year": max(years) if years else None,
            },
            "consoles": sorted(console_counts.values(), key=lambda x: (-x["count"], x["label"])),
            "genres": [
                {"name": name, "count": cnt}
                for name, cnt in sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
            ],
            "franchises": [
                {"name": name, "count": cnt}
                for name, cnt in sorted(franchise_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
            ],
            "games": merged_games,
            "igdb_error": igdb_error,
        }

    def search_companies(self, query: str, *, limit: int = 8) -> list[dict]:
        """Search developers & publishers across IGDB and local catalog metadata."""
        from core.games.igdb import IGDBClient

        clean = (query or "").strip()
        if len(clean) < 2:
            return []

        results: list[dict] = []
        seen_names: set[str] = set()
        client_id = self.settings.igdb_client_id
        client_secret = self.settings.igdb_client_secret
        if client_id and client_secret:
            try:
                for hit in IGDBClient(client_id, client_secret).search_companies(clean, limit=limit):
                    key = hit["name"].casefold()
                    if key not in seen_names:
                        seen_names.add(key)
                        results.append(hit)
            except Exception as exc:
                logger.debug("IGDB company search failed for %r: %s", clean, exc)

        # Merge any local DAT catalog developers/publishers not already present
        like = f"%{clean}%"
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT developer, publisher FROM game_metadata "
                "WHERE developer LIKE ? OR publisher LIKE ? LIMIT 100",
                (like, like),
            ).fetchall()
        counts: dict[str, int] = {}
        display_names: dict[str, str] = {}
        low = clean.casefold()
        for r in rows:
            for col in ("developer", "publisher"):
                val = str(r[col] or "").strip()
                if val and low in val.casefold():
                    k = val.casefold()
                    counts[k] = counts.get(k, 0) + 1
                    display_names.setdefault(k, val)
        for k, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            if k in seen_names:
                continue
            seen_names.add(k)
            results.append({
                "igdb_id": None,
                "name": display_names[k],
                "slug": None,
                "logo_url": None,
                "parent_name": None,
                "founded_year": None,
                "game_count": cnt,
            })
        return results[: max(1, min(12, int(limit)))]

    # ── P2 acquisition / wishlist / downloads ──────────────────────────
    @property
    def acquisition(self) -> GamesAcquisition:
        """The acquisition engine (wishlist -> Prowlarr/Soulseek -> DAT verify -> file)."""
        if self._acquisition is None:
            self._acquisition = GamesAcquisition(
                self.db,
                self.settings,
                ensure_dat_fn=self.ensure_system_dat,
            )
        return self._acquisition

    def list_wishlist(
        self,
        *,
        system: str | None = None,
        status: str | None = None,
        monitored: bool | None = None,
    ) -> list[dict]:
        return self.acquisition.list_wishlist(system=system, status=status, monitored=monitored)

    # ── managing an owned game (remove, delete, redownload) ─────────────
    def remove_from_library(self, game_id: int, *, delete_files: bool = False) -> dict:
        """take an owned game out of the library: the whole game (every disc of
        a set). its file records go; with ``delete_files`` the files and the
        set's .m3u are deleted from disk too. saves and Instant Resume states
        are kept: they're the player's, not the game's. refused while anyone
        is playing it."""
        discs = self.db.disc_set_games(game_id)
        if not discs:
            raise ValueError("no such game")
        ids = {int(d["id"]) for d in discs}
        live = [s for s in self.sessions.list_sessions(active_only=True) if int(s["game_id"]) in ids]
        if live:
            raise RuntimeError("Someone is playing this game. End the session first.")
        files = self.db.owned_files_for_set(game_id)
        deleted, failed = 0, []
        folders: set[Path] = set()
        # a read-only collection indexed in place is never written to: its
        # files stay, only soulsync's records go (#2738)
        kept_external = sum(1 for f in files if f.get("external"))
        if delete_files:
            for f in files:
                if f.get("external"):
                    continue
                path = Path(str(f.get("path") or ""))
                if not str(path):
                    continue
                try:
                    if path.is_file():
                        path.unlink()
                        deleted += 1
                    folders.add(path.parent)
                except OSError as exc:
                    failed.append(f"{path.name}: {exc}")
            # the set's playlist goes with its discs
            name = (self.db.get_game(game_id) or {}).get("name") or ""
            for folder in folders:
                if not folder.is_dir():
                    continue
                for m3u in folder.glob("*.m3u"):
                    try:
                        listed = m3u.read_text(encoding="utf-8", errors="replace").splitlines()
                        if any(Path(f.get("path") or "").name in listed for f in files):
                            m3u.unlink()
                    except OSError:
                        continue
            logger.info("deleted %s file(s) of %r from disk (%s failed)", deleted, name, len(failed))
        with self.db.connect() as conn:
            ph = ",".join("?" * len(ids))
            cur = conn.execute(
                f"DELETE FROM game_owned_files WHERE rom_id IN (SELECT id FROM game_roms WHERE game_id IN ({ph}))",
                tuple(ids))
            forgotten = cur.rowcount
            conn.commit()
        return {"forgotten": int(forgotten or 0), "deleted": deleted, "failed": failed,
                "external_kept": kept_external}

    def redownload(self, game_id: int) -> dict:
        """delete the game's files, put it on the wishlist and search for it
        now: a fresh verified copy replaces the old one"""
        if any(f.get("external") for f in self.db.owned_files_for_set(game_id)):
            raise RuntimeError(
                "This game is in a read-only collection SoulSync only reads from, "
                "so it can't be replaced here."
            )
        removed = self.remove_from_library(game_id, delete_files=True)
        wish = self.db.get_wishlist_for_game(int(game_id))
        if wish is None:
            wish = self.add_wishlist_item(int(game_id))
        else:
            self.db.update_wishlist_item(wish["id"], {"status": "wanted", "monitored": 1,
                                                      "last_result": "Redownloading"})
        res = self.search_wishlist_item(int(wish["id"]), force=True)
        return {**removed, "wishlist_id": int(wish["id"]), "search": res.get("outcome"),
                "download": res.get("download")}

    def add_wishlist_item(
        self,
        game_id: int,
        *,
        region_preference: str | None = None,
        monitored: bool = True,
        upgrade_policy: str = "verified_and_chd",
    ) -> dict:
        return self.acquisition.add_wishlist_item(
            game_id,
            region_preference=region_preference,
            monitored=monitored,
            upgrade_policy=upgrade_policy,
        )

    def update_wishlist_item(self, wishlist_id: int, fields: dict) -> dict | None:
        return self.acquisition.update_wishlist_item(wishlist_id, fields)

    def remove_wishlist_item(self, wishlist_id: int) -> bool:
        return self.db.remove_wishlist_item(wishlist_id)

    def search_wishlist_item(self, wishlist_id: int, *, force: bool = True) -> dict:
        return self.acquisition.search_and_grab(wishlist_id, force=force)

    def process_wishlist(self, *, system: str | None = None) -> dict:
        return self.acquisition.process_wishlist(system=system)

    def cleanup_wishlist(
        self,
        *,
        system: str | None = None,
        remove_not_found: bool = False,
        max_not_found_days: int = 30,
    ) -> dict:
        return self.acquisition.cleanup_wishlist(
            system=system,
            remove_not_found=remove_not_found,
            max_not_found_days=max_not_found_days,
        )

    def _backfill_download_metadata(self, downloads: list[dict]) -> None:
        """Opportunistically attach boxart/metadata to downloads missing them.

        Checks sibling rows (e.g. a DAT row vs a wishlist stub for the same
        game) synchronously in SQLite, and kicks off a one-shot background
        IGDB lookup for any row that still lacks cover art so the card lights
        up on the next poll without blocking ``GET /api/games/downloads``.
        """
        from core.games.organization import clean_game_title

        igdb_todo: list[tuple[int, str, str]] = []
        for dl in downloads:
            if dl.get("boxart_path") or dl.get("cover_url"):
                continue
            gid = dl.get("game_id")
            if gid and time.monotonic() - self._art_looked_for.get(int(gid), -1e9) < 600:
                continue  # the page asks every few seconds, and nothing's new
            gname = str(dl.get("game_name") or "").strip()
            syscode = str(dl.get("system_code") or "").strip().lower()
            if not gid or not gname or not syscode:
                continue
            base = clean_game_title(gname).casefold()
            self._art_looked_for[int(gid)] = time.monotonic()
            # 1. Check sibling catalog/wishlist row in the same system.
            with self.db.connect() as conn:
                siblings = conn.execute(
                    "SELECT g.id, g.name, m.igdb_id, m.cover_url, m.summary, "
                    "m.release_date, m.developer, m.publisher, m.genres, m.rating, "
                    "m.age_rating, "
                    "(SELECT a.local_path FROM game_art a "
                    " WHERE a.game_id = g.id AND a.kind = 'boxart' LIMIT 1) AS boxart_path, "
                    "(SELECT a.local_path FROM game_art a "
                    " WHERE a.game_id = g.id AND a.kind IN ('fanart', 'screenshot') LIMIT 1) AS backdrop_path "
                    "FROM games g "
                    "JOIN game_systems s ON s.id = g.system_id "
                    "LEFT JOIN game_metadata m ON m.game_id = g.id "
                    "WHERE s.code = ? AND g.id != ? "
                    "AND (m.cover_url IS NOT NULL OR EXISTS ("
                    " SELECT 1 FROM game_art a WHERE a.game_id = g.id AND a.kind = 'boxart'"
                    "))",
                    (syscode, int(gid)),
                ).fetchall()
            matched_sib = None
            for sib in siblings:
                if clean_game_title(sib["name"]).casefold() == base:
                    matched_sib = dict(sib)
                    break
            if matched_sib is not None:
                copy_fields = {
                    k: matched_sib[k]
                    for k in (
                        "igdb_id",
                        "cover_url",
                        "summary",
                        "release_date",
                        "developer",
                        "publisher",
                        "genres",
                        "rating",
                        "age_rating",
                    )
                    if matched_sib.get(k) not in (None, "")
                }
                if copy_fields:
                    self.db.upsert_metadata(int(gid), copy_fields)
                    dl.update(copy_fields)
                if matched_sib.get("boxart_path"):
                    dl["boxart_path"] = matched_sib["boxart_path"]
                if matched_sib.get("backdrop_path") and not dl.get("backdrop_path"):
                    dl["backdrop_path"] = matched_sib["backdrop_path"]
                continue

            # 2. Schedule a single non-blocking IGDB metadata backfill per game_id.
            if int(gid) not in self._download_meta_attempted:
                self._download_meta_attempted.add(int(gid))
                igdb_todo.append((int(gid), clean_game_title(gname), syscode))

        if igdb_todo and self.enrichment.igdb_client.enabled:
            def _fetch_bg(items: list[tuple[int, str, str]]) -> None:
                client = self.enrichment.igdb_client
                for target_gid, title_q, sys_c in items:
                    try:
                        hit = client.match_game(title_q, sys_c)
                        if not hit:
                            continue
                        fields: dict[str, Any] = {}
                        for k in (
                            "igdb_id",
                            "cover_url",
                            "summary",
                            "release_date",
                            "developer",
                            "publisher",
                            "rating",
                            "age_rating",
                        ):
                            v = hit.get(k)
                            if v not in (None, ""):
                                fields[k] = v
                        genres = hit.get("genres")
                        if isinstance(genres, list) and genres:
                            fields["genres"] = json.dumps(genres)
                        if fields:
                            self.db.upsert_metadata(target_gid, fields)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("Download metadata backfill skipped for %s: %s", title_q, exc)

            threading.Thread(
                target=_fetch_bg,
                args=(igdb_todo[:10],),
                name="games-dl-meta",
                daemon=True,
            ).start()

    def games_downloads_overview(
        self,
        *,
        status: str | None = None,
        system: str | None = None,
        job_type: str | None = None,
        limit: int = 200,
    ) -> dict:
        downloads = self.db.list_downloads(status=status, system_code=system, limit=limit)
        self._backfill_download_metadata(downloads)
        jobs = self.db.list_download_jobs(job_type=job_type, limit=limit)
        counts = self.db.download_counts()
        return {
            "downloads": downloads,
            "jobs": jobs,
            "counts": counts,
        }

    def retry_download(self, download_id: int, *, delete_files: bool = False) -> dict:
        # an active one is stopped and blocklisted first ("Try another release
        # now"); its data is kept unless delete_files
        return self.acquisition.try_another_release(download_id, delete_files=delete_files)

    def allow_release_again(self, download_id: int) -> bool:
        return self.acquisition.allow_release_again(download_id)

    # ── the guards (core/games/acq_guard.py) ────────────────────────────
    def downloads_guard(self) -> dict:
        """the breaker's state and every wish's attempts, for the Downloads page"""
        from core.games import acq_guard as guard

        state = guard.breaker_state(self.db)
        return {
            "paused": bool(state),
            "reason": (state or {}).get("reason"),
            "paused_at": (state or {}).get("paused_at"),
            "limit": guard.BREAKER_MAX_GRABS,
            "window_min": guard.BREAKER_WINDOW_MIN,
            "recent_grabs": self.db.grabs_since(guard.BREAKER_WINDOW_MIN * 60),
            "wish_budget": guard.WISH_ATTEMPT_BUDGET,
            "wishes": self.db.wish_attempts_overview(),
        }

    def resume_downloads(self) -> None:
        self.acquisition.resume_downloads()

    def reset_wish(self, wishlist_id: int, *, clear_blocklist: bool = False) -> dict | None:
        return self.acquisition.reset_wish(wishlist_id, clear_blocklist=clear_blocklist)

    def wish_blocklist(self, wishlist_id: int) -> list[dict]:
        return self.db.wish_blocklist(wishlist_id)

    def wish_loop_cleanup(self, wishlist_id: int, *, cancel: bool = True) -> dict | None:
        """the one-off tidy after a download loop (Dec 17's Zelda): stop the
        wish's queued and active downloads, and report what the loop left,
        touching no file: library files written more than once, copies of one
        file under two names, and the wish's files still in slskd's folder"""
        import os

        from collections import Counter, defaultdict

        wish = self.db.get_wishlist_item(wishlist_id)
        if wish is None:
            return None
        active = self.db.active_downloads_for_wish(wishlist_id)
        cancelled = (self.acquisition._cancel_wish_downloads(wishlist_id, "Stopped by the loop cleanup")
                     if cancel else 0)
        if cancel:
            self.db.update_wishlist_item(wishlist_id, {
                "status": "fulfilled" if wish.get("owned") else "not_found",
                "last_result": "Its downloads were stopped by the loop cleanup",
            })
        game_ids = [int(wish["game_id"]), *self.acquisition._title_siblings(int(wish["game_id"]))]
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT d.dest_path, d.game_id, d.username, d.filename, d.status, g.name AS game_name "
                "FROM game_downloads d JOIN games g ON g.id = d.game_id WHERE d.wishlist_id = ?",
                (int(wishlist_id),),
            ).fetchall()
            ph = ",".join("?" for _ in game_ids)
            owned = conn.execute(
                "SELECT o.path, o.sha1, r.game_id FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id "
                f"WHERE r.game_id IN ({ph})",
                game_ids,
            ).fetchall()
        root = str(self.settings.library_folder or "")

        def shown(path: str) -> str:
            # a path under the library as it reads from there, never the server's own
            norm = str(path).replace("\\", "/")
            base = root.replace("\\", "/").rstrip("/")
            return norm[len(base) + 1:] if base and norm.lower().startswith(base.lower() + "/") else Path(norm).name

        filed = Counter(str(r["dest_path"]) for r in rows if r["status"] == "completed" and r["dest_path"])
        rewritten = [{"file": shown(p), "times": n} for p, n in filed.most_common() if n > 1]
        by_sha: dict[str, set[str]] = defaultdict(set)
        for r in owned:
            if r["sha1"] and r["path"]:
                by_sha[str(r["sha1"]).lower()].add(str(r["path"]))
        duplicates = [{"sha1": sha, "files": sorted(shown(p) for p in paths)}
                      for sha, paths in by_sha.items() if len(paths) > 1]

        leftovers: list[dict] = []
        slskd = self.acquisition._slskd_dir()
        names = {str(r["filename"]).replace("\\", "/").rsplit("/", 1)[-1] for r in rows if r["filename"]}
        stems = {n.rsplit(".", 1)[0].lower(): ("." + n.rsplit(".", 1)[1].lower() if "." in n else "") for n in names}
        if slskd is not None and stems:
            # slskd names a second copy of a file "<name>_<ticks>.<ext>"
            copy_re = re.compile(r"^(?P<stem>.+?)(?:_\d{8,})?(?P<ext>\.[^.]+)?$")
            try:
                for dirpath, _dirs, files in os.walk(slskd):
                    for fn in files:
                        m = copy_re.match(fn)
                        if not m:
                            continue
                        stem = m.group("stem").lower()
                        if stem in stems and (m.group("ext") or "").lower() == stems[stem]:
                            full = Path(dirpath) / fn
                            try:
                                size = full.stat().st_size
                            except OSError:
                                size = 0
                            leftovers.append({"file": str(full.relative_to(slskd)).replace("\\", "/"),
                                              "size": size})
            except OSError:
                logger.warning("loop cleanup: couldn't read the slskd folder", exc_info=True)
        leftovers.sort(key=lambda x: x["file"])
        return {
            "wishlist_id": int(wishlist_id),
            "game_name": wish.get("game_name"),
            "active": len(active),
            "cancelled": cancelled,
            "downloads": len(rows),
            "rewritten": rewritten,
            "duplicates": duplicates,
            "slskd_leftovers": leftovers,
            "slskd_leftover_bytes": sum(x["size"] for x in leftovers),
        }

    def clear_game_blocklist(self, game_id: int) -> int:
        return self.acquisition.clear_game_blocklist(game_id)

    def blocked_releases(self, game_id: int | None = None) -> list[dict]:
        return self.db.blocked_releases(game_id)

    def keep_waiting(self, download_id: int, hours: float | None = None) -> dict | None:
        if hours is None:
            return self.acquisition.keep_waiting(download_id)
        return self.acquisition.keep_waiting(download_id, hours)

    def cancel_download(self, download_id: int) -> dict | None:
        return self.acquisition.cancel_download(download_id)

    def poll_downloads(self, *, verify_apart: bool = False) -> dict:
        return self.acquisition.poll_active_downloads(verify_apart=verify_apart)

    def sweep_seeding(self) -> dict:
        return self.acquisition.sweep_seeding()

    # ── Watchlist & Tools (§4) ──────────────────────────────────────────
    @property
    def watchlist(self) -> GamesWatchlist:
        if self._watchlist is None:
            self._watchlist = GamesWatchlist(self.db, self.acquisition)
        return self._watchlist

    def scan_watchlist(self, *, system: str | None = None) -> dict:
        return self.watchlist.scan_and_wishlist(system_code=system)

    def audit_library(self, *, system: str | None = None, verify_hashes: bool = False) -> dict:
        return audit_library(self.db, system=system, verify_hashes=verify_hashes)

    def collapse_1g1r(self, system: str, *, owned_only: bool = False) -> dict:
        return compute_1g1r(
            self.db,
            system,
            region_preferences=self.settings.region_preference_list,
            owned_only=owned_only,
        )

    def find_duplicates(self, *, system: str | None = None) -> dict:
        return find_duplicates(
            self.db, system=system, region_preferences=self.settings.region_preference_list
        )

    def convert_to_chd(self, game_id: int) -> dict:
        return convert_game_to_chd(self.db, game_id)

    def chdman_status(self) -> dict:
        return chdman_status()

    def install_chdman(self) -> dict:
        return install_chdman()

    def migrate_frontend(self, xml_path: str | Path, system: str, frontend: str = "emulationstation") -> dict:
        return migrate_frontend_library(
            self.db, self.settings, xml_path=xml_path, system=system, frontend=frontend
        )

    # ── P3/P4: BIOS, Cores, Saves, Sessions, LRPS2 Spike & P5 Clients ──
    @property
    def cores(self) -> GamesCoreManager:
        if self._cores is None:
            self._cores = GamesCoreManager(self.db, self.settings, http=self._http)
        return self._cores

    @property
    def saves(self) -> GamesSaveManager:
        if self._saves is None:
            self._saves = GamesSaveManager(self.db, self.settings)
        return self._saves

    @property
    def sessions(self) -> GamesSessionManager:
        # one for all: with two, a game started on the one that's let go had a
        # host nobody could find any more
        with self._making_sessions:
            if self._sessions is None:
                self._sessions = GamesSessionManager(self.db, self.settings, self.cores, self.saves)
            return self._sessions

    def bios_checklist(self) -> dict:
        return full_bios_checklist(self.settings)

    def upload_bios_files(self, uploads: list[tuple[str, bytes]]) -> dict:
        return upload_user_bios_files(self.settings, uploads)

    def organize_bios_folder(self) -> dict:
        return organize_bios_folder(self.settings)

    def lrps2_spike(self) -> dict:
        return run_lrps2_spike(self.cores)

    def backup_all_saves(self, *, reason: str = "scheduled") -> dict:
        return self.saves.backup_all_saves(reason=reason)

    def client_capabilities(self, client_kind: str | None = None) -> dict | list[dict]:
        return capabilities_for(client_kind) if client_kind else all_client_capabilities()

    def game_is_owned(self, game_id: int) -> bool:
        """True when the game's full rom set is filed in the library."""
        return self.db.game_is_owned(game_id)

    # ── read models for the manager UI (P1b) ────────────────────────────
    def dashboard(self, *, profile_id: int = 1) -> dict:
        """Per-system catalog/owned/completeness + recent imports.

        Completeness counts fully-owned games only (Boulder's owned
        rule); partially filed games are reported as their own count,
        never folded into owned.
        """
        systems = []
        totals = {"games": 0, "owned_games": 0, "partial_games": 0, "roms": 0}
        every = self.db.all_system_stats()
        rom_counts = self.db.catalog_rom_counts()
        for system in self.db.list_systems():
            roms = rom_counts.get(system["id"], 0)
            stats = every.get(system["id"]) or {"games": 0, "owned_games": 0, "partial_games": 0}
            games = stats["games"]
            if games == 0 and stats["owned_games"] == 0 and roms == 0:
                # Skip systems that exist only to anchor wishlist-only IGDB stubs.
                continue
            systems.append({
                "code": system["code"],
                "name": system["name"],
                "dat_source": system["dat_source"],
                "games": games,
                "roms": roms,
                "owned_games": stats["owned_games"],
                "partial_games": stats["partial_games"],
                "completeness": round(stats["owned_games"] / games, 4) if games else 0.0,
            })
            totals["games"] += games
            totals["roms"] += roms
            totals["owned_games"] += stats["owned_games"]
            totals["partial_games"] += stats["partial_games"]
        totals["completeness"] = (
            round(totals["owned_games"] / totals["games"], 4) if totals["games"] else 0.0
        )
        owned_systems = {s["code"] for s in systems if s["owned_games"] > 0}
        continue_playing = self.saves.continue_playing_games(profile_id=int(profile_id))
        if self._enrichment_available():
            # a played game with no cached boxart: ask the art chain again
            self._queue_auto_enrich(
                [c["game_id"] for c in continue_playing if not c.get("boxart_path")],
                only_missing=True,
            )
        bios_warnings = [
            w for w in self.bios_checklist()["warnings"] if w["system"] in owned_systems
        ]
        return {
            "systems": systems,
            "totals": totals,
            "recently_imported": self.recent_import_groups(limit=20),
            "wishlist": self.db.wishlist_counts(),
            "downloads": self.db.download_counts(),
            "watching_now": self.sessions.list_sessions(active_only=True),
            "continue_playing": continue_playing,
            "bios_warnings": bios_warnings,
            "server_load": self.sessions.server_load_summary(),
        }

    def player_catalog(self, *, profile_id: int = 1) -> dict:
        """Profile-scoped owned games catalog for the Desktop ``/player`` experience.

        Returns only fully-owned games with rich metadata (genres, year,
        rating, co-op/multiplayer flags, developer/publisher), profile-scoped
        Continue Playing entries, active household Live Sessions, per-console
        counts, and setup/emulator readiness counts. Never raises when Games
        setup is incomplete — callers read ``ready`` and ``missing``.
        """
        from core.games.igdb import PLATFORM_LABELS

        pid = int(profile_id or 1)
        setup = self.setup_state()

        # the library's owned rule (games_database): a multi-disc game is
        # listed once and owned when every disc is, an N64 cart in any one
        # byte order. this query once counted every rom itself, so GoldenEye
        # filed as .z64 was Owned in the library and missing here
        from database.games_database import (
            _DISCS_TOTAL_SQL,
            _IS_OWNED_SQL,
            _ONE_ROW_PER_SET,
            _ROMS_OWNED_SQL,
            _ROMS_TOTAL_SQL,
        )

        from database.packed_rows import packed_dicts

        states = self.saves.states_here(pid)
        # one json row, not a row a game (#2816): each row stepped waited for
        # the GIL behind the downloads' busy threads, and this took minutes
        with self.db.connect() as conn:
            rows = packed_dicts(
                conn,
                "SELECT g.id, COALESCE(g.disc_set, g.name) AS name, g.region, g.revision, "
                "s.code AS system, s.name AS system_name, "
                "m.igdb_id, m.summary, m.genres, m.release_date, "
                "m.developer, m.publisher, m.rating, m.age_rating, "
                "m.max_players_offline, m.max_players_online, "
                "m.coop, m.splitscreen, m.cover_url, "
                f"{_ROMS_TOTAL_SQL} AS roms_total, "
                f"{_ROMS_OWNED_SQL} AS roms_owned, "
                f"{_DISCS_TOTAL_SQL} AS disc_count, "
                "(CASE WHEN g.disc_set IS NULL THEN (SELECT MAX(o.imported_at) FROM game_roms r "
                " JOIN game_owned_files o ON o.rom_id = r.id WHERE r.game_id = g.id) "
                "ELSE (SELECT MAX(o.imported_at) FROM games gs JOIN game_roms r ON r.game_id = gs.id "
                " JOIN game_owned_files o ON o.rom_id = r.id "
                " WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set) END) AS imported_at, "
                "(SELECT a.local_path FROM game_art a "
                " WHERE a.game_id = g.id AND a.kind = 'boxart' LIMIT 1) AS boxart_path, "
                "(SELECT a.local_path FROM game_art a "
                " WHERE a.game_id = g.id AND a.kind IN ('fanart', 'screenshot', 'title_screen') "
                " ORDER BY CASE a.kind WHEN 'fanart' THEN 0 WHEN 'screenshot' THEN 1 ELSE 2 END "
                " LIMIT 1) AS backdrop_path, "
                "EXISTS(SELECT 1 FROM game_saves sv "
                " WHERE sv.game_id = g.id AND sv.profile_id = ?) AS has_sram, "
                "EXISTS(SELECT 1 FROM game_save_states st WHERE st.game_id = g.id "
                " AND st.id IN (SELECT value FROM json_each(?)) AND st.kind = 'instant_resume') "
                " AS has_instant_resume, "
                "(SELECT MAX(ts) FROM ("
                "  SELECT sv.updated_at AS ts FROM game_saves sv "
                "  WHERE sv.game_id = g.id AND sv.profile_id = ? "
                "  UNION ALL "
                "  SELECT st.created_at AS ts FROM game_save_states st "
                "  WHERE st.game_id = g.id AND st.profile_id = ?"
                ")) AS last_played_at "
                "FROM games g "
                "JOIN game_systems s ON s.id = g.system_id "
                "LEFT JOIN game_metadata m ON m.game_id = g.id "
                f"WHERE {_ONE_ROW_PER_SET} "
                f"AND {_IS_OWNED_SQL} "
                "ORDER BY imported_at DESC, name COLLATE NOCASE ASC",
                (pid, states, pid, pid),
            )
        # newest import first, then by name (nulls last, as sqlite sorts them)
        rows.sort(key=lambda r: str(r["name"] or "").lower())
        rows.sort(key=lambda r: (r["imported_at"] is not None, str(r["imported_at"] or "")), reverse=True)

        play = self.db.play_seconds(pid)
        favorite_ids = self.db.favorite_ids(pid)
        favorites = set(favorite_ids)
        games: list[dict[str, Any]] = []
        owned_ids: set[int] = set()
        system_counts: dict[str, dict[str, Any]] = {}

        for r in rows:
            raw_genres = r["genres"]
            genres: list[str] = []
            if isinstance(raw_genres, str) and raw_genres.strip():
                try:
                    parsed = json.loads(raw_genres)
                    if isinstance(parsed, list):
                        genres = [str(g).strip() for g in parsed if str(g).strip()]
                except ValueError:
                    genres = [g.strip() for g in raw_genres.split(",") if g.strip()]

            rel = str(r["release_date"] or "").strip()
            year = int(rel[:4]) if len(rel) >= 4 and rel[:4].isdigit() else None
            sys_code = str(r["system"] or "").lower()
            sys_label = PLATFORM_LABELS.get(sys_code, r["system_name"] or sys_code.upper())
            gid = int(r["id"])
            owned_ids.add(gid)

            entry = system_counts.setdefault(
                sys_code, {"code": sys_code, "name": sys_label, "owned_games": 0}
            )
            entry["owned_games"] += 1

            games.append({
                "id": gid,
                "name": r["name"],
                "system": sys_code,
                "system_name": sys_label,
                "region": r["region"],
                "revision": r["revision"],
                "igdb_id": int(r["igdb_id"]) if r["igdb_id"] is not None else None,
                "summary": r["summary"],
                "genres": genres,
                "release_date": r["release_date"],
                "year": year,
                "developer": r["developer"],
                "publisher": r["publisher"],
                "rating": round(float(r["rating"]), 1) if r["rating"] is not None else None,
                "age_rating": r["age_rating"],
                "max_players_offline": (
                    int(r["max_players_offline"]) if r["max_players_offline"] is not None else None
                ),
                "max_players_online": (
                    int(r["max_players_online"]) if r["max_players_online"] is not None else None
                ),
                "coop": bool(r["coop"]),
                "splitscreen": bool(r["splitscreen"]),
                "cover_url": r["cover_url"],
                "boxart_path": r["boxart_path"],
                "backdrop_path": r["backdrop_path"],
                "roms_owned": int(r["roms_owned"]),
                "roms_total": int(r["roms_total"]),
                "imported_at": r["imported_at"],
                "has_sram": bool(r["has_sram"]),
                "has_instant_resume": bool(r["has_instant_resume"]),
                "last_played_at": r["last_played_at"],
                # this profile's own: hours played, and its star
                "play_seconds": play.get(gid, 0),
                "disc_count": int(r["disc_count"] or 0),
                "favorite": gid in favorites,
            })

        continue_playing = [
            item
            for item in self.saves.continue_playing_games(profile_id=pid, limit=16)
            if int(item["game_id"]) in owned_ids
        ]
        live_sessions = self.sessions.list_sessions(active_only=True)

        cores_list = self.cores.list_cores()
        cores_installed = sum(1 for c in cores_list if c.get("status") == "installed")
        bios_info = self.bios_checklist()
        bios_systems = bios_info.get("systems") or []
        bios_ready_systems = sum(1 for s in bios_systems if bool(s.get("ready")))
        bios_missing_systems = sum(1 for s in bios_systems if not bool(s.get("ready")))

        systems_sorted = sorted(
            system_counts.values(), key=lambda item: (-item["owned_games"], item["name"])
        )

        return {
            "ready": bool(setup["ready"]),
            "missing": list(setup["missing"]),
            "profile_id": pid,
            "games": games,
            "favorites": [i for i in favorite_ids if i in owned_ids],
            "systems": systems_sorted,
            "continue_playing": continue_playing,
            "live_sessions": live_sessions,
            "readiness": {
                "ready": bool(setup["ready"]),
                "missing": list(setup["missing"]),
                "library_folder_set": bool(self.settings.library_folder),
                "bios_folder_set": bool(self.settings.bios_folder),
                "owned_games": len(games),
                "systems_count": len(systems_sorted),
                "cores_installed": cores_installed,
                "cores_total": len(cores_list),
                "bios_ready_systems": bios_ready_systems,
                "bios_missing_systems": bios_missing_systems,
            },
        }

    def library_page(
        self,
        query: str = "",
        system: str | None = None,
        *,
        owned: bool | None = None,
        page: int = 1,
        per_page: int = 48,
        allowed: Callable[[str | None], bool] | None = None,
    ) -> dict:
        """One page of the library grid, with boxart paths resolved.
        ``allowed`` says which age ratings may be seen (a profile's cap).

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
        ages = None if allowed is None else [a for a in self.db.age_ratings() if allowed(a)]
        total = self.db.count_search_games(query, system_id=system_id, owned=owned, age_ratings=ages)
        items = self.db.search_games(
            query,
            system_id=system_id,
            limit=per_page,
            offset=(page - 1) * per_page,
            owned=owned,
            age_ratings=ages,
        )
        wish_map = self.db.wishlist_map_for_games([item["id"] for item in items])
        to_enrich: list[int] = []
        to_fill: list[int] = []
        # queued only when there's a provider to enrich with: marked queued
        # before that check, a game seen before IGDB was set up never was
        can_enrich = self._enrichment_available()
        art = self.db.card_art(item["id"] for item in items)
        for item in items:
            item["boxart_path"] = art.get(item["id"], {}).get("boxart")
            wish = wish_map.get(item["id"])
            item["wishlisted"] = wish is not None
            item["wishlist_id"] = wish["wishlist_id"] if wish else None
            item["wishlist_status"] = wish["status"] if wish else None
            # Auto-enrich newly owned games that have not been enriched yet so
            # boxart, screenshots, developer, rating, and summary appear without
            # manual intervention.
            if item.get("owned") and can_enrich:
                if item.get("enrichment_state") in (None, "", "pending"):
                    to_enrich.append(int(item["id"]))
                elif not item["boxart_path"]:
                    # matched or not, an owned game with no cached boxart asks
                    # the art chain again for what it lacks (a remote cover
                    # alone is a hotlink the card can lose)
                    to_fill.append(int(item["id"]))

        self._queue_auto_enrich(to_enrich)
        self._queue_auto_enrich(to_fill, only_missing=True)
        pages = (total + per_page - 1) // per_page if total else 0
        return {
            "items": items,
            "total": total,
            "page": page,
            "per_page": per_page,
            "pages": pages,
        }

    def recent_import_groups(self, *, limit: int = 20) -> list[dict]:
        """Recently filed copies, one entry per game, newest first.

        A multi-disc set's discs and a game's other versions (the Zelda
        NES revisions, the Virtual Console dump) fold into one entry by
        system + clean title: ``discs`` counts the set's discs filed,
        ``versions`` the other releases. Each entry carries the art a card
        shows (boxart, else the IGDB cover, else a title screen or snap),
        from whichever of its games has it.
        """
        from core.games.organization import clean_game_title

        groups: dict[tuple[str, str], dict] = {}
        for row in self.db.recent_imports(limit=max(limit * 10, 100)):
            unit = row.get("disc_set") or row["game_name"]
            key = (row["system"], clean_game_title(unit).casefold())
            group = groups.get(key)
            if group is None:
                if len(groups) >= limit:
                    continue
                group = groups[key] = {
                    "id": row["id"],
                    "rom_id": row["rom_id"],
                    "game_id": row["game_id"],
                    "game_name": clean_game_title(unit),
                    "rom_name": row["rom_name"],
                    "system": row["system"],
                    "imported_at": row["imported_at"],
                    "size": 0,
                    "files": 0,
                    "_units": {},
                }
            group["size"] += int(row.get("size") or 0)
            group["files"] += 1
            group["_units"].setdefault(unit, set()).add(int(row["game_id"]))
        art = self.db.card_art(
            (gid for group in groups.values() for ids in group["_units"].values() for gid in ids),
            fallbacks=True,
        )
        out = []
        for group in groups.values():
            units = group.pop("_units")
            group["versions"] = len(units)
            group["discs"] = max(len(ids) for ids in units.values())
            game_ids = list(dict.fromkeys(g for ids in units.values() for g in ids))
            game_ids.remove(group["game_id"])
            game_ids.insert(0, group["game_id"])
            group["boxart_path"] = group["snap_path"] = group["cover_url"] = None
            cards = [art.get(gid, {}) for gid in game_ids]
            for card in cards:
                if "boxart" in card:
                    group["boxart_path"] = card["boxart"]
                    break
            if group["boxart_path"] is None:
                group["cover_url"] = next((c["cover_url"] for c in cards if c.get("cover_url")), None)
            if group["boxart_path"] is None and group["cover_url"] is None:
                for card in cards:
                    if "title_screen" in card or "screenshot" in card:
                        group["snap_path"] = card.get("title_screen", card.get("screenshot"))
                        break
            out.append(group)
        return out

    def _enrich_new_imports(self, report: ImportReport) -> None:
        """look up what an import just filed, now: a game added from the
        Import page used to wait for the library page to list it"""
        if report.new_game_ids and self._enrichment_available():
            self._queue_auto_enrich(report.new_game_ids, limit=None)

    def _queue_auto_enrich(
        self, game_ids: list[int], *, only_missing: bool = False, limit: int | None = 12,
    ) -> None:
        """Enrich a few games in the background, each at most once per run.

        ``only_missing`` asks only for what the record lacks and honours the
        sources' recent misses (field_state), so a game no source has art for
        doesn't spend a request every time it's on screen.
        """
        fresh = [g for g in dict.fromkeys(int(x) for x in game_ids) if g not in self._auto_enrich_queued]
        if limit is not None:
            fresh = fresh[:limit]
        if not fresh:
            return
        self._auto_enrich_queued.update(fresh)

        def _bg_enrich(gids: list[int]) -> None:
            for gid in gids:
                try:
                    if only_missing:
                        self.enrichment.enrich_game(gid, only_missing=True)
                    else:
                        self.enrich_game(gid)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Auto-enrich skipped for game %s: %s", gid, exc)

        threading.Thread(
            target=_bg_enrich,
            args=(fresh,),
            name="games-auto-enrich",
            daemon=True,
        ).start()

    def _enrichment_available(self) -> bool:
        """a metadata provider is set up to enrich with. never raises: the
        library page is a read, and a half set up (or stand-in) enrichment
        service answered it with a 500"""
        try:
            enrichment = self.enrichment
            return bool(enrichment.igdb_client.enabled or enrichment.screenscraper_client.enabled)
        except Exception:  # noqa: BLE001 - no provider: nothing to enrich with
            return False

    def game_detail(self, game_id: int) -> dict | None:
        """Everything the detail page shows for one catalog game.

        The catalog entry, its layer-2 metadata, its recorded art, and
        its roms each with owned status — owned follows the full-set
        rule, with roms_owned/roms_total carrying partial progress.
        None when the game does not exist.

        A multi-disc game is one game: any of its discs answers with the
        whole set, under the set's name and its first disc's id, every
        disc's roms (each with its disc number) and ``discs``: one entry a
        disc with whether it's filed. The wish, metadata and art are the
        set's, wherever a disc holds them.
        """
        discs = self.db.disc_set_games(int(game_id))
        if not discs:
            return None
        first = int(discs[0]["id"])
        game = self.db.get_game(first)
        if game is None:
            return None
        is_set = len(discs) > 1
        roms = []
        disc_rows = []
        for disc in discs:
            filed = True
            any_rom = False
            for rom in self.db.roms_for_game(int(disc["id"])):
                any_rom = True
                owned_file = self.db.owned_file_for_rom(rom["id"])
                filed = filed and owned_file is not None
                roms.append({**rom, "owned": owned_file is not None, "owned_file": owned_file,
                             "disc_number": int(disc["disc_number"] or 0)})
            if is_set:
                disc_rows.append({"number": int(disc["disc_number"] or 0), "game_id": int(disc["id"]),
                                  "name": disc["name"], "owned": bool(any_rom and self.db.disc_is_owned(int(disc["id"])))})
        # owned by the library's rule (a set's discs, one of a cart's byte
        # orders): this counted every rom, so GoldenEye filed as .z64 was in
        # the library and "not in library" here, with no Play button
        own = self.db.ownership(first)

        def _first_of(fetch):
            for disc in discs:
                got = fetch(int(disc["id"]))
                if got:
                    return got
            return None

        metadata = _first_of(self.db.get_metadata)
        wish = _first_of(self.db.get_wishlist_for_game)
        upgrade_reason = self.acquisition.upgrade_reason_for_game(
            int(wish["game_id"]) if wish else first,
            upgrade_policy=(wish or {}).get("upgrade_policy", "verified_and_chd"),
        )
        from core.games.addons import listing

        try:
            addons = listing(self.db, self.saves.saves_dir, first)
        except (ValueError, OSError):
            # an add-on row must never break the game page
            logger.warning("add-on summary unavailable for game %s", first, exc_info=True)
            addons = {"update_version": None, "dlc_count": 0}
        art = _first_of(self.db.list_art) or []
        if (own.get("owned") and (metadata or {}).get("enrichment_state") in (None, "", "pending")
                and self._enrichment_available()):
            # an owned game opened before anything looked it up: look it up
            # now, so a refresh shows its art (the library grid does the same)
            self._queue_auto_enrich([first])
        return {
            **game,
            **own,
            "name": (game.get("disc_set") or game["name"]) if is_set else game["name"],
            "addons": {k: addons[k] for k in ("update_version", "dlc_count")},
            "discs": disc_rows,
            "wishlisted": wish is not None,
            "wishlist_id": wish["id"] if wish else None,
            "wishlist_status": wish["status"] if wish else None,
            "wishlist_monitored": wish["monitored"] if wish else None,
            "wishlist_region_preference": wish["region_preference"] if wish else None,
            "wishlist_upgrade_policy": wish["upgrade_policy"] if wish else None,
            "upgrade_reason": upgrade_reason,
            "enrichment_state": (metadata or {}).get("enrichment_state", "pending"),
            "metadata": metadata,
            "art": art,
            "roms": roms,
        }

    def title_detail(self, system: str, title_id: str) -> dict | None:
        """Unified title page record for ``/games/<system>/<title_id>``.

        Supports both local DAT catalog ids (numeric, e.g. ``42``) and live
        IGDB ids (``igdb-12345``). When an IGDB title also exists in the local
        DAT catalog, local ownership, ROMs, art, and wishlist state are merged
        in automatically.
        """
        import json as _json

        from core.games.bios import page_bios
        from core.games.igdb import PLATFORM_LABELS
        from core.games.systems import get_system_spec

        sys_code = (system or "").strip().lower()
        sys_alias = {"gc": "gamecube", "gcn": "gamecube", "dc": "dreamcast", "ps1": "psx"}.get(
            sys_code, sys_code
        )
        sys_code = sys_alias
        raw_id = str(title_id or "").strip()
        if not raw_id:
            return None

        def _runtime_context(resolved_sys: str, gid: int | None) -> dict[str, Any]:
            spec_code = {"gamecube": "gc", "dreamcast": "dc"}.get(resolved_sys, resolved_sys)
            spec = get_system_spec(spec_code) or get_system_spec(resolved_sys)
            cores = self.cores.list_cores(system=spec_code)
            if not cores and resolved_sys != spec_code:
                cores = self.cores.list_cores(system=resolved_sys)
            bios = page_bios(spec_code, self.settings.bios_folder)
            override = self.cores.get_game_override(gid) if gid is not None else None
            return {
                "cores": cores,
                "bios": bios,
                "play_override": (
                    {
                        "core_id": override.get("core_id"),
                        "run_ahead_frames": override.get("run_ahead_frames"),
                        "crt_shader": override.get("crt_shader"),
                        "core_version_hash": override.get("core_version_hash"),
                        "core_settings": override.get("core_settings") or {},
                    }
                    if override
                    else None
                ),
                "dat_source": spec.dat_source if spec else "no-intro",
                "allows_set_extraction": bool(spec.allows_set_extraction) if spec else True,
                "extensions": list(spec.extensions) if spec else [],
            }

        is_igdb_ref = raw_id.lower().startswith("igdb-")
        igdb_id: int | None = None
        catalog_detail: dict | None = None

        if is_igdb_ref:
            try:
                igdb_id = int(raw_id.split("-", 1)[1])
            except ValueError:
                return None
            # Check if we already have this IGDB game in the local DAT catalog
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT g.id, s.code AS system FROM game_metadata m "
                    "JOIN games g ON g.id = m.game_id "
                    "JOIN game_systems s ON s.id = g.system_id "
                    "WHERE m.igdb_id = ?",
                    (igdb_id,),
                ).fetchall()
            matched_game_id: int | None = None
            for row in rows:
                if str(row["system"]).lower() == sys_code:
                    matched_game_id = int(row["id"])
                    break
            if matched_game_id is None and rows:
                matched_game_id = int(rows[0]["id"])
            if matched_game_id is not None:
                catalog_detail = self.game_detail(matched_game_id)
        else:
            try:
                game_id = int(raw_id)
            except ValueError:
                return None
            catalog_detail = self.game_detail(game_id)
            if catalog_detail is None:
                return None
            meta_igdb = (catalog_detail.get("metadata") or {}).get("igdb_id")
            if meta_igdb is not None:
                igdb_id = int(meta_igdb)

        igdb_detail: dict | None = None
        if igdb_id is not None:
            igdb = self.enrichment.igdb_client
            if igdb.enabled:
                try:
                    igdb_detail = igdb.get_game(igdb_id)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("IGDB title detail lookup failed for %s: %s", igdb_id, exc)
                    if is_igdb_ref and catalog_detail is None:
                        return None

        if catalog_detail is None and igdb_detail is None:
            return None

        if catalog_detail is not None:
            meta = catalog_detail.get("metadata") or {}
            raw_genres = meta.get("genres")
            if isinstance(raw_genres, str):
                try:
                    parsed_genres = _json.loads(raw_genres)
                    local_genres = [str(g) for g in parsed_genres] if isinstance(parsed_genres, list) else []
                except ValueError:
                    local_genres = []
            elif isinstance(raw_genres, list):
                local_genres = [str(g) for g in raw_genres]
            else:
                local_genres = []

            resolved_sys = str(catalog_detail.get("system") or sys_code or "retro").lower()
            base_systems = (igdb_detail or {}).get("systems") or [
                {"code": resolved_sys, "label": PLATFORM_LABELS.get(resolved_sys, resolved_sys.upper())}
            ]
            return {
                "source": "catalog",
                "title_id": str(catalog_detail["id"]),
                "catalog_game_id": int(catalog_detail["id"]),
                "igdb_id": igdb_id,
                "system": resolved_sys,
                "system_label": PLATFORM_LABELS.get(resolved_sys, resolved_sys.upper()),
                "name": catalog_detail["name"],
                "alternative_names": (igdb_detail or {}).get("alternative_names") or [],
                "region": catalog_detail.get("region"),
                "revision": catalog_detail.get("revision"),
                "owned": bool(catalog_detail.get("owned")),
                "roms_owned": int(catalog_detail.get("roms_owned") or 0),
                "roms_total": int(catalog_detail.get("roms_total") or 0),
                # a multi-disc game: its discs, each filed or not
                "discs": catalog_detail.get("discs") or [],
                "disc_count": int(catalog_detail.get("disc_count") or 0),
                "discs_owned": int(catalog_detail.get("discs_owned") or 0),
                # filed without a checksum check (an .rvz, no DolphinTool to read it)
                "unchecked": any(
                    bool(f.get("unchecked"))
                    for gid in {int(catalog_detail["id"]),
                                *(int(d["game_id"]) for d in catalog_detail.get("discs") or [])}
                    for f in self.db.owned_files_for_game(gid)
                ),
                "wishlisted": bool(catalog_detail.get("wishlisted")),
                "wishlist_id": catalog_detail.get("wishlist_id"),
                "wishlist_status": catalog_detail.get("wishlist_status"),
                "upgrade_reason": catalog_detail.get("upgrade_reason"),
                "enrichment_state": catalog_detail.get("enrichment_state") or "pending",
                "cover_url": (igdb_detail or {}).get("cover_url") or meta.get("cover_url"),
                "backdrop_url": (igdb_detail or {}).get("backdrop_url"),
                "artworks": (igdb_detail or {}).get("artworks") or [],
                "summary": (igdb_detail or {}).get("summary") or meta.get("summary"),
                "storyline": (igdb_detail or {}).get("storyline"),
                "genres": (igdb_detail or {}).get("genres") or local_genres,
                "themes": (igdb_detail or {}).get("themes") or [],
                "game_modes": (igdb_detail or {}).get("game_modes") or [],
                "perspectives": (igdb_detail or {}).get("perspectives") or [],
                "keywords": (igdb_detail or {}).get("keywords") or [],
                "engines": (igdb_detail or {}).get("engines") or [],
                "franchises": (igdb_detail or {}).get("franchises") or [],
                "collection_name": (igdb_detail or {}).get("collection_name"),
                "collection_games": (igdb_detail or {}).get("collection_games") or [],
                "regional_releases": (igdb_detail or {}).get("regional_releases") or [],
                "websites": (igdb_detail or {}).get("websites") or [],
                "release_date": (igdb_detail or {}).get("release_date") or meta.get("release_date"),
                "developer": (igdb_detail or {}).get("developer") or meta.get("developer"),
                "publisher": (igdb_detail or {}).get("publisher") or meta.get("publisher"),
                "rating": (igdb_detail or {}).get("rating") if igdb_detail else meta.get("rating"),
                "user_rating_count": (igdb_detail or {}).get("user_rating_count"),
                "critic_rating": (igdb_detail or {}).get("critic_rating"),
                "critic_rating_count": (igdb_detail or {}).get("critic_rating_count"),
                "total_rating": (igdb_detail or {}).get("total_rating"),
                "rating_count": (igdb_detail or {}).get("rating_count"),
                "age_rating": (igdb_detail or {}).get("age_rating") or meta.get("age_rating"),
                "max_players_offline": (
                    (igdb_detail or {}).get("max_players_offline")
                    if igdb_detail and igdb_detail.get("max_players_offline") is not None
                    else meta.get("max_players_offline")
                ),
                "max_players_online": (
                    (igdb_detail or {}).get("max_players_online")
                    if igdb_detail and igdb_detail.get("max_players_online") is not None
                    else meta.get("max_players_online")
                ),
                "coop": bool((igdb_detail or {}).get("coop") or meta.get("coop")),
                "splitscreen": bool((igdb_detail or {}).get("splitscreen") or meta.get("splitscreen")),
                "systems": base_systems,
                "screenshots": (igdb_detail or {}).get("screenshots") or [],
                "videos": (igdb_detail or {}).get("videos") or [],
                "similar_games": (igdb_detail or {}).get("similar_games") or [],
                "art": catalog_detail.get("art") or [],
                "roms": catalog_detail.get("roms") or [],
                "metadata": meta,
                **_runtime_context(resolved_sys, int(catalog_detail["id"])),
            }

        assert igdb_detail is not None
        igdb_systems = igdb_detail.get("systems") or []
        resolved_sys = (
            sys_code
            if sys_code in PLATFORM_LABELS
            else (igdb_systems[0]["code"] if igdb_systems else (sys_code or "retro"))
        )
        return {
            "source": "igdb",
            "title_id": f"igdb-{igdb_detail['igdb_id']}",
            "catalog_game_id": None,
            "igdb_id": igdb_detail["igdb_id"],
            "system": resolved_sys,
            "system_label": PLATFORM_LABELS.get(resolved_sys, resolved_sys.upper()),
            "name": igdb_detail["name"],
            "alternative_names": igdb_detail.get("alternative_names") or [],
            "region": None,
            "revision": None,
            "owned": False,
            "roms_owned": 0,
            "roms_total": 0,
            "wishlisted": False,
            "wishlist_id": None,
            "wishlist_status": None,
            "upgrade_reason": None,
            "enrichment_state": "igdb_live",
            "cover_url": igdb_detail.get("cover_url"),
            "backdrop_url": igdb_detail.get("backdrop_url"),
            "artworks": igdb_detail.get("artworks") or [],
            "summary": igdb_detail.get("summary"),
            "storyline": igdb_detail.get("storyline"),
            "genres": igdb_detail.get("genres") or [],
            "themes": igdb_detail.get("themes") or [],
            "game_modes": igdb_detail.get("game_modes") or [],
            "perspectives": igdb_detail.get("perspectives") or [],
            "keywords": igdb_detail.get("keywords") or [],
            "engines": igdb_detail.get("engines") or [],
            "franchises": igdb_detail.get("franchises") or [],
            "collection_name": igdb_detail.get("collection_name"),
            "collection_games": igdb_detail.get("collection_games") or [],
            "regional_releases": igdb_detail.get("regional_releases") or [],
            "websites": igdb_detail.get("websites") or [],
            "release_date": igdb_detail.get("release_date"),
            "developer": igdb_detail.get("developer"),
            "publisher": igdb_detail.get("publisher"),
            "rating": igdb_detail.get("rating"),
            "user_rating_count": igdb_detail.get("user_rating_count"),
            "critic_rating": igdb_detail.get("critic_rating"),
            "critic_rating_count": igdb_detail.get("critic_rating_count"),
            "total_rating": igdb_detail.get("total_rating"),
            "rating_count": igdb_detail.get("rating_count"),
            "age_rating": igdb_detail.get("age_rating"),
            "max_players_offline": igdb_detail.get("max_players_offline"),
            "max_players_online": igdb_detail.get("max_players_online"),
            "coop": bool(igdb_detail.get("coop")),
            "splitscreen": bool(igdb_detail.get("splitscreen")),
            "systems": igdb_systems,
            "screenshots": igdb_detail.get("screenshots") or [],
            "videos": igdb_detail.get("videos") or [],
            "similar_games": igdb_detail.get("similar_games") or [],
            "art": [],
            "roms": [],
            "metadata": None,
            **_runtime_context(resolved_sys, None),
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
        source = Path(source_folder).resolve()
        if not source.is_dir():
            raise ValueError(f"import folder is not a directory: {source_folder}")
        from core.games.systems import get_system_spec

        spec = get_system_spec(system)
        canonical_system = spec.code if spec is not None else system
        if canonical_system != "auto":
            self.ensure_system_dat(canonical_system)
        inbox = self.settings.import_folder
        move = bool(inbox and source == Path(inbox).resolve())
        if move and Path(library_root).resolve().is_relative_to(source):
            raise ValueError("Choose separate library and import folders.")
        report = import_folder(self.db, source, library_root, canonical_system,
                               exclusions=self.settings.scan_exclusions, move=move,
                               template=self.settings.organization_template,
                               colon_replacement=self.settings.colon_replacement)
        self._enrich_new_imports(report)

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
            "moved": len(report.moved),
            "warnings": report.warnings,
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

    def preview_import(
        self,
        source_folder: str | Path,
        system: str = "snes",
        *,
        progress=None,
        should_stop=None,
        phase=None,
    ) -> dict:
        """Read-only dry-run hash scan of a ROM folder before filing anything.

        Hashes every ROM/zip entry in ``source_folder`` against ``system``'s
        DAT catalog without copying, moving, or writing a single file.
        """
        source = Path(source_folder).resolve()
        if not source.is_dir():
            raise ValueError(f"import folder is not a directory: {source_folder}")
        from core.games.systems import get_system_spec

        spec = get_system_spec(system)
        canonical_system = spec.code if spec is not None else system
        if phase is not None:
            phase("Preparing the catalog")
        if canonical_system != "auto":
            self.ensure_system_dat(canonical_system)
        if phase is not None:
            phase("Hashing and matching")
        results = scan_folder(
            self.db,
            source,
            canonical_system,
            exclusions=self.settings.scan_exclusions,
            progress=progress,
            should_stop=should_stop,
        )
        items: list[dict] = []
        counts = {
            "total": len(results),
            "verified": 0,
            "addon": 0,
            "already_owned": 0,
            "bad_dump": 0,
            "hack": 0,
            "translation": 0,
            "trained": 0,
            "unknown": 0,
            "sheet": 0,
        }
        from core.games.cue_sheets import attach as attach_sheets
        from core.games.import_review import review

        # a .cue goes with its tracks when they all verified as one game
        attach_sheets(results, "verified")

        for res in results:
            already_owned = False
            if res.status == "verified" and res.rom_id is not None:
                already_owned = self.db.owned_file_for_rom(res.rom_id) is not None
            effective_status = "already_owned" if already_owned else res.status
            if effective_status in counts:
                counts[effective_status] += 1
            items.append({
                "system": res.system or (system if system != "auto" else None),
                "filename": res.path.name,
                "entry": res.entry_name,
                "status": effective_status,
                "raw_status": res.status,
                "reason": res.reason,
                "game_id": res.game_id,
                "game_name": res.game_name,
                "rom_name": res.rom_name,
                "region": res.region,
                "revision": res.revision,
                "header_stripped": bool(res.header_stripped),
                "size": res.hashes.size if res.hashes else None,
                "sha1": res.hashes.sha1 if res.hashes else None,
                "crc32": res.hashes.crc32 if res.hashes else None,
                **(review(self.db, source, res) if res.status not in ("verified", "addon", "sheet") else {}),
            })
        return {
            "system": system,
            "library_folder_configured": bool(self.settings.library_folder),
            "counts": counts,
            "items": items,
        }

    def list_unverified_files(self, *, system: str | None = None) -> list[dict]:
        """List loose/unverified ROM files (never exposing absolute server paths)."""
        sql = (
            "SELECT u.id, u.game_id, u.path, u.classification, u.size, u.sha1, u.discovered_at, "
            "s.code AS system, s.name AS system_name, g.name AS game_name "
            "FROM game_unverified_files u "
            "JOIN games g ON g.id = u.game_id "
            "JOIN game_systems s ON s.id = g.system_id"
        )
        params: list = []
        if system:
            sql += " WHERE s.code = ?"
            params.append(system)
        sql += " ORDER BY u.discovered_at DESC, u.id DESC LIMIT 200"
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": int(r["id"]),
                "game_id": int(r["game_id"]) if r["game_id"] is not None else None,
                "game_name": r["game_name"],
                "system": r["system"],
                "system_name": r["system_name"],
                "filename": Path(str(r["path"] or "")).name or None,
                "size": r["size"],
                "sha1": r["sha1"],
                "reason": r["classification"],
                "added_at": r["discovered_at"],
            }
            for r in rows
        ]

    def delete_unverified_file(self, item_id: int) -> bool:
        with self.db.connect() as conn:
            cur = conn.execute("DELETE FROM game_unverified_files WHERE id = ?", (int(item_id),))
            conn.commit()
            return cur.rowcount > 0

    def ingest_dat(self, dat_path: str | Path, system: str | None = None) -> dict:
        """Parse a DAT file and replace that system's catalog with it.

        The system is derived from the DAT header unless ``system``
        overrides it. Returns the stored counts plus the system code.
        """
        parsed = dat_module.parse_dat(dat_path)
        code = system or parsed.system_code
        system_id = self.db.upsert_system(code, parsed.system_name, dat_source=dat_source_for(code))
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
        watchlist_res = self.watchlist.scan_and_wishlist(system_code=code)
        logger.info(
            "Ingested DAT %s as %s: %d games, %d roms (watchlist new=%d)",
            dat_path, code, game_count, rom_count, watchlist_res["wishlisted_new"],
        )
        return {"system": code, "games": game_count, "roms": rom_count}

    def _find_local_dat(self, spec) -> Path | None:
        """Look for an existing .dat/.xml for ``spec`` in custom dat_folder or config/games_dats."""
        candidates: list[Path] = []
        if self.settings.dat_folder:
            candidates.append(Path(self.settings.dat_folder))
        candidates.append(Path("config/games_dats"))

        wanted_stems = {spec.code.lower()} | {h.lower() for h in spec.dat_headers}
        for root in candidates:
            if not root.is_dir():
                continue
            direct = root / f"{spec.code}.dat"
            if direct.is_file():
                return direct
            for ext in ("*.dat", "*.xml"):
                for path in root.glob(ext):
                    if _dat_stem_matches(path.stem, wanted_stems):
                        return path
        return None

    def ensure_system_dat(self, system: str, *, force: bool = False) -> dict:
        """Ensure a system's No-Intro/Redump DAT catalog is ingested.

        DATs need zero user setup (docs/design-games.md §3): if a system has
        no catalog rows yet, SoulSync checks the user's custom DAT folder and
        local cache, then downloads the official DAT from libretro-database
        and upserts it safely without touching existing wishlist/owned rows.
        """
        from core.games.systems import get_system_spec

        spec = get_system_spec(system)
        if spec is None:
            return {"system": system, "synced": False, "already_ingested": False}

        code = spec.code
        existing_sid = self.db.system_id_for_code(code)
        if existing_sid is not None and not force:
            counts = self.db.catalog_counts(existing_sid)
            if counts["roms"] > 0:
                return {
                    "system": code,
                    "synced": False,
                    "already_ingested": True,
                    "games": counts["games"],
                    "roms": counts["roms"],
                }

        with _DAT_SYNC_LOCK:
            existing_sid = self.db.system_id_for_code(code)
            if existing_sid is not None and not force:
                counts = self.db.catalog_counts(existing_sid)
                if counts["roms"] > 0:
                    return {
                        "system": code,
                        "synced": False,
                        "already_ingested": True,
                        "games": counts["games"],
                        "roms": counts["roms"],
                    }

            dat_path = None if force else self._find_local_dat(spec)
            if dat_path is None:
                cache_dir = (
                    Path(self.settings.dat_folder)
                    if self.settings.dat_folder
                    else Path("config/games_dats")
                )
                try:
                    dat_path = dat_module.download_system_dat(spec, cache_dir, http=self._http)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Auto-DAT fetch failed for %s: %s", code, exc)
                    raise ValueError(
                        f"Could not fetch DAT catalog for {spec.name} ({code}): {exc}"
                    ) from exc

            parsed = dat_module.parse_dat(dat_path)
            system_id = self.db.upsert_system(code, spec.name, dat_source=spec.dat_source)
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
            game_count, rom_count = self.db.sync_system_catalog(system_id, games)
        logger.info(
            "Auto-synced DAT for %s (%s): %d games, %d roms",
            code, dat_path.name, game_count, rom_count,
        )
        # after the lock: a scan searches and downloads, minutes in which no
        # other console's list could come in
        try:
            self.watchlist.scan_and_wishlist(system_code=code)
        except Exception:  # noqa: BLE001
            logger.warning("watchlist scan after the %s catalog failed", code, exc_info=True)
        return {
            "system": code,
            "synced": True,
            "already_ingested": False,
            "games": game_count,
            "roms": rom_count,
        }

    def sync_dats(self, *, system: str | None = None, force: bool = False) -> dict:
        """Sync one system's DAT or all supported retro systems."""
        from core.games.systems import SYSTEM_SPECS

        if system:
            res = self.ensure_system_dat(system, force=force)
            return {"systems": [res], "synced_count": 1 if res.get("synced") else 0}

        results = []
        synced = 0
        errors: list[dict] = []
        for spec in SYSTEM_SPECS:
            try:
                r = self.ensure_system_dat(spec.code, force=force)
                results.append(r)
                if r.get("synced"):
                    synced += 1
            except Exception as exc:  # noqa: BLE001
                errors.append({"system": spec.code, "error": str(exc)})
        return {"systems": results, "synced_count": synced, "errors": errors}

    def scan(self, folder: str | Path, system: str = "snes") -> list[ScanResult]:
        """Identify/classify every ROM file under a folder."""
        return scan_folder(self.db, folder, system, exclusions=self.settings.scan_exclusions)

    def import_folder(
        self, source_folder: str | Path, library_root: str | Path, system: str = "snes"
    ) -> ImportReport:
        """File every verified dump from a folder into the library."""
        report = import_folder(self.db, source_folder, library_root, system, exclusions=self.settings.scan_exclusions)
        self._enrich_new_imports(report)
        from core.games import events as game_events

        game_events.publish("games_rom_imported", {
            "system": system,
            "verified": len(report.imported) + len(report.already_present),
            "unverified": len(report.skipped) + len(report.failed),
        })
        return report

    def catalog_counts(self, system: str = "snes") -> dict:
        """Known-universe size for a system (games/roms in the catalog)."""
        system_id = self.db.system_id_for_code(system)
        if system_id is None:
            return {"games": 0, "roms": 0}
        return self.db.catalog_counts(system_id)
