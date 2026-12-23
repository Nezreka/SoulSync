"""download cooldowns for streaming sources (#2414).

core/downloads/source_cooldown.py (the claim, the queue, persistence),
core/downloads/source_waits.py (parking, the retry), and the seams that use
them: the engine's background worker, the candidate walk, the task worker and
the pinned (basic search) batch.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time

import pytest

from core.downloads import source_cooldown as sc
from core.downloads import source_waits as sw
from core.runtime_state import download_batches, download_tasks


class _Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


@pytest.fixture
def world(tmp_path, monkeypatch):
    """a scratch database, a settable clock and a settable cooldown map"""
    db = tmp_path / 'cool.db'
    config = {sc.CONFIG_KEY: {}}
    clock = _Clock()
    connects = []

    def connect():
        connects.append(1)
        return sqlite3.connect(str(db), check_same_thread=False)

    monkeypatch.setattr(sc, '_connect', connect)
    monkeypatch.setattr(sc, '_now', clock)
    monkeypatch.setattr(sc, '_config_get', lambda key, default=None: config.get(key, default))
    sc._reset_for_tests()
    sw._retry_after.clear()
    monkeypatch.setattr(sw, '_deps', None)
    download_tasks.clear()
    download_batches.clear()

    class W:
        pass

    w = W()
    w.db, w.config, w.clock, w.connects = db, config, clock, connects

    def set_minutes(**minutes):
        config[sc.CONFIG_KEY] = dict(minutes)
    w.set_minutes = set_minutes
    yield w
    sc._reset_for_tests()
    download_tasks.clear()
    download_batches.clear()


def _restart():
    """what a new process sees: memory gone, the database kept"""
    sc._reset_for_tests()


# ── off by default ─────────────────────────────────────────────────────────

def test_off_by_default_never_touches_the_database(world):
    assert sc.claim('qobuz') is None
    assert sc.blocked('qobuz') is None
    assert sc.cooling_until('qobuz') == 0.0
    assert sc.snapshot() == []
    assert sw.download_rows() == []
    assert sw.tick() == 0
    assert world.connects == []


def test_off_by_default_the_worker_runs_back_to_back(world):
    from core.download_engine import DownloadEngine
    engine = DownloadEngine()
    done = threading.Event()
    calls = []

    def impl(download_id, target_id, name):
        calls.append(target_id)
        if len(calls) == 2:
            done.set()
        return f'/x/{target_id}.flac'

    engine.worker.dispatch('qobuz', 1, 'a', '1||a', impl)
    engine.worker.dispatch('qobuz', 2, 'b', '2||b', impl)
    assert done.wait(2)
    assert engine.worker.claims_pending == {}
    assert world.connects == []


def test_soulseek_and_unknown_names_never_cool(world):
    world.set_minutes(soulseek=30, torrent=30)
    assert sc.canonical('some_peer') is None
    assert sc.claim('some_peer') is None
    assert sc.claim('soulseek') is None
    assert sc.canonical('deezer_dl') == 'deezer'


# ── the claim ──────────────────────────────────────────────────────────────

def test_a_claim_cools_the_source_for_the_interval(world):
    world.set_minutes(qobuz=30)
    token = sc.claim('qobuz')
    assert token
    with pytest.raises(sc.SourceCoolingDown) as exc:
        sc.claim('qobuz')
    assert exc.value.source == 'qobuz'
    assert 'cooling down until' in str(exc.value)
    # other sources are not touched
    assert sc.claim('tidal') is None
    world.clock.advance(30 * 60 - 1)
    assert sc.blocked('qobuz') is not None
    world.clock.advance(1)
    assert sc.blocked('qobuz') is None
    assert sc.claim('qobuz')


def test_release_gives_the_interval_back(world):
    world.set_minutes(qobuz=30)
    first = sc.claim('qobuz')
    sc.settle(first)
    world.clock.advance(31 * 60)
    second = sc.claim('qobuz')
    assert sc.release(second) is True
    # back to the first start: free again at once
    assert sc.blocked('qobuz') is None


def test_settle_keeps_the_cooldown(world):
    world.set_minutes(qobuz=30)
    token = sc.claim('qobuz')
    sc.settle(token)
    assert sc.release(token) is False
    assert sc.blocked('qobuz') is not None


def test_changing_the_setting_applies_at_once(world):
    world.set_minutes(qobuz=60)
    sc.settle(sc.claim('qobuz'))
    world.clock.advance(20 * 60)
    assert sc.blocked('qobuz') is not None
    world.set_minutes(qobuz=10)
    assert sc.blocked('qobuz') is None
    world.set_minutes()
    assert sc.claim('qobuz') is None


def test_two_workers_never_start_the_same_cooled_source_at_once(world):
    world.set_minutes(qobuz=30)
    barrier = threading.Barrier(16)
    won, lost = [], []

    def go():
        barrier.wait()
        try:
            won.append(sc.claim('qobuz'))
        except sc.SourceCoolingDown:
            lost.append(1)

    threads = [threading.Thread(target=go) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(won) == 1 and len(lost) == 15


def test_the_cooldown_survives_a_restart(world):
    world.set_minutes(qobuz=30)
    sc.settle(sc.claim('qobuz'))
    _restart()
    assert sc.blocked('qobuz') is not None
    world.clock.advance(30 * 60)
    _restart()
    assert sc.blocked('qobuz') is None


def test_a_claim_in_flight_at_shutdown_keeps_its_cooldown(world):
    world.set_minutes(qobuz=30)
    sc.claim('qobuz')  # never settled nor released: the process died
    _restart()
    assert sc.blocked('qobuz') is not None


# ── the background worker: what counts as a start ──────────────────────────

def _engine():
    from core.download_engine import DownloadEngine
    return DownloadEngine()


def _run(engine, impl, target=1):
    done = threading.Event()

    def wrapped(download_id, target_id, name):
        try:
            return impl(engine, download_id)
        finally:
            done.set()

    did = engine.worker.dispatch('qobuz', target, 'Song', f'{target}||Song', wrapped)
    assert done.wait(2)
    for _ in range(100):
        if did not in engine.worker.claims_pending:
            break
        time.sleep(0.01)
    return did


def test_a_failure_before_the_stream_starts_does_not_use_the_interval(world):
    world.set_minutes(qobuz=30)
    engine = _engine()

    def no_stream(engine, did):
        raise RuntimeError('no stream url')

    _run(engine, no_stream)
    assert sc.blocked('qobuz') is None

    def refused(engine, did):
        return None

    _run(engine, refused, target=2)
    assert sc.blocked('qobuz') is None


def test_a_failure_after_the_stream_started_keeps_the_cooldown(world):
    world.set_minutes(qobuz=30)
    engine = _engine()

    def dies_midway(engine, did):
        engine.update_record('qobuz', did, {'size': 9_000_000})
        engine.update_record('qobuz', did, {'transferred': 64_000, 'progress': 0.7})
        raise RuntimeError('connection reset')

    _run(engine, dies_midway)
    assert sc.blocked('qobuz') is not None


def test_a_cancel_after_the_stream_started_keeps_the_cooldown(world):
    world.set_minutes(qobuz=30)
    engine = _engine()

    def cancelled(engine, did):
        engine.update_record('qobuz', did, {'transferred': 64_000})
        engine.update_record('qobuz', did, {'state': 'Cancelled'})
        return None

    _run(engine, cancelled)
    assert sc.blocked('qobuz') is not None


def test_a_finished_download_keeps_the_cooldown(world):
    world.set_minutes(qobuz=30)
    engine = _engine()
    _run(engine, lambda engine, did: '/x/song.flac')
    assert sc.blocked('qobuz') is not None


def test_the_interval_counts_from_the_stream_start(world):
    world.set_minutes(qobuz=30)
    engine = _engine()

    def slow_to_start(engine, did):
        world.clock.advance(10 * 60)  # queued behind another download
        engine.update_record('qobuz', did, {'size': 1})
        return '/x/song.flac'

    _run(engine, slow_to_start)
    world.clock.advance(25 * 60)  # 25 min after the stream, 35 after dispatch
    assert sc.blocked('qobuz') is not None
    world.clock.advance(5 * 60)
    assert sc.blocked('qobuz') is None


def test_a_cooling_source_refuses_the_dispatch_and_makes_no_record(world):
    world.set_minutes(qobuz=30)
    sc.settle(sc.claim('qobuz'))
    engine = _engine()
    with pytest.raises(sc.SourceCoolingDown):
        engine.worker.dispatch('qobuz', 1, 'Song', '1||Song', lambda *a: '/x')
    assert list(engine.iter_records_for_source('qobuz')) == []


def test_a_download_cancelled_while_queued_gives_the_claim_back(world):
    world.set_minutes(qobuz=1)
    engine = _engine()
    gate = threading.Event()
    started = threading.Event()

    def first(did, target, name):
        started.set()
        gate.wait(2)
        engine.update_record('qobuz', did, {'size': 1})
        return '/x/a.flac'

    engine.worker.dispatch('qobuz', 1, 'a', '1||a', first)
    assert started.wait(2)
    world.clock.advance(61)  # the interval is short; the second may claim
    second = engine.worker.dispatch('qobuz', 2, 'b', '2||b', lambda *a: '/x/b.flac')
    engine.update_record('qobuz', second, {'state': 'Cancelled'})
    gate.set()
    for _ in range(200):
        if second not in engine.worker.claims_pending:
            break
        time.sleep(0.01)
    assert second not in engine.worker.claims_pending
    # the cancelled one gave its claim back: the source is free counting
    # from the first track's start
    with sc._lock:
        assert sc._state['qobuz']['claim'] is None


def test_progress_writes_cost_nothing_without_a_claim(world):
    engine = _engine()
    seen = []
    engine.worker.note_stream_progress = lambda *a: seen.append(a)
    engine.add_record('qobuz', 'x', {'state': 'InProgress'})
    engine.update_record('qobuz', 'x', {'transferred': 5})
    assert seen == []


# ── the queue ──────────────────────────────────────────────────────────────

def _wait(source, key, title='Song'):
    return sc.upsert_wait(source, key, kind='search',
                          meta={'title': title, 'artist': 'Artist', 'album': 'Album', 'profile_id': 1},
                          payload={'track_info': {'name': title}})


def test_new_work_lines_up_behind_the_oldest_waiting_track(world):
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    world.clock.advance(1)
    b = _wait('qobuz', 'b')
    with pytest.raises(sc.SourceCoolingDown) as exc:
        sc.claim('qobuz')  # free, but two are waiting
    assert exc.value.queued == 2
    with pytest.raises(sc.SourceCoolingDown):
        sc.claim('qobuz', ticket=b)
    assert sc.claim('qobuz', ticket=a)


def test_the_same_track_keeps_its_place(world):
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    world.clock.advance(100)
    _wait('qobuz', 'b')
    again = _wait('tidal', 'a')
    assert again == a
    row = sc.get_wait(a)
    assert row['source'] == 'tidal' and row['created_at'] == 1_000_000.0


def test_waiting_tracks_survive_a_restart_and_a_running_one_waits_again(world):
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    b = _wait('qobuz', 'b')
    sc.mark_running(a, 'batch-1')
    _restart()
    rows = {r['id']: r for r in sc.waits()}
    assert set(rows) == {a, b}
    assert rows[a]['status'] == 'waiting' and rows[a]['run_batch_id'] is None
    assert sc.wait_payload(a) == {'track_info': {'name': 'Song'}}


def test_cancel_a_waiting_track(world):
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    ok, _ = sw.cancel(a, profile_id=2, admin=False)
    assert ok is False  # not theirs
    ok, _ = sw.cancel(a)
    assert ok is True
    assert sc.waits() == []
    _restart()
    assert sc.waits() == []


def test_a_running_retry_is_not_cancelled_from_the_queue(world):
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    sc.mark_running(a, 'batch-1')
    ok, why = sw.cancel(a)
    assert ok is False and 'already started' in why


def test_waiting_rows_say_where_they_are_in_line(world):
    world.set_minutes(qobuz=30)
    sc.settle(sc.claim('qobuz'))
    world.clock.advance(7 * 60)  # 23 min left
    _wait('qobuz', 'a', title='First')
    world.clock.advance(1)
    _wait('qobuz', 'b', title='Second')
    rows = sw.download_rows(now=world.clock())
    assert [r['title'] for r in rows] == ['First', 'Second']
    first, second = rows
    assert first['status'] == 'waiting' and first['task_id'].startswith('wait-')
    assert first['waiting']['source_label'] == 'Qobuz'
    assert first['waiting']['position'] == 1
    assert first['waiting']['starts_in'] == 'in 23 min'
    assert second['waiting']['starts_in'] == 'in 53 min'


def test_tasks_view_lists_a_cooling_source_like_a_pause(world):
    from core import tasks
    world.set_minutes(qobuz=30)
    sc.settle(sc.claim('qobuz'))
    _wait('qobuz', 'a')
    rows = tasks._download_cooldowns(world.clock())
    assert len(rows) == 1
    row = rows[0]
    assert row['state'] == 'paused' and row['group'] == 'Downloads'
    assert row['waiting_on']['paused_until'] == world.clock() + 30 * 60
    assert '1 waiting' in row['detail']


# ── the task worker ────────────────────────────────────────────────────────

class _Cand:
    def __init__(self, source, title='Money'):
        self.username = source
        self.filename = f'1||{title}'
        self.size = 1000
        self.confidence = 0.95
        self.title = title
        self.artist = 'Pink Floyd'
        self.album = 'DSOTM'
        self.quality = 'flac'
        self.bitrate = 1411
        self.duration = 383000
        self.upload_speed = 0
        self.queue_length = 0
        self.free_upload_slots = 0


class _Orch:
    """the orchestrator as the worker sees it. download() takes the claim the
    way the engine's worker does at dispatch."""

    def __init__(self, mode, results, order=None, clients=None):
        self.mode = mode
        self.hybrid_order = order or []
        self.hybrid_primary = (order or ['soulseek'])[0]
        self._results = results  # source -> candidates
        self._clients = clients or {}
        self.searches = []
        self.downloads = []

    def client(self, name):
        return self._clients.get(name)

    async def search(self, query, timeout=30, exclude_sources=None, **kw):
        excluded = {s.lower() for s in (exclude_sources or [])}
        self.searches.append((query, sorted(excluded)))
        if self.mode != 'hybrid':
            return list(self._results.get(self.mode, [])), None
        chain = [s for s in self.hybrid_order if s not in excluded]
        if chain:
            return list(self._results.get(chain[0], [])), None
        return [], None

    async def download(self, username, filename, size, **kw):
        sc.claim(username)
        self.downloads.append(username)
        return f'dl-{len(self.downloads)}'


