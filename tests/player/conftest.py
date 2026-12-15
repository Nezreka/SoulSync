"""player tests: each starts with no conversions running, so a run an
earlier test left open is never reclaimed into this test's slots (#2575)"""

import pytest


@pytest.fixture(autouse=True)
def _no_live_conversions(monkeypatch):
    from core.player import transcode as T
    monkeypatch.setattr(T, "_live", set())


@pytest.fixture(autouse=True)
def _no_remembered_declarations(monkeypatch):
    """a paired device's declaration is kept between requests
    (api.player_stream._DECLARED): never between tests"""
    from api import player_stream as PS
    monkeypatch.setattr(PS, "_DECLARED", {})


@pytest.fixture(autouse=True)
def _no_remembered_channel_facts():
    """what live channels send is kept per channel (core.player.live.relay):
    never between tests"""
    from core.player.live import relay
    relay.forget_facts()
    yield
    relay.forget_facts()
