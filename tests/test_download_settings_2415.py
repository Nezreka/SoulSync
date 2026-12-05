"""Backend tests for consolidated download settings enhancements (#2415)."""

from __future__ import annotations

from unittest.mock import patch

from core import torrent_clients as TC
from core import usenet_clients as UC
from core.downloads import routing as R
from core.settings import ConfigManager


class _MemConfig:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value


def test_default_client_supports_descriptive_name_with_fallback(monkeypatch):
    cfg = _MemConfig({
        "torrent_client.type": "qbittorrent",
        "torrent_client.url": "http://qbit:8080",
        "torrent_client.name": "Main qBittorrent",
        "usenet_client.type": "sabnzbd",
        "usenet_client.url": "http://sab:8080",
        "usenet_client.name": "",
    })
    monkeypatch.setattr(TC, "config_manager", cfg)
    monkeypatch.setattr(UC, "config_manager", cfg)

    torrents = TC.list_configured_clients()
    usenets = UC.list_configured_clients()
    assert torrents[0]["id"] == "default"
    assert torrents[0]["name"] == "Main qBittorrent"
    assert torrents[0]["custom_name"] == "Main qBittorrent"
    assert torrents[0]["is_default"] is True

    assert usenets[0]["id"] == "default"
    assert usenets[0]["name"] == "Default (sabnzbd)"
    assert usenets[0]["custom_name"] == ""


def test_music_and_audiobook_indexer_allowlist_intersection(monkeypatch):
    from core.download_plugins import torrent as torrent_plugin
    from core import audiobook_release_search as ab_search

    cfg = _MemConfig({
        "prowlarr.indexer_ids": "1,3,5,7",
        "download_routing.libraries": {
            "music": {"prowlarr_indexer_ids": [3, 9]},
            "audiobooks": {"prowlarr_indexer_ids": [5, 11]},
        },
    })
    monkeypatch.setattr(torrent_plugin, "config_manager", cfg)
    monkeypatch.setattr("core.settings.config_manager", cfg)

    assert torrent_plugin._parse_indexer_id_filter() == [3]
    assert ab_search._configured_indexer_ids() == [5]

    # When global allowlist is empty, library selection stands on its own
    cfg.set("prowlarr.indexer_ids", "")
    assert torrent_plugin._parse_indexer_id_filter() == [3, 9]
    assert ab_search._configured_indexer_ids() == [5, 11]


def test_audiobook_defaults_include_safe_seeding_and_cleanup():
    defaults = ConfigManager.__new__(ConfigManager)._get_default_config()
    ab = defaults["audiobooks"]
    assert ab["seed_ratio_goal"] == 0
    assert ab["seed_time_goal_hours"] == 0
    assert ab["seed_remove_data"] is True
    assert ab["seed_mode"] == "soulsync"
    assert ab["usenet_remove_completed"] == "off"
    assert defaults["torrent_client"]["name"] == ""
    assert defaults["usenet_client"]["name"] == ""


def test_routing_preserves_video_library_metadata_and_effective_options(monkeypatch):
    cfg = _MemConfig({
        "torrent_client.type": "qbittorrent",
        "torrent_client.category": "soulsync",
        "download_routing.libraries": {
            "video_library:2": {"torrent_save_path": "/downloads/4k"},
        },
    })
    monkeypatch.setattr(TC, "config_manager", cfg)
    monkeypatch.setattr(UC, "config_manager", cfg)
    monkeypatch.setattr(R, "config_manager", cfg)

    libs = R.list_all_routings([
        {
            "key": "video_library:2",
            "id": 2,
            "name": "Movies 4K",
            "kind": "movie",
            "media_type": "video",
            "builtin": "4k",
            "enabled": True,
            "usable": True,
            "path": "/media/movies-4k",
            "options": {
                "sources": ["torrent", "usenet"],
                "indexer_ids": [5],
                "torrent_category": "movies-4k",
                "usenet_category": "movies-4k",
            },
            "torrent_category": "movies-4k",
            "usenet_category": "movies-4k",
            "indexer_ids": [5],
            "sources": ["torrent", "usenet"],
        }
    ])
    v4k = next(l for l in libs if l["key"] == "video_library:2")
    assert v4k["id"] == 2
    assert v4k["kind"] == "movie"
    assert v4k["path"] == "/media/movies-4k"
    assert v4k["effective"]["torrent_category"] == "movies-4k"
    assert v4k["effective"]["torrent_save_path"] == "/downloads/4k"
    assert v4k["effective"]["prowlarr_indexer_ids"] == [5]
    assert v4k["effective"]["download_source_priority"] == ["torrent", "usenet"]


def test_disjoint_global_and_library_indexers_never_fall_back_to_all():
    from core.audiobook_release_search import _configured_indexer_ids
    from core.download_plugins.torrent import _effective_music_indexer_ids

    def _disjoint_ab(key, default=None):
        if key == "download_routing.libraries":
            return {"audiobooks": {"prowlarr_indexer_ids": [3]}}
        if key == "prowlarr.indexer_ids":
            return "2,5"
        return default

    with patch("core.settings.config_manager.get", side_effect=_disjoint_ab):
        assert _configured_indexer_ids() == []

    def _disjoint_music(key, default=None):
        if key == "download_routing.libraries":
            return {"music": {"prowlarr_indexer_ids": [3]}}
        if key == "prowlarr.indexer_ids":
            return "2,5"
        return default

    with patch("core.download_plugins.torrent.config_manager.get", side_effect=_disjoint_music):
        assert _effective_music_indexer_ids() == []


def test_audiobook_soulsync_seeding_sweep_respects_opt_in_default():
    from core.downloads import seeding

    with patch("core.settings.config_manager.get", side_effect=lambda k, d=None: d):
        res = seeding.sweep_audiobooks()
        assert res["status"] == "skipped"
        assert res["reason"] == "no_goals_set"


def test_audiobook_soulsync_seeding_sweep_releases_met_goal():
    from core.downloads import seeding

    seeding._released_ab_hashes.clear()
    removed = []

    from types import SimpleNamespace

    class _FakeAdapter:
        async def get_status(self, ref):
            return SimpleNamespace(ratio=2.5, seeding_time=7200)

        async def remove(self, ref, delete_files=True):
            removed.append((ref, delete_files))
            return True

    class _FakeAbDb:
        def get_downloads(self, active_only=False):
            return [
                {
                    "download_id": "dl-1",
                    "title": "Project Hail Mary",
                    "source": "torrent",
                    "status": "completed",
                    "client_id": "hash-abc-123",
                    "client_instance": "ab-qbit",
                    "completed_at": 1700000000.0,
                }
            ]

    cfg = {
        "audiobooks.seed_mode": "soulsync",
        "audiobooks.seed_ratio_goal": 1.5,
        "audiobooks.seed_time_goal_hours": 0,
        "audiobooks.seed_remove_data": True,
    }
    adapter = _FakeAdapter()
    with (
        patch("core.settings.config_manager.get", side_effect=lambda k, d=None: cfg.get(k, d)),
        patch("core.audiobook_database.get_audiobook_db", return_value=_FakeAbDb()),
        patch("core.torrent_clients.get_adapter_for_library", return_value=adapter),
        patch("core.torrent_clients.get_adapter_for_client", return_value=adapter) as by_client,
    ):
        res = seeding.sweep_audiobooks()
        assert res == {"status": "completed", "checked": 1, "released": 1, "seeding": 0}
        assert removed == [("hash-abc-123", True)]
        by_client.assert_called_once_with("ab-qbit")
    seeding._released_ab_hashes.clear()
