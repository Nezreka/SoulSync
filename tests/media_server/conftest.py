"""shared by the media server tests"""

import pytest

import core.web_scan_manager as wsm


@pytest.fixture(autouse=True)
def kept_folders(monkeypatch):
    """the folders a scan manager keeps across a restart: in memory here, so no
    test starts with another one's"""
    kept = {}
    monkeypatch.setattr(wsm.WebScanManager, "_saved_folders", lambda self: kept.get("folders"))
    monkeypatch.setattr(wsm.WebScanManager, "_save_folders", lambda self, value: kept.update(folders=value))
    return kept
