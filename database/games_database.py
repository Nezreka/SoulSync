"""SoulSync — GAMES side database (database/games_library.db).

ISOLATION CONTRACT: this module owns a SEPARATE SQLite file from the music
and video libraries and imports NOTHING from their database layers. Music
and video code never imports this; this never imports them. A migration
bug, corruption, or reset here cannot touch music or video data, and the
sides never contend for the same write lock.

Conventions mirror database/video_database.py on purpose (so the sides
feel the same operationally) — WAL journal, foreign keys ON, a 30s busy
timeout, Row factory, a once-per-process init guard, and PRAGMA
user_version as a schema backstop — but the implementations are
independent.

The schema itself lives alongside this file in games_schema.sql and is
executed verbatim on first init. P0 brought the layer-1 identity catalog
(docs/design-games.md §3): systems, games, and roms as published by the
DATs. P1a adds the side's settings store, owned-file records, layer-2
metadata, and art records — all as new IF NOT EXISTS tables, so a P0
database picks them up on its next init untouched.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from pathlib import Path

from database import connection_pool
from utils.logging_config import get_logger

logger = get_logger("games_database")

_DEFAULT_DB_PATH = "database/games_library.db"
_SCHEMA_FILE = Path(__file__).with_name("games_schema.sql")

# Bump when games_schema.sql changes in a way worth recording. Stored in
# PRAGMA user_version as a backstop indicator (nothing gates on it yet).
# v2: P1a tables (game_settings, game_owned_files, game_metadata, game_art).
# v3: P2 acquisition tables (game_wishlist, game_unverified_files,
#     game_downloads, game_download_jobs).
# v4: Watchlist + P3/P4 play, cores, saves, sessions, chat, controllers, permissions.
# v5: game_metadata.age_rating (ESRB/PEGI content rating for per-profile filtering).
# v6: game_watchlist.config_json (per-item watchlist scan rule overrides).
# v7: games.catalog_source ('dat' vs 'wishlist' so wishlist-only IGDB stubs never appear in Library).
# v8: game_downloads.ref_key (the candidate a download came from: one that failed
#     verification is never grabbed again for that game).
# v9: games.disc_set / disc_number (a multi-disc game is one game: owned when
#     every disc is, listed once) and game_roms.alt_group (an N64 cart's
#     .z64 / .v64 / .n64 are one rom: GoldenEye with its .z64 read "partial").
# v10: Instant Resume rows that hold a placeholder, not a state (a failed
#      save wrote one; it was the newest, so the game started fresh) go
# v11: game_owned_files.unchecked (an .rvz kept without a checksum check:
#      DolphinTool isn't installed to read it).
# v12: game_downloads.cleared (a finished download cleared from the list; a
#      failed check is kept cleared, not deleted: it's what stops that release
#      being grabbed again).
# v13: game_scan_cache (a scanned file's hashes while it's unchanged, #2735).
# v14: game_owned_files.external + archive_member (a collection indexed in
#      place, read-only, a rom inside a zip played from it, #2738 #2739).
# v15: game_systems.dat_synced_at (#2772); saved collections and durable
#      jobs live in database/games_jobs.py (#2766 #2774 #2775).
# v16: game_field_state + its lock triggers, game_media_refs, game_import_links
#      (metadata migration, source priority, field locks, media in place,
#      #2776-#2781).
# v17: game_downloads stall clock (progress_at, progress_mark,
#      stuck_since, stuck_kind, stall_snoozed_until), blocklisted (a release
#      given up on as stalled is never grabbed again for that game),
#      attempt (which try of one search this is), last_checked_at + clock_unit
#      (downtime isn't stuck time; percent and byte clocks never mix),
#      skipped_by_user (a "Try another release" skip, not a stall), and
#      game_wishlist.stall_floor_id (the attempt cap counts a wish's stalled
#      releases since it last waited for a new one).
# v18: game add-ons (codex).
# v19: game_wishlist.grab_count / search_misses / stopped_reason / stopped_at
#      and game_wish_blocklist (a wish's attempt budget, its search wait and
#      what failed for it, never tried again: the Dec 17 Zelda loop).
# v20: a NES rom's .nes and .unh (headerless) forms are one alt group, so
#      a game with either filed is owned (the Dec 17 Zelda regrab loop).
# v21: game_remote_hosts for PC/Steam (Moonlight/Sunshine) and PS5/PS4 (Chiaki) bridges.
# v22: game_remote_accounts and game_remote_players: a console paired for more
#      than one PSN account, and who plays it as whom.
# v24: a disc named after its own part is with its set (it was in none, and never
#      listed); an index on game_metadata.igdb_id.
# v25: the placeholders of v10 again: a game that never came up left one over
#      its Instant Resume when its session was put away. and
#      game_save_states.save_sha256 (which of the two is newer, the Instant
#      Resume or the game's own save).
# v26: game_sessions.stopped, why a game stopped by itself.
SCHEMA_VERSION = 26

_init_lock = threading.Lock()
_initialized_paths: set[str] = set()


def _require_bare_rom_name(name: str) -> None:
    """Reject a DAT rom name that is not a bare filename.

    Rom names become filesystem paths when verified dumps are filed
    into the library, so anything carrying a directory component —
    ``sub/rom.sfc``, ``../rom.sfc``, an absolute path — is refused at
    ingest instead of escaping the library root at import time.
    """
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or Path(name).name != name
        or Path(name).is_absolute()
    ):
        raise ValueError(f"DAT rom name is not a bare filename: {name!r}")


def _stamp_dat_synced(conn: sqlite3.Connection, system_id: int) -> None:
    import time

    conn.execute("UPDATE game_systems SET dat_synced_at = ? WHERE id = ?", (time.time(), int(system_id)))


def default_path() -> str:
    """Where the games db lives when nobody passed a path.

    GAMES_DATABASE_PATH wins, else beside the music db (DATABASE_PATH), like
    player.db. In Docker that is the /app/data volume: the old default,
    /app/database, is inside the image, where the app can't write and nothing
    survives a recreate (#2708). One still at the old default is moved at
    start (core/data_dir.py), never used where it is: on a native install
    that folder is the app folder, which an update replaces.
    """
    from core.data_dir import games_db_path

    return games_db_path()


class GamesDatabase:
    """Connection + schema manager for the isolated games catalog DB."""

    def __init__(self, database_path: str | None = None):
        # Honour the env override (Docker mounts) the same way the other
        # sides do, but under a DISTINCT variable so the databases never
        # collide.
        if database_path is None or database_path == _DEFAULT_DB_PATH:
            from core.data_dir import refuse_fresh_db
            database_path = default_path()
            refuse_fresh_db("games", database_path)
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_once()

    # ── connection ──────────────────────────────────────────────────────
    def _get_connection(self) -> sqlite3.Connection:
        """A connection for one operation. It behaves like a new one; under the
        hood an idle one is reused (database/connection_pool.py). Opening one cost
        2.5 ms, and a wishlist of 300 opened 2,100: 5 seconds for the page."""
        return connection_pool.acquire(self.database_path, self._open_connection)

    def _open_connection(self, check_same_thread: bool = True) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.database_path), timeout=30.0, check_same_thread=check_same_thread)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 30000")  # 30s
            conn.execute("PRAGMA foreign_keys = ON")
            # the mode is in the file: setting it takes a lock, reading it doesn't
            if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
                conn.execute("PRAGMA journal_mode = WAL")
        except Exception:
            conn.close()
            raise
        return conn

    def connect(self) -> sqlite3.Connection:
        """Public connection factory — caller owns closing it.

        ``with db.connect() as conn:`` commits on success and rolls back
        on error, but a sqlite3 connection's context manager does NOT
        close it — the caller still owns closing.
        """
        return self._get_connection()

    # ── init ────────────────────────────────────────────────────────────
    def _initialize_once(self) -> None:
        key = str(self.database_path.resolve())
        with _init_lock:
            if key in _initialized_paths:
                return
            self._initialize_database()
            _initialized_paths.add(key)

    def _initialize_database(self) -> None:
        schema = _SCHEMA_FILE.read_text(encoding="utf-8")
        conn = self._get_connection()
        try:
            # The version the file already carries, read BEFORE the
            # schema runs (the video_database.py pattern): data
            # migrations gate on it, and the stamp below never moves a
            # version backwards — a newer database opened by older
            # code keeps the version it arrived with.
            prev_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            conn.executescript(schema)
            self._run_data_migrations(conn, prev_version)
            conn.execute(
                f"PRAGMA user_version = {max(prev_version, int(SCHEMA_VERSION))}"
            )
            conn.commit()
            logger.info(
                "Games database ready at %s (schema v%d)",
                self.database_path, SCHEMA_VERSION,
            )
        except Exception:
            conn.rollback()
            logger.exception("Failed to initialize games database at %s", self.database_path)
            raise
        finally:
            conn.close()

    @staticmethod
    def _run_data_migrations(conn: sqlite3.Connection, prev_version: int) -> None:
        """One-time additive schema / data fixes, gated on PRAGMA user_version."""
        cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_metadata)").fetchall()
        }
        if "age_rating" not in cols:
            conn.execute("ALTER TABLE game_metadata ADD COLUMN age_rating TEXT")
        # a game held to one version of its core, and its own core settings
        ov_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_overrides)").fetchall()
        }
        for col in ("core_version_hash", "core_settings_json"):
            if col not in ov_cols:
                conn.execute(f"ALTER TABLE game_overrides ADD COLUMN {col} TEXT")
        wl_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_watchlist)").fetchall()
        }
        if "config_json" not in wl_cols:
            conn.execute("ALTER TABLE game_watchlist ADD COLUMN config_json TEXT")
        dl_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_downloads)").fetchall()
        }
        if "ref_key" not in dl_cols:
            conn.execute("ALTER TABLE game_downloads ADD COLUMN ref_key TEXT")
        if "cleared" not in dl_cols:
            conn.execute(
                "ALTER TABLE game_downloads ADD COLUMN cleared INTEGER NOT NULL DEFAULT 0"
            )
        # the stall clock lives on the row, in wall-clock time: a restart
        # used to start it again, so a dead torrent waited forever
        if "progress_at" not in dl_cols:
            # the first start with the stall clock: an hour before anything is
            # given up on, so an upgrade never sweeps away downloads at once
            import time as _time

            conn.execute(
                "INSERT INTO game_settings (key, value) VALUES ('stall_grace_until', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(_time.time() + 3600),),
            )
        for col, ddl in (
            ("progress_at", "REAL"),
            ("progress_mark", "REAL"),
            ("stuck_since", "REAL"),
            ("stuck_kind", "TEXT"),
            ("stall_snoozed_until", "REAL"),
            ("blocklisted", "INTEGER NOT NULL DEFAULT 0"),
            ("attempt", "INTEGER NOT NULL DEFAULT 1"),
            ("last_checked_at", "REAL"),
            ("clock_unit", "TEXT"),
            ("skipped_by_user", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col not in dl_cols:
                conn.execute(f"ALTER TABLE game_downloads ADD COLUMN {col} {ddl}")
        wish_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_wishlist)").fetchall()
        }
        if "stall_floor_id" not in wish_cols:
            conn.execute(
                "ALTER TABLE game_wishlist ADD COLUMN stall_floor_id INTEGER NOT NULL DEFAULT 0"
            )
        # v18: the wish's attempt budget, its doubling search wait and why it
        # stopped (core/games/acq_guard.py)
        for col, ddl in (
            ("grab_count", "INTEGER NOT NULL DEFAULT 0"),
            ("search_misses", "INTEGER NOT NULL DEFAULT 0"),
            ("stopped_reason", "TEXT"),
            ("stopped_at", "TEXT"),
        ):
            if col not in wish_cols:
                conn.execute(f"ALTER TABLE game_wishlist ADD COLUMN {col} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_game_downloads_ref ON game_downloads (ref_key)")
        game_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(games)").fetchall()
        }
        if "title_id" not in game_cols:
            conn.execute("ALTER TABLE games ADD COLUMN title_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_title_id ON games(system_id,title_id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS game_addons (
                id INTEGER PRIMARY KEY,
                game_id INTEGER REFERENCES games(id) ON DELETE SET NULL,
                system_code TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('update','dlc')),
                title_id TEXT NOT NULL, content_id TEXT NOT NULL, version TEXT NOT NULL,
                name TEXT NOT NULL, size INTEGER NOT NULL, path TEXT NOT NULL,
                license_path TEXT, enabled INTEGER NOT NULL DEFAULT 1, error TEXT,
                UNIQUE(system_code,content_id,version)
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_game_addons_game ON game_addons(game_id)")
        if "disc_set" not in game_cols:
            conn.execute("ALTER TABLE games ADD COLUMN disc_set TEXT")
        if "disc_number" not in game_cols:
            conn.execute("ALTER TABLE games ADD COLUMN disc_number INTEGER NOT NULL DEFAULT 0")
        rom_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_roms)").fetchall()
        }
        if "alt_group" not in rom_cols:
            conn.execute("ALTER TABLE game_roms ADD COLUMN alt_group TEXT")
        owned_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_owned_files)").fetchall()
        }
        if "unchecked" not in owned_cols:
            conn.execute(
                "ALTER TABLE game_owned_files ADD COLUMN unchecked INTEGER NOT NULL DEFAULT 0"
            )
        if "external" not in owned_cols:
            conn.execute(
                "ALTER TABLE game_owned_files ADD COLUMN external INTEGER NOT NULL DEFAULT 0"
            )
        if "archive_member" not in owned_cols:
            conn.execute("ALTER TABLE game_owned_files ADD COLUMN archive_member TEXT")
        state_cols = {r["name"] for r in conn.execute("PRAGMA table_info(game_save_states)").fetchall()}
        if "save_sha256" not in state_cols:
            conn.execute("ALTER TABLE game_save_states ADD COLUMN save_sha256 TEXT")
        if "stopped" not in {r["name"] for r in conn.execute("PRAGMA table_info(game_sessions)")}:
            conn.execute("ALTER TABLE game_sessions ADD COLUMN stopped TEXT")
        sys_cols = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(game_systems)").fetchall()
        }
        if "dat_synced_at" not in sys_cols:
            # when the catalog last came from a DAT: an old one is offered a
            # refresh before indexing (#2772). unknown (NULL) is never "old"
            conn.execute("ALTER TABLE game_systems ADD COLUMN dat_synced_at REAL")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_games_disc_set ON games(system_id, disc_set)")
        if prev_version < 9:
            refresh_catalog_groups(conn)
        if prev_version < 25:
            _drop_placeholder_states(conn)
        if 9 <= prev_version < 24:
            # a NES game's .nes and .unh are one rom (v20), a disc with its own
            # subtitle is with its set (v24)
            refresh_catalog_groups(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_game_metadata_igdb ON game_metadata(igdb_id)")
        # The rating cap should never read summaries for the entire catalog.
        conn.execute("CREATE INDEX IF NOT EXISTS idx_game_metadata_age ON game_metadata(age_rating)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_game_owned_imported ON game_owned_files(imported_at)")
        # downloads saved under a console alias ("gamecube" for "gc") looked
        # for a catalog that doesn't exist and failed every verify. cheap and
        # idempotent, so it runs every start
        from core.games.systems import _CODE_ALIASES

        for alias, code in _CODE_ALIASES.items():
            conn.execute(
                "UPDATE game_downloads SET system_code = ? WHERE system_code = ?", (code, alias)
            )
        # field locks hold on every write path, old ones too (#2780)
        from core.games.field_state import install_lock_triggers

        fs_cols = {r["name"] for r in conn.execute("PRAGMA table_info(game_field_state)").fetchall()}
        if "tried_at" not in fs_cols:
            conn.execute("ALTER TABLE game_field_state ADD COLUMN tried_at TEXT")

        install_lock_triggers(conn)
        if "catalog_source" not in game_cols:
            conn.execute(
                "ALTER TABLE games ADD COLUMN catalog_source TEXT NOT NULL DEFAULT 'dat'"
            )
            # Backfill any previously created 0-ROM wishlist tracking stubs so they
            # stop appearing as unowned Library entries.
            conn.execute(
                "UPDATE games SET catalog_source = 'wishlist' "
                "WHERE id NOT IN (SELECT DISTINCT game_id FROM game_roms) "
                "AND id IN (SELECT game_id FROM game_wishlist)"
            )
        return None

    # ── catalog writes ──────────────────────────────────────────────────
    def upsert_system(self, code: str, name: str, dat_source: str = "no-intro") -> int:
        """Insert or refresh a system row; returns its id."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_systems (code, name, dat_source) VALUES (?, ?, ?) "
                "ON CONFLICT(code) DO UPDATE SET name = excluded.name, dat_source = excluded.dat_source",
                (code, name, dat_source),
            )
            row = conn.execute("SELECT id FROM game_systems WHERE code = ?", (code,)).fetchone()
            conn.commit()
        return int(row["id"])

    def system_id_for_code(self, code: str) -> int | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id FROM game_systems WHERE code = ?", (code,)).fetchone()
        return int(row["id"]) if row else None

    def replace_system_catalog(self, system_id: int, games: list[dict]) -> tuple[int, int]:
        """Replace a system's whole catalog with a freshly parsed DAT.

        A DAT update redefines the known universe for the system, so the
        old rows go (roms cascade) and the new set lands in one
        transaction. ``games`` items carry name/region/revision plus a
        ``roms`` list of name/size/crc32/md5/sha1 dicts. Returns
        (games stored, roms stored).

        Raises ValueError — before anything is deleted — on an empty
        game list (a zero-game DAT must never wipe a catalog), on a rom
        name that is not a bare filename (rom names become filesystem
        paths at import time), and on duplicate names inside the DAT
        (surfaced from the schema's uniqueness rules in plain terms).
        """
        if not games:
            raise ValueError("refusing to replace a catalog with an empty DAT")
        for game in games:
            for rom in game.get("roms", []):
                _require_bare_rom_name(rom["name"])
        rom_count = 0
        try:
            with self.connect() as conn:
                conn.execute("DELETE FROM games WHERE system_id = ?", (system_id,))
                for game in games:
                    cursor = conn.execute(
                        "INSERT INTO games (system_id, name, region, revision) VALUES (?, ?, ?, ?)",
                        (system_id, game["name"], game.get("region"), game.get("revision")),
                    )
                    game_id = int(cursor.lastrowid)
                    for rom in game.get("roms", []):
                        conn.execute(
                            "INSERT INTO game_roms (game_id, name, size, crc32, md5, sha1) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (game_id, rom["name"], rom.get("size"), rom.get("crc32"),
                             rom.get("md5"), rom.get("sha1")),
                        )
                        rom_count += 1
                refresh_catalog_groups(conn, system_id)
                _stamp_dat_synced(conn, system_id)
                conn.commit()
        except sqlite3.IntegrityError as error:
            raise ValueError(f"DAT contains duplicate names: {error}") from error
        return len(games), rom_count

    def sync_system_catalog(self, system_id: int, games: list[dict]) -> tuple[int, int]:
        """Upsert a system's DAT catalog without deleting existing wishlist/owned rows.

        Used when auto-syncing or updating official No-Intro/Redump DATs so
        existing ``game_wishlist``, ``game_owned_files``, ``game_metadata``,
        and ``game_art`` links are preserved, and any previously created
        wishlist stub matching a DAT entry is promoted to ``catalog_source='dat'``.
        """
        if not games:
            raise ValueError("refusing to sync a catalog with an empty DAT")
        for game in games:
            for rom in game.get("roms", []):
                _require_bare_rom_name(rom["name"])
        rom_count = 0
        with self.connect() as conn:
            _follow_renames(conn, system_id, games)
            for game in games:
                conn.execute(
                    "INSERT INTO games (system_id, name, region, revision, catalog_source) "
                    "VALUES (?, ?, ?, ?, 'dat') "
                    "ON CONFLICT(system_id, name) DO UPDATE SET "
                    "region = COALESCE(excluded.region, games.region), "
                    "revision = COALESCE(excluded.revision, games.revision), "
                    "catalog_source = 'dat'",
                    (system_id, game["name"], game.get("region"), game.get("revision")),
                )
                row = conn.execute(
                    "SELECT id FROM games WHERE system_id = ? AND name = ?",
                    (system_id, game["name"]),
                ).fetchone()
                game_id = int(row["id"])
                for rom in game.get("roms", []):
                    conn.execute(
                        "INSERT INTO game_roms (game_id, name, size, crc32, md5, sha1) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(game_id, name) DO UPDATE SET "
                        "size = excluded.size, crc32 = excluded.crc32, "
                        "md5 = excluded.md5, sha1 = excluded.sha1",
                        (
                            game_id,
                            rom["name"],
                            rom.get("size"),
                            rom.get("crc32"),
                            rom.get("md5"),
                            rom.get("sha1"),
                        ),
                    )
                    rom_count += 1
            refresh_catalog_groups(conn, system_id)
            _stamp_dat_synced(conn, system_id)
            conn.commit()
        return len(games), rom_count

    # ── catalog reads ───────────────────────────────────────────────────
    def find_rom(
        self,
        system_id: int,
        *,
        sha1: str | None = None,
        md5: str | None = None,
        crc32: str | None = None,
        size: int | None = None,
    ) -> dict | None:
        """Exact-hash lookup of a rom within one system.

        Identity is decided by the STRONGEST hash the candidate
        carries: SHA1 first, then MD5, then CRC32+size (a CRC alone is
        too weak to identify a dump). The strongest hash is the only
        lookup key — if it matches no row, the candidate does not
        verify, full stop; a weaker hash never gets a vote (a forged
        CRC32 must not rescue a file whose SHA1 is unknown). When the
        strongest hash does find a row, every other hash the candidate
        carries must agree with that same row (where the row carries
        it), or the candidate is not this rom. There is deliberately
        no fuzzy path — an unmatched hash is not this rom.
        """
        if sha1:
            clause, params = "r.sha1 = ?", (sha1.lower(),)
        elif md5:
            clause, params = "r.md5 = ?", (md5.lower(),)
        elif crc32 and size is not None:
            clause, params = "r.crc32 = ? AND r.size = ?", (crc32.lower(), size)
        else:
            return None
        with self.connect() as conn:
            # ORDER BY r.id: two catalog roms can share the deciding
            # hash (the same dump listed under two games). Attribution
            # is then deterministic — the earliest-ingested row wins —
            # rather than whatever order SQLite happens to scan in.
            # The ambiguity is inherent to the shared hash itself.
            row = conn.execute(
                "SELECT g.id AS game_id, g.name AS game_name, g.region AS region, "
                "g.revision AS revision, r.id AS rom_id, r.name AS rom_name, r.size AS size, "
                "r.crc32 AS crc32, r.md5 AS md5, r.sha1 AS sha1 "
                "FROM game_roms r JOIN games g ON g.id = r.game_id "
                f"WHERE g.system_id = ? AND {clause} ORDER BY r.id LIMIT 1",
                (system_id, *params),
            ).fetchone()
        if row is None:
            return None
        row = dict(row)
        for field_name, candidate_value in (("sha1", sha1), ("md5", md5), ("crc32", crc32)):
            if candidate_value and row[field_name]:
                if row[field_name].lower() != candidate_value.lower():
                    return None
        if size is not None and row["size"] is not None and int(row["size"]) != size:
            return None
        return row

    def find_game_by_name(self, system_id: int, name: str) -> dict | None:
        """A catalog game by its exact DAT name (the bad-dump name check)."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, name, region, revision FROM games WHERE system_id = ? AND name = ?",
                (system_id, name),
            ).fetchone()
        return dict(row) if row else None

    def catalog_counts(self, system_id: int) -> dict:
        with self.connect() as conn:
            games = conn.execute(
                "SELECT COUNT(*) AS n FROM games "
                "WHERE system_id = ? AND COALESCE(catalog_source, 'dat') != 'wishlist'",
                (system_id,),
            ).fetchone()["n"]
            roms = conn.execute(
                "SELECT COUNT(*) AS n FROM game_roms r JOIN games g ON g.id = r.game_id "
                "WHERE g.system_id = ? AND COALESCE(g.catalog_source, 'dat') != 'wishlist'",
                (system_id,),
            ).fetchone()["n"]
        return {"games": int(games), "roms": int(roms)}

    # ── game_settings KV (mirrors video_settings in the video DB) ──────
    def get_setting(self, key: str, default=None):
        """One games-side setting (credentials live here), or ``default``."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM game_settings WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_settings (key, value, updated_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = CURRENT_TIMESTAMP",
                (key, value),
            )
            conn.commit()

    # ── catalog game reads (P1a: search + enrichment inputs) ───────────
    def get_game(self, game_id: int) -> dict | None:
        """One catalog game with its system code, or None."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT g.id, g.system_id, s.code AS system, g.name, g.region, g.revision, "
                "g.disc_set, g.disc_number, g.title_id "
                "FROM games g JOIN game_systems s ON s.id = g.system_id WHERE g.id = ?",
                (game_id,),
            ).fetchone()
        return dict(row) if row else None

    def roms_for_game(self, game_id: int) -> list[dict]:
        """The catalog roms of one game, in DAT order."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, game_id, name, size, crc32, md5, sha1 FROM game_roms "
                "WHERE game_id = ? ORDER BY id",
                (game_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def roms_with_files(self, game_ids: list[int]) -> dict[int, list[dict]]:
        """Physical ROMs in DAT order, including missing and alternative files."""
        by_game = {}
        if not game_ids:
            return by_game
        with self.connect() as conn:
            for start in range(0, len(game_ids), 400):
                page = game_ids[start:start + 400]
                marks = ",".join("?" * len(page))
                for row in conn.execute(
                    "SELECT r.id, r.game_id, r.name, r.size, r.crc32, r.md5, r.sha1, "
                    "o.id AS file_id, o.path, o.size AS file_size, o.sha1 AS file_sha1, o.imported_at "
                    "FROM game_roms r LEFT JOIN game_owned_files o ON o.rom_id = r.id "
                    f"WHERE r.game_id IN ({marks}) ORDER BY r.game_id, r.id", page):
                    owned_file = None
                    if row["file_id"] is not None:
                        owned_file = {"id": row["file_id"], "rom_id": row["id"], "path": row["path"],
                                      "size": row["file_size"], "sha1": row["file_sha1"],
                                      "imported_at": row["imported_at"]}
                    rom = {key: row[key] for key in ("id", "game_id", "name", "size", "crc32", "md5", "sha1")}
                    rom.update(owned=owned_file is not None, owned_file=owned_file)
                    by_game.setdefault(row["game_id"], []).append(rom)
        return by_game

    def list_systems(self) -> list[dict]:
        """Every catalog system, in code order."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, code, name, dat_source, dat_synced_at FROM game_systems ORDER BY code"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_games(self, system_id: int | None = None) -> list[dict]:
        """Every catalog game, each with owned/missing and enrichment state."""
        return self.search_games("", system_id=system_id, limit=None)

    def search_games(
        self,
        query: str,
        system_id: int | None = None,
        limit: int | None = 100,
        *,
        offset: int = 0,
        owned: bool | None = None,
        age_ratings: list | None = None,
    ) -> list[dict]:
        """Catalog games whose name contains ``query``.

        Matching is ASCII case-insensitive — SQLite LIKE semantics,
        nothing more (no Unicode case folding).

        Each row carries ``owned``, ``roms_owned`` and ``roms_total``
        (plus the ``rom_count`` alias of the total), and the enrichment
        state ('pending' when the game has never been attempted).
        Owned means the FULL rom set is filed (Boulder's rule,
        docs/design-games.md §3): every catalog rom of the game has a
        verified copy on file. A partially filed game — one disc of
        two — is not owned; ``roms_owned``/``roms_total`` carry its
        progress. A game with zero roms is never owned.

        ``owned`` filters on that verdict when given (True = fully
        owned only, False = everything not fully owned, partial games
        included). ``offset`` only applies alongside a ``limit`` (or
        with limit=None, where it pages from the offset to the end).
        ``age_ratings`` keeps the games with one of these ratings (None in it:
        those without one), for a profile with a rating cap.
        """
        sql = (
            "SELECT g.id, g.system_id, s.code AS system, COALESCE(g.disc_set, g.name) AS name, "
            "g.region, g.revision, "
            f"{_DISCS_TOTAL_SQL} AS disc_count, "
            f"{_DISCS_OWNED_SQL} AS discs_owned, "
            f"{_ROMS_TOTAL_SQL} AS rom_count, "
            f"{_ROMS_OWNED_SQL} AS roms_owned, "
            "COALESCE(m.enrichment_state, 'pending') AS enrichment_state, "
            "m.age_rating AS age_rating, "
            "m.igdb_id AS igdb_id, "
            "m.cover_url AS cover_url, "
            "m.release_date AS release_date, "
            "m.developer AS developer, "
            "m.publisher AS publisher, "
            "m.rating AS rating "
            "FROM games g JOIN game_systems s ON s.id = g.system_id "
            "LEFT JOIN game_metadata m ON m.game_id = g.id "
            f"WHERE {_ONE_ROW_PER_SET}"
        )
        params: list = []
        sql += _catalog_filter(params, query, system_id, owned, age_ratings)
        sql += " ORDER BY g.name"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params.extend((int(limit), int(offset)))
        elif offset:
            sql += " LIMIT -1 OFFSET ?"
            params.append(int(offset))
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        games = [dict(row) for row in rows]
        for game in games:
            game["owned"] = game["rom_count"] > 0 and game["roms_owned"] == game["rom_count"]
            game["roms_total"] = game["rom_count"]
        return games

    def count_search_games(
        self, query: str, system_id: int | None = None, *, owned: bool | None = None,
        age_ratings: list | None = None,
    ) -> int:
        """How many catalog games a search_games call would match in total."""
        # Metadata is large and optional. Count from the catalog, using
        # the rating index only when this profile has a cap.
        sql = f"SELECT COUNT(*) AS n FROM games g WHERE {_ONE_ROW_PER_SET}"
        params: list = []
        sql += _catalog_filter(params, query, system_id, owned, age_ratings, count=True)
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["n"])

    def catalog_rom_counts(self) -> dict[int, int]:
        """All catalog ROMs, including later discs, excluding wishlist placeholders."""
        with self.connect() as conn:
            return dict(conn.execute(
                "SELECT g.system_id, COUNT(*) FROM games g JOIN game_roms r ON r.game_id = g.id "
                "WHERE COALESCE(g.catalog_source, 'dat') != 'wishlist' GROUP BY g.system_id"))

    def system_stats(self, system_id: int) -> dict:
        """Catalog size, fully owned games and partially filed games on one system."""
        return self.all_system_stats(system_id).get(int(system_id)) or {
            "games": 0, "owned_games": 0, "partial_games": 0}

    def all_system_stats(self, system_id: int | None = None) -> dict[int, dict]:
        """Group filed titles in SQLite, returning at most four rows per console."""
        out: dict[int, dict] = {}
        where, args = (" AND g.system_id=?", (int(system_id),)) if system_id is not None else ("", ())
        with self.connect() as conn:
            for sid, count in conn.execute(
                "SELECT g.system_id, COUNT(*) FROM games g "
                f"WHERE {_ONE_ROW_PER_SET} AND COALESCE(g.catalog_source, 'dat') != 'wishlist' "
                f"{where} GROUP BY g.system_id", args):
                out[int(sid)] = {"games": int(count), "owned_games": 0, "partial_games": 0}
            # Once we know a set has files, only check for a missing
            # requirement. Materialize before grouping so SQLite doesn't
            # recompute this predicate for each group's output.
            filed = conn.execute(
                f"""WITH filed AS MATERIALIZED (
                        SELECT g.system_id, {_FILED_COMPLETE_SQL} AS owned,
                               COALESCE(g.catalog_source, 'dat') = 'wishlist' AS wish
                          FROM games g WHERE {_ONE_ROW_PER_SET} AND {_HAS_FILES_SQL} {where}
                    )
                    SELECT system_id, owned, wish, COUNT(*) AS n
                      FROM filed GROUP BY system_id, owned, wish""", args).fetchall()
        for f in filed:
            stats = out.setdefault(int(f["system_id"]), {"games": 0, "owned_games": 0, "partial_games": 0})
            if f["owned"]:
                stats["owned_games"] += f["n"]
                if f["wish"]:
                    stats["games"] += f["n"]
            elif not f["wish"]:
                stats["partial_games"] += f["n"]
        return out

    def age_ratings(self) -> list:
        """every rating in the catalog, None for a game without one"""
        with self.connect() as conn:
            return [None] + [r[0] for r in conn.execute(
                "SELECT DISTINCT age_rating FROM game_metadata WHERE age_rating IS NOT NULL")]

    def recent_imports(self, limit: int = 20) -> list[dict]:
        """The most recently filed verified copies, newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT o.id, o.rom_id, o.path, o.size, o.imported_at, "
                "r.name AS rom_name, r.game_id AS game_id, "
                "g.name AS game_name, g.disc_set AS disc_set, s.code AS system "
                "FROM game_owned_files o "
                "JOIN game_roms r ON r.id = o.rom_id "
                "JOIN games g ON g.id = r.game_id "
                "JOIN game_systems s ON s.id = g.system_id "
                "ORDER BY o.imported_at DESC, o.id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    # ── owned files ─────────────────────────────────────────────────────
    def record_owned_file(
        self,
        rom_id: int,
        path: str,
        size: int | None = None,
        sha1: str | None = None,
        *,
        unchecked: bool = False,
    ) -> None:
        """Record (or refresh) the filed copy of one catalog rom: verified, or
        ``unchecked`` (an .rvz kept without a checksum check). A verified
        copy filed later clears the mark."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_owned_files (rom_id, path, size, sha1, imported_at, unchecked) "
                "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, ?) "
                "ON CONFLICT(rom_id) DO UPDATE SET path = excluded.path, "
                "size = excluded.size, sha1 = excluded.sha1, "
                "imported_at = CURRENT_TIMESTAMP, unchecked = excluded.unchecked, "
                "external = 0, archive_member = NULL",
                (rom_id, path, size, sha1, 1 if unchecked else 0),
            )
            conn.commit()

    def owned_file_for_rom(self, rom_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, rom_id, path, size, sha1, imported_at "
                "FROM game_owned_files WHERE rom_id = ?",
                (rom_id,),
            ).fetchone()
        return dict(row) if row else None

    def owned_files_for_game(self, game_id: int) -> list[dict]:
        """All verified owned files currently filed for one catalog game."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT o.id, o.rom_id, o.path, o.size, o.sha1, o.imported_at, r.name AS rom_name, "
                "r.alt_group AS alt_group, o.unchecked AS unchecked, "
                "o.external AS external, o.archive_member AS archive_member "
                "FROM game_owned_files o "
                "JOIN game_roms r ON r.id = o.rom_id "
                "WHERE r.game_id = ? ORDER BY r.id",
                (game_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    # ── play time and favorites (per profile) ───────────────────────────
    def play_seconds(self, profile_id: int) -> dict[int, int]:
        """how long this profile has played each game, from its sessions:
        start to last activity (kept current while it's played, so time a
        session sat idle before it was parked isn't counted). a disc set's
        time is its first disc's, the id it's played by"""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT COALESCE((SELECT MIN(d.id) FROM games d WHERE d.system_id = g.system_id "
                "AND d.disc_set = g.disc_set), g.id) AS gid, "
                "SUM(MAX(0, (julianday(s.last_activity_at) - julianday(s.started_at)) * 86400)) AS secs "
                "FROM game_sessions s JOIN games g ON g.id = s.game_id "
                "WHERE s.host_profile_id = ? GROUP BY gid",
                (int(profile_id),),
            ).fetchall()
        return {int(r["gid"]): int(round(r["secs"] or 0)) for r in rows}

    def _ensure_favorites(self, conn) -> None:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS game_favorites (profile_id INTEGER NOT NULL, game_id INTEGER NOT NULL, "
            "added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (profile_id, game_id))")

    def favorite_ids(self, profile_id: int) -> list[int]:
        """this profile's favorite games, newest first (a disc set by its first disc)"""
        with self.connect() as conn:
            self._ensure_favorites(conn)
            rows = conn.execute("SELECT game_id FROM game_favorites WHERE profile_id = ? ORDER BY added_at DESC",
                                (int(profile_id),)).fetchall()
        return [int(r["game_id"]) for r in rows]

    def set_favorite(self, profile_id: int, game_id: int, on: bool) -> bool:
        discs = self.disc_set_games(int(game_id))
        if not discs:
            return False
        first = int(discs[0]["id"])
        with self.connect() as conn:
            self._ensure_favorites(conn)
            if on:
                conn.execute("INSERT OR IGNORE INTO game_favorites (profile_id, game_id) VALUES (?, ?)",
                             (int(profile_id), first))
            else:
                ids = [int(d["id"]) for d in discs]
                conn.execute(f"DELETE FROM game_favorites WHERE profile_id = ? AND game_id IN ({','.join('?' * len(ids))})",
                             (int(profile_id), *ids))
            conn.commit()
        return True

    @property
    def jobs(self):
        """saved collections and durable background jobs (database/games_jobs.py)"""
        store = getattr(self, "_jobs", None)
        if store is None:
            from database.games_jobs import GameJobsStore
            store = GameJobsStore(self.connect)
            self._jobs = store
        return store

    @property
    def issues(self):
        """problems reported with games (database/games_issues.py)"""
        store = getattr(self, "_issues", None)
        if store is None:
            from database.games_issues import GameIssues
            store = GameIssues(self.connect)
            self._issues = store
        return store

    def disc_set_games(self, game_id: int) -> list[dict]:
        """the discs of the multi-disc game ``game_id`` is part of, in order
        ({id, name, disc_number}); just the game itself when it isn't one"""
        with self.connect() as conn:
            row = conn.execute("SELECT id, name, system_id, disc_set, disc_number FROM games WHERE id = ?",
                               (int(game_id),)).fetchone()
            if row is None:
                return []
            if not row["disc_set"]:
                return [{"id": int(row["id"]), "name": row["name"], "disc_number": 0}]
            rows = conn.execute(
                "SELECT id, name, disc_number FROM games WHERE system_id = ? AND disc_set = ? "
                "ORDER BY disc_number, id", (row["system_id"], row["disc_set"])).fetchall()
        return [{"id": int(r["id"]), "name": r["name"], "disc_number": int(r["disc_number"] or 0)} for r in rows]

    def owned_files_for_set(self, game_id: int) -> list[dict]:
        """the owned files of the whole game: every disc's, disc by disc (a
        multi-disc game launches with them all), one per alt group"""
        files: list[dict] = []
        for disc in self.disc_set_games(game_id):
            seen: set = set()
            for f in self.owned_files_for_game(disc["id"]):
                key = f.get("alt_group") or f"r{f['rom_id']}"
                if key in seen:
                    continue
                seen.add(key)
                files.append({**f, "disc_number": disc["disc_number"]})
        return files

    def catalog_match_progress(self, game_ids: list[int]) -> dict[int, dict]:
        """Progress and enrichment target for the local editions picked by IGDB.

        A match can point to any disc. The detail page uses the first disc
        as the target and the first available metadata in disc order.
        """
        result = {}
        if not game_ids:
            return result
        with self.connect() as conn:
            for start in range(0, len(game_ids), 400):
                page = game_ids[start:start + 400]
                marks = ",".join("?" * len(page))
                for row in conn.execute(
                    f"""SELECT g.id, {_ROMS_TOTAL_SQL} AS roms_total, {_ROMS_OWNED_SQL} AS roms_owned,
                               CASE WHEN g.disc_set IS NULL THEN g.id ELSE
                                   (SELECT d.id FROM games d
                                    WHERE d.system_id=g.system_id AND d.disc_set=g.disc_set
                                    ORDER BY d.disc_number, d.id LIMIT 1) END AS first_id,
                               CASE WHEN g.disc_set IS NULL THEN m.enrichment_state ELSE
                                   (SELECT dm.enrichment_state FROM games d
                                    JOIN game_metadata dm ON dm.game_id=d.id
                                    WHERE d.system_id=g.system_id AND d.disc_set=g.disc_set
                                    ORDER BY d.disc_number, d.id LIMIT 1) END AS enrichment_state
                          FROM games g LEFT JOIN game_metadata m ON m.game_id=g.id
                         WHERE g.id IN ({marks})""", page):
                    result[row["id"]] = dict(row)
        return result

    def ownership(self, game_id: int) -> dict:
        """one game by the library's rule: {owned, roms_owned, roms_total,
        disc_count, discs_owned}. a disc of a set answers for the set, an alt
        group (.z64 / .v64) counts once. every surface asks this, so the
        detail page and the library can't disagree"""
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {_ROMS_TOTAL_SQL} AS roms_total, {_ROMS_OWNED_SQL} AS roms_owned, "
                f"{_DISCS_TOTAL_SQL} AS disc_count, {_DISCS_OWNED_SQL} AS discs_owned "
                "FROM games g WHERE g.id = ?",
                (int(game_id),),
            ).fetchone()
        if row is None:
            return {"owned": False, "roms_owned": 0, "roms_total": 0, "disc_count": 0, "discs_owned": 0}
        total, have = int(row["roms_total"] or 0), int(row["roms_owned"] or 0)
        return {"owned": total > 0 and have >= total, "roms_owned": have, "roms_total": total,
                "disc_count": int(row["disc_count"] or 0), "discs_owned": int(row["discs_owned"] or 0)}

    def disc_is_owned(self, game_id: int) -> bool:
        """this one catalog game's roms are all filed (one disc of a set on
        its own; game_is_owned answers for the whole set)"""
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT (SELECT COUNT(DISTINCT {_REQ}) FROM game_roms r WHERE r.game_id = ?) AS total, "
                f"(SELECT COUNT(DISTINCT {_REQ}) FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id "
                "WHERE r.game_id = ?) AS owned",
                (int(game_id), int(game_id)),
            ).fetchone()
        return bool(row and row["total"] and row["owned"] == row["total"])

    def game_is_owned(self, game_id: int) -> bool:
        """True when the game's FULL rom set is filed (Boulder's rule).

        Every catalog rom must have a verified copy on file; a game
        with no roms, or with only some of them filed, is not owned.
        """
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {_OWNED_SQL} AS owned FROM games g WHERE g.id = ?",
                (game_id,),
            ).fetchone()
        return bool(row["owned"]) if row else False

    # ── layer-2 metadata + art ──────────────────────────────────────────
    def upsert_metadata(
        self, game_id: int, fields: dict, *, source: str = "igdb", replace: bool = True
    ) -> None:
        """Insert or update a game's metadata row from a field subset.

        Only whitelisted columns are written; ``enrichment_state`` and
        friends travel through here too, so the enrichment service has
        exactly one write path for the record. The write is a single
        ON CONFLICT upsert (no check-then-insert race).

        Content columns MERGE: an update overwrites a stored value
        only when the new value is non-empty (COALESCE against the
        excluded row), so a sparse re-match can never blank fields an
        earlier, richer match produced. The bookkeeping columns
        (enrichment_state / enrichment_error / enriched_at) describe
        the latest attempt and always take the new value — including
        None, which is how a success clears a previous error.

        ``source`` names who wrote the values (#2778 #2780): a locked
        field is never changed, a field a better source holds (a hand
        edit, then the saved gamelist / romm / online order) is only
        filled when empty, and the written fields remember their source.
        ``replace=False`` only fills empty fields.
        """
        with self.connect() as conn:
            upsert_metadata_in(conn, game_id, fields, source=source, replace=replace)
            conn.commit()

    def get_metadata(self, game_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM game_metadata WHERE game_id = ?", (game_id,)
            ).fetchone()
        return dict(row) if row else None

    def record_art(
        self, game_id: int, kind: str, source: str, source_url: str | None, local_path: str
    ) -> None:
        """Record (or replace) the cached art file for one game + kind."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_art (game_id, kind, source, source_url, local_path, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(game_id, kind) DO UPDATE SET source = excluded.source, "
                "source_url = excluded.source_url, local_path = excluded.local_path, "
                "fetched_at = CURRENT_TIMESTAMP",
                (game_id, kind, source, source_url, local_path),
            )
            conn.commit()

    def list_art(self, game_id: int) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, game_id, kind, source, source_url, local_path, fetched_at "
                "FROM game_art WHERE game_id = ? ORDER BY kind",
                (game_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def card_art(self, game_ids, *, fallbacks: bool = False) -> dict[int, dict]:
        """Fetch just the artwork paths a page needs, without full metadata."""
        ids = list(dict.fromkeys(int(gid) for gid in game_ids))
        if not ids:
            return {}
        result = {}
        with self.connect() as conn:
            for start in range(0, len(ids), 400):
                page = ids[start:start + 400]
                marks = ",".join("?" * len(page))
                kinds = "('boxart','title_screen','screenshot')" if fallbacks else "('boxart')"
                for gid, kind, path in conn.execute(
                    f"SELECT game_id, kind, local_path FROM game_art WHERE game_id IN ({marks}) "
                    f"AND kind IN {kinds}", page):
                    result.setdefault(gid, {})[kind] = path
                if fallbacks:
                    for gid, url in conn.execute(
                        f"SELECT game_id, cover_url FROM game_metadata WHERE game_id IN ({marks}) "
                        "AND cover_url IS NOT NULL", page):
                        result.setdefault(gid, {})["cover_url"] = url
        return result

    def art_for(self, game_id: int, kind: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, game_id, kind, source, source_url, local_path, fetched_at "
                "FROM game_art WHERE game_id = ? AND kind = ?",
                (game_id, kind),
            ).fetchone()
        return dict(row) if row else None

    # ── P2: unverified/loose file tracking (strictly separate from owned) ─
    def record_unverified_file(
        self,
        game_id: int,
        path: str,
        classification: str = "unknown",
        *,
        size: int | None = None,
        sha1: str | None = None,
    ) -> int:
        """Record a known loose/unverified copy for upgrade detection.

        Never writes to ``game_owned_files`` — unverified copies never
        count toward ownership.
        """
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_unverified_files (game_id, path, classification, size, sha1) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(path) DO UPDATE SET game_id = excluded.game_id, "
                "classification = excluded.classification, size = excluded.size, "
                "sha1 = excluded.sha1, discovered_at = CURRENT_TIMESTAMP",
                (game_id, path, classification, size, sha1),
            )
            row = conn.execute(
                "SELECT id FROM game_unverified_files WHERE path = ?", (path,)
            ).fetchone()
            conn.commit()
        return int(row["id"])

    def list_unverified_files(self, game_id: int) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, game_id, path, classification, size, sha1, discovered_at "
                "FROM game_unverified_files WHERE game_id = ? ORDER BY id",
                (game_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def clear_unverified_files(self, game_id: int) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM game_unverified_files WHERE game_id = ?", (game_id,)
            )
            conn.commit()
            return int(cur.rowcount)

    # ── P2: wishlist ────────────────────────────────────────────────────
    def add_wishlist_item(
        self,
        game_id: int,
        *,
        region_preference: str | None = None,
        monitored: bool = True,
        upgrade_policy: str = "verified_and_chd",
        status: str = "wanted",
    ) -> dict:
        """Insert or update a catalog game on the games wishlist."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_wishlist "
                "(game_id, region_preference, monitored, upgrade_policy, status) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(game_id) DO UPDATE SET "
                "region_preference = COALESCE(excluded.region_preference, game_wishlist.region_preference), "
                "monitored = excluded.monitored, "
                "upgrade_policy = excluded.upgrade_policy, "
                "status = CASE WHEN game_wishlist.status = 'downloading' THEN game_wishlist.status ELSE excluded.status END, "
                "updated_at = CURRENT_TIMESTAMP",
                (game_id, region_preference, 1 if monitored else 0, upgrade_policy, status),
            )
            row = conn.execute(
                "SELECT id FROM game_wishlist WHERE game_id = ?", (game_id,)
            ).fetchone()
            conn.commit()
        return self.get_wishlist_item(int(row["id"]))

    def get_wishlist_item(self, wishlist_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                f"{_WISHLIST_SELECT_SQL} WHERE w.id = ?", (int(wishlist_id),)
            ).fetchone()
        return _format_wishlist_row(row) if row else None

    def get_wishlist_for_game(self, game_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                f"{_WISHLIST_SELECT_SQL} WHERE w.game_id = ?", (int(game_id),)
            ).fetchone()
        return _format_wishlist_row(row) if row else None

    def list_wishlist(
        self,
        *,
        system_id: int | None = None,
        status: str | None = None,
        monitored: bool | None = None,
    ) -> list[dict]:
        sql = f"{_WISHLIST_SELECT_SQL} WHERE 1=1"
        params: list = []
        if system_id is not None:
            sql += " AND g.system_id = ?"
            params.append(int(system_id))
        if status:
            sql += " AND w.status = ?"
            params.append(str(status))
        if monitored is not None:
            sql += " AND w.monitored = ?"
            params.append(1 if monitored else 0)
        sql += " ORDER BY w.added_at DESC, w.id DESC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_format_wishlist_row(row) for row in rows]

    def wishlist_facts(self) -> dict:
        """what a whole wishlist's rows are asked, in one go: the games with
        loose files, the ones being downloaded, and each wish's boxart path"""
        with self.connect() as conn:
            loose = {int(r[0]) for r in conn.execute("SELECT DISTINCT game_id FROM game_unverified_files")}
            active = {int(r[0]) for r in conn.execute(
                "SELECT game_id FROM game_downloads WHERE game_id IS NOT NULL "
                "AND status IN ('queued', 'downloading', 'extracting', 'verifying')")}
            boxart = {int(r[0]): r[1] for r in conn.execute(
                "SELECT a.game_id, a.local_path FROM game_wishlist w JOIN game_art a "
                "ON a.game_id = w.game_id AND a.kind = 'boxart'")}
        return {"loose": loose, "active": active, "boxart": boxart}

    def update_wishlist_item(self, wishlist_id: int, fields: dict) -> dict | None:
        writable = {k: v for k, v in fields.items() if k in _WISHLIST_COLUMNS}
        if not writable:
            return self.get_wishlist_item(wishlist_id)
        if "monitored" in writable:
            writable["monitored"] = 1 if writable["monitored"] else 0
        assignments = ", ".join(f"{col} = ?" for col in writable)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE game_wishlist SET {assignments}, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (*writable.values(), int(wishlist_id)),
            )
            conn.commit()
        return self.get_wishlist_item(wishlist_id)

    def move_wishlist_item(self, wishlist_id: int, game_id: int) -> dict | None:
        """point a wish at another catalog game (the region or revision
        that was actually filed); its other settings stay"""
        with self.connect() as conn:
            conn.execute(
                "UPDATE game_wishlist SET game_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(game_id), int(wishlist_id)),
            )
            conn.commit()
        return self.get_wishlist_item(wishlist_id)

    def remove_wishlist_item(self, wishlist_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM game_wishlist WHERE id = ?", (int(wishlist_id),))
            conn.commit()
            return cur.rowcount > 0

    def wishlist_map_for_games(self, game_ids: list[int]) -> dict[int, dict]:
        if not game_ids:
            return {}
        placeholders = ", ".join("?" for _ in game_ids)
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, game_id, status, monitored, region_preference, upgrade_policy "
                f"FROM game_wishlist WHERE game_id IN ({placeholders})",
                [int(gid) for gid in game_ids],
            ).fetchall()
        return {
            int(row["game_id"]): {
                "wishlist_id": int(row["id"]),
                "status": row["status"],
                "monitored": bool(row["monitored"]),
                "region_preference": row["region_preference"],
                "upgrade_policy": row["upgrade_policy"],
            }
            for row in rows
        }

    def wishlist_counts(self) -> dict:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM game_wishlist GROUP BY status"
            ).fetchall()
            monitored = conn.execute(
                "SELECT COUNT(*) AS n FROM game_wishlist WHERE monitored = 1"
            ).fetchone()["n"]
        by_status = {str(r["status"]): int(r["n"]) for r in rows}
        total = sum(by_status.values())
        return {
            "total": total,
            "monitored": int(monitored),
            "wanted": by_status.get("wanted", 0),
            "searching": by_status.get("searching", 0),
            "downloading": by_status.get("downloading", 0),
            "fulfilled": by_status.get("fulfilled", 0),
            "not_found": by_status.get("not_found", 0),
            "paused": by_status.get("paused", 0),
        }

    # ── P2: downloads + set extraction / hash verification jobs ─────────
    def create_download(self, fields: dict, *, require_untracked: bool = False) -> dict:
        writable = {k: v for k, v in fields.items() if k in _DOWNLOAD_COLUMNS}
        if writable.get("system_code"):
            # the catalog's code, never an alias (IGDB's "gamecube" is "gc")
            from core.games.systems import canonical_system_code

            writable["system_code"] = canonical_system_code(writable["system_code"])
        if not writable:
            raise ValueError("download fields required")
        cols = list(writable.keys())
        with self.connect() as conn:
            if require_untracked:
                conn.execute("BEGIN IMMEDIATE")
                if conn.execute(
                    "SELECT 1 FROM game_downloads WHERE source = ? AND "
                    "(client_ref = ? OR (source = 'soulseek' AND username = ? AND filename = ?)) "
                    "AND status IN ('queued','downloading','extracting','verifying','completed') LIMIT 1",
                    (fields["source"], fields["client_ref"], fields.get("username"), fields.get("filename")),
                ).fetchone():
                    raise ValueError("This download is already tracked.")
            cur = conn.execute(
                f"INSERT INTO game_downloads ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                tuple(writable.values()),
            )
            download_id = int(cur.lastrowid)
            conn.commit()
        return self.get_download(download_id)

    def failed_refs_for_game(self, game_id: int) -> set[str]:
        """candidates that downloaded and then failed verification for this game,
        or stalled and were given up on: never grabbed again for it (they'd
        fail the same way, forever). older rows without a ref_key are matched
        by user and file for Soulseek"""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT ref_key, source, username, filename FROM game_downloads "
                "WHERE game_id = ? AND (status = 'hash_failed' OR blocklisted = 1)",
                (int(game_id),),
            ).fetchall()
        out: set[str] = set()
        for r in rows:
            if r["ref_key"]:
                out.add(str(r["ref_key"]))
            elif r["source"] == "soulseek" and r["username"] and r["filename"]:
                out.add(f"soulseek:{r['username']}:{r['filename']}")
        return out

    # ── what stops a wish grabbing forever (core/games/acq_guard.py) ────
    def wish_block(self, wishlist_id: int, entry: str, kind: str, *, reason: str | None = None,
                   release_title: str | None = None, download_id: int | None = None) -> bool:
        """add one entry to a wish's blocklist: True when it's new"""
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO game_wish_blocklist "
                "(wishlist_id, entry, kind, reason, release_title, download_id) VALUES (?, ?, ?, ?, ?, ?)",
                (int(wishlist_id), str(entry), str(kind), reason, release_title,
                 int(download_id) if download_id is not None else None),
            )
            conn.commit()
            return cur.rowcount > 0

    def wish_blocked_entries(self, wishlist_id: int) -> set[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT entry FROM game_wish_blocklist WHERE wishlist_id = ?", (int(wishlist_id),)
            ).fetchall()
        return {str(r["entry"]) for r in rows}

    def wish_blocklist(self, wishlist_id: int | None = None) -> list[dict]:
        """a wish's blocklist (every wish's when None), newest first"""
        sql = ("SELECT b.id, b.wishlist_id, b.entry, b.kind, b.reason, b.release_title, b.download_id, "
               "b.created_at, w.game_id FROM game_wish_blocklist b "
               "JOIN game_wishlist w ON w.id = b.wishlist_id")
        args: tuple = ()
        if wishlist_id is not None:
            sql += " WHERE b.wishlist_id = ?"
            args = (int(wishlist_id),)
        with self.connect() as conn:
            rows = conn.execute(sql + " ORDER BY b.id DESC", args).fetchall()
        return [dict(r) for r in rows]

    def clear_wish_blocklist(self, wishlist_id: int) -> int:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM game_wish_blocklist WHERE wishlist_id = ?", (int(wishlist_id),))
            conn.commit()
            return int(cur.rowcount)

    def wish_peer_failures(self, wishlist_id: int, username: str) -> int:
        """files from one Soulseek peer that failed for a wish"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM game_wish_blocklist b JOIN game_downloads d ON d.id = b.download_id "
                "WHERE b.wishlist_id = ? AND b.kind = 'ref' AND d.source = 'soulseek' "
                "AND lower(d.username) = lower(?)",
                (int(wishlist_id), str(username)),
            ).fetchone()
        return int(row["n"]) if row else 0

    def count_wish_grab(self, wishlist_id: int) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE game_wishlist SET grab_count = grab_count + 1 WHERE id = ?",
                         (int(wishlist_id),))
            conn.commit()

    def reset_wish_attempts(self, wishlist_id: int) -> dict | None:
        """a fresh budget: the count, the search wait and the stop go"""
        with self.connect() as conn:
            conn.execute(
                "UPDATE game_wishlist SET grab_count = 0, search_misses = 0, stopped_reason = NULL, "
                "stopped_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(wishlist_id),),
            )
            conn.commit()
        return self.get_wishlist_item(wishlist_id)

    def grabs_since(self, seconds: float) -> int:
        """game downloads started in the last ``seconds`` (the breaker's count).
        created_at is SQLite's CURRENT_TIMESTAMP text, compared as text on its index"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM game_downloads WHERE created_at >= datetime('now', ?)",
                (f"-{int(seconds)} seconds",),
            ).fetchone()
        return int(row["n"]) if row else 0

    def ref_in_flight(self, ref_key: str) -> bool:
        """a download of this exact file or release is already active"""
        if not ref_key:
            return False
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM game_downloads WHERE ref_key = ? "
                "AND status IN ('queued', 'downloading', 'extracting', 'verifying') LIMIT 1",
                (str(ref_key),),
            ).fetchone()
        return row is not None

    def active_downloads_for_wish(self, wishlist_id: int) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, game_id, source, username, filename, client_ref, client_id, adopted, status "
                "FROM game_downloads WHERE wishlist_id = ? "
                "AND status IN ('queued', 'downloading', 'extracting', 'verifying') ORDER BY id",
                (int(wishlist_id),),
            ).fetchall()
        return [dict(r) for r in rows]

    def held_downloads_for_wish(self, wishlist_id: int) -> list[int]:
        """finished downloads of the wish that only couldn't be checked or filed
        (a full disk, a folder that was away), up to two weeks back: the newest
        of each disc"""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT MAX(id) AS id FROM game_downloads WHERE wishlist_id = ? AND status = 'failed' "
                "AND verification_status = 'pending' AND COALESCE(verification_detail, '') != '' "
                "AND updated_at > datetime('now', '-14 days') GROUP BY game_id",
                (int(wishlist_id),),
            ).fetchall()
        return [int(r["id"]) for r in rows]

    def wish_attempts_overview(self) -> list[dict]:
        """every wish that has started a download, stopped, or blocked
        something: its attempts, why it stopped and what it blocked"""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT w.id AS wishlist_id, w.game_id, w.status, w.monitored, w.grab_count, w.search_misses, "
                "w.stopped_reason, w.stopped_at, w.last_result, w.last_searched_at, "
                "COALESCE(g.disc_set, g.name) AS game_name, s.code AS system, "
                "(SELECT COUNT(*) FROM game_wish_blocklist b WHERE b.wishlist_id = w.id) AS blocked_count, "
                "(SELECT COUNT(*) FROM game_downloads d WHERE d.wishlist_id = w.id "
                " AND d.status IN ('queued', 'downloading', 'extracting', 'verifying')) AS active_count "
                "FROM game_wishlist w JOIN games g ON g.id = w.game_id "
                "JOIN game_systems s ON s.id = g.system_id "
                "WHERE w.grab_count > 0 OR w.stopped_reason IS NOT NULL OR w.search_misses > 0 "
                "OR EXISTS (SELECT 1 FROM game_wish_blocklist b WHERE b.wishlist_id = w.id) "
                "ORDER BY (w.stopped_reason IS NULL), w.updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    # ── stuck downloads (core/games/stall.py) ───────────────────────────
    def update_active_download(self, download_id: int, fields: dict) -> bool:
        """update a download only while it's still queued or downloading: the
        monitor's write never brings back one a route just failed (it came
        back 'downloading' and was grabbed twice)"""
        writable = {k: v for k, v in fields.items() if k in _DOWNLOAD_COLUMNS}
        if not writable:
            return False
        assignments = ", ".join(f"{col} = ?" for col in writable)
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE game_downloads SET {assignments}, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status IN ('queued', 'downloading')",
                (*writable.values(), int(download_id)),
            )
            conn.commit()
            return cur.rowcount > 0

    def claim_failed(self, download_id: int, fields: dict) -> bool:
        """fail an active download, once: False when something else already
        did (the monitor and Try another release at the same moment)"""
        return self.update_active_download(download_id, {**fields, "status": "failed"})

    def client_ref_in_use(self, client_ref: str, exclude_id: int) -> bool:
        """another games download (not a failed one) holds the same torrent: a
        shared set, or the same release grabbed for two wishes"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM game_downloads WHERE client_ref = ? COLLATE NOCASE AND id != ? "
                "AND status NOT IN ('failed', 'hash_failed', 'cancelled') LIMIT 1",
                (str(client_ref), int(exclude_id)),
            ).fetchone()
        return row is not None

    def stalled_attempts_for_wish(self, wishlist_id: int) -> int:
        """releases given up on as stalled for a wish since it last waited for
        a new one (your own "Try another release" skips don't count)"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM game_downloads d JOIN game_wishlist w "
                "ON w.id = d.wishlist_id WHERE d.wishlist_id = ? AND d.blocklisted = 1 "
                "AND d.skipped_by_user = 0 AND d.id > w.stall_floor_id",
                (int(wishlist_id),),
            ).fetchone()
        return int(row["n"]) if row else 0

    def reset_wish_stall_count(self, wishlist_id: int) -> None:
        """the wish waits for a new release: its count starts again"""
        with self.connect() as conn:
            conn.execute(
                "UPDATE game_wishlist SET stall_floor_id = "
                "(SELECT COALESCE(MAX(id), 0) FROM game_downloads) WHERE id = ?",
                (int(wishlist_id),),
            )
            conn.commit()

    def blocked_releases(self, game_id: int | None = None) -> list[dict]:
        """releases blocklisted as stalled or skipped, cleared from the list
        or not: what "Allow again" works on. newest first"""
        sql = (
            "SELECT d.id, d.game_id, g.name AS game_name, d.release_title, d.source, "
            "d.error, d.skipped_by_user, d.created_at FROM game_downloads d "
            "LEFT JOIN games g ON g.id = d.game_id WHERE d.blocklisted = 1"
        )
        args: tuple = ()
        if game_id is not None:
            sql += " AND d.game_id = ?"
            args = (int(game_id),)
        with self.connect() as conn:
            rows = conn.execute(sql + " ORDER BY d.id DESC", args).fetchall()
        return [dict(r) for r in rows]

    def unblock_download(self, download_id: int) -> bool:
        """allow a release given up on as stalled to be grabbed again"""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE game_downloads SET blocklisted = 0 WHERE id = ? AND blocklisted = 1",
                (int(download_id),),
            )
            conn.commit()
            return cur.rowcount > 0

    def clear_game_blocklist(self, game_id: int) -> int:
        """allow every release given up on as stalled for a game again (a
        failed checksum stays refused: that file is wrong)"""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE game_downloads SET blocklisted = 0 WHERE game_id = ? AND blocklisted = 1",
                (int(game_id),),
            )
            conn.commit()
            return int(cur.rowcount)

    def get_download(self, download_id: int) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                f"{_DOWNLOAD_SELECT_SQL} WHERE d.id = ?", (int(download_id),)
            ).fetchone()
        return _format_download_row(row) if row else None

    def update_download(self, download_id: int, fields: dict) -> dict | None:
        writable = {k: v for k, v in fields.items() if k in _DOWNLOAD_COLUMNS}
        if not writable:
            return self.get_download(download_id)
        assignments = ", ".join(f"{col} = ?" for col in writable)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE game_downloads SET {assignments}, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (*writable.values(), int(download_id)),
            )
            conn.commit()
        return self.get_download(download_id)

    @staticmethod
    def _download_filter(
        status: str | None, statuses: list[str] | tuple[str, ...] | None, system_code: str | None
    ) -> tuple[str, list]:
        """the WHERE tail list_downloads and count_downloads share"""
        sql = ""
        params: list = []
        wanted = [str(s) for s in (statuses or ([status] if status else [])) if s]
        if wanted:
            sql += f" AND d.status IN ({','.join('?' * len(wanted))})"
            params.extend(wanted)
        if system_code:
            sql += " AND d.system_code = ?"
            params.append(str(system_code))
        return sql, params

    def list_downloads(
        self,
        *,
        status: str | None = None,
        statuses: list[str] | tuple[str, ...] | None = None,
        system_code: str | None = None,
        limit: int = 200,
        offset: int = 0,
        active_first: bool = False,
    ) -> list[dict]:
        where, params = self._download_filter(status, statuses, system_code)
        sql = f"{_DOWNLOAD_SELECT_SQL} WHERE d.cleared = 0{where}"
        # active_first: what's still moving heads page one, however old its row
        lead = (
            "d.status IN ('queued', 'downloading', 'extracting', 'verifying') DESC, "
            if active_first
            else ""
        )
        sql += f" ORDER BY {lead}d.created_at DESC, d.id DESC LIMIT ? OFFSET ?"
        params += [int(limit), max(0, int(offset))]
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_format_download_row(row) for row in rows]

    def count_downloads(
        self,
        *,
        status: str | None = None,
        statuses: list[str] | tuple[str, ...] | None = None,
        system_code: str | None = None,
    ) -> int:
        """how many rows list_downloads pages through for the same filter"""
        where, params = self._download_filter(status, statuses, system_code)
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT COUNT(*) FROM game_downloads d WHERE d.cleared = 0{where}", params
            ).fetchone()
        return int(row[0])

    def list_active_downloads(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                f"{_DOWNLOAD_SELECT_SQL} "
                "WHERE d.status IN ('queued', 'downloading', 'extracting', 'verifying') "
                "ORDER BY d.id ASC"
            ).fetchall()
        return [_format_download_row(row) for row in rows]

    def list_seeding_downloads(self, limit: int = 200) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                f"{_DOWNLOAD_SELECT_SQL} "
                "WHERE d.source = 'torrent' AND d.status = 'completed' "
                "AND d.seeding_status = 'seeding' AND d.client_ref IS NOT NULL "
                "ORDER BY d.id ASC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [_format_download_row(row) for row in rows]

    def has_active_download_for_game(self, game_id: int) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM game_downloads "
                "WHERE game_id = ? AND status IN ('queued', 'downloading', 'extracting', 'verifying') "
                "LIMIT 1",
                (int(game_id),),
            ).fetchone()
        return row is not None

    def delete_download(self, download_id: int) -> bool:
        """take a download off the list. one that failed the check, or was
        given up on as stalled, is only cleared (kept hidden): it's what stops
        that release being grabbed again"""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE game_downloads SET cleared = 1 WHERE id = ? "
                "AND (status = 'hash_failed' OR blocklisted = 1) AND cleared = 0",
                (int(download_id),),
            )
            if not cur.rowcount:
                cur = conn.execute(
                    "DELETE FROM game_downloads WHERE id = ? AND status != 'hash_failed' "
                    "AND blocklisted = 0",
                    (int(download_id),),
                )
            conn.commit()
            return cur.rowcount > 0

    def clear_failed_downloads(self) -> int:
        """Clear failed downloads from the list (a failed check is kept, hidden)."""
        with self.connect() as conn:
            kept = conn.execute(
                "UPDATE game_downloads SET cleared = 1 "
                "WHERE (status = 'hash_failed' OR (blocklisted = 1 AND status IN ('failed', 'cancelled'))) "
                "AND cleared = 0"
            ).rowcount
            gone = conn.execute(
                "DELETE FROM game_downloads WHERE status IN ('failed', 'cancelled') AND blocklisted = 0"
            ).rowcount
            conn.commit()
            return int(kept) + int(gone)

    # ── scan hash cache (#2735) ─────────────────────────────────────────
    def scan_cache_get(self, paths: list[str], system: str) -> dict[str, tuple[int, int, str]]:
        """path -> (size, mtime_ns, payload) for the paths that have one"""
        out: dict[str, tuple[int, int, str]] = {}
        with self.connect() as conn:
            for i in range(0, len(paths), 500):
                chunk = paths[i:i + 500]
                q = ",".join("?" for _ in chunk)
                for r in conn.execute(
                    f"SELECT path, size, mtime_ns, payload FROM game_scan_cache "
                    f"WHERE system = ? AND path IN ({q})",
                    (system, *chunk),
                ):
                    out[r["path"]] = (int(r["size"]), int(r["mtime_ns"]), r["payload"])
        return out

    def scan_cache_put(self, rows: list[tuple[str, str, int, int, str]], *, conn=None) -> None:
        """(path, system, size, mtime_ns, payload) rows. with ``conn`` the
        caller's transaction is used (and the caller commits)"""
        if not rows:
            return
        sql = (
            "INSERT INTO game_scan_cache (path, system, size, mtime_ns, payload) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(path, system) DO UPDATE SET "
            "size = excluded.size, mtime_ns = excluded.mtime_ns, payload = excluded.payload"
        )
        if conn is not None:
            conn.executemany(sql, rows)
            return
        with self.connect() as own:
            own.executemany(sql, rows)
            own.commit()

    # ── a collection indexed in place (#2738 #2739) ─────────────────────
    def record_external_file(
        self, rom_id: int, path: str, *, archive_member: str | None,
        size: int | None, sha1: str | None,
    ) -> bool:
        """note a verified rom where it already sits, read-only. never over a
        copy soulsync filed itself (that one stays the owned file)"""
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO game_owned_files (rom_id, path, size, sha1, imported_at, external, archive_member) "
                "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 1, ?) "
                "ON CONFLICT(rom_id) DO UPDATE SET path = excluded.path, size = excluded.size, "
                "sha1 = excluded.sha1, archive_member = excluded.archive_member "
                "WHERE game_owned_files.external = 1",
                (rom_id, path, size, sha1, archive_member),
            )
            conn.commit()
            return cur.rowcount > 0

    def record_external_files(self, rows: list[dict], *, conn=None) -> list[str]:
        """many verified roms where they sit, in one transaction (#2773 #2775).
        each row: rom_id, path, archive_member, size, sha1. returns per row
        'new' (now in the library), 'same' (already recorded there),
        'moved' (recorded at another path before) or 'managed' (a copy
        soulsync filed itself is the owned file: left alone)"""
        out: list[str] = []
        if not rows:
            return out
        if conn is None:
            with self.connect() as own:
                out = self.record_external_files(rows, conn=own)
                own.commit()
            return out
        for row in rows:
            rom_id = int(row["rom_id"])
            have = conn.execute(
                "SELECT path, archive_member, external FROM game_owned_files WHERE rom_id = ?",
                (rom_id,),
            ).fetchone()
            if have is not None and not have["external"]:
                out.append("managed")
                continue
            if have is not None and have["path"] == row["path"] and (
                (have["archive_member"] or None) == (row.get("archive_member") or None)
            ):
                out.append("same")
                continue
            conn.execute(
                "INSERT INTO game_owned_files (rom_id, path, size, sha1, imported_at, external, archive_member) "
                "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP, 1, ?) "
                "ON CONFLICT(rom_id) DO UPDATE SET path = excluded.path, size = excluded.size, "
                "sha1 = excluded.sha1, archive_member = excluded.archive_member "
                "WHERE game_owned_files.external = 1",
                (rom_id, row["path"], row.get("size"), row.get("sha1"), row.get("archive_member")),
            )
            out.append("moved" if have is not None else "new")
        return out

    def game_disc_sets(self, game_ids: list[int]) -> dict[int, str | None]:
        """game id -> its multi-disc set name (None for a single game)"""
        out: dict[int, str | None] = {}
        ids = [int(g) for g in game_ids]
        with self.connect() as conn:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" for _ in chunk)
                for r in conn.execute(f"SELECT id, disc_set FROM games WHERE id IN ({q})", chunk):
                    out[int(r["id"])] = r["disc_set"] or None
        return out

    def catalog_fingerprint(self, system_id: int) -> str:
        """changes whenever the system's catalog does: a finished system is
        only reused on resume while its catalog is the same (#2775)"""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n, COALESCE(MAX(r.id), 0) AS top, COALESCE(SUM(r.id), 0) AS s "
                "FROM game_roms r JOIN games g ON g.id = r.game_id WHERE g.system_id = ?",
                (int(system_id),),
            ).fetchone()
        return f"{row['n']}:{row['top']}:{row['s']}"

    def external_files_under(self, root: str) -> list[dict]:
        """external records at or under ``root``. a root ending in a separator
        is a folder: "/roms/snes/" never takes in "/roms/snes2" """
        prefix = root if root.endswith(("/", "\\")) else root.rstrip("/\\")
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, rom_id, path, archive_member FROM game_owned_files "
                "WHERE external = 1 AND (path = ? OR path LIKE ?)",
                (root, prefix + "%"),
            ).fetchall()
        return [dict(r) for r in rows if r["path"] == root or r["path"].startswith(prefix)]

    def external_games_under(self, folder: str) -> dict:
        """distinct games (and multi-disc sets) recorded in place under a
        folder (#2773): files, games and disc sets are different counts"""
        prefix = folder if folder.endswith(("/", "\\")) else folder + "/"
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT DISTINCT g.id AS gid, g.disc_set AS disc_set, o.path AS path "
                "FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id "
                "JOIN games g ON g.id = r.game_id WHERE o.external = 1 AND o.path LIKE ?",
                (prefix + "%",),
            ).fetchall()
        mine = [r for r in rows if r["path"].startswith(prefix)]
        return {
            "games": len({r["gid"] for r in mine}),
            "disc_sets": len({r["disc_set"] for r in mine if r["disc_set"]}),
        }

    def forget_owned_file(self, owned_id: int) -> None:
        """the record only: an external file itself is never touched"""
        with self.connect() as conn:
            conn.execute("DELETE FROM game_owned_files WHERE id = ?", (int(owned_id),))
            conn.commit()

    def close_interrupted_jobs(self, download_id: int | None = None) -> int:
        """'running' job rows nothing is running any more: a restart cut the
        work off (it runs again as a new row). for one download, or (no id) every
        running row whose download isn't extracting or verifying right now"""
        detail = "Interrupted: the server restarted while this ran (it ran again)"
        with self.connect() as conn:
            if download_id is not None:
                cur = conn.execute(
                    "UPDATE game_download_jobs SET status = 'failed', detail = ? "
                    "WHERE status = 'running' AND download_id = ?",
                    (detail, int(download_id)),
                )
            else:
                cur = conn.execute(
                    "UPDATE game_download_jobs SET status = 'failed', detail = ? "
                    "WHERE status = 'running' AND (download_id IS NULL OR download_id NOT IN "
                    "(SELECT id FROM game_downloads WHERE status IN ('extracting', 'verifying')))",
                    (detail,),
                )
            conn.commit()
            return int(cur.rowcount)

    def clean_finished_downloads(self, older_than_days: int = 7) -> dict:
        """The cleanup automation: finished downloads older than N days leave
        the list. done and failed ones are deleted; a failed check is kept,
        hidden (so that release isn't grabbed again); a torrent still seeding
        stays until the seeding sweep releases it. their old job rows go too."""
        cutoff = f"-{max(0, int(older_than_days))} days"
        with self.connect() as conn:
            kept = conn.execute(
                "UPDATE game_downloads SET cleared = 1 WHERE status = 'hash_failed' "
                "AND cleared = 0 AND COALESCE(completed_at, updated_at) <= datetime('now', ?)",
                (cutoff,),
            ).rowcount
            gone = conn.execute(
                "DELETE FROM game_downloads WHERE status IN ('completed', 'failed', 'cancelled') "
                "AND seeding_status != 'seeding' "
                "AND COALESCE(completed_at, updated_at) <= datetime('now', ?)",
                (cutoff,),
            ).rowcount
            jobs = conn.execute(
                "DELETE FROM game_download_jobs WHERE created_at <= datetime('now', ?) "
                "AND (download_id IS NULL OR download_id IN "
                "(SELECT id FROM game_downloads WHERE cleared = 1))",
                (cutoff,),
            ).rowcount
            conn.commit()
        return {"removed": int(gone), "hidden": int(kept), "jobs_removed": int(jobs)}

    def record_download_job(
        self,
        *,
        job_type: str,
        system_code: str,
        title: str,
        status: str,
        download_id: int | None = None,
        game_id: int | None = None,
        source: str | None = None,
        detail: str | None = None,
        stats_json: str | None = None,
    ) -> dict:
        with self.connect() as conn:
            cur = conn.execute(
                "INSERT INTO game_download_jobs "
                "(download_id, game_id, system_code, job_type, source, title, status, detail, stats_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (download_id, game_id, system_code, job_type, source, title, status, detail, stats_json),
            )
            job_id = int(cur.lastrowid)
            row = conn.execute(
                f"{_JOB_SELECT_SQL} WHERE j.id = ?", (job_id,)
            ).fetchone()
            conn.commit()
        return dict(row)

    def update_download_job(
        self,
        job_id: int,
        *,
        status: str | None = None,
        detail: str | None = None,
        stats_json: str | None = None,
    ) -> dict | None:
        updates = []
        params: list = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if detail is not None:
            updates.append("detail = ?")
            params.append(detail)
        if stats_json is not None:
            updates.append("stats_json = ?")
            params.append(stats_json)
        if not updates:
            return None
        params.append(int(job_id))
        with self.connect() as conn:
            conn.execute(
                f"UPDATE game_download_jobs SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                params,
            )
            row = conn.execute(f"{_JOB_SELECT_SQL} WHERE j.id = ?", (int(job_id),)).fetchone()
            conn.commit()
        return dict(row) if row else None

    def list_download_jobs(
        self,
        *,
        job_type: str | None = None,
        status: str | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> list[dict]:
        sql = f"{_JOB_SELECT_SQL} WHERE 1=1"
        params: list = []
        if job_type:
            sql += " AND j.job_type = ?"
            params.append(str(job_type))
        if status:
            sql += " AND j.status = ?"
            params.append(str(status))
        sql += " ORDER BY j.created_at DESC, j.id DESC LIMIT ? OFFSET ?"
        params += [int(limit), max(0, int(offset))]
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def download_job_counts(self) -> dict[str, dict[str, int]]:
        """{job_type: {status: n}}: the per-tab chip totals, whatever page is shown"""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT job_type, status, COUNT(*) AS n FROM game_download_jobs "
                "GROUP BY job_type, status"
            ).fetchall()
        out: dict[str, dict[str, int]] = {}
        for r in rows:
            out.setdefault(str(r["job_type"]), {})[str(r["status"])] = int(r["n"])
        return out

    def download_counts(self) -> dict:
        with self.connect() as conn:
            dl_rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM game_downloads WHERE cleared = 0 GROUP BY status"
            ).fetchall()
            job_rows = conn.execute(
                "SELECT job_type, status, COUNT(*) AS n FROM game_download_jobs GROUP BY job_type, status"
            ).fetchall()
        dl = {str(r["status"]): int(r["n"]) for r in dl_rows}
        jobs: dict[tuple[str, str], int] = {
            (str(r["job_type"]), str(r["status"])): int(r["n"]) for r in job_rows
        }
        set_extractions = sum(n for (jt, _st), n in jobs.items() if jt == "set_extraction")
        verif_passed = jobs.get(("hash_verification", "passed"), 0)
        verif_failed = jobs.get(("hash_verification", "failed"), 0)
        active = (
            dl.get("queued", 0)
            + dl.get("downloading", 0)
            + dl.get("extracting", 0)
            + dl.get("verifying", 0)
        )
        return {
            "total": sum(dl.values()),
            "active": active,
            "queued": dl.get("queued", 0),
            "downloading": dl.get("downloading", 0),
            "extracting": dl.get("extracting", 0),
            "verifying": dl.get("verifying", 0),
            "completed": dl.get("completed", 0),
            "failed": dl.get("failed", 0) + dl.get("cancelled", 0),
            "hash_failed": dl.get("hash_failed", 0),
            "set_extractions": set_extractions,
            "verifications_passed": verif_passed,
            "verifications_failed": verif_failed,
        }


