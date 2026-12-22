"""Static block definitions for the automation builder UI.

Returned verbatim by `/api/automations/blocks` (with `known_signals`
injected by the route from `signals.collect_known_signals`).

Three top-level lists:
- `TRIGGERS` — WHEN blocks: schedule, daily/weekly time, app started,
  event triggers (track_downloaded, batch_complete, etc.), signal_received,
  webhook_received.
- `ACTIONS` — DO blocks: process_wishlist, scan_library, etc.
- `NOTIFICATIONS` — THEN blocks: discord/pushbullet/telegram/ntfy/gotify/webhook,
  plus fire_signal and run_script then-actions.

Each block carries an optional ``scope`` tag so the SAME definitions can
feed both the music and the (isolated) video automation builders:
  - ``"both"``  — generic; shown on both sides (schedule, notifications, …).
  - ``"video"`` — video-only; shown only on the video builder.
  - absent      — treated as music-only (the default); never shown on video.
Use :func:`blocks_for_scope` to get the filtered lists for one side.
"""

from __future__ import annotations

import logging

from core.notify.variables import BASE_VARIABLES, CATALOGUE

logger = logging.getLogger(__name__)

# a pipeline's own sync mode (#1704), '' = the global setting. the builder
# reads these labels from here, the sync page's card menu matches them
_SYNC_MODE_OPTIONS = [
    {"value": "", "label": "Use global setting"},
    {"value": "reconcile", "label": "Reconcile (match the source)"},
    {"value": "append", "label": "Append only (never remove tracks)"},
    {"value": "replace", "label": "Replace (delete and recreate)"},
]

# #2378: an admin's "all" run can cover every profile's mirrors. the server
# checks the automation's owner is an admin (core/playlists/all_profiles)
ALL_PROFILES_HELP = (
    "Also runs every other profile's mirrored playlists, each as its owner. "
    "Left alone: disabled and guest profiles, a profile with its own all-playlists "
    "automation, and any playlist with its own schedule or with auto sync paused."
)
_ALL_PROFILES_FIELD = {
    "key": "all_profiles", "type": "checkbox", "label": "For every profile",
    "default": False, "admin_only": True, "requires": "all", "description": ALL_PROFILES_HELP,
}

