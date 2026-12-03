"""Offline acceptance: shared snapshots, findings, edition references and writes."""

import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mutagen.flac import FLAC

from core.library2.schema import ensure_library_v2_schema
from core.library2.tag_cache import persist_tag_cache, read_tag_snapshot
from core.library2.validation import finding_summary, finding_verified
from tests.lib2_seed import RowDb


@pytest.fixture(autouse=True)
def _no_cover_art_artist_name_search(monkeypatch):
    """the cover art job's artist name search talks to real clients"""
    monkeypatch.setattr('core.repair_jobs.missing_cover_art._artist_art_by_name',
                        lambda *a, **k: (None, None))



@pytest.fixture
def library(tmp_path, monkeypatch):
    path = tmp_path / '07 - Track 7.flac'
    path.write_bytes(b'fLaC\x80\x00\x00\x22\x00\x10\x00\x10' + b'\x00' * 6 + b'\x0a\xc4\x42\xf0' + b'\x00' * 20)
    audio = FLAC(path)
    for key, value in {'title': 'Track 7', 'artist': 'Artist', 'albumartist': 'Artist', 'album': 'Album',
                       'tracknumber': '7', 'tracktotal': '13', 'discnumber': '1', 'disctotal': '1', 'date': '2026', 'genre': 'Rock'}.items():
        audio[key] = [value]
    audio.save()
    config = SimpleNamespace(get=lambda key, default=None: {'metadata_enhancement.embed_album_art': False,
                                                          'metadata_enhancement.cover_art_download': False}.get(key, default))
    monkeypatch.setattr('core.metadata.common.get_config_manager', lambda: config)
    db = RowDb(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'Artist')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title,year,genres,image_url,expected_track_count) VALUES(1,1,'Album',2026,'[\"Rock\"]','https://example.test/cover',13)")
        conn.executemany("INSERT INTO lib2_tracks(id,album_id,title,track_number,disc_number) VALUES(?,1,?, ?,1)", [(i, f'Track {i}', i) for i in range(1, 14)])
        conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format) VALUES(1,7,?,'flac')", (str(path),))
        conn.execute("INSERT INTO lib2_release_editions(id,release_group_id,track_count,disc_count) VALUES(1,1,13,1)")
        conn.executemany('INSERT INTO lib2_recordings(id,title) VALUES(?,?)', [(i, f'Track {i}') for i in range(1, 14)])
        conn.executemany('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,disc_number) VALUES(1,?,?,?,1)', [(i, i, i) for i in range(1, 14)])
        conn.execute("CREATE TABLE repair_findings(id INTEGER PRIMARY KEY, job_id TEXT, finding_type TEXT, severity TEXT, status TEXT DEFAULT 'pending', entity_type TEXT, entity_id TEXT, file_path TEXT, title TEXT, description TEXT, details_json TEXT, user_action TEXT, resolved_at TEXT, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, last_error TEXT, fix_claimed_at TEXT)")
    return db, path, config


def observe(library, tags=None):
    db, path, cfg = library
    with closing(db._get_connection()) as conn, conn:
        persist_tag_cache(conn, 1, tags if tags is not None else read_tag_snapshot(str(path)), cfg)
        return dict(conn.execute('SELECT * FROM lib2_track_files WHERE id=1').fetchone())


def test_refresh_persists_mismatches_without_replacing_reference(library):
    db, path, _ = library
    audio = FLAC(path)
    audio['tracknumber'], audio['tracktotal'] = ['3'], ['1']
    audio.save()
    row = observe(library)
    assert {'track_number', 'total_tracks'} <= set(json.loads(row['metadata_gaps_json']))
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT track_number FROM lib2_tracks WHERE id=7').fetchone()[0] == 7
        assert len(finding_summary(conn, row)) == 1


def test_external_correction_resolves_only_after_positive_read(library):
    db, path, _ = library
    tags = read_tag_snapshot(str(path))
    observe(library, {**tags, 'track_number': 3})
    observe(library, {'error': 'Unreadable'})
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'pending'
    assert json.loads(observe(library)['metadata_gaps_json']) == []
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


def test_settings_disable_cover_requirements(library):
    row = observe(library)
    validation = json.loads(row['tags_json'])['_validation']
    assert validation['status'] == 'correct'
    assert validation['checks']['cover'] == validation['checks']['artwork_sidecar'] == 'not_required'


def test_cached_art_is_not_a_database_image(library, monkeypatch):
    db, _, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET image_url=NULL")
    monkeypatch.setattr('core.library2.retag._album_cover_source', lambda *args: '/cached/cover.jpg')
    assert json.loads(observe(library)['tags_json'])['_validation']['checks']['artwork_database'] == 'missing'


