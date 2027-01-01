"""Schema + migration helpers for the Library Manager v2 subsystem.

Why a parallel schema?
----------------------
The legacy library (``artists`` / ``albums`` / ``tracks`` in
``database/music_database.py``) is a read-only mirror of the media server: artist
is a single string FK, every track has exactly one ``artist_id`` / ``album_id`` and
one nullable ``file_path``. It cannot express multi-artist tracks, monitoring,
import/processing status, the single-vs-album relationship, or the separation
between "track metadata" and "the physical file".

Library v2 models these explicitly, Lidarr-style, by separating three concerns:

- **Metadata**  — what the recording *is* (``lib2_artists`` / ``lib2_albums`` /
  ``lib2_tracks``), independent of any file.
- **Configuration** — what the *user* wants (``monitored`` / ``monitor_new_items``
  flags live on the metadata rows).
- **Physical file** — what is actually on disk (``lib2_track_files``), linked to a
  track but able to exist before a link is made (manual-import staging) and able to
  represent the same recording appearing as both a single and an album track.

Multi-artist is modelled with junction tables (``lib2_album_artists`` /
``lib2_track_artists``) so a song by two artists is stored once but shows under
both.

The schema is created idempotently — ``ensure_library_v2_schema`` runs
``CREATE TABLE IF NOT EXISTS`` at startup, so existing installs upgrade silently.
The caller owns the transaction (we don't commit), so this composes with the other
schema-init steps in ``MusicDatabase._initialize_database``.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from utils.logging_config import get_logger

from core.library2.locks import DDL as _LOCK_DDL

logger = get_logger("database.library2_schema")


# a start-up pass that reads the whole library runs at most this often
RECORDING_HOME_EVERY_S = 24 * 3600


def _pass_ran_recently(conn, name: str, every_s: float) -> bool:
    """the pass finished less than ``every_s`` ago (lib2_startup_passes);
    False when that can't be read, so the pass runs as before"""
    import time
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_startup_passes"
                     " (name TEXT PRIMARY KEY, done_at REAL NOT NULL)")
        row = conn.execute("SELECT done_at FROM lib2_startup_passes WHERE name=?",
                           (name,)).fetchone()
        return bool(row) and time.time() - float(row[0]) < every_s
    except Exception:  # noqa: BLE001
        return False


def _pass_done(conn, name: str) -> None:
    import time
    try:
        conn.execute("INSERT OR REPLACE INTO lib2_startup_passes (name, done_at) VALUES (?, ?)",
                     (name, time.time()))
    except Exception as exc:  # noqa: BLE001 - it simply runs again next start
        logger.debug("startup pass %s not marked done: %s", name, exc)


# --- Artists -----------------------------------------------------------------
# One row per artist. ``monitored`` / ``monitor_new_items`` are user config;
# everything else is metadata. ``external_ids`` is a JSON object keyed by source
# ('spotify'|'musicbrainz'|'deezer'|...) for the long tail; the two IDs the
# importer dedupes on get their own indexed columns.
LIB2_ARTISTS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_artists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_key TEXT,                                    -- normalize_name(name): indexed dedup key, never displayed (iss29-D13)
    sort_name TEXT,
    spotify_id TEXT,
    musicbrainz_id TEXT,
    external_ids TEXT NOT NULL DEFAULT '{}',
    image_url TEXT,
    art_locked INTEGER NOT NULL DEFAULT 0,             -- user-selected artwork survives server/provider refreshes
    genres TEXT NOT NULL DEFAULT '[]',
    summary TEXT,
    style TEXT,
    mood TEXT,
    label TEXT,
    aliases TEXT NOT NULL DEFAULT '[]',
    banner_url TEXT,
    enrichment TEXT NOT NULL DEFAULT '{}',            -- provider-keyed extra bio/stats (lastfm/genius/discogs; see importer._artist_enrichment_payload)
    monitored INTEGER NOT NULL DEFAULT 0,
    monitor_new_items TEXT NOT NULL DEFAULT 'all',   -- 'all' | 'none' | 'new'
    quality_profile_id INTEGER REFERENCES quality_profiles(id) ON DELETE RESTRICT,
    quality_profile_explicit INTEGER NOT NULL DEFAULT 0,
    canonical_artist_id INTEGER REFERENCES lib2_artists(id) ON DELETE SET NULL, -- self-ref; NULL = canonical/standalone. Set = alias of that row (§40 registry: same real artist under a different, unlinked provider identity — see core/library2/artist_aliases.py)
    soul_id TEXT,                                     -- deterministic content id every SoulSync node computes alike (core/soulid_worker.py); Hydrabase's key, not a provider's answer
    soul_id_path TEXT,                                -- which derivation produced soul_id: 'canonical' | 'album' | 'name' (only 'canonical' is reproducible off-install)
    server_source TEXT,                               -- compatibility projection; durable media identities live in lib2_media_server_mappings
    server_id TEXT,                                   -- compatibility projection of the last observed server id
    legacy_artist_id INTEGER,                         -- source row in legacy `artists`
    legacy_import_run_id TEXT,                        -- last complete legacy snapshot that saw it
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

# --- Quality profiles --------------------------------------------------------
# Library v2 uses the APP-WIDE ``quality_profiles`` table (core/quality/schema.py)
# — the same rows the wishlist/download/import pipeline resolves live via
# ``core/quality/selection.load_profile_by_id``. The ``quality_profile_id``
# columns on lib2 rows are plain pointers into that table. (An earlier draft
# kept a parallel ``lib2_quality_profiles`` table; it predated the app-wide
# table's extraction and meant lib2 assignments never reached the pipeline —
# ``_migrate_lib2_profiles_to_app_wide`` below converges old installs.)

# --- Albums (releases; a "single" is an album row with type='single') --------
LIB2_ALBUMS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_albums (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    primary_artist_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    album_type TEXT NOT NULL DEFAULT 'album',         -- 'album'|'single'|'ep'|'compilation'|'live'|...
    album_type_known INTEGER NOT NULL DEFAULT 0,
    secondary_types TEXT NOT NULL DEFAULT '[]',       -- JSON array of extra tags
    filed_release TEXT NOT NULL DEFAULT '{}',         -- how the last download filed it ($albumtype inputs); reorganize reuses it
    release_date TEXT,
    year INTEGER,
    original_release_date TEXT,                       -- when the release first came out (#2053), the Album Release Year healer's
    spotify_id TEXT,
    musicbrainz_id TEXT,                              -- MB *release* id, same namespace as lib2_release_editions.musicbrainz_id
    musicbrainz_release_group_id TEXT,                -- MB *release group*: the level several pressings share (core/library2/mb_reconcile.py)
    external_ids TEXT NOT NULL DEFAULT '{}',
    enrichment TEXT NOT NULL DEFAULT '{}',            -- provider-keyed payload (lastfm stats/wiki, discogs release detail, bandcamp)
    image_url TEXT,
    art_locked INTEGER NOT NULL DEFAULT 0,             -- user-selected artwork survives server/provider refreshes
    genres TEXT NOT NULL DEFAULT '[]',
    explicit INTEGER,
    label TEXT,
    upc TEXT,                                          -- barcode; provider-neutral identifier like isrc on tracks
    track_count INTEGER,
    duration INTEGER,                                  -- total runtime in ms, as the server/import reported it
    expected_track_count INTEGER,                      -- true total from metadata (for have/missing)
    tracklist_json TEXT,                               -- cached canonical tracklist (missing-track titles)
    tracklist_status TEXT NOT NULL DEFAULT 'idle',     -- idle | pending | failed | ready
    tracklist_attempts INTEGER NOT NULL DEFAULT 0,
    tracklist_error TEXT,
    tracklist_retry_at TIMESTAMP,
    origin TEXT NOT NULL DEFAULT 'library',            -- provenance only; ownership lives in active file rows
    stable_id TEXT,                                    -- provider-less identity (audit P1-12); minted once, survives reset+reimport
    soul_id TEXT,                                      -- deterministic content id (see lib2_artists.soul_id); NOT stable_id, which is lib2's own minted identity
    monitored INTEGER NOT NULL DEFAULT 1,
    quality_profile_id INTEGER REFERENCES quality_profiles(id) ON DELETE RESTRICT,
    quality_profile_explicit INTEGER NOT NULL DEFAULT 0,
    server_source TEXT,                                -- media server that reported this row
    server_id TEXT,                                    -- that server's own id
    legacy_album_id INTEGER,                           -- source row in legacy `albums`
    legacy_import_run_id TEXT,                         -- last complete legacy snapshot that saw it
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (primary_artist_id) REFERENCES lib2_artists(id) ON DELETE CASCADE
)
"""

# --- Album <-> Artist junction (multi-artist albums) -------------------------
LIB2_ALBUM_ARTISTS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_album_artists (
    album_id INTEGER NOT NULL,
    artist_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'primary',             -- 'primary'|'featured'|'various'
    PRIMARY KEY (album_id, artist_id),
    FOREIGN KEY (album_id) REFERENCES lib2_albums(id) ON DELETE CASCADE,
    FOREIGN KEY (artist_id) REFERENCES lib2_artists(id) ON DELETE CASCADE
)
"""

# --- Tracks (metadata, file-independent) -------------------------------------
# ``canonical_track_id`` links the same recording across releases (e.g. a single
# that also appears on an album). NULL = this row is its own canonical. The dedup
# UI uses this to offer keep-single / keep-album / move / remove without losing
# the relationship.
LIB2_TRACKS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    track_number INTEGER,
    disc_number INTEGER DEFAULT 1,
    duration INTEGER,                                 -- milliseconds
    isrc TEXT,
    musicbrainz_id TEXT,
    spotify_id TEXT,                                  -- for wishlist mirroring
    external_ids TEXT NOT NULL DEFAULT '{}',           -- long-tail provider ids (deezer/tidal/qobuz/itunes/...); isrc/mbid/spotify keep their own columns above
    enrichment TEXT NOT NULL DEFAULT '{}',             -- provider-keyed payload (lastfm stats/tags, genius description, bandcamp)
    bpm REAL,
    explicit INTEGER,
    genius_lyrics TEXT,
    copyright TEXT,
    original_release_date TEXT,                       -- a song's own first release on a compilation (#2053)
    play_count INTEGER NOT NULL DEFAULT 0,
    last_played TIMESTAMP,
    stable_id TEXT,                                   -- provider-less identity (audit P1-12); minted once, survives reset+reimport
    soul_id TEXT,                                     -- song-level content id: artist + title, so a single and its album cut share it
    album_soul_id TEXT,                               -- release-specific: artist + album + title
    monitored INTEGER NOT NULL DEFAULT 1,
    quality_profile_id INTEGER REFERENCES quality_profiles(id) ON DELETE RESTRICT,
    quality_profile_explicit INTEGER NOT NULL DEFAULT 0,
    canonical_track_id INTEGER,                       -- self-ref; NULL = canonical
    server_source TEXT,                               -- media server that reported this row
    server_id TEXT,                                   -- that server's own id; play counts arrive keyed by it
    track_artist TEXT,                                -- per-track credit when it differs from the album artist (compilations, features)
    legacy_track_id INTEGER,                          -- source row in legacy `tracks`
    legacy_import_run_id TEXT,                        -- last complete legacy snapshot that saw it
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (album_id) REFERENCES lib2_albums(id) ON DELETE CASCADE,
    FOREIGN KEY (canonical_track_id) REFERENCES lib2_tracks(id) ON DELETE SET NULL
)
"""

# --- Track <-> Artist junction (multi-artist tracks) -------------------------
LIB2_TRACK_ARTISTS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_track_artists (
    track_id INTEGER NOT NULL,
    artist_id INTEGER NOT NULL,
    role TEXT NOT NULL DEFAULT 'primary',             -- 'primary'|'featured'
    position INTEGER NOT NULL DEFAULT 0,              -- credited order
    PRIMARY KEY (track_id, artist_id),
    FOREIGN KEY (track_id) REFERENCES lib2_tracks(id) ON DELETE CASCADE,
    FOREIGN KEY (artist_id) REFERENCES lib2_artists(id) ON DELETE CASCADE
)
"""

