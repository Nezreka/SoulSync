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
import sqlite3
import threading
from pathlib import Path

from utils.logging_config import get_logger

logger = get_logger("games_database")

_DEFAULT_DB_PATH = "database/games_library.db"
_SCHEMA_FILE = Path(__file__).with_name("games_schema.sql")

# Bump when games_schema.sql changes in a way worth recording. Stored in
# PRAGMA user_version as a backstop indicator (nothing gates on it yet).
# v2: P1a tables (game_settings, game_owned_files, game_metadata, game_art).
SCHEMA_VERSION = 2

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
        """One-time data fixes, gated on the PRAGMA user_version the DB
        carried in (mirrors video_database.py's pattern).

        Nothing gates yet: v1 → v2 was purely additive tables, which
        the schema script's IF NOT EXISTS statements handle on their
        own. A future change that must rewrite existing rows adds its
        gate here, e.g. ``if prev_version < 3: ...``.
        """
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
                "SELECT COUNT(*) AS n FROM games WHERE system_id = ?", (system_id,)
            ).fetchone()["n"]
            roms = conn.execute(
                "SELECT COUNT(*) AS n FROM game_roms r JOIN games g ON g.id = r.game_id "
                "WHERE g.system_id = ?",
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
                "SELECT g.id, g.system_id, s.code AS system, g.name, g.region, g.revision "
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

    def list_systems(self) -> list[dict]:
        """Every catalog system, in code order."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, code, name, dat_source FROM game_systems ORDER BY code"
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
        """
        sql = (
            "SELECT g.id, g.system_id, s.code AS system, g.name, g.region, g.revision, "
            f"{_ROMS_TOTAL_SQL} AS rom_count, "
            f"{_ROMS_OWNED_SQL} AS roms_owned, "
            f"{_OWNED_SQL} AS owned, "
            "COALESCE(m.enrichment_state, 'pending') AS enrichment_state "
            "FROM games g JOIN game_systems s ON s.id = g.system_id "
            "LEFT JOIN game_metadata m ON m.game_id = g.id "
            "WHERE g.name LIKE ? ESCAPE '\\'"
        )
        params: list = [f"%{_escape_like(query)}%"]
        if system_id is not None:
            sql += " AND g.system_id = ?"
            params.append(system_id)
        if owned is not None:
            sql += f" AND {_OWNED_SQL} = ?"
            params.append(1 if owned else 0)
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
            game["owned"] = bool(game["owned"])
            game["roms_total"] = game["rom_count"]
        return games

    def count_search_games(
        self, query: str, system_id: int | None = None, *, owned: bool | None = None
    ) -> int:
        """How many catalog games a search_games call would match in total."""
        sql = (
            "SELECT COUNT(*) AS n FROM games g "
            "JOIN game_systems s ON s.id = g.system_id "
            "WHERE g.name LIKE ? ESCAPE '\\'"
        )
        params: list = [f"%{_escape_like(query)}%"]
        if system_id is not None:
            sql += " AND g.system_id = ?"
            params.append(system_id)
        if owned is not None:
            sql += f" AND {_OWNED_SQL} = ?"
            params.append(1 if owned else 0)
        with self.connect() as conn:
            row = conn.execute(sql, params).fetchone()
        return int(row["n"])

    def system_stats(self, system_id: int) -> dict:
        """Dashboard numbers for one system.

        ``games`` is the catalog size; ``owned_games`` counts only
        fully-owned games (the complete rom set filed); ``partial_games``
        counts games with some but not all roms filed — in progress,
        never counted as owned.
        """
        sql = (
            "SELECT COUNT(*) AS games, "
            f"COALESCE(SUM({_OWNED_SQL}), 0) AS owned_games, "
            f"COALESCE(SUM(CASE WHEN {_ROMS_OWNED_SQL} > 0 AND {_OWNED_SQL} = 0 "
            "THEN 1 ELSE 0 END), 0) AS partial_games "
            "FROM games g WHERE g.system_id = ?"
        )
        with self.connect() as conn:
            row = conn.execute(sql, (system_id,)).fetchone()
        return {
            "games": int(row["games"]),
            "owned_games": int(row["owned_games"]),
            "partial_games": int(row["partial_games"]),
        }

    def recent_imports(self, limit: int = 20) -> list[dict]:
        """The most recently filed verified copies, newest first."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT o.id, o.rom_id, o.path, o.size, o.imported_at, "
                "r.name AS rom_name, r.game_id AS game_id, "
                "g.name AS game_name, s.code AS system "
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
        self, rom_id: int, path: str, size: int | None = None, sha1: str | None = None
    ) -> None:
        """Record (or refresh) the filed, verified copy of one catalog rom."""
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO game_owned_files (rom_id, path, size, sha1, imported_at) "
                "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(rom_id) DO UPDATE SET path = excluded.path, "
                "size = excluded.size, sha1 = excluded.sha1, "
                "imported_at = CURRENT_TIMESTAMP",
                (rom_id, path, size, sha1),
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
    def upsert_metadata(self, game_id: int, fields: dict) -> None:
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
        """
        writable = {k: v for k, v in fields.items() if k in _METADATA_COLUMNS}
        with self.connect() as conn:
            if not writable:
                conn.execute(
                    "INSERT OR IGNORE INTO game_metadata (game_id) VALUES (?)",
                    (game_id,),
                )
                conn.commit()
                return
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

    def art_for(self, game_id: int, kind: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, game_id, kind, source, source_url, local_path, fetched_at "
                "FROM game_art WHERE game_id = ? AND kind = ?",
                (game_id, kind),
            ).fetchone()
        return dict(row) if row else None


# The owned rule (Boulder, docs/design-games.md §3): a game is owned
# only when EVERY catalog rom has a verified copy on file. These three
# fragments are the one definition, shared by search_games,
# count_search_games, system_stats and game_is_owned so the verdict can
# never drift between surfaces. They interpolate into SQL as constants —
# they are this module's own text, never user input.
_ROMS_TOTAL_SQL = "(SELECT COUNT(*) FROM game_roms r WHERE r.game_id = g.id)"
_ROMS_OWNED_SQL = (
    "(SELECT COUNT(*) FROM game_owned_files o "
    "JOIN game_roms r ON r.id = o.rom_id WHERE r.game_id = g.id)"
)
_OWNED_SQL = (
    f"CASE WHEN {_ROMS_TOTAL_SQL} > 0 AND {_ROMS_OWNED_SQL} = {_ROMS_TOTAL_SQL} "
    "THEN 1 ELSE 0 END"
)


# Columns upsert_metadata may write (the game_id key itself excluded).
_METADATA_COLUMNS = frozenset({
    "igdb_id", "name", "slug", "summary", "genres", "release_date",
    "developer", "publisher", "rating", "max_players_offline",
    "max_players_online", "coop", "splitscreen", "cover_url",
    "enrichment_state", "enrichment_error", "enriched_at",
})

# The subset of _METADATA_COLUMNS that describes the latest enrichment
# ATTEMPT rather than the matched record: on conflict these always take
# the new value (see upsert_metadata's merge rules).
_METADATA_BOOKKEEPING_COLUMNS = frozenset({
    "enrichment_state", "enrichment_error", "enriched_at",
})


def _escape_like(text: str) -> str:
    """Escape LIKE wildcards so a search string matches literally."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
