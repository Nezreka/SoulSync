"""release picks, round two of the review: real audio files through the real
simple import branch, the re-entry guards, album grabs (one file per track,
discs, a discography), the as-is guards, the seeding claim and free space.

only the fingerprint backend and the activity feed are faked here; the
copy, the staging folder, the destination, the tag writes and the move are
the production code."""

from __future__ import annotations

import asyncio
import shutil

import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from mutagen import File as MutagenFile

from core.downloads import post_processing as pp
from core.downloads import release_pick as rp
from core.downloads.release_import import read_release_file
from core.runtime_state import download_batches, download_tasks, matched_downloads_context, tasks_lock

FIXTURES = Path(__file__).resolve().parent.parent / 'fixtures' / 'audio'


def _audio(path: Path, *, ext='flac', **tags) -> Path:
    """a real, decodable audio file; tagged with exactly ``tags``"""
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURES / f'silence.{ext}', path)
    audio = MutagenFile(str(path), easy=True)
    if audio.tags is None:
        audio.add_tags()
    audio.delete()
    audio = MutagenFile(str(path), easy=True)
    if audio.tags is None:
        audio.add_tags()
    for key, value in tags.items():
        audio[key] = [str(value)]
    audio.save()
    # metadata padding: the import's integrity guard refuses a file under 10 KB
    MutagenFile(str(path)).save(padding=lambda _info: 16384)
    return path


def _tags(path: Path) -> dict:
    audio = MutagenFile(str(path), easy=True)
    return {k: v[0] for k, v in (audio.tags or {}).items()}


def _plain_context(username='torrent', *, artist='Artist', album='Album'):
    ctx = {
        'search_result': {'username': username, 'filename': 'tok||Artist - Album (2020) [FLAC]',
                          'is_simple_download': True},
        'profile_id': 1, 'batch_id': 'b-1', 'task_id': 't-1',
    }
    ctx[rp.RELEASE_PICK_KEY] = rp.release_pick_plan(None, release_artist=artist, release_album=album)
    return ctx


def _album_context(tracks, *, album='Album', username='torrent'):
    ctx = _plain_context(username)
    ctx[rp.RELEASE_PICK_KEY] = rp.release_pick_plan(
        {'album_id': 5}, album_tracks=tracks, album_name=album, release_artist='Artist', release_album=album)
    return ctx


def _track(track_id, title, number, disc=1, album='Album'):
    return {'track_id': track_id, 'album_id': 5, 'track_title': title, 'track_number': number,
            'disc_number': disc, 'artist_name': 'Artist', 'album_name': album, 'duration_ms': 0}


@pytest.fixture
def task():
    with tasks_lock:
        download_tasks['t-1'] = {'status': 'post_processing', 'username': 'torrent', 'track_info': {},
                                 'filename': 'tok||Artist - Album (2020) [FLAC]'}
    yield download_tasks['t-1']
    with tasks_lock:
        download_tasks.pop('t-1', None)


# ---------------------------------------------------------------------------
# the real simple branch: destination, tags, collisions
# ---------------------------------------------------------------------------

@pytest.fixture
def real(tmp_path, monkeypatch):
    """the production import of a simple download, into a temp library"""
    import core.acoustid_verification as acoustid
    import core.imports.pipeline as pipeline
    import core.runtime_state as runtime_state
    from core.settings import config_manager

    library = tmp_path / 'Library'
    settings = {
        'soulseek.transfer_path': str(library), 'soulseek.download_path': str(tmp_path / 'Downloads'),
        'active_media_server': 'soulsync', 'post_processing.verify_flac_decode': False,
        'post_processing.replaygain_enabled': False, 'lossy_copy.enabled': False,
    }
    monkeypatch.setattr(config_manager, 'get', lambda key, default=None: settings.get(key, default))
    monkeypatch.setattr(config_manager, 'get_active_media_server', lambda: 'soulsync')
    monkeypatch.setattr(pipeline.time, 'sleep', lambda s: None)

    class _NoFingerprints:
        def quick_check_available(self):
            return False, 'no fingerprint backend in tests'

    monkeypatch.setattr(acoustid, 'AcoustIDVerification', _NoFingerprints)
    monkeypatch.setattr(pipeline, 'record_library_history_download', lambda *a, **k: None)
    monkeypatch.setattr(pipeline, 'check_and_remove_from_wishlist', lambda *a, **k: None)
    monkeypatch.setattr(pipeline, 'record_download_provenance', lambda *a, **k: None)
    feed = []
    monkeypatch.setattr(pipeline, 'add_activity_item', lambda *a, **k: feed.append(('pipeline',) + a))
    monkeypatch.setattr(runtime_state, 'add_activity_item', lambda *a, **k: feed.append(('release',) + a))
    engine = SimpleNamespace(emit=lambda *a, **k: None, is_event_action_enabled=lambda *a: False)
    runtime = pipeline.build_import_pipeline_runtime(automation_engine=engine)
    completed = []
    deps = SimpleNamespace(
        process_release_file=lambda key, ctx, path: pipeline.post_process_matched_download(key, ctx, path, runtime),
        docker_resolve_path=lambda p: p, download_orchestrator=None,
        mark_task_completed=lambda task_id, _info: download_tasks[task_id].update(status='completed'),
        on_download_completed=lambda *a: completed.append(a),
    )
    return SimpleNamespace(library=library, client=tmp_path / 'client', deps=deps, feed=feed, completed=completed)


