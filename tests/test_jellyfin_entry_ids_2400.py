"""#2400: align and replace emptied playlists on jellyfin 12.1.

jellyfin 12.1 gives a playlist entry the track's own id as its PlaylistItemId.
align and the in-place replace both added the tracks again and then deleted
the old entries by those ids, and a delete by a track id takes every entry of
that track, the new ones too. the playlist ended at 0 and the #2334 readback
passed, because it ran before the delete.

on a server like that the playlist is now cleared and written in order, after
checking jellyfin knows the tracks, and put back if the write doesn't land.
servers that give each entry its own id keep the add first, remove after way.
"""

from __future__ import annotations

import pytest
import requests

from core.jellyfin_client import JellyfinClient
from tests.test_server_playlist_link_2098 import _Resp, _tracks

A, B, C, D, E = ("a" * 32, "b" * 32, "c" * 32, "d" * 32, "e" * 32)
STALE1, STALE2 = ("1" * 32, "2" * 32)


class Jellyfin121:
    """the reporter's repro: entry id == track id, a delete by entry id takes
    every entry carrying it, an add of an unknown id is dropped with a 204"""

    def __init__(self, entries, known=(A, B, C, D, E)):
        self.entries = list(entries)
        self.known = set(known)
        self.refuse_add = False
        self.calls = []

    def get(self, endpoint, params=None):
        if endpoint == '/Items':
            ids = (params or {}).get('Ids', '').split(',')
            return {'Items': [{'Id': i} for i in ids if i in self.known]}
        if endpoint.startswith('/Playlists/'):
            return {'Items': [{'Id': t, 'PlaylistItemId': t} for t in self.entries]}
        return None

    def post(self, url, params=None, headers=None, timeout=None, json=None):
        self.calls.append(('POST', params['Ids']))
        if self.refuse_add:
            return _Resp(500)
        self.entries += [i for i in params['Ids'].split(',') if i in self.known]
        return _Resp(204)

    def delete(self, url, params=None, headers=None, timeout=None):
        self.calls.append(('DELETE', params['EntryIds']))
        gone = set(params['EntryIds'].split(','))
        self.entries = [t for t in self.entries if t not in gone]
        return _Resp(204)


@pytest.fixture
def jf(monkeypatch):
    def build(entries, **kw):
        server = Jellyfin121(entries, **kw)
        client = JellyfinClient.__new__(JellyfinClient)
        client.base_url, client.api_key, client.user_id = "http://jf", "KEY", "USER1"
        client.ensure_connection = lambda: True
        client._auth_header = lambda: "auth"
        client._make_request = server.get
        client.last_playlist_write_refusal = None
        client.get_playlist_by_name = lambda name: type('P', (), {'id': 'PL1', 'title': name})()
        client.get_playlist_by_id = lambda pid: type('P', (), {'id': pid, 'title': 'mix'})()
        monkeypatch.setattr(requests, "post", server.post)
        monkeypatch.setattr(requests, "delete", server.delete)
        monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: False)
        return client, server
    return build


def test_align_keeps_every_track_in_the_new_order(jf):
    client, server = jf([A, B, C])
    assert client.reorder_playlist('PL1', 'Italiano', [C, A, B]) is True
    assert server.entries == [C, A, B]          # it used to end at []


def test_an_in_place_replace_keeps_the_tracks(jf):
    client, server = jf([A, B, C])
    assert client.update_playlist('Italiano', _tracks(B, D, E)) is True
    assert server.entries == [B, D, E]
    assert client.last_playlist_write_refusal is None


def test_stale_ids_are_checked_before_anything_comes_out(jf):
    """the #2334 guard still holds on the clearing path: jellyfin is asked
    first, so a list it mostly doesn't know never empties the playlist"""
    client, server = jf([A, B, C])
    assert client.update_playlist('Italiano', _tracks(D, STALE1, STALE2)) is False
    assert server.entries == [A, B, C]
    assert not any(kind == 'DELETE' for kind, _ in server.calls)
    assert "doesn't know 2 of the 3" in client.last_playlist_write_refusal


def test_a_write_that_does_not_land_puts_the_old_tracks_back(jf):
    client, server = jf([A, B, C])
    server.refuse_add = True
    assert client.update_playlist('Italiano', _tracks(D, E)) is False
    assert 'HTTP 500' in client.last_playlist_write_refusal


def test_put_back_restores_the_old_order(jf, monkeypatch):
    client, server = jf([A, B, C])
    real_post = server.post
    state = {'n': 0}

    def flaky_post(url, params=None, **kw):
        state['n'] += 1
        if state['n'] == 1:                     # the rewrite's add fails, the put-back works
            server.calls.append(('POST', params['Ids']))
            return _Resp(500)
        return real_post(url, params=params, **kw)

    monkeypatch.setattr(requests, "post", flaky_post)
    assert client.update_playlist('Italiano', _tracks(D, E)) is False
    assert server.entries == [A, B, C]


def test_reconcile_still_adds_and_removes(jf):
    client, server = jf([A, B, C])
    assert client.reconcile_playlist('Italiano', _tracks(A, B, D)) is True
    assert sorted(server.entries) == sorted([A, B, D])


def test_servers_with_their_own_entry_ids_keep_add_first():
    entries = [(A, 'e1'), (B, 'e2')]
    assert JellyfinClient._entries_removable_one_by_one(entries) is True
    assert JellyfinClient._entries_removable_one_by_one([(A, A), (B, B)]) is False
    assert JellyfinClient._entries_removable_one_by_one([(A, 'e1'), (B, 'e1')]) is False
    assert JellyfinClient._entries_removable_one_by_one([(A, '')]) is False
