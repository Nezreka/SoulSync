"""the hourly scan asks the server for its names and the library keeps its own.
a song the two spell differently counted as changed every hour, and its artist
was read again each time. what counts is what the server said last time.

those changes also kept the scan from ever stopping at 25 albums with nothing
new, which is how it got as far as an old album with a new song. that is
left as it was"""

from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from core.database_update_worker import DatabaseUpdateWorker
from core.jellyfin_client import JellyfinTrack
from core.navidrome_client import NavidromeTrack
from database.music_database import MusicDatabase
from tests import lib2_seed as seed

OLD = "2000-01-01 00:00:00"
NOW = datetime(2026, 12, 1, 12)


def plex(path, title="Song", original=None, album="Album", artist="Album Artist", number=1, key="77"):
    def fetch():
        raise AssertionError("asked Plex for a name the song already carries")
    return NS(ratingKey=key, title=title, originalTitle=original, grandparentTitle=artist, parentTitle=album,
              trackNumber=number, parentIndex=1, duration=200000, artist=fetch, album=fetch,
              media=[NS(bitrate=900, parts=[NS(file=path, size=1234)])])


def jellyfin(path, title="Song", album="Album", artists=("Album Artist",)):
    return JellyfinTrack({
        "Id": "77", "Name": title, "Album": album, "AlbumArtist": "Album Artist", "AlbumId": "2",
        "AlbumArtists": [{"Id": "1", "Name": "Album Artist"}], "Artists": list(artists),
        "ArtistItems": [{"Id": str(i + 1), "Name": a} for i, a in enumerate(artists)],
        "RunTimeTicks": 2_000_000_000, "IndexNumber": 1, "ParentIndexNumber": 1, "Path": path}, client=None)


def navidrome(path, title="Song", album="Album", artist="Album Artist"):
    return NavidromeTrack({
        "id": "77", "title": title, "album": album, "artist": artist, "albumArtist": "Album Artist",
        "albumId": "2", "artistId": "1", "duration": 200, "track": 1, "discNumber": 1, "path": path}, client=None)


class Library:
    def __init__(self, tmp_path, server="plex"):
        self.db, self.server = MusicDatabase(str(tmp_path / "m.db")), server
        self.path = str(tmp_path / "song.flac")
        conn = self.db._get_connection()
        self.track = seed.track(conn, "Album Artist", "Album", "Song", path=self.path, track_number=1,
                                disc_number=1, duration=200000, server_source=server, server_id="77")
        conn.commit()
        conn.close()
        self.worker = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
        self.worker.database, self.worker.server_type = self.db, server
        self.worker._beat = lambda *a, **k: None

    def changed(self, song):
        return self.worker._check_for_metadata_changes([song])

    def scan(self, song):
        assert self.db.insert_or_update_media_track(song, "2", "1", self.server)

    def sql(self, text, *params):
        conn = self.db._get_connection()
        try:
            rows = [tuple(r) for r in conn.execute(text, params).fetchall()]
            conn.commit()
            return rows
        finally:
            conn.close()

    def stamps(self):
        return self.sql("SELECT t.updated_at, f.updated_at FROM lib2_tracks t "
                        "JOIN lib2_track_files f ON f.track_id=t.id WHERE t.id=?", self.track)[0]

    def age(self):
        self.sql("UPDATE lib2_tracks SET updated_at=?", OLD)
        self.sql("UPDATE lib2_track_files SET updated_at=?", OLD)


@pytest.mark.parametrize("names", [
    {"title": "Song (Remastered)"}, {"album": "Album (Deluxe)"}, {"artist": "The Album Artist"}])
def test_another_spelling_counts_once(tmp_path, names):
    library = Library(tmp_path)
    song = plex(library.path, **names)
    assert library.changed(song)
    library.scan(song)
    assert not library.changed(song)
    title, album = library.sql("SELECT t.title, al.title FROM lib2_tracks t JOIN lib2_albums al ON al.id=t.album_id")[0]
    assert (title, album) == ("Song", "Album")  # the library keeps its own names


def test_a_later_edit_on_the_server_counts_once(tmp_path):
    library = Library(tmp_path)
    library.scan(plex(library.path, title="Song (Remastered)"))
    edited = plex(library.path, title="Song (2011 Remaster)")
    assert library.changed(edited)
    library.scan(edited)
    assert not library.changed(edited)
    # back to the library's own name is an edit too
    assert library.changed(plex(library.path))


@pytest.mark.parametrize("server, song", [
    ("plex", lambda p: plex(p, original="Album Artist feat. Guest")),
    ("jellyfin", lambda p: jellyfin(p, artists=("Album Artist", "Guest"))),
    ("navidrome", lambda p: navidrome(p, artist="Album Artist feat. Guest")),
])
def test_a_songs_own_credit_is_no_change(tmp_path, server, song):
    """the credit is stored beside the album's artist, which is what the server
    was compared with: a "feat." song or a compilation never matched"""
    library = Library(tmp_path, server)
    library.scan(song(library.path))
    assert library.sql("SELECT track_artist FROM lib2_tracks WHERE id=?", library.track)[0][0]
    assert not library.changed(song(library.path))
    # a library from before the server's names were kept
    library.sql("UPDATE lib2_media_server_mappings SET server_names=NULL")
    assert not library.changed(song(library.path))