# The owned rule (Boulder, docs/design-games.md §3): a game is owned
# only when EVERY catalog rom has a verified copy on file. These three
# fragments are the one definition, shared by search_games,
# count_search_games, system_stats and game_is_owned so the verdict can
# never drift between surfaces. They interpolate into SQL as constants —
# they are this module's own text, never user input.
def _drop_placeholder_states(conn: sqlite3.Connection) -> int:
    """a failed state save, and a game that never started, wrote ~100 bytes of
    JSON in place of a state, saved as the game's newest Instant Resume: every
    launch tried it and started fresh. those rows and files go, so the game
    starts from its in-game save"""
    gone = 0
    try:
        rows = conn.execute(
            "SELECT id, state_path FROM game_save_states WHERE COALESCE(size, 0) < 1024"
        ).fetchall()
    except sqlite3.OperationalError:
        return 0
    for row in rows:
        path = Path(str(row["state_path"] or ""))
        try:
            if path.is_file():
                if not path.read_bytes().startswith(b'{"session_id"'):
                    continue
            elif not path.parent.is_dir():
                continue  # its drive isn't there: nobody can tell
        except OSError:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        conn.execute("DELETE FROM game_save_states WHERE id = ?", (int(row["id"]),))
        gone += 1
    if gone:
        logger.info("Removed %s placeholder Instant Resume state(s)", gone)
    return gone


