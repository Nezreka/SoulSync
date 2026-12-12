-- SoulSync — GAMES side catalog schema (database/games_library.db).
--
-- Layer-1 identity (docs/design-games.md §3): the DAT universe per
-- system. Every game and rom a DAT knows about lives here whether or not a
-- copy is owned yet, which is what makes "missing" computable.
--
-- P1a additions (all CREATE TABLE IF NOT EXISTS, so an existing P0
-- database gains them on its next init with no migration step and no
-- change to the P0 tables): game_settings (the side's own key/value
-- store, mirroring video_settings), game_owned_files (the verified
-- copies the importer filed), game_metadata (the layer-2 enrichment
-- record per game), and game_art (resolved artwork per game, pointing
-- at files in the local art cache).

CREATE TABLE IF NOT EXISTS game_systems (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    dat_source TEXT NOT NULL DEFAULT 'no-intro'
);

CREATE TABLE IF NOT EXISTS games (
    id INTEGER PRIMARY KEY,
    system_id INTEGER NOT NULL REFERENCES game_systems(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    region TEXT,
    revision TEXT,
    UNIQUE (system_id, name)
);

CREATE TABLE IF NOT EXISTS game_roms (
    id INTEGER PRIMARY KEY,
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    size INTEGER,
    crc32 TEXT,
    md5 TEXT,
    sha1 TEXT,
    UNIQUE (game_id, name)
);

CREATE INDEX IF NOT EXISTS idx_game_roms_sha1 ON game_roms (sha1);
CREATE INDEX IF NOT EXISTS idx_game_roms_md5 ON game_roms (md5);
CREATE INDEX IF NOT EXISTS idx_game_roms_crc32 ON game_roms (crc32);
CREATE INDEX IF NOT EXISTS idx_games_system ON games (system_id);

-- Games-side settings. KEY/VALUE, mirroring video_settings in the video
-- database: each side keeps its own service credentials in its own store.
-- Value is a plain string (secrets included — this DB is a local file,
-- the same posture as video_settings).
CREATE TABLE IF NOT EXISTS game_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Owned copies: one row per catalog rom the importer has filed into the
-- library (the filed bytes were hash-verified at filing time — see
-- core/games/importer.py). Owned vs missing for a game follows
-- Boulder's rule: a game is owned only when ALL of its roms have a row
-- here (a partially filed set is progress, not ownership).
CREATE TABLE IF NOT EXISTS game_owned_files (
    id          INTEGER PRIMARY KEY,
    rom_id      INTEGER NOT NULL UNIQUE REFERENCES game_roms(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,
    size        INTEGER,
    sha1        TEXT,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Layer-2 metadata per catalog game (docs/design-games.md §3): the IGDB
-- record plus the enrichment bookkeeping. A game with no row here has
-- never been attempted — its enrichment state reads as 'pending'.
-- enrichment_state: pending / enriched / no_match / failed.
CREATE TABLE IF NOT EXISTS game_metadata (
    game_id             INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    igdb_id             INTEGER,
    name                TEXT,
    slug                TEXT,
    summary             TEXT,
    genres              TEXT,
    release_date        TEXT,
    developer           TEXT,
    publisher           TEXT,
    rating              REAL,
    max_players_offline INTEGER,
    max_players_online  INTEGER,
    coop                INTEGER,
    splitscreen         INTEGER,
    cover_url           TEXT,
    enrichment_state    TEXT NOT NULL DEFAULT 'pending',
    enrichment_error    TEXT,
    enriched_at         TEXT,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Resolved artwork per game: one current file per kind, downloaded once
-- into the games art cache (core/games/artcache.py); local_path is the
-- file on disk, source says which layer provided it (screenscraper /
-- libretro / igdb). kind: boxart / boxart_3d / wheel / screenshot /
-- fanart / title_screen / manual.
CREATE TABLE IF NOT EXISTS game_art (
    id         INTEGER PRIMARY KEY,
    game_id    INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    kind       TEXT NOT NULL,
    source     TEXT NOT NULL,
    source_url TEXT,
    local_path TEXT NOT NULL,
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (game_id, kind)
);

CREATE INDEX IF NOT EXISTS idx_game_art_game ON game_art (game_id);
CREATE INDEX IF NOT EXISTS idx_games_name ON games (name);
