"""#2789: "safe" means what the Tools page says it means, on both sides.

Fix all safe and the maintenance automation's "apply fixes when the scan
ends" used to take every music type that wasn't destructive: 36 of 49,
downloads, file moves and artist merges included. Now every fixable type has
one nature in core/repair_fix_kinds.py, safe is data or tags, and a person
picks per type what fixes itself (downloads and moves off unless switched on,
decisions and deletions never).

This module also owns webui/src/routes/tools/fix-kinds-parity.json: it checks
the file against the python rule, and -tools.groups.test.ts checks the page's
isSafeType against the same rows. Either side drifting fails a test.

Regenerate with:  .venv/bin/python tests/repair/test_fix_kinds_2789.py
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path

import pytest

from core.repair_fix_kinds import (
    ACQUIRES, AUTO_FIX_CONFIG_KEY, DATA, DECISION, DESTRUCTIVE, FILES, FIX_CHOICES, KEEPS_THE_FILE, MUSIC_FIX_NATURE,
    TAGS, auto_fix_on, can_switch, clean_auto_fix_choices, is_safe_flags, nature_flags, takes_a_file,
)
from core.video.repair.catalog import VIDEO_FINDING_TYPE_META, is_safe_type

FIXTURE = (Path(__file__).resolve().parents[2] / 'webui' / 'src' / 'routes' / 'tools'
           / 'fix-kinds-parity.json')
FLAG_KEYS = ('destructive', 'acquires', 'moves_files', 'writes_tags', 'needs_decision')


def _build() -> dict:
    rows = []
    for t in sorted(MUSIC_FIX_NATURE):
        nature = MUSIC_FIX_NATURE[t]
        flags = nature_flags(nature)
        rows.append({'side': 'music', 'type': t, 'nature': nature, 'fixable': True, **flags,
                     'safe': is_safe_flags(True, flags), 'auto_fix_default': auto_fix_on(t, {}),
                     'auto_fix_switch': can_switch(t)})
    for t in sorted(VIDEO_FINDING_TYPE_META):
        meta = VIDEO_FINDING_TYPE_META[t]
        flags = {k: bool(meta.get(k)) for k in FLAG_KEYS}
        rows.append({'side': 'video', 'type': t, 'fixable': True, **flags,
                     'safe': is_safe_flags(True, flags)})
    rows.append({'side': 'rule', 'type': 'unfixable', 'fixable': False,
                 **{k: False for k in FLAG_KEYS}, 'safe': False})
    return {'_about': ('#2789: what safe means, held in step on both sides. '
                       'tests/repair/test_fix_kinds_2789.py checks every row against '
                       'core/repair_fix_kinds.py; -tools.groups.test.ts checks isSafeType '
                       'against the same rows. regenerate: see that python test.'),
            'rows': rows}


# ── the table ────────────────────────────────────────────────────────────────

def test_the_parity_file_matches_the_rule():
    assert json.loads(FIXTURE.read_text(encoding='utf-8')) == _build(), (
        'regenerate webui/src/routes/tools/fix-kinds-parity.json: '
        '.venv/bin/python tests/repair/test_fix_kinds_2789.py')


def _bare_worker():
    from core.repair_worker import RepairWorker
    return RepairWorker.__new__(RepairWorker)   # no __init__: no threads, no config


def test_every_fix_handler_says_what_it_does_and_nothing_else_is_listed():
    handlers = set(_bare_worker()._fix_handlers())
    assert handlers - set(MUSIC_FIX_NATURE) == set(), 'classify the new type in core/repair_fix_kinds.py'
    # two old destructive types kept so a finding on record still reads as one
    assert set(MUSIC_FIX_NATURE) - handlers == {'duplicate_tracks', 'single_album_redundant'}


def test_the_issue_types_are_not_safe():
    # what #2789 found under "safe"
    downloads = {'incomplete_album', 'missing_discography_release', 'missing_discography_track',
                 'quality_below_cutoff', 'quality_upgrade_review'}
    moves = {'path_mismatch'}
    decisions = {'artist_merge_doubt', 'artist_merge_made', 'artist_merged_by_mistake',
                 'canonical_version', 'file_tags_differ', 'compilation_track_origin'}
    assert {t: MUSIC_FIX_NATURE[t] for t in downloads} == dict.fromkeys(downloads, ACQUIRES)
    assert {t: MUSIC_FIX_NATURE[t] for t in moves} == dict.fromkeys(moves, FILES)
    assert {t: MUSIC_FIX_NATURE[t] for t in decisions} == dict.fromkeys(decisions, DECISION)
    for t in downloads | moves | decisions:
        assert not is_safe_flags(True, nature_flags(MUSIC_FIX_NATURE[t])), t


def test_destructive_types_are_still_the_ones_the_worker_kept_out():
    from core.repair_worker import DESTRUCTIVE_FINDING_TYPES
    assert DESTRUCTIVE_FINDING_TYPES == frozenset({
        'orphan_file', 'dead_file', 'library_unreachable', 'corrupt_audio', 'fake_lossless',
        'unwanted_content', 'short_preview_track', 'expired_download', 'empty_folder',
        'duplicate_tracks', 'native_duplicate_tracks', 'native_duplicate_releases',
        'single_album_redundant', 'quality_upgrade', 'acoustid_mismatch'})


def test_which_fixes_can_take_a_file_away():
    """a new destructive type does until somebody says which answers keep it"""
    can = {t for t in MUSIC_FIX_NATURE if takes_a_file(t, 'delete')}
    destructive = {t for t, nature in MUSIC_FIX_NATURE.items() if nature == DESTRUCTIVE}
    assert can - destructive == {'missing_lossy_copy'}
    assert destructive - can == {'dead_file', 'library_unreachable', 'empty_folder', 'native_duplicate_releases'}
    for t, answers in KEEPS_THE_FILE.items():
        assert MUSIC_FIX_NATURE[t] == DESTRUCTIVE
        assert answers is None or answers <= {a.partition(':')[0] for a in FIX_CHOICES[t]} | {''}, t
    assert takes_a_file('acoustid_mismatch', 'redownload') and not takes_a_file('acoustid_mismatch', 'retag:2')
    assert takes_a_file('orphan_file') and takes_a_file('orphan_file', 'delete_confirmed')


def test_defaults_are_on_for_data_and_tags_only():
    for t, nature in MUSIC_FIX_NATURE.items():
        assert auto_fix_on(t, {}) is (nature in (DATA, TAGS)), t


def test_a_saved_map_can_never_switch_on_a_decision_or_a_deletion():
    saved = {'artist_merge_doubt': True, 'dead_file': True, 'quality_below_cutoff': True,
             'missing_lyrics': False, 'path_mismatch': 'yes', 'nope': True}
    clean = clean_auto_fix_choices(saved)
    assert clean == {'quality_below_cutoff': True, 'missing_lyrics': False}
    assert auto_fix_on('artist_merge_doubt', saved) is False
    assert auto_fix_on('dead_file', saved) is False
    assert clean_auto_fix_choices(None) == {} and clean_auto_fix_choices([1]) == {}


def test_video_safe_set():
    # the shared rule; subtitles are downloaded files and a match is a
    # person's call, so fix all safe leaves both since #2789
    assert {t for t in VIDEO_FINDING_TYPE_META if is_safe_type(t)} == {
        t for t, m in VIDEO_FINDING_TYPE_META.items()
        if not (m.get('destructive') or m.get('acquires') or m.get('needs_decision'))}
    assert not is_safe_type('missing_episodes') and is_safe_type('metadata_gap')
    assert not is_safe_type('missing_subtitles') and not is_safe_type('wrong_match')


# ── the worker ───────────────────────────────────────────────────────────────

class _Conn(sqlite3.Connection):
    def close(self):  # noqa: A003 - the worker closes in finally; keep it for asserts
        pass


class _Db:
    def __init__(self, conn):
        self._conn = conn

    def _get_connection(self):
        return self._conn


class _Config:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value


@pytest.fixture(autouse=True)
def _one_library(monkeypatch):
    import core.library_scope as library_scope
    monkeypatch.setattr(library_scope, 'SCOPE_PARKED', True)
    library_scope.invalidate_library_scope_cache()
    yield
    library_scope.invalidate_library_scope_cache()


def _worker(config=None):
    conn = sqlite3.connect(':memory:', factory=_Conn)
    conn.execute("""
        CREATE TABLE repair_findings (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
            finding_type TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'info',
            status TEXT NOT NULL DEFAULT 'pending', entity_type TEXT, entity_id TEXT,
            file_path TEXT, title TEXT NOT NULL DEFAULT '', description TEXT,
            details_json TEXT DEFAULT '{}', user_action TEXT, resolved_at TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, last_error TEXT)""")
    w = _bare_worker()
    w.db = _Db(conn)
    w._config_manager = config
    w._bulk_fix_lock = threading.Lock()
    w._bulk_fix_thread = None
    w._bulk_fix_stop_event = threading.Event()
    w._bulk_fix_state = {}
    w.should_stop = False
    return w


def _add(w, *types, job='some_job'):
    for t in types:
        w.db._conn.execute(
            "INSERT INTO repair_findings (job_id, finding_type, entity_id) VALUES (?, ?, ?)",
            (job, t, f'lib2:{len(t)}'))


def _types(w, ids):
    return {w.db._conn.execute("SELECT finding_type FROM repair_findings WHERE id=?",
                               (i,)).fetchone()[0] for i in ids}


EVERY_KIND = ('missing_lyrics', 'missing_artist_art', 'quality_below_cutoff', 'path_mismatch',
              'artist_merge_doubt', 'dead_file')


def test_fix_all_safe_takes_data_and_tags_only_by_default():
    w = _worker(_Config())
    _add(w, *EVERY_KIND)
    safe = w._pending_fixable_ids(safe_only=True)
    assert _types(w, safe) == {'missing_lyrics', 'missing_artist_art'}
    # the mixed-selection guard reads the same set
    assert w._pending_types_for_scope(safe_only=True) == {'missing_lyrics', 'missing_artist_art'}


def test_a_photo_found_by_name_only_waits_for_someone_to_look_2888():
    w = _worker(_Config())
    w.db._conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, entity_id, details_json)"
        " VALUES ('missing_cover_art', 'missing_artist_art', 'lib2:1', '{\"by_name_only\": true}')")
    w.db._conn.execute(
        "INSERT INTO repair_findings (job_id, finding_type, entity_id, details_json)"
        " VALUES ('missing_cover_art', 'missing_artist_art', 'lib2:2', '{\"by_name_only\": false}')")
    safe = w._pending_fixable_ids(safe_only=True)
    assert [w.db._conn.execute("SELECT entity_id FROM repair_findings WHERE id=?", (i,)).fetchone()[0]
            for i in safe] == ['lib2:2']
    # applying it by hand still works: only the unattended runs leave it
    assert len(w._pending_fixable_ids(safe_only=False)) == 2


def test_a_split_whose_artist_is_a_guess_waits_for_someone_to_look():
    """most of the files, or Various Artists for three names: the whole album
    is filed by it. one the provider names, and a tag that differs from the
    library, go along. an older finding never said which it was"""
    w = _worker(_Config())
    for entity, details in (('lib2:1', '{"folder_split": true, "guessed_owner": true}'),
                            ('lib2:2', '{"folder_split": true, "guessed_owner": false}'),
                            ('lib2:3', '{"folder_split": true}'), ('lib2:4', '{}')):
        w.db._conn.execute(
            "INSERT INTO repair_findings (job_id, finding_type, entity_id, details_json)"
            " VALUES ('album_tag_consistency', 'album_tag_inconsistency', ?, ?)", (entity, details))
    assert [w.db._conn.execute("SELECT entity_id FROM repair_findings WHERE id=?", (i,)).fetchone()[0]
            for i in w._pending_fixable_ids(safe_only=True)] == ['lib2:2', 'lib2:4']
    assert len(w._pending_fixable_ids(safe_only=False)) == 4


def test_a_switched_on_download_joins_and_a_switched_off_tag_type_leaves():
    w = _worker(_Config({AUTO_FIX_CONFIG_KEY: {'quality_below_cutoff': True,
                                               'missing_lyrics': False,
                                               'artist_merge_doubt': True,
                                               'dead_file': True}}))
    _add(w, *EVERY_KIND)
    assert _types(w, w._pending_fixable_ids(safe_only=True)) == {
        'missing_artist_art', 'quality_below_cutoff'}
    assert w._pending_types_for_scope(safe_only=True) == {
        'missing_artist_art', 'quality_below_cutoff'}


def test_no_settings_at_all_still_means_the_safe_defaults():
    w = _worker(None)
    _add(w, *EVERY_KIND)
    assert _types(w, w._pending_fixable_ids(safe_only=True)) == {'missing_lyrics', 'missing_artist_art'}


def test_the_catalog_sends_what_the_page_reads():
    w = _worker(_Config({AUTO_FIX_CONFIG_KEY: {'path_mismatch': True}}))
    rows = {r['type']: r for r in w.get_finding_type_catalog()}
    for t, row in rows.items():
        flags = {k: row[k] for k in FLAG_KEYS}
        assert row['safe'] == is_safe_flags(row['fixable'], flags), t
        assert row['auto_fix'] == (row['fixable'] and auto_fix_on(t, {'path_mismatch': True})), t
    assert rows['quality_below_cutoff']['acquires'] and not rows['quality_below_cutoff']['safe']
    assert rows['path_mismatch']['moves_files'] and rows['path_mismatch']['auto_fix']
    assert rows['path_mismatch']['auto_fix_default'] is False
    assert rows['artist_merge_doubt']['needs_decision'] and not rows['artist_merge_doubt']['auto_fix_switch']
    assert rows['missing_cover_art']['writes_tags'] and rows['missing_cover_art']['safe']
    # the run and the count agree: the catalog's auto_fix set is the run's set
    assert {t for t, r in rows.items() if r['auto_fix']} == w.auto_fix_types()


def test_switching_stores_only_what_differs_and_refuses_the_locked_ones():
    cfg = _Config()
    w = _worker(cfg)
    assert w.set_auto_fix('quality_below_cutoff', True)['success']
    assert w.set_auto_fix('missing_lyrics', False)['success']
    assert cfg.data[AUTO_FIX_CONFIG_KEY] == {'quality_below_cutoff': True, 'missing_lyrics': False}
    assert w.set_auto_fix('missing_lyrics', True)['success']      # back to its default
    assert cfg.data[AUTO_FIX_CONFIG_KEY] == {'quality_below_cutoff': True}
    for locked in ('artist_merge_doubt', 'dead_file'):
        assert w.set_auto_fix(locked, True)['success'] is False
    assert w.set_auto_fix('no_such_type', True)['success'] is False
    assert cfg.data[AUTO_FIX_CONFIG_KEY] == {'quality_below_cutoff': True}


def test_an_install_with_the_2761_option_on_lands_on_the_safe_defaults():
    """the migration: nothing was ever stored, so the option now applies the
    data and tag types it always applied, and none of the downloads, moves or
    decisions it used to sweep up"""
    from core.repair_worker import DESTRUCTIVE_FINDING_TYPES
    w = _worker(_Config({'repair.master_enabled': True}))
    before = set(w._fix_handlers()) - DESTRUCTIVE_FINDING_TYPES   # what 3.7.3 applied
    now = w.auto_fix_types()
    kept = {t for t in before if MUSIC_FIX_NATURE[t] in (DATA, TAGS)}
    assert now == kept
    dropped = before - now
    assert all(MUSIC_FIX_NATURE[t] in (FILES, ACQUIRES, DECISION) for t in dropped)
    assert now.isdisjoint(DESTRUCTIVE_FINDING_TYPES)
    assert {'quality_below_cutoff', 'incomplete_album', 'path_mismatch',
            'artist_merge_doubt'} <= dropped


def test_after_scan_runs_safe_only_for_the_job():
    asked = []
    w = _worker(_Config())
    w.start_bulk_fix = lambda **kw: asked.append(kw) or {'started': True, 'total': 1}
    w._sleep_or_stop = lambda s: False
    w._apply_safe_after_scan('missing_lyrics', wait_seconds=0)
    for _ in range(200):
        if asked:
            break
        threading.Event().wait(0.01)
    assert asked == [{'job_id': 'missing_lyrics', 'safe_only': True}]


def test_nature_names_are_the_ones_the_page_knows():
    # -tools.groups.ts FIX_NATURE_LABEL keys
    assert {DATA, TAGS, FILES, ACQUIRES, DECISION, DESTRUCTIVE} == set(MUSIC_FIX_NATURE.values())


# ── the route ────────────────────────────────────────────────────────────────

@pytest.fixture()
def client(monkeypatch):
    from flask import Flask

    import api.repair as repair_api
    import core.profile_context as profile_context
    monkeypatch.setattr(profile_context, 'is_admin_request', lambda: True)
    w = _worker(_Config())
    repair_api.configure(worker_getter=lambda: w, image_url_fixer=lambda url: url,
                         metadata_cache=None)
    app = Flask(__name__)
    app.register_blueprint(repair_api.create_blueprint())
    return app.test_client(), w


def test_the_route_switches_one_type_and_answers_with_the_catalog(client):
    http, w = client
    res = http.post('/api/repair/auto-fix', json={'finding_type': 'quality_below_cutoff',
                                                  'auto_fix': True})
    assert res.status_code == 200
    rows = {r['type']: r for r in res.get_json()['types']}
    assert rows['quality_below_cutoff']['auto_fix'] is True
    assert 'quality_below_cutoff' in w.auto_fix_types()


def test_the_route_refuses_a_locked_type_and_a_bad_body(client):
    http, w = client
    assert http.post('/api/repair/auto-fix', json={'finding_type': 'artist_merge_doubt',
                                                   'auto_fix': True}).status_code == 400
    assert http.post('/api/repair/auto-fix', json={'finding_type': 'missing_lyrics',
                                                   'auto_fix': 'yes'}).status_code == 400
    assert 'artist_merge_doubt' not in w.auto_fix_types()


# ── what fixes itself never deletes or moves (review of #2789) ───────────────

def _lossy_worker(tmp_path, monkeypatch, removed):
    import shutil as _shutil
    import subprocess as _subprocess
    from types import SimpleNamespace

    from core.repair_worker import RepairWorker
    w = RepairWorker(database=SimpleNamespace())
    values = {'lossy_copy.codec': 'mp3', 'lossy_copy.bitrate': '320',
              'lossy_copy.delete_original': True, 'soulseek.download_path': ''}
    w._config_manager = SimpleNamespace(get=lambda k, d=None: values.get(k, d))
    w.transfer_folder = str(tmp_path)
    monkeypatch.setattr('core.quality.selection.load_profile_by_id', lambda _pid: None)
    monkeypatch.setattr(_shutil, 'which', lambda _: '/fake/ffmpeg')
    monkeypatch.setattr('core.imports.file_ops.probe_audio_quality', lambda _p: None)
    monkeypatch.setattr('core.metadata.lossy_tags.carry_tags_to_lossy_copy', lambda *a, **k: None)
    monkeypatch.setattr('mutagen.File', lambda _p: object())

    def run(cmd, **kw):
        Path(cmd[-1]).write_bytes(b'mp3')
        return SimpleNamespace(returncode=0, stderr='', stdout='')
    monkeypatch.setattr(_subprocess, 'run', run)
    w._record_lossy_replacement = lambda *a, **k: None

    def remove(path, details, reason=''):
        removed.append(path)
        Path(path).unlink()
        return {'success': True}
    w._remove_native_repair_file = remove
    return w


def test_a_lossy_copy_that_fixes_itself_keeps_the_original(tmp_path, monkeypatch):
    removed = []
    flac = tmp_path / 'song.flac'
    flac.write_bytes(b'flac')
    w = _lossy_worker(tmp_path, monkeypatch, removed)
    res = w._fix_missing_lossy_copy('track', '1', str(flac), {'_unattended': True})
    assert res['success'] and res['action'] == 'converted'
    assert flac.exists() and removed == []
    assert 'original was kept' in res['message']


def test_a_lossy_copy_someone_asked_for_still_honours_delete_original(tmp_path, monkeypatch):
    removed = []
    flac = tmp_path / 'song.flac'
    flac.write_bytes(b'flac')
    w = _lossy_worker(tmp_path, monkeypatch, removed)
    res = w._fix_missing_lossy_copy('track', '1', str(flac), {'_explicit_single_fix': True})
    assert res['action'] == 'converted_and_deleted'
    assert removed == [str(flac)] and not flac.exists()


def test_fix_all_safe_runs_unattended_and_a_plain_fix_all_does_not():
    seen = []
    w = _worker(_Config())
    w.fix_finding = lambda fid, fix_action=None, unattended=False: (
        seen.append(unattended) or {'success': True})
    for safe in (True, False):
        w._bulk_fix_state = {'running': True, 'total': 1, 'done': 0, 'fixed': 0, 'failed': 0,
                             'skipped': 0, 'partial': 0, 'other_artist_skipped': 0,
                             'needs_you': {}, 'stopped': False, 'safe_only': safe,
                             'errors': [], 'error': None, 'note': None, 'per_type': {}}
        w._run_bulk_fix([1])
    assert seen == [True, False]


def test_a_split_that_fixes_itself_never_queues_reorganize(monkeypatch):
    import core.library2.native_enrich as native_enrich
    monkeypatch.setattr(native_enrich, 'split_confirmed', lambda *a: True)
    monkeypatch.setattr(native_enrich, 'heal_combined_artist',
                        lambda *a, **k: {'track_ids': [1], 'component_ids': [2, 3]})
    asked = []
    w = _worker(_Config())
    w._comma_split_breaks_a_name = lambda *a: None
    w._comma_split_artist = lambda *a: 5
    w.request_projection = lambda ids, **kw: asked.append(kw) or {}
    details = {'split_artists': ['A', 'B'], 'combined_name': 'A, B', 'library_v2_native': True}
    assert w._fix_comma_artist_split('artist', 'lib2:5', None, {**details, '_unattended': True})['success']
    assert w._fix_comma_artist_split('artist', 'lib2:5', None, dict(details))['success']
    assert [kw['reorganize'] for kw in asked] == [False, True]
    assert all(kw['retag'] for kw in asked)


def test_only_a_type_with_a_fix_names_choices():
    from core.repair_fix_kinds import FIX_CHOICES
    rows = {r['type']: r for r in _worker(None).get_finding_type_catalog()}
    assert {t for t, r in rows.items() if r.get('choices')} == set(FIX_CHOICES)


def test_a_bulk_fix_nobody_watches_leaves_the_guesses():
    w, seen = _worker(None), []
    _add(w, *EVERY_KIND)
    w.db._conn.execute("UPDATE repair_findings SET details_json='{\"by_name_only\": true}'"
                       " WHERE finding_type='missing_artist_art'")
    w.fix_finding = lambda fid, fix_action=None, unattended=False: seen.append((fid, unattended)) or {'success': True}
    w.bulk_fix_findings(unattended=True)
    assert all(unattended for _, unattended in seen)
    assert _types(w, [fid for fid, _ in seen]) == set(EVERY_KIND) - {'missing_artist_art'}


if __name__ == '__main__':
    FIXTURE.write_text(json.dumps(_build(), indent=2) + '\n', encoding='utf-8')
    print(f'wrote {FIXTURE}')
