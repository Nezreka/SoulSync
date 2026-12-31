"""A song you own goes on the playlist, whatever the library calls it.

Reported on reddit (Dec 2026): 3 to 5 % of the songs were "in library" on both
sides and still not on the Jellyfin playlist. found in a real library too:
Dua Lipa's "Go Easy" is on a soundtrack filed under "Grand Theft Auto VI". Plex
had it for a month, every sync said "in library", and it was never put on the
playlist. the matcher missed it, the wishlist step found it, and that step only
runs after the playlist was written.

whole syncs here, with the real matcher against the stand-in Jellyfin.
"""

from __future__ import annotations

import asyncio
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.library2.media_mappings import upsert_mapping
from core.sync.match_overrides import reject_match
from database.music_database import MusicDatabase
from tests.support.catalogue_seed import seed_album, seed_artist, seed_track
from tests.support.jellyfin_server import JellyfinServer

SAVED = "2024-03-01T10:00:00Z"


class Home:
    """a library with its files on disk, and a Jellyfin that sees them"""

    def __init__(self, tmp_path, monkeypatch):
        self.db = MusicDatabase(str(tmp_path / "music.db"))
        self.folder = tmp_path / "music"
        self.server = JellyfinServer()
        self.files, self.wished = {}, []
        self.client = self.server.client(monkeypatch)
        self.server.add_playlist("Mix")

        class Here(MusicDatabase):     # still a class: its static helpers are used by name
            def __new__(cls, *a, **k):
                return self.db

        monkeypatch.setattr("database.music_database.MusicDatabase", Here)
        monkeypatch.setattr("database.music_database.get_database", lambda *a, **k: self.db)
        monkeypatch.setattr("core.settings.config_manager.get_active_media_server", lambda *a, **k: "jellyfin")
        wishes = SimpleNamespace(database=self.db, add_spotify_track_to_wishlist=self._wish)
        monkeypatch.setattr("core.wishlist_service.get_wishlist_service", lambda *a, **k: wishes)

    def _wish(self, spotify_track_data, **_kw):
        self.wished.append(spotify_track_data["name"])
        return {"applied": True, "created": True}

    def add(self, title, artist, album="Album", *, filed_under=None, scanned=True, on_server=True,
            isrc=None, duration=200000, track_artist=None):
        """one song: on disk, in the library, and on the server unless told"""
        filed_under = filed_under or artist
        n = len(self.files)
        path = self.folder / f"Artist {n}" / f"Album {n}" / f"{n:02d} - song.flac"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x" * 100)
        there = f"/media/Artist {n}/Album {n}/{path.name}"
        server_id = JellyfinServer.id_of("Audio", there)
        self.files[there] = (title, artist, album, 100, "2024-02-01T10:00:00Z")
        if on_server:
            self.server.scan(self.files, SAVED)
        with closing(self.db._get_connection()) as conn:
            owner = seed_artist(conn, server_id=f"a-{filed_under}", name=filed_under, server_source="jellyfin")
            singer = seed_artist(conn, server_id=f"a-{artist}", name=artist, server_source="jellyfin")
            row = seed_track(
                conn, server_id=server_id, title=title, artist_id=singer, server_source="jellyfin",
                album_id=seed_album(conn, server_id=f"al-{album}", title=album, artist_id=owner,
                                    server_source="jellyfin"),
                file_path=str(path), duration=duration, track_number=1, track_artist=track_artist)
            conn.execute("UPDATE lib2_tracks SET isrc=? WHERE id=?", (isrc, row))
            if scanned:
                upsert_mapping(conn.cursor(), "track", row, "jellyfin", server_id, server_path=there)
            else:
                conn.execute("UPDATE lib2_tracks SET server_source=NULL, server_id=NULL WHERE id=?", (row,))
            conn.commit()
        return SimpleNamespace(row=row, server_id=server_id)

    def sync(self, *songs):
        from services.sync_service import PlaylistSyncService
        service = PlaylistSyncService.__new__(PlaylistSyncService)
        service.syncing_playlists = set()
        service.progress_callbacks = {}
        service.clear_progress_callback = Mock()
        service._cancelled = False
        service._get_active_media_client = lambda *a, **k: (self.client, "jellyfin")
        return asyncio.run(service.sync_playlist(
            SimpleNamespace(id="pl", name="Mix", tracks=list(songs)), profile_id=1))

    @property
    def playlist(self):
        return self.server.tracks("Mix")


def wanted(title, artist, album="", *, isrc=None, duration=200000, sid="sp1"):
    return SimpleNamespace(id=sid, name=title, artists=[artist], album=album, duration_ms=duration, isrc=isrc)


@pytest.fixture()
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


# ── filed under somebody else ───────────────────────────────────────────────

