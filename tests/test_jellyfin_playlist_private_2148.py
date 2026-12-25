"""#2148: playlists SoulSync made on Jellyfin were always public.

jellyfin 10.9+ CreatePlaylistDto.IsPublic defaults to true, and the create
body never set it, so a playlist made for one person showed up for every user
on the server. now it is private. one that is made again is seen by the same
people as before (tests/sync/test_jellyfin_playlist_versions.py).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.jellyfin_client import playlist_create_body
from tests.support.jellyfin_server import KIM, ME, JellyfinServer


def test_create_body_is_private_and_has_no_ids():
    body = playlist_create_body('Mix', 'USER1')
    assert body == {'Name': 'Mix', 'UserId': 'USER1', 'MediaType': 'Audio', 'IsPublic': False}
    shared = playlist_create_body('Mix', 'USER1', shared_with=['kim'])
    assert shared == {**body, 'Users': [{'UserId': 'kim', 'CanEdit': False}]}


@pytest.mark.parametrize("version", ["10.9", "10.10", "10.11", "12"])
def test_a_new_playlist_is_made_private(version, monkeypatch):
    server = JellyfinServer(version)
    client, songs = server.client(monkeypatch), server.add_songs(2)
    assert client.create_playlist('Mix', [SimpleNamespace(id=i) for i in songs]) is True
    made = server.playlist('Mix')
    assert made.tracks == songs and made.seen_by(ME) and not made.seen_by(KIM)