def test_a_tag_neither_file_nor_catalogue_has_is_not_an_issue(library):
    """A finding promises a fix. With no catalogue genre the retag has nothing
    to write, so the "genre: missing" finding failed its re-check forever."""
    db, path, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres='[]'")
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json) "
                     "VALUES('library_retag','library_retag','track','lib2:7',?,'Metadata issues',?)",
                     (str(path), json.dumps({'validation': {'checks': {'genre': 'missing'}}, 'required_fields': ['genre']})))
    row = observe(library, {**read_tag_snapshot(str(path)), 'genre': None})
    assert json.loads(row['tags_json'])['_validation']['checks']['genre'] == 'not_required'
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


def test_an_album_without_genres_fills_an_empty_tag_from_its_artist(library):
    """The import's genre order (artist first): the retag fills an empty tag
    the same way, but never overwrites a file's own genre with the artist's."""
    db, path, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres='[]'")
        conn.execute("""UPDATE lib2_artists SET genres='["Synthwave","Retro","Outrun"]'""")
    assert json.loads(observe(library)['tags_json'])['_validation']['checks']['genre'] == 'unknown'
    validation = json.loads(observe(library, {**read_tag_snapshot(str(path)), 'genre': None})['tags_json'])['_validation']
    assert validation['checks']['genre'] == 'missing'
    # one Max genres (#2373, default 5) instead of the old cut at two
    assert validation['reference']['genres'] == ['Synthwave', 'Retro', 'Outrun']


def test_import_uses_native_edition_and_reads_final_file(library, monkeypatch):
    from core.library2.validation import import_reference, refresh_imported_metadata, metadata_states
    db, path, _ = library
    monkeypatch.setattr('database.music_database.get_database', lambda: db)
    reference = import_reference({'lib2_entity': {'track_id': 7}})
    assert (reference['track_number'], reference['track_count'], reference['total_discs']) == (7, 13, 1)
    assert refresh_imported_metadata(db, [str(path)]) == 'correct'
    assert metadata_states(db, [str(path)]) == {str(path): 'correct'}
    with closing(db._get_connection()) as conn:
        assert json.loads(conn.execute('SELECT tags_json FROM lib2_track_files').fetchone()[0])['_validation']['source'] == 'import'


@pytest.mark.parametrize('readable', [True, False])
def test_cover_tool_retires_only_positively_verified_findings(library, monkeypatch, readable):
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.missing_cover_art import MissingCoverArtJob
    db, path, cfg = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json) VALUES('missing_cover_art','missing_cover_art','album','lib2:1',?,'Missing art','{}')", (str(path),))
    if not readable:
        monkeypatch.setattr('core.library2.tag_cache.read_tag_snapshot', lambda p: {'error': 'Unreadable'})
    result = MissingCoverArtJob().scan(JobContext(db=db, config_manager=cfg, transfer_folder=str(path.parent)))
    assert result.errors == int(not readable)
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == ('resolved' if readable else 'pending')


def test_ambiguous_edition_preserves_pending_finding(library):
    db, path, _ = library
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 3})
    with closing(db._get_connection()) as conn, conn:
        conn.execute('INSERT INTO lib2_release_editions(id,release_group_id) VALUES(2,1)')
        conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number) VALUES(2,7,7,3)')
    row = observe(library)
    assert json.loads(row['tags_json'])['_validation']['checks']['edition'] == 'unknown'
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'pending'


def test_single_edition_overrides_group_position(library):
    db, _, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=3 WHERE id=7')
    assert json.loads(observe(library)['tags_json'])['_validation']['checks']['track_number'] == 'correct'


@pytest.mark.parametrize('manual', [False, True])
def test_retag_and_organize_previews_share_edition_and_manual_reference(library, manual):
    from core.library2.metadata_overrides import set_field_override
    from core.library2.reorganize_plan import plan_album_reorganize
    from core.library2.retag import tag_preview, track_contexts
    db, path, _ = library
    before, seen = path.read_bytes(), []
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=3 WHERE id=7')
        conn.execute("UPDATE lib2_release_editions SET title='Album Deluxe'")
        if manual:
            set_field_override(conn, entity_type='track', entity_id=7, field_name='track_number', value=9)
        preview = tag_preview(track_contexts(conn, [7]))[0]
        def build(context, artist, album, extension, **kwargs):
            seen.append(context)
            return str(path.parent / f"{context['track_info']['track_number']:02d} - Song{extension}"), True
        plan = plan_album_reorganize(conn, 1, build_final_path_fn=build, transfer_dir=str(path.parent), resolve_file_path_fn=lambda p: p)
    assert preview['track_number'] == plan['tracks'][0]['track_number'] == (9 if manual else 7)
    assert preview['album_title'] == seen[0]['spotify_album']['name'] == 'Album Deluxe'
    assert path.read_bytes() == before


