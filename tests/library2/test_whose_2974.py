"""#2974: whose album or song is it that a source found by its title? The cases
are real ones: iamalex' "1998" had the release of Binary Finary."""

from __future__ import annotations

import json
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2.importer import dedup_title_key
from core.library2.ours import Ours, read, song_of
from core.library2.whose import (
    NAMED, OTHER, SAME, UNKNOWN, HeldAlbum, HeldSong, Song, held_album, held_song, whose_album, whose_song,
)
from database.music_database import MusicDatabase
from tests import lib2_seed

ISRC, ANOTHER = "QZES71700001", "NLB639900012"


def song(title, seconds, place=1):
    return Song(dedup_title_key(title), int(seconds * 1000), (1, place))


def ours(artist="iamalex", title="1998", songs=(("1998", 260),), guests=(), ids=None):
    return HeldAlbum((artist,) if artist else (), tuple(guests), ids or {}, dedup_title_key(title),
                     tuple(song(*one, place) for place, one in enumerate(songs, 1)))


def theirs(*songs, artist=None):
    return [{"title": title, "duration_ms": int(seconds * 1000), "track_number": place, "disc_number": 1,
             "artists": [artist] if artist else []} for place, (title, seconds) in enumerate(songs, 1)]


BINARY_FINARY = theirs(("1998 (Original Mix)", 421), ("1998 (Paul van Dyk Remix)", 503), ("1998", 226),
                       artist="Binary Finary")
EP = (("Prologue", 61), ("Ember", 214), ("Afterglow", 187), ("Drift", 243))


@pytest.mark.parametrize("held, artists, tracks, said", [
    # who it names
    (ours(), ["iamalex"], None, SAME),
    (ours(), ["IAMALEX", "Somebody Else"], None, SAME),
    (ours("The Beatles"), ["Beatles"], None, SAME),
    (ours("Kino"), ["Кино"], None, SAME),
    (ours(), ["Binary Finary feat. iamalex"], None, SAME),
    (ours("Nico & Vinz"), ["Nico", "Vinz"], None, SAME),
    (ours(ids={"tidal": frozenset({"7"})}), [{"id": 7, "name": "Alexander"}], None, SAME),
    (ours("Fela Kuti"), ["Fela Kuti Africa 70"], None, SAME),
    (ours(), [{"id": "9", "name": "Binary Finary"}], None, NAMED),
    # one half of a duo may be either (#2456), nobody named tells nothing
    (ours("Fred V & Grafix"), ["Fred V"], None, UNKNOWN),
    (ours(), [], None, UNKNOWN),
    (ours("東京事変"), ["Tokyo Incidents"], None, UNKNOWN),
    # what is on it
    (ours(), ["Binary Finary"], BINARY_FINARY, OTHER),
    (ours(), [], BINARY_FINARY, OTHER),
    (ours("Gustavo Santaolalla", "Babel"), ["Various Artists"],
     theirs(("Iguazu", 200)) + theirs(("Deportation", 190), artist="Gustavo Santaolalla"), SAME),
    # its songs are ours: the artist only goes by another name there
    (ours("Ye", "EP", EP), ["Kanye West"], theirs(*EP), SAME),
    (ours("Ye", "EP", EP), ["Kanye West"], theirs(*EP[:2], ("Another", 100), ("One More", 90)), SAME),
    (ours("Ye", "EP", EP), ["Kanye West"], theirs(EP[0], ("Another", 100), ("One More", 90)), OTHER),
    # titles written another way, at the same places and as long
    (ours("Молчат Дома", "Этажи", EP), ["Someone"], theirs(("A", 61), ("B", 214), ("C", 187), ("D", 243)), SAME),
    # a lone title track is found by its title: a cover of it is about as long
    (ours(), ["Binary Finary"], theirs(("1998", 262)), OTHER),
    (ours(), ["Binary Finary"], theirs(("1998", 260.6)), SAME),
    # nothing to compare: no verdict that takes a match away
    (ours(), ["Binary Finary"], [], NAMED),
    (ours(songs=(("1998", 0),)), ["Binary Finary"], BINARY_FINARY, NAMED),
    (ours(songs=()), ["Binary Finary"], BINARY_FINARY, NAMED),
    # somebody the album's songs name, and nobody else to go by
    (ours(guests=["Binary Finary"]), ["Binary Finary"], BINARY_FINARY, NAMED),
    (ours(guests=["Binary Finary"], songs=()), ["Binary Finary"], None, SAME),
    # a compilation can be anybody's at the source
    (ours(None, "Now 98", EP), ["Various Artists"], None, UNKNOWN),
    (ours(None, "Now 98", EP), ["EMI"], None, UNKNOWN),
    (ours(None, "Now 98", EP), ["EMI"], theirs(*EP), SAME),
    (ours(None, "Now 98", EP), ["EMI"], theirs(("Other", 100), ("Songs", 90)), OTHER),
    (ours(None, "Now 98", ()), ["Various Artists"], None, SAME),
])
def test_whose_album(held, artists, tracks, said):
    assert whose_album(held, "tidal", artists, tracks) == said


