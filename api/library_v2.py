"""Library Manager v2 — UI-facing API (native catalogue, Lidarr-style).

Routes are mounted directly on the Flask ``app`` under ``/api/library/v2/*``.

Design notes:
- **Artwork is media-server-independent.** Image URLs returned here point at the
  local ``/api/library/v2/artwork/<kind>/<id>`` endpoint, which resolves art from the
  files' own embedded covers (or metadata providers) and caches it on local disk —
  never from Plex/Jellyfin/Navidrome (see ``core/library2/artwork.py``).
- **Monitoring mirrors the existing systems.** Toggling an artist's monitor flag
  also adds/removes it from the WATCHLIST; an album/single/track monitor mirrors to
  the WISHLIST — via internal DB calls, so existing scan/auto-download keeps working.

Registered from ``web_server.py`` via ``register_library_v2_routes(app, ...)``.
"""

from __future__ import annotations

from core.connect.device_access import device_playback

import functools
import json
import os
import uuid
import sqlite3
import threading
import time
from contextlib import closing
from typing import Any, Callable, Dict, List, Optional

from flask import has_request_context, jsonify, make_response, request, send_file

from core.library2 import ADMIN_PROFILE_ID
from core.library2 import bootstrap as lib2_bootstrap
from core.library2.job_registry import JobAlreadyRunning, JobRegistry
# Every background job this page starts runs under the library the request is
# looking at (#1199): a ContextVar does not cross a thread start, so without
# this a job for someone's own library would answer from the shared one.
from core.library_scope import carrying_scope
from core.permissions import requires, signed_in
from utils.logging_config import get_logger

logger = get_logger("api.library_v2")


def _fail(error: Any, status: Any = 400):
    return jsonify({"success": False, "error": error}), status


# In-process import job state (single library, single job at a time).
_import_lock = threading.Lock()
_import_state: Dict[str, Any] = {"running": False, "stage": None, "current": 0,
                                 "total": 0, "stats": None, "error": None,
                                 "finished_at": None}

# Artwork is deliberately not part of the import's completion boundary.  Its
# own state keeps the UI informed while the already-materialized library is
# queryable.  A separate lock makes start/status snapshots coherent.
_artwork_cache_lock = threading.Lock()
_artwork_cache_state: Dict[str, Any] = {
    "running": False,
    "current": 0,
    "total": 0,
    "stats": None,
    "error": None,
    "started_at": None,
    "finished_at": None,
}

# Background jobs are independent by opaque id. Duplicate kinds serialize;
# monitor/upgrade/retag may run concurrently without overwriting each other.
_job_registry = JobRegistry()

# the integrity report runs as a job: how long a request waits for it before
# answering 202, and how long a finished report is served again
_INTEGRITY_REPORT_WAIT_S = 1.5
_INTEGRITY_REPORT_FRESH_S = 60 * 60

# A11: how long lib2_write_tags waits out an already-running "retag" job
# (most commonly its own just-triggered cover-embed background job, see
# lib2_album_art_apply) before falling back to a 409. Module-level so tests
# can shrink it instead of a real multi-second sleep.
_RETAG_CONFLICT_WAIT_SECONDS = 10.0
_RETAG_CONFLICT_POLL_SECONDS = 0.2

_MONITOR_TABLES = {"artists": "lib2_artists", "albums": "lib2_albums", "tracks": "lib2_tracks"}
# the switcher's per-library file counts: {database path: (monotonic time, {owner: n})}
_scope_file_counts: Dict[str, Any] = {}

# E-13: the writes a profile with a library of its own may make in it -- wishing
# (monitoring, Automatic Search, bookmarking from discovery), never changing
# files or shared metadata. Flask endpoint names of the routes below.
_OWN_LIBRARY_WISH_ENDPOINTS = frozenset({
    "lib2_set_monitored",
    # a release MusicBrainz announced: filed in the catalogue, then wished for
    "lib2_release_calendar_want",
    "lib2_bulk_monitor",
    "lib2_scoped_search",
    # Enhance Quality: monitor the picked upgrades, then the scoped search
    "lib2_enhance_quality",
    "lib2_discovery_artist",
    "lib2_discovery_album",
    "lib2_discovery_track",
    # a missing album slot becomes a track row so it can be monitored
    "lib2_materialize_missing_track",
    # "All Releases" of an artist in the library: browsable, unmonitored
    # catalogue rows -- what a wish is made from, no file touched
    "lib2_discography_refresh",
    # an artist's watchlist settings: the caller's own watchlist row (3.6.1's
    # /api/watchlist/artist/<id>/config); the shared monitor_new_items column
    # stays the admin's (the route drops it for anyone else)
    "lib2_artist_settings",
})
# Wishes that start a download right away, not just a wishlist entry.
_DOWNLOADING_ENDPOINTS = frozenset({"lib2_scoped_search", "lib2_enhance_quality"})

# Writes that touch files and nothing every library shares: a profile with a
# library of its own may run them on files that are all its own (3.6.1 let
# every profile tag and loudness-tag). Catalogue rows (matches, metadata
# fills) stay the admin's: one row serves every library.
_OWN_LIBRARY_FILE_ENDPOINTS = frozenset({
    "lib2_track_file_tags_edit",
    "lib2_album_replaygain",
    "lib2_track_replaygain",
    "lib2_write_tags",
})
_PROFILE_TABLES = {"artists": "lib2_artists", "albums": "lib2_albums", "tracks": "lib2_tracks"}

# A track is "consolidated away" when it deliberately has no file while its
# canonical duplicate partner (either link direction) owns one — the user just
# moved/deduped it. Bulk re-monitor paths must not re-want those, or the
# pipeline would immediately re-download the variant the user removed.
_NOT_CONSOLIDATED_SQL = """
    NOT (
        NOT EXISTS(SELECT 1 FROM lib2_track_files tf
                   WHERE tf.track_id = lib2_tracks.id
                     AND tf.path IS NOT NULL AND tf.path <> ''
                     AND COALESCE(tf.file_state,'active')
                         NOT IN ('missing_confirmed','deleted'))
        AND EXISTS(
            SELECT 1 FROM lib2_tracks o
            JOIN lib2_track_files otf ON otf.track_id = o.id
                 AND otf.path IS NOT NULL AND otf.path <> ''
                 AND COALESCE(otf.file_state,'active')
                     NOT IN ('missing_confirmed','deleted')
            WHERE o.id = lib2_tracks.canonical_track_id
               OR o.canonical_track_id = lib2_tracks.id
        )
    )
"""


def _lib2_has_catalogue_rows(database: Any) -> bool:
    """Does lib2 actually hold a catalogue right now?

    `lib2_bootstrap_state` records what the LAST import claimed; this asks the
    catalogue itself.  Anything that empties the tables without clearing the
    state row (the DB-reset procedure, a killed finalize, iss29-A01's
    marked-done-imported-nothing) leaves the two disagreeing, and a guard that
    trusts the claim alone locks the user out of the only repair they have.

    Artists, not tracks: a library whose files are all gone is still a
    catalogue, and re-importing it is exactly what the guard exists to refuse.
    Unreadable/absent tables answer False, which only ever costs a refusal.
    """
    try:
        conn = database._get_connection()
    except Exception as exc:  # noqa: BLE001 - a guard must never 500
        logger.debug("lib2 row probe could not open a connection: %s", exc)
        return False
    try:
        return conn.execute("SELECT 1 FROM lib2_artists LIMIT 1").fetchone() is not None
    except Exception as exc:  # noqa: BLE001 - missing table on a fresh install
        logger.debug("lib2 row probe failed: %s", exc)
        return False
    finally:
        conn.close()


def _artwork_cache_snapshot() -> Dict[str, Any]:
    with _artwork_cache_lock:
        return dict(_artwork_cache_state)


def _reset_artwork_cache_state() -> None:
    with _artwork_cache_lock:
        _artwork_cache_state.update(
            running=False,
            current=0,
            total=0,
            stats=None,
            error=None,
            started_at=None,
            finished_at=None,
        )


def start_artwork_precache(get_database: Callable[[], Any], config_manager: Any) -> bool:
    """Public entry point for callers outside the request path.

    The automatic migration (web_server's bootstrap autostart) finishes with
    the same artwork stage the manual Import button triggers, and reports into
    the same state, so ``/api/library/v2/import/status`` describes both.
    """
    return _start_artwork_cache(get_database, config_manager)


def _start_artwork_cache(get_database: Callable[[], Any], config_manager: Any) -> bool:
    """Start the non-critical artwork stage without extending import time."""
    with _artwork_cache_lock:
        if _artwork_cache_state["running"]:
            return False
        _artwork_cache_state.update(
            running=True,
            current=0,
            total=0,
            stats=None,
            error=None,
            started_at=time.time(),
            finished_at=None,
        )

    def _run() -> None:
        def _progress(_stage, current, total):
            with _artwork_cache_lock:
                _artwork_cache_state.update(current=current, total=total)

        try:
            from core.library2.artwork import precache_all_artwork
            stats = precache_all_artwork(
                get_database(), config_manager, progress=_progress
            )
            with _artwork_cache_lock:
                _artwork_cache_state["stats"] = stats
        except Exception as exc:  # noqa: BLE001
            logger.warning("Library background artwork cache failed: %s", exc)
            with _artwork_cache_lock:
                _artwork_cache_state["error"] = str(exc)
        finally:
            with _artwork_cache_lock:
                _artwork_cache_state.update(
                    running=False,
                    finished_at=time.time(),
                )

    try:
        threading.Thread(target=carrying_scope(_run), name="lib2-artwork-cache", daemon=True).start()
    except Exception as exc:  # noqa: BLE001 - optional presentation worker
        logger.warning("Could not start Library artwork cache worker: %s", exc)
        with _artwork_cache_lock:
            _artwork_cache_state.update(
                running=False,
                error=str(exc),
                finished_at=time.time(),
            )
        return False
    return True


def register_library_v2_routes(app, *, get_database: Callable[[], Any],
                               config_get: Callable[..., Any],
                               config_manager: Any = None,
                               profile_id_getter: Optional[Callable[[], int]] = None,
                               profile_page_allowed_getter:
                                   Optional[Callable[[str], bool]] = None,
                               acquisition_runtime_getter: Optional[Callable[..., Any]] = None,
                               acquisition_search_adapters_getter: Optional[Callable[..., Any]] = None,
                               acquisition_async_runner: Optional[Callable[..., Any]] = None,
                               acquisition_submission_adapter_getter: Optional[Callable[..., Any]] = None,
                               run_enrichment: Optional[Callable[..., Dict[str, Any]]] = None,
                               scoped_wishlist_search_dispatcher:
                                   Optional[Callable[[List[str], int], Dict[str, Any]]] = None,
                               scoped_track_search_dispatcher:
                                   Optional[Callable[[List[Dict[str, Any]], int], Dict[str, Any]]] = None,
                               configured_match_services_getter:
                                   Optional[Callable[[], Any]] = None,
                               live_artist_stats_getter:
                                   Optional[Callable[[str], Optional[Dict[str, Any]]]] = None,
                               make_context_key: Optional[Callable[[str, str], str]] = None,
                               get_cached_transfer_data:
                                   Optional[Callable[[], Dict[str, Any]]] = None,
                               acquisition_reconciliation_runner:
                                   Optional[Callable[..., Dict[str, Any]]] = None,
                               integrity_report_runner:
                                   Optional[Callable[..., Dict[str, Any]]] = None,
                               repair_worker_getter: Optional[Callable[[], Any]] = None,
                               sync_tracks_to_server_fn=None,
                               media_server_engine_getter=None,
                               use_file_import_fn=None,
                               media_scan_fn=None,
                               ) -> None:
    """Attach the Library v2 routes to ``app``.

    ``get_database`` → shared ``MusicDatabase``; ``config_get(key, default)`` reads
    config; ``config_manager`` is passed to the artwork/path resolver;
    ``profile_id_getter`` resolves the active profile (defaults to 1).
    ``run_enrichment(service, entity_type, legacy_id, name, artist_name) -> dict``
    delegates to ``web_server._run_single_enrichment`` (the same per-provider
    workers the legacy Enhanced View's Enrich dropdown uses) — injected rather
    than imported to avoid a circular import back into ``web_server.py``.
    ``scoped_wishlist_search_dispatcher(wishlist_track_ids, profile_id) -> {"success", "batch_id"?, "error"?}``
    submits a manual wishlist batch scoped to exactly those ids (same
    executors/pools ``/api/wishlist/download_missing`` uses) — the scoped
    Automatic Search endpoint (C1) hands it the ids currently wanted in an
    artist/album scope after mirroring them fresh into the wishlist.
    Injected for the same circular-import reason as ``run_enrichment``.
    ``scoped_track_search_dispatcher(track_payloads, profile_id)`` submits a
    transient direct-track batch through the same workers without creating a
    Wishlist row. It powers a one-shot track Automatic Search, including for
    an unmonitored track.
    ``configured_match_services_getter() -> set[str]`` — service ids from
    ``core.library2.match_status.SERVICES`` actually configured on this
    instance right now (A8), same "configured" flags the Settings
    enrichment-status cards show. ``None``/omitted means "assume all
    available" (match-status chips carry no availability signal).
    ``live_artist_stats_getter(spotify_id) -> {"followers", "popularity"} | None``
    — the same on-demand single-artist Spotify lookup the legacy
    ``/api/watchlist/artist/<id>/config`` endpoint already does (§52.5/§56.2);
    injected for the same circular-import reason as ``run_enrichment``.
    ``None``/omitted means the settings response carries no ``artist_stats``.
    ``make_context_key(username, filename) -> str`` and
    ``get_cached_transfer_data() -> dict`` are the same helpers
    ``/api/downloads/status`` uses to read live slskd/streaming transfer
    progress — injected (rather than imported) for the same circular-import
    reason, powering the read-only queue-status endpoint (docs §73/I6).
    Either omitted means that endpoint reports no in-flight status.
    """

    def _page_allowed() -> bool:
        # the real app answers from the profile's permissions (the library
        # page needs the music side too); a bare test app from its getter
        from core.permissions import can, enforcing
        if enforcing() and has_request_context():
            return can(None, "music.library")
        if profile_page_allowed_getter is None:
            return True
        try:
            return bool(profile_page_allowed_getter("library"))
        except Exception as exc:  # noqa: BLE001 - fail closed on auth lookup errors
            logger.warning("Library profile permission lookup failed: %s", exc)
            return False

    def _guard():
        # Library v2 is always enabled; the profile's page permission is the gate.
        if not _page_allowed():
            return _fail("Library access is not allowed for this profile", 403)
        # ADR-01 (admin-only): Library v2 has exactly ONE authoritative user
        # intent — the admin profile (profiles.id = 1). Mutations from any
        # other profile are rejected outright, not silently ignored: the lib2
        # monitored columns are global, so a non-admin write would overwrite
        # the admin's state and mirror into the wrong profile's wishlist
        # (audit P0-02). Other profiles keep read access.
        if request.method not in ("GET", "HEAD", "OPTIONS") \
                and not _is_admin():
            # E-13: a profile with a library of its own may WISH in it --
            # monitor, Automatic Search, bookmark from discovery -- and those
            # writes land on its own intent rows (`_intent_profile`), never on
            # the admin's. Everything that changes files or shared metadata
            # stays with the admin.
            if request.endpoint in _OWN_LIBRARY_WISH_ENDPOINTS and _can_wish():
                # #2209: an artist on the watchlist is the Watchlist's, so a
                # profile without that part gets no follow from here either
                if _is_watchlist_write() and not _may_watch():
                    from core.permissions import refusal
                    return refusal("music.watchlist")
                # a search downloads: a household member who asks first
                # wishes (their wishlist becomes requests) but never grabs
                if request.endpoint in _DOWNLOADING_ENDPOINTS and not _may_download():
                    return _fail("Your profile asks before downloading: add it to your "
                                 "Wishlist and an admin approves the request", 403)
                return _named_row_hidden()
            if (request.endpoint in _OWN_LIBRARY_FILE_ENDPOINTS and _wishes_in_own()
                    and _touches_only_own_files()):
                return _named_row_hidden()
            if request.endpoint == "lib2_update_ui_preferences" and _own_preferences_only():
                return None
            return _fail("Library changes require the admin profile", 403)
        # E-06: for a profile, another library's row does not exist -- its
        # page, its tags, its history alike
        return _named_row_hidden()

    def _own_preferences_only() -> bool:
        """A profile's own layout (its artist toolbar) is its to change; the
        shared table layout stays the admin's."""
        from core.library2.ui_preferences import PROFILE_SECTIONS
        body = request.get_json(silent=True)
        return isinstance(body, dict) and bool(body) and set(body) <= PROFILE_SECTIONS

    def _resolve_merged_ids(kwargs):
        """A merged release group or track answers under its survivor on
        every route, so a page opened before a catalogue merge keeps working."""
        named = [key for key in ("album_id", "track_id") if key in kwargs]
        if named:
            from core.library2.catalogue_identity import resolve_native_id
            with closing(_conn()) as conn:
                for key in named:
                    kwargs[key] = request.view_args[key] = resolve_native_id(conn, key[:-3], kwargs[key])

    def _route(rule, **options):
        """``app.route`` for an endpoint that ``_guard`` answers first."""
        def register(view):
            @functools.wraps(view)
            def guarded(*args, **kwargs):
                _resolve_merged_ids(kwargs)
                return _guard() or view(*args, **kwargs)
            # declared for the route inventory: the library page. writes are
            # narrowed further by _guard (admin, or wishing in your own library)
            return app.route(rule, **options)(requires("music.library")(guarded))
        return register

    def _named_row_hidden():
        """A 404 when the route names a row outside the caller's library, else
        None. The row is named by <entity>/<eid>, track_id, album_id or
        artist_id; anything else (discovery's provider rows, jobs) is not ours
        to hide."""
        args = request.view_args or {}
        if "eid" in args:
            entity, entity_id = str(args.get("entity") or "").rstrip("s"), args["eid"]
        else:
            entity, entity_id = next(((e, args[f"{e}_id"]) for e in ("track", "album", "artist")
                                      if f"{e}_id" in args), ("", None))
        if entity not in ("artist", "album", "track") or _is_admin():
            return None
        with closing(_conn()) as conn:
            hidden = _hidden_from_caller(conn, entity, int(entity_id))
            restricted = False
            if hidden:
                try:
                    restricted = _rules_hide(conn, entity, int(entity_id))
                except Exception:  # noqa: BLE001
                    restricted = False
        if restricted:
            # the kids guard's own answer (api/content_guard._restricted), so
            # the apps show "not on this profile", not a missing page
            return jsonify({"success": False, "error": "restricted", "restricted": True}), 403
        if hidden:
            return _fail(f"{entity.capitalize()} not found", 404)
        return None

    def _rules_hide(conn, entity: str, entity_id: int) -> bool:
        """hardening #1: does the profile's explicit rule hide this row? on
        every route that names the row (its page, versions, files alike).
        only the explicit rule: the library scope is entity_visible's, and a
        member may open catalogue rows it doesn't own. a row that isn't there
        isn't hidden: the route answers not found itself"""
        from core.profile_visibility import explicit_hidden
        return bool(explicit_hidden(entity, [entity_id], music_conn=conn))

    def _hidden_from_caller(conn, entity: str, entity_id: int) -> bool:
        """Is this row outside every library the caller may look at? (E-06)

        An admin can switch to any library, so nothing is hidden from them. A
        profile sees the library it reads and nothing else -- asking for
        another library's artist by id answers exactly as if it did not
        exist, which it does not, for them."""
        if _is_admin():
            return False
        try:
            from core.library2.sql_util import entity_visible
            if not entity_visible(conn, entity, entity_id):
                return True
            return _rules_hide(conn, entity, entity_id)
        except Exception as exc:  # noqa: BLE001
            # third #1062 review G03-7: fail closed. answering "visible" opened
            # every own library's pages to every profile on any bug here
            # (3.6.1's scope lived in the SQL, so a failure was a 500)
            logger.warning("scope visibility check failed for %s %s: %s", entity, entity_id, exc,
                           exc_info=True)
            return True

    def _touches_only_own_files() -> bool:
        """Every live file this file-write would touch belongs to the caller.
        False when it names no file, or any file of another library."""
        args = request.view_args or {}
        with closing(_conn()) as conn:
            if "track_id" in args:
                track_ids = [int(args["track_id"])]
            elif "album_id" in args:
                track_ids = [r[0] for r in conn.execute(
                    "SELECT id FROM lib2_tracks WHERE album_id=?", (int(args["album_id"]),))]
            else:
                body = request.get_json(silent=True) or {}
                raw = body.get("track_ids") if isinstance(body, dict) else None
                if not isinstance(raw, list) or not raw or any(
                        isinstance(t, bool) or not isinstance(t, int) for t in raw):
                    return False
                track_ids = raw
            if not track_ids:
                return False
            row = conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN owner_profile_id = ? THEN 1 ELSE 0 END)"
                "  FROM lib2_track_files"
                " WHERE track_id IN (SELECT value FROM json_each(?))"
                "   AND COALESCE(file_state,'active') NOT IN ('deleted','missing_confirmed')",
                (int(_profile()), json.dumps([int(t) for t in track_ids]))).fetchone()
        total, own = int(row[0] or 0), int(row[1] or 0)
        return total > 0 and own == total

    def _wishes_in_own() -> bool:
        """E-13: a non-admin wishing in a library of its own"""
        from core.library_scope import wishes_in_own_library
        return wishes_in_own_library(_profile(), get_database())

    def _can_wish() -> bool:
        """May the caller monitor (watch, wishlist) in the library it reads?
        The admin anywhere; a profile in a library of its own; and a
        household member in the shared library, on their own watchlist and
        wishlist (``intent_profile_id``), as 3.6.1 had it."""
        if _is_admin():
            return True
        if _wishes_in_own():
            return True
        from core.library2.sql_util import shared_library_member
        return shared_library_member() is not None

    def _is_watchlist_write() -> bool:
        """#2209: does this write follow or unfollow an artist (their watchlist
        row), rather than wish for releases or tracks?"""
        endpoint = request.endpoint
        if endpoint == "lib2_set_monitored":
            return (request.view_args or {}).get("entity") == "artists"
        if endpoint == "lib2_artist_settings":
            return request.method != "GET"
        if endpoint == "lib2_discovery_artist":
            body = request.get_json(silent=True)
            return request.method == "POST" and isinstance(body, dict) and bool(body.get("monitored"))
        return False

    def _may_watch() -> bool:
        """may the caller use the Watchlist (music.watchlist)? the admin always;
        a member when their permissions give them the Watchlist page (#2209)"""
        if _is_admin():
            return True
        try:
            from core.permissions import can, enforcing
            return can(None, "music.watchlist") if enforcing() and has_request_context() else True
        except Exception:  # noqa: BLE001 - unreadable map: no watchlist
            return False

    def _may_download() -> bool:
        """may the caller start a download (not just a request)?"""
        if _is_admin():
            return True
        try:
            # review 4 R4-D-6: a profile that no longer exists (a stale
            # session) is no profile, not one allowed to download
            profile = get_database().get_profile(_profile())
            if not (profile and profile.get("can_download", 1)):
                return False
            # music.get under the policy and the music side (#2166)
            from core.permissions import can, enforcing
            return can(None, "music.get", "download") if enforcing() and has_request_context() else True
        except Exception:  # noqa: BLE001 - unreadable profile: a request, never a grab
            return False

    def _conn():
        return get_database()._get_connection()

    def _artwork_url(kind: str, entity_id: int) -> str:
        """The stable artwork endpoint, cache-busted with the cache file's own
        mtime (A2). The endpoint is served with an ``immutable`` 7-day
        Cache-Control on a URL that's otherwise stable, so a fresh cover pick
        (which rewrites the cache file, changing its mtime) needs a changed
        URL to ever reach the browser — invalidating React-Query alone only
        clears the app's own cache, not the HTTP cache.

        perf25-01: the version comes from a cached directory snapshot, not from
        one ``stat()`` per row — a 75-artist page must not put 75 syscalls on
        the request thread just to describe images that are already cached."""
        from core.library2.artwork import artwork_version
        version = artwork_version(get_database(), kind, int(entity_id))
        suffix = f"?v={version}" if version else ""
        return f"/api/library/v2/artwork/{kind}/{int(entity_id)}{suffix}"

    from core.metadata.artist_image import is_placeholder_artist_image as _is_placeholder_image

    def _apply_artwork_urls(data: Any, kind: str, *, prefer_remote: bool = False) -> Any:
        """Point a serialized entity's ``image_url`` at the local artwork endpoint.

        ldp-07: the provider CDN url the catalogue already stores survives as
        ``remote_image_url`` instead of being thrown away here. The client
        paints it while a cold local build is still pending, which is the
        entire reason the legacy artist page felt faster — it never routed
        cover art through the server at all.

        ``prefer_remote`` (user decision, issues §28.6 question 2) keeps the
        CDN url as the *primary* url for entities we deliberately do not cache
        locally: a pure discography row nobody owns or monitors. Browsing an
        artist's full back catalogue must not fill the managed artwork cache
        with hundreds of releases the user never asked for."""
        if isinstance(data, dict) and "id" in data:
            remote = data.get("image_url")
            if not (isinstance(remote, str) and remote.startswith(("http://", "https://"))):
                remote = None
            elif _is_placeholder_image(remote):
                # a provider's "no photo" silhouette is not a stand-in worth painting
                remote = None
            data["remote_image_url"] = remote
            if not (prefer_remote and remote):
                data["image_url"] = _artwork_url(kind, data["id"])
        return data

    def _is_uncached_discography_row(entry: Any) -> bool:
        """A release that exists only as provider metadata (never imported,
        never monitored) — the one case that stays remote-only (ldp-07)."""
        return (isinstance(entry, dict)
                and entry.get("origin") == "discography"
                and not entry.get("monitored"))

    def _is_listed_only(entry: Any) -> bool:
        """A release a provider lists and nobody has a song of here."""
        return entry.get("origin") == "discography" and not entry.get("tracks_present")

    def _profile() -> int:
        try:
            return int(profile_id_getter()) if profile_id_getter else 1
        except Exception as exc:  # noqa: BLE001
            # G03-7: an unreadable profile is nobody, never the admin
            logger.warning("Library: could not read the calling profile: %s", exc)
            return 0

    def _intent_profile() -> int:
        """The profile whose intent a mutation on this page writes.

        Reads on this page resolve intent through the selected scope
        (`intent_profile_id`), so writes have to use the same answer. Writing
        under `_profile()` instead meant a monitor toggle made while viewing
        another directory was stored against the shared library and
        disappeared on the next refresh.
        """
        try:
            from core.library2.sql_util import intent_profile_id
            return int(intent_profile_id())
        except Exception:  # noqa: BLE001 - fall back to the caller
            return _profile()

    def _shared_intent() -> bool:
        """Does a monitor write here speak for the SHARED library?

        The ``monitored`` columns on lib2_artists/albums/tracks are one global
        compatibility flag, and they are the shared library's (the admin's)
        intent (Guide §2.6). A write for someone's own library -- an admin
        working in it, or its owner (E-13) -- records that profile's rule and
        wanted projection and leaves the global flag alone, or the shared
        library would start showing another library's monitoring.
        """
        return _intent_profile() == ADMIN_PROFILE_ID

    def _is_admin() -> bool:
        """Is the CALLER an admin? Not "is the caller profile 1".

        ADR-01 gives Library v2 one authoritative intent, stored under
        ADMIN_PROFILE_ID. That is a row key and stays 1. Who may *write* it is
        a different question, and since upstream made a second profile a real
        admin (profiles.is_admin) a literal `_profile() == 1` handed that
        admin the page and a 403 behind every button.
        """
        try:
            from core.profile_context import is_admin_profile
            # the INJECTED database, never the app-wide singleton: these routes
            # are wired with one on purpose, and the tests wire a different one
            return is_admin_profile(_profile(), database=get_database())
        except Exception:  # noqa: BLE001 - an unreadable profile is not an admin
            return _profile() == ADMIN_PROFILE_ID

    def _acquisition_search_adapters(criteria):
        if acquisition_search_adapters_getter:
            return tuple(acquisition_search_adapters_getter(criteria) or ())
        from core.acquisition.prowlarr_adapter import default_usenet_search_adapter
        return (default_usenet_search_adapter(),)

    def _run_acquisition_async(coro):
        if acquisition_async_runner:
            return acquisition_async_runner(coro)
        from utils.async_helpers import run_async
        return run_async(coro)

    def _acquisition_submission_adapter(source: str):
        if acquisition_submission_adapter_getter:
            return acquisition_submission_adapter_getter(source)
        if source == "usenet":
            from core.acquisition.submission import UsenetSubmissionAdapter
            return UsenetSubmissionAdapter()
        return None

    # -- read endpoints -------------------------------------------------------

    @_route("/api/library/v2/scopes")
    def lib2_scopes():
        """Which libraries the caller may look at, and which one they are on.

        `switchable` is what the shell keys the header switcher off: it is
        false unless the caller is an admin AND at least one profile keeps a
        library of its own, so a single-library install renders exactly what
        it rendered before and a plain profile never sees a control it cannot
        use (E-05, E-11). `target` is where a download started now would land,
        which the pages show next to their download buttons.
        """
        from core.library_scope import (
            current_library_scope, own_library_ids, owner_for_new_file,
        )

        owners = []
        live = own_library_ids()
        if live:
            try:
                owners = [p for p in (get_database().get_own_library_profiles() or [])
                          if int(p["id"]) in live]
            except Exception as exc:  # noqa: BLE001 - no list, no switcher
                logger.debug("own-library profiles unavailable: %s", exc)
        admin = _is_admin()
        switchable = bool(admin and owners)
        files: Dict[Any, int] = {}
        if switchable:
            # decoration, and a full pass over the files table: asked once a
            # minute at most, not on every page the shell draws
            cache_key = str(get_database().database_path)
            cached = _scope_file_counts.get(cache_key)
            if cached and time.monotonic() - cached[0] < 60:
                files = dict(cached[1])
            else:
                conn = _conn()
                try:
                    for owner, count in conn.execute(
                            "SELECT owner_profile_id, COUNT(*) FROM lib2_track_files"
                            " WHERE COALESCE(file_state,'active')='active'"
                            "   AND path IS NOT NULL AND path<>''"
                            " GROUP BY owner_profile_id"):
                        files[owner] = int(count)
                    _scope_file_counts[cache_key] = (time.monotonic(), dict(files))
                except Exception as exc:  # noqa: BLE001 - counts are decoration
                    logger.debug("library file counts unavailable: %s", exc)
                finally:
                    conn.close()
        from core.imports.paths import library_root_for_profile, shared_transfer_root
        options = [{"id": "shared", "name": "Shared library",
                    "root": shared_transfer_root(), "files": files.get(None, 0)}]
        options += [{"id": str(p["id"]), "name": p["name"],
                     "root": library_root_for_profile(p["id"], announce=False) or p.get("root"),
                     "files": files.get(int(p["id"]), 0)}
                    for p in owners]
        if switchable:
            options.append({"id": "all", "name": "All libraries",
                            "files": sum(files.values())})
        current = current_library_scope()
        target_owner = owner_for_new_file(_profile())

        def _name(pid):
            if pid is None:
                return "Shared library"
            for p in owners:
                if int(p["id"]) == int(pid):
                    return f"{p['name']}'s library"
            try:
                return f"{(get_database().get_profile(int(pid)) or {}).get('name') or 'Own'}'s library"
            except Exception:  # noqa: BLE001 - a name is decoration
                return "Own library"

        return jsonify({
            "success": True,
            "switchable": switchable,
            "current": ("all" if current is None
                        else "shared" if current == "shared" else str(current)),
            "current_name": ("All libraries" if current is None
                             else _name(None if current == "shared" else current)),
            "target": "shared" if target_owner is None else str(target_owner),
            "target_name": _name(target_owner),
            # anything to tell apart at all: an own library exists, or the
            # caller reads one (a profile of its own sees its name)
            "separated": bool(live),
            "options": options if switchable else [],
        })

    @_route("/api/library/v2/scope", methods=["POST"])
    def lib2_set_scope():
        """Point this session's library page at one directory.

        Admin only, and it is more than a view filter: what is selected is also
        where a grab started from this page lands (E-04). Storing it in the
        session rather than a query parameter keeps it out of shared links and
        makes it survive the page changes a download goes through.
        """
        from core.library_scope import SCOPE_PARKED, SESSION_KEY

        if SCOPE_PARKED:
            return _fail("Own libraries are not available in this build yet.")
        if not _is_admin():
            return _fail("Switching libraries requires an admin profile", 403)
        body = request.get_json(silent=True) or {}
        wanted = str(body.get("scope") or "").strip()
        from core.library_scope import own_library_ids
        live = own_library_ids()
        allowed = ({"shared", "all"} | {str(pid) for pid in live}) if live else set()
        if wanted not in allowed:
            return _fail("Unknown library")
        from flask import session
        session[SESSION_KEY] = wanted
        return jsonify({"success": True, "scope": wanted})

    @app.route("/api/library/v2/enabled")
    @signed_in
    def lib2_enabled():
        # iss29-C10: `_guard` rejects every mutating request from a non-admin
        # profile (P0-02 — the lib2 monitored columns are global), but this
        # endpoint never said so, so a read-only profile was offered the whole
        # toolbar and each button answered 403 on click. Publishing the same
        # predicate the guard uses lets the UI render what the profile can
        # actually do.
        return jsonify({
            "success": True,
            # Library v2 is always enabled; what actually varies is whether
            # THIS profile may see the page.
            "enabled": _page_allowed(),
            "can_write": _is_admin(),
            # E-13: monitor/search in a library of one's own
            "can_wish": _can_wish(),
            # #2209: following artists is the Watchlist's (music.watchlist)
            "can_watch": _can_wish() and _may_watch(),
            # a wish that downloads right away (Automatic Search) needs this
            "can_download": _may_download(),
            # a grab for a library track straight from its Interactive Search
            # (the server's profile_may_grab: the admin, or a profile in a
            # library of its own); everyone else grabs through the inspector
            "can_grab": _is_admin() or _wishes_in_own(),
            # #2210: writing tags and ReplayGain into files: the admin, or a
            # profile in a library of its own on its own files (the routes
            # check every file); a member of the shared library never
            "can_tag": _is_admin() or _wishes_in_own(),
        })

    # -- acquisition requests / decisions (Phase 4) -------------------------

    @_route("/api/library/v2/acquisition/requests", methods=["POST"])
    def lib2_create_acquisition_request():
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or "").strip().lower()
        idempotency_key = str(body.get("idempotency_key") or "").strip()
        try:
            entity_id = int(body.get("entity_id"))
        except (TypeError, ValueError):
            return _fail("entity_id must be an integer")
        if body.get("search_options") not in (None, {}):
            return _fail("search_options are server-managed")
        conn = _conn()
        try:
            from core.acquisition import ensure_acquisition_schema
            from core.acquisition.catalog import (
                resolve_entity_quality_profile,
                resolve_public_request_search_options,
            )
            from core.acquisition.requests import create_request, transition_request
            ensure_acquisition_schema(conn)
            search_options = resolve_public_request_search_options(
                conn, scope, entity_id)
            quality_profile_id = resolve_entity_quality_profile(
                conn, scope, entity_id, search_options=search_options)
            acquisition_request, created = create_request(
                conn,
                profile_id=ADMIN_PROFILE_ID,
                scope=scope,
                entity_id=entity_id,
                quality_profile_id=quality_profile_id,
                trigger="manual",
                idempotency_key=idempotency_key,
                search_options=search_options,
            )
            if created:
                acquisition_request = transition_request(
                    conn, acquisition_request.id, "searching",
                    expected_status="pending", increment_attempts=True)
                from core.acquisition.history import record_history_event
                record_history_event(
                    conn,
                    "request_created",
                    request_id=acquisition_request.id,
                    payload={
                        "scope": acquisition_request.scope,
                        "entity_id": acquisition_request.entity_id,
                        "quality_profile_id": acquisition_request.quality_profile_id,
                        "trigger": acquisition_request.trigger,
                    },
                )
            conn.commit()
            return jsonify({
                "success": True,
                "created": created,
                "request": acquisition_request.to_dict(),
            }), 201 if created else 200
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route("/api/library/v2/acquisition/requests/<request_id>")
    def lib2_get_acquisition_request(request_id):
        with closing(_conn()) as conn:
            from core.acquisition.requests import get_request
            acquisition_request = get_request(conn, request_id)
            if acquisition_request is None:
                return _fail("Request not found", 404)
            if acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            return jsonify({"success": True, "request": acquisition_request.to_dict()})

    @_route("/api/library/v2/acquisition/requests/<request_id>/history")
    def lib2_get_acquisition_history(request_id):
        try:
            limit = int(request.args.get("limit", 200))
        except (TypeError, ValueError):
            return _fail("limit must be an integer between 1 and 1000")
        if not 1 <= limit <= 1000:
            return _fail("limit must be an integer between 1 and 1000")
        conn = _conn()
        try:
            from core.acquisition.history import list_history_events
            from core.acquisition.requests import get_request
            acquisition_request = get_request(conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            events = list_history_events(
                conn, request_id=request_id, limit=limit)
            return jsonify({
                "success": True,
                "events": [event.to_public_dict() for event in events],
            })
        except ValueError as exc:
            return _fail(str(exc))
        finally:
            conn.close()

    @_route(
        "/api/library/v2/acquisition/requests/<request_id>/retry",
        methods=["POST"],
    )
    def lib2_retry_acquisition_request(request_id):
        conn = _conn()
        try:
            from core.acquisition.requests import get_request
            from core.acquisition.workflow import retry_acquisition_request
            acquisition_request = get_request(conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            retried = retry_acquisition_request(conn, request_id)
            conn.commit()
            return jsonify({"success": True, "request": retried.to_dict()})
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc), 409)
        finally:
            conn.close()

    @_route("/api/library/v2/acquisition/blocklist")
    def lib2_get_acquisition_blocklist():
        with closing(_conn()) as conn:
            from core.acquisition.blocklist import list_blocklist_entries
            entries = list_blocklist_entries(conn)
            return jsonify({
                "success": True,
                "entries": [entry.to_public_dict() for entry in entries],
            })

    @_route(
        "/api/library/v2/acquisition/blocklist/<entry_id>",
        methods=["DELETE"],
    )
    def lib2_delete_acquisition_blocklist_entry(entry_id):
        conn = _conn()
        try:
            from core.acquisition.blocklist import unblock_candidate
            entry, changed = unblock_candidate(
                conn, entry_id, actor_profile_id=ADMIN_PROFILE_ID)
            conn.commit()
            return jsonify({
                "success": True,
                "changed": changed,
                "entry": entry.to_public_dict(),
            })
        except KeyError:
            conn.rollback()
            return _fail("Blocklist entry not found", 404)
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route("/api/library/v2/acquisition/requests/<request_id>/candidates")
    def lib2_get_acquisition_candidates(request_id):
        with closing(_conn()) as conn:
            from core.acquisition.candidates import list_request_candidates
            from core.acquisition.decisions import latest_decision_run
            from core.acquisition.requests import get_request
            acquisition_request = get_request(conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            payload = []
            for candidate in list_request_candidates(conn, request_id):
                decision = latest_decision_run(conn, candidate.id)
                payload.append({
                    **candidate.to_public_dict(),
                    "decision_run_id": decision.id if decision else None,
                    "decision": decision.decision.to_public_dict() if decision else None,
                })
            return jsonify({"success": True, "candidates": payload})

    @_route(
        "/api/library/v2/acquisition/requests/<request_id>/evaluate",
        methods=["POST"],
    )
    def lib2_evaluate_acquisition_request(request_id):
        conn = _conn()
        try:
            from core.acquisition.catalog import resolve_request_context
            from core.acquisition.eligibility_gate import RuntimeContext
            from core.acquisition.requests import get_request
            from core.acquisition.workflow import evaluate_request_candidates
            acquisition_request = get_request(conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            automatic = acquisition_request.trigger != "manual"
            catalog, policy = resolve_request_context(
                conn, acquisition_request, config_get=config_get)
            runtime = (
                acquisition_runtime_getter(acquisition_request)
                if acquisition_runtime_getter else RuntimeContext()
            )
            if not isinstance(runtime, RuntimeContext):
                raise ValueError("acquisition runtime provider returned an invalid context")
            result = evaluate_request_candidates(
                conn,
                request_id,
                catalog=catalog,
                runtime=runtime,
                policy=policy,
                automatic=automatic,
            )
            conn.commit()
            return jsonify({"success": True, **result.to_public_dict()})
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route(
        "/api/library/v2/acquisition/requests/<request_id>/grab",
        methods=["POST"],
    )
    def lib2_grab_acquisition_candidate(request_id):
        """Persist intent first, then submit to the external client."""
        body = request.get_json(silent=True) or {}
        candidate_id = str(body.get("candidate_id") or "").strip()
        if not candidate_id:
            return _fail("candidate_id is required")
        force = body.get("force", False)
        if not isinstance(force, bool):
            return _fail("force must be a boolean")

        prepare_conn = _conn()
        try:
            import uuid

            from core.acquisition.catalog import resolve_request_context
            from core.acquisition.eligibility_gate import RuntimeContext
            from core.acquisition.grabs import (
                find_request_candidate_grab,
                public_grab,
            )
            from core.acquisition.requests import get_request
            from core.acquisition.workflow import prepare_candidate_grab
            acquisition_request = get_request(prepare_conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            # ACQ-01: scope idempotency to the request's CURRENT attempt. A
            # repeated call inside one attempt still gets the same grab (so a
            # double-click cannot submit twice); an explicitly retried request
            # is no longer handed the previous attempt's failed grab as a
            # success with nothing submitted.
            existing = find_request_candidate_grab(
                prepare_conn, request_id, candidate_id,
                request_attempt=int(acquisition_request.attempts or 0))
            if existing is not None:
                return jsonify({
                    "success": True,
                    "created": False,
                    "grab": public_grab(existing),
                })
            catalog, policy = resolve_request_context(
                prepare_conn, acquisition_request, config_get=config_get)
            runtime = (
                acquisition_runtime_getter(acquisition_request)
                if acquisition_runtime_getter else RuntimeContext()
            )
            if not isinstance(runtime, RuntimeContext):
                raise ValueError("acquisition runtime provider returned an invalid context")
            prepared = prepare_candidate_grab(
                prepare_conn,
                request_id,
                candidate_id,
                download_id="acq-" + str(uuid.uuid4()),
                catalog=catalog,
                runtime=runtime,
                policy=policy,
                profile_id=ADMIN_PROFILE_ID,
                force=force,
                is_admin=True,
            )
            prepare_conn.commit()
        except ValueError as exc:
            prepare_conn.rollback()
            return _fail(str(exc), 409)
        finally:
            prepare_conn.close()

        from core.acquisition.submission import (
            SubmissionError,
            record_external_submission,
            record_submission_started,
            record_uncertain_submission,
        )
        adapter = _acquisition_submission_adapter(prepared.candidate.source)
        if adapter is None or str(getattr(adapter, "source", "")) != prepared.candidate.source:
            submission_error = SubmissionError(
                "No submission adapter is available for this candidate source")
        else:
            # ACQ-03: durably record that the submission is being handed to the
            # client BEFORE the network call. A crash inside `add_nzb` runs no
            # exception handler, so without this the row looks identical to one
            # that never left the process — and the restart cleanup declared it
            # certainly failed while the transfer was still running.
            started_conn = _conn()
            try:
                record_submission_started(started_conn, prepared)
                started_conn.commit()
            except Exception as exc:  # noqa: BLE001 - never block on the marker
                started_conn.rollback()
                logger.warning(
                    "Could not record the start of an acquisition submission: %s", exc)
            finally:
                started_conn.close()
            try:
                submission = _run_acquisition_async(adapter.submit(prepared))
                submission_error = None
            except SubmissionError as exc:
                submission_error = exc
            except Exception as exc:  # noqa: BLE001 - accepted remotely is possible
                from core.acquisition.search_contract import safe_external_error
                submission_error = SubmissionError(
                    f"External submission outcome is unknown: {safe_external_error(exc)}",
                    uncertain=True,
                )

        if submission_error is not None:
            outcome_conn = _conn()
            try:
                from core.acquisition.grabs import get_grab, public_grab
                if submission_error.uncertain:
                    grab = record_uncertain_submission(
                        outcome_conn, prepared, str(submission_error))
                    outcome_conn.commit()
                    return jsonify({
                        "success": True,
                        "created": True,
                        "submission_status": "unknown",
                        "grab": public_grab(grab),
                    }), 202
                from core.acquisition.workflow import record_grab_outcome
                record_grab_outcome(
                    outcome_conn,
                    prepared.download_id,
                    completed=False,
                    error=str(submission_error),
                    failure_kind=submission_error.failure_kind,
                )
                grab = get_grab(outcome_conn, prepared.download_id)
                outcome_conn.commit()
                return jsonify({
                    "success": False,
                    "error": str(submission_error),
                    "created": True,
                    "submission_status": "failed",
                    "grab": public_grab(grab),
                }), 502
            except Exception:
                outcome_conn.rollback()
                raise
            finally:
                outcome_conn.close()

        submit_conn = _conn()
        try:
            from core.acquisition.grabs import public_grab
            grab = record_external_submission(
                submit_conn, prepared, submission)
            submit_conn.commit()
        except Exception as exc:  # noqa: BLE001 - external job may already exist
            submit_conn.rollback()
            from core.acquisition.search_contract import safe_external_error
            safe_error = safe_external_error(exc)
            with closing(_conn()) as recovery_conn:
                grab = record_uncertain_submission(
                    recovery_conn,
                    prepared,
                    f"External job accepted but correlation persistence failed: {safe_error}",
                )
                recovery_conn.commit()
            return jsonify({
                "success": True,
                "created": True,
                "submission_status": "unknown",
                "grab": public_grab(grab),
            }), 202
        finally:
            submit_conn.close()

        monitor_attached = True
        try:
            adapter.start_monitor(prepared, submission)
        except Exception as exc:  # noqa: BLE001 - persisted job is restart-adoptable
            monitor_attached = False
            logger.warning(
                "Acquisition monitor attach failed for %s: %s",
                prepared.download_id,
                exc,
            )
        return jsonify({
            "success": True,
            "created": True,
            "submission_status": "queued",
            "monitor_attached": monitor_attached,
            "grab": public_grab(grab),
        }), 202

    @_route("/api/library/v2/acquisition/grabs/<download_id>")
    def lib2_get_acquisition_grab(download_id):
        with closing(_conn()) as conn:
            from core.acquisition.grabs import get_grab, public_grab
            from core.acquisition.requests import get_request
            grab = get_grab(conn, download_id)
            if grab is None or not grab.get("acquisition_request_id"):
                return _fail("Grab not found", 404)
            acquisition_request = get_request(
                conn, grab["acquisition_request_id"])
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Grab not found", 404)
            return jsonify({"success": True, "grab": public_grab(grab)})

    # -- acquisition import review; filesystem paths remain server-only -----

    def _owned_import(conn, import_id):
        from core.acquisition.imports import get_import
        from core.acquisition.requests import get_request
        record = get_import(conn, import_id)
        if record is None:
            return None, None
        owner = get_request(conn, record.request_id)
        if owner is None or owner.profile_id != ADMIN_PROFILE_ID:
            return None, None
        return record, owner

    def _expected_import_tracks(conn, record, owner):
        from core.acquisition.bundle_matching import load_expected_tracks

        return load_expected_tracks(
            conn,
            record.expected_scope,
            record.expected_entity_id,
            search_options=owner.search_options,
        )

    def _public_import_detail(record, expected=()):
        quarantined = [
            {
                "relative_path": item.get("relative_path"),
                "track_id": item.get("track_id"),
                "trigger": item.get("trigger"),
                "reason": item.get("reason"),
            }
            for item in record.result.get("quarantined", [])
            if isinstance(item, dict)
        ]
        return {
            **record.to_public_dict(),
            "inventory": [dict(item) for item in record.inventory],
            "matches": [dict(item) for item in record.matches],
            "rejections": [dict(item) for item in record.rejections],
            "expected_tracks": [item.to_dict() for item in expected],
            "processed_count": len(record.result.get("processed", [])),
            "quarantined_count": len(quarantined),
            "quarantined": quarantined,
        }

    @_route("/api/library/v2/acquisition/imports")
    def lib2_list_acquisition_imports():
        with closing(_conn()) as conn:
            from core.acquisition.imports import list_open_imports
            records = list_open_imports(conn)
            return jsonify({
                "success": True,
                "imports": [record.to_public_dict() for record in records],
            })

    @_route("/api/library/v2/acquisition/path-health")
    def lib2_acquisition_path_health():
        from core.acquisition.path_health import (
            inspect_mapping_configuration,
            inspect_reported_path,
        )
        with closing(_conn()) as conn:
            from core.acquisition.grabs import get_grab
            from core.acquisition.imports import list_open_imports
            imports = []
            for record in list_open_imports(conn):
                grab = get_grab(conn, record.download_id) or {}
                imports.append({
                    "import_id": record.id,
                    "request_id": record.request_id,
                    "source": grab.get("source"),
                    "import_status": record.status,
                    **inspect_reported_path(
                        record.output_path,
                        config_get=config_get,
                    ).to_public_dict(),
                })
            return jsonify({
                "success": True,
                "mappings": inspect_mapping_configuration(
                    config_get).to_public_dict(),
                "imports": imports,
            })

    @_route("/api/library/v2/acquisition/correlation-coverage")
    def lib2_acquisition_correlation_coverage():
        try:
            days = int(request.args.get("days", 7))
        except (TypeError, ValueError):
            return _fail("days must be an integer between 1 and 90")
        with closing(_conn()) as conn:
            from core.acquisition.correlation_coverage import (
                correlation_coverage_summary,
            )
            from core.acquisition.manual_grab import (
                CORRELATION_ENFORCEMENT_KEY,
            )
            try:
                coverage = correlation_coverage_summary(conn, days=days)
            except ValueError as exc:
                return _fail(str(exc))
            return jsonify({
                "success": True,
                "enforcement_key": CORRELATION_ENFORCEMENT_KEY,
                "enforced": config_get(
                    CORRELATION_ENFORCEMENT_KEY, False) is True,
                "coverage": coverage,
            })

    @_route("/api/library/v2/acquisition/imports/<import_id>")
    def lib2_get_acquisition_import(import_id):
        with closing(_conn()) as conn:
            record, owner = _owned_import(conn, import_id)
            if record is None:
                return _fail("Import not found", 404)
            expected = _expected_import_tracks(conn, record, owner)
            return jsonify({
                "success": True,
                "import": _public_import_detail(record, expected),
            })

    @_route(
        "/api/library/v2/acquisition/imports/<import_id>/resolve",
        methods=["POST"],
    )
    def lib2_resolve_acquisition_import(import_id):
        assignments = (request.get_json(silent=True) or {}).get("assignments")
        if not isinstance(assignments, list):
            return _fail("assignments must be a list")
        conn = _conn()
        try:
            from core.acquisition.bundle_matching import build_manual_matches
            from core.acquisition.imports import record_manual_resolution
            record, owner = _owned_import(conn, import_id)
            if record is None:
                return _fail("Import not found", 404)
            expected = _expected_import_tracks(conn, record, owner)
            matches = build_manual_matches(record, expected, assignments)
            updated = record_manual_resolution(conn, record.id, matches)
            conn.commit()
            return jsonify({
                "success": True,
                "import": _public_import_detail(updated, expected),
            })
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route(
        "/api/library/v2/acquisition/imports/<import_id>/rescan",
        methods=["POST"],
    )
    def lib2_rescan_acquisition_import(import_id):
        with closing(_conn()) as conn:
            record, owner = _owned_import(conn, import_id)
            if record is None:
                return _fail("Import not found", 404)
            if record.status not in {"pending", "matching", "needs_review"}:
                return _fail(f"Import cannot be rescanned while {record.status}", 409)
            output_path = record.output_path

        from core.acquisition.bundle_inventory import collect_bundle_inventory
        inventory = collect_bundle_inventory(output_path, config_get=config_get)
        if not inventory.ok:
            return jsonify({
                "success": False,
                "error": inventory.error or "Bundle is not readable",
                "status": inventory.status,
            }), 409
        conn = _conn()
        try:
            from core.acquisition.imports import record_inventory_result
            record, _owner = _owned_import(conn, import_id)
            if record is None:
                return _fail("Import not found", 404)
            updated = record_inventory_result(
                conn,
                record.id,
                [item.to_dict() for item in inventory.files],
                resolved_path=inventory.resolved_path,
            )
            conn.commit()
            expected = _expected_import_tracks(conn, updated, owner)
            return jsonify({
                "success": True,
                "import": _public_import_detail(updated, expected),
            })
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route(
        "/api/library/v2/acquisition/imports/<import_id>/resume",
        methods=["POST"],
    )
    def lib2_resume_acquisition_import(import_id):
        """Advance a reviewed/rescanned import through the shared pipeline.

        This is deliberately explicit for the review UI: a failed browser
        request can be retried safely, while the durable import row remains
        the source of truth across refreshes and restarts.
        """
        with closing(_conn()) as conn:
            record, _owner = _owned_import(conn, import_id)
            if record is None:
                return _fail("Import not found", 404)
            if record.status == "needs_review":
                return _fail("Resolve all assignments before resuming the import", 409)
            if record.status not in {"pending", "matching", "importing"}:
                return _fail(f"Import cannot be resumed while {record.status}", 409)

        from core.acquisition.import_pipeline import advance_import

        outcome = advance_import(
            get_database()._get_connection,
            import_id,
            config_get=config_get,
        )
        with closing(_conn()) as conn:
            updated, owner = _owned_import(conn, import_id)
            if updated is None:
                return _fail("Import not found", 404)
            expected = _expected_import_tracks(conn, updated, owner)
            return jsonify({
                "success": True,
                "outcome": outcome,
                "import": _public_import_detail(updated, expected),
            })

    @_route(
        "/api/library/v2/acquisition/requests/<request_id>/search",
        methods=["POST"],
    )
    def lib2_search_acquisition_request(request_id):
        """Search configured sources without holding a database transaction."""

        read_conn = _conn()
        try:
            from core.acquisition.catalog import (
                load_effective_policy,
                resolve_catalog_context,
            )
            from core.acquisition.requests import get_request
            from core.acquisition.search_contract import build_search_criteria
            acquisition_request = get_request(read_conn, request_id)
            if acquisition_request is None or acquisition_request.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            if acquisition_request.status != "searching":
                return _fail(f"Request cannot be searched while {acquisition_request.status}", 409)
            # Reuse the album-page loader for track and release requests.
            # Server-owned relations supply the album; browser fields cannot
            # redirect this catalogue operation to a different release.
            from core.acquisition.catalog import resolve_public_request_search_options
            scope = acquisition_request.scope
            if scope == 'upgrade':
                scope = acquisition_request.search_options.get('entity_type')
            if scope in ('release_group', 'release_edition', 'recording'):
                options = resolve_public_request_search_options(
                    read_conn, scope, acquisition_request.entity_id)
                album_id = options.get('release_group_id')
                if album_id:
                    from core.library2.completeness import load_album_catalogue
                    load_album_catalogue(get_database(), config_manager, read_conn,
                                         album_id, inherit_monitoring=False,
                                         services=(configured_match_services_getter()
                                                   if configured_match_services_getter else None))
            criteria = build_search_criteria(
                acquisition_request,
                resolve_catalog_context(read_conn, acquisition_request),
            )
            acquisition_policy = load_effective_policy(
                read_conn,
                acquisition_request.quality_profile_id,
                config_get=config_get,
            )
        except ValueError as exc:
            return _fail(str(exc))
        finally:
            read_conn.close()

        try:
            from core.acquisition.search_service import collect_search_results
            collection = _run_acquisition_async(collect_search_results(
                criteria,
                _acquisition_search_adapters(criteria),
                timeout_seconds=float(config_get(
                    "acquisition.search_timeout_seconds", 30.0)),
                source_policy=acquisition_policy.source_policy,
            ))
        except Exception as exc:  # noqa: BLE001 - external source boundary
            from core.acquisition.search_contract import safe_external_error
            error = safe_external_error(exc)
            logger.warning("Acquisition search setup failed for %s: %s", request_id, error)
            collection = None

        searched_sources = (
            [item for item in collection.outcomes if item.status == "searched"]
            if collection else []
        )
        if not searched_sources:
            error = (
                "No configured compatible acquisition source"
                if collection is not None and not any(
                    item.status == "failed" for item in collection.outcomes)
                else "All compatible acquisition source searches failed"
            )
            write_conn = _conn()
            try:
                from core.acquisition.requests import get_request, transition_request
                current = get_request(write_conn, request_id)
                if current is None or current.profile_id != ADMIN_PROFILE_ID:
                    return _fail("Request not found", 404)
                if current.status != "searching":
                    return _fail("Request changed while sources were being searched", 409)
                current = transition_request(
                    write_conn,
                    current.id,
                    "failed",
                    expected_status="searching",
                    error=error,
                )
                from core.acquisition.history import record_history_event
                record_history_event(
                    write_conn,
                    "search_failed",
                    request_id=current.id,
                    reason_code="sources_unavailable",
                    message=error,
                    payload=(
                        collection.to_public_dict() if collection else {
                            "candidate_count": 0,
                            "sources": [],
                        }
                    ),
                )
                write_conn.commit()
                payload = collection.to_public_dict() if collection else {
                    "candidate_count": 0,
                    "sources": [],
                }
                return jsonify({
                    "success": False,
                    "error": error,
                    "request": current.to_dict(),
                    "search": payload,
                }), 503
            except Exception:
                write_conn.rollback()
                raise
            finally:
                write_conn.close()

        write_conn = _conn()
        try:
            from core.acquisition.catalog import resolve_request_context
            from core.acquisition.eligibility_gate import RuntimeContext
            from core.acquisition.requests import get_request
            from core.acquisition.search_service import persist_search_results
            from core.acquisition.workflow import evaluate_request_candidates
            current = get_request(write_conn, request_id)
            if current is None or current.profile_id != ADMIN_PROFILE_ID:
                return _fail("Request not found", 404)
            if current.status != "searching":
                return _fail("Request changed while sources were being searched", 409)
            persisted = persist_search_results(write_conn, collection)
            from core.acquisition.history import record_history_event
            record_history_event(
                write_conn,
                "search_completed",
                request_id=current.id,
                payload={
                    **collection.to_public_dict(),
                    "created": persisted.created_count,
                    "refreshed": persisted.refreshed_count,
                },
            )
            catalog, policy = resolve_request_context(
                write_conn, current, config_get=config_get)
            runtime = (
                acquisition_runtime_getter(current)
                if acquisition_runtime_getter else RuntimeContext()
            )
            if not isinstance(runtime, RuntimeContext):
                raise ValueError("acquisition runtime provider returned an invalid context")
            evaluated = evaluate_request_candidates(
                write_conn,
                current.id,
                catalog=catalog,
                runtime=runtime,
                policy=policy,
                automatic=current.trigger != "manual",
            )
            write_conn.commit()
            return jsonify({
                "success": True,
                "search": collection.to_public_dict(),
                "persisted": {
                    "created": persisted.created_count,
                    "refreshed": persisted.refreshed_count,
                },
                **evaluated.to_public_dict(),
            })
        except ValueError as exc:
            write_conn.rollback()
            return _fail(str(exc))
        finally:
            write_conn.close()

    @_route(
        "/api/library/v2/acquisition/wanted/materialize",
        methods=["POST"],
    )
    def lib2_materialize_wanted_acquisition():
        """Create Phase-4 shadow requests; legacy Wishlist remains operative."""
        body = request.get_json(silent=True) or {}
        track_ids = body.get("track_ids")
        if track_ids is not None and not isinstance(track_ids, list):
            return _fail("track_ids must be an array")
        conn = _conn()
        try:
            from core.acquisition import ensure_acquisition_schema
            from core.acquisition.wanted_adapter import materialize_wanted_requests
            ensure_acquisition_schema(conn)
            results = materialize_wanted_requests(
                conn,
                profile_id=ADMIN_PROFILE_ID,
                track_ids=track_ids,
                trigger="manual",
            )
            conn.commit()
            return jsonify({
                "success": True,
                "shadow": True,
                "requests": [item.to_dict() for item in results],
            })
        except (TypeError, ValueError) as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

    @_route("/api/library/v2/wanted-projection/status")
    def lib2_wanted_projection_status():
        with closing(_conn()) as conn:
            from core.library2.wanted import wanted_projection_status
            status = wanted_projection_status(conn, profile_id=_intent_profile())
            return jsonify({"success": True, **status})

    @_route("/api/library/v2/wanted")
    def lib2_list_wanted():
        """§64 I2: library-wide Missing / Cutoff Unmet lists, Lidarr-style.

        ``kind`` selects the list (``missing`` default, or ``cutoff_unmet``);
        ``search``/``page``/``limit`` mirror the artists endpoint.
        """
        from core.library2 import wanted_views as WV
        kind = request.args.get("kind", "missing")
        if kind not in ("missing", "cutoff_unmet"):
            return _fail("kind must be missing or cutoff_unmet")
        search = request.args.get("search", "")
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 75))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        try:
            # #2106: one artist's missing tracks, from their completeness count
            artist_id = int(request.args.get("artist") or 0) or None
        except (TypeError, ValueError):
            return _fail("artist must be an integer")
        with closing(_conn()) as conn:
            lister = WV.list_missing if kind == "missing" else WV.list_cutoff_unmet
            rows, total = lister(conn, search=search, page=page, limit=limit,
                                 profile_id=_intent_profile(), artist_id=artist_id)
        total_pages = (total + limit - 1) // limit if limit else 0
        return jsonify({
            "success": True,
            "kind": kind,
            "tracks": rows,
            "pagination": {
                "page": page, "limit": limit, "total_count": total,
                "total_pages": total_pages,
                "has_prev": page > 1, "has_next": page < total_pages,
            },
        })

    @_route("/api/library/v2/albums")
    @device_playback
    def lib2_list_albums():
        """The library by release (A07): search, sort, monitored filter, paging."""
        from core.library2 import queries as Q
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 75))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        from core.profile_visibility import current_rules
        clean = current_rules().hide_explicit
        if request.args.get("friends"):
            return _with_friends("albums", limit, "title", lambda conn, search, sort, at: Q.list_albums(
                conn, search=search, sort=sort, page=at, limit=limit, hide_explicit=clean))
        with closing(_conn()) as conn:
            albums, total = Q.list_albums(
                conn, search=request.args.get("search", ""),
                sort=request.args.get("sort", "title"),
                monitored=request.args.get("monitored", "all"), page=page, limit=limit,
                letter=(request.args.get("letter") or "all").lower(),
                source_filter=request.args.get("source", ""),
                # #2223: reviewed (locked) | unreviewed
                review_filter=request.args.get("review", ""),
                # the player's genre and label pages
                genre=request.args.get("genre", ""),
                label=request.args.get("label", ""),
                # #2332: holiday music only | hide it
                holiday=request.args.get("holiday", ""),
                hide_explicit=clean)
            albums = _hidden_out(conn, albums, "album")
        for album in albums:
            _apply_artwork_urls(album, "album")
        total_pages = (total + limit - 1) // limit
        return jsonify({
            "success": True,
            "albums": albums,
            "pagination": {
                "page": page, "limit": limit, "total_count": total,
                "total_pages": total_pages,
                "has_prev": page > 1, "has_next": page < total_pages,
            },
        })

    def _hidden_out(conn, rows: List[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
        """a profile that hides explicit music doesn't see it listed either
        (core/profile_visibility.filter_rows): the stream refuses it"""
        from core.profile_visibility import filter_rows
        return filter_rows(kind, rows, id_key="id", music_conn=conn)

    def _song_payload(songs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Covers through the artwork endpoint, and the profile's Liked Songs
        hearts keyed the way user playlists key a song (upstream #1906)."""
        try:
            from core.playlists.user_playlists import _stored_tracks, liked_playlist, track_key
            playlist = liked_playlist(get_database(), _profile())
            liked = ({track_key(t) for t in _stored_tracks(get_database(), playlist["id"])}
                     if playlist else set())
        except Exception as exc:  # noqa: BLE001 - hearts are a nicety
            logger.debug("liked songs unavailable for the songs view: %s", exc)
            track_key, liked = None, set()
        for song in songs:
            song["album_thumb_url"] = _apply_artwork_urls(
                {"id": song["album_id"], "image_url": song["album_thumb_url"]}, "album")["image_url"]
            song["liked"] = bool(track_key) and track_key(
                {"track_name": song["title"], "artist_name": song["artist_name"]}) in liked
        return songs

    def _merged_friends() -> List[Dict[str, Any]]:
        """?friends=1: every friend whose music is in this profile's lists,
        ?friends=<id> only that one"""
        from core.friends import merged as M
        friends = M.friends_for(get_database(), _profile())
        asked = request.args.get("friends", "")
        return friends if asked == "1" else [f for f in friends if str(f["id"]) == asked]

    def _at_a_friends(friend_id: int, read):
        from core.friends import merged as M
        from core.player.sources.music import hides_explicit
        friend = next((f for f in M.friends_for(get_database(), _profile()) if f["id"] == friend_id), None)
        with closing(_conn()) as conn:
            found = read(M, conn, friend, hides_explicit()) if friend else None
        return jsonify({"success": True, **found}) if found else _fail("Not found", 404)

    @_route("/api/library/v2/friends/<int:friend_id>/albums/<int:album_id>")
    @device_playback
    def lib2_friend_album(friend_id, album_id):
        """an album at a friend's whose music is in the lists here"""
        return _at_a_friends(friend_id, lambda M, conn, friend, clean: M.album(conn, friend, album_id, clean=clean))

    @_route("/api/library/v2/friends/<int:friend_id>/artists/<int:artist_id>")
    @device_playback
    def lib2_friend_artist(friend_id, artist_id):
        return _at_a_friends(friend_id, lambda M, conn, friend, clean: M.artist(conn, friend, artist_id, clean=clean))

    @_route("/api/library/v2/artists/<int:artist_id>/friends")
    @device_playback
    def lib2_artist_at_friends(artist_id):
        """an artist's albums that aren't here and are at a friend's"""
        from core.friends import merged as M
        from core.player.sources.music import hides_explicit
        friends = M.friends_for(get_database(), _profile())
        with closing(_conn()) as conn:
            row = conn.execute("SELECT name FROM lib2_artists WHERE id = ?", (artist_id,)).fetchone() if friends else None
            albums = M.by_artist(conn, friends, row[0], clean=hides_explicit()) if row else []
        return jsonify({"success": True, "albums": [M.plain(a) for a in albums]})

    def _with_friends(kind: str, limit: int, by: str, read):
        """a list with the friends' music in its place among ours
        (core/friends/merged.py). it goes on from ``next`` (?after=) instead of
        by page: how much of a page is ours differs"""
        from core.friends import merged as M
        from core.player.sources.music import hides_explicit
        friends, only = _merged_friends(), request.args.get("friends") != "1"
        search, sort = request.args.get("search", ""), request.args.get("sort", by)
        clean, (a, b) = hides_explicit(), M.cursor(request.args.get("after", ""))
        with closing(_conn()) as conn:
            ours: List[Dict[str, Any]] = []
            total = 0
            if not only:
                ours, total = read(conn, search, sort, a // limit + 1)
                ours = ours[a % limit:]
                if a % limit and (a // limit + 1) * limit < total:
                    ours += read(conn, search, sort, a // limit + 2)[0]
            theirs = M.listed(conn, kind, friends, sort=sort, offset=b, limit=limit, clean=clean, search=search)
            their_total = M.count(conn, kind, friends, clean=clean, search=search)
            picked = M.woven(conn, ours, theirs, sort=sort, limit=limit)
            mine = [r for who, r in picked if who == "ours"]
            seen = {r["id"] for r in _hidden_out(conn, mine, kind[:-1])}
        if kind == "songs":
            _song_payload(mine)
        else:
            for row in mine:
                _apply_artwork_urls(row, kind[:-1])
        a, b = a + len(mine), b + len(picked) - len(mine)
        rows = [r if who == "ours" else M.plain(r) for who, r in picked if who == "theirs" or r["id"] in seen]
        return jsonify({"success": True, kind: rows, "total": total + their_total,
                        "next": f"{a}.{b}" if a < total or b < their_total else None})

    @_route("/api/library/v2/songs")
    @device_playback
    def lib2_list_songs():
        """The library's songs (upstream #1906), paged; limit up to 500 so Play
        all can queue a whole search in one call."""
        from core.library2 import queries as Q
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 75))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        from core.profile_visibility import current_rules
        rules = current_rules()
        if not rules.music_allowed:
            return jsonify({"success": True, "songs": [], "pagination": {
                "page": page, "limit": limit, "total_count": 0, "total_capped": False,
                "total_pages": 0, "has_prev": page > 1, "has_next": False}})
        if request.args.get("friends"):
            def songs(conn, search, sort, at):
                got = Q.list_songs(conn, search=search, sort=sort, page=at, limit=limit,
                                   profile_id=_intent_profile(), owned_only=True,
                                   hide_explicit=rules.hide_explicit)
                return got["songs"], got["pagination"]["total_count"]
            return _with_friends("songs", limit, "title", songs)
        quality = request.args.get("quality", "")
        with closing(_conn()) as conn:
            result = Q.list_songs(
                conn, search=request.args.get("search", ""),
                letter=request.args.get("letter", "all"), sort=request.args.get("sort", "title"),
                dupes=request.args.get("dupes") == "1",
                quality=quality if quality in ("lossless", "upgradable") else "",
                page=page, limit=limit, profile_id=_intent_profile(),
                owned_only=request.args.get("owned_only") == "1",
                catalogue=request.args.get("catalogue") == "1",
                hide_explicit=rules.hide_explicit)
            result["songs"] = _hidden_out(conn, result["songs"], "song")
        # opening the tab builds (or catches up) the search index in the
        # background, so it is ready by the time someone types
        from core.library2.song_search import refresh_in_background
        refresh_in_background(get_database())
        _song_payload(result["songs"])
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/songs/shuffle")
    @device_playback
    def lib2_shuffle_songs():
        """songs from all over the library in a random order: "shuffle my
        library" (the app's home screen widget). ?count= up to 500; ?seed=
        gives the same songs each time (the guide's music channel for a day).

        ?after= shuffles without an end (core/library2/song_shuffle.py): 0
        starts, the answer's ``next`` with its ``seed`` goes on, and no song
        comes twice until ``next`` is null. it takes the songs list's
        ?search= ?letter= ?dupes= ?quality=, and ?artist= for one artist"""
        from core.library2 import queries as Q
        try:
            count = int(request.args.get("count", 150))
        except (TypeError, ValueError):
            return _fail("count must be an integer")
        if not 1 <= count <= 500:
            return _fail("count must be between 1 and 500")
        if "after" in request.args:
            return _endless_shuffle(count)
        with closing(_conn()) as conn:
            from core.player.playlists import playable_shuffle
            from core.player.sources.music import _scope, hides_explicit
            ids = playable_shuffle(conn, count, scope=_scope(), hide_explicit=hides_explicit(),
                                   seed=request.args.get("seed", "")[:80])
            if request.args.get("view") == "guide":
                return jsonify({"success": True, "songs": Q.guide_song_rows(conn, ids)})
            songs = Q.song_rows(conn, ids)
        _song_payload(songs)
        return jsonify({"success": True, "songs": songs})

    def _endless_shuffle(count: int):
        import secrets
        from core.library2.queries import song_rows
        from core.library2.song_shuffle import next_songs
        from core.player.playlists import playable_ids
        from core.player.sources.music import _scope, hides_explicit
        seed = request.args.get("seed", "")[:80] or secrets.token_hex(8)
        quality = request.args.get("quality", "")
        # a letter, a quality or an artist picks among what's here
        if request.args.get("friends") and not {"letter", "quality", "artist", "dupes"} & set(request.args):
            return _shuffle_with_friends(count, seed)
        with closing(_conn()) as conn:
            scope, hide = _scope(), hides_explicit()
            ids, go_on = next_songs(
                conn, seed=seed, after=request.args.get("after", ""), count=count,
                allow=lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=hide),
                search=request.args.get("search", ""), letter=request.args.get("letter", "all"),
                dupes=request.args.get("dupes") == "1",
                quality=quality if quality in ("lossless", "upgradable") else "",
                artist_id=request.args.get("artist", type=int), profile_id=_intent_profile())
            songs = song_rows(conn, ids)
        _song_payload(songs)
        return jsonify({"success": True, "songs": songs, "seed": seed, "next": go_on})

    def _shuffle_with_friends(count: int, seed: str):
        """ours and the friends' songs in one round, as many of each as there
        are. ``next`` is both places, with nothing for a side that's through"""
        import random
        from core.friends import merged as M
        from core.library2.queries import song_rows
        from core.library2.song_shuffle import next_songs
        from core.player.playlists import playable_ids
        from core.player.sources.music import _scope, hides_explicit
        friends, search = _merged_friends(), request.args.get("search", "")
        ours, _, theirs = request.args.get("after", "0").partition("_")
        begins = request.args.get("after", "0") in ("", "0")
        only = request.args.get("friends") != "1"
        with closing(_conn()) as conn:
            scope, hide = _scope(), hides_explicit()
            here = 0 if only else conn.execute(
                "SELECT COUNT(*) FROM lib2_track_files WHERE file_state = 'active'").fetchone()[0]
            place = 0 if begins else int(theirs) if theirs.isdecimal() and len(theirs) < 18 else None
            there = M.count(conn, "songs", friends, clean=hide, search=search) if place is not None else 0
            more_ours = here and (begins or ours)
            share = round(count * there / (here + there)) if more_ours and there else count if there else 0
            share = min(count - 1, max(1, share)) if more_ours and there and count > 1 else share
            rows, place, _n = (M.shuffled(conn, friends, seed=seed, place=place or 0, count=share, clean=hide, search=search)
                               if share else ([], place if there else None, 0))
            ids, go_on = ([], ours or None) if not more_ours or len(rows) >= count else next_songs(
                conn, seed=seed, after=ours, count=count - len(rows), search=search, profile_id=_intent_profile(),
                allow=lambda ids: playable_ids(conn, ids, scope=scope, hide_explicit=hide))
            songs = song_rows(conn, ids)
        _song_payload(songs)
        # where theirs go among ours is drawn from the seed too
        draw = random.Random(f"{seed} {request.args.get('after', '')}")  # noqa: S311 - an order, not a secret
        spots = set(draw.sample(range(len(songs) + len(rows)), len(rows)))
        a, b = iter(songs), iter([M.plain(r) for r in rows])
        mixed = [next(b) if n in spots else next(a) for n in range(len(songs) + len(rows))]
        done = go_on is None and place is None
        return jsonify({"success": True, "songs": mixed, "seed": seed,
                        "next": None if done else f"{go_on or ''}_{'' if place is None else place}"})

    def _by_folder(read):
        """``read(conn, **the profile's limits)``, or a 404 for a folder that's
        gone or has nothing for this profile"""
        from core.library2.folders import Gone
        from core.player.playlists import playable_ids
        from core.player.sources.music import _scope, hides_explicit
        scope, hide = _scope(), hides_explicit()
        with closing(_conn()) as conn:
            allow = None
            if hide or scope is not None:
                def allow(ids):
                    return playable_ids(conn, ids, scope=scope, hide_explicit=hide)
            try:
                return read(conn, scope=scope, allow=allow)
            except Gone:
                return _fail("That folder isn't there any more", 404)

    @_route("/api/library/v2/folders")
    @device_playback
    def lib2_folders():
        """the library by folder, the way the files lie on the disk
        (core/library2/folders.py): ?path= from an answer before, ?page=, ?search="""
        from core.library2 import folders as F
        from core.library2.queries import song_rows

        def read(conn, **limits):
            here = F.level(conn, request.args.get("path", ""), page=request.args.get("page", 1, type=int),
                           search=request.args.get("search", "")[:200], **limits)
            here["song_count"] = len(here["songs"])
            songs = song_rows(conn, here["songs"][:F.MOST_SONGS])
            return jsonify({"success": True, **here, "songs": _song_payload(songs)})
        return _by_folder(read)

    @_route("/api/library/v2/folders/songs")
    @device_playback
    def lib2_folder_songs():
        """every song in a folder and in the folders in it, in file order:
        ?path=, ?after= (0, then the answer's ``next``), ?count= up to 500.
        ?shuffle=1 is a random handful of all of them"""
        from core.library2 import folders as F
        from core.library2.queries import song_rows

        def read(conn, **limits):
            ids, go_on = F.below(conn, request.args.get("path", ""), after=request.args.get("after", 0, type=int),
                                 count=request.args.get("count", 200, type=int),
                                 mixed=request.args.get("shuffle") == "1", **limits)
            return jsonify({"success": True, "songs": _song_payload(song_rows(conn, ids)), "next": go_on})
        return _by_folder(read)

    @_route("/api/library/v2/recent-albums")
    @device_playback
    def lib2_recent_albums():
        """the newest albums you own, for home's Recently Added Music: the album
        list (sort=added) took 17s cold on a big library, this walks the added
        index and stops (core/library2/quick_search.py recent_albums)"""
        from core.library2.quick_search import recent_albums
        try:
            limit = max(1, min(200, int(request.args.get("limit", 50))))
        except (TypeError, ValueError):
            limit = 50
        from core.profile_visibility import current_rules
        rules = current_rules()
        with closing(_conn()) as conn:
            albums = _hidden_out(conn, recent_albums(conn, limit, hide_explicit=rules.hide_explicit), "album")
        for a in albums:
            _apply_artwork_urls(a, "album")
        return jsonify({"success": True, "albums": albums})

    @_route("/api/library/v2/quick-search")
    @device_playback
    def lib2_quick_search():
        """The search box's music answer in one quick read: the top artists,
        albums and songs for ``q``, in the shapes the artist, album and song
        lists return. the player asked those three page readers instead,
        11s, 5s and 2s on the live library for a dozen names
        (core/library2/quick_search.py)."""
        from core.library2.quick_search import quick_search

        def _n(key: str, default: int) -> int:
            try:
                return max(0, min(50, int(request.args.get(key, default))))
            except (TypeError, ValueError):
                return default

        from core.profile_visibility import current_rules

        q = (request.args.get("q") or "").strip()[:200]
        want = {"artists": _n("artists", 12), "albums": _n("albums", 12), "songs": _n("songs", 20)}
        rules = current_rules()
        with closing(_conn()) as conn:
            result = quick_search(conn, q, hide_explicit=rules.hide_explicit, **want)
            for key, kind in (("artists", "artist"), ("songs", "song"), ("albums", "album")):
                result[key] = _hidden_out(conn, result[key], kind)[:want[key]]
        for a in result["artists"]:
            _apply_artwork_urls(a, "artist")
        for a in result["albums"]:
            _apply_artwork_urls(a, "album")
        _song_payload(result["songs"])
        if request.args.get("friends") and q:
            from core.friends import merged as M
            from core.player.sources.music import hides_explicit
            friends = _merged_friends()
            with closing(_conn()) as conn:
                for kind, n in want.items() if friends else ():
                    result[kind] += [M.plain(r) for r in M.listed(
                        conn, kind, friends, search=q, limit=n, clean=hides_explicit())]
        from core.library2.song_search import refresh_in_background
        refresh_in_background(get_database())
        return jsonify({"success": True, "query": q, **result})

    @_route("/api/library/v2/songs/ids")
    @device_playback
    def lib2_list_song_ids():
        """Every matching song id for the Songs tab's current filters (#2339),
        so 'Select all matching' works across pages without loading every row."""
        from core.library2 import queries as Q
        quality = request.args.get("quality", "")
        with closing(_conn()) as conn:
            result = Q.list_song_ids(
                conn,
                search=request.args.get("search", ""),
                letter=request.args.get("letter", "all"),
                dupes=request.args.get("dupes") == "1",
                quality=quality if quality in ("lossless", "upgradable") else "",
                profile_id=_intent_profile(),
            )
            from core.profile_visibility import filter_ids
            filtered = filter_ids("track", result.get("ids") or [], music_conn=conn)
            result["ids"] = filtered
            if "total" in result:
                result["total"] = len(filtered)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/playlists-holding", methods=["POST"])
    def lib2_playlists_holding():
        """The playlists with these songs in them, asked before they're deleted:
        {track_ids|album_ids|artist_ids: [...]}. Admins only, like the delete."""
        from core.playlists.holding import holding
        body = request.get_json(silent=True) or {}
        ids = {}
        for key in ("track_ids", "album_ids", "artist_ids"):
            raw = body.get(key) or []
            if not isinstance(raw, list) or not all(isinstance(v, int) and not isinstance(v, bool) for v in raw):
                return _fail(f"{key} must be a list of integers")
            ids[key] = raw
        if not any(ids.values()):
            return _fail("Name some track_ids, album_ids or artist_ids")
        return jsonify({"success": True, **holding(get_database(), _profile(), **ids)})

    @_route("/api/library/v2/songs/bulk-delete", methods=["POST"])
    def lib2_bulk_delete_songs():
        """Delete many selected songs at once (#2339). When delete_files is true,
        deletes audio files (via the journaled quarantine path), cleans up
        leftover sidecars (artwork, lyrics, nfo) in folders with no audio left,
        removes now-empty album/artist folders safely, and drops empty albums
        and artists from the database."""
        from core.imports.paths import docker_resolve_path
        from core.library.deleted_quarantine import quarantine_mover
        from core.library2.file_delete import (
            FileDeleteError, delete_entity_files, preview_entity_files,
            remove_entity_file_records,
        )
        body = request.get_json(silent=True) or {}
        raw_ids = body.get("ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            return _fail("ids must be a non-empty list of track ids")
        try:
            track_ids = list(dict.fromkeys(int(x) for x in raw_ids))
        except (TypeError, ValueError):
            return _fail("ids must be integers")
        delete_files = bool(body.get("delete_files"))
        add_blacklist = bool(body.get("blacklist"))
        cleanup_empty = bool(body.get("cleanup_empty", True))

        db = get_database()
        by_album: Dict[int, List[int]] = {}
        file_ids_by_album: Dict[int, List[int]] = {}
        touched_artists: set = set()
        touched_dirs: set = set()
        blacklist_entries: List[tuple] = []

        with closing(db._get_connection()) as conn:
            # batch-resolve tracks -> album, artist, live files, and paths
            for chunk_start in range(0, len(track_ids), 500):
                chunk = track_ids[chunk_start:chunk_start + 500]
                ph = ",".join("?" * len(chunk))
                rows = conn.execute(
                    f"SELECT t.id, t.album_id, t.title, al.primary_artist_id, COALESCE(ar.name,'') "
                    f"FROM lib2_tracks t "
                    f"JOIN lib2_albums al ON al.id = t.album_id "
                    f"LEFT JOIN lib2_artists ar ON ar.id = al.primary_artist_id "
                    f"WHERE t.id IN ({ph})", chunk).fetchall()
                for r in rows:
                    tid, aid, title, artist_id, artist_name = int(r[0]), int(r[1]), r[2] or "", r[3], r[4] or ""
                    by_album.setdefault(aid, []).append(tid)
                    if artist_id is not None:
                        touched_artists.add(int(artist_id))
                    frows = conn.execute(
                        "SELECT id, path FROM lib2_track_files WHERE track_id=? "
                        "AND COALESCE(file_state,'active')<>'deleted' ORDER BY is_primary DESC",
                        (tid,)).fetchall()
                    for fr in frows:
                        file_ids_by_album.setdefault(aid, []).append(int(fr[0]))
                        if fr[1]:
                            touched_dirs.add(os.path.dirname(str(fr[1])))
                    if add_blacklist and frows and frows[0][1]:
                        blacklist_entries.append((
                            title, artist_name,
                            os.path.basename(str(frows[0][1]).replace("\\", "/")),
                        ))

        if not file_ids_by_album:
            return jsonify({
                "success": True, "deleted_count": 0, "files_deleted": 0,
                "files_failed": 0, "albums_removed": 0, "artists_removed": 0,
                "folders_removed": 0, "blacklisted": 0,
            })

        transfer = docker_resolve_path(config_get("soulseek.transfer_path", "./Transfer"))
        deleted_count = 0
        files_deleted = 0
        files_failed = 0
        for aid, fids in file_ids_by_album.items():
            try:
                if not delete_files:
                    op = remove_entity_file_records(
                        db, entity="albums", entity_id=aid, file_ids=fids,
                        actor="user", actor_profile_id=_profile())
                    _songs_not_wanted_again(op.get("track_ids") or [])
                    _reproject_after_file_removal(op.get("track_ids") or [])
                    deleted_count += len(op.get("track_ids") or [])
                else:
                    preview = preview_entity_files(db, entity="albums", entity_id=aid, file_ids=fids)
                    op = delete_entity_files(
                        db, entity="albums", entity_id=aid,
                        preview_token=preview.get("preview_token"),
                        file_ids=fids, actor="user", actor_profile_id=_profile(),
                        unlink=quarantine_mover(transfer, "library_delete"), mode="quarantine")
                    _songs_not_wanted_again(op.get("track_ids") or [])
                    _reproject_after_file_removal(op.get("track_ids") or [])
                    deleted_count += len(op.get("track_ids") or [])
                    items = op.get("items") or []
                    files_deleted += sum(1 for i in items if i.get("status") == "deleted")
                    files_failed += sum(1 for i in items if i.get("status") == "failed")
            except FileDeleteError as exc:
                logger.debug("bulk song delete failed for album %s: %s", aid, exc)
                files_failed += len(fids)

        blacklisted = sum(1 for entry in blacklist_entries if _blacklist(db, entry))

        albums_removed = 0
        artists_removed = 0
        folders_removed = 0
        if delete_files and cleanup_empty:
            _SIDECAR_EXTS = {".lrc", ".txt", ".nfo", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".cue", ".log", ".m3u", ".m3u8"}
            roots = {os.path.normcase(os.path.abspath(transfer))}
            try:
                from core.library2.library_roots import configured_roots
                for rt in configured_roots(db).keys():
                    if rt:
                        roots.add(os.path.normcase(os.path.abspath(rt)))
            except Exception as exc:  # noqa: BLE001
                logger.debug("could not read configured_roots for cleanup: %s", exc)

            # remove the sidecars of a folder that holds nothing else any more, then prune empty folders up to
            # library roots. anything we don't know may be a song in a format no list has, so it keeps them all
            for folder in sorted(touched_dirs, key=len, reverse=True):
                if not folder or not os.path.isdir(folder):
                    continue
                norm = os.path.normcase(os.path.abspath(folder))
                if norm in roots:
                    continue
                try:
                    entries = os.listdir(folder)
                except OSError:
                    continue
                only_sidecars = all(
                    os.path.splitext(name)[1].lower() in _SIDECAR_EXTS
                    and not os.path.isdir(os.path.join(folder, name))
                    for name in entries
                )
                if only_sidecars:
                    for name in entries:
                        try:
                            os.remove(os.path.join(folder, name))
                        except OSError:
                            pass
                cur_dir = folder
                while cur_dir and os.path.isdir(cur_dir):
                    if os.path.normcase(os.path.abspath(cur_dir)) in roots:
                        break
                    try:
                        if os.listdir(cur_dir):
                            break
                        os.rmdir(cur_dir)
                        folders_removed += 1
                    except OSError:
                        break
                    parent = os.path.dirname(cur_dir)
                    if parent == cur_dir:
                        break
                    cur_dir = parent

            # remove empty albums and empty artists from the DB
            with closing(db._get_connection()) as conn:
                for aid in list(by_album.keys()):
                    rem = conn.execute(
                        "SELECT COUNT(*) FROM lib2_track_files f "
                        "JOIN lib2_tracks t ON t.id = f.track_id "
                        "WHERE t.album_id=? AND COALESCE(f.file_state,'active')<>'deleted'",
                        (aid,)).fetchone()[0]
                    if rem == 0:
                        conn.execute("DELETE FROM lib2_tracks WHERE album_id=?", (aid,))
                        conn.execute("DELETE FROM lib2_album_artists WHERE album_id=?", (aid,))
                        cur = conn.execute("DELETE FROM lib2_albums WHERE id=?", (aid,))
                        if cur.rowcount:
                            albums_removed += 1
                conn.commit()
                empty_artists = []
                for artist_id in sorted(touched_artists):
                    rem_tracks = conn.execute(
                        "SELECT COUNT(*) FROM lib2_track_files f "
                        "JOIN lib2_tracks t ON t.id = f.track_id "
                        "JOIN lib2_albums al ON al.id = t.album_id "
                        "WHERE al.primary_artist_id=? AND COALESCE(f.file_state,'active')<>'deleted'",
                        (artist_id,)).fetchone()[0]
                    rem_albums = conn.execute(
                        "SELECT COUNT(*) FROM lib2_albums WHERE primary_artist_id=?",
                        (artist_id,)).fetchone()[0]
                    if rem_tracks == 0 and rem_albums == 0:
                        empty_artists.append(artist_id)
            for artist_id in empty_artists:
                if _remove_artist(artist_id) is not None:
                    artists_removed += 1

        return jsonify({
            "success": True,
            "deleted_count": deleted_count,
            "files_deleted": files_deleted,
            "files_failed": files_failed,
            "albums_removed": albums_removed,
            "artists_removed": artists_removed,
            "folders_removed": folders_removed,
            "blacklisted": blacklisted,
        })

    @_route("/api/library/v2/songs/<int:track_id>/copies")
    def lib2_song_copies(track_id):
        """Every copy of one song, best file first (the "N copies" comparison)."""
        from core.library2 import queries as Q
        with closing(_conn()) as conn:
            from core.profile_visibility import can_see_item
            if not can_see_item("track", track_id, music_conn=conn):
                return jsonify({"success": False, "error": "restricted", "restricted": True}), 403
            copies = _hidden_out(conn, Q.song_copies(conn, track_id), "song")
        return jsonify({"success": True, "copies": _song_payload(copies)})

    @_route("/api/library/v2/artists")
    @device_playback
    def lib2_list_artists():
        from core.library2 import queries as Q
        search = request.args.get("search", "")
        sort = request.args.get("sort", "name")
        monitored = request.args.get("monitored", "all")
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 75))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        from core.profile_visibility import current_rules
        clean = current_rules().hide_explicit
        if request.args.get("friends"):
            return _with_friends("artists", limit, "name", lambda conn, search, sort, at: Q.list_artists(
                conn, search=search, sort=sort, page=at, limit=limit, include_size=False,
                hide_explicit=clean))
        with closing(_conn()) as conn:
            # perf25-03/rev25-06/rev25-11: the disk-space roll-up needs a
            # window function over every file of the page's artists — by far
            # the heaviest part of the query, so it stays opt-in.  It used to
            # be derived from the stored table preference server-side, which
            # meant every OTHER consumer of this endpoint (the card/grid view,
            # a future export, a script) silently got 0 with no way to ask for
            # the real value, and toggling the preference didn't invalidate
            # the already-fetched list, so the column showed "—" until an
            # unrelated refetch happened to land.  An explicit parameter, set
            # by the component that actually renders the column, fixes both:
            # it's requestable by anyone, and it's part of the cache key.
            include = {
                token.strip()
                for token in request.args.get("include", "").split(",")
                if token.strip()
            }
            # the old library page's filters: alphabet bar, has/no provider
            # id, and "could be better" (the live quality evaluator)
            quality = request.args.get("quality", "")
            # #2106/#2107: completeness filters, sort direction, credit-only artists
            from core.library2.artist_completeness import completeness_filters
            completeness = completeness_filters(
                completion=request.args.get("completion", ""),
                missing_min=request.args.get("missing_min"),
                missing_max=request.args.get("missing_max"),
                pct_min=request.args.get("pct_min"),
                pct_max=request.args.get("pct_max"))
            artists, total = Q.list_artists(conn, search=search, sort=sort,
                                            monitored=monitored, page=page, limit=limit,
                                            include_size="size" in include,
                                            letter=(request.args.get("letter") or "all").lower(),
                                            source_filter=request.args.get("source", ""),
                                            quality_filter=quality if quality == "upgradable" else "",
                                            include_upgradable="upgradable" in include,
                                            # #2046: reviewed | unreviewed
                                            review_filter=request.args.get("review", ""),
                                            direction=request.args.get("dir", ""),
                                            completeness=completeness,
                                            credit=request.args.get("credit", ""),
                                            hide_explicit=clean)
            artists = _hidden_out(conn, artists, "artist")
        for a in artists:
            _apply_artwork_urls(a, "artist")
        total_pages = (total + limit - 1) // limit if limit else 0
        return jsonify({
            "success": True,
            "artists": artists,
            "pagination": {
                "page": page, "limit": limit, "total_count": total,
                "total_pages": total_pages,
                "has_prev": page > 1, "has_next": page < total_pages,
            },
        })

    @_route("/api/library/v2/artists/ids")
    def lib2_list_artist_ids():
        """#2109: every artist id the list's filters match, in list order, for
        "select all" on the Library page. The same filters as the list."""
        from core.library2.artist_completeness import completeness_filters
        from core.library2.artist_reader import read_artist_page
        quality = request.args.get("quality", "")
        with closing(_conn()) as conn:
            rows, total = read_artist_page(
                conn, search=request.args.get("search", ""),
                sort=request.args.get("sort", "name"),
                monitored=request.args.get("monitored", "all"),
                include_size=False,
                letter=(request.args.get("letter") or "all").lower(),
                source_filter=request.args.get("source", ""),
                quality_filter=quality if quality == "upgradable" else "",
                review_filter=request.args.get("review", ""),
                direction=request.args.get("dir", ""),
                completeness=completeness_filters(
                    completion=request.args.get("completion", ""),
                    missing_min=request.args.get("missing_min"),
                    missing_max=request.args.get("missing_max"),
                    pct_min=request.args.get("pct_min"),
                    pct_max=request.args.get("pct_max")),
                credit=request.args.get("credit", ""),
                ids_only=True)
            from core.profile_visibility import filter_ids
            ids = filter_ids("artist", [r["id"] for r in rows], music_conn=conn)
        return jsonify({"success": True, "ids": ids, "total": len(ids)})

    @_route("/api/library/v2/artists/overview")
    def lib2_artist_overview():
        """#2107: the library at a glance, for the overview above the list.
        ``part=upgrades`` is the could-be-better count on its own: it can take
        a while the first time, so the rest never waits for it."""
        from core.library2.library_overview import library_overview, upgrades_overview
        with closing(_conn()) as conn:
            if request.args.get("part") == "upgrades":
                return jsonify({"success": True, **upgrades_overview(conn)})
            return jsonify({"success": True, **library_overview(conn, profile_id=_profile())})

    @_route("/api/library/v2/artists/upgradable-counts")
    def lib2_artist_upgradable_counts():
        """Each listed artist's "could be better" count, apart from the list
        so the cards draw first and the live evaluator runs after."""
        from core.library2.artist_reader import upgradable_track_counts
        try:
            ids = [int(token) for token in request.args.get("ids", "").split(",")
                   if token.strip()]
        except ValueError:
            return _fail("ids must be integers")
        ids = ids[:500]
        if not ids:
            return jsonify({"success": True, "counts": {}})
        with closing(_conn()) as conn:
            counts = upgradable_track_counts(
                conn, "a.id IN (SELECT value FROM json_each(:ids))",
                {"ids": json.dumps(ids)})
        return jsonify({"success": True,
                        "counts": {str(i): counts.get(i, 0) for i in ids}})

    @_route("/api/library/v2/discovery/artist", methods=["GET", "POST"])
    def lib2_discovery_artist():
        """ldp-01/ldp-02: bridge a provider artist identity into the catalogue.

        ``GET`` answers "does this artist already have a Library-v2 row?" with
        no side effects at all, so opening a search result stays read-only —
        the discovery view renders straight from the provider until the user
        actually asks for something (issues §28.6 question 1). ``POST`` is
        that ask: it resolves-or-creates the row via the same
        ``autolink`` resolver every other entry path uses, so a bookmark from
        discovery lands on the identical entity a finished download would.
        """
        body = request.get_json(silent=True) or {} if request.method == "POST" else {}
        source = str(body.get("source") or request.args.get("source") or "").strip().lower()
        provider_id = str(body.get("provider_id") or request.args.get("provider_id") or "").strip()
        name = str(body.get("name") or request.args.get("name") or "").strip()
        if not provider_id and not name:
            return _fail("provider_id or name is required")
        # `library` is the legacy media-server namespace, not a metadata provider: its ids are opaque
        # legacy `artists.id` values and must never be written into a provider id column (guide §5).
        legacy = source in ("", "library")
        create = request.method == "POST"
        monitor = create and bool(body.get("monitored", False))
        from core.library2.autolink import find_or_create_artist
        db = get_database()
        conn = db._get_connection()
        outbox_ids = []
        try:
            artist_id = None
            if legacy and provider_id:
                row = conn.execute(
                    "SELECT id FROM lib2_artists WHERE legacy_artist_id = ? LIMIT 1",
                    (provider_id,)).fetchone()
                artist_id = row["id"] if row else None
            known = artist_id is not None
            # the provider id alone is enough to find a row: a similar-artist
            # bubble links /artist-detail/deezer/<id> with no name, and an
            # owned artist (a$ap rocky, deezer id on the row) opened the
            # provider page instead of the library one
            if artist_id is None and (name or (provider_id and not legacy)):
                artist_id = find_or_create_artist(
                    conn, name,
                    spotify_id=None if legacy else (provider_id or None),
                    source=None if legacy else (source or None),
                    create=create)
            if monitor and artist_id is not None:
                if _shared_intent():
                    conn.execute("UPDATE lib2_artists SET monitored=1 WHERE id=?", (artist_id,))
                from core.library2.monitor_rules import PROVENANCE_USER, record_rule
                record_rule(conn, "artist", artist_id, True, PROVENANCE_USER,
                            profile_id=_intent_profile())
                from core.library2.wanted import recompute_wanted_for_entity
                recompute_wanted_for_entity(conn, "artists", artist_id,
                                            profile_id=_intent_profile())
                from core.library2.mirror_outbox import enqueue_artist_watchlist
                outbox_ids = enqueue_artist_watchlist(
                    conn, artist_id, True, profile_id=_intent_profile())
            if create:
                conn.commit()
        finally:
            conn.close()
        if outbox_ids:
            from core.library2.mirror_outbox import drain
            drain(db, ids=outbox_ids)
        if create and artist_id is not None and not known:
            # Adopted from one provider's search result — resolve the rest so
            # the artist arrives matched, not matched-to-one.
            from core.library2.native_enrich import schedule_native_entity_enrich
            schedule_native_entity_enrich(
                get_database(), [("artist", artist_id)],
                services=(configured_match_services_getter()
                          if configured_match_services_getter else None))
        if create and artist_id is None:
            return _fail("Could not materialize this artist")
        owned = False
        in_library = False
        focus_album_id = None
        album_provider_id = str(request.args.get("album_provider_id") or "").strip()
        if artist_id is not None:
            # owned = a live file in this library. a watchlisted, bookmarked or
            # discography-only row is catalogued but not owned.
            # in_library = the artist list's rule (files, or a watch or wish of
            # its own): only those open the library page, the rest are browsed
            from core.library2.sql_util import library_member_sql, owned_sql
            with closing(_conn()) as oconn:
                owned = oconn.execute(
                    f"SELECT 1 FROM lib2_artists a WHERE a.id=? AND {owned_sql('artist', 'a')}",
                    (artist_id,)).fetchone() is not None
                in_library = owned or oconn.execute(
                    "SELECT 1 FROM lib2_artists a WHERE a.id = (SELECT COALESCE("
                    "canonical_artist_id, id) FROM lib2_artists WHERE id=?) "
                    f"AND {library_member_sql('a')}", (artist_id,)).fetchone() is not None
                if album_provider_id and not legacy:
                    # a provider album link (?album=) focuses that release here too
                    from core.library2.provider_ids import parse_external_ids
                    for row in oconn.execute(
                            "SELECT id, spotify_id, musicbrainz_id, external_ids FROM lib2_albums "
                            "WHERE primary_artist_id=?", (artist_id,)):
                        ids = parse_external_ids(row["external_ids"])
                        if album_provider_id in (row["spotify_id"], row["musicbrainz_id"],
                                                 ids.get(source)):
                            focus_album_id = row["id"]
                            break
        return jsonify({"success": True, "artist_id": artist_id,
                        "monitored": monitor, "owned": owned, "in_library": in_library,
                        "album_id": focus_album_id})

    @_route("/api/library/v2/discovery/album", methods=["POST"])
    def lib2_discovery_album():
        """Materialize and monitor one provider release; browsing never calls this."""
        body = request.get_json(silent=True) or {}
        source = str(body.get("source") or "").strip().lower()
        artist_source = str(body.get("artist_source") or source).strip().lower()
        artist_name = str(body.get("artist_name") or "").strip()
        album_name = str(body.get("album_name") or "").strip()
        artist_provider_id = str(body.get("artist_provider_id") or "").strip()
        album_provider_id = str(body.get("album_provider_id") or "").strip()
        if not artist_name or not album_name:
            return _fail("artist_name and album_name are required")
        try:
            track_count = max(0, int(body.get("track_count") or 0))
        except (TypeError, ValueError):
            track_count = 0
        release_date = str(body.get("release_date") or "").strip() or None
        year = int(release_date[:4]) if release_date and release_date[:4].isdigit() else None
        album_type = str(body.get("album_type") or "album").strip().lower()
        if album_type not in {"album", "single", "ep", "compilation", "live"}:
            album_type = "album"
        db = get_database()
        conn = db._get_connection()
        outbox_ids = []
        try:
            from core.library2.autolink import find_or_create_album, find_or_create_artist
            artist_id = find_or_create_artist(
                conn, artist_name, spotify_id=artist_provider_id or None,
                source=artist_source or None)
            known_album_ids = {r[0] for r in conn.execute(
                "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (artist_id,))}
            album_id = find_or_create_album(
                conn, artist_id, album_name,
                album_type=album_type,
                spotify_album_id=album_provider_id or None,
                source=source or None, monitored=0)
            created = album_id not in known_album_ids
            conn.execute(
                """UPDATE lib2_albums SET monitored=CASE WHEN ? THEN 1 ELSE monitored END,
                       origin=CASE WHEN ? THEN 'discography' ELSE origin END,
                       release_date=COALESCE(release_date, ?),
                       year=COALESCE(year, ?), image_url=COALESCE(image_url, ?),
                       expected_track_count=MAX(COALESCE(expected_track_count, 0), ?),
                       updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                (1 if _shared_intent() else 0, 1 if created else 0, release_date, year,
                 str(body.get("image_url") or "").strip() or None,
                 track_count, album_id))
            from core.library2.monitor_rules import (
                PROVENANCE_CASCADE, PROVENANCE_USER, record_rule, record_rules)
            record_rule(conn, "album", album_id, True, PROVENANCE_USER,
                        profile_id=_intent_profile())
            track_ids = [r[0] for r in conn.execute(
                "SELECT id FROM lib2_tracks WHERE album_id=?", (album_id,))]
            if track_ids:
                if _shared_intent():
                    conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE album_id=?", (album_id,))
                record_rules(conn, "track", track_ids, True, PROVENANCE_CASCADE,
                             profile_id=_intent_profile())
            from core.library2.wanted import recompute_wanted_for_entity
            recompute_wanted_for_entity(conn, "albums", album_id,
                                        profile_id=_intent_profile())
            if track_ids:
                from core.library2.mirror_outbox import enqueue_projected_tracks
                outbox_ids = enqueue_projected_tracks(
                    conn, track_ids, profile_id=_intent_profile(), user_initiated=False)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        if outbox_ids:
            from core.library2.mirror_outbox import drain
            drain(db, ids=outbox_ids)
        if not track_ids:
            _schedule_tracklist_resolve(album_id)

        def _expand_catalogue():
            try:
                from core.library2.discography import expand_artist_discography
                expand_artist_discography(db, artist_id)
            except Exception as exc:  # noqa: BLE001
                logger.debug("discovery discography expansion failed (%s): %s", artist_id, exc)

        threading.Thread(target=carrying_scope(_expand_catalogue),
                         name=f"lib2-discovery-{artist_id}", daemon=True).start()
        return jsonify({"success": True, "artist_id": artist_id,
                        "album_id": album_id, "monitored": True})

    @_route("/api/library/v2/discovery/album-status")
    def lib2_discovery_album_status():
        """Which of these provider releases are on this profile's Wishlist.

        The release card's Add to Wishlist was write-only: the tick lived in
        component state and was gone on reload. A release counts once its
        album carries this profile's monitor rule -- what the add writes,
        and true before its tracklist has even resolved."""
        ids = [i.strip() for i in request.args.getlist("id") if i.strip()][:500]
        source = str(request.args.get("source") or "").strip().lower()
        from core.library2.provider_ids import indexed_provider_id_sql
        column = indexed_provider_id_sql(source, alias="al") if source else None
        if not ids or not column:
            return jsonify({"success": True, "statuses": {}})
        with closing(_conn()) as conn:
            rows = conn.execute(
                f"""SELECT {column} AS provider_id, al.id AS album_id,
                           EXISTS (SELECT 1 FROM lib2_monitor_rules r
                                    WHERE r.entity_type = 'album' AND r.entity_id = al.id
                                      AND r.profile_id = ? AND r.monitored = 1) AS wished
                      FROM lib2_albums al
                     WHERE {column} IN (SELECT value FROM json_each(?))""",
                (_intent_profile(), json.dumps(ids))).fetchall()
        statuses: Dict[str, Any] = {}
        for row in rows:
            key = str(row["provider_id"])
            if key and (key not in statuses or row["wished"]):
                statuses[key] = {"album_id": int(row["album_id"]), "wished": bool(row["wished"])}
        return jsonify({"success": True, "statuses": statuses})

    @_route("/api/library/v2/discovery/track-status")
    def lib2_discovery_track_status():
        """Which of these provider track titles already exist and are wanted.

        Without this the Top Tracks bookmark was write-only: the tick vanished
        on reload because the button's state lived purely in component state.
        Matching uses ``dedup_title_key`` — the same key
        ``find_or_create_track`` writes with — so a title cannot resolve here
        and miss there.
        """
        titles = [t for t in request.args.getlist("title") if t.strip()]
        artist_name = str(request.args.get("artist_name") or "").strip()
        provider_id = str(request.args.get("artist_provider_id") or "").strip()
        source = str(request.args.get("source") or "").strip().lower() or None
        if not titles or not artist_name:
            return jsonify({"success": True, "statuses": {}})
        from core.library2.autolink import find_or_create_artist
        from core.library2.importer import dedup_title_key, normalize_name
        with closing(_conn()) as conn:
            artist_id = find_or_create_artist(
                conn, artist_name, spotify_id=provider_id or None,
                source=source, create=False)
            statuses: Dict[str, Any] = {}
            if artist_id is not None:
                from core.library2.artist_aliases import resolve_alias_group
                group = resolve_alias_group(conn, artist_id) or [artist_id]
                marks = ",".join("?" for _ in group)
                # UNION, not `OR` across two joined tables. An `OR` whose
                # branches live in different tables defeats both indexes, so
                # SQLite fell back to scanning lib2_tracks in full -- 108 ms at
                # 320k tracks where each branch on its own is an index seek
                # (perf-audit PERF-08). Each half is now separately indexable
                # and UNION does the de-duplication DISTINCT used to.
                # the caller's bookmark, not the shared column: a member's
                # and an own library's live in their rules (review 5 R5-B-3)
                from core.library2.sql_util import monitored_sql
                mon = monitored_sql("track", "t")
                rows = conn.execute(
                    f"""SELECT t.id, t.title, {mon} AS monitored
                          FROM lib2_tracks t
                          JOIN lib2_track_artists ta ON ta.track_id = t.id
                         WHERE ta.artist_id IN ({marks})
                        UNION
                        SELECT t.id, t.title, {mon} AS monitored
                          FROM lib2_tracks t
                          JOIN lib2_albums al ON al.id = t.album_id
                         WHERE al.primary_artist_id IN ({marks})""",
                    tuple(group) * 2).fetchall()
                # A monitored row wins over an unmonitored duplicate of the
                # same recording — the question is "is this wanted", not
                # "which row id happens to sort first".
                by_key: Dict[str, Any] = {}
                by_title: Dict[str, Any] = {}
                for row in rows:
                    # "Song" and "Song (feat. X)" can both be tracks (#2949):
                    # the title as written answers before the shared key
                    as_written = normalize_name(row["title"] or "")
                    current = by_title.get(as_written)
                    if current is None or (row["monitored"] and not current["monitored"]):
                        by_title[as_written] = row
                    key = dedup_title_key(row["title"] or "")
                    current = by_key.get(key)
                    if current is None or (row["monitored"] and not current["monitored"]):
                        by_key[key] = row
                for title in titles:
                    match = by_title.get(normalize_name(title)) or by_key.get(dedup_title_key(title))
                    if match is not None:
                        statuses[title] = {"track_id": int(match["id"]),
                                           "monitored": bool(match["monitored"])}
        return jsonify({"success": True, "statuses": statuses})

    @_route("/api/library/v2/discovery/track", methods=["POST"])
    def lib2_discovery_track():
        """ldp-06: give a provider track (a Top Track row) the catalogue rows
        it needs so the normal ``/tracks/<id>/monitor`` Bookmark can act on it.

        With ``monitored=true`` creation and user intent commit atomically, so
        a failed follow-up request cannot leave provider-only ghost rows.
        """
        body = request.get_json(silent=True) or {}
        artist_name = str(body.get("artist_name") or "").strip()
        track_title = str(body.get("track_title") or "").strip()
        if not artist_name or not track_title:
            return _fail("artist_name and track_title are required")
        source = str(body.get("source") or "").strip().lower() or None
        artist_source = str(body.get("artist_source") or source or "").strip().lower() or None
        monitor = bool(body.get("monitored", False))
        try:
            track_number = int(body["track_number"]) if body.get("track_number") else None
            disc_number = int(body["disc_number"]) if body.get("disc_number") else None
        except (TypeError, ValueError):
            return _fail("track_number and disc_number must be integers")
        from core.library2.autolink import (
            find_or_create_album, find_or_create_artist, find_or_create_track,
        )
        db = get_database()
        conn = _conn()
        outbox_ids = []
        try:
            artist_id = find_or_create_artist(
                conn, artist_name,
                spotify_id=str(body.get("artist_provider_id") or "").strip() or None,
                source=artist_source)
            if artist_id is None:
                return _fail("Could not resolve this artist")
            known_albums = {
                int(r["id"]) for r in conn.execute(
                    "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (artist_id,))}
            # monitored=0 on BOTH rows. `find_or_create_*` defaults new rows to monitored — right for
            # the post-download autolink it was written for, wrong here: bookmarking one track must
            # never hand the user a fully monitored album. The single track's intent is applied
            # afterwards through the normal monitor endpoint, with its rule and mirror (guide §2.2).
            album_id = find_or_create_album(
                conn, artist_id, str(body.get("album_title") or "").strip() or track_title,
                album_type=str(body.get("album_type") or "album"),
                spotify_album_id=str(body.get("album_provider_id") or "").strip() or None,
                source=source, monitored=0)
            known_tracks = {
                int(r["id"]) for r in conn.execute(
                    "SELECT id FROM lib2_tracks WHERE album_id=?", (album_id,))}
            track_id = find_or_create_track(
                conn, album_id, artist_id, track_title, track_number=track_number,
                spotify_track_id=str(body.get("track_provider_id") or "").strip() or None,
                disc_number=disc_number, source=source, monitored=0)
            created = [("album", album_id)] if album_id not in known_albums else []
            if track_id not in known_tracks:
                created.append(("track", track_id))
            if created and created[0][0] == "album":
                # `find_or_create_album` defaults new rows to origin='library' ("has/had files") because
                # it was written for the post-download path. A release the user bookmarked one track of
                # has no files at all — calling it a library release made the UI treat it as complete and
                # never fetch the rest of its tracklist. It stays under "My Library" via its monitored track.
                conn.execute("UPDATE lib2_albums SET origin='discography' WHERE id=?",
                             (album_id,))
            if monitor:
                if _shared_intent():
                    conn.execute("UPDATE lib2_tracks SET monitored=1 WHERE id=?", (track_id,))
                from core.library2.monitor_rules import PROVENANCE_USER, record_rule
                record_rule(conn, "track", track_id, True, PROVENANCE_USER,
                            profile_id=_intent_profile())
                from core.library2.wanted import recompute_wanted_for_entity
                recompute_wanted_for_entity(conn, "tracks", track_id,
                                            profile_id=_intent_profile())
                from core.library2.mirror_outbox import enqueue_projected_tracks
                outbox_ids = enqueue_projected_tracks(
                    conn, [track_id], profile_id=_intent_profile(), user_initiated=True)
            conn.commit()
        finally:
            conn.close()
        if outbox_ids:
            from core.library2.mirror_outbox import drain
            drain(db, ids=outbox_ids)
        if created:
            # A row created from one provider's payload knows one provider. Everything downstream —
            # tracklist resolution, artwork, matching — walks the stored ids, so resolve the rest in
            # the background rather than leaving the release effectively unmatched.
            from core.library2.native_enrich import schedule_native_entity_enrich
            schedule_native_entity_enrich(
                db, created,
                services=(configured_match_services_getter()
                          if configured_match_services_getter else None))
        return jsonify({"success": True, "artist_id": artist_id,
                        "album_id": album_id, "track_id": track_id,
                        "monitored": monitor})

    def _holiday_names(conn, entity: str, eid: int) -> Optional[Dict[str, Any]]:
        """the names (and the album's genres) a holiday flag is keyed by, for one
        row. an artist has none: their genres never make their songs holiday music"""
        if entity == "artist":
            row = conn.execute("SELECT name FROM lib2_artists WHERE id = ?", (eid,)).fetchone()
            return row and {"artist": row[0]}
        if entity == "album":
            row = conn.execute(
                "SELECT ar.name, al.title, al.genres FROM lib2_albums al"
                " JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE al.id = ?",
                (eid,)).fetchone()
            return row and {"artist": row[0], "album": row[1], "genres": [row[2]]}
        if entity == "track":
            row = conn.execute(
                "SELECT ar.name, al.title, t.title, al.genres FROM lib2_tracks t"
                " JOIN lib2_albums al ON al.id = t.album_id"
                " JOIN lib2_artists ar ON ar.id = al.primary_artist_id WHERE t.id = ?",
                (eid,)).fetchone()
            return row and {"artist": row[0], "album": row[1], "title": row[2],
                            "genres": [row[3]]}
        return None

    @_route("/api/library/v2/holiday/<entity>/<int:eid>", methods=["GET", "POST"])
    def lib2_holiday_flag(entity, eid):
        """#2332: is this artist, album or track holiday music, and why. POST
        {"holiday": true | false | null} sets it by hand (null: automatic).
        kept by name, so a rescan or a retag never undoes it."""
        from core import holiday_music as H
        if entity not in H.SCOPES:
            return _fail("entity must be artist, album or track")
        with closing(_conn()) as conn:
            names = _holiday_names(conn, entity, eid)
        if not names:
            return _fail("Not found", 404)
        db = get_database()
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            value = body.get("holiday", None)
            if value not in (True, False, None):
                return _fail("holiday must be true, false or null")
            try:
                H.set_override(db, entity, value, artist=names.get("artist"),
                               album=names.get("album", ""), title=names.get("title", ""))
            except ValueError as exc:
                return _fail(str(exc))
            try:
                from api.discover_routes import invalidate_discover_shelf_cache
                invalidate_discover_shelf_cache()
            except Exception as exc:  # noqa: BLE001 - the shelf catches up on its own
                logger.debug("discover shelf cache not cleared: %s", exc)
        state = H.status(db, artist=names.get("artist"), album=names.get("album", ""),
                         title=names.get("title", ""), genres=names.get("genres") or [])
        return jsonify({"success": True, **state, "season": H.policy(db).to_json()})

    @_route("/api/library/v2/holiday/overrides")
    def lib2_holiday_overrides():
        """every holiday flag set by hand, newest first"""
        from core import holiday_music as H
        return jsonify({"success": True, "overrides": H.list_overrides(get_database())})

    def _from_network(kind: str, id: int, data: Dict[str, Any]) -> None:
        """genres and label MetaSync knows and the library doesn't (#3120)"""
        from core.library2.from_network import fill
        from core.settings import config_manager as cfg
        fill(get_database(), cfg, kind, id, data)

    @_route("/api/library/v2/artists/<int:artist_id>")
    @device_playback
    def lib2_get_artist(artist_id):
        """One artist with their releases. ``?resolve=1``: for a player's page.
        The releases nobody has here come along when this listener plays songs
        that aren't in the library (``listing.status`` "ready", or "pending"
        while the artist's catalogue is fetched: ask again). "off": only what
        is in the library."""
        from core.library2 import queries as Q
        listing = None
        if request.args.get("resolve") == "1":
            listing = _artist_listing(artist_id)
        with closing(_conn()) as conn:
            data = Q.get_artist(conn, artist_id)
            if data is not None:
                from core.library2.release_calendar import coming_for
                data["coming"] = coming_for(conn, artist_id)
        if data is None:
            return _fail("Artist not found", 404)
        _from_network("artist", artist_id, data)
        if listing:
            data["listing"] = {"status": listing}
            for kind in ("albums", "eps", "singles", "appears_on"):
                data[kind] = [e for e in data[kind] if not _is_listed_only(e) or (
                    listing != "off" and kind != "appears_on"
                    and e.get("release_lead_id") in (None, e["id"]))]
        _apply_artwork_urls(data, "artist")
        for entry in data.get("albums", []) + data.get("eps", []) + data.get("singles", []) + data.get("appears_on", []):
            _apply_artwork_urls(entry, "album",
                                prefer_remote=_is_uncached_discography_row(entry))
        return jsonify({"success": True, "artist": data})

    @_route("/api/library/v2/artists/<int:artist_id>/your-plays")
    @device_playback
    def lib2_artist_your_plays(artist_id):
        """you and this artist: your own plays of them from your listening
        pile (plays, first and last listened, rank, the last 12 months and
        the songs you play most). listening null when you never played them."""
        from core.library2.artist_listening import artist_listening
        with closing(_conn()) as conn:
            if not conn.execute("SELECT 1 FROM lib2_artists WHERE id = ?", (artist_id,)).fetchone():
                return _fail("Artist not found", 404)
            try:
                listening = artist_listening(get_database(), conn, artist_id, _profile())
            except Exception as e:  # noqa: BLE001 - the page shows nothing rather than fail
                logger.error("your plays for artist %s failed: %s", artist_id, e)
                return _fail("Could not read your plays", 500)
        return jsonify({"success": True, "listening": listening})

    @_route("/api/library/v2/artists/<int:artist_id>/aliases")
    def lib2_get_artist_aliases(artist_id):
        """§40: the artist's full alias group (canonical + linked aliases —
        works whether ``artist_id`` is itself the canonical row or one of its
        aliases). See docs/library-v2.md §24."""
        from core.library2.artist_aliases import resolve_alias_group
        with closing(_conn()) as conn:
            if not conn.execute(
                    "SELECT 1 FROM lib2_artists WHERE id=?", (artist_id,)).fetchone():
                return _fail("Artist not found", 404)
            group = resolve_alias_group(conn, artist_id)
            rows = conn.execute(
                f"SELECT id, name, image_url, files_under_main FROM lib2_artists "
                f"WHERE id IN ({','.join('?' for _ in group)})",
                tuple(group),
            ).fetchall()
        by_id = {int(r["id"]): dict(r) for r in rows}
        members = [by_id[i] for i in group if i in by_id]
        for m in members:
            _apply_artwork_urls(m, "artist")
            m["music_moved"] = bool(m.pop("files_under_main", 0))
        return jsonify({
            "success": True,
            "canonical_artist_id": group[0],
            "aliases": members,
        })

    @_route("/api/library/v2/artists/<int:artist_id>/link-alias", methods=["POST"])
    def lib2_link_artist_alias(artist_id):
        """§40: mark ``artist_id`` as an alias of another artist row — the same
        real artist under a different, unlinked provider identity. Body
        ``{"alias_of": <artist_id>}``. Both rows keep their own albums/tracks
        (soft link); see docs/library-v2.md §24.

        ``"move_music": true`` (#2948): the alias's albums go to that artist,
        and so does everything that comes in under its name from now on. No
        file is touched: ``moved_albums`` says how many a Retag and an
        Organize of the artist would bring in line. Unlinking undoes it."""
        body = request.get_json(silent=True) or {}
        try:
            alias_of = int(body.get("alias_of"))
        except (TypeError, ValueError):
            return _fail("alias_of must be an integer artist id")
        from core.library2.alias_filing import file_under_main
        from core.library2.artist_aliases import AliasLinkError, link_artist_alias
        from core.library2.artist_merges import forget_apart
        moved = None
        with closing(_conn()) as conn:
            try:
                link_artist_alias(conn, artist_id, alias_of)
                forget_apart(conn, artist_id, alias_of)
                if body.get("move_music") is True:
                    moved = file_under_main(conn, artist_id)["albums"]
            except AliasLinkError as exc:
                conn.rollback()
                return _fail(str(exc), exc.status)
            conn.commit()
        if moved is not None:
            from core.imports.library_names import clear_cache
            clear_cache()  # the next import already asks the new way
        return jsonify({
            "success": True,
            "artist_id": artist_id,
            "canonical_artist_id": alias_of,
            "moved_albums": moved,
        })

    @_route("/api/library/v2/artists/<int:artist_id>/link-alias", methods=["DELETE"])
    def lib2_unlink_artist_alias(artist_id):
        """§40: detach ``artist_id`` from its canonical artist, if any. Music
        that was moved for it (#2948) comes back to it. The pair stays apart:
        a check at the next start made the same link again (#2974)."""
        from core.library2.artist_aliases import AliasLinkError, unlink_artist_alias
        from core.library2.artist_merges import keep_apart
        with closing(_conn()) as conn:
            main = conn.execute("SELECT canonical_artist_id FROM lib2_artists WHERE id=?",
                                (artist_id,)).fetchone()
            try:
                unlink_artist_alias(conn, artist_id)
            except AliasLinkError as exc:
                return _fail(str(exc), exc.status)
            if main and main[0] is not None:
                keep_apart(conn, artist_id, main[0], "unlinked by hand")
            conn.commit()
        from core.imports.library_names import clear_cache
        clear_cache()
        return jsonify({"success": True, "artist_id": artist_id})

    _tracklist_resolves: set = set()
    _tracklist_resolves_lock = threading.Lock()
    # the catalogues players' artist pages asked for: being fetched, and when
    # each last ended. two at a time, someone flipping through artists starts many
    _artist_listings: set = set()
    _artist_listed: dict = {}
    _artist_listings_lock = threading.Lock()
    _artist_listing_slots = threading.BoundedSemaphore(2)

    def _tracklist_resolve_pending(album_id: int) -> bool:
        with _tracklist_resolves_lock:
            return int(album_id) in _tracklist_resolves

    def _artist_listing(artist_id: int) -> str:
        """Where a player's page is with an artist's full catalogue: "off",
        "pending" or "ready". Starts the fetch when it is due; it only lists
        releases, nothing is monitored or wished for."""
        from api.player_missing import lists_unowned
        from core.library2.discography import player_listing_due
        artist_id = int(artist_id)
        try:
            if not lists_unowned():
                return "off"
            with _artist_listings_lock:
                if artist_id in _artist_listings:
                    return "pending"
                # a provider that had nothing is not asked again by every poll
                if time.monotonic() - _artist_listed.get(artist_id, float("-inf")) < 3600:
                    return "ready"
            if not player_listing_due(get_database(), artist_id):
                return "ready"
            with _artist_listings_lock:
                if artist_id in _artist_listings:
                    return "pending"
                _artist_listings.add(artist_id)
        except Exception as e:  # noqa: BLE001 - the page shows what's in the library
            logger.warning("artist listing check failed (%s): %s", artist_id, e)
            return "off"

        def _run() -> None:
            try:
                from core.library2.discography import expand_artist_discography
                with _artist_listing_slots:
                    expand_artist_discography(get_database(), artist_id)
            except Exception as e:  # noqa: BLE001
                logger.warning("artist listing failed (%s): %s", artist_id, e)
            finally:
                with _artist_listings_lock:
                    _artist_listings.discard(artist_id)
                    _artist_listed[artist_id] = time.monotonic()

        threading.Thread(target=carrying_scope(_run), name=f"lib2-listing-{artist_id}",
                         daemon=True).start()
        return "pending"

    def _schedule_tracklist_resolve(album_id: int) -> None:
        """Resolve one album's provider tracklist in the background.

        Single-flight per album: the page polls while it runs, and a poll must
        not queue another provider walk behind the one already in flight.
        """
        album_id = int(album_id)
        with _tracklist_resolves_lock:
            if album_id in _tracklist_resolves:
                return
            _tracklist_resolves.add(album_id)

        def _run() -> None:
            worker_conn = None
            try:
                database = get_database()
                worker_conn = database._get_connection()
                # flagged first, so a crash mid-resolve leaves it set: safe,
                # the in-flight guard is per-process and the next open
                # reschedules it
                try:
                    worker_conn.execute(
                        "UPDATE lib2_albums SET tracklist_status='pending' WHERE id=?",
                        (album_id,))
                    worker_conn.commit()
                except Exception as e:  # noqa: BLE001 - the resolve still runs
                    logger.debug("tracklist pending flag failed (%s): %s", album_id, e)
                from core.library2.completeness import load_album_catalogue
                from core.library2.mirror_outbox import drain_since, queue_mark
                # the landed tracks queue the wish for them (review 5 R5-B-1):
                # deliver it now, not at the hourly reconcile
                try:
                    mark = queue_mark(worker_conn)
                except Exception as e:  # noqa: BLE001 - no outbox: nothing to deliver
                    logger.debug("tracklist resolve outbox mark failed (%s): %s", album_id, e)
                    mark = None

                def _deliver() -> None:
                    if mark is None:
                        return
                    try:
                        drain_since(database, mark)
                    except Exception as e:  # noqa: BLE001 - the rows stay queued
                        logger.debug("tracklist wishes not delivered (%s): %s", album_id, e)

                # the tracklist lands (and the polling page shows it, and the
                # wishlist gets its songs) before the slow all-services
                # enrichment runs
                resolved = load_album_catalogue(
                    database, config_manager, worker_conn, album_id,
                    services=(configured_match_services_getter()
                              if configured_match_services_getter else None),
                    tracklist_first=True, on_tracklist=_deliver)
                if not resolved:
                    # Nothing came back. Leaving the row 'pending' would make
                    # the client poll forever for a tracklist no provider has.
                    worker_conn.execute(
                        "UPDATE lib2_albums SET tracklist_status='failed' "
                        "WHERE id=? AND tracklist_status='pending'", (album_id,))
                    worker_conn.commit()
                else:
                    _deliver()
            except Exception as e:  # noqa: BLE001
                logger.debug("background tracklist resolve failed (%s): %s", album_id, e)
            finally:
                if worker_conn is not None:
                    try:
                        worker_conn.close()
                    except Exception as e:  # noqa: BLE001
                        logger.debug("tracklist resolve close failed: %s", e)
                with _tracklist_resolves_lock:
                    _tracklist_resolves.discard(album_id)

        threading.Thread(target=carrying_scope(_run), name=f"lib2-tracklist-{album_id}",
                         daemon=True).start()

    @_route("/api/library/v2/albums/<int:album_id>")
    @device_playback
    def lib2_get_album(album_id):
        from core.library2 import queries as Q
        with closing(_conn()) as conn:
            # ``?resolve=1``: materialize the provider tracklist first, so a
            # discography-only release (no track rows yet) shows its real
            # tracklist when the user expands it — Lidarr-style.
            if request.args.get("resolve") == "1" and not _tracklist_resolve_pending(album_id):
                from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION
                # Not "has ANY track": bookmarking one top track materializes
                # exactly that recording, which left the release looking like a
                # one-track album forever — the guard saw a track row and
                # stopped. Resolve whenever the rows do not yet cover the
                # release, so the rest of the tracklist appears alongside it
                # (unmonitored, which is correct — only that one track is
                # wanted). `_persist_tracklist_tracks` matches existing rows by
                # disc+track number and leaves them in place, so this only
                # ever adds.
                counts = conn.execute(
                    "SELECT (SELECT COUNT(*) FROM lib2_tracks WHERE album_id=a.id) AS have, "
                    "       COALESCE(a.expected_track_count, 0) AS expected, "
                    "       COALESCE(a.tracklist_status, 'idle') AS status, "
                    "       (SELECT ps.parser_version "
                    "          FROM library_provider_snapshots ps "
                    "         WHERE ps.entity_type='album' AND ps.entity_id=a.id "
                    "           AND ps.scope='tracklist' "
                    "         ORDER BY ps.fetched_at DESC, ps.id DESC LIMIT 1) "
                    "         AS tracklist_parser_version "
                    "  FROM lib2_albums a WHERE a.id=?", (album_id,)
                ).fetchone()
                # `tracklist_status` is the honest signal: a release whose
                # tracklist was never fetched is 'idle', and one track row does
                # not make it complete. Counting alone cannot tell a genuine
                # one-track single from a release where a bookmark materialized
                # exactly one recording — both have have=1 and expected=0.
                if counts is not None and (
                        counts["status"] != "ready"
                        or counts["have"] < counts["expected"]
                        or (
                            counts["tracklist_parser_version"] is not None
                            and counts["tracklist_parser_version"]
                            != TRACKLIST_PARSER_VERSION
                        )):
                    # Off the request thread. Resolving means a chain of
                    # blocking provider calls; doing it inline made opening a
                    # release hang the page, and — because the walk also writes
                    # — held SQLite's single write lock long enough to fail
                    # every other request with "database is locked". The client
                    # gets what exists now plus `tracklist_sync.status`, and
                    # refetches when the build lands.
                    # This response says "pending" (the in-flight check below)
                    # so the client polls instead of taking a partial list as
                    # final. The stored flag is written by the resolve itself:
                    # written here, a read waited on SQLite's write lock behind
                    # whatever else was writing, and an album took 22-36s to
                    # open from the TV's Recently Added Music row.
                    _schedule_tracklist_resolve(album_id)
            data = Q.get_album(conn, album_id)
        if data is None:
            return _fail("Album not found", 404)
        # A resolve already in flight (an earlier open, a poll) did not flag
        # this response; without "pending" the page stopped polling and showed
        # the tracks only after leaving and reopening the album.
        sync = data.get("tracklist_sync") or {}
        if _tracklist_resolve_pending(album_id) and sync.get("status") != "ready":
            data["tracklist_sync"] = {**sync, "status": "pending"}
        _apply_artwork_urls(data, "album")
        _from_network("album", album_id, data)
        return jsonify({"success": True, "album": data})

    @_route("/api/library/v2/albums/<int:album_id>/credits")
    def lib2_album_credits(album_id):
        """Who made this album, from MusicBrainz: asked by the album page after
        it has drawn, and kept for weeks (core/metadata/connections.py).
        ``success`` is false when MusicBrainz didn't answer."""
        from core.metadata.connections import add_library_ids, album_credits
        from core.musicbrainz_service import get_musicbrainz_service
        with closing(_conn()) as conn:
            row = conn.execute(
                """SELECT a.musicbrainz_id, a.musicbrainz_release_group_id,
                          COALESCE(NULLIF(a.expected_track_count, 0),
                                   (SELECT COUNT(*) FROM lib2_tracks t WHERE t.album_id=a.id)) AS tracks
                     FROM lib2_albums a WHERE a.id=?""", (album_id,)).fetchone()
        if row is None:
            return _fail("Album not found", 404)
        # the connection is closed: MusicBrainz can take its time
        found = album_credits(
            get_musicbrainz_service(), release_id=row["musicbrainz_id"],
            release_group_id=row["musicbrainz_release_group_id"], track_count=int(row["tracks"] or 0))
        if found is None:
            return jsonify({"success": False, "error": "MusicBrainz didn't answer", "release": None, "groups": []})
        with closing(_conn()) as conn:
            add_library_ids(conn, [p for group in found["groups"] for p in group["people"]])
        return jsonify({"success": True, **found})

    @_route("/api/library/v2/tracks/<int:track_id>")
    def lib2_get_track(track_id):
        from core.library2 import queries as Q
        with closing(_conn()) as conn:
            data = Q.get_track(conn, track_id)
        if data is None:
            return _fail("Track not found", 404)
        return jsonify({"success": True, "track": data})

    @_route("/api/library/v2/tracks/<int:track_id>/versions")
    def lib2_track_versions(track_id):
        """The rows a track's "N versions" label expands into: every file of
        the track, each serialized as the track with that file in it."""
        from core.library2 import queries as Q
        with closing(_conn()) as conn:
            versions = Q.track_versions(conn, track_id)
        if versions is None:
            return _fail("Track not found", 404)
        return jsonify({"success": True, "versions": versions})

    @_route("/api/library/v2/tracks/<int:track_id>/source-info")
    def lib2_track_source_info(track_id):
        """Download provenance for a track (legacy 'Source Info' popover parity)."""
        from core.library2.source_info import track_source_info
        from core.library2.manual_skips import skip_history_for_path
        from core.library2.track_files import track_file_row
        file_id = request.args.get("file_id")
        if file_id is not None and not file_id.isdigit():
            return _fail("file_id must be an integer")
        with closing(_conn()) as conn:
            downloads = track_source_info(conn, track_id)
            file_row = track_file_row(conn, track_id, int(file_id) if file_id else None)
            manual_skips = skip_history_for_path(conn, file_row["path"]) if file_row else []
        return jsonify({"success": True, "downloads": downloads, "manual_skips": manual_skips})

    @_route("/api/library/v2/tracks/<int:track_id>/file-tags")
    def lib2_track_file_tags(track_id):
        """Live embedded tags + lyrics read straight from the file (§18.1).

        Reuses ``core.library.file_tags.read_embedded_tags`` — the same
        pure-mutagen reader backing the legacy Audit Trail modal — instead of
        ``core.tag_writer.read_file_tags`` (that one is shaped for DB-diffing
        and doesn't surface lyrics or the full tag set).
        """
        from core.library2.paths import resolve_lib2_path
        from core.library2.track_files import track_file_row
        file_id = request.args.get("file_id")
        if file_id is not None and not file_id.isdigit():
            return _fail("file_id must be an integer")
        with closing(_conn()) as conn:
            file_row = track_file_row(conn, track_id, int(file_id) if file_id else None)
            if not file_row or not file_row.get("path"):
                return jsonify({"success": True, "available": False, "reason": "No file on this track."})
            abs_path = resolve_lib2_path(file_row["path"])
            target_path = abs_path or file_row["path"]
            from core.library.file_tags import read_embedded_tags
            from core.metadata.consensus import get_track_provenance
            from core.metadata.field_locks import locked_fields_for_file
            result = read_embedded_tags(target_path)
            provenance = get_track_provenance(conn, track_id)
            locked = sorted(locked_fields_for_file(target_path, conn=conn, track_id=track_id))
        return jsonify({
            "success": True,
            **result,
            "provenance": provenance,
            "locked_fields": locked,
        })

    @_route("/api/library/v2/tracks/<int:track_id>/file-tags/edit", methods=["POST"])
    def lib2_track_file_tags_edit(track_id):
        """Edit or delete a single embedded tag in a track's file."""
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict) or "key" not in body:
            return _fail("JSON body must contain 'key'")
        # iss29-D08: `{"key": 5}` used to raise AttributeError on `.strip()`.
        # There is no Flask errorhandler anywhere in this project, so the client
        # got an HTML 500 page instead of the JSON error shape every other
        # branch here returns — unparseable by the caller.
        if not isinstance(body["key"], str):
            return _fail("'key' must be a string")
        key = body["key"].strip()
        if not key:
            return _fail("'key' must not be empty")
        value = body.get("value")
        if value is not None and not isinstance(value, str):
            value = str(value)
        elif value is not None:
            value = value.strip()

        file_id = body.get("file_id")
        if file_id is not None and (isinstance(file_id, bool) or not isinstance(file_id, int)):
            return _fail("'file_id' must be an integer")

        from core.library2.paths import resolve_lib2_path
        from core.library2.track_files import track_file_row
        with closing(_conn()) as conn:
            file_row = track_file_row(conn, track_id, file_id)
            if not file_row or not file_row.get("path"):
                return _fail("No file on this track.")
            abs_path = resolve_lib2_path(file_row["path"])
            target_path = abs_path or file_row["path"]
            action = str(body.get("action") or "").strip().lower()
            if action in ("lock", "unlock"):
                from core.metadata.field_locks import lock_field, locked_fields_for_file, unlock_field
                if action == "lock":
                    lock_field(conn, target_path, key, track_id=track_id, reason="manual")
                else:
                    unlock_field(conn, target_path, key, track_id=track_id)
                conn.commit()
                return jsonify({
                    "success": True,
                    "locked_fields": sorted(
                        locked_fields_for_file(target_path, conn=conn, track_id=track_id)
                    ),
                })

        from core.library.file_tags import write_embedded_tag
        res = write_embedded_tag(
            target_path,
            key,
            value,
            override_lock=bool(body.get("override_lock")),
            track_id=track_id,
        )
        if res.get("success") and body.get("lock") is True:
            from core.metadata.field_locks import lock_field
            with closing(_conn()) as conn:
                lock_field(conn, target_path, key, track_id=track_id, reason="manual")
                conn.commit()
        return jsonify(res)

    def _resolve_tag_history_specs(conn, raw_files):
        """Resolve incoming tag-history file specs strictly by ``track_id`` (library files only)."""
        from core.library2.paths import resolve_lib2_path
        from core.library2.track_files import track_file_row

        specs = []
        for item in raw_files or ():
            if not isinstance(item, dict):
                continue
            track_id = item.get("track_id")
            if track_id is None:
                continue
            try:
                tid_int = int(track_id)
            except (TypeError, ValueError):
                continue
            row = track_file_row(conn, tid_int, None)
            if not row or not row.get("path"):
                continue
            file_path = resolve_lib2_path(row["path"]) or row["path"]
            if not file_path:
                continue
            spec = {
                "file_path": str(file_path),
                "track_id": tid_int,
                "fields": item.get("fields") if isinstance(item.get("fields"), dict) else {},
                "clear": item.get("clear") if isinstance(item.get("clear"), list) else [],
            }
            if isinstance(item.get("selected_fields"), list):
                spec["selected_fields"] = item["selected_fields"]
            specs.append(spec)
        return specs

    @_route("/api/library/v2/tag-history/preview", methods=["POST"])
    def lib2_tag_history_preview():
        """Preview side-by-side before/after tag diffs for library tracks without writing."""
        body = request.get_json(silent=True) or {}
        raw_files = body.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            return _fail("files array is required")
        if any(isinstance(i, dict) and i.get("file_path") and i.get("track_id") is None for i in raw_files):
            return _fail("track_id is required; raw file_path is not accepted")
        from core.metadata.tag_history import preview_batch_tag_changes
        with closing(_conn()) as conn:
            specs = _resolve_tag_history_specs(conn, raw_files)
            previews = preview_batch_tag_changes(specs, conn=conn)
        return jsonify({"success": True, "previews": previews})

    @_route("/api/library/v2/tag-history/apply", methods=["POST"])
    def lib2_tag_history_apply():
        """Apply all or selected tag fields across library tracks and record undo history."""
        body = request.get_json(silent=True) or {}
        raw_files = body.get("files")
        if not isinstance(raw_files, list) or not raw_files:
            return _fail("files array is required")
        if any(isinstance(i, dict) and i.get("file_path") and i.get("track_id") is None for i in raw_files):
            return _fail("track_id is required; raw file_path is not accepted")
        label = str(body.get("label") or "Tag update").strip() or "Tag update"
        selected_fields = body.get("selected_fields")
        if selected_fields is not None and not isinstance(selected_fields, list):
            return _fail("selected_fields must be a string array")

        from core.metadata.tag_history import apply_batch_tag_changes
        with closing(_conn()) as conn:
            specs = _resolve_tag_history_specs(conn, raw_files)
            res = apply_batch_tag_changes(
                conn,
                specs,
                label=label,
                selected_fields=selected_fields,
                force_locked=False,
            )
            conn.commit()
        return jsonify(res)

    @_route("/api/library/v2/tag-history/batches")
    def lib2_tag_history_batches():
        """List recent music tag write batches available for one-click undo."""
        raw_limit = request.args.get("limit", "20")
        try:
            limit = max(1, min(100, int(raw_limit)))
        except (TypeError, ValueError):
            limit = 20
        from core.metadata.tag_history import list_tag_batches
        with closing(_conn()) as conn:
            batches = list_tag_batches(conn, limit=limit)
        return jsonify({"success": True, "batches": batches})

    @_route("/api/library/v2/tag-history/batches/<batch_id>/undo", methods=["POST"])
    def lib2_tag_history_undo(batch_id):
        """One-click undo of a recorded music tag batch."""
        from core.library2.paths import resolve_lib2_path
        from core.metadata.tag_history import undo_tag_batch
        with closing(_conn()) as conn:
            res = undo_tag_batch(conn, batch_id, resolve_path=resolve_lib2_path)
            conn.commit()
        status = 200 if res.get("success") else 400
        return jsonify(res), status

    @_route("/api/library/v2/title-heals")
    def lib2_title_heals():
        """Track titles the scan took back from their files (#2549), newest first."""
        from core.library2.title_heals import list_title_heals
        # the whole library's renames, across every profile's history: admin only
        if not _is_admin():
            return _fail("Title heals need an admin profile", 403)
        with closing(_conn()) as conn:
            heals = list_title_heals(conn, limit=200)
        return jsonify({"success": True, "heals": heals})

    @_route("/api/library/v2/title-heals/<int:heal_id>/undo", methods=["POST"])
    def lib2_title_heal_undo(heal_id):
        """Put a healed title back; the scan never heals that track again."""
        from core.library2.title_heals import undo_title_heal
        with closing(_conn()) as conn:
            res = undo_title_heal(conn, heal_id)
            conn.commit()
        return jsonify(res), (200 if res.get("success") else 400)

    @_route("/api/library/v2/metadata-history")
    def lib2_metadata_history():
        """Who changed which catalogue field, when, from what to what.

        ``entity_type`` (artist/album/track), one of them with ``entity_id``, or ``run_id``,
        only some ``fields`` (comma separated), of a ``writer``, from a
        ``source``, ``since`` and ``until`` a time. ``list`` runs or changes:
        unless said the runs, newest first, when neither an entity nor a run is
        named. ``history`` ids: the provider ids instead of the fields."""
        from core.library2 import field_history
        # every profile's library reads this one catalogue: admin only
        if not _is_admin():
            return _fail("The metadata history needs an admin profile", 403)
        kind, run_id = str(request.args.get("entity_type") or "").strip().lower(), request.args.get("run_id")
        if kind and kind not in field_history.TABLES:
            return _fail(f"entity_type must be one of {', '.join(field_history.TABLES)}")
        try:
            entity_ids = [int(request.args["entity_id"])] if kind and request.args.get("entity_id") else ()
            limit = min(max(int(request.args.get("limit", 200)), 1), 2000)
            offset = max(int(request.args.get("offset", 0)), 0)
        except (TypeError, ValueError):
            return _fail("entity_id, limit and offset must be integers")
        history = request.args.get("history") or "values"
        if history not in field_history.HISTORIES:
            return _fail(f"history must be one of {', '.join(field_history.HISTORIES)}")
        asked = {"history": history, "entity_type": kind or None, "entity_ids": entity_ids,
                 "run_id": run_id, "offset": offset,
                 "fields": [f.strip() for f in str(request.args.get("fields") or "").split(",") if f.strip()],
                 **{key: request.args.get(key) for key in ("writer", "source", "since", "until")}}
        with closing(_conn()) as conn:
            if (request.args.get("list") or ("changes" if kind or run_id else "runs")) == "runs":
                return jsonify({"success": True, "runs": field_history.runs(conn, limit=min(limit, 201), **asked)})
            found = field_history.changes(conn, limit=limit, **asked)
            called = field_history.names(conn, found)
        return jsonify({"success": True, "changes": [
            {**row, "name": called.get((row["entity_type"], row["entity_id"]))} for row in found]})

    @_route("/api/library/v2/metadata-history/revert", methods=["POST"])
    def lib2_metadata_history_revert():
        """Take changes back: of one run (``run_id``), some (``change_ids``) or
        everything about one row (``entity_type``, ``entity_id``), all of it or
        only ``fields``. ``dry_run`` (the default) says what would happen."""
        from core.library2 import field_history
        if not _is_admin():
            return _fail("Taking metadata back needs an admin profile", 403)
        body = request.get_json(silent=True) or {}
        dry_run = body.get("dry_run") is not False
        kind = str(body.get("entity_type") or "").strip().lower()
        try:
            change_ids = [int(i) for i in body.get("change_ids") or []]
            entity = (kind, int(body["entity_id"])) if kind in field_history.TABLES else None
            fields = [str(f) for f in body.get("fields") or []]
        except (KeyError, TypeError, ValueError):
            return _fail("entity_id and change_ids must be integers")
        if not (body.get("run_id") or change_ids or entity):
            return _fail("Say which run, changes or entity to take back")
        with closing(_conn()) as conn:
            with field_history.written_by("rollback", f"rollback:{uuid.uuid4().hex[:12]}"):
                done = field_history.revert(conn, run_id=body.get("run_id"), change_ids=change_ids, entity=entity,
                                            fields=fields, dry_run=dry_run)
                conn.commit()
        tracks, projection = done.pop("tracks"), None
        if not dry_run and tracks:
            # the files are Re-tag's and Reorganize's, by their own settings
            worker = repair_worker_getter() if repair_worker_getter else None
            projection = worker.request_projection(tracks, reason="Metadata taken back") if worker else None
        if not dry_run and not done["reverted"]:
            why = ("it has changed again since" if done["changed_since"] else "the album is locked" if done["locked"]
                   else "there is nothing left to take back")
            return jsonify({"success": False, "error": f"Nothing was changed: {why}", **done}), 400
        return jsonify({"success": True, "dry_run": dry_run, "songs": len(tracks), "projection": projection,
                        "counts": {key: len(rows) for key, rows in done.items()},
                        **{key: rows[:500] for key, rows in done.items()}})

    @_route("/api/library/v2/metadata-history/adopt-backup", methods=["POST"])
    def lib2_metadata_history_adopt_backup():
        """Read what changed since one of the database's own backups into the
        history, for the time before it was kept. Changes no metadata."""
        from core.db_integrity import list_backups
        from core.library2.field_history import adopt_backup
        if not _is_admin():
            return _fail("Reading a backup needs an admin profile", 403)
        name = str((request.get_json(silent=True) or {}).get("filename") or "")
        with closing(_conn()) as conn:
            path = next((p for p in list_backups(conn.execute("PRAGMA database_list").fetchone()[2])
                         if os.path.basename(p) == name), None)
            if path is None:
                return _fail("There is no such backup", 404)
            found = adopt_backup(conn, path, label=name.rsplit(".backup_", 1)[-1])
            conn.commit()
        return jsonify({"success": True, **found})

    @_route("/api/library/v2/tag-health")
    def lib2_tag_health():
        """Library-wide Tag Health score, letter grade, and actionable issue summary (Phase 8)."""
        from core.metadata.make_perfect import get_active_library_run
        from core.metadata.tag_health import library_tag_health
        from core.metadata.tag_health_i18n import localize_tag_health
        with closing(_conn()) as conn:
            health = library_tag_health(conn)
            active_run = get_active_library_run(conn)
        payload = {"success": True, **localize_tag_health(health)}
        if active_run is not None:
            payload["active_run"] = active_run
        return jsonify(payload)

    @_route("/api/library/v2/albums/<int:album_id>/tag-health")
    def lib2_album_tag_health(album_id):
        """Per-album Tag Health score, grade, and badge (Phase 8)."""
        from core.metadata.tag_health import album_tag_health
        with closing(_conn()) as conn:
            health = album_tag_health(conn, album_id)
        return jsonify({"success": True, **health})

    @_route("/api/library/v2/make-it-perfect", methods=["POST"])
    def lib2_make_it_perfect():
        """Preview (paged dry_run=True) or start/resume a background Make it perfect run (Phase 8)."""
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or "").strip().lower()
        entity_id = body.get("entity_id")
        dry_run = bool(body.get("dry_run", True))
        run_id = body.get("run_id")

        from core.library2.paths import resolve_lib2_path
        from core.metadata.make_perfect import (
            VALID_SCOPES,
            acquire_perfect_run_slot,
            get_shutdown_event,
            governor_should_yield,
            release_perfect_run_slot,
            run_make_it_perfect,
        )
        if scope not in VALID_SCOPES:
            return _fail(f"Invalid scope: {scope!r}")
        if scope != "library" and entity_id is None:
            return _fail(f"entity_id is required for scope={scope!r}")
        if entity_id is not None:
            if isinstance(entity_id, bool):
                return _fail("entity_id must be an integer")
            try:
                eid_int = int(entity_id)
            except (TypeError, ValueError):
                return _fail("entity_id must be an integer")
        else:
            eid_int = None

        if dry_run:
            # Always page previews so library/artist dry_run never blocks the request.
            try:
                limit = max(1, min(200, int(body.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            try:
                after_id = max(0, int(body.get("after_track_id", 0)))
            except (TypeError, ValueError):
                after_id = 0
            with closing(_conn()) as conn:
                res = run_make_it_perfect(
                    conn,
                    scope,
                    eid_int,
                    run_id=run_id,
                    dry_run=True,
                    preview_limit=limit,
                    after_track_id=after_id,
                    resolve_path=resolve_lib2_path,
                )
            return jsonify(res), (200 if res.get("success") else 400)

        import uuid
        assigned_id = str(run_id) if run_id else uuid.uuid4().hex
        conflict = acquire_perfect_run_slot(assigned_id, scope, eid_int)
        if conflict is not None:
            return _fail(
                f"Another Make it perfect run is already active for an overlapping scope (run_id={conflict})",
                409,
            )

        def _bg():
            try:
                with closing(_conn()) as bg_conn:
                    run_make_it_perfect(
                        bg_conn,
                        scope,
                        eid_int,
                        run_id=assigned_id,
                        dry_run=False,
                        resolve_path=resolve_lib2_path,
                        should_yield=governor_should_yield,
                        wait_on_yield=True,
                        cancel_event=get_shutdown_event(),
                    )
                    bg_conn.commit()
            finally:
                release_perfect_run_slot(assigned_id)

        threading.Thread(target=carrying_scope(_bg), name=f"make-perfect-{assigned_id[:8]}",
                         daemon=True).start()
        return jsonify({"success": True, "run_id": assigned_id, "status": "queued"})

    @_route("/api/library/v2/make-it-perfect/runs/<run_id>")
    def lib2_make_it_perfect_status(run_id):
        """Poll status of a Make it perfect run from lib2_perfect_runs (Phase 8)."""
        with closing(_conn()) as conn:
            has_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='lib2_perfect_runs'"
            ).fetchone()
            if not has_tbl:
                return _fail("Run not found", 404)
            row = conn.execute(
                "SELECT run_id, scope, entity_id, status, total_tracks, processed_tracks, "
                "updated_files, skipped_locked, last_track_id, batch_id, error, created_at, updated_at "
                "FROM lib2_perfect_runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if not row:
            return _fail("Run not found", 404)
        return jsonify({
            "success": True,
            "run": {
                "run_id": row[0],
                "scope": row[1],
                "entity_id": row[2],
                "status": row[3],
                "total_tracks": int(row[4] or 0),
                "processed_tracks": int(row[5] or 0),
                "updated_files": int(row[6] or 0),
                "skipped_locked": int(row[7] or 0),
                "last_track_id": int(row[8] or 0),
                "batch_id": row[9],
                "error": row[10],
                "created_at": row[11],
                "updated_at": row[12],
            },
        })

    @_route("/api/library/v2/make-it-perfect/runs/<run_id>/stop", methods=["POST"])
    def lib2_make_it_perfect_stop(run_id):
        """Stop a Make it perfect run permanently (status='stopped', not resumed on restart)."""
        from core.metadata.make_perfect import stop_perfect_run

        with closing(_conn()) as conn:
            res = stop_perfect_run(conn, run_id)
        if res.get("not_found"):
            return _fail(res.get("error") or "Run not found", 404)
        return jsonify(res)

    @_route("/api/library/v2/presets/managed-library", methods=["GET", "POST"])
    def lib2_managed_library_preset():
        """Inspect or apply the Managed library onboarding preset (Phase 13)."""
        from core.metadata.common import get_config_manager
        from core.metadata.managed_library_preset import (
            apply_managed_library_preset,
            describe_managed_library_preset,
        )
        cfg = get_config_manager()
        if request.method == "GET":
            from core.metadata.tag_health_i18n import localize_preset
            return jsonify({"success": True, **localize_preset(describe_managed_library_preset(cfg))})
        body = request.get_json(silent=True) or {}
        exclude = body.get("exclude_keys") or ()
        overrides = body.get("overrides") if isinstance(body.get("overrides"), dict) else None
        worker = repair_worker_getter() if repair_worker_getter else None
        res = apply_managed_library_preset(
            cfg, exclude_keys=exclude, overrides=overrides,
            set_job_enabled=worker.set_job_enabled if worker is not None else None)
        return jsonify(res)

    @_route("/api/library/v2/unmatched")
    def lib2_unmatched():
        """The files filed under Unknown Artist, each with its best guess:
        the album its folder holds, the title its name gives, and the
        matched copy it duplicates (core/library2/unmatched_review)."""
        from core.library2.unmatched_matcher import get_unmatched_matcher
        from core.library2.unmatched_review import list_unmatched
        with closing(_conn()) as conn:
            tracks = list_unmatched(conn)
        matcher = get_unmatched_matcher()
        return jsonify({"success": True, "tracks": tracks,
                        "matcher": matcher.status() if matcher else None})

    @_route("/api/library/v2/unmatched/match", methods=["POST"])
    def lib2_unmatched_match():
        """Wake the background matcher now (the review asks when it opens on
        files nothing has looked at yet)."""
        from core.library2.unmatched_matcher import get_unmatched_matcher
        matcher = get_unmatched_matcher()
        if matcher is None:
            return _fail("The background matcher isn't running", 503)
        matcher.nudge()
        return jsonify({"success": True, "matcher": matcher.status()})

    @_route("/api/library/v2/unmatched/<int:file_id>/identify", methods=["POST"])
    def lib2_unmatched_identify(file_id):
        """Fingerprint one unmatched file with AcoustID and rank the releases
        it could be (core/library2/unmatched_identify). POST: it spends the
        AcoustID key and the metadata source's rate, so it's the admin's."""
        from core.library2.unmatched_identify import identify_file
        with closing(_conn()) as conn:
            result = identify_file(conn, file_id)
        if result is None:
            return _fail("That file has a match now", 404)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/artists/<int:artist_id>/match-status")
    def lib2_artist_match_status(artist_id):
        """Per-provider metadata match chips for an artist (legacy parity)."""
        from core.library2.match_status import (
            artist_enrichment_coverage, entity_match_status,
        )
        available = configured_match_services_getter() if configured_match_services_getter else None
        with closing(_conn()) as conn:
            services = entity_match_status(conn, "artist", artist_id, available_services=available)
            # ldp-05: the rich header's enrichment rings. Same request as the
            # chips it sits under — no second round trip for one panel.
            coverage = artist_enrichment_coverage(conn, artist_id)
        return jsonify({"success": True, "services": services,
                        "enrichment_coverage": coverage})

    @_route("/api/library/v2/albums/<int:album_id>/match-status")
    def lib2_album_match_status(album_id):
        """Album chips + per-track chip map in one batched read (legacy parity)."""
        from core.library2.match_status import album_match_bundle
        available = configured_match_services_getter() if configured_match_services_getter else None
        with closing(_conn()) as conn:
            bundle = album_match_bundle(conn, album_id, available_services=available)
        return jsonify({"success": True, **bundle})

    @_route("/api/library/v2/albums/<int:album_id>/versions")
    def lib2_album_versions(album_id):
        """#2145: the album's other versions (musicbrainz release group + the
        primary source's same-title releases). ``?q=`` searches: this artist's
        releases first, then everybody else's (#2978)."""
        from core.library2 import album_versions
        query = request.args.get("q")
        if query is not None:
            payload = album_versions.search_versions(get_database(), album_id, query)
        else:
            payload = album_versions.list_versions(get_database(), album_id)
        if payload is None:
            return _fail("Album not found", 404)
        return jsonify({"success": True, **payload})

    @_route("/api/library/v2/albums/<int:album_id>/versions/preview", methods=["POST"])
    def lib2_album_version_preview(album_id):
        """What switching to one version changes, before anything is written."""
        from core.library2.album_versions import preview_version
        body = request.get_json(silent=True) or {}
        payload = preview_version(get_database(), album_id, body.get("source"),
                                  body.get("release_id"), title=body.get("title"))
        return jsonify(payload), (200 if payload.get("success") else 400)

    @_route("/api/library/v2/albums/<int:album_id>/versions/apply", methods=["POST"])
    def lib2_album_version_apply(album_id):
        """Point the album at the picked version: the manual album match (#758).
        #2178: ``version`` (the picked row) puts its title, type and date on
        the album; ``merge_album_id`` merges an album that is the same edition.
        #2978: a release that isn't the album's artist's files the album under
        its own (``filed_under``)."""
        from core.library2.album_versions import apply_version
        body = request.get_json(silent=True) or {}
        version = body.get("version") if isinstance(body.get("version"), dict) else None
        payload = apply_version(get_database(), album_id, body.get("source"),
                                body.get("release_id"), actor=f"profile:{_profile()}",
                                version=version, merge_album_id=body.get("merge_album_id"))
        if not payload.get("success"):
            return jsonify(payload), 400
        from core.enrichment.unmatched import invalidate_unmatched_snapshots
        invalidate_unmatched_snapshots()
        # the new release's guests, same as a manual match
        from core.library2.provider_credits import schedule_match_credits
        schedule_match_credits(get_database(), "album", payload["album_id"], payload["source"],
                               payload["release_id"])
        return jsonify(payload)

    @_route("/api/library/v2/albums/<int:album_id>/stray-tracks", methods=["GET", "POST"])
    def lib2_album_stray_tracks(album_id):
        """songs the album holds that its matched release doesn't: leftovers
        from earlier matches and downloads (a second track 1, a second track
        2). GET lists them; POST {"track_ids": [...]} removes those still
        strays. a song with a file or one you hearted is never one"""
        from core.library2.completeness import remove_stray_tracks, stray_tracks
        db = get_database()
        with closing(db._get_connection()) as conn:
            if not conn.execute("SELECT 1 FROM lib2_albums WHERE id=?", (album_id,)).fetchone():
                return _fail("Album not found", 404)
            if request.method == "POST":
                body = request.get_json(silent=True) or {}
                ids = body.get("track_ids")
                if not isinstance(ids, list) or not all(isinstance(v, int) for v in ids):
                    return _fail("track_ids must be a list of integers")
                removed = remove_stray_tracks(conn, album_id, ids)
                conn.commit()
                if removed:
                    from core.library2.validation import notify_changes
                    notify_changes([])
                return jsonify({"success": True, "removed": removed,
                                "tracks": stray_tracks(conn, album_id)})
            return jsonify({"success": True, "tracks": stray_tracks(conn, album_id)})

    @_route("/api/library/v2/albums/<int:album_id>/edition-retag/preview", methods=["POST"])
    def lib2_album_edition_retag_preview(album_id):
        """What writing a release into the album's files changes, file by
        file, before anything is written. Body ``{source, release_id}`` for
        a version not pinned yet; empty for the album's pinned release."""
        from core.library2 import edition_retag
        body = request.get_json(silent=True) or {}
        source, release_id = body.get("source"), body.get("release_id")
        if bool(source) != bool(release_id):
            return _fail("source and release_id go together")
        try:
            result = edition_retag.plan(get_database(), album_id, source=source or None,
                                        release_id=release_id or None)
        except edition_retag.EditionRetagError as exc:
            return _fail(str(exc))
        return jsonify({"success": True, **edition_retag.public_plan(result)})

    @_route("/api/library/v2/albums/<int:album_id>/edition-retag", methods=["POST"])
    def lib2_album_edition_retag(album_id):
        """Write the album's pinned release into the files the preview showed
        (background job; poll ``jobs/status``). Body ``{release_token,
        tokens: [...], sync_to_server: true}``. The run is undone with
        ``POST /api/repair/tag-fills/undo-run {"run": batch_id}``."""
        from core.library2 import edition_retag
        body = request.get_json(silent=True) or {}
        tokens = body.get("tokens")
        release_token = str(body.get("release_token") or "").strip()
        if not release_token or not isinstance(tokens, list) or not tokens \
                or not all(isinstance(t, str) and t for t in tokens):
            return _fail("release_token and the previewed file tokens are required")
        sync_to_server = body.get("sync_to_server", True) is not False
        try:
            job = _job_registry.start("retag", total=len(tokens))
        except JobAlreadyRunning as exc:
            return jsonify({"success": False, "error": str(exc), "job_id": exc.state["job_id"]}), 409
        job_id = job["job_id"]
        from core.library2 import locks

        def _run():
            db = get_database()
            try:
                def _progress(current, total):
                    _job_registry.update(job_id, current=current, total=total, waiting=None)
                with locks.user_action(), locks.doing("Edition retag"):
                    result = edition_retag.apply(
                        db, album_id, release_token_=release_token, tokens=tokens, progress=_progress,
                        say=lambda words: _job_registry.update(job_id, waiting=words))
                if sync_to_server and result.get("track_ids"):
                    from core.library2.server_tag_sync import sync_tracks_to_server
                    result["server_sync"] = sync_tracks_to_server(db, result["track_ids"])
                _job_registry.update(job_id, result=result)
            except edition_retag.EditionRetagError as exc:
                _job_registry.update(job_id, error=str(exc))
            except Exception as exc:  # noqa: BLE001
                logger.error("Edition retag of album %s failed: %s", album_id, exc, exc_info=True)
                _job_registry.update(job_id, error=str(exc))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-edition-retag", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route(
        "/api/library/v2/<entity_type>/<int:entity_id>/manual-match",
        methods=["PUT", "DELETE"],
    )
    def lib2_native_manual_match(entity_type, entity_id):
        """Match rows that were born in lib2 and have no legacy backref.

        Legacy-backed chips keep using the established legacy endpoint.  This
        closes the dead-end for Wishlist/provider/featured-credit artists whose
        chips were visible but disabled because no legacy numeric id existed.
        """
        body = request.get_json(silent=True) or {}
        service = str(body.get("service") or "").strip().lower()
        service_id = str(body.get("service_id") or "").strip()
        if not service or (request.method == "PUT" and not service_id):
            return _fail("service and service_id are required")
        conn = _conn()
        try:
            from core.library2.match_status import WatchlistMismatch, apply_manual_match
            followed = apply_manual_match(conn, entity_type, entity_id, service,
                                          service_id if request.method == "PUT" else None,
                                          actor=f"profile:{_profile()}",
                                          watchlist_row_id=body.get("watchlist_row_id"),
                                          profile_id=_profile())
            conn.commit()
            # the enrichment modal's unmatched list (review 5 R5-D-1)
            from core.enrichment.unmatched import invalidate_unmatched_snapshots
            invalidate_unmatched_snapshots()
        except WatchlistMismatch as exc:
            conn.rollback()
            return _fail(str(exc), 409)
        except LookupError as exc:
            conn.rollback()
            return _fail(str(exc), 404)
        except ValueError as exc:
            conn.rollback()
            return _fail(str(exc))
        finally:
            conn.close()

        # Setting an id flips the chip but pulls no cover — the user expects
        # artwork to appear too. Best-effort artist artwork fetch from the id
        # just stored (native artists only; legacy-backed rows enrich via the
        # legacy path).  manualmatch25-01: this is a sequential walk of
        # blocking provider HTTP calls, so it runs *after* the commit and off
        # the request thread — inside the request it reliably blew through the
        # web client's 10s timeout and made a successful match look failed.
        if request.method == "PUT":
            # the new release's guests (the worker never revisits a manual match)
            from core.library2.provider_credits import schedule_match_credits
            schedule_match_credits(get_database(), entity_type, entity_id, service, service_id)
        if request.method == "PUT" and entity_type in ("artist", "artists"):
            try:
                from core.library2 import native_enrich
                native_enrich.schedule_native_artist_artwork(
                    get_database(), int(entity_id)
                )
            except Exception as exc:  # noqa: BLE001
                logger.debug("native artist artwork scheduling failed (%s): %s",
                             entity_id, exc)
        return jsonify({"success": True, "watchlist_updated": followed["updated"],
                        "watchlist_skipped": followed["skipped"]})

    @_route(
        "/api/library/v2/albums/<int:album_id>/missing-tracks/materialize",
        methods=["POST"],
    )
    def lib2_materialize_missing_track(album_id):
        """Turn a missing album slot into a real track row (legacy "Add to
        Library" prerequisite). Monitoring is a separate /monitor call."""
        body = request.get_json(silent=True) or {}
        try:
            track_number = int(body.get("track_number"))
        except (TypeError, ValueError):
            return _fail("track_number is required")
        try:
            disc_number = int(body.get("disc_number") or 1)
        except (TypeError, ValueError):
            disc_number = 1
        from core.library2.missing_tracks import (
            MissingTrackError,
            materialize_missing_track,
        )
        conn = _conn()
        try:
            result = materialize_missing_track(
                conn,
                album_id,
                track_number=track_number,
                disc_number=disc_number,
                title=body.get("title"),
                config_manager=config_manager,
            )
        except MissingTrackError as exc:
            return _fail(str(exc), exc.status)
        finally:
            conn.close()
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/albums/<int:album_id>/replaygain", methods=["POST"])
    def lib2_album_replaygain(album_id):
        """Analyze an album's files and write track+album ReplayGain tags
        (legacy Enrich→ReplayGain parity). Background job; poll jobs/status."""
        from core.replaygain import is_ffmpeg_available
        if not is_ffmpeg_available():
            return _fail("ffmpeg not found on PATH", 500)
        try:
            job = _job_registry.start("replaygain")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        def _run():
            db = get_database()
            try:
                with closing(db._get_connection()) as conn:
                    from core.library2.replaygain import analyze_album_replaygain

                    def _progress(current, total, _title):
                        _job_registry.update(job_id, current=current, total=total)

                    result = analyze_album_replaygain(
                        conn, album_id,
                        config_manager=config_manager,
                        progress=_progress,
                    )
                    _job_registry.update(job_id, result=result)
            except Exception as e:  # noqa: BLE001
                logger.error("ReplayGain album %s failed: %s", album_id, e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-replaygain", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/tracks/<int:track_id>/replaygain", methods=["POST"])
    def lib2_track_replaygain(track_id):
        """Analyze one track and write its track-level ReplayGain tags
        (synchronous — a single track runs in ~1-3s)."""
        from core.replaygain import is_ffmpeg_available
        if not is_ffmpeg_available():
            return _fail("ffmpeg not found on PATH", 500)
        from core.library2.replaygain import analyze_track_replaygain
        with closing(_conn()) as conn:
            result = analyze_track_replaygain(conn, track_id, config_manager=config_manager)
        if not result["analyzed"]:
            return _fail(result["error"] or "Analysis failed")
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/tracks/<int:track_id>/fetch-lyrics", methods=["POST"])
    def lib2_track_fetch_lyrics(track_id):
        """Fetch + write lyrics for one track from LRClib — the "LR" badge's
        missing→click path (deep-dive B3), synchronous like the track
        ReplayGain endpoint next to it."""
        from core.library2.lyrics import fetch_track_lyrics
        with closing(_conn()) as conn:
            result = fetch_track_lyrics(conn, track_id, config_manager=config_manager,
                                        max_wait_seconds=10)
        if not result["fetched"]:
            return _fail(result["error"] or "Fetch failed")
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/lyrics/whisper/status", methods=["GET"])
    def lib2_whisper_lyrics_status():
        """Report local Whisper availability and downloaded models for lyrics generation (#2427)."""
        from core import whisper_lyrics
        return jsonify({"success": True, **whisper_lyrics.status(config_manager=config_manager)})

    @_route("/api/library/v2/tracks/<int:track_id>/generate-lyrics", methods=["POST"])
    def lib2_track_generate_lyrics(track_id):
        """Generate synced .lrc lyrics for one library track via local Whisper (#2427)."""
        from core.library2.lyrics import generate_track_lyrics

        body = request.get_json(silent=True) or {}
        overwrite = bool(body.get("overwrite", False))
        model_name = body.get("model") or None
        language = body.get("language") or None

        with closing(_conn()) as conn:
            res = generate_track_lyrics(
                conn,
                track_id,
                config_manager=config_manager,
                overwrite=overwrite,
                model_name=model_name,
                language=language,
            )
        if not res.get("success"):
            status_code = 404 if res.get("not_found") else 400
            return _fail(res.get("error") or "Lyrics generation failed", status_code)
        return jsonify(res)

    from api.library2_artist_tools import register_artist_tool_routes
    register_artist_tool_routes(
        _route, get_database=get_database, config_manager=config_manager,
        registry=_job_registry, profile=_intent_profile, hidden=_hidden_from_caller,
        sync_tracks_to_server=sync_tracks_to_server_fn,
        media_server_engine_getter=media_server_engine_getter,
    )

    # -- reorganize (docs §50, the catalogue planner and the shared queue) ----

    @_route("/api/library/v2/albums/<int:album_id>/reorganize/preview", methods=["POST"])
    def lib2_album_reorganize_preview(album_id):
        """Preview current-vs-proposed file paths for one lib2 album, WITHOUT
        moving anything. The plan comes from the catalogue, so a body is
        ignored."""
        from core.library2.reorganize_bridge import (
            ReorganizeBridgeError,
            preview_album_reorganize,
        )
        try:
            result = preview_album_reorganize(get_database(), config_manager, album_id)
        except ReorganizeBridgeError as exc:
            return _fail(str(exc), exc.status)
        return jsonify(result)

    @_route("/api/library/v2/albums/<int:album_id>/reorganize", methods=["POST"])
    def lib2_album_reorganize_apply(album_id):
        """Enqueue one lib2 album for reorganize. Returns immediately — the
        queue worker processes items FIFO."""
        from core.library2.reorganize_bridge import (
            ReorganizeBridgeError,
            enqueue_album_reorganize,
        )
        try:
            result = enqueue_album_reorganize(get_database(), album_id)
        except ReorganizeBridgeError as exc:
            return _fail(str(exc), exc.status)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/artists/<int:artist_id>/reorganize-all", methods=["POST"])
    def lib2_artist_reorganize_all(artist_id):
        """Enqueue every album of one lib2 artist for reorganize."""
        from core.library2.reorganize_bridge import (
            ReorganizeBridgeError,
            enqueue_artist_reorganize_all,
        )
        try:
            result = enqueue_artist_reorganize_all(get_database(), artist_id)
        except ReorganizeBridgeError as exc:
            return _fail(str(exc), exc.status)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/artists/<int:artist_id>/rename-check")
    def lib2_artist_rename_check(artist_id):
        """#2141: how many files of each album Preview rename would move, one
        time-bounded slice at a time (``?start=`` from the last ``next``)."""
        from core.library2.rename_check import check_artist_renames

        # renaming is the admin's, so is the hint that offers it
        if not _is_admin():
            return jsonify({"success": True, "enabled": False, "reason": "admin",
                            "albums": {}, "tracks": [], "next": None, "total": 0})
        start = request.args.get("start", default=0, type=int) or 0
        result = check_artist_renames(get_database(), config_manager, artist_id, start=start)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/quality-profiles/sync", methods=["POST"])
    def lib2_sync_quality_profiles():
        """Compatibility endpoint: profiles are the app-wide ``quality_profiles``
        rows (managed in Settings → Quality) — there is nothing to sync anymore.
        Returns the live count so old UIs still show a sensible number."""
        with closing(_conn()) as conn:
            count = conn.execute("SELECT COUNT(*) FROM quality_profiles").fetchone()[0]
        return jsonify({"success": True, "synced": count})

    @_route("/api/library/v2/quality-profiles")
    def lib2_quality_profiles():
        """List app-wide profiles with the canonical upgrade-policy contract.

        ``upgrade_policy`` is one of ``none``, ``acceptable``, ``until_cutoff`` or the
        persisted legacy alias ``until_top``. For ``until_cutoff``, clients
        use ``upgrade_cutoff_index``; ``until_top`` always means index 0.
        """
        from core.library2 import queries as Q
        with closing(_conn()) as conn:
            profiles = Q.list_quality_profiles(conn)
        return jsonify({"success": True, "profiles": profiles})

    # -- UI display preferences (B5: configurable columns/match-providers) ---

    @_route("/api/library/v2/ui-preferences")
    def lib2_get_ui_preferences():
        from core.library2.ui_preferences import get_ui_preferences
        with closing(_conn()) as conn:
            preferences = get_ui_preferences(conn, _profile())
        return jsonify({"success": True, "preferences": preferences})

    @_route("/api/library/v2/ui-preferences", methods=["PUT"])
    def lib2_update_ui_preferences():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return _fail("JSON body must be an object")
        from core.library2.ui_preferences import update_ui_preferences
        conn = _conn()
        try:
            # Column widths and toggles are cosmetic, and there is one of these
            # per resize settle. Waiting out the full 30s busy timeout for them
            # is never useful: it pins a request worker on a write nobody is
            # waiting for, and a wedged database turns a page of table headers
            # into a dozen stuck workers. Fail fast and let the click be lost;
            # the next one re-sends the same state anyway.
            conn.execute("PRAGMA busy_timeout = 2000")
            preferences = update_ui_preferences(conn, body, _profile())
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                raise
            logger.debug("UI preference write skipped, database busy: %s", exc)
            return _fail("The database is busy; the layout was not saved", 503)
        finally:
            conn.close()
        return jsonify({"success": True, "preferences": preferences})

    # -- artwork (media-server-independent, disk-cached) ----------------------

    def _send_art(path):
        resp = send_file(str(path), mimetype="image/jpeg", conditional=True)
        resp.headers["Cache-Control"] = "public, max-age=604800, immutable"
        return resp

    # Bounded so one request can never turn into an unbounded stat sweep; a
    # rendered page holds at most a screenful of pending covers anyway.
    _ARTWORK_STATUS_MAX_IDS = 200

    @_route("/api/library/v2/artwork/status")
    def lib2_artwork_status():
        """Tell an already-rendered page what happened to its pending covers.

        rev25-02: the cold path answers 404 + ``X-Artwork-Pending`` and builds
        in the background, but an ``<img>`` cannot read a header and the
        client's fixed retry budget expired before a cold provider walk
        finished — a resolvable cover could stay a placeholder until the next
        full page load.  Clients poll this one batched endpoint instead, so
        waiting is bounded by the real build and ends decisively for entities
        that have no image at all.
        """
        kind = str(request.args.get("kind") or "").strip().lower()
        if kind not in ("artist", "album"):
            return _fail("kind must be artist or album")
        raw_ids = str(request.args.get("ids") or "")
        ids = []
        for chunk in raw_ids.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                value = int(chunk)
            except ValueError:
                return _fail("ids must be integers")
            if value > 0 and value not in ids:
                ids.append(value)
            if len(ids) >= _ARTWORK_STATUS_MAX_IDS:
                break
        if not ids:
            return jsonify({"success": True, "states": {}})
        from core.library2.artwork import artwork_build_states
        states = artwork_build_states(get_database(), kind, ids)
        response = jsonify({
            "success": True,
            "states": {str(key): value for key, value in states.items()},
        })
        response.headers["Cache-Control"] = "no-store"
        return response

    @_route("/api/library/v2/artwork/<kind>/<int:eid>")
    @device_playback
    def lib2_artwork(kind, eid):
        if kind not in ("artist", "album"):
            return "", 404
        from core.library2.artwork import (
            artwork_file, build_artwork, is_cached_jpeg, thumb_file, _write_thumbnail,
        )
        db = get_database()
        want_thumb = request.args.get("size") == "thumb"
        force = request.args.get("force") == "1"
        if force:
            # A forced rebuild must bust BOTH cached variants — build_artwork
            # only replaces the full image; a surviving stale thumb would keep
            # winning the fast path forever.
            t = thumb_file(db, kind, eid)
            if t.exists():
                try:
                    t.unlink()
                except OSError:
                    pass
        # Fast path: serve the cached file directly with NO database/resolve work.
        if not force:
            target = thumb_file(db, kind, eid) if want_thumb else artwork_file(db, kind, eid)
            if target.exists() and is_cached_jpeg(target):
                return _send_art(target)
            if target.exists():
                try:
                    target.unlink()
                except OSError:
                    pass
            full = artwork_file(db, kind, eid)
            if want_thumb and full.exists() and is_cached_jpeg(full):
                _write_thumbnail(full, target)
                if target.exists():
                    return _send_art(target)
            elif full.exists() and not is_cached_jpeg(full):
                try:
                    full.unlink()
                except OSError:
                    pass
        # Cold path (perf25-02): resolving artwork means a provider walk, an
        # HTTP download and two JPEG encodes.  Doing that here pins one web
        # worker per uncached image on a page, so the default is to answer with
        # the placeholder contract immediately and cache in the background; the
        # next render serves from disk.  ``wait=1`` and an explicit ``force``
        # rebuild (a deliberate user action) still resolve synchronously.
        if not force and request.args.get("wait") != "1":
            from core.library2.artwork import schedule_artwork_build
            schedule_artwork_build(db, config_manager, kind, eid)
            response = make_response("", 404)
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Artwork-Pending"] = "1"
            return response
        # build_artwork owns the shared per-entity single-flight lock, so HTTP
        # requests and the background precache cannot duplicate provider/NAS work.
        with closing(db._get_connection()) as conn:
            path = build_artwork(db, conn, config_manager, kind, eid, force=force)
        if not path:
            return "", 404
        target = thumb_file(db, kind, eid) if want_thumb else artwork_file(db, kind, eid)
        if want_thumb and not target.exists():
            _write_thumbnail(artwork_file(db, kind, eid), target)
        return _send_art(target if target.exists() else artwork_file(db, kind, eid))

    _art_options_cache: Dict[int, tuple] = {}
    _art_options_cache_lock = threading.Lock()
    _ART_OPTIONS_TTL_S = 300

    @_route("/api/library/v2/albums/<int:album_id>/art-options")
    def lib2_album_art_options(album_id):
        """Candidate cover-art images for an album, for the art picker
        (docs §49, read-only). Mirrors the legacy ``/api/album/<id>/art-options``
        gather (Cover Art Archive + Deezer/iTunes/Spotify/AudioDB via
        ``core.metadata.art_lookup.gather_album_art_candidates``), but resolves
        artist/album/MBID from the lib2 row (with overrides applied) instead
        of query params — works for discography-only albums too, no legacy
        record needed."""
        force_refresh = request.args.get("refresh") == "1"
        with closing(_conn()) as conn:
            row = conn.execute(
                """SELECT al.title, al.musicbrainz_id AS release_group_mbid,
                          ar.id AS artist_id, ar.name AS artist_name,
                          ed.musicbrainz_id AS edition_mbid
                   FROM lib2_albums al JOIN lib2_artists ar ON ar.id = al.primary_artist_id
                   LEFT JOIN lib2_release_editions ed
                          ON ed.release_group_id = al.id AND ed.is_default = 1
                   WHERE al.id = ?""",
                (album_id,),
            ).fetchone()
            if row is None:
                return _fail("Album not found", 404)

            from core.library2.metadata_overrides import project_metadata
            album_effective, _album_overrides = project_metadata(
                conn, entity_type="release_group", entity_id=album_id,
                provider_fields={"title": row["title"]},
            )
            artist_effective, _artist_overrides = project_metadata(
                conn, entity_type="artist", entity_id=row["artist_id"],
                provider_fields={"name": row["artist_name"]},
            )
            album_title = album_effective["title"]
            artist_name = artist_effective["name"]
            mbid = row["edition_mbid"] or row["release_group_mbid"]

        now = time.time()
        if not force_refresh:
            with _art_options_cache_lock:
                hit = _art_options_cache.get(album_id)
                if hit and now - hit[0] < _ART_OPTIONS_TTL_S:
                    return jsonify({
                        "success": True, "count": len(hit[1]),
                        "candidates": hit[1], "cached": True,
                    })

        from core.metadata.art_lookup import gather_album_art_candidates
        metadata = {"musicbrainz_release_id": mbid} if mbid else {}
        candidates = gather_album_art_candidates(artist_name, album_title, metadata)
        with _art_options_cache_lock:
            _art_options_cache[album_id] = (now, candidates)
        return jsonify({"success": True, "count": len(candidates), "candidates": candidates})

    @_route("/api/library/v2/albums/<int:album_id>/art", methods=["POST", "DELETE"])
    def lib2_album_art_apply(album_id):
        """Apply a cover chosen in the picker (docs §49). Body: ``{"url": "<image url>"}``.
        Pins the choice as a metadata override so a later refresh won't clobber
        it, and writes it into the managed artwork cache immediately."""
        if request.method == "DELETE":
            from core.library2.artwork import invalidate_artwork
            from core.library2.metadata_overrides import clear_field_override

            with closing(_conn()) as conn:
                removed = clear_field_override(
                    conn, entity_type="release_group", entity_id=album_id,
                    field_name="image_url", profile_id=_profile(),
                )
                updated = conn.execute(
                    "UPDATE lib2_albums SET art_locked=0, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?", (album_id,),
                ).rowcount
                if not updated:
                    conn.rollback()
                    return _fail("Album not found", 404)
                conn.commit()
            invalidate_artwork(get_database(), "album", album_id)
            return jsonify({
                "success": True, "album_id": album_id,
                "art_locked": False, "override_removed": bool(removed),
            })
        body = request.get_json(silent=True) or {}
        url = str(body.get("url") or "").strip()
        if not url:
            return _fail("url is required")

        from core.library2.artwork import apply_manual_artwork
        from core.library2.metadata_overrides import MetadataOverrideError
        conn = _conn()
        try:
            ok = apply_manual_artwork(
                get_database(), conn, "album", album_id, url, profile_id=_profile(),
            )
            if ok:
                conn.commit()
            else:
                conn.rollback()
        except MetadataOverrideError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        except sqlite3.OperationalError as exc:
            # dd28-03: a busy-timeout expiry here used to escape as a generic
            # HTML 500, which the client renders as an unexplained "API error"
            # for an operation that is simply worth retrying.
            conn.rollback()
            logger.warning("Library album art apply hit a locked database: %s", exc)
            return _fail("The database is busy right now — try again in a moment.", 503)
        finally:
            conn.close()
        if not ok:
            from core.library2.artwork import remote_artwork_failure
            return _fail(remote_artwork_failure(url)
                         or "Could not download or validate that image URL")

        # A1: a picked cover only lands in the DB/cache above — without this,
        # existing files keep their old embedded art forever (build_tag_diff
        # never compares cover art, so a normal retag would just skip them).
        #
        # dd28-25: everything below runs AFTER the pick is already committed, so
        # it must not be able to turn a succeeded operation into a 500.  The
        # artist route has no such tail; this one scopes tracks and starts a job,
        # either of which can raise (DB busy, registry state).  Report the
        # embed-retag failure alongside the successful pick instead.
        embed_error: Optional[str] = None
        try:
            from core.library2 import retag
            with closing(_conn()) as scope_conn:
                track_ids = retag.album_track_ids(scope_conn, album_id)
            if track_ids:
                try:
                    job = _job_registry.start("retag", total=len(track_ids))
                except JobAlreadyRunning:
                    job = None
                    embed_error = "another retag job is already running"
                if job is not None:
                    job_id = job["job_id"]

                    def _run():
                        db = get_database()
                        try:
                            def _progress(stage, current, total):
                                _job_registry.update(job_id, current=current, total=total,
                                                     waiting=None if stage == "retag" else stage)
                            # the cover only: without options this took the
                            # Write Tags path and rewrote every text tag of
                            # every track for a cover pick
                            stats = retag.write_tags(
                                db, track_ids, embed_cover=True, progress=_progress,
                                options={'fields': ['cover_art'], 'cover_art': 'replace'})
                            _job_registry.update(job_id, result=stats)
                        except Exception as e:  # noqa: BLE001
                            logger.error("Library cover-embed retag failed: %s", e, exc_info=True)
                            _job_registry.update(job_id, error=str(e))
                        finally:
                            _job_registry.finish(job_id)

                    threading.Thread(target=carrying_scope(_run), name="lib2-cover-embed", daemon=True).start()
        except Exception as e:  # noqa: BLE001
            logger.error("Library cover-embed scheduling failed: %s", e, exc_info=True)
            embed_error = str(e)

        payload = {
            "success": True,
            "album_id": album_id,
            "image_url": _artwork_url("album", album_id),
            **_outbound_art("album", album_id),
        }
        if embed_error:
            payload["embed_warning"] = (
                f"Cover applied, but embedding it into the track files could not "
                f"be started: {embed_error}"
            )
        return jsonify(payload)

    _artist_art_options_cache: Dict[int, tuple] = {}
    _artist_art_options_cache_lock = threading.Lock()

    @_route("/api/library/v2/artists/<int:artist_id>/art-options")
    def lib2_artist_art_options(artist_id):
        """Candidate photos for an artist, for the image picker (deep-dive
        A9, read-only). Stored provider ids are tried exactly before a guarded
        name fallback via ``core.metadata.artist_image`` — no legacy record
        needed, works for discography-only artists too."""
        force_refresh = request.args.get("refresh") == "1"
        with closing(_conn()) as conn:
            row = conn.execute(
                "SELECT name, spotify_id, musicbrainz_id, external_ids "
                "FROM lib2_artists WHERE id=?", (artist_id,)
            ).fetchone()
            if row is None:
                return _fail("Artist not found", 404)
            from core.library2.metadata_overrides import project_metadata
            effective, _overrides = project_metadata(
                conn, entity_type="artist", entity_id=artist_id,
                provider_fields={"name": row["name"]},
            )
            artist_name = effective["name"]
            try:
                external_ids = json.loads(row["external_ids"] or "{}")
            except (TypeError, ValueError):
                external_ids = {}
            source_ids = {
                "spotify_artist_id": row["spotify_id"],
                "musicbrainz_artist_id": row["musicbrainz_id"],
                "deezer_id": external_ids.get("deezer"),
                "itunes_artist_id": external_ids.get("itunes"),
                "audiodb_id": external_ids.get("audiodb"),
                "discogs_id": external_ids.get("discogs"),
            }

        now = time.time()
        if not force_refresh:
            with _artist_art_options_cache_lock:
                hit = _artist_art_options_cache.get(artist_id)
                if hit and now - hit[0] < _ART_OPTIONS_TTL_S:
                    return jsonify({
                        "success": True, "count": len(hit[1]),
                        "candidates": hit[1], "cached": True,
                    })

        from core.metadata.artist_image import gather_artist_image_candidates
        candidates = gather_artist_image_candidates(artist_name, source_ids)
        with _artist_art_options_cache_lock:
            _artist_art_options_cache[artist_id] = (now, candidates)
        return jsonify({"success": True, "count": len(candidates), "candidates": candidates})

    @_route("/api/library/v2/artists/<int:artist_id>/art", methods=["POST", "DELETE"])
    def lib2_artist_art_apply(artist_id):
        """Apply a photo chosen in the picker (deep-dive A9). Body:
        ``{"url": "<image url>"}``. Pins the choice as a metadata override
        (same mechanism as the album cover picker, §49) — no cover-embed
        retag needed, an artist photo isn't embedded into any audio file."""
        if request.method == "DELETE":
            from core.library2.artwork import invalidate_artwork
            from core.library2.metadata_overrides import clear_field_override

            with closing(_conn()) as conn:
                removed = clear_field_override(
                    conn, entity_type="artist", entity_id=artist_id,
                    field_name="image_url", profile_id=_profile(),
                )
                updated = conn.execute(
                    "UPDATE lib2_artists SET art_locked=0, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?", (artist_id,),
                ).rowcount
                if not updated:
                    conn.rollback()
                    return _fail("Artist not found", 404)
                conn.commit()
            invalidate_artwork(get_database(), "artist", artist_id)
            return jsonify({
                "success": True, "artist_id": artist_id,
                "art_locked": False, "override_removed": bool(removed),
            })
        body = request.get_json(silent=True) or {}
        url = str(body.get("url") or "").strip()
        if not url:
            return _fail("url is required")

        from core.library2.artwork import apply_manual_artwork
        from core.library2.metadata_overrides import MetadataOverrideError
        conn = _conn()
        try:
            ok = apply_manual_artwork(
                get_database(), conn, "artist", artist_id, url, profile_id=_profile(),
            )
            if ok:
                conn.commit()
            else:
                conn.rollback()
        except MetadataOverrideError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        except sqlite3.OperationalError as exc:
            # dd28-03: see the matching handler on the album art route.
            conn.rollback()
            logger.warning("Library artist art apply hit a locked database: %s", exc)
            return _fail("The database is busy right now — try again in a moment.", 503)
        finally:
            conn.close()
        if not ok:
            from core.library2.artwork import remote_artwork_failure
            return _fail(remote_artwork_failure(url)
                         or "Could not download or validate that image URL")
        return jsonify({
            "success": True, "artist_id": artist_id,
            "image_url": _artwork_url("artist", artist_id),
            **_outbound_art("artist", artist_id),
        })

    def _outbound_art(kind: str, entity_id: int) -> dict:
        """the picked image beyond SoulSync (the media server's poster,
        cover.jpg / artist.jpg on disk), as 3.6.1's picker did. from the bytes
        the artwork cache just stored; best effort, never fails the pick"""
        try:
            from core.library2.artwork import artwork_file
            path = artwork_file(get_database(), kind, int(entity_id))
            data = path.read_bytes() if path.is_file() else None
            from api import artist_detail
            return (artist_detail.push_album_art_outbound(entity_id, data) if kind == "album"
                    else artist_detail.push_artist_art_outbound(entity_id, data))
        except Exception as exc:  # noqa: BLE001
            logger.warning("outbound %s art for %s skipped: %s", kind, entity_id, exc)
            return {}

    # -- monitoring (mirrors watchlist / wishlist) ----------------------------

    @_route("/api/library/v2/mirror-status")
    def lib2_mirror_status():
        """Outbox visibility (audit P0-04): pending/failed mirror ops and the
        most recent errors, so a mirror failure is a UI state, not a log line."""
        with closing(_conn()) as conn:
            from core.library2.mirror_outbox import outbox_status
            return jsonify({"success": True, **outbox_status(conn)})

    @_route("/api/library/v2/mirror-retry", methods=["POST"])
    def lib2_mirror_retry():
        """Reset failed mirror ops and drain the outbox once."""
        db = get_database()
        with closing(db._get_connection()) as conn:
            from core.library2.mirror_outbox import drain_soon, outbox_status, prune_done, retry_failed
            retried = retry_failed(conn)
            prune_done(conn)
            conn.commit()
            # the queue works through in the background; draining 500 rows
            # inside this request held it (and the drain lock) for minutes
            # behind a backlog
            started = drain_soon(db)
            return jsonify({"success": True, "retried": retried, "draining": True,
                            "started": started, **outbox_status(conn)})

    def _release_sweep(force: bool = False) -> bool:
        from core.library2.release_sweep import start_if_stale
        from core.musicbrainz_service import get_musicbrainz_service
        return start_if_stale(_conn, lambda: get_musicbrainz_service().mb_client, force=force)

    @_route("/api/library/v2/release-calendar", methods=["GET"])
    def lib2_release_calendar():
        """Your artists' releases in a window of days (core/library2/release_calendar).
        Opening it starts the day's sweep when the last is old."""
        from core.library2.release_calendar import read_window
        from core.library2.release_sweep import status
        started = _release_sweep()
        with closing(_conn()) as conn:
            payload = read_window(conn, start=request.args.get("start"),
                                  days=request.args.get("days", 7),
                                  scope=str(request.args.get("scope") or "all"))
            sweep = status(conn)
        if started:
            sweep["running"] = True
        return jsonify({"success": True, **payload, "sweep": sweep})

    @_route("/api/library/v2/release-calendar/refresh", methods=["POST"])
    def lib2_release_calendar_refresh():
        """Look for your artists' releases now."""
        return jsonify({"success": True, "started": _release_sweep(force=True)})

    @_route("/api/library/v2/release-calendar/want", methods=["POST"])
    def lib2_release_calendar_want():
        """Want an announced release the library doesn't list yet: it is filed in
        the catalogue and monitored, and the wishlist gets its songs on the day
        (core/library2/announced). Body: {release_group_mbid}."""
        from core.library2.announced import file_release
        group = (request.get_json(silent=True) or {}).get("release_group_mbid")
        with closing(get_database()._get_connection()) as conn:
            album_id = file_release(conn, group)
            if album_id is None:
                return _fail("That release isn't on the calendar any more", 404)
            conn.commit()
        answer = _apply_monitor("albums", album_id, True)
        if isinstance(answer, tuple):
            return answer
        return jsonify({**answer.get_json(), "album_id": album_id})

    @_route("/api/library/v2/<entity>/<int:eid>/monitor", methods=["POST"])
    def lib2_set_monitored(entity, eid):
        return _apply_monitor(
            entity, eid, bool((request.get_json(silent=True) or {}).get("monitored", True)))

    def _apply_monitor(entity, eid, monitored: bool):
        """A direct user (un)monitor of one entity, with its cascade and mirrors."""
        table = _MONITOR_TABLES.get(entity)
        if not table:
            return _fail("Unknown entity")
        db = get_database()
        with closing(db._get_connection()) as conn:
            cur = conn.cursor()
            entity_ids = [eid]
            if entity == "artists":
                from core.library2.artist_aliases import resolve_alias_group

                entity_ids = resolve_alias_group(conn, eid)
            # Monitoring a discography-only release must first materialize its
            # provider tracklist into real, monitorable track rows — otherwise
            # there is nothing to mirror into the wishlist (Lidarr: monitoring
            # an unowned album makes its tracks "wanted").
            fetch_tracks = False
            if entity == "albums" and monitored:
                has_tracks = conn.execute(
                    "SELECT 1 FROM lib2_tracks WHERE album_id=? LIMIT 1", (eid,)
                ).fetchone()
                if not has_tracks:
                    # iss29-D03: hand the provider walk to the background
                    # resolver instead of running it on the request thread.
                    # The album-detail route a thousand lines above refuses to
                    # do this inline and says why ("doing it inline made opening
                    # a release hang the page"); monitoring a discography-only
                    # release — the ordinary Lidarr gesture this branch exists
                    # for — held a web worker for the full provider chain, up to
                    # the 25-30s budget, so the browser timed out on a toggle
                    # the server then finished anyway.
                    #
                    # The monitor flag below is written immediately, which is
                    # what the user asked for; the tracks appear when the walk
                    # lands and the client's existing poll picks them up. It
                    # starts once the flag is saved: the landing tracks look
                    # for that flag to know they belong on the wishlist.
                    fetch_tracks = True
            marks = ",".join("?" for _ in entity_ids)
            if not conn.execute(f"SELECT 1 FROM {table} WHERE id IN ({marks})",
                                entity_ids).fetchone():
                return _fail("Not found", 404)
            shared_intent = _shared_intent()
            if shared_intent:
                cur.execute(
                    f"UPDATE {table} SET monitored=? WHERE id IN ({marks})",
                    (1 if monitored else 0, *entity_ids),
                )
            # Monitor provenance (audit P1-13/P1-14): this endpoint is a direct
            # user action on exactly this entity — record the intent so later
            # cascades know it was deliberate.
            from core.library2.monitor_rules import (
                PROVENANCE_CASCADE,
                PROVENANCE_USER,
                record_rule,
                record_rules,
            )
            for entity_scope_id in entity_ids:
                record_rule(conn, {"artists": "artist", "albums": "album",
                                   "tracks": "track"}[entity], entity_scope_id,
                            monitored, PROVENANCE_USER, profile_id=_intent_profile())
            track_ids: List[int] = []
            if entity == "albums":
                # (Un)monitoring a release sets every track of it, also one the
                # user (un)monitored by hand before: kept per-track choices left
                # an album "monitored" whose tracks a Wishlist clear had turned
                # off, and no album click could switch them back on. A hand
                # change after this is a user_explicit rule again.
                track_ids = [r["id"] for r in conn.execute(
                    "SELECT id FROM lib2_tracks WHERE album_id=?", (eid,))]
                if shared_intent:
                    cur.execute("UPDATE lib2_tracks SET monitored=? WHERE album_id=?",
                                (1 if monitored else 0, eid))
                record_rules(conn, "track", track_ids, monitored, PROVENANCE_CASCADE,
                             profile_id=_intent_profile())
            elif entity == "tracks":
                track_ids = [eid]
            # Transactional outbox (audit P0-04): the mirror intents commit in
            # the SAME transaction as the monitor flag — a crash or legacy-DB
            # failure can no longer leave lib2 saying "monitored" while the
            # pipeline never learned about it. The drain below replays them;
            # failures stay visible in lib2_mirror_outbox instead of a 200.
            # Recompute before enqueue: the derived Wishlist consumes the
            # authoritative projection, never the compatibility flag/command.
            from core.library2.wanted import recompute_wanted_for_entity
            recompute_wanted_for_entity(conn, entity, eid, profile_id=_intent_profile())
            from core.library2.mirror_outbox import (
                drain as drain_mirror_outbox,
                enqueue_artist_watchlist,
                enqueue_projected_tracks,
            )
            outbox_ids: List[int] = []
            if entity == "artists":
                for artist_scope_id in entity_ids:
                    outbox_ids.extend(enqueue_artist_watchlist(
                        conn, artist_scope_id, monitored, profile_id=_intent_profile()
                    ))
            elif track_ids:
                # A track or release click is the user asking for exactly these
                # tracks, so it lifts a Wishlist ignore entry as well; scheduled
                # jobs and profile assignments still respect it.
                outbox_ids = enqueue_projected_tracks(
                    conn,
                    track_ids,
                    profile_id=_intent_profile(),
                    user_initiated=True,
                )
            conn.commit()
            if fetch_tracks:
                _schedule_tracklist_resolve(eid)
            mirrored = mirror_pending = 0
            if outbox_ids:
                drain_mirror_outbox(db, ids=outbox_ids)
                marks = ",".join("?" for _ in outbox_ids)
                mirrored = conn.execute(
                    f"SELECT COUNT(*) FROM lib2_mirror_outbox "
                    f"WHERE id IN ({marks}) AND status='done'", outbox_ids).fetchone()[0]
                mirror_pending = len(outbox_ids) - mirrored
        return jsonify({"success": True, "monitored": monitored,
                        "mirrored": mirrored, "mirror_pending": mirror_pending})

    @_route("/api/library/v2/albums/<int:album_id>/unwant-missing", methods=["POST"])
    def lib2_unwant_missing(album_id):
        """#2594: stop wanting the songs of an album you don't have, in one go.
        each becomes a user choice like un-hearting it by hand: scans, the
        watchlist and new-release rules leave it alone, files you have and the
        artist's watchlist stay as they are. the album's own heart (add all to
        wishlist) or a song's heart takes it back"""
        from core.library2.mirror_outbox import drain as drain_mirror_outbox
        from core.library2.mirror_outbox import enqueue_projected_tracks
        from core.library2.monitor_rules import PROVENANCE_USER, record_rules
        from core.library2.wanted import recompute_wanted_for_entity
        db = get_database()
        pid = _intent_profile()
        with closing(db._get_connection()) as conn:
            if not conn.execute("SELECT 1 FROM lib2_albums WHERE id=?", (album_id,)).fetchone():
                return _fail("Not found", 404)
            track_ids = [int(r[0]) for r in conn.execute(
                """SELECT t.id FROM lib2_tracks t
                     JOIN lib2_wanted_tracks w
                       ON w.track_id = t.id AND w.profile_id = ? AND w.wanted = 1
                    WHERE t.album_id = ?
                      AND NOT EXISTS (
                          SELECT 1 FROM lib2_track_files f
                           WHERE f.track_id = t.id
                             AND COALESCE(f.file_state, 'active') NOT IN ('missing_confirmed', 'deleted'))""",
                (pid, album_id))]
            if not track_ids:
                return jsonify({"success": True, "unwanted": 0})
            marks = ",".join("?" for _ in track_ids)
            if _shared_intent():
                conn.execute(f"UPDATE lib2_tracks SET monitored=0 WHERE id IN ({marks})", track_ids)
            record_rules(conn, "track", track_ids, False, PROVENANCE_USER, profile_id=pid)
            recompute_wanted_for_entity(conn, "albums", album_id, profile_id=pid)
            outbox_ids = enqueue_projected_tracks(conn, track_ids, profile_id=pid, user_initiated=True)
            conn.commit()
        if outbox_ids:
            drain_mirror_outbox(db, ids=outbox_ids)
        return jsonify({"success": True, "unwanted": len(track_ids)})

    @_route("/api/library/v2/<entity>/<int:eid>/quality-profile", methods=["POST"])
    def lib2_set_quality_profile(entity, eid):
        """Assign a profile without changing its upgrade-policy semantics.

        Explicit ``monitor_existing`` applies to every enabled upgrade mode;
        ``none`` never turns existing tracks into wanted upgrades.
        """
        table = _PROFILE_TABLES.get(entity)
        if not table:
            return _fail("Unknown entity")
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return _fail("JSON body must be an object")
        inherit = body.get("inherit", False)
        if not isinstance(inherit, bool):
            return _fail("inherit must be a boolean")
        raw_profile_id = body.get("quality_profile_id")
        if not inherit and (
            isinstance(raw_profile_id, bool)
            or not isinstance(raw_profile_id, int)
            or raw_profile_id <= 0
        ):
            return _fail("quality_profile_id must be a positive integer")
        requested_profile_id = None if inherit else raw_profile_id
        # P1-15: assigning a profile is a QUALITY decision, not a wanted-
        # action. Monitoring existing tracks (and thereby queueing upgrade
        # downloads) only happens on explicit opt-in from the UI.
        monitor_existing = bool(body.get("monitor_existing", False))
        db = get_database()
        with closing(db._get_connection()) as conn:
            if requested_profile_id is not None and conn.execute(
                "SELECT 1 FROM quality_profiles WHERE id=?", (requested_profile_id,)
            ).fetchone() is None:
                return _fail("Quality profile not found", 404)
            from core.library2.profile_lookup import assign_quality_profile
            try:
                entity_ids = [eid]
                if entity == "artists":
                    from core.library2.artist_aliases import resolve_alias_group

                    entity_ids = resolve_alias_group(conn, eid)
                assignments = [
                    assign_quality_profile(conn, entity, scope_id, requested_profile_id)
                    for scope_id in entity_ids
                ]
                assignment = assignments[0]
            except LookupError:
                return _fail("Not found", 404)
            profile_id = int(assignment["id"])
            profile = conn.execute(
                "SELECT id, upgrade_policy, repair_job_id, repair_settings "
                "FROM quality_profiles WHERE id=?",
                (profile_id,),
            ).fetchone()
            if profile is None:  # defensive: resolver always returns a live profile
                return _fail("Quality profile not found", 404)
            try:
                settings = json.loads(profile["repair_settings"] or "{}")
                if not isinstance(settings, dict):
                    settings = {}
            except (TypeError, ValueError):
                logger.warning(
                    "Ignoring invalid repair_settings JSON for quality profile %s",
                    profile_id,
                )
                settings = {}
            cur = conn.cursor()
            updated = sum(int(item["updated"]) for item in assignments)
            auto_monitored = 0
            auto_monitor_track_ids: List[int] = []
            if entity == "artists":
                marks = ",".join("?" for _ in entity_ids)
                affected_track_ids = [r["id"] for r in conn.execute(
                    f"SELECT id FROM lib2_tracks WHERE album_id IN "
                    f"(SELECT id FROM lib2_albums WHERE primary_artist_id IN ({marks}))",
                    entity_ids,
                )]
            elif entity == "albums":
                affected_track_ids = [r["id"] for r in conn.execute(
                    "SELECT id FROM lib2_tracks WHERE album_id=?", (eid,))]
            else:
                affected_track_ids = [eid]
            from core.library2.quality_eval import is_upgrade_policy
            # Bulk auto-monitor skips consolidated-away duplicates (a track the
            # user deliberately left fileless while its canonical partner owns
            # the file) — re-wanting those would re-download what Manage Tracks
            # just cleaned up. An explicit single-track assignment still wins.
            if monitor_existing and is_upgrade_policy(profile["upgrade_policy"]):
                if entity == "artists":
                    marks = ",".join("?" for _ in entity_ids)
                    auto_monitor_track_ids = [r["id"] for r in conn.execute(
                        f"SELECT id FROM lib2_tracks "
                        f"WHERE album_id IN (SELECT id FROM lib2_albums "
                        f"WHERE primary_artist_id IN ({marks})) "
                        f"AND {_NOT_CONSOLIDATED_SQL}",
                        entity_ids,
                    )]
                elif entity == "albums":
                    auto_monitor_track_ids = [r["id"] for r in conn.execute(
                        f"SELECT id FROM lib2_tracks WHERE album_id=? "
                        f"AND {_NOT_CONSOLIDATED_SQL}",
                        (eid,),
                    )]
                elif entity == "tracks":
                    auto_monitor_track_ids = [eid]
                # Monitor provenance (audit P1-14): the bulk opt-in is a
                # cascade — it must not overturn a track the user explicitly
                # unmonitored. A single-track assignment IS a direct action.
                from core.library2.monitor_rules import (
                    PROVENANCE_CASCADE,
                    PROVENANCE_USER,
                    explicitly_unmonitored_track_ids,
                    record_rules,
                )
                if entity != "tracks" and auto_monitor_track_ids:
                    vetoed = explicitly_unmonitored_track_ids(
                        conn, auto_monitor_track_ids, profile_id=_intent_profile())
                    auto_monitor_track_ids = [
                        t for t in auto_monitor_track_ids if t not in vetoed]
                if auto_monitor_track_ids:
                    marks = ",".join("?" for _ in auto_monitor_track_ids)
                    if _shared_intent():
                        cur.execute(
                            f"UPDATE lib2_tracks SET monitored=1 WHERE id IN ({marks})",
                            auto_monitor_track_ids,
                        )
                        auto_monitored = cur.rowcount
                    else:
                        auto_monitored = len(auto_monitor_track_ids)
                    record_rules(
                        conn, "track", auto_monitor_track_ids, True,
                        PROVENANCE_USER if entity == "tracks" else PROVENANCE_CASCADE,
                        profile_id=_intent_profile())
            # Recompute and mirror every descendant now. Otherwise the changed
            # projection marker is consumed here while an existing Wishlist row
            # keeps its old profile forever.
            if affected_track_ids:
                from core.library2.wanted import recompute_wanted
                recompute_wanted(conn, profile_id=_intent_profile(),
                                 track_ids=affected_track_ids)
            conn.commit()
            mirrored = 0
            if affected_track_ids:
                from core.library2.monitor_sync import _wishlisted_lib2_track_ids
                from core.library2.wanted import track_wanted_states
                from core.library2.wishlist_mirror import (
                    mirror_projected_tracks_wishlist,
                )
                states = track_wanted_states(
                    conn, affected_track_ids, profile_id=_intent_profile())
                wishlisted = set(_wishlisted_lib2_track_ids(
                    conn, profile_id=_intent_profile()))
                mirror_ids = [tid for tid in affected_track_ids
                              if states.get(tid) or tid in wishlisted]
                mirrored = mirror_projected_tracks_wishlist(
                    db,
                    conn,
                    mirror_ids,
                    profile_id=_intent_profile(),
                )
        return jsonify({
            "success": True,
            "quality_profile_id": profile_id,
            "quality_profile_source": assignment["source"],
            "quality_profile_source_id": assignment["source_id"],
            "quality_profile_explicit": assignment["entity_explicit"],
            "updated": updated,
            "upgrade_policy": profile["upgrade_policy"],
            "auto_monitored": auto_monitored,
            "mirrored": mirrored,
            "repair_job": {
                "id": profile["repair_job_id"],
                "settings": settings,
                "requires_top_target": bool(settings.get("require_top_target")),
            },
        })

    # -- discography (all releases of an artist, Lidarr-style) ----------------

    @_route("/api/library/v2/artists/<int:artist_id>/discography/refresh", methods=["POST"])
    def lib2_discography_refresh(artist_id):
        """Fetch the artist's full provider discography and persist it as
        browsable (unmonitored) ``origin='discography'`` releases.

        Background job; poll ``/api/library/v2/jobs/status``. This walks a
        provider catalogue: a prolific artist is ~70 releases plus their
        tracklists, measured at 55s against a real library, and that is with
        the provider healthy. Holding a request open for that long put the
        answer past any sane client timeout and pinned a worker thread while
        the work was all network wait, so the browser reported a timeout on a
        refresh the server went on to finish.

        The job kind is per artist, so two artists can refresh at once while a
        double-click on one gets the running job's id back instead of starting
        a second walk over the same catalogue.
        """
        try:
            job = _job_registry.start(f"discography-refresh:{artist_id}")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False, "error": str(exc), "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]
        # Resolve the active profile in the request context, never in the thread.
        active_profile = _intent_profile()
        # review 4 R4-D-2: new-release auto-monitor follows the SHARED artist
        # row's watch, which is the admin's. when a household member reading
        # the shared library refreshes, what's new is the admin's wish, never
        # the member's own. (it was no one's: the release was filed as known,
        # so the watch never found it again)
        from core.library2.sql_util import shared_library_member
        if not _is_admin() and shared_library_member() is not None:
            active_profile = 1

        def _run():
            db = get_database()
            try:
                from core.library2.discography import refresh_artist_discography
                stats, mirrored = refresh_artist_discography(
                    db,
                    artist_id,
                    config_manager,
                    wishlist_profile_id=active_profile,
                )
            except ValueError:
                _job_registry.update(job_id, error="Artist not found")
                _job_registry.finish(job_id)
                return
            except Exception as e:  # noqa: BLE001
                logger.error("Discography refresh failed (artist %s): %s", artist_id, e)
                _job_registry.update(job_id, error=str(e))
                _job_registry.finish(job_id)
                return
            # monitor_new_items enforcement: releases discovered on a re-expansion
            # of a monitored 'all'/'new' artist come back pre-monitored — give them
            # real track rows and mirror those into the wishlist (shared helper,
            # also used by the periodic monitored-discography refresh job).
            auto_ids = stats.pop("auto_monitor_album_ids", []) or []
            # §17.2: already-owned albums whose track numbers collided got
            # re-resolved (title-healed) in the same call, see
            # discography.repair_track_number_collisions.
            repaired_ids = stats.pop("repaired_track_number_collisions", []) or []
            _job_registry.update(job_id, result={
                **stats,
                "auto_monitored_releases": len(auto_ids),
                "auto_monitor_mirrored": mirrored,
                "repaired_track_number_collisions": len(repaired_ids),
            })
            _job_registry.finish(job_id)

            # §62.6 Stufe 3: reconcile the artist's MB release groups after the
            # job reports done — MB is rate-limited (1 req/s), and the reconcile
            # only folds provider-release duplicates the sync itself cannot see.
            # Best-effort: a failure here must never fail the refresh that
            # already happened.
            try:
                from core.library2 import mb_reconcile
                mb_reconcile.reconcile_artist_release_groups(db, artist_id)
            except Exception as reconcile_error:  # noqa: BLE001
                logger.debug("MB release-group reconcile failed (artist %s): %s",
                             artist_id, reconcile_error)

        threading.Thread(target=carrying_scope(_run), name="lib2-discography-refresh",
                         daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/maintenance/repair-duplicates", methods=["POST"])
    def lib2_repair_duplicates():
        """§62.6 Stufe 4: fold same-name artist twins (and their album twins)
        left behind by pre-fix imports; alias-link conflicting groups."""
        db = get_database()
        try:
            from core.library2.dedup_repair import repair_duplicate_artists
            stats = repair_duplicate_artists(db)
        except Exception as e:  # noqa: BLE001
            logger.error("Duplicate repair failed: %s", e)
            return _fail(str(e), 500)
        return jsonify({"success": True, **stats})

    @_route("/api/library/v2/maintenance/reconcile-unmapped-artists", methods=["POST"])
    def lib2_reconcile_unmapped_artists():
        """Heal the unmapped-native-artist backlog.

        Featured/wishlist/discography artists have no legacy row, so the legacy
        enrichment workers never reach them and every provider chip stays
        ``pending`` with no cover. This resolves each still-unmapped native
        artist by name and writes its provider id + artwork straight onto the
        lib2 row. Collaboration names no provider models as one entity stay
        unmatched (counted, never fabricated). Background job; poll
        ``/api/library/v2/jobs/status``."""
        try:
            job = _job_registry.start("reconcile-artists")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False, "error": str(exc), "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        def _run():
            db = get_database()
            try:
                with closing(db._get_connection()) as conn:
                    from core.library2.artwork import (
                        drop_borrowed_album_cover_portraits,
                        invalidate_artwork,
                    )
                    from core.library2.native_enrich import (
                        reconcile_unmapped_native_artists,
                    )

                    def _progress(current, total):
                        try:
                            _job_registry.update(job_id, current=current, total=total)
                            conn.commit()  # persist incrementally; job is re-runnable
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("reconcile progress update failed: %s", exc)

                    stats = reconcile_unmapped_native_artists(conn, progress=_progress)
                    conn.commit()
                    # A row whose borrowed identity was taken back still has the
                    # owner's photo sitting in the artwork cache — that is the
                    # part the user actually sees. Drop it so the next render
                    # rebuilds from whatever the row resolved to on its own.
                    for artist_id in stats.pop("released_artist_ids", []) or []:
                        try:
                            invalidate_artwork(db, "artist", int(artist_id))
                        except Exception as exc:  # noqa: BLE001
                            logger.debug(
                                "could not drop cached artwork for artist %s: %s",
                                artist_id, exc,
                            )
                    # Narrowing the cover fallback does not un-cache what the old
                    # rule already produced, and those rows have no other reason
                    # to be touched.
                    try:
                        stats["borrowed_portraits_dropped"] = len(
                            drop_borrowed_album_cover_portraits(db, conn)
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("borrowed-portrait sweep failed: %s", exc)
                    _job_registry.update(job_id, result=stats)
            except Exception as e:  # noqa: BLE001
                logger.error("Reconcile unmapped artists failed: %s", e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-reconcile-artists", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/maintenance/reconcile-wishlist", methods=["POST"])
    def lib2_reconcile_wishlist():
        """Re-assert the wanted projection into the Wishlist (§69.1).

        The lib2 → Wishlist mirror only fires on a monitor toggle, but the
        Wishlist is a volatile queue — entries leave when downloaded, cleared,
        or aged out. This re-derives the authoritative wanted projection and
        mirrors it: monitored+missing tracks whose entry disappeared are re-added
        and no-longer-wanted entries are pruned. Respects the ignore-list.
        Background job; poll ``/api/library/v2/jobs/status``."""
        try:
            job = _job_registry.start("reconcile-wishlist")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False, "error": str(exc), "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        def _run():
            db = get_database()
            try:
                from core.library2.monitor_sync import reconcile_track_wishlist

                def _progress(current, total):
                    try:
                        _job_registry.update(job_id, current=current, total=total)
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("wishlist reconcile progress update failed: %s", exc)

                stats = reconcile_track_wishlist(
                    db, profile_id=ADMIN_PROFILE_ID, progress=_progress)
                _job_registry.update(job_id, result=stats)
            except Exception as e:  # noqa: BLE001
                logger.error("Reconcile wishlist failed: %s", e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-reconcile-wishlist", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/maintenance/duplicate-findings", methods=["GET"])
    def lib2_duplicate_findings():
        """Open release-group/duplicate findings the automatic folds left for
        the user (§62.6 Stufe 3/4: both sides carry real files or user
        intent, so nothing was merged silently)."""
        db = get_database()
        with closing(db._get_connection()) as conn:
            from core.library2.mb_reconcile import LIB2_RELEASE_GROUP_REVIEW_DDL
            conn.execute(LIB2_RELEASE_GROUP_REVIEW_DDL)
            rows = conn.execute(
                """SELECT rv.id, rv.artist_id, rv.album_id, rv.other_album_id,
                          rv.release_group_mbid, rv.reason, rv.created_at,
                          ar.name AS artist_name,
                          al.title AS album_title, ol.title AS other_album_title
                     FROM lib2_release_group_review rv
                     LEFT JOIN lib2_artists ar ON ar.id = rv.artist_id
                     LEFT JOIN lib2_albums al ON al.id = rv.album_id
                     LEFT JOIN lib2_albums ol ON ol.id = rv.other_album_id
                    WHERE rv.resolved = 0
                    ORDER BY rv.id DESC""").fetchall()
            return jsonify({"success": True,
                            "findings": [dict(r) for r in rows]})

    @_route(
        "/api/library/v2/maintenance/reconcile-acquisition",
        methods=["GET", "POST"],
    )
    def lib2_reconcile_acquisition():
        """Admin audit by default; POST with apply=true commits safe transitions."""
        if not _is_admin():
            return _fail("Acquisition reconciliation requires the admin profile", 403)
        if acquisition_reconciliation_runner is None:
            return _fail("Acquisition reconciliation is unavailable", 503)
        body = request.get_json(silent=True) or {}
        apply_changes = request.method == "POST" and body.get("apply") is True
        try:
            report = acquisition_reconciliation_runner(dry_run=not apply_changes)
        except Exception as exc:  # noqa: BLE001
            logger.error("Acquisition reconciliation failed: %s", exc)
            return _fail(str(exc), 500)
        return jsonify({"success": True, "report": report})

    @_route(
        "/api/library/v2/maintenance/integrity-report", methods=["GET"],
    )
    def lib2_integrity_report():
        """Admin-only, read-only report over every available integrity index."""
        if not _is_admin():
            return _fail("The integrity report requires the admin profile", 403)
        if integrity_report_runner is None:
            return _fail("The integrity report is unavailable", 503)
        try:
            max_findings = min(
                5000, max(0, int(request.args.get("max_findings", 1000))),
            )
        except (TypeError, ValueError):
            return _fail("max_findings must be an integer")
        refresh = str(request.args.get("refresh") or "").strip().lower() in {
            "1", "true", "yes",
        }
        # the report checks every library file on disk, most of an hour on a
        # 300k-track library, and the request used to wait for all of it. it
        # now runs as a job; the request waits a moment, then answers 202
        # with the job and the next call gets the finished report.
        # review 5 perf
        with _integrity_lock:
            if not refresh:
                ready = _integrity_ready(max_findings)
                if ready is not None:
                    return jsonify(ready)
            try:
                job = _job_registry.start("integrity-report")
                done = threading.Event()
                _integrity_state["done"] = done
                _start_integrity_job(job["job_id"], max_findings, done)
            except JobAlreadyRunning as exc:
                job = exc.state
                done = _integrity_state.get("done") or threading.Event()
        job_id = job["job_id"]
        if done.wait(_INTEGRITY_REPORT_WAIT_S):
            with _integrity_lock:
                error = _integrity_state.get("error")
                if error and error[0] == job_id:
                    return _fail(error[1], 500)
                ready = _integrity_ready(max_findings)
                if ready is not None:
                    return jsonify(ready)
        state = _job_registry.get(job_id) or job
        return jsonify({
            "success": True,
            "running": bool(state.get("running")),
            "job_id": job_id,
            "current": state.get("current", 0),
            "total": state.get("total", 0),
        }), 202

    _integrity_lock = threading.Lock()
    _integrity_state: Dict[str, Any] = {
        "report": None, "max_findings": -1, "generated_at": None,
        "error": None, "done": None,
    }

    def _integrity_ready(max_findings: int) -> Optional[Dict[str, Any]]:
        """The last finished report, if fresh and big enough; under the lock."""
        report = _integrity_state["report"]
        if report is None or _integrity_state["max_findings"] < max_findings:
            return None
        if time.time() - _integrity_state["generated_at"] > _INTEGRITY_REPORT_FRESH_S:
            return None
        findings = list(report.get("findings") or [])
        if len(findings) > max_findings:
            # same first findings a run with this bound would have kept
            report = {**report, "findings": findings[:max_findings], "truncated": True}
        return {
            "success": True,
            "report": report,
            "generated_at": _integrity_state["generated_at"],
        }

    def _start_integrity_job(job_id: str, max_findings: int, done: threading.Event) -> None:
        def _progress(current, total):
            try:
                _job_registry.update(job_id, current=current, total=total)
            except Exception as exc:  # noqa: BLE001
                logger.debug("integrity report progress update failed: %s", exc)

        def _run():
            try:
                report = integrity_report_runner(
                    max_findings=max_findings, progress=_progress,
                )
                with _integrity_lock:
                    _integrity_state.update(
                        report=report, max_findings=max_findings,
                        generated_at=time.time(), error=None,
                    )
                _job_registry.update(job_id, result={
                    "findings_total": report.get("findings_total"),
                    "truncated": report.get("truncated"),
                })
            except Exception as exc:  # noqa: BLE001
                logger.error("Library integrity report failed: %s", exc)
                with _integrity_lock:
                    _integrity_state["error"] = (job_id, str(exc))
                _job_registry.update(job_id, error=str(exc))
            finally:
                _job_registry.finish(job_id)
                done.set()

        try:
            threading.Thread(
                target=carrying_scope(_run), name="lib2-integrity-report", daemon=True,
            ).start()
        except Exception:
            # a job that never ran must not block every later report
            _job_registry.finish(job_id, error="could not start the report")
            done.set()
            raise

    def _bulk_track_ids_for_albums(conn, album_ids: List[int]) -> List[int]:
        if not album_ids:
            return []
        marks = ",".join("?" for _ in album_ids)
        return [r["id"] for r in conn.execute(
            f"SELECT id FROM lib2_tracks WHERE album_id IN ({marks})", album_ids)]

    @_route("/api/library/v2/artists/<int:artist_id>/releases/monitor", methods=["POST"])
    def lib2_bulk_monitor(artist_id):
        """Bulk-set the monitor flag on an artist's releases.

        Body: ``{"scope": "albums"|"eps"|"singles"|"all", "monitored": bool,
        "album_ids": [int, ...]}``.  ``album_ids`` is an optional fail-closed
        allowlist used when the UI is showing a filtered release set.
        Runs in the background: monitoring unowned releases resolves each
        tracklist from a metadata provider before mirroring to the wishlist.
        """
        body = request.get_json(silent=True) or {}
        scope = str(body.get("scope") or "all")
        monitored = bool(body.get("monitored", True))
        requested_album_ids = body.get("album_ids")
        album_allowlist = None
        if requested_album_ids is not None:
            if not isinstance(requested_album_ids, list) or len(requested_album_ids) > 5000:
                return _fail("album_ids must be a list of at most 5000 IDs")
            if any(
                isinstance(album_id, bool)
                or not isinstance(album_id, int)
                or album_id <= 0
                for album_id in requested_album_ids
            ):
                return _fail("album_ids must contain positive integers")
            album_allowlist = sorted(set(requested_album_ids))
        from core.library2.sql_util import owner_clause
        type_filter = {
            "albums": "al.album_type NOT IN ('single','ep')",
            "eps": "al.album_type = 'ep'",
            "singles": "al.album_type = 'single'",
            "all": "1=1",
            # Lidarr's "Monitor missing": only releases that are incomplete --
            # in the library this runs in (#1199): complete in the house is
            # not complete in Kim's
            "missing": f"""(
                COALESCE(al.expected_track_count,
                         (SELECT COUNT(*) FROM lib2_tracks t2 WHERE t2.album_id = al.id)) >
                (SELECT COUNT(DISTINCT t3.id) FROM lib2_tracks t3
                   JOIN lib2_track_files tf3 ON tf3.track_id = t3.id
                  WHERE t3.album_id = al.id
                    AND COALESCE(tf3.file_state,'active')
                        NOT IN ('missing_confirmed','deleted')
                    {owner_clause(column="tf3.owner_profile_id")})
            )""",
        }.get(scope)
        if not type_filter:
            return _fail("Unknown scope")
        try:
            # All monitor scopes mutate the same rule/projection set and must
            # therefore serialize with each other. Other job kinds stay free.
            job = _job_registry.start("monitor")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        # Resolve the active profile OUTSIDE the thread (request context) —
        # _profile() degrades to 1 without one, which would mirror into the
        # wrong user's wishlist on multi-profile installs.
        active_profile = _intent_profile()
        # same for the shared intent (review 5 R5-B-2): the thread has no
        # request, so a member read as the admin there and wrote the shared
        # monitored columns
        shared_intent = _shared_intent()

        def _run():
            db = get_database()
            try:
                with closing(db._get_connection()) as conn:
                    from core.library2.artist_aliases import artist_fronted_album_ids

                    albums = []
                    if album_allowlist is None or album_allowlist:
                        allowlist_sql = ""
                        # the releases the artist fronts, never the ones it
                        # only guests on (another artist's album, a compilation)
                        scoped_album_ids = artist_fronted_album_ids(conn, artist_id)
                        if not scoped_album_ids:
                            scoped_album_ids = [-1]
                        scope_marks = ",".join("?" for _ in scoped_album_ids)
                        params = list(scoped_album_ids)
                        if album_allowlist is not None:
                            marks = ",".join("?" for _ in album_allowlist)
                            allowlist_sql = f" AND al.id IN ({marks})"
                            params.extend(album_allowlist)
                        albums = [r["id"] for r in conn.execute(
                            f"""SELECT al.id FROM lib2_albums al
                               WHERE al.id IN ({scope_marks})
                                 AND {type_filter}{allowlist_sql}""",
                            params,
                        )]
                    _job_registry.update(job_id, total=len(albums))
                    mirrored = 0
                    for i, album_id in enumerate(albums):
                        _job_registry.update(job_id, current=i)
                        if monitored:
                            has_tracks = conn.execute(
                                "SELECT 1 FROM lib2_tracks WHERE album_id=? LIMIT 1",
                                (album_id,)).fetchone()
                            if not has_tracks:
                                try:
                                    from core.library2.completeness import resolve_tracklist
                                    resolve_tracklist(config_manager, conn, album_id)
                                except Exception as e:  # noqa: BLE001
                                    logger.debug("bulk tracklist resolve failed (%s): %s",
                                                 album_id, e)
                        if shared_intent:
                            conn.execute("UPDATE lib2_albums SET monitored=? WHERE id=?",
                                         (1 if monitored else 0, album_id))
                        from core.library2.monitor_rules import (
                            PROVENANCE_CASCADE,
                            PROVENANCE_USER,
                            record_rule,
                            record_rules,
                        )
                        record_rule(
                            conn,
                            "album",
                            album_id,
                            monitored,
                            PROVENANCE_USER,
                            profile_id=active_profile,
                        )
                        # Re-monitoring skips consolidated-away duplicates (the
                        # user just moved their file to the other variant) —
                        # both for the flag AND the wishlist mirror; unmonitoring
                        # always applies to every track. Hand-set tracks follow
                        # the release, as in the single-release toggle.
                        if monitored:
                            track_ids = [r["id"] for r in conn.execute(
                                f"SELECT id FROM lib2_tracks WHERE album_id=? "
                                f"AND {_NOT_CONSOLIDATED_SQL}", (album_id,))]
                        else:
                            track_ids = _bulk_track_ids_for_albums(conn, [album_id])
                        if track_ids:
                            marks = ",".join("?" for _ in track_ids)
                            if shared_intent:
                                conn.execute(
                                    f"UPDATE lib2_tracks SET monitored=? WHERE id IN ({marks})",
                                    [1 if monitored else 0, *track_ids])
                            record_rules(
                                conn,
                                "track",
                                track_ids,
                                monitored,
                                PROVENANCE_CASCADE,
                                profile_id=active_profile,
                            )
                        from core.library2.wanted import recompute_wanted_for_entity
                        recompute_wanted_for_entity(
                            conn,
                            "album",
                            album_id,
                            profile_id=active_profile,
                        )
                        conn.commit()
                        if track_ids:
                            from core.library2.wishlist_mirror import (
                                mirror_projected_tracks_wishlist,
                            )
                            mirrored += mirror_projected_tracks_wishlist(
                                db,
                                conn,
                                track_ids,
                                profile_id=active_profile,
                                user_initiated=True,
                            )
                    _job_registry.update(
                        job_id,
                        result={"albums": len(albums), "mirrored": mirrored},
                    )
            except Exception as e:  # noqa: BLE001
                logger.error("Bulk monitor failed (artist %s): %s", artist_id, e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-bulk-monitor", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/jobs/status")
    def lib2_job_status():
        job_id = str(request.args.get("job_id") or "").strip()
        state = _job_registry.get(job_id) if job_id else _job_registry.latest()
        if job_id and state is None:
            return _fail("Job not found", 404)
        if state is None:
            state = {
                "job_id": None,
                "running": False,
                "kind": None,
                "current": 0,
                "total": 0,
                "result": None,
                "error": None,
                "started_at": None,
                "finished_at": None,
            }
        return jsonify({"success": True, **state, "jobs": _job_registry.list()})

    # -- edit / delete / history (Lidarr artist-page actions) ------------------

    def _watchlist_metadata_sources() -> List[str]:
        """Mirror the source allow-list used by the legacy Watchlist settings."""
        sources = ["spotify", "deezer", "itunes", "discogs", "musicbrainz"]
        try:
            from core.metadata.registry import EXPERIMENTAL_SOURCES, is_source_enabled
            sources.extend(
                source for source in EXPERIMENTAL_SOURCES
                if is_source_enabled(source)
            )
        except Exception as exc:  # noqa: BLE001 - base sources remain usable
            logger.debug("optional Watchlist metadata sources unavailable: %s", exc)
        return list(dict.fromkeys(sources))

    @_route(
        "/api/library/v2/artists/<int:artist_id>/settings",
        methods=["GET", "PUT"],
    )
    def lib2_artist_settings(artist_id):
        """Read/write the existing Watchlist Artist Settings through lib2.

        Release filters, lookback, preferred provider and automatic download
        stay on ``watchlist_artists``.  Only ``monitor_new_items`` remains a
        lib2 field because it controls lib2 discography re-expansion.  The
        combined response lets the React page present one coherent settings
        surface without creating another configuration model (§52.3/§52.4).
        """
        from core.library2.artist_settings import (
            ArtistSettingsError,
            get_artist_settings,
            update_artist_settings,
        )
        conn = _conn()
        sources = _watchlist_metadata_sources()
        try:
            # the acting profile's own watchlist row: the admin working in
            # profile 3's library edits profile 3's, a member edits their own
            # (both read and wrote the admin's before)
            acting = _intent_profile()
            if request.method == "PUT":
                body = request.get_json(silent=True)
                if isinstance(body, dict) and not _is_admin():
                    # one artist row serves every library
                    body = {k: v for k, v in body.items() if k != "monitor_new_items"}
                settings = update_artist_settings(
                    conn,
                    artist_id,
                    body,
                    profile_id=acting,
                    allowed_metadata_sources=sources,
                )
                conn.commit()
            else:
                settings = get_artist_settings(
                    conn, artist_id, profile_id=acting
                )
            try:
                from core.metadata.registry import get_primary_source
                global_source = get_primary_source()
            except Exception:  # noqa: BLE001
                global_source = None
            artist_stats = None
            spotify_id = (settings.get("provider_ids") or {}).get("spotify")
            if request.method == "GET" and live_artist_stats_getter and spotify_id:
                try:
                    artist_stats = live_artist_stats_getter(spotify_id)
                except Exception:  # noqa: BLE001 - identity card degrades gracefully
                    logger.debug("live artist stats fetch failed for %s", spotify_id, exc_info=True)
            return jsonify({
                "success": True,
                "settings": settings,
                "metadata_sources": sources,
                "global_metadata_source": global_source,
                **({"artist_stats": artist_stats} if artist_stats else {}),
            })
        except ArtistSettingsError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        finally:
            conn.close()

    @_route("/api/library/v2/artists/<int:artist_id>/naming")
    def lib2_artist_naming(artist_id):
        """What new downloads of this artist are filed and tagged as (#2165).

        A download is named after the library artist it belongs to, found by
        provider id, so a source that still says "Machine Gun Kelly" files
        under "mgk". The name is pinned with the artist's ``name`` metadata
        override (``PATCH /api/library/v2/metadata-overrides/artist/<id>``)."""
        from core.library2.artist_naming import artist_naming
        try:
            from core.metadata.registry import get_primary_source
            primary = get_primary_source()
        except Exception:  # noqa: BLE001 - the other sources still answer
            primary = ""
        with closing(_conn()) as conn:
            naming = artist_naming(conn, artist_id, primary_source=primary or "")
        if naming is None:
            return _fail("Artist not found", 404)
        return jsonify({"success": True, **naming})

    @_route("/api/library/v2/artists/<int:artist_id>/edit", methods=["POST"])
    def lib2_edit_artist(artist_id):
        """Update artist-level settings. Currently: ``monitor_new_items``
        ('all'|'none'|'new') — how future discography refreshes should treat
        newly discovered releases."""
        body = request.get_json(silent=True) or {}
        monitor_new = str(body.get("monitor_new_items") or "").strip()
        if monitor_new not in ("all", "none", "new"):
            return _fail("monitor_new_items must be all|none|new")
        with closing(_conn()) as conn:
            cur = conn.execute(
                "UPDATE lib2_artists SET monitor_new_items=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                (monitor_new, artist_id))
            if not cur.rowcount:
                return _fail("Artist not found", 404)
            conn.commit()
        return jsonify({"success": True, "monitor_new_items": monitor_new})

    _ALBUM_TYPES = ("album", "single", "ep", "compilation", "live")

    @_route("/api/library/v2/albums/<int:album_id>/edit", methods=["POST"])
    def lib2_edit_album(album_id):
        """Correct the effective album type without rewriting provider data."""
        body = request.get_json(silent=True) or {}
        album_type = str(body.get("album_type") or "").strip().lower()
        if album_type not in _ALBUM_TYPES:
            return _fail(f"album_type must be one of {'|'.join(_ALBUM_TYPES)}")
        conn = _conn()
        try:
            from core.library2.metadata_overrides import (
                MetadataOverrideError,
                set_field_override,
            )
            set_field_override(
                conn,
                entity_type="release_group",
                entity_id=album_id,
                field_name="album_type",
                value=album_type,
                profile_id=_profile(),
                reason="album_type_edit",
            )
            conn.commit()
        except MetadataOverrideError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        finally:
            conn.close()
        return jsonify({"success": True, "album_type": album_type})

    @_route("/api/library/v2/metadata-overrides/write-jobs/<job_id>")
    def lib2_metadata_override_write_job_status(job_id):
        """Poll status of a background UI metadata write-through job."""
        from core.library2.override_write_through import get_write_through_job
        job = get_write_through_job(job_id)
        if not job:
            return _fail("Write job not found", 404)
        return jsonify({"success": True, "job": job})

    @_route(
        "/api/library/v2/metadata-overrides/<entity_type>/<int:entity_id>",
        methods=["PATCH"],
    )
    def lib2_metadata_overrides_batch(entity_type, entity_id):
        """Atomically set and clear validated metadata corrections."""
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return _fail("JSON body is required")
        values = body.get("set", {})
        clear = body.get("clear", [])
        if not isinstance(values, dict) or not isinstance(clear, list) or not all(
            isinstance(field, str) for field in clear
        ):
            return _fail("set must be an object and clear must be a string array")
        overlap = set(values).intersection(clear)
        if overlap:
            return _fail("fields cannot be both set and cleared: " + ",".join(sorted(overlap)))
        if not values and not clear:
            return _fail("no metadata changes supplied")

        from core.library2.metadata_overrides import (
            MetadataOverrideError,
            clear_field_override,
            get_field_overrides,
            set_field_override,
        )
        conn = _conn()
        prev_artist_name = None
        try:
            if str(entity_type).strip().lower() == "artist" and "name" in values:
                existing_ov = get_field_overrides(conn, entity_type="artist", entity_id=entity_id)
                if "name" in existing_ov and isinstance(existing_ov["name"].value, str):
                    prev_artist_name = existing_ov["name"].value
                else:
                    arow = conn.execute(
                        "SELECT name FROM lib2_artists WHERE id = ?", (entity_id,)
                    ).fetchone()
                    if arow and arow[0]:
                        prev_artist_name = str(arow[0]).strip()
            for field_name, value in values.items():
                set_field_override(
                    conn,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    field_name=field_name,
                    value=value,
                    profile_id=_profile(),
                    reason="metadata_edit",
                )
            for field_name in clear:
                clear_field_override(
                    conn,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    field_name=field_name,
                    profile_id=_profile(),
                )
            overrides = get_field_overrides(
                conn,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            # Release any explicit locks for cleared fields inside this fast DB txn.
            if clear:
                from core.library2.override_write_through import unlock_cleared_override
                from core.library2.paths import resolve_lib2_path
                for cleared_field in clear:
                    unlock_cleared_override(
                        conn,
                        entity_type,
                        entity_id,
                        cleared_field,
                        resolve_path=resolve_lib2_path,
                    )
            conn.commit()
        except MetadataOverrideError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        finally:
            conn.close()

        # Default False until the UI ships preview/undo/lock indicators; when requested,
        # run as a background job AFTER the DB transaction has committed and closed.
        write_job = None
        if values and bool(body.get("write_to_files", False)):
            from core.library2.override_write_through import start_override_write_through_job
            from core.library2.paths import resolve_lib2_path
            write_vals = dict(values)
            if prev_artist_name:
                write_vals["_old_name"] = prev_artist_name
            job = start_override_write_through_job(
                _conn,
                entity_type,
                entity_id,
                write_vals,
                resolve_path=resolve_lib2_path,
                auto_lock=bool(body.get("auto_lock", False)),
            )
            write_job = {"job_id": job["job_id"], "status": job["status"]}

        resp = {
            "success": True,
            "overrides": {
                field_name: override.value
                for field_name, override in overrides.items()
            },
        }
        if write_job is not None:
            resp["write_job"] = write_job
        return jsonify(resp)

    @_route(
        "/api/library/v2/metadata-overrides/<entity_type>/<int:entity_id>/<field_name>",
        methods=["PUT", "DELETE"],
    )
    def lib2_metadata_override(entity_type, entity_id, field_name):
        """Set or clear one validated admin metadata correction."""
        from core.library2.metadata_overrides import (
            MetadataOverrideError,
            clear_field_override,
            set_field_override,
        )
        conn = _conn()
        try:
            if request.method == "DELETE":
                removed = clear_field_override(
                    conn,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    field_name=field_name,
                    profile_id=_profile(),
                )
                from core.library2.override_write_through import unlock_cleared_override
                from core.library2.paths import resolve_lib2_path
                unlock_cleared_override(
                    conn,
                    entity_type,
                    entity_id,
                    field_name,
                    resolve_path=resolve_lib2_path,
                )
                conn.commit()
                return jsonify({"success": True, "removed": removed})

            body = request.get_json(silent=True)
            if not isinstance(body, dict) or "value" not in body:
                return _fail("JSON body must contain value")
            prev_artist_name = None
            if str(entity_type).strip().lower() == "artist" and str(field_name).strip().lower() == "name":
                from core.library2.metadata_overrides import get_field_overrides
                existing_ov = get_field_overrides(conn, entity_type="artist", entity_id=entity_id)
                if "name" in existing_ov and isinstance(existing_ov["name"].value, str):
                    prev_artist_name = existing_ov["name"].value
                else:
                    arow = conn.execute(
                        "SELECT name FROM lib2_artists WHERE id = ?", (entity_id,)
                    ).fetchone()
                    if arow and arow[0]:
                        prev_artist_name = str(arow[0]).strip()
            override = set_field_override(
                conn,
                entity_type=entity_type,
                entity_id=entity_id,
                field_name=field_name,
                value=body["value"],
                profile_id=_profile(),
                reason=body.get("reason"),
            )
            conn.commit()
        except MetadataOverrideError as exc:
            conn.rollback()
            return _fail(str(exc), exc.status)
        finally:
            conn.close()

        write_job = None
        if bool(body.get("write_to_files", False)):
            from core.library2.override_write_through import start_override_write_through_job
            from core.library2.paths import resolve_lib2_path
            write_vals = {field_name: override.value}
            if prev_artist_name:
                write_vals["_old_name"] = prev_artist_name
            job = start_override_write_through_job(
                _conn,
                entity_type,
                entity_id,
                write_vals,
                resolve_path=resolve_lib2_path,
                auto_lock=bool(body.get("auto_lock", False)),
            )
            write_job = {"job_id": job["job_id"], "status": job["status"]}

        resp = {
            "success": True,
            "override": {
                "entity_type": override.entity_type,
                "entity_id": override.entity_id,
                "field_name": override.field_name,
                "value": override.value,
                "reason": override.reason,
            },
        }
        if write_job is not None:
            resp["write_job"] = write_job
        return jsonify(resp)

    def _unmonitor_tracks_and_delete(db, conn, *, artist_id: Optional[int] = None,
                                     album_ids: Optional[List[int]] = None,
                                     keep_listed: bool = False) -> Dict[str, int]:
        """Shared delete path: unmirror wishlist entries, then delete lib2 rows.

        NEVER touches files on disk — this removes library entries only,
        exactly like Lidarr's 'delete artist' without the delete-files box.

        For an artist, only albums whose ``primary_artist_id`` IS the artist
        cascade. Albums the artist merely appears on (featured/various) belong
        to another primary artist and must survive; only the credit rows are
        detached by the caller (audit P0-01).
        """
        if album_ids is None:
            album_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM lib2_albums WHERE primary_artist_id=?",
                (artist_id,))]
        track_ids = _bulk_track_ids_for_albums(conn, album_ids)
        # Enqueue the wishlist un-mirrors BEFORE the rows vanish (the payload
        # builder needs them) and in the SAME transaction as the deletes —
        # the route drains the outbox after committing (audit P0-04).
        # every profile that wished for one of them: the delete below drops
        # every profile's wanted rows, and each wishlist holds its own copy.
        # only the clicking profile's was withdrawn, so the others kept
        # searching for tracks of an album that is gone
        from core.library2.mirror_outbox import enqueue_tracks, intent_profile_ids
        unmirrored = 0
        if track_ids:
            profiles = intent_profile_ids(conn, track_ids=track_ids, album_ids=album_ids)
            for profile_id in sorted(profiles | {_intent_profile()}):
                unmirrored += len(enqueue_tracks(conn, track_ids, False, profile_id=profile_id))
        removed_albums = 0
        kept_listed = 0
        for aid_ in album_ids:
            if keep_listed and _provider_listed(conn, aid_):
                _forget_owned_release(conn, aid_)
                kept_listed += 1
                continue
            conn.execute("DELETE FROM lib2_album_artists WHERE album_id=?", (aid_,))
            conn.execute(
                "DELETE FROM lib2_track_artists WHERE track_id IN "
                "(SELECT id FROM lib2_tracks WHERE album_id=?)", (aid_,))
            conn.execute(
                "DELETE FROM lib2_track_files WHERE track_id IN "
                "(SELECT id FROM lib2_tracks WHERE album_id=?)", (aid_,))
            conn.execute(
                "DELETE FROM lib2_wanted_tracks WHERE track_id IN "
                "(SELECT id FROM lib2_tracks WHERE album_id=?)", (aid_,))
            conn.execute("DELETE FROM lib2_tracks WHERE album_id=?", (aid_,))
            conn.execute("DELETE FROM lib2_albums WHERE id=?", (aid_,))
            removed_albums += 1
            _delete_artwork_files(db, "album", aid_)
        return {"albums": removed_albums, "tracks": len(track_ids), "unmirrored": unmirrored,
                "kept_listed": kept_listed}

    def _provider_listed(conn, album_id: int) -> bool:
        """a release a metadata provider lists (it carries a provider id)"""
        row = conn.execute("SELECT spotify_id, musicbrainz_id, external_ids FROM lib2_albums WHERE id=?",
                           (int(album_id),)).fetchone()
        if not row:
            return False
        if row["spotify_id"] or row["musicbrainz_id"]:
            return True
        from core.library2.provider_ids import parse_external_ids, provider_only
        return bool(provider_only(parse_external_ids(row["external_ids"])))

    def _forget_owned_release(conn, album_id: int) -> None:
        """#2012: removing a release the provider lists takes it out of the
        library, not off the artist's discography. as in lidarr (and 3.6.1's
        provider-counted page) it stays listed, not owned and not wanted, so
        "2 of 3" doesn't become "2 of 2" until the next discography refresh.
        its file links and wanted rows go, its intent becomes an explicit no,
        so the back catalogue's auto add doesn't wish it straight back"""
        from core.library2.monitor_rules import PROVENANCE_USER, record_rule
        track_ids = [r[0] for r in conn.execute("SELECT id FROM lib2_tracks WHERE album_id=?",
                                                (int(album_id),))]
        marks = ",".join("?" for _ in track_ids) or "NULL"
        profiles = {int(r[0]) for r in conn.execute(
            "SELECT DISTINCT profile_id FROM lib2_monitor_rules WHERE "
            f"(entity_type='album' AND entity_id=?) OR (entity_type='track' AND entity_id IN ({marks}))",
            (int(album_id), *track_ids))} | {_intent_profile()}
        conn.execute(f"DELETE FROM lib2_track_files WHERE track_id IN ({marks})", track_ids)
        conn.execute(f"DELETE FROM lib2_wanted_tracks WHERE track_id IN ({marks})", track_ids)
        conn.execute(f"UPDATE lib2_tracks SET monitored=0, updated_at=CURRENT_TIMESTAMP "
                     f"WHERE id IN ({marks})", track_ids)
        conn.execute("UPDATE lib2_albums SET monitored=0, origin='discography', "
                     "updated_at=CURRENT_TIMESTAMP WHERE id=?", (int(album_id),))
        for profile in sorted(profiles):
            record_rule(conn, "album", int(album_id), False, PROVENANCE_USER, profile_id=profile)
            for track_id in track_ids:
                record_rule(conn, "track", track_id, False, PROVENANCE_USER, profile_id=profile)

    def _refresh_cached_artwork(db, album_ids, artist_ids) -> None:
        """Rebuild the covers a refresh scope already shows, in place.

        They used to be deleted before the scan, so every cover on the page
        blanked until the background build caught up. A rebuild replaces a
        changed cover atomically, keeps an unchanged one (and its ?v=), and
        keeps the old one when nothing resolves. A manual pick still wins:
        the build reads the override first. Uncached entities stay lazy.
        """
        from core.library2.artwork import artwork_file, build_artwork
        with closing(db._get_connection()) as conn:
            for kind, ids in (("album", album_ids), ("artist", artist_ids)):
                for eid in ids:
                    if not artwork_file(db, kind, eid).exists():
                        continue
                    try:
                        build_artwork(db, conn, config_manager, kind, eid, force=True)
                    except Exception as e:  # noqa: BLE001 - a cover never fails the scan
                        logger.debug("artwork refresh failed (%s %s): %s", kind, eid, e)

    def _delete_artwork_files(db, kind: str, eid: int) -> None:
        """Remove the cached artwork (full + thumb) of a deleted entity."""
        try:
            from core.library2.artwork import (
                artwork_file, forget_artwork_versions, thumb_file,
            )
            for f in (artwork_file(db, kind, eid), thumb_file(db, kind, eid)):
                if f.exists():
                    try:
                        f.unlink()
                    except OSError:
                        pass
            # dd28-26: the in-process version cache still holds this entity's
            # last mtime.  SQLite reuses AUTOINCREMENT-free rowids, so a later
            # entity can land on the same id and inherit a ``?v=`` token that
            # points at deleted art — behind a 7-day ``immutable`` header.
            forget_artwork_versions(db, kind, eid)
        except Exception as e:  # noqa: BLE001
            logger.debug("artwork cleanup failed (%s %s): %s", kind, eid, e)

    def _artist_media_servers(conn, artist_id):
        """The media servers that know this artist (or one of its aliases):
        removing it here, its files still on that server, the server's next
        sync adds it back."""
        from core.library2.queries import _media_server_sources_many
        canonical = conn.execute(
            "SELECT COALESCE(canonical_artist_id, id) FROM lib2_artists WHERE id=?",
            (artist_id,)).fetchone()
        if canonical is None:
            return []
        try:
            return sorted(_media_server_sources_many(conn, "artist", [int(canonical[0])])
                          .get(int(canonical[0]), []))
        except Exception as exc:  # noqa: BLE001 - a hint, never a failed delete
            logger.debug("media server lookup for artist %s failed: %s", artist_id, exc)
            return []

    @_route("/api/library/v2/artists/<int:artist_id>/delete-preview")
    def lib2_artist_delete_preview(artist_id):
        """Impact preview for artist delete: what cascades, what survives.

        Only releases the artist owns (``primary_artist_id``) are removed.
        Featured/various participations on other artists' releases are merely
        detached; the UI shows both numbers before the user commits."""
        with closing(_conn()) as conn:
            row = conn.execute("SELECT name FROM lib2_artists WHERE id=?",
                               (artist_id,)).fetchone()
            if not row:
                return _fail("Artist not found", 404)
            album_ids = [r["id"] for r in conn.execute(
                "SELECT id FROM lib2_albums WHERE primary_artist_id=?", (artist_id,))]
            track_ids = _bulk_track_ids_for_albums(conn, album_ids)
            file_links = 0
            if track_ids:
                marks = ",".join("?" for _ in track_ids)
                file_links = conn.execute(
                    f"SELECT COUNT(*) FROM lib2_track_files WHERE track_id IN ({marks})",
                    track_ids).fetchone()[0]
            detached = conn.execute(
                """SELECT COUNT(*) FROM lib2_album_artists aa
                   JOIN lib2_albums al ON al.id = aa.album_id
                   WHERE aa.artist_id=? AND al.primary_artist_id<>?""",
                (artist_id, artist_id)).fetchone()[0]
            servers = _artist_media_servers(conn, artist_id)
            return jsonify({"success": True, "artist": row["name"],
                            "albums": len(album_ids), "tracks": len(track_ids),
                            "file_links": file_links, "detached_albums": detached,
                            "media_servers": servers, "returns_on_rescan": bool(servers)})

    @_route("/api/library/v2/<entity>/<int:eid>/file-delete-preview")
    def lib2_file_delete_preview(entity, eid):
        """ADR-05 preview for the separate physical-file command.

        Optional ``?file_ids=1,2,3`` (C2) narrows the usual whole-entity
        scope to a caller-selected subset — the Manage Track Files "Files"
        tab bulk-delete uses this to preview/execute only the checked rows.
        """
        from core.library2.file_delete import FileDeleteError, preview_entity_files
        file_ids = None
        raw_ids = request.args.get("file_ids")
        if raw_ids:
            try:
                file_ids = [int(v) for v in raw_ids.split(",") if v.strip()]
            except ValueError:
                return _fail("file_ids must be integers")
        try:
            preview = preview_entity_files(
                get_database(), entity=entity, entity_id=eid, file_ids=file_ids
            )
            return jsonify({"success": True, **preview})
        except FileDeleteError as exc:
            return _fail(str(exc), exc.status)

    @_route(
        "/api/library/v2/<entity>/<int:eid>/file-delete",
        methods=["POST"],
    )
    def lib2_file_delete(entity, eid):
        """Execute a fresh-token-validated, journaled ADR-05 delete.

        Body may carry ``file_ids`` (C2) — must match whatever selection
        produced ``preview_token``, otherwise the stale-preview check rejects
        it same as any other scope drift.
        """
        from core.library2.file_delete import FileDeleteError, delete_entity_files
        try:
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise FileDeleteError("JSON body is required")
            file_ids = body.get("file_ids")
            if file_ids is not None and (
                not isinstance(file_ids, list)
                or not all(isinstance(v, int) for v in file_ids)
            ):
                raise FileDeleteError("file_ids must be a list of integers")
            from core.imports.paths import docker_resolve_path
            from core.library.deleted_quarantine import quarantine_mover
            # Into the deleted-files folder, restorable until retention clears it.
            transfer = docker_resolve_path(config_get("soulseek.transfer_path", "./Transfer"))
            operation = delete_entity_files(
                get_database(),
                entity=entity,
                entity_id=eid,
                preview_token=body.get("preview_token"),
                file_ids=file_ids,
                actor="user",
                actor_profile_id=_profile(),
                unlink=quarantine_mover(transfer, "library_delete"),
                mode="quarantine",
            )
            _unmonitor_after_removal(body, entity, eid, file_ids, operation)
            _reproject_after_file_removal(operation.get("track_ids") or [])
            return jsonify({"success": True, "operation": operation})
        except FileDeleteError as exc:
            return _fail(str(exc), exc.status)

    def _unmonitor_after_removal(body, entity, eid, file_ids, operation) -> None:
        """"Don't download again": unmonitor what was removed before the
        re-projection could turn it into Wanted. The whole entity for an
        artist/album removal, only the affected tracks for a file selection."""
        if body.get("unmonitor") is not True:
            return
        targets = ([(entity, eid)] if file_ids is None else
                   [("tracks", t) for t in sorted(set(operation.get("track_ids") or []))])
        for kind, target in targets:
            _apply_monitor(kind, int(target), False)

    def _songs_not_wanted_again(track_ids) -> None:
        """a song you deleted by hand is not wanted again (#2591). it stayed
        monitored, so the re-projection made it Wanted and it was downloaded
        right back. the same as the delete dialog's "Don't download again";
        monitoring the song again brings it back"""
        for track_id in sorted({int(t) for t in track_ids or ()}):
            _apply_monitor("tracks", track_id, False)

    def _reproject_after_file_removal(track_ids: List[int]) -> None:
        """A removed file can turn a monitored track into Wanted again."""
        ids = sorted({int(track_id) for track_id in track_ids})
        if not ids:
            return
        db = get_database()
        with closing(db._get_connection()) as conn:
            from core.library2.wanted import recompute_wanted_for_entity
            from core.library2.mirror_outbox import enqueue_projected_tracks
            # every profile that tracks these songs, not only the one acting:
            # under "all libraries" a delete can take another profile's copy,
            # and that profile's wishlist must learn the song is missing too
            profiles = {int(_intent_profile())}
            marks = ",".join("?" for _ in ids)
            try:
                profiles.update(int(r[0]) for r in conn.execute(
                    f"SELECT DISTINCT profile_id FROM lib2_wanted_tracks WHERE track_id IN ({marks})",
                    ids))
                profiles.update(int(r[0]) for r in conn.execute(
                    f"SELECT DISTINCT profile_id FROM lib2_monitor_rules"
                    f" WHERE entity_type='track' AND entity_id IN ({marks})", ids))
            except Exception as exc:  # noqa: BLE001 - the acting profile still updates
                logger.debug("profiles for re-projection unknown: %s", exc)
            outbox_ids: List[int] = []
            for profile_id in sorted(profiles):
                for track_id in ids:
                    recompute_wanted_for_entity(conn, "tracks", track_id, profile_id=profile_id)
                outbox_ids.extend(enqueue_projected_tracks(conn, ids, profile_id=profile_id))
            conn.commit()
        # just these rows: a bare drain worked through the oldest rows of the
        # whole queue first, so behind a backlog the delete hung
        from core.library2.mirror_outbox import drain
        drain(db, ids=outbox_ids)
        # a removed copy's row is not a missing track (#1985)
        try:
            from core.library2.dedup_repair import fold_fileless_twins
            with closing(db._get_connection()) as conn:
                if fold_fileless_twins(conn, ids):
                    conn.commit()
        except Exception as exc:  # noqa: BLE001 - the removal itself is done
            logger.warning("leftover track rows not folded after a removal: %s", exc)

    @_route(
        "/api/library/v2/<entity>/<int:eid>/file-remove",
        methods=["POST"],
    )
    def lib2_file_remove(entity, eid):
        """Remove selected file records from Library v2, keeping disk files."""
        from core.library2.file_delete import (
            FileDeleteError,
            remove_entity_file_records,
        )
        try:
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise FileDeleteError("JSON body is required")
            file_ids = body.get("file_ids")
            if file_ids is not None and (
                not isinstance(file_ids, list)
                or not file_ids
                or not all(isinstance(v, int) for v in file_ids)
            ):
                raise FileDeleteError("file_ids must be a non-empty list of integers")
            operation = remove_entity_file_records(
                get_database(),
                entity=entity,
                entity_id=eid,
                file_ids=file_ids,
                actor="user",
                actor_profile_id=_profile(),
            )
            _unmonitor_after_removal(body, entity, eid, file_ids, operation)
            _reproject_after_file_removal(operation.get("track_ids") or [])
            return jsonify({"success": True, "operation": operation})
        except FileDeleteError as exc:
            return _fail(str(exc), exc.status)

    def _legacy_delete(entity: str, eid: int, track_id: Optional[int], delete_files: bool,
                       add_blacklist: bool = False):
        """The artist page's and the songs view's delete, on the journaled
        ADR-05 path: remove the library record and keep the file, or move the
        file to the deleted-files folder. A track is its album's files narrowed
        to that track. Answers the old routes' response shape."""
        from core.library2.file_delete import (
            FileDeleteError, delete_entity_files, preview_entity_files,
            remove_entity_file_records,
        )
        db = get_database()
        file_ids = None
        blacklist_entry = None
        if track_id is not None:
            with closing(db._get_connection()) as conn:
                row = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?",
                                   (int(track_id),)).fetchone()
                if not row:
                    return _fail("Track not found", 404)
                eid = int(row[0])
                if add_blacklist:
                    # 3.6.1's "delete and blacklist": the file's name is kept
                    # from coming back from the same source
                    hit = conn.execute(
                        "SELECT t.title, COALESCE(ar.name,''), f.path FROM lib2_tracks t "
                        "JOIN lib2_albums al ON al.id=t.album_id "
                        "LEFT JOIN lib2_artists ar ON ar.id=al.primary_artist_id "
                        "LEFT JOIN lib2_track_files f ON f.track_id=t.id "
                        "AND COALESCE(f.file_state,'active')<>'deleted' "
                        "WHERE t.id=? ORDER BY f.is_primary DESC LIMIT 1", (int(track_id),)).fetchone()
                    if hit and hit[2]:
                        blacklist_entry = (hit[0] or "", hit[1] or "",
                                           os.path.basename(str(hit[2]).replace("\\", "/")))
                file_ids = [int(r[0]) for r in conn.execute(
                    "SELECT id FROM lib2_track_files WHERE track_id=? "
                    "AND COALESCE(file_state,'active')<>'deleted'", (int(track_id),))]
            if not file_ids:
                return _fail("Track has no file in the library", 404)
        try:
            if not delete_files:
                operation = remove_entity_file_records(
                    db, entity=entity, entity_id=eid, file_ids=file_ids,
                    actor="user", actor_profile_id=_profile())
                if track_id is not None:
                    _songs_not_wanted_again(operation.get("track_ids") or [])
                _reproject_after_file_removal(operation.get("track_ids") or [])
                count = len(operation.get("track_ids") or [])
                return jsonify({"success": True, "deleted_count": count, "tracks_deleted": count,
                                "file_deleted": False, "files_deleted": 0, "files_failed": 0,
                                "blacklisted": _blacklist(db, blacklist_entry)})
            preview = preview_entity_files(db, entity=entity, entity_id=eid, file_ids=file_ids)
            from core.imports.paths import docker_resolve_path
            from core.library.deleted_quarantine import quarantine_mover
            transfer = docker_resolve_path(config_get("soulseek.transfer_path", "./Transfer"))
            operation = delete_entity_files(
                db, entity=entity, entity_id=eid, preview_token=preview.get("preview_token"),
                file_ids=file_ids, actor="user", actor_profile_id=_profile(),
                unlink=quarantine_mover(transfer, "library_delete"), mode="quarantine")
            if track_id is not None:
                _songs_not_wanted_again(operation.get("track_ids") or [])
            _reproject_after_file_removal(operation.get("track_ids") or [])
            count = len(operation.get("track_ids") or [])
            items = operation.get("items") or []
            # the album route's own keys too: the artist page's album delete
            # reads tracks_deleted / files_deleted / files_failed
            result = {"success": True, "deleted_count": count, "tracks_deleted": count,
                      "file_deleted": bool(preview.get("deletable_count")),
                      "files_deleted": sum(1 for i in items if i.get("status") == "deleted"),
                      "files_failed": sum(1 for i in items if i.get("status") == "failed"),
                      "blacklisted": _blacklist(db, blacklist_entry)}
            if not preview.get("deletable_count"):
                result["file_error"] = "The file couldn't be reached, so only the library record was removed"
            return jsonify(result)
        except FileDeleteError as exc:
            return _fail(str(exc), exc.status)

    def _blacklist(db, entry) -> bool:
        if not entry:
            return False
        try:
            return bool(db.add_to_blacklist(track_title=entry[0], track_artist=entry[1],
                                            blocked_filename=entry[2], blocked_username="",
                                            reason="user_rejected"))
        except Exception as exc:  # noqa: BLE001 - the delete already happened
            logger.debug("blacklist after delete failed: %s", exc)
            return False

    @_route("/api/library/track/<int:track_id>", methods=["DELETE"])
    def lib2_legacy_delete_track(track_id):
        """DELETE /api/library/track/<id>[?delete_file=true][&blacklist=true],
        the route the artist page and the songs view have always called."""
        return _legacy_delete("albums", 0, track_id,
                              request.args.get("delete_file", "false").lower() == "true",
                              add_blacklist=request.args.get("blacklist", "false").lower() == "true")

    @_route("/api/library/album/<int:album_id>", methods=["DELETE"])
    def lib2_legacy_delete_album(album_id):
        """DELETE /api/library/album/<id>[?delete_files=true]."""
        return _legacy_delete("albums", album_id, None,
                              request.args.get("delete_files", "false").lower() == "true")

    @_route("/api/library/v2/file-delete-operations/<operation_id>")
    def lib2_file_delete_operation(operation_id):
        from core.library2.file_delete import FileDeleteError, get_delete_operation
        try:
            return jsonify({
                "success": True,
                "operation": get_delete_operation(get_database(), operation_id),
            })
        except FileDeleteError as exc:
            return _fail(str(exc), exc.status)

    @_route("/api/library/v2/artists/<int:artist_id>", methods=["DELETE"])
    def lib2_delete_artist(artist_id):
        """Remove an artist (and their releases/tracks/file links) from
        Library v2. Files on disk are untouched; watchlist + wishlist mirrors
        are removed so nothing keeps auto-downloading for it."""
        stats = _remove_artist(artist_id)
        if stats is None:
            return _fail("Artist not found", 404)
        return jsonify({"success": True, **stats})

    def _remove_artist(artist_id: int) -> Optional[Dict[str, Any]]:
        """the artist delete itself, the single route's and the bulk delete's
        (#2333). None when there is no such artist"""
        db = get_database()
        with closing(db._get_connection()) as conn:
            row = conn.execute("SELECT id FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
            if not row:
                return None
            # asked before the rows go: a media-server artist comes back on the
            # server's next sync, and the answer says so (3.6.1 did)
            servers = _artist_media_servers(conn, artist_id)
            from core.library2.artist_settings import watching_profile_ids
            from core.library2.mirror_outbox import (
                drain_since, enqueue_artist_watchlist, intent_profile_ids, queue_mark,
            )
            mark = queue_mark(conn)
            # off every watchlist that has it, each profile keeps its own. only
            # the clicking profile's was removed, and another profile's
            # watchlist scan kept finding new releases for a deleted artist
            watchers = (set(watching_profile_ids(conn, artist_id))
                        | intent_profile_ids(conn, artist_ids=[artist_id])
                        | {_intent_profile()})
            for profile_id in sorted(watchers):
                enqueue_artist_watchlist(conn, artist_id, False, profile_id=profile_id)
            stats = _unmonitor_tracks_and_delete(db, conn, artist_id=artist_id)
            # Detach the artist from releases owned by OTHER primary artists
            # (featured/various credits). Those albums, tracks, files and
            # monitor state stay untouched — deleting a featured artist must
            # never take another artist's album with it.
            cur = conn.execute("DELETE FROM lib2_album_artists WHERE artist_id=?", (artist_id,))
            stats["detached_albums"] = cur.rowcount
            conn.execute("DELETE FROM lib2_track_artists WHERE artist_id=?", (artist_id,))
            # §40: if this row was someone's canonical artist, its alias rows
            # become standalone again instead of pointing at a deleted row —
            # explicit, since ALTER-migrated installs never got the column's
            # FK constraint (only fresh installs did; see docs §24.7).
            conn.execute(
                "UPDATE lib2_artists SET canonical_artist_id=NULL, "
                "updated_at=CURRENT_TIMESTAMP WHERE canonical_artist_id=?",
                (artist_id,))
            conn.execute("DELETE FROM lib2_artists WHERE id=?", (artist_id,))
            conn.commit()
            # this delete's own withdrawals, not the oldest rows of a backlog
            drain_since(db, mark)
            _delete_artwork_files(db, "artist", artist_id)
        return {**stats, "media_servers": servers, "returns_on_rescan": bool(servers)}

    # --- #2333: delete the files of several artists at once ------------------
    # the bulk bar's "Delete files": each artist goes the way the remove
    # dialog's "delete the files" takes one, its files into the deleted-files
    # folder through the journaled ADR-05 delete, then the artist delete.
    # nothing here decides anything a single delete doesn't.

    BULK_DELETE_LIMIT = 5000

    def _bulk_artist_ids():
        body = request.get_json(silent=True)
        raw = body.get("ids") if isinstance(body, dict) else None
        if (not isinstance(raw, list) or not raw
                or any(isinstance(v, bool) or not isinstance(v, int) for v in raw)):
            raise ValueError("ids must be a non-empty list of artist ids")
        if len(raw) > BULK_DELETE_LIMIT:
            raise ValueError(f"at most {BULK_DELETE_LIMIT} artists at once")
        return list(dict.fromkeys(int(v) for v in raw))

    def _keep_days() -> float:
        try:
            return float(config_get("library.deleted_keep_days", 0) or 0)
        except (TypeError, ValueError):
            return 0.0

    def _artist_file_blocker(preview: Dict[str, Any]) -> Optional[str]:
        """why a file delete would refuse this artist, in the dialog's words"""
        if preview.get("unsafe_count"):
            return (f"{preview['unsafe_count']} file(s) sit outside your library folders, "
                    "so nothing was deleted")
        if preview.get("shared_reference_count"):
            return "a file is shared with another artist's tracks, so nothing was deleted"
        return None

    @_route("/api/library/v2/artists/delete-files/preview", methods=["POST"])
    def lib2_bulk_delete_files_preview():
        """What deleting these artists' files would do: artists, albums,
        files and their size, and whether they can be restored."""
        from core.library2.file_delete import FileDeleteError, preview_entity_files
        try:
            artist_ids = _bulk_artist_ids()
        except ValueError as exc:
            return _fail(str(exc))
        db = get_database()
        with closing(db._get_connection()) as conn:
            marks = ",".join("?" for _ in artist_ids)
            found = {int(r[0]): r[1] for r in conn.execute(
                f"SELECT id, name FROM lib2_artists WHERE id IN ({marks})", artist_ids)}
            albums = conn.execute(
                f"SELECT COUNT(*) FROM lib2_albums WHERE primary_artist_id IN ({marks})",
                artist_ids).fetchone()[0]
        files = size = missing = 0
        blocked = []
        for artist_id in artist_ids:
            if artist_id not in found:
                continue
            try:
                preview = preview_entity_files(db, entity="artists", entity_id=artist_id)
            except FileDeleteError as exc:
                blocked.append({"id": artist_id, "name": found[artist_id], "reason": str(exc)})
                continue
            files += int(preview.get("file_count") or 0)
            size += int(preview.get("total_size") or 0)
            missing += int(preview.get("missing_count") or 0)
            reason = _artist_file_blocker(preview)
            if reason:
                blocked.append({"id": artist_id, "name": found[artist_id], "reason": reason})
        return jsonify({"success": True, "artists": len(found), "albums": int(albums),
                        "files": files, "total_size": size, "missing": missing,
                        "blocked": blocked, "not_found": len(artist_ids) - len(found),
                        "mode": "quarantine", "keep_days": _keep_days()})

    def _delete_artist_and_files(db, artist_id: int) -> Dict[str, Any]:
        """one artist: its files into the deleted-files folder, then off the
        library. raises FileDeleteError with what stopped it"""
        from core.imports.paths import docker_resolve_path
        from core.library.deleted_quarantine import quarantine_mover
        from core.library2.file_delete import (
            FileDeleteError, delete_entity_files, preview_entity_files,
        )
        preview = preview_entity_files(db, entity="artists", entity_id=artist_id)
        reason = _artist_file_blocker(preview)
        if reason:
            raise FileDeleteError(reason, 409)
        deleted = failed = 0
        track_ids: List[int] = []
        if preview.get("file_count"):
            transfer = docker_resolve_path(config_get("soulseek.transfer_path", "./Transfer"))
            operation = delete_entity_files(
                db, entity="artists", entity_id=artist_id,
                preview_token=preview.get("preview_token"), actor="user",
                actor_profile_id=_profile(),
                unlink=quarantine_mover(transfer, "library_delete"), mode="quarantine")
            items = operation.get("items") or []
            deleted = sum(1 for i in items if i.get("status") == "deleted")
            failed = sum(1 for i in items if i.get("status") == "failed")
            track_ids = list(operation.get("track_ids") or [])
            if operation.get("status") != "completed":
                # as the dialog does: the artist stays for review, and what did
                # go is told to the wishlist
                _reproject_after_file_removal(track_ids)
                raise FileDeleteError(
                    f"deleting the files {operation.get('status')}; the artist was kept for review",
                    409)
        stats = _remove_artist(artist_id)
        if stats is None:
            _reproject_after_file_removal(track_ids)
            raise FileDeleteError("Artist not found", 404)
        return {"files_deleted": deleted, "files_failed": failed, **stats}

    @_route("/api/library/v2/artists/delete-files", methods=["POST"])
    def lib2_bulk_delete_files():
        """Delete the files of each artist and take it off the library, one
        at a time. One artist failing doesn't stop the rest: every artist
        answers for itself."""
        from core.library2.file_delete import FileDeleteError
        try:
            artist_ids = _bulk_artist_ids()
        except ValueError as exc:
            return _fail(str(exc))
        db = get_database()
        results = []
        for artist_id in artist_ids:
            try:
                outcome = _delete_artist_and_files(db, artist_id)
                results.append({"id": artist_id, "ok": True, **outcome})
            except FileDeleteError as exc:
                results.append({"id": artist_id, "ok": False, "error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - one artist never stops the rest
                logger.exception("bulk file delete failed for artist %s", artist_id)
                results.append({"id": artist_id, "ok": False, "error": str(exc) or "Delete failed"})
        done = [r for r in results if r["ok"]]
        return jsonify({
            "success": True,
            "deleted": len(done),
            "failed": len(results) - len(done),
            "files_deleted": sum(r.get("files_deleted", 0) for r in done),
            "results": results,
        })

    @_route("/api/library/v2/albums/<int:album_id>", methods=["DELETE"])
    def lib2_delete_album(album_id):
        db = get_database()
        with closing(db._get_connection()) as conn:
            row = conn.execute("SELECT id FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
            if not row:
                return _fail("Album not found", 404)
            from core.library2.mirror_outbox import drain_since, queue_mark
            mark = queue_mark(conn)
            stats = _unmonitor_tracks_and_delete(db, conn, album_ids=[album_id], keep_listed=True)
            conn.commit()
            # this delete's own withdrawals, not the oldest rows of a backlog
            drain_since(db, mark)
        return jsonify({"success": True, **stats})

    @_route("/api/library/v2/artists/<int:artist_id>/duplicates")
    def lib2_artist_duplicates(artist_id):
        """Single↔album duplicate pairs for Manage Tracks: tracks whose
        ``canonical_track_id`` links a single release to the same recording on
        a regular album (linked by the importer). Each side carries its file's
        quality and monitor state so the user can decide which version to keep
        wanted. File links can be consolidated onto either recording and
        unwanted physical files are removed explicitly from Manage Tracks."""
        with closing(_conn()) as conn:
            if not conn.execute("SELECT 1 FROM lib2_artists WHERE id=?", (artist_id,)).fetchone():
                return _fail("Artist not found", 404)
            from core.library2.artist_aliases import artist_album_scope_ids

            album_ids = artist_album_scope_ids(conn, artist_id)
            album_marks = ",".join("?" for _ in album_ids) or "NULL"
            # each side's toggle is the caller's intent, not the shared
            # column (review 5 R5-X1-1)
            from core.library2.sql_util import monitored_sql
            rows = conn.execute(
                f"""SELECT s.id AS single_id, s.title,
                          {monitored_sql("track", "s")} AS single_monitored,
                          sal.title AS single_album,
                          c.id AS canonical_id,
                          {monitored_sql("track", "c")} AS canonical_monitored,
                          cal.title AS canonical_album
                     FROM lib2_tracks s
                     JOIN lib2_albums sal ON sal.id = s.album_id
                     JOIN lib2_tracks c ON c.id = s.canonical_track_id
                     JOIN lib2_albums cal ON cal.id = c.album_id
                    WHERE sal.id IN ({album_marks})
                      AND s.canonical_track_id IS NOT NULL
                    ORDER BY s.title COLLATE NOCASE""",
                album_ids,
            ).fetchall()

            # iss29-D12: one query for every track on the page instead of two
            # per pair. `primary_file_rows` is the existing batched form of the
            # exact same ADR-03 primary-file pick; the per-track version ran
            # 2xN queries for an artist whose duplicates list can be hundreds of
            # rows long.
            from core.library2.track_files import primary_file_rows

            _summary_fields = ("path", "format", "bitrate", "sample_rate", "bit_depth")
            _primary_files = primary_file_rows(
                conn,
                [r["single_id"] for r in rows] + [r["canonical_id"] for r in rows],
            )

            def _file_summary(track_id: int) -> Optional[Dict[str, Any]]:
                row = _primary_files.get(int(track_id))
                return {field: row.get(field) for field in _summary_fields} if row else None

            # Upstream e573bd5fc: removing the copy a server playlist points
            # at drops it from that playlist, so each side says where it is
            # listed. Best effort and cached; no media server means no hint.
            playlists: Dict[int, List[str]] = {}
            if rows:
                try:
                    from core.library.playlist_membership import (
                        _active_server_and_client, server_playlist_membership,
                    )
                    from core.library2.media_mappings import track_server_playlists

                    server, client = _active_server_and_client()
                    if server and client is not None:
                        playlists = track_server_playlists(
                            conn,
                            [r["single_id"] for r in rows] + [r["canonical_id"] for r in rows],
                            server,
                            server_playlist_membership(resolve=lambda: (server, client)),
                        )
                except Exception as exc:  # noqa: BLE001 - a hint, never a failed list
                    logger.debug("duplicate playlist hint skipped: %s", exc)

            pairs = [{
                "title": r["title"],
                "single": {
                    "track_id": r["single_id"],
                    "album_title": r["single_album"],
                    "monitored": bool(r["single_monitored"]),
                    "file": _file_summary(r["single_id"]),
                    "playlists": playlists.get(int(r["single_id"]), []),
                },
                "album": {
                    "track_id": r["canonical_id"],
                    "album_title": r["canonical_album"],
                    "monitored": bool(r["canonical_monitored"]),
                    "file": _file_summary(r["canonical_id"]),
                    "playlists": playlists.get(int(r["canonical_id"]), []),
                },
            } for r in rows]
        return jsonify({"success": True, "pairs": pairs})

    @_route("/api/library/v2/artists/<int:artist_id>/track-files")
    def lib2_artist_track_files(artist_id):
        """C2: Lidarr-style flat file list for Manage Track Files — every
        physical file this artist owns (quality/size/state), paginated.
        Independent of the single↔album duplicate pairs above; feeds the
        "Files" tab whose selection drives the ADR-05 preview/delete above."""
        from core.library2 import queries as Q
        search = request.args.get("search", "")
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 100))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        with closing(_conn()) as conn:
            if not conn.execute(
                "SELECT 1 FROM lib2_artists WHERE id=?", (artist_id,)
            ).fetchone():
                return _fail("Artist not found", 404)
            files, total = Q.list_artist_track_files(
                conn, artist_id, search=search, page=page, limit=limit)
            # hardening #1: a file of a song the profile's rules hide isn't listed
            from core.profile_visibility import filter_rows
            shown = filter_rows("track", files, id_key="track_id", music_conn=conn)
            total -= len(files) - len(shown)
            files = shown
        total_pages = (total + limit - 1) // limit if limit else 0
        return jsonify({
            "success": True,
            "files": files,
            "pagination": {
                "page": page, "limit": limit, "total_count": total,
                "total_pages": total_pages,
                "has_prev": page > 1, "has_next": page < total_pages,
            },
        })

    @_route("/api/library/v2/artists/<int:artist_id>/play-queue")
    def lib2_artist_play_queue(artist_id):
        """What the artist Play button queues: owned and known missing tracks,
        scoped by CREDIT rather than by album artist.

        The Files tab's endpoint above answers a different question — its
        ``primary_artist_id`` scope exists so a selection matches what the
        delete preview will see — and reusing it here dropped every release
        the artist only guests on, which the artist page itself shows."""
        from core.playback.library_v2 import artist_queue_rows
        try:
            page = int(request.args.get("page", 1))
            limit = int(request.args.get("limit", 100))
        except (TypeError, ValueError):
            return _fail("page/limit must be integers")
        if page < 1 or not 1 <= limit <= 500:
            return _fail("page must be positive and limit must be between 1 and 500")
        with closing(_conn()) as conn:
            if not conn.execute(
                "SELECT 1 FROM lib2_artists WHERE id=?", (artist_id,)
            ).fetchone():
                return _fail("Artist not found", 404)
            files, total = artist_queue_rows(
                conn, artist_id, page=page, limit=limit)
        total_pages = (total + limit - 1) // limit if limit else 0
        return jsonify({
            "success": True,
            "files": files,
            "pagination": {
                "page": page, "limit": limit, "total_count": total,
                "total_pages": total_pages,
                "has_prev": page > 1, "has_next": page < total_pages,
            },
        })

    @_route("/api/library/v2/tracks/<int:track_id>/canonical", methods=["POST"])
    def lib2_set_canonical(track_id):
        """Link/unlink a track to the canonical recording it duplicates.

        Body ``{"canonical_track_id": <id>}`` links (the importer's automatic
        single↔album detection can then be corrected/extended manually);
        ``{"canonical_track_id": null}`` unlinks — the track becomes its own
        canonical again and stops showing as "also on album"."""
        body = request.get_json(silent=True) or {}
        raw = body.get("canonical_track_id")
        with closing(_conn()) as conn:
            if not conn.execute("SELECT 1 FROM lib2_tracks WHERE id=?", (track_id,)).fetchone():
                return _fail("Track not found", 404)
            if raw in (None, "", 0):
                conn.execute(
                    "UPDATE lib2_tracks SET canonical_track_id=NULL, "
                    "updated_at=CURRENT_TIMESTAMP WHERE id=?", (track_id,))
                conn.commit()
                return jsonify({"success": True, "canonical_track_id": None})
            try:
                canonical_id = int(raw)
            except (TypeError, ValueError):
                return _fail("canonical_track_id must be an integer")
            from core.library2.duplicate_relationship import (
                DuplicateRelationshipError,
                validate_duplicate_pair,
            )
            try:
                validate_duplicate_pair(conn, track_id, canonical_id)
            except DuplicateRelationshipError as exc:
                return _fail(str(exc), exc.status)
            conn.execute(
                "UPDATE lib2_tracks SET canonical_track_id=?, "
                "updated_at=CURRENT_TIMESTAMP WHERE id=?", (canonical_id, track_id))
            conn.commit()
        return jsonify({"success": True, "canonical_track_id": canonical_id})

    @_route(
        "/api/library/v2/tracks/<int:track_id>/files/<int:file_id>/primary",
        methods=["POST"],
    )
    def lib2_set_primary_track_file(track_id, file_id):
        """Persist a deliberate primary choice for one physical version."""
        from core.library2.track_files import set_primary_file

        with closing(_conn()) as conn:
            if not conn.execute(
                "SELECT 1 FROM lib2_tracks WHERE id=?", (track_id,)
            ).fetchone():
                return _fail("Track not found", 404)
            if not set_primary_file(conn, track_id, file_id):
                return _fail("File is not an active version of this track", 404)
            conn.commit()
        return jsonify({"success": True, "track_id": track_id, "file_id": file_id})

    @_route("/api/library/v2/tracks/<int:track_id>/remove-leftover", methods=["POST"])
    def lib2_remove_leftover_track(track_id):
        """take a row with no file off its album when another row at its
        position has the file (#2094). it folds into that row."""
        from core.library2.dedup_repair import LeftoverError, remove_leftover_track
        from core.library2.mirror_outbox import drain_since, queue_mark
        db = get_database()
        with closing(db._get_connection()) as conn:
            mark = queue_mark(conn)
            try:
                result = remove_leftover_track(conn, track_id)
            except LeftoverError as e:
                return _fail(str(e), e.status)
            conn.commit()
        # its own wishlist withdrawals, not a backlog in front of them
        try:
            drain_since(db, mark)
        except Exception as e:  # noqa: BLE001 - the row is gone, the mirror catches up later
            logger.debug("outbox drain after leftover removal skipped: %s", e)
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/tracks/<int:track_id>/move-file", methods=["POST"])
    def lib2_move_track_file(track_id):
        """Move this track's file link onto another track (single↔album move).

        Body ``{"to_track_id": <id>}``. The file on disk is untouched — only
        the library's file↔track link moves; run Rename/Reorganize afterwards
        to re-folder it. The source track is unmonitored so the consolidated-
        away variant isn't immediately re-downloaded."""
        body = request.get_json(silent=True) or {}
        try:
            to_track_id = int(body.get("to_track_id") or 0)
        except (TypeError, ValueError):
            to_track_id = 0
        if not to_track_id:
            return _fail("to_track_id required")
        from core.library2.track_file_move import MoveError, move_track_file
        db = get_database()
        conn = db._get_connection()
        try:
            result = move_track_file(db, conn, track_id, to_track_id,
                                     wishlist_profile_id=_intent_profile())
        except MoveError as e:
            return _fail(str(e), e.status)
        except Exception as e:  # noqa: BLE001
            logger.error("track file move failed (%s → %s): %s", track_id,
                         to_track_id, e, exc_info=True)
            return _fail(str(e), 500)
        finally:
            conn.close()
        return jsonify({"success": True, **result})

    def _slot_move_source(body) -> Optional[int]:
        try:
            value = int((body or {}).get("source_track_id") or 0)
        except (TypeError, ValueError, AttributeError):
            return None
        return value if value > 0 else None

    @_route("/api/library/v2/tracks/<int:track_id>/move-into/preview", methods=["POST"])
    def lib2_slot_move_preview(track_id):
        """#2193: what moving a track you have into this missing slot would
        do (library rows, tags, folder), before anything changes."""
        source_id = _slot_move_source(request.get_json(silent=True))
        if not source_id:
            return _fail("source_track_id required")
        from core.library2.track_slot_move import SlotMoveError, preview_slot_move
        try:
            return jsonify(preview_slot_move(get_database(), source_id, track_id,
                                             config_manager=config_manager))
        except SlotMoveError as e:
            return _fail(str(e), e.status)

    @_route("/api/library/v2/tracks/<int:track_id>/move-into", methods=["POST"])
    def lib2_slot_move_apply(track_id):
        """#2193: move a track you have into this missing slot. The file
        moves (never a copy), the old row and its emptied album go, the tags
        are rewritten and the file is filed into this album's folder."""
        source_id = _slot_move_source(request.get_json(silent=True))
        if not source_id:
            return _fail("source_track_id required")
        from core.library2.track_slot_move import SlotMoveError, apply_slot_move
        try:
            result = apply_slot_move(get_database(), source_id, track_id,
                                     config_manager=config_manager,
                                     profile_id=_intent_profile())
        except SlotMoveError as e:
            return _fail(str(e), e.status)
        except Exception as e:  # noqa: BLE001
            logger.error("slot move failed (%s → %s): %s", source_id, track_id, e, exc_info=True)
            return _fail(str(e), 500)
        return jsonify(result)

    # -- use a file I already have ------------------------------------------
    # fill a wanted or missing track from a file you have: a library track
    # (relinked, never duplicated) or a file in a configured folder (imported,
    # or linked in place when its folder is read-only). the folder routes read
    # the disk, so even their GETs are the admin's (writes already are, _guard).

    def _use_file_admin():
        if not _is_admin():
            return _fail("Linking files is for the admin profile", 403)
        return None

    def _use_file_fail(e):
        body = {"success": False, "error": str(e)}
        if getattr(e, "code", None):
            body["code"] = e.code
        return jsonify(body), getattr(e, "status", 400)

    def _use_file_pick(body):
        body = body if isinstance(body, dict) else {}
        source_id = _slot_move_source(body)
        path = body.get("path") if isinstance(body.get("path"), str) else None
        upload = body.get("upload") if isinstance(body.get("upload"), str) else None
        return {"source_track_id": source_id, "path": path, "upload": upload,
                "replace": body.get("replace") is True}

    @_route("/api/library/v2/use-file/browse")
    def lib2_use_file_browse():
        """the configured folders, or one folder's subfolders and audio files"""
        refused = _use_file_admin()
        if refused:
            return refused
        from core.library2.use_my_file import UseFileError, browse
        try:
            return jsonify(browse(config_manager, request.args.get("path") or None))
        except UseFileError as e:
            return _use_file_fail(e)

    @_route("/api/library/v2/use-file/search")
    def lib2_use_file_search():
        """audio files in the configured folders whose name holds the words"""
        refused = _use_file_admin()
        if refused:
            return refused
        from core.library2.use_my_file import search_files
        return jsonify(search_files(config_manager, request.args.get("q") or ""))

    @_route("/api/library/v2/use-file/upload", methods=["POST"])
    def lib2_use_file_upload():
        """one piece of a file from the browser's computer"""
        piece = request.files.get("piece")
        if piece is None:
            return _fail("No piece in the request")
        from core.library2.own_file_upload import take_piece
        from core.library2.use_my_file import UseFileError
        form = request.form
        try:
            return jsonify(take_piece(form.get("upload"), name=form.get("name"), size=form.get("size"),
                                      offset=form.get("offset"), piece=piece))
        except UseFileError as e:
            return _use_file_fail(e)
        except OSError as e:
            logger.error("a song's file could not be saved: %s", e)
            return _fail(f"Couldn't save that file: {e.strerror or e}", 500)

    @_route("/api/library/v2/use-file/upload/<upload>", methods=["DELETE"])
    def lib2_use_file_upload_forget(upload):
        """the window closed without using the file"""
        from core.library2.own_file_upload import forget
        from core.library2.use_my_file import UseFileError
        try:
            forget(upload)
        except UseFileError as e:
            return _use_file_fail(e)
        return jsonify({"success": True})

    @_route("/api/library/v2/use-file/wishlist-target", methods=["POST"])
    def lib2_use_file_wishlist_target():
        """the catalogue track behind a wishlist row (made when it has none)"""
        body = request.get_json(silent=True) or {}
        wish = str(body.get("wishlist_track_id") or "").strip()
        if not wish:
            return _fail("wishlist_track_id required")
        from core.library2.use_my_file import UseFileError, wishlist_target
        try:
            return jsonify({"success": True,
                            "track_id": wishlist_target(get_database(), wish, _profile())})
        except UseFileError as e:
            return _use_file_fail(e)

    @_route("/api/library/v2/tracks/<int:track_id>/use-file/check", methods=["POST"])
    def lib2_use_file_check(track_id):
        """is the picked file really this song, and what linking it would do.
        changes nothing."""
        picked = _use_file_pick(request.get_json(silent=True))
        if not (picked["source_track_id"] or picked["path"] or picked["upload"]):
            return _fail("Pick a file: path, source_track_id or upload")
        from core.library2.use_my_file import UseFileError, check
        try:
            return jsonify(check(get_database(), track_id, config_manager=config_manager, **picked))
        except UseFileError as e:
            return _use_file_fail(e)
        except Exception as e:  # noqa: BLE001
            logger.error("use-file check failed for track %s: %s", track_id, e, exc_info=True)
            return _fail(str(e), 500)

    @_route("/api/library/v2/tracks/<int:track_id>/use-file", methods=["POST"])
    def lib2_use_file_link(track_id):
        """link the picked file to this track. a file the check heard as
        another recording needs use_anyway."""
        body = request.get_json(silent=True) or {}
        picked = _use_file_pick(body)
        if not (picked["source_track_id"] or picked["path"] or picked["upload"]):
            return _fail("Pick a file: path, source_track_id or upload")
        from core.library2.track_slot_move import SlotMoveError
        from core.library2.use_my_file import UseFileError, link
        try:
            return jsonify(link(get_database(), track_id, **picked,
                                use_anyway=body.get("use_anyway") is True,
                                keep_original=body.get("keep_original") is True,
                                config_manager=config_manager, profile_id=_intent_profile(),
                                import_fn=use_file_import_fn, scan_fn=media_scan_fn))
        except UseFileError as e:
            return _use_file_fail(e)
        except SlotMoveError as e:
            return _fail(str(e), e.status)
        except Exception as e:  # noqa: BLE001
            logger.error("use-file link failed for track %s: %s", track_id, e, exc_info=True)
            return _fail(str(e), 500)

    @_route("/api/library/v2/artists/<int:artist_id>/history")
    def lib2_artist_history(artist_id):
        """Merged history for this artist (Lidarr's History tab): grabs,
        imports, quarantine, catalog moves and physical deletes — not just
        raw downloads (§A6/C3, see ``core.library2.history_feed``)."""
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return _fail("limit must be an integer between 1 and 500")
        if not 1 <= limit <= 500:
            return _fail("limit must be an integer between 1 and 500")
        from core.library2.history_feed import scoped_history
        with closing(_conn()) as conn:
            artist = conn.execute(
                "SELECT name FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()
            if not artist:
                return _fail("Artist not found", 404)
            history = scoped_history(
                conn, scope="artist", entity_id=artist_id, limit=limit,
                artist_name=artist["name"],
            )
        return jsonify({"success": True, "history": history})

    @_route("/api/library/v2/tracks/<int:track_id>/history")
    def lib2_track_history(track_id):
        """Merged pipeline history for this track (§52.9): search/grab/quality/
        quarantine/import events correlated via ``acquisition_history``, plus
        catalog moves and manual overrides — not just the latest download row.
        Surfaces failed attempts that never reached a ``lib2_track_files`` row
        (see ``core.library2.history_feed``)."""
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return _fail("limit must be an integer between 1 and 500")
        if not 1 <= limit <= 500:
            return _fail("limit must be an integer between 1 and 500")
        from core.library2.history_feed import scoped_history
        with closing(_conn()) as conn:
            track = conn.execute(
                "SELECT id FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()
            if not track:
                return _fail("Track not found", 404)
            history = scoped_history(conn, scope="track", entity_id=track_id, limit=limit)
        return jsonify({"success": True, "history": history})

    # ── #2046: reviewed and locked ───────────────────────────────────────────

    def _lock_state(conn, entity_type, entity_id):
        """Everything the padlock's sheet shows for one album or artist."""
        from core.library2 import locks

        table = "lib2_albums" if entity_type == "album" else "lib2_artists"
        columns = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})")}
        wanted = [c for c in ("art_locked", "genres_locked", "canonical_locked") if c in columns]
        row = conn.execute(
            f"SELECT id{''.join(', ' + c for c in wanted)} FROM {table} WHERE id=?",
            (int(entity_id),)).fetchone()
        if row is None:
            return None
        state = locks.get_lock(conn, entity_type, entity_id) or locks.unlocked_state(
            entity_type, entity_id)
        # the single-field locks that were here before the padlock, on the same sheet
        state["field_locks"] = {
            "artwork": bool(row["art_locked"]) if "art_locked" in wanted else False,
            "genres": bool(row["genres_locked"]) if "genres_locked" in wanted else False,
            "edition": bool(row["canonical_locked"]) if "canonical_locked" in wanted else False,
        }
        state["scope_options"] = [{"scope": scope, "label": locks.SCOPE_LABELS[scope]}
                                  for scope in locks.SCOPES]
        state["skips"] = locks.skips(conn, entity_type, entity_id) if state["locked"] else []
        state["can_lock"] = _is_admin()
        if entity_type == "artist":
            state["review"] = locks.artist_review_counts(conn, entity_id)
        return state

    def _lock_changed():
        """A lock or unlock changes what the enrichment queue may offer."""
        try:
            from core.library2.worker_queue import invalidate_pending_cache
            invalidate_pending_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("enrichment queue not refreshed after a lock change: %s", exc)

    def _lock_route(entity_type, entity_id):
        from core.library2 import locks

        if request.method == "GET":
            with closing(_conn()) as conn:
                state = _lock_state(conn, entity_type, entity_id)
            if state is None:
                return _fail(f"{entity_type.title()} not found", 404)
            return jsonify({"success": True, "lock": state})
        if not _is_admin():
            return _fail("Locking needs the admin profile", 403)
        with closing(_conn()) as conn:
            try:
                if request.method == "DELETE":
                    if conn.execute(
                            f"SELECT 1 FROM lib2_{entity_type}s WHERE id=?",
                            (int(entity_id),)).fetchone() is None:
                        return _fail(f"{entity_type.title()} not found", 404)
                    locks.clear_lock(conn, entity_type, entity_id)
                else:
                    body = request.get_json(silent=True) or {}
                    scopes = body.get("scopes")
                    if scopes is not None and not isinstance(scopes, list):
                        return _fail("scopes must be a list")
                    locks.set_lock(conn, entity_type, entity_id, scopes,
                                   profile_id=_profile(),
                                   review=body.get("review") is not False)
                    if entity_type == "artist" and body.get("albums") is True:
                        # "and all current albums": the ones with files, as they
                        # stand today. a later release starts open
                        album_ids = [r[0] for r in conn.execute(
                            "SELECT al.id FROM lib2_albums al WHERE al.primary_artist_id=? "
                            "AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f "
                            "ON f.track_id=t.id WHERE t.album_id=al.id "
                            "AND COALESCE(f.file_state,'active')='active')",
                            (int(entity_id),))]
                        locks.set_many(conn, "album", album_ids, scopes, profile_id=_profile())
                conn.commit()
            except locks.LockError as exc:
                conn.rollback()
                missing = "not found" in str(exc)
                return _fail(str(exc), 404 if missing else 400)
            state = _lock_state(conn, entity_type, entity_id)
        _lock_changed()
        return jsonify({"success": True, "lock": state})

    @_route("/api/library/v2/albums/<int:album_id>/lock", methods=["GET", "PUT", "DELETE"])
    def lib2_album_lock(album_id):
        """The album's lock: read it, set it (``{"scopes": [...]}``, every
        scope when left out; ``"review": false`` changes the switches without
        counting as a new review), or remove it. Changing it is admin only."""
        return _lock_route("album", album_id)

    @_route("/api/library/v2/artists/<int:artist_id>/lock", methods=["GET", "PUT", "DELETE"])
    def lib2_artist_lock(artist_id):
        """The artist's lock. ``"albums": true`` on PUT also locks every album
        of theirs that has files today."""
        return _lock_route("artist", artist_id)

    @_route("/api/library/v2/artists/<int:artist_id>/review")
    def lib2_artist_review(artist_id):
        """Which of an artist's albums are reviewed, and the next one that is not."""
        from core.library2 import locks

        with closing(_conn()) as conn:
            if conn.execute("SELECT 1 FROM lib2_artists WHERE id=?",
                            (artist_id,)).fetchone() is None:
                return _fail("Artist not found", 404)
            rows = conn.execute(
                """SELECT al.id, lk.locked_at, lk.snapshot
                     FROM lib2_albums al
                     LEFT JOIN lib2_entity_locks lk
                            ON lk.entity_type='album' AND lk.entity_id=al.id
                    WHERE al.primary_artist_id=?
                      AND EXISTS (SELECT 1 FROM lib2_tracks t JOIN lib2_track_files f
                                   ON f.track_id=t.id WHERE t.album_id=al.id
                                     AND COALESCE(f.file_state,'active')='active')
                    ORDER BY COALESCE(al.release_date, CAST(al.year AS TEXT), ''), al.id""",
                (artist_id,)).fetchall()
            reviewed, changed, open_ids = [], [], []
            for row in rows:
                if row["locked_at"] is None:
                    open_ids.append(int(row["id"]))
                    continue
                reviewed.append(int(row["id"]))
                if row["snapshot"] and locks.album_fingerprint(conn, row["id"]) != row["snapshot"]:
                    changed.append(int(row["id"]))
        try:
            after = int(request.args.get("after") or 0)
        except (TypeError, ValueError):
            after = 0
        # the next one after the album being looked at, wrapping to the first
        following = [album_id for album_id in open_ids if album_id != after]
        if after in [int(r["id"]) for r in rows]:
            order = [int(r["id"]) for r in rows]
            later = [a for a in order[order.index(after) + 1:] if a in open_ids]
            following = later + [a for a in following if a not in later]
        return jsonify({
            "success": True, "albums": len(rows), "reviewed": len(reviewed),
            "reviewed_album_ids": reviewed, "changed_album_ids": changed,
            "next_album_id": following[0] if following else None,
        })

    @_route("/api/library/v2/locks", methods=["GET", "POST"])
    def lib2_locks():
        """GET: every locked album and artist id (for marks on cards).
        POST ``{"entity_type", "ids", "locked", "scopes"}``: lock or unlock a
        selection. Admin only."""
        from core.library2 import locks

        if request.method == "GET":
            with closing(_conn()) as conn:
                held = locks.lock_map(conn)
            return jsonify({
                "success": True,
                "albums": sorted(i for (kind, i) in held if kind == "album"),
                "artists": sorted(i for (kind, i) in held if kind == "artist"),
            })
        if not _is_admin():
            return _fail("Locking needs the admin profile", 403)
        body = request.get_json(silent=True) or {}
        entity_type = str(body.get("entity_type") or "album")
        ids = body.get("ids")
        if entity_type not in locks.ENTITY_TYPES:
            return _fail("entity_type must be album or artist")
        if not isinstance(ids, list) or not ids or len(ids) > 5000:
            return _fail("ids must be a list of 1 to 5000 ids")
        scopes = body.get("scopes")
        with closing(_conn()) as conn:
            try:
                done = locks.set_many(conn, entity_type, ids, scopes,
                                      locked=body.get("locked") is not False,
                                      profile_id=_profile())
                conn.commit()
            except locks.LockError as exc:
                conn.rollback()
                return _fail(str(exc))
        _lock_changed()
        return jsonify({"success": True, "updated": done})

    @_route("/api/library/v2/albums/<int:album_id>/history")
    def lib2_album_history(album_id):
        """Merged history for this album/EP/single (§52.9 album branch): grabs,
        imports, quarantine, catalog moves and physical deletes, scoped to just
        this release — reuses the same resolver as the artist/track scopes
        (see ``core.library2.history_feed``)."""
        try:
            limit = int(request.args.get("limit", 50))
        except (TypeError, ValueError):
            return _fail("limit must be an integer between 1 and 500")
        if not 1 <= limit <= 500:
            return _fail("limit must be an integer between 1 and 500")
        from core.library2.history_feed import scoped_history
        with closing(_conn()) as conn:
            album = conn.execute(
                "SELECT id FROM lib2_albums WHERE id=?", (album_id,)).fetchone()
            if not album:
                return _fail("Album not found", 404)
            history = scoped_history(conn, scope="album", entity_id=album_id, limit=limit)
        return jsonify({"success": True, "history": history})

    # -- upgrade scan (lib2-aware quality upgrade pass) ------------------------

    @_route("/api/library/v2/upgrade-scan", methods=["POST"])
    def lib2_upgrade_scan():
        """Queue every monitored track whose file is an upgrade candidate under
        its ``until_top`` quality profile into the wishlist using Library v2."""
        try:
            job = _job_registry.start("upgrade-scan")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        # Resolve the active profile OUTSIDE the thread (request context).
        active_profile = _intent_profile()

        def _run():
            db = get_database()
            try:
                with closing(db._get_connection()) as conn:
                    from core.library2.wishlist_mirror import upgrade_candidate_track_ids
                    # the wanted rows -- and the files -- of the library it runs for
                    track_ids = upgrade_candidate_track_ids(conn, profile_id=active_profile)
                    _job_registry.update(job_id, total=len(track_ids))
                    # _mirror_tracks_wishlist re-checks upgrade_candidate per
                    # track and only queues genuine upgrade candidates.
                    from core.library2.wishlist_mirror import (
                        mirror_projected_tracks_wishlist,
                    )
                    queued = mirror_projected_tracks_wishlist(
                        db,
                        conn,
                        track_ids,
                        profile_id=active_profile,
                    )
                    _job_registry.update(
                        job_id,
                        result={"checked": len(track_ids), "queued": queued},
                    )
            except Exception as e:  # noqa: BLE001
                logger.error("Upgrade scan failed: %s", e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-upgrade-scan", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    # -- scoped Automatic Search (deep-dive C1) ---------------------------------

    @_route("/api/library/v2/<entity>/<int:eid>/search", methods=["POST"])
    def lib2_scoped_search(entity, eid):
        """Lidarr-style scoped Automatic Search: missing tracks AND, if the
        quality profile allows it, upgrades — for exactly this artist/album/
        track, never the whole wishlist.

        Artist/album scope refreshes the wanted projection, mirrors only those
        monitored/wanted rows into Wishlist, then dispatches those ids. A
        direct track click instead builds a transient server-owned payload and
        dispatches it without a Wishlist write. Both paths converge on the one
        candidate-walk/retry/import pipeline.
        """
        table = _MONITOR_TABLES.get(entity)
        if not table:
            return _fail("Unknown entity")
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict) or body.get('mode', 'automatic') != 'automatic':
            return _fail('Invalid search mode')
        return _start_scoped_search(entity, eid)

    def _start_scoped_search(entity, eid, *, only_track_ids=None):
        """The scoped search job; ``only_track_ids`` narrows the scope's wanted
        tracks to exactly these (Enhance Quality's picks)."""
        db = get_database()
        with closing(db._get_connection()) as conn:
            if not conn.execute(f"SELECT 1 FROM {_MONITOR_TABLES[entity]} WHERE id=?",
                                (eid,)).fetchone():
                return _fail("Not found", 404)

        active_profile = _intent_profile()
        try:
            # one search per entity AND library: Kim's is not the house's (#1199)
            job = _job_registry.start(f"search:{entity}:{eid}"
                                      + (f":{active_profile}" if active_profile != 1 else ""))
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        def _run():
            db = get_database()
            conn = db._get_connection()
            try:
                from core.library2.wanted import (
                    entity_track_ids,
                    recompute_wanted_for_entity,
                    track_wanted_states,
                )
                recompute_wanted_for_entity(conn, entity, eid, profile_id=active_profile)
                conn.commit()
                track_ids = [t for t in entity_track_ids(conn, entity, eid)
                             if only_track_ids is None or t in only_track_ids]
                _job_registry.update(job_id, total=len(track_ids))

                from core.library2.wishlist_mirror import (
                    mirror_projected_tracks_wishlist,
                    track_direct_download_payload,
                    track_wishlist_payload,
                )
                direct_track_search = entity in ("track", "tracks")
                if direct_track_search:
                    # One-shot intent: never mutate persistent monitoring or
                    # Wishlist state just to feed the shared worker.
                    queued = 0
                else:
                    queued = mirror_projected_tracks_wishlist(
                        db, conn, track_ids, profile_id=active_profile,
                        user_initiated=False,
                    )

                states = track_wanted_states(conn, track_ids, profile_id=active_profile) \
                    if track_ids and not direct_track_search else {}
                search_ids: List[str] = []
                direct_payloads: List[Dict[str, Any]] = []
                # tracks a whole-album profile keeps off the per-track path:
                # their album is upgraded as one release instead
                whole_albums: set = set()

                def _whole_album(payload):
                    info = (payload or {}).get("_source_info") or {}
                    if info.get("quality_evaluation") == "album_upgrade" and info.get("lib2_album_id"):
                        whole_albums.add(int(info["lib2_album_id"]))

                for track_id in track_ids:
                    if direct_track_search:
                        direct_payload = track_direct_download_payload(conn, track_id)
                        if direct_payload:
                            direct_payloads.append(direct_payload)
                        else:
                            _whole_album(track_wishlist_payload(conn, track_id))
                        continue
                    if not states.get(track_id):
                        continue
                    payload = track_wishlist_payload(conn, track_id)
                    if payload and payload.get("_should_queue"):
                        search_ids.append(payload["id"])
                    else:
                        _whole_album(payload)

                batch_id = None
                dispatch_error = None
                dispatch_count = len(direct_payloads) if direct_track_search else len(search_ids)
                dispatcher = (
                    scoped_track_search_dispatcher
                    if direct_track_search
                    else scoped_wishlist_search_dispatcher
                )
                dispatch_input = direct_payloads if direct_track_search else search_ids
                # Payload construction can mint stable provider-less IDs. The
                # pipeline reads them through its own connection and may write
                # queue state, so publish them and release SQLite's writer first.
                conn.commit()
                if dispatch_input and dispatcher:
                    batch_payload = dispatcher(dispatch_input, active_profile) or {}
                    if batch_payload.get("success"):
                        batch_id = batch_payload.get("batch_id")
                    else:
                        dispatch_error = batch_payload.get("error") or "Search dispatch failed"
                        logger.error(
                            "Scoped search (%s %s): dispatcher accepted %d wishlist id(s) "
                            "but the download dispatch failed: %s",
                            entity, eid, dispatch_count, dispatch_error,
                        )

                album_upgrades = 0
                if whole_albums:
                    from core.library2.album_upgrade import queue_album_upgrades
                    album_upgrades = queue_album_upgrades(
                        db, sorted(whole_albums), profile_id=active_profile)

                result = {
                    "checked": len(track_ids),
                    "queued": queued,
                    "searching": dispatch_count,
                    "batch_id": batch_id,
                    "dispatch_error": dispatch_error,
                }
                if album_upgrades:
                    result["album_upgrades"] = album_upgrades
                _job_registry.update(job_id, result=result)
            except Exception as e:  # noqa: BLE001
                logger.error("Scoped search failed (%s %s): %s", entity, eid, e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                conn.close()
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-scoped-search", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/<entity>/<int:eid>/enhance", methods=["GET", "POST"])
    def lib2_enhance_quality(entity, eid):
        """Enhance Quality (#1062 review, point 2): the files of this artist/
        album its quality profile would still upgrade, monitored or not.

        POSTed ``track_ids`` are monitored for upgrade, as a monitor click
        would, and searched right away by the scoped Automatic Search -- the
        one upgrade path, nothing beside it.
        """
        if entity not in ("artists", "albums"):
            return _fail("Unknown entity")
        from core.library2.enhance import enhance_candidates, target_quality_profile
        profile = _intent_profile()
        body = (request.get_json(silent=True) or {}) if request.method == "POST" else {}
        if not isinstance(body, dict):
            return _fail("JSON body must be an object")
        raw_target = (request.args.get("quality_profile_id") if request.method == "GET"
                      else body.get("quality_profile_id"))
        db = get_database()
        with closing(db._get_connection()) as conn:
            try:
                target = target_quality_profile(conn, raw_target)
            except LookupError:
                return _fail("Quality profile not found", 404)
            except ValueError as exc:
                return _fail(str(exc))
            # "upgrade to" pins the picks to that profile: a catalogue column
            # every library shares, so it is the admin's to set
            if target is not None and request.method == "POST" and not _is_admin():
                return _fail("Choosing another quality profile requires the admin profile", 403)
            candidates = enhance_candidates(conn, entity, eid, profile_id=profile, target=target)
            if request.method == "GET":
                return jsonify({"success": True, "tracks": candidates})
            requested = body.get("track_ids")
            if not isinstance(requested, list) or any(type(t) is not int for t in requested):
                return _fail("track_ids must be a list of track ids")
            picked = sorted({c["track_id"] for c in candidates} & set(requested))
            if not picked:
                return _fail("None of these tracks has an upgrade to look for")
            from core.library2.mirror_outbox import drain, enqueue_projected_tracks
            from core.library2.monitor_rules import PROVENANCE_USER, record_rules
            from core.library2.wanted import recompute_wanted
            if target is not None:
                # the Wishlist keeps aiming for the chosen quality after this
                # search, the way 3.6.1's picked tier did for its run
                from core.library2.profile_lookup import (
                    assign_quality_profile, effective_quality_profile)
                for track_id in picked:
                    if effective_quality_profile(conn, "tracks", track_id)["id"] != target["id"]:
                        assign_quality_profile(conn, "tracks", track_id, int(target["id"]))
            if _shared_intent():
                conn.execute("UPDATE lib2_tracks SET monitored=1"
                             " WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(picked),))
            record_rules(conn, "track", picked, True, PROVENANCE_USER, profile_id=profile)
            recompute_wanted(conn, profile_id=profile, track_ids=picked)
            # a pick is the user asking for exactly these: it lifts a Wishlist
            # ignore entry, as a monitor click does
            outbox = enqueue_projected_tracks(conn, picked, profile_id=profile, user_initiated=True)
            conn.commit()
        if outbox:
            drain(db, ids=outbox)
        return _start_scoped_search(entity, eid, only_track_ids=set(picked))

    # -- §73/I6: live queue status for track/album rows -------------------------

    @_route("/api/library/v2/<entity>/<int:eid>/queue-status")
    def lib2_queue_status(entity, eid):
        """Read-only live download-queue status for this scope's tracks.

        ``{"tracks": {track_id: {"status", "progress_pct"}}, "albums":
        {album_id: {"active", <bucket counts>, "progress_pct"}}}`` sourced
        from the in-flight ``download_tasks``/``matched_downloads_context``
        state (docs §73) — terminal/idle tracks are simply absent, there is
        no persisted "last outcome" here.
        """
        table = _MONITOR_TABLES.get(entity)
        if not table:
            return _fail("Unknown entity")
        db = get_database()
        with closing(db._get_connection()) as conn:
            if not conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (eid,)).fetchone():
                return _fail("Not found", 404)
            from core.library2.wanted import entity_track_ids
            track_ids = entity_track_ids(conn, entity, eid)

        if make_context_key is None or get_cached_transfer_data is None or not track_ids:
            return jsonify({"tracks": {}, "albums": {}})

        from core.library2.queue_status import get_queue_status
        status = get_queue_status(
            track_ids,
            make_context_key=make_context_key,
            get_cached_transfer_data=get_cached_transfer_data,
        )
        return jsonify({
            "tracks": {str(k): v for k, v in status["tracks"].items()},
            "albums": {str(k): v for k, v in status["albums"].items()},
        })

    # -- Phase C: tag preview / re-tag -----------------------------------------

    @_route("/api/library/v2/<entity>/<int:eid>/tag-preview")
    def lib2_tag_preview(entity, eid):
        """Diff of file tags vs lib2 metadata for an album's or artist's tracks."""
        if entity not in ("artists", "albums"):
            return _fail("Unsupported entity")
        from core.library2 import retag, server_tag_sync
        try:
            options = retag.retag_options(request.args)
        except ValueError as exc:
            return _fail(str(exc))
        db = get_database()
        with closing(db._get_connection()) as conn:
            exists = conn.execute(
                f"SELECT 1 FROM lib2_{entity} WHERE id=?", (eid,)).fetchone()
            if not exists:
                return _fail("Not found", 404)
            track_ids = (retag.album_track_ids(conn, eid) if entity == "albums"
                         else retag.artist_track_ids(conn, eid))
            truncated = len(track_ids) > retag.MAX_TRACKS
        refresh_result = None
        if options['depth'] == 'full':
            refresh_result = retag.refresh_metadata(db, track_ids[:retag.MAX_TRACKS], config_manager=config_manager,
                                                   source=options['source'])
        with closing(db._get_connection()) as conn:
            contexts = retag.track_contexts(conn, track_ids[:retag.MAX_TRACKS],
                                            lyrics=options['lyrics'] == 'fetch')
        from core.repair_jobs.base import hand_tagged_path_keys
        preview = retag.tag_preview(contexts, options=options, hand_tagged_keys=hand_tagged_path_keys(db))
        return jsonify({
            "success": True,
            "tracks": preview,
            "refresh": refresh_result,
            "changed_count": sum(1 for p in preview if p.get("has_changes")),
            "truncated": truncated,
            # G15-5: Write Tags offers "Sync to Plex/Jellyfin" from this
            "server_type": server_tag_sync.active_server_type(),
        })

    # -- #2070: the other direction, the Library takes what the files say -----

    def _tags_to_library_ids(entity, eid):
        from core.library2 import retag
        db = get_database()
        with closing(db._get_connection()) as conn:
            table = {"artists": "lib2_artists", "albums": "lib2_albums", "tracks": "lib2_tracks"}[entity]
            if not conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (eid,)).fetchone():
                return db, None
            if entity == "tracks":
                return db, [int(eid)]
            return db, (retag.album_track_ids(conn, eid) if entity == "albums"
                        else retag.artist_track_ids(conn, eid))

    @_route("/api/library/v2/<entity>/<int:eid>/use-file-tags")
    def lib2_use_file_tags_preview(entity, eid):
        """What using the files' own tags would change for a track, an album
        or an artist: fields, album renames and moves. Changes nothing."""
        if entity not in ("artists", "albums", "tracks"):
            return _fail("Unsupported entity")
        from core.library2 import tags_to_library
        db, track_ids = _tags_to_library_ids(entity, eid)
        if track_ids is None:
            return _fail("Not found", 404)
        return jsonify({"success": True, **tags_to_library.plan(db, track_ids)})

    @_route("/api/library/v2/<entity>/<int:eid>/use-file-tags", methods=["POST"])
    def lib2_use_file_tags_apply(entity, eid):
        """Save what the files say as manual edits, and move the tracks whose
        tag names another album. The plan is worked out again here."""
        if entity not in ("artists", "albums", "tracks"):
            return _fail("Unsupported entity")
        from core.library2 import tags_to_library
        db, track_ids = _tags_to_library_ids(entity, eid)
        if track_ids is None:
            return _fail("Not found", 404)
        result = tags_to_library.apply(db, track_ids, profile_id=_profile())
        return jsonify({"success": True, **result})

    @_route("/api/library/v2/<entity>/<int:eid>/use-file-tags", methods=["DELETE"])
    def lib2_use_file_tags_release(entity, eid):
        """Let go of the values this track, album or artist took from file
        tags (#2084). They go back to what the metadata sources say and are
        free for enrichment and repairs again. Hand edits and files stay."""
        if entity not in ("artists", "albums", "tracks"):
            return _fail("Unsupported entity")
        from core.library2 import tags_to_library
        from core.library2.metadata_overrides import MetadataOverrideError
        db, track_ids = _tags_to_library_ids(entity, eid)
        if track_ids is None:
            return _fail("Not found", 404)
        try:
            return jsonify({"success": True,
                            **tags_to_library.release(db, track_ids, profile_id=_profile())})
        except MetadataOverrideError as exc:
            return _fail(str(exc), exc.status)

    @_route("/api/library/v2/use-file-tags", methods=["GET", "DELETE"])
    def lib2_use_file_tags_library():
        """The whole Library's values taken from file tags: how many (GET),
        or let go of every one of them (DELETE)."""
        from core.library2 import tags_to_library
        from core.library2.metadata_overrides import MetadataOverrideError
        db = get_database()
        if request.method == "GET":
            with closing(db._get_connection()) as conn:
                return jsonify({"success": True, "held": tags_to_library.held_values(conn)})
        try:
            return jsonify({"success": True,
                            **tags_to_library.release(db, None, profile_id=_profile())})
        except MetadataOverrideError as exc:
            return _fail(str(exc), exc.status)

    @_route("/api/library/v2/tags/write", methods=["POST"])
    def lib2_write_tags():
        """Write lib2 metadata into the given tracks' file tags (background job).

        Body: ``{"track_ids": [...], "embed_cover": true, "sync_to_server": false}``. Poll
        ``/api/library/v2/jobs/status`` for progress/result.
        """
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return _fail("JSON body must be an object")
        raw_track_ids = body.get("track_ids")
        if not isinstance(raw_track_ids, list) or any(
            isinstance(track_id, bool)
            or not isinstance(track_id, int)
            or track_id <= 0
            for track_id in raw_track_ids
        ):
            return _fail("track_ids must be an array of positive integers")
        from core.library2 import retag
        if not raw_track_ids or len(raw_track_ids) > retag.MAX_TRACKS:
            return _fail(f"track_ids must contain between 1 and {retag.MAX_TRACKS} IDs")
        try:
            options = retag.retag_options(body) if any(key in body for key in
                ('depth', 'mode', 'cover_art', 'lyrics', 'source', 'fields')) else None
        except ValueError as exc:
            return _fail(str(exc))
        track_ids = list(dict.fromkeys(raw_track_ids))
        embed_cover = bool(body.get("embed_cover", True))
        sync_to_server = body.get("sync_to_server") is True
        # Fields a person set by hand win by default. `overwrite_manual` is how
        # the user hands one back to the catalogue: `true` for the bulk "apply
        # everything" choice, or [[track_id, field], ...] for the per-field
        # decision the preview offers. Anything else is ignored rather than
        # guessed at — releasing a field the user did not release is the one
        # mistake this endpoint must not make.
        raw_release = body.get("overwrite_manual")
        if raw_release is True:
            overwrite_manual = True
        elif isinstance(raw_release, list):
            overwrite_manual = [
                (pair[0], str(pair[1])) for pair in raw_release
                if isinstance(pair, (list, tuple)) and len(pair) == 2
            ]
        else:
            overwrite_manual = None
        try:
            job = _job_registry.start("retag", total=len(track_ids))
        except JobAlreadyRunning as exc:
            # A11: the most common collision here is our own short-lived
            # background retag from a just-saved album cover (lib2_album_art
            # _apply also starts a "retag" job) — not a genuine conflicting
            # request. Wait briefly for it to finish and retry once instead
            # of surfacing a confusing "already running" error for something
            # the user didn't consciously start. A still-running unrelated
            # job (e.g. a large artist-wide write) falls through to the
            # existing 409 unchanged.
            def _conflict_response(err, job_id_):
                return jsonify({
                    "success": False,
                    "error": str(err),
                    "job_id": job_id_,
                }), 409

            blocking_job_id = exc.state["job_id"]
            deadline = time.monotonic() + _RETAG_CONFLICT_WAIT_SECONDS
            blocking = _job_registry.get(blocking_job_id)
            while blocking is not None and blocking.get("running") and time.monotonic() < deadline:
                time.sleep(_RETAG_CONFLICT_POLL_SECONDS)
                blocking = _job_registry.get(blocking_job_id)
            if blocking is not None and blocking.get("running"):
                return _conflict_response(exc, blocking_job_id)
            try:
                job = _job_registry.start("retag", total=len(track_ids))
            except JobAlreadyRunning as exc2:
                return _conflict_response(exc2, exc2.state["job_id"])
        job_id = job["job_id"]

        def _run():
            db = get_database()
            try:
                def _progress(stage, current, total):
                    _job_registry.update(job_id, current=current, total=total,
                                         waiting=None if stage == "retag" else stage)
                stats = retag.write_tags(db, track_ids,
                                         embed_cover=embed_cover,
                                         overwrite_manual=overwrite_manual,
                                         protect_hand_tagged=True,
                                         options=options,
                                         progress=_progress)
                if sync_to_server:
                    # G15-5: 3.6.1's "Sync to Plex/Jellyfin"; every track
                    # that didn't fail (an already-correct file can still be
                    # stale on the server)
                    from core.library2.server_tag_sync import sync_tracks_to_server
                    failed = {e.get("track_id") for e in stats.get("errors") or []}
                    stats["server_sync"] = sync_tracks_to_server(
                        db, [t for t in track_ids if t not in failed])
                _job_registry.update(job_id, result=stats)
            except Exception as e:  # noqa: BLE001
                logger.error("Library retag failed: %s", e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-retag", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/tracks/<int:eid>/fill-tag-gaps", methods=["POST"])
    def lib2_fill_tag_gaps(eid):
        """iss27-02: the Tags-Match "N tag gaps" click. Unlike plain
        ``/tags/write`` (which only ever pushes whatever the catalogue
        already has — a no-op for a field the catalogue never had, T-03),
        this first re-queries providers for the track's album so a
        genuinely-missing field (cover/genre/year/album title/album artist —
        the common case for a never-enriched native artist) has a chance to
        get filled, THEN writes the track's tags. Best-effort, source-
        priority walk; a provider with nothing new is not an error.
        """
        with closing(_conn()) as conn:
            row = conn.execute(
                "SELECT id, album_id FROM lib2_tracks WHERE id=?", (eid,),
            ).fetchone()
            if not row:
                return _fail("Track not found", 404)
            album_id = row["album_id"]

        try:
            job = _job_registry.start("retag", total=1)
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]

        def _linked_actionable():
            from core.library2.status import _coerce_tags
            from core.library2.validation import linked_findings
            from core.library2.track_files import writable_file_rows
            with closing(_conn()) as conn:
                files = [dict(conn.execute('SELECT * FROM lib2_track_files WHERE id=?', (f['id'],)).fetchone())
                         for f in writable_file_rows(conn, eid)]
                findings = {f['id']: f for file in files for f in linked_findings(conn, file)}
            safe_types = {'library_retag', 'track_number_mismatch', 'missing_cover_art', 'missing_lyrics', 'missing_replaygain', 'metadata_gap'}
            # A tag 'not_required' is absent from file AND catalogue: exactly
            # what the provider re-query is for (artwork's means a setting).
            missing = any(state == 'missing' or (state == 'not_required' and key not in ('cover', 'artwork_sidecar'))
                          for file in files
                          for key, state in ((_coerce_tags(file.get('tags_json')).get('_validation') or {}).get('checks') or {}).items())
            return [f for f in findings.values() if f['finding_type'] in safe_types], missing

        def _enrich_album():
            if not album_id:
                return None
            from core.library2.catalogue_refresh import fill_album_metadata_gaps
            from core.library2.paths import resolve_lib2_path
            from core.library2.track_files import writable_file_rows
            from core.repair_jobs.base import hand_tagged_path_keys, is_hand_tagged_path

            keys = hand_tagged_path_keys(get_database())
            with closing(_conn()) as enrich_conn:
                # A hand-tagged file is the native metadata lock, including
                # when its stored path needs mapping to this host's path.
                files = writable_file_rows(enrich_conn, eid)
                if any(is_hand_tagged_path(file["path"], keys)
                       or is_hand_tagged_path(resolve_lib2_path(file["path"], config_manager), keys)
                       for file in files):
                    return None
                try:
                    enriched_from = fill_album_metadata_gaps(enrich_conn, album_id)
                    enrich_conn.commit()
                    return enriched_from
                except Exception as exc:  # noqa: BLE001
                    enrich_conn.rollback()
                    logger.debug("fill-tag-gaps: album %s refresh failed: %s", album_id, exc)
                    return None

        def _run():
            try:
                actionable, missing = _linked_actionable()
                worker = repair_worker_getter() if actionable and repair_worker_getter else None
                if actionable and repair_worker_getter and worker is None:
                    raise RuntimeError('Repair worker unavailable')
                # Missing fields need a provider re-query before any write or fix.
                enriched_from = _enrich_album() if missing or not worker else None
                if worker:
                    results = [worker.fix_finding(f['id']) for f in actionable]
                    failed = [r.get('error', 'Repair incomplete') for r in results if not r.get('success')]
                    _job_registry.update(job_id, error='; '.join(failed) or None, result={
                        'written': len(results) - len(failed), 'remaining': len(failed), 'enriched_from': enriched_from})
                    return
                from core.library2 import retag
                stats = retag.write_tags(get_database(), [eid], embed_cover=True)
                stats["enriched_from"] = enriched_from
                _job_registry.update(job_id, result=stats)
            except Exception as e:  # noqa: BLE001
                logger.error("Library fill-tag-gaps failed: %s", e, exc_info=True)
                _job_registry.update(job_id, error=str(e))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(target=carrying_scope(_run), name="lib2-fill-tag-gaps", daemon=True).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    # -- refresh & scan (re-read tags into DB + bust artwork cache) -----------

    @_route("/api/library/v2/<entity>/<int:eid>/refresh", methods=["POST"])
    def lib2_refresh(entity, eid):
        if entity not in ("artists", "albums"):
            return _fail("Unsupported entity")
        db = get_database()
        with closing(db._get_connection()) as conn:
            # The entity must exist — an unknown id must be a 404, not a scan
            # whose empty scope silently widens to the whole library.
            table = "lib2_albums" if entity == "albums" else "lib2_artists"
            exists = conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (eid,)).fetchone()
            if not exists:
                return _fail(f"{entity[:-1].capitalize()} {eid} not found", 404)
            # Capture the exact scope before handing the filesystem work to
            # the observable background job.
            if entity == "albums":
                album_ids = [eid]
                artist_ids = []
            else:
                from core.library2.artist_aliases import (
                    artist_album_scope_ids,
                    resolve_alias_group,
                )
                album_ids = artist_album_scope_ids(conn, eid)
                artist_ids = resolve_alias_group(conn, eid)

        try:
            job = _job_registry.start(f"refresh:{entity}:{eid}")
        except JobAlreadyRunning as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "job_id": exc.state["job_id"],
            }), 409
        job_id = job["job_id"]
        intent_profile = _intent_profile()

        def _run():
            try:
                # Per-file probe errors stay tolerant inside rescan_files; a
                # top-level scope/database failure terminates this observable
                # job with an error instead of being reported as success.
                from core.library2.scan import rescan_files

                def _progress(_stage, current, total):
                    _job_registry.update(job_id, current=current, total=total)

                # manual=True: a person pressed the button. That turns an
                # unambiguous stale index path into a repair instead of a
                # report, and confirms a credible miss on this pass instead of
                # asking them to press again (core/library2/scan.py).
                presence_changed: List[int] = []
                scan_stats = rescan_files(
                    db, album_ids=album_ids, progress=_progress, manual=True,
                    on_presence_change=presence_changed.extend,
                )
                from core.library2.scan import _file_rows_in_scope
                from core.library2.status import _coerce_tags
                with closing(db._get_connection()) as conn:
                    scoped_ids = [r['id'] for r in _file_rows_in_scope(conn, album_ids=album_ids)]
                    states = []
                    for start in range(0, len(scoped_ids), 500):
                        ids = scoped_ids[start:start + 500]
                        states.extend((_coerce_tags(r[0]).get('_validation') or {}).get('status', 'unknown') for r in conn.execute(
                            f"SELECT tags_json FROM lib2_track_files WHERE id IN ({','.join('?' for _ in ids)})", ids))
                    scan_stats.update(metadata_issues=states.count('issues'), metadata_unknown=states.count('unknown'))
                    # a row a moved file left behind at its own position (#2094)
                    from core.library2.dedup_repair import fold_leftover_rows
                    folded = fold_leftover_rows(conn, album_ids)["leftover_tracks_folded"]
                    if folded:
                        conn.commit()
                        scan_stats["leftover_tracks_folded"] = folded
                    # albums of one name merged into one row (weezer's three
                    # "weezer"s) split back out, now the tags were just read
                    # (#2110). before the renumbering: three track 1s of
                    # three albums are not a numbering problem
                    from core.library2.release_split import split_same_named_releases
                    split = split_same_named_releases(conn, album_ids)
                    if split["albums_made"]:
                        conn.commit()
                        scan_stats["same_named_albums_split"] = split["albums_made"]
                        try:  # a provider listing a split album took over
                            from core.library2.mirror_outbox import drain
                            drain(db)
                        except Exception as drain_err:  # noqa: BLE001
                            logger.debug("post-split outbox drain failed: %s", drain_err)
                    # a song on another song's number goes to the one its
                    # file says, now the tags were just read (wolf39us)
                    from core.library2.track_numbers import heal_colliding_numbers
                    renumbered = heal_colliding_numbers(conn, album_ids)
                    if renumbered:
                        conn.commit()
                        scan_stats["tracks_renumbered"] = renumbered
                # A scan is the moment we learn a file is gone or back, and
                # acquisition is the consumer of exactly that. Handing it over
                # here — scoped to the tracks that actually changed — is what
                # makes a missing track wanted NOW instead of whenever the
                # hourly Monitoring List Reconcile next happens to look.
                if presence_changed:
                    from core.library2.monitor_sync import (
                        sync_scanned_tracks_wishlist,
                    )
                    sync_stats = sync_scanned_tracks_wishlist(
                        db, presence_changed, profile_id=intent_profile,
                    )
                    scan_stats["acquisition_tracks"] = sync_stats["tracks"]
                    scan_stats["acquisition_mirrored"] = sync_stats["mirrored"]
                _refresh_cached_artwork(db, album_ids, artist_ids)
                _job_registry.update(
                    job_id,
                    current=int(scan_stats.get("scanned", 0))
                    + int(scan_stats.get("missing", 0)),
                    result={"refreshed_albums": len(album_ids), **scan_stats},
                )
            except Exception as exc:  # noqa: BLE001
                logger.error(
                    "Library refresh failed (%s %s): %s",
                    entity, eid, exc, exc_info=True,
                )
                _job_registry.update(job_id, error=str(exc))
            finally:
                _job_registry.finish(job_id)

        threading.Thread(
            target=carrying_scope(_run),
            name=f"lib2-refresh-{entity}-{eid}",
            daemon=True,
        ).start()
        return jsonify({"success": True, "started": True, "job_id": job_id})

    @_route("/api/library/v2/<entity>/<int:eid>/enrich", methods=["POST"])
    def lib2_enrich(entity, eid):
        """Re-query ONE metadata provider for one entity (docs §44).

        P3 resolves and persists directly on the native row. If a requested
        provider facade falls back to another provider, the actual provider
        namespace is returned and stored with its own ID.
        """
        if entity not in ("artists", "albums", "tracks"):
            return _fail("Unsupported entity")
        data = request.get_json(silent=True) or {}
        service = data.get("service")
        if not service:
            return _fail("service is required")

        singular = entity[:-1]
        from core.library2.match_status import SERVICES
        valid_services = {s for s, _label, cols in SERVICES if singular in cols}
        if service not in valid_services:
            return _fail(f"{service} does not support {singular} enrichment")

        conn = _conn()
        try:
            from core.library2.native_enrich import enrich_native_entity_for_service
            result = enrich_native_entity_for_service(
                conn, singular, eid, str(service),
            )
            conn.commit()
        except LookupError as exc:
            conn.rollback()
            return _fail(str(exc), 404)
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            logger.debug("native enrich failed (%s %s): %s", entity, eid, exc)
            return _fail(str(exc), 500)
        finally:
            conn.close()
        return jsonify({
            **result,
            "message": (
                f"Resolved via {result.get('source')}"
                if result.get("success")
                else "No matching provider entity found"
            ),
            "resynced": bool(result.get("success")),
        })

    # -- importer -------------------------------------------------------------

    @_route("/api/library/v2/import", methods=["POST"])
    def lib2_import():
        payload = (request.get_json(silent=True) or {}) if request.is_json else {}
        reset = bool(payload.get("reset"))
        force = bool(payload.get("force"))

        with _import_lock:
            if _import_state["running"]:
                return _fail("Import already running", 409)
            if _artwork_cache_snapshot()["running"]:
                return _fail("Artwork caching is still running; retry when it finishes", 409)
            # review 4 R4-D-4: the convergence after an import folds and
            # merges the rows a second import would be writing
            if any(t.name == "lib2-converge" and t.is_alive() for t in threading.enumerate()):
                return _fail("The last import is still settling; retry when it finishes", 409)
            # Ordered AFTER the in-progress checks on purpose: "a run is
            # already happening" is the more specific answer, and the existing
            # contract tests read it back.
            #
            # The Import tile posts this with no confirmation, and a completed
            # migration has nothing left to add: the legacy catalogue is a
            # frozen snapshot (nothing has written it since the cutover), so a
            # re-run only re-applies it over rows lib2 has healed since. The
            # automatic bootstrap already declines exactly this case —
            # `run_bootstrap_if_needed` returns `{"skipped": "already_done"}`
            # while the status is done and the source watermark is unchanged —
            # but this endpoint calls `try_claim` directly and so claimed
            # straight past it. `reset` (an explicit rebuild, which wipes the
            # tables first) and `force` still run.
            #
            # `_lib2_has_catalogue_rows` is the third condition, and it is the
            # one that keeps a first upgrader out of a dead end: the state row
            # is a CLAIM about lib2, not lib2 itself. The two can disagree —
            # the documented DB-reset procedure wipes the catalogue tables and
            # leaves `lib2_bootstrap_state` standing, a finalize killed partway
            # can mark done over a half-empty catalogue, and iss29-A01 is
            # exactly the "marked done, imported nothing" shape. In all three
            # the user sees an empty library, presses the one button the empty
            # state offers, and would be told forever to send a flag that tile
            # cannot send. An empty catalogue has nothing stale to protect, so
            # it is never the case this guard is for.
            # #2062: an install created since the cutover has no older library
            # at all. The Library page's empty state used to offer this import
            # anyway, the importer failed on the missing tables, and the failed
            # row made the page say the upgrade had failed and everything was
            # paused. Nothing to read is an answer, not an error: say so, and
            # leave the persisted state alone (correcting it if an earlier
            # build already wrote the failure).
            if not lib2_bootstrap.legacy_source_present(get_database()):
                lib2_bootstrap.settle_failed_without_source(get_database())
                return jsonify({
                    "success": False,
                    "code": "nothing_to_import",
                    "error": ("This install has no older SoulSync library to "
                              "import. Add music from Search, or bring in files "
                              "you already have from the Import page."),
                }), 409
            if not (reset or force):
                database = get_database()
                state = lib2_bootstrap.get_state(database)
                if (state.get("status") == "done"
                        and lib2_bootstrap.same_source(
                            state.get("source_watermark"),
                            lib2_bootstrap.source_watermark(database))
                        and _lib2_has_catalogue_rows(database)):
                    return jsonify({
                        "success": False,
                        # Machine-readable so the Import tile can offer the
                        # force it names, instead of matching on prose.
                        "code": "already_completed",
                        "error": ("Library import already completed and the "
                                  "legacy catalogue has not changed since. "
                                  "Re-running risks re-applying stale data — "
                                  "send force to run it anyway."),
                    }), 409
            # Shares the persisted claim with the automatic first-run bootstrap
            # (core/library2/bootstrap.py) so a manual click can never run
            # import_legacy_library() concurrently with the background autostart.
            bootstrap_owner = lib2_bootstrap.try_claim(get_database())
            if not bootstrap_owner:
                return _fail("Library import already running in the background", 409)
            _reset_artwork_cache_state()
            _import_state.update(running=True, stage="starting", current=0, total=0,
                                 stats=None, error=None, finished_at=None)

        # Resolve the active profile OUTSIDE the thread (request context).
        active_profile = _profile()

        def _run():
            from core.library2.importer import import_legacy_library
            import time as _t

            def _progress(stage, current, total, *, connection=None,
                          rowid=None, run_id=None):
                _import_state.update(stage=stage, current=current, total=total)
                lib2_bootstrap.heartbeat(
                    get_database(), bootstrap_owner,
                    stage=stage, current=current, total=total,
                    connection=connection, rowid=rowid, run_id=run_id,
                )

            _progress.lib2_connection_aware = True
            # A manual import records the same checkpoints as the automatic one:
            # if this click dies halfway, the background bootstrap continues it
            # instead of starting the whole migration again.
            _progress.lib2_resume_aware = True

            # L2-009: the heartbeat above only beats when a stage reports, and
            # the post-import stages report every 20 albums / 50 files by design.
            # A slow or wedged NAS makes those gaps outlast the 600s stale window,
            # and a second process then takes the lease while this run is still
            # writing. Hold it for the lifetime of the run instead, exactly as
            # the automatic bootstrap does.
            keepalive = lib2_bootstrap.ClaimKeepalive(
                get_database(), bootstrap_owner,
                lib2_bootstrap.KEEPALIVE_INTERVAL_SECONDS).start()
            try:
                stats = import_legacy_library(get_database(), reset=reset, progress=_progress,
                                              profile_id=active_profile)
                from core.maintenance.dedupe_source_ids import repair_imported_state
                repair_imported_state(get_database())
                _import_state.update(stats=stats, stage="tracklists", current=0, total=0)

                # Shared with the automatic migration so the two cannot drift.
                from core.library2.post_import import run_post_import_precache
                run_post_import_precache(get_database(), config_manager,
                                         progress=_progress)

                # Stop beating before settling the claim so no beat can land
                # after it.
                keepalive.stop()
                # A lost lease is a hard failure, not a footnote: something else
                # owns the persisted run, so reporting "done" and starting
                # artwork here would put two finalizers on the same library.
                if not lib2_bootstrap.mark_done(
                    get_database(), bootstrap_owner,
                    watermark=lib2_bootstrap.source_watermark(get_database()),
                ):
                    raise RuntimeError(
                        "Library import lease was lost before completion — "
                        "another process owns this run")

                # Artwork is optional presentation data: rows, monitoring,
                # tracklists, tag facts and §63 dedup/namespace repairs are all
                # committed already.  Mark the import complete and let artwork
                # continue independently so the UI can browse immediately.
                _import_state.update(stage="done", current=0, total=0)
                _start_artwork_cache(get_database, config_manager)
                # P2C-8: the whole-library convergence the import no longer
                # runs inside its own transaction, on the rebuilt rows now
                # rather than at the next start (startup's own pass)
                def _converge():
                    try:
                        lib2_bootstrap.run_deferred_backfills(get_database())
                    except Exception as conv_err:  # noqa: BLE001 - retries next start
                        logger.warning("Library convergence after import failed: %s", conv_err)
                # no carrying_scope here: this is the whole library's pass, and
                # parts of it run once per import. under the caller's own library
                # it would skip the rest and still be marked done
                threading.Thread(target=_converge, name="lib2-converge", daemon=True).start()
            except Exception as e:  # noqa: BLE001
                logger.error("Library import failed: %s", e, exc_info=True)
                _import_state.update(error=str(e), stage="failed")
                try:
                    lib2_bootstrap.mark_failed(get_database(), bootstrap_owner, str(e))
                except Exception as mark_err:  # noqa: BLE001
                    logger.debug("lib2 bootstrap mark_failed skipped: %s", mark_err)
            finally:
                keepalive.stop()
                _import_state.update(running=False, finished_at=_t.time())

        threading.Thread(target=carrying_scope(_run), name="lib2-import", daemon=True).start()
        return jsonify({"success": True, "started": True})

    # Tables that survive a reset. Everything else named lib2_* is catalogue
    # state the migration rebuilds, and is discovered from the schema rather
    # than listed here so a table added later cannot be silently missed.
    _RESET_KEEP_TABLES = {
        # A single-row control record: re-armed below, never deleted.
        "lib2_bootstrap_state",
        # Column layouts and provider visibility — the user's, not the library's.
        "lib2_ui_preferences",
        "lib2_upgrade_repairs",
        # An audit of decisions the user made about FILES, which outlives any
        # rebuild of the rows those files hang off (same contract as the
        # importer's own reset).
        "lib2_manual_skips",
        # Append-only by design, enforced by a trigger. Their rows point at
        # entity ids, and lib2 ids are AUTOINCREMENT, so a rebuilt catalogue
        # never reuses an id an old history row refers to — the audit stays
        # truthful instead of being reattributed to a different entity.
        "lib2_entity_history",
        "lib2_external_id_history",
        "lib2_field_history",
    }

    @_route("/api/library/v2/reset", methods=["POST"])
    def lib2_reset():
        """Empty the catalogue and re-arm the automatic migration.

        This exists to make an upgrade testable: it puts an installation back
        into the state a user is in right after updating — lib2 empty, nothing
        migrated yet — so the next server start has to migrate it again, for
        real. Without it the only route back is editing the database by hand.

        It deliberately does NOT import. The point is to watch the automatic
        bootstrap do the work on the next start.

        Nothing outside lib2 is touched: the legacy library, the watchlist and
        the wishlist are the migration's *source*, so wiping them would remove
        what is being tested rather than reset it.
        """

        with _import_lock:
            if _import_state["running"]:
                return _fail("An import is running; wait for it to finish", 409)
        # Fence against a migration in flight: it holds the bootstrap claim and
        # would keep writing rows into the database we are emptying.
        owner_token = lib2_bootstrap.try_claim(get_database())
        if not owner_token:
            return _fail("A library migration is running in the background", 409)

        cleared: Dict[str, int] = {}
        conn = _conn()
        try:
            # A blanket sweep cannot honour delete order, and these rows are all
            # going away together anyway.
            conn.execute("PRAGMA foreign_keys=OFF")
            tables = [
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name LIKE 'lib2\\_%' ESCAPE '\\' ORDER BY name"
                ).fetchall()
            ]
            cursor = conn.cursor()
            cursor.execute("BEGIN")
            for table in tables:
                if table in _RESET_KEEP_TABLES:
                    continue
                cursor.execute(f'DELETE FROM "{table}"')
                if cursor.rowcount > 0:
                    cleared[table] = cursor.rowcount
            # review 4 R4-A-5: the 3.6.1 carries and the twin merge run once
            # after an upgrade import. their markers outlived the reset, so a
            # re-run upgrade skipped them and wasn't what a user gets
            from core.library2 import legacy_columns, legacy_issues, legacy_locks
            from core.library2.catalogue_duplicates import _IMPORT_TWINS_MARKER
            from core.library2.legacy_credits import _MARKER as _CREDITS_MARKER
            from core.library2.monitor_sync import _MEMBER_WATCHLISTS_MARKER
            carry_markers = (legacy_columns.MARKER, legacy_columns.KIND_MARKER,
                             legacy_issues.MARKER, legacy_locks.MARKER)
            cursor.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs "
                           "(name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
            cursor.execute(
                "DELETE FROM lib2_upgrade_repairs WHERE name IN (%s)"
                % ",".join("?" * len(carry_markers)), carry_markers)
            for marker_table in (_IMPORT_TWINS_MARKER, _CREDITS_MARKER, _MEMBER_WATCHLISTS_MARKER):
                cursor.execute(f'DROP TABLE IF EXISTS "{marker_table}"')
            # Re-arm: 'pending' with no watermark and no checkpoint is exactly
            # the state a never-migrated installation is in.
            cursor.execute(
                "UPDATE lib2_bootstrap_state SET status='pending', attempts=0, "
                "stage=NULL, current_count=0, total_count=0, last_error=NULL, "
                "started_at=NULL, finished_at=NULL, heartbeat_at=NULL, "
                "owner_token=NULL, source_watermark=NULL, resume_stage=NULL, "
                "resume_rowid=NULL, resume_run_id=NULL, resume_watermark=NULL "
                "WHERE id=1"
            )
            conn.commit()
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            lib2_bootstrap.mark_failed(get_database(), owner_token, str(exc))
            logger.error("Library reset failed: %s", exc, exc_info=True)
            return _fail(str(exc), 500)
        finally:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.close()

        _reset_artwork_cache_state()
        _import_state.update(running=False, stage=None, current=0, total=0,
                             stats=None, error=None, finished_at=None)
        logger.warning("Library catalogue reset: %s", cleared or "already empty")
        return jsonify({
            "success": True,
            "cleared": cleared,
            "message": (
                "The Library is empty and the automatic migration is re-armed. "
                "Restart the server to watch it run."
            ),
        })

    @_route("/api/library/v2/import/status")
    def lib2_import_status():
        # "bootstrap" is the persisted state (core/library2/bootstrap.py) — unlike
        # _import_state (this process, this click) it also reflects an automatic
        # background import that this request didn't itself trigger.
        database = get_database()
        # #2062: a fresh install has no older library, so the page offers no
        # import there, and a failure an earlier build left behind is cleared
        has_legacy = lib2_bootstrap.legacy_source_present(database)
        bootstrap_state = lib2_bootstrap.get_state(database)
        # only on the failure itself: this is polled every second, and the
        # correction is a write
        if not has_legacy and bootstrap_state.get("status") == "failed":
            lib2_bootstrap.settle_failed_without_source(database)
            bootstrap_state = lib2_bootstrap.get_state(database)
        return jsonify({
            "success": True,
            "has_legacy_source": has_legacy,
            **_import_state,
            "artwork_cache": _artwork_cache_snapshot(),
            "bootstrap": bootstrap_state,
        })

    logger.info("Library routes registered (/api/library/v2/*)")


__all__ = ["register_library_v2_routes", "start_artwork_precache"]
