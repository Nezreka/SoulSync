"""Boundary tests for the maintenance + misc automation handlers
(database_update / deep_scan_library / duplicate_cleaner /
quality_scanner / clear_quarantine / cleanup_wishlist /
update_discovery_pool / backup_database / refresh_beatport_cache /
clean_search_history / clean_completed_downloads / full_cleanup /
run_script / search_and_download).

Each handler is tested as a pure function via stub deps. The bodies
are mechanical lifts of the closures that used to live in
``web_server._register_automation_handlers`` — these tests pin the
seam (deps wiring, exception swallow contract, return shapes,
guard short-circuits) so future drift fails here, not at runtime
against real executors / clients."""

from __future__ import annotations

import os
import threading
from typing import Any, Dict, List

import pytest

from core.automation.deps import AutomationDeps, AutomationState
from core.automation.handlers.database_update import (
    auto_start_database_update, auto_deep_scan_library,
)
from core.automation.handlers.duplicate_cleaner import auto_run_duplicate_cleaner
from core.automation.handlers.quality_scanner import auto_start_quality_scan
from core.automation.handlers.run_repair import auto_run_repair_job
from core.automation.handlers.maintenance import (
    auto_clear_quarantine, auto_cleanup_wishlist,
    auto_update_discovery_pool, auto_backup_database,
)
from core.automation.handlers.download_cleanup import (
    auto_clean_search_history, auto_clean_completed_downloads,
)
from core.automation.handlers.run_script import auto_run_script
from core.automation.handlers.search_and_download import auto_search_and_download


class _StubLogger:
    def debug(self, *a, **k): pass
    def info(self, *a, **k): pass
    def warning(self, *a, **k): pass
    def error(self, *a, **k): pass


class _StubConfig:
    def __init__(self, values=None):
        self._values = values or {}

    def get(self, key, default=None):
        return self._values.get(key, default)

    def get_active_media_server(self):
        return 'plex'


def _build_deps(**overrides) -> AutomationDeps:
    defaults = dict(
        engine=object(),
        state=AutomationState(),
        config_manager=_StubConfig(),
        update_progress=lambda *a, **k: None,
        logger=_StubLogger(),
        get_database=lambda: object(),
        spotify_client=None,
        tidal_client=None,
        web_scan_manager=None,
        process_wishlist_automatically=lambda **k: None,
        process_watchlist_scan_automatically=lambda **k: None,
        is_wishlist_actually_processing=lambda: False,
        is_watchlist_actually_scanning=lambda: False,
        get_watchlist_scan_state=lambda: {},
        run_playlist_discovery_worker=lambda *a, **k: None,
        run_sync_task=lambda *a, **k: None,
        run_playlist_organize_download=lambda **k: {'status': 'skipped'},
        missing_download_executor=None,
        load_sync_status_file=lambda: {},
        get_deezer_client=lambda: None,
        parse_youtube_playlist=lambda url: None,
        get_sync_states=lambda: {},
        set_db_update_automation_id=lambda v: None,
        get_db_update_state=lambda: {},
        db_update_lock=threading.Lock(),
        db_update_executor=None,
        run_db_update_task=lambda *a, **k: None,
        run_deep_scan_task=lambda *a, **k: None,
        get_duplicate_cleaner_state=lambda: {},
        duplicate_cleaner_lock=threading.Lock(),
        duplicate_cleaner_executor=None,
        run_duplicate_cleaner=lambda: None,
        run_repair_job_now=lambda *a, **k: True,
        download_orchestrator=None,
        run_async=lambda coro: None,
        tasks_lock=threading.Lock(),
        get_download_batches=lambda: {},
        get_download_tasks=lambda: {},
        sweep_empty_download_directories=lambda: 0,
        get_staging_path=lambda: '/staging',
        docker_resolve_path=lambda p: p,
        get_current_profile_id=lambda: 1,
        get_watchlist_scanner=lambda spc: None,
        get_app=lambda: None,
        get_beatport_data_cache=lambda: {'cache_lock': threading.Lock(), 'homepage': {}},
        init_automation_progress=lambda *a, **k: None,
        record_progress_history=lambda *a, **k: None,
        build_personalized_manager=lambda: None,
    )
    defaults.update(overrides)
    return AutomationDeps(**defaults)  # type: ignore[arg-type]


