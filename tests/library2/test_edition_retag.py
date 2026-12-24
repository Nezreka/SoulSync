"""pinning an edition writes it into the files, after a preview.

the pin changed the database only, so the files kept the old release's
MusicBrainz id, numbers, disc count, date, label and barcode, and every media
server went on showing the old edition. real flac, mp3 and m4a files here:
the preview says what changes per file, the write changes exactly that, a
file that can't be placed surely stays as it is, and the run undoes."""

from __future__ import annotations

import hashlib
import os
from contextlib import closing
from types import SimpleNamespace

import pytest
from mutagen import File as MutagenFile

from core.library import read_only
from core.library2 import album_versions, edition_retag, tag_fill
from core.library2.schema import ensure_library_v2_schema
from core.tag_writer import read_tag_values, write_tag_fields
from tests.library2.test_api_routes import _wait_for_job, api  # noqa: F401 - fixture
from tests.library2.test_tag_fill import Db, _age, _audio

OLD_TAGS = {'MUSICBRAINZ_RELEASE_ID': 'mb-old', 'BARCODE': '0111', 'LABEL': 'Old Label',
            'CATALOGNUMBER': 'CAT-1', 'RELEASECOUNTRY': 'GB', 'MUSICBRAINZ_RELEASEGROUPID': 'rg-1',
            'year': '2011-03-01'}

#: the album on disk: deluxe numbering, one disc of 14
LOCAL = [  # (track id, title, number, recording id, format)
    (1, 'Intro', 1, 'rec-intro', 'flac'),
    (2, 'Song A', 2, 'rec-a', 'mp3'),
    (3, 'Song B', 3, None, 'm4a'),
    (4, 'Hidden Bonus', 4, None, 'flac'),
]


def mb_payload(**over):
    """the edition pinned: two discs, Song B moved to disc 2, no bonus track,
    no barcode and no catalogue number"""
    payload = {
        'id': 'mb-new', 'title': 'Album', 'date': '2016-04-29', 'country': 'US', 'status': 'Official',
        'release-group': {'id': 'rg-1', 'primary-type': 'Album', 'first-release-date': '2011-03-01'},
        'label-info': [{'label': {'name': 'New Label'}}],
        'media': [
            {'position': 1, 'format': 'CD', 'tracks': [
                {'id': 'rt-1', 'position': 1, 'title': 'Intro', 'length': 61000,
                 'recording': {'id': 'rec-intro', 'title': 'Intro'}},
                {'id': 'rt-2', 'position': 2, 'title': 'Song A', 'length': 200000,
                 'recording': {'id': 'rec-a', 'title': 'Song A'}},
                {'id': 'rt-3', 'position': 3, 'title': 'Interlude', 'length': 30000,
                 'recording': {'id': 'rec-x', 'title': 'Interlude'}}]},
            {'position': 2, 'format': 'CD', 'tracks': [
                {'id': 'rt-4', 'position': 1, 'title': 'Song B', 'length': 180000,
                 'recording': {'id': 'rec-b', 'title': 'Song B'}}]},
        ],
    }
    payload.update(over)
    return payload


def _settings(music, **over):
    base = {'metadata_enhancement.embed_album_art': False, 'soulseek.transfer_path': str(music)}
    base.update(over)
    return base


