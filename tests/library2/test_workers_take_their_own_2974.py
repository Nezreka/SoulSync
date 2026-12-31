"""#2974: every worker that looks music up by its title takes the library's own
album and song, or none. A search for iamalex' "1998" answers with the one of
Binary Finary first. The records have the shapes each service sends."""

from __future__ import annotations

import importlib
import json
import shutil
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.amazon_client import Album as AmazonAlbum, Track as AmazonTrack
from core.enrichment.match_provenance import record_manual_match
from core.itunes_client import Album as ItunesAlbum, Track as ItunesTrack
from core.library2.provider_attempts import attempt_state
from core.spotify_client import Album as SpotifyAlbum, Track as SpotifyTrack
from database.music_database import MusicDatabase
from tests.lib2_seed import RowDb, album, track

ISRC, THEIRS = "QZES71700001", "NLB639900012"
#: id, artist, songs as (id, title, seconds, isrc)
STRANGER = ("1", "Binary Finary", (("11", "1998", 226, THEIRS), ("12", "1998 (Paul van Dyk Remix)", 503, None)))
OWN = ("2", "iamalex", (("21", "1998", 260, ISRC),))

SERVICES = {"tidal": "TidalWorker", "qobuz": "QobuzWorker", "deezer": "DeezerWorker",
            "spotify": "SpotifyWorker", "itunes": "iTunesWorker", "amazon": "AmazonWorker"}
CLASSES = {"spotify": (SpotifyAlbum, SpotifyTrack), "itunes": (ItunesAlbum, ItunesTrack),
           "amazon": (AmazonAlbum, AmazonTrack)}


class Source:
    """one service's client: what it has, and what it was asked for"""

    def __init__(self, service, *found, has=(STRANGER, OWN)):
        self.service, self.found, self.asked, self.down = service, found, [], False
        self.releases = {self.id(release[0]): release for release in has}
        self.songs = {self.id(song[0]): (release, song) for release in has for song in release[2]}
        for name in ("get_album", "get_album_raw"):
            setattr(self, name, lambda album_id, **_k: self._release(self.releases[str(album_id)]))
        for name in ("get_track", "get_track_raw", "get_track_details"):
            setattr(self, name, lambda track_id: self._song(*self.songs[str(track_id)]))

    def id(self, number):
        # a Spotify id is never all digits, an iTunes one always is
        return number.rjust(22, "s") if self.service == "spotify" else number

    # --- the search, each by its own name

    def _hits(self, kind):
        self.asked.append(kind)
        if self.service in CLASSES:
            return [self._object(kind, release) for release in self.found]
        return [self._release(release) if kind == "album" else self._song(release, release[2][0])
                for release in self.found]

    def find_albums(self, artist, title):
        return self._hits("album")

    def find_tracks(self, artist, title):
        return self._hits("track")

    def tracks_by_isrc(self, code):
        self.asked.append(code)
        return []

    def search_album(self, artist, title, pick):
        return pick(self._hits("album"))

    def search_track(self, artist, title, pick):
        return pick(self._hits("track"))

    def search_albums(self, *_a, **_k):
        return self._hits("album")

    def search_tracks(self, *_a, **_k):
        return self._hits("track")

    # --- the songs of a release

    def get_album_tracks(self, album_id, **_k):
        if self.down:
            raise ConnectionError("no answer")
        songs = [self._song(self.releases[str(album_id)], song, place)
                 for place, song in enumerate(self.releases[str(album_id)][2], 1)]
        if self.service != "tidal":
            return {"items": songs}
        return [SimpleNamespace(id=song["id"], name=song["title"], artists=[song["artist"]["name"]], track_number=place,
                                disc_number=1, duration_ms=int(song["duration"][2:-1]) * 1000)
                for place, song in enumerate(songs, 1)]

    def get_album_tracks_raw(self, album_id):
        return self.get_album_tracks(album_id)["items"]

    # --- records

    def _release(self, release):
        release_id, artist, songs = release
        by = {"id": f"a{release_id}", "name": artist}
        if self.service in CLASSES:
            return {"id": self.id(release_id), "name": "1998", "artists": [by], "total_tracks": len(songs), "images": []}
        record = {"id": release_id, "title": "1998", "artist": by}
        if self.service == "tidal":
            record["artists"] = [by]
        if self.service == "qobuz":
            if self.down:
                raise ConnectionError("no answer")
            record["tracks"] = {"items": [self._song(release, song, place) for place, song in enumerate(songs, 1)]}
        return record

    def _song(self, release, song, place=1):
        song_id, title, seconds, isrc = song
        by = {"id": f"a{release[0]}", "name": release[1]}
        if self.service in CLASSES:
            return {"id": self.id(song_id), "name": title, "artists": [by], "duration_ms": seconds * 1000,
                    "track_number": place, "disc_number": 1, "explicit": False, "external_ids": {"isrc": isrc}}
        record = {"id": song_id, "title": title, "isrc": isrc, "track_number": place, "track_position": place}
        if self.service == "tidal":
            return {**record, "artist": by, "artists": [by], "duration": f"PT{seconds}S", "copyright": {"text": f"(P) {by['name']}"}}
        if self.service == "qobuz":
            return {**record, "performer": by, "duration": seconds, "media_number": 1, "copyright": f"(P) {by['name']}"}
        return {**record, "artist": by, "duration": seconds, "disk_number": 1}

    def _object(self, kind, release):
        song_id, title, seconds, _isrc = release[2][0]
        an_album, a_track = CLASSES[self.service]
        if kind == "album":
            return an_album(id=self.id(release[0]), name="1998", artists=[release[1]], release_date="", album_type="single",
                            total_tracks=len(release[2]))
        return a_track(id=self.id(song_id), name=title, artists=[release[1]], album="1998", duration_ms=seconds * 1000,
                       popularity=0)


