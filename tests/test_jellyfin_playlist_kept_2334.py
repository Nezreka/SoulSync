"""#2334: synced playlists on jellyfin went to 0 tracks.

a replace cleared the playlist first and added the tracks after. jellyfin
answers 204 to an add of an id it doesn't know and drops it quietly (#2235),
so when soulsync's ids for the tracks had gone stale (jellyfin rescanned or
the files moved) every add was dropped and the playlist was left empty, and
the sync called it a success. a refused add went further: update_playlist
deleted the playlist and made it again, and a create whose add was refused
too left an empty one.

now jellyfin is asked first which of the tracks it knows. when that is less
than half, or a write is refused, the playlist is kept as it was and the sync
says why. tests/sync/test_jellyfin_playlist_versions.py has the writes.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from services.sync_service import PlaylistSyncService
from tests.support.jellyfin_server import SERVERS, JellyfinServer

STALE = [n * 32 for n in "123"]


@pytest.fixture(params=SERVERS)
def jf(request, monkeypatch):
    server = JellyfinServer(request.param)
    songs = server.add_songs(5)
    server.add_playlist("daily mix 1", songs[:3])
    return server.client(monkeypatch), server, songs


def _tracks(ids):
    return [SimpleNamespace(ratingKey=i, id=i) for i in ids]


# ── replace ──────────────────────────────────────────────────────────────────

def test_stale_ids_never_empty_the_playlist_on_replace(jf):
    client, server, songs = jf
    assert client.update_playlist("daily mix 1", _tracks(STALE)) is False
    assert server.tracks("daily mix 1") == songs[:3]         # it used to end at []
    assert server.writes == []                               # not deleted and made again
    assert "jellyfin doesn't know 3 of the 3" in client.last_playlist_write_refusal
    assert "library scan" in client.last_playlist_write_refusal


def test_mostly_stale_ids_keep_the_playlist(jf):
    client, server, songs = jf
    assert client.update_playlist("daily mix 1", _tracks([songs[3], *STALE[:2]])) is False
    assert server.tracks("daily mix 1") == songs[:3] and server.writes == []


def test_a_few_stale_ids_still_replace(jf):
    client, server, songs = jf
    assert client.update_playlist("daily mix 1", _tracks([*songs[3:], STALE[0]])) is True
    assert server.tracks("daily mix 1") == songs[3:]         # the readback reports the stale one
    assert client.last_playlist_write_refusal is None


def test_a_refused_add_keeps_the_playlist_instead_of_recreating_it(jf):
    client, server, songs = jf
    before = server.playlist("daily mix 1")
    server.refuse = {"add": 500}
    assert client.update_playlist("daily mix 1", _tracks(songs[3:])) is False
    assert server.playlist("daily mix 1") is before and before.tracks == songs[:3]
    assert "HTTP 500" in client.last_playlist_write_refusal


def test_no_jellyfin_ids_at_all_never_deletes_the_playlist(jf):
    client, server, songs = jf
    assert client.update_playlist("daily mix 1", _tracks(["not-a-guid", None])) is False
    assert server.tracks("daily mix 1") == songs[:3]


def test_an_empty_playlist_takes_what_lands(jf):
    client, server, songs = jf
    server.add_playlist("new and empty")
    assert client.update_playlist("new and empty", _tracks([STALE[0], songs[3]])) is True
    assert server.tracks("new and empty") == [songs[3]]


def test_a_server_that_cannot_say_which_songs_it_knows_is_not_written(jf, monkeypatch):
    client, server, songs = jf
    monkeypatch.setattr(client, "_known_ids", lambda ids: None)
    assert client.update_playlist("daily mix 1", _tracks(songs[3:])) is False
    assert server.tracks("daily mix 1") == songs[:3] and server.writes == []


# ── reconcile ────────────────────────────────────────────────────────────────

def test_stale_ids_never_empty_the_playlist_on_reconcile(jf):
    client, server, songs = jf
    for ids in (STALE, ["nope"]):
        assert client.reconcile_playlist("daily mix 1", _tracks(ids)) is False
        assert server.tracks("daily mix 1") == songs[:3] and server.writes == []


# ── the sync ─────────────────────────────────────────────────────────────────

def _lib(rk, title):
    # the shape the sync hands jellyfin: a library row with both ids
    return SimpleNamespace(ratingKey=rk, id=rk, title=title, artist="Muse", album="Album")


def _src(sid, name):
    return SimpleNamespace(id=sid, name=name, artists=["Muse"], album="Album", duration_ms=200000)


def _sync(client, matches, mode):
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    service.syncing_playlists = set()
    service.progress_callbacks = {}
    service.clear_progress_callback = Mock()
    service._find_track_in_media_server = AsyncMock(side_effect=matches)
    client.is_connected = lambda: True
    service._get_active_media_client = lambda *a, **k: (client, 'jellyfin')
    playlist = SimpleNamespace(id="pl", name="daily mix 1",
                               tracks=[_src(str(i), f"t{i}") for i in range(len(matches))])
    return asyncio.run(service.sync_playlist(playlist, sync_mode=mode))


@pytest.mark.parametrize("mode", ["replace", "reconcile"])
def test_a_sync_with_stale_ids_keeps_the_playlist_and_says_why(jf, mode):
    client, server, songs = jf
    matches = [(_lib(STALE[0], "map of the problematique"), 1.0), (_lib(STALE[1], "the man"), 1.0)]
    result = _sync(client, matches, mode)
    assert server.tracks("daily mix 1") == songs[:3] and server.writes == []
    assert any("was not changed" in e and "library scan" in e for e in result.errors)


def test_the_refusal_is_not_followed_by_a_replace():
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    client = Mock(spec=['reconcile_playlist', 'update_playlist', 'last_playlist_write_refusal'])
    client.reconcile_playlist.return_value = False
    client.last_playlist_write_refusal = "kept"
    assert service._reconcile_or_replace(client, 'x', []) is False
    client.update_playlist.assert_not_called()
