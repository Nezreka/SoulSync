"""Automatic wishlist cleanup after database updates.

Runs as a background task after the library DB refresh completes — walks
every profile's wishlist, fuzzy-matches each track against the freshly
scanned library, and removes hits. Best-effort: logs and continues on
per-track failure, swallows top-level exceptions so the executor doesn't
get a propagated failure.

Lifted verbatim from web_server.py's `_automatic_wishlist_cleanup_after_db_update`.
The single global dep (`config_manager`) is passed in to keep this module
free of web_server imports.
"""

from __future__ import annotations

from utils.logging_config import get_logger
import os
import time
import traceback

logger = get_logger("downloads.cleanup")

# Landed audio a cancelled streaming download leaves behind (yt-dlp can't be
# interrupted mid-stream; the file arrives after its record is gone). These
# are the extensions the streaming clients actually write.
_ORPHAN_AUDIO_EXTS = frozenset({'.mp3', '.flac', '.m4a', '.ogg', '.opus', '.wav', '.aac', '.wma'})


def sweep_orphaned_download_audio(download_dir, *, min_age_seconds: int = 3600,
                                  referenced_basenames=frozenset(), now=None) -> list:
    """Delete ROOT-LEVEL audio files in the download dir that are older than
    ``min_age_seconds`` and referenced by no live download record.

    This is the reaper for the downloads-folder bleed: the monitor cancels a
    streaming download, the cancel can't interrupt yt-dlp, and the finished
    file lands with no record to claim it — nothing ever post-processes or
    deletes it. Streaming clients write flat into the download root, so ONLY
    root-level files are considered: Soulseek's per-share folders, the
    quarantine and staging trees all live in subdirectories and are never
    touched. The caller must only invoke this while no batch is active and
    nothing is post-processing (the automation's existing guard).

    Returns the list of removed paths (best-effort; unremovable files are
    logged and skipped).
    """
    removed = []
    now = time.time() if now is None else now
    refs = {str(b).casefold() for b in (referenced_basenames or ())}
    try:
        names = os.listdir(download_dir)
    except OSError:
        return removed
    for name in names:
        path = os.path.join(download_dir, name)
        try:
            if not os.path.isfile(path):
                continue
            if os.path.splitext(name)[1].lower() not in _ORPHAN_AUDIO_EXTS:
                continue
            if name.casefold() in refs:
                continue
            if (now - os.path.getmtime(path)) < min_age_seconds:
                continue
            os.remove(path)
            removed.append(path)
            logger.info("[Orphan Reaper] Removed abandoned download: %s", path)
        except OSError as e:
            logger.warning("[Orphan Reaper] Could not remove %s: %s", path, e)
    return removed


# Folders under the download dir that are never swept for leftovers: the
# quarantine (its own review queue and purge) and the album-bundle staging.
_LEFTOVER_SKIP_DIRS = frozenset({'ss_quarantine', 'album_bundle_staging', 'album_bundle_orphans'})


def sweep_stale_download_leftovers(download_dir, *, max_age_days: float,
                                   referenced_basenames=frozenset(),
                                   skip_paths=(), now=None,
                                   dry_run: bool = False) -> dict:
    """Delete audio a finished download left in the Soulseek per-share
    folders once it is older than ``max_age_days``.

    The import copies what it uses out of these folders (the staging match,
    the album bundle) and the file it copied from stays behind for good:
    1,253 such files (19 GB) piled up on one install in two weeks, about half
    of them copies of tracks already in the library and the rest downloads the
    import turned down. After ``max_age_days`` nothing reads them any more: a
    track still wanted is searched and downloaded again.

    Never touched: anything at the root (sweep_orphaned_download_audio's), the
    quarantine and staging trees, files a live transfer still names
    (``referenced_basenames``), anything under ``skip_paths``, and files newer
    than the window. A folder left with no audio and nothing newer than the
    window goes with it (its cover and .nfo were only there for the audio).
    ``max_age_days`` of 0 or less does nothing. Returns
    {removed: [paths], folders: [paths], bytes: int}."""
    out = {'removed': [], 'folders': [], 'bytes': 0}
    try:
        days = float(max_age_days or 0)
    except (TypeError, ValueError):
        days = 0.0
    if days <= 0 or not download_dir or not os.path.isdir(download_dir):
        return out
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    refs = {str(b).casefold() for b in (referenced_basenames or ())}
    root = os.path.normpath(os.path.abspath(download_dir))
    skips = [os.path.normpath(os.path.abspath(p)) for p in (skip_paths or ()) if p]

    def _skipped(path: str) -> bool:
        return any(path == sp or path.startswith(sp + os.sep) for sp in skips)

    # a download folder that is (or sits inside) a skipped tree, like the
    # music library, is never swept: every old song in it would look stale
    if _skipped(root):
        logger.warning("[Leftover Sweep] %s is inside a protected folder, not sweeping it", root)
        return out

    try:
        tops = sorted(os.listdir(root))
    except OSError:
        return out
    for top in tops:
        top_path = os.path.join(root, top)
        if top in _LEFTOVER_SKIP_DIRS or top.startswith('.') or not os.path.isdir(top_path) \
                or os.path.islink(top_path) or _skipped(top_path):
            continue
        for dirpath, _dirnames, filenames in os.walk(top_path, topdown=False):
            if _skipped(dirpath):
                continue
            for name in filenames:
                path = os.path.join(dirpath, name)
                try:
                    if os.path.splitext(name)[1].lower() not in _ORPHAN_AUDIO_EXTS:
                        continue
                    if name.casefold() in refs or os.path.islink(path):
                        continue
                    st = os.stat(path)
                    if st.st_mtime >= cutoff:
                        continue
                    if not dry_run:
                        os.remove(path)
                        logger.info("[Leftover Sweep] Removed stale download: %s", path)
                    out['removed'].append(path)
                    out['bytes'] += st.st_size
                except OSError as e:
                    logger.warning("[Leftover Sweep] Could not remove %s: %s", path, e)
            # the folder itself, once nothing in it is audio or recent
            try:
                left = os.listdir(dirpath)
            except OSError:
                continue
            removable = True
            for name in left:
                child = os.path.join(dirpath, name)
                try:
                    if os.path.isdir(child) and not os.path.islink(child):
                        removable = False      # a subfolder still holds something
                        break
                    if (os.path.splitext(name)[1].lower() in _ORPHAN_AUDIO_EXTS
                            and not (dry_run and child in out['removed'])):
                        removable = False
                        break
                    if os.lstat(child).st_mtime >= cutoff:
                        removable = False
                        break
                except OSError:
                    removable = False
                    break
            if not removable:
                continue
            if not dry_run:
                try:
                    for name in left:
                        os.remove(os.path.join(dirpath, name))
                    os.rmdir(dirpath)
                except OSError as e:
                    logger.debug("[Leftover Sweep] Folder kept %s: %s", dirpath, e)
                    continue
            out['folders'].append(dirpath)
    if out['removed'] or out['folders']:
        logger.info("[Leftover Sweep] %s %d stale file(s) (%.1f GB) and %d folder(s) older than %g day(s)",
                    'Would remove' if dry_run else 'Removed', len(out['removed']),
                    out['bytes'] / 1e9, len(out['folders']), days)
    return out