def _follow_renames(conn: sqlite3.Connection, system_id: int, games: list[dict]) -> None:
    """a DAT renames games ("Pokemon" to "Pokémon"). by name alone the new one is
    another game: yours stayed under the old name, and the new one was missing, so
    the watchlist got it again. the same roms are the same game: it's renamed"""
    known = {row["name"]: int(row["id"]) for row in conn.execute(
        "SELECT id, name FROM games WHERE system_id = ? AND COALESCE(catalog_source, 'dat') = 'dat'", (system_id,))}
    names = {g["name"] for g in games}
    fresh = [g for g in games if g["name"] not in known]
    gone = {gid for name, gid in known.items() if name not in names}
    if not fresh or not gone:
        return
    roms_of: dict[int, list] = {}
    for row in conn.execute("SELECT r.id, r.game_id, r.sha1 FROM game_roms r JOIN games g ON g.id = r.game_id "
                            "WHERE g.system_id = ?", (system_id,)):
        if int(row["game_id"]) in gone:
            roms_of.setdefault(int(row["game_id"]), []).append((str(row["sha1"] or "").lower(), int(row["id"])))
    by_roms: dict = {}
    for gid, roms in roms_of.items():
        by_roms.setdefault(tuple(sorted(s for s, _ in roms)), []).append(gid)
    taken = {row["name"] for row in conn.execute("SELECT name FROM games WHERE system_id = ?", (system_id,))}
    for game in fresh:
        roms = [(str(r.get("sha1") or "").lower(), r["name"]) for r in game.get("roms", [])]
        key = tuple(sorted(s for s, _ in roms))
        same = by_roms.get(key, [])
        # one rom each way, all of them with a hash: anything less isn't certain
        if len(same) != 1 or not key or "" in key or len(set(key)) != len(key) or game["name"] in taken:
            continue
        gid = by_roms.pop(key)[0]
        ids = dict(roms_of[gid])
        conn.execute("UPDATE games SET name = ? WHERE id = ?", (game["name"], gid))
        # through a name nothing has: two tracks may have swapped theirs
        conn.executemany("UPDATE game_roms SET name = ? WHERE id = ?", [(f"\x00{ids[s]}", ids[s]) for s, _ in roms])
        conn.executemany("UPDATE game_roms SET name = ? WHERE id = ?", [(name, ids[s]) for s, name in roms])
        taken.add(game["name"])