class _SourceClient:
    def __init__(self, results):
        self._results = results
        self.searched = []

    def is_configured(self):
        return True

    async def search(self, query, timeout=20, **kw):
        self.searched.append(query)
        return list(self._results), None


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _worker_deps(orch, completed, queries=('q1', 'q2')):
    from core.downloads import candidates as dc
    from core.downloads import task_worker as tw

    class _DB:
        def is_blacklisted(self, *a):
            return False

    cdeps = dc.CandidatesDeps(
        download_orchestrator=orch,
        spotify_client=None,
        run_async=_run_async,
        get_database=lambda: _DB(),
        update_task_status=lambda task_id, status: download_tasks[task_id].__setitem__('status', status),
        make_context_key=lambda u, f, *rest: f'{u}::{f}',
        on_download_completed=lambda *a, **k: None,
    )

    class _Match:
        def generate_download_queries(self, track):
            return list(queries)

        @staticmethod
        def _title_is_distinctive_enough_to_broadcast(title):
            return True

    def attempt(task_id, candidates, track, batch_id=None, **kw):
        return dc.attempt_download_with_candidates(task_id, candidates, track, batch_id, cdeps, **kw)

    return tw.TaskWorkerDeps(
        download_orchestrator=orch,
        matching_engine=_Match(),
        run_async=_run_async,
        try_source_reuse=lambda *a, **k: False,
        store_batch_source=lambda *a, **k: None,
        try_staging_match=lambda *a, **k: False,
        get_valid_candidates=lambda results, track, query, profile=None: list(results or []),
        attempt_download_with_candidates=attempt,
        on_download_completed=lambda b, t, ok: completed.append((b, t, ok)),
        recover_worker_slot=lambda *a: None,
    )