def _sha(path):
    return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def _build(tmp_path, monkeypatch, *, settings=None, local=LOCAL, pin=('musicbrainz', 'mb-new'),
           album_mb=None):
    music = tmp_path / 'music'
    folder = music / 'Artist' / 'Album'
    folder.mkdir(parents=True)
    paths = {}
    for track_id, title, number, recording, ext in local:
        path = _audio(folder / f'{number:02d} - {title}.{ext}')
        fields = {'title': title, 'artist': 'Artist', 'album_artist': 'Artist', 'album': 'Album',
                  'track_number': number, 'total_tracks': 14, 'disc_number': 1, 'total_discs': 1,
                  **OLD_TAGS}
        if recording:
            fields['MUSICBRAINZ_RECORDING_ID'] = recording
        assert write_tag_fields(str(path), fields)['success']
        _age(path)
        paths[track_id] = path
    values = settings if settings is not None else _settings(music)
    config = SimpleNamespace(get=lambda key, default=None: values.get(key, default), values=values)
    monkeypatch.setattr('core.metadata.common.get_config_manager', lambda: config)
    db = Db(str(tmp_path / 'library.db'))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        conn.execute("INSERT INTO lib2_artists(id,name) VALUES(1,'Artist')")
        conn.execute("INSERT INTO lib2_albums(id,primary_artist_id,title,year,musicbrainz_id,canonical_source,"
                     "canonical_album_id,canonical_locked,expected_track_count) VALUES(1,1,'Album',2011,?,?,?,1,14)",
                     (album_mb, *pin))
        conn.execute("INSERT INTO lib2_release_editions(id,release_group_id,is_default,musicbrainz_id,"
                     "track_count,disc_count,barcode) VALUES(1,1,1,?,14,1,NULL)",
                     (pin[1] if pin[0] == 'musicbrainz' else album_mb,))
        for track_id, title, number, recording, ext in local:
            conn.execute("INSERT INTO lib2_tracks(id,album_id,title,track_number,disc_number,musicbrainz_id,"
                         "duration) VALUES(?,1,?,?,1,?,NULL)", (track_id, title, number, recording))
            conn.execute("INSERT INTO lib2_track_files(id,track_id,path,format) VALUES(?,?,?,?)",
                         (track_id, track_id, str(paths[track_id]), ext))
            conn.execute("INSERT INTO lib2_recordings(id,title,musicbrainz_id) VALUES(?,?,?)",
                         (track_id, title, recording))
            conn.execute("INSERT INTO lib2_release_tracks(release_edition_id,recording_id,track_id,track_number,"
                         "disc_number) VALUES(1,?,?,?,1)", (track_id, track_id, number))
        conn.execute("CREATE TABLE manual_metadata_files(path_key TEXT PRIMARY KEY, file_path TEXT, "
                     "album_title TEXT, album_artist TEXT)")
    calls = []

    def fetch(source, release_id):
        calls.append((source, release_id))
        return edition_retag.release_from_musicbrainz(mb_payload()) if source == 'musicbrainz' else None

    return SimpleNamespace(db=db, paths=paths, folder=folder, music=music, config=config, fetch=fetch,
                           calls=calls)


@pytest.fixture(autouse=True)
def _clean_state():
    from core.library2 import locks
    locks.reset_for_tests()
    album_versions.clear_cache()
    saved = read_only.roots()
    yield
    read_only.set_roots(saved)
    locks.reset_for_tests()
    album_versions.clear_cache()


@pytest.fixture
def lib(tmp_path, monkeypatch):
    return _build(tmp_path, monkeypatch)


def tag(path, key):
    return read_tag_values(MutagenFile(str(path)), key)


def preview(lib, **kw):
    return edition_retag.plan(lib.db, 1, config=lib.config, fetch=lib.fetch, **kw)


def write(lib, result, tokens=None):
    return edition_retag.apply(lib.db, 1, release_token_=result['release_token'],
                               tokens=tokens if tokens is not None else [f['token'] for f in result['files']],
                               config=lib.config, fetch=lib.fetch)


# ── the preview ──────────────────────────────────────────────────────────────

def test_the_preview_says_what_changes_per_file_and_writes_nothing(lib):
    before = {tid: _sha(p) for tid, p in lib.paths.items()}
    result = preview(lib)
    by_track = {f['track_id']: f for f in result['files']}
    assert set(by_track) == {1, 2, 3}
    assert by_track[1]['matched_by'] == 'recording' and by_track[2]['matched_by'] == 'recording'
    assert by_track[3]['matched_by'] == 'title'
    intro = {c['key']: (c['before'], c['after']) for c in by_track[1]['changes']}
    assert intro['MUSICBRAINZ_RELEASE_ID'] == ('mb-old', 'mb-new')
    assert intro['total_tracks'] == ('14', '3') and intro['total_discs'] == ('1', '2')
    assert intro['year'] == ('2011-03-01', '2016-04-29')
    assert intro['LABEL'] == ('Old Label', 'New Label')
    assert intro['BARCODE'] == ('0111', '') and intro['CATALOGNUMBER'] == ('CAT-1', '')
    assert intro['MUSICBRAINZ_RELEASETRACKID'] == ('', 'rt-1')
    assert 'track_number' not in intro and 'disc_number' not in intro   # already 1 on disc 1
    assert 'MUSICBRAINZ_RELEASEGROUPID' not in intro                    # the same group
    song_b = {c['key']: c['after'] for c in by_track[3]['changes']}
    assert (song_b['track_number'], song_b['disc_number'], song_b['total_tracks']) == ('1', '2', '1')
    assert [u['track_id'] for u in result['unmatched']] == [4]
    assert result['owned'] == 4 and result['matched'] == 3
    assert {tid: _sha(p) for tid, p in lib.paths.items()} == before
    assert '_release' not in edition_retag.public_plan(result)