def cleanup_wishlist_after_db_update(config_manager) -> None:
    """Walk all profiles' wishlists and remove tracks now present in the library."""
    try:
        from core.wishlist_service import get_wishlist_service
        from core.wishlist.service import wishlist_rows_for_sweep as _rows_for_sweep
        from database.music_database import MusicDatabase, get_database

        wishlist_service = get_wishlist_service()
        db = MusicDatabase()
        active_server = config_manager.get_active_media_server()

        logger.info("[Auto Cleanup] Starting automatic wishlist cleanup after database update...")

        # Get all wishlist tracks (across all profiles - cleanup is global)
        database = get_database()
        all_profiles = database.get_all_profiles()
        wishlist_tracks = []
        for p in all_profiles:
            wishlist_tracks.extend(_rows_for_sweep(wishlist_service, p['id']))
        if not wishlist_tracks:
            logger.warning("[Auto Cleanup] No tracks in wishlist to clean up")
            return

        logger.info(f"[Auto Cleanup] Found {len(wishlist_tracks)} tracks in wishlist")

        removed_count = 0

        for track in wishlist_tracks:
            track_name = track.get('name', '')
            artists = track.get('artists', [])
            spotify_track_id = track.get('spotify_track_id') or track.get('id')
            track_album = track.get('album', {}).get('name') if isinstance(track.get('album'), dict) else track.get('album')

            # Skip if no essential data
            if not track_name or not artists or not spotify_track_id:
                continue

            # an exact soundcloud upload isn't owned because a song by that name is
            from core.wishlist.soundcloud_exact import is_exact_id
            if is_exact_id(spotify_track_id):
                continue

            # Check each artist. A match whose library row still points into
            # atomic-publish staging is not ownership (#1289) — the file is
            # quarantined and may never publish, so the request has to stand.
            from core.wishlist.library_match import find_owned_match, wishlist_row_requires_album
            from core.wishlist.removal_guard import REASON_ALREADY_OWNED

            match = find_owned_match(
                db, track_name, artists, track_album, active_server,
                strict_identity=True, require_album=wishlist_row_requires_album(track),
                duration_ms=track.get('duration_ms'), log=logger, log_prefix="[Auto Cleanup]")

            # If found in database, remove from wishlist
            if match:
                db_track, _confidence, _artist = match
                try:
                    removed = wishlist_service.mark_track_download_result(
                        spotify_track_id, success=True,
                        audit={'reason': REASON_ALREADY_OWNED,
                               'final_path': getattr(db_track, 'file_path', '') or ''})
                    if removed:
                        removed_count += 1
                        logger.info(f"[Auto Cleanup] Removed track from wishlist: '{track_name}' ({spotify_track_id})")
                        # a re-download that never happens now: its original comes back (#3235)
                        from core.repair_jobs.acoustid_redownload_watch import note_wishlist_owned_elsewhere
                        note_wishlist_owned_elsewhere(db, track)
                except Exception as remove_error:
                    logger.error(f"[Auto Cleanup] Error removing track from wishlist: {remove_error}")

        logger.info(f"[Auto Cleanup] Completed automatic cleanup: {removed_count} tracks removed from wishlist")

    except Exception as e:
        logger.error(f"[Auto Cleanup] Error in automatic wishlist cleanup: {e}")
        traceback.print_exc()
