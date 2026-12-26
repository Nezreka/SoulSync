"""#3030 (PfannkuchenWolf): "Delete file" on a review entry whose file was
replaced deleted the replacement.

an upgrade retires the old m4a and leaves its review entry behind. the entry's
file was looked up with the title fallback, which finds the new flac, and the
delete removed that file and its library row. the orphan cleanup used the same
lookup, so it never saw the entry as dead.
"""

from __future__ import annotations

import os

import pytest
from flask import Flask

import api.verification as ver
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_library_track


@pytest.fixture()
def db(tmp_path, monkeypatch):
    d = MusicDatabase(str(tmp_path / 'lib.db'))
    monkeypatch.setattr(ver, 'get_database', lambda: d)
    monkeypatch.setattr(ver, 'get_current_profile_id', lambda: 1)
    monkeypatch.setattr(ver, '_resolve_library_file_path',
                        lambda p: p if p and os.path.exists(p) else None)
    return d


@pytest.fixture()
def replaced(db, tmp_path):
    """a review entry for an m4a that is gone, and the flac that replaced it."""
    folder = tmp_path / 'KuroUsa' / 'Senbonzakura'
    folder.mkdir(parents=True)
    flac = folder / '01 - Senbonzakura.flac'
    flac.write_bytes(b'x')
    with db._get_connection() as conn:
        seed_library_track(conn, artist='KuroUsa', album='Senbonzakura', title='Senbonzakura',
                           track_number=1, duration=200000, file_path=str(flac))
        conn.commit()
    history_id = db.add_library_history_entry(
        event_type='download', title='Senbonzakura', artist_name='KuroUsa',
        file_path=str(folder / '01 - Senbonzakura.m4a'), verification_status='unverified')
    return history_id, flac


def _call(view, *args):
    with Flask(__name__).app_context():
        return view.__wrapped__(*args).get_json()


def _active_files(db):
    with db._get_connection() as conn:
        return [r[0] for r in conn.execute(
            "SELECT path FROM lib2_track_files WHERE COALESCE(file_state, 'active') = 'active'")]


def test_playing_the_entry_still_finds_the_replacement(replaced):
    history_id, flac = replaced
    assert ver._resolve_history_audio_path(ver._get_library_history_row(history_id)) == str(flac)


def test_delete_leaves_the_replacement_and_retires_the_entry(db, replaced):
    history_id, flac = replaced
    out = _call(ver.delete_verification_item, history_id)
    assert out['success'] is True and out['file_deleted'] is False
    assert flac.exists()
    assert _active_files(db) == [str(flac)]
    assert ver._get_library_history_row(history_id) is None


def test_clean_orphans_removes_the_replaced_files_entry(db, replaced):
    history_id, flac = replaced
    out = _call(ver.clean_orphan_verification_items)
    assert out == {'success': True, 'removed': 1, 'checked': 1}
    assert flac.exists()
    assert ver._get_library_history_row(history_id) is None
