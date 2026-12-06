"""every client that calls out sits behind its outage breaker (core/outage.py),
a paused service fails at once without waiting on the client's own rate
limiter, the clients' own cooldowns keep working, and the loops that walk a
queue wait out a pause instead of burning through it."""

from __future__ import annotations

import inspect
import time
import urllib.request

import pytest
import requests
from requests.adapters import BaseAdapter

from core import listenbrainz_public as _lbp
from core import outage

# conftest stubs listenbrainz_public._get for every test; the real one, taken
# at import, before any fixture runs
_REAL_LB_GET = _lbp._get


class Recorder(BaseAdapter):
    def __init__(self, status=200):
        super().__init__()
        self.calls = 0
        self.status = status

    def send(self, request, **kwargs):
        self.calls += 1
        r = requests.Response()
        r.status_code = self.status
        r.url = request.url
        r._content = b'{}'
        return r

    def close(self):
        pass


def _guarded(session, key):
    """the session's https adapter is the breaker, for key, around a recorder"""
    adapter = session.adapters['https://']
    assert isinstance(adapter, outage._GuardAdapter), f"{key}: session not guarded"
    assert adapter.outage_key == key
    rec = Recorder()
    adapter.inner = rec
    return rec


def _paused_session_fails_fast(session, key):
    rec = _guarded(session, key)
    outage.get(key).trip('could not connect')
    with pytest.raises(outage.ServicePausedError):
        session.get('https://example.invalid/x', timeout=1)
    assert rec.calls == 0
    outage.resume(key)
    session.get('https://example.invalid/x', timeout=1)
    assert rec.calls == 1


# ── each client's session ──

def test_musicbrainz_session_is_guarded():
    from core.musicbrainz_client import MusicBrainzClient
    _paused_session_fails_fast(MusicBrainzClient().session, 'musicbrainz')


def test_deezer_session_is_guarded_and_keeps_its_retry_adapter():
    from core.deezer_client import DeezerClient
    client = DeezerClient()
    inner = client.session.adapters['https://'].inner
    assert inner.max_retries.total == 3   # the client's own urllib3 retries survive
    _paused_session_fails_fast(client.session, 'deezer')


def test_lastfm_session_is_guarded():
    from core.lastfm_client import LastFMClient
    _paused_session_fails_fast(LastFMClient(api_key='k').session, 'lastfm')


def test_itunes_session_is_guarded():
    from core.itunes_client import iTunesClient
    _paused_session_fails_fast(iTunesClient().session, 'itunes')


def test_discogs_session_is_guarded():
    from core.discogs_client import DiscogsClient
    _paused_session_fails_fast(DiscogsClient(token='t').session, 'discogs')


def test_audiodb_session_is_guarded():
    from core.audiodb_client import AudioDBClient
    _paused_session_fails_fast(AudioDBClient().session, 'audiodb')


def test_listenbrainz_session_is_guarded():
    from core.listenbrainz_client import ListenBrainzClient
    _paused_session_fails_fast(ListenBrainzClient(token='', base_url='https://lb.invalid/1').session,
                               'listenbrainz')


def test_amazon_session_is_guarded():
    from core.amazon_client import AmazonClient
    _paused_session_fails_fast(AmazonClient(base_url='https://amazon.invalid').session, 'amazon')


def test_spotify_sessions_are_guarded():
    # spotipy builds its session inside; both places that make one guard it
    from core import spotify_client
    from core.metadata import registry
    main = inspect.getsource(spotify_client)
    assert "            guard_session(getattr(self.sp, '_session', None), 'spotify')\n" in main.replace('\r\n', '\n')
    per_profile = inspect.getsource(registry)
    assert "        guard_session(getattr(profile_client.sp, '_session', None), 'spotify')\n" in per_profile.replace('\r\n', '\n')


def test_spotipy_session_is_a_real_session_we_can_guard():
    import spotipy
    sp = spotipy.Spotify(auth='x', retries=0, requests_timeout=15)
    outage.guard_session(sp._session, 'spotify')
    _paused_session_fails_fast(sp._session, 'spotify')


# ── a paused service skips the client's own rate limiter ──