# ─── database_update / deep_scan ──────────────────────────────────────


class _StubExecutor:
    def __init__(self):
        self.submits: List[tuple] = []

    def submit(self, fn, *args, **kwargs):
        self.submits.append((fn, args, kwargs))


class TestDatabaseUpdate:
    def test_already_running_returns_skipped(self):
        state = {'status': 'running'}
        deps = _build_deps(get_db_update_state=lambda: state)
        result = auto_start_database_update({}, deps)
        assert result == {'status': 'skipped', 'reason': 'Database update already running'}

    def test_set_db_update_automation_id_called(self):
        # Handler must propagate the automation id through the deps
        # setter so the legacy global stays in sync.
        captured: List[Any] = []
        state = {'status': 'idle'}
        # Make the polling loop terminate immediately by flipping
        # the status as soon as it's set to 'running'.
        executor = _StubExecutor()

        def fake_task(*_a, **_k):
            state['status'] = 'finished'

        executor.submit = lambda fn, *a, **k: fake_task()
        deps = _build_deps(
            get_db_update_state=lambda: state,
            db_update_executor=executor,
            set_db_update_automation_id=lambda v: captured.append(v),
            run_db_update_task=fake_task,
        )
        # Replace time.sleep so we don't actually wait
        import core.automation.handlers.database_update as module
        original = module.time.sleep
        module.time.sleep = lambda _: None
        try:
            result = auto_start_database_update({'_automation_id': 'auto-1'}, deps)
        finally:
            module.time.sleep = original
        assert captured == ['auto-1']
        assert result['status'] == 'completed'


    def test_auto_start_database_update_resets_last_progress_at_heartbeat(self):
        # A stale last_progress_at from the prior hour must be updated
        # to now upon launch so the watchdog does not falsely declare
        # a stall at second 0 (#859).
        import time
        from core.database_update_health import is_db_update_stalled

        old_epoch = time.time() - 3600
        state = {'status': 'idle', 'last_progress_at': old_epoch}
        executor = _StubExecutor()

        def fake_task(*_a, **_k):
            # Check state while the task is supposedly running
            assert state['status'] == 'running'
            assert state['last_progress_at'] > old_epoch
            assert abs(state['last_progress_at'] - time.time()) < 5.0
            assert is_db_update_stalled(state, time.time()) is False
            state['status'] = 'finished'

        executor.submit = lambda fn, *a, **k: fake_task()
        deps = _build_deps(
            get_db_update_state=lambda: state,
            db_update_executor=executor,
            run_db_update_task=fake_task,
        )
        import core.automation.handlers.database_update as module
        original = module.time.sleep
        module.time.sleep = lambda _: None
        try:
            result = auto_start_database_update({'_automation_id': 'auto-hb'}, deps)
        finally:
            module.time.sleep = original
        assert result['status'] == 'completed'
        assert state['last_progress_at'] > old_epoch


    def test_a_beating_scan_with_no_artist_done_is_not_stalled(self, monkeypatch):
        """a Navidrome album census reads 250k albums before the first artist
        is processed: 85 minutes with the counts still, beating all along.
        The handler's watchdog failed it as stalled after 30 minutes."""
        import types
        import core.automation.handlers.database_update as module

        clock = {'now': 1_000_000.0}
        state = {'status': 'idle'}
        executor = _StubExecutor()

        def fake_sleep(seconds):
            clock['now'] += seconds
            if state.get('status') == 'running':
                state['last_progress_at'] = clock['now']  # the scan's heartbeat
                if clock['now'] - 1_000_000.0 > 85 * 60:
                    state['status'] = 'finished'

        monkeypatch.setattr(module, 'time', types.SimpleNamespace(
            time=lambda: clock['now'], sleep=fake_sleep))
        deps = _build_deps(get_db_update_state=lambda: state, db_update_executor=executor)
        result = auto_start_database_update({'_automation_id': 'auto-census'}, deps)
        assert result['status'] == 'completed'

    def test_a_silent_scan_is_still_stalled(self, monkeypatch):
        import types
        import core.automation.handlers.database_update as module

        clock = {'now': 1_000_000.0}
        state = {'status': 'idle'}

        def fake_sleep(seconds):
            clock['now'] += seconds

        monkeypatch.setattr(module, 'time', types.SimpleNamespace(
            time=lambda: clock['now'], sleep=fake_sleep))
        deps = _build_deps(get_db_update_state=lambda: state, db_update_executor=_StubExecutor())
        result = auto_start_database_update({'_automation_id': 'auto-silent'}, deps)
        assert result == {'status': 'error', 'reason': 'Stalled (no progress)',
                          '_manages_own_progress': True}


