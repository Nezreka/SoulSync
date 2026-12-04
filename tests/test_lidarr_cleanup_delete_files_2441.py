"""#2441: "delete Lidarr's copy after import" makes the cleanup take Lidarr's
files too. off by default, and never while Lidarr owns the library."""
from __future__ import annotations

import pytest

import core.lidarr_download_client as LDC


def _client(monkeypatch, **cfg):
    values = {"lidarr_download.cleanup_after_import": True, **cfg}
    monkeypatch.setattr(LDC.config_manager, "get", lambda key, default=None: values.get(key, default))
    client = LDC.LidarrDownloadClient.__new__(LDC.LidarrDownloadClient)
    client._load_config()
    return client


def test_off_by_default_keeps_lidarrs_files(monkeypatch):
    assert _client(monkeypatch)._cleanup_params() == {"deleteFiles": "false"}


def test_on_deletes_lidarrs_copy(monkeypatch):
    c = _client(monkeypatch, **{"lidarr_download.cleanup_delete_files": True})
    assert c._cleanup_params() == {"deleteFiles": "true"}


def test_never_when_lidarr_owns_the_library(monkeypatch):
    c = _client(monkeypatch, **{"lidarr_download.cleanup_delete_files": True,
                                "lidarr_download.import_through_lidarr": True})
    assert c._cleanup_params() == {"deleteFiles": "false"}
    assert not c._cleanup                      # and it doesn't clean up at all


@pytest.mark.parametrize("raw", ["true", 1, "yes"])
def test_only_a_real_true_turns_it_on(monkeypatch, raw):
    c = _client(monkeypatch, **{"lidarr_download.cleanup_delete_files": raw})
    assert c._cleanup_params() == {"deleteFiles": "false"}


def test_both_cleanups_ask_through_the_one_switch():
    import inspect
    src = inspect.getsource(LDC)
    assert "params={'deleteFiles': 'false'}" not in src
    assert src.count("params=self._cleanup_params()") == 2
