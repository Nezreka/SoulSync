"""#2378: an admin's "all mirrored playlists" run can cover every profile.

one scheduled Playlist Pipeline (or Refresh Mirrored) keeps every profile's
mirrors up to date, each refreshed and synced as its own owner. what other
people decided stays decided: disabled and guest profiles, a profile with its
own all-playlists automation, and a playlist with its own schedule (on or
paused) are left alone. a member's automation never reaches past its owner.
"""

import json

import pytest

from core import guest
from core.automation import blocks
from core.automation.handlers import refresh_mirrored as refresh_mod
from core.automation.handlers.refresh_mirrored import auto_refresh_mirrored
from core.playlists import pipeline as pipeline_mod
from core.playlists.all_profiles import all_profiles_owner, profile_groups
from core.profile_context import get_background_profile
from database.music_database import MusicDatabase
from tests.automation.test_handlers_playlist import _build_deps


def _mirror(db, name, profile_id):
    return db.mirror_playlist(source='spotify', source_playlist_id=f'sp-{name}',
                              name=name, tracks=[], profile_id=profile_id)


def _automation(db, action_config, profile_id, action_type='playlist_pipeline', enabled=True):
    return db.create_automation(name=f'auto {profile_id}', trigger_type='schedule',
                                trigger_config='{}', action_type=action_type,
                                action_config=json.dumps(action_config),
                                profile_id=profile_id, enabled=enabled)


@pytest.fixture()
def house(tmp_path):
    """admin (1) + sam + kid (disabled) + guest + max (runs their own) + a
    second admin, each with mirrors."""
    db = MusicDatabase(str(tmp_path / "music.db"))
    ids = {'admin': 1}
    for name in ('Sam', 'Kid', 'Guest', 'Max', 'Boss'):
        ids[name.lower()] = db.create_profile(name, is_admin=(name == 'Boss'))
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET disabled = 1 WHERE id = ?", (ids['kid'],))
        conn.execute("UPDATE profiles SET is_guest = 1 WHERE id = ?", (ids['guest'],))
        conn.commit()
    guest.forget()
    pl = {
        'admin_mix': _mirror(db, 'Admin Mix', 1),
        'sam_daily': _mirror(db, 'Sam Daily', ids['sam']),
        'sam_monthly': _mirror(db, 'Sam Monthly', ids['sam']),
        'sam_manual': _mirror(db, 'Sam Manual', ids['sam']),
        'kid_mix': _mirror(db, 'Kid Mix', ids['kid']),
        'guest_mix': _mirror(db, 'Guest Mix', ids['guest']),
        'max_mix': _mirror(db, 'Max Mix', ids['max']),
        'boss_mix': _mirror(db, 'Boss Mix', ids['boss']),
    }
    # sam's own choices: monthly on its own schedule, manual = auto sync paused
    _automation(db, {'playlist_id': str(pl['sam_monthly'])}, ids['sam'])
    _automation(db, {'playlist_id': str(pl['sam_manual'])}, ids['sam'], enabled=False)
    # max runs every one of their playlists themselves (paused counts too)
    _automation(db, {'all': True}, ids['max'], action_type='refresh_mirrored', enabled=False)
    admin_run = _automation(db, {'all': True, 'all_profiles': True}, 1)
    yield db, ids, pl, admin_run
    guest.forget()


class _Recorder:
    """fake refresh / sync steps that note who they ran as."""

    def __init__(self, fail_profile=None):
        self.refreshes = []
        self.syncs = []
        self.fail_profile = fail_profile

    def refresh_fn(self, config, deps):
        self.refreshes.append({
            'all': config.get('all'), 'ids': list(config.get('playlist_ids') or []),
            'profile_id': config.get('profile_id'), 'as': get_background_profile(),
        })
        if self.fail_profile is not None and get_background_profile() == self.fail_profile:
            raise RuntimeError('source down')
        return {'refreshed': len(config.get('playlist_ids') or [])}

    def sync_one_fn(self, config, deps):
        return {'status': 'skipped', 'reason': 'test'}

    def sync_and_wishlist_fn(self, deps, automation_id, playlists, **kwargs):
        for pl in playlists:
            self.syncs.append({'name': pl['name'], 'owner': pl['profile_id'],
                               'as': get_background_profile()})
            kwargs['sync_one_fn'](pl)
        return {'synced': len(playlists), 'skipped': 0, 'errors': 0,
                'error_messages': [], 'wishlist_queued': 0}