def test_organize_moves_a_track_with_no_number_by_its_title(library):
    """third #1062 review G08-1: an upgraded track with no number (kept as 0)
    was refused as "unknown release position" and never moved. 3.6.1 matched
    the title against the release's tracklist and moved it"""
    from core.library2.reorganize_plan import plan_album_reorganize
    db, path, _ = library
    seen = []
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=0 WHERE id=7')
        conn.execute('UPDATE lib2_release_tracks SET track_id=NULL WHERE track_id=7')

        def build(context, artist, album, extension, **kwargs):
            seen.append(context['track_info']['track_number'])
            return str(path.parent / f"{context['track_info']['track_number']:02d} - Song{extension}"), True
        plan = plan_album_reorganize(conn, 1, build_final_path_fn=build, transfer_dir=str(path.parent),
                                     resolve_file_path_fn=lambda p: p)
    assert plan['tracks'][0]['matched'] and plan['tracks'][0]['track_number'] == 7
    assert seen == [7]


def test_organize_keeps_an_unbound_tracks_own_number(library):
    """review 4 R4-B-1: a track bound to no edition, whose title the
    tracklist spells differently, was planned as track 1 though its row
    holds 7, and renamed "01 - ..." """
    from core.library2.reorganize_plan import plan_album_reorganize
    db, path, _ = library
    seen = []
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=7 WHERE id=7')
        conn.execute("UPDATE lib2_tracks SET title='Song (Bonus Mix)' WHERE id=7")
        conn.execute('UPDATE lib2_release_tracks SET track_id=NULL WHERE track_id=7')

        def build(context, artist, album, extension, **kwargs):
            seen.append(context['track_info']['track_number'])
            return str(path.parent / f"{context['track_info']['track_number']:02d} - Song{extension}"), True
        plan = plan_album_reorganize(conn, 1, build_final_path_fn=build, transfer_dir=str(path.parent),
                                     resolve_file_path_fn=lambda p: p)
    assert plan['tracks'][0]['track_number'] == 7
    assert seen == [7]


def test_organize_does_not_guess_an_ambiguous_edition_position(library):
    from core.library2.reorganize_plan import plan_album_reorganize
    db, path, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('INSERT INTO lib2_release_editions(id,release_group_id) VALUES(2,1)')
        conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number) VALUES(2,7,7,3)')
        def fail(*args, **kwargs):
            raise AssertionError('Ambiguous reference must not reach the path builder')
        plan = plan_album_reorganize(conn, 1, build_final_path_fn=fail, transfer_dir=str(path.parent), resolve_file_path_fn=lambda p: p)
    assert not plan['tracks'][0]['matched'] and not plan['tracks'][0]['new_path_abs']


def test_unknown_reference_total_does_not_retire_an_old_total_finding(library):
    db, path, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_release_editions SET track_count=NULL')
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json) VALUES('track_number_repair','track_number_mismatch','track','lib2:7',?,'Wrong total','{\"total_tracks\":13}')", (str(path),))
    observe(library)
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'pending'


def test_a_fixed_track_number_resolves_on_a_file_without_disc_tag(library):
    """H8: the fix writes the track number; demanding a disc tag it never
    writes, or a reference total nobody knows, kept the finding open forever."""
    db, path, _ = library
    audio = FLAC(path)
    del audio['discnumber']
    audio.save()
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_release_editions SET track_count=NULL')
        conn.execute('UPDATE lib2_albums SET expected_track_count=NULL')
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json) VALUES('track_number_repair','track_number_mismatch','track','lib2:7',?,'Wrong number','{\"current_track_num\":3,\"correct_track_num\":7,\"total_tracks\":13,\"tag_ok\":false,\"disc_ok\":true}')", (str(path),))
    observe(library)
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


def test_retag_fixes_separate_total_and_verifies_it(library):
    from core.library2.retag import write_tags
    db, path, _ = library
    audio = FLAC(path)
    audio['tracktotal'] = ['1']
    audio.save()
    observe(library)
    assert write_tags(db, [7], embed_cover=False)['written'] == 1
    assert FLAC(path)['tracktotal'] == ['13']
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


