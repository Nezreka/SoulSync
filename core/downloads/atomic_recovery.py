"""Startup reconciliation for abandoned atomic-album staging trees (#1289).

Atomic album publishing (#999) parks a batch's finished tracks under
``<library>/.soulsync_atomic_staging/<batch id>/`` until the whole album is
ready. The publish that empties that tree is driven entirely from
``download_batches``, which is a dict in the web process, so a restart, a crash
or an OOM anywhere in the middle of an album leaves the tree behind with nobody
left who knows what it is.

Nothing in SoulSync looked at it afterwards. The dot prefix hides it from every
media server; SoulSync's own scanner and the repair jobs prune it explicitly.
The audio was complete, tagged and correctly named, and permanently invisible.
The only code that ever touched an abandoned tree again deleted it.

So: at startup, before any new batch can claim a staging directory, walk what is
on disk and finish the job.

On publishing a recovered album
-------------------------------
Recovering publishes the tracks the interrupted batch had actually finished,
which can mean an album that is not yet complete becomes visible. That does not
weaken #999's guarantee, which is about what the media server sees *while an
album is downloading* — that path is untouched, and a live batch still publishes
all-or-nothing at completion. Here the download is already over; the choice is
between an album that fills in and an album that never appears at all.

It also composes with the rest of the flow rather than fighting it: the tracks
the batch never finished are still on the wishlist (that is the other half of
#1289), and when they are downloaded later the album folder is no longer fresh,
so ``album_folder_is_fresh`` routes them through the ordinary per-track publish
straight into the now-existing album. Recovered audio is never re-downloaded,
and the album completes itself.

Users who would rather keep strict quarantine can set
``album_downloads.atomic_recover_orphans`` to false; the trees are then reported
and left alone, never deleted.
"""

from __future__ import annotations

import os
import shutil
from typing import Any, Dict, Iterable, List, Optional

# Imported as a MODULE, not as names: recovery reuses the live publish, and
# binding the functions here would freeze whatever they were at import time.
from core.downloads import atomic_album_publish as _publish
from core.downloads.atomic_manifest import (
    manifest_tracks,
    orphan_staging_roots,
    read_manifest,
    remove_manifest,
)
from utils.logging_config import get_logger

logger = get_logger("downloads.atomic_recovery")


# Tables that remember where an import landed, and so hold the staging path for a
# staged batch (upstream 8e0641f92, ea62c97c0): repointed with the file row.
_PATH_RECORD_TABLES = ("track_downloads", "library_history")


def _repoint_legacy_before_import(db, conn, old_path: str, new_path: str) -> None:
    """An upgrade whose Library v2 import has not run yet still reads the
    legacy rows; left on the staging path, the album comes over missing."""
    try:
        from core.library2.migration_gate import migration_required
        if migration_required(db):
            # legacy-upgrade-only-begin
            conn.execute("UPDATE tracks SET file_path = ? WHERE file_path = ?",
                         (new_path, old_path))
            # legacy-upgrade-only-end
    except Exception as exc:  # noqa: BLE001 - no legacy table on this install
        logger.debug("[Atomic Recovery] legacy repoint skipped: %s", exc)


def _row_names_in_another_spelling(conn, path: str) -> bool:
    """Does a file row name this staged path with other case or slashes?
    That row would be left pointing into the staging tree once it goes, which
    is what a zero repoint guards against (L2-002). Runs only on a zero."""
    try:
        return conn.execute(
            "SELECT 1 FROM lib2_track_files"
            " WHERE LOWER(REPLACE(path, '\\', '/')) = LOWER(REPLACE(?, '\\', '/')) LIMIT 1",
            (str(path),)).fetchone() is not None
    except Exception:  # noqa: BLE001 - can't tell: keep the strict answer
        return True


