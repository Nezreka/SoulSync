"""the ids behind "delete all <kind>" and "approve all" (#3104): one look at
the folder, and the library only where it's needed."""
import json
from types import SimpleNamespace

import pytest
from flask import Flask

import api.quarantine as routes
import core.imports.quarantine as quarantine_mod
import core.imports.quarantine_library as library_mod


@pytest.fixture
def env(tmp_path, monkeypatch):
    folder = tmp_path / 'ss_quarantine'
    folder.mkdir()
    config = SimpleNamespace(get=lambda key, default=None: {'soulseek.download_path': str(tmp_path)}.get(key, default))
    monkeypatch.setattr(routes, 'config_manager', config)
    monkeypatch.setattr(routes, 'docker_resolve_path', lambda p: p)
    # what the page may be told, without a library behind it
    asked = []

    def annotate(entries, _folder, _config):
        asked.append([e['id'] for e in entries])
        for e in entries:
            e['library_status'] = 'present' if e['id'] in ('q1', 'q4') else 'missing'
    monkeypatch.setattr(library_mod, 'annotate_quarantine_library', annotate)
    for i in range(6):
        (folder / f'q{i}.flac.quarantined').write_bytes(b'bad audio')
        side = {'expected_track': f'Track {i}', 'expected_artist': 'Artist', 'original_filename': f'q{i}.flac',
                'trigger': 'integrity' if i % 2 else 'acoustid_unverified'}
        if i < 2:
            side['context'] = {'track_info': {}}
        (folder / f'q{i}.json').write_text(json.dumps(side))
    # a file without its notes is held too, and notes without a file are not
    (folder / 'zz.mp3.quarantined').write_bytes(b'bad audio')
    (folder / 'gone.json').write_text('{}')
    app = Flask(__name__)
    app.register_blueprint(routes.bp)
    return SimpleNamespace(client=app.test_client(), folder=folder, asked=asked)


def ids(env, query=''):
    answer = env.client.get('/api/quarantine/ids' + query)
    assert answer.status_code == 200
    return answer.get_json()['ids']


def test_every_id_comes_from_one_listing_and_no_sidecar(env, monkeypatch):
    monkeypatch.setattr(quarantine_mod.json, 'load', lambda *_a, **_k: pytest.fail('read a sidecar'))
    assert ids(env) == ['zz', 'q5', 'q4', 'q3', 'q2', 'q1', 'q0']
    assert env.asked == []


def test_one_kind_and_what_one_click_can_approve(env):
    assert ids(env, '?trigger=integrity') == ['q5', 'q3', 'q1']
    assert ids(env, '?approvable=1') == ['q1', 'q0']
    # neither needs the library, which is the slow part
    assert env.asked == []


def test_an_empty_or_missing_folder_is_no_ids(env):
    for f in env.folder.iterdir():
        f.unlink()
    assert ids(env) == []
    env.folder.rmdir()
    assert ids(env) == []


def test_the_library_is_asked_only_about_the_ids_sent(env):
    answer = env.client.post('/api/quarantine/in-library', json={'ids': ['q5', 'q4', 'q1', 'left-meanwhile', '../q0']})
    assert answer.get_json() == {'success': True, 'ids': ['q4', 'q1']}
    # one that left meanwhile, or that never was an id, is no error and no file
    assert env.asked == [['q5', 'q4', 'q1']]


def test_only_a_short_list_of_ids_is_taken(env):
    for body in ({}, {'ids': 'q1'}, {'ids': [1]}, {'ids': ['q1'] * 501}, [1]):
        assert env.client.post('/api/quarantine/in-library', json=body).status_code == 400, body
    assert env.asked == []


def test_the_ids_are_the_ones_the_list_shows(env):
    listed = env.client.get('/api/quarantine/list').get_json()['entries']
    assert ids(env) == [e['id'] for e in listed]
    assert ids(env, '?trigger=acoustid_unverified') == [e['id'] for e in listed if e['trigger'] == 'acoustid_unverified']
    assert ids(env, '?approvable=1') == [e['id'] for e in listed if e['has_full_context']]
