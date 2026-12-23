"""#1289: an AcoustID retag rewrote album artist to the track artist.

the writer puts `artist_name` into album artist, and the retag passed the
AcoustID artist there. the retagged track stays on its album, so a compilation
track ("Various Artists") split off into its own album on the next scan.
"""

from __future__ import annotations

import struct


def _make_flac(path):
    from mutagen.flac import FLAC
    streaminfo = bytearray(34)
    streaminfo[0:2] = struct.pack('>H', 4096)
    streaminfo[2:4] = struct.pack('>H', 4096)
    streaminfo[10] = 0x0A
    streaminfo[12] = 0x70
    path.write_bytes(b'fLaC' + bytes([0x80, 0x00, 0x00, 0x22]) + bytes(streaminfo))
    audio = FLAC(str(path))
    audio['title'] = ['Wrong Title']
    audio['artist'] = ['Wrong Artist']
    audio['albumartist'] = ['Various Artists']
    audio['album'] = ['Trail Songs']
    audio.save()


def test_retag_keeps_the_album_artist(tmp_path):
    from mutagen.flac import FLAC
    from database.music_database import MusicDatabase
    from core.repair_worker import RepairWorker

    db = MusicDatabase(str(tmp_path / 'm.db'))
    f = tmp_path / 'music' / 'Various Artists' / 'Trail Songs' / '04 - wrong.flac'
    f.parent.mkdir(parents=True)
    _make_flac(f)
    from tests.lib2_seed import track
    with db._get_connection() as conn:
        tid = track(conn, 'Various Artists', 'Trail Songs', 'Wrong Title',
                    path=str(f), track_number=4, duration=100)
        conn.commit()

    worker = RepairWorker(db)
    res = worker._fix_acoustid_mismatch(
        'track', f'lib2:{tid}', str(f),
        {'_fix_action': 'retag', 'acoustid_title': 'Such Great Heights', 'acoustid_artist': 'Iron & Wine'})

    assert res['success'] is True
    tags = FLAC(str(f))
    assert tags['title'] == ['Such Great Heights']
    assert tags['artist'] == ['Iron & Wine']
    assert tags['albumartist'] == ['Various Artists']
    assert tags['album'] == ['Trail Songs']


# #2609 #2610 #2611: a fingerprint also matches a sample or a shared beat. a
# Fix All that retagged by default wrote those guesses into the files and
# filed them under the credit as a new artist with one single.

def _seeded(tmp_path, artist='ARTBAT', album='Walking', title='Walking'):
    from database.music_database import MusicDatabase
    from tests.lib2_seed import track
    db = MusicDatabase(str(tmp_path / 'm.db'))
    f = tmp_path / 'music' / artist / album / '02 - wrong.flac'
    f.parent.mkdir(parents=True)
    _make_flac(f)
    with db._get_connection() as conn:
        tid = track(conn, artist, album, title, path=str(f), track_number=2, duration=100)
        conn.commit()
    return db, f, tid


def test_no_picked_action_changes_nothing(tmp_path):
    from mutagen.flac import FLAC
    from core.repair_worker import RepairWorker

    db, f, tid = _seeded(tmp_path)
    res = RepairWorker(db)._fix_acoustid_mismatch(
        'track', f'lib2:{tid}', str(f),
        {'acoustid_title': 'Walking on Thin Ice', 'acoustid_artist': 'Yoko Ono'})

    assert res['success'] is False and res['skipped_by_design'] is True
    assert FLAC(str(f))['title'] == ['Wrong Title']
    with db._get_connection() as conn:
        assert conn.execute("SELECT track_id FROM lib2_track_files WHERE path=?",
                            (str(f),)).fetchone()[0] == tid
        assert conn.execute("SELECT COUNT(*) FROM lib2_artists WHERE name='Yoko Ono'").fetchone()[0] == 0


