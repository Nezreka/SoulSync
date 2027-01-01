"""#2974: a match that is somebody else's goes, with everything it brought along
and nothing more. And a library an older SoulSync filled is put right once.

The example is a real one: iamalex' "1998", one song on disk, had the release of
Binary Finary: its date and upc, the songs nobody owns, Binary Finary as a
second artist, and the isrc of their song."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from core.enrichment.match_provenance import record_automatic_match, record_manual_match
from core.library2 import locks, match_repair as M
from core.library2 import schema as S
from core.library2.hand_back import hand_back, hand_back_album, hand_back_song
from core.library2.provider_snapshots import record_provider_snapshot
from core.library2.tag_cache import adopt_track_isrc
from database.music_database import MusicDatabase
from tests.lib2_seed import album, artist, track

OWN, THEIRS = "QZES71700001", "NLB639900012"
#: what Tidal has under 16336474: title, seconds
LIST = (("1998 (Original Mix)", 421), ("1998 (Paul van Dyk Remix)", 503), ("1998", 226), ("1998 (Matt Darey Remix)", 480))
TIDAL = {"title": "1998", "release_date": "1999-01-18", "year": 1999, "copyright": "1999 Positiva", "explicit": True}
DEEZER = {"title": "1998", "release_date": "2017-06-01", "year": 2017, "upc": "190374512345", "album_type": "single",
          "label": "{'name': 'Lofi Records', 'id': 7}", "image_url": "https://deezer/1998.jpg", "genres": ["Lo-Fi"]}


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    return MusicDatabase(str(tmp_path_factory.mktemp("hand_back") / "music.db"))


@pytest.fixture
def conn(database):
    """one library for the file, put back after every test"""
    with closing(database._get_connection()) as c:
        c.execute("BEGIN")
        yield c
        c.rollback()
    locks.invalidate()      # a lock the test set is gone too


def j(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def listed(conn, album_id, service="tidal", release="16336474", songs=LIST, by="Binary Finary", prefix="t"):
    """the list of songs a source gave an album"""
    record_provider_snapshot(
        conn, provider=service, entity_type="album", entity_id=album_id, scope="tracklist", parser_version="1",
        provider_entity_id=release, is_complete=True, payload={"tracks": [
            {"title": title, "duration_ms": seconds * 1000, "track_number": place, "disc_number": 1,
             "artists": [by], "external_ids": {service: f"{prefix}{place}"}}
            for place, (title, seconds) in enumerate(songs, 1)]})


def tagged(conn, track_id, **tags):
    conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE track_id=?", (json.dumps(tags), track_id))


def strange(conn, by="iamalex", title="1998", own=OWN):
    """(album, the song on disk): ``by``'s album on Binary Finary's release"""
    finary = artist(conn, "Binary Finary")
    mine = track(conn, by, title, "1998", track_number=3, disc_number=1, duration=226000, isrc=THEIRS,
                 copyright="1999 Positiva", external_ids=j({"deezer": f"{title}-s", "tidal": "t3"}), album_cols={
                     "release_date": "1999-01-18", "year": 1999, "upc": "8717306956918", "explicit": 1,
                     "external_ids": j({"deezer": f"{title}-d", "tidal": "16336474"}), "date_source": "tidal",
                     "enrichment": j({"tidal": TIDAL, "deezer": DEEZER}), "album_type": "single", "expected_track_count": 4,
                     "tracklist_json": j([{"provider": "tidal", "title": "1998"}]), "tracklist_status": "ready"})
    tagged(conn, mine, title="1998", artist=by, isrc=own, duration_ms=260000, year="2017", track_number=1)
    album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (mine,)).fetchone()[0]
    conn.execute("INSERT INTO lib2_album_artists(album_id, artist_id, role) VALUES(?,?,'primary'),(?,?,'featured')",
                 (album_id, artist(conn, by), album_id, finary))
    conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?,'primary',0),(?,?,'primary',1)",
                 (mine, artist(conn, by), mine, finary))
    for place, (name, seconds) in enumerate(LIST, 1):
        if place != 3:
            track(conn, by, title, name, owned=False, credit="Binary Finary", track_number=place,
                  duration=seconds * 1000, external_ids=j({"tidal": f"t{place}"}))
    for service in ("tidal", "deezer"):
        conn.execute("INSERT INTO lib2_provider_attempts(entity_type, entity_id, service, status) VALUES"
                     "('album', ?, ?, 'matched')", (album_id, service))
    listed(conn, album_id)
    return album_id, mine


def row(conn, table, row_id):
    return conn.execute(f"SELECT * FROM lib2_{table}s WHERE id=?", (row_id,)).fetchone()


def ids(conn, table, row_id):
    return json.loads(row(conn, table, row_id)["external_ids"])


def songs(conn, album_id):
    return [title for (title,) in conn.execute("SELECT title FROM lib2_tracks WHERE album_id=? ORDER BY id", (album_id,))]


def names(conn, table, owner):
    return [name for (name,) in conn.execute(
        f"SELECT ar.name FROM lib2_{table}_artists x JOIN lib2_artists ar ON ar.id=x.artist_id WHERE x.{table}_id=?"
        " ORDER BY ar.id DESC", (owner,))]


def lists(conn, album_id):
    return {service for (service,) in conn.execute(
        "SELECT provider FROM library_provider_snapshots WHERE entity_type='album' AND entity_id=? AND scope='tracklist'",
        (album_id,))}


# --- an album -----------------------------------------------------------------


def test_everything_the_strangers_release_brought_goes(conn):
    album_id, mine = strange(conn)

    assert hand_back_album(conn, album_id, ["tidal"]) == {"songs": 1, "rows": 3, "artists": 1}

    one = row(conn, "album", album_id)
    assert ids(conn, "album", album_id) == {"deezer": "1998-d"}
    assert json.loads(one["enrichment"]) == {"deezer": DEEZER}
    # from the next best source, or empty
    assert (one["release_date"], one["date_source"], one["year"]) == ("2017-06-01", "deezer", 2017)
    assert (one["upc"], one["explicit"]) == ("190374512345", None)
    assert (one["tracklist_json"], one["tracklist_status"], one["expected_track_count"]) == (None, "idle", None)
    assert lists(conn, album_id) == set()
    assert songs(conn, album_id) == ["1998"] and names(conn, "album", album_id) == ["iamalex"]
    # the song on disk: its file's isrc, its own ids
    song = row(conn, "track", mine)
    assert (song["isrc"], song["copyright"], ids(conn, "track", mine)) == (OWN, None, {"deezer": "1998-s"})
    assert names(conn, "track", mine) == ["iamalex"]
    # Binary Finary was only here for it
    assert conn.execute("SELECT 1 FROM lib2_artists WHERE name='Binary Finary'").fetchone() is None
    # and Tidal is asked again, Deezer isn't
    assert [r[0] for r in conn.execute("SELECT service FROM lib2_provider_attempts WHERE entity_type='album'"
                                       " AND entity_id=?", (album_id,))] == ["deezer"]
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()


def test_facts_no_other_source_has_are_left_empty(conn):
    album_id, _mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET enrichment=?, label='Positiva' WHERE id=?",
                 (j({"tidal": {**TIDAL, "label": "Positiva"}}), album_id))
    hand_back_album(conn, album_id, ["tidal"])
    one = row(conn, "album", album_id)
    assert (one["release_date"], one["date_source"], one["upc"], one["label"]) == (None, None, None, None)
    assert one["year"] == 2017                                  # the file's
    assert one["album_type_known"] == 0 or one["album_type"] == "single"


def test_facts_that_are_not_theirs_stay(conn):
    album_id, _mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET release_date='2017-06-01', date_source='deezer', year=2017, label='Mine',"
                 " upc='190374512345', image_url='https://mine.jpg', genres='[\"Lo-Fi\"]' WHERE id=?", (album_id,))
    before = dict(row(conn, "album", album_id))
    hand_back_album(conn, album_id, ["tidal"])
    after = dict(row(conn, "album", album_id))
    for column in ("release_date", "date_source", "year", "label", "upc", "image_url", "genres", "title", "monitored"):
        assert after[column] == before[column], column


def test_a_label_stored_as_an_object_comes_back_as_its_name(conn):
    album_id, _mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET label='Positiva', enrichment=? WHERE id=?",
                 (j({"tidal": {**TIDAL, "label": "Positiva"}, "deezer": DEEZER}), album_id))
    hand_back_album(conn, album_id, ["tidal"])
    assert row(conn, "album", album_id)["label"] == "Lofi Records"


def test_a_picture_chosen_by_hand_stays(conn):
    album_id, _mine = strange(conn)
    theirs = {**TIDAL, "image_url": "https://tidal/1998.jpg"}
    conn.execute("UPDATE lib2_albums SET image_url='https://tidal/1998.jpg', enrichment=? WHERE id=?",
                 (j({"tidal": theirs, "deezer": DEEZER}), album_id))
    conn.execute("SAVEPOINT look")
    hand_back_album(conn, album_id, ["tidal"])
    assert row(conn, "album", album_id)["image_url"] == "https://deezer/1998.jpg"
    conn.execute("ROLLBACK TO look")
    conn.execute("UPDATE lib2_albums SET art_locked=1 WHERE id=?", (album_id,))
    hand_back_album(conn, album_id, ["tidal"])
    assert row(conn, "album", album_id)["image_url"] == "https://tidal/1998.jpg"


def test_genres_follow_unless_they_are_locked(conn):
    album_id, _mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET genres='[\"Trance\"]', genres_source='tidal' WHERE id=?", (album_id,))
    conn.execute("SAVEPOINT look")
    hand_back_album(conn, album_id, ["tidal"])
    one = row(conn, "album", album_id)
    assert (json.loads(one["genres"]), one["genres_source"]) == (["Lo-Fi"], "deezer")
    conn.execute("ROLLBACK TO look")
    conn.execute("UPDATE lib2_albums SET genres_locked=1 WHERE id=?", (album_id,))
    hand_back_album(conn, album_id, ["tidal"])
    assert json.loads(row(conn, "album", album_id)["genres"]) == ["Trance"]


def test_the_list_of_another_source_stays_the_albums(conn):
    album_id, _mine = strange(conn)
    mine = j([{"provider": "deezer", "title": "1998"}])
    conn.execute("UPDATE lib2_albums SET tracklist_json=?, expected_track_count=1 WHERE id=?", (mine, album_id))
    listed(conn, album_id, "deezer", "1998-d", (("1998", 260),), "iamalex", "d")
    hand_back_album(conn, album_id, ["tidal"])
    one = row(conn, "album", album_id)
    assert (one["tracklist_json"], one["tracklist_status"], one["expected_track_count"]) == (mine, "ready", 1)
    assert lists(conn, album_id) == {"deezer"}


def test_a_song_the_strangers_list_does_not_have_stays(conn):
    album_id, _mine = strange(conn)
    track(conn, "iamalex", "1998", "Interlude", owned=False)
    assert hand_back_album(conn, album_id, ["tidal"])["rows"] == 3
    assert songs(conn, album_id) == ["1998", "Interlude"]


def _has_a_file(conn, track_id):
    conn.execute("INSERT INTO lib2_track_files(track_id, path, is_primary) VALUES(?, '/music/remix.flac', 1)", (track_id,))


def _somebody_asked_for_it(conn, track_id):
    conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance)"
                 " VALUES('track', ?, 1, 1, 'user_explicit')", (track_id,))


def _another_source_has_it(conn, track_id):
    conn.execute("UPDATE lib2_tracks SET external_ids=? WHERE id=?", (j({"tidal": "t2", "deezer": "s2"}), track_id))


def _the_media_server_has_it(conn, track_id):
    conn.execute("UPDATE lib2_tracks SET legacy_track_id='77' WHERE id=?", (track_id,))


@pytest.mark.parametrize("why", [_has_a_file, _somebody_asked_for_it, _another_source_has_it, _the_media_server_has_it])
def test_a_song_that_is_more_than_a_line_of_the_list_stays(conn, why):
    album_id, _mine = strange(conn)
    track_id = conn.execute("SELECT id FROM lib2_tracks WHERE title LIKE '%van Dyk%'").fetchone()[0]
    why(conn, track_id)
    assert hand_back_album(conn, album_id, ["tidal"])["rows"] == 2
    assert songs(conn, album_id) == ["1998", "1998 (Paul van Dyk Remix)"]
    assert "tidal" not in ids(conn, "track", track_id)


def test_a_wish_that_only_follows_from_the_album_does_not_keep_a_line(conn):
    album_id, _mine = strange(conn)
    conn.execute("INSERT INTO lib2_monitor_rules(entity_type, entity_id, profile_id, monitored, provenance)"
                 " SELECT 'track', id, 1, 1, 'cascade' FROM lib2_tracks WHERE album_id=?", (album_id,))
    hand_back_album(conn, album_id, ["tidal"])
    assert songs(conn, album_id) == ["1998"]


def _has_an_album(conn, artist_id):
    track(conn, "Binary Finary", "The Lost Tracks", "Anthem")


def _is_followed(conn, artist_id):
    conn.execute("UPDATE lib2_artists SET monitored=1 WHERE id=?", (artist_id,))


@pytest.mark.parametrize("why", [_has_an_album, _is_followed])
def test_the_stranger_stays_an_artist_with_music_or_a_follower(conn, why):
    album_id, mine = strange(conn)
    finary = artist(conn, "Binary Finary")
    why(conn, finary)
    assert hand_back_album(conn, album_id, ["tidal"])["artists"] == 0
    assert row(conn, "artist", finary) and names(conn, "album", album_id) == names(conn, "track", mine) == ["iamalex"]


def test_an_artist_another_source_credits_stays(conn):
    album_id, mine = strange(conn)
    finary = artist(conn, "Binary Finary")
    conn.execute("UPDATE lib2_artists SET external_ids=? WHERE id=?", (j({"deezer": "bf"}), finary))
    conn.executemany("INSERT INTO lib2_provider_credits(entity_type, entity_id, source, position, name, source_artist_id)"
                     " VALUES(?, ?, 'deezer', 1, 'Binary Finary', 'bf')", [("album", album_id), ("track", mine)])
    assert hand_back_album(conn, album_id, ["tidal"])["artists"] == 0
    assert names(conn, "album", album_id) == names(conn, "track", mine) == ["iamalex", "Binary Finary"]


def test_a_compilation_stays_one(conn):
    """the stranger's list says Various Artists as well"""
    album_id, mine = strange(conn, "Various Artists")
    listed(conn, album_id, by="Various Artists")
    hand_back_album(conn, album_id, ["tidal"])
    assert "Various Artists" in names(conn, "album", album_id) and "Various Artists" in names(conn, "track", mine)