def _run_pipeline(db, config, recorder, progress=None):
    deps = _build_deps(
        get_database=lambda: db,
        update_progress=(lambda *a, **k: progress.append(k)) if progress is not None
        else (lambda *a, **k: None),
    )
    result = pipeline_mod._run_mirrored_playlist_pipeline(
        config, deps, refresh_fn=recorder.refresh_fn, sync_one_fn=recorder.sync_one_fn,
        sync_and_wishlist_fn=recorder.sync_and_wishlist_fn)
    assert deps.state.pipeline_running is False
    return result


def test_admin_run_collects_every_eligible_profile_each_as_its_owner(house):
    db, ids, pl, admin_run = house
    rec = _Recorder()
    progress = []
    result = _run_pipeline(db, {'all': True, 'all_profiles': True, '_automation_id': admin_run},
                           rec, progress)

    assert result['status'] == 'completed'
    # one refresh per profile that runs, as that profile, on its own playlists
    assert [(r['profile_id'], r['as'], sorted(r['ids'])) for r in rec.refreshes] == [
        (1, 1, [pl['admin_mix']]),
        (ids['sam'], ids['sam'], [pl['sam_daily']]),
        (ids['boss'], ids['boss'], [pl['boss_mix']]),
    ]
    assert all(r['all'] is False for r in rec.refreshes)
    # every sync ran as the playlist's owner
    assert [(s['name'], s['owner'], s['as']) for s in rec.syncs] == [
        ('Admin Mix', 1, 1),
        ('Sam Daily', ids['sam'], ids['sam']),
        ('Boss Mix', ids['boss'], ids['boss']),
    ]
    # the summary says what happened per profile
    summary = result['profiles']
    assert 'Admin: 1 refreshed, 1 synced' in summary
    assert 'Sam: 1 refreshed, 1 synced, 2 left out' in summary
    assert 'Kid: skipped, profile disabled' in summary
    assert 'Guest: skipped, guest profile' in summary
    assert 'Max: skipped, has its own all-playlists automation' in summary
    assert result['profiles_run'] == '3'
    final = [p for p in progress if p.get('status') == 'finished']
    assert len(final) == 1 and summary in final[0]['log_line']
    logs = [p.get('log_line') or '' for p in progress]
    assert 'Sam: left out "Sam Monthly", its own schedule' in logs
    assert 'Sam: left out "Sam Manual", auto sync paused' in logs
    assert get_background_profile() is None


def test_owner_choices_and_profile_rules_in_the_groups(house):
    db, ids, pl, admin_run = house
    groups = {g['name']: g for g in profile_groups(db, 1, admin_run)}
    # the owner's own mirrors run as "all" does today, unfiltered
    assert [p['name'] for p in groups['Admin']['playlists']] == ['Admin Mix']
    assert [p['name'] for p in groups['Sam']['playlists']] == ['Sam Daily']
    assert sorted(groups['Sam']['left_out']) == [
        ('Sam Manual', 'auto sync paused'), ('Sam Monthly', 'its own schedule')]
    for name in ('Kid', 'Guest', 'Max'):
        assert groups[name]['skipped'] and groups[name]['playlists'] == []


def test_non_admin_owner_falls_back_to_their_own(house):
    db, ids, pl, _ = house
    sam_run = _automation(db, {'all': True, 'all_profiles': True}, ids['sam'])
    rec = _Recorder()
    # a member's automation, run as its owner
    from core.profile_context import reset_background_profile, set_background_profile
    token = set_background_profile(ids['sam'])
    try:
        result = _run_pipeline(db, {'all': True, 'all_profiles': True, '_automation_id': sam_run},
                               rec)
    finally:
        reset_background_profile(token)
    assert result['status'] == 'completed'
    assert 'profiles' not in result
    assert len(rec.refreshes) == 1 and rec.refreshes[0]['all'] is True
    assert {s['owner'] for s in rec.syncs} == {ids['sam']}
    # sam's own run is "all" as today: their own choices are theirs to override
    assert sorted(s['name'] for s in rec.syncs) == ['Sam Daily', 'Sam Manual', 'Sam Monthly']