def test_a_version_not_pinned_yet_previews_against_that_release(lib):
    result = preview(lib, source='musicbrainz', release_id='mb-other')
    assert lib.calls == [('musicbrainz', 'mb-other')]
    assert result['release_id'] == 'mb-other'


def test_an_album_without_a_pin_or_tracklist_says_so(lib):
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_albums SET canonical_source=NULL, canonical_album_id=NULL")
    with pytest.raises(edition_retag.EditionRetagError, match='Pick a version'):
        preview(lib)
    with pytest.raises(edition_retag.EditionRetagError, match='tracklist'):
        preview(lib, source='spotify', release_id='sp-1')


# ── the write ────────────────────────────────────────────────────────────────

def test_the_write_puts_the_new_edition_in_every_format_and_leaves_the_unmatched_file(lib):
    bonus = _sha(lib.paths[4])
    result = preview(lib)
    out = write(lib, result)
    assert out['written'] == 3 and out['failed'] == 0, out
    for track_id in (1, 2, 3):
        path = lib.paths[track_id]
        assert tag(path, 'MUSICBRAINZ_RELEASE_ID') == ['mb-new'], path
        assert tag(path, 'LABEL') == ['New Label'], path
        assert tag(path, 'RELEASECOUNTRY') == ['US'], path
        assert tag(path, 'BARCODE') == [] and tag(path, 'CATALOGNUMBER') == [], path
        assert tag(path, 'year') == ['2016-04-29'], path
        assert tag(path, 'total_discs') == ['2'], path
    assert tag(lib.paths[3], 'track_number') == ['1'] and tag(lib.paths[3], 'disc_number') == ['2']
    assert tag(lib.paths[2], 'MUSICBRAINZ_RELEASETRACKID') == ['rt-2']
    # the other tags are the file's own
    assert tag(lib.paths[2], 'title') == ['Song A'] and tag(lib.paths[2], 'album') == ['Album']
    assert _sha(lib.paths[4]) == bonus
    assert [u['track_id'] for u in out['unmatched']] == [4]
    assert out['track_ids'] == [1, 2, 3]