TRIGGERS: list[dict] = [
    {"type": "schedule", "label": "Schedule", "icon": "clock", "scope": "both", "description": "Run on a timer interval", "available": True,
     "config_fields": [
         {"key": "interval", "type": "number", "label": "Every", "default": 6, "min": 1},
         {"key": "unit", "type": "select", "label": "Unit",
          "options": [{"value": "minutes", "label": "Minutes"}, {"value": "hours", "label": "Hours"}, {"value": "days", "label": "Days"}],
          "default": "hours"}
     ]},
    {"type": "daily_time", "label": "Daily Time", "icon": "clock", "scope": "both", "description": "Run every day at a specific time", "available": True,
     "config_fields": [
         {"key": "time", "type": "time", "label": "At", "default": "03:00"}
     ]},
    {"type": "weekly_time", "label": "Weekly Schedule", "icon": "calendar", "scope": "both", "description": "Run on specific days of the week at a set time", "available": True,
     "config_fields": [
         {"key": "time", "type": "time", "label": "At", "default": "03:00"},
         {"key": "days", "type": "multi_select", "label": "Days",
          "options": [{"value": "mon", "label": "Mon"}, {"value": "tue", "label": "Tue"}, {"value": "wed", "label": "Wed"},
                      {"value": "thu", "label": "Thu"}, {"value": "fri", "label": "Fri"}, {"value": "sat", "label": "Sat"}, {"value": "sun", "label": "Sun"}]}
     ]},
    # monthly_time was always supported by the engine (schedule.py) but never
    # had a builder block — unlocked so users can build monthly maintenance.
    {"type": "monthly_time", "label": "Monthly Schedule", "icon": "calendar", "scope": "both",
     "description": "Run once a month on a chosen day", "available": True,
     "config_fields": [
         {"key": "time", "type": "time", "label": "Time", "default": "03:00"},
         {"key": "day_of_month", "type": "number", "label": "Day of month", "default": 1, "min": 1, "max": 31},
         {"key": "tz", "type": "text", "label": "Timezone (optional)",
          "placeholder": "IANA name, e.g. America/Los_Angeles \u2014 blank = server default"}
     ]},
    {"type": "app_started", "label": "App Started", "icon": "power", "scope": "both", "description": "When SoulSync starts up", "available": True},
    {"type": "track_downloaded", "label": "Track Downloaded", "icon": "download", "description": "When a track finishes downloading", "available": True,
     "has_conditions": True,
     "condition_fields": ["artist", "title", "album", "quality"],
     "variables": ["artist", "title", "album", "quality",
                   "path", "album_path", "lib2_track_id", "lib2_album_id", "lib2_artist_id", "lib2_file_id", "musicbrainz_track_id", "musicbrainz_album_id", "musicbrainz_artist_id", "isrc"]},
    {"type": "batch_complete", "label": "Batch Complete", "icon": "check-circle", "description": "When an album/playlist download finishes", "available": True,
     "has_conditions": True,
     "condition_fields": ["playlist_name"],
     "variables": ["playlist_name", "artist", "title", "album", "total_tracks", "completed_tracks", "failed_tracks",
                   "path", "album_path", "lib2_album_id", "lib2_artist_id", "musicbrainz_album_id", "musicbrainz_artist_id"]},
    {"type": "watchlist_new_release", "label": "New Release Found", "icon": "bell", "description": "When watchlist detects new music", "available": True,
     "has_conditions": True,
     "condition_fields": ["artist", "release_type"],
     "variables": ["artist", "releases", "releases_typed", "release_type", "tracks", "image_url", "new_tracks",
                   "added_to_wishlist"]},
    {"type": "playlist_synced", "label": "Playlist Synced", "icon": "refresh", "description": "When a playlist sync completes", "available": True,
     "has_conditions": True,
     "condition_fields": ["playlist_name"],
     "variables": ["playlist_name", "total_tracks", "matched_tracks", "synced_tracks", "failed_tracks"]},
    {"type": "playlist_changed", "label": "Playlist Changed", "icon": "edit", "description": "When a mirrored playlist detects track changes from source", "available": True,
     "has_conditions": True,
     "condition_fields": ["playlist_name"],
     "variables": ["playlist_name", "old_count", "new_count", "added", "removed"]},
    {"type": "discovery_completed", "label": "Identification Complete", "icon": "search", "description": "When playlist track identification finishes", "available": True,
     "has_conditions": True,
     "condition_fields": ["playlist_name"],
     "variables": ["playlist_name", "total_tracks", "discovered_count", "failed_count", "skipped_count"]},
    # Phase 3 triggers
    {"type": "wishlist_processing_completed", "label": "Wishlist Processed", "icon": "check-circle",
     "description": "When auto-wishlist processing finishes", "available": True,
     "variables": ["tracks_processed", "tracks_found", "tracks_failed"]},
    {"type": "watchlist_scan_completed", "label": "Watchlist Scan Done", "icon": "check-circle",
     "description": "When watchlist scan finishes", "available": True,
     "variables": ["artists_scanned", "new_tracks_found", "tracks_added"]},
    {"type": "database_update_completed", "label": "Database Updated", "icon": "database",
     "description": "When library database refresh finishes", "available": True,
     "variables": ["total_artists", "total_albums", "total_tracks"]},
    {"type": "library_scan_completed", "label": "Library Scan Done", "icon": "hard-drive",
     "description": "When media library scan finishes", "available": True,
     "variables": ["server_type"]},
    {"type": "download_failed", "label": "Download Failed", "icon": "x-circle",
     "description": "When a track permanently fails to download", "available": True,
     "has_conditions": True, "condition_fields": ["artist", "title", "reason"],
     "variables": ["artist", "title", "reason"]},
    {"type": "download_quarantined", "label": "File Quarantined", "icon": "alert-triangle",
     "description": "When AcoustID verification fails", "available": True,
     "has_conditions": True, "condition_fields": ["artist", "title"],
     "variables": ["artist", "title", "reason"]},
    {"type": "deezer_signin_failed", "label": "Deezer Sign-in Failed", "icon": "x-circle",
     "description": "When Deezer rejects the ARL (expired or signed out). Once per failure, not on every retry.",
     "available": True, "scope": "music",
     "variables": ["reason", "detail"]},
    {"type": "deezer_signin_restored", "label": "Deezer Sign-in Restored", "icon": "check-circle",
     "description": "When Deezer takes an ARL again after a failure, or a new ARL signs in",
     "available": True, "scope": "music",
     "variables": ["user", "tier"]},
    {"type": "soulseek_logged_out", "label": "Soulseek Logged Out", "icon": "x-circle",
     "description": "When slskd loses its Soulseek login (a server ban, a reconnect). Soulseek downloads wait for it. Once per logout.",
     "available": True, "scope": "music",
     "variables": ["reason"]},
    {"type": "soulseek_logged_in", "label": "Soulseek Logged Back In", "icon": "check-circle",
     "description": "When slskd is logged in to Soulseek again after a logout, and waiting downloads resume",
     "available": True, "scope": "music",
     "variables": ["was_out_minutes"]},
    {"type": "wishlist_item_added", "label": "Wishlist Item Added", "icon": "plus-circle",
     "description": "When a track is added to wishlist", "available": True,
     "has_conditions": True, "condition_fields": ["artist", "title"],
     "variables": ["artist", "title", "reason"]},
    {"type": "watchlist_artist_added", "label": "Artist Watched", "icon": "user-plus",
     "description": "When an artist is added to watchlist", "available": True,
     "has_conditions": True, "condition_fields": ["artist"],
     "variables": ["artist", "artist_id"]},
    {"type": "watchlist_artist_removed", "label": "Artist Unwatched", "icon": "user-minus",
     "description": "When an artist is removed from watchlist", "available": True,
     "has_conditions": True, "condition_fields": ["artist"],
     "variables": ["artist", "artist_id"]},
    {"type": "import_completed", "label": "Import Complete", "icon": "upload",
     "description": "When album/track import finishes", "available": True,
     "has_conditions": True, "condition_fields": ["artist", "album_name"],
     "variables": ["track_count", "album_name", "artist", "path", "album_path", "lib2_album_id", "lib2_artist_id", "musicbrainz_album_id", "musicbrainz_artist_id"]},
    {"type": "import_needs_attention", "label": "Import Needs Attention", "icon": "upload",
     "description": "When auto-import cannot finish a folder on its own (needs review, could not identify, or failed)",
     "available": True,
     "has_conditions": True, "condition_fields": ["status", "artist", "album_name"],
     "variables": ["folder_name", "path", "status", "reason", "album_name", "artist", "confidence", "track_count"]},
    # Audiobooks — twins of the music triggers above. Separate types rather than
    # reused ones, so a music automation never fires for a book (and a
    # "Track Downloaded" alert never reads as a book). A finished audiobook
    # import fires import_completed itself.
    {"type": "audiobook_grab_started", "label": "Audiobook Grabbed", "icon": "download",
     "description": "When an audiobook release is sent to a download client", "available": True,
     "has_conditions": True, "condition_fields": ["title", "author", "series", "protocol"],
     "variables": ["title", "author", "series", "protocol", "release_title"]},
    {"type": "audiobook_download_failed", "label": "Audiobook Download Failed", "icon": "x-circle",
     "description": "When an audiobook download fails or can't be imported (the book goes back to the wishlist)",
     "available": True,
     "has_conditions": True, "condition_fields": ["title", "author", "error"],
     "variables": ["title", "author", "error"]},
    {"type": "audiobook_import_needs_attention", "label": "Audiobook Import Held", "icon": "alert-triangle",
     "description": "When a finished audiobook download is held back, e.g. because the completeness check found missing parts. Fires once per hold",
     "available": True,
     "has_conditions": True, "condition_fields": ["title", "author", "reason"],
     "variables": ["title", "author", "reason"]},
    {"type": "audiobook_wishlist_item_added", "label": "Audiobook Wishlist Item Added", "icon": "plus-circle",
     "description": "When a book is added to the audiobook wishlist (by hand or by a followed author)",
     "available": True,
     "has_conditions": True, "condition_fields": ["title", "author", "series"],
     "variables": ["title", "author", "series", "asin"]},
    {"type": "audiobook_wishlist_processing_completed", "label": "Audiobook Wishlist Processed", "icon": "check-circle",
     "description": "After an audiobook wishlist pass that searched for at least one book", "available": True,
     "variables": ["checked", "found", "grabbed", "errors", "freed", "unstuck", "already_owned", "skipped"]},
    {"type": "audiobook_new_release", "label": "Audiobook New Release Found", "icon": "bell",
     "description": "When a followed author, narrator or series has new audiobooks", "available": True,
     "has_conditions": True, "condition_fields": ["artist", "role"],
     "variables": ["artist", "role", "count", "wishlisted", "titles"]},
    {"type": "audiobook_watchlist_scan_completed", "label": "Audiobook Watchlist Scan Done", "icon": "check-circle",
     "description": "After the followed authors, narrators and series were checked for new releases",
     "available": True,
     "variables": ["authors", "found", "wishlisted", "errors"]},
    {"type": "audiobook_author_followed", "label": "Audiobook Author Followed", "icon": "user-plus",
     "description": "When an author, narrator or series is followed", "available": True,
     "has_conditions": True, "condition_fields": ["name", "role"],
     "variables": ["name", "role"]},
    {"type": "audiobook_author_unfollowed", "label": "Audiobook Author Unfollowed", "icon": "user-minus",
     "description": "When an author, narrator or series is unfollowed", "available": True,
     "has_conditions": True, "condition_fields": ["name", "role"],
     "variables": ["name", "role"]},
    {"type": "audiobook_library_scan_completed", "label": "Audiobook Library Scan Done", "icon": "hard-drive",
     "description": "When a scan of the audiobook folder finishes", "available": True,
     "has_conditions": True, "condition_fields": ["status"],
     "variables": ["status", "checked", "adopted", "updated", "moved", "removed", "errors", "duration"]},
    {"type": "mirrored_playlist_created", "label": "Playlist Mirrored", "icon": "copy",
     "description": "When a new playlist is mirrored", "available": True,
     "has_conditions": True, "condition_fields": ["playlist_name", "source"],
     "variables": ["playlist_name", "source", "track_count"]},
    {"type": "quality_scan_completed", "label": "Quality Scan Done", "icon": "bar-chart",
     "description": "When quality scan finishes", "available": True,
     "variables": ["quality_met", "low_quality", "total_scanned"]},
    {"type": "duplicate_scan_completed", "label": "Duplicate Scan Done", "icon": "layers",
     "description": "When duplicate cleaner finishes", "available": True,
     "variables": ["files_scanned", "duplicates_found", "space_freed"]},
    # Library Maintenance (music Tools page) — parity with the video repair triggers.
    {"type": "music_repair_finding_created", "label": "Maintenance Finding Raised", "icon": "tool",
     "description": "When a Library Maintenance job raises a NEW finding (dead file, missing lyrics, comma artist, ...) — condition on severity or job for targeted alerts", "available": True,
     "has_conditions": True,
     "condition_fields": ["job_id", "finding_type", "severity", "title"],
     "variables": ["job_id", "finding_type", "severity", "title"]},
    {"type": "music_repair_scan_completed", "label": "Maintenance Scan Done", "icon": "tool",
     "description": "When a Library Maintenance job finishes a scan", "available": True,
     "has_conditions": True,
     "condition_fields": ["job_id", "status", "run_status"],
     "variables": ["job_id", "job_name", "status", "run_status", "scanned", "findings_created", "errors"]},
    # Signal trigger
    {"type": "signal_received", "label": "Signal Received", "icon": "zap", "scope": "both",
     "description": "When another automation fires a named signal", "available": True,
     "config_fields": [
         {"key": "signal_name", "type": "signal_input", "label": "Signal Name"}
     ],
     "variables": ["signal_name"]},
    # Music requests: a profile without download rights asked for something.
    {"type": "music_request_approved", "label": "Music Request Approved", "icon": "check-circle", "scope": "music",
     "description": "When an admin approves a music request and it's queued for download", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "artist", "requester"],
     "variables": ["kind", "title", "artist", "requester"]},
    {"type": "music_request_declined", "label": "Music Request Declined", "icon": "x-circle", "scope": "music",
     "description": "When an admin declines a music request", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "artist", "requester"],
     "variables": ["kind", "title", "artist", "requester", "reason"]},
    {"type": "music_request_available", "label": "Music Request Arrived", "icon": "check-circle", "scope": "music",
     "description": "When music somebody requested is in the library", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "artist", "requester"],
     "variables": ["kind", "title", "artist", "requester"]},
    # Issues: reports from the people using the library (music and video).
    {"type": "issue_created", "label": "Issue Reported", "icon": "alert-circle", "scope": "both",
     "description": "When someone reports a problem with a track, album, artist, movie, show or episode", "available": True,
     "has_conditions": True,
     "condition_fields": ["side", "category", "title", "reporter"],
     "variables": ["side", "issue_id", "category", "title", "entity_type", "reporter"]},
    {"type": "issue_status_changed", "label": "Issue Status Changed", "icon": "alert-circle", "scope": "both",
     "description": "When an admin moves an issue to in progress, fixed or closed", "available": True,
     "has_conditions": True,
     "condition_fields": ["side", "status", "category", "title"],
     "variables": ["side", "issue_id", "status", "category", "title", "reporter"]},
    {"type": "issue_commented", "label": "Issue Reply", "icon": "message-circle", "scope": "both",
     "description": "When someone replies on an issue", "available": True,
     "has_conditions": True,
     "condition_fields": ["side", "title", "author"],
     "variables": ["side", "issue_id", "title", "author", "body"]},
    # Webhook trigger
    {"type": "webhook_received", "label": "Webhook Received", "icon": "globe", "scope": "both",
     "description": "When an external API request is received (POST /api/v1/request)", "available": True,
     "variables": ["query", "request_id", "source"]},

    # ── Video side (scope='video') — the post-download scan chain triggers ──
    {"type": "video_batch_complete", "label": "Video Download Batch Done", "icon": "check-circle", "scope": "video",
     "description": "When a batch of video downloads finishes", "available": True,
     "variables": ["completed"]},
    {"type": "video_library_scan_completed", "label": "Video Library Scan Done", "icon": "hard-drive", "scope": "video",
     "description": "When the media server finishes rescanning your video sections", "available": True,
     "variables": ["server"]},
    # Per-item download lifecycle (movies, episodes AND YouTube — filter with
    # conditions on `kind`: movie / show / youtube).
    # Sonarr's On Grab: the moment a release is SENT to a download client —
    # fires with the release name/quality, long before it lands in the library.
    {"type": "video_grab_started", "label": "Release Grabbed", "icon": "download", "scope": "video",
     "description": "When a release is handed to a download client (Soulseek/torrent/usenet) — fires at grab time with the release name, before anything downloads", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "quality", "source"],
     "variables": ["kind", "release_type", "title", "release_title", "quality", "source", "season", "episode"]},
    # Requests-system lifecycle.
    {"type": "video_request_created", "label": "Request Filed", "icon": "plus-circle", "scope": "video",
     "description": "When a user files a request on the Requests page", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "requester"],
     "variables": ["kind", "title", "requester"]},
    {"type": "video_request_approved", "label": "Request Approved", "icon": "check-circle", "scope": "video",
     "description": "When an admin approves a request and the title enters acquisition", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "requester"],
     "variables": ["kind", "title", "requester"]},
    {"type": "video_request_denied", "label": "Request Declined", "icon": "x-circle", "scope": "video",
     "description": "When an admin declines a request (everyone who asked for the title)", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "requester"],
     "variables": ["kind", "title", "requester", "reason"]},
    {"type": "video_request_available", "label": "Request Arrived", "icon": "check-circle", "scope": "video",
     "description": "When a title somebody requested shows up in the library", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "requester"],
     "variables": ["kind", "title", "requester"]},
    {"type": "video_download_completed", "label": "Video Downloaded", "icon": "download", "scope": "video",
     "description": "When one movie, episode or YouTube video finishes downloading and lands in the library", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "channel", "quality"],
     "variables": ["kind", "release_type", "title", "year", "season", "episode", "channel", "quality", "source",
                   "dest_path", "path", "image_url"]},
    {"type": "video_download_failed", "label": "Video Download Failed", "icon": "alert-triangle", "scope": "video",
     "description": "When a download gives up for good (after retries) — the item goes back on the wishlist", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "error"],
     "variables": ["kind", "title", "error", "source"]},
    {"type": "video_import_failed", "label": "Video Import Failed", "icon": "alert-circle", "scope": "video",
     "description": "When a file downloads fine but can't be placed (sample, wrong episode, not an upgrade) and needs manual import", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind", "error"],
     "variables": ["kind", "title", "error", "dest_path", "path"]},
    {"type": "video_upgrade_completed", "label": "Quality Upgrade Landed", "icon": "bar-chart", "scope": "video",
     "description": "When a download REPLACED an existing library copy with a better one", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind"],
     "variables": ["kind", "title", "quality", "dest_path", "path"]},
    # Library maintenance (Tools page repair jobs).
    {"type": "video_repair_finding_created", "label": "Maintenance Finding Raised", "icon": "tool", "scope": "video",
     "description": "When a Library Maintenance job raises a NEW finding (missing episodes, broken file, ghost, ...) — condition on severity 'critical' for outage alerts", "available": True,
     "has_conditions": True,
     "condition_fields": ["job_id", "finding_type", "severity", "title"],
     "variables": ["job_id", "finding_type", "severity", "title"]},
    {"type": "video_repair_scan_completed", "label": "Maintenance Scan Done", "icon": "tool", "scope": "video",
     "description": "When a Library Maintenance job finishes a scan", "available": True,
     "has_conditions": True,
     "condition_fields": ["job_id", "status"],
     "variables": ["job_id", "job_name", "status", "scanned", "findings_created", "errors"]},
    # Wishlist / watchlist activity.
    {"type": "video_wishlist_item_added", "label": "Video Wishlist Item Added", "icon": "plus-circle", "scope": "video",
     "description": "When something is added to the video wishlist (a movie, one or more episodes, or YouTube videos)", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind"],
     "variables": ["kind", "release_type", "title", "year", "season", "episode", "count", "image_url"]},
    {"type": "video_watchlist_added", "label": "Video Watchlist Follow", "icon": "eye", "scope": "video",
     "description": "When a show, person, channel or playlist is followed on the watchlist", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind"],
     "variables": ["kind", "release_type", "title", "image_url"]},
    {"type": "video_watchlist_removed", "label": "Video Watchlist Unfollow", "icon": "eye-off", "scope": "video",
     "description": "When a show, person, channel or playlist is unfollowed", "available": True,
     "has_conditions": True,
     "condition_fields": ["title", "kind"],
     "variables": ["kind", "title"]},
    # Studio pipelines.
    {"type": "video_collections_synced", "label": "Collections Synced", "icon": "layers", "scope": "video",
     "description": "When a collections sync pass finishes (manual or the nightly automation)", "available": True,
     "variables": ["synced", "errors"]},
    {"type": "video_overlays_applied", "label": "Overlays Applied", "icon": "image", "scope": "video",
     "description": "When an overlay apply pass finishes", "available": True,
     "variables": ["applied", "errors"]},
    {"type": "video_database_update_completed", "label": "Video Database Updated", "icon": "database", "scope": "video",
     "description": "When SoulSync finishes reading the server's library into its database", "available": True,
     "variables": ["media_type", "mode"]},
    # ── Games side (scope='games') ──
    {"type": "games_download_verified", "label": "Game Verified & Filed", "icon": "check-circle", "scope": "games",
     "description": "When a downloaded ROM passes DAT hash verification and is filed into your library", "available": True,
     "has_conditions": True, "condition_fields": ["title", "system", "source"],
     "variables": ["title", "system", "source", "filename"]},
    {"type": "games_download_failed", "label": "Game Download Failed", "icon": "x-circle", "scope": "games",
     "description": "When a game download fails or fails DAT hash verification across all sources", "available": True,
     "has_conditions": True, "condition_fields": ["title", "system", "reason"],
     "variables": ["title", "system", "reason"]},
    {"type": "games_rom_imported", "label": "ROM Folder Imported", "icon": "upload", "scope": "games",
     "description": "When a ROM folder import completes", "available": True,
     "has_conditions": True, "condition_fields": ["system"],
     "variables": ["system", "verified", "unverified"]},
    {"type": "games_wishlist_processed", "label": "Games Wishlist Processed", "icon": "check-circle", "scope": "games",
     "description": "When an automatic Games wishlist search finishes", "available": True,
     "variables": ["checked", "grabbed", "not_found", "fulfilled"]},
    {"type": "games_watchlist_scan_completed", "label": "Games Watchlist Scan Done", "icon": "eye", "scope": "games",
     "description": "When the Games watchlist scan finishes matching studios, series, scene and DAT rules", "available": True,
     "variables": ["watches_checked", "matches_found", "wishlisted_new"]},
    {"type": "games_save_backed_up", "label": "Game Saves Backed Up", "icon": "save", "scope": "games",
     "description": "When a scheduled server-side SRAM save backup pass finishes", "available": True,
     "variables": ["backed_up"]},
]


