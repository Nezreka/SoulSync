"""Unit tests for AlbumReleaseYearRepairJob.

Covers:
- Registration and category metadata
- Year extraction
- MusicBrainz canonical year resolution waterfall (the fetcher)
- The healer: the answer stored and reused, the catalogue healed (original
  release date, the album's year as a reasoned edit, the songs of a
  compilation), the files following through Re-tag and Reorganize
"""

from __future__ import annotations

import os
import struct
from unittest.mock import MagicMock

from core.repair_jobs import get_all_jobs
from core.repair_jobs.album_release_year_repair import (
    AlbumReleaseYearRepairJob,
    extract_year,
    resolve_canonical_album_year,
)
from core.repair_jobs.base import JobContext
from core.repair_worker import FINDING_TYPE_META, JOB_CATEGORIES, RepairWorker
from database.music_database import MusicDatabase
from tests import lib2_seed


def _make_flac(path, tags=None):
    """Create a minimal valid FLAC file with metadata tags."""
    from mutagen.flac import FLAC

    path.parent.mkdir(parents=True, exist_ok=True)
    si = bytearray(34)
    si[0:2] = struct.pack(">H", 4096)
    si[2:4] = struct.pack(">H", 4096)
    si[10] = 0x0A
    si[12] = 0x70
    block_header = bytes([0x80, 0x00, 0x00, 0x22])
    path.write_bytes(b"fLaC" + block_header + bytes(si) + bytes(range(256)) * 8)
    audio = FLAC(str(path))
    for k, v in (tags or {}).items():
        audio[k] = v if isinstance(v, list) else [v]
    audio.save()


class _MockConfig:
    def __init__(self, settings=None):
        self._settings = settings or {}

    def get(self, key, default=None):
        return self._settings.get(key, default)


def test_job_registration():
    all_jobs = get_all_jobs()
    assert 'album_release_year_repair' in all_jobs
    job_cls = all_jobs['album_release_year_repair']
    assert job_cls.job_id == 'album_release_year_repair'
    assert job_cls.display_name == 'Album Release Year Alignment'
    assert job_cls.writes_library_files is True


def test_metadata_and_category_registered():
    assert 'album_release_year_mismatch' in FINDING_TYPE_META
    meta = FINDING_TYPE_META['album_release_year_mismatch']
    assert meta['label'] == 'Album Release Year Mismatch'
    assert meta['verb'] == 'Fix Release Year'

    assert 'album_release_year_repair' in JOB_CATEGORIES
    assert JOB_CATEGORIES['album_release_year_repair'] == 'Tags & metadata'


def test_extract_year():
    assert extract_year("1978") == "1978"
    assert extract_year("1978-11-10") == "1978"
    assert extract_year("2011/09/20") == "2011"
    assert extract_year(2023) == "2023"
    assert extract_year("No year here") is None
    assert extract_year(None) is None


def test_resolve_canonical_album_year_waterfall():
    mb_client = MagicMock()

    # Case 1: Stored release ID
    mb_client.get_release.return_value = {
        'id': 'rel-123',
        'title': 'Jazz',
        'date': '2011-09-20',
        'release-group': {
            'id': 'rg-456',
            'first-release-date': '1978-11-10',
        },
    }

    res = resolve_canonical_album_year(
        mb_client=mb_client,
        album_title='Jazz',
        artist_name='Queen',
        musicbrainz_release_id='rel-123',
    )
    assert res is not None
    year, date_str, rel_id, rg_id = res
    assert year == "1978"
    assert date_str == "1978-11-10"
    assert rel_id == "rel-123"
    assert rg_id == "rg-456"

    # Case 2: Barcode search
    mb_client.reset_mock()
    mb_client.search_release_by_barcode.return_value = [{
        'id': 'rel-bar-1',
        'title': 'Jazz',
        'date': '2011',
        'release-group': {
            'id': 'rg-bar-1',
            'first-release-date': '1978-11-10',
        },
    }]

    res_bar = resolve_canonical_album_year(
        mb_client=mb_client,
        album_title='Jazz',
        artist_name='Queen',
        barcode='0077774621021',
    )
    assert res_bar is not None
    assert res_bar[0] == "1978"

    # Case 3: Title + Artist search fallback
    mb_client.reset_mock()
    mb_client.search_release.return_value = [{
        'id': 'rel-search-1',
        'title': 'Jazz',
        'release-group': {
            'id': 'rg-search-1',
            'first-release-date': '1978',
        },
    }]

    res_search = resolve_canonical_album_year(
        mb_client=mb_client,
        album_title='Jazz',
        artist_name='Queen',
    )
    assert res_search is not None
    assert res_search[0] == "1978"




