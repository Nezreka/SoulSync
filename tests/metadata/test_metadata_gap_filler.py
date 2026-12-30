import sys
import time
import types
from types import SimpleNamespace

import pytest

# Stub optional Spotify dependency so the metadata package can import in tests.
if 'spotipy' not in sys.modules:
    spotipy = types.ModuleType('spotipy')
    oauth2 = types.ModuleType('spotipy.oauth2')

    class _DummySpotify:
        pass

    class _DummyOAuth:
        pass

    spotipy.Spotify = _DummySpotify
    oauth2.SpotifyOAuth = _DummyOAuth
    oauth2.SpotifyClientCredentials = _DummyOAuth
    spotipy.oauth2 = oauth2
    sys.modules['spotipy'] = spotipy
    sys.modules['spotipy.oauth2'] = oauth2

if 'core.settings' not in sys.modules:
    config_mod = types.ModuleType('config')
    settings_mod = types.ModuleType('core.settings')

    class _DummyConfigManager:
        def get(self, key, default=None):
            return default

        def get_active_media_server(self):
            return "plex"

    settings_mod.config_manager = _DummyConfigManager()
    config_mod.settings = settings_mod
    sys.modules['config'] = config_mod
    sys.modules['core.settings'] = settings_mod

from core.repair_jobs import metadata_gap_filler as mgf


class _FakeTrackClient:
    def __init__(self, source_name, isrc=None):
        self.source_name = source_name
        self.isrc = isrc
        self.calls = []

    def get_track_details(self, track_id):
        self.calls.append(track_id)
        if self.isrc is None:
            return None
        return {
            'id': track_id,
            'external_ids': {'isrc': self.isrc},
        }


class _FakeMBClient:
    """MusicBrainz itself: the matching in between is the real one"""

    def __init__(self, recordings=(), by_isrc=()):
        self.recordings, self.by_isrc = list(recordings), list(by_isrc)
        self.calls = []

    def search_recording(self, title, artist_name=None, limit=1, **_):
        self.calls.append((title, artist_name))
        return self.recordings

    def search_recording_by_artist_mbid(self, *_args, **_kwargs):
        return []

    def search_artist(self, *_args, **_kwargs):
        return []

    def lookup_recordings_by_isrc(self, _isrc, **_):
        return self.by_isrc


def _recording(mbid, title='Track Title', artist='Artist', length=200000, score=100):
    return {'id': mbid, 'title': title, 'length': length, 'score': score,
            'artist-credit': [{'name': artist, 'artist': {'id': f'id-{artist}', 'name': artist}}]}


@pytest.fixture
def db(tmp_path):
    """one song on disk, 3:20 long, matched at two sources"""
    from database.music_database import MusicDatabase
    from tests.lib2_seed import track

    db = MusicDatabase(str(tmp_path / 'music.db'))
    with db._get_connection() as conn:
        track(conn, 'Artist', 'Album', 'Track Title', duration=200000,
              external_ids='{"spotify": "sp-1", "deezer": "dz-1"}')
        conn.commit()
    return db


def _make_context(db, *recordings, by_isrc=()):
    findings = []
    return SimpleNamespace(
        db=db,
        config_manager=SimpleNamespace(get=lambda _key, default=None: default),
        check_stop=lambda: False,
        wait_if_paused=lambda: False,
        update_progress=lambda *args, **kwargs: None,
        report_progress=lambda *args, **kwargs: None,
        sleep_or_stop=lambda seconds: False,
        mb_client=_FakeMBClient(recordings, by_isrc),
        create_finding=lambda **kwargs: (findings.append(kwargs) or True),
        findings=findings,
    )


def _found(context):
    """the MusicBrainz ids a run proposes for songs no other source knows"""
    with context.db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET external_ids='{}'")
        conn.commit()
    mgf.MetadataGapFillerJob().scan(context)
    return [one['details']['found_fields'].get('musicbrainz_recording_id') for one in context.findings]