# --- Track files (physical files; the DB-row <-> file link) ------------------
# A file row can exist before it is linked to a track (``track_id`` NULL) for
# manual-import staging. ``import_status`` / ``processing_status`` /
# ``verification_status`` capture pipeline state; ``tags_json`` /
# ``missing_tags_json`` / ``metadata_gaps_json`` cache the computed tag picture so
# the UI doesn't re-read every file on each request. ``content_hash`` powers
# duplicate / single-also-on-album detection.
LIB2_TRACK_FILES_DDL = """
CREATE TABLE IF NOT EXISTS lib2_track_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER,
    path TEXT NOT NULL,
    original_path TEXT,                               -- staging / download origin
    size INTEGER,
    bitrate INTEGER,
    sample_rate INTEGER,
    bit_depth INTEGER,
    format TEXT,                                      -- 'flac'|'mp3'|'m4a'|...
    quality_tier TEXT,                                -- computed: 'lossless'|'lossy_high'|...
    source TEXT,                                      -- where it came from (soulseek|tidal|...)
    server_source TEXT,                               -- independent media-server contribution
    import_status TEXT NOT NULL DEFAULT 'imported',   -- 'imported'|'staged'|'pending'|'failed'
    processing_status TEXT,                           -- mirrors download pipeline state
    verification_status TEXT,                         -- 'verified'|'unverified'|'force_imported'
    acoustid_status TEXT,                             -- 'pass'|'skip'|'fail'|NULL
    pipeline_result_json TEXT NOT NULL DEFAULT '{}',  -- deep-dive A7/C4: compact import-pipeline
                                                       -- detail (acoustid_message, quality_fallback)
                                                       -- not covered by a dedicated column
    tags_json TEXT NOT NULL DEFAULT '{}',             -- present tags snapshot
    missing_tags_json TEXT NOT NULL DEFAULT '[]',     -- list of missing tag keys
    metadata_gaps_json TEXT NOT NULL DEFAULT '[]',    -- list of gap descriptors
    content_hash TEXT,                                -- for dedup / single-vs-album
    is_primary INTEGER NOT NULL DEFAULT 0,            -- exactly one per track (ADR-03)
    primary_manual INTEGER NOT NULL DEFAULT 0,        -- explicit user choice; automatic election must preserve it
    profile_rank INTEGER,                             -- rank under the track's quality profile (NULL: unranked)
    file_role TEXT NOT NULL DEFAULT 'master',         -- 'master'|'derivative'|'alternate'
    derived_from_file_id INTEGER,                     -- generated from this retained source file
    acquired_quality_json TEXT,                       -- quality before configured output transforms
    retention_json TEXT,                              -- applied retention/output transforms
    file_state TEXT NOT NULL DEFAULT 'active',        -- 'active'|'missing_suspected'|'missing_confirmed'|'quarantined'|'deleted'
    missing_since TIMESTAMP,
    missing_scan_count INTEGER NOT NULL DEFAULT 0,
    legacy_track_id INTEGER,                          -- non-NULL only for legacy-import-owned files
    legacy_import_run_id TEXT,                        -- last complete legacy snapshot that saw it
    owner_profile_id INTEGER,                         -- whose library this file belongs to; NULL = the shared library (every row today)
    legacy_source_path TEXT,                          -- last source observation; native renames keep path independent
    added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (track_id) REFERENCES lib2_tracks(id) ON DELETE SET NULL,
    FOREIGN KEY (derived_from_file_id) REFERENCES lib2_track_files(id) ON DELETE SET NULL
)
"""

# Passive provenance of a physical file: which legacy library row observed it and,
# when the legacy playlist data proves it, which playlist it was saved for. Never
# an ownership claim; the file's root decides the library.
LIB2_FILE_ORIGINS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_file_origins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id INTEGER NOT NULL,
    legacy_track_id INTEGER NOT NULL,
    owner_profile_id INTEGER,
    playlist_name TEXT,
    source TEXT,
    source_playlist_id TEXT,
    UNIQUE (file_id, legacy_track_id),
    FOREIGN KEY (file_id) REFERENCES lib2_track_files(id) ON DELETE CASCADE
)
"""

# the "could be better" counts' fingerprint indexes (review 5 W2-WE-5),
# created after the additive migration; the quality-profile column rebuild
# drops them first, since an index over a column blocks DROP COLUMN
_PROFILE_FINGERPRINT_INDEX_SQL = (
    ("lib2_tracks", "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_profile_explicit "
                    "ON lib2_tracks(quality_profile_id) WHERE quality_profile_explicit=1"),
    ("lib2_albums", "CREATE INDEX IF NOT EXISTS idx_lib2_albums_profile_explicit "
                    "ON lib2_albums(quality_profile_id) WHERE quality_profile_explicit=1"),
    ("lib2_artists", "CREATE INDEX IF NOT EXISTS idx_lib2_artists_profile_state "
                     "ON lib2_artists(quality_profile_id, quality_profile_explicit, "
                     "canonical_artist_id)"),
)
_PROFILE_FINGERPRINT_INDEXES = {
    "lib2_tracks": ("idx_lib2_tracks_profile_explicit",),
    "lib2_albums": ("idx_lib2_albums_profile_explicit",),
    "lib2_artists": ("idx_lib2_artists_profile_state",),
}

_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_lib2_artists_name ON lib2_artists(name)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_artists_spotify ON lib2_artists(spotify_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_artists_mbid ON lib2_artists(musicbrainz_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_artists_legacy ON lib2_artists(legacy_artist_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_artist ON lib2_albums(primary_artist_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_type ON lib2_albums(album_type)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_legacy ON lib2_albums(legacy_album_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_origin ON lib2_albums(origin)",
    # the release calendar reads a window of days (core/library2/release_calendar)
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_release_date ON lib2_albums(release_date)",
    # imports on the soulsync media server look the album up by these, once
    # per track inside the import transaction (album_grouping, side_effects):
    # unindexed that was a full table scan per downloaded track
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_server ON lib2_albums(server_source, server_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_spotify ON lib2_albums(spotify_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_album_artists_artist ON lib2_album_artists(artist_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_album ON lib2_tracks(album_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_isrc ON lib2_tracks(isrc)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_isrc_nocase ON lib2_tracks(isrc COLLATE NOCASE)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_spotify_nocase ON lib2_tracks(spotify_id COLLATE NOCASE)",
    # exact spotify id lookups (mirrored-playlist ownership ORs it with the
    # external_ids arms; the NOCASE index cannot serve `=` there)
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_spotify ON lib2_tracks(spotify_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_canonical ON lib2_tracks(canonical_track_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_legacy ON lib2_tracks(legacy_track_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_track_artists_artist ON lib2_track_artists(artist_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_track ON lib2_track_files(track_id)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_hash ON lib2_track_files(content_hash)",
    "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_path ON lib2_track_files(path)",
    # a file is known by its name and its byte size when its path is not the
    # one on record: the media server's view of a mount, a library that moved
    # (core/library2/media_server_sync.owned_track_by_file_twin). the size
    # narrows it to a handful of rows; without this every such lookup read
    # the whole table.
    "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_size ON lib2_track_files(size)",
    # upstream 0ca4b0dc5: lookups ask `LOWER(title) = LOWER(?)` (playable check,
    # exports, stats, history importers); LOWER() on the column skips a plain
    # index, so each one read the whole table. Same rows match.
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_title_lower ON lib2_tracks(LOWER(title))",
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_title_lower ON lib2_albums(LOWER(title))",
    # import grouping finds a release by case-folded MBID (137ms a scan without)
    "CREATE INDEX IF NOT EXISTS idx_lib2_albums_mbid_lower ON lib2_albums(LOWER(musicbrainz_id))",
    "CREATE INDEX IF NOT EXISTS idx_lib2_artists_name_lower ON lib2_artists(LOWER(name))",
    # the track search's credit pass asks for rows WITH a per-track artist;
    # most libraries have few or none, so this keeps it off a full scan
    "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_track_artist ON lib2_tracks(track_artist) "
    "WHERE track_artist IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_lib2_mirror_outbox_status ON lib2_mirror_outbox(status)",
)

# --- Whose library a file belongs to -----------------------------------------
# A directory IS a profile: `profiles.library_mode`/`library_root` say a profile
# keeps its own library in its own folder, and every file under that folder
# carries that profile in `lib2_track_files.owner_profile_id`. NULL is the
# shared library, which is what every install has and every existing row is.
# There is deliberately no separate library register and no grants table —
# the profile row already is both.
#
# Equally deliberate: the owner sits on the FILE, never on lib2_artists /
# lib2_albums / lib2_tracks. Those are metadata and stay shared and
# deduplicated; two people owning the same album must not produce two
# catalogue rows, two enrichment runs, two artwork fetches. Visibility of a
# catalogue row is derived instead — a file in scope hangs off it, or the
# profile has monitoring intent on it (lib2_monitor_rules / lib2_wanted_tracks,
# both already keyed by profile).

# Audit log: when a user manually downloads while skipping checks (AcoustID /
# quality) that the quality profile would otherwise enforce, we record it so the
# user is on record as responsible and later cleanup/repair jobs can respect (or
# re-offer) the override instead of silently re-flagging the file.
LIB2_MANUAL_SKIPS_DDL = """
CREATE TABLE IF NOT EXISTS lib2_manual_skips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content_key TEXT,                                 -- 'username::filename'
    file_path TEXT,
    title TEXT,
    artist TEXT,
    skipped_checks TEXT NOT NULL DEFAULT '[]',        -- JSON: ['acoustid','quality',...]
    profile_id INTEGER,                               -- profile in effect, if any
    reason TEXT NOT NULL DEFAULT 'manual_download',
    acknowledged INTEGER NOT NULL DEFAULT 0,          -- cleanup jobs flip this
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
"""

# Transactional outbox for lib2 → legacy watchlist/wishlist mirroring (audit
# P0-04 / ADR-02). The outbox row is written in the SAME transaction as the
# lib2 monitor-flag change; a worker replays it against the legacy tables and
# records the outcome. A mirror failure is therefore visible and retryable
# instead of silently leaving lib2 and the wishlist in split-brain.
LIB2_MIRROR_OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS lib2_mirror_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    op TEXT NOT NULL,                     -- 'wishlist_add'|'wishlist_remove'|'watchlist_add'|'watchlist_remove'
    payload TEXT NOT NULL DEFAULT '{}',   -- JSON: everything the op needs (resolved at enqueue time)
    profile_id INTEGER NOT NULL DEFAULT 1,
    user_initiated INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',  -- 'pending'|'done'|'failed'
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    processed_at TIMESTAMP
)
"""

# --- Monitor rules (audit P1-13/P1-14) ---------------------------------------
# WHY an entity is (un)monitored, per user profile. The ``monitored`` columns
# on lib2 rows stay the effective projection; this table records the intent so
# cascades can preserve explicit per-track choices and imports are
# distinguishable from user decisions. See core/library2/monitor_rules.py.
LIB2_MONITOR_RULES_DDL = """
CREATE TABLE IF NOT EXISTS lib2_monitor_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity_type TEXT NOT NULL,            -- 'artist'|'album'|'track'
    entity_id INTEGER NOT NULL,
    profile_id INTEGER NOT NULL DEFAULT 1,
    monitored INTEGER NOT NULL,
    provenance TEXT NOT NULL,             -- user_explicit|wishlist_import|cascade|new_release|legacy_import
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(entity_type, entity_id, profile_id)
)
"""

_ALL_DDL = (
    LIB2_ARTISTS_DDL,
    LIB2_ALBUMS_DDL,
    LIB2_ALBUM_ARTISTS_DDL,
    LIB2_TRACKS_DDL,
    LIB2_TRACK_ARTISTS_DDL,
    LIB2_TRACK_FILES_DDL,
    LIB2_FILE_ORIGINS_DDL,
    LIB2_MANUAL_SKIPS_DDL,
    LIB2_MIRROR_OUTBOX_DDL,
    # #2046: reviewed and locked albums / artists (core/library2/locks.py)
    *_LOCK_DDL,
)