def test_navidrome_finds_files_that_just_moved_before_they_change(lib, monkeypatch):
    """#2978: asked once, for every file, while the old tags are still in them"""
    from core.library import server_look
    asked, said = [], []

    def before_tags(paths, say, stop):
        say('Waiting')
        asked.append((sorted(str(p) for p in paths), tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID'), stop()))

    monkeypatch.setattr(server_look, 'before_tags', before_tags)
    result = preview(lib)
    edition_retag.apply(lib.db, 1, release_token_=result['release_token'],
                        tokens=[f['token'] for f in result['files']], config=lib.config,
                        fetch=lib.fetch, should_stop=lambda: False, say=said.append)
    assert asked == [(sorted(str(lib.paths[t]) for t in (1, 2, 3)), ['mb-old'], False)]
    assert said == ['Waiting']
    assert tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID') == ['mb-new']


def test_the_database_follows_so_the_tag_check_agrees(lib):
    write(lib, preview(lib))
    with closing(lib.db._get_connection()) as conn:
        positions = {r[0]: (r[1], r[2]) for r in conn.execute(
            "SELECT track_id, track_number, disc_number FROM lib2_release_tracks WHERE release_edition_id=1")}
        edition = conn.execute("SELECT track_count, disc_count, release_date, label, country, barcode "
                               "FROM lib2_release_editions WHERE id=1").fetchone()
        numbers = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT id, track_number, disc_number FROM lib2_tracks")}
    assert positions[3] == (1, 2) and positions[1] == (1, 1)
    assert positions[4] == (4, 1)          # not on this version: left where it was
    assert tuple(edition) == (4, 2, '2016-04-29', 'New Label', 'US', None)
    assert numbers[3] == (1, 2)
    # nothing left to change
    again = preview(lib)
    assert again['files'] == [] and again['unchanged'] == 3


def test_every_write_is_kept_and_the_run_undoes(lib):
    out = write(lib, preview(lib))
    with closing(lib.db._get_connection()) as conn:
        tag_fill.ensure_schema(conn)
        rows = [tag_fill._row_dict(r) for r in conn.execute("SELECT * FROM lib2_tag_fills ORDER BY id")]
    assert {r['source'] for r in rows} == {'edition'} and len(rows) == 3
    assert {r['batch_id'] for r in rows} == {out['batch_id']}
    undone = tag_fill.undo_batch(lib.db, out['batch_id'], lib.config)
    assert undone['files'] == 3 and undone['failed'] == 0, undone
    for track_id, (_tid, _title, number, _rec, _ext) in zip((1, 2, 3), LOCAL[:3]):
        path = lib.paths[track_id]
        assert tag(path, 'MUSICBRAINZ_RELEASE_ID') == ['mb-old'], path
        assert tag(path, 'BARCODE') == ['0111'] and tag(path, 'CATALOGNUMBER') == ['CAT-1'], path
        assert tag(path, 'LABEL') == ['Old Label'] and tag(path, 'RELEASECOUNTRY') == ['GB'], path
        assert tag(path, 'year') == ['2011-03-01'], path
        assert tag(path, 'track_number') == [str(number)] and tag(path, 'disc_number') == ['1'], path
        assert tag(path, 'total_tracks') == ['14'] and tag(path, 'total_discs') == ['1'], path
        assert tag(path, 'MUSICBRAINZ_RELEASETRACKID') == [], path


# ── the guards ───────────────────────────────────────────────────────────────

def test_a_read_only_folder_is_skipped_and_said(lib):
    read_only.set_roots([str(lib.folder)])
    result = preview(lib)
    assert result['files'] == []
    assert {s['reason'] for s in result['skipped']} == {'read_only'}
    assert 'read-only' in result['skipped'][0]['why']


def test_a_folder_that_turns_read_only_after_the_preview_is_not_written(lib):
    before = {tid: _sha(p) for tid, p in lib.paths.items()}
    result = preview(lib)
    read_only.set_roots([str(lib.folder)])
    out = write(lib, result)
    assert out['written'] == 0 and {s['reason'] for s in out['skipped']} == {'read_only'}
    assert {tid: _sha(p) for tid, p in lib.paths.items()} == before


def test_a_file_outside_the_library_is_never_touched(tmp_path, monkeypatch):
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    lib = _build(tmp_path, monkeypatch, settings=_settings(elsewhere))
    result = preview(lib)
    assert result['files'] == [] and {s['reason'] for s in result['skipped']} == {'outside_library'}


def test_a_download_folder_inside_the_library_is_left_to_its_owner(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch, settings=_settings(tmp_path / 'music',
                                                           **{'soulseek.download_path': str(tmp_path / 'music' / 'Artist')}))
    result = preview(lib)
    assert result['files'] == [] and {s['reason'] for s in result['skipped']} == {'in_progress'}


def test_a_hand_tagged_file_stays_yours(lib):
    from database.music_database import MusicDatabase
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("INSERT INTO manual_metadata_files(path_key, file_path) VALUES(?,?)",
                     (MusicDatabase.manual_path_key(str(lib.paths[2])), str(lib.paths[2])))
    result = preview(lib)
    # one hand-tagged file locks the album, as 3.6.1 did
    assert result['files'] == [] and result['hand_tagged']
    assert {s['reason'] for s in result['skipped']} == {'hand_tagged'}


def test_a_file_held_by_another_writer_is_skipped(lib):
    from core.metadata.common import get_file_lock
    result = preview(lib)
    path = str(lib.paths[1])
    # another writer is another thread: the file lock is reentrant, so the
    # thread that holds it may write on
    import threading
    held, done = threading.Event(), threading.Event()

    def other_writer():
        with get_file_lock(path):
            held.set()
            done.wait(30)

    holder = threading.Thread(target=other_writer)
    holder.start()
    held.wait(30)
    try:
        out = write(lib, result)
    finally:
        done.set()
        holder.join(30)
    assert out['written'] == 2
    assert [s['reason'] for s in out['skipped'] if s['track_id'] == 1] == ['in_progress']
    assert tag(path, 'MUSICBRAINZ_RELEASE_ID') == ['mb-old']


def test_a_file_that_changed_since_the_preview_is_not_written(lib):
    result = preview(lib)
    assert write_tag_fields(str(lib.paths[2]), {'LABEL': 'Someone Else'})['success']
    out = write(lib, result)
    assert out['written'] == 2
    assert [s['reason'] for s in out['skipped'] if s['track_id'] == 2] == ['changed']
    assert tag(lib.paths[2], 'LABEL') == ['Someone Else']


def test_only_the_confirmed_files_are_written(lib):
    result = preview(lib)
    first = next(f for f in result['files'] if f['track_id'] == 1)
    out = write(lib, result, tokens=[first['token']])
    assert out['written'] == 1 and out['track_ids'] == [1]
    assert tag(lib.paths[2], 'MUSICBRAINZ_RELEASE_ID') == ['mb-old']


def test_a_release_that_changed_since_the_preview_writes_nothing(lib):
    result = preview(lib)
    album_versions.clear_cache()
    lib.fetch = lambda s, r: edition_retag.release_from_musicbrainz(mb_payload(date='2017-01-01'))
    with pytest.raises(edition_retag.EditionRetagError, match='changed since the preview'):
        write(lib, result)
    assert tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID') == ['mb-old']


def test_a_hand_set_number_and_year_stay(lib):
    with closing(lib.db._get_connection()) as conn, conn:
        conn.executemany("INSERT INTO lib2_metadata_overrides(entity_type,entity_id,field_name,value_json,profile_id)"
                         " VALUES(?,?,?,?,1)", [('track', 3, 'track_number', '3'),
                                                ('release_group', 1, 'year', '2011')])
    result = preview(lib)
    song_b = {c['key'] for c in next(f for f in result['files'] if f['track_id'] == 3)['changes']}
    assert 'track_number' not in song_b and 'year' not in song_b and 'disc_number' in song_b
    assert {'hand_set_numbers', 'hand_set_year'} <= set(result['notes'])


# ── never by position alone ──────────────────────────────────────────────────

def _target(number, title, recording=None, disc=1, length=None):
    return {'id': f't{number}', 'title': title, 'track_number': number, 'disc_number': disc,
            'duration_ms': length, 'recording_id': recording, 'isrcs': []}


def _local(track_id, title, number, recording=None, disc=1, duration=None):
    return {'id': track_id, 'title': title, 'track_number': number, 'disc_number': disc,
            'duration': duration, 'recording_id': recording, 'isrcs': []}


def test_a_place_alone_never_matches():
    placed, reasons = edition_retag.match_tracks(
        [_local(1, 'Track 2', 2), _local(2, 'Lost Stars', 3)],
        [_target(2, 'Maps'), _target(3, 'Sugar')])
    assert placed == {} and set(reasons) == {1, 2}


def test_the_recording_wins_over_the_place_and_a_different_recording_is_left_alone():
    placed, reasons = edition_retag.match_tracks(
        [_local(1, 'Song', 5, recording='rec-1'), _local(2, 'Other', 1, recording='rec-old')],
        [_target(1, 'Other', recording='rec-remaster'), _target(9, 'Song', recording='rec-1')])
    assert placed == {1: (1, 'recording')}
    assert 'different recording' in reasons[2]


def test_place_and_title_together_and_a_length_that_is_another_song():
    placed, _ = edition_retag.match_tracks(
        [_local(1, 'Song (feat. Guest)', 3, duration=200000), _local(2, 'Same', 4, duration=100000)],
        [_target(3, 'Song', length=201000), _target(4, 'Same', length=400000)])
    assert placed == {1: (0, 'position')}


def test_a_title_two_tracks_share_is_not_a_match():
    placed, _ = edition_retag.match_tracks(
        [_local(1, 'Intro', 9)], [_target(1, 'Intro'), _target(1, 'Intro', disc=2)])
    assert placed == {}


# ── another source's edition ─────────────────────────────────────────────────

def _spotify(lib):
    tracks = [{'id': 'sp-t1', 'name': 'Intro', 'track_number': 1, 'disc_number': 1},
              {'id': 'sp-t2', 'name': 'Song A', 'track_number': 2, 'disc_number': 1},
              {'id': 'sp-t3', 'name': 'Song B', 'track_number': 3, 'disc_number': 1}]
    lib.fetch = lambda s, r: edition_retag.release_from_tracklist(s, r, tracks, {'date': '2016-04-29'})


def test_a_spotify_edition_writes_its_album_id_and_drops_a_pressing_nothing_points_at(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch, pin=('spotify', 'sp-new'))
    _spotify(lib)
    out = write(lib, preview(lib))
    assert out['written'] == 3
    path = lib.paths[1]
    assert tag(path, 'SPOTIFY_ALBUM_ID') == ['sp-new']
    assert tag(path, 'MUSICBRAINZ_RELEASE_ID') == [] and tag(path, 'BARCODE') == []
    assert tag(path, 'MUSICBRAINZ_RELEASEGROUPID') == ['rg-1']   # the same album on every edition
    assert tag(path, 'total_tracks') == ['3']


def test_a_spotify_edition_keeps_the_musicbrainz_release_the_library_still_links(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch, pin=('spotify', 'sp-new'), album_mb='mb-old')
    _spotify(lib)
    result = preview(lib)
    assert 'musicbrainz_kept' in result['notes']
    write(lib, result)
    assert tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID') == ['mb-old']
    assert tag(lib.paths[1], 'BARCODE') == ['0111']


def test_a_release_with_no_first_release_date_leaves_the_files_original_date(tmp_path, monkeypatch):
    """the original date belongs to the album on every edition: a release group
    with no first-release-date on MusicBrainz says nothing about it, so the date
    the file has stays. one that has a date still replaces it"""
    lib = _build(tmp_path, monkeypatch)
    for path in lib.paths.values():
        assert write_tag_fields(str(path), {'ORIGINALDATE': '2011-03-01', 'ORIGINALYEAR': '2011'})['success']
    bare = mb_payload()
    bare['release-group'] = {'id': 'rg-1', 'primary-type': 'Album'}
    lib.fetch = lambda s, r: edition_retag.release_from_musicbrainz(bare) if s == 'musicbrainz' else None
    write(lib, preview(lib))
    assert tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID') == ['mb-new']
    assert tag(lib.paths[1], 'ORIGINALDATE') == ['2011-03-01'] and tag(lib.paths[1], 'ORIGINALYEAR') == ['2011']
    assert tag(lib.paths[1], 'BARCODE') == []   # a pressing tag the release lacks still comes out


def test_a_release_with_a_first_release_date_writes_it(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch)
    assert write_tag_fields(str(lib.paths[1]), {'ORIGINALDATE': '1999', 'ORIGINALYEAR': '1999'})['success']
    write(lib, preview(lib))
    assert tag(lib.paths[1], 'ORIGINALDATE') == ['2011-03-01'] and tag(lib.paths[1], 'ORIGINALYEAR') == ['2011']


def test_a_release_tag_switched_off_in_settings_is_not_touched(tmp_path, monkeypatch):
    lib = _build(tmp_path, monkeypatch, settings=None)
    lib.config.values['musicbrainz.tags.barcode'] = False
    lib.config.values['musicbrainz.tags.label'] = False
    write(lib, preview(lib))
    assert tag(lib.paths[1], 'BARCODE') == ['0111'] and tag(lib.paths[1], 'LABEL') == ['Old Label']
    assert tag(lib.paths[1], 'MUSICBRAINZ_RELEASE_ID') == ['mb-new']


# ── the tag writer ───────────────────────────────────────────────────────────

def test_the_writer_clears_release_tags_in_the_same_save_and_undo_puts_several_back(lib):
    path = str(lib.paths[1])
    assert write_tag_fields(path, {'LABEL': ['One', 'Two']})['success']
    assert tag(path, 'LABEL') == ['One', 'Two']
    result = write_tag_fields(path, {'MUSICBRAINZ_RELEASE_ID': 'x'}, clear=['LABEL', 'BARCODE', 'genre_x'])
    assert result['success'] and 'LABEL' in result['written_fields']
    assert tag(path, 'LABEL') == [] and tag(path, 'BARCODE') == [] and tag(path, 'MUSICBRAINZ_RELEASE_ID') == ['x']


# ── the routes ───────────────────────────────────────────────────────────────


def test_routes_preview_then_write_in_the_background_and_tell_the_server(api, monkeypatch):  # noqa: F811
    client, db, ids = api
    album = ids['views']
    seen = {}

    def fake_plan(database, album_id, *, source=None, release_id=None, **_kw):
        seen['plan'] = (album_id, source, release_id)
        return {'album_id': album_id, 'release_token': 'r1', 'files': [{'token': 'f1'}], '_release': {}}

    def fake_apply(database, album_id, *, release_token_, tokens, progress=None, **_kw):
        seen['apply'] = (album_id, release_token_, list(tokens))
        progress(1, 1)
        return {'success': True, 'written': 1, 'track_ids': [7], 'batch_id': 'edition:1'}

    monkeypatch.setattr(edition_retag, 'plan', fake_plan)
    monkeypatch.setattr(edition_retag, 'apply', fake_apply)
    monkeypatch.setattr('core.library2.server_tag_sync.sync_tracks_to_server',
                        lambda database, track_ids: {'server': 'jellyfin', 'synced': len(track_ids)})

    preview_reply = client.post(f'/api/library/v2/albums/{album}/edition-retag/preview',
                                json={'source': 'musicbrainz', 'release_id': 'mb-new'}).get_json()
    assert preview_reply['success'] and preview_reply['release_token'] == 'r1'
    assert '_release' not in preview_reply
    assert seen['plan'] == (album, 'musicbrainz', 'mb-new')

    assert client.post(f'/api/library/v2/albums/{album}/edition-retag/preview',
                       json={'source': 'musicbrainz'}).status_code == 400
    assert client.post(f'/api/library/v2/albums/{album}/edition-retag',
                       json={'release_token': 'r1', 'tokens': []}).status_code == 400

    started = client.post(f'/api/library/v2/albums/{album}/edition-retag',
                          json={'release_token': 'r1', 'tokens': ['f1']}).get_json()
    assert started['success'] and started['job_id']
    state = _wait_for_job(client, started['job_id'])
    assert state['error'] is None and state['kind'] == 'retag'
    assert state['result']['written'] == 1 and state['result']['server_sync']['synced'] == 1
    assert seen['apply'] == (album, 'r1', ['f1'])


def test_routes_say_why_and_only_the_admin_writes(api, monkeypatch):  # noqa: F811
    client, db, ids = api

    def refuse(*_a, **_kw):
        raise edition_retag.EditionRetagError('Pick a version for this album first')

    monkeypatch.setattr(edition_retag, 'plan', refuse)
    reply = client.post(f"/api/library/v2/albums/{ids['views']}/edition-retag/preview", json={})
    assert reply.status_code == 400 and 'Pick a version' in reply.get_json()['error']
    db.active_profile = 7
    assert client.post(f"/api/library/v2/albums/{ids['views']}/edition-retag",
                       json={'release_token': 'r', 'tokens': ['t']}).status_code == 403


def test_a_file_in_the_recycle_bin_is_left_there(lib):
    bin_dir = lib.music / '.deleted'
    bin_dir.mkdir()
    moved = bin_dir / lib.paths[1].name
    os.replace(lib.paths[1], moved)
    with closing(lib.db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_track_files SET path=? WHERE id=1", (str(moved),))
    result = preview(lib)
    assert [s['reason'] for s in result['skipped'] if s['track_id'] == 1] == ['recycled']
    assert 1 not in {f['track_id'] for f in result['files']}