def _jazz(tmp_path, *, year=2011, date_tag='2011', settings=None):
    db = MusicDatabase(str(tmp_path / "test.db"))
    f1 = tmp_path / "Queen" / f"Jazz ({year})" / "01.flac"
    _make_flac(f1, {'DATE': date_tag, 'ALBUM': 'Jazz', 'ARTIST': 'Queen', 'TITLE': 'Mustapha'})
    with db._get_connection() as conn:
        album_id = lib2_seed.album(conn, 'Queen', 'Jazz', year=year)
        lib2_seed.file_track(conn, 1, album_id, 'Mustapha', str(f1))
        conn.commit()
    mb_client = MagicMock()
    mb_client.search_release.return_value = [{
        'id': 'rel-123', 'title': 'Jazz',
        'release-group': {'id': 'rg-123', 'first-release-date': '1978-11-10'},
    }]
    findings = []
    ctx = JobContext(
        db=db, transfer_folder=str(tmp_path),
        config_manager=_MockConfig({'repair.jobs.album_release_year_repair.settings':
                                    {'dry_run': True, **(settings or {})}}),
        mb_client=mb_client, create_finding=lambda **kw: findings.append(kw) or True)
    return db, ctx, mb_client, findings, f1, album_id


def _worker(db, tmp_path, settings=None):
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker.transfer_folder = db, str(tmp_path)
    worker._config_manager = _MockConfig({'repair.jobs.album_release_year_repair.settings': settings or {}})
    return worker


def test_scan_dry_run_generates_findings(tmp_path, monkeypatch):
    db, ctx, _mb, findings, f1, album_id = _jazz(tmp_path)
    import core.repair_jobs.album_release_year_repair as repair
    original_resolve = repair.resolve_canonical_album_year
    requested_titles = []
    def resolve_with_titles(**kwargs):
        requested_titles.extend(kwargs.get('track_titles') or [])
        return original_resolve(**kwargs)
    monkeypatch.setattr(repair, 'resolve_canonical_album_year', resolve_with_titles)

    result = AlbumReleaseYearRepairJob().scan(ctx)

    assert requested_titles == ['Mustapha']
    assert result.scanned == 1 and result.findings_created == 1
    f = findings[0]
    assert f['finding_type'] == 'album_release_year_mismatch'
    assert f['details']['canonical_year'] == '1978'
    assert f['details']['current_year'] == '2011'
    assert 'Album year: 2011 -> 1978' in f['description']
    assert 'Original release date: none -> 1978-11-10' in f['description']
    # In dry run, files and the library are untouched
    before = f1.read_bytes()
    with db._get_connection() as conn:
        assert tuple(conn.execute("SELECT year, original_release_date FROM lib2_albums WHERE id=?",
                                  (album_id,)).fetchone()) == (2011, None)
    assert f1.read_bytes() == before


def test_the_answer_is_stored_and_asked_once(tmp_path):
    _db, ctx, mb_client, findings, _f1, _album_id = _jazz(tmp_path)
    job = AlbumReleaseYearRepairJob()
    job.scan(ctx)
    job.scan(ctx)
    assert mb_client.search_release.call_count == 1
    assert len(findings) == 2


