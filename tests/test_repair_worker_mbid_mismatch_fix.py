"""MBID Mismatch's fixes: the catalogue first, the files follow through Re-tag.

A wrong recording id is cleared in the catalogue (``lib2_tracks.musicbrainz_id``)
while it still holds that SAME value -- the export MBID waterfall reads it there
-- and Re-tag's writer then takes it out of the files. A file of an album that
carries another release id gets the library's, through the same writer. The
job has no tag codec of its own any more.
"""
from contextlib import closing
from types import SimpleNamespace

import pytest
from mutagen.flac import FLAC

from core.library2.schema import ensure_library_v2_schema
from core.repair_worker import RepairWorker
from database.music_database import MusicDatabase
from tests.lib2_seed import RowDb

BAD_MBID = "11111111-2222-3333-4444-555555555555"
OTHER_MBID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
# A letter-bearing MBID so upper/lower actually differ — BAD_MBID above is all digits.
MIXED_CASE_MBID = "aaaa1111-bbbb-2222-cccc-3333dddd4444"
RELEASE = "99999999-8888-7777-6666-555555555555"
OTHER_RELEASE = "12121212-3434-5656-7878-909090909090"


def _flac(path, **tags):
    path.write_bytes(b'fLaC\x80\x00\x00\x22\x00\x10\x00\x10' + b'\x00' * 6
                     + b'\x0a\xc4\x42\xf0' + b'\x00' * 20)
    audio = FLAC(path)
    for key, value in {'title': 'Right Song', 'artist': 'A', 'album': 'Alb', **tags}.items():
        audio[key] = [value]
    audio.save()


@pytest.fixture
def library(tmp_path, monkeypatch):
    config = SimpleNamespace(get=lambda key, default=None: {
        'metadata_enhancement.embed_album_art': False}.get(key, default))
    monkeypatch.setattr('core.metadata.common.get_config_manager', lambda: config)
    monkeypatch.setattr('core.metadata.source.get_config_manager', lambda: config, raising=False)
    path = tmp_path / 'song.flac'
    _flac(path, musicbrainz_trackid=BAD_MBID, musicbrainz_albumid=OTHER_RELEASE)
    db = RowDb(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'A')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title,musicbrainz_id) VALUES(1,1,'Alb',?)",
                     (RELEASE,))
        conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number,musicbrainz_id)"
                     " VALUES(10,1,'Right Song',1,?)", (BAD_MBID,))
        conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format) VALUES(1,10,?,'flac')",
                     (str(path),))
    db.clear_track_recording_mbid_if_matches = (
        lambda track_id, mbid: MusicDatabase.clear_track_recording_mbid_if_matches(db, track_id, mbid))
    worker = RepairWorker.__new__(RepairWorker)   # no __init__: no threads, no live services
    worker.db, worker._config_manager, worker.transfer_folder = db, config, str(tmp_path)
    return SimpleNamespace(db=db, path=path, worker=worker)


def _catalogue_mbid(db):
    with closing(db._get_connection()) as conn:
        return conn.execute('SELECT musicbrainz_id FROM lib2_tracks WHERE id=10').fetchone()[0]


def test_a_wrong_recording_id_leaves_the_library_and_then_the_file(library):
    details = {'mbid': BAD_MBID, 'mb_title': 'Wrong Song', 'title': 'Right Song'}

    res = library.worker._fix_mbid_mismatch('track', 'lib2:10', str(library.path), details)

    assert res['success'] is True, res
    assert _catalogue_mbid(library.db) is None
    audio = FLAC(library.path)
    assert 'musicbrainz_trackid' not in audio
    assert audio['title'] == ['Right Song'] and audio['musicbrainz_albumid'] == [OTHER_RELEASE]