def test_a_collaboration_files_under_the_artist_the_library_knows(tmp_path):
    from core.repair_worker import RepairWorker
    from tests.lib2_seed import track

    db, f, tid = _seeded(tmp_path)
    with db._get_connection() as conn:
        track(conn, '€URO TRA$H', 'Other Album', 'Other Song',
              path=str(tmp_path / 'x.flac'), track_number=1, duration=100)
        conn.commit()
    res = RepairWorker(db)._fix_acoustid_mismatch(
        'track', f'lib2:{tid}', str(f),
        {'_fix_action': 'retag', 'acoustid_title': 'House Music',
         'acoustid_artist': '€URO TRA$H & Almanac'})

    assert res['success'] is True
    with db._get_connection() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM lib2_artists")}
        assert '€URO TRA$H & Almanac' not in names
        row = conn.execute(
            "SELECT ar.name, t.track_artist FROM lib2_track_files f JOIN lib2_tracks t ON t.id=f.track_id"
            " JOIN lib2_albums al ON al.id=t.album_id JOIN lib2_artists ar ON ar.id=al.primary_artist_id"
            " WHERE f.path=?", (str(f),)).fetchone()
    # the file stays on its album (#2890); the track carries the whole credit
    assert row[0] == 'ARTBAT'
    assert row[1] == '€URO TRA$H & Almanac'


def test_lead_artist_keeps_a_band_with_an_ampersand(tmp_path):
    from core.repair_worker import _acoustid_lead_artist

    db, _f, _tid = _seeded(tmp_path)
    with db._get_connection() as conn:
        # nothing known: the whole credit, never half a band name
        assert _acoustid_lead_artist(conn, 'Iron & Wine', ['Iron', 'Wine']) == 'Iron & Wine'
        assert _acoustid_lead_artist(conn, 'Yoko Ono', ['Yoko Ono']) == 'Yoko Ono'
        # the library has ARTBAT: a credit naming it files there
        assert _acoustid_lead_artist(conn, 'ARTBAT & Third Son', ['ARTBAT', 'Third Son']) == 'ARTBAT'


# #2890: Retag filed the song under a new "single" named after it, which had no
# cover, gathered unrelated tracklists, and Path Mismatch then moved the file
# out of its album folder.

def test_retag_keeps_the_file_on_its_album_2890(tmp_path):
    from core.repair_worker import RepairWorker
    from tests.lib2_seed import track

    db, f, tid = _seeded(tmp_path, artist='Emile Mosseri', album='Minari', title='Intro')
    with db._get_connection() as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (tid,)).fetchone()[0]
        listed = track(conn, 'Emile Mosseri', 'Minari', 'Jacob and the Stone', track_number=3)
        conn.commit()
        albums_before = conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0]

    res = RepairWorker(db)._fix_acoustid_mismatch(
        'track', f'lib2:{tid}', str(f),
        {'_fix_action': 'retag', 'acoustid_title': 'Jacob and the Stone',
         'acoustid_artist': 'Emile Mosseri'})
    assert res['success'] is True, res
    with db._get_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0] == albums_before
        now = conn.execute("SELECT track_id FROM lib2_track_files WHERE path=?", (str(f),)).fetchone()[0]
        assert now == listed == res['library_v2_rehomed_track_id']
        assert conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (now,)).fetchone()[0] == album


def test_retag_of_a_song_its_album_doesnt_list_joins_that_album_2890(tmp_path):
    from core.repair_worker import RepairWorker

    db, f, tid = _seeded(tmp_path, artist='Nas', album='Illmatic', title='Illmatic')
    with db._get_connection() as conn:
        album = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (tid,)).fetchone()[0]
    res = RepairWorker(db)._fix_acoustid_mismatch(
        'track', f'lib2:{tid}', str(f),
        {'_fix_action': 'retag', 'acoustid_title': 'The World Is Yours', 'acoustid_artist': 'Nas'})
    assert res['success'] is True, res
    with db._get_connection() as conn:
        row = conn.execute("SELECT album_id, title FROM lib2_tracks WHERE id=?",
                           (res['library_v2_rehomed_track_id'],)).fetchone()
        assert tuple(row) == (album, 'The World Is Yours')
        assert conn.execute("SELECT COUNT(*) FROM lib2_albums WHERE title='The World Is Yours'").fetchone()[0] == 0