def test_applying_heals_the_library_and_the_files_follow(tmp_path, monkeypatch):
    from mutagen.flac import FLAC
    queued = []
    monkeypatch.setattr('core.library2.reorganize_bridge.enqueue_album_reorganize',
                        lambda _db, album_id: queued.append(album_id))
    db, ctx, mb_client, findings, f1, album_id = _jazz(tmp_path)
    AlbumReleaseYearRepairJob().scan(ctx)

    out = _worker(db, tmp_path)._fix_album_release_year_mismatch(
        'album', f'lib2:{album_id}', None, findings[0]['details'])

    assert out['success'], out
    with db._get_connection() as conn:
        assert conn.execute("SELECT original_release_date FROM lib2_albums WHERE id=?",
                            (album_id,)).fetchone()[0] == '1978-11-10'
        edit = conn.execute("SELECT value_json, reason FROM lib2_metadata_overrides WHERE entity_type='release_group'"
                            " AND entity_id=? AND field_name='year'", (album_id,)).fetchone()
    assert edit[0] == '1978' and edit[1] == 'Album Release Year'
    audio = FLAC(str(f1))
    assert audio['ORIGINALDATE'] == ['1978-11-10'] and audio['ORIGINALYEAR'] == ['1978']
    assert audio['DATE'] == ['1978-11-10']
    assert queued == [album_id]   # the folder follows through Reorganize
    assert mb_client.search_release.call_count == 1   # the fix asks nobody

    # the next scan has nothing left to say
    findings.clear()
    AlbumReleaseYearRepairJob().scan(ctx)
    assert findings == []


def test_rename_folders_off_leaves_the_folder_to_the_user(tmp_path, monkeypatch):
    queued = []
    monkeypatch.setattr('core.library2.reorganize_bridge.enqueue_album_reorganize',
                        lambda _db, album_id: queued.append(album_id))
    db, ctx, _mb, findings, _f1, album_id = _jazz(tmp_path)
    AlbumReleaseYearRepairJob().scan(ctx)
    out = _worker(db, tmp_path, {'rename_folders': False})._fix_album_release_year_mismatch(
        'album', f'lib2:{album_id}', None, findings[0]['details'])
    assert out['success'] and queued == []


def test_update_date_tag_off_changes_only_the_original_date(tmp_path, monkeypatch):
    from mutagen.flac import FLAC
    monkeypatch.setattr('core.library2.reorganize_bridge.enqueue_album_reorganize', lambda *_a: None)
    settings = {'update_date_tag': False}
    db, ctx, _mb, findings, f1, album_id = _jazz(tmp_path, settings=settings)
    AlbumReleaseYearRepairJob().scan(ctx)
    assert 'Album year' not in findings[0]['description']
    out = _worker(db, tmp_path, settings)._fix_album_release_year_mismatch(
        'album', f'lib2:{album_id}', None, findings[0]['details'])
    assert out['success'], out
    audio = FLAC(str(f1))
    assert audio['ORIGINALDATE'] == ['1978-11-10'] and audio['DATE'] == ['2011']


def test_a_year_set_by_hand_is_kept(tmp_path):
    from core.library2.metadata_overrides import set_field_override
    db, ctx, _mb, findings, _f1, album_id = _jazz(tmp_path)
    with db._get_connection() as conn:
        set_field_override(conn, entity_type='release_group', entity_id=album_id, field_name='year', value=1999)
        conn.commit()
    AlbumReleaseYearRepairJob().scan(ctx)
    assert 'Album year' not in findings[0]['description']


def test_a_stale_finding_asks_for_a_new_scan(tmp_path):
    db, ctx, _mb, findings, f1, album_id = _jazz(tmp_path)
    AlbumReleaseYearRepairJob().scan(ctx)
    details = {**findings[0]['details'], 'canonical_year': '1977'}
    before = f1.read_bytes()
    out = _worker(db, tmp_path)._fix_album_release_year_mismatch('album', f'lib2:{album_id}', None, details)
    assert not out['success'] and out['retryable']
    assert f1.read_bytes() == before


def test_a_locked_album_is_left_alone(tmp_path):
    from core.library2 import locks
    db, ctx, mb_client, findings, _f1, album_id = _jazz(tmp_path)
    with db._get_connection() as conn:
        locks.set_lock(conn, 'album', album_id)
        conn.commit()
    locks.invalidate()
    AlbumReleaseYearRepairJob().scan(ctx)
    assert findings == [] and mb_client.search_release.call_count == 0


