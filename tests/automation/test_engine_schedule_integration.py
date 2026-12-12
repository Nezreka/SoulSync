"""Engine-level integration tests for the next_run_at refactor (PR 2).

PR 1 lifted next-run computation into ``core/automation/schedule.py``
as a pure function. PR 2 wires the engine through it — three setup
methods (daily / weekly / monthly) collapse to one ``_setup_timed_trigger``
helper, ``_finish_run`` drops its inline daily / weekly arithmetic,
and ``monthly_time`` becomes a real registered trigger type.

These tests pin the integration surface:
- ``_finish_run`` dispatches through ``next_run_at`` for every trigger
  type with the right args (trigger_type, trigger_config, now_utc,
  default_tz) and serialises the result into the DB ``next_run`` column.
- Retry-delay short-circuit bypasses ``next_run_at`` (immediate
  reschedule on transient failure, not on the regular cadence).
- Error path swallows + writes None next_run instead of crashing.
- Backward-compat: existing daily / weekly rows without an explicit
  ``tz`` field use the engine's ``_default_tz`` (server-local IANA),
  preserving "every Monday 09:00 server-local" behaviour.
- New ``monthly_time`` trigger registers in ``_trigger_handlers`` and
  arms a timer correctly.
- ``_setup_timed_trigger`` honours an existing future ``next_run`` in
  the DB (lets manual edits / restart-resume survive).
- ``_dt_to_db_str`` correctly normalises aware + naive datetimes to
  the engine's naive-UTC string convention.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from core.automation_engine import (
    AutomationEngine,
    _dt_to_db_str,
    _resolve_system_default_tz,
)


def _utc(year, month, day, hour=0, minute=0, second=0):
    """Aware UTC datetime for test clarity — matches the convention
    used in tests/automation/test_schedule.py."""
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# _dt_to_db_str — engine-side serialiser for ``next_run_at`` results.
# ---------------------------------------------------------------------------


def test_dt_to_db_str_normalises_aware_utc():
    """Aware-UTC datetime → naive-UTC string the DB column expects.
    Format matches the engine's existing ``_utc_after``."""
    dt = _utc(2026, 5, 27, 14, 30, 0)
    assert _dt_to_db_str(dt) == '2026-05-27 14:30:00'


def test_dt_to_db_str_converts_aware_non_utc_to_utc_first():
    """An aware datetime in a non-UTC tz must be converted to UTC
    before stringifying — otherwise the DB column would silently
    hold a tz-shifted instant. This is the bug class the PR 1
    tests already cover at the next_run_at layer; pin it here so a
    future refactor that drops the ``.astimezone(UTC)`` step fails
    fast."""
    from zoneinfo import ZoneInfo
    la = ZoneInfo('America/Los_Angeles')
    dt = datetime(2026, 5, 27, 9, 0, 0, tzinfo=la)  # 09:00 PDT
    # 09:00 PDT (UTC-7) → 16:00 UTC.
    assert _dt_to_db_str(dt) == '2026-05-27 16:00:00'


def test_dt_to_db_str_assumes_naive_is_utc():
    """Defensive — naive inputs are assumed UTC (matches the engine's
    convention when parsing the DB column back out)."""
    dt = datetime(2026, 5, 27, 14, 30, 0)  # naive
    assert _dt_to_db_str(dt) == '2026-05-27 14:30:00'


# ---------------------------------------------------------------------------
# _resolve_system_default_tz — engine's tz fallback chain.
# ---------------------------------------------------------------------------


def test_resolve_system_default_tz_returns_iana_string():
    """The engine caches this at import time; the result must be a
    string (not a ZoneInfo object) so it can flow into next_run_at's
    ``default_tz`` param."""
    result = _resolve_system_default_tz()
    assert isinstance(result, str)
    assert len(result) > 0


def test_resolve_system_default_tz_falls_back_to_utc_when_tzlocal_missing():
    """tzlocal is in requirements but the engine should still boot
    without it — minimal Docker images / dev environments where
    tzlocal didn't install. Defensive fallback to UTC instead of
    crashing the engine."""
    with patch.dict('sys.modules', {'tzlocal': None}):
        # Force ImportError on the in-function import.
        import importlib
        import core.automation_engine as engine_mod
        importlib.reload(engine_mod)
        result = engine_mod._resolve_system_default_tz()
        assert result == 'UTC'
        # Reload again to restore normal state for subsequent tests.
        importlib.reload(engine_mod)


# ---------------------------------------------------------------------------
# Engine fixture — minimal AutomationEngine with mocked DB.
# ---------------------------------------------------------------------------


