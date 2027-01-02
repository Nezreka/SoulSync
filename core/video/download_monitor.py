"""Background monitor that drives video downloads to completion.

A daemon thread polls the active video downloads — slskd transfers AND
torrent/usenet client jobs (``client_download``) — updates their progress +
live speed/ETA, and when one finishes runs the importer (parse → verify →
templated rename into the right Movies / TV / YouTube library folder), with
auto-retry through the ranked candidates and requery when they run dry.

The per-download decision (``process_download``) is pure — filesystem + slskd are
injected — so it's unit-tested; the thread loop is thin glue.

Isolated: stdlib + the sibling video modules + shared config_manager; no music imports.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time

from utils.logging_config import get_logger

from core.video import stall
from core.video.download_pipeline import dest_path_for, find_completed_file
from core.video.slskd_download import (
    classify_state,
    eta_seconds,
    find_transfer,
    list_downloads,
    progress_pct,
    start_download,
)

logger = get_logger("video.download_monitor")

_INTERVAL = 3            # seconds between polls while downloads are active
_IDLE_INTERVAL = 30      # seconds between polls when nothing is in flight (#1905):
                         # every poll opens fresh SQLite connections, so polling an
                         # empty queue at the active cadence burned CPU all day idle
_started = False
_lock = threading.Lock()
_thread: threading.Thread | None = None
_stop_event = threading.Event()   # this run's stop; a new one per start (#2783)
_wake_event = threading.Event()   # set by ensure_started() so a fresh grab
                                  # interrupts the idle sleep at once (#1905)


def _scene_alt(ctx):
    from core.video.numbering import ctx_alt
    return ctx_alt(ctx or {})


def _complete_via_file(dl, download_dir, lister, mover, organizer):
    """Locate the finished file in the download dir and post-process it into the
    library. Returns a completed/import_failed patch, or {'progress':100} if the file
    isn't on disk yet. ``organizer(dl, src)`` (when supplied) runs the full Radarr-style
    import (parse → templated rename → copy/replace → carry subs); otherwise we fall
    back to the legacy flat move by basename."""
    src = find_completed_file(download_dir, dl.get("filename"), lister)
    if not src:
        # No file in the download dir. If we already placed it (dest_path set), the
        # import finished — mark completed rather than looping at 'importing'/100%
        # (e.g. the process died right after the move but before the status flip).
        if dl.get("dest_path"):
            return {"status": "completed", "progress": 100.0, "dest_path": dl.get("dest_path")}
        return {"progress": 100.0}
    if organizer is not None:
        return organizer(dl, src)
    dest = dest_path_for(dl.get("target_dir"), src)
    try:
        mover(src, dest)
    except Exception as e:   # noqa: BLE001 - any move failure marks the download failed
        return {"status": "failed", "error": "Move failed: " + str(e)}
    return {"status": "completed", "progress": 100.0, "dest_path": dest}


def process_download(dl: dict, transfers: list, download_dir: str, *, lister, mover, organizer=None) -> dict | None:
    """Decide the next state for one active download given the current slskd transfers.
    Returns a patch dict for the DB row, or {'_missing': True} when slskd no longer
    knows the transfer (the caller decides when to give up). Robust to slskd clearing
    completed transfers (the music 'Clean Completed Downloads' automation) by also
    detecting completion from the file landing on disk."""
    t = find_transfer(transfers, dl.get("username"), dl.get("filename"))
    if not t:
        # slskd forgot it — could be done+cleared. If the file's there, finish it.
        done = _complete_via_file(dl, download_dir, lister, mover, organizer)
        if done.get("status"):
            return done
        return {"_missing": True}
    state = classify_state(t.get("state"))
    if state == "queued":
        return {"status": "queued", "progress": progress_pct(t), "speed_bps": 0, "eta_seconds": None}
    if state == "active":
        return {"status": "downloading", "progress": progress_pct(t),
                "speed_bps": int(t.get("speed") or 0), "eta_seconds": eta_seconds(t)}
    if state == "cancelled":
        return {"status": "cancelled", "error": "Cancelled on Soulseek"}
    if state == "failed":
        return {"status": "failed", "error": "Soulseek transfer " + str(t.get("state") or "failed")}
    return _complete_via_file(dl, download_dir, lister, mover, organizer)   # completed


def _move(src: str, dest: str) -> None:
    # Atomic + size-verified: the destination is a Plex/Jellyfin-watched
    # library folder, so a partial file must never exist at the final name
    # (see atomic_verified_move — the music side's staging guarantee).
    from core.video.importer import atomic_verified_move
    atomic_verified_move(src, dest)


def _expected_duration_sec(db, dl) -> float | None:
    """The download's item runtime (seconds) for the import's duration-vs-expected
    check — TMDB-backed via the library DB. None when unknown: the check is
    skipped, never guessed."""
    from core.video.importer import _scope_of, _search_ctx
    try:
        scope = _scope_of(dl)
    except Exception:   # noqa: BLE001
        return None
    if scope not in ("movie", "episode"):
        return None
    try:
        ctx = _search_ctx(dl)
        return db.get_expected_runtime_seconds(
            scope, dl.get("media_id"),
            season=ctx.get("season"), episode=ctx.get("episode"))
    except Exception:   # noqa: BLE001 - a lookup failure skips the check, never blocks import
        return None


def _with_episode_title(db, dl):
    """The download with its episode's title in ``search_ctx``, for the
    template's $episodetitle. no grab path put it there (the wishlist search,
    the manual search, a retry), so every import named the file without it
    (SeadogsBooty). from the library's episode row, else the wishlist row,
    else TMDB's season (cached). unchanged when it's known or not an episode."""
    from core.video.importer import _scope_of, _search_ctx
    try:
        if _scope_of(dl) != "episode":
            return dl
        ctx = _search_ctx(dl)
        if ctx.get("episode_title") or ctx.get("episode") is None or ctx.get("season") is None:
            return dl
        _kind, tmdb_id, sn, en, _c = _wishlist_ids(db, dl)
        if not tmdb_id:
            return dl
        title = db.episode_title_for(tmdb_id, sn, en)
        if not title:
            from database.video_database import real_episode_title
            from core.video.enrichment.engine import get_video_enrichment_engine
            season = get_video_enrichment_engine().tmdb_season(int(tmdb_id), int(sn)) or {}
            for e in season.get("episodes") or []:
                if e.get("episode_number") == int(en) and real_episode_title(e.get("title")):
                    title = str(e["title"]).strip()
                    break
        if not title:
            return dl
        return {**dl, "search_ctx": json.dumps({**ctx, "episode_title": title})}
    except Exception:   # noqa: BLE001 - a title lookup never blocks an import
        logger.debug("episode title lookup failed for download %s", dl.get("id"), exc_info=True)
        return dl


def _soulseek_size_error(dl, src) -> str | None:
    """Error text when a finished Soulseek transfer's bytes fall well short of what
    was advertised — the backstop for truncations the duration check can't see
    (unknown runtime). Soulseek reports exact file sizes, so a >10% shortfall is an
    incomplete download, not a rounding quirk. None = ok / not applicable."""
    if str(dl.get("source") or "").lower() != "soulseek":
        return None
    try:
        want = int(dl.get("size_bytes") or 0)
    except (TypeError, ValueError):
        return None
    if want <= 0:
        return None
    try:
        actual = os.path.getsize(src)
    except OSError:
        return None
    if actual < 0.9 * want:
        return ("File is %.1f MB of the %.1f MB Soulseek advertised — the download looks incomplete"
                % (actual / 1048576, want / 1048576))
    return None


def _drop_refused_soulseek_copy(db, dl: dict, upd: dict) -> bool:
    """A finished Soulseek download refused as "Not an upgrade" will never be
    imported: the library already holds as good a copy. Nothing seeds it, so
    delete it instead of leaving it in the download folder, the way a finished
    import reclaims its copy. Only a file inside the Soulseek download folder."""
    if str(dl.get("source") or "").lower() != "soulseek" \
            or not str(upd.get("error") or "").startswith("Not an upgrade"):
        return False
    from core.settings import config_manager
    raw_root = str(config_manager.get("soulseek.download_path", "") or "").strip()
    if not raw_root:
        # realpath("") is the working directory: no setting means no folder to clean
        return False
    root = os.path.realpath(raw_root)
    path = str(upd.get("dest_path") or "")
    if not path or root in ("", "/") or not os.path.realpath(path).startswith(root + os.sep):
        return False
    _reclaim_source(path)
    db.update_video_download(dl["id"], status="failed",
                             error=str(upd.get("error")) + " · removed the download")
    return True


def _reclaim_source(path) -> None:
    """Remove a download copy AFTER its import row is persisted (best-effort)."""
    if not path:
        return
    try:
        os.remove(str(path))
    except OSError as e:
        logger.info("video import: couldn't reclaim download copy %s (%s)",
                    os.path.basename(str(path)), e)


def _remove_completed_usenet(db, dl, upd) -> bool:
    """Remove Completed: take a usenet job out of the client once its import is
    persisted, per the ``usenet_remove_completed`` setting (off / history /
    files; default off -- see core.downloads.remove_completed).

    Only a ``completed`` row reaches here; failed and ``import_failed`` rows keep
    their job, because Manual import needs the files. A season pack qualifies
    only when every episode it mapped imported and it held no video it could not
    place. Best-effort: never raises, and a job left behind is the old
    behavior."""
    try:
        if str(dl.get("source") or "").lower() != "usenet" or upd.get("status") != "completed":
            return False
        from core.downloads import remove_completed
        mode = remove_completed.normalize(db.get_setting("usenet_remove_completed"))
        if mode == remove_completed.OFF:
            return False
        ref = str(dl.get("client_ref") or "")
        if not ref:
            return False
        if upd.get("_pack_failed") or upd.get("_pack_unplaced"):
            logger.info("video import: kept usenet job %s in the client -- the pack left "
                        "%d episode(s) not imported and %d file(s) unplaced", ref,
                        int(upd.get("_pack_failed") or 0), int(upd.get("_pack_unplaced") or 0))
            return False
        from core.video.client_download import _run, row_seams
        # the job is in the client instance the grab went to (#2336)
        adapter = None
        if dl.get("client_id"):
            from core.usenet_clients import get_adapter_for_client
            adapter = get_adapter_for_client(dl.get("client_id"))
        return remove_completed.remove_imported_job(ref, mode, run=_run, adapter=adapter,
                                                    label=str(dl.get("title") or ""),
                                                    resolve=row_seams(dl)[1],
                                                    protected=_protected_roots(),
                                                    libraries=_library_roots())
    except Exception:  # noqa: BLE001 - never let client cleanup break the monitor tick
        logger.warning("video import: remove-completed failed for download %s",
                       dl.get("id"), exc_info=True)
        return False


def _reclaim_job_dir(path) -> str:
    """Remove a usenet job's own download folder once its import is persisted
    and nothing is left in it (best-effort, never raises). Returns what
    happened: 'removed', 'kept' (files left in it), or 'skipped'.

    The importer removes the video file but used to leave its release folder,
    so every grab left one empty folder in the client's completed folder.
    Only EMPTY folders go (``os.rmdir``), deepest first, inside the job folder:
    anything still there -- an nfo, a sample, a file that failed to import --
    keeps the folder for the user. A configured root (the download folder, a
    library folder) is never removed, even when empty."""
    if not path:
        return "skipped"
    root = os.path.abspath(str(path))
    try:
        if not os.path.isdir(root) or os.path.islink(root) or root in _protected_roots():
            return "skipped"
        for dirpath, _dirnames, _filenames in os.walk(root, topdown=False, followlinks=False):
            if os.path.islink(dirpath) or os.listdir(dirpath):
                continue
            os.rmdir(dirpath)
        if not os.path.exists(root):
            logger.info("video import: removed emptied download folder %s", os.path.basename(root))
            return "removed"
        left = []
        for _dirpath, _dirnames, filenames in os.walk(root, followlinks=False):
            left.extend(filenames)
        logger.info("video import: kept download folder %s (%d file(s) left in it)",
                    os.path.basename(root), len(left))
        return "kept"
    except OSError as e:
        logger.info("video import: couldn't remove download folder %s (%s)",
                    os.path.basename(root), e)
        return "skipped"


def _protected_roots() -> set:
    """Folders a cleanup must never remove: the download folder and the video
    library folders. Best-effort."""
    roots = set()
    try:
        from core.settings import config_manager
        dl_dir = str(config_manager.get("soulseek.download_path", "") or "")
        if dl_dir:
            roots.add(os.path.abspath(dl_dir))
    except Exception:   # noqa: BLE001
        pass
    return roots | _library_roots()


def _library_roots() -> set:
    """The video library and transfer folders: a usenet job folder found inside
    one is never deleted by Remove Completed (a client completing straight
    into the library). Best-effort."""
    roots = set()
    try:
        from api.video import get_video_db
        db = get_video_db()
        # anime too: an emptied anime folder is a library root, not a leftover
        for key in ("movies_path", "tv_path", "anime_path", "youtube_path", "transfer_path"):
            v = db.get_setting(key)
            if v:
                roots.add(os.path.abspath(str(v)))
        from core.video.library_roots import custom_library_paths, four_k_path
        for kind in ("movie", "episode", "anime"):
            v = four_k_path(db, kind)
            if v:
                roots.add(os.path.abspath(v))
        for v in custom_library_paths(db):
            roots.add(os.path.abspath(v))
    except Exception:   # noqa: BLE001
        pass
    return roots


_TEMP_PATTERNS = (
    # "<name>.tmp.<8 hex>" — the importer's atomic-copy temp name
    re.compile(r"\.tmp\.[0-9a-f]{8}$"),
    # "<name>.part" — the YouTube move's cross-device temp name
    re.compile(r"\.part$"),
)
_TEMP_MAX_AGE = 3600  # only reap temps older than an hour (a live transfer is never idle that long)


_TEMP_SWEEP_EVERY = 3600   # the stale-temp sweep runs hourly, not only at start


def _sweep_clock() -> float:
    """the temp sweep's cadence clock (housekeeping only, never a stall decision)"""
    return time.monotonic()


def _tidy_temps(db_provider, last_sweep: float) -> float:
    """each pass: delete the temps a failed import couldn't (still open then);
    hourly: sweep the library folders for older litter. never raises. returns
    when the last sweep ran (the loop keeps it; the cadence lives here, so the
    monitor loop itself never reads a process clock)"""
    due = _sweep_clock() - last_sweep >= _TEMP_SWEEP_EVERY
    try:
        from core.video.importer import retry_stuck_temps
        retry_stuck_temps()
        if due:
            db = db_provider()
            if db is not None:
                _sweep_import_temps(db)
    except Exception:   # noqa: BLE001 - tidying never stops the monitor
        logger.debug("video import temp tidy failed", exc_info=True)
    return _sweep_clock() if due else last_sweep


def _sweep_import_temps(db) -> int:
    """Delete stale import temp files left by crashed imports.

    A kill/restart mid-copy orphans the importer's ``<name>.tmp.<hex>`` (in the
    library folder, where Plex/Jellyfin try to index it) and the YouTube lane's
    ``<name>.part``. Nothing else reaps them, so they accumulate forever. Only
    files older than an hour are touched — an in-flight transfer is never that idle.
    Returns the count removed. Best-effort; never raises."""
    roots = set()
    for key in ("movies_path", "tv_path", "anime_path", "youtube_path", "transfer_path"):
        try:
            v = db.get_setting(key)
        except Exception:   # noqa: BLE001
            v = None
        if v:
            roots.add(os.path.abspath(str(v)))
    try:
        from core.video.library_roots import custom_library_paths, four_k_path
        for kind in ("movie", "episode", "anime"):
            v = four_k_path(db, kind)
            if v:
                roots.add(os.path.abspath(v))
        for v in custom_library_paths(db):
            roots.add(os.path.abspath(v))
    except Exception:   # noqa: BLE001 - the sweep is best-effort
        pass
    try:
        from core.settings import config_manager
        dl_dir = str(config_manager.get("soulseek.download_path", "") or "")
        if dl_dir:
            roots.add(os.path.abspath(dl_dir))
    except Exception:   # noqa: BLE001
        pass
    now = time.time()
    removed = 0
    for root in sorted(roots):
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                if not any(rx.search(fn) for rx in _TEMP_PATTERNS):
                    continue
                p = os.path.join(dirpath, fn)
                try:
                    if now - os.path.getmtime(p) < _TEMP_MAX_AGE:
                        continue
                    os.remove(p)
                    removed += 1
                except OSError:
                    continue
    if removed:
        logger.info("video monitor: swept %d stale import temp file(s)", removed)
    return removed


def plan_for(db, dl, src, *, settings, prober, fs):
    """What the importer would do with ``src`` for this download: the same
    plan the organizer acts on, so a preview (#2793 manual import) shows
    exactly where the file goes. Returns ``(dl, plan, probe_info)``; reads
    only, nothing on disk changes."""
    from core.video import organization
    from core.video.importer import plan_import, title_locked
    try:
        probe_info = prober(src) if prober is not None else None
    except Exception:   # noqa: BLE001 - a probe crash must not block the import
        probe_info = None
    dl = _with_episode_title(db, dl)
    # an anime show's episode is named (and its show folder found) by the
    # anime episode template when one is set
    series_type = naming_series_type(db, dl, settings)
    named = organization.for_series_type(settings, series_type)
    owned_dir = _owned_library_dir(db, dl, named)
    ids = template_ids(db, dl, named)
    plan = plan_import(dl, src, list_dir=fs.list_dir, probe=probe_info,
                       settings=named, library_dir=owned_dir,
                       expected_duration_sec=_expected_duration_sec(db, dl),
                       ids=ids,
                       series_name=_series_name(db, dl, named, ids, owned_dir),
                       locked=title_locked(db, dl),
                       absolute_of=absolute_lookup(db, ids, named, dl),
                       want_titles=_import_titles(db, dl),
                       episode_titles=lambda: _episode_names(db, dl),
                       language_profile=_language_profile(db, dl),
                       subtitle_fetch_languages=_subtitle_fetch_languages(db, settings))
    return dl, plan, probe_info


