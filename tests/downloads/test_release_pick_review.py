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
    one = _audio(rel / '01 - One.flac', title='One', artist='Tagged Artist', album='Album', tracknumber=1)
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
    c = _audio(rel / 'Z (2001)' / '03 - Cee.flac')             # untagged: its folder is its album
    _finish(real, _plain_context(artist='Various'), [a, b, c])
    assert (real.library / 'Artist A' / 'Album X' / '01 a.flac').exists()
    assert (real.library / 'Artist B' / 'Album Y' / '01 b.mp3').exists()
    assert (real.library / 'Various' / 'Z (2001)' / '03 - Cee.flac').exists()
    assert _tags(real.library / 'Various' / 'Z (2001)' / '03 - Cee.flac')['title'] == 'Cee'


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
