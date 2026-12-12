"""#2519: "a song will become quarantine while another version goes into the
library. I delete the quarantine song, but the library does not update and
the songs stay in the wishlist."

two doors left an owned song on the wishlist:
- deleting a quarantined entry deleted a file and nothing else
- an import that found the track already in the library and kept that copy
  counted as a success but never cleared the wishlist row"""

import json
import os
from types import SimpleNamespace

import pytest
from flask import Flask

import api.quarantine as q_api
from core.imports import quarantine as Q
from core.imports.quarantine_settle import settle_deleted, track_infos_for

TRACK = {'id': 'sp-1', 'name': 'Wild Thing', 'artists': [{'name': 'The Troggs'}],
         'album': {'name': 'From Nowhere'}}


def _entry(qdir, stem, track_info=TRACK):
    with open(os.path.join(qdir, f"{stem}.flac.quarantined"), 'wb') as f:
        f.write(b'audio')
    with open(os.path.join(qdir, f"{stem}.json"), 'w', encoding='utf-8') as f:
        json.dump({'original_filename': f'{stem}.flac', 'expected_artist': 'The Troggs',
                   'expected_track': 'Wild Thing', 'quarantine_reason': 'acoustid mismatch',
                   'trigger': 'acoustid', 'timestamp': '2026-12-08 10:00:00',
                   'context': {'track_info': track_info} if track_info else None}, f)
    return stem


# ── reading the track before the delete ──────────────────────────────────────

def test_an_entry_says_which_track_it_was_for(tmp_path):
    _entry(str(tmp_path), 'a1')
    assert Q.entry_track_info(str(tmp_path), 'a1')['name'] == 'Wild Thing'
    _entry(str(tmp_path), 'thin', track_info=None)
    assert Q.entry_track_info(str(tmp_path), 'thin') is None
    assert Q.entry_track_info(str(tmp_path), 'gone') is None
    assert [t['id'] for t in track_infos_for(str(tmp_path), ['a1', 'thin', 'gone'])] == ['sp-1']


# ── settling ─────────────────────────────────────────────────────────────────

def _settle(monkeypatch, owned, infos):
    import core.wishlist.library_match as LM
    monkeypatch.setattr(LM, 'find_owned_match', lambda *a, **k: (
        (SimpleNamespace(file_path='/music/The Troggs/Wild Thing.flac'), 0.95, 'The Troggs')
        if owned else None))
    removed, scans = [], []
    out = settle_deleted(infos, database=object(), active_server='plex',
                         remove_owned=lambda ti, path: removed.append((ti['id'], path)) or True,
                         request_scan=scans.append)
    return out, removed, scans


def test_an_owned_song_leaves_the_wishlist_and_the_library_is_scanned(monkeypatch):
    out, removed, scans = _settle(monkeypatch, True, [TRACK])
    assert out == {'owned': 1, 'removed': 1}
    assert removed == [('sp-1', '/music/The Troggs/Wild Thing.flac')]
    assert len(scans) == 1


def test_a_song_the_library_lacks_stays_wished_for(monkeypatch):
    out, removed, scans = _settle(monkeypatch, False, [TRACK])
    assert out == {'owned': 0, 'removed': 0} and removed == [] and scans == []


def test_a_group_of_candidates_settles_its_track_once(monkeypatch):
    out, removed, scans = _settle(monkeypatch, True, [TRACK, dict(TRACK), dict(TRACK)])
    assert out['owned'] == 1 and len(removed) == 1 and len(scans) == 1


# ── through the delete routes ────────────────────────────────────────────────

class _Cfg:
    def __init__(self, path):
        self.values = {'soulseek.download_path': path}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def get_active_media_server(self):
        return 'plex'