def _finish(env, ctx, files, task_id='t-1', download_id='dl-1'):
    return pp._finish_whole_release_pick(task_id, 'b-1', download_tasks[task_id], 'torrent::tok', ctx,
                                         [str(f) for f in files], str(env.library), env.deps, download_id)


def test_a_plain_pick_lands_under_artist_and_album_with_its_gaps_filled(real, task):
    rel = real.client / 'Artist - Album (2020) [FLAC]'
    one = _audio(rel / '01 - One.flac', title='One', artist='Tagged Artist', albumartist='Tagged Artist',
                 album='Album', tracknumber=1)
    two = _audio(rel / '02 - Two.flac')        # no tags at all
    assert _finish(real, _plain_context(), [one, two]) is True

    folder = real.library / 'Tagged Artist' / 'Album'
    assert sorted(p.name for p in folder.iterdir()) == ['01 - One.flac', '02 - Two.flac']
    assert not list(real.library.glob('*.flac'))                       # nothing loose at the root
    # a real tag is never replaced; an untagged file of the album gets its
    # title from the name (no track number) and the album's artist
    assert _tags(folder / '01 - One.flac')['title'] == 'One'
    filled = _tags(folder / '02 - Two.flac')
    assert filled['title'] == 'Two' and filled['album'] == 'Album' and filled['artist'] == 'Tagged Artist'
    # the originals keep seeding; staging holds nothing afterwards
    assert one.exists() and two.exists()
    staging = real.library / '.soulsync_atomic_staging' / '.release-copies'
    assert not staging.exists() or not list(staging.rglob('*'))
    assert task['status'] == 'completed' and task['release_summary'] == 'imported 2 of 2'
    assert task['release_partial'] is False and task[rp.DONE_KEY] is True
    # one feed item for the release, none per file
    assert [f for f in real.feed if f[0] == 'pipeline'] == []
    assert [f[2] for f in real.feed if f[0] == 'release'] == ['Release Imported']


def test_a_different_file_already_there_is_never_replaced(real, task):
    existing = _audio(real.library / 'Artist' / 'Album' / '01 - One.flac', ext='flac', title='Mine')
    existing.write_bytes(existing.read_bytes() + b'\0' * 512)            # a different size: a different file
    before = existing.read_bytes()
    rel = real.client / 'R'
    one = _audio(rel / '01 - One.flac', title='One', artist='Artist', album='Album')
    _finish(real, _plain_context(), [one])
    assert existing.read_bytes() == before
    names = sorted(p.name for p in (real.library / 'Artist' / 'Album').iterdir())
    assert names == ['01 - One (2).flac', '01 - One.flac']


def test_a_discography_lands_as_its_albums_under_their_own_artists(real, task):
    rel = real.client / 'Various - Collection'
    a = _audio(rel / 'X' / '01 a.flac', title='A', artist='Artist A', album='Album X')
    b = _audio(rel / 'Y' / '01 b.mp3', ext='mp3', title='B', artist='Artist B', album='Album Y')
    c = _audio(rel / 'Z (2001) [FLAC]' / '03 - Cee.flac')     # untagged: its folder is its album
    d = _audio(rel / 'Artist D - Album W (1999)' / 'CD2' / '01 - Dee.flac')   # a disc folder: the album above
    _finish(real, _plain_context(artist='Various'), [a, b, c, d])
    assert (real.library / 'Artist A' / 'Album X' / '01 a.flac').exists()
    assert (real.library / 'Artist B' / 'Album Y' / '01 b.mp3').exists()
    assert (real.library / 'Various' / 'Z' / '03 - Cee.flac').exists()
    assert _tags(real.library / 'Various' / 'Z' / '03 - Cee.flac')['title'] == 'Cee'
    assert (real.library / 'Artist D' / 'Album W' / '01 - Dee.flac').exists()


def test_a_cue_image_is_skipped_with_its_reason_and_the_rest_import(real, task):
    rel = real.client / 'R'
    image = _audio(rel / 'Album.flac')
    (rel / 'Album.cue').write_text('FILE "Album.flac" WAVE\n')
    single = _audio(rel / 'Bonus' / 'bonus.flac', title='Bonus', artist='Artist', album='Bonus')
    _finish(real, _plain_context(), [image, single])
    assert task['status'] == 'completed' and task['release_partial'] is True
    assert 'Album.flac: a whole-disc image with a .cue sheet' in task['release_summary']
    assert not (real.library / 'Artist' / 'Album' / 'Album.flac').exists()


def test_a_release_too_big_for_as_is_is_refused_with_a_note(real, task, monkeypatch):
    monkeypatch.setattr(rp, 'MAX_AS_IS_FILES', 2)
    rel = real.client / 'Big'
    files = [_audio(rel / f'0{i} t.flac', title=f'T{i}', artist='A', album='B') for i in range(1, 4)]
    _finish(real, _plain_context(), files)
    assert task['status'] == 'failed' and 'too big for an as-is pick (3 songs)' in task['error_message']
    assert not real.library.exists() or not list(real.library.rglob('*.flac'))


def test_no_room_on_the_library_drive_copies_nothing(real, task, monkeypatch):
    monkeypatch.setattr(rp.shutil, 'disk_usage', lambda p: SimpleNamespace(total=1, used=1, free=1024))
    one = _audio(real.client / 'R' / '01.flac', title='One', artist='A', album='B')
    _finish(real, _plain_context(), [one])
    assert task['status'] == 'failed' and 'not enough free space' in task['error_message']
    assert not real.library.exists() or not list(real.library.rglob('*.flac'))


