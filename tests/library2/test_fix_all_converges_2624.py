"""#2624: Fix All re-tried the same 71 findings on every run.

each kind here either can't be fixed by a bulk run (skipped, not failed),
can never be fixed any more (stale, retired), or was judged against a value
the library no longer holds. and two cover fixes undid each other.
"""

import json
from contextlib import closing

import pytest

from core.library2 import retag
from core.library2.validation import finding_verified
from core.repair_worker import RepairWorker
from tests.library2.test_metadata_consistency import (  # noqa: F401 - fixtures
    _no_cover_art_artist_name_search, library,
)


def _worker(db, config=None):
    worker = object.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, config, None
    return worker


# 1. a suspect album tag needs Re-identify: skipped, never "failed"

def test_suspect_album_tag_is_skipped_by_design():
    result = _worker(None)._fix_suspect_album_tag('track', 'lib2:1', None, {})
    assert result['success'] is False and result['skipped_by_design'] is True


# 2. the file belongs to another track now: stale, so the finding retires

def test_a_file_of_another_track_raises_its_own_error(library):
    db, path, _ = library
    with pytest.raises(retag.FileOwnershipChanged):
        retag.repair_field_protection(db, str(path), {'_retag': True}, track_id=3, file_id=1)
    # still a ValueError for every caller that catches that
    assert issubclass(retag.FileOwnershipChanged, ValueError)


def test_the_retag_fix_calls_it_stale(library, monkeypatch):
    db, path, config = library
    worker = _worker(db, config)
    monkeypatch.setattr(worker, '_resolve_finding_path', lambda entity_id, p: (p, None))
    result = worker._fix_library_retag('track', 'lib2:3', str(path),
                                       {'retag_options': {}, 'validation': {'file_id': 1}})
    assert result['success'] is False and result.get('stale') is True, result


# 3. a row is judged against what the library holds now, not at scan time

def _isrc_finding(frozen):
    return {'finding_type': 'library_retag',
            'details': {'required_fields': ['isrc'],
                        'diff': [{'field': 'isrc', 'file_key': 'isrc', 'file_value': '',
                                  'db_value': frozen, 'changed': True}]}}


def _file(db, isrc_in_file, isrc_in_library):
    tags = {'title': 'Track 7', '_validation': {'checks': {'title': 'correct'}}}
    if isrc_in_file:
        tags['isrc'] = isrc_in_file
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET isrc=? WHERE id=7', (isrc_in_library,))
        conn.execute('UPDATE lib2_track_files SET tags_json=? WHERE id=1', (json.dumps(tags),))
        return dict(conn.execute('SELECT * FROM lib2_track_files WHERE id=1').fetchone())


@pytest.mark.parametrize('in_file,in_library,closes', [
    ('NEW', 'NEW', True),     # the library changed since the scan; the file follows it now
    (None, None, True),       # the library lost the value: nothing left to write
    (None, 'NEW', False),     # the library still has one the file lacks
    ('OLD', 'NEW', False),    # the file still holds what the library moved away from
])
def test_the_verifier_reads_the_library_now(library, in_file, in_library, closes):
    db, _, _ = library
    row = _file(db, in_file, in_library)
    with closing(db._get_connection()) as conn:
        verdict = finding_verified(conn, _isrc_finding('OLD-FROM-SCAN'), [row])
    assert (verdict is not False) is closes


# 5. a split whose album is gone: stale. and an exception leaves its reason

def test_a_split_with_a_deleted_album_is_stale(library):
    db, _, _ = library
    result = _worker(db)._fix_album_tag_inconsistency('album', 'lib2:99', None, {
        'server_split': True, 'album_ids': [99], 'split_catalogue_state': [],
        'inconsistencies': [{'field': 'album', 'canonical': 'Album'}], 'tracks': [{'track_id': 'lib2:7'}]})
    assert result['success'] is False and result.get('stale') is True, result


def test_a_fix_that_raises_keeps_its_reason_on_the_row(library, monkeypatch):
    db, path, config = library
    with closing(db._get_connection()) as conn, conn:
        fid = conn.execute(
            "INSERT INTO repair_findings(job_id,finding_type,severity,entity_type,entity_id,file_path,"
            "title,description,details_json) VALUES('album_tag_consistency','album_tag_inconsistency',"
            "'info','album','lib2:1',?,'x','x','{}')", (str(path),)).lastrowid
    worker = _worker(db, config)

    def boom(*a, **k):
        raise RuntimeError('handler blew up')

    monkeypatch.setattr(worker, '_fix_handlers', lambda: {'album_tag_inconsistency': boom})
    result = worker.fix_finding(fid)
    assert result['success'] is False
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT last_error FROM repair_findings WHERE id=?',
                            (fid,)).fetchone()[0] == 'handler blew up'