def test_a_guest_the_files_name_stays(conn):
    album_id, mine = strange(conn)
    tagged(conn, mine, title="1998", artist="iamalex feat. Binary Finary", isrc=OWN, duration_ms=260000)
    conn.execute("UPDATE lib2_tracks SET track_artist='Binary Finary' WHERE id=?", (mine,))
    hand_back_album(conn, album_id, ["tidal"])
    assert names(conn, "track", mine) == ["iamalex", "Binary Finary"]


def test_a_song_is_never_left_without_an_artist(conn):
    album_id, mine = strange(conn)
    conn.execute("DELETE FROM lib2_track_artists WHERE track_id=? AND artist_id<>?", (mine, artist(conn, "Binary Finary")))
    hand_back_album(conn, album_id, ["tidal"])
    assert names(conn, "track", mine) == ["iamalex"]


def test_an_album_matched_anew_since_only_loses_the_old_list(conn):
    """the stored list belongs to the release before: the match of today isn't in question"""
    album_id, _mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET external_ids=?, release_date='2017-06-02' WHERE id=?",
                 (j({"deezer": "1998-d", "tidal": "999"}), album_id))
    assert hand_back_album(conn, album_id, ["tidal"])["rows"] == 3
    assert ids(conn, "album", album_id)["tidal"] == "999" and lists(conn, album_id) == set()
    assert row(conn, "album", album_id)["release_date"] == "2017-06-02"
    assert set(json.loads(row(conn, "album", album_id)["enrichment"])) == {"tidal", "deezer"}


