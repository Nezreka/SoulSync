"""player tests: each starts with no conversions running, so a run an
earlier test left open is never reclaimed into this test's slots (#2575)"""

import pytest


@pytest.fixture(autouse=True)
def _no_live_conversions(monkeypatch):
    from core.player import transcode as T
    monkeypatch.setattr(T, "_live", set())