def _make_organizer(db):
    """A per-tick organizer closure: post-process a finished download into the library
    via the importer (Radarr-style parse → ffprobe-verify → templated rename →
    copy/replace → carry subs) against the real filesystem. The upgrade decision reads
    the destination folder (filesystem-as-truth), so no DB/profile lookup is needed.
    ffprobe is best-effort — when it isn't installed, ``probe`` returns None and the
    importer falls back to scene-name parsing."""
    from core.video import organization
    from core.video.importer import real_fs, run_import
    from core.video.mediainfo import probe
    fs = real_fs()
    try:
        settings = organization.load(db)
    except Exception:   # noqa: BLE001 - a settings-load hiccup must never wedge the monitor
        settings = organization.default_settings()
    prober = probe if settings.get("verify_with_ffprobe", True) else None

    def organize(dl, src, *, _pre_persist_dest=True):
        # The file's down — flip to 'importing' so the UI shows the post-processing phase
        # (move into the library + nfo/artwork sidecars + subtitles) instead of sitting on
        # 'downloading' while this runs. Best-effort; the patch below is the real transition.
        try:
            db.update_video_download(dl["id"], status="importing", progress=100)
        except Exception:   # noqa: BLE001, S110 - a status blip must never wedge the import
            pass
        # Byte-count backstop (Soulseek only): a completed transfer that delivered
        # far fewer bytes than advertised is an incomplete download. Retryable, not
        # terminal — another user may have the whole file — and the (user, file)
        # pair is blocklisted via _bad_release so the retry doesn't re-grab it.
        size_err = _soulseek_size_error(dl, src)
        if size_err:
            return {"status": "failed", "progress": 100.0, "error": size_err,
                    "dest_path": src, "_bad_release": True}
        from core.video.recycle import discarder
        # Plan BEFORE the file moves: move mode relocates the source before the
        # completed row is persisted, so a crash in between used to strand the row
        # at importing/100% with the file already in the library. The destination
        # is persisted up front — the next tick then completes via the dest_path
        # check in _complete_via_file instead of wedging. (Pack episodes skip this:
        # they share the pack row, and already_placed makes packs crash-safe.)
        dl, plan, probe_info = plan_for(db, dl, src, settings=settings, prober=prober, fs=fs)
        if _pre_persist_dest and plan["action"] in ("import", "upgrade") and plan.get("dest"):
            try:
                db.update_video_download(dl["id"], dest_path=plan["dest"]["path"])
            except Exception:   # noqa: BLE001, S110 - best-effort; the completed persist is the real one
                pass
        patch = run_import(dl, src, fs=fs, settings=settings,
                           recycle=discarder(db, settings), plan=plan)
        # a torrent's hardlink outcome, kept for the settings row and health (#2763)
        from core.video.hardlinks import remember
        remember(db, patch.get("_hardlink"))
        if patch.get("status") == "completed" and patch.get("dest_path"):
            if settings.get("save_artwork") or settings.get("write_nfo"):
                write_sidecars(db, dl, patch["dest_path"], settings, fs)
            # Pack episodes skip the fetch here: their dict carries the pack's id
            # (keying on it would share one row set across the pack), so the
            # pack importer fetches per episode AFTER _record_pack_episode gives
            # each its own download row (durable per-episode wanted rows).
            if settings.get("download_subtitles") and not dl.get("pack_episode"):
                write_subtitles_for(db, dl, patch["dest_path"], settings, fs)
            keep_probe(db, patch["dest_path"], probe_info)
        return patch

    return organize


def _language_profile(db, dl):
    """the grab's quality profile when it checks languages after download
    (#2556), else None. never blocks an import"""
    try:
        from core.video.quality_profile import profile_by_id
        profile = profile_by_id(db, dl.get("quality_profile_id"), kind=dl.get("kind"))
        return profile if (profile or {}).get("verify_languages") else None
    except Exception:   # noqa: BLE001
        logger.debug("language profile unavailable for %s", dl.get("id"), exc_info=True)
        return None


def _subtitle_fetch_languages(db, settings) -> list:
    """the languages SoulSync fetches subtitles in, when it does"""
    if not (settings or {}).get("download_subtitles"):
        return []
    try:
        from core.video import subtitles
        return list(subtitles.effective_subtitle_languages(db, None, None, settings) or [])
    except Exception:   # noqa: BLE001
        return []


def _import_titles(db, dl) -> list:
    """every name the download's title goes by, for the importer's check that
    the file is that title: the list the search used, or for a row that never
    carried one (a hand grab) the title's own name and its aliases. [] when
    nothing is known, and the importer then skips the check."""
    try:
        kind, tmdb_id, season, _ep, ctx = _wishlist_ids(db, dl)
    except Exception:   # noqa: BLE001 - an assist, never the import
        return []
    if kind not in ("movie", "episode"):
        return []
    titles = list(ctx.get("titles") or [])
    primary = ctx.get("title") or dl.get("title") or (titles[0] if titles else None)
    if not primary:
        return titles
    try:
        from core.automation.handlers.video_process_wishlist import _acceptable_titles
        known = _acceptable_titles(primary, "movie" if kind == "movie" else "show",
                                   tmdb_id, season)
    except Exception:   # noqa: BLE001 - same
        logger.debug("import titles unavailable for %s", dl.get("id"), exc_info=True)
        known = [primary]
    if not titles:
        return known
    # the search's list, plus every name TMDB knows the title by (its
    # translations, its aliases). a french pack tags its files with the
    # french name ('La Legende de Vox Machina S01E02'), and with only the
    # search's names every episode was refused as another show (#2755)
    seen = {str(t).lower() for t in titles}
    return titles + [t for t in known if str(t).lower() not in seen]


def _episode_names(db, dl) -> list:
    """every name the download's episode goes by on TMDB, its translations
    included. only asked when a file's name or title tag isn't the show's
    (#3206). [] when TMDB can't say."""
    try:
        kind, tmdb_id, season, episode, _ctx = _wishlist_ids(db, dl)
        if kind != "episode" or not tmdb_id or season is None or episode is None:
            return []
        from core.video.enrichment.engine import get_video_enrichment_engine
        return get_video_enrichment_engine().episode_names(tmdb_id, season, episode)
    except Exception:   # noqa: BLE001 - an assist, never the import
        logger.debug("episode names unavailable for %s", dl.get("id"), exc_info=True)
        return []


def keep_probe(db, dest_path, probe_info) -> None:
    """what ffprobe read off a file that just landed (its audio and subtitle
    languages), kept so the library shows it once the media server scans the
    file in: a plex scan sends no stream data. best effort."""
    if not isinstance(probe_info, dict) or not probe_info.get("ok"):
        return
    try:
        db.record_file_probe(dest_path, os.path.getsize(dest_path), probe_info)
    except Exception:   # noqa: BLE001 - the languages are a nicety, never the import
        logger.debug("could not keep the probe for %s", dest_path, exc_info=True)


def pack_file_list(root, walker=None, sizer=None):
    """Every file under a pack folder as ``{"path", "size_bytes"}``. Split out from
    the importer so the mapping can be exercised without a real download on disk."""
    walker = walker or _walk
    if sizer is None:
        def sizer(p):
            try:
                return os.path.getsize(p)
            except OSError:
                return None
    return [{"path": p, "size_bytes": sizer(p)} for p in walker(root)]


def _episode_row(dl, season, episode, path, size):
    """The pack row re-cast as the single-episode row it stands in for. The importer
    reads its identity from ``search_ctx`` and its release name from ``release_title``,
    so both have to name THIS episode — a row still carrying the pack's name
    ('Show.S01.1080p.WEB-GROUP') parses to no episode at all, which silently disables
    the wrong-episode gate that keeps E04 out of E03's slot."""
    ctx = dict(_pack_ctx(dl))
    ctx.update({"scope": "episode", "season": season, "episode": episode})
    base = os.path.basename(str(path))
    # "pack_episode" is a TRANSIENT marker, not a column: _record_pack_episode
    # whitelists the keys it persists, so this never reaches the DB. It tells
    # _wanted_video_key this row re-uses the pack row's id (so subtitle wanted
    # rows must not be keyed on it — every pack episode would otherwise share
    # ONE ('download', <pack_id>) row set).
    return {**dl, "kind": "show", "release_title": base, "filename": base,
            "size_bytes": int(size or 0), "search_ctx": json.dumps(ctx),
            "pack_episode": True}


def _pack_ctx(dl):
    try:
        ctx = json.loads((dl or {}).get("search_ctx") or "{}")
        return ctx if isinstance(ctx, dict) else {}
    except (ValueError, TypeError):
        return {}


def _record_pack_episode(db, ep_dl, patch):
    """Give an imported pack episode its own completed download row, so it appears on
    the Downloads page and in history exactly like an individually-grabbed episode.
    The pack row is the BATCH — mirroring the music album bundle, where the bundle
    stages and the per-track rows do the importing. Best-effort: a bookkeeping failure
    must never undo a file that is already correctly in the library."""
    try:
        child = db.add_video_download({
            k: ep_dl.get(k) for k in
            ("kind", "title", "release_title", "source", "username", "filename",
             "size_bytes", "quality_label", "target_dir", "media_id", "media_source",
             "year", "poster_url", "search_ctx", "quality_profile_id", "profile_id")
        } | {"status": "completed", "attempts": 0})
        db.update_video_download(child, dest_path=patch.get("dest_path"),
                                 progress=100.0, completed_at=_now(),
                                 quality_label=patch.get("quality_label") or ep_dl.get("quality_label"),
                                 import_note=patch.get("import_note"))
        row = {**ep_dl, "id": child}
        _own_landed(db, row, patch)
        _archive_history(db, row, patch)
        _publish_terminal(row, patch, _owners(db, row))
        return child
    except Exception:
        logger.exception("pack: failed to record the row for %s", ep_dl.get("filename"))
        return None


def keep_seasons(want, wanted, several) -> set:
    """the seasons a pack grabbed for season ``want`` puts in: that one, the
    others you follow when it names several, and specials when you follow
    them (#2764)"""
    keep = {want} | (set(wanted) if several else set())
    if 0 in wanted:
        keep.add(0)
    return keep


def _make_pack_importer(db, organize):
    """Import a finished season pack by fanning its folder out to the ORDINARY
    per-episode import, one episode at a time.

    This is the music album bundle's shape (``core.downloads.staging`` +
    ``album_bundle_dispatch``): the pack download itself places nothing — it hands each
    file to the same importer a single-episode grab uses, so there is one import path
    (parse → ffprobe verify → template rename → replace/upgrade → sidecars) rather than
    a second one that drifts.

    Returns None when the job is not a folder, so a 'pack' that turned out to be a
    single file falls back to the normal single-file path."""
    from core.video.client_download import find_content_dir
    from core.video.season_pack import want_season_of

    def import_pack(dl, root, name):
        folder = find_content_dir(root, name)
        if not folder:
            return None
        want = want_season_of(dl)
        by_hand = bool(_pack_ctx(dl).get("picked_by_user"))
        show = _pack_show_context(db, dl)
        several = want is not None and not by_hand and _names_several_seasons(dl)
        files = pack_file_list(folder)
        out = _read_pack(db, dl, files, show, want=None if several else want, root=folder,
                         by_hand=by_hand)
        claimed, skipped = out["claimed"], out["skipped"]
        movies, extras = out.get("movies") or [], out.get("extras") or []
        # 'South Park - S01 à S28 + Films + Bonus' grabbed from season 1's
        # search: the other seasons go in only when you follow them (monitored
        # or wished); the rest stay in the download, said on the row. specials
        # likewise, unless you placed the pack by hand (#2764)
        wanted = set(show.get("wanted_seasons") or ())
        if want is not None and not by_hand:
            keep = keep_seasons(want, wanted, several)
            for key in [k for k in claimed if k[0] not in keep]:
                info = claimed.pop(key)
                skipped.append({"path": info["path"], "unplaced": True, "not_monitored": True,
                                "why": "season %d isn't monitored or wished, left in the download"
                                       % key[0]})
        # a bonus file that is one of the show's specials by its title ('Extras/
        # Gold Fever.mkv' for S00E12 "Gold Fever") goes in as that special,
        # when specials go in at all (#2857)
        if extras and show.get("specials") and (want is None or by_hand or 0 in keep_seasons(want, wanted, several)):
            from core.video.extras import special_for
            show_title = dl.get("title") or _pack_ctx(dl).get("title")
            for x in list(extras):
                n = special_for(x.get("path"), show["specials"], show_title)
                if n is not None and (0, n) not in claimed:
                    claimed[(0, n)] = {"path": x["path"], "size_bytes": x.get("size_bytes"), "named": False}
                    extras.remove(x)
                    logger.info("pack %s: %s is special S00E%02d by its title", dl.get("id"),
                                os.path.basename(x["path"]), n)
        # a file named like the show ('Show (2019) - 12') is never a movie
        show_key = _title_key(dl.get("title") or _pack_ctx(dl).get("title"))
        for m in [m for m in movies if show_key and _title_key(m.get("title")) == show_key]:
            movies.remove(m)
            skipped.append({"path": m["path"], "why": "named like the show, but no episode "
                            "number could be read", "unplaced": True})
        # #706/#708: on the music side a staged file that silently failed to match
        # produced "download it, stage it, never claim it, re-add to the wishlist" —
        # a loop nobody could diagnose from logs. Every skip says why, at INFO.
        for s in skipped:
            logger.info("pack %s: skipped %s — %s", dl.get("id"),
                        os.path.basename(s["path"]), s["why"])
        if not claimed and not movies:
            checked = "%d file%s checked" % (len(skipped) + len(extras),
                                             "" if len(skipped) + len(extras) == 1 else "s")
            if want is None and _only_season_missing(skipped):
                return {"status": "import_failed", "progress": 100.0,
                        "error": "The files in this pack have a number but no season (%s). "
                                 "Place it again and fill in the season" % checked}
            return {"status": "import_failed", "progress": 100.0,
                    "error": "Nothing in this pack looked like an episode (%s)" % checked}

        # Settings + fs for the per-episode subtitle fetch above (loaded once
        # per pack; the organize closure keeps its own copies).
        try:
            from core.video import organization as _pack_org
            _pack_settings = _pack_org.load(db)
        except Exception:  # noqa: BLE001
            from core.video import organization as _pack_org_fallback
            _pack_settings = _pack_org_fallback.default_settings()
        try:
            from core.video.importer import real_fs as _pack_real_fs
            _pack_fs = _pack_real_fs()
        except Exception:  # noqa: BLE001
            _pack_fs = None

        imported, failed = [], []
        for (season, episode), info in sorted(claimed.items()):
            ep_dl = _episode_row(dl, season, episode, info["path"], info.get("size_bytes"))
            try:
                # No dest pre-persist: the episodes share the pack row, and a
                # crash mid-pack re-drives cleanly via already_placed.
                patch = organize(ep_dl, info["path"], _pre_persist_dest=False)
            except Exception:   # noqa: BLE001 - one bad episode must not abandon the rest
                logger.exception("pack %s: S%02dE%02d import raised", dl.get("id"), season, episode)
                failed.append((season, episode, "the import raised"))
                continue
            if patch.get("status") != "completed":
                failed.append((season, episode, patch.get("error") or "import refused"))
                logger.info("pack %s: S%02dE%02d not imported — %s", dl.get("id"),
                            season, episode, patch.get("error") or "import refused")
                continue
            imported.append((season, episode, patch))
            child_id = _record_pack_episode(db, ep_dl, patch)
            if child_id:
                # The episode row is persisted — now reclaim the pack copy.
                _reclaim_source(patch.get("_cleanup_source"))
                # Per-episode subtitles with durable wanted rows: key on the
                # child's OWN download id (not the pack id), so each episode
                # gets its own row set and Phase 2's retry loop can pick up
                # misses. Best-effort like the single-file path.
                if _pack_settings.get("download_subtitles") and _pack_fs is not None:
                    try:
                        child_dl = {k: v for k, v in ep_dl.items()
                                    if k != "pack_episode"}
                        child_dl["id"] = child_id
                        write_subtitles_for(db, child_dl, patch.get("dest_path"),
                                            _pack_settings, _pack_fs)
                    except Exception:  # noqa: BLE001 - subtitles never break imports
                        logger.exception("pack %s: S%02dE%02d subtitle fetch failed",
                                         dl.get("id"), season, episode)
            # Per EPISODE, not per pack: the row that just landed is the only one this
            # file satisfies, and a below-cutoff episode still keeps its row so the
            # upgrade-until-cutoff sweep can better it later.
            _wishlist_obtained(db, ep_dl, patch)

        # the movies and extras a show pack carries (#2764): each movie is
        # looked up and filed as a movie, each extra goes in the show's folder
        placed_movies, needs_hand, lookups = [], [], 0
        for m in movies:
            if m.get("year") and lookups >= MAX_PACK_MOVIE_LOOKUPS:
                skipped.append({"path": m["path"], "unplaced": True,
                                "why": "more movies than one pack looks up (%d); place it by hand"
                                       % MAX_PACK_MOVIE_LOOKUPS})
                continue
            lookups += 1 if m.get("year") else 0
            res = _import_pack_movie(db, organize, dl, m)
            (placed_movies if res.get("placed") else needs_hand).append(res)
        placed_extras, not_placed = _place_pack_extras(
            dl, extras, [p for _s, _e, p in imported], _pack_settings, _pack_fs)

        if not imported and not placed_movies:
            return {"status": "import_failed", "progress": 100.0,
                    "error": ("The pack held %d episode%s but none could be imported (%s)"
                              % (len(claimed), "" if len(claimed) == 1 else "s",
                                 failed[0][2] if failed else "no reason given"))
                    if claimed else
                    ("Nothing in this pack could be placed: %s"
                     % "; ".join("%s (%s)" % (os.path.basename(n["file"]), n["why"])
                                 for n in needs_hand[:3])),
                    "import_note": _pack_note(imported, failed, placed_movies, needs_hand,
                                              placed_extras, not_placed, skipped)}
        logger.info("pack %s: imported %d of %d episode%s%s", dl.get("id"), len(imported),
                    len(claimed), "" if len(claimed) == 1 else "s",
                    "" if not failed else " (%d refused)" % len(failed))
        # The pack row is the batch: it reports the outcome and points at the first
        # episode. The episodes NOT in this pack keep their wishlist rows untouched,
        # so the ordinary hourly drain chases them — one click never becomes twenty
        # immediate searches.
        first = imported[0][2] if imported else placed_movies[0]
        return {"status": "completed", "progress": 100.0,
                "dest_path": first.get("dest_path") or first.get("dest"),
                "_pack_imported": len(imported) + len(placed_movies),
                "_pack_failed": len(failed),
                # what went where, for the download row (#2764)
                "import_note": _pack_note(imported, failed, placed_movies, needs_hand,
                                          placed_extras, not_placed, skipped),
                # video files the pack held but placed nowhere (no episode number,
                # another season, a movie waiting on a hand, an extra with no
                # home): Remove Completed must not delete those
                "_pack_unplaced": sum(1 for s in skipped if s.get("unplaced"))
                + len(needs_hand) + len(not_placed)}

    return import_pack


# TMDB lookups one pack may make for the movies it carries (#2764): each is a
# network call on the monitor's tick
MAX_PACK_MOVIE_LOOKUPS = 6


def _title_key(title) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(title or "").lower())


