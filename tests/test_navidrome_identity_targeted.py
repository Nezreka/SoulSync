"""The post-scan identity repair and playlist writes on a library too large to
read whole: the ids that matter are asked about one by one, and only an
explicit "not found" from Navidrome counts as gone."""
from types import SimpleNamespace

import pytest

import core.library.navidrome_identity as identity
from core.library.navidrome_identity import (
    IdentityError, repair_if_needed, same_path_pairs)
from core.navidrome_client import NavidromeClient, record_api_error_code
from tests.test_navidrome_identity import _old_db


def _pair_db(with_index=True, extra_stale=False):
    """Track 1 ('old') and track 2 ('new') share one file, the way the sync
    files a reissued id beside the one it replaced."""
    db = _old_db()
    conn = db._get_connection()
    if with_index:
        conn.execute("CREATE INDEX idx_lib2_track_files_path ON lib2_track_files(path)")
    conn.execute("INSERT INTO lib2_tracks(id,title,duration,server_source,server_id)"
                 " VALUES(2,'Song',180000,'navidrome','new')")
    conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(2,'/song')")
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                 " VALUES('track',2,'navidrome','new')")
    if extra_stale:
        # an unrelated mapping Navidrome does not have either: a partial
        # answer must never touch it
        conn.execute("INSERT INTO lib2_tracks(id,title,duration,server_source,server_id)"
                     " VALUES(3,'Other',200000,'navidrome','lonely')")
        conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(3,'/other')")
        conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                     " VALUES('track',3,'navidrome','lonely')")
    conn.commit()
    return db, conn


def _client(live, *, inventory='small', unclear=()):
    client = NavidromeClient.__new__(NavidromeClient)
    calls = []

    def request(endpoint, params=None, timeout=None):
        calls.append((endpoint, dict(params or {})))
        if endpoint == 'getScanStatus':
            return {'scanStatus': {'scanning': False, 'count': 7}}
        record_api_error_code(None)
        if endpoint == 'getSong':
            sid = params['id']
            if sid in unclear:
                # an HTTP 404 reads "not found" too, but carries no Subsonic code
                client.last_api_error = 'request failed: 404 Client Error: Not Found'
                return None
            if sid in live:
                client.last_api_error = None
                return {'song': live[sid]}
            client.last_api_error = 'Song not found'
            record_api_error_code(70)
            return None
        if endpoint == 'search3':
            if params.get('query'):
                hits = [s for s in live.values() if s['title'] == params['query']]
                return {'searchResult3': {'song': hits}}
            if inventory == 'large':
                raise AssertionError('a too-large library is not paged here')
            return {'searchResult3': {'song': [] if params['songOffset'] else list(live.values())}}
        raise AssertionError(endpoint)
    client._make_request = request
    return client, calls


def _mapped(conn):
    return sorted((r[0], r[1]) for r in conn.execute(
        "SELECT entity_id, server_id FROM lib2_media_server_mappings"))


def test_pairs_are_read_off_the_path_index_and_without_it():
    for with_index in (True, False):
        db, _ = _pair_db(with_index=with_index)
        assert same_path_pairs(db) == {'/song': ['new', 'old']}


def test_both_ids_live_is_nothing_to_repair_and_no_inventory():
    db, conn = _pair_db()
    client, calls = _client({'old': {'id': 'old', 'title': 'Song', 'path': '/song'},
                             'new': {'id': 'new', 'title': 'Song', 'path': '/song2'}})
    assert repair_if_needed(db, client) == 0
    assert [c for c in calls if c[0] == 'search3'] == []
    assert sorted(c[1]['id'] for c in calls if c[0] == 'getSong') == ['new', 'old']
    assert _mapped(conn) == [(1, 'old'), (2, 'new')]


def test_a_gone_id_is_repaired_from_the_whole_inventory_when_it_fits():
    db, conn = _pair_db()
    client, calls = _client({'new': {'id': 'new', 'title': 'Song', 'path': '/song'}})
    assert repair_if_needed(db, client) == 1
    assert any(c[0] == 'search3' for c in calls)
    assert _mapped(conn) == [(2, 'new')]


