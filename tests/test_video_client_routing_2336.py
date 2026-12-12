"""A video grab goes to the client instance its library is routed to (#2336).

Per-library routing (Settings > Downloads) saved a client instance, a save
path and a completed path for each library, but no grab read them: every
torrent and usenet grab went to the default client, and a row never knew
which client had it. Now the grab resolves its library's routing, the row
keeps the client, and status, path mapping, removal and seeding ask that
client.
"""

from __future__ import annotations

import sqlite3

import pytest

from core.video import client_download, client_grab, libraries


ROUTES = {
    "video_library:5": {"torrent_client_id": "deluge-4k", "torrent_save_path": "/downloads/4k",
                        "completed_path": "/data/4k"},
    "movies": {"torrent_client_id": "qbit-main", "torrent_category": "movies",
               "usenet_client_id": "sab-2", "usenet_category": "films"},
    "tv": {},
}


@pytest.fixture
def routes(monkeypatch):
    import core.downloads.routing as routing
    table = {k: dict(v) for k, v in ROUTES.items()}
    monkeypatch.setattr(routing, "get_library_overrides", lambda key: table.get(key, {}))
    monkeypatch.setattr(libraries, "client_category", lambda db, target, source: None)
    return table


def _in_library(monkeypatch, lib_id):
    monkeypatch.setattr(libraries, "library_of_folder",
                        lambda db, folder: {"id": lib_id} if lib_id is not None else None)


# ── which client a grab goes to ──────────────────────────────────────────────

def test_a_library_of_its_own_routes_to_its_own_client(routes, monkeypatch):
    _in_library(monkeypatch, 5)
    got = libraries.client_routing(None, "/movies-4k/X", "movie", "torrent")
    # its own client and save path; the category comes from movies' routing
    assert got == {"client_id": "deluge-4k", "save_path": "/downloads/4k", "category": "movies",
                   "routing_key": "video_library:5"}


def test_a_library_without_its_own_routing_uses_the_kinds(routes, monkeypatch):
    _in_library(monkeypatch, 9)
    assert libraries.client_routing(None, "/movies/X", "movie", "torrent")["client_id"] == "qbit-main"
    got = libraries.client_routing(None, "/movies/X", "movie", "usenet")
    assert got["client_id"] == "sab-2" and got["category"] == "films" and got["save_path"] is None


def test_no_routing_anywhere_changes_nothing(routes, monkeypatch):
    _in_library(monkeypatch, None)
    assert libraries.client_routing(None, "/tv/X", "episode", "torrent") == {
        "client_id": None, "save_path": None, "category": None, "routing_key": None}
    assert libraries.client_routing(None, "/tv/X", "show", "soulseek")["client_id"] is None


def test_default_means_the_default_client(routes, monkeypatch):
    routes["tv"] = {"torrent_client_id": "default"}
    _in_library(monkeypatch, None)
    assert libraries.client_routing(None, "/tv/X", "show", "torrent")["client_id"] is None


def test_a_library_card_category_still_wins(routes, monkeypatch):
    _in_library(monkeypatch, 5)
    monkeypatch.setattr(libraries, "client_category", lambda db, target, source: "own-label")
    assert libraries.client_routing(None, "/movies-4k/X", "movie", "torrent")["category"] == "own-label"


def test_the_older_assignment_map_still_counts(routes, monkeypatch):
    from core.settings import config_manager
    routes["tv"] = {}
    _in_library(monkeypatch, None)
    real = config_manager.get
    monkeypatch.setattr(config_manager, "get", lambda key, default=None:
                        {"tv": "qbit-tv"} if key == "torrent_client.library_assignments" else real(key, default))
    assert libraries.client_routing(None, "/tv/X", "show", "torrent")["client_id"] == "qbit-tv"


# ── the grab itself ──────────────────────────────────────────────────────────

class _Adapter:
    def is_configured(self):
        return True


def test_a_chosen_instance_gets_its_own_category(monkeypatch):
    import core.torrent_clients as tc
    import core.torrent_clients.base as base
    seen = {}

    async def add(adapter, url, category=None, save_path=None, fallback_magnet=None, **_kw):
        seen.update(category=category, save_path=save_path)
        return "abc123"
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: seen.setdefault("client", cid) and _Adapter())
    monkeypatch.setattr(tc, "get_client_profile", lambda cid, **k: {"category": "deluge-cat"} if cid else None)
    monkeypatch.setattr(base, "add_torrent_smart", add)
    out = client_grab.grab("torrent", "magnet:?xt=urn:btih:a", client_id="deluge-4k", save_path="/downloads/4k")
    assert out == {"ok": True, "ref": "abc123", "client_id": "deluge-4k"}
    assert seen == {"client": "deluge-4k", "category": "deluge-cat", "save_path": "/downloads/4k"}


