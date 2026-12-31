"""plex can list one song of the library twice: a copy in another folder it
scans, or two files the library keeps as one song. a song has one link per
server, so every update left it on the copy it read last. the other one was
"new" on the next quick update, and its artist was read again, every hour.

the link keeps the ids it had before, and a second copy is no new song while
the linked one is still on the server"""

from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import pytest

from core.database_update_worker import DatabaseUpdateWorker
from core.imports import in_flight
from core.library2.media_mappings import MAX_OTHER_IDS, ensure_media_mapping_schema, upsert_mapping
from database.music_database import MusicDatabase
from tests import lib2_seed as seed

NOW = datetime(2026, 12, 1, 12)


class Server:
    """a media server and the library beside it. ``checked`` are the albums the
    last quick update looked at, in its order"""

    def __init__(self, tmp_path, kind="plex"):
        self.tmp, self.kind, self.db = tmp_path, kind, MusicDatabase(str(tmp_path / "m.db"))
        self.db.count_server_tracks_up_to = lambda *a: 100
        self.albums, self.asked, self.trash = [], [], set()
        self.checked, self.answers = [], True

    def path(self, folder, title):
        return str(self.tmp / folder / f"{title}.flac")

    def own(self, title, number=1, folders=("music",), album="Album", artist="Artist"):
        """a song of the library, with a file in each of these folders"""
        conn = self.db._get_connection()
        track = seed.track(conn, artist, album, title, path=self.path(folders[0], title),
                           track_number=number, disc_number=1, duration=200000)
        for folder in folders[1:]:
            conn.execute("INSERT INTO lib2_track_files (track_id, path) VALUES (?, ?)",
                         (track, self.path(folder, title)))
        conn.execute("UPDATE lib2_track_files SET size=? WHERE track_id=?", (1000 + number, track))
        conn.commit()
        conn.close()
        return track

    def song(self, key, title, number=1, folder="music", album="Album", artist="Artist", name=None):
        return NS(ratingKey=key, title=name or title, originalTitle=None, grandparentTitle=artist,
                  parentTitle=album, trackNumber=number, parentIndex=1, duration=200000,
                  artist=lambda: None, album=lambda: None,
                  media=[NS(bitrate=900, parts=[NS(file=self.path(folder, title), size=1000 + number)])])

    def add(self, key, *songs, artist="Artist", title="Album"):
        """an album on the server. every next one is older than the last"""
        album = NS(ratingKey=key, title=title, by=artist, songs=list(songs),
                   addedAt=NOW - timedelta(minutes=len(self.albums)))

        def tracks():
            self.checked.append(key)
            return list(album.songs)
        album.tracks = tracks
        album.artist = lambda: NS(
            ratingKey=f"id of {artist}", title=artist,
            albums=lambda: [a for a in self.albums if a.by == artist])
        self.albums.append(album)
        return album

    def update(self):
        """one quick update. the artists it read again"""
        worker = DatabaseUpdateWorker(media_client=self, server_type=self.kind, force_sequential=True)
        worker.database, worker._beat = self.db, lambda *a, **k: None
        self.checked, self.asked = [], []
        artists = worker._get_artists_for_incremental_update()
        checked = list(self.checked)
        worker._process_all_artists(artists)
        self.checked = checked
        return [artist.title for artist in artists]

    def link(self, track):
        """the id the library knows this song by"""
        conn = self.db._get_connection()
        try:
            row = conn.execute("SELECT server_id FROM lib2_media_server_mappings "
                               "WHERE entity_type='track' AND entity_id=?", (track,)).fetchone()
            return row[0] if row else None
        finally:
            conn.close()

    def ensure_connection(self):
        return True

    is_fully_configured = ensure_connection

    def get_recently_added_albums(self, maxresults=400, libtype="album"):
        return list(self.albums)

    def get_recently_updated_albums(self, limit=400):
        return []

    def _known_ids(self, ids):
        self.asked.append(sorted(ids))
        there = {song.ratingKey for album in self.albums for song in album.songs} - self.trash
        return {i for i in ids if i in there} if self.answers else None


