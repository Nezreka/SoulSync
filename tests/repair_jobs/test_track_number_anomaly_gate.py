"""Track Number Repair: the library's numbering, healed from the release.

The job looks only at an album where several tracks share one (disc, track)
number, the all-tracks-say-01 bug it exists for (3.6.1's anomaly gate), in the
library's numbers or in the numbers its files' stored snapshots carry. It
heals the catalogue from the release's tracklist (the owning edition, or a
complete provider tracklist for a release id the album carries), never writes
a tag or renames a file itself: the files follow through Re-tag's writer and
the Reorganize queue (``follow.follow_approved``).
"""

from __future__ import annotations

import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.schema import ensure_library_v2_schema
from core.repair_jobs import track_number_repair as tnr
from core.repair_jobs.base import JobContext
from tests.lib2_seed import RowDb


class _Cfg:
    def __init__(self, settings=None):
        self.settings = settings or {}

    def get(self, key, default=None):
        if key == 'repair.jobs.track_number_repair.settings':
            return self.settings
        return default


def _library(tmp_path, *, catalogue, files, edition=True, title=lambda n: f'Song {n}'):
    """an album of ``len(catalogue)`` tracks. ``catalogue``: the library's
    track numbers; ``files``: the number each file's stored snapshot holds
    (None: no file). ``edition``: a complete edition numbering them 1..n."""
    db = RowDb(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'Artist')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title) VALUES(1,1,'Album')")
        for n, number in enumerate(catalogue, 1):
            conn.execute('INSERT INTO lib2_tracks(id,album_id,title,track_number,disc_number)'
                         ' VALUES(?,1,?,?,1)', (n, title(n), number))
            if files[n - 1] is not None:
                conn.execute('INSERT INTO lib2_track_files(id,track_id,path,format,tags_json)'
                             " VALUES(?,?,?,'flac',?)",
                             (n, n, str(tmp_path / f'{n:02d}.flac'),
                              json.dumps({'title': title(n), 'track_number': files[n - 1]})))
        if edition:
            conn.execute('INSERT INTO lib2_release_editions(id,release_group_id,track_count,disc_count)'
                         f' VALUES(1,1,{len(catalogue)},1)')
            for n in range(1, len(catalogue) + 1):
                conn.execute('INSERT INTO lib2_recordings(id,title) VALUES(?,?)', (n, title(n)))
                conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,'
                             'track_number,disc_number) VALUES(1,?,?,?,1)', (n, n, n))
    return db


def _scan(db, tmp_path, monkeypatch, settings=None, fetch=None):
    asked = []
    monkeypatch.setattr('core.library2.completeness.resolve_tracklist',
                        fetch or (lambda _cfg, _conn, album_id: asked.append(album_id)))
    monkeypatch.setattr('core.library2.maintenance_subjects.owner_clause',
                        lambda **_k: '', raising=False)
    findings, followed = [], []
    monkeypatch.setattr('core.repair_jobs.follow.follow_approved',
                        lambda ctx, tracks, fields, **kw: followed.append((sorted(tracks), tuple(fields), kw))
                        or {'tags': {'written': len(tracks)}})
    result = tnr.TrackNumberRepairJob().scan(JobContext(
        db=db, transfer_folder=str(tmp_path), config_manager=_Cfg(settings),
        create_finding=lambda **kw: findings.append(kw) or True))
    return SimpleNamespace(findings=findings, followed=followed, asked=asked, result=result)


def _numbers(db):
    with closing(db._get_connection()) as conn:
        return [r[0] for r in conn.execute('SELECT track_number FROM lib2_tracks ORDER BY id')]


def test_an_all_01_library_is_healed_from_its_edition(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])

    run = _scan(db, tmp_path, monkeypatch)

    assert [f['details']['correct_track_num'] for f in run.findings] == [2, 3, 4]
    assert all(f['details']['heal'] for f in run.findings)
    assert 'Library: track 1 -> 3' in run.findings[1]['description']
    assert _numbers(db) == [1, 1, 1, 1]   # dry run: nothing changes
    assert run.followed == []


def test_a_normally_numbered_album_is_never_looked_at(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 2, 3, 4], files=[1, 2, 3, 4], edition=False)

    run = _scan(db, tmp_path, monkeypatch)

    assert run.findings == [] and run.asked == []


def test_files_behind_a_right_library_follow_it(tmp_path, monkeypatch):
    """nothing to heal: the files are behind the library, and follow it"""
    db = _library(tmp_path, catalogue=[1, 2, 3, 4], files=[1, 1, 1, 4], edition=False)

    run = _scan(db, tmp_path, monkeypatch)

    assert [(f['details']['correct_track_num'], f['details']['heal']) for f in run.findings] == [
        (2, False), (3, False)]
    assert run.asked == []   # the library's own numbers hold up, nothing fetched