def test_a_source_nobody_asks_for_songs_can_be_taken_off_too(conn):
    """Discogs knows albums only, and its list gave the songs ids all the same"""
    album_id, mine = strange(conn)
    conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?", (j({"discogs": "r1"}), album_id))
    conn.execute("UPDATE lib2_tracks SET external_ids=? WHERE id=?", (j({"deezer": "s", "discogs": "g3"}), mine))
    listed(conn, album_id, "discogs", "r1", prefix="g")
    hand_back_album(conn, album_id, ["discogs"])
    assert ids(conn, "track", mine) == {"deezer": "s"} and ids(conn, "album", album_id) == {}


# --- a song -------------------------------------------------------------------


def recording(conn, track_id):
    return conn.execute("SELECT rec.* FROM lib2_release_tracks rt JOIN lib2_recordings rec ON rec.id=rt.recording_id"
                        " WHERE rt.track_id=?", (track_id,)).fetchone()


def editions(conn):
    """give every song its recording, as the upgrade did"""
    from core.library2.editions import backfill_editions
    backfill_editions(conn.cursor())


def test_the_files_isrc_wins_and_the_match_it_disproves_goes(conn):
    _album_id, mine = strange(conn)
    editions(conn)
    assert recording(conn, mine)["isrc"] == THEIRS

    assert adopt_track_isrc(conn, mine, "qz-es7-17-00001") is True

    song = row(conn, "track", mine)
    assert (song["isrc"], song["copyright"], ids(conn, "track", mine)) == (OWN, None, {"deezer": "1998-s"})
    assert recording(conn, mine)["isrc"] == OWN
    assert adopt_track_isrc(conn, mine, OWN) is False and adopt_track_isrc(conn, mine, "nonsense") is False