def _paused_skips_the_wait(module, key, monkeypatch, interval_names=('MIN_API_INTERVAL',)):
    for name in interval_names:
        monkeypatch.setattr(module, name, 5.0)
    monkeypatch.setattr(module, '_last_api_call_time', time.time())
    outage.get(key).trip('could not connect')
    wrapped = module.rate_limited(lambda *a, **k: 'ran')
    started = time.monotonic()
    assert wrapped() == 'ran'
    assert time.monotonic() - started < 1.0


def test_lastfm_paused_skips_its_wait(monkeypatch):
    from core import lastfm_client
    _paused_skips_the_wait(lastfm_client, 'lastfm', monkeypatch)


def test_itunes_paused_skips_its_wait(monkeypatch):
    from core import itunes_client
    _paused_skips_the_wait(itunes_client, 'itunes', monkeypatch)


def test_audiodb_paused_skips_its_wait(monkeypatch):
    from core import audiodb_client
    _paused_skips_the_wait(audiodb_client, 'audiodb', monkeypatch)


def test_discogs_paused_skips_its_wait(monkeypatch):
    from core import discogs_client
    _paused_skips_the_wait(discogs_client, 'discogs', monkeypatch,
                           ('MIN_API_INTERVAL', 'MIN_API_INTERVAL_AUTH'))


def test_spotify_paused_skips_its_wait(monkeypatch):
    from core import spotify_client
    monkeypatch.setattr(spotify_client, '_get_min_api_interval', lambda: 5.0)
    monkeypatch.setattr(spotify_client, '_last_api_call_time', time.time())
    monkeypatch.setattr(spotify_client, '_is_globally_rate_limited', lambda: False)
    outage.get('spotify').trip('could not connect')
    wrapped = spotify_client.rate_limited(lambda: 'ran')
    started = time.monotonic()
    assert wrapped() == 'ran'
    assert time.monotonic() - started < 1.0


def test_deezer_paused_takes_no_slot(monkeypatch):
    from core import deezer_client, deezer_throttle
    slots = []
    monkeypatch.setattr(deezer_throttle, 'wait_for_slot', lambda *a, **k: slots.append(1))
    outage.get('deezer').trip('could not connect')
    assert deezer_client.rate_limited(lambda: 'ran')() == 'ran'
    assert slots == []
    outage.resume('deezer')
    deezer_client.rate_limited(lambda: 'ran')()
    assert slots == [1]


def test_deezer_api_get_answers_none_when_paused():
    from core.deezer_client import DeezerClient
    client = DeezerClient()
    rec = _guarded(client.session, 'deezer')
    outage.get('deezer').trip('could not connect')
    assert client._api_get('artist/27', use_token=False) is None
    assert rec.calls == 0


def test_spotify_never_retries_a_pause(monkeypatch):
    # whatever its text says: a pause is not a 503 to wait out
    from core import spotify_client
    sleeps = []
    monkeypatch.setattr(spotify_client.time, 'sleep', lambda s: sleeps.append(s))
    monkeypatch.setattr(spotify_client, '_get_min_api_interval', lambda: 0.0)
    monkeypatch.setattr(spotify_client, '_is_globally_rate_limited', lambda: False)
    calls = []

    def paused():
        calls.append(1)
        raise outage.ServicePausedError('spotify', 'Spotify', 0, 'HTTP 503 server error')

    with pytest.raises(outage.ServicePausedError):
        spotify_client.rate_limited(paused)()
    assert calls == [1]
    assert sleeps == []


def test_spotify_still_handles_its_own_429(monkeypatch):
    # the ban stays spotify_client's: a 429 goes through its own retry
    from core import spotify_client
    sleeps = []
    monkeypatch.setattr(spotify_client.time, 'sleep', lambda s: sleeps.append(s))
    monkeypatch.setattr(spotify_client, '_get_min_api_interval', lambda: 0.0)
    monkeypatch.setattr(spotify_client, '_is_globally_rate_limited', lambda: False)
    monkeypatch.setattr(spotify_client, '_set_global_rate_limit', lambda *a, **k: None)
    tries = []

    def limited():
        tries.append(1)
        err = requests.exceptions.HTTPError('429')
        err.response = requests.Response()
        err.response.status_code = 429
        raise err

    with pytest.raises(requests.exceptions.HTTPError):
        spotify_client.rate_limited(limited)()
    assert len(tries) == 6 and len(sleeps) == 5
    assert outage.get('spotify').snapshot()['paused'] is False