def test_owner_is_read_from_the_automation_not_the_run(house):
    db, ids, _, admin_run = house
    sam_run = _automation(db, {'all': True, 'all_profiles': True}, ids['sam'])
    cfg = {'all': True, 'all_profiles': True}
    assert all_profiles_owner(db, {**cfg, '_automation_id': admin_run}) == 1
    assert all_profiles_owner(db, {**cfg, '_automation_id': sam_run}) is None
    # a manual playlist-page run has no automation row
    assert all_profiles_owner(db, {**cfg, '_automation_id': 'mirrored_5'}) is None
    assert all_profiles_owner(db, {'all': True, '_automation_id': admin_run}) is None
    assert all_profiles_owner(db, {'all_profiles': True, '_automation_id': admin_run}) is None
    # a demoted owner's automation falls back
    with db._get_connection() as conn:
        conn.execute("UPDATE profiles SET is_admin = 0 WHERE id = ?", (ids['boss'],))
        conn.commit()
    boss_run = _automation(db, {'all': True, 'all_profiles': True}, ids['boss'])
    assert all_profiles_owner(db, {**cfg, '_automation_id': boss_run}) is None


def test_flag_without_all_is_a_normal_run(house):
    db, _, pl, admin_run = house
    rec = _Recorder()
    result = _run_pipeline(db, {'playlist_id': str(pl['admin_mix']), 'all_profiles': True,
                                '_automation_id': admin_run}, rec)
    assert 'profiles' not in result
    assert [s['name'] for s in rec.syncs] == ['Admin Mix']


def test_one_profile_failing_does_not_stop_the_next(house):
    db, ids, _, admin_run = house
    rec = _Recorder(fail_profile=ids['sam'])
    result = _run_pipeline(db, {'all': True, 'all_profiles': True, '_automation_id': admin_run},
                           rec)
    assert result['status'] == 'completed'
    assert [s['name'] for s in rec.syncs] == ['Admin Mix', 'Boss Mix']
    assert 'Sam: failed, source down' in result['profiles']
    assert 'Sam: source down' in result['error']


def test_refresh_mirrored_every_profile_reads_as_each_owner(monkeypatch, house):
    db, ids, _, _ = house
    refresh_run = _automation(db, {'all': True, 'all_profiles': True}, 1,
                              action_type='refresh_mirrored')
    seen = []

    def _fake_fetch(source, source_id, pl, deps, auto_id):
        seen.append((pl['name'], get_background_profile()))
        return None

    monkeypatch.setattr(refresh_mod, '_fetch_detail', _fake_fetch)
    result = auto_refresh_mirrored(
        {'all': True, 'all_profiles': True, '_automation_id': refresh_run},
        _build_deps(get_database=lambda: db, playlist_source_registry=None))
    assert seen == [('Admin Mix', 1), ('Sam Daily', ids['sam']), ('Boss Mix', ids['boss'])]
    assert 'Kid: skipped, profile disabled' in result['profiles']
    assert 'Sam: 0 refreshed, 1 failed, 2 left out' in result['profiles']
    assert get_background_profile() is None


def test_refresh_mirrored_member_flag_is_ignored(monkeypatch, house):
    db, ids, _, _ = house
    member_run = _automation(db, {'all': True, 'all_profiles': True}, ids['sam'],
                             action_type='refresh_mirrored')
    seen = []
    monkeypatch.setattr(refresh_mod, '_fetch_detail',
                        lambda source, sid, pl, deps, aid: seen.append(pl['name']))
    result = auto_refresh_mirrored(
        {'all': True, 'all_profiles': True, '_automation_id': member_run, 'profile_id': ids['sam']},
        _build_deps(get_database=lambda: db, playlist_source_registry=None))
    assert 'profiles' not in result
    assert sorted(seen) == ['Sam Daily', 'Sam Manual', 'Sam Monthly']


def test_builder_blocks_offer_the_admin_only_field():
    for action in ('playlist_pipeline', 'refresh_mirrored'):
        block = next(b for b in blocks.ACTIONS if b['type'] == action)
        field = next(f for f in block['config_fields'] if f['key'] == 'all_profiles')
        assert field['admin_only'] is True and field['requires'] == 'all'
        assert 'auto sync paused' in field['description']