def _catalog_filter(params: list, query: str, system_id: int | None, owned: bool | None,
                    age_ratings: list | None, *, count: bool = False) -> str:
    """The same visible titles for the grid and its total."""
    sql = ""
    if query:
        sql += " AND g.name LIKE ? ESCAPE '\\'"
        params.append(f"%{_escape_like(query)}%")
    if system_id is not None:
        sql += " AND g.system_id = ?"
        params.append(system_id)
    # A wishlist stand-in is listed exactly when owned. Avoid building
    # the full ownership subquery twice on a filtered page.
    if owned is None:
        sql += f" AND {_LISTED_SQL}"
    elif owned:
        sql += f" AND {_IS_OWNED_SQL}"
    else:
        sql += f" AND COALESCE(g.catalog_source, 'dat') != 'wishlist' AND NOT ({_IS_OWNED_SQL})"
    if age_ratings is not None:
        named = [a for a in age_ratings if a is not None]
        params.extend(named)
        marks = ', '.join('?' * len(named))
        if count:
            # An absent metadata row and a NULL rating both mean unrated.
            if None in age_ratings:
                sql += (" AND g.id NOT IN (SELECT game_id FROM game_metadata "
                        f"WHERE age_rating IS NOT NULL AND age_rating NOT IN ({marks}))")
            else:
                sql += f" AND g.id IN (SELECT game_id FROM game_metadata WHERE age_rating IN ({marks}))"
        else:
            sql += f" AND (m.age_rating IN ({marks}){' OR m.age_rating IS NULL' if None in age_ratings else ''})"
    return sql