# ---------------------------------------------------------------------------
# re-entry: a settled release is never post-processed again
# ---------------------------------------------------------------------------

def _settled(status='failed'):
    return {'status': status, 'username': 'torrent', 'filename': 'tok||R', 'download_id': 'dl-1',
            'track_info': {'name': 'R'}, 'track_index': 0, 'status_change_time': time.time(),
            'error_message': 'Not imported: the real reason', rp.DONE_KEY: True}


@pytest.fixture
def batch():
    with tasks_lock:
        download_tasks['t-r'] = _settled()
        download_batches['b-r'] = {'queue': ['t-r'], 'queue_index': 1, 'active_count': 0,
                                   'max_concurrent': 3, 'phase': 'downloading', 'analysis_results': []}
    yield download_tasks['t-r']
    with tasks_lock:
        download_tasks.pop('t-r', None)
        download_batches.pop('b-r', None)


def _status_deps(submitted):
    from core.downloads import status as status_mod

    orch = MagicMock()

    async def _status(_download_id):
        return SimpleNamespace(id='dl-1', state='Completed, Succeeded', progress=100, error_message=None)

    orch.get_download_status = _status
    cfg = MagicMock()
    cfg.get = lambda key, default=None: 99999 if key == 'soulseek.download_timeout' else default
    return status_mod.StatusDeps(
        config_manager=cfg, docker_resolve_path=lambda p: p, find_completed_file=lambda *a, **k: (None, None),
        make_context_key=lambda u, f: f'{u}::{f}', submit_post_processing=lambda *a: submitted.append(a),
        get_cached_transfer_data=lambda: {}, download_orchestrator=orch,
        run_async=lambda coro: asyncio.new_event_loop().run_until_complete(coro),
        on_download_completed=lambda *a: None)


@pytest.mark.parametrize('settled', [True, False])
def test_the_status_poll_never_resubmits_a_settled_release(batch, settled):
    from core.downloads import status as status_mod
    if not settled:
        batch.pop(rp.DONE_KEY)              # the control: without the mark it IS resubmitted
    submitted = []
    status_mod.build_batch_status_data('b-r', download_batches['b-r'], {}, _status_deps(submitted))
    if settled:
        assert submitted == [] and batch['status'] == 'failed'
        assert batch['error_message'] == 'Not imported: the real reason'
    else:
        assert submitted == [('t-r', 'b-r')]


@pytest.mark.parametrize('settled', [True, False])
def test_the_monitor_never_recovers_a_settled_release(batch, settled, monkeypatch):
    from core.downloads import monitor as dm
    if not settled:
        batch.pop(rp.DONE_KEY)
    submitted = []
    monkeypatch.setattr(dm, '_run_post_processing_worker', lambda *a: submitted.append(a))
    monkeypatch.setattr(dm, '_on_download_completed', lambda *a, **k: None)
    monkeypatch.setattr(dm, '_make_context_key', lambda u, f: f'{u}::{f}')
    monkeypatch.setattr(dm, '_orphaned_download_keys', set())

    class _Now:
        def submit(self, fn, *a, **k):
            fn(*a, **k)

    monkeypatch.setattr(dm, 'post_processing_executor', _Now(), raising=False)
    monkeypatch.setattr(dm, 'missing_download_executor', _Now())
    monitor = dm.WebUIDownloadMonitor()
    monitor.monitored_batches = {'b-r'}
    monitor.monitoring = True
    monkeypatch.setattr(monitor, '_get_live_transfers', lambda: {
        dm._download_id_key('dl-1'): {'state': 'Completed, Succeeded', 'size': 0, 'bytesTransferred': 0}})
    monitor._check_all_downloads()
    if settled:
        assert submitted == [] and batch['status'] == 'failed'
    else:
        assert submitted and batch['status'] == 'post_processing'


def test_the_worker_skips_a_settled_release(batch):
    deps = MagicMock()
    batch['status'] = 'post_processing'
    pp.run_post_processing_worker('t-r', 'b-r', deps)
    assert batch['error_message'] == 'Not imported: the real reason'
    assert not deps.mark_task_completed.called and not deps.on_download_completed.called


# ---------------------------------------------------------------------------
# album grabs: one file per track, discs, a discography's other albums
# ---------------------------------------------------------------------------

class _Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, key, ctx, path):
        self.calls.append((ctx['lib2_entity']['track_id'], Path(path).name))
        Path(path).unlink()
        ctx['_pipeline_import_succeeded'] = True


def _copy_into(staging):
    return lambda src, _dir: pp._copy_release_audio_to_transfer(src, str(staging))