def test_the_threshold_setting_is_honoured(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 1, 3], files=[1, 1, 3])

    assert _scan(db, tmp_path, monkeypatch).findings == []
    assert len(_scan(db, tmp_path, monkeypatch, {'anomaly_threshold': 2}).findings) == 1


def test_a_flat_multi_disc_album_is_not_an_anomaly(tmp_path, monkeypatch):
    """#1009: disc 1 track 1, disc 2 track 1, ... repeat each number once per disc"""
    db = _library(tmp_path, catalogue=[1, 2, 1, 2, 1, 2], files=[1, 2, 1, 2, 1, 2], edition=False)
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET disc_number=(id+1)/2')
        conn.execute("UPDATE lib2_track_files SET tags_json=json_set(tags_json,'$.disc_number',(id+1)/2)")

    assert _scan(db, tmp_path, monkeypatch).findings == []


def test_a_hand_set_number_wins_and_is_never_healed(tmp_path, monkeypatch):
    from core.library2.metadata_overrides import set_field_override
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])
    with closing(db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type='track', entity_id=3, field_name='track_number', value=9)

    run = _scan(db, tmp_path, monkeypatch)

    by_track = {f['entity_id']: f['details'] for f in run.findings}
    assert by_track['lib2:3']['correct_track_num'] == 9 and not by_track['lib2:3']['heal']


def test_no_complete_tracklist_no_renumbering(tmp_path, monkeypatch):
    """a guess is worse than no number: the tracklist fetcher is asked once,
    and without an answer the album stays as it is"""
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1], edition=False)

    run = _scan(db, tmp_path, monkeypatch)

    assert run.findings == [] and run.asked == [1]


def test_live_run_heals_then_hands_the_files_to_re_tag_and_reorganize(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])

    run = _scan(db, tmp_path, monkeypatch, {'dry_run': False})

    assert _numbers(db) == [1, 2, 3, 4]
    assert run.followed == [([2, 3, 4], tnr.NUMBER_FIELDS, {'reorganize': True, 'config_manager': run.followed[0][2]['config_manager']})]
    assert run.result.auto_fixed == 3


def test_a_locked_album_keeps_its_numbering(tmp_path, monkeypatch):
    from core.library2 import locks
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])
    with closing(db._get_connection()) as conn, conn:
        locks.set_lock(conn, 'album', 1)
    locks.invalidate()

    run = _scan(db, tmp_path, monkeypatch, {'dry_run': False})

    assert run.findings == [] and run.followed == []
    assert _numbers(db) == [1, 1, 1, 1]


def test_the_stored_tracklist_places_tracks_by_title(tmp_path, monkeypatch):
    """no editions: a complete provider tracklist stored for a release id the
    album carries; each title to its one entry, the version and the original
    apart (#1075), every script kept (#1306)"""
    from core.library2.completeness import _album_tracklist_context
    from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION
    from core.library2.provider_snapshots import record_provider_snapshot
    titles = {1: 'Like Spinning Plates', 2: "Like Spinning Plates ('Why Us?' Version)",
              3: '君のいない夜を越えて', 4: 'על הסף'}
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1], edition=False,
                  title=titles.get)
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET spotify_id='rel'")
        _, reference, _ = _album_tracklist_context(conn, 1)
        record_provider_snapshot(
            conn, provider='spotify', entity_type='album', entity_id=1, scope='tracklist',
            parser_version=TRACKLIST_PARSER_VERSION, is_complete=True, provider_entity_id='rel',
            payload={'reference': reference, 'tracks': [
                {'title': 'על הסף', 'track_number': 1},
                {'title': "Like Spinning Plates ('Why Us?' Version)", 'track_number': 2},
                {'title': '君のいない夜を越えて', 'track_number': 3},
                {'title': 'Like Spinning Plates', 'track_number': 4}]})
        assert tnr.release_numbering(conn, 1) == {1: (4, 1), 2: (2, 1), 3: (3, 1), 4: (1, 1)}