def test_an_empty_isrc_is_filled_and_nothing_else_is_touched(conn):
    _album_id, mine = strange(conn)
    conn.execute("UPDATE lib2_tracks SET isrc=NULL WHERE id=?", (mine,))
    assert adopt_track_isrc(conn, mine, OWN) is True
    assert row(conn, "track", mine)["copyright"] == "1999 Positiva" and ids(conn, "track", mine)["tidal"] == "t3"


def test_a_match_made_by_hand_outlives_its_isrc(conn):
    _album_id, mine = strange(conn)
    record_manual_match(conn, entity_type="lib2_track", entity_id=mine, service="tidal", external_id="t3", actor="admin")
    adopt_track_isrc(conn, mine, OWN)
    assert row(conn, "track", mine)["isrc"] == OWN and ids(conn, "track", mine)["tidal"] == "t3"


def test_a_right_isrc_others_have_stays_theirs(conn):
    """two songs shared one recording because of the stranger's isrc: only the
    one it doesn't belong to moves off it"""
    _album_id, mine = strange(conn)
    right = track(conn, "Binary Finary", "The Lost Tracks", "1998", isrc=THEIRS, duration=226000)
    editions(conn)
    shared = recording(conn, right)["id"]
    assert recording(conn, mine)["id"] == shared
    adopt_track_isrc(conn, mine, OWN)
    assert recording(conn, right)["id"] == shared and recording(conn, right)["isrc"] == THEIRS
    assert recording(conn, mine)["id"] != shared and recording(conn, mine)["isrc"] == OWN