# #3209: a japanese compilation in the us store. the titles are translated, one composer's name isn't,
# and of the 81 songs one is on disk
def winning_live(ruler=298.347, by="Azusa Chiba", line="Azusa Chiba & Haruna Kubo", title="Ruler of Japan"):
    songs = theirs(("Make Debut!", 251), ("Dream Gate", 240), artist="康 貞蘭") + theirs(
        ("Flower", 230), ("Wind", 222), ("Snow", 260), artist="Haruna Kubo")
    for place, one in enumerate(songs, 1):
        one["track_number"] = place
    return songs + [{"title": title, "duration_ms": int(ruler * 1000), "disc_number": 2, "track_number": 14,
                     "artists": [by], "credited_as": line}]


def one_of_81(seconds=298.346, guests=("千葉 梓", "久保早瑠菜"), title="日本総大将", place=(2, 14)):
    return HeldAlbum((), tuple(guests), {}, dedup_title_key("WINNING LIVE 17"),
                     (Song(dedup_title_key(title), int(seconds * 1000), place),))


@pytest.mark.parametrize("held, tracks, said", [
    (one_of_81(), winning_live(), SAME),
    # as an answer kept from before has it: one name per song
    (one_of_81(), winning_live(line=None), SAME),
    # the japanese store
    (one_of_81(), winning_live(title="日本総大将", by="千葉 梓", line="千葉 梓 & 久保早瑠菜"), SAME),
    # as long by three seconds' measure only: it may be, so nothing is taken off and nothing is matched
    (one_of_81(seconds=296.5), winning_live(), NAMED),
    # another length, another place, or a title that can be read: that is another song
    (one_of_81(seconds=250), winning_live(), OTHER),
    (one_of_81(place=(1, 3)), winning_live(), OTHER),
    (one_of_81(title="Somebody's Anthem", guests=("Nobody Here",)), winning_live(), OTHER),
    # somebody we can read is credited with the song at that place
    (one_of_81(), winning_live(by="山田 太郎", line=None), NAMED),
    # no length to go by: nothing says no
    (one_of_81(seconds=0), winning_live(), NAMED),
    # the other way round: romanized here, written out there
    (HeldAlbum((), ("Azusa Chiba",), {}, "x", (Song(dedup_title_key("Nihon Sou Taishou"), 298346, (2, 14)),)),
     winning_live(title="日本総大将", by="千葉 梓", line=None), SAME),
    # both songs of a single have to be there, and a release of one song has no place to speak of
    (HeldAlbum(("宇多田",), (), {}, "x", (Song(dedup_title_key("光"), 300000, (1, 1)),
                                          Song(dedup_title_key("初恋"), 280000, (1, 2)))),
     theirs(("Simple", 300), ("First Love", 250), artist="Somebody Else"), UNKNOWN),
    (HeldAlbum(("宇多田",), (), {}, "x", (Song(dedup_title_key("光"), 300000, (1, 1)),)),
     theirs(("Simple", 300), artist="Somebody Else"), UNKNOWN),
    (HeldAlbum(("宇多田",), (), {}, "x", (Song(dedup_title_key("光"), 300000, (1, 1)),
                                          Song(dedup_title_key("初恋"), 280000, (1, 2)))),
     theirs(("Simple", 300), ("First Love", 280.4), artist="Somebody Else"), SAME),
])
def test_a_translated_title_is_read_by_its_place_and_length(held, tracks, said):
    assert whose_album(held, "itunes", ["Various Artists"] if not held.names else [], tracks) == said