def make_db_path_updater(db, *, count_is_evidence: bool = True):
    """``fn(old_path, new_path) -> rows | None`` repointing a library file row.

    Library v2: the file row lives in ``lib2_track_files`` and is written by
    ``require_library_v2_registration``, which the import pipeline runs on
    EVERY install whatever the media server -- so, unlike upstream's legacy
    ``tracks`` row (only written on a 'soulsync' server), a zero here is real
    evidence that the catalogue does not know where the file went. The live
    publish rolls the album back on it only when some row still names the
    staged file in another spelling (L2-002: that row would dangle); a file no
    row names publishes and the next scan registers it.

    ``count_is_evidence=False`` returns None ("unknown") instead. That is the
    startup recovery's setting: a tree abandoned by an older build may never
    have been registered, and a recovery that refuses to publish on a zero
    would strand exactly the albums it exists to rescue. The scan registers
    them once they are live.

    The download ledger (``track_downloads``) and ``library_history`` record the
    path an import landed at, which for a staged batch is the staging path, and
    are repointed by the same call (so a rollback takes them back too). They do
    not count: ledger rows exist on every install and prove nothing about the
    catalogue. Left on the staging path, the ledger went stale the moment the
    folder was emptied, and "is this download still on disk?" answered no and
    fetched the album again.
    """
    def _update(old_path: str, new_path: str):
        from core.library2.track_files import repoint_file_path

        conn = db._get_connection()
        try:
            repointed = repoint_file_path(conn, old_path, new_path)
            if count_is_evidence and repointed == 0 and not _row_names_in_another_spelling(conn, old_path):
                # nothing names the staged file at all: publishing it can't
                # leave a row pointing into staging, and the next scan
                # registers it. holding the whole album back for one
                # unregistered file hid every good track with it
                logger.warning("[Atomic Publish] no library row for %s; publishing it, "
                               "the next scan registers it", old_path)
                repointed = None
            _repoint_legacy_before_import(db, conn, old_path, new_path)
            for table in _PATH_RECORD_TABLES:
                try:
                    conn.execute(f"UPDATE {table} SET file_path = ? WHERE file_path = ?",
                                 (new_path, old_path))
                except Exception as exc:  # noqa: BLE001 - an old db without the table must still publish
                    logger.debug("[Atomic Publish] could not repoint %s for %s: %s",
                                 table, old_path, exc)
            conn.commit()
        finally:
            conn.close()
        if not count_is_evidence:
            return None
        return int(repointed) if isinstance(repointed, int) else None
    return _update


