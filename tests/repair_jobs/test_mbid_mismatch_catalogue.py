"""MBID Mismatch reads the catalogue and the stored snapshots, and asks
MusicBrainz about a recording id once (the answer is kept)."""

from __future__ import annotations

import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.schema import ensure_library_v2_schema
from core.repair_jobs import mbid_mismatch_detector as detector
from core.repair_jobs.base import JobContext
from tests.lib2_seed import RowDb

RELEASE = '99999999-8888-7777-6666-555555555555'
OTHER = '12121212-3434-5656-7878-909090909090'


def _db(tmp_path, *, release=RELEASE, ids=(RELEASE, RELEASE, OTHER), recording='r' * 36):
    db = RowDb(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'A')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title,musicbrainz_id) VALUES(1,1,'Alb',?)",
                     (release,))
        for n, held in enumerate(ids, 1):
            conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number,musicbrainz_id)"
                         " VALUES(?,1,?,?,?)", (n, f'Song {n}', n, recording if n == 1 else None))
            snapshot = {'title': f'Song {n}', 'source_ids': {'MUSICBRAINZ_RELEASE_ID': held} if held else {}}
            conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format,tags_json)"
                         " VALUES(?,?,?,'flac',?)", (n, n, f'/m/{n}.flac', json.dumps(snapshot)))
    return db


def _scan(db, lookups, answer=None):
    def get_recording(mbid, includes=None, raise_on_error=False):
        lookups.append(mbid)
        return answer
    findings = []
    context = JobContext(db=db, transfer_folder='/m', config_manager=None,
                         mb_client=SimpleNamespace(get_recording=get_recording),
                         create_finding=lambda **kw: findings.append(kw) or True)
    detector.MbidMismatchDetectorJob().scan(context)
    return findings


def test_a_recording_id_pointing_elsewhere_is_a_finding_and_asked_once(tmp_path):
    db = _db(tmp_path, ids=(None, None, None))
    lookups = []
    answer = {'title': 'Another Song', 'artist-credit': [{'artist': {'name': 'B'}}]}

    first = _scan(db, lookups, answer)
    second = _scan(db, lookups, answer)

    assert [f['finding_type'] for f in first] == ['mbid_mismatch']
    assert first[0]['details']['mb_title'] == 'Another Song'
    assert lookups == ['r' * 36]          # the second run read the stored answer
    assert [f['finding_type'] for f in second] == ['mbid_mismatch']


def test_a_matching_recording_id_is_quiet(tmp_path):
    db = _db(tmp_path, ids=(None, None, None))
    assert _scan(db, [], {'title': 'Song 1', 'artist-credit': []}) == []


@pytest.mark.parametrize('held, answered', [
    ('Enemy - From the series Arcane League of Legends', 'Enemy'),
    ('Enemy', 'Enemy - From the series Arcane League of Legends'),
    ('モ　ミ　ア　ゲ　ヲ　シ　ャ　カ　ア　ゲ　ヲ feat. ずんだもん', 'モ ミ ア ゲ ヲ シ ャ カ ア ゲ ヲ'),
    ('Go ft. Somebody With A Long Name', 'Go'),
    ('Go featuring Somebody With A Long Name', 'Go'),
    ('Go feat. Somebody - Radio Edit', 'Go'),
    ('夜に駆ける feat. Somebody With A Long Name', 'Yoru ni Kakeru feat. Somebody With A Long Name'),
    ('夜（Extended Special Version）', '夜'),
])
def test_a_title_written_longer_or_with_wide_spaces_is_quiet(tmp_path, held, answered):
    """#3032: right ids were findings, and the fix deletes the id"""
    db = _db(tmp_path, ids=(None, None, None))
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET title=? WHERE id=1", (held,))
    assert _scan(db, [], {'title': answered, 'artist-credit': []}) == []


@pytest.mark.parametrize('held, answered', [
    ('Enemy - From the series Arcane League of Legends', 'Bones'),
    ('Bones feat. JID', 'Enemy'),
    ('Suite - Prelude in the old style', 'Suite - Gigue'),
    ('Left', 'Swift'),
])
def test_another_song_is_still_a_finding(tmp_path, held, answered):
    db = _db(tmp_path, ids=(None, None, None))
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET title=? WHERE id=1", (held,))
    assert [f['finding_type'] for f in _scan(db, [], {'title': answered, 'artist-credit': []})] == ['mbid_mismatch']


def test_the_file_with_another_release_id_than_the_library_is_named(tmp_path):
    db = _db(tmp_path, recording=None)

    findings = _scan(db, [])

    assert [(f['finding_type'], f['entity_id']) for f in findings] == [('album_mbid_mismatch', 'lib2:3')]
    assert findings[0]['details']['wrong_mbid'] == OTHER
    assert findings[0]['details']['library_mbid'] == RELEASE


def test_an_album_the_library_has_no_release_for_is_left_alone(tmp_path):
    """the majority of the files is not the truth; matching it is enrichment's"""
    db = _db(tmp_path, release=None, recording=None)
    assert _scan(db, []) == []


def test_files_that_agree_split_nothing(tmp_path):
    db = _db(tmp_path, ids=(OTHER, OTHER, OTHER), recording=None)
    assert _scan(db, []) == []