ACTIONS: list[dict] = [
    {"type": "process_wishlist", "label": "Process Wishlist", "icon": "list", "description": "Retry failed downloads from wishlist", "available": True,
     "config_fields": [{"key": "category", "type": "select", "label": "Category", "options": [{"value": "all", "label": "All"}, {"value": "albums", "label": "Albums"}, {"value": "singles", "label": "Singles"}], "default": "all"},
                       {"key": "release_types", "type": "select", "label": "Release types", "options": [{"value": "default", "label": "As set in Settings"}, {"value": "all", "label": "Everything"}, {"value": "watchlist", "label": "My Watchlist rules"}, {"value": "custom", "label": "My Wishlist rules"}], "default": "default"}]},
    {"type": "scan_watchlist", "label": "Scan Watchlist", "icon": "eye", "description": "Check watched artists AND followed labels for new releases", "available": True},
    {"type": "scan_watchlist_podcasts", "label": "Scan Watchlist Podcasts", "icon": "mic", "description": "Check watchlisted podcasts for new episodes and prune expired", "available": True},
    {"type": "audiobook_scan_library", "label": "Scan Audiobook Library", "icon": "headphones",
     "description": "Scan the audiobook folder set in Settings, including books added outside SoulSync. Read tags and sidecars, index local books, and reconcile missing files without changing files on disk.",
     "available": True, "config_fields": [
         {"key": "match_catalog", "type": "checkbox", "label": "Find catalogue matches after scanning", "default": True},
         {"key": "match_batch_size", "type": "number", "label": "Books to match per run", "default": 25, "min": 1, "max": 100},
     ]},
    {"type": "metasync_refresh_charts", "label": "Refresh MetaSync Charts", "icon": "bar-chart", "description": "Fetch the SoulSync network's weekly charts from MetaSync and match them, ready to open. Never syncs or downloads.", "available": True},
    {"type": "refresh_mix_recipes", "label": "Renew Mix Recipes", "icon": "refresh", "description": "Build your mix recipes again now, so any trigger can renew them (a weekday, after a scan, after a sync). Their own schedules keep working too.", "available": True},
    {"type": "refresh_smart_playlists", "label": "Renew Smart Playlists", "icon": "refresh", "description": "Check your smart playlists against your library again now, so any trigger can renew them (after a scan, after a sync, at a time). Songs that stopped fitting leave, ones that fit now come in.", "available": True},
    {"type": "scan_library", "label": "Scan Library", "icon": "refresh", "description": "Trigger media server library scan", "available": True},
    {"type": "refresh_mirrored", "label": "Refresh Mirrored Playlist", "icon": "copy", "description": "Re-fetch playlist from source and update mirror", "available": True,
     "config_fields": [
         {"key": "playlist_id", "type": "mirrored_playlist_select", "label": "Playlist"},
         {"key": "all", "type": "checkbox", "label": "Refresh all mirrored playlists", "default": False},
         _ALL_PROFILES_FIELD,
     ]},
    {"type": "sync_playlist", "label": "Sync Playlist", "icon": "sync", "description": "Sync mirrored playlist to media server", "available": True,
     "config_fields": [
         {"key": "playlist_id", "type": "mirrored_playlist_select", "label": "Playlist"},
         {"key": "all", "type": "checkbox", "label": "Sync all mirrored playlists", "default": False}
     ]},
    {"type": "sync_downloaded_playlists", "label": "Sync Downloaded Playlists", "icon": "sync",
     "description": "Automatically sync playlists whose downloaded batches just finished and were updated in the database",
     "available": True},
    {"type": "discover_playlist", "label": "Identify Playlist Tracks", "icon": "search", "description": "Find official Spotify/iTunes metadata for mirrored playlist tracks", "available": True,
     "config_fields": [
         {"key": "playlist_id", "type": "mirrored_playlist_select", "label": "Playlist"},
         {"key": "all", "type": "checkbox", "label": "Identify all mirrored playlists", "default": False}
     ]},
    {"type": "playlist_pipeline", "label": "Playlist Pipeline", "icon": "rocket",
     "description": "Full lifecycle: refresh → identify → sync → download missing. One automation for the entire flow.",
     "available": True,
     "config_fields": [
         {"key": "playlist_id", "type": "mirrored_playlist_select", "label": "Playlist"},
         {"key": "all", "type": "checkbox", "label": "Process all mirrored playlists", "default": False},
         _ALL_PROFILES_FIELD,
         {"key": "skip_wishlist", "type": "checkbox", "label": "Skip wishlist processing", "default": False},
         {"key": "sync_mode", "type": "select", "label": "Sync mode", "options": _SYNC_MODE_OPTIONS, "default": ""},
     ]},
    {"type": "personalized_pipeline", "label": "Personalized Playlist Pipeline", "icon": "sparkles",
     "description": "Sync personalized / discover-page playlists (Hidden Gems, Time Machine, Fresh Tape, etc.) to your media server + queue missing tracks for download.",
     "available": True,
     "config_fields": [
         {"key": "kinds", "type": "personalized_playlist_select", "label": "Playlists to sync",
          "description": "Multi-select: Hidden Gems, Discovery Shuffle, Time Machine (per decade), Genre playlists, Fresh Tape, The Archives, Seasonal Mix (per season)"},
         {"key": "refresh_first", "type": "checkbox", "label": "Refresh playlists before sync (regenerate snapshots)", "default": False},
         {"key": "skip_wishlist", "type": "checkbox", "label": "Skip wishlist processing", "default": False},
         {"key": "sync_mode", "type": "select", "label": "Sync mode", "options": _SYNC_MODE_OPTIONS, "default": ""},
     ]},
    {"type": "import_lastfm_listening", "label": "Import Last.fm Listening", "icon": "activity",
     "description": "Pull Last.fm scrobbles into SoulSync listening history so Stats and discovery stay current.",
     "available": True,
     "config_fields": [
         {"key": "username", "type": "text", "label": "Username", "placeholder": "Blank = authorized Last.fm user"},
         {"key": "full", "type": "checkbox", "label": "Force full backfill", "default": False},
     ]},
    {"type": "import_listenbrainz_listening", "label": "Import ListenBrainz Listening", "icon": "activity",
     "description": "Pull ListenBrainz / Maloja listens into SoulSync listening history so Stats and discovery stay current.",
     "available": True,
     "config_fields": [
         {"key": "username", "type": "text", "label": "Username", "placeholder": "Blank = authorized user or token user"},
         {"key": "full", "type": "checkbox", "label": "Force full backfill", "default": False},
     ]},
    {"type": "notify_only", "label": "Notify Only", "icon": "bell", "scope": "both", "description": "No action — just send notification", "available": True},
    # Phase 3 actions
    {"type": "start_database_update", "label": "Update Database", "icon": "database",
     "description": "Trigger library database refresh", "available": True,
     "config_fields": [
         {"key": "full_refresh", "type": "checkbox", "label": "Full refresh (slower)", "default": False}
     ]},
    {"type": "run_duplicate_cleaner", "label": "Run Duplicate Cleaner", "icon": "layers",
     "description": "Scan for and remove duplicate files", "available": True},
    {"type": "clear_quarantine", "label": "Clear Quarantine", "icon": "trash",
     "description": "Delete all quarantined files", "available": True},
    {"type": "library_cleanup", "label": "Clear Quarantine + Empty Recycle Bin", "icon": "trash",
     "description": "One sweep for both bins: delete the download quarantine, then empty the recycle bin "
                    "(files deleted by the duplicate cleaner and repair tools). The recycle bin honours the keep "
                    "window set on the Downloads page's Recycle Bin tab; with the window on 'keep forever' it "
                    "empties the whole bin. Either half can be switched off. The seeded 'Weekly Cleanup' "
                    "automation runs this and ships switched off.",
     "available": True,
     "config_fields": [
         {"key": "quarantine", "type": "checkbox", "label": "Clear the download quarantine", "default": True},
         {"key": "recycle_bin", "type": "checkbox", "label": "Empty the recycle bin", "default": True},
     ]},
    {"type": "cleanup_wishlist", "label": "Clean Up Wishlist", "icon": "filter",
     "description": "Remove duplicate/owned tracks from wishlist", "available": True},
    {"type": "update_discovery_pool", "label": "Update Discovery", "icon": "compass",
     "description": "Refresh discovery pool with new tracks", "available": True},
    {"type": "start_quality_scan", "label": "Run Quality Scan", "icon": "bar-chart",
     "description": "Reconcile wishlisted missing tracks and quality upgrade candidates into the Wishlist", "available": True},
    # Library Maintenance from an automation (music twin of video_run_repair_job).
    # The job list is filled from the repair-job registry in blocks_for_scope.
    {"type": "run_repair_job", "label": "Run Maintenance Job", "icon": "tool",
     "description": "Run one Library Maintenance job (or every job switched on in Tools). Findings appear on the Tools page; pair with the 'Maintenance Finding Raised' trigger for alerts.",
     "available": True,
     "config_fields": [
         {"key": "job_id", "type": "select", "label": "Job",
          "options": [{"value": "all", "label": "All enabled jobs"}],
          "default": "all"},
         # #2761: what Fix all safe does. #2789: the types set to fix
         # automatically in Tools (tags and data unless changed), never a
         # decision or a deletion
         {"key": "apply_safe_fixes", "type": "checkbox",
          "label": "Apply the fixes set to Fix automatically in Tools when the scan ends (never deletes)",
          "default": False}]},
    # Native audit proposals now support this action without restoring the
    # retired Quality Upgrade Finder or another automatic wishlist writer.
    {"type": "apply_quality_upgrades", "label": "Apply Quality Upgrades", "icon": "arrow-up-circle",
     "description": "Apply current Quality Profile Audit proposals for tracks already on the Wishlist whose live profile requests upgrades until cutoff. Tracks not on the Wishlist stay for manual review. Enable or run the audit in Library Maintenance first.",
     "available": True,
     "config_fields": [{"key": "limit", "label": "Most per run", "type": "number", "default": 100}]},
    {"type": "check_deezer_signin", "label": "Check Deezer Sign-in", "icon": "key",
     "description": "Ask Deezer whether the ARL still signs in. A dead ARL fires 'Deezer Sign-in Failed'; "
                    "a dropped connection does not. The seeded 'Check Deezer Sign-in' runs this every 6 hours.",
     "available": True, "scope": "music"},
    {"type": "backup_database", "label": "Backup Database", "icon": "save",
     "description": "Create timestamped database backup", "available": True},
    {"type": "refresh_beatport_cache", "label": "Refresh Beatport Cache", "icon": "music",
     "description": "Scrape Beatport homepage and warm the cache", "available": True},
    {"type": "clean_search_history", "label": "Clean Search History", "icon": "trash-2",
     "description": "Remove old searches from Soulseek", "available": True},
    {"type": "clean_completed_downloads", "label": "Clean Completed Downloads", "icon": "check-square",
     "description": "Clear completed downloads and empty directories", "available": True},
    {"type": "seeding_sweep", "label": "Seeding Sweep", "icon": "download",
     "description": "Radarr's seed-until-done tail for music torrents: once a completed torrent grab reaches your seed ratio or seed time goal (Settings → Downloads), remove it from the torrent client — including the client's copy of the file (your imported library copy is separate and never touched). Off until you set a goal. Pair with a half-hourly schedule.", "available": True},
    {"type": "full_cleanup", "label": "Full Cleanup", "icon": "trash",
     "description": "Clear quarantine, download queue, import folder, and search history in one sweep", "available": True},
    {"type": "start_database_update_hourly", "label": "Update Database (Hourly)", "icon": "database",
     "description": "The same incremental server-read on an hourly schedule, so music added to the library by hand (which Plex/Jellyfin/Navidrome index on their own) appears within the hour instead of waiting for the weekly deep scan. Pair with a 1-hour Schedule trigger.", "available": True},
    {"type": "deep_scan_library", "label": "Deep Scan Library", "icon": "search",
     "description": "Full library comparison without losing enrichment data", "available": True},
    {"type": "run_script", "label": "Run Script", "icon": "terminal", "scope": "both",
     "description": "Execute a script from the scripts folder", "available": True},
    {"type": "complete_incomplete_albums", "label": "Complete Incomplete Albums", "icon": "disc",
     "description": "Wishlist the missing tracks of albums you own. The existing Wishlist pipeline handles downloads. Requires Album Completeness to be enabled in Tools.",
     "available": True, "scope": "music",
     "config_fields": [
         {"key": "max_albums", "type": "number", "label": "Maximum albums per run", "default": 3},
         {"key": "target_album_id", "type": "text", "label": "Target Library Album ID (optional)",
          "placeholder": "Native catalogue ID, e.g. lib2:42; blank checks eligible albums"}
     ]},
    {"type": "search_and_download", "label": "Search & Download", "icon": "download",
     "description": "Search for a track and download the best match", "available": True,
     "config_fields": [
         {"key": "query", "type": "text", "label": "Search Query",
          "placeholder": "Artist - Track (leave empty to use trigger's query)"}
     ]},

    # ── Video side (isolated app, shared engine) ──────────────────────────
    # Tagged scope='video' so they appear ONLY on the video automation
    # builder, never the music one. Their handlers bridge into core.video.
    {"type": "video_scan_library", "label": "Scan Video Library", "icon": "refresh", "scope": "video",
     "description": "Read your movie/TV library into SoulSync: your media server is asked to rescan first; with Standalone, SoulSync reads your own folders", "available": True,
     "config_fields": [
         {"key": "mode", "type": "select", "label": "Mode",
          "options": [{"value": "full", "label": "Full (add + refresh)"},
                      {"value": "incremental", "label": "Incremental (recent only)"},
                      {"value": "deep", "label": "Deep (also remove missing)"}],
          "default": "full"},
         {"key": "media_type", "type": "select", "label": "Library",
          "options": [{"value": "all", "label": "Movies + TV"},
                      {"value": "movie", "label": "Movies only"},
                      {"value": "show", "label": "TV only"}],
          "default": "all"}
     ]},
    # Post-download chain actions (two stages, like music's scan_library +
    # start_database_update). Stage 1 nudges the server; stage 2 reads it in.
    {"type": "video_scan_server", "label": "Index New Video Files", "icon": "refresh", "scope": "video",
     "description": "Make sure new downloads are in your library: your media server is asked to index them (skipped when it already has them) and SoulSync waits for it; with Standalone they are already in. Then fires 'Video Library Scan Done'", "available": True,
     "config_fields": [
         {"key": "media_type", "type": "select", "label": "Library",
          "options": [{"value": "all", "label": "Movies + TV"},
                      {"value": "movie", "label": "Movies only"},
                      {"value": "show", "label": "TV only"}],
          "default": "all"},
         {"key": "skip_if_present", "type": "checkbox", "label": "Skip the scan if the server already has the download", "default": True},
         {"key": "probe_grace_minutes", "type": "number", "label": "Give the server's auto-scan this long to ingest first (min)", "default": 2, "min": 0},
         {"key": "max_wait_minutes", "type": "number", "label": "Max wait for scan (min)", "default": 60, "min": 1},
         {"key": "debounce_seconds", "type": "number", "label": "Fallback wait if status unknown (sec)", "default": 120, "min": 10}
     ]},
    {"type": "video_update_database", "label": "Update Video Database", "icon": "database", "scope": "video",
     "description": "Read newly-indexed media from the server into SoulSync (incremental)", "available": True,
     "config_fields": [
         {"key": "mode", "type": "select", "label": "Mode",
          "options": [{"value": "incremental", "label": "Incremental (recent only)"},
                      {"value": "full", "label": "Full (add + refresh)"}],
          "default": "incremental"},
         {"key": "media_type", "type": "select", "label": "Library",
          "options": [{"value": "all", "label": "Movies + TV"},
                      {"value": "movie", "label": "Movies only"},
                      {"value": "show", "label": "TV only"}],
          "default": "all"}
     ]},
    {"type": "video_update_database_hourly", "label": "Update Video Database (Hourly)", "icon": "database", "scope": "video",
     "description": "The same incremental server-read on an hourly schedule, so manual library additions (which Plex auto-scans) appear within the hour instead of waiting for the weekly deep scan. Pair with a 1-hour Schedule trigger.", "available": True},
    # Per-library deep-scan presets (the system 'Auto-Deep Scan TV/Movie Library' run
    # these). Scope + deep mode are baked in by the registration wrapper, so no config
    # fields — drag one in and it just deep-scans that library.
    {"type": "video_deep_scan_tv", "label": "Deep Scan TV Library", "icon": "search", "scope": "video",
     "description": "Full reconcile of the TV library: re-read every show from the server and drop ones it no longer has (a read, NOT a Plex disk-scan; never touches movies)", "available": True},
    {"type": "video_deep_scan_movies", "label": "Deep Scan Movie Library", "icon": "search", "scope": "video",
     "description": "Full reconcile of the Movie library: re-read every movie from the server and drop ones it no longer has (a read, NOT a Plex disk-scan; never touches TV)", "available": True},
    {"type": "video_refresh_airing_schedules", "label": "Refresh Airing TV Schedules", "icon": "calendar", "scope": "video",
     "description": "Re-pull the latest TMDB episode schedules (air dates, stills) for the still-airing shows on your watchlist, so the calendar the airing automation reads is current — newly-announced or rescheduled episodes get picked up instead of being missed. Skips ended/canceled shows. Pair with a daily Schedule a couple hours before the airing run.", "available": True},
    {"type": "video_reenrich_stale", "label": "Refresh Stale Metadata", "icon": "refresh", "scope": "video",
     "description": "Rolling freshness pass: re-pulls the stalest matched movies & shows (oldest first, up to a per-run cap) by their stored TMDB id — so ratings, newly-written overviews, late-arriving art and episode air-dates roll in over time. Refreshing a show cascades its episodes too. Skips anything refreshed within the last month by default (metadata drifts slowly). Gap-fills static fields, overwrites the dynamic ratings, never clobbers your owned data. Pair with a 6-hourly Schedule.", "available": True,
     "config_fields": [
         {"key": "batch_size", "type": "number", "label": "Items per run", "default": 500},
         {"key": "movie_stale_days", "type": "number", "label": "Skip movies refreshed within (days)", "default": 30},
         {"key": "show_stale_days", "type": "number", "label": "Skip shows refreshed within (days)", "default": 30}
     ]},
    {"type": "video_clean_youtube_episodes", "label": "Clean Old YouTube Episodes", "icon": "trash", "scope": "video",
     "description": "Delete downloaded YouTube channel episodes that fall outside each channel's keep window (set per channel via its cog → Keep: e.g. last 30 episodes / last 3–6 months). Removes the video + its sidecars but keeps the history record so it's never re-downloaded. No-op for channels left on 'keep everything' (the default). Playlists are excluded. Pair with a daily Schedule.", "available": True},
    {"type": "video_purge_recycle_bin", "label": "Empty Recycle Bin", "icon": "trash", "scope": "video",
     "description": "Delete recycled files older than the keep window set in Settings, Library Organization. The bin is where every video delete lands (upgrade replaces, YouTube retention, watched cleanup) so this is what actually reclaims the disk. Age is measured from when the file was recycled, not its original date.", "available": True},
    {"type": "video_add_airing_episodes", "label": "Wishlist Aired Episodes", "icon": "calendar", "scope": "video",
     "description": "Sonarr-style: add every episode that aired in the last week (for shows you follow) to the wishlist, once each, skipping ones you already own or stopped monitoring. An episode you remove from the wishlist is not added back. Also tidies the watchlist by dropping shows that have ended/been canceled. Pair with a Schedule every few hours.", "available": True,
     "config_fields": [
         {"key": "prune_ended", "type": "checkbox", "label": "Also remove ended/canceled shows from the watchlist", "default": True}
     ]},
    # ── Watchlist → Wishlist pipeline ────────────────────────────────────────
    # Stage 1 — scans that FILL the wishlist from what you follow.
    {"type": "video_scan_watchlist_people", "label": "Scan Watchlist People", "icon": "users", "scope": "video",
     "description": "For everyone you follow on the watchlist, wishlist every movie they acted in or directed that you don't already own — the whole back catalog plus anything upcoming (kept as 'monitored' until it's released). First run backlogs everything; later runs are fast.", "available": True},
    {"type": "video_scan_watchlist_studios", "label": "Scan Watchlist Studios", "icon": "film", "scope": "video",
     "description": "For every studio you follow (Pixar, A24, Disney…), wishlist every movie it produced that you don't already own — forward from when you followed it plus anything upcoming (kept 'monitored' until released), widened by each studio's lookback window. A settled-films vote floor keeps obscure shorts out; new releases always get through.", "available": True},
    {"type": "video_scan_watchlist_channels", "label": "Scan Watchlist Channels", "icon": "youtube", "scope": "video",
     "description": "For every YouTube channel you follow, wishlist its new long-form uploads (Shorts excluded). Forward-looking from when you followed, plus a safety net that keeps the last N videos current — N is the 'videos to grab' setting on Settings → Library. Pair with a 6-hourly Schedule trigger — channels post at all hours.", "available": True},
    {"type": "video_scan_watchlist_playlists", "label": "Scan Watchlist Playlists", "icon": "list", "scope": "video",
     "description": "For every YouTube playlist you follow, wishlist the newest N (the 'videos to grab' setting on Settings → Library) on the first scan, then only videos newly added to it — the same rule as channels, no whole-list flood. Each playlist becomes its own show in the library (playlist-as-show). Shorts excluded. Pair with a schedule.", "available": True},
    # Stage 2 — processors that DRAIN the wishlist by downloading.
    {"type": "video_process_movie_wishlist", "label": "Process Movie Wishlist", "icon": "download", "scope": "video",
     "description": "Auto-grab your wished, released MOVIES from Soulseek: searches each, picks the best release per your quality profile, and downloads it (the monitor finishes + organises it). Skips unreleased ('monitored') ones and any already downloading. Needs the Movie library folder + slskd set. Pair with an hourly schedule. One run hands at most 'Max downloads per run' items (default 3) to the download clients — the rest stay wishlisted for the next run.", "available": True,
     "config_fields": [
         {"key": "max_concurrent", "type": "number", "label": "Max simultaneous searches", "default": 3, "min": 1},
         {"key": "max_simultaneous_downloads", "type": "number", "label": "Max downloads per run", "default": 3, "min": 1,
          "description": "Caps how many items one drain run hands to the download clients; the rest wait for the next run. Does not affect RSS Sync or manual grabs."}
     ]},
    {"type": "video_process_episode_wishlist", "label": "Process Episode Wishlist", "icon": "download", "scope": "video",
     "description": "Auto-grab your wished EPISODES from Soulseek: searches each, picks the best release per your quality profile, and downloads it. Fed by the 'Wishlist Aired Episodes' scan. Needs the TV library folder + slskd set. Pair with an hourly schedule. One run hands at most 'Max downloads per run' items (default 3) to the download clients — the rest wait for the next run.", "available": True,
     "config_fields": [
         {"key": "max_concurrent", "type": "number", "label": "Max simultaneous searches", "default": 3, "min": 1},
         {"key": "max_simultaneous_downloads", "type": "number", "label": "Max downloads per run", "default": 3, "min": 1,
          "description": "Caps how many items one drain run hands to the download clients; the rest wait for the next run. Does not affect RSS Sync or manual grabs."}
     ]},
    {"type": "player_notify_library", "label": "Player Notifications", "icon": "bell", "scope": "both",
     "description": "Tell each profile what's new for them in the player: new episodes of shows they watch, well-rated films, watchlist titles that arrived, season premieres, new albums from artists they play, and home video memories. Reads only what changed since the last run, so a run is cheap. Each profile picks what it hears in the player's Settings, Notifications. Pair with a 5-minute schedule.", "available": True},
    {"type": "video_rss_sync", "label": "RSS Sync (Instant Grabs)", "icon": "download", "scope": "video",
     "description": "Sonarr-speed acquisition: every few minutes, pull your indexers' newest releases from Prowlarr (one aggregate call, no searching) and instantly grab any that match your wishlist — a wanted episode lands minutes after it's posted instead of at the next hourly drain. Respects your quality profile, upgrade cutoff, blocklist and download mode (needs torrent/usenet enabled + Prowlarr). Pair with a 15-minute schedule. Grabs new feed matches on sight — it is NOT subject to the Process Movie/Episode Wishlist 'Max downloads per run' cap.", "available": True},
    {"type": "video_extto_fresh_refresh", "label": "Refresh Fresh Releases", "icon": "download", "scope": "video",
     "description": "Keep Search \u2192 Fresh Releases warm: pull the EXT.to board, match every release against its own detail page (poster, IMDb id + rating, genres, runtime), and store the result so the tab opens instantly instead of waiting on Cloudflare. Matched releases are cached by release, so an hourly run only pays for what is genuinely new \u2014 the first run is the slow one. The Refresh button on the tab does exactly this on demand. Needs FlareSolverr. Pair with an hourly schedule.", "available": True,
     "config_fields": [
         {"key": "max_new_details", "type": "number", "label": "Max new releases to match per run", "default": 40, "min": 1}
     ]},
    {"type": "video_import_lists", "label": "Sync Import Lists", "icon": "list", "scope": "video",
     "description": "Radarr/Sonarr Import Lists: everything on your configured external lists (TMDB lists, TMDB/IMDb charts, IMDb user lists, your Plex account watchlist) enters acquisition automatically — movies wishlist, shows follow with the list's monitor policy. Only NEW list members are added, so removing something you didn't want never boomerangs back. Configure lists on Settings → Downloads. Pair with a 6-hourly schedule.", "available": True},
    {"type": "video_seeding_sweep", "label": "Seeding Sweep", "icon": "download", "scope": "video",
     "description": "Radarr's seed-until-done tail: once a completed torrent grab reaches your seed ratio or seed time goal (Settings → Downloads), remove it from the torrent client — including the client's copy of the file (your imported library copy is separate and never touched). Off until you set a goal. Pair with a half-hourly schedule.", "available": True},
    {"type": "video_process_youtube_wishlist", "label": "Process YouTube Wishlist", "icon": "download", "scope": "video",
     "description": "Download wished YouTube videos (yt-dlp), organised as a Plex 'TV by date' show (channel/year/date). Queues the WHOLE wishlist — the setting only limits how many download at the same time; each finished one starts the next, so it all drains. A completed download leaves the wishlist. Needs the YouTube library folder set on Settings → Downloads.", "available": True,
     "config_fields": [
         {"key": "max_concurrent", "type": "number", "label": "Max simultaneous downloads", "default": 3, "min": 1}
     ]},
    # Video twins of the music maintenance actions. Distinct action_type (the
    # system seeder keys on action_type, so a shared key would collide with the
    # music row) but the SAME shared handler — the cleanup operates on the common
    # download/search state, so behaviour stays identical. scope='video' keeps
    # them on the video builder only; the music blocks above are untouched.
    {"type": "video_clean_search_history", "label": "Clean Search History", "icon": "trash-2", "scope": "video",
     "description": "Remove old searches from Soulseek", "available": True},
    {"type": "video_clean_completed_downloads", "label": "Clean Completed Downloads", "icon": "check-square", "scope": "video",
     "description": "Clear completed downloads and empty directories", "available": True},
    {"type": "video_full_cleanup", "label": "Full Cleanup", "icon": "trash", "scope": "video",
     "description": "Clear quarantine, download queue, import folder, and search history in one sweep", "available": True},
    # Custom (NOT a shared handler): backs up video_library.db, not the music DB.
    {"type": "video_backup_database", "label": "Backup Database", "icon": "save", "scope": "video",
     "description": "Create a timestamped backup of the video library database", "available": True},
    # Studio pipelines — previously system-seeded ONLY (handlers existed with no
    # block). Unlocked so users can chain them (e.g. Video Database Updated →
    # Apply Overlays → Discord).
    {"type": "video_apply_overlays", "label": "Apply Overlays", "icon": "image", "scope": "video",
     "description": "Render + push your enabled overlay templates onto server artwork (the same pass the nightly 'Auto-Update Overlays' runs)", "available": True},
    {"type": "video_sync_collections", "label": "Sync Collections", "icon": "layers", "scope": "video",
     "description": "Resolve + push every enabled collection to the server (the same pass the nightly 'Sync Collections' runs)", "available": True},
    {"type": "video_clean_plex_images", "label": "Clean Up Plex Images", "icon": "trash-2", "scope": "video",
     "description": "Clear Plex's stale cached artwork so replaced posters/overlays actually show", "available": True},
    # Library Maintenance from an automation — chain repair after scans, or put
    # a job on a custom cadence beyond the Tools-page interval.
    {"type": "video_run_repair_job", "label": "Run Maintenance Job", "icon": "tool", "scope": "video",
     "description": "Force-run one Library Maintenance job (or every enabled job that's due). Findings appear on the Tools page; pair with the 'Maintenance Finding Raised' trigger for alerts.", "available": True,
     "config_fields": [
         {"key": "job_id", "type": "select", "label": "Job",
          "options": [{"value": "all", "label": "All enabled jobs"},
                      {"value": "missing_episodes", "label": "Missing Episodes"},
                      {"value": "movie_collections", "label": "Complete the Collection"},
                      {"value": "quality_upgrade", "label": "Quality Upgrade"},
                      {"value": "broken_files", "label": "Broken Files"},
                      {"value": "metadata_gaps", "label": "Metadata Gaps"},
                      {"value": "duplicate_movies", "label": "Duplicates"},
                      {"value": "wishlist_audit", "label": "Wishlist Audit"},
                      {"value": "youtube_ghosts", "label": "YouTube Ghost Files"},
                      {"value": "youtube_broken_files", "label": "YouTube Broken Files"},
                      {"value": "watched_cleanup", "label": "Watched Cleanup"},
                      {"value": "shelf_life", "label": "Shelf Life"},
                      {"value": "naming_conformance", "label": "Naming Conformance"},
                      {"value": "missing_subtitles", "label": "Missing Subtitles"}],
          "default": "all"}
     ]},
    # ── Games side (scope='games') ──
    {"type": "games_process_wishlist", "label": "Process Games Wishlist", "icon": "download", "scope": "games",
     "description": "Search Prowlarr (Torrent/Usenet) and Soulseek in Download Hierarchy order for monitored wishlisted games, extract cartridge sets, and hash-verify every file against DATs before filing.", "available": True,
     "config_fields": [
         {"key": "system", "type": "text", "label": "System filter (optional)", "placeholder": "Blank = all systems, or e.g. snes, ps2"}
     ]},
    {"type": "games_clean_wishlist", "label": "Clean Up Games Wishlist", "icon": "filter", "scope": "games",
     "description": "Remove owned and fulfilled games from the Games Wishlist (and optionally prune stale not-found entries).", "available": True,
     "config_fields": [
         {"key": "remove_not_found", "type": "checkbox", "label": "Also remove stale not-found entries", "default": False},
         {"key": "max_not_found_days", "type": "number", "label": "Stale threshold (days)", "default": 30, "min": 1},
     ]},
    {"type": "games_scan_watchlist", "label": "Scan Games Watchlist", "icon": "eye", "scope": "games",
     "description": "Scan watched developers, publishers, series, scene watches, and DAT rules, automatically wishlisting missing catalog titles.", "available": True,
     "config_fields": [
         {"key": "system", "type": "text", "label": "System filter (optional)", "placeholder": "Blank = all systems, or e.g. psx, gba"}
     ]},
    {"type": "games_seeding_sweep", "label": "Games Seeding Sweep", "icon": "download", "scope": "games",
     "description": "Release completed game torrents (including extracted cartridge set packs) once they meet your seed ratio or seed time goals.", "available": True},
    {"type": "games_clean_downloads", "label": "Clean Up Game Downloads", "icon": "check-square", "scope": "games",
     "description": "Take finished game downloads off the Downloads list once they're older than a few days. A release that failed the check is kept hidden, so it's never grabbed again; a torrent still seeding stays.", "available": True,
     "config_fields": [
         {"key": "older_than_days", "type": "number", "label": "Older than (days)", "default": 7, "min": 0}
     ]},
    {"type": "games_backup_saves", "label": "Backup Game Saves", "icon": "save", "scope": "games",
     "description": "Create timestamped server-side SRAM save backups for all games with save files.", "available": True},
    {"type": "games_sync_dats", "label": "Sync Game Catalogs (DATs)", "icon": "refresh", "scope": "games",
     "description": "Fetch fresh No-Intro and Redump catalogs, so new dumps and corrected entries are known to the library. One console failing never stops the rest.", "available": True,
     "config_fields": [
         {"key": "system", "type": "text", "label": "System filter (optional)", "placeholder": "Blank = every console, or e.g. snes, psx"},
         {"key": "refresh", "type": "checkbox", "label": "Fetch fresh catalogs, not only missing ones", "default": True},
     ]},
    {"type": "games_audit_health", "label": "Games Library Health Audit", "icon": "tool", "scope": "games",
     "description": "Verify filed ROM hashes for bit-rot / drift and check required BIOS files across systems.", "available": True},
]