def _pack_show_context(db, dl) -> dict:
    """what the library knows about a pack's show: {air_dates, absolute_map}
    from its episode list (a daily show's files are named by date, an
    anime's by absolute number) and {wanted_seasons}: the seasons you follow,
    monitored in the library or with an episode on the wishlist. {} when the
    show isn't known; never raises"""
    out = {"air_dates": {}, "absolute_map": {}, "wanted_seasons": set(), "anime": False,
           "specials": [], "numbering": None}
    try:
        _kind, tmdb_id, _s, _e, _ctx = _wishlist_ids(db, dl)
        tmdb_id = _as_int(tmdb_id)
        if not tmdb_id or not hasattr(db, "_get_connection"):
            return out
        conn = db._get_connection()
        try:
            found = conn.execute("SELECT id, series_type FROM shows WHERE tmdb_id = ? ORDER BY id",
                                 (tmdb_id,)).fetchall()
            shows = [r[0] for r in found]
            out["anime"] = any(str(r[1] or "").lower() == "anime" for r in found)
            n = 0
            if shows:
                first = shows[0]
                library = {}
                # counted the way db.episode_absolute_number counts
                for s, e, air, title, has_file in conn.execute(
                        "SELECT season_number, episode_number, air_date, title, has_file FROM episodes "
                        "WHERE show_id = ? AND episode_number IS NOT NULL "
                        "ORDER BY season_number, episode_number", (first,)):
                    library[(s, e)] = (air, title)
                    if air:
                        out["air_dates"].setdefault(str(air)[:10], (s, e))
                    if s == 0 and title and not has_file:
                        # the specials an unnumbered bonus file may be (#2857)
                        out["specials"].append({"episode_number": e, "title": title})
                    if s and s > 0:
                        n += 1
                        out["absolute_map"][n] = (s, e)
                # packs numbered by another order (#2861)
                from core.video.pack_numbering import translation
                row = conn.execute("SELECT pack_numbering FROM shows WHERE id = ?", (first,)).fetchone()
                out["numbering"] = translation(row[0], library) if row and row[0] else None
                from core.video.season_order import current
                order = current(db, tmdb_id, conn)
                if order:
                    # kept in another season order (#3224): its packs are
                    # numbered as they are released, not as they are filed
                    out["numbering"] = out["numbering"] or order.release_map()
                    out["absolute_map"] = {n: r.here for r in order.rows if (n := order.absolute(r.here))}
                marks = ",".join("?" * len(shows))
                out["wanted_seasons"] |= {int(r[0]) for r in conn.execute(
                    "SELECT se.season_number FROM seasons se JOIN shows sh ON sh.id = se.show_id "
                    "WHERE sh.monitored = 1 AND se.monitored = 1 AND se.show_id IN (%s)" % marks,
                    shows)}
            # still wanted, by whoever started the grab
            sql = ("SELECT DISTINCT season_number FROM video_wishlist WHERE kind = 'episode' "
                   "AND tmdb_id = ? AND season_number IS NOT NULL AND status != 'downloaded'")
            args = [tmdb_id]
            if dl.get("profile_id") is not None:
                sql += " AND profile_id = ?"
                args.append(int(dl["profile_id"]))
            out["wanted_seasons"] |= {int(r[0]) for r in conn.execute(sql, args)}
        finally:
            conn.close()
    except Exception:   # noqa: BLE001 - without it the pack keeps to its own season
        logger.debug("pack show context failed for %s", dl.get("id"), exc_info=True)
    return out


def _read_pack(db, dl, files, show, *, want=None, root=None, by_hand=False) -> dict:
    """map_pack with what is known of the show. a show the library doesn't
    have yet has no episode list there, so when a file stays unread its list
    is asked from TMDB, and the pack is read again (#3010). ``by_hand`` with a
    season: you said which one, so when nothing else reads, a number counts
    within it"""
    from core.video.season_pack import map_pack
    # absolute numbers are an anime's naming. a pack that names its
    # episodes SxxEyy is read by those: a small number in a movie's or a
    # special's name ('Show 2 (2003)') is not episode 2 (#2764)
    by_name = _any_sxxeyy(files)

    def read(known):
        use_absolute = known.get("anime") or not by_name
        return map_pack(files, want_season=want, root=root,
                        air_dates=known.get("air_dates") or None,
                        absolute_map=(known.get("absolute_map") or None) if use_absolute else None,
                        numbering=known.get("numbering") or None)

    out = read(show)
    if by_name or not (out.get("movies") or any(s.get("unplaced") for s in out["skipped"])):
        return out
    if not show.get("absolute_map"):
        listed = _tmdb_episode_list(db, dl, files)
        if listed:
            show = {**show, **listed}
            out = read(show)
    if by_hand and want is not None and not out["claimed"]:
        size = _season_size(db, dl, show, want)
        within = read({**show, "absolute_map": {n: (want, n) for n in range(1, size + 1)}}) if size else {}
        if within.get("claimed"):
            return within
    return out


def _season_size(db, dl, show, season) -> int:
    """how many episodes a season has, by the show's list or TMDB. 0 when
    neither knows"""
    known = sum(1 for s, _e in (show.get("absolute_map") or {}).values() if s == season)
    if known:
        return known
    try:
        _kind, tmdb_id, _s, _e, _ctx = _wishlist_ids(db, dl)
        if not _as_int(tmdb_id):
            return 0
        from core.video.enrichment.engine import get_video_enrichment_engine
        got = get_video_enrichment_engine().tmdb_season(_as_int(tmdb_id), season) or {}
        return max([_as_int(e.get("episode_number")) or 0 for e in got.get("episodes") or []], default=0)
    except Exception:   # noqa: BLE001 - then the pack stays as it was read
        logger.debug("season size lookup failed for %s", dl.get("id"), exc_info=True)
        return 0


def read_names(db, dl, files, *, want=None) -> dict:
    """{(season, episode): the file} for a show's files known only by name (a
    folder of soulseek transfers), read the way a finished pack is"""
    clean = [{"path": str(f.get("filename") or "").replace("\\", "/"),
              "size_bytes": f.get("size") or None, "file": f} for f in files or []]
    by_path = {c["path"]: c["file"] for c in clean}
    out = _read_pack(db, dl, clean, _pack_show_context(db, dl), want=want, by_hand=True)
    return {key: by_path[info["path"]] for key, info in sorted(out["claimed"].items())}


def _tmdb_episode_list(db, dl, files) -> dict:
    """{air_dates, absolute_map} of a show that isn't in the library, from
    TMDB. only where a number alone can say the episode: the show has one
    season, or it's an anime, whose files count through every season. and for
    files named by date. {} otherwise; never raises"""
    try:
        _kind, tmdb_id, _s, _e, _ctx = _wishlist_ids(db, dl)
        tmdb_id = _as_int(tmdb_id)
        if not tmdb_id:
            return {}
        from core.video.enrichment.engine import get_video_enrichment_engine
        engine = get_video_enrichment_engine()
        detail = engine.tmdb_detail("show", tmdb_id) or {}
        seasons = sorted({n for n in (_as_int(s.get("season_number"))
                                      for s in detail.get("seasons") or []) if n and n > 0})
        if not seasons:
            return {}
        counts_through = len(seasons) == 1
        if not counts_through and hasattr(db, "show_type_hint"):
            from core.video.anime_hint import ensure_show_type_hint
            counts_through = ensure_show_type_hint(db, tmdb_id) == "anime"
        if not counts_through and not _any_dated(files):
            return {}
        out = {"air_dates": {}, "absolute_map": {}}
        n = 0
        for season in seasons:
            got = engine.tmdb_season(tmdb_id, season)
            if not got:
                # a season missing from the count would shift every one after it
                counts_through = False
                continue
            for ep in sorted(got.get("episodes") or [], key=lambda e: _as_int(e.get("episode_number")) or 0):
                number = _as_int(ep.get("episode_number"))
                if not number:
                    continue
                n += 1
                out["absolute_map"][n] = (season, number)
                if ep.get("air_date"):
                    out["air_dates"].setdefault(str(ep["air_date"])[:10], (season, number))
        if not counts_through:
            out["absolute_map"] = {}
        logger.info("pack %s: read by TMDB's episode list, %d season(s)", dl.get("id"), len(seasons))
        return out
    except Exception:   # noqa: BLE001 - without it the pack is read by its names alone
        logger.warning("pack %s: TMDB's episode list couldn't be read", dl.get("id"), exc_info=True)
        return {}


def _any_dated(files) -> bool:
    """is any file in the pack named by its air date ('Show.2026.07.08')"""
    from core.video.release_parse import parse_release
    return any(parse_release(os.path.basename(str((f or {}).get("path") or ""))).get("air_date")
               for f in files or [])


def _only_season_missing(skipped) -> bool:
    """would the files a pack left out be episodes if only their season were
    known? (#3010)"""
    from core.video.season_pack import episode_keys_for
    return any(s.get("unplaced") and episode_keys_for(s["path"], want_season=1) for s in skipped)


def _any_sxxeyy(files) -> bool:
    """does any file in the pack name its episode as SxxEyy (or 1x02). 'S2 - 05'
    doesn't count: the rest of such a pack can still go by absolute numbers"""
    from core.video.release_parse import parse_release
    for f in files or []:
        p = parse_release(os.path.basename(str((f or {}).get("path") or "")))
        if p.get("season") is not None and p.get("episode") is not None and not p.get("dash_episode"):
            return True
    return False


def _names_several_seasons(dl) -> bool:
    """the release's name covers several seasons ('S01 à S28', 'Saisons 1 à 5',
    COMPLETE): then the pack is imported whole, whatever season was asked"""
    try:
        from core.video.release_parse import parse_release
        p = parse_release(dl.get("release_title") or "")
        return bool(p.get("is_series_pack")) or (
            p.get("season_end") is not None and p.get("season") is not None
            and int(p["season_end"]) > int(p["season"]))
    except Exception:   # noqa: BLE001 - the asked season stands
        return False


def _pack_movie_lookup(title, year):
    """{tmdb_id, title, year} of the one TMDB movie a pack file names, or None
    when TMDB isn't set up or no single result is that title and year (the
    match guard's rule: same name, year within one). Tests swap this."""
    from core.video.enrichment.engine import get_video_enrichment_engine
    eng = get_video_enrichment_engine()
    w = eng.workers.get("tmdb")
    if not w or not getattr(w, "enabled", False):
        raise LookupError("TMDB isn't set up, so the movie couldn't be looked up")
    tmdb_id, _overview = w.client.search_pick("movie", title, year)
    if not tmdb_id:
        return None
    ident = eng.title_identity("movie", tmdb_id) or {}
    return {"tmdb_id": tmdb_id, "title": ident.get("name") or title,
            "year": ident.get("year") or year}


def _pack_movie_target(db, tmdb_id, title):
    """the library folder a pack's movie files into: its own library by the
    rules, else the movies folder"""
    try:
        from api.video.downloads import _target_for
        got = _target_for(db, "movie", {"media_id": tmdb_id, "media_source": "tmdb",
                                        "title": title})
        if got:
            return got
    except Exception:   # noqa: BLE001 - the plain movies folder still works
        logger.debug("pack movie target failed for %s", tmdb_id, exc_info=True)
    return str(db.get_setting("movies_path") or "")


def _hand_row(db, dl, m, why):
    """a pack's movie that couldn't be matched goes to Needs a hand as its
    own row, the file left where it is, so it can be placed as a movie"""
    base = os.path.basename(m["path"])
    try:
        # once per file: a re-drive after a crash, or the pack placed again
        # from Needs a hand, finds the row it already made
        for row in (db.get_import_failed_video_downloads() or []):
            if str(row.get("dest_path") or "") == str(m["path"]) \
                    and str(row.get("kind") or "") == "movie":
                return row.get("id")
    except Exception:   # noqa: BLE001 - a read that fails makes the row, as before
        logger.debug("pack: needs-a-hand lookup failed", exc_info=True)
    try:
        child = db.add_video_download({
            "kind": "movie", "title": m.get("title") or base, "year": m.get("year"),
            "release_title": base, "filename": base, "source": dl.get("source"),
            "size_bytes": int(m.get("size_bytes") or 0), "status": "import_failed",
            "attempts": 0, "profile_id": dl.get("profile_id"),
            "search_ctx": json.dumps({"scope": "movie", "title": m.get("title"),
                                      "year": m.get("year"), "from_pack": dl.get("id")})})
        db.update_video_download(child, dest_path=m["path"], progress=100.0, error=why,
                                 completed_at=_now())
        return child
    except Exception:   # noqa: BLE001 - the pack note still names the file
        logger.exception("pack: couldn't park %s for a hand", base)
        return None


# the show row's fields a pack's movie must not carry (#2764): the pack's id,
# its tv quality profile, its library and its download-client job
_SHOW_ONLY_KEYS = frozenset({"id", "quality_profile_id", "video_library_id", "client_ref",
                             "client_id", "routing_key", "candidates", "tried_queries",
                             "tried_files", "target_dir"})


def _movie_profile_id(db):
    """the quality profile a movie gets by default: the movie kind's default,
    else None (the Default)"""
    try:
        from core.video.quality_profile import kind_default_id
        return kind_default_id(db, "movie")
    except Exception:   # noqa: BLE001
        return None


def _import_pack_movie(db, organize, dl, m):
    """file one movie from a show pack: TMDB names it (a confident match
    only), then the ordinary movie import places it with the movie naming
    and library. Anything short of that parks it in Needs a hand."""
    base = os.path.basename(m["path"])
    out = {"file": m["path"], "title": m.get("title"), "year": m.get("year")}
    if not m.get("year"):
        why = "looks like a movie, but its name has no year to look it up by"
    else:
        try:
            hit = _pack_movie_lookup(m.get("title"), m.get("year"))
            why = None if hit else ("no single TMDB movie is '%s' (%s)" % (m.get("title"), m.get("year")))
        except Exception as e:   # noqa: BLE001 - TMDB down is a hand, not a crash
            hit, why = None, str(e) or "the TMDB lookup failed"
        if hit:
            ctx = {"scope": "movie", "title": hit["title"], "year": hit["year"],
                   "from_pack": dl.get("id")}
            # a movie of its own, not the show's row: the movie default
            # quality profile, no tv library, no client job, no pack id
            mdl = {k: v for k, v in dl.items() if k not in _SHOW_ONLY_KEYS}
            mdl.update({"kind": "movie", "title": hit["title"], "year": hit["year"],
                        "media_id": str(hit["tmdb_id"]), "media_source": "tmdb",
                        "release_title": base, "filename": base, "poster_url": None,
                        "size_bytes": int(m.get("size_bytes") or 0), "video_library_id": None,
                        "quality_profile_id": _movie_profile_id(db),
                        "target_dir": _pack_movie_target(db, hit["tmdb_id"], hit["title"]),
                        "search_ctx": json.dumps(ctx), "pack_episode": True})
            try:
                patch = organize(mdl, m["path"], _pre_persist_dest=False)
            except Exception:   # noqa: BLE001 - one movie must not sink the pack
                logger.exception("pack %s: movie %s import raised", dl.get("id"), base)
                patch = {"status": "import_failed", "error": "the import raised"}
            if patch.get("status") == "completed":
                child = _record_pack_episode(db, mdl, patch)
                if child:
                    _reclaim_source(patch.get("_cleanup_source"))
                _wishlist_obtained(db, mdl, patch)
                logger.info("pack %s: %s filed as the movie %s (%s)", dl.get("id"), base,
                            hit["title"], hit["year"])
                return {**out, "placed": True, "title": hit["title"], "year": hit["year"],
                        "tmdb_id": hit["tmdb_id"], "dest": patch.get("dest_path"),
                        "dest_path": patch.get("dest_path")}
            why = "matched %s (%s) but the import refused it: %s" % (
                hit["title"], hit["year"], patch.get("error") or "no reason given")
    logger.info("pack %s: %s needs a hand: %s", dl.get("id"), base, why)
    _hand_row(db, dl, m, why)
    return {**out, "placed": False, "why": why}


_SEASON_DIR = re.compile(
    r"(?i)^(?:season|saison|staffel|temporada|stagione|series|specials)\b|^s\d{1,3}$")


def _show_dir_of(episode_paths) -> str | None:
    """the show's own folder, read off where its episodes landed: their
    folder, or the one above it when that is a season folder"""
    for p in episode_paths:
        d = os.path.dirname(str(p or ""))
        if not d:
            continue
        return os.path.dirname(d) if _SEASON_DIR.search(os.path.basename(d)) else d
    return None


def _place_pack_extras(dl, extras, patches, settings, fs):
    """put a show pack's extras (featurettes, bonus ...) in the show's extras
    folders, the names Plex and Jellyfin read (#2764). A torrent's extra is
    hardlinked like its episodes. Returns (placed, not placed)."""
    placed, not_placed = [], []
    if not extras:
        return placed, not_placed
    show_dir = _show_dir_of([p.get("dest_path") for p in patches])
    if not show_dir or fs is None:
        for x in extras:
            not_placed.append({"file": x["path"], "why": "no episode of the show went in, so "
                               "there was no show folder to put it in"})
        return placed, not_placed
    settings = settings or {}
    is_torrent = str(dl.get("source") or "").lower() == "torrent"
    taken = set()
    for x in extras:
        dest = _free_extra_name(os.path.join(show_dir, x["folder"], os.path.basename(x["path"])),
                                x["path"], taken)
        try:
            if dest is None:
                not_placed.append({"file": x["path"], "why": "another extra by that name is "
                                   "already in the show's folder"})
                continue
            taken.add(dest)
            if os.path.exists(dest):
                placed.append({"file": x["path"], "dest": dest})    # this one, placed before
                continue
            fs.makedirs(os.path.dirname(dest))
            if is_torrent and settings.get("torrent_hardlinks", True) and hasattr(fs, "link"):
                try:
                    fs.link(x["path"], dest)
                except OSError:
                    fs.copy(x["path"], dest)
            elif settings.get("transfer_mode") == "move" and not is_torrent:
                fs.move(x["path"], dest)
            else:
                fs.copy(x["path"], dest)
            placed.append({"file": x["path"], "dest": dest})
        except Exception as e:   # noqa: BLE001 - an extra never sinks the pack
            logger.info("pack %s: extra %s not placed (%s)", dl.get("id"),
                        os.path.basename(x["path"]), e)
            not_placed.append({"file": x["path"], "why": str(e) or "the copy failed"})
    if placed:
        logger.info("pack %s: %d extra(s) placed in %s", dl.get("id"), len(placed), show_dir)
    return placed, not_placed


def _same_bytes(a, b) -> bool:
    try:
        if os.path.samefile(a, b):
            return True
        return os.path.getsize(a) == os.path.getsize(b)
    except OSError:
        return False


def _free_extra_name(dest, src, taken):
    """where an extra goes: its own name, or 'name (2)'... when another
    extra (two seasons' 'Making of.mkv') has it. the same file placed by an
    earlier run keeps its name. None when no free name is found"""
    stem, ext = os.path.splitext(dest)
    for n in range(1, 50):
        cand = dest if n == 1 else "%s (%d)%s" % (stem, n, ext)
        if cand in taken:
            continue
        if not os.path.exists(cand) or _same_bytes(src, cand):
            return cand
    return None


def _pack_note(imported, failed, movies, needs_hand, extras, not_placed, skipped=()) -> str:
    """the pack row's note: what went where (#2764) and how (#2763)"""
    transfers = set()
    for _s, _e, p in imported:
        try:
            transfers.add(json.loads(p.get("import_note") or "{}").get("transfer"))
        except (TypeError, ValueError):
            pass
    transfers.discard(None)
    note = {"pack": {
        "episodes": sum(1 for s, _e, _p in imported if s != 0),
        "specials": sum(1 for s, _e, _p in imported if s == 0),
        "failed": len(failed),
        "movies": [{"file": m["file"], "title": m.get("title"), "year": m.get("year"),
                    "dest": m.get("dest")} for m in movies],
        "extras": extras,
        "needs_hand": [{"file": n["file"], "why": n.get("why")} for n in needs_hand],
        # video files left in the download on purpose: a season you don't
        # follow, a run of unnumbered files, movies past the lookup cap
        "not_placed": list(not_placed) + [{"file": k["path"], "why": k["why"]}
                                          for k in (skipped or ()) if k.get("unplaced")]}}
    if len(transfers) == 1:
        note["transfer"] = transfers.pop()
        note["transfer_note"] = {"hardlink": "Hardlinked: the torrent and the library share each "
                                             "file on disk, so the pack takes the space once.",
                                 "copy": "Copied into the library.",
                                 "move": "Moved into the library."}.get(note["transfer"], "")
    return json.dumps(note)


