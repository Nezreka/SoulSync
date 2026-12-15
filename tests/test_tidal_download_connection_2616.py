"""#2616: the tidal download source's Test button ran the metadata client's
test, so a downloader signed in through its own oauth failed whenever the
metadata api keys weren't set. it now asks the download client itself, and
only it: another source in hybrid mode can't pass or fail it."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from core import connection_test


class _Orchestrator:
    def __init__(self, tidal):
        self.tidal = tidal

    def client(self, name):
        return self.tidal if name == "tidal" else MagicMock(is_authenticated=lambda: False)


def _run(service, tidal):
    with patch.object(connection_test, "download_orchestrator", _Orchestrator(tidal)):
        return connection_test.run_service_test(service, {})


def _downloader(signed_in):
    dl = MagicMock()
    dl.is_authenticated.return_value = signed_in
    return dl


def test_a_signed_in_downloader_passes_without_metadata_keys():
    pytest.importorskip("tidalapi")
    meta = MagicMock()
    meta.return_value.is_authenticated.return_value = False
    with patch.object(connection_test, "TidalClient", meta):
        ok, msg = _run("tidal_download", _downloader(True))
    assert ok is True and "signed in" in msg
    meta.assert_not_called()


def test_a_signed_out_downloader_fails_even_when_metadata_works():
    pytest.importorskip("tidalapi")
    meta = MagicMock()
    meta.return_value.is_authenticated.return_value = True
    with patch.object(connection_test, "TidalClient", meta):
        ok, msg = _run("tidal_download", _downloader(False))
    assert ok is False and "Authenticate" in msg
    meta.assert_not_called()


def test_no_tidal_download_client_says_so():
    ok, msg = _run("tidal_download", None)
    assert ok is False and "isn't loaded" in msg


def test_the_metadata_test_is_still_the_metadata_client():
    meta = MagicMock()
    meta.return_value.is_authenticated.return_value = False
    with patch.object(connection_test, "TidalClient", meta):
        ok, _ = _run("tidal", _downloader(True))
    assert ok is False
    meta.assert_called_once()


def test_the_download_panel_sends_the_download_test():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "webui" / "src" / "features" / "settings"
           / "tabs" / "sources-model.ts").read_text(encoding="utf-8")
    assert "tidal: () => testConnection('tidal_download')," in src
