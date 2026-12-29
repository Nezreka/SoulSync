"""/player is started ahead of the manager's scripts, but only when nothing
has to be asked first: setup, a sign-in, a pin (webui/src/app/player-first.ts)"""

import pytest


@pytest.fixture
def page():
    import web_server

    def first(path, profile_id=1):
        with web_server.app.test_request_context(path):
            web_server.g.profile_id = profile_id
            return web_server._inject_boot_profile()["player_first"]
    return first


def test_only_for_the_player_and_somebody_it_knows(page, monkeypatch):
    monkeypatch.setattr("web_server._setup_finished", lambda: True)
    assert page("/player") and page("/player/") and page("/player/tv/42?x=1")
    assert not page("/")
    assert not page("/library")
    assert not page("/playerish")
    # signed out, locked, or nobody picked: the picker or the pin comes first
    assert not page("/player", profile_id=None)


def test_setup_comes_first(page, monkeypatch):
    monkeypatch.setattr("web_server._setup_finished", lambda: False)
    assert not page("/player")