def test_the_songs_own_line_names_the_second_artist():
    held = HeldAlbum(("Haruna Kubo",), (), {}, "x", (song("Kept", 200),))
    tracks = theirs(("Ruler of Japan", 298), ("Flower", 230), artist="Azusa Chiba")
    assert whose_album(held, "itunes", [], tracks) == OTHER
    tracks[0]["credited_as"] = "Azusa Chiba & Haruna Kubo"
    assert whose_album(held, "itunes", [], tracks) == SAME
    assert song_of(tracks[0])["credited_as"] == "Azusa Chiba & Haruna Kubo"


def held(artist="iamalex", code=ISRC, seconds=260, ids=None):
    return HeldSong((artist,), ids or {}, frozenset({code} if code else ()), int(seconds * 1000))


@pytest.mark.parametrize("song_, artists, code, seconds, said", [
    (held(), ["iamalex"], ANOTHER, 226, SAME),
    (held(ids={"tidal": frozenset({"7"})}), [{"id": "7", "name": "Alex"}], None, 0, SAME),
    (held(), ["Binary Finary"], ANOTHER, 260, OTHER),
    # the file's own isrc is the song, unless its length says it isn't
    (held(), ["Binary Finary"], ISRC, 261, SAME),
    (held(), ["Binary Finary"], ISRC, 0, SAME),
    (held(), ["Binary Finary"], ISRC, 226, OTHER),
    # nobody named: only as long as ours
    (held(), [], None, 261, SAME),
    (held(), [], None, 226, UNKNOWN),
    (held(), [], None, 0, UNKNOWN),
    (held("Fred V & Grafix"), ["Fred V", "Andromedik"], None, 226, UNKNOWN),
])
def test_whose_song(song_, artists, code, seconds, said):
    assert whose_song(song_, "tidal", artists, code, seconds * 1000) == said


# --- what the library holds ---------------------------------------------------


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    return MusicDatabase(str(tmp_path_factory.mktemp("whose") / "music.db"))


@pytest.fixture
def db(database):
    """one library for the file, emptied after every test"""
    yield database
    with closing(database._get_connection()) as conn:
        for table in ("lib2_track_files", "lib2_track_artists", "lib2_tracks", "lib2_albums", "lib2_artists"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()


def seed(db, by="iamalex", title="1998", songs=(("1998", 260),), release=None, **tags):
    """(album id, song ids), the files tagged with ``tags``"""
    with closing(db._get_connection()) as conn:
        ids = [lib2_seed.track(conn, by, title, name, track_number=place, disc_number=1, duration=seconds * 1000)
               for place, (name, seconds) in enumerate(songs, 1)]
        for place, ((name, seconds), track_id) in enumerate(zip(songs, ids, strict=True), 1):
            conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE track_id=?", (json.dumps(
                {"title": name, "artist": by, "duration_ms": seconds * 1000, "track_number": place, **tags}),
                track_id))
        album_id = conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (ids[0],)).fetchone()[0]
        if release:
            conn.execute("UPDATE lib2_albums SET external_ids=? WHERE id=?", (json.dumps(release), album_id))
        conn.commit()
    return album_id, ids