@pytest.mark.parametrize("server, song", [("plex", plex), ("jellyfin", jellyfin), ("navidrome", navidrome)])
def test_an_unchanged_song_is_not_written_again(tmp_path, server, song):
    library = Library(tmp_path, server)
    library.scan(song(library.path))
    library.age()
    library.scan(song(library.path))
    assert library.stamps() == (OLD, OLD)


def test_a_changed_song_is_written(tmp_path):
    library = Library(tmp_path)
    library.scan(plex(library.path))
    library.age()
    library.scan(plex(library.path, number=5, original="Someone Else"))
    assert library.sql("SELECT track_number, track_artist FROM lib2_tracks")[0] == (5, "Someone Else")
    assert library.stamps()[0] != OLD
    library.age()
    bigger = plex(library.path, number=5, original="Someone Else")
    bigger.media[0].parts[0].size = 4321
    library.scan(bigger)
    assert library.stamps()[0] == OLD and library.stamps()[1] != OLD


def test_a_library_from_before_gets_the_column(tmp_path):
    from core.library2.media_mappings import ensure_media_mapping_schema
    library = Library(tmp_path)
    library.scan(plex(library.path, title="Song (Remastered)"))
    library.sql("ALTER TABLE lib2_media_server_mappings DROP COLUMN server_names")
    conn = library.db._get_connection()
    ensure_media_mapping_schema(conn.cursor())
    conn.commit()
    conn.close()
    song = plex(library.path, title="Song (Remastered)")
    assert library.changed(song)
    library.scan(song)
    assert not library.changed(song)


def test_each_library_of_a_server_remembers_its_own_scan(tmp_path):
    from core.library_scope import library_scope
    library = Library(tmp_path)
    first, edited = plex(library.path, title="Song (Live)"), plex(library.path, title="Song (Live 1999)")
    library.scan(first)
    with library_scope(5):
        library.scan(edited)
        assert not library.changed(edited)
    assert library.changed(edited)
    library.scan(edited)
    assert not library.changed(edited)


def test_a_server_that_wont_name_the_artist_loses_no_song(tmp_path):
    library = Library(tmp_path)
    library.scan(plex(library.path))
    song = plex(library.path, artist=None, number=5)  # asking for the artist fails
    assert not library.changed(song)
    library.scan(song)
    assert library.sql("SELECT track_number FROM lib2_tracks") == [(5,)]
    assert not library.changed(plex(library.path))


class Shelf:
    """what plex lists for the quick update: a hundred albums in the order it
    got them, all in the library and read once before, and one from years ago
    that has just got a song. ``read`` is the albums whose songs were asked for"""

    def __init__(self, tmp_path, spelled=lambda n: "Song"):
        self.db, self.tmp, self.read = MusicDatabase(str(tmp_path / "m.db")), tmp_path, []
        self.added = [self.album(n, NOW - timedelta(minutes=n + 1), spelled(n)) for n in range(100)]
        self.updated = [self.album(500, NOW - timedelta(days=700), "Song", new_songs=1)]

    def album(self, n, added, title, new_songs=0):
        path = str(self.tmp / f"{n}.flac")
        conn = self.db._get_connection()
        seed.track(conn, f"Artist {n}", f"Album {n}", "Song", path=path, track_number=1, disc_number=1,
                   duration=200000, server_source="plex", server_id=f"song {n}")
        conn.commit()
        conn.close()
        names = {"album": f"Album {n}", "artist": f"Artist {n}"}
        known = plex(path, title=title, key=f"song {n}", **names)
        assert self.db.insert_or_update_media_track(known, "no album", "no artist", "plex")
        songs = [known] + [
            plex(str(self.tmp / f"{n} new {i}.flac"), title=f"New {i}", key=f"new {n} {i}", **names)
            for i in range(new_songs)]

        def tracks():
            self.read.append(n)
            return songs
        return NS(ratingKey=str(n), title=f"Album {n}", addedAt=added, tracks=tracks,
                  artist=lambda: NS(ratingKey=f"artist {n}", title=f"Artist {n}"))

    def queued(self):
        worker = DatabaseUpdateWorker.__new__(DatabaseUpdateWorker)
        worker.database, worker.server_type, worker.media_client = self.db, "plex", self
        worker.full_refresh = worker.should_stop = False
        worker._beat = lambda *a, **k: None
        return [artist.title for artist in worker._get_artists_for_incremental_update()]

    def ensure_connection(self):
        return True

    is_fully_configured = ensure_connection

    def get_recently_added_albums(self, maxresults=400, libtype="album"):
        return list(self.added)

    def get_recently_updated_albums(self, limit=400):
        return list(self.updated)


def test_the_scan_goes_as_far_as_it_did(tmp_path):
    """an album the two name differently never counted towards the stop at 25
    albums with nothing new. with enough of them the scan read every album,
    down to one from years ago with a new song: the song moves the album's
    updatedAt, never its addedAt. that stays, and only that album's artist is
    read again"""
    shelf = Shelf(tmp_path, spelled=lambda n: "Song" if n % 8 else "Song (Remastered)")
    assert shelf.queued() == ["Artist 500"]
    assert shelf.read == [*range(100), 500]


def test_with_all_names_equal_it_stops_where_it_did(tmp_path):
    shelf = Shelf(tmp_path)
    assert shelf.queued() == []
    assert shelf.read == [*range(25)]