NOTIFICATIONS: list[dict] = [
    {"type": "discord_webhook", "label": "Discord Webhook", "icon": "message", "scope": "both", "description": "Send a Discord notification", "available": True,
     "variables": list(BASE_VARIABLES)},
    {"type": "pushbullet", "label": "Pushbullet", "icon": "push", "scope": "both", "description": "Push notification to phone/desktop", "available": True,
     "variables": list(BASE_VARIABLES)},
    {"type": "telegram", "label": "Telegram", "icon": "message", "scope": "both", "description": "Send a Telegram message", "available": True,
     "variables": list(BASE_VARIABLES)},
    {"type": "ntfy", "label": "ntfy", "icon": "push", "scope": "both", "description": "Publish to an ntfy topic", "available": True,
     "variables": list(BASE_VARIABLES)},
    {"type": "gotify", "label": "Gotify", "icon": "push", "scope": "both", "description": "Send a message to your Gotify server", "available": True,
     "variables": list(BASE_VARIABLES)},
    {"type": "webhook", "label": "Webhook (POST)", "icon": "globe", "scope": "both", "description": "Send a POST request to any URL", "available": True,
     "variables": list(BASE_VARIABLES)},
    # Signal fire action
    {"type": "fire_signal", "label": "Fire Signal", "icon": "zap", "scope": "both",
     "description": "Fire a signal that other automations can listen for", "available": True,
     "config_fields": [
         {"key": "signal_name", "type": "signal_input", "label": "Signal Name"}
     ]},
    # Run script then-action
    {"type": "run_script", "label": "Run Script", "icon": "terminal", "scope": "both",
     "description": "Execute a script after the action completes", "available": True,
     "config_fields": [
         {"key": "script_name", "type": "script_select", "label": "Script"}
     ]},
]


