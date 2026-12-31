"""a member's own api key on /api/v1 (#3064): their wishlist, their watchlist,
the searches that find what to add, and nothing else of v1. the profile is
always the key's, and what the web refuses the member the key refuses too."""

from __future__ import annotations

import os
import tempfile
from types import SimpleNamespace

import pytest

_TMP = tempfile.mkdtemp(prefix='soulsync-testdb-pkeysv1-')
os.environ.setdefault('DATABASE_PATH', os.path.join(_TMP, 'k.db'))
os.environ['SOULSYNC_TEST_DB_READY'] = '1'

web_server = pytest.importorskip('web_server')

from core.security import devices, oidc_only, profile_keys as PK, session_epoch  # noqa: E402
from tests import auth_upgrades_fixtures as F  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    devices._reset_for_tests()
    session_epoch._reset_for_tests()
    PK._reset_for_tests()
    monkeypatch.delenv(oidc_only.OVERRIDE_ENV, raising=False)
    oidc_only.reload_override_for_tests()
    from api import limiter
    limiter.reset()
    snap = F.snapshot(web_server)
    yield
    F.restore(web_server, snap)


def _db():
    return web_server.get_database()


class _Person:
    """a profile with a key, calling v1"""

    def __init__(self, scope=PK.REQUESTS, pid=None, **cols):
        self.pid = pid or F.member(web_server, **cols)
        self.key, _ = PK.create(_db(), self.pid, 'test', scope)

    def ask(self, method, path, **kw):
        headers = {'X-API-Key': self.key, **kw.pop('headers', {})}
        return web_server.app.test_client().open('/api/v1' + path, method=method, headers=headers, **kw)

    def wishes(self, **kw):
        r = self.ask('GET', '/wishlist', **kw)
        assert r.status_code == 200, r.data
        return [t['track_name'] for t in r.get_json()['data']['tracks']]

    def watched(self):
        r = self.ask('GET', '/watchlist')
        assert r.status_code == 200, r.data
        return [a['artist_name'] for a in r.get_json()['data']['artists']]


def _song(name, **more):
    n = F.uid()
    return {'id': f'v1-{n}', 'name': name, 'artists': [{'id': f'a-{n}', 'name': 'V1 Band'}],
            'album': {'id': f'al-{n}', 'name': 'V1 Album', 'album_type': 'album'}, 'duration_ms': 1000, **more}


def _grant(pid, **perms):
    from core import permission_store as PS
    PS.change_profile(_db(), _db().get_profile(pid), {'set': {k.replace('__', '.'): v for k, v in perms.items()}})


# -- the lists are the key's own --

def test_a_member_sees_adds_and_removes_their_own_wishes_only():
    ann, ben = _Person(), _Person()
    song = _song('Ann Song')
    made = ann.ask('POST', '/wishlist', json={'track_data': song})
    assert made.status_code == 201, made.data
    assert made.get_json()['data']['track']['track_name'] == 'Ann Song'
    assert ann.wishes() == ['Ann Song'] and ben.wishes() == []
    assert 'Ann Song' not in [t.get('name') for t in _db().get_wishlist_tracks(profile_id=1)]
    assert ben.ask('DELETE', f"/wishlist/{song['id']}").status_code == 404
    assert ann.wishes() == ['Ann Song']
    assert ann.ask('DELETE', f"/wishlist/{song['id']}").status_code == 200
    assert ann.wishes() == []
    # like a remove on the page: a scan leaves it off, adding it again works
    assert _db().is_track_ignored(song['id'], profile_id=ann.pid)
    assert ann.ask('POST', '/wishlist', json={'track_data': song}).status_code == 201


def test_a_member_follows_changes_and_unfollows_for_themselves_only():
    ann, ben = _Person(), _Person()
    artist = f'91{F.uid()}'
    body = {'artist_id': artist, 'artist_name': 'V1 Artist', 'source': 'deezer'}
    assert ann.ask('POST', '/watchlist', json=body).status_code == 201
    assert ann.watched() == ['V1 Artist'] and ben.watched() == []
    assert ben.ask('PATCH', f'/watchlist/{artist}', json={'include_live': True}).status_code == 404
    assert ben.ask('DELETE', f'/watchlist/{artist}').status_code == 404
    r = ann.ask('PATCH', f'/watchlist/{artist}', json={'include_live': True})
    assert r.status_code == 200, r.data
    assert ann.ask('DELETE', f'/watchlist/{artist}').status_code == 200
    assert ann.watched() == []


def test_naming_someone_else_is_refused_everywhere():
    ann, ben = _Person(), _Person()
    for (method, rule), _need in PK.V1_OWN.items():
        path = rule[len('/api/v1'):].replace('<track_id>', 'x').replace('<artist_id>', 'x')
        r = ann.ask(method, path, json={}, headers={'X-Profile-Id': str(ben.pid)})
        assert r.status_code == 403, (method, path, r.status_code)
        assert ann.ask(method, f'{path}?profile_id=1', json={}).status_code == 403
    # a body can't say so either
    ann.ask('POST', '/wishlist', json={'track_data': _song('Whose'), 'profile_id': ben.pid})
    assert ann.wishes() == ['Whose'] and ben.wishes() == []