@pytest.fixture
def quiet_pipeline(monkeypatch):
    """the candidate walk's side lookups, off: they reach real services"""
    import core.downloads.candidates as dc
    monkeypatch.setattr(dc, 'hydrate_download_metadata',
                        lambda *a, **k: type('R', (), {'track_number': 1, 'disc_number': 1, 'source': 't'})())
    monkeypatch.setattr('core.downloads.failed_blocklist.is_candidate_blocked', lambda *a, **k: False)
    monkeypatch.setattr('core.downloads.task_worker._notify_acquisition_retry_exhausted', lambda *a, **k: False)
    monkeypatch.setattr('core.downloads.task_worker._try_source_video', lambda *a, **k: False)
    monkeypatch.setattr('core.downloads.task_worker._find_owning_sibling', lambda *a, **k: (None, None))
    monkeypatch.setattr('core.downloads.task_worker._record_decision', lambda *a, **k: None)
    monkeypatch.setattr('core.quality.selection.load_search_mode', lambda *a, **k: 'priority')
    monkeypatch.setattr('core.downloads.search_queries.automatic_search_queries',
                        lambda engine, track, *_: engine.generate_download_queries(track))


def _seed(task_id='t1', batch_id='b1', **task):
    download_batches[batch_id] = {
        'playlist_id': 'wishlist', 'playlist_name': 'Wishlist (Album: DSOTM)', 'profile_id': 1,
        'is_album_download': True, 'album_context': {'name': 'DSOTM'},
        'artist_context': {'name': 'Pink Floyd'}, 'auto_initiated': True,
        'current_cycle': 'albums', 'queue': [task_id],
    }
    download_tasks[task_id] = {
        'status': 'pending', 'batch_id': batch_id, 'playlist_id': 'wishlist', 'profile_id': 1,
        'track_index': 3, 'used_sources': set(), 'cached_candidates': [],
        'track_info': {'id': 'sp-1', 'name': 'Money', 'artists': ['Pink Floyd'],
                       'album': 'DSOTM', 'duration_ms': 383000, 'quality_profile_id': 4},
        **task,
    }