_DISC_TOKEN_RE = re.compile(r"\s*\(Disc\s*(\d+)\)", re.IGNORECASE)
# one cartridge image in another byte order: any one of them is the game
# one rom in any of these forms: an N64 cart in its three byte orders, a NES
# rom with its iNES header (.nes) or without it (.unh). the NES DAT lists
# every game both ways and a download brings one: wanting both kept Zelda
# unowned and its wish grabbing it every hour (Dec 17)
_ALT_FAMILIES = ({"z64", "v64", "n64"}, {"nes", "unh"})
_ALT_EXTS = set().union(*_ALT_FAMILIES)


def refresh_catalog_groups(conn: sqlite3.Connection, system_id: int | None = None) -> None:
    """work out the disc sets and the alt rom groups from the names: a DAT
    lists each disc of a PlayStation game as its own game ("... (Disc 2)"),
    and an N64 cart as .z64 and .v64 (#v9)"""
    where, params = ("WHERE system_id = ?", (int(system_id),)) if system_id is not None else ("", ())
    updates = []
    sets: dict = {}     # (system, set name) -> its disc numbers
    first: dict = {}    # (system, what comes before "(Disc N)") -> the sets with a disc 1
    discs = []
    for gid, sid, name in conn.execute(f"SELECT id, system_id, name FROM games {where}", params).fetchall():
        m = _DISC_TOKEN_RE.search(name or "")
        if not m:
            updates.append((None, 0, int(gid)))
            continue
        disc_set = re.sub(r"\s+", " ", _DISC_TOKEN_RE.sub("", name, count=1)).strip()
        number, before = int(m.group(1)), (sid, name[:m.start()].strip())
        discs.append((int(gid), before, disc_set, number))
        sets.setdefault((sid, disc_set), set()).add(number)
        if number <= 1:
            first.setdefault(before, []).append(disc_set)
    for gid, before, disc_set, number in discs:
        sid = before[0]
        if min(sets[(sid, disc_set)]) > 1:
            # a disc named after its own part, "(Disc 2) (Making Of)", or its own
            # revision: alone in a set nobody could open, as sets are listed by
            # their first disc. it's with the disc 1 that lacks it, or on its own
            home = next((s for s in sorted(first.get(before, [])) if number not in sets[(sid, s)]), None)
            disc_set, number = (home, number) if home else (None, 0)
        updates.append((disc_set, number, gid))
    conn.executemany("UPDATE games SET disc_set = ?, disc_number = ? WHERE id = ?", updates)
    rom_where = ("WHERE game_id IN (SELECT id FROM games WHERE system_id = ?)", (int(system_id),)) \
        if system_id is not None else ("", ())
    by_stem: dict = {}
    for rid, gid, name in conn.execute(f"SELECT id, game_id, name FROM game_roms {rom_where[0]}",
                                       rom_where[1]).fetchall():
        stem, _, ext = str(name).rpartition(".")
        if stem and ext.lower() in _ALT_EXTS:
            family = next(i for i, f in enumerate(_ALT_FAMILIES) if ext.lower() in f)
            by_stem.setdefault((int(gid), stem, family), []).append(int(rid))
    alt = []
    for (_gid, stem, _family), rids in by_stem.items():
        group = f"{stem}#cart" if len(rids) > 1 else None
        alt.extend((group, rid) for rid in rids)
    conn.executemany("UPDATE game_roms SET alt_group = ? WHERE id = ?", alt)