def test_a_soundtrack_song_is_found_by_who_sings_it(home):
    song = home.add("Go Easy", "Dua Lipa", "Grand Theft Auto VI: The Album", filed_under="Grand Theft Auto VI")

    result = home.sync(wanted("Go Easy", "Dua Lipa"))

    assert home.playlist == [song.server_id]
    detail, = result.match_details
    assert (detail["status"], detail["server_placement"]) == ("found", "on_playlist")
    assert detail["matched_track"]["artist_name"] == "Dua Lipa"
    assert home.wished == [] and result.failed_tracks == 0


def test_the_matcher_itself_reads_the_songs_credits(home):
    home.add("Go Easy", "Dua Lipa", "Grand Theft Auto VI: The Album", filed_under="Grand Theft Auto VI")
    track, confidence = home.db.check_track_exists("Go Easy", "Dua Lipa", 0.7, server_source="jellyfin")
    assert confidence >= 0.95 and track.track_artist == "Dua Lipa"
    assert home.db.check_track_exists("Go Easy", "Doja Cat", 0.7, server_source="jellyfin")[0] is None


def test_an_albums_song_list_names_who_sings_each(home):
    """the matcher's other way in: the songs of the albums it has narrowed down to"""
    song = home.add("Go Easy", "Dua Lipa", "Grand Theft Auto VI: The Album", filed_under="Grand Theft Auto VI")
    row, = home.db.get_candidate_tracks_for_albums([home.db.get_track_by_id(song.row).album_id])
    assert (row.track_artist, row.artist_name) == ("Dua Lipa", "Grand Theft Auto VI")


def test_the_remembered_match_of_such_a_song_holds(home):
    song = home.add("Go Easy", "Dua Lipa", "Grand Theft Auto VI: The Album", filed_under="Grand Theft Auto VI")
    home.sync(wanted("Go Easy", "Dua Lipa"))
    row = home.db.get_track_by_server_id(song.server_id, "jellyfin")
    assert (row.artist_name, row.album_artist) == ("Dua Lipa", "Grand Theft Auto VI")
    home.sync(wanted("Go Easy", "Dua Lipa"))
    assert home.playlist == [song.server_id]
    assert home.db.read_sync_match_cache("sp1", "jellyfin")["server_track_id"] == song.server_id


def test_an_album_artist_with_a_guest_keeps_the_name(home):
    song = home.add("Levitating", "Dua Lipa", "Future Nostalgia")
    with closing(home.db._get_connection()) as conn:
        guest = seed_artist(conn, server_id="a-DaBaby", name="DaBaby", server_source="jellyfin")
        conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?,'featured',1)",
                     (song.row, guest))
        conn.commit()
    track, = home.db.search_tracks(title="Levitating", artist="Dua Lipa", server_source="jellyfin")
    assert track.track_artist is None
    assert home.db.get_track_by_id(song.row).artist_name == "Dua Lipa"


def test_a_name_on_the_song_wins_over_its_credits(home):
    song = home.add("Go Easy", "Dua Lipa", "GTA", filed_under="Various Artists", track_artist="Dua Lipa & Friends")
    assert home.db.get_track_by_id(song.row).artist_name == "Dua Lipa & Friends"
    assert home.db.get_candidate_tracks_for_albums(
        [home.db.get_track_by_id(song.row).album_id])[0].track_artist == "Dua Lipa & Friends"


# ── downloaded, and new to the server ───────────────────────────────────────

def test_a_song_the_library_update_has_not_read_yet_is_placed(home):
    song = home.add("GIVE IT ALL", "BigXthaPlug", scanned=False)

    result = home.sync(wanted("GIVE IT ALL", "BigXthaPlug"))

    assert home.playlist == [song.server_id]
    assert home.wished == [] and result.unplaced_tracks == 0


def test_a_song_the_server_does_not_have_is_reported(home):
    home.add("GIVE IT ALL", "BigXthaPlug", scanned=False, on_server=False)

    result = home.sync(wanted("GIVE IT ALL", "BigXthaPlug"))

    assert home.playlist == []
    assert result.match_details[0]["server_placement"] == "not_on_server"
    # the next scheduled run may not skip the playlist as unchanged
    assert result.unplaced_tracks == 1
    assert home.wished == []


def test_a_playlist_is_not_emptied_when_the_server_has_none_of_it(home):
    there = home.add("Old Song", "Band")
    home.sync(wanted("Old Song", "Band"))
    home.add("Give It All", "BigXthaPlug", "Another", scanned=False, on_server=False)
    result = home.sync(wanted("Give It All", "BigXthaPlug", sid="sp2"))
    assert home.playlist == [there.server_id]
    assert result.match_details[0]["server_placement"] == "not_on_server" and home.wished == []


# ── the same recording under other names ────────────────────────────────────