def test_a_flac_and_mp3_release_imports_each_track_once_the_flac(tmp_path):
    rel = tmp_path / 'client' / 'Artist - Album'
    files = [
        _audio(rel / 'FLAC' / '01 Intro.flac', title='Intro', album='Album', tracknumber=1),
        _audio(rel / 'MP3' / '01 Intro.mp3', ext='mp3', title='Intro', album='Album', tracknumber=1),
        _audio(rel / 'FLAC' / '02 Song.flac', title='Song', album='Album', tracknumber=2),
        _audio(rel / 'MP3' / '02 Song.mp3', ext='mp3', title='Song', album='Album', tracknumber=2),
    ]
    rec = _Recorder()
    result = rp.import_whole_release('k', _album_context([_track(1, 'Intro', 1), _track(2, 'Song', 2)]),
                                     [str(f) for f in files], str(tmp_path / 'lib'),
                                     process_file=rec, copy_file=_copy_into(tmp_path / 'lib'),
                                     read_file=read_release_file)
    assert sorted(rec.calls) == [(1, '01 Intro.flac'), (2, '02 Song.flac')]
    assert result.imported == 2 and not result.failed
    assert sorted(n for n, _ in result.left_out) == ['01 Intro.mp3', '02 Song.mp3']
    assert all(why.startswith('another copy of') for _, why in result.left_out)


def test_the_disc_tells_two_same_named_tracks_apart(tmp_path):
    rel = tmp_path / 'client' / 'R'
    files = [_audio(rel / 'CD1' / '01 Intro.flac', title='Intro', album='Album', tracknumber=1, discnumber=1),
             _audio(rel / 'CD2' / '01 Intro.flac', title='Intro', album='Album', tracknumber=1, discnumber=2)]
    rec = _Recorder()
    rp.import_whole_release('k', _album_context([_track(1, 'Intro', 1, 1), _track(2, 'Intro', 1, 2)]),
                            [str(f) for f in files], str(tmp_path / 'lib'), process_file=rec,
                            copy_file=_copy_into(tmp_path / 'lib'), read_file=read_release_file)
    assert sorted(t for t, _ in rec.calls) == [1, 2]


def test_another_album_of_a_discography_never_maps_onto_this_one(tmp_path):
    rel = tmp_path / 'client' / 'Artist - Discography'
    files = [_audio(rel / 'Album' / '01 Intro.flac', title='Intro', album='Album'),
             _audio(rel / 'Other' / '01 Intro.flac', title='Intro', album='Other Album'),
             _audio(rel / 'Live At X' / '01 Intro.flac')]     # untagged, not this album's folder
    rec = _Recorder()
    result = rp.import_whole_release('k', _album_context([_track(1, 'Intro', 1)]),
                                     [str(f) for f in files], str(tmp_path / 'lib'), process_file=rec,
                                     copy_file=_copy_into(tmp_path / 'lib'), read_file=read_release_file)
    assert rec.calls == [(1, '01 Intro.flac')] and result.imported == 1
    reasons = sorted(why for _, why in result.left_out)
    assert reasons == ['from another album (Other Album)', 'in another folder (Live At X)']


def test_usenet_keeps_a_job_whose_album_grab_left_files_out(tmp_path, monkeypatch):
    with tasks_lock:
        download_tasks['t-u'] = t = {'status': 'post_processing', 'username': 'usenet', 'track_info': {},
                                     'filename': 'nzb||R'}
    removed = []
    monkeypatch.setattr(pp, '_remove_imported_usenet_job', removed.append)
    import core.runtime_state as runtime_state
    monkeypatch.setattr(runtime_state, 'add_activity_item', lambda *a, **k: None)
    try:
        rel = tmp_path / 'client' / 'R'
        files = [_audio(rel / '01 Intro.flac', title='Intro', album='Album'),
                 _audio(rel / '99 Bonus.flac', title='Bonus Remix', album='Album')]
        deps = SimpleNamespace(process_release_file=_Recorder(), docker_resolve_path=lambda p: p,
                               download_orchestrator=None, on_download_completed=lambda *a: None,
                               mark_task_completed=lambda tid, _i: download_tasks[tid].update(status='completed'))
        pp._finish_whole_release_pick('t-u', 'b', t, 'k', _album_context([_track(1, 'Intro', 1)], username='usenet'),
                                      [str(f) for f in files], str(tmp_path / 'lib'), deps, 'nzo-1')
        assert t['status'] == 'completed' and removed == []      # Bonus stays only in the client
    finally:
        with tasks_lock:
            download_tasks.pop('t-u', None)


# ---------------------------------------------------------------------------
# the seeding claim
# ---------------------------------------------------------------------------

def test_the_seeding_sweep_leaves_a_release_alone_while_it_imports(tmp_path, monkeypatch, task):
    from core.downloads import seeding

    seen_claimed = []

    def process(key, ctx, path):
        seen_claimed.append(rp.is_claimed('abc123'))
        ctx['_pipeline_import_succeeded'] = True

    orch = SimpleNamespace(client=lambda name: SimpleNamespace(active_downloads={'dl-1': {'torrent_hash': 'abc123'}}))
    deps = SimpleNamespace(process_release_file=process, docker_resolve_path=lambda p: p,
                           download_orchestrator=orch, on_download_completed=lambda *a: None,
                           mark_task_completed=lambda tid, _i: None)
    import core.runtime_state as runtime_state
    monkeypatch.setattr(runtime_state, 'add_activity_item', lambda *a, **k: None)
    one = _audio(tmp_path / 'client' / 'R' / '01.flac', title='One', artist='A', album='B')
    pp._finish_whole_release_pick('t-1', 'b-1', task, 'k', _plain_context(), [str(one)],
                                  str(tmp_path / 'lib'), deps, 'dl-1')
    assert seen_claimed == [True] and not rp.is_claimed('abc123')

    # the sweep itself: a claimed torrent whose goals are met is not removed
    removed = []
    db = SimpleNamespace(torrents_awaiting_seed_release=lambda: [{'id': 1, 'torrent_hash': 'abc123'}],
                         mark_torrent_seed_released=lambda _id: removed.append(_id))
    monkeypatch.setattr('database.music_database.get_database', lambda: db)
    monkeypatch.setattr(seeding, '_load_cfg', lambda: {'seed_ratio_goal': 1.0, 'seed_time_goal_hours': 0})
    monkeypatch.setattr('core.torrent_clients.get_adapter_for_library',
                        lambda _lib: SimpleNamespace(get_status=lambda ref: None))
    monkeypatch.setattr(seeding, 'goals_met', lambda *a: 'ratio met')
    monkeypatch.setattr(seeding, '_remove', lambda *a: removed.append('removed') or True)
    monkeypatch.setattr('utils.async_helpers.run_async', lambda coro: SimpleNamespace())
    with rp.claim_release('abc123'):
        held = seeding._sweep_inner()
    assert held['seeding'] == 1 and removed == []
    assert seeding._sweep_inner()['released'] == 1                # let go: the sweep takes it