@pytest.mark.parametrize('edition_count', [13, 14])
def test_an_unnumbered_extra_row_is_not_a_slot(library, edition_count):
    """Bad 25th Anniversary: a second "Smooth Criminal" (an earlier single
    download, no position) sat on the edition. Its 25 rows against 24 tracks
    made every total "unknown", and while the count was 25 disc 1 got
    "12 tracks" written instead of 11."""
    from core.library2.editions import sync_edition_facts
    db, _, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number,disc_number) VALUES(14,1,'Track 7',NULL,1)")
        conn.execute("INSERT INTO lib2_recordings(id,title) VALUES(14,'Track 7')")
        conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,disc_number) VALUES(1,14,14,NULL,1)')
        conn.execute('UPDATE lib2_release_editions SET track_count=?, disc_count=NULL, is_default=1', (edition_count,))
        conn.execute('UPDATE lib2_albums SET expected_track_count=?', (edition_count,))
        sync_edition_facts(conn.cursor(), [1])
        assert conn.execute('SELECT disc_count FROM lib2_release_editions WHERE id=1').fetchone()[0] == 1
    checks = json.loads(observe(library)['tags_json'])['_validation']['checks']
    assert (checks['total_tracks'], checks['total_discs']) == ('correct', 'correct')


def test_a_known_total_missing_from_the_file_is_written(library):
    """What the catalogue knows goes into the file: a missing total was only
    "not checked", and the retag never filled it."""
    from core.library2.retag import write_tags
    db, path, _ = library
    audio = FLAC(path)
    del audio['tracktotal'], audio['disctotal']
    audio.save()
    checks = json.loads(observe(library)['tags_json'])['_validation']['checks']
    # a one-disc release with no disc total is no finding of its own (165k of
    # them on one library); the write below still fills it
    assert (checks['total_tracks'], checks['total_discs']) == ('missing', 'not_required')
    assert write_tags(db, [7], embed_cover=False)['written'] == 1
    assert (FLAC(path)['tracktotal'], FLAC(path)['disctotal']) == (['13'], ['1'])
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


def test_track_number_repair_synchronizes_vorbis_totals(library):
    from core.repair_jobs.track_number_repair import _fix_track_number_tag
    from core.tag_writer import read_number_pair
    _, path, _ = library
    audio = FLAC(path)
    audio['tracknumber'], audio['tracktotal'], audio['totaltracks'] = ['3/1'], ['1'], ['1']
    audio.save()
    assert _fix_track_number_tag(str(path), 7, 13)
    audio = FLAC(path)
    assert read_number_pair(audio) == (7, 13)
    assert audio['tracktotal'] == audio['totaltracks'] == ['13']


@pytest.mark.parametrize('dry_run', [True, False])
@pytest.mark.parametrize('state', ['partial', 'unknown_count', 'empty_edition', 'no_edition'])
def test_number_scan_waits_for_complete_catalogue(library, monkeypatch, dry_run, state):
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.track_number_repair import TrackNumberRepairJob
    db, path, cfg = library
    audio = FLAC(path)
    audio['tracknumber'] = ['3']
    audio.save()
    with closing(db._get_connection()) as conn, conn:
        if state == 'partial':
            conn.execute('DELETE FROM lib2_release_tracks WHERE track_id<>7')
        elif state == 'unknown_count':
            conn.execute('UPDATE lib2_release_editions SET track_count=NULL')
        else:
            conn.execute('DELETE FROM lib2_release_tracks')
            if state == 'no_edition':
                conn.execute('DELETE FROM lib2_release_editions')
    def unavailable(*args):
        raise RuntimeError('Provider unavailable')
    monkeypatch.setattr('core.library2.completeness.resolve_tracklist', unavailable)
    job = TrackNumberRepairJob()
    monkeypatch.setattr(job, '_get_settings', lambda _: {'dry_run': dry_run})
    findings, before = [], path.read_bytes()
    context = JobContext(db=db, transfer_folder=str(path.parent), config_manager=cfg,
                         create_finding=lambda **kw: findings.append(kw) or True)
    result = job.scan(context)
    assert not findings and result.auto_fixed == 0
    assert path.read_bytes() == before


@pytest.mark.parametrize('stale_total', [False, True])
def test_number_approval_rechecks_catalogue_before_any_write(library, stale_total):
    from core.repair_worker import RepairWorker
    db, path, cfg = library
    before = path.read_bytes()
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=3 WHERE id=7')
        if not stale_total:
            conn.execute('UPDATE lib2_release_editions SET track_count=NULL')
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, cfg, str(path.parent)
    result = worker._fix_track_number('track', 'lib2:7', str(path), {
        'correct_track_num': 7, 'total_tracks': 1 if stale_total else 13, 'tag_ok': False,
    })
    assert not result['success'] and result['retryable']
    assert path.read_bytes() == before
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT track_number FROM lib2_tracks WHERE id=7').fetchone()[0] == 3