class TestDeepScan:
    def test_already_running_returns_skipped(self):
        state = {'status': 'running'}
        deps = _build_deps(get_db_update_state=lambda: state)
        result = auto_deep_scan_library({}, deps)
        assert result == {'status': 'skipped', 'reason': 'Database update already running'}

    def test_auto_deep_scan_resets_last_progress_at_heartbeat(self):
        import time
        from core.database_update_health import is_db_update_stalled

        old_epoch = time.time() - 3600
        state = {'status': 'idle', 'last_progress_at': old_epoch}
        executor = _StubExecutor()

        def fake_task(*_a, **_k):
            assert state['status'] == 'running'
            assert state['last_progress_at'] > old_epoch
            assert is_db_update_stalled(state, time.time()) is False
            state['status'] = 'finished'

        executor.submit = lambda fn, *a, **k: fake_task()
        deps = _build_deps(
            get_db_update_state=lambda: state,
            db_update_executor=executor,
            run_deep_scan_task=fake_task,
        )
        import core.automation.handlers.database_update as module
        original = module.time.sleep
        module.time.sleep = lambda _: None
        try:
            result = auto_deep_scan_library({'_automation_id': 'auto-deep-hb'}, deps)
        finally:
            module.time.sleep = original
        assert result['status'] == 'completed'
        assert state['last_progress_at'] > old_epoch


# ─── duplicate_cleaner ────────────────────────────────────────────────


class TestDuplicateCleaner:
    def test_already_running_returns_skipped(self):
        state = {'status': 'running'}
        deps = _build_deps(get_duplicate_cleaner_state=lambda: state)
        result = auto_run_duplicate_cleaner({}, deps)
        assert result == {'status': 'skipped', 'reason': 'Duplicate cleaner already running'}


# ─── quality_scanner ──────────────────────────────────────────────────