def test_one_recording_can_have_two_isrcs(conn):
    """the other song shares more than the isrc: it is the same recording, and stays it"""
    _album_id, mine = strange(conn)
    right = track(conn, "iamalex", "Best of", "1998", isrc=THEIRS, duration=260000)
    conn.execute("UPDATE lib2_tracks SET musicbrainz_id='mb-1998' WHERE id IN (?,?)", (mine, right))
    editions(conn)
    shared = recording(conn, right)["id"]
    adopt_track_isrc(conn, mine, OWN)
    assert recording(conn, mine)["id"] == recording(conn, right)["id"] == shared


def test_a_song_joins_the_recording_that_has_its_isrc(conn):
    _album_id, mine = strange(conn)
    same = track(conn, "iamalex", "Best of", "1998", isrc=OWN, duration=260000)
    editions(conn)
    old = recording(conn, mine)["id"]
    adopt_track_isrc(conn, mine, OWN)
    assert recording(conn, mine)["id"] == recording(conn, same)["id"]
    assert conn.execute("SELECT 1 FROM lib2_recordings WHERE id=?", (old,)).fetchone() is None


def test_a_strangers_song_goes_with_what_it_said(conn):
    _album_id, mine = strange(conn, own=None)
    conn.execute("UPDATE lib2_tracks SET external_ids=? WHERE id=?", (j({"deezer": "s", "itunes": "i1"}), mine))
    # iTunes says the isrc, the copyright came from somewhere else
    hand_back_song(conn, mine, "itunes", {"id": "i1", "isrc": THEIRS, "copyright": "2001 Other"})
    song = row(conn, "track", mine)
    assert (song["isrc"], song["copyright"], ids(conn, "track", mine)) == (None, "1999 Positiva", {"deezer": "s"})


@pytest.mark.parametrize("service, record, left", [
    # these two were asked by title alone: what the song has is theirs
    ("tidal", None, (None, None)),
    ("qobuz", None, (None, None)),
    ("deezer", None, (THEIRS, "1999 Positiva")),
    ("itunes", {"id": "i1", "isrc": "USUM71700001", "copyright": "1999 Positiva"}, (THEIRS, None)),
])
def test_only_what_a_strangers_song_brought_goes_with_it(conn, service, record, left):
    _album_id, mine = strange(conn, own=None)
    conn.execute("UPDATE lib2_tracks SET external_ids=? WHERE id=?", (j({service: "x"}), mine))
    hand_back_song(conn, mine, service, record)
    song = row(conn, "track", mine)
    assert (song["isrc"], song["copyright"]) == left and ids(conn, "track", mine) == {}