def twice(tmp_path, kind="plex"):
    """an album of two songs the server lists twice, the second time from its
    recycle bin"""
    server = Server(tmp_path, kind)
    server.tracks = [server.own("One", 1), server.own("Two", 2)]
    server.first = server.add("album a", server.song("a1", "One", 1), server.song("a2", "Two", 2))
    server.second = server.add("album b", server.song("b1", "One", 1, "bin"), server.song("b2", "Two", 2, "bin"))
    return server


def test_an_album_the_server_lists_twice_is_read_once(tmp_path):
    server = twice(tmp_path)
    assert [server.update() for _ in range(3)] == [["Artist"], [], []]


def test_two_files_the_library_keeps_as_one_song_are_read_once(tmp_path):
    server = Server(tmp_path)
    server.own("Duet", 17, folders=("music", "more"))
    server.add("album a", server.song("a7", "Duet", 7), server.song("a17", "Duet", 17, "more"))
    assert [server.update() for _ in range(3)] == [["Artist"], [], []]


def test_copies_under_two_artists_are_read_once(tmp_path):
    server = Server(tmp_path)
    server.own("One")
    server.add("album a", server.song("a1", "One"))
    server.add("album b", server.song("b1", "One", folder="bin", artist="Someone Else"), artist="Someone Else")
    assert [server.update() for _ in range(3)] == [["Artist", "Someone Else"], [], []]


def test_a_new_song_on_such_an_album_is_read_at_once(tmp_path):
    server = twice(tmp_path)
    server.update(), server.update()
    three = server.own("Three", 3)
    server.first.songs.append(server.song("a3", "Three", 3))
    assert server.update() == ["Artist"]
    assert server.link(three) == "a3"
    assert server.update() == []


def test_a_song_still_being_imported_is_tried_every_time(tmp_path):
    """the update leaves its file to the import, and the one after that links it"""
    server = twice(tmp_path)
    server.first.songs.append(server.song("a4", "Four", 4))
    path = server.path("music", "Four")
    in_flight.hold(path)
    try:
        assert [server.update() for _ in range(3)] == [["Artist"]] * 3
        four = server.own("Four", 4)
    finally:
        in_flight.release(path)
    assert server.update() == ["Artist"]
    assert server.link(four) == "a4"
    assert server.update() == []


def test_the_other_copy_takes_over_when_the_linked_one_is_gone(tmp_path):
    server = twice(tmp_path)
    server.update()
    assert [server.link(t) for t in server.tracks] == ["b1", "b2"]
    server.albums.remove(server.second)
    assert server.update() == ["Artist"]
    assert [server.link(t) for t in server.tracks] == ["a1", "a2"]
    assert server.update() == []


def test_a_linked_copy_in_the_trash_is_gone(tmp_path):
    """plex goes on listing it until the trash is emptied"""
    server = twice(tmp_path)
    server.update()
    for song in server.second.songs:
        song.deletedAt = "1790000000"
        server.trash.add(song.ratingKey)
    assert server.update() == ["Artist"]
    assert [server.link(t) for t in server.tracks] == ["a1", "a2"]
    assert server.update() == []


def test_without_an_answer_the_album_is_new(tmp_path):
    server = twice(tmp_path)
    server.answers = False
    assert [server.update() for _ in range(3)] == [["Artist"]] * 3
    server.answers = True
    assert server.update() == []


def test_a_server_that_cant_be_asked_is_read_as_before(tmp_path):
    server = twice(tmp_path, "music_assistant")
    server._known_ids = None
    assert [server.update() for _ in range(3)] == [["Artist"]] * 3


def test_another_name_on_such_an_album_still_counts(tmp_path):
    server = twice(tmp_path)
    server.own("Three", 3)
    server.first.songs.append(server.song("a3", "Three", 3))
    server.update()
    assert server.update() == []
    server.first.songs[-1].title = "Three (Remastered)"
    assert server.update() == ["Artist"]
    assert server.update() == []


