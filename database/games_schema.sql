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
    catalog_source TEXT NOT NULL DEFAULT 'dat',
    -- a disc of a multi-disc game: the set's name (the DAT name without its
    -- "(Disc N)") and the disc's number. NULL / 0 for a single disc or a cart
    disc_set TEXT,
    disc_number INTEGER NOT NULL DEFAULT 0,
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
    -- roms that are one requirement in another form (an N64 cart as .z64,
    -- .v64 or .n64): any one of the group owns it. NULL: the rom is its own
    alt_group TEXT,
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
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- 1: kept without a checksum check (an .rvz with no DolphinTool)
    unchecked   INTEGER NOT NULL DEFAULT 0,
    -- 1: indexed in place in a collection soulsync never writes to (#2738)
    external    INTEGER NOT NULL DEFAULT 0,
    -- the rom inside a zip / 7z at path, for an indexed archive (#2739)
    archive_member TEXT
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
    age_rating          TEXT,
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
    updated_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- the attempt cap counts a wish's stalled releases from here
    stall_floor_id    INTEGER NOT NULL DEFAULT 0,
    -- downloads started for the wish since its attempts were last reset
    -- (core/games/acq_guard.py: the budget), searches in a row that found
    -- nothing (the doubling wait), and why it stopped, when it did
    grab_count        INTEGER NOT NULL DEFAULT 0,
    search_misses     INTEGER NOT NULL DEFAULT 0,
    stopped_reason    TEXT,
    stopped_at        TEXT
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
    ref_key             TEXT,
    verification_status TEXT,
    verification_detail TEXT,
    dest_path           TEXT,
    seeding_status      TEXT NOT NULL DEFAULT 'none',
    adopted             INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at        TEXT,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- 1: cleared from the Downloads list. a release that failed the check
    -- stays as a cleared row, so it's never grabbed again
    cleared             INTEGER NOT NULL DEFAULT 0,
    -- the stall clock, in wall-clock epoch seconds (core/games/stall.py):
    -- when the last good stretch began and how far along it was then, since
    -- when it's been stuck and why, and a "keep waiting" until
    progress_at         REAL,
    progress_mark       REAL,
    stuck_since         REAL,
    stuck_kind          TEXT,
    stall_snoozed_until REAL,
    -- 1: given up on as stalled. like a failed check, never grabbed again
    blocklisted         INTEGER NOT NULL DEFAULT 0,
    -- which try of one search this is
    attempt             INTEGER NOT NULL DEFAULT 1,
    -- the last look (a longer gap is downtime, not stuck time) and what the
    -- clock measures ('bytes' for a torrent, 'pct' for the rest)
    last_checked_at     REAL,
    clock_unit          TEXT,
    -- 1: you skipped it ("Try another release"): blocklisted, not a stall
    skipped_by_user     INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_game_downloads_status ON game_downloads (status);
CREATE INDEX IF NOT EXISTS idx_game_downloads_game ON game_downloads (game_id);
CREATE INDEX IF NOT EXISTS idx_game_downloads_seeding ON game_downloads (seeding_status);
CREATE INDEX IF NOT EXISTS idx_game_downloads_wish ON game_downloads (wishlist_id);
CREATE INDEX IF NOT EXISTS idx_game_downloads_created ON game_downloads (created_at);

-- What failed for one wish, never tried for it again (core/games/acq_guard.py):
-- entry is 'ref:<candidate ref_key>', 'sha1:<file checksum>' or 'peer:<soulseek
-- user>'. it survives Clear failed and restarts; Reset on the wish clears it.
CREATE TABLE IF NOT EXISTS game_wish_blocklist (
    id            INTEGER PRIMARY KEY,
    wishlist_id   INTEGER NOT NULL REFERENCES game_wishlist(id) ON DELETE CASCADE,
    entry         TEXT NOT NULL,
    kind          TEXT NOT NULL,
    reason        TEXT,
    release_title TEXT,
    download_id   INTEGER,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (wishlist_id, entry)
);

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

-- P3/P4 + Watchlist additions (all CREATE TABLE IF NOT EXISTS, purely additive
-- over v3): game_watchlist (series/dev/publisher, scene translations/hacks,
-- DAT-update watches), game_cores (user-downloaded libretro cores + version
-- hashes), game_overrides (per-game core & Run-Ahead), game_saves (durable
-- SRAM), game_save_states (version-tagged states, Instant Resume, insurance
-- ring buffer), game_save_backups, game_sessions (first-class sessions +
-- handoff state machine + co-op slots), game_session_chat,
-- game_controller_profiles, and game_permissions.

CREATE TABLE IF NOT EXISTS game_watchlist (
    id               INTEGER PRIMARY KEY,
    kind             TEXT NOT NULL,
    target           TEXT NOT NULL,
    system_code      TEXT NOT NULL DEFAULT '',
    game_id          INTEGER REFERENCES games(id) ON DELETE CASCADE,
    region_preference TEXT,
    auto_wishlist    INTEGER NOT NULL DEFAULT 1,
    config_json      TEXT,
    last_matched_at  TEXT,
    last_match_count INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (kind, target, system_code)
);

CREATE TABLE IF NOT EXISTS game_cores (
    id                     INTEGER PRIMARY KEY,
    core_id                TEXT NOT NULL UNIQUE,
    system_code            TEXT NOT NULL,
    installed_path         TEXT,
    version_hash           TEXT,
    remote_version         TEXT,
    update_available       INTEGER NOT NULL DEFAULT 0,
    serialization_verified INTEGER NOT NULL DEFAULT 0,
    installed_at           TEXT,
    updated_at             TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- every installed version of a core (core/games/core_versions.py); game_cores
-- names the one games run on unless they're held to another
CREATE TABLE IF NOT EXISTS game_core_versions (
    id             INTEGER PRIMARY KEY,
    core_id        TEXT NOT NULL,
    version_hash   TEXT NOT NULL UNIQUE,
    source         TEXT NOT NULL DEFAULT 'latest',
    label          TEXT NOT NULL DEFAULT '',
    installed_path TEXT NOT NULL,
    installed_at   TEXT NOT NULL
);

-- an admin's own settings for a core, for every game on it
CREATE TABLE IF NOT EXISTS game_core_settings (
    core_id       TEXT PRIMARY KEY,
    settings_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS game_overrides (
    game_id                   INTEGER PRIMARY KEY REFERENCES games(id) ON DELETE CASCADE,
    core_id                   TEXT,
    run_ahead_frames          INTEGER,
    run_ahead_second_instance INTEGER NOT NULL DEFAULT 0,
    crt_shader                TEXT NOT NULL DEFAULT 'integer',
    updated_at                TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS game_saves (
    id         INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL DEFAULT 1,
    game_id    INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    sram_path  TEXT NOT NULL,
    size       INTEGER NOT NULL DEFAULT 0,
    sha256     TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (profile_id, game_id)
);

CREATE TABLE IF NOT EXISTS game_save_states (
    id                INTEGER PRIMARY KEY,
    profile_id        INTEGER NOT NULL DEFAULT 1,
    game_id           INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    session_id        TEXT,
    kind              TEXT NOT NULL,
    slot              INTEGER NOT NULL DEFAULT 0,
    core_id           TEXT NOT NULL,
    core_version_hash TEXT NOT NULL,
    state_path        TEXT NOT NULL,
    size              INTEGER NOT NULL DEFAULT 0,
    label             TEXT,
    created_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- an Instant Resume: what the game's own save held when it was made ('' for
    -- none). one that's different at the next start was written after it
    save_sha256       TEXT
);

CREATE INDEX IF NOT EXISTS idx_game_save_states_lookup
    ON game_save_states (profile_id, game_id, kind, slot);

CREATE TABLE IF NOT EXISTS game_save_backups (
    id          INTEGER PRIMARY KEY,
    profile_id  INTEGER NOT NULL DEFAULT 1,
    game_id     INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    backup_path TEXT NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    sha256      TEXT,
    reason      TEXT NOT NULL DEFAULT 'scheduled',
    created_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS game_sessions (
    id                   TEXT PRIMARY KEY,
    game_id              INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    system_code          TEXT NOT NULL,
    core_id              TEXT NOT NULL,
    core_version_hash    TEXT NOT NULL,
    host_profile_id      INTEGER NOT NULL DEFAULT 1,
    host_client_kind     TEXT NOT NULL DEFAULT 'desktop',
    state                TEXT NOT NULL DEFAULT 'playing',
    handoff_state        TEXT NOT NULL DEFAULT 'HOST_DRIVING',
    handoff_epoch        INTEGER NOT NULL DEFAULT 1,
    driver_profile_id    INTEGER NOT NULL DEFAULT 1,
    preflight_profile_id INTEGER,
    active_disc_index    INTEGER NOT NULL DEFAULT 0,
    disc_count           INTEGER NOT NULL DEFAULT 1,
    run_ahead_active     INTEGER NOT NULL DEFAULT 0,
    cpu_cost_pct         REAL NOT NULL DEFAULT 0.0,
    gpu_encode_pct       REAL NOT NULL DEFAULT 0.0,
    bitrate_kbps         INTEGER NOT NULL DEFAULT 0,
    slots_json           TEXT NOT NULL DEFAULT '{}',
    viewers_json         TEXT NOT NULL DEFAULT '[]',
    telemetry_json       TEXT NOT NULL DEFAULT '{}',
    started_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_activity_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at             TEXT,
    stopped              TEXT -- why it stopped by itself (a crash, a restart of the server), else NULL
);

CREATE INDEX IF NOT EXISTS idx_game_sessions_state ON game_sessions (state);
CREATE INDEX IF NOT EXISTS idx_game_sessions_host ON game_sessions (host_profile_id, state);

CREATE TABLE IF NOT EXISTS game_session_chat (
    id         INTEGER PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
    profile_id INTEGER NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'message',
    body       TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_session_chat_session ON game_session_chat (session_id, id);

CREATE TABLE IF NOT EXISTS game_controller_profiles (
    id             INTEGER PRIMARY KEY,
    profile_id     INTEGER NOT NULL DEFAULT 1,
    system_code    TEXT NOT NULL DEFAULT 'default',
    name           TEXT NOT NULL,
    mapping_json   TEXT NOT NULL,
    rumble_enabled INTEGER NOT NULL DEFAULT 1,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (profile_id, system_code, name)
);

CREATE TABLE IF NOT EXISTS game_permissions (
    profile_id          INTEGER PRIMARY KEY,
    can_play            INTEGER NOT NULL DEFAULT 1,
    can_watch           INTEGER NOT NULL DEFAULT 1,
    can_request_control INTEGER NOT NULL DEFAULT 1,
    can_join_coop       INTEGER NOT NULL DEFAULT 1,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- a scanned file's hashes while it's unchanged (#2735): a rescan of a big
-- collection only reads what changed. matching against the catalog still
-- runs every scan, so a newer DAT is always used
CREATE TABLE IF NOT EXISTS game_scan_cache (
    path     TEXT NOT NULL,
    system   TEXT NOT NULL,
    size     INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    payload  TEXT NOT NULL,
    PRIMARY KEY (path, system)
);

-- where each metadata field / art kind of a game came from and whether it's
-- locked (#2778 #2780). field: a game_metadata column, or 'art:<kind>'.
-- source: user / gamelist / romm / igdb / screenscraper / libretro. locks are
-- enforced by triggers (core/games/field_state.py install_lock_triggers)
CREATE TABLE IF NOT EXISTS game_field_state (
    game_id    INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    field      TEXT NOT NULL,
    source     TEXT,
    locked     INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- when a gaps-only scrape last asked for this empty field and the
    -- sources had nothing: not asked again for a while (#2778)
    tried_at   TEXT,
    PRIMARY KEY (game_id, field)
) WITHOUT ROWID;

-- artwork, videos and manuals referenced where they already sit (#2779): a
-- configured media root (game_settings media_roots) plus a path inside it,
-- or '@managed' for a copy in soulsync's own media folder. game_art rows
-- point here with local_path 'ref:<key>'. removing a game never touches
-- the file. status: ok / missing (root readable, file gone) / offline
-- (root not reachable: the reference is kept for when it's back)
CREATE TABLE IF NOT EXISTS game_media_refs (
    key        TEXT PRIMARY KEY,
    root       TEXT NOT NULL,
    rel_path   TEXT NOT NULL,
    kind       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'ok',
    size       INTEGER,
    checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_media_refs_status ON game_media_refs (status);

-- what a metadata migration already brought in (#2776 #2777 #2781): one row
-- per source record (a gamelist entry by system + path, a RomM rom by id),
-- so a rerun updates the same game instead of adding anything twice
CREATE TABLE IF NOT EXISTS game_import_links (
    source      TEXT NOT NULL,
    source_key  TEXT NOT NULL,
    game_id     INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    fields      TEXT,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (source, source_key)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_game_import_links_game ON game_import_links (game_id);
CREATE INDEX IF NOT EXISTS idx_game_art_local_path ON game_art (local_path);

-- v21: Remote streaming hosts — PC/Steam (Sunshine/Apollo via Moonlight) and
-- PlayStation 5/4 (Remote Play via Chiaki). Credentials (TLS client cert/key,
-- PlayStation RP-Key / Regist-Key / PSN Account ID) live strictly in
-- credentials_json and are never exposed in public API responses.
CREATE TABLE IF NOT EXISTS game_remote_hosts (
    id               TEXT PRIMARY KEY,
    kind             TEXT NOT NULL CHECK (kind IN ('moonlight', 'chiaki')),
    name             TEXT NOT NULL,
    host             TEXT NOT NULL,
    port             INTEGER NOT NULL DEFAULT 0,
    mac_address      TEXT,
    paired           INTEGER NOT NULL DEFAULT 0,
    credentials_json TEXT NOT NULL DEFAULT '{}',
    metadata_json    TEXT NOT NULL DEFAULT '{}',
    last_seen_at     TEXT,
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_game_remote_hosts_kind ON game_remote_hosts (kind);

-- v22: a console paired again for another PSN account. the first pairing stays
-- on game_remote_hosts
CREATE TABLE IF NOT EXISTS game_remote_accounts (
    id               TEXT PRIMARY KEY,
    host_id          TEXT NOT NULL REFERENCES game_remote_hosts(id) ON DELETE CASCADE,
    name             TEXT NOT NULL,
    credentials_json TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- v22: who plays a console or PC, and as which account ('' is the first
-- pairing). admins always may: a row of theirs only picks the account
CREATE TABLE IF NOT EXISTS game_remote_players (
    host_id          TEXT NOT NULL REFERENCES game_remote_hosts(id) ON DELETE CASCADE,
    profile_id       INTEGER NOT NULL,
    account_id       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (host_id, profile_id)
);
