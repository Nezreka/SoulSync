"""#3026 (PfannkuchenWolf): a playlist import knows the very release a song is
from. the album batch looked for the album by name again, and when that release
wasn't among the fifty it was given, the closest name got the album: Vessels
(2017, 15 songs) became the 2018 one, a TV version its remix, and Steel Haze
another song that shares only "[Synthwave Arrangement]"."""

from __future__ import annotations

import importlib
import json
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.schema import ensure_library_v2_schema
from core.text.title_match import another_version
from core.worker_utils import bare_name, pick_album_match
from tests.lib2_seed import RowDb, album, artist, track

SERVICES = {
    "spotify": ("core.spotify_worker", "SpotifyWorker", "0kD8IT1CzF7js2XKM9lLLa"),
    "itunes": ("core.itunes_worker", "iTunesWorker", "1019386123"),
}
MINE = {"spotify": "4iJ9B2uDKJzclQo7U9BqS8", "itunes": "1215484112"}
OTHER = {"spotify": "3lmH5DXsCM21Iu2NJXf2r1", "itunes": "1423748662"}
SONG = {"spotify": "6RAFJffY5Dv2h0w1WNxzLL", "itunes": "1215484113"}
THEIRS = {"spotify": "5WebuaG6vmiX9kElQAnlFB", "itunes": "1423748663"}


@pytest.fixture(params=sorted(SERVICES))
def service(request):
    return request.param


class Source:
    """one artist: what the list of their releases has, and what is there by id"""

    def __init__(self, listed=(), by_id=None, songs=None):
        self.listed, self.by_id, self.songs, self.asked = list(listed), dict(by_id or {}), dict(songs or {}), []

    def get_artist_albums(self, *_a, **_k):
        return self.listed

    def get_album(self, its_id, *_a, **_k):
        self.asked.append(("album", its_id))
        return self.by_id.get(its_id)

    def get_track_details(self, its_id, *_a, **_k):
        self.asked.append(("track", its_id))
        return self.by_id.get(its_id)

    def get_album_tracks(self, its_id, *_a, **_k):
        return {"items": self.songs.get(its_id, [])}


def release(its_id, name, date="2018-01-01", songs=16):
    return SimpleNamespace(id=its_id, name=name, release_date=date, total_tracks=songs, album_type="album",
                           image_url=None, artists=["STARSET"], artist_ids=[])


def by_id(its_id, name, date="2017-01-20", songs=15):
    return {"id": its_id, "name": name, "release_date": date, "total_tracks": songs, "album_type": "album",
            "images": [], "artists": [{"name": "STARSET", "id": "x"}]}


def song(its_id, name, number=1, length=200000, by="STARSET"):
    return {"id": its_id, "name": name, "track_number": number, "disc_number": 1, "duration_ms": length,
            "artists": [{"name": by, "id": "x"}]}


def library(tmp_path, service, title, *, song_title="Unbecoming", length=200000, album_id=None, track_id=None):
    db = RowDb(str(tmp_path / "library.db"))
    ids = lambda value: {"external_ids": json.dumps({service: value}),  # noqa: E731
                         **({"spotify_id": value} if service == "spotify" else {})} if value else {}
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        artist(conn, "STARSET", **ids(SERVICES[service][2]))
        album(conn, "STARSET", title, **ids(album_id))
        track(conn, "STARSET", title, song_title, track_number=1, duration=length, **ids(track_id))
    return db


def worker(db, service, source):
    module, name, _artist = SERVICES[service]
    made = object.__new__(getattr(importlib.import_module(module), name))
    made.db, made.client, made.name_similarity_threshold = db, source, 0.80
    made.batch_inter_item_sleep = made.inter_item_sleep = 0
    made._stop_event = threading.Event()
    made.stats = {"matched": 0, "not_found": 0, "errors": 0}
    made._serving_via_free = True
    return made


def albums(made, service):
    made._process_album_batch({"artist_id": 1, f"{service}_artist_id": SERVICES[service][2],
                               "artist_name": "STARSET"})


def tracks(made, service, release_id):
    made._process_track_batch({"album_id": 1, f"{service}_album_id": release_id, "album_name": "it"})