def _in_scope(block: dict, scope: str) -> bool:
    """A block belongs to ``scope`` if it's generic (``"both"``) or tagged for
    that side. Untagged blocks default to ``"music"`` (the original behaviour),
    so the video builder never picks up music-only blocks by accident."""
    s = block.get("scope", "music")
    return s == "both" or s == scope


# Which drawer of the builder palette a block belongs in.
#
# The sidebar was three flat, unsearchable lists — 45 triggers and 52 actions,
# every one a full-width row. Finding "Playlist Synced" meant scrolling past
# twenty other triggers.
#
# Rules rather than 100 hand-written entries: ORDER MATTERS, first match wins,
# and the whole taxonomy stays readable in one screen. A type that matches
# nothing lands in "Other", which is visible rather than silent —
# tests/test_automation_block_categories.py fails if anything ends up there.
_CATEGORY_RULES: list[tuple[str, tuple[str, ...]]] = [
    # Exact-ish first: these would otherwise be caught by a keyword below.
    ("Timing", ("schedule", "daily_time", "weekly_time", "monthly_time", "app_started")),
    ("External", ("signal_received", "webhook_received", "fire_signal")),
    ("Notify", ("discord_webhook", "pushbullet", "telegram", "ntfy", "gotify", "webhook", "notify_only")),
    ("Advanced", ("run_script",)),
    # Then keywords, most specific first.
    ("Maintenance", ("repair", "duplicate", "quality", "cleanup", "clean_", "_clean",
                     "expired", "backup", "backed_up", "cache", "overlays", "plex_images", "audit",
                     # emptying the recycle bin is cleanup; the EXT.to fresh-board
                     # refresh is a cache warmer (same family as refresh_beatport_cache)
                     "recycle", "extto_fresh")),
    ("Wishlist", ("wishlist",)),
    ("Watchlist", ("watchlist", "author", "new_release")),
    ("Playlists", ("playlist", "mirrored", "discover", "collections", "personalized", "mix_recipes",
                   # MetaSync's SIN charts arrive as playlists
                   "metasync")),
    ("Downloads", ("download", "grab", "batch", "import", "rss", "seeding", "deezer_signin", "soulseek_logged",
                   "quarantine", "request", "search_and", "upgrade")),
    ("Library", ("scan", "database", "library", "enrich", "airing", "retag", "youtube", "issue",
                 # the games side's DAT catalogs
                 "sync_dats",
                 # filling out albums you already own (#1711)
                 "incomplete_albums")),
]