# a requirement: a rom, or its alt group (an N64 cart's .z64 / .v64 / .n64)
_REQ = "COALESCE(r.alt_group, 'r' || r.id)"
# a disc of a multi-disc game counts with its whole set: the set is the game
_ROMS_TOTAL_SQL = (
    "(CASE WHEN g.disc_set IS NULL THEN "
    f"(SELECT COUNT(DISTINCT {_REQ}) FROM game_roms r WHERE r.game_id = g.id) "
    f"ELSE (SELECT COUNT(DISTINCT {_REQ}) FROM games gs JOIN game_roms r ON r.game_id = gs.id "
    "WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set) END)"
)
_ROMS_OWNED_SQL = (
    "(CASE WHEN g.disc_set IS NULL THEN "
    f"(SELECT COUNT(DISTINCT {_REQ}) FROM game_owned_files o "
    "JOIN game_roms r ON r.id = o.rom_id WHERE r.game_id = g.id) "
    f"ELSE (SELECT COUNT(DISTINCT {_REQ}) FROM games gs JOIN game_roms r ON r.game_id = gs.id "
    "JOIN game_owned_files o ON o.rom_id = r.id "
    "WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set) END)"
)
# a set's discs, and how many are fully filed
_DISCS_TOTAL_SQL = (
    "(CASE WHEN g.disc_set IS NULL THEN 0 ELSE (SELECT COUNT(*) FROM games gs "
    "WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set) END)"
)
_DISCS_OWNED_SQL = (
    "(CASE WHEN g.disc_set IS NULL THEN 0 ELSE (SELECT COUNT(*) FROM games gs "
    "WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set "
    f"AND (SELECT COUNT(DISTINCT {_REQ}) FROM game_roms r WHERE r.game_id = gs.id) > 0 "
    f"AND (SELECT COUNT(DISTINCT {_REQ}) FROM game_owned_files o JOIN game_roms r ON r.id = o.rom_id "
    f"WHERE r.game_id = gs.id) = (SELECT COUNT(DISTINCT {_REQ}) FROM game_roms r WHERE r.game_id = gs.id)) END)"
)
# the library lists a multi-disc game once, by its first disc
_ONE_ROW_PER_SET = "COALESCE(g.disc_number, 0) <= 1"
# games (and the sets of discs) with anything filed at all. counting a whole
# catalog's roms to say "none" is most of the work: these few are the only ones
# that can be owned
# CROSS JOIN: from the few files to their roms, never through every rom there is
_FILED_GAMES = "SELECT r.game_id FROM game_owned_files o CROSS JOIN game_roms r ON r.id = o.rom_id"
_FILED_SETS = ("SELECT gs.system_id, gs.disc_set FROM games gs WHERE gs.disc_set IS NOT NULL "
               f"AND gs.id IN ({_FILED_GAMES})")