class TestQualityScanner:
    def test_triggers_the_job_that_now_owns_the_outcome(self):
        """There is no quality-scan job left to trigger.

        Queueing an upgrade candidate is what the wanted projection does
        continuously; `monitoring_list_reconcile` mirrors the result. A saved
        automation keeps its action name and now runs the job that actually
        produces the outcome it was written for, instead of erroring on a job
        that no longer exists.
        """
        triggered = []
        deps = _build_deps(
            run_repair_job_now=lambda job_id, **kwargs: triggered.append(
                (job_id, kwargs.get('scope'))
            ) or True
        )
        result = auto_start_quality_scan({}, deps)
        assert triggered == [(
            'monitoring_list_reconcile',
            {'compatibility_source': 'start_quality_scan'},
        )]
        assert result['status'] == 'completed'
        assert result['triggered'] is True

    def test_error_when_worker_unavailable(self):
        deps = _build_deps(run_repair_job_now=lambda job_id, **kwargs: None)
        result = auto_start_quality_scan({}, deps)
        assert result['status'] == 'skipped'

    def test_it_asks_the_worker_to_respect_the_toggle(self):
        """#1207: wishx switched the job off and his import automation kept
        force-running it. an automation is not a Run Now click."""
        seen = {}

        def _run(job_id, **kw):
            seen.update({'job': job_id, **kw})
            return True

        auto_start_quality_scan({}, _build_deps(run_repair_job_now=_run))
        assert seen == {
            'job': 'monitoring_list_reconcile',
            'scope': {'compatibility_source': 'start_quality_scan'},
            'respect_enabled': True,
        }

    def test_a_disabled_job_reads_as_skipped_not_failed(self):
        """Turning a job off is a choice, not a fault. #1192 already taught us
        this automation cries wolf, so a refusal must not look like an error."""
        deps = _build_deps(run_repair_job_now=lambda job_id, **kw: False)
        result = auto_start_quality_scan({}, deps)
        assert result['status'] == 'skipped'
        assert 'disabled' in result['reason']


# ─── run_repair_job ───────────────────────────────────────────────────


class TestRunRepairJob:
    def _record(self, answer=True):
        calls = []

        def _run(job_id, **kw):
            calls.append((job_id, kw))
            return answer(job_id) if callable(answer) else answer

        return calls, _run

    def test_runs_the_chosen_job_respecting_its_toggle(self):
        calls, run = self._record()
        result = auto_run_repair_job({'job_id': 'audio_corruption_detector'},
                                     _build_deps(run_repair_job_now=run))
        assert calls == [('audio_corruption_detector', {'respect_enabled': True})]
        assert result['status'] == 'completed'
        assert result['jobs'] == 'audio_corruption_detector'

    def test_all_queues_only_the_jobs_that_are_switched_on(self):
        from core.repair_jobs import get_all_jobs
        calls, run = self._record(lambda job_id: job_id in ('audio_corruption_detector', 'dead_file_cleaner'))
        result = auto_run_repair_job({'job_id': 'all'}, _build_deps(run_repair_job_now=run))
        assert {job for job, _ in calls} == set(get_all_jobs())
        assert all(kw == {'respect_enabled': True} for _, kw in calls)
        assert result['queued'] == 2

    def test_a_switched_off_job_is_skipped_not_failed(self):
        _, run = self._record(False)
        result = auto_run_repair_job({'job_id': 'audio_corruption_detector'},
                                     _build_deps(run_repair_job_now=run))
        assert result['status'] == 'skipped'
        assert 'switched off' in result['reason']

    def test_an_unknown_job_is_an_error_and_queues_nothing(self):
        calls, run = self._record()
        result = auto_run_repair_job({'job_id': 'no_such_job'}, _build_deps(run_repair_job_now=run))
        assert result['status'] == 'error'
        assert calls == []

    def test_a_saved_automation_keeps_working_across_a_job_rename(self):
        calls, run = self._record()
        result = auto_run_repair_job({'job_id': 'lib2_wishlist_reconcile'},
                                     _build_deps(run_repair_job_now=run))
        assert calls == [('monitoring_list_reconcile', {'respect_enabled': True})]
        assert result['status'] == 'completed'

    def test_a_retired_job_is_skipped_not_failed(self):
        calls, run = self._record()
        result = auto_run_repair_job({'job_id': 'quality_upgrade_scan'},
                                     _build_deps(run_repair_job_now=run))
        assert result['status'] == 'skipped' and calls == []

    def test_the_block_lists_every_registered_job(self):
        from core.automation.blocks import blocks_for_scope
        from core.repair_jobs import get_all_jobs
        block = next(a for a in blocks_for_scope('music')['actions'] if a['type'] == 'run_repair_job')
        values = {o['value'] for o in block['config_fields'][0]['options']}
        assert values == {'all', *get_all_jobs()}
        assert block['category'] == 'Maintenance'
        video = {a['type'] for a in blocks_for_scope('video')['actions']}
        assert 'run_repair_job' not in video


