"""Re-tag's write and Library Reorganize's move never touch one file at once.

A healer hands a file to both (the tags, then the name). They run in other
threads (the repair worker, the reorganize queue), and an atomic save that
landed after the move put the file back at its old path, beside the moved
one. Both take the same per-file lock now, and a write that finds its file
gone fails instead of recreating it.
"""

from __future__ import annotations

import threading
import time

from core.library_reorganize import _rename_track_in_place
from core.metadata.common import get_file_lock


def test_a_move_waits_for_the_tag_write_holding_the_file(tmp_path):
    src, dst = tmp_path / 'a' / '01.flac', tmp_path / 'b' / '01.flac'
    src.parent.mkdir()
    src.write_bytes(b'audio')
    done = []
    lock = get_file_lock(str(src))
    lock.acquire()
    mover = threading.Thread(target=lambda: done.append(_rename_track_in_place(str(src), str(dst))))
    mover.start()
    time.sleep(0.2)
    assert src.exists() and not dst.exists()   # still writing: the move waits
    lock.release()
    mover.join(5)
    assert done == [(True, None)] and dst.exists() and not src.exists()


def test_two_spellings_of_one_file_share_the_lock(tmp_path):
    (tmp_path / 'x').mkdir()
    path = tmp_path / 'x' / '01.flac'
    assert get_file_lock(str(path)) is get_file_lock(str(tmp_path / 'x' / '..' / 'x' / '01.flac'))


def test_the_lock_is_reentrant_for_a_writer_that_calls_another():
    """Fill empty tags holds it and has Re-tag's writer write"""
    lock = get_file_lock('/music/a.flac')
    with lock:
        assert lock.acquire(blocking=False)
        lock.release()


def _one_file_with_an_old_album_name(tmp_path, monkeypatch):
    from contextlib import closing
    from types import SimpleNamespace

    from mutagen.flac import FLAC

    from core.library2.schema import ensure_library_v2_schema
    from tests.lib2_seed import RowDb

    config = SimpleNamespace(get=lambda key, default=None: default)
    monkeypatch.setattr('core.metadata.common.get_config_manager', lambda: config)
    path = tmp_path / '01.flac'
    path.write_bytes(b'fLaC\x80\x00\x00\x22\x00\x10\x00\x10' + b'\x00' * 6
                     + b'\x0a\xc4\x42\xf0' + b'\x00' * 20)
    audio = FLAC(path)
    audio['album'] = ['Old']
    audio.save()
    db = RowDb(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'A')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title) VALUES(1,1,'New')")
        conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number) VALUES(1,1,'T',1)")
        conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format) VALUES(1,1,?,'flac')", (str(path),))
    return db, path


def test_navidrome_finds_a_file_that_just_moved_before_its_tags_change(tmp_path, monkeypatch):
    """#2978: asked before the write, and not while the file's lock is held: a move
    or a second writer must not wait minutes for a scan"""
    from mutagen.flac import FLAC

    from core.library import server_look
    from core.library2.retag import write_approved
    db, path = _one_file_with_an_old_album_name(tmp_path, monkeypatch)
    asked = []

    def before_tags(paths, **_how):
        free = []

        def somebody_else():
            lock = get_file_lock(str(path))
            free.append(lock.acquire(blocking=False))
            if free[0]:
                lock.release()
        other = threading.Thread(target=somebody_else)
        other.start()
        other.join(5)
        asked.append(([str(p) for p in paths], FLAC(path)['album'], free))

    monkeypatch.setattr(server_look, 'before_tags', before_tags)
    stats = write_approved(db, [1], ['album'])
    assert stats['written'] == 1, stats
    assert asked == [([str(path)], ['Old'], [True])]
    assert FLAC(path)['album'] == ['New']


def test_a_write_after_the_move_fails_and_recreates_nothing(tmp_path, monkeypatch):
    from mutagen.flac import FLAC

    from core.library2.retag import write_approved

    db, path = _one_file_with_an_old_album_name(tmp_path, monkeypatch)
    moved = tmp_path / 'moved.flac'

    class MovedWhileWaiting:
        """the reorganize queue held the file and moved it; the write gets
        the lock afterwards"""
        def __enter__(self):
            if path.exists():
                path.rename(moved)

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr('core.metadata.common.get_file_lock', lambda _p: MovedWhileWaiting())
    stats = write_approved(db, [1], ['album'])

    assert stats['failed'] == 1 and 'moved' in stats['errors'][0]['error']
    assert not path.exists() and FLAC(moved)['album'] == ['Old']
