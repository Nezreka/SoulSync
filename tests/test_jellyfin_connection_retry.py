"""a failed jellyfin connection attempt is retried, not remembered for good.

ensure_connection used to answer, after the first attempt, only with what
that attempt left behind: a jellyfin still starting up when soulsync came
up, or one blip, read as disconnected until someone pressed Test in the
sidebar (reload_config). the navidrome client already re-attempts after
a throttle; jellyfin does the same now.
"""

from __future__ import annotations

import pytest

import core.jellyfin_client as jc
from core.jellyfin_client import JellyfinClient


def _client(monkeypatch, answers):
    """answers: per attempt, True = jellyfin answers, False = it does not"""
    client = JellyfinClient()
    monkeypatch.setattr(jc.config_manager, 'get_jellyfin_config', lambda: {'base_url': 'http://jf', 'api_key': 'k'})
    attempts = []

    def fake_setup():
        ok = answers[min(len(attempts), len(answers) - 1)]
        attempts.append(ok)
        if ok:
            client.base_url, client.api_key = 'http://jf', 'k'
        else:
            client.base_url = client.api_key = None
    monkeypatch.setattr(client, '_setup_client', fake_setup)
    return client, attempts


def test_a_failed_first_attempt_is_retried_after_the_throttle(monkeypatch):
    client, attempts = _client(monkeypatch, [False, True])
    clock = {'t': 1000.0}
    monkeypatch.setattr(jc.time, 'monotonic', lambda: clock['t'])
    assert client.ensure_connection() is False
    assert client.ensure_connection() is False          # inside the throttle: no hammering
    assert attempts == [False]
    clock['t'] += client._RECONNECT_THROTTLE_S + 1
    assert client.ensure_connection() is True, "still disconnected after jellyfin came back"
    assert attempts == [False, True]


def test_a_connected_client_does_not_reconnect(monkeypatch):
    client, attempts = _client(monkeypatch, [True])
    assert client.ensure_connection() is True
    assert client.ensure_connection() is True
    assert attempts == [True]


def test_reload_config_still_forces_a_fresh_attempt(monkeypatch):
    client, attempts = _client(monkeypatch, [False, True])
    clock = {'t': 1000.0}
    monkeypatch.setattr(jc.time, 'monotonic', lambda: clock['t'])
    assert client.ensure_connection() is False
    client.reload_config()
    assert client.ensure_connection() is True


def test_the_status_check_reaches_the_retry(monkeypatch):
    """/status asks is_connected, which used to skip ensure_connection once
    any attempt had been made: the sidebar dot stayed red for good"""
    client, attempts = _client(monkeypatch, [False, True])
    clock = {'t': 1000.0}
    monkeypatch.setattr(jc.time, 'monotonic', lambda: clock['t'])
    assert client.is_connected() is False
    clock['t'] += client._RECONNECT_THROTTLE_S + 1
    client.user_id = 'u'
    client.music_library_id = 'lib'
    assert client.is_connected() is True
    assert attempts == [False, True]


# ── with the real set-up (#3221) ─────────────────────────────────────────────
# the tests above stand in for _setup_client, and it was _setup_client that
# left the address in place when nobody answered

class _Jellyfin:
    """answers like the real one, or not"""

    def __init__(self, monkeypatch, clock):
        self.down, self.views, self.asked = set(), [{'Id': 'lib', 'Name': 'Music', 'CollectionType': 'music'}], []
        self.clock, self.takes = clock, 0.0
        monkeypatch.setattr(jc.requests, 'get', self.get)
        monkeypatch.setattr(jc.config_manager, 'get_jellyfin_config', lambda: {'base_url': 'http://jf', 'api_key': 'k'})
        monkeypatch.setattr(jc.time, 'monotonic', lambda: clock['t'])

    def get(self, url, timeout=None, **_kw):
        import requests
        path = url.removeprefix('http://jf')
        self.asked.append((path, timeout))
        self.clock['t'] += self.takes
        if any(path.endswith(part) for part in self.down):
            raise requests.exceptions.ConnectionError('refused')
        body = ({'ServerName': 'Home'} if path == '/System/Info' else
                [{'Id': 'u', 'Name': 'somebody'}] if path == '/Users' else {'Items': self.views})

        class Answer:
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: body)
        return Answer()


