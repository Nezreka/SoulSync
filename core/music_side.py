"""music, turned off for the whole server (#3051).

the other sides have been switchable since #2783. music wasn't: it was the
app, and the rest was beside it. a server that only does movies, games or
podcasts still ran twenty music workers, scanned a library nobody has and
warmed pages nobody opens.

this is the list of what is music and what only looks like it. off:

* its workers stop (``keep``), and every start of one goes through
  library2.migration_gate, which asks first
* its automations don't run (``ACTIONS``). the ones that look after the whole
  server do: backups, the seeding sweep, search history, scripts
* work sent to it gets a 409 (``refuse``), told apart by the permission the
  route asks for, so a route added later is covered without a list. reads
  still answer: nothing starts from one, and an app that hasn't heard shows
  what it always did

what stays, because the other sides use it: the database (profiles, sign-in
and permissions live in it), settings, the soulseek, torrent and usenet
clients, the downloads page, notifications, the player. nothing is deleted,
so there's no free up space for music."""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

logger = logging.getLogger(__name__)

SIDE = "music"

# the automation actions that are music work. everything else an automation
# can do either belongs to another side (core.ui_features) or is in SHARED;
# tests/test_music_side_3051.py holds every action to one of the three
ACTIONS = frozenset((
    "apply_quality_upgrades", "check_deezer_signin", "cleanup_wishlist", "clear_quarantine",
    "complete_incomplete_albums", "deep_scan_library", "discover_playlist",
    "import_lastfm_listening", "import_listenbrainz_listening", "library_cleanup",
    "metasync_refresh_charts", "personalized_pipeline", "playlist_pipeline", "process_wishlist",
    "refresh_beatport_cache", "refresh_mirrored", "refresh_mix_recipes", "refresh_smart_playlists",
    "run_duplicate_cleaner", "run_repair_job", "scan_library", "scan_watchlist",
    "search_and_download", "start_database_update", "start_database_update_hourly",
    "start_quality_scan", "sync_downloaded_playlists", "sync_playlist", "update_discovery_pool",
))
SHARED_ACTIONS = frozenset((
    "backup_database", "clean_completed_downloads", "clean_search_history", "full_cleanup",
    "player_notify_library", "run_script", "seeding_sweep",
))


def is_off() -> bool:
    from core import sides
    return sides.is_off(SIDE)


# ── work sent to it ──────────────────────────────────────────────────────────

# these ask for a music permission and aren't music's alone: the downloads
# page has podcasts and audiobooks on it too, a play already going still says
# so, and the rest is the server's
_SHARED_WORK = ("/api/downloads", "/api/download_status", "/api/audiobook-routes", "/api/library/log-play",
                "/api/library/now-playing", "/api/player/discord", "/api/stream/stop",
                "/api/test-dashboard-connection", "/api/ytdlp")
# and these are music work behind an admin or an api key
_MUSIC_WORK = ("/api/database/update", "/api/duplicate-cleaner/start", "/api/enrichment/verify-matches",
               "/api/library/enrich", "/api/library/reconcile", "/api/library/reconcile-embedded-ids",
               "/api/metadata/start", "/api/scan/request",
               "/api/v1/maintenance", "/api/v1/metadata-history", "/api/v1/playlists", "/api/v1/request", "/api/v1/watchlist", "/api/v1/wishlist",
               "/lidarr/api")
# stopping is never refused
_STOPS = ("/stop", "/cancel")


def _under(path: str, prefixes: Iterable[str]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def is_music_work(path: str, access: Optional[Tuple[str, Any]]) -> bool:
    """is a write to this route music's? ``access`` is what the route
    declares (core.permissions.declared_access)"""
    path = path or ""
    if path.endswith(_STOPS) or _under(path, _SHARED_WORK):
        return False
    if _under(path, _MUSIC_WORK):
        return True
    kind, asks = access or ("", None)
    if kind == "perm":
        asks = (asks,)
    elif kind != "perm_any":
        return False
    # a route any of several sides can use isn't music's
    return bool(asks) and all(str(p).startswith("music.") for p in asks)


def refuse(method: str, path: str, access: Optional[Tuple[str, Any]]) -> Optional[Dict[str, Any]]:
    """the 409 body for music work while music is off, else None"""
    if (method or "GET").upper() in ("GET", "HEAD", "OPTIONS"):
        return None
    if not is_music_work(path, access) or not is_off():
        return None
    return {"success": False, "side_off": SIDE,
            "error": "Music is off on this server. An admin can turn it back on in "
                     "Settings > Appearance > Customize SoulSync."}


# ── its workers ──────────────────────────────────────────────────────────────

# a worker told to stop finishes what it's on. started again before that, the
# old one would never see it was stopped and two would run
STILL_BUSY_S = 10.0


def _thread(worker: Any):
    return getattr(worker, "thread", None) or getattr(worker, "_thread", None)


def keep(name: str, get: Callable[[], Any], start: Callable[[Any], Any],
         wanted: Optional[Callable[[], bool]] = None) -> Any:
    """stop this worker with music and start it again with it. ``get`` finds
    it now (some are made late), ``start`` starts it, ``wanted`` is its own
    switch. one that wasn't running for a reason of its own stays that way:
    only what music being off stopped, or never started, is started."""
    from core import sides
    held = {"on": sides.is_off(SIDE)}

    def running() -> bool:
        worker = get()
        return bool(worker is not None and getattr(worker, "running", False))

    def begin() -> None:
        worker = get()
        if not held["on"] or worker is None:
            return
        if wanted is not None and not wanted():
            held["on"] = False
            return
        thread = _thread(worker)
        if thread is not None and thread.is_alive():
            thread.join(timeout=STILL_BUSY_S)
            if thread.is_alive():
                # the slow look at the sides (core.sides) tries again
                raise RuntimeError("still finishing what it was doing")
        start(worker)
        held["on"] = False

    def end() -> None:
        held["on"] = True
        worker = get()
        if worker is not None:
            worker.stop()

    return sides.register(SIDE, name, begin, end, alive=running, start_now=False)


__all__ = ["SIDE", "ACTIONS", "SHARED_ACTIONS", "is_off", "is_music_work", "refuse", "keep"]