@pytest.fixture(params=SERVICES)
def service(request):
    return request.param


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    """iamalex' "1998", its one song on disk"""
    path = tmp_path_factory.mktemp("seeded") / "music.db"
    with closing(MusicDatabase(str(path))._get_connection()) as conn:
        album_id = album(conn, "iamalex", "1998")
        track_id = track(conn, "iamalex", "1998", "1998", duration=260000, track_number=1, disc_number=1)
        conn.execute("UPDATE lib2_track_files SET tags_json=?", (json.dumps(
            {"title": "1998", "artist": "iamalex", "isrc": ISRC, "duration_ms": 260000, "track_number": 1}),))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path, album_id, track_id


@pytest.fixture
def library(seeded, tmp_path):
    """a copy of it for every test"""
    path, album_id, track_id = seeded
    return SimpleNamespace(db=RowDb(shutil.copy(path, tmp_path / "music.db")), album=album_id, track=track_id)


def worker(library, source):
    cls = getattr(importlib.import_module(f"core.{source.service}_worker"), SERVICES[source.service])
    made = cls.__new__(cls)
    made.db, made.client = library.db, source
    made.retry_days, made.name_similarity_threshold, made._outage_streak = 30, 0.80, 0
    made.stats = {"matched": 0, "not_found": 0, "pending": 0, "errors": 0}
    return made


def look_up(library, source, kind):
    """what the worker does with the album or the song"""
    made, row_id = worker(library, source), getattr(library, kind)
    if source.service in ("spotify", "itunes"):
        getattr(made, f"_process_{kind}_individual")({"id": row_id, "name": "1998", "artist": "iamalex"})
    else:
        getattr(made, f"_process_{kind}")(row_id, "1998", "iamalex", {
            "type": kind, "id": row_id, "name": "1998", "artist": "iamalex"})
    return made


def stored(library, service, kind):
    with closing(library.db._get_connection()) as conn:
        ids = json.loads(conn.execute(f"SELECT external_ids FROM lib2_{kind}s WHERE id=?",
                                      (getattr(library, kind),)).fetchone()[0] or "{}")
        state = attempt_state(conn, entity_type=kind, entity_id=getattr(library, kind)).get(service, {})
    return ids.get(service), state.get("status")


def match(library, source, kind, release, by_hand=False):
    """the row is matched to ``release`` already"""
    number = source.id(release[0] if kind == "album" else release[2][0][0])
    with closing(library.db._get_connection()) as conn:
        conn.execute(f"UPDATE lib2_{kind}s SET external_ids=? WHERE id=?",
                     (json.dumps({source.service: number}), getattr(library, kind)))
        if by_hand:
            record_manual_match(conn, entity_type=f"lib2_{kind}", entity_id=getattr(library, kind),
                                service=source.service, external_id=number, actor="admin")
        conn.commit()
    return number


@pytest.mark.parametrize("kind", ["album", "track"])
def test_the_librarys_own_is_found_behind_a_strangers(library, service, kind):
    source = Source(service, STRANGER, OWN)
    made = look_up(library, source, kind)
    assert stored(library, service, kind) == (source.id("2" if kind == "album" else "21"), "matched")
    assert made.stats["matched"] == 1


@pytest.mark.parametrize("kind", ["album", "track"])
def test_a_strangers_alone_is_no_match(library, service, kind):
    made = look_up(library, Source(service, STRANGER), kind)
    assert stored(library, service, kind) == (None, "not_found") and made.stats["not_found"] == 1