def _media_ids(db, dl):
    """(tmdb_id, imdb_id) for a download's title — taken directly when it was grabbed
    from TMDB, or looked up from the LIBRARY row for an owned re-grab (whose ``media_id``
    is the library id, not a TMDB id). (None, None) when it can't be resolved."""
    dl = dl or {}
    mid = dl.get("media_id")
    if not mid:
        return (None, None)
    src = str(dl.get("media_source") or "").lower()
    if src == "tmdb":
        try:
            return (int(mid), None)
        except (TypeError, ValueError):
            return (None, None)
    if src == "library" and db is not None:
        try:
            kind = "movie" if str(dl.get("kind") or "").lower() == "movie" else "show"
            return db.media_tmdb_id(kind, mid)
        except Exception:   # noqa: BLE001
            return (None, None)
    return (None, None)


_ID_TOKENS = {"tmdb_id": ("$tmdbid", "${tmdbid}"), "imdb_id": ("$imdbid", "${imdbid}"),
              "tvdb_id": ("$tvdbid", "${tvdbid}")}


def template_ids(db, dl, settings, *, tmdb_lookup=None):
    """{tmdb_id, imdb_id, tvdb_id, year} for the naming template's id tokens and
    its $year -- an episode's are its show's (the show's first-air year). The
    library row answers first (by row id for a library re-grab, by TMDB id
    otherwise); TMDB is asked, once, only when the template uses an id or the
    year the library doesn't have. Never raises; a value that can't be found
    is None and renders empty.

    The year is for NAMING: a grab's own context has none for a show not in
    the library yet, or for a repair grab, and the importer only falls back to
    this one when the grab carried none.

    ``tmdb_lookup(kind, tmdb_id) -> detail`` is injectable for tests; the
    default is the enrichment engine's full TMDB detail."""
    out = {"tmdb_id": None, "imdb_id": None, "tvdb_id": None, "year": None}
    try:
        dl = dl or {}
        kind = "movie" if str(dl.get("kind") or "").lower() == "movie" else "show"
        if str(dl.get("kind") or "").lower() == "youtube" or not dl.get("media_id"):
            return out
        src = str(dl.get("media_source") or "").lower()
        if src == "library":
            out.update(db.video_external_ids(kind, media_id=dl.get("media_id")))
            out["year"] = db.video_title_year(kind, media_id=dl.get("media_id"))
        elif src == "tmdb":
            out["tmdb_id"] = int(dl.get("media_id"))
            found = db.video_external_ids(kind, tmdb_id=out["tmdb_id"])
            out.update({k: v for k, v in found.items() if v})
            out["year"] = db.video_title_year(kind, tmdb_id=out["tmdb_id"])
        else:
            return out
        if kind == "movie":
            out["tvdb_id"] = None
        # every template it may be named by, a library's own included (#2466)
        from core.video.organization import templates_in_use
        tmpl = " ".join(templates_in_use(settings, kind))
        wanted = [k for k, toks in _ID_TOKENS.items()
                  if any(t in tmpl for t in toks) and not (kind == "movie" and k == "tvdb_id")]
        if any(t in tmpl for t in ("$year", "${year}")):
            wanted.append("year")
        if out["tmdb_id"] and any(out[k] is None for k in wanted):
            lookup = tmdb_lookup
            if lookup is None:
                from core.video.enrichment.engine import get_video_enrichment_engine
                lookup = get_video_enrichment_engine().tmdb_full_detail
            d = lookup(kind, out["tmdb_id"]) or {}
            for k in wanted:
                if out[k] is None and d.get(k):
                    out[k] = d.get(k)
    except Exception:   # noqa: BLE001 - an id is a naming nicety, never a blocker
        logger.debug("template id resolution failed", exc_info=True)
    return out


def naming_series_type(db, dl, settings):
    """the routing series type of the show a download belongs to, when it
    decides the name: only while an anime episode template is set, so a
    library without one asks nothing. None for a movie or an unknown show."""
    from core.video.organization import LIBRARY_NAMING_KEY
    own_anime = any((lib.get("templates") or {}).get("anime_episode_template")
                    for lib in (settings or {}).get(LIBRARY_NAMING_KEY) or [])
    if not str((settings or {}).get("anime_episode_template") or "").strip() and not own_anime:
        return None
    dl = dl or {}
    if str(dl.get("kind") or "").lower() in ("movie", "youtube"):
        return None
    try:
        tmdb_id, _imdb = _media_ids(db, dl)
        if tmdb_id is not None:
            return db.routing_series_type(tmdb_id=tmdb_id)
        if str(dl.get("media_source") or "").lower() == "library" and dl.get("media_id"):
            return db.routing_series_type(library_id=dl.get("media_id"))
    except Exception:   # noqa: BLE001 - a name is never a reason to fail an import
        logger.debug("naming series type failed", exc_info=True)
    return None


def absolute_lookup(db, ids, settings, dl=None):
    """``absolute_of`` for plan_import: an episode's absolute number from the
    show's episode list, by the show's TMDB id in ``ids`` (template_ids).
    None when the episode template has no $absolute, or there's no id to
    look it up by, so a library that doesn't name by it asks nothing.

    it counts on the show row the file is named by (a library re-grab's own
    row, else episode_naming_show_id), the row mass rename and the naming
    check count on, so a show on two servers gets one number either way."""
    from core.video.organization import templates_in_use
    tmpl = " ".join(templates_in_use(settings, "episode"))
    tmdb_id = (ids or {}).get("tmdb_id")
    if not tmdb_id or ("$absolute" not in tmpl and "${absolute}" not in tmpl):
        return None
    dl = dl or {}
    own_row = None
    if str(dl.get("media_source") or "").lower() == "library" \
            and str(dl.get("kind") or "").lower() != "movie":
        try:
            own_row = int(dl.get("media_id"))
        except (TypeError, ValueError):
            own_row = None

    def look(season, episode):
        row = own_row if own_row is not None else \
            db.episode_naming_show_id(tmdb_id, season, episode)
        return db.episode_absolute_number(tmdb_id, season, episode, show_id=row)
    return look


def write_sidecars(db, dl, dest_path, settings, fs):
    """Best-effort: fetch full TMDB metadata for the imported title (resolving a library
    re-grab's id when needed) and write NFO + the artwork set next to it — movie folder,
    or the show root for an episode. Uses the detail's ABSOLUTE image URLs (the download
    row's poster is an internal/relative path, not fetchable). Never raises. Shared by
    the monitor and the manual-import endpoint."""
    try:
        from core.video import sidecars
        kind = str(dl.get("kind") or "").lower()
        if kind == "youtube":
            return
        scope = "movie" if kind == "movie" else "episode"
        tmdb_id, _imdb = _media_ids(db, dl)
        detail = None
        if tmdb_id is not None:
            try:
                from core.video.enrichment.engine import get_video_enrichment_engine
                # full_detail (not tmdb_detail) so OWNED titles don't redirect — sidecars
                # need the raw metadata + absolute image URLs regardless of ownership.
                d = get_video_enrichment_engine().tmdb_full_detail(
                    "movie" if scope == "movie" else "show", tmdb_id)
                if isinstance(d, dict):
                    detail = d
            except Exception:   # noqa: BLE001 - a metadata fetch hiccup → skip, don't fail
                detail = None
        sidecars.write_for(dest_path, scope, (detail or {}).get("poster_url"), detail, settings, fs)
    except Exception:   # noqa: BLE001 - sidecars are a nice-to-have, never fatal
        logger.exception("sidecar write failed for download %s", (dl or {}).get("id"))


def _subtitle_provider_order(db) -> list:
    """The parsed ``subtitle_provider_order`` setting (a JSON list string inside
    the ``organization`` settings blob — the same blob GET /api/video/organization
    serves, so the settings UI's read-only chain renders what the fetcher
    actually uses).

    ``db`` is the contract (read via ``organization.load``); garbage (or a
    missing setting) falls back to ``["opensubtitles"]``. Never raises.
    """
    try:
        from core.video import organization
        from core.video.subtitles import parse_provider_order
        return parse_provider_order(organization.load(db).get("subtitle_provider_order"))
    except Exception:  # noqa: BLE001 - a settings hiccup must not break the fetch
        return ["opensubtitles"]


def _any_provider_configured(provider_order, get_setting) -> bool:
    """True when at least one id in the order resolves to a CONFIGURED provider.

    fetch_subtitle returns None for both "tried and missed" and "nothing was
    configured to try" — a keyless setup must not accumulate phantom attempts
    on wanted rows Phase 2 should retry once a key is added. Never raises.

    Background-only providers (Whisper) don't count: they never run in the
    import hook, so a whisper-only setup must keep rows `wanted`, not `failed`.
    """
    try:
        from core.video.subtitles.providers import get_providers
        providers = get_providers()
    except Exception:  # noqa: BLE001
        return False
    for pid in provider_order or []:
        if not isinstance(pid, str):
            continue
        provider = providers.get(pid)
        if provider is None:
            continue
        if getattr(provider, "background_download_only", False):
            continue
        try:
            if provider.is_configured(get_setting):
                return True
        except Exception:  # noqa: BLE001 - a broken config check reads as unconfigured
            continue
    return False


def _wanted_video_key(db, dl):
    """(video_kind, video_id) keying ``subtitle_wanted`` rows for this download.

    The wanted table addresses LIBRARY items (movies.id / episodes.id) — the same
    rows Phase 4's per-item UI will target — so the real library id is preferred:

    - owned re-grab (media_source='library'): media_id IS the library row id —
      movies.id for movies (direct); shows.id for episodes (resolved to
      episodes.id via the grab's season/episode from search_ctx — the row exists
      because the scanner ingested it when the title was first imported).
    - anything else (fresh TMDB grab, manual import): NO library row exists yet —
      movies/episodes rows are created by the media-server scanner ingest
      (core/video/scanner.py), which only runs after the file lands — so the
      download row itself is the key: ('download', dl id).

    Returns None when neither is available; the fetch then stays fire-and-forget
    (today's behaviour) instead of raising. Never raises.
    """
    try:
        dl = dl or {}
        kind = str(dl.get("kind") or "").lower()
        mid = dl.get("media_id")
        if mid is not None and str(dl.get("media_source") or "").lower() == "library":
            try:
                mid = int(mid)
            except (TypeError, ValueError):
                mid = None
            if mid is not None:
                if kind == "movie":
                    return ("movie", mid)
                # episodes: media_id is the SHOWS row (see _media_ids and the
                # video_download_history joins) — resolve the episode row.
                try:
                    ctx = json.loads(dl.get("search_ctx") or "{}") or {}
                except (ValueError, TypeError):
                    ctx = {}
                if isinstance(ctx, dict) and ctx.get("season") is not None:
                    ep_id = db.episode_id_for(mid, ctx.get("season"), ctx.get("episode"))
                    if ep_id is not None:
                        return ("episode", ep_id)
        # Pack episodes re-use the PACK row's id (_episode_row's transient
        # "pack_episode" marker — verified: _record_pack_episode whitelists
        # its keys, so the marker never hits the DB). Keying on it would make
        # every episode of the pack share ONE ('download', <pack_id>) wanted
        # row set — misses recorded as 'have', attempts conflated across N
        # episodes. The pack importer fetches per episode AFTER _record_pack_episode
        # gives each its own child download row (Phase 2), keyed on the child
        # id — so a pack_episode dict reaching here has no durable key.
        if dl.get("pack_episode"):
            return None
        dl_id = dl.get("id")
        if dl_id is not None:
            return ("download", int(dl_id))
    except Exception:  # noqa: BLE001 - key resolution is best-effort
        pass
    return None


def write_subtitles_for(db, dl, dest_path, settings, fs):
    """Best-effort: download external .srt files next to the imported video for the
    user's preferred languages. The .srt sits NEXT TO the file (so an episode's subs
    land in its Season folder, not the show root).

    Every language gets a durable ``subtitle_wanted`` row FIRST; then the provider
    chain (``fetch_subtitle_detailed``, hash-first scored) is tried per language
    and marks the row 'have', a real miss (a provider was configured and tried)
    marks it 'failed' so Phase 2's retry loop can pick it back up. Rows already
    present for the video only define the language list when the USER set them
    (``user_set=1``, explicit per-video picks) — rows the hook itself
    created on a previous import are residue, not an override, so changing the
    global ``subtitle_langs`` takes effect on re-grab. The language list itself
    comes from ``effective_subtitle_languages``: explicit user_set rows first,
    then the per-movie/per-show ``subtitle_overrides`` table (Phase 3), then
    the global setting. youtube-kind downloads
    are skipped entirely (no wanted rows, no fetch), matching ``write_sidecars``.
    Pack episodes (the transient ``pack_episode`` marker from ``_episode_row``)
    get no key here — the pack importer calls this per episode AFTER
    ``_record_pack_episode`` with the child's own download id (marker removed),
    so each episode gets durable rows keyed on its child row.
    Never raises. Shared by the monitor and the manual-import endpoint.
    """
    try:
        from core.video import subtitles
        from core.video.subtitles.providers import fetch_subtitle_detailed
        from core.video.subtitles.providers.base import SubtitleQuery
        from core.video.subtitles.scoring import opensubtitles_hash

        kind = str((dl or {}).get("kind") or "").lower()
        if kind == "youtube":
            return
        tmdb_id, imdb_id = _media_ids(db, dl)
        identity = {}
        if tmdb_id is not None:
            identity["tmdb_id"] = tmdb_id
        if imdb_id:
            identity["imdb_id"] = imdb_id
        try:
            ctx = json.loads(dl.get("search_ctx") or "{}")
        except (ValueError, TypeError):
            ctx = {}
        if isinstance(ctx, dict) and ctx.get("season") is not None:
            identity["season"] = ctx.get("season")
            identity["episode"] = ctx.get("episode")
            try:
                # a lumped season kept the server's way: the subtitle sites
                # only know its split numbers
                scene = db.scene_number(tmdb_id, ctx.get("season"), ctx.get("episode"))
            except Exception:   # noqa: BLE001
                scene = None
            if scene:
                identity["season"], identity["episode"] = scene
        if not (identity.get("tmdb_id") or identity.get("imdb_id")):
            return

        # Language list precedence: (1) rows the USER set (user_set=1, explicit
        # per-video picks); (2) the Phase 3 per-movie/per-show
        # ``subtitle_overrides`` table (via effective_subtitle_languages); (3)
        # the global subtitle_langs. Rows the hook itself created on a previous
        # import (user_set=0) are residue, not intent — changing
        # subtitle_langs (or the override) must take effect on re-grab, so when
        # no user-set row exists the wanted rows are (re)created for the
        # CURRENT effective languages. Pre-existing user_set=0 rows for
        # languages no longer wanted are left alone (not deleted) — their
        # history stays honest and Phase 2 still sees them.
        key = _wanted_video_key(db, dl)
        rows = []
        if key is not None:
            video_kind, video_id = key
            rows = db.subtitle_get_for_video(video_kind, video_id)
            user_rows = [r for r in rows if r.get("user_set")]
            if user_rows:
                rows = user_rows
            else:
                # One code path for the hook and the worker: the central
                # lookup re-reads the download row from the DB. A caller acting
                # on a different identity than the row carries (the
                # manual-import endpoint applies the user's corrected
                # identity) must persist it onto the row BEFORE calling —
                # otherwise the worker's residue check sees the stale identity
                # and deletes these rows. Falls back to the global list when
                # the show isn't in the library (yet).
                #
                # A transient lookup failure (SubtitleLookupError) reads as
                # UNKNOWN, not "global": still create rows for the global list
                # so the import doesn't lose a fetch to a hiccup. The worker
                # only deletes residue when the set is KNOWN, so these rows
                # are reconciled (not orphaned) once lookups succeed.
                try:
                    langs = subtitles.effective_subtitle_languages(
                        db, video_kind, video_id, settings)
                except subtitles.SubtitleLookupError:
                    langs = subtitles.parse_langs((settings or {}).get("subtitle_langs"))
                variants = subtitles.wanted_variants(langs, settings)
                for lang, v_hi, v_forced in variants:
                    db.subtitle_want(video_kind, video_id, lang, hi=v_hi, forced=v_forced)
                # only the shapes wanted NOW: residue rows from an older
                # language list (or forced rows after the toggle went off)
                # are the worker's to clean up, never fetched here.
                wanted_keys = {(str(lang).lower(), bool(h), bool(f))
                               for lang, h, f in variants}
                rows = [r for r in db.subtitle_get_for_video(video_kind, video_id)
                        if (str(r.get("language") or "").lower(), bool(r.get("hi")),
                            bool(r.get("forced"))) in wanted_keys]
        else:
            # kind=None never touches the DB (no override branch runs), so
            # this can't raise SubtitleLookupError — global list, directly.
            for lang, v_hi, v_forced in subtitles.wanted_variants(
                    subtitles.effective_subtitle_languages(db, None, None, settings),
                    settings):
                rows.append({"language": lang, "hi": int(v_hi), "forced": int(v_forced)})

        provider_order = _subtitle_provider_order(db)
        # Blob-first, top-level fallback: Phase 2 tuning knobs (subtitle_min_score,
        # …) live in the organization blob like their siblings; provider secrets
        # (opensubtitles_api_key, …) live top-level. One get_setting serves both.
        _top_get = getattr(db, "get_setting", None) or (lambda k, d=None: d)
        _blob = settings or {}
        def get_setting(k, d=None):  # noqa: E306
            if k in _blob:
                return _blob[k]
            return _top_get(k, d)
        # A miss when NO provider was configured must not burn attempts: the
        # row stays 'wanted' with attempts untouched so Phase 2 retries it
        # once a key is added. Computed once — config can't change mid-loop.
        tried_any = _any_provider_configured(provider_order, get_setting)
        from core.video.subtitles.worker import _hi_forced_pref
        hi_forced_pref = _hi_forced_pref(get_setting)
        folder = os.path.dirname(str(dest_path or ""))
        try:
            listing = [str(n) for n in (fs.list_dir(folder) or [])]
        except Exception:  # noqa: BLE001
            listing = []
        if not dest_path:
            # No file, no fetch: without a path the query would run blind
            # (threshold skipped) and a sidecar would land in the process CWD.
            # The wanted rows stay for the worker to retry once a path exists.
            return
        # what's already there, bazarr rules: any labeled or detected
        # sidecar (.en.srt, .eng.sdh.srt, an unlabeled movie.srt) and the
        # file's own embedded tracks. probed once per file.
        from core.video.subtitles import existing as existing_subs
        have_tracks = existing_subs.existing_tracks(str(dest_path), get_setting,
                                                    names=listing)
        # Hash once per file, not once per language (two 64KB reads).
        filename = os.path.basename(str(dest_path or "")) or None
        moviehash = None
        if dest_path and os.path.exists(str(dest_path)):
            try:
                moviehash = opensubtitles_hash(str(dest_path))
            except Exception:  # noqa: BLE001 - hash is a bonus, never fatal
                moviehash = None
        for row in rows:
            lang = str(row.get("language") or "en")
            if not subtitles.valid_lang_code(lang):
                # Filesystem boundary: a language code flows into the sidecar
                # filename, so a corrupt/legacy row (e.g. '../../evil' written
                # before parse_langs filtered codes) must never reach
                # srt_name — skip it. The worker's residue check deletes these
                # system rows on its next pass; explicit user picks are kept
                # but never fetched under a corrupt code.
                continue
            hi = bool(row.get("hi"))
            forced = bool(row.get("forced"))
            name = subtitles.srt_name(dest_path, lang, hi=hi, forced=forced)
            if existing_subs.covered(have_tracks, lang, hi=hi, forced=forced):
                # Already there (carried over with the file, or embedded) —
                # truthfully 'have', no fetch needed (and no fetch ran, so no
                # attempt is recorded — attempts measures fetches).
                if key is not None:
                    db.subtitle_mark(video_kind, video_id, lang, "have", hi=hi,
                                     forced=forced, count_attempt=False)
                continue
            # NOTE: no quota gate here — new imports always try (the provider
            # API enforces its own quota as the backstop; a refused download
            # marks the row 'failed' for the worker to retry). The worker's
            # gate is what throttles retries. Quota is bumped via on_download
            # above so the worker sees what the hook spent.
            def _bump(_pid, _db=db):
                # Every successful provider.download() burns real quota — count
                # each one so the Phase 2 worker's daily cap sees what the hook
                # spent (a missing bump would let the worker overshoot it).
                # Quota-exempt providers (Whisper — local transcription) never
                # bump: they consume no network quota.
                from core.video.subtitles.providers import provider_is_quota_exempt
                if provider_is_quota_exempt(_pid):
                    return
                try:
                    _db.subtitle_quota_bump(str(_pid))
                except Exception:  # noqa: BLE001 - quota is accounting, never fatal
                    pass
            # skip_background=True: Whisper's download() is minutes of local
            # CPU transcription — it must never stall the download monitor.
            # The wanted-loop worker (a background thread) runs background
            # providers instead; the hook's miss below leaves the row
            # 'wanted' (attempts untouched) when only deferred providers are
            # configured, so the worker picks it up without backoff delay.
            text, pid, candidate, score = fetch_subtitle_detailed(
                SubtitleQuery(identity=dict(identity), language=lang, hi=hi, forced=forced,
                              filename=filename, moviehash=moviehash,
                              file_path=str(dest_path), hi_forced_pref=hi_forced_pref),
                provider_order, get_setting, on_download=_bump,
                skip_background=True)
            if not text:
                if key is not None and tried_any:
                    db.subtitle_mark(video_kind, video_id, lang, "failed", hi=hi, forced=forced)
                    db.subtitle_log_fetch(video_kind, video_id, lang,
                                          "below_threshold" if (score or 0) > 0 else "miss",
                                          provider="", hi=hi, forced=forced,
                                          candidate_title=getattr(candidate, "title", None),
                                          score=score)
                # nothing configured → the row stays 'wanted', attempts
                # untouched (no phantom attempts for keyless setups)
                continue
            try:
                fs.write_text(os.path.join(folder, name), text)
            except Exception:  # noqa: BLE001 - the fetch SUCCEEDED and burned
                # quota, so this is a real attempt: mark 'failed' WITH the
                # attempt counted, or Phase 2 retries blind and burns quota again.
                logger.exception("subtitle sidecar write failed for %s", name)
                if key is not None:
                    db.subtitle_mark(video_kind, video_id, lang, "failed", hi=hi, forced=forced)
                continue
            # a human subtitle replaces an ai one for the same language
            from core.video.subtitles.worker import _retire_ai
            _retire_ai(db, dest_path, lang, pid, forced)
            if key is not None:
                db.subtitle_mark(video_kind, video_id, lang, "have", hi=hi, forced=forced)
                # the upgrade loop's baseline: without a scored history row
                # it skips the subtitle forever (never upgrades blind).
                db.subtitle_log_fetch(video_kind, video_id, lang, "downloaded",
                                      provider=str(pid or ""),
                                      candidate_title=getattr(candidate, "title", None),
                                      score=score, hi=hi, forced=forced)
                # Just evaluated: the fetch picked the best available candidate,
                # so the Phase 3 upgrade loop must not re-search this row right
                # away — start its re-check cooldown now.
                try:
                    db.subtitle_stamp_upgrade_check(video_kind, video_id, lang,
                                                    hi=hi, forced=forced)
                except Exception:  # noqa: BLE001 - the stamp is hygiene, never fatal
                    pass
    except Exception:  # noqa: BLE001 - subtitle fetch is best-effort, never fatal
        logger.exception("subtitle fetch failed for download %s", (dl or {}).get("id"))