# ── musicbrainz: its own pacing and retries keep working, a pause skips both ──

def test_musicbrainz_pause_is_not_transient():
    from core.musicbrainz_client import _is_transient_musicbrainz_error
    assert _is_transient_musicbrainz_error(
        outage.ServicePausedError('musicbrainz', 'MusicBrainz', 0, 'HTTP 503')) is False


def test_musicbrainz_paused_skips_the_slot_queue(monkeypatch):
    from core import musicbrainz_client
    slots = []
    monkeypatch.setattr(musicbrainz_client, '_wait_for_musicbrainz_slot', lambda *a, **k: slots.append(1))
    client = musicbrainz_client.MusicBrainzClient()
    rec = _guarded(client.session, 'musicbrainz')
    outage.get('musicbrainz').trip('could not connect')
    with pytest.raises(outage.ServicePausedError):
        client._get('/artist/x')
    assert slots == [] and rec.calls == 0


def test_musicbrainz_rate_limit_503_never_pauses(monkeypatch):
    # musicbrainz says "slow down" with a 503: its adaptive pacing owns that
    from core import musicbrainz_client
    monkeypatch.setattr(musicbrainz_client, '_wait_for_musicbrainz_slot', lambda *a, **k: None)
    monkeypatch.setattr(musicbrainz_client.time, 'sleep', lambda s: None)
    client = musicbrainz_client.MusicBrainzClient()
    rec = _guarded(client.session, 'musicbrainz')
    rec.status = 503
    for _ in range(10):
        with pytest.raises(requests.exceptions.HTTPError):
            client._get('/artist/x')
    assert rec.calls == 10 * (client.max_retries + 1)   # its own retries still ran
    assert outage.get('musicbrainz').snapshot()['paused'] is False


# ── the rest that call out ──

def test_concerts_paused_answers_with_the_reason(monkeypatch):
    from core import concerts_client
    gets = []
    monkeypatch.setattr(concerts_client, '_cfg', lambda path, default='': 'key')
    monkeypatch.setattr(concerts_client.requests, 'get', lambda *a, **k: gets.append(a))
    concerts_client.clear_cache()
    outage.get('ticketmaster').trip('could not connect')
    out = concerts_client.ticketmaster_upcoming('Radiohead')
    assert 'paused' in out['error'] and gets == []
    outage.get('setlistfm').trip('could not connect')
    out = concerts_client.setlistfm_recent('Radiohead')
    assert 'paused' in out['error'] and gets == []


def test_fanart_paused_returns_nothing_without_asking(monkeypatch):
    from core.metadata import artist_artwork
    gets = []
    monkeypatch.setattr(artist_artwork.requests, 'get', lambda *a, **k: gets.append(a))
    outage.get('fanart').trip('could not connect')
    assert artist_artwork.fanart_images('mbid', 'key') == {'photos': [], 'backgrounds': []}
    assert gets == []


def test_cover_art_archive_fetches_are_guarded(monkeypatch):
    from core.metadata import art_lookup, artwork
    opened = []
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **k: opened.append(a))
    outage.get('coverartarchive').trip('could not connect')
    with pytest.raises(outage.ServicePausedError):
        artwork._art_urlopen('https://coverartarchive.org/release/x/front-1200', 'req')
    with pytest.raises(outage.ServicePausedError):
        art_lookup._fetch_caa_release('x')
    assert opened == []
    # the bare original is not counted or blocked: archive.org refuses it
    # often while the 1200px copy works, and it has its own cooldown
    artwork._art_urlopen('https://coverartarchive.org/release/x/front', 'req', original=True)
    # other hosts never go through the archive's breaker
    artwork._art_urlopen('https://i.scdn.co/image/x', 'req')
    assert len(opened) == 2


def test_caa_front_check_keeps_the_link_when_paused(monkeypatch):
    from core.library2 import provider_adapters
    opened = []
    monkeypatch.setattr(urllib.request, 'urlopen', lambda *a, **k: opened.append(a))
    outage.get('coverartarchive').trip('could not connect')
    assert provider_adapters._caa_front_answer('release', 'x') is True
    assert opened == []