@pytest.fixture
def engine_with_db():
    """AutomationEngine wired to a mock DB. Used across the
    integration tests below — each test sets ``trigger_type`` and
    ``trigger_config`` on the mock's ``get_automation`` return value."""
    db_mock = MagicMock()
    db_mock.update_automation_run = MagicMock(return_value=True)
    db_mock.update_automation = MagicMock(return_value=True)
    db_mock.get_automation.return_value = None  # tests override
    engine = AutomationEngine(db_mock)
    engine._running = True
    return engine, db_mock


# ---------------------------------------------------------------------------
# _finish_run — single integration point with next_run_at.
# ---------------------------------------------------------------------------


def test_finish_run_dispatches_interval_trigger_through_next_run_at(engine_with_db):
    """Interval trigger flows through the same next_run_at call as
    daily/weekly/monthly — no special-case branch left in the engine
    for the legacy ``schedule`` type."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 6, 'unit': 'hours'}),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        mock_nra.return_value = _utc(2026, 5, 27, 18, 0)
        engine._finish_run(auto, 1, {'status': 'completed'}, error=None)
    assert mock_nra.called
    call = mock_nra.call_args
    assert call.args[0] == 'schedule'
    assert call.args[1] == {'interval': 6, 'unit': 'hours'}
    assert call.kwargs['default_tz'] == engine._default_tz


def test_finish_run_dispatches_daily_time_through_next_run_at(engine_with_db):
    """Daily trigger no longer has its own inline arithmetic — the
    refactor must route through next_run_at with the unmodified
    trigger_config so tz / time fields flow through cleanly."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '09:00', 'tz': 'America/Los_Angeles'}),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        mock_nra.return_value = _utc(2026, 5, 27, 16, 0)
        engine._finish_run(auto, 1, {}, error=None)
    assert mock_nra.call_args.args[0] == 'daily_time'
    assert mock_nra.call_args.args[1] == {'time': '09:00', 'tz': 'America/Los_Angeles'}


def test_finish_run_dispatches_weekly_time_through_next_run_at(engine_with_db):
    """Weekly trigger same as daily — single integration point."""
    engine, db_mock = engine_with_db
    cfg = {'time': '09:00', 'days': ['mon', 'wed', 'fri'], 'tz': 'America/Los_Angeles'}
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'weekly_time',
        'trigger_config': json.dumps(cfg),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        mock_nra.return_value = _utc(2026, 5, 27, 16, 0)
        engine._finish_run(auto, 1, {}, error=None)
    assert mock_nra.call_args.args[0] == 'weekly_time'
    assert mock_nra.call_args.args[1] == cfg


def test_finish_run_dispatches_monthly_time_through_next_run_at(engine_with_db):
    """New monthly_time trigger — added to _trigger_handlers in PR 2.
    Without this entry, the if-trigger_type-in-handlers gate above
    skips computation entirely and the DB next_run stays stale."""
    engine, db_mock = engine_with_db
    cfg = {'time': '09:00', 'day_of_month': 15, 'tz': 'America/Los_Angeles'}
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'monthly_time',
        'trigger_config': json.dumps(cfg),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        mock_nra.return_value = _utc(2026, 6, 15, 16, 0)
        engine._finish_run(auto, 1, {}, error=None)
    assert mock_nra.call_args.args[0] == 'monthly_time'


def test_finish_run_retry_delay_short_circuits_next_run_at(engine_with_db):
    """When a transient failure asks for a retry-delay reschedule
    (e.g. action handler returns ``status='retry'``), the next_run
    is just now+delay — NOT the regular schedule cadence. The
    refactor must preserve this short-circuit path."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '09:00'}),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        engine._finish_run(auto, 1, {}, error='boom', retry_delay_seconds=120)
    # next_run_at NOT called — we used the retry delay instead.
    mock_nra.assert_not_called()
    # DB write happened (with a next_run computed from now + 120s).
    assert db_mock.update_automation_run.called
    written = db_mock.update_automation_run.call_args.kwargs.get('next_run')
    assert written is not None


def test_finish_run_writes_none_when_next_run_at_returns_none(engine_with_db):
    """Defensive — next_run_at can return None for unknown trigger
    types or completely broken configs. The engine must write
    None to the DB rather than skip the update (which would leave
    a stale next_run sitting in the row forever)."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '09:00'}),
    }
    with patch('core.automation_engine.next_run_at', return_value=None):
        engine._finish_run(auto, 1, {}, error=None)
    assert db_mock.update_automation_run.called
    assert db_mock.update_automation_run.call_args.kwargs.get('next_run') is None