# ---------------------------------------------------------------------------
# the Downloads page payload
# ---------------------------------------------------------------------------

def test_the_status_payload_carries_the_release_outcome():
    from core.downloads.status import _row_extras
    assert _row_extras({'release_summary': 'imported 9 of 12; 3 not imported: x', 'release_partial': True}) == {
        'upgrade_of': None, 'release_summary': 'imported 9 of 12; 3 not imported: x', 'release_partial': True}
    assert _row_extras({}) == {'upgrade_of': None}


def test_titles_lose_a_leading_track_number_only_when_untagged():
    item = SimpleNamespace(path='/r/03 - Cee.flac', title='03 - Cee', tagged=False)
    assert rp.clean_title(item) == 'Cee'
    assert rp.clean_title(SimpleNamespace(path='/r/1-02 Bee.flac', title='1-02 Bee', tagged=False)) == 'Bee'
    assert rp.clean_title(SimpleNamespace(path='/r/x.flac', title='99 Luftballons', tagged=True)) == '99 Luftballons'


def test_a_claim_is_let_go_when_the_import_raises():
    with pytest.raises(RuntimeError):
        with rp.claim_release('h'):
            assert rp.is_claimed('h')
            raise RuntimeError
    assert not rp.is_claimed('h')


# ---------------------------------------------------------------------------
# round three: editions, album artists, disc folders, formats, names
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('tag', ['Album (Deluxe Edition)', 'Album [2004 Remaster]', 'ALBUM (Super Deluxe)',
                                 'Album - Remastered 2011'])
def test_an_album_grab_takes_its_files_whatever_the_edition_tag_says(tmp_path, tag):
    rel = tmp_path / 'client' / 'R'
    files = [_audio(rel / '01 Intro.flac', title='Intro', album=tag, tracknumber=1)]
    rec = _Recorder()
    result = rp.import_whole_release('k', _album_context([_track(1, 'Intro', 1)]), [str(f) for f in files],
                                     str(tmp_path / 'lib'), process_file=rec,
                                     copy_file=_copy_into(tmp_path / 'lib'), read_file=read_release_file)
    assert rec.calls == [(1, '01 Intro.flac')] and result.left_out == []


def test_edition_notes_fold_both_ways_but_subtitles_and_sequels_never():
    assert rp.same_album('Rumours (Super Deluxe)', 'Rumours')
    assert rp.same_album('Rumours', 'Rumours [2004 Remaster]')
    assert rp.same_album('Rock & Roll', 'Rock and Roll')
    assert not rp.same_album('Greatest Hits (Live)', 'Greatest Hits')
    assert not rp.same_album('Volume 2', 'Volume 3')
    assert not rp.same_album('Album', '')


def test_an_album_grabs_disc_folders_are_its_own(tmp_path):
    rel = tmp_path / 'client' / 'Artist - Album (Deluxe)'
    files = [_audio(rel / 'Album' / 'CD1' / '01 Intro.flac'), _audio(rel / 'Album' / 'Disc 2' / '01 Outro.flac')]
    rec = _Recorder()
    result = rp.import_whole_release('k', _album_context([_track(1, 'Intro', 1, 1), _track(2, 'Outro', 1, 2)]),
                                     [str(f) for f in files], str(tmp_path / 'lib'), process_file=rec,
                                     copy_file=_copy_into(tmp_path / 'lib'), read_file=read_release_file)
    assert sorted(t for t, _ in rec.calls) == [1, 2] and result.left_out == []


def test_a_compilation_lands_under_its_album_artist(real, task):
    rel = real.client / 'VA - Hits'
    # most songs by one singer: only the album-artist tag says whose album it is
    files = [_audio(rel / f'0{i} s.flac', title=f'S{i}', artist=singer, albumartist='DJ Host',
                    album='Hits', tracknumber=i) for i, singer in ((1, 'Singer 1'), (2, 'Singer 1'), (3, 'Singer 2'))]
    _finish(real, _plain_context(artist='VA'), files)
    folder = real.library / 'DJ Host' / 'Hits'
    assert sorted(p.name for p in folder.iterdir()) == ['01 s.flac', '02 s.flac', '03 s.flac']
    assert _tags(folder / '01 s.flac')['artist'] == 'Singer 1'          # the song keeps its own artist


