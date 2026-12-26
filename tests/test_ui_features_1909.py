"""#1909 (neonmaus): soulsync shows every feature to everyone and new users
find it overwhelming. each profile can now hide the parts it doesn't use, with
a simple and a full preset. these pin the rules and the real routes.
"""

from __future__ import annotations

import json
import os
import tempfile

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-features-')
os.environ['DATABASE_PATH'] = os.path.join(_TMP, 'features.db')
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

from core import ui_features as uf  # noqa: E402


# ── pure rules ───────────────────────────────────────────────────────────────

def test_the_core_can_never_be_hidden():
    """search, library, watchlist, wishlist, downloads and settings are what
    soulsync is. no feature owns them, so no choice can hide them."""
    owned = {p for f in uf.FEATURES for p in f['pages']}
    for page in ('dashboard', 'search', 'library', 'watchlist', 'wishlist',
                 'active-downloads', 'settings', 'help', 'issues', 'requests'):
        assert page not in owned
    # the video side's own core, the same rule (#1909 follow-up)
    for page in ('video-dashboard', 'video-search', 'video-library', 'video-watchlist',
                 'video-wishlist', 'video-downloads', 'video-settings', 'video-help'):
        owners = [f['id'] for f in uf.FEATURES if page in f['pages']]
        assert owners == ['video'], f'{page} hides with more than the video side: {owners}'


def test_video_extras_hide_on_their_own():
    pages = uf.hidden_pages(['video_discover', 'video_calendar'])
    assert pages == ['video-discover', 'video-calendar']
    # simple already drops the whole video side, these go with it
    assert {'video_discover', 'video_calendar'} <= set(uf.PRESETS['simple'])
    # setup with video picked keeps them
    assert 'video_calendar' not in uf.off_from_purposes(['video'])


def test_simple_is_what_the_thread_asked_for():
    """neonmaus: downloading, library, artist following, discover and
    playlists for plexamp. simple keeps discover, playlist sync and import
    (the inbox unmatched downloads wait in) on top of the core."""
    on = [fid for fid in uf.FEATURE_IDS if fid not in uf.PRESETS['simple']]
    assert on == ['discover', 'charts', 'news', 'playlists', 'import']
    assert uf.PRESETS['full'] == []


def test_off_list_is_cleaned():
    assert uf.normalize_off(['video', 'nope', 'video', 'chat']) == ['video', 'chat']
    assert uf.normalize_off('["podcasts"]') == ['podcasts']
    # anything unreadable is the shipped app, never a blank sidebar
    assert uf.normalize_off(None) == []
    assert uf.normalize_off('not json') == []
    assert uf.normalize_off({'video': True}) == []


def test_charts_and_news_hide_on_their_own_and_with_discover():
    """the pills up top of discover. each one hides on its own, and hiding
    discover takes all three, they live under it."""
    assert uf.hidden_pages(['charts']) == ['charts']
    assert uf.hidden_pages(['news']) == ['news']
    assert uf.hidden_pages(['discover']) == ['discover', 'charts', 'news']
    # a music-only setup keeps them, a video-only one drops them with discover
    assert not {'charts', 'news'} & set(uf.off_from_purposes(['music']))
    assert {'charts', 'news'} <= set(uf.off_from_purposes(['video']))


def test_preset_detection():
    assert uf.preset_for([]) == 'full'
    assert uf.preset_for(list(reversed(uf.PRESETS['simple']))) == 'simple'
    assert uf.preset_for(['chat']) == 'custom'


def test_hidden_pages_follow_the_features():
    pages = uf.hidden_pages(['video', 'chat'])
    assert 'video-dashboard' in pages and 'chat' in pages
    # video-chat is owned by both, listed once
    assert pages.count('video-chat') == 1
    assert uf.hidden_pages([]) == []


def test_setup_answer_hides_what_wasnt_picked():
    """setup asks what soulsync is for and then used to show everything
    anyway. music only now means no podcasts, audiobooks, video or games side."""
    assert uf.off_from_purposes(['music']) == ['podcasts', 'audiobooks', 'video', 'games']
    # youtube channels live on the video side
    assert 'video' not in uf.off_from_purposes(['music', 'youtube'])
    # picking games keeps the games side on
    assert 'games' not in uf.off_from_purposes(['music', 'games'])
    # picking everything hides nothing
    assert uf.off_from_purposes(['music', 'video', 'podcasts', 'audiobooks', 'games']) == []
    # a video-only install drops the music extras but keeps the core
    off = uf.off_from_purposes(['video'])
    assert 'discover' in off and 'video' not in off and 'games' in off


class _FakeDb:
    def __init__(self, broken=False):
        self.rows, self.broken = {}, broken

    def set_metadata(self, k, v):
        if not self.broken:
            self.rows[k] = v

    def get_metadata(self, k):
        return self.rows.get(k)


def test_save_reads_back_and_refuses_a_lost_write():
    """set_metadata logs and swallows a failed write. the save must not say
    saved when nothing was written."""
    db = _FakeDb()
    assert uf.save_off(db, 3, ['chat', 'bogus']) == ['chat']
    assert json.loads(db.rows['ui_features_off:3']) == ['chat']
    assert uf.load_off(db, 3) == ['chat']
    with pytest.raises(RuntimeError):
        uf.save_off(_FakeDb(broken=True), 3, ['chat'])