# Columns added after the initial schema shipped — applied to existing installs via
# a PRAGMA-probe ALTER (SQLite has no ADD COLUMN IF NOT EXISTS). (table, column, ddl).
_ADDED_COLUMNS = (
    # Manual artwork is user intent, not server metadata. A non-empty URL alone
    # cannot protect it because media-server refreshes legitimately replace
    # non-empty server artwork.
    ("lib2_artists", "art_locked",
     "ALTER TABLE lib2_artists ADD COLUMN art_locked INTEGER NOT NULL DEFAULT 0"),
    ("lib2_albums", "art_locked",
     "ALTER TABLE lib2_albums ADD COLUMN art_locked INTEGER NOT NULL DEFAULT 0"),
    # upstream 8f97aafbb: genres SoulSync's genre jobs settled survive server
    # scans and provider refreshes, the way art_locked keeps a chosen cover
    ("lib2_artists", "genres_locked",
     "ALTER TABLE lib2_artists ADD COLUMN genres_locked INTEGER NOT NULL DEFAULT 0"),
    ("lib2_albums", "genres_locked",
     "ALTER TABLE lib2_albums ADD COLUMN genres_locked INTEGER NOT NULL DEFAULT 0"),
    # #2487: which provider wrote the genres, so a genre source order can keep
    # one vocabulary (core/library2/genre_source.py). NULL: from before
    ("lib2_artists", "genres_source", "ALTER TABLE lib2_artists ADD COLUMN genres_source TEXT"),
    ("lib2_albums", "genres_source", "ALTER TABLE lib2_albums ADD COLUMN genres_source TEXT"),
    # #3217: the genres decided once for the album and its files, as they were
    # written into the files. NULL: nobody decided, every album from before
    ("lib2_albums", "genres_decided", "ALTER TABLE lib2_albums ADD COLUMN genres_decided TEXT"),
    # which provider wrote the release date and year (#2951, album_facts)
    ("lib2_albums", "date_source", "ALTER TABLE lib2_albums ADD COLUMN date_source TEXT"),
    # The media-server link. lib2 had no way to say "this row is the server's
    # <id>", which is the only handle a play-count sync or an incremental scan
    # has — see §50.4.4.25. Both halves are needed: the id is only unique
    # within one server.
    ("lib2_artists", "server_source", "ALTER TABLE lib2_artists ADD COLUMN server_source TEXT"),
    ("lib2_artists", "server_id", "ALTER TABLE lib2_artists ADD COLUMN server_id TEXT"),
    ("lib2_albums", "server_source", "ALTER TABLE lib2_albums ADD COLUMN server_source TEXT"),
    ("lib2_albums", "server_id", "ALTER TABLE lib2_albums ADD COLUMN server_id TEXT"),
    ("lib2_albums", "duration", "ALTER TABLE lib2_albums ADD COLUMN duration INTEGER"),
    ("lib2_tracks", "server_source", "ALTER TABLE lib2_tracks ADD COLUMN server_source TEXT"),
    ("lib2_tracks", "server_id", "ALTER TABLE lib2_tracks ADD COLUMN server_id TEXT"),
    ("lib2_tracks", "track_artist", "ALTER TABLE lib2_tracks ADD COLUMN track_artist TEXT"),
    ("lib2_tracks", "spotify_id", "ALTER TABLE lib2_tracks ADD COLUMN spotify_id TEXT"),
    ("lib2_albums", "expected_track_count",
     "ALTER TABLE lib2_albums ADD COLUMN expected_track_count INTEGER"),
    ("lib2_albums", "tracklist_json",
     "ALTER TABLE lib2_albums ADD COLUMN tracklist_json TEXT"),
    ("lib2_albums", "tracklist_status",
     "ALTER TABLE lib2_albums ADD COLUMN tracklist_status TEXT NOT NULL DEFAULT 'idle'"),
    ("lib2_albums", "tracklist_attempts",
     "ALTER TABLE lib2_albums ADD COLUMN tracklist_attempts INTEGER NOT NULL DEFAULT 0"),
    ("lib2_albums", "tracklist_error",
     "ALTER TABLE lib2_albums ADD COLUMN tracklist_error TEXT"),
    ("lib2_albums", "tracklist_retry_at",
     "ALTER TABLE lib2_albums ADD COLUMN tracklist_retry_at TIMESTAMP"),
    # iss29-D13: an indexed, case-folded dedup key. `WHERE lower(name)=?` is a
    # SCAN (no index covers the expression) and SQLite's `lower()` is ASCII-only,
    # so every Cyrillic/Greek/Turkish name missed it and fell through to a second
    # scan in Python — ~169 ms per finished download at 100k artists.
    ("lib2_artists", "name_key",
     "ALTER TABLE lib2_artists ADD COLUMN name_key TEXT"),
    ("lib2_artists", "quality_profile_id",
     "ALTER TABLE lib2_artists ADD COLUMN quality_profile_id INTEGER"),
    ("lib2_albums", "quality_profile_id",
     "ALTER TABLE lib2_albums ADD COLUMN quality_profile_id INTEGER"),
    ("lib2_tracks", "quality_profile_id",
     "ALTER TABLE lib2_tracks ADD COLUMN quality_profile_id INTEGER"),
    # §52.2: distinguish a direct user assignment from a persisted inherited
    # value.  Existing installs get NULL first so the one-time inference below
    # can recover old cascade intent; fresh rows use the DDL's DEFAULT 0.
    ("lib2_artists", "quality_profile_explicit",
     "ALTER TABLE lib2_artists ADD COLUMN quality_profile_explicit INTEGER"),
    ("lib2_albums", "quality_profile_explicit",
     "ALTER TABLE lib2_albums ADD COLUMN quality_profile_explicit INTEGER"),
    ("lib2_tracks", "quality_profile_explicit",
     "ALTER TABLE lib2_tracks ADD COLUMN quality_profile_explicit INTEGER"),
    ("lib2_albums", "origin",
     "ALTER TABLE lib2_albums ADD COLUMN origin TEXT NOT NULL DEFAULT 'library'"),
    # NULL = the artist's provider catalog was never expanded; used by the
    # monitor_new_items enforcement to tell first expansion from re-expansion.
    ("lib2_artists", "discography_synced_at",
     "ALTER TABLE lib2_artists ADD COLUMN discography_synced_at TIMESTAMP"),
    # Provider-less stable identity (audit P1-12): deterministic hash of the
    # natural identity, minted once and persisted; replaces rowid-based
    # wishlist surrogate ids that broke across reset/reimport.
    ("lib2_albums", "stable_id",
     "ALTER TABLE lib2_albums ADD COLUMN stable_id TEXT"),
    ("lib2_tracks", "stable_id",
     "ALTER TABLE lib2_tracks ADD COLUMN stable_id TEXT"),
    # Multi-file model (audit P1-07 / ADR-03): exactly one primary file per
    # track plus a lifecycle state per file. Backfill + triggers live in
    # core/library2/track_files.py.
    ("lib2_track_files", "is_primary",
     "ALTER TABLE lib2_track_files ADD COLUMN is_primary INTEGER NOT NULL DEFAULT 0"),
    ("lib2_track_files", "primary_manual",
     "ALTER TABLE lib2_track_files ADD COLUMN primary_manual INTEGER NOT NULL DEFAULT 0"),
    ("lib2_track_files", "profile_rank",
     "ALTER TABLE lib2_track_files ADD COLUMN profile_rank INTEGER"),
    ("lib2_track_files", "file_role",
     "ALTER TABLE lib2_track_files ADD COLUMN file_role TEXT NOT NULL DEFAULT 'master'"),
    ("lib2_track_files", "derived_from_file_id",
     "ALTER TABLE lib2_track_files ADD COLUMN derived_from_file_id INTEGER"),
    ("lib2_track_files", "acquired_quality_json",
     "ALTER TABLE lib2_track_files ADD COLUMN acquired_quality_json TEXT"),
    ("lib2_track_files", "retention_json",
     "ALTER TABLE lib2_track_files ADD COLUMN retention_json TEXT"),
    ("lib2_track_files", "file_state",
     "ALTER TABLE lib2_track_files ADD COLUMN file_state TEXT NOT NULL DEFAULT 'active'"),
    ("lib2_track_files", "server_source",
     "ALTER TABLE lib2_track_files ADD COLUMN server_source TEXT"),
    # Snapshot ownership (audit P1-02): a complete import marks every row it
    # observed. Only rows with explicit legacy ownership are reconciled away;
    # provider/manual rows and secondary files remain outside that boundary.
    ("lib2_artists", "legacy_import_run_id",
     "ALTER TABLE lib2_artists ADD COLUMN legacy_import_run_id TEXT"),
    ("lib2_albums", "legacy_import_run_id",
     "ALTER TABLE lib2_albums ADD COLUMN legacy_import_run_id TEXT"),
    ("lib2_tracks", "legacy_import_run_id",
     "ALTER TABLE lib2_tracks ADD COLUMN legacy_import_run_id TEXT"),
    ("lib2_track_files", "legacy_track_id",
     "ALTER TABLE lib2_track_files ADD COLUMN legacy_track_id INTEGER"),
    ("lib2_track_files", "legacy_import_run_id",
     "ALTER TABLE lib2_track_files ADD COLUMN legacy_import_run_id TEXT"),
    ("lib2_track_files", "legacy_source_path",
     "ALTER TABLE lib2_track_files ADD COLUMN legacy_source_path TEXT"),
    # Missing lifecycle (audit P2-02): consecutive misses only count while
    # the relevant library root is known healthy.
    ("lib2_track_files", "missing_since",
     "ALTER TABLE lib2_track_files ADD COLUMN missing_since TIMESTAMP"),
    ("lib2_track_files", "missing_scan_count",
     "ALTER TABLE lib2_track_files ADD COLUMN missing_scan_count INTEGER NOT NULL DEFAULT 0"),
    # §17.7: importer metadata parity — long-tail provider ids + fields that
    # exist on the legacy row but previously had no lib2 destination column.
    ("lib2_tracks", "external_ids",
     "ALTER TABLE lib2_tracks ADD COLUMN external_ids TEXT NOT NULL DEFAULT '{}'"),
    ("lib2_tracks", "bpm", "ALTER TABLE lib2_tracks ADD COLUMN bpm REAL"),
    ("lib2_tracks", "explicit", "ALTER TABLE lib2_tracks ADD COLUMN explicit INTEGER"),
    ("lib2_albums", "explicit", "ALTER TABLE lib2_albums ADD COLUMN explicit INTEGER"),
    ("lib2_albums", "label", "ALTER TABLE lib2_albums ADD COLUMN label TEXT"),
    ("lib2_albums", "upc", "ALTER TABLE lib2_albums ADD COLUMN upc TEXT"),
    # §17.7 remainder: artist enrichment + track listening/lyrics fields, and
    # per-track quality_profile_id sourced from the legacy row (previously
    # only the run-wide default was ever written).
    ("lib2_artists", "style", "ALTER TABLE lib2_artists ADD COLUMN style TEXT"),
    ("lib2_artists", "mood", "ALTER TABLE lib2_artists ADD COLUMN mood TEXT"),
    ("lib2_artists", "label", "ALTER TABLE lib2_artists ADD COLUMN label TEXT"),
    ("lib2_artists", "aliases",
     "ALTER TABLE lib2_artists ADD COLUMN aliases TEXT NOT NULL DEFAULT '[]'"),
    ("lib2_artists", "banner_url", "ALTER TABLE lib2_artists ADD COLUMN banner_url TEXT"),
    ("lib2_artists", "enrichment",
     "ALTER TABLE lib2_artists ADD COLUMN enrichment TEXT NOT NULL DEFAULT '{}'"),
    # docs §50.4.4.3: albums and tracks carry provider payload too — Last.fm
    # listeners/playcount/tags/wiki, the Discogs release detail, Bandcamp tags.
    # Without a destination the mirror dropped all of it, and the divergence
    # metric could not see the loss either, because it audits what the mirror
    # declares. Same shape as the artist column: one JSON object keyed by source,
    # because a Last.fm wiki and a Discogs catalogue number are different data
    # rather than one field from two providers.
    ("lib2_albums", "enrichment",
     "ALTER TABLE lib2_albums ADD COLUMN enrichment TEXT NOT NULL DEFAULT '{}'"),
    ("lib2_tracks", "enrichment",
     "ALTER TABLE lib2_tracks ADD COLUMN enrichment TEXT NOT NULL DEFAULT '{}'"),
    ("lib2_tracks", "genius_lyrics", "ALTER TABLE lib2_tracks ADD COLUMN genius_lyrics TEXT"),
    ("lib2_tracks", "copyright", "ALTER TABLE lib2_tracks ADD COLUMN copyright TEXT"),
    ("lib2_tracks", "play_count",
     "ALTER TABLE lib2_tracks ADD COLUMN play_count INTEGER NOT NULL DEFAULT 0"),
    ("lib2_tracks", "last_played", "ALTER TABLE lib2_tracks ADD COLUMN last_played TIMESTAMP"),
    # §40: alias registry — soft-link two artist rows that are the same real
    # artist under a different, unlinked provider identity (e.g. a kanji vs.
    # romaji name with distinct Deezer/Spotify catalog entries).
    ("lib2_artists", "canonical_artist_id",
     "ALTER TABLE lib2_artists ADD COLUMN canonical_artist_id INTEGER"),
    # #2948: the alias's music, now and later, is its main artist's
    ("lib2_artists", "files_under_main",
     "ALTER TABLE lib2_artists ADD COLUMN files_under_main INTEGER NOT NULL DEFAULT 0"),
    # §48: rich-metadata-edit parity — style/mood exist on the legacy albums/
    # tracks tables (and already on lib2_artists) but had no lib2 destination
    # column, so neither the importer nor the metadata-override store could
    # carry or correct them for albums/tracks.
    ("lib2_albums", "style", "ALTER TABLE lib2_albums ADD COLUMN style TEXT"),
    ("lib2_albums", "mood", "ALTER TABLE lib2_albums ADD COLUMN mood TEXT"),
    ("lib2_tracks", "style", "ALTER TABLE lib2_tracks ADD COLUMN style TEXT"),
    ("lib2_tracks", "mood", "ALTER TABLE lib2_tracks ADD COLUMN mood TEXT"),
    # #758/#765: which release of an album is the canonical one. The AUTO half
    # is a resolver's answer and could be recomputed; the LOCKED half is the
    # user saying "this version, not that one", and nothing can recover that
    # once the legacy table is gone (§50.4.4.34).
    ("lib2_albums", "canonical_source",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_source TEXT"),
    ("lib2_albums", "canonical_album_id",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_album_id TEXT"),
    ("lib2_albums", "canonical_score",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_score REAL"),
    ("lib2_albums", "canonical_resolved_at",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_resolved_at TIMESTAMP"),
    ("lib2_albums", "reorganize_placement",
     "ALTER TABLE lib2_albums ADD COLUMN reorganize_placement TEXT"),
    ("lib2_albums", "canonical_locked",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_locked INTEGER"),
    # The pinned release's track count, remembered after the first successful
    # fetch (upstream 6bb73996d). A release's tracklist does not change, so the
    # artist page's completion check reads it from here instead of resolving the
    # pin against the metadata source on every visit -- with musicbrainz
    # answering 503 that was 2 s + 4 s of retries per album on the request
    # thread. set_album_canonical clears it on a re-pin, and a failed fetch is
    # never remembered, so the next check tries again exactly as before.
    ("lib2_albums", "canonical_track_count",
     "ALTER TABLE lib2_albums ADD COLUMN canonical_track_count INTEGER"),
    # The release type a download filed the album under, with the inputs that
    # decided it (type, track count, source, artist-page lock). A Library v2
    # reorganize builds its path from the catalogue, which does not know the
    # source's own single/EP label or the section lock -- without this it
    # moved a fresh Deezer single from Single/ to EP/ (upstream 558d96864).
    ("lib2_albums", "filed_release",
     "ALTER TABLE lib2_albums ADD COLUMN filed_release TEXT NOT NULL DEFAULT '{}'"),
    # Deep-dive A7/C4: pipeline-result detail (AcoustID message, quality-gate
    # fallback) that the autolink import-callback now persists per file.
    ("lib2_track_files", "pipeline_result_json",
     "ALTER TABLE lib2_track_files ADD COLUMN pipeline_result_json TEXT NOT NULL DEFAULT '{}'"),
    # issues.md §16 Finding 2: reconcile_unmapped_native_artists backoff —
    # without this, an automated/repeated run re-asks every configured
    # provider for the same permanently-unmatched name on every trigger.
    ("lib2_artists", "unmapped_last_attempted_at",
     "ALTER TABLE lib2_artists ADD COLUMN unmapped_last_attempted_at TIMESTAMP"),
    # docs §50.4.4.12: the SoulID worker's destination. Every SoulSync node
    # computes the same hash from the same names, which is what lets Hydrabase
    # key on it — so these are content ids, deliberately not ``stable_id``
    # (lib2's own minted identity, owned by the importer). Existing installs
    # receive the ids already generated on the legacy side through the mirror's
    # backfill rather than paying three seconds of API courtesy per artist again.
    ("lib2_artists", "soul_id", "ALTER TABLE lib2_artists ADD COLUMN soul_id TEXT"),
    ("lib2_albums", "soul_id", "ALTER TABLE lib2_albums ADD COLUMN soul_id TEXT"),
    ("lib2_tracks", "soul_id", "ALTER TABLE lib2_tracks ADD COLUMN soul_id TEXT"),
    ("lib2_tracks", "album_soul_id",
     "ALTER TABLE lib2_tracks ADD COLUMN album_soul_id TEXT"),
    # Which of the three derivations produced the artist soul_id
    # ('canonical' | 'album' | 'name' | NULL). Only 'canonical' is reproducible
    # on another install, so a consumer of the key can tell how much to trust it
    # instead of guessing from the outside.
    ("lib2_artists", "soul_id_path",
     "ALTER TABLE lib2_artists ADD COLUMN soul_id_path TEXT"),
    # Upstream kinded_v2 (9b21ba217): the cutover parks every pre-v2 id here so
    # a peer can bridge old -> new, then re-mints. It refuses to reset ids it
    # has nowhere to park.
    ("lib2_artists", "soul_id_legacy",
     "ALTER TABLE lib2_artists ADD COLUMN soul_id_legacy TEXT"),
    ("lib2_albums", "soul_id_legacy",
     "ALTER TABLE lib2_albums ADD COLUMN soul_id_legacy TEXT"),
    ("lib2_tracks", "soul_id_legacy",
     "ALTER TABLE lib2_tracks ADD COLUMN soul_id_legacy TEXT"),
    ("lib2_tracks", "album_soul_id_legacy",
     "ALTER TABLE lib2_tracks ADD COLUMN album_soul_id_legacy TEXT"),
    # A release and a release GROUP are different MusicBrainz entities with
    # different ids, and lib2_albums.musicbrainz_id had been asked to hold
    # both: the importer and the embedded-tag reconcile write the concrete
    # release id a file's MUSICBRAINZ_ALBUMID tag carries (the same namespace
    # lib2_release_editions.musicbrainz_id uses), while mb_reconcile wrote the
    # release-group id it browses. Mixing them meant a tagged album was skipped
    # by the reconcile, grouping compared ids that could never match, and the
    # "open on MusicBrainz" link resolved a group id under /release/. The group
    # gets its own column; mb_reconcile moves any group id it recognises out of
    # the release column on its next run.
    ("lib2_albums", "musicbrainz_release_group_id",
     "ALTER TABLE lib2_albums ADD COLUMN musicbrainz_release_group_id TEXT"),
    # When the MusicBrainz worker last asked which group an album's release
    # belongs to (upstream 9c06ffd5b); paces its retries to retry_days.
    ("lib2_albums", "musicbrainz_release_group_attempted",
     "ALTER TABLE lib2_albums ADD COLUMN musicbrainz_release_group_attempted TIMESTAMP"),
    # The release group's secondary types (Live, Soundtrack, ...) with the
    # group they were read from, for the artist page's sections (#2055).
    # Not secondary_types, which path templates read: see release_group_types.
    ("lib2_albums", "release_group_types",
     "ALTER TABLE lib2_albums ADD COLUMN release_group_types TEXT"),
    # The MusicBrainz statuses (official, bootleg, ...) of the group's
    # releases, with the group they were read from (#2175). Read by the
    # watchlist's release status filter. See core/release_statuses.py.
    ("lib2_albums", "release_statuses",
     "ALTER TABLE lib2_albums ADD COLUMN release_statuses TEXT"),
    # The last automatic upgrade attempt for a track (#2060): when, how many
    # in a row found nothing, and against which file. See upgrade_attempts.
    ("lib2_tracks", "upgrade_attempt",
     "ALTER TABLE lib2_tracks ADD COLUMN upgrade_attempt TEXT"),
    # The MusicBrainz recording comment ("acoustic", "live") that tells two
    # versions of a song apart (upstream 5170059ed / #1536). It belongs to one
    # recording: trg_lib2_tracks_recording_comment clears it whenever
    # musicbrainz_id changes, whoever writes the id.
    ("lib2_tracks", "recording_disambiguation",
     "ALTER TABLE lib2_tracks ADD COLUMN recording_disambiguation TEXT"),
    # Whose library the file belongs to. Nullable and unread for now: NULL on
    # every existing row is the shared library, which is what an install
    # without own-library profiles is.
    ("lib2_track_files", "owner_profile_id",
     "ALTER TABLE lib2_track_files ADD COLUMN owner_profile_id INTEGER"),
    # Which wishlist/watchlist entry (and profile) an outbox row asserts state
    # for, the same key ``mirror_outbox._row_key`` reads. Filled by
    # trg_lib2_mirror_outbox_key; see _ensure_mirror_outbox_keys.
    ("lib2_mirror_outbox", "entity_key",
     "ALTER TABLE lib2_mirror_outbox ADD COLUMN entity_key TEXT"),
    # #2053: when a release, and a song on a compilation, first came out.
    # The Album Release Year healer stores it, Re-tag projects it into the
    # ORIGINALDATE / ORIGINALYEAR tags. A provider refresh never writes it.
    ("lib2_albums", "original_release_date",
     "ALTER TABLE lib2_albums ADD COLUMN original_release_date TEXT"),
    ("lib2_tracks", "original_release_date",
     "ALTER TABLE lib2_tracks ADD COLUMN original_release_date TEXT"),
)


def _mirror_outbox_key_sql(op: str, payload: str, profile: str) -> str:
    """The outbox row's entity key as SQL over the given column expressions.

    ``wishlist|<release key>|<profile>`` or ``watchlist|<ext>|<profile>``, NULL
    when the row names no entity (an unknown op, a payload without a target, or
    a payload that isn't JSON). Mirrors ``mirror_outbox._entity_key``: the
    release ``key`` first, then the bare track id an older build queued."""
    return f"""CASE WHEN json_valid({payload}) THEN CASE
        WHEN {op} IN ('wishlist_add', 'wishlist_remove') THEN
            'wishlist|' || COALESCE(json_extract({payload}, '$.key'),
                CASE WHEN {op} = 'wishlist_add'
                     THEN json_extract({payload}, '$.payload.id')
                     ELSE json_extract({payload}, '$.id') END)
            || '|' || COALESCE({profile}, 1)
        WHEN {op} IN ('watchlist_add', 'watchlist_remove') THEN
            'watchlist|' || json_extract({payload}, '$.ext') || '|' || COALESCE({profile}, 1)
        END END"""


def _ensure_mirror_outbox_keys(cursor: Any) -> None:
    """Key every outbox row and keep one pending row per entity.

    Ops are absolute assertions ("this track is wishlisted" / "it is not"), so
    only the newest row for an entity matters and every older PENDING row for it
    is obsolete. The drain found those by json-parsing every row newer than the
    oldest pending one, on every call: with a backlog that was the whole
    backlog, and request handlers drain inline. On an install with 98k pending
    rows (~3 KB of JSON each) every drain parsed ~290 MB while holding the drain
    lock, and pages stopped loading (Nov 3 2026). Repeated reconcile runs also
    queued the same intent again and again, which is how the backlog grew.

    Now each row carries its key (indexed), and a newer row supersedes the older
    pending ones for its key the moment it is inserted, so the pending queue
    holds at most one row per entity. The one-time backfill does the same for
    a backlog an older build left."""
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_mirror_outbox_key "
        "ON lib2_mirror_outbox(entity_key, id)")
    new_key = _mirror_outbox_key_sql("NEW.op", "NEW.payload", "NEW.profile_id")
    cursor.execute(f"""
        CREATE TRIGGER IF NOT EXISTS trg_lib2_mirror_outbox_key
        AFTER INSERT ON lib2_mirror_outbox
        FOR EACH ROW
        BEGIN
            UPDATE lib2_mirror_outbox SET entity_key = {new_key} WHERE id = NEW.id;
            UPDATE lib2_mirror_outbox
               SET status = 'superseded', last_error = NULL,
                   processed_at = CURRENT_TIMESTAMP
             WHERE status = 'pending' AND id < NEW.id
               AND entity_key = (SELECT entity_key FROM lib2_mirror_outbox WHERE id = NEW.id);
        END
    """)
    if cursor.execute(
            "SELECT 1 FROM lib2_mirror_outbox WHERE entity_key IS NULL LIMIT 1").fetchone():
        cursor.execute(
            "UPDATE lib2_mirror_outbox SET entity_key = "
            + _mirror_outbox_key_sql("op", "payload", "profile_id")
            + " WHERE entity_key IS NULL")
        collapsed = cursor.execute("""
            UPDATE lib2_mirror_outbox
               SET status = 'superseded', last_error = NULL,
                   processed_at = CURRENT_TIMESTAMP
             WHERE status = 'pending' AND entity_key IS NOT NULL
               AND id < (SELECT MAX(o.id) FROM lib2_mirror_outbox o
                          WHERE o.entity_key = lib2_mirror_outbox.entity_key)
        """).rowcount
        if collapsed:
            logger.info("mirror outbox: %d queued op(s) were already overridden by a "
                        "newer one for the same entry and are skipped", collapsed)


def _migrate_lib2_profiles_to_app_wide(cursor: Any) -> None:
    """One-time converge: retire the parallel ``lib2_quality_profiles`` table.

    Early lib2 builds stored profile assignments against their own table, so
    the ids on lib2 rows never matched the app-wide ``quality_profiles`` rows
    the pipeline resolves. Remap by profile NAME (the seeds were identical:
    1=Balanced, 2=Upgrade until top quality), point unmatched assignments at
    a default-derived app-wide profile for unmatched names, then drop the old
    table. Dropping it is what makes this idempotent — once gone, this is a no-op.
    """
    cursor.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='lib2_quality_profiles'")
    if not cursor.fetchone():
        return
    try:
        cursor.execute("SELECT id FROM quality_profiles WHERE is_default=1 ORDER BY id LIMIT 1")
        row = cursor.fetchone()
        default_id = row[0] if row else 1

        remap = {}
        cursor.execute("SELECT id, name FROM lib2_quality_profiles")
        old_rows = cursor.fetchall()
        copy_columns = [
            r[1] for r in cursor.execute("PRAGMA table_info(quality_profiles)")
            if r[1] not in {"id", "name", "description", "is_default",
                            "created_at", "updated_at"}
        ]
        for old in old_rows:
            cursor.execute("SELECT id FROM quality_profiles WHERE name=?", (old[1],))
            match = cursor.fetchone()
            if not match:
                columns = ", ".join(copy_columns)
                cursor.execute(
                    f"INSERT INTO quality_profiles(name, description, {columns}, is_default) "
                    f"SELECT ?, 'Migrated from Library v2', {columns}, 0 "
                    f"FROM quality_profiles WHERE id=?",
                    (old[1], default_id),
                )
                match = (cursor.lastrowid,)
            remap[old[0]] = match[0]

        for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
            cursor.execute(f"PRAGMA table_info({table})")
            if "quality_profile_id" not in {r[1] for r in cursor.fetchall()}:
                continue
            # one statement: every row is read with its original id. A loop of
            # UPDATEs re-remapped rows an earlier step had already moved
            # whenever one profile's new id was another's old one (1→2, 2→1).
            moves = [(old_id, new_id) for old_id, new_id in remap.items() if old_id != new_id]
            if moves:
                cases = " ".join("WHEN ? THEN ?" for _ in moves)
                cursor.execute(
                    f"UPDATE {table} SET quality_profile_id = CASE quality_profile_id {cases} "
                    f"ELSE quality_profile_id END "
                    f"WHERE quality_profile_id IN ({', '.join('?' * len(moves))})",
                    [value for move in moves for value in move] + [old for old, _ in moves])
            # Anything left pointing at a nonexistent profile → default.
            cursor.execute(
                f"UPDATE {table} SET quality_profile_id=? WHERE quality_profile_id NOT IN "
                f"(SELECT id FROM quality_profiles)", (default_id,))

        cursor.execute("DROP TABLE lib2_quality_profiles")
        logger.info("Migrated %d lib2 quality profiles onto the app-wide table", len(old_rows))
    except Exception as e:  # noqa: BLE001
        logger.error("lib2 quality-profile migration failed (will retry next start): %s", e)


_QUALITY_PROFILE_TABLES = ("lib2_artists", "lib2_albums", "lib2_tracks")


def _has_quality_profile_fk(cursor: Any, table: str) -> bool:
    return any(
        row[2] == "quality_profiles" and row[3] == "quality_profile_id"
        and row[4] == "id"
        for row in cursor.execute(f"PRAGMA foreign_key_list({table})").fetchall()
    )


def _install_quality_profile_triggers(cursor: Any, table: str) -> None:
    """Enforce a live default and referential integrity on every SQLite build.

    Existing tables are migrated through an additive nullable column because
    SQLite cannot add ``NOT NULL REFERENCES`` to a populated table. These
    triggers make the persisted invariant equivalent: NULL inserts resolve to
    the current default, while invalid explicit values and NULL updates fail.
    """
    trigger_names = {
        "default": f"trg_{table}_quality_profile_default",
        "insert": f"trg_{table}_quality_profile_insert",
        "update": f"trg_{table}_quality_profile_update",
    }
    for name in trigger_names.values():
        cursor.execute(f"DROP TRIGGER IF EXISTS {name}")
    cursor.execute(f"""
        CREATE TRIGGER {trigger_names['insert']}
        BEFORE INSERT ON {table}
        FOR EACH ROW
        WHEN NEW.quality_profile_id IS NOT NULL
         AND NOT EXISTS (
             SELECT 1 FROM quality_profiles WHERE id=NEW.quality_profile_id
         )
        BEGIN
            SELECT RAISE(ABORT, 'invalid Library v2 quality_profile_id');
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER {trigger_names['default']}
        AFTER INSERT ON {table}
        FOR EACH ROW
        WHEN NEW.quality_profile_id IS NULL
        BEGIN
            UPDATE {table}
               SET quality_profile_id=(
                   SELECT id FROM quality_profiles
                    ORDER BY is_default DESC, id LIMIT 1
               )
             WHERE id=NEW.id;
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER {trigger_names['update']}
        BEFORE UPDATE OF quality_profile_id ON {table}
        FOR EACH ROW
        WHEN NEW.quality_profile_id IS NULL
          OR NOT EXISTS (
              SELECT 1 FROM quality_profiles WHERE id=NEW.quality_profile_id
          )
        BEGIN
            SELECT RAISE(ABORT, 'invalid Library v2 quality_profile_id');
        END
    """)


def _done_once(cursor: Any, name: str) -> bool:
    """whether a one-shot data migration already converged on this db.
    third #1062 review P2C-5: these scanned whole tables under the init lock
    on every start, finding nothing after the first"""
    cursor.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs "
                   "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    return cursor.execute("SELECT 1 FROM lib2_upgrade_repairs WHERE name=?", (name,)).fetchone() is not None


def _mark_done(cursor: Any, name: str) -> None:
    cursor.execute("INSERT OR IGNORE INTO lib2_upgrade_repairs(name) VALUES(?)", (name,))


def _migrate_quality_profile_constraints(cursor: Any) -> None:
    """Remove numeric defaults and attach Lib2 rows to app-wide profiles.

    ``ALTER TABLE ... ADD COLUMN`` can add a nullable FK without rebuilding
    the heavily connected Library-v2 graph. Populate that column with either
    the valid old assignment or the live default, drop the old DEFAULT-1
    column, then rename the FK column into place. Each table uses a savepoint
    so a failed SQLite capability check cannot leave a half-migrated schema.
    """
    # Projection triggers reference all three profile columns. Drop them
    # before a possible column rebuild and recreate them below.
    for trigger_name in (
        "trg_quality_profiles_lib2_default_insert",
        "trg_quality_profiles_lib2_default_update",
    ):
        cursor.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    default_row = cursor.execute(
        "SELECT id FROM quality_profiles ORDER BY is_default DESC, id LIMIT 1"
    ).fetchone()
    if default_row is None:
        raise RuntimeError("The Library requires at least one quality profile")
    default_id = int(default_row[0])
    # the repoint below finds nothing once converged: the insert triggers
    # default new rows and a referenced profile can't be deleted
    ids_valid = _done_once(cursor, "quality_profile_ids_valid_v1")

    for table in _QUALITY_PROFILE_TABLES:
        info = {
            row[1]: row for row in cursor.execute(
                f"PRAGMA table_info({table})"
            ).fetchall()
        }
        if "quality_profile_id" not in info:
            continue
        needs_fk_migration = (
            info["quality_profile_id"][4] is not None
            or not _has_quality_profile_fk(cursor, table)
        )
        savepoint = f"migrate_{table}_quality_profile"
        cursor.execute(f"SAVEPOINT {savepoint}")
        try:
            for suffix in ("default", "insert", "update"):
                cursor.execute(
                    f"DROP TRIGGER IF EXISTS trg_{table}_quality_profile_{suffix}")
            if needs_fk_migration:
                if "quality_profile_id_v2" in info:
                    cursor.execute(
                        f"ALTER TABLE {table} DROP COLUMN quality_profile_id_v2")
                cursor.execute(
                    f"ALTER TABLE {table} ADD COLUMN quality_profile_id_v2 "
                    "INTEGER REFERENCES quality_profiles(id) ON DELETE RESTRICT")
                cursor.execute(f"""
                    UPDATE {table}
                       SET quality_profile_id_v2=CASE
                           WHEN quality_profile_id IN (SELECT id FROM quality_profiles)
                           THEN quality_profile_id ELSE ? END
                """, (default_id,))
                # an index over the column blocks the drop; the fingerprint
                # indexes are recreated further down this same ensure
                for index_name in _PROFILE_FINGERPRINT_INDEXES.get(table, ()):
                    cursor.execute(f"DROP INDEX IF EXISTS {index_name}")
                cursor.execute(
                    f"ALTER TABLE {table} DROP COLUMN quality_profile_id")
                cursor.execute(
                    f"ALTER TABLE {table} RENAME COLUMN quality_profile_id_v2 "
                    "TO quality_profile_id")
            elif not ids_valid:
                cursor.execute(f"""
                    UPDATE {table}
                       SET quality_profile_id=?
                     WHERE quality_profile_id IS NULL
                        OR quality_profile_id NOT IN (
                            SELECT id FROM quality_profiles
                        )
                """, (default_id,))
            _install_quality_profile_triggers(cursor, table)
            cursor.execute(f"RELEASE SAVEPOINT {savepoint}")
        except Exception:
            cursor.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cursor.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise

    _mark_done(cursor, "quality_profile_ids_valid_v1")
    cursor.execute("DROP TRIGGER IF EXISTS trg_quality_profiles_lib2_restrict")
    cursor.execute("""
        CREATE TRIGGER trg_quality_profiles_lib2_restrict
        BEFORE DELETE ON quality_profiles
        FOR EACH ROW
        WHEN EXISTS (SELECT 1 FROM lib2_artists WHERE quality_profile_id=OLD.id)
          OR EXISTS (SELECT 1 FROM lib2_albums WHERE quality_profile_id=OLD.id)
          OR EXISTS (SELECT 1 FROM lib2_tracks WHERE quality_profile_id=OLD.id)
        BEGIN
            SELECT RAISE(ABORT, 'quality profile is referenced by Library v2');
        END
    """)
    # Keep the persisted effective compatibility projection aligned when the
    # app-wide default changes.  Explicit Library-v2 choices remain pinned;
    # inherited albums/tracks follow their (possibly explicit) parent.
    for trigger_name in (
        "trg_quality_profiles_lib2_default_insert",
        "trg_quality_profiles_lib2_default_update",
    ):
        cursor.execute(f"DROP TRIGGER IF EXISTS {trigger_name}")
    # third #1062 review P2C-7: only the rows whose value changes. "set as
    # default" rewrote every inherited row of a 300k library in the request
    # transaction, holding the write lock and filling the WAL
    propagation_sql = """
        UPDATE lib2_artists
           SET quality_profile_id=NEW.id
         WHERE COALESCE(quality_profile_explicit, 0)=0
           AND quality_profile_id IS NOT NEW.id;
        UPDATE lib2_albums
           SET quality_profile_id=(
               SELECT a.quality_profile_id FROM lib2_artists a
                WHERE a.id=lib2_albums.primary_artist_id)
         WHERE COALESCE(quality_profile_explicit, 0)=0
           AND quality_profile_id IS NOT (
               SELECT a.quality_profile_id FROM lib2_artists a
                WHERE a.id=lib2_albums.primary_artist_id);
        UPDATE lib2_tracks
           SET quality_profile_id=(
               SELECT al.quality_profile_id FROM lib2_albums al
                WHERE al.id=lib2_tracks.album_id)
         WHERE COALESCE(quality_profile_explicit, 0)=0
           AND quality_profile_id IS NOT (
               SELECT al.quality_profile_id FROM lib2_albums al
                WHERE al.id=lib2_tracks.album_id);
    """
    cursor.execute(f"""
        CREATE TRIGGER trg_quality_profiles_lib2_default_insert
        AFTER INSERT ON quality_profiles
        FOR EACH ROW WHEN NEW.is_default=1
        BEGIN
            {propagation_sql}
        END
    """)
    cursor.execute(f"""
        CREATE TRIGGER trg_quality_profiles_lib2_default_update
        AFTER UPDATE OF is_default ON quality_profiles
        FOR EACH ROW WHEN NEW.is_default=1
        BEGIN
            {propagation_sql}
        END
    """)


def _backfill_quality_profile_provenance(cursor: Any) -> None:
    """Infer explicit-vs-inherited provenance for pre-§52.2 rows once.

    The additive migration deliberately creates nullable columns on old
    installs.  NULL therefore means "not classified yet" while fresh rows
    are born with ``DEFAULT 0``.  A child whose value equals its parent's
    persisted effective value is the old cascade shape; a differing value is
    the strongest evidence of an explicit override.  At the artist root a
    non-default value is treated as explicit.  Same-value explicit overrides
    cannot be reconstructed from the old schema, but retaining the cascade is
    the least surprising and least destructive migration.
    """
    if _done_once(cursor, "quality_profile_provenance_v1"):
        return  # P2C-5: rows are born with DEFAULT 0; NULL only ever came from old installs
    default_row = cursor.execute(
        "SELECT id FROM quality_profiles ORDER BY is_default DESC, id LIMIT 1"
    ).fetchone()
    default_id = int(default_row[0]) if default_row else 1
    cursor.execute(
        """UPDATE lib2_artists
              SET quality_profile_explicit=CASE
                    WHEN quality_profile_id<>? THEN 1 ELSE 0 END
            WHERE quality_profile_explicit IS NULL""",
        (default_id,),
    )
    cursor.execute(
        """UPDATE lib2_albums
              SET quality_profile_explicit=CASE
                    WHEN quality_profile_id<>(
                        SELECT a.quality_profile_id FROM lib2_artists a
                         WHERE a.id=lib2_albums.primary_artist_id
                    ) THEN 1 ELSE 0 END
            WHERE quality_profile_explicit IS NULL"""
    )
    cursor.execute(
        """UPDATE lib2_tracks
              SET quality_profile_explicit=CASE
                    WHEN quality_profile_id<>(
                        SELECT al.quality_profile_id FROM lib2_albums al
                         WHERE al.id=lib2_tracks.album_id
                    ) THEN 1 ELSE 0 END
            WHERE quality_profile_explicit IS NULL"""
    )
    _mark_done(cursor, "quality_profile_provenance_v1")


def _migrate_artist_monitored_default(cursor: Any) -> None:
    """Change old installs' artist default from monitored to unmonitored.

    SQLite cannot alter a column default in place. A temporary replacement
    column preserves every existing effective value while making omitted future
    inserts fail safe. Application writers also pass ``monitored`` explicitly;
    this migration closes the remaining raw-SQL/default path.
    """
    info = {
        row[1]: row for row in cursor.execute(
            "PRAGMA table_info(lib2_artists)"
        ).fetchall()
    }
    monitored = info.get("monitored")
    if monitored is None:
        return
    normalized_default = str(monitored[4] or "").strip("()'\" ")
    if normalized_default == "0":
        return

    savepoint = "migrate_lib2_artist_monitored_default"
    cursor.execute(f"SAVEPOINT {savepoint}")
    try:
        if "monitored_v2" in info:
            cursor.execute("ALTER TABLE lib2_artists DROP COLUMN monitored_v2")
        cursor.execute(
            "ALTER TABLE lib2_artists ADD COLUMN monitored_v2 "
            "INTEGER NOT NULL DEFAULT 0"
        )
        cursor.execute(
            "UPDATE lib2_artists SET monitored_v2=CASE "
            "WHEN monitored<>0 THEN 1 ELSE 0 END"
        )
        cursor.execute("ALTER TABLE lib2_artists DROP COLUMN monitored")
        cursor.execute(
            "ALTER TABLE lib2_artists RENAME COLUMN monitored_v2 TO monitored"
        )
        cursor.execute(f"RELEASE {savepoint}")
        logger.info("Migrated Library artist monitored default from 1 to 0")
    except Exception:
        cursor.execute(f"ROLLBACK TO {savepoint}")
        cursor.execute(f"RELEASE {savepoint}")
        raise


def _backfill_artist_name_keys(cursor: Any) -> int:
    """Fill ``lib2_artists.name_key`` for every row that still lacks one.

    Self-healing rather than one-shot: the lookup keeps a Python-side backstop
    for unkeyed rows (direct SQL inserts, ad-hoc repair), and this hands those
    rows their key on the next start so the backstop stays empty. Scoped by
    ``name_key IS NULL``, which the index answers as a seek, so it costs
    nothing once the library is keyed.
    """
    from core.text.normalize import NAME_FOLD_VERSION
    from core.text.normalize import artist_name_key as normalize_name

    rows = cursor.execute(
        "SELECT id, name FROM lib2_artists WHERE name_key IS NULL"
    ).fetchall()
    updates = [(normalize_name(row[1]), row[0]) for row in rows if row[1]]
    # keys made by an older version of the key (#2321: the fold; v2: comma
    # spacing) are re-keyed once per version. every keyed row is read, so
    # whatever the key's last change was, no stored key is left behind
    cursor.execute("CREATE TABLE IF NOT EXISTS _lib2_name_key_fold "
                   "(version INTEGER PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
    if cursor.execute("SELECT 1 FROM _lib2_name_key_fold WHERE version=?",
                      (NAME_FOLD_VERSION,)).fetchone() is None:
        for row in cursor.execute(
                "SELECT id, name, name_key FROM lib2_artists "
                "WHERE name_key IS NOT NULL AND name IS NOT NULL").fetchall():
            key = normalize_name(row[1])
            if key != row[2]:
                updates.append((key, row[0]))
        cursor.execute("INSERT OR IGNORE INTO _lib2_name_key_fold(version) VALUES(?)",
                       (NAME_FOLD_VERSION,))
    if not updates:
        return 0
    cursor.executemany("UPDATE lib2_artists SET name_key=? WHERE id=?", updates)
    return len(updates)


def ensure_library_v2_schema(connection: Any, *, run_backfills: bool = True) -> None:
    """Create the Library v2 tables + indexes if missing.

    Idempotent. Safe to call on every app startup. The caller is responsible for
    committing the connection (we leave that to the caller so this composes with
    the other schema-init steps in one transaction).

    Library v2 reads/writes the app-wide ``quality_profiles`` table, so its
    schema is ensured here too (idempotent; normally already done by
    ``MusicDatabase._initialize_database`` — this covers standalone use such
    as the sqlite-only test harness).

    ``run_backfills=False`` performs DDL only and leaves the five whole-library
    data backfills to :func:`run_library_v2_backfills` (iss32-M03). That is what
    the app startup passes, and it is the difference between a server that comes
    up in seconds and one that does not come up at all: those backfills are
    ``WHERE … IS NULL`` cheap on a converged install and unbounded on an
    interrupted migration, and ``MusicDatabase._initialize_database`` runs this
    whole function inside a single transaction that commits only at its very
    end. On Nezreka's 307,885-track library that combination held SQLite's
    write lock — and the process-wide database-init lock — for over 30 minutes
    with no log output. DDL is left here because it is bounded, and because
    every other path (importer, tests, sqlite-only harness) needs the tables to
    exist the moment this returns.
    """
    cursor = connection.cursor()
    try:
        from core.quality.schema import ensure_quality_profiles_schema
        ensure_quality_profiles_schema(connection)
    except Exception as e:  # noqa: BLE001
        logger.debug("quality_profiles ensure skipped: %s", e)
    for ddl in _ALL_DDL:
        cursor.execute(ddl)
    for index_sql in _INDEXES:
        cursor.execute(index_sql)
    # Legacy defaults and deliberate album classifications cannot be distinguished.
    # Preserve them; only new, explicitly unknown rows may be classified later.
    if 'album_type_known' not in {r[1] for r in cursor.execute('PRAGMA table_info(lib2_albums)')}:
        cursor.execute('ALTER TABLE lib2_albums ADD COLUMN album_type_known INTEGER NOT NULL DEFAULT 0')
        cursor.execute('UPDATE lib2_albums SET album_type_known=1')
    cursor.execute("""CREATE TRIGGER IF NOT EXISTS trg_lib2_album_kind_insert
        AFTER INSERT ON lib2_albums WHEN NEW.album_type <> 'album'
        BEGIN UPDATE lib2_albums SET album_type_known=1 WHERE id=NEW.id; END""")
    cursor.execute("""CREATE TRIGGER IF NOT EXISTS trg_lib2_album_kind_update
        AFTER UPDATE OF album_type ON lib2_albums WHEN OLD.album_type <> NEW.album_type
        BEGIN UPDATE lib2_albums SET album_type_known=1 WHERE id=NEW.id; END""")
    # Additive column migrations for installs created before a column existed.
    # PRAGMA table_info is read ONCE per distinct table and cached — the
    # previous per-column query re-read the same table's schema ~30 times a
    # startup (many columns per table in _ADDED_COLUMNS) for ~4 distinct
    # tables' worth of information.
    _existing_columns: Dict[str, set] = {}
    for table, column, alter_sql in _ADDED_COLUMNS:
        columns = _existing_columns.get(table)
        if columns is None:
            cursor.execute(f"PRAGMA table_info({table})")
            columns = _existing_columns[table] = {r[1] for r in cursor.fetchall()}
        if column not in columns:
            try:
                cursor.execute(alter_sql)
                # Keep the cache truthful so a later column on the same table
                # sees this one as present (matches the old per-column re-read).
                columns.add(column)
            except Exception as e:  # noqa: BLE001
                logger.debug("column migration %s.%s: %s", table, column, e)
    # A recording comment never outlives its recording id (see the column).
    try:
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_lib2_tracks_recording_comment
            AFTER UPDATE OF musicbrainz_id ON lib2_tracks
            FOR EACH ROW
            WHEN LOWER(COALESCE(OLD.musicbrainz_id, '')) <> LOWER(COALESCE(NEW.musicbrainz_id, ''))
             AND NEW.recording_disambiguation IS NOT NULL
             -- a statement writing id and comment together meant that pair
             AND NEW.recording_disambiguation IS OLD.recording_disambiguation
            BEGIN
                UPDATE lib2_tracks SET recording_disambiguation = NULL WHERE id = NEW.id;
            END
        """)
    except Exception as e:  # noqa: BLE001
        logger.debug("recording comment trigger skipped: %s", e)
    # A release group never outlives a CHANGED release id (upstream 9c06ffd5b):
    # a retag or re-match must not keep the old edition's group. A first
    # release id keeps the group mb_reconcile already browsed for the album.
    try:
        cursor.execute("""
            CREATE TRIGGER IF NOT EXISTS trg_lib2_albums_release_group_reset
            AFTER UPDATE OF musicbrainz_id ON lib2_albums
            FOR EACH ROW
            WHEN COALESCE(OLD.musicbrainz_id, '') <> ''
             AND LOWER(OLD.musicbrainz_id) <> LOWER(COALESCE(NEW.musicbrainz_id, ''))
             AND NEW.musicbrainz_release_group_id IS OLD.musicbrainz_release_group_id
            BEGIN
                UPDATE lib2_albums SET musicbrainz_release_group_id = NULL,
                                       musicbrainz_release_group_attempted = NULL
                 WHERE id = NEW.id;
            END
        """)
    except Exception as e:  # noqa: BLE001
        logger.debug("release group trigger skipped: %s", e)
    try:
        _ensure_mirror_outbox_keys(cursor)
    except Exception as e:  # noqa: BLE001 - the drain still works on unkeyed rows
        logger.warning("mirror outbox keys not set up: %s", e)
    _migrate_lib2_profiles_to_app_wide(cursor)
    _migrate_quality_profile_constraints(cursor)
    _backfill_quality_profile_provenance(cursor)
    _migrate_artist_monitored_default(cursor)
    # The media-server link (§50.4.4.25). AFTER the additive column migration,
    # like every other index over a column an old install may not have yet.
    for table in ("lib2_artists", "lib2_albums", "lib2_tracks"):
        try:
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_server "
                f"ON {table}(server_source, server_id)"
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("%s server-id index skipped: %s", table, e)
    # Library ownership. Same rule as the server-id indexes above: it is over a
    # column an old install only just received, so it cannot live in _INDEXES.
    # Partial, because until a profile keeps its own library every row is NULL
    # and a full index would be one entry per file for no reader.
    try:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_owner "
            "ON lib2_track_files(owner_profile_id) WHERE owner_profile_id IS NOT NULL"
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("idx_lib2_track_files_owner create skipped: %s", e)
    # a v1 API track id (3.6.1's) and the user-reference remap look a file up
    # by its legacy id; without this each lookup read all of the file table.
    # partial: only imported files carry one
    try:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_legacy "
            "ON lib2_track_files(legacy_track_id) WHERE legacy_track_id IS NOT NULL"
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("idx_lib2_track_files_legacy create skipped: %s", e)
    # Owning by path (E-15): the folder table and the triggers that derive a
    # file's owner from where it is. The folders themselves are configuration
    # and are synced at start (core.library2.library_roots.sync_library_roots).
    try:
        from core.library2.library_roots import ensure_library_roots_schema
        ensure_library_roots_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("library folder triggers could not be installed: %s", e)
    # §40 alias registry index — runs AFTER the additive column migration
    # above so it also works on installs that predate canonical_artist_id.
    try:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_artists_canonical "
            "ON lib2_artists(canonical_artist_id)"
        )
    except Exception as e:  # noqa: BLE001
        logger.debug("idx_lib2_artists_canonical create skipped: %s", e)
    # The provider-id conflict gate every enrichment worker passes through looks
    # an id up across both places v2 keeps one: a promoted column for Spotify and
    # MusicBrainz, `external_ids` for the other eleven. The column half was
    # already indexed; without a matching expression index on the JSON half the
    # OR collapsed the whole query to a scan of `lib2_artists` — on every artist
    # match of twelve workers. With both halves indexed SQLite takes the
    # MULTI-INDEX OR path. The expression must match `worker_support`'s
    # predicate exactly, so both derive it from `provider_ids.external_id_sql`.
    try:
        from core.library2.match_status import SERVICES
        from core.library2.provider_ids import external_id_sql

        for service, _label, _ids in SERVICES:
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS idx_lib2_artists_ext_{service} "
                f"ON lib2_artists({external_id_sql('external_ids', service)})")
        # mirrored-playlist ownership matches a row's source id against the
        # provider the playlist came from (upstream 4c738a0c0)
        #
        # partial (only rows that carry the id): most tracks have no id for most
        # services, and a full index's stats then describe one value shared by
        # every row, so after a full ANALYZE the planner judged it useless and
        # scanned the catalogue once per playlist row (the mirrored-count
        # budget test). an id lookup "expr = ?" still uses the partial index.
        # audiodb and jiosaavn too: the external-id ownership check
        # (core/library/track_identity) ORs every id a source carries, and one
        # unindexed arm makes the whole OR a scan
        # genius, amazon and bandcamp: the public api's lookup by external id
        # (review 5 W2-WJ-5, 3.6.1 had a column index for each)
        for service in ('spotify', 'deezer', 'tidal', 'qobuz', 'itunes', 'audiodb', 'jiosaavn',
                        'genius', 'amazon', 'bandcamp'):
            name = f"idx_lib2_tracks_ext_{service}"
            expression = external_id_sql('external_ids', service)
            row = cursor.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
            if row and ' WHERE ' not in (row[0] or '').upper():
                cursor.execute(f"DROP INDEX {name}")
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS {name} "
                f"ON lib2_tracks({expression}) WHERE {expression} IS NOT NULL")
        # the same for releases: an import groups tracks into an album by its
        # provider id, and without these each miss parsed all 72k albums
        # audiodb onwards: the public api's lookup by external id, which read
        # every album for those (review 5 W2-WJ-5)
        # hydrabase: an import from it groups by its id (review 5 W3-TD-4)
        from core.library2.provider_ids import ALBUM_EXTERNAL_ID_INDEXED
        for service in ALBUM_EXTERNAL_ID_INDEXED:
            expression = external_id_sql('external_ids', service)
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS idx_lib2_albums_ext_{service} "
                f"ON lib2_albums({expression}) WHERE {expression} IS NOT NULL")
        # the other half of a bandcamp lookup: the id the enrichment bucket keeps
        from core.library2.provider_ids import bandcamp_enrichment_id_sql
        bandcamp_expr = bandcamp_enrichment_id_sql()
        for table in ('lib2_tracks', 'lib2_albums'):
            cursor.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_bandcamp_enrich "
                f"ON {table}({bandcamp_expr}) WHERE {bandcamp_expr} IS NOT NULL")
        # a recording's MusicBrainz id, for the same ownership check: partial,
        # most tracks carry none
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_mbid ON lib2_tracks(musicbrainz_id) "
            "WHERE musicbrainz_id IS NOT NULL")
    except Exception as e:  # noqa: BLE001
        logger.error("external_ids index failed (will retry next start): %s", e)
    # iss29-D13 normalized artist key. Index first, then backfill — also AFTER
    # the additive column migration, so installs that predate the column get
    # both in the same startup and never need a re-import to benefit.
    try:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_artists_name_key "
            "ON lib2_artists(name_key)"
        )
    except Exception as e:  # noqa: BLE001
        logger.error("artist name_key index failed (will retry next start): %s", e)
    # Provider-less stable ids (audit P1-12). Index + backfill run AFTER the
    # additive column migration above so they also work on installs that
    # predate the stable_id columns.
    try:
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_albums_stable "
                       "ON lib2_albums(stable_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_stable "
                       "ON lib2_tracks(stable_id)")
    except Exception as e:  # noqa: BLE001
        logger.error("stable_id index failed (will retry next start): %s", e)
    # Soul ids (docs §50.4.4.12). Same placement rule as the two above: the
    # column arrives in the additive migration, so the index cannot be declared
    # in ``_INDEXES`` — that list runs before it. These are lookup keys, not just
    # stored values: Hydrabase album/track resolution and the import identity
    # match both arrive holding one.
    try:
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_artists_soul "
                       "ON lib2_artists(soul_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_albums_soul "
                       "ON lib2_albums(soul_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_soul "
                       "ON lib2_tracks(soul_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_album_soul "
                       "ON lib2_tracks(album_soul_id)")
    except Exception as e:  # noqa: BLE001
        logger.error("soul_id index failed (will retry next start): %s", e)
    # the "could be better" counts' fingerprint, read every 30 s while the
    # artist list is open: without these it scanned all of lib2_tracks and
    # lib2_albums for a few hundred explicit rows, and every wide artist row
    # (2.9 s live). partial + covering, so each is a seek over the explicit
    # rows; the artists' one is a narrow covering scan. columns arrive in the
    # additive migration, so not in ``_INDEXES``. review 5 W2-WE-5
    try:
        for _table, index_sql in _PROFILE_FINGERPRINT_INDEX_SQL:
            cursor.execute(index_sql)
    except Exception as e:  # noqa: BLE001
        logger.error("quality-profile fingerprint index failed (will retry next start): %s", e)
    # Release-group MBID. Same placement rule: the column arrives in the
    # additive migration above, so it cannot be declared in ``_INDEXES``.
    # mb_reconcile groups an artist's albums by this value on every run.
    try:
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_albums_rg_mbid "
                       "ON lib2_albums(musicbrainz_release_group_id)")
    except Exception as e:  # noqa: BLE001
        logger.error("release-group index failed (will retry next start): %s", e)
    # Played tracks (Discover's label explorer ranks labels by plays). Partial:
    # a few thousand of 300k tracks have plays, and without it the query
    # walked every album and its tracks, 5.8s live (Nov 4 2026).
    try:
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_played "
                       "ON lib2_tracks(album_id, play_count) WHERE play_count > 0")
        # a stray from testing that index against a dev server that reloads
        # on edits (Nov 4 2026); a no-op everywhere else
        cursor.execute("DROP INDEX IF EXISTS idx_x_played")
    except Exception as e:  # noqa: BLE001
        logger.error("played-tracks index failed (will retry next start): %s", e)
    # Multi-file primary model (audit P1-07 / ADR-03): elect a primary where
    # missing, repair accidental extras, and keep the invariant via triggers
    # so every write path participates without changes.
    #
    # The triggers stay here, not in the backfill: they are what keeps NEW
    # writes correct, so they must be installed before anything can write —
    # deferring them would leave a window in which the invariant is unpoliced.
    try:
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_primary "
            "ON lib2_track_files(track_id, is_primary)")
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_derived_from "
            "ON lib2_track_files(derived_from_file_id)")
        # the Cutoff Unmet cache's change check reads MAX(updated_at) on
        # every page; without this it scanned every file row (review 5 R5-G-2)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_updated "
            "ON lib2_track_files(updated_at)")
        # every boot's unverified-history heal reads the verified files; with
        # no index that was a scan of every file row (2.6-3.4 s live) to find
        # a few hundred. partial: it holds just those (review 5 R5-X2-3)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_verified "
            "ON lib2_track_files(path) "
            "WHERE verification_status IN ('verified', 'human_verified')")
        from core.library2.track_files import install_primary_triggers
        install_primary_triggers(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("primary-file migration failed (will retry next start): %s", e)
    # Monitor rules with provenance (audit P1-13/P1-14). Seeding runs only on
    # the migration that CREATES the table: pre-existing flags get a truthful
    # 'legacy_import' provenance exactly once; afterwards rules exist only
    # where an action recorded intent.
    try:
        cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_monitor_rules'")
        rules_table_is_fresh = cursor.fetchone() is None
        cursor.execute(LIB2_MONITOR_RULES_DDL)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_lib2_monitor_rules_entity "
            "ON lib2_monitor_rules(entity_type, entity_id)")
        from core.library2.monitor_rules import seed_legacy_rules
        if rules_table_is_fresh:
            seeded = seed_legacy_rules(cursor)
            if seeded:
                logger.info("Seeded %d legacy_import monitor rules", seeded)
        # the orphan prune runs with the deferred backfills: here it scanned
        # ~880k rules inside the init transaction on every start, about 1.5 s
        # every first get_database() waited out (review 5 R5-X2-2). entity
        # ids are AUTOINCREMENT, so an orphan rule can't attach to a new row
    except Exception as e:  # noqa: BLE001
        logger.error("monitor-rules migration failed (will retry next start): %s", e)
    # Materialized wanted projection (audit §11.2 / ADR-02 Stufe 2): the
    # effective per-track wanted state computed from the monitor rules, with
    # the deciding rule level recorded. Rebuilds itself when fresh or when
    # the priority version changed.
    try:
        from core.library2.wanted import ensure_wanted_schema
        ensure_wanted_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("wanted-projection schema failed (will retry next start): %s", e)
    # Cached per-artist counts, used only as the ORDER BY key for the artist
    # list's two count-based sorts (perf-audit PERF-01/PERF-04). Populated
    # lazily by list_artists; empty here is the correct initial state.
    try:
        from core.library2.artist_rollup import ensure_artist_rollup_schema
        ensure_artist_rollup_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("artist roll-up schema failed (will retry next start): %s", e)
    # Release editions + recordings (audit P1-04 / ADR-04, §14.2 Schritt 3):
    # additive shadow model — one default edition per album, one recording +
    # release track per track; recordings merge on hard IDs only.
    try:
        from core.library2.editions import ensure_editions_schema
        ensure_editions_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("edition/recording schema failed (will retry next start): %s", e)
    # Provider credit snapshots (A04): every artist a source credits on a
    # track/album, linked when that artist joins the library.
    try:
        from core.library2.provider_credits import ensure_provider_credits_schema
        ensure_provider_credits_schema(cursor)
        # which page of a source is the artist's: what was weighed already
        from core.library2.whose_artist import ensure_artist_pages_schema
        ensure_artist_pages_schema(cursor)
        # and whether it was ever read (#3062)
        from core.library2.artist_page_reads import ensure_artist_page_reads_schema
        ensure_artist_page_reads_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("provider-credit schema failed (will retry next start): %s", e)
    # Typed provider provenance (audit ADR-06): normalized payload snapshots
    # carry completeness, parser version and a stable hash. Refresh paths use
    # this contract to distinguish a complete catalog from partial pagination.
    try:
        from core.library2.provider_snapshots import ensure_provider_snapshot_schema
        ensure_provider_snapshot_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("provider-snapshot migration failed (will retry next start): %s", e)
    # External/old-ID history (Roadmap 4): DB triggers cover every current
    # import/provider/edition writer and preserve identifier changes after an
    # entity is deleted. This is an audit/read source, never a second resolver.
    try:
        from core.library2.identity_history import ensure_external_id_history_schema
        backfilled = ensure_external_id_history_schema(cursor)
        if backfilled:
            logger.info("Backfilled %d Library external identifier events", backfilled)
    except Exception as e:  # noqa: BLE001
        logger.error("external-id-history migration failed (will retry next start): %s", e)
    # every change of a title, a date, a cover ...: old, new, and who it was
    try:
        from core.library2.field_history import ensure_field_history_schema
        ensure_field_history_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("field-history schema failed (will retry next start): %s", e)
    # Merge/move/link history (Roadmap 4): relationship triggers capture the
    # existing Manage-Tracks, file move and ADR-04 shadow mutation paths.
    try:
        from core.library2.entity_history import ensure_entity_history_schema
        backfilled = ensure_entity_history_schema(cursor)
        if backfilled:
            logger.info("Backfilled %d Library entity relationship events", backfilled)
    except Exception as e:  # noqa: BLE001
        logger.error("entity-history migration failed (will retry next start): %s", e)
    # ADR-06 field-level user overrides stay separate from provider/import
    # columns; central read projections overlay them without blocking refresh.
    try:
        from core.library2.metadata_overrides import ensure_metadata_overrides_schema
        ensure_metadata_overrides_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("metadata-overrides migration failed (will retry next start): %s", e)
    # ADR-05 physical deletion is a separate, journaled command. The journal
    # is durable before any filesystem mutation and retains crash evidence.
    try:
        from core.library2.file_delete import ensure_file_delete_schema
        ensure_file_delete_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("file-delete journal migration failed (will retry next start): %s", e)
    # Transitional repair-worker bridge: append-only, entity-addressable
    # events for tag/path/artwork/verification mutations performed by the
    # shared maintenance tools outside Library-v2-native endpoints.
    try:
        from core.library2.maintenance_sync import ensure_maintenance_event_schema
        ensure_maintenance_event_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("maintenance-event schema failed (will retry next start): %s", e)
    # #2549: a track title the scan took back from its file, with its undo
    try:
        from core.library2.title_heals import ensure_title_heals_schema
        ensure_title_heals_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("title-heals schema failed (will retry next start): %s", e)
    try:
        from core.library2.catalogue_identity import ensure_catalogue_identity_schema
        ensure_catalogue_identity_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("catalogue-identity schema failed (will retry next start): %s", e)
    # B5: persisted table/column/match-provider display preferences.
    try:
        from core.library2.ui_preferences import ensure_ui_preferences_schema
        ensure_ui_preferences_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("ui-preferences migration failed (will retry next start): %s", e)
    # The read API falls back to download provenance (track_downloads) for
    # files the importer knew no quality data for — index the lookup column so
    # album views don't table-scan a large history per track. Guarded: the
    # table belongs to the legacy schema and may not exist in test harnesses.
    try:
        cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='track_downloads'")
        if cursor.fetchone():
            cursor.execute(
                "CREATE INDEX IF NOT EXISTS idx_track_downloads_file_path "
                "ON track_downloads(file_path)")
            # and the album view's other provenance keys, so its one lookup
            # for a whole album reads them off indexes, not the whole history
            # (review 5 perf)
            from core.library2.queries import TRACK_DOWNLOAD_FILE_NAME_SQL
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_td_file_name "
                           f"ON track_downloads({TRACK_DOWNLOAD_FILE_NAME_SQL})")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_td_title_lower "
                           "ON track_downloads(lower(track_title))")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_td_album_lower "
                           "ON track_downloads(lower(track_album))")
    except Exception as e:  # noqa: BLE001
        logger.debug("track_downloads index skipped: %s", e)
    # Automatic initial-import bootstrap (§78 / tool-integration-audit §7.7):
    # persisted status so an existing installation's first import can run on
    # its own at server start, survive a restart, and be retried on failure.
    try:
        from core.library2.bootstrap import ensure_bootstrap_schema
        ensure_bootstrap_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("bootstrap-state migration failed (will retry next start): %s", e)
    # Every producer is native after cutover.  Retire triggers left by an older
    # transitional build so no later compatibility write can re-open legacy.
    for table in ("artists", "albums", "tracks"):
        cursor.execute(f"DROP TRIGGER IF EXISTS trg_lib2_mirror_{table}")
    # Stage-2 groundwork: per-provider enrichment bookkeeping, which every
    # enrichment worker needs in order to pick a batch from lib2 instead of from
    # the legacy `*_match_status`/`*_last_attempted` columns. DDL only here — the
    # seeding pass from legacy is background work (iss32-M03).
    try:
        from core.library2.provider_attempts import ensure_provider_attempt_schema
        ensure_provider_attempt_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("provider-attempt migration failed (will retry next start): %s", e)
    # Media servers are independent observers.  This table replaces the old
    # single server_source/server_id slot with one scoped mapping per server.
    try:
        from core.library2.media_mappings import ensure_media_mapping_schema
        ensure_media_mapping_schema(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("media-server mapping schema failed (will retry next start): %s", e)
    # the Songs tab's A-Z index and search index (upstream #1906 speed). DDL
    # only; the index fill runs in the background on first use.
    from core.library2.song_search import ensure_schema as ensure_song_search_schema
    ensure_song_search_schema(cursor)
    from core.library2.member_version import ensure_schema as ensure_member_version_schema
    ensure_member_version_schema(cursor)
    # what each file that imported without a match most likely is
    from core.library2.unmatched_identify import ensure_unmatched_match_schema
    ensure_unmatched_match_schema(cursor)
    # each file's loudness, measured when its tags have none (the players
    # level with it). additive, rebuildable from the files
    from core.loudness import ensure_schema as ensure_loudness_schema
    ensure_loudness_schema(cursor)
    # #2229: no artist row keeps a provider's "Various Artists" id
    try:
        from core.library2.various_artists_guard import ensure_various_artists_guard
        ensure_various_artists_guard(cursor)
    except Exception as e:  # noqa: BLE001
        logger.error("Various Artists id guard failed (will retry next start): %s", e)
    if run_backfills:
        run_library_v2_backfills(connection)
    logger.debug("Library schema ensured")


def object_text_name(raw: Any) -> Any:
    """qobuz's ``{'name': ..., 'id': ...}`` stored as text: the name in it, or
    None. anything else comes back as it is"""
    import ast
    if not (isinstance(raw, str) and raw.startswith("{'name':")):
        return raw
    try:
        parsed = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        return raw
    name = parsed.get("name") if isinstance(parsed, dict) else None
    return (name.strip() if isinstance(name, str) else "") or None


def repair_object_labels(cursor: Any) -> int:
    """labels stored as a provider's object: back to the name. scoped by the
    broken shape, so a healthy library finds nothing"""
    fixed = 0
    for table in ("lib2_albums", "lib2_artists"):
        try:
            rows = cursor.execute(
                f"SELECT id, label FROM {table} WHERE label LIKE '{{''name'':%'").fetchall()  # noqa: S608
        except Exception:  # noqa: BLE001 - a table from before the column
            continue
        for row in rows:
            row_id, name = row[0], object_text_name(row[1])
            if name == row[1]:
                continue
            cursor.execute(f"UPDATE {table} SET label = ? WHERE id = ?", (name, row_id))  # noqa: S608
            fixed += 1
    return fixed


# The counters on the analysis and library pages should never read waveform
# JSON or embedding blobs. The analysis tables are optional and migrate apart
# from the library. Build their indexes here for populated installations.
_ANALYSIS_INDEXES = (
    ("sonic_embeddings", "idx_sonic_feature_version", "(feature_version)"),
    ("lib2_music_analysis", "idx_analysis_success_version", "(feature_version) WHERE error IS NULL"),
    ("lib2_music_analysis", "idx_analysis_failure_attempts", "(attempts) WHERE error IS NOT NULL"),
)


def ensure_analysis_indexes(cursor, *, empty_only=False, on_created=None, should_stop=None):
    """Install on empty tables at creation, otherwise in the deferred backfill."""
    for table, name, columns in _ANALYSIS_INDEXES:
        if should_stop and should_stop():
            return
        if not cursor.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                              (table,)).fetchone():
            continue
        if cursor.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                          (name,)).fetchone():
            continue
        if empty_only and cursor.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
            continue
        cursor.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {table}{columns}")
        if on_created:
            on_created()


def _ensure_track_mood_index(cursor: Any) -> bool:
    """Group tagged tracks without reading every track's metadata."""
    if cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_lib2_tracks_channel_mood'").fetchone():
        return False
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_tracks_channel_mood "
        "ON lib2_tracks(album_id, mood) WHERE mood IS NOT NULL AND mood != ''")
    return True


def _ensure_live_file_index(cursor: Any) -> bool:
    """Build and analyze the ownership index once, off the startup path."""
    if cursor.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' "
            "AND name='idx_lib2_track_files_live_owner'").fetchone():
        return False
    # Match owned_sql exactly. SQLite removes IS NOT NULL for a NOT NULL
    # path, and the older path <> '' index cannot answer TRIM(path) <> ''.
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_lib2_track_files_live_owner "
        "ON lib2_track_files(track_id, owner_profile_id) "
        "WHERE TRIM(path) <> '' AND COALESCE(file_state, 'active') = 'active'")
    # the planner only picks it with numbers of its own, but numbers for this
    # one index in a library that has none make the files look like a handful:
    # then every lookup of one artist walks all of them, and still does when the
    # library has grown. a library nobody analysed yet gets them all together
    # later (the library scan and the housekeeping analyse everything)
    if _files_are_analysed(cursor):
        cursor.execute("ANALYZE idx_lib2_track_files_live_owner")
    return True


def _files_are_analysed(cursor: Any) -> bool:
    """the planner has row counts for the library's files, from a full ANALYZE"""
    if not cursor.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_stat1'").fetchone():
        return False
    return cursor.execute(
        "SELECT 1 FROM sqlite_stat1 WHERE tbl = 'lib2_track_files' "
        "AND CAST(stat AS INTEGER) > 0").fetchone() is not None


def run_library_v2_backfills(connection: Any, *, commit: bool = False,
                             batch_size: int = 500,
                             progress: Optional[Callable[[str, int, int], None]] = None,
                             on_batch: Optional[Callable[[], None]] = None,
                             should_stop: Optional[Callable[[], bool]] = None,
                             ) -> Dict[str, Any]:
    """The five whole-library convergence passes, outside the DDL step.

    iss32-M03/M05. Each pass is scoped by "not converged yet"
    (``… IS NULL`` / ``NOT EXISTS``), so on a healthy install every one of
    them is an indexed seek that finds nothing, and on an interrupted
    migration they are the size of the library. That asymmetry is exactly why
    they must not sit in ``_initialize_database``'s single transaction.

    ``commit=True`` makes each pass durable as it goes — required for the
    background runner, forbidden for the inline call from
    :func:`ensure_library_v2_schema`, whose caller owns the transaction.
    ``should_stop`` is polled between passes and inside the batched ones, so
    shutdown does not wait out a large library; every pass resumes from where
    it stopped because the scope predicate is the progress marker.
    """
    stats: Dict[str, Any] = {}
    cursor = connection.cursor()

    def _commit() -> None:
        if commit:
            connection.commit()
            if on_batch is not None:
                on_batch()

    def _stopped() -> bool:
        return bool(should_stop and should_stop())

    def _report(stage: str, done: int, total: int) -> None:
        if progress is not None:
            progress(stage, done, total)

    if not _stopped():
        try:
            if _ensure_live_file_index(cursor):
                _commit()
        except Exception as exc:  # noqa: BLE001 - optional, as on an older schema
            logger.warning("Could not prepare the library ownership index: %s", exc)

    if not _stopped():
        try:
            if _ensure_track_mood_index(cursor):
                _commit()
        except Exception as exc:  # noqa: BLE001 - optional on an older schema
            logger.warning("Could not prepare the track mood index: %s", exc)

    if not _stopped():
        try:
            # The existing partial play-count index omits the tracks this
            # report needs most, those with zero or unknown play counts.
            if not cursor.execute("SELECT 1 FROM sqlite_master WHERE type='index' "
                                  "AND name='idx_lib2_tracks_album_plays'").fetchone():
                cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_album_plays "
                               "ON lib2_tracks(album_id, play_count)")
                _commit()
        except Exception as exc:  # noqa: BLE001 - optional on older schemas
            logger.warning("Could not prepare the album play-count index: %s", exc)

    if not _stopped():
        try:
            ensure_analysis_indexes(cursor, on_created=_commit, should_stop=_stopped)
        except Exception as exc:  # noqa: BLE001 - tables may predate feature versions
            logger.warning("Could not prepare analysis count indexes: %s", exc)

    if not _stopped():
        try:
            fixed = repair_object_labels(cursor)
            stats["object_labels"] = fixed
            if fixed:
                logger.info("Repaired %d record labels stored as a provider object", fixed)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("record label repair failed (will retry next start): %s", e)

    if not _stopped():
        try:
            filled = _backfill_artist_name_keys(cursor)
            stats["artist_name_keys"] = filled
            if filled:
                logger.info("Backfilled %d Library artist name keys", filled)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("artist name_key backfill failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.media_mappings import backfill_legacy_mappings
            stats["media_server_mappings"] = backfill_legacy_mappings(
                cursor, connection=connection if commit else None,
                batch_size=batch_size, on_batch=on_batch,
                should_stop=should_stop)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("media-server mapping backfill failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.stable_ids import backfill_stable_ids
            stats["stable_ids"] = backfill_stable_ids(
                cursor, connection=connection if commit else None,
                batch_size=batch_size, progress=progress, on_batch=on_batch,
                should_stop=should_stop)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("stable_id backfill failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.track_files import (
                backfill_file_roles,
                backfill_primary_flags,
            )
            changed = backfill_primary_flags(cursor)
            stats["primary_flags"] = changed
            if changed:
                logger.info("Primary-file backfill adjusted %d file rows", changed)
            role_changes = backfill_file_roles(cursor)
            stats["file_roles"] = role_changes
            if role_changes:
                logger.info("File-role backfill adjusted %d file rows", role_changes)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("primary-file backfill failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.monitor_rules import prune_orphaned_rules
            stats["orphaned_monitor_rules"] = prune_orphaned_rules(cursor)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("monitor-rule orphan prune failed (will retry next start): %s", e)

    if not _stopped():
        # review 5 R5-G-1: downloads recorded before their file was in the
        # catalogue. once: new imports link their row after the autolink
        try:
            if not _done_once(cursor, "track_downloads_lib2_link_v1"):
                from core.library2.track_files import link_unlinked_downloads
                stats["download_links"] = link_unlinked_downloads(cursor)
                _mark_done(cursor, "track_downloads_lib2_link_v1")
                _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("download provenance link failed (will retry next start): %s", e)

    if not _stopped():
        # a count guess typed 5 tracks over 44 minutes an ep (wish you were
        # here). once: the guess is gone from every writer now
        try:
            if not _done_once(cursor, "release_kind_by_runtime_v1"):
                from core.library2.release_kind import retype_long_short_releases
                stats["release_kind_by_runtime"] = retype_long_short_releases(cursor)
                if stats["release_kind_by_runtime"]:
                    logger.info("Retyped %d long singles/EPs as albums",
                                stats["release_kind_by_runtime"])
                _mark_done(cursor, "release_kind_by_runtime_v1")
                _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("release kind by runtime repair failed (will retry next start): %s", e)

    if not _stopped():
        # #2229: a compilation's "Various Artists" id stored on a real artist
        # pulled every later compilation track in under them. once: the
        # trigger keeps it off from here
        try:
            if not _done_once(cursor, "various_artists_ids_v1"):
                from core.library2.various_artists_guard import heal_various_artists_ids
                healed = heal_various_artists_ids(connection)
                stats["various_artists_ids"] = healed
                if healed.get("artists"):
                    logger.info("Took the Various Artists id off %d artists, gave %d tracks "
                                "back to their own artist, %d files queued for findings",
                                healed["artists"], healed["tracks"], healed["files"])
                _mark_done(cursor, "various_artists_ids_v1")
                _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("Various Artists id heal failed (will retry next start): %s", e)

    if not _stopped():
        # #2762: a cast's provider id ("Mulan - Cast") stored on one of its
        # singers renamed every cast download after them and kept her two
        # rows apart. once, from the names the library stored with the ids
        # (no network); the library sweep checks again, asking the provider
        # about the same-named pairs the merge refuses
        try:
            if not _done_once(cursor, "misnamed_artist_ids_v1"):
                from core.library2.artist_id_names import heal_misnamed_artist_ids
                healed = heal_misnamed_artist_ids(connection, should_stop=_stopped)
                stats["misnamed_artist_ids"] = healed
                if not healed.get("stopped"):
                    _mark_done(cursor, "misnamed_artist_ids_v1")
                    _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("Artist id name check failed (will retry next start): %s", e)

    if not _stopped():
        # #2974: the MusicBrainz search gave artists the id of somebody else
        # ("Lucky White" the one of Barry White), and an old split made two
        # artists of "Tyler, The Creator". albums and songs were matched by
        # their title, one in three to another artist's. once, from what is
        # stored, no network, and in this order: whose a release is depends on
        # who the artist is. an album can end up at another artist: the
        # release repair looks at those again. v2: the first ones passed over
        # every row somebody else wrote beside, 161 artists on one library
        from core.library2 import artist_identity_repair as identity_repair, match_repair
        for name, repair in (("joined_musicbrainz_ids_v1", identity_repair.take_joined_ids_off),
                             ("album_ids_on_artists_v1", identity_repair.take_album_ids_off),      # #3172
                             ("musicbrainz_strangers_v2", identity_repair.take_strangers_off),
                             ("cut_acts_together_v2", identity_repair.put_acts_together),
                             ("strangers_releases_v2", match_repair.hand_back_releases),
                             ("isrcs_from_files_v2", match_repair.take_isrcs_from_files)):
            try:
                if _stopped() or _done_once(cursor, name):
                    continue
                from core.library2.bootstrap import read_releases_again
                healed = repair(connection, should_stop=_stopped, commit=_commit)
                read_releases_again(connection, healed.pop("albums"))
                stats[name.rsplit("_", 1)[0]] = healed
                if not healed["stopped"]:
                    _mark_done(cursor, name)
                _commit()
            except Exception as e:  # noqa: BLE001
                logger.error("Identity repair %s failed (will retry next start): %s", name, e)

    if not _stopped():
        # A provider's 0 ("no BPM", "no length") was stored as a value: the
        # retag wrote BPM 0 into files, and a length of 0 switched off the
        # import's duration check while COALESCE kept it over real lengths.
        try:
            # P2C-5: every start scanned every track for this under the
            # write lock. a partial index holds just the zero rows (none,
            # normally), so the sweep is a seek and still heals a late writer
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_lib2_tracks_zero_metadata "
                           "ON lib2_tracks(id) WHERE bpm=0 OR duration=0")
            stats["zero_track_metadata"] = cursor.execute(
                "UPDATE lib2_tracks SET bpm=NULLIF(bpm, 0), duration=NULLIF(duration, 0)"
                " WHERE bpm=0 OR duration=0").rowcount
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("zero track-metadata cleanup failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.wanted import ensure_wanted_projection
            stats["wanted"] = ensure_wanted_projection(
                cursor, batch_size=batch_size if commit else 0,
                on_batch=(lambda done, total: (_report("wanted", done, total),
                                               _commit())) if commit else None)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("wanted-projection backfill failed (will retry next start): %s", e)

    if not _stopped():
        try:
            from core.library2.editions import backfill_editions
            stats["editions"] = backfill_editions(
                cursor, connection=connection if commit else None,
                batch_size=batch_size, progress=progress, on_batch=on_batch,
                should_stop=should_stop)
        except Exception as e:  # noqa: BLE001
            logger.error("edition/recording backfill failed (will retry next start): %s", e)
        try:
            from core.library2.editions import sync_edition_facts
            # saved as it goes: as one transaction the start-up sweep held
            # the write lock 16 s on a cold disk after a restart
            stats["edition_facts"] = sync_edition_facts(
                cursor, commit=_commit if commit else None, should_stop=_stopped)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("edition facts sync failed (will retry next start): %s", e)
        try:
            # Another provider's id in a Spotify slot (§62.4). Its writers are
            # fixed at the source; this heals what an older build stored.
            from core.library2.dedup_repair import _sanitize_provider_namespaces
            stats["provider_namespaces"] = _sanitize_provider_namespaces(connection, cursor)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("provider namespace heal failed (will retry next start): %s", e)

    if not _stopped():
        # A02: single→album links the importer made before it checked the
        # recording. Cheap: only linked singles are read.
        try:
            from core.library2.importer import prune_unverified_single_links
            stats["unverified_single_links"] = prune_unverified_single_links(cursor)
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("single-link prune failed (will retry next start): %s", e)

    if not _stopped():
        # docs §49.11: a song that also appears on an album belongs to the
        # album. Runs after the edition backfill on purpose — it needs the
        # recordings that pass has just materialized.
        try:
            # a whole-library join: seconds on a small library, 10+ minutes on
            # 1.2M files, paid again on every restart. once a day is enough
            # for a pass that only settles which release owns a song
            if _pass_ran_recently(connection, "recording_home", RECORDING_HOME_EVERY_S):
                stats["recording_home"] = {"skipped": 1}
            else:
                from core.library2.recording_links import prefer_album_home
                moved = prefer_album_home(connection)
                stats["recording_home"] = moved
                if moved.get("rehomed"):
                    logger.info("Re-homed %d file(s) onto the album that owns the song",
                                moved["rehomed"])
                _pass_done(connection, "recording_home")
                _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("recording-home pass failed (will retry next start): %s", e)

    if not _stopped():
        # the legacy plex updater's "-updatedAt<date>" marker was imported as
        # the biography of every artist it touched, and genius' and qobuz' as
        # the object they came in (core/library2/summary_markers.py)
        try:
            from core.library2.summary_markers import repair_artist_summaries
            fixed = repair_artist_summaries(cursor)
            stats["artist_summary_markers"] = fixed
            if fixed["cleared"] or fixed["cleaned"]:
                logger.info("Cleaned what isn't a biography out of %d artist biographies",
                            fixed["cleared"] + fixed["cleaned"])
            _commit()
        except Exception as e:  # noqa: BLE001
            logger.error("artist summary marker pass failed (will retry next start): %s", e)

    return stats


__all__ = [
    "ensure_library_v2_schema",
    "run_library_v2_backfills",
    "LIB2_ARTISTS_DDL",
    "LIB2_ALBUMS_DDL",
    "LIB2_ALBUM_ARTISTS_DDL",
    "LIB2_TRACKS_DDL",
    "LIB2_TRACK_ARTISTS_DDL",
    "LIB2_TRACK_FILES_DDL",
    "LIB2_FILE_ORIGINS_DDL",
]
