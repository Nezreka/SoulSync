"""AudioDB, Bandcamp, Discogs, Genius and JioSaavn took any album or song with
the right name, each with a comparison of its own. They ask the same check as
the others now (docs/library-v2-data-flow.md, "Is this really it?"). The
records have the shapes each service sends."""

from __future__ import annotations

import importlib
import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.enrichment.match_provenance import record_manual_match
from core.library2.provider_attempts import attempt_state
from database.music_database import MusicDatabase
from tests.lib2_seed import RowDb, album, track

NAME = "Paper Boats"
#: number, artist, title of its first song, seconds
OWN = ("2", "Kestrel", NAME, 214)
STRANGER = ("1", "Merlin Shaw", NAME, 187)
REMIX = ("3", "Kestrel", f"{NAME} (Night Remix)", 331)
LONG_CUT = ("4", "Kestrel", NAME, 398)

WORKERS = {"audiodb": "AudioDBWorker", "bandcamp": "BandcampWorker", "discogs": "DiscogsWorker",
           "genius": "GeniusWorker", "jiosaavn": "JioSaavnWorker"}
ASKED = [("audiodb", "album"), ("audiodb", "track"), ("bandcamp", "album"), ("bandcamp", "track"),
         ("discogs", "album"), ("genius", "track"), ("jiosaavn", "album"), ("jiosaavn", "track")]


class Client:
    """what a service answers a search with, and has under its ids"""

    def __init__(self, service, *found, has=(OWN, STRANGER, REMIX, LONG_CUT)):
        self.service, self.found, self.has, self.searched = service, found, {one[0]: one for one in has}, False

    def its_id(self, one):
        if self.service == "bandcamp":
            return f"https://{one[1].split()[0].lower()}.bandcamp.com/{one[0]}"
        return f"r{one[0]}" if self.service == "discogs" else one[0]

    def _by(self, its_id):
        return next((one for one in self.has.values() if self.its_id(one) == str(its_id)), None)

    def _first(self, shape):
        self.searched = True
        return shape(self.found[0]) if self.found else None

    # AudioDB
    def _audiodb(self, one, kind):
        if one is None:
            return None
        by = {"idArtist": f"a{one[0]}", "strArtist": one[1]}
        return ({**by, "idAlbum": one[0], "strAlbum": NAME, "strMood": "Calm"} if kind == "album" else
                {**by, "idTrack": one[0], "strTrack": one[2], "intDuration": str(one[3] * 1000), "strMood": "Calm"})

    def lookup_album_by_id(self, its_id):
        return self._audiodb(self._by(its_id), "album")

    def lookup_track_by_id(self, its_id):
        return self._audiodb(self._by(its_id), "track")

    # Bandcamp and AudioDB both answer with one
    def search_album(self, _artist, _title):
        return self._first(lambda one: self._audiodb(one, "album") if self.service == "audiodb"
                           else {**self.get_release_metadata(self.its_id(one)), "id": int(one[0])})

    def search_track(self, _artist, _title):
        return self._first(lambda one: self._audiodb(one, "track") if self.service == "audiodb"
                           else {**self.get_release_metadata(self.its_id(one)), "title": one[2], "id": int(one[0]),
                                 "duration_ms": one[3] * 1000})

    def get_release_metadata(self, url):
        one = self._by(url)
        return one and {"url": url, "title": one[2], "artist": one[1], "duration_ms": one[3] * 1000,
                        "tracks": [{"position": 1, "title": one[2], "duration_ms": one[3] * 1000}]}

    # JioSaavn and Discogs
    def _card(self, one, title):
        return SimpleNamespace(id=self.its_id(one), name=title, artists=[one[1]], duration_ms=one[3] * 1000)

    def search_albums(self, _query, limit=5):
        self.searched = True
        return [self._card(one, NAME) for one in self.found]

    def search_tracks(self, _query, limit=5):
        self.searched = True
        return [self._card(one, one[2]) for one in self.found]

    def get_track_details(self, its_id):
        one = self._by(its_id)
        return one and {"id": one[0], "name": one[2], "artists": [{"name": one[1]}], "duration_ms": one[3] * 1000}

    def get_album(self, its_id):
        one = self._by(its_id)
        return one and {"id": one[0], "name": NAME, "artists": [{"name": one[1]}], "tracks": [
            {**self.get_track_details(its_id), "track_number": 1, "disc_number": 1}]}

    def _fetch_and_cache_album(self, its_id):
        one = self._by(its_id)
        return one and {"id": int(one[0]), "type": "release", "title": NAME, "artists": [{"id": 7, "name": f"{one[1]} (3)"}], "tracklist": [
            {"type_": "track", "title": one[2], "position": "1", "duration": f"{one[3] // 60}:{one[3] % 60:02}"}]}

    # Genius
    def get_song(self, its_id):
        one = self._by(its_id)
        return one and {"id": int(one[0]), "title": one[2], "url": f"https://genius.com/{one[0]}",
                        "primary_artist": {"id": 70, "name": one[1]}, "featured_artists": []}

    def search(self, _query, per_page=5):
        self.searched = True
        return [{"type": "song", "result": self.get_song(one[0])} for one in self.found]

    def get_lyrics(self, url):
        return f"the words of {url}"

    def extract_description(self, _text):
        return None