def test_handing_back_commits(tmp_path):
    db = MusicDatabase(str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        album_id, mine = strange(conn)
        conn.commit()
    hand_back(db, "track", mine, "tidal", {"id": "t3", "isrc": THEIRS, "copyright": {"text": "1999 Positiva"}})
    hand_back(db, "album", album_id, "tidal")
    with closing(db._get_connection()) as conn:
        assert songs(conn, album_id) == ["1998"]
        assert (row(conn, "track", mine)["isrc"], row(conn, "track", mine)["copyright"]) == (OWN, None)


# --- a list of songs, asked for anew ------------------------------------------


def _list(service, release, songs, by):
    from core.library2.provider_adapters import TracklistProviderResult, TracklistTrack
    return TracklistProviderResult(service, release, tuple(TracklistTrack.from_item(
        {"id": f"{release}-{place}", "title": title, "duration_ms": seconds * 1000, "track_number": place,
         "artists": [{"name": by}]}, provider=service) for place, (title, seconds) in enumerate(songs, 1)))


@pytest.fixture
def sources(monkeypatch):
    """what each source has under an id, and the plain Deezer search"""
    from core.library2 import provider_adapters as A
    from core.metadata import registry
    has = {"tidal": _list("tidal", "16336474", LIST, "Binary Finary")}
    monkeypatch.setattr(A, "_fetch_direct_album_tracklist", lambda service, _release: has.get(service))
    monkeypatch.setattr(A, "_configured_source_order", lambda: ("tidal", "deezer"))
    monkeypatch.setattr(registry, "get_deezer_client", lambda *_a, **_k: None)
    return has


@pytest.fixture
def no_list_yet(tmp_path):
    """(conn, album): the example without a stored list, matched to the stranger's
    release. a library of its own, the look-up commits"""
    db = MusicDatabase(str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        album_id, _mine = strange(conn)
        hand_back_album(conn, album_id, ["tidal"])
        conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?", (j({"tidal": "16336474"}), album_id))
        yield conn, album_id


def test_an_album_does_not_take_a_strangers_list(no_list_yet, sources):
    """the id came from a title search: its songs would become the album's"""
    from core.library2.completeness import resolve_tracklist
    conn, album_id = no_list_yet
    conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?", (j({"deezer": "d", "tidal": "16336474"}), album_id))
    sources["deezer"] = _list("deezer", "d", (("1998", 260),), "iamalex")

    found = resolve_tracklist(None, conn, album_id)

    assert [(song["title"], song["provider"]) for song in found] == [("1998", "deezer")]
    assert ids(conn, "album", album_id) == {"deezer": "d"} and songs(conn, album_id) == ["1998"]


def test_without_another_source_the_album_has_no_list(no_list_yet, sources):
    from core.library2.completeness import resolve_tracklist
    conn, album_id = no_list_yet
    assert resolve_tracklist(None, conn, album_id) is None
    assert ids(conn, "album", album_id) == {} and songs(conn, album_id) == ["1998"]


def test_a_release_chosen_by_hand_gives_its_list(no_list_yet, sources):
    from core.library2.completeness import resolve_tracklist
    conn, album_id = no_list_yet
    record_manual_match(conn, entity_type="lib2_album", entity_id=album_id, service="tidal", external_id="16336474",
                        actor="admin")
    assert len(resolve_tracklist(None, conn, album_id)) == 4


def test_songs_take_no_ids_from_a_strangers_list(conn, sources):
    from core.library2.track_identity_reconcile import reconcile_album_track_provider_ids
    album_id, mine = strange(conn)
    stats = reconcile_album_track_provider_ids(conn, album_id, provider_results=[
        sources["tidal"], _list("deezer", "1998-d", (("1998", 260),), "iamalex")])
    assert stats["providers"] == 1 and "tidal" not in ids(conn, "track", mine)
    assert "tidal" not in ids(conn, "album", album_id) and songs(conn, album_id) == ["1998"]


def winning_live(ruler):
    """apple's us list of a japanese compilation: english titles, one composer's name left in japanese"""
    from core.library2.provider_adapters import TracklistProviderResult, TracklistTrack
    items = [{"id": f"i{place}", "name": name, "duration_ms": ms, "track_number": place, "disc_number": disc,
              "artists": [{"name": by}], "credited_as": line} for name, ms, disc, place, by, line in (
                  ("Make Debut!", 251000, 1, 1, "康 貞蘭", "Zhenlan Kang"),
                  ("Ruler of Japan", ruler, 2, 14, "Azusa Chiba", "Azusa Chiba & Haruna Kubo"),
                  ("Flower", 230000, 3, 5, "Haruna Kubo", "Haruna Kubo"))]
    return TracklistProviderResult(provider="itunes", provider_entity_id="1813837020", tracks=tuple(
        TracklistTrack.from_item(item, provider="itunes") for item in items))


@pytest.mark.parametrize("ruler, stays", [(298347, True), (211000, False)])
def test_a_translated_release_keeps_its_match_and_cover(conn, caplog, monkeypatch, ruler, stays):
    """#3209: six seconds after the import the right release was taken for a stranger's"""
    from core.library2 import track_identity_reconcile as R
    said = []
    monkeypatch.setattr(R.logger, "info", lambda text, *values: said.append(text % values))
    mine = track(conn, "Various Artists", "WINNING LIVE 17", "日本総大将", track_number=14, disc_number=2,
                 duration=298346, credit="千葉 梓; 久保早瑠菜", album_cols={
                     "external_ids": j({"itunes": "1813837020"}), "image_url": "https://mzstatic/cover.jpg",
                     "genres": j(["Anime"]), "genres_source": "itunes",
                     "enrichment": j({"itunes": {"image_url": "https://mzstatic/cover.jpg", "genres": ["Anime"]}})})
    tagged(conn, mine, title="日本総大将", artist="千葉 梓; 久保早瑠菜", duration_ms=298346, track_number=14, disc_number=2)
    album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (mine,)).fetchone()[0]
    R.reconcile_album_track_provider_ids(conn, album_id, provider_results=[winning_live(ruler)])
    now = row(conn, "album", album_id)
    assert ("itunes" in ids(conn, "album", album_id)) is stays
    assert (now["image_url"] == "https://mzstatic/cover.jpg") is stays
    assert (json.loads(now["genres"]) == ["Anime"]) is stays
    # and when one does go, the log says so
    assert bool(said) is not stays and all("itunes" in line and f"#{album_id}" in line for line in said)


# --- once, for a library an older SoulSync filled -----------------------------


def right(conn):
    """an album on its own release"""
    song = track(conn, "Rone", "Tohu Bohu", "Bora", isrc="FRP8H1200010", duration=200000,
                 album_cols={"external_ids": j({"tidal": "r1"})}, external_ids=j({"tidal": "b1"}))
    tagged(conn, song, title="Bora", artist="Rone", isrc="FRP8H1200010", duration_ms=200000)
    album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (song,)).fetchone()[0]
    listed(conn, album_id, release="r1", songs=(("Bora", 200),), by="Rone", prefix="b")
    return album_id


