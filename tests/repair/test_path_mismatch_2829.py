"""#2829: a Path Mismatch bulk repair moved ~6,900 files out of an extra
music library into the wrong folder.

The fix took the destination the scan had saved, whatever the settings said
by then, moved files from one library folder into another without asking,
and kept no record of what it moved. Pinned here:

- a saved destination today's plan no longer gives is stale: nothing moves
- a move between library folders waits for the run to allow it
- a destination outside every library folder is refused
- every move is journaled, and a batch undoes back to where it was
- moves an older run made out of a library can be found and moved back
"""

from __future__ import annotations

import json
import os

import pytest

import core.library2.reorganize_bridge as bridge
from core.library import path_moves
from core.repair_worker import RepairWorker
from database.music_database import MusicDatabase


class _Cfg:
    def __init__(self, values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    monkeypatch.setattr('core.library_rules._own_library_roots', lambda: [])
    path_moves.forget_plans()
    collection = tmp_path / 'collection'
    transfer = collection / 'Artists'
    secondary = tmp_path / 'secondary'
    transfer.mkdir(parents=True)
    secondary.mkdir()
    cfg = _Cfg({'soulseek.transfer_path': str(transfer),
                'library.music_paths': [str(secondary)]})
    db = MusicDatabase(str(tmp_path / 'music.db'))
    with db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_artists (id, name, name_key) VALUES (1, 'Artist', 'artist')")
        conn.execute("INSERT INTO lib2_albums (id, primary_artist_id, title, origin)"
                     " VALUES (1, 1, 'Album', 'library')")
        conn.commit()
    worker = RepairWorker(database=db)
    worker._config_manager = cfg
    worker.transfer_folder = str(transfer)

    def _preview(_db, _cm, album_id, transfer_dir=None):
        # the planner: each file of the album goes to <music library>/Artist/Album/,
        # read from the settings as they are NOW
        root = cfg.get('soulseek.transfer_path')
        tracks = []
        with db._get_connection() as conn:
            for tid, path in conn.execute(
                    "SELECT t.id, f.path FROM lib2_tracks t JOIN lib2_track_files f"
                    " ON f.track_id=t.id WHERE t.album_id=?", (album_id,)):
                new = os.path.join(root, 'Artist', 'Album', os.path.basename(path))
                tracks.append({'track_id': tid, 'matched': True, 'file_exists': True,
                               'unchanged': os.path.normpath(path) == os.path.normpath(new),
                               'collision': False, 'current_path_abs': path,
                               'new_path_abs': new})
        return {'tracks': tracks}
    monkeypatch.setattr(bridge, 'preview_album_reorganize', _preview)
    monkeypatch.setattr('core.reorganize_runner._libraries_for', lambda *_a: None)

    class Lib:
        pass
    out = Lib()
    out.db, out.worker, out.cfg = db, worker, cfg
    out.collection, out.transfer, out.secondary = collection, transfer, secondary
    return out


def _track(lib, tid, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'audio')
    with lib.db._get_connection() as conn:
        conn.execute("INSERT INTO lib2_tracks (id, album_id, title) VALUES (?, 1, 'T')", (tid,))
        conn.execute("INSERT INTO lib2_track_files (track_id, path, is_primary) VALUES (?, ?, 1)",
                     (tid, str(path)))
        conn.commit()


def _finding(lib, tid, src, dst, status='pending', action=None):
    details = {'from': str(src), 'to': str(dst), 'from_abs': str(src), 'to_abs': str(dst),
               'lib2_album_id': 1, 'lib2_track_id': tid}
    with lib.db._get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO repair_findings (job_id, finding_type, status, entity_type, entity_id,"
            " file_path, title, details_json, user_action)"
            " VALUES ('library_reorganize', 'path_mismatch', ?, 'track', ?, ?, 'x', ?, ?)",
            (status, f'lib2:{tid}', str(src), json.dumps(details), action))
        conn.commit()
        return cur.lastrowid, details


def _path_of(lib, tid):
    with lib.db._get_connection() as conn:
        return conn.execute("SELECT path FROM lib2_track_files WHERE track_id=?", (tid,)).fetchone()[0]


def test_the_reported_move_does_not_happen(lib):
    """the report: found with the music library at /collection, applied after
    it became /collection/Artists. the saved destination /collection/Artist/...
    is in no folder SoulSync files into today: nothing moves"""
    src = lib.transfer / 'Old' / 't.flac'
    _track(lib, 1, src)
    saved = lib.collection / 'Artist' / 'Album' / 't.flac'   # the old root's destination
    lib.cfg.values['library.music_paths'] = [str(lib.collection), str(lib.secondary)]
    fid, _ = _finding(lib, 1, src, saved)

    result = lib.worker.fix_finding(fid, fix_action='cross_library')

    assert result['success'] is False, result
    assert src.is_file() and not saved.exists()


def test_a_destination_saved_before_the_library_folder_changed_is_stale(lib):
    """inside a library folder but not where today's plan puts it: the music
    library folder moved from /collection/Artists to /collection after the
    scan, so the saved /collection/Artists/Artist/... is stale"""
    src = lib.transfer / 'Old' / 't.flac'
    _track(lib, 1, src)
    saved = lib.transfer / 'Artist' / 'Album' / 't.flac'
    fid, _ = _finding(lib, 1, src, saved)
    lib.cfg.values['soulseek.transfer_path'] = str(lib.collection)   # the root changed

    result = lib.worker.fix_finding(fid)

    assert result['success'] is False and result.get('stale'), result
    assert src.is_file() and not saved.exists()
    assert not (lib.collection / 'Artist').exists()
    with lib.db._get_connection() as conn:
        status, action = conn.execute("SELECT status, user_action FROM repair_findings"
                                      " WHERE id=?", (fid,)).fetchone()
    assert (status, action) == ('resolved', 'obsolete'), 'stale: the next scan raises it again'


def test_a_destination_today_agrees_with_moves(lib):
    """the control for the one above: the same fix, saved under today's settings"""
    src = lib.transfer / 'Old' / 't.flac'
    _track(lib, 1, src)
    dst = lib.transfer / 'Artist' / 'Album' / 't.flac'
    fid, _ = _finding(lib, 1, src, dst)

    result = lib.worker.fix_finding(fid)

    assert result['success'] is True, result
    assert dst.is_file() and not src.exists()


def test_a_file_in_another_library_waits_for_the_run_to_allow_it(lib):
    """the extra library's file is planned into the music library. without
    the run saying so it stays, and the finding says why"""
    src = lib.secondary / 'Album' / 't.flac'
    _track(lib, 1, src)
    dst = lib.transfer / 'Artist' / 'Album' / 't.flac'
    fid, _ = _finding(lib, 1, src, dst)

    held = lib.worker.fix_finding(fid)
    assert held['success'] is False and held['needs_you'] == 'cross_library', held
    assert held['skipped_by_design'] is True
    assert src.is_file() and not dst.exists()

    # a run that fixes by itself never moves one, even with the action
    unattended = lib.worker.fix_finding(fid, fix_action='cross_library', unattended=True)
    assert unattended['success'] is False and unattended['needs_you'] == 'cross_library'
    assert src.is_file()

    allowed = lib.worker.fix_finding(fid, fix_action='cross_library')
    assert allowed['success'] is True, allowed
    assert dst.is_file() and not src.exists()


def test_a_destination_outside_every_library_folder_is_refused(lib, tmp_path):
    src = lib.transfer / 'Old' / 't.flac'
    _track(lib, 1, src)
    dst = tmp_path / 'elsewhere' / 't.flac'
    fid, _ = _finding(lib, 1, src, dst)

    result = lib.worker.fix_finding(fid, fix_action='cross_library')

    assert result['success'] is False and result['needs_you'] == 'outside_library', result
    assert src.is_file() and not dst.exists()


def test_every_move_is_journaled_and_a_batch_undoes(lib):
    one = lib.transfer / 'Old' / '1.flac'
    two = lib.transfer / 'Old' / '2.flac'
    _track(lib, 1, one)
    _track(lib, 2, two)
    (lib.transfer / 'Old' / '1.lrc').write_text('lyrics')
    (lib.transfer / 'Old' / 'cover.jpg').write_bytes(b'cover')
    new_dir = lib.transfer / 'Artist' / 'Album'
    ids = [_finding(lib, 1, one, new_dir / '1.flac')[0], _finding(lib, 2, two, new_dir / '2.flac')[0]]

    summary = lib.worker.bulk_fix_findings(finding_ids=ids)
    assert summary['fixed'] == 2, summary
    assert (new_dir / '1.lrc').is_file() and (new_dir / 'cover.jpg').is_file()

    batches = path_moves.list_batches(lib.db)
    assert len(batches) == 1 and batches[0]['moves'] == 2, 'one run, one batch'
    with lib.db._get_connection() as conn:
        assert sorted(r[0] for r in conn.execute(
            "SELECT finding_id FROM repair_file_moves")) == sorted(ids)

    undone = path_moves.undo_batch(lib.db, batches[0]['batch_id'], config_manager=lib.cfg)

    assert undone['undone'] == 2, undone
    assert one.is_file() and two.is_file()
    assert (lib.transfer / 'Old' / '1.lrc').is_file(), 'the song takes its lyrics back'
    assert (lib.transfer / 'Old' / 'cover.jpg').is_file(), 'the folder art follows the last song'
    assert not new_dir.exists()
    assert _path_of(lib, 1) == str(one) and _path_of(lib, 2) == str(two)
    assert path_moves.list_batches(lib.db)[0]['undone'] == 2
    # a second undo has nothing left to do
    assert path_moves.undo_batch(lib.db, batches[0]['batch_id'], config_manager=lib.cfg)['total'] == 0


def test_undo_never_moves_over_a_file_back_in_the_old_place(lib):
    src = lib.transfer / 'Old' / 't.flac'
    _track(lib, 1, src)
    dst = lib.transfer / 'Artist' / 'Album' / 't.flac'
    fid, _ = _finding(lib, 1, src, dst)
    assert lib.worker.fix_finding(fid)['success'] is True
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(b'someone else')

    batch = path_moves.list_batches(lib.db)[0]['batch_id']
    undone = path_moves.undo_batch(lib.db, batch, config_manager=lib.cfg)

    assert undone['undone'] == 0 and dst.is_file() and src.read_bytes() == b'someone else'


def test_moves_an_older_run_made_out_of_a_library_can_be_moved_back(lib):
    """the reporter's run predates the journal: its fixed findings still say
    where each file came from and where it went"""
    came_from = lib.secondary / 'Album' / 't.flac'
    went_to = lib.collection / 'Artist' / 'Album' / 't.flac'
    lib.cfg.values['library.music_paths'] = [str(lib.collection), str(lib.secondary)]
    _track(lib, 1, went_to)
    (went_to.parent / 't.lrc').write_text('lyrics')
    fid, _ = _finding(lib, 1, came_from, went_to, status='resolved', action='moved_file')
    gone_from = lib.secondary / 'Album' / 'gone.flac'
    _finding(lib, 2, gone_from, lib.transfer / 'Artist' / 'Album' / 'gone.flac',
             status='resolved', action='moved_file')
    same = lib.transfer / 'Old' / 'same.flac'
    _finding(lib, 3, same, lib.transfer / 'Artist' / 'Album' / 'same.flac',
             status='resolved', action='moved_file')

    found = path_moves.past_moves(lib.db, lib.cfg)

    assert found['moves'] == 2, 'a move inside one library is not one of these'
    assert (found['restorable'], found['gone']) == (1, 1), found

    done = path_moves.restore_past_moves(lib.db, lib.cfg)

    assert done['restored'] == 1, done
    assert came_from.is_file() and not went_to.exists()
    assert (came_from.parent / 't.lrc').is_file()
    assert _path_of(lib, 1) == str(came_from)
    again = path_moves.past_moves(lib.db, lib.cfg)
    assert (again['moves'], again['restorable']) == (1, 0), 'journaled, not offered twice'
    # and the restore is a batch of its own, so it can be undone too
    restore = next(b for b in path_moves.list_batches(lib.db) if b['kind'] == 'restore')
    assert path_moves.undo_batch(lib.db, restore['batch_id'], config_manager=lib.cfg)['undone'] == 1
    assert went_to.is_file()


def test_a_move_back_only_goes_into_a_library_folder(lib, tmp_path):
    """the old place has to be in a library folder today"""
    came_from = tmp_path / 'unplugged' / 't.flac'
    went_to = lib.transfer / 'Artist' / 'Album' / 't.flac'
    _track(lib, 1, went_to)
    _finding(lib, 1, came_from, went_to, status='resolved', action='moved_file')

    found = path_moves.past_moves(lib.db, lib.cfg)
    assert (found['moves'], found['no_root'], found['restorable']) == (1, 1, 0), found
    assert path_moves.restore_past_moves(lib.db, lib.cfg)['restored'] == 0
    assert went_to.is_file() and not came_from.exists()
    roots = path_moves.library_roots(lib.cfg)
    assert path_moves.put_back(lib.db, str(came_from), str(went_to), track_id=1,
                               roots=roots)[0] is False
    assert went_to.is_file() and not came_from.exists()


def test_the_group_preview_counts_by_source_and_destination_folder(lib, tmp_path):
    for tid, src, dst in (
            (1, lib.transfer / 'Old' / '1.flac', lib.transfer / 'A' / '1.flac'),
            (2, lib.secondary / 'B' / '2.flac', lib.transfer / 'A' / '2.flac'),
            (3, lib.secondary / 'B' / '3.flac', lib.transfer / 'A' / '3.flac'),
            (4, lib.transfer / 'Old' / '4.flac', tmp_path / 'elsewhere' / '4.flac')):
        _finding(lib, tid, src, dst)

    scope = lib.worker.path_mismatch_scope()

    assert (scope['total'], scope['same'], scope['cross'], scope['outside']) == (4, 1, 2, 1)
    cross = next(g for g in scope['groups'] if g['kind'] == 'cross')
    assert cross['count'] == 2
    assert cross['from_root'] == str(lib.secondary) and cross['to_root'] == str(lib.transfer)