def stored(db, kind, service):
    with closing(db._get_connection()) as conn:
        row = conn.execute(f"SELECT * FROM lib2_{kind}s WHERE id=1").fetchone()
        status = conn.execute("SELECT status FROM lib2_provider_attempts WHERE entity_type=? AND entity_id=1"
                              " AND service=?", (kind, service)).fetchone()
    return json.loads(row["external_ids"] or "{}").get(service), status and status[0], row


# ── the release the import came from ────────────────────────────────────────

def test_a_release_the_list_does_not_have_keeps_its_album(tmp_path, service):
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    source = Source([release(OTHER[service], "Vessels")], {MINE[service]: by_id(MINE[service], "Vessels")})
    made = worker(db, service, source)
    albums(made, service)
    its_id, status, row = stored(db, "album", service)
    assert (its_id, status) == (MINE[service], "matched")
    assert source.asked == [("album", MINE[service])] and made.stats["matched"] == 1
    # and it is refreshed, not skipped: the date and the count are that release's
    assert str(row["release_date"]).startswith("2017") and row["expected_track_count"] == 15


def test_one_the_list_has_is_not_asked_for_again(tmp_path, service):
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    source = Source([release(OTHER[service], "Vessels"), release(MINE[service], "Vessels (Deluxe)", "2017-01-20", 15)])
    albums(worker(db, service, source), service)
    assert stored(db, "album", service)[:2] == (MINE[service], "matched") and not source.asked


def test_a_source_that_is_silent_costs_no_album_its_release(tmp_path, service):
    """down, or the release is gone there: never a reason to take another"""
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    albums(worker(db, service, Source([release(OTHER[service], "Vessels")])), service)
    assert stored(db, "album", service)[:2] == (MINE[service], "error")


def test_an_empty_list_still_refreshes_what_has_an_id(tmp_path, service):
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    albums(worker(db, service, Source([], {MINE[service]: by_id(MINE[service], "Vessels")})), service)
    assert stored(db, "album", service)[:2] == (MINE[service], "matched")


def test_a_batch_stops_when_the_source_says_stop(tmp_path, service):
    """what is left stays due, it isn't written off"""
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    source = Source([release(OTHER[service], "Vessels")], {MINE[service]: by_id(MINE[service], "Vessels")})
    source.is_rate_limited = lambda: True
    albums(worker(db, service, source), service)
    assert stored(db, "album", service)[:2] == (MINE[service], None) and not source.asked


def test_the_song_keeps_its_id_too(tmp_path, service):
    db = library(tmp_path, service, "Vessels", track_id=SONG[service])
    source = Source(by_id={SONG[service]: song(SONG[service], "Unbecoming")},
                    songs={OTHER[service]: [song(THEIRS[service], "Unbecoming")]})
    tracks(worker(db, service, source), service, OTHER[service])
    assert stored(db, "track", service)[:2] == (SONG[service], "matched")
    assert source.asked == [("track", SONG[service])]


# ── another version of the name ─────────────────────────────────────────────

TV, REMIX = "チキチキバンバン (TV Ver.)", "チキチキバンバン (YUC'e Remix)"


def test_a_tv_version_is_not_its_remix(tmp_path, service):
    db = library(tmp_path, service, TV, song_title="チキチキバンバン - TV Ver.", length=90900)
    source = Source([release(OTHER[service], REMIX, songs=1)],
                    songs={OTHER[service]: [song(THEIRS[service], "チキチキバンバン - YUC'e Remix", length=214000)]})
    albums(worker(db, service, source), service)
    assert stored(db, "album", service)[:2] == (None, "not_found")


def test_another_version_counts_when_the_songs_on_disk_are_on_it(tmp_path, service):
    db = library(tmp_path, service, "Tohu Bohu (Bonus Version)")
    source = Source([release(OTHER[service], "Tohu Bohu (Live)")],
                    songs={OTHER[service]: [song(THEIRS[service], "Unbecoming")]})
    albums(worker(db, service, source), service)
    assert stored(db, "album", service)[:2] == (OTHER[service], "matched")


def test_a_song_does_not_take_the_remix_on_its_album(tmp_path, service):
    db = library(tmp_path, service, TV, song_title="チキチキバンバン - TV Ver.", length=90900, album_id=OTHER[service])
    remix = song(THEIRS[service], "チキチキバンバン - YUC'e Remix", length=214000)
    source = Source(songs={OTHER[service]: [remix]})
    made = worker(db, service, source)
    made._get_unmatched_tracks_for_album = lambda _album: [{"id": 1, "title": "チキチキバンバン - TV Ver.",
                                                            "track_number": 1}]
    from core.library2.batch_match import match_tracks
    match_tracks(made, service, made._get_unmatched_tracks_for_album(1), [remix])
    assert stored(db, "track", service)[:2] == (None, "not_found")