_HAS_FILES_SQL = (f"(g.id IN ({_FILED_GAMES}) OR (g.disc_set IS NOT NULL AND "
                  f"(g.system_id, g.disc_set) IN ({_FILED_SETS})))")
# a rom ``r`` nothing is filed for, nor for another form of it
_NOT_FILED_SQL = (
    "NOT EXISTS (SELECT 1 FROM game_owned_files o WHERE o.rom_id = r.id) AND (r.alt_group IS NULL OR NOT EXISTS "
    "(SELECT 1 FROM game_roms ra JOIN game_owned_files o ON o.rom_id = ra.id "
    "WHERE ra.game_id = r.game_id AND ra.alt_group = r.alt_group))"
)
_OWNED_SQL = (
    f"CASE WHEN {_ROMS_TOTAL_SQL} > 0 AND {_ROMS_OWNED_SQL} = {_ROMS_TOTAL_SQL} "
    "THEN 1 ELSE 0 END"
)


# Only for candidates known to have a file (including on a later disc).
_FILED_COMPLETE_SQL = (
    "CASE WHEN g.disc_set IS NULL THEN NOT EXISTS "
    f"(SELECT 1 FROM game_roms r WHERE r.game_id = g.id AND {_NOT_FILED_SQL}) "
    "ELSE NOT EXISTS (SELECT 1 FROM games gs JOIN game_roms r ON r.game_id = gs.id "
    f"WHERE gs.system_id = g.system_id AND gs.disc_set = g.disc_set AND {_NOT_FILED_SQL}) END"
)

