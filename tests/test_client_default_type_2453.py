"""#2453: the Torrent client dropdown showed qBittorrent with nothing saved.

a config saved before ``torrent_client.type`` existed never gets the default
merged in, so the type read back blank: the test said "Pick a torrent client"
and no torrent was ever sent to the client. a blank type with a URL is the
client the dropdown shows; no URL is no client. usenet had the same shape.
"""

from __future__ import annotations

import pytest

import core.connection_test as connection_test
import core.torrent_clients as torrent_clients
import core.usenet_clients as usenet_clients


class _Cfg:
    def __init__(self, values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)


@pytest.fixture
def cfg(monkeypatch):
    def install(values):
        fake = _Cfg(values)
        for mod in (torrent_clients, usenet_clients, connection_test):
            monkeypatch.setattr(mod, "config_manager", fake)
        return fake
    return install


@pytest.mark.parametrize("mod,prefix,default", [
    (torrent_clients, "torrent_client", "qbittorrent"),
    (usenet_clients, "usenet_client", "sabnzbd"),
])
def test_a_blank_type_with_a_url_is_the_client_the_dropdown_shows(cfg, mod, prefix, default):
    cfg({f"{prefix}.url": "http://client:8080"})
    assert mod.default_client_type() == default
    cfg({f"{prefix}.url": "http://client:8080", f"{prefix}.type": ""})
    assert mod.default_client_type() == default


@pytest.mark.parametrize("mod,prefix", [(torrent_clients, "torrent_client"),
                                        (usenet_clients, "usenet_client")])
def test_no_url_is_no_client(cfg, mod, prefix):
    cfg({})
    assert mod.default_client_type() == ""
    assert mod.get_active_adapter() is None
    assert mod.list_configured_clients() == [] or all(
        c.get("id") != "default" for c in mod.list_configured_clients())


def test_a_chosen_type_always_wins(cfg):
    cfg({"torrent_client.url": "http://t:9091", "torrent_client.type": "Transmission"})
    assert torrent_clients.default_client_type() == "transmission"
    cfg({"usenet_client.url": "http://n:6789", "usenet_client.type": "nzbget"})
    assert usenet_clients.default_client_type() == "nzbget"


def test_downloads_reach_the_client_with_no_type_saved(cfg):
    """not just the Test button: the adapter the download path asks for"""
    cfg({"torrent_client.url": "http://qbit:8080"})
    adapter = torrent_clients.get_active_adapter()
    assert adapter is not None and type(adapter).__name__ == "QBittorrentAdapter"
    ids = [c["id"] for c in torrent_clients.list_configured_clients()]
    assert "default" in ids


def test_the_connection_test_no_longer_asks_to_pick_a_client(cfg, monkeypatch):
    cfg({"torrent_client.url": "http://qbit:8080"})
    seen = {}

    def fake_adapter_for_type(t):
        seen["type"] = t
        return None
    monkeypatch.setattr(torrent_clients, "adapter_for_type", fake_adapter_for_type)
    ok, message = connection_test.run_service_test("torrent_client", {})
    assert "Pick a torrent client" not in message
    assert seen["type"] == "qbittorrent"


def test_with_no_url_the_test_still_says_what_is_missing(cfg):
    cfg({})
    ok, message = connection_test.run_service_test("torrent_client", {})
    assert ok is False and "URL is required" in message
