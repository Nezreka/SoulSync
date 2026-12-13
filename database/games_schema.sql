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

-- P2 additions (all CREATE TABLE IF NOT EXISTS, purely additive over v2):
-- game_wishlist (acquisition targets with region preference, monitoring, and
-- upgrade policy), game_unverified_files (loose/unverified copies tracked
-- separately so they NEVER count toward owned), game_downloads (active and
-- recent grabs across Prowlarr torrent/usenet and Soulseek), and
-- game_download_jobs (games-specific Downloads surface jobs: set extractions
-- and DAT hash-verification passed/failed results).

CREATE TABLE IF NOT EXISTS game_wishlist (
    id                INTEGER PRIMARY KEY,
    game_id           INTEGER NOT NULL UNIQUE REFERENCES games(id) ON DELETE CASCADE,
    region_preference TEXT,
    monitored         INTEGER NOT NULL DEFAULT 1,
    upgrade_policy    TEXT NOT NULL DEFAULT 'verified_and_chd',
    status            TEXT NOT NULL DEFAULT 'wanted',
    last_searched_at  TEXT,
    last_result       TEXT,
    added_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_wishlist_status ON game_wishlist (status);
CREATE INDEX IF NOT EXISTS idx_game_wishlist_monitored ON game_wishlist (monitored);

-- Loose or unverified dumps known for a game (e.g. pre-existing unverified
-- copies). Stored strictly outside game_owned_files so Boulder's owned rule
-- (only verified full rom sets count as owned) is never compromised, while
-- letting the wishlist upgrade engine target verified replacements.
CREATE TABLE IF NOT EXISTS game_unverified_files (
    id             INTEGER PRIMARY KEY,
    game_id        INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    path           TEXT NOT NULL UNIQUE,
    classification TEXT NOT NULL DEFAULT 'unknown',
    size           INTEGER,
    sha1           TEXT,
    discovered_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_unverified_game ON game_unverified_files (game_id);

-- Games acquisition downloads (torrent, usenet, soulseek).
CREATE TABLE IF NOT EXISTS game_downloads (
    id                  INTEGER PRIMARY KEY,
    wishlist_id         INTEGER REFERENCES game_wishlist(id) ON DELETE SET NULL,
    game_id             INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    system_code         TEXT NOT NULL,
    source              TEXT NOT NULL,
    release_title       TEXT NOT NULL,
    indexer_id          INTEGER,
    indexer_name        TEXT,
    client_ref          TEXT,
    client_id           TEXT,
    download_url        TEXT,
    username            TEXT,
    filename            TEXT,
    size_bytes          INTEGER,
    is_set_pack         INTEGER NOT NULL DEFAULT 0,
    is_upgrade          INTEGER NOT NULL DEFAULT 0,
    upgrade_reason      TEXT,
    status              TEXT NOT NULL DEFAULT 'queued',
    progress            REAL NOT NULL DEFAULT 0.0,
    speed_bps           INTEGER NOT NULL DEFAULT 0,
    eta_seconds         INTEGER,
    error               TEXT,
    candidate_pool_json TEXT,
    tried_refs_json     TEXT,
    verification_status TEXT,
    verification_detail TEXT,
    dest_path           TEXT,
    seeding_status      TEXT NOT NULL DEFAULT 'none',
    adopted             INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at        TEXT,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_downloads_status ON game_downloads (status);
CREATE INDEX IF NOT EXISTS idx_game_downloads_game ON game_downloads (game_id);
CREATE INDEX IF NOT EXISTS idx_game_downloads_seeding ON game_downloads (seeding_status);

-- Games-specific Downloads surface job records (docs/design-games.md §4):
--   job_type = 'set_extraction'    -> cartridge full-set selective extraction
--   job_type = 'hash_verification' -> DAT hash check outcome (passed / failed)
CREATE TABLE IF NOT EXISTS game_download_jobs (
    id          INTEGER PRIMARY KEY,
    download_id INTEGER REFERENCES game_downloads(id) ON DELETE SET NULL,
    game_id     INTEGER REFERENCES games(id) ON DELETE CASCADE,
    system_code TEXT NOT NULL,
    job_type    TEXT NOT NULL,
    source      TEXT,
    title       TEXT NOT NULL,
    status      TEXT NOT NULL,
    detail      TEXT,
    stats_json  TEXT,
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_download_jobs_type ON game_download_jobs (job_type);
CREATE INDEX IF NOT EXISTS idx_game_download_jobs_download ON game_download_jobs (download_id);
CREATE INDEX IF NOT EXISTS idx_game_download_jobs_created ON game_download_jobs (created_at);