def test_setup_seeds_once_and_never_overwrites_a_choice():
    db = _FakeDb()
    assert uf.seed_from_purposes(db, 1, ['music']) == ['podcasts', 'audiobooks', 'video', 'games']
    # someone turns podcasts back on by hand, then setup runs again
    uf.save_off(db, 1, ['audiobooks', 'video'])
    assert uf.seed_from_purposes(db, 1, ['music']) is None
    assert uf.load_off(db, 1) == ['audiobooks', 'video']
    assert uf.seed_from_purposes(db, None, ['music']) is None


def test_profiles_dont_share_a_choice():
    db = _FakeDb()
    uf.save_off(db, 2, ['video'])
    assert uf.load_off(db, 3) == []
    assert uf.load_off(db, None) == []


# ── routes, for real ─────────────────────────────────────────────────────────

web_server = pytest.importorskip('web_server')


@pytest.fixture
def db():
    return web_server.get_database()


def _client(pid):
    c = web_server.app.test_client()
    with c.session_transaction() as s:
        s['profile_id'] = pid
    return c


def test_routes_save_per_profile(db):
    a = db.create_profile(name=f'a_{os.urandom(3).hex()}')
    b = db.create_profile(name=f'b_{os.urandom(3).hex()}')
    ca, cb = _client(a), _client(b)

    first = ca.get('/api/profiles/me/features').get_json()
    assert first['success'] and first['off'] == [] and first['preset'] == 'full'
    # never chose: the dashboard offers the picker
    assert first['chosen'] is False
    assert {f['id'] for f in first['features']} == set(uf.FEATURE_IDS)

    r = ca.post('/api/profiles/me/features', json={'preset': 'simple'}).get_json()
    assert r['preset'] == 'simple' and 'video-dashboard' in r['hidden_pages']
    assert r['chosen'] is True
    # "keep everything" is a choice too, the offer doesn't come back
    ca.post('/api/profiles/me/features', json={'preset': 'full'})
    assert ca.get('/api/profiles/me/features').get_json()['chosen'] is True

    # b never sees a's choice
    assert cb.get('/api/profiles/me/features').get_json()['off'] == []

    r = cb.post('/api/profiles/me/features', json={'off': ['chat', 'junk']}).get_json()
    assert r['off'] == ['chat'] and r['preset'] == 'custom'

    r = cb.post('/api/profiles/me/features', json={'purposes': ['music']}).get_json()
    assert r['off'] == ['podcasts', 'audiobooks', 'video', 'games']


def test_bad_payloads_are_refused(db):
    pid = db.create_profile(name=f'c_{os.urandom(3).hex()}')
    c = _client(pid)
    assert c.post('/api/profiles/me/features', json={'preset': 'tiny'}).status_code == 400
    assert c.post('/api/profiles/me/features', json={}).status_code == 400
    assert c.get('/api/profiles/me/features').get_json()['off'] == []


def test_deleting_a_profile_drops_its_choice(db):
    pid = db.create_profile(name=f'd_{os.urandom(3).hex()}')
    _client(pid).post('/api/profiles/me/features', json={'preset': 'simple'})
    assert uf.load_off(db, pid) == uf.PRESETS['simple']
    assert _client(1).delete(f'/api/profiles/{pid}').get_json()['success']
    assert uf.load_off(db, pid) == []


def test_finishing_setup_hides_what_wasnt_picked(db):
    """the purpose step promised the rest would be out of the way. finishing
    setup as a music-only install now hides podcasts, audiobooks and video.
    (finishing setup is the admin's: an admin profile runs it)"""
    pid = db.create_profile(name=f'e_{os.urandom(3).hex()}', is_admin=True)
    c = _client(pid)
    assert c.post('/api/setup/complete', json={'purposes': ['music', 'podcasts']}).get_json()['success']
    assert uf.load_off(db, pid) == ['audiobooks', 'video', 'games']


def test_only_an_admin_sees_or_sets_the_background_pause(db):
    """jobs are install-wide, so pausing them is an admin call."""
    member = db.create_profile(name=f'm_{os.urandom(3).hex()}')
    cm, ca = _client(member), _client(1)
    assert 'background' not in cm.get('/api/profiles/me/features').get_json()
    r = cm.post('/api/profiles/me/features/background', json={'feature': 'podcasts', 'paused': True})
    assert r.status_code == 403

    body = ca.get('/api/profiles/me/features').get_json()
    # video too since #2523, games since #2783, music since #3051
    assert set(body['background']) == {'podcasts', 'audiobooks', 'video', 'games', 'music'}
    r = ca.post('/api/profiles/me/features/background', json={'feature': 'podcasts', 'paused': True})
    assert r.get_json()['background']['podcasts']['paused'] is True
    assert ca.post('/api/profiles/me/features/background',
                   json={'feature': 'discover', 'paused': True}).status_code == 400
    ca.post('/api/profiles/me/features/background', json={'feature': 'podcasts', 'paused': False})
