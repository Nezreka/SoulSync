"""An audiobook grab goes to the client instance audiobooks are routed to (#2336).

The per-library routing for Audiobooks was saved and never read: every book
went to the default client. Now a grab asks the routed instance, the row
keeps it, and the monitor polls, checks and cancels on that instance.
"""

from __future__ import annotations

import pytest

from core import audiobook_download_monitor as monitor
from core import audiobook_grab


@pytest.fixture
def routed(monkeypatch):
    table = {"audiobooks": {"torrent_client_id": "qbit-books", "torrent_category": "mam"}}
    monkeypatch.setattr(audiobook_grab, "_routing", lambda: table["audiobooks"])
    return table


class _Adapter:
    def __init__(self, name):
        self.name = name

    def is_configured(self):
        return True


def test_the_routing_is_read_from_the_setting(monkeypatch):
    from core.settings import config_manager
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None: {
        "audiobooks": {"torrent_client_id": "qbit-books"}, "movies": {"torrent_client_id": "x"}}
        if key == "download_routing.libraries" else real(key, default))
    assert audiobook_grab.routed_client("torrent") == "qbit-books"


def test_routed_client(routed):
    assert audiobook_grab.routed_client("torrent") == "qbit-books"
    assert audiobook_grab.routed_client("usenet") is None
    routed["audiobooks"]["torrent_client_id"] = "default"
    assert audiobook_grab.routed_client("torrent") is None


def test_a_book_goes_to_the_routed_instance_with_its_category(routed, monkeypatch):
    import core.torrent_clients as tc
    import core.torrent_clients.base as base
    seen = {}

    async def add(adapter, url, category=None, save_path=None, fallback_magnet=None, adopt_existing=False):
        seen.update(client=adapter.name, category=category, save_path=save_path)
        return "hash1"
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: _Adapter(cid or "default"))
    monkeypatch.setattr(base, "add_torrent_smart", add)
    out = audiobook_grab.grab_torrent("magnet:?xt=urn:btih:a", save_path="/books/incoming")
    assert out["ok"] and out["client_instance"] == "qbit-books"
    assert seen == {"client": "qbit-books", "category": "mam", "save_path": "/books/incoming"}


def test_without_routing_the_default_client_and_the_audiobook_category(monkeypatch):
    import core.torrent_clients as tc
    import core.torrent_clients.base as base
    seen = {}
    monkeypatch.setattr(audiobook_grab, "_routing", lambda: {})

    async def add(adapter, url, category=None, save_path=None, fallback_magnet=None, adopt_existing=False):
        seen.update(client=adapter.name, category=category)
        return "hash1"
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: _Adapter(cid or "default"))
    monkeypatch.setattr(base, "add_torrent_smart", add)
    monkeypatch.setattr(audiobook_grab, "_category", lambda kind: "audiobooks")
    out = audiobook_grab.grab_torrent("magnet:?xt=urn:btih:a")
    assert out["client_instance"] == "" and seen == {"client": "default", "category": "audiobooks"}


def test_the_row_keeps_its_instance(tmp_path):
    from core.audiobook_database import AudiobookDatabase
    db = AudiobookDatabase(str(tmp_path / "audiobooks.db"))
    assert db.record_download(download_id="d1", asin="B0", title="Book", source="torrent",
                              client_id="hash1", client_instance="qbit-books")
    rows = [r for r in db.get_downloads() if r["download_id"] == "d1"]
    assert rows and rows[0]["client_instance"] == "qbit-books"


def test_the_monitor_polls_and_cancels_on_the_rows_instance(monkeypatch):
    import core.torrent_clients as tc
    asked = []

    class _A(_Adapter):
        async def get_status(self, ref):
            asked.append(("status", self.name, ref))
            return None

        async def remove(self, ref, delete_files=False):
            asked.append(("remove", self.name, ref))
            return True
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: _A(cid or "default"))
    monitor._get_status("torrent", "hash1", "qbit-books")
    monitor._get_status("torrent", "hash2")
    monitor._cancel_at_client({"source": "torrent", "client_id": "hash1", "client_instance": "qbit-books"})
    assert asked == [("status", "qbit-books", "hash1"), ("status", "default", "hash2"),
                     ("remove", "qbit-books", "hash1")]