def test_metadata_gap_filler_prefers_primary_track_source(monkeypatch, db):
    context = _make_context(db, _recording('mb-recording'))

    spotify_client = _FakeTrackClient('spotify', isrc='SP-ISRC')
    deezer_client = _FakeTrackClient('deezer', isrc='DZ-ISRC')
    itunes_client = _FakeTrackClient('itunes', isrc=None)

    monkeypatch.setattr(mgf, 'get_primary_source', lambda: 'deezer')
    monkeypatch.setattr(
        mgf,
        'get_client_for_source',
        lambda source: {'spotify': spotify_client, 'deezer': deezer_client, 'itunes': itunes_client}.get(source),
    )

    result = mgf.MetadataGapFillerJob().scan(context)

    assert result.findings_created == 1
    assert deezer_client.calls == ['dz-1']
    assert spotify_client.calls == []
    assert context.findings[0]['details']['found_fields']['isrc'] == 'DZ-ISRC'
    assert context.findings[0]['details']['resolved_source'] == 'deezer'
    assert context.findings[0]['details']['resolved_track_id'] == 'dz-1'


def test_metadata_gap_filler_skips_track_detail_lookup_when_isrc_disabled(monkeypatch, db):
    context = _make_context(db, _recording('mb-recording'))

    spotify_client = _FakeTrackClient('spotify', isrc='SP-ISRC')
    deezer_client = _FakeTrackClient('deezer', isrc='DZ-ISRC')

    monkeypatch.setattr(mgf, 'get_primary_source', lambda: 'deezer')
    monkeypatch.setattr(
        mgf,
        'get_client_for_source',
        lambda source: {'spotify': spotify_client, 'deezer': deezer_client}.get(source),
    )

    job = mgf.MetadataGapFillerJob()
    monkeypatch.setattr(job, '_get_settings', lambda context: {'fill_isrc': False, 'fill_musicbrainz_id': True})

    result = job.scan(context)

    assert result.findings_created == 1
    assert spotify_client.calls == []
    assert deezer_client.calls == []
    assert context.findings[0]['details']['found_fields']['musicbrainz_recording_id'] == 'mb-recording'


@pytest.mark.parametrize('stranger', [
    _recording('live', title='Track Title (Live)'),
    _recording('remix', title='Track Title (Someone Remix)'),
    _recording('cover', artist='Somebody Else', score=60),
    _recording('long-cut', length=260000),
    _recording('other-song', title='Another Song Entirely'),
])
def test_the_first_hit_is_not_the_song_for_being_first(db, stranger):
    assert _found(_make_context(db, stranger)) == []


def test_the_right_one_behind_a_stranger_is_found(db):
    assert _found(_make_context(db, _recording('live', title='Track Title (Live)'), _recording('right'))) == ['right']


def test_the_code_of_the_file_goes_before_the_name(db):
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET isrc='GBAHS1300498'")
        conn.commit()
    context = _make_context(db, _recording('same-name'), by_isrc=[_recording('by-code')])
    assert _found(context) == ['by-code']


def test_the_singer_is_asked_before_the_artist_of_the_album(db):
    from tests.lib2_seed import track
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET musicbrainz_id='has-one'")
        track(conn, 'Composer', 'Soundtrack', 'Song Of The Film', credit='Singer', duration=100000)
        conn.commit()
    context = _make_context(db)
    assert _found(context) == []
    assert context.mb_client.calls == [('Song Of The Film', 'Singer'), ('Song Of The Film', 'Composer')]


