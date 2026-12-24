"""#2292: a re-tag finding that only writes source ids, an ISRC or a BPM.

the verifier judged every changed row by the validator's check list, and
that list only knows the core fields. a row for ISRC or SPOTIFY_ARTIST_ID
had no check, read as unverified, and the finding stayed pending however
many times it was applied.
"""

import json
import shutil
from pathlib import Path

import pytest

from core.library2.validation import finding_verified

ALL_GOOD = {'title': 'correct', 'artist': 'correct', 'album': 'correct', 'cover': 'not_required'}


def _verify(diff, tags, checks=None):
    snapshot = dict(tags)
    snapshot['_validation'] = {'checks': checks or ALL_GOOD}
    finding = {'finding_type': 'library_retag',
               'details': {'diff': diff, 'validation': {'checks': checks or ALL_GOOD}}}
    return finding_verified(None, finding, [{'tags_json': json.dumps(snapshot)}])


def _row(key, wanted):
    return {'field': key, 'file_key': key, 'file_value': '', 'db_value': wanted, 'changed': True}


def test_a_source_id_now_in_the_file_closes_the_finding():
    diff = [_row('SPOTIFY_ARTIST_ID', '4gzpq5DPGxSnKTe4SA8HAU'), _row('isrc', 'GBAYE0000351')]
    tags = {'isrc': 'GBAYE0000351', 'source_ids': {'SPOTIFY_ARTIST_ID': '4gzpq5DPGxSnKTe4SA8HAU'}}
    assert _verify(diff, tags) is not False


def test_a_source_id_still_missing_keeps_it_open():
    diff = [_row('SPOTIFY_ARTIST_ID', '4gzpq5DPGxSnKTe4SA8HAU')]
    assert _verify(diff, {'source_ids': {}}) is False
    assert _verify(diff, {'source_ids': {'SPOTIFY_ARTIST_ID': 'someone-else'}}) is False


def test_a_bpm_is_compared_as_a_number():
    assert _verify([_row('bpm', '120')], {'bpm': 120.0}) is not False
    assert _verify([_row('bpm', '120')], {'bpm': 98}) is False


def test_a_core_field_is_still_judged_by_its_check():
    checks = dict(ALL_GOOD, title='mismatch')
    assert _verify([_row('title', 'Yellow')], {'title': 'Yellow'}, checks) is False


# ── #2381: the stored snapshot has to carry what the verifier reads ──

def test_the_stored_snapshot_keeps_isrc_bpm_and_source_ids():
    """the tests above build the snapshot by hand; the real one comes from
    normalized_tag_snapshot, which dropped all three, so nothing closed"""
    from core.library2.tag_cache import normalized_tag_snapshot
    read = {'title': 'The Descent', 'isrc': 'GBLV62116229', 'bpm': 100.0,
            'source_ids': {'ITUNES_TRACK_ID': '6770628585', 'DEEZER_TRACK_ID': '2356151485', 'EMPTY': ''}}
    snap = normalized_tag_snapshot(read)
    assert snap['isrc'] == 'GBLV62116229' and snap['bpm'] == 100.0
    assert snap['source_ids'] == {'ITUNES_TRACK_ID': '6770628585', 'DEEZER_TRACK_ID': '2356151485'}
    diff = [_row('ITUNES_TRACK_ID', '6770628585'), _row('DEEZER_TRACK_ID', '2356151485'),
            _row('bpm', '100.0'), _row('isrc', 'GBLV62116229')]
    assert _verify(diff, snap) is not False


def test_a_file_without_them_gets_no_empty_keys():
    from core.library2.tag_cache import normalized_tag_snapshot
    snap = normalized_tag_snapshot({'title': 'x', 'isrc': '', 'bpm': None, 'style': None, 'mood': '', 'source_ids': {}})
    assert not {'isrc', 'bpm', 'style', 'mood', 'copyright'} & set(snap)
    # {} says the file was read and has none, so a healer doesn't open it again
    assert snap['source_ids'] == {}


# ── #2935: style, mood and copyright weren't in it either: 229 of one library's
# 337 findings came back on every Fix All ──

#: what the library holds for the song, a value for everything a re-tag writes
LIBRARY = {
    'title': 'Yellow', 'artist_name': 'Coldplay', 'track_artist': 'Coldplay', 'album_title': 'Parachutes',
    'year': 2000, 'release_date': '2000-07-10', 'genres': ['Rock'], 'track_number': 5, 'track_count': 10,
    'disc_number': 1, 'total_discs': 2, 'bpm': 173, 'style': 'Britpop', 'mood': 'Warm',
    'copyright': '2000 Parlophone Records', 'isrc': 'GBAYE0000351', 'lyrics': 'look at the stars',
    'original_date': '2000-06-26', 'known_source_ids': {'spotify': {'track': '3AJwUDP919kvQ9QcozQPxg'}},
}


def test_the_library_above_has_everything_a_retag_writes():
    from core.library2.retag import _POLICY_DATA_KEYS
    # the list of artists goes with the artist (tests/library2/test_retag_artists_list.py)
    assert set(_POLICY_DATA_KEYS.values()) - {'artists_list'} <= set(LIBRARY)


@pytest.mark.parametrize('kind', ['flac', 'mp3', 'm4a', 'ogg', 'opus'])
def test_a_written_file_closes_its_finding(kind, tmp_path):
    """the whole way: what a re-tag of an empty file shows, written, read back
    and stored. every row it showed has to be confirmed by what was stored"""
    from core.library2.tag_cache import normalized_tag_snapshot
    from core.tag_writer import build_tag_diff, read_file_tags, write_tags_to_file
    path = tmp_path / f'song.{kind}'
    shutil.copy(Path(__file__).parent.parent / 'fixtures' / 'audio' / f'silence.{kind}', path)
    diff = build_tag_diff(read_file_tags(str(path)), LIBRARY)
    shown = {row['file_key'] for row in diff if row['changed']}
    assert {'style', 'mood', 'copyright', 'isrc', 'bpm', 'lyrics', 'SPOTIFY_TRACK_ID', 'title'} <= shown

    assert write_tags_to_file(str(path), LIBRARY)['success']
    stored = normalized_tag_snapshot(read_file_tags(str(path)))
    assert _verify(diff, stored, {'title': 'correct'} | {
        key: 'correct' for key in ('artist', 'album', 'albumartist', 'year', 'genre', 'track_number', 'disc_number',
                                   'total_tracks', 'total_discs')}) is not False
    # and a row the file doesn't hold keeps it open
    for key in ('style', 'mood', 'copyright'):
        assert _verify([_row(key, LIBRARY[key])], {**stored, key: 'something else'}) is False