def test_repair_worker_fix_execution_with_text_album_id(tmp_path):
    """a Navidrome TEXT album id (#1633) is a server mapping, never this id"""
    db, ctx, _mb, findings, _f1, album_id = _jazz(tmp_path)
    out = _worker(db, tmp_path)._fix_album_release_year_mismatch(
        'album', 'abc-text-id', None, {'canonical_year': '1978'})
    assert not out['success']

_EAGLES_BOOTLEG = {
    'id': 'rel-bootleg', 'title': 'Eagles', 'date': '1996', 'status': 'Bootleg',
    'release-group': {'id': 'rg-live', 'first-release-date': '1996',
                      'secondary-types': ['Live']},
    'media': [{'tracks': [{'title': 'Hotel California'}, {'title': 'Take It Easy'},
                          {'title': 'Get Over It'}]}],
}


def _eagles_recordings(title, artist, limit=25):
    def rel(rel_id, rg_id, types, status='Official'):
        return {'id': rel_id, 'title': 'Eagles', 'status': status,
                'release-group': {'id': rg_id, 'secondary-types': types}}
    return [{'title': title, 'releases': [
        rel('rel-comp', 'rg-comp', ['Compilation']),
        rel('rel-1972', 'rg-1972', None),
        rel('rel-comp2', 'rg-comp2', ['Compilation'], status=None),
    ]}]


def _eagles_client():
    mb_client = MagicMock()
    mb_client.get_release.return_value = _EAGLES_BOOTLEG
    mb_client.search_recording.side_effect = _eagles_recordings
    mb_client.get_release_group.side_effect = lambda rg_id, includes=None: {
        'rg-1972': {'id': 'rg-1972', 'first-release-date': '1972-06-01'},
        'rg-comp': {'id': 'rg-comp', 'first-release-date': '2005-03-15',
                    'secondary-types': ['Compilation']},
    }.get(rg_id)
    return mb_client


def test_a_stored_bootleg_id_does_not_date_the_studio_album():
    # the eagles' 1972 album, three tracks held, carried the id of a 1996 live
    # bootleg with the same name. one song in common is not the same album
    res = resolve_canonical_album_year(
        mb_client=_eagles_client(), album_title='Eagles', artist_name='Eagles',
        musicbrainz_release_id='rel-bootleg',
        track_titles=['Take It Easy', 'Witchy Woman', 'Peaceful Easy Feeling'],
    )
    assert res is not None
    assert (res[0], res[3]) == ('1972', 'rg-1972')


def test_the_studio_album_wins_even_when_a_compilation_shows_up_more_often():
    # a search answer lists only some of a recording's releases. on one live
    # call the first song came back on the compilation alone, which made the
    # compilation the "clear winner" over the album the songs were written for
    mb_client = _eagles_client()
    mb_client.get_release.return_value = {
        **_EAGLES_BOOTLEG,
        'release-group': {**_EAGLES_BOOTLEG['release-group'], 'disambiguation': 'bootleg'},
    }

    def recordings(title, artist, limit=25):
        comp = {'id': 'rel-comp', 'title': 'Eagles', 'status': 'Official',
                'release-group': {'id': 'rg-comp', 'secondary-types': ['Compilation']}}
        album = {'id': 'rel-1972', 'title': 'Eagles', 'status': 'Official',
                 'release-group': {'id': 'rg-1972', 'secondary-types': None}}
        return [{'title': title, 'releases': [comp] if title == 'Take It Easy' else [comp, album]}]
    mb_client.search_recording.side_effect = recordings
    res = resolve_canonical_album_year(
        mb_client=mb_client, album_title='Eagles', artist_name='Eagles',
        musicbrainz_release_id='rel-bootleg',
        track_titles=['Take It Easy', 'Witchy Woman', 'Peaceful Easy Feeling'],
    )
    assert res is not None
    assert (res[0], res[3]) == ('1972', 'rg-1972')


def test_a_live_album_that_carries_the_tracks_keeps_its_own_year():
    mb_client = _eagles_client()
    res = resolve_canonical_album_year(
        mb_client=mb_client, album_title='Eagles', artist_name='Eagles',
        musicbrainz_release_id='rel-bootleg',
        track_titles=['Hotel California', 'Take It Easy', 'Get Over It'],
    )
    assert res is not None and res[0] == '1996'
    mb_client.search_recording.assert_not_called()