def test_a_gone_id_on_a_library_too_large_is_repaired_from_its_pair(monkeypatch):
    db, conn = _pair_db(extra_stale=True)
    client, _ = _client({'new': {'id': 'new', 'title': 'Song', 'path': '/song'}},
                        inventory='large')

    def too_large(client, **_k):
        raise identity.InventoryTooLarge('Navidrome inventory timed out; no changes made')
    monkeypatch.setattr(identity, 'read_inventory', too_large)
    assert repair_if_needed(db, client) == 1
    # the pair's dead mapping went; the unrelated one stays untouched
    assert _mapped(conn) == [(2, 'new'), (3, 'lonely')]


def test_an_unclear_answer_changes_nothing():
    db, conn = _pair_db()
    client, calls = _client({'new': {'id': 'new', 'title': 'Song', 'path': '/song'}},
                            unclear=('old',))
    with pytest.raises(IdentityError):
        repair_if_needed(db, client)
    assert not any(c[0] == 'search3' for c in calls)
    assert _mapped(conn) == [(1, 'old'), (2, 'new')]


def _writer(monkeypatch, live):
    import database.music_database as database
    client, calls = _client(live, inventory='large')
    client.ensure_connection = lambda: True
    client.music_folder_id = None
    client.get_playlists_by_name = lambda name: [SimpleNamespace(id='pl')]
    db = _old_db()
    monkeypatch.setattr(database, 'get_database', lambda: db)

    def too_large(client, **_k):
        raise identity.InventoryTooLarge('Navidrome inventory timed out; no changes made')
    monkeypatch.setattr(identity, 'read_inventory', too_large)
    current = ['extra']
    inner = client._make_request

    def request(endpoint, params=None, timeout=None):
        if endpoint == 'getPlaylist':
            return {'playlist': {'entry': [{'id': sid} for sid in current]}}
        if endpoint == 'updatePlaylist':
            current.extend(params.get('songIdToAdd', []))
            return {'status': 'ok'}
        return inner(endpoint, params, timeout)
    client._make_request = request
    return client, current


def test_a_playlist_write_on_a_large_library_finds_a_rekeyed_song_by_title(monkeypatch):
    client, current = _writer(monkeypatch, {
        'extra': {'id': 'extra', 'title': 'Extra', 'path': '/extra'},
        'fresh': {'id': 'fresh', 'title': 'Song', 'path': '/song'}})
    assert client.append_to_playlist('P', [SimpleNamespace(ratingKey='old')])
    assert current == ['extra', 'fresh']


def test_partial_evidence_never_records_a_song_as_dead(monkeypatch):
    client, current = _writer(monkeypatch, {
        'extra': {'id': 'extra', 'title': 'Extra', 'path': '/extra'},
        'keep': {'id': 'keep', 'title': 'Keep', 'path': '/keep'}})
    assert client.append_to_playlist(
        'P', [SimpleNamespace(ratingKey='keep'), SimpleNamespace(ratingKey='old')])
    assert current == ['extra', 'keep']
    # 'old' has no candidate in what was asked, which is not proof it is gone
    assert client._last_validated_write_skipped == []


def test_a_call_that_never_reaches_the_server_clears_the_previous_code():
    record_api_error_code(70)
    client = NavidromeClient.__new__(NavidromeClient)
    client.base_url = None
    client.username = None
    client.last_api_error = 'Song not found'
    with pytest.raises(IdentityError):
        identity._get_song(client, 'old')


# --- the post-scan check without a whole-library walk each time ---

def _counting_walk(monkeypatch):
    walks = []
    real = identity.same_path_pairs

    def walk(db):
        walks.append(db)
        return real(db)
    monkeypatch.setattr(identity, 'same_path_pairs', walk)
    return walks


