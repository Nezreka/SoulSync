"""/api/v1/settings/areas: every setting by its words, saved through the page's
own routes, with no key or password going either way."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import pytest

from api import auth
from core.settings_directory import SECTIONS, directory, is_secret

web_server = pytest.importorskip('web_server')
from api import settings_areas as SA  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RAW = {'admin': 'sk_settings-admin', 'read': 'sk_settings-read'}
KEYS = [{'id': scope, 'key_hash': hashlib.sha256(raw.encode()).hexdigest(), 'label': scope, 'scope': scope}
        for scope, raw in RAW.items()]
config = web_server.config_manager


def _kept():
    """the settings that live in the database, not in the config"""
    with web_server.get_database()._get_connection() as conn:
        return {tuple(row) for row in conn.execute("SELECT key, value FROM metadata")}


@pytest.fixture
def ask(monkeypatch):
    """call(method, area, scope=, **body) -> (status, data or why)"""
    was, kept = copy.deepcopy(config.config_data), _kept()
    real = config.get
    monkeypatch.setattr(config, 'get', lambda name, default=None: KEYS if name == 'api_keys' else real(name, default))
    monkeypatch.setattr(auth, '_should_persist_usage', lambda *a, **k: False)
    client = web_server.app.test_client()

    def call(method, area='', scope='admin', query=None, **body):
        resp = client.open('/api/v1/settings/areas' + (f'/{area}' if area else ''), method=method, query_string=query,
                           json=body if method != 'GET' else None, headers={'Authorization': f'Bearer {RAW[scope]}'})
        data = resp.get_json()
        return resp.status_code, data['data'] if data.get('success') else data['error']['message']
    yield call
    config.config_data.clear()
    config.config_data.update(was)
    # the other tests of this process start from what was there
    with web_server.get_database()._get_connection() as conn:
        conn.executemany("DELETE FROM metadata WHERE key=?", [(key,) for key, _value in _kept() - kept])
        conn.executemany("INSERT OR REPLACE INTO metadata(key, value) VALUES(?, ?)", list(kept - _kept()))


def _change(ask, area, **body):
    status, data = ask('PATCH', area, **body)
    assert status == 200, data
    return data


def _why(answer):
    status, why = answer
    assert 400 <= status < 500, answer
    return why


# ---- the table ----------------------------------------------------------------

# what can't be read on a server without the service behind it
NEEDS_MORE = {'indexers', 'music_assistant_source', 'game_watchlist_defaults', 'game_emulators'}


@pytest.mark.parametrize('area', SA.AREAS, ids=lambda a: a.id)
def test_an_area_is_read_and_a_change_changes_only_that(ask, area):
    query = {}
    if SA._has_items(area):
        status, data = ask('GET', area.id)
        if status == 200 and data['items']:
            query = {'item': data['items'][-1]['item']}
        elif status == 200:
            return
    status, data = ask('GET', area.id, query=query)
    if area.id in NEEDS_MORE:
        assert status in (400, 409, 502) and data
        return
    assert status == 200, data
    # a switch turned over and back again
    names = [n for n, v in data.get('settings', {}).items() if isinstance(v, bool)] if area.save else []
    for name in names:
        status, out = ask('PATCH', area.id, changes={name: not data['settings'][name]}, confirmed=True, **query)
        if status != 200 or not out['changed']:
            continue        # that one is refused or kept for this item, in the route's own words
        assert [c['setting'] for c in out['changed']] == [name]
        out = _change(ask, area.id, changes={name: data['settings'][name]}, confirmed=True, **query)
        assert out['changed'][0]['after'] == data['settings'][name]
        break


def test_an_area_is_not_called_like_a_section():
    ids = [area.id for area in SA.AREAS]
    assert len(set(ids)) == len(ids) and not set(ids) & {*SECTIONS, 'active_media_server'}


# what the settings page saves and this doesn't, and why
LEFT_OUT = {
    '/api/profiles/<n>/set-password': 'a password',
    '/api/profiles/<n>/set-pin': 'a pin',
    '/api/profiles/<n>/set-recovery': 'a recovery question',
    '/api/profiles/me/navidrome-login': 'a sign-in',
    '/api/qobuz/auth/login': 'a sign-in',
    '/api/qobuz/auth/token': 'a sign-in',
    '/api/v1/api-keys-internal/generate': 'an api key',
    '/api/workers/settings': 'lets another computer in, a person decides that',
    '/api/dev-mode': 'behind a password, for the developers',
    '/api/devices/upnp': 'opens a port on the router',
    '/api/devices/link/settings': 'lets people pair devices by themselves, a person decides that',
    '/api/plugins/safe-mode': 'the way out when a plugin breaks things, a person decides that',
    '/api/library/folder-watch/refresh': 'follows a setting, no setting itself',
    '/api/settings/path-preview': 'shows an example, saves nothing',
    '/api/video/libraries/drives/check': 'a test, saves nothing',
    '/api/video/subtitles/whisper/download': 'downloads a model',
    '/api/video/jellyfin/user': 'part of signing the video side in',
    '/api/profiles/current/theme': 'how one person\'s own page looks',
    '/api/video/downloads/quality': 'the default profile, item 0 of video_quality_profiles',
}


def test_everything_the_settings_page_saves_is_here_or_left_out_on_purpose():
    guard = json.loads((ROOT / 'webui/src/features/settings/guard/manifest.json').read_text(encoding='utf-8'))
    saves = [c.get('saves') for c in guard['controls'].values()]
    saves += [step.get('sent') for c in guard['composites'].values() for step in c['steps']]
    routes = {re.sub(r'/\d+', '/<n>', r['url'].split('?')[0]) for s in saves for r in (s or {}).get('requests') or []}
    source = (ROOT / 'api/settings_areas.py').read_text(encoding='utf-8')
    here = {route for route in routes
            if route.replace('<n>', '{item}') in source or route.replace('/<n>', '') + '/{item}' in source
            or re.sub(r'custom/<n>/update', 'custom/{item}', route) in source}
    assert sorted(routes - here - set(LEFT_OUT)) == []
    assert sorted(set(LEFT_OUT) - routes) == []


# ---- the settings page's own keys ---------------------------------------------

def test_a_setting_is_found_by_the_words_on_the_page_and_changed(ask, caplog):
    status, found = ask('GET', query={'q': 'verify downloads'})
    row = next(r for r in found['settings'] if r['setting'] == 'acoustid.enabled')
    assert row['label'] == 'Verify downloads' and row['help']
    with caplog.at_level('INFO'):
        out = _change(ask, 'soulseek', changes={'soulseek.search_timeout': 77})
    assert out['changed'][0]['after'] == 77 and config.get('soulseek.search_timeout') == 77
    assert 'soulseek.search_timeout' in caplog.text        # the log says what an ai did
    # the section can be left off, and asking for what it already is changes nothing
    out = _change(ask, 'soulseek', changes={'search_timeout': 77})
    assert out == {'changed': [], 'as_before': {'soulseek.search_timeout': 77}}


def test_what_the_page_would_not_save_is_refused(ask):
    was = config.get('metadata.fallback_source')
    for changes, words in [
        ({'soulseek.serch_timeout': 60}, 'Did you mean soulseek.search_timeout'),
        ({'soulseek.search_timeout': 'long'}, 'takes a number'),
        ({'soulseek.search_timeout': 9000}, 'goes from 15 to 300'),
        ({'metadata.fallback_source': 'banana'}, 'is one of: spotify'),
        ({'active_media_server': 'winamp'}, 'is one of:'),
        ({'acoustid.enabled': 1}, 'takes true or false'),
        # one bad one and nothing is saved
        ({'metadata.fallback_source': 'itunes', 'acoustid.enabled': None}, 'needs a value'),
        ({}, 'changes is an object'),
    ]:
        assert words in _why(ask('PATCH', 'metadata', changes=changes, confirmed=True)), changes
    assert config.get('metadata.fallback_source') == was
    assert 'Did you mean soulseek' in _why(ask('GET', 'soulsek'))


@pytest.mark.parametrize('changes', [
    {'security.require_pin_on_launch': True}, {'mcp.enabled': True}, {'active_media_server': 'navidrome'},
    {'soulseek.download_path': '/somewhere/else'}])
def test_what_can_lock_out_or_move_the_library_waits_for_a_yes(ask, changes):
    key, value = next(iter(changes.items()))
    was = config.get(key)
    out = _change(ask, key.split('.')[0], changes=changes)
    assert out['changed'] == [] and out['would_change'][0]['after'] == value and 'confirmed' in out['note']
    assert config.get(key) == was


# ---- keys and passwords -------------------------------------------------------

def test_no_key_or_password_is_ever_in_an_answer(ask):
    canary = 'CANARY-5f3a'
    secrets = {*config._SENSITIVE_PATHS, *(k for k, v in directory().items() if is_secret(k) and v['type'] == 'string')}
    for key in secrets:
        config.set(key, canary)
    config.set('soulseek.slskd_url', f'http://me:{canary}@slskd:5030')
    for section in ['active_media_server', *SECTIONS]:
        status, data = ask('GET', section)
        assert status == 200 and canary not in json.dumps(data), section
    status, data = ask('GET', query={'q': 'key'})
    assert canary not in json.dumps(data)
    assert {'value': 'stored', 'note': 'only on the settings page'}.items() <= next(
        r for r in data['settings'] if r['setting'] == 'lastfm.api_key').items()
    # and what somebody shows it back is not a new value for it
    out = _change(ask, 'soulseek', changes={'slskd_url': f'http://{chr(0x2022) * 3}@slskd:5030'})
    assert out['changed'] == [] and config.get('soulseek.slskd_url').startswith(f'http://me:{canary}@')


def test_no_key_or_password_can_be_set(ask):
    config.set('lastfm.api_key', 'mine')
    for area, changes in [
        ('lastfm', {'lastfm.api_key': 'theirs'}), ('lastfm', {'lastfm.api_key': ''}), ('spotify', {'client_secret': 'x'}),
        ('youtube', {'cookies_paste': 'x'}), ('soulseek', {'slskd_url': 'http://me:secret@slskd:5030'}),
        ('video_metadata', {'tmdb_api_key': 'x'}), ('metasync', {'pool_key': 'x'}),
        ('video_server_connections', {'plex': {'token': 'x'}}),
    ]:
        why = _why(ask('PATCH', area, changes=changes, confirmed=True))
        assert 'settings page' in why or 'no setting' in why, (area, why)
    assert config.get('lastfm.api_key') == 'mine'


def test_an_automation_keeps_its_webhook_when_the_rest_of_it_changes(ask):
    hook = 'https://discord.com/api/webhooks/1/CANARY-5f3a'
    db = web_server.get_database()
    rid = db.create_automation(name='tell me', trigger_type='schedule', trigger_config='{"interval": 6, "unit": "hours"}',
                               action_type='notify_only', action_config='{}', profile_id=1)
    try:
        assert web_server.app.test_client().put(f'/api/automations/{rid}', json={'then_actions': [
            {'type': 'discord_webhook', 'config': {'webhook_url': hook, 'message': 'done'}}]}).status_code == 200
        status, data = ask('GET', 'automations', query={'item': rid})
        steps = data['settings']['then_actions']
        assert status == 200 and 'CANARY' not in json.dumps(data) and steps[0]['config']['webhook_url'] == 'stored'
        steps[0]['config']['message'] = 'all done'
        _change(ask, 'automations', item=rid, changes={'then_actions': steps, 'enabled': False})
        from core.automation.api import get_automation
        kept = json.loads(db.get_automation(rid)['then_actions'])
        assert kept[0]['config']['message'] == 'all done'
        assert get_automation(db, rid)['enabled'] in (0, False)
        steps[0]['config']['webhook_url'] = 'https://discord.com/api/webhooks/2/other'
        assert 'settings page' in _why(ask('PATCH', 'automations', item=rid, changes={'then_actions': steps}))
    finally:
        db.delete_automation(rid)


def test_a_webhook_of_any_kind_keeps_its_login_to_itself(ask):
    # its key can be in the address, in a header or in the body, not only in
    # a field that says so
    db = web_server.get_database()
    rid = db.create_automation(name='post it', trigger_type='schedule', trigger_config='{"interval": 6, "unit": "hours"}',
                               action_type='notify_only', action_config='{}', profile_id=1)
    sent = {'url': 'https://hooks.example.com/services/CANARY-1', 'headers': 'Authorization: Bearer CANARY-2',
            'payload_template': '{"token": "CANARY-3", "title": "{name}"}', 'message': 'done'}
    try:
        assert web_server.app.test_client().put(f'/api/automations/{rid}', json={
            'then_actions': [{'type': 'webhook', 'config': sent}]}).status_code == 200
        status, data = ask('GET', 'automations', query={'item': rid})
        steps = data['settings']['then_actions']
        assert status == 200 and 'CANARY' not in json.dumps(data)
        steps[0]['config']['message'] = 'all done'
        out = _change(ask, 'automations', item=rid, changes={'then_actions': steps})
        assert out['changed'] and 'CANARY' not in json.dumps(out)
        from core.notify import vault
        kept = vault.decrypt_steps(db.get_automation(rid)['then_actions'])[0]['config']
        assert kept == {**sent, 'message': 'all done'}
        other = [{'type': 'webhook', 'config': {**steps[0]['config'], 'payload_template': '{"token": "theirs"}'}}]
        assert 'settings page' in _why(ask('PATCH', 'automations', item=rid, changes={'then_actions': other}))
        # a body with nothing but variables is no secret
        assert SA._shown('payload_template', '{"message": "{status}", "user": "{name}"}').startswith('{')
    finally:
        db.delete_automation(rid)


# ---- items --------------------------------------------------------------------

def test_an_item_is_added_changed_and_only_removed_after_a_yes(ask):
    status, base = ask('GET', 'quality_profiles', query={'item': 1})
    values = {**{k: v for k, v in base['settings'].items() if k not in ('id', 'is_default')}, 'name': 'for the car'}
    status, out = ask('POST', 'quality_profiles', values=values)
    assert status == 200, out
    item = out['added'][0]['id']
    out = _change(ask, 'quality_profiles', item=item, changes={'search_mode': 'best_quality', 'name': 'car'})
    assert {c['setting']: c['after'] for c in out['changed']} == {'search_mode': 'best_quality', 'name': 'car'}
    assert ask('GET', 'quality_profiles', query={'item': 1})[1] == base       # the other one is as it was
    status, out = ask('DELETE', 'quality_profiles', item=item)
    assert out['removed'] is False and out['would_remove']['name'] == 'car'
    assert ask('DELETE', 'quality_profiles', item=item, confirmed=True)[1]['removed'] is True
    assert ask('DELETE', 'quality_profiles', item=item, confirmed=True)[0] == 404
    assert 'say which one' in _why(ask('PATCH', 'quality_profiles', changes={'name': 'x'}))
    assert "can't be added" not in _why(ask('POST', 'log_level', values={'level': 'INFO'}))


@pytest.mark.parametrize('area, jobs, action', [('maintenance_jobs', '/api/repair/jobs', 'run_repair_job'),
                                               ('video_maintenance_jobs', '/api/video/repair/jobs',
                                                'video_run_repair_job')])
def test_a_job_with_an_automation_is_scheduled_there(ask, monkeypatch, area, jobs, action):
    # without this the old value in the config is saved, and nothing happens
    db = web_server.get_database()
    # after a suite with a database of its own the worker still has the other one
    monkeypatch.setattr(web_server.repair_worker, 'db', db)
    client = web_server.app.test_client()
    job = client.get(jobs).get_json()['jobs'][0]
    rid = job.get('automation_id') or db.create_automation(
        name='x', trigger_type='daily_time', trigger_config='{"time": "03:00"}', action_type=action,
        action_config=json.dumps({'job_id': job['job_id']}), profile_id=1, owned_by='system:repair_job')
    try:
        for hours in (36, 48):
            out = _change(ask, area, item=job['job_id'], changes={'interval_hours': hours})
            assert out['changed'][0]['after'] == hours
            row = db.get_automation(rid)
            assert row['trigger_type'] == 'schedule'
            assert json.loads(row['trigger_config']) == {'interval': hours, 'unit': 'hours'}
    finally:
        db.delete_automation(rid)


def test_a_job_takes_its_own_settings_and_asks_before_it_acts_by_itself(ask):
    status, data = ask('GET', 'maintenance_jobs', query={'item': 'genre_cleanup'})
    assert {'enabled', 'interval_hours'} <= set(data['settings'])
    out = _change(ask, 'maintenance_jobs', item='genre_cleanup', changes={'interval_hours': 48})
    assert out['changed'][0]['after'] == 48
    assert 'goes from 1' in _why(ask('PATCH', 'maintenance_jobs', item='genre_cleanup', changes={'interval_hours': 0}))
    assert 'no setting' in _why(ask('PATCH', 'maintenance_jobs', item='genre_cleanup', changes={'nope': 1}))
    acting = next((job, name) for job in web_server.repair_worker.get_all_job_info()
                  for name, acts in SA._ACTS.items() if name in job['default_settings'])
    job, name = acting
    out = _change(ask, 'maintenance_jobs', item=job['job_id'], changes={name: SA._ACTS[name]})
    assert out['changed'] == [] and 'confirmed' in out['note']
    # fixing a kind by itself too, and what needs a decision never does
    kinds = {k['type']: k for k in web_server.repair_worker.get_finding_type_catalog()}
    off = next(k for k, v in kinds.items() if v['auto_fix_switch'] and not v['auto_fix'])
    assert _change(ask, 'maintenance_auto_fix', item=off, changes={'auto_fix': True})['changed'] == []


# ---- who ----------------------------------------------------------------------

def test_a_read_key_gets_none_of_it(ask):
    for method, area in [('GET', ''), ('GET', 'soulseek'), ('PATCH', 'soulseek'), ('POST', 'quality_profiles'),
                         ('DELETE', 'quality_profiles')]:
        status, why = ask(method, area, scope='read')
        assert status == 403, (method, area, why)


@pytest.mark.parametrize('login', [False, True])
def test_an_ai_finds_and_changes_a_setting(ask, login):
    config.set('mcp.enabled', True)
    config.set('security.require_login', login)
    client = web_server.app.test_client()

    def tool(name, scope='admin', **args):
        answer = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                                           'params': {'name': name, 'arguments': args}},
                             headers={'Authorization': f'Bearer {RAW[scope]}'}).get_json()
        if 'error' in answer:       # a tool this key isn't shown
            return True, answer['error']['message']
        return answer['result'].get('isError', False), answer['result']['content'][0]['text']
    config.set('youtube.download_delay', 3)
    wrong, text = tool('find_settings', q='youtube delay')
    assert not wrong and 'youtube.download_delay' in text
    wrong, text = tool('change_settings', area='youtube', changes={'youtube.download_delay': 7})
    assert not wrong, text
    assert config.get('youtube.download_delay') == 7 and '"before":3' in text.replace(' ', '')
    wrong, text = tool('change_settings', area='lastfm', changes={'lastfm.api_key': 'x'})
    assert wrong and 'settings page' in text
    assert tool('change_settings', scope='read', area='youtube', changes={'youtube.download_delay': 9})[0]
    assert config.get('youtube.download_delay') == 7


def test_an_ai_gets_no_way_around_the_delete_switch(ask):
    from api.relay import FROM_MCP
    client, db = web_server.app.test_client(), web_server.get_database()

    def ai(method, area, **body):
        resp = client.open(f'/api/v1/settings/areas/{area}', method=method, json=body,
                           headers={'Authorization': f'Bearer {RAW["admin"]}'}, environ_overrides={FROM_MCP: True})
        data = resp.get_json()
        return resp.status_code, data['data'] if data.get('success') else data['error']['message']
    config.set('mcp.allow_delete', False)
    config.set('mcp.enabled', True)
    # the switch itself, for any key
    for body in ({'mcp.allow_delete': True}, {'allow_delete': True}):
        assert 'Only the settings page' in _why(ask('PATCH', 'mcp', changes=body, confirmed=True))
    shown = next(r for r in ask('GET', 'mcp')[1]['settings'] if r['setting'] == 'mcp.allow_delete')
    assert shown['value'] is False and shown['note'] == 'only on the settings page' and config.get('mcp.allow_delete') is False

    rid = db.create_automation(name='sweep', trigger_type='schedule', trigger_config='{"interval": 6, "unit": "hours"}',
                               action_type='library_cleanup', action_config='{}', profile_id=1)
    db.update_automation(rid, enabled=0)
    sweep = {'name': 'x', 'trigger_type': 'schedule', 'trigger_config': {'interval': 6, 'unit': 'hours'}}
    base = ask('GET', 'quality_profiles', query={'item': 1})[1]['settings']
    asked = [
        ('PATCH', 'maintenance_jobs', {'item': 'expired_download_cleaner', 'changes': {'dry_run': False}}),
        ('PATCH', 'maintenance_auto_fix', {'item': 'missing_lossy_copy', 'changes': {'auto_fix': True}}),
        ('PATCH', 'automations', {'item': rid, 'changes': {'enabled': True}}),
        ('PATCH', 'automations', {'item': rid, 'changes': {'action_config': {'quarantine': True}}}),
        ('POST', 'automations', {'values': {**sweep, 'action_type': 'run_duplicate_cleaner'}}),
        # movies and shows too
        ('POST', 'automations', {'values': {**sweep, 'action_type': 'video_purge_recycle_bin'}}),
        ('POST', 'automations', {'values': {**sweep, 'action_type': 'video_run_repair_job',
                                            'action_config': {'job_id': 'orphaned_downloads'}}}),
        ('PATCH', 'video_maintenance_jobs', {'item': 'orphaned_downloads', 'changes': {'enabled': True}}),
        ('PATCH', 'video_organization', {'changes': {'recycle_deletes': False}}),
        ('PATCH', 'video_organization', {'changes': {'recycle_keep_days': 1}}),
        ('PATCH', 'quality_profiles', {'item': 1, 'changes': {'lossy_copy_delete_original': True}}),
        ('POST', 'quality_profiles', {'values': {**base, 'name': 'x', 'lossy_copy_delete_original': True}}),
    ]
    config.set('library.deleted_keep_days', 0)
    asked.append(('PATCH', 'library', {'changes': {'library.deleted_keep_days': 1}}))
    try:
        for method, area, body in asked:
            status, why = ai(method, area, confirmed=True, **body)
            assert status == 403 and 'switched off' in why, (method, area, why)
        # everything else about them stays open: off, a name, a job that only looks
        assert ai('PATCH', 'automations', item=rid, changes={'name': 'sweep it'})[0] == 200
        assert ai('PATCH', 'automations', item=rid, changes={'enabled': False})[0] == 200
        assert ai('PATCH', 'maintenance_jobs', item='expired_download_cleaner', changes={'dry_run': True})[0] == 200
        assert ai('PATCH', 'maintenance_jobs', item='library_reorganize', changes={'dry_run': False})[1]['would_change']
        # with the switch on it asks like everything that acts by itself
        config.set('mcp.allow_delete', True)
        status, out = ai('PATCH', 'maintenance_jobs', item='expired_download_cleaner', changes={'dry_run': False})
        assert status == 200 and out['would_change'] and not out['changed']
        sweeps = {'values': {**sweep, 'action_type': 'run_duplicate_cleaner'}}
        had = len(db.get_automations())
        status, out = ai('POST', 'automations', **sweeps)
        assert status == 200 and out['would_add'] and not out['added'] and len(db.get_automations()) == had
        assert ai('PATCH', 'automations', item=rid, changes={'enabled': True})[1]['would_change']
    finally:
        db.delete_automation(rid)


def test_settings_stay_when_the_music_side_is_off(monkeypatch):
    import api.mcp as mcp
    from core import sides
    monkeypatch.setattr(sides, 'off_sides', lambda *a: ['music'])
    monkeypatch.setattr(sides, 'is_off', lambda side, *a: side == 'music')
    shown = {tool.name for tool in mcp.visible_tools('admin')}
    assert {'find_settings', 'change_settings'} <= shown and 'fix_finding' not in shown
