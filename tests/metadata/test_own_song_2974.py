"""#2974: what an import writes into a file, what "Match" offers and what an
album upgrade fetches is the song or album meant, not somebody else's of the
same name. A stranger's isrc in a file says it is another recording."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import requests

import core.library.service_search as ss
from core.library2.album_upgrade_sources import _find_album_id
from core.library2.schema import ensure_library_v2_schema
from core.metadata import source as S
from tests.lib2_seed import RowDb, album, row_conn, track

ISRC, THEIRS = "QZES71700001", "NLB639900012"


def tidal(track_id, artist, seconds, isrc, title="1998"):
    by = {"id": f"a{track_id}", "name": artist}
    return {"id": track_id, "title": title, "duration": f"PT{seconds}S", "isrc": isrc, "bpm": 90,
            "copyright": {"text": f"(P) {artist}"}, "artists": [by], "artist": by}


def qobuz(track_id, artist, seconds, isrc, title="1998"):
    return {"id": track_id, "title": title, "duration": seconds, "isrc": isrc, "copyright": f"(P) {artist}",
            "performer": {"id": f"a{track_id}", "name": artist},
            "album": {"label": {"name": f"{artist} Records"}, "release_date_original": "2017-06-01"}}


def hifi(track_id, artist, seconds, _isrc, title="1998"):
    return {"id": track_id, "title": title, "duration_ms": seconds * 1000, "artist": artist, "artist_id": f"a{track_id}",
            "album_id": 5}


STRANGERS, OWN = ("1", "Binary Finary", 226, THEIRS), ("2", "iamalex", 260, ISRC)


class Client:
    """Tidal's, Qobuz' and HiFi's, with what each found"""

    def __init__(self, record, *found, by_isrc=None):
        self.record, self.found, self.by_isrc, self.asked = record, found, by_isrc or {}, []

    def is_authenticated(self):
        return True

    def _hits(self, *query):
        self.asked.append(query)
        if isinstance(self.found[0], Exception):
            raise self.found[0]
        return [self.record(*one) for one in self.found]

    find_tracks = _hits

    def search_tracks(self, title, artist):
        return self._hits(artist, title)

    def tracks_by_isrc(self, code):
        self.asked.append((code,))
        return [self.record(*one) for one in self.by_isrc.get(code, ())]

    def get_track_info(self, track_id):
        found = next(one for one in self.found if one[0] == track_id)
        return {"isrc": found[3], "copyright": f"(P) {found[1]}"}

    def get_album(self, _album_id):
        return {"release_date": "2017-06-01"}


SERVICES = {"tidal": tidal, "qobuz": qobuz, "hifi": hifi}


@pytest.fixture(params=SERVICES)
def service(request):
    return request.param


def ask(service, *found, by_isrc=None, length=260000, isrc=None, artist="iamalex", singer="iamalex", metadata=None):
    """(what the import knows after it, what the service was asked)"""
    client = Client(SERVICES[service], *found, by_isrc=by_isrc)
    runtime = SimpleNamespace(tidal_client=client, hifi_client=client,
                              qobuz_enrichment_worker=SimpleNamespace(client=client))
    pp = {**S._blank_post_process_state(), "_file_probe": (isrc, length)}
    getattr(S, f"_process_{service}_source")(pp, {"artist": singer, **(metadata or {})}, {}, runtime, "1998", artist)
    return pp, client.asked


def test_the_songs_own_tags_come_from_behind_a_strangers(service):
    pp, _asked = ask(service, STRANGERS, OWN)
    assert pp["id_tags"][f"{service.upper()}_TRACK_ID"] == "2" and pp["id_tags"][f"{service.upper()}_ARTIST_ID"] == "a2"
    assert (pp[f"{service}_isrc"], pp[f"{service}_copyright"]) == (ISRC, "(P) iamalex")


def test_a_strangers_song_leaves_nothing_behind(service):
    pp, _asked = ask(service, STRANGERS)
    blank = S._blank_post_process_state()
    assert {key: value for key, value in pp.items() if value != blank.get(key)} == {"_file_probe": (None, 260000)}


@pytest.mark.parametrize("found", [("2", "iamalex", 421, ISRC), ("2", "iamalex", 260, ISRC, "1998 (Live)")])
def test_another_recording_of_the_artist_is_not_the_song(service, found):
    assert ask(service, found)[0]["id_tags"] == {}


def test_a_service_that_does_not_answer_leaves_the_others_theirs(service):
    """one of them raising used to end the whole pass, with every source's tags"""
    pp, _asked = ask(service, requests.ConnectionError("no answer"))
    assert pp["id_tags"] == {} and pp[f"{service}_isrc"] is None