def test_number_save_failure_does_not_update_native_catalogue(library, monkeypatch):
    from core.repair_worker import RepairWorker
    db, path, cfg = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('UPDATE lib2_tracks SET track_number=3 WHERE id=7')
    monkeypatch.setattr('core.metadata.common.save_audio_file', lambda *_a: False)
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, cfg, str(path.parent)
    out = worker._fix_track_number('track', 'lib2:7', str(path), {'correct_track_num': 7, 'total_tracks': 13, 'tag_ok': False})
    assert out['success'] is False
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT track_number FROM lib2_tracks WHERE id=7').fetchone()[0] == 3


def test_number_apply_rechecks_manual_override(library):
    from core.repair_worker import RepairWorker
    from core.library2.metadata_overrides import set_field_override
    db, path, cfg = library
    before = path.read_bytes()
    with closing(db._get_connection()) as conn, conn:
        set_field_override(conn, entity_type='track', entity_id=7, field_name='track_number', value=9)
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, cfg, str(path.parent)
    worker._fix_track_number('track', 'lib2:7', str(path), {'correct_track_num': 7, 'total_tracks': 13, 'tag_ok': False})
    assert path.read_bytes() == before


def test_number_scan_retries_after_catalogue_becomes_complete(library, monkeypatch):
    # this test is about what an inspected album does; the anomaly gate has its own tests
    monkeypatch.setattr("core.repair_jobs.track_number_repair._album_has_number_anomaly", lambda *_a, **_k: True)
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.track_number_repair import TrackNumberRepairJob
    db, path, cfg = library
    audio = FLAC(path)
    audio['tracknumber'], audio['tracktotal'] = ['3'], ['1']
    audio.save()
    with closing(db._get_connection()) as conn, conn:
        conn.execute('DELETE FROM lib2_release_tracks WHERE track_id<>7')
    findings = []
    context = JobContext(db=db, transfer_folder=str(path.parent), config_manager=cfg,
                         create_finding=lambda **kw: findings.append(kw) or True)
    monkeypatch.setattr('core.library2.completeness.resolve_tracklist', lambda *args: None)
    job = TrackNumberRepairJob()
    job.scan(context)
    assert not findings
    with closing(db._get_connection()) as conn, conn:
        conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,disc_number) '
                     'SELECT 1,id,id,track_number,disc_number FROM lib2_tracks WHERE id<>7')
    job.scan(context)
    assert len(findings) == 1
    assert findings[0]['details']['correct_track_num'] == 7
    assert findings[0]['details']['total_tracks'] == 13


@pytest.mark.parametrize('number,total,legacy_total', [
    ('7/1', '13', '13'), ('7/13', '13', '1'),
])
def test_number_scan_detects_conflicting_totals(library, number, total, legacy_total):
    from core.repair_jobs.track_number_repair import _check_single_track, _edition_tracklists
    db, path, _ = library
    audio = FLAC(path)
    audio['tracknumber'] = [number]
    for key, value in [('tracktotal', total), ('totaltracks', legacy_total)]:
        if value is None:
            audio.pop(key, None)
        else:
            audio[key] = [value]
    audio.save()
    with closing(db._get_connection()) as conn:
        editions, _ = _edition_tracklists(conn, 1)
    finding = _check_single_track(str(path), path.name, editions[1], .8)
    assert finding and not finding['details']['tag_ok']
    assert finding['details']['total_tracks'] == 13


def test_a_missing_total_is_not_a_finding(library):
    """most files carry "7", not "7/13". 3.6.1 accepted that, and flagging it
    put a finding on nearly every track of a library every day."""
    from core.repair_jobs.track_number_repair import _check_single_track, _edition_tracklists
    db, path, _ = library
    audio = FLAC(path)
    audio['tracknumber'] = ['7']
    for key in ('tracktotal', 'totaltracks'):
        audio.pop(key, None)
    audio.save()
    with closing(db._get_connection()) as conn:
        editions, _ = _edition_tracklists(conn, 1)
    assert _check_single_track(str(path), path.name, editions[1], .8) is None