@pytest.fixture
def library(tmp_path):
    path = tmp_path / "music.db"
    with closing(MusicDatabase(str(path))._get_connection()) as conn:
        album_id = album(conn, "Kestrel", NAME)
        track_id = track(conn, "Kestrel", NAME, NAME, duration=214_000, track_number=1, disc_number=1)
        conn.execute("UPDATE lib2_track_files SET tags_json=?", (json.dumps(
            {"title": NAME, "artist": "Kestrel", "duration_ms": 214_000, "track_number": 1}),))
        # a second source has the song in the file's length, or a length says nothing
        conn.execute("UPDATE lib2_tracks SET enrichment=?", (json.dumps({"deezer": {
            "provider_entity_id": "9", "title": NAME, "duration_ms": 214_000}}),))
        conn.commit()
    return SimpleNamespace(db=RowDb(str(path)), album=album_id, track=track_id)


def _look_up(library, client, kind):
    cls = getattr(importlib.import_module(f"core.{client.service}_worker"), WORKERS[client.service])
    made = object.__new__(type("Worker", (cls,), {"client": client}))
    made.db, made.retry_days, made.name_similarity_threshold = library.db, 30, 0.80
    made.stats = {"matched": 0, "not_found": 0, "pending": 0, "errors": 0}
    made._process_item({"type": kind, "id": getattr(library, kind), "name": NAME, "artist": "Kestrel"})
    return made


def _stored(library, service, kind):
    with closing(library.db._get_connection()) as conn:
        ids = json.loads(conn.execute(f"SELECT external_ids FROM lib2_{kind}s WHERE id=?",
                                      (getattr(library, kind),)).fetchone()[0] or "{}")
        state = attempt_state(conn, entity_type=kind, entity_id=getattr(library, kind)).get(service, {})
    return ids.get(service), state.get("status")


def _match(library, client, kind, one, by_hand=False, **columns):
    with closing(library.db._get_connection()) as conn:
        columns = {"external_ids": json.dumps({client.service: client.its_id(one)}), **columns}
        conn.execute(f"UPDATE lib2_{kind}s SET {', '.join(f'{column}=?' for column in columns)} WHERE id=?",
                     (*columns.values(), getattr(library, kind)))
        if by_hand:
            record_manual_match(conn, entity_type=f"lib2_{kind}", entity_id=getattr(library, kind),
                                service=client.service, external_id=client.its_id(one), actor="admin")
        conn.commit()


@pytest.mark.parametrize("service, kind", ASKED)
def test_the_librarys_own_is_taken(library, service, kind):
    client = Client(service, OWN)
    made = _look_up(library, client, kind)
    assert _stored(library, service, kind) == (client.its_id(OWN), "matched") and made.stats["matched"] == 1


@pytest.mark.parametrize("service, kind", ASKED)
def test_the_same_name_by_somebody_else_is_no_match(library, service, kind):
    made = _look_up(library, Client(service, STRANGER), kind)
    assert _stored(library, service, kind) == (None, "not_found") and made.stats["not_found"] == 1


@pytest.mark.parametrize("service", ["audiodb", "bandcamp", "genius", "jiosaavn"])
def test_their_own_remix_is_not_the_song(library, service):
    _look_up(library, Client(service, REMIX), "track")
    assert _stored(library, service, "track") == (None, "not_found")


@pytest.mark.parametrize("service", ["audiodb", "bandcamp", "jiosaavn"])
def test_another_length_is_another_cut(library, service):
    _look_up(library, Client(service, LONG_CUT), "track")
    assert _stored(library, service, "track") == (None, "not_found")


@pytest.mark.parametrize("service", ["discogs", "genius", "jiosaavn"])
def test_the_right_one_is_found_behind_the_wrong_ones(library, service):
    client = Client(service, STRANGER, OWN)
    _look_up(library, client, "album" if service == "discogs" else "track")
    assert _stored(library, service, "album" if service == "discogs" else "track") == (client.its_id(OWN), "matched")


# AudioDB doesn't say what is on an album. another name alone keeps a match
# off, it takes none away
@pytest.mark.parametrize("service, kind", [one for one in ASKED if one != ("audiodb", "album")])
def test_a_wrong_match_of_before_is_replaced(library, service, kind):
    client = Client(service, OWN)
    _match(library, client, kind, STRANGER)
    _look_up(library, client, kind)
    assert _stored(library, service, kind) == (client.its_id(OWN), "matched")


@pytest.mark.parametrize("service, kind", ASKED)
def test_one_chosen_by_hand_stays(library, service, kind):
    client = Client(service, OWN)
    _match(library, client, kind, STRANGER, by_hand=True)
    _look_up(library, client, kind)
    assert _stored(library, service, kind)[0] == client.its_id(STRANGER) and not client.searched


@pytest.mark.parametrize("service, column", [("genius", "genius_lyrics"), ("audiodb", "mood")])
def test_a_wrong_songs_words_and_mood_go_with_it(library, service, column):
    client = Client(service)
    _match(library, client, "track", REMIX, **{column: "the remix's"})
    _look_up(library, client, "track")
    with closing(library.db._get_connection()) as conn:
        assert conn.execute(f"SELECT {column} FROM lib2_tracks").fetchone()[0] is None
    assert _stored(library, service, "track") == (None, "not_found")