def test_strangers_releases_go_and_the_rest_stays(conn):
    album_id, _mine = strange(conn)
    fine = right(conn)

    stats = M.hand_back_releases(conn)

    assert stats == {"releases": 1, "songs": 1, "rows": 3, "artists": 1, "albums": [album_id], "stopped": False}
    assert songs(conn, album_id) == ["1998"] and ids(conn, "album", fine) == {"tidal": "r1"}
    assert M.hand_back_releases(conn)["releases"] == 0


@pytest.mark.parametrize("by, gone", [("iamalex", 0), ("Binary Finary", 1)])
def test_the_credit_a_source_gave_the_release_counts(conn, by, gone):
    """the list itself names nobody: who the release is by was stored beside it"""
    album_id, _mine = strange(conn)
    listed(conn, album_id, by="")
    assert M.hand_back_releases(conn)["releases"] == 0          # nobody named: no verdict
    record_provider_snapshot(conn, provider="tidal", entity_type="album", entity_id=album_id, scope="release_credit",
                             provider_entity_id="16336474", parser_version="1", is_complete=True,
                             payload={"artists": [by]})
    assert M.hand_back_releases(conn)["releases"] == gone


def _by_hand(conn, album_id):
    record_manual_match(conn, entity_type="lib2_album", entity_id=album_id, service="tidal", external_id="16336474",
                        actor="admin")


def _by_hand_and_older(conn, album_id):
    """recorded under the id the album had before the library was rebuilt"""
    conn.execute("UPDATE lib2_albums SET legacy_album_id=55 WHERE id=?", (album_id,))
    record_manual_match(conn, entity_type="album", entity_id=55, service="tidal", external_id="16336474", actor="admin")


def _pinned(conn, album_id):
    conn.execute("UPDATE lib2_albums SET canonical_locked=1, canonical_source='tidal', canonical_album_id='16336474'"
                 " WHERE id=?", (album_id,))


def _pinned_and_older(conn, album_id):
    """no record of who matched what: the pin still counts"""
    _pinned(conn, album_id)
    conn.execute("DROP TABLE metadata_match_provenance")


def _locked(conn, album_id):
    locks.set_lock(conn, "album", album_id, ["match"])
    locks.invalidate()


@pytest.mark.parametrize("why", [_by_hand, _by_hand_and_older, _pinned, _pinned_and_older, _locked])
def test_a_release_somebody_chose_stays(conn, why):
    album_id, _mine = strange(conn)
    why(conn, album_id)
    assert M.hand_back_releases(conn)["albums"] == []
    assert ids(conn, "album", album_id)["tidal"] == "16336474" and len(songs(conn, album_id)) == 4


def test_a_match_only_labelled_by_hand_goes(conn):
    """every match a worker made was recorded as "manual" for a while"""
    album_id, _mine = strange(conn)
    record_manual_match(conn, entity_type="lib2_album", entity_id=album_id, service="tidal", external_id="16336474",
                        actor="native_enrichment")
    assert M.hand_back_releases(conn)["albums"] == [album_id]
    other, _song = strange(conn, "Alex", "1998 again")
    record_automatic_match(conn, entity_type="lib2_album", entity_id=other, service="tidal", external_id="16336474")
    assert M.hand_back_releases(conn)["albums"] == [other]


