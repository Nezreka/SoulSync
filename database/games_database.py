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
executed verbatim on first init. For P0 it holds only the layer-1
identity catalog (docs/design-games.md §3): systems, games, and roms as
published by the DATs. Owned copies are a later phase.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

from utils.logging_config import get_logger

logger = get_logger("games_database")

_DEFAULT_DB_PATH = "database/games_library.db"
_SCHEMA_FILE = Path(__file__).with_name("games_schema.sql")

# Bump when games_schema.sql changes in a way worth recording. Stored in
# PRAGMA user_version as a backstop indicator (nothing gates on it yet).
SCHEMA_VERSION = 1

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


class GamesDatabase:
    """Connection + schema manager for the isolated games catalog DB."""

    def __init__(self, database_path: str | None = None):
        # Honour the env override (Docker mounts) the same way the other
        # sides do, but under a DISTINCT variable so the databases never
        # collide.
        if database_path is None or database_path == _DEFAULT_DB_PATH:
            database_path = os.environ.get("GAMES_DATABASE_PATH", _DEFAULT_DB_PATH)
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_once()

    # ── connection ──────────────────────────────────────────────────────
    def _get_connection(self) -> sqlite3.Connection:
        """A fresh connection with the standard pragmas applied."""
        conn = sqlite3.connect(str(self.database_path), timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 30000")  # 30s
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
            conn.executescript(schema)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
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
                conn.commit()
        except sqlite3.IntegrityError as error:
            raise ValueError(f"DAT contains duplicate names: {error}") from error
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
                "SELECT g.name AS game_name, g.region AS region, g.revision AS revision, "
                "r.name AS rom_name, r.size AS size, r.crc32 AS crc32, r.md5 AS md5, r.sha1 AS sha1 "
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
                "SELECT COUNT(*) AS n FROM games WHERE system_id = ?", (system_id,)
            ).fetchone()["n"]
            roms = conn.execute(
                "SELECT COUNT(*) AS n FROM game_roms r JOIN games g ON g.id = r.game_id "
                "WHERE g.system_id = ?",
                (system_id,),
            ).fetchone()["n"]
        return {"games": int(games), "roms": int(roms)}
