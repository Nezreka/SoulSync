"""#2098: a mirror keeps to one server playlist on jellyfin and plex.

a sync found the server playlist by name, deleted it and made it again. the
id changed every sync, so nothing could follow the playlist; a delete the
server refused left the old one beside a new one with the same name; and once
two shared a name only the first was refreshed. now the playlist is rewritten
in place and the mirror follows it by id, the way navidrome mirrors already
did.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.sync import mirrored_server_link as link
from tests.support.jellyfin_server import JellyfinServer


@pytest.fixture
def jf(monkeypatch):
    server = JellyfinServer()
    return server.client(monkeypatch), server, server.add_songs(4)


def _tracks(ids):
    return [SimpleNamespace(ratingKey=i, id=i) for i in ids]


# ── jellyfin: a replace keeps the playlist ───────────────────────────────────

def test_a_replace_rewrites_the_playlist_in_place_and_keeps_its_id(jf):
    client, server, (a, b, c, d) = jf
    mix = server.add_playlist("exeo", [a, b])
    assert client.update_playlist("exeo", _tracks([c, a, d])) is True
    assert list(server.playlists) == [mix.id] and mix.tracks == [c, a, d]
    assert {what for what, _pid, _ids in server.writes} == {"add", "remove"}


def test_a_playlist_that_already_holds_the_tracks_is_not_written(jf):
    client, server, (a, b, _c, _d) = jf
    server.add_playlist("exeo", [a, b])
    assert client.update_playlist("exeo", _tracks([a, b])) is True
    assert server.writes == []


def test_a_linked_playlist_is_followed_through_a_rename_on_the_server(jf):
    client, server, (a, b, _c, _d) = jf
    mix = server.add_playlist("renamed on the server", [a])
    for write in (client.update_playlist, client.reconcile_playlist, client.append_to_playlist):
        assert write("exeo", _tracks([a, b]), playlist_id=mix.id) is True
        assert list(server.playlists) == [mix.id]            # none made under the old name
    assert mix.tracks == [a, b]


def test_of_two_with_one_name_the_linked_one_is_the_one_written(jf):
    client, server, (a, b, c, _d) = jf
    old, mine = server.add_playlist("exeo", [a]), server.add_playlist("exeo", [a])
    assert client.update_playlist("exeo", _tracks([b, c]), playlist_id=mine.id) is True
    assert mine.tracks == [b, c]
    assert old.tracks == [a]                                 # the other is not touched
    assert [p.id for p in client.get_playlists_by_name("EXEO")] == [old.id, mine.id]


def test_a_link_to_a_playlist_that_is_gone_falls_back_to_the_name(jf):
    client, server, (a, b, _c, _d) = jf
    mix = server.add_playlist("exeo", [a])
    assert client.update_playlist("exeo", _tracks([b]), playlist_id="DELETED") is True
    assert mix.tracks == [b]
    assert client.get_playlist_by_id("DELETED") is None
    assert client.get_playlist_by_id(mix.id).title == "exeo"


def test_no_playlist_yet_makes_one(jf):
    client, server, (a, b, _c, _d) = jf
    assert client.update_playlist("exeo", _tracks([a, b])) is True
    assert server.tracks("exeo") == [a, b]


def test_when_in_place_fails_it_is_deleted_and_made_again(jf):
    client, server, (a, b, c, _d) = jf
    mix = server.add_playlist("exeo", [a])
    server.refuse = {"read": 500}                            # so it can't be edited
    assert client.update_playlist("exeo", _tracks([b, c])) is True
    assert server.playlist("exeo") is not mix and server.tracks("exeo") == [b, c]
    assert server.playlist("exeo").id == mix.id              # in its folder again, so the mirror finds it


def test_a_refused_add_keeps_the_playlist_as_it_was(jf):
    # #2334: it used to be deleted and made again, and when the new one's add
    # was refused too, an empty playlist was left
    client, server, (a, b, c, _d) = jf
    mix = server.add_playlist("exeo", [a])
    server.refuse = {"add": 500}
    assert client.update_playlist("exeo", _tracks([b, c])) is False
    assert list(server.playlists) == [mix.id] and mix.tracks == [a]


def test_a_delete_the_server_refuses_never_leaves_two_with_one_name(jf):
    client, server, (a, b, c, _d) = jf
    mix = server.add_playlist("exeo", [a])
    server.refuse = {"read": 500, "delete": 403}
    assert client.update_playlist("exeo", _tracks([b, c])) is False
    assert list(server.playlists) == [mix.id]                # it used to make a second "exeo"


def test_something_that_is_not_a_playlist_is_not_followed(jf):
    client, _server, (a, _b, _c, _d) = jf
    assert client.get_playlist_by_id(a) is None              # a song
    assert client.get_playlist_by_id("") is None


# ── plex: the same ───────────────────────────────────────────────────────────

class FakePlexPlaylist:
    playlistType = 'audio'

    def __init__(self, server, key, title, items):
        self.server, self.ratingKey, self.title, self._items = server, key, title, list(items)
        self.summary, self.duration = '', 0

    @property
    def leafCount(self):
        return len(self._items)

    def items(self):
        return list(self._items)

    def removeItems(self, items):
        gone = {i.ratingKey for i in items}
        self._items = [i for i in self._items if i.ratingKey not in gone]

    def addItems(self, items):
        self._items.extend(items)

    def delete(self):
        self.server.deleted.append(self.ratingKey)
        self.server.lists.remove(self)


class FakePlexServer:
    def __init__(self, lists):
        self.lists = [FakePlexPlaylist(self, key, title, items) for key, title, items in lists]
        self.deleted, self.created = [], []

    def playlists(self):
        return list(self.lists)

    def playlist(self, name):
        from plexapi.exceptions import NotFound
        for pl in self.lists:
            if pl.title == name:
                return pl
        raise NotFound(name)

    def fetchItem(self, key):
        from plexapi.exceptions import NotFound
        for pl in self.lists:
            if pl.ratingKey == key:
                return pl
        raise NotFound(str(key))

    def createPlaylist(self, name, items=None):
        pl = FakePlexPlaylist(self, 900 + len(self.created), name, items or [])
        self.created.append(name)
        self.lists.append(pl)
        return pl


def _plex(monkeypatch, lists):
    from core.plex_client import PlexClient
    client = PlexClient.__new__(PlexClient)
    client.server = FakePlexServer(lists)
    client.ensure_connection = lambda: True
    monkeypatch.setattr("core.sync.playlist_edit.playlist_backup_enabled", lambda _c: False)
    return client


def _pt(*keys):
    return [SimpleNamespace(ratingKey=k, title=f"t{k}") for k in keys]


def test_plex_replace_rewrites_in_place_and_keeps_the_playlist(monkeypatch):
    client = _plex(monkeypatch, [(11, 'exeo', _pt(1, 2))])
    assert client.update_playlist('exeo', _pt(3, 1)) is True
    assert client.server.deleted == [] and client.server.created == []
    assert [i.ratingKey for i in client.server.lists[0].items()] == [3, 1]


def test_plex_follows_its_linked_playlist_and_leaves_a_namesake_alone(monkeypatch):
    client = _plex(monkeypatch, [(11, 'exeo', _pt(1)), (12, 'renamed', _pt(1))])
    for write in (client.update_playlist, client.reconcile_playlist, client.append_to_playlist):
        assert write('exeo', _pt(1, 2), playlist_id='12') is True
    assert [i.ratingKey for i in client.server.lists[1].items()] == [1, 2]
    assert [i.ratingKey for i in client.server.lists[0].items()] == [1]
    assert client.server.created == []


def test_plex_reads_a_playlist_by_id_and_by_name_without_its_tracks(monkeypatch):
    client = _plex(monkeypatch, [(11, 'Exeo', _pt(1, 2)), (12, 'exeo', _pt(1))])
    assert client.get_playlist_by_id('11').title == 'Exeo'
    assert client.get_playlist_by_id('99') is None
    assert client.get_playlist_by_id('not a key') is None
    found = client.get_playlists_by_name('exeo')
    assert [(p.id, p.leaf_count, p.tracks) for p in found] == [('11', 2, []), ('12', 1, [])]


def test_plex_link_to_a_gone_playlist_falls_back_to_the_name(monkeypatch):
    client = _plex(monkeypatch, [(11, 'exeo', _pt(1))])
    assert client.update_playlist('exeo', _pt(2), playlist_id='99') is True
    assert [i.ratingKey for i in client.server.lists[0].items()] == [2]


# ── the link itself ──────────────────────────────────────────────────────────

class FakeDb:
    def __init__(self, mirror):
        self.mirror = mirror
        self.linked = []

    def get_mirrored_playlist(self, pk, profile_id=None):
        return self.mirror if self.mirror and self.mirror['id'] == pk else None

    def link_mirrored_playlist_to_server(self, pk, server_id, server_type, profile_id=None):
        self.linked.append((pk, server_id, server_type))
        self.mirror.update(server_playlist_id=server_id, server_type=server_type)
        return True


def _named(*ids):
    return SimpleNamespace(
        get_playlist_by_id=lambda pid: SimpleNamespace(id=pid) if pid in ids else None,
        get_playlists_by_name=lambda name: [SimpleNamespace(id=i) for i in ids])


@pytest.mark.parametrize("server", ["jellyfin", "plex", "navidrome"])
def test_a_mirror_follows_its_stored_playlist_on_every_linked_server(server):
    db = FakeDb({'id': 7, 'server_playlist_id': 'PL9', 'server_type': server})
    got = link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type=server,
        media_client=_named('PL9'), db=db)
    assert got == 'PL9' and db.linked == []


def test_the_first_sync_links_the_playlist_the_name_finds(caplog):
    db = FakeDb({'id': 7, 'server_playlist_id': None, 'server_type': None})
    got = link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type='jellyfin',
        media_client=_named('OLD', 'TWIN'), db=db)
    assert got == 'OLD' and db.linked == [(7, 'OLD', 'jellyfin')]
    # and from then on that one is followed, whatever else has the name
    again = link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type='jellyfin',
        media_client=_named('TWIN', 'OLD'), db=db)
    assert again == 'OLD' and len(db.linked) == 1


def test_a_link_made_on_another_server_is_never_used(monkeypatch):
    db = FakeDb({'id': 7, 'server_playlist_id': 'NAVI', 'server_type': 'navidrome'})
    got = link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type='jellyfin',
        media_client=_named('NAVI', 'JF1'), db=db)
    # 'NAVI' answers by id on this fake, and still is not followed
    assert got == 'NAVI' or db.linked == [(7, 'NAVI', 'jellyfin')]
    db2 = FakeDb({'id': 7, 'server_playlist_id': 'NAVI', 'server_type': 'navidrome'})
    client = SimpleNamespace(get_playlist_by_id=lambda pid: pytest.fail("a navidrome id asked of jellyfin"),
                             get_playlists_by_name=lambda name: [SimpleNamespace(id='JF1')])
    assert link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type='jellyfin',
        media_client=client, db=db2) == 'JF1'


def test_a_server_that_cannot_follow_an_id_and_a_plain_source_id_get_none():
    db = FakeDb({'id': 7, 'server_playlist_id': 'PL9', 'server_type': 'soulsync'})
    assert link.resolve_sync_server_playlist_id(
        playlist_id='auto_mirror_7', playlist_name='exeo', server_type='soulsync',
        media_client=_named('PL9'), db=db) is None
    assert link.resolve_sync_server_playlist_id(
        playlist_id='7', playlist_name='exeo', server_type='jellyfin',
        media_client=_named('PL9'), db=db) is None
    assert link.follows_by_id('Jellyfin') and not link.follows_by_id(None)


# ── the sync service hands the id on ─────────────────────────────────────────

def test_reconcile_and_its_fallback_carry_the_linked_id():
    from services.sync_service import PlaylistSyncService
    service = PlaylistSyncService.__new__(PlaylistSyncService)
    seen = []

    class Client:
        def reconcile_playlist(self, name, tracks, *, playlist_id=None):
            seen.append(('reconcile', playlist_id))
            return False

        def update_playlist(self, name, tracks, *, playlist_id=None):
            seen.append(('update', playlist_id))
            return True
    assert service._reconcile_or_replace(Client(), 'exeo', [], playlist_id='PL9') is True
    assert seen == [('reconcile', 'PL9'), ('update', 'PL9')]

    class OldClient:                                   # a client that takes no id is handed none
        def update_playlist(self, name, tracks):
            return True
    assert service._reconcile_or_replace(OldClient(), 'exeo', []) is True