def test_two_greatest_hits_by_two_artists_never_merge(real, task):
    rel = real.client / 'Hits Pack'                                      # one flat folder
    a = _audio(rel / '01 x.flac', title='X', artist='Abba', albumartist='Abba', album='Greatest Hits')
    q = _audio(rel / '01 y.flac', title='Y', artist='Queen', albumartist='Queen', album='Greatest Hits')
    _finish(real, _plain_context(), [a, q])
    assert (real.library / 'Abba' / 'Greatest Hits' / '01 x.flac').exists()
    assert (real.library / 'Queen' / 'Greatest Hits' / '01 y.flac').exists()


def test_an_as_is_flac_and_mp3_release_imports_the_flac_once(real, task):
    rel = real.client / 'Artist - Album'
    files = [_audio(rel / 'FLAC' / '01 - One.flac', title='One', artist='Artist', album='Album', tracknumber=1),
             _audio(rel / 'MP3' / '01 - One.mp3', ext='mp3', title='One', artist='Artist', album='Album',
                    tracknumber=1)]
    _finish(real, _plain_context(), files)
    assert sorted(p.name for p in (real.library / 'Artist' / 'Album').iterdir()) == ['01 - One.flac']
    assert task['release_summary'].startswith('imported 1 of 2; 1 left out: 01 - One.mp3: another copy of One')


def test_the_as_is_cap_counts_songs_not_formats(real, task, monkeypatch):
    monkeypatch.setattr(rp, 'MAX_AS_IS_FILES', 2)
    rel = real.client / 'R'
    files = []
    for i in (1, 2):
        files.append(_audio(rel / 'FLAC' / f'0{i} t.flac', title=f'T{i}', artist='A', album='B', tracknumber=i))
        files.append(_audio(rel / 'MP3' / f'0{i} t.mp3', ext='mp3', title=f'T{i}', artist='A', album='B',
                            tracknumber=i))
    _finish(real, _plain_context(), files)
    assert task['status'] == 'completed' and task['release_summary'].startswith('imported 2 of 4')


def test_untagged_root_files_without_a_release_album_go_under_the_release_name(real, task):
    ctx = _plain_context(artist='', album='')
    ctx['search_result']['filename'] = 'tok||Some Band - Some Record (2019) [FLAC]'
    one = _audio(real.client / 'R' / '01 - First.flac')
    _finish(real, ctx, [one])
    assert (real.library / 'Some Band' / 'Some Record' / '01 - First.flac').exists()
    assert not list(real.library.glob('*.flac'))


@pytest.mark.parametrize('name, title', [
    ('03 - Cee', 'Cee'), ('3. Cee', 'Cee'), ('03 Cee', 'Cee'), ('03_Cee', 'Cee'), ('1-02 Bee', 'Bee'),
    ('03-Cee', 'Cee'), ('99 Luftballons', '99 Luftballons'), ('1999', '1999'), ('10-Year Plan', '10-Year Plan'),
    ('3.5 Stars', '3.5 Stars'), ('22 Acacia Avenue', '22 Acacia Avenue'),
])
def test_only_a_clear_track_number_comes_off_an_untagged_title(name, title):
    assert rp.clean_title(SimpleNamespace(path=f'/r/{name}.flac', title=name, tagged=False)) == title


@pytest.mark.parametrize('name, parsed', [
    ('Artist - Album (2020) [FLAC]', ('Artist', 'Album')),
    ('Fleetwood_Mac-Rumours-(Super_Deluxe)-WEB-2013-GRP', ('Fleetwood Mac', 'Rumours (Super Deluxe)')),
    ('Artist-Album-2004-FLAC', ('Artist', 'Album')),
    ('Various Artists - Now 99 (2018) MP3 320', ('Various Artists', 'Now 99')),
    ('Z (2001)', ('', 'Z')),
])
def test_release_and_scene_names_give_artist_and_album(name, parsed):
    assert rp._parse_release_name(name) == parsed


def test_free_space_is_checked_on_the_destination_drive_too(tmp_path, monkeypatch):
    staging, library = tmp_path / 'staging', tmp_path / 'library'
    staging.mkdir()
    library.mkdir()
    devices = {str(staging): 1, str(library): 2}
    real_stat = rp.os.stat
    monkeypatch.setattr(rp.os, 'stat', lambda p, *a, **k: SimpleNamespace(st_dev=devices[str(p)])
                        if str(p) in devices else real_stat(p, *a, **k))
    free = {str(staging): 10 ** 12, str(library): 1024}
    monkeypatch.setattr(rp.shutil, 'disk_usage', lambda p: SimpleNamespace(free=free[str(p)]))
    pf = rp.PlannedFile(SimpleNamespace(path='x'), {'size': 10})
    assert rp._enough_space([pf], str(staging)) is None
    assert 'not enough free space in ' + str(library) in rp._enough_space([pf], str(staging), str(library))


def test_the_import_checks_the_profiles_library_drive(tmp_path, monkeypatch):
    import core.imports.paths as paths
    seen = []
    monkeypatch.setattr(paths, 'transfer_root_for_context', lambda ctx: str(tmp_path / 'their-library'))
    monkeypatch.setattr(rp, '_enough_space', lambda planned, *folders: seen.append(folders) or 'no room')
    one = _audio(tmp_path / 'client' / 'R' / '01.flac', title='One', artist='A', album='B')
    result = rp.import_whole_release('k', _plain_context(), [str(one)], str(tmp_path / 'lib'),
                                     process_file=_Recorder(), copy_file=_copy_into(tmp_path / 'lib'),
                                     read_file=read_release_file)
    assert seen == [(str(tmp_path / 'lib'), str(tmp_path / 'their-library'))]
    assert result.failed == [('01.flac', 'no room')]