SAME_RECORDING = [
    # what the library calls it, what the playlist calls it
    (("Symphony No. 5 in C Minor, Op. 67: I. Allegro con brio", "Berliner Philharmoniker"),
     ("Beethoven: Symphony No. 5 - 1. Allegro con brio", "Ludwig van Beethoven")),
    (("Vaka", "Sigur Rós"), ("Untitled #1 - Vaka", "Sigur Rós")),
    (("ワールドイズマイン", "supercell"), ("ワールドイズマイン", "初音ミク")),
    (("戦場のメリークリスマス", "坂本龍一"), ("Merry Christmas Mr. Lawrence", "Ryuichi Sakamoto")),
    (("Welcome Home (Sanitarium)", "Metallica"), ("Sanitarium", "Metallica")),
    (("Time", "Hans Zimmer"), ("Inception: Time", "Hans Zimmer")),
]


@pytest.mark.parametrize("mine,theirs", SAME_RECORDING, ids=[t[0] for _m, t in SAME_RECORDING])
def test_the_same_recording_goes_on_under_another_name(home, mine, theirs):
    song = home.add(*mine, isrc="USAT22606567")

    result = home.sync(wanted(*theirs, isrc="usat22606567", duration=201000))

    assert home.playlist == [song.server_id]
    assert result.match_details[0]["server_placement"] == "on_playlist"
    assert home.wished == []


def test_a_wrong_isrc_puts_no_stranger_on_the_playlist(home):
    home.add("Mambo No. 5", "Lou Bega", isrc="USAT22606567")
    home.sync(wanted("Hurt", "Johnny Cash", isrc="USAT22606567"))
    assert home.playlist == []


def test_another_movement_is_not_the_same_title(home):
    home.add("Symphony No. 5: II. Andante", "Berliner Philharmoniker", isrc="USAT22606567")
    home.sync(wanted("Beethoven: Symphony No. 5 - 1. Allegro con brio", "Ludwig van Beethoven", isrc="USAT22606567"))
    assert home.playlist == []


def test_another_script_needs_the_length_to_agree(home):
    home.add("戦場のメリークリスマス", "坂本龍一", isrc="USAT22606567", duration=None)
    home.sync(wanted("Merry Christmas Mr. Lawrence", "Ryuichi Sakamoto", isrc="USAT22606567"))
    assert home.playlist == []


def test_the_same_isrc_with_another_length_is_wished_for(home):
    home.add("Time", "Hans Zimmer", isrc="USAT22606567", duration=275000)
    home.sync(wanted("Inception: Time", "Hans Zimmer", isrc="USAT22606567", duration=120000))
    assert home.playlist == [] and home.wished == ["Inception: Time"]


# ── what must not change ────────────────────────────────────────────────────

def test_a_song_you_do_not_own_is_wished_for(home):
    home.add("Go Easy", "Dua Lipa")
    result = home.sync(wanted("Hurt", "Johnny Cash"))
    assert home.playlist == [] and home.wished == ["Hurt"]
    assert result.failed_tracks == 1


@pytest.mark.parametrize("theirs", ["Inception: Time", "Time"])
def test_a_pairing_you_unmatched_stays_off_and_the_right_song_is_wanted(home, theirs):
    """"not this one" puts the song back to missing. the ownership checks
    answered with the refused song again, and nothing was ever downloaded"""
    song = home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    assert reject_match(home.db, 1, "jellyfin", "sp1", song.server_id)
    home.sync(wanted(theirs, "Hans Zimmer", isrc="USAT22606567"))
    assert home.playlist == [] and home.wished == [theirs]


def test_the_library_is_asked_once_for_each_missing_song(home, monkeypatch):
    import core.wishlist.library_match as library_match
    asked = []
    real = library_match.find_owned_match
    monkeypatch.setattr(library_match, "find_owned_match",
                        lambda db, name, *a, **k: asked.append(name) or real(db, name, *a, **k))
    home.add("Go Easy", "Dua Lipa")
    home.sync(wanted("Go Easy", "Dua Lipa"), wanted("Hurt", "Johnny Cash", sid="sp2"),
              wanted("One", "U2", sid="sp3"))
    assert asked == ["Hurt", "One"] and home.wished == ["Hurt", "One"]


def test_a_library_that_cannot_answer_leaves_the_sync_as_it_was(home, monkeypatch):
    from services.sync_service import PlaylistSyncService
    song = home.add("Go Easy", "Dua Lipa")
    real = PlaylistSyncService._library_answer
    calls = []

    def broken_once(self, *a):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        return real(self, *a)

    monkeypatch.setattr(PlaylistSyncService, "_library_answer", broken_once)
    home.sync(wanted("Go Easy", "Dua Lipa"), wanted("Hurt", "Johnny Cash", sid="sp2"))
    assert home.playlist == [song.server_id] and home.wished == ["Hurt"]


