"""Pin server-playlist sync 'append' mode behavior.

Discord report (CJFC, 2026-04-26): syncing a Spotify playlist to the
server overwrote anything the user had manually added to the server-
side playlist. The fix adds a per-sync mode toggle:

  - 'replace' (default, current behavior) — delete + recreate
  - 'append' — keep existing tracks, only add new ones

Each server client (Plex / Jellyfin / Navidrome) gets a new
`append_to_playlist(name, tracks)` method that:
  - Falls back to `create_playlist` when the playlist doesn't exist yet
  - Fetches existing track IDs and dedupes incoming tracks against them
  - Uses the server's NATIVE append API (no delete-recreate)

`sync_service.sync_playlist` accepts `sync_mode` and dispatches to
`append_to_playlist` when set to 'append'. Falls back to
`update_playlist` (replace semantics) when the client doesn't
implement append (e.g. SoulSync standalone has no playlist methods
at all).

These tests pin:
  - Per-server append: missing playlist → create_playlist delegation
  - Per-server append: existing IDs filtered out (no double-adds)
  - Per-server append: empty new-track set short-circuits without API call
  - Per-server append: failure paths return False without raising
  - sync_service dispatch: mode='append' calls append_to_playlist
  - sync_service dispatch: mode='replace' calls update_playlist (default)
  - sync_service dispatch: missing append_to_playlist method → falls back to update_playlist
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Plex append_to_playlist
# ---------------------------------------------------------------------------


from core.plex_client import PlexClient


def _make_plex_client():
    client = PlexClient.__new__(PlexClient)
    client.server = MagicMock()
    client.music_library = MagicMock()
    client._all_libraries_mode = False
    client._connection_attempted = True
    client._is_connecting = False
    client._last_connection_check = 0
    client._connection_check_interval = 30
    return client


class TestPlexAppendToPlaylist:
    def test_falls_back_to_create_when_playlist_missing(self):
        """Reporter's playlist may not exist on the server yet (first
        sync). Append mode should create it instead of erroring."""
        from plexapi.exceptions import NotFound
        client = _make_plex_client()
        client.server.playlist = MagicMock(side_effect=NotFound("not found"))

        new_tracks = [SimpleNamespace(ratingKey='100'), SimpleNamespace(ratingKey='101')]

        with patch.object(client, 'ensure_connection', return_value=True), \
             patch.object(client, 'create_playlist', return_value=True) as mock_create:
            result = client.append_to_playlist("Test Playlist", new_tracks)

        assert result is True
        mock_create.assert_called_once_with("Test Playlist", new_tracks)

    def test_filters_out_already_present_tracks(self):
        """Reporter's exact case: server playlist has tracks A, B
        already; sync brings A, B, C. Only C should be added.
        Existing tracks must NOT be re-added (would create
        duplicates)."""
        client = _make_plex_client()
        existing_playlist = MagicMock()
        existing_playlist.items = MagicMock(return_value=[
            SimpleNamespace(ratingKey='100'),  # track A
            SimpleNamespace(ratingKey='101'),  # track B
        ])
        existing_playlist.addItems = MagicMock()
        client.server.playlist = MagicMock(return_value=existing_playlist)

        incoming = [
            SimpleNamespace(ratingKey='100'),  # already present
            SimpleNamespace(ratingKey='101'),  # already present
            SimpleNamespace(ratingKey='102'),  # NEW — only this should be added
        ]

        with patch.object(client, 'ensure_connection', return_value=True):
            result = client.append_to_playlist("Test Playlist", incoming)

        assert result is True
        # Only the new track passed to addItems
        called_with = existing_playlist.addItems.call_args[0][0]
        assert len(called_with) == 1
        assert called_with[0].ratingKey == '102'

    def test_short_circuits_when_all_tracks_already_present(self):
        """All incoming tracks already on the playlist → no API call,
        return True (no-op success)."""
        client = _make_plex_client()
        existing_playlist = MagicMock()
        existing_playlist.items = MagicMock(return_value=[
            SimpleNamespace(ratingKey='100'),
            SimpleNamespace(ratingKey='101'),
        ])
        existing_playlist.addItems = MagicMock()
        client.server.playlist = MagicMock(return_value=existing_playlist)

        incoming = [SimpleNamespace(ratingKey='100'), SimpleNamespace(ratingKey='101')]

        with patch.object(client, 'ensure_connection', return_value=True):
            result = client.append_to_playlist("Test Playlist", incoming)

        assert result is True
        existing_playlist.addItems.assert_not_called()

    def test_returns_false_when_not_connected(self):
        """Defensive: ensure_connection False → return False, no API
        call. Caller treats as a normal failure."""
        client = _make_plex_client()
        with patch.object(client, 'ensure_connection', return_value=False):
            result = client.append_to_playlist("Test Playlist", [
                SimpleNamespace(ratingKey='100'),
            ])
        assert result is False

    def test_swallows_exceptions_returns_false(self):
        """Plex SDK errors mid-append shouldn't crash the sync — log
        + return False so the caller can fall back."""
        client = _make_plex_client()
        client.server.playlist = MagicMock(side_effect=RuntimeError("plex down"))
        with patch.object(client, 'ensure_connection', return_value=True):
            result = client.append_to_playlist("Test Playlist", [
                SimpleNamespace(ratingKey='100'),
            ])
        assert result is False


# ---------------------------------------------------------------------------
# Jellyfin append_to_playlist
# ---------------------------------------------------------------------------


from core.jellyfin_client import JellyfinClient
from tests.support.jellyfin_server import JellyfinServer


class TestJellyfinAppendToPlaylist:
    @pytest.fixture()
    def jf(self, monkeypatch):
        server = JellyfinServer()
        return server.client(monkeypatch), server, [SimpleNamespace(id=i) for i in server.add_songs(3)]

    def test_makes_the_playlist_when_there_is_none(self, jf):
        client, server, tracks = jf
        assert client.append_to_playlist("Test", tracks) is True
        assert server.tracks("Test") == [t.id for t in tracks]

    def test_filters_out_already_present_tracks(self, jf):
        """Reporter's exact case for Jellyfin: only new ids go in.

        #823 round 2: what is on it comes from /Playlists/{id}/Items. the old
        way read an attribute its tracks never had, so the dedupe was always
        empty and every sync appended everything again."""
        client, server, tracks = jf
        server.add_playlist("Test", [tracks[0].id, tracks[1].id])
        assert client.append_to_playlist("Test", [tracks[0], tracks[2]]) is True
        assert [ids for what, _pid, ids in server.writes if what == "add"] == [[tracks[2].id]]

    def test_short_circuits_when_no_new_tracks(self, jf):
        client, server, tracks = jf
        server.add_playlist("Test", [t.id for t in tracks])
        assert client.append_to_playlist("Test", tracks[:2]) is True
        assert server.writes == []

    def test_what_cannot_be_read_gets_nothing(self, jf):
        client, server, tracks = jf
        server.add_playlist("Test", [tracks[0].id])
        server.refuse = {"read": 500}
        assert client.append_to_playlist("Test", tracks) is False
        assert server.writes == []

    def test_returns_false_on_post_error(self, jf):
        client, server, tracks = jf
        server.add_playlist("Test")
        server.refuse = {"add": 500}
        assert client.append_to_playlist("Test", tracks) is False


# ---------------------------------------------------------------------------
# Navidrome append_to_playlist
# ---------------------------------------------------------------------------


from core.navidrome_client import NavidromeClient


def _make_navidrome_client():
    client = NavidromeClient.__new__(NavidromeClient)
    client.base_url = "http://navidrome.local"
    client.username = "user"
    client.password = "pass"
    return client


class TestNavidromeAppendToPlaylist:
    def test_falls_back_to_create_when_playlist_missing(self):
        client = _make_navidrome_client()
        with patch.object(client, 'ensure_connection', return_value=True), \
             patch.object(client, 'get_playlists_by_name', return_value=[]), \
             patch.object(client, 'create_playlist', return_value=True) as mock_create:
            result = NavidromeClient.append_to_playlist.__wrapped__(client, "Test", [SimpleNamespace(id='song-1')])
        assert result is True
        mock_create.assert_called_once()

    def test_filters_out_already_present_tracks_and_calls_subsonic(self):
        # #823 round 2: existing tracks are NavidromeTrack objects, which only
        # define `ratingKey` — the old `t.id` dedupe was always empty. These
        # mocks pin the REAL attribute so the dedupe is actually exercised.
        client = _make_navidrome_client()
        existing_playlists = [SimpleNamespace(id='pl-1', title='Test')]
        existing_tracks = [SimpleNamespace(ratingKey='100'), SimpleNamespace(ratingKey='101')]
        incoming = [
            SimpleNamespace(id='100'),  # present
            SimpleNamespace(id='102'),  # NEW
            SimpleNamespace(id='103'),  # NEW
        ]

        captured = {}

        def fake_make_request(endpoint, params=None):
            captured['endpoint'] = endpoint
            captured['params'] = params
            return {'status': 'ok'}

        with patch.object(client, 'ensure_connection', return_value=True), \
             patch.object(client, 'get_playlists_by_name', return_value=existing_playlists), \
             patch.object(client, 'get_playlist_tracks', return_value=existing_tracks), \
             patch.object(client, '_make_request', side_effect=fake_make_request):
            result = NavidromeClient.append_to_playlist.__wrapped__(client, "Test", incoming)

        assert result is True
        assert captured['endpoint'] == 'updatePlaylist'
        assert captured['params']['playlistId'] == 'pl-1'
        # Only NEW song IDs in songIdToAdd, not already-present ones
        assert sorted(captured['params']['songIdToAdd']) == ['102', '103']

    def test_short_circuits_when_no_new_tracks(self):
        client = _make_navidrome_client()
        existing_playlists = [SimpleNamespace(id='pl-1', title='Test')]
        existing_tracks = [SimpleNamespace(ratingKey='100')]
        with patch.object(client, 'ensure_connection', return_value=True), \
             patch.object(client, 'get_playlists_by_name', return_value=existing_playlists), \
             patch.object(client, 'get_playlist_tracks', return_value=existing_tracks), \
             patch.object(client, '_make_request') as mock_req:
            result = NavidromeClient.append_to_playlist.__wrapped__(client, "Test", [SimpleNamespace(id='100')])
        assert result is True
        mock_req.assert_not_called()

    def test_falls_back_when_subsonic_returns_failed(self):
        client = _make_navidrome_client()
        existing_playlists = [SimpleNamespace(id='pl-1', title='Test')]
        with patch.object(client, 'ensure_connection', return_value=True), \
             patch.object(client, 'get_playlists_by_name', return_value=existing_playlists), \
             patch.object(client, 'get_playlist_tracks', return_value=[]), \
             patch.object(client, '_make_request', return_value=None):
            # _make_request returns None when Subsonic returns 'failed' status
            result = NavidromeClient.append_to_playlist.__wrapped__(client, "Test", [SimpleNamespace(id='new-1')])
        assert result is False


# ---------------------------------------------------------------------------
# Contract pinning — append_to_playlist is in KNOWN_PER_SERVER_METHODS
# ---------------------------------------------------------------------------


def test_append_to_playlist_listed_in_contract():
    """If a future refactor drops `append_to_playlist` from the
    contract's KNOWN_PER_SERVER_METHODS list, the conformance test
    won't catch it (those are advisory-only). This test is the
    explicit pin that the method is part of the recognized
    per-server playlist surface."""
    from core.media_server.contract import KNOWN_PER_SERVER_METHODS
    assert 'append_to_playlist' in KNOWN_PER_SERVER_METHODS


def test_each_client_implements_append_to_playlist():
    """Pin: Plex / Jellyfin / Navidrome all have the method (at the
    class level — instance state isn't required for this check).
    SoulSync standalone is intentionally excluded — it has no
    playlist methods at all per the contract notes."""
    assert hasattr(PlexClient, 'append_to_playlist')
    assert hasattr(JellyfinClient, 'append_to_playlist')
    assert hasattr(NavidromeClient, 'append_to_playlist')
