"""#2374 (cremonies): reordering one of your own playlists and pressing sync
left the server in the old order. reconcile only adds and removes, so the
order only moved when someone opened the server editor and pressed align.

the sync of soulsync's own playlists now puts the server in the playlist's
order afterwards, with the same plan the align button uses. a mirror's order
belongs to its source, so it stays the align button's call.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.sync import playlist_order as po


class FakeNavidrome:
    def __init__(self, ids):
        self.ids = list(ids)
        self.writes = []

    def get_playlist_by_name(self, name):
        return SimpleNamespace(id="pl-1", title=name)

    def get_playlist_tracks(self, playlist_id):
        return [SimpleNamespace(ratingKey=i) for i in self.ids]

    def rewrite_playlist_order(self, playlist_id, name, ordered):
        self.writes.append((playlist_id, list(ordered)))
        self.ids = list(ordered)
        return True


class FakePlex:
    def __init__(self, ids):
        self.ids = list(ids)
        self.writes = []

    def get_playlist_by_name(self, name):
        return SimpleNamespace(id="77", title=name)

    def get_playlist_track_ids(self, playlist_id, playlist_name=""):
        return list(self.ids)

    def reorder_playlist(self, playlist_id, playlist_name, ordered):
        self.writes.append((playlist_id, list(ordered)))
        return True


def test_a_reordered_playlist_goes_to_the_server_in_its_order():
    nd = FakeNavidrome(["a", "b", "c"])
    assert po.align_after_sync("navidrome", nd, "Mine", ["c", "a", "b"]) == "aligned"
    assert nd.writes == [("pl-1", ["c", "a", "b"])]


def test_plex_reorders_in_place_by_the_playlist_it_found():
    px = FakePlex(["1", "2", "3"])
    assert po.align_after_sync("plex", px, "Mine", ["3", "2", "1"]) == "aligned"
    assert px.writes == [("77", ["3", "2", "1"])]


def test_in_order_writes_nothing_and_a_server_only_track_stays_last():
    nd = FakeNavidrome(["a", "b", "x"])
    assert po.align_after_sync("navidrome", nd, "Mine", ["a", "b"]) == "in_order"
    assert nd.writes == []
    nd = FakeNavidrome(["x", "b", "a"])
    assert po.align_after_sync("navidrome", nd, "Mine", ["a", "b"]) == "aligned"
    assert nd.writes[-1][1] == ["a", "b", "x"]


def test_a_track_not_on_the_server_is_never_added_by_the_order():
    nd = FakeNavidrome(["a", "b"])
    assert po.align_after_sync("navidrome", nd, "Mine", ["b", "new", "a"]) == "skipped"
    assert nd.writes == []


def test_an_unknown_server_or_a_missing_playlist_is_left_alone():
    assert po.align_after_sync("soulsync", Mock(), "Mine", ["a", "b"]) == "skipped"
    nd = FakeNavidrome(["a", "b"])
    nd.get_playlist_by_name = lambda name: None
    assert po.align_after_sync("navidrome", nd, "Mine", ["b", "a"]) == "skipped"
    assert nd.writes == []


def test_your_own_playlists_and_mirrors_follow_their_order():
    """a mirror follows its source's order too: a re-ordered spotify playlist
    kept its old order on the server"""
    rows = {5: {"id": 5, "source": "soulsync", "source_playlist_id": "x"},
            6: {"id": 6, "source": "spotify", "source_playlist_id": "y"}}
    db = SimpleNamespace(get_mirrored_playlist=lambda pk, profile_id=None: rows.get(pk))
    assert po.follows_its_order("mirrored_5", 1, db=db) is True
    assert po.follows_its_order("auto_mirror_5", 1, db=db) is True
    assert po.follows_its_order("mirrored_6", 1, db=db) is True
    # not a soulsync playlist, or one that's gone: left alone
    assert po.follows_its_order("5", 1, db=db) is False
    assert po.follows_its_order("mirrored_7", 1, db=db) is False


@pytest.mark.parametrize("own", [True, False])
def test_the_reconcile_sync_asks_for_the_order_only_for_soulsync_playlists(monkeypatch, own):
    """the wiring: a reconcile sync of a soulsync playlist reorders the
    server, anything else does not."""
    import core.wishlist_service as wishlist_module
    from services.sync_service import PlaylistSyncService
    monkeypatch.setattr(wishlist_module, "get_wishlist_service", lambda: Mock())
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    service.syncing_playlists = set()
    service._update_progress = Mock()
    service.clear_progress_callback = Mock()
    server_tracks = {"One": SimpleNamespace(ratingKey="b", title="One"),
                     "Two": SimpleNamespace(ratingKey="a", title="Two")}
    service._find_track_in_media_server = AsyncMock(
        side_effect=lambda t, *a, **k: (server_tracks[t.name], 1.0))
    service._resolve_mirrored_server_playlist_id = Mock(return_value=None)
    client = Mock()
    client.is_connected.return_value = True
    client.reconcile_playlist.return_value = True
    client.last_playlist_write_refusal = None
    client._last_validated_write_skipped = []
    service._get_active_media_client = lambda: (client, "plex")
    monkeypatch.setattr(po, "follows_its_order", lambda sync_id, profile_id=None, db=None: own)
    seen = []
    monkeypatch.setattr(po, "is_curated_mirror", lambda *a, **k: False)
    monkeypatch.setattr(po, "align_after_sync",
                        lambda server, c, name, desired, playlist_id=None, **_kw:
                        seen.append((server, name, desired)) or "aligned")
    tracks = [SimpleNamespace(id="s1", name="One", artists=["A"], album="X", duration_ms=1000),
              SimpleNamespace(id="s2", name="Two", artists=["A"], album="X", duration_ms=1000)]
    playlist = SimpleNamespace(id="mirrored_5", name="Mine", tracks=tracks)
    result = asyncio.run(service.sync_playlist(playlist, sync_mode="reconcile"))
    assert not result.errors
    client.reconcile_playlist.assert_called_once()
    assert seen == ([("plex", "Mine", ["b", "a"])] if own else [])


@pytest.mark.parametrize("mode,curated,writer,aligned", [
    ("append", True, "append_to_playlist", True),       # a late match goes in its place
    ("append", False, "append_to_playlist", False),     # a plain append stays an append
    ("replace", True, "reconcile_playlist", True),      # kept in place, not recreated
    ("replace", False, "update_playlist", False),
    ("reconcile", True, "reconcile_playlist", True),
])
def test_a_curated_mirror_follows_its_order_in_every_mode(monkeypatch, mode, curated, writer, aligned):
    """#2506: the server playlist follows a curated mirror's order whatever
    the sync mode, and a song added on the server keeps its place"""
    import core.wishlist_service as wishlist_module
    from services.sync_service import PlaylistSyncService
    monkeypatch.setattr(wishlist_module, "get_wishlist_service", lambda: Mock())
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    service.syncing_playlists = set()
    service._update_progress = Mock()
    service.clear_progress_callback = Mock()
    server_tracks = {"One": SimpleNamespace(ratingKey="b", title="One"),
                     "Two": SimpleNamespace(ratingKey="a", title="Two")}
    service._find_track_in_media_server = AsyncMock(
        side_effect=lambda t, *a, **k: (server_tracks[t.name], 1.0))
    service._resolve_mirrored_server_playlist_id = Mock(return_value=None)
    client = Mock()
    client.is_connected.return_value = True
    for w in ("append_to_playlist", "reconcile_playlist", "update_playlist"):
        getattr(client, w).return_value = True
    client.last_playlist_write_refusal = None
    client._last_validated_write_skipped = []
    service._get_active_media_client = lambda: (client, "plex")
    monkeypatch.setattr(po, "follows_its_order", lambda *a, **k: True)
    monkeypatch.setattr(po, "is_curated_mirror", lambda *a, **k: curated)
    seen = []
    monkeypatch.setattr(po, "align_after_sync",
                        lambda server, c, name, desired, playlist_id=None, extras_in_place=False:
                        seen.append(extras_in_place) or "aligned")
    tracks = [SimpleNamespace(id="s1", name="One", artists=["A"], album="X", duration_ms=1000),
              SimpleNamespace(id="s2", name="Two", artists=["A"], album="X", duration_ms=1000)]
    playlist = SimpleNamespace(id="mirrored_5", name="Mine", tracks=tracks)
    result = asyncio.run(service.sync_playlist(playlist, sync_mode=mode))
    assert not result.errors
    getattr(client, writer).assert_called_once()
    if aligned:
        assert seen == [curated]
    else:
        assert seen == []