def test_a_refuted_id_with_no_clear_studio_album_is_not_guessed():
    mb_client = _eagles_client()
    # two plain albums tie: nothing says which
    mb_client.search_recording.side_effect = lambda title, artist, limit=25: [{
        'title': title, 'releases': [
            {'id': 'a', 'title': 'Eagles', 'status': 'Official', 'release-group': {'id': 'rg-a'}},
            {'id': 'b', 'title': 'Eagles', 'status': 'Official', 'release-group': {'id': 'rg-b'}},
        ]}]
    # either would have a year to give, were one of them picked
    mb_client.get_release_group.side_effect = lambda rg_id, includes=None: {
        'id': rg_id, 'first-release-date': '1972-06-01'}
    res = resolve_canonical_album_year(
        mb_client=mb_client, album_title='Eagles', artist_name='Eagles',
        musicbrainz_release_id='rel-bootleg',
        track_titles=['Witchy Woman', 'Peaceful Easy Feeling'],
    )
    assert res is None


def test_one_held_track_cannot_refute_a_stored_id():
    res = resolve_canonical_album_year(
        mb_client=_eagles_client(), album_title='Eagles', artist_name='Eagles',
        musicbrainz_release_id='rel-bootleg', track_titles=['Witchy Woman'],
    )
    assert res is not None and res[0] == '1996'


def test_song_title_drops_pressing_words_only():
    from core.repair_jobs.album_release_year_repair import song_title
    assert song_title('Hotel California - 2013 Remaster') == 'Hotel California'
    assert song_title('Precious (Remastered)') == 'Precious'
    assert song_title('Enjoy the Silence (Single Version)') == 'Enjoy the Silence'
    assert song_title('Precious (Sasha Remix)') == 'Precious (Sasha Remix)'
    assert song_title('Take It Easy (Live)') == 'Take It Easy (Live)'
    assert song_title('Remastered') == 'Remastered'


def test_track_original_dates_come_from_the_release_track_list():
    from core.repair_jobs.album_release_year_repair import release_track_original_dates
    mb_client = MagicMock()
    mb_client.get_release.return_value = {'media': [
        {'tracks': [
            {'title': 'Precious', 'recording': {'first-release-date': '2005-09-30'}},
            {'title': 'Just Can’t Get Enough', 'recording': {'first-release-date': '1981-09-07'}},
            {'title': 'Martyr', 'recording': {'first-release-date': '2006-09'}},
            {'title': 'No Date', 'recording': {}},
            {'title': 'Twice', 'recording': {'first-release-date': '1984'}},
            {'title': 'From The Future', 'recording': {'first-release-date': '2011'}},
        ]},
        {'tracks': [
            {'title': 'Precious (Sasha remix)', 'recording': {'first-release-date': '2006-09'}},
            {'title': 'Twice', 'recording': {'first-release-date': '1996'}},
        ]},
    ]}
    memo = {}
    dates = release_track_original_dates(mb_client, 'rel-best', memo, not_after='2006')
    assert dates['precious'] == ('2005', '2005-09-30')
    assert dates["just can't get enough"] == ('1981', '1981-09-07')
    assert dates['martyr'] == ('2006', '2006-09')
    assert dates['precious (sasha remix)'] == ('2006', '2006-09')
    # no date, two different years for one title, newer than the album: no answer
    assert 'no date' not in dates and 'twice' not in dates and 'from the future' not in dates
    mb_client.get_release.assert_called_once_with('rel-best', includes=['recordings'])
    # one lookup per album, however often it is asked
    release_track_original_dates(mb_client, 'rel-best', memo, not_after='2006')
    assert mb_client.get_release.call_count == 1
    assert release_track_original_dates(mb_client, None, memo) == {}