def test_a_song_on_a_compilation_is_looked_up_under_its_artist(service):
    pp, asked = ask(service, OWN, artist="Various Artists")
    assert asked == [("iamalex", "1998")] and pp["id_tags"]
    # and nobody is searched for when no artist is known at all
    assert ask(service, OWN, artist="Various Artists", singer="Various Artists")[1] == []


# --- the ones that went by the names alone until now ---

def _by_name_only(service, *found):
    """(what a service's client answers, the runtime it is found in)"""
    one = found[0] if found else None
    if service == "audiodb":
        client = SimpleNamespace(search_track=lambda *_a: one and {
            "idTrack": one[0], "strTrack": one[4] if len(one) > 4 else "1998", "strArtist": one[1],
            "intDuration": str(one[2] * 1000), "strMusicBrainzID": f"mb-{one[0]}"})
    elif service == "genius":
        client = SimpleNamespace(search=lambda *_a, **_k: [{"type": "song", "result": {
            "id": int(each[0]), "title": each[4] if len(each) > 4 else "1998", "url": f"https://genius.com/{each[0]}",
            "primary_artist": {"id": 9, "name": each[1]}}} for each in found])
    elif service == "jiosaavn":
        client = SimpleNamespace(
            search_tracks=lambda *_a: [SimpleNamespace(id=each[0], name=each[4] if len(each) > 4 else "1998",
                                                       artists=[each[1]], duration_ms=each[2] * 1000) for each in found],
            get_track_details=lambda _id: {})
    elif service == "bandcamp":
        client = SimpleNamespace(search_album=lambda *_a: None, search_track=lambda *_a: one and {
            "url": f"https://x.bandcamp.com/{one[0]}", "title": one[4] if len(one) > 4 else "1998", "artist": one[1],
            "duration_ms": one[2] * 1000, "tags": ["trance"], "label": None})
    else:
        records = [{"id": each[0], "title": each[4] if len(each) > 4 else "1998", "duration": each[2], "isrc": each[3],
                    "artist": {"id": f"a{each[0]}", "name": each[1]}} for each in found]
        client = SimpleNamespace(tracks_by_isrc=lambda _code: [], get_track_details=lambda _id: None,
                                 search_track=lambda _artist, _title, pick: pick(records))
    return SimpleNamespace(**{f"{service}_worker": SimpleNamespace(client=client)})


TAG = {"audiodb": "AUDIODB_TRACK_ID", "genius": "GENIUS_TRACK_ID", "jiosaavn": "JIOSAAVN_TRACK_ID",
       "deezer": "DEEZER_TRACK_ID"}


@pytest.fixture(params=[*TAG, "bandcamp"])
def by_name(request, monkeypatch):
    monkeypatch.setattr("core.metadata.registry.is_jiosaavn_enabled", lambda: True)
    monkeypatch.setattr("core.metadata.registry.is_source_enabled", lambda _source=None: True)
    monkeypatch.setattr("core.genius_client._rate_limit_until", 0)

    def ask(*found):
        pp = {**S._blank_post_process_state(), "_file_probe": (None, 260000)}
        getattr(S, f"_process_{request.param}_source")(
            pp, {"artist": "iamalex"}, {}, _by_name_only(request.param, *found), "1998", "iamalex")
        return pp, (pp["bandcamp_url"] or "").rpartition("/")[2] if request.param == "bandcamp" \
            else pp["id_tags"].get(TAG[request.param], "")
    return SimpleNamespace(service=request.param, ask=ask)


def test_the_song_itself_is_taken(by_name):
    assert by_name.ask(OWN)[1] == "2"


@pytest.mark.parametrize("wrong", [STRANGERS, ("2", "iamalex", 260, ISRC, "1998 (Live)"), ("2", "iamalex", 421, ISRC)])
def test_nothing_of_another_recording_goes_into_the_file(by_name, wrong):
    """AudioDB brought a MusicBrainz id along, Deezer an isrc: the next one to
    look the file up went by those"""
    if by_name.service == "genius" and wrong[2] == 421:
        pytest.skip("Genius knows no lengths")
    pp, its_id = by_name.ask(wrong)
    blank = S._blank_post_process_state()
    assert not its_id and {key for key, value in pp.items() if value != blank.get(key)} == {"_file_probe"}


def test_deezer_is_asked_by_the_files_isrc_first():
    song = {"id": "2", "title": "1998", "duration": 260, "isrc": ISRC, "artist": {"id": "a2", "name": "iamalex"}}
    client = SimpleNamespace(tracks_by_isrc=lambda code: [song] if code == ISRC else [],
                             search_track=lambda *_a: pytest.fail("no need to search"), get_track_details=lambda _id: None)
    pp = {**S._blank_post_process_state(), "_file_probe": (ISRC, 260000)}
    S._process_deezer_source(pp, {"artist": "iamalex"}, {}, SimpleNamespace(deezer_worker=SimpleNamespace(client=client)),
                             "1998", "iamalex")
    assert pp["id_tags"]["DEEZER_TRACK_ID"] == "2"


