""""Remove from playlist" did nothing on Jellyfin (#1159, AfonsoG6).

    "when I click on 'Remove from playlist' on a bad match, it is not actually
    removed from the server playlist."

The compare page holds the id of the playlist it loaded, and a playlist that
was deleted and made again on the server has another one. A read by the dead id
comes back empty, so there was nothing to take out, the endpoint answered 404
and nothing changed on the server. The page was never told the new id either.

So the playlist is looked up by its name when the id yields nothing, and every
edit hands the id it has now back to the page.
"""

from types import SimpleNamespace

import pytest

import web_server
from tests.support.jellyfin_server import JellyfinServer


@pytest.fixture
def jf(monkeypatch):
    server = JellyfinServer()
    client = server.client(monkeypatch)
    server.heyjude, server.other, server.yesterday = server.add_songs(3)
    server.beatles = server.add_playlist('Beatles', [server.heyjude, server.other])
    monkeypatch.setattr(web_server, 'media_server_engine',
                        SimpleNamespace(client=lambda n: client if n == 'jellyfin' else None))
    monkeypatch.setattr(web_server.config_manager, 'get_active_media_server', lambda: 'jellyfin')
    monkeypatch.setattr(web_server, '_persist_find_and_add_match', lambda *a, **kw: None)
    server.soulsync = client
    return server


def _post(path, **payload):
    answer = web_server.app.test_client().post(f'/api/server/playlist/{path}',
                                               json={'playlist_name': 'Beatles', **payload})
    return answer.status_code, answer.get_json()


def test_remove_works_through_a_stale_playlist_id(jf):
    """the exact failure: this used to 404 and change nothing"""
    status, body = _post('DEAD_ID/remove-track', track_id=jf.heyjude)
    assert status == 200 and body['success'] is True
    assert jf.beatles.tracks == [jf.other], "hey jude actually gone"
    assert body['new_playlist_id'] == jf.beatles.id, "the next click needs the live one"


def test_remove_of_a_genuinely_absent_track_still_404s(jf):
    """The fallback must not turn a real miss into a phantom success."""
    status, _body = _post('DEAD_ID/remove-track', track_id=jf.yesterday)
    assert status == 404 and jf.writes == []


def test_replace_and_add_work_through_a_stale_playlist_id(jf):
    status, body = _post('DEAD_ID/replace-track', old_track_id=jf.heyjude, new_track_id=jf.yesterday)
    assert status == 200 and body['new_playlist_id'] == jf.beatles.id
    assert jf.beatles.tracks == [jf.yesterday, jf.other]
    status, _body = _post('DEAD_ID/add-track', track_id=jf.heyjude)
    assert status == 200 and jf.beatles.tracks == [jf.yesterday, jf.other, jf.heyjude]
    status, _body = _post('DEAD_ID/replace-track', old_track_id='gone', new_track_id=jf.yesterday)
    assert status == 404


def test_a_live_id_is_used_as_is(jf, monkeypatch):
    """The fallback only engages when the id yields nothing: a working id
    must not be second-guessed."""
    monkeypatch.setattr(jf.soulsync, 'get_playlist_by_name', lambda name: pytest.fail('looked up by name'))
    status, body = _post(f'{jf.beatles.id}/remove-track', track_id=jf.other)
    assert status == 200 and body['new_playlist_id'] == jf.beatles.id
    assert jf.beatles.tracks == [jf.heyjude]


def test_a_failed_id_relookup_does_not_fail_the_edit(jf, monkeypatch):
    """the edit is done: not learning its id afterwards must not fail it"""
    write = jf.soulsync._write_exactly

    def done_and_then_silent(*args):
        out = write(*args)
        jf.silent = True
        return out
    monkeypatch.setattr(jf.soulsync, '_write_exactly', done_and_then_silent)
    status, body = _post(f'{jf.beatles.id}/remove-track', track_id=jf.heyjude)
    assert status == 200 and body['success'] is True
    assert body['new_playlist_id'] == jf.beatles.id and jf.beatles.tracks == [jf.other]
