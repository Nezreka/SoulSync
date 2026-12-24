"""Builds the per-item runner closure that the reorganize queue worker
invokes. Lives outside ``web_server`` so the wiring is unit-testable
and the monolith stays small.

The runner ties three subsystems together:

* :func:`core.library_reorganize.reorganize_album_rename_only` — the
  executor that moves each file to the path the catalogue plan gives it
  (:func:`core.library2.reorganize_bridge.catalogue_preview_fn`).
* :func:`core.reorganize_queue.get_queue` — the queue this runner is
  registered with; we forward live progress updates back into the
  active queue item so the status panel can show per-track state.
* The dependency callbacks injected by ``web_server`` (DB accessor,
  resolve-file-path, path builder, empty-dir cleanup, shutdown signal).
  These are passed in rather than imported so the module stays testable
  in isolation.

Config (the transfer path) is read **per run**, not at
module load. That way a user changing their transfer path in settings
takes effect on the next reorganize without needing a server restart.
"""

import json
import os
from typing import Callable, Optional

from utils.logging_config import get_logger

logger = get_logger("reorganize_runner")


def build_runner(
    *,
    get_database: Callable[[], object],
    resolve_file_path_fn: Callable[[Optional[str]], Optional[str]],
    cleanup_empty_directories_fn: Callable[[str, str], None],
    is_shutting_down_fn: Callable[[], bool],
    get_transfer_path: Callable[[], str],
    build_final_path_fn: Optional[Callable] = None,
    get_config_manager: Optional[Callable[[], object]] = None,
) -> Callable[[object], dict]:
    """Return the closure the queue worker invokes per item.

    Args:
        get_database: Returns the live MusicDatabase singleton.
        resolve_file_path_fn: Resolves a DB-stored file path to the
            actual on-disk path (or ``None`` if missing).
        cleanup_empty_directories_fn: Called as
            ``cleanup_empty_directories_fn(transfer_dir, marker_path)``
            to prune empty source dirs after a track is moved.
        is_shutting_down_fn: Returns True when the server is shutting
            down so the orchestrator can abort early.
        get_transfer_path: Resolves the user's configured transfer
            path *at call time* (so config changes apply live).
        get_config_manager: Optional live config accessor. When supplied, a
            successful path update is reconciled through the strictly gated
            Library-v2 maintenance boundary and appears in entity history.

    Returns:
        A callable ``runner(item)`` suitable for
        :meth:`core.reorganize_queue.ReorganizeQueue.set_runner`.
    """
    from core.library_reorganize import reorganize_album_rename_only
    from core.reorganize_queue import get_queue

    def _repoint_findings(conn, old_path, new_path):
        """Move any pending maintenance findings onto the file's new path.

        A finding stores its OWN snapshot of the path, so a reorganize used to
        leave every finding on a moved file naming somewhere that no longer
        exists. Those fixes could never succeed, and because a failed fix keeps
        the finding pending they were retried on every subsequent run until the
        user cleared them by hand (#1143).

        Both the column and ``details_json`` are updated: several fix handlers
        read ``details['file_path']`` in PREFERENCE to the column, so updating
        only the column would leave the fix still using the stale path while
        the UI showed the new one.

        Best-effort by design. A reorganize must never fail because of the
        maintenance tables — the track path update above is the important
        write, and a finding left behind is merely stale, which the
        vanished-file retirement already handles.
        """
        if not old_path or old_path == new_path:
            return
        try:
            rows = conn.execute(
                "SELECT id, details_json FROM repair_findings "
                "WHERE file_path = ? AND status = 'pending'",
                (old_path,),
            ).fetchall()
            for row in rows:
                finding_id, details_json = row[0], row[1]
                details_out = details_json
                if details_json:
                    try:
                        parsed = json.loads(details_json)
                        if isinstance(parsed, dict) and parsed.get('file_path') == old_path:
                            parsed['file_path'] = new_path
                            details_out = json.dumps(parsed)
                    except (ValueError, TypeError):
                        pass    # unparseable details: still fix the column
                conn.execute(
                    "UPDATE repair_findings SET file_path = ?, details_json = ?, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new_path, details_out, finding_id),
                )
            if rows:
                logger.info("[Reorganize] Re-pointed %d finding(s) onto %s",
                            len(rows), os.path.basename(new_path))
        except Exception as e:    # noqa: BLE001 — never break a reorganize
            logger.debug("[Reorganize] Could not re-point findings: %s", e)

    def _update_track_path(track_id, new_path, *, file_id=None, source_db_path=None,
                           current_path_abs=None, sibling_files=(), moved_paths=None):
        """Repoint the native catalogue at ``new_path``.

        The audio has already moved. A catalogue write failure must propagate
        so the executor restores it; otherwise the old path becomes a false
        missing-file finding and the new location is lost to the catalogue.

        The planner supplies file identity and the mover supplies successful
        paths. A stale file row fails the whole transaction so the caller can
        undo exactly those filesystem moves.
        """
        lib2_links = {"track_ids": [], "file_ids": []}
        config_manager = get_config_manager() if get_config_manager is not None else None
        db = get_database()
        with db._get_connection() as conn:
            has_v2_files = bool(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='lib2_track_files'"
            ).fetchone())
            if (not has_v2_files or file_id is None or not source_db_path
                    or not current_path_abs or not moved_paths
                    or moved_paths.get(current_path_abs) != new_path):
                raise RuntimeError(f"track {track_id} has no unambiguous file row")

            from core.library2.sql_util import owner_clause
            owner = owner_clause(column="owner_profile_id")
            planned_files = [{
                'file_id': file_id, 'source_db_path': source_db_path,
                'current_path_abs': current_path_abs,
            }, *sibling_files]
            planned_paths = {f['current_path_abs'] for f in planned_files}
            if set(moved_paths) - planned_paths:
                raise RuntimeError(f"track {track_id} contains an unplanned file move")
            repointed_ids = []
            for planned_file in planned_files:
                row_new_path = moved_paths.get(planned_file['current_path_abs'])
                if row_new_path is None:
                    continue
                if planned_file.get('uncatalogued') and planned_file.get('file_id') is None:
                    continue  # a lossy-copy twin no row knows: it moves, nothing to repoint
                old_row_path = planned_file['source_db_path']
                changed = conn.execute(
                    f"""UPDATE lib2_track_files
                           SET path=?, updated_at=CURRENT_TIMESTAMP
                         WHERE id=? AND track_id=? AND path=?
                           AND COALESCE(file_state,'active') NOT IN ('missing_confirmed','deleted')
                           {owner}""",
                    (row_new_path, int(planned_file['file_id']), int(track_id), old_row_path),
                )
                if changed.rowcount != 1:
                    raise RuntimeError(f"track {track_id} file {planned_file['file_id']} changed since planning")
                _repoint_findings(conn, old_row_path, row_new_path)
                from core.library2.track_files import notify_file_moved
                notify_file_moved(conn, old_row_path, row_new_path, track_id=int(track_id))
                if planned_file.get('current_path_abs') and planned_file['current_path_abs'] != old_row_path:
                    notify_file_moved(conn, planned_file['current_path_abs'], row_new_path, track_id=int(track_id))
                repointed_ids.append(int(planned_file['file_id']))
            lib2_links = {"track_ids": [int(track_id)], "file_ids": sorted(repointed_ids)}
            # Findings carry their own path snapshot. Move those snapshots in
            # the same transaction as the native file row so future fixes do
            # not keep retrying a path that the reorganize just removed.
            conn.commit()

        # Repair bounded, known dependants only after the audio paths and DB
        # agree. Legacy M3Us beside a moved original and manifest-owned
        # materialized links are the sources of reference evidence.
        try:
            from core.playlists.path_repair import repair_playlist_references

            repair_playlist_references(moved_paths, config_manager=config_manager)
        except Exception as reference_err:
            logger.warning("[Reorganize] Playlist path repair failed: %s", reference_err)

        # A lib2-imported track keeps a legacy_track_id back-reference. Route
        # the update through the common boundary so path, file snapshot,
        # artwork state and History stay coherent under the native-catalogue
        # cutover contract.
        try:
            if config_manager is not None:
                from core.library2.maintenance_sync import sync_repair_change

                sync_repair_change(
                    db,
                    config_manager,
                    job_id="library_reorganize",
                    finding_type="path_mismatch",
                    action="moved_file",
                    entity_type="track",
                    entity_id=(
                        f"lib2:{lib2_links['track_ids'][0]}"
                        if len(lib2_links["track_ids"]) == 1 else str(track_id)
                    ),
                    file_path=new_path,
                    details={
                        "to_abs": new_path,
                        "library_v2": {
                            "track_ids": lib2_links["track_ids"],
                            "file_ids": lib2_links["file_ids"],
                        },
                    },
                    result={"success": True, "action": "moved_file"},
                )
        except Exception as lib2_err:
            logger.debug(
                "[Reorganize] Library path sync skipped for %s: %s",
                track_id, lib2_err,
            )

    def runner(item):
        """Reorganize one album inside the library it was queued for (#1199).

        Every library is its own folder, and a reorganize moves files WITHIN
        one: building the destination under the shared folder would carry
        another library's files into the shared one. An item queued with no
        library (nothing separates libraries, or "all libraries") runs once
        per library that holds files of the album."""
        # Read config per-run so the user changing their download path
        # in Settings takes effect on the next reorganize without a
        # server restart.
        libraries = _libraries_for(get_database(), item)
        if libraries is None:
            return _run_in(item, get_transfer_path())
        from core.library_scope import library_scope
        results = []
        for scope, root in libraries:
            with library_scope(scope):
                results.append(_run_in(item, root))
        return _merge_results(results)

    def _run_in(item, transfer_dir):
        def _cleanup_empty(src_dir):
            try:
                cleanup_empty_directories_fn(transfer_dir, os.path.join(src_dir, '_'))
            except Exception as e:
                logger.debug("cleanup empty dirs failed: %s", e)

        def _on_progress(updates):
            try:
                get_queue().update_active_progress(queue_id=item.queue_id, **updates)
            except Exception as e:
                # Progress fan-out failures must never break a run.
                logger.debug("reorganize progress fan-out: %s", e)

        # A reorganize moves files. It used to have a second mode that copied
        # each one into staging and sent it back through the download
        # post-processing pipeline -- an ADMISSION check, run against a file
        # the user already owns. That mode fingerprinted a library file and
        # quarantined it over its own audio (Kanji artist vs the Romaji the
        # catalogue held), and it collected four opt-outs, one per bug report,
        # each disabling a gate that had no business running here.
        #
        # Re-tagging did not live in there alone: it is a job of its own, with
        # a preview, findings and a rule about hand-set fields. So nothing is
        # left for the staging path to contribute, and every item takes the
        # mover. The staging path and its flag are gone.
        if build_final_path_fn is None:
            return {
                'status': 'setup_failed', 'source': None,
                'total': 0, 'moved': 0, 'skipped': 0, 'failed': 0,
                'errors': [{'error': 'Reorganize unavailable (no path builder)'}],
            }
        from core.library import server_look
        from core.library2.reorganize_bridge import catalogue_preview_fn

        return reorganize_album_rename_only(
            album_id=item.album_id,
            db=get_database(),
            transfer_dir=transfer_dir,
            resolve_file_path_fn=resolve_file_path_fn,
            build_final_path_fn=build_final_path_fn,
            update_track_path_fn=_update_track_path,
            cleanup_empty_dir_fn=_cleanup_empty,
            on_progress=_on_progress,
            stop_check=is_shutting_down_fn,
            # The catalogue is the source for a destination path -- no provider
            # call, no source-id requirement, and the filename matches what the
            # Library page shows because both read the same override layer.
            preview_fn=_only_tracks(catalogue_preview_fn, getattr(item, 'track_ids', None)),
            # #2978: a file whose tags just changed and that moves too is a new
            # song to Navidrome: it gets to see the tags first
            before_moves=lambda paths, say: server_look.before_move(
                paths, say=say, stop=is_shutting_down_fn),
        )

    return runner