def test_a_file_tells_more_than_the_row(db):
    """the row's length, place and isrc may have come with somebody else's match"""
    album_id, (track_id,) = seed(db, isrc=ISRC)
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET duration=226000, track_number=5, isrc=? WHERE id=?", (ANOTHER, track_id))
        album, one = held_album(conn, album_id), held_song(conn, track_id)
        assert (album.names, album.songs) == (("iamalex",), (Song("1998", 260000, (1, 1)),))
        assert (one.names, one.codes, one.length) == (("iamalex",), frozenset({ISRC}), 260000)


def test_a_file_without_an_isrc_leaves_the_rows_out(db):
    _album_id, (track_id,) = seed(db)
    with closing(db._get_connection()) as conn:
        conn.execute("UPDATE lib2_tracks SET isrc=? WHERE id=?", (ANOTHER, track_id))
        assert held_song(conn, track_id).codes == frozenset()
        conn.execute("DELETE FROM lib2_track_files WHERE track_id=?", (track_id,))
        assert held_song(conn, track_id).codes == frozenset({ANOTHER})


def test_only_songs_on_disk_are_held(db):
    """the rows a stranger's list put on the album say nothing about it"""
    album_id, _ids = seed(db)
    with closing(db._get_connection()) as conn:
        lib2_seed.track(conn, "iamalex", "1998", "1998 (Paul van Dyk Remix)", owned=False, duration=503000)
        assert [one.title_key for one in held_album(conn, album_id).songs] == ["1998"]


def test_the_files_name_the_guests_and_nobody_is_various(db):
    album_id, _ids = seed(db, "Various Artists", "Now 98", EP, artist="Aqua")
    with closing(db._get_connection()) as conn:
        album = held_album(conn, album_id)
        assert album.names == () and album.guests == ("Aqua",)
        assert held_album(conn, 0) is None and held_song(conn, 0) is None


# --- the one among a source's answers -----------------------------------------


def tidal(track_id, title, artist, seconds, isrc=None, **more):
    return {"id": track_id, "title": title, "duration": f"PT{seconds // 60}M{seconds % 60}S", "isrc": isrc,
            "artists": [{"id": f"a{track_id}", "name": artist}], **more}


@pytest.mark.parametrize("record, hit", [
    ({"id": "1", "title": "1998", "version": "Radio Edit", "duration": "PT1H3M36.5S", "isrc": "nl-b63-99-00012",
      "artists": [{"id": "9", "name": "Binary Finary"}]},
     ("1998 (Radio Edit)", [{"id": "9", "name": "Binary Finary"}], ANOTHER, 3816500)),
    ({"id": 1, "title": "1998 (Live)", "version": "Live", "duration": 226, "performer": {"id": 9, "name": "Finary"},
      "isrc": {"value": ANOTHER}}, ("1998 (Live)", [{"id": 9, "name": "Finary"}], ANOTHER, 226000)),
    ({"id": 1, "title": "1998", "duration": 226, "artist": {"id": 9, "name": "Finary"},
      "contributors": [{"id": 9, "name": "Finary"}, {"id": 8, "name": "iamalex"}]},
     ("1998", [{"id": 9, "name": "Finary"}, {"id": 8, "name": "iamalex"}, {"id": 9, "name": "Finary"}], None, 226000)),
    (SimpleNamespace(id="1", name="1998", artists=["Finary", "iamalex"], duration_ms=226000,
                     external_ids={"isrc": ANOTHER}), ("1998", ["Finary", "iamalex"], ANOTHER, 226000)),
    (SimpleNamespace(id="1", name="1998", artists=["Finary"], artist_ids=["9"], duration_ms=0),
     ("1998", [{"id": "9", "name": "Finary"}], None, 0)),
    ({}, ("", [], None, 0)),
])
def test_every_sources_record_is_read(record, hit):
    got = read(record)
    assert (got.title, list(got.artists), got.code, got.length) == hit


def _any(_title):
    return True