def block_category(block_type: str) -> str:
    """The palette drawer a block sits in. Unknown types are grouped, not hidden."""
    name = block_type or ""
    for category, needles in _CATEGORY_RULES:
        if any(needle in name for needle in needles):
            return category
    return "Other"


#: Drawer order in the sidebar — timing first because every automation starts
#: with "when", then the things people automate most.
CATEGORY_ORDER = [
    "Timing", "Downloads", "Library", "Playlists", "Wishlist", "Watchlist",
    "Maintenance", "External", "Notify", "Advanced", "Other",
]


def _repair_job_options() -> list[dict]:
    """Every registered music maintenance job, for the Run Maintenance Job picker.

    Read from the registry rather than typed out, so a new job is selectable
    the day it ships. Falls back to "All" alone if the jobs can't be imported.
    """
    options = [{"value": "all", "label": "All enabled jobs"}]
    try:
        from core.repair_jobs import get_all_jobs
        jobs = sorted(get_all_jobs().values(), key=lambda job: job.display_name.lower())
        options += [{"value": job.job_id, "label": job.display_name} for job in jobs]
    except Exception as exc:                                # noqa: BLE001
        logger.debug("Could not load repair-job options: %s", exc)
    return options


def _with_live_options(block: dict) -> dict:
    if block.get("type") != "run_repair_job":
        return block
    fields = [dict(field, options=_repair_job_options()) if field.get("key") == "job_id" else field
              for field in block.get("config_fields", [])]
    return {**block, "config_fields": fields}


def blocks_for_scope(scope: str = "music") -> dict:
    """Return the trigger/action/notification lists filtered to one side.

    ``scope="music"`` reproduces the pre-scope behaviour (everything except
    video-only blocks); ``scope="video"`` returns generic + video-only blocks.

    Each block is copied with a ``category`` so the builder can group the
    palette without re-deriving the taxonomy in JavaScript — one source of
    truth, and the video builder gets it for free.
    """
    def _tagged(blocks):
        return [{**_with_live_options(b), "category": block_category(b.get("type", ""))}
                for b in blocks if _in_scope(b, scope)]

    triggers, actions, notifications = _tagged(TRIGGERS), _tagged(ACTIONS), _tagged(NOTIFICATIONS)
    # what each {variable} means, one catalogue for both sides
    # (core/notify/variables.py), for the builder's variable help
    names = list(BASE_VARIABLES)
    for b in triggers + actions + notifications:
        for v in b.get("variables") or []:
            if v not in names:
                names.append(v)
    return {
        "triggers": triggers,
        "actions": actions,
        "notifications": notifications,
        "category_order": CATEGORY_ORDER,
        "variable_help": {n: CATALOGUE.get(n, "") for n in names},
    }