# ─── clear_quarantine ────────────────────────────────────────────────


class TestClearQuarantine:
    def test_no_quarantine_folder_returns_zero(self, tmp_path):
        # Point at a non-existent path.
        deps = _build_deps(
            config_manager=_StubConfig({'soulseek.download_path': str(tmp_path / 'nonexistent')}),
            docker_resolve_path=lambda p: p,
        )
        result = auto_clear_quarantine({}, deps)
        assert result == {'status': 'completed', 'removed': '0'}

    def test_clears_files_from_quarantine(self, tmp_path):
        download_path = tmp_path
        quarantine_path = download_path / 'ss_quarantine'
        quarantine_path.mkdir()
        (quarantine_path / 'a.flac').write_bytes(b'')
        (quarantine_path / 'b.flac').write_bytes(b'')
        deps = _build_deps(
            config_manager=_StubConfig({'soulseek.download_path': str(download_path)}),
            docker_resolve_path=lambda p: p,
        )
        result = auto_clear_quarantine({}, deps)
        assert result == {'status': 'completed', 'removed': '2'}


# ─── cleanup_wishlist ────────────────────────────────────────────────


class TestCleanupWishlist:
    def test_returns_count_from_db(self):
        class _DB:
            def remove_wishlist_duplicates(self, profile_id):
                assert profile_id == 1
                return 7

        deps = _build_deps(get_database=lambda: _DB())
        result = auto_cleanup_wishlist({}, deps)
        assert result == {'status': 'completed', 'removed': '7'}

    def test_returns_zero_when_db_returns_falsey(self):
        class _DB:
            def remove_wishlist_duplicates(self, profile_id):
                return None

        deps = _build_deps(get_database=lambda: _DB())
        result = auto_cleanup_wishlist({}, deps)
        assert result == {'status': 'completed', 'removed': '0'}


# ─── update_discovery_pool ───────────────────────────────────────────


class TestUpdateDiscoveryPool:
    def test_success(self):
        called: List[Any] = []

        class _Scanner:
            def update_discovery_pool_incremental(self, profile_id, force=False):
                called.append((profile_id, force))

        deps = _build_deps(
            get_watchlist_scanner=lambda spc: _Scanner(),
            get_current_profile_id=lambda: 7,
        )
        result = auto_update_discovery_pool({}, deps)
        assert result['status'] == 'completed'
        assert result['_manages_own_progress'] is True
        # A plain (scheduled/event) run keeps the 6-hour cooldown (#1719).
        assert called == [(7, False)]

    def test_manual_run_forces_past_cooldown(self):
        # #1719: a Run Now press injects _manual_run — the refresh must
        # not be skipped by the scanner's 6-hour "recently updated" check.
        called: List[Any] = []

        class _Scanner:
            def update_discovery_pool_incremental(self, profile_id, force=False):
                called.append((profile_id, force))

        deps = _build_deps(
            get_watchlist_scanner=lambda spc: _Scanner(),
            get_current_profile_id=lambda: 7,
        )
        result = auto_update_discovery_pool({'_manual_run': True}, deps)
        assert result['status'] == 'completed'
        assert called == [(7, True)]

    def test_exception_swallowed(self):
        def boom(_):
            raise RuntimeError('scanner down')

        deps = _build_deps(get_watchlist_scanner=boom)
        result = auto_update_discovery_pool({}, deps)
        assert result['status'] == 'error'
        assert 'scanner down' in result['reason']


# ─── backup_database ─────────────────────────────────────────────────