def test_one_question_for_each_such_album(tmp_path):
    server = twice(tmp_path)
    server.update(), server.update()
    assert server.asked == [["b1", "b2"]]


def test_the_scan_looks_as_far_as_it_did(tmp_path):
    """an album with a song that looked new was no step towards the stop at 25
    albums with nothing new, and a second copy still isn't one"""
    server = Server(tmp_path)
    for n in range(60):
        names = {"album": f"Album {n}", "artist": f"Artist {n}"}
        server.own(f"Song {n}", **names)
        server.add(f"album {n}", server.song(f"a{n}", f"Song {n}", **names),
                   artist=f"Artist {n}", title=f"Album {n}")
        if n in (5, 20):
            server.add(f"copy {n}", server.song(f"b{n}", f"Song {n}", folder="bin", **names),
                       artist=f"Artist {n}", title=f"Album {n}")
    server.update()
    listed = [album.ratingKey for album in server.albums]
    stop = listed.index("album 20") + 1 + 25  # its copy, read last, has the link
    for _ in range(2):
        server.update()
        assert server.checked == listed[:stop]


def other_ids(conn):
    return [row[0] for row in conn.execute("SELECT other_ids FROM lib2_media_server_mappings ORDER BY id")]


def test_a_link_keeps_the_ids_it_had(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    conn = db._get_connection()
    seen = []
    for server_id in ("a", "a", "b", "a", "c"):
        upsert_mapping(conn.cursor(), "track", 1, "plex", server_id)
        seen += other_ids(conn)
    assert seen == [None, None, '["a"]', '["b"]', '["a", "b"]']
    conn.commit()
    conn.close()
    assert db.get_other_track_ids("plex") == {"a": "c", "b": "c"}
    assert db.get_other_track_ids("jellyfin") == {}


def test_a_link_keeps_only_the_last_ids(tmp_path):
    conn = MusicDatabase(str(tmp_path / "m.db"))._get_connection()
    for n in range(MAX_OTHER_IDS + 10):
        upsert_mapping(conn.cursor(), "track", 1, "navidrome", f"id{n}")
    kept = other_ids(conn)[0]
    assert kept.startswith(f'["id{MAX_OTHER_IDS + 8}", ') and kept.count("id") == MAX_OTHER_IDS
    conn.close()


def test_each_library_of_a_server_keeps_its_own(tmp_path):
    conn = MusicDatabase(str(tmp_path / "m.db"))._get_connection()
    for server_id, library in (("a", ""), ("x", "own:5"), ("b", "")):
        upsert_mapping(conn.cursor(), "track", 1, "jellyfin", server_id, library)
    assert other_ids(conn) == ['["a"]', None]
    conn.close()


@pytest.mark.parametrize("kind", ["artist", "album"])
def test_only_songs_keep_them(tmp_path, kind):
    conn = MusicDatabase(str(tmp_path / "m.db"))._get_connection()
    for server_id in ("a", "b"):
        upsert_mapping(conn.cursor(), kind, 1, "plex", server_id)
    assert other_ids(conn) == [None]
    conn.close()


def test_a_library_from_before_gets_the_column(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    conn = db._get_connection()
    upsert_mapping(conn.cursor(), "track", 1, "plex", "a")
    conn.execute("DROP INDEX idx_lib2_media_mappings_other_ids")
    conn.execute("ALTER TABLE lib2_media_server_mappings DROP COLUMN other_ids")
    ensure_media_mapping_schema(conn.cursor())
    upsert_mapping(conn.cursor(), "track", 1, "plex", "b")
    conn.commit()
    plan = " ".join(str(row[3]) for row in conn.execute(
        "EXPLAIN QUERY PLAN SELECT server_id, other_ids FROM lib2_media_server_mappings "
        "WHERE server_source='plex' AND other_ids IS NOT NULL"))
    conn.close()
    assert "idx_lib2_media_mappings_other_ids" in plan
    assert db.get_other_track_ids("plex") == {"a": "b"}
