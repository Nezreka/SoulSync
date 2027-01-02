"""SoulSync — VIDEO side database (database/video_library.db).

ISOLATION CONTRACT: this module owns a SEPARATE SQLite file from the music
library and imports NOTHING from the music database layer. Music code never
imports this; this never imports music. A migration bug, corruption, or reset
here cannot touch music data, and the two never contend for the same write lock.

Conventions mirror database/music_database.py on purpose (so the two feel the
same operationally) — WAL journal, foreign keys ON, a 30s busy timeout, Row
factory, a once-per-process init guard, and PRAGMA user_version as a schema
backstop — but the implementations are independent.

The schema itself lives alongside this file in video_schema.sql and is executed
verbatim on first init.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from database import connection_pool
from utils.logging_config import get_logger

logger = get_logger("video_database")

# the same name and this many exact bytes is the same video file. a tiny file
# (a sample, a stub) could match by chance; a film or an episode can't (#2642)
_SAME_FILE_MIN_BYTES = 10 * 1024 * 1024

# Library Maintenance recurrence: how long a resolved finding keeps
# suppressing a re-raise of the same problem (music's repair worker uses
# the same window). Covers fixes that land asynchronously; past it, a
# problem a scan still sees is real news again. See repair_create_finding.
_RESOLVED_RECURRENCE_GRACE_DAYS = 7

# user_action written by repair_dismiss_absent when a scan retires a
# pending finding the library no longer produces. That is the SYSTEM
# closing a finding, not a user dismissal — repair_create_finding tells
# the two apart by this exact value, so it lives in one place.
_SUPERSEDED_BY_SCAN_ACTION = "superseded by a newer scan"


def _publish_video_event(event_type: str, data: dict, owner=None) -> None:
    """Relay a library change to the video automation event bus. The DB layer is
    the one spine every wishlist/watchlist write flows through, so publishing
    here means no caller can forget. Lazy import; a missing forwarder (tests,
    early startup) makes it a no-op — never disturbs the write itself.
    ``owner`` is the profile whose list changed (an admin approving a request
    writes the requester's wishlist: the event is the requester's)."""
    try:
        from core.video.download_events import owned, publish
        publish(event_type, owned(data, owner))
    except Exception:   # noqa: BLE001
        logger.debug("video event publish failed for %s", event_type, exc_info=True)


def _event_picture(url) -> dict:
    """the poster for a note (#2941), when it's an address others can open"""
    url = str(url or "").strip()
    return {"image_url": url} if url.startswith(("http://", "https://")) else {}


def _event_episode(episodes, added: int) -> dict:
    """season and episode for a note: both when it's one episode, the season
    alone when they're all from it"""
    seasons = {e.get("season_number") for e in episodes if isinstance(e, dict)}
    if len(seasons) != 1 or None in seasons:
        return {}
    out = {"season": seasons.pop()}
    if added == 1 and len(episodes) == 1:
        out["episode"] = episodes[0].get("episode_number")
    return out


# Bump when video_schema.sql changes in a way worth recording. Stored in
# PRAGMA user_version as a backstop indicator (nothing gates on it yet).
from core.video.wishlist_backoff import due_sql as _due_sql, retry_delay_hours as _retry_delay_hours


def _load_snapshot(raw):
    """The stored per-source snapshot, or None. A corrupt blob is not worth an
    error on a page of wishlist rows - it just means no diagnostics for that one."""
    if not raw:
        return None
    try:
        out = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return out if isinstance(out, dict) else None


def _yt_skip_reason(state) -> str | None:
    """One sentence for a wished YouTube video that isn't downloading, or None
    when nothing is holding it back. Mirrors the movie/TV rows' last_refusal."""
    if not isinstance(state, dict) or not state:
        return None
    if state.get("permanent"):
        return "Unavailable — deleted, private or members-only"
    attempts = int(state.get("attempts") or 0)
    if not attempts:
        return None
    wait = _retry_delay_hours(int(state.get("strikes") or 0))
    since = state.get("hours_since_last")
    if wait and since is not None and float(since) < wait:
        return ("%d failed attempt%s — waiting %dh before the next try"
                % (attempts, "" if attempts == 1 else "s", wait))
    return "%d failed attempt%s — will try again on the next run" % (
        attempts, "" if attempts == 1 else "s")

SCHEMA_VERSION = 98   # v98: video_file_loudness.looks (a film's loudness from a few short looks, until the whole of it is measured); v97: video_requests.follow (whether a show asked for also joins the watchlist, #3082); v96: movies.library_name (the server library a movie is in, as shows have) + collection_conversions (a collection given a rule to follow, and what it was before, #2966); v95: collection_definitions.shelf (the group a collection was put in by hand) + collection_server_order (the server's own collections in its order, its separators read as headings, #2942); v94: media_files bit_depth + pix_fmt + interlaced + video_bitrate_kbps (the converter's probed facts, kept across restarts and same-size rescans, #2873); v93: shows.pack_numbering (a show whose packs are numbered by another TMDB order, translated on import, #2861); v92: video_wish_attempts + video_wish_blocklist + video_grab_log + video_import_parked (a wished title's attempt budget, the releases it already grabbed, the breaker's grab count, and finished downloads waiting on an import retry, #2838); v91: video_downloads.cleared_at (a cleared torrent the seeding sweep still owes a removal, #2825); v90: video_stream_links (.strm files and stream symlinks under the stream folders, #2565); v89: video_leaving_rules + video_leaving_soon (rules put titles on a dated Leaving Soon list, then act, #2503); v88: video_file_libraries + video_title_memberships (a title is in every library its files sit in, each file follows its own library, #2501) + video_downloads.slow_since (the slow-download rule, #2502); v87: video_preview_thumbs (the background preview thumbnail job's record, by file name + size); v86: video_requests metadata (source, requested_seasons, target_library_id/name, approved_by_name, modified_by/name/at) + video_request_events timeline (#2416); v85: collection_definitions.show_on_home + show_in_guide (a collection's own home row and guide channel, NULL = the default) and the chart presets named by kind; v84: collection_members (each collection's library members, resolved ahead for the player); v83: video_downloads.client_id + routing_key (the download client instance a grab went to, and the library routing its completed path is read by, #2336); v82: video_title_names (the names a title is known by, for the display title, #2367); v81: subtitle_ai_jobs (the ai subtitle queue) + subtitle_delays (a profile's delay per subtitle file); v80: video_file_loudness (each file's measured loudness, for the player's video levelling); v79: skip markers (video_segments, suppressions, audio fingerprints, analysis state, written .edl sidecars; existing libraries don't write .edl until switched on); v78: seerr_request_links (seerr in front, soulsync behind it in place of radarr and sonarr, #2324); v77: home_videos (a player library of clips from a camera or phone, never looked up); v76: video_requests.acquisition + video_wishlist.awaiting_selection (an approved request held for a release pick, #2199); v75: video_request_log.kind (music, movies and TV each have their own request limit); v74: quality_profiles.media_type (movie | tv | NULL = both, #2168); v73: video_request_log (the request limit counts asks, not surviving rows) + video_downloads/video_download_history.profile_id (who started a grab); v72: idx_episodes_summary (the library manager sums a show up from the index alone); v71: video_title_freshness (when each source was last asked about a title, for the detail page refresh); v70: video_file_changes (file history and undo) + movies/shows.hands_off (the padlock: automation leaves the title and its files alone); v69: episode_scene_numbers (a lumped anime season the server numbers TMDB's way is searched by its split numbers) + re-sync those shows; v68: re-sync anime whose split the anime map's stale or early entries held back (Dandadan, Apothecary Diaries, Tokyo Revengers); v67: video_wishlist.filed_library_id (the library a wish files into, for the wanted list's library filter, #2029); v66: second copies in another library (video_title_copies, video_library_id on wishlist / downloads / movies / shows, the movie wishlist unique per library, #2029); v65: video_libraries + video_title_libraries (#2029, the main and 4K folders become libraries); v64: re-sync anime TMDB lumped that AniList splits; v63: video_title_profiles (a quality profile picked for a title before it lands); v62: video_watch_state (per-profile watch state, #1941); v61: anime layer (anime_id_map, video_anime, anilist by id, on for everyone once); v60: media_files audio/subtitle languages (#Thibs language tags); v59: re-sync shows left with day-apart lumped-season rows; v58: video_airing_offers (airing auto-wishlist receipts); v57: video_repair_findings.last_error + video_repair_job_runs.error_text (findings parity); v56: re-sync shows TMDB lumped into one season (tvdb regroup); v54: shows.library_name + show_type_hints (anime by library); v53: tvdb_episode_cache (scene numbering); v52: subtitle_overrides ("Replace Bazarr" Phase 3); v51: subtitle_fetch_history + subtitle_quota ("Replace Bazarr" Phase 2); v50: subtitle_wanted ("Replace Bazarr" subtitle wanted queue); v49: per-profile video_watchlist/video_wishlist isolation; v48: video_manual_matches ("I have this" manual library links); v47: video_extto_cache (Fresh Releases match cache); v46: media_files format facts (channels/HDR/Atmos badges); v45: per-episode watch state + resume offsets (Continue Watching); v44: video_wishlist.search_attempts/last_search_at

_DEFAULT_DB_PATH = "database/video_library.db"


def _watch_cols(alias: str, kind: str, watcher):
    """(join, play_count, last_viewed_at, view_offset_ms) SQL for reading one
    table alias's watch state (#1941).

    ``watcher`` None reads the shared columns, which the scan fills through the
    server account, so they are the server owner's own. A profile id reads that
    profile's rows in video_watch_state instead; a profile with no rows reads
    as nothing watched. The id is an int, so it is inlined rather than bound,
    which keeps every caller's parameter order as it was."""
    if watcher is None:
        return ("", f"{alias}.play_count", f"{alias}.last_viewed_at",
                f"{alias}.view_offset_ms")
    w = f"ws_{alias}"
    join = (f" LEFT JOIN video_watch_state {w} ON {w}.profile_id = {int(watcher)} "
            f"AND {w}.kind = '{kind}' AND {w}.item_id = {alias}.id")
    return join, f"{w}.play_count", f"{w}.last_viewed_at", f"{w}.view_offset_ms"


def _show_watched_sql(alias: str, watcher) -> str:
    """how many of a show's episodes count as watched: the stored roll-up for
    the shared state, a count of the profile's own episode rows otherwise."""
    if watcher is None:
        return f"{alias}.watched_episodes"
    return ("(SELECT COUNT(*) FROM video_watch_state ws JOIN episodes we ON we.id = ws.item_id "
            f"WHERE ws.profile_id = {int(watcher)} AND ws.kind = 'episode' "
            f"AND we.show_id = {alias}.id AND ws.play_count > 0)")


def _next_up_of(rows) -> dict | None:
    """show_next_up's pick from a show's owned episodes in airing order
    (specials last), each with id, season_number, episode_number, title,
    server_id, view_offset_ms, runtime_minutes, play_count, last_viewed_at"""
    if not rows or not any((r["play_count"] or 0) or (r["view_offset_ms"] or 0) for r in rows):
        return None    # nothing watched yet — no continue story
    started = [r for r in rows
               if (r["view_offset_ms"] or 0) > 0 and not (r["play_count"] or 0)]
    if started:
        r = max(started, key=lambda x: x["last_viewed_at"] or "")
        resume = True
    else:
        unwatched = [r for r in rows if not (r["play_count"] or 0)]
        if not unwatched:
            return None    # all owned episodes watched
        # pick up after the last one watched: by when (newest last_viewed_at),
        # else by order when the server sent no dates
        watched_idx = [i for i, x in enumerate(rows) if (x["play_count"] or 0)]
        dated = [i for i in watched_idx if rows[i]["last_viewed_at"]]
        last_i = max(dated, key=lambda i: (rows[i]["last_viewed_at"], i)) if dated else max(watched_idx)
        after = [x for x in rows[last_i + 1:] if not (x["play_count"] or 0)]
        r = after[0] if after else unwatched[0]
        resume = False
    return {"episode_id": r["id"],
            "season_number": r["season_number"], "episode_number": r["episode_number"],
            "title": r["title"], "server_id": r["server_id"],
            "view_offset_ms": r["view_offset_ms"] or 0,
            "runtime_minutes": r["runtime_minutes"], "resume": resume}


_SCHEMA_FILE = Path(__file__).resolve().parent / "video_schema.sql"

# Init runs once per database path per process (same guard style as music).
_init_lock = threading.Lock()
_initialized_paths: set[str] = set()

# Sort/letter key: title without a leading article, lowercased (so "The Matrix"
# files under M, like music's library).
_ARTICLE_RE = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)


# a library file soulsync has yet to read with ffprobe: its languages aren't
# known, or its resolution isn't (a folder scan reads only the name, and
# 'Movie (1999).mkv' says nothing) and no probe has recorded the file's facts
_UNPROBED = (
    "f.video_id IS NULL AND f.size_bytes > 0 AND (f.audio_languages IS NULL OR ("
    "COALESCE(f.resolution, '') = '' AND NOT EXISTS ("
    "SELECT 1 FROM video_file_probes p WHERE p.size_bytes = f.size_bytes AND p.facts = 1 "
    "AND f.relative_path LIKE '%' || p.file_name)))")

# an episode's metadata and watch state, as a scan writes them
_EP_META = ("title", "overview", "air_date", "runtime_minutes", "still_url", "rating", "tvdb_id",
            "play_count", "last_viewed_at", "view_offset_ms")


def _added_stamp() -> str:
    """when a file landed, the way the scans write a server's add date"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _sort_title(title) -> str:
    return _ARTICLE_RE.sub("", (title or "").strip()).lower()


# Enrichment plumbing (parallels music's per-source columns). Maps a service +
# content kind to (table, id_col, match_status_col, last_attempted_col).
_ENRICH = {
    "tmdb": {
        "movie": ("movies", "tmdb_id", "tmdb_match_status", "tmdb_last_attempted"),
        "show": ("shows", "tmdb_id", "tmdb_match_status", "tmdb_last_attempted"),
    },
    "tvdb": {
        "show": ("shows", "tvdb_id", "tvdb_match_status", "tvdb_last_attempted"),
    },
}

# Whitelist of metadata columns enrichment may write per table (guards against
# arbitrary keys; backfill semantics applied by the caller).
_ENRICH_META_COLS = {
    # poster_url: only ever fills a blank one (a title soulsync itself owns
    # has no server poster); a server's poster is never replaced
    "movies": {"overview", "poster_url", "backdrop_url", "logo_url", "release_date", "status", "content_rating",
               "runtime_minutes", "studio", "tagline", "rating", "rating_critic",
               "tmdb_collection_id", "tmdb_collection_name",
               "imdb_id", "tmdb_id"},
    "shows": {"overview", "poster_url", "backdrop_url", "logo_url", "status", "network", "content_rating",
              "tagline", "rating", "first_air_date", "last_air_date", "airs_time",
              "imdb_id", "tmdb_id", "tvdb_id"},
}

# Fields a USER may edit (Manage sidebar) per table. 'genres' is a pseudo-field
# routed to the link tables. An edited field is recorded in the row's
# ``locked_fields`` JSON list and from then on belongs to the user: scans
# (every mode, including FULL) and enrichment leave it alone until released.
_USER_EDITABLE = {
    "movies": {"title", "sort_title", "year", "overview", "tagline", "content_rating",
               "studio", "genres"},
    "shows": {"title", "sort_title", "year", "overview", "tagline", "content_rating",
              "network", "genres"},
}

# Backfill-worker plumbing (parallels _ENRICH, but for services that enrich an
# already-identified library item BY id rather than matching a title). Maps a
# service + kind to (table, status_col, attempted_col, where_has_required_id).
_BACKFILL = {
    "fanart": {
        "movie": ("movies", "fanart_status", "fanart_attempted",
                  "(tmdb_id IS NOT NULL OR imdb_id IS NOT NULL)"),
        "show": ("shows", "fanart_status", "fanart_attempted", "tvdb_id IS NOT NULL"),
    },
    "opensubtitles": {
        "movie": ("movies", "subs_status", "subs_attempted",
                  "(imdb_id IS NOT NULL OR tmdb_id IS NOT NULL)"),
        "show": ("shows", "subs_status", "subs_attempted",
                 "(imdb_id IS NOT NULL OR tmdb_id IS NOT NULL)"),
    },
    "trakt": {
        "movie": ("movies", "trakt_status", "trakt_attempted", "imdb_id IS NOT NULL"),
        "show": ("shows", "trakt_status", "trakt_attempted", "imdb_id IS NOT NULL"),
    },
    "tvmaze": {  # TV-only: TVmaze has no movie database
        "show": ("shows", "tvmaze_status", "tvmaze_attempted",
                 "(imdb_id IS NOT NULL OR tvdb_id IS NOT NULL)"),
    },
    "anilist": {  # anime only (v61): a title the anime id map knows by id, or
        # an animated show for the strict title-search fallback. never anything
        # else: a loose title search scored Arrow, Angel and The Bear off
        # same-named anime
        "show": ("shows", "anilist_status", "anilist_attempted",
                 "(EXISTS (SELECT 1 FROM anime_id_map a WHERE a.tvdb_id = shows.tvdb_id "
                 "AND a.format <> 'MOVIE') "
                 "OR EXISTS (SELECT 1 FROM anime_id_map a WHERE a.tmdb_tv = shows.tmdb_id) "
                 "OR (title IS NOT NULL AND title <> '' AND EXISTS (SELECT 1 FROM show_genres sg "
                 "JOIN genres g ON g.id = sg.genre_id WHERE sg.show_id = shows.id "
                 "AND g.name = 'Animation')))"),
        "movie": ("movies", "anilist_status", "anilist_attempted",
                  "EXISTS (SELECT 1 FROM anime_id_map a WHERE a.tmdb_movie = movies.tmdb_id)"),
    },
    "wikidata": {  # official website lookup by imdb id (movies + shows)
        "movie": ("movies", "wikidata_status", "wikidata_attempted", "imdb_id IS NOT NULL"),
        "show": ("shows", "wikidata_status", "wikidata_attempted", "imdb_id IS NOT NULL"),
    },
    "streaming": {  # TMDB watch providers (movies + shows), by tmdb id
        "movie": ("movies", "streaming_status", "streaming_attempted", "tmdb_id IS NOT NULL"),
        "show": ("shows", "streaming_status", "streaming_attempted", "tmdb_id IS NOT NULL"),
    },
    "mediastinger": {  # TMDB keywords -> after/during-credits scene, by tmdb id
        "movie": ("movies", "mediastinger_status", "mediastinger_attempted", "tmdb_id IS NOT NULL"),
        "show": ("shows", "mediastinger_status", "mediastinger_attempted", "tmdb_id IS NOT NULL"),
    },
    "awards": {  # OMDb Awards string -> oscar/winner flag, by imdb id
        "movie": ("movies", "awards_status", "awards_attempted", "imdb_id IS NOT NULL"),
        "show": ("shows", "awards_status", "awards_attempted", "imdb_id IS NOT NULL"),
    },
}
# Columns each backfill service may gap-fill (whitelist; never clobbers server data).
# A worker visits each item once (status IS NULL), so these NULL columns are written
# on that single pass.
_BACKFILL_COLS = {
    "fanart": {"logo_url", "backdrop_url", "poster_url", "clearart_url", "banner_url"},
    "opensubtitles": {"subtitle_langs"},
    "trakt": {"trakt_rating", "trakt_votes", "trakt_lists"},
    "tvmaze": {"tvmaze_rating"},
    "anilist": {"anilist_score"},
    "wikidata": {"wikidata_url"},
    "streaming": {"streaming", "streaming_count"},
    "mediastinger": {"mediastinger"},
    "awards": {"awards"},
}

# Columns ensured on existing DBs (ALTER TABLE ADD COLUMN; idempotent).
_COLUMN_MIGRATIONS = [
    # Continue Watching (v45): per-episode watch state + resume offsets, scanned
    # from the server (Plex viewCount/viewOffset, Jellyfin UserData) — powers
    # episode checkmarks, progress bars, and the Resume/Next-Up CTA.
    # v46: scanned format facts for the detail-page badges (4K · HDR · Atmos · 5.1)
    ("media_files", "audio_channels", "INTEGER"),
    ("media_files", "dynamic_range", "TEXT"),
    ("media_files", "atmos", "INTEGER"),
    # v60: the languages in the file, as two-letter codes 'ja,en' (audio
    # tracks) and its embedded subtitle tracks. NULL = not looked at yet,
    # '' = looked at, nothing tagged. a server scan rewrites the rows, so
    # _set_media_file carries a probed value over for the same file.
    ("media_files", "audio_languages", "TEXT"),
    ("media_files", "subtitle_languages", "TEXT"),
    # transcoder facts persisted from ffprobe (§8) so restarts don't re-probe
    ("media_files", "bit_depth", "INTEGER"),
    ("media_files", "pix_fmt", "TEXT"),
    ("media_files", "interlaced", "INTEGER"),
    ("media_files", "video_bitrate_kbps", "INTEGER"),
    # v61: anime movies get the anilist backfill too (shows had it already)
    ("movies", "anilist_status", "TEXT"),
    ("movies", "anilist_attempted", "TEXT"),
    ("movies", "anilist_score", "INTEGER"),
    ("episodes", "play_count", "INTEGER"),
    ("episodes", "last_viewed_at", "TEXT"),
    ("episodes", "view_offset_ms", "INTEGER"),
    ("movies", "view_offset_ms", "INTEGER"),
    # video_wishlist — consecutive fruitless drain searches per row, so the UI can
    # mark repeatedly-failing items (#liveleak-failing-hub). Reset on a grab.
    ("video_wishlist", "search_attempts", "INTEGER DEFAULT 0"),
    ("video_wishlist", "last_search_at", "TEXT"),
    # WHY the last search came back empty: the best release that was refused, and
    # the rule that refused it. The drain already judges every candidate and then
    # throws the verdicts away, so a row on its fortieth fruitless search looked
    # exactly like one waiting for next week's episode. Written by the wishlist
    # processor via core.video.wishlist_evidence.
    ("video_wishlist", "last_refusal", "TEXT"),
    ("video_wishlist", "last_refusal_quality", "TEXT"),
    # Per-source outcome of the LAST drain search: what each source in the
    # chain returned, so "stuck" can be read per source instead of as one
    # number. JSON: {source: {ran, results, accepted, rejected, reason}}.
    ("video_wishlist", "search_snapshot", "TEXT"),
    # Per-profile isolation (v49): the video watchlist/wishlist were global, so a
    # non-admin saw the admin's lists; the music side is per-profile. Existing
    # rows belong to profile 1 (admin).
    ("video_watchlist", "profile_id", "INTEGER NOT NULL DEFAULT 1"),
    ("video_wishlist", "profile_id", "INTEGER NOT NULL DEFAULT 1"),
    # v66 (#2029): which video library a wishlist row / download is for (NULL =
    # the title's own library, picked by core.video.libraries.choose), and
    # which library a scanned movie / show's files sit in (by folder)
    ("video_wishlist", "video_library_id", "INTEGER"),
    # v67 (#2029): the library a title's own row files into, as its last
    # search (or a library pick) worked it out: the wanted list's filter
    ("video_wishlist", "filed_library_id", "INTEGER"),
    ("video_downloads", "video_library_id", "INTEGER"),
    # v83 (#2336): the client instance a torrent / usenet grab went to (NULL =
    # the default client) and the library routing key its completed path is
    # read by, so status, import, removal and seeding all ask that client
    ("video_downloads", "client_id", "TEXT"),
    ("video_downloads", "routing_key", "TEXT"),
    ("movies", "video_library_id", "INTEGER"),
    ("shows", "video_library_id", "INTEGER"),
    # video_downloads — media identity for the Downloads page cards (poster + open).
    ("video_downloads", "media_id", "TEXT"),
    ("video_downloads", "media_source", "TEXT"),
    ("video_downloads", "year", "INTEGER"),
    ("video_downloads", "poster_url", "TEXT"),
    # video_downloads — auto-retry state (remaining candidates + requery context).
    ("video_downloads", "candidates", "TEXT"),
    ("video_downloads", "search_ctx", "TEXT"),
    ("video_downloads", "tried_queries", "TEXT"),
    ("video_downloads", "tried_files", "TEXT"),
    ("video_downloads", "attempts", "INTEGER"),
    # live import sub-phase + progress so the card shows 'Merging…' then 'Moving X%'
    # instead of a blank 100% spinner during post-download processing.
    ("video_downloads", "import_phase", "TEXT"),
    ("video_downloads", "import_progress", "REAL DEFAULT 0"),
    # torrent/usenet client tracking id (qBittorrent hash / SAB nzo_id) so the monitor can
    # poll the shared torrent/usenet client for a non-Soulseek grab's progress + completion.
    ("video_downloads", "client_ref", "TEXT"),
    # when this download's progress last MOVED (not when the row was last touched —
    # updated_at bumps every poll). The stall clock used to live in memory keyed off
    # process uptime, so a restart wiped it and a torrent dead for days looked brand
    # new; six of them sat 199 minutes against a 30-minute timeout. Stored with the
    # row, it is measured in wall-clock and survives restarts.
    ("video_downloads", "progress_at", "TEXT"),
    # v88 (#2502): when a torrent / usenet job first went too slow (under the
    # speed floor, or an ETA past the limit), wall-clock; NULL while it isn't
    ("video_downloads", "slow_since", "REAL"),
    # #2763 / #2764: how an import placed its file (hardlinked, copied,
    # moved) and, for a pack, what went where. JSON, shown on the download row
    ("video_downloads", "import_note", "TEXT"),
    # the ratingKey of the overlay poster we last uploaded to Plex, so a re-apply can delete
    # THAT one before uploading the new render (Plex accumulates uploads otherwise).
    ("overlay_apply", "plex_poster_key", "TEXT"),
    ("movies", "tmdb_match_status", "TEXT"),
    ("movies", "tmdb_last_attempted", "TEXT"),
    ("shows", "tmdb_match_status", "TEXT"),
    ("shows", "tmdb_last_attempted", "TEXT"),
    ("shows", "tvdb_match_status", "TEXT"),
    ("shows", "tvdb_last_attempted", "TEXT"),
    # "capture everything" — richer metadata from the server.
    ("movies", "tagline", "TEXT"),
    ("movies", "rating", "REAL"),
    ("movies", "rating_critic", "REAL"),
    ("movies", "tmdb_collection_id", "INTEGER"),
    ("movies", "tmdb_collection_name", "TEXT"),
    ("shows", "tagline", "TEXT"),
    ("shows", "rating", "REAL"),
    ("shows", "first_air_date", "TEXT"),
    ("shows", "last_air_date", "TEXT"),
    ("episodes", "still_url", "TEXT"),
    ("episodes", "rating", "REAL"),
    ("episodes", "added_at", "TEXT"),   # server add-date, so a show ranks "recently added" on a new episode
    ("movies", "logo_url", "TEXT"),
    ("shows", "logo_url", "TEXT"),
    # the backdrop the episode-card banner is drawn on: one with no title
    # printed in it (core/player/banner.py). "none:<epoch>" = looked, none found
    ("shows", "banner_backdrop_url", "TEXT"),
    ("shows", "episodes_synced", "INTEGER NOT NULL DEFAULT 0"),
    ("movies", "imdb_rating", "REAL"), ("movies", "rt_rating", "INTEGER"),
    ("movies", "metacritic", "INTEGER"),
    ("shows", "imdb_rating", "REAL"), ("shows", "rt_rating", "INTEGER"),
    ("shows", "metacritic", "INTEGER"),
    ("movies", "ratings_synced", "INTEGER NOT NULL DEFAULT 0"),
    ("shows", "ratings_synced", "INTEGER NOT NULL DEFAULT 0"),
    ("shows", "airs_time", "TEXT"),   # TVDB show air time, e.g. "21:00" (network local)
    ("video_watchlist", "state", "TEXT NOT NULL DEFAULT 'follow'"),  # follow | mute (tombstone) | picked (#3082)
    ("video_wishlist", "release_date", "TEXT"),   # movie release date — gate: don't search until near release
    # live transfer telemetry (slskd averageSpeed / torrent client dlspeed+eta),
    # refreshed by the monitor each poll while a row is downloading
    ("video_downloads", "speed_bps", "INTEGER"),
    ("video_downloads", "eta_seconds", "INTEGER"),
    # per-title quality profiles (arr-parity P2): NULL/0 = the Default profile;
    # >=1 = a named profile in video_settings['quality_profiles']. The download
    # row carries the id it was GRABBED under so the monitor's cutoff/requery
    # judgments match the grab even if the title is reassigned mid-flight.
    ("movies", "quality_profile_id", "INTEGER"),
    ("shows", "quality_profile_id", "INTEGER"),
    ("video_wishlist", "quality_profile_id", "INTEGER"),
    ("video_downloads", "quality_profile_id", "INTEGER"),
    # seeding lifecycle (P5): 1 = the sweep finished with this torrent (goals
    # met + removed from the client, or the client no longer knows it)
    ("video_downloads", "seed_released", "INTEGER"),
    # when Clear took a torrent row off the queue while the seeding sweep
    # still owed it a removal: hidden, not deleted, so the sweep still
    # removes it from the client once the goal is met (#2825)
    ("video_downloads", "cleared_at", "TEXT"),
    # which prowlarr indexer served this grab. needed for per indexer seed
    # goals, the indexer NAME is already in username but names are not stable
    # keys and two trackers can share one.
    ("video_downloads", "indexer_id", "INTEGER"),
    ("video_watchlist", "lookback_years", "INTEGER"),   # per-person back-catalog window: NULL/0=forward-only, N=years, -1=everything
    # series type (P8, Sonarr parity): standard | daily | anime — drives how the
    # drain QUERIES for episodes (SxxExx vs air date vs absolute number).
    ("shows", "series_type", "TEXT"),
    # packs numbered another way than TMDB (#2861): the TMDB episode group
    # they follow and its translation, JSON (core/video/pack_numbering.py).
    # NULL = packs use TMDB's own numbering
    ("shows", "pack_numbering", "TEXT"),
    # which media-server library the show was scanned from (Plex section /
    # Jellyfin view title). a library marked anime makes its shows anime
    # (see effective_series_type); NULL for rows scanned before v54.
    ("shows", "library_name", "TEXT"),
    # the same for movies: a collection belongs to one library and takes no
    # title of another (#2966). NULL for rows scanned before v96, filled in
    # when a collection needs it (set_library_names)
    ("movies", "library_name", "TEXT"),
    # Per-title acquisition overrides (arr-parity P2). JSON lists / a keyword;
    # NULL or empty means "follow the global config", which is the only safe
    # reading of an unset override — an empty allow-list that FILTERED would
    # stop the title being grabbed by anything.
    # Manual alternative titles — the arr answer to a release the scene names
    # differently. Radarr and Sonarr both let you add one by hand; TMDB's alias
    # list covers most shows ("Big Brother US" comes straight from it) and simply
    # has nothing for others ("Password (2022)" returns an empty list), which is a
    # DATA gap, not a matching-logic one. Guessing at it by stripping brackets
    # collides two real shows; being told the name once does not.
    ("movies", "manual_aliases", "TEXT"),
    ("shows", "manual_aliases", "TEXT"),
    ("movies", "preferred_sources", "TEXT"),
    ("movies", "release_group_allow", "TEXT"),
    ("movies", "release_group_block", "TEXT"),
    ("shows", "preferred_sources", "TEXT"),
    ("shows", "release_group_allow", "TEXT"),
    ("shows", "release_group_block", "TEXT"),
    # shows only: auto | prefer | never. Movies have no season packs.
    ("shows", "pack_preference", "TEXT"),
    ("video_wishlist", "still_url", "TEXT"),   # episode still thumbnail (captured at add time)
    ("video_wishlist", "season_poster_url", "TEXT"),   # the episode's season poster
    ("video_wishlist", "episode_overview", "TEXT"),    # episode synopsis
    # rich movie detail captured at add time (backdrop, overview, genres, runtime, rating,
    # top cast, director, release_date, + provenance) so the wishlist renders a full card
    # without re-fetching. JSON blob; NULL on rows added before this / by lean paths.
    ("video_wishlist", "detail_json", "TEXT"),
    # generic source bridge (YouTube channels/videos ride the existing tables)
    ("video_watchlist", "source", "TEXT NOT NULL DEFAULT 'tmdb'"),
    ("video_watchlist", "source_id", "TEXT"),
    ("video_wishlist", "source", "TEXT NOT NULL DEFAULT 'tmdb'"),
    ("video_wishlist", "source_id", "TEXT"),
    ("video_wishlist", "parent_source_id", "TEXT"),   # owning channel youtube id (video rows)
    # which source produced a channel's dates — NULL on legacy (pre-InnerTube) rows
    # so they re-enrich once and upgrade to the full InnerTube catalog.
    ("youtube_channel_enrichment", "method", "TEXT"),
    # per-video duration + approximate view count on the remembered catalog
    ("youtube_channel_videos", "duration", "TEXT"),
    ("youtube_channel_videos", "view_count", "INTEGER"),
    # YouTube retention: owning channel + upload date (group + age episodes) and a prune
    # marker — retention deletes the FILE but keeps the row (so the scan won't re-download it).
    ("video_download_history", "channel_id", "TEXT"),
    ("video_download_history", "published_at", "TEXT"),
    ("video_download_history", "pruned_at", "TEXT"),
    # fanart.tv artwork backfill (gap-fill only; logo/backdrop/poster live already)
    ("movies", "clearart_url", "TEXT"), ("movies", "banner_url", "TEXT"),
    ("movies", "fanart_status", "TEXT"), ("movies", "fanart_attempted", "TEXT"),
    ("shows", "clearart_url", "TEXT"), ("shows", "banner_url", "TEXT"),
    ("shows", "fanart_status", "TEXT"), ("shows", "fanart_attempted", "TEXT"),
    # OpenSubtitles availability backfill (which languages exist for a title)
    ("movies", "subtitle_langs", "TEXT"),            # JSON array of language codes
    ("movies", "subs_status", "TEXT"), ("movies", "subs_attempted", "TEXT"),
    ("shows", "subtitle_langs", "TEXT"),
    ("shows", "subs_status", "TEXT"), ("shows", "subs_attempted", "TEXT"),
    # Trakt community rating backfill (by imdb id) — a distinct audience score + vote count
    ("movies", "trakt_rating", "REAL"), ("movies", "trakt_votes", "INTEGER"),
    ("movies", "trakt_status", "TEXT"), ("movies", "trakt_attempted", "TEXT"),
    ("shows", "trakt_rating", "REAL"), ("shows", "trakt_votes", "INTEGER"),
    ("shows", "trakt_status", "TEXT"), ("shows", "trakt_attempted", "TEXT"),
    # how many Trakt user lists hold the title (its following)
    ("movies", "trakt_lists", "INTEGER"), ("shows", "trakt_lists", "INTEGER"),
    # TVmaze community rating backfill (TV only)
    ("shows", "tvmaze_rating", "REAL"),
    ("shows", "tvmaze_status", "TEXT"), ("shows", "tvmaze_attempted", "TEXT"),
    # AniList anime average score backfill (TV only, 0-100)
    ("shows", "anilist_score", "INTEGER"),
    ("shows", "anilist_status", "TEXT"), ("shows", "anilist_attempted", "TEXT"),
    # Wikidata official-website backfill (movies + shows)
    ("movies", "wikidata_url", "TEXT"),
    ("movies", "wikidata_status", "TEXT"), ("movies", "wikidata_attempted", "TEXT"),
    ("shows", "wikidata_url", "TEXT"),
    ("shows", "wikidata_status", "TEXT"), ("shows", "wikidata_attempted", "TEXT"),
    # Streaming provider (TMDB watch providers) for the Streaming overlay badge
    ("movies", "streaming", "TEXT"),
    ("movies", "streaming_status", "TEXT"), ("movies", "streaming_attempted", "TEXT"),
    ("shows", "streaming", "TEXT"),
    ("shows", "streaming_status", "TEXT"), ("shows", "streaming_attempted", "TEXT"),
    # when the server added the movie (Plex addedAt / Jellyfin DateCreated);
    # added_at is when SoulSync first saw the row
    ("movies", "server_added_at", "TEXT"),
    # how many services carry it in the region (1 = one exit, 0 = none: not_found)
    ("movies", "streaming_count", "INTEGER"), ("shows", "streaming_count", "INTEGER"),
    # Mediastinger (TMDB keywords → after/during-credits scene) for its overlay badge
    ("movies", "mediastinger", "INTEGER"),
    ("movies", "mediastinger_status", "TEXT"), ("movies", "mediastinger_attempted", "TEXT"),
    ("shows", "mediastinger", "INTEGER"),
    ("shows", "mediastinger_status", "TEXT"), ("shows", "mediastinger_attempted", "TEXT"),
    # Aspect ratio (from the media file / server), for the Aspect overlay badge
    ("media_files", "aspect", "TEXT"),
    # a version's edition ("Director's Cut", plex's {edition-...} tag), read
    # off the file name by soulsync's own folder scan (core/video/disk_source.py)
    ("media_files", "edition", "TEXT"),
    # everything ffprobe reads off a file, not only its languages: a file whose
    # name says nothing still shows its real resolution, codecs and HDR.
    # facts=1 marks a probe that recorded them (older probes kept languages only)
    ("video_file_probes", "resolution", "TEXT"),
    ("video_file_probes", "video_codec", "TEXT"),
    ("video_file_probes", "audio_codec", "TEXT"),
    ("video_file_probes", "dynamic_range", "TEXT"),
    ("video_file_probes", "atmos", "INTEGER"),
    ("video_file_probes", "runtime_seconds", "INTEGER"),
    ("video_file_probes", "aspect", "TEXT"),
    ("video_file_probes", "facts", "INTEGER NOT NULL DEFAULT 0"),
    # Awards (OMDb Awards string → oscar/winner flag) for the Awards overlay badge
    ("movies", "awards", "TEXT"),
    ("movies", "awards_status", "TEXT"), ("movies", "awards_attempted", "TEXT"),
    ("shows", "awards", "TEXT"),
    ("shows", "awards_status", "TEXT"), ("shows", "awards_attempted", "TEXT"),
    # DeArrow crowd-sourced better titles for cached YouTube videos
    ("youtube_video_stats", "dearrow_title", "TEXT"),
    ("youtube_video_stats", "dearrow_status", "TEXT"),
    # Seasonal collection windows (MM-DD): in-window syncs, out-of-window removes ours
    ("collection_definitions", "window_start", "TEXT"),
    ("collection_definitions", "window_end", "TEXT"),
    # Plex collection mode (hide members in library view, etc.); NULL = leave alone
    ("collection_definitions", "collection_mode", "TEXT"),
    # its own home row and its own guide channel. NULL = the default for its
    # kind (core/player/collections.placement), 0/1 = an admin chose
    ("collection_definitions", "show_on_home", "INTEGER"),
    ("collection_definitions", "show_in_guide", "INTEGER"),
    # collection artwork source (#2792): NULL = the default (adopted ones follow
    # the server, soulsync-made ones are generated), else follow|auto|generated|custom
    ("collection_definitions", "art_source", "TEXT"),
    # the server's own poster, cached on disk (#2790/#2791): the key it was cached
    # at (plex thumb path with its timestamp, jellyfin image tag), our serve url
    # (?v= content hash), whether it is plex's member composite, when it was
    # last checked and the last fetch error (the cached image is kept on errors)
    ("collection_definitions", "server_art_key", "TEXT"),
    ("collection_definitions", "server_art_url", "TEXT"),
    ("collection_definitions", "server_art_composite", "INTEGER"),
    ("collection_definitions", "server_art_at", "TEXT"),
    ("collection_definitions", "server_art_error", "TEXT"),
    # a poster url set by hand (Custom), kept apart from poster_url, which now
    # only ever holds soulsync's own generated route: switching sources is
    # lossless (_split_custom_posters moves the old hand-set urls over)
    ("collection_definitions", "custom_poster_url", "TEXT"),
    # an adopted collection's server-side presentation as last known
    # (sort/mode/summary/pinned, JSON): a sync pushes only what the user changed
    ("collection_definitions", "adopt_meta", "TEXT"),
    # the group it was put in on the collections page (#2942), NULL = worked
    # out (core/video/collections/shelves.py)
    ("collection_definitions", "shelf", "TEXT"),
    # Watch state from the server (drives 'watched' smart-collection rules)
    ("movies", "play_count", "INTEGER"),
    ("movies", "last_viewed_at", "TEXT"),
    ("shows", "watched_episodes", "INTEGER"),
    # imdb_tmdb_map poster art — the table briefly shipped without these, and
    # CREATE TABLE IF NOT EXISTS never upgrades an existing table's shape.
    ("imdb_tmdb_map", "movie_poster", "TEXT"),
    ("imdb_tmdb_map", "show_poster", "TEXT"),
    # Filtered overlay targeting: apply a scope's template only to items
    # matching a smart-rule definition (JSON, same language as collections)
    ("overlay_assignment", "filter", "TEXT"),
    ("youtube_video_stats", "dearrow_attempted", "TEXT"),
    # TMDB details backfill: the server pre-matches shows/movies (so the matcher
    # skips them) but never supplies details-only fields like `status` (airing vs
    # ended) — which the watchlist's airing-default depends on. This marker drives a
    # one-time per-item detail re-fetch that fills those gaps. Starts 0 = needs it.
    ("shows", "details_synced", "INTEGER NOT NULL DEFAULT 0"),
    ("movies", "details_synced", "INTEGER NOT NULL DEFAULT 0"),
    # User-edited metadata locks (JSON list of field names, e.g. '["title","genres"]').
    # A locked field is owned by the user: scan upserts and enrichment skip it.
    ("movies", "locked_fields", "TEXT"),
    ("shows", "locked_fields", "TEXT"),
    # the padlock: 1 = reviewed and locked. maintenance jobs, mass rename and
    # automatic upgrades leave the title and its files alone.
    ("movies", "hands_off", "INTEGER NOT NULL DEFAULT 0"),
    ("shows", "hands_off", "INTEGER NOT NULL DEFAULT 0"),
    # where a file change left the file, as the server sees it: a scan gives
    # every file a new id, so undo finds the file by this, never by the old id
    ("video_file_changes", "to_stored", "TEXT"),
    # 'Cleared' download-history rows: hidden from the History modal but KEPT —
    # YouTube completed rows are the ownership ledger (scan dedup, retention,
    # Channels tab); a user clear must never delete the facts.
    ("video_download_history", "cleared_at", "TEXT"),
    # requests: when the approved title showed up in the library (the
    # requester gets told once, this is the once)
    ("video_requests", "available_at", "TEXT"),
    # the quality profile a request asked for (NULL = the default); applied to
    # the title's wishlist rows on approve
    ("video_requests", "quality_profile_id", "INTEGER"),
    # episode requests: which season/episode (NULL for other kinds)
    ("video_requests", "season_number", "INTEGER"),
    ("video_requests", "episode_number", "INTEGER"),
    # youtube requests: the video + channel ids (NULL for other kinds)
    ("video_requests", "youtube_id", "TEXT"),
    ("video_requests", "channel_youtube_id", "TEXT"),
    ("video_requests", "channel_title", "TEXT"),
    # subtitle_wanted user_set ("Replace Bazarr" Phase 1 review round 2): the
    # table shipped in this unreleased PR without the column, so any tester DB
    # created before this commit needs the idempotent ALTER. The CREATE TABLE
    # in video_schema.sql already carries it for fresh DBs.
    ("subtitle_wanted", "user_set", "INTEGER NOT NULL DEFAULT 0"),
    # subtitle_wanted last_upgrade_check_at ("Replace Bazarr" Phase 3): the
    # upgrade loop's per-row re-check cooldown. Same story as user_set above.
    ("subtitle_wanted", "last_upgrade_check_at", "TEXT"),
    # maintenance findings (v57, the music standard): why the last fix attempt
    # failed, kept on the row; why a job run failed, kept on the run.
    ("video_repair_findings", "last_error", "TEXT"),
    ("video_repair_job_runs", "error_text", "TEXT"),
    # a season's monitored flag was set by the user (the season toggle), so
    # nothing automatic may move it. 0 = never set by hand.
    ("seasons", "monitor_locked", "INTEGER NOT NULL DEFAULT 0"),
    # v73: the profile that started a grab by hand (NULL = an automatic one,
    # the admin's). a member may cancel only their own, and sees only their
    # own in the queue and the history
    ("video_downloads", "profile_id", "INTEGER"),
    ("video_download_history", "profile_id", "INTEGER"),
    # v74: what a quality profile is for (#2168): 'movie', 'tv', or NULL for
    # both, so nothing disappears on upgrade. requests only offer a member
    # the profiles for that kind of title
    ("quality_profiles", "media_type", "TEXT"),
    # v75: what each logged ask was for (movie | show | episode | youtube):
    # movies and TV each have their own request limit now. a row from before
    # it whose request is gone stays NULL and counts toward both
    ("video_request_log", "kind", "TEXT"),
    # v76 (#2199): how an approved request gets its release. 'manual' = an
    # admin picks it; NULL / 'auto' = the wishlist drain, as before. its
    # wishlist rows carry awaiting_selection = 1 while they wait for that
    # pick, and nothing automatic (the drain, retries, rss, search all)
    # touches a held row. every existing row stays 0: nothing changes on
    # upgrade
    ("video_requests", "acquisition", "TEXT"),
    ("video_wishlist", "awaiting_selection", "INTEGER NOT NULL DEFAULT 0"),
    # v86 (#2416): request metadata + history visibility (source, requested seasons,
    # target library, approver name, last modified tracking)
    ("video_requests", "source", "TEXT DEFAULT 'soulsync'"),
    ("video_requests", "requested_seasons", "TEXT"),
    ("video_requests", "target_library_id", "INTEGER"),
    ("video_requests", "target_library_name", "TEXT"),
    ("video_requests", "approved_by_name", "TEXT"),
    ("video_requests", "modified_by", "INTEGER"),
    ("video_requests", "modified_by_name", "TEXT"),
    ("video_requests", "modified_at", "TIMESTAMP"),
    # v97 (#3082): 0 = just the seasons asked for, new episodes stay off;
    # NULL (every older row) = the show joins the watchlist, as it always did
    ("video_requests", "follow", "INTEGER"),
    # v98: how many short looks a loudness comes from. 0 or NULL = the whole film
    ("video_file_loudness", "looks", "INTEGER"),
    # #2516: when seerr was first told a title is available (the window its
    # availability is checked again in) and when it was last checked
    ("seerr_request_links", "told_available_at", "TIMESTAMP"),
    ("seerr_request_links", "checked_at", "TIMESTAMP"),
]


def _subtitle_langs_list(raw) -> list:
    """Parse the stored OpenSubtitles ``subtitle_langs`` JSON array into a list of
    language codes for the detail payload. Returns [] for null/garbage so the UI
    can simply hide the row when empty."""
    if not raw:
        return []
    try:
        v = json.loads(raw)
        return [str(x) for x in v if x] if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def youtube_surrogate_id(source_id: str) -> int:
    """A stable positive 60-bit int derived from a YouTube id, used as the
    NOT NULL ``tmdb_id`` surrogate for non-tmdb rows so the existing
    UNIQUE(kind, tmdb_id) dedup + group-by machinery keeps working unchanged.
    Collision probability across realistic channel counts is negligible."""
    h = hashlib.sha1((source_id or "").encode("utf-8")).hexdigest()
    return int(h[:15], 16)  # 60 bits — comfortably inside SQLite's signed 64-bit INTEGER


def _art_url(kind: str, item_id, art: str | None) -> str:
    """The image-proxy path for a piece of artwork, or '' when there is none.

    Never the stored url. TMDB writes absolute links that load anywhere, but a
    Plex or Jellyfin scan writes a path relative to a server the browser has no
    route to - so a rail built from stored urls shows art only for the items
    that happen to have been enriched, which is exactly how it looked.

    'poster' on an episode is its still: get_art_ref maps the column, so the
    proxy stays artwork-agnostic.
    """
    if not art or not item_id:
        return ""
    return "/api/video/%s/%s/%s" % (art, kind, item_id)



def _landed_copies(conn, kind: str) -> dict:
    """what soulsync itself already put in the library, from the download
    history: {key: [(resolution, dest_path), ...]} newest first. key is
    ('movie', tmdb) or ('episode', tmdb, season, episode).

    the drain's owned check reads the library (the media server's scan), and
    that lags, or never sees a library at all when it isn't picked. so a
    below-cutoff grab landed, its wish stayed open for an upgrade, the drain
    saw nothing owned, and grabbed the same release again every hour (shark
    tank S18E02 34 times in two days, a jellyfin user's specials the same).

    the id is asked as a number first: as text alone every title was compared
    with every grab (1.2s of each drain on 3,400 shows)."""
    if kind == "movie":
        sql = ("SELECT 'movie', COALESCE(CASE WHEN h.media_source='tmdb' "
               "  THEN CAST(h.media_id AS INTEGER) END, m.tmdb_id), NULL, NULL, "
               "COALESCE(h.resolution, h.quality_label), h.dest_path "
               "FROM video_download_history h LEFT JOIN movies m "
               "  ON h.media_source='library' AND m.id=CAST(h.media_id AS INTEGER) "
               "  AND CAST(m.id AS TEXT)=CAST(h.media_id AS TEXT) "
               "WHERE h.outcome='completed' AND h.dest_path IS NOT NULL "
               "  AND h.kind='movie' ORDER BY h.id DESC")
    else:
        sql = ("SELECT 'episode', COALESCE(CASE WHEN h.media_source='tmdb' "
               "  THEN CAST(h.media_id AS INTEGER) END, s.tmdb_id), "
               "h.season_number, h.episode_number, "
               "COALESCE(h.resolution, h.quality_label), h.dest_path "
               "FROM video_download_history h LEFT JOIN shows s "
               "  ON h.media_source='library' AND s.id=CAST(h.media_id AS INTEGER) "
               "  AND CAST(s.id AS TEXT)=CAST(h.media_id AS TEXT) "
               "WHERE h.outcome='completed' AND h.dest_path IS NOT NULL "
               "  AND h.season_number IS NOT NULL AND h.episode_number IS NOT NULL "
               "ORDER BY h.id DESC")
    out: dict = {}
    for k, tmdb, sn, en, res, path in conn.execute(sql).fetchall():
        if tmdb is None or not res:
            continue
        key = ("movie", int(tmdb)) if k == "movie" else ("episode", int(tmdb), int(sn), int(en))
        out.setdefault(key, []).append((str(res), str(path)))
    return out


# "every library's row" for the wishlist writers' video_library_id (#2029):
# a caller that names no library touches every copy, as before copies
ANY_LIBRARY = object()


def _vlib_clause(value) -> tuple:
    """(sql, args) narrowing video_wishlist to one library's rows; None is the
    title's own row. ANY_LIBRARY adds nothing."""
    if value is ANY_LIBRARY:
        return "", []
    try:
        v = int(value) if value not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        v = None
    return " AND video_library_id IS ?", [v]


# which movie files own a wishlist row (#2029), by the library the scan put
# them in (movies.video_library_id): a copy row (w.video_library_id set) only
# a file in its library; the title's own row any file but one sitting in a
# library the title has a second copy wanted in
_COPY_SCOPE_SQL = (
    "(CASE WHEN w.video_library_id IS NULL THEN "
    "(m.video_library_id IS NULL OR m.video_library_id NOT IN ("
    " SELECT c.library_id FROM video_title_copies c WHERE c.kind='movie' AND c.tmdb_id=w.tmdb_id)) "
    "ELSE m.video_library_id = w.video_library_id END)")


# the library a media file (alias f, its movie m, its episode's show s) sits
# in (#2501): the file's own from the last attribution, else its title's main
# library. for the per-library switches that act on one file (markers,
# preview thumbnails, the background work page)
FILE_LIBRARY_SQL = ("COALESCE((SELECT fl.library_id FROM video_file_libraries fl "
                    "WHERE fl.media_file_id = f.id AND fl.relative_path = f.relative_path), "
                    "m.video_library_id, s.video_library_id)")


def _file_lib_sql(f: str) -> str:
    """the library one movie file sits in (#2501): its own, from the last
    attribution (0 = in no library folder), else its title's main library
    (a file the scan added since). needs the file's movie as ``m``"""
    return (f"COALESCE((SELECT COALESCE(fl.library_id, 0) FROM video_file_libraries fl "
            f"WHERE fl.media_file_id = {f}.id AND fl.relative_path = {f}.relative_path), "
            f"m.video_library_id, 0)")


# the movie library new titles go to: the one marked default, else the main one
_DEFAULT_MOVIE_LIB_SQL = ("COALESCE((SELECT l.id FROM video_libraries l WHERE l.kind = 'movie' "
                          "AND l.is_default = 1 ORDER BY l.id LIMIT 1), "
                          "(SELECT l.id FROM video_libraries l WHERE l.kind = 'movie' "
                          "AND l.builtin = 'main'))")


def _file_scope_sql(f: str, lib: str = "w.video_library_id", tmdb: str = "w.tmdb_id",
                    filed: str = "w.filed_library_id") -> str:
    """does movie file ``f`` own a wishlist row of library ``lib`` (#2501),
    file by file:

    - a copy row (lib set): only a file in that library
    - the title's own row (lib NULL): never a file in a library the title has
      a copy wanted in. and when the row knows the library it files into
      (``filed``, the wish's filed_library_id) only a file in that library,
      or in no library folder; when it doesn't and the movie's files sit in
      more than one library, only the default library's file. so a 4K file
      in Movies 4K never stands in for the Movies wish (a 720p + 2160p title
      doesn't read as cutoff met, a 4K-only title doesn't read as owned in
      Movies). a title in one library, its row's library unknown: any of its
      files, as before"""
    flib = _file_lib_sql(f)
    multi = (f"(SELECT COUNT(DISTINCT vm.library_id) FROM video_title_memberships vm "
             f"JOIN movies mm ON mm.id = vm.title_id WHERE vm.kind = 'movie' AND mm.tmdb_id = {tmdb}) > 1")
    own = f"COALESCE({filed}, {_DEFAULT_MOVIE_LIB_SQL})"
    return (f"(CASE WHEN {lib} IS NULL THEN ({flib} = 0 OR ({flib} NOT IN ("
            f" SELECT c.library_id FROM video_title_copies c WHERE c.kind='movie' AND c.tmdb_id={tmdb}) "
            f"AND ({flib} = {own} OR ({filed} IS NULL AND NOT {multi})))) "
            f"ELSE {flib} = {lib} END)")


def _movie_scope_sql(lib: str = "w.video_library_id", tmdb: str = "w.tmdb_id",
                     filed: str = "w.filed_library_id") -> str:
    """does movie row ``m`` own a wishlist row of library ``lib``: by any of
    its files (_file_scope_sql), or by the row's own library when the
    server reported no file rows"""
    old = _COPY_SCOPE_SQL.replace("w.video_library_id", lib).replace("w.tmdb_id", tmdb)
    return (f"(CASE WHEN NOT EXISTS (SELECT 1 FROM media_files f0 WHERE f0.movie_id = m.id) "
            f"THEN {old} ELSE EXISTS (SELECT 1 FROM media_files f1 WHERE f1.movie_id = m.id "
            f"AND {_file_scope_sql('f1', lib, tmdb, filed)}) END)")


def _copy_path_filter(db, conn, rows):
    """_with_landed_copies' path check for movie rows (#2029): a copy row
    counts a file soulsync placed only inside its library's folder, the
    title's own row only outside its copies' folders. None (count every
    file, as before) when no row involves a copy."""
    try:
        copies = {}
        for tmdb, lib in conn.execute(
                "SELECT tmdb_id, library_id FROM video_title_copies WHERE kind='movie'").fetchall():
            copies.setdefault(int(tmdb), set()).add(int(lib))
        if not copies and not any(r.get("video_library_id") for r in rows):
            return None
        from core.video.libraries import list_libraries, library_for_path
        libs = list_libraries(db, "movie")
    except Exception:   # noqa: BLE001 - no libraries: count every file, as before
        return None

    def ok(row, path):
        lib = library_for_path(db, path, libs=libs)
        lid = lib["id"] if lib else None
        want = row.get("video_library_id")
        if want:
            return lid == int(want)
        return lid not in copies.get(int(row["tmdb_id"]), set())
    return ok


def _with_landed_copies(rows: list, landed: dict, key_fn, exists=os.path.isfile,
                        path_ok=None) -> list:
    """count a copy soulsync placed as owned while its file is still there.
    a deleted file stops counting, so it can be grabbed again. ``path_ok``
    (row, path) narrows which placed files count for a row (#2029)"""
    if not landed:
        return rows
    for r in rows:
        for res, path in landed.get(key_fn(r)) or []:
            if path_ok is not None and not path_ok(r, path):
                continue
            try:
                there = exists(path)
            except (OSError, ValueError):
                there = False
            if not there:
                continue
            r["owned"] = 1
            have = str(r.get("owned_resolutions") or "")
            r["owned_resolutions"] = f"{have},{res}" if have else res
            break
    return rows


def _dedupe_wishlist_by_media(rows: list, key_fn) -> list:
    """One row per wished media item.

    The wishlist is per-profile now, so the same movie/episode/video can be
    wished by several profiles. The drain downloads into the SHARED library —
    grabbing it once satisfies everyone — so collapse duplicates to a single
    row per media key (callers order newest-first, so the freshest wish wins). When the file lands, _wishlist_obtained removes every profile's
    row for that media.
    """
    seen = {}
    for r in rows:
        seen.setdefault(key_fn(r), r)
    return list(seen.values())



def _picked_media_server(db):
    """'plex' / 'jellyfin' when that is the video server, else None: a folder
    scan (Standalone) has no libraries to mark, so nothing is ruled out there."""
    try:
        from core.video.sources import resolve_video_server
        server = resolve_video_server(db)
    except Exception:   # noqa: BLE001 - unknown: every row counts
        return None
    return server if server in ("plex", "jellyfin") else None


def _on_picked_server_sql(alias: str) -> str:
    """SQL, true when the row ``alias`` belongs to the video server. The other
    server's rows stay in the table after a switch, out of sight, and a show
    that has only those is not in the library. The subquery makes sqlite ask a
    few times per statement, not once per row (picked_media_server() reads settings,
    registered in _open_connection)."""
    return (f"{alias}.server_source IS COALESCE((SELECT picked_media_server()), "
            f"{alias}.server_source)")


def _show_type_sql(tmdb_expr: str, *, with_genre: bool) -> str:
    """SQL for a show's series type, looked up by the TMDB id ``tmdb_expr``.

    In priority order, first non-NULL wins:
      1. a type set by hand on any of the show's library rows (MAX: a type on
         ANY server's row wins over a NULL sibling);
      2. 'anime' when the show sits in a library of the video server the admin
         marked as anime (``<server>.anime_libraries``, a JSON list of library
         titles). A row left under the other server doesn't count
         (:func:`_on_picked_server_sql`): its mark is on a page nobody sees;
      3. for a show in NO library of the video server yet: its stored hint
         (``show_type_hints``), suggested from TMDB when it was followed, or
         chosen by an admin;
      4. ``with_genre`` only: 'anime' when the show carries the Anime genre.

    Search passes ``with_genre=True`` (upstream's P8 numbering rule, kept as a
    last fallback). Routing a download to a library folder passes False: where
    a show is FILED is the admin's call, and a show filed under TV that TMDB
    tags Anime stays with TV. NULL means standard."""
    picked = _on_picked_server_sql("s")
    lib = ("(SELECT 'anime' FROM shows s WHERE s.tmdb_id = {t} AND s.library_name IS NOT NULL "
           "AND " + picked + " "
           "AND s.library_name IN (SELECT j.value FROM json_each(COALESCE("
           "(SELECT CASE WHEN json_valid(vs.value) THEN vs.value END FROM video_settings vs "
           "WHERE vs.key = s.server_source || '.anime_libraries'), '[]')) j) LIMIT 1)")
    hint = ("(SELECT h.series_type FROM show_type_hints h WHERE h.tmdb_id = {t} "
            "AND NOT EXISTS (SELECT 1 FROM shows s WHERE s.tmdb_id = {t} AND " + picked + "))")
    hand = "(SELECT MAX(s.series_type) FROM shows s WHERE s.tmdb_id = {t})"
    genre = ("(SELECT 'anime' FROM shows s JOIN show_genres sg ON sg.show_id = s.id "
             "JOIN genres g ON g.id = sg.genre_id WHERE s.tmdb_id = {t} "
             "AND lower(g.name) = 'anime' LIMIT 1)")
    parts = [hand, lib, hint] + ([genre] if with_genre else [])
    return "COALESCE(" + ", ".join(part.format(t=tmdb_expr) for part in parts) + ")"


#: the show row ``s`` has a say in its show's type (VideoDatabase.owns_show)
_DECIDES_TYPE_SQL = "(s.series_type IS NOT NULL OR " + _on_picked_server_sql("s") + ")"


def _show_routing_type_sql(alias: str) -> str:
    """SQL for the routing type of the show row ``alias``, the rule
    routing_series_type answers: by its TMDB id (set by hand, then an
    anime-marked library, never the genre); a row with no TMDB id judged by
    itself (set by hand, else its own library marked anime). NULL = standard."""
    own_lib = (f"(SELECT 'anime' WHERE {alias}.library_name IN (SELECT j.value FROM json_each(COALESCE("
               "(SELECT CASE WHEN json_valid(vs.value) THEN vs.value END FROM video_settings vs "
               f"WHERE vs.key = {alias}.server_source || '.anime_libraries'), '[]')) j))")
    return (f"(CASE WHEN {alias}.tmdb_id IS NOT NULL THEN "
            + _show_type_sql(f"{alias}.tmdb_id", with_genre=False)
            + f" ELSE COALESCE({alias}.series_type, {own_lib}) END)")


#: an anime library is usable: the anime folder is set (no anime folder, no
#: anime library and no Anime 4K either)
ANIME_SIDE_ON_SQL = ("EXISTS (SELECT 1 FROM video_settings WHERE key = 'anime_path' "
                     "AND TRIM(COALESCE(value, '')) <> '')")


def anime_side_sql(alias: str, *, gated: bool = True) -> str:
    """SQL, true when the show row ``alias`` is on the anime side: the library
    page's Anime tab and every count that splits shows from anime.

    A show with a library (``video_library_id``, stamped by folder after each
    scan) is anime when that library is Anime or Anime 4K, else a show. A show
    with no library (no files yet, or none in a library folder) is anime when
    its routing type says so (:func:`_show_routing_type_sql`). Every show is on
    exactly one side.

    ``gated`` (the default) is false whenever no anime library is usable, so
    every show stays a show and nothing splits. Pass False only where the gate
    is asked separately (:meth:`VideoDatabase.anime_side_on`).

    The row is judged through its own alias (``a_side``): the type lookups
    name their inner rows ``s``, which would otherwise capture a caller's
    ``s``."""
    me = "a_side"
    lib = (f"{me}.video_library_id IN (SELECT vl.id FROM video_libraries vl "
           "WHERE vl.builtin IN ('anime', 'anime4k'))")
    rule = f"COALESCE({_show_routing_type_sql(me)}, '') = 'anime'"
    side = (f"COALESCE((SELECT CASE WHEN {me}.video_library_id IS NOT NULL THEN {lib} ELSE {rule} END "
            f"FROM shows {me} WHERE {me}.id = {alias}.id), 0)")
    return f"({ANIME_SIDE_ON_SQL} AND {side})" if gated else side


def anime_tmdb_sql(tmdb_expr: str, *, gated: bool = True) -> str:
    """SQL, true when the show with TMDB id ``tmdb_expr`` is on the anime side,
    for rows that name a show by its id (wishlist episodes): by its library
    rows on the video server when it has the show (any of them on the anime
    side), else by its routing type (set by hand, or the stored hint). Gated
    like :func:`anime_side_sql`."""
    mine = f"x.tmdb_id = {tmdb_expr} AND {_on_picked_server_sql('x')}"
    side = (f"(CASE WHEN EXISTS (SELECT 1 FROM shows x WHERE {mine}) THEN EXISTS (SELECT 1 FROM shows x "
            f"WHERE {mine} AND {anime_side_sql('x', gated=False)}) "
            f"ELSE COALESCE({_show_type_sql(tmdb_expr, with_genre=False)}, '') = 'anime' END)")
    return f"({ANIME_SIDE_ON_SQL} AND {side})" if gated else side

def _naming_needs(conn) -> tuple:
    """(absolute, series_type): which of the anime naming columns the saved
    naming templates read. $absolute in either episode template needs the
    number; a set anime episode template needs each show's series type. a
    library naming neither (most) asks for neither, so its scans stay as
    fast as before they existed."""
    try:
        row = conn.execute("SELECT value FROM video_settings WHERE key = 'organization'").fetchone()
        org = json.loads(row[0]) if row and row[0] else {}
    except (sqlite3.Error, ValueError, TypeError):
        org = {}
    if not isinstance(org, dict):
        org = {}
    anime = str(org.get("anime_episode_template") or "").strip()
    tpls = (str(org.get("episode_template") or ""), anime)
    absolute = any("$absolute" in t or "${absolute}" in t for t in tpls)
    return absolute, bool(anime)


def _episode_naming_sql(conn, show_id=None) -> tuple:
    """(with, columns, joins) for a query over ``episodes e JOIN shows s``
    that adds ``absolute_number`` and ``series_type`` for the naming code.
    each is NULL unless the saved templates read it (_naming_needs).

    absolute_number ($absolute): the episode's place in its own show row's
    aired order, specials left out, the count episode_absolute_number gives.
    one window pass over the episode index instead of a count per row. NULL
    for a special or an unnumbered row.

    series_type (anime picks the anime episode template): the rule
    routing_series_type answers, set by hand then an anime-marked library,
    never the genre; a show with no TMDB id judged by its own row. worked out
    once per show, not per episode. NULL = standard.

    ``show_id`` limits both to one show row (a title's files)."""
    absolute, series_type = _naming_needs(conn)
    only_ep = " AND show_id = %d" % int(show_id) if show_id is not None else ""
    only_show = " WHERE x.id = %d" % int(show_id) if show_id is not None else ""
    with_sql, joins = "", ""
    cols = ["NULL AS absolute_number", "NULL AS series_type"]
    if absolute:
        joins += (" LEFT JOIN (SELECT id, COUNT(*) OVER (PARTITION BY show_id "
                  "ORDER BY season_number, episode_number) AS n FROM episodes "
                  "WHERE season_number >= 1 AND episode_number IS NOT NULL" + only_ep
                  + ") ab ON ab.id = e.id")
        cols[0] = ("CASE WHEN e.season_number >= 1 AND e.episode_number >= 1 THEN ab.n END "
                   "AS absolute_number")
    if series_type:
        with_sql = ("WITH show_types AS MATERIALIZED (SELECT x.id AS show_id, "
                    + _show_routing_type_sql("x") + " AS series_type "
                    "FROM shows x" + only_show + ") ")
        joins += " LEFT JOIN show_types st ON st.show_id = e.show_id"
        cols[1] = "st.series_type AS series_type"
    return with_sql, ", ".join(cols), joins


_PLACEHOLDER_TITLE = re.compile(r"^(tba|tbd|to be announced|episode\s*#?\s*\d+(\.\d+)?)$", re.I)


def real_episode_title(title) -> bool:
    """False for an empty title or a placeholder TMDB shows before the real
    one is known ("TBA", "Episode 2"): neither belongs in a file name."""
    text = str(title or "").strip()
    return bool(text) and not _PLACEHOLDER_TITLE.match(text)


def _placeholder_title(title) -> bool:
    """an episode title a provider hands out before the real one is known"""
    text = str(title or "").strip()
    return not text or text.upper() in ("TBA", "TBD") or bool(re.fullmatch(r"Episode \d+", text))


# what a metadata provider knows better tomorrow than today. a refresh
# overwrites these (everything else it writes only fills a blank): none of
# them is a field a person edits, so no lock is in the way
_VOLATILE_COLS = {
    "movies": ("status", "release_date", "tmdb_collection_id", "tmdb_collection_name"),
    "shows": ("status", "last_air_date", "airs_time"),
}

# how often a title's page asks each source again, in seconds
_FRESH_SOURCES = ("server", "metadata", "ratings")


def _ids_disagree(row, metadata: dict) -> bool:
    """True when a provider's tmdb_id / imdb_id name a different title than
    the ids the row already holds (either one differing is enough)."""
    for col in ("tmdb_id", "imdb_id"):
        have, got = row[col], metadata.get(col)
        if have in (None, "") or got in (None, ""):
            continue
        if str(have).strip().lower() != str(got).strip().lower():
            return True
    return False


class VideoDatabase:
    """Connection + schema manager for the isolated video library DB."""

    def __init__(self, database_path: str | None = None):
        # Honour the env override (Docker mounts) the same way music does, but
        # under a DISTINCT variable so the two databases never collide.
        if database_path is None or database_path == _DEFAULT_DB_PATH:
            # beside the music database unless VIDEO_DATABASE_PATH says
            # otherwise; never made empty while the real one sits in the app
            # folder (core/data_dir.py)
            from core.data_dir import refuse_fresh_db, video_db_path
            database_path = video_db_path()
            refuse_fresh_db("video", database_path)
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize_once()

    # ── connection ──────────────────────────────────────────────────────────
    def _get_connection(self) -> sqlite3.Connection:
        """A connection for one operation. It behaves like a new one; under the
        hood an idle one is reused (database/connection_pool.py). A page opened up
        to 37 of them, at 2.4 ms each and 8.7 on a busy server."""
        return connection_pool.acquire(self.database_path, self._open_connection)

    def _open_connection(self, check_same_thread: bool = True) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.database_path), timeout=30.0, check_same_thread=check_same_thread)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 30000")  # 30s, before anything that may have to wait
            conn.execute("PRAGMA foreign_keys = ON")
            # which server's show rows count (_on_picked_server_sql)
            conn.create_function("picked_media_server", 0, lambda: _picked_media_server(self))
            connection_pool.use_wal(conn)
        except Exception:
            # a file sqlite cannot read fails here, on the first pragma. the
            # handle must not outlive the error: Windows will not rename a
            # file something still holds open
            conn.close()
            raise
        return conn

    def connect(self) -> sqlite3.Connection:
        """Public connection factory — caller owns closing it.

        ``with db.connect() as conn:`` only commits or rolls back -- it does not
        close (sqlite3 semantics, kept by database/connection_pool.py). Use
        ``with closing(db.connect()) as conn:`` or call ``conn.close()`` so the
        connection goes back to the pool deterministically.
        """
        return self._get_connection()

    def _open_or_set_aside(self) -> sqlite3.Connection:
        """The first connection of a start. A file that is not a database is
        moved aside and a new one is started in its place.

        The video database opens while the server module loads, so a file
        sqlite cannot read stopped the whole app on "Preparing your library",
        music included, for someone who had never added a video. Nothing is
        deleted: the unreadable file keeps its bytes under a new name, with
        its -wal and -shm, and the log says where.
        """
        conn = None
        try:
            conn = self._get_connection()
            conn.execute("PRAGMA schema_version").fetchone()
            return conn
        except sqlite3.DatabaseError as error:
            message = str(error).lower()
            if "not a database" not in message and "malformed" not in message:
                raise
            if conn is not None:
                conn.close()
            connection_pool.discard(self.database_path)   # a kept one holds the file too
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            aside = self.database_path.with_name(f"{self.database_path.name}.unreadable-{stamp}")
            for suffix in ("", "-wal", "-shm"):
                source = Path(str(self.database_path) + suffix)
                if source.exists():
                    source.rename(Path(str(aside) + suffix))
            logger.error(
                "The video database at %s could not be read (%s). It was moved to %s and a new, "
                "empty one was started so SoulSync can run. Music is not affected. To get the "
                "video library back, restore a backup in Settings or put a good copy at the "
                "original path and restart.", self.database_path, error, aside)
            return self._get_connection()

    # ── init ────────────────────────────────────────────────────────────────
    def _initialize_once(self) -> None:
        key = str(self.database_path.resolve())
        with _init_lock:
            if key in _initialized_paths:
                return
            self._initialize_database()
            _initialized_paths.add(key)

    def _initialize_database(self) -> None:
        # Staged restore (P10): if the admin picked a backup, swap it in NOW —
        # before any connection opens. The current DB is set aside (kept), so
        # this is reversible; a no-pending call is a no-op.
        try:
            from core.video.backup_restore import apply_pending_restore
            apply_pending_restore(str(self.database_path))
        except Exception:   # noqa: BLE001 - a restore hiccup must never block startup
            logger.exception("staged video restore failed; continuing with the current DB")
        schema = _SCHEMA_FILE.read_text(encoding="utf-8")
        conn = self._open_or_set_aside()
        try:
            prev_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            # a db at v79 may be from skip markers or from video levelling, which
            # both took that number on their own branches: look before the
            # schema makes the markers tables
            had_markers = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'video_segments'"
            ).fetchone() is not None
            conn.executescript(schema)
            self._loosen_video_segments(conn)
            self._ensure_columns(conn)
            self._split_custom_posters(conn)
            self._ensure_indexes(conn)
            self._seed_named_links_from_scalar(conn)
            self._seed_builtin_libraries(conn)
            self._run_data_migrations(conn, prev_version, had_markers=had_markers)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
            conn.commit()
            logger.info(
                "Video database ready at %s (schema v%d)",
                self.database_path, SCHEMA_VERSION,
            )
        except Exception:
            conn.rollback()
            logger.exception("Failed to initialize video database at %s", self.database_path)
            raise
        finally:
            conn.close()
        self._drop_legacy_id_uniques()
        # an anime folder already set: its library starts with the settings
        # anime was using (once; core.video.libraries.copy_anime_settings)
        try:
            from core.video.libraries import copy_anime_settings
            copy_anime_settings(self)
        except Exception:   # noqa: BLE001 - never blocks startup
            logger.exception("anime library settings copy failed at start")

    # Inline UNIQUEs older databases carry on an external id. A server can list
    # one series as several items (Boulder's had "90 Day Fiancé: The Other Way"
    # fifteen times), and a title can sit in two libraries, so the id is shared
    # by design; the current schema has no such constraint. With it, matching a
    # second copy failed outright ("Failed to update the match").
    _LEGACY_ID_UNIQUES = {"shows": ("tvdb_id", "tmdb_id", "imdb_id"),
                          "movies": ("tmdb_id", "imdb_id")}

    def _drop_legacy_id_uniques(self) -> None:
        """Rebuild ``shows``/``movies`` without a legacy inline UNIQUE on an id.

        SQLite can't drop an inline constraint, so this is its documented
        rebuild: new table, copy, drop, rename, indexes and views back. Child
        tables (episodes, seasons, media_files…) reference these with ON DELETE
        CASCADE, so the drop is only safe with foreign keys off, which SQLite
        ignores inside a transaction. Hence its own autocommit connection, a
        read-back that foreign keys really are off before anything is dropped,
        and row counts of every child table compared before commit. Any
        mismatch rolls the whole thing back. Idempotent: a table without the
        constraint is left alone."""
        import re
        try:
            conn = sqlite3.connect(str(self.database_path), timeout=60.0, isolation_level=None)
        except sqlite3.Error:
            logger.exception("legacy id unique check: could not open the database")
            return
        try:
            conn.execute("PRAGMA busy_timeout = 60000")
            todo = {}
            for tbl, cols in self._LEGACY_ID_UNIQUES.items():
                row = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                                   (tbl,)).fetchone()
                if not row or not row[0]:
                    continue
                new_sql = row[0]
                for col in cols:
                    new_sql = re.sub(r"(\b%s\s+INTEGER|\b%s\s+TEXT)\s+UNIQUE\b" % (col, col),
                                     r"\1", new_sql, flags=re.IGNORECASE)
                if new_sql != row[0]:
                    todo[tbl] = new_sql
            if not todo:
                return
            conn.execute("PRAGMA foreign_keys = OFF")
            if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 0:
                logger.error("legacy id unique rebuild skipped: foreign keys would not turn off")
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                children = [r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND ("
                    + " OR ".join("sql LIKE ?" for _ in todo) + ")",
                    ["%REFERENCES " + t + "%" for t in todo])]
                counts = lambda names: {n: conn.execute('SELECT COUNT(*) FROM "%s"' % n).fetchone()[0]
                                        for n in names}
                before = counts(list(todo) + children)
                views = conn.execute("SELECT name, sql FROM sqlite_master WHERE type='view' "
                                     "AND sql IS NOT NULL").fetchall()
                for name, _sql in views:
                    conn.execute('DROP VIEW IF EXISTS "%s"' % name)
                for tbl, new_sql in todo.items():
                    indexes = [r[0] for r in conn.execute(
                        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
                        "AND sql IS NOT NULL", (tbl,))]
                    tmp = tbl + "__rebuild"
                    conn.execute('DROP TABLE IF EXISTS "%s"' % tmp)
                    create = re.sub(r"^\s*CREATE\s+TABLE\s+(\"?)%s\1" % tbl,
                                    'CREATE TABLE "%s"' % tmp, new_sql, count=1, flags=re.IGNORECASE)
                    if create == new_sql:
                        raise RuntimeError("could not rename the CREATE for %s" % tbl)
                    conn.execute(create)
                    conn.execute('INSERT INTO "%s" SELECT * FROM "%s"' % (tmp, tbl))
                    conn.execute('DROP TABLE "%s"' % tbl)
                    conn.execute('ALTER TABLE "%s" RENAME TO "%s"' % (tmp, tbl))
                    for idx_sql in indexes:
                        conn.execute(idx_sql)
                for _name, view_sql in views:
                    conn.execute(view_sql)
                after = counts(list(todo) + children)
                if after != before:
                    raise RuntimeError("row counts moved: %r -> %r" % (before, after))
                conn.execute("COMMIT")
                logger.info("dropped the legacy id UNIQUE on %s (rows kept: %s)",
                            ", ".join(sorted(todo)), before)
            except Exception:
                conn.execute("ROLLBACK")
                logger.exception("legacy id unique rebuild failed; nothing changed")
        except sqlite3.Error:
            logger.exception("legacy id unique check failed")
        finally:
            try:
                conn.execute("PRAGMA foreign_keys = ON")
            except sqlite3.Error:
                pass
            conn.close()

    # Partial indexes that reference migration-added columns. They MUST run after
    # _ensure_columns (the schema executescript runs first, before the ALTERs, so
    # these would fail with "no such column" on an upgraded DB if placed there).
    _POST_INDEXES = (
        # the media info job asks "has this file's size a full probe?" per file
        "CREATE INDEX IF NOT EXISTS idx_video_file_probes_size ON video_file_probes(size_bytes)",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_video_wishlist_video "
        "ON video_wishlist(profile_id, source_id) WHERE kind = 'video'",
        "CREATE INDEX IF NOT EXISTS idx_video_wishlist_channel "
        "ON video_wishlist(parent_source_id) WHERE kind = 'video'",
        # Per-profile wishlist uniques (Fix 14). profile_id is migration-added, so
        # these live here — not in schema.sql, which runs via executescript()
        # BEFORE the ALTERs on an upgraded DB.
        # one row per movie per library (#2029): NULL is the title's own
        # library, a set video_library_id a second copy elsewhere
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_video_wishlist_movie_lib "
        "ON video_wishlist(profile_id, tmdb_id, COALESCE(video_library_id, 0)) WHERE kind = 'movie'",
        "CREATE INDEX IF NOT EXISTS idx_movies_vlib ON movies(video_library_id, tmdb_id)",
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_video_wishlist_episode "
        "ON video_wishlist(profile_id, tmdb_id, season_number, episode_number) "
        "WHERE kind = 'episode'",
        # Index on movies.tmdb_collection_id — a migration-added column, so it must be
        # created AFTER _ensure_columns (the schema executescript runs before the ALTERs).
        "CREATE INDEX IF NOT EXISTS idx_movies_collection ON movies(tmdb_collection_id)",
        # Recently-Added ranks shows by their newest episode's add-date — MAX(added_at)
        # per show over a 200k-episode table, so index it.
        "CREATE INDEX IF NOT EXISTS idx_episodes_show_added ON episodes(show_id, added_at)",
        # and movies by theirs: without it the dashboard read every movie row
        # (wide ones, 1.9s on 9k movies) to sort for the newest 20
        "CREATE INDEX IF NOT EXISTS idx_movies_server_added ON movies(server_source, added_at)",
        # "the newest files": the player's home asks on every visit, and each time
        # all of them were read and sorted (150 ms for 125,000, seconds from a cold disk)
        "CREATE INDEX IF NOT EXISTS idx_media_files_added ON media_files(added_at)",
        # Perf sweep (Aug 2026): movies had a tmdb_id index from day one, shows
        # never did — every library_ids_for_tmdb/watchlist_state/calendar
        # lookup was a full shows scan (measured 224ms EACH on a 3.4k-show
        # library, hit once per discover rail).
        "CREATE INDEX IF NOT EXISTS idx_shows_tmdb ON shows(tmdb_id)",
        # The watchlist/episode roll-ups count owned episodes per show; with
        # only idx_episodes_show every row is fetched to test has_file.
        "CREATE INDEX IF NOT EXISTS idx_episodes_show_file ON episodes(show_id, has_file)",
        # wishlist_owned_media_resolutions joins show→season→episode; without
        # this SQLite builds a throwaway AUTOMATIC index over 200k episodes on
        # every wishlist page load.
        "CREATE INDEX IF NOT EXISTS idx_episodes_show_season_ep "
        "ON episodes(show_id, season_number, episode_number)",
        # what the enrichment workers ask all day ("the next one without an
        # answer", "how many have one") read every row of these wide tables.
        # everything those questions look at, in one narrow index per table
        "CREATE INDEX IF NOT EXISTS idx_movies_enrichment ON movies("
        "tmdb_match_status, fanart_status, subs_status, trakt_status, anilist_status, wikidata_status, "
        "streaming_status, mediastinger_status, awards_status, tmdb_id, imdb_id, ratings_synced, "
        "imdb_rating, details_synced)",
        "CREATE INDEX IF NOT EXISTS idx_shows_enrichment ON shows("
        "tmdb_match_status, tvdb_match_status, fanart_status, subs_status, trakt_status, tvmaze_status, "
        "anilist_status, wikidata_status, streaming_status, mediastinger_status, awards_status, tmdb_id, "
        "tvdb_id, imdb_id, ratings_synced, imdb_rating, details_synced)",
        "CREATE INDEX IF NOT EXISTS idx_youtube_video_stats_enrichment ON youtube_video_stats("
        "youtube_id, ryd_status, sb_status, dearrow_status)",
        "CREATE INDEX IF NOT EXISTS idx_episodes_with_still ON episodes(show_id) "
        "WHERE still_url IS NOT NULL AND still_url<>''",
        # continue watching asks at every opening of a home page what's begun and what
        # comes next: a few hundred rows, found by reading every episode (0.4s of 226k)
        "CREATE INDEX IF NOT EXISTS idx_episodes_begun ON episodes(last_viewed_at) WHERE view_offset_ms > 0",
        "CREATE INDEX IF NOT EXISTS idx_movies_begun ON movies(last_viewed_at) WHERE view_offset_ms > 0",
        "CREATE INDEX IF NOT EXISTS idx_episodes_seen ON episodes("
        "show_id, last_viewed_at DESC, season_number DESC, episode_number DESC, play_count) WHERE play_count > 0",
    )

    @classmethod
    def _ensure_indexes(cls, conn) -> None:
        """Create indexes that depend on migration-added columns (after columns exist)."""
        for stmt in cls._POST_INDEXES:
            conn.execute(stmt)

    @staticmethod
    def _split_custom_posters(conn) -> None:
        """A hand-set collection poster used to live in poster_url beside the
        generated route; it moves to custom_poster_url (idempotent: only rows
        whose poster_url isn't our route, and whose custom slot is empty)."""
        try:
            conn.execute(
                "UPDATE collection_definitions SET custom_poster_url = poster_url, poster_url = NULL "
                "WHERE poster_url IS NOT NULL AND TRIM(poster_url) != '' "
                "AND poster_url NOT LIKE '/api/video/collections/%' "
                "AND (custom_poster_url IS NULL OR TRIM(custom_poster_url) = '')")
        except sqlite3.OperationalError:
            logger.debug("collection custom poster split skipped", exc_info=True)

    @staticmethod
    def _ensure_columns(conn) -> None:
        """Add any new columns to an existing DB (idempotent ALTER TABLE).

        The PRAGMA read is a hint, not the decision. It used to be the decision,
        and that is a check-then-act: two processes opening the same video DB at
        once both read "column absent", both ALTER, and the loser dies with
        "duplicate column name" — which _initialize_database rolls back and
        re-raises, so the whole database comes up unusable over a column that IS
        now there. Reproduced by the test suite under `-n 8`, where every xdist
        worker initialises the one shared temp DB; in production the same window
        is a restart racing a still-running worker.

        The error is swallowed ONLY for the duplicate, and only for the column
        this iteration was adding: any other OperationalError (locked, no such
        table, bad type) is still a real failure and still propagates. Losing
        the race means somebody else did the work — which is exactly the
        outcome asked for.
        """
        for table, col, coltype in _COLUMN_MIGRATIONS:
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if col in cols:
                continue
            try:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {coltype}")
            except sqlite3.OperationalError as e:
                if "duplicate column" not in str(e).lower():
                    raise
                logger.debug(
                    "video schema: %s.%s was added by another process mid-init", table, col)

    @staticmethod
    def _loosen_video_segments(conn) -> None:
        """skip markers' v79 table first had one row per (file, kind, source),
        so an .edl's second commercial break had nowhere to go. it never
        shipped like that, but a dev box that ran the branch has it: copy the
        rows into the table as schema.sql makes it now"""
        row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' "
                           "AND name = 'video_segments'").fetchone()
        if not row or "UNIQUE (media_file_id, kind, source)" not in (row[0] or ""):
            return
        cols = ("id, media_file_id, kind, start_s, end_s, source, confidence, extra, "
                "edited_by, created_at")
        conn.execute("ALTER TABLE video_segments RENAME TO video_segments_v79_old")
        conn.execute("DROP INDEX IF EXISTS idx_video_segments_file")
        conn.executescript(_SCHEMA_FILE.read_text(encoding="utf-8"))
        conn.execute(f"INSERT INTO video_segments ({cols}) SELECT {cols} FROM video_segments_v79_old")
        conn.execute("DROP TABLE video_segments_v79_old")

    @staticmethod
    def _run_data_migrations(conn, prev_version: int, *, had_markers: bool = True) -> None:
        """One-time data fixes, gated on the PRAGMA user_version the DB carried
        BEFORE this boot (fresh DBs start at 0 with empty tables, so every step
        is a no-op there)."""
        if prev_version < 61:
            # v61: anilist links anime by id through the anime id map now, so it
            # only ever touches anime. it was off by default only because the
            # old title search could score a live-action show: on for everyone
            # once, and every show looked at again by id (the queue only picks
            # titles the map knows, or animated ones for the strict fallback).
            conn.execute("INSERT INTO video_settings (key, value) VALUES ('anilist_enabled', '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'")
            conn.execute("UPDATE shows SET anilist_status = NULL, anilist_attempted = NULL")
        if prev_version < 64:
            # v64: the episode sync splits a season TMDB lumped by AniList's
            # entries too (no TVDB key needed, Thibs' Jujutsu Kaisen). AniList
            # ran for everyone at v61, so queue the shows it already linked.
            conn.execute(
                "UPDATE shows SET episodes_synced = 0 WHERE id IN ("
                + VideoDatabase._LUMPED_ANIME_SQL + ")")
        if prev_version < 68:
            # v68: the AniList split now reads a season the map still files
            # under a TMDB season that TMDB folded away (Dandadan), and is no
            # longer held back by a cour that isn't on TMDB yet (The Apothecary
            # Diaries) or a map offset one out (Tokyo Revengers). the episode
            # sync is one-time, so the shows it passed over are queued again.
            conn.execute(
                "UPDATE shows SET episodes_synced = 0 WHERE id IN ("
                + VideoDatabase._LUMPED_ANIME_SQL + ")")
        if prev_version < 69:
            # v69: a lumped season the server numbers TMDB's way keeps its one
            # season, and the episode sync now writes down each episode's split
            # number for search and subtitles (episode_scene_numbers). the sync
            # is one-time, so every show with episodes past where a later
            # season starts is queued again, owned or missing.
            conn.execute(
                "UPDATE shows SET episodes_synced = 0 WHERE tmdb_id IS NOT NULL "
                "AND episodes_synced = 1 AND id IN ("
                "SELECT a.item_id FROM video_anime a WHERE a.kind = 'show' "
                "AND a.tmdb_offset > 0 AND a.tmdb_season > 0 AND EXISTS ("
                "SELECT 1 FROM episodes e WHERE e.show_id = a.item_id "
                "AND e.season_number = a.tmdb_season AND e.episode_number > a.tmdb_offset))")
            conn.execute(
                "UPDATE shows SET episodes_synced = 0 WHERE id IN ("
                + VideoDatabase._LUMPED_ANIME_SQL + ")")
        if prev_version < 41:
            # v41 heal: the details backfill used to swallow failed TMDB calls
            # (429/5xx/timeout) into empty metadata and still mark
            # details_synced=1 — permanently, since the queue only picks
            # details_synced=0. Those burn victims sit matched-but-status-less
            # forever: no watchlist button (unknown status reads as ended), no
            # airing refresh, no calendar. The call-failure propagation is fixed
            # (clients.py raises now); this re-queues the already-burned rows for
            # one fresh attempt. Genuine TMDB 404s just settle back to synced.
            for tbl in ("shows", "movies"):
                conn.execute(
                    f"UPDATE {tbl} SET details_synced=0 "
                    f"WHERE tmdb_id IS NOT NULL AND details_synced=1 "
                    f"AND (status IS NULL OR TRIM(status) = '')")
        if prev_version < 49:
            # v49: per-profile watchlist/wishlist isolation. The tables were
            # global, so a non-admin saw the admin's lists (the music side is
            # per-profile). profile_id itself arrives via _COLUMN_MIGRATIONS
            # just above (existing rows land on 1 = admin); what remains is
            # making the uniqueness per-profile. video_watchlist's UNIQUE is a
            # table constraint → full rebuild. video_wishlist's uniques are
            # partial indexes → drop + recreate. Idempotent: each step checks
            # for the new shape first.
            # watchlist table rebuild. DDL failures propagate (like the v41
            # migration directly above) so the outer init rolls back instead of
            # committing a half-rebuilt table.
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='video_watchlist'").fetchone()
            if row and "UNIQUE(profile_id" not in (row[0] or ""):
                conn.execute("DROP TABLE IF EXISTS video_watchlist_new")
                conn.execute(
                    "CREATE TABLE video_watchlist_new ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "kind TEXT NOT NULL, tmdb_id INTEGER NOT NULL, "
                    "title TEXT NOT NULL, poster_url TEXT, "
                    "library_id INTEGER, "
                    "source TEXT NOT NULL DEFAULT 'tmdb', source_id TEXT, "
                    "state TEXT NOT NULL DEFAULT 'follow', "
                    "date_added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                    "lookback_years INTEGER, "
                    "profile_id INTEGER NOT NULL DEFAULT 1, "
                    "UNIQUE(profile_id, kind, tmdb_id))")
                old_cols = {r[1] for r in conn.execute(
                    "PRAGMA table_info(video_watchlist)").fetchall()}
                new_cols = ["id", "kind", "tmdb_id", "title", "poster_url",
                            "library_id", "source", "source_id", "state",
                            "date_added", "lookback_years", "profile_id"]
                shared = [c for c in new_cols if c in old_cols]
                cols = ", ".join(shared)
                conn.execute(
                    f"INSERT INTO video_watchlist_new ({cols}) "
                    f"SELECT {cols} FROM video_watchlist")
                conn.execute("DROP TABLE video_watchlist")
                conn.execute(
                    "ALTER TABLE video_watchlist_new RENAME TO video_watchlist")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_video_watchlist_kind "
                    "ON video_watchlist(kind)")
                logger.info("v49: rebuilt video_watchlist with per-profile UNIQUE")
            for idx, cols, kind in (
                ("idx_video_wishlist_movie", "(profile_id, tmdb_id)", "movie"),
                ("idx_video_wishlist_episode",
                 "(profile_id, tmdb_id, season_number, episode_number)", "episode"),
                ("idx_video_wishlist_video", "(profile_id, source_id)", "video"),
            ):
                row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='index' "
                    "AND name=?", (idx,)).fetchone()
                if row and "profile_id" not in (row[0] or ""):
                    conn.execute(f"DROP INDEX IF EXISTS {idx}")
                    conn.execute(
                        f"CREATE UNIQUE INDEX {idx} ON video_wishlist{cols} "
                        f"WHERE kind = '{kind}'")
                    logger.info("v49: rebuilt %s as per-profile", idx)
        if prev_version < 56:
            # v56: TMDB lumps some anime into one long season (Jujutsu Kaisen
            # S01E01-59) and the episode sync filed the overflow as missing
            # rows next to the server's real S02/S03. the sync now files them
            # under TVDB's numbers and retires the leftovers, but the full
            # sync is one-time, so re-queue the shows that look like that:
            # missing rows past the server's last episode of a season, with
            # the server holding a later season. (dev ran this as v55 while
            # the tvdb worker was still eating the queue, so it runs again.)
            conn.execute(
                "UPDATE shows SET episodes_synced=0 WHERE episodes_synced=1 "
                "AND tmdb_id IS NOT NULL AND tvdb_id IS NOT NULL AND id IN ("
                "SELECT e.show_id FROM episodes e WHERE e.server_id IS NULL "
                "AND COALESCE(e.has_file, 0)=0 AND e.season_number>0 "
                "AND e.episode_number > (SELECT MAX(s.episode_number) FROM episodes s "
                "WHERE s.show_id=e.show_id AND s.season_number=e.season_number "
                "AND s.server_id IS NOT NULL) "
                "AND EXISTS (SELECT 1 FROM episodes l WHERE l.show_id=e.show_id "
                "AND l.season_number>e.season_number AND l.server_id IS NOT NULL))")

        if prev_version < 75:
            # v75: the asks already logged take their request's kind
            conn.execute(
                "UPDATE video_request_log SET kind=(SELECT r.kind FROM video_requests r "
                "WHERE r.id=video_request_log.request_id) WHERE kind IS NULL")

        if prev_version < 73:
            # v73: the request limit counts from video_request_log, so the
            # requests already filed count as they did before
            conn.execute(
                "INSERT OR IGNORE INTO video_request_log (profile_id, request_id, created_at, kind) "
                "SELECT profile_id, id, created_at, kind FROM video_requests")

        if prev_version < 59:
            # v59: the v56 regroup moved an episode only to a TVDB episode on
            # the same day, and late-night anime slips a day between TMDB and
            # TVDB, so Jujutsu Kaisen kept phantom S1E32-35 and S1E46 (Thibs).
            # the regroup takes a day either side now; re-queue the shows still
            # carrying a missing row numbered past TVDB's season that sits
            # within a day of an episode in a later TVDB season. 31 shows on
            # Boulder's db, not the 495 the v56 query matches today.
            conn.execute(
                "UPDATE shows SET episodes_synced=0 WHERE id IN ("
                "SELECT DISTINCT s.id FROM shows s "
                "JOIN tvdb_episode_cache t ON t.tvdb_id = s.tvdb_id "
                "JOIN episodes e ON e.show_id = s.id AND e.season_number = t.season_number "
                "WHERE s.episodes_synced=1 AND s.tmdb_id IS NOT NULL AND e.season_number > 0 "
                "AND e.server_id IS NULL AND COALESCE(e.has_file, 0)=0 AND e.air_date IS NOT NULL "
                "AND e.episode_number > (SELECT MAX(CAST(json_extract(j.value, '$[0]') AS INTEGER)) "
                "  FROM json_each(t.episodes) j) "
                "AND EXISTS (SELECT 1 FROM tvdb_episode_cache t2, json_each(t2.episodes) k "
                "  WHERE t2.tvdb_id = s.tvdb_id AND t2.season_number > e.season_number "
                "  AND ABS(julianday(json_extract(k.value, '$[1]')) "
                "          - julianday(substr(e.air_date, 1, 10))) <= 1))")

        # season monitoring: the season toggle used to write only the episodes
        # while the Your library tab read seasons.monitored, which nothing
        # wrote, so every season read back as monitored. carry what was
        # already chosen over once: a season whose episodes are ALL
        # unmonitored was turned off by hand. gated on a marker key, not on
        # user_version, so it can't collide with another change taking the
        # next schema number.
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._SEASON_MONITOR_MARKER,)).fetchone() is None:
            moved = conn.execute(
                "UPDATE seasons SET monitored = 0, monitor_locked = 1 "
                "WHERE monitored = 1 AND (show_id, season_number) IN ("
                "SELECT show_id, season_number FROM episodes "
                "GROUP BY show_id, season_number HAVING MAX(monitored) = 0)").rowcount
            # review 5 R5-M-2: a Specials season with only SOME episodes
            # unmonitored was also set by hand. unlocked, Monitor Specials
            # off then on re-monitored every one of them. lock it as it is
            moved += conn.execute(
                "UPDATE seasons SET monitor_locked = 1 "
                "WHERE season_number = 0 AND monitor_locked = 0 AND show_id IN ("
                "SELECT show_id FROM episodes WHERE season_number = 0 "
                "GROUP BY show_id HAVING MIN(monitored) = 0 AND MAX(monitored) = 1)").rowcount
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._SEASON_MONITOR_MARKER,))
            if moved:
                logger.info("season monitoring: %d unmonitored season(s) carried over", moved)

        # v66 (#2029): the movie wishlist is unique per library now
        # (idx_video_wishlist_movie_lib), so a 4K copy can be wished beside
        # the 1080p one. the old one-per-movie index goes, on every start,
        # after the v49 step above that may have just rebuilt it
        conn.execute("DROP INDEX IF EXISTS idx_video_wishlist_movie")

        # streaming_count is new: a title the streaming worker already found a
        # service for has its name but no count, and the worker only visits a
        # row once. send those back through the queue once; the name stays
        # (backfill_mark never clobbers), only the count is filled. not_found
        # rows already mean 0 and are left alone
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._STREAMING_COUNT_MARKER,)).fetchone() is None:
            requeued = 0
            for tbl in ("movies", "shows"):
                requeued += conn.execute(
                    f"UPDATE {tbl} SET streaming_status = NULL "
                    "WHERE streaming_status = 'ok' AND streaming_count IS NULL").rowcount
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._STREAMING_COUNT_MARKER,))
            if requeued:
                logger.info("streaming: %d title(s) queued once to count their services", requeued)

        # trakt_lists is new: a title Trakt already rated has no list count,
        # and the worker only visits a row once. send those back through the
        # queue once; the rating stays (backfill_mark never clobbers)
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._TRAKT_LISTS_MARKER,)).fetchone() is None:
            requeued = 0
            for tbl in ("movies", "shows"):
                requeued += conn.execute(
                    f"UPDATE {tbl} SET trakt_status = NULL "
                    "WHERE trakt_status = 'ok' AND trakt_lists IS NULL").rowcount
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._TRAKT_LISTS_MARKER,))
            if requeued:
                logger.info("trakt: %d title(s) queued once to count their lists", requeued)

        # TVDB now reads a series' remoteIds (its IMDb and TMDB ids), but the
        # worker only visits a matched show once. send the matched shows still
        # missing either id back through the queue once; enrichment only fills
        # empty columns, so nothing a show already has changes
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._TVDB_REMOTE_IDS_MARKER,)).fetchone() is None:
            requeued = conn.execute(
                "UPDATE shows SET tvdb_match_status = NULL "
                "WHERE tvdb_match_status = 'matched' AND tvdb_id IS NOT NULL "
                "AND (imdb_id IS NULL OR imdb_id = '' OR tmdb_id IS NULL)").rowcount
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._TVDB_REMOTE_IDS_MARKER,))
            if requeued:
                logger.info("tvdb: %d show(s) queued once to read their linked ids", requeued)

        # a season's tail was filed under TVDB's next season even where TMDB has
        # that season itself (Hunter x Hunter, Dragon Ball Z Kai): episodes twice
        # in the list, or lost under another one's number (#3036). the full sync
        # puts it right but is one-time, so those shows go through it once more:
        # a missing row that repeats another season's episode, or a season that
        # starts weeks away from where TVDB, already asked, starts it
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._SEASON_CUT_MARKER,)).fetchone() is None:
            requeued = conn.execute(
                "UPDATE shows SET episodes_synced = 0 WHERE episodes_synced = 1 "
                "AND tmdb_id IS NOT NULL AND id IN ("
                "SELECT show_id FROM episodes WHERE season_number > 0 AND air_date <> '' "
                "AND title <> '' AND title NOT GLOB 'Episode [0-9]*' "
                "GROUP BY show_id, air_date, title HAVING COUNT(DISTINCT season_number) > 1 "
                "AND SUM(server_id IS NULL AND COALESCE(has_file, 0) = 0) > 0 "
                "UNION SELECT s.id FROM shows s JOIN tvdb_episode_cache t ON t.tvdb_id = s.tvdb_id "
                "JOIN episodes e ON e.show_id = s.id AND e.season_number = t.season_number "
                "AND e.episode_number = 1 WHERE t.season_number > 1 AND e.air_date <> '' "
                "AND json_extract(t.episodes, '$[0][0]') = 1 "
                "AND ABS(julianday(json_extract(t.episodes, '$[0][1]')) "
                "        - julianday(substr(e.air_date, 1, 10))) > 7)").rowcount
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._SEASON_CUT_MARKER,))
            if requeued:
                logger.info("episodes: %d show(s) queued once to sort out their seasons", requeued)

        # the chart presets are named by kind now ("Trending Movies This Week",
        # not two "Trending This Week"). one made from the old preset and never
        # renamed or changed takes the new name, once. and the saved members
        # get put in each collection's sort order on their next resolve: the
        # player's home rows show them in it
        if conn.execute("SELECT 1 FROM video_settings WHERE key = ?",
                        (VideoDatabase._COLLECTION_HOME_MARKER,)).fetchone() is None:
            from core.video.collections.presets import rename_legacy_charts
            renamed = rename_legacy_charts(conn)
            conn.execute("UPDATE collection_members SET library_sig = NULL")
            conn.execute("INSERT INTO video_settings (key, value) VALUES (?, '1') "
                         "ON CONFLICT(key) DO UPDATE SET value = '1'",
                         (VideoDatabase._COLLECTION_HOME_MARKER,))
            if renamed:
                logger.info("collections: %d chart(s) renamed to say movies or shows", renamed)

        if 0 < prev_version < 79 or (prev_version == 79 and not had_markers):
            # v79: skip markers can be written next to the videos as .edl
            # files. a new library does that by default; one that was here
            # before only when someone switches it on. a v79 db without the
            # markers tables came from video levelling's v79 (now v80), so it
            # never had this step
            conn.execute(
                "UPDATE video_libraries SET options = json_set("
                "CASE WHEN json_valid(options) THEN options ELSE '{}' END, "
                "'$.markers_write', json('false'))")

    _SEASON_MONITOR_MARKER = "season_monitor_backfill_done"
    _SEASON_CUT_MARKER = "season_cut_resync_done"
    _STREAMING_COUNT_MARKER = "streaming_count_backfill_done"
    _TRAKT_LISTS_MARKER = "trakt_lists_backfill_done"
    _TVDB_REMOTE_IDS_MARKER = "tvdb_remote_ids_backfill_done"
    _COLLECTION_HOME_MARKER = "collection_home_guide_done"

    # ── enrichment plumbing (per-source match status, like music) ─────────────
    def enrichment_next(self, service: str, retry_days: int = 30, priority=None) -> dict | None:
        """Next item that needs enrichment for a service: pending (never tried)
        first, then a not_found item older than retry_days. Returns
        {kind, id, title, year, known_id} or None. ``known_id`` is the provider
        id the media server already supplied (e.g. tmdb_id/tvdb_id) so the worker
        can enrich BY ID instead of re-searching by title.

        ``priority`` ('movie'/'show') pins a kind to be processed first across the
        queue — drives the modal's 'Process first everywhere' control."""
        kinds = _ENRICH.get(service)
        if not kinds:
            return None
        items = list(kinds.items())
        if priority in kinds:
            items.sort(key=lambda kv: 0 if kv[0] == priority else 1)
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retry_days)).strftime("%Y-%m-%d %H:%M:%S")
        conn = self._get_connection()

        def _first(tbl, idc, sc):
            # +id: walk the narrow index, not the table in the order of its ids
            return conn.execute(
                f"SELECT id, title, year, {idc} FROM {tbl} "
                f"WHERE id=(SELECT MIN(+id) FROM {tbl} WHERE {sc} IS NULL)").fetchone()

        def _row(row, kind, idc):
            # the ids and file names a name search is checked against: an imdb
            # id the row has wins over the name, and a year-less row takes the
            # year its files are named with (The Super, 2018, not Mario)
            hints = self._match_hints(conn, kind, row["id"])
            return {"kind": kind, "id": row["id"], "title": row["title"],
                    "year": row["year"], "known_id": row[idc], **hints}

        try:
            for kind, (tbl, idc, sc, _ac) in items:
                row = _first(tbl, idc, sc)
                if row:
                    return _row(row, kind, idc)
            for kind, (tbl, idc, sc, ac) in items:
                row = conn.execute(
                    f"SELECT id, title, year, {idc} FROM {tbl} "
                    f"WHERE {sc} IN ('not_found','error') "
                    f"AND ({ac} IS NULL OR {ac} < ?) ORDER BY {ac} LIMIT 1", (cutoff,)).fetchone()
                if row:
                    return _row(row, kind, idc)
            return None
        finally:
            conn.close()

    def enrichment_apply(self, service: str, kind: str, item_id: int, matched: bool,
                         external_id=None, metadata: dict | None = None,
                         error: bool = False, review: bool = False) -> None:
        """Record a match result: set match_status + last_attempted, the external
        id (when matched), and any whitelisted metadata columns.

        Status is one of 'matched' / 'not_found' / 'error'. 'error' means the
        lookup CALL failed (network/rate-limit/timeout) — distinct from a genuine
        'not_found' so a transient blip isn't permanently recorded as "no match"
        (mirrors the music workers). Both 'not_found' and 'error' are retried by
        enrichment_next after retry_days. ``review``: the id the row carries is
        gone from the provider (#2662); the row keeps its id and its art and
        waits for the person, never asked again on its own."""
        spec = _ENRICH.get(service, {}).get(kind)
        if not spec:
            return
        tbl, idc, sc, ac = spec
        allowed = _ENRICH_META_COLS.get(tbl, set())
        status = ("matched" if matched else "review" if review
                  else "error" if error else "not_found")
        # On legacy DBs tmdb_id/tvdb_id may still carry a UNIQUE index; if a match
        # would collide with another row's id we drop the id columns and keep the
        # existing (authoritative) id, still recording status + metadata.
        id_cols = {"tmdb_id", "tvdb_id", "imdb_id"}

        def build(include_ids, locked):
            sets = [f"{sc}=?", f"{ac}=CURRENT_TIMESTAMP"]
            params = [status]
            # a locked id is the user's re-point: a worker's own match never
            # overrides it (status/metadata still record)
            if matched and external_id is not None and include_ids and idc not in locked:
                sets.append(f"{idc}=?")
                params.append(external_id)
            for col, val in (metadata or {}).items():
                if val is None or col not in allowed or col in locked:
                    continue
                if not include_ids and col in id_cols:
                    continue
                # BACKFILL: only fill a column the server left empty — enrichment
                # fills gaps, it never clobbers data the media server provided.
                sets.append(f"{col}=COALESCE(NULLIF({col}, ''), ?)")
                params.append(val)
            params.append(item_id)
            return f"UPDATE {tbl} SET {', '.join(sets)} WHERE id=?", params

        conn = self._get_connection()
        try:
            # User-locked fields belong to the user — enrichment never touches
            # them, not even to fill a deliberately-blanked value.
            locked = self._locked_fields_set(conn, tbl, item_id)
            had_tmdb = None
            if service == "tvdb" and tbl == "shows" and metadata and (
                    metadata.get("tmdb_id") is not None or metadata.get("imdb_id")):
                had_tmdb = conn.execute("SELECT tmdb_id, imdb_id FROM shows WHERE id=?",
                                        (item_id,)).fetchone()
                # the ids TVDB links the series to only fill a gap when they
                # agree with the ids the show already has: a series that names
                # another TMDB or IMDb id is another show (a stored tvdb id that
                # was a title-search guess), and its other id would be wrong too
                if had_tmdb is not None and _ids_disagree(had_tmdb, metadata):
                    metadata = {k: v for k, v in metadata.items() if k not in ("tmdb_id", "imdb_id")}
                    had_tmdb = None
            sql, params = build(True, locked)
            try:
                conn.execute(sql, params)
            except sqlite3.IntegrityError:
                conn.rollback()
                sql, params = build(False, locked)   # keep existing id, just record status/metadata
                conn.execute(sql, params)
            # a TMDB id TVDB just filled in: TMDB can now enrich the show by id,
            # so send it back through TMDB's queue rather than wait out a
            # not_found retry
            if had_tmdb is not None and had_tmdb["tmdb_id"] is None and metadata.get("tmdb_id") is not None:
                conn.execute("UPDATE shows SET tmdb_match_status = NULL, tmdb_last_attempted = NULL "
                             "WHERE id=? AND tmdb_id IS NOT NULL "
                             "AND COALESCE(tmdb_match_status, '') != 'matched'", (item_id,))
            # Genres backfill — only when the item has none yet (enrichment fills
            # the gap the server didn't). Written to the normalised link tables.
            genres = (metadata or {}).get("genres")
            link = {"movies": ("movie_genres", "movie_id"),
                    "shows": ("show_genres", "show_id")}.get(tbl)
            if matched and genres and link and "genres" not in locked:
                lt, oc = link
                has = conn.execute(f"SELECT 1 FROM {lt} WHERE {oc}=? LIMIT 1", (item_id,)).fetchone()
                if not has:
                    self._set_genres(conn, lt, oc, item_id, genres)
            # Studios / networks — TMDB is the authority for the FULL company list (the media
            # server only exposes one), so REPLACE the link table on every match rather than
            # gap-fill. This is what makes studio/network collections complete (a title made by
            # several companies lands in every one). The scalar studio/network column is left as
            # the server/first value for display.
            if matched:
                studios = (metadata or {}).get("studios")
                if tbl == "movies" and studios and "studio" not in locked:
                    self._set_named_links(conn, "movie_studios", "movie_id", "studios", "studio_id",
                                          item_id, studios)
                networks = (metadata or {}).get("networks")
                if tbl == "shows" and networks and "network" not in locked:
                    self._set_named_links(conn, "show_networks", "show_id", "networks", "network_id",
                                          item_id, networks)
            # Cast/crew backfill — only when the item has none yet (gap-fill).
            cast = (metadata or {}).get("cast")
            crew = (metadata or {}).get("crew")
            if matched and (cast or crew) and tbl in ("movies", "shows"):
                oc = "movie_id" if tbl == "movies" else "show_id"
                has = conn.execute(f"SELECT 1 FROM credits WHERE {oc}=? LIMIT 1", (item_id,)).fetchone()
                if not has:
                    self._set_credits(conn, oc, item_id, cast or [], crew or [])
            # Per-season poster backfill (TMDB) — fills only seasons the server
            # left without art.
            seasons_meta = (metadata or {}).get("seasons")
            if matched and seasons_meta and tbl == "shows" and not conn.execute(
                    # TMDB's seasons aren't this show's (#3224)
                    "SELECT 1 FROM show_season_orders o JOIN shows s ON s.tmdb_id=o.tmdb_id WHERE s.id=?",
                    (item_id,)).fetchone():
                for s in seasons_meta:
                    sn, purl = s.get("season_number"), s.get("poster_url")
                    if sn is None or not purl:
                        continue
                    conn.execute(
                        "UPDATE seasons SET poster_url=COALESCE(NULLIF(poster_url, ''), ?) "
                        "WHERE show_id=? AND season_number=?", (purl, item_id, sn))
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _status_counts(conn, tbl: str, status_col: str, matched: str, where: str = "1=1") -> dict:
        """how many rows have which answer, in one walk (it was one walk each)"""
        n = dict(conn.execute(
            f"SELECT {status_col}, COUNT(*) FROM {tbl} WHERE {where} GROUP BY {status_col}").fetchall())
        return {"matched": n.get(matched, 0), "not_found": n.get("not_found", 0),
                "errors": n.get("error", 0), "pending": n.get(None, 0)}

    def enrichment_breakdown(self, service: str) -> dict:
        if service == "omdb":
            return self._ratings_breakdown()
        if service == "ryd":
            return self.youtube_enrich_breakdown("ryd_status")
        if service == "sponsorblock":
            return self.youtube_enrich_breakdown("sb_status")
        if service in _BACKFILL:
            return self.backfill_breakdown(service)
        kinds = _ENRICH.get(service, {})
        out = {}
        conn = self._get_connection()
        try:
            for kind, (tbl, _idc, sc, _ac) in kinds.items():
                out[kind] = self._status_counts(conn, tbl, sc, "matched")
            # TMDB also cascades episode art (still) backfill from the show worker,
            # so the manager sees episode coverage. Not a queue (matched = has a
            # still; the rest are "pending" art) — kept out of the idle/pending
            # calc by the worker so it never blocks "Complete".
            if service == "tmdb":
                total = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
                with_still = conn.execute(
                    "SELECT COUNT(*) FROM episodes WHERE still_url IS NOT NULL AND still_url<>''").fetchone()[0]
                out["episode"] = {"matched": with_still, "not_found": 0, "errors": 0,
                                  "pending": total - with_still, "coverage_only": True}
            return out
        finally:
            conn.close()

    # ── backfill-worker plumbing (artwork / subtitles, by id) ─────────────────
    def backfill_next(self, service: str) -> dict | None:
        """Next library item needing a backfill service: a row that already has the
        id the service needs and no status yet. Returns
        {kind, id, title, tmdb_id, imdb_id[, tvdb_id]} or None."""
        kinds = _BACKFILL.get(service)
        if not kinds:
            return None
        conn = self._get_connection()
        try:
            for kind, (tbl, sc, _ac, has_id) in kinds.items():
                cols = "id, title, tmdb_id, imdb_id, year" + (", tvdb_id" if tbl == "shows" else "")
                row = conn.execute(
                    f"SELECT {cols} FROM {tbl} WHERE id="
                    f"(SELECT MIN(+id) FROM {tbl} WHERE {sc} IS NULL AND {has_id})").fetchone()
                if row:
                    d = dict(row)
                    d["kind"] = kind
                    return d
            return None
        finally:
            conn.close()

    def backfill_mark(self, service: str, kind: str, item_id: int, status: str,
                      columns: dict | None = None) -> None:
        """Record a backfill result (status + attempted) and gap-fill whitelisted
        columns (COALESCE — never clobbers). status: 'ok'|'not_found'|'error'."""
        spec = _BACKFILL.get(service, {}).get(kind)
        if not spec:
            return
        tbl, sc, ac, _has = spec
        allowed = _BACKFILL_COLS.get(service, set())
        sets = [f"{sc}=?", f"{ac}=CURRENT_TIMESTAMP"]
        params: list = [status]
        for col, val in (columns or {}).items():
            if val is None or col not in allowed:
                continue
            sets.append(f"{col}=COALESCE(NULLIF({col}, ''), ?)")
            params.append(val)
        params.append(item_id)
        conn = self._get_connection()
        try:
            conn.execute(f"UPDATE {tbl} SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
        finally:
            conn.close()

    # ── the anime layer (AniList) ────────────────────────────────────────────
    _ANIME_MAP_COLS = ("anilist_id", "mal_id", "anidb_id", "format", "tvdb_id", "tvdb_season",
                       "tvdb_offset", "tmdb_tv", "tmdb_season", "tmdb_offset", "tmdb_movie",
                       "imdb_id")

    def anime_map_count(self) -> int:
        conn = self._get_connection()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM anime_id_map").fetchone()[0])
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def replace_anime_map(self, rows) -> None:
        """swap the whole id map in one transaction (a fetch is all or nothing)"""
        cols = self._ANIME_MAP_COLS
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM anime_id_map")
            conn.executemany(
                f"INSERT OR REPLACE INTO anime_id_map ({', '.join(cols)}) "
                f"VALUES ({', '.join('?' for _ in cols)})",
                [tuple(r.get(c) for c in cols) for r in rows])
            conn.commit()
        finally:
            conn.close()

    def anime_map_entries(self, kind: str, *, tmdb_id=None, tvdb_id=None, imdb_id=None) -> list:
        """the AniList entries the id map gives a library title, season order.
        a show by its tvdb id (the map's own numbering), else its tmdb tv id;
        a movie by its tmdb id, else its imdb id."""
        conn = self._get_connection()
        try:
            if kind == "movie":
                where, args = [], []
                if tmdb_id:
                    where.append("tmdb_movie = ?")
                    args.append(int(tmdb_id))
                if imdb_id:
                    where.append("(imdb_id = ? AND format = 'MOVIE')")
                    args.append(str(imdb_id))
                if not where:
                    return []
                sql = f"SELECT * FROM anime_id_map WHERE {' OR '.join(where)} ORDER BY anilist_id"
            else:
                if tvdb_id:
                    sql, args = ("SELECT * FROM anime_id_map WHERE tvdb_id = ? AND format <> 'MOVIE' "
                                 "ORDER BY COALESCE(tvdb_season, 999), tvdb_offset", [int(tvdb_id)])
                elif tmdb_id:
                    sql, args = ("SELECT * FROM anime_id_map WHERE tmdb_tv = ? "
                                 "ORDER BY COALESCE(tmdb_season, 999), tmdb_offset", [int(tmdb_id)])
                else:
                    return []
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        except (sqlite3.Error, ValueError, TypeError):
            return []
        finally:
            conn.close()

    def save_anime_entries(self, kind: str, item_id: int, rows) -> None:
        """replace one title's AniList entries with what was just fetched"""
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM video_anime WHERE kind=? AND item_id=?", (kind, int(item_id)))
            for r in rows or []:
                conn.execute(
                    "INSERT OR REPLACE INTO video_anime (kind, item_id, anilist_id, mal_id, "
                    "tvdb_season, tvdb_offset, tmdb_season, tmdb_offset, format, status, episodes, "
                    "season_year, score, popularity, site_url, title_romaji, title_english, "
                    "title_native, synonyms, studios, next_episode, next_airing_at, cover_url, "
                    "banner_url, synced_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                    "?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (kind, int(item_id), r["anilist_id"], r.get("mal_id"),
                     r.get("tvdb_season"), r.get("tvdb_offset") or 0,
                     r.get("tmdb_season"), r.get("tmdb_offset") or 0,
                     r.get("format"), r.get("status"), r.get("episodes"), r.get("season_year"),
                     r.get("score"), r.get("popularity"), r.get("site_url"),
                     r.get("title_romaji"), r.get("title_english"), r.get("title_native"),
                     json.dumps(r.get("synonyms") or []), json.dumps(r.get("studios") or []),
                     r.get("next_episode"), r.get("next_airing_at"),
                     r.get("cover_url"), r.get("banner_url")))
            conn.commit()
        finally:
            conn.close()

    # a show whose AniList entries say a later season starts inside a TMDB
    # season (anime_regroup's offsets) while that season still holds missing
    # rows past the start: TMDB's lump, waiting for the episode sync to split it
    _LUMPED_ANIME_SQL = (
        "SELECT DISTINCT a.item_id FROM video_anime a "
        "JOIN shows s ON s.id = a.item_id "
        "WHERE a.kind = 'show' AND a.tmdb_offset > 0 AND a.tmdb_season > 0 "
        "AND s.tmdb_id IS NOT NULL AND s.episodes_synced = 1 "
        "AND EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = a.item_id "
        "  AND e.season_number = a.tmdb_season AND e.episode_number > a.tmdb_offset "
        "  AND e.server_id IS NULL AND COALESCE(e.has_file, 0) = 0) "
        # or the map files a later entry under a TMDB season this show doesn't
        # have (TMDB folded it into an earlier one: Dandadan's second season),
        # and the entry before it holds more missing episodes than it has
        "UNION "
        "SELECT DISTINCT a.item_id FROM video_anime a "
        "JOIN shows s ON s.id = a.item_id "
        "JOIN video_anime p ON p.kind = 'show' AND p.item_id = a.item_id "
        "  AND p.tvdb_season = a.tvdb_season - 1 AND p.tmdb_season > 0 AND p.episodes > 0 "
        "WHERE a.kind = 'show' AND a.tmdb_season > 1 AND COALESCE(a.tmdb_offset, 0) = 0 "
        "AND s.tmdb_id IS NOT NULL AND s.episodes_synced = 1 "
        "AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = a.item_id "
        "  AND e.season_number = a.tmdb_season) "
        "AND EXISTS (SELECT 1 FROM episodes e WHERE e.show_id = a.item_id "
        "  AND e.season_number = p.tmdb_season AND e.episode_number > p.episodes "
        "  AND e.server_id IS NULL AND COALESCE(e.has_file, 0) = 0)")

    def requeue_lumped_anime(self, show_id=None) -> int:
        """queue the episode sync again for a show TMDB lumped that AniList
        can split (one show, or all of them). returns shows queued."""
        sql, args = "SELECT item_id FROM (" + self._LUMPED_ANIME_SQL + ")", []
        if show_id is not None:
            sql += " WHERE item_id = ?"
            args.append(int(show_id))
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE shows SET episodes_synced = 0 WHERE id IN ({sql})", args)
            conn.commit()
            return int(cur.rowcount or 0)
        except (sqlite3.Error, ValueError, TypeError):
            return 0
        finally:
            conn.close()

    def anime_entries(self, kind: str, item_id) -> list:
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_anime WHERE kind=? AND item_id=? "
                "ORDER BY COALESCE(tvdb_season, 999), tvdb_offset, anilist_id",
                (kind, int(item_id))).fetchall()
        except (sqlite3.Error, ValueError, TypeError):
            return []
        finally:
            conn.close()
        out = []
        for r in rows:
            d = dict(r)
            for k in ("synonyms", "studios"):
                try:
                    d[k] = json.loads(d.get(k) or "[]")
                except (TypeError, ValueError):
                    d[k] = []
            out.append(d)
        return out

    def anime_main_entry(self, kind: str, item_id) -> dict | None:
        """the entry that stands for the whole title: a movie's own, a show's
        first regular season (else whatever came first)"""
        rows = self.anime_entries(kind, item_id)
        regular = [r for r in rows if (r.get("tvdb_season") or 0) >= 1 and r.get("format") != "MOVIE"]
        return (regular or rows or [None])[0]

    _ANIME_PUBLIC = ("anilist_id", "tvdb_season", "format", "status", "episodes", "season_year",
                     "score", "site_url", "title_romaji", "title_english", "title_native",
                     "studios", "next_episode", "next_airing_at")

    def anime_summary(self, kind: str, item_id) -> dict | None:
        """the anime layer for a detail page: the entry that stands for the
        title and every season's, or None for a title that isn't anime"""
        rows = self.anime_entries(kind, item_id)
        if not rows:
            return None
        main = self.anime_main_entry(kind, item_id) or rows[0]
        slim = lambda r: {k: r.get(k) for k in self._ANIME_PUBLIC}   # noqa: E731
        return {"main": slim(main), "entries": [slim(r) for r in rows]}

    def anime_touch_synced(self, kind: str, item_id: int) -> None:
        """an airing refresh that came back empty or failed still counts as a
        look: without it the same show is due again on the very next tick"""
        conn = self._get_connection()
        try:
            conn.execute("UPDATE video_anime SET synced_at=CURRENT_TIMESTAMP WHERE kind=? AND item_id=?",
                         (kind, int(item_id)))
            conn.commit()
        except (sqlite3.Error, ValueError, TypeError):
            pass
        finally:
            conn.close()

    def anime_airing_due(self, days: int) -> dict | None:
        """a releasing show whose AniList facts are older than ``days``: the
        next episode's countdown moves on"""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT s.id, s.title, s.tmdb_id, s.imdb_id, s.year, s.tvdb_id FROM video_anime a "
                "JOIN shows s ON s.id = a.item_id WHERE a.kind='show' AND a.status='RELEASING' "
                "AND a.synced_at < datetime('now', ?) ORDER BY a.synced_at LIMIT 1",
                (f"-{int(days)} days",)).fetchone()
        except sqlite3.Error:
            return None
        finally:
            conn.close()
        if not row:
            return None
        d = dict(row)
        d["kind"] = "show"
        return d

    def anime_titles_for(self, kind: str, tmdb_id, season=None) -> list:
        """the names a release of this anime may carry, for the release search
        and its title check. a season gets its own AniList entry's names plus
        the show's base name; synonyms are per season ("JJK2" is season 2's,
        and must never accept a season-2 release for season 1)."""
        from core.video.anilist import search_titles
        if not tmdb_id:
            return []
        conn = self._get_connection()
        try:
            if kind == "movie":
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM movies WHERE tmdb_id=?", (int(tmdb_id),)).fetchall()]
                k = "movie"
            else:
                ids = [r[0] for r in conn.execute(
                    "SELECT id FROM shows WHERE tmdb_id=?", (int(tmdb_id),)).fetchall()]
                k = "show"
        except (sqlite3.Error, ValueError, TypeError):
            return []
        finally:
            conn.close()
        rows = []
        for item_id in ids[:1]:
            rows = self.anime_entries(k, item_id)
        if not rows:
            return []
        if k == "movie":
            return search_titles(rows)
        base = [r for r in rows if r.get("tvdb_season") == 1] or rows[:1]
        names = search_titles([{"title_romaji": base[0].get("title_romaji"),
                                "title_english": base[0].get("title_english")}])
        if season is not None:
            try:
                s = int(season)
            except (TypeError, ValueError):
                s = None
            if s is not None:
                names += search_titles([r for r in rows if r.get("tvdb_season") == s])
        out, seen = [], set()
        for n in names:
            if n.lower() not in seen:
                seen.add(n.lower())
                out.append(n)
        return out

    def backfill_breakdown(self, service: str) -> dict:
        kinds = _BACKFILL.get(service, {})
        out = {}
        conn = self._get_connection()
        try:
            for kind, (tbl, sc, _ac, has_id) in kinds.items():
                out[kind] = self._status_counts(conn, tbl, sc, "ok", has_id)
            return out
        finally:
            conn.close()

    # ── per-video YouTube enrichment (no-key: RYD votes + SponsorBlock) ────────
    def youtube_enrich_next(self, status_col: str) -> dict | None:
        """Next cached YouTube video missing a per-video enrichment. status_col is
        'ryd_status' or 'sb_status'. Distinct by youtube_id (a video shared across
        playlists is enriched once). Returns {kind:'video', id, name, youtube_id}."""
        if status_col not in ("ryd_status", "sb_status", "dearrow_status"):
            return None
        conn = self._get_connection()
        try:
            # one nobody asked about yet, else one asked for other things only.
            # both from an index: every video's title was read to find none
            found = conn.execute(
                "SELECT cv.youtube_id FROM youtube_channel_videos cv WHERE NOT EXISTS ("
                "SELECT 1 FROM youtube_video_stats s WHERE s.youtube_id = cv.youtube_id) LIMIT 1").fetchone()
            found = found or conn.execute(
                f"SELECT youtube_id FROM youtube_video_stats WHERE {status_col} IS NULL "
                "AND youtube_id IN (SELECT youtube_id FROM youtube_channel_videos) LIMIT 1").fetchone()
            if not found:
                return None
            row = conn.execute("SELECT youtube_id, title FROM youtube_channel_videos WHERE youtube_id=? LIMIT 1",
                               (found[0],)).fetchone()
            # "title" is what the worker base class logs/displays (movie/show
            # feeds use it) — the old name-only shape made every YouTube
            # enrichment log as "Enriched video 'None'".
            return {"kind": "video", "id": row["youtube_id"], "title": row["title"],
                    "name": row["title"], "youtube_id": row["youtube_id"]}
        finally:
            conn.close()

    def apply_youtube_votes(self, youtube_id, like_count, dislike_count, status: str) -> None:
        yid = str(youtube_id or "").strip()
        if not yid:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO youtube_video_stats "
                "(youtube_id, like_count, dislike_count, ryd_status, ryd_attempted) "
                "VALUES (?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(youtube_id) DO UPDATE SET "
                "like_count=COALESCE(excluded.like_count, like_count), "
                "dislike_count=COALESCE(excluded.dislike_count, dislike_count), "
                "ryd_status=excluded.ryd_status, ryd_attempted=CURRENT_TIMESTAMP",
                (yid, like_count, dislike_count, status))
            conn.commit()
        finally:
            conn.close()

    def apply_youtube_segments(self, youtube_id, segments, status: str) -> None:
        yid = str(youtube_id or "").strip()
        if not yid:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO youtube_video_stats (youtube_id, sb_status, sb_attempted) "
                "VALUES (?,?,CURRENT_TIMESTAMP) ON CONFLICT(youtube_id) DO UPDATE SET "
                "sb_status=excluded.sb_status, sb_attempted=CURRENT_TIMESTAMP", (yid, status))
            if segments:
                conn.execute("DELETE FROM youtube_video_segments WHERE youtube_id=?", (yid,))
                rows = [(yid, s.get("category"), s.get("start_sec"), s.get("end_sec"),
                         s.get("votes"), s.get("uuid"))
                        for s in segments if s.get("uuid") and s.get("category")]
                if rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO youtube_video_segments "
                        "(youtube_id, category, start_sec, end_sec, votes, uuid) "
                        "VALUES (?,?,?,?,?,?)", rows)
            conn.commit()
        finally:
            conn.close()

    def apply_youtube_dearrow(self, youtube_id, title, status: str) -> None:
        """Record DeArrow's crowd-sourced better title (+ status) for a video."""
        yid = str(youtube_id or "").strip()
        if not yid:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO youtube_video_stats (youtube_id, dearrow_title, dearrow_status, dearrow_attempted) "
                "VALUES (?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(youtube_id) DO UPDATE SET "
                "dearrow_title=COALESCE(excluded.dearrow_title, dearrow_title), "
                "dearrow_status=excluded.dearrow_status, dearrow_attempted=CURRENT_TIMESTAMP",
                (yid, title, status))
            conn.commit()
        finally:
            conn.close()

    def youtube_video_dearrow_title(self, youtube_id) -> str | None:
        """The DeArrow crowd title for a video, if one was recorded (detail UI)."""
        yid = str(youtube_id or "").strip()
        if not yid:
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT dearrow_title FROM youtube_video_stats WHERE youtube_id=?", (yid,)).fetchone()
            return row["dearrow_title"] if row and row["dearrow_title"] else None
        finally:
            conn.close()

    def youtube_enrich_breakdown(self, status_col: str) -> dict:
        if status_col not in ("ryd_status", "sb_status", "dearrow_status"):
            return {}
        conn = self._get_connection()
        try:
            total = conn.execute(
                "SELECT COUNT(DISTINCT youtube_id) FROM youtube_channel_videos").fetchone()[0]

            n = self._status_counts(conn, "youtube_video_stats", status_col, "ok")
            return {"video": {**n, "pending": max(0, total - n["matched"] - n["not_found"] - n["errors"])}}
        finally:
            conn.close()

    def youtube_video_segments(self, youtube_id) -> list:
        """SponsorBlock segments for a video (detail UI / skip logic)."""
        yid = str(youtube_id or "").strip()
        if not yid:
            return []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT category, start_sec, end_sec, votes FROM youtube_video_segments "
                "WHERE youtube_id=? ORDER BY start_sec", (yid,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def show_match_info(self, show_id: int) -> dict | None:
        """Title/year/tmdb_id/tvdb_id for one show — for on-demand (lazy) art refresh
        (tvdb_id lets the refresh gap-fill episode metadata TMDB is missing),
        plus imdb_id and file paths for a show that still needs matching."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT title, year, tmdb_id, tvdb_id, imdb_id FROM shows WHERE id=?",
                               (show_id,)).fetchone()
            if not row:
                return None
            out = dict(row)
            out["paths"] = self._match_hints(conn, "show", show_id)["paths"]
            return out
        finally:
            conn.close()

    def movie_match_info(self, movie_id: int) -> dict | None:
        """Title/year/tmdb_id/imdb_id + file paths for one movie — for on-demand (lazy) refresh."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT title, year, tmdb_id, imdb_id FROM movies WHERE id=?",
                               (movie_id,)).fetchone()
            if not row:
                return None
            out = dict(row)
            out["paths"] = self._match_hints(conn, "movie", movie_id)["paths"]
            return out
        finally:
            conn.close()

    @staticmethod
    def _match_hints(conn, kind: str, item_id: int) -> dict:
        """{imdb_id, tvdb_id, paths} for one movie/show: what a match checks a
        name search against. a few file paths only (indexed lookups)."""
        out = {"imdb_id": None, "tvdb_id": None, "paths": []}
        try:
            if kind == "movie":
                r = conn.execute("SELECT imdb_id FROM movies WHERE id=?", (item_id,)).fetchone()
                rows = conn.execute("SELECT relative_path FROM media_files WHERE movie_id=? "
                                    "ORDER BY id LIMIT 3", (item_id,)).fetchall()
            else:
                r = conn.execute("SELECT imdb_id, tvdb_id FROM shows WHERE id=?", (item_id,)).fetchone()
                rows = conn.execute(
                    "SELECT f.relative_path FROM episodes e JOIN media_files f ON f.episode_id=e.id "
                    "WHERE e.show_id=? ORDER BY f.id LIMIT 3", (item_id,)).fetchall()
            if r:
                out["imdb_id"] = r["imdb_id"] or None
                if kind != "movie":
                    out["tvdb_id"] = r["tvdb_id"]
            out["paths"] = [x[0] for x in rows if x[0]]
        except sqlite3.Error:
            logger.debug("match hints failed for %s %s", kind, item_id, exc_info=True)
        return out

    def library_id_for_tmdb(self, kind: str, tmdb_id, server_source=None) -> int | None:
        """The library row id for a TMDB id if it's owned on the active video
        server (``server_source``), else None. Lets the search → detail flow link
        owned titles to their real library detail — scoped per server so an item
        owned only on the inactive server doesn't read as owned here."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table or tmdb_id is None:
            return None
        try:
            tmdb_id = int(tmdb_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            # The user's explicit "I have this" link wins over the row's own
            # tmdb_id — that override is the whole point of the table.
            manual = self._manual_match_map(conn, kind, [tmdb_id], server_source)
            if tmdb_id in manual:
                return manual[tmdb_id]
            if server_source:
                row = conn.execute(
                    f"SELECT id FROM {table} WHERE tmdb_id=? AND server_source=? LIMIT 1",
                    (tmdb_id, server_source)).fetchone()
            else:
                row = conn.execute(
                    f"SELECT id FROM {table} WHERE tmdb_id=? LIMIT 1", (tmdb_id,)).fetchone()
            return row["id"] if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def library_ids_for_tmdb(self, kind: str, tmdb_ids, server_source=None) -> dict:
        """{tmdb_id: library_row_id} for the owned subset of ``tmdb_ids`` on the
        active server. Batched (chunked IN) so a whole Discover rail costs one
        query per kind instead of one connection+query per item."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        out: dict = {}
        if not table:
            return out
        ids = []
        for x in (tmdb_ids or []):
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
        if not ids:
            return out
        conn = self._get_connection()
        try:
            # Manual "I have this" links first — the user's word beats the
            # auto-matcher, and setdefault below keeps it that way.
            out.update(self._manual_match_map(conn, kind, ids, server_source))
            for i in range(0, len(ids), 400):   # stay under SQLite's variable cap
                chunk = [x for x in ids[i:i + 400] if x not in out]
                if not chunk:
                    continue
                ph = ",".join("?" * len(chunk))
                sql = f"SELECT id, tmdb_id FROM {table} WHERE tmdb_id IN ({ph})"
                args = list(chunk)
                if server_source:
                    sql += " AND server_source=?"
                    args.append(server_source)
                for row in conn.execute(sql, args):
                    out.setdefault(row["tmdb_id"], row["id"])   # first match wins
            return out
        except sqlite3.Error:
            return out
        finally:
            conn.close()

    # ── manual library matches ("I have this") ─────────────────────────────
    def set_manual_match(self, kind: str, tmdb_id, library_id) -> bool:
        """Record that TMDB id ``tmdb_id`` IS library row ``library_id`` — the
        user's explicit override for a title the auto-matcher whiffed on.
        Returns False (and writes nothing) for a bad kind, non-integer ids, or
        a library row that doesn't exist."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        try:
            tmdb_id, library_id = int(tmdb_id), int(library_id)
        except (TypeError, ValueError):
            return False
        if not table or tmdb_id <= 0 or library_id <= 0:
            return False
        conn = self._get_connection()
        try:
            row = conn.execute(
                f"SELECT id FROM {table} WHERE id=? LIMIT 1", (library_id,)).fetchone()
            if not row:
                return False
            conn.execute(
                "INSERT INTO video_manual_matches (kind, tmdb_id, library_id)"
                " VALUES (?, ?, ?)"
                " ON CONFLICT (kind, tmdb_id) DO UPDATE SET library_id=excluded.library_id,"
                " created_at=CURRENT_TIMESTAMP",
                (kind, tmdb_id, library_id))
            conn.commit()
            return True
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def clear_manual_match(self, kind: str, tmdb_id) -> bool:
        """Remove the user's manual link for a TMDB id. True when a row was
        actually deleted."""
        if kind not in ("movie", "show"):
            return False
        try:
            tmdb_id = int(tmdb_id)
        except (TypeError, ValueError):
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_manual_matches WHERE kind=? AND tmdb_id=?",
                (kind, tmdb_id))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def manual_match_for_tmdb(self, kind: str, tmdb_id):
        """The library row id the user manually linked to this TMDB id, or None."""
        if kind not in ("movie", "show"):
            return None
        try:
            tmdb_id = int(tmdb_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT library_id FROM video_manual_matches WHERE kind=? AND tmdb_id=?",
                (kind, tmdb_id)).fetchone()
            return int(row["library_id"]) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def manual_match_for_library(self, kind: str, library_id):
        """The TMDB id the user manually linked to this library row, or None —
        drives the 'manually linked' chip on the library detail page."""
        if kind not in ("movie", "show"):
            return None
        try:
            library_id = int(library_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT tmdb_id FROM video_manual_matches WHERE kind=? AND library_id=?",
                (kind, library_id)).fetchone()
            return int(row["tmdb_id"]) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def _manual_match_map(self, conn, kind: str, tmdb_ids, server_source=None) -> dict:
        """{tmdb_id: library_id} manual links for these TMDB ids, restricted to
        library rows that still exist (and to the active server when scoped)."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        ids = []
        for x in (tmdb_ids or []):
            try:
                ids.append(int(x))
            except (TypeError, ValueError):
                pass
        if not table or not ids:
            return {}
        ph = ",".join("?" * len(ids))
        sql = ("SELECT m.tmdb_id, m.library_id FROM video_manual_matches m "
               f"JOIN {table} t ON t.id = m.library_id "
               f"WHERE m.kind=? AND m.tmdb_id IN ({ph})")
        args = [kind] + ids
        if server_source:
            sql += " AND t.server_source=?"
            args.append(server_source)
        try:
            return {r["tmdb_id"]: r["library_id"] for r in conn.execute(sql, args)}
        except sqlite3.Error:
            return {}

    def search_library_titles(self, kind: str, query: str, limit: int = 12) -> list:
        """Library rows whose title matches — the 'I have this' picker's search.

        Unlike ``search_owned_titles`` this deliberately includes rows the
        auto-matcher never linked (NULL tmdb_id): those are exactly the rows
        the user is trying to point at. Returns
        [{id, title, year, tmdb_id}]."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table or not (query or "").strip():
            return []
        # word by word, not one phrase: TMDB says "Dune: Part One", the server
        # says "Dune Part One", and a single LIKE on the whole string found
        # nothing, which made the picker look like the copy wasn't there.
        # a 4-digit word is treated as the year, not part of the title.
        words = [w for w in re.findall(r"[^\W_]+", query.lower()) if w]
        year = next((int(w) for w in words if len(w) == 4 and w.isdigit()
                     and 1880 <= int(w) <= 2100), None)
        words = [w for w in words if not (year and w == str(year))][:6]
        if not words:
            return []
        def esc(w):
            return "%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where = " AND ".join("lower(title) LIKE ? ESCAPE '\\'" for _ in words)
        conn = self._get_connection()
        try:
            rows = conn.execute(
                f"SELECT id, title, year, tmdb_id FROM {table} "
                f"WHERE {self._ON_SERVER} AND {where} "
                f"ORDER BY (year = ?) DESC, length(title), title LIMIT ?",
                [esc(w) for w in words] + [year if year else -1, max(1, min(int(limit or 12), 50))]).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def top_owned_genres(self, kind: str, server_source=None, limit: int = 6) -> list:
        """The user's most-owned genre names for movies/shows, busiest first —
        drives Discover's personalized 'Because you like …' rails."""
        if kind == "movie":
            link, owner, tbl, owned = "movie_genres", "movie_id", "movies", "t.has_file=1"
        elif kind == "show":
            link, owner, tbl, owned = "show_genres", "show_id", "shows", "1=1"   # any library show counts
        else:
            return []
        sql = (f"SELECT g.name AS name, COUNT(*) AS c FROM {link} lt "
               f"JOIN genres g ON g.id = lt.genre_id "
               f"JOIN {tbl} t ON t.id = lt.{owner} WHERE {owned}")
        args: list = []
        if server_source:
            sql += " AND t.server_source=?"
            args.append(server_source)
        sql += " GROUP BY g.name ORDER BY c DESC, g.name LIMIT ?"
        args.append(int(limit))
        conn = self._get_connection()
        try:
            return [r["name"] for r in conn.execute(sql, args)]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def random_owned_titles(self, limit: int = 2, server_source=None) -> list:
        """A few random owned titles (with a tmdb_id) to seed 'More like …' rails —
        up to ``limit`` movies and ``limit`` shows."""
        out = []
        conn = self._get_connection()
        try:
            for kind, tbl, alias, owned in (("movie", "movies", "m", "m.has_file=1"),
                                            ("show", "shows", "s", "1=1")):
                sql = (f"SELECT {alias}.id AS id, {alias}.tmdb_id AS tmdb_id, {alias}.title AS title "
                       f"FROM {tbl} {alias} WHERE {alias}.tmdb_id IS NOT NULL AND {owned}")
                args: list = []
                if server_source:
                    sql += f" AND {alias}.server_source=?"
                    args.append(server_source)
                sql += " ORDER BY RANDOM() LIMIT ?"
                args.append(int(limit))
                for r in conn.execute(sql, args):
                    out.append({"kind": kind, "tmdb_id": r["tmdb_id"],
                                "title": r["title"], "library_id": r["id"]})
            return out
        except sqlite3.Error:
            return out
        finally:
            conn.close()

    def owned_movie_tmdb_ids(self, server_source=None) -> set:
        """Set of TMDB ids the user OWNS (movies with a file) — for diffing against
        franchise/filmography lists in the gap engine."""
        sql = "SELECT DISTINCT tmdb_id FROM movies WHERE has_file=1 AND tmdb_id IS NOT NULL"
        args: list = []
        if server_source:
            sql += " AND server_source=?"
            args.append(server_source)
        conn = self._get_connection()
        try:
            return {r["tmdb_id"] for r in conn.execute(sql, args)}
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def show_tmdb_id(self, show_id):
        """The TMDB id for a library show row (so a failed grab can be re-wishlisted)."""
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (int(show_id),)).fetchone()
            return r["tmdb_id"] if r and r["tmdb_id"] else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def movie_tmdb_id(self, movie_id):
        """The TMDB id for a library movie row (so a failed grab can be re-wishlisted)."""
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT tmdb_id FROM movies WHERE id=?", (int(movie_id),)).fetchone()
            return r["tmdb_id"] if r and r["tmdb_id"] else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def episode_in_library(self, show_tmdb_id: int, season_number: int, episode_number: int) -> bool:
        """Is a specific episode in the library (has_file=1)?"""
        conn = self._get_connection()
        try:
            row = conn.execute(
                """SELECT e.id FROM episodes e
                   JOIN shows s ON s.id = e.show_id
                   WHERE s.tmdb_id = ? AND e.season_number = ? AND e.episode_number = ?
                   AND e.has_file = 1 LIMIT 1""",
                (int(show_tmdb_id), int(season_number), int(episode_number)),
            ).fetchone()
            return row is not None
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    def owned_episode_keys(self, show_id) -> set:
        """(season_number, episode_number) pairs already in the library for a show —
        so a season-pack grab can skip episodes you already own."""
        conn = self._get_connection()
        try:
            return {(r["season_number"], r["episode_number"]) for r in conn.execute(
                "SELECT season_number, episode_number FROM episodes WHERE show_id=? AND has_file=1",
                (int(show_id),))}
        except (sqlite3.Error, ValueError, TypeError):
            return set()
        finally:
            conn.close()

    # ── Discover ignore list ("Not interested") ──────────────────────────────
    def add_ignored(self, kind: str, tmdb_id, title=None, year=None, poster_url=None) -> bool:
        """Hide a title from Discover (movie/show level). Idempotent."""
        if kind not in ("movie", "show") or tmdb_id is None:
            return False
        try:
            with self._get_connection() as conn:
                conn.execute(
                    "INSERT OR REPLACE INTO video_ignored (kind, tmdb_id, title, year, poster_url) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (kind, int(tmdb_id), title, int(year) if year else None, poster_url),
                )
                conn.commit()
                return True
        except (sqlite3.Error, TypeError, ValueError) as e:
            logger.debug(f"add_ignored failed: {e}")
            return False

    def remove_ignored(self, kind: str, tmdb_id) -> bool:
        """Un-hide a title."""
        try:
            with self._get_connection() as conn:
                conn.execute("DELETE FROM video_ignored WHERE kind=? AND tmdb_id=?",
                             (kind, int(tmdb_id)))
                conn.commit()
                return True
        except (sqlite3.Error, TypeError, ValueError) as e:
            logger.debug(f"remove_ignored failed: {e}")
            return False

    def list_ignored(self) -> list:
        """All ignored titles, most-recently-added first — drives the manage modal."""
        try:
            with self._get_connection() as conn:
                rows = conn.execute(
                    "SELECT kind, tmdb_id, title, year, poster_url FROM video_ignored "
                    "ORDER BY added_at DESC"
                ).fetchall()
                return [{"kind": r["kind"], "tmdb_id": r["tmdb_id"], "title": r["title"],
                         "year": r["year"], "poster": r["poster_url"]} for r in rows]
        except sqlite3.Error:
            return []

    def ignored_keys(self) -> set:
        """Set of 'kind:tmdb_id' strings for fast Discover filtering."""
        try:
            with self._get_connection() as conn:
                return {f"{r['kind']}:{r['tmdb_id']}"
                        for r in conn.execute("SELECT kind, tmdb_id FROM video_ignored")}
        except sqlite3.Error:
            return set()

    def movies_missing_collection(self, server_source=None, limit: int = 20) -> list:
        """Owned, TMDB-matched movies whose franchise (tmdb_collection_id) hasn't been
        backfilled yet — drives the lazy collection-id backfill. Returns [{id, tmdb_id}].

        Also re-checks rows the OLD buggy backfill zeroed: id=0 WITH a franchise name is a
        real franchise (e.g. Jurassic Park) that got mis-written as 0 — genuinely-no-franchise
        rows are id=0 with a NULL name, so they stay excluded and aren't re-fetched forever."""
        sql = ("SELECT id, tmdb_id FROM movies WHERE has_file=1 AND tmdb_id IS NOT NULL "
               "AND (tmdb_collection_id IS NULL "
               "     OR (tmdb_collection_id = 0 AND tmdb_collection_name IS NOT NULL))")
        args: list = []
        if server_source:
            sql += " AND server_source=?"
            args.append(server_source)
        sql += " LIMIT ?"
        args.append(int(limit))
        conn = self._get_connection()
        try:
            return [{"id": r["id"], "tmdb_id": r["tmdb_id"]} for r in conn.execute(sql, args)]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def set_movie_collection(self, movie_id: int, collection_id, name) -> None:
        """Persist a movie's TMDB collection id/name (backfill). collection_id may be
        None — recorded as 0 so the row isn't re-checked forever (a movie with no
        franchise). 0 is excluded from the gap rails."""
        conn = self._get_connection()
        try:
            # A 0 (no-franchise) row must not carry a name — otherwise it looks like a
            # mis-zeroed franchise and gets re-fetched forever.
            conn.execute("UPDATE movies SET tmdb_collection_id=?, tmdb_collection_name=? WHERE id=?",
                         (int(collection_id) if collection_id else 0,
                          name if collection_id else None, int(movie_id)))
            conn.commit()
        except sqlite3.Error:
            pass
        finally:
            conn.close()

    def owned_movie_collections(self, server_source=None, limit: int = 12) -> list:
        """Franchises the user has STARTED (owns >=1 movie in), most-invested first —
        drives the 'Complete your collections' gap rails. Returns
        [{collection_id, name, owned_count}]."""
        sql = ("SELECT tmdb_collection_id AS cid, "
               "MAX(tmdb_collection_name) AS name, COUNT(*) AS c "
               "FROM movies WHERE has_file=1 AND tmdb_collection_id IS NOT NULL "
               "AND tmdb_collection_id != 0")
        args: list = []
        if server_source:
            sql += " AND server_source=?"
            args.append(server_source)
        sql += " GROUP BY tmdb_collection_id ORDER BY c DESC, name LIMIT ?"
        args.append(int(limit))
        conn = self._get_connection()
        try:
            return [{"collection_id": r["cid"], "name": r["name"], "owned_count": r["c"]}
                    for r in conn.execute(sql, args)]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def top_owned_people(self, jobs=("Director", "Creator"), min_titles: int = 2,
                         limit: int = 8, server_source=None) -> list:
        """People the user owns the most titles from (e.g. directors), busiest first —
        drives the 'More from <person>' gap rails. Returns
        [{person_id, tmdb_id, name, owned_count}] for people with a TMDB id and at
        least ``min_titles`` owned movies in the given crew ``jobs``."""
        job_list = [j for j in (jobs or []) if j]
        if not job_list:
            return []
        placeholders = ",".join("?" for _ in job_list)
        sql = (f"SELECT p.id AS pid, p.tmdb_id AS tmdb_id, p.name AS name, "
               f"COUNT(DISTINCT c.movie_id) AS c "
               f"FROM credits c JOIN people p ON p.id = c.person_id "
               f"JOIN movies m ON m.id = c.movie_id "
               f"WHERE m.has_file=1 AND c.department='crew' AND c.job IN ({placeholders}) "
               f"AND p.tmdb_id IS NOT NULL")
        args: list = list(job_list)
        if server_source:
            sql += " AND m.server_source=?"
            args.append(server_source)
        sql += " GROUP BY p.id HAVING c >= ? ORDER BY c DESC, p.name LIMIT ?"
        args.append(int(min_titles))
        args.append(int(limit))
        conn = self._get_connection()
        try:
            return [{"person_id": r["pid"], "tmdb_id": r["tmdb_id"],
                     "name": r["name"], "owned_count": r["c"]}
                    for r in conn.execute(sql, args)]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def apply_ratings(self, kind: str, item_id: int, ratings: dict) -> None:
        """Store IMDb / RT / Metacritic scores (from OMDb) + mark ratings_synced.
        Ratings are dynamic, so these overwrite (unlike gap-only metadata)."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        cols = {"imdb_rating", "rt_rating", "metacritic"}
        sets, params = ["ratings_synced=1"], []
        for c, v in (ratings or {}).items():
            if c in cols and v is not None:
                sets.append(f"{c}=?")
                params.append(v)
        if not table:
            return
        params.append(item_id)
        conn = self._get_connection()
        try:
            conn.execute(f"UPDATE {table} SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
        finally:
            conn.close()

    def refresh_volatile(self, kind: str, item_id: int, metadata: dict | None) -> int:
        """overwrite the facts that change after a title is first matched: a
        show that ended or came back, its last air date, a movie's release
        date or the collection it joined. a blank from the provider never
        blanks what is stored. returns how many columns changed."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table or not metadata:
            return 0
        changed = 0
        conn = self._get_connection()
        try:
            for col in _VOLATILE_COLS[table]:
                val = metadata.get(col)
                if val is None or val == "":
                    continue
                cur = conn.execute(
                    f"UPDATE {table} SET {col}=? WHERE id=? AND ({col} IS NULL OR {col} != ?)",
                    (val, int(item_id), val))
                changed += int(cur.rowcount or 0)
            conn.commit()
        except sqlite3.Error:
            logger.exception("refresh_volatile failed for %s %s", kind, item_id)
        finally:
            conn.close()
        return changed

    def freshness(self, kind: str, item_id) -> dict:
        """{source: seconds since it was last asked about this title}; a
        source never asked is absent"""
        out: dict = {}
        conn = self._get_connection()
        try:
            for r in conn.execute(
                    "SELECT source, CAST((julianday('now') - julianday(checked_at)) * 86400 AS INTEGER) "
                    "FROM video_title_freshness WHERE kind=? AND item_id=?", (kind, int(item_id))):
                out[r[0]] = max(0, int(r[1] or 0))
        except (sqlite3.Error, TypeError, ValueError):
            pass
        finally:
            conn.close()
        return out

    def mark_fresh(self, kind: str, item_id, source: str) -> None:
        """this source was asked about this title just now"""
        if source not in _FRESH_SOURCES:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO video_title_freshness (kind, item_id, source, checked_at) "
                "VALUES (?, ?, ?, CURRENT_TIMESTAMP) ON CONFLICT(kind, item_id, source) "
                "DO UPDATE SET checked_at=CURRENT_TIMESTAMP", (kind, int(item_id), source))
            conn.commit()
        except (sqlite3.Error, TypeError, ValueError):
            logger.debug("mark_fresh failed for %s %s %s", kind, item_id, source, exc_info=True)
        finally:
            conn.close()

    def ratings_next(self) -> dict | None:
        """Next library item that needs OMDb ratings (has an imdb_id, not synced).
        Drives the OMDb worker's background pass. Returns {kind, id, title, imdb_id}."""
        conn = self._get_connection()
        try:
            for kind, tbl in (("movie", "movies"), ("show", "shows")):
                row = conn.execute(
                    f"SELECT id, title, imdb_id FROM {tbl} WHERE id=(SELECT MIN(+id) FROM {tbl} "
                    "WHERE imdb_id IS NOT NULL AND imdb_id<>'' AND ratings_synced=0)").fetchone()
                if row:
                    return {"kind": kind, "id": row["id"], "title": row["title"], "imdb_id": row["imdb_id"]}
            return None
        finally:
            conn.close()

    def mark_ratings_synced(self, kind: str, item_id: int) -> None:
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return
        conn = self._get_connection()
        try:
            conn.execute(f"UPDATE {table} SET ratings_synced=1 WHERE id=?", (item_id,))
            conn.commit()
        finally:
            conn.close()

    def mark_episodes_synced(self, show_id: int) -> None:
        """Flag that the show's FULL episode list has been pulled from metadata
        (so the lazy on-view refresh doesn't re-cascade every visit)."""
        conn = self._get_connection()
        try:
            conn.execute("UPDATE shows SET episodes_synced=1 WHERE id=?", (show_id,))
            conn.commit()
        finally:
            conn.close()

    def episode_sync_next(self) -> dict | None:
        """A matched show (has tmdb_id) whose FULL episode list hasn't been pulled
        yet — for the TMDB worker's background episode-sync pass, so library cards
        show real owned/total without the user opening each one. one that is
        changing to another season order has its turn after that (#3224)."""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT id, title, year, tmdb_id FROM shows "
                "WHERE tmdb_id IS NOT NULL AND episodes_synced=0 AND NOT EXISTS (SELECT 1 FROM "
                "show_season_orders o WHERE o.tmdb_id=shows.tmdb_id AND o.run IS NOT NULL) "
                "ORDER BY id LIMIT 1").fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def stale_enriched_items(self, limit: int = 500, movie_days: int = 30,
                             show_days: int = 30) -> list[dict]:
        """The N matched library items whose metadata is stalest — for the periodic
        re-enrichment automation. Oldest-refreshed first, and ONLY items last touched
        beyond their per-kind staleness floor (so a run never re-pulls something already
        fresh). ``tmdb_last_attempted`` is stamped by every enrichment_apply — initial
        match, lazy on-view refresh, or a prior re-enrich pass — so it doubles as the
        'last refreshed' cursor without a new column.

        Movies and shows each carry their own floor (both default 30 — roughly monthly;
        metadata drifts slowly, so once a month is plenty). An episode rides along when
        its show is refreshed (refresh_show_art cascades the episode list), so there's no
        separate episode queue — episodes stay as fresh as their show's monthly pass.

        Returns ``[{kind, id, title, last_attempted}]`` (kind ∈ movie/show). A NULL
        last_attempted (matched but never stamped — legacy rows) sorts first."""
        try:
            limit = max(1, int(limit))
        except (TypeError, ValueError):
            limit = 500

        def _cutoff(days, default):
            try:
                d = max(0, int(days))
            except (TypeError, ValueError):
                d = default
            return (datetime.now(timezone.utc) - timedelta(days=d)).strftime("%Y-%m-%d %H:%M:%S")

        m_cut = _cutoff(movie_days, 30)
        s_cut = _cutoff(show_days, 30)
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT kind, id, title, last_attempted FROM ("
                "  SELECT 'movie' AS kind, id, title, tmdb_last_attempted AS last_attempted"
                "    FROM movies"
                "   WHERE tmdb_match_status='matched'"
                "     AND (tmdb_last_attempted IS NULL OR tmdb_last_attempted < ?)"
                "  UNION ALL"
                "  SELECT 'show' AS kind, id, title, tmdb_last_attempted AS last_attempted"
                "    FROM shows"
                "   WHERE tmdb_match_status='matched'"
                "     AND (tmdb_last_attempted IS NULL OR tmdb_last_attempted < ?)"
                ") ORDER BY last_attempted ASC LIMIT ?",
                (m_cut, s_cut, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def episode_sync_pending_count(self) -> int:
        conn = self._get_connection()
        try:
            return conn.execute(
                "SELECT COUNT(*) FROM shows WHERE tmdb_id IS NOT NULL AND episodes_synced=0").fetchone()[0]
        finally:
            conn.close()

    # ── TMDB details backfill (status / network / tagline / rating …) ──────────
    # The media server pre-matches items (tmdb_id set), so the matcher skips them and
    # never fetches details-only fields. This one-time pass re-fetches details for a
    # matched item and gap-fills, then marks it done so it isn't re-picked.
    _DETAIL_TBL = {"show": "shows", "movie": "movies"}

    def detail_backfill_next(self, kind: str) -> dict | None:
        """Next matched show/movie (has tmdb_id) whose details haven't been
        backfilled yet. Returns {kind, id, title, year, tmdb_id} or None."""
        tbl = self._DETAIL_TBL.get(kind)
        if not tbl:
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                f"SELECT id, title, year, tmdb_id FROM {tbl} WHERE id=(SELECT MIN(+id) FROM {tbl} "
                f"WHERE tmdb_id IS NOT NULL AND details_synced=0)").fetchone()
            if not row:
                return None
            d = dict(row)
            d["kind"] = kind
            return d
        finally:
            conn.close()

    def mark_details_synced(self, kind: str, item_id: int) -> None:
        """Flag that an item's TMDB details were backfilled (attempted once), so the
        background pass doesn't re-pick it even if a field stayed empty."""
        tbl = self._DETAIL_TBL.get(kind)
        if not tbl:
            return
        conn = self._get_connection()
        try:
            conn.execute(f"UPDATE {tbl} SET details_synced=1 WHERE id=?", (item_id,))
            conn.commit()
        finally:
            conn.close()

    def detail_backfill_pending_count(self) -> int:
        conn = self._get_connection()
        try:
            n = 0
            for tbl in ("shows", "movies"):
                n += conn.execute(
                    f"SELECT COUNT(*) FROM {tbl} WHERE tmdb_id IS NOT NULL AND details_synced=0").fetchone()[0]
            return n
        finally:
            conn.close()

    def queue_detail_resync(self, kind: str = "all") -> int:
        """Reset ``details_synced=0`` for on-server, TMDB-matched titles so the detail-sync
        worker re-pulls their FULL TMDB metadata (studios/networks/overview/…) and re-applies
        it through enrichment_apply. This is how an existing library gets the complete
        multi-company studio/network data (the server scan only knows one). Returns the count
        queued; the already-running worker drains it in the background."""
        tables = []
        if kind in ("all", "movie"):
            tables.append("movies")
        if kind in ("all", "show"):
            tables.append("shows")
        total = 0
        conn = self._get_connection()
        try:
            for tbl in tables:
                cur = conn.execute(
                    f"UPDATE {tbl} SET details_synced=0 "
                    f"WHERE tmdb_id IS NOT NULL AND server_id IS NOT NULL AND TRIM(server_id) != ''")
                total += cur.rowcount
            conn.commit()
            return total
        finally:
            conn.close()

    # ── manual match editor (Manage panel "Matches" section) ──────────────────
    # Services a user can re-point per kind. tmdb/tvdb have real matchers (the
    # enrichment workers re-enrich BY the new id); imdb is a plain id the ratings
    # + several backfills key off.
    _MATCH_SERVICES = {"movie": ("tmdb", "imdb"), "show": ("tmdb", "tvdb", "imdb")}

    # Textual metadata the old (wrong) match may have gap-filled — cleared on a
    # re-match (unlocked fields only) so the fresh enrichment can land; gap-fill
    # never overwrites, so leaving them would keep the wrong show's data. Art
    # columns (poster/backdrop/logo/…) are deliberately NOT cleared: they may be
    # server-provided or user-picked (Poster Manager), and wrong art is fixable
    # there without data loss.
    _REMATCH_CLEAR_COLS = {
        "overview", "tagline", "status", "rating", "rating_critic", "content_rating",
        "network", "studio", "first_air_date", "last_air_date", "airs_time",
        "release_date", "runtime_minutes", "tmdb_collection_id", "tmdb_collection_name",
        "trakt_rating", "trakt_votes", "trakt_lists", "tvmaze_rating", "anilist_score",
        "wikidata_url", "streaming", "streaming_count", "mediastinger", "awards", "subtitle_langs",
    }

    def item_matches(self, kind: str, item_id: int) -> list | None:
        """Per-service match state for one movie/show — feeds the Manage panel's
        Matches section. None for an unknown kind, [] for a missing row."""
        tbl = self._DETAIL_TBL.get(kind)
        services = self._MATCH_SERVICES.get(kind)
        if not tbl or not services:
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(f"SELECT * FROM {tbl} WHERE id=?", (item_id,)).fetchone()
            if not row:
                return []
            keys = row.keys()
            out = []
            for svc in services:
                if svc == "imdb":
                    imdb = row["imdb_id"] if "imdb_id" in keys else None
                    out.append({"service": "imdb", "id": imdb,
                                "status": "matched" if imdb else None, "attempted": None})
                    continue
                idc, sc, ac = f"{svc}_id", f"{svc}_match_status", f"{svc}_last_attempted"
                out.append({"service": svc,
                            "id": row[idc] if idc in keys else None,
                            "status": row[sc] if sc in keys else None,
                            "attempted": row[ac] if ac in keys else None})
            return out
        finally:
            conn.close()

    def rematch_item(self, kind: str, item_id: int, service: str, external_id) -> bool:
        """Re-point one service's match to ``external_id`` (or clear it with None)
        and reset everything DERIVED from the old match so the existing workers
        re-enrich fresh, by the new id:

        - the service's match_status goes back to NULL (pending) so
          enrichment_next re-picks the item and enriches BY the new known id —
          or to 'not_found' on a clear;
        - textual metadata the old match gap-filled is cleared (unlocked fields
          only — user edits stay theirs), because gap-fill never overwrites;
        - art (poster/backdrop/logo) the old match downloaded is cleared
          (unlocked fields only), so the workers re-fetch for the new id —
          otherwise the wrong title's backdrop sits on the detail page forever;
        - details/episodes/ratings sync flags and every backfill service's
          status reset, so the whole derived pipeline re-runs;
        - enrichment-sourced credits are dropped (they were the wrong title's).

        Mirrors the music side's "re-match clears the stored id + re-enriches"
        contract (#868)."""
        tbl = self._DETAIL_TBL.get(kind)
        if not tbl or service not in self._MATCH_SERVICES.get(kind, ()):
            return False
        conn = self._get_connection()
        try:
            if not conn.execute(f"SELECT 1 FROM {tbl} WHERE id=?", (item_id,)).fetchone():
                return False
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            locked = self._locked_fields_set(conn, tbl, item_id)
            sets, params = [], []

            if service == "imdb":
                # An imdb re-point only feeds the id-keyed pipeline (ratings +
                # imdb-based backfills) — TMDB-sourced text stays untouched.
                sets.append("imdb_id=?")
                params.append(external_id)
                if "ratings_synced" in cols:
                    sets.append("ratings_synced=0")
                for svc, svc_map in _BACKFILL.items():
                    spec = svc_map.get(kind)
                    if not spec or spec[0] != tbl or "imdb_id" not in spec[3]:
                        continue
                    for c in (spec[1], spec[2]):
                        if c in cols:
                            sets.append(f"{c}=NULL")
                    for c in sorted(_BACKFILL_COLS.get(svc, set()) & cols - locked):
                        sets.append(f"{c}=NULL")
            elif service == "tvdb":
                # TVDB owns the air time + the tvdb-keyed backfills (fanart,
                # TVmaze); TMDB-sourced text is not its blast radius.
                sets.append("tvdb_id=?")
                params.append(external_id)
                sets.append("tvdb_match_status=" +
                            ("NULL" if external_id is not None else "'not_found'"))
                sets.append("tvdb_last_attempted=NULL")
                if "airs_time" in cols and "airs_time" not in locked:
                    sets.append("airs_time=NULL")
                for svc_map in _BACKFILL.values():
                    spec = svc_map.get(kind)
                    if not spec or spec[0] != tbl or "tvdb_id" not in spec[3]:
                        continue
                    for c in (spec[1], spec[2]):
                        if c in cols:
                            sets.append(f"{c}=NULL")
            else:   # tmdb — the identity match; the whole derived pipeline re-runs
                sets.append("tmdb_id=?")
                params.append(external_id)
                sets.append("tmdb_match_status=" +
                            ("NULL" if external_id is not None else "'not_found'"))
                sets.append("tmdb_last_attempted=NULL")
                # the imdb/tvdb ids belong to the OLD identity: kept, they
                # pulled the wrong title's ratings and fanart forever. cleared
                # (and their old locks released) so the new match refills them.
                for idc in ("imdb_id",) + (("tvdb_id",) if tbl == "shows" else ()):
                    if idc in cols:
                        sets.append(f"{idc}=NULL")
                        locked = locked - {idc}
                if tbl == "shows" and "tvdb_match_status" in cols:
                    sets.append("tvdb_match_status=NULL")
                    sets.append("tvdb_last_attempted=NULL")
                # Clear what the old match derived (never a locked field).
                for col in sorted(self._REMATCH_CLEAR_COLS & cols - locked):
                    sets.append(f"{col}=NULL")
                # Art was derived from the old match too — a wrong TMDB id
                # means the poster/backdrop/logo are the wrong title's. Clear
                # them (unless the user locked the field) so the workers
                # re-download for the new id; otherwise the stale wrong art
                # sits on the detail page forever.
                for col in ("poster_url", "backdrop_url", "logo_url"):
                    if col in cols and col not in locked:
                        sets.append(f"{col}=NULL")
                # Re-run everything: detail backfill, episode cascade, OMDb
                # ratings, and every id-keyed backfill service.
                for flag in ("details_synced", "episodes_synced", "ratings_synced"):
                    if flag in cols:
                        sets.append(f"{flag}=0")
                for svc_map in _BACKFILL.values():
                    spec = svc_map.get(kind)
                    if spec and spec[0] == tbl:
                        if spec[1] in cols:
                            sets.append(f"{spec[1]}=NULL")
                        if spec[2] in cols:
                            sets.append(f"{spec[2]}=NULL")

            # a re-point is the user's word on identity, so it's locked: without
            # this the next server scan wrote the server's (wrong) id straight
            # back and the fix silently undid itself. a clear releases it.
            idcol = {"tmdb": "tmdb_id", "imdb": "imdb_id", "tvdb": "tvdb_id"}[service]
            locked = (locked | {idcol}) if external_id is not None else (locked - {idcol})
            sets.append("locked_fields=?")
            params.append(json.dumps(sorted(locked)) if locked else None)
            params.append(item_id)
            conn.execute(f"UPDATE {tbl} SET {', '.join(sets)} WHERE id=?", params)
            # Credits came from the old TMDB match (gap-filled only-when-empty, so
            # they'd never self-correct). Dropping them lets the fresh enrichment
            # refill from the right title. TVDB/imdb don't source credits.
            if service == "tmdb":
                oc = "movie_id" if tbl == "movies" else "show_id"
                conn.execute(f"DELETE FROM credits WHERE {oc}=?", (item_id,))

            # Episodes need exactly the same treatment, and were missed:
            # backfill_episodes gap-fills (COALESCE(NULLIF(col,''), ?)) so the
            # WRONG show's episode list can never self-correct either. Re-matching
            # "Lucky (2026)" left episodes 3-8 of a 2022 series sitting under it,
            # because the new show only has two and an UPSERT never prunes.
            #
            # Split by ownership, because the two kinds of row mean different
            # things:
            #   has_file=0 — invented by the old match as "missing". Not a fact
            #                about THIS show at all; delete it.
            #   has_file=1 — a real file the server has. The row is a fact and
            #                stays (the Silo E03 rule: demote, never delete), but
            #                its TEXT came from the wrong title, so clear that and
            #                let the fresh backfill refill it. Ownership and watch
            #                state are untouched.
            # A scan that finds a file gone still demotes rather than deletes —
            # this is a different operation, and only runs when the identity
            # itself changed.
            if tbl == "shows" and service in ("tmdb", "tvdb"):
                conn.execute("DELETE FROM episodes WHERE show_id=? AND COALESCE(has_file, 0)=0",
                             (item_id,))
                ep_cols = {r[1] for r in conn.execute("PRAGMA table_info(episodes)").fetchall()}
                wipe = [c for c in ("title", "overview", "air_date", "still_url",
                                    "rating", "runtime_minutes") if c in ep_cols]
                if wipe:
                    conn.execute(
                        f"UPDATE episodes SET {', '.join(c + '=NULL' for c in wipe)} "
                        "WHERE show_id=?", (item_id,))
                # Seasons the old match invented, now with nothing left in them.
                conn.execute(
                    "DELETE FROM seasons WHERE show_id=? AND id NOT IN "
                    "(SELECT DISTINCT season_id FROM episodes WHERE show_id=? AND season_id IS NOT NULL)",
                    (item_id, item_id))
                # the season posters the old match filled in (TMDB's, never
                # the server's own): kept, one show's seasons wore another's
                # art, the 1987 and 2012 TMNT side by side (#2856)
                if service == "tmdb":
                    conn.execute(
                        "UPDATE seasons SET poster_url=NULL WHERE show_id=? "
                        "AND poster_url LIKE 'https://image.tmdb.org/%'", (item_id,))
            conn.commit()
            return True
        finally:
            conn.close()

    def title_identity(self, kind: str, item_id) -> dict | None:
        """who one library movie/show is: title, year, the three ids, which of
        them the user locked, and the tmdb match status. None for an unknown row."""
        tbl = self._DETAIL_TBL.get(kind)
        if not tbl:
            return None
        tvdb = "tvdb_id" if tbl == "shows" else "NULL AS tvdb_id"
        conn = self._get_connection()
        try:
            r = conn.execute(
                f"SELECT id, title, year, tmdb_id, imdb_id, {tvdb}, tmdb_match_status, "
                f"locked_fields, server_source, content_rating FROM {tbl} WHERE id=?", (int(item_id),)).fetchone()
            if not r:
                return None
            out = dict(r)
            out["locked_fields"] = sorted(self._parse_locked(out.get("locked_fields")))
            out["manual_link"] = None
            m = conn.execute("SELECT tmdb_id FROM video_manual_matches WHERE kind=? AND library_id=?",
                             (kind, int(item_id))).fetchone()
            if m:
                out["manual_link"] = int(m["tmdb_id"])
            return out
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def set_identity_ids(self, kind: str, item_id: int, **ids) -> bool:
        """write and lock the external ids a fix-match resolved (imdb_id, and a
        show's tvdb_id), so scans and workers keep them. a None value is
        skipped. a show's tvdb match is marked done so its worker enriches by
        this id instead of searching again."""
        tbl = self._DETAIL_TBL.get(kind)
        allowed = {"imdb_id"} | ({"tvdb_id"} if tbl == "shows" else set())
        ids = {k: v for k, v in ids.items() if k in allowed and v not in (None, "")}
        if not tbl or not ids:
            return False
        conn = self._get_connection()
        try:
            if not conn.execute(f"SELECT 1 FROM {tbl} WHERE id=?", (item_id,)).fetchone():
                return False
            locked = self._locked_fields_set(conn, tbl, item_id) | set(ids)
            sets = [f"{k}=?" for k in ids]
            params = list(ids.values())
            if "tvdb_id" in ids:
                sets.append("tvdb_match_status='matched'")
            sets.append("locked_fields=?")
            params.extend([json.dumps(sorted(locked)), item_id])
            try:
                conn.execute(f"UPDATE {tbl} SET {', '.join(sets)} WHERE id=?", params)
            except sqlite3.IntegrityError:
                # legacy UNIQUE on an id: another row already holds it. keep the
                # lock on what we could write, never fail the whole fix
                conn.rollback()
                return False
            conn.commit()
            return True
        finally:
            conn.close()

    def release_identity(self, kind: str, item_id: int) -> bool:
        """undo a fix-match: drop the id locks and the title/year it adopted,
        so the next scan takes the server's identity again whole. other text
        locks (overview, genres...) stay the user's."""
        tbl = self._DETAIL_TBL.get(kind)
        if not tbl:
            return False
        conn = self._get_connection()
        try:
            if not conn.execute(f"SELECT 1 FROM {tbl} WHERE id=?", (item_id,)).fetchone():
                return False
            locked = self._locked_fields_set(conn, tbl, item_id) - {
                "tmdb_id", "imdb_id", "tvdb_id", "title", "sort_title", "year"}
            conn.execute(f"UPDATE {tbl} SET locked_fields=? WHERE id=?",
                         (json.dumps(sorted(locked)) if locked else None, item_id))
            conn.commit()
            return True
        finally:
            conn.close()

    def clear_manual_matches_for_library(self, kind: str, library_id, keep_tmdb=None) -> int:
        """drop "I have this" links that point at a library row, except the
        one for ``keep_tmdb``. after a fix-match the row's own tmdb id says
        what it is; a link claiming it's some other title is stale."""
        if kind not in ("movie", "show"):
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_manual_matches WHERE kind=? AND library_id=? "
                "AND tmdb_id IS NOT ?", (kind, int(library_id),
                                         int(keep_tmdb) if keep_tmdb else None))
            conn.commit()
            return cur.rowcount
        except (sqlite3.Error, TypeError, ValueError):
            return 0
        finally:
            conn.close()

    def _ratings_breakdown(self) -> dict:
        """OMDb 'coverage' breakdown: matched = ratings present, pending = has an
        imdb_id but not fetched, not_found = fetched but OMDb had no rating."""
        conn = self._get_connection()
        out = {}
        try:
            for kind, tbl in (("movie", "movies"), ("show", "shows")):
                n = conn.execute(
                    "SELECT SUM(imdb_rating IS NOT NULL),"
                    " SUM(ratings_synced=1 AND imdb_rating IS NULL AND imdb_id IS NOT NULL),"
                    f" SUM(imdb_id IS NOT NULL AND imdb_id<>'' AND ratings_synced=0) FROM {tbl}").fetchone()
                out[kind] = {"matched": n[0] or 0, "not_found": n[1] or 0, "errors": 0, "pending": n[2] or 0}
            return out
        finally:
            conn.close()

    def show_season_numbers(self, show_id: int) -> list:
        conn = self._get_connection()
        try:
            return [r["season_number"] for r in conn.execute(
                "SELECT season_number FROM seasons WHERE show_id=? ORDER BY season_number",
                (show_id,)).fetchall()]
        finally:
            conn.close()

    def backfill_episodes(self, show_id: int, season_number: int, episodes: list,
                          season_overview: str | None = None, season_poster: str | None = None,
                          overwrite_air_date: bool = False) -> int:
        """UPSERT a season's episodes from the metadata provider so the show's
        FULL episode list is represented — owned episodes (from the server) keep
        has_file=1, and episodes the server doesn't have are inserted as MISSING
        (has_file=0). Existing rows get gap-only metadata fills (never clobbered);
        the season row is created if it didn't exist (a fully-missing season).
        ``overwrite_air_date``: when True, a provided air_date REPLACES the stored
        one instead of gap-filling — the schedule refresh re-pulls from TMDB, and
        a rescheduled premiere must move (gap-fill is the right policy for
        artwork, not for dates). A blank incoming date never blanks a stored one.
        Returns the number of episode rows touched."""
        conn = self._get_connection()
        touched = 0
        try:
            conn.execute("INSERT OR IGNORE INTO seasons (show_id, season_number) VALUES (?, ?)",
                         (show_id, season_number))
            season_id = conn.execute("SELECT id FROM seasons WHERE show_id=? AND season_number=?",
                                     (show_id, season_number)).fetchone()["id"]
            if season_overview or season_poster:
                conn.execute("UPDATE seasons SET overview=COALESCE(NULLIF(overview, ''), ?), "
                             "poster_url=COALESCE(NULLIF(poster_url, ''), ?) WHERE id=?",
                             (season_overview, season_poster, season_id))
            for e in (episodes or []):
                en = e.get("episode_number")
                if en is None:
                    continue
                row = conn.execute(
                    "SELECT id FROM episodes WHERE show_id=? AND season_number=? AND episode_number=?",
                    (show_id, season_number, en)).fetchone()
                if row:
                    sets, params = [], []
                    for col in ("title", "still_url", "overview", "air_date", "rating", "runtime_minutes"):
                        if e.get(col) is None:
                            continue
                        if overwrite_air_date and col == "air_date" and e[col]:
                            sets.append("air_date=?")
                        elif col == "title" and overwrite_air_date and not _placeholder_title(e[col]):
                            # "Episode 5" and "TBA" are what the provider says before
                            # an episode has a name: its real one replaces them. only
                            # from the provider the title came from (the same caller
                            # that may move an air date): a show whose episodes really
                            # are called "Episode 1" keeps them when another provider
                            # fills its gaps
                            sets.append("title=CASE WHEN title IS NULL OR title='' OR "
                                        "title GLOB 'Episode [0-9]*' OR UPPER(title) IN ('TBA','TBD') "
                                        "THEN ? ELSE title END")
                        else:
                            sets.append(f"{col}=COALESCE(NULLIF({col}, ''), ?)")
                        params.append(e[col])
                    if sets:
                        params += [row["id"]]
                        conn.execute(f"UPDATE episodes SET {', '.join(sets)} WHERE id=?", params)
                        touched += 1
                else:
                    # a new episode takes its season's flag: one added to a
                    # season you unmonitored stays unmonitored
                    conn.execute(
                        "INSERT INTO episodes (show_id, season_id, season_number, episode_number, title, "
                        "overview, air_date, runtime_minutes, still_url, rating, has_file, monitored) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, "
                        "COALESCE((SELECT monitored FROM seasons WHERE id=?), 1))",
                        (show_id, season_id, season_number, en, e.get("title"), e.get("overview"),
                         e.get("air_date"), e.get("runtime_minutes"), e.get("still_url"), e.get("rating"),
                         season_id))
                    touched += 1
            self._apply_specials_policy(conn, show_id)
            conn.commit()
            return touched
        finally:
            conn.close()

    def server_has_episodes(self, show_id: int, season_number: int, episode_numbers) -> bool:
        """True when the server holds any of these episode numbers in this season
        (a server numbering a lumped anime season TMDB's way)."""
        nums = [int(n) for n in episode_numbers or []]
        if not nums:
            return False
        conn = self._get_connection()
        try:
            marks = ",".join("?" * len(nums))
            return conn.execute(
                f"SELECT 1 FROM episodes WHERE show_id=? AND season_number=? "
                f"AND episode_number IN ({marks}) AND server_id IS NOT NULL LIMIT 1",
                [show_id, season_number] + nums).fetchone() is not None
        finally:
            conn.close()

    def server_episode_titles(self, show_id: int) -> list:
        """[(season, episode, title)] of the regular episodes the media server
        itself has. soulsync's own placements ('ss:') say nothing about how
        the server numbers a show, so they are left out."""
        conn = self._get_connection()
        try:
            return [tuple(r) for r in conn.execute(
                "SELECT season_number, episode_number, title FROM episodes WHERE show_id=? "
                "AND season_number>0 AND server_id IS NOT NULL AND server_id NOT LIKE 'ss:%'",
                (int(show_id),))]
        finally:
            conn.close()

    def episode_days(self, show_id: int) -> dict:
        """{(season, episode): (air date, title)} of a show"""
        conn = self._get_connection()
        try:
            return {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(
                "SELECT season_number, episode_number, air_date, title FROM episodes WHERE show_id=?",
                (int(show_id),))}
        finally:
            conn.close()

    def settle_episodes(self, show_id: int, listed: dict) -> int:
        """tidy a show after its whole episode list was pulled. ``listed`` is
        {(season, episode): episode} as it was just written (#3036).

        an episode listed under one number and also there as a missing row
        under another (a season split another way before) is one episode: the
        row that isn't listed goes and its wish moves over. and a row that
        still carries another listed episode's name and picture gets its own.
        rows with a file or a server id keep both. Returns rows dropped."""
        from core.video.numbering import _day, _plain_title
        regular = {k: e for k, e in (listed or {}).items() if k[0] > 0}
        if not regular:
            return 0
        seasons = {k[0] for k in regular}
        by_day, by_title = {}, {}
        for k, e in regular.items():
            if _day(e.get("air_date")):
                by_day.setdefault(_day(e["air_date"]), []).append(k)
            if _plain_title(e.get("title")):
                by_title.setdefault(_plain_title(e["title"]), set()).add(k)
        conn = self._get_connection()
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, season_number, episode_number, title, air_date, server_id, has_file "
                "FROM episodes WHERE show_id=? AND season_number>0", (int(show_id),))]
            doubles, missing = {}, {}
            for r in rows:
                key = (r["season_number"], r["episode_number"])
                name = _plain_title(r["title"])
                if key in regular:
                    own = _plain_title(regular[key].get("title"))
                    if own and name and name != own and (by_title.get(name) or set()) - {key} and (
                            r["server_id"] is None or str(r["server_id"]).startswith("ss:")):
                        e = regular[key]
                        conn.execute(
                            "UPDATE episodes SET title=?, overview=?, still_url=?, rating=?, "
                            "runtime_minutes=? WHERE id=?",
                            (e.get("title"), e.get("overview"), e.get("still_url"), e.get("rating"),
                             e.get("runtime_minutes"), r["id"]))
                elif r["server_id"] is None and not r["has_file"] and _day(r["air_date"]):
                    missing.setdefault(_day(r["air_date"]), []).append((key, name))
            for day, left in missing.items():
                there = by_day.get(day) or []
                for key, name in left:
                    same = [k for k in there if name and _plain_title(regular[k].get("title")) == name]
                    if not same and key[0] not in seasons and len(there) == len(left) == 1:
                        same = there        # one that day on both sides, named in another language
                    if len(same) == 1:
                        doubles.setdefault(key[0], {})[key[1]] = same[0]
            conn.commit()
        finally:
            conn.close()
        gone = sum(self.retire_renumbered_episodes(show_id, s, m) for s, m in doubles.items())
        if doubles:
            conn = self._get_connection()
            try:
                conn.execute(
                    "DELETE FROM seasons WHERE show_id=? AND server_id IS NULL AND season_number IN (%s) "
                    "AND NOT EXISTS (SELECT 1 FROM episodes e WHERE e.season_id=seasons.id)"
                    % ",".join("?" * len(doubles)), (int(show_id), *doubles))
                conn.commit()
            finally:
                conn.close()
        return gone

    def drop_vacated_episodes(self, show_id: int, episode_ids, batch: str) -> int:
        """drop the episodes a refile emptied that no provider knows: no file,
        no air date, no TVDB id. they were only made because a pack was filed
        by its own numbers (#3036). what each was is kept with the batch's
        history, so an undo can put it back. Returns rows dropped."""
        conn = self._get_connection()
        try:
            gone = 0
            for eid in {int(i) for i in episode_ids or []}:
                row = conn.execute(
                    "SELECT id, season_number, episode_number, title FROM episodes WHERE id=? "
                    "AND show_id=? AND season_number>0 AND COALESCE(air_date, '')='' AND tvdb_id IS NULL "
                    "AND NOT EXISTS (SELECT 1 FROM media_files f WHERE f.episode_id=episodes.id)",
                    (eid, int(show_id))).fetchone()
                if not row:
                    continue
                conn.execute("UPDATE video_file_changes SET snapshot=? WHERE batch=? AND from_episode_id=?",
                             (json.dumps(dict(row)), batch, eid))
                conn.execute("DELETE FROM episodes WHERE id=?", (eid,))
                conn.execute("DELETE FROM seasons WHERE show_id=? AND season_number=? AND NOT EXISTS "
                             "(SELECT 1 FROM episodes e WHERE e.season_id=seasons.id)",
                             (int(show_id), row["season_number"]))
                gone += 1
            conn.commit()
            return gone
        finally:
            conn.close()

    def restore_vacated_episode(self, show_id: int, was: dict) -> bool:
        """put back an episode drop_vacated_episodes took, under its old id"""
        conn = self._get_connection()
        try:
            s, e = int(was["season_number"]), int(was["episode_number"])
            conn.execute("INSERT OR IGNORE INTO seasons (show_id, season_number) VALUES (?, ?)",
                         (int(show_id), s))
            conn.execute(
                "INSERT OR IGNORE INTO episodes (id, show_id, season_id, season_number, episode_number, title) "
                "SELECT ?, show_id, id, season_number, ?, ? FROM seasons WHERE show_id=? AND season_number=?",
                (int(was["id"]), e, was.get("title"), int(show_id), s))
            conn.commit()
            return conn.execute("SELECT 1 FROM episodes WHERE id=? AND show_id=?",
                                (int(was["id"]), int(show_id))).fetchone() is not None
        except (sqlite3.Error, KeyError, TypeError, ValueError):
            return False
        finally:
            conn.close()

    def set_scene_numbers(self, show_id: int, season_number: int, moved: dict) -> None:
        """write down the split number of each episode of a season kept the way
        the server numbers it ({episode: (scene season, scene episode)}). the
        season's old rows go first, so an empty ``moved`` clears it."""
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM episode_scene_numbers WHERE show_id=? AND season_number=?",
                         (int(show_id), int(season_number)))
            conn.executemany(
                "INSERT OR REPLACE INTO episode_scene_numbers "
                "(show_id, season_number, episode_number, scene_season, scene_episode) "
                "VALUES (?,?,?,?,?)",
                [(int(show_id), int(season_number), int(old), int(new[0]), int(new[1]))
                 for old, new in (moved or {}).items()])
            conn.commit()
        finally:
            conn.close()

    def scene_number(self, show_tmdb_id, season_number, episode_number):
        """(scene season, scene episode) for an episode of a season kept the
        way the server numbers it, or None. never raises."""
        try:
            args = (int(show_tmdb_id), int(season_number), int(episode_number))
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT n.scene_season, n.scene_episode FROM episode_scene_numbers n "
                "JOIN shows s ON s.id = n.show_id WHERE s.tmdb_id=? "
                "AND n.season_number=? AND n.episode_number=? ORDER BY s.id LIMIT 1",
                args).fetchone()
            return (int(row[0]), int(row[1])) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def retire_renumbered_episodes(self, show_id: int, season_number: int, moved: dict) -> int:
        """drop the missing rows an episode left behind at its TMDB number once
        it's filed under TVDB's ({old episode: (season, episode)}), and move any
        wishlist row along with it. the episode itself lives on at the new number,
        so this is a merge, not a delete of a fact. rows with a file or a server
        id are never touched. Returns rows dropped."""
        if not moved:
            return 0
        conn = self._get_connection()
        try:
            show = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (show_id,)).fetchone()
            dropped = 0
            for old, (ns, ne) in moved.items():
                row = conn.execute(
                    "SELECT id FROM episodes WHERE show_id=? AND season_number=? AND episode_number=? "
                    "AND server_id IS NULL AND COALESCE(has_file, 0)=0",
                    (show_id, season_number, int(old))).fetchone()
                if row:
                    conn.execute("DELETE FROM subtitle_wanted WHERE video_kind='episode' AND video_id=?",
                                 (row["id"],))
                    conn.execute("DELETE FROM episodes WHERE id=?", (row["id"],))
                    dropped += 1
                if show and show["tmdb_id"] is not None:
                    key = (int(show["tmdb_id"]), season_number, int(old))
                    conn.execute(
                        "UPDATE OR IGNORE video_wishlist SET season_number=?, episode_number=? "
                        "WHERE kind='episode' AND tmdb_id=? AND season_number=? AND episode_number=?",
                        (int(ns), int(ne)) + key)
                    # already wished at the new number too: one row is enough
                    conn.execute(
                        "DELETE FROM video_wishlist "
                        "WHERE kind='episode' AND tmdb_id=? AND season_number=? AND episode_number=?",
                        key)
            conn.commit()
            return dropped
        finally:
            conn.close()

    def enrichment_unmatched(self, service: str, kind: str, status: str = "not_found",
                             search=None, limit: int = 50, offset: int = 0) -> dict:
        if kind == "episode" and service == "tmdb":
            return self._episodes_missing_art(search, limit, offset)
        if service == "omdb" and kind in ("movie", "show"):
            return self._ratings_unmatched(kind, search, limit, offset)
        spec = _ENRICH.get(service, {}).get(kind)
        if not spec:
            return {"items": [], "total": 0}
        tbl, _idc, sc, ac = spec
        where, params = [], []
        if status == "pending":
            where.append(f"{sc} IS NULL")
        elif status == "unmatched":
            where.append(f"({sc} IS NULL OR {sc} IN ('not_found','error'))")
        else:
            where.append(f"{sc}='not_found'")
        if search:
            where.append("title LIKE ? COLLATE NOCASE")
            params.append("%" + search + "%")
        where_sql = " WHERE " + " AND ".join(where)
        conn = self._get_connection()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM {tbl}{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT id, title, year, {ac} AS last_attempted, "
                f"(poster_url IS NOT NULL AND poster_url<>'') AS has_poster "
                f"FROM {tbl}{where_sql} ORDER BY COALESCE(sort_title, title) COLLATE NOCASE "
                f"LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["has_poster"] = bool(d.get("has_poster"))
                items.append(d)
            return {"items": items, "total": total}
        finally:
            conn.close()

    def _episodes_missing_art(self, search, limit, offset) -> dict:
        """Episodes still lacking a still image (for the manager's Episodes view).
        Read-only: episode art is backfilled as a cascade, not a retry queue."""
        where = ["(e.still_url IS NULL OR e.still_url='')"]
        params: list = []
        if search:
            where.append("(e.title LIKE ? COLLATE NOCASE OR sh.title LIKE ? COLLATE NOCASE)")
            params += ["%" + search + "%", "%" + search + "%"]
        where_sql = " WHERE " + " AND ".join(where)
        conn = self._get_connection()
        try:
            total = conn.execute(
                f"SELECT COUNT(*) FROM episodes e JOIN shows sh ON sh.id=e.show_id{where_sql}",
                params).fetchone()[0]
            rows = conn.execute(
                "SELECT e.id, sh.title || ' · S' || e.season_number || 'E' || e.episode_number "
                "|| COALESCE(' · ' || e.title, '') AS title, e.air_date AS year, "
                "0 AS has_poster, NULL AS last_attempted "
                f"FROM episodes e JOIN shows sh ON sh.id=e.show_id{where_sql} "
                "ORDER BY sh.sort_title, e.season_number, e.episode_number LIMIT ? OFFSET ?",
                params + [limit, offset]).fetchall()
            return {"items": [dict(r) | {"has_poster": False} for r in rows], "total": total}
        finally:
            conn.close()

    def _ratings_unmatched(self, kind: str, search, limit: int, offset: int) -> dict:
        tbl = {"movie": "movies", "show": "shows"}[kind]
        where = ["imdb_rating IS NULL", "imdb_id IS NOT NULL", "imdb_id<>''"]
        params: list = []
        if search:
            where.append("title LIKE ? COLLATE NOCASE")
            params.append("%" + search + "%")
        where_sql = " WHERE " + " AND ".join(where)
        conn = self._get_connection()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM {tbl}{where_sql}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT id, title, year, (poster_url IS NOT NULL AND poster_url<>'') AS has_poster "
                f"FROM {tbl}{where_sql} ORDER BY COALESCE(sort_title, title) COLLATE NOCASE "
                "LIMIT ? OFFSET ?", params + [limit, offset]).fetchall()
            return {"items": [dict(r) | {"has_poster": bool(r["has_poster"])} for r in rows], "total": total}
        finally:
            conn.close()

    def enrichment_retry(self, service: str, kind: str, scope: str = "failed", item_id=None) -> int:
        """Re-queue items by resetting status/last_attempted to NULL."""
        if service == "omdb":
            tbl = {"movie": "movies", "show": "shows"}.get(kind)
            if not tbl:
                return 0
            conn = self._get_connection()
            try:
                if scope == "item" and item_id is not None:
                    cur = conn.execute(f"UPDATE {tbl} SET ratings_synced=0 WHERE id=?", (item_id,))
                else:
                    cur = conn.execute(f"UPDATE {tbl} SET ratings_synced=0 WHERE imdb_rating IS NULL")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()
        if service in ("ryd", "sponsorblock", "dearrow"):
            col = {"ryd": "ryd_status", "sponsorblock": "sb_status", "dearrow": "dearrow_status"}[service]
            att = {"ryd": "ryd_attempted", "sponsorblock": "sb_attempted", "dearrow": "dearrow_attempted"}[service]
            conn = self._get_connection()
            try:
                if scope == "item" and item_id is not None:
                    cur = conn.execute(
                        f"UPDATE youtube_video_stats SET {col}=NULL, {att}=NULL WHERE youtube_id=?",
                        (str(item_id),))
                else:
                    cur = conn.execute(
                        f"UPDATE youtube_video_stats SET {col}=NULL, {att}=NULL "
                        f"WHERE {col} IN ('not_found','error')")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()
        if service in _BACKFILL:
            spec = _BACKFILL[service].get(kind)
            if not spec:
                return 0
            tbl, sc, ac, _has = spec
            conn = self._get_connection()
            try:
                if scope == "item" and item_id is not None:
                    cur = conn.execute(f"UPDATE {tbl} SET {sc}=NULL, {ac}=NULL WHERE id=?", (item_id,))
                else:
                    cur = conn.execute(
                        f"UPDATE {tbl} SET {sc}=NULL, {ac}=NULL WHERE {sc} IN ('not_found','error')")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()
        spec = _ENRICH.get(service, {}).get(kind)
        if not spec:
            return 0
        tbl, _idc, sc, ac = spec
        conn = self._get_connection()
        try:
            if scope == "item" and item_id is not None:
                cur = conn.execute(f"UPDATE {tbl} SET {sc}=NULL, {ac}=NULL WHERE id=?", (item_id,))
            else:
                cur = conn.execute(
                    f"UPDATE {tbl} SET {sc}=NULL, {ac}=NULL WHERE {sc} IN ('not_found','error')")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def retry_all_failed(self) -> int:
        """Re-queue every failed/not_found item across ALL enrichment services and
        their kinds (the modal's GLOBAL 'Retry all failed'). Derives the service+kind
        set from the same maps the workers use, so it stays in sync. Returns the
        total number of items re-queued."""
        pairs = [(svc, k) for svc, kinds in _ENRICH.items() for k in kinds]   # tmdb, tvdb
        pairs += [("omdb", "movie"), ("omdb", "show")]                        # ratings (special-cased)
        pairs += [(svc, k) for svc, kinds in _BACKFILL.items() for k in kinds]  # fanart/trakt/…
        pairs += [("ryd", "video"), ("sponsorblock", "video"), ("dearrow", "video")]  # YouTube video stats
        total = 0
        for svc, kind in pairs:
            try:
                total += self.enrichment_retry(svc, kind, scope="failed")
            except Exception:
                logger.exception("retry_all_failed: %s/%s failed", svc, kind)
        return total

    def requeue_shows_for_airtime(self) -> int:
        """One-time backfill: re-queue TVDB enrichment for shows that have a
        tvdb_id but no air time yet, so the worker re-fetches `airsTime`. Only
        touches shows missing the time — idempotent, fills in the background."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE shows SET tvdb_match_status=NULL, tvdb_last_attempted=NULL "
                "WHERE tvdb_id IS NOT NULL AND (airs_time IS NULL OR airs_time='')")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    @property
    def schema_version(self) -> int:
        conn = self._get_connection()
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()

    # ── video_settings KV (temporary home until the settings.db move) ────────
    def get_setting(self, key: str, default=None):
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT value FROM video_settings WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row is not None else default
        finally:
            conn.close()

    def anime_side_server_ids(self, server_source, server_ids) -> set:
        """Which of these shows (the server's ids) are on the anime side;
        none while no anime library is usable. Never raises."""
        ids = [str(i) for i in (server_ids or []) if i is not None]
        if not ids:
            return set()
        conn = self._get_connection()
        try:
            out = set()
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                out |= {str(r[0]) for r in conn.execute(
                    "SELECT s.server_id FROM shows s WHERE s.server_source = ? AND s.server_id IN (%s) AND %s"
                    % (",".join("?" * len(chunk)), anime_side_sql("s")),
                    [server_source] + chunk)}
            return out
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def anime_side_refs(self, *, show_ids=(), server_ids=(), tmdb_ids=()) -> dict:
        """Which of these shows are on the anime side, by however a caller
        names them: library show ids, (server, server id) pairs, or TMDB ids
        (anime_tmdb_sql). {'ids': set, 'server_ids': set of pairs, 'tmdb_ids':
        set}, every set empty while no anime library is usable. Never raises."""
        out = {"ids": set(), "server_ids": set(), "tmdb_ids": set()}
        conn = self._get_connection()
        try:
            if not conn.execute("SELECT " + ANIME_SIDE_ON_SQL).fetchone()[0]:
                return out
            ids = sorted({int(i) for i in show_ids if str(i).isdigit()})
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                out["ids"] |= {int(r[0]) for r in conn.execute(
                    "SELECT s.id FROM shows s WHERE s.id IN (%s) AND %s"
                    % (",".join("?" * len(chunk)), anime_side_sql("s", gated=False)), chunk)}
            pairs = sorted({(str(a), str(b)) for a, b in server_ids if a and b})
            for source in sorted({a for a, _b in pairs}):
                sids = [b for a, b in pairs if a == source]
                out["server_ids"] |= {(source, sid) for sid in self.anime_side_server_ids(source, sids)}
            tmdbs = sorted({int(t) for t in tmdb_ids if str(t).isdigit()})
            for i in range(0, len(tmdbs), 500):
                chunk = tmdbs[i:i + 500]
                out["tmdb_ids"] |= {int(r[0]) for r in conn.execute(
                    "SELECT j.value FROM json_each(?) j WHERE %s" % anime_tmdb_sql("j.value", gated=False),
                    (json.dumps(chunk),))}
            return out
        except sqlite3.Error:
            return {"ids": set(), "server_ids": set(), "tmdb_ids": set()}
        finally:
            conn.close()

    def show_types_known(self, tmdb_ids) -> set:
        """The TMDB ids whose type SoulSync already knows: a library row
        (:meth:`owns_show`), or a stored type (show_type_hints). For the rest
        only TMDB's own row can say. Never raises."""
        tmdbs = sorted({int(t) for t in tmdb_ids if str(t).isdigit()})
        if not tmdbs:
            return set()
        conn = self._get_connection()
        try:
            out = set()
            for i in range(0, len(tmdbs), 500):
                chunk = json.dumps(tmdbs[i:i + 500])
                out |= {int(r[0]) for r in conn.execute(
                    "SELECT j.value FROM json_each(?) j WHERE EXISTS (SELECT 1 FROM shows s "
                    "WHERE s.tmdb_id = j.value AND " + _DECIDES_TYPE_SQL + ") "
                    "OR EXISTS (SELECT 1 FROM show_type_hints h "
                    "WHERE h.tmdb_id = j.value)", (chunk,))}
            return out
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def anime_side_on(self) -> bool:
        """An anime library is usable (the anime folder is set), so the
        library page has an Anime tab and its counts split shows from anime
        (:func:`anime_side_sql`). Never raises: unreadable means no."""
        conn = self._get_connection()
        try:
            return bool(conn.execute("SELECT " + ANIME_SIDE_ON_SQL).fetchone()[0])
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def set_setting(self, key: str, value: str) -> None:
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO video_settings(key, value, updated_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
                "updated_at = CURRENT_TIMESTAMP",
                (key, value),
            )
            conn.commit()
        finally:
            conn.close()

    def all_video_settings(self, exclude=frozenset()) -> dict:
        """Every video_settings key/value (for the config export). Values are
        stored as strings/JSON-strings; parsed back to objects where possible so
        the export is real JSON, not strings-of-JSON. ``exclude`` drops
        one-time/internal keys that shouldn't migrate."""
        import json as _json
        conn = self._get_connection()
        try:
            rows = conn.execute("SELECT key, value FROM video_settings").fetchall()
        finally:
            conn.close()
        out = {}
        for r in rows:
            k = r["key"]
            if k in exclude:
                continue
            v = r["value"]
            try:
                out[k] = _json.loads(v) if isinstance(v, str) else v
            except (ValueError, TypeError):
                out[k] = v
        return out

    def replace_video_settings(self, settings: dict) -> int:
        """Import: upsert a dict of video settings (config migration). Objects
        are re-serialized to their stored JSON-string form. Returns the count
        written."""
        import json as _json
        if not isinstance(settings, dict):
            return 0
        n = 0
        for k, v in settings.items():
            stored = v if isinstance(v, str) else _json.dumps(v)
            self.set_setting(str(k), stored)
            n += 1
        return n

    # ── video downloads (the grab → transfer pipeline) ────────────────────────
    _DL_FIELDS = ("kind", "title", "release_title", "source", "username", "filename",
                  "size_bytes", "quality_label", "target_dir", "status",
                  "media_id", "media_source", "year", "poster_url",
                  "candidates", "search_ctx", "tried_queries", "tried_files", "attempts",
                  "client_ref",   # torrent/usenet client tracking id
                  "indexer_id",   # prowlarr indexer that served it (per indexer seed goals)
                  "quality_profile_id",   # the profile the grab was judged under (P2)
                  "video_library_id",     # a second copy's library (#2029)
                  "client_id",            # the client instance it went to (#2336)
                  "routing_key",          # the library routing its paths are read by
                  "profile_id")           # who started it by hand (None = automatic)

    def add_video_download(self, rec: dict) -> int:
        """Insert a download row (status defaults to 'downloading'); returns its id."""
        rec = rec or {}
        cols = [f for f in self._DL_FIELDS if f in rec]
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO video_downloads (" + ", ".join(cols) + ") VALUES (" +
                ", ".join("?" for _ in cols) + ")",
                tuple(rec[c] for c in cols),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def list_video_downloads(self, limit: int = 100, profile_id=None,
                             include_cleared: bool = False) -> list:
        """the queue, live rows first. ``profile_id`` keeps only the rows that
        profile started by hand (a member's own queue). a row Clear hid while
        its torrent still seeds (#2825) is left out unless ``include_cleared``"""
        conds, args = [], []
        if not include_cleared:
            conds.append("cleared_at IS NULL")
        if profile_id is not None:
            conds.append("profile_id = ?")
            args.append(int(profile_id))
        where = ("WHERE " + " AND ".join(conds) + " ") if conds else ""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_downloads " + where + "ORDER BY "
                "CASE status WHEN 'downloading' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, "
                "id DESC LIMIT ?", (*args, int(limit))
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def video_downloads_after(self, dl_id: int, limit: int = 200) -> list:
        """download rows started after this one, oldest first (a retry chain's
        candidates: the caller decides which are the same item)"""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_downloads WHERE id > ? ORDER BY id LIMIT ?",
                (int(dl_id), int(limit))).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_video_download(self, dl_id: int) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT * FROM video_downloads WHERE id = ?", (int(dl_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_active_video_downloads(self) -> list:
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_downloads WHERE status IN "
                "('queued', 'downloading', 'importing', 'searching') ORDER BY id"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def count_active_youtube_downloads(self) -> int:
        """How many YouTube downloads are ACTIVELY in flight right now (fetching OR importing,
        not queued) — the concurrency gauge the wishlist pump checks before starting more.
        Counting 'importing' too keeps the worker's slot held while it moves into the library."""
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT COUNT(*) AS n FROM video_downloads "
                             "WHERE source='youtube' AND status IN ('downloading', 'importing')").fetchone()
            return int(r["n"]) if r else 0
        finally:
            conn.close()

    # A YouTube row is LIVE while it waits or runs; everything else is final.
    _YT_LIVE = ("queued", "downloading", "importing", "searching")
    # Final rows a new grab of the same video takes over instead of adding one
    # more. 'completed' is never reused: it is the record of a landed file.
    _YT_REUSABLE = ("failed", "import_failed", "cancelled")

    def claim_next_youtube_queued(self) -> dict | None:
        """Atomically take the oldest QUEUED YouTube download and flip it to
        'downloading', returning the row (or None if none can be claimed).

        Race-safe across threads AND processes: the flip is one conditional
        UPDATE, so of two claimers only one gets rowcount 1. A queued row whose
        video already has a download running (any process) is skipped by the
        same statement, so two rows for one video never run at once: they wrote
        the same file names and failed each other with WinError 32 and
        "Conversion failed!" on Boulder's server (two SoulSync processes on one
        database, Dec 17)."""
        busy = ("NOT EXISTS (SELECT 1 FROM video_downloads a WHERE a.source='youtube' "
                "AND a.media_id = q.media_id AND a.status IN ('downloading', 'importing') "
                "AND a.id <> q.id)")
        conn = self._get_connection()
        try:
            for _ in range(5):          # a lost race just means: look again
                row = conn.execute(
                    "SELECT q.id FROM video_downloads q WHERE q.source='youtube' "
                    "AND q.status='queued' AND " + busy + " ORDER BY q.id LIMIT 1").fetchone()
                if not row:
                    return None
                cur = conn.execute(
                    "UPDATE video_downloads SET status='downloading', updated_at=datetime('now') "
                    "WHERE id=? AND status='queued' AND id IN (SELECT q.id FROM video_downloads q "
                    "WHERE q.id=? AND " + busy + ")", (row["id"], row["id"]))
                conn.commit()
                if cur.rowcount:
                    got = conn.execute("SELECT * FROM video_downloads WHERE id=?",
                                       (row["id"],)).fetchone()
                    return dict(got) if got else None
            return None
        finally:
            conn.close()

    def touch_youtube_download(self, dl_id) -> bool:
        """The running worker's heartbeat: bump ``updated_at`` while the row is in
        flight. The orphan reaper only takes back rows whose heartbeat went
        quiet, which is what makes it safe with more than one process."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_downloads SET updated_at=datetime('now') WHERE id=? "
                "AND status IN ('downloading', 'importing')", (int(dl_id),))
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()

    def requeue_stale_youtube_download(self, dl_id, lease_seconds: int) -> bool:
        """Put an in-flight YouTube row back to 'queued' ONLY if nothing has
        touched it for ``lease_seconds``. One statement, so a heartbeat that
        lands first wins and the row is left to its worker."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_downloads SET status='queued', progress=0, import_phase=NULL, "
                "import_progress=0, updated_at=datetime('now') "
                "WHERE id=? AND source='youtube' AND status IN ('downloading', 'importing') "
                "AND (updated_at IS NULL OR updated_at < datetime('now', ?))",
                (int(dl_id), "-%d seconds" % max(1, int(lease_seconds))))
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()

    def enqueue_youtube_download(self, rec: dict) -> int:
        """Queue a native YouTube download, ONE row per video.

        * the video already has a live row (queued or running): return that id,
          change nothing;
        * it has a final failed/cancelled row: take the newest one back to
          'queued' with this grab's fields, ``attempts`` + 1;
        * otherwise insert a new row.

        Each retry used to insert another row (one video had 10 failed rows),
        and two live rows for one video ran side by side. The history table
        keeps every attempt's outcome either way, so the strike count is
        unchanged. Runs under BEGIN IMMEDIATE, so two enqueuers can't both
        decide to insert."""
        rec = dict(rec or {})
        rec["status"] = "queued"
        mid = str(rec.get("media_id") or "").strip()
        if not mid or (rec.get("source") or "youtube") != "youtube":
            return self.add_video_download(rec)
        cols = [f for f in self._DL_FIELDS if f in rec]
        live = ", ".join("'%s'" % x for x in self._YT_LIVE)
        reusable = ", ".join("'%s'" % x for x in self._YT_REUSABLE)
        conn = self._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id FROM video_downloads WHERE source='youtube' AND media_id=? "
                "AND status IN (" + live + ") ORDER BY id DESC LIMIT 1", (mid,)).fetchone()
            if row:
                conn.commit()
                return int(row["id"])
            row = conn.execute(
                "SELECT id FROM video_downloads WHERE source='youtube' AND media_id=? "
                "AND status IN (" + reusable + ") ORDER BY id DESC LIMIT 1", (mid,)).fetchone()
            if row:
                ucols = [c for c in cols if c != "attempts"]
                sets = [c + " = ?" for c in ucols]
                sets += ["attempts = COALESCE(attempts, 0) + 1", "error = NULL", "progress = 0",
                         "completed_at = NULL", "dest_path = NULL", "import_phase = NULL",
                         "import_progress = 0", "created_at = datetime('now')",
                         "updated_at = datetime('now')"]
                conn.execute("UPDATE video_downloads SET " + ", ".join(sets) + " WHERE id = ?",
                             tuple(rec[c] for c in ucols) + (int(row["id"]),))
                conn.commit()
                return int(row["id"])
            cur = conn.execute(
                "INSERT INTO video_downloads (" + ", ".join(cols) + ") VALUES (" +
                ", ".join("?" for _ in cols) + ")", tuple(rec[c] for c in cols))
            conn.commit()
            return int(cur.lastrowid)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def collapse_duplicate_youtube_rows(self) -> int:
        """Fold the duplicate rows the old enqueue left behind: per video, keep
        one live-or-final row (a running one first, else the newest) and delete
        the other queued/failed/cancelled ones. Running rows and 'completed'
        rows are never touched (history lives in video_download_history and is
        not read here). Idempotent. Returns how many rows went."""
        spare = ", ".join("'%s'" % x for x in ("queued",) + self._YT_REUSABLE)
        conn = self._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            # a video with a running download needs no queued or failed spare
            n = conn.execute(
                "DELETE FROM video_downloads WHERE source='youtube' AND media_id IS NOT NULL "
                "AND status IN (" + spare + ") AND EXISTS (SELECT 1 FROM video_downloads a "
                "WHERE a.source='youtube' AND a.media_id = video_downloads.media_id "
                "AND a.status IN ('downloading', 'importing'))").rowcount
            # otherwise the newest spare stands for the video
            n += conn.execute(
                "DELETE FROM video_downloads WHERE source='youtube' AND media_id IS NOT NULL "
                "AND status IN (" + spare + ") AND id < (SELECT MAX(k.id) FROM video_downloads k "
                "WHERE k.source='youtube' AND k.media_id = video_downloads.media_id "
                "AND k.status IN (" + spare + "))").rowcount
            conn.commit()
            return int(n or 0)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def youtube_rows_to_retry_after_fix(self, days: int = 7) -> list:
        """Failed native YouTube rows from the last ``days`` that are the newest
        row for their video, whose video never landed, and that have not had the
        one post-fix retry yet (``search_ctx.collision_retry``). The caller
        decides from the error text which ones the collision bug caused."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_downloads d WHERE d.source='youtube' AND d.status='failed' "
                "AND d.media_id IS NOT NULL "
                "AND COALESCE(d.completed_at, d.updated_at) >= datetime('now', ?) "
                "AND d.id = (SELECT MAX(k.id) FROM video_downloads k WHERE k.source='youtube' "
                "AND k.media_id = d.media_id) "
                "AND NOT EXISTS (SELECT 1 FROM video_download_history h WHERE h.source='youtube' "
                "AND h.outcome='completed' AND h.media_id = d.media_id) "
                "ORDER BY d.id", ("-%d days" % max(1, int(days)),)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    ctx = json.loads(d.get("search_ctx") or "{}")
                except (ValueError, TypeError):
                    ctx = {}
                if isinstance(ctx, dict) and ctx.get("collision_retry"):
                    continue
                out.append(d)
            return out
        finally:
            conn.close()

    def requeue_youtube_after_fix(self, dl_id) -> bool:
        """The one automatic retry: failed → queued, stamped in search_ctx so it
        never happens twice for the same row. Conditional on the row still
        being failed, so two processes can't both take it."""
        conn = self._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT status, search_ctx FROM video_downloads WHERE id=?",
                               (int(dl_id),)).fetchone()
            if not row or row["status"] != "failed":
                conn.commit()
                return False
            try:
                ctx = json.loads(row["search_ctx"] or "{}")
            except (ValueError, TypeError):
                ctx = {}
            ctx = ctx if isinstance(ctx, dict) else {}
            if ctx.get("collision_retry"):
                conn.commit()
                return False
            ctx["collision_retry"] = 1
            cur = conn.execute(
                "UPDATE video_downloads SET status='queued', error=NULL, progress=0, "
                "completed_at=NULL, dest_path=NULL, import_phase=NULL, import_progress=0, "
                "attempts=COALESCE(attempts, 0) + 1, search_ctx=?, created_at=datetime('now'), "
                "updated_at=datetime('now') WHERE id=? AND status='failed'",
                (json.dumps(ctx), int(dl_id)))
            conn.commit()
            return bool(cur.rowcount)
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def downloaded_youtube_video_ids(self) -> list:
        """YouTube video ids already successfully downloaded (from the permanent history).
        The watchlist scans exclude these — a completed video is removed from the wishlist
        on download, so without this it would be re-added (it's still in the channel's recent
        uploads / last-N net) and re-downloaded on every scan."""
        conn = self._get_connection()
        try:
            return [r["media_id"] for r in conn.execute(
                "SELECT DISTINCT media_id FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' AND media_id IS NOT NULL")]
        finally:
            conn.close()

    def owned_youtube_video_ids(self) -> list:
        """YouTube video ids whose file is (believed) still ON DISK — pruned rows excluded.
        The UI-annotation variant of the above: a 'Downloaded' badge means *you have this
        now*, while the scan dedup deliberately keeps pruned rows (had-it-once must never
        re-download)."""
        conn = self._get_connection()
        try:
            return [r["media_id"] for r in conn.execute(
                "SELECT DISTINCT media_id FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' AND media_id IS NOT NULL "
                "AND pruned_at IS NULL")]
        finally:
            conn.close()

    def youtube_ledger_rows(self) -> list:
        """Every still-on-disk (not pruned) completed YouTube grab with a recorded file
        path — the set the ghost-cleanup repair job path-checks. Rows without a
        dest_path can't be verified and are left out."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT id, media_id, title, channel_id, dest_path, published_at, "
                "completed_at FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' AND pruned_at IS NULL "
                "AND media_id IS NOT NULL "
                "AND dest_path IS NOT NULL AND dest_path != '' "
                "ORDER BY channel_id, published_at DESC")]
        finally:
            conn.close()

    def youtube_recent_failure_errors(self, days: int = 3) -> list:
        """Raw failure texts from the last few days — the input to the 'is yt-dlp
        out of date?' check. Recent only: a cluster across a couple of days is a
        broken extractor, whereas the same count spread over a year is not."""
        conn = self._get_connection()
        try:
            return [r["error"] for r in conn.execute(
                "SELECT error FROM video_download_history "
                "WHERE source='youtube' AND outcome='failed' AND error IS NOT NULL "
                "AND COALESCE(completed_at, grabbed_at) >= datetime('now', ?)",
                ("-%d days" % max(1, int(days)),))]
        finally:
            conn.close()

    def youtube_download_recovered(self, days: int = 3) -> bool:
        """Has a YouTube download SUCCEEDED since the most recent failure?

        Without this the health tile keeps reporting a cleared problem: Boulder's
        C: drive filled on the 31st, produced 18 'no space left on device' rows,
        was cleared the next day - and the tile went on demanding he free space he
        had already freed, because the failures were still inside its window. A
        light that stays red after the fault is fixed is a light you learn to
        ignore.
        """
        conn = self._get_connection()
        try:
            window = ("-%d days" % max(1, int(days)),)
            last_fail = conn.execute(
                "SELECT MAX(COALESCE(completed_at, grabbed_at)) FROM video_download_history "
                "WHERE source='youtube' AND outcome='failed' "
                "AND COALESCE(completed_at, grabbed_at) >= datetime('now', ?)", window).fetchone()[0]
            if not last_fail:
                return False
            last_ok = conn.execute(
                "SELECT MAX(COALESCE(completed_at, grabbed_at)) FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' "
                "AND COALESCE(completed_at, grabbed_at) >= datetime('now', ?)", window).fetchone()[0]
            return bool(last_ok and str(last_ok) > str(last_fail))
        except sqlite3.Error:
            logger.exception("youtube_download_recovered failed")
            return False
        finally:
            conn.close()

    def youtube_retry_state(self, max_fail: int = 3) -> dict:
        """``{video_id: {"strikes", "permanent", "attempts", "hours_since_last"}}``.

        The YouTube lane used to give up permanently after three strikes, with
        nothing to un-stick it: on Boulder's install all 17 wished videos were
        capped, ten of them on *transient* errors alone - retryable failures that
        happened to land three times. A bad afternoon killed the video forever.

        Only a GONE failure (deleted, private, members-only) is genuinely
        permanent. Everything else gets the same treatment the movie/TV wishlist
        gets: wait longer each time, never stop. ``hours_since_last`` is what the
        caller measures that wait against.
        """
        from core.youtube_errors import GONE, classify, strikes_for
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT media_id, error, "
                "  julianday('now') - julianday(COALESCE(completed_at, grabbed_at)) AS days_ago "
                "FROM video_download_history "
                "WHERE source='youtube' AND outcome='failed' AND media_id IS NOT NULL"
            ).fetchall()
        except sqlite3.Error:
            logger.exception("youtube_retry_state failed")
            return {}
        finally:
            conn.close()

        by_video: dict = {}
        for r in rows:
            by_video.setdefault(r["media_id"], []).append(
                {"error": r["error"], "days_ago": r["days_ago"]})

        out: dict = {}
        for vid, hist in by_video.items():
            ages = [h["days_ago"] for h in hist if h["days_ago"] is not None]
            out[vid] = {
                "strikes": strikes_for(hist, max_fail=max_fail),
                "permanent": any(classify(h["error"]) == GONE for h in hist),
                "attempts": len(hist),
                "hours_since_last": (min(ages) * 24.0) if ages else None,
            }
        return out

    def youtube_failed_counts(self, max_fail: int = 3) -> dict:
        """{video_id: strike count} from the permanent history — so the processor can
        stop re-grabbing a video that keeps failing instead of retrying it forever.

        Strikes are WEIGHTED by what the failure actually was, not counted raw. A
        members-only video spends the whole budget on its first attempt (retrying a
        paywall hourly learns nothing), and a video that simply hasn't been released
        yet spends none of it — counting "Premieres in 3 days" as a failure is what
        permanently skipped a video that then aired two days later. The weighting
        reads the stored error text, so it also repairs history already on disk."""
        from core.youtube_errors import strikes_for
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT media_id, error, "
                "  julianday('now') - julianday(COALESCE(completed_at, grabbed_at)) AS days_ago "
                "FROM video_download_history "
                "WHERE source='youtube' AND outcome='failed' AND media_id IS NOT NULL"
            ).fetchall()
        finally:
            conn.close()
        by_video: dict = {}
        for r in rows:
            by_video.setdefault(r["media_id"], []).append(
                {"error": r["error"], "days_ago": r["days_ago"]})
        return {vid: strikes_for(rs, max_fail=max_fail) for vid, rs in by_video.items()}

    def youtube_video_detail(self, youtube_id) -> dict | None:
        """Cached metadata for one YouTube video (title / thumbnail / duration / views) — the
        extra detail the download drawer shows. None if it was never cached by a channel scan."""
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT channel_id, title, thumbnail_url, duration, view_count "
                "FROM youtube_channel_videos WHERE youtube_id=? LIMIT 1", (youtube_id,)).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    # ── YouTube retention (auto-clean old channel episodes) ──────────────────────
    def youtube_channels_with_downloads(self) -> list:
        """Channel ids that have at least one still-on-disk (not pruned) downloaded episode —
        the set the retention automation iterates."""
        conn = self._get_connection()
        try:
            return [r["channel_id"] for r in conn.execute(
                "SELECT DISTINCT channel_id FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' AND channel_id IS NOT NULL "
                "AND pruned_at IS NULL")]
        finally:
            conn.close()

    def youtube_channel_episodes(self, channel_id) -> list:
        """A channel's downloaded, still-on-disk episodes (newest upload first) for retention —
        each carries the history id, file path, upload date + filename (date fallback)."""
        if not channel_id:
            return []
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT id, media_id, title, dest_path, filename, published_at, completed_at, size_bytes "
                "FROM video_download_history WHERE source='youtube' AND outcome='completed' "
                "AND channel_id=? AND pruned_at IS NULL ORDER BY published_at DESC, completed_at DESC",
                (str(channel_id),))]
        finally:
            conn.close()

    def youtube_channel_files(self, channel_id) -> list:
        """A channel's downloaded, still-on-disk videos for its library panel:
        the retention rows plus what the grab knew of the file (quality,
        resolution). Newest upload first."""
        if not channel_id:
            return []
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT id, media_id, title, dest_path, filename, published_at, completed_at, "
                "size_bytes, quality_label, resolution "
                "FROM video_download_history WHERE source='youtube' AND outcome='completed' "
                "AND channel_id=? AND pruned_at IS NULL ORDER BY published_at DESC, completed_at DESC",
                (str(channel_id),))]
        finally:
            conn.close()

    def youtube_channel_wished_ids(self, channel_id, profile_id: int = 1) -> list:
        """The channel's wished videos (youtube ids) for one profile."""
        if not channel_id:
            return []
        conn = self._get_connection()
        try:
            return [r["source_id"] for r in conn.execute(
                "SELECT source_id FROM video_wishlist WHERE profile_id=? AND kind='video' "
                "AND parent_source_id=? AND source_id IS NOT NULL", (int(profile_id), str(channel_id)))]
        finally:
            conn.close()

    def unprune_download(self, history_id) -> bool:
        """Undo a prune: the file is back (restored from the recycle bin)."""
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE video_download_history SET pruned_at=NULL WHERE id=?",
                               (int(history_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            return False
        finally:
            conn.close()

    def mark_download_pruned(self, history_id, when) -> bool:
        """Flag a history row as retention-pruned (file deleted) — kept so the scan's dedup
        still excludes it (no re-download). Returns True if a row was updated."""
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE video_download_history SET pruned_at=? "
                               "WHERE id=? AND pruned_at IS NULL", (when, int(history_id)))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            return False
        finally:
            conn.close()

    def media_tmdb_id(self, kind: str, media_id) -> tuple:
        """(tmdb_id, imdb_id) for a library movie/show row — used to resolve sidecar /
        subtitle metadata for an owned re-grab (whose media_id is the library id, not a
        TMDB id). (None, None) if the row is gone."""
        table = "movies" if str(kind or "").lower() == "movie" else "shows"
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT tmdb_id, imdb_id FROM %s WHERE id = ?" % table, (media_id,)
            ).fetchone()
            return (row["tmdb_id"], row["imdb_id"]) if row else (None, None)
        finally:
            conn.close()

    def video_external_ids(self, kind: str, *, media_id=None, tmdb_id=None) -> dict:
        """{tmdb_id, imdb_id, tvdb_id} for a library movie/show, found by its
        library row id (``media_id``) or by TMDB id. A movie has no tvdb_id.
        Missing values are None; an unknown title gives all None."""
        is_movie = str(kind or "").lower() == "movie"
        table = "movies" if is_movie else "shows"
        cols = "tmdb_id, imdb_id" + ("" if is_movie else ", tvdb_id")
        out = {"tmdb_id": None, "imdb_id": None, "tvdb_id": None}
        conn = self._get_connection()
        try:
            if media_id is not None:
                row = conn.execute("SELECT %s FROM %s WHERE id = ?" % (cols, table),
                                   (int(media_id),)).fetchone()
            elif tmdb_id is not None:
                row = conn.execute(
                    "SELECT %s FROM %s WHERE tmdb_id = ? "
                    "ORDER BY (imdb_id IS NULL OR imdb_id = '') LIMIT 1" % (cols, table),
                    (int(tmdb_id),)).fetchone()
            else:
                return out
            if row:
                for k in row.keys():
                    out[k] = row[k] or None
            return out
        except (sqlite3.Error, ValueError, TypeError):
            return out
        finally:
            conn.close()

    def video_title_year(self, kind: str, *, media_id=None, tmdb_id=None):
        """The year a library movie/show is named by -- a movie's year, a show's
        first-air year -- found by library row id (``media_id``) or TMDB id.
        None when the title isn't in the library or has no year."""
        is_movie = str(kind or "").lower() == "movie"
        expr = ("year" if is_movie else
                "COALESCE(year, CAST(substr(NULLIF(first_air_date, ''), 1, 4) AS INTEGER))")
        table = "movies" if is_movie else "shows"
        conn = self._get_connection()
        try:
            if media_id is not None:
                row = conn.execute("SELECT %s AS y FROM %s WHERE id = ?" % (expr, table),
                                   (int(media_id),)).fetchone()
            elif tmdb_id is not None:
                row = conn.execute("SELECT MIN(%s) AS y FROM %s WHERE tmdb_id = ?" % (expr, table),
                                   (int(tmdb_id),)).fetchone()
            else:
                return None
            return int(row["y"]) if row and row["y"] else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def episode_id_for(self, show_id: int, season, episode):
        """episodes.id for (show, season, episode) — resolves an owned re-grab's
        shows.id media_id to the episode row subtitle_wanted keys on. None when
        the row isn't there (yet)."""
        try:
            season, episode = int(season), int(episode)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT id FROM episodes WHERE show_id=? AND season_number=? "
                "AND episode_number=?",
                (int(show_id), season, episode),
            ).fetchone()
            return int(row["id"]) if row else None
        finally:
            conn.close()

    # ── subtitle_wanted ("Replace Bazarr" wanted queue) ──────────────────────
    @staticmethod
    def _subtitle_wanted_key(video_kind, video_id, language, hi=False, forced=False):
        return (str(video_kind), int(video_id), str(language or "en").lower(),
                int(bool(hi)), int(bool(forced)))

    def subtitle_want(self, video_kind, video_id, language, hi=False, forced=False,
                      user_set=False) -> int:
        """INSERT OR IGNORE one wanted row (UNIQUE on video × language × flags);
        returns the row id, existing or new. ``user_set=True`` marks a per-item
        override (the Phase 4 UI); the import hook always creates user_set=0
        rows, and only user_set=1 rows count as an override there."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO subtitle_wanted(video_kind, video_id, language, hi, forced, user_set) "
                "VALUES (?, ?, ?, ?, ?, ?)", key + (int(bool(user_set)),))
            conn.commit()
            row = conn.execute(
                "SELECT id FROM subtitle_wanted WHERE video_kind=? AND video_id=? "
                "AND language=? AND hi=? AND forced=?", key).fetchone()
            return int(row["id"])
        finally:
            conn.close()

    def subtitle_set_user_set(self, video_kind, video_id, language, user_set=True,
                              hi=False, forced=False) -> None:
        """Flip a wanted row's user_set flag. The manual-download API sets it
        to 1: an explicit user pick is protected from the Phase 3 upgrade
        loop. (``subtitle_want`` is INSERT OR IGNORE, so it can't flip a
        pre-existing row — hence the separate UPDATE.)"""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE subtitle_wanted SET user_set=? WHERE video_kind=? "
                "AND video_id=? AND language=? AND hi=? AND forced=?",
                (int(bool(user_set)),) + key)
            conn.commit()
        finally:
            conn.close()

    def subtitle_mark(self, video_kind, video_id, language, status, hi=False, forced=False,
                      count_attempt: bool = True) -> None:
        """Update a wanted row's status. Any status other than 'wanted' records a
        fetch attempt (attempts + 1, last_attempt_at = now); re-queueing to
        'wanted' leaves the attempt counters alone. Pass count_attempt=False
        when no fetch ran (e.g. the sidecar was already on disk) so ``attempts``
        stays an honest measure of FETCH attempts for Phase 2's backoff."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            if str(status) == "wanted" or not count_attempt:
                conn.execute(
                    "UPDATE subtitle_wanted SET status=? WHERE video_kind=? "
                    "AND video_id=? AND language=? AND hi=? AND forced=?",
                    (str(status),) + key)
            else:
                conn.execute(
                    "UPDATE subtitle_wanted SET status=?, attempts=attempts+1, "
                    "last_attempt_at=datetime('now') WHERE video_kind=? AND video_id=? "
                    "AND language=? AND hi=? AND forced=?", (str(status),) + key)
            conn.commit()
        finally:
            conn.close()

    def subtitle_get_wanted(self, limit: int = 100) -> list:
        """Rows still needing a fetch (status='wanted'), oldest first — Phase 2's
        retry-loop input."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM subtitle_wanted WHERE status='wanted' "
                "ORDER BY created_at, id LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def subtitle_get_for_video(self, video_kind, video_id) -> list:
        """Every wanted row for one video — the per-item override source: when
        rows exist, the import hook fetches THEIR languages instead of the global
        subtitle_langs.

        Insertion order (``ORDER BY id``), NOT alphabetical: rows are created in
        the user's priority order (``parse_langs`` order, promised "in priority
        order" by the settings UI), and with the providers' ~20/day quota the
        order decides which languages actually get fetched."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM subtitle_wanted WHERE video_kind=? AND video_id=? "
                "ORDER BY id",
                (str(video_kind), int(video_id))).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def subtitle_have(self, video_kind, video_id, language, hi=False, forced=False) -> bool:
        """True when a 'have' row exists for this video × language × flags."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT 1 FROM subtitle_wanted WHERE video_kind=? AND video_id=? "
                "AND language=? AND hi=? AND forced=? AND status='have'", key).fetchone()
            return row is not None
        finally:
            conn.close()

    # ── subtitle Phase 2: retryable queue, history, quota, re-key ──────────
    @staticmethod
    def _subtitle_backoff_hours(attempts: int) -> int:
        """Exponential backoff between fetch retries: 1h, 2h, 4h … capped at 7d.

        Pure (also duplicated in the worker for testability — keep in sync)."""
        try:
            a = max(0, int(attempts))
        except (TypeError, ValueError):
            a = 0
        return min(2 ** a, 168)

    def subtitle_get_retryable(self, limit: int = 50) -> list:
        """Rows the Phase 2 worker may attempt now: status='wanted' (never tried,
        e.g. created while keyless) plus status='failed' whose backoff has
        expired. 'have'/'fetching' rows are never returned. Oldest first.

        The backoff is applied here, not only by the caller: the worker reads a
        small oldest-first window (batch * 3) and filtered it afterwards, so once
        that many old 'failed' rows sat in their (up to 7 day) backoff, every
        newer row behind them was never reached. Same rule as
        ``core.video.subtitles.worker.row_eligible`` / ``_subtitle_backoff_hours``:
        min(2 ** attempts, 168) hours since ``last_attempt_at``."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM subtitle_wanted WHERE status IN ('wanted', 'failed') "
                "AND ((status = 'wanted' AND COALESCE(attempts, 0) = 0) "
                "     OR datetime(last_attempt_at) IS NULL "
                "     OR datetime(last_attempt_at, '+' || "
                "        MIN(1 << MIN(MAX(COALESCE(attempts, 0), 0), 8), 168) || ' hours') "
                "        <= datetime('now')) "
                "ORDER BY created_at, id LIMIT ?",
                (max(1, int(limit)),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def subtitle_log_fetch(self, video_kind, video_id, language, outcome,
                           provider="", candidate_title=None, score=None,
                           hi=False, forced=False) -> None:
        """Append one row to subtitle_fetch_history. Never raises."""
        try:
            conn = self._get_connection()
            try:
                conn.execute(
                    "INSERT INTO subtitle_fetch_history(video_kind, video_id, language, "
                    "hi, forced, provider, candidate_title, score, outcome) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (str(video_kind), int(video_id), str(language or "en").lower(),
                     int(bool(hi)), int(bool(forced)), str(provider or ""),
                     candidate_title if candidate_title is None else str(candidate_title),
                     None if score is None else float(score), str(outcome)))
                # Retention: history is observability, not an archive. Prune rows
                # older than 90 days on each write (single indexed delete).
                conn.execute(
                    "DELETE FROM subtitle_fetch_history "
                    "WHERE attempted_at < datetime('now', '-90 days')")
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001, S110 - history is observability, never fatal
            pass

    def subtitle_get_history(self, video_kind, video_id, limit: int = 50) -> list:
        """Fetch history for one video, newest first — Phase 4's UI input."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM subtitle_fetch_history WHERE video_kind=? AND video_id=? "
                "ORDER BY id DESC LIMIT ?",
                (str(video_kind), int(video_id), max(1, int(limit)))).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    @staticmethod
    def _today_utc() -> str:
        import datetime as _dt
        return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")

    def subtitle_quota_used(self, provider: str) -> int:
        """Downloads burned today (UTC) for a provider. 0 when unknown."""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT used FROM subtitle_quota WHERE provider=? AND day=?",
                (str(provider or ""), self._today_utc())).fetchone()
            return int(row["used"]) if row else 0
        except (sqlite3.Error, TypeError, ValueError):
            return 0
        finally:
            conn.close()

    def subtitle_quota_bump(self, provider: str) -> int:
        """Record one download against today's quota. Returns the new total."""
        day = self._today_utc()
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO subtitle_quota(provider, day, used) VALUES (?, ?, 1) "
                "ON CONFLICT(provider, day) DO UPDATE SET used = used + 1",
                (str(provider or ""), day))
            conn.commit()
            row = conn.execute(
                "SELECT used FROM subtitle_quota WHERE provider=? AND day=?",
                (str(provider or ""), day)).fetchone()
            return int(row["used"]) if row else 1
        finally:
            conn.close()

    def subtitle_delete_for_video(self, video_kind: str, video_id: int) -> int:
        """Delete all subtitle_wanted rows for a video key. Used for orphaned
        rows whose source (download/library row) no longer exists. Returns the
        count deleted."""
        try:
            video_id = int(video_id)
        except (TypeError, ValueError):
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM subtitle_wanted WHERE video_kind = ? AND video_id = ?",
                (str(video_kind or "").strip().lower(), video_id))
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def subtitle_delete_row(self, video_kind, video_id, language,
                            hi=False, forced=False) -> bool:
        """Delete one subtitle_wanted row (video × language × flags). Returns
        True when a row was removed. Used for residue rows: system-created
        (user_set=0) rows whose language fell out of the effective set after
        an override/global change — skipping them forever would accumulate
        dead rows that never get fetched. Never call for user_set=1 rows
        (explicit user picks)."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM subtitle_wanted WHERE video_kind=? AND video_id=? "
                "AND language=? AND hi=? AND forced=?", key)
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()

    def subtitle_source_exists(self, video_kind: str, video_id: int) -> bool | None:
        """Does the thing a subtitle_wanted row refers to still exist?

        Returns True/False, or None when the check itself failed (transient DB
        error — callers must NOT treat None as "gone"). Lets the wanted-loop
        worker clean up orphaned rows (e.g. download rows the user cleared)
        instead of retrying them forever.
        """
        try:
            video_id = int(video_id)
        except (TypeError, ValueError):
            return False
        kind = str(video_kind or "").strip().lower()
        conn = self._get_connection()
        try:
            if kind == "download":
                row = conn.execute("SELECT 1 FROM video_downloads WHERE id = ?",
                                   (video_id,)).fetchone()
            elif kind == "movie":
                row = conn.execute("SELECT 1 FROM movies WHERE id = ?",
                                   (video_id,)).fetchone()
            elif kind == "episode":
                row = conn.execute("SELECT 1 FROM episodes WHERE id = ?",
                                   (video_id,)).fetchone()
            elif kind == "show":
                row = conn.execute("SELECT 1 FROM shows WHERE id = ?",
                                   (video_id,)).fetchone()
            else:
                return False
            return row is not None
        except Exception:  # noqa: BLE001 - unknown, not gone
            return None
        finally:
            conn.close()


    def subtitle_rekey(self, download_id: int, video_kind: str, video_id: int) -> int:
        """Move download-keyed wanted rows onto their library row after the scanner
        ingests: ('download', download_id) → (video_kind, video_id). Returns the
        number of rows moved. INSERT-OR-IGNORE semantics per row would need the
        row ids — instead this moves only rows whose target key doesn't already
        exist (checked per row in Python; the table is small)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, language, hi, forced FROM subtitle_wanted "
                "WHERE video_kind='download' AND video_id=?",
                (int(download_id),)).fetchall()
            moved = 0
            for r in rows:
                exists = conn.execute(
                    "SELECT 1 FROM subtitle_wanted WHERE video_kind=? AND video_id=? "
                    "AND language=? AND hi=? AND forced=?",
                    (str(video_kind), int(video_id), r["language"],
                     int(r["hi"]), int(r["forced"]))).fetchone()
                if not exists:
                    conn.execute(
                        "UPDATE subtitle_wanted SET video_kind=?, video_id=? WHERE id=?",
                        (str(video_kind), int(video_id), int(r["id"])))
                    moved += 1
                else:
                    # Target already has this language — drop the stale
                    # download-keyed duplicate rather than orphaning it.
                    conn.execute("DELETE FROM subtitle_wanted WHERE id=?", (int(r["id"]),))
                    moved += 1
            # history follows the rows: it holds the upgrade loop's score
            # baseline, and the detail ui reads it by the library key.
            conn.execute(
                "UPDATE subtitle_fetch_history SET video_kind=?, video_id=? "
                "WHERE video_kind='download' AND video_id=?",
                (str(video_kind), int(video_id), int(download_id)))
            conn.commit()
            return moved
        finally:
            conn.close()

    def subtitle_video_info(self, video_kind, video_id) -> dict:
        """Identity + stored file path for a wanted row's video. Returns
        ``{tmdb_id?, imdb_id?, season?, episode?, relative_path?}`` — missing
        pieces are absent, never raises. ``relative_path`` is the media_files
        stored path (server-view); resolve it with
        ``core.video.path_resolver.resolve_video_file_path``."""
        info: dict = {}
        conn = self._get_connection()
        try:
            kind = str(video_kind or "")
            vid = int(video_id)
            if kind == "movie":
                row = conn.execute(
                    "SELECT tmdb_id, imdb_id FROM movies WHERE id=?", (vid,)).fetchone()
                if row:
                    if row["tmdb_id"]:
                        info["tmdb_id"] = row["tmdb_id"]
                    if row["imdb_id"]:
                        info["imdb_id"] = row["imdb_id"]
                mf = conn.execute(
                    "SELECT relative_path FROM media_files WHERE movie_id=? "
                    "ORDER BY id LIMIT 1", (vid,)).fetchone()
                if mf and mf["relative_path"]:
                    info["relative_path"] = mf["relative_path"]
            elif kind == "episode":
                row = conn.execute(
                    "SELECT season_number, episode_number, show_id FROM episodes "
                    "WHERE id=?", (vid,)).fetchone()
                if row:
                    info["season"] = row["season_number"]
                    info["episode"] = row["episode_number"]
                    # the subtitle sites only know a lumped season by its split
                    # numbers (Jujutsu Kaisen S01E48 has none, S03E01 has them)
                    scene = conn.execute(
                        "SELECT scene_season, scene_episode FROM episode_scene_numbers "
                        "WHERE show_id=? AND season_number=? AND episode_number=?",
                        (row["show_id"], row["season_number"], row["episode_number"])).fetchone()
                    if scene:
                        info["season"], info["episode"] = scene[0], scene[1]
                    show = conn.execute(
                        "SELECT tmdb_id, imdb_id FROM shows WHERE id=?",
                        (row["show_id"],)).fetchone()
                    if show:
                        if show["tmdb_id"]:
                            info["tmdb_id"] = show["tmdb_id"]
                        if show["imdb_id"]:
                            info["imdb_id"] = show["imdb_id"]
                mf = conn.execute(
                    "SELECT relative_path FROM media_files WHERE episode_id=? "
                    "ORDER BY id LIMIT 1", (vid,)).fetchone()
                if mf and mf["relative_path"]:
                    info["relative_path"] = mf["relative_path"]
            elif kind == "download":
                row = conn.execute(
                    "SELECT dest_path, search_ctx, media_id, media_source, kind "
                    "FROM video_downloads WHERE id=?", (vid,)).fetchone()
                if row:
                    if row["dest_path"]:
                        info["dest_path"] = row["dest_path"]
                    mid = row["media_id"]
                    src = str(row["media_source"] or "").lower()
                    if mid and src == "tmdb":
                        try:
                            info["tmdb_id"] = int(mid)
                        except (TypeError, ValueError):
                            pass
                    try:
                        ctx = json.loads(row["search_ctx"] or "{}")
                    except (ValueError, TypeError):
                        ctx = {}
                    if isinstance(ctx, dict):
                        if ctx.get("season") is not None:
                            info["season"] = ctx.get("season")
                            info["episode"] = ctx.get("episode")
        except Exception:  # noqa: BLE001, S110 - best-effort info lookup
            pass
        finally:
            conn.close()
        return info

    # ── subtitle Phase 3: per-movie/per-show language overrides ──────────
    # Why a SEPARATE table instead of reusing subtitle_wanted's user_set rows?
    # Policy vs state separation. The override is POLICY ("this show wants
    # en+es"); subtitle_wanted rows are per-video×language FETCH STATE. A
    # show-level override must not require materializing per-episode wanted
    # rows (a 200-episode show would need hundreds of rows before anything is
    # even wanted), and clearing an override is a single-row delete instead of
    # a sweep over every episode's rows. The import hook and the worker read
    # the override at fetch time (see
    # core.video.subtitles.helpers.effective_subtitle_languages); user_set=1
    # wanted rows keep their existing meaning (explicit per-video picks, e.g.
    # from the manual-download API, protected from the upgrade loop).
    _SUBTITLE_OVERRIDE_KINDS = ("movie", "show")

    @classmethod
    def _check_override_kind(cls, kind) -> str:
        k = str(kind or "").strip().lower()
        if k not in cls._SUBTITLE_OVERRIDE_KINDS:
            raise ValueError("kind must be 'movie' or 'show', got %r" % (kind,))
        return k

    def subtitle_override_set(self, kind, item_id, languages) -> list:
        """Set the per-item subtitle language override. Returns the stored
        (validated, lower-cased, de-duped) language list. Raises ValueError on
        a bad kind or bad language codes."""
        from core.video.subtitles.helpers import validate_lang_codes
        k = self._check_override_kind(kind)
        langs = validate_lang_codes(languages)
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO subtitle_overrides(kind, item_id, languages, updated_at) "
                "VALUES (?, ?, ?, datetime('now')) "
                "ON CONFLICT(kind, item_id) DO UPDATE SET languages=excluded.languages, "
                "updated_at=excluded.updated_at",
                (k, int(item_id), json.dumps(langs)))
            conn.commit()
            return langs
        finally:
            conn.close()

    def subtitle_override_clear(self, kind, item_id) -> bool:
        """Delete the override. Returns True when a row was removed."""
        k = self._check_override_kind(kind)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM subtitle_overrides WHERE kind=? AND item_id=?",
                (k, int(item_id)))
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()

    def subtitle_override_get(self, kind, item_id) -> list | None:
        """The override languages, or None when no override exists."""
        k = self._check_override_kind(kind)
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT languages FROM subtitle_overrides WHERE kind=? AND item_id=?",
                (k, int(item_id))).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        try:
            langs = json.loads(row["languages"])
            return [str(x) for x in langs] if isinstance(langs, list) else None
        except (ValueError, TypeError):
            return None

    def subtitle_show_for_episode(self, episode_id) -> int | None:
        """The shows.id owning an episode, or None. Used to resolve an
        episode's parent show for per-show subtitle language overrides."""
        try:
            eid = int(episode_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT show_id FROM episodes WHERE id=?", (eid,)).fetchone()
            return int(row["show_id"]) if row and row["show_id"] is not None else None
        except Exception:  # noqa: BLE001 - lookup failure reads as "no show"
            return None
        finally:
            conn.close()

    # ── subtitle Phase 3: upgrade loop ────────────────────────────────────
    def subtitle_get_upgradable(self, limit: int = 50, cooldown_hours: int = 24,
                                include_user_set: bool = False) -> list:
        """Rows the Phase 3 upgrade loop may evaluate: status='have' AND
        user_set=0 (explicit user picks are NEVER upgraded), whose upgrade
        re-check cooldown has expired (``last_upgrade_check_at`` — each video
        is re-evaluated at most once per cooldown, so a row that can't beat
        the delta doesn't burn a provider search every 30-minute worker
        cycle). Never-checked rows come first. Oldest first within that."""
        try:
            hours = max(1, int(cooldown_hours))
        except (TypeError, ValueError):
            hours = 24
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM subtitle_wanted "
                "WHERE status='have' AND (user_set=0 OR ?) "
                "AND (last_upgrade_check_at IS NULL "
                "OR last_upgrade_check_at < datetime('now', ?)) "
                "ORDER BY last_upgrade_check_at ASC, id ASC LIMIT ?",
                (int(bool(include_user_set)), "-%d hours" % hours,
                 max(1, int(limit)))).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def subtitle_latest_download_score(self, video_kind, video_id, language,
                                       hi=False, forced=False) -> float | None:
        """The score of the newest 'downloaded' history row for this
        video×language×flags — the upgrade loop's baseline for "is the new
        candidate better?". None when the current subtitle has no recorded
        score: the upgrade loop SKIPS those rows rather than upgrading blind."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT score FROM subtitle_fetch_history "
                "WHERE video_kind=? AND video_id=? AND language=? AND hi=? AND forced=? "
                "AND outcome='downloaded' AND score IS NOT NULL "
                "ORDER BY id DESC LIMIT 1", key).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        try:
            return float(row["score"])
        except (TypeError, ValueError):
            return None

    def subtitle_stamp_upgrade_check(self, video_kind, video_id, language,
                                     hi=False, forced=False) -> None:
        """Record that the upgrade loop evaluated this row — starts (or
        restarts) its re-check cooldown. Called for every evaluated row,
        including skips: a row with no history score will never become
        upgradable by waiting, so re-checking it every cycle is pure waste."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE subtitle_wanted SET last_upgrade_check_at=datetime('now') "
                "WHERE video_kind=? AND video_id=? AND language=? AND hi=? AND forced=?",
                key)
            conn.commit()
        finally:
            conn.close()

    # ── ai subtitle jobs (v81) ────────────────────────────────────────────────
    AI_JOB_ACTIVE = ("queued", "running", "paused")

    def ai_job_enqueue(self, video_kind, video_id, language, *, source="auto",
                       priority=20, created_by=None) -> dict:
        """a job for this video x language, or the one already waiting (its
        priority raised when this ask is more urgent). returns the row."""
        kind, vid, lang = str(video_kind), int(video_id), str(language or "en").lower()
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM subtitle_ai_jobs WHERE video_kind=? AND video_id=? AND language=? "
                "AND state IN ('queued','running','paused') ORDER BY id DESC LIMIT 1",
                (kind, vid, lang)).fetchone()
            if row:
                if int(priority) > int(row["priority"]):
                    conn.execute("UPDATE subtitle_ai_jobs SET priority=?, source=?, "
                                 "created_by=COALESCE(?, created_by), updated_at=datetime('now') WHERE id=?",
                                 (int(priority), str(source), created_by, row["id"]))
                    conn.commit()
                jid = row["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO subtitle_ai_jobs(video_kind, video_id, language, source, priority, created_by) "
                    "VALUES (?, ?, ?, ?, ?, ?)", (kind, vid, lang, str(source), int(priority), created_by))
                conn.commit()
                jid = cur.lastrowid
            return dict(conn.execute("SELECT * FROM subtitle_ai_jobs WHERE id=?", (jid,)).fetchone())
        finally:
            conn.close()

    def ai_job_get(self, job_id) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT * FROM subtitle_ai_jobs WHERE id=?", (int(job_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def ai_job_next(self, *, background_ok=True) -> dict | None:
        """the next job to run: highest priority, oldest first. with
        ``background_ok`` False only on-demand jobs (someone is watching)."""
        sql = ("SELECT * FROM subtitle_ai_jobs WHERE state IN ('queued','paused') %s "
               "ORDER BY priority DESC, id ASC LIMIT 1"
               % ("" if background_ok else "AND source='on_demand'"))
        conn = self._get_connection()
        try:
            row = conn.execute(sql).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    _AI_JOB_FIELDS = ("state", "progress", "stage", "eta_seconds", "error", "model", "device",
                      "spoken_language", "task", "confidence", "verdict", "output_path",
                      "duration_seconds", "started_at", "finished_at", "priority")

    def ai_job_update(self, job_id, **fields) -> None:
        cols = [k for k in fields if k in self._AI_JOB_FIELDS]
        if not cols:
            return
        sets = ", ".join("%s=?" % c for c in cols)
        vals = [fields[c] for c in cols]
        conn = self._get_connection()
        try:
            conn.execute("UPDATE subtitle_ai_jobs SET %s, updated_at=datetime('now') WHERE id=?" % sets,
                         (*vals, int(job_id)))
            conn.commit()
        finally:
            conn.close()

    def ai_job_cancel(self, job_id) -> bool:
        """a waiting job is cancelled here; a running one is flagged and the
        worker stops it between segments. True when it was active."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE subtitle_ai_jobs SET state='cancelled', finished_at=datetime('now'), "
                "updated_at=datetime('now') WHERE id=? AND state IN ('queued','paused','running')",
                (int(job_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def ai_job_requeue_running(self) -> int:
        """startup: a job a restart cut off goes back to the queue (it resumes
        from its checkpoint)."""
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE subtitle_ai_jobs SET state='queued', stage='resuming', "
                               "updated_at=datetime('now') WHERE state='running'")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def ai_job_list(self, *, active_only=False, limit=100, video_kind=None, video_id=None) -> list:
        where, args = [], []
        if active_only:
            where.append("state IN ('queued','running','paused')")
        if video_kind is not None:
            where.append("video_kind=?")
            args.append(str(video_kind))
        if video_id is not None:
            where.append("video_id=?")
            args.append(int(video_id))
        sql = "SELECT * FROM subtitle_ai_jobs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += (" ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'paused' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END,"
                " CASE WHEN state IN ('queued','paused','running') THEN -priority ELSE 0 END, "
                " CASE WHEN state IN ('queued','paused','running') THEN id ELSE -id END LIMIT ?")
        args.append(max(1, int(limit)))
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]
        finally:
            conn.close()

    def ai_job_position(self, job_id) -> int | None:
        """1 = next to run (or running). None when it isn't waiting."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT state, priority, id FROM subtitle_ai_jobs WHERE id=?",
                               (int(job_id),)).fetchone()
            if not row or row["state"] not in ("queued", "running", "paused"):
                return None
            if row["state"] == "running":
                return 1
            ahead = conn.execute(
                "SELECT COUNT(*) FROM subtitle_ai_jobs WHERE state IN ('queued','running','paused') AND "
                "(state='running' OR priority > ? OR (priority = ? AND id < ?))",
                (row["priority"], row["priority"], row["id"])).fetchone()[0]
            return int(ahead) + 1
        finally:
            conn.close()

    def ai_job_for_output(self, path) -> dict | None:
        """the newest finished job that wrote this sidecar (its confidence)."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT * FROM subtitle_ai_jobs WHERE output_path=? AND state='done' "
                               "ORDER BY id DESC LIMIT 1", (str(path),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def ai_job_prune(self, keep_days=30) -> int:
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM subtitle_ai_jobs WHERE state NOT IN ('queued','running','paused') "
                               "AND updated_at < datetime('now', ?)", ("-%d days" % int(keep_days),))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def subtitle_latest_download(self, video_kind, video_id, language,
                                 hi=False, forced=False) -> dict | None:
        """{score, provider} of the newest 'downloaded' history row, or None."""
        key = self._subtitle_wanted_key(video_kind, video_id, language, hi, forced)
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT score, provider FROM subtitle_fetch_history "
                "WHERE video_kind=? AND video_id=? AND language=? AND hi=? AND forced=? "
                "AND outcome='downloaded' ORDER BY id DESC LIMIT 1", key).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        return {"score": None if row["score"] is None else float(row["score"]),
                "provider": str(row["provider"] or "")}

    # ── subtitle delay per profile x subtitle file (v81) ──────────────────────
    def subtitle_delay_get(self, profile_id, video_path, sub_key, sub_sig="") -> int:
        """the saved delay in ms, 0 when none or the subtitle file changed."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT delay_ms, sub_sig FROM subtitle_delays WHERE profile_id=? "
                               "AND video_path=? AND sub_key=?",
                               (int(profile_id), str(video_path), str(sub_key))).fetchone()
        finally:
            conn.close()
        if not row:
            return 0
        if sub_sig and row["sub_sig"] and row["sub_sig"] != sub_sig:
            return 0
        return int(row["delay_ms"] or 0)

    def subtitle_delays_for(self, profile_id, video_path) -> dict:
        """{sub_key: (delay_ms, sub_sig)} for one file."""
        conn = self._get_connection()
        try:
            rows = conn.execute("SELECT sub_key, delay_ms, sub_sig FROM subtitle_delays WHERE profile_id=? "
                                "AND video_path=?", (int(profile_id), str(video_path))).fetchall()
        finally:
            conn.close()
        return {r["sub_key"]: (int(r["delay_ms"] or 0), str(r["sub_sig"] or "")) for r in rows}

    def subtitle_delay_set(self, profile_id, video_path, sub_key, delay_ms, sub_sig="") -> int:
        """save (0 clears). returns what was stored."""
        d = max(-30000, min(30000, int(delay_ms)))
        conn = self._get_connection()
        try:
            if d == 0:
                conn.execute("DELETE FROM subtitle_delays WHERE profile_id=? AND video_path=? AND sub_key=?",
                             (int(profile_id), str(video_path), str(sub_key)))
            else:
                conn.execute(
                    "INSERT INTO subtitle_delays(profile_id, video_path, sub_key, sub_sig, delay_ms) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(profile_id, video_path, sub_key) DO UPDATE SET "
                    "delay_ms=excluded.delay_ms, sub_sig=excluded.sub_sig, updated_at=datetime('now')",
                    (int(profile_id), str(video_path), str(sub_key), str(sub_sig or ""), d))
            conn.commit()
        finally:
            conn.close()
        return d

    def get_import_failed_video_downloads(self) -> list:
        """Downloads that finished but couldn't be auto-placed (sample / wrong episode /
        not-an-upgrade / corrupt / pack / parse fail). Their file is still on disk at
        ``dest_path`` — the Import page surfaces these for manual placement."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_downloads WHERE status = 'import_failed' ORDER BY id DESC"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def claim_import_failed_for_placing(self, dl_id: int) -> bool:
        """Take an unplaced download for a hand placement that runs in the
        background (#2755): import_failed -> importing / 'placing', in one
        statement, so a second request for the same row gets False and never
        imports the same files twice."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_downloads SET status='importing', import_phase='placing', "
                "updated_at=datetime('now') WHERE id=? AND status='import_failed'", (int(dl_id),))
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()

    def update_video_download(self, dl_id: int, **fields) -> None:
        """Patch a download row; ``updated_at`` is always bumped. Underscore-
        prefixed keys are transient patch metadata (e.g. ``_upgraded`` for the
        event bus), not columns — stripped here so producers can ride the patch."""
        fields = {k: v for k, v in fields.items() if not k.startswith("_")}
        if not fields:
            return
        keys = list(fields.keys())
        sets = ", ".join(k + " = ?" for k in keys) + ", updated_at = datetime('now')"
        conn = self._get_connection()
        try:
            conn.execute("UPDATE video_downloads SET " + sets + " WHERE id = ?",
                         tuple(fields[k] for k in keys) + (int(dl_id),))
            conn.commit()
        finally:
            conn.close()

    # ── Fresh Releases match cache ───────────────────────────────────────────
    def extto_detail_cached(self, url):
        """A previously-matched EXT.to release's detail facts, or None.

        This is the whole reason the hourly refresh is cheap: the board mostly
        repeats itself hour to hour, and a release's detail page never
        meaningfully changes, so a returning release costs no network at all.
        """
        if not url:
            return None
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT payload FROM video_extto_cache WHERE url = ?",
                               (str(url),)).fetchone()
            return json.loads(row["payload"]) if row else None
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("extto_detail_cached failed for %s", url)
            return None
        finally:
            conn.close()

    def extto_detail_store(self, url, detail) -> None:
        """Remember one release's detail facts. Best-effort — failing to cache
        costs a refetch next run, never the run itself."""
        if not url:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO video_extto_cache (url, payload, fetched_at) "
                "VALUES (?, ?, CURRENT_TIMESTAMP) ON CONFLICT(url) DO UPDATE SET "
                "payload = excluded.payload, fetched_at = CURRENT_TIMESTAMP",
                (str(url), json.dumps(detail or {})))
            conn.commit()
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("extto_detail_store failed for %s", url)
        finally:
            conn.close()

    def extto_cache_prune(self, keep: int = 4000) -> int:
        """Drop the oldest cached matches beyond ``keep``. The board is finite but
        its churn is not, so without this the table grows forever."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_extto_cache WHERE url IN ("
                "  SELECT url FROM video_extto_cache ORDER BY fetched_at DESC LIMIT -1 OFFSET ?)",
                (max(0, int(keep)),))
            conn.commit()
            return cur.rowcount or 0
        except sqlite3.Error:
            logger.exception("extto_cache_prune failed")
            return 0
        finally:
            conn.close()

    def torrents_awaiting_seed_release(self, limit=100) -> list:
        """Completed TORRENT grabs the seeding sweep still manages: imported,
        client ref known, not yet released."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_downloads WHERE status='completed' AND source='torrent' "
                "AND client_ref IS NOT NULL AND client_ref <> '' "
                "AND COALESCE(seed_released, 0) = 0 ORDER BY id LIMIT ?",
                (max(1, int(limit)),))]
        except sqlite3.Error:
            logger.exception("torrents_awaiting_seed_release failed")
            return []
        finally:
            conn.close()

    def title_download_history(self, kind: str, *, library_id=None, tmdb_id=None,
                               limit=50) -> list:
        """This TITLE's permanent acquisition history (arr-parity P9): every
        grab/import/upgrade/failure archived for it, newest first. A title can
        appear under BOTH identities (grabbed from a TMDB preview page before
        it was owned, re-grabbed from the library page after), so both are
        matched."""
        idents = []
        if library_id:
            idents.append(("library", str(library_id)))
        if tmdb_id:
            idents.append(("tmdb", str(tmdb_id)))
        if not idents:
            return []
        where = " OR ".join("(media_source=? AND media_id=?)" for _ in idents)
        args = [v for pair in idents for v in pair]
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_download_history WHERE kind IN (?, 'episode') AND (" + where + ") "
                "ORDER BY id DESC LIMIT ?",
                [kind] + args + [max(1, int(limit))])]
        except sqlite3.Error:
            logger.exception("title_download_history failed")
            return []
        finally:
            conn.close()

    def acquisition_state(self, kind: str, library_id: int, tmdb_id=None, profile_id: int = 1) -> dict:
        """Where this title stands right now, in one shape.

        The unit is what the user acts on: a movie is one unit, a show is its
        episodes, so a show's numbers are episode counts and a movie's are 0 or 1.

        'ignored' is un-owned AND unmonitored - the drain is deliberately not
        hunting it. Without its own bucket it hides inside 'wanted' and the page
        claims to be looking for something nothing is looking for.

        'queued' and 'downloading' come from the live queue and are a SUBSET of
        'wanted', not a sibling of it: a wished episode that is mid-grab is still
        wished. Callers that want disjoint buckets must say so in their labels.
        """
        counts = {k: 0 for k in ("owned", "wanted", "queued", "downloading",
                                 "failed", "ignored")}
        out = {"counts": counts, "total": 0, "kind": kind}
        if kind not in ("movie", "show"):
            return out
        conn = self._get_connection()
        try:
            if kind == "movie":
                row = conn.execute(
                    "SELECT has_file, monitored, tmdb_id FROM movies WHERE id=?",
                    (int(library_id),)).fetchone()
                if not row:
                    return out
                tmdb_id = row["tmdb_id"] if tmdb_id is None else tmdb_id
                out["total"] = 1
                if row["has_file"]:
                    counts["owned"] = 1
                elif not row["monitored"]:
                    counts["ignored"] = 1
                wl_kind = "movie"
            else:
                row = conn.execute("SELECT tmdb_id FROM shows WHERE id=?",
                                   (int(library_id),)).fetchone()
                if not row:
                    return out
                tmdb_id = row["tmdb_id"] if tmdb_id is None else tmdb_id
                eps = conn.execute(
                    "SELECT has_file, monitored, season_number, air_date FROM episodes WHERE show_id=?",
                    (int(library_id),)).fetchall()
                # specials you don't own and episodes that haven't aired are not
                # gaps: counting them read "22 missing" on a show whose every
                # aired episode is on disk. owned specials still count as owned.
                from datetime import date as _date
                today = _date.today().isoformat()
                for e in eps:
                    if e["has_file"]:
                        counts["owned"] += 1
                        out["total"] += 1
                        continue
                    if e["season_number"] == 0:
                        out["specials_missing"] = out.get("specials_missing", 0) + 1
                        continue
                    if e["air_date"] and str(e["air_date"])[:10] > today:
                        out["upcoming"] = out.get("upcoming", 0) + 1
                        continue
                    out["total"] += 1
                    if not e["monitored"]:
                        counts["ignored"] += 1
                wl_kind = "episode"

            if tmdb_id:
                for w in conn.execute(
                        "SELECT status FROM video_wishlist WHERE profile_id=? AND kind=? AND tmdb_id=?",
                        (int(profile_id), wl_kind, tmdb_id)):
                    st = (w["status"] or "").strip().lower()
                    if st == "failed":
                        counts["failed"] += 1
                    elif st != "downloaded":     # downloaded rows are 'owned' now
                        counts["wanted"] += 1

            # Live grabs, matched under BOTH identities the title can carry - a
            # grab started from the TMDB preview page keeps the tmdb identity even
            # after the title lands in the library (same rule as the history view).
            idents = [("library", str(library_id))]
            if tmdb_id:
                idents.append(("tmdb", str(tmdb_id)))
            where = " OR ".join("(media_source=? AND media_id=?)" for _ in idents)
            args = [v for pair in idents for v in pair]
            for d in conn.execute(
                    "SELECT status FROM video_downloads WHERE (" + where + ") "
                    "AND status IN ('queued','downloading','importing')", args):
                counts["queued" if d["status"] == "queued" else "downloading"] += 1
            return out
        except sqlite3.Error:
            logger.exception("acquisition_state failed")
            return out
        finally:
            conn.close()

    # A failed or cancelled row is only a record of a grab that went nowhere;
    # removing it from the queue touches nothing else (history keeps its own
    # copy). import_failed is kept out of plain clear-finished so a stray click
    # doesn't strand files waiting on Manual import, but explicit removal and
    # clear-all-failed can include it (#2337).
    VIDEO_DOWNLOAD_REMOVABLE_STATUSES = ("failed", "cancelled")
    VIDEO_DOWNLOAD_ALL_FAILED_STATUSES = ("failed", "cancelled", "import_failed")

    def remove_video_download(self, dl_id: int, include_import_failed: bool = False) -> bool:
        """Delete one failed/cancelled (and optionally import_failed) row from the queue.
        False when the row is missing or in any other state."""
        statuses = (self.VIDEO_DOWNLOAD_ALL_FAILED_STATUSES if include_import_failed
                    else self.VIDEO_DOWNLOAD_REMOVABLE_STATUSES)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_downloads WHERE id = ? AND status IN (%s)"
                % ",".join("?" * len(statuses)), (dl_id, *statuses))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def remove_video_downloads_bulk(self, dl_ids: list, include_import_failed: bool = True) -> int:
        """Delete multiple failed/cancelled/import_failed rows from the queue (#2337).
        Requests, wishlist rows, monitoring and history are never touched."""
        ids = [int(i) for i in (dl_ids or [])]
        if not ids:
            return 0
        statuses = (self.VIDEO_DOWNLOAD_ALL_FAILED_STATUSES if include_import_failed
                    else self.VIDEO_DOWNLOAD_REMOVABLE_STATUSES)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_downloads WHERE id IN (%s) AND status IN (%s)"
                % (",".join("?" * len(ids)), ",".join("?" * len(statuses))),
                (*ids, *statuses))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def list_removable_video_downloads(self, dl_ids=None, include_import_failed: bool = False) -> list:
        """Return failed/cancelled (and optionally import_failed) rows matching optional ids."""
        statuses = (self.VIDEO_DOWNLOAD_ALL_FAILED_STATUSES if include_import_failed
                    else self.VIDEO_DOWNLOAD_REMOVABLE_STATUSES)
        conn = self._get_connection()
        try:
            if dl_ids is not None:
                ids = [int(i) for i in dl_ids]
                if not ids:
                    return []
                rows = conn.execute(
                    "SELECT * FROM video_downloads WHERE id IN (%s) AND status IN (%s) ORDER BY id"
                    % (",".join("?" * len(ids)), ",".join("?" * len(statuses))),
                    (*ids, *statuses)).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM video_downloads WHERE status IN (%s) ORDER BY id"
                    % ",".join("?" * len(statuses)), statuses).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def failed_video_downloads(self) -> list:
        """Rows the queue holds as failed, oldest first (not cancelled, not
        import_failed: those keep their own actions)."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_downloads WHERE status='failed' ORDER BY id")]
        finally:
            conn.close()

    def clear_failed_video_downloads(self, include_import_failed: bool = False) -> int:
        """Delete every failed/cancelled (and optionally import_failed) row from the queue."""
        statuses = (self.VIDEO_DOWNLOAD_ALL_FAILED_STATUSES if include_import_failed
                    else self.VIDEO_DOWNLOAD_REMOVABLE_STATUSES)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_downloads WHERE status IN (%s)"
                % ",".join("?" * len(statuses)), statuses)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    # a completed torrent the seeding sweep has not released yet
    _SEEDING_ROW = ("status = 'completed' AND source = 'torrent' AND client_ref IS NOT NULL "
                    "AND client_ref <> '' AND COALESCE(seed_released, 0) = 0")

    def _hide_seeding_rows(self, conn) -> int:
        """Clear on a torrent still seeding toward its goal hides the row
        instead of deleting it: deleted, the sweep never heard of it again
        and the torrent seeded forever (#2825)"""
        cur = conn.execute(
            "UPDATE video_downloads SET cleared_at = CURRENT_TIMESTAMP "
            "WHERE cleared_at IS NULL AND " + self._SEEDING_ROW)
        return cur.rowcount

    def clear_finished_video_downloads(self, keep_seeding: bool = False) -> int:
        """Delete completed rows only. Failed and cancelled rows stay until
        Clear failed or Remove from list takes them; import_failed rows stay
        until Manual import places or dismisses them -- each is the only
        pointer to a file still sitting in the download area.
        ``keep_seeding``: seed goals are on, so a torrent the sweep still owes
        a removal is hidden, not deleted (#2825)."""
        conn = self._get_connection()
        try:
            hidden = self._hide_seeding_rows(conn) if keep_seeding else 0
            cur = conn.execute("DELETE FROM video_downloads WHERE status = 'completed'"
                               + (" AND cleared_at IS NULL" if keep_seeding else ""))
            conn.commit()
            return cur.rowcount + hidden
        finally:
            conn.close()

    def clear_everything_video_downloads(self, keep_seeding: bool = False) -> int:
        """Clear everything: completed, failed and cancelled rows together.
        import_failed rows still stay -- each is Manual import's only pointer
        to a file in the download area, and deleting it strands that file.
        ``keep_seeding`` as for clear_finished_video_downloads."""
        statuses = ("completed",) + self.VIDEO_DOWNLOAD_REMOVABLE_STATUSES
        conn = self._get_connection()
        try:
            hidden = self._hide_seeding_rows(conn) if keep_seeding else 0
            cur = conn.execute(
                "DELETE FROM video_downloads WHERE status IN (%s)"
                % ",".join("?" * len(statuses))
                + (" AND cleared_at IS NULL" if keep_seeding else ""), statuses)
            conn.commit()
            return cur.rowcount + hidden
        finally:
            conn.close()

    def forget_cleared_video_download(self, dl_id) -> bool:
        """drop a row Clear hid, once the seeding sweep is done with it"""
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_downloads WHERE id = ? AND cleared_at IS NOT NULL",
                               (int(dl_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # ── download history (permanent archive; survives the queue cleanup) ───────
    @staticmethod
    def _parse_resolution(*texts) -> str | None:
        """Best-effort resolution/codec sniff from a release/file name."""
        import re
        blob = " ".join(t for t in texts if t)
        for pat, label in ((r"\b2160p\b|\b4k\b|\buhd\b", "2160p"), (r"\b1080p\b", "1080p"),
                           (r"\b720p\b", "720p"), (r"\b480p\b", "480p")):
            if re.search(pat, blob, re.I):
                return label
        return None

    @staticmethod
    def _codec(*texts) -> str | None:
        import re
        blob = " ".join(t for t in texts if t)
        for pat, label in ((r"\b[xh]?265\b|\bhevc\b", "x265"), (r"\b[xh]?264\b|\bavc\b", "x264"),
                           (r"\bav1\b", "AV1"), (r"\bxvid\b", "XviD")):
            if re.search(pat, blob, re.I):
                return label
        return None

    def record_download_history(self, row: dict) -> int:
        """Snapshot a finished download (the merged final ``video_downloads`` record)
        into the permanent history. ``outcome`` is derived from its status. Idempotent
        per (download_id, outcome, dest_path) so a re-persist / restart never dupes.
        Returns the new history id, or 0 if it was a duplicate / not worth recording."""
        if not row:
            return 0
        status = row.get("status") or "completed"
        outcome = {"completed": "completed", "import_failed": "import_failed",
                   "failed": "failed", "cancelled": "cancelled"}.get(status, status)
        kind = row.get("kind") or "movie"
        media_type = "show" if kind == "show" else ("movie" if kind == "movie" else kind)
        # season/episode + (youtube) channel/upload-date live in the search_ctx JSON.
        sn = en = channel_id = published_at = None
        ctx = row.get("search_ctx")
        if ctx:
            try:
                ctx = json.loads(ctx) if isinstance(ctx, str) else (ctx or {})
                sn, en = ctx.get("season"), ctx.get("episode")
                channel_id, published_at = ctx.get("channel_id"), ctx.get("published_at")
            except (ValueError, TypeError):
                pass
        rel, fn = row.get("release_title"), row.get("filename")
        conn = self._get_connection()
        try:
            cur = conn.execute(
                """INSERT OR IGNORE INTO video_download_history
                       (download_id, kind, media_type, title, year, season_number, episode_number,
                        release_title, source, username, filename, dest_path, size_bytes,
                        quality_label, resolution, video_codec, media_id, media_source, poster_url,
                        outcome, error, grabbed_at, completed_at, channel_id, published_at,
                        profile_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (row.get("id"), kind, media_type, row.get("title"), row.get("year"), sn, en,
                 rel, row.get("source"), row.get("username"), fn, row.get("dest_path"),
                 int(row.get("size_bytes") or 0), row.get("quality_label"),
                 self._parse_resolution(rel, fn, row.get("quality_label")), self._codec(rel, fn),
                 row.get("media_id"), row.get("media_source"), row.get("poster_url"),
                 outcome, row.get("error"), row.get("created_at"),
                 row.get("completed_at"), channel_id, published_at,
                 int(row["profile_id"]) if row.get("profile_id") is not None else None))
            # Opportunistic LOG trim (the user-visible diary keeps a rolling year;
            # the YouTube ownership ledger is exempt and lives forever).
            conn.execute(
                f"DELETE FROM video_download_history WHERE NOT {self._YT_LEDGER} "
                "AND COALESCE(completed_at, grabbed_at) < datetime('now', '-365 days')")
            conn.commit()
            # an ignored insert has no id of its own: lastrowid is whatever the
            # connection inserted before
            return cur.lastrowid if cur.rowcount > 0 else 0
        except Exception:
            logger.exception("record_download_history failed for download %s", row.get("id"))
            conn.rollback()
            return 0
        finally:
            conn.close()

    def query_download_history(self, *, kind=None, search=None, outcome=None,
                               page=1, limit=40, profile_id=None) -> dict:
        """Paged history slice for the modal. ``kind`` ∈ movie|show (None=all);
        ``outcome`` filters by result; ``profile_id`` keeps only the grabs that
        profile started (a member's own). Newest first. {items, pagination}."""
        try:
            page = max(1, int(page or 1)); limit = max(1, min(200, int(limit or 40)))
        except (TypeError, ValueError):
            page, limit = 1, 40
        # Cleared ledger rows are hidden from the modal (the facts live on).
        where, args = ["cleared_at IS NULL"], []
        # Tabs classify by kind+source, not raw kind: episodes store kind='episode'
        # (not 'show'), and YouTube grabs carry source='youtube'. So 'TV' = anything
        # that isn't a movie or a YouTube grab; 'youtube' = source/kind youtube.
        _yt = "(COALESCE(source,'') = 'youtube' OR kind = 'youtube')"
        if kind == "movie":
            where.append("kind = 'movie' AND NOT " + _yt)
        elif kind in ("show", "tv"):
            where.append("kind <> 'movie' AND NOT " + _yt)
        elif kind == "youtube":
            where.append(_yt)
        if outcome:
            where.append("outcome = ?"); args.append(outcome)
        if profile_id is not None:
            where.append("profile_id = ?"); args.append(int(profile_id))
        s = (search or "").strip()
        if s:
            where.append("(title LIKE ? OR release_title LIKE ?) COLLATE NOCASE")
            args += ["%" + s + "%", "%" + s + "%"]
        wsql = " WHERE " + " AND ".join(where)
        conn = self._get_connection()
        try:
            total = conn.execute("SELECT COUNT(*) c FROM video_download_history" + wsql, args).fetchone()["c"]
            rows = conn.execute(
                "SELECT * FROM video_download_history" + wsql +
                " ORDER BY COALESCE(completed_at, created_at) DESC, id DESC LIMIT ? OFFSET ?",
                args + [limit, (page - 1) * limit]).fetchall()
            items = [dict(r) for r in rows]
        finally:
            conn.close()
        total_pages = max(1, (total + limit - 1) // limit)
        return {"items": items, "pagination": {
            "page": min(page, total_pages), "total_pages": total_pages, "total_count": total,
            "has_prev": page > 1, "has_next": page < total_pages}}

    def download_history_detail(self, history_id: int) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT * FROM video_download_history WHERE id=?", (int(history_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def download_history_counts(self, profile_id=None) -> dict:
        """{movie, show(=TV: episodes + show/season packs), youtube, total} of completed
        grabs (for the modal tabs/badge). Classifies by kind+source so episodes (kind=
        'episode') land under TV and YouTube (source='youtube') gets its own bucket —
        the old version counted only kind='movie'/'show', so TV + YouTube vanished."""
        conn = self._get_connection()
        try:
            _yt = "(COALESCE(source,'') = 'youtube' OR kind = 'youtube')"
            row = conn.execute(
                "SELECT "
                "SUM(CASE WHEN " + _yt + " THEN 1 ELSE 0 END) AS yt, "
                "SUM(CASE WHEN kind = 'movie' AND NOT " + _yt + " THEN 1 ELSE 0 END) AS mv, "
                "SUM(CASE WHEN kind <> 'movie' AND NOT " + _yt + " THEN 1 ELSE 0 END) AS tv, "
                "COUNT(*) AS total FROM video_download_history "
                "WHERE outcome='completed' AND cleared_at IS NULL"
                + ("" if profile_id is None else " AND profile_id = ?"),
                () if profile_id is None else (int(profile_id),)).fetchone()
            return {"movie": row["mv"] or 0, "show": row["tv"] or 0,
                    "youtube": row["yt"] or 0, "total": row["total"] or 0}
        finally:
            conn.close()

    # ── release blocklist (never re-grab a proven-bad release) ───────────────
    def add_video_blocklist(self, row: dict) -> int:
        """Block one exact release file. Idempotent on (username, filename).
        Returns the row id (existing or new), 0 on bad input."""
        username, filename = (row or {}).get("username"), (row or {}).get("filename")
        if not username or not filename:
            return 0
        conn = self._get_connection()
        try:
            conn.execute(
                """INSERT INTO video_blocklist
                       (kind, title, media_id, media_source, season_number, episode_number,
                        username, filename, release_title, reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(username, filename) DO UPDATE SET
                       reason=COALESCE(excluded.reason, video_blocklist.reason)""",
                (row.get("kind"), row.get("title"), row.get("media_id"),
                 row.get("media_source"), row.get("season_number"), row.get("episode_number"),
                 username, filename, row.get("release_title"), row.get("reason")))
            conn.commit()
            r = conn.execute("SELECT id FROM video_blocklist WHERE username=? AND filename=?",
                             (username, filename)).fetchone()
            return r["id"] if r else 0
        except sqlite3.Error:
            logger.exception("add_video_blocklist failed")
            return 0
        finally:
            conn.close()

    def recent_failed_release_count(self, *, media_source, media_id, season_number=None,
                                    episode_number=None, hours: int = 48,
                                    reason_prefix: str = "Download failed") -> int:
        """How many releases of one title (one episode) the monitor blocklisted
        because the download client failed them, in the last ``hours``. The
        next-release retry stops at a cap so a broken client can't blocklist
        every release there is."""
        conn = self._get_connection()
        try:
            return int(conn.execute(
                """SELECT COUNT(*) FROM video_blocklist
                    WHERE COALESCE(media_source,'') = COALESCE(?, '')
                      AND COALESCE(media_id,'') = COALESCE(?, '')
                      AND season_number IS ?
                      AND episode_number IS ?
                      AND reason LIKE ? || '%'
                      AND created_at >= datetime('now', ?)""",
                (media_source, None if media_id is None else str(media_id),
                 season_number, episode_number, reason_prefix,
                 "-%d hours" % int(hours))).fetchone()[0])
        finally:
            conn.close()

    def video_blocklist_pairs(self) -> set:
        """{(username, filename)} for per-release candidate filtering — cheap enough to
        read per search/retry pass (the table stays small). Excludes the source-wide
        ('' filename) sentinels — those are matched by ``blocked_usernames`` instead."""
        conn = self._get_connection()
        try:
            return {(r["username"], r["filename"]) for r in conn.execute(
                "SELECT username, filename FROM video_blocklist WHERE COALESCE(filename,'') <> ''")}
        finally:
            conn.close()

    def refused_release_pairs(self, media_id, season_number=None, episode_number=None) -> set:
        """{(username, filename)} this one title (one episode) already downloaded
        and refused at import: wrong title, not an upgrade. Such a file is fine
        in general, so it is not blocklisted, but grabbing it again for the same
        title ends the same way; the wishlist re-grabbed one file 100 times."""
        if media_id is None or str(media_id) == "":
            return set()
        conn = self._get_connection()
        try:
            return {(r["username"], r["filename"]) for r in conn.execute(
                """SELECT DISTINCT username, filename FROM video_download_history
                    WHERE outcome = 'import_failed' AND COALESCE(filename,'') <> ''
                      AND media_id = ? AND season_number IS ? AND episode_number IS ?""",
                (str(media_id), season_number, episode_number))}
        finally:
            conn.close()

    def block_video_source(self, username, reason=None) -> int:
        """Block a whole uploader/peer: every release from this username is skipped by
        future searches (a SOURCE-wide block, stored with the '' filename sentinel so it
        dedupes on (username,'')). Returns the row id, 0 on an empty username."""
        username = (username or "").strip()
        if not username:
            return 0
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO video_blocklist (username, filename, reason) VALUES (?, '', ?) "
                "ON CONFLICT(username, filename) DO UPDATE SET "
                "reason=COALESCE(excluded.reason, video_blocklist.reason)",
                (username, reason or "Uploader blocked"))
            conn.commit()
            r = conn.execute("SELECT id FROM video_blocklist WHERE username=? AND filename=''",
                             (username,)).fetchone()
            return r["id"] if r else 0
        except sqlite3.Error:
            logger.exception("block_video_source failed")
            return 0
        finally:
            conn.close()

    def blocked_usernames(self) -> set:
        """Uploaders blocked source-wide (the '' filename sentinel) — every release from
        them is filtered out of search, on top of the per-release (username,filename)
        blocks. Read per search pass alongside ``video_blocklist_pairs``."""
        conn = self._get_connection()
        try:
            return {r["username"] for r in conn.execute(
                "SELECT username FROM video_blocklist WHERE COALESCE(filename,'') = '' AND username IS NOT NULL")}
        finally:
            conn.close()

    def list_video_blocklist(self) -> list:
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_blocklist ORDER BY created_at DESC, id DESC")]
        finally:
            conn.close()

    def remove_video_blocklist(self, row_id) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_blocklist WHERE id=?", (int(row_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            return False
        finally:
            conn.close()

    def clear_video_blocklist(self) -> int:
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_blocklist")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def delete_download_history(self, history_id) -> bool:
        """Forget one history grab — so the scans stop deduping against it and re-grab it
        (the 'Re-download' action after you've deleted the file). Returns True if removed."""
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_download_history WHERE id=?", (int(history_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            return False
        finally:
            conn.close()

    # The YouTube OWNERSHIP LEDGER: completed grabs (incl. retention-pruned ones).
    # Scan dedup, retention, the Channels tab, the downloaded badges and the
    # ghost-cleanup repair job all depend on these rows never disappearing.
    # Dedup reads the whole ledger; UI truth (badges/counts) excludes pruned rows.
    _YT_LEDGER = "(source='youtube' AND outcome='completed')"

    def clear_download_history(self, kind=None) -> int:
        """The user-facing 'clear': the LOG deletes, the LEDGER only hides.
        YouTube completed rows are stamped ``cleared_at`` — they leave the
        History modal but keep every ownership fact (the user can clear all
        they want; the real history survives). Everything else — failures,
        cancellations, movie/TV rows (re-derivable from the server scan) —
        truly deletes. The per-row delete_download_history stays a REAL forget:
        that's the deliberate 'Re-download' action. Returns rows affected."""
        conn = self._get_connection()
        try:
            kf, args = ("", []) if kind not in ("movie", "show", "youtube") else \
                (" AND kind=?", [kind])
            hid = conn.execute(
                f"UPDATE video_download_history SET cleared_at=datetime('now') "
                f"WHERE {self._YT_LEDGER} AND cleared_at IS NULL{kf}", args).rowcount
            gone = conn.execute(
                f"DELETE FROM video_download_history WHERE NOT {self._YT_LEDGER}{kf}",
                args).rowcount
            conn.commit()
            return hid + gone
        finally:
            conn.close()

    def latest_completed_download(self, media_type: str = "all") -> dict | None:
        """The most recently completed grab of a type — the probe target for the smart
        post-download scan. ``media_type`` ∈ movie|show|all."""
        where, args = ["outcome = 'completed'"], []
        # a single episode's grab is kind 'episode' (only a season pack is
        # 'show'): matching 'show' alone probed the newest season pack, weeks
        # old and long on the server, so every tv rescan after episode grabs
        # was skipped and the episodes stayed missing (c5pie)
        kinds = {"movie": ("movie",), "show": ("show", "episode")}.get(media_type)
        if kinds:
            where.append("kind IN (%s)" % ",".join("?" * len(kinds))); args.extend(kinds)
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM video_download_history WHERE " + " AND ".join(where) +
                " ORDER BY COALESCE(completed_at, created_at) DESC, id DESC LIMIT 1", args).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # ── library mapping (which server library is Movies / TV) ─────────────────
    def get_library_selection(self, server: str) -> dict:
        """The picked libraries for ``server``. ``movies`` / ``tv`` are the main
        picks (one title each, None = never picked, '' = picked none).
        ``movies_more`` / ``tv_more`` list further movie / TV libraries to scan
        as well, and ``anime`` the TV libraries whose shows are anime (all
        lists of titles)."""
        return {
            "movies": self.get_setting(server + ".movies_library"),
            "movies_more": self._json_title_list(self.get_setting(server + ".movies_libraries_more")),
            "tv": self.get_setting(server + ".tv_library"),
            "tv_more": self._json_title_list(self.get_setting(server + ".tv_libraries_more")),
            "anime": self.anime_libraries(server),
            # home video libraries: scanned into home_videos, never into movies
            "home_more": self._json_title_list(self.get_setting(server + ".home_libraries")),
        }

    def set_library_selection(self, server: str, movies, tv, tv_more=None, anime=None,
                              movies_more=None, home_more=None) -> None:
        """Save the picks. ``movies_more`` / ``tv_more`` / ``anime`` are left as
        they are when not passed (None), so an older caller saving just movies +
        tv keeps them."""
        self.set_setting(server + ".movies_library", movies or "")
        self.set_setting(server + ".tv_library", tv or "")
        if movies_more is not None:
            clean = self._json_title_list(
                json.dumps(list(movies_more) if isinstance(movies_more, (list, tuple)) else []))
            main = str(movies or "").strip()
            self.set_setting(server + ".movies_libraries_more", json.dumps([t for t in clean if t != main]))
        if tv_more is not None:
            clean = self._json_title_list(json.dumps(list(tv_more) if isinstance(tv_more, (list, tuple)) else []))
            main = str(tv or "").strip()
            self.set_setting(server + ".tv_libraries_more", json.dumps([t for t in clean if t != main]))
        if anime is not None:
            clean = self._json_title_list(json.dumps(list(anime) if isinstance(anime, (list, tuple)) else []))
            self.set_setting(server + ".anime_libraries", json.dumps(clean))
        if home_more is not None:
            self.set_home_libraries(server, home_more)

    def set_home_libraries(self, server: str, titles) -> None:
        """the server's home video libraries to scan (core/video/home_videos.py),
        alone: the movie and TV picks stay as they are"""
        clean = self._json_title_list(json.dumps(list(titles) if isinstance(titles, (list, tuple)) else []))
        self.set_setting(server + ".home_libraries", json.dumps(clean))

    # ── dashboard ─────────────────────────────────────────────────────────────
    def enrichment_coverage(self) -> dict:
        """How much of the library is matched + detail-enriched against TMDB / TVDB — powers
        the dashboard Studio cards' coverage bars (Overlay + Collection Studio need this
        metadata: posters, ratings, logos, studios/networks). ``tmdb_enriched`` = full detail
        pulled (``details_synced``); ``*_matched`` = an external id resolved. Purely read-only."""
        conn = self._get_connection()
        try:
            def n(sql):
                r = conn.execute(sql).fetchone()
                return int(r[0]) if r and r[0] is not None else 0
            return {
                "movies": {
                    "total": n("SELECT COUNT(*) FROM movies"),
                    "tmdb_matched": n("SELECT COUNT(*) FROM movies WHERE tmdb_id IS NOT NULL"),
                    "tmdb_enriched": n("SELECT COUNT(*) FROM movies WHERE details_synced=1"),
                },
                "shows": {
                    "total": n("SELECT COUNT(*) FROM shows"),
                    "tmdb_matched": n("SELECT COUNT(*) FROM shows WHERE tmdb_id IS NOT NULL"),
                    "tmdb_enriched": n("SELECT COUNT(*) FROM shows WHERE details_synced=1"),
                    "tvdb_matched": n("SELECT COUNT(*) FROM shows WHERE tvdb_id IS NOT NULL"),
                },
            }
        except sqlite3.Error:
            logger.exception("enrichment_coverage failed")
            return {"movies": {}, "shows": {}}
        finally:
            conn.close()

    def recently_added(self, server_source=None, limit=12) -> list:
        """Newest movies + shows for the dashboard's Recently Added row. A SHOW ranks by its
        NEWEST EPISODE's add-date (so a show with a freshly-added episode surfaces — matching
        Plex's own Recently Added), falling back to the show's own add-date. Movies rank by
        their add-date. [{kind, id, title, year, added_at, anime}], newest first; ``anime``
        is true for a show on the anime side while an anime library is usable."""
        limit = max(1, min(50, int(limit)))
        m_where = "server_id IS NOT NULL AND server_id <> '' AND added_at IS NOT NULL"
        s_where = "s.server_id IS NOT NULL AND s.server_id <> ''"
        if server_source:
            m_where += " AND server_source = ?"
            s_where += " AND s.server_source = ?"
        p = ([server_source] if server_source else [])
        conn = self._get_connection()
        try:
            # each half takes its own newest `limit` first. one ORDER BY over
            # the union read every movie row (wide ones) before it could sort,
            # this way movies walk idx_movies_server_added and stop
            # anime is worked out for the rows shown, not for every show
            rows = conn.execute(
                "SELECT kind, id, title, year, added_at, "
                f"(kind = 'show' AND {anime_side_sql('r')}) AS anime FROM ("
                "  SELECT * FROM ("
                f"    SELECT 'movie' AS kind, id, title, year, added_at FROM movies WHERE {m_where}"
                "    ORDER BY added_at DESC, id DESC LIMIT ?)"
                "   UNION ALL "
                # a show's newest episode is one seek on idx_episodes_show_added.
                # the old GROUP BY over a join walked every episode (~1s at 105k)
                "  SELECT * FROM ("
                "    SELECT kind, id, title, year, added_at FROM ("
                "      SELECT 'show' AS kind, s.id AS id, s.title AS title, s.year AS year, "
                "             COALESCE((SELECT MAX(e.added_at) FROM episodes e WHERE e.show_id = s.id), "
                "                      s.added_at) AS added_at "
                f"      FROM shows s WHERE {s_where}"
                "    ) WHERE added_at IS NOT NULL ORDER BY added_at DESC, id DESC LIMIT ?)"
                ") r ORDER BY added_at DESC, id DESC LIMIT ?",
                p + [limit] + p + [limit] + [limit]).fetchall()
            return [dict(r, anime=bool(r["anime"])) for r in rows]
        except sqlite3.Error:
            logger.exception("recently_added query failed")
            return []
        finally:
            conn.close()

    # What counts as "still watching". Both ends matter:
    #   · past the tail credits and it is FINISHED, not in progress. Plex and
    #     Netflix both retire a title around here; without it the row fills with
    #     things you completed and never clears.
    #   · a few seconds in is an accident - a wrong click, a preview - and a row
    #     that remembers those is a row you stop trusting.
    CONTINUE_DONE_RATIO = 0.92
    CONTINUE_START_RATIO = 0.02
    CONTINUE_MIN_START_MS = 30_000

    @staticmethod
    def _resumable(offset_ms, runtime_minutes) -> bool:
        """Is this a real resume point rather than a finished title or a misclick?"""
        try:
            off = int(offset_ms or 0)
        except (TypeError, ValueError):
            return False
        if off <= 0:
            return False
        try:
            total = int(runtime_minutes or 0) * 60_000
        except (TypeError, ValueError):
            total = 0
        if total <= 0:
            # No runtime known (common on a thin scan). Trust the offset, but
            # still discard the accidental few seconds.
            return off >= VideoDatabase.CONTINUE_MIN_START_MS
        if off >= total * VideoDatabase.CONTINUE_DONE_RATIO:
            return False
        return off >= min(VideoDatabase.CONTINUE_MIN_START_MS,
                          total * VideoDatabase.CONTINUE_START_RATIO)

    def continue_watching(self, server_source=None, limit=20, watcher=None) -> list:
        """What you are part-way through, newest first — the dashboard's resume row.

        Two things belong here and they are not the same:

          IN PROGRESS  a movie or episode with a real resume point.
          UP NEXT      a show whose last episode you FINISHED, offering the next
                       one you own. Plex calls this On Deck. Without it the row
                       empties the moment you finish an episode, which is exactly
                       the moment you want the next one.

        ONE ROW PER SHOW. A binge would otherwise push everything else off the
        rail with eight episodes of the same thing, and the answer to "where was
        I" is a single card.

        Only OWNED rows (``has_file``): you cannot resume what you do not have.

        ``watcher``: whose watch state to read (None = the shared columns, a
        profile id = that profile's own rows, see _watch_cols).
        """
        limit = max(1, min(50, int(limit)))
        join_m, _pc_m, lv_m, vo_m = _watch_cols("m", "movie", watcher)
        join_e, _pc_e, lv_e, _vo_e = _watch_cols("e", "episode", watcher)
        conn = self._get_connection()
        try:
            conn.row_factory = sqlite3.Row
            scope_m = " AND m.server_source = ?" if server_source else ""
            scope_s = " AND s.server_source = ?" if server_source else ""
            args_m = (server_source,) if server_source else ()
            args_s = (server_source,) if server_source else ()

            out = []

            from database.packed_rows import packed_rows
            from core.player.card_art import episode_art, movie_art

            def named(sql, args, names):
                """rows as dicts, read as one json row (#2816)"""
                return [dict(zip(names, r, strict=True)) for r in packed_rows(conn, sql, args)]

            # ── movies in progress ───────────────────────────────────────────
            for r in named(f"""
                SELECT m.id, m.title, m.year, m.poster_url, m.backdrop_url,
                       m.runtime_minutes, {vo_m} AS view_offset_ms,
                       {lv_m} AS last_viewed_at, m.tmdb_id
                FROM movies m{join_m}
                WHERE m.has_file = 1 AND COALESCE({vo_m}, 0) > 0
                      AND {lv_m} IS NOT NULL{scope_m}
                ORDER BY {lv_m} DESC LIMIT 200
            """, args_m, ("id", "title", "year", "poster_url", "backdrop_url", "runtime_minutes",
                          "view_offset_ms", "last_viewed_at", "tmdb_id")):
                if not self._resumable(r["view_offset_ms"], r["runtime_minutes"]):
                    continue
                out.append({
                    "kind": "movie", "reason": "in_progress",
                    "id": r["id"], "tmdb_id": r["tmdb_id"],
                    "title": r["title"], "subtitle": str(r["year"] or ""),
                    # The PROXY path, never the stored one. A TMDB url is
                    # absolute and loads anywhere; a Plex/Jellyfin path is
                    # relative to a server the browser cannot reach, so half the
                    # rail came up blank depending on which had been enriched.
                    "image_url": _art_url("movie", r["id"], "backdrop"
                                          if r["backdrop_url"] else "poster"
                                          if r["poster_url"] else None),
                    # by card shape (#2819): a wide card takes landscape_url,
                    # a tall one poster_url
                    **movie_art(r["id"], r["backdrop_url"], r["poster_url"]),
                    "runtime_minutes": r["runtime_minutes"],
                    "view_offset_ms": r["view_offset_ms"],
                    "last_viewed_at": r["last_viewed_at"],
                })

            # ── shows ────────────────────────────────────────────────────────
            # The episode itself comes from show_next_up, which is ALREADY the
            # app's definition of "next up" - the detail page's Play CTA reads
            # it. Writing a second one here is how the two would start
            # disagreeing about what you are meant to watch, and it would have
            # missed what that one gets right: specials sort last, so a season 0
            # extra never jumps the queue.
            #
            # A show only appears at all once you have STARTED it: show_next_up
            # returns None when nothing has been watched, which is what keeps
            # this a resume rail rather than a list of everything you own.
            started_shows = named(f"""
                SELECT s.id, s.title, s.poster_url, s.backdrop_url, s.tmdb_id,
                       MAX({lv_e}) AS seen_at
                FROM shows s JOIN episodes e ON e.show_id = s.id{join_e}
                WHERE {lv_e} IS NOT NULL{scope_s}
                GROUP BY s.id
                ORDER BY seen_at DESC LIMIT 100
            """, args_s, ("id", "title", "poster_url", "backdrop_url", "tmdb_id", "seen_at"))
            # every show's next episode from one read (#2816: a connection
            # and a query a show took continue-watching to 44 s under load)
            next_ups = self._next_ups(conn, [r["id"] for r in started_shows], watcher=watcher)
            for r in started_shows:
                nxt = next_ups.get(r["id"])
                if not nxt:
                    continue        # caught up, or nothing owned: no card
                ep = {"id": nxt["episode_id"], "still_url": nxt.get("still_url")}
                resume = bool(nxt.get("resume"))
                if resume and not self._resumable(nxt.get("view_offset_ms"),
                                                  nxt.get("runtime_minutes")):
                    # started, but only by a few seconds - a misclick, not a
                    # resume point. Fall through to offering it fresh.
                    resume = False
                # An episode's own still is the picture you recognise; the
                # show's backdrop is next best, its poster the last resort.
                image = (_art_url("episode", ep["id"], "poster")
                         if ep and ep["still_url"]
                         else _art_url("show", r["id"], "backdrop") if r["backdrop_url"]
                         else _art_url("show", r["id"], "poster") if r["poster_url"]
                         else "")
                out.append({
                    "kind": "show", "show_id": r["id"], "tmdb_id": r["tmdb_id"],
                    "id": (ep["id"] if ep else None),
                    "reason": "in_progress" if resume else "up_next",
                    "title": r["title"],
                    "subtitle": "S%d E%d · %s" % (nxt["season_number"],
                                                  nxt["episode_number"],
                                                  nxt["title"] or ""),
                    "season_number": nxt["season_number"],
                    "episode_number": nxt["episode_number"],
                    "runtime_minutes": nxt.get("runtime_minutes"),
                    "view_offset_ms": nxt.get("view_offset_ms") if resume else 0,
                    "image_url": image,
                    **episode_art(ep["id"], r["id"], None, ep["still_url"],
                                  r["backdrop_url"], False, r["poster_url"]),
                    "last_viewed_at": r["seen_at"],
                })
        except sqlite3.Error:
            logger.exception("continue_watching failed")
            return []
        finally:
            conn.close()

        out.sort(key=lambda x: str(x.get("last_viewed_at") or ""), reverse=True)
        return out[:limit]

    # library size per server, for the dashboard. summing every media file is
    # ~1.6s on a 114k-file library and the total only moves when a scan runs
    _SIZE_TTL = 600.0
    _size_cache: dict = {}

    def _library_size(self, conn, server_source, size_sql, sv) -> int:
        key = (str(self.database_path), server_source)
        hit = VideoDatabase._size_cache.get(key)
        if hit and time.monotonic() - hit[0] < VideoDatabase._SIZE_TTL:
            return hit[1]
        size = conn.execute(size_sql, (sv + sv) if server_source else ()).fetchone()[0]
        VideoDatabase._size_cache[key] = (time.monotonic(), size)
        return size

    def _show_counts(self, conn, server_source=None) -> dict:
        """{shows, episodes} scoped to the server, and while an anime library
        is usable {shows, episodes, anime, anime_episodes} with anime counted
        apart (anime_side_sql). An episode counts when it has a file: tmdb
        backfill adds the ones you don't have."""
        sw = " WHERE s.server_source=?" if server_source else ""
        sv = (server_source,) if server_source else ()
        try:
            on = bool(conn.execute("SELECT " + ANIME_SIDE_ON_SQL).fetchone()[0])
        except sqlite3.Error:
            on = False
        side = anime_side_sql("s", gated=False) if on else "0"
        row = conn.execute(
            f"WITH t AS MATERIALIZED (SELECT s.id, {side} AS anime FROM shows s{sw}) "
            "SELECT COALESCE(SUM(t.anime = 0), 0), COALESCE(SUM(t.anime = 1), 0), "
            "(SELECT COUNT(*) FROM episodes e JOIN t ON t.id = e.show_id "
            " WHERE e.has_file = 1 AND t.anime = 0), "
            "(SELECT COUNT(*) FROM episodes e JOIN t ON t.id = e.show_id "
            " WHERE e.has_file = 1 AND t.anime = 1) FROM t", sv).fetchone()
        out = {"shows": int(row[0] or 0), "episodes": int(row[2] or 0)}
        if on:
            out.update(anime=int(row[1] or 0), anime_episodes=int(row[3] or 0))
        return out

    def dashboard_stats(self, server_source=None) -> dict:
        """Live counts for the video dashboard, straight from video.db. Library
        counts are scoped to the active video server (``server_source``) so Plex
        and Jellyfin never commingle.

        Shape is stable so the frontend can map it directly; with an empty
        database every number is a real 0 (not a stub). While an anime
        library is usable, ``library`` counts anime apart (``anime``,
        ``anime_episodes``) and ``shows`` / ``episodes`` leave it out.
        """
        # server_source given → scope to that server; None → all servers.
        mw = " WHERE server_source=?" if server_source else ""
        sv = (server_source,) if server_source else ()
        size_sql = ("SELECT COALESCE(SUM(size_bytes), 0) FROM media_files mf "
                    "WHERE mf.movie_id IN (SELECT id FROM movies WHERE server_source=?) "
                    "OR mf.episode_id IN (SELECT e.id FROM episodes e JOIN shows s ON s.id=e.show_id "
                    "WHERE s.server_source=?)") if server_source else \
                   "SELECT COALESCE(SUM(size_bytes), 0) FROM media_files"
        from core.video.stats import ACTIVE_STATUSES
        conn = self._get_connection()
        try:
            def scalar(sql: str, params=()):
                return conn.execute(sql, params).fetchone()[0]

            library = {
                "movies": scalar("SELECT COUNT(*) FROM movies" + mw, sv),
                **self._show_counts(conn, server_source),
                "size_bytes": self._library_size(conn, server_source, size_sql, sv),
            }
            return {
                "library": library,
                # video_downloads is the live queue. the old downloads table is
                # never written, so reading it kept these tiles at 0
                "downloads": {
                    "active": scalar(
                        "SELECT COUNT(*) FROM video_downloads WHERE status IN ("
                        + ",".join("?" * len(ACTIVE_STATUSES)) + ")", ACTIVE_STATUSES),
                    "finished": scalar("SELECT COUNT(*) FROM video_downloads WHERE status = 'completed' "
                                       "AND cleared_at IS NULL"),
                    "speed_bps": scalar(
                        "SELECT COALESCE(SUM(speed_bps), 0) FROM video_downloads "
                        "WHERE status = 'downloading'"),
                },
                # Curated watchlist (explicit follows + actively-airing library
                # shows), NOT the old monitored-based v_watchlist view.
                "watchlist": self.watchlist_counts(server_source=server_source)["total"],
                # Curated wishlist (movies + wanted episodes), NOT the old
                # v_wishlist view that auto-listed every missing item.
                "wishlist": self.wishlist_counts()["total"],
            }
        finally:
            conn.close()

    # ── scan upserts (server is the source of truth) ──────────────────────────
    # The scanner passes normalized, server-agnostic dicts (a Plex/Jellyfin
    # adapter produces them) so this layer never touches a media-server SDK.
    @staticmethod
    def _set_media_file(conn, owner_col: str, owner_id: int, files) -> None:
        """Replace the media_files row(s) for one owner — EVERY version the
        server reported (multiple copies/editions each get a row). Accepts a
        single file dict (legacy callers) or a list. owner_col is internal
        ('movie_id'|'episode_id'|'video_id'), never user input.

        a file the server still reports at the same path keeps its row id and
        the date it was added. the rows are rewritten, but a page that holds
        a file's id (its menu, an open preview, an undo) still points at that
        file after a scan or a refresh of the title."""
        was = conn.execute(
            f"SELECT id, relative_path, added_at, size_bytes, "
            f"bit_depth, pix_fmt, interlaced, video_bitrate_kbps "
            f"FROM media_files WHERE {owner_col} = ?",
            (owner_id,)).fetchall()
        kept = {r[1]: (r[0], r[2], r[3], (r[4], r[5], r[6], r[7])) for r in was}
        # a file renamed in place is the same file: a row whose path is gone
        # hands its id, add date, and probed facts to the new path of the same
        # size, when that is the only candidate either way
        if files:
            flist = [files] if isinstance(files, dict) else [f for f in files if f]
            new_paths = {(f.get("relative_path") or f.get("path") or "") for f in flist}
            gone = [r for r in was if r[1] not in new_paths]
            fresh = [f for f in flist if (f.get("relative_path") or f.get("path") or "") not in kept]
            for f in fresh:
                same = [r for r in gone if r[3] and r[3] == f.get("size_bytes")]
                twins = [x for x in fresh if x.get("size_bytes") == f.get("size_bytes")]
                if len(same) == 1 and len(twins) == 1:
                    r0 = same[0]
                    kept[f.get("relative_path") or f.get("path") or ""] = (
                        r0[0], r0[2], r0[3], (r0[4], r0[5], r0[6], r0[7]),
                    )
                    gone.remove(r0)
        # a new file is numbered past every row there was, so it never takes
        # the id of a file this same rewrite just dropped
        next_id = (conn.execute("SELECT MAX(id) FROM media_files").fetchone()[0] or 0) + 1
        conn.execute(f"DELETE FROM media_files WHERE {owner_col} = ?", (owner_id,))
        if not files:
            return
        if isinstance(files, dict):
            files = [files]
        from core.video.mediainfo import canonical_aspect, format_languages
        for file in files:
            if not file:
                continue
            path = file.get("relative_path") or file.get("path") or ""
            audio_langs = format_languages(file.get("audio_languages"))
            sub_langs = format_languages(file.get("subtitle_languages"))
            channels = file.get("audio_channels")
            # what soulsync probed off this file, if it has: the languages
            # when the server sent no stream data (plex's listing never does),
            # and any fact the source didn't state (a folder scan reads only
            # the file's name). what the source did say is never replaced
            probed = VideoDatabase._file_probe(conn, path, file.get("size_bytes"))
            if probed:
                if audio_langs is None:
                    audio_langs = probed["audio_languages"]
                    sub_langs = probed["subtitle_languages"] if sub_langs is None else sub_langs
                channels = channels or probed["audio_channels"]
                file = dict(file)
                for k in ("resolution", "video_codec", "audio_codec", "dynamic_range",
                          "runtime_seconds", "aspect"):
                    if not file.get(k) and probed.get(k):
                        file[k] = probed[k]
                if not file.get("atmos") and probed.get("atmos"):
                    file["atmos"] = True
            # two copies reported at one path would both claim the id: the first keeps it
            old_id, old_added, old_size, old_facts = kept.pop(path, (None, None, None, (None, None, None, None)))
            if old_id is None:
                old_id, next_id = next_id, next_id + 1
            # carry over persisted transcoder facts across library syncs when
            # the file size hasn't changed; a replaced file resets to NULL (§8)
            same_file = (old_size is not None and file.get("size_bytes") is not None
                         and int(old_size) == int(file.get("size_bytes")))
            f_bd, f_pf, f_il, f_br = old_facts if same_file else (None, None, None, None)
            bit_depth = file.get("bit_depth") if file.get("bit_depth") is not None else f_bd
            pix_fmt = file.get("pix_fmt") if file.get("pix_fmt") is not None else f_pf
            interlaced = file.get("interlaced") if file.get("interlaced") is not None else f_il
            v_kbps = file.get("video_bitrate_kbps") if file.get("video_bitrate_kbps") is not None else f_br
            conn.execute(
                f"INSERT INTO media_files (id, added_at, {owner_col}, relative_path, size_bytes, resolution, "
                "video_codec, audio_codec, release_source, quality, runtime_seconds, aspect, "
                "audio_channels, dynamic_range, atmos, audio_languages, subtitle_languages, edition, "
                "bit_depth, pix_fmt, interlaced, video_bitrate_kbps) "
                "VALUES (?, COALESCE(?, CURRENT_TIMESTAMP), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (old_id, old_added, owner_id, path,
                 file.get("size_bytes"), file.get("resolution"), file.get("video_codec"),
                 file.get("audio_codec"), file.get("release_source"), file.get("quality"),
                 file.get("runtime_seconds"), canonical_aspect(file.get("aspect")),
                 channels, file.get("dynamic_range"),
                 1 if file.get("atmos") else 0, audio_langs, sub_langs,
                 (str(file.get("edition")).strip() or None) if file.get("edition") else None,
                 bit_depth, pix_fmt, interlaced, v_kbps),
            )

    @staticmethod
    def _file_name(path) -> str:
        """the last path component, whichever separator the server used"""
        return re.split(r"[\\/]", str(path or ""))[-1]

    @staticmethod
    def _show_files(item: dict) -> list:
        """every episode file a scanned show lists"""
        return [f for se in item.get("seasons") or [] for ep in se.get("episodes") or []
                for f in ep.get("files") or ([ep["file"]] if ep.get("file") else []) if isinstance(f, dict)]

    @staticmethod
    def _folder_name(path) -> str:
        """the folder a file sits in, by name, whichever separator"""
        parts = [p for p in re.split(r"[\\/]", str(path or "")) if p]
        return parts[-2].casefold() if len(parts) > 1 else ""

    @staticmethod
    def _file_probe(conn, path, size_bytes):
        """the probe recorded for this file (by name + size), or None"""
        name = VideoDatabase._file_name(path)
        if not name or not size_bytes:
            return None
        try:
            row = conn.execute(
                "SELECT audio_languages, subtitle_languages, audio_channels, resolution, "
                "video_codec, audio_codec, dynamic_range, atmos, runtime_seconds, aspect "
                "FROM video_file_probes WHERE file_name=? AND size_bytes=?",
                (name, int(size_bytes))).fetchone()
        except (sqlite3.Error, ValueError, TypeError):
            return None
        if not row:
            return None
        return {"audio_languages": row[0], "subtitle_languages": row[1],
                "audio_channels": row[2], "resolution": row[3], "video_codec": row[4],
                "audio_codec": row[5], "dynamic_range": row[6], "atmos": bool(row[7]),
                "runtime_seconds": row[8], "aspect": row[9]}

    def record_file_probe(self, path, size_bytes, info) -> bool:
        """keep what ffprobe read off a file (its languages and channels, and
        its real resolution, codecs, HDR and runtime), and fill it into the
        library rows for that file now. a fact a row already has (the media
        server's, or the file name's) is never replaced. never raises."""
        name = self._file_name(path)
        if not name or not size_bytes or not isinstance(info, dict):
            return False
        from core.video.mediainfo import format_languages
        audio = format_languages(info.get("audio_languages") or [])
        subs = format_languages(info.get("subtitle_languages") or [])
        channels = info.get("audio_channels") or None
        try:
            runtime = int(float(info["duration_sec"])) if info.get("duration_sec") else None
        except (TypeError, ValueError):
            runtime = None
        facts = (info.get("resolution") or None, info.get("video_codec") or None,
                 info.get("audio_codec") or None, info.get("dynamic_range") or None,
                 1 if info.get("atmos") else 0, runtime, info.get("aspect") or None)
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO video_file_probes (file_name, size_bytes, audio_languages, "
                "subtitle_languages, audio_channels, resolution, video_codec, audio_codec, "
                "dynamic_range, atmos, runtime_seconds, aspect, facts, probed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, CURRENT_TIMESTAMP) "
                "ON CONFLICT(file_name, size_bytes) DO UPDATE SET "
                "audio_languages=excluded.audio_languages, "
                "subtitle_languages=excluded.subtitle_languages, "
                "audio_channels=COALESCE(excluded.audio_channels, video_file_probes.audio_channels), "
                "resolution=excluded.resolution, video_codec=excluded.video_codec, "
                "audio_codec=excluded.audio_codec, dynamic_range=excluded.dynamic_range, "
                "atmos=excluded.atmos, runtime_seconds=excluded.runtime_seconds, "
                "aspect=excluded.aspect, facts=1, probed_at=CURRENT_TIMESTAMP",
                (name, int(size_bytes), audio, subs, channels, *facts))
            # the library rows for this file, on whatever path the server sees it
            for row in conn.execute(
                    "SELECT id, relative_path FROM media_files WHERE size_bytes=?",
                    (int(size_bytes),)).fetchall():
                if self._file_name(row[1]) == name:
                    conn.execute(
                        "UPDATE media_files SET audio_languages=?, subtitle_languages=?, "
                        "audio_channels=COALESCE(audio_channels, ?), "
                        "resolution=COALESCE(NULLIF(resolution, ''), ?), "
                        "video_codec=COALESCE(NULLIF(video_codec, ''), ?), "
                        "audio_codec=COALESCE(NULLIF(audio_codec, ''), ?), "
                        "dynamic_range=COALESCE(NULLIF(dynamic_range, ''), ?), "
                        "atmos=CASE WHEN COALESCE(atmos, 0)=1 THEN 1 ELSE ? END, "
                        "runtime_seconds=COALESCE(runtime_seconds, ?), "
                        "aspect=COALESCE(NULLIF(aspect, ''), ?) WHERE id=?",
                        (audio, subs, channels, *facts, row[0]))
            conn.commit()
            return True
        except (sqlite3.Error, ValueError, TypeError) as e:
            logger.debug("record_file_probe failed for %s: %s", name, e)
            return False
        finally:
            conn.close()

    @staticmethod
    def _parse_locked(raw) -> set:
        """Parse a stored ``locked_fields`` JSON list (None/garbage → empty)."""
        if not raw:
            return set()
        try:
            v = json.loads(raw)
            return {str(f) for f in v} if isinstance(v, list) else set()
        except (ValueError, TypeError):
            return set()

    @classmethod
    def _locked_fields_set(cls, conn, table: str, item_id: int) -> set:
        """The user-locked field names for one movies/shows row (empty when none)."""
        row = conn.execute(f"SELECT locked_fields FROM {table} WHERE id=?", (item_id,)).fetchone()
        return cls._parse_locked(row["locked_fields"]) if row else set()

    @staticmethod
    def _set_genres(conn, link_table: str, owner_col: str, owner_id: int, names) -> None:
        """Replace the genre links for one owner (normalised; dedup names in the
        shared genres table). owner_col/link_table are internal, never user input."""
        conn.execute(f"DELETE FROM {link_table} WHERE {owner_col}=?", (owner_id,))
        for raw in (names or []):
            name = (raw or "").strip()
            if not name:
                continue
            conn.execute("INSERT OR IGNORE INTO genres (name) VALUES (?)", (name,))
            gid = conn.execute("SELECT id FROM genres WHERE name=? COLLATE NOCASE", (name,)).fetchone()["id"]
            conn.execute(f"INSERT OR IGNORE INTO {link_table} ({owner_col}, genre_id) VALUES (?, ?)",
                         (owner_id, gid))

    @staticmethod
    def _set_named_links(conn, link_table: str, owner_col: str, ref_table: str, ref_fk: str,
                         owner_id: int, names) -> None:
        """Replace the studios/networks links for one owner (normalised; dedup names in
        the shared ref table). Same shape as _set_genres, generalised for the multi-valued
        studio/network facets. Table/column names are internal, never user input."""
        conn.execute(f"DELETE FROM {link_table} WHERE {owner_col}=?", (owner_id,))
        seen = set()
        for raw in (names or []):
            name = (raw or "").strip()
            if not name or name.casefold() in seen:
                continue
            seen.add(name.casefold())
            conn.execute(f"INSERT OR IGNORE INTO {ref_table} (name) VALUES (?)", (name,))
            rid = conn.execute(f"SELECT id FROM {ref_table} WHERE name=? COLLATE NOCASE", (name,)).fetchone()["id"]
            conn.execute(f"INSERT OR IGNORE INTO {link_table} ({owner_col}, {ref_fk}) VALUES (?, ?)",
                         (owner_id, rid))

    # the main and 4K folders as library rows (#2029): kind, builtin, name;
    # the anime folder and its 4K sibling are TV libraries too
    _BUILTIN_LIBRARIES = (("movie", "main", "Movies", 0), ("movie", "4k", "Movies 4K", 1),
                          ("show", "main", "TV", 0), ("show", "4k", "TV 4K", 1),
                          ("show", "anime", "Anime", 2), ("show", "anime4k", "Anime 4K", 3))

    @classmethod
    def _seed_builtin_libraries(cls, conn) -> None:
        """The main and 4K folders as libraries, on every start (idempotent).
        Their folders stay in the settings they always lived in, so an existing
        install routes exactly as before: the main one is each kind's default
        until another library is made the default."""
        for kind, builtin, name, pos in cls._BUILTIN_LIBRARIES:
            conn.execute(
                "INSERT OR IGNORE INTO video_libraries (kind, name, builtin, is_default, position) "
                "VALUES (?, ?, ?, ?, ?)", (kind, name, builtin, 1 if builtin == "main" else 0, pos))
        for kind in ("movie", "show"):
            # a kind left with no default (its default library was removed)
            # falls back to the main one
            if not conn.execute("SELECT 1 FROM video_libraries WHERE kind=? AND is_default=1",
                                (kind,)).fetchone():
                conn.execute("UPDATE video_libraries SET is_default=1 WHERE kind=? AND builtin='main'",
                             (kind,))

    @staticmethod
    def _seed_named_links_from_scalar(conn) -> None:
        """One-time backfill: seed the studios/networks link tables from the LEGACY single
        studio/network columns, so existing collections match IDENTICALLY the moment the
        smart filters switch to the link tables — no regression. Full multi-company data
        then fills in as titles re-enrich (the setter replaces the seeded single value with
        the whole list). Guarded by a marker so it runs exactly once."""
        try:
            row = conn.execute(
                "SELECT value FROM video_settings WHERE key='studio_network_links_seeded'").fetchone()
            if row and str(row[0]) == '1':
                return
            conn.execute("INSERT OR IGNORE INTO studios(name) SELECT DISTINCT studio FROM movies "
                         "WHERE studio IS NOT NULL AND TRIM(studio) != ''")
            conn.execute("INSERT OR IGNORE INTO movie_studios(movie_id, studio_id) "
                         "SELECT m.id, s.id FROM movies m JOIN studios s ON s.name = m.studio COLLATE NOCASE "
                         "WHERE m.studio IS NOT NULL AND TRIM(m.studio) != ''")
            conn.execute("INSERT OR IGNORE INTO networks(name) SELECT DISTINCT network FROM shows "
                         "WHERE network IS NOT NULL AND TRIM(network) != ''")
            conn.execute("INSERT OR IGNORE INTO show_networks(show_id, network_id) "
                         "SELECT sh.id, n.id FROM shows sh JOIN networks n ON n.name = sh.network COLLATE NOCASE "
                         "WHERE sh.network IS NOT NULL AND TRIM(sh.network) != ''")
            conn.execute("INSERT INTO video_settings(key, value, updated_at) "
                         "VALUES('studio_network_links_seeded', '1', CURRENT_TIMESTAMP) "
                         "ON CONFLICT(key) DO UPDATE SET value='1', updated_at=CURRENT_TIMESTAMP")
        except sqlite3.Error:
            logger.exception("studio/network link seed failed (non-fatal)")

    @staticmethod
    def _resilient_upsert(conn, table: str, base: dict, id_cols: dict,
                          preserve_enrichment: bool = True) -> None:
        """INSERT…ON CONFLICT(server_source, server_id) for a movie/show row.

        Resilient to a LEGACY UNIQUE on tmdb_id/tvdb_id/imdb_id (old DBs created
        before those were made non-unique — SQLite can't drop an inline UNIQUE):
        on IntegrityError we retry WITHOUT the id columns, so the row is still
        stored (same film in >1 library) instead of being dropped by the scan.
        ``base`` holds the always-written cols; ``id_cols`` the droppable ids.

        ``preserve_enrichment`` (default) keeps enrichment-owned fields (``status``,
        network, ratings, air dates…) that the SERVER left blank — so an incremental
        or deep re-scan never wipes the TMDB-backfilled ``status`` (which the airing
        watchlist depends on). A FULL scan passes False = a clean overwrite / reset.

        User-locked fields (``locked_fields`` JSON on the row) are kept in EVERY
        mode — a full scan resets enrichment, never a user edit."""
        protect = (_ENRICH_META_COLS.get(table, set()) if preserve_enrichment else set())

        def _set(c):
            # On a conflict UPDATE, an enrichment-owned column only takes the server
            # value when it's non-blank; otherwise it keeps what's already stored.
            take = f"excluded.{c}"
            if c in protect:
                take = f"COALESCE(NULLIF(excluded.{c}, ''), {table}.{c})"
            # instr on the quoted name — '"title"' never matches '"sort_title"'.
            return (f"{c}=CASE WHEN instr(COALESCE({table}.locked_fields, ''), '\"{c}\"') > 0 "
                    f"THEN {table}.{c} ELSE {take} END")

        def run(include_ids):
            cols = list(base.keys()) + (list(id_cols.keys()) if include_ids else [])
            vals = list(base.values()) + (list(id_cols.values()) if include_ids else [])
            updates = [c for c in cols if c not in ("server_source", "server_id")]
            set_clause = ", ".join(_set(c) for c in updates) + ", updated_at=CURRENT_TIMESTAMP"
            sql = (f"INSERT INTO {table} ({', '.join(cols)}, updated_at) "
                   f"VALUES ({', '.join(['?'] * len(cols))}, CURRENT_TIMESTAMP) "
                   f"ON CONFLICT(server_source, server_id) DO UPDATE SET {set_clause}")
            conn.execute(sql, vals)
        try:
            run(True)
        except sqlite3.IntegrityError:
            conn.rollback()                 # legacy UNIQUE on an id — keep the row, drop the id
            run(False)

    @staticmethod
    def _set_credits(conn, owner_col: str, owner_id: int, cast, crew) -> None:
        """Replace the cast+crew for one owner (deduped people in the shared
        people table). owner_col is internal ('movie_id'|'show_id')."""
        conn.execute(f"DELETE FROM credits WHERE {owner_col}=?", (owner_id,))

        def person_id(p):
            tid = p.get("tmdb_id")
            if tid is not None:
                conn.execute("INSERT OR IGNORE INTO people (name, tmdb_id, photo_url) VALUES (?, ?, ?)",
                             (p["name"], tid, p.get("photo_url")))
                row = conn.execute("SELECT id FROM people WHERE tmdb_id=?", (tid,)).fetchone()
            else:
                conn.execute("INSERT INTO people (name, photo_url) VALUES (?, ?)",
                             (p["name"], p.get("photo_url")))
                row = conn.execute("SELECT last_insert_rowid() AS id").fetchone()
            pid = row["id"] if row else None
            if pid and p.get("photo_url"):
                conn.execute("UPDATE people SET photo_url=COALESCE(NULLIF(photo_url, ''), ?) WHERE id=?",
                             (p["photo_url"], pid))
            return pid

        def add(group, department, job_default):
            for i, c in enumerate(group or []):
                if not c.get("name"):
                    continue
                pid = person_id(c)
                if not pid:
                    continue
                conn.execute(
                    f"INSERT INTO credits (person_id, {owner_col}, department, job, character, sort_order) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (pid, owner_id, department, c.get("job") or job_default, c.get("character"), i))
        add(cast, "cast", "Actor")
        add(crew, "crew", None)

    @staticmethod
    def _credits_for(conn, owner_col: str, owner_id: int, cast_limit: int = 18) -> dict:
        rows = conn.execute(
            "SELECT p.name, p.photo_url, p.tmdb_id, c.department, c.job, c.character "
            f"FROM credits c JOIN people p ON p.id = c.person_id WHERE c.{owner_col}=? "
            "ORDER BY c.department, c.sort_order", (owner_id,)).fetchall()
        cast = [{"name": r["name"], "character": r["character"], "photo": r["photo_url"],
                 "tmdb_id": r["tmdb_id"]}
                for r in rows if r["department"] == "cast"][:cast_limit]
        crew = [{"name": r["name"], "job": r["job"], "tmdb_id": r["tmdb_id"], "photo": r["photo_url"]}
                for r in rows if r["department"] == "crew"]
        return {"cast": cast, "crew": crew}

    def upsert_movie(self, server_source: str, item: dict, preserve_enrichment: bool = True) -> int:
        """Insert/update one movie (keyed on server id) and its file. Returns row id.
        ``preserve_enrichment`` keeps enrichment-owned fields the server left blank
        (default); a FULL scan passes False for a clean reset."""
        conn = self._get_connection()
        try:
            base = {
                "server_source": server_source, "server_id": item["server_id"],
                "title": item.get("title"), "sort_title": _sort_title(item.get("title")),
                "year": item.get("year"), "overview": item.get("overview"),
                "runtime_minutes": item.get("runtime_minutes"), "content_rating": item.get("content_rating"),
                "studio": item.get("studio"), "tagline": item.get("tagline"),
                "rating": item.get("rating"), "rating_critic": item.get("rating_critic"),
                "play_count": item.get("play_count"),
                "last_viewed_at": item.get("last_viewed_at"),
                "view_offset_ms": item.get("view_offset_ms"),
                "poster_url": item.get("poster_url"),
                "has_file": 1 if (item.get("files") or item.get("file")) else 0,
            }
            # when the SERVER added it (added_at is when SoulSync first saw the
            # row). only written when the scan has one, so a path that doesn't
            # carry it never blanks a stored date
            if item.get("server_added_at"):
                base["server_added_at"] = item["server_added_at"]
            # the server library it's in, likewise only when the source says
            if item.get("library"):
                base["library_name"] = item["library"]
            self._claim_owned(conn, "movies", server_source, item)
            self._rehome_owned(conn, "movies", server_source, item)
            ids = {"tmdb_id": item.get("tmdb_id"), "imdb_id": item.get("imdb_id")}
            sparse = server_source == "soulsync"
            if sparse:
                # soulsync's folder scan knows the files, not the metadata:
                # what it has no value for stays as enrichment wrote it
                base, ids = self._known_only(base), self._known_only(ids)
            self._resilient_upsert(conn, "movies", base, ids,
                                   preserve_enrichment=preserve_enrichment)
            movie_id = conn.execute(
                "SELECT id FROM movies WHERE server_source=? AND server_id=?",
                (server_source, item["server_id"]),
            ).fetchone()["id"]
            self._adopt_title_profile(conn, "movie", movie_id)
            self._set_media_file(conn, "movie_id", movie_id,
                                 item.get("files") or item.get("file"))
            if item.get("_review"):
                self._mark_review(conn, "movies", movie_id)
            if sparse and "genres" not in item:
                conn.commit()
                return movie_id
            if "genres" not in self._locked_fields_set(conn, "movies", movie_id):
                self._set_genres(conn, "movie_genres", "movie_id", movie_id, item.get("genres"))
            if "studio" not in self._locked_fields_set(conn, "movies", movie_id):
                # ALL production companies (falls back to the single scalar so a scan/enrichment
                # that only has one still links it — keeps parity with the old behaviour).
                studios = item.get("studios") or ([item["studio"]] if item.get("studio") else [])
                self._set_named_links(conn, "movie_studios", "movie_id", "studios", "studio_id",
                                      movie_id, studios)
            conn.commit()
            return movie_id
        finally:
            conn.close()

    def upsert_show_tree(self, server_source: str, item: dict, preserve_enrichment: bool = True) -> int:
        """Insert/update a show with its seasons + episodes (and files) in one
        transaction. Episodes/seasons no longer present on the server for this
        show are pruned. Returns the show row id. ``preserve_enrichment`` keeps
        enrichment-owned fields (status etc.) the server left blank (default); a FULL
        scan passes False for a clean reset."""
        from core.video.season_order_run import arriving
        known = item.get("server_id")
        item = arriving(self, server_source, item)
        if item is None:
            # its season order just changed and the server still has the old
            # names (#3224): the library stays as it is until it has the new
            conn = self._get_connection()
            try:
                return conn.execute("SELECT id FROM shows WHERE server_source=? AND server_id=?",
                                    (server_source, str(known))).fetchone()["id"]
            finally:
                conn.close()
        conn = self._get_connection()
        try:
            # musicagine's rename report: some servers (Jellyfin/Emby show
            # metadata especially) report a PremiereDate but no ProductionYear,
            # leaving shows.year NULL — movies carry year fine, so $year worked
            # for films and vanished for series. The premiere year IS the show
            # year, so derive it when the server omits it.
            _year = item.get("year")
            if _year is None:
                _fad = str(item.get("first_air_date") or "")[:4]
                _year = int(_fad) if _fad.isdigit() else None
            self._claim_owned(conn, "shows", server_source, item)
            self._rehome_owned(conn, "shows", server_source, item)
            sparse = server_source == "soulsync"
            keep = self._known_only if sparse else (lambda d: d)
            self._resilient_upsert(conn, "shows", keep({
                "server_source": server_source, "server_id": item["server_id"],
                "title": item.get("title"), "sort_title": _sort_title(item.get("title")),
                "year": _year, "overview": item.get("overview"),
                "status": item.get("status"), "network": item.get("network"),
                "runtime_minutes": item.get("runtime_minutes"), "content_rating": item.get("content_rating"),
                "tagline": item.get("tagline"), "rating": item.get("rating"),
                "first_air_date": item.get("first_air_date"), "last_air_date": item.get("last_air_date"),
                "watched_episodes": item.get("watched_episodes"),
                "poster_url": item.get("poster_url"),
                # the library the scan read it from (anime-marked libraries make
                # their shows anime); only written when the source says, so a
                # re-key lookup that doesn't know keeps the scanned value
                **({"library_name": item["library"]} if item.get("library") else {}),
            }), keep({"tvdb_id": item.get("tvdb_id"), "tmdb_id": item.get("tmdb_id"),
                      "imdb_id": item.get("imdb_id")}),
                preserve_enrichment=preserve_enrichment)
            show_id = conn.execute(
                "SELECT id FROM shows WHERE server_source=? AND server_id=?",
                (server_source, item["server_id"]),
            ).fetchone()["id"]
            self._adopt_title_profile(conn, "show", show_id)
            if item.get("_review"):
                self._mark_review(conn, "shows", show_id)
            if not (sparse and "genres" not in item) and \
                    "genres" not in self._locked_fields_set(conn, "shows", show_id):
                self._set_genres(conn, "show_genres", "show_id", show_id, item.get("genres"))
            if not (sparse and "network" not in item and "networks" not in item) and \
                    "network" not in self._locked_fields_set(conn, "shows", show_id):
                networks = item.get("networks") or ([item["network"]] if item.get("network") else [])
                self._set_named_links(conn, "show_networks", "show_id", "networks", "network_id",
                                      show_id, networks)

            seen_seasons: set[int] = set()
            seen_eps: set[tuple[int, int]] = set()
            for season in item.get("seasons", []):
                snum = season["season_number"]
                seen_seasons.add(snum)
                conn.execute(
                    "INSERT INTO seasons (show_id, server_id, season_number, title, overview, poster_url) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(show_id, season_number) DO UPDATE SET "
                    + ("server_id=COALESCE(excluded.server_id, seasons.server_id), "
                       "title=COALESCE(excluded.title, seasons.title), "
                       "overview=COALESCE(excluded.overview, seasons.overview), "
                       "poster_url=COALESCE(excluded.poster_url, seasons.poster_url)" if sparse else
                       "server_id=excluded.server_id, title=excluded.title, "
                       "overview=excluded.overview, poster_url=excluded.poster_url"),
                    (show_id, season.get("server_id"), snum, season.get("title"),
                     season.get("overview"), season.get("poster_url")),
                )
                season_id = conn.execute(
                    "SELECT id FROM seasons WHERE show_id=? AND season_number=?", (show_id, snum)
                ).fetchone()["id"]

                for ep in season.get("episodes", []):
                    enum = ep.get("episode_number")
                    if enum is None or snum is None:
                        continue  # can't key an episode without season+episode numbers
                    seen_eps.add((snum, enum))
                    conn.execute(
                        "INSERT INTO episodes (show_id, season_id, server_source, server_id, "
                        "season_number, episode_number, title, overview, air_date, "
                        "runtime_minutes, still_url, rating, tvdb_id, has_file, added_at, "
                        "play_count, last_viewed_at, view_offset_ms, monitored) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                        # a NEW row takes its season's flag; the update below
                        # never touches monitored, so an existing row keeps its own
                        "COALESCE((SELECT monitored FROM seasons WHERE id=?), 1)) "
                        "ON CONFLICT(show_id, season_number, episode_number) DO UPDATE SET "
                        "season_id=excluded.season_id, server_source=excluded.server_source, "
                        "server_id=excluded.server_id, has_file=excluded.has_file, "
                        # keep the earliest known add-date: don't clobber it with a NULL from a
                        # source that didn't report one.
                        "added_at=COALESCE(episodes.added_at, excluded.added_at), "
                        + (
                            # soulsync's folder scan knows the file, not the
                            # episode: its title, air date, still and watch
                            # state stay as enrichment and the player wrote them
                            ", ".join(f"{c}=COALESCE(excluded.{c}, episodes.{c})" for c in _EP_META)
                            if sparse else
                            # a server's metadata and watch state are its truth:
                            # always the fresh values
                            ", ".join(f"{c}=excluded.{c}" for c in _EP_META)),
                        (show_id, season_id, server_source, ep.get("server_id"), snum, enum,
                         ep.get("title"), ep.get("overview"), ep.get("air_date"),
                         ep.get("runtime_minutes"), ep.get("still_url"), ep.get("rating"),
                         ep.get("tvdb_id"), 1 if (ep.get("files") or ep.get("file")) else 0,
                         ep.get("added_at"),
                         ep.get("play_count"), ep.get("last_viewed_at"), ep.get("view_offset_ms"),
                         season_id),
                    )
                    ep_id = conn.execute(
                        "SELECT id FROM episodes WHERE show_id=? AND season_number=? AND episode_number=?",
                        (show_id, snum, enum),
                    ).fetchone()["id"]
                    self._set_media_file(conn, "episode_id", ep_id,
                                         ep.get("files") or ep.get("file"))

            # Prune only SERVER-originated rows that vanished (server_id set) — the
            # full episode/season list now includes enrichment-added MISSING items
            # (server_id NULL), which the scan must never remove.
            #
            # Episodes are FACTS, only their files are server-owned. A missing
            # (enrichment) row that later got downloaded acquires a server_id via
            # the upsert above — if its file then disappears from the server, a
            # hard DELETE erases the episode's very existence from the page (the
            # Silo-E03 hole: aired episodes vanish, and nothing re-creates them
            # because the full episode sync is one-time). So a vanished episode
            # that carries enrichment identity (an air date or a tvdb id) is
            # DEMOTED back to a missing row — files cleared, server_id NULL —
            # and only identity-less server junk is actually deleted.
            for row in conn.execute(
                "SELECT id, season_number, episode_number, air_date, tvdb_id, server_id FROM episodes "
                "WHERE show_id=? AND server_id IS NOT NULL", (show_id,)
            ).fetchall():
                if (row["season_number"], row["episode_number"]) not in seen_eps:
                    # an episode soulsync placed that the server hasn't scanned
                    # in yet: it stays while its file is on disk
                    if str(row["server_id"]).startswith("ss:") and self._owned_files_there(
                            conn, "episode_id=?", (row["id"],)):
                        continue
                    if row["air_date"] or row["tvdb_id"]:
                        conn.execute("DELETE FROM media_files WHERE episode_id=?", (row["id"],))
                        conn.execute(
                            "UPDATE episodes SET server_id=NULL, has_file=0 WHERE id=?",
                            (row["id"],),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM episodes WHERE show_id=? AND season_number=? AND episode_number=?",
                            (show_id, row["season_number"], row["episode_number"]),
                        )
            for row in conn.execute(
                "SELECT season_number FROM seasons WHERE show_id=? AND server_id IS NOT NULL", (show_id,)
            ).fetchall():
                if row["season_number"] not in seen_seasons:
                    # review 5 R5-M-1: the episodes demoted just above hang off
                    # this row (ON DELETE CASCADE), and so does the user's
                    # monitored choice. a season that still has episodes is
                    # demoted the same way; only an empty one is deleted
                    conn.execute(
                        "UPDATE seasons SET server_id=NULL WHERE show_id=? AND season_number=? "
                        "AND EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=seasons.show_id "
                        "AND e.season_id=seasons.id)",
                        (show_id, row["season_number"]))
                    conn.execute(
                        "DELETE FROM seasons WHERE show_id=? AND season_number=? "
                        "AND server_id IS NOT NULL",
                        (show_id, row["season_number"]))
            self._apply_specials_policy(conn, show_id)
            conn.commit()
            return show_id
        finally:
            conn.close()

    def server_ids(self, table: str, server_source: str) -> set:
        """All server_ids already stored for a server (for incremental early-stop).
        'episodes' lets an incremental scan tell a fully-present show from one that
        gained episodes (a show's add-date doesn't move when episodes arrive)."""
        if table not in ("movies", "shows", "episodes"):
            return set()
        conn = self._get_connection()
        try:
            return {str(r[0]) for r in conn.execute(
                f"SELECT server_id FROM {table} WHERE server_source=? AND server_id IS NOT NULL",
                (server_source,)).fetchall()}
        finally:
            conn.close()

    def table_count(self, table: str) -> int:
        if table not in ("movies", "shows", "episodes"):
            return 0
        conn = self._get_connection()
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        finally:
            conn.close()

    def prune_missing(self, table: str, server_source: str, seen_ids, *, trusted: bool = False) -> int:
        """Delete top-level rows for a server that the scan no longer saw; the
        count removed. See prune_missing_report."""
        return self.prune_missing_report(table, server_source, seen_ids, trusted=trusted)["removed"]

    # a removal this big is held unless the scan is trusted (#2488)
    PRUNE_HOLD_SHARE = 0.5
    PRUNE_HOLD_MIN_ROWS = 100
    _HELD_KEY = "video_prune_held"

    @staticmethod
    def _path_key(path) -> str:
        return str(path or "").replace("\\", "/").rstrip("/").casefold()

    def _rows_within(self, conn, table: str, server_source: str, within) -> set:
        """the server ids of this server's rows whose files ALL sit under one
        of these folders (the server's view): what one library's deep scan
        may judge. a row with no file says nothing and is left out (#2655)"""
        roots = [self._path_key(w) + "/" for w in within or [] if self._path_key(w)]
        if not roots:
            return set()
        sql = ("SELECT m.server_id, f.relative_path FROM movies m JOIN media_files f ON f.movie_id=m.id "
               "WHERE m.server_source=?" if table == "movies" else
               "SELECT s.server_id, f.relative_path FROM shows s JOIN episodes e ON e.show_id=s.id "
               "JOIN media_files f ON f.episode_id=e.id WHERE s.server_source=?")
        inside: dict = {}
        for sid, path in conn.execute(sql, (server_source,)):
            p = self._path_key(path)
            ok = any(p.startswith(r) for r in roots)
            inside[str(sid)] = inside.get(str(sid), True) and ok
        return {sid for sid, ok in inside.items() if ok}

    def prune_missing_report(self, table: str, server_source: str, seen_ids, *,
                             trusted: bool = False, within=None) -> dict:
        """Delete top-level rows for a server that the scan no longer saw.
        ``table`` is internal ('movies'|'shows'); cascades clean children.

        Safety (mirrors music's deep scan): removing more than half of a
        library over 100 rows reads as a partial server answer, unless the
        scan is ``trusted`` (the server's own count matched what was read, no
        title failed, not stopped: the library really did shrink, #2488).
        A removal held back is kept for an admin to look at and confirm
        (held_prunes / confirm_held_prune) instead of retrying forever.

        ``within``: one library's folders (the server's view). only rows
        whose files all sit there are judged, so a deep scan of one library
        never removes another's titles (#2655); a big removal is kept, not
        held for confirming, and the library-wide hold is left as it is.

        Returns {table, existing, stale, removed, kept, reason}. Database
        rows only: no file is ever touched."""
        if table not in ("movies", "shows"):
            raise ValueError(f"prune_missing: unexpected table {table!r}")
        seen = {str(s) for s in seen_ids}
        out = {"table": table, "existing": 0, "stale": 0, "removed": 0, "kept": 0, "reason": None}
        conn = self._get_connection()
        try:
            existing = [r["server_id"] for r in conn.execute(
                f"SELECT server_id FROM {table} WHERE server_source=?", (server_source,)
            ).fetchall()]
            if within is not None:
                fenced = self._rows_within(conn, table, server_source, within)
                existing = [sid for sid in existing if str(sid) in fenced]
            stale = [sid for sid in existing if str(sid) not in seen]
            # a title soulsync placed that the server hasn't scanned in yet
            # stays while a file of it is on disk
            owner = ("movie_id IN (SELECT id FROM movies WHERE server_source=? AND server_id=?)"
                     if table == "movies" else
                     "episode_id IN (SELECT e.id FROM episodes e JOIN shows s ON s.id=e.show_id "
                     "WHERE s.server_source=? AND s.server_id=?)")
            stale = [sid for sid in stale if not (
                str(sid).startswith("ss:") and self._owned_files_there(conn, owner, (server_source, sid)))]
            # titles an admin chose to keep stay, whatever this scan's size or
            # trust, until the server lists them again (release_held) (#2488)
            kept_ids = set(self._kept(conn).get("%s:%s" % (table, server_source)) or ())
            stale = [sid for sid in stale if str(sid) not in kept_ids]
            out.update(existing=len(existing), stale=len(stale))
            big = (len(stale) > len(existing) * self.PRUNE_HOLD_SHARE
                   and len(existing) > self.PRUNE_HOLD_MIN_ROWS)
            if big and not trusted and within is not None:
                reason = ("%d of %d %s in this library weren't in the server's answer; kept"
                          % (len(stale), len(existing), table))
                logger.warning("Video scan: %s", reason)
                out.update(kept=len(stale), reason=reason)
                return out
            if big and not trusted:
                reason = ("%d of %d %s weren't in the server's answer, and the scan couldn't confirm "
                          "it read the whole library" % (len(stale), len(existing), table))
                logger.warning("Video scan: %s; keeping them until an admin confirms", reason)
                self._hold_prune(conn, table, server_source, stale, len(existing), reason)
                conn.commit()
                out.update(kept=len(stale), reason=reason)
                return out
            if big:
                logger.info("Video scan: removing %d/%d %s, allowed because the scan is trusted "
                            "(the server's count matched what was read)", len(stale), len(existing), table)
            for sid in stale:
                conn.execute(f"DELETE FROM {table} WHERE server_source=? AND server_id=?",
                             (server_source, sid))
            if stale:
                self._sweep_overlay_ledger(conn)
            # a scan that settled this library leaves nothing waiting on it
            if within is None:
                self._hold_prune(conn, table, server_source, [], len(existing), None)
            conn.commit()
            out["removed"] = len(stale)
        finally:
            conn.close()
        if out["removed"]:
            self._sweep_overlay_assets()
        return out

    def _held(self, conn) -> dict:
        row = conn.execute("SELECT value FROM video_settings WHERE key=?", (self._HELD_KEY,)).fetchone()
        try:
            held = json.loads(row[0]) if row and row[0] else {}
        except (TypeError, ValueError):
            held = {}
        return held if isinstance(held, dict) else {}

    _KEPT_KEY = "video_prune_kept"

    def _kept(self, conn) -> dict:
        row = conn.execute("SELECT value FROM video_settings WHERE key=?", (self._KEPT_KEY,)).fetchone()
        try:
            kept = json.loads(row[0]) if row and row[0] else {}
        except (TypeError, ValueError):
            kept = {}
        return kept if isinstance(kept, dict) else {}

    def _save_setting(self, conn, key, value) -> None:
        conn.execute("INSERT INTO video_settings(key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                     (key, json.dumps(value)))

    def _hold_prune(self, conn, table, server_source, stale, existing, reason) -> None:
        held = self._held(conn)
        key = "%s:%s" % (table, server_source)
        # titles an admin chose to keep aren't asked about again (#2488)
        kept = set(self._kept(conn).get(key) or ())
        stale = [s for s in stale if str(s) not in kept]
        if stale:
            held[key] = {"table": table, "server_source": server_source, "ids": [str(s) for s in stale],
                         "existing": int(existing), "reason": reason,
                         "at": datetime.now(timezone.utc).isoformat()}
        elif key in held:
            held.pop(key)
        else:
            return
        conn.execute("INSERT INTO video_settings(key, value, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP) "
                     "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                     (self._HELD_KEY, json.dumps(held)))

    def held_prunes(self, preview: int = 25) -> list:
        """Removals a scan held back (#2488): per library, how many, why, when,
        and the first titles, for an admin to look over before confirming."""
        conn = self._get_connection()
        try:
            out = []
            for key, hold in sorted(self._held(conn).items()):
                table, server = hold.get("table"), hold.get("server_source")
                if table not in ("movies", "shows"):
                    continue
                ids = list(hold.get("ids") or [])
                present = []
                for i in range(0, len(ids), 500):
                    chunk = ids[i:i + 500]
                    present += [dict(r) for r in conn.execute(
                        f"SELECT id, title, year, server_id FROM {table} WHERE server_source=? "
                        f"AND server_id IN ({','.join('?' * len(chunk))})", (server, *chunk))]
                present.sort(key=lambda r: str(r.get("title") or "").lower())
                out.append({"key": key, "table": table, "server_source": server, "count": len(present),
                            "existing": hold.get("existing"), "reason": hold.get("reason"),
                            "at": hold.get("at"),
                            "titles": [{"title": r["title"], "year": r["year"]} for r in present[:preview]]})
            return [h for h in out if h["count"]]
        finally:
            conn.close()

    def confirm_held_prune(self, table: str, server_source: str) -> int:
        """An admin's go-ahead for a held removal: the titles it held that are
        still there go (a title soulsync placed with its file still on disk
        stays, as in a scan). Database rows only; the files are never touched."""
        if table not in ("movies", "shows"):
            raise ValueError("unknown library")
        conn = self._get_connection()
        try:
            held = self._held(conn)
            hold = held.get("%s:%s" % (table, server_source)) or {}
            owner = ("movie_id IN (SELECT id FROM movies WHERE server_source=? AND server_id=?)"
                     if table == "movies" else
                     "episode_id IN (SELECT e.id FROM episodes e JOIN shows s ON s.id=e.show_id "
                     "WHERE s.server_source=? AND s.server_id=?)")
            removed = 0
            for sid in hold.get("ids") or []:
                if str(sid).startswith("ss:") and self._owned_files_there(conn, owner, (server_source, sid)):
                    continue
                removed += conn.execute(f"DELETE FROM {table} WHERE server_source=? AND server_id=?",
                                        (server_source, sid)).rowcount
            if removed:
                self._sweep_overlay_ledger(conn)
            self._hold_prune(conn, table, server_source, [], 0, None)
            conn.commit()
            logger.info("Video library: an admin confirmed removing %d %s no longer on %s",
                        removed, table, server_source)
        finally:
            conn.close()
        if removed:
            self._sweep_overlay_assets()
        return removed

    def dismiss_held_prune(self, table: str, server_source: str) -> None:
        """Keep the titles a scan held back for good: later scans keep them
        without asking again. (a scan that sees one on the server again drops
        it from this list, release_held)"""
        conn = self._get_connection()
        try:
            key = "%s:%s" % (table, server_source)
            hold = self._held(conn).get(key) or {}
            kept = self._kept(conn)
            kept[key] = sorted(set(kept.get(key) or ()) | {str(i) for i in hold.get("ids") or ()})
            self._save_setting(conn, self._KEPT_KEY, kept)
            self._hold_prune(conn, table, server_source, [], 0, None)
            conn.commit()
        finally:
            conn.close()

    def release_held(self, table: str, server_source: str, seen_ids) -> None:
        """A scan saw these on the server: they aren't gone, so a held removal
        (or a keep) never applies to them. any scan, incremental too (#2488)"""
        seen = {str(s) for s in seen_ids or ()}
        if not seen:
            return
        key = "%s:%s" % (table, server_source)
        conn = self._get_connection()
        try:
            held, kept = self._held(conn), self._kept(conn)
            changed = False
            hold = held.get(key)
            if hold and seen & set(hold.get("ids") or ()):
                hold["ids"] = [i for i in hold["ids"] if i not in seen]
                if hold["ids"]:
                    held[key] = hold
                else:
                    held.pop(key)
                self._save_setting(conn, self._HELD_KEY, held)
                changed = True
            if seen & set(kept.get(key) or ()):
                kept[key] = [i for i in kept[key] if i not in seen]
                self._save_setting(conn, self._KEPT_KEY, kept)
                changed = True
            if changed:
                conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _sweep_overlay_ledger(conn) -> None:
        """the overlay ledger keeps no foreign key: rows for titles, seasons or
        episodes that are gone are dropped with them (#2488)"""
        for kind, table in (("movie", "movies"), ("show", "shows"),
                            ("season", "seasons"), ("episode", "episodes")):
            conn.execute(f"DELETE FROM overlay_apply WHERE kind=? AND item_id NOT IN (SELECT id FROM {table})",
                         (kind,))

    def _sweep_overlay_assets(self) -> None:
        """the stored base and backup posters of titles that are gone, which a
        new title reusing the id would otherwise pick up. after the removal is
        committed, on a connection of its own: a failed commit never costs a
        poster, and the folder listing never runs under the write lock"""
        try:
            from core.video.overlays.assets import sweep_orphan_assets
            conn = self._get_connection()
            try:
                sweep_orphan_assets(conn)
            finally:
                conn.close()
        except Exception:   # noqa: BLE001 - the rows went; the files go on the next sweep
            logger.debug("overlay asset sweep failed", exc_info=True)

    # ── what soulsync itself put in the library (core/video/owned_ids.py) ────
    @staticmethod
    def _known_only(cols: dict) -> dict:
        """a soulsync row's upsert writes only what the folder scan knows"""
        return {k: v for k, v in cols.items()
                if v is not None or k in ("server_source", "server_id", "has_file")}

    @staticmethod
    def _mark_review(conn, table: str, row_id: int) -> None:
        """the folder scan couldn't say for sure what this title is: it waits
        for the person ('review' is a status enrichment never picks up, so it
        is never guessed) and the Tools page lists it as unmatched"""
        conn.execute(f"UPDATE {table} SET tmdb_match_status='review' "
                     "WHERE id=? AND tmdb_id IS NULL AND tmdb_match_status IS NULL", (row_id,))
        if table == "shows":
            conn.execute("UPDATE shows SET tvdb_match_status='review' "
                         "WHERE id=? AND tvdb_id IS NULL AND tvdb_match_status IS NULL", (row_id,))

    @staticmethod
    def _owned_files_there(conn, where: str, args) -> bool:
        """does any file of an owned row still sit on disk? an owned row's
        paths are soulsync's own, so they're checked as they are"""
        for (path,) in conn.execute(f"SELECT relative_path FROM media_files WHERE {where}", args):
            try:
                if path and os.path.isfile(path):
                    return True
            except (OSError, ValueError):
                continue
        return False

    @staticmethod
    def _claim_owned(conn, table: str, server_source: str, item: dict) -> None:
        """a media server reports a title soulsync already owns (a download it
        placed, a file its folder scan found): the server takes that row over,
        keeping its id, history and choices, instead of adding a second one.
        only rows with an ``ss:`` id are claimed, from this server's label or
        from soulsync's own (a library that had no server before this one)."""
        if server_source == "soulsync":
            return
        sid = str(item.get("server_id") or "")
        if not sid or conn.execute(f"SELECT 1 FROM {table} WHERE server_source=? AND server_id=?",
                                   (server_source, sid)).fetchone():
            return
        keys = [("tmdb_id", item.get("tmdb_id")), ("imdb_id", item.get("imdb_id"))]
        if table == "shows":
            keys.insert(0, ("tvdb_id", item.get("tvdb_id")))
        for col, val in keys:
            if val in (None, "", 0):
                continue
            row = conn.execute(
                f"SELECT id FROM {table} WHERE {col}=? AND server_id LIKE 'ss:%' "
                "AND server_source IN (?, 'soulsync') ORDER BY id LIMIT 1",
                (val, server_source)).fetchone()
            if row:
                conn.execute(f"UPDATE {table} SET server_source=?, server_id=? WHERE id=?",
                             (server_source, sid, row["id"]))
                logger.info("video scan: %s took over soulsync's %s row %s",
                            server_source, table[:-1], row["id"])
                return
        # no id from the server yet (a title it hasn't matched, or matched in
        # another language): the very file soulsync placed, by name and size,
        # is the same movie, never a second card (#2642)
        if table == "shows":
            # a show's files are its episodes': one of them is enough (#2855)
            for f in VideoDatabase._show_files(item):
                name, size = VideoDatabase._file_name(f.get("relative_path") or f.get("path")), f.get("size_bytes")
                if not name or not size or size < _SAME_FILE_MIN_BYTES:
                    continue
                for r in conn.execute(
                        "SELECT e.show_id, f.relative_path FROM media_files f "
                        "JOIN episodes e ON e.id = f.episode_id JOIN shows s ON s.id = e.show_id "
                        "WHERE f.size_bytes=? AND s.server_id LIKE 'ss:%' AND s.server_source IN (?, 'soulsync') "
                        "ORDER BY e.show_id", (size, server_source)).fetchall():
                    if VideoDatabase._file_name(r["relative_path"]) == name:
                        conn.execute("UPDATE shows SET server_source=?, server_id=? WHERE id=?",
                                     (server_source, sid, r["show_id"]))
                        logger.info("video scan: %s took over soulsync's show row %s by its file",
                                    server_source, r["show_id"])
                        return
            return
        if table != "movies":
            return
        files = item.get("files") or ([item["file"]] if item.get("file") else [])
        for f in files:
            if not isinstance(f, dict):
                continue
            where = f.get("relative_path") or f.get("path")
            name, size = VideoDatabase._file_name(where), f.get("size_bytes")
            if not name or (size and size < _SAME_FILE_MIN_BYTES):
                continue
            if size:
                found = conn.execute(
                    "SELECT m.id, f.relative_path FROM media_files f JOIN movies m ON m.id = f.movie_id "
                    "WHERE f.size_bytes=? AND m.server_id LIKE 'ss:%' AND m.server_source IN (?, 'soulsync') "
                    "ORDER BY m.id", (size, server_source)).fetchall()
            else:
                # a file the server found before reading its size (#2661): the
                # same name in a folder of the same name, at least 10 MB on our side
                folder = VideoDatabase._folder_name(where)
                found = [r for r in conn.execute(
                    "SELECT m.id, f.relative_path FROM media_files f JOIN movies m ON m.id = f.movie_id "
                    "WHERE f.size_bytes >= ? AND m.server_id LIKE 'ss:%' AND m.server_source IN (?, 'soulsync') "
                    "ORDER BY m.id", (_SAME_FILE_MIN_BYTES, server_source)).fetchall()
                    if folder and VideoDatabase._folder_name(r["relative_path"]) == folder]
            for r in found:
                if VideoDatabase._file_name(r["relative_path"]) == name:
                    conn.execute("UPDATE movies SET server_source=?, server_id=? WHERE id=?",
                                 (server_source, sid, r["id"]))
                    logger.info("video scan: %s took over soulsync's movie row %s by its file",
                                server_source, r["id"])
                    return

    @classmethod
    def _rehome_owned(cls, conn, table: str, server_source: str, item: dict) -> None:
        """a title folder soulsync scans was renamed or moved: its id (made
        from its place on disk) is new, but it is the same title. the row
        whose own files are all gone from disk, and that is the same title
        (by id) or holds the very files now seen here (by name and size),
        moves to the new id, keeping its row id, history and the person's
        choices. a second copy in another folder is not a move: the first
        copy's files are still where they were."""
        if server_source != "soulsync":
            return
        sid = str(item.get("server_id") or "")
        if not sid or conn.execute(f"SELECT 1 FROM {table} WHERE server_source=? AND server_id=?",
                                   (server_source, sid)).fetchone():
            return
        owner = ("movie_id=?" if table == "movies" else
                 "episode_id IN (SELECT id FROM episodes WHERE show_id=?)")
        files = item.get("files") or ([item["file"]] if item.get("file") else [])
        if table == "shows":
            files = [f for se in item.get("seasons") or [] for ep in se.get("episodes") or []
                     for f in ep.get("files") or []]
        seen = {(cls._file_name(f.get("relative_path")), f.get("size_bytes")) for f in files if f}
        cands = []
        for col in ("tmdb_id", "tvdb_id", "imdb_id"):
            if col == "tvdb_id" and table != "shows":
                continue
            if item.get(col):
                cands += [r["id"] for r in conn.execute(
                    f"SELECT id FROM {table} WHERE server_source=? AND {col}=?",
                    (server_source, item[col]))]
        if not cands and seen:
            sizes = [sz for _n, sz in seen if sz][:50]
            marks = ",".join("?" * len(sizes))
            join = ("movie_id" if table == "movies" else
                    "(SELECT show_id FROM episodes WHERE id=f.episode_id)")
            if sizes:
                cands = [r[0] for r in conn.execute(
                    f"SELECT DISTINCT {join} FROM media_files f WHERE f.size_bytes IN ({marks})",
                    sizes) if r[0] is not None]
        for rid in dict.fromkeys(cands):
            row = conn.execute(f"SELECT id FROM {table} WHERE id=? AND server_source=? "
                               "AND server_id LIKE 'ss:%'", (rid, server_source)).fetchone()
            if not row or cls._owned_files_there(conn, owner, (rid,)):
                continue
            had = {(cls._file_name(r[0]), r[1]) for r in conn.execute(
                f"SELECT relative_path, size_bytes FROM media_files f WHERE {owner}", (rid,))}
            by_id = any(item.get(c) for c in ("tmdb_id", "tvdb_id", "imdb_id"))
            # an unidentified title is the same one only when it holds the
            # same files: by size, since a tidy-up renames files too
            if not had or (not by_id and not ({z for _n, z in had} & {z for _n, z in seen})):
                continue
            conn.execute(f"UPDATE {table} SET server_id=? WHERE id=?", (sid, rid))
            logger.info("video scan: %s row %s followed its folder to a new place", table[:-1], rid)
            return

    @staticmethod
    def _merge_media_file(conn, owner_col: str, owner_id: int, file: dict, drop=()) -> None:
        """add one file beside the owner's others (a second version stays);
        the same path is rewritten, and ``drop`` (the copy an upgrade
        replaced) goes"""
        new_path = file.get("relative_path") or ""
        gone = {os.path.normcase(str(p)) for p in [new_path, *drop] if p}
        keep = [dict(r) for r in conn.execute(
            f"SELECT * FROM media_files WHERE {owner_col}=?", (owner_id,)).fetchall()
            if os.path.normcase(str(r["relative_path"] or "")) not in gone]
        VideoDatabase._set_media_file(conn, owner_col, owner_id, keep + [file])

    def _owned_row(self, conn, table: str, label: str, *, row_id=None, tmdb_id=None,
                   library_id=None):
        """the library row a landed file belongs to: the row the download was
        for, else this label's row for the tmdb id, in the file's library when
        the title sits in more than one"""
        if row_id:
            r = conn.execute(f"SELECT id FROM {table} WHERE id=?", (row_id,)).fetchone()
            if r:
                return r["id"]
        if not tmdb_id:
            return None
        rows = conn.execute(
            f"SELECT id, video_library_id FROM {table} WHERE tmdb_id=? AND server_source=? "
            "ORDER BY has_file DESC, id" if table == "movies" else
            f"SELECT id, video_library_id FROM {table} WHERE tmdb_id=? AND server_source=? ORDER BY id",
            (tmdb_id, label)).fetchall()
        if not rows:
            return None
        if library_id is not None:
            same = [r for r in rows if r["video_library_id"] == library_id]
            if same:
                return same[0]["id"]
            # the title is owned in other libraries only: this file is a new copy
            if all(r["video_library_id"] is not None for r in rows):
                return None
        return rows[0]["id"]

    def own_landed_movie(self, label: str, *, owned_id: str, file: dict, tmdb_id=None,
                         row_id=None, title=None, year=None, poster_url=None, imdb_id=None,
                         library_id=None, replaced=None) -> int:
        """a movie soulsync just placed is in the library now, not when the
        media server next scans: its row (made when the library had none)
        owns the file. returns the movie row id."""
        conn = self._get_connection()
        try:
            mid = self._owned_row(conn, "movies", label, row_id=row_id, tmdb_id=tmdb_id,
                                  library_id=library_id)
            if mid is None:
                existing = conn.execute("SELECT id FROM movies WHERE server_source=? AND server_id=?",
                                        (label, owned_id)).fetchone()
                if existing:
                    mid = existing["id"]
                else:
                    conn.execute(
                        "INSERT INTO movies (server_source, server_id, tmdb_id, imdb_id, title, "
                        "sort_title, year, poster_url, has_file, video_library_id, server_added_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                        (label, owned_id, tmdb_id, imdb_id, title or "Unknown", _sort_title(title),
                         year, poster_url, library_id, _added_stamp()))
                    mid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                    self._adopt_title_profile(conn, "movie", mid)
            self._merge_media_file(conn, "movie_id", mid, file, drop=[replaced] if replaced else [])
            conn.execute("UPDATE movies SET has_file=1, updated_at=CURRENT_TIMESTAMP WHERE id=?", (mid,))
            conn.commit()
            return mid
        finally:
            conn.close()

    def own_landed_episode(self, label: str, *, show_owned_id: str, file: dict, season: int,
                           episode: int, tmdb_id=None, show_row_id=None, show_title=None,
                           year=None, poster_url=None, episode_title=None, air_date=None,
                           library_id=None, replaced=None) -> tuple:
        """an episode soulsync just placed is in the library now: its show
        (made when the library had none), season and episode rows own the
        file. returns (show id, episode id)."""
        conn = self._get_connection()
        try:
            show_id = self._owned_row(conn, "shows", label, row_id=show_row_id, tmdb_id=tmdb_id,
                                      library_id=library_id)
            if show_id is None:
                existing = conn.execute("SELECT id FROM shows WHERE server_source=? AND server_id=?",
                                        (label, show_owned_id)).fetchone()
                if existing:
                    show_id = existing["id"]
                else:
                    conn.execute(
                        "INSERT INTO shows (server_source, server_id, tmdb_id, title, sort_title, year, "
                        "poster_url, video_library_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (label, show_owned_id, tmdb_id, show_title or "Unknown",
                         _sort_title(show_title), year, poster_url, library_id))
                    show_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                    self._adopt_title_profile(conn, "show", show_id)
            conn.execute("INSERT OR IGNORE INTO seasons (show_id, season_number, monitored) "
                         "VALUES (?, ?, COALESCE((SELECT monitored FROM shows WHERE id=?), 1))",
                         (show_id, season, show_id))
            season_id = conn.execute("SELECT id FROM seasons WHERE show_id=? AND season_number=?",
                                     (show_id, season)).fetchone()["id"]
            # the episode is filed under its show's label (a download for a
            # show of another server's library stays that server's)
            label = conn.execute("SELECT server_source FROM shows WHERE id=?",
                                 (show_id,)).fetchone()[0] or label
            ep = conn.execute("SELECT id, server_id FROM episodes WHERE show_id=? AND season_number=? "
                              "AND episode_number=?", (show_id, season, episode)).fetchone()
            from_path = file.get("relative_path")
            from core.video.owned_ids import of_path
            if ep is None:
                conn.execute(
                    "INSERT INTO episodes (show_id, season_id, server_source, server_id, season_number, "
                    "episode_number, title, air_date, has_file, added_at, monitored) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, "
                    "COALESCE((SELECT monitored FROM seasons WHERE id=?), 1))",
                    (show_id, season_id, label, of_path(from_path), season, episode,
                     episode_title, air_date, _added_stamp(), season_id))
                ep_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            else:
                ep_id = ep["id"]
                # a missing episode (no server id) becomes soulsync's own, so a
                # scan keeps it while its file is there; a server's stays the server's
                conn.execute(
                    "UPDATE episodes SET has_file=1, server_source=COALESCE(server_source, ?), "
                    "server_id=COALESCE(server_id, ?), added_at=COALESCE(added_at, ?) WHERE id=?",
                    (label, of_path(from_path), _added_stamp(), ep_id))
            self._merge_media_file(conn, "episode_id", ep_id, file, drop=[replaced] if replaced else [])
            conn.commit()
            return show_id, ep_id
        finally:
            conn.close()

    # ── library listing ───────────────────────────────────────────────────────
    @staticmethod
    def _with_poster_flag(row: dict) -> dict:
        # Don't leak the raw server thumb path; just say whether a poster exists
        # (the frontend hits /api/video/poster/<kind>/<id> when true).
        d = dict(row)
        d["has_poster"] = bool(d.pop("poster_url", None))
        return d

    def list_movies(self) -> list[dict]:
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, title, year, poster_url, has_file, monitored "
                "FROM movies ORDER BY COALESCE(sort_title, title) COLLATE NOCASE, title"
            ).fetchall()
            return [self._with_poster_flag(r) for r in rows]
        finally:
            conn.close()

    def list_shows(self) -> list[dict]:
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT s.id, s.title, s.year, s.poster_url, s.monitored, "
                "(SELECT COUNT(*) FROM episodes e WHERE e.show_id = s.id) AS episode_count, "
                "(SELECT COUNT(*) FROM episodes e WHERE e.show_id = s.id AND e.has_file = 1) AS owned_count "
                "FROM shows s ORDER BY COALESCE(s.sort_title, s.title) COLLATE NOCASE, s.title"
            ).fetchall()
            return [self._with_poster_flag(r) for r in rows]
        finally:
            conn.close()

    def calendar_upcoming(self, start_date: str, end_date: str, server_source=None,
                          watchlist_only: bool = False, profile_id: int = 1) -> list[dict]:
        """Episodes airing in [start_date, end_date] (ISO) for shows on the active
        video server (``server_source``) — the Calendar feed. Scoped to one server
        so Plex and Jellyfin never commingle. Each row carries owned/missing
        (has_file), a still flag, and show network/airs_time/year for the card.

        ``watchlist_only`` restricts to the EFFECTIVE watchlist — explicit show
        follows ∪ airing library shows (not muted), mirroring _effective_shows /
        the Shows watchlist tab — so the calendar tracks what you follow."""
        # server_source given → that server only; None → all owned shows.
        if server_source:
            srv_where, pre = "s.server_source = ?", [server_source]
        else:
            srv_where, pre = "s.server_source IS NOT NULL", []
        wl_where = ""
        if watchlist_only:
            # A show with an episode in the calendar window is airing BY DEFINITION,
            # so for the calendar we only exclude shows we KNOW are terminal — a
            # NULL/blank status (enrichment gap) must NOT hide an airing show. (The
            # global _ACTIVE_SHOW_SQL requires a non-null status, which drops ~29%
            # of shows whose status backfill never landed — Cops, Dutton Ranch, …)
            active = ("(s.status IS NULL OR TRIM(s.status)='' OR LOWER(s.status) "
                      "NOT IN ('ended','canceled','cancelled'))")
            wl_where = (
                " AND (s.tmdb_id IN (SELECT tmdb_id FROM video_watchlist WHERE profile_id=? AND kind='show' AND state='follow')"
                " OR (" + active + " AND s.tmdb_id NOT IN "
                "(SELECT tmdb_id FROM video_watchlist WHERE profile_id=? AND kind='show' "
                "AND state IN ('mute', 'picked'))))")
            wl_args = [int(profile_id), int(profile_id)]
        else:
            wl_args = []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT e.id, e.show_id, e.season_number, e.episode_number, e.title, "
                "e.overview, e.air_date, e.runtime_minutes, e.rating, e.has_file, e.monitored, "
                "e.still_url, (e.still_url IS NOT NULL AND e.still_url<>'') AS has_still, "
                "s.tmdb_id AS show_tmdb_id, "
                # any profile's wish: a wished episode is fetched for the house, as
                # the show page says (Dec 6: the kids' calendar showed an episode
                # the admin had wished as Missing, with a Request button). this
                # profile's own row first when there is one
                "(SELECT w.status FROM video_wishlist w WHERE w.kind='episode' AND w.tmdb_id = s.tmdb_id "
                "  AND w.season_number = e.season_number AND w.episode_number = e.episode_number "
                "  ORDER BY (w.profile_id = ?) DESC LIMIT 1) AS wishlist_status, "
                "s.title AS show_title, s.network, s.airs_time, s.year AS show_year, s.status AS show_status, "
                "(s.poster_url IS NOT NULL AND s.poster_url<>'') AS show_has_poster, "
                "(s.backdrop_url IS NOT NULL AND s.backdrop_url<>'') AS show_has_backdrop "
                # CROSS JOIN pins episodes as the outer loop, so the window is
                # read off idx_episodes_air. left to itself the planner (no
                # sqlite_stat1) walked every show's every episode: 6.1s for one
                # week over 220k episodes, 0.09s this way, same rows.
                "FROM episodes e CROSS JOIN shows s ON s.id = e.show_id "
                "WHERE " + srv_where + " "
                "AND e.air_date IS NOT NULL AND e.air_date >= ? AND e.air_date <= ?" + wl_where + " "
                "ORDER BY e.air_date, COALESCE(s.sort_title, s.title) COLLATE NOCASE, "
                "e.season_number, e.episode_number",
                [int(profile_id)] + pre + [start_date, end_date] + wl_args).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # How long a schedule may go unrefreshed before the calendar is lying about
    # what is coming. A week covers a missed nightly run; beyond that the window
    # is showing what TMDB knew last time anyone asked.
    SCHEDULE_STALE_DAYS = 7

    def indexer_health_snapshot(self, days: int = 14) -> list:
        """Per-INDEXER counts, read off the same search receipts.

        A transport-level check says "torrent found 180 releases"; it cannot say
        that six of your eight indexers produced all of them and two have
        returned nothing for a fortnight. Prowlarr will happily keep querying a
        dead tracker, and the only visible symptom is searches that are slower
        than they need to be.

        ``[{indexer, results, accepted, rows}]``, busiest first. No network:
        health runs on a page load and probing a dead tracker is the case that
        hangs it.
        """
        agg: dict = {}
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT search_snapshot FROM video_wishlist "
                "WHERE search_snapshot IS NOT NULL AND last_search_at IS NOT NULL "
                "AND last_search_at >= datetime('now', ?)",
                ("-%d days" % max(1, int(days)),)).fetchall()
        except sqlite3.Error:
            logger.exception("indexer_health_snapshot failed")
            return []
        finally:
            conn.close()

        for r in rows:
            try:
                snap = json.loads(r["search_snapshot"] or "{}")
            except (TypeError, ValueError):
                continue
            seen_here = set()
            for o in (snap.get("sources") or {}).values():
                if not isinstance(o, dict):
                    continue
                for s in (o.get("samples") or []):
                    name = str((s or {}).get("indexer") or "").strip()
                    if not name:
                        continue
                    cur = agg.setdefault(name, {"indexer": name, "results": 0,
                                                "accepted": 0, "rows": 0})
                    cur["results"] += 1
                    if s.get("accepted"):
                        cur["accepted"] += 1
                    if name not in seen_here:
                        seen_here.add(name)
                        cur["rows"] += 1
        return sorted(agg.values(), key=lambda x: (-x["results"], x["indexer"]))

    def wishlist_row_diagnostics(self, kind: str, tmdb_id, *, season_number=None,
                                 episode_number=None, profile_id: int = 1) -> dict:
        """Everything known about ONE stuck wishlist row, in one read.

        The row's own tooltip could say how many times it had been searched and
        the headline refusal. It could not say where the file would go, which
        external ids the search was keyed on, or whether something was already
        downloading for it — so answering "why is this stuck" meant reading three
        screens and guessing. This is that answer as one object.
        """
        out: dict = {"row": None, "ids": {}, "target_dir": None, "downloads": []}
        if kind not in ("movie", "episode"):
            return out
        conn = self._get_connection()
        try:
            where = "profile_id=? AND kind=? AND tmdb_id=?"
            args = [int(profile_id), str(kind), tmdb_id]
            if season_number is not None:
                where += " AND season_number=?"
                args.append(int(season_number))
                if episode_number is not None:
                    where += " AND episode_number=?"
                    args.append(int(episode_number))
            r = conn.execute(
                "SELECT kind, tmdb_id, title, episode_title, season_number, episode_number, "
                "status, library_id, date_added, air_date, search_attempts, last_search_at, "
                "last_refusal, last_refusal_quality, search_snapshot, quality_profile_id "
                "FROM video_wishlist WHERE " + where + " ORDER BY id DESC LIMIT 1",
                args).fetchone()
            if not r:
                return out
            row = dict(r)
            try:
                row["search_snapshot"] = json.loads(row.get("search_snapshot") or "null")
            except (TypeError, ValueError):
                row["search_snapshot"] = None
            out["row"] = row

            # The external ids the search was actually keyed on. A row that is
            # stuck because it has no tvdb id looks identical to one that is
            # stuck because nobody seeds it, until you can see this.
            tbl = "movies" if kind == "movie" else "shows"
            ids = conn.execute(
                "SELECT tmdb_id, tvdb_id, imdb_id, id AS library_id FROM %s WHERE tmdb_id=?" % tbl,
                (tmdb_id,)).fetchone()
            out["ids"] = dict(ids) if ids else {"tmdb_id": tmdb_id, "tvdb_id": None,
                                                "imdb_id": None, "library_id": None}

            # Anything already in flight for this title, so a row that looks
            # stuck but is actually mid-download says so.
            out["downloads"] = [dict(d) for d in conn.execute(
                "SELECT id, status, progress, release_title, source, error, created_at "
                "FROM video_downloads WHERE media_id=? AND status NOT IN "
                "('completed','cancelled') ORDER BY id DESC LIMIT 5", (str(tmdb_id),))]
        except sqlite3.Error:
            logger.exception("wishlist_row_diagnostics failed")
            return out
        finally:
            conn.close()

        try:
            if kind == "movie":
                out["target_dir"] = self.get_setting("movies_path") or None
            else:
                from core.video.download_pipeline import tv_root_for
                out["target_dir"] = tv_root_for(
                    self.routing_series_type(tmdb_id=tmdb_id),
                    self.get_setting("tv_path"), self.get_setting("anime_path")) or None
        except Exception:   # noqa: BLE001 - a diagnostic must never raise
            out["target_dir"] = None
        return out

    def source_health_snapshot(self, days: int = 7) -> dict:
        """What each download source actually DID lately, read off the receipts
        every wishlist search already stores.

        Deliberately no network. Health is collected on a dashboard load, and a
        live probe of a source that is down is exactly the case that hangs the
        page — Boulder's slskd port has been closed for weeks. The stored
        per-source outcome is better evidence anyway: it says what happened when
        the source was really asked, not whether a socket opens.

        ``{source: {searches, ran, results, accepted, reason}}`` where ``ran`` is
        how many of those searches the source could even perform. A source that
        never ran is not "finding nothing" — it is not working, and the two must
        never read the same.
        """
        out: dict = {}
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT search_snapshot FROM video_wishlist "
                "WHERE search_snapshot IS NOT NULL AND last_search_at IS NOT NULL "
                "AND last_search_at >= datetime('now', ?)",
                ("-%d days" % max(1, int(days)),)).fetchall()
        except sqlite3.Error:
            logger.exception("source_health_snapshot failed")
            return out
        finally:
            conn.close()

        for r in rows:
            try:
                snap = json.loads(r["search_snapshot"] or "{}")
            except (TypeError, ValueError):
                continue
            for src, o in (snap.get("sources") or {}).items():
                if not isinstance(o, dict):
                    continue
                cur = out.setdefault(str(src), {"searches": 0, "ran": 0, "results": 0,
                                                "accepted": 0, "reason": None})
                cur["searches"] += 1
                if o.get("ran"):
                    cur["ran"] += 1
                    cur["results"] += int(o.get("results") or 0)
                    cur["accepted"] += int(o.get("accepted") or 0)
                elif not cur["reason"]:
                    # Keep the first reason a source gave for not running; they
                    # repeat, and one is enough to act on.
                    cur["reason"] = o.get("reason")
        return out

    def calendar_schedule_freshness(self) -> dict:
        """When the airing schedules were last refreshed, and whether that is
        long enough ago to distrust the calendar.

        A calendar that has not refreshed is not empty — it is confidently wrong,
        showing last month's idea of next week. Nothing recorded this before, so
        a never-refreshed install reads as stale rather than as fine.
        """
        raw = None
        try:
            raw = self.get_setting("airing_schedule_refreshed_at")
        except Exception:   # noqa: BLE001 - freshness is a nicety, never a blocker
            logger.exception("calendar_schedule_freshness failed")
        if not raw:
            return {"refreshed_at": None, "stale": True, "age_days": None}
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT julianday('now') - julianday(?) AS age", (str(raw),)).fetchone()
            age = row["age"] if row and row["age"] is not None else None
        except sqlite3.Error:
            age = None
        finally:
            conn.close()
        if age is None:
            return {"refreshed_at": str(raw), "stale": True, "age_days": None}
        return {"refreshed_at": str(raw), "age_days": round(float(age), 2),
                "stale": float(age) > self.SCHEDULE_STALE_DAYS}

    def wishlist_episode_statuses(self, profile_id: int, tmdb_ids) -> dict:
        """{(tmdb_id, season, episode): status} for this profile's wished episodes
        of these shows."""
        ids = sorted({int(t) for t in tmdb_ids or () if t is not None})
        out: dict = {}
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                for r in conn.execute(
                        "SELECT tmdb_id, season_number, episode_number, status FROM video_wishlist "
                        "WHERE profile_id=? AND kind='episode' AND tmdb_id IN (%s)" % ",".join("?" * len(chunk)),
                        [int(profile_id)] + chunk):
                    if r["season_number"] is None or r["episode_number"] is None:
                        continue
                    out[(int(r["tmdb_id"]), int(r["season_number"]), int(r["episode_number"]))] = r["status"]
        finally:
            conn.close()
        return out

    def calendar_feed_token(self, profile_id: int, *, rotate: bool = False) -> str:
        """This profile's iCal feed token, made on first ask. ``rotate`` replaces
        it, so a leaked feed url stops working."""
        from core.video.calendar_feed import new_token
        key = "calendar_feed_token:%d" % int(profile_id)
        token = None if rotate else self.get_setting(key)
        if not token:
            token = new_token()
            self.set_setting(key, token)
        return token

    def calendar_feed_profile(self, token: str):
        """The profile a feed token belongs to, or None."""
        import hmac
        from core.video.calendar_feed import valid_token_shape
        if not valid_token_shape(token):
            return None
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT key, value FROM video_settings WHERE key LIKE 'calendar_feed_token:%'").fetchall()
        finally:
            conn.close()
        for r in rows:
            if hmac.compare_digest(str(r["value"] or ""), token):
                try:
                    return int(str(r["key"]).split(":", 1)[1])
                except (IndexError, ValueError):
                    return None
        return None

    def external_id_holder(self, kind: str, service: str, external_id, exclude_id=None):
        """The library row (id, title, year, owned episode/file count) already
        carrying this external id, or None. For saying who has it when a legacy
        unique refuses a second copy."""
        tbl = {"movie": "movies", "show": "shows"}.get(kind)
        col = {"tmdb": "tmdb_id", "tvdb": "tvdb_id", "imdb": "imdb_id"}.get(service)
        if not tbl or not col:
            return None
        conn = self._get_connection()
        try:
            owned = ("(SELECT COUNT(*) FROM episodes e WHERE e.show_id=t.id AND e.has_file=1)"
                     if tbl == "shows" else
                     "(SELECT COUNT(*) FROM media_files f WHERE f.movie_id=t.id)")
            r = conn.execute(
                "SELECT t.id, t.title, t.year, %s AS owned FROM %s t WHERE t.%s=? AND t.id IS NOT ? "
                "LIMIT 1" % (owned, tbl, col), (external_id, exclude_id)).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    def airing_offered_keys(self, profile_id: int, keys) -> set:
        """The (tmdb_id, season, episode) keys in ``keys`` the airing automation
        already offered to this profile's wishlist."""
        keys = [(int(t), int(s), int(e)) for (t, s, e) in keys or ()]
        if not keys:
            return set()
        out: set = set()
        conn = self._get_connection()
        try:
            tids = sorted({k[0] for k in keys})
            for i in range(0, len(tids), 500):
                chunk = tids[i:i + 500]
                for r in conn.execute(
                        "SELECT tmdb_id, season_number, episode_number FROM video_airing_offers "
                        "WHERE profile_id=? AND tmdb_id IN (%s)" % ",".join("?" * len(chunk)),
                        [int(profile_id)] + chunk):
                    out.add((int(r[0]), int(r[1]), int(r[2])))
        finally:
            conn.close()
        return out & set(keys)

    def mark_airing_offered(self, profile_id: int, keys) -> None:
        """Record that these episodes were offered, and drop receipts old enough
        that no lookback window can reach them any more."""
        rows = [(int(profile_id), int(t), int(s), int(e)) for (t, s, e) in keys or ()]
        conn = self._get_connection()
        try:
            if rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO video_airing_offers "
                    "(profile_id, tmdb_id, season_number, episode_number) VALUES (?, ?, ?, ?)", rows)
            conn.execute("DELETE FROM video_airing_offers WHERE offered_at < datetime('now', '-60 days')")
            conn.commit()
        finally:
            conn.close()

    def mark_airing_schedule_refreshed(self) -> None:
        """Stamp a successful schedule refresh. Called by the automation handler."""
        try:
            from datetime import datetime, timezone
            self.set_setting("airing_schedule_refreshed_at",
                             datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:   # noqa: BLE001 - never break a refresh over its receipt
            logger.exception("mark_airing_schedule_refreshed failed")

    def calendar_movie_releases(self, start_date: str, end_date: str, profile_id: int = 1) -> list[dict]:
        """Movie release events in [start_date, end_date] (ISO) for WISHLISTED
        movies — the calendar's movie lane. Up to two event types per movie:

          'cinema'    — theatrical premiere (detail_json's TMDB release_date,
                        captured at add time)
          'available' — home availability (the release_date column, owned by the
                        wishlist drain's backfill: digital/physical, or
                        wide-theatrical + window)

        Same-day collision (streaming films: theatrical == digital) emits one
        event, labeled 'available' — that's the truthful label for a film that
        never sees a cinema. The 1970 backfill sentinel means "no date known"
        and is never a calendar event."""
        import json as _json
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT tmdb_id, title, year, poster_url, library_id, status, "
                "release_date, detail_json FROM video_wishlist WHERE profile_id=? AND kind='movie' "
                "AND tmdb_id IS NOT NULL", (int(profile_id),)).fetchall()
        finally:
            conn.close()
        out: list[dict] = []
        for r in rows:
            r = dict(r)
            theatrical = None
            if r.get("detail_json"):
                try:
                    theatrical = (_json.loads(r["detail_json"]) or {}).get("release_date")
                except Exception:
                    theatrical = None
            avail = r.get("release_date")
            if avail and str(avail).startswith("1970"):
                avail = None
            seen: set[str] = set()
            # 'available' first so a same-day theatrical collapses into it.
            for ev_type, ev_date in (("available", avail), ("cinema", theatrical)):
                d = str(ev_date or "")[:10]
                if len(d) != 10 or d < start_date or d > end_date or d in seen:
                    continue
                seen.add(d)
                out.append({"date": d, "type": ev_type, "tmdb_id": r["tmdb_id"],
                            "title": r["title"], "year": r["year"],
                            "poster_url": r["poster_url"],
                            "owned": bool(r["library_id"]),
                            "library_id": r["library_id"],
                            "status": r["status"]})
        out.sort(key=lambda e: (e["date"], (e["title"] or "").lower()))
        return out

    def get_poster_ref(self, kind: str, item_id: int) -> dict | None:
        """Server source/id/poster path for one movie or show, for the poster proxy."""
        return self.get_art_ref(kind, item_id, "poster")

    def get_art_ref(self, kind: str, item_id: int, art: str = "poster") -> dict | None:
        """Server source/id + artwork path for one movie/show/season, for the image
        proxy. ``art`` is 'poster' or 'backdrop'. Returns the path under
        'poster_url' so the proxy is artwork-agnostic."""
        conn = self._get_connection()
        try:
            if kind == "season":
                if art != "poster":
                    return None
                # Seasons don't carry server_source — inherit the parent show's.
                row = conn.execute(
                    "SELECT sh.server_source, se.server_id, se.poster_url "
                    "FROM seasons se JOIN shows sh ON sh.id = se.show_id WHERE se.id=?",
                    (item_id,)).fetchone()
                return dict(row) if row else None
            if kind == "episode":
                if art != "poster":
                    return None
                # Episode still; episodes carry their own server_source + the still path.
                row = conn.execute(
                    "SELECT server_source, server_id, still_url AS poster_url "
                    "FROM episodes WHERE id=?", (item_id,)).fetchone()
                return dict(row) if row else None
            table = {"movie": "movies", "show": "shows"}.get(kind)
            col = {"poster": "poster_url", "backdrop": "backdrop_url"}.get(art)
            if not table or not col:
                return None
            row = conn.execute(
                f"SELECT server_source, server_id, {col} AS poster_url FROM {table} WHERE id=?",
                (item_id,)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def random_overlay_preview_item(self, kind="poster", server_source=None) -> dict | None:
        """A random owned item with art, to preview a template on real data. kind
        'poster' = movie/show (2:3), 'season' = a season poster, 'episode' = an
        episode still (16:9) — matching the template's type."""
        kind = str(kind).lower()
        if kind in ("season", "episode"):
            conn = self._get_connection()
            try:
                if kind == "season":
                    r = conn.execute(
                        "SELECT 'season' AS kind, se.id AS id, NULL AS tmdb_id, "
                        "COALESCE(sh.title,'') || ' — ' || COALESCE(NULLIF(se.title,''), 'Season ' || se.season_number) AS title "
                        "FROM seasons se JOIN shows sh ON sh.id = se.show_id "
                        "WHERE se.poster_url IS NOT NULL AND se.poster_url <> '' ORDER BY RANDOM() LIMIT 1").fetchone()
                else:
                    r = conn.execute(
                        "SELECT 'episode' AS kind, e.id AS id, NULL AS tmdb_id, "
                        "COALESCE(sh.title,'') || ' — S' || e.season_number || 'E' || e.episode_number AS title "
                        "FROM episodes e JOIN shows sh ON sh.id = e.show_id "
                        "WHERE e.still_url IS NOT NULL AND e.still_url <> '' ORDER BY RANDOM() LIMIT 1").fetchone()
                return dict(r) if r else None
            except sqlite3.Error:
                return None
            finally:
                conn.close()
        srcm = " AND server_source = ?" if server_source else ""
        srcs = " AND server_source = ?" if server_source else ""
        params = ([server_source] if server_source else []) + ([server_source] if server_source else [])
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT kind, id, tmdb_id, title FROM ("
                f"  SELECT 'movie' AS kind, id, tmdb_id, title FROM movies "
                f"   WHERE tmdb_id IS NOT NULL AND poster_url IS NOT NULL AND poster_url <> ''{srcm}"
                "   UNION ALL "
                f"  SELECT 'show' AS kind, id, tmdb_id, title FROM shows "
                f"   WHERE tmdb_id IS NOT NULL AND poster_url IS NOT NULL AND poster_url <> ''{srcs}"
                ") ORDER BY RANDOM() LIMIT 1", params).fetchone()
            return dict(r) if r else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def search_overlay_preview(self, kind, q, limit=8) -> list:
        """[{id, title, has_poster}] seasons/episodes matching a query, to pick a
        specific one to preview a Season/Episode template on. (Poster templates use
        the general /library search.)"""
        kind = str(kind).lower()
        like = "%" + str(q or "").strip() + "%"
        limit = max(1, min(20, int(limit)))
        conn = self._get_connection()
        try:
            if kind == "season":
                rows = conn.execute(
                    "SELECT se.id AS id, "
                    "COALESCE(sh.title,'') || ' — ' || COALESCE(NULLIF(se.title,''), 'Season ' || se.season_number) AS title, "
                    "(se.poster_url IS NOT NULL AND se.poster_url <> '') AS has_poster "
                    "FROM seasons se JOIN shows sh ON sh.id = se.show_id "
                    "WHERE sh.title LIKE ? AND se.poster_url IS NOT NULL AND se.poster_url <> '' "
                    "ORDER BY sh.title, se.season_number LIMIT ?", (like, limit)).fetchall()
                return [dict(r) for r in rows]
            if kind == "episode":
                rows = conn.execute(
                    "SELECT e.id AS id, "
                    "COALESCE(sh.title,'') || ' — S' || e.season_number || 'E' || e.episode_number || "
                    "CASE WHEN e.title IS NOT NULL AND e.title <> '' THEN ' ' || e.title ELSE '' END AS title, "
                    "(e.still_url IS NOT NULL AND e.still_url <> '') AS has_poster "
                    "FROM episodes e JOIN shows sh ON sh.id = e.show_id "
                    "WHERE (sh.title LIKE ? OR e.title LIKE ?) AND e.still_url IS NOT NULL AND e.still_url <> '' "
                    "ORDER BY sh.title, e.season_number, e.episode_number LIMIT ?", (like, like, limit)).fetchall()
                return [dict(r) for r in rows]
            return []
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def random_overlay_preview_items(self, n: int = 4, server_source=None) -> list:
        """Up to N distinct random owned titles (tmdb_id + poster) — powers the
        multi-poster filmstrip that checks a template across varying real data."""
        n = max(1, min(12, int(n)))
        srcm = " AND server_source = ?" if server_source else ""
        srcs = " AND server_source = ?" if server_source else ""
        params = ([server_source] if server_source else []) + ([server_source] if server_source else [])
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT kind, id, tmdb_id, title FROM ("
                f"  SELECT 'movie' AS kind, id, tmdb_id, title FROM movies "
                f"   WHERE tmdb_id IS NOT NULL AND poster_url IS NOT NULL AND poster_url <> ''{srcm}"
                "   UNION ALL "
                f"  SELECT 'show' AS kind, id, tmdb_id, title FROM shows "
                f"   WHERE tmdb_id IS NOT NULL AND poster_url IS NOT NULL AND poster_url <> ''{srcs}"
                ") ORDER BY RANDOM() LIMIT ?", params + [n]).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def item_tmdb_id(self, kind: str, item_id: int):
        """TMDB id for a movie/show — the key to re-fetch its clean original poster."""
        table = {"movie": "movies", "show": "shows"}.get(str(kind).lower())
        if not table:
            return None
        conn = self._get_connection()
        try:
            r = conn.execute(f"SELECT tmdb_id FROM {table} WHERE id=?", (int(item_id),)).fetchone()
            return r["tmdb_id"] if r else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def set_server_poster_path(self, kind: str, item_id: int, path: str) -> bool:
        """Point a title's poster at the media server's new art (#2491): after
        an overlay upload Plex serves it under a new thumb path. Only replaces
        a server path (one starting with '/'): a local poster or a TMDB one the
        library chose is left as it is."""
        if not path or not str(path).startswith("/"):
            return False
        table, col = {"movie": ("movies", "poster_url"), "show": ("shows", "poster_url"),
                      "season": ("seasons", "poster_url"),
                      "episode": ("episodes", "still_url")}.get(str(kind).lower(), (None, None))
        if not table:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE {table} SET {col}=? WHERE id=? AND {col} LIKE '/%'",
                               (str(path), int(item_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_server_poster_path failed for %s %s", kind, item_id)
            return False
        finally:
            conn.close()

    def poster_set_target(self, kind: str, item_id: int) -> dict | None:
        """Server id + on-disk folder for a movie/show, so a new poster can be pushed
        to the media server and (best-effort) written into the item's folder.

        a row soulsync itself made (an ``ss:`` id, core/video/owned_ids.py) is
        not on a media server yet: its server_id reads as None, so a poster,
        an edit or a watched tick stays local instead of being sent to a
        server that has no such item."""
        target = self._poster_set_target(kind, item_id)
        if target and str(target.get("server_id") or "").startswith("ss:"):
            target["server_id"] = None
        return target

    def _poster_set_target(self, kind: str, item_id: int) -> dict | None:
        kind = str(kind).lower()
        conn = self._get_connection()
        try:
            if kind == "season":
                row = conn.execute(
                    "SELECT sh.server_source, se.server_id, NULL AS path "
                    "FROM seasons se JOIN shows sh ON sh.id = se.show_id WHERE se.id=?",
                    (int(item_id),)).fetchone()
                return dict(row) if row else None
            if kind == "episode":
                row = conn.execute(
                    "SELECT server_source, server_id, NULL AS path FROM episodes WHERE id=?",
                    (int(item_id),)).fetchone()
                return dict(row) if row else None
            table = {"movie": "movies", "show": "shows"}.get(kind)
            if not table:
                return None
            row = conn.execute(
                f"SELECT server_source, server_id, path FROM {table} WHERE id=?",
                (int(item_id),)).fetchone()
            return dict(row) if row else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def set_item_poster_url(self, kind: str, item_id: int, poster_url: str) -> bool:
        """Best-effort: point a movie/show at a new poster path/URL so SoulSync shows it
        immediately (the next scan reconciles it with the server's own copy)."""
        table = {"movie": "movies", "show": "shows"}.get(str(kind).lower())
        if not table:
            return False
        conn = self._get_connection()
        try:
            conn.execute(f"UPDATE {table} SET poster_url=? WHERE id=?",
                         (poster_url, int(item_id)))
            conn.commit()
            return True
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    # ── overlay templates (Artwork Studio) ────────────────────────────────────
    # CRUD for saved overlay designs. `definition` is a JSON scene (canvas meta +
    # ordered layer list); we store it as text and parse on read so callers get a
    # dict. The gallery list omits the (potentially large) definition + thumbnail.
    @staticmethod
    def _parse_definition(raw) -> dict:
        try:
            d = json.loads(raw) if raw else {}
            return d if isinstance(d, dict) else {}
        except (ValueError, TypeError):
            return {}

    def list_overlay_templates(self) -> list:
        """Every saved template, newest-edited first — light rows for the gallery
        (id, name, timestamps, layer count, thumbnail). No full definition."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, name, thumbnail, definition, created_at, updated_at "
                "FROM overlay_templates ORDER BY updated_at DESC, id DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                defn = self._parse_definition(d.pop("definition", None))
                d["layer_count"] = len(defn.get("layers") or [])
                d["kind"] = defn.get("kind") or "poster"   # Poster / Season / Episode
                out.append(d)
            return out
        finally:
            conn.close()

    def get_overlay_template(self, template_id: int) -> dict | None:
        """One template with its parsed `definition` dict, or None."""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT id, name, thumbnail, definition, created_at, updated_at "
                "FROM overlay_templates WHERE id=?", (int(template_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["definition"] = self._parse_definition(d.get("definition"))
            return d
        except (ValueError, TypeError):
            return None
        finally:
            conn.close()

    def create_overlay_template(self, name: str, definition=None, thumbnail=None) -> int | None:
        """Insert a new template; returns its id. `definition` may be a dict or a
        JSON string (dicts are serialized)."""
        name = (name or "").strip() or "Untitled template"
        raw = json.dumps(definition) if isinstance(definition, (dict, list)) else (definition or "{}")
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO overlay_templates (name, definition, thumbnail) VALUES (?,?,?)",
                (name, raw, thumbnail))
            conn.commit()
            return cur.lastrowid
        except sqlite3.Error:
            logger.exception("create_overlay_template failed")
            return None
        finally:
            conn.close()

    def update_overlay_template(self, template_id: int, *, name=None,
                                definition=None, thumbnail=None) -> bool:
        """Patch a template's name / definition / thumbnail (only the provided
        fields) and bump updated_at. Returns True if a row was changed."""
        sets, params = [], []
        if name is not None:
            sets.append("name=?"); params.append((name or "").strip() or "Untitled template")
        if definition is not None:
            raw = json.dumps(definition) if isinstance(definition, (dict, list)) else definition
            sets.append("definition=?"); params.append(raw)
        if thumbnail is not None:
            sets.append("thumbnail=?"); params.append(thumbnail)
        if not sets:
            return False
        sets.append("updated_at=datetime('now')")
        params.append(int(template_id))
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE overlay_templates SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("update_overlay_template failed for %s", template_id)
            return False
        finally:
            conn.close()

    def delete_overlay_template(self, template_id: int) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM overlay_templates WHERE id=?", (int(template_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    def duplicate_overlay_template(self, template_id: int) -> int | None:
        """Copy a template into a new "… (copy)" row; returns the new id or None."""
        src = self.get_overlay_template(template_id)
        if not src:
            return None
        return self.create_overlay_template(
            (src.get("name") or "Untitled") + " (copy)", src.get("definition") or {})

    # ── Collections (Kometa parity) ───────────────────────────────────────────
    # SoulSync-managed movie/show collections. A definition (`definition` JSON =
    # smart rules OR a list source) resolves to a set of owned items and is synced
    # to the active video server. Same CRUD shape as overlay templates.
    _COLLECTION_BOOL_COLS = ("pinned", "wishlist_missing", "enabled")
    # home row and guide channel: NULL is "the default for its kind", so these
    # take True, False or "default" (None means "not sent", like every field)
    _COLLECTION_PLACEMENT_COLS = ("show_on_home", "show_in_guide")

    @staticmethod
    def _placement_value(v):
        if v is None or v == "default":
            return None
        return 1 if v else 0

    def list_collection_definitions(self, *, with_definition: bool = False) -> list:
        """Every collection definition, newest-edited first (light rows for the
        gallery) with the last-synced member count/time joined in.
        with_definition adds the parsed definition (the gallery works out each
        one's home and guide default from it, then drops it). server_* is where
        it stands on the server, as last listed (remember_server_collections)."""
        cols = ("id", "name", "kind", "media_type", "poster_url", "summary", "sort_order",
                "sync_mode", "pinned", "wishlist_missing", "enabled", "window_start", "window_end",
                "collection_mode", "show_on_home", "show_in_guide", "art_source", "server_art_url",
                "server_art_key", "server_art_composite", "server_art_at", "server_art_error",
                "custom_poster_url", "shelf", "created_at", "updated_at",
                *(("definition",) if with_definition else ()))
        conn = self._get_connection()
        try:
            rows = conn.execute(
                f"SELECT {', '.join('d.' + c for c in cols)}, s.member_count, s.synced_at, "
                "s.server_id, o.place AS server_place, o.sort_title AS server_sort_title, "
                "o.section AS server_section, o.heading AS server_heading "
                "FROM collection_definitions d "
                "LEFT JOIN collection_sync s ON s.definition_id = d.id "
                "LEFT JOIN collection_server_order o "
                "       ON o.server_source = s.server_source AND o.server_id = s.server_id "
                "ORDER BY d.updated_at DESC, d.id DESC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                if with_definition:
                    d["definition"] = self._parse_definition(d.get("definition"))
                out.append(d)
            return out
        finally:
            conn.close()

    def remember_server_collections(self, server_source: str, listing: list) -> int:
        """Keep the server's collections in the order it shows them, so the page
        can go by it without asking again. What somebody said about a heading by
        hand stays. An empty listing changes nothing: a server that is starting
        up lists none. Returns how many there are."""
        from core.video.collections.shelves import lay_out
        listing = [c for c in listing or [] if c.get("server_id")]
        if not listing:
            return 0
        conn = self._get_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            marked = {r["server_id"]: r["marked"] for r in conn.execute(
                "SELECT server_id, marked FROM collection_server_order "
                "WHERE server_source=? AND marked IS NOT NULL", (server_source,))}
            conn.execute("DELETE FROM collection_server_order WHERE server_source=?", (server_source,))
            conn.executemany(
                "INSERT OR REPLACE INTO collection_server_order (server_source, server_id, name, sort_title, "
                "section, media_type, count, smart, place, is_heading, heading, marked) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                [(server_source, str(c["server_id"]), c.get("name") or "", c.get("sort_title"),
                  c.get("section"), c.get("media_type"), int(c.get("count") or 0), 1 if c.get("smart") else 0,
                  c["place"], 1 if c["is_heading"] else 0, c["heading"], marked.get(str(c["server_id"])))
                 for c in lay_out(listing, marked)])
            conn.commit()
            return len(listing)
        except sqlite3.Error:
            conn.rollback()
            logger.exception("remember_server_collections failed")
            return 0
        finally:
            conn.close()

    def list_server_collection_order(self, server_source: str) -> list:
        """What remember_server_collections kept, in the server's order."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT server_id, name, sort_title, section, media_type, count, smart, place, is_heading, "
                "heading, marked, seen_at FROM collection_server_order WHERE server_source=? ORDER BY place",
                (server_source,))]
        finally:
            conn.close()

    def mark_collection_heading(self, server_source: str, server_id: str, heading) -> bool:
        """This server collection is a heading (True), isn't (False), or goes by
        how it looks again (None). The rest is laid out again around it."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE collection_server_order SET marked=? WHERE server_source=? AND server_id=?",
                (None if heading is None else 1 if heading else 0, server_source, str(server_id)))
            conn.commit()
            found = cur.rowcount > 0
        finally:
            conn.close()
        if found:
            self.remember_server_collections(server_source, self.list_server_collection_order(server_source))
        return found

    def get_collection_definition(self, definition_id: int) -> dict | None:
        """One definition with its parsed `definition` dict, or None."""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM collection_definitions WHERE id=?",
                (int(definition_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["definition"] = self._parse_definition(d.get("definition"))
            return d
        except (ValueError, TypeError):
            return None
        finally:
            conn.close()

    def create_collection_definition(self, name: str, *, kind="smart", media_type="movie",
                                     definition=None, poster_url=None, summary=None,
                                     sort_order="release", sync_mode="sync", pinned=False,
                                     wishlist_missing=False, enabled=True,
                                     window_start=None, window_end=None,
                                     collection_mode=None, show_on_home=None,
                                     show_in_guide=None, custom_poster_url=None,
                                     shelf=None) -> int | None:
        """Insert a collection definition; returns its id. `definition` may be a
        dict or a JSON string (dicts are serialized). A poster_url that isn't
        soulsync's generated route is a hand-set poster: it lands in
        custom_poster_url."""
        name = (name or "").strip() or "Untitled collection"
        poster_url, hand = self._split_poster(poster_url)
        custom_poster_url = (str(custom_poster_url).strip() or None) if custom_poster_url else hand
        raw = json.dumps(definition) if isinstance(definition, (dict, list)) else (definition or "{}")
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO collection_definitions (name, kind, media_type, definition, "
                "poster_url, summary, sort_order, sync_mode, pinned, wishlist_missing, enabled, "
                "window_start, window_end, collection_mode, show_on_home, show_in_guide, "
                "custom_poster_url, shelf) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (name, kind, media_type, raw, poster_url, summary, sort_order, sync_mode,
                 1 if pinned else 0, 1 if wishlist_missing else 0, 1 if enabled else 0,
                 (window_start or "").strip() or None, (window_end or "").strip() or None,
                 (collection_mode or "").strip() or None,
                 self._placement_value(show_on_home), self._placement_value(show_in_guide),
                 custom_poster_url, self._shelf_value(shelf)))
            conn.commit()
            return cur.lastrowid
        except sqlite3.Error:
            logger.exception("create_collection_definition failed")
            return None
        finally:
            conn.close()

    @staticmethod
    def _shelf_value(shelf):
        return " ".join(str(shelf or "").split())[:60] or None

    def update_collection_definition(self, definition_id: int, **fields) -> bool:
        """Patch only the provided fields (None values ignored) and bump
        updated_at. Booleans coerced to 0/1; `definition` dicts serialized.
        show_on_home / show_in_guide take "default" to clear; changing only
        those leaves updated_at alone (the members don't need resolving again)."""
        allowed = {"name", "kind", "media_type", "definition", "poster_url", "summary",
                   "sort_order", "sync_mode", "pinned", "wishlist_missing", "enabled",
                   "window_start", "window_end", "collection_mode",
                   "show_on_home", "show_in_guide", "art_source", "custom_poster_url", "shelf"}
        fields = dict(fields)
        if fields.get("poster_url"):
            gen, hand = self._split_poster(fields["poster_url"])
            if hand:                     # a hand-set url is the custom poster
                fields.pop("poster_url")
                fields.setdefault("custom_poster_url", hand)
        sets, params = [], []
        placement_only = True
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "custom_poster_url":
                sets.append("custom_poster_url=?")
                params.append(str(v).strip() or None)
                continue          # the art, not the members: updated_at stays
            if k == "shelf":
                sets.append("shelf=?")       # where it stands on the page ("" = worked out again)
                params.append(self._shelf_value(v))
                continue
            if k in self._COLLECTION_PLACEMENT_COLS:
                sets.append(f"{k}=?")
                params.append(self._placement_value(v))
                continue
            if k == "art_source":
                # where the card's art comes from changes no members: the
                # player's shelves needn't resolve again ("default" clears)
                sets.append("art_source=?")
                params.append(None if v in ("", "default") else str(v))
                continue
            placement_only = False
            if k == "definition":
                v = json.dumps(v) if isinstance(v, (dict, list)) else v
            elif k in self._COLLECTION_BOOL_COLS:
                v = 1 if v else 0
            elif k == "name":
                v = (v or "").strip() or "Untitled collection"
            elif k in ("window_start", "window_end", "collection_mode"):
                v = (v or "").strip() or None   # "" clears (mode: back to leave-alone)
            sets.append(f"{k}=?")
            params.append(v)
        if not sets:
            return False
        if not placement_only:
            sets.append("updated_at=datetime('now')")
        params.append(int(definition_id))
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE collection_definitions SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("update_collection_definition failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def update_collection_definitions(self, ids, *, shelf=None, enabled=None) -> int:
        """Put many in a group ("" takes them out) or turn them on or off, in
        one write. Returns how many there were."""
        sets, params = [], []
        if shelf is not None:
            sets.append("shelf=?")
            params.append(self._shelf_value(shelf))
        if enabled is not None:
            sets += ["enabled=?", "updated_at=datetime('now')"]
            params.append(1 if enabled else 0)
        if not sets:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE collection_definitions SET {', '.join(sets)} "
                "WHERE id IN (SELECT value FROM json_each(?))",
                (*params, json.dumps([int(i) for i in ids])))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    @staticmethod
    def _split_poster(url):
        """(generated route or None, hand-set url or None) for a poster url."""
        from core.video.collections.poster_gen import is_generated_ref
        u = str(url or "").strip()
        if not u:
            return None, None
        return (u, None) if is_generated_ref(u) else (None, u)

    def set_collection_adopt_meta(self, definition_id: int, meta) -> bool:
        """An adopted collection's server-side presentation as last known
        (JSON). Leaves updated_at alone."""
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE collection_definitions SET adopt_meta=? WHERE id=?",
                               (json.dumps(meta) if meta is not None else None, int(definition_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_collection_adopt_meta failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def set_collection_server_art(self, definition_id: int, *, key, url, composite,
                                  error=None, art_source=None) -> bool:
        """Record the server poster cached for a collection (#2791). Leaves
        updated_at alone: the art is not the definition, so the gallery order
        and the player's resolved shelves stay put. ``art_source`` optionally
        sets the source in the same write (a refresh that took over a custom
        poster on request)."""
        sets = ["server_art_key=?", "server_art_url=?", "server_art_composite=?",
                "server_art_error=?", "server_art_at=datetime('now')"]
        params = [key, url, 1 if composite else 0, error]
        if art_source:
            sets.append("art_source=?")
            params.append(str(art_source))
        params.append(int(definition_id))
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE collection_definitions SET {', '.join(sets)} WHERE id=?", params)
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_collection_server_art failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def note_collection_server_art_error(self, definition_id: int, error) -> bool:
        """A failed server-art fetch: the cached image and its key stay (the
        key still differs from the server's, so the next run tries again), and
        the reason is recorded. updated_at stays."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE collection_definitions SET server_art_error=? WHERE id=?",
                (str(error)[:300] if error else None, int(definition_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("note_collection_server_art_error failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def delete_collection_definition(self, definition_id: int) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM collection_definitions WHERE id=?", (int(definition_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    def duplicate_collection_definition(self, definition_id: int) -> int | None:
        from core.video.collections.poster_gen import is_generated_ref
        src = self.get_collection_definition(definition_id)
        if not src:
            return None
        # a generated poster url points at the SOURCE's file, the copy can't push
        # it and never got its own. drop it so the copy renders fresh art.
        poster = src.get("poster_url")
        if is_generated_ref(poster):
            poster = None
        return self.create_collection_definition(
            (src.get("name") or "Untitled") + " (copy)",
            kind=src.get("kind", "smart"), media_type=src.get("media_type", "movie"),
            definition=src.get("definition") or {}, poster_url=poster,
            summary=src.get("summary"), sort_order=src.get("sort_order", "release"),
            sync_mode=src.get("sync_mode", "sync"), pinned=bool(src.get("pinned")),
            wishlist_missing=bool(src.get("wishlist_missing")), enabled=bool(src.get("enabled")),
            window_start=src.get("window_start"), window_end=src.get("window_end"),
            collection_mode=src.get("collection_mode"),
            show_on_home=src.get("show_on_home"), show_in_guide=src.get("show_in_guide"),
            custom_poster_url=src.get("custom_poster_url"), shelf=src.get("shelf"))

    def resolve_smart_members(self, media_type: str, definition: dict) -> list:
        """Owned library items matching a smart definition's rules. Raises
        SmartFilterError (from compile_rules) on an empty/invalid rule set — the
        caller decides how to surface it. Only items that are actually on a
        server (have a server_id) are returned, since a collection is a server
        grouping."""
        from core.video.collections.smart_filter import compile_rules
        where, params = compile_rules(definition, media_type)
        table = "movies" if media_type == "movie" else "shows"
        date_col = "release_date" if media_type == "movie" else "first_air_date"
        sql = (
            f"SELECT id, server_source, server_id, tmdb_id, title, year, poster_url, "
            f"rating, added_at, library_name, {date_col} AS release_date "
            f"FROM {table} "
            f"WHERE server_id IS NOT NULL AND TRIM(server_id) != '' AND {where}"
        )
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def owned_by_tmdb_ids(self, media_type: str, tmdb_ids) -> list:
        """Owned (on-server) items whose tmdb_id is in the given set — the
        intersection step for list/franchise collections."""
        ids = [int(t) for t in (tmdb_ids or []) if t is not None]
        if not ids:
            return []
        table = "movies" if media_type == "movie" else "shows"
        date_col = "release_date" if media_type == "movie" else "first_air_date"
        placeholders = ", ".join("?" for _ in ids)
        sql = (
            f"SELECT id, server_source, server_id, tmdb_id, title, year, poster_url, "
            f"rating, added_at, library_name, {date_col} AS release_date "
            f"FROM {table} "
            f"WHERE server_id IS NOT NULL AND TRIM(server_id) != '' "
            f"AND tmdb_id IN ({placeholders})"
        )
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(sql, ids).fetchall()]
        finally:
            conn.close()

    def owned_by_other_ids(self, media_type: str, *, tvdb_ids=(), imdb_ids=()) -> list:
        """The same, for a fixed list kept in TVDB or IMDb ids (#2966)."""
        table = "movies" if media_type == "movie" else "shows"
        date_col = "release_date" if media_type == "movie" else "first_air_date"
        wants = [("imdb_id", [str(i) for i in imdb_ids or []])]
        if media_type == "show":
            wants.append(("tvdb_id", [int(i) for i in tvdb_ids or []]))
        out: dict = {}
        conn = self._get_connection()
        try:
            for col, ids in wants:
                if not ids:
                    continue
                for r in conn.execute(
                        f"SELECT id, server_source, server_id, tmdb_id, title, year, poster_url, "
                        f"rating, added_at, library_name, {date_col} AS release_date FROM {table} "
                        f"WHERE server_id IS NOT NULL AND TRIM(server_id) != '' "
                        f"AND {col} IN (SELECT value FROM json_each(?))", (json.dumps(ids),)):
                    out.setdefault(r["id"], dict(r))
            return list(out.values())
        finally:
            conn.close()

    # ── which of the server's libraries a title is in (#2966) ─────────────────
    def server_library_names(self, media_type: str) -> list:
        """The server libraries the owned titles of a kind are known to be in."""
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            return [r[0] for r in conn.execute(
                f"SELECT DISTINCT library_name FROM {table} WHERE library_name IS NOT NULL "
                "AND library_name != '' ORDER BY library_name COLLATE NOCASE")]
        finally:
            conn.close()

    def set_library_names(self, media_type: str, server_source: str, by_library: dict) -> int:
        """Say where each title is: {library name: [server ids]}. Rows scanned
        before their library was kept have none. Returns how many changed."""
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            changed = 0
            for name, ids in (by_library or {}).items():
                changed += conn.execute(
                    f"UPDATE {table} SET library_name=? WHERE server_source=? "
                    "AND server_id IN (SELECT value FROM json_each(?)) "
                    "AND library_name IS NOT ?",
                    (name, server_source, json.dumps([str(i) for i in ids]), name)).rowcount
            conn.commit()
            return changed
        finally:
            conn.close()

    def library_names_missing(self, media_type: str, server_source: str) -> bool:
        """Whether a title of this server's has no library yet."""
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            return conn.execute(
                f"SELECT 1 FROM {table} WHERE server_source=? AND server_id IS NOT NULL "
                "AND TRIM(server_id) != '' AND COALESCE(library_name, '') = '' LIMIT 1",
                (server_source,)).fetchone() is not None
        finally:
            conn.close()

    def rename_server_library(self, media_type: str, server_source: str, old: str, new: str) -> int:
        """A library that's called something else on the server now."""
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            n = conn.execute(f"UPDATE {table} SET library_name=? WHERE server_source=? AND library_name=?",
                             (new, server_source, old)).rowcount
            conn.commit()
            return n
        finally:
            conn.close()

    # ── collections given a rule to follow, and what they were (#2966) ────────
    def begin_collection_conversion(self, definition_id: int, *, server_source, server_id, name,
                                    adopted, before, members, after) -> int:
        """Write down what a collection was, before anything about it changes."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO collection_conversions (definition_id, server_source, server_id, "
                "name, adopted, before, members, after) VALUES (?,?,?,?,?,?,?,?)",
                (int(definition_id), server_source, str(server_id), name, 1 if adopted else 0,
                 json.dumps(before), json.dumps([str(m) for m in members]), json.dumps(after)))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def end_collection_conversion(self, conversion_id: int, *, keep: bool) -> None:
        """It worked (kept, so it can be undone), or it was put back (gone)."""
        conn = self._get_connection()
        try:
            conn.execute("UPDATE collection_conversions SET state='done' WHERE id=?" if keep
                         else "DELETE FROM collection_conversions WHERE id=?", (int(conversion_id),))
            conn.commit()
        finally:
            conn.close()

    def has_collection_conversion(self, definition_id: int) -> bool:
        conn = self._get_connection()
        try:
            return conn.execute("SELECT 1 FROM collection_conversions WHERE definition_id=? LIMIT 1",
                                (int(definition_id),)).fetchone() is not None
        finally:
            conn.close()

    def list_collection_conversions(self, ids=None) -> list:
        """The conversions that can be undone, newest first: the last one of
        each collection (the one before it comes up again once that's undone).
        A row still 'doing' was cut off half way, and can be undone too."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT c.*, d.kind AS kind_now, d.definition AS definition_now "
                "FROM collection_conversions c JOIN collection_definitions d ON d.id = c.definition_id "
                "WHERE c.id = (SELECT MAX(id) FROM collection_conversions WHERE definition_id = c.definition_id) "
                "ORDER BY c.id DESC").fetchall()
        finally:
            conn.close()
        want = None if ids is None else {int(i) for i in ids}
        out = []
        for r in rows:
            if want is not None and r["id"] not in want:
                continue
            d = dict(r)
            for key in ("before", "members", "after"):
                d[key] = json.loads(d[key])
            d["definition_now"] = self._parse_definition(d["definition_now"])
            out.append(d)
        return out

    def named_facet(self, media_type: str, field: str, name: str) -> str | None:
        """The studio, network, genre or director called ``name``, as the
        library writes it, or None."""
        table = {"studio": "studios", "network": "networks", "genre": "genres",
                 "director": "people"}[field]
        conn = self._get_connection()
        try:
            # people.name is indexed as written: any case would read all of them
            case = "" if table == "people" else " COLLATE NOCASE"
            r = conn.execute(f"SELECT name FROM {table} WHERE name = ?{case} LIMIT 1",
                             (name,)).fetchone()
            return r[0] if r else None
        finally:
            conn.close()

    def franchises_of(self, movie_ids) -> list:
        """The TMDB franchises of these movies, most of them first:
        [{collection_id, name, count}]. Those in none aren't in it."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT tmdb_collection_id AS collection_id, MAX(tmdb_collection_name) AS name, "
                "COUNT(*) AS count FROM movies WHERE id IN (SELECT value FROM json_each(?)) "
                "AND tmdb_collection_id IS NOT NULL AND tmdb_collection_id != 0 "
                "GROUP BY tmdb_collection_id ORDER BY count DESC, collection_id",
                (json.dumps([int(i) for i in movie_ids]),))]
        finally:
            conn.close()

    def franchise_owned_members(self, tmdb_collection_id: int) -> list:
        """Owned movies belonging to a TMDB franchise (movies only)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, server_source, server_id, tmdb_id, title, year, poster_url, "
                "rating, added_at, library_name, release_date FROM movies "
                "WHERE server_id IS NOT NULL AND TRIM(server_id) != '' "
                "AND tmdb_collection_id = ?", (int(tmdb_collection_id),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ── Preset-pack aggregates (Collection Studio "easy setup") ──────────────
    # Facet counts over the OWNED, ON-SERVER library — the same base condition
    # resolve_smart_members uses, so a preset entry's count equals what the
    # collection will actually contain after apply + sync.
    _ON_SERVER = "server_id IS NOT NULL AND TRIM(server_id) != ''"

    def collection_name_hints(self) -> dict:
        """The genres, studios and networks of the library by name, for telling
        what a collection called just that is about: {"genres": [...], ...}."""
        conn = self._get_connection()
        try:
            return {shelf: [r[0] for r in conn.execute(sql)] for shelf, sql in (
                ("genres", "SELECT name FROM genres"),
                ("studios", "SELECT DISTINCT studio FROM movies WHERE studio IS NOT NULL AND studio != ''"),
                ("networks", "SELECT DISTINCT network FROM shows WHERE network IS NOT NULL AND network != ''"))}
        except sqlite3.Error:
            logger.debug("collection_name_hints failed", exc_info=True)
            return {}
        finally:
            conn.close()

    def owned_genre_counts(self, media_type: str, limit: int = 60) -> list:
        """Genres across owned items with counts, busiest first —
        [{value, count}] for the Genres preset pack."""
        if media_type == "movie":
            link, owner, tbl = "movie_genres", "movie_id", "movies"
        elif media_type == "show":
            link, owner, tbl = "show_genres", "show_id", "shows"
        else:
            return []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                f"SELECT g.name AS v, COUNT(*) AS c FROM {link} lt "
                f"JOIN genres g ON g.id = lt.genre_id "
                f"JOIN {tbl} t ON t.id = lt.{owner} "
                f"WHERE t.server_id IS NOT NULL AND TRIM(t.server_id) != '' "
                f"GROUP BY g.name ORDER BY c DESC, g.name LIMIT ?", (int(limit),)).fetchall()
            return [{"value": r["v"], "count": r["c"]} for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def owned_decade_counts(self, media_type: str) -> list:
        """Owned items bucketed by decade — [{value: 1980, count}] newest first."""
        if media_type not in ("movie", "show"):
            return []
        tbl = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            rows = conn.execute(
                f"SELECT (year / 10) * 10 AS d, COUNT(*) AS c FROM {tbl} "
                f"WHERE {self._ON_SERVER} AND year IS NOT NULL AND year >= 1900 "
                f"GROUP BY d ORDER BY d DESC").fetchall()
            return [{"value": r["d"], "count": r["c"]} for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def owned_studio_counts(self, limit: int = 40) -> list:
        """Movie studios with owned counts, busiest first — [{value, count}]. Counts over
        the studios link table (ALL production companies per movie), so a movie counts for
        every company it was made by, not just its primary one."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT s.name AS v, COUNT(*) AS c FROM movie_studios ms "
                "JOIN studios s ON s.id = ms.studio_id "
                "JOIN movies m ON m.id = ms.movie_id "
                "WHERE m.server_id IS NOT NULL AND TRIM(m.server_id) != '' "
                "GROUP BY s.name ORDER BY c DESC, s.name LIMIT ?", (int(limit),)).fetchall()
            return [{"value": r["v"], "count": r["c"]} for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def owned_network_counts(self, limit: int = 40) -> list:
        """Show networks with owned counts, busiest first — [{value, count}]. Counts over the
        networks link table (ALL networks per show)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT n.name AS v, COUNT(*) AS c FROM show_networks sn "
                "JOIN networks n ON n.id = sn.network_id "
                "JOIN shows sh ON sh.id = sn.show_id "
                "WHERE sh.server_id IS NOT NULL AND TRIM(sh.server_id) != '' "
                "GROUP BY n.name ORDER BY c DESC, n.name LIMIT ?", (int(limit),)).fetchall()
            return [{"value": r["v"], "count": r["c"]} for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def count_smart_members(self, media_type: str, definition: dict) -> int:
        """COUNT of resolve_smart_members without materializing the rows — sizes
        the fixed preset entries (4K, Recently Added, …). Raises SmartFilterError
        for a bad definition, same as resolve."""
        from core.video.collections.smart_filter import compile_rules
        where, params = compile_rules(definition, media_type)
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            row = conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} "
                f"WHERE {self._ON_SERVER} AND {where}", params).fetchone()
            return int(row["c"] if row else 0)
        finally:
            conn.close()

    def search_owned_titles(self, media_type: str, query: str, limit: int = 10) -> list:
        """Owned, TMDB-matched items whose title matches — feeds the editor's
        include-override picker. Returns [{tmdb_id, title, year}]."""
        if media_type not in ("movie", "show") or not (query or "").strip():
            return []
        table = "movies" if media_type == "movie" else "shows"
        like = "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        conn = self._get_connection()
        try:
            rows = conn.execute(
                f"SELECT tmdb_id, title, year FROM {table} "
                f"WHERE {self._ON_SERVER} AND tmdb_id IS NOT NULL "
                f"AND title LIKE ? ESCAPE '\\' ORDER BY title LIMIT ?",
                (like, int(limit))).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def owned_titles_by_tmdb_ids(self, media_type: str, tmdb_ids) -> list:
        """Titles for override chips — [{tmdb_id, title, year}] for owned items."""
        rows = self.owned_by_tmdb_ids(media_type, tmdb_ids) if tmdb_ids else []
        return [{"tmdb_id": r.get("tmdb_id"), "title": r.get("title"), "year": r.get("year")}
                for r in rows]

    def find_library_ref_by_title(self, kind, title, year=None):
        """A library movie/show id matched by title (+ year for movies) — the
        fallback the live-activity click-through uses when the native server id
        doesn't line up. None when not owned."""
        if not title:
            return None
        table = "movies" if str(kind) == "movie" else "shows"
        conn = self._get_connection()
        try:
            if year:
                r = conn.execute(f"SELECT id FROM {table} WHERE title=? COLLATE NOCASE "
                                 "AND year=? LIMIT 1", (str(title), year)).fetchone()
                if r:
                    return r["id"]
            r = conn.execute(f"SELECT id FROM {table} WHERE title=? COLLATE NOCASE LIMIT 1",
                             (str(title),)).fetchone()
            return r["id"] if r else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def items_by_server_ids(self, server_ids, server_source=None) -> list:
        """Library items (movies + shows) matching the given native server ids —
        maps a server collection's membership back to our rows for adoption.
        Returns [{kind, id, tmdb_id, server_id, title}]."""
        ids = [str(s) for s in (server_ids or []) if str(s).strip()]
        if not ids:
            return []
        out = []
        conn = self._get_connection()
        try:
            for kind, table in (("movie", "movies"), ("show", "shows")):
                for i in range(0, len(ids), 400):        # chunk under SQLite's var cap
                    chunk = ids[i:i + 400]
                    ph = ", ".join("?" for _ in chunk)
                    sql = (f"SELECT id, tmdb_id, server_id, title FROM {table} "
                           f"WHERE server_id IN ({ph})")
                    args: list = list(chunk)
                    if server_source:
                        sql += " AND server_source=?"
                        args.append(server_source)
                    for r in conn.execute(sql, args):
                        out.append({"kind": kind, "id": r["id"], "tmdb_id": r["tmdb_id"],
                                    "server_id": str(r["server_id"]), "title": r["title"]})
            return out
        except sqlite3.Error:
            logger.exception("items_by_server_ids failed")
            return []
        finally:
            conn.close()

    def get_imdb_tmdb(self, imdb_id) -> dict | None:
        """Persisted tt→TMDB mapping (+ poster art), or None when never resolved."""
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT movie_tmdb, show_tmdb, movie_poster, show_poster "
                             "FROM imdb_tmdb_map WHERE imdb_id=?", (imdb_id,)).fetchone()
            return ({"movie": r["movie_tmdb"], "show": r["show_tmdb"],
                     "movie_poster": r["movie_poster"], "show_poster": r["show_poster"]}
                    if r else None)
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def put_imdb_tmdb(self, imdb_id, movie_tmdb, show_tmdb,
                      movie_poster=None, show_poster=None) -> None:
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO imdb_tmdb_map (imdb_id, movie_tmdb, show_tmdb, movie_poster, show_poster) "
                "VALUES (?,?,?,?,?) "
                "ON CONFLICT(imdb_id) DO UPDATE SET movie_tmdb=excluded.movie_tmdb, "
                "show_tmdb=excluded.show_tmdb, "
                "movie_poster=COALESCE(excluded.movie_poster, imdb_tmdb_map.movie_poster), "
                "show_poster=COALESCE(excluded.show_poster, imdb_tmdb_map.show_poster), "
                "updated_at=datetime('now')",
                (imdb_id, movie_tmdb, show_tmdb, movie_poster, show_poster))
            conn.commit()
        except sqlite3.Error:
            logger.exception("put_imdb_tmdb failed")
        finally:
            conn.close()

    def tmdb_by_library_imdb(self, imdb_id) -> dict:
        """{'movie': tmdb|None, 'show': tmdb|None} from the LIBRARY's own rows —
        a chart title you already own needs no network to map at all."""
        out = {"movie": None, "show": None}
        conn = self._get_connection()
        try:
            for kind, table in (("movie", "movies"), ("show", "shows")):
                r = conn.execute(f"SELECT tmdb_id FROM {table} "
                                 f"WHERE imdb_id=? AND tmdb_id IS NOT NULL LIMIT 1",
                                 (imdb_id,)).fetchone()
                if r:
                    out[kind] = r["tmdb_id"]
            return out
        except sqlite3.Error:
            return out
        finally:
            conn.close()

    # ── Collection sync ledger (managed-collection map + skip signature) ──────
    def get_collection_sync(self, definition_id: int) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT * FROM collection_sync WHERE definition_id=?",
                (int(definition_id),)).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def record_collection_sync(self, definition_id: int, *, server_source, server_id,
                               members_sig, member_count) -> bool:
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO collection_sync (definition_id, server_source, server_id, "
                "members_sig, member_count, synced_at) VALUES (?,?,?,?,?, datetime('now')) "
                "ON CONFLICT(definition_id) DO UPDATE SET server_source=excluded.server_source, "
                "server_id=excluded.server_id, members_sig=excluded.members_sig, "
                "member_count=excluded.member_count, synced_at=excluded.synced_at",
                (int(definition_id), server_source, server_id, members_sig, int(member_count)))
            conn.commit()
            return True
        except sqlite3.Error:
            logger.exception("record_collection_sync failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def delete_collection_sync(self, definition_id: int) -> None:
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM collection_sync WHERE definition_id=?", (int(definition_id),))
            conn.commit()
        except sqlite3.Error:
            logger.exception("delete_collection_sync failed for %s", definition_id)
        finally:
            conn.close()

    # ── what each collection holds, resolved ahead for the player ─────────────
    def record_collection_members(self, definition_id: int, *, media_type, member_ids,
                                  missing=0, def_updated_at=None, library_sig=None,
                                  error=None) -> bool:
        """save a resolve. an error keeps the last good members (a chart that
        failed to fetch tonight still has last night's titles) and only notes it."""
        conn = self._get_connection()
        try:
            if error:
                cur = conn.execute(
                    "UPDATE collection_members SET error=?, def_updated_at=?, library_sig=?, "
                    "resolved_at=datetime('now') WHERE definition_id=?",
                    (str(error)[:500], def_updated_at, library_sig, int(definition_id)))
                if cur.rowcount == 0:
                    conn.execute(
                        "INSERT INTO collection_members (definition_id, media_type, member_ids, "
                        "missing, def_updated_at, library_sig, error) VALUES (?,?,'[]',0,?,?,?)",
                        (int(definition_id), media_type, def_updated_at, library_sig,
                         str(error)[:500]))
            else:
                ids = [int(i) for i in (member_ids or []) if i is not None]
                conn.execute(
                    "INSERT INTO collection_members (definition_id, media_type, member_ids, "
                    "missing, def_updated_at, library_sig, error, resolved_at) "
                    "VALUES (?,?,?,?,?,?,NULL, datetime('now')) "
                    "ON CONFLICT(definition_id) DO UPDATE SET media_type=excluded.media_type, "
                    "member_ids=excluded.member_ids, missing=excluded.missing, "
                    "def_updated_at=excluded.def_updated_at, library_sig=excluded.library_sig, "
                    "error=NULL, resolved_at=excluded.resolved_at",
                    (int(definition_id), media_type, json.dumps(ids), int(missing or 0),
                     def_updated_at, library_sig))
            conn.commit()
            return True
        except sqlite3.Error:
            logger.exception("record_collection_members failed for %s", definition_id)
            return False
        finally:
            conn.close()

    def collection_shelves(self) -> list:
        """every collection definition with what it last resolved to, in one
        read: the player's collections answer never resolves anything itself.
        members is None for one that was never resolved."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT d.id, d.name, d.kind, d.media_type, d.definition, d.poster_url, "
                "d.summary, d.pinned, d.enabled, d.window_start, d.window_end, d.updated_at, "
                "d.sort_order, d.show_on_home, d.show_in_guide, "
                "d.art_source, d.server_art_url, d.server_art_composite, d.server_art_at, "
                "d.custom_poster_url, "
                "m.member_ids, m.missing, m.def_updated_at, m.library_sig, m.error, "
                "m.resolved_at "
                "FROM collection_definitions d "
                "LEFT JOIN collection_members m ON m.definition_id = d.id "
                "ORDER BY d.id").fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["definition"] = json.loads(d.get("definition") or "{}")
            except (TypeError, ValueError):
                d["definition"] = {}
            raw = d.pop("member_ids")
            try:
                d["members"] = json.loads(raw) if raw is not None else None
            except (TypeError, ValueError):
                d["members"] = None
            out.append(d)
        return out

    def library_signature(self) -> str:
        """a cheap fingerprint of what's on the server: changes when a title
        lands, leaves or gets its server id. smart collections redo on it."""
        conn = self._get_connection()
        try:
            parts = []
            for table in ("movies", "shows"):
                n, top = conn.execute(
                    f"SELECT COUNT(*), MAX(id) FROM {table} "
                    f"WHERE server_id IS NOT NULL AND TRIM(server_id) != ''").fetchone()
                parts.append(f"{n}:{top or 0}")
            return "|".join(parts)
        except sqlite3.Error:
            return ""
        finally:
            conn.close()

    def list_collection_syncs(self) -> list:
        """Every ledger row (+ its definition's name) — maps server collections
        back to the SoulSync definition that manages them, so the server-cleanup
        view can tell ours from foreign (e.g. old Kometa) collections."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT s.definition_id, s.server_source, s.server_id, s.member_count, "
                "s.synced_at, d.name AS definition_name "
                "FROM collection_sync s "
                "LEFT JOIN collection_definitions d ON d.id = s.definition_id").fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def overlay_sample_data(self, kind: str, item_id: int) -> dict | None:
        """Real badge values for one library item — the "load from a real title"
        source for the overlay editor's sample data. Raw values (e.g. resolution
        '2160p', ratings as numbers); the editor formats them for display."""
        kind = str(kind).lower()
        if kind in ("season", "episode"):
            return self._overlay_sample_sub(kind, item_id)
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return None
        conn = self._get_connection()
        try:
            _show_ratings = ", tvmaze_rating, anilist_score" if kind == "show" else ""
            _movie_only = ", tmdb_collection_name, tagline" if kind == "movie" else ""
            row = conn.execute(
                f"SELECT title, year, runtime_minutes, status, content_rating, "
                f"rating, imdb_rating, rt_rating, metacritic, trakt_rating{_show_ratings}{_movie_only}, subtitle_langs, streaming, mediastinger, awards, logo_url, "
                f"{'studio' if kind == 'movie' else 'network'} AS org, "
                f"(poster_url IS NOT NULL AND poster_url <> '') AS has_poster, "
                f"(backdrop_url IS NOT NULL AND backdrop_url <> '') AS has_backdrop "
                f"FROM {table} WHERE id=?", (int(item_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            out = {
                "title": d.get("title"), "year": d.get("year"),
                "runtime": d.get("runtime_minutes"),
                "status": self._overlay_status(conn, kind, int(item_id), d.get("status")),
                "status_raw": d.get("status"),
                "content_rating": d.get("content_rating"),
                "tmdb": d.get("rating"), "imdb": d.get("imdb_rating"),
                "rt": d.get("rt_rating"), "metacritic": d.get("metacritic"),
                "trakt": d.get("trakt_rating"),
                "tvmaze": d.get("tvmaze_rating"), "anilist": d.get("anilist_score"),
                "streaming": d.get("streaming"),
                "collection": d.get("tmdb_collection_name"),
                "tagline": d.get("tagline"),
                "mediastinger": d.get("mediastinger"), "awards": d.get("awards"),
                "studio": d.get("org") if kind == "movie" else None,
                "network": d.get("org") if kind == "show" else None,
                "logo_url": d.get("logo_url"),
                "subtitles": len(_subtitle_langs_list(d.get("subtitle_langs"))) or None,
                "resolution": None, "video_codec": None, "audio_codec": None, "source": None,
                "aspect": None,
                "season_count": None, "episode_count": None, "versions": None,
                "season_number": None, "episode_number": None, "episode_code": None,
            }
            # ALL of the item's genres, comma-joined — a Genre badge shows the
            # primary (first) one, while a "genre includes X" condition can match
            # any of them. Isolated so a genre hiccup can't null the whole payload.
            out["genre"] = None
            try:
                g_link, g_owner = ("movie_genres", "movie_id") if kind == "movie" else ("show_genres", "show_id")
                genres = self._genres_for(conn, g_link, g_owner, int(item_id))
                out["genre"] = ", ".join(genres) if genres else None
            except sqlite3.Error:
                logger.debug("overlay genre lookup failed for %s %s", kind, item_id, exc_info=True)
            # Best owned file drives the quality badges.
            _res_rank = ("CASE mf.resolution WHEN '2160p' THEN 4 WHEN '1080p' THEN 3 "
                         "WHEN '720p' THEN 2 ELSE 1 END DESC")
            if kind == "movie":
                mf = conn.execute(
                    "SELECT resolution, video_codec, audio_codec, release_source, aspect FROM media_files mf "
                    f"WHERE mf.movie_id=? ORDER BY {_res_rank}, mf.size_bytes DESC LIMIT 1",
                    (int(item_id),)).fetchone()
                vc = conn.execute("SELECT COUNT(*) AS n FROM media_files WHERE movie_id=?",
                                  (int(item_id),)).fetchone()
                out["versions"] = (vc["n"] if vc else 0) or None
            else:
                mf = conn.execute(
                    "SELECT resolution, video_codec, audio_codec, release_source, aspect FROM media_files mf "
                    "JOIN episodes e ON e.id=mf.episode_id WHERE e.show_id=? "
                    f"ORDER BY {_res_rank} LIMIT 1", (int(item_id),)).fetchone()
                counts = conn.execute(
                    "SELECT COUNT(DISTINCT season_number) AS seasons, COUNT(*) AS eps "
                    "FROM episodes WHERE show_id=?", (int(item_id),)).fetchone()
                if counts:
                    out["season_count"] = counts["seasons"]
                    out["episode_count"] = counts["eps"]
            if mf:
                m = dict(mf)
                out["resolution"] = m.get("resolution")
                out["video_codec"] = m.get("video_codec")
                out["audio_codec"] = m.get("audio_codec")
                out["source"] = m.get("release_source")
                out["aspect"] = m.get("aspect")
            out["has_poster"] = bool(d.get("has_poster"))
            out["has_backdrop"] = bool(d.get("has_backdrop"))
            return out
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("overlay_sample_data failed for %s %s", kind, item_id)
            return None
        finally:
            conn.close()

    @staticmethod
    def _overlay_status(conn, kind: str, item_id, raw):
        """the status word overlay conditions see (core/video/overlays/fields.
        canonical_status, #2490 #2493): the provider's raw status in one
        vocabulary, and for a show whether a season is airing right now, from
        its episodes' air dates. the stored status is never changed"""
        from datetime import date

        from core.video.overlays.fields import canonical_status
        if kind != "show" or not item_id:
            return canonical_status(raw, kind=kind)
        last = nxt = None
        try:
            today = date.today().isoformat()
            # the episode list first; the show's own last-aired date from the
            # provider covers a show whose list is thin. the next episode can
            # only come from the list (the airing calendar keeps it filled)
            row = conn.execute(
                "SELECT (SELECT MAX(air_date) FROM episodes WHERE show_id=? AND air_date <> '' "
                "        AND substr(air_date,1,10) <= ?) AS last_aired, "
                "       (SELECT MIN(air_date) FROM episodes WHERE show_id=? AND air_date <> '' "
                "        AND substr(air_date,1,10) > ?) AS next_airing, "
                "       (SELECT last_air_date FROM shows WHERE id=?) AS show_last",
                (int(item_id), today, int(item_id), today, int(item_id))).fetchone()
            if row:
                last, nxt = row[0], row[1]
                show_last = str(row[2] or "")[:10]
                if show_last and show_last <= today and (not last or show_last > str(last)[:10]):
                    last = show_last
        except sqlite3.Error:
            logger.debug("overlay status dates failed for show %s", item_id, exc_info=True)
        return canonical_status(raw, kind="show", last_aired=last, next_airing=nxt)

    @staticmethod
    def _empty_overlay_values() -> dict:
        """Full badge-value key set (all None) so a season/episode payload has the
        same shape as movie/show — the editor + compositor use .get(), but keeping
        parity avoids surprises."""
        return {k: None for k in (
            "title", "year", "runtime", "status", "status_raw", "content_rating",
            "tmdb", "imdb", "rt", "metacritic", "trakt", "tvmaze", "anilist",
            "streaming", "collection", "tagline", "mediastinger", "awards",
            "studio", "network", "logo_url", "subtitles",
            "resolution", "video_codec", "audio_codec", "source", "aspect",
            "season_count", "episode_count", "versions", "genre",
            "season_number", "episode_number", "episode_code",
            "has_poster", "has_backdrop")}

    def _overlay_sample_sub(self, kind: str, item_id: int) -> dict | None:
        """Badge values for a season or episode (the sub-item overlay scopes). A
        season inherits the show's content_rating/network; an episode adds its own
        number/code/air-year/rating and quality badges from its owned file."""
        conn = self._get_connection()
        try:
            if kind == "season":
                row = conn.execute(
                    "SELECT se.title, se.season_number, sh.title AS show_title, "
                    "sh.content_rating, sh.network, sh.year, sh.id AS show_id, sh.status AS show_status, "
                    "(SELECT COUNT(*) FROM episodes e WHERE e.season_id = se.id) AS episode_count, "
                    "(se.poster_url IS NOT NULL AND se.poster_url <> '') AS has_poster "
                    "FROM seasons se JOIN shows sh ON sh.id = se.show_id WHERE se.id=?",
                    (int(item_id),)).fetchone()
                if not row:
                    return None
                d = dict(row)
                out = self._empty_overlay_values()
                out.update({
                    "title": d.get("show_title"),
                    "season_number": d.get("season_number"),
                    "episode_count": d.get("episode_count") or None,
                    "content_rating": d.get("content_rating"),
                    "network": d.get("network"), "year": d.get("year"),
                    "has_poster": bool(d.get("has_poster")),
                    # a season shows its show's status (the editor offers it)
                    "status": self._overlay_status(conn, "show", d.get("show_id"), d.get("show_status")),
                    "status_raw": d.get("show_status"),
                })
                return out
            # episode
            row = conn.execute(
                "SELECT e.title, e.season_number, e.episode_number, e.air_date, "
                "e.runtime_minutes, e.rating, sh.title AS show_title, sh.content_rating, sh.network, "
                "(e.still_url IS NOT NULL AND e.still_url <> '') AS has_poster "
                "FROM episodes e JOIN shows sh ON sh.id = e.show_id WHERE e.id=?",
                (int(item_id),)).fetchone()
            if not row:
                return None
            d = dict(row)
            sn, en = d.get("season_number"), d.get("episode_number")
            code = ("S%dE%d" % (int(sn), int(en))) if sn is not None and en is not None else None
            ad = str(d.get("air_date") or "")
            year = int(ad[:4]) if len(ad) >= 4 and ad[:4].isdigit() else None
            mf = conn.execute(
                "SELECT resolution, video_codec, audio_codec, release_source, aspect "
                "FROM media_files WHERE episode_id=? ORDER BY size_bytes DESC LIMIT 1",
                (int(item_id),)).fetchone()
            out = self._empty_overlay_values()
            out.update({
                "title": d.get("title"),
                "season_number": sn, "episode_number": en, "episode_code": code,
                "runtime": d.get("runtime_minutes"), "tmdb": d.get("rating"),
                "content_rating": d.get("content_rating"), "network": d.get("network"),
                "year": year, "has_poster": bool(d.get("has_poster")),
            })
            if mf:
                m = dict(mf)
                out["resolution"] = m.get("resolution")
                out["video_codec"] = m.get("video_codec")
                out["audio_codec"] = m.get("audio_codec")
                out["source"] = m.get("release_source")
                out["aspect"] = m.get("aspect")
            return out
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("overlay_sample_data (sub) failed for %s %s", kind, item_id)
            return None
        finally:
            conn.close()

    # ── overlay apply: assignment (template → scope) + ledger ─────────────────
    def get_overlay_assignments(self) -> dict:
        """{'movie': {template_id, enabled, template_name}, 'show': {...}} — which
        template the apply pipeline burns onto each library scope."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT a.scope, a.template_id, a.enabled, a.filter, t.name AS template_name "
                "FROM overlay_assignment a LEFT JOIN overlay_templates t ON t.id = a.template_id").fetchall()
            out = {}
            for r in rows:
                d = dict(r)
                out[d["scope"]] = {"template_id": d["template_id"], "enabled": bool(d["enabled"]),
                                   "template_name": d["template_name"],
                                   "filter": self._parse_definition(d.get("filter")) or None}
            return out
        finally:
            conn.close()

    def set_overlay_assignment(self, scope: str, template_id, enabled: bool,
                               filter_definition=None) -> bool:
        if scope not in ("movie", "show", "season", "episode"):
            return False
        raw = (json.dumps(filter_definition)
               if isinstance(filter_definition, dict) and filter_definition.get("rules")
               else None)
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO overlay_assignment (scope, template_id, enabled, filter, updated_at) "
                "VALUES (?,?,?,?,datetime('now')) ON CONFLICT(scope) DO UPDATE SET "
                "template_id=excluded.template_id, enabled=excluded.enabled, "
                "filter=excluded.filter, updated_at=datetime('now')",
                (scope, template_id, 1 if enabled else 0, raw))
            conn.commit()
            return True
        except sqlite3.Error:
            logger.exception("set_overlay_assignment failed for %s", scope)
            return False
        finally:
            conn.close()

    def record_overlay_apply(self, kind: str, item_id: int, template_id,
                             base_sha=None, values_sig=None, plex_poster_key=None) -> None:
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO overlay_apply (kind, item_id, template_id, base_sha, values_sig, "
                "plex_poster_key, applied_at) "
                "VALUES (?,?,?,?,?,?,datetime('now')) ON CONFLICT(kind, item_id) DO UPDATE SET "
                "template_id=excluded.template_id, base_sha=excluded.base_sha, "
                "values_sig=excluded.values_sig, plex_poster_key=excluded.plex_poster_key, "
                "applied_at=datetime('now')",
                (kind, int(item_id), template_id, base_sha, values_sig, plex_poster_key))
            conn.commit()
        except sqlite3.Error:
            logger.exception("record_overlay_apply failed for %s %s", kind, item_id)
        finally:
            conn.close()

    def get_overlay_apply(self, kind: str, item_id: int) -> dict | None:
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT kind, item_id, template_id, base_sha, values_sig, plex_poster_key, applied_at "
                "FROM overlay_apply WHERE kind=? AND item_id=?", (kind, int(item_id))).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    def delete_overlay_apply(self, kind: str, item_id: int) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM overlay_apply WHERE kind=? AND item_id=?", (kind, int(item_id)))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    def overlay_scope_items(self, scope: str, server_source=None,
                            filter_definition=None) -> list:
        """[{id, title}] for every on-server item in a scope — the apply targets
        (only items with a server_id can receive a pushed poster). Seasons/episodes
        inherit their show's server_source (seasons don't store one).

        ``filter_definition`` (smart-rule JSON, same language as collections)
        narrows the targets; for seasons/episodes it filters the PARENT SHOW
        ("only anime shows get episode overlays"). Raises SmartFilterError on a
        bad filter — the caller skips the scope rather than mis-applying."""
        scope = str(scope).lower()
        fwhere, fparams = "", []
        if filter_definition and (filter_definition.get("rules") or []):
            from core.video.collections.smart_filter import compile_rules
            kind = "movie" if scope == "movie" else "show"
            fwhere, fparams = compile_rules(filter_definition, kind)
        conn = self._get_connection()
        try:
            if scope == "season":
                # not on a server yet (an ss: id): nowhere to push a poster
                where = ["seasons.server_id IS NOT NULL", "seasons.server_id <> ''",
                         "seasons.server_id NOT LIKE 'ss:%'", "COALESCE(shows.server_id,'') NOT LIKE 'ss:%'"]
                params = []
                if server_source:
                    where.append("shows.server_source = ?")
                    params.append(server_source)
                if fwhere:
                    where.append(fwhere)
                    params.extend(fparams)
                rows = conn.execute(
                    "SELECT seasons.id AS id, "
                    "COALESCE(shows.title,'') || ' — ' "
                    "|| COALESCE(NULLIF(seasons.title,''), 'Season ' || seasons.season_number) AS title "
                    "FROM seasons JOIN shows ON shows.id = seasons.show_id "
                    f"WHERE {' AND '.join(where)} "
                    "ORDER BY COALESCE(shows.sort_title, shows.title) COLLATE NOCASE, seasons.season_number",
                    params).fetchall()
                return [dict(r) for r in rows]
            if scope == "episode":
                where = ["episodes.server_id IS NOT NULL", "episodes.server_id <> ''",
                         "episodes.server_id NOT LIKE 'ss:%'", "COALESCE(shows.server_id,'') NOT LIKE 'ss:%'"]
                params = []
                if server_source:
                    where.append("episodes.server_source = ?")
                    params.append(server_source)
                if fwhere:
                    where.append(fwhere)
                    params.extend(fparams)
                rows = conn.execute(
                    "SELECT episodes.id AS id, "
                    "COALESCE(shows.title,'') || ' — S' || episodes.season_number || 'E' || episodes.episode_number "
                    "|| CASE WHEN episodes.title IS NOT NULL AND episodes.title <> '' THEN ' ' || episodes.title ELSE '' END AS title "
                    "FROM episodes JOIN shows ON shows.id = episodes.show_id "
                    f"WHERE {' AND '.join(where)} "
                    "ORDER BY COALESCE(shows.sort_title, shows.title) COLLATE NOCASE, episodes.season_number, episodes.episode_number",
                    params).fetchall()
                return [dict(r) for r in rows]
            table = {"movie": "movies", "show": "shows"}.get(scope)
            if not table:
                return []
            # a title soulsync placed that no server has scanned yet (ss:, every
            # title of a disk-only library) has nowhere to push a poster
            where = [f"{table}.server_id IS NOT NULL", f"{table}.server_id <> ''",
                     f"{table}.server_id NOT LIKE 'ss:%'"]
            params = []
            if server_source:
                where.append(f"{table}.server_source = ?")
                params.append(server_source)
            if fwhere:
                where.append(fwhere)
                params.extend(fparams)
            rows = conn.execute(
                f"SELECT id, title FROM {table} WHERE {' AND '.join(where)} "
                f"ORDER BY COALESCE(sort_title, title) COLLATE NOCASE", params).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def overlay_applied_ids(self, kind: str) -> set:
        """Item ids with a live overlay ledger row for a kind — the restore pass
        diffs these against the current (filtered) targets."""
        conn = self._get_connection()
        try:
            return {r["item_id"] for r in conn.execute(
                "SELECT item_id FROM overlay_apply WHERE kind=?", (kind,))}
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def overlay_applied_count(self, template_id=None) -> int:
        conn = self._get_connection()
        try:
            if template_id is None:
                r = conn.execute("SELECT COUNT(*) FROM overlay_apply").fetchone()
            else:
                r = conn.execute("SELECT COUNT(*) FROM overlay_apply WHERE template_id=?", (template_id,)).fetchone()
            return r[0] if r else 0
        finally:
            conn.close()

    # ── detail payloads (drill-in pages) ──────────────────────────────────────
    @staticmethod
    def _genres_for(conn, link_table: str, owner_col: str, owner_id: int) -> list:
        rows = conn.execute(
            f"SELECT g.name FROM {link_table} lt JOIN genres g ON g.id = lt.genre_id "
            f"WHERE lt.{owner_col}=? ORDER BY g.name", (owner_id,)).fetchall()
        return [r["name"] for r in rows]

    def show_detail(self, show_id: int, watcher=None, *, guide=False) -> dict | None:
        """Full TV-show detail: the show + its seasons → episodes tree, with
        owned/total roll-ups. Drives the (isolated) video show-detail page.
        ``watcher``: whose watch state to read (see _watch_cols)."""
        join, pc, lv, vo = _watch_cols("e", "episode", watcher)
        conn = self._get_connection()
        try:
            show = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
            if not show:
                return None
            if not guide:
                genres = self._genres_for(conn, "show_genres", "show_id", show_id)
                credits = self._credits_for(conn, "show_id", show_id)
                seasons = conn.execute(
                    "SELECT id, season_number, title, overview, "
                    "(poster_url IS NOT NULL AND poster_url<>'') AS has_poster "
                    "FROM seasons WHERE show_id=? ORDER BY season_number", (show_id,)).fetchall()
            # the same show split in two by the media server (Plex keeps
            # "Big Brother (AU)" and "Big.Brother.(AU)" on two drives as two
            # shows): one tmdb id, two rows. each page counts the other's
            # episodes as owned and plays them from there (Dec 5: season 16
            # read as all missing on the copy that held season 17)
            siblings = []
            if show["tmdb_id"]:
                siblings = [r[0] for r in conn.execute(
                    "SELECT id FROM shows WHERE tmdb_id=? AND id<>?",
                    (show["tmdb_id"], show_id)).fetchall()]
            ids = [show_id] + siblings
            marks = ",".join("?" * len(ids))
            if guide:
                # Marathons use the same sibling selection as the detail
                # page but need no watch state or per-episode file queries.
                from database.packed_rows import packed_dicts
                rows = packed_dicts(conn,
                    "SELECT id, show_id, season_number, episode_number, title, runtime_minutes, has_file "
                    f"FROM episodes WHERE show_id IN ({marks}) "  # noqa: S608
                    "ORDER BY season_number, episode_number", tuple(ids))
            else:
                rows = conn.execute(
                    "SELECT e.id, e.show_id, e.season_number, e.episode_number, e.title, e.overview, e.air_date, "
                    "e.runtime_minutes, e.rating, e.monitored, e.has_file, e.added_at, "
                    f"{pc} AS play_count, {lv} AS last_viewed_at, {vo} AS view_offset_ms, "
                    "(e.still_url IS NOT NULL AND e.still_url<>'') AS has_still, "
                    # A server may hold several COPIES of one episode — surface them.
                    "(SELECT COUNT(*) FROM media_files f WHERE f.episode_id=e.id) AS versions, "
                    "(SELECT f.resolution FROM media_files f WHERE f.episode_id=e.id "
                    "  ORDER BY f.size_bytes DESC LIMIT 1) AS resolution "
                    f"FROM episodes e{join} WHERE e.show_id IN ({marks}) "  # noqa: S608 - placeholders only
                    "ORDER BY e.season_number, e.episode_number", tuple(ids)).fetchall()
        finally:
            conn.close()

        # one row per (season, episode): this show's own, unless only another
        # copy has the file
        picked: dict = {}
        for r in rows:
            key = (r["season_number"], r["episode_number"])
            cur = picked.get(key)
            if cur is None:
                picked[key] = r
                continue
            mine_first = cur["show_id"] == show_id
            if r["has_file"] and not cur["has_file"]:
                picked[key] = r
            elif not cur["has_file"] and not r["has_file"] and not mine_first and r["show_id"] == show_id:
                picked[key] = r
        eps = sorted(picked.values(), key=lambda r: (r["season_number"], r["episode_number"]))

        by_season: dict = {}
        if guide:
            for e in eps:
                if e["has_file"]:
                    by_season.setdefault(e["season_number"], []).append({
                        "id": e["id"], "episode_number": e["episode_number"],
                        "title": e["title"], "runtime_minutes": e["runtime_minutes"], "owned": True})
            return {"id": show["id"], "title": show["title"], "tmdb_id": show["tmdb_id"],
                    "content_rating": show["content_rating"], "has_poster": bool(show["poster_url"]),
                    "seasons": [{"season_number": no, "episodes": items} for no, items in by_season.items()]}

        for e in eps:
            by_season.setdefault(e["season_number"], []).append({
                "id": e["id"], "episode_number": e["episode_number"],
                "title": e["title"], "overview": e["overview"], "air_date": e["air_date"],
                "runtime_minutes": e["runtime_minutes"], "rating": e["rating"],
                "has_still": bool(e["has_still"]),
                "monitored": bool(e["monitored"]), "owned": bool(e["has_file"]),
                "versions": e["versions"], "resolution": e["resolution"],
                # Continue Watching: server watch state (scanned per episode)
                "watched": (e["play_count"] or 0) > 0,
                "last_viewed_at": e["last_viewed_at"],
                "view_offset_ms": e["view_offset_ms"] or 0,
                "added_at": e["added_at"],   # NEW badge (freshly landed on the server)
            })

        # Seasons declared in the seasons table, plus any season numbers that only
        # exist via episodes (defensive — a show with episodes but no season row).
        season_nums = [s["season_number"] for s in seasons]
        season_meta = {s["season_number"]: s for s in seasons}
        for num in by_season:
            if num not in season_meta:
                season_nums.append(num)
        out_seasons = []
        for num in sorted(set(season_nums)):
            ep_list = by_season.get(num, [])
            owned = sum(1 for e in ep_list if e["owned"])
            meta = season_meta.get(num)
            out_seasons.append({
                "id": meta["id"] if meta else None,    # needed for the season poster proxy
                "season_number": num,
                "title": (meta["title"] if meta else None) or (
                    "Specials" if num == 0 else "Season %d" % num),
                "overview": meta["overview"] if meta else None,
                "has_poster": bool(meta["has_poster"]) if meta else False,
                "episode_total": len(ep_list),
                "episode_owned": owned,
                # how much of the season the drain is still hunting — the season
                # bar's monitor toggle reads this to know which way to flip.
                "episode_monitored": sum(1 for e in ep_list if e["monitored"]),
                "episodes": ep_list,
            })

        # the show's own numbers leave the specials out: a complete show read as
        # one with episodes missing (#3031). one that is nothing but specials
        # counts those, there is nothing else to say about it
        specials = [e for e in eps if e["season_number"] == 0]
        counted = [e for e in eps if e["season_number"] != 0] or specials
        extra = specials if counted is not specials else []
        total = len(counted)
        owned_total = sum(1 for e in counted if e["has_file"])
        if watcher is None:
            # the server's own count has the watched specials in it
            watched_eps = max(0, (show["watched_episodes"] or 0)
                              - sum(1 for e in extra if (e["play_count"] or 0) > 0))
        else:
            watched_eps = sum(1 for e in counted if (e["play_count"] or 0) > 0)
        return {
            "kind": "show", "id": show["id"], "title": show["title"], "year": show["year"],
            "sort_title": show["sort_title"],
            "quality_profile_id": show["quality_profile_id"] or 0,
            "series_type": show["series_type"] or "standard",
            # per-title acquisition overrides, so the manage panel renders what
            # is actually set rather than a blank form
            **self.title_overrides("show", show["id"]),
            "locked_fields": sorted(self._parse_locked(show["locked_fields"])),
            "watched": watched_eps >= total > 0,
            "watched_episodes": watched_eps,   # raw count for "N of M watched"
            # Enriched-but-never-surfaced facts (detail BIC P3)
            "awards": show["awards"],
            "mediastinger": bool(show["mediastinger"] or 0),
            "overview": show["overview"], "status": show["status"], "network": show["network"],
            "content_rating": show["content_rating"], "runtime_minutes": show["runtime_minutes"],
            "tagline": show["tagline"], "rating": show["rating"],
            "first_air_date": show["first_air_date"], "last_air_date": show["last_air_date"],
            "imdb_rating": show["imdb_rating"], "rt_rating": show["rt_rating"],
            "metacritic": show["metacritic"],
            "trakt_rating": show["trakt_rating"], "trakt_votes": show["trakt_votes"],
            "tvmaze_rating": show["tvmaze_rating"],
            "anilist_score": show["anilist_score"],
            "anime": self.anime_summary("show", show["id"]),
            "wikidata_url": show["wikidata_url"],
            "genres": genres, "cast": credits["cast"], "crew": credits["crew"],
            "tmdb_id": show["tmdb_id"], "tvdb_id": show["tvdb_id"], "imdb_id": show["imdb_id"],
            "has_poster": bool(show["poster_url"]), "has_backdrop": bool(show["backdrop_url"]),
            "logo": show["logo_url"],
            "subtitle_langs": _subtitle_langs_list(show["subtitle_langs"]),
            "episodes_synced": bool(show["episodes_synced"]),
            "monitored": bool(show["monitored"]),
            "season_count": len(out_seasons),
            "episode_total": total, "episode_owned": owned_total,
            "special_total": len(extra), "special_owned": sum(1 for e in extra if e["has_file"]),
            "seasons": out_seasons,
            # Continue Watching: the episode to play next (None until something
            # has actually been watched — a fresh show has no 'continue' story)
            "next_up": self.show_next_up(show_id, watcher=watcher),
        }

    def show_next_up(self, show_id: int, watcher=None) -> dict | None:
        """The episode to watch NEXT (the Netflix 'Next Up' slot): the most
        recently started-but-unfinished OWNED episode wins (resume), else the
        first unwatched owned episode AFTER the one watched most recently (how
        plex's on deck reads: a skipped season 1 never drags you back to S1 E1),
        else the first unwatched owned episode in airing order (specials sort last).
        Returns None when nothing is owned, nothing has been watched yet, or
        everything owned is already watched — the hero CTA then stays a plain
        'Play on <server>'. ``watcher``: whose watch state (see _watch_cols)."""
        join, pc, lv, vo = _watch_cols("e", "episode", watcher)
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT e.id, e.season_number, e.episode_number, e.title, e.server_id, "
                f"{vo} AS view_offset_ms, e.runtime_minutes, {pc} AS play_count, "
                f"{lv} AS last_viewed_at "
                f"FROM episodes e{join} WHERE e.show_id=? AND e.has_file=1 "
                "ORDER BY (e.season_number=0), e.season_number, e.episode_number",
                (show_id,)).fetchall()
        finally:
            conn.close()
        return _next_up_of(rows)

    def _next_ups(self, conn, show_ids, watcher=None) -> dict:
        """{show id: show_next_up(show id)} for these shows, plus each next
        episode's still_url, from one read (#2816: one connection and one
        query a show was a hundred of each, each row waiting for the GIL
        next to the music side's busy threads)"""
        ids = [int(i) for i in show_ids]
        if not ids:
            return {}
        from database.packed_rows import packed_rows
        join, pc, lv, vo = _watch_cols("e", "episode", watcher)
        names = ("id", "season_number", "episode_number", "title", "server_id", "view_offset_ms",
                 "runtime_minutes", "play_count", "last_viewed_at", "still_url")
        by_show: dict = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            for r in packed_rows(conn,
                    "SELECT e.show_id, e.id, e.season_number, e.episode_number, e.title, e.server_id, "
                    f"{vo}, e.runtime_minutes, {pc}, {lv}, e.still_url "
                    f"FROM episodes e{join} WHERE e.show_id IN ({','.join('?' * len(chunk))}) "
                    "AND e.has_file=1", chunk):
                by_show.setdefault(r[0], []).append(dict(zip(names, r[1:], strict=True)))
        out = {}
        for show_id, rows in by_show.items():
            rows.sort(key=lambda x: (x["season_number"] == 0, x["season_number"], x["episode_number"]))
            nxt = _next_up_of(rows)
            if nxt:
                nxt["still_url"] = next((x["still_url"] for x in rows if x["id"] == nxt["episode_id"]), None)
                out[show_id] = nxt
        return out

    def set_monitored(self, kind: str, item_id: int, monitored: bool) -> bool:
        """Toggle the 'follow/watchlist' flag on a movie or show. Returns True if a
        row was updated."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE {table} SET monitored=? WHERE id=?",
                               (1 if monitored else 0, item_id))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def set_hands_off(self, kind: str, item_id: int, on: bool) -> bool:
        """the padlock on a movie or show: automation leaves it and its files
        alone. True when a row changed hands."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE {table} SET hands_off=? WHERE id=?",
                               (1 if on else 0, int(item_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def is_hands_off(self, kind: str, item_id) -> bool:
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table or item_id is None:
            return False
        conn = self._get_connection()
        try:
            row = conn.execute(f"SELECT hands_off FROM {table} WHERE id=?",
                               (int(item_id),)).fetchone()
            return bool(row and row[0])
        except (sqlite3.Error, TypeError, ValueError):
            return False
        finally:
            conn.close()

    def finding_is_held(self, finding: dict) -> bool:
        """a maintenance finding names a padlocked title. findings filed before
        the padlock went on stay in the list until the next scan clears them,
        and a fix must not act on one. reads whatever the finding carries:
        movie / show / episode / file ids, else a tmdb id."""
        if not finding:
            return False
        movies, shows, episodes, files, movie_tmdb, show_tmdb = set(), set(), set(), set(), set(), set()
        is_movie = str(finding.get("entity_type") or "") == "movie"

        def num(v):
            try:
                return int(v)
            except (TypeError, ValueError):
                return None

        def walk(node):
            if isinstance(node, list):
                for x in node:
                    walk(x)
                return
            if not isinstance(node, dict):
                return
            scope = str(node.get("scope") or node.get("kind") or "")
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value)
                    continue
                n = num(value)
                if n is None:
                    continue
                if key == "movie_id":
                    movies.add(n)
                elif key == "show_id":
                    shows.add(n)
                elif key == "episode_id":
                    episodes.add(n)
                elif key == "file_id":
                    files.add(n)
                elif key == "show_tmdb_id":
                    show_tmdb.add(n)
                elif key == "tmdb_id":
                    (movie_tmdb if (scope == "movie" or (not scope and is_movie)) else show_tmdb).add(n)
                elif key == "item_id":
                    (movies if scope == "movie" else episodes if scope == "episode" else set()).add(n)

        walk(finding.get("details") or {})
        conn = self._get_connection()
        try:
            def any_row(sql, ids):
                ids = sorted(ids)
                return bool(ids) and conn.execute(
                    sql % ",".join("?" * len(ids)), ids).fetchone() is not None
            return (
                any_row("SELECT 1 FROM movies WHERE hands_off=1 AND id IN (%s)", movies)
                or any_row("SELECT 1 FROM shows WHERE hands_off=1 AND id IN (%s)", shows)
                or any_row("SELECT 1 FROM movies WHERE hands_off=1 AND tmdb_id IN (%s)", movie_tmdb)
                or any_row("SELECT 1 FROM shows WHERE hands_off=1 AND tmdb_id IN (%s)", show_tmdb)
                or any_row("SELECT 1 FROM episodes e JOIN shows s ON s.id=e.show_id "
                           "WHERE s.hands_off=1 AND e.id IN (%s)", episodes)
                or any_row("SELECT 1 FROM media_files f LEFT JOIN movies m ON m.id=f.movie_id "
                           "LEFT JOIN episodes e ON e.id=f.episode_id LEFT JOIN shows s ON s.id=e.show_id "
                           "WHERE (m.hands_off=1 OR s.hands_off=1) AND f.id IN (%s)", files))
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    def hands_off_ids(self) -> set:
        """{(kind, library id)} of every padlocked movie and show, one read"""
        conn = self._get_connection()
        try:
            return {(kind, int(r[0])) for kind, table in (("movie", "movies"), ("show", "shows"))
                    for r in conn.execute(f"SELECT id FROM {table} WHERE hands_off=1")}
        except sqlite3.Error:
            return set()
        finally:
            conn.close()

    def hands_off_tmdb_ids(self) -> dict:
        """{'movie': {tmdb ids}, 'show': {tmdb ids}} of the padlocked titles"""
        out = {"movie": set(), "show": set()}
        conn = self._get_connection()
        try:
            for kind, table in (("movie", "movies"), ("show", "shows")):
                out[kind] = {int(r[0]) for r in conn.execute(
                    f"SELECT tmdb_id FROM {table} WHERE hands_off=1 AND tmdb_id IS NOT NULL")}
        except sqlite3.Error:
            pass
        finally:
            conn.close()
        return out

    def set_episode_monitored(self, show_tmdb_id, season_number, episode_number,
                              monitored: bool) -> int:
        """Flip 'monitored' on ONE episode, addressed the way the calendar knows
        it: by the show's tmdb id plus season/episode. The calendar never has the
        local episode row id, and looking one up client-side just to say "stop
        hunting this" would be a round trip for nothing."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE episodes SET monitored=? WHERE season_number=? AND episode_number=? "
                "AND show_id IN (SELECT id FROM shows WHERE tmdb_id=?)",
                (1 if monitored else 0, int(season_number), int(episode_number),
                 int(show_tmdb_id)))
            if int(season_number) == 0 and cur.rowcount:
                # a special set by hand: this show's Specials are the user's
                # now, so the 'Monitor Specials' setting leaves them alone
                # (#2017 follow-up; turning it back on re-monitored this one)
                conn.execute(
                    "UPDATE seasons SET monitor_locked=1 WHERE season_number=0 "
                    "AND show_id IN (SELECT id FROM shows WHERE tmdb_id=?)", (int(show_tmdb_id),))
            conn.commit()
            return int(cur.rowcount or 0)
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("set_episode_monitored failed")
            return 0
        finally:
            conn.close()

    def set_season_monitored(self, show_id: int, season_number: int, monitored: bool) -> int:
        """Monitor or unmonitor one season: the season row (what the Your
        library tab shows, and what episodes added later inherit) and every
        episode in it (what the hunts read). The season is marked as set by
        hand. Returns how many episode rows moved."""
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE seasons SET monitored=?, monitor_locked=1 WHERE show_id=? AND season_number=?",
                (1 if monitored else 0, int(show_id), int(season_number)))
            cur = conn.execute(
                "UPDATE episodes SET monitored=? WHERE show_id=? AND season_number=?",
                (1 if monitored else 0, int(show_id), int(season_number)))
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            logger.exception("set_season_monitored failed")
            return 0
        finally:
            conn.close()

    def set_episodes_monitored(self, show_id: int, episode_ids, monitored: bool) -> int:
        """monitor or unmonitor a picked set of one show's episodes, by row
        id (the show page has them). a special set by hand makes the show's
        Specials the user's own, like the single flip. returns rows moved."""
        try:
            ids = sorted({int(i) for i in (episode_ids or [])})
        except (TypeError, ValueError):
            return 0
        if not ids:
            return 0
        conn = self._get_connection()
        try:
            moved = 0
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                marks = ",".join("?" * len(chunk))
                cur = conn.execute(
                    f"UPDATE episodes SET monitored=? WHERE show_id=? AND id IN ({marks})",
                    [1 if monitored else 0, int(show_id), *chunk])
                moved += int(cur.rowcount or 0)
                if conn.execute(
                        f"SELECT 1 FROM episodes WHERE show_id=? AND season_number=0 "
                        f"AND id IN ({marks}) LIMIT 1", [int(show_id), *chunk]).fetchone():
                    conn.execute("UPDATE seasons SET monitor_locked=1 WHERE season_number=0 "
                                 "AND show_id=?", (int(show_id),))
            conn.commit()
            return moved
        except sqlite3.Error:
            logger.exception("set_episodes_monitored failed")
            return 0
        finally:
            conn.close()

    def file_episodes(self, file_ids) -> dict:
        """{file id: (show id, episode id)} for the episode files among these"""
        try:
            ids = sorted({int(i) for i in (file_ids or [])})
        except (TypeError, ValueError):
            return {}
        out: dict = {}
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                for r in conn.execute(
                        "SELECT f.id, e.show_id, e.id FROM media_files f JOIN episodes e "
                        f"ON e.id = f.episode_id WHERE f.id IN ({','.join('?' * len(chunk))})",
                        chunk):
                    out[int(r[0])] = (int(r[1]), int(r[2]))
        except sqlite3.Error:
            logger.exception("file_episodes failed")
        finally:
            conn.close()
        return out

    def episodes_left_without_files(self, episode_ids) -> list:
        """the ones among these episodes that have no file on record now"""
        try:
            ids = sorted({int(i) for i in (episode_ids or [])})
        except (TypeError, ValueError):
            return []
        out: list = []
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                out.extend(int(r[0]) for r in conn.execute(
                    "SELECT e.id FROM episodes e WHERE e.id IN "
                    f"({','.join('?' * len(chunk))}) AND NOT EXISTS "
                    "(SELECT 1 FROM media_files f WHERE f.episode_id = e.id)", chunk))
        except sqlite3.Error:
            logger.exception("episodes_left_without_files failed")
        finally:
            conn.close()
        return out

    _MONITOR_SPECIALS_KEY = "monitor_specials"

    @classmethod
    def _apply_specials_policy(cls, conn, show_id=None) -> int:
        """Bring Specials (season 0) in line with the 'Monitor Specials'
        setting, for one show or (None) every show. Off: season 0 is
        unmonitored, its episodes too. On: the ones this setting turned off
        are monitored again. Left alone either way: a Specials season the user
        set by hand (monitor_locked), and a show with nothing but specials
        (Critical Role-style shows, where season 0 IS the show). Runs inside
        the caller's transaction; returns how many seasons moved."""
        row = conn.execute("SELECT value FROM video_settings WHERE key = ?",
                           (cls._MONITOR_SPECIALS_KEY,)).fetchone()
        want = 0 if (row is not None and str(row[0]) == "0") else 1
        where = ("season_number = 0 AND monitor_locked = 0 AND monitored != ? "
                 "AND EXISTS (SELECT 1 FROM seasons r WHERE r.show_id = seasons.show_id "
                 "AND r.season_number > 0)")
        params = [want]
        if show_id is not None:
            where += " AND show_id = ?"
            params.append(int(show_id))
        shows = [r[0] for r in conn.execute(
            f"SELECT show_id FROM seasons WHERE {where}", params).fetchall()]
        if not shows:
            return 0
        marks = ",".join("?" * len(shows))
        conn.execute(f"UPDATE seasons SET monitored = ? WHERE season_number = 0 "
                     f"AND show_id IN ({marks})", [want, *shows])
        conn.execute(f"UPDATE episodes SET monitored = ? WHERE season_number = 0 "
                     f"AND show_id IN ({marks})", [want, *shows])
        return len(shows)

    def apply_specials_policy(self, show_id=None) -> int:
        """Public wrapper: own connection + commit (the setting's save runs it
        for every show)."""
        conn = self._get_connection()
        try:
            n = self._apply_specials_policy(conn, show_id)
            conn.commit()
            if n:
                logger.info("monitor specials: %d show(s) changed", n)
            return n
        except sqlite3.Error:
            conn.rollback()
            logger.exception("apply_specials_policy failed")
            return 0
        finally:
            conn.close()

    def set_watch_state(self, kind: str, item_id: int, watched: bool, watcher=None) -> bool:
        """Reflect a played/unplayed toggle locally (the server push happens in
        core.video.metadata) so 'watched' smart rules react without waiting for
        the next scan. Movies flip play_count; shows set watched_episodes to the
        full episode count (matching what the server does on markPlayed).

        ``watcher`` set: the toggle is that profile's, so it lands in its own
        rows and the shared columns are left alone (#1941)."""
        if watcher is not None:
            return self._set_profile_watch_state(int(watcher), kind, item_id, watched)
        conn = self._get_connection()
        try:
            if kind == "movie":
                cur = conn.execute(
                    "UPDATE movies SET play_count=CASE WHEN ? THEN MAX(COALESCE(play_count,0),1) "
                    "ELSE 0 END, view_offset_ms=0 WHERE id=?", (1 if watched else 0, item_id))
            elif kind == "show":
                cur = conn.execute(
                    "UPDATE shows SET watched_episodes=CASE WHEN ? THEN "
                    "(SELECT COUNT(*) FROM episodes WHERE show_id=shows.id) ELSE 0 END "
                    "WHERE id=?", (1 if watched else 0, item_id))
                # markPlayed/markUnplayed on a SHOW hits every episode on the
                # server — mirror that here so the per-episode watch state
                # (checkmarks, next-up) agrees without waiting for the next scan.
                conn.execute(
                    "UPDATE episodes SET play_count=CASE WHEN ? THEN "
                    "MAX(COALESCE(play_count,0),1) ELSE 0 END, view_offset_ms=0 "
                    "WHERE show_id=?", (1 if watched else 0, item_id))
            elif kind in ("episode", "season"):
                # one episode or a whole season; the show's watched count is
                # recounted from its episodes so the hero agrees at once
                col = "id" if kind == "episode" else "season_id"
                row = conn.execute(f"SELECT show_id FROM episodes WHERE {col}=? LIMIT 1",
                                   (item_id,)).fetchone()
                if not row:
                    return False
                # a season only marks rows the server holds, as markPlayed does;
                # a tmdb-only row you don't have isn't watched
                held = "" if kind == "episode" else " AND server_id IS NOT NULL"
                cur = conn.execute(
                    "UPDATE episodes SET play_count=CASE WHEN ? THEN MAX(COALESCE(play_count,0),1) "
                    f"ELSE 0 END, view_offset_ms=0 WHERE {col}=?{held}", (1 if watched else 0, item_id))
                conn.execute(
                    "UPDATE shows SET watched_episodes=(SELECT COUNT(*) FROM episodes "
                    "WHERE show_id=shows.id AND COALESCE(play_count,0) > 0) WHERE id=?",
                    (row[0],))
            else:
                return False
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    # ── per-profile watch state (#1941) ──────────────────────────────────────
    def _set_profile_watch_state(self, profile_id: int, kind: str, item_id: int,
                                 watched: bool) -> bool:
        """A profile's own played/unplayed toggle. A show, season or episode
        marks the episodes the server holds, as markPlayed does on the server;
        the resume point goes either way, like the shared toggle."""
        conn = self._get_connection()
        try:
            if kind == "movie":
                if not conn.execute("SELECT 1 FROM movies WHERE id=?", (item_id,)).fetchone():
                    return False
                targets = [("movie", int(item_id))]
            elif kind in ("show", "season", "episode"):
                col = {"show": "show_id", "season": "season_id", "episode": "id"}[kind]
                held = "" if kind == "episode" else " AND server_id IS NOT NULL"
                ids = [r[0] for r in conn.execute(
                    f"SELECT id FROM episodes WHERE {col}=?{held}", (item_id,))]
                if not ids:
                    exists = {"show": "shows", "season": "seasons", "episode": "episodes"}[kind]
                    return bool(conn.execute(f"SELECT 1 FROM {exists} WHERE id=?",
                                             (item_id,)).fetchone())
                targets = [("episode", i) for i in ids]
            else:
                return False
            conn.executemany(
                "INSERT INTO video_watch_state (profile_id, kind, item_id, play_count, "
                "view_offset_ms) VALUES (?, ?, ?, ?, 0) "
                "ON CONFLICT(profile_id, kind, item_id) DO UPDATE SET "
                "play_count = CASE WHEN excluded.play_count > 0 "
                "THEN MAX(video_watch_state.play_count, 1) ELSE 0 END, view_offset_ms = 0",
                [(profile_id, k, i, 1 if watched else 0) for k, i in targets])
            conn.commit()
            return True
        finally:
            conn.close()

    def watch_item_ids(self, kind: str, server_source: str, server_ids) -> dict:
        """{server_id: library row id} for movies or episodes on one server --
        how a profile's watch state from the server finds its library rows."""
        tbl = {"movie": "movies", "episode": "episodes"}.get(kind)
        ids = [str(x) for x in (server_ids or []) if x is not None and str(x)]
        if not tbl or not ids:
            return {}
        out = {}
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT server_id, id FROM {tbl} "   # noqa: S608 - tbl from a fixed map
                        f"WHERE server_source = ? AND server_id IN ({q})",
                        [server_source] + chunk):
                    out[str(r[0])] = int(r[1])
        finally:
            conn.close()
        return out

    def save_profile_watch_state(self, profile_id: int, rows, replace_kinds=()) -> int:
        """Store a profile's watch state as read from its own server account.

        ``rows``: (kind, item_id, play_count, last_viewed_at, view_offset_ms).
        ``replace_kinds``: kinds read IN FULL this time ('movie', 'episode'):
        the profile's other rows of those kinds go, since the server no longer
        counts them as touched. Everything else is an upsert (a delta read).
        One transaction, so a reader never sees a half-replaced set."""
        rows = list(rows or [])
        conn = self._get_connection()
        try:
            for kind in replace_kinds:
                conn.execute("DELETE FROM video_watch_state WHERE profile_id=? AND kind=?",
                             (int(profile_id), kind))
            conn.executemany(
                "INSERT INTO video_watch_state (profile_id, kind, item_id, play_count, "
                "last_viewed_at, view_offset_ms) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(profile_id, kind, item_id) DO UPDATE SET "
                "play_count = excluded.play_count, last_viewed_at = excluded.last_viewed_at, "
                "view_offset_ms = excluded.view_offset_ms",
                [(int(profile_id), k, int(i), int(pc or 0), lv, int(vo or 0))
                 for k, i, pc, lv, vo in rows])
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def has_profile_watch_state(self, profile_id: int, kinds=("movie", "episode")) -> bool:
        """Whether a profile has rows of its own yet for EVERY one of ``kinds``."""
        conn = self._get_connection()
        try:
            return all(conn.execute(
                "SELECT 1 FROM video_watch_state WHERE profile_id=? AND kind=? LIMIT 1",
                (int(profile_id), k)).fetchone() is not None for k in kinds)
        finally:
            conn.close()

    def clear_profile_watch_state(self, profile_id: int) -> int:
        """Drop a profile's own watch state (its server account was unlinked)."""
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_watch_state WHERE profile_id=?",
                               (int(profile_id),))
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    # ── User metadata edits + field locks (Manage sidebar) ────────────────────
    # An edit writes the row AND records the field in ``locked_fields`` — from
    # then on scans (every mode) and enrichment leave it alone. Releasing the
    # lock hands the field back: the next scan re-adopts the server's value.

    def get_locked_fields(self, kind: str, item_id: int) -> list:
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return []
        conn = self._get_connection()
        try:
            return sorted(self._locked_fields_set(conn, table, item_id))
        finally:
            conn.close()

    def set_field_lock(self, kind: str, item_id: int, field: str, locked: bool):
        """Lock/release one field. Returns the new lock list, or None for an
        unknown kind/field/item."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table or field not in _USER_EDITABLE[table]:
            return None
        conn = self._get_connection()
        try:
            if not conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (item_id,)).fetchone():
                return None
            locks = self._locked_fields_set(conn, table, item_id)
            locks = (locks | {field}) if locked else (locks - {field})
            conn.execute(f"UPDATE {table} SET locked_fields=? WHERE id=?",
                         (json.dumps(sorted(locks)) if locks else None, item_id))
            conn.commit()
            return sorted(locks)
        finally:
            conn.close()

    def update_item_fields(self, kind: str, item_id: int, changes: dict):
        """Apply user edits to a movie/show and auto-lock the edited fields.

        ``changes`` maps field name -> new value; fields outside _USER_EDITABLE
        raise ValueError (nothing partially applied). Editing ``title`` also
        derives ``sort_title`` unless it was provided or is already locked.
        Returns {"applied": [...], "locked": [...]} or None when the row is gone."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return None
        editable = _USER_EDITABLE[table]
        bad = [f for f in changes if f not in editable]
        if bad:
            raise ValueError(f"not editable: {', '.join(sorted(bad))}")
        clean: dict = {}
        for field, value in changes.items():
            if field == "genres":
                if not isinstance(value, (list, tuple)):
                    raise ValueError("genres must be a list")
                clean[field] = [str(g).strip() for g in value if str(g or "").strip()]
            elif field == "year":
                try:
                    clean[field] = int(value) if value not in (None, "") else None
                except (TypeError, ValueError):
                    raise ValueError("year must be a number") from None
            else:
                v = "" if value is None else str(value).strip()
                if field == "title" and not v:
                    raise ValueError("title cannot be empty")
                clean[field] = v
        conn = self._get_connection()
        try:
            row = conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (item_id,)).fetchone()
            if not row:
                return None
            locks = self._locked_fields_set(conn, table, item_id)
            if "title" in clean and "sort_title" not in clean and "sort_title" not in locks:
                clean["sort_title"] = _sort_title(clean["title"])
            genres = clean.pop("genres", None)
            if genres is not None:
                lt, oc = (("movie_genres", "movie_id") if table == "movies"
                          else ("show_genres", "show_id"))
                self._set_genres(conn, lt, oc, item_id, genres)
                locks.add("genres")
            if clean:
                sets = ", ".join(f"{c}=?" for c in clean)
                conn.execute(f"UPDATE {table} SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (*clean.values(), item_id))
                locks.update(clean)
            conn.execute(f"UPDATE {table} SET locked_fields=? WHERE id=?",
                         (json.dumps(sorted(locks)) if locks else None, item_id))
            conn.commit()
            applied = sorted(set(clean) | ({"genres"} if genres is not None else set()))
            return {"applied": applied, "locked": sorted(locks)}
        finally:
            conn.close()

    def item_genres(self, kind: str, item_id: int) -> list:
        """Current genre names for one movie/show (bulk genre add/remove reads
        these to build the new list per item)."""
        spec = {"movie": ("movie_genres", "movie_id"), "show": ("show_genres", "show_id")}.get(kind)
        if not spec:
            return []
        conn = self._get_connection()
        try:
            return self._genres_for(conn, spec[0], spec[1], item_id)
        finally:
            conn.close()

    def item_tmdb_ids(self, kind: str, ids) -> list:
        """tmdb ids for a set of library rows (order-free, Nones dropped) —
        bulk add-to-collection maps its selection through this."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        clean = [int(i) for i in (ids or []) if str(i).lstrip("-").isdigit()]
        if not table or not clean:
            return []
        conn = self._get_connection()
        try:
            marks = ",".join("?" * len(clean))
            rows = conn.execute(
                f"SELECT DISTINCT tmdb_id FROM {table} WHERE id IN ({marks}) "
                "AND tmdb_id IS NOT NULL", clean).fetchall()
            return [r["tmdb_id"] for r in rows]
        finally:
            conn.close()

    # ── Library Maintenance: jobs & findings (mirrors music's repair standard) ─
    # Findings: pending → resolved (approve == fix) | dismissed. Dedup follows
    # the recurrence contract in repair_create_finding: a dismissal silences a
    # finding forever, a resolution only for a short grace window — past it, a
    # scan that still sees the problem raises a fresh pending row. Runs record
    # per-job tallies for the History tab.

    @staticmethod
    def _within_recurrence_grace(resolved_at) -> bool:
        """Is a handled finding recent enough that re-raising it would be noise?

        A fix often lands asynchronously — a rename waits on the next
        media-server scan, a wishlist add on the next sync — so the very next
        sweep would legitimately still see the problem and re-raise the row
        the user just cleared. The grace window covers that gap; past it, a
        problem that is STILL there is real news and deserves a fresh
        pending row.

        Unparseable or missing timestamps count as INSIDE the window: the
        conservative direction is silence, not a flood of re-raised findings
        on the first scan after an upgrade.
        """
        if not resolved_at:
            return True
        try:
            dt = datetime.fromisoformat(str(resolved_at))
        except (TypeError, ValueError):
            return True
        if dt.tzinfo is None:      # SQLite CURRENT_TIMESTAMP is naive UTC
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = (datetime.now(timezone.utc) - dt).total_seconds() / 86400
        return age_days < _RESOLVED_RECURRENCE_GRACE_DAYS

    def repair_create_finding(self, job_id: str, finding_type: str, *, title: str,
                              severity: str = "info", entity_type=None, entity_id=None,
                              file_path=None, description=None, details=None) -> bool:
        """Insert a finding unless an equivalent one already covers it — same
        job+type and (same entity OR same non-null file_path).

        Recurrence contract (mirrors music's RepairWorker._create_finding;
        the old rule — "any status suppresses forever" — meant a problem the
        user acted on could never be reported again even when it came BACK,
        so a wrong fix could never be corrected by a re-scan, #1882):

          * pending row exists   → REFRESH it in place (severity, title,
            description, details, file_path) and report no new finding. The
            stored row is the fix's input, so it must match the latest scan.
          * dismissed row exists → stay silent, permanently. Dismiss means
            "never tell me about this again". The one exception is a row the
            system itself retired (_SUPERSEDED_BY_SCAN_ACTION, written by
            repair_dismiss_absent): nobody dismissed that by hand, and the
            scan that retired it verified the problem was GONE — so a scan
            producing the finding again raises it at once, no grace window.
            No fix is in flight that a grace window would protect.
          * resolved row exists  → silent inside the grace window
            (_within_recurrence_grace), a NEW pending row after it. The
            handled row is left alone as history.
          * target changed       → when the new finding's details carry an
            expected_path that differs from the handled row's stored one,
            the claim itself changed (a template edit, a naming-rule fix):
            raise immediately, grace window or not. A user dismissal still
            wins — this never resurrects a finding the user dismissed.

        Music's fourth clause, supersede=True, is deliberately not ported:
        no video caller needs it, and the target-changed clause covers the
        case that motivated it (the world changed under a handled finding).

        Returns True only when a genuinely new row landed.
        """
        conn = self._get_connection()
        try:
            # Dedup basis: entity match (when the finding names one) OR same
            # non-null file_path. NULL entities never match each other — two
            # entity-less findings are only dupes via an identical path.
            conds, dparams = [], [job_id, finding_type]
            if entity_id is not None:
                conds.append("(entity_type IS ? AND entity_id=?)")
                dparams += [entity_type, str(entity_id)]
            if file_path:
                conds.append("(file_path IS NOT NULL AND file_path=?)")
                dparams.append(file_path)
            if conds:
                rows = conn.execute(
                    "SELECT id, status, user_action, resolved_at, details_json "
                    "FROM video_repair_findings WHERE job_id=? AND finding_type=? "
                    "AND (" + " OR ".join(conds) + ") ORDER BY id DESC",
                    dparams).fetchall()
                pending = next((r for r in rows if r["status"] == "pending"), None)
                if pending is not None:
                    conn.execute(
                        "UPDATE video_repair_findings SET severity=?, title=?, "
                        "description=?, details_json=?, "
                        "file_path=COALESCE(?, file_path), "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (severity, title, description, json.dumps(details or {}),
                         file_path, pending["id"]))
                    conn.commit()
                    return False
                if any(r["status"] == "dismissed"
                       and r["user_action"] != _SUPERSEDED_BY_SCAN_ACTION
                       for r in rows):
                    return False
                handled = next((r for r in rows
                                if r["status"] in ("resolved", "dismissed")), None)
                if handled is not None:
                    superseded = (handled["status"] == "dismissed"
                                  and handled["user_action"] == _SUPERSEDED_BY_SCAN_ACTION)
                    if not superseded:
                        new_expected = (details.get("expected_path")
                                        if isinstance(details, dict) else None)
                        old_expected = None
                        try:
                            old_expected = json.loads(
                                handled["details_json"] or "{}").get("expected_path")
                        except (ValueError, TypeError, AttributeError):
                            old_expected = None
                        target_changed = bool(new_expected and old_expected
                                              and new_expected != old_expected)
                        if not target_changed and self._within_recurrence_grace(
                                handled["resolved_at"]):
                            return False
            conn.execute(
                "INSERT INTO video_repair_findings (job_id, finding_type, severity, entity_type, "
                "entity_id, file_path, title, description, details_json) VALUES (?,?,?,?,?,?,?,?,?)",
                (job_id, finding_type, severity, entity_type,
                 None if entity_id is None else str(entity_id), file_path, title, description,
                 json.dumps(details or {})))
            conn.commit()
            return True
        finally:
            conn.close()

    @staticmethod
    def _finding_row(r) -> dict:
        d = dict(r)
        try:
            d["details"] = json.loads(d.pop("details_json") or "{}")
        except (ValueError, TypeError):
            d["details"] = {}
        return d

    # severities the video jobs emit. 'critical' is the video word for what
    # music calls 'error' (youtube_mass_missing). the inbox filters and ranks
    # them as one band, so a filter on either finds both.
    _SEVERITY_BAND = {"critical": ("critical", "error"), "error": ("critical", "error")}

    # sort keys the findings list offers. whitelisted, never interpolated from
    # the request, because it lands in ORDER BY.
    _FINDING_SORTS = {
        "newest": "created_at DESC, id DESC",
        "oldest": "created_at ASC, id ASC",
        "severity": ("CASE severity WHEN 'critical' THEN 0 WHEN 'error' THEN 0 "
                     "WHEN 'warning' THEN 1 ELSE 2 END, created_at DESC, id DESC"),
        "title": "title COLLATE NOCASE ASC, id DESC",
        "path": "file_path IS NULL, file_path ASC, created_at DESC, id DESC",
    }

    @classmethod
    def _repair_filter(cls, job_id=None, status=None, severity=None,
                       finding_type=None, q=None):
        """the WHERE shared by listing and clearing findings.

        one function on purpose (music #1142): clear used to build its own
        clause with only job + status, so clearing a searched or filtered view
        deleted rows that were never on screen. a new filter goes here and
        both callers get it."""
        where, params = [], []
        for col, val in (("job_id", job_id), ("status", status),
                         ("finding_type", finding_type)):
            if val:
                where.append(f"{col}=?")
                params.append(val)
        if severity:
            band = cls._SEVERITY_BAND.get(severity, (severity,))
            where.append("severity IN (%s)" % ",".join("?" * len(band)))
            params.extend(band)
        if q and str(q).strip():
            needle = f"%{str(q).strip()}%"
            # details too: a show's missing episodes and a collection's films
            # only live there, and that's what people search for
            where.append("(title LIKE ? OR file_path LIKE ? OR details_json LIKE ?)")
            params.extend([needle, needle, needle])
        return ((" WHERE " + " AND ".join(where)) if where else ""), params

    def repair_get_findings(self, job_id=None, status=None, severity=None,
                            page: int = 0, limit: int = 50, finding_type=None,
                            sort=None, q=None) -> dict:
        """a page of findings. page is 0-based, the same as music's, so one
        client pages both sides."""
        w, params = self._repair_filter(job_id, status, severity, finding_type, q)
        try:
            page = max(0, int(page or 0))
        except (TypeError, ValueError):
            page = 0
        try:
            limit = max(1, min(200, int(limit or 50)))
        except (TypeError, ValueError):
            limit = 50
        order = self._FINDING_SORTS.get(sort or "newest", self._FINDING_SORTS["newest"])
        conn = self._get_connection()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM video_repair_findings{w}", params).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM video_repair_findings{w} ORDER BY {order} "
                "LIMIT ? OFFSET ?", (*params, limit, page * limit)).fetchall()
            return {"items": [self._finding_row(r) for r in rows],
                    "total": total, "page": page, "limit": limit}
        finally:
            conn.close()

    def repair_finding_groups(self, job_id=None, severity=None) -> list:
        """one row per finding TYPE, every status counted, worst first.

        the music inbox shape (RepairWorker.get_finding_groups) so the same
        client renders both sides. job_id / severity are the inbox filters, so
        a row counts what its bulk buttons act on (review 5 W3-TT)."""
        w, params = self._repair_filter(job_id=job_id, severity=severity)
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT finding_type, status, severity, COUNT(*) n, MAX(created_at) last "
                f"FROM video_repair_findings{w} GROUP BY finding_type, status, severity",
                params).fetchall()
            jobs = conn.execute(
                f"SELECT DISTINCT finding_type, job_id FROM video_repair_findings{w}",
                params).fetchall()
        finally:
            conn.close()
        rank = {"error": 0, "warning": 1, "info": 2}
        groups: dict = {}
        for r in rows:
            g = groups.setdefault(r["finding_type"], {
                "finding_type": r["finding_type"], "pending": 0, "resolved": 0,
                "dismissed": 0, "auto_fixed": 0, "total": 0, "severity_max": "info",
                "last_seen": None, "job_ids": [], "severities": {}})
            if r["status"] in ("pending", "resolved", "dismissed", "auto_fixed"):
                g[r["status"]] += r["n"]
            g["total"] += r["n"]
            sev = "error" if r["severity"] in ("critical", "error") else (r["severity"] or "info")
            # rows per status per severity, for the inbox's severity filter
            # (review 5 R5-L-3, same shape as the music groups)
            by_sev = g["severities"].setdefault(r["status"] or "pending", {})
            by_sev[sev] = by_sev.get(sev, 0) + r["n"]
            # the worst PENDING row decides the colour. a cleared critical
            # must not keep the group red forever.
            if r["status"] == "pending" and rank.get(sev, 2) < rank.get(g["severity_max"], 2):
                g["severity_max"] = sev
            if r["last"] and (g["last_seen"] is None or r["last"] > g["last_seen"]):
                g["last_seen"] = r["last"]
        by_type: dict = {}
        for r in jobs:
            by_type.setdefault(r["finding_type"], set()).add(r["job_id"])
        for t, g in groups.items():
            g["job_ids"] = sorted(by_type.get(t, ()))
        return sorted(groups.values(),
                      key=lambda g: (rank.get(g["severity_max"], 2), -g["pending"],
                                     g["finding_type"]))

    def repair_finding_job_ids(self) -> dict:
        """finding_type -> the jobs that have raised it on this install."""
        conn = self._get_connection()
        try:
            out: dict = {}
            for r in conn.execute(
                    "SELECT DISTINCT finding_type, job_id FROM video_repair_findings").fetchall():
                out.setdefault(r["finding_type"], []).append(r["job_id"])
            return {k: sorted(v) for k, v in out.items()}
        finally:
            conn.close()

    def repair_reopen_finding(self, finding_id: int) -> bool:
        """resolved/dismissed back to pending, the undo for dismiss. clears
        resolved_at so the recurrence grace doesn't swallow the row we just
        brought back."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_repair_findings SET status='pending', user_action=NULL, "
                "resolved_at=NULL, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=? AND status IN ('resolved','dismissed')", (int(finding_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def repair_reopen_dismissed(self, job_id=None, finding_type=None, severity=None) -> int:
        """bulk undo for dismiss. dismissed rows only: a resolved row is work
        that happened, and reopening it in bulk would redo that work. empty
        string filters are refused, they'd quietly widen to everything.
        severity is the inbox filter (review 5 W3-TT)."""
        if job_id == "" or finding_type == "" or severity == "":
            return 0
        w, params = self._repair_filter(job_id=job_id, status="dismissed",
                                        severity=severity, finding_type=finding_type)
        sql = ("UPDATE video_repair_findings SET status='pending', user_action=NULL, "
               f"resolved_at=NULL, updated_at=CURRENT_TIMESTAMP{w}")
        conn = self._get_connection()
        try:
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def repair_dismiss_by_type(self, finding_type: str, job_id=None, severity=None) -> int:
        """dismiss every PENDING finding of one type (the inbox's dismiss all).
        handled rows stay as they are, they're history. job_id / severity are
        the inbox filters: only the rows the row counted (review 5 W3-TT)."""
        if not finding_type:
            return 0
        w, params = self._repair_filter(job_id=job_id, status="pending",
                                        severity=severity, finding_type=finding_type)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_repair_findings SET status='dismissed', "
                f"resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP{w}", params)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def repair_pending_ids(self, job_id=None, severity=None, ids=None,
                           finding_types=None) -> list:
        """ids of pending findings, narrowed. finding_types None = any type."""
        w, params = self._repair_filter(job_id, "pending", severity)
        if finding_types is not None:
            types = sorted(set(finding_types))
            if not types:
                return []
            w += (" AND " if w else " WHERE ") + "finding_type IN (%s)" % ",".join("?" * len(types))
            params.extend(types)
        if ids:
            clean = [int(i) for i in ids]
            w += " AND id IN (%s)" % ",".join("?" * len(clean))
            params.extend(clean)
        conn = self._get_connection()
        try:
            return [r[0] for r in conn.execute(
                f"SELECT id FROM video_repair_findings{w} ORDER BY id", params).fetchall()]
        finally:
            conn.close()

    def repair_ids_in_view(self, ids, job_id=None, status=None, severity=None,
                           finding_type=None, q=None) -> list:
        """the ids out of ``ids`` the view the client describes still lists.
        fix selected / dismiss selected act only on these (review 5 W3-TT)."""
        clean = []
        for i in ids or []:
            try:
                clean.append(int(i))
            except (TypeError, ValueError):
                continue
        if not clean:
            return []
        w, params = self._repair_filter(job_id, status, severity, finding_type, q)
        conn = self._get_connection()
        try:
            out = []
            for i in range(0, len(clean), 500):
                chunk = clean[i:i + 500]
                sql = (f"SELECT id FROM video_repair_findings{w}"
                       + (" AND " if w else " WHERE ")
                       + "id IN (%s) ORDER BY id" % ",".join("?" * len(chunk)))
                out.extend(r[0] for r in conn.execute(sql, [*params, *chunk]).fetchall())
            return out
        finally:
            conn.close()

    def repair_types_for(self, ids) -> dict:
        """finding id -> type, one read for a bulk run."""
        clean = [int(i) for i in (ids or [])]
        if not clean:
            return {}
        conn = self._get_connection()
        try:
            out = {}
            for i in range(0, len(clean), 500):
                chunk = clean[i:i + 500]
                for r in conn.execute(
                        "SELECT id, finding_type FROM video_repair_findings WHERE id IN (%s)"
                        % ",".join("?" * len(chunk)), chunk).fetchall():
                    out[r[0]] = r[1]
            return out
        finally:
            conn.close()

    def repair_set_finding_error(self, finding_id: int, error) -> None:
        """why the last fix attempt failed, kept on the row (None clears it).
        without it a finding that refuses to fix looks like a missed click."""
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE video_repair_findings SET last_error=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?", (str(error)[:500] if error else None, int(finding_id)))
            conn.commit()
        finally:
            conn.close()

    def repair_get_finding(self, finding_id: int):
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT * FROM video_repair_findings WHERE id=?",
                             (int(finding_id),)).fetchone()
            return self._finding_row(r) if r else None
        finally:
            conn.close()

    def repair_set_finding_details(self, finding_id: int, details: dict) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_repair_findings SET details_json=?, updated_at=CURRENT_TIMESTAMP "
                "WHERE id=?", (json.dumps(details or {}), int(finding_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def repair_set_finding_status(self, finding_id: int, status: str, action=None) -> bool:
        """resolved/dismissed stamp resolved_at (+user_action on resolve)."""
        if status not in ("pending", "resolved", "dismissed"):
            return False
        conn = self._get_connection()
        try:
            stamp = ", resolved_at=CURRENT_TIMESTAMP" if status != "pending" else ", resolved_at=NULL"
            cur = conn.execute(
                f"UPDATE video_repair_findings SET status=?, user_action=?{stamp}, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (status, action, int(finding_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def repair_bulk_update_findings(self, ids, status: str) -> int:
        if status not in ("resolved", "dismissed") or not ids:
            return 0
        clean = [int(i) for i in ids]
        conn = self._get_connection()
        try:
            marks = ",".join("?" * len(clean))
            cur = conn.execute(
                f"UPDATE video_repair_findings SET status=?, resolved_at=CURRENT_TIMESTAMP, "
                f"updated_at=CURRENT_TIMESTAMP WHERE id IN ({marks}) AND status='pending'",
                (status, *clean))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def repair_clear_findings(self, job_id=None, status=None, severity=None,
                              finding_type=None, q=None) -> int:
        """DELETE findings matching the same filters the list shows. every
        filter the caller has must come through, a dropped one widens what
        gets deleted (music #1142)."""
        w, params = self._repair_filter(job_id, status, severity, finding_type, q)
        conn = self._get_connection()
        try:
            cur = conn.execute(f"DELETE FROM video_repair_findings{w}", params)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def repair_counts(self) -> dict:
        """counts by status, plus pending per job in the music shape
        ({total, error, warning, info, types}) so one client reads both."""
        conn = self._get_connection()
        try:
            out = {"pending": 0, "resolved": 0, "dismissed": 0, "auto_fixed": 0,
                   "total": 0, "by_job": {}}
            for r in conn.execute("SELECT status, COUNT(*) n FROM video_repair_findings "
                                  "GROUP BY status").fetchall():
                out[r["status"]] = r["n"]
                out["total"] += r["n"]
            for r in conn.execute(
                    "SELECT job_id, finding_type, severity, COUNT(*) n FROM video_repair_findings "
                    "WHERE status='pending' GROUP BY job_id, finding_type, severity").fetchall():
                j = out["by_job"].setdefault(r["job_id"], {"total": 0, "types": {},
                                                           "error": 0, "warning": 0, "info": 0})
                j["total"] += r["n"]
                j["types"][r["finding_type"]] = j["types"].get(r["finding_type"], 0) + r["n"]
                sev = "error" if r["severity"] in ("critical", "error") else r["severity"]
                if sev in ("error", "warning", "info"):
                    j[sev] += r["n"]
            return out
        finally:
            conn.close()

    def repair_dismiss_absent(self, job_id: str, finding_type: str, keep_entity_ids) -> int:
        """After a COMPLETE scan: dismiss PENDING findings whose entity the scan
        no longer produced — the situation changed (set shrank, file replaced,
        row removed by hand) or resolved itself entirely. Handled findings are
        never touched, and callers must skip this on a cancelled/errored scan
        (a partial enumeration would wrongly retire live findings)."""
        keep = {str(e) for e in (keep_entity_ids or [])}
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, entity_id FROM video_repair_findings "
                "WHERE job_id=? AND finding_type=? AND status='pending'",
                (job_id, finding_type)).fetchall()
            stale = [r["id"] for r in rows if (r["entity_id"] or "") not in keep]
            n = 0
            for i in range(0, len(stale), 500):
                chunk = stale[i:i + 500]
                marks = ",".join("?" * len(chunk))
                cur = conn.execute(
                    "UPDATE video_repair_findings SET status='dismissed', "
                    "user_action=?, resolved_at=CURRENT_TIMESTAMP, "
                    f"updated_at=CURRENT_TIMESTAMP WHERE id IN ({marks})",
                    (_SUPERSEDED_BY_SCAN_ACTION, *chunk))
                n += cur.rowcount
            conn.commit()
            return n
        finally:
            conn.close()

    def repair_sweep_stale_runs(self) -> int:
        """Close 'running' run rows left behind by a process death so the
        scheduler doesn't treat the job as forever-running."""
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_repair_job_runs SET status='completed', "
                "finished_at=COALESCE(finished_at, datetime('now')) WHERE status='running'")
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def missing_episode_rows(self, include_specials: bool = False) -> list:
        """Every aired, monitored, un-owned episode of a LIBRARY show (the
        missing-episodes job's source). Terminal-status shows are included on
        purpose — 'ended' matters for watching-for-new, not for filling gaps."""
        w = "" if include_specials else "AND e.season_number > 0 "
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT e.show_id, e.season_number, e.episode_number, e.title, e.air_date, "
                "e.still_url, e.overview, s.title AS show_title, s.tmdb_id AS show_tmdb_id, "
                "s.server_source FROM episodes e JOIN shows s ON s.id = e.show_id "
                "WHERE e.has_file=0 AND e.monitored=1 AND s.server_source IS NOT NULL "
                "AND e.air_date IS NOT NULL AND substr(e.air_date, 1, 10) <= date('now') "
                + w +
                "ORDER BY s.title COLLATE NOCASE, e.season_number, e.episode_number").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def subtitle_library_videos(self) -> list:
        """Every library movie and episode that has a media file, with what
        the missing-subtitles job needs to group and label it: kind, id,
        title/year (movies), show_id/show_title/season/episode (episodes).
        Movies first, then episodes by show. One row per video, however many
        files it has (the subtitle rows key on the video, not the file)."""
        conn = self._get_connection()
        try:
            movies = conn.execute(
                "SELECT m.id, m.title, m.year FROM movies m "
                "WHERE m.hands_off = 0 "
                "AND EXISTS (SELECT 1 FROM media_files f WHERE f.movie_id = m.id) "
                "ORDER BY m.title COLLATE NOCASE, m.id").fetchall()
            episodes = conn.execute(
                "SELECT e.id, e.show_id, e.season_number, e.episode_number, "
                "s.title AS show_title FROM episodes e JOIN shows s ON s.id = e.show_id "
                "WHERE s.hands_off = 0 "
                "AND EXISTS (SELECT 1 FROM media_files f WHERE f.episode_id = e.id) "
                "ORDER BY s.title COLLATE NOCASE, e.show_id, e.season_number, "
                "e.episode_number").fetchall()
        finally:
            conn.close()
        out = [{"kind": "movie", "id": int(r["id"]), "title": r["title"],
                "year": r["year"]} for r in movies]
        out += [{"kind": "episode", "id": int(r["id"]), "show_id": int(r["show_id"]),
                 "show_title": r["show_title"], "season": r["season_number"],
                 "episode": r["episode_number"]} for r in episodes]
        return out

    def video_stored_file_path(self, kind: str, *, tmdb_id=None,
                               season=None, episode=None, video_library_id=ANY_LIBRARY):
        """The server-reported path (+ size) of the library's existing file for
        this item (largest first): {"path", "size_bytes"} or None when nothing
        is owned. The path is the SERVER's filesystem view — feed both through
        core.video.path_resolver (the size is the identity proof; the resolver's
        callers REPLACE what they resolve to).

        ``video_library_id`` (movies, #2029): a copy's download only looks at
        files in its library; None (the title's own download) at every file
        but those in a library the title has a copy wanted in. Left out, every
        file, as before."""
        if not tmdb_id:
            return None
        conn = self._get_connection()
        try:
            if kind == "movie":
                scope, args = "", [int(tmdb_id)]
                if video_library_id is not ANY_LIBRARY:
                    # this very file must be in the copy's library (#2501): an
                    # upgrade of the 1080p copy never replaces the 4K file of
                    # the same movie row. ints only, so written in
                    v = int(video_library_id) if video_library_id not in (None, "", 0, "0") else None
                    scope = " AND " + _file_scope_sql("f", "NULL" if v is None else str(v),
                                                      str(int(tmdb_id)), "NULL")
                r = conn.execute(
                    "SELECT f.relative_path, f.size_bytes FROM media_files f "
                    "JOIN movies m ON m.id = f.movie_id "
                    "WHERE m.tmdb_id=? AND m.has_file=1 AND f.relative_path<>''" + scope +
                    " ORDER BY f.size_bytes DESC LIMIT 1", args).fetchone()
            elif season is not None and episode is not None:
                r = conn.execute(
                    "SELECT f.relative_path, f.size_bytes FROM media_files f "
                    "JOIN episodes e ON e.id = f.episode_id "
                    "JOIN shows s ON s.id = e.show_id "
                    "WHERE s.tmdb_id=? AND e.season_number=? AND e.episode_number=? "
                    "AND e.has_file=1 AND f.relative_path<>'' "
                    "ORDER BY f.size_bytes DESC LIMIT 1",
                    (int(tmdb_id), int(season), int(episode))).fetchone()
            else:
                return None
            return ({"path": r["relative_path"], "size_bytes": r["size_bytes"]}
                    if r else None)
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def same_titled_show_files(self, title, *, exclude_tmdb_id=None) -> list:
        """One stored episode path per season of every OTHER owned show with
        this title: [{"tmdb_id", "path"}]. Two shows can share a name (The
        Office 2005 and 2001), and the importer has to know when the folder a
        title renders to is already another show's (#2052)."""
        title = str(title or "").strip()
        if not title:
            return []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT s.tmdb_id, MIN(f.relative_path) AS path FROM media_files f "
                "JOIN episodes e ON e.id = f.episode_id "
                "JOIN shows s ON s.id = e.show_id "
                "WHERE LOWER(s.title) = LOWER(?) AND COALESCE(s.tmdb_id, 0) <> ? "
                "AND e.has_file=1 AND f.relative_path<>'' "
                "GROUP BY s.id, e.season_number",
                (title, int(exclude_tmdb_id or 0))).fetchall()
            return [{"tmdb_id": r["tmdb_id"], "path": r["path"]} for r in rows]
        except (sqlite3.Error, ValueError, TypeError):
            return []
        finally:
            conn.close()

    def show_download_placements(self, title) -> list:
        """Where finished episode downloads of any show with this title were
        placed: the download rows, newest first. They say which folder a show
        lives in before the media server has scanned it in (#2052)."""
        title = str(title or "").strip()
        if not title:
            return []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, kind, title, media_id, media_source, dest_path, search_ctx, status "
                "FROM video_downloads WHERE LOWER(title) = LOWER(?) "
                "AND kind NOT IN ('movie', 'youtube') AND status = 'completed' "
                "AND COALESCE(dest_path, '') <> '' ORDER BY id DESC LIMIT 400",
                (title,)).fetchall()
            return [dict(r) for r in rows]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def video_show_episode_file_path(self, tmdb_id=None, *, season=None):
        """The server-reported path (+ size, + its season) of ANY owned episode
        of a show: {"path", "size_bytes", "season_number"} or None. A new episode
        of an owned show has no file of its own yet, so this is what tells the
        importer which folder the show already lives in. Same season first, then
        the latest season; within a season the latest episode."""
        if not tmdb_id:
            return None
        try:
            want = int(season) if season is not None else -1
        except (TypeError, ValueError):
            want = -1
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT f.relative_path, f.size_bytes, e.season_number FROM media_files f "
                "JOIN episodes e ON e.id = f.episode_id "
                "JOIN shows s ON s.id = e.show_id "
                "WHERE s.tmdb_id=? AND e.has_file=1 AND f.relative_path<>'' "
                "ORDER BY (e.season_number = ?) DESC, e.season_number DESC, "
                "e.episode_number DESC, f.size_bytes DESC LIMIT 1",
                (int(tmdb_id), want)).fetchone()
            return ({"path": r["relative_path"], "size_bytes": r["size_bytes"],
                     "season_number": r["season_number"]} if r else None)
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def owned_library_id(self, media_type: str, tmdb_id):
        """The local library row id for an owned title, or None.

        Used to build this box's OWN poster-proxy path. Art can't ride the chat
        bus — a library row's artwork URL may carry a media-server token — so
        each client resolves its own, the same way it resolves ownership."""
        if not tmdb_id:
            return None
        table = "movies" if media_type == "movie" else "shows"
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT id FROM %s WHERE tmdb_id=? ORDER BY id LIMIT 1" % table,
                (int(tmdb_id),)).fetchone()
            return r["id"] if r else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def video_server_ref(self, kind: str, *, tmdb_id=None, season=None, episode=None) -> dict:
        """The MEDIA SERVER's own handle for an owned item:
        ``{"server_source", "server_id"}``, or {} when it isn't owned.

        This is what lets playback go through Plex/Jellyfin instead of the
        filesystem. The server knows where every file actually lives — it
        reported the path in the first place — so asking it for the bytes
        sidesteps the whole question of whether SoulSync can reach the mount
        (on a library spread across eleven mount roots, usually it cannot)."""
        if not tmdb_id:
            return {}
        conn = self._get_connection()
        try:
            if kind == "movie":
                r = conn.execute(
                    "SELECT server_source, server_id FROM movies "
                    "WHERE tmdb_id=? AND has_file=1 AND server_id IS NOT NULL LIMIT 1",
                    (int(tmdb_id),)).fetchone()
            else:
                r = conn.execute(
                    "SELECT e.server_source, e.server_id FROM episodes e "
                    "JOIN shows s ON s.id = e.show_id "
                    "WHERE s.tmdb_id=? AND e.season_number=? AND e.episode_number=? "
                    "AND e.has_file=1 AND e.server_id IS NOT NULL LIMIT 1",
                    (int(tmdb_id), int(season), int(episode))).fetchone()
            return {"server_source": r["server_source"], "server_id": r["server_id"]} if r else {}
        except (sqlite3.Error, ValueError, TypeError):
            return {}
        finally:
            conn.close()

    def video_file_codecs(self, relative_path) -> dict:
        """The codecs the scanner recorded for a stored file:
        ``{"video_codec", "audio_codec"}``, or {} when unknown.

        Movie night asks this before streaming — a browser cannot decode HEVC
        or AC3, and "your copy is AC3, you'd get a silent picture" is a far
        better answer than a video element that plays a mute image."""
        if not relative_path:
            return {}
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT video_codec, audio_codec FROM media_files "
                "WHERE relative_path=? LIMIT 1", (str(relative_path),)).fetchone()
            return {"video_codec": r["video_codec"], "audio_codec": r["audio_codec"]} if r else {}
        except (sqlite3.Error, ValueError, TypeError):
            return {}
        finally:
            conn.close()

    # ── repair-job source queries (movie-side jobs) ───────────────────────────
    def repair_movie_franchises(self) -> dict:
        """Owned movies grouped by TMDB collection:
        {collection_id: {"name", "movies": [{library_id, tmdb_id, title, year}]}}."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT id, tmdb_id, title, year, tmdb_collection_id, tmdb_collection_name "
                "FROM movies WHERE has_file=1 AND tmdb_collection_id IS NOT NULL "
                "AND tmdb_id IS NOT NULL ORDER BY year, title").fetchall()
        finally:
            conn.close()
        out: dict = {}
        for r in rows:
            g = out.setdefault(r["tmdb_collection_id"],
                               {"name": r["tmdb_collection_name"], "movies": []})
            if not g["name"] and r["tmdb_collection_name"]:
                g["name"] = r["tmdb_collection_name"]
            g["movies"].append({"library_id": r["id"], "tmdb_id": r["tmdb_id"],
                                "title": r["title"], "year": r["year"]})
        return out

    def repair_owned_movie_files(self) -> list:
        """Every owned movie with each of its files (quality/runtime checks)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT m.id AS movie_id, m.tmdb_id, m.imdb_id, m.title, m.year, m.runtime_minutes, "
                "f.id AS file_id, f.relative_path, f.size_bytes, f.resolution, f.quality, "
                "f.video_codec, f.audio_languages, f.subtitle_languages, f.audio_codec, f.release_source, f.runtime_seconds, f.edition, "
                "tn.original AS title_original, tn.regional AS title_regional "
                "FROM movies m JOIN media_files f ON f.movie_id = m.id "
                "LEFT JOIN video_title_names tn ON tn.kind = 'movie' AND tn.tmdb_id = m.tmdb_id "
                "WHERE m.has_file=1 AND m.hands_off=0 "
                "ORDER BY m.title COLLATE NOCASE, f.size_bytes DESC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def rename_owned_episode_files(self) -> list:
        """Every owned episode file with the show/episode context the naming
        templates need (mass rename, P7)."""
        conn = self._get_connection()
        try:
            with_sql, naming_cols, naming_joins = _episode_naming_sql(conn)
            rows = conn.execute(
                with_sql
                + "SELECT e.id AS episode_id, e.season_number, e.episode_number, "
                "e.title AS episode_title, s.title AS show_title, "
                "s.tmdb_id AS show_tmdb_id, s.imdb_id AS show_imdb_id, s.tvdb_id AS show_tvdb_id, "
                # $year for episode templates: stored year, else the premiere
                # year from first_air_date (enrichment fills that even when the
                # server omits ProductionYear) — heals existing NULL-year rows
                # without waiting for a deep scan (musicagine).
                "COALESCE(s.year, CAST(substr(NULLIF(s.first_air_date, ''), 1, 4) AS INTEGER)) AS show_year, "
                "f.id AS file_id, f.relative_path, f.size_bytes, f.resolution, f.quality, "
                "f.video_codec, f.audio_languages, f.subtitle_languages, f.release_source, "
                + naming_cols + " "
                "FROM episodes e JOIN shows s ON s.id = e.show_id "
                "JOIN media_files f ON f.episode_id = e.id" + naming_joins + " "
                "WHERE e.has_file=1 AND s.hands_off=0 "
                "ORDER BY s.title COLLATE NOCASE, e.season_number, e.episode_number").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def repair_owned_episode_files(self) -> list:
        """Every owned episode with each of its files (quality/runtime checks) —
        the episode twin of repair_owned_movie_files. ``runtime_minutes`` prefers
        the EPISODE's own runtime, falling back to the show's typical episode
        runtime (TMDB episode_run_time) when the episode row has none."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT e.id AS episode_id, e.season_number, e.episode_number, "
                "e.title AS episode_title, s.id AS show_id, s.title AS show_title, "
                "s.year AS show_year, s.tmdb_id AS show_tmdb_id, s.tvdb_id AS show_tvdb_id, "
                "COALESCE(e.runtime_minutes, s.runtime_minutes) AS runtime_minutes, "
                "f.id AS file_id, f.relative_path, f.size_bytes, f.resolution, f.quality, "
                "f.video_codec, f.audio_codec, f.release_source, f.runtime_seconds "
                "FROM episodes e JOIN shows s ON s.id = e.show_id "
                "JOIN media_files f ON f.episode_id = e.id "
                "WHERE e.has_file=1 AND s.hands_off=0 "
                "ORDER BY s.title COLLATE NOCASE, e.season_number, e.episode_number, "
                "f.size_bytes DESC").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def episode_title_for(self, tmdb_id, season, episode) -> str | None:
        """An episode's title for the naming template: the library's episode
        row, else a wishlist row's. None when neither knows a real one."""
        try:
            tid, sn, en = int(tmdb_id), int(season), int(episode)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            for sql in (
                "SELECT e.title FROM episodes e JOIN shows s ON s.id = e.show_id "
                "WHERE s.tmdb_id=? AND e.season_number=? AND e.episode_number=? "
                "AND e.title IS NOT NULL AND TRIM(e.title) <> ''",
                "SELECT episode_title FROM video_wishlist WHERE kind='episode' AND tmdb_id=? "
                "AND season_number=? AND episode_number=? "
                "AND episode_title IS NOT NULL AND TRIM(episode_title) <> ''",
            ):
                for (title,) in conn.execute(sql, (tid, sn, en)).fetchall():
                    if real_episode_title(title):
                        return str(title).strip()
            return None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def get_expected_runtime_seconds(self, kind: str, media_id, season=None, episode=None) -> float | None:
        """The known runtime (seconds) of a download's item, for the import's
        duration-vs-expected check. Movies: the film's TMDB runtime. Episodes: the
        exact episode's runtime, else the show's typical episode runtime. None when
        unknown — the import must never reject on a guess."""
        try:
            mid = int(str(media_id or "").strip() or 0)
        except (TypeError, ValueError):
            return None
        if mid <= 0:
            return None
        conn = self._get_connection()
        try:
            minutes = None
            if str(kind or "").lower() == "movie":
                row = conn.execute(
                    "SELECT runtime_minutes FROM movies WHERE tmdb_id=?", (mid,)).fetchone()
                minutes = (row["runtime_minutes"] if row else None)
            else:
                try:
                    sn, en = int(season), int(episode)
                except (TypeError, ValueError):
                    sn = en = None
                if sn is not None and en is not None:
                    row = conn.execute(
                        "SELECT COALESCE(e.runtime_minutes, s.runtime_minutes) AS m "
                        "FROM episodes e JOIN shows s ON s.id = e.show_id "
                        "WHERE (s.tvdb_id=? OR s.tmdb_id=?) "
                        "AND e.season_number=? AND e.episode_number=?",
                        (mid, mid, sn, en)).fetchone()
                    minutes = (row["m"] if row else None)
                if not minutes:
                    row = conn.execute(
                        "SELECT runtime_minutes FROM shows WHERE tvdb_id=? OR tmdb_id=?",
                        (mid, mid)).fetchone()
                    minutes = (row["runtime_minutes"] if row else None)
            try:
                minutes = float(minutes) if minutes else 0
            except (TypeError, ValueError):
                minutes = 0
            return minutes * 60 if minutes > 0 else None
        except Exception:   # noqa: BLE001 - a lookup failure skips the check, never blocks import
            return None
        finally:
            conn.close()

    def media_file_stored_path(self, file_id) -> str | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT relative_path FROM media_files WHERE id=?",
                               (int(file_id),)).fetchone()
            return row["relative_path"] if row else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def set_media_file_stored_path(self, file_id, new_path) -> bool:
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE media_files SET relative_path=? WHERE id=?",
                               (str(new_path), int(file_id)))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("set_media_file_stored_path failed")
            return False
        finally:
            conn.close()

    def repair_movie_metadata_gaps(self) -> list:
        """Owned movies with enrichment gaps: unmatched, or missing overview /
        genres / poster / backdrop. Returns the raw signals; the job decides
        (user-locked blank fields are deliberate and get filtered there)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT m.id AS movie_id, m.tmdb_id, m.title, m.year, m.tmdb_match_status, "
                "m.locked_fields, "
                "(m.overview IS NULL OR m.overview='') AS no_overview, "
                "(m.poster_url IS NULL OR m.poster_url='') AS no_poster, "
                "(m.backdrop_url IS NULL OR m.backdrop_url='') AS no_backdrop, "
                "NOT EXISTS (SELECT 1 FROM movie_genres mg WHERE mg.movie_id=m.id) AS no_genres "
                "FROM movies m WHERE m.has_file=1 "
                "AND (m.tmdb_match_status IS NULL OR m.tmdb_match_status<>'matched' "
                "     OR m.overview IS NULL OR m.overview='' "
                "     OR m.poster_url IS NULL OR m.poster_url='' "
                "     OR m.backdrop_url IS NULL OR m.backdrop_url='' "
                "     OR NOT EXISTS (SELECT 1 FROM movie_genres mg WHERE mg.movie_id=m.id)) "
                "ORDER BY m.title COLLATE NOCASE").fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def repair_match_rows(self) -> list:
        """every TMDB-matched movie and show with what the Wrong Matches job
        checks the match against: the row's own year and imdb id, the year
        TMDB's dates gave it, a file path (the year it's named with), its
        locks and padlock. the job picks the suspects, so this stays one
        pass over indexed lookups."""
        conn = self._get_connection()
        try:
            movies = conn.execute(
                "SELECT 'movie' AS kind, m.id, m.title, m.year, m.tmdb_id, m.imdb_id, "
                "NULL AS tvdb_id, substr(m.release_date, 1, 4) AS tmdb_year, m.locked_fields, "
                "COALESCE(m.hands_off, 0) AS hands_off, "
                "(SELECT f.relative_path FROM media_files f WHERE f.movie_id=m.id "
                " ORDER BY f.id LIMIT 1) AS path "
                "FROM movies m WHERE m.tmdb_id IS NOT NULL AND m.tmdb_match_status='matched'"
            ).fetchall()
            shows = conn.execute(
                "SELECT 'show' AS kind, s.id, s.title, s.year, s.tmdb_id, s.imdb_id, s.tvdb_id, "
                "substr(s.first_air_date, 1, 4) AS tmdb_year, s.locked_fields, "
                "COALESCE(s.hands_off, 0) AS hands_off, "
                "(SELECT f.relative_path FROM episodes e JOIN media_files f ON f.episode_id=e.id "
                " WHERE e.show_id=s.id ORDER BY f.id LIMIT 1) AS path "
                "FROM shows s WHERE s.tmdb_id IS NOT NULL AND s.tmdb_match_status='matched'"
            ).fetchall()
            out = []
            for r in list(movies) + list(shows):
                d = dict(r)
                d["locked_fields"] = sorted(self._parse_locked(d.get("locked_fields")))
                out.append(d)
            return out
        finally:
            conn.close()

    def forget_imdb_tmdb(self, imdb_id, kind: str, tmdb_id) -> int:
        """drop a remembered imdb -> tmdb link that names ``tmdb_id`` for that
        kind: a wrong match taught the map the wrong film, and the map is
        read before the network. the next lookup asks TMDB again."""
        col = "movie_tmdb" if kind == "movie" else "show_tmdb"
        conn = self._get_connection()
        try:
            cur = conn.execute(f"DELETE FROM imdb_tmdb_map WHERE imdb_id=? AND {col}=?",
                               (imdb_id, tmdb_id))
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            logger.debug("forget_imdb_tmdb failed for %s", imdb_id, exc_info=True)
            return 0
        finally:
            conn.close()

    def repair_duplicate_movies(self) -> dict:
        """Duplicate signals: {"rows": [[movie,…] same tmdb_id twice],
        "files": [{movie + its 2+ files}]} — both owned-only."""
        conn = self._get_connection()
        try:
            dup_rows = conn.execute(
                "SELECT m.id, m.tmdb_id, m.title, m.year, m.server_source, m.path "
                "FROM movies m WHERE m.has_file=1 AND m.hands_off=0 AND m.tmdb_id IN ("
                "  SELECT tmdb_id FROM movies WHERE has_file=1 AND tmdb_id IS NOT NULL "
                "  GROUP BY tmdb_id HAVING COUNT(*)>1) ORDER BY m.tmdb_id, m.id").fetchall()
            multi = conn.execute(
                "SELECT m.id AS movie_id, m.tmdb_id, m.title, m.year, "
                "f.id AS file_id, f.relative_path, f.size_bytes, f.resolution, f.quality, "
                "f.video_codec FROM movies m JOIN media_files f ON f.movie_id=m.id "
                "WHERE m.has_file=1 AND m.hands_off=0 AND m.id IN ("
                "  SELECT movie_id FROM media_files WHERE movie_id IS NOT NULL "
                "  GROUP BY movie_id HAVING COUNT(*)>1) "
                "ORDER BY m.id, f.size_bytes DESC").fetchall()
        finally:
            conn.close()
        by_tmdb: dict = {}
        for r in dup_rows:
            by_tmdb.setdefault(r["tmdb_id"], []).append(dict(r))
        by_movie: dict = {}
        for r in multi:
            by_movie.setdefault(r["movie_id"], []).append(dict(r))
        # a padlocked twin leaves its pair as one row: not a pair any more
        return {"rows": [g for g in by_tmdb.values() if len(g) > 1],
                "files": list(by_movie.values())}

    def repair_duplicate_episodes(self) -> list:
        """Episodes holding 2+ video files, newest-largest first — the TV half of
        the duplicate signal. Movies had this since the job shipped; episodes never
        did, so a season that upgraded and forked showed nothing anywhere.

        Returns [[file-row, …]] grouped per episode, each row carrying the show and
        SxxExx so a finding can name itself without a second lookup."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT e.id AS episode_id, e.season_number, e.episode_number, "
                "e.title AS episode_title, s.id AS show_id, s.title AS show_title, "
                "s.tmdb_id, f.id AS file_id, f.relative_path, f.size_bytes, "
                "f.resolution, f.quality, f.video_codec "
                "FROM episodes e "
                "JOIN seasons se ON se.id = e.season_id "
                "JOIN shows s ON s.id = se.show_id "
                "JOIN media_files f ON f.episode_id = e.id "
                "WHERE s.hands_off = 0 AND e.id IN ("
                "  SELECT episode_id FROM media_files WHERE episode_id IS NOT NULL "
                "  GROUP BY episode_id HAVING COUNT(*)>1) "
                "ORDER BY s.title, e.season_number, e.episode_number, f.size_bytes DESC"
            ).fetchall()
        except sqlite3.Error:
            logger.exception("repair_duplicate_episodes failed")
            return []
        finally:
            conn.close()
        by_ep: dict = {}
        for r in rows:
            by_ep.setdefault(r["episode_id"], []).append(dict(r))
        return list(by_ep.values())

    def repair_watched_movies(self) -> list:
        """Every OWNED movie with its watch state + largest file — the
        watched-cleanup job's source (age filtering happens in the job)."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT m.id AS movie_id, m.tmdb_id, m.title, m.year, "
                "m.play_count, m.last_viewed_at, m.view_offset_ms, m.added_at, "
                "f.relative_path, f.size_bytes "
                "FROM movies m JOIN media_files f ON f.movie_id = m.id "
                "WHERE m.has_file = 1 AND m.hands_off = 0 "
                "AND f.id = (SELECT f2.id FROM media_files f2 WHERE f2.movie_id = m.id "
                "            ORDER BY f2.size_bytes DESC LIMIT 1)")]
        finally:
            conn.close()

    def repair_movie_watch_by_profile(self) -> dict:
        """{movie_id: {profile_id: {play_count, last_viewed_at, view_offset_ms}}}
        from every profile's own watch state -- what Watched Cleanup weighs
        beside the owner's shared columns (#1941)."""
        conn = self._get_connection()
        try:
            out: dict = {}
            for r in conn.execute(
                    "SELECT profile_id, item_id, play_count, last_viewed_at, view_offset_ms "
                    "FROM video_watch_state WHERE kind = 'movie'"):
                out.setdefault(r["item_id"], {})[r["profile_id"]] = {
                    "play_count": r["play_count"], "last_viewed_at": r["last_viewed_at"],
                    "view_offset_ms": r["view_offset_ms"]}
            return out
        finally:
            conn.close()

    def watch_last_activity(self, profile_ids=()) -> dict:
        """When each viewer last watched ANY movie or episode: ``owner`` from the
        shared columns, plus each of ``profile_ids`` from its own rows. None when
        nothing carries a date."""
        conn = self._get_connection()
        try:
            owner = conn.execute(
                "SELECT MAX(d) FROM (SELECT MAX(last_viewed_at) AS d FROM movies "
                "UNION ALL SELECT MAX(last_viewed_at) FROM episodes)").fetchone()[0]
            out = {"owner": owner, "profiles": {}}
            for pid in profile_ids:
                out["profiles"][int(pid)] = conn.execute(
                    "SELECT MAX(last_viewed_at) FROM video_watch_state WHERE profile_id = ?",
                    (int(pid),)).fetchone()[0]
            return out
        finally:
            conn.close()

    def movie_file_paths(self, movie_id) -> list:
        """Every stored file for a movie ({relative_path, size_bytes}), largest
        first — so a cleanup recycles ALL versions of a multi-part movie, not
        just the biggest one (which would orphan the rest)."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT relative_path, size_bytes FROM media_files "
                "WHERE movie_id=? ORDER BY size_bytes DESC", (int(movie_id),))]
        finally:
            conn.close()

    # ── Shelf Life (core/video/shelf_life.py, repair/shelf_life.py) ──────────
    _SL_RATING_COLS = ("rating", "imdb_rating", "rt_rating", "metacritic", "anilist_score",
                       "trakt_votes", "trakt_lists", "awards", "streaming_status", "streaming_count")

    def shelf_life_movies(self, trust_after_days: int = 90) -> list:
        """every owned movie with what Shelf Life scores it on: ratings,
        streaming, runtime, when it came into the library, the owner's watch
        state and the size of all its files.

        the server's add date (Plex addedAt / Jellyfin DateCreated) often comes
        from the file, and an *arr that stamps files with the release date makes
        it the release date. so it only counts when it falls trust_after_days or
        more after the release; otherwise it's the day SoulSync first saw the
        movie (``added_from`` says which), so a title's time unwatched is never
        overstated."""
        cols = ", ".join("m." + c for c in self._SL_RATING_COLS)
        trusted = ("(m.server_added_at IS NOT NULL AND m.release_date IS NOT NULL "
                   "AND julianday(m.server_added_at) - julianday(m.release_date) >= ?)")
        days = int(trust_after_days)
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT m.id, m.tmdb_id, m.server_source, m.title, m.year, "
                f"CASE WHEN {trusted} THEN m.server_added_at ELSE m.added_at END AS added_at, "
                f"CASE WHEN {trusted} THEN 'server' ELSE 'first_seen' END AS added_from, "
                "m.runtime_minutes, m.hands_off, "
                "m.play_count, m.last_viewed_at, m.view_offset_ms, " + cols + ", "
                "(SELECT COALESCE(SUM(f.size_bytes), 0) FROM media_files f WHERE f.movie_id = m.id) "
                "AS size_bytes "
                "FROM movies m WHERE m.has_file = 1", (days, days))]
        finally:
            conn.close()

    def shelf_life_shows(self, trust_after_days: int = 90) -> list:
        """every show with at least one owned episode, with ratings, streaming,
        airing status, the owned episodes' size and runtime (an episode with no
        runtime borrows the show's), and the owner's watch state over those
        episodes: how many watched, plays, last watch, and the last watch of an
        episode left part-way.

        it came into the library with its earliest episode whose server add
        date falls trust_after_days or more after that episode aired (an earlier
        one may be the air date stamped on the file); with none, the day
        SoulSync first saw the show (``added_from`` says which)."""
        cols = ", ".join("s." + c for c in self._SL_RATING_COLS)
        trusted = ("MIN(CASE WHEN e.added_at IS NOT NULL AND e.air_date IS NOT NULL "
                   "AND julianday(e.added_at) - julianday(e.air_date) >= ? THEN e.added_at END)")
        days = int(trust_after_days)
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT s.id, s.tmdb_id, s.server_source, s.title, s.year, s.status, s.series_type, s.hands_off, "
                f"COALESCE({trusted}, s.added_at) AS added_at, "
                f"CASE WHEN {trusted} IS NULL THEN 'first_seen' ELSE 'server' END AS added_from, "
                + cols + ", "
                "COUNT(e.id) AS owned_episodes, "
                "SUM(CASE WHEN COALESCE(e.play_count, 0) > 0 THEN 1 ELSE 0 END) AS watched_episodes, "
                "COALESCE(SUM(e.play_count), 0) AS plays, "
                "MAX(e.last_viewed_at) AS last_viewed_at, "
                "MAX(CASE WHEN COALESCE(e.view_offset_ms, 0) > 0 THEN e.last_viewed_at END) "
                "AS in_progress_at, "
                "SUM(COALESCE(e.runtime_minutes, s.runtime_minutes)) AS runtime_minutes, "
                "(SELECT COALESCE(SUM(f.size_bytes), 0) FROM media_files f "
                " JOIN episodes e2 ON e2.id = f.episode_id WHERE e2.show_id = s.id) AS size_bytes "
                "FROM shows s JOIN episodes e ON e.show_id = s.id AND e.has_file = 1 "
                "GROUP BY s.id", (days, days))]
        finally:
            conn.close()

    def shelf_life_show_watch_by_profile(self) -> dict:
        """{show_id: {profile_id: {watched_episodes, plays, last_viewed_at,
        in_progress_at}}} from each profile's own watch state, over owned
        episodes only -- the show-side twin of repair_movie_watch_by_profile."""
        conn = self._get_connection()
        try:
            out: dict = {}
            for r in conn.execute(
                    "SELECT e.show_id, w.profile_id, "
                    "SUM(CASE WHEN w.play_count > 0 THEN 1 ELSE 0 END) AS watched_episodes, "
                    "SUM(w.play_count) AS plays, MAX(w.last_viewed_at) AS last_viewed_at, "
                    "MAX(CASE WHEN w.view_offset_ms > 0 THEN w.last_viewed_at END) AS in_progress_at "
                    "FROM video_watch_state w JOIN episodes e ON e.id = w.item_id AND e.has_file = 1 "
                    "WHERE w.kind = 'episode' GROUP BY e.show_id, w.profile_id"):
                out.setdefault(r["show_id"], {})[r["profile_id"]] = {
                    "watched_episodes": r["watched_episodes"] or 0, "plays": r["plays"] or 0,
                    "last_viewed_at": r["last_viewed_at"], "in_progress_at": r["in_progress_at"]}
            return out
        finally:
            conn.close()

    def shelf_life_episode_shows(self, episode_ids) -> dict:
        """{episode id: show id} for owned episodes among ``episode_ids`` --
        how a play of one episode counts toward its show."""
        ids = [int(i) for i in (episode_ids or [])]
        out: dict = {}
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT id, show_id FROM episodes WHERE has_file = 1 AND id IN ({q})", chunk):
                    out[int(r[0])] = int(r[1])
            return out
        finally:
            conn.close()

    def shelf_life_external_index(self) -> dict:
        """how a play on a server the library wasn't scanned from finds its
        rows: {'movie': {tmdb id: [movie ids]}, 'show': {('tmdb'|'tvdb', id):
        [show ids]}, 'episode': {(show id, season, episode): episode id}}, for
        owned movies and episodes only."""
        out: dict = {"movie": {}, "show": {}, "episode": {}}
        conn = self._get_connection()
        try:
            for mid, tmdb in conn.execute(
                    "SELECT id, tmdb_id FROM movies WHERE has_file = 1 AND tmdb_id IS NOT NULL"):
                out["movie"].setdefault(int(tmdb), []).append(int(mid))
            for sid, tmdb, tvdb in conn.execute(
                    "SELECT id, tmdb_id, tvdb_id FROM shows WHERE tmdb_id IS NOT NULL OR tvdb_id IS NOT NULL"):
                if tmdb is not None:
                    out["show"].setdefault(("tmdb", int(tmdb)), []).append(int(sid))
                if tvdb is not None:
                    out["show"].setdefault(("tvdb", int(tvdb)), []).append(int(sid))
            for eid, sid, sn, en in conn.execute(
                    "SELECT id, show_id, season_number, episode_number FROM episodes WHERE has_file = 1"):
                out["episode"][(int(sid), int(sn), int(en))] = int(eid)
            return out
        finally:
            conn.close()

    def shelf_life_requests(self) -> dict:
        """{(kind, tmdb_id): {profile_id, available_at}} -- the latest APPROVED
        movie or show request per title."""
        conn = self._get_connection()
        try:
            out: dict = {}
            for r in conn.execute(
                    "SELECT kind, tmdb_id, profile_id, available_at FROM video_requests "
                    "WHERE status = 'approved' AND kind IN ('movie', 'show') AND tmdb_id > 0 "
                    "ORDER BY COALESCE(resolved_at, created_at), id"):
                out[(r["kind"], int(r["tmdb_id"]))] = {"profile_id": r["profile_id"],
                                                        "available_at": r["available_at"]}
            return out
        finally:
            conn.close()

    def shelf_life_failed_grabs(self) -> dict:
        """{(kind, media_source, media_id): count} of grabs that failed or failed
        to import, from the download history. media_source is 'tmdb' (grabbed
        from the TMDB page) or 'library' (NULL on older rows counts as library)."""
        conn = self._get_connection()
        try:
            return {(r["kind"], r["src"], str(r["media_id"])): int(r["n"]) for r in conn.execute(
                "SELECT kind, COALESCE(media_source, 'library') AS src, media_id, COUNT(*) AS n "
                "FROM video_download_history WHERE outcome IN ('failed', 'import_failed') "
                "AND media_id IS NOT NULL AND kind IN ('movie', 'show') "
                "GROUP BY kind, src, media_id")}
        finally:
            conn.close()

    def shelf_life_grab_history_ids(self) -> set:
        """{(kind, media_source, media_id)} of every title with ANY grab in the
        history -- a title never grabbed here has no grab data at all, which is
        not the same as grabbing it first time."""
        conn = self._get_connection()
        try:
            return {(r["kind"], r["src"], str(r["media_id"])) for r in conn.execute(
                "SELECT DISTINCT kind, COALESCE(media_source, 'library') AS src, media_id "
                "FROM video_download_history WHERE media_id IS NOT NULL AND kind IN ('movie', 'show')")}
        finally:
            conn.close()

    def shelf_life_followed_airing(self, profile_ids) -> set:
        """tmdb ids of shows still airing that someone follows: an explicit
        follow, or the default follow an airing library show has for every
        profile that hasn't muted it (the watchlist's own rule). airing is
        the calendar's loose rule (_LOOSE_ACTIVE_SHOW_SQL): a show whose
        status isn't known yet counts as airing, the safe side for a delete."""
        pids = sorted({int(p) for p in (profile_ids or [])}) or [1]
        conn = self._get_connection()
        try:
            out = set()
            for r in conn.execute(
                    "SELECT s.tmdb_id, "
                    "(SELECT COUNT(*) FROM video_watchlist w WHERE w.kind = 'show' "
                    " AND w.tmdb_id = s.tmdb_id AND w.state = 'follow') AS follows, "
                    "(SELECT COUNT(DISTINCT w.profile_id) FROM video_watchlist w WHERE w.kind = 'show' "
                    " AND w.tmdb_id = s.tmdb_id AND w.state IN ('mute', 'picked') AND w.profile_id IN ("
                    + ",".join("?" * len(pids)) + ")) AS mutes "
                    "FROM shows s WHERE s.tmdb_id IS NOT NULL AND "
                    # the calendar's loose rule: a show with no status yet is
                    # not assumed ended, so an enrichment gap never lets it go
                    "(s.status IS NULL OR TRIM(s.status) = '' "
                    " OR LOWER(s.status) NOT IN ('ended', 'canceled', 'cancelled'))", pids):
                if r["follows"] or r["mutes"] < len(pids):
                    out.add(int(r["tmdb_id"]))
            return out
        finally:
            conn.close()

    def shelf_life_pending_entities(self, finding_type: str) -> set:
        """entity ids of PENDING findings of one type (e.g. 'm:12' for
        watched_cleanup), so two jobs never flag the same title."""
        conn = self._get_connection()
        try:
            return {r["entity_id"] for r in conn.execute(
                "SELECT entity_id FROM video_repair_findings WHERE finding_type = ? "
                "AND status = 'pending' AND entity_id IS NOT NULL", (finding_type,))}
        finally:
            conn.close()

    def shelf_life_keeps(self) -> set:
        """{(kind, tmdb_id)} an admin marked Keep."""
        conn = self._get_connection()
        try:
            return {(r["kind"], int(r["tmdb_id"])) for r in conn.execute(
                "SELECT kind, tmdb_id FROM video_shelf_life_keep")}
        finally:
            conn.close()

    def shelf_life_badges(self, kind: str) -> dict:
        """{item_id: {score, gate}} for every title of one kind the job stored,
        for the library page's badges and sort (none of the reasons)."""
        if kind not in ("movie", "show"):
            return {}
        conn = self._get_connection()
        try:
            return {r["item_id"]: {"score": r["score"], "gate": r["gate"]} for r in conn.execute(
                "SELECT item_id, score, gate FROM video_shelf_life WHERE kind = ?", (kind,))}
        finally:
            conn.close()

    def shelf_life_scored(self, kind: str) -> bool:
        """has the Shelf Life job stored any result for this kind yet?"""
        if kind not in ("movie", "show"):
            return False
        conn = self._get_connection()
        try:
            return conn.execute("SELECT 1 FROM video_shelf_life WHERE kind = ? LIMIT 1", (kind,)).fetchone() is not None
        finally:
            conn.close()

    def shelf_life_title(self, kind: str, item_id) -> dict | None:
        """{id, tmdb_id, title, year} of one library movie or show, or None."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return None
        conn = self._get_connection()
        try:
            r = conn.execute(f"SELECT id, tmdb_id, title, year FROM {table} WHERE id = ?", (int(item_id),)).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    def shelf_life_set_keep(self, kind: str, tmdb_id, keep: bool, set_by=None) -> bool:
        """mark (or unmark) a title Keep. False for a bad kind or no tmdb id."""
        if kind not in ("movie", "show") or not tmdb_id:
            return False
        conn = self._get_connection()
        try:
            if keep:
                conn.execute("INSERT INTO video_shelf_life_keep (kind, tmdb_id, set_by) VALUES (?, ?, ?) "
                             "ON CONFLICT(kind, tmdb_id) DO UPDATE SET set_by = excluded.set_by, "
                             "set_at = datetime('now')", (kind, int(tmdb_id), set_by))
            else:
                conn.execute("DELETE FROM video_shelf_life_keep WHERE kind = ? AND tmdb_id = ?",
                             (kind, int(tmdb_id)))
            conn.commit()
            return True
        finally:
            conn.close()

    def shelf_life_save(self, kind: str, results: list) -> int:
        """replace a kind's stored scores with this run's: each result is
        {item_id, score, gate, signals, reasons, size_bytes}. a title the run
        didn't score (gone from the library) drops out. returns rows written."""
        if kind not in ("movie", "show"):
            return 0
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM video_shelf_life WHERE kind = ?", (kind,))
            conn.executemany(
                "INSERT INTO video_shelf_life (kind, item_id, score, gate, signals_json, reasons_json, "
                "size_bytes) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(kind, int(r["item_id"]), r.get("score"), r.get("gate"),
                  json.dumps(r.get("signals") or {}), json.dumps(r.get("reasons") or []),
                  r.get("size_bytes")) for r in results])
            conn.commit()
            return len(results)
        finally:
            conn.close()

    def shelf_life_get(self, kind: str, item_ids) -> dict:
        """{item_id: {score, gate, signals, reasons, size_bytes, scored_at}} for
        the ids given; a title never scored is simply absent."""
        ids = [int(i) for i in (item_ids or [])]
        if kind not in ("movie", "show") or not ids:
            return {}
        conn = self._get_connection()
        try:
            out = {}
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                for r in conn.execute(
                        "SELECT item_id, score, gate, signals_json, reasons_json, size_bytes, scored_at "
                        "FROM video_shelf_life WHERE kind = ? AND item_id IN (" + ",".join("?" * len(chunk)) + ")",
                        [kind] + chunk):
                    out[r["item_id"]] = {"score": r["score"], "gate": r["gate"],
                                         "signals": json.loads(r["signals_json"] or "{}"),
                                         "reasons": json.loads(r["reasons_json"] or "[]"),
                                         "size_bytes": r["size_bytes"], "scored_at": r["scored_at"]}
            return out
        finally:
            conn.close()

    def repair_mark_movie_fileless(self, movie_id) -> None:
        """After a cleanup fix recycled the movie's file: reflect reality now
        (has_file=0, file rows gone) instead of waiting for the weekly deep
        scan — exactly the state that scan would find."""
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM media_files WHERE movie_id=?", (int(movie_id),))
            conn.execute("UPDATE movies SET has_file=0, updated_at=datetime('now') WHERE id=?",
                         (int(movie_id),))
            conn.commit()
        finally:
            conn.close()

    def media_file_paths(self, prefix: str | None = None, limit: int | None = None) -> list:
        """the server paths of library files, every one or those on one drive
        (``prefix``, forward or back slashes), for the drive map"""
        conn = self._get_connection()
        try:
            if prefix:
                p = str(prefix).replace("\\", "/").rstrip("/")
                sql = ("SELECT relative_path FROM media_files WHERE "
                       "REPLACE(relative_path, '\\', '/') = ? OR REPLACE(relative_path, '\\', '/') LIKE ? ESCAPE '!' "
                       "ORDER BY id")
                like = p.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "/%"
                args = [p, like]
            else:
                sql, args = "SELECT relative_path FROM media_files", []
            if limit:
                sql += " LIMIT ?"
                args.append(int(limit))
            return [r[0] for r in conn.execute(sql, args).fetchall() if r[0]]
        finally:
            conn.close()

    def media_files_unprobed(self, limit: int = 300) -> list:
        """owned movie/episode files soulsync hasn't read the languages of yet
        (audio_languages NULL), biggest first so a run covers the most
        watched-looking files. the media info job's source."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT f.id AS file_id, f.relative_path, f.size_bytes, "
                "COALESCE(m.title, s.title) AS title, e.season_number AS season, "
                "e.episode_number AS episode "
                "FROM media_files f "
                "LEFT JOIN movies m ON m.id = f.movie_id "
                "LEFT JOIN episodes e ON e.id = f.episode_id "
                "LEFT JOIN shows s ON s.id = e.show_id "
                "WHERE " + _UNPROBED + " "
                "ORDER BY f.size_bytes DESC LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def media_files_unprobed_count(self) -> int:
        conn = self._get_connection()
        try:
            return int(conn.execute(
                "SELECT COUNT(*) FROM media_files f WHERE " + _UNPROBED).fetchone()[0])
        finally:
            conn.close()

    def repair_library_files(self) -> list:
        """Every owned movie/episode file with the fields the naming templates
        need — the naming-conformance job's source."""
        conn = self._get_connection()
        try:
            movies = [dict(r) for r in conn.execute(
                "SELECT 'movie' AS scope, m.id AS item_id, m.id AS title_id, f.id AS file_id, "
                "m.title, m.year, m.tmdb_id, m.imdb_id, NULL AS tvdb_id, "
                "NULL AS season, NULL AS episode, "
                "NULL AS episode_title, NULL AS series, NULL AS absolute_number, NULL AS series_type, "
                "f.relative_path, f.size_bytes, f.quality, f.resolution, f.video_codec, f.audio_languages, f.subtitle_languages, f.edition, "
                # tmdb's names for the film: a file named by its full title
                # still conforms when the server shows a short one (#2826)
                "tn.original AS title_original, tn.regional AS title_regional "
                "FROM movies m JOIN media_files f ON f.movie_id = m.id "
                "LEFT JOIN video_title_names tn ON tn.kind = 'movie' AND tn.tmdb_id = m.tmdb_id "
                "WHERE m.has_file = 1 AND m.hands_off = 0")]
            with_sql, naming_cols, naming_joins = _episode_naming_sql(conn)
            eps = [dict(r) for r in conn.execute(
                with_sql
                + "SELECT 'episode' AS scope, e.id AS item_id, e.show_id AS title_id, f.id AS file_id, "
                "s.title AS title, "
                # the show's year, as mass rename reads it -- a NULL here rendered
                # every '$series ($year)' episode path without its year
                "COALESCE(s.year, CAST(substr(NULLIF(s.first_air_date, ''), 1, 4) AS INTEGER)) AS year, "
                "s.tmdb_id, s.imdb_id, s.tvdb_id, "
                "e.season_number AS season, e.episode_number AS episode, "
                "e.title AS episode_title, s.title AS series, "
                + naming_cols + ", "
                "f.relative_path, f.size_bytes, f.quality, f.resolution, f.video_codec, f.audio_languages, f.subtitle_languages, f.edition "
                "FROM episodes e JOIN shows s ON e.show_id = s.id "
                "JOIN media_files f ON f.episode_id = e.id" + naming_joins + " "
                "WHERE e.has_file = 1 AND s.hands_off = 0")]
            return movies + eps
        finally:
            conn.close()

    _TITLE_FILE_COLS = (
        "f.id AS file_id, f.relative_path, f.size_bytes, f.quality, f.resolution, "
        "f.video_codec, f.audio_languages, f.subtitle_languages, f.audio_codec, f.audio_channels, f.dynamic_range, f.atmos, "
        "f.release_source, f.runtime_seconds, f.added_at, f.aspect, f.edition")

    def library_title_files(self, kind: str, item_id) -> list:
        """every stored file of one movie, or of every episode of one show, one
        row per FILE, carrying what the naming templates and the library tab
        need. same field names as repair_library_files so the naming code reads
        both. [] for an unknown title."""
        try:
            item_id = int(item_id)
        except (TypeError, ValueError):
            return []
        conn = self._get_connection()
        try:
            if kind == "movie":
                sql = ("SELECT 'movie' AS scope, m.id AS item_id, m.title, m.year, "
                       "m.tmdb_id, m.imdb_id, NULL AS tvdb_id, NULL AS season, NULL AS episode, "
                       "NULL AS episode_title, NULL AS series, NULL AS absolute_number, "
                       "NULL AS series_type, tn.original AS title_original, "
                       "tn.regional AS title_regional, " + self._TITLE_FILE_COLS + " "
                       "FROM movies m JOIN media_files f ON f.movie_id = m.id "
                       "LEFT JOIN video_title_names tn ON tn.kind = 'movie' AND tn.tmdb_id = m.tmdb_id "
                       "WHERE m.id = ? ORDER BY f.size_bytes DESC")
            elif kind == "show":
                with_sql, naming_cols, naming_joins = _episode_naming_sql(conn, item_id)
                sql = (with_sql + "SELECT 'episode' AS scope, e.id AS item_id, s.title AS title, "
                       "COALESCE(s.year, CAST(substr(NULLIF(s.first_air_date, ''), 1, 4) AS INTEGER)) AS year, "
                       "s.tmdb_id, s.imdb_id, s.tvdb_id, e.season_number AS season, "
                       "e.episode_number AS episode, e.title AS episode_title, s.title AS series, "
                       + naming_cols + ", "
                       + self._TITLE_FILE_COLS + " "
                       "FROM episodes e JOIN shows s ON e.show_id = s.id "
                       "JOIN media_files f ON f.episode_id = e.id" + naming_joins + " "
                       "WHERE s.id = ? ORDER BY e.season_number, e.episode_number, f.size_bytes DESC")
            else:
                return []
            return [dict(r) for r in conn.execute(sql, (item_id,))]
        except sqlite3.Error:
            logger.exception("library_title_files failed for %s %s", kind, item_id)
            return []
        finally:
            conn.close()

    def show_library_meta(self, show_id, watcher=None) -> dict | None:
        """the show-level management fields the library tab reads.
        ``watcher``: whose watched count (see _watch_cols)."""
        conn = self._get_connection()
        try:
            r = conn.execute(f"SELECT {_show_watched_sql('s', watcher)} AS watched_episodes, "
                             "s.series_type, s.monitored, s.quality_profile_id "
                             "FROM shows s WHERE s.id = ?", (int(show_id),)).fetchone()
            return dict(r) if r else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def library_show_episodes(self, show_id, watcher=None) -> list:
        """every episode row of one show, owned or not, for the library tab's
        season breakdown. ordered by season, then episode. ``watcher``: whose
        watch state (see _watch_cols)."""
        try:
            show_id = int(show_id)
        except (TypeError, ValueError):
            return []
        join, pc, _lv, vo = _watch_cols("e", "episode", watcher)
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT e.id, e.season_number, e.episode_number, e.title, e.air_date, "
                f"e.has_file, e.monitored, {pc} AS play_count, {vo} AS view_offset_ms, "
                "e.runtime_minutes, COALESCE(se.monitored, 1) AS season_monitored, "
                # the tab's pictures: an episode's still and its season's poster
                "(e.still_url IS NOT NULL AND e.still_url <> '') AS has_still, "
                "se.id AS season_id, "
                "(se.poster_url IS NOT NULL AND se.poster_url <> '') AS season_has_poster "
                f"FROM episodes e LEFT JOIN seasons se ON se.id = e.season_id{join} "
                "WHERE e.show_id = ? ORDER BY e.season_number, e.episode_number", (show_id,))]
        except sqlite3.Error:
            logger.exception("library_show_episodes failed for %s", show_id)
            return []
        finally:
            conn.close()

    def library_file_row(self, file_id) -> dict | None:
        """one stored file with its title's naming fields (the shape of a
        library_title_files row), or None."""
        try:
            file_id = int(file_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT movie_id, episode_id FROM media_files WHERE id = ?",
                             (file_id,)).fetchone()
            if not r:
                return None
            if r["movie_id"] is not None:
                kind, owner = "movie", r["movie_id"]
            elif r["episode_id"] is not None:
                row = conn.execute("SELECT show_id FROM episodes WHERE id = ?",
                                   (r["episode_id"],)).fetchone()
                if not row:
                    return None
                kind, owner = "show", row["show_id"]
            else:
                return None
        finally:
            conn.close()
        for row in self.library_title_files(kind, owner):
            if row["file_id"] == file_id:
                return row
        return None

    def library_file_rows(self, file_ids) -> dict:
        """{file id: its library_title_files row} for many files at once.
        each title is read one time however many of its files were asked
        for (library_file_row reads the whole title per file)."""
        try:
            ids = sorted({int(i) for i in (file_ids or [])})
        except (TypeError, ValueError):
            return {}
        owners: set = set()
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                for r in conn.execute(
                        "SELECT f.movie_id, e.show_id FROM media_files f LEFT JOIN episodes e "
                        f"ON e.id = f.episode_id WHERE f.id IN ({','.join('?' * len(chunk))})",
                        chunk):
                    if r[0] is not None:
                        owners.add(("movie", int(r[0])))
                    elif r[1] is not None:
                        owners.add(("show", int(r[1])))
        except sqlite3.Error:
            logger.exception("library_file_rows failed")
            return {}
        finally:
            conn.close()
        want, out = set(ids), {}
        for kind, owner in owners:
            for row in self.library_title_files(kind, owner):
                if row["file_id"] in want:
                    out[row["file_id"]] = row
        return out

    def library_move_file(self, file_id, episode_id) -> dict | None:
        """hand one stored file to another episode of the SAME show: the fix
        for a file filed under the wrong episode. both episodes' has_file
        follow. returns {from_episode, to_episode, show_id}, or None when the
        file is a movie's, either episode is unknown, or they are different
        shows (a file never changes show here; that is Fix match)."""
        try:
            file_id, episode_id = int(file_id), int(episode_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            f = conn.execute("SELECT episode_id FROM media_files WHERE id = ?", (file_id,)).fetchone()
            if not f or f["episode_id"] is None:
                return None
            old = conn.execute("SELECT id, show_id FROM episodes WHERE id = ?", (f["episode_id"],)).fetchone()
            new = conn.execute("SELECT id, show_id FROM episodes WHERE id = ?", (episode_id,)).fetchone()
            if not old or not new or old["show_id"] != new["show_id"]:
                return None
            if old["id"] != new["id"]:
                conn.execute("UPDATE media_files SET episode_id = ? WHERE id = ?", (new["id"], file_id))
                conn.execute("UPDATE episodes SET has_file = 1 WHERE id = ?", (new["id"],))
                left = conn.execute("SELECT COUNT(*) AS n FROM media_files WHERE episode_id = ?",
                                    (old["id"],)).fetchone()["n"]
                if not left:
                    conn.execute("UPDATE episodes SET has_file = 0 WHERE id = ?", (old["id"],))
                conn.commit()
            return {"from_episode": old["id"], "to_episode": new["id"], "show_id": new["show_id"]}
        except sqlite3.Error:
            logger.exception("library_move_file failed for %s -> %s", file_id, episode_id)
            return None
        finally:
            conn.close()

    def library_title_grabs(self, kind: str, tmdb_id) -> list:
        """the downloads that landed for one title, newest first: where each
        file on the library tab came from. ``kind`` is movie|show; a show's
        rows are its episodes' and its season packs'. [] for a title with no
        tmdb id or no history."""
        if not tmdb_id:
            return []
        types = ("movie",) if kind == "movie" else ("episode", "show")
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT season_number, episode_number, release_title, source, username, "
                "dest_path, quality_label, completed_at FROM video_download_history "
                "WHERE media_source = 'tmdb' AND media_id = ? AND outcome = 'completed' "
                "AND dest_path IS NOT NULL AND media_type IN (%s) ORDER BY id DESC LIMIT 2000"
                % ",".join("?" * len(types)), (str(tmdb_id), *types))]
        except sqlite3.Error:
            return []
        finally:
            conn.close()

    def library_drop_file(self, file_id) -> dict | None:
        """forget one stored file after it was deleted from disk, and flip its
        movie/episode to fileless when it was the last copy -- the state the
        next deep scan would find. returns {kind, item_id, remaining} or None."""
        try:
            file_id = int(file_id)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT movie_id, episode_id FROM media_files WHERE id = ?",
                             (file_id,)).fetchone()
            if not r:
                return None
            conn.execute("DELETE FROM media_files WHERE id = ?", (file_id,))
            if r["movie_id"] is not None:
                kind, item_id, col, table = "movie", r["movie_id"], "movie_id", "movies"
            else:
                kind, item_id, col, table = "episode", r["episode_id"], "episode_id", "episodes"
            left = conn.execute(f"SELECT COUNT(*) AS n FROM media_files WHERE {col} = ?",
                                (item_id,)).fetchone()["n"]
            if not left:
                extra = ", updated_at=datetime('now')" if table == "movies" else ""
                conn.execute(f"UPDATE {table} SET has_file=0{extra} WHERE id = ?", (item_id,))
            conn.commit()
            return {"kind": kind, "item_id": item_id, "remaining": left}
        except sqlite3.Error:
            logger.exception("library_drop_file failed for %s", file_id)
            return None
        finally:
            conn.close()

    # ── deleting a whole title (core/video/delete_title.py) ──────────────────
    # every read and write the title delete needs. the title is addressed by
    # its library row; anything keyed by tmdb id is matched on the kind too,
    # because a movie and a show can share a tmdb id.

    def title_delete_rows(self, kind: str, item_id) -> list:
        """the library row ids one delete takes: the row itself plus any
        stale twin of it (same tmdb id, same server -- a Plex re-key leaves
        one behind until the next deep scan). [] for an unknown row."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        if not table:
            return []
        conn = self._get_connection()
        try:
            r = conn.execute(f"SELECT id, tmdb_id, server_source FROM {table} WHERE id = ?",
                             (int(item_id),)).fetchone()
            if not r:
                return []
            if r["tmdb_id"] is None:
                return [int(r["id"])]
            return [int(x["id"]) for x in conn.execute(
                f"SELECT id FROM {table} WHERE tmdb_id = ? AND server_source IS ? ORDER BY id",
                (r["tmdb_id"], r["server_source"]))]
        except (sqlite3.Error, TypeError, ValueError):
            return []
        finally:
            conn.close()

    def title_delete_episode_ids(self, show_ids) -> list:
        """every episode row of the given shows (the findings sweep keys some
        findings by episode)."""
        ids = [int(i) for i in show_ids or []]
        if not ids:
            return []
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            return [int(r["id"]) for r in conn.execute(
                f"SELECT id FROM episodes WHERE show_id IN ({ph})", ids)]
        finally:
            conn.close()

    def title_wishlist_count(self, kind: str, tmdb_id) -> int:
        """wishlist rows for the title across EVERY profile."""
        dbkind = {"movie": "movie", "show": "episode"}.get(kind)
        if not dbkind or not tmdb_id:
            return 0
        conn = self._get_connection()
        try:
            return int(conn.execute(
                "SELECT COUNT(*) FROM video_wishlist WHERE kind=? AND tmdb_id=?",
                (dbkind, int(tmdb_id))).fetchone()[0])
        finally:
            conn.close()

    def title_watchlist_followers(self, kind: str, tmdb_id) -> list:
        """profile ids that FOLLOW the title on the watchlist (explicit follows;
        an airing library show is also followed by default unless muted)."""
        if kind != "show" or not tmdb_id:
            return []
        conn = self._get_connection()
        try:
            return [int(r["profile_id"]) for r in conn.execute(
                "SELECT profile_id FROM video_watchlist WHERE kind='show' AND tmdb_id=? "
                "AND state='follow' ORDER BY profile_id", (int(tmdb_id),))]
        finally:
            conn.close()

    def _title_download_where(self, kind: str, tmdb_id, library_ids):
        """(sql, args) matching the title's rows in video_downloads: grabbed
        from its TMDB page (media_id = tmdb id) or its library page (media_id
        = a library row id; older and manual rows leave media_source NULL).
        A show's single-episode grabs are kind='episode' rows carrying the
        SHOW's id, so a show matches both kinds."""
        kinds = ("show", "episode") if kind == "show" else (kind,)
        conds, args = [], []
        if tmdb_id:
            conds.append("(media_source='tmdb' AND media_id=?)")
            args.append(str(int(tmdb_id)))
        for i in library_ids or []:
            conds.append("((media_source='library' OR media_source IS NULL) AND media_id=?)")
            args.append(str(int(i)))
        if not conds:
            return None, []
        where = ("kind IN (" + ",".join("?" * len(kinds)) + ") AND ("
                 + " OR ".join(conds) + ")")
        return where, list(kinds) + args

    def title_active_downloads(self, kind: str, tmdb_id, library_ids) -> list:
        """the title's downloads still in flight (queued .. importing)."""
        from core.video.stats import ACTIVE_STATUSES
        where, args = self._title_download_where(kind, tmdb_id, library_ids)
        if not where:
            return []
        ph = ",".join("?" * len(ACTIVE_STATUSES))
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                f"SELECT * FROM video_downloads WHERE {where} AND status IN ({ph}) ORDER BY id",
                args + list(ACTIVE_STATUSES))]
        finally:
            conn.close()

    def title_seeding_torrents(self, kind: str, tmdb_id, library_ids) -> int:
        """completed torrent grabs of the title the client may still be seeding
        (the seeding sweep hasn't released them). delete leaves these alone."""
        where, args = self._title_download_where(kind, tmdb_id, library_ids)
        if not where:
            return 0
        conn = self._get_connection()
        try:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM video_downloads WHERE {where} AND status='completed' "
                "AND source='torrent' AND client_ref IS NOT NULL AND client_ref <> '' "
                "AND COALESCE(seed_released, 0) = 0", args).fetchone()[0])
        finally:
            conn.close()

    def title_pending_requests(self, kind: str, tmdb_id) -> list:
        """pending requests for the title from every profile (a show's
        episode requests included)."""
        kinds = {"movie": ("movie",), "show": ("show", "episode")}.get(kind)
        if not kinds or not tmdb_id:
            return []
        ph = ",".join("?" * len(kinds))
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                f"SELECT * FROM video_requests WHERE kind IN ({ph}) AND tmdb_id=? "
                "AND status='pending' ORDER BY id", (*kinds, int(tmdb_id)))]
        finally:
            conn.close()

    def deny_title_requests(self, kind: str, tmdb_id, *, resolved_by,
                            admin_response=None) -> list:
        """deny every pending request for the title, from every profile, and
        return the rows denied (only those this call flipped)."""
        rows = self.title_pending_requests(kind, tmdb_id)
        if not rows:
            return []
        ids = [int(r["id"]) for r in rows]
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            conn.execute(
                f"UPDATE video_requests SET status='denied', admin_response=?, resolved_by=?, "
                f"resolved_at=datetime('now') WHERE status='pending' AND id IN ({ph})",
                (admin_response, int(resolved_by), *ids))
            conn.commit()
            taken = {int(r["id"]) for r in conn.execute(
                f"SELECT id FROM video_requests WHERE id IN ({ph}) AND status='denied' "
                f"AND resolved_by=?", (*ids, int(resolved_by)))}
            return [r for r in rows if int(r["id"]) in taken]
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("deny_title_requests failed")
            return []
        finally:
            conn.close()

    def _title_findings_where(self, kind: str, row_ids, episode_ids, file_ids):
        """(sql, args) matching PENDING repair findings about the title: keyed
        by its movie/show row (a show's missing-episodes key is
        '<show id>:<signature>'), one of its episodes or files, or naming the
        row in their details."""
        parts, args = [], []
        rows = [str(int(i)) for i in row_ids or []]
        if rows:
            ph = ",".join("?" * len(rows))
            parts.append(f"(entity_type=? AND entity_id IN ({ph}))")
            args += [kind, *rows]
            if kind == "show":
                parts += ["(entity_type='show' AND entity_id LIKE ?)" for _ in rows]
                args += [f"{r}:%" for r in rows]
            key = "$.movie_id" if kind == "movie" else "$.show_id"
            parts.append(f"(CAST(json_extract(details_json, '{key}') AS TEXT) IN ({ph}))")
            args += rows
        eps = [str(int(i)) for i in episode_ids or []]
        if eps:
            parts.append(f"(entity_type='episode' AND entity_id IN ({','.join('?' * len(eps))}))")
            args += eps
        files = [str(int(i)) for i in file_ids or []]
        if files:
            parts.append(f"(entity_type='file' AND entity_id IN ({','.join('?' * len(files))}))")
            args += files
        if not parts:
            return None, []
        return "status='pending' AND (" + " OR ".join(parts) + ")", args

    def title_pending_findings(self, kind: str, row_ids, episode_ids=(), file_ids=()) -> int:
        """pending repair findings about the title (see _title_findings_where)."""
        where, args = self._title_findings_where(kind, row_ids, episode_ids, file_ids)
        if not where:
            return 0
        conn = self._get_connection()
        try:
            return int(conn.execute(
                f"SELECT COUNT(*) FROM video_repair_findings WHERE {where}", args).fetchone()[0])
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def resolve_title_findings(self, kind: str, row_ids, episode_ids=(), file_ids=(),
                               action="Title deleted") -> int:
        """close the title's pending findings as resolved, so nothing is left
        to approve that would act on a title that's gone."""
        where, args = self._title_findings_where(kind, row_ids, episode_ids, file_ids)
        if not where:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE video_repair_findings SET status='resolved', user_action=?, "
                f"resolved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE {where}",
                [action, *args])
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("resolve_title_findings failed")
            return 0
        finally:
            conn.close()

    def titles_in_soulsync_folders(self) -> dict:
        """Movie and show rows whose every file sits in one of soulsync's own
        folders (the recycle bin, quarantine, staging): a recycled title a
        media server indexed as if it were media, like the "Ss Recycle" show
        of #2526. Only the rows; the files are never touched here.

        The LIKE prefilter keeps this to the handful of rows with a bin-ish
        segment, so it's cheap to run after every scan."""
        from core.video.recycle import in_soulsync_folder
        like = ("relative_path LIKE '%recycle%' OR relative_path LIKE '%quarantine%' "
                "OR relative_path LIKE '%soulsync_atomic_staging%' OR relative_path LIKE '%.deleted%'")
        conn = self._get_connection()
        try:
            out: dict = {"movie": [], "show": []}
            movie_ids = {r[0] for r in conn.execute(
                f"SELECT DISTINCT movie_id FROM media_files WHERE movie_id IS NOT NULL AND ({like})")}
            for mid in movie_ids:
                paths = [r[0] for r in conn.execute(
                    "SELECT relative_path FROM media_files WHERE movie_id=?", (mid,))]
                if paths and all(in_soulsync_folder(p) for p in paths):
                    out["movie"].append(int(mid))
            show_ids = {r[0] for r in conn.execute(
                "SELECT DISTINCT e.show_id FROM media_files f JOIN episodes e ON e.id=f.episode_id "
                f"WHERE f.episode_id IS NOT NULL AND ({like.replace('relative_path', 'f.relative_path')})")}
            for sid in show_ids:
                paths = [r[0] for r in conn.execute(
                    "SELECT f.relative_path FROM media_files f JOIN episodes e ON e.id=f.episode_id "
                    "WHERE e.show_id=?", (sid,))]
                if paths and all(in_soulsync_folder(p) for p in paths):
                    out["show"].append(int(sid))
            # a title named after the bin itself, with or without file rows
            # left (plex's "ss recycle", #2643)
            from core.video.recycle import is_soulsync_folder_title
            for kind, table in (("movie", "movies"), ("show", "shows")):
                for rid, title in conn.execute(
                        f"SELECT id, title FROM {table} WHERE title LIKE '%recycle%' "
                        "OR title LIKE '%quarantine%' OR title LIKE '%staging%'"):
                    if is_soulsync_folder_title(title) and int(rid) not in out[kind]:
                        out[kind].append(int(rid))
            return out
        finally:
            conn.close()

    def titles_on_server(self, server_source) -> dict:
        """how many of the library's titles are filed under this server"""
        conn = self._get_connection()
        try:
            return {t: conn.execute(f"SELECT COUNT(*) FROM {t} WHERE server_source=?",
                                    (server_source,)).fetchone()[0] for t in ("movies", "shows")}
        finally:
            conn.close()

    def movies_sharing_a_file(self, server_source: str) -> list:
        """movie rows of one server that hold the very same file as another
        row of it, the one to forget from each pair (#2642): soulsync's own
        row ("ss:") when the server's has its file by name and size, else the
        newer of two rows at one path. rows only, files untouched"""
        conn = self._get_connection()
        try:
            drop: set = set()
            # one path, two rows
            for r in conn.execute(
                    "SELECT GROUP_CONCAT(DISTINCT m.id) AS ids FROM media_files f JOIN movies m ON m.id=f.movie_id "
                    "WHERE m.server_source=? GROUP BY f.relative_path HAVING COUNT(DISTINCT m.id) > 1",
                    (server_source,)):
                ids = sorted(int(i) for i in str(r["ids"]).split(","))
                rows = {x["id"]: x for x in conn.execute(
                    f"SELECT id, server_id FROM movies WHERE id IN ({','.join('?' * len(ids))})", ids)}
                keep = next((i for i in ids if not str(rows[i]["server_id"]).startswith("ss:")), ids[0])
                drop.update(i for i in ids if i != keep)
            # soulsync's row next to the server's, same file by name and size
            ours = conn.execute(
                "SELECT m.id, m.tmdb_id, f.relative_path, f.size_bytes FROM movies m "
                "JOIN media_files f ON f.movie_id=m.id "
                "WHERE m.server_id LIKE 'ss:%' AND m.server_source IN (?, 'soulsync') AND f.size_bytes >= ?",
                (server_source, _SAME_FILE_MIN_BYTES)).fetchall()
            files: dict = {}
            tmdb_of: dict = {}
            for r in ours:
                files.setdefault(r["id"], set()).add(
                    (self._file_name(r["relative_path"]), r["size_bytes"], self._folder_name(r["relative_path"])))
                tmdb_of[r["id"]] = r["tmdb_id"]
            for mid, mine in files.items():
                if mid in drop:
                    continue
                twins = None
                for name, size, folder in mine:
                    # the same file: its name and size. a file the server has
                    # only just found has no size yet (plex reads it later):
                    # then its name, in a folder of the same name or under the
                    # same movie, is the file (#2661)
                    holders = set()
                    for x in conn.execute(
                            "SELECT f.movie_id, f.relative_path, f.size_bytes, m.tmdb_id FROM media_files f "
                            "JOIN movies m ON m.id=f.movie_id "
                            "WHERE (f.size_bytes=? OR f.size_bytes IS NULL OR f.size_bytes=0) "
                            "AND m.server_source=? AND m.server_id NOT LIKE 'ss:%'",
                            (size, server_source)):
                        if self._file_name(x["relative_path"]) != name:
                            continue
                        if x["size_bytes"] == size or (
                                self._folder_name(x["relative_path"]) == folder
                                or (x["tmdb_id"] is not None and x["tmdb_id"] == tmdb_of.get(mid))):
                            holders.add(x["movie_id"])
                    twins = holders if twins is None else twins & holders
                if twins:
                    drop.add(mid)
            return sorted(drop)
        finally:
            conn.close()

    def movie_files_sharing_tmdb(self, server_source: str) -> list:
        """[{movie_id, tmdb_id, relative_path}]: the files of this server's
        owned movie rows that share a TMDB id with another of its owned rows,
        what core/video/stale_copies.py checks after a scan (#2663)"""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT m.id AS movie_id, m.tmdb_id, f.relative_path FROM movies m "
                "JOIN media_files f ON f.movie_id=m.id "
                "WHERE m.server_source=? AND m.has_file=1 AND m.tmdb_id IN ("
                "  SELECT tmdb_id FROM movies WHERE server_source=? AND has_file=1 "
                "  AND tmdb_id IS NOT NULL GROUP BY tmdb_id HAVING COUNT(*) > 1)",
                (server_source, server_source))]
        finally:
            conn.close()

    def forget_movie_files(self, movie_ids) -> int:
        """the file rows of these movies go and each is marked fileless; the
        movie rows stay, with their history (#2663). how many rows changed"""
        ids = [int(i) for i in movie_ids or []]
        if not ids:
            return 0
        conn = self._get_connection()
        try:
            n = 0
            for at in range(0, len(ids), 500):
                chunk = ids[at:at + 500]
                ph = ",".join("?" * len(chunk))
                conn.execute(f"DELETE FROM media_files WHERE movie_id IN ({ph})", chunk)
                n += conn.execute(f"UPDATE movies SET has_file=0, updated_at=datetime('now') "
                                  f"WHERE id IN ({ph}) AND has_file=1", chunk).rowcount
            conn.commit()
            return n
        finally:
            conn.close()

    def shows_sharing_a_file(self, server_source: str) -> list:
        """show rows of one server whose episode files another row of it
        already holds, the one to forget from each pair (#2855, the shows'
        #2642): soulsync's own row ("ss:") when one server show has every one
        of its files by name and size, else a row whose every path another
        row lists too (the server listing one folder twice). a row with an
        episode file of its own is never forgotten. rows only, files untouched"""
        conn = self._get_connection()
        try:
            paths: dict = {}
            named: dict = {}
            ss: set = set()
            for r in conn.execute(
                    "SELECT s.id, s.server_id, f.relative_path, f.size_bytes FROM shows s "
                    "JOIN episodes e ON e.show_id = s.id JOIN media_files f ON f.episode_id = e.id "
                    "WHERE s.server_source=? OR (s.server_source='soulsync' AND s.server_id LIKE 'ss:%')",
                    (server_source,)):
                if str(r["server_id"]).startswith("ss:"):
                    ss.add(r["id"])
                if r["relative_path"]:
                    paths.setdefault(r["id"], set()).add(r["relative_path"])
                    named.setdefault(r["id"], set()).add((self._file_name(r["relative_path"]), r["size_bytes"]))
            servers = [i for i in paths if i not in ss]
            drop: set = set()
            # one folder listed twice: a row whose every path another row has
            holders: dict = {}
            for sid in servers:
                for p in paths[sid]:
                    holders.setdefault(p, set()).add(sid)
            for sid in sorted(servers, reverse=True):
                others = set.intersection(*(holders[p] for p in paths[sid])) - {sid} - drop
                if others and any(paths[o] >= paths[sid] for o in others):
                    drop.add(sid)
            # soulsync's row beside the server's: every big file of it held by
            # one server show, by name and size
            for sid in ss:
                mine = {(n, z) for n, z in named.get(sid, ()) if z and z >= _SAME_FILE_MIN_BYTES}
                if not mine or mine != named.get(sid, set()):
                    continue
                if any(o not in drop and mine <= named[o] for o in servers):
                    drop.add(sid)
            return sorted(drop)
        finally:
            conn.close()

    def drop_files_in_soulsync_folders(self) -> int:
        """Forget the file rows that point into soulsync's own folders (a copy
        of a kept title the server indexed in the recycle bin, #2526). A movie
        or episode left with no file is marked fileless, as a scan would find
        it. Rows only: the files in the bin stay restorable."""
        from core.video.recycle import in_soulsync_folder
        like = ("relative_path LIKE '%recycle%' OR relative_path LIKE '%quarantine%' "
                "OR relative_path LIKE '%soulsync_atomic_staging%' OR relative_path LIKE '%.deleted%'")
        conn = self._get_connection()
        try:
            rows = [r for r in conn.execute(
                f"SELECT id, movie_id, episode_id, relative_path FROM media_files WHERE {like}")
                if in_soulsync_folder(r[3])]
            if not rows:
                return 0
            for at in range(0, len(rows), 500):
                chunk = [r[0] for r in rows[at:at + 500]]
                conn.execute(f"DELETE FROM media_files WHERE id IN ({','.join('?' * len(chunk))})", chunk)
            for mid in {r[1] for r in rows if r[1] is not None}:
                conn.execute("UPDATE movies SET has_file=0, updated_at=datetime('now') WHERE id=? AND NOT "
                             "EXISTS (SELECT 1 FROM media_files WHERE movie_id=?)", (mid, mid))
            for eid in {r[2] for r in rows if r[2] is not None}:
                conn.execute("UPDATE episodes SET has_file=0 WHERE id=? AND NOT "
                             "EXISTS (SELECT 1 FROM media_files WHERE episode_id=?)", (eid, eid))
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def drop_title_rows(self, kind: str, row_ids) -> int:
        """forget the title's library rows; seasons, episodes and file rows go
        with them (ON DELETE CASCADE). what the next deep scan would do once
        the server has let go of it, done now. an 'I have this' link to one of
        the rows goes too: row ids can be handed out again, and a stale link
        would point a TMDB title at whatever gets the id next."""
        table = {"movie": "movies", "show": "shows"}.get(kind)
        ids = [int(i) for i in row_ids or []]
        if not table or not ids:
            return 0
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            conn.execute(f"DELETE FROM video_manual_matches WHERE kind=? AND library_id IN ({ph})",
                         (kind, *ids))
            cur = conn.execute(f"DELETE FROM {table} WHERE id IN ({ph})", ids)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def repair_stale_wishlist(self) -> list:
        """Wishlist rows whose target is ALREADY OWNED, annotated with the owned
        files' resolutions — the audit job judges them against the cutoff:
        owned-below-cutoff rows are LEGITIMATE (upgrade-until keeps them for a
        better copy); owned-at-cutoff and quality-unreadable rows are clutter."""
        conn = self._get_connection()
        try:
            # each wish against the files of its own library (#2501): a Movies
            # wish is judged by the Movies file, never the 4K one
            movies = [r for r in conn.execute(
                "SELECT w.id AS wishlist_id, 'movie' AS kind, w.tmdb_id, w.title, "
                "w.poster_url, NULL AS season_number, NULL AS episode_number, "
                "(SELECT m.id FROM movies m WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 LIMIT 1) "
                "AS library_id, "
                "(SELECT GROUP_CONCAT(f.resolution) FROM movies m "
                "  JOIN media_files f ON f.movie_id=m.id "
                "  WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 AND " + _file_scope_sql("f") + ") "
                "AS owned_resolutions, "
                "EXISTS (SELECT 1 FROM movies m JOIN media_files f ON f.movie_id=m.id "
                "  WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 AND " + _file_scope_sql("f") + ") "
                "AS _in_scope "
                "FROM video_wishlist w WHERE w.kind='movie' "
                "AND w.tmdb_id IN (SELECT tmdb_id FROM movies WHERE has_file=1 "
                "AND tmdb_id IS NOT NULL)").fetchall()
                if r["_in_scope"] or not conn.execute(
                    "SELECT 1 FROM media_files f JOIN movies m ON m.id = f.movie_id "
                    "WHERE m.tmdb_id = ? LIMIT 1", (r["tmdb_id"],)).fetchone()]
            movies = [{k: r[k] for k in r.keys() if k != "_in_scope"} for r in movies]
            eps = conn.execute(
                "SELECT w.id AS wishlist_id, 'episode' AS kind, w.tmdb_id, w.title, "
                "w.poster_url, w.season_number, w.episode_number, w.library_id, "
                "(SELECT GROUP_CONCAT(f.resolution) FROM episodes e "
                "  JOIN shows s ON e.show_id=s.id "
                "  JOIN media_files f ON f.episode_id=e.id "
                "  WHERE s.tmdb_id=w.tmdb_id AND e.season_number=w.season_number "
                "  AND e.episode_number=w.episode_number AND e.has_file=1) "
                "  AS owned_resolutions "
                "FROM video_wishlist w WHERE w.kind='episode' "
                "AND EXISTS (SELECT 1 FROM episodes e JOIN shows s ON e.show_id=s.id "
                "  WHERE s.tmdb_id=w.tmdb_id AND e.season_number=w.season_number "
                "  AND e.episode_number=w.episode_number AND e.has_file=1)").fetchall()
            return [dict(r) for r in movies] + [dict(r) for r in eps]
        finally:
            conn.close()

    def repair_record_job_start(self, job_id: str) -> int:
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO video_repair_job_runs (job_id, started_at) "
                "VALUES (?, datetime('now'))", (job_id,))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    def repair_record_job_finish(self, run_id: int, *, items_scanned=0, findings_created=0,
                                 auto_fixed=0, errors=0, status="completed",
                                 error_text=None) -> None:
        """status is what really happened: completed, failed (the scan raised)
        or cancelled (stopped by hand). it was always 'completed', so the
        history couldn't tell a crash from a clean scan."""
        if status not in ("completed", "failed", "cancelled"):
            status = "completed"
        conn = self._get_connection()
        try:
            conn.execute(
                "UPDATE video_repair_job_runs SET finished_at=datetime('now'), "
                "duration_seconds=(julianday(datetime('now'))-julianday(started_at))*86400, "
                "items_scanned=?, findings_created=?, auto_fixed=?, errors=?, "
                "status=?, error_text=? WHERE id=?",
                (int(items_scanned), int(findings_created), int(auto_fixed),
                 int(errors), status, (str(error_text)[:500] if error_text else None),
                 int(run_id)))
            conn.commit()
        finally:
            conn.close()

    def repair_last_run(self, job_id: str):
        conn = self._get_connection()
        try:
            r = conn.execute(
                "SELECT * FROM video_repair_job_runs WHERE job_id=? "
                "ORDER BY started_at DESC, id DESC LIMIT 1", (job_id,)).fetchone()
            return dict(r) if r else None
        finally:
            conn.close()

    def repair_history(self, job_id=None, limit: int = 50) -> list:
        conn = self._get_connection()
        try:
            if job_id:
                rows = conn.execute(
                    "SELECT * FROM video_repair_job_runs WHERE job_id=? "
                    "ORDER BY started_at DESC, id DESC LIMIT ?", (job_id, int(limit))).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM video_repair_job_runs ORDER BY started_at DESC, id DESC "
                    "LIMIT ?", (int(limit),)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    # ── Issues: user-reported problems on library items (music standard) ──────
    # Lifecycle open → in_progress → resolved | dismissed (reopenable). Resolved
    # issues are RETAINED. Non-admin reads are force-scoped to the caller.

    _ISSUE_UPDATABLE = {"status", "priority", "admin_response", "resolved_by",
                        "resolved_at", "title", "description", "category"}

    @property
    def issue_threads(self):
        """comments, followers and the reporter's unread flag (core/issues)."""
        store = getattr(self, "_issue_threads", None)
        if store is None:
            from core.issues.thread_store import IssueThreadStore
            store = IssueThreadStore(self._get_connection, "video_issues",
                                     "video_issue_comments", "video_issue_followers")
            self._issue_threads = store
        return store

    def create_issue(self, profile_id: int, entity_type: str, entity_id, category: str,
                     title: str, description: str = "", snapshot_data=None,
                     priority: str = "normal", reporter_name=None) -> int:
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "INSERT INTO video_issues (profile_id, reporter_name, entity_type, entity_id, "
                "category, title, description, snapshot_data, priority) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (int(profile_id), reporter_name, entity_type, str(entity_id), category,
                 title, description or "", json.dumps(snapshot_data or {}),
                 priority if priority in ("low", "normal", "high") else "normal"))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()

    @staticmethod
    def _issue_row(r) -> dict:
        d = dict(r)
        try:
            d["snapshot_data"] = json.loads(d.get("snapshot_data") or "{}")
        except (ValueError, TypeError):
            d["snapshot_data"] = {}
        return d

    def get_issues(self, profile_id: int, status=None, category=None, entity_type=None,
                   limit: int = 100, offset: int = 0, is_admin: bool = False) -> list:
        """Open/urgent first (music ordering): open, in_progress, then the rest;
        high priority first inside each; newest first. Non-admin sees own only."""
        where, params = ["1=1"], []
        if not is_admin:
            # their own reports, and the ones they said they hit too
            followed = self.issue_threads.followed_issue_ids(int(profile_id))
            if followed:
                where.append("(profile_id=? OR id IN (%s))" % ",".join("?" * len(followed)))
                params.append(int(profile_id))
                params.extend(followed)
            else:
                where.append("profile_id=?")
                params.append(int(profile_id))
        for col, val in (("status", status), ("category", category),
                         ("entity_type", entity_type)):
            if val and val != "all":
                where.append(f"{col}=?")
                params.append(val)
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM video_issues WHERE " + " AND ".join(where) +
                " ORDER BY CASE status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 ELSE 2 END, "
                "CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
                "created_at DESC LIMIT ? OFFSET ?",
                (*params, max(1, min(200, int(limit or 100))), max(0, int(offset or 0)))
            ).fetchall()
            return [self._issue_row(r) for r in rows]
        finally:
            conn.close()

    def get_issue(self, issue_id: int):
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT * FROM video_issues WHERE id=?",
                             (int(issue_id),)).fetchone()
            return self._issue_row(r) if r else None
        finally:
            conn.close()

    def update_issue(self, issue_id: int, updates: dict) -> bool:
        fields = {k: v for k, v in (updates or {}).items() if k in self._ISSUE_UPDATABLE}
        if not fields:
            return False
        sets = ", ".join(f"{k}=?" for k in fields)
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE video_issues SET {sets}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (*fields.values(), int(issue_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def delete_issue(self, issue_id: int) -> bool:
        try:
            self.issue_threads.delete_thread(issue_id)
        except Exception:  # noqa: BLE001 - the issue row is the thing asked for
            logger.debug("video issue thread cleanup failed", exc_info=True)
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_issues WHERE id=?", (int(issue_id),))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def get_issue_counts(self, is_admin: bool = False, profile_id: int = 1) -> dict:
        w, params = ("", []) if is_admin else (" WHERE profile_id=?", [int(profile_id)])
        conn = self._get_connection()
        try:
            out = {"open": 0, "in_progress": 0, "resolved": 0, "dismissed": 0, "total": 0}
            for r in conn.execute(
                    f"SELECT status, COUNT(*) n FROM video_issues{w} GROUP BY status", params):
                if r["status"] in out:
                    out[r["status"]] = r["n"]
                out["total"] += r["n"]
            return out
        finally:
            conn.close()

    # ── User watchlist (curated follow-list: shows + people) ──────────────────
    # Mirrors the music watchlist_artists model: an explicit follow-list that may
    # include shows/people not in the library yet. Keyed on (profile_id, kind,
    # tmdb_id). The
    # monitoring/discovery engine is a later phase — these just manage membership.
    # An actively-airing library show (status present and not finished) is on the
    # watchlist BY DEFAULT — owning a still-running show means you want its new
    # episodes. The `state` rows store only explicit user decisions; this default
    # is computed at read time so it always tracks the library + a show's status.
    _ACTIVE_SHOW_SQL = ("status IS NOT NULL AND TRIM(status) <> '' "
                        "AND LOWER(status) NOT IN ('ended', 'canceled', 'cancelled')")
    # The calendar's status predicate: NULL/blank status is INCLUDED — an enrichment
    # gap must not hide an airing show. Used by the schedule refresh so its scope
    # matches the calendar's (a NULL-status airing show appears in the calendar and
    # gets auto-wishlisted, so the refresh must touch its schedule too).
    _LOOSE_ACTIVE_SHOW_SQL = ("(status IS NULL OR TRIM(status) = '' "
                              "OR LOWER(status) NOT IN ('ended', 'canceled', 'cancelled'))")

    @staticmethod
    def _resolve_show_library_id_on(conn, tmdb_id: int, server_source=None):
        sql = "SELECT id FROM shows WHERE tmdb_id=?"
        args: list = [int(tmdb_id)]
        if server_source:
            sql += " AND server_source=?"
            args.append(server_source)
        sql += " ORDER BY (server_source IS NULL), id LIMIT 1"
        row = conn.execute(sql, args).fetchone()
        return row[0] if row else None

    def resolve_show_library_id(self, tmdb_id: int, server_source=None):
        """Library show id for a TMDB show, or None when this server does not own it."""
        if not tmdb_id:
            return None
        conn = self._get_connection()
        try:
            return self._resolve_show_library_id_on(conn, int(tmdb_id), server_source)
        finally:
            conn.close()

    def add_to_watchlist(self, kind: str, tmdb_id: int, title: str,
                         poster_url: str | None = None, library_id: int | None = None,
                         server_source=None, profile_id: int = 1) -> bool:
        """Explicitly follow a show/person/studio (state='follow'). Idempotent upsert on
        (profile_id, kind, tmdb_id) — re-adding refreshes title/poster/library_id and clears
        any 'mute' tombstone. Returns True on success."""
        if kind not in ("show", "person", "studio") or not tmdb_id or not title:
            return False
        conn = self._get_connection()
        try:
            if library_id is None and kind == "show":
                # a follow from a TMDB page passes no library_id even when the show
                # is sitting right there in the library. without it the wishlist
                # writes get no poster and the watchlist card shows no counts.
                library_id = self._resolve_show_library_id_on(conn, int(tmdb_id), server_source)
            was = conn.execute("SELECT state FROM video_watchlist WHERE profile_id=? AND kind=? AND tmdb_id=?",
                               (int(profile_id), kind, int(tmdb_id))).fetchone()
            conn.execute(
                """INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, poster_url, library_id, state)
                   VALUES (?, ?, ?, ?, ?, ?, 'follow')
                   ON CONFLICT(profile_id, kind, tmdb_id) DO UPDATE SET
                       state='follow', title=excluded.title,
                       poster_url=COALESCE(excluded.poster_url, video_watchlist.poster_url),
                       library_id=COALESCE(excluded.library_id, video_watchlist.library_id)""",
                (int(profile_id), kind, int(tmdb_id), title, poster_url, library_id))
            conn.commit()
            # A refresh-upsert of an existing follow is not a new follow.
            if not (was and was["state"] == "follow"):
                _publish_video_event("video_watchlist_added",
                                     {"kind": kind, "title": title, **_event_picture(poster_url)}, owner=profile_id)
            return True
        except Exception:
            logger.exception("add_to_watchlist failed (%s %s)", kind, tmdb_id)
            return False
        finally:
            conn.close()

    def watchlist_profile_ids(self, kinds) -> list[int]:
        """profiles with at least one followed watchlist row of these kinds.
        the admin-owned scan automations use it to also scan every other
        profile's follows (the watchlist is per-profile)."""
        kinds = [str(k) for k in (kinds or []) if k]
        if not kinds:
            return []
        conn = self._get_connection()
        try:
            marks = ",".join("?" * len(kinds))
            return [int(r[0]) for r in conn.execute(
                "SELECT DISTINCT profile_id FROM video_watchlist "
                "WHERE state='follow' AND kind IN (" + marks + ") ORDER BY profile_id",
                kinds)]
        finally:
            conn.close()

    def followed_shows(self, profile_id: int = 1, server_source=None) -> list[dict]:
        """Explicitly-followed shows (state='follow') with their library status when
        owned (NULL for tmdb-only follows). ``server_source`` scopes the library_id
        resolution to one server — the airing automation's unowned-follow pass uses
        this so its definition of "unowned" matches the calendar pass's (which is
        server-scoped). Used by the watchlist-prune pass to drop shows that have
        since ended/been canceled."""
        conn = self._get_connection()
        try:
            # scoped=True: ignore the write-time w.library_id (resolved unscoped,
            # may point at a different server's row) — "unowned" means unowned
            # FOR THIS SERVER.
            resolved = self._wl_show_id(server_source, scoped=True)
            # ? order: the two server_source slots inside _wl_show_id() come
            # before the profile_id in the WHERE clause
            args: list = ([server_source] * 2 if server_source else []) + [int(profile_id)]
            return [dict(r) for r in conn.execute(
                "SELECT w.tmdb_id, w.title, " + resolved + " AS library_id, s.status "
                "FROM video_watchlist w LEFT JOIN shows s ON s.id = " + resolved +
                " WHERE w.profile_id=? AND w.kind='show' AND w.state='follow'", args)]
        finally:
            conn.close()

    def watchlist_continuing_shows(self, server_source=None, profile_id: int = 1) -> list[dict]:
        """Effective-watchlist shows that are IN the library (so they have an episodes table
        to refresh) and still airing — the set whose TMDB episode schedules the 'Refresh
        Airing TV Schedules' automation re-pulls so the calendar stays current. Skips
        tmdb-only follows (no episodes to refresh) and ended/canceled shows (no new episodes
        coming); unknown status is kept (never skip on uncertainty) — the status predicate
        matches the calendar's, so a NULL-status airing show the calendar wishlists also
        gets its schedule refreshed."""
        terminal = ("ended", "canceled", "cancelled")
        conn = self._get_connection()
        try:
            rows = self._effective_shows(conn, server_source, profile_id, loose_status=True)
        finally:
            conn.close()
        out, seen = [], set()
        for r in rows:
            lib = r.get("library_id")
            if lib is None or lib in seen:
                continue
            if str(r.get("status") or "").strip().lower() in terminal:
                continue
            seen.add(lib)
            out.append({"library_id": lib, "tmdb_id": r.get("tmdb_id"),
                        "title": r.get("title"), "status": r.get("status")})
        return out

    def stamp_filed_library(self, kind: str, tmdb_id, library_id) -> int:
        """Note which video library a title's own wishlist rows file into
        (#2029; the wanted list's library filter). kind 'movie' or 'show'
        (every episode row of the show). Writes only rows that change."""
        try:
            tmdb = int(tmdb_id)
        except (TypeError, ValueError):
            return 0
        wl_kind = "movie" if kind == "movie" else "episode"
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET filed_library_id=? WHERE kind=? AND tmdb_id=? "
                "AND video_library_id IS NULL AND filed_library_id IS NOT ?",
                (library_id, wl_kind, tmdb, library_id))
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            logger.exception("stamp_filed_library failed")
            return 0
        finally:
            conn.close()

    def get_movie_wishlist_profiles(self, tmdb_id: int, video_library_id=ANY_LIBRARY) -> list:
        """(profile_id, quality_profile_id) for every profile wishing this movie
        (in one library's row, #2029, when ``video_library_id`` is given)."""
        vsql, vargs = _vlib_clause(video_library_id)
        conn = self._get_connection()
        try:
            return [(r["profile_id"], r["quality_profile_id"]) for r in conn.execute(
                "SELECT profile_id, quality_profile_id FROM video_wishlist "
                "WHERE kind='movie' AND tmdb_id=?" + vsql, [int(tmdb_id)] + vargs)]
        finally:
            conn.close()

    def get_episode_wishlist_profiles(self, tmdb_id: int, season_number: int,
                                      episode_number: int) -> list:
        """(profile_id, quality_profile_id) for every profile wishing this episode."""
        conn = self._get_connection()
        try:
            return [(r["profile_id"], r["quality_profile_id"]) for r in conn.execute(
                "SELECT profile_id, quality_profile_id FROM video_wishlist "
                "WHERE kind='episode' AND tmdb_id=? AND season_number=? AND episode_number=?",
                (int(tmdb_id), int(season_number), int(episode_number)))]
        finally:
            conn.close()

    def wishing_profile_ids(self, *, kind: str, tmdb_id=None, season_number=None,
                            episode_number=None, youtube_id=None) -> list:
        """the profiles whose wishlist wants this title: a movie, one episode
        (or a whole season with no episode), or a youtube video. whose a
        download is when nobody grabbed it by hand. [] on any error."""
        conn = self._get_connection()
        try:
            if youtube_id:
                rows = conn.execute("SELECT DISTINCT profile_id FROM video_wishlist "
                                    "WHERE kind='video' AND source_id=?", (str(youtube_id),))
            elif kind == "movie" and tmdb_id:
                rows = conn.execute("SELECT DISTINCT profile_id FROM video_wishlist "
                                    "WHERE kind='movie' AND tmdb_id=?", (int(tmdb_id),))
            elif tmdb_id:
                sql = "SELECT DISTINCT profile_id FROM video_wishlist WHERE kind='episode' AND tmdb_id=?"
                args = [int(tmdb_id)]
                if season_number not in (None, ""):
                    sql += " AND season_number=?"
                    args.append(int(season_number))
                if episode_number not in (None, ""):
                    sql += " AND episode_number=?"
                    args.append(int(episode_number))
                rows = conn.execute(sql, args)
            else:
                return []
            return sorted(int(r[0]) for r in rows if r[0] is not None)
        except (sqlite3.Error, TypeError, ValueError):
            logger.debug("wishing_profile_ids failed", exc_info=True)
            return []
        finally:
            conn.close()

    def remove_from_watchlist(self, kind: str, tmdb_id: int, profile_id: int = 1, *,
                              keep_wishes: bool = False) -> bool:
        """Un-follow. Stored as a 'mute' tombstone (not a delete) so an
        actively-airing library show — watched by default — is not silently
        re-added. Returns True.

        A muted show's wished episodes aren't searched for any more;
        ``keep_wishes`` leaves them searching (a show that ended: its last
        episodes are still wanted).

        NOTE: The mute is permanent. If prune removes an ended show and TMDB
        later revives it (status flips, new season announced), the mute persists
        until the user manually re-follows. This is by design (prune_ended
        defaults True, config-gatable)."""
        if kind not in ("show", "person", "studio") or not tmdb_id:
            return False
        conn = self._get_connection()
        try:
            was = conn.execute("SELECT state, title FROM video_watchlist WHERE profile_id=? AND kind=? AND tmdb_id=?",
                               (int(profile_id), kind, int(tmdb_id))).fetchone()
            conn.execute(
                """INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, state)
                   VALUES (?, ?, ?, '', ?)
                   ON CONFLICT(profile_id, kind, tmdb_id) DO UPDATE SET state=excluded.state""",
                (int(profile_id), kind, int(tmdb_id), "picked" if keep_wishes else "mute"))
            conn.commit()
            # Only an actual follow → mute transition is an unfollow event
            # (muting something never followed is just a tombstone write).
            if was and was["state"] == "follow":
                _publish_video_event("video_watchlist_removed",
                                     {"kind": kind, "title": was["title"] or ""}, owner=profile_id)
            return True
        finally:
            conn.close()

    def only_picked_episodes(self, tmdb_id: int, profile_ids) -> None:
        """These profiles want just the episodes they picked (#3082): owning a
        season of a show that's still running doesn't put it on their
        watchlist. Not a mute: what they picked is still searched for. A show
        they follow stays followed.

        One that's new here stays off profile 1's watchlist too, unless it has
        its own say: the new-episode run is that profile's, and it follows
        every running show in the library."""
        tid = int(tmdb_id)
        pids = {int(p) for p in profile_ids or []}
        conn = self._get_connection()
        try:
            for pid in pids:
                conn.execute(
                    "INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, state) "
                    "VALUES (?, 'show', ?, '', 'picked') "
                    "ON CONFLICT(profile_id, kind, tmdb_id) DO UPDATE SET state='picked' "
                    "WHERE video_watchlist.state<>'follow'", (pid, tid))
            if 1 not in pids and conn.execute(
                    "SELECT 1 FROM shows WHERE tmdb_id=? LIMIT 1", (tid,)).fetchone() is None:
                conn.execute(
                    "INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, state) "
                    "VALUES (1, 'show', ?, '', 'picked') ON CONFLICT(profile_id, kind, tmdb_id) DO NOTHING",
                    (tid,))
            conn.commit()
        finally:
            conn.close()

    # A follow made from a TMDB page stores no library_id even when the show IS
    # owned. Resolving it by tmdb_id in an OR-join needed a GROUP BY, and with a
    # bare column SQLite then picks an ARBITRARY shows row — the wrong server's
    # counts when a title exists on two. A scalar subquery picks one row, always
    # the same one, and can be scoped to the active server.
    _WL_SHOW_ID = ("COALESCE(w.library_id, (SELECT s2.id FROM shows s2 "
                   "WHERE s2.tmdb_id = w.tmdb_id{srv} "
                   "ORDER BY (s2.server_source IS NULL), s2.id LIMIT 1))")
    # Server-scoped resolution: ignores the write-time w.library_id (which was
    # resolved unscoped and may point at a different server's row).
    _WL_SHOW_ID_SCOPED = ("(SELECT s2.id FROM shows s2 "
                          "WHERE s2.tmdb_id = w.tmdb_id AND s2.server_source = ? "
                          "ORDER BY s2.id LIMIT 1)")

    @classmethod
    def _wl_show_id(cls, server_source=None, scoped: bool = False) -> str:
        if scoped and server_source:
            return cls._WL_SHOW_ID_SCOPED
        return cls._WL_SHOW_ID.format(
            srv=" AND s2.server_source = ?" if server_source else "")

    # owned/total episode counts — joined off s.id in both queries below.
    # A show card's owned/total: the total is what you have plus what you still
    # want -- an episode with a file, or one that is monitored and has aired.
    # Unaired episodes and unmonitored ones (an unmonitored Specials season,
    # say) are not gaps, so they no longer drag the bar down. Same aired rule
    # as missing_episode_rows. Shared by the Library grid and Watchlist cards.
    # Specials are extras, not episodes: 24 of them beside a complete show of
    # 24 read as 24/48 (#3031).
    _SHOW_EPS_WANTED = ("e.has_file=1 OR (e.monitored=1 AND e.air_date IS NOT NULL "
                        "AND substr(e.air_date, 1, 10) <= date('now'))")
    _EPS_COLS = ("(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id AND e.season_number<>0 AND ("
                 + _SHOW_EPS_WANTED + ")) AS episode_count, "
                 "(SELECT COUNT(*) FROM episodes e WHERE e.show_id=s.id AND e.season_number<>0 "
                 "AND e.has_file=1) AS owned_count")

    def _effective_shows(self, conn, server_source, profile_id: int = 1,
                         loose_status: bool = False) -> list[dict]:
        """Explicit show follows ∪ actively-airing library shows (not muted),
        each carrying status + owned/total episode counts for the card chrome.
        ``loose_status`` uses the calendar's predicate (NULL/blank status kept) —
        for the schedule refresh, whose scope must match the calendar's."""
        out, seen = [], set()
        active_sql = self._LOOSE_ACTIVE_SHOW_SQL if loose_status else self._ACTIVE_SHOW_SQL
        # add_to_watchlist resolves library_id at write time; this resolves it at
        # READ time too, so the rows already written without one still show their
        # status pill and episode counts.
        resolved = self._wl_show_id(server_source, scoped=True)
        # ? order: the two server_source slots inside _wl_show_id() come before
        # the profile_id in the WHERE clause
        args: list = ([server_source] * 2 if server_source else []) + [int(profile_id)]
        for r in conn.execute(
                "SELECT w.tmdb_id, w.title, w.poster_url, " + resolved + " AS library_id, "
                "w.date_added, s.status, "
                + self._EPS_COLS +
                " FROM video_watchlist w LEFT JOIN shows s ON s.id = " + resolved +
                " WHERE w.profile_id=? AND w.kind='show' AND w.state='follow' "
                "ORDER BY w.date_added DESC, w.id DESC",
                args):
            d = dict(r); d["kind"] = "show"; out.append(d); seen.add(r["tmdb_id"])
        muted = {r["tmdb_id"] for r in conn.execute(
            "SELECT tmdb_id FROM video_watchlist WHERE profile_id=? AND kind='show' AND state IN ('mute', 'picked')",
            (int(profile_id),))}
        sql = ("SELECT s.tmdb_id, s.title, s.id AS library_id, s.status, " + self._EPS_COLS +
               " FROM shows s WHERE s.tmdb_id IS NOT NULL AND " + active_sql)
        args: list = []
        if server_source:
            sql += " AND s.server_source = ?"; args.append(server_source)
        sql += " ORDER BY COALESCE(s.sort_title, s.title) COLLATE NOCASE"
        for r in conn.execute(sql, args):
            tid = r["tmdb_id"]
            if tid in seen or tid in muted:
                continue
            seen.add(tid)
            out.append({"kind": "show", "tmdb_id": tid, "title": r["title"],
                        "poster_url": "/api/video/poster/show/%d" % r["library_id"],
                        "library_id": r["library_id"], "status": r["status"],
                        "episode_count": r["episode_count"], "owned_count": r["owned_count"],
                        "date_added": None, "auto": True})
        return out

    def anime_watchlist_tmdb_ids(self, shows) -> set:
        """Which effective-watchlist show rows (_effective_shows) are on the
        anime side: a follow by its TMDB id (anime_tmdb_sql, as its wishlist
        rows are), an airing library row by that row itself (anime_side_sql,
        on the active server). Empty while no anime library is usable."""
        auto = [r["library_id"] for r in shows if r.get("auto") and r.get("library_id") is not None]
        follows = [r["tmdb_id"] for r in shows if not r.get("auto") and r.get("tmdb_id") is not None]
        if not auto and not follows:
            return set()
        refs = self.anime_side_refs(show_ids=auto, tmdb_ids=follows)
        return {r["tmdb_id"] for r in shows
                if (r.get("library_id") in refs["ids"] if r.get("auto") else r.get("tmdb_id") in refs["tmdb_ids"])}

    def list_watchlist(self, kind: str | None = None, server_source=None, profile_id: int = 1) -> list[dict]:
        """Effective watchlist. Shows include the airing-library default; people and
        studios are explicit follows only.

        kind='anime' is the shows on the anime side (anime_watchlist_tmdb_ids)
        and kind='show' the rest, so every show is on exactly one tab; while no
        anime library is usable anime is empty and show is every show. no kind
        lists every show. an anime row is still kind 'show'."""
        conn = self._get_connection()
        try:
            people = []
            if kind in (None, "person"):
                for r in conn.execute(
                        "SELECT tmdb_id, title, poster_url, library_id, date_added, lookback_years "
                        "FROM video_watchlist WHERE profile_id=? AND kind='person' AND state='follow' "
                        "ORDER BY date_added DESC, id DESC", (int(profile_id),)):
                    d = dict(r); d["kind"] = "person"; people.append(d)
            studios = []
            if kind in (None, "studio"):
                for r in conn.execute(
                        "SELECT tmdb_id, title, poster_url, library_id, date_added, lookback_years "
                        "FROM video_watchlist WHERE profile_id=? AND kind='studio' AND state='follow' "
                        "ORDER BY date_added DESC, id DESC", (int(profile_id),)):
                    d = dict(r); d["kind"] = "studio"; studios.append(d)
            shows = self._effective_shows(conn, server_source, profile_id) if kind in (None, "show", "anime") else []
        finally:
            conn.close()
        if kind == "person":
            return people
        if kind == "studio":
            return studios
        if kind in ("show", "anime"):
            anime = self.anime_watchlist_tmdb_ids(shows)
            return [r for r in shows if (r["tmdb_id"] in anime) == (kind == "anime")]
        return shows + people + studios

    def watchlist_state(self, kind: str, tmdb_ids, server_source=None, profile_id: int = 1) -> dict:
        """{tmdb_id: True} for ids that are watched — explicit follow OR (for
        shows) an actively-airing library show that isn't muted. Hydrates buttons."""
        out: dict = {}
        ids = [int(x) for x in (tmdb_ids or []) if x]
        if kind not in ("show", "person", "studio") or not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):  # stay under SQLite's variable cap
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT tmdb_id FROM video_watchlist WHERE profile_id=? AND kind=? AND state='follow' "
                        f"AND tmdb_id IN ({ph})", [int(profile_id), kind] + chunk):
                    out[r["tmdb_id"]] = True
                if kind == "show":
                    muted = {r["tmdb_id"] for r in conn.execute(
                        f"SELECT tmdb_id FROM video_watchlist WHERE profile_id=? AND kind='show' "
                        f"AND state IN ('mute', 'picked') AND tmdb_id IN ({ph})", [int(profile_id)] + chunk)}
                    ssql = f"SELECT tmdb_id FROM shows WHERE tmdb_id IN ({ph}) AND " + self._ACTIVE_SHOW_SQL
                    sargs = list(chunk)
                    if server_source:
                        ssql += " AND server_source = ?"; sargs.append(server_source)
                    for r in conn.execute(ssql, sargs):
                        if r["tmdb_id"] not in muted:
                            out[r["tmdb_id"]] = True
            return out
        finally:
            conn.close()

    def watchlist_counts(self, server_source=None, profile_id: int = 1) -> dict:
        """{'show': n, 'person': n, 'studio': n, 'total': n} over the EFFECTIVE watchlist.

        While an anime library is usable anime is counted apart, as the
        watchlist's Anime tab lists it (anime_watchlist_tmdb_ids): 'anime'
        beside 'show', which leaves it out. 'total' is still every row. With
        none, the shape is as it was.

        COUNT queries, not list materialization: this used to call
        list_watchlist() three times just for len() — and the show pass runs
        _effective_shows with two correlated episode-count subqueries PER
        SHOW (~3s each on a 938-airing-show library), so the sidebar badge
        alone cost ~9s of database time per hit (perf sweep, Aug 2026). The
        counting rules mirror _effective_shows exactly: explicit follows,
        plus DISTINCT airing library shows that are neither followed nor
        muted."""
        conn = self._get_connection()
        try:
            def _follows(kind):
                return conn.execute(
                    "SELECT COUNT(*) FROM video_watchlist WHERE profile_id=? AND kind=? AND state='follow'",
                    (int(profile_id), kind,)).fetchone()[0]

            people = _follows("person")
            studios = _follows("studio")
            anime_on = bool(conn.execute("SELECT " + ANIME_SIDE_ON_SQL).fetchone()[0])
            # a follow is on a side by its TMDB id
            follow_side = anime_tmdb_sql("w.tmdb_id", gated=False) if anime_on else "0"
            follows = {int(r[0]): r[1] for r in conn.execute(
                "SELECT " + follow_side + " AS anime, COUNT(*) FROM video_watchlist w "
                "WHERE w.profile_id=? AND w.kind='show' AND w.state='follow' GROUP BY anime",
                (int(profile_id),))}
            # an airing library show by the row the list keeps for its TMDB id
            # (the first by name, as _effective_shows reads them)
            auto_sql = ("SELECT s.id, s.tmdb_id, ROW_NUMBER() OVER (PARTITION BY s.tmdb_id "
                        "ORDER BY COALESCE(s.sort_title, s.title) COLLATE NOCASE, s.id) AS rn FROM shows s "
                        "WHERE s.tmdb_id IS NOT NULL AND " + self._ACTIVE_SHOW_SQL +
                        " AND s.tmdb_id NOT IN (SELECT tmdb_id FROM video_watchlist "
                        "WHERE profile_id=? AND kind='show' AND state IN ('follow', 'mute', 'picked'))")
            args: list = [int(profile_id)]
            if server_source:
                auto_sql += " AND s.server_source = ?"
                args.append(server_source)
            auto_side = anime_side_sql("a", gated=False) if anime_on else "0"
            autos = {int(r[0]): r[1] for r in conn.execute(
                "WITH a AS MATERIALIZED (" + auto_sql + ") SELECT " + auto_side + " AS anime, COUNT(*) "
                "FROM a WHERE a.rn = 1 GROUP BY anime", args)}
            shows = follows.get(0, 0) + autos.get(0, 0)
            anime = follows.get(1, 0) + autos.get(1, 0)
            out = {"show": shows, "person": people, "studio": studios,
                   "total": shows + anime + people + studios}
            if anime_on:
                out["anime"] = anime
            return out
        finally:
            conn.close()

    # The watchlist page's show chips. A show is `unowned` when it is not in
    # the library at all, `missing` when it is and an aired, monitored episode
    # has no file, `complete` otherwise (episode_count is already "what you
    # have plus what you still want", see _SHOW_EPS_WANTED).
    WATCHLIST_SHOW_FILTERS = ("missing", "complete", "unowned")

    @staticmethod
    def _watchlist_show_gap(item: dict) -> int:
        """How many wanted episodes a followed show still lacks."""
        return max(0, int(item.get("episode_count") or 0) - int(item.get("owned_count") or 0))

    @classmethod
    def _watchlist_show_state(cls, item: dict) -> str:
        if item.get("library_id") is None:
            return "unowned"
        return "missing" if cls._watchlist_show_gap(item) else "complete"

    def query_watchlist(self, kind: str, *, search=None, sort="default", page=1, limit=60,
                        server_source=None, profile_id: int = 1, show_filter=None) -> dict:
        """One searched/sorted/paged slice of the effective watchlist for a kind —
        mirrors query_library's {items, pagination} shape so the page can paginate
        like the library. The effective list is bounded (follows + airing library
        shows), so it's computed then filtered/sorted/sliced rather than via SQL.

        Shows also answer ``facets``: how many are missing episodes, complete and
        not in the library, over the whole list (not the search), for the page's
        chips. ``show_filter`` narrows to one of WATCHLIST_SHOW_FILTERS; anything
        else is every show. kind='anime' is the anime shows (see list_watchlist)
        and answers the same way."""
        try:
            page = max(1, int(page or 1))
            limit = max(1, min(200, int(limit or 60)))
        except (TypeError, ValueError):
            page, limit = 1, 60
        shows = kind in ("show", "anime")
        items = self.list_watchlist(kind, server_source=server_source, profile_id=profile_id) if kind in ("show", "anime", "person", "studio") else []
        facets = None
        if shows:
            facets = {"all": len(items), "missing": 0, "complete": 0, "unowned": 0,
                      "missing_episodes": 0}
            for it in items:
                facets[self._watchlist_show_state(it)] += 1
                if it.get("library_id") is not None:
                    facets["missing_episodes"] += self._watchlist_show_gap(it)
            if show_filter in self.WATCHLIST_SHOW_FILTERS:
                items = [it for it in items if self._watchlist_show_state(it) == show_filter]
        s = (search or "").strip().lower()
        if s:
            items = [it for it in items if s in (it.get("title") or "").lower()]
        if sort == "added":   # opt-in: explicit follows (have a date) newest-first
            items.sort(key=lambda it: (it.get("date_added") or ""), reverse=True)
        elif sort == "missing" and shows:
            # the furthest behind first; ties (and everything complete) by name
            items.sort(key=lambda it: (
                -(self._watchlist_show_gap(it) if it.get("library_id") is not None else 0),
                (it.get("sort_title") or it.get("title") or "").strip().lower()))
        else:   # "default" / "title": alphabetical by name — a manual follow is no more
                # special than an auto-added airing show, so they sort together A–Z.
                # .strip() guards against dirty titles (e.g. a leading space from the
                # scan, which would otherwise sort before 'a').
            items.sort(key=lambda it: (it.get("sort_title") or it.get("title") or "").strip().lower())
        total = len(items)
        total_pages = max(1, (total + limit - 1) // limit)
        page = min(page, total_pages)
        start = (page - 1) * limit
        out = {"items": items[start:start + limit], "pagination": {
            "page": page, "total_pages": total_pages, "total_count": total,
            "has_prev": page > 1, "has_next": page < total_pages}}
        if facets is not None:
            out["facets"] = facets
        return out

    # ── Wishlist (curated 'get this': movies + episodes) ──────────────────────
    # Atomic units are movies and episodes. Adding a whole show/season expands
    # into episode rows (the caller supplies the explicit episodes); show/season
    # are just bulk add/remove operations over those rows.
    def add_movie_to_wishlist(self, tmdb_id, title, *, year=None, poster_url=None,
                              library_id=None, server_source=None, status='wanted',
                              detail_json=None, profile_id: int = 1,
                              video_library_id=None, quality_profile_id=None,
                              awaiting_selection: bool = False) -> bool:
        """Wish for a movie. Idempotent upsert on (profile_id, tmdb id, video
        library). ``video_library_id`` wishes a second copy in that library
        (#2029); None is the title's own library, as every wish was before.
        ``quality_profile_id`` is only set on a new row (a copy's library
        default); a re-add never changes the profile a row already has.

        ``status`` lets the watchlist-people scan add an UPCOMING (unreleased) movie as
        'monitored' so the wishlist engine skips it until it's out; a later scan re-adds it
        with 'wanted' once released, which PROMOTES it. We never downgrade a status the engine
        has already advanced (searching/downloading/downloaded/failed) and never knock a
        'wanted' back to 'monitored'.

        ``detail_json`` is a rich TMDB-detail blob (backdrop/overview/genres/cast/etc.,
        captured at add time) so the wishlist renders a full card without re-fetching; it's
        only filled in, never wiped, on re-add.

        ``awaiting_selection`` holds the row for a release pick (#2199, a
        request approved that way): set on the add itself, so no drain tick
        can take it in between. a re-add never clears a hold.
        """
        if not tmdb_id or not title:
            return False
        # NOTE: release_date (the downloadable/home-availability date) is NOT set here — TMDB's
        # primary detail date is theatrical/premiere, which mis-gates cinema-only films. The
        # wishlist drain's availability backfill owns it (digital/physical, or wide-theatrical +
        # window), leaving it NULL here so the backfill picks the movie up.
        if isinstance(detail_json, (dict, list)):
            import json as _json
            detail_json = _json.dumps(detail_json)
        conn = self._get_connection()
        try:
            vlib = int(video_library_id) if video_library_id not in (None, "", 0, "0") else None
            existed = conn.execute(
                "SELECT 1 FROM video_wishlist WHERE profile_id=? AND kind='movie' AND tmdb_id=? "
                "AND video_library_id IS ?",
                (int(profile_id), int(tmdb_id), vlib)).fetchone()
            conn.execute(
                """INSERT INTO video_wishlist (profile_id, kind, tmdb_id, title, poster_url, year, library_id, server_source, status, detail_json, video_library_id, quality_profile_id, awaiting_selection)
                   VALUES (?, 'movie', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(profile_id, tmdb_id, COALESCE(video_library_id, 0)) WHERE kind='movie' DO UPDATE SET
                       title=excluded.title,
                       awaiting_selection=MAX(video_wishlist.awaiting_selection, excluded.awaiting_selection),
                       poster_url=COALESCE(excluded.poster_url, video_wishlist.poster_url),
                       year=COALESCE(excluded.year, video_wishlist.year),
                       library_id=COALESCE(excluded.library_id, video_wishlist.library_id),
                       detail_json=COALESCE(excluded.detail_json, video_wishlist.detail_json),
                       status=CASE WHEN video_wishlist.status='monitored' AND excluded.status='wanted'
                                   THEN 'wanted' ELSE video_wishlist.status END""",
                (int(profile_id), int(tmdb_id), title, poster_url, year, library_id, server_source, status,
                 detail_json, vlib, quality_profile_id, 1 if awaiting_selection else 0))
            conn.commit()
            if not existed:   # a refresh-upsert is not a new wish
                _publish_video_event("video_wishlist_item_added",
                                     {"kind": "movie", "title": title, "count": 1, "year": year or "",
                                      **_event_picture(poster_url)}, owner=profile_id)
            return True
        except Exception:
            logger.exception("add_movie_to_wishlist failed (%s)", tmdb_id)
            return False
        finally:
            conn.close()

    def watchlist_states(self, kind: str, profile_id: int = 1) -> dict:
        """{tmdb_id: state} for every watchlist row of a kind — lets the
        collections tie-in skip shows already followed AND respect 'mute'
        tombstones (a muted show must never be re-followed by automation)."""
        conn = self._get_connection()
        try:
            return {int(r["tmdb_id"]): r["state"] for r in conn.execute(
                "SELECT tmdb_id, state FROM video_watchlist "
                "WHERE profile_id=? AND kind=? AND tmdb_id IS NOT NULL", (int(profile_id), kind,))}
        except Exception:
            logger.exception("watchlist_states failed")
            return {}
        finally:
            conn.close()

    def wishlisted_movie_status(self, profile_id: int = 1) -> dict:
        """{tmdb_id: status} for every movie on the wishlist. Lets the watchlist-people
        scan skip movies it's already handled (fast re-runs) and spot 'monitored' rows
        that are now releasable so it can promote them."""
        conn = self._get_connection()
        try:
            return {int(r["tmdb_id"]): r["status"] for r in conn.execute(
                "SELECT tmdb_id, status FROM video_wishlist WHERE profile_id=? AND kind='movie' AND tmdb_id IS NOT NULL",
                (int(profile_id),))}
        except Exception:
            logger.exception("wishlisted_movie_status failed")
            return {}
        finally:
            conn.close()

    def movie_wishlist_to_download(self, due_only: bool = True, profile_id: int | None = None) -> list:
        """Wished movies ready to grab: only ``status='wanted'`` (released) — skips
        'monitored' (unreleased). OWNED titles are included, annotated with
        ``owned`` + ``owned_resolutions`` (the library files' resolutions,
        comma-joined) — the 'upgrade until cutoff' semantics: the drain skips
        owned items that already meet the cutoff and only accepts strictly
        better releases for the rest, which is what keeps the old
        owned-re-download loop broken. Newest year first.

        ``due_only`` applies the retry backoff (#wishlist-backoff): a row that has
        failed repeatedly waits longer and longer before the automatic drain tries
        it again. Pass False for a user-initiated "search everything now" and for
        RSS matching, which spends no searches.

        ``profile_id=None`` (default) covers ALL profiles — the drain feeds the
        shared library. Pass a profile id to restrict to one profile's rows
        (user-initiated "search all")."""
        conn = self._get_connection()
        _pf = "" if profile_id is None else "AND w.profile_id=? "
        _pargs: list = [] if profile_id is None else [int(profile_id)]
        try:
            # a copy row (#2029, video_library_id set) is owned only by a file
            # in its library; the title's own row by any file except one in
            # a library the title has a copy wanted in, so the 4K copy never
            # stands in for the 1080p one or the other way round
            # file by file (#2501): a title with a 1080p and a 4K file
            # owns each library's row by that library's file
            rows = [dict(r) for r in conn.execute(
                "SELECT w.tmdb_id, w.title, w.year, w.poster_url, w.video_library_id, "
                "EXISTS (SELECT 1 FROM movies m WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 "
                "  AND " + _movie_scope_sql() + ") AS owned, "
                "(SELECT GROUP_CONCAT(f.resolution) FROM movies m "
                "  JOIN media_files f ON f.movie_id=m.id "
                "  WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 AND " + _file_scope_sql("f") + ") AS owned_resolutions, "
                # a copy's profile is its own (its library's default when it
                # was added); never the title's, which is the other copy's
                "COALESCE(w.quality_profile_id, CASE WHEN w.video_library_id IS NULL THEN COALESCE("
                "  (SELECT m.quality_profile_id FROM movies m WHERE m.tmdb_id=w.tmdb_id), "
                "  (SELECT tp.quality_profile_id FROM video_title_profiles tp WHERE tp.kind='movie' "
                "   AND tp.tmdb_id = w.tmdb_id)) END) AS quality_profile_id, "
                # External ids for the indexer search. Prowlarr routes an imdbid to
                # the indexers that can resolve it exactly, which is how the *arrs
                # avoid title-matching entirely; without them every search is a
                # free-text guess. NULL for a film that isn't in the library yet.
                "(SELECT m.imdb_id FROM movies m WHERE m.tmdb_id=w.tmdb_id) AS imdb_id "
                "FROM video_wishlist w "
                "WHERE w.kind='movie' AND w.status='wanted' AND w.tmdb_id IS NOT NULL "
                # held for a release pick (#2199): an admin chooses, not the drain
                "AND w.awaiting_selection = 0 "
                + _pf
                + (" AND " + _due_sql("w") + " " if due_only else "")
                +
                # release-window gate: only search once within a week of release (early scene
                # releases appear a few days out). A further-off movie stays wished but isn't
                # hunted — no risk of grabbing a wrong-titled or fake 'release' before it exists.
                # Unknown release date → allow (the year check on the release still guards).
                "AND (w.release_date IS NULL OR w.release_date <= date('now', '+7 days')) "
                "ORDER BY w.year DESC, w.id DESC", _pargs)]
            rows = _with_landed_copies(rows, _landed_copies(conn, "movie"),
                                       lambda r: ("movie", int(r["tmdb_id"])),
                                       path_ok=_copy_path_filter(self, conn, rows))
            # Per-profile wishlists can hold the same movie twice; the drain
            # feeds the shared library, so collapse to one row per movie (and
            # per library: a copy wanted elsewhere is its own item, #2029).
            return _dedupe_wishlist_by_media(
                rows, lambda r: ("movie", r.get("tmdb_id"), r.get("video_library_id")))
        finally:
            conn.close()

    def wishlist_movies_missing_release_date(self, limit=25) -> list:
        """Wished (wanted) movies whose downloadable date hasn't been resolved yet — the drain's
        availability backfill fills these (via TMDB) before it gates. Returns [tmdb_id, ...]."""
        conn = self._get_connection()
        try:
            return [int(r["tmdb_id"]) for r in conn.execute(
                "SELECT tmdb_id FROM video_wishlist WHERE kind='movie' AND status='wanted' "
                "AND tmdb_id IS NOT NULL AND release_date IS NULL ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),))]
        except sqlite3.Error:
            logger.exception("wishlist_movies_missing_release_date failed")
            return []
        finally:
            conn.close()

    def set_wishlist_release_date(self, tmdb_id, release_date) -> None:
        """Record a wished movie's downloadable ('available') date — drives the release-window
        gate. Pass the sentinel '1970-01-01' for 'checked, but TMDB has no date' so it isn't
        re-queried forever yet still searches (the year check guards)."""
        if not tmdb_id or not release_date:
            return
        conn = self._get_connection()
        try:
            conn.execute("UPDATE video_wishlist SET release_date=? WHERE kind='movie' AND tmdb_id=?",
                         (str(release_date), int(tmdb_id)))
            conn.commit()
        except sqlite3.Error:
            logger.exception("set_wishlist_release_date failed for %s", tmdb_id)
        finally:
            conn.close()

    def clear_wishlist_movie_release_dates(self) -> int:
        """Wipe every wished movie's derived availability date so the backfill re-derives them
        with the current logic (used once when that logic changes). Returns rows cleared."""
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE video_wishlist SET release_date=NULL "
                               "WHERE kind='movie' AND release_date IS NOT NULL")
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("clear_wishlist_movie_release_dates failed")
            return 0
        finally:
            conn.close()

    def tvdb_season_cached(self, tvdb_id, season_number):
        """(episodes, fetched_at) for a cached TVDB season, or None. episodes is
        [(episode_number, air_date), ...]."""
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT episodes, fetched_at FROM tvdb_episode_cache WHERE tvdb_id=? AND season_number=?",
                (int(tvdb_id), int(season_number))).fetchone()
        finally:
            conn.close()
        if not row:
            return None
        try:
            eps = [(int(e[0]), e[1]) for e in json.loads(row[0] or "[]")]
        except (TypeError, ValueError, IndexError):
            return None
        return eps, row[1]

    def wished_episodes_on(self, show_tmdb_id, air_date) -> list:
        """[(season, episode)] of a show's wished episodes that aired on this day."""
        if not show_tmdb_id or not air_date:
            return []
        conn = self._get_connection()
        try:
            return [(int(r[0]), int(r[1])) for r in conn.execute(
                "SELECT DISTINCT season_number, episode_number FROM video_wishlist "
                "WHERE kind='episode' AND tmdb_id=? AND substr(air_date, 1, 10)=? "
                "AND season_number IS NOT NULL AND episode_number IS NOT NULL",
                (int(show_tmdb_id), str(air_date)[:10]))]
        finally:
            conn.close()

    def tvdb_season_store(self, tvdb_id, season_number, episodes, fetched_at=None) -> None:
        """cache a TVDB season's [(episode_number, air_date), ...]; an empty list
        is stored too, so a season TVDB doesn't have isn't asked again all week."""
        conn = self._get_connection()
        try:
            if fetched_at is not None:
                if hasattr(fetched_at, "strftime"):
                    fetched_str = fetched_at.strftime("%Y-%m-%d %H:%M:%S")
                else:
                    fetched_str = str(fetched_at)
                conn.execute(
                    "INSERT INTO tvdb_episode_cache (tvdb_id, season_number, episodes, fetched_at) "
                    "VALUES (?, ?, ?, ?) ON CONFLICT(tvdb_id, season_number) DO UPDATE SET "
                    "episodes=excluded.episodes, fetched_at=excluded.fetched_at",
                    (int(tvdb_id), int(season_number),
                     json.dumps([[int(n), d] for n, d in episodes or []]),
                     fetched_str))
            else:
                conn.execute(
                    "INSERT INTO tvdb_episode_cache (tvdb_id, season_number, episodes, fetched_at) "
                    "VALUES (?, ?, ?, datetime('now')) ON CONFLICT(tvdb_id, season_number) DO UPDATE SET "
                    "episodes=excluded.episodes, fetched_at=excluded.fetched_at",
                    (int(tvdb_id), int(season_number),
                     json.dumps([[int(n), d] for n, d in episodes or []])))
            conn.commit()
        finally:
            conn.close()

    def episode_wishlist_to_download(self, due_only: bool = True, profile_id: int | None = None) -> list:
        """Wished episodes READY to grab: aired (or air-date-unknown), never episodes still in
        the future. Upcoming episodes CAN sit on the wishlist now (e.g. pre-ordered from the
        calendar), but the drain must not hunt for a release that can't exist yet — so this
        skips ``air_date`` in the future. OWNED episodes are included with the same
        ``owned``/``owned_resolutions`` annotation as movies (upgrade-until semantics; the
        drain does the cutoff/strictly-better judging). Newest air date first.

        ``due_only`` applies the retry backoff — see
        :meth:`movie_wishlist_to_download`.

        ``profile_id=None`` (default) covers ALL profiles — the drain feeds the
        shared library. Pass a profile id to restrict to one profile's rows."""
        _pf = "" if profile_id is None else "AND w.profile_id=? "
        _pargs: list = [] if profile_id is None else [int(profile_id)]
        conn = self._get_connection()
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT w.tmdb_id AS show_tmdb_id, w.title AS show_title, w.season_number, "
                "w.episode_number, w.episode_title, w.air_date, w.poster_url, w.library_id, "
                "EXISTS (SELECT 1 FROM episodes e JOIN shows s ON e.show_id = s.id "
                "  WHERE s.tmdb_id = w.tmdb_id AND e.season_number = w.season_number "
                "  AND e.episode_number = w.episode_number AND e.has_file = 1) AS owned, "
                "(SELECT GROUP_CONCAT(f.resolution) FROM episodes e "
                "  JOIN shows s ON e.show_id = s.id "
                "  JOIN media_files f ON f.episode_id = e.id "
                "  WHERE s.tmdb_id = w.tmdb_id AND e.season_number = w.season_number "
                "  AND e.episode_number = w.episode_number AND e.has_file = 1) "
                "  AS owned_resolutions, "
                "COALESCE(w.quality_profile_id, (SELECT s.quality_profile_id FROM shows s "
                "  WHERE s.tmdb_id = w.tmdb_id), "
                "  (SELECT tp.quality_profile_id FROM video_title_profiles tp WHERE tp.kind='show' AND tp.tmdb_id = w.tmdb_id)) AS quality_profile_id, "
                # series type (P8): daily/anime shows QUERY differently (air date /
                # absolute number). NULL for shows not in the library = standard.
                # MAX = a type set on ANY server's row wins over a NULL sibling.
                # no type set: a show tagged Anime is numbered the anime way
                # (One Piece S23E1177 is 'One Piece - 1177'). a type set by hand
                # wins, then an anime-marked library, then the hint for a show not
                # in any library yet (see _show_type_sql).
                + _show_type_sql("w.tmdb_id", with_genre=True) + " AS series_type, "
                # where the episode is FILED: the same rule without the genre
                # fallback (anime library folder routing).
                + _show_type_sql("w.tmdb_id", with_genre=False) + " AS route_series_type, "
                # External ids for the indexer search. A tvdbid is what Sonarr hands
                # Newznab so id-aware indexers resolve the series exactly instead of
                # matching on a title that scene naming may spell differently. MAX
                # picks a populated id over a NULL sibling row, same as series_type.
                "(SELECT MAX(s.tvdb_id) FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS tvdb_id, "
                "(SELECT MAX(s.imdb_id) FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS imdb_id, "
                # the SHOW's year, for the show-identity gate and the $year in TV
                # paths. an episode's own air year is not it (#dark-matter-2024).
                "(SELECT MIN(COALESCE(s.year, CAST(substr(NULLIF(s.first_air_date, ''), 1, 4) AS INTEGER))) "
                "  FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS show_year, "
                # the newest air date the library knows for this season: a season
                # still airing has no pack yet, so the drain shouldn't look for one
                "(SELECT MAX(e.air_date) FROM episodes e JOIN shows s ON e.show_id = s.id "
                "  WHERE s.tmdb_id = w.tmdb_id AND e.season_number = w.season_number) AS season_last_air "
                "FROM video_wishlist w WHERE w.kind='episode' AND w.tmdb_id IS NOT NULL "
                # held for a release pick (#2199): an admin chooses, not the drain
                "AND w.awaiting_selection = 0 " + _pf
                + (" AND " + _due_sql("w") + " " if due_only else "")
                # Un-following a show means stop bothering with it. The airing scan
                # already refuses to ADD episodes for a muted show; episodes wished
                # BEFORE the mute kept being hunted every hour regardless, which is
                # the opposite of what the user just asked for. They stay on the
                # wishlist (removing them would be a decision the user didn't make);
                # they just stop costing searches.
                + " AND NOT EXISTS (SELECT 1 FROM video_watchlist v "
                "  WHERE v.profile_id = w.profile_id AND v.kind='show' AND v.tmdb_id = w.tmdb_id AND v.state='mute') "
                +
                # release-window gate: search an episode only once it's within a week of air
                # (early scene releases show up a few days out) — a further-off episode stays on
                # the wishlist but isn't searched yet, so the drain never hunts a release that
                # can't exist. Unknown air date → allow (can't prove it's future).
                "AND (w.air_date IS NULL OR w.air_date <= date('now', '+7 days')) "
                "ORDER BY w.air_date DESC, w.id DESC", _pargs)]
            rows = _with_landed_copies(
                rows, _landed_copies(conn, "episode"),
                lambda r: ("episode", int(r["show_tmdb_id"]), int(r["season_number"]),
                           int(r["episode_number"])))
            # Per-profile wishlists can hold the same episode twice; the drain
            # feeds the shared library, so collapse to one row per episode.
            return _dedupe_wishlist_by_media(rows, lambda r: ("episode", r.get("show_tmdb_id"), r.get("season_number"), r.get("episode_number")))
        finally:
            conn.close()

    def wishlist_manual_search_items(self, scope, tmdb_id, season_number=None,
                                     episode_number=None, profile_id: int = 1,
                                     video_library_id=ANY_LIBRARY) -> list:
        """Wishlist rows shaped EXACTLY like the to_download queries, for a
        user-initiated 'Search now' — but WITHOUT the release-window gate and
        (movies) without the status gate: the click is the override, same as
        Sonarr's manual search. a row held for a release pick (#2199) is left
        out: this search grabs the best match itself (and the download
        monitor's retries come through here), the held row waits for a pick. scope: 'movie' → that movie; 'show' → every
        wished episode of the show; 'season' → that season; 'episode' → one row."""
        if not tmdb_id:
            return []
        conn = self._get_connection()
        try:
            if scope == "movie":
                # every library's row unless one is named: a copy wanted in
                # another library (#2029) is searched as its own item
                vsql, vargs = _vlib_clause(video_library_id)
                return [dict(r) for r in conn.execute(
                    "SELECT w.tmdb_id, w.title, w.year, w.poster_url, w.video_library_id, "
                    "EXISTS (SELECT 1 FROM movies m WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 "
                    "  AND " + _movie_scope_sql() + ") AS owned, "
                    "(SELECT GROUP_CONCAT(f.resolution) FROM movies m "
                    "  JOIN media_files f ON f.movie_id=m.id "
                    "  WHERE m.tmdb_id=w.tmdb_id AND m.has_file=1 AND " + _file_scope_sql("f") + ") "
                    "  AS owned_resolutions, "
                    "COALESCE(w.quality_profile_id, CASE WHEN w.video_library_id IS NULL THEN COALESCE("
                    "  (SELECT m.quality_profile_id FROM movies m WHERE m.tmdb_id=w.tmdb_id), "
                    "  (SELECT tp.quality_profile_id FROM video_title_profiles tp WHERE tp.kind='movie' "
                    "   AND tp.tmdb_id = w.tmdb_id)) END) AS quality_profile_id, "
                    "(SELECT m.imdb_id FROM movies m WHERE m.tmdb_id=w.tmdb_id) AS imdb_id "
                    "FROM video_wishlist w "
                    "WHERE w.profile_id=? AND w.kind='movie' AND w.tmdb_id=? AND w.awaiting_selection = 0" + vsql.replace(
                        "video_library_id", "w.video_library_id"),
                    [int(profile_id), int(tmdb_id)] + vargs)]
            where, args = "", [int(tmdb_id)]
            if scope == "season" and season_number is not None:
                where, args = " AND w.season_number=?", args + [int(season_number)]
            elif scope == "episode":
                where = " AND w.season_number=? AND w.episode_number=?"
                args += [int(season_number or 0), int(episode_number or 0)]
            return [dict(r) for r in conn.execute(
                "SELECT w.tmdb_id AS show_tmdb_id, w.title AS show_title, w.season_number, "
                "w.episode_number, w.episode_title, w.air_date, w.poster_url, w.library_id, "
                "EXISTS (SELECT 1 FROM episodes e JOIN shows s ON e.show_id = s.id "
                "  WHERE s.tmdb_id = w.tmdb_id AND e.season_number = w.season_number "
                "  AND e.episode_number = w.episode_number AND e.has_file = 1) AS owned, "
                "(SELECT GROUP_CONCAT(f.resolution) FROM episodes e "
                "  JOIN shows s ON e.show_id = s.id "
                "  JOIN media_files f ON f.episode_id = e.id "
                "  WHERE s.tmdb_id = w.tmdb_id AND e.season_number = w.season_number "
                "  AND e.episode_number = w.episode_number AND e.has_file = 1) "
                "  AS owned_resolutions, "
                "COALESCE(w.quality_profile_id, (SELECT s.quality_profile_id FROM shows s "
                "  WHERE s.tmdb_id = w.tmdb_id), "
                "  (SELECT tp.quality_profile_id FROM video_title_profiles tp WHERE tp.kind='show' AND tp.tmdb_id = w.tmdb_id)) AS quality_profile_id, "
                # no type set: a show tagged Anime is numbered the anime way
                # (One Piece S23E1177 is 'One Piece - 1177'). a type set by hand
                # wins, then an anime-marked library, then the hint for a show not
                # in any library yet (see _show_type_sql).
                + _show_type_sql("w.tmdb_id", with_genre=True) + " AS series_type, "
                # where the episode is FILED: the same rule without the genre
                # fallback (anime library folder routing).
                + _show_type_sql("w.tmdb_id", with_genre=False) + " AS route_series_type, "
                "(SELECT MAX(s.tvdb_id) FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS tvdb_id, "
                "(SELECT MAX(s.imdb_id) FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS imdb_id, "
                "(SELECT MIN(COALESCE(s.year, CAST(substr(NULLIF(s.first_air_date, ''), 1, 4) AS INTEGER))) "
                "  FROM shows s WHERE s.tmdb_id = w.tmdb_id) AS show_year "
                "FROM video_wishlist w WHERE w.profile_id=? AND w.kind='episode' AND w.tmdb_id=? AND w.awaiting_selection = 0" + where +
                " ORDER BY w.season_number, w.episode_number", [int(profile_id)] + args)]
        finally:
            conn.close()

    def add_episodes_to_wishlist(self, show_tmdb_id, show_title, episodes, *,
                                 poster_url=None, library_id=None, server_source=None,
                                 profile_id: int = 1, awaiting_selection: bool = False) -> int:
        """Wish for one or more episodes of a show (the show's tmdb id keys them).
        ``episodes`` = [{season_number, episode_number, title?, air_date?}, …].
        Idempotent per (profile, show, season, episode). Returns the count of
        genuinely-new rows (re-wishing an already-wished episode returns 0 for it).
        ``awaiting_selection`` holds the rows for a release pick (#2199); a
        re-add never clears a hold."""
        if not show_tmdb_id or not show_title or not episodes:
            return 0
        conn = self._get_connection()
        try:
            before_count = conn.execute(
                "SELECT COUNT(*) FROM video_wishlist WHERE profile_id=? AND kind='episode' AND tmdb_id=?",
                (int(profile_id), int(show_tmdb_id),)).fetchone()[0]
            for e in episodes:
                sn, en = e.get("season_number"), e.get("episode_number")
                if sn is None or en is None:
                    continue
                conn.execute(
                    """INSERT INTO video_wishlist
                           (profile_id, kind, tmdb_id, title, poster_url, season_number, episode_number,
                            episode_title, still_url, episode_overview, season_poster_url,
                            air_date, library_id, server_source, awaiting_selection)
                       VALUES (?, 'episode', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(profile_id, tmdb_id, season_number, episode_number) WHERE kind='episode' DO UPDATE SET
                           title=excluded.title,
                           awaiting_selection=MAX(video_wishlist.awaiting_selection, excluded.awaiting_selection),
                           poster_url=COALESCE(excluded.poster_url, video_wishlist.poster_url),
                           episode_title=COALESCE(excluded.episode_title, video_wishlist.episode_title),
                           still_url=COALESCE(excluded.still_url, video_wishlist.still_url),
                           episode_overview=COALESCE(excluded.episode_overview, video_wishlist.episode_overview),
                           season_poster_url=COALESCE(excluded.season_poster_url, video_wishlist.season_poster_url),
                           air_date=COALESCE(excluded.air_date, video_wishlist.air_date),
                           library_id=COALESCE(excluded.library_id, video_wishlist.library_id)""",
                    (int(profile_id), int(show_tmdb_id), show_title, poster_url, int(sn), int(en),
                     e.get("title"), e.get("still_url"), e.get("overview"), e.get("season_poster_url"),
                     e.get("air_date"), library_id, server_source, 1 if awaiting_selection else 0))
            new_rows = conn.execute(
                "SELECT COUNT(*) FROM video_wishlist WHERE profile_id=? AND kind='episode' AND tmdb_id=?",
                (int(profile_id), int(show_tmdb_id),)).fetchone()[0] - before_count
            conn.commit()
            if new_rows > 0:   # refresh-upserts of already-wished episodes don't fire
                _publish_video_event("video_wishlist_item_added",
                                     {"kind": "episode", "title": show_title, "count": new_rows,
                                      **_event_episode(episodes, new_rows), **_event_picture(poster_url)},
                                     owner=profile_id)
            return new_rows
        except Exception:
            logger.exception("add_episodes_to_wishlist failed (%s)", show_tmdb_id)
            conn.rollback()
            return 0
        finally:
            conn.close()

    def wishlist_has_episode(self, tmdb_id, season_number, episode_number,
                               profile_id: int = 1) -> bool:
        """True when this exact episode is on the profile's wishlist."""
        conn = self._get_connection()
        try:
            return bool(conn.execute(
                "SELECT 1 FROM video_wishlist WHERE profile_id=? AND kind='episode' "
                "AND tmdb_id=? AND season_number=? AND episode_number=? LIMIT 1",
                (int(profile_id), int(tmdb_id), int(season_number), int(episode_number))).fetchone())
        finally:
            conn.close()

    def remove_from_wishlist(self, scope, *, tmdb_id, season_number=None, episode_number=None,
                             profile_id: int | None = 1, video_library_id=ANY_LIBRARY) -> int:
        """Remove at any granularity: 'movie' | 'show' (all its episodes) |
        'season' | 'episode'. Returns the number of rows removed.
        ``profile_id=None`` removes across ALL profiles. NOTE: on a download
        landing, callers must NOT use this blindly — profiles can have different
        quality cutoffs, and a file meeting one profile's cutoff does not satisfy
        another's. See _remove_satisfied_*_wishes in download_monitor.py."""
        if not tmdb_id:
            return 0
        pf, pargs = ("", []) if profile_id is None else (" AND profile_id=?", [int(profile_id)])
        # one library's row (#2029); left out, every copy goes
        vsql, vargs = _vlib_clause(video_library_id)
        pf, pargs = pf + vsql, pargs + vargs
        if scope == "movie":
            sql, args = f"DELETE FROM video_wishlist WHERE kind='movie' AND tmdb_id=?{pf}", [int(tmdb_id)] + pargs
        elif scope == "show":
            sql, args = f"DELETE FROM video_wishlist WHERE kind='episode' AND tmdb_id=?{pf}", [int(tmdb_id)] + pargs
        elif scope == "season":
            if season_number is None:
                return 0
            sql = f"DELETE FROM video_wishlist WHERE kind='episode' AND tmdb_id=? AND season_number=?{pf}"
            args = [int(tmdb_id), int(season_number)] + pargs
        elif scope == "episode":
            if season_number is None or episode_number is None:
                return 0
            sql = (f"DELETE FROM video_wishlist WHERE kind='episode' AND tmdb_id=? "
                   f"AND season_number=? AND episode_number=?{pf}")
            args = [int(tmdb_id), int(season_number), int(episode_number)] + pargs
        else:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(sql, args)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def take_back_wishes(self, kind: str, tmdb_id: int, profile_id: int, *, since: str,
                         seasons=None) -> int:
        """Remove what one request put on ``profile_id``'s wishlist: rows added
        since it came in, still only wanted. A row that was there before, one
        being downloaded and every other profile's stay. For a show the follow
        the request made goes too, deleted rather than muted: a mute would keep
        a show the library has from being watched by default. Returns rows
        removed (#2922)."""
        conn = self._get_connection()
        try:
            sql = ("DELETE FROM video_wishlist WHERE kind=? AND tmdb_id=? AND profile_id=? "
                   "AND status IN ('wanted', 'monitored', 'failed') AND datetime(date_added) >= datetime(?)")
            args = ["movie" if kind == "movie" else "episode", int(tmdb_id), int(profile_id), since]
            if kind != "movie" and seasons:
                sql += " AND season_number IN (%s)" % ",".join("?" for _ in seasons)
                args += [int(s) for s in seasons]
            gone = conn.execute(sql, args).rowcount
            if kind != "movie":
                gone += conn.execute(
                    "DELETE FROM video_watchlist WHERE kind='show' AND tmdb_id=? AND profile_id=? "
                    "AND state='follow' AND datetime(date_added) >= datetime(?)",
                    (int(tmdb_id), int(profile_id), since)).rowcount
            conn.commit()
            return gone
        finally:
            conn.close()

    def wishlist_has(self, kind, *, tmdb_id, season_number=None, episode_number=None) -> bool:
        """Is this still on ANY profile's wishlist? ``kind`` is 'movie' or
        'episode'; for an episode, leaving ``episode_number`` None asks about the
        whole season (a season pack). The drain asks right before it grabs,
        because its item list was read before a long search and the title may
        have been deleted or un-wished in between."""
        if not tmdb_id:
            return False
        sql, args = "SELECT 1 FROM video_wishlist WHERE kind=? AND tmdb_id=?", [kind, int(tmdb_id)]
        if kind == "episode" and season_number is not None:
            sql += " AND season_number=?"
            args.append(int(season_number))
            if episode_number is not None:
                sql += " AND episode_number=?"
                args.append(int(episode_number))
        conn = self._get_connection()
        try:
            return conn.execute(sql + " LIMIT 1", args).fetchone() is not None
        finally:
            conn.close()

    def clear_wishlist(self, kind: str, profile_id: int = 1) -> int:
        """Empty an entire wishlist tab in one go. ``kind`` is the user-facing tab:
        'movie' | 'show' (TV) | 'anime' | 'youtube'. Only the caller's profile is
        cleared. While an anime library is usable TV and Anime each clear only
        their own shows' episodes (anime_tmdb_sql); with none, TV clears every
        episode and Anime nothing. Returns the number of rows removed."""
        dbkind = {"movie": "movie", "show": "episode", "anime": "episode", "youtube": "video"}.get(kind)
        if not dbkind:
            return 0
        side = {"show": " AND NOT " + anime_tmdb_sql("video_wishlist.tmdb_id"),
                "anime": " AND " + anime_tmdb_sql("video_wishlist.tmdb_id")}.get(kind, "")
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_wishlist WHERE profile_id=? AND kind=?" + side,
                               (int(profile_id), dbkind,))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def wishlist_export_items(self, profile_id: int = 1, kinds=None, anime=None) -> list:
        """Every wanted row of a profile's video wishlist for an export, oldest
        first and grouped the way the page reads (a show's episodes together).
        ``kinds`` limits it to some of movie / episode / video. ``anime`` True
        keeps only anime shows' episodes, False leaves them out (the TV and
        Anime tabs; anime_tmdb_sql, so with no anime library False keeps
        every episode and True none)."""
        sql = ("SELECT kind, tmdb_id, title, year, release_date, season_number, episode_number, "
               "episode_title, air_date, status, date_added FROM video_wishlist WHERE profile_id = ?")
        params: list = [int(profile_id)]
        if kinds:
            sql += f" AND kind IN ({','.join('?' * len(kinds))})"
            params.extend(kinds)
        if anime is not None:
            sql += (" AND " if anime else " AND NOT ") + anime_tmdb_sql("video_wishlist.tmdb_id")
        sql += (" ORDER BY CASE kind WHEN 'movie' THEN 0 WHEN 'episode' THEN 1 ELSE 2 END, "
                "title COLLATE NOCASE, season_number, episode_number, date_added")
        conn = self._get_connection()
        try:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def wishlist_counts(self, profile_id: int | None = 1) -> dict:
        """{'movie': n, 'show': n, 'episode': n, 'total': movies+episodes}.
        ``profile_id=None``: everyone's, each title once (#2517).

        While an anime library is usable anime is counted apart, as the
        wishlist's Anime tab lists it (anime_tmdb_sql): 'anime' (shows) and
        'anime_episode' beside them, with 'show' and 'episode' leaving anime
        out, in everyone's view too. 'total' is still every row. With none,
        the shape is as it was."""
        conn = self._get_connection()
        try:
            if profile_id is None:
                movie = conn.execute("SELECT COUNT(*) c FROM video_wishlist WHERE kind='movie' AND "
                                     + self._EVERYONE_MOVIE).fetchone()["c"]
                # one row per episode, whoever wants it
                whose, whose_args = self._EVERYONE_EPISODE, ()
            else:
                pid = (int(profile_id),)
                movie = conn.execute("SELECT COUNT(*) c FROM video_wishlist WHERE profile_id=? AND kind='movie'",
                                     pid).fetchone()["c"]
                whose, whose_args = "w.profile_id=?", pid
            out = {"movie": movie}
            anime_on = bool(conn.execute("SELECT " + ANIME_SIDE_ON_SQL).fetchone()[0])
            side = anime_tmdb_sql("t.tmdb_id", gated=False) if anime_on else "0"
            # each show's side once, then its episodes summed on that side
            by_side = {int(r[0]): (r[1], r[2]) for r in conn.execute(
                "WITH t AS MATERIALIZED (SELECT w.tmdb_id, COUNT(*) AS n FROM video_wishlist w "
                "WHERE w.kind='episode' AND " + whose + " GROUP BY w.tmdb_id) "
                "SELECT " + side + " AS anime, COUNT(t.tmdb_id), SUM(t.n) FROM t GROUP BY anime", whose_args)}
            shows, episode = by_side.get(0, (0, 0))
            out.update(show=shows or 0, episode=episode or 0)
            if anime_on:
                anime, anime_episode = by_side.get(1, (0, 0))
                out.update(anime=anime or 0, anime_episode=anime_episode or 0)
            out["total"] = movie + sum((n or 0) for _s, n in by_side.values())
            return out
        finally:
            conn.close()

    def record_wishlist_search_outcome(self, kind: str, tmdb_id, grabbed: bool,
                                       season_number=None, episode_number=None,
                                       refusal=None, refusal_quality=None,
                                       snapshot=None, video_library_id=ANY_LIBRARY) -> None:
        """Track consecutive fruitless drain searches per wishlist row
        (#liveleak-failing-hub): a grab resets the counter, a genuinely
        fruitless search (no results / all rejected) increments it. Searches
        that never RAN (slskd down, rate-limited) must not be recorded — the
        caller owns that distinction. Best-effort; never raises.

        ``refusal`` / ``refusal_quality`` record WHY it came back empty — the best
        release that was turned down and the rule that turned it down (see
        core.video.wishlist_evidence). Without them a row on its fortieth
        fruitless search looks exactly like one waiting for next week's episode.
        Passing None CLEARS them: a search that found nothing at all should not
        leave last week's explanation standing as if it still applied."""
        conn = self._get_connection()
        try:
            where = "kind=? AND tmdb_id=?"
            args = [str(kind), tmdb_id]
            if season_number is not None:
                where += " AND season_number=?"
                args += [int(season_number)]
                if episode_number is not None:
                    where += " AND episode_number=?"
                    args += [int(episode_number)]
            vsql, vargs = _vlib_clause(video_library_id)
            where += vsql
            args += vargs
            # The per-source snapshot is written on BOTH paths: on a grab it is
            # the receipt for what worked, and clearing it would throw away the
            # only record of which source actually delivered.
            snap = None
            if snapshot is not None:
                try:
                    snap = json.dumps(snapshot) if not isinstance(snapshot, str) else snapshot
                except (TypeError, ValueError):
                    snap = None
            if grabbed:
                # It landed — the receipt is history, and leaving it would explain
                # a row that is no longer stuck.
                conn.execute(
                    "UPDATE video_wishlist SET search_attempts=0, "
                    "last_search_at=datetime('now'), last_refusal=NULL, "
                    "last_refusal_quality=NULL, "
                    "search_snapshot=COALESCE(?, search_snapshot) WHERE " + where,
                    [snap] + args)
            else:
                conn.execute(
                    "UPDATE video_wishlist SET "
                    "search_attempts=COALESCE(search_attempts,0)+1, "
                    "last_search_at=datetime('now'), last_refusal=?, "
                    "last_refusal_quality=?, "
                    "search_snapshot=COALESCE(?, search_snapshot) WHERE " + where,
                    [refusal, refusal_quality, snap] + args)
            self._log_search_on_requests(conn, kind, tmdb_id, grabbed, where, args,
                                         season_number=season_number, episode_number=episode_number,
                                         refusal=refusal)
            conn.commit()
        except sqlite3.Error:
            logger.exception("record_wishlist_search_outcome failed")
        finally:
            conn.close()

    def _log_search_on_requests(self, conn, kind, tmdb_id, grabbed, where, args, *,
                                season_number=None, episode_number=None, refusal=None) -> None:
        """a search's outcome in the history of the approved requests it was
        for (#2467). fruitless searches in a row are one entry that keeps
        count, so an hourly search doesn't bury the timeline; a grab is its
        own entry. best-effort: the wishlist update stands either way"""
        try:
            if str(kind) == "movie":
                found = conn.execute(
                    "SELECT id FROM video_requests WHERE kind='movie' AND tmdb_id=? AND status='approved' "
                    "AND available_at IS NULL", (tmdb_id,)).fetchall()
            else:
                found = conn.execute(
                    "SELECT id FROM video_requests WHERE tmdb_id=? AND status='approved' AND available_at IS NULL "
                    "AND (kind='show' OR (kind='episode' AND season_number IS ? AND episode_number IS ?))",
                    (tmdb_id, season_number, episode_number)).fetchall()
            ids = [int(r[0]) for r in found]
            if not ids:
                return
            label = ""
            if str(kind) != "movie" and season_number is not None and episode_number is not None:
                label = "S%02dE%02d: " % (int(season_number), int(episode_number))
            def said(text):
                return label + text if label else text[:1].upper() + text[1:]
            if grabbed:
                for rid in ids:
                    conn.execute(
                        "INSERT INTO video_request_events (request_id, event_type, actor_name, source, details) "
                        "VALUES (?, 'found', 'System', 'system', ?)", (rid, said("found a release, downloading")))
                return
            row = conn.execute("SELECT MAX(COALESCE(search_attempts,0)) FROM video_wishlist WHERE " + where,
                               args).fetchone()
            n = int((row and row[0]) or 1)
            text = said(("searched once" if n == 1 else "searched %d times" % n) + (
                ", turned down: %s" % refusal if refusal else ", nothing found"))
            for rid in ids:
                last = conn.execute(
                    "SELECT id, event_type FROM video_request_events WHERE request_id=? ORDER BY id DESC LIMIT 1",
                    (rid,)).fetchone()
                if last and last[1] == "searched":
                    conn.execute("UPDATE video_request_events SET details=?, created_at=datetime('now') WHERE id=?",
                                 (text, int(last[0])))
                else:
                    conn.execute(
                        "INSERT INTO video_request_events (request_id, event_type, actor_name, source, details) "
                        "VALUES (?, 'searched', 'System', 'system', ?)", (rid, text))
        except sqlite3.Error:
            logger.debug("request history: search outcome not logged", exc_info=True)

    def record_wishlist_search_note(self, kind: str, tmdb_id, note,
                                    season_number=None, episode_number=None,
                                    refusal_quality=None, video_library_id=ANY_LIBRARY) -> None:
        """Store a visible wishlist reason without changing the fruitless-search
        counter. Client/import refusals mean a release exists but could not be
        landed, so they should explain the stuck row without pretending the
        search came back empty."""
        if not str(note or "").strip():
            return
        conn = self._get_connection()
        try:
            where = "kind=? AND tmdb_id=?"
            args = [str(kind), tmdb_id]
            if season_number is not None:
                where += " AND season_number=?"
                args += [int(season_number)]
                if episode_number is not None:
                    where += " AND episode_number=?"
                    args += [int(episode_number)]
            vsql, vargs = _vlib_clause(video_library_id)
            where += vsql
            args += vargs
            conn.execute(
                "UPDATE video_wishlist SET last_search_at=datetime('now'), "
                "last_refusal=?, last_refusal_quality=? WHERE " + where,
                [str(note).strip(), refusal_quality] + args)
            conn.commit()
        except sqlite3.Error:
            logger.exception("record_wishlist_search_note failed")
        finally:
            conn.close()

    def reset_wishlist_search_state(self, kind: str, tmdb_id, *, season_number=None,
                                    episode_number=None, profile_id: int = 1,
                                    video_library_id=ANY_LIBRARY) -> int:
        """Clear retry backoff/refusal evidence for a user-forced retry."""
        conn = self._get_connection()
        try:
            where = "profile_id=? AND kind=? AND tmdb_id=?"
            args = [int(profile_id), str(kind), tmdb_id]
            if season_number is not None:
                where += " AND season_number=?"
                args.append(int(season_number))
                if episode_number is not None:
                    where += " AND episode_number=?"
                    args.append(int(episode_number))
            vsql, vargs = _vlib_clause(video_library_id)
            where += vsql
            args += vargs
            cur = conn.execute(
                "UPDATE video_wishlist SET search_attempts=0, last_search_at=NULL, "
                "last_refusal=NULL, last_refusal_quality=NULL, search_snapshot=NULL WHERE " + where,
                args)
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            logger.exception("reset_wishlist_search_state failed")
            return 0
        finally:
            conn.close()


    @staticmethod
    def _stamp_wanted_by(conn, kind: str, items: list) -> None:
        """``wanted_by`` on each card of everyone's view: the profile ids whose
        wishlist has the title (a movie per library copy, a show by any of its
        episodes). one query per page."""
        ids = sorted({int(it["tmdb_id"]) for it in items if it.get("tmdb_id") is not None})
        if not ids:
            return
        ph = ",".join("?" * len(ids))
        by: dict = {}
        if kind == "movie":
            for r in conn.execute(
                    f"SELECT tmdb_id, COALESCE(video_library_id, 0) AS lib, profile_id FROM video_wishlist "
                    f"WHERE kind='movie' AND tmdb_id IN ({ph}) ORDER BY profile_id", ids):
                by.setdefault((r["tmdb_id"], r["lib"]), [])
                if r["profile_id"] not in by[(r["tmdb_id"], r["lib"])]:
                    by[(r["tmdb_id"], r["lib"])].append(r["profile_id"])
            for it in items:
                it["wanted_by"] = by.get((it["tmdb_id"], it.get("video_library_id") or 0), [])
        else:
            for r in conn.execute(
                    f"SELECT DISTINCT tmdb_id, profile_id FROM video_wishlist "
                    f"WHERE kind='episode' AND tmdb_id IN ({ph}) ORDER BY profile_id", ids):
                by.setdefault(r["tmdb_id"], []).append(r["profile_id"])
            for it in items:
                it["wanted_by"] = by.get(it["tmdb_id"], [])

    # one wishlist row stands for a title in everyone's view (#2517): the
    # drain searches a title once for every profile that wants it and records
    # the outcome on all their rows, so any one row tells its story
    _EVERYONE_MOVIE = ("id IN (SELECT MIN(id) FROM video_wishlist WHERE kind='movie' "
                       "GROUP BY tmdb_id, COALESCE(video_library_id, 0))")
    _EVERYONE_EPISODE = ("id IN (SELECT MIN(id) FROM video_wishlist WHERE kind='episode' "
                         "GROUP BY tmdb_id, season_number, episode_number)")
    # the same pick for one show (its tmdb id bound as the second ?)
    _EVERYONE_SHOW_EPISODES = ("id IN (SELECT MIN(id) FROM video_wishlist WHERE kind='episode' "
                               "AND tmdb_id=? GROUP BY season_number, episode_number)")

    def query_wishlist(self, kind: str, *, search=None, sort="added", page=1, limit=60,
                         profile_id: int | None = 1, video_library=None) -> dict:
        """One paged slice of the wishlist. kind='movie' → movie cards; kind='show'
        → shows grouped show→season→episode with wanted/done roll-ups. ``sort`` ∈
        added | title | wanted (wanted = most episodes, shows only). {items,
        pagination} like the other paged queries.

        ``profile_id=None`` is everyone's (#2517, an admin's view): each title
        once, with ``wanted_by`` = the profile ids whose wishlist has it.

        kind='anime' is the shows on the anime side (anime_tmdb_sql) and
        kind='show' the rest, so every show is on exactly one tab, in
        everyone's view too. while no anime library is usable anime is empty
        and show is every show. an anime card is still kind 'show'."""
        everyone = profile_id is None
        try:
            page = max(1, int(page or 1))
            limit = max(1, min(200, int(limit or 60)))
        except (TypeError, ValueError):
            page, limit = 1, 60
        s = (search or "").strip()
        conn = self._get_connection()
        try:
            # the library a wish files into (#2029): a copy's own, else
            # where the title's own row was last worked out to go
            try:
                vlib = int(video_library) if video_library not in (None, "", "0", 0) else None
            except (TypeError, ValueError):
                vlib = None
            # a copy's library, else a library picked for the title, else
            # where its last search filed it
            def lib_sql(tkind):
                return ("COALESCE(video_library_id, (SELECT t.library_id FROM video_title_libraries t "
                        "WHERE t.kind='%s' AND t.tmdb_id=video_wishlist.tmdb_id), filed_library_id) = ?"
                        % tkind)
            if kind == "movie":
                if everyone:
                    where, args = ["kind='movie'", self._EVERYONE_MOVIE], []
                else:
                    where, args = ["kind='movie'", "profile_id=?"], [int(profile_id)]
                if vlib:
                    where.append(lib_sql("movie")); args.append(vlib)
                if s:
                    where.append("title LIKE ? COLLATE NOCASE"); args.append("%" + s + "%")
                wsql = " WHERE " + " AND ".join(where)
                order = {"title": "title COLLATE NOCASE", "oldest": "date_added ASC, id ASC",
                         "added": "date_added DESC, id DESC"}.get(sort, "date_added DESC, id DESC")
                total = conn.execute("SELECT COUNT(*) c FROM video_wishlist" + wsql, args).fetchone()["c"]
                rows = conn.execute(
                    "SELECT tmdb_id, title, poster_url, year, status, library_id, date_added, "
                    "search_attempts, last_search_at, last_refusal, last_refusal_quality, search_snapshot, "
                    "COALESCE(awaiting_selection, 0) AS awaiting_selection, "
                    # a copy wanted in another library (#2029) is its own card
                    "video_library_id, (SELECT l.name FROM video_libraries l "
                    "  WHERE l.id = video_wishlist.video_library_id) AS video_library_name "
                    "FROM video_wishlist" + wsql + " ORDER BY " + order + " LIMIT ? OFFSET ?",
                    args + [limit, (page - 1) * limit]).fetchall()
                items = [{"kind": "movie", "tmdb_id": r["tmdb_id"], "title": r["title"],
                          "poster_url": r["poster_url"], "year": r["year"], "status": r["status"],
                          "library_id": r["library_id"],
                          "video_library_id": r["video_library_id"],
                          "video_library_name": r["video_library_name"],
                          "search_attempts": r["search_attempts"] or 0,
                          "last_search_at": r["last_search_at"],
                          "last_refusal": r["last_refusal"],
                          "last_refusal_quality": r["last_refusal_quality"],
                          "awaiting_selection": bool(r["awaiting_selection"]),
                          "search_snapshot": _load_snapshot(r["search_snapshot"])} for r in rows]
                if everyone and items:
                    self._stamp_wanted_by(conn, "movie", items)
            else:   # shows (grouped from episode rows)
                if everyone:
                    where, args = ["kind='episode'", self._EVERYONE_EPISODE], []
                    pool, pool_args = "kind='episode'", []
                else:
                    where, args = ["kind='episode'", "profile_id=?"], [int(profile_id)]
                    pool, pool_args = "profile_id=? AND kind='episode'", [int(profile_id)]
                # each show's side judged once, not once per episode row
                anime_ids = ("(SELECT t.tmdb_id FROM (SELECT DISTINCT tmdb_id FROM video_wishlist "
                             "WHERE " + pool + ") t WHERE " + anime_tmdb_sql("t.tmdb_id") + ")")
                where.append("tmdb_id IN " + anime_ids if kind == "anime"
                             else "(tmdb_id IS NULL OR tmdb_id NOT IN " + anime_ids + ")")
                args.extend(pool_args)
                if vlib:
                    where.append(lib_sql("show")); args.append(vlib)
                if s:
                    where.append("title LIKE ? COLLATE NOCASE"); args.append("%" + s + "%")
                wsql = " WHERE " + " AND ".join(where)
                total = conn.execute(
                    "SELECT COUNT(DISTINCT tmdb_id) c FROM video_wishlist" + wsql, args).fetchone()["c"]
                order = {"title": "title COLLATE NOCASE", "wanted": "wanted DESC, last_added DESC",
                         "oldest": "last_added ASC", "added": "last_added DESC"}.get(sort, "last_added DESC")
                show_rows = conn.execute(
                    "SELECT tmdb_id, MAX(title) AS title, MAX(poster_url) AS poster_url, "
                    "MAX(library_id) AS library_id, COUNT(*) AS wanted, "
                    "SUM(CASE WHEN status='downloaded' THEN 1 ELSE 0 END) AS done, "
                    "MAX(date_added) AS last_added "
                    "FROM video_wishlist" + wsql +
                    " GROUP BY tmdb_id ORDER BY " + order + " LIMIT ? OFFSET ?",
                    args + [limit, (page - 1) * limit]).fetchall()
                items = []
                for sr in show_rows:
                    eps = conn.execute(
                        "SELECT season_number, episode_number, episode_title, still_url, "
                        "episode_overview, season_poster_url, air_date, status, "
                        "search_attempts, last_search_at, last_refusal, last_refusal_quality, "
                        "search_snapshot, COALESCE(awaiting_selection, 0) AS awaiting_selection "
                        "FROM video_wishlist WHERE kind='episode' AND tmdb_id=? AND "
                        + (self._EVERYONE_SHOW_EPISODES if everyone else "profile_id=?") +
                        " ORDER BY season_number, episode_number",
                        (sr["tmdb_id"], sr["tmdb_id"]) if everyone
                        else (sr["tmdb_id"], int(profile_id))).fetchall()
                    by_season: dict = {}
                    season_poster: dict = {}
                    for e in eps:
                        by_season.setdefault(e["season_number"], []).append({
                            "episode_number": e["episode_number"], "title": e["episode_title"],
                            "still_url": e["still_url"], "overview": e["episode_overview"],
                            "air_date": e["air_date"], "status": e["status"],
                            "search_attempts": e["search_attempts"] or 0,
                            "last_search_at": e["last_search_at"],
                            "last_refusal": e["last_refusal"],
                            "last_refusal_quality": e["last_refusal_quality"],
                            "awaiting_selection": bool(e["awaiting_selection"]),
                            "search_snapshot": _load_snapshot(e["search_snapshot"])})
                        if e["season_poster_url"] and e["season_number"] not in season_poster:
                            season_poster[e["season_number"]] = e["season_poster_url"]
                    seasons = [{"season_number": sn, "poster_url": season_poster.get(sn),
                                "episodes": by_season[sn]} for sn in sorted(by_season)]
                    # A muted show's episodes are no longer searched (the drain
                    # skips them), so say so — otherwise they read as stuck.
                    if everyone:
                        # muted for everyone only when no profile that wants it follows it
                        muted = conn.execute(
                            "SELECT 1 FROM video_wishlist w WHERE w.kind='episode' AND w.tmdb_id=? "
                            "AND NOT EXISTS (SELECT 1 FROM video_watchlist v WHERE v.kind='show' "
                            "AND v.profile_id=w.profile_id AND v.tmdb_id=w.tmdb_id AND v.state='mute') "
                            "LIMIT 1", (sr["tmdb_id"],)).fetchone() is None
                    else:
                        muted = conn.execute(
                            "SELECT 1 FROM video_watchlist WHERE kind='show' AND profile_id=? "
                            "AND tmdb_id=? AND state='mute'",
                            (int(profile_id), sr["tmdb_id"])).fetchone() is not None
                    items.append({"kind": "show", "tmdb_id": sr["tmdb_id"], "title": sr["title"],
                                  "poster_url": sr["poster_url"], "library_id": sr["library_id"],
                                  "wanted": sr["wanted"], "done": sr["done"] or 0,
                                  "muted": muted, "seasons": seasons})
                if everyone and items:
                    self._stamp_wanted_by(conn, "episode", items)
        finally:
            conn.close()
        total_pages = max(1, (total + limit - 1) // limit)
        page = min(page, total_pages)
        return {"items": items, "pagination": {
            "page": page, "total_pages": total_pages, "total_count": total,
            "has_prev": page > 1, "has_next": page < total_pages}}

    # ── named quality profiles (the schema's day-one quality_profiles table,
    #    finally in service; arr-parity P2). ``items`` holds the FULL normalized
    #    profile blob as JSON (the original 'list of quality names' idea grew
    #    into the rich tiers/rejects/preferences profile); ``cutoff`` mirrors
    #    cutoff_resolution for at-a-glance SQL. ─────────────────────────────────
    def named_quality_profiles(self) -> list:
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT id, name, cutoff, items, media_type FROM quality_profiles ORDER BY name COLLATE NOCASE")]
        except sqlite3.Error:
            logger.exception("named_quality_profiles failed")
            return []
        finally:
            conn.close()

    def get_named_quality_profile(self, profile_id) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT id, name, cutoff, items, media_type FROM quality_profiles WHERE id=?",
                               (int(profile_id),)).fetchone()
            return dict(row) if row else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def upsert_named_quality_profile(self, profile_id, name, items_json, cutoff):
        """Create (profile_id None) or update a named profile row; returns the id.
        The name is UNIQUE — collisions get a numeric suffix rather than failing."""
        conn = self._get_connection()
        try:
            base = str(name or "").strip() or "Unnamed profile"
            for attempt in range(20):
                candidate = base if attempt == 0 else "%s (%d)" % (base, attempt + 1)
                try:
                    if profile_id is None:
                        cur = conn.execute(
                            "INSERT INTO quality_profiles (name, cutoff, items) VALUES (?, ?, ?)",
                            (candidate, cutoff, items_json))
                        conn.commit()
                        return cur.lastrowid
                    conn.execute(
                        "UPDATE quality_profiles SET name=?, cutoff=?, items=? WHERE id=?",
                        (candidate, cutoff, items_json, int(profile_id)))
                    conn.commit()
                    return int(profile_id)
                except sqlite3.IntegrityError:
                    conn.rollback()   # duplicate name → next suffix
            return None
        except sqlite3.Error:
            logger.exception("upsert_named_quality_profile failed")
            return None
        finally:
            conn.close()

    QUALITY_MEDIA_TYPES = ("movie", "tv", "anime")

    def set_named_quality_profile_media_type(self, profile_id, media_type) -> bool:
        """what a named profile is for: 'movie', 'tv', 'anime', or None for
        both. anything else is refused (ValueError), never stored."""
        if media_type in ("", "both"):
            media_type = None
        if media_type is not None and media_type not in self.QUALITY_MEDIA_TYPES:
            raise ValueError("media_type is movie, tv, anime or null")
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE quality_profiles SET media_type=? WHERE id=?",
                               (media_type, int(profile_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_named_quality_profile_media_type failed")
            return False
        finally:
            conn.close()

    def delete_named_quality_profile(self, profile_id) -> bool:
        """Delete a named profile. The schema's ON DELETE SET NULL clears
        movies/shows assignments; migrated columns (wishlist/downloads) degrade
        via profile_by_id's dangling-id rule."""
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM quality_profiles WHERE id=?", (int(profile_id),))
            # a pick made for a title that hasn't landed yet goes with it (the
            # title falls back to its kind's default, like an assigned one does)
            conn.execute("DELETE FROM video_title_profiles WHERE quality_profile_id=?",
                         (int(profile_id),))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("delete_named_quality_profile failed")
            return False
        finally:
            conn.close()

    def search_ids_for(self, kind: str, *, library_id=None, tmdb_id=None) -> dict:
        """The library row a search names, by library id or tmdb id: its own id
        and the tmdb/imdb (and for a show tvdb) ids the indexers can search by.
        Empty when the title isn't in the library."""
        # the year rides along for the release identity gate (#2027): a show's
        # first-air year when the row has no year of its own
        tbl, cols = (("movies", "id, tmdb_id, imdb_id, year") if kind == "movie"
                     else ("shows", "id, tmdb_id, imdb_id, tvdb_id, COALESCE(year, CAST(substr("
                                    "NULLIF(first_air_date, ''), 1, 4) AS INTEGER)) AS year"))
        if not library_id and not tmdb_id:
            return {}
        conn = self._get_connection()
        try:
            key, value = ("id", int(library_id)) if library_id else ("tmdb_id", int(tmdb_id))
            row = conn.execute(f"SELECT {cols} FROM {tbl} WHERE {key}=? LIMIT 1",  # noqa: S608 - fixed names
                               (value,)).fetchone()
            return {k: row[k] for k in row.keys() if row[k] not in (None, "")} if row else {}
        except (sqlite3.Error, TypeError, ValueError):
            logger.debug("search_ids_for failed for %s", kind, exc_info=True)
            return {}
        finally:
            conn.close()

    def _inherited_quality_id(self, kind: str, req: dict):
        """the quality profile a request without one of its own is searched
        with (#2467): the title's, else its video library's default. None
        leaves the kind's default"""
        title_kind = "movie" if kind == "movie" else "show"
        try:
            tmdb_id = int(req.get("tmdb_id") or 0) or None
            own = self.quality_profile_id_for(title_kind, tmdb_id=tmdb_id)
            if own:
                return own
            from core.video.libraries import default_profile_for
            return default_profile_for(self, title_kind, tmdb_id=tmdb_id,
                                       explicit_id=req.get("target_library_id"), title=req.get("title"))
        except Exception:  # noqa: BLE001 - the kind's default, as before
            logger.debug("inherited quality profile lookup failed", exc_info=True)
            return None

    def quality_profile_id_for(self, kind: str, *, tmdb_id=None, library_id=None):
        """The per-title quality-profile id for a movie/show (P2), or None for
        the Default. Library row wins; a wishlist row's assignment covers
        titles not in the library yet. Quality profiles are admin-only, so the
        admin's (profile 1) wishlist row wins over any other profile's."""
        tbl = "movies" if kind == "movie" else "shows"
        conn = self._get_connection()
        try:
            if library_id:
                row = conn.execute(f"SELECT quality_profile_id FROM {tbl} WHERE id=?",
                                   (int(library_id),)).fetchone()
                if row and row[0]:
                    return row[0]
            if tmdb_id:
                row = conn.execute(f"SELECT quality_profile_id FROM {tbl} WHERE tmdb_id=?",
                                   (int(tmdb_id),)).fetchone()
                if row and row[0]:
                    return row[0]
                # chosen in the Get / Manual search modal before the title landed
                row = conn.execute(
                    "SELECT quality_profile_id FROM video_title_profiles WHERE kind=? AND tmdb_id=?",
                    ("movie" if kind == "movie" else "show", int(tmdb_id))).fetchone()
                if row and row[0]:
                    return row[0]
                # a show is wished for as its EPISODES (kind='episode', the show's
                # tmdb id): asking for kind='show' never matched one, so a show
                # whose profile lives on its wishlist rows (not in the library,
                # or a library row without its own) was searched and judged by
                # the Default profile
                kinds = ("movie",) if kind == "movie" else ("show", "season", "episode")
                row = conn.execute(
                    "SELECT quality_profile_id FROM video_wishlist "
                    f"WHERE tmdb_id=? AND kind IN ({','.join('?' * len(kinds))}) "
                    "AND quality_profile_id IS NOT NULL "
                    "ORDER BY CASE WHEN profile_id=1 THEN 0 ELSE 1 END LIMIT 1",
                    (int(tmdb_id), *kinds)).fetchone()
                if row and row[0]:
                    return row[0]
            return None
        except sqlite3.Error:
            logger.exception("quality_profile_id_for failed")
            return None
        finally:
            conn.close()

    def _adopt_title_profile(self, conn, kind: str, row_id: int) -> None:
        """A title landing in the library takes the profile chosen for it in the
        Get / Manual search modal before it was here, so its upgrades keep it.
        Only fills an empty assignment; never overrides one made on the title."""
        tbl = "movies" if kind == "movie" else "shows"
        try:
            conn.execute(
                f"""UPDATE {tbl} SET quality_profile_id = (
                        SELECT tp.quality_profile_id FROM video_title_profiles tp
                         WHERE tp.kind=? AND tp.tmdb_id={tbl}.tmdb_id)
                     WHERE id=? AND quality_profile_id IS NULL AND tmdb_id IS NOT NULL
                       AND EXISTS (SELECT 1 FROM video_title_profiles tp
                                    JOIN quality_profiles qp ON qp.id = tp.quality_profile_id
                                   WHERE tp.kind=? AND tp.tmdb_id={tbl}.tmdb_id)""",
                (kind, int(row_id), kind))
        except sqlite3.Error as exc:   # an older schema without the table: nothing chosen
            logger.debug("title profile adoption skipped for %s %s: %s", kind, row_id, exc)

    def title_profile_choice(self, kind: str, tmdb_id) -> "int | None":
        """The profile chosen for a title not (yet) in the library, or None."""
        if not tmdb_id:
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT quality_profile_id FROM video_title_profiles WHERE kind=? AND tmdb_id=?",
                ("movie" if kind == "movie" else "show", int(tmdb_id))).fetchone()
            return int(row[0]) if row and row[0] else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def set_title_profile_choice(self, kind: str, tmdb_id, quality_profile_id) -> bool:
        """Choose a title's quality profile by tmdb id (0/None = back to the
        default): remembered for when it lands, stamped on its wishlist rows,
        and set on its library row if it is already here. One transaction."""
        k = "movie" if kind == "movie" else "show"
        tbl = "movies" if k == "movie" else "shows"
        pid = int(quality_profile_id) if quality_profile_id else None
        conn = self._get_connection()
        try:
            if pid:
                conn.execute(
                    "INSERT INTO video_title_profiles(kind, tmdb_id, quality_profile_id) VALUES(?,?,?) "
                    "ON CONFLICT(kind, tmdb_id) DO UPDATE SET quality_profile_id=excluded.quality_profile_id, "
                    "updated_at=CURRENT_TIMESTAMP", (k, int(tmdb_id), pid))
            else:
                conn.execute("DELETE FROM video_title_profiles WHERE kind=? AND tmdb_id=?",
                             (k, int(tmdb_id)))
            wl_kinds = ("movie",) if k == "movie" else ("show", "season", "episode")
            # a copy in another library (#2029) keeps its own profile
            conn.execute(
                f"UPDATE video_wishlist SET quality_profile_id=? WHERE tmdb_id=? "
                f"AND kind IN ({','.join('?' * len(wl_kinds))}) AND video_library_id IS NULL",
                (pid, int(tmdb_id), *wl_kinds))
            conn.execute(f"UPDATE {tbl} SET quality_profile_id=? WHERE tmdb_id=?",
                         (pid, int(tmdb_id)))
            conn.commit()
            return True
        except (sqlite3.Error, TypeError, ValueError):
            conn.rollback()
            logger.exception("set_title_profile_choice failed")
            return False
        finally:
            conn.close()

    # ── per-title acquisition overrides (P2) ─────────────────────────────────
    _OVERRIDE_LISTS = ("preferred_sources", "release_group_allow", "release_group_block",
                       "manual_aliases")
    _PACK_PREFS = ("auto", "prefer", "prefer_packs", "prefer_episodes", "packs_only", "episodes_only", "never")

    @staticmethod
    def _load_override_list(raw) -> list:
        """A stored JSON list back to a list of strings. Anything unreadable
        degrades to [] — 'follow the global config' — never to a filter that
        would silently stop grabbing the title."""
        try:
            v = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            return []
        if not isinstance(v, list):
            return []
        return [str(x).strip() for x in v if str(x).strip()]

    def title_overrides(self, kind: str, library_id) -> dict:
        """This title's acquisition overrides. Empty lists and 'auto' mean the
        global config applies."""
        out = {k: [] for k in self._OVERRIDE_LISTS}
        out["pack_preference"] = "auto"
        tbl = "movies" if kind == "movie" else "shows"
        if kind not in ("movie", "show"):
            return out
        cols = list(self._OVERRIDE_LISTS) + (["pack_preference"] if kind == "show" else [])
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT %s FROM %s WHERE id=?" % (", ".join(cols), tbl),
                               (int(library_id),)).fetchone()
            if not row:
                return out
            for k in self._OVERRIDE_LISTS:
                out[k] = self._load_override_list(row[k])
            if kind == "show":
                pref = (row["pack_preference"] or "auto").strip().lower()
                out["pack_preference"] = pref if pref in self._PACK_PREFS else "auto"
            return out
        except sqlite3.Error:
            logger.exception("title_overrides failed")
            return out
        finally:
            conn.close()

    def set_title_overrides(self, kind: str, library_id, **values) -> bool:
        """Replace this title's overrides. Only the keys passed are written."""
        if kind not in ("movie", "show"):
            return False
        tbl = "movies" if kind == "movie" else "shows"
        sets, args = [], []
        for k in self._OVERRIDE_LISTS:
            if k not in values:
                continue
            clean = [str(x).strip() for x in (values[k] or []) if str(x).strip()]
            sets.append("%s=?" % k)
            args.append(json.dumps(clean) if clean else None)
        if kind == "show" and "pack_preference" in values:
            pref = str(values.get("pack_preference") or "auto").strip().lower()
            sets.append("pack_preference=?")
            args.append(pref if pref in self._PACK_PREFS else "auto")
        if not sets:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE %s SET %s WHERE id=?" % (tbl, ", ".join(sets)),
                               args + [int(library_id)])
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_title_overrides failed")
            return False
        finally:
            conn.close()

    def title_overrides_for(self, kind: str, *, tmdb_id=None, library_id=None) -> dict:
        """The engine's lookup, shaped like quality_profile_id_for: the library
        row wins, tmdb id resolves a title the drain only knows by that."""
        out = {k: [] for k in self._OVERRIDE_LISTS}
        out["pack_preference"] = "auto"
        if kind not in ("movie", "show"):
            return out
        if library_id:
            return self.title_overrides(kind, library_id)
        if tmdb_id:
            tbl = "movies" if kind == "movie" else "shows"
            conn = self._get_connection()
            try:
                row = conn.execute("SELECT id FROM %s WHERE tmdb_id=?" % tbl,
                                   (int(tmdb_id),)).fetchone()
            except sqlite3.Error:
                logger.exception("title_overrides_for failed")
                row = None
            finally:
                conn.close()
            if row:
                return self.title_overrides(kind, row["id"])
        return out

    def set_title_quality_profile(self, kind: str, library_id, profile_id) -> bool:
        """Assign a quality profile to an owned movie/show (NULL/0 = Default).
        Also stamps the title's wishlist rows so in-flight wishes follow."""
        tbl = "movies" if kind == "movie" else "shows"
        pid = int(profile_id) if profile_id else None
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE {tbl} SET quality_profile_id=? WHERE id=?",
                               (pid, int(library_id)))
            row = conn.execute(f"SELECT tmdb_id FROM {tbl} WHERE id=?",
                               (int(library_id),)).fetchone()
            if row and row[0]:
                # a copy in another library (#2029) keeps its own profile
                conn.execute("UPDATE video_wishlist SET quality_profile_id=? WHERE tmdb_id=? "
                             "AND video_library_id IS NULL", (pid, int(row[0])))
                # the modal's earlier pick for this title follows the title page:
                # left behind, a later "back to Default" here fell through to it
                k = "movie" if kind == "movie" else "show"
                if pid:
                    conn.execute(
                        "INSERT INTO video_title_profiles(kind, tmdb_id, quality_profile_id) VALUES(?,?,?) "
                        "ON CONFLICT(kind, tmdb_id) DO UPDATE SET quality_profile_id=excluded.quality_profile_id, "
                        "updated_at=CURRENT_TIMESTAMP", (k, int(row[0]), pid))
                else:
                    conn.execute("DELETE FROM video_title_profiles WHERE kind=? AND tmdb_id=?",
                                 (k, int(row[0])))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_title_quality_profile failed")
            return False
        finally:
            conn.close()

    def set_show_series_type(self, library_id, series_type) -> bool:
        """Set a show's series type (P8): 'standard' | 'daily' | 'anime'. NULL/
        'standard' means standard. Drives episode query building in the drain."""
        st = str(series_type or "").strip().lower()
        if st not in ("standard", "daily", "anime"):
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE shows SET series_type=? WHERE id=?",
                               (None if st == "standard" else st, int(library_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_show_series_type failed")
            return False
        finally:
            conn.close()

    def show_pack_numbering(self, library_id):
        """A show's pack numbering (#2861), the stored dict, or None. Never raises."""
        from core.video.pack_numbering import loads
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT pack_numbering FROM shows WHERE id=?",
                               (int(library_id),)).fetchone()
            return loads(row[0]) if row else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def set_show_pack_numbering(self, library_id, numbering) -> bool:
        """Store a show's pack numbering (a pack_numbering.build dict), or
        None for TMDB's own. False when the show doesn't exist."""
        from core.video.pack_numbering import dumps
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE shows SET pack_numbering=? WHERE id=?",
                               (dumps(numbering), int(library_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_show_pack_numbering failed")
            return False
        finally:
            conn.close()

    def _series_type_lookup(self, tmdb_id, library_id, *, with_genre: bool) -> str:
        """Shared body of effective/routing_series_type. Never raises."""
        conn = self._get_connection()
        try:
            tmdb = tmdb_id
            if tmdb in (None, "") and library_id not in (None, ""):
                row = conn.execute("SELECT tmdb_id FROM shows WHERE id=?",
                                   (int(library_id),)).fetchone()
                tmdb = row["tmdb_id"] if row else None
                if tmdb in (None, ""):
                    # a library row with no TMDB id: judge that row alone
                    # (hand-set type, then its library, then -- search only --
                    # its genre); there is no hint to read without an id
                    lib_sql = ("(SELECT 'anime' FROM shows s WHERE s.id = ? AND s.library_name IN "
                               "(SELECT j.value FROM json_each(COALESCE((SELECT CASE WHEN "
                               "json_valid(vs.value) THEN vs.value END FROM video_settings vs "
                               "WHERE vs.key = s.server_source || '.anime_libraries'), '[]')) j))")
                    genre_sql = ("(SELECT 'anime' FROM show_genres sg JOIN genres g ON g.id = sg.genre_id "
                                 "WHERE sg.show_id = ? AND lower(g.name) = 'anime' LIMIT 1)")
                    sql = ("SELECT COALESCE((SELECT series_type FROM shows WHERE id = ?), " + lib_sql
                           + ((", " + genre_sql) if with_genre else "") + ") AS st")
                    args = [int(library_id)] * (3 if with_genre else 2)
                    row = conn.execute(sql, args).fetchone()
                    st = str((row["st"] if row else "") or "").strip().lower()
                    return st if st in ("daily", "anime") else "standard"
            if tmdb in (None, ""):
                return "standard"
            row = conn.execute("SELECT " + _show_type_sql("?1", with_genre=with_genre) + " AS st",
                               (int(tmdb),)).fetchone()
            st = str((row["st"] if row else "") or "").strip().lower()
            return st if st in ("daily", "anime") else "standard"
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("series type lookup failed")
            return "standard"
        finally:
            conn.close()

    def effective_series_type(self, tmdb_id=None, library_id=None) -> str:
        """A show's series type for SEARCH: 'standard' | 'daily' | 'anime'.

        Same rule the episode wishlist uses for ``series_type`` (see
        ``_show_type_sql``): set by hand, else an anime-marked library, else the
        hint for a show in no library, else the Anime genre. Looked up by TMDB id
        or by a library show id (resolved to its TMDB id so a type set by hand
        on another server's row counts). 'standard' when unknown -- never raises."""
        return self._series_type_lookup(tmdb_id, library_id, with_genre=True)

    def routing_series_type(self, tmdb_id=None, library_id=None) -> str:
        """A show's series type for deciding which library FOLDER it is filed in.

        ``effective_series_type`` without the genre fallback: a show the admin
        filed under TV stays with TV even when TMDB tags it Anime. Same lookup
        keys and never-raises contract."""
        return self._series_type_lookup(tmdb_id, library_id, with_genre=False)

    def owns_show(self, tmdb_id) -> bool:
        """True when the library decides this show's type: a row on the video
        server, or one on any server with a type set by hand. A row left under
        the other server is neither, so such a show keeps its hint. Never
        raises."""
        conn = self._get_connection()
        try:
            return conn.execute("SELECT 1 FROM shows s WHERE s.tmdb_id=? AND "
                                + _DECIDES_TYPE_SQL + " LIMIT 1",
                                (int(tmdb_id),)).fetchone() is not None
        except (sqlite3.Error, ValueError, TypeError):
            return False
        finally:
            conn.close()

    def show_type_hint(self, tmdb_id) -> dict | None:
        """The stored type for a show not in any library: {series_type, source}
        or None. Never raises."""
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT series_type, source FROM show_type_hints WHERE tmdb_id=?",
                               (int(tmdb_id),)).fetchone()
            return {"series_type": row["series_type"], "source": row["source"]} if row else None
        except (sqlite3.Error, ValueError, TypeError):
            return None
        finally:
            conn.close()

    def set_show_type_hint(self, tmdb_id, series_type, source: str = "user") -> bool:
        """Store the type of a show not in any library. A TMDB suggestion
        (source 'tmdb') never replaces a type an admin chose (source 'user')."""
        st = str(series_type or "").strip().lower()
        src = "tmdb" if str(source or "").lower() == "tmdb" else "user"
        if st not in ("standard", "daily", "anime"):
            return False
        conn = self._get_connection()
        try:
            if src == "tmdb":
                cur = conn.execute(
                    "INSERT INTO show_type_hints (tmdb_id, series_type, source) VALUES (?, ?, 'tmdb') "
                    "ON CONFLICT(tmdb_id) DO UPDATE SET series_type=excluded.series_type, "
                    "source='tmdb', updated_at=datetime('now') WHERE show_type_hints.source='tmdb'",
                    (int(tmdb_id), st))
            else:
                cur = conn.execute(
                    "INSERT INTO show_type_hints (tmdb_id, series_type, source) VALUES (?, ?, 'user') "
                    "ON CONFLICT(tmdb_id) DO UPDATE SET series_type=excluded.series_type, "
                    "source='user', updated_at=datetime('now')",
                    (int(tmdb_id), st))
            conn.commit()
            return cur.rowcount > 0
        except (sqlite3.Error, ValueError, TypeError):
            logger.exception("set_show_type_hint failed")
            return False
        finally:
            conn.close()

    def anime_libraries(self, server: str) -> list:
        """Titles of the TV libraries on ``server`` marked as anime."""
        return self._json_title_list(self.get_setting(str(server) + ".anime_libraries"))

    @staticmethod
    def _json_title_list(raw) -> list:
        try:
            v = json.loads(raw) if raw else []
        except (TypeError, ValueError):
            return []
        if not isinstance(v, list):
            return []
        out = []
        for x in v:
            t = str(x).strip() if isinstance(x, str) else ""
            if t and t not in out:
                out.append(t)
        return out

    def episode_absolute_number(self, show_tmdb_id, season_number, episode_number, *,
                                show_id=None):
        """The episode's ABSOLUTE number (anime numbering, P8): its 1-based position
        in the show's aired order, specials (season 0) excluded. None when the show
        or its episode list isn't in the library (can't be derived).

        ``show_id`` counts on that show row (the one a file is named by, so the
        importer and mass rename agree); left out, the show's first row, and a
        show kept in another season order is counted as it aired: that is what
        its releases are numbered by (#3224)."""
        try:
            s, e = int(season_number), int(episode_number)
        except (TypeError, ValueError):
            return None
        if show_id is None:
            from core.video.season_order import release_absolute
            aired = release_absolute(self, show_tmdb_id, s, e)
            if aired:
                return aired
        if s < 1 or e < 1:
            return None
        conn = self._get_connection()
        try:
            if show_id is not None:
                which, key = "?", int(show_id)
            else:
                which, key = "(SELECT id FROM shows WHERE tmdb_id=? ORDER BY id LIMIT 1)", int(show_tmdb_id)
            row = conn.execute(
                "SELECT COUNT(*) AS n, "
                "SUM(CASE WHEN e.season_number=? AND e.episode_number=? THEN 1 ELSE 0 END) AS hit "
                "FROM episodes e "
                # ONE show row only — a show mirrored on two servers would
                # otherwise count every episode twice
                "WHERE e.show_id = " + which + " "
                "AND e.season_number >= 1 AND e.episode_number IS NOT NULL "
                "AND (e.season_number < ? OR (e.season_number = ? AND e.episode_number <= ?))",
                (s, e, key, s, s, e)).fetchone()
            # the episode itself must be known — otherwise the count is a guess
            return int(row["n"]) if row and row["hit"] else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def episode_naming_show_id(self, show_tmdb_id, season_number, episode_number):
        """The show row an imported episode file is named by, the row mass
        rename and the naming check will count its absolute number on: the
        one already holding the episode's file, else one listing the episode,
        else the show's first row. None for a show not in the library."""
        try:
            tmdb, s, e = int(show_tmdb_id), int(season_number), int(episode_number)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT s.id, MAX(COALESCE(e.has_file, 0)) AS owned, COUNT(e.id) AS listed "
                "FROM shows s LEFT JOIN episodes e ON e.show_id = s.id "
                "AND e.season_number = ? AND e.episode_number = ? "
                "WHERE s.tmdb_id = ? GROUP BY s.id "
                "ORDER BY owned DESC, listed > 0 DESC, s.id LIMIT 1",
                (s, e, tmdb)).fetchone()
            return int(row[0]) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def episode_season_position(self, show_tmdb_id, season_number, episode_number):
        """(position, size): where the episode sits in its own season counting
        from 1, and how many episodes the season has. None when the episode
        isn't in the library. For a season numbered on from the last one
        (TMDB's Naruto Shippuden S19 runs E394 to E413), position is the number
        a release named per season carries (S19E04)."""
        try:
            s, e = int(season_number), int(episode_number)
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS size, "
                "SUM(CASE WHEN e.episode_number <= ? THEN 1 ELSE 0 END) AS pos, "
                "SUM(CASE WHEN e.episode_number = ? THEN 1 ELSE 0 END) AS hit "
                "FROM episodes e "
                "WHERE e.show_id = (SELECT id FROM shows WHERE tmdb_id=? ORDER BY id LIMIT 1) "
                "AND e.season_number = ?", (e, e, int(show_tmdb_id), s)).fetchone()
            return (int(row["pos"]), int(row["size"])) if row and row["hit"] else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def episode_air_date(self, show_tmdb_id, season_number, episode_number):
        """the episode's air date (YYYY-MM-DD) from the library, or None. a
        daily show's release is named by it, so a manual search judges by it
        the way the wishlist does (#2233). never raises."""
        try:
            args = (int(show_tmdb_id), int(season_number), int(episode_number))
        except (TypeError, ValueError):
            return None
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT e.air_date FROM episodes e JOIN shows s ON s.id = e.show_id "
                "WHERE s.tmdb_id = ? AND e.season_number = ? AND e.episode_number = ? "
                "AND e.air_date IS NOT NULL AND e.air_date <> '' LIMIT 1", args).fetchone()
            return str(row["air_date"])[:10] if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def show_episode_census(self, show_id=None, tmdb_id=None) -> dict:
        """{(season, episode): have} for every episode the library knows of a
        show, named by its library id or its tmdb id. every library row of
        that tmdb id counts, so an episode one server has is had. manual
        search reads it to say what a pack covers and what you already have
        (#2233). empty when the show isn't in the library. never raises."""
        conn = self._get_connection()
        try:
            if tmdb_id in (None, "") and show_id not in (None, ""):
                row = conn.execute("SELECT tmdb_id FROM shows WHERE id=?", (int(show_id),)).fetchone()
                tmdb_id = row["tmdb_id"] if row else None
            if tmdb_id not in (None, ""):
                rows = conn.execute(
                    "SELECT e.season_number AS s, e.episode_number AS e, MAX(e.has_file) AS have "
                    "FROM episodes e WHERE e.show_id IN (SELECT id FROM shows WHERE tmdb_id = ?) "
                    "GROUP BY e.season_number, e.episode_number", (int(tmdb_id),)).fetchall()
            elif show_id not in (None, ""):
                rows = conn.execute(
                    "SELECT season_number AS s, episode_number AS e, has_file AS have "
                    "FROM episodes WHERE show_id = ?", (int(show_id),)).fetchall()
            else:
                return {}
            return {(int(r["s"]), int(r["e"])): bool(r["have"]) for r in rows
                    if r["s"] is not None and r["e"] is not None}
        except (sqlite3.Error, TypeError, ValueError):
            return {}
        finally:
            conn.close()

    # ── requests (in-app Overseerr; arr-parity P4) ────────────────────────────
    def add_video_request(self, *, profile_id, requester_name, kind, tmdb_id, title,
                          year=None, poster_url=None, note=None, monitor="future",
                          quality_profile_id=None, season_number=None,
                          episode_number=None, youtube_id=None,
                          channel_youtube_id=None, channel_title=None,
                          source="soulsync", requested_seasons=None,
                          target_library_id=None, target_library_name=None, follow=None):
        """File a request. One PENDING request per identity — (profile, kind,
        tmdb) for movies/shows, (profile, kind, tmdb, season, episode) for
        episodes, (profile, kind, youtube_id) for youtube. Re-asking returns
        the existing id ('already'). Returns (id, created). ``follow``: False
        for a show asked for without its new episodes (#3082)."""
        src = str(source or "soulsync").strip().lower() or "soulsync"
        seasons_json = None
        if requested_seasons is not None:
            if isinstance(requested_seasons, str):
                seasons_json = requested_seasons.strip() or None
            else:
                try:
                    clean_seasons = sorted({int(s) for s in requested_seasons if int(s) >= 0})
                    if clean_seasons:
                        seasons_json = json.dumps(clean_seasons)
                except (TypeError, ValueError):
                    seasons_json = None
        conn = self._get_connection()
        try:
            if kind == "episode":
                row = conn.execute(
                    "SELECT id FROM video_requests WHERE profile_id=? AND kind='episode' "
                    "AND tmdb_id=? AND season_number=? AND episode_number=? "
                    "AND status='pending'",
                    (int(profile_id), int(tmdb_id), int(season_number),
                     int(episode_number))).fetchone()
            elif kind == "youtube":
                row = conn.execute(
                    "SELECT id FROM video_requests WHERE profile_id=? AND kind='youtube' "
                    "AND youtube_id=? AND status='pending'",
                    (int(profile_id), str(youtube_id))).fetchone()
            else:
                row = conn.execute(
                    "SELECT id FROM video_requests WHERE profile_id=? AND kind=? AND tmdb_id=? "
                    "AND status='pending'", (int(profile_id), kind, int(tmdb_id))).fetchone()
            if row:
                return row["id"], False
            cur = conn.execute(
                "INSERT INTO video_requests (profile_id, requester_name, kind, tmdb_id, title, "
                "year, poster_url, note, monitor, quality_profile_id, season_number, "
                "episode_number, youtube_id, channel_youtube_id, channel_title, "
                "source, requested_seasons, target_library_id, target_library_name, follow) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(profile_id), requester_name, kind, int(tmdb_id), title, year,
                 poster_url, note, monitor or "future",
                 int(quality_profile_id) if quality_profile_id else None,
                 int(season_number) if season_number is not None else None,
                 int(episode_number) if episode_number is not None else None,
                 str(youtube_id) if youtube_id else None,
                 str(channel_youtube_id) if channel_youtube_id else None,
                 str(channel_title) if channel_title else None,
                 src, seasons_json,
                 int(target_library_id) if target_library_id else None,
                 str(target_library_name).strip()[:120] if target_library_name else None,
                 None if follow is None else int(bool(follow))))
            rid = cur.lastrowid
            # the request limit counts from this log, which outlives the row
            conn.execute("INSERT OR IGNORE INTO video_request_log (profile_id, request_id, kind) "
                         "VALUES (?, ?, ?)", (int(profile_id), rid, kind))
            conn.execute(
                "INSERT INTO video_request_events "
                "(request_id, event_type, actor_id, actor_name, source, details) "
                "VALUES (?, 'submitted', ?, ?, ?, ?)",
                (rid, int(profile_id), requester_name, src, note))
            conn.commit()
            return rid, True
        except sqlite3.Error:
            logger.exception("add_video_request failed")
            return None, False
        finally:
            conn.close()

    def open_requests_for(self, kind: str, tmdb_ids) -> dict:
        """{tmdb_id: [request rows]} of the approved requests not arrived yet
        for these titles (#2517: the wishlist says who asked and through
        what). ``kind`` 'movie' reads movie requests, 'show' reads show and
        episode requests. one query."""
        ids = sorted({int(t) for t in (tmdb_ids or []) if t is not None})
        if not ids:
            return {}
        kinds = ("movie",) if kind == "movie" else ("show", "episode")
        ph = ",".join("?" * len(ids))
        kph = ",".join("?" * len(kinds))
        conn = self._get_connection()
        try:
            out: dict = {}
            for r in conn.execute(
                    f"SELECT id, kind, tmdb_id, profile_id, requester_name, source, "
                    f"season_number, episode_number, acquisition, resolved_at "
                    f"FROM video_requests WHERE status='approved' AND available_at IS NULL "
                    f"AND kind IN ({kph}) AND tmdb_id IN ({ph}) ORDER BY resolved_at, id",
                    (*kinds, *ids)):
                out.setdefault(int(r["tmdb_id"]), []).append(dict(r))
            return out
        except sqlite3.Error:
            logger.exception("open_requests_for failed")
            return {}
        finally:
            conn.close()

    def list_video_requests(self, *, profile_id=None, status=None, limit=200) -> list:
        """Requests, newest first. profile_id None = all (admin); else own only."""
        where, args = [], []
        if profile_id is not None:
            where.append("profile_id=?")
            args.append(int(profile_id))
        if status:
            where.append("status=?")
            args.append(status)
        sql = ("SELECT * FROM video_requests" +
               ((" WHERE " + " AND ".join(where)) if where else "") +
               " ORDER BY (status='pending') DESC, created_at DESC, id DESC LIMIT ?")
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(sql, args + [max(1, int(limit))])]
        except sqlite3.Error:
            logger.exception("list_video_requests failed")
            return []
        finally:
            conn.close()

    def get_video_request(self, request_id) -> dict | None:
        conn = self._get_connection()
        try:
            row = conn.execute("SELECT * FROM video_requests WHERE id=?",
                               (int(request_id),)).fetchone()
            return dict(row) if row else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            conn.close()

    def resolve_video_request(self, request_id, *, status, resolved_by, admin_response=None) -> bool:
        """Approve/deny a PENDING request (terminal states never flip back)."""
        if status not in ("approved", "denied"):
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_requests SET status=?, admin_response=?, resolved_by=?, "
                "resolved_at=datetime('now') WHERE id=? AND status='pending'",
                (status, admin_response, int(resolved_by), int(request_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("resolve_video_request failed")
            return False
        finally:
            conn.close()

    def delete_video_request(self, request_id, profile_id=None, include_resolved=False) -> bool:
        """Delete a request row.

        ``profile_id`` scopes to that profile's own rows (member); None = any
        row (admin). ``include_resolved`` False keeps the original withdraw
        semantics (pending only); True also removes approved/denied rows —
        the "remove from history" action. Approval side effects (wishlist /
        watchlist entries) are never touched; this only clears the record."""
        where, args = ["id=?"], [int(request_id)]
        if profile_id is not None:
            where.append("profile_id=?")
            args.append(int(profile_id))
        if not include_resolved:
            where.append("status='pending'")
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_requests WHERE " + " AND ".join(where), args)
            if cur.rowcount > 0:
                conn.execute("DELETE FROM video_request_events WHERE request_id=?", (int(request_id),))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("delete_video_request failed")
            return False
        finally:
            conn.close()

    def delete_profile_data(self, profile_id: int) -> int:
        """Remove every video-side row belonging to a (music-side) profile —
        called when a profile is deleted so requests/issues don't orphan.
        Schema-derived like the music sweep: any table with an exact
        ``profile_id`` column is cleaned (``quality_profile_id`` etc. never
        match). Returns rows removed."""
        if int(profile_id) == 1:
            return 0
        removed = 0
        conn = self._get_connection()
        try:
            # open issues are problems with the library, not with the person:
            # they stay in the admin's queue (reporter_name is already kept)
            try:
                self.issue_threads.hand_open_issues_to_admin(conn, int(profile_id), "")
                conn.commit()
            except sqlite3.Error:
                logger.debug("keeping open video issues on profile delete failed", exc_info=True)
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'").fetchall()]
            for table in tables:
                try:
                    cols = {c[1] for c in conn.execute(
                        f"PRAGMA table_info({table})").fetchall()}   # noqa: S608 - name from sqlite_master
                    if 'profile_id' in cols:
                        cur = conn.execute(
                            f"DELETE FROM {table} WHERE profile_id = ?",   # noqa: S608
                            (int(profile_id),))
                        removed += cur.rowcount
                except sqlite3.Error:
                    logger.debug("video profile sweep: %s failed", table, exc_info=True)
            conn.commit()
            if removed:
                logger.info("Removed %d video-side row(s) for deleted profile %s",
                            removed, profile_id)
            return removed
        except sqlite3.Error:
            logger.exception("delete_profile_data failed")
            return removed
        finally:
            conn.close()

    def clear_resolved_video_requests(self, profile_id=None) -> int:
        """Remove all approved/denied request rows (admin housekeeping;
        profile_id scopes to one member's history). Pending rows are never
        touched. Returns the number of rows removed."""
        where = "status IN ('approved','denied')"
        args = []
        if profile_id is not None:
            where += " AND profile_id=?"
            args.append(int(profile_id))
        conn = self._get_connection()
        try:
            cur = conn.execute("DELETE FROM video_requests WHERE " + where, args)
            if cur.rowcount > 0:
                conn.execute(
                    "DELETE FROM video_request_events WHERE request_id NOT IN (SELECT id FROM video_requests)"
                )
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("clear_resolved_video_requests failed")
            return 0
        finally:
            conn.close()

    def video_requests_status_counts(self, profile_id=None) -> dict:
        """{pending, approved, denied} counts for the page tabs (all rows for
        admins, own rows for members)."""
        counts = {"pending": 0, "approved": 0, "denied": 0}
        sql = "SELECT status, COUNT(*) FROM video_requests"
        args = []
        if profile_id is not None:
            sql += " WHERE profile_id=?"
            args.append(int(profile_id))
        sql += " GROUP BY status"
        conn = self._get_connection()
        try:
            for status, n in conn.execute(sql, args).fetchall():
                if status in counts:
                    counts[status] = n
            return counts
        except sqlite3.Error:
            return counts
        finally:
            conn.close()

    def annotate_requests_in_library(self, rows) -> None:
        """Stamp each request dict with ``in_library`` — whether a library row
        (movies/shows) exists for its tmdb id. This is what lets an approved
        request show 'In library' instead of sitting ambiguously forever.
        Episodes check the exact episode; youtube checks the download ledger."""
        wanted = {"movie": set(), "show": set()}
        want_episodes, want_youtube = [], set()
        for r in rows:
            kind, tid = r.get("kind"), r.get("tmdb_id")
            if kind in wanted and tid:
                wanted[kind].add(int(tid))
            elif kind == "episode" and tid:
                want_episodes.append(r)
            elif kind == "youtube" and r.get("youtube_id"):
                want_youtube.add(str(r["youtube_id"]))
        owned = {"movie": set(), "show": set()}
        conn = self._get_connection()
        try:
            for kind, table in (("movie", "movies"), ("show", "shows")):
                ids = list(wanted[kind])
                if not ids:
                    continue
                ph = ",".join("?" * len(ids))
                # a movie row can outlive its file (has_file=0 after a delete):
                # only a file is the movie in the library, or an approval of it
                # would read "arrived" before anything was downloaded (#2516)
                has_file = " AND has_file=1" if kind == "movie" else ""
                owned[kind] = {row[0] for row in conn.execute(
                    f"SELECT DISTINCT tmdb_id FROM {table} WHERE tmdb_id IN ({ph}){has_file}", ids)}
        except sqlite3.Error:
            logger.exception("annotate_requests_in_library failed")
        finally:
            conn.close()
        owned_yt = set()
        if want_youtube:
            try:
                owned_yt = set(self.owned_youtube_video_ids()) & want_youtube
            except Exception:  # noqa: BLE001 - annotation is best-effort
                owned_yt = set()
        show_files: dict = {}
        if wanted["show"]:
            conn = self._get_connection()
            try:
                ids = list(wanted["show"])
                ph = ",".join("?" * len(ids))
                for row in conn.execute(
                        f"SELECT DISTINCT s.tmdb_id, e.season_number FROM episodes e "
                        f"JOIN shows s ON s.id=e.show_id WHERE s.tmdb_id IN ({ph}) AND e.has_file=1",
                        ids):
                    show_files.setdefault(int(row[0]), set()).add(int(row[1]))
            except sqlite3.Error:
                logger.exception("annotate_requests_in_library show files failed")
            finally:
                conn.close()
        for r in rows:
            kind = r.get("kind")
            if kind == "show":
                # a show is here once an episode of what it asked for is
                # (#2516): a row without files, or another season, isn't it
                have = show_files.get(int(r["tmdb_id"])) if r.get("tmdb_id") else None
                want = set(self._requested_seasons(r))
                r["in_library"] = bool(have) and (not want or bool(have & want))
                continue
            if kind == "episode":
                r["in_library"] = self.episode_in_library(
                    r.get("tmdb_id"), r.get("season_number"), r.get("episode_number"))
            elif kind == "youtube":
                r["in_library"] = str(r.get("youtube_id") or "") in owned_yt
            else:
                r["in_library"] = bool(r.get("tmdb_id")) and \
                    int(r["tmdb_id"]) in owned.get(kind, set())

    def claim_video_requests(self, kind, tmdb_id, *, resolved_by, admin_response=None,
                             status="approved", season_number=None,
                             episode_number=None, youtube_id=None,
                             resolved_by_name=None, event_details=None) -> list:
        """take every PENDING request for one title (several people may have
        asked) to ``status`` in one statement, and return the rows taken.
        claiming before acquiring is what keeps a deny that lands mid-approve
        from leaving a wishlisted title that reads "denied". Episodes scope
        to the season/episode, youtube to the video id — two different
        episodes (or videos) are different titles."""
        if status not in ("approved", "denied"):
            return []
        actor_name = str(resolved_by_name).strip()[:120] if resolved_by_name else None
        conn = self._get_connection()
        try:
            where = "kind=? AND tmdb_id=? AND status='pending'"
            args: list = [kind, int(tmdb_id)]
            if kind == "episode":
                where += " AND season_number=? AND episode_number=?"
                args += [int(season_number), int(episode_number)]
            elif kind == "youtube":
                where += " AND youtube_id=?"
                args += [str(youtube_id)]
            rows = [dict(r) for r in conn.execute(
                f"SELECT * FROM video_requests WHERE {where}", args).fetchall()]
            if not rows:
                return []
            ids = [r["id"] for r in rows]
            ph = ",".join("?" * len(ids))
            cur = conn.execute(
                f"UPDATE video_requests SET status=?, admin_response=?, resolved_by=?, "
                f"approved_by_name=?, modified_by=?, modified_by_name=?, "
                f"resolved_at=datetime('now'), modified_at=datetime('now') "
                f"WHERE status='pending' AND id IN ({ph})",
                (status, admin_response, int(resolved_by), actor_name,
                 int(resolved_by), actor_name, *ids))
            if cur.rowcount != len(ids):
                # someone else resolved part of it between the read and the write
                taken = {r[0] for r in conn.execute(
                    f"SELECT id FROM video_requests WHERE id IN ({ph}) AND status=? "
                    f"AND resolved_by=?", (*ids, status, int(resolved_by))).fetchall()}
                rows = [r for r in rows if r["id"] in taken]
            ev_type = "approved" if status == "approved" else "declined"
            ev_detail = event_details if event_details is not None else admin_response
            for r in rows:
                conn.execute(
                    "INSERT INTO video_request_events "
                    "(request_id, event_type, actor_id, actor_name, source, details) "
                    "VALUES (?, ?, ?, ?, 'soulsync', ?)",
                    (int(r["id"]), ev_type, int(resolved_by), actor_name, ev_detail))
            conn.commit()
            return rows
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("claim_video_requests failed")
            return []
        finally:
            conn.close()

    def unclaim_video_requests(self, ids) -> int:
        """put claimed requests back to pending (the acquisition step failed)."""
        ids = [int(i) for i in ids or []]
        if not ids:
            return 0
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE video_requests SET status='pending', admin_response=NULL, resolved_by=NULL, "
                f"resolved_at=NULL, approved_by_name=NULL, modified_by=NULL, modified_by_name=NULL, "
                f"modified_at=NULL WHERE status='approved' AND id IN ({ph})", ids)
            conn.execute(
                f"DELETE FROM video_request_events WHERE event_type='approved' AND request_id IN ({ph})",
                ids)
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("unclaim_video_requests failed")
            return 0
        finally:
            conn.close()

    def set_wishlist_quality_for_tmdb(self, tmdb_id, quality_profile_id,
                                      season_number=None, episode_number=None,
                                      profile_id=None) -> int:
        """stamp every wishlist row of one title (the movie, or a show's
        episodes) with a quality profile. With season/episode, only that one
        episode row. profile_id=None stamps every profile (the download-landed
        path); the approval path passes the requester's profile. returns rows
        touched."""
        if not quality_profile_id:
            return 0
        conn = self._get_connection()
        try:
            pwhere, pargs = (" AND profile_id=?", [int(profile_id)]) if profile_id is not None else ("", [])
            if season_number is not None and episode_number is not None:
                cur = conn.execute("UPDATE video_wishlist SET quality_profile_id=? WHERE tmdb_id=? "
                                   "AND kind='episode' AND season_number=? AND episode_number=?" + pwhere,
                                   (int(quality_profile_id), int(tmdb_id),
                                    int(season_number), int(episode_number)) + tuple(pargs))
            else:
                # a copy in another library (#2029) keeps its own profile
                cur = conn.execute("UPDATE video_wishlist SET quality_profile_id=? WHERE tmdb_id=? "
                                   "AND kind IN ('movie','episode') AND video_library_id IS NULL" + pwhere,
                                   (int(quality_profile_id), int(tmdb_id)) + tuple(pargs))
            conn.commit()
            return cur.rowcount
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("set_wishlist_quality_for_tmdb failed")
            return 0
        finally:
            conn.close()

    def annotate_request_progress(self, rows) -> None:
        """stamp approved request rows with where the acquisition stands:
        ``progress`` = {wanted, failed, owned, total, upgrading} from the
        wishlist and the library, and ``state`` = available | partial | failed
        | on_the_way.

        a request is for the title, not for a quality (#2516): a movie or an
        episode with a file is available. a wish still open on it is the
        quality profile looking for something better (``upgrading``), not
        the request still on its way. a show counts the seasons it asked for
        (``requested_seasons``), every season when it asked for none, and a
        wish on an episode that has its file is an upgrade too."""
        want = [r for r in rows if r.get("status") == "approved" and r.get("tmdb_id")]
        if not want:
            return
        open_ = "status NOT IN ('downloaded','failed')"
        # an episode row of this show with its file (the wish on it is an upgrade)
        has_ep_file = ("EXISTS (SELECT 1 FROM episodes e JOIN shows s ON s.id=e.show_id "
                       "WHERE s.tmdb_id=video_wishlist.tmdb_id "
                       "AND e.season_number=video_wishlist.season_number "
                       "AND e.episode_number=video_wishlist.episode_number AND e.has_file=1)")
        conn = self._get_connection()
        try:
            for r in want:
                tid = int(r["tmdb_id"])
                pid = int(r.get("profile_id") or 1)
                upgrading = 0
                if r.get("kind") == "movie":
                    owned = conn.execute("SELECT COUNT(*) FROM movies WHERE tmdb_id=? AND has_file=1",
                                         (tid,)).fetchone()[0]
                    owned = 1 if owned else 0
                    # the title's own row: a copy wanted in another library
                    # (#2029) is its own thing, not this request's upgrade
                    statuses = [x["status"] for x in conn.execute(
                        "SELECT status FROM video_wishlist WHERE kind='movie' "
                        "AND profile_id=? AND tmdb_id=? AND video_library_id IS NULL",
                        (pid, tid)).fetchall()]
                    is_open = any(st not in ("downloaded", "failed") for st in statuses)
                    if owned:
                        upgrading = 1 if is_open else 0
                        wanted = failed = 0
                    else:
                        wanted = 1 if is_open else 0
                        failed = 1 if (statuses and not is_open
                                       and any(st == "failed" for st in statuses)) else 0
                    total = 1
                elif r.get("kind") == "episode":
                    sn, en = r.get("season_number"), r.get("episode_number")
                    w = conn.execute("SELECT status FROM video_wishlist WHERE kind='episode' "
                                     "AND profile_id=? AND tmdb_id=? "
                                     "AND season_number=? AND episode_number=?",
                                     (pid, tid, sn, en)).fetchone()
                    owned = conn.execute(
                        "SELECT COUNT(*) FROM episodes e JOIN shows s ON s.id=e.show_id "
                        "WHERE s.tmdb_id=? AND e.season_number=? AND e.episode_number=? AND e.has_file=1",
                        (tid, sn, en)).fetchone()[0]
                    owned = 1 if owned else 0
                    is_open = bool(w and w["status"] not in ("downloaded", "failed"))
                    if owned:
                        upgrading = 1 if is_open else 0
                        wanted = failed = 0
                    else:
                        wanted = 1 if is_open else 0
                        failed = 1 if (w and w["status"] == "failed") else 0
                    total = 1
                else:
                    seasons = self._requested_seasons(r)
                    sfilter, sargs = "", []
                    if seasons:
                        sfilter = " AND season_number IN (%s)" % ",".join("?" * len(seasons))
                        sargs = list(seasons)
                    base = ("FROM video_wishlist WHERE kind='episode' AND profile_id=? AND tmdb_id=?"
                            + sfilter)
                    # One scan of this profile's wishes, checking the library
                    # once per outstanding episode even for upgrade searches.
                    wanted, upgrading, failed = conn.execute(
                        f"""WITH wishes AS MATERIALIZED (
                                SELECT status, {has_ep_file} AS owned
                                {base} AND status != 'downloaded'
                            )
                            SELECT COUNT(*) FILTER (WHERE {open_} AND NOT owned),
                                   COUNT(*) FILTER (WHERE {open_} AND owned),
                                   COUNT(*) FILTER (WHERE status='failed' AND NOT owned)
                            FROM wishes""", [pid, tid, *sargs]).fetchone()
                    efilter = (" AND e.season_number IN (%s)" % ",".join("?" * len(seasons))
                               if seasons else "")
                    owned = conn.execute(
                        "SELECT COUNT(*) FROM episodes e JOIN shows s ON s.id=e.show_id "
                        "WHERE s.tmdb_id=? AND e.has_file=1" + efilter,
                        [tid, *sargs]).fetchone()[0]
                    total = owned + wanted + failed
                r["progress"] = {"owned": owned, "wanted": wanted, "failed": failed,
                                 "total": total, "upgrading": upgrading}
                if owned and not wanted and not failed:
                    r["state"] = "available"
                elif failed and not wanted:
                    r["state"] = "failed" if not owned else "partial"
                elif owned:
                    r["state"] = "partial"
                else:
                    r["state"] = "on_the_way"
        except sqlite3.Error:
            logger.exception("annotate_request_progress failed")
        finally:
            conn.close()
        # #2517: nothing wants it anymore and it won't be put back: taken off
        # the wishlist by its asker, or dropped off again after its one
        # re-file. it says so instead of "on the way" with a next search
        idle = [r for r in want if r.get("state") == "on_the_way" and r.get("kind") in ("movie", "episode")
                and not (r.get("progress") or {}).get("wanted")]
        if idle:
            stops = self.request_stop_events([r["id"] for r in idle if r.get("id")])
            for r in idle:
                why = stops.get(int(r.get("id") or 0))
                if why:
                    r["state"] = "stopped"
                    r["stopped"] = "removed" if "wish_removed" in why else "dropped"

    @staticmethod
    def _requested_seasons(row) -> list:
        """the seasons a show request asked for (#2416's requested_seasons,
        a json list), [] for every season"""
        raw = row.get("requested_seasons")
        if not raw:
            return []
        try:
            vals = json.loads(raw) if isinstance(raw, str) else raw
            return sorted({int(v) for v in vals if int(v) >= 0}) if isinstance(vals, list) else []
        except (TypeError, ValueError):
            return []

    def request_search_state(self, kind, tmdb_id, *, profile_id, season_number=None,
                             episode_number=None) -> dict:
        """Search progress for a single title, using the same rules as the page."""
        return self.request_search_states([{
            "kind": kind, "tmdb_id": tmdb_id, "profile_id": profile_id,
            "season_number": season_number, "episode_number": episode_number,
        }])[0]

    def request_search_states(self, rows) -> list:
        """One checkout per page. Keep the request position, including duplicates.

        Separate the three shapes so SQLite can use the movie and episode
        partial indexes, including both episode coordinates for a single ask.
        A show's search history, as before, covers the whole show's open wishes.
        """
        groups = {"movie": [], "show": [], "episode": []}
        results = []
        for i, row in enumerate(rows):
            results.append({})
            kind = row["kind"] if row["kind"] in ("movie", "episode") else "show"
            groups[kind].append((i, int(row.get("profile_id") or 1), int(row["tmdb_id"]),
                                 int(row.get("season_number") or 0) if kind == "episode" else 0,
                                 int(row.get("episode_number") or 0) if kind == "episode" else 0))
        if not results:
            return results
        conn = self._get_connection()
        try:
            for kind, group in groups.items():
                if not group:
                    continue
                media = "movie" if kind == "movie" else "episode"
                match = (f"w.kind='{media}' AND w.tmdb_id=q.tid AND w.profile_id=q.pid "
                         "AND w.awaiting_selection=0 AND w.status NOT IN ('downloaded','failed')")
                if kind == "episode":
                    match += " AND w.season_number=q.sn AND w.episode_number=q.en"
                # The latest refusal can be older than the latest search.
                # Keep the indexed lookup independent of the aggregate.
                # Five binds per request. Stay below SQLite's older 999 limit.
                for start in range(0, len(group), 128):
                    batch = group[start:start + 128]
                    values = ",".join(["(?,?,?,?,?)"] * len(batch))
                    query = f"""
                        WITH q(pos,pid,tid,sn,en) AS (VALUES {values})
                        SELECT q.pos, COUNT(w.id) AS wanted,
                               SUM(CASE WHEN w.status='monitored' OR
                                   (w.kind='episode' AND date(w.air_date)>date('now'))
                                   THEN 1 ELSE 0 END) AS unreleased,
                               COALESCE(MAX(w.search_attempts), 0) AS searches,
                               MAX(w.last_search_at) AS last_search_at,
                               (SELECT w.last_refusal FROM video_wishlist w
                                 WHERE {match} AND COALESCE(w.last_refusal,'')!=''
                                 ORDER BY w.last_search_at DESC LIMIT 1) AS refusal
                          FROM q LEFT JOIN video_wishlist w ON {match}
                         GROUP BY q.pos
                    """
                    for found in conn.execute(query, [v for key in batch for v in key]):
                        state = dict(found)
                        pos = state.pop("pos")
                        results[pos] = state
        except sqlite3.Error:
            logger.exception("request_search_states failed")
        finally:
            conn.close()
        return results

    # ── approved requests held for a release pick (#2199) ───────────────
    # video_requests.acquisition = 'manual' on the approved rows, and their
    # wishlist rows awaiting_selection = 1 until the picked release lands
    # (the import takes the row off the wishlist the usual way).

    def set_video_requests_acquisition(self, ids, mode) -> int:
        ids = [int(i) for i in ids or []]
        if not ids or mode not in ("auto", "manual"):
            return 0
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            cur = conn.execute(f"UPDATE video_requests SET acquisition=? WHERE id IN ({ph})", (mode, *ids))
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("set_video_requests_acquisition failed")
            return 0
        finally:
            conn.close()

    def manual_video_requests(self) -> list:
        """approved requests held for a pick, oldest approval first. arrived
        or not: a show counts as arrived with its first episode, and the
        rest of it can still be waiting for a pick."""
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_requests WHERE status='approved' AND acquisition='manual' "
                "ORDER BY resolved_at, id")]
        except sqlite3.Error:
            logger.exception("manual_video_requests failed")
            return []
        finally:
            conn.close()

    @staticmethod
    def _held_where(kind, tmdb_id, season_number=None, episode_number=None, profile_ids=None):
        wk = "movie" if kind == "movie" else "episode"
        where = "kind=? AND tmdb_id=? AND awaiting_selection=1"
        args: list = [wk, int(tmdb_id)]
        if wk == "episode" and season_number is not None:
            where += " AND season_number=?"
            args.append(int(season_number))
            if episode_number is not None:
                where += " AND episode_number=?"
                args.append(int(episode_number))
        if profile_ids is not None:
            pids = [int(p) for p in profile_ids] or [-1]
            where += " AND profile_id IN (%s)" % ",".join("?" * len(pids))
            args += pids
        return where, args

    def held_wishlist_rows(self, kind, tmdb_id, *, season_number=None, episode_number=None,
                           profile_ids=None) -> list:
        """the held rows of one title (a movie, or a show's episodes)."""
        if not tmdb_id:
            return []
        where, args = self._held_where(kind, tmdb_id, season_number, episode_number, profile_ids)
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT id, profile_id, kind, tmdb_id, title, year, poster_url, season_number, "
                "episode_number, episode_title, air_date, status FROM video_wishlist WHERE " + where +
                " ORDER BY season_number, episode_number", args)]
        except sqlite3.Error:
            logger.exception("held_wishlist_rows failed")
            return []
        finally:
            conn.close()

    def wishlist_held(self, kind, tmdb_id, *, season_number=None, episode_number=None) -> bool:
        """is any profile's row for this item held for a pick? the download
        monitor asks before it retries a failed pick with another release.
        True on a read error: never pick for an admin on a guess."""
        if not tmdb_id:
            return False
        where, args = self._held_where(kind, tmdb_id, season_number, episode_number)
        conn = self._get_connection()
        try:
            return conn.execute("SELECT 1 FROM video_wishlist WHERE " + where + " LIMIT 1",
                                args).fetchone() is not None
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("wishlist_held failed")
            return True
        finally:
            conn.close()

    def release_held_wishlist(self, kind, tmdb_id, *, profile_ids=None, season_number=None,
                              episode_number=None) -> int:
        """held rows go back to the drain ("download it automatically
        instead"). returns rows released."""
        if not tmdb_id:
            return 0
        where, args = self._held_where(kind, tmdb_id, season_number, episode_number, profile_ids)
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE video_wishlist SET awaiting_selection=0 WHERE " + where, args)
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("release_held_wishlist failed")
            return 0
        finally:
            conn.close()

    def note_wish_removed(self, profile_id, scope: str, tmdb_id=None, season_number=None,
                          episode_number=None, actor_name=None) -> int:
        """#2517: a person took an approved request's title off their own
        wishlist. that's them saying they don't want it anymore: their open
        approved requests it covers get a ``wish_removed`` history line, and
        keep_monitored never puts the wish back. ``scope`` is the wishlist's
        (movie | show | season | episode), or 'all-movie' / 'all-show' /
        'all-anime' for clearing a tab: while an anime library is usable the
        TV tab's clear covers the shows that aren't anime and the Anime tab's
        the anime ones, as the tabs list them (anime_tmdb_sql). returns
        requests marked."""
        if scope in ("movie", "all-movie"):
            kinds, extra, args = ("movie",), "", []
        elif scope == "all-show":
            kinds, extra, args = ("show", "episode"), " AND NOT " + anime_tmdb_sql("video_requests.tmdb_id"), []
        elif scope == "all-anime":
            kinds, extra, args = ("show", "episode"), " AND " + anime_tmdb_sql("video_requests.tmdb_id"), []
        elif scope == "show":
            kinds, extra, args = ("show", "episode"), "", []
        elif scope == "season":
            kinds, extra, args = ("episode", "show"), " AND (kind='show' OR season_number=?)", [season_number]
        elif scope == "episode":
            kinds = ("episode",)
            extra, args = " AND season_number=? AND episode_number=?", [season_number, episode_number]
        else:
            return 0
        where = ("status='approved' AND available_at IS NULL AND profile_id=? AND kind IN (%s)"
                 % ",".join("?" * len(kinds)))
        params = [int(profile_id), *kinds]
        if not scope.startswith("all-"):
            where += " AND tmdb_id=?"
            params.append(int(tmdb_id))
        where += extra
        params += [int(a) if a is not None else None for a in args]
        conn = self._get_connection()
        try:
            ids = [r[0] for r in conn.execute(f"SELECT id FROM video_requests WHERE {where}", params)]
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("note_wish_removed failed")
            return 0
        finally:
            conn.close()
        if ids:
            self.record_video_request_event(ids, "wish_removed", actor_id=int(profile_id),
                                            actor_name=actor_name, source="soulsync",
                                            details="Taken off the wishlist")
        return len(ids)

    def request_stop_events(self, ids) -> dict:
        """{request id: {'requeued', 'wish_removed'} it has} for these ids."""
        ids = [int(i) for i in ids or []]
        if not ids:
            return {}
        conn = self._get_connection()
        try:
            ph = ",".join("?" * len(ids))
            out: dict = {}
            for r in conn.execute(
                    f"SELECT request_id, event_type FROM video_request_events WHERE request_id IN ({ph}) "
                    f"AND event_type IN ('requeued', 'wish_removed')", ids):
                out.setdefault(int(r[0]), set()).add(r[1])
            return out
        except sqlite3.Error:
            logger.exception("request_stop_events failed")
            return {}
        finally:
            conn.close()

    def requests_not_refiled(self, ids) -> set:
        """#2517: of these request ids, the ones keep_monitored must leave
        alone: put back once already (``requeued``) or taken off the wishlist
        by their asker (``wish_removed``). read from the history, so it holds
        across restarts."""
        ids = [int(i) for i in ids or []]
        if not ids:
            return set()
        conn = self._get_connection()
        try:
            ph = ",".join("?" * len(ids))
            return {int(r[0]) for r in conn.execute(
                f"SELECT DISTINCT request_id FROM video_request_events WHERE request_id IN ({ph}) "
                f"AND event_type IN ('requeued', 'wish_removed')", ids)}
        except sqlite3.Error:
            logger.exception("requests_not_refiled failed")
            return set(ids)        # unsure: re-file nothing
        finally:
            conn.close()

    def requests_without_a_wish(self, rows) -> list:
        """#2517: the approved movie and episode requests (of ``rows``) whose
        title isn't here and whose requester's wishlist no longer has it at
        all, so nothing would ever search it again. a wish that gave up
        (status failed) is still a wish: the request says it couldn't be found."""
        out = []
        conn = self._get_connection()
        try:
            for r in rows or []:
                kind, tid = r.get("kind"), r.get("tmdb_id")
                if kind not in ("movie", "episode") or not tid:
                    continue
                pid = int(r.get("profile_id") or 1)
                if kind == "movie":
                    if conn.execute("SELECT 1 FROM movies WHERE tmdb_id=? AND has_file=1 LIMIT 1",
                                    (int(tid),)).fetchone():
                        continue
                    if conn.execute("SELECT 1 FROM video_wishlist WHERE kind='movie' AND profile_id=? "
                                    "AND tmdb_id=? LIMIT 1", (pid, int(tid))).fetchone():
                        continue
                else:
                    sn, en = r.get("season_number"), r.get("episode_number")
                    if sn is None or en is None:
                        continue
                    if conn.execute(
                            "SELECT 1 FROM episodes e JOIN shows s ON s.id=e.show_id WHERE s.tmdb_id=? "
                            "AND e.season_number=? AND e.episode_number=? AND e.has_file=1 LIMIT 1",
                            (int(tid), int(sn), int(en))).fetchone():
                        continue
                    if conn.execute(
                            "SELECT 1 FROM video_wishlist WHERE kind='episode' AND profile_id=? "
                            "AND tmdb_id=? AND season_number=? AND episode_number=? LIMIT 1",
                            (pid, int(tid), int(sn), int(en))).fetchone():
                        continue
                out.append(r)
            return out
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("requests_without_a_wish failed")
            return []
        finally:
            conn.close()

    def approved_requests_awaiting_arrival(self) -> list:
        conn = self._get_connection()
        try:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM video_requests WHERE status='approved' AND available_at IS NULL")]
        except sqlite3.Error:
            logger.exception("approved_requests_awaiting_arrival failed")
            return []
        finally:
            conn.close()

    def mark_video_requests_available(self, ids) -> int:
        ids = [int(i) for i in ids or []]
        if not ids:
            return 0
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            pending_ids = [r[0] for r in conn.execute(
                f"SELECT id FROM video_requests WHERE available_at IS NULL AND id IN ({ph})",
                ids).fetchall()]
            if not pending_ids:
                return 0
            pph = ",".join("?" * len(pending_ids))
            cur = conn.execute(
                f"UPDATE video_requests SET available_at=datetime('now'), "
                f"modified_by=NULL, modified_by_name='System', modified_at=datetime('now') "
                f"WHERE available_at IS NULL AND id IN ({pph})", pending_ids)
            for rid in pending_ids:
                conn.execute(
                    "INSERT INTO video_request_events "
                    "(request_id, event_type, actor_id, actor_name, source, details) "
                    "VALUES (?, 'available', NULL, 'System', 'system', 'Arrived in library')",
                    (int(rid),))
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("mark_video_requests_available failed")
            return 0
        finally:
            conn.close()

    def record_video_request_event(self, request_ids, event_type: str, *,
                                   actor_id=None, actor_name=None,
                                   source="soulsync", details=None,
                                   touch_modified: bool = False) -> int:
        """Append a lifecycle event for one or more video requests (#2416)."""
        ids = [int(i) for i in (request_ids if isinstance(request_ids, (list, tuple, set)) else [request_ids]) if i]
        if not ids or not event_type:
            return 0
        name = str(actor_name).strip()[:120] if actor_name else None
        conn = self._get_connection()
        try:
            for rid in ids:
                conn.execute(
                    "INSERT INTO video_request_events "
                    "(request_id, event_type, actor_id, actor_name, source, details) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (rid, str(event_type), int(actor_id) if actor_id is not None else None,
                     name, str(source or "soulsync"), details))
            if touch_modified:
                ph = ",".join("?" * len(ids))
                conn.execute(
                    f"UPDATE video_requests SET modified_by=?, modified_by_name=?, "
                    f"modified_at=datetime('now') WHERE id IN ({ph})",
                    (int(actor_id) if actor_id is not None else None, name, *ids))
            conn.commit()
            return len(ids)
        except sqlite3.Error:
            logger.exception("record_video_request_event failed")
            return 0
        finally:
            conn.close()

    def update_video_requests_metadata(self, ids, *, quality_profile_id=None,
                                       monitor=None, target_library_id=None,
                                       target_library_name=None, follow=None) -> int:
        """Update resolved metadata fields (e.g. approver overrides) on requests (#2416)."""
        ids = [int(i) for i in ids or []]
        if not ids:
            return 0
        sets, args = [], []
        if quality_profile_id is not None:
            sets.append("quality_profile_id=?")
            args.append(int(quality_profile_id) if quality_profile_id else None)
        if monitor is not None:
            sets.append("monitor=?")
            args.append(str(monitor))
        if target_library_id is not None:
            sets.append("target_library_id=?")
            args.append(int(target_library_id) if target_library_id else None)
        if target_library_name is not None:
            sets.append("target_library_name=?")
            args.append(str(target_library_name).strip()[:120] or None)
        if follow is not None:
            sets.append("follow=?")
            args.append(int(bool(follow)))
        if not sets:
            return 0
        ph = ",".join("?" * len(ids))
        conn = self._get_connection()
        try:
            cur = conn.execute(
                f"UPDATE video_requests SET {', '.join(sets)} WHERE id IN ({ph})",
                (*args, *ids))
            conn.commit()
            return cur.rowcount
        except sqlite3.Error:
            logger.exception("update_video_requests_metadata failed")
            return 0
        finally:
            conn.close()

    def annotate_request_enrichment(self, rows, *, profiles_by_id: dict | None = None) -> None:
        """Stamp video request rows with full UX metadata + history (#2416):
        user avatars, approver/modifier names & timestamps, quality profile
        name, resolved target library, request source (SoulSync / Seerr),
        requested seasons list, and chronological event history."""
        if not rows:
            return
        profiles = profiles_by_id or {}

        def _prof(pid):
            if pid is None:
                return None
            try:
                return profiles.get(int(pid))
            except (TypeError, ValueError):
                return None

        # 1. Quality profiles map + kind defaults
        qp_by_id: dict[int, dict] = {}
        try:
            # named_quality_profiles: the call named a method that never
            # existed, the error was swallowed, and every request said
            # Default, its own profile included (#2467)
            for qp in self.named_quality_profiles() or []:
                if qp.get("id") is not None:
                    qp_by_id[int(qp["id"])] = qp
        except Exception as exc:  # noqa: BLE001
            logger.debug("video requests: named_quality_profiles failed: %s", exc)

        kind_default_qp: dict[str, dict | None] = {}
        try:
            from core.video.quality_profile import kind_default_id
            for k in ("movie", "show"):
                did = kind_default_id(self, k)
                kind_default_qp[k] = qp_by_id.get(int(did)) if did else None
        except Exception as exc:  # noqa: BLE001
            logger.debug("video requests: kind_default_id lookup failed: %s", exc)

        # 2. Batch DB reads: seerr_request_links, video_request_events, libraries, downloads
        rids = [int(r["id"]) for r in rows if r.get("id") is not None]
        seerr_by_rid: dict[int, dict] = {}
        events_by_rid: dict[int, list] = {}
        downloads_by_key: dict[tuple, list] = {}
        lib_by_id: dict[int, dict] = {}
        try:
            from core.video import libraries as vlibs
            for lib in vlibs.list_libraries(self) or []:
                if lib.get("id") is not None:
                    lib_by_id[int(lib["id"])] = lib
        except Exception:  # noqa: BLE001
            vlibs = None

        conn = self._get_connection()
        try:
            if rids:
                ph = ",".join("?" * len(rids))
                try:
                    for sr in conn.execute(
                        f"SELECT soulsync_request_id, seerr_request_id, seasons, all_seasons, "
                        f"is4k, requester, outcome, created_at FROM seerr_request_links "
                        f"WHERE soulsync_request_id IN ({ph})", rids
                    ).fetchall():
                        sr_d = dict(sr)
                        if sr_d.get("soulsync_request_id") is not None:
                            seerr_by_rid[int(sr_d["soulsync_request_id"])] = sr_d
                except sqlite3.Error:
                    pass
                try:
                    for ev in conn.execute(
                        f"SELECT id, request_id, event_type, actor_id, actor_name, source, "
                        f"details, created_at FROM video_request_events "
                        f"WHERE request_id IN ({ph}) ORDER BY created_at ASC, id ASC", rids
                    ).fetchall():
                        ev_d = dict(ev)
                        events_by_rid.setdefault(int(ev_d["request_id"]), []).append(ev_d)
                except sqlite3.Error:
                    pass

            # Active + completed downloads by (movie|show, tmdb_id) for download_started milestone
            tmdb_ids = sorted({int(r["tmdb_id"]) for r in rows
                               if r.get("tmdb_id") and r.get("kind") in ("movie", "show", "episode")})
            if tmdb_ids:
                tph = ",".join("?" * len(tmdb_ids))
                for tbl, ts_col in (("video_downloads", "added_at"), ("video_download_history", "started_at")):
                    try:
                        cols = {c[1] for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
                        if not cols:
                            continue
                        time_col = ts_col if ts_col in cols else ("created_at" if "created_at" in cols else "completed_at" if "completed_at" in cols else None)
                        if not time_col or "media_id" not in cols or "kind" not in cols:
                            continue
                        title_col = "release_title" if "release_title" in cols else ("title" if "title" in cols else "NULL")
                        for dl in conn.execute(
                            f"SELECT kind, media_id, {title_col} AS rel, {time_col} AS ts "
                            f"FROM {tbl} WHERE CAST(media_id AS INTEGER) IN ({tph}) "
                            f"AND {time_col} IS NOT NULL ORDER BY {time_col} ASC",
                            tmdb_ids
                        ).fetchall():
                            dk = "movie" if str(dl["kind"] or "") == "movie" else "show"
                            try:
                                tid = int(dl["media_id"])
                            except (TypeError, ValueError):
                                continue
                            downloads_by_key.setdefault((dk, tid), []).append(
                                {"release": dl["rel"], "at": dl["ts"]}
                            )
                    except sqlite3.Error:
                        pass
        finally:
            conn.close()

        # 3. Enrich each row
        for r in rows:
            rid = int(r["id"]) if r.get("id") is not None else None
            kind = str(r.get("kind") or "movie")
            seerr = seerr_by_rid.get(rid) if rid is not None else None

            # Source
            src = str(r.get("source") or "").strip().lower()
            if seerr:
                src = "seerr"
            elif not src:
                src = "soulsync"
            r["source"] = src
            r["source_label"] = "Seerr" if src == "seerr" else "SoulSync"

            # Requested seasons (int list when specific seasons asked, else None)
            seasons_list = None
            raw_seasons = r.get("requested_seasons") or (seerr.get("seasons") if seerr else None)
            if isinstance(raw_seasons, list):
                seasons_list = sorted({int(s) for s in raw_seasons if str(s).isdigit()}) or None
            elif isinstance(raw_seasons, str) and raw_seasons.strip():
                try:
                    parsed = json.loads(raw_seasons)
                    if isinstance(parsed, list):
                        seasons_list = sorted({int(s) for s in parsed if int(s) >= 0}) or None
                except (ValueError, TypeError):
                    pass
            r["requested_seasons"] = seasons_list

            # Requester profile & avatar
            req_p = _prof(r.get("profile_id"))
            if not r.get("requester_name") and req_p:
                r["requester_name"] = req_p.get("name")
            r["requester_avatar_url"] = (req_p or {}).get("avatar_url")
            r["requester_avatar_color"] = (req_p or {}).get("avatar_color") or "#6366f1"

            # Approver / Decliner
            res_p = _prof(r.get("resolved_by"))
            approved_name = r.get("approved_by_name") or (res_p.get("name") if res_p else None)
            if not approved_name and r.get("resolved_by") is not None:
                approved_name = "Admin" if int(r["resolved_by"]) == 1 else f"User #{r['resolved_by']}"
            r["approved_by_name"] = approved_name
            r["approved_by_avatar_url"] = (res_p or {}).get("avatar_url")
            r["approved_by_avatar_color"] = (res_p or {}).get("avatar_color") or "#6366f1"

            # Last modified
            mod_at = r.get("modified_at") or r.get("available_at") or r.get("resolved_at")
            mod_p = _prof(r.get("modified_by"))
            mod_name = r.get("modified_by_name")
            if not mod_name and mod_at:
                if r.get("available_at") and mod_at == r.get("available_at"):
                    mod_name = "System"
                else:
                    mod_name = (mod_p.get("name") if mod_p else None) or approved_name
            r["last_modified_at"] = mod_at
            r["last_modified_by_name"] = mod_name
            r["last_modified_by_avatar_url"] = (mod_p or {}).get("avatar_url") if mod_name != "System" else None
            r["last_modified_by_avatar_color"] = ((mod_p or {}).get("avatar_color") or "#6366f1") if mod_name != "System" else None

            # Quality profile name
            qp_id = r.get("quality_profile_id")
            qp_obj = qp_by_id.get(int(qp_id)) if qp_id else None
            if qp_obj:
                r["quality_profile_name"] = qp_obj.get("name") or "Default"
            elif kind == "youtube":
                r["quality_profile_name"] = None
            else:
                # #2467: no profile of its own, so the one it really gets: the
                # title's, then its library's default, then the kind's
                inherited = None
                if not (r.get("available_at") or r.get("state") == "available"):
                    inherited = qp_by_id.get(int(self._inherited_quality_id(kind, r) or 0))
                def_qp = inherited or kind_default_qp.get("movie" if kind == "movie" else "show")
                r["quality_profile_name"] = (def_qp.get("name") if def_qp else None) or "Default"

            # Target library
            lib_name = r.get("target_library_name")
            lib_id = r.get("target_library_id")
            if not lib_name and lib_id and int(lib_id) in lib_by_id:
                lib_name = lib_by_id[int(lib_id)].get("name")
            if not lib_name:
                if kind == "youtube":
                    lib_name = "YouTube"
                elif vlibs is not None:
                    try:
                        # Read profile's target library ('main' | '4k') from its normalized blob
                        prof_lib = None
                        if qp_obj:
                            blob = qp_obj.get("profile")
                            if isinstance(blob, str):
                                try:
                                    blob = json.loads(blob)
                                except (ValueError, TypeError):
                                    blob = None
                            if isinstance(blob, dict) and str(blob.get("library") or "").lower() == "4k":
                                prof_lib = "4k"
                            elif str(qp_obj.get("library") or "").lower() == "4k":
                                prof_lib = "4k"
                        chosen = vlibs.choose(
                            self, "movie" if kind == "movie" else "show",
                            tmdb_id=r.get("tmdb_id"),
                            explicit_id=lib_id,
                            profile_library=prof_lib,
                            title=r.get("title"),
                        )
                        if chosen:
                            lib_id = chosen.get("id")
                            lib_name = chosen.get("name")
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("video requests: target library resolution failed: %s", exc)
                if not lib_name:
                    lib_name = "Movies" if kind == "movie" else "TV Shows"
            r["target_library_id"] = lib_id
            r["target_library_name"] = lib_name

            # Chronological event history (recorded + synthesized for legacy rows)
            raw_events = list(events_by_rid.get(rid, [])) if rid is not None else []
            have_types = {e["event_type"] for e in raw_events}
            if "submitted" not in have_types and r.get("created_at"):
                raw_events.append({
                    "event_type": "submitted",
                    "actor_id": r.get("profile_id"),
                    "actor_name": r.get("requester_name"),
                    "source": src,
                    "details": r.get("note"),
                    "created_at": r.get("created_at"),
                })
            if r.get("status") == "approved" and "approved" not in have_types and r.get("resolved_at"):
                raw_events.append({
                    "event_type": "approved",
                    "actor_id": r.get("resolved_by"),
                    "actor_name": approved_name,
                    "source": "soulsync",
                    "details": r.get("admin_response"),
                    "created_at": r.get("resolved_at"),
                })
            if r.get("status") == "denied" and "declined" not in have_types and r.get("resolved_at"):
                raw_events.append({
                    "event_type": "declined",
                    "actor_id": r.get("resolved_by"),
                    "actor_name": approved_name,
                    "source": "soulsync",
                    "details": r.get("admin_response"),
                    "created_at": r.get("resolved_at"),
                })
            if r.get("status") == "approved" and "download_started" not in have_types and r.get("tmdb_id"):
                dk = "movie" if kind == "movie" else "show"
                dls = downloads_by_key.get((dk, int(r["tmdb_id"]))) or []
                ref_ts = str(r.get("resolved_at") or r.get("created_at") or "")
                matching_dl = next((d for d in dls if str(d.get("at") or "") >= ref_ts), None) or (dls[0] if dls else None)
                if matching_dl and matching_dl.get("at"):
                    raw_events.append({
                        "event_type": "download_started",
                        "actor_id": None,
                        "actor_name": "System",
                        "source": "system",
                        "details": matching_dl.get("release"),
                        "created_at": matching_dl.get("at"),
                    })
            if r.get("available_at") and "available" not in have_types:
                raw_events.append({
                    "event_type": "available",
                    "actor_id": None,
                    "actor_name": "System",
                    "source": "system",
                    "details": f"Available in {lib_name}" if lib_name else "Arrived in library",
                    "created_at": r.get("available_at"),
                })

            _order_rank = {"submitted": 0, "approved": 1, "declined": 1, "modified": 2, "download_started": 3, "available": 4}
            raw_events.sort(key=lambda e: (str(e.get("created_at") or ""), _order_rank.get(e.get("event_type"), 5)))
            enriched_events = []
            for e in raw_events:
                ap = _prof(e.get("actor_id"))
                enriched_events.append({
                    "event_type": e.get("event_type"),
                    "actor_id": e.get("actor_id"),
                    "actor_name": e.get("actor_name") or (ap.get("name") if ap else None),
                    "actor_avatar_url": (ap or {}).get("avatar_url"),
                    "actor_avatar_color": (ap or {}).get("avatar_color") or ("#6366f1" if e.get("actor_id") else None),
                    "source": e.get("source"),
                    "details": e.get("details"),
                    "created_at": e.get("created_at"),
                })
            r["history"] = enriched_events

    def count_video_requests_since(self, profile_id, days, kinds=None) -> int | None:
        """how many requests a profile filed in the last ``days`` days (any
        status: a declined ask still spent the quota). counted from the
        request log, so withdrawing a request or clearing it from the history
        doesn't hand the ask back. ``kinds`` narrows it to those request
        kinds (one limit's asks); a logged ask whose kind isn't known (from
        before v75, its request gone) counts toward every limit. None when
        the count can't be read: the caller treats that as no asks left."""
        conn = self._get_connection()
        try:
            sql = ("SELECT COUNT(*) FROM video_request_log WHERE profile_id=? "
                   "AND created_at >= datetime('now', ?)")
            args = [int(profile_id), f"-{int(days)} days"]
            if kinds is not None:
                kinds = [str(k) for k in kinds]
                marks = ",".join("?" * len(kinds))
                sql += (" AND (kind IS NULL OR kind IN (%s))" % marks) if kinds else " AND kind IS NULL"
                args += kinds
            return int(conn.execute(sql, args).fetchone()[0])
        except (sqlite3.Error, TypeError, ValueError):
            logger.warning("video request count failed for profile %s", profile_id, exc_info=True)
            return None
        finally:
            conn.close()

    def video_requests_pending_count(self, profile_id=None) -> int:
        conn = self._get_connection()
        try:
            if profile_id is None:
                return conn.execute(
                    "SELECT COUNT(*) FROM video_requests WHERE status='pending'").fetchone()[0]
            return conn.execute(
                "SELECT COUNT(*) FROM video_requests WHERE status='pending' AND profile_id=?",
                (int(profile_id),)).fetchone()[0]
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def video_requests_active_count(self, profile_id=None) -> int:
        """approved and not here yet: the "on the way" rows (#2593)"""
        sql = "SELECT COUNT(*) FROM video_requests WHERE status='approved' AND available_at IS NULL"
        args = ()
        if profile_id is not None:
            sql += " AND profile_id=?"
            args = (int(profile_id),)
        conn = self._get_connection()
        try:
            return conn.execute(sql, args).fetchone()[0]
        except sqlite3.Error:
            return 0
        finally:
            conn.close()

    def wishlist_owned_media_resolutions(self) -> dict:
        """Owned-file resolutions for wishlist rows whose media is in the library —
        {'movie:<tmdb>': 'res,res', 'ep:<tmdb>:<s>:<e>': 'res'}. Feeds the wishlist
        page's upgrade-watch badges (owned + still wishlisted = chasing better)."""
        conn = self._get_connection()
        out: dict = {}
        try:
            for r in conn.execute(
                    "SELECT w.tmdb_id, GROUP_CONCAT(f.resolution) AS res FROM video_wishlist w "
                    "JOIN movies m ON m.tmdb_id=w.tmdb_id AND m.has_file=1 "
                    "JOIN media_files f ON f.movie_id=m.id "
                    "WHERE w.kind='movie' GROUP BY w.tmdb_id"):
                out["movie:%s" % r["tmdb_id"]] = r["res"]
            for r in conn.execute(
                    "SELECT w.tmdb_id AS t, w.season_number AS sn, w.episode_number AS en, "
                    "GROUP_CONCAT(f.resolution) AS res FROM video_wishlist w "
                    "JOIN shows s ON s.tmdb_id=w.tmdb_id "
                    "JOIN episodes e ON e.show_id=s.id AND e.season_number=w.season_number "
                    "  AND e.episode_number=w.episode_number AND e.has_file=1 "
                    "JOIN media_files f ON f.episode_id=e.id "
                    "WHERE w.kind='episode' GROUP BY w.tmdb_id, w.season_number, w.episode_number"):
                out["ep:%s:%s:%s" % (r["t"], r["sn"], r["en"])] = r["res"]
            return out
        except sqlite3.Error:
            logger.exception("wishlist_owned_media_resolutions failed")
            return out
        finally:
            conn.close()

    def wishlist_keys_for_shows(self, show_tmdb_ids, profile_id: int = 1) -> dict:
        """{show_tmdb_id: set('S_E')} of episodes already wishlisted — lets the
        calendar's 'add missing' button skip what's already queued."""
        out: dict = {}
        ids = [int(x) for x in (show_tmdb_ids or []) if x]
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT tmdb_id, season_number, episode_number FROM video_wishlist "
                        f"WHERE profile_id=? AND kind='episode' AND tmdb_id IN ({ph})", [int(profile_id)] + chunk):
                    out.setdefault(r["tmdb_id"], set()).add("%s_%s" % (r["season_number"], r["episode_number"]))
            return out
        finally:
            conn.close()

    def wishlist_art_backfill_targets(self) -> list:
        """Distinct (show_tmdb_id, season) with episode rows missing a still OR a
        season poster — one tmdb_season fetch per group fills both (cheap backfill
        for rows added before art-capture existed)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT DISTINCT tmdb_id, season_number FROM video_wishlist "
                "WHERE kind='episode' AND tmdb_id IS NOT NULL AND season_number IS NOT NULL "
                "AND ((still_url IS NULL OR still_url='') OR "
                "     (season_poster_url IS NULL OR season_poster_url='') OR "
                "     (episode_overview IS NULL OR episode_overview='') OR "
                # a request from the app landed with numbers only (title too)
                "     (episode_title IS NULL OR episode_title='') OR "
                "     (air_date IS NULL OR air_date=''))").fetchall()
            return [{"tmdb_id": r["tmdb_id"], "season_number": r["season_number"]} for r in rows]
        finally:
            conn.close()

    def wishlist_movies_missing_art(self, limit: int = 40) -> list:
        """Movie wishlist rows with no poster yet — added while upcoming, before TMDB had art.
        Bounded; the movie art-backfill re-fetches these so they stop rendering art-less."""
        conn = self._get_connection()
        try:
            return [{"tmdb_id": r["tmdb_id"], "title": r["title"]} for r in conn.execute(
                "SELECT tmdb_id, title FROM video_wishlist "
                "WHERE kind='movie' AND tmdb_id IS NOT NULL "
                "AND (poster_url IS NULL OR TRIM(poster_url)='') "
                "ORDER BY id DESC LIMIT ?", (int(limit),))]
        except sqlite3.Error:
            logger.exception("wishlist_movies_missing_art failed")
            return []
        finally:
            conn.close()

    def set_wishlist_movie_art(self, tmdb_id, poster_url=None, year=None) -> bool:
        """Fill a wishlist movie's poster / year once TMDB has them. Only fills blanks
        (COALESCE keeps any art already there), so it never clobbers. Returns True if updated."""
        if not poster_url and not year:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET poster_url=COALESCE(poster_url, ?), year=COALESCE(year, ?) "
                "WHERE kind='movie' AND tmdb_id=?",
                (poster_url or None, year or None, int(tmdb_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_wishlist_movie_art failed (%s)", tmdb_id)
            return False
        finally:
            conn.close()

    def set_wishlist_still(self, show_tmdb_id, season_number, episode_number, still_url) -> bool:
        """Fill a single episode's still (only if it doesn't already have one)."""
        if not still_url:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET still_url=? WHERE kind='episode' AND tmdb_id=? "
                "AND season_number=? AND episode_number=? AND (still_url IS NULL OR still_url='')",
                (still_url, int(show_tmdb_id), int(season_number), int(episode_number)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def set_wishlist_episode_details(self, show_tmdb_id, season_number, episode_number,
                                     title=None, air_date=None) -> bool:
        """Fill a single episode's title / air date where they are blank."""
        if not title and not air_date:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET "
                "episode_title=CASE WHEN episode_title IS NULL OR episode_title='' THEN ? ELSE episode_title END, "
                "air_date=CASE WHEN air_date IS NULL OR air_date='' THEN ? ELSE air_date END "
                "WHERE kind='episode' AND tmdb_id=? AND season_number=? AND episode_number=? "
                "AND ((episode_title IS NULL OR episode_title='') OR (air_date IS NULL OR air_date=''))",
                (title or None, air_date or None, int(show_tmdb_id), int(season_number), int(episode_number)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def wishlist_shows_missing_poster(self, limit: int = 40) -> list:
        """Shows whose wished episodes carry no show poster (an app request sent
        none). Bounded, like the movie art backfill."""
        conn = self._get_connection()
        try:
            return [r["tmdb_id"] for r in conn.execute(
                "SELECT DISTINCT tmdb_id FROM video_wishlist WHERE kind='episode' AND tmdb_id IS NOT NULL "
                "AND (poster_url IS NULL OR TRIM(poster_url)='') LIMIT ?", (int(limit),))]
        except sqlite3.Error:
            logger.exception("wishlist_shows_missing_poster failed")
            return []
        finally:
            conn.close()

    def set_wishlist_show_poster(self, show_tmdb_id, poster_url) -> int:
        """Fill the show poster on every wished episode of it that has none."""
        if not poster_url:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET poster_url=? WHERE kind='episode' AND tmdb_id=? "
                "AND (poster_url IS NULL OR TRIM(poster_url)='')", (poster_url, int(show_tmdb_id)))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def set_wishlist_episode_overview(self, show_tmdb_id, season_number, episode_number, overview) -> bool:
        """Fill a single episode's synopsis (only if it doesn't already have one)."""
        if not overview:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET episode_overview=? WHERE kind='episode' AND tmdb_id=? "
                "AND season_number=? AND episode_number=? AND (episode_overview IS NULL OR episode_overview='')",
                (overview, int(show_tmdb_id), int(season_number), int(episode_number)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def set_wishlist_season_poster(self, show_tmdb_id, season_number, poster_url) -> int:
        """Fill the season poster on every episode row of a season that lacks one."""
        if not poster_url:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET season_poster_url=? WHERE kind='episode' AND tmdb_id=? "
                "AND season_number=? AND (season_poster_url IS NULL OR season_poster_url='')",
                (poster_url, int(show_tmdb_id), int(season_number)))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def wishlist_profiles_for_media(self, kind: str, tmdb_id, season_number=None,
                                      episode_number=None, video_library_id=ANY_LIBRARY) -> list:
        """Distinct profile_ids with this media wishlisted — lets the failure
        path re-add to the right profiles instead of defaulting to admin."""
        where = "kind=? AND tmdb_id=?"
        args: list = [str(kind), int(tmdb_id)]
        if season_number is not None:
            where += " AND season_number=?"
            args.append(int(season_number))
            if episode_number is not None:
                where += " AND episode_number=?"
                args.append(int(episode_number))
        vsql, vargs = _vlib_clause(video_library_id)
        where += vsql
        args += vargs
        conn = self._get_connection()
        try:
            return [int(r["profile_id"]) for r in conn.execute(
                f"SELECT DISTINCT profile_id FROM video_wishlist WHERE {where}", args)]
        finally:
            conn.close()

    def wishlist_state(self, *, movie_ids=None, show_tmdb_id=None, profile_id: int = 1) -> dict:
        """Hydration: which of ``movie_ids`` are wishlisted, and which episode
        keys ('S_E') of ``show_tmdb_id`` are. Returns {movies:set, episodes:set}."""
        out = {"movies": set(), "episodes": set()}
        conn = self._get_connection()
        try:
            ids = [int(x) for x in (movie_ids or []) if x]
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT tmdb_id FROM video_wishlist WHERE profile_id=? AND kind='movie' AND tmdb_id IN ({ph})",
                        [int(profile_id)] + chunk):
                    out["movies"].add(r["tmdb_id"])
            if show_tmdb_id:
                for r in conn.execute(
                        "SELECT season_number, episode_number FROM video_wishlist "
                        "WHERE profile_id=? AND kind='episode' AND tmdb_id=?", (int(profile_id), int(show_tmdb_id),)):
                    out["episodes"].add("%s_%s" % (r["season_number"], r["episode_number"]))
            return out
        finally:
            conn.close()

    def movie_get_state(self, tmdb_id: int, profile_id: int = 1) -> dict:
        """Where one movie stands for the Get panel (#2720): the profile's
        wish ({status, attempts}) and the newest download of it ({id, status,
        progress, error, quality_label, release_title}), whichever id space
        the download was started in (a tmdb grab, or a library re-grab)."""
        out: dict = {"wish": None, "download": None}
        tmdb_id = int(tmdb_id)
        conn = self._get_connection()
        try:
            w = conn.execute(
                "SELECT status, search_attempts FROM video_wishlist "
                "WHERE profile_id=? AND kind='movie' AND tmdb_id=? ORDER BY id DESC LIMIT 1",
                (int(profile_id), tmdb_id)).fetchone()
            if w:
                out["wish"] = {"status": w["status"], "attempts": int(w["search_attempts"] or 0)}
            d = conn.execute(
                "SELECT id, status, progress, error, quality_label, release_title, updated_at "
                "FROM video_downloads WHERE kind='movie' AND ("
                "(COALESCE(media_source, 'tmdb')='tmdb' AND media_id=?) OR "
                "(media_source='library' AND media_id IN "
                "(SELECT CAST(id AS TEXT) FROM movies WHERE tmdb_id=?))) "
                "ORDER BY id DESC LIMIT 1", (str(tmdb_id), tmdb_id)).fetchone()
            if d:
                out["download"] = {k: d[k] for k in d.keys()}
            return out
        finally:
            conn.close()

    # ── YouTube channels (bridged onto the watchlist/wishlist tables) ─────────
    # A followed CHANNEL is a video_watchlist row (kind='channel', source='youtube',
    # source_id=channel id). Its wished VIDEOS are video_wishlist rows
    # (kind='video', source_id=video id, parent_source_id=channel id). tmdb_id on
    # both carries the channel's surrogate so existing dedup/grouping just works.
    def add_channel_to_watchlist(self, channel: dict, profile_id: int = 1) -> bool:
        """Follow a YouTube channel. ``channel`` = {youtube_id, title, avatar_url?}.
        Idempotent upsert on the channel surrogate. Returns True on success."""
        cid = (channel or {}).get("youtube_id")
        title = (channel or {}).get("title")
        if not cid or not title:
            return False
        conn = self._get_connection()
        try:
            was = conn.execute(
                "SELECT state FROM video_watchlist WHERE profile_id=? AND kind='channel' AND source_id=?",
                (int(profile_id), cid,)).fetchone()
            conn.execute(
                """INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, poster_url, source, source_id, state)
                   VALUES (?, 'channel', ?, ?, ?, 'youtube', ?, 'follow')
                   ON CONFLICT(profile_id, kind, tmdb_id) DO UPDATE SET
                       state='follow', title=excluded.title,
                       poster_url=COALESCE(excluded.poster_url, video_watchlist.poster_url),
                       source='youtube', source_id=excluded.source_id""",
                (int(profile_id), youtube_surrogate_id(cid), title, channel.get("avatar_url"), cid))
            conn.commit()
            if not (was and was["state"] == "follow"):
                _publish_video_event("video_watchlist_added",
                                     {"kind": "channel", "title": title,
                                      **_event_picture(channel.get("avatar_url"))}, owner=profile_id)
            return True
        except Exception:
            logger.exception("add_channel_to_watchlist failed (%s)", cid)
            return False
        finally:
            conn.close()

    def remove_channel_from_watchlist(self, youtube_id: str, profile_id: int = 1) -> bool:
        """Un-follow a channel (hard delete — channels have no airing-default to
        guard against, so no tombstone). Its already-wished videos are left alone."""
        if not youtube_id:
            return False
        conn = self._get_connection()
        try:
            was = conn.execute(
                "SELECT title FROM video_watchlist WHERE profile_id=? AND kind='channel' AND source_id=? AND state='follow'",
                (int(profile_id), youtube_id,)).fetchone()
            cur = conn.execute("DELETE FROM video_watchlist WHERE profile_id=? AND kind='channel' AND source_id=?",
                               (int(profile_id), youtube_id,))
            conn.commit()
            if was and cur.rowcount:
                _publish_video_event("video_watchlist_removed",
                                     {"kind": "channel", "title": was["title"] or ""}, owner=profile_id)
            return True
        finally:
            conn.close()

    def get_watchlist_lookback(self, kind: str, tmdb_id, profile_id: int = 1) -> dict | None:
        """A followed person/studio's back-catalog window: {tmdb_id, title, date_added,
        lookback_years} (0/NULL = forward-only, N = years, -1 = everything). None if not
        followed. Shared by the person + studio settings modals."""
        if kind not in ("person", "studio"):
            return None
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT tmdb_id, title, date_added, lookback_years FROM video_watchlist "
                             "WHERE profile_id=? AND kind=? AND tmdb_id=? AND state='follow'",
                             (int(profile_id), kind, int(tmdb_id))).fetchone()
            if not r:
                return None
            d = dict(r)
            d["lookback_years"] = int(d["lookback_years"]) if d["lookback_years"] is not None else 0
            return d
        except (sqlite3.Error, TypeError, ValueError):
            logger.exception("get_watchlist_lookback failed (%s %s)", kind, tmdb_id)
            return None
        finally:
            conn.close()

    def set_watchlist_lookback(self, kind: str, tmdb_id, lookback_years, profile_id: int = 1) -> bool:
        """Set a followed person/studio's back-catalog window (0=forward-only, N=years,
        -1=everything). Returns True if a followed row was updated."""
        if kind not in ("person", "studio"):
            return False
        try:
            lb = int(lookback_years)
        except (TypeError, ValueError):
            return False
        lb = max(-1, min(100, lb))
        conn = self._get_connection()
        try:
            cur = conn.execute("UPDATE video_watchlist SET lookback_years=? "
                               "WHERE profile_id=? AND kind=? AND tmdb_id=? AND state='follow'",
                               (lb, int(profile_id), kind, int(tmdb_id)))
            conn.commit()
            return cur.rowcount > 0
        except sqlite3.Error:
            logger.exception("set_watchlist_lookback failed (%s %s)", kind, tmdb_id)
            return False
        finally:
            conn.close()

    # kind-specific delegates (keep the existing person call sites + a studio pair).
    def get_person_lookback(self, tmdb_id, profile_id: int = 1) -> dict | None:
        return self.get_watchlist_lookback("person", tmdb_id, profile_id=profile_id)

    def set_person_lookback(self, tmdb_id, lookback_years, profile_id: int = 1) -> bool:
        return self.set_watchlist_lookback("person", tmdb_id, lookback_years, profile_id=profile_id)

    def get_studio_lookback(self, tmdb_id, profile_id: int = 1) -> dict | None:
        return self.get_watchlist_lookback("studio", tmdb_id, profile_id=profile_id)

    def set_studio_lookback(self, tmdb_id, lookback_years, profile_id: int = 1) -> bool:
        return self.set_watchlist_lookback("studio", tmdb_id, lookback_years, profile_id=profile_id)

    def list_watchlist_channels(self, profile_id: int = 1) -> list[dict]:
        """Followed channels (newest first): ``video_count`` is the REMEMBERED catalog
        size (from the cache, fills in as the channel is enriched/opened), plus how
        many of its videos are wished."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT w.title, w.poster_url, w.source_id, w.date_added, "
                "(SELECT COUNT(*) FROM youtube_channel_videos cv WHERE cv.channel_id = w.source_id) AS video_count, "
                "(SELECT COUNT(*) FROM video_wishlist v WHERE v.profile_id=w.profile_id AND v.kind='video' "
                " AND v.parent_source_id = w.source_id) AS wished_count "
                "FROM video_watchlist w WHERE w.profile_id=? AND w.kind='channel' AND w.state='follow' "
                "ORDER BY w.date_added DESC, w.id DESC", (int(profile_id),)).fetchall()
            return [{"kind": "channel", "youtube_id": r["source_id"], "title": r["title"],
                     "poster_url": r["poster_url"], "video_count": r["video_count"],
                     "wished_count": r["wished_count"], "date_added": r["date_added"]} for r in rows]
        finally:
            conn.close()

    def query_channel_library(self, *, search=None, letter=None, sort="title",
                              page=1, limit=75, profile_id: int = 1) -> dict:
        """One page of the Library's Channels tab: FOLLOWED channels ∪ channels
        you HAVE DOWNLOADS FROM (a library shows what you own — a one-off grab
        from an unfollowed channel still belongs here). Same paged shape as
        query_library. ``owned_count`` = completed downloads in the permanent
        history; ``video_count`` = remembered catalog size; unfollowed channels
        fill title/avatar from the channel-meta cache. The follow side is
        per-profile (the download-history side is shared — a grab lands on
        disk for everyone)."""
        try:
            page = max(1, int(page or 1))
            limit = max(1, min(500, int(limit or 75)))
        except (TypeError, ValueError):
            page, limit = 1, 75
        base = (
            "WITH chans AS ("
            "  SELECT w.source_id AS cid, w.title AS wl_title, w.poster_url AS wl_poster, "
            "         1 AS followed, w.date_added AS added "
            "  FROM video_watchlist w WHERE w.kind='channel' AND w.state='follow' "
            "    AND w.profile_id=? "
            "  UNION ALL "
            # ownership = ON DISK (pruned excluded): an unfollowed channel whose
            # every download was deleted/ghost-cleaned leaves the library tab.
            "  SELECT h.channel_id, NULL, NULL, 0, MAX(h.completed_at) "
            "  FROM video_download_history h "
            "  WHERE h.source='youtube' AND h.outcome='completed' AND h.channel_id IS NOT NULL "
            "    AND h.pruned_at IS NULL "
            "    AND h.channel_id NOT IN (SELECT source_id FROM video_watchlist "
            "                             WHERE kind='channel' AND state='follow' AND profile_id=?) "
            "  GROUP BY h.channel_id"
            "), named AS ("
            "  SELECT c.cid, COALESCE(c.wl_title, m.title, c.cid) AS title, "
            "         COALESCE(c.wl_poster, m.avatar_url) AS poster_url, "
            "         c.followed, c.added "
            "  FROM chans c LEFT JOIN youtube_channel_meta m ON m.channel_id = c.cid"
            ") ")
        where, params = [], []
        if search:
            where.append("title LIKE ? COLLATE NOCASE")
            params.append("%" + str(search) + "%")
        if letter and letter != "all":
            if letter == "#":
                where.append("substr(UPPER(title), 1, 1) NOT BETWEEN 'A' AND 'Z'")
            else:
                where.append("title LIKE ? COLLATE NOCASE")
                params.append(str(letter) + "%")
        w = (" WHERE " + " AND ".join(where)) if where else ""
        order = "added DESC" if sort == "added" else "title COLLATE NOCASE"
        conn = self._get_connection()
        try:
            pid = int(profile_id)
            total = conn.execute(base + f"SELECT COUNT(*) FROM named{w}",
                                 (pid, pid) + tuple(params)).fetchone()[0]
            rows = conn.execute(
                base + "SELECT cid, title, poster_url, followed, "
                "(SELECT COUNT(*) FROM youtube_channel_videos cv "
                "  WHERE cv.channel_id = named.cid) AS video_count, "
                "(SELECT COUNT(DISTINCT h.media_id) FROM video_download_history h "
                "  WHERE h.source='youtube' AND h.outcome='completed' "
                "  AND h.pruned_at IS NULL "
                "  AND h.channel_id = named.cid) AS owned_count "
                f"FROM named{w} ORDER BY {order} LIMIT ? OFFSET ?",
                (pid, pid, *params, limit, (page - 1) * limit)).fetchall()
            pages = max(1, (total + limit - 1) // limit)
            return {"items": [{"kind": "channel", "id": r["cid"],
                               "title": r["title"], "poster_url": r["poster_url"],
                               "followed": bool(r["followed"]),
                               "video_count": r["video_count"],
                               "owned_count": r["owned_count"]} for r in rows],
                    "pagination": {"page": page, "total_pages": pages, "total_count": total,
                                   "has_prev": page > 1, "has_next": page < pages}}
        finally:
            conn.close()

    def channel_watch_state(self, youtube_ids, profile_id: int = 1) -> dict:
        """{youtube_id: True} for followed channels — hydrates the Follow button."""
        out: dict = {}
        ids = [str(x) for x in (youtube_ids or []) if x]
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT source_id FROM video_watchlist WHERE profile_id=? AND kind='channel' "
                        f"AND state='follow' AND source_id IN ({ph})", [int(profile_id)] + chunk):
                    out[r["source_id"]] = True
            return out
        finally:
            conn.close()

    # A followed PLAYLIST mirrors a channel: a video_watchlist row (kind='playlist',
    # source='youtube', source_id=PL id). Same surrogate scheme so dedup just works.
    def add_playlist_to_watchlist(self, playlist: dict, profile_id: int = 1) -> bool:
        """Follow a YouTube playlist. ``playlist`` = {playlist_id, title, thumbnail_url?}."""
        pid = (playlist or {}).get("playlist_id")
        title = (playlist or {}).get("title")
        if not pid or not title:
            return False
        conn = self._get_connection()
        try:
            was = conn.execute(
                "SELECT state FROM video_watchlist WHERE profile_id=? AND kind='playlist' AND source_id=?",
                (int(profile_id), pid,)).fetchone()
            conn.execute(
                """INSERT INTO video_watchlist (profile_id, kind, tmdb_id, title, poster_url, source, source_id, state)
                   VALUES (?, 'playlist', ?, ?, ?, 'youtube', ?, 'follow')
                   ON CONFLICT(profile_id, kind, tmdb_id) DO UPDATE SET
                       state='follow', title=excluded.title,
                       poster_url=COALESCE(excluded.poster_url, video_watchlist.poster_url),
                       source='youtube', source_id=excluded.source_id""",
                (int(profile_id), youtube_surrogate_id(pid), title, (playlist or {}).get("thumbnail_url"), pid))
            conn.commit()
            if not (was and was["state"] == "follow"):
                _publish_video_event("video_watchlist_added",
                                     {"kind": "playlist", "title": title,
                                      **_event_picture((playlist or {}).get("thumbnail_url"))}, owner=profile_id)
            return True
        except Exception:
            logger.exception("add_playlist_to_watchlist failed (%s)", pid)
            return False
        finally:
            conn.close()

    def remove_playlist_from_watchlist(self, playlist_id: str, profile_id: int = 1) -> bool:
        if not playlist_id:
            return False
        conn = self._get_connection()
        try:
            was = conn.execute(
                "SELECT title FROM video_watchlist WHERE profile_id=? AND kind='playlist' AND source_id=? AND state='follow'",
                (int(profile_id), playlist_id,)).fetchone()
            cur = conn.execute("DELETE FROM video_watchlist WHERE profile_id=? AND kind='playlist' AND source_id=?",
                               (int(profile_id), playlist_id,))
            conn.commit()
            if was and cur.rowcount:
                _publish_video_event("video_watchlist_removed",
                                     {"kind": "playlist", "title": was["title"] or ""}, owner=profile_id)
            return True
        finally:
            conn.close()

    def list_watchlist_playlists(self, profile_id: int = 1) -> list[dict]:
        """Followed playlists (newest first), each with its remembered video count
        (cached when the playlist is followed/opened)."""
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT w.title, w.poster_url, w.source_id, w.date_added, "
                "(SELECT COUNT(*) FROM youtube_channel_videos cv WHERE cv.channel_id = w.source_id) AS video_count "
                "FROM video_watchlist w WHERE w.profile_id=? AND w.kind='playlist' AND w.state='follow' "
                "ORDER BY w.date_added DESC, w.id DESC", (int(profile_id),)).fetchall()
            return [{"kind": "playlist", "playlist_id": r["source_id"], "title": r["title"],
                     "poster_url": r["poster_url"], "video_count": r["video_count"],
                     "date_added": r["date_added"]} for r in rows]
        finally:
            conn.close()

    def playlist_watch_state(self, playlist_ids, profile_id: int = 1) -> dict:
        """{playlist_id: True} for followed playlists — hydrates the Follow button."""
        out: dict = {}
        ids = [str(x) for x in (playlist_ids or []) if x]
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT source_id FROM video_watchlist WHERE profile_id=? AND kind='playlist' "
                        f"AND state='follow' AND source_id IN ({ph})", [int(profile_id)] + chunk):
                    out[r["source_id"]] = True
            return out
        finally:
            conn.close()

    def add_videos_to_wishlist(self, channel: dict, videos: list, *, server_source=None,
                               allow_downloaded: bool = False, profile_id: int = 1,
                               auto: bool = False) -> int:
        """Wish for a channel's videos. ``channel`` = {youtube_id, title, avatar_url?};
        ``videos`` = [{youtube_id, title, published_at?, thumbnail_url?, description?}, …].
        Idempotent per (profile, video id). Returns the count written."""
        cid = (channel or {}).get("youtube_id")
        ctitle = (channel or {}).get("title")
        if not cid or not ctitle or not videos:
            return 0
        avatar = (channel or {}).get("avatar_url")
        surrogate = youtube_surrogate_id(cid)
        conn = self._get_connection()
        n = 0
        try:
            # Don't re-wish videos already downloaded — re-following a channel must
            # never re-queue everything you already have. ``allow_downloaded`` is
            # the DELIBERATE-single-click exception: with the ✓ downloaded marker
            # visible, a manual wish on an owned video means "get it again"
            # (silently no-oping that click was a dead button).
            downloaded = set() if allow_downloaded else {r["media_id"] for r in conn.execute(
                "SELECT DISTINCT media_id FROM video_download_history "
                "WHERE source='youtube' AND outcome='completed' AND media_id IS NOT NULL")}
            before_count = conn.execute(
                "SELECT COUNT(*) FROM video_wishlist WHERE profile_id=? AND kind='video' AND parent_source_id=?",
                (int(profile_id), cid,)).fetchone()[0]
            for v in videos:
                vid = v.get("youtube_id")
                if not vid or vid in downloaded:
                    continue
                # #2008: what the follow and the scan wished (not the user) is
                # marked, so "download new uploads" off can take back only that.
                # a manual wish of the same video clears the mark: it's the user's
                conn.execute(
                    """INSERT INTO video_wishlist
                           (profile_id, kind, tmdb_id, title, poster_url, episode_title, still_url,
                            episode_overview, air_date, source, source_id, parent_source_id, server_source,
                            detail_json)
                       VALUES (?, 'video', ?, ?, ?, ?, ?, ?, ?, 'youtube', ?, ?, ?, ?)
                       ON CONFLICT(profile_id, source_id) WHERE kind='video' DO UPDATE SET
                           detail_json=CASE WHEN excluded.detail_json IS NULL THEN NULL
                                            ELSE video_wishlist.detail_json END,
                           title=excluded.title,
                           poster_url=COALESCE(excluded.poster_url, video_wishlist.poster_url),
                           episode_title=COALESCE(excluded.episode_title, video_wishlist.episode_title),
                           still_url=COALESCE(excluded.still_url, video_wishlist.still_url),
                           episode_overview=COALESCE(excluded.episode_overview, video_wishlist.episode_overview),
                           air_date=COALESCE(excluded.air_date, video_wishlist.air_date)""",
                    (int(profile_id), surrogate, ctitle, avatar, v.get("title"), v.get("thumbnail_url"),
                     v.get("description"), v.get("published_at"), vid, cid, server_source,
                     '{"auto_wish": true}' if auto else None))
                n += 1
            new_rows = conn.execute(
                "SELECT COUNT(*) FROM video_wishlist WHERE profile_id=? AND kind='video' AND parent_source_id=?",
                (int(profile_id), cid,)).fetchone()[0] - before_count
            conn.commit()
            if new_rows > 0:   # refresh-upserts of already-wished videos don't fire
                _publish_video_event("video_wishlist_item_added",
                                     {"kind": "youtube", "title": ctitle, "count": new_rows, **_event_picture(avatar)},
                                     owner=profile_id)
            return n
        except Exception:
            logger.exception("add_videos_to_wishlist failed (%s)", cid)
            conn.rollback()
            return 0
        finally:
            conn.close()

    def remove_youtube_from_wishlist(self, scope: str, source_id: str, profile_id: int | None = 1) -> int:
        """Remove wished videos: scope 'channel' (all of a channel, source_id=channel
        id) or 'video' (one, source_id=video id). Returns rows removed.
        ``profile_id=None`` removes across ALL profiles (download landed)."""
        if not source_id:
            return 0
        pf, args = ("", [source_id]) if profile_id is None else (" AND profile_id=?", [source_id, int(profile_id)])
        if scope == "channel":
            sql = f"DELETE FROM video_wishlist WHERE kind='video' AND parent_source_id=?{pf}"
        elif scope == "video":
            sql = f"DELETE FROM video_wishlist WHERE kind='video' AND source_id=?{pf}"
        else:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(sql, args)
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def drop_auto_wished_videos(self, channel_id) -> int:
        """#2008: a channel set to not download new uploads gives back the videos
        the follow and the scan wished for it, in every profile. what the user
        wished by hand stays, and a download already done isn't a wish any more"""
        if not channel_id:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "DELETE FROM video_wishlist WHERE kind='video' AND parent_source_id=? "
                "AND json_valid(detail_json) AND json_extract(detail_json, '$.auto_wish') = 1",
                (str(channel_id),))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def youtube_video_wish_state(self, video_ids, profile_id: int = 1) -> set:
        """Which of ``video_ids`` (youtube ids) are already wished — hydrates the
        per-video buttons on the channel detail page."""
        out: set = set()
        ids = [str(x) for x in (video_ids or []) if x]
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT source_id FROM video_wishlist WHERE profile_id=? AND kind='video' "
                        f"AND source_id IN ({ph})", [int(profile_id)] + chunk):
                    out.add(r["source_id"])
            return out
        finally:
            conn.close()

    def remove_one_video_from_wishlist(self, video_id) -> int:
        """Remove a single wished video by its youtube id. (Thin alias kept explicit
        for the detail page's per-video toggle.)"""
        return self.remove_youtube_from_wishlist("video", video_id)

    def set_wishlist_video_overview(self, video_id, overview) -> bool:
        """Persist a video's lazily-fetched description onto its wishlist row (only
        if it doesn't already have one) so re-opening is instant — mirrors the
        episode-overview backfill. Returns True if a row was updated."""
        if not overview or not video_id:
            return False
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET episode_overview=? WHERE kind='video' AND source_id=? "
                "AND (episode_overview IS NULL OR episode_overview='')", (overview, str(video_id)))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()

    def set_wishlist_channel_poster(self, channel_id, poster_url) -> int:
        """Refresh the channel avatar on all of a channel's wished video rows — used
        to backfill avatars that flat listing didn't surface (channel page resolves
        the real avatar). Returns rows updated."""
        if not poster_url or not channel_id:
            return 0
        conn = self._get_connection()
        try:
            cur = conn.execute(
                "UPDATE video_wishlist SET poster_url=? WHERE kind='video' AND parent_source_id=?",
                (poster_url, str(channel_id)))
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def cache_video_dates(self, pairs) -> int:
        """Persist learned YouTube upload dates ([{youtube_id, published_at}, …]).
        Idempotent; only stores non-empty dates. Returns rows written.

        the earlier date wins. a date read off youtube's "2 months ago" is a
        guess that is never earlier than the real upload (youtube rounds the
        age down: 59 days reads "1 month ago"), and the next scan guessed
        again and wrote over the real date the rss feed or yt-dlp had given.
        keeping the earlier one lets a real date stick and a guess only get
        better."""
        rows = [(p.get("youtube_id"), str(p.get("published_at"))[:10]) for p in (pairs or [])
                if p.get("youtube_id") and p.get("published_at")]
        if not rows:
            return 0
        conn = self._get_connection()
        try:
            conn.executemany(
                "INSERT INTO youtube_video_dates (youtube_id, published_at) VALUES (?, ?) "
                "ON CONFLICT(youtube_id) DO UPDATE SET published_at = CASE "
                "WHEN youtube_video_dates.published_at IS NULL "
                "  OR substr(excluded.published_at, 1, 10) < substr(youtube_video_dates.published_at, 1, 10) "
                "THEN excluded.published_at ELSE youtube_video_dates.published_at END", rows)
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def get_video_dates(self, video_ids) -> dict:
        """{youtube_id: published_at} for cached ids — hydrates channel year-seasons."""
        out: dict = {}
        ids = [str(x) for x in (video_ids or []) if x]
        if not ids:
            return out
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 400):
                chunk = ids[i:i + 400]
                ph = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT youtube_id, published_at FROM youtube_video_dates WHERE youtube_id IN ({ph})", chunk):
                    if r["published_at"]:
                        out[r["youtube_id"]] = r["published_at"]
            return out
        finally:
            conn.close()

    def _youtube_source_settings(self, prefix: str, source_id) -> dict:
        if not source_id:
            return {}
        raw = self.get_setting(prefix + str(source_id))
        if not raw:
            return {}
        try:
            import json
            d = json.loads(raw)
            return d if isinstance(d, dict) else {}
        except (ValueError, TypeError):
            return {}

    def _set_youtube_source_settings(self, prefix: str, source_id, settings: dict) -> bool:
        if not source_id:
            return False
        import json
        clean = settings if isinstance(settings, dict) else {}
        # Drop empty values so a blank form clears the override rather than storing noise.
        clean = {k: v for k, v in clean.items() if v not in (None, "", {})}
        self.set_setting(prefix + str(source_id), json.dumps(clean))
        return True

    def get_channel_settings(self, channel_id) -> dict:
        """Per-channel YouTube overrides — folder name, quality, filters, retention,
        retry policy and archive cadence. Kept in settings KV; no schema churn."""
        return self._youtube_source_settings("youtube_channel_settings:", channel_id)

    def set_channel_settings(self, channel_id, settings: dict) -> bool:
        """Persist per-channel overrides (or clear them with an empty/blank dict)."""
        return self._set_youtube_source_settings("youtube_channel_settings:", channel_id, settings)

    def get_playlist_settings(self, playlist_id) -> dict:
        """Per-playlist YouTube overrides, same shape as channel settings where relevant."""
        return self._youtube_source_settings("youtube_playlist_settings:", playlist_id)

    def set_playlist_settings(self, playlist_id, settings: dict) -> bool:
        """Persist per-playlist overrides (or clear them with an empty/blank dict)."""
        return self._set_youtube_source_settings("youtube_playlist_settings:", playlist_id, settings)

    def get_youtube_source_settings(self, source_id) -> dict:
        """Settings for a source id used as a YouTube wishlist parent. Channels win;
        playlist settings cover playlist-sourced rows whose parent is the playlist id."""
        return self.get_channel_settings(source_id) or self.get_playlist_settings(source_id)

    def youtube_archive_recheck_hours(self, source_id, default_hours: int = 24) -> int:
        """Per-source archive recheck cadence in hours. ``0``/missing = default."""
        settings = self.get_youtube_source_settings(source_id) or {}
        try:
            days = int(settings.get("archive_recheck_days") or 0)
        except (TypeError, ValueError):
            days = 0
        if days <= 0:
            return max(1, int(default_hours or 24))
        return max(1, min(days, 365)) * 24

    def mark_youtube_source_checked(self, source_id, kind: str = "playlist") -> None:
        sid = str(source_id or "")
        if not sid:
            return
        self.set_setting("youtube_%s_checked_at:%s" % (kind or "source", sid),
                         datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def youtube_source_checked_recently(self, source_id, kind: str = "playlist",
                                        within_hours: int = 24) -> bool:
        sid = str(source_id or "")
        if not sid:
            return False
        raw = self.get_setting("youtube_%s_checked_at:%s" % (kind or "source", sid))
        if not raw:
            return False
        try:
            dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            age = datetime.now(timezone.utc) - dt.astimezone(timezone.utc)
            return age.total_seconds() < max(1, int(within_hours or 24)) * 3600
        except (TypeError, ValueError):
            return False

    def get_playlist_seen(self, playlist_id) -> list:
        """The video ids already accounted for in a followed playlist — the membership
        baseline captured on the first scan (+ additions since). A current member NOT in
        this set is a genuine new addition. Empty until the first scan baselines it."""
        raw = self.get_setting("youtube_playlist_seen:" + str(playlist_id or ""))
        if not raw:
            return []
        try:
            import json
            d = json.loads(raw)
            return [str(x) for x in d] if isinstance(d, list) else []
        except (ValueError, TypeError):
            return []

    def add_playlist_seen(self, playlist_id, video_ids) -> None:
        """Fold ids into a playlist's seen-baseline (union; never shrinks) so later scans
        only surface members added after this point."""
        pid = str(playlist_id or "")
        add = [str(v) for v in (video_ids or []) if v]
        if not pid or not add:
            return
        import json
        merged = set(self.get_playlist_seen(pid))
        merged.update(add)
        self.set_setting("youtube_playlist_seen:" + pid, json.dumps(sorted(merged)))

    def wishlisted_video_ids_for_channel(self, channel_id, profile_id=None) -> list:
        """The youtube video ids wished under a channel (the per-video date fallback set).
        profile_id=None returns every profile's rows (the download-completed path);
        pass a profile for per-owner scans."""
        if not channel_id:
            return []
        pwhere, pargs = (" AND profile_id=?", [int(profile_id)]) if profile_id is not None else ("", [])
        conn = self._get_connection()
        try:
            return [r["source_id"] for r in conn.execute(
                "SELECT source_id FROM video_wishlist WHERE kind='video' AND parent_source_id=?"
                + pwhere, (str(channel_id),) + tuple(pargs))]
        finally:
            conn.close()

    def clear_completed_youtube_from_wishlist(self) -> int:
        """Remove wished YouTube videos that have already landed.

        Completion normally unwishes at worker finish, but a crash/restart can
        leave a completed history/download row beside a still-wanted wishlist
        row. The next drain should heal that before reporting backlog."""
        conn = self._get_connection()
        try:
            cur = conn.execute("""
                DELETE FROM video_wishlist
                WHERE kind='video' AND source='youtube' AND source_id IN (
                    SELECT media_id FROM video_download_history
                    WHERE source='youtube' AND outcome='completed' AND media_id IS NOT NULL
                    UNION
                    SELECT media_id FROM video_downloads
                    WHERE source='youtube' AND status='completed' AND media_id IS NOT NULL
                )
            """)
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()

    def youtube_wishlist_to_download(self, limit: int = 0, profile_id: int | None = None,
                                     owner_may_download=None) -> list:
        """Flat list of wished YouTube videos for the fulfillment worker to grab, newest
        upload first. Each carries what organising + the download row need: the video id,
        its channel, the video title, thumbnail, and upload date. (A completed download
        removes its wishlist row, so this list naturally shrinks as the queue drains.)

        ``profile_id=None`` (default) covers ALL profiles — the drain feeds the
        shared library. Pass a profile id to restrict to one profile's rows.

        ``owner_may_download(profile_id) -> bool``: a row a follow wished on its
        own (auto_wish) is left out when its owner may not download. A row the
        person wished themselves, or an approved request filed for them, stays."""
        conn = self._get_connection()
        try:
            pf, pargs = ("", []) if profile_id is None else ("AND profile_id=? ", [int(profile_id)])
            sql = ("SELECT source_id AS video_id, parent_source_id AS channel_id, "
                   "title AS channel_title, episode_title AS video_title, "
                   "still_url AS thumbnail_url, air_date AS published_at, "
                   "profile_id AS _owner, "
                   "(json_valid(detail_json) AND json_extract(detail_json, '$.auto_wish') = 1) AS _auto "
                   "FROM video_wishlist WHERE kind='video' AND source='youtube' "
                   + pf +
                   "AND source_id IS NOT NULL ORDER BY air_date DESC, id DESC")
            if limit and int(limit) > 0 and owner_may_download is None:
                sql += " LIMIT %d" % int(limit)
            rows = [dict(r) for r in conn.execute(sql, pargs)]
            if owner_may_download is not None:
                verdicts: dict = {}

                def _allowed(owner) -> bool:
                    if owner not in verdicts:
                        verdicts[owner] = bool(owner_may_download(owner))
                    return verdicts[owner]

                rows = [r for r in rows if not r["_auto"] or _allowed(r["_owner"])]
                if limit and int(limit) > 0:
                    rows = rows[:int(limit)]
            for r in rows:
                r.pop("_owner", None)
                r.pop("_auto", None)
            # Per-profile wishlists can hold the same video twice; the drain
            # feeds the shared library, so collapse to one row per video.
            return _dedupe_wishlist_by_media(rows, lambda r: ("video", r.get("video_id")))
        finally:
            conn.close()

    def mark_channel_dates_enriched(self, channel_id, date_count=0, method="innertube") -> None:
        """Record that the background enricher swept this channel (skip re-sweeps).
        ``method`` tags which source produced the dates; legacy rows have NULL and
        get re-enriched once so they upgrade to the InnerTube catalog."""
        if not channel_id:
            return
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO youtube_channel_enrichment (channel_id, enriched_at, date_count, method) "
                "VALUES (?, CURRENT_TIMESTAMP, ?, ?) ON CONFLICT(channel_id) DO UPDATE SET "
                "enriched_at=CURRENT_TIMESTAMP, date_count=excluded.date_count, method=excluded.method",
                (str(channel_id), int(date_count or 0), method or None))
            conn.commit()
        finally:
            conn.close()

    def channel_dates_enriched_recently(self, channel_id, within_hours=24) -> bool:
        """True if the channel was date-enriched within the window (don't re-sweep).
        Coverage-aware: a run that produced FEW dates (proxies were down) retries
        soon instead of being locked out for the full window — so the catalog
        actually fills in once a source works."""
        if not channel_id:
            return False
        conn = self._get_connection()
        try:
            row = conn.execute(
                "SELECT enriched_at, date_count, method FROM youtube_channel_enrichment WHERE channel_id=?",
                (str(channel_id),)).fetchone()
            if not row or not row["enriched_at"]:
                return False
            # Legacy rows (enriched before InnerTube, method NULL) → always re-enrich
            # once so they upgrade to the full catalog, then settle under the window.
            if not row["method"]:
                return False
            try:
                when = datetime.strptime(row["enriched_at"], "%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                return False
            now = datetime.now(timezone.utc).replace(tzinfo=None)   # naive UTC, matches CURRENT_TIMESTAMP
            # Good coverage → skip for the full window; thin result → retry in 15 min.
            window = within_hours if (row["date_count"] or 0) >= 15 else 0.25
            return (now - when) < timedelta(hours=window)
        finally:
            conn.close()

    # ── Remembered channel catalog + metadata (cache-first channel pages) ──────
    def cache_channel_videos(self, channel_id, videos) -> int:
        """Remember a channel's videos (id/title/thumbnail). Upsert — refreshes
        title/thumbnail, never deletes (older pages stay remembered)."""
        cid = str(channel_id or "").strip()
        rows = [(cid, v.get("youtube_id"), v.get("title"), v.get("thumbnail_url"),
                 v.get("duration"), v.get("view_count"))
                for v in (videos or []) if isinstance(v, dict) and v.get("youtube_id")]
        if not cid or not rows:
            return 0
        conn = self._get_connection()
        try:
            conn.executemany(
                "INSERT INTO youtube_channel_videos (channel_id, youtube_id, title, thumbnail_url, "
                "duration, view_count) VALUES (?,?,?,?,?,?) ON CONFLICT(channel_id, youtube_id) DO UPDATE SET "
                "title=COALESCE(excluded.title, title), "
                "thumbnail_url=COALESCE(excluded.thumbnail_url, thumbnail_url), "
                "duration=COALESCE(excluded.duration, duration), "
                "view_count=COALESCE(excluded.view_count, view_count), "
                "cached_at=CURRENT_TIMESTAMP", rows)
            conn.commit()
            return len(rows)
        finally:
            conn.close()

    def get_channel_videos(self, channel_id) -> list:
        """The remembered video list with dates merged from youtube_video_dates,
        newest first (undated last). [] if nothing is cached for the channel."""
        cid = str(channel_id or "").strip()
        if not cid:
            return []
        conn = self._get_connection()
        try:
            rows = conn.execute(
                "SELECT v.youtube_id, v.title, v.thumbnail_url, v.duration, v.view_count, "
                "d.published_at, s.like_count, s.dislike_count "
                "FROM youtube_channel_videos v "
                "LEFT JOIN youtube_video_dates d ON d.youtube_id = v.youtube_id "
                "LEFT JOIN youtube_video_stats s ON s.youtube_id = v.youtube_id "
                "WHERE v.channel_id=? "
                "ORDER BY (d.published_at IS NULL), d.published_at DESC, v.rowid",
                (cid,)).fetchall()
            return [{"youtube_id": r["youtube_id"], "title": r["title"], "thumbnail_url": r["thumbnail_url"],
                     "duration": r["duration"], "view_count": r["view_count"], "published_at": r["published_at"],
                     "like_count": r["like_count"], "dislike_count": r["dislike_count"]}
                    for r in rows]
        finally:
            conn.close()

    def cache_channel_meta(self, channel_id, meta) -> None:
        """Remember a channel's header metadata (avatar/subs/tags/…) for instant re-open."""
        cid = str(channel_id or "").strip()
        if not cid or not isinstance(meta, dict):
            return
        import json
        tags = meta.get("tags")
        conn = self._get_connection()
        try:
            conn.execute(
                "INSERT INTO youtube_channel_meta (channel_id, title, handle, description, "
                "avatar_url, banner_url, subscriber_count, view_count, tags, cached_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP) ON CONFLICT(channel_id) DO UPDATE SET "
                "title=COALESCE(excluded.title, title), handle=COALESCE(excluded.handle, handle), "
                "description=COALESCE(excluded.description, description), "
                "avatar_url=COALESCE(excluded.avatar_url, avatar_url), "
                "banner_url=COALESCE(excluded.banner_url, banner_url), "
                "subscriber_count=COALESCE(excluded.subscriber_count, subscriber_count), "
                "view_count=COALESCE(excluded.view_count, view_count), "
                "tags=COALESCE(excluded.tags, tags), cached_at=CURRENT_TIMESTAMP",
                (cid, meta.get("title"), meta.get("handle"), meta.get("description"),
                 meta.get("avatar_url"), meta.get("banner_url"),
                 meta.get("subscriber_count"), meta.get("view_count"),
                 json.dumps(tags) if tags else None))
            conn.commit()
        finally:
            conn.close()

    def get_channel_meta(self, channel_id):
        """The remembered channel metadata dict (tags decoded), or None."""
        cid = str(channel_id or "").strip()
        if not cid:
            return None
        import json
        conn = self._get_connection()
        try:
            r = conn.execute("SELECT * FROM youtube_channel_meta WHERE channel_id=?", (cid,)).fetchone()
            if not r:
                return None
            d = dict(r)
            try:
                d["tags"] = json.loads(d["tags"]) if d.get("tags") else []
            except (ValueError, TypeError):
                d["tags"] = []
            return d
        finally:
            conn.close()

    def youtube_wishlist_counts(self, profile_id: int = 1) -> dict:
        """{'channel': n distinct channels, 'video': n videos} in the wishlist."""
        conn = self._get_connection()
        try:
            pid = (int(profile_id),)
            video = conn.execute("SELECT COUNT(*) c FROM video_wishlist WHERE profile_id=? AND kind='video'", pid).fetchone()["c"]
            channel = conn.execute(
                "SELECT COUNT(DISTINCT parent_source_id) c FROM video_wishlist WHERE profile_id=? AND kind='video'", pid).fetchone()["c"]
            return {"channel": channel, "video": video}
        finally:
            conn.close()

    def query_youtube_wishlist(self, *, search=None, sort="added", page=1, limit=60,
                               profile_id: int = 1) -> dict:
        """Wished YouTube videos shaped exactly like the TV nebula: channel = show,
        YEAR = season, video = episode. Each channel returns ``seasons`` grouped by
        upload year (newest first), videos as episodes (newest first within a year).
        ``sort`` ∈ added | oldest | title | wanted. {items, pagination} like query_wishlist."""
        try:
            page = max(1, int(page or 1))
            limit = max(1, min(200, int(limit or 60)))
        except (TypeError, ValueError):
            page, limit = 1, 60
        s = (search or "").strip()
        conn = self._get_connection()
        try:
            where, args = ["kind='video'", "profile_id=?"], [int(profile_id)]
            if s:
                where.append("(title LIKE ? COLLATE NOCASE OR episode_title LIKE ? COLLATE NOCASE)")
                args += ["%" + s + "%", "%" + s + "%"]
            wsql = " WHERE " + " AND ".join(where)
            total = conn.execute(
                "SELECT COUNT(DISTINCT parent_source_id) c FROM video_wishlist" + wsql, args).fetchone()["c"]
            order = {"title": "title COLLATE NOCASE", "wanted": "video_count DESC, last_added DESC",
                     "oldest": "last_added ASC", "added": "last_added DESC"}.get(sort, "last_added DESC")
            chan_rows = conn.execute(
                "SELECT parent_source_id, MAX(tmdb_id) AS surrogate, MAX(title) AS title, "
                "MAX(poster_url) AS poster_url, COUNT(*) AS video_count, "
                "SUM(CASE WHEN status='downloaded' THEN 1 ELSE 0 END) AS done, "
                "MAX(date_added) AS last_added "
                "FROM video_wishlist" + wsql +
                " GROUP BY parent_source_id ORDER BY " + order + " LIMIT ? OFFSET ?",
                args + [limit, (page - 1) * limit]).fetchall()
            # Why a wished video isn't downloading. The movie/TV rows have carried
            # their attempt count and refusal reason for a while; YouTube rows
            # showed nothing at all, which is how 17 skipped videos looked
            # identical to an empty wishlist. One history read for the page.
            retry = self.youtube_retry_state()
            items = []
            for cr in chan_rows:
                vids = conn.execute(
                    "SELECT source_id, episode_title, still_url, episode_overview, air_date, status "
                    "FROM video_wishlist WHERE profile_id=? AND kind='video' AND parent_source_id=? "
                    "ORDER BY (air_date IS NULL), air_date DESC, id DESC", (int(profile_id), cr["parent_source_id"],)).fetchall()
                # group by upload year → "seasons"; newest video in a year = episode 1
                by_year: dict = {}
                for v in vids:
                    ad = v["air_date"]
                    yr = int(ad[:4]) if ad and len(ad) >= 4 and ad[:4].isdigit() else 0
                    by_year.setdefault(yr, []).append(v)
                seasons = []
                for yr in sorted(by_year, reverse=True):   # newest year first
                    eps = []
                    for i, v in enumerate(by_year[yr]):
                        st = retry.get(v["source_id"]) or {}
                        eps.append({"episode_number": i + 1, "title": v["episode_title"],
                                    "still_url": v["still_url"], "overview": v["episode_overview"],
                                    "air_date": v["air_date"], "status": v["status"],
                                    "source_id": v["source_id"],
                                    # named to match the movie/TV rows, so the UI
                                    # has one shape to render for both lanes
                                    "search_attempts": int(st.get("attempts") or 0),
                                    "unavailable": bool(st.get("permanent")),
                                    "last_refusal": _yt_skip_reason(st)})
                    poster = next((e["still_url"] for e in eps if e["still_url"]), cr["poster_url"])
                    seasons.append({"season_number": yr, "year": yr, "poster_url": poster, "episodes": eps})
                items.append({
                    "kind": "channel", "source": "youtube",
                    "tmdb_id": cr["surrogate"], "youtube_id": cr["parent_source_id"],
                    "title": cr["title"], "poster_url": cr["poster_url"],
                    "wanted": cr["video_count"], "done": cr["done"] or 0, "seasons": seasons})
        finally:
            conn.close()
        total_pages = max(1, (total + limit - 1) // limit)
        page = min(page, total_pages)
        return {"items": items, "pagination": {
            "page": page, "total_pages": total_pages, "total_count": total,
            "has_prev": page > 1, "has_next": page < total_pages}}

    def movie_detail(self, movie_id: int, watcher=None) -> dict | None:
        """Full movie detail: the movie + owned/file info. Drives the (isolated)
        video movie-detail page. ``watcher``: whose watch state (see _watch_cols)."""
        join, pc, lv, vo = _watch_cols("m", "movie", watcher)
        conn = self._get_connection()
        try:
            m = conn.execute(
                f"SELECT m.*, {pc} AS w_play_count, {lv} AS w_last_viewed_at, "
                f"{vo} AS w_view_offset_ms FROM movies m{join} WHERE m.id=?",
                (movie_id,)).fetchone()
            if not m:
                return None
            genres = self._genres_for(conn, "movie_genres", "movie_id", movie_id)
            credits = self._credits_for(conn, "movie_id", movie_id)
            files = conn.execute(
                "SELECT resolution, quality, video_codec, audio_codec, release_source, size_bytes, "
                "audio_channels, dynamic_range, atmos, audio_languages "
                "FROM media_files WHERE movie_id=? ORDER BY size_bytes DESC",
                (movie_id,)).fetchall()
            # the library each version sits in (#2501): a movie with a 1080p
            # file in Movies and a 4K file in Movies 4K says so
            try:
                file_libs = [dict(r) for r in conn.execute(
                    "SELECT f.id AS file_id, l.id AS library_id, l.name AS library FROM media_files f "
                    "JOIN video_file_libraries fl ON fl.media_file_id = f.id "
                    "AND fl.relative_path = f.relative_path "
                    "JOIN video_libraries l ON l.id = fl.library_id "
                    "WHERE f.movie_id = ? ORDER BY f.size_bytes DESC", (movie_id,)).fetchall()]
            except sqlite3.Error:   # a database from before #2501
                file_libs = []
            libraries = []
            for r in file_libs:
                if not any(x["id"] == r["library_id"] for x in libraries):
                    libraries.append({"id": r["library_id"], "name": r["library"]})
        finally:
            conn.close()
        return {
            "kind": "movie", "id": m["id"], "title": m["title"], "year": m["year"],
            "sort_title": m["sort_title"],
            "quality_profile_id": m["quality_profile_id"] or 0,
            **self.title_overrides("movie", m["id"]),
            "locked_fields": sorted(self._parse_locked(m["locked_fields"])),
            "watched": (m["w_play_count"] or 0) > 0,
            # Continue Watching raw state (v45): last watched + resume position
            "play_count": m["w_play_count"] or 0,
            "last_viewed_at": m["w_last_viewed_at"],
            "view_offset_ms": m["w_view_offset_ms"] or 0,
            # Enriched-but-never-surfaced facts (detail BIC P3)
            "awards": m["awards"],
            "mediastinger": bool(m["mediastinger"] or 0),
            "digital_release_date": m["digital_release_date"],
            "overview": m["overview"], "status": m["status"], "studio": m["studio"],
            "release_date": m["release_date"], "runtime_minutes": m["runtime_minutes"],
            "content_rating": m["content_rating"], "tagline": m["tagline"],
            "rating": m["rating"], "rating_critic": m["rating_critic"], "genres": genres,
            "imdb_rating": m["imdb_rating"], "rt_rating": m["rt_rating"], "metacritic": m["metacritic"],
            "trakt_rating": m["trakt_rating"], "trakt_votes": m["trakt_votes"],
            "wikidata_url": m["wikidata_url"],
            "cast": credits["cast"], "crew": credits["crew"],
            "tmdb_id": m["tmdb_id"], "imdb_id": m["imdb_id"],
            "has_poster": bool(m["poster_url"]), "has_backdrop": bool(m["backdrop_url"]),
            "logo": m["logo_url"],
            "subtitle_langs": _subtitle_langs_list(m["subtitle_langs"]),
            "owned": bool(m["has_file"]), "monitored": bool(m["monitored"]),
            "file": (dict(files[0]) if files else None),       # best version (compat)
            "anime": self.anime_summary("movie", m["id"]),
            "files": [dict(x) for x in files],                 # all versions/editions
            # every library its files sit in (#2501), and each file's
            "libraries": libraries,
            "file_libraries": file_libs,
        }

    # ── paged/filtered/sorted library query (server-side, like music) ─────────
    def query_library(self, kind: str, *, search=None, letter=None, sort="title",
                      include_size=True,
                      status="all", genre=None, resolution=None, page=1, limit=75,
                      server_source=None, watcher=None, video_library=None) -> dict:
        """One page of movies/shows with search + A–Z + sort + owned/wanted/
        watched + genre filtering done in SQL. Scoped to ``server_source`` (the
        active video server) so Plex and Jellyfin libraries never commingle —
        mirrors how the music side keeps servers separate.

        Every row carries ``size_bytes`` (summed over its media files) and the
        result carries ``total_size_bytes`` for the whole filtered set — the
        size-on-disk surfaces Radarr/Sonarr users expect. Extra filters:
        ``status='missing'`` (shows: partially owned — the classic 'wanted'
        view) and ``resolution`` (movies: any file at that resolution).
        Returns {items, total_size_bytes, pagination:{...}}.

        ``watcher``: whose watch state the watched/unwatched filters and the
        play counts read (see _watch_cols).

        ``kind='anime'`` is the shows on the anime side (anime_side_sql) and
        ``kind='shows'`` the rest, so every show is on exactly one. while no
        anime library is usable there is no anime side: anime is empty and
        shows is every show."""
        try:
            page = max(1, int(page or 1))
            limit = max(1, min(500, int(limit or 75)))
        except (TypeError, ValueError):
            page, limit = 1, 75
        side = kind
        is_shows = kind in ("shows", "anime")
        alias = "s" if is_shows else "m"
        tbl = "shows" if is_shows else "movies"
        if is_shows:
            join, m_pc = "", None
            s_watched = _show_watched_sql("s", watcher)
        else:
            join, m_pc, _lv, _vo = _watch_cols("m", "movie", watcher)
            s_watched = None
        # the name Settings shows (#2401): the library searches and sorts by
        # it, and finds a title by its original or picked country's name too
        from core.video import display_titles
        name_mode = ""
        try:
            name_conn = self._get_connection()
            try:
                name_mode = display_titles.read_mode(name_conn)
                has_names = name_conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'video_title_names'"
                ).fetchone() is not None
            finally:
                name_conn.close()
        except Exception:   # noqa: BLE001 - the server's titles, as before
            has_names = False
        shown = display_titles.sql_shown(name_mode, "tn") if has_names else None
        names_on = has_names and (bool(shown) or bool(search))
        if names_on:
            join += (f" LEFT JOIN video_title_names tn ON tn.kind = '{'show' if is_shows else 'movie'}'"
                     f" AND tn.tmdb_id = {alias}.tmdb_id")
        src = f"{tbl} {alias}{join}"

        where, params = [], []
        if server_source:
            where.append(f"{alias}.server_source = ?")
            params.append(server_source)
        if side == "anime":
            where.append(anime_side_sql(alias))
        elif side == "shows":
            where.append(f"NOT {anime_side_sql(alias)}")
        # the video library its files sit in (#2029, stamped by the scan)
        try:
            vlib = int(video_library) if video_library not in (None, "", "0", 0) else None
        except (TypeError, ValueError):
            vlib = None
        if vlib:
            # every library its files sit in (#2501): a movie with a 1080p
            # and a 4K version is under both, once in the whole collection
            where.append(f"({alias}.video_library_id = ? OR EXISTS (SELECT 1 FROM video_title_memberships vm "
                         f"WHERE vm.kind = '{'show' if is_shows else 'movie'}' AND vm.title_id = {alias}.id "
                         f"AND vm.library_id = ?))")
            params.extend([vlib, vlib])
        if search:
            like = "%" + search + "%"
            if names_on:
                match = display_titles.sql_names_match(name_mode, "tn")
                where.append(f"({alias}.title LIKE ? COLLATE NOCASE OR {match})")
                params.extend([like] * (1 + match.count("?")))
            else:
                where.append(f"{alias}.title LIKE ? COLLATE NOCASE")
                params.append(like)
        sort_col = (f"COALESCE({shown}, {alias}.sort_title, {alias}.title)" if shown
                    else f"COALESCE({alias}.sort_title, {alias}.title)")
        if letter and letter != "all":
            col = sort_col
            if letter == "#":
                where.append(f"substr(UPPER({col}), 1, 1) NOT BETWEEN 'A' AND 'Z'")
            else:
                where.append(f"{col} LIKE ? COLLATE NOCASE")
                params.append(letter + "%")
        if genre:
            jt, fk = ("show_genres", "show_id") if is_shows else ("movie_genres", "movie_id")
            where.append(f"EXISTS (SELECT 1 FROM {jt} xg JOIN genres g ON g.id=xg.genre_id "
                         f"WHERE xg.{fk}={alias}.id AND g.name = ? COLLATE NOCASE)")
            params.append(genre)
        if not is_shows:
            if status == "owned":
                where.append("m.has_file = 1")
            elif status in ("wanted", "missing"):
                where.append("m.has_file = 0")
            elif status == "watched":
                where.append(f"COALESCE({m_pc}, 0) > 0")
            elif status == "unwatched":
                # owned-but-untouched — the "what should I put on tonight" filter
                where.append(f"m.has_file = 1 AND COALESCE({m_pc}, 0) = 0")
            if resolution:
                where.append("EXISTS (SELECT 1 FROM media_files mf WHERE mf.movie_id=m.id "
                             "AND mf.resolution = ? COLLATE NOCASE)")
                params.append(resolution)
        else:
            if status == "owned":
                where.append("EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=s.id AND e.has_file=1)")
            elif status == "wanted":
                where.append("NOT EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=s.id AND e.has_file=1)")
            elif status == "missing":
                # partially owned — you have SOME episodes but gaps remain (Sonarr's
                # bread-and-butter 'which of my shows are incomplete' view)
                # a gap is what the card counts as one (#2018): monitored and
                # aired. an unaired or unmonitored episode left a show that
                # reads 8/8 in this filter
                where.append("EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=s.id AND e.has_file=1) "
                             "AND EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=s.id AND e.has_file=0 "
                             "AND e.season_number<>0 AND e.monitored=1 AND e.air_date IS NOT NULL "
                             "AND substr(e.air_date, 1, 10) <= date('now'))")
            elif status == "watched":
                where.append(f"COALESCE({s_watched}, 0) > 0")
            elif status == "unwatched":
                where.append(f"COALESCE({s_watched}, 0) = 0 AND "
                             "EXISTS (SELECT 1 FROM episodes e WHERE e.show_id=s.id AND e.has_file=1)")
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""

        title_key = f"{sort_col} COLLATE NOCASE ASC"
        # display rating: IMDb once OMDb has synced it, TMDB audience score before (both 0-10)
        rating_key = f"COALESCE({alias}.imdb_rating, {alias}.rating)"
        if is_shows:
            size_sub = ("(SELECT COALESCE(SUM(mf.size_bytes), 0) FROM media_files mf "
                        "JOIN episodes e ON mf.episode_id=e.id WHERE e.show_id=s.id)")
        else:
            size_sub = ("(SELECT COALESCE(SUM(mf.size_bytes), 0) FROM media_files mf "
                        "WHERE mf.movie_id=m.id)")
        order_sql = {
            "title": title_key,
            "year": f"{alias}.year DESC, " + title_key,
            "added": f"{alias}.added_at DESC",
            "rating": f"{rating_key} IS NULL, {rating_key} DESC, " + title_key,
            "size": "size_bytes DESC, " + title_key,
        }.get(sort, title_key)

        if is_shows:
            select = ("SELECT s.id, s.title, s.year, s.tmdb_id, s.status, "
                      f"{rating_key} AS rating, {s_watched} AS watched_episodes, "
                      "(s.poster_url IS NOT NULL AND s.poster_url <> '') AS has_poster, "
                      + self._EPS_COLS + ", "
                      f"{size_sub} AS size_bytes "
                      f"FROM {src}")
        else:
            select = ("SELECT m.id, m.title, m.year, m.has_file, m.tmdb_id, "
                      f"{rating_key} AS rating, {m_pc} AS play_count, "
                      "(m.poster_url IS NOT NULL AND m.poster_url <> '') AS has_poster, "
                      "(SELECT mf.resolution FROM media_files mf WHERE mf.movie_id=m.id LIMIT 1) AS resolution, "
                      f"{size_sub} AS size_bytes "
                      f"FROM {src}")

        conn = self._get_connection()
        try:
            total = conn.execute(f"SELECT COUNT(*) FROM {src}{where_sql}", params).fetchone()[0]
            # The size-on-disk total sums a correlated media_files subquery
            # over the WHOLE filtered set — measured 3-3.7s on the shows tab
            # (perf sweep, Aug 2026). Callers that only want rows (the chat
            # movie-night type-ahead re-queries per keystroke) opt out.
            total_size = 0
            if include_size:
                total_size = conn.execute(
                    f"SELECT COALESCE(SUM({size_sub}), 0) FROM {src}{where_sql}",
                    params).fetchone()[0]
            rows = conn.execute(
                f"{select}{where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
                params + [limit, (page - 1) * limit]).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["has_poster"] = bool(d.get("has_poster"))
                if not is_shows:
                    d["has_file"] = bool(d.get("has_file"))
                items.append(d)
            total_pages = max(1, (total + limit - 1) // limit)
            result = {"items": items, "total_size_bytes": total_size or 0, "pagination": {
                "page": page, "total_pages": total_pages, "total_count": total,
                "has_prev": page > 1, "has_next": page < total_pages}}
            if is_shows:
                # Cheap global episode total for dashboard stats (extension, etc.).
                try:
                    result["total_episodes"] = conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0]
                except Exception:
                    result["total_episodes"] = 0
            return result
        finally:
            conn.close()

    def content_ratings_by_id(self, kind: str, ids) -> dict:
        """{library id: content_rating} for movies or shows. kids profiles
        filter their lists by these (core/content_filter.py)."""
        tbl = {"movie": "movies", "movies": "movies", "show": "shows", "shows": "shows"}.get(kind)
        ids = [int(i) for i in (ids or []) if i is not None]
        if not tbl or not ids:
            return {}
        out = {}
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT id, content_rating FROM {tbl} WHERE id IN ({q})", chunk):
                    out[r[0]] = r[1]
            return out
        finally:
            conn.close()

    def content_ratings_by_tmdb(self, kind: str, tmdb_ids) -> dict:
        """{tmdb id: [content_rating, ...]} for movies or shows, every server's
        row. the caller takes the strictest when servers disagree."""
        tbl = {"movie": "movies", "movies": "movies", "show": "shows", "shows": "shows"}.get(kind)
        ids = []
        for t in (tmdb_ids or []):
            try:
                ids.append(int(t))
            except (TypeError, ValueError):
                continue
        if not tbl or not ids:
            return {}
        out: dict = {}
        conn = self._get_connection()
        try:
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                q = ",".join("?" * len(chunk))
                for r in conn.execute(
                        f"SELECT tmdb_id, content_rating FROM {tbl} WHERE tmdb_id IN ({q})", chunk):
                    out.setdefault(r[0], []).append(r[1])
            return out
        finally:
            conn.close()

    def library_genres(self, kind: str, server_source=None) -> list:
        """Distinct genre names in use for movies/shows — feeds the library page's
        genre filter dropdown (only genres that would actually match something)."""
        is_shows = kind == "shows"
        jt, fk = ("show_genres", "show_id") if is_shows else ("movie_genres", "movie_id")
        tbl, alias = ("shows", "s") if is_shows else ("movies", "m")
        sql = (f"SELECT DISTINCT g.name FROM genres g "
               f"JOIN {jt} xg ON xg.genre_id=g.id "
               f"JOIN {tbl} {alias} ON {alias}.id=xg.{fk}")
        params = []
        if server_source:
            sql += f" WHERE {alias}.server_source = ?"
            params.append(server_source)
        sql += " ORDER BY g.name COLLATE NOCASE"
        conn = self._get_connection()
        try:
            return [r[0] for r in conn.execute(sql, params)]
        finally:
            conn.close()

    def library_resolutions(self, server_source=None) -> list:
        """Distinct file resolutions in the movie library (best first) — feeds
        the library page's resolution filter dropdown."""
        from core.video.quality_eval import resolution_rank
        sql = ("SELECT DISTINCT mf.resolution FROM media_files mf "
               "JOIN movies m ON m.id=mf.movie_id "
               "WHERE mf.resolution IS NOT NULL AND mf.resolution <> ''")
        params = []
        if server_source:
            sql += " AND m.server_source = ?"
            params.append(server_source)
        conn = self._get_connection()
        try:
            vals = [r[0] for r in conn.execute(sql, params)]
            return sorted(vals, key=resolution_rank, reverse=True)
        finally:
            conn.close()

    # ── health ───────────────────────────────────────────────────────────────
    def health_check(self) -> bool:
        """True when the DB opens and passes a quick integrity check."""
        conn = self._get_connection()
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
            return bool(row) and row[0] == "ok"
        except Exception:
            logger.exception("Video database health check failed")
            return False
        finally:
            conn.close()
