-- SoulSync — GAMES side catalog schema (database/games_library.db).
--
-- Layer-1 identity only (docs/design-games.md §3): the DAT universe per
-- system. Every game and rom a DAT knows about lives here whether or not a
-- copy is owned yet, which is what makes "missing" computable later —
-- owned copies (a P1 concern) diff against these tables.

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