def _walk(root: str):
    for dirpath, _dirs, files in os.walk(str(root or ".")):
        for f in files:
            yield os.path.join(dirpath, f)


# Soulseek logged out (core.soulseek_session): download id -> when its wait
# began. Held rows spend no retry and no stall time; a transfer the logout
# broke is asked for again from the same peer once the login is back.
_login_hold: dict = {}


def _hold_for_soulseek_login(db, dl, transfers) -> bool:
    """True when this slskd row is held for the Soulseek login this tick."""
    from core import soulseek_session
    dl_id = dl.get("id")
    if soulseek_session.is_logged_out():
        started = _login_hold.setdefault(dl_id, time.time())
        if time.time() - started >= soulseek_session.wait_seconds():
            return False          # waited long enough: the normal path takes it
        try:
            # the stall clock holds still while nobody can download anything
            db.update_video_download(dl_id, progress_at=_now())
        except Exception:  # noqa: BLE001 - a missed clock bump is harmless
            logger.debug("video download %s: stall clock hold failed", dl_id)
        return True
    started = _login_hold.pop(dl_id, None)
    if started is None:
        return False
    t = find_transfer(transfers, dl.get("username"), dl.get("filename"))
    if not t or classify_state(t.get("state")) != "failed":
        # it rode out the logout, or slskd forgot it (the normal path checks
        # whether the file landed before it counts that as a miss)
        return False
    again = start_download(dl.get("username"), dl.get("filename"), dl.get("size_bytes") or 0)
    if not again.get("ok"):
        return False              # the normal path retries or fails it
    logger.info("video download %s: Soulseek login back, asked %s again", dl_id, dl.get("username"))
    _misses.pop(dl_id, None)
    try:
        db.update_video_download(dl_id, status="queued", error=None, progress_at=_now())
    except Exception:  # noqa: BLE001
        logger.debug("video download %s: requeue persist failed", dl_id)
    return True


# a client that is asked about its job by client_ref: everything but slskd's
# transfers (friend: a copy from a linked friend's server, core/friends)
CLIENT_SOURCES = ("torrent", "usenet", "friend")
_GIVE_UP_AFTER = 8       # consecutive 'transfer gone, no file' polls before failing it

# #2500: when slskd can't be read (it answers slowly with lots of transfers),
# soulseek rows sit the tick out with their stall clock held, rather than
# reading as gone. past this long blind, the normal checks take over again.
_BLIND_HOLD_SECONDS = 30 * 60
_slskd_blind_since = None


def _slskd_blind(db, rows, now=None) -> bool:
    """True when soulseek rows sit this tick out because slskd couldn't be
    read; holds their stall clock so a slow slskd never reads as a stall."""
    global _slskd_blind_since
    now = time.time() if now is None else now
    if _slskd_blind_since is None:
        _slskd_blind_since = now
        logger.warning("slskd couldn't be read: video soulseek downloads keep their state this tick")
    if now - _slskd_blind_since >= _BLIND_HOLD_SECONDS:
        return False
    for dl in rows:
        try:
            db.update_video_download(dl["id"], progress_at=_now())
        except Exception:  # noqa: BLE001 - a missed clock bump is harmless
            logger.debug("video download %s: stall clock hold failed", dl.get("id"))
    return True
_misses: dict = {}       # download id -> consecutive missing polls
# A usenet job SAB has just been handed first sits as a 'Grabbing' placeholder
# while SAB fetches its NZB (one at a time, so a few grabs queue up), then is in
# neither the queue nor the history while SAB adds its files one by one -- on a
# busy SAB a job with ~80 files took minutes (worst seen 245 s during a storage
# scrub, 121 s without one). Eight 3-second polls ran out first, the row
# failed, SAB downloaded the job anyway, and the wishlist grabbed it again. So
# until the client reports a new usenet job in a real state, misses inside this
# window don't count; each sighting of the placeholder starts the window again.
_NEW_USENET_GRACE = 300  # seconds
_grace: dict = {}        # (download id, client ref) -> window start (monotonic), None once reported
_clock = time.monotonic  # seam for tests
_STALL_TIMEOUT = 1800    # seconds of zero % movement (queued or frozen) before giving up
# NB: the stall clock is NOT kept here any more — it lives on the row as
# `progress_at`. A module dict keyed off process uptime was wiped by every
# restart, so the longer a download had been stuck the less likely it was to be
# caught (see core.video.stall).
_db_provider = None      # set by ensure_started; used by the requery worker thread
_requerying: set = set()  # download ids with a requery thread in flight


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())


def _grace_key(dl):
    ref = str(dl.get("client_ref") or "")
    if not ref:
        return None
    # a usenet job, or a torrent the client took but is still fetching
    # (ref ``tag:...``, #2838): a miss means "still being added"
    if str(dl.get("source") or "") != "usenet" and not (
            str(dl.get("source") or "") == "torrent" and ref.startswith("tag:")):
        return None
    return (dl.get("id"), ref)


def _in_new_job_grace(dl, now) -> bool:
    """True while a usenet row's job is new and the client has not reported it
    yet -- a miss then means 'still being added', not 'gone'."""
    key = _grace_key(dl)
    if key is None:
        return False
    start = _grace.setdefault(key, now)
    return start is not None and now - start < _NEW_USENET_GRACE


def _mark_reported(dl) -> None:
    """The client has reported this job: from now on a miss is a real miss."""
    key = _grace_key(dl)
    if key is not None:
        _grace[key] = None


def _restart_grace(dl, now) -> None:
    """The client is still fetching the job's NZB: the build, and the gap that
    comes with it, is still ahead, so the window starts again."""
    key = _grace_key(dl)
    if key is not None and _grace.get(key, 0) is not None:
        _grace[key] = now


# ── auto-retry ────────────────────────────────────────────────────────────────
def _apply_candidate(db, dl_id, row, cand, rest) -> bool:
    """Start the next candidate download and flip the row back to 'downloading'.
    Returns False if slskd refused to start it."""
    started = start_download(cand.get("username"), cand.get("filename"), cand.get("size_bytes") or 0)
    if not started.get("ok"):
        return False
    tried = []
    try:
        tried = json.loads(row.get("tried_files") or "[]")
    except (ValueError, TypeError):
        tried = []
    tried.append(cand.get("filename"))
    db.update_video_download(
        dl_id, status="downloading", progress=0, error=None, completed_at=None,
        username=cand.get("username"), filename=cand.get("filename"),
        release_title=cand.get("release_title") or cand.get("filename"),
        size_bytes=int(cand.get("size_bytes") or 0), quality_label=cand.get("quality_label"),
        candidates=json.dumps(rest), tried_files=json.dumps(tried),
        attempts=int(row.get("attempts") or 0) + 1)
    _misses.pop(dl_id, None)
    return True


def retry_another_release(db, dl) -> dict:
    """User-facing 'try a DIFFERENT release' (the block-and-retry button — which
    used to call the same-release retry, i.e. re-grab the exact release just
    blocked, and 502 outright on torrent grabs).

    Still-active rows reuse the failure path: next ranked candidate
    (blocklist-filtered) → slskd requery → honest failed-plus-wishlist.
    Already-FAILED rows (auto-retry ran dry — the button's normal case) skip
    straight to a fresh wishlist indexer search for the item: new results,
    blocklist filters the just-blocked release, next best gets grabbed. That
    makes 'retry with another' mean NOW for torrent grabs too, which have no
    slskd candidates to walk."""
    already_failed = (dl.get("status") or "") == "failed"
    if not already_failed:
        _fail_or_retry(db, dl, "Trying another release")
        row = db.get_video_download(dl["id"]) or {}
        if (row.get("status") or "failed") != "failed":
            return {"status": row.get("status"), "wishlist_search": False}
    # Ranked candidates are dry (or were never there) — go around again via the
    # wishlist search machinery, which owns indexer re-search + blocklist.
    kicked = False
    try:
        kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
        if kind == "youtube":
            return {"status": "failed", "wishlist_search": False}
        if tmdb_id:
            if already_failed:
                _wishlist_failed(db, dl)   # make sure the row is back on the wishlist
            kicked = _search_again_now(db, dl)
    except Exception:
        logger.exception("video download %s: wishlist search kick failed", dl.get("id"))
    return {"status": "failed", "wishlist_search": kicked}


def block_and_retry_failed(db) -> dict:
    """Block every failed row's release and grab the next release for each.

    The bulk twin of a row's block-and-retry. Every block lands first, then
    one background thread searches the titles one at a time: a retry per row
    fired at once started a search per row together, which is a flood of
    indexer calls for a list of 40. A title failed twice is searched once
    (the second finds the first's grab in flight and skips)."""
    # an import folder row has no release to block: its file is in the folder (#2129)
    rows = [r for r in (db.failed_video_downloads() or [])
            if str(r.get("kind") or "") != "youtube" and str(r.get("source") or "") != "import"]
    blocked = 0
    for dl in rows:
        if dl.get("username") and dl.get("filename"):
            _blocklist_release(db, dl, "Blocked with retry failed: %s" % (dl.get("error") or "failed"))
            blocked += 1
        _wishlist_failed(db, dl)   # back on the wishlist, so the search finds it

    def run():
        for dl in rows:
            try:
                _search_again_now(db, dl, wait=True)
            except Exception:  # noqa: BLE001 - one title must not stop the rest
                logger.exception("video download %s: block-and-retry search failed", dl.get("id"))

    if rows:
        threading.Thread(target=run, daemon=True, name="video-block-retry-failed").start()
    return {"blocked": blocked, "searching": len(rows)}


def _search_again_now(db, dl, *, wait: bool = False, automatic: bool = False) -> bool:
    """Run the wishlist search for this download's item now, for every profile
    that has it wished. The search ranks under that wish's profile and the
    blocklist drops what already failed, so the next best release is grabbed.

    It used to search profile 1's wishlist only: a show another profile wished
    found no item there, and "retry with another" quietly did nothing."""
    kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
    if kind == "youtube" or not tmdb_id:
        return False
    from core.video.wishlist_search import manual_search
    scope = "movie" if kind == "movie" else ("episode" if en is not None else "show")
    try:
        profiles = db.wishlist_profiles_for_media(
            kind, int(tmdb_id), season_number=sn, episode_number=en,
            **_wishlist_scope(db, dl, kind, tmdb_id))
    except Exception:  # noqa: BLE001 - fall back to the default profile
        profiles = []
    # the in-flight key is per item, not per profile, so a second profile's
    # search is skipped while the first runs: one grab, not one per profile.
    # ``wait``: True only when something was grabbed (or another search or
    # download already has the item, which is handled too)
    # the retry ranks under the profile the failed grab was ranked by. the
    # wishlist row often has none (a profile picked in the search modal for a
    # show not in the library yet), and the replacement fell back to Default
    keep = {"quality_profile_id": dl["quality_profile_id"]} if dl.get("quality_profile_id") else {}
    copy_scope = _wishlist_scope(db, dl, kind, tmdb_id)
    if copy_scope:
        # the retry is for this copy's row (#2029): 0 = the title's own
        keep["video_library_id"] = int(copy_scope["video_library_id"] or 0)
    handled = False
    for pid in profiles or [1]:
        # ``automatic``: the next-release retry, which the wishlist guards
        # (budget, grabbed releases, the breaker) hold like the drain (#2838)
        res = manual_search(scope, int(tmdb_id), season_number=sn, episode_number=en,
                            profile_id=int(pid), **({"wait": True} if wait else {}),
                            **({"automatic": True} if automatic else {}), **keep) or {}
        if not wait:
            continue
        if res.get("grabbed") or (res.get("skipped") and not res.get("queued")):
            handled = True
            break
    return handled if wait else True


def _own_landed(db, dl, upd) -> None:
    """the placed file is in the library now, not at the server's next scan
    (core/video/library_ingest.py). best effort."""
    if upd.get("dest_path"):
        from core.video.library_ingest import ingest_landed
        ingest_landed(db, dl, upd["dest_path"], replaced=upd.get("_replaced"))


def _archive_history(db, dl, upd) -> None:
    """Snapshot a terminal download into the permanent history. Best-effort — a
    history failure must never disturb the download pipeline."""
    try:
        db.record_download_history({**dl, **upd})
    except Exception:
        logger.exception("video download %s: history snapshot failed", dl.get("id"))


def _as_int(v):
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


def _wishlist_ids(db, dl):
    """Resolve a download row to its wishlist identity: (kind, tmdb_id, season, episode,
    ctx). tmdb_id comes from media_id (tmdb-sourced) or the DB (library-sourced)."""
    kind = str(dl.get("kind") or "").lower()
    ctx = dl.get("search_ctx")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except (ValueError, TypeError):
            ctx = {}
    ctx = ctx or {}
    is_tmdb = str(dl.get("media_source") or "").lower() == "tmdb"
    media_id = dl.get("media_id")
    if kind == "movie":
        return "movie", (_as_int(media_id) if is_tmdb else db.movie_tmdb_id(media_id)), None, None, ctx
    if kind == "youtube":
        return "youtube", media_id, None, None, ctx
    # Return "episode" (not "show") so wishlist_profiles_for_media matches
    # rows stored with kind='episode'. Returning "show" caused the lookup
    # to miss, falling back to profile 1 (data corruption).
    return ("episode", (_as_int(media_id) if is_tmdb else db.show_tmdb_id(media_id)),
            ctx.get("season"), ctx.get("episode"), ctx)


def _copy_scope(db, dl, kind, tmdb_id) -> dict:
    """Which owned copy a movie download lands beside (#2029): a second
    copy's download only the file in its library, the title's own download
    any file but those in its copies' libraries. {} (every file, as before)
    for a title with no copy wanted anywhere."""
    if kind != "movie":
        return {}
    vlib = dl.get("video_library_id")
    if not vlib:
        try:
            from core.video.libraries import title_copies
            if not title_copies(db, "movie", tmdb_id):
                return {}
        except Exception:   # noqa: BLE001 - no libraries: every file, as before
            return {}
    return {"video_library_id": vlib or None}


def _landing_scope(db, dl, kind, tmdb_id) -> dict:
    """Which owned file a movie download may land beside or replace (#2501).

    the copy's own scope when it is a copy (_copy_scope). otherwise, for a
    movie whose files sit in more than one library (Plex keeps a 1080p and a
    4K file as one movie), only a file in the library the download is filed
    into (its target folder's): upgrading the Movies copy never lands in
    Movies 4K's folder or replaces its file, and the reverse. {} (every file,
    as before) when the movie is in one library or none."""
    scope = _copy_scope(db, dl, kind, tmdb_id)
    if scope or kind != "movie" or not tmdb_id:
        return scope
    try:
        from core.video.libraries import library_of_folder
        lib = library_of_folder(db, dl.get("target_dir"))
        if not lib or lib.get("kind") != "movie":
            return {}
        conn = db._get_connection()
        try:
            n = conn.execute(
                "SELECT COUNT(DISTINCT vm.library_id) FROM video_title_memberships vm "
                "JOIN movies m ON m.id = vm.title_id WHERE vm.kind = 'movie' AND m.tmdb_id = ?",
                (int(tmdb_id),)).fetchone()[0]
        finally:
            conn.close()
        return {"video_library_id": int(lib["id"])} if int(n or 0) > 1 else {}
    except Exception:   # noqa: BLE001 - no libraries: every file, as before
        logger.debug("landing scope failed", exc_info=True)
        return {}