def test_an_isrc_comes_only_from_a_match_that_is_the_song(monkeypatch, db):
    """the stored match is a live take: its code would name that take from now on"""
    details = {'dz-1': {'id': 'dz-1', 'name': 'Track Title (Live)', 'artists': ['Artist'],
                        'duration_ms': 200000, 'external_ids': {'isrc': 'USAAA0000001'}},
               'sp-1': {'id': 'sp-1', 'name': 'Track Title', 'artists': ['Artist'],
                        'duration_ms': 200000, 'external_ids': {'isrc': 'USAAA0000002'}}}
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_track_files SET tags_json=?",
                     ('{"title": "Track Title", "artist": "Artist", "duration_ms": 200000}',))
        conn.commit()
    monkeypatch.setattr(mgf, 'get_primary_source', lambda: 'deezer')
    monkeypatch.setattr(mgf, 'get_client_for_source',
                        lambda source: SimpleNamespace(get_track_details=lambda its_id: details[its_id]))
    context = _make_context(db)
    mgf.MetadataGapFillerJob().scan(context)
    assert [(one['details']['found_fields'], one['details']['resolved_source']) for one in context.findings] == [
        ({'isrc': 'USAAA0000002'}, 'spotify')]


@pytest.fixture
def worker(db):
    from core.repair_worker import RepairWorker
    return RepairWorker(db)


def _open(worker, mbid):
    worker._create_finding(
        job_id='metadata_gap_filler', finding_type='metadata_gap', severity='info', entity_type='track',
        entity_id='lib2:1', file_path=None, title='Missing metadata', description='',
        details={'found_fields': {'musicbrainz_recording_id': mbid}})


def _pending(db):
    with db._get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM repair_findings WHERE status='pending'").fetchone()[0]


def test_a_proposal_that_no_longer_holds_is_closed(db, worker):
    """filed when the first hit was taken as it came"""
    _open(worker, 'first-hit')
    assert _found(_make_context(db, _recording('live', title='Track Title (Live)'))) == []
    assert _pending(db) == 0


def test_a_source_that_is_paused_closes_nothing(db, worker):
    """nothing goes out to a paused service, so there is no failed request to
    count: the pause itself says that nobody was asked"""
    from core.outage import Breaker, BreakerConfig, ServicePausedError
    _open(worker, 'an-answer')
    context = _make_context(db)
    breaker = Breaker('test', BreakerConfig('Test'))
    breaker._open, breaker._until, breaker._reason = True, time.time() + 3600, 'server error'
    with pytest.raises(ServicePausedError):
        breaker.check()
    context.mb_client.search_recording = lambda *_args, **_kwargs: breaker.check()
    assert _found(context) == []
    assert _pending(db) == 1


def test_a_run_that_did_not_ask_closes_nothing(db, worker):
    """its MusicBrainz half is switched off"""
    _open(worker, 'an-answer')
    context = _make_context(db)
    context.config_manager = SimpleNamespace(get=lambda key, default=None: (
        {'fill_musicbrainz_id': False} if key == 'repair.jobs.metadata_gap_filler.settings' else default))
    assert _found(context) == []
    assert _pending(db) == 1


def test_a_proposal_fills_a_gap_and_replaces_nothing(db, worker):
    details = {'found_fields': {'musicbrainz_recording_id': 'proposed', 'isrc': 'USAAA0000001'}}
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_tracks SET musicbrainz_id='matched-since'")
        conn.commit()
    assert worker._fix_metadata_gap('track', 'lib2:1', None, details)['success']
    assert worker._fix_metadata_gap('track', 'lib2:1', None, details)['action'] == 'already_filled'
    with db._get_connection() as conn:
        assert tuple(conn.execute("SELECT musicbrainz_id, isrc FROM lib2_tracks").fetchone()) == (
            'matched-since', 'USAAA0000001')


def test_an_applied_id_is_a_match_like_any_other(db, worker):
    """the queue's ledger knows it too"""
    from core.library2.worker_support import stored_provider_id
    worker._fix_metadata_gap('track', 'lib2:1', None, {'found_fields': {'musicbrainz_recording_id': 'right'}})
    with db._get_connection() as conn:
        assert stored_provider_id(conn, 'track', 1, 'musicbrainz') == 'right'
        assert conn.execute("SELECT status FROM lib2_provider_attempts WHERE entity_type='track'"
                            " AND service='musicbrainz'").fetchone()[0] == 'matched'