@pytest.fixture
def jellyfin(monkeypatch, tmp_path):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'jf.db'))
    return _Jellyfin(monkeypatch, {'t': 1000.0})


@pytest.mark.parametrize('down', ['/System/Info', '/Users', '/Views'])
def test_it_comes_back_by_itself_whatever_it_didnt_answer(jellyfin, down):
    """still starting, it answers the first question and not yet the next"""
    client = JellyfinClient()
    jellyfin.down = {down}
    assert client.is_connected() is False and client.ensure_connection() is False
    asked = len(jellyfin.asked)
    jellyfin.down = set()
    jellyfin.clock['t'] += 5
    assert client.is_connected() is False and len(jellyfin.asked) == asked      # not hammered
    jellyfin.clock['t'] += client._RECONNECT_THROTTLE_S
    assert client.is_connected() is True
    assert (client.user_id, client.music_library_id, client.last_error) == ('u', 'lib', '')


def test_a_hiccup_right_after_saving_the_settings_isnt_for_good(jellyfin):
    """every save of the settings starts the connection over"""
    client = JellyfinClient()
    assert client.is_connected() is True
    jellyfin.down = {'/System/Info'}
    client.reload_config()
    assert client.is_connected() is False
    jellyfin.down = set()
    jellyfin.clock['t'] += client._RECONNECT_THROTTLE_S + 1
    assert client.is_connected() is True


def test_the_wait_starts_when_it_gave_up(jellyfin):
    """a server that doesn't answer took the whole wait to say so, and the next
    page was held up again"""
    client = JellyfinClient()
    jellyfin.down, jellyfin.takes = {'/System/Info'}, 30.0
    assert client.is_connected() is False
    assert client.is_connected() is False
    assert len(jellyfin.asked) == 1
    assert jellyfin.asked[0][1][0] == client._CONNECT_TIMEOUT_S


def test_a_music_library_added_later_is_found(jellyfin):
    client = JellyfinClient()
    jellyfin.views = [{'Id': 'm', 'Name': 'Films', 'CollectionType': 'movies'}]
    assert client.is_connected() is False
    # it answered, so it is no wrong address, and nobody asks it every time
    assert client.no_music_library and client.ensure_connection() is True
    asked = len(jellyfin.asked)
    jellyfin.clock['t'] += client._RECONNECT_THROTTLE_S + 1
    assert client.is_connected() is False and len(jellyfin.asked) == asked
    jellyfin.views = [{'Id': 'lib', 'Name': 'Music', 'CollectionType': 'music'}]
    jellyfin.clock['t'] += client._NO_LIBRARY_THROTTLE_S
    assert client.is_connected() is True and not client.no_music_library


def test_one_persons_view_looks_again_through_the_shared_client(jellyfin):
    client = JellyfinClient()
    jellyfin.views = []
    assert client.is_connected() is False and client.no_music_library
    view = jc.JellyfinUserView(client, 'u')
    jellyfin.views = [{'Id': 'lib', 'Name': 'Music', 'CollectionType': 'music'}]
    jellyfin.clock['t'] += client._NO_LIBRARY_THROTTLE_S + 1
    assert view.is_connected() is True
    assert client.music_library_id == 'lib'


def test_once_connected_nobody_asks_again(jellyfin):
    client = JellyfinClient()
    assert client.is_connected() is True
    asked = len(jellyfin.asked)
    jellyfin.clock['t'] += 10_000
    assert client.is_connected() is True and len(jellyfin.asked) == asked