def test_songs_on_disk_take_the_isrc_of_their_file(conn, monkeypatch):
    monkeypatch.setattr(M, "PAGE", 2)
    _album_id, mine = strange(conn)
    fine = right(conn)
    untagged = track(conn, "Rone", "Creatures", "Freaks", isrc="FRP8H1500001")
    more = [strange(conn, f"Alex {n}", f"1998 {n}")[1] for n in range(3)]
    for track_id in more:
        conn.execute("UPDATE lib2_tracks SET external_ids='{}', isrc=? WHERE id=?", (THEIRS, track_id))

    assert M.take_isrcs_from_files(conn) == {"isrcs": 4, "albums": [], "stopped": False}

    assert [row(conn, "track", one)["isrc"] for one in (mine, *more)] == [OWN] * 4
    assert row(conn, "track", untagged)["isrc"] == "FRP8H1500001"
    assert [r[0] for r in conn.execute("SELECT isrc FROM lib2_tracks WHERE album_id=?", (fine,))] == ["FRP8H1200010"]
    assert M.take_isrcs_from_files(conn)["isrcs"] == 0


@pytest.mark.parametrize("plays, isrc", [("/music/iamalex/1998/1.flac", OWN), ("/music/other.mp3", "USUM71700001")])
def test_the_isrc_is_that_of_the_file_it_plays(conn, plays, isrc):
    """a song with two files, tagged as two recordings"""
    _album_id, mine = strange(conn)
    conn.execute("INSERT INTO lib2_track_files(track_id, path, tags_json) VALUES(?, '/music/other.mp3', ?)",
                 (mine, json.dumps({"isrc": "USUM71700001"})))
    conn.execute("UPDATE lib2_track_files SET is_primary=(path=?)", (plays,))
    assert [r[0] for r in conn.execute("SELECT path FROM lib2_track_files WHERE is_primary=1")] == [plays]
    M.take_isrcs_from_files(conn)
    assert row(conn, "track", mine)["isrc"] == isrc


MARKS = ("strangers_releases_v2", "isrcs_from_files_v2")


@pytest.fixture
def older(tmp_path):
    """a library both repairs still have to run on"""
    db = MusicDatabase(str(tmp_path / "music.db"))
    with closing(db._get_connection()) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS lib2_upgrade_repairs"
                     " (name TEXT PRIMARY KEY, applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
        conn.execute("DELETE FROM lib2_upgrade_repairs WHERE name IN (?, ?)", MARKS)
        yield conn


def done(conn):
    return {name for (name,) in conn.execute("SELECT name FROM lib2_upgrade_repairs")} & set(MARKS)


def test_a_start_does_it_once(older):
    album_id, mine = strange(older)
    older.commit()

    S.run_library_v2_backfills(older, commit=True, should_stop=lambda: True)
    assert not done(older) and len(songs(older, album_id)) == 4

    S.run_library_v2_backfills(older, commit=True)
    assert done(older) == set(MARKS) and not older.in_transaction
    assert songs(older, album_id) == ["1998"] and row(older, "track", mine)["isrc"] == OWN
    # whose album it is is looked at again: it lost an artist
    assert (album_id,) in [tuple(r) for r in older.execute("SELECT album_id FROM lib2_release_rehome_held")]

    later, _song = strange(older, "Alex", "1998 again")
    older.commit()
    S.run_library_v2_backfills(older, commit=True)
    assert len(songs(older, later)) == 4


def test_one_that_never_got_to_write_runs_again_at_the_next_start(older, tmp_path, monkeypatch):
    album_id, _mine = strange(older)
    older.commit()
    real = M.hand_back_releases

    def while_somebody_writes(conn, **kwargs):
        with closing(sqlite3.connect(str(tmp_path / "music.db"))) as other:
            other.execute("BEGIN IMMEDIATE")
            conn.execute("PRAGMA busy_timeout=20")
            return real(conn, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(M, "hand_back_releases", while_somebody_writes)
        S.run_library_v2_backfills(older, commit=True)
    assert done(older) == {"isrcs_from_files_v2"} and len(songs(older, album_id)) == 4
    S.run_library_v2_backfills(older, commit=True)
    assert done(older) == set(MARKS) and songs(older, album_id) == ["1998"]


@pytest.mark.parametrize("repair, what", [(M.hand_back_releases, "releases"), (M.take_isrcs_from_files, "isrcs")])
def test_one_cut_short_goes_on_where_it_was(older, monkeypatch, repair, what):
    monkeypatch.setattr(M, "BATCH", 1)
    for n in range(4):
        strange(older, f"Alex {n}", f"1998 {n}")
    older.commit()
    asked = []

    def stop():
        asked.append(1)
        return len(asked) > (6 if what == "releases" else 1)

    monkeypatch.setattr(M, "PAGE", 2)
    first = repair(older, should_stop=stop, commit=older.commit)
    assert first["stopped"] and 0 < first[what] < 4
    older.rollback()                                            # a killed server: what it did is stored
    second = repair(older, commit=older.commit)
    assert not second["stopped"] and first[what] + second[what] == 4
    assert not older.in_transaction