def test_between_daily_walks_only_new_rows_are_looked_at(monkeypatch):
    monkeypatch.setattr(identity, '_same_path_state', {})
    walks = _counting_walk(monkeypatch)
    db = _old_db()
    conn = db._get_connection()
    assert identity.pairs_to_check(db, now=1000.0) == {}
    assert len(walks) == 1
    # a reissued id filed beside the old one: a new track, file row and mapping
    conn.execute("INSERT INTO lib2_tracks(id,title,duration,server_source,server_id)"
                 " VALUES(2,'Song',180000,'navidrome','new')")
    conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(2,'/song')")
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                 " VALUES('track',2,'navidrome','new')")
    conn.commit()
    assert identity.pairs_to_check(db, now=2000.0) == {'/song': ['new', 'old']}
    assert len(walks) == 1, "no whole-library walk between the daily ones"
    # nothing new since: the known shared path is still checked
    assert identity.pairs_to_check(db, now=3000.0) == {'/song': ['new', 'old']}
    assert len(walks) == 1


def test_a_new_mapping_on_an_older_file_row_is_seen(monkeypatch):
    monkeypatch.setattr(identity, '_same_path_state', {})
    walks = _counting_walk(monkeypatch)
    db = _old_db()
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_tracks(id,title,duration) VALUES(2,'Song',180000)")
    conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(2,'/song')")
    conn.commit()
    assert identity.pairs_to_check(db, now=1000.0) == {}  # track 2 is not on Navidrome yet
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                 " VALUES('track',2,'navidrome','new')")
    conn.commit()
    assert identity.pairs_to_check(db, now=2000.0) == {'/song': ['new', 'old']}
    assert len(walks) == 1


def test_the_whole_walk_runs_again_after_a_day(monkeypatch):
    monkeypatch.setattr(identity, '_same_path_state', {})
    walks = _counting_walk(monkeypatch)
    db = _old_db()
    conn = db._get_connection()
    conn.execute("INSERT INTO lib2_tracks(id,title,duration,server_source,server_id)"
                 " VALUES(2,'Song',180000,'navidrome','new')")
    conn.execute("INSERT INTO lib2_track_files(track_id,path) VALUES(2,'/elsewhere')")
    conn.execute("INSERT INTO lib2_media_server_mappings(entity_type,entity_id,server_source,server_id)"
                 " VALUES('track',2,'navidrome','new')")
    conn.commit()
    assert identity.pairs_to_check(db, now=1000.0) == {}
    # an existing row moved onto the other's path: no new row says so
    conn.execute("UPDATE lib2_track_files SET path='/song' WHERE track_id=2")
    conn.commit()
    assert identity.pairs_to_check(db, now=1000.0 + 3600) == {}
    day = identity.SAME_PATH_FULL_WALK_SECONDS
    assert identity.pairs_to_check(db, now=1000.0 + day + 1) == {'/song': ['new', 'old']}
    assert len(walks) == 2


def test_a_fresh_catalogue_object_gets_its_own_whole_walk(monkeypatch):
    monkeypatch.setattr(identity, '_same_path_state', {})
    walks = _counting_walk(monkeypatch)
    first, _ = _pair_db()
    assert identity.pairs_to_check(first, now=1000.0) == {'/song': ['new', 'old']}
    second = _old_db()
    assert identity.pairs_to_check(second, now=1001.0) == {}
    assert len(walks) == 2


def test_more_shared_ids_than_can_be_asked_about_use_the_whole_list(monkeypatch):
    # an album in one file with a cue sheet shares its path a dozen times. a
    # library full of those was repaired from the whole list, and still is
    monkeypatch.setattr(identity, '_LOOKUP_LIMIT', 1)
    db, conn = _pair_db()
    client, calls = _client({'new': {'id': 'new', 'title': 'Song', 'path': '/song'}})
    assert repair_if_needed(db, client) == 1
    assert not any(c[0] == 'getSong' for c in calls)
    assert _mapped(conn) == [(2, 'new')]