def _compilation_fixture(tmp_path, settings, tags2=None):
    db = MusicDatabase(str(tmp_path / "test.db"))
    album_dir = tmp_path / "Depeche Mode" / "2006 - The Best of Depeche Mode"
    f1, f2, f3 = album_dir / "01.flac", album_dir / "02.flac", album_dir / "03.flac"
    _make_flac(f1, {'DATE': '2006', 'ORIGINALDATE': '2006'})
    _make_flac(f2, tags2 or {'DATE': '2006', 'ORIGINALDATE': '2006'})
    _make_flac(f3, {'DATE': '2006', 'ORIGINALDATE': '1999'})
    with db._get_connection() as conn:
        album_id = lib2_seed.album(conn, 'Depeche Mode', 'The Best of Depeche Mode', year=2006)
        lib2_seed.file_track(conn, 1, album_id, 'Precious', str(f1))
        lib2_seed.file_track(conn, 2, album_id, 'Just Can\'t Get Enough', str(f2))
        lib2_seed.file_track(conn, 3, album_id, 'Some Obscure B Side', str(f3))
        conn.commit()

    mb_client = MagicMock()
    mb_client.search_release.return_value = [{
        'id': 'rel-best', 'title': 'The Best of Depeche Mode',
        'release-group': {'id': 'rg-best', 'first-release-date': '2006-11-13',
                          'secondary-types': ['Compilation']},
    }]
    mb_client.get_release.return_value = {'id': 'rel-best', 'media': [{'tracks': [
        {'title': 'Precious (Remastered)', 'recording': {'first-release-date': '2005-10-03'}},
        {'title': 'Just Can’t Get Enough', 'recording': {'first-release-date': '1981-09-07'}},
        {'title': 'Some Obscure B Side', 'recording': {}},
    ]}]}

    findings = []
    ctx = JobContext(
        db=db, transfer_folder=str(tmp_path),
        config_manager=_MockConfig({'repair.jobs.album_release_year_repair.settings': settings}),
        mb_client=mb_client,
        create_finding=lambda **kw: findings.append(kw) or True,
    )
    return db, ctx, mb_client, findings, (f1, f2, f3), album_id




def test_compilation_songs_are_left_alone_unless_asked(tmp_path):
    _db, ctx, mb_client, findings, _files, _aid = _compilation_fixture(tmp_path, {'dry_run': True})
    AlbumReleaseYearRepairJob().scan(ctx)
    mb_client.get_release.assert_not_called()
    # the album's own original date is new to the library: that much is said
    assert all('song(s)' not in f['description'] for f in findings)


def test_compilation_songs_get_the_year_they_first_came_out(tmp_path, monkeypatch):
    from mutagen.flac import FLAC
    monkeypatch.setattr('core.library2.reorganize_bridge.enqueue_album_reorganize', lambda *_a: None)
    settings = {'dry_run': True, 'compilation_track_years': True}
    db, ctx, _mb, findings, (f1, f2, f3), album_id = _compilation_fixture(tmp_path, settings)
    AlbumReleaseYearRepairJob().scan(ctx)
    assert len(findings) == 1
    details = findings[0]['details']
    assert details['canonical_year'] == '2006'
    assert '2 song(s) get the year they first came out (1981 to 2005)' in findings[0]['description']
    assert 'Album year' not in findings[0]['description']

    out = _worker(db, tmp_path, settings)._fix_album_release_year_mismatch(
        'album', f'lib2:{album_id}', None, details)
    assert out['success'], out
    with db._get_connection() as conn:
        rows = dict(conn.execute("SELECT id, original_release_date FROM lib2_tracks WHERE album_id=?",
                                 (album_id,)).fetchall())
        assert conn.execute("SELECT year FROM lib2_albums WHERE id=?", (album_id,)).fetchone()[0] == 2006
    assert rows == {1: '2005-10-03', 2: '1981-09-07', 3: None}
    a1, a2, a3 = FLAC(str(f1)), FLAC(str(f2)), FLAC(str(f3))
    assert (a1['ORIGINALYEAR'], a1['ORIGINALDATE'], a1['DATE']) == (['2005'], ['2005-10-03'], ['2006'])
    assert (a2['ORIGINALYEAR'], a2['DATE']) == (['1981'], ['2006'])
    # nothing was found for it: the original date it had stays
    assert a3['ORIGINALDATE'] == ['1999'] and a3['DATE'] == ['2006']

    # and the next scan has nothing left to say (no flip back to the album year)
    findings.clear()
    AlbumReleaseYearRepairJob().scan(ctx)
    assert findings == []