def _cooling(source='qobuz'):
    sc.settle(sc.claim(source))


def test_single_source_cooling_waits_instead_of_failing(world, quiet_pipeline):
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    _cooling()
    orch = _Orch('qobuz', {'qobuz': [_Cand('qobuz')]})
    completed = []
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, completed))

    task = download_tasks['t1']
    assert task['status'] == 'waiting_source'
    assert task['waiting_for'] == 'qobuz'
    assert orch.downloads == []
    # one query found it; the rest would only find it again
    assert len(orch.searches) == 1
    assert completed == [('b1', 't1', False)]
    rows = sc.waits('qobuz')
    assert len(rows) == 1 and rows[0]['title'] == 'Money'
    payload = sc.wait_payload(rows[0]['id'])
    # the batch's context rides along; the wishlist cycle's own fields don't
    assert payload['batch']['album_context'] == {'name': 'DSOTM'}
    assert payload['batch']['playlist_id'] == 'wishlist'
    assert 'auto_initiated' not in payload['batch'] and 'current_cycle' not in payload['batch']
    assert payload['track_info']['quality_profile_id'] == 4


def test_a_waiting_task_finishes_its_batch_without_going_to_the_wishlist(world):
    from core.downloads import lifecycle
    assert 'waiting_source' in lifecycle._FINISHED_TASK_STATUSES