# _OWNED_SQL for a WHERE: worked out once for the query, not once for every game
_IS_OWNED_SQL = (
    f"g.id IN (SELECT f.id FROM games f WHERE f.disc_set IS NULL AND f.id IN ({_FILED_GAMES}) "
    f"AND NOT EXISTS (SELECT 1 FROM game_roms r WHERE r.game_id = f.id AND {_NOT_FILED_SQL}) "
    f"UNION ALL SELECT f.id FROM games f WHERE f.disc_set IS NOT NULL AND (f.system_id, f.disc_set) IN ({_FILED_SETS}) "
    "AND NOT EXISTS (SELECT 1 FROM games gs JOIN game_roms r ON r.game_id = gs.id "
    f"WHERE gs.system_id = f.system_id AND gs.disc_set = f.disc_set AND {_NOT_FILED_SQL}))"
)
# in the catalog: a DAT game, or a wish's stand-in once it's filed
_LISTED_SQL = f"(COALESCE(g.catalog_source, 'dat') != 'wishlist' OR {_IS_OWNED_SQL})"


def upsert_metadata_in(
    conn: sqlite3.Connection, game_id: int, fields: dict, *, source: str = "igdb", replace: bool = True
) -> dict:
    """GamesDatabase.upsert_metadata on a connection the caller owns (and
    commits): a batch writes many games in one transaction. returns the
    fields actually written"""
    from core.games.field_state import filter_writable, record_sources

    writable = {k: v for k, v in fields.items() if k in _METADATA_COLUMNS}
    writable = filter_writable(conn, game_id, writable, source, replace=replace)
    if not writable:
        conn.execute("INSERT OR IGNORE INTO game_metadata (game_id) VALUES (?)", (game_id,))
        return {}
    columns = ["game_id", *writable]
    assignments = ", ".join(
        f"{column} = excluded.{column}"
        if column in _METADATA_BOOKKEEPING_COLUMNS
        else f"{column} = COALESCE(excluded.{column}, game_metadata.{column})"
        for column in writable
    )
    conn.execute(
        f"INSERT INTO game_metadata ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' for _ in columns)}) "
        f"ON CONFLICT(game_id) DO UPDATE SET {assignments}, "
        "updated_at = CURRENT_TIMESTAMP",
        (game_id, *writable.values()),
    )
    record_sources(conn, game_id, writable, source)
    return writable


# Columns upsert_metadata may write (the game_id key itself excluded).
_METADATA_COLUMNS = frozenset({
    "igdb_id", "name", "slug", "summary", "genres", "release_date",
    "developer", "publisher", "rating", "age_rating", "max_players_offline",
    "max_players_online", "coop", "splitscreen", "cover_url",
    "enrichment_state", "enrichment_error", "enriched_at",
})

# The subset of _METADATA_COLUMNS that describes the latest enrichment
# ATTEMPT rather than the matched record: on conflict these always take
# the new value (see upsert_metadata's merge rules).
_METADATA_BOOKKEEPING_COLUMNS = frozenset({
    "enrichment_state", "enrichment_error", "enriched_at",
})

_WISHLIST_COLUMNS = frozenset({
    "region_preference", "monitored", "upgrade_policy",
    "status", "last_searched_at", "last_result",
    "search_misses", "stopped_reason", "stopped_at",
})

_DOWNLOAD_COLUMNS = frozenset({
    "wishlist_id", "game_id", "system_code", "source", "release_title",
    "indexer_id", "indexer_name", "client_ref", "client_id", "download_url",
    "username", "filename", "size_bytes", "is_set_pack", "is_upgrade",
    "upgrade_reason", "status", "progress", "speed_bps", "eta_seconds",
    "error", "candidate_pool_json", "tried_refs_json", "ref_key",
    "verification_status", "verification_detail", "dest_path",
    "seeding_status", "adopted", "completed_at",
    "progress_at", "progress_mark", "stuck_since", "stuck_kind", "stall_snoozed_until",
    "blocklisted", "attempt", "last_checked_at", "clock_unit", "skipped_by_user",
})

_WISHLIST_SELECT_SQL = (
    "SELECT w.id, w.game_id, w.region_preference, w.monitored, w.upgrade_policy, "
    "w.status, w.last_searched_at, w.last_result, w.added_at, w.updated_at, "
    "w.grab_count, w.search_misses, w.stopped_reason, w.stopped_at, "
    # a disc set's wish is the game's: its name, and how many of its discs are in
    "COALESCE(g.disc_set, g.name) AS game_name, g.region AS region, g.revision AS revision, "
    f"{_DISCS_TOTAL_SQL} AS disc_count, {_DISCS_OWNED_SQL} AS discs_owned, "
    "g.system_id AS system_id, s.code AS system, s.name AS system_name, "
    "m.igdb_id AS igdb_id, m.cover_url AS cover_url, m.developer AS developer, "
    "m.publisher AS publisher, m.release_date AS release_date, m.rating AS rating, "
    f"{_ROMS_TOTAL_SQL} AS roms_total, "
    f"{_ROMS_OWNED_SQL} AS roms_owned, "
    f"{_OWNED_SQL} AS owned, "
    "(SELECT COUNT(*) FROM game_unverified_files u WHERE u.game_id = g.id) AS unverified_count "
    "FROM game_wishlist w "
    "JOIN games g ON g.id = w.game_id "
    "JOIN game_systems s ON s.id = g.system_id "
    "LEFT JOIN game_metadata m ON m.game_id = g.id"
)

_DOWNLOAD_SELECT_SQL = (
    "SELECT d.*, COALESCE(g.disc_set, g.name) AS game_name, g.disc_number AS disc_number, "
    f"{_DISCS_TOTAL_SQL} AS disc_count, g.region AS region, g.revision AS revision, "
    "s.name AS system_name, "
    "m.igdb_id AS igdb_id, m.cover_url AS cover_url, m.summary AS summary, "
    "m.release_date AS release_date, m.developer AS developer, m.publisher AS publisher, "
    "m.genres AS genres, m.rating AS rating, m.age_rating AS age_rating, "
    "(SELECT a.local_path FROM game_art a "
    " WHERE a.game_id = g.id AND a.kind = 'boxart' LIMIT 1) AS boxart_path, "
    "(SELECT a.local_path FROM game_art a "
    " WHERE a.game_id = g.id AND a.kind IN ('fanart', 'screenshot') LIMIT 1) AS backdrop_path "
    "FROM game_downloads d "
    "JOIN games g ON g.id = d.game_id "
    "JOIN game_systems s ON s.id = g.system_id "
    "LEFT JOIN game_metadata m ON m.game_id = g.id"
)

_JOB_SELECT_SQL = (
    "SELECT j.*, g.name AS game_name "
    "FROM game_download_jobs j "
    "LEFT JOIN games g ON g.id = j.game_id"
)


def _format_wishlist_row(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["monitored"] = bool(item["monitored"])
    item["owned"] = bool(item["owned"])
    item["unverified_count"] = int(item.get("unverified_count") or 0)
    return item


def _format_download_row(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["is_set_pack"] = bool(item.get("is_set_pack"))
    item["is_upgrade"] = bool(item.get("is_upgrade"))
    item["adopted"] = bool(item.get("adopted"))
    return item


def _escape_like(text: str) -> str:
    """Escape LIKE wildcards so a search string matches literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
