"""#2562: Misfiled Song Repair. A song whose file's MusicBrainz release tag and
recording id name an empty slot on another release in the library gets a
finding; an approved finding moves it there, and nothing else.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from tests.lib2_seed import row_conn
from tests.library2.test_track_slot_move import _calls, _Config, _fresh_locks, lib  # noqa: F401

from core.repair_jobs import misfiled_song_repair as M

RELEASE = 'c29faa32-7515-44c1-9fad-e6e59a2f5397'
RECORDING = '292c96c7-30a0-45f1-8c2b-c8dfba554de3'


@pytest.fixture
def misfiled(lib):  # noqa: F811
    """the stray single's file is tagged with the soundtrack's release, and
    both rows carry the same recording: the slot it belongs in is empty"""
    conn = row_conn(lib['path'])
    conn.execute('UPDATE lib2_albums SET musicbrainz_id=? WHERE id=?', (RELEASE, lib['ost']))
    conn.execute('UPDATE lib2_tracks SET musicbrainz_id=? WHERE id IN (?,?)',
                 (RECORDING, lib['source'], lib['target']))
    conn.execute('UPDATE lib2_track_files SET tags_json=? WHERE id=?',
                 (json.dumps({'source_ids': {'MUSICBRAINZ_RELEASE_ID': RELEASE}}), lib['file_id']))
    conn.commit()
    conn.close()
    return lib


def _scan(lib, scope=None):
    found = []
    context = SimpleNamespace(
        db=lib['db'], scope=scope, check_stop=lambda: False, wait_if_paused=lambda: False,
        update_progress=None, create_finding=lambda **kw: found.append(kw) or True)
    result = M.MisfiledSongRepairJob().scan(context)
    return result, found


def _state(path):
    conn = row_conn(path)
    try:
        return {
            'tracks': [tuple(r) for r in conn.execute(
                'SELECT id, album_id, title, musicbrainz_id FROM lib2_tracks ORDER BY id')],
            'files': [tuple(r) for r in conn.execute(
                'SELECT id, track_id, path, file_state, owner_profile_id FROM lib2_track_files ORDER BY id')],
            'albums': [tuple(r) for r in conn.execute('SELECT id, title FROM lib2_albums ORDER BY id')],
        }
    finally:
        conn.close()


def _approve(lib, details, **kw):
    seen, write_tags, enqueue = _calls()
    details = dict(details, _explicit_single_fix=True)
    result = M.apply_suggestion(lib['db'], _Config(), 'track', f"lib2:{details['source_id']}",
                                details, write_tags_fn=write_tags, enqueue_fn=enqueue, **kw)
    return result, seen


def test_a_run_on_one_song_or_album_finds_what_belongs_out_of_it_or_into_it(misfiled):
    from core.repair_jobs.base import build_release_file_scope
    conn = row_conn(misfiled['path'])
    own, = conn.execute('SELECT path FROM lib2_track_files WHERE id=?', (misfiled['file_id'],)).fetchone()
    apart = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title) SELECT primary_artist_id, 'Apart'"
                         ' FROM lib2_albums WHERE id=?', (misfiled['ost'],)).lastrowid
    for album in (apart, misfiled['ost']):
        song = conn.execute("INSERT INTO lib2_tracks(album_id, title) VALUES(?, 'In place')", (album,)).lastrowid
        conn.execute('INSERT INTO lib2_track_files(track_id, path) VALUES(?, ?)', (song, f'{own}.{album}.flac'))
    conn.commit()
    conn.close()
    for kind, entity, count in (('track', misfiled['source'], 1), ('album', misfiled['ost'], 1), ('album', apart, 0)):
        assert len(_scan(misfiled, build_release_file_scope(misfiled['db'], kind, entity)[1])[1]) == count, (kind, entity)


def test_the_scan_finds_the_misfiled_song(misfiled):
    result, found = _scan(misfiled)
    assert result.findings_created == 1
    finding, = found
    assert finding['entity_id'] == f"lib2:{misfiled['source']}"
    assert (finding['details']['source_id'], finding['details']['target_id']) == (
        misfiled['source'], misfiled['target'])


def test_the_scan_is_a_dry_run(misfiled):
    before = _state(misfiled['path'])
    files_before = sorted(os.listdir(misfiled['tmp']))
    with open(misfiled['audio'], 'rb') as fh:
        audio_before = fh.read()
    _scan(misfiled)
    assert _state(misfiled['path']) == before
    assert sorted(os.listdir(misfiled['tmp'])) == files_before
    with open(misfiled['audio'], 'rb') as fh:
        assert fh.read() == audio_before


def test_an_approved_finding_moves_the_song_into_the_slot(misfiled):
    _result, found = _scan(misfiled)
    result, seen = _approve(misfiled, found[0]['details'])
    assert result['success'] is True
    conn = row_conn(misfiled['path'])
    assert conn.execute('SELECT track_id FROM lib2_track_files WHERE id=?',
                        (misfiled['file_id'],)).fetchone()[0] == misfiled['target']
    assert conn.execute('SELECT 1 FROM lib2_tracks WHERE id=?', (misfiled['source'],)).fetchone() is None
    conn.close()
    # only the moved song is retagged and filed
    assert seen['tags'] == [[misfiled['target']]]
    assert seen['organize'] == [(misfiled['ost'], [misfiled['target']])]


def test_the_whole_library_read_never_runs_under_the_write_lock(misfiled, monkeypatch):
    """the full candidates pass reads every file's tags; under BEGIN IMMEDIATE
    it held the write lock for all of it"""
    _result, found = _scan(misfiled)
    calls = []
    real = M.candidates

    def watched(conn, source_id=None):
        calls.append((source_id, conn.in_transaction))
        return real(conn, source_id=source_id)

    monkeypatch.setattr(M, 'candidates', watched)
    result, _seen = _approve(misfiled, found[0]['details'])
    assert result['success'] is True
    assert (None, False) in calls  # the whole-library check ran, with no lock
    assert all(source is not None for source, locked in calls if locked)
    assert (misfiled['source'], True) in calls  # and a narrow recheck under it


@pytest.mark.parametrize('outside', [
    "UPDATE lib2_track_files SET owner_profile_id=5 WHERE id=:file",    # another profile's library
    "UPDATE lib2_track_files SET import_status='staged' WHERE id=:file",  # not imported yet
])
def test_nothing_outside_the_shared_library_is_touched(misfiled, outside):
    _result, found = _scan(misfiled)
    details = found[0]['details']
    conn = row_conn(misfiled['path'])
    conn.execute(outside, {'file': misfiled['file_id']})
    conn.commit()
    conn.close()
    before = _state(misfiled['path'])
    result, found_again = _scan(misfiled)
    assert result.findings_created == 0 and found_again == []
    # an old finding approved now is refused, and changes nothing
    refused, seen = _approve(misfiled, details)
    assert refused['success'] is False
    assert seen == {'tags': [], 'organize': []}
    assert _state(misfiled['path']) == before


def test_a_slot_filled_since_the_scan_is_refused(misfiled):
    _result, found = _scan(misfiled)
    conn = row_conn(misfiled['path'])
    conn.execute("INSERT INTO lib2_track_files(track_id,path,format,is_primary,file_state)"
                 " VALUES(?,?,'flac',1,'active')", (misfiled['target'], '/music/other.flac'))
    conn.commit()
    conn.close()
    before = _state(misfiled['path'])
    result, _seen = _approve(misfiled, found[0]['details'])
    assert result['success'] is False
    assert _state(misfiled['path']) == before
