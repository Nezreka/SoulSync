"""what a page asks the database, on a library and on one ten times as big.

a page that asks once per album, or reads the whole table for sixty rows, is
quick on the library it was written with and slow on a real one. every page
here is opened on both and has to ask as often and work about as hard on the
big one, with nobody outside asked. sqlite counts its own steps, so this says
the same on every machine: no stopwatch.
"""

from __future__ import annotations

import json
import socket
import threading

import pytest

SMALL, BIG = 80, 800          # artists; ten songs each

# (address, the most statements, how much harder the big library may be)
PAGES = {
    "artists": ("/api/library/v2/artists?page=1&limit=60", 30, 3),
    "albums": ("/api/library/v2/albums?page=1&limit=60", 12, 2),
    "recent albums": ("/api/library/v2/recent-albums?limit=30", 10, 2),
    "songs": ("/api/library/v2/songs?page=1&limit=60", 15, 3),
    "search": ("/api/library/v2/quick-search?q=album 00004", 20, 8),  # looks at every name
    "an artist": ("/api/library/v2/artists/7", 25, 2),
    "an artist's songs": ("/api/library/v2/artists/7/play-queue?limit=500", 12, 3),
    "an artist's top songs": ("/api/player/music/artist/7/top?limit=10", 8, 3),
    "an album": ("/api/library/v2/albums/7", 40, 2),
    "more like an album": ("/api/player/music/album/7/more?limit=12", 20, 4),
    "playlists": ("/api/player/playlists", 12, 3),
    "listening": ("/api/player/music/listening", 8, 3),
}


def _fill(db, artists: int) -> None:
    albums, songs, files, album_artists, song_artists = [], [], [], [], []
    for a in range(1, artists + 1):
        for al in (2 * a - 1, 2 * a):
            albums.append((al, a, f"Album {al:06d}", 1960 + al % 60, json.dumps([f"Genre{al % 12}"]),
                           f"2024-01-{1 + al % 28:02d} 00:00:00"))
            album_artists.append((al, a))
            for n in range(1, 6):
                t = 5 * (al - 1) + n
                songs.append((t, al, f"Track {t:07d}", n))
                song_artists.append((t, a))
                files.append((t, f"/music/{al}/{t}.flac"))
    with db._get_connection() as conn:
        conn.executemany("INSERT INTO lib2_artists (id, name, sort_name) VALUES (?, ?, ?)",
                         [(a, f"Artist {a:05d}", f"Artist {a:05d}") for a in range(1, artists + 1)])
        conn.executemany("INSERT INTO lib2_albums (id, primary_artist_id, title, year, genres, album_type, added_at) "
                         "VALUES (?, ?, ?, ?, ?, 'album', ?)", albums)
        conn.executemany("INSERT INTO lib2_album_artists (album_id, artist_id) VALUES (?, ?)", album_artists)
        conn.executemany("INSERT INTO lib2_tracks (id, album_id, title, track_number, duration) "
                         "VALUES (?, ?, ?, ?, 200000)", songs)
        conn.executemany("INSERT INTO lib2_track_artists (track_id, artist_id, role) VALUES (?, ?, 'primary')",
                         song_artists)
        conn.executemany("INSERT INTO lib2_track_files (track_id, path, size, bitrate, format, is_primary, file_state) "
                         "VALUES (?, ?, 1000, 900, 'flac', 1, 'active')", files)
        # what the server builds beside its start: the sorts' indexes, the song search
        from core.library2.queries import ensure_album_sort_indexes, ensure_song_sort_indexes
        ensure_song_sort_indexes(conn)
        ensure_album_sort_indexes(conn)
        conn.commit()
        conn.execute("ANALYZE")
    from core.library2.song_search import rebuild
    assert rebuild(db)


class Meter:
    """what this thread's connections did: the statements, and sqlite's steps
    in hundreds. the workers of the app have threads of their own"""

    def __init__(self, monkeypatch):
        from database.music_database import MusicDatabase
        self.asked, self.steps = [], 0
        me, real = threading.get_ident(), MusicDatabase._get_connection

        def connect(db, *a, **k):
            conn = real(db, *a, **k)
            if threading.get_ident() == me:
                conn.set_trace_callback(self.asked.append)
                conn.set_progress_handler(self._step, 100)
            return conn
        monkeypatch.setattr(MusicDatabase, "_get_connection", connect)

    def _step(self):
        self.steps += 1
        return 0

    def read(self, client, url):
        self.asked.clear()
        self.steps = 0
        answer = client.get(url)
        # "-- " is sqlite talking to itself, the search index looking up its own pages
        return answer, [q for q in self.asked if not q.startswith("-- ")], self.steps


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    """{page: {size: (statements, steps)}} of a second visit: the first one
    fills caches, and may prepare things for good"""
    import web_server
    from database.music_database import get_database
    said: dict = {name: {} for name in PAGES}
    with pytest.MonkeyPatch.context() as mp:
        me, dial = threading.get_ident(), socket.socket.connect

        def nobody_outside(sock, where):
            if threading.get_ident() == me:
                raise AssertionError(f"a page asked somebody outside: {where}")
            return dial(sock, where)
        for size in (SMALL, BIG):
            mp.setenv("DATABASE_PATH", str(tmp_path_factory.mktemp("lib") / f"{size}.db"))
            _fill(get_database(), size)
            with pytest.MonkeyPatch.context() as inner, web_server.app.test_client() as client:
                meter = Meter(inner)
                for name, (url, _most, _harder) in PAGES.items():
                    client.get(url)
                    inner.setattr(socket.socket, "connect", nobody_outside)
                    answer, asked, steps = meter.read(client, url)
                    inner.setattr(socket.socket, "connect", dial)
                    assert answer.status_code == 200, (name, answer.get_data(as_text=True)[:200])
                    said[name][size] = (asked, steps, len(answer.data))
    return said


@pytest.mark.parametrize("name", PAGES)
def test_a_bigger_library_asks_no_more_often(measured, name):
    small, big = measured[name][SMALL][0], measured[name][BIG][0]
    assert len(big) <= len(small) + 2, "\n".join(big)[-3000:]


@pytest.mark.parametrize("name", PAGES)
def test_a_page_stays_within_its_statements(measured, name):
    asked = measured[name][BIG][0]
    assert len(asked) <= PAGES[name][1], "\n".join(asked)[-4000:]


@pytest.mark.parametrize("name", PAGES)
def test_a_bigger_library_is_about_as_much_work(measured, name):
    small, big = measured[name][SMALL][1], measured[name][BIG][1]
    assert big <= small * PAGES[name][2] + 60, f"{small} -> {big} hundred steps"