def _wishlist_scope(db, dl, kind, tmdb_id) -> dict:
    """The wishlist rows a movie download stands for (#2029): its copy's, or
    the title's own when the title has a copy wanted elsewhere. {} (every
    row, as before) otherwise and for episodes."""
    return _copy_scope(db, dl, kind, tmdb_id)


def _series_name(db, dl, settings, ids, owned_dir):
    """What a show the library does not own yet is filed as, when the folder
    its title renders to is already another show's (#2052). None = the title."""
    if owned_dir:
        return None
    try:
        from core.video.show_folder import series_folder_name
        kind, tmdb_id, _sn, _en, ctx = _wishlist_ids(db, dl)
        if kind != "episode":
            return None
        return series_folder_name(
            db, settings, tmdb_id=tmdb_id, title=ctx.get("title") or dl.get("title"),
            year=ctx.get("year") or (ids or {}).get("year") or dl.get("year"),
            root=dl.get("target_dir"), tmdb_of=lambda row: _wishlist_ids(db, row)[1])
    except Exception:   # noqa: BLE001 - naming help must never block an import
        logger.debug("series folder check failed", exc_info=True)
        return None


def _owned_library_dir(db, dl, settings=None):
    """The REAL local folder of the copy the library already owns for this
    download's target, or None for brand-new items. The DB stores the SERVER's
    view of the file path (Plex part.file / Jellyfin Path — a different Docker
    mount, drive letter, or NAS export from here); the video path resolver
    re-roots it against the folders SoulSync knows. This is what makes an
    upgrade replace the copy WHERE IT LIVES instead of forking a second copy
    into the template location. Best-effort — None falls back to the template.

    A NEW episode of a show the library already owns has no file of its own, so
    it is placed beside the show's other episodes: the same season's folder, or
    for a new season the show's folder plus the template's own season folder.
    Without this, a library whose show folders don't match the episode template
    (an imported Sonarr library, a renamed folder) split every show in two the
    first time a new episode arrived."""
    try:
        import os as _os

        from core.video.path_resolver import (
            resolve_video_dir, resolve_video_file_path, video_base_dirs)
        kind, tmdb_id, sn, en, ctx = _wishlist_ids(db, dl)
        if kind == "youtube" or not tmdb_id:
            return None
        stored = db.video_stored_file_path("movie" if kind == "movie" else "episode",
                                           tmdb_id=int(tmdb_id), season=sn, episode=en,
                                           **_landing_scope(db, dl, kind, tmdb_id))
        base_dirs = video_base_dirs(db)
        if stored:
            resolved = resolve_video_file_path(stored["path"], base_dirs,
                                               size_bytes=stored.get("size_bytes"))
            if resolved:
                return _os.path.dirname(resolved)
            # renamed in place since the server last reported it: the file's
            # folder still says where the title lives
            floor = 1 if kind == "movie" else _show_folder_floor(settings, ctx, sn)
            return resolve_video_dir(stored["path"], base_dirs, min_segments=floor)
        if kind != "episode" or sn is None:
            return None
        return _owned_show_dir(db, int(tmdb_id), sn, ctx, settings, base_dirs,
                               resolve_video_file_path)
    except Exception:   # noqa: BLE001 - resolution is an assist, never a blocker
        logger.debug("owned-library-dir resolution failed", exc_info=True)
        return None


def _show_folder_floor(settings, ctx, season) -> int:
    """How many folder segments an episode's folder must match to be trusted
    when re-rooting it by folder alone: the show folder plus the template's
    folders below it (a bare 'Season 01' never stands in for a show). Two when
    the template has no series folder to count from."""
    from core.video import organization
    ctx = ctx if isinstance(ctx, dict) else {}
    tail = organization.episode_folders_below_series(
        settings, {"series": ctx.get("title"), "year": ctx.get("year"), "season": season})
    return len(tail) + 1 if tail is not None else 2


def _owned_show_dir(db, tmdb_id, season, ctx, settings, base_dirs, resolve):
    """Where a new episode of an owned show goes, from one of the show's owned
    episodes. Same season: that episode's folder. Another season: climb from it
    to the show folder by the template's own depth below the series folder, then
    descend into the template's folders for the new season. The climb must stay
    strictly inside a library folder, or the template path is used instead."""
    import os as _os

    from core.video import organization
    from core.video.path_resolver import resolve_video_dir
    sib = db.video_show_episode_file_path(tmdb_id, season=season)
    if not sib:
        return None
    ctx = ctx if isinstance(ctx, dict) else {}
    base = {"series": ctx.get("title"), "year": ctx.get("year")}
    resolved = resolve(sib["path"], base_dirs, size_bytes=sib.get("size_bytes"))
    if resolved:
        ep_dir = _os.path.dirname(resolved)
    else:
        # the sibling was renamed in place since the server last reported it
        # (a rename pass): its folder is still the show's folder
        ep_dir = resolve_video_dir(sib["path"], base_dirs,
                                   min_segments=_show_folder_floor(settings, ctx,
                                                                   sib.get("season_number")))
        if not ep_dir:
            return None
    try:
        same_season = int(sib.get("season_number")) == int(season)
    except (TypeError, ValueError):
        same_season = False
    if same_season:
        return ep_dir
    # the template of the library the show is in (#2466): its folder is
    # inside that library's, so it finds it the way render_path does
    sib_tail = organization.episode_folders_below_series(
        settings, dict(base, season=sib.get("season_number")), ep_dir)
    new_tail = organization.episode_folders_below_series(settings, dict(base, season=season), ep_dir)
    if sib_tail is None or new_tail is None:
        return None
    show_dir = ep_dir
    for _ in sib_tail:
        show_dir = _os.path.dirname(show_dir)
    show_norm = _os.path.normpath(show_dir)
    inside = any(show_norm.startswith(_os.path.normpath(b) + _os.sep) for b in base_dirs if b)
    if not inside:
        return None
    return _os.path.join(show_dir, *new_tail) if new_tail else show_dir


def _wishlist_failed(db, dl) -> None:
    """A download gave up for good — put the item back on the video wishlist so it's
    not lost (mirrors the music side's failed-tracks-to-wishlist). Best-effort.

    The wishlist is per-profile: re-add to every profile that still has this
    media wishlisted (normally a no-op upsert — the rows survive the download
    attempt), falling back to profile 1 only when no row remains."""
    try:
        kind, tmdb_id, sn, en, ctx = _wishlist_ids(db, dl)
        title = dl.get("title") or ctx.get("title") or ""
        if not tmdb_id or not title:
            return
        lib_id = None if str(dl.get("media_source") or "").lower() == "tmdb" else dl.get("media_id")
        poster, year = dl.get("poster_url"), dl.get("year")
        try:
            profiles = db.wishlist_profiles_for_media(
                kind, int(tmdb_id), season_number=sn, episode_number=en,
                **_wishlist_scope(db, dl, kind, tmdb_id))
        except Exception:  # noqa: BLE001 - safety net must never fail
            profiles = []
        for pid in profiles or [1]:
            if kind == "movie":
                # a copy's row comes back as that copy (#2029)
                copy = ({"video_library_id": dl["video_library_id"],
                         "quality_profile_id": dl.get("quality_profile_id")}
                        if dl.get("video_library_id") else {})
                db.add_movie_to_wishlist(int(tmdb_id), title, year=year, poster_url=poster,
                                         library_id=lib_id, profile_id=pid, **copy)
            elif sn is not None and en is not None:
                db.add_episodes_to_wishlist(int(tmdb_id), title,
                    [{"season_number": sn, "episode_number": en}], poster_url=poster,
                    library_id=lib_id, profile_id=pid)
    except Exception:
        logger.exception("video download %s: wishlist-on-fail failed", dl.get("id"))


def _remove_satisfied_movie_wishes(db, tmdb_id: int, label: str, user_initiated: bool,
                                   scope=None) -> None:
    """Remove movie wishlist rows only for profiles whose cutoff the landed file
    meets, and only the rows of the library it landed for (#2029): the 1080p
    copy landing never clears the 4K copy's wish, nor the other way round.
    ``scope`` is _wishlist_scope's: {} = every row (a title with no copy)."""
    scope = scope or {}
    try:
        from core.video.quality_eval import meets_cutoff, resolution_rank
        from core.video.quality_profile import load_for_item, profile_by_id
        if not resolution_rank(label):
            # unparseable quality → classic remove-on-obtain; never wedge a row
            # open on a label we can't judge (matches the old behavior)
            db.remove_from_wishlist("movie", tmdb_id=tmdb_id, profile_id=None, **scope)
            return
        rows = db.get_movie_wishlist_profiles(tmdb_id, **scope)
        unpicked = None
        for profile_id, quality_profile_id in rows:
            if quality_profile_id:
                profile = profile_by_id(db, quality_profile_id, kind="movie")
            else:
                # no profile of its own: judged by the one it's searched under,
                # its library's default (a copy's own library), then new movies
                # use, then Default
                if unpicked is None:
                    unpicked = load_for_item(db, {"tmdb_id": tmdb_id,
                                                  "video_library_id": scope.get("video_library_id")})
                profile = unpicked
            if user_initiated or meets_cutoff(label, profile):
                db.remove_from_wishlist("movie", tmdb_id=tmdb_id, profile_id=profile_id, **scope)
            else:
                logger.info("movie %s: landed '%s' below profile %s cutoff - wish kept",
                            tmdb_id, label, profile_id)
    except Exception:   # noqa: BLE001 - judgment failure → classic remove-on-obtain
        logger.debug("per-profile movie cutoff judgment failed; removing all", exc_info=True)
        db.remove_from_wishlist("movie", tmdb_id=tmdb_id, profile_id=None, **scope)


def _remove_satisfied_episode_wishes(db, tmdb_id: int, sn: int, en: int,
                                     label: str, user_initiated: bool) -> None:
    """Remove episode wishlist rows only for profiles whose cutoff the landed file meets."""
    try:
        from core.video.quality_eval import meets_cutoff, resolution_rank
        from core.video.quality_profile import load_for_item, profile_by_id
        if not resolution_rank(label):
            # unparseable quality → classic remove-on-obtain; never wedge a row
            # open on a label we can't judge (matches the old behavior)
            db.remove_from_wishlist("episode", tmdb_id=tmdb_id,
                                    season_number=sn, episode_number=en, profile_id=None)
            return
        rows = db.get_episode_wishlist_profiles(tmdb_id, sn, en)
        unpicked = None
        for profile_id, quality_profile_id in rows:
            if quality_profile_id:
                profile = profile_by_id(db, quality_profile_id, kind="show")
            else:
                # no profile of its own: its library's default, then new shows
                # use, then Default, the one it's searched under
                if unpicked is None:
                    unpicked = load_for_item(db, {"show_tmdb_id": tmdb_id})
                profile = unpicked
            if user_initiated or meets_cutoff(label, profile):
                db.remove_from_wishlist("episode", tmdb_id=tmdb_id,
                                        season_number=sn, episode_number=en,
                                        profile_id=profile_id)
            else:
                logger.info("episode %sx%s: landed '%s' below profile %s cutoff - wish kept",
                            sn, en, label, profile_id)
    except Exception:   # noqa: BLE001 - judgment failure → classic remove-on-obtain
        logger.debug("per-profile episode cutoff judgment failed; removing all", exc_info=True)
        db.remove_from_wishlist("episode", tmdb_id=tmdb_id,
                                season_number=sn, episode_number=en, profile_id=None)


def _wishlist_obtained(db, dl, upd=None) -> None:
    """A wished item downloaded + imported — decide what happens to its wishlist row.

    UPGRADE-UNTIL-CUTOFF: the row is removed only when the landed file MEETS the
    quality profile's cutoff ('upgrade until'). A below-cutoff grab (720p when the
    cutoff is 1080p) keeps its row, so the hourly drain keeps watching for a
    strictly better copy. The judgment reads the completed patch's quality_label —
    ffprobe-derived when verification is on, so it reflects the file's REAL
    resolution. Unreadable quality → remove (the old behavior; never wedge a row
    open on a label we can't parse). An empty cutoff ('always chase the best')
    never removes — those rows stay upgrade-eligible forever. Best-effort."""
    try:
        kind, tmdb_id, sn, en, ctx = _wishlist_ids(db, dl)
        if not tmdb_id:
            return
        user_initiated = str((ctx or {}).get("import_policy") or "").lower() == "user_replace"
        try:
            from core.video.quality_eval import meets_cutoff, resolution_rank
            from core.video.quality_profile import profile_by_id
            label = (upd or {}).get("quality_label") or dl.get("quality_label") or ""
            # judged under the profile the grab was made with (per-title, P2)
            profile = profile_by_id(db, dl.get("quality_profile_id"), kind=dl.get("kind"))
            if resolution_rank(label) and not meets_cutoff(label, profile):
                if not user_initiated:
                    logger.info("video download %s: '%s' landed below the cutoff - kept on the "
                                "wishlist for a future upgrade", dl.get("id"), label)
                    return
                logger.info("video download %s: '%s' landed below the cutoff from a user-triggered search - removing wishlist row",
                            dl.get("id"), label)
        except Exception:   # noqa: BLE001 - judgment failure → classic remove-on-obtain
            logger.debug("wishlist cutoff judgment failed; removing row", exc_info=True)
        # Per-profile cutoff judgment: the shared library does NOT satisfy every
        # profile's wish when cutoffs differ. A 1080p file meeting Profile A's
        # cutoff must not clear Profile B's 4K wish. Remove only the profiles
        # whose cutoff the landed file actually meets.
        if kind == "youtube":
            db.remove_youtube_from_wishlist("video", str(tmdb_id), profile_id=None)
        elif kind == "movie":
            _remove_satisfied_movie_wishes(db, int(tmdb_id), label, user_initiated,
                                           _wishlist_scope(db, dl, kind, tmdb_id))
        elif sn is not None and en is not None:
            _remove_satisfied_episode_wishes(db, int(tmdb_id), sn, en, label, user_initiated)
    except Exception:
        logger.exception("video download %s: wishlist-on-obtain failed", dl.get("id"))


# downloads the slow rule has looked at since this process started (#2502)
_slow_seen: set = set()


def _slow_rule(db) -> dict:
    """the slow-download rule's settings (#2502), {} when it's off"""
    try:
        from core.video.download_config import load
        cfg = load(db)
    except Exception:   # noqa: BLE001 - unreadable: off, as before
        return {}
    rule = {"min_kbps": cfg.get("slow_min_kbps") or 0, "max_eta_hours": cfg.get("slow_max_eta_hours") or 0}
    return rule if (rule["min_kbps"] or rule["max_eta_hours"]) else {}


def _blocklist_release(db, dl, reason) -> None:
    """Record one proven-bad release in the permanent blocklist (best-effort)."""
    try:
        ctx = {}
        try:
            ctx = json.loads(dl.get("search_ctx") or "{}") or {}
        except (ValueError, TypeError):
            ctx = {}
        db.add_video_blocklist({
            "kind": dl.get("kind"), "title": dl.get("title"),
            "media_id": dl.get("media_id"), "media_source": dl.get("media_source"),
            "season_number": ctx.get("season"), "episode_number": ctx.get("episode"),
            "username": dl.get("username"), "filename": dl.get("filename"),
            "release_title": dl.get("release_title"), "reason": reason})
        logger.info("blocklisted release for %s: %s (%s)",
                    dl.get("title"), dl.get("release_title") or dl.get("filename"), reason)
    except Exception:   # noqa: BLE001 - the blocklist is an assist, never a blocker
        logger.exception("video download %s: blocklist write failed", dl.get("id"))


def _owners(db, dl) -> list:
    from core.video.download_events import download_owners
    return download_owners(db, dl)


def _event_payload(dl, upd=None) -> dict:
    """The event-bus variables for one download — shared by every terminal
    outcome so trigger conditions/templates see one consistent shape."""
    upd = upd or {}
    ctx = {}
    try:
        ctx = json.loads(dl.get("search_ctx") or "{}") or {}
    except (ValueError, TypeError):
        ctx = {}
    poster = str(dl.get("poster_url") or "")
    return {"kind": dl.get("kind") or "", "title": dl.get("title") or "",
            "year": dl.get("year") or "", "season": ctx.get("season") or "",
            "episode": ctx.get("episode") or "", "channel": ctx.get("channel") or "",
            "quality": upd.get("quality_label") or dl.get("quality_label") or "",
            "source": dl.get("source") or "", "dest_path": upd.get("dest_path") or "",
            # a library row's poster is a path of ours, nobody else can open it
            **({"image_url": poster} if poster.startswith(("http://", "https://")) else {})}


def _publish_terminal(dl, upd, owners=None) -> None:
    """Relay a terminal outcome to the automation event bus (best-effort).
    completed → 'video_download_completed' (+ 'video_upgrade_completed' when the
    import REPLACED a library copy); import_failed → 'video_import_failed'."""
    # A season pack already published one event per episode it imported — which is
    # the useful granularity ("S01E04 landed"), and what a notification rule can
    # actually match on. Publishing the batch row too would just add an eleventh
    # message naming no episode at all.
    if (upd or {}).get("_pack_imported"):
        return
    try:
        from core.video.download_events import owned, publish
        st = upd.get("status")
        # the download's people: who grabbed it, else who wished for it
        if st == "completed":
            publish("video_download_completed", owned(_event_payload(dl, upd), owners))
            if upd.get("_upgraded"):
                publish("video_upgrade_completed", owned(_event_payload(dl, upd), owners))
        elif st == "import_failed":
            publish("video_import_failed",
                    owned({**_event_payload(dl, upd), "error": upd.get("error") or ""}, owners))
    except Exception:
        logger.exception("video download %s: event publish failed", dl.get("id"))


def _blocked_pairs(db):
    """The release blocklist as {(username, filename)} — never re-pick those.
    Best-effort: a read failure means 'no filter', not a dead retry path."""
    try:
        return db.video_blocklist_pairs()
    except Exception:   # noqa: BLE001
        logger.exception("video blocklist read failed")
        return frozenset()


def _blocked_users(db):
    """Source-wide blocked uploaders — never pick any release from them, even a
    candidate stored before the block. Best-effort (a read failure = no filter)."""
    try:
        return db.blocked_usernames()
    except Exception:   # noqa: BLE001
        logger.exception("video blocked-usernames read failed")
        return frozenset()