def context_from_manifest_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Rebuild the minimum import context a wishlist removal needs.

    The live path hands ``check_and_remove_from_wishlist`` the real context. A
    recovered batch has only what the manifest wrote, so this reassembles the
    few fields ``get_import_source_ids`` reads — enough to resolve the same
    track id, and nothing more.
    """
    source_ids = entry.get('source_ids') or {}
    artist_name = entry.get('artist_name') or ''
    return {
        'source': entry.get('source') or '',
        'artist': {'id': source_ids.get('artist_id') or '', 'name': artist_name},
        'album': {'id': source_ids.get('album_id') or ''},
        'track_info': {
            'id': source_ids.get('track_id') or '',
            'name': entry.get('track_name') or '',
            'artists': [{'name': artist_name}] if artist_name else [],
        },
        'original_search_result': {},
        'search_result': {},
    }


def _pending_from_manifest(manifest: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    pending: List[Dict[str, Any]] = []
    for staged_path, entry in manifest_tracks(manifest).items():
        if not isinstance(entry, dict):
            continue
        pending.append({
            'staged_path': os.path.normpath(str(staged_path)),
            'final_path': entry.get('final_path') or '',
            'track_name': entry.get('track_name') or '',
            'context': context_from_manifest_entry(entry),
        })
    return pending


def publish_without_overwriting(staging_root: str, transfer_dir: str, move_fn, db_path_update_fn=None) -> dict:
    """Publish a staged album, never on top of a file the library already has.

    The staged files whose final path is taken are set aside into the recycle
    bin first (``_set_aside_superseded``), then the rest publish. The same rule
    the startup recovery follows, for the live publish: it moved every staged
    file with ``os.replace`` and replaced whatever was there, with none of the
    import pipeline's protections (the quality comparison, the length guard,
    retiring the old file), since those only ever looked at the staged path,
    which was always free.

    Returns ``publish_album_batch``'s result, with ``superseded`` (how many
    were set aside). When they cannot be set aside nothing is published:
    ``{'published': [], 'failed': [(root, reason)], 'superseded': 0}``."""
    staged_files = _publish.iter_staged_files(staging_root)
    set_aside = _set_aside_superseded(staging_root, transfer_dir, staged_files)
    if set_aside is None:
        return {'published': [], 'superseded': 0,
                'failed': [(staging_root, 'files already in the library could not be set aside')]}
    result = _publish.publish_album_batch(staging_root, transfer_dir, move_fn, db_path_update_fn)
    result['superseded'] = set_aside
    return result


def _set_aside_superseded(root: str, transfer_dir: str,
                          staged_files: List[str]) -> Optional[int]:
    """Quarantine staged files the library already has, before publishing.

    A tree recovered weeks later can collide: the user has almost certainly
    re-requested the stranded tracks in the meantime, and some have landed. So
    can a LIVE batch. ``album_folder_is_fresh`` is asked once, when the batch
    starts, of the first track's folder, and a batch then downloads for minutes
    or hours; a second request for the same album, a wishlist single or another
    disc's folder can file a track into that folder before this batch
    publishes. (This comment used to say a live batch cannot collide, and the
    live publish did not check.) And
    ``safe_move_file`` publishes with ``os.replace``, which OVERWRITES, so a
    straight publish would silently put a months-old staged copy on top of the
    file the normal pipeline just imported and verified.

    So a staged file whose final path is already taken is set aside into the
    Downloads recycle bin (restorable, exactly like every other delete path
    here) and the rest of the album publishes normally: the tracks that really
    are missing get recovered, the tracks the library already has are left
    alone, and nothing is overwritten or destroyed.

    Returns how many files were set aside, or None if any of them could not be —
    in which case the caller must not publish, because publishing would
    overwrite.
    """
    collisions = []
    for staged in staged_files:
        final = _publish.to_final_path(staged, root, transfer_dir)
        if final and os.path.exists(final):
            collisions.append((staged, final))
    if not collisions:
        return 0

    try:
        from core.library.deleted_quarantine import record_deleted_entry
        from core.repair_jobs.base import deleted_quarantine_root
        rescue_root = deleted_quarantine_root(transfer_dir)
        dest_parent = os.path.join(rescue_root, 'atomic_superseded', os.path.basename(root))
    except Exception as exc:  # noqa: BLE001
        logger.error(
            "[Atomic Recovery] %d staged file(s) in %s are already in the library and the "
            "recycle bin is unavailable (%s) — leaving the whole tree staged rather than "
            "overwriting them.", len(collisions), root, exc)
        return None

    moved = 0
    for staged, final in collisions:
        try:
            rel = os.path.relpath(staged, root)
            dest = os.path.join(dest_parent, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            suffix = 1
            while os.path.exists(dest):
                stem, ext = os.path.splitext(dest)
                dest = f"{stem}__{suffix}{ext}"
                suffix += 1
            shutil.move(staged, dest)
            try:
                record_deleted_entry(rescue_root, dest, staged, 'atomic_superseded')
            except Exception as rec_err:  # noqa: BLE001 - the file is safe either way
                logger.debug("[Atomic Recovery] quarantine manifest entry failed: %s", rec_err)
            moved += 1
            logger.warning(
                "[Atomic Recovery] %s is already in your library — the older staged copy "
                "was moved to the recycle bin instead of overwriting it.", final)
        except Exception as exc:  # noqa: BLE001
            logger.error(
                "[Atomic Recovery] Could not set aside %s (%s) — leaving the whole tree "
                "staged rather than overwriting %s.", staged, exc, final)
            return None
    return moved


def _transfer_dir_for(root: str, manifest: Optional[Dict[str, Any]],
                      staged_files: List[str]) -> Optional[str]:
    """Which library this tree publishes into.

    The manifest says so directly. Without one the staged layout still does —
    everything above ``.soulsync_atomic_staging`` IS the library root — which is
    why a tree with no manifest is still recoverable.
    """
    recorded = (manifest or {}).get('transfer_dir')
    if recorded and os.path.isdir(str(recorded)):
        return str(recorded)
    split = _publish.split_staged_path(staged_files[0] if staged_files else root)
    if split:
        return split[0]
    # `str(recorded) or None` returned the literal string 'None' when there was
    # no manifest, because str(None) is truthy.
    return str(recorded) if recorded else None


def recover_orphan_staging(transfer_dirs: Iterable[str], *,
                           live_batch_ids: Iterable[str] = (),
                           enabled: bool = True,
                           remove_from_wishlist=None) -> Dict[str, int]:
    """Publish (or report) every staging tree no live batch owns.

    Returns counts: ``{scanned, published, files, failed, empty, reported,
    wishlist_cleared}``. Never raises — a startup task that can abort the boot
    is worse than the problem it fixes.
    """
    stats = {'scanned': 0, 'published': 0, 'files': 0, 'failed': 0,
             'empty': 0, 'reported': 0, 'wishlist_cleared': 0, 'superseded': 0}

    roots: List[str] = []
    seen = set()
    for transfer_dir in transfer_dirs or ():
        if not transfer_dir:
            continue
        for root in orphan_staging_roots(transfer_dir, live_batch_ids):
            key = os.path.normpath(root)
            if key not in seen:
                seen.add(key)
                roots.append(root)

    if not roots:
        return stats

    if remove_from_wishlist is None:
        from core.wishlist.resolution import remove_published_wishlist_entries
        remove_from_wishlist = remove_published_wishlist_entries

    for root in roots:
        stats['scanned'] += 1
        try:
            staged_files = _publish.iter_staged_files(root)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[Atomic Recovery] Could not read %s: %s", root, exc)
            continue

        manifest = read_manifest(root)

        if not staged_files:
            # A published batch prunes its own tree; an empty one left behind is
            # bookkeeping, not audio, and is the one thing safe to clear.
            remove_manifest(root)
            # prune, not rmdir: a tree whose audio has already been published
            # still holds its empty album/artist subdirectories, and rmdir on a
            # non-empty directory fails, leaving a husk to rescan every boot.
            _publish.prune_empty_tree(root)
            stats['empty'] += 1
            continue

        if not enabled:
            logger.warning(
                "[Atomic Recovery] %d staged file(s) in %s are not in your library and "
                "recovery is disabled (album_downloads.atomic_recover_orphans). The "
                "tracks remain on the wishlist; nothing will be deleted.",
                len(staged_files), root)
            stats['reported'] += 1
            continue

        transfer_dir = _transfer_dir_for(root, manifest, staged_files)
        if not transfer_dir or not os.path.isdir(transfer_dir):
            logger.error(
                "[Atomic Recovery] Cannot resolve the library folder for %s — leaving "
                "%d staged file(s) in place.", root, len(staged_files))
            stats['failed'] += 1
            continue

        # Never overwrite a file the library already has (see _set_aside_superseded).
        set_aside = _set_aside_superseded(root, transfer_dir, staged_files)
        if set_aside is None:
            stats['failed'] += 1
            continue
        if set_aside:
            stats['superseded'] += set_aside
            staged_files = _publish.iter_staged_files(root)
            if not staged_files:
                logger.warning(
                    "[Atomic Recovery] Every staged file in %s was already in the library "
                    "— nothing to publish; the older copies are in the recycle bin.", root)
                remove_manifest(root)
                _publish.prune_empty_tree(root)
                stats['empty'] += 1
                continue

        logger.warning(
            "[Atomic Recovery] Batch %s left %d file(s) in staging (album=%r) — "
            "publishing them into %s",
            os.path.basename(root), len(staged_files),
            (manifest or {}).get('album_name', ''), transfer_dir)

        try:
            from core.imports.file_ops import safe_move_file
            from database.music_database import MusicDatabase
            result = _publish.publish_album_batch(
                root, transfer_dir, safe_move_file,
                make_db_path_updater(MusicDatabase(), count_is_evidence=False))
        except Exception as exc:  # noqa: BLE001
            logger.error("[Atomic Recovery] Publish of %s failed, files kept in staging: %s",
                         root, exc, exc_info=True)
            stats['failed'] += 1
            continue

        if not result.get('success'):
            failures = result.get('failed') or []
            logger.error(
                "[Atomic Recovery] %s NOT published: %d file(s) failed (%s) — everything "
                "kept in staging, the tracks stay on the wishlist.",
                root, len(failures), failures[0][1] if failures else 'unknown')
            stats['failed'] += 1
            continue

        published = result.get('published') or []
        stats['published'] += 1
        stats['files'] += len(published)
        logger.warning("[Atomic Recovery] Recovered %d file(s) from %s into the library",
                       len(published), root)

        pending = _pending_from_manifest(manifest)
        if pending:
            try:
                cleared = remove_from_wishlist(
                    pending, {s: f for s, f in published},
                    batch_id=os.path.basename(root))
                stats['wishlist_cleared'] += int(cleared or 0)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[Atomic Recovery] Recovered files are live but the wishlist entries "
                    "could not be cleared (%s) — they will be cleared by the already-owned "
                    "cleanup instead.", exc)

    return stats


def _published_to(staged: str, exists) -> Optional[str]:
    """where a staged file went, None while it's still there or went nowhere."""
    parts = _publish.split_staged_path(staged)
    if not parts or exists(staged):
        return None
    final = os.path.join(parts[0], parts[2])
    return final if exists(final) else None