def test_a_release_pick_is_never_retried_as_a_track():
    web_server = pytest.importorskip('web_server')
    with tasks_lock:
        download_tasks['t-x'] = {'status': 'failed', 'username': 'torrent', 'filename': 'tok||R',
                                 '_release_pick': True, rp.DONE_KEY: True, 'track_info': {}}
    try:
        resp = web_server.app.test_client().post('/api/downloads/task/t-x/download-candidate',
                                                 json={'username': 'torrent', 'filename': 'tok2||R2'})
        assert resp.status_code == 409 and 'search for it again' in resp.get_json()['error']
        assert download_tasks['t-x']['status'] == 'failed'
        from core.downloads.status import _row_extras
        assert _row_extras(download_tasks['t-x'])['release_pick'] is True
    finally:
        with tasks_lock:
            download_tasks.pop('t-x', None)


# ---------------------------------------------------------------------------
# round four: two discs, self-titled albums, featured artists, names
# ---------------------------------------------------------------------------

def test_a_flat_two_disc_album_without_disc_tags_keeps_both_discs(real, task):
    rel = real.client / 'Artist - Double'
    files = [_audio(rel / '101 - Opener.flac', title='Opener', artist='Artist', album='Double', tracknumber=1),
             _audio(rel / '201 - Closer.flac', title='Closer', artist='Artist', album='Double', tracknumber=1)]
    _finish(real, _plain_context(), files)
    assert sorted(p.name for p in (real.library / 'Artist' / 'Double').iterdir()) == \
        ['101 - Opener.flac', '201 - Closer.flac']
    assert task['release_summary'] == 'imported 2 of 2' and task['release_partial'] is False


def test_four_self_titled_albums_stay_four_albums(real, task):
    rel = real.client / 'Peter Gabriel - Discography'
    files = []
    for year, song in (('1977', 'Solsbury Hill'), ('1978', 'D.I.Y.'), ('1980', 'Biko'), ('1982', 'Shock')):
        # no year tags: only their folders tell the four apart (and name them)
        files.append(_audio(rel / f'{year} - Peter Gabriel' / f'01 - {song}.flac', title=song,
                            artist='Peter Gabriel', album='Peter Gabriel', tracknumber=1))
    _finish(real, _plain_context(artist='Peter Gabriel'), files)
    pg = real.library / 'Peter Gabriel'
    assert sorted(p.name for p in pg.iterdir()) == [f'Peter Gabriel ({y})' for y in ('1977', '1978', '1980', '1982')]
    assert [p.name for p in (pg / 'Peter Gabriel (1980)').iterdir()] == ['01 - Biko.flac']
    assert _tags(pg / 'Peter Gabriel (1980)' / '01 - Biko.flac')['album'] == 'Peter Gabriel'
    assert task['release_summary'] == 'imported 4 of 4'


def test_loose_self_titled_albums_split_by_year_but_a_compilation_never(real, task):
    rel = real.client / 'R'
    loose = [_audio(rel / f'{year}-01.flac', title=song, artist='Peter Gabriel', album='Peter Gabriel',
                    tracknumber=1, date=year) for year, song in (('1977', 'Moribund'), ('1978', 'Exposure'))]
    comp = [_audio(rel / f'c{i}.flac', title=f'Hit {i}', artist=f'Band {i}', albumartist='Various Artists',
                   album='Hits', tracknumber=i, date=str(1970 + i)) for i in (1, 2, 3)]
    _finish(real, _plain_context(), loose + comp)
    assert (real.library / 'Peter Gabriel' / 'Peter Gabriel (1977)' / '1977-01.flac').exists()
    assert (real.library / 'Peter Gabriel' / 'Peter Gabriel (1978)' / '1978-01.flac').exists()
    assert sorted(p.name for p in (real.library / 'Various Artists' / 'Hits').iterdir()) == \
        ['c1.flac', 'c2.flac', 'c3.flac']


def test_a_left_out_file_makes_the_release_a_warning(real, task):
    rel = real.client / 'Artist - Album'
    files = [_audio(rel / 'FLAC' / '01 - One.flac', title='One', artist='Artist', album='Album', tracknumber=1),
             _audio(rel / 'MP3' / '01 - One.mp3', ext='mp3', title='One', artist='Artist', album='Album',
                    tracknumber=1)]
    _finish(real, _plain_context(), files)
    assert task['status'] == 'completed' and task['release_partial'] is True


def test_an_album_grab_takes_the_file_that_is_the_track_over_a_take(tmp_path):
    rel = tmp_path / 'client' / 'R'
    take = _audio(rel / '04 Dreams (Take 2).flac', title='Dreams (Take 2)', album='Rumours', tracknumber=4)
    take.write_bytes(take.read_bytes() + b'\0' * 4096)                  # the bigger, lossless file
    files = [take, _audio(rel / '04 Dreams.mp3', ext='mp3', title='Dreams', album='Rumours', tracknumber=4)]
    planned = rp.plan_files(_album_context([_track(1, 'Dreams', 4, album='Rumours')], album='Rumours'),
                            [read_release_file(str(f)) for f in files], username='torrent',
                            result=rp.WholeReleaseResult())
    assert [Path(p.item.path).name for p in planned] == ['04 Dreams.mp3']