@pytest.fixture
def client(tmp_path, monkeypatch):
    q_api.configure(
        config_manager_=_Cfg(str(tmp_path)), docker_resolve_path_=lambda p: p,
        serve_audio_file_with_range=None, audio_mime_types={},
        post_process_matched_download=None, post_process_matched_download_with_verification=None,
        download_orchestrator_getter=lambda: None, matching_engine_getter=lambda: None,
        get_database_=lambda: object(), automation_engine_getter=lambda: None,
        web_scan_manager_getter=lambda: None)
    settled = []

    class _Now:
        def __init__(self, target, name=None, daemon=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(q_api.threading, 'Thread', _Now)
    import core.imports.quarantine_settle as S
    monkeypatch.setattr(S, 'settle_deleted', lambda infos, **k: settled.append([t['id'] for t in infos]))
    app = Flask(__name__)
    app.register_blueprint(q_api.bp)
    c = app.test_client()
    c.qdir = os.path.join(str(tmp_path), 'ss_quarantine')
    os.makedirs(c.qdir, exist_ok=True)
    c.settled = settled
    return c


def test_deleting_an_entry_settles_its_track(client):
    _entry(client.qdir, 'e1')
    assert client.delete('/api/quarantine/e1').status_code == 200
    assert client.settled == [['sp-1']]


def test_deleting_listed_entries_settles_their_tracks(client):
    _entry(client.qdir, 'e1')
    _entry(client.qdir, 'e2', {**TRACK, 'id': 'sp-2', 'name': 'Other'})
    r = client.post('/api/quarantine/delete', json={'ids': ['e1', 'e2']})
    assert r.get_json()['deleted'] == 2
    assert sorted(client.settled[0]) == ['sp-1', 'sp-2']


# ── the kept-existing exit ───────────────────────────────────────────────────

def test_a_kept_library_file_clears_its_wishlist_row(monkeypatch):
    from core.imports import pipeline
    calls = []
    monkeypatch.setattr(pipeline, 'check_and_remove_from_wishlist',
                        lambda ctx, **k: calls.append(k) or True)
    pipeline._settle_wishlist_for_kept_existing({'track_info': TRACK}, '/music/a.flac')
    assert calls == [{'published_path': '/music/a.flac', 'reason': 'already_owned'}]


def test_both_kept_existing_exits_settle_the_wishlist():
    import inspect
    from core.imports import pipeline
    src = inspect.getsource(pipeline)
    assert src.count("_settle_wishlist_for_kept_existing(context, final_path)") == 2


@pytest.mark.parametrize("source_info,force", [
    ({'enhance': True}, False),
    ({'job': 'quality_upgrade'}, False),
    ({'source': 'library_v2', 'upgrade_check': True, 'lib2_track_id': 7}, False),
    ({}, True),
])
def test_a_wish_for_a_better_copy_is_not_cleared_by_owning_one(monkeypatch, source_info, force):
    """an enhance / quality upgrade / upgrade check / forced re-download asked
    for something better than what's owned: keeping the old copy doesn't meet it"""
    from core.imports import pipeline
    calls = []
    monkeypatch.setattr(pipeline, 'check_and_remove_from_wishlist',
                        lambda ctx, **k: calls.append(k) or True)
    monkeypatch.setattr(pipeline, '_batch_force_replace', lambda ctx: force)
    ctx = {'track_info': {**TRACK, 'source_info': source_info}}
    pipeline._settle_wishlist_for_kept_existing(ctx, '/music/a.flac')
    assert calls == []


@pytest.mark.parametrize("extra", [
    {'source_info': {'job': 'quality_upgrade'}},
    {'source_info': {'enhance': True}},
    {'source_info': json.dumps({'source': 'library_v2', 'upgrade_check': True, 'lib2_track_id': 3})},
    {'_forced': True},
])
def test_deleting_an_upgrade_candidate_keeps_the_upgrade_wish(monkeypatch, extra):
    """the admin deleted a quarantined UPGRADE candidate: the library owning
    the old copy is not what that wish asked for"""
    out, removed, scans = _settle(monkeypatch, True, [{**TRACK, **extra}])
    assert out == {'owned': 0, 'removed': 0} and removed == [] and scans == []


def test_a_forced_download_is_read_from_the_sidecar(tmp_path):
    qdir = str(tmp_path)
    with open(os.path.join(qdir, "f1.flac.quarantined"), 'wb') as f:
        f.write(b'audio')
    with open(os.path.join(qdir, "f1.json"), 'w', encoding='utf-8') as f:
        json.dump({'context': {'track_info': TRACK, '_approved_quarantine_trigger': 'acoustid'}}, f)
    _entry(qdir, 'plain')
    got = {t['id'] if t['name'] == 'Wild Thing' else '?': t['_forced'] for t in track_infos_for(qdir, ['f1'])}
    assert got == {'sp-1': True}
    assert [t['_forced'] for t in track_infos_for(qdir, ['plain'])] == [False]