def _only_tracks(preview_fn, track_ids):
    """The plan for the tracks an item names (#2193: one track moved into a
    missing slot moves, the rest of its album stays where it is). The whole
    album is still planned, so a collision with a file that stays is seen."""
    if not isinstance(track_ids, (list, tuple)) or not track_ids:
        return preview_fn
    wanted = {int(t) for t in track_ids}

    def _preview(**kwargs):
        plan = preview_fn(**kwargs)
        if plan.get('success'):
            plan = {**plan, 'track_subset': True,
                    'tracks': [t for t in plan.get('tracks') or []
                               if int(t.get('track_id') or 0) in wanted]}
        return plan

    return _preview


def _libraries_for(db, item):
    """``[(scope, folder)]`` an album is reorganized in, or None when nothing
    separates libraries (the one shared folder, as before #1199)."""
    from core.library_scope import any_own_library_exists, own_library_ids, scope_for_owner
    if not any_own_library_exists():
        return None
    if item.library is not None:
        scopes = [item.library]
    else:
        live = own_library_ids()
        with db._get_connection() as conn:
            owners = {row[0] for row in conn.execute(
                "SELECT DISTINCT f.owner_profile_id FROM lib2_track_files f"
                "  JOIN lib2_tracks t ON t.id = f.track_id"
                " WHERE t.album_id = ? AND COALESCE(f.file_state,'active') = 'active'",
                (str(item.album_id),))}
        # a file of a library that is not active right now stays where it is
        scopes = [scope_for_owner(o) for o in sorted(owners, key=lambda o: (o is not None, o or 0))
                  if o is None or int(o) in live] or ['shared']
    from core.imports.paths import library_root_for_profile, shared_transfer_root
    out = []
    for scope in scopes:
        root = (shared_transfer_root() if scope == 'shared'
                else library_root_for_profile(scope, announce=False))
        if root:
            out.append((scope, root))
    return out


def _merge_results(results):
    """One summary for an album reorganized in several libraries."""
    if not results:
        return {'status': 'no_tracks', 'source': None, 'total': 0, 'moved': 0,
                'skipped': 0, 'failed': 0, 'errors': []}
    if len(results) == 1:
        return results[0]
    merged = {'status': 'completed', 'source': None, 'total': 0, 'moved': 0,
              'skipped': 0, 'failed': 0, 'errors': []}
    for result in results:
        for key in ('total', 'moved', 'skipped', 'failed'):
            merged[key] += int(result.get(key) or 0)
        merged['errors'].extend(result.get('errors') or [])
        merged['source'] = merged['source'] or result.get('source')
        if merged['status'] == 'completed' and result.get('status') != 'completed':
            merged['status'] = result.get('status')
    return merged