@pytest.mark.parametrize('complete', [False, True])
@pytest.mark.parametrize('known_release', [False, True])
def test_group_fallback_requires_complete_provider_snapshot(library, complete, known_release):
    from core.library2.completeness import _album_tracklist_context
    from core.library2.provider_adapters import TRACKLIST_PARSER_VERSION
    from core.library2.provider_snapshots import record_provider_snapshot
    from core.repair_jobs.track_number_repair import _complete_group_tracklist
    db, _, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('DELETE FROM lib2_release_tracks')
        conn.execute('DELETE FROM lib2_release_editions')
        if known_release:
            conn.execute("UPDATE lib2_albums SET spotify_id='release-id'")
        _, reference, _ = _album_tracklist_context(conn, 1)
        record_provider_snapshot(conn, provider='spotify', entity_type='album', entity_id=1,
            scope='tracklist', parser_version=TRACKLIST_PARSER_VERSION, is_complete=complete,
            provider_entity_id='release-id',
            payload={'reference': reference, 'tracks': [{'title': f'Track {i}', 'track_number': i} for i in range(1,14)]})
        assert len(_complete_group_tracklist(conn, 1)) == (13 if complete and known_release else 0)


def test_number_approval_writes_and_verifies_complete_reference(library):
    from core.repair_worker import RepairWorker
    db, path, cfg = library
    audio = FLAC(path)
    audio['tracknumber'], audio['tracktotal'], audio['totaltracks'] = ['3/1'], ['1'], ['1']
    audio.save()
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, cfg, str(path.parent)
    result = worker._fix_track_number('track', 'lib2:7', str(path), {
        'correct_track_num': 7, 'total_tracks': 13, 'tag_ok': False,
    })
    assert result['success']
    assert json.loads(observe(library)['metadata_gaps_json']) == []


def test_findings_are_visible_only_in_their_own_library(library):
    db, _, _ = library
    row = observe(library)
    with closing(db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,title,details_json) VALUES('acoustid_scanner','acoustid_mismatch','track','lib2:7','Wrong recording','{\"library_owner_id\":2}')")
        assert finding_summary(conn, row) == []
        conn.execute("UPDATE repair_findings SET details_json='{\"library_owner_id\":1}'")
        assert finding_summary(conn, row)[0]['category'] == 'check'


def test_failed_atomic_write_and_verification_report_failure(library):
    from core.metadata import enrichment
    _, path, cfg = library
    metadata = {'title': 'New Title', 'artist': 'Artist', 'album': 'Album', 'album_artist': 'Artist', 'track_number': 7, 'total_tracks': 13}
    with patch.object(enrichment, 'get_config_manager', return_value=cfg), patch.object(enrichment, 'extract_source_metadata', return_value=metadata), patch.object(enrichment, 'embed_source_ids'), patch.object(enrichment, 'save_audio_file', return_value=False):
        assert not enrichment.enhance_file_metadata(str(path), {}, {}, {})
    assert FLAC(path)['title'] == ['Track 7']
    with patch.object(enrichment, 'get_config_manager', return_value=cfg), patch.object(enrichment, 'extract_source_metadata', return_value=metadata), patch.object(enrichment, 'embed_source_ids'), patch.object(enrichment, 'verify_metadata_written', return_value=False):
        assert not enrichment.enhance_file_metadata(str(path), {}, {}, {})


def test_unknown_total_and_owning_edition(library):
    from core.metadata import source
    from core.repair_jobs.track_number_repair import _api_tracks_for_subject
    _, _, cfg = library
    with patch.object(source, 'get_config_manager', return_value=cfg):
        metadata = source.extract_source_metadata({'source': 'spotify', 'album': {'name': 'Album'}, 'original_search_result': {'title': 'Track 7', 'artist': 'Artist'}}, {'name': 'Artist'}, {'is_album': True, 'album_name': 'Album', 'track_number': 7})
    assert metadata['total_tracks'] is None
    edition = [{'track_number': 7}]
    assert _api_tracks_for_subject({'track_id': 7}, [{'track_number': 3}], {1: edition}, {7: [1]}) == edition


def test_id3_and_opus_read_separate_totals():
    from core.tag_writer import read_number_pair
    from mutagen.id3 import ID3, TRCK
    id3 = ID3()
    id3.add(TRCK(encoding=3, text=['7/13']))
    assert read_number_pair(SimpleNamespace(tags=id3)) == (7, 13)
    audio = type('OggOpus', (dict,), {})({'tracknumber': ['7'], 'tracktotal': ['13']})
    audio.tags = audio
    assert read_number_pair(audio) == (7, 13)