def test_tidal_is_asked_by_the_files_isrc_first():
    pp, asked = ask("tidal", STRANGERS, by_isrc={ISRC: [OWN]}, isrc=ISRC)
    assert asked == [(ISRC,)] and pp["id_tags"]["TIDAL_TRACK_ID"] == "2"
    # the download's own when the file has none, then what MusicBrainz said
    assert ask("tidal", STRANGERS, by_isrc={ISRC: [OWN]}, metadata={"isrc": ISRC})[1] == [(ISRC,)]


def test_an_isrc_of_somebody_elses_song_is_no_proof():
    """MusicBrainz' isrc isn't the file's: what is behind it has to be ours too"""
    client = Client(tidal, OWN, by_isrc={THEIRS: [("1", "Binary Finary", 260, THEIRS)]})
    pp = {**S._blank_post_process_state(), "_file_probe": (None, 260000), "isrc": THEIRS}
    S._process_tidal_source(pp, {"artist": "iamalex"}, {}, SimpleNamespace(tidal_client=client), "1998", "iamalex")
    assert client.asked == [(THEIRS,), ("iamalex", "1998")] and pp["tidal_isrc"] == ISRC


def test_the_file_is_read_once(monkeypatch):
    read = []
    monkeypatch.setattr(S, "_audio_file_probes", lambda audio: read.append(audio) or (ISRC, 260000))
    pp = {}
    assert [S._file_probe(pp, "song.flac") for _ in range(3)] == [(ISRC, 260000)] * 3 and read == ["song.flac"]


# --- "Match" on an album or a song --------------------------------------------


@pytest.mark.parametrize("name, record", [("tidal", tidal), ("qobuz", qobuz)])
def test_match_offers_a_choice_and_says_who_each_is_by(monkeypatch, name, record):
    """it had one line, the first hit, often somebody else's"""
    client = SimpleNamespace(find_albums=lambda artist, title: [
        {"id": 1, "title": "1998", "artist": {"name": "Binary Finary"}, "release_date_original": "1999-01-18"},
        {"id": 2, "title": "1998", "artist": {"name": "iamalex"}, "image": {"small": "s", "large": "l"}}],
        find_tracks=lambda artist, title: [record(*STRANGERS), record(*OWN)] * 9)
    monkeypatch.setattr(ss, f"{name}_enrichment_worker", SimpleNamespace(client=client))
    assert ss._search_service(name, "album", "1998") == [
        {"id": "1", "name": "1998", "image": None, "extra": "Binary Finary · 1999-01-18"},
        {"id": "2", "name": "1998", "image": "l", "extra": "iamalex"}]
    songs = ss._search_service(name, "track", "1998")
    assert len(songs) == 8 and [one["extra"].split(" · ")[0] for one in songs[:2]] == ["Binary Finary", "iamalex"]


# --- a better copy of a whole album -------------------------------------------


@pytest.fixture
def library(tmp_path):
    path = str(tmp_path / "music.db")
    conn = row_conn(path)
    ensure_library_v2_schema(conn)
    track(conn, "iamalex", "1998", "1998", duration=260000)
    conn.execute("UPDATE lib2_track_files SET tags_json=?", (json.dumps({"artist": "iamalex", "duration_ms": 260000}),))
    album_id = album(conn, "iamalex", "1998")
    conn.commit()
    conn.close()
    return RowDb(path), SimpleNamespace(album_id=album_id, artist="iamalex", title="1998", provider_ids={})


def releases(*artists):
    return [{"id": n, "title": "1998", "artist": {"id": f"a{n}", "name": artist}} for n, artist in enumerate(artists, 1)]


@pytest.mark.parametrize("name", ["tidal", "qobuz", "deezer"])
def test_an_upgrade_fetches_the_artists_own_album(library, name):
    """its songs replace the files: a stranger's album would be downloaded"""
    db, unit = library

    def meta(*found):
        return SimpleNamespace(find_albums=lambda artist, title: releases(*found),
                               search_album=lambda artist, title, pick: pick(releases(*found)))

    assert _find_album_id(name, meta("Binary Finary", "iamalex"), unit, db) == ("2", f"{name}: 1998", "")
    assert _find_album_id(name, meta("Binary Finary"), unit, db) == (None, name, "the album was not found")
    unit.provider_ids = {name: "7"}
    assert _find_album_id(name, None, unit, db)[0] == "7"