def _fail_or_retry(db, dl, error_msg, *, allow_retry: bool = True,
                   client_failure: bool = False) -> None:
    """A download just failed/disappeared. Try the next candidate inline; if none,
    hand off to a requery thread; if nothing left, mark it failed for real — and
    put it back on the wishlist so it isn't silently lost.

    ``allow_retry=False`` skips straight to the terminal state. Retrying is the
    right reflex for a bad release and exactly the wrong one when the download
    ALREADY SUCCEEDED and only the file could not be located: re-downloading fixes
    nothing, and — because the requery path clears the error on its way through —
    it would replace a message naming the real cause with "No working release found
    after retries", pointing the user at their indexer instead of at the path
    mapping that actually broke.

    ``client_failure`` = the torrent/usenet client failed THIS release (SAB
    said failed, or the transfer stalled). That release is blocklisted and
    the item searched again at once, so the next release the profile ranks is
    grabbed instead of the item waiting hours for the wishlist's next pass."""
    from core.video.retry import plan_retry
    if allow_retry and _held_for_pick(db, dl):
        # a release picked for a request held for a pick (#2199): trying the
        # next candidate, a requery or the next ranked release would be the
        # automatic choice the admin turned off. it fails, the row stays
        # held, and the Requests page offers the pick again
        logger.info("video download %s: held for a release pick, no automatic retry", dl.get("id"))
        allow_retry = False
    plan = plan_retry(dl, blocked=_blocked_pairs(db), blocked_users=_blocked_users(db)) \
        if allow_retry else {"action": "fail"}
    if plan["action"] == "candidate" and _apply_candidate(db, dl["id"], dl, plan["candidate"], plan["rest"]):
        return
    if plan["action"] in ("candidate", "requery"):
        db.update_video_download(dl["id"], status="searching", error=None)
        _spawn_requery(dl["id"])
        return
    err = error_msg or "Download failed"
    redownload = _next_release_plan(db, dl, err) if (client_failure and allow_retry) else None
    if redownload and redownload.get("retry"):
        err = "%s · trying the next release" % err
    elif redownload and redownload.get("gave_up"):
        err = redownload["gave_up"]
    completed = _now()
    db.update_video_download(dl["id"], status="failed", error=err, completed_at=completed)
    _wishlist_failed(db, dl)
    _archive_history(db, dl, {"status": "failed", "error": err, "completed_at": completed})
    if redownload and redownload.get("retry"):
        # the failed release is blocklisted and won't be imported: out of the
        # client with its partial files, or a stalled torrent kept going next
        # to its replacement
        try:
            from core.video.client_grab import remove as remove_client_job
            # (a torrent the client already had keeps its files: remove sees to it)
            remove_client_job(dl.get("source"), dl.get("client_ref"), delete_files=True,
                              client_id=dl.get("client_id"))
        except Exception:  # noqa: BLE001 - leaving it behind is the old behaviour
            logger.debug("video download %s: client remove failed", dl.get("id"), exc_info=True)
        # the notification waits for the outcome: a release that got replaced
        # isn't something to come and fix
        _spawn_next_release(db, dl, err)
        return
    _publish_failed(dl, err, _owners(db, dl))


def _held_for_pick(db, dl) -> bool:
    """is this download's item held for a release pick on someone's wishlist?"""
    try:
        kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
        if kind == "youtube" or not tmdb_id or not hasattr(db, "wishlist_held"):
            return False
        return bool(db.wishlist_held(kind, int(tmdb_id), season_number=sn, episode_number=en))
    except Exception:  # noqa: BLE001 - unknown: retry as before
        logger.debug("video download %s: held check failed", dl.get("id"), exc_info=True)
        return False


def _publish_failed(dl, err, owners=None) -> None:
    try:
        from core.video.download_events import owned, publish
        publish("video_download_failed", owned({**_event_payload(dl), "error": err}, owners))
    except Exception:
        logger.exception("video download %s: failed-event publish failed", dl.get("id"))


# How many releases of one title the client may fail in a row (48h) before
# the retry stops and asks: a misconfigured client fails everything, and
# without a cap it would blocklist every release there is.
REDOWNLOAD_LIMIT = 5
REDOWNLOAD_WINDOW_HOURS = 48


_CHAIN_FIELDS = ("id", "status", "release_title", "filename", "error", "progress",
                 "quality_label", "size_bytes", "source", "username")


def retry_chain(db, dl, limit: int = 10) -> list:
    """The downloads that followed this one for the same item: what the
    next-release retry (or a later manual grab) took after it failed, oldest
    first, so a result card can show which release ended up downloading
    (SeadogsBooty). Matched on the resolved identity, not media_id: the retry
    is grabbed by the wishlist search under the tmdb id while a modal grab
    may carry the library's own id. A season pack covering the episode
    counts. Never raises."""
    try:
        if not dl:
            return []
        kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
        if kind == "youtube" or not tmdb_id:
            return []
        out = []
        for row in db.video_downloads_after(int(dl["id"])):
            k2, t2, s2, e2, c2 = _wishlist_ids(db, row)
            if k2 != kind or str(t2) != str(tmdb_id):
                continue
            if kind == "episode" and en is not None:
                pack = e2 is None and str((c2 or {}).get("scope") or "") == "season"
                if not (s2 == sn and (e2 == en or pack)):
                    continue
            out.append({k: row.get(k) for k in _CHAIN_FIELDS})
            if len(out) >= limit:
                break
        return out
    except Exception:  # noqa: BLE001 - a status poll never fails on this
        logger.debug("retry chain lookup failed for download %s", (dl or {}).get("id"), exc_info=True)
        return []


def _next_release_plan(db, dl, err) -> dict | None:
    """Blocklist the release the client just failed and decide whether to grab
    the next one. None = not ours to retry (the setting is off, not a client
    grab, no title to search for). {'retry': True} or {'gave_up': message}."""
    if str(dl.get("source") or "") not in ("torrent", "usenet"):
        return None
    try:
        from core.video.download_config import load as load_download_config
        if not load_download_config(db).get("redownload_failed", True):
            return None
    except Exception:  # noqa: BLE001 - an unreadable setting keeps the default (on)
        logger.debug("redownload setting unreadable", exc_info=True)
    kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
    if kind == "youtube" or not tmdb_id or not (dl.get("username") and dl.get("filename")):
        return None
    _blocklist_release(db, dl, "Download failed: %s" % err)
    if not _automatic_search_on(db, kind, tmdb_id, dl):
        # its library searches only when you ask (#2029): the next release
        # is grabbed on its own no more than the wishlist run would (#2838)
        return {"gave_up": "%s · its library searches only when you ask, so nothing else "
                           "was grabbed" % err}
    try:
        failed = db.recent_failed_release_count(
            media_source=dl.get("media_source"), media_id=dl.get("media_id"),
            season_number=sn, episode_number=en, hours=REDOWNLOAD_WINDOW_HOURS)
    except Exception:  # noqa: BLE001 - can't count: retry, the wishlist backoff still paces it
        logger.debug("failed-release count unreadable", exc_info=True)
        failed = 1
    if failed >= REDOWNLOAD_LIMIT:
        return {"gave_up": ("%s · %d releases failed in a row, stopped trying the next one. "
                            "Check the download client, then search again" % (err, failed))}
    return {"retry": True}


def _automatic_search_on(db, kind, tmdb_id, dl) -> bool:
    """may the item's library be searched on its own (#2029 auto_search)?
    can't tell: yes, as before"""
    try:
        from core.video.libraries import allows_automatic, choose
        lib = choose(db, "movie" if kind == "movie" else "show", tmdb_id=tmdb_id,
                     explicit_id=dl.get("video_library_id"), title=dl.get("title"))
        return allows_automatic(lib, False)
    except Exception:  # noqa: BLE001 - unreadable: the old behaviour
        logger.debug("video download %s: library auto search unreadable", dl.get("id"), exc_info=True)
        return True


def _next_release_now(db, dl, err) -> bool:
    """Search the item again and grab what ranks next. When nothing is taken
    the row says so and the failure is announced, since that one needs a person.
    True when something was grabbed (or the item is already in hand)."""
    try:
        grabbed = _search_again_now(db, dl, wait=True, automatic=True)
    except Exception:  # noqa: BLE001
        logger.exception("video download %s: next-release search failed", dl.get("id"))
        grabbed = False
    if grabbed:
        logger.info("video download %s: %s failed in the client, grabbed the next release",
                    dl.get("id"), dl.get("release_title") or dl.get("filename"))
        return True
    final = ("%s, and no other release your profile accepts was found. "
             "It stays on the wishlist" % err.replace(" · trying the next release", ""))
    try:
        db.update_video_download(dl["id"], error=final)
    except Exception:  # noqa: BLE001
        logger.debug("video download %s: final error not saved", dl.get("id"), exc_info=True)
    _publish_failed(dl, final, _owners(db, dl))
    return False


def _spawn_next_release(db, dl, err) -> None:
    threading.Thread(target=_next_release_now, args=(db, dl, err), daemon=True,
                     name="video-next-release-%s" % dl.get("id")).start()


def _search_for_retry(query, max_seconds=55):
    """A bounded blocking slskd search for the retry worker + the auto-grab automation.

    slskd gathers peer responses over its full search window (~60s by default), so a short
    wait misses almost everything. We poll up to ``max_seconds`` but return EARLY once
    results have arrived and settled — break on either plenty of hits (12+) or no new hits
    for ~12s after getting some, so fast searches don't burn the whole window.

    Always STOPS the slskd search when done — otherwise it keeps running its full timeout
    and, since the auto-grab fires searches back-to-back, they pile up. Stopping each one
    keeps concurrent slskd searches ≈ the worker pool size."""
    from core.video.slskd_search import poll_search, start_search, stop_search
    res = start_search(query)
    sid = res.get("id")
    if not sid:
        # slskd didn't accept the search (not configured, errored, or rate-limited). Surface
        # it as 'not started' so the caller doesn't report it as a genuine "no results".
        return {"hits": [], "total_files": 0, "started": False, "error": res.get("error")}
    deadline = time.monotonic() + max_seconds
    last = {"hits": [], "total_files": 0}
    prev, settle = 0, 0          # track hit growth; settle = consecutive no-growth polls (~1.5s each)
    try:
        while time.monotonic() < deadline:
            last = poll_search(sid)
            n = len(last.get("hits") or [])
            if n >= 12:
                break                          # plenty — stop waiting
            if n > prev:
                settle = 0                     # still arriving — keep waiting
            elif n > 0:
                settle += 1
                if settle >= 8:                # ~12s with no new hits → results have settled
                    break
            prev = n
            time.sleep(1.5)
        return last
    finally:
        stop_search(sid)


def _retry_profile(db, dl):
    """the profile the original grab was judged with (P2), anime's sizes in it
    for an anime show, so a retry never takes what the search refused"""
    from core.video.quality_profile import profile_by_id, title_kind, with_anime_sizes
    profile = profile_by_id(db, dl.get("quality_profile_id"), kind=dl.get("kind"))
    if title_kind(dl.get("kind")) != "show":
        return profile
    return with_anime_sizes(db, profile, lambda: db.routing_series_type(tmdb_id=_wishlist_ids(db, dl)[1]))


def _requery_worker(dl_id) -> None:
    from core.video.custom_formats import load_formats
    from core.video.release_parse import parse_release
    from core.video.release_rank import judge, sort_ranked
    from core.video.retry import exhausted_reason, merge_candidates, plan_retry
    try:
        db = _db_provider() if _db_provider else None
        if db is None:
            return
        first = db.get_video_download(dl_id) or {}
        # requery under the profile the ORIGINAL grab was judged with (P2)
        profile = _retry_profile(db, first)
        # What the retries actually SAW, so giving up can say why instead of the
        # one generic sentence every exhausted download used to record.
        seen = {"searches": 0, "hits": 0, "accepted": 0, "refusals": []}
        for _ in range(8):   # hard loop cap on top of the attempt budget
            row = db.get_video_download(dl_id)
            if not row or row.get("status") != "searching":
                return
            plan = plan_retry(row, blocked=_blocked_pairs(db), blocked_users=_blocked_users(db))
            if plan["action"] == "candidate":
                if _apply_candidate(db, dl_id, row, plan["candidate"], plan["rest"]):
                    return
                continue
            if plan["action"] != "requery":
                break
            query, ctx = plan["query"], plan.get("ctx") or {}
            # record the attempt + the query we're about to try
            tq = []
            try:
                tq = json.loads(row.get("tried_queries") or "[]")
            except (ValueError, TypeError):
                tq = []
            tq.append(query)
            db.update_video_download(dl_id, tried_queries=json.dumps(tq),
                                     attempts=int(row.get("attempts") or 0) + 1)
            polled = _search_for_retry(query)
            seen["searches"] += 1
            seen["hits"] += len(polled.get("hits") or [])
            accepted = []
            blocked_users = db.blocked_usernames()
            from api.video.downloads import _parse_text
            try:
                formats = load_formats(db)
            except Exception:   # noqa: BLE001 - no formats, never a failed retry
                formats = []
            for hit in (polled.get("hits") or []):
                if hit.get("username") in blocked_users:
                    continue                                  # source-wide blocked uploader
                # the same judge + rank as every other picker (#2033): custom
                # formats and their minimum count here too, and the retry takes
                # the best release, not whatever slskd listed first
                name = _parse_text(hit)
                avail = hit.get("availability")
                if avail is None:
                    avail = hit.get("peers") or 0
                v = judge(parse_release(name), name, profile, formats,
                          avail=avail, size_bytes=hit.get("size_bytes") or 0,
                          indexer_priority=hit.get("indexer_priority"),
                          scope=ctx.get("scope") or "movie",
                          want_season=ctx.get("season"), want_episode=ctx.get("episode"),
                          want_year=ctx.get("year"),
                          want_title=ctx.get("titles") or ctx.get("title"),
                          want_date=ctx.get("air_date"),
                          want_absolute=ctx.get("absolute"),
                          want_alt=_scene_alt(ctx),
                          size_gb=round((hit.get("size_bytes") or 0) / (1024 ** 3), 1))
                if v["accepted"]:
                    accepted.append({**hit, "rank": v["rank"]})
                    seen["accepted"] += 1
                else:
                    # Every refusal, so the summary counts the same population it
                    # describes (and can name the rule that turned the best down).
                    seen["refusals"].append({"rejected": v.get("rejected"),
                                             "quality_label": v.get("quality_label")})
            row2 = db.get_video_download(dl_id)
            if not row2 or row2.get("status") != "searching":
                return
            tried_files = []
            try:
                tried_files = json.loads(row2.get("tried_files") or "[]")
            except (ValueError, TypeError):
                tried_files = []
            accepted = sort_ranked(accepted)
            fresh = merge_candidates(accepted, tried_files, blocked=_blocked_pairs(db), blocked_users=_blocked_users(db))
            if fresh and _apply_candidate(db, dl_id, row2, fresh[0], fresh[1:]):
                return
            # this query gave nothing usable → loop tries the next query (or fails)
        # Exhausted every retry — fail for real, and (like _fail_or_retry) put it
        # back on the wishlist + archive it so it isn't silently lost.
        err = exhausted_reason(seen, (db.get_video_download(dl_id) or {}).get("tried_files"))
        final = db.get_video_download(dl_id) or {"id": dl_id}
        db.update_video_download(dl_id, status="failed", error=err, completed_at=_now())
        _wishlist_failed(db, final)
        _archive_history(db, final, {"status": "failed", "error": err, "completed_at": _now()})
    except Exception:
        logger.exception("video download %s: requery worker failed", dl_id)
        try:
            if _db_provider:
                _db_provider().update_video_download(dl_id, status="failed",
                                                     error="Retry error", completed_at=_now())
        except Exception:
            logger.exception("video download %s: could not mark failed", dl_id)
    finally:
        _requerying.discard(dl_id)


def _spawn_requery(dl_id) -> None:
    if dl_id in _requerying:
        return
    _requerying.add(dl_id)
    threading.Thread(target=_requery_worker, args=(dl_id,), daemon=True,
                     name="video-dl-requery-%s" % dl_id).start()


_TERMINAL = ("completed", "cancelled", "import_failed")


def _guard_keys(db, dl) -> list:
    from core.video import acq_guard
    kind, tmdb_id, sn, en, _ctx = _wishlist_ids(db, dl)
    return acq_guard.download_keys(kind, tmdb_id, sn, en, dl.get("video_library_id"))


def _guard_landed(db, dl) -> None:
    """a download landed: its items' attempt budget and grabbed releases
    start clean (#2838). best effort"""
    try:
        from core.video import acq_guard
        acq_guard.clear_landed(db, _guard_keys(db, dl))
    except Exception:  # noqa: BLE001 - bookkeeping never fails an import
        logger.debug("video download %s: guard clear failed", dl.get("id"), exc_info=True)