def pick(db, title, found, songs=None, fits=_any, **how):
    album_id, (track_id, *_rest) = seed(db, **how)
    asked = []

    def its_songs(release):
        asked.append(release)
        return (songs or {}).get(release)

    gate = Ours.song(db, track_id, "tidal") if songs is None else Ours.album(db, album_id, "tidal", songs=its_songs)
    got = gate.pick(title, found, fits)
    return got and got["id"], asked


def test_somebody_elses_first_hit_is_passed_over(db):
    assert pick(db, "1998", [tidal("1", "1998", "Binary Finary", 226), tidal("2", "1998", "iamalex", 260)])[0] == "2"


def test_no_match_is_better_than_a_strangers(db):
    assert pick(db, "1998", [tidal("1", "1998", "Binary Finary", 226)])[0] is None


@pytest.mark.parametrize("title", ["1998 (Live)", "1998 (Slowed)", "1998 (Somebody Remix)"])
def test_another_version_is_not_the_song(db, title):
    assert pick(db, "1998", [tidal("1", title, "iamalex", 260)])[0] is None


def test_a_song_of_another_length_is_not_the_song(db):
    assert pick(db, "1998", [tidal("1", "1998", "iamalex", 421), tidal("2", "1998", "iamalex", 259)])[0] == "2"
    assert pick(db, "1998", [tidal("1", "1998", "iamalex", 421)])[0] is None


def test_the_files_isrc_comes_first_and_needs_no_title(db):
    found = [tidal("1", "1998", "iamalex", 260), tidal("2", "Nineteen Ninety-Eight", "Alex", 260, ISRC)]
    assert pick(db, "1998", found, fits=lambda title: title == "1998", isrc=ISRC)[0] == "2"


def test_nothing_is_picked_for_a_row_that_is_gone(db):
    """a merge or a clean-up while the worker waited for its answer"""
    assert Ours.album(db, 0, "tidal").pick("1998", [tidal("1", "1998", "iamalex", 260)], _any) is None
    assert Ours.song(db, 0, "tidal").pick("1998", [tidal("1", "1998", "iamalex", 260)], _any) is None


def test_a_release_that_does_not_tell_is_asked_for_its_songs(db):
    """two of them at most: a search has ten"""
    found = [{"id": str(n), "title": "1998"} for n in range(1, 6)]
    songs = {"1": [tidal("x", "1998", "", 226)], "2": [tidal("y", "1998", "", 260)]}
    assert pick(db, "1998", found, songs) == ("2", ["1", "2"])
    assert pick(db, "1998", found, {"3": songs["2"]}) == (None, ["1", "2"])


def test_a_live_album_only_when_its_songs_are_ours(db):
    found = [{"id": "1", "title": "1998 (Live)", "artists": [{"name": "iamalex"}]}]
    assert pick(db, "1998", found, {"1": [tidal("x", "1998", "iamalex", 300)]})[0] is None
    assert pick(db, "1998", found, {"1": [tidal("y", "1998", "iamalex", 260)]})[0] == "1"


def test_the_right_edition_of_one_name_wins(db):
    found = [{"id": "1", "title": "Oxygen (Deluxe)", "artists": [{"name": "iamalex"}]},
             {"id": "2", "title": "Oxygen", "artists": [{"name": "iamalex"}]}]
    assert pick(db, "Oxygen", found, {})[0] == "2"


def test_a_stored_release_is_judged_by_its_songs(db):
    album_id, _ids = seed(db)
    stored = {"id": "16336474", "title": "1998", "artists": [{"id": "9", "name": "Binary Finary"}]}

    def refuses(songs):
        return Ours.album(db, album_id, "tidal", songs=lambda _id: songs).refuses(stored)

    assert refuses([tidal("1", "1998", "Binary Finary", 226)])
    assert not refuses([tidal("1", "1998", "Alex", 260)])       # it is ours, under another name
    assert not refuses(None)                                    # they can't be had: no verdict
    assert not Ours.album(db, album_id, "tidal", songs=lambda _id: pytest.fail("its artist says it")).refuses(
        {**stored, "artists": [{"id": "1", "name": "iamalex"}]})