def test_an_id_corrected_meanwhile_is_kept_and_reaches_the_file(library):
    """the library holds another id now: it stays, and the file gets it"""
    with closing(library.db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET musicbrainz_id=? WHERE id=10', (OTHER_MBID,))
    details = {'mbid': BAD_MBID, 'mb_title': 'Wrong Song', 'title': 'Right Song'}

    res = library.worker._fix_mbid_mismatch('track', 'lib2:10', str(library.path), details)

    assert res['success'] is True and res['cleared'] is False
    assert _catalogue_mbid(library.db) == OTHER_MBID
    assert FLAC(library.path)['musicbrainz_trackid'] == [OTHER_MBID]


def test_a_failed_write_is_the_fixs_failure_and_the_library_stays_cleared(library, monkeypatch):
    monkeypatch.setattr('core.metadata.common.save_audio_file', lambda *_a: False)

    res = library.worker._fix_mbid_mismatch(
        'track', 'lib2:10', str(library.path), {'mbid': BAD_MBID, 'title': 'Right Song'})

    assert res['success'] is False and res['retryable']
    assert _catalogue_mbid(library.db) is None
    assert FLAC(library.path)['musicbrainz_trackid'] == [BAD_MBID]


def test_a_hand_tagged_file_keeps_its_tags(library, monkeypatch):
    monkeypatch.setattr('core.repair_jobs.base.hand_tagged_path_keys', lambda _db: {'x'})
    monkeypatch.setattr('core.repair_jobs.base.is_hand_tagged_path', lambda _p, _k: True)

    res = library.worker._fix_mbid_mismatch(
        'track', 'lib2:10', str(library.path), {'mbid': BAD_MBID, 'title': 'Right Song'})

    assert res['success'] is True and 'hand-tagged' in res['message']
    assert FLAC(library.path)['musicbrainz_trackid'] == [BAD_MBID]


def test_an_album_file_gets_the_librarys_release_id(library):
    res = library.worker._fix_album_mbid_mismatch(
        'track', 'lib2:10', str(library.path), {'title': 'Right Song', 'library_mbid': RELEASE})

    assert res['success'] is True, res
    audio = FLAC(library.path)
    assert audio['musicbrainz_albumid'] == [RELEASE]
    assert audio['musicbrainz_trackid'] == [BAD_MBID]   # only the release id is written


# ── clear_track_recording_mbid_if_matches must compare case-insensitively: import
# lowercases the MBID before storing it, but a finding's mbid keeps the tag's case ──

def _seed_track(db, track_id, mbid):
    from tests.support.catalogue_seed import seed_album, seed_artist
    with db._get_connection() as conn:
        artist_id = seed_artist(conn, server_id=f"a{track_id}", name="A", server_source="test")
        album_id = seed_album(conn, server_id=f"al{track_id}", title="Alb",
                              artist_id=artist_id, server_source="test")
        conn.execute(
            "INSERT INTO lib2_tracks (id, album_id, title, musicbrainz_id, server_source)"
            " VALUES (?, ?, 'T', ?, 'test')", (track_id, album_id, mbid))
        conn.commit()


def _mbid(db, track_id):
    with db._get_connection() as conn:
        return conn.execute("SELECT musicbrainz_id FROM lib2_tracks WHERE id=?",
                            (track_id,)).fetchone()[0]


def test_clear_track_recording_mbid_is_case_insensitive(tmp_path):
    """DB holds the lowercased MBID (as import writes it); the finding's mbid is
    uppercase (as the file tag itself was) -> must still match and clear."""
    db = MusicDatabase(str(tmp_path / "music.db"))
    _seed_track(db, 30, MIXED_CASE_MBID.lower())

    cleared = db.clear_track_recording_mbid_if_matches(30, MIXED_CASE_MBID.upper())

    assert cleared is True
    assert _mbid(db, 30) is None


def test_clear_track_recording_mbid_case_insensitive_still_guards_different_value(tmp_path):
    """Case-insensitivity must not turn into "clear whatever's there" — a genuinely
    different MBID (not just different case) is still left alone."""
    db = MusicDatabase(str(tmp_path / "music.db"))
    _seed_track(db, 31, OTHER_MBID)

    cleared = db.clear_track_recording_mbid_if_matches(31, MIXED_CASE_MBID.upper())

    assert cleared is False
    assert _mbid(db, 31) == OTHER_MBID