def test_an_admins_own_key_is_theirs_until_it_names_someone():
    from core.permissions import is_admin_row
    boss, ann = _Person(PK.ADMIN, is_admin=1), _Person()
    assert is_admin_row(_db().get_profile(boss.pid))
    assert boss.ask('POST', '/wishlist', json={'track_data': _song('Boss Song')}).status_code == 201
    ann.ask('POST', '/wishlist', json={'track_data': _song('Ann Song')})
    assert boss.wishes() == ['Boss Song']
    assert boss.wishes(headers={'X-Profile-Id': str(ann.pid)}) == ['Ann Song']


# -- scopes --

@pytest.mark.parametrize('scope', [PK.READ, PK.PLAYBACK])
def test_a_key_that_may_not_ask_only_looks(scope):
    ann = _Person(scope)
    assert ann.wishes() == [] and ann.watched() == []
    for method, path in (('POST', '/wishlist'), ('DELETE', '/wishlist/x'), ('POST', '/watchlist'),
                         ('PATCH', '/watchlist/x'), ('DELETE', '/watchlist/x')):
        r = ann.ask(method, path, json={'track_data': _song('No'), 'artist_id': '1', 'artist_name': 'No'})
        assert r.status_code == 403 and r.get_json()['error'] == 'api_key_scope', (method, path)
    assert ann.wishes() == [] and ann.watched() == []


def test_the_rest_of_v1_stays_shut():
    ann = _Person()
    for method, path in (('GET', '/downloads'), ('POST', '/wishlist/process'), ('POST', '/watchlist/scan'),
                         ('GET', '/library/artists'), ('GET', '/profiles'), ('GET', '/settings'),
                         ('GET', '/system/status'), ('POST', '/request')):
        r = ann.ask(method, path, json={} if method == 'POST' else None)
        assert r.status_code == 403, (method, path, r.status_code)


def test_every_route_on_the_list_is_there():
    rules = {(m, r.rule) for r in web_server.app.url_map.iter_rules() for m in r.methods}
    assert set(PK.V1_OWN) <= rules


# -- the web's own rules --

def test_someone_who_may_not_get_music_adds_nothing():
    ann = _Person()
    _grant(ann.pid, music__get='none', movies__get='ask')
    r = ann.ask('POST', '/wishlist', json={'track_data': _song('No')})
    assert r.status_code == 403, r.data
    assert _db().get_wishlist_tracks(profile_id=ann.pid) == []


def test_no_watchlist_no_following():
    ann = _Person()
    _grant(ann.pid, music__watchlist=False)
    r = ann.ask('POST', '/watchlist', json={'artist_id': '92' + F.uid(), 'artist_name': 'No', 'source': 'deezer'})
    assert r.status_code == 403 and r.get_json()['permission'] == 'music.watchlist'
    assert ann.watched() == []


def test_no_music_side_no_lists():
    ann = _Person()
    _grant(ann.pid, music__access=False)
    for method, path in (('GET', '/wishlist'), ('GET', '/watchlist'), ('POST', '/search/tracks')):
        assert ann.ask(method, path, json={'query': 'x'}).status_code == 403, path


def test_a_wish_cannot_bring_the_servers_own_marks():
    ann = _Person()
    song = _song('Marked', source_info={'x': 1}, upgrade_check=True, lib2_track_id=987654, quality_profile_id=999)
    assert ann.ask('POST', '/wishlist', json={'track_data': song}).status_code == 201
    with _db()._get_connection() as conn:
        kept = repr([tuple(r) for r in conn.execute('SELECT spotify_data, source_info, quality_profile_id '
                                                    'FROM wishlist_tracks WHERE profile_id = ?', (ann.pid,))])
    assert 'Marked' in kept
    for word in ('upgrade_check', '987654', '999'):
        assert word not in kept, word


# -- search --

def _found(monkeypatch):
    def one(name, explicit):
        return SimpleNamespace(id=name, name=name, artists=['V1 Band'], album='V1 Album', duration_ms=1, popularity=0,
                               preview_url=None, image_url=None, release_date='', total_tracks=1, album_type='album',
                               explicit=explicit)
    both = [one('Clean', False), one('Rude', True)]
    client = SimpleNamespace(search_tracks=lambda *a, **k: both, search_albums=lambda *a, **k: both)
    import core.metadata_service as MS
    from core.metadata import song_search
    monkeypatch.setattr(MS, 'get_primary_source', lambda *a, **k: 'deezer')
    monkeypatch.setattr(MS, 'get_primary_client', lambda *a, **k: client)
    monkeypatch.setattr(song_search, 'search_typed_query', lambda *a, **k: both)


def test_a_read_key_searches_and_a_kid_never_sees_explicit(monkeypatch):
    _found(monkeypatch)
    ann, kid = _Person(PK.READ), _Person(PK.READ)
    _grant(kid.pid, music__hide_explicit=True)

    def names(person, what):
        r = person.ask('POST', f'/search/{what}', json={'query': 'v1', 'source': 'deezer'})
        assert r.status_code == 200, r.data
        return [t['name'] for t in r.get_json()['data'][what]]
    for what in ('tracks', 'albums'):
        assert names(ann, what) == ['Clean', 'Rude'] and names(kid, what) == ['Clean']