def test_a_search_that_finds_nothing_is_not_found_and_does_not_wait(world, quiet_pipeline):
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    _cooling()
    orch = _Orch('qobuz', {'qobuz': []})
    completed = []
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, completed))
    assert download_tasks['t1']['status'] == 'not_found'
    assert sc.waits() == []


def test_hybrid_skips_the_cooling_source_and_takes_the_next(world, quiet_pipeline):
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    _cooling()
    tidal = _SourceClient([_Cand('tidal')])
    orch = _Orch('hybrid', {'qobuz': [_Cand('qobuz')], 'tidal': [_Cand('tidal')]},
                 order=['qobuz', 'tidal'], clients={'qobuz': _SourceClient([_Cand('qobuz')]),
                                                     'tidal': tidal})
    completed = []
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, completed))
    assert orch.downloads == ['tidal']
    assert download_tasks['t1']['status'] == 'downloading'
    assert sc.waits() == []
    # once qobuz had it and was cooling, the next query left it out
    assert 'qobuz' not in orch.searches[0][1]
    assert 'qobuz' in orch.searches[1][1]


def test_hybrid_nobody_else_has_it_waits_for_the_cooling_source(world, quiet_pipeline):
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    _cooling()
    tidal = _SourceClient([])
    orch = _Orch('hybrid', {'qobuz': [_Cand('qobuz')], 'tidal': []},
                 order=['qobuz', 'tidal'], clients={'qobuz': _SourceClient([_Cand('qobuz')]),
                                                     'tidal': tidal})
    completed = []
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, completed))
    assert orch.downloads == []
    assert tidal.searched  # tidal had its turn
    assert download_tasks['t1']['status'] == 'waiting_source'
    assert [r['source'] for r in sc.waits()] == ['qobuz']