# ── plex ────────────────────────────────────────────────────────────────────

def _plex_item(key, path):
    return SimpleNamespace(ratingKey=key, title="Time", media=[SimpleNamespace(parts=[SimpleNamespace(file=path)])])


def _plex(items, found=()):
    def fetch(key):
        if key not in items:
            raise LookupError(key)
        return items[key]
    return SimpleNamespace(
        server=SimpleNamespace(fetchItem=fetch),
        search_tracks=lambda *a, **k: [SimpleNamespace(_original_plex_track=i) for i in found])


def _owned(**kw):
    return SimpleNamespace(**{"id": 77, "server_id_known": True, "library_id": 5, "title": "Time",
                              "artist_name": "Hans Zimmer", "album_title": "Inception",
                              "file_path": "H:\\Music\\12 - Time.flac", **kw})


def test_plex_gets_its_own_item():
    from services.sync_service import PlaylistSyncService
    item = _plex_item(77, "/mnt/12 - Time.flac")
    assert PlaylistSyncService._server_item(_owned(), _plex({77: item}), "plex") is item


def test_plex_finds_the_file_again_under_a_new_id():
    from services.sync_service import PlaylistSyncService
    moved = _plex_item(90, "/mnt/12 - Time.flac")
    assert PlaylistSyncService._server_item(_owned(), _plex({}, [moved]), "plex") is moved


def test_a_namesake_on_plex_is_not_the_song():
    from services.sync_service import PlaylistSyncService
    other = _plex_item(90, "/mnt/03 - Time (Live).flac")
    item = PlaylistSyncService._server_item(
        _owned(id=5, server_id_known=False), _plex({}, [other]), "plex")
    assert item.ratingKey is None and item.library_row_id == 5


# ── no second copy of it ────────────────────────────────────────────────────

def _wish(name, artist="Hans Zimmer", **more):
    return {"id": "sp1", "spotify_track_id": "sp1", "name": name, "artists": [{"name": artist}],
            "album": {"name": "Playlist"}, "duration_ms": 200000,
            "external_ids": {"isrc": "USAT22606567"}, **more}


def _in_library(home, track, **kw):
    from core.downloads.master import match_track_in_library
    return match_track_in_library(home.db, track, **{
        "album_tracks_map": {}, "album_context": None, "expected_year": None, "album_only": False, **kw})


def _sweep(home, track):
    """the wishlist asking about one of its songs, before it downloads it"""
    import logging

    from core.library import manual_library_match
    from core.wishlist.processing import _check_one_owned
    done = []
    service = SimpleNamespace(mark_track_download_result=lambda i, **k: done.append(i) or True)
    outcome = _check_one_owned(service, home.db, manual_library_match, 1, track, "jellyfin",
                               logger=logging.getLogger("test"), log_prefix="[t]")
    return outcome, done


def test_download_missing_knows_the_recording_under_another_name(home):
    song = home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    found, _confidence, track = _in_library(home, _wish("Inception: Time"))
    assert found and track.id == song.row and track.file_path.endswith("song.flac")


@pytest.mark.parametrize("track", [
    _wish("Inception: Time", duration_ms=90000), _wish("Hurt", "Johnny Cash"),
    _wish("Inception: Time", external_ids={}), _wish("Inception: Time", external_ids={"isrc": "GBAAA0000001"}),
], ids=["another length", "a wrong isrc", "no isrc", "another recording"])
def test_download_missing_still_gets_what_you_do_not_have(home, track):
    home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    assert _in_library(home, track)[0] is False
    assert _sweep(home, track) == ("kept", [])


def test_an_album_you_want_whole_still_gets_its_own_copy(home):
    home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    assert _in_library(home, _wish("Inception: Time"), album_only=True)[0] is False
    album = _wish("Inception: Time", source_type="album", album={"name": "Inception"})
    assert _sweep(home, album) == ("kept", [])


def test_the_wishlist_drops_a_recording_you_have(home):
    home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    assert _sweep(home, _wish("Inception: Time")) == ("removed", ["sp1"])


@pytest.mark.parametrize("name", ["Inception: Time", "Time"])
def test_the_wishlist_keeps_a_song_whose_match_you_refused(home, name):
    song = home.add("Time", "Hans Zimmer", isrc="USAT22606567")
    assert reject_match(home.db, 1, "jellyfin", "sp1", song.server_id)
    assert _sweep(home, _wish(name)) == ("kept", [])
    # filed under the playlist's own id, the wish carries another service's
    assert _sweep(home, _wish(name, id="dz9", spotify_track_id="dz9", source_track_id="sp1")) == ("kept", [])
    assert _sweep(home, _wish(name, id="sp2", spotify_track_id="sp2"))[0] == "removed"