def test_finish_run_swallows_next_run_at_exception(engine_with_db):
    """next_run_at is pure so it shouldn't raise — but if it does
    (programmer error in the helper, weird tz lookup), the engine
    must not crash the finish-run cycle. Existing behaviour
    swallows + logs at debug; the refactor preserves that."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '09:00'}),
    }
    with patch('core.automation_engine.next_run_at', side_effect=RuntimeError('boom')):
        engine._finish_run(auto, 1, {}, error=None)
    # DB write still happens, just with None next_run.
    assert db_mock.update_automation_run.called


def test_finish_run_skips_next_run_for_event_triggers(engine_with_db):
    """Event-based triggers (not in _trigger_handlers) have no
    scheduled next-run — the existing gate must still skip them
    after the refactor."""
    engine, db_mock = engine_with_db
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'event',
        'trigger_config': json.dumps({}),
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        engine._finish_run(auto, 1, {}, error=None)
    mock_nra.assert_not_called()
    # update_automation_run still fires but with next_run=None.
    assert db_mock.update_automation_run.call_args.kwargs.get('next_run') is None


def test_finish_run_passes_engine_default_tz(engine_with_db):
    """Backward-compat: existing daily/weekly rows without ``tz`` in
    their config must use the engine's ``_default_tz`` (server-local
    IANA via tzlocal). Pre-fix, the engine implicitly used naive
    ``datetime.now()`` = server local; post-fix the explicit
    default_tz preserves that behaviour."""
    engine, db_mock = engine_with_db
    engine._default_tz = 'America/Los_Angeles'  # simulate server-local
    auto = {
        'id': 1, 'enabled': True,
        'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '09:00'}),  # NO tz field
    }
    with patch('core.automation_engine.next_run_at') as mock_nra:
        mock_nra.return_value = _utc(2026, 5, 27, 16, 0)
        engine._finish_run(auto, 1, {}, error=None)
    assert mock_nra.call_args.kwargs['default_tz'] == 'America/Los_Angeles'


# ---------------------------------------------------------------------------
# Trigger handler registration.
# ---------------------------------------------------------------------------


def test_engine_registers_monthly_time_trigger(engine_with_db):
    """``monthly_time`` joins schedule / daily_time / weekly_time in
    the _trigger_handlers registry — without this, calling
    ``schedule_automation`` on a monthly row falls through the
    ``trigger_type in self._trigger_handlers`` gate and the
    automation never gets armed."""
    engine, _ = engine_with_db
    assert 'monthly_time' in engine._trigger_handlers
    assert callable(engine._trigger_handlers['monthly_time'])


def test_engine_keeps_existing_trigger_registrations(engine_with_db):
    """Backward-compat: the refactor must not drop the historic
    trigger types. schedule / daily_time / weekly_time stay
    registered alongside the new monthly_time."""
    engine, _ = engine_with_db
    assert 'schedule' in engine._trigger_handlers
    assert 'daily_time' in engine._trigger_handlers
    assert 'weekly_time' in engine._trigger_handlers


# ---------------------------------------------------------------------------
# _setup_timed_trigger — shared skeleton for daily / weekly / monthly.
# ---------------------------------------------------------------------------


def test_setup_monthly_time_trigger_writes_next_run_and_arms_timer(engine_with_db):
    """Sanity check that the new monthly handler actually wires up
    a timer (it's the new-shaped trigger so a "no timer armed"
    regression would otherwise be silent — the automation just
    never fires)."""
    engine, db_mock = engine_with_db
    db_mock.get_automation.return_value = {'id': 1, 'next_run': None}
    with patch('core.automation_engine.threading.Timer') as mock_timer_cls:
        mock_timer = MagicMock()
        mock_timer_cls.return_value = mock_timer
        engine._setup_monthly_time_trigger(
            1, {'time': '09:00', 'day_of_month': 15, 'tz': 'UTC'},
        )
    # Timer armed.
    assert mock_timer.start.called
    # next_run written to DB.
    assert db_mock.update_automation.called
    written = db_mock.update_automation.call_args.kwargs.get('next_run')
    assert written is not None and isinstance(written, str)


def test_setup_timed_trigger_honours_future_db_next_run(engine_with_db):
    """If the DB row already has a future ``next_run`` (e.g. a
    manual edit, or a process restart picking up where it left
    off), the setup must keep that instant — not recompute from
    scratch. Matches the existing interval-path behaviour and
    prevents losing pending retries."""
    engine, db_mock = engine_with_db
    # Far-future next_run in the DB.
    future = (datetime.now(timezone.utc) + timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S')
    db_mock.get_automation.return_value = {'id': 1, 'next_run': future}
    with patch('core.automation_engine.threading.Timer') as mock_timer_cls:
        mock_timer_cls.return_value = MagicMock()
        engine._setup_daily_time_trigger(1, {'time': '09:00', 'tz': 'UTC'})
    # Engine writes the EXISTING next_run back (the if-future-in-DB
    # branch overrides the freshly-computed delay).
    written = db_mock.update_automation.call_args.kwargs.get('next_run')
    assert written == future


def test_setup_timed_trigger_skips_when_next_run_at_returns_none(engine_with_db):
    """If next_run_at can't compute a valid next-run (e.g. broken
    config that defeats every defensive fallback in the helper),
    the setup must NOT arm a timer with bogus delay. Skip-with-log
    is safer than scheduling-for-the-past or scheduling-immediately."""
    engine, db_mock = engine_with_db
    db_mock.get_automation.return_value = {'id': 1, 'next_run': None}
    with patch('core.automation_engine.next_run_at', return_value=None), \
         patch('core.automation_engine.threading.Timer') as mock_timer_cls:
        engine._setup_monthly_time_trigger(1, {})
    # No timer armed.
    mock_timer_cls.assert_not_called()


# ---------------------------------------------------------------------------
# End-to-end: real next_run_at + engine wiring (no mocks).
# ---------------------------------------------------------------------------


def test_end_to_end_monthly_schedule_produces_valid_db_string(engine_with_db):
    """No-mock smoke: monthly_time config flows from engine through
    the real next_run_at into a valid DB string. Catches any
    serialisation drift between PR 1 (helper returns aware UTC) and
    PR 2 (engine writes naive UTC string)."""
    engine, db_mock = engine_with_db
    engine._default_tz = 'UTC'
    db_mock.get_automation.return_value = {'id': 1, 'next_run': None}
    with patch('core.automation_engine.threading.Timer') as mock_timer_cls:
        mock_timer_cls.return_value = MagicMock()
        engine._setup_monthly_time_trigger(
            1, {'time': '09:00', 'day_of_month': 15},
        )
    written = db_mock.update_automation.call_args.kwargs['next_run']
    # Format matches the engine's existing _utcnow_str / _utc_after.
    parsed = datetime.strptime(written, '%Y-%m-%d %H:%M:%S')
    # Day-of-month is 15 in the user's tz (UTC here).
    assert parsed.day == 15
    assert parsed.hour == 9
    assert parsed.minute == 0


# ---------------------------------------------------------------------------
# System-automation seeding — owned_by / action_config (video side).
# ---------------------------------------------------------------------------


def test_ensure_system_automations_seeds_video_with_owned_by_and_mode():
    """The video post-download chain twins must seed with owned_by='video' so they
    stay off the music page; the standalone 'Scan Video Library' is NO LONGER seeded
    (superseded by the chain). Music system automations keep owned_by=None."""
    db = MagicMock()
    db.get_system_automation_by_action.return_value = None  # nothing seeded yet
    created = {}

    def _create(**kw):
        created[kw['action_type']] = kw
        return 'id-' + kw['action_type']

    db.create_automation.side_effect = _create

    engine = AutomationEngine(db)
    engine.ensure_system_automations()

    # The standalone scheduled scan is gone; the chain twins are seeded, video-tagged.
    assert 'video_scan_library' not in created
    assert created['video_scan_server']['owned_by'] == 'video'
    assert created['video_update_database']['owned_by'] == 'video'
    assert json.loads(created['video_update_database']['action_config']) == {'mode': 'incremental'}

    # Music automations stay owned_by=None (shown on the music page).
    assert created['scan_library']['owned_by'] is None
    assert json.loads(created['scan_library']['action_config']) == {}


def test_video_scan_library_system_automation_is_cleaned_up():
    """The obsolete standalone 'Scan Video Library' system automation is deleted when
    present (superseded by the post-download chain). No stuck flag — it just keys off
    the lookup, so once the row is gone it no-ops."""
    # present → deleted (matches only the is_system-seeded row)
    db = MagicMock()
    db.get_system_automation_by_action.return_value = {'id': 99, 'is_system': 1}
    AutomationEngine(db)._fix_video_scan_default()
    db.delete_automation.assert_any_call(99)

    # absent (already gone) → idempotent no-op, never errors or deletes
    db2 = MagicMock()
    db2.get_system_automation_by_action.return_value = None
    AutomationEngine(db2)._fix_video_scan_default()
    db2.delete_automation.assert_not_called()


def _airing_row(trigger_type, cfg):
    return {'id': 42, 'is_system': 1, 'trigger_type': trigger_type,
            'trigger_config': json.dumps(cfg)}


def test_airing_automation_moves_off_the_daily_slot():
    """Boulder, Oct 27 2026: the 01:00 airing run was skipped on Oct 21, 24 and
    27, each time because the server was restarting across the slot (a timed
    trigger's missed slot is discarded). The shipped daily-01:00 row moves onto a
    4-hour interval, which the engine catches up after a restart."""
    db = MagicMock()
    db.get_system_automation_by_action.return_value = _airing_row('daily_time', {'time': '01:00'})
    AutomationEngine(db)._fix_airing_automation_schedule()

    db.update_automation.assert_called_once()
    args, kwargs = db.update_automation.call_args
    assert args[0] == 42
    assert kwargs['trigger_type'] == 'schedule'
    assert json.loads(kwargs['trigger_config']) == {'interval': 4, 'unit': 'hours'}
    assert kwargs['next_run']            # armed to run soon, not a full interval out


def test_airing_automation_moves_the_older_24h_interval_too():
    for cfg in ({'interval': 24, 'unit': 'hours'}, {'interval': 1, 'unit': 'days'}):
        db = MagicMock()
        db.get_system_automation_by_action.return_value = _airing_row('schedule', cfg)
        AutomationEngine(db)._fix_airing_automation_schedule()
        _args, kwargs = db.update_automation.call_args
        assert json.loads(kwargs['trigger_config']) == {'interval': 4, 'unit': 'hours'}


def test_airing_automation_migration_is_idempotent():
    """Once the row is on the interval, re-running the migration is a no-op."""
    db = MagicMock()
    db.get_system_automation_by_action.return_value = _airing_row(
        'schedule', {'interval': 4, 'unit': 'hours'})
    AutomationEngine(db)._fix_airing_automation_schedule()
    db.update_automation.assert_not_called()

    # absent (fresh install, created straight from the spec) → no-op, never errors
    db2 = MagicMock()
    db2.get_system_automation_by_action.return_value = None
    AutomationEngine(db2)._fix_airing_automation_schedule()
    db2.update_automation.assert_not_called()


def test_airing_migration_preserves_hand_tuned_trigger():
    # a time or interval the user picked is theirs: only the shapes the seeder
    # shipped are rewritten
    for trig, cfg in (('weekly_time', {'time': '09:00', 'days': ['sun']}),
                      ('daily_time', {'time': '06:30'}),
                      ('schedule', {'interval': 12, 'unit': 'hours'})):
        db = MagicMock()
        db.get_system_automation_by_action.return_value = _airing_row(trig, cfg)
        AutomationEngine(db)._fix_airing_automation_schedule()
        db.update_automation.assert_not_called()


def test_airing_spec_is_an_interval_with_a_boot_delay():
    from core.automation_engine import SYSTEM_AUTOMATIONS
    spec = next(s for s in SYSTEM_AUTOMATIONS if s['action_type'] == 'video_add_airing_episodes')
    assert spec['trigger_type'] == 'schedule'
    assert spec['trigger_config'] == {'interval': 4, 'unit': 'hours'}
    assert spec['initial_delay']


def test_deep_scan_migration_preserves_hand_tuned_trigger():
    # a user who changed a deep scan to daily_time must NOT get it rewritten
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: {
        'id': 7, 'is_system': 1, 'trigger_type': 'daily_time',
        'trigger_config': json.dumps({'time': '04:00'})}
    AutomationEngine(db)._fix_deep_scan_schedules()
    db.update_automation.assert_not_called()


def test_deep_scan_migration_ignores_non_7d_schedule():
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: {
        'id': 7, 'is_system': 1, 'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 3, 'unit': 'days'})}
    AutomationEngine(db)._fix_deep_scan_schedules()
    db.update_automation.assert_not_called()


def test_deep_scans_migrate_to_fixed_weekly_times():
    """The two video deep scans move from a rolling 7-day interval to fixed weekly
    times — TV Mondays 02:00, Movies Tuesdays 02:00."""
    rows = {
        'video_deep_scan_tv': {'id': 7, 'is_system': 1, 'trigger_type': 'schedule',
                               'trigger_config': json.dumps({'interval': 7, 'unit': 'days'})},
        'video_deep_scan_movies': {'id': 8, 'is_system': 1, 'trigger_type': 'schedule',
                                   'trigger_config': json.dumps({'interval': 7, 'unit': 'days'})},
    }
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: rows.get(a)
    eng = AutomationEngine(db)
    eng._default_tz = 'UTC'
    eng._fix_deep_scan_schedules()

    by_id = {c.args[0]: c.kwargs for c in db.update_automation.call_args_list}
    assert json.loads(by_id[7]['trigger_config']) == {'time': '02:00', 'days': ['mon']}   # TV → Mon
    assert json.loads(by_id[8]['trigger_config']) == {'time': '02:00', 'days': ['tue']}   # Movies → Tue
    assert by_id[7]['trigger_type'] == 'weekly_time' and by_id[8]['trigger_type'] == 'weekly_time'
    assert by_id[7]['next_run'].endswith(' 02:00:00') and by_id[8]['next_run'].endswith(' 02:00:00')


def test_deep_scan_migration_is_idempotent_and_safe_when_absent():
    # already weekly_time → no-op (a hand-tuned day/time isn't reverted)
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: {
        'id': 7, 'is_system': 1, 'trigger_type': 'weekly_time',
        'trigger_config': json.dumps({'time': '05:00', 'days': ['sat']})}
    AutomationEngine(db)._fix_deep_scan_schedules()
    db.update_automation.assert_not_called()

    # absent (not seeded yet) → no-op, never errors
    db2 = MagicMock()
    db2.get_system_automation_by_action.return_value = None
    AutomationEngine(db2)._fix_deep_scan_schedules()
    db2.update_automation.assert_not_called()


def test_wishlist_processor_rename_removes_orphans_and_renames_youtube():
    """The Download→Process rename: a DB seeded under the old names has orphaned
    'Auto-Download Movie/Episode Wishlist' rows (dead action_type) — they're deleted (after
    lifting the is_system delete-guard); the YouTube row (action_type unchanged) is renamed
    in place, never deleted."""
    rows = {
        'video_download_movie_wishlist': {'id': 10, 'is_system': 1, 'name': 'Auto-Download Movie Wishlist'},
        'video_download_episode_wishlist': {'id': 11, 'is_system': 1, 'name': 'Auto-Download Episode Wishlist'},
        'video_process_youtube_wishlist': {'id': 12, 'is_system': 1, 'name': 'Auto-Download YouTube Wishlist'},
    }
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: rows.get(a)
    AutomationEngine(db)._fix_wishlist_processor_rename()

    db.delete_automation.assert_any_call(10)
    db.delete_automation.assert_any_call(11)
    # is_system=0 lifted on each orphan before deleting
    cleared = {c.args[0] for c in db.update_automation.call_args_list if c.kwargs.get('is_system') == 0}
    assert cleared == {10, 11}
    # youtube renamed (in place), NOT deleted
    renamed = [c for c in db.update_automation.call_args_list if c.kwargs.get('name')]
    assert renamed and renamed[0].args[0] == 12
    assert renamed[0].kwargs['name'] == 'Auto-Process YouTube Wishlist'
    assert all(c.args[0] != 12 for c in db.delete_automation.call_args_list)


def test_wishlist_processor_rename_is_idempotent_when_clean():
    # orphans already gone + youtube already renamed → no deletes, no rename
    rows = {'video_process_youtube_wishlist': {'id': 12, 'is_system': 1, 'name': 'Auto-Process YouTube Wishlist'}}
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda a: rows.get(a)
    AutomationEngine(db)._fix_wishlist_processor_rename()
    db.delete_automation.assert_not_called()
    assert not any(c.kwargs.get('name') for c in db.update_automation.call_args_list)



def test_rss_sync_migrates_legacy_hourly_system_row_to_15_minutes():
    db = MagicMock()
    db.get_system_automation_by_action.return_value = {
        'id': 77, 'is_system': 1, 'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 1, 'unit': 'hours'})}
    eng = AutomationEngine(db)
    eng._default_tz = 'UTC'
    eng._fix_rss_sync_cadence()

    db.update_automation.assert_called_once()
    args, kwargs = db.update_automation.call_args
    assert args[0] == 77
    assert json.loads(kwargs['trigger_config']) == {'interval': 15, 'unit': 'minutes'}
    assert kwargs['next_run']


def test_rss_sync_cadence_migration_leaves_custom_rows_alone():
    db = MagicMock()
    db.get_system_automation_by_action.return_value = {
        'id': 77, 'is_system': 1, 'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 5, 'unit': 'minutes'})}
    AutomationEngine(db)._fix_rss_sync_cadence()
    db.update_automation.assert_not_called()


# ---------------------------------------------------------------------------
# Fix 7: the seeder's interval branch is gated on trigger_type == 'schedule'.
# A timed spec (daily_time etc.) with initial_delay must NOT take the
# last_run/interval path — _calc_delay_seconds({'time': '03:30'}) yields a
# meaningless 3600, causing duplicate runs after restart.
# ---------------------------------------------------------------------------


def test_no_timed_spec_carries_initial_delay():
    from core.automation_engine import SYSTEM_AUTOMATIONS
    timed = {'daily_time', 'weekly_time', 'monthly_time'}
    bad = [s['name'] for s in SYSTEM_AUTOMATIONS
           if s.get('trigger_type') in timed and s.get('initial_delay') is not None]
    assert bad == [], f"timed specs must not set initial_delay (interval-path trap): {bad}"


def test_seeder_routes_timed_spec_with_initial_delay_to_schedule_path(monkeypatch):
    # regression: if someone puts initial_delay on a daily_time spec again,
    # the seeder must take the timed path (next_run_at), not the interval path.
    # deterministic: next_run_at is stubbed, so no wall-clock dependence.
    from datetime import datetime, timezone
    from unittest.mock import MagicMock
    import core.automation_engine as eng

    spec = {
        'name': 'Synthetic Daily', 'trigger_type': 'daily_time',
        'trigger_config': {'time': '03:30'}, 'action_type': 'synthetic_daily',
        'initial_delay': 1500,  # the trap: must be ignored for timed triggers
    }
    monkeypatch.setattr(eng, 'SYSTEM_AUTOMATIONS', [spec])

    sentinel = datetime(2030, 5, 6, 3, 30, tzinfo=timezone.utc)
    seen = {}
    def fake_next_run_at(trigger_type, trigger_config, **kw):
        seen['trigger_type'] = trigger_type
        seen['trigger_config'] = trigger_config
        return sentinel
    monkeypatch.setattr(eng, 'next_run_at', fake_next_run_at)

    db_mock = MagicMock()
    db_mock.get_system_automation_by_action.side_effect = [
        None, {'id': 99, 'next_run': None, 'last_run': None, 'last_error': None}]
    db_mock.create_automation.return_value = 99
    engine = eng.AutomationEngine(db_mock)
    for name in ('_fix_video_scan_default', '_fix_airing_automation_schedule',
                 '_fix_deep_scan_schedules', '_fix_wishlist_processor_rename',
                 '_fix_rss_sync_cadence', '_fix_orphaned_system_actions'):
        monkeypatch.setattr(engine, name, lambda: None)

    engine.ensure_system_automations()

    # the timed path was taken: next_run_at called with the spec's schedule
    assert seen.get('trigger_type') == 'daily_time'
    assert seen.get('trigger_config') == {'time': '03:30'}
    # and next_run was armed from its return (not now+1500s)
    armed = [c.kwargs['next_run'] for c in db_mock.update_automation.call_args_list
             if c.args[0] == 99 and 'next_run' in (c.kwargs or {})]
    assert armed, "seeder should have armed next_run for the timed spec"
    assert armed[0] == '2030-05-06 03:30:00' 


# ---------------------------------------------------------------------------
# Fix 9: refresh staleness — zero-show stamps, stale catch-up on boot.
# ---------------------------------------------------------------------------


def test_refresh_stale_catchup_arms_soon_run_when_stale(monkeypatch):
    from unittest.mock import MagicMock
    import core.automation_engine as eng

    db_mock = MagicMock()
    db_mock.get_system_automation_by_action.return_value = {
        'id': 55, 'enabled': 1, 'next_run': None}
    # video DB says 30 days old (well past the 24h catch-up threshold)
    fake_video_db = MagicMock()
    fake_video_db.calendar_schedule_freshness.return_value = {
        'refreshed_at': '2020-01-01 00:00:00', 'stale': True, 'age_days': 30}
    monkeypatch.setattr('api.video.get_video_db', lambda: fake_video_db)

    engine = eng.AutomationEngine(db_mock)
    engine._fix_refresh_stale_catchup()

    db_mock.update_automation.assert_called_once()
    args, kwargs = db_mock.update_automation.call_args
    assert args[0] == 55
    # next_run is ~5 min from now, not the next 23:00 slot
    from datetime import datetime, timezone
    nr_dt = datetime.strptime(kwargs['next_run'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    delta = (nr_dt - datetime.now(timezone.utc)).total_seconds()
    assert 0 < delta < 600, f"catch-up should be soon, got {kwargs['next_run']}"


def test_refresh_catchup_threshold_is_24h_not_7d(monkeypatch):
    # the catch-up threshold (~24h, missed daily run) is INDEPENDENT of the
    # 7-day UI staleness flag. 33h old (slept through 23:00) must catch up;
    # 12h old must not.
    from unittest.mock import MagicMock
    import core.automation_engine as eng

    for age_days, should_catch_up in [(1.375, True), (0.5, False), (None, True)]:
        db_mock = MagicMock()
        db_mock.get_system_automation_by_action.return_value = {
            'id': 55, 'enabled': 1, 'next_run': None}
        fake_video_db = MagicMock()
        fake_video_db.calendar_schedule_freshness.return_value = {
            'refreshed_at': '2020-01-01 00:00:00',
            'stale': (age_days or 999) > 7, 'age_days': age_days}
        monkeypatch.setattr('api.video.get_video_db', lambda: fake_video_db)

        eng.AutomationEngine(db_mock)._fix_refresh_stale_catchup()
        if should_catch_up:
            db_mock.update_automation.assert_called_once()
        else:
            db_mock.update_automation.assert_not_called()
        db_mock.reset_mock()


def test_refresh_stale_catchup_skips_when_fresh(monkeypatch):
    from unittest.mock import MagicMock
    import core.automation_engine as eng

    db_mock = MagicMock()
    db_mock.get_system_automation_by_action.return_value = {
        'id': 55, 'enabled': 1, 'next_run': None}
    fake_video_db = MagicMock()
    fake_video_db.calendar_schedule_freshness.return_value = {
        'refreshed_at': '2030-01-01 00:00:00', 'stale': False, 'age_days': 0.1}
    monkeypatch.setattr('api.video.get_video_db', lambda: fake_video_db)

    eng.AutomationEngine(db_mock)._fix_refresh_stale_catchup()
    db_mock.update_automation.assert_not_called()


def test_refresh_stale_catchup_does_not_clobber_imminent_next_run(monkeypatch):
    # a run ~30 min out is about to happen anyway — let it, don't re-arm
    from unittest.mock import MagicMock
    from datetime import datetime, timezone, timedelta
    import core.automation_engine as eng

    soon = (datetime.now(timezone.utc) + timedelta(minutes=30)).strftime('%Y-%m-%d %H:%M:%S')
    db_mock = MagicMock()
    db_mock.get_system_automation_by_action.return_value = {
        'id': 55, 'enabled': 1, 'next_run': soon}
    fake_video_db = MagicMock()
    fake_video_db.calendar_schedule_freshness.return_value = {
        'refreshed_at': None, 'stale': True, 'age_days': 30}
    monkeypatch.setattr('api.video.get_video_db', lambda: fake_video_db)

    eng.AutomationEngine(db_mock)._fix_refresh_stale_catchup()
    db_mock.update_automation.assert_not_called()


def test_refresh_catchup_fires_after_failed_run_distant_next_run(monkeypatch):
    # the audit's "(or the 23:00 run failed)" case: a failed run still advances
    # next_run by a full day, so a distant future next_run + stale stamp must
    # NOT suppress the catch-up
    from unittest.mock import MagicMock
    import core.automation_engine as eng

    db_mock = MagicMock()
    db_mock.get_system_automation_by_action.return_value = {
        'id': 55, 'enabled': 1, 'next_run': '2030-01-01 23:00:00'}
    fake_video_db = MagicMock()
    fake_video_db.calendar_schedule_freshness.return_value = {
        'refreshed_at': '2020-01-01 00:00:00', 'stale': True, 'age_days': 30}
    monkeypatch.setattr('api.video.get_video_db', lambda: fake_video_db)

    eng.AutomationEngine(db_mock)._fix_refresh_stale_catchup()
    db_mock.update_automation.assert_called_once()


# ---------------------------------------------------------------------------
# Startup keeps the row's own schedule (a user-tuned trigger) and does not
# rush a long job back 15 minutes after a failed run.
# ---------------------------------------------------------------------------


def _startup_rows(rows):
    """an engine over a db whose system rows are ``rows`` (by action type);
    returns the engine and the next_run each row got"""
    db = MagicMock()
    db.get_system_automation_by_action.side_effect = lambda action: rows.get(action)
    got = {}

    def _update(aid, **kw):
        if 'next_run' in kw:
            got[aid] = kw['next_run']
    db.update_automation.side_effect = _update
    return AutomationEngine(db), got


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime('%Y-%m-%d %H:%M:%S')


def test_a_deep_scan_moved_to_monthly_keeps_its_monthly_next_run():
    rows = {'deep_scan_library': {
        'id': 9, 'trigger_type': 'monthly_time',
        'trigger_config': json.dumps({'time': '03:00', 'day_of_month': 1}),
        'last_run': _ago(5), 'last_error': None, 'next_run': '2099-01-01 02:00:00'}}
    engine, got = _startup_rows(rows)
    engine.ensure_system_automations()
    # not "7 days after the last run": the future monthly next_run stays
    assert 9 not in got


def test_a_failed_long_interval_run_waits_for_its_interval():
    rows = {'deep_scan_library': {
        'id': 9, 'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 7, 'unit': 'days'}),
        'last_run': _ago(5), 'last_error': 'Update appears stuck', 'next_run': None}}
    engine, got = _startup_rows(rows)
    engine.ensure_system_automations()
    next_run = datetime.strptime(got[9], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    # about 7 days after the last run, not 15 minutes from now
    assert next_run - datetime.now(timezone.utc) > timedelta(days=6)


def test_a_failed_hourly_run_still_retries_soon():
    rows = {'start_database_update_hourly': {
        'id': 43, 'trigger_type': 'schedule',
        'trigger_config': json.dumps({'interval': 1, 'unit': 'hours'}),
        'last_run': _ago(0.2), 'last_error': 'Update appears stuck', 'next_run': None}}
    engine, got = _startup_rows(rows)
    engine.ensure_system_automations()
    assert 43 in got
    next_run = datetime.strptime(got[43], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone.utc)
    assert next_run - datetime.now(timezone.utc) < timedelta(minutes=16)
