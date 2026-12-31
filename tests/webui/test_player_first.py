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


def test_the_managers_scripts_come_after_the_player():
    # thirty files took all six connections of a browser while the player's
    # covers waited. on /player they are text until page-ready.js calls them
    from core.webui import hold_manager_scripts
    part = ('<script src="/static/core.js?v=1"></script>\n'
            '<script type="application/json" id="side-files">{"video": ["a.js"]}</script>\n'
            '<script src="/static/init.js?v=1"></script>')
    assert hold_manager_scripts(part) == part
    held = hold_manager_scripts(part, True)
    assert '<script src=' not in held
    assert held.count('<script type="text/manager" data-src="/static/') == 2
    # only the way they load changes, never their order or what lies between
    assert held.replace('type="text/manager" data-src=', 'src=') == part


def test_the_page_itself_holds_them_only_for_the_player(monkeypatch):
    import re

    import web_server
    monkeypatch.setattr("web_server._setup_finished", lambda: True)
    client = web_server.app.test_client()
    manager = client.get('/dashboard').get_data(as_text=True)
    player = client.get('/player').get_data(as_text=True)
    assert 'type="text/manager"' not in manager.split('window.whenPageReady', 1)[1].split('</script>', 1)[1]
    names = re.compile(r'/static/([\w./-]+\.js)')
    asked = [names.search(tag).group(1) for tag in re.findall(r'<script src="[^"]+"', manager) if names.search(tag)]
    held = [names.search(tag).group(1) for tag in re.findall(r'<script type="text/manager" data-src="[^"]+"', player)]
    assert len(held) > 25 and 'init.js' in held
    # the same files in the same order, but for the few in the head
    assert [name for name in asked if name in held] == held
    # the app itself never waits
    assert not [name for name in held if name.startswith('dist/assets/')]
    for page in (manager, player):
        # the graph files used to come from another server on every page
        assert not re.search(r'<script[^>]* src="https?://', page)