class TestBackupDatabase:
    def test_missing_database_returns_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'no.db'))
        deps = _build_deps()
        result = auto_backup_database({}, deps)
        assert result == {'status': 'error', 'reason': 'Database file not found'}


# ─── clean_search_history ────────────────────────────────────────────


class TestCleanSearchHistory:
    def test_soulseek_inactive_skips(self):
        deps = _build_deps(
            config_manager=_StubConfig({'download_source.mode': 'tidal'}),
        )
        result = auto_clean_search_history({}, deps)
        assert result == {'status': 'skipped'}

    def test_no_orchestrator_skips(self):
        deps = _build_deps(
            config_manager=_StubConfig({'download_source.mode': 'soulseek'}),
            download_orchestrator=None,
        )
        result = auto_clean_search_history({}, deps)
        assert result == {'status': 'skipped'}


# ─── clean_completed_downloads ───────────────────────────────────────


class TestCleanCompletedDownloads:
    def test_active_batches_skip(self):
        # Active batch present → handler returns 'completed' without doing anything.
        deps = _build_deps(
            get_download_batches=lambda: {'b1': {'phase': 'downloading'}},
            get_download_tasks=lambda: {},
        )
        result = auto_clean_completed_downloads({}, deps)
        assert result == {'status': 'completed'}


# ─── run_script ──────────────────────────────────────────────────────


class TestRunScript:
    def test_no_script_name_returns_error(self):
        deps = _build_deps()
        result = auto_run_script({}, deps)
        assert result == {'status': 'error', 'error': 'No script selected'}

    def test_path_traversal_blocked(self, tmp_path):
        scripts_dir = tmp_path / 'scripts'
        scripts_dir.mkdir()
        # Place a script OUTSIDE the scripts dir + try to reach it
        # via ../ traversal.
        evil = tmp_path / 'evil.sh'
        evil.write_text('#!/bin/bash\necho evil')
        deps = _build_deps(
            config_manager=_StubConfig({'scripts.path': str(scripts_dir)}),
            docker_resolve_path=lambda p: p,
        )
        result = auto_run_script({'script_name': '../evil.sh'}, deps)
        assert result['status'] == 'error'
        assert 'path traversal' in result['error'].lower()

    def test_missing_script_returns_error(self, tmp_path):
        scripts_dir = tmp_path / 'scripts'
        scripts_dir.mkdir()
        deps = _build_deps(
            config_manager=_StubConfig({'scripts.path': str(scripts_dir)}),
        )
        result = auto_run_script({'script_name': 'no_such_script.sh'}, deps)
        assert result['status'] == 'error'
        assert 'not found' in result['error'].lower()


# ─── search_and_download ─────────────────────────────────────────────


class TestSearchAndDownload:
    def test_no_query_returns_error(self):
        deps = _build_deps()
        result = auto_search_and_download({}, deps)
        assert result == {'status': 'error', 'error': 'No search query provided'}

    def test_query_from_event_data_used(self):
        captured_queries: List[str] = []

        class _Orchestrator:
            async def search_and_download_best(self, q):
                captured_queries.append(q)
                return 'dl-id-123'

        deps = _build_deps(
            download_orchestrator=_Orchestrator(),
            run_async=lambda coro: 'dl-id-123',
        )
        result = auto_search_and_download(
            {'_event_data': {'query': 'Adele Hello'}}, deps,
        )
        assert result['status'] == 'completed'
        assert result['query'] == 'Adele Hello'
        assert result['download_id'] == 'dl-id-123'

    def test_no_match_returns_not_found(self):
        class _Orchestrator:
            async def search_and_download_best(self, q):
                return None

        deps = _build_deps(
            download_orchestrator=_Orchestrator(),
            run_async=lambda coro: None,
        )
        result = auto_search_and_download({'query': 'xyz'}, deps)
        assert result['status'] == 'not_found'
        assert result['query'] == 'xyz'


# ─── full_cleanup: the quarantine step ────────────────────────────────