def test_a_free_source_is_used_and_cools_after(world, quiet_pipeline):
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    orch = _Orch('qobuz', {'qobuz': [_Cand('qobuz')]})
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, []))
    assert orch.downloads == ['qobuz']
    assert sc.blocked('qobuz') is not None


def test_the_claim_at_dispatch_catches_a_race_and_the_track_waits(world, quiet_pipeline, monkeypatch):
    """another worker takes the source between the look and the dispatch"""
    from core.downloads import task_worker as tw
    world.set_minutes(qobuz=30)
    orch = _Orch('qobuz', {'qobuz': [_Cand('qobuz')]})
    real_download = orch.download

    async def raced(username, filename, size, **kw):
        _cooling(username)  # someone else got there first
        return await real_download(username, filename, size, **kw)

    orch.download = raced
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, []))
    assert download_tasks['t1']['status'] == 'waiting_source'
    # the candidate was never really tried: it is not spent
    assert not download_tasks['t1']['used_sources']


# ── best-quality (pooled) mode: wait for the better file ───────────────────

def _q(fmt, **kw):
    from core.quality.model import AudioQuality
    return AudioQuality(format=fmt, **kw)


class _PoolOrch(_Orch):
    """best-quality search: every source not left out, pooled"""

    async def search(self, query, timeout=30, exclude_sources=None, **kw):
        excluded = {s.lower() for s in (exclude_sources or [])}
        self.searches.append((query, sorted(excluded)))
        out = []
        for source in self.hybrid_order:
            if source not in excluded:
                out.extend(self._results.get(source, []))
        return out, None


@pytest.fixture
def pooled(monkeypatch, quiet_pipeline):
    from core.downloads import task_worker as tw
    from core.quality.model import DEFAULT_RANKED_TARGETS
    monkeypatch.setattr('core.quality.selection.load_search_mode', lambda *a, **k: 'best_quality')
    monkeypatch.setattr(tw, '_candidate_ordering', lambda track=None: (True, DEFAULT_RANKED_TARGETS))


def _pool_cand(source, quality):
    c = _Cand(source)
    c.audio_quality = quality
    return c


def _run_pool(results):
    from core.downloads import task_worker as tw
    orch = _PoolOrch('hybrid', results, order=['qobuz', 'tidal'],
                     clients={'qobuz': _SourceClient([]), 'tidal': _SourceClient([])})
    completed = []
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, completed))
    return orch, completed


def test_best_quality_waits_for_the_better_file_on_a_cooling_source(world, pooled):
    world.set_minutes(qobuz=30)
    _cooling()
    orch, completed = _run_pool({
        'qobuz': [_pool_cand('qobuz', _q('flac', bit_depth=24, sample_rate=96_000))],
        'tidal': [_pool_cand('tidal', _q('mp3', bitrate=320))],
    })
    assert orch.downloads == []  # the mp3 is not taken instead
    assert download_tasks['t1']['status'] == 'waiting_source'
    assert [r['source'] for r in sc.waits()] == ['qobuz']
    assert completed == [('b1', 't1', False)]
    # one query was enough: later ones could only offer worse files
    assert len(orch.searches) == 1


def test_best_quality_takes_an_equal_file_elsewhere_at_once(world, pooled):
    world.set_minutes(qobuz=30)
    _cooling()
    orch, _ = _run_pool({
        'qobuz': [_pool_cand('qobuz', _q('flac', bit_depth=16, sample_rate=44_100))],
        'tidal': [_pool_cand('tidal', _q('flac', bit_depth=16, sample_rate=44_100))],
    })
    assert orch.downloads == ['tidal']
    assert download_tasks['t1']['status'] == 'downloading'
    assert sc.waits() == []