@pytest.mark.parametrize("kind", ["album", "track"])
def test_a_strangers_match_of_before_is_replaced(library, service, kind):
    source = Source(service, STRANGER, OWN)
    match(library, source, kind, STRANGER)
    look_up(library, source, kind)
    assert stored(library, service, kind) == (source.id("2" if kind == "album" else "21"), "matched")


@pytest.mark.parametrize("kind", ["album", "track"])
def test_one_chosen_by_hand_is_never_doubted(library, service, kind):
    source = Source(service, STRANGER, OWN)
    chosen = match(library, source, kind, STRANGER, by_hand=True)
    look_up(library, source, kind)
    assert stored(library, service, kind)[0] == chosen and not source.asked


@pytest.mark.parametrize("kind", ["album", "track"])
def test_a_right_match_is_only_refreshed(library, service, kind):
    source = Source(service, STRANGER, OWN)
    right = match(library, source, kind, OWN)
    look_up(library, source, kind)
    assert stored(library, service, kind) == (right, "matched") and not source.asked


def test_no_answer_is_no_verdict(library, service):
    """the release names somebody else and its songs can't be had right now"""
    source = Source(service, STRANGER, OWN)
    held = match(library, source, "album", STRANGER)
    source.down = True
    look_up(library, source, "album")
    assert stored(library, service, "album")[0] == held and not source.asked


@pytest.mark.parametrize("service", ["tidal", "qobuz", "deezer"], indirect=False)
def test_a_song_comes_from_the_release_its_album_is_matched_to(library, service):
    source = Source(service)
    match(library, source, "album", OWN)
    look_up(library, source, "track")
    assert stored(library, service, "track") == ("21", "matched") and not source.asked


@pytest.mark.parametrize("service", ["tidal", "qobuz", "deezer"], indirect=False)
def test_a_strangers_album_goes_when_the_song_is_not_on_it(library, service):
    """found while its first song is looked up, long before the album's turn"""
    source = Source(service, STRANGER, OWN)
    match(library, source, "album", STRANGER)
    look_up(library, source, "track")
    assert stored(library, service, "album") == (None, None)            # asked again
    assert stored(library, service, "track") == ("21", "matched")


@pytest.mark.parametrize("service", ["tidal", "qobuz"], indirect=False)
def test_a_song_without_its_details_is_tried_again(library, service):
    """on its album, and the service has no details of it right now: an error,
    and those are asked again after a week, "not found" after a month"""
    source = Source(service)
    match(library, source, "album", OWN)
    source.get_track = lambda _song: None
    with pytest.raises(RuntimeError, match="no details"):
        look_up(library, source, "track")
    assert stored(library, service, "track") == (None, None)


@pytest.mark.parametrize("service, ask", [("tidal", "get_album_tracks"), ("qobuz", "get_album")])
def test_the_songs_of_an_album_are_asked_for_once(library, service, ask):
    """each of them needs the list"""
    source, asked = Source(service), []
    real = getattr(source, ask)
    setattr(source, ask, lambda *a, **k: asked.append(a) or real(*a, **k))
    made = worker(library, source)
    assert len([made._tracklist("2") for _song in range(3)]) == 3 and len(asked) == 1


@pytest.mark.parametrize("service", ["spotify", "itunes"], indirect=False)
def test_a_strangers_album_gives_its_songs_to_nobody(library, service):
    """these two take all songs of an album at once"""
    source = Source(service, STRANGER, OWN)
    held = match(library, source, "album", STRANGER)
    worker(library, source)._process_track_batch({
        "album_id": library.album, f"{service}_album_id": held, "album_name": "1998"})
    assert stored(library, service, "album") == (None, None) and stored(library, service, "track") == (None, None)


@pytest.mark.parametrize("service", ["tidal", "deezer"], indirect=False)
def test_the_files_isrc_is_asked_for_before_a_search(library, service):
    source = Source(service, STRANGER)
    source.tracks_by_isrc = lambda code: [source._song(OWN, OWN[2][0])] if code == ISRC else []
    look_up(library, source, "track")
    assert stored(library, service, "track") == ("21", "matched") and not source.asked


@pytest.mark.parametrize("service", ["tidal", "qobuz"], indirect=False)
def test_a_strangers_song_takes_its_isrc_and_copyright_along(library, service):
    source = Source(service, STRANGER, OWN)
    match(library, source, "track", STRANGER)
    with closing(library.db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET isrc=?, copyright='(P) Binary Finary'", (THEIRS,))
        conn.commit()
    look_up(library, source, "track")
    with closing(library.db._get_connection()) as conn:
        assert tuple(conn.execute("SELECT isrc, copyright FROM lib2_tracks").fetchone()) == (ISRC, "(P) iamalex")