class TestFullCleanupQuarantineStep:
    """full_cleanup carried its own copy of the quarantine walk; it now calls
    core.library.cleanup like the route and clear_quarantine do. Pinned end
    to end, the other steps stubbed to no-ops."""

    def _deps(self, tmp_path):
        from core.automation.handlers.download_cleanup import auto_full_cleanup
        lines: List[Dict[str, Any]] = []
        deps = _build_deps(
            config_manager=_StubConfig({'soulseek.download_path': str(tmp_path),
                                        'soulseek.auto_clear_searches': False}),
            update_progress=lambda automation_id, **kw: lines.append(kw),
            get_staging_path=lambda: str(tmp_path / 'no-staging'),
        )
        return auto_full_cleanup, deps, lines

    def test_clears_the_quarantine_and_reports_the_count(self, tmp_path, monkeypatch):
        from core.downloads import cleanup as dl_cleanup
        monkeypatch.setattr(dl_cleanup, 'sweep_orphaned_download_audio', lambda *a, **k: [])
        q = tmp_path / 'ss_quarantine'
        q.mkdir()
        (q / '20200101_120000_a.flac.quarantined').write_bytes(b'')   # years old
        (q / '20200101_120000_album').mkdir()
        run, deps, lines = self._deps(tmp_path)
        result = run({}, deps)
        assert result['status'] == 'completed'
        assert result['quarantine_removed'] == '2'
        assert os.listdir(q) == []
        assert {'log_line': 'Quarantine: removed 2 items older than 7 days, kept 0',
                'log_type': 'success'} in lines

    def test_a_file_still_under_review_survives_the_12_hour_sweep(self, tmp_path, monkeypatch):
        # the seeded Full Cleanup runs every 12 h: it used to empty files
        # quarantined minutes earlier, before anyone could approve them, while
        # quarantine_source_blocks kept their sources blocked for good
        from datetime import datetime
        from core.downloads import cleanup as dl_cleanup
        monkeypatch.setattr(dl_cleanup, 'sweep_orphaned_download_audio', lambda *a, **k: [])
        q = tmp_path / 'ss_quarantine'
        q.mkdir()
        stem = datetime.now().strftime('%Y%m%d_%H%M%S') + '_07. Artist - Track'
        (q / (stem + '.flac.quarantined')).write_bytes(b'')
        (q / (stem + '.json')).write_text('{}')
        run, deps, lines = self._deps(tmp_path)
        result = run({}, deps)
        assert result['quarantine_removed'] == '0'
        assert sorted(os.listdir(q)) == [stem + '.flac.quarantined', stem + '.json']

    def test_keep_days_zero_keeps_the_old_empty_everything(self, tmp_path, monkeypatch):
        from datetime import datetime
        from core.downloads import cleanup as dl_cleanup
        monkeypatch.setattr(dl_cleanup, 'sweep_orphaned_download_audio', lambda *a, **k: [])
        q = tmp_path / 'ss_quarantine'
        q.mkdir()
        (q / (datetime.now().strftime('%Y%m%d_%H%M%S') + '_x.json')).write_text('{}')
        run, deps, lines = self._deps(tmp_path)
        deps.config_manager._values['quarantine.keep_days'] = 0
        result = run({}, deps)
        assert result['quarantine_removed'] == '1' and os.listdir(q) == []
        assert {'log_line': 'Quarantine: removed 1 items', 'log_type': 'success'} in lines

    def test_a_missing_quarantine_is_zero(self, tmp_path, monkeypatch):
        from core.downloads import cleanup as dl_cleanup
        monkeypatch.setattr(dl_cleanup, 'sweep_orphaned_download_audio', lambda *a, **k: [])
        run, deps, lines = self._deps(tmp_path)
        result = run({}, deps)
        assert result['quarantine_removed'] == '0'
        assert {'log_line': 'Quarantine: removed 0 items', 'log_type': 'info'} in lines