def test_best_quality_takes_a_better_file_elsewhere_at_once(world, pooled):
    world.set_minutes(qobuz=30)
    _cooling()
    orch, _ = _run_pool({
        'qobuz': [_pool_cand('qobuz', _q('mp3', bitrate=320))],
        'tidal': [_pool_cand('tidal', _q('flac', bit_depth=16, sample_rate=44_100))],
    })
    assert orch.downloads == ['tidal']
    assert sc.waits() == []


def test_priority_mode_still_moves_on_to_a_worse_file(world, quiet_pipeline, monkeypatch):
    """hybrid priority mode keeps the issue's rule: the next source in order,
    even with a quality profile that ranks the cooling file higher"""
    from core.downloads import task_worker as tw
    from core.quality.model import DEFAULT_RANKED_TARGETS
    monkeypatch.setattr(tw, '_candidate_ordering', lambda track=None: (False, DEFAULT_RANKED_TARGETS))
    world.set_minutes(qobuz=30)
    _cooling()
    tidal = _SourceClient([_pool_cand('tidal', _q('mp3', bitrate=320))])
    orch = _Orch('hybrid', {'qobuz': [_pool_cand('qobuz', _q('flac', bit_depth=24, sample_rate=96_000))],
                            'tidal': [_pool_cand('tidal', _q('mp3', bitrate=320))]},
                 order=['qobuz', 'tidal'], clients={'qobuz': _SourceClient([]), 'tidal': tidal})
    _seed()
    tw.download_track_worker('t1', 'b1', _worker_deps(orch, []))
    assert orch.downloads == ['tidal']


# ── the retry ──────────────────────────────────────────────────────────────

class _RetryDeps:
    def __init__(self):
        self.monitored = []
        self.started = []

    def deps(self):
        return sw.RetryDeps(start_monitoring=self.monitored.append,
                            start_next_batch_of_downloads=self.started.append)


def _park(title, key):
    tid = f't-{key}'
    _seed(task_id=tid, batch_id=f'b-{key}',
          track_info={'id': key, 'name': title, 'artists': ['A'], 'album': 'X'})
    download_tasks[tid]['status'] = 'searching'
    assert sw.park(tid, f'b-{key}', 'qobuz')
    return tid


def test_waiting_tracks_retry_oldest_first_one_per_cooldown(world):
    world.set_minutes(qobuz=30)
    _cooling()
    rd = _RetryDeps()
    sw.configure(rd.deps())
    _park('First', 'a')
    world.clock.advance(1)
    _park('Second', 'b')

    assert sw.tick(world.clock()) == 0  # still cooling
    world.clock.advance(30 * 60)
    assert sw.tick(world.clock()) == 1
    assert len(rd.started) == 1
    retry_batch = download_batches[rd.started[0]]
    retry_task = download_tasks[retry_batch['queue'][0]]
    assert retry_task['track_info']['name'] == 'First'
    assert retry_task['_source_wait_id'] == sc.waits()[0]['id']
    assert retry_task['track_index'] >= sw.RETRY_INDEX_BASE
    assert retry_batch['album_context'] == {'name': 'DSOTM'}
    assert 'auto_initiated' in retry_batch and retry_batch['auto_initiated'] is False
    assert rd.monitored == rd.started
    # the head's retry has not claimed yet: the next one still waits its turn
    assert sw.tick(world.clock()) == 0

    # the head runs as its own ticket: it may claim although the queue is full
    with sc.wait_ticket(retry_task['_source_wait_id']):
        sc.settle(sc.claim('qobuz'))
    assert sw.tick(world.clock()) == 0  # one at a time, and qobuz cools again

    retry_task['status'] = 'completed'
    sw.tick(world.clock())
    assert [r['title'] for r in sc.waits()] == ['Second']
    world.clock.advance(30 * 60)
    assert sw.tick(world.clock()) == 1


def test_a_retry_that_finds_it_cooling_again_keeps_its_place(world):
    world.set_minutes(qobuz=30)
    rd = _RetryDeps()
    sw.configure(rd.deps())
    _park('First', 'a')
    first_id = sc.waits()[0]['id']
    world.clock.advance(1)
    _park('Second', 'b')
    sw.tick(world.clock())
    retry_task_id = download_batches[rd.started[0]]['queue'][0]
    download_tasks[retry_task_id]['status'] = 'searching'
    assert sw.park(retry_task_id, rd.started[0], 'qobuz')
    sw.tick(world.clock())  # the finished retry must not drop the re-parked row
    rows = sc.waits()
    assert [r['id'] for r in rows][0] == first_id
    assert rows[0]['status'] in ('waiting', 'running')