@pytest.mark.parametrize("theirs, length", [
    ("Unbecoming", 200000),
    ("Unbecoming - Remastered 2020", 200500),
    ("Unbecoming (feat. Somebody)", 200000),
    ("Unbecoming", 209000),            # another master: the very name in its place
    ("Unbecoming - 2020 Remaster", 209000),
])
def test_what_matched_before_still_does(tmp_path, service, theirs, length):
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    source = Source(songs={MINE[service]: [song(SONG[service], theirs, length=length),
                                           song(THEIRS[service], "Something Else", 2)]})
    tracks(worker(db, service, source), service, MINE[service])
    assert stored(db, "track", service)[:2] == (SONG[service], "matched")


def test_another_cut_in_the_same_place_is_not_the_song(tmp_path, service):
    """the album is matched to the release with the long cuts. the song has the
    very name and place there, and a source that knows the file says how long it
    is. an id taken off for that must not come back this way"""
    db = library(tmp_path, service, "Vessels", album_id=MINE[service])
    with closing(db._get_connection()) as conn, conn:
        conn.execute("UPDATE lib2_tracks SET enrichment=? WHERE id=1", (json.dumps(
            {"musicbrainz": {"provider_entity_id": "mb", "title": "Unbecoming", "duration_ms": 200400}}),))
        conn.execute("INSERT INTO lib2_track_files(track_id, path, tags_json) VALUES(1, '/m/1.flac', ?)", (json.dumps(
            {"title": "Unbecoming", "artist": "STARSET", "duration_ms": 200000}),))
    source = Source(songs={MINE[service]: [song(SONG[service], "Unbecoming", length=299000)]})
    tracks(worker(db, service, source), service, MINE[service])
    assert stored(db, "track", service)[:2] == (None, "not_found")


# ── the names ───────────────────────────────────────────────────────────────

STEEL = 'Steel Haze (Rusted Pride) (from "Armored Core VI") [Synthwave Arrangement]'
MAJULA = 'Majula (From "Dark Souls II") [Synthwave Arrangement]'


@pytest.mark.parametrize("name", ["amazon", "audiodb", "deezer", "discogs", "genius", "itunes", "jiosaavn",
                                  "lastfm", "qobuz", "spotify", "tidal"])
def test_a_shared_ending_makes_no_match_at_any_source(name):
    module = importlib.import_module(f"core.{name}_worker")
    cls = next(c for n, c in vars(module).items() if n.lower() == f"{name}worker")
    made = object.__new__(cls)
    made.name_similarity_threshold = 0.80
    assert not made._name_matches(STEEL, MAJULA)
    assert made._name_matches(STEEL, 'Steel Haze (Rusted Pride) [Synthwave Arrangement]')


def test_a_name_that_is_all_brackets_keeps_its_words():
    assert bare_name("[Alexandros]") == "alexandros"
    assert bare_name("Song (Live) [Mono] - 2011") == "song"


@pytest.mark.parametrize("a, b, other", [
    ("チキチキバンバン (TV Ver.)", "チキチキバンバン - TV Ver.", False),
    (TV, REMIX, True),
    ("Song (TV Ver.)", "Song (Movie Ver.)", True),
    ("Song - TV Ver.", "Song (Movie Ver.)", True),
    ("Album", "Album (Deluxe Edition)", False),
    ("Album (Deluxe)", "Album (Deluxe Edition)", False),
    ("Song", "Song - Live", True),
    ("Song (Instrumental)", "Song - Instrumental", False),
])
def test_what_another_version_is(a, b, other):
    assert another_version(a, b) is other and another_version(b, a) is other


def test_only_two_releases_are_asked_for_their_songs():
    listed = [release(str(n), f"Song (Mix {'abcde'[n]} Remix)") for n in range(5)]
    asked = []
    assert pick_album_match("Song", listed, lambda *_a: 1.0, 0.8,
                            holds_the_songs=lambda one: asked.append(one.id)) is None
    assert len(asked) == 2