# ── the row, and everything after the grab ───────────────────────────────────

def test_a_row_keeps_its_client(tmp_path):
    from database.video_database import VideoDatabase
    db = VideoDatabase(database_path=str(tmp_path / "video_library.db"))
    dl_id = db.add_video_download({"kind": "movie", "title": "X", "source": "torrent",
                                   "client_ref": "abc", "client_id": "deluge-4k",
                                   "routing_key": "video_library:5"})
    row = next(r for r in db.list_video_downloads() if r["id"] == dl_id)
    assert row["client_id"] == "deluge-4k" and row["routing_key"] == "video_library:5"


def test_an_old_database_gets_the_columns(tmp_path):
    from database.video_database import VideoDatabase
    path = tmp_path / "video_library.db"
    VideoDatabase(database_path=str(path))
    conn = sqlite3.connect(path)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(video_downloads)")}
    conn.close()
    assert {"client_id", "routing_key"} <= cols


def test_status_and_paths_ask_the_rows_client(monkeypatch):
    asked = []
    monkeypatch.setattr(client_download, "_get_status",
                        lambda src, ref, client_id=None: asked.append(("status", src, ref, client_id)))
    monkeypatch.setattr(client_download, "_resolve_path",
                        lambda reported, source="torrent", client_id=None, library_key=None:
                        asked.append(("path", reported, source, client_id, library_key)))
    status, resolve = client_download.row_seams(
        {"source": "torrent", "client_id": "deluge-4k", "routing_key": "video_library:5"})
    status("torrent", "abc")
    resolve("/downloads/4k/X")
    assert asked == [("status", "torrent", "abc", "deluge-4k"),
                     ("path", "/downloads/4k/X", "torrent", "deluge-4k", "video_library:5")]


def test_a_row_without_a_client_uses_the_default_seams():
    status, resolve = client_download.row_seams({"source": "torrent"})
    assert status is client_download._get_status and resolve is client_download._resolve_path


def test_removal_asks_the_rows_client(monkeypatch):
    import core.torrent_clients as tc
    seen = []

    class _A(_Adapter):
        async def remove(self, ref, delete_files=False):
            seen.append(ref)
            return True
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: seen.append(cid) or _A())
    assert client_grab.remove("torrent", "abc", client_id="deluge-4k")
    assert seen == ["deluge-4k", "abc"]


def test_the_wishlist_row_keeps_the_client_the_grab_went_to():
    from core.automation.handlers.video_process_wishlist import build_download_record
    item = {"title": "X", "year": 2020, "media_id": "1", "media_source": "tmdb"}
    best = {"source": "torrent", "title": "X.2020.2160p", "download_url": "u", "_client_ref": "abc",
            "_client_id": "deluge-4k", "_routing_key": "video_library:5"}
    rec = build_download_record(item, best, [], media_type="movie", target_dir="/movies-4k/X", query="x")
    assert rec["client_ref"] == "abc" and rec["client_id"] == "deluge-4k"
    assert rec["routing_key"] == "video_library:5"


# ── music: one library, one routed instance for everything ───────────────────

def test_music_downloads_use_the_instance_music_is_routed_to(monkeypatch):
    import core.torrent_clients as tc
    import core.usenet_clients as uc
    from core.download_plugins import torrent as torrent_plugin
    from core.download_plugins import usenet as usenet_plugin
    from core.settings import config_manager
    real = config_manager.get
    routing = {"music": {"torrent_client_id": "qbit-music", "usenet_client_id": "sab-music"}}
    monkeypatch.setattr(config_manager, "get", lambda key, default=None:
                        routing if key == "download_routing.libraries" else real(key, default))
    monkeypatch.setattr(tc, "get_adapter_for_client", lambda cid: ("torrent", cid))
    monkeypatch.setattr(uc, "get_adapter_for_client", lambda cid: ("usenet", cid))
    assert torrent_plugin.get_active_torrent_adapter() == ("torrent", "qbit-music")
    assert usenet_plugin.get_active_usenet_adapter() == ("usenet", "sab-music")
    routing.clear()
    assert torrent_plugin.get_active_torrent_adapter() == ("torrent", None)