def test_a_late_finish_never_drops_a_row_that_waits_again(world):
    """the runner read the row as running; before it closes it, the retry
    parks again. the close must leave the waiting row alone."""
    world.set_minutes(qobuz=30)
    a = _wait('qobuz', 'a')
    sc.mark_running(a, 'retry-1')
    _wait('qobuz', 'a')  # the retry parked again: same track, back to waiting
    assert sc.finish_run(a, 'retry-1') is False
    assert [r['id'] for r in sc.waits()] == [a]
    sc.mark_running(a, 'retry-2')
    assert sc.finish_run(a, 'retry-1') is False  # an older retry's late word
    assert sc.finish_run(a, 'retry-2') is True
    assert sc.waits() == []


def test_switching_the_cooldown_off_releases_everything_waiting(world):
    world.set_minutes(qobuz=30)
    _cooling()
    rd = _RetryDeps()
    sw.configure(rd.deps())
    _park('First', 'a')
    _park('Second', 'b')
    world.set_minutes()
    assert sw.tick(world.clock()) == 2


def test_waiting_tracks_retry_after_a_restart(world):
    world.set_minutes(qobuz=30)
    _cooling()
    _park('First', 'a')
    _restart()
    download_tasks.clear()
    download_batches.clear()
    rd = _RetryDeps()
    sw.configure(rd.deps())
    world.clock.advance(30 * 60)
    assert sw.tick(world.clock()) == 0  # nothing loaded yet: has_waits is memory
    sc.ensure_loaded()  # what the runner thread does first
    assert sw.tick(world.clock()) == 1
    task = download_tasks[download_batches[rd.started[0]]['queue'][0]]
    assert task['track_info']['name'] == 'First'


def test_the_downloads_list_shows_waiting_rows_not_the_parked_task(world, monkeypatch):
    from core.downloads import status
    world.set_minutes(qobuz=30)
    _cooling()
    _park('First', 'a')

    class _Deps:
        get_unverified_download_history = None
        get_persistent_download_history = None
        get_metadata_states = None
        attach_row_art = None

        def make_context_key(self, u, f):
            return f'{u}::{f}'

        def get_cached_transfer_data(self):
            return {}

    body = status.build_unified_downloads_response(50, _Deps())
    rows = body['downloads']
    assert [r['status'] for r in rows] == ['waiting']
    assert rows[0]['waiting']['source'] == 'qobuz'
    batch = next(b for b in body['batches'] if b['batch_id'] == 'b-a')
    assert batch['waiting'] == 1


# ── a picked file (basic search) ───────────────────────────────────────────

def test_a_picked_file_on_a_cooling_source_waits_as_that_file(world, monkeypatch):
    from core.downloads import pinned_batch
    world.set_minutes(qobuz=30)
    _cooling()
    candidate = {'username': 'qobuz', 'filename': '9||Money', 'size': 1, 'title': 'Money'}
    batch_id, (task_id,) = pinned_batch.create_pinned_batch(
        [pinned_batch.PinnedFile(candidate=candidate,
                                 track_info=pinned_batch.simple_track_info(candidate))],
        name='Search', profile_id=1)
    completed = []

    def attempt(task_id, candidates, track, batch_id):
        sw.note_blocked(task_id, 'qobuz', sc.blocked('qobuz'))
        return False

    deps = pinned_batch.PinnedBatchDeps(
        start_monitoring=lambda b: None, submit=lambda fn, *a: fn(*a),
        attempt_download_with_candidates=attempt,
        on_download_completed=lambda b, t, success: completed.append((b, t, success)))
    pinned_batch._run_pinned_task(task_id, batch_id, deps)
    assert download_tasks[task_id]['status'] == 'waiting_source'
    assert completed == [(batch_id, task_id, False)]
    row = sc.waits()[0]
    assert row['kind'] == 'pinned'
    assert sc.wait_payload(row['id'])['candidate']['filename'] == '9||Money'