@pytest.mark.parametrize('write', [False, True])
def test_worker_resolves_only_after_the_file_actually_changes(library, write, monkeypatch):
    from core.repair_worker import RepairWorker
    db, path, cfg = library
    audio = FLAC(path)
    audio['tracknumber'] = ['3']
    audio.save()
    observe(library)
    worker = RepairWorker.__new__(RepairWorker)
    worker.db, worker._config_manager, worker.transfer_folder = db, cfg, str(path.parent)
    if not write:
        monkeypatch.setattr(worker, '_execute_fix', lambda *args: {'success': True})
    with closing(db._get_connection()) as conn:
        fid = conn.execute('SELECT id FROM repair_findings').fetchone()[0]
    # applied on the finding itself: a bulk run would leave a number that
    # differs for a person (tests/library2/test_retag_fill_only.py)
    result = worker.fix_finding(fid, explicit=True)
    assert result['success'] is write
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings WHERE id=?', (fid,)).fetchone()[0] == ('resolved' if write else 'pending')


def test_metadata_click_dispatches_persisted_finding_to_the_worker(library, monkeypatch):
    from flask import Flask
    from api.library_v2 import register_library_v2_routes
    db, path, cfg = library
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 3})
    fixed = []
    worker = SimpleNamespace(fix_finding=lambda fid: fixed.append(fid) or {'success': True})
    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: db, config_get=cfg.get, config_manager=cfg, repair_worker_getter=lambda: worker)
    class InlineThread:
        def __init__(self, target, **kwargs):
            self.target = target
        def start(self):
            self.target()
    monkeypatch.setattr('threading.Thread', InlineThread)
    response = app.test_client().post('/api/library/v2/tracks/7/fill-tag-gaps')
    assert response.status_code == 200
    assert fixed == [1]


def test_metadata_click_still_asks_providers_for_a_tag_nobody_has(library, monkeypatch):
    """No catalogue genre is no finding any more, but it is still the gap the
    click's provider re-query exists for, even beside a fixable finding."""
    from flask import Flask
    from api.library_v2 import register_library_v2_routes
    db, path, cfg = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET genres='[]'")
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 3, 'genre': None})
    asked = []
    monkeypatch.setattr('core.library2.catalogue_refresh.fill_album_metadata_gaps', lambda _c, album_id: asked.append(album_id))
    worker = SimpleNamespace(fix_finding=lambda fid: {'success': True})
    app = Flask(__name__)
    register_library_v2_routes(app, get_database=lambda: db, config_get=cfg.get, config_manager=cfg, repair_worker_getter=lambda: worker)
    monkeypatch.setattr('threading.Thread', lambda target, **_kw: SimpleNamespace(start=target))
    assert app.test_client().post('/api/library/v2/tracks/7/fill-tag-gaps').status_code == 200
    assert asked == [1]


def test_retag_tool_persists_and_rechecks_without_writing_files(library):
    from core.repair_jobs.base import JobContext
    from core.repair_jobs.library_retag import LibraryRetagJob
    db, path, cfg = library
    audio = FLAC(path)
    audio['tracknumber'] = ['3']
    audio.save()
    before, findings = path.read_bytes(), []
    context = JobContext(db=db, config_manager=cfg, transfer_folder=str(path.parent), create_finding=lambda **f: findings.append(f) or True)
    assert not LibraryRetagJob().scan(context).errors
    assert path.read_bytes() == before
    assert findings[0]['details']['validation']['checks']['track_number'] == 'mismatch'
    audio['tracknumber'] = ['7']
    audio.save()
    assert not LibraryRetagJob().scan(context).errors
    with closing(db._get_connection()) as conn:
        assert conn.execute('SELECT status FROM repair_findings').fetchone()[0] == 'resolved'


def test_shared_position_across_editions_is_not_ambiguous(library):
    from core.library2.reorganize_plan import plan_album_reorganize
    from core.library2.retag import track_contexts
    db, path, _ = library
    with closing(db._get_connection()) as conn, conn:
        conn.execute('INSERT INTO lib2_release_editions(id,release_group_id,track_count,disc_count) VALUES(2,1,16,1)')
        conn.execute('INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,disc_number) VALUES(2,7,7,7,1)')
        reference = track_contexts(conn, [7])[0]['db_data']
        plan = plan_album_reorganize(conn, 1, build_final_path_fn=lambda c, *a, **k: (str(path), True),
                                     transfer_dir=str(path.parent), resolve_file_path_fn=lambda p: p)
    assert (reference['track_number'], reference['disc_number'], reference['edition_status']) == (7, 1, 'correct')
    assert reference['track_count'] is None
    assert plan['tracks'][0]['matched']
    assert json.loads(observe(library)['tags_json'])['_validation']['checks']['track_number'] == 'correct'