def test_a_song_on_its_albums_own_release_stays_whoever_sings_it(db):
    """a guest's song on the album, credited to the guest alone"""
    _album_id, (first, *_rest) = seed(db, "Ye", "EP", EP, release={"tidal": "55"})
    guest = tidal("1", "Prologue", "Some Choir", 61)
    release = [guest, *(tidal(str(n), title, "Kanye West", seconds) for n, (title, seconds) in enumerate(EP[1:], 2))]

    def refuses(songs):
        return Ours.song(db, first, "tidal", songs=lambda album: songs if album == "55" else None).refuses(guest)

    assert not refuses(release)
    assert refuses(release[1:])                                 # not on it
    assert refuses([guest, tidal("2", "Another", "Some Choir", 100)])   # the release itself isn't ours


# --- a song on the release its album is matched to ----------------------------

ALADDIN = [("Prince Ali", 170, "Robin Williams"), ("A Whole New World (Remastered 2022)", 160, "Brad Kane"),
           ("A Whole New World (Reprise)", 90, "Brad Kane"), ("Friend Like Me (Live)", 146, "Robin Williams"),
           ("Friend Like Me", 146, "Robin Williams")]


def on_album(db, title, seconds=0, place=1, release=ALADDIN, artist="Various Artists", fits=None):
    songs = [{"id": n, "title": name, "duration": length, "track_position": n, "artist": {"id": n, "name": singer}}
             for n, (name, length, singer) in enumerate(release, 1)]
    with closing(db._get_connection()) as conn:
        track_id = lib2_seed.track(conn, artist, "Aladdin", title, track_number=place, duration=seconds * 1000,
                                   album_cols={"external_ids": json.dumps({"deezer": "356502127"})})
        conn.commit()
    asked = []
    gate = Ours.song(db, track_id, "deezer", songs=lambda album: asked.append(album) or songs)
    got = gate.on_its_album(title, fits or (lambda name: title.casefold() in name.casefold()))
    assert asked == ["356502127"]                               # once, however often it is needed
    return got and got["id"]


def test_the_song_is_found_on_its_album(db):
    """a soundtrack's songs are credited to Various Artists, and Deezer's search
    leaves some songs out"""
    assert on_album(db, "Prince Ali", 170) == 1
    assert on_album(db, "A Whole New World", 160, 2) == 2       # remastered is the same song, a reprise isn't
    assert on_album(db, "Friend Like Me", 146, 5) == 5          # nor is the live one
    assert on_album(db, "Not On It", 100) is None


def test_the_place_breaks_a_tie(db):
    twice = [("Intro", 60, "Alan Menken"), ("Prince Ali", 170, "Robin Williams"), ("Intro", 60, "Alan Menken")]
    assert on_album(db, "Intro", 60, 3, twice) == 3


def test_part_two_is_not_part_one(db):
    """nearly the same title counts only as long as ours"""
    parts = [("Proud Family Part II", 200, "Alan Menken")]
    assert on_album(db, "Proud Family Part I", 170, 7, parts, fits=_any) is None
    assert on_album(db, "Proud Family Part 2", 200, 1, parts, fits=_any) == 1


def test_nothing_is_taken_from_a_strangers_album(db):
    """the album itself is matched to somebody else's: a song there isn't ours"""
    strangers = [("Prince Ali", 100, "Somebody"), ("Another", 100, "Somebody")]
    assert on_album(db, "Prince Ali", 170, 1, strangers, artist="Alan Menken") is None


def test_an_unmatched_album_is_not_asked(db):
    _album_id, (track_id,) = seed(db)
    gate = Ours.song(db, track_id, "deezer", songs=lambda _album: pytest.fail("no release to ask for"))
    assert gate.on_its_album("1998", _any) is None and gate.its_album()[1] is None