def _park_for_import(db, dl, why) -> bool:
    """a torrent / usenet download that finished but whose files weren't
    found or placed (#2838): import_failed, parked. its items aren't
    searched while it waits, and its import is tried again (the files are
    still there) before anything is grabbed again. it used to fail, go back
    on the wishlist and be grabbed again every hour until the disk filled.
    False when it can't be parked (the old failure path runs)"""
    if str(dl.get("source") or "") not in CLIENT_SOURCES:
        return False
    try:
        from core.video import acq_guard
        keys = _guard_keys(db, dl)
        if not keys:
            return False
        state = acq_guard.park(db, dl["id"], keys, why)
        if state.get("next_retry_at"):
            hours = max(1, int((state["next_retry_at"] - time.time() + 3599) // 3600))
            tail = " · the import is tried again in about %dh, nothing new is grabbed meanwhile" % hours
        else:
            tail = " · the import was tried again %d times, import it by hand" % state.get("retries", 0)
        settle_outcome(db, dl, {"status": "import_failed", "progress": 100.0, "error": why + tail})
        return True
    except Exception:  # noqa: BLE001 - the old failure path still runs
        logger.exception("video download %s: parking for import failed", dl.get("id"))
        return False


def settle_outcome(db, dl, upd) -> None:
    """Persist an import's outcome on its row and do what a finished row does:
    clear the wishlist rows it satisfies, snapshot it into history and fire the
    completed / upgrade / import-failed events. Shared by the monitor and the
    import folder (#2129), so a file dropped in by hand lands exactly like a
    download. Raises if the row can't be written; the rest is best-effort."""
    # import_failed = the file downloaded fine but couldn't be placed (sample, wrong
    # episode, not an upgrade, …). Terminal + needs manual import, NOT a download
    # failure, so don't burn the retry budget re-downloading the same good file.
    if upd.get("status") in _TERMINAL:
        upd.setdefault("completed_at", _now())
    db.update_video_download(dl["id"], **upd)
    # A wished item that just landed: remove its row when it MEETS the
    # quality cutoff, keep it when below (upgrade-until semantics).
    # whose it is, read before the wishlist lets go of it
    owners = _owners(db, dl) if upd.get("status") in _TERMINAL else []
    if upd.get("status") == "completed":
        _own_landed(db, dl, upd)
        _wishlist_obtained(db, dl, upd)
        _guard_landed(db, dl)
    # Snapshot terminal outcomes into the permanent history (survives the
    # queue cleanup; powers the History modal + smart post-download scan).
    if upd.get("status") in _TERMINAL:
        _archive_history(db, dl, upd)
        _publish_terminal(dl, upd, owners)     # event triggers (completed/upgrade/import-failed)


# rows a hand placement is importing right now (api/video/manual_import,
# #2755): status 'importing' with import_phase 'placing'. the request's own
# thread owns them; the poll below leaves them alone
hand_placing: set = set()
hand_placing_lock = threading.Lock()


def _release_stranded_placements(db, rows) -> None:
    """a hand placement a restart cut off: its thread is gone. the files are
    still where they were, so the row goes back to Needs a hand."""
    for d in rows:
        if d.get("import_phase") != "placing" or d.get("status") != "importing":
            continue
        with hand_placing_lock:
            if d.get("id") in hand_placing:
                continue
        try:
            db.update_video_download(d["id"], status="import_failed", import_phase=None,
                                     error="Placing it was interrupted, place it again")
        except Exception:   # noqa: BLE001 - tried again next tick
            logger.debug("couldn't release placement %s", d.get("id"), exc_info=True)


def _tick(db) -> bool:
    """Poll the non-YouTube active downloads once. Returns True when any row
    was in flight (the caller keeps the fast poll cadence), False when the
    queue is empty (the caller backs off to the idle cadence, #1905).

    This is the loop's authority for "any row in flight": its check covers
    every row get_active_video_downloads() returns, including YouTube and
    'searching' rows it does not process itself (a YouTube row mid-merge
    is status 'importing' with import_phase 'merging', so it is covered
    too). _recover_youtube by contrast reports only its own actions
    (recovered / started), so _run ORs the two."""
    all_active = db.get_active_video_downloads()
    _release_stranded_placements(db, all_active)
    # a pack being placed by hand is its request thread's, never this poll's
    all_active = [d for d in all_active if d.get("import_phase") != "placing"]
    # Re-adopt any 'searching' row whose requery thread is gone (its state is in-memory,
    # so a restart/crash mid-requery would otherwise strand it forever — _tick skips
    # 'searching'). _spawn_requery is a no-op if a thread is already running.
    for d in all_active:
        if d.get("status") == "searching" and d.get("source") in CLIENT_SOURCES:
            # Repair rows stranded by the old cross-transport retry path. Keep the
            # original client reference and resume polling that exact transfer.
            db.update_video_download(d["id"], status="downloading", error=None)
            d["status"] = "downloading"
            d["error"] = None
        if d.get("status") == "searching" and d.get("source") != "youtube" and d["id"] not in _requerying:
            logger.info("video download %s: re-adopting orphaned 'searching' row", d["id"])
            _spawn_requery(d["id"])
    # 'searching' rows are owned by their requery thread; 'youtube' rows are owned by
    # their yt-dlp worker thread (no slskd transfer to match) — skip both here.
    # 'import' rows belong to the import folder's own thread (#2129): there is
    # no transfer behind them, so the slskd path would read them as vanished.
    active = [d for d in all_active
              if d.get("status") != "searching" and d.get("source") not in ("youtube", "import")]
    if not active:
        _misses.clear()
        _grace.clear()
        # Rows this tick did not process can still mean work is in flight:
        # 'searching' rows are owned by their requery thread and YouTube rows
        # by their workers / the recovery pump — either keeps the fast cadence.
        return bool(all_active)
    from core.settings import config_manager
    download_dir = str(config_manager.get("soulseek.download_path", "") or "")
    global _slskd_blind_since
    slsk_rows = [d for d in active if d.get("source") not in CLIENT_SOURCES]
    transfers = list_downloads() if slsk_rows else []
    blind = False
    if transfers is None:
        blind = _slskd_blind(db, slsk_rows)
        transfers = []
    elif slsk_rows:
        _slskd_blind_since = None
    organizer = _make_organizer(db)
    pack_importer = _make_pack_importer(db, organizer)
    slow_rule = _slow_rule(db)
    try:
        from core.video import download_ignore
        ignore = download_ignore.load(db)
    except Exception:   # noqa: BLE001 - unreadable: nothing ignored, as before
        ignore = None
    # forget the downloads that are gone
    _slow_seen.intersection_update(d["id"] for d in active)
    live_ids = set()
    completed_now = 0
    from core.video.client_download import process_active_client_download
    for dl in active:
        live_ids.add(dl["id"])
        if blind and dl.get("source") not in CLIENT_SOURCES:
            continue          # slskd unreadable this tick: its state is unknown, not gone
        if dl.get("source") not in CLIENT_SOURCES and _hold_for_soulseek_login(db, dl, transfers):
            continue
        if dl.get("source") in CLIENT_SOURCES:
            # torrent/usenet grabs are tracked via the shared client (by client_ref), not slskd.
            upd = process_active_client_download(dl, organizer=organizer,
                                                 import_pack=pack_importer)
        else:
            upd = process_download(dl, transfers, download_dir, lister=_walk, mover=_move,
                                   organizer=organizer)
        if not upd:
            continue
        if upd.get("status") == "completed":
            completed_now += 1
        if upd.get("_missing"):
            if _in_new_job_grace(dl, _clock()):
                continue
            n = _misses.get(dl["id"], 0) + 1
            _misses[dl["id"]] = n
            if n >= _GIVE_UP_AFTER:
                _misses.pop(dl["id"], None)
                _fail_or_retry(db, dl,
                               "Download client could not report this transfer; check the client connection and job"
                               if dl.get("source") in CLIENT_SOURCES
                               else "Soulseek transfer disappeared")
            continue
        _misses.pop(dl["id"], None)
        if upd.get("_client_adding"):
            _restart_grace(dl, _clock())
        else:
            _mark_reported(dl)
        if upd.get("status") == "failed":
            # A proven-bad release (importer-proved junk, or a truncated transfer)
            # is blocklisted before the retry so the next candidate isn't the
            # same file from the same user.
            if upd.get("_bad_release") and dl.get("username") and dl.get("filename"):
                _blocklist_release(db, dl, upd.get("error") or "Bad release")
            _fail_or_retry(db, dl, upd.get("error"),      # auto-retry before truly failing
                           client_failure=dl.get("source") in CLIENT_SOURCES)
            continue
        # Stall/queue timeout — a transfer sitting with no % movement for too long
        # (queued behind a dead peer, frozen mid-download, or finished with its file
        # nowhere SoulSync can see) is treated like a disappeared one: try
        # alternates/requery, then fail + wishlist it.
        #
        # The clock lives ON THE ROW, in wall-clock. It used to be a module dict keyed
        # off process uptime, which meant a restart wiped it — six torrents sat at the
        # same percentage for 199 minutes against a 30-minute timeout, because the
        # server had restarted inside the window. The longer something was stuck, the
        # less likely the old design was to catch it.
        _st = upd.get("status")
        # too slow for too long (#2502, off unless a floor or an ETA limit is
        # set): a torrent / usenet job that keeps crawling goes to the next
        # release, the way a stalled one does
        # on the ignore list (#2502): never given up on as slow or stalled
        ignored = bool(ignore) and dl.get("source") in CLIENT_SOURCES and bool(
            download_ignore.matches_download(ignore, dl, upd))
        evaluating = not ignored and bool(slow_rule) and _st == "downloading" \
            and dl.get("source") in ("torrent", "usenet") \
            and not upd.get("_client_queued") and not upd.get("_client_paused")
        if evaluating:
            from core.video.download_rules import slow_verdict
            rule = dict(slow_rule)
            if upd.get("_speed_unknown"):
                rule["min_kbps"] = 0          # SABnzbd: no per-job speed to judge
            # the clock only counts time this process watched: after a restart
            # (or the first look) it starts again, so downtime never adds up
            known = dl["id"] in _slow_seen
            _slow_seen.add(dl["id"])
            since, why = slow_verdict(upd.get("speed_bps"), upd.get("eta_seconds"),
                                      dl.get("slow_since") if known else None, time.time(), **rule)
            if why:
                _slow_seen.discard(dl["id"])
                _fail_or_retry(db, dl, why, client_failure=True)
                continue
            if since != dl.get("slow_since"):
                upd["slow_since"] = since
        elif dl.get("slow_since") is not None:
            # paused, queued, or the rule is off: no clock runs
            upd["slow_since"] = None
        if upd.get("_client_queued"):
            # waiting in the torrent client's own queue. hold the clock at now so
            # the half hour starts when it actually begins downloading
            upd["progress_at"] = _now()
        elif stall.tracks_stall(_st) and not ignored:
            # A completed-but-unplaceable row carries progress and NO status; the old
            # branch only looked at queued/downloading, so it fell through every guard
            # and spun at 100% forever. That is what a path-mapping failure looks like.
            _at_completion = _st is None and (upd.get("progress") or 0) >= 100
            _verdict, _idle = stall.classify(
                dl.get("progress"), upd.get("progress"), dl.get("progress_at"),
                time.time(), timeout_seconds=_STALL_TIMEOUT)
            if _verdict == stall.STALLED:
                # A stalled DOWNLOAD deserves another release; a download that
                # finished and then couldn't be found does not — the bytes are
                # already on disk, and searching again just repeats the same import.
                # Unless its folder IS there and nothing in it is playable (a disc
                # image, unextracted rars): then the release is junk, not the path.
                # It is blocklisted -- even with redownload_failed off, like the
                # importer's _bad_release -- and goes to the next release.
                _junk = upd.get("_nothing_playable") if _at_completion else None
                _why = stall.reason(_verdict, _idle, at_completion=_at_completion,
                                    nothing_playable=_junk)
                if _junk and dl.get("username") and dl.get("filename"):
                    _blocklist_release(db, dl, _why)
                if _at_completion and not _junk and _park_for_import(db, dl, _why):
                    # finished, its files just not found or placed (#2838): it
                    # waits for its import (tried again a few times), and its
                    # episodes aren't searched again while it does
                    continue
                _fail_or_retry(db, dl, _why,
                               allow_retry=not _at_completion or bool(_junk),
                               client_failure=dl.get("source") in CLIENT_SOURCES)
                continue
            if _verdict in (stall.MOVED, stall.SEEDED):
                upd["progress_at"] = _now()      # restart (or start) the clock
        try:
            settle_outcome(db, dl, upd)
            if upd.get("status") in _TERMINAL:
                # The importer proved the FILE ITSELF is junk (sample/corrupt/fake):
                # blocklist the exact release so no search ever re-picks it. Context
                # rejects (pack / wrong episode / not-an-upgrade) are NOT tagged.
                if upd.get("_bad_release") and dl.get("username") and dl.get("filename"):
                    _blocklist_release(db, dl, upd.get("error") or "Bad release")
                if upd.get("status") == "import_failed":
                    _drop_refused_soulseek_copy(db, dl, upd)
            # The import placed the file and the row is persisted — NOW reclaim the
            # download copy. Reclaiming before the persist (the old order) meant a
            # restart in between left a correctly-placed library file with a stuck
            # 'importing' row that aged into a misleading 'failed'.
            if upd.get("status") == "completed":
                _reclaim_source(upd.get("_cleanup_source"))
                _reclaim_job_dir(upd.get("_cleanup_dir"))
                _remove_completed_usenet(db, dl, upd)
        except Exception:
            logger.exception("video download %s: failed to persist update", dl.get("id"))
    for k in [k for k in _misses if k not in live_ids]:
        _misses.pop(k, None)
    for k in [k for k in _grace if k[0] not in live_ids]:
        _grace.pop(k, None)
    # Batch complete: we finished ≥1 download this tick AND nothing is left in
    # flight (queued/downloading/searching). Fires once, on the transition to
    # empty — the next tick early-returns. Publishes to the event bridge so the
    # 'Auto-Scan Video After Downloads' automation can refresh the server.
    if completed_now and not db.get_active_video_downloads():
        try:
            from core.video.download_events import notify_batch_complete
            notify_batch_complete({"completed": completed_now})
        except Exception:
            logger.exception("video monitor: batch-complete notify failed")
    return True


def _recover_youtube(db_provider) -> bool:
    """Re-adopt orphaned YouTube downloads (stranded at 'downloading' or 'importing'/
    'merging' when a restart killed their worker thread) + keep the YouTube queue pumped.
    Guarded on its own — a YouTube hiccup must never wedge the slskd/torrent monitor.
    YouTube rows are owned by their yt-dlp worker (not the slskd/client poll below), so
    this is their ONLY reliable recovery path once the process that owned them is gone.
    Returns True when it recovered or started anything, False when it had
    nothing to do. False does NOT mean no YouTube work is in flight — rows
    held by live workers need no recovery and are reported by _tick, whose
    active-row check is the loop's in-flight authority (#1905)."""
    try:
        from core.video.youtube_download import recover_and_pump
        recovered, started = recover_and_pump(db_provider)
        if recovered or started:
            logger.info("youtube recovery: re-queued %d orphan(s), started %d worker(s)",
                        recovered, started)
            return True
        return False
    except Exception:
        logger.exception("youtube recovery pass failed")
        return True   # a failed pass retries at the fast cadence, as before


_RUNTIME_REQUEUE_KEY = "runtime_rule_requeue_v1"


def requeue_runtime_rejects(db) -> int:
    """Once: give the episodes the old runtime rule failed another import.

    Episodes used to be rejected when the file ran under 65% of the runtime TV
    metadata listed, and that metadata is often a placeholder or a slot length
    (Name That Tune S06E02 at 159 min, Halloween Baking Championship S12E04 at
    85). The rule is now Sonarr's sample check, so those files pass. The newest
    row per episode goes back to downloading, and the monitor runs the normal
    import against the file the client still holds. Older duplicate rows for the
    same episode stay as they were. Returns how many rows it requeued."""
    if db.get_setting(_RUNTIME_REQUEUE_KEY):
        return 0
    seen, requeued = set(), 0
    for dl in db.list_video_downloads(limit=2000):   # newest first within a status
        if dl.get("status") != "import_failed" or dl.get("kind") != "show":
            continue
        error = str(dl.get("error") or "")
        if not (error.startswith("Runs ") and "truncated download or the wrong file" in error):
            continue
        ctx = _search_ctx_of(dl)
        key = (dl.get("media_id") or dl.get("title"), ctx.get("season"), ctx.get("episode"))
        if key in seen:
            continue
        seen.add(key)
        db.update_video_download(dl["id"], status="downloading", error=None,
                                 completed_at=None, progress_at=None)
        requeued += 1
    db.set_setting(_RUNTIME_REQUEUE_KEY, "1")
    if requeued:
        logger.info("requeued %d episode(s) the old runtime rule had failed", requeued)
    return requeued


def _search_ctx_of(dl) -> dict:
    import json as _json
    try:
        ctx = _json.loads(dl.get("search_ctx") or "{}")
    except (TypeError, ValueError):
        ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def _run(db_provider, stop_event: threading.Event | None = None) -> None:
    stop_event = stop_event or threading.Event()
    logger.info("video download monitor started")
    try:
        db = db_provider()
        if db is not None:
            _sweep_import_temps(db)   # reap .tmp.<hex> / .part litter from crashed imports
    except Exception:
        logger.exception("video import temp sweep failed")
    try:
        db = db_provider()
        if db is not None:
            requeue_runtime_rejects(db)
    except Exception:
        logger.exception("video runtime-reject requeue failed")
    last_sweep = _sweep_clock()   # the startup sweep above counts
    while not stop_event.is_set():
        _wake_event.clear()
        worked = False
        last_sweep = _tidy_temps(db_provider, last_sweep)
        try:
            db = db_provider()
            if db is not None:
                yt_worked = _recover_youtube(db_provider)   # re-adopt orphaned youtube rows + pump the queue
                tick_worked = _tick(db)
                worked = yt_worked or tick_worked
        except Exception:
            logger.exception("video download monitor tick failed")
            worked = True   # a failed pass retries at the fast cadence, as before
        # #1905: an empty queue needs no 3s poll — each pass opens fresh
        # SQLite connections, so idle polling was the top idle-CPU cost.
        # The sleep is interruptible: grab paths end in ensure_started(),
        # which sets _wake_event (read-only page polls call it with
        # wake=False), so a row enqueued during an idle window (queued
        # season-pack grabs and orphaned YouTube rows are MONITOR-only
        # pickups — nothing else starts them) is picked up at once, not
        # up to an idle interval later. Producers always commit their row
        # BEFORE ensure_started(), so a wake erased by the clear() at the
        # top of this loop is harmless: that pass's snapshot already saw
        # the row. Two honest exceptions: the native YouTube queue
        # enqueue relies on its own pump (start_next_queued) rather than
        # ensure_started(), so a row it cannot start immediately is
        # noticed within one idle interval; and a wake also cuts the
        # ACTIVE sleep short, so a burst of grabs runs back-to-back
        # passes — bounded by the number of grabs, and each pass is the
        # work those grabs asked for.
        # A row created by a path that never calls ensure_started() is
        # still noticed within one idle interval. A provider returning
        # None is not work either, so it backs off the same way.
        _wake_event.wait(timeout=_INTERVAL if worked else _IDLE_INTERVAL)


def ensure_started(db_provider, *, wake: bool = True) -> None:
    """Start the monitor thread once (idempotent). Called when the first grab happens.

    ``wake=False`` for read-only callers (the downloads page polls): they may
    (re)start the thread but must not interrupt its idle sleep — a page left
    open polling every few seconds would otherwise defeat the #1905 backoff."""
    global _started, _db_provider, _thread, _stop_event
    # the video side is off for this server (#2783): nothing of it runs
    from core import sides
    if sides.is_off("video"):
        return
    with _lock:
        _db_provider = db_provider
        # the last loop still finishing its pass after a stop (review L1)
        lingering = not _started and _thread is not None and _thread.is_alive()
        already_started = _started or lingering
        if not already_started:
            _started = True
            _stop_event = threading.Event()
            _thread = threading.Thread(target=_run, args=(db_provider, _stop_event), daemon=True,
                                       name="video-download-monitor")
            _thread.start()
    # Every grab calls this, started or not: wake a monitor that is in its
    # idle sleep so the new row is picked up immediately (#1905). Read-only
    # polls pass wake=False and skip this.
    if wake:
        _wake_event.set()
    if already_started:
        return
    # The subtitle wanted-loop rides along: it retries subtitle_wanted rows on
    # its own cadence (Phase 2, "Replace Bazarr"). Idempotent; no-op when the
    # master toggle is off.
    try:
        from core.video.subtitles.worker import ensure_started as _ensure_subtitles
        _ensure_subtitles(db_provider)
    except Exception:  # noqa: BLE001 - subtitles never break the monitor
        logger.exception("subtitle worker failed to start")
    # the ai subtitle queue: its own thread, so a long transcription never
    # holds up the wanted loop. idle (a db poll every 30 s) with no jobs.
    try:
        from core.video.subtitles.ai.queue import ensure_started as _ensure_ai_subtitles
        _ensure_ai_subtitles(db_provider)
    except Exception:  # noqa: BLE001
        logger.exception("ai subtitle queue failed to start")


def stop(timeout: float = 5.0) -> bool:
    """stop the monitor and the subtitle loops it started (#2783: the video
    side was turned off). a grab mid-pass finishes that pass first. True
    when the thread is gone."""
    global _started, _thread
    with _lock:
        t, ev = _thread, _stop_event
        ev.set()
        _started = False
    _wake_event.set()
    for name in ("core.video.subtitles.worker", "core.video.subtitles.ai.queue"):
        try:
            import importlib
            importlib.import_module(name).stop(timeout=timeout)
        except Exception:  # noqa: BLE001 - the monitor's own stop still counts
            logger.debug("%s didn't stop", name, exc_info=True)
    if t is not None and t.is_alive() and t is not threading.current_thread():
        t.join(timeout)
    # a loop still finishing its pass stays the running one (review L1): a
    # quick off and on must not start a second loop beside it
    with _lock:
        if _thread is t and (t is None or not t.is_alive()):
            _thread = None
    return t is None or not t.is_alive()


def is_running() -> bool:
    t = _thread
    return bool(t is not None and t.is_alive())


__all__ = ["process_download", "ensure_started", "stop", "is_running"]
