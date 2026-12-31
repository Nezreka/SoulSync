"""an album the scan takes in from a server on another machine has its year at
once (#3099). SoulSync can't open those files, so there are no tags to read one
from: only the server knows it, and it was asked before the album was there."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from core.database_update_worker import DatabaseUpdateWorker
from core.library2 import field_history, locks
from core.library2.media_server_sync import upsert_album
from core.library2.schema import ensure_library_v2_schema
from core.navidrome_client import NavidromeClient
from database.music_database import MusicDatabase
from tests.lib2_seed import row_conn

ALBUMS = {"al-old": ("Showbiz", 1999), "al-new": ("Will of the People", 2022), "al-none": ("Demos", None)}


def _navidrome():
    client = NavidromeClient()
    client.base_url, client.username, client.password = "http://navidrome", "u", "p"
    client._connection_attempted = True
    client.ensure_connection = lambda: True

    def album(key):
        name, year = ALBUMS[key]
        said = {"id": key, "name": name, "artist": "Muse", "artistId": "ar"}
        return {**said, "year": year} if year else said

    def answer(endpoint, params=None, **_kw):
        client.last_api_error = None
        if endpoint == "getScanStatus":
            return {"scanStatus": {"scanning": False}}
        if endpoint == "getArtists":
            return {"artists": {"index": [{"artist": [{"id": "ar", "name": "Muse", "albumCount": len(ALBUMS)}]}]}}
        if endpoint == "getArtist":
            return {"artist": {"id": "ar", "name": "Muse", "album": [album(key) for key in ALBUMS]}}
        if endpoint == "getAlbum":
            key = params["id"]
            # a song of a best of says its own year, the album's is another one
            return {"album": {**album(key), "song": [
                {"id": f"{key}-{n}", "title": f"{ALBUMS[key][0]} {n}", "track": n, "duration": 200, "year": 1980,
                 "path": f"/nowhere/on/this/machine/Muse/{ALBUMS[key][0]}/0{n}.flac", "suffix": "flac",
                 "album": ALBUMS[key][0], "albumId": key, "artist": "Muse", "artistId": "ar"} for n in (1, 2)]}}
        raise AssertionError(f"unexpected endpoint {endpoint}")

    client._make_request = answer
    return client


@pytest.fixture()
def library(tmp_path, monkeypatch):
    path = str(tmp_path / "music.db")
    db = MusicDatabase(path)
    monkeypatch.setattr("core.database_update_worker.get_database", lambda path=None: db)
    monkeypatch.setattr("database.music_database.get_database", lambda *_a, **_k: db)
    monkeypatch.setattr("core.library2.unmapped_trigger.schedule_unmapped_artist_reconcile", lambda *_a, **_k: False)

    def scan():
        DatabaseUpdateWorker(media_client=_navidrome(), database_path=path, server_type="navidrome",
                             force_sequential=True).run_deep_scan()

    def years():
        with db._get_connection() as conn:
            return {row[0]: row[1] for row in conn.execute("SELECT title, year FROM lib2_albums")}

    return SimpleNamespace(db=db, scan=scan, years=years)


def test_a_new_artists_albums_have_their_years_after_the_first_scan(library):
    library.scan()
    assert library.years() == {"Showbiz": 1999, "Will of the People": 2022, "Demos": None}


def test_jellyfins_new_songs_bring_the_albums_year_too(library):
    """its update takes the new songs straight, without walking the artists"""
    artist = SimpleNamespace(ratingKey="ar", title="Muse")
    album = SimpleNamespace(ratingKey="al", title="Showbiz", year=1999)
    song = SimpleNamespace(ratingKey="t1", title="Sunburn", trackNumber=1, duration=200, artist="Muse",
                           path="/nowhere/on/this/machine/Muse/Showbiz/01.flac", _album_id="al", _artist_ids=["ar"],
                           _data={"Album": "Showbiz", "AlbumArtist": "Muse"}, album=lambda: album)
    worker = DatabaseUpdateWorker(media_client=SimpleNamespace(), server_type="jellyfin", force_sequential=True)
    worker.database = library.db
    worker._jellyfin_new_tracks = [song]
    worker._process_jellyfin_new_tracks_directly([artist])
    assert library.years() == {"Showbiz": 1999}
    assert worker.processed_albums == 1


def test_the_next_scan_heals_an_album_that_came_in_without_one(library):
    library.scan()
    with library.db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET year=NULL WHERE title='Showbiz'")
        conn.execute("UPDATE lib2_albums SET year=2023 WHERE title='Will of the People'")
        conn.commit()
    library.scan()
    # the empty one is filled, the one that has a year keeps it
    assert library.years() == {"Showbiz": 1999, "Will of the People": 2023, "Demos": None}


def test_a_song_is_taken_in_once_even_when_it_is_not_found_afterwards(library, monkeypatch):
    """it asked for itself again until python gave up"""
    from core.library2 import media_server_sync
    tries = []
    monkeypatch.setattr(media_server_sync, "adopt_scanned_file", lambda *_a, **_k: tries.append(1) or True)
    library.scan()
    assert len(tries) == 2 * len(ALBUMS) and library.years() == {}


@pytest.fixture()
def cur():
    conn = row_conn(":memory:")
    ensure_library_v2_schema(conn)
    yield conn.cursor()
    conn.close()


def _album(cur, year=None):
    artist = cur.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Muse','muse')").lastrowid
    album = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title,year) VALUES(?,'Showbiz',?)",
                        (artist, year)).lastrowid
    track = cur.execute("INSERT INTO lib2_tracks(album_id,title) VALUES(?,'Sunburn')", (album,)).lastrowid
    cur.execute("INSERT INTO lib2_track_files(track_id,path,file_state) VALUES(?,'/m/1.flac','active')", (track,))

    def scan(year):
        assert upsert_album(cur, server_source="navidrome", server_id="al", artist_id=artist,
                            title="Showbiz", year=year) == album
        return cur.execute("SELECT year FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]

    return album, scan


@pytest.mark.parametrize("nothing", [None, 0, "", "unknown", -1])
def test_a_server_without_a_year_leaves_the_album_as_it_is(cur, nothing):
    assert _album(cur)[1](nothing) is None


def test_a_year_somebody_took_back_does_not_return_with_every_scan(cur):
    album, scan = _album(cur)
    assert scan(1999) == 1999
    cur.connection.commit()
    change = cur.execute("SELECT id FROM lib2_field_history WHERE entity_type='album' AND entity_id=?"
                         " AND field='year'", (album,)).fetchone()[0]
    field_history.revert(cur.connection, change_ids=[change])
    assert scan(1999) is None
    assert scan(1998) == 1998  # another one is news


def test_a_lock_is_only_asked_when_there_is_a_year_to_write(cur, monkeypatch):
    """every ask of a locked album is shown on its page as something the lock
    kept away. a scan with nothing to write is not that"""
    asked = []
    monkeypatch.setattr(locks, "blocks", lambda *a, **_k: asked.append(a) or True)
    _album_id, scan = _album(cur, year=1999)
    assert scan(2003) == 1999 and asked == []
    cur.execute("UPDATE lib2_albums SET year=NULL")
    assert scan(None) is None and asked == []
    assert scan(2003) is None and len(asked) == 1