def _repair_file_rows(conn, exists) -> int:
    """the library's own row of a song whose publish was cut off between the
    move and the row (#3142). it kept naming the staged file, so a song that
    was there showed as missing. not when another row names the file already:
    a scan was quicker."""
    from core.library2.track_files import repoint_file_path
    moved = 0
    try:
        for (staged,) in conn.execute(
                "SELECT DISTINCT path FROM lib2_track_files WHERE instr(path, ?) > 0"
                " AND COALESCE(file_state, 'active') <> 'deleted'", (_publish.STAGING_DIRNAME,)).fetchall():
            final = _published_to(staged, exists)
            if final and conn.execute("SELECT 1 FROM lib2_track_files WHERE path = ? LIMIT 1", (final,)).fetchone() is None:
                moved += repoint_file_path(conn, staged, final)
    except Exception as exc:  # noqa: BLE001 - no Library v2 yet: nothing to repair
        logger.debug("[Atomic Repair] could not read the file rows: %s", exc)
    return moved


def repair_staged_path_records(db, *, exists=os.path.exists) -> Dict[str, int]:
    """One-time repair: point records that still name a staging path at the library.

    Before the publish repointed ``track_downloads`` and ``library_history``,
    every album published from staging left rows naming a folder that no longer
    exists. A staged path is self-describing (``split_staged_path``), so the
    library path it was published to is known without any batch state:
    ``<transfer>/<library-relative path>``.

    A row is only moved when the staged file is gone AND the published file is
    there, so nothing in flight (still in staging) and nothing deleted since is
    touched. Idempotent and cheap once nothing is left to fix, so it is safe to
    run at every startup. Never raises.

    Returns ``{table: rows repointed}``.
    """
    fixed: Dict[str, int] = {}
    try:
        conn = db._get_connection()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Atomic Repair] no database: %s", exc)
        return fixed
    try:
        cur = conn.cursor()
        moved = _repair_file_rows(conn, exists)
        if moved:
            fixed["lib2_track_files"] = moved
        for table in _PATH_RECORD_TABLES:
            try:
                cur.execute(f"SELECT DISTINCT file_path FROM {table} "
                            f"WHERE file_path LIKE ?", (f"%{_publish.STAGING_DIRNAME}%",))
                staged_paths = [row[0] for row in cur.fetchall() if row and row[0]]
            except Exception as exc:  # noqa: BLE001 - a db without the table has nothing to repair
                logger.debug("[Atomic Repair] could not read %s: %s", table, exc)
                continue
            count = 0
            for staged in staged_paths:
                final = _published_to(staged, exists)
                if not final:
                    continue
                cur.execute(f"UPDATE {table} SET file_path = ? WHERE file_path = ?",
                            (final, staged))
                count += cur.rowcount if isinstance(cur.rowcount, int) and cur.rowcount > 0 else 0
            if count:
                fixed[table] = count
        conn.commit()
    except Exception as exc:  # noqa: BLE001 - a startup task must not abort the boot
        logger.warning("[Atomic Repair] could not repoint staged paths: %s", exc)
    finally:
        conn.close()
    if fixed:
        logger.warning("[Atomic Repair] repointed records that still named a staging path: %s", fixed)
    return fixed


__all__ = ["context_from_manifest_entry", "make_db_path_updater", "recover_orphan_staging",
           "repair_staged_path_records"]
