-- ============================================================================
-- SoulSync — VIDEO side schema  (database/video_library.db)
--
-- ISOLATION: this is a SEPARATE SQLite file from the music library. The video
-- code owns it exclusively; music never opens it and it never references music
-- tables. A bug, migration, or reset here cannot touch music data, and the two
-- never contend for the same write lock.
--
-- DESIGN PRINCIPLES (deliberately avoiding the music DB's known pain points):
--   * No polymorphic (entity_type, entity_id) keys. Where a row can belong to a
--     movie OR an episode OR a youtube video, we use separate nullable FKs with
--     a CHECK that exactly one is set — real foreign keys, real cascades.
--   * No "source id" blob / naming spaghetti. External ids are a few explicit,
--     well-named, indexed columns (tmdb_id, tvdb_id, imdb_id, youtube_id).
--   * No metadata dumping-ground column. Structured config that is genuinely a
--     list (quality profile contents) is small, ordered JSON; everything else
--     is a real column.
--   * Watchlist / Wishlist / Calendar are DERIVED VIEWS over monitored + file
--     state, not standalone tables — so they can't drift out of sync with the
--     library the way a duplicated table does. (See note in design summary.)
--
-- Run order matters (FKs reference earlier tables). The init module executes
-- this whole file inside one transaction with foreign_keys ON.
-- ============================================================================

-- ── Meta ────────────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- ── Configuration ───────────────────────────────────────────────────────────
-- Root folders: where each kind of library content is stored on disk.
CREATE TABLE IF NOT EXISTS root_folders (
    id           INTEGER PRIMARY KEY,
    path         TEXT NOT NULL UNIQUE,
    content_kind TEXT NOT NULL CHECK (content_kind IN ('movie', 'show', 'youtube')),
    created_at   TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Quality profiles: an ordered, named acceptance ladder (Radarr/Sonarr-style).
-- `items` is a small JSON array of allowed quality names, best-first; `cutoff`
-- is the name we stop upgrading at. JSON is appropriate here — it is genuinely
-- an ordered list of config, not a metadata grab-bag.
CREATE TABLE IF NOT EXISTS quality_profiles (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    cutoff     TEXT,
    items      TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Video-side settings. KEY/VALUE for now; at the end-of-branch settings.db
-- consolidation these migrate into the shared config store. Value is JSON.
CREATE TABLE IF NOT EXISTS video_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ── Content: Movies ─────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS movies (
    id                   INTEGER PRIMARY KEY,
    server_source        TEXT,            -- 'plex' | 'jellyfin' (NULL = not on a server yet, e.g. wishlist)
    server_id            TEXT,            -- media server native id (Plex ratingKey / Jellyfin Item Id)
    tmdb_id              INTEGER,         -- not unique: same film can sit in >1 library
    imdb_id              TEXT,
    tmdb_match_status    TEXT,            -- enrichment: NULL=pending | matched | not_found | error
    tmdb_last_attempted  TEXT,
    title                TEXT NOT NULL,
    sort_title           TEXT,
    year                 INTEGER,
    overview             TEXT,
    runtime_minutes      INTEGER,
    status               TEXT,            -- announced | in_production | released
    release_date         TEXT,            -- primary/theatrical (ISO date)
    digital_release_date TEXT,
    studio               TEXT,
    content_rating       TEXT,            -- e.g. PG-13
    tagline              TEXT,
    tmdb_collection_id   INTEGER,         -- TMDB belongs_to_collection id (franchise); for "complete your collections" gaps
    tmdb_collection_name TEXT,            -- collection display name (e.g. "The Matrix Collection")
    rating               REAL,            -- TMDB audience score (0-10)
    rating_critic        REAL,            -- critic score (0-100) when offered
    imdb_rating          REAL,            -- IMDb (0-10, via OMDb)
    rt_rating            INTEGER,         -- Rotten Tomatoes (0-100)
    metacritic           INTEGER,         -- Metacritic (0-100)
    ratings_synced       INTEGER NOT NULL DEFAULT 0,   -- OMDb ratings fetched?
    poster_url           TEXT,
    backdrop_url         TEXT,
    logo_url             TEXT,            -- transparent title logo (clearlogo)
    monitored            INTEGER NOT NULL DEFAULT 1,   -- tracked for acquisition
    has_file             INTEGER NOT NULL DEFAULT 0,   -- owned? (denormalized)
    quality_profile_id   INTEGER REFERENCES quality_profiles(id) ON DELETE SET NULL,
    root_folder_id       INTEGER REFERENCES root_folders(id)     ON DELETE SET NULL,
    path                 TEXT,            -- folder on disk once owned
    added_at             TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    play_count       INTEGER,                         -- server watch state (viewCount)
    last_viewed_at   TEXT,                             -- server last-watched stamp (Plex lastViewedAt / JF LastPlayedDate)
    view_offset_ms   INTEGER,                         -- resume position (Continue Watching)
    locked_fields    TEXT                             -- JSON list of user-edited (scan/enrichment-immune) fields
);
CREATE INDEX IF NOT EXISTS idx_movies_tmdb       ON movies(tmdb_id);
CREATE INDEX IF NOT EXISTS idx_movies_monitored  ON movies(monitored, has_file);
-- NOTE: idx on tmdb_collection_id (a migration-added column) lives in _POST_INDEXES,
-- not here — this schema runs BEFORE the ALTER that adds the column on upgraded DBs.
CREATE INDEX IF NOT EXISTS idx_movies_release    ON movies(release_date);
-- Upsert/stale-removal key: the server's native id. Multiple NULLs are allowed
-- (wishlist items not yet on a server), so this never blocks non-server rows.
CREATE UNIQUE INDEX IF NOT EXISTS ux_movies_server ON movies(server_source, server_id);

-- ── Content: TV (shows → seasons → episodes) ────────────────────────────────
CREATE TABLE IF NOT EXISTS shows (
    id                 INTEGER PRIMARY KEY,
    server_source      TEXT,             -- 'plex' | 'jellyfin' (NULL = not on a server yet)
    server_id          TEXT,             -- media server native id
    tvdb_id            INTEGER,          -- not unique (same series can sit in >1 library)
    tmdb_id            INTEGER,
    imdb_id            TEXT,
    tmdb_match_status  TEXT,             -- enrichment match state per source
    tmdb_last_attempted TEXT,
    tvdb_match_status  TEXT,
    tvdb_last_attempted TEXT,
    title              TEXT NOT NULL,
    sort_title         TEXT,
    year               INTEGER,
    overview           TEXT,
    status             TEXT,             -- continuing | ended | upcoming
    network            TEXT,
    airs_time          TEXT,             -- TVDB show air time, e.g. "21:00" (network local)
    runtime_minutes    INTEGER,
    content_rating     TEXT,
    tagline            TEXT,
    rating             REAL,             -- TMDB audience score (0-10)
    imdb_rating        REAL,             -- IMDb (0-10, via OMDb)
    rt_rating          INTEGER,          -- Rotten Tomatoes (0-100)
    metacritic         INTEGER,          -- Metacritic (0-100)
    ratings_synced     INTEGER NOT NULL DEFAULT 0,   -- OMDb ratings fetched?
    first_air_date     TEXT,
    last_air_date      TEXT,
    poster_url         TEXT,
    backdrop_url       TEXT,
    logo_url           TEXT,             -- transparent title logo (clearlogo)
    episodes_synced    INTEGER NOT NULL DEFAULT 0,   -- full episode list pulled from metadata?
    monitored          INTEGER NOT NULL DEFAULT 1,   -- "following" (watchlist)
    series_type        TEXT,                -- standard | daily | anime (NULL = standard)
    quality_profile_id INTEGER REFERENCES quality_profiles(id) ON DELETE SET NULL,
    root_folder_id     INTEGER REFERENCES root_folders(id)     ON DELETE SET NULL,
    path               TEXT,
    added_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    watched_episodes INTEGER,                         -- server watch state (viewed leaf count)
    locked_fields    TEXT                             -- JSON list of user-edited (scan/enrichment-immune) fields
);
CREATE INDEX IF NOT EXISTS idx_shows_tvdb      ON shows(tvdb_id);
CREATE INDEX IF NOT EXISTS idx_shows_monitored ON shows(monitored);
CREATE UNIQUE INDEX IF NOT EXISTS ux_shows_server ON shows(server_source, server_id);

CREATE TABLE IF NOT EXISTS seasons (
    id            INTEGER PRIMARY KEY,
    show_id       INTEGER NOT NULL REFERENCES shows(id) ON DELETE CASCADE,
    server_id     TEXT,             -- media server native id (for reference/refresh)
    season_number INTEGER NOT NULL,
    title         TEXT,
    overview      TEXT,
    poster_url    TEXT,
    monitored     INTEGER NOT NULL DEFAULT 1,
    monitor_locked INTEGER NOT NULL DEFAULT 0,  -- 1 = set by the user's season toggle
    UNIQUE (show_id, season_number)
);
CREATE INDEX IF NOT EXISTS idx_seasons_show ON seasons(show_id);

CREATE TABLE IF NOT EXISTS episodes (
    id              INTEGER PRIMARY KEY,
    show_id         INTEGER NOT NULL REFERENCES shows(id)   ON DELETE CASCADE,
    season_id       INTEGER NOT NULL REFERENCES seasons(id) ON DELETE CASCADE,
    server_source   TEXT,             -- 'plex' | 'jellyfin'
    server_id       TEXT,             -- media server native id
    season_number   INTEGER NOT NULL,
    episode_number  INTEGER NOT NULL,
    title           TEXT,
    overview        TEXT,
    air_date        TEXT,             -- ISO date — drives the Calendar
    runtime_minutes INTEGER,
    still_url       TEXT,             -- per-episode thumbnail (server image path)
    rating          REAL,             -- audience score (0-10)
    tvdb_id         INTEGER,
    monitored       INTEGER NOT NULL DEFAULT 1,
    has_file        INTEGER NOT NULL DEFAULT 0,
    play_count      INTEGER,          -- server watch state (Plex viewCount / JF UserData.PlayCount)
    last_viewed_at  TEXT,             -- server last-watched stamp
    view_offset_ms  INTEGER,          -- resume position (Plex viewOffset / JF PlaybackPositionTicks→ms)
    UNIQUE (show_id, season_number, episode_number)
);
CREATE INDEX IF NOT EXISTS idx_episodes_show     ON episodes(show_id);
CREATE INDEX IF NOT EXISTS idx_episodes_air      ON episodes(air_date);
CREATE INDEX IF NOT EXISTS idx_episodes_wanted   ON episodes(monitored, has_file);
-- what the library manager sums a show up from (v72): how many episodes it
-- has, owns and is missing, and which episode each file is. with every column
-- in the index neither one ever
-- touches the episode rows themselves, which carry each episode's overview:
-- reading 224k of them to count took 5 seconds, the index takes half of one.
CREATE INDEX IF NOT EXISTS idx_episodes_summary ON episodes(show_id, season_number, episode_number, has_file, monitored, air_date);

-- ── Genres (normalised many-to-many; no comma-blob) ─────────────────────────
CREATE TABLE IF NOT EXISTS genres (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS movie_genres (
    movie_id INTEGER NOT NULL REFERENCES movies(id) ON DELETE CASCADE,
    genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
    PRIMARY KEY (movie_id, genre_id)
);
CREATE TABLE IF NOT EXISTS show_genres (
    show_id  INTEGER NOT NULL REFERENCES shows(id)  ON DELETE CASCADE,
    genre_id INTEGER NOT NULL REFERENCES genres(id) ON DELETE CASCADE,
    PRIMARY KEY (show_id, genre_id)
);
CREATE INDEX IF NOT EXISTS idx_movie_genres_genre ON movie_genres(genre_id);
CREATE INDEX IF NOT EXISTS idx_show_genres_genre  ON show_genres(genre_id);

-- ── Studios / Networks (normalised many-to-many) ────────────────────────────
-- TMDB lists SEVERAL production companies per movie / networks per show; the old
-- single studio/network scalar columns kept only the first, so studio/network
-- collections only matched a title's primary company. These link tables hold ALL
-- of them (same shape as genres above); the scalar columns stay for display.
CREATE TABLE IF NOT EXISTS studios (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS movie_studios (
    movie_id  INTEGER NOT NULL REFERENCES movies(id)  ON DELETE CASCADE,
    studio_id INTEGER NOT NULL REFERENCES studios(id) ON DELETE CASCADE,
    PRIMARY KEY (movie_id, studio_id)
);
CREATE TABLE IF NOT EXISTS networks (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS show_networks (
    show_id    INTEGER NOT NULL REFERENCES shows(id)    ON DELETE CASCADE,
    network_id INTEGER NOT NULL REFERENCES networks(id) ON DELETE CASCADE,
    PRIMARY KEY (show_id, network_id)
);
CREATE INDEX IF NOT EXISTS idx_movie_studios_studio  ON movie_studios(studio_id);
CREATE INDEX IF NOT EXISTS idx_show_networks_network ON show_networks(network_id);

-- ── People + credits (cast & crew; normalised, no blob) ─────────────────────
-- A person appears in many titles; deduped by their provider id. Each credit
-- belongs to exactly one movie OR show (separate nullable FKs + CHECK, no
-- polymorphic id), mirroring the media_files/downloads pattern.
CREATE TABLE IF NOT EXISTS people (
    id        INTEGER PRIMARY KEY,
    name      TEXT NOT NULL,
    tmdb_id   INTEGER UNIQUE,
    photo_url TEXT
);
CREATE INDEX IF NOT EXISTS idx_people_name ON people(name);

CREATE TABLE IF NOT EXISTS credits (
    id         INTEGER PRIMARY KEY,
    person_id  INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    movie_id   INTEGER REFERENCES movies(id) ON DELETE CASCADE,
    show_id    INTEGER REFERENCES shows(id)  ON DELETE CASCADE,
    department TEXT NOT NULL,        -- 'cast' | 'crew'
    job        TEXT,                 -- Director | Writer | Creator (crew); 'Actor' (cast)
    character  TEXT,                 -- the role played (cast)
    sort_order INTEGER NOT NULL DEFAULT 0,
    CHECK ((movie_id IS NOT NULL) + (show_id IS NOT NULL) = 1)
);
CREATE INDEX IF NOT EXISTS idx_credits_movie  ON credits(movie_id);
CREATE INDEX IF NOT EXISTS idx_credits_show   ON credits(show_id);
CREATE INDEX IF NOT EXISTS idx_credits_person ON credits(person_id);

-- ── Discover: "Not interested" / ignore list ────────────────────────────────
-- Titles the user has hidden from Discover (movie/show level only — episodes can't be
-- individually ignored). Keyed by (kind, tmdb_id); a denormalised title/poster snapshot so
-- the manage-modal renders without a TMDB round-trip.
CREATE TABLE IF NOT EXISTS video_ignored (
    kind       TEXT    NOT NULL,           -- 'movie' | 'show'
    tmdb_id    INTEGER NOT NULL,
    title      TEXT,
    year       INTEGER,
    poster_url TEXT,
    added_at   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id)
);

-- ── Content: YouTube (channels → videos) ────────────────────────────────────
CREATE TABLE IF NOT EXISTS channels (
    id                 INTEGER PRIMARY KEY,
    youtube_id         TEXT NOT NULL UNIQUE,    -- channel id
    title              TEXT NOT NULL,
    handle             TEXT,                    -- @handle
    description        TEXT,
    avatar_url         TEXT,
    banner_url         TEXT,
    monitored          INTEGER NOT NULL DEFAULT 1,   -- "subscribed" (watchlist)
    quality_profile_id INTEGER REFERENCES quality_profiles(id) ON DELETE SET NULL,
    root_folder_id     INTEGER REFERENCES root_folders(id)     ON DELETE SET NULL,
    path               TEXT,
    added_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_channels_monitored ON channels(monitored);

CREATE TABLE IF NOT EXISTS channel_videos (
    id               INTEGER PRIMARY KEY,
    channel_id       INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
    youtube_id       TEXT NOT NULL UNIQUE,      -- video id
    title            TEXT NOT NULL,
    description      TEXT,
    published_at     TEXT,             -- ISO datetime — drives feed/Calendar
    duration_seconds INTEGER,
    thumbnail_url    TEXT,
    monitored        INTEGER NOT NULL DEFAULT 1,
    has_file         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_channel_videos_channel   ON channel_videos(channel_id);
CREATE INDEX IF NOT EXISTS idx_channel_videos_published ON channel_videos(published_at);
CREATE INDEX IF NOT EXISTS idx_channel_videos_wanted    ON channel_videos(monitored, has_file);

-- Cheap persistent cache of YouTube video upload dates (the flat listing omits
-- them). Filled from the channel RSS feed + any per-video metadata fetch, so the
-- channel page's year-seasons fill in over time without re-fetching. Standalone
-- (no channels FK) since the bridge stores channels in video_watchlist.
CREATE TABLE IF NOT EXISTS youtube_video_dates (
    youtube_id   TEXT PRIMARY KEY,
    published_at TEXT,
    cached_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Tracks which followed channels have had their full upload dates fetched (by the
-- background enricher) so we don't re-sweep them constantly.
CREATE TABLE IF NOT EXISTS youtube_channel_enrichment (
    channel_id  TEXT PRIMARY KEY,
    enriched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    date_count  INTEGER NOT NULL DEFAULT 0,
    method      TEXT                        -- 'innertube' | 'fallback'; NULL = legacy → re-enrich once
);

-- Remembered per-channel catalog so re-opening a channel (especially a watchlisted
-- one) is instant: served cache-first, then a background re-stream refreshes it.
-- Upload dates stay in youtube_video_dates (merged on read); this holds the list.
CREATE TABLE IF NOT EXISTS youtube_channel_videos (
    channel_id    TEXT NOT NULL,
    youtube_id    TEXT NOT NULL,
    title         TEXT,
    thumbnail_url TEXT,
    duration      TEXT,                  -- overlay badge, e.g. "12:34"
    view_count    INTEGER,               -- approximate (parsed from "2.6M views")
    cached_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (channel_id, youtube_id)
);
CREATE INDEX IF NOT EXISTS idx_ycv_channel ON youtube_channel_videos(channel_id);

-- Remembered channel metadata (avatar/subs/tags/banner) so the header renders
-- instantly on re-open without a yt-dlp re-fetch.
CREATE TABLE IF NOT EXISTS youtube_channel_meta (
    channel_id       TEXT PRIMARY KEY,
    title            TEXT,
    handle           TEXT,
    description      TEXT,
    avatar_url       TEXT,
    banner_url       TEXT,
    subscriber_count INTEGER,
    view_count       INTEGER,
    tags             TEXT,                  -- JSON array
    cached_at        TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Per-video supplementary stats from the no-key YouTube enrichers (keyed by
-- youtube_id, NOT by channel, so a video shared across playlists is enriched
-- once). Merged onto the cached catalog on read.
--   ryd_*  Return YouTube Dislike  -> like/dislike estimates
--   sb_*   SponsorBlock            -> crowd-sourced segments (in youtube_video_segments)
-- status columns: NULL = pending, 'ok' | 'not_found' | 'error'.
CREATE TABLE IF NOT EXISTS youtube_video_stats (
    youtube_id      TEXT PRIMARY KEY,
    like_count      INTEGER,
    dislike_count   INTEGER,
    ryd_status      TEXT,
    ryd_attempted   TEXT,
    sb_status       TEXT,
    sb_attempted    TEXT,
    dearrow_title   TEXT,                  -- DeArrow crowd-sourced better title
    dearrow_status  TEXT,
    dearrow_attempted TEXT
);

-- SponsorBlock crowd segments (sponsor/intro/outro/selfpromo/…) for a video.
CREATE TABLE IF NOT EXISTS youtube_video_segments (
    youtube_id TEXT NOT NULL,
    category   TEXT NOT NULL,           -- sponsor | intro | outro | selfpromo | interaction | music_offtopic | preview | filler | poi_highlight | chapter
    start_sec  REAL NOT NULL,
    end_sec    REAL NOT NULL,
    votes      INTEGER,
    uuid       TEXT NOT NULL,
    PRIMARY KEY (youtube_id, uuid)
);
CREATE INDEX IF NOT EXISTS idx_yvseg_video ON youtube_video_segments(youtube_id);

-- ── Owned media files (the Library = content that has a file) ────────────────
-- Exactly one owner FK is set (no polymorphic id). 1 row per physical file;
-- usually 1:1 with its content, but the table allows history/extras.
CREATE TABLE IF NOT EXISTS media_files (
    id             INTEGER PRIMARY KEY,
    movie_id       INTEGER REFERENCES movies(id)         ON DELETE CASCADE,
    episode_id     INTEGER REFERENCES episodes(id)       ON DELETE CASCADE,
    video_id       INTEGER REFERENCES channel_videos(id) ON DELETE CASCADE,
    relative_path  TEXT NOT NULL,
    size_bytes     INTEGER,
    resolution     TEXT,             -- 480p | 720p | 1080p | 2160p
    video_codec    TEXT,
    audio_codec    TEXT,
    release_source TEXT,             -- bluray | web-dl | webrip | hdtv | youtube
    quality        TEXT,             -- resolved quality name
    runtime_seconds INTEGER,
    audio_channels INTEGER,          -- 2 | 6 (5.1) | 8 (7.1)
    dynamic_range  TEXT,             -- HDR10 | HDR10+ | DV | HLG (NULL = SDR)
    atmos          INTEGER,          -- Dolby Atmos audio present
    audio_languages    TEXT,         -- 'ja,en' audio track languages (NULL = not probed, '' = none tagged)
    subtitle_languages TEXT,         -- embedded subtitle tracks, same shape
    bit_depth          INTEGER,      -- probed video bit depth (8 | 10 | 12)
    pix_fmt            TEXT,         -- probed pixel format ('yuv420p', 'yuv420p10le', ...)
    interlaced         INTEGER,      -- 1 when stored as interlaced fields, 0 when progressive
    video_bitrate_kbps INTEGER,      -- probed video stream bitrate in kbps
    added_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((movie_id IS NOT NULL) + (episode_id IS NOT NULL) + (video_id IS NOT NULL) = 1)
);
CREATE INDEX IF NOT EXISTS idx_media_files_movie   ON media_files(movie_id);
CREATE INDEX IF NOT EXISTS idx_media_files_episode ON media_files(episode_id);
CREATE INDEX IF NOT EXISTS idx_media_files_video   ON media_files(video_id);
CREATE INDEX IF NOT EXISTS idx_media_files_size    ON media_files(size_bytes);

-- What soulsync itself read off a video file with ffprobe (v60): its audio and
-- embedded subtitle languages. Keyed by file name + size, which match the same
-- file whatever path the media server or this machine sees it under. A server
-- scan rewrites media_files, so this is where a probe outlives it: the scan
-- fills the languages in from here when the server didn't send them (plex
-- sends no stream data in a library listing).
-- how loud each video file's main audio track is (v80), measured with ffmpeg
-- ebur128 in the background (the Loudness maintenance job), so the player can
-- level a very quiet or very loud video. keyed like video_file_probes, by file
-- name + size, so a server scan that rewrites media_files keeps it. nothing is
-- ever written into the video file.
CREATE TABLE IF NOT EXISTS video_file_loudness (
    file_name        TEXT NOT NULL,
    size_bytes       INTEGER NOT NULL,
    audio_stream     INTEGER NOT NULL DEFAULT 0,   -- which audio track was measured (0 = the first)
    integrated_lufs  REAL,
    true_peak_db     REAL,
    lra              REAL,                         -- loudness range, LU
    looks            INTEGER,                      -- v98: from so many short looks; 0/NULL = the whole film
    measured_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    attempts         INTEGER NOT NULL DEFAULT 0,   -- failures so far (3 and it's left alone)
    error            TEXT,
    PRIMARY KEY (file_name, size_bytes)
);
CREATE INDEX IF NOT EXISTS idx_video_file_loudness_size ON video_file_loudness(size_bytes);

-- video preview thumbnails (v84, core/video/preview_thumbs.py): the pictures
-- above the seek bar, made in the background. keyed like the loudness, by
-- file name + size, so a server scan that rewrites media_files keeps them.
-- location: 'beside' (a .trickplay folder next to the video) or 'data' (the
-- fallback folder); status: done | failed | skipped (no room, said in error)
CREATE TABLE IF NOT EXISTS video_preview_thumbs (
    file_name   TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    status      TEXT NOT NULL,
    location    TEXT,
    bytes       INTEGER NOT NULL DEFAULT 0,
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    updated_at  REAL NOT NULL,
    PRIMARY KEY (file_name, size_bytes)
);

CREATE TABLE IF NOT EXISTS video_file_probes (
    file_name          TEXT NOT NULL,
    size_bytes         INTEGER NOT NULL,
    audio_languages    TEXT NOT NULL DEFAULT '',
    subtitle_languages TEXT NOT NULL DEFAULT '',
    audio_channels     INTEGER,
    probed_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (file_name, size_bytes)
);

-- The anime id map (v61): Fribb's anime-lists, which pairs AniList/MAL/AniDB
-- ids with TVDB/TMDB ids and says which season + episode offset each AniList
-- entry covers. Refreshed weekly by the AniList worker (core/video/anime_map).
CREATE TABLE IF NOT EXISTS anime_id_map (
    anilist_id   INTEGER PRIMARY KEY,
    mal_id       INTEGER,
    anidb_id     INTEGER,
    format       TEXT,              -- TV | MOVIE | OVA | ONA | SPECIAL | TV_SHORT | MUSIC
    tvdb_id      INTEGER,
    tvdb_season  INTEGER,           -- 0 = specials
    tvdb_offset  INTEGER NOT NULL DEFAULT 0,
    tmdb_tv      INTEGER,
    tmdb_season  INTEGER,
    tmdb_offset  INTEGER NOT NULL DEFAULT 0,
    tmdb_movie   INTEGER,
    imdb_id      TEXT
);
CREATE INDEX IF NOT EXISTS idx_anime_map_tvdb  ON anime_id_map(tvdb_id);
CREATE INDEX IF NOT EXISTS idx_anime_map_tmdb  ON anime_id_map(tmdb_tv);
CREATE INDEX IF NOT EXISTS idx_anime_map_movie ON anime_id_map(tmdb_movie);

-- What AniList says about a library title (v61), one row per AniList entry:
-- a show has one per season or cour, a movie one. TMDB/TVDB stay the identity;
-- this is the anime layer on top (titles for release search, score, studio,
-- the next episode's countdown).
CREATE TABLE IF NOT EXISTS video_anime (
    kind           TEXT NOT NULL CHECK (kind IN ('movie', 'show')),
    item_id        INTEGER NOT NULL,
    anilist_id     INTEGER NOT NULL,
    mal_id         INTEGER,
    tvdb_season    INTEGER,
    tvdb_offset    INTEGER NOT NULL DEFAULT 0,
    tmdb_season    INTEGER,
    tmdb_offset    INTEGER NOT NULL DEFAULT 0,
    format         TEXT,
    status         TEXT,              -- FINISHED | RELEASING | NOT_YET_RELEASED | ...
    episodes       INTEGER,
    season_year    INTEGER,
    score          INTEGER,           -- averageScore 1-100
    popularity     INTEGER,
    site_url       TEXT,
    title_romaji   TEXT,
    title_english  TEXT,
    title_native   TEXT,
    synonyms       TEXT NOT NULL DEFAULT '[]',
    studios        TEXT NOT NULL DEFAULT '[]',
    next_episode   INTEGER,
    next_airing_at INTEGER,           -- epoch seconds
    cover_url      TEXT,
    banner_url     TEXT,
    synced_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, item_id, anilist_id)
);
CREATE INDEX IF NOT EXISTS idx_video_anime_airing ON video_anime(status, synced_at);

-- ── Downloads (active queue + history) ──────────────────────────────────────
-- One target per row: a movie, a single episode, a whole season (pack), or a
-- youtube video. Exactly one FK set (CHECK), no polymorphic id.
CREATE TABLE IF NOT EXISTS downloads (
    id                 INTEGER PRIMARY KEY,
    movie_id           INTEGER REFERENCES movies(id)         ON DELETE SET NULL,
    episode_id         INTEGER REFERENCES episodes(id)       ON DELETE SET NULL,
    season_id          INTEGER REFERENCES seasons(id)        ON DELETE SET NULL,
    video_id           INTEGER REFERENCES channel_videos(id) ON DELETE SET NULL,
    title              TEXT NOT NULL,        -- display label
    release_title      TEXT,                 -- actual release / nzb / torrent name
    source             TEXT,                 -- torrent | usenet | youtube
    client             TEXT,                 -- qbittorrent | sabnzbd | yt-dlp ...
    client_download_id TEXT,                 -- hash / nzo_id to poll the client
    indexer            TEXT,
    status             TEXT NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued','downloading','importing',
                                         'completed','failed','paused')),
    quality            TEXT,
    size_bytes         INTEGER,
    downloaded_bytes   INTEGER NOT NULL DEFAULT 0,
    progress           REAL    NOT NULL DEFAULT 0,   -- 0..100
    download_speed_bps INTEGER NOT NULL DEFAULT 0,
    eta_seconds        INTEGER,
    error_message      TEXT,
    added_at           TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at         TEXT,
    completed_at       TEXT,
    CHECK ((movie_id IS NOT NULL) + (episode_id IS NOT NULL)
         + (season_id IS NOT NULL) + (video_id IS NOT NULL) = 1)
);
CREATE INDEX IF NOT EXISTS idx_downloads_status    ON downloads(status);
CREATE INDEX IF NOT EXISTS idx_downloads_completed ON downloads(completed_at);

-- ── Activity feed (dashboard "Recent Activity") ─────────────────────────────
CREATE TABLE IF NOT EXISTS activity (
    id         INTEGER PRIMARY KEY,
    event_type TEXT NOT NULL,        -- added | grabbed | imported | failed | renamed
    message    TEXT NOT NULL,
    movie_id   INTEGER REFERENCES movies(id)         ON DELETE SET NULL,
    episode_id INTEGER REFERENCES episodes(id)       ON DELETE SET NULL,
    video_id   INTEGER REFERENCES channel_videos(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_activity_created ON activity(created_at);

-- ── User watchlist (curated follow-list: shows + people) ────────────────────
-- DISTINCT from the library-derived v_watchlist below: this is the user's
-- explicit follow-list and may include shows/people that are NOT in the library
-- yet (the whole point of following someone). Keyed on the stable cross-context
-- tmdb_id that both shows and people carry. The monitoring/discovery engine is a
-- later phase — this table just records membership + enough to render + link.
CREATE TABLE IF NOT EXISTS video_watchlist (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL,             -- 'show' | 'person' | 'channel' (youtube)
    tmdb_id     INTEGER NOT NULL,          -- tmdb id; for non-tmdb sources a stable surrogate of source_id
    title       TEXT NOT NULL,             -- show title / person name / channel title
    poster_url  TEXT,                      -- poster (show) / photo (person) / avatar (channel)
    library_id  INTEGER,                   -- shows.id when owned (else NULL)
    -- generic source bridge: 'tmdb' (default) or 'youtube'; source_id = native id
    -- (channel youtube id) for non-tmdb rows. One table, both worlds.
    source      TEXT NOT NULL DEFAULT 'tmdb',
    source_id   TEXT,
    -- 'follow' = explicit user follow. 'mute' = a TOMBSTONE: the user
    -- un-followed something that is on the watchlist by default (an actively
    -- airing library show), so the default must not re-add it. Library shows
    -- that are still airing are watched by default WITHOUT a row here.
    -- 'picked' (#3082) = just the episodes they picked: off the watchlist like
    -- a mute, but what's on the wishlist is still searched for.
    state       TEXT NOT NULL DEFAULT 'follow',
    date_added  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    -- per-profile isolation (music side is per-profile; the video side was
    -- global, so a non-admin saw the admin's list). Existing rows migrate to
    -- profile 1 (admin).
    profile_id  INTEGER NOT NULL DEFAULT 1,
    UNIQUE(profile_id, kind, tmdb_id)
);
CREATE INDEX IF NOT EXISTS idx_video_watchlist_kind ON video_watchlist(kind);

-- A quality profile chosen for a title that isn't in the library yet (picked
-- in the Get / Manual search modal). Keyed by kind + tmdb id like the title it
-- names; the library row adopts it when the title lands, so its future
-- upgrades keep the same profile. kind is 'movie' or 'show'.
CREATE TABLE IF NOT EXISTS video_title_profiles (
    kind                TEXT    NOT NULL,
    tmdb_id             INTEGER NOT NULL,
    quality_profile_id  INTEGER NOT NULL,
    updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id)
);

-- Video libraries (#2029): named movie / TV libraries, each with its own folder,
-- Radarr/Sonarr style. The main and 4K folders are rows too (builtin 'main' /
-- '4k') whose folder stays in the settings keys they always used (movies_path,
-- movies_4k_path + its switch, ...), so nothing that reads those changes. A
-- custom library keeps its own path. options is the library's config as JSON:
-- assignment rules, default quality profile, download and indexer choices.
CREATE TABLE IF NOT EXISTS video_libraries (
    id          INTEGER PRIMARY KEY,
    kind        TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    name        TEXT    NOT NULL,
    path        TEXT    NOT NULL DEFAULT '',
    builtin     TEXT,                          -- 'main' | '4k' | NULL (custom)
    enabled     INTEGER NOT NULL DEFAULT 1,    -- custom only; a builtin follows its settings
    is_default  INTEGER NOT NULL DEFAULT 0,    -- new titles of this kind go here
    position    INTEGER NOT NULL DEFAULT 0,
    options     TEXT    NOT NULL DEFAULT '{}',
    created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_video_libraries_builtin
    ON video_libraries(kind, builtin) WHERE builtin IS NOT NULL;

-- A library picked for a title by hand (its page, or the Get / Manual search
-- modal). Keyed like video_title_profiles; wins over the rules and the default.
CREATE TABLE IF NOT EXISTS video_title_libraries (
    kind        TEXT    NOT NULL,              -- 'movie' | 'show'
    tmdb_id     INTEGER NOT NULL,
    library_id  INTEGER NOT NULL REFERENCES video_libraries(id) ON DELETE CASCADE,
    updated_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id)
);

-- A second copy of a title wanted in another library (#2029): the same movie
-- in Movies (1080p) and Movies 4K, Radarr's two-instance setup. The copy is
-- hunted by its own wishlist row (video_wishlist.video_library_id) and owned
-- only by a file in its library; this row is what keeps the two apart once
-- the copy has landed and its wishlist row is gone. Movies only for now.
CREATE TABLE IF NOT EXISTS video_title_copies (
    kind        TEXT    NOT NULL,              -- 'movie'
    tmdb_id     INTEGER NOT NULL,
    library_id  INTEGER NOT NULL REFERENCES video_libraries(id) ON DELETE CASCADE,
    created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id, library_id)
);

-- Which video library each file sits in (#2501), by folder: a movie Plex
-- keeps as one title with its 1080p file in Movies and its 4K file in Movies 4K
-- is in both libraries, and each file answers to its own library's rules.
-- Rewritten whole by core.video.libraries.attribute_files after every scan
-- and folder change. Keyed by the file row's id AND path: a scan rewrites
-- media_files and keeps a file's id while its path stays, so a row whose
-- path no longer matches is simply not read. No foreign key on purpose (a
-- rewrite deletes and re-inserts the file rows). library_id NULL: the file
-- is in no library's folder.
CREATE TABLE IF NOT EXISTS video_file_libraries (
    media_file_id  INTEGER PRIMARY KEY,
    relative_path  TEXT    NOT NULL,
    movie_id       INTEGER,
    episode_id     INTEGER,
    library_id     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_video_file_libraries_movie ON video_file_libraries(movie_id, library_id);

-- Every library a title has files in (#2501), from video_file_libraries: the
-- library filters and their counts read this, so a title with a 1080p and a
-- 4K version shows under both libraries and once in the whole collection.
-- movies.video_library_id / shows.video_library_id stay the title's main
-- library (its largest file's), for everything that needs one answer.
CREATE TABLE IF NOT EXISTS video_title_memberships (
    kind        TEXT    NOT NULL,              -- 'movie' | 'show'
    title_id    INTEGER NOT NULL,              -- movies.id | shows.id
    library_id  INTEGER NOT NULL,
    files       INTEGER NOT NULL DEFAULT 0,    -- how many of its files sit there
    PRIMARY KEY (kind, title_id, library_id)
);
CREATE INDEX IF NOT EXISTS idx_video_title_memberships_lib ON video_title_memberships(kind, library_id, title_id);

-- Leaving Soon (#2503, Maintainerr parity): rules pick owned titles into a
-- dated list, a grace period runs, then the rule's action happens (the
-- recycle bin, unmonitor, or off the wishlist). Off until switched on; a
-- rule starts switched off. core/video/leaving_soon.py.
CREATE TABLE IF NOT EXISTS video_leaving_rules (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    definition  TEXT    NOT NULL DEFAULT '{}',     -- {match, rules: [{field, op, value}]}
    grace_days  INTEGER NOT NULL DEFAULT 14,
    action      TEXT    NOT NULL DEFAULT 'recycle', -- recycle | unmonitor | unwish
    enabled     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- every title a rule put on the list, and what became of it. The clock is
-- wall-clock epoch seconds (scheduled_at, leaves_at), so a restart never
-- resets a grace period. One pending row per title at a time.
CREATE TABLE IF NOT EXISTS video_leaving_soon (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id      INTEGER,
    kind         TEXT    NOT NULL,              -- movie | show
    item_id      INTEGER NOT NULL,              -- movies.id | shows.id
    tmdb_id      INTEGER,
    title        TEXT    NOT NULL DEFAULT '',
    year         INTEGER,
    scheduled_at REAL    NOT NULL,
    leaves_at    REAL    NOT NULL,
    action       TEXT    NOT NULL,
    status       TEXT    NOT NULL DEFAULT 'pending', -- pending | rescued | done | failed | undone
    reason       TEXT,                          -- why it was rescued, or what went wrong
    result       TEXT,                          -- json: what the action did (recycle bin entries for undo)
    done_at      REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_video_leaving_pending ON video_leaving_soon(kind, item_id)
    WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_video_leaving_status ON video_leaving_soon(status, leaves_at);

-- WISHLIST (curated 'get this') — atomic units are MOVIES and EPISODES. Adding a
-- whole show or a season just expands into episode rows. Upcoming (un-aired)
-- episodes do NOT live here; the watchlist/calendar promote them once they air,
-- so the wishlist only ever holds things you can actually acquire right now.
CREATE TABLE IF NOT EXISTS video_wishlist (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT NOT NULL,            -- 'movie' | 'episode' | 'video' (youtube)
    tmdb_id        INTEGER NOT NULL,         -- movie's tmdb id | the SHOW's tmdb id (episode) | channel surrogate (video)
    title          TEXT NOT NULL,            -- movie title | show title | channel title (video rows)
    poster_url     TEXT,                     -- movie/show poster | channel avatar (video rows)
    year           INTEGER,                  -- movie year (movie rows)
    season_number  INTEGER,                  -- episode rows
    episode_number INTEGER,                  -- episode rows
    episode_title  TEXT,                     -- episode rows | video title (video rows)
    still_url      TEXT,                     -- episode still | video thumbnail (video rows)
    episode_overview  TEXT,                  -- episode synopsis | video description (video rows)
    season_poster_url TEXT,                  -- the episode's SEASON poster (episode rows)
    air_date       TEXT,                     -- episode air date | video published_at (video rows)
    status         TEXT NOT NULL DEFAULT 'wanted',  -- wanted|searching|downloading|downloaded|failed
    library_id     INTEGER,                  -- owned movies.id/shows.id when re-downloading
    server_source  TEXT,                     -- server context that added it (informational)
    -- generic source bridge (mirrors video_watchlist). For 'video' rows:
    -- source='youtube', source_id=video youtube id, parent_source_id=channel youtube id.
    source         TEXT NOT NULL DEFAULT 'tmdb',
    source_id      TEXT,
    parent_source_id TEXT,                   -- owning channel's youtube id (video rows)
    date_added     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    search_attempts INTEGER DEFAULT 0,       -- consecutive fruitless drain searches (reset on grab)
    last_search_at  TEXT,                    -- when the drain last searched this row
    -- per-profile isolation (music side is per-profile; the video side was
    -- global, so a non-admin saw the admin's list). Existing rows migrate to
    -- profile 1 (admin).
    profile_id      INTEGER NOT NULL DEFAULT 1
);
-- one row per movie, one per (show, season, episode), one per youtube video —
-- partial uniques so the shapes don't collide and re-adding is an idempotent upsert.
-- NOTE: the profile-scoped partial indexes are created in code
-- (VideoDatabase._ensure_indexes) AFTER the column migrations run — they can't
-- live here because this script runs via executescript() BEFORE the ALTERs, so
-- on an upgraded DB the profile_id column wouldn't exist yet.
CREATE INDEX IF NOT EXISTS idx_video_wishlist_show ON video_wishlist(tmdb_id) WHERE kind = 'episode';

-- ── Derived views: Watchlist / Wishlist / Calendar ──────────────────────────
-- WATCHLIST = things you follow for NEW content: monitored shows + channels.
CREATE VIEW IF NOT EXISTS v_watchlist AS
    SELECT 'show'    AS kind, id, title, status, poster_url, monitored
      FROM shows    WHERE monitored = 1
    UNION ALL
    SELECT 'channel' AS kind, id, title, NULL AS status, avatar_url AS poster_url, monitored
      FROM channels WHERE monitored = 1;

-- WISHLIST = wanted-but-missing: monitored movies without a file + monitored
-- episodes that have aired but aren't owned.
CREATE VIEW IF NOT EXISTS v_wishlist AS
    SELECT 'movie'   AS kind, m.id AS ref_id, m.title AS title,
           NULL AS parent_title, m.release_date AS due_date
      FROM movies m
     WHERE m.monitored = 1 AND m.has_file = 0
    UNION ALL
    SELECT 'episode' AS kind, e.id AS ref_id,
           e.title AS title, s.title AS parent_title, e.air_date AS due_date
      FROM episodes e
      JOIN shows s ON s.id = e.show_id
     WHERE e.monitored = 1 AND e.has_file = 0
       AND e.air_date IS NOT NULL AND e.air_date <= date('now');

-- CALENDAR = dated items (episode air dates, movie releases, channel uploads).
CREATE VIEW IF NOT EXISTS v_calendar AS
    SELECT 'episode' AS kind, e.id AS ref_id, e.air_date AS date,
           e.title AS title, s.title AS parent_title
      FROM episodes e JOIN shows s ON s.id = e.show_id
     WHERE e.air_date IS NOT NULL
    UNION ALL
    SELECT 'movie' AS kind, m.id AS ref_id, m.release_date AS date,
           m.title AS title, NULL AS parent_title
      FROM movies m WHERE m.release_date IS NOT NULL
    UNION ALL
    SELECT 'video' AS kind, v.id AS ref_id, v.published_at AS date,
           v.title AS title, c.title AS parent_title
      FROM channel_videos v JOIN channels c ON c.id = v.channel_id
     WHERE v.published_at IS NOT NULL;

-- DOWNLOADS — every grab initiated from the video side lands here (movies/tv/youtube).
-- The pipeline starts the download, watches it, and on completion moves the file to the
-- per-type library folder and marks it completed. Status: queued|downloading|completed|failed.
CREATE TABLE IF NOT EXISTS video_downloads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    kind          TEXT NOT NULL,                 -- movie | show | youtube
    title         TEXT,                          -- human title (e.g. the movie name)
    release_title TEXT,                          -- the release/file being grabbed
    source        TEXT,                          -- soulseek | torrent | usenet
    username      TEXT,                          -- slskd uploader (for the grab + status)
    filename      TEXT,                          -- slskd remote filename (full path)
    size_bytes    INTEGER DEFAULT 0,
    quality_label TEXT,
    media_id      TEXT,                          -- the movie/show id (for the detail-page link)
    media_source  TEXT,                          -- library | tmdb
    year          INTEGER,
    poster_url    TEXT,                          -- poster for the Downloads card
    target_dir    TEXT,                          -- destination library folder
    dest_path     TEXT,                          -- final moved path (set on completion)
    status        TEXT NOT NULL DEFAULT 'downloading',
    progress      REAL DEFAULT 0,
    error         TEXT,
    candidates    TEXT,                          -- JSON: remaining best-first hits to retry
    search_ctx    TEXT,                          -- JSON: {scope,title,year,season,episode}
    tried_queries TEXT,                          -- JSON: slskd queries already searched
    tried_files   TEXT,                          -- JSON: release filenames already attempted
    attempts      INTEGER DEFAULT 0,
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT DEFAULT (datetime('now')),
    completed_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_video_downloads_status ON video_downloads(status);

-- video_blocklist — releases (exact remote files) that must never be grabbed
-- again (Sonarr-style). Auto-added when an imported file PROVES bad (sample /
-- corrupt / fake), or by hand from a failed row. Identity = (username,
-- filename): the slskd path is per-user, so this blocks the exact bad file
-- without punishing other users' copies of the same release. Media fields are
-- display-only context.
CREATE TABLE IF NOT EXISTS video_blocklist (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    kind           TEXT,                          -- movie | show (what the grab was for)
    title          TEXT,                          -- media title, for the management modal
    media_id       TEXT,
    media_source   TEXT,
    season_number  INTEGER,
    episode_number INTEGER,
    username       TEXT NOT NULL,                 -- slskd uploader
    filename       TEXT NOT NULL,                 -- full remote path = release identity
    release_title  TEXT,
    reason         TEXT,                          -- why it was blocked
    created_at     TEXT DEFAULT (datetime('now')),
    UNIQUE(username, filename)
);
CREATE INDEX IF NOT EXISTS idx_video_blocklist_file ON video_blocklist(filename);

-- video_download_history — a PERMANENT record of every grab SoulSync completed
-- (movies + episodes). video_downloads is the transient working queue (cleaned when
-- finished); this is the archive that powers the Download History modal AND the
-- smart post-download scan (newest completed item per library → probe the server).
CREATE TABLE IF NOT EXISTS video_download_history (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    download_id    INTEGER,                       -- original video_downloads.id (transient)
    kind           TEXT NOT NULL,                 -- movie | show
    media_type     TEXT,                          -- movie | show (normalized; the scan scope)
    title          TEXT,                          -- movie/show title
    year           INTEGER,
    season_number  INTEGER,                       -- episodes only
    episode_number INTEGER,
    episode_title  TEXT,
    release_title  TEXT,                          -- the release/file grabbed
    source         TEXT,                          -- soulseek | torrent | usenet
    username       TEXT,                          -- uploader (soulseek)
    filename       TEXT,                          -- remote filename grabbed
    dest_path      TEXT,                          -- final placed path
    size_bytes     INTEGER DEFAULT 0,
    quality_label  TEXT,                          -- e.g. "1080p", "2160p HDR"
    resolution     TEXT,                          -- parsed from the release name, best-effort
    video_codec    TEXT,
    media_id       TEXT,                          -- movie/show id for the detail deep-link
    media_source   TEXT,                          -- library | tmdb
    poster_url     TEXT,
    outcome        TEXT NOT NULL DEFAULT 'completed', -- completed | import_failed | failed | cancelled
    error          TEXT,                          -- failure reason (non-completed)
    grabbed_at     TEXT,                          -- when the download started
    completed_at   TEXT,                          -- terminal time
    created_at     TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_vdl_history_kind ON video_download_history(kind);
CREATE INDEX IF NOT EXISTS idx_vdl_history_completed ON video_download_history(completed_at);
-- one history row per terminal download (idempotent re-persist / restart-safe)
CREATE UNIQUE INDEX IF NOT EXISTS idx_vdl_history_dedup
    ON video_download_history(download_id, outcome, dest_path);

-- ─── Overlay templates (Artwork Studio) ──────────────────────────────────────
-- A saved, reusable overlay design: a named scene of positioned "layers" (badges,
-- text, logos, images, shapes) that later gets composited onto poster art. This
-- table stores only the DESIGN — the layer list + canvas meta as a JSON blob in
-- `definition`; the actual poster compositing/apply lives elsewhere. Positions in
-- the JSON are normalized (0..1) + anchored so one template fits every poster.
CREATE TABLE IF NOT EXISTS overlay_templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    definition  TEXT NOT NULL DEFAULT '{}',       -- JSON: {version, canvas:{...}, layers:[...]}
    thumbnail   TEXT,                              -- optional data-URL preview for the gallery card
    created_at  TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_overlay_templates_updated ON overlay_templates(updated_at DESC);

-- Which template applies to which library scope (one per movie/show scope). The
-- apply pipeline reads this to know what to burn onto each poster.
CREATE TABLE IF NOT EXISTS overlay_assignment (
    scope       TEXT PRIMARY KEY,                -- 'movie' | 'show' | 'season' | 'episode'
    template_id INTEGER,                          -- overlay_templates.id (NULL = none)
    enabled     INTEGER NOT NULL DEFAULT 0,
    filter      TEXT,                             -- optional smart-rule JSON: only matching items
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Ledger: what we last burned onto each item, so re-runs render from the clean
-- base (no stacking) and reconcile can spot staleness (template or data changed).
CREATE TABLE IF NOT EXISTS overlay_apply (
    kind        TEXT NOT NULL,                    -- 'movie' | 'show'
    item_id     INTEGER NOT NULL,
    template_id INTEGER,
    base_sha    TEXT,                             -- sha1 of the clean base we composited
    values_sig  TEXT,                             -- signature of the data that drove the badges
    applied_at  TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (kind, item_id)
);

-- ── Collections (Kometa parity): SoulSync-managed movie/show collections ─────
-- A definition resolves (per run) to a set of OWNED library items and is synced
-- to the server as a Plex Collection / Jellyfin BoxSet. Two builder kinds:
--   'smart' — filter rules over the owned library (definition.rules, AND/OR)
--   'list'  — a TMDB franchise/list or Trakt list, intersected with what's owned
-- SoulSync resolves membership itself and pushes an explicit member list (it does
-- NOT use native Plex smart collections), so the same definition works on Plex and
-- Jellyfin and can feed the wishlist with the members you don't own yet.
CREATE TABLE IF NOT EXISTS collection_definitions (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL DEFAULT 'smart',   -- 'smart' | 'list'
    media_type       TEXT NOT NULL DEFAULT 'movie',   -- 'movie' | 'show'
    definition       TEXT NOT NULL DEFAULT '{}',      -- JSON: smart rules OR list source
    poster_url       TEXT,                            -- collection art (server path or URL)
    summary          TEXT,
    sort_order       TEXT NOT NULL DEFAULT 'release', -- release | alpha | rating | added | custom
    sync_mode        TEXT NOT NULL DEFAULT 'sync',    -- 'sync' (add+remove) | 'append' (add only)
    pinned           INTEGER NOT NULL DEFAULT 0,      -- promote to home/library
    wishlist_missing INTEGER NOT NULL DEFAULT 0,      -- 'list' kind: wishlist unowned members
    enabled          INTEGER NOT NULL DEFAULT 1,      -- included in the daily sync
    window_start     TEXT,                            -- seasonal window 'MM-DD' (with window_end):
    window_end       TEXT,                            --   in-window syncs; out-of-window removes ours
    collection_mode  TEXT,                            -- Plex library behavior: default|hide|hideItems|showItems (NULL = leave alone)
    show_on_home     INTEGER,                         -- its own row on the player home (NULL = the default, core/player/collections.placement)
    show_in_guide    INTEGER,                         -- a live channel in the tv guide (NULL = the default)
    art_source       TEXT,                            -- follow|auto|generated|custom (NULL = the default, #2792)
    server_art_key   TEXT,                            -- the server poster's key it was cached at (plex thumb, jellyfin tag)
    server_art_url   TEXT,                            -- our serve url for the cached server poster (?art=server&v=hash)
    server_art_composite INTEGER,                     -- 1 = plex's member composite, not a chosen poster
    server_art_at    TEXT,                            -- last checked against the server
    server_art_error TEXT,                            -- last fetch error (the cached image is kept)
    custom_poster_url TEXT,                           -- a poster url set by hand (Custom); poster_url holds only the generated route
    adopt_meta       TEXT,                            -- adopted: the server's sort/mode/summary/pinned as last known (JSON)
    shelf            TEXT,                            -- the group it was put in on the collections page (NULL = worked out, #2942)
    created_at       TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_collection_defs_updated ON collection_definitions(updated_at DESC);

-- IMDb tt-id → TMDB id map (fed by the keyless IMDb chart/list sources).
-- The mapping never changes, so persisting it makes an IMDb chart cost its
-- 250 /find lookups exactly ONCE ever, not once per process restart.
CREATE TABLE IF NOT EXISTS imdb_tmdb_map (
    imdb_id      TEXT PRIMARY KEY,
    movie_tmdb   INTEGER,
    show_tmdb    INTEGER,
    movie_poster TEXT,             -- TMDB poster URL (missing-browser art)
    show_poster  TEXT,
    updated_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- The server object we created for a definition + a signature of the last synced
-- state. Keyed per definition (collections sync to the one active video server).
-- Lets us update the right collection, never touch a user's manual collections,
-- and skip a definition whose resolved members + settings are unchanged.
CREATE TABLE IF NOT EXISTS collection_sync (
    definition_id  INTEGER PRIMARY KEY REFERENCES collection_definitions(id) ON DELETE CASCADE,
    server_source  TEXT,                             -- 'plex' | 'jellyfin' the collection lives on
    server_id      TEXT,                             -- native collection / BoxSet id we manage
    members_sig    TEXT,                             -- signature of resolved members + settings
    member_count   INTEGER NOT NULL DEFAULT 0,
    synced_at      TEXT
);

-- the media server's collections as last listed, in the order it shows them
-- (#2942). its empty separators are read as headings, and each collection knows
-- the one it stands under. filled whenever the server is listed for something
-- else, or asked to. marked: somebody said it is (1) or isn't (0) a heading.
CREATE TABLE IF NOT EXISTS collection_server_order (
    server_source  TEXT NOT NULL,
    server_id      TEXT NOT NULL,
    name           TEXT NOT NULL,
    sort_title     TEXT,
    section        TEXT,                             -- the library it's in (plex)
    media_type     TEXT,
    count          INTEGER NOT NULL DEFAULT 0,
    smart          INTEGER NOT NULL DEFAULT 0,
    place          INTEGER NOT NULL,
    is_heading     INTEGER NOT NULL DEFAULT 0,
    heading        TEXT,
    marked         INTEGER,
    seen_at        TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (server_source, server_id)
);

-- a collection of the server's given a rule or a list to follow (#2966), and
-- what it was before, so it can be put back. adopted: soulsync didn't manage it
-- until then, so undoing lets it go again. state: doing (the backup is written
-- before anything changes) | done. undone and failed ones aren't kept.
CREATE TABLE IF NOT EXISTS collection_conversions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    definition_id  INTEGER NOT NULL REFERENCES collection_definitions(id) ON DELETE CASCADE,
    server_source  TEXT NOT NULL,
    server_id      TEXT NOT NULL,
    name           TEXT NOT NULL,
    adopted        INTEGER NOT NULL DEFAULT 0,
    before         TEXT NOT NULL,                    -- the definition's own columns as they were (JSON)
    members        TEXT NOT NULL DEFAULT '[]',       -- what the server's collection held (native ids)
    after          TEXT NOT NULL,                    -- the kind and definition it got (JSON)
    state          TEXT NOT NULL DEFAULT 'doing',
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_collection_conversions_def ON collection_conversions(definition_id);

-- what each collection holds in the library, resolved ahead of time for the
-- player. home used to resolve 400 collections on the request (list ones fetch
-- a remote chart) inside a 12s budget, so only the first few ever made it.
-- the nightly sync and a background refresh write here, the player only reads.
CREATE TABLE IF NOT EXISTS collection_members (
    definition_id  INTEGER PRIMARY KEY REFERENCES collection_definitions(id) ON DELETE CASCADE,
    media_type     TEXT NOT NULL DEFAULT 'movie',
    member_ids     TEXT NOT NULL DEFAULT '[]',       -- library ids (movies.id / shows.id), resolve order
    missing        INTEGER NOT NULL DEFAULT 0,       -- list members not in the library
    def_updated_at TEXT,                             -- the definition's updated_at this was resolved from
    library_sig    TEXT,                             -- the library's shape when resolved (smart ones redo on change)
    error          TEXT,                             -- last resolve error (the members kept are the last good ones)
    resolved_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ── Library Maintenance: jobs & findings (mirrors the music repair standard) ──
-- Jobs are code-defined (core/video/repair); these tables hold what a scan
-- FOUND (pending → resolved|dismissed; approve == fix == resolved) and each
-- run's tallies. Dedup treats every status as "already seen" — a re-scan never
-- resurrects a dismissed or fixed finding.
CREATE TABLE IF NOT EXISTS video_repair_findings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        TEXT NOT NULL,
    finding_type  TEXT NOT NULL,
    severity      TEXT NOT NULL DEFAULT 'info',      -- info | warning | critical
    status        TEXT NOT NULL DEFAULT 'pending',   -- pending | resolved | dismissed
    entity_type   TEXT,                              -- 'show' | 'movie' | 'episode' | 'file'
    entity_id     TEXT,
    file_path     TEXT,
    title         TEXT NOT NULL,
    description   TEXT,
    details_json  TEXT DEFAULT '{}',                 -- per-finding-type payload (fix input)
    user_action   TEXT,                              -- what the fix did (badge label)
    last_error    TEXT,                              -- why the last fix attempt failed (v57)
    resolved_at   TIMESTAMP,
    created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_vrf_job     ON video_repair_findings(job_id);
CREATE INDEX IF NOT EXISTS idx_vrf_status  ON video_repair_findings(status);
CREATE INDEX IF NOT EXISTS idx_vrf_type    ON video_repair_findings(finding_type);
CREATE INDEX IF NOT EXISTS idx_vrf_created ON video_repair_findings(created_at);

CREATE TABLE IF NOT EXISTS video_repair_job_runs (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id            TEXT NOT NULL,
    started_at        TIMESTAMP NOT NULL,
    finished_at       TIMESTAMP,
    duration_seconds  REAL,
    items_scanned     INTEGER DEFAULT 0,
    findings_created  INTEGER DEFAULT 0,
    auto_fixed        INTEGER DEFAULT 0,
    errors            INTEGER DEFAULT 0,
    status            TEXT NOT NULL DEFAULT 'running',  -- running | completed | failed | cancelled
    error_text        TEXT                               -- why a failed run failed (v57)
);
CREATE INDEX IF NOT EXISTS idx_vrjr_job ON video_repair_job_runs(job_id);

-- ── Issues: user-reported problems on library items (the music standard) ─────
-- Any profile reports; admins triage. entity = movie | show | episode with the
-- library row id; snapshot_data denormalizes the item's state at report time
-- so the report stays meaningful even if the item changes/vanishes. Reporter
-- name is captured at create (profiles live in the music DB — isolation).
-- Requests (arr-parity P4): the in-app Overseerr. A member asks for a title;
-- an admin approves (→ wishlist/watchlist, acquisition takes over) or denies
-- with a note. One PENDING request per (profile, kind, tmdb) — re-asking
-- bumps nothing; a denied title can be re-requested.
CREATE TABLE IF NOT EXISTS video_requests (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id     INTEGER NOT NULL DEFAULT 1,
    requester_name TEXT,
    kind           TEXT NOT NULL,                  -- movie | show | episode | youtube
    tmdb_id        INTEGER NOT NULL,             -- 0 for youtube (no tmdb id)
    title          TEXT NOT NULL,
    year           INTEGER,
    poster_url     TEXT,
    note           TEXT,                           -- the requester's "why"
    monitor        TEXT DEFAULT 'future',          -- shows: P2 monitor policy applied on approve
    season_number  INTEGER,                      -- episode requests: which season
    episode_number INTEGER,                      -- episode requests: which episode
    youtube_id     TEXT,                         -- youtube requests: the video id
    channel_youtube_id TEXT,                    -- youtube requests: channel id
    channel_title  TEXT,                         -- youtube requests: channel name
    status         TEXT NOT NULL DEFAULT 'pending',-- pending | approved | denied
    admin_response TEXT,
    resolved_by    INTEGER,
    resolved_at    TIMESTAMP,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    available_at   TEXT,                           -- when the approved title reached the library
    quality_profile_id INTEGER,                    -- asked-for quality profile (NULL = default)
    acquisition    TEXT,                           -- auto | manual (#2199)
    source         TEXT DEFAULT 'soulsync',        -- soulsync | seerr (#2416)
    requested_seasons TEXT,                        -- JSON list of specific seasons asked for, NULL = monitor policy (#2416)
    target_library_id INTEGER,                     -- target video library id when known (#2416)
    target_library_name TEXT,                      -- target library name snapshot (#2416)
    approved_by_name TEXT,                         -- display name of approver/decliner (#2416)
    modified_by    INTEGER,                        -- profile_id of last modifier (#2416)
    modified_by_name TEXT,                         -- display name of last modifier (#2416)
    modified_at    TIMESTAMP,                      -- when the request was last modified (#2416)
    follow         INTEGER                         -- 0 = without its new episodes (#3082), NULL = the watchlist too
);
CREATE INDEX IF NOT EXISTS idx_vreq_profile ON video_requests(profile_id);
CREATE INDEX IF NOT EXISTS idx_vreq_status  ON video_requests(status);
CREATE INDEX IF NOT EXISTS idx_vreq_title   ON video_requests(kind, tmdb_id);

-- significant lifecycle events per request for expandable request history (#2416)
CREATE TABLE IF NOT EXISTS video_request_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  INTEGER NOT NULL,
    event_type  TEXT NOT NULL,                     -- submitted | approved | declined | modified | download_started | available | searched | found (#2467)
    actor_id    INTEGER,
    actor_name  TEXT,
    source      TEXT,                              -- soulsync | seerr | system
    details     TEXT,
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_vreq_events_req ON video_request_events(request_id);

-- a seerr request soulsync handled (#2324): seerr's webhook sends each request
-- once per event, and soulsync answers each seerr request id once. what it
-- told seerr back (approved / declined, partial / available) is kept so it is
-- said once and the webhooks it causes are known as soulsync's own.
CREATE TABLE IF NOT EXISTS seerr_request_links (
    seerr_request_id    INTEGER PRIMARY KEY,
    seerr_media_id      INTEGER,                   -- seerr's media id, for its media status
    kind                TEXT NOT NULL,             -- movie | show
    tmdb_id             INTEGER NOT NULL,
    profile_id          INTEGER,                   -- the profile it was asked as
    soulsync_request_id INTEGER,                   -- video_requests.id while it waits for an admin
    seasons             TEXT,                      -- json list asked for, NULL = every season
    all_seasons         INTEGER NOT NULL DEFAULT 1,-- the seasons asked are the whole show
    is4k                INTEGER NOT NULL DEFAULT 0,
    notification_type   TEXT,                      -- the webhook event it came in on
    requester           TEXT,                      -- seerr's name for who asked
    outcome             TEXT NOT NULL,             -- processing | added | waiting | exists | refused | gone
    seerr_status        INTEGER,                   -- seerr's request status: 1 pending, 2 approved, 3 declined
    pushed_decision     TEXT,                      -- approved | declined, said to seerr
    pushed_media        TEXT,                      -- partial | available, said to seerr
    told_available_at   TIMESTAMP,                 -- first time seerr was told available (#2516)
    checked_at          TIMESTAMP,                 -- last time its availability was read back (#2516)
    created_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_seerr_links_outcome ON seerr_request_links(outcome);

-- every request a profile filed, kept when the request row is withdrawn or
-- cleared from the history: the request limit counts asks from here, so
-- deleting your own rows doesn't hand the asks back (v73)
CREATE TABLE IF NOT EXISTS video_request_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id  INTEGER NOT NULL,
    request_id  INTEGER UNIQUE,                  -- the video_requests row it was (gone or not)
    kind        TEXT,                            -- movie | show | episode | youtube (v75)
    created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_vreq_log_profile ON video_request_log(profile_id, created_at);

CREATE TABLE IF NOT EXISTS video_issues (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    profile_id     INTEGER NOT NULL DEFAULT 1,
    reporter_name  TEXT,
    entity_type    TEXT NOT NULL,                  -- movie | show | episode
    entity_id      TEXT NOT NULL,                  -- library row id (string)
    category       TEXT NOT NULL,
    title          TEXT NOT NULL,
    description    TEXT,
    snapshot_data  TEXT DEFAULT '{}',
    status         TEXT NOT NULL DEFAULT 'open',   -- open | in_progress | resolved | dismissed
    priority       TEXT NOT NULL DEFAULT 'normal', -- low | normal | high
    admin_response TEXT,
    resolved_by    INTEGER,
    resolved_at    TIMESTAMP,
    created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_vissues_profile ON video_issues(profile_id);
CREATE INDEX IF NOT EXISTS idx_vissues_status  ON video_issues(status);
CREATE INDEX IF NOT EXISTS idx_vissues_entity  ON video_issues(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_vissues_created ON video_issues(created_at);

-- Fresh Releases match cache — one row per EXT.to release detail page.
-- The board refresh (the hourly video_extto_fresh_refresh automation, or the
-- tab's Refresh button — same code either way) enriches every row from its own
-- detail page, and each of those costs its own Cloudflare challenge. The board
-- turns over slowly, so a release that was there an hour ago is served from
-- here for free and only genuinely new ones are fetched. That is what makes an
-- hourly cadence affordable; without it every run would re-pay for the whole
-- board. Keyed by detail URL because that is what identifies a release, and it
-- is what the board rows carry.
CREATE TABLE IF NOT EXISTS video_extto_cache (
    url        TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,                  -- parsed detail facts (JSON)
    fetched_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_extto_cache_at ON video_extto_cache(fetched_at);

-- Manual library matches ("I have this"). The auto-matcher keys library rows
-- by tmdb_id, and sometimes it whiffs — a show sits in the library with a
-- NULL or wrong tmdb_id while TMDB insists you own nothing (Australian
-- Survivor: almost every season on disk, "not in library" on the detail
-- page). This table records the user's explicit override: TMDB id X IS
-- library row Y. Consulted FIRST by library_id_for_tmdb(_s), so the user's
-- word beats both the row's own tmdb_id and any future re-match. Survives
-- rescans — nothing but the user (or an explicit unlink) clears it.
CREATE TABLE IF NOT EXISTS video_manual_matches (
    kind       TEXT NOT NULL CHECK (kind IN ('movie', 'show')),
    tmdb_id    INTEGER NOT NULL,
    library_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id)
);
CREATE INDEX IF NOT EXISTS idx_manual_matches_library ON video_manual_matches(library_id);

-- Subtitle wanted queue ("Replace Bazarr", Phase 1). One row per video ×
-- language × flags: what the import hook tried (or still needs) to fetch from
-- the subtitle providers. A miss is a durable 'failed' row — not a silent
-- no-op — so Phase 2's retry loop can pick it back up (a miss when NO provider
-- was even configured stays 'wanted', attempts untouched, so it retries once
-- a key is added). video_kind is
-- 'movie' | 'episode' (movies.id | episodes.id) once the library row exists;
-- a fresh import has no library row yet (the scanner ingest creates it after
-- the file lands), so those rows key on the download instead
-- ('download', video_downloads.id). Per-item language overrides are rows with
-- user_set=1 (written by the Phase 4 settings UI — the import hook only ever
-- creates user_set=0 rows, and treats ONLY user_set=1 rows as an override:
-- when no user-set row exists for the video it refreshes from the CURRENT
-- subtitle_langs, so changing the global list takes effect on re-grab.
-- Pre-existing user_set=0 rows for languages no longer wanted are left alone,
-- not deleted.)
-- PHASE 2: rows keyed ('download', video_downloads.id) are never reconciled
-- once the scanner ingest creates the library row (movies.id / episodes.id) —
-- a later successful library-keyed resolution would create a DUPLICATE set of
-- rows for the same video. Phase 2 must re-key (or clean up) download-keyed
-- rows once the library row exists.
CREATE TABLE IF NOT EXISTS subtitle_wanted (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_kind TEXT NOT NULL,        -- 'movie' | 'episode' | 'download'
    video_id INTEGER NOT NULL,       -- movies.id | episodes.id | video_downloads.id
    language TEXT NOT NULL,          -- 'en'
    hi INTEGER NOT NULL DEFAULT 0,
    forced INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'wanted',  -- wanted | fetching | have | failed
    user_set INTEGER NOT NULL DEFAULT 0,    -- 1 = per-item override (Phase 4 UI)
    attempts INTEGER NOT NULL DEFAULT 0,
    last_attempt_at TEXT,
    last_upgrade_check_at TEXT,      -- Phase 3: upgrade loop re-check cooldown
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(video_kind, video_id, language, hi, forced)
);
CREATE INDEX IF NOT EXISTS idx_subtitle_wanted_status ON subtitle_wanted(status);

-- ── "Replace Bazarr" Phase 2: fetch history + per-provider daily quota ───────
CREATE TABLE IF NOT EXISTS subtitle_fetch_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_kind TEXT NOT NULL,        -- 'movie' | 'episode' | 'download'
    video_id INTEGER NOT NULL,
    language TEXT NOT NULL,
    hi INTEGER NOT NULL DEFAULT 0,
    forced INTEGER NOT NULL DEFAULT 0,
    provider TEXT NOT NULL,          -- provider id, or '' when no provider was tried
    candidate_title TEXT,            -- best candidate's title, if any
    score REAL,                      -- best candidate's score, if any
    outcome TEXT NOT NULL,           -- 'downloaded' | 'miss' | 'below_threshold' | 'error'
    attempted_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_subtitle_fetch_history_video
    ON subtitle_fetch_history(video_kind, video_id);
CREATE INDEX IF NOT EXISTS idx_subtitle_fetch_history_attempted
    ON subtitle_fetch_history(attempted_at);

CREATE TABLE IF NOT EXISTS subtitle_quota (
    provider TEXT NOT NULL,
    day TEXT NOT NULL,               -- YYYY-MM-DD (UTC)
    used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, day)
);

-- ── "Replace Bazarr" Phase 3: per-movie/per-show subtitle language overrides ──
-- Policy vs state separation (see VideoDatabase.subtitle_override_set): the
-- override is POLICY ("this show wants en+es"); subtitle_wanted rows are
-- per-video×language fetch state. A show-level override must not require
-- materializing per-episode wanted rows, and clearing is a single-row delete.
CREATE TABLE IF NOT EXISTS subtitle_overrides (
    kind TEXT NOT NULL,              -- 'movie' | 'show'
    item_id INTEGER NOT NULL,        -- movies.id | shows.id
    languages TEXT NOT NULL,         -- JSON array of language codes, e.g. '["en","es"]'
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (kind, item_id)
);

-- ── ai subtitles (v81) ──
-- whisper transcription jobs, off the subtitle worker's cycle: one row per
-- video x language, highest priority first (someone waiting in the player
-- beats a library backfill). a running row left by a restart goes back to
-- queued and resumes from its checkpoint.
CREATE TABLE IF NOT EXISTS subtitle_ai_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_kind TEXT NOT NULL,          -- 'movie' | 'episode'
    video_id INTEGER NOT NULL,
    language TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'auto',  -- auto | on_demand | library
    priority INTEGER NOT NULL DEFAULT 20,
    state TEXT NOT NULL DEFAULT 'queued', -- queued | running | paused | done | failed | cancelled | no_match | discarded
    progress REAL NOT NULL DEFAULT 0,
    stage TEXT,
    eta_seconds INTEGER,
    error TEXT,
    model TEXT,
    device TEXT,
    spoken_language TEXT,
    task TEXT,                         -- transcribe | translate
    confidence REAL,
    verdict TEXT,                      -- ok | low | discard
    output_path TEXT,
    duration_seconds REAL,
    created_by INTEGER,                -- the profile that asked (NULL = the system)
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_subtitle_ai_jobs_state ON subtitle_ai_jobs(state, priority, id);
CREATE INDEX IF NOT EXISTS idx_subtitle_ai_jobs_video ON subtitle_ai_jobs(video_kind, video_id);
CREATE INDEX IF NOT EXISTS idx_subtitle_ai_jobs_output ON subtitle_ai_jobs(output_path);

-- the subtitle delay a profile set for one subtitle of one file (v81). the
-- web player and the app both read and write it. sub_key is the sidecar's
-- file name or "s<n>" for a track inside the file; sub_sig is its size and
-- mtime when saved, so a replaced subtitle starts back at 0.
CREATE TABLE IF NOT EXISTS subtitle_delays (
    profile_id INTEGER NOT NULL,
    video_path TEXT NOT NULL,
    sub_key TEXT NOT NULL,
    sub_sig TEXT NOT NULL DEFAULT '',
    delay_ms INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (profile_id, video_path, sub_key)
);

-- ── scene numbering (TMDB vs TVDB) ──
-- the wishlist numbers episodes the TMDB way, the scene names releases the
-- TVDB way, and for ~40% of wanted episodes they disagree (60 Minutes S59E25
-- is TVDB S58E48). one row per TVDB season: its episodes with air dates, so the
-- drain can map an episode by air date without asking TVDB per search.
CREATE TABLE IF NOT EXISTS tvdb_episode_cache (
    tvdb_id INTEGER NOT NULL,
    season_number INTEGER NOT NULL,
    episodes TEXT NOT NULL,          -- JSON [[episode_number, "YYYY-MM-DD"], ...]
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (tvdb_id, season_number)
);

-- the number the scene, the indexers and the subtitle sites use for an episode
-- of a season SoulSync keeps the way the media server numbers it. Jujutsu
-- Kaisen is one TMDB season of 59; a server that numbers its files that way
-- keeps the one season, and S01E48 is still only ever released as S03E01
-- (Thibs). written by the episode sync, read by search and subtitles.
CREATE TABLE IF NOT EXISTS episode_scene_numbers (
    show_id INTEGER NOT NULL,
    season_number INTEGER NOT NULL,
    episode_number INTEGER NOT NULL,
    scene_season INTEGER NOT NULL,
    scene_episode INTEGER NOT NULL,
    PRIMARY KEY (show_id, season_number, episode_number)
);

-- ── a show kept in another season order (#3224) ──
-- by the show's TMDB id, not its row: a media server can give a show a new
-- id, and one show can sit in two libraries. counts while shows has it.
-- core/video/season_order.py reads and writes it.
CREATE TABLE IF NOT EXISTS show_season_orders (
    tmdb_id  INTEGER PRIMARY KEY,
    order_id TEXT NOT NULL,          -- a TMDB episode group, 'tvdb:dvd', or '' while the usual order is put back
    name     TEXT NOT NULL DEFAULT '',
    rows     TEXT NOT NULL,          -- JSON [[season, episode, tmdb s, e, release s, e, air date, in the order], ...]
    seasons  TEXT,                   -- JSON {season: its name}
    before   TEXT,                   -- JSON: the numbers, seasons and server setting it had in the usual order
    run      TEXT,                   -- JSON: a change that is being made or waits for the media server
    read_at  TEXT,
    newer    INTEGER NOT NULL DEFAULT 0   -- TMDB or TVDB changed the order since
);

-- how far a change's file moves are, apart from the long row above: written
-- before every move, so one cut off by a crash can be put back
CREATE TABLE IF NOT EXISTS show_season_order_steps (
    tmdb_id INTEGER PRIMARY KEY,
    step    INTEGER NOT NULL DEFAULT 0
);

-- ── series type for shows not in any library yet ──
-- a show's series type normally comes from its library row (set by hand, or
-- the show sits in a library marked anime). a show that is followed, wished
-- or approved before it is owned has no row, so its type lives here, keyed
-- by TMDB id: suggested from TMDB when it is first followed (source 'tmdb')
-- or chosen by an admin (source 'user'). once the show is scanned into a
-- library the library row decides and this row is no longer read.
CREATE TABLE IF NOT EXISTS show_type_hints (
    tmdb_id INTEGER PRIMARY KEY,
    series_type TEXT NOT NULL,       -- standard | daily | anime
    source TEXT NOT NULL,            -- tmdb | user
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ── airing auto-wishlist receipts ──
-- one row per episode the airing automation has already offered to a
-- profile's wishlist. the run looks back a week every time (episodes that
-- reach TMDB on or after their air date, or a slot the server slept through),
-- and this is what stops it re-adding an episode the user deleted.
CREATE TABLE IF NOT EXISTS video_airing_offers (
    profile_id INTEGER NOT NULL,
    tmdb_id INTEGER NOT NULL,
    season_number INTEGER NOT NULL,
    episode_number INTEGER NOT NULL,
    offered_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (profile_id, tmdb_id, season_number, episode_number)
);

-- ── per-profile watch state (#1941) ──
-- the server scan reads watch state through the server account, so the
-- play_count / last_viewed_at / view_offset_ms columns on movies and episodes
-- are the server owner's. a profile linked to its own media-server account
-- keeps its own copy here, filled with that account's token, so members see
-- their own resume points and watched marks instead of the owner's. a profile
-- with no linked account has no rows and no watch state. server neutral: plex
-- fills it today, jellyfin can fill it the same way.
CREATE TABLE IF NOT EXISTS video_watch_state (
    profile_id INTEGER NOT NULL,
    kind TEXT NOT NULL,              -- movie | episode
    item_id INTEGER NOT NULL,        -- movies.id | episodes.id
    play_count INTEGER NOT NULL DEFAULT 0,
    last_viewed_at TEXT,
    view_offset_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (profile_id, kind, item_id)
);

-- ── the same title on a second media server (core/video/server_links.py) ──
-- the library's rows belong to the video server. with plex AND jellyfin
-- connected, the other server's item for each movie, show and episode is
-- kept here: its id there, and the watch state both sides had when they were
-- last compared, so a change on either one can be told from no change and
-- carried to the other. additive: nothing reads it unless linking is on.
CREATE TABLE IF NOT EXISTS video_server_links (
    kind TEXT NOT NULL,               -- movie | show | episode
    item_id INTEGER NOT NULL,         -- movies.id | shows.id | episodes.id
    server_source TEXT NOT NULL,      -- the OTHER server: plex | jellyfin
    server_id TEXT NOT NULL,          -- the item's id there
    their_play_count INTEGER,         -- that server's watch state at the last compare
    our_play_count INTEGER,           -- the library row's, at the last compare
    last_viewed_at TEXT,
    seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, item_id, server_source)
);
CREATE INDEX IF NOT EXISTS idx_video_server_links_server
    ON video_server_links(server_source, kind, server_id);

-- ── file changes (the library manager's history and undo) ──
-- one row per file a person renamed, moved, deleted or filed under another
-- episode. enough is kept to put it back: where it was, where the recycle
-- folder holds it, and the library row a delete dropped.
CREATE TABLE IF NOT EXISTS video_file_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL DEFAULT (datetime('now')),
    action TEXT NOT NULL,            -- rename | move | delete | reassign
    kind TEXT,                       -- movie | show
    item_id INTEGER,                 -- movies.id | shows.id
    title TEXT,
    label TEXT,                      -- S01E02, or the file name
    file_id INTEGER,
    from_path TEXT,
    to_path TEXT,
    from_stored TEXT,                -- the server's view of from_path
    to_stored TEXT,                  -- the server's view of where the change left it
    trash_path TEXT,                 -- a delete: where the recycle folder holds it
    from_episode_id INTEGER,
    to_episode_id INTEGER,
    snapshot TEXT,                   -- a delete: the media_files row, as json
    batch TEXT,                      -- one bulk run, undone together
    undone_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vfc_title ON video_file_changes(kind, item_id, id);

-- When each source was last asked about one title (v71). A title's page reads
-- from this database, then asks the sources that have gone stale: the media
-- server for its files and watch state, the metadata provider for what changed
-- since it was matched, and the ratings. One row per title per source.
CREATE TABLE IF NOT EXISTS video_title_freshness (
    kind        TEXT NOT NULL,            -- movie | show
    item_id     INTEGER NOT NULL,
    source      TEXT NOT NULL,            -- server | metadata | ratings
    checked_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, item_id, source)
);

-- the names a title is known by, for the library's display title (#2367):
-- the original-language one and each country's. filled from tmdb in the
-- background; the server's own title stays in movies/shows.title
CREATE TABLE IF NOT EXISTS video_title_names (
    kind        TEXT NOT NULL,            -- movie | show
    tmdb_id     INTEGER NOT NULL,
    original    TEXT,
    regional    TEXT,                     -- JSON {"FR": ["Dragons", ...]}
    fetched_at  TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (kind, tmdb_id)
);

-- ── Shelf Life ──
-- the Shelf Life maintenance job's result per title: a 0-100 score (NULL when
-- a gate protects the title), the gate, each signal's value and the reasons in
-- plain words. rewritten for a kind on every run; the library and detail pages
-- only read it, they never score.
CREATE TABLE IF NOT EXISTS video_shelf_life (
    kind TEXT NOT NULL,              -- movie | show
    item_id INTEGER NOT NULL,        -- movies.id | shows.id
    score INTEGER,
    gate TEXT,
    signals_json TEXT NOT NULL DEFAULT '{}',
    reasons_json TEXT NOT NULL DEFAULT '[]',
    size_bytes INTEGER,
    scored_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (kind, item_id)
);

-- titles an admin marked Keep: Shelf Life never scores or flags them. keyed by
-- tmdb id, not the row id, so a server re-key (a fresh row for the same title)
-- doesn't drop the mark.
CREATE TABLE IF NOT EXISTS video_shelf_life_keep (
    kind TEXT NOT NULL,              -- movie | show
    tmdb_id INTEGER NOT NULL,
    set_by INTEGER,
    set_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (kind, tmdb_id)
);

-- ── home videos (v77) ──
-- clips from a camera or a phone: a server's "home videos" / "other videos"
-- library or a folder on disk. never looked up, matched or renamed. the
-- user_* columns are the person's own edits and a rescan never touches them;
-- a file gone from disk is marked missing_since, never deleted on the first
-- miss. sort_at is the date that orders everything: the user's filmed date,
-- else the one read from the clip, else when it was added.
CREATE TABLE IF NOT EXISTS home_videos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,              -- disk | plex | jellyfin
    source_key TEXT NOT NULL,          -- disk: the file's path; a server: its item id
    root TEXT NOT NULL,                -- the folder or server library it is in
    folder TEXT NOT NULL DEFAULT '',   -- its folder under the root: the album
    album_key TEXT NOT NULL DEFAULT '',
    path TEXT,                         -- the file (as the server sees it, for a server's)
    stream_key TEXT,                   -- plex: the part key to relay
    size_bytes INTEGER,
    mtime REAL,
    title TEXT,
    user_title TEXT,
    camera_at TEXT,                    -- the clip's own creation time (ffprobe)
    server_at TEXT,                    -- the date the media server gave it
    filmed_at TEXT,                    -- local wall time, YYYY-MM-DDTHH:MM:SS
    filmed_source TEXT,                -- camera | name | server | file | added
    user_filmed_at TEXT,
    sort_at TEXT,
    duration_s REAL,
    width INTEGER,
    height INTEGER,
    video_codec TEXT,
    audio_codec TEXT,
    work_state INTEGER NOT NULL DEFAULT 1,  -- 1 needs a look with ffprobe + a picture, 2 a picture, 0 done
    work_tries INTEGER NOT NULL DEFAULT 0,
    probed_at TEXT,
    thumb_path TEXT,
    thumb_at_s REAL,
    user_thumb_at_s REAL,
    notes TEXT,
    added_at TEXT NOT NULL DEFAULT (datetime('now')),
    seen_at TEXT,
    missing_since TEXT,
    UNIQUE (source, source_key)
);
CREATE INDEX IF NOT EXISTS idx_home_videos_root_sort ON home_videos(root, sort_at);
CREATE INDEX IF NOT EXISTS idx_home_videos_album ON home_videos(album_key, sort_at);
CREATE INDEX IF NOT EXISTS idx_home_videos_work ON home_videos(work_state) WHERE work_state > 0;

-- skip markers (v79): intro / credits / recap / preview / commercial spans of
-- a file. one row per (file, kind, source), except commercials: a file has as
-- many breaks as it has (an .edl from comskip or a dvr lists each), so those
-- are many rows. core/video/markers/store.py keeps the one-per-source rule for
-- the rest. the player shows the best source per kind: user > sidecar (.edl) >
-- detected > server (plex / jellyfin) > chapter names (read live, never stored)
CREATE TABLE IF NOT EXISTS video_segments (
    id             INTEGER PRIMARY KEY,
    media_file_id  INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
    kind           TEXT    NOT NULL,          -- intro | credits | recap | preview | commercial
    start_s        REAL    NOT NULL,
    end_s          REAL    NOT NULL,
    source         TEXT    NOT NULL,          -- user | sidecar | detected | plex | jellyfin
    confidence     REAL,                      -- 0..1, detected only
    extra          TEXT,                      -- json: post_credits [start, end], how it was found
    edited_by      INTEGER,                   -- the profile that set a user marker
    created_at     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_video_segments_file ON video_segments(media_file_id);

-- a marker an admin removed: every automatic source of that kind stays
-- hidden for the file, so a rescan or a re-detect can't bring it back
CREATE TABLE IF NOT EXISTS video_segment_suppressions (
    media_file_id  INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
    kind           TEXT    NOT NULL,
    created_at     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_file_id, kind)
);

-- audio fingerprints (chromaprint, or soulsync's own when fpcalc is missing)
-- of a file's head, tail and (recaps, opt in) whole body, plus a 75 Hz
-- loudness envelope for edges finer than a fingerprint step. kept so a new
-- episode compares against its season without decoding the others again
CREATE TABLE IF NOT EXISTS video_audio_fingerprints (
    media_file_id    INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
    region           TEXT    NOT NULL,        -- head | tail | body
    algo             TEXT    NOT NULL,        -- chromaprint | soulsync
    offset_s         REAL    NOT NULL,        -- where the region starts in the file
    step_s           REAL    NOT NULL,        -- seconds per fingerprint item
    fp               BLOB    NOT NULL,        -- little-endian uint32s
    envelope         BLOB,                    -- uint8 loudness, 75 per second
    analyzer_version INTEGER NOT NULL,
    created_at       TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (media_file_id, region)
);

-- one row per (file, task): what the marker job did, so it resumes where it
-- was and never retries a broken file forever
CREATE TABLE IF NOT EXISTS video_analysis_state (
    media_file_id    INTEGER NOT NULL REFERENCES media_files(id) ON DELETE CASCADE,
    task             TEXT    NOT NULL,        -- markers | server | sidecar
    status           TEXT    NOT NULL DEFAULT 'pending',  -- pending | running | done | failed
    attempts         INTEGER NOT NULL DEFAULT 0,
    priority         INTEGER NOT NULL DEFAULT 0,          -- "find now" and first plays jump the queue
    last_error       TEXT,
    result           TEXT,                    -- json the matcher reads (visual credits, duration)
    file_sig         TEXT,                    -- size:mtime the result was made from
    analyzer_version INTEGER,
    heartbeat        REAL,
    analyzed_at      TEXT,
    PRIMARY KEY (media_file_id, task)
);
CREATE INDEX IF NOT EXISTS idx_video_analysis_queue ON video_analysis_state(task, status, priority);

-- an .edl soulsync wrote: only these are ever rewritten. a user's own is
-- read, never touched
CREATE TABLE IF NOT EXISTS video_marker_sidecars (
    media_file_id  INTEGER PRIMARY KEY REFERENCES media_files(id) ON DELETE CASCADE,
    path           TEXT    NOT NULL,
    size_bytes     INTEGER,
    mtime          REAL,
    written_at     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- stream folders (v90, #2565): every .strm and every symlink to a video file
-- under the folders set as stream folders, matched to a library movie or
-- episode. read only: soulsync never writes those folders. state is ok,
-- empty (a .strm with nothing in it), unsupported (a link scheme the player
-- can't play), unreachable (a link to nothing) or unmatched (no library title)
CREATE TABLE IF NOT EXISTS video_stream_links (
    id             INTEGER PRIMARY KEY,
    path           TEXT NOT NULL UNIQUE,
    link_type      TEXT NOT NULL,             -- strm | link
    kind           TEXT NOT NULL,             -- movie | episode
    tmdb_id        INTEGER,                   -- the movie's, or the episode's show's
    title          TEXT,
    year           INTEGER,
    season_number  INTEGER,
    episode_number INTEGER,
    movie_id       INTEGER,
    episode_id     INTEGER,
    target         TEXT,                      -- the url in the .strm, or where the link goes
    state          TEXT NOT NULL,
    error          TEXT,
    checked_at     REAL
);
CREATE INDEX IF NOT EXISTS idx_video_stream_links_movie   ON video_stream_links(movie_id);
CREATE INDEX IF NOT EXISTS idx_video_stream_links_episode ON video_stream_links(episode_id);
CREATE INDEX IF NOT EXISTS idx_video_stream_links_tmdb    ON video_stream_links(kind, tmdb_id);

-- ── what stops a wished title grabbing forever (#2838, core/video/acq_guard.py) ──
-- one row per wished movie or episode, keyed like "episode:<show tmdb>:<s>:<e>":
-- how many downloads it started, when the last one started, and why it stopped
CREATE TABLE IF NOT EXISTS video_wish_attempts (
    wish_key     TEXT PRIMARY KEY,
    grabs        INTEGER NOT NULL DEFAULT 0,
    last_grab_at REAL,
    stopped_at   REAL,
    stop_reason  TEXT,
    updated_at   REAL
);
-- the releases already grabbed for a wish: never grabbed for it again
CREATE TABLE IF NOT EXISTS video_wish_blocklist (
    wish_key   TEXT NOT NULL,
    entry      TEXT NOT NULL,             -- hash:<info hash> | rel:<release name> | slsk:<user>|<file>
    release    TEXT,
    reason     TEXT,
    created_at REAL,
    PRIMARY KEY (wish_key, entry)
);
-- every automatic grab, for the breaker (N grabs in M minutes pauses them)
CREATE TABLE IF NOT EXISTS video_grab_log (
    id       INTEGER PRIMARY KEY,
    at       REAL NOT NULL,
    wish_key TEXT,
    release  TEXT
);
CREATE INDEX IF NOT EXISTS idx_video_grab_log_at ON video_grab_log(at);
-- a finished download whose files couldn't be found or placed: its wish is
-- not searched again while it waits, and its import is tried again a few times
CREATE TABLE IF NOT EXISTS video_import_parked (
    download_id   INTEGER PRIMARY KEY,
    wish_keys     TEXT NOT NULL,          -- json list of the wish keys it covers
    retries       INTEGER NOT NULL DEFAULT 0,
    next_retry_at REAL,
    last_error    TEXT,
    created_at    REAL
);
