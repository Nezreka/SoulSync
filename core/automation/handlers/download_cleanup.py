"""Automation handlers: download-queue cleanup actions.

Lifted from ``web_server._register_automation_handlers``:
- ``clean_search_history``       → :func:`auto_clean_search_history`
- ``clean_completed_downloads``  → :func:`auto_clean_completed_downloads`
- ``full_cleanup``               → :func:`auto_full_cleanup`

All three share the download-orchestrator + tasks_lock /
download_batches / download_tasks accessors. ``full_cleanup`` is a
multi-step orchestration that pulls in quarantine purge + staging
sweep on top of the queue cleanup -- kept as one big handler since
its phases share state-detection logic.
"""

from __future__ import annotations

import os
from typing import Any, Dict

from core.automation.deps import AutomationDeps


# ─── clean_search_history ────────────────────────────────────────────


def auto_clean_search_history(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """Remove old searches from Soulseek when configured."""
    automation_id = config.get('_automation_id')
    # Skip if soulseek is not the active download source or in hybrid order.
    dl_mode = deps.config_manager.get('download_source.mode', 'hybrid')
    hybrid_order = deps.config_manager.get(
        'download_source.hybrid_order', ['hifi', 'youtube', 'soulseek'],
    )
    soulseek_active = (
        dl_mode == 'soulseek'
        or (dl_mode == 'hybrid' and 'soulseek' in hybrid_order)
    )
    # Reach the underlying SoulseekClient via the orchestrator's
    # generic accessor.
    slskd = deps.download_orchestrator.client('soulseek') if deps.download_orchestrator else None
    if not soulseek_active or not slskd or not slskd.base_url:
        deps.update_progress(automation_id, log_line='Soulseek not active — skipped', log_type='skip')
        return {'status': 'skipped'}
    if not deps.config_manager.get('soulseek.auto_clear_searches', True):
        deps.update_progress(
            automation_id, log_line='Auto-clear disabled in settings', log_type='skip',
        )
        return {'status': 'skipped'}
    try:
        success = deps.run_async(deps.download_orchestrator.maintain_search_history_with_buffer(
            keep_searches=50, trigger_threshold=200,
        ))
        if success:
            deps.update_progress(
                automation_id,
                log_line='Search history maintenance completed',
                log_type='success',
            )
            return {'status': 'completed'}
        else:
            deps.update_progress(automation_id, log_line='No cleanup needed', log_type='skip')
            return {'status': 'completed'}
    except Exception as e:  # noqa: BLE001 — automation handlers must never raise
        return {'status': 'error', 'error': str(e)}


# ─── clean_completed_downloads ───────────────────────────────────────


def auto_clean_completed_downloads(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """Clear completed downloads + sweep empty download directories.
    Skips when active batches or post-processing is in flight."""
    automation_id = config.get('_automation_id')
    try:
        has_active_batches = False
        has_post_processing = False
        with deps.tasks_lock:
            batches = deps.get_download_batches()
            for batch_data in batches.values():
                if batch_data.get('phase') not in ['complete', 'error', 'cancelled', None]:
                    has_active_batches = True
                    break
            if not has_active_batches:
                tasks = deps.get_download_tasks()
                for task_data in tasks.values():
                    if task_data.get('status') == 'post_processing':
                        has_post_processing = True
                        break

        if has_active_batches:
            deps.update_progress(
                automation_id, log_line='Skipped — downloads active', log_type='skip',
            )
            return {'status': 'completed'}

        ok = deps.run_async(deps.download_orchestrator.clear_all_completed_downloads())
        if not has_post_processing:
            deps.sweep_empty_download_directories()
        # update_progress only reaches the automation's own run history; this
        # handler fires every few minutes and used to leave no trace in the
        # app log at all, which hid weeks of slskd-wide clears.
        deps.logger.info("download cleanup ran (cleared=%s, empty-dir sweep %s)",
                         ok, "skipped" if has_post_processing else "ran")
        deps.update_progress(
            automation_id, log_line='Download cleanup completed', log_type='success',
        )
        return {'status': 'completed'}
    except Exception as e:  # noqa: BLE001 — automation handlers must never raise
        return {'status': 'error', 'reason': str(e)}


# ─── full_cleanup ────────────────────────────────────────────────────


def auto_full_cleanup(config: Dict[str, Any], deps: AutomationDeps) -> Dict[str, Any]:
    """Run all cleanup tasks: quarantine purge → download queue clear
    → empty-dir sweep → staging sweep → search history."""
    automation_id = config.get('_automation_id')
    steps = []

    # --- 1. Clear quarantine ---
    deps.update_progress(automation_id, phase='Clearing quarantine...', progress=0)
    # a scheduled sweep must not empty files still waiting on review: only
    # entries past quarantine.keep_days go (0 = everything, the old way).
    from core.library.cleanup import purge_quarantine, quarantine_keep_days, quarantine_path as _qpath
    q = purge_quarantine(_qpath(
        deps.docker_resolve_path(deps.config_manager.get('soulseek.download_path', './downloads'))),
        quarantine_keep_days(deps.config_manager))
    q_removed = q['removed']
    q_line = (f"Quarantine: removed {q_removed} items older than {q['keep_days']:g} days, kept {q['kept']}"
              if q.get('mode') == 'expired' and q['existed'] else f'Quarantine: removed {q_removed} items')
    steps.append(q_line)
    deps.update_progress(
        automation_id,
        log_line=q_line,
        log_type='success' if q_removed else 'info',
    )

    # --- 2. Clear completed/errored/cancelled downloads from Soulseek queue ---
    deps.update_progress(automation_id, phase='Clearing download queue...', progress=20)
    has_active_batches = False
    has_post_processing = False
    with deps.tasks_lock:
        batches = deps.get_download_batches()
        for batch_data in batches.values():
            if batch_data.get('phase') not in ['complete', 'error', 'cancelled', None]:
                has_active_batches = True
                break
        if not has_active_batches:
            tasks = deps.get_download_tasks()
            for task_data in tasks.values():
                if task_data.get('status') == 'post_processing':
                    has_post_processing = True
                    break
    if has_active_batches:
        steps.append('Download queue: skipped (active batches)')
        deps.update_progress(
            automation_id,
            log_line='Download queue: skipped (active batches)',
            log_type='skip',
        )
    else:
        try:
            ok = deps.run_async(deps.download_orchestrator.clear_all_completed_downloads())
            deps.logger.info("full cleanup: download queue clear ran (cleared=%s)", ok)
            steps.append('Download queue: cleared')
            deps.update_progress(
                automation_id, log_line='Download queue: cleared', log_type='success',
            )
        except Exception as e:  # noqa: BLE001 — per-step best-effort
            steps.append(f'Download queue: error ({e})')
            deps.update_progress(
                automation_id,
                log_line=f'Download queue: error ({e})',
                log_type='error',
            )

    # --- 3. Sweep empty download directories ---
    deps.update_progress(automation_id, phase='Sweeping empty directories...', progress=40)
    if has_active_batches or has_post_processing:
        reason = 'active batches' if has_active_batches else 'post-processing active'
        steps.append(f'Empty directories: skipped ({reason})')
        deps.update_progress(
            automation_id,
            log_line=f'Empty directories: skipped ({reason})',
            log_type='skip',
        )
    else:
        dirs_removed = deps.sweep_empty_download_directories()
        steps.append(f'Empty directories: removed {dirs_removed}')
        deps.update_progress(
            automation_id,
            log_line=f'Empty directories: removed {dirs_removed}',
            log_type='success' if dirs_removed else 'info',
        )

    # --- 3b. Reap orphaned root-level audio (the downloads-folder bleed) ---
    # A cancelled streaming download can't interrupt yt-dlp: the finished file
    # lands AFTER its record is removed and nothing ever claims it. Only safe
    # while nothing is active — the same guard as the empty-dir sweep.
    deps.update_progress(automation_id, phase='Reaping orphaned downloads...', progress=50)
    if has_active_batches or has_post_processing:
        reason = 'active batches' if has_active_batches else 'post-processing active'
        steps.append(f'Orphaned files: skipped ({reason})')
        deps.update_progress(
            automation_id,
            log_line=f'Orphaned files: skipped ({reason})',
            log_type='skip',
        )
    else:
        from core.downloads.cleanup import sweep_orphaned_download_audio
        download_root = deps.docker_resolve_path(
            deps.config_manager.get('soulseek.download_path', './downloads'))
        # Belt-and-braces: never touch a file a live engine record still names,
        # even though the active-batch guard already implies there are none.
        referenced = set()
        try:
            if deps.download_orchestrator:
                for d in deps.run_async(deps.download_orchestrator.get_all_downloads()) or []:
                    for attr in ('filename', 'file_path'):
                        val = getattr(d, attr, None)
                        if val:
                            referenced.add(os.path.basename(str(val)))
        except Exception as e:  # noqa: BLE001 — the reaper still has the age + root-level guards
            deps.logger.debug("orphan reaper: could not list live records: %s", e)
        reaped = sweep_orphaned_download_audio(download_root, referenced_basenames=referenced)
        steps.append(f'Orphaned files: removed {len(reaped)}')
        deps.update_progress(
            automation_id,
            log_line=f'Orphaned files: removed {len(reaped)}',
            log_type='success' if reaped else 'info',
        )

    # --- 3c. Stale leftovers in the Soulseek folders (off unless set) ---
    # Not behind the active-batch guard: with a big Wishlist some batch is
    # always active, so a guarded sweep never ran. Its own guards are the age
    # window (days), the live transfer list and the folders it never enters.
    _leftover_step(deps, automation_id, steps)

    # --- 4. Sweep empty staging directories ---
    deps.update_progress(automation_id, phase='Sweeping import folder...', progress=60)
    staging_path = deps.get_staging_path()
    s_removed = 0
    if os.path.isdir(staging_path):
        for dirpath, _dirnames, _filenames in os.walk(staging_path, topdown=False):
            if os.path.normpath(dirpath) == os.path.normpath(staging_path):
                continue
            try:
                entries = os.listdir(dirpath)
            except OSError:
                continue
            visible = [e for e in entries if not e.startswith('.')]
            if not visible:
                for hidden in entries:
                    try:
                        os.remove(os.path.join(dirpath, hidden))
                    except Exception as e:  # noqa: BLE001 — best-effort
                        deps.logger.debug("hidden file cleanup failed: %s", e)
                try:
                    os.rmdir(dirpath)
                    s_removed += 1
                except OSError:
                    pass
    steps.append(f'Staging: removed {s_removed} empty directories')
    deps.update_progress(
        automation_id,
        log_line=f'Staging: removed {s_removed} empty directories',
        log_type='success' if s_removed else 'info',
    )

    # --- 5. Clean search history (if enabled) ---
    deps.update_progress(automation_id, phase='Cleaning search history...', progress=80)
    try:
        if not deps.config_manager.get('soulseek.auto_clear_searches', True):
            steps.append('Search cleanup: disabled in settings')
            deps.update_progress(
                automation_id, log_line='Search cleanup: disabled in settings', log_type='skip',
            )
        else:
            deps.run_async(deps.download_orchestrator.maintain_search_history_with_buffer(
                keep_searches=50, trigger_threshold=200,
            ))
            steps.append('Search history: cleaned')
            deps.update_progress(
                automation_id, log_line='Search history: cleaned', log_type='success',
            )
    except Exception as e:  # noqa: BLE001 — per-step best-effort
        steps.append(f'Search history: error ({e})')
        deps.update_progress(
            automation_id, log_line=f'Search history: error ({e})', log_type='error',
        )

    total_removed = q_removed + s_removed
    deps.update_progress(
        automation_id, status='finished', progress=100,
        phase='Complete',
        log_line=f'Full cleanup complete — {total_removed} items removed',
        log_type='success',
    )
    return {
        'status': 'completed',
        'quarantine_removed': str(q_removed),
        'staging_removed': str(s_removed),
        'total_removed': str(total_removed),
        'steps': steps,
        '_manages_own_progress': True,
    }


def _leftover_step(deps, automation_id, steps) -> None:
    """Run sweep_stale_download_leftovers when ``soulseek.leftover_cleanup_days``
    is above 0. Best-effort: never fails the cleanup."""
    try:
        days = float(deps.config_manager.get('soulseek.leftover_cleanup_days', 0) or 0)
    except (TypeError, ValueError):
        days = 0.0
    if days <= 0:
        return
    try:
        from core.downloads.cleanup import sweep_stale_download_leftovers
        download_root = deps.docker_resolve_path(
            deps.config_manager.get('soulseek.download_path', './downloads'))
        referenced = set()
        if deps.download_orchestrator:
            for d in deps.run_async(deps.download_orchestrator.get_all_downloads()) or []:
                for attr in ('filename', 'file_path'):
                    val = getattr(d, attr, None)
                    if val:
                        referenced.add(os.path.basename(str(val).replace('\\', '/')))
        with deps.tasks_lock:
            for task in (deps.get_download_tasks() or {}).values():
                val = (task or {}).get('filename')
                if val:
                    referenced.add(os.path.basename(str(val).replace('\\', '/')))
        skip = []
        for key in ('download_source.album_bundle_staging_path', 'import.staging_path',
                    'soulseek.transfer_path'):
            value = deps.config_manager.get(key, None)
            if value:
                skip.append(deps.docker_resolve_path(value))
        # every library too (the shared one and each profile's own): a
        # download folder pointed at, or inside, one must never have its old
        # songs swept as leftovers
        from core.library2.album_upgrade import all_library_roots
        from database.music_database import get_database
        skip.extend(deps.docker_resolve_path(r) for r in all_library_roots(get_database()) if r)
        result = sweep_stale_download_leftovers(
            download_root, max_age_days=days, referenced_basenames=referenced, skip_paths=skip)
        line = (f"Stale leftovers: removed {len(result['removed'])} file(s), "
                f"{result['bytes'] / 1e9:.1f} GB")
    except Exception as e:  # noqa: BLE001 - per-step best-effort
        line = f'Stale leftovers: error ({e})'
    steps.append(line)
    deps.update_progress(automation_id, log_line=line, log_type='info')