def test_revalidation_keeps_retag_finding_details(library):
    db, path, _ = library
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 3})
    with closing(db._get_connection()) as conn, conn:
        details = json.loads(conn.execute('SELECT details_json FROM repair_findings').fetchone()[0])
        details.update(has_manual_conflict=True, manual_fields=['Title'], diff=[{'file_key': 'title'}], library_owner_id=1)
        conn.execute('UPDATE repair_findings SET details_json=?', (json.dumps(details),))
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 4})
    with closing(db._get_connection()) as conn:
        details = json.loads(conn.execute('SELECT details_json FROM repair_findings').fetchone()[0])
    assert details['has_manual_conflict'] and details['manual_fields'] == ['Title'] and details['library_owner_id'] == 1
    assert details['diff'] == [{'file_key': 'title'}] and 'track_number' in details['required_fields']


def test_tag_preview_shows_what_the_write_changes_in_a_sibling_file(library):
    """L5: Write Tags reaches every file of the track; a wrong title in the
    second copy was overwritten without ever appearing in the preview."""
    from core.library2.retag import tag_preview, track_contexts
    db, path, _ = library
    sibling = path.with_name('07 - Track 7 (copy).flac')
    sibling.write_bytes(path.read_bytes())
    audio = FLAC(sibling)
    audio['title'] = ['Wrong Title']
    audio.save()
    with closing(db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format,is_primary) "
                     "VALUES(2,7,?,'flac',0)", (str(sibling),))
        preview = tag_preview(track_contexts(conn, [7]))

    rows = preview[0]['diff']
    # whichever copy the trigger made primary, the wrong title is on screen and
    # the other file's rows say which file they are about
    assert any(row.get('file_value') == 'Wrong Title' for row in rows)
    assert any(row['field'].endswith('.flac)') and row.get('file_id') for row in rows)


def test_a_hand_tagged_albums_other_findings_still_close(library):
    """review 4 R4-B-8: on a hand-tagged album with tag issues the check
    returned early, so a fixed track number finding stayed open forever"""
    db, path, _ = library
    from database.music_database import MusicDatabase
    with closing(db._get_connection()) as conn, conn:
        conn.execute("CREATE TABLE IF NOT EXISTS manual_metadata_files (path_key TEXT PRIMARY KEY, "
                     "file_path TEXT, album_title TEXT, album_artist TEXT)")
        conn.execute("INSERT INTO manual_metadata_files(path_key, file_path) VALUES(?,?)",
                     (MusicDatabase.manual_path_key(str(path)), str(path)))
        conn.execute("INSERT INTO repair_findings(job_id,finding_type,entity_type,entity_id,file_path,title,details_json) "
                     "VALUES('track_number_repair','track_number_mismatch','track','lib2:7',?,'Wrong number',"
                     "'{\"current_track_num\":3,\"correct_track_num\":7,\"total_tracks\":13,\"tag_ok\":false,\"disc_ok\":true}')",
                     (str(path),))
    observe(library, {**read_tag_snapshot(str(path)), 'title': 'Something the user typed'})
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT status FROM repair_findings WHERE finding_type='track_number_mismatch'"
                            ).fetchone()[0] == 'resolved'


def test_a_hand_tagged_album_gets_no_retag_findings(library):
    """third #1062 review G09-2: one hand-tagged file locked its album in
    3.6.1. the scan filed "Metadata issues" for the other files, and Apply
    wrote the studio tags over the release the user typed"""
    db, path, _ = library
    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 3})
    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM repair_findings WHERE status='pending'").fetchone()[0] == 1
        sibling = str(path.with_name('08 - Track 8.flac'))
        conn.execute("INSERT INTO lib2_track_files(track_id,path,format) VALUES(8,?,'flac')", (sibling,))
        # the user hand-tagged track 8's file
        from database.music_database import MusicDatabase
        conn.execute("CREATE TABLE IF NOT EXISTS manual_metadata_files (path_key TEXT PRIMARY KEY, "
                     "file_path TEXT, album_title TEXT, album_artist TEXT)")
        conn.execute("INSERT INTO manual_metadata_files(path_key, file_path) VALUES(?,?)",
                     (MusicDatabase.manual_path_key(sibling), sibling))
        conn.commit()

    observe(library, {**read_tag_snapshot(str(path)), 'track_number': 4})

    with closing(db._get_connection()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM repair_findings WHERE status='pending'").fetchone()[0] == 0
    from core.library2.retag import repair_field_protection
    assert repair_field_protection(db, str(path), {'title': 'Studio'}, track_id=7) == {}