@pytest.mark.parametrize('complete,known_release', [(False, True), (True, False)])
def test_only_a_complete_tracklist_for_a_known_release_counts(tmp_path, complete, known_release):
    from core.library2.completeness import _album_tracklist_context
    from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION
    from core.library2.provider_snapshots import record_provider_snapshot
    db = _library(tmp_path, catalogue=[1, 1, 1], files=[1, 1, 1], edition=False)
    with closing(db._get_connection()) as conn, conn:
        if known_release:
            conn.execute("UPDATE lib2_albums SET spotify_id='rel'")
        _, reference, _ = _album_tracklist_context(conn, 1)
        record_provider_snapshot(
            conn, provider='spotify', entity_type='album', entity_id=1, scope='tracklist',
            parser_version=TRACKLIST_PARSER_VERSION, is_complete=complete, provider_entity_id='rel',
            payload={'reference': reference,
                     'tracks': [{'title': f'Song {n}', 'track_number': n} for n in (1, 2, 3)]})
        assert tnr.release_numbering(conn, 1) == {}


def test_an_entry_two_tracks_claim_is_nobodys():
    rows = [{'id': 1, 'title': 'Intro'}, {'id': 2, 'title': 'Intro'}, {'id': 3, 'title': 'Outro'}]
    entries = [{'title': 'Intro', 'track_number': 1, 'disc_number': 1},
               {'title': 'Outro', 'track_number': 9, 'disc_number': 1}]

    assert tnr._match_titles(rows, entries, 0.8) == {3: (9, 1)}


class _Worker:
    """the worker's fix path, without its loops"""

    def __init__(self, db, tmp_path, settings=None):
        from core.repair_worker import RepairWorker
        self.worker = RepairWorker.__new__(RepairWorker)
        self.worker.db, self.worker.transfer_folder = db, str(tmp_path)
        self.worker._config_manager = _Cfg(settings)


def test_approving_heals_the_library_then_the_files_follow(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])
    followed = []
    monkeypatch.setattr('core.repair_jobs.follow.follow_approved',
                        lambda ctx, tracks, fields, **kw: followed.append((tracks, fields, kw))
                        or {'tags': {'written': 1}, 'reorganize': 'queued'})

    out = _Worker(db, tmp_path).worker._fix_track_number(
        'track', 'lib2:3', str(tmp_path / '03.flac'), {'correct_track_num': 3})

    assert out['success'] and out['healed'] and 'moving it into its folder' in out['message']
    assert _numbers(db) == [1, 1, 3, 1]
    assert followed == [([3], tnr.NUMBER_FIELDS, {'reorganize': True, 'config_manager': followed[0][2]['config_manager']})]


def test_approving_a_stale_finding_changes_nothing(tmp_path, monkeypatch):
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])
    monkeypatch.setattr('core.repair_jobs.follow.follow_approved',
                        lambda *a, **k: pytest.fail('nothing may follow a stale finding'))

    out = _Worker(db, tmp_path).worker._fix_track_number(
        'track', 'lib2:3', str(tmp_path / '03.flac'), {'correct_track_num': 7})

    assert not out['success'] and out['retryable']
    assert _numbers(db) == [1, 1, 1, 1]


def test_a_failed_tag_write_keeps_the_healed_library(tmp_path, monkeypatch):
    """catalogue first: a projection that fails leaves the corrected library,
    and the next run of Re-tag finds the file again"""
    db = _library(tmp_path, catalogue=[1, 1, 1, 1], files=[1, 1, 1, 1])
    monkeypatch.setattr('core.repair_jobs.follow.follow_approved',
                        lambda *a, **k: {'tags': {'failed': 1, 'errors': [{'error': 'save aborted'}]}})

    out = _Worker(db, tmp_path).worker._fix_track_number(
        'track', 'lib2:2', str(tmp_path / '02.flac'), {'correct_track_num': 2})

    assert not out['success'] and out['retryable'] and 'save aborted' in out['error']
    assert _numbers(db)[1] == 2


def test_an_old_folder_scan_finding_asks_for_a_new_run(tmp_path):
    db = _library(tmp_path, catalogue=[1, 2], files=[1, 2])

    out = _Worker(db, tmp_path).worker._fix_track_number(
        'file', None, str(tmp_path / '01.flac'), {'correct_track_num': 1})

    assert not out['success'] and 'run Track Number Repair again' in out['error']


def test_a_finished_download_batch_asks_for_a_scoped_run(tmp_path):
    db = _library(tmp_path, catalogue=[1, 2], files=[1, 2])
    worker = _Worker(db, tmp_path).worker
    import threading
    worker._batch_folders, worker._batch_folders_lock = {'b1': {str(tmp_path)}}, threading.Lock()
    asked = []
    worker.run_job_now = lambda job_id, **kw: asked.append((job_id, kw)) or True

    worker.process_batch('b1')

    assert asked == [('track_number_repair', {
        'scope': {'file_paths': [str(tmp_path / '01.flac'), str(tmp_path / '02.flac')]},
        'respect_enabled': True, 'background': True})]