def test_listenbrainz_public_labs_has_its_own_breaker(monkeypatch):
    from core import listenbrainz_public as lbp
    asked = []

    class S:
        def get(self, url, **k):
            asked.append(url)
            r = requests.Response()
            r.status_code = 404
            return r

    monkeypatch.setattr(lbp, '_session', S())
    monkeypatch.setattr(lbp, '_get', _REAL_LB_GET)
    outage.get('listenbrainz').trip('could not connect')
    assert lbp._get(lbp.API + '/x') is None
    assert asked == []
    lbp._get(lbp.LABS + '/y')   # labs is still asked
    assert asked == [lbp.LABS + '/y']


# ── the loops that walk a queue wait out a pause ──

WORKERS = [
    ('core.musicbrainz_worker', 'MusicBrainzWorker', 'musicbrainz'),
    ('core.deezer_worker', 'DeezerWorker', 'deezer'),
    ('core.spotify_worker', 'SpotifyWorker', 'spotify'),
    ('core.itunes_worker', 'iTunesWorker', 'itunes'),
    ('core.lastfm_worker', 'LastFMWorker', 'lastfm'),
    ('core.audiodb_worker', 'AudioDBWorker', 'audiodb'),
    ('core.discogs_worker', 'DiscogsWorker', 'discogs'),
    ('core.amazon_worker', 'AmazonWorker', 'amazon'),
]


@pytest.mark.parametrize('module_name,cls_name,key', WORKERS)
def test_enrichment_worker_waits_while_its_service_is_paused(monkeypatch, module_name, cls_name, key):
    import importlib
    module = importlib.import_module(module_name)
    worker = getattr(module, cls_name).__new__(getattr(module, cls_name))
    worker.paused = False
    worker.should_stop = False
    worker._stop_event = None
    worker.stats = {'matched': 0, 'not_found': 0, 'pending': 0, 'errors': 0}
    taken = []
    worker._get_next_item = lambda *a, **k: taken.append(1)
    outage.get(key).trip('could not connect')

    def sleep(_event, seconds):
        worker.should_stop = True

    monkeypatch.setattr(module, 'interruptible_sleep', sleep)
    worker._run()
    assert taken == [], f'{cls_name} took an item while {key} was paused'


def test_repair_job_waits_out_a_declared_service():
    from core.repair_jobs.base import JobContext
    stops = []

    def should_stop():
        stops.append(1)
        return len(stops) > 3

    ctx = JobContext(db=None, transfer_folder='', config_manager=None,
                     should_stop=should_stop, outage_services=('musicbrainz',))
    assert ctx.waiting_on_outage() is False
    outage.get('musicbrainz').trip('could not connect')
    assert ctx.waiting_on_outage() is True
    assert ctx.wait_if_paused() is True   # waited until told to stop
    assert len(stops) > 3


def test_repair_job_without_services_never_waits():
    from core.repair_jobs.base import JobContext
    ctx = JobContext(db=None, transfer_folder='', config_manager=None, should_stop=lambda: False)
    outage.get('musicbrainz').trip('could not connect')
    assert ctx.waiting_on_outage() is False
    assert ctx.wait_if_paused() is False


def test_repair_worker_hands_the_jobs_services_to_the_context():
    from core.repair_worker import RepairWorker
    src = inspect.getsource(RepairWorker._run_job).replace('\r\n', '\n')
    assert "            outage_services=tuple(getattr(job, 'outage_services', ()) or ()),\n" in src


@pytest.mark.parametrize('module_name,cls_name', [
    ('core.repair_jobs.mbid_mismatch_detector', 'MbidMismatchDetectorJob'),
    ('core.repair_jobs.album_release_year_repair', 'AlbumReleaseYearRepairJob'),
    ('core.repair_jobs.compilation_origins', 'CompilationOriginsJob'),
])
def test_musicbrainz_jobs_declare_it(module_name, cls_name):
    import importlib
    cls = getattr(importlib.import_module(module_name), cls_name)
    assert cls.outage_services == ('musicbrainz',)