def test_featured_songs_and_an_untagged_compilation_stay_one_album(real, task):
    rel = real.client / 'Mixed'
    own = [_audio(rel / 'A' / f'0{i} s.flac', title=f'S{i}', artist=artist, album='Solo', tracknumber=i)
           for i, artist in enumerate(('Star', 'Star feat. Guest', 'Star ft. Other', 'Star'), 1)]
    various = [_audio(rel / 'B' / f'0{i} h.flac', title=f'H{i}', artist=f'Band {i}', album='Hits', tracknumber=i)
               for i in (1, 2, 3)]
    _finish(real, _plain_context(), own + various)
    assert len(list((real.library / 'Star' / 'Solo').iterdir())) == 4
    assert len(list((real.library / 'Various Artists' / 'Hits').iterdir())) == 3


@pytest.mark.parametrize('name, disc', [('CD1', True), ('Disc 2', True), ('Disk-3', True), ('Side A', True),
                                        ('Vol. 2', True), ('Disco', False), ('Volta', False), ('Sides', False),
                                        ('CD Singles', False), ('Discovery', False)])
def test_disc_folders_need_a_number_or_a_side_letter(name, disc):
    assert bool(rp._DISC_FOLDER.match(name)) is disc


@pytest.mark.parametrize('name, clean', [
    ("Charlotte's Web", "Charlotte's Web"), ('Vinyl', 'Vinyl'), ('Album - WEB', 'Album'),
    ('Album [WEB FLAC]', 'Album'), ('Album FLAC 24bit', 'Album'), ('The Web (1999)', 'The Web'),
])
def test_format_words_only_come_off_as_notes(name, clean):
    assert rp._clean_release_name(name) == clean


@pytest.mark.parametrize('name, hint, parsed', [
    ('Jay-Z-The_Blueprint-2001-FLAC', 'Jay-Z', ('Jay-Z', 'The Blueprint')),
    ('AC-DC-Back_In_Black-1980-WEB', 'AC/DC', ('AC-DC', 'Back In Black')),
    ('Jay-Z-The_Blueprint-2001-FLAC', '', ('', 'Jay-Z-The Blueprint')),
])
def test_hyphenated_artists_split_by_the_known_artist_or_not_at_all(name, hint, parsed):
    assert rp._parse_release_name(name, hint) == parsed


def test_the_plans_release_album_is_cleaned_too(real, task):
    ctx = _plain_context(artist='Band', album='Record (2019) [FLAC]')
    one = _audio(real.client / 'R' / '01 - First.flac')
    _finish(real, ctx, [one])
    assert (real.library / 'Band' / 'Record' / '01 - First.flac').exists()


# ---------------------------------------------------------------------------
# round five: formats of one album never read as more albums
# ---------------------------------------------------------------------------

def test_a_flac_and_mp3_compilation_with_original_years_stays_one_album(real, task):
    rel = real.client / 'Queen - Greatest Hits'
    files = []
    for number, (song, year) in enumerate((('Bohemian Rhapsody', '1975'), ('Another One', '1980'),
                                           ('Radio Ga Ga', '1984')), 1):
        for fmt in ('flac', 'mp3'):
            files.append(_audio(rel / fmt.upper() / f'0{number} - {song}.{fmt}', ext=fmt, title=song,
                                artist='Queen', album='Greatest Hits', tracknumber=number, date=year))
    _finish(real, _plain_context(artist='Queen'), files)
    queen = real.library / 'Queen'
    assert [p.name for p in queen.iterdir()] == ['Greatest Hits']            # no "(1975)" folders
    assert sorted(p.suffix for p in (queen / 'Greatest Hits').iterdir()) == ['.flac'] * 3


def test_one_albums_format_folders_are_one_album(real, task):
    rel = real.client / 'Band - Album'
    files = [_audio(rel / 'Album (2001) [FLAC]' / '01 - One.flac'),
             _audio(rel / 'Album (2001) [MP3 320]' / '01 - One.mp3', ext='mp3'),
             _audio(rel / 'Album (2001) [FLAC]' / '02 - Two.flac'),
             _audio(rel / 'Album (2001) [MP3 320]' / '02 - Two.mp3', ext='mp3')]
    _finish(real, _plain_context(artist='Band'), files)
    assert sorted(p.name for p in (real.library / 'Band').iterdir()) == ['Album']
    assert sorted(p.name for p in (real.library / 'Band' / 'Album').iterdir()) == ['01 - One.flac', '02 - Two.flac']


def test_disc_folders_named_after_their_album_join_it(real, task):
    rel = real.client / 'Band - Album'
    files = [_audio(rel / 'Album CD1' / '01 - Opener.flac'), _audio(rel / 'Album (Disc 2)' / '01 - Closer.flac')]
    _finish(real, _plain_context(artist='Band'), files)
    assert sorted(p.name for p in (real.library / 'Band' / 'Album').iterdir()) == \
        ['01 - Closer.flac', '01 - Opener.flac']


def test_a_disc_suffix_gives_the_disc():
    assert rp._disc_of(SimpleNamespace(path='/r/Album (Disc 2)/01.flac', disc_number=0)) == 2
    assert rp._disc_of(SimpleNamespace(path='/r/Album CD1/FLAC/01.flac', disc_number=0)) == 1
    assert rp._disc_of(SimpleNamespace(path='/r/Album/01.flac', disc_number=0)) == 0
