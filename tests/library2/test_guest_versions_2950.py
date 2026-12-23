"""An album that has a song twice, once with a guest (#2949, #2950).

The track lists are the real ones: Woodkid's Death Stranding 2 soundtrack
(tracks 1 and 13 are both 279 s) and AURORA's deluxe album (tracks 5 and 21).
Everywhere else a "(feat. X)" stays what it was: one more way to write a song.
"""

from __future__ import annotations

import json
from collections import Counter
from contextlib import closing
from types import SimpleNamespace

import pytest

from core.library2 import autolink
from core.library2.guest_versions import album_has_both, differ_by_guest, guests, other_versions
from tests.lib2_seed import track
from tests.library2.test_native_duplicate_review import copy, library, review  # noqa: F401 - fixture

WILDER, ELLE = "To the Wilder", "To the Wilder feat. Elle Fanning"
WOODKID = [(1, WILDER), (2, "Minus Sixty One"), (13, ELLE),
           (15, "To the Wilder (Piano Version)"), (16, "To the Wilder (Instrumental)")]
SKIN, GAKKO = "Some Type Of Skin", "Some Type Of Skin (feat. ATARASHII GAKKO!)"
AURORA = [(5, SKIN), (6, "The Essence"), (21, GAKKO)]


def tracklist(conn, album_id, entries):
    conn.execute("UPDATE lib2_albums SET tracklist_json=? WHERE id=?", (json.dumps(
        [{"track_number": n, "disc_number": 1, "title": t} for n, t in entries]), album_id))


def album_of(conn, track_id):
    return conn.execute("SELECT album_id FROM lib2_tracks WHERE id=?", (track_id,)).fetchone()[0]


@pytest.fixture
def conn(library):  # noqa: F811
    with closing(library[0]._get_connection()) as c:
        yield c


def test_the_guests_a_title_names():
    assert guests(ELLE) == guests("To the Wilder (feat. Elle Fanning)") != frozenset()
    assert guests(WILDER) == frozenset()
    assert differ_by_guest(WILDER, ELLE)
    assert not differ_by_guest(ELLE, "To the Wilder [ft. Elle Fanning]")
    assert not differ_by_guest("One Dance (feat. Wizkid & Kyla)", "One Dance (feat. Wizkid)")
    assert not differ_by_guest(WILDER, "Another Song (feat. Elle Fanning)")


def test_only_an_album_that_lists_both_has_both(conn):
    tid = track(conn, "Woodkid", "OST", WILDER, owned=False, track_number=1)
    album = album_of(conn, tid)
    assert not album_has_both(conn, album, WILDER, ELLE)
    tracklist(conn, album, WOODKID)
    assert album_has_both(conn, album, WILDER, ELLE)
    # the provider writes the guest, the row doesn't: one song, one slot
    tracklist(conn, album, [(1, ELLE), (2, "Minus Sixty One")])
    assert not album_has_both(conn, album, WILDER, ELLE)


def test_rows_prove_it_only_from_two_places(conn):
    first = track(conn, "Woodkid", "OST", WILDER, owned=False, track_number=1)
    second = track(conn, "Woodkid", "OST", ELLE, owned=False, track_number=1)
    album = album_of(conn, first)
    assert album_of(conn, second) == album
    assert not album_has_both(conn, album, WILDER, ELLE)
    conn.execute("UPDATE lib2_tracks SET track_number=13 WHERE id=?", (second,))
    assert album_has_both(conn, album, WILDER, ELLE)


@pytest.mark.parametrize("entries,plain,featured", [(WOODKID, WILDER, ELLE), (AURORA, SKIN, GAKKO)])
@pytest.mark.parametrize("known", ["tracklist", "ids", "file"])
def test_the_guest_version_gets_its_own_track(conn, entries, plain, featured, known):
    numbers = {t: n for n, t in entries}
    first = track(conn, "Act", "OST", plain, owned=known == "file", track_number=numbers[plain])
    album = album_of(conn, first)
    artist = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]
    ids = {}
    if known == "tracklist":
        tracklist(conn, album, entries)
    elif known == "ids":
        conn.execute("UPDATE lib2_tracks SET external_ids='{\"deezer\": \"100\"}' WHERE id=?", (first,))
        ids = {"spotify_track_id": "200", "source": "deezer"}

    second = autolink._find_or_create_track(
        conn, album, artist, featured, track_number=numbers[featured], **ids)

    assert second != first
    rows = {r["id"]: (r["track_number"], r["title"]) for r in conn.execute(
        "SELECT id, track_number, title FROM lib2_tracks WHERE album_id=?", (album,))}
    assert rows == {first: (numbers[plain], plain), second: (numbers[featured], featured)}
    # and each finds itself again, by either spelling of the credit
    assert autolink._find_or_create_track(conn, album, artist, featured, track_number=None) == second
    assert autolink._find_or_create_track(conn, album, artist, plain, track_number=None) == first


def test_a_guest_only_one_side_writes_still_fills_the_wanted_track(conn):
    """the old rule (G4) holds: no proof of two songs means one track"""
    wanted = track(conn, "Drake", "Views", "One Dance (feat. Wizkid & Kyla)", owned=False, track_number=12)
    album = album_of(conn, wanted)
    artist = conn.execute("SELECT primary_artist_id FROM lib2_albums WHERE id=?", (album,)).fetchone()[0]
    assert autolink._find_or_create_track(conn, album, artist, "One Dance", track_number=12) == wanted
    # another edition numbers it differently, and nothing says it's two songs
    assert autolink._find_or_create_track(conn, album, artist, "One Dance", track_number=11) == wanted


def test_the_two_are_never_filed_as_copies(library, conn):  # noqa: F811
    first, _, _ = copy(library, album="OST", title=WILDER, isrc=None, duration=279000, track_number=1)
    copy(library, album="OST", title=ELLE, isrc=None, duration=279000, track_number=13)
    assert review(library) == []
    # a real second copy of the plain one still is
    _, single_file, _ = copy(library, album="Single", title=WILDER, isrc=None, duration=279000)
    found = review(library)
    assert len(found) == 1
    assert {t["track_id"] for t in found[0]["tracks"]} == {
        first, conn.execute("SELECT track_id FROM lib2_track_files WHERE id=?", (single_file,)).fetchone()[0]}


def test_two_files_on_one_track_are_read_by_their_own_tags(library, conn):  # noqa: F811
    tid, one, path = copy(library, album="OST", title=ELLE, isrc=None, track_number=13)
    other = path.with_name("other.flac")
    other.write_bytes(b"the other song")
    two = conn.execute("INSERT INTO lib2_track_files(track_id,path,format) VALUES(?,?,'flac')",
                       (tid, str(other))).lastrowid
    conn.commit()
    assert len(review(library)) == 1
    for fid, title in ((one, ELLE), (two, WILDER)):
        conn.execute("UPDATE lib2_track_files SET tags_json=? WHERE id=?", (json.dumps({"title": title}), fid))
    conn.commit()
    assert len(review(library)) == 1  # one song tagged two ways, as far as anyone knows
    tracklist(conn, album_of(conn, tid), WOODKID)
    conn.commit()
    assert review(library) == []


def test_a_single_links_to_the_version_it_is(conn):
    from core.library2.importer import link_single_album_duplicates
    featured = track(conn, "Woodkid", "OST", ELLE, owned=False, track_number=13, duration=279000)
    plain = track(conn, "Woodkid", "OST", WILDER, owned=False, track_number=1, duration=279000)
    single = track(conn, "Woodkid", "Wilder", WILDER, owned=False, duration=279000)
    conn.execute("UPDATE lib2_albums SET album_type='single' WHERE id=?", (album_of(conn, single),))
    conn.execute("UPDATE lib2_tracks SET canonical_track_id=? WHERE id=?", (featured, single))
    link_single_album_duplicates(conn.cursor())
    assert conn.execute("SELECT canonical_track_id FROM lib2_tracks WHERE id=?", (single,)).fetchone()[0] == plain


def test_nobody_links_the_two_by_hand_without_saying_so(conn):
    from core.library2.duplicate_relationship import DuplicateRelationshipError, validate_duplicate_pair
    one = track(conn, "Woodkid", "OST", WILDER, owned=False, track_number=1, duration=279000)
    two = track(conn, "Woodkid", "OST", ELLE, owned=False, track_number=13, duration=279000)
    with pytest.raises(DuplicateRelationshipError, match="both versions"):
        validate_duplicate_pair(conn, one, two)
    assert validate_duplicate_pair(conn, one, two, confirmed_recording=True)


def test_provider_ids_go_to_the_row_that_names_the_guest():
    from core.library2.importer import dedup_title_key
    from core.library2.track_identity_reconcile import _choose_track

    def row(i, number, title):
        return {"id": i, "track_number": number, "disc_number": 1, "title": title,
                "spotify_id": None, "musicbrainz_id": None, "isrc": None, "external_ids": "{}"}

    rows = [row(1, 3, WILDER), row(2, 4, ELLE)]  # numbered by another edition
    entry = SimpleNamespace(provider_id="d13", title=ELLE, track_number=13, disc_number=1)
    counts = Counter(dedup_title_key(t) for _n, t in WOODKID)
    chosen = _choose_track(rows, entry, provider="deezer", provider_title_counts=counts,
                           local_title_counts=Counter(dedup_title_key(r["title"]) for r in rows),
                           used_track_ids=set())
    assert chosen["id"] == 2


def test_the_number_repair_reads_the_title_as_written():
    from core.repair_jobs.track_number_repair import _match_titles
    entries = [{"title": t, "track_number": n, "disc_number": 1} for n, t in WOODKID]
    assert _match_titles([{"id": 7, "title": ELLE}, {"id": 8, "title": WILDER}], entries, 0.8) == {
        7: (13, 1), 8: (1, 1)}


@pytest.fixture
def engine(monkeypatch):
    from core.downloads import validation
    from core.matching_engine import MusicMatchingEngine
    monkeypatch.setattr(validation, "matching_engine", MusicMatchingEngine())
    return validation


def hit(title, artist, i, duration=279000):
    from core.soulseek_client import TrackResult
    return TrackResult(username="tidal", filename=f"{i}||{artist} - {title}", size=0, bitrate=None,
                       duration=duration, quality="flac", free_upload_slots=1, upload_speed=1,
                       queue_length=0, artist=artist, title=title, album="OST")


def test_a_search_takes_the_version_asked_for(engine, library, conn, monkeypatch):  # noqa: F811
    from core.spotify_client import Track
    monkeypatch.setattr("database.music_database.get_database", lambda: library[0])
    hits = [hit(WILDER, "Woodkid", 0), hit(ELLE, "Woodkid", 1), hit(WILDER, "Woodkid & Elle Fanning", 2)]

    def names(title, album="OST"):
        wanted = Track(id="x", name=title, artists=["Woodkid"], album=album, duration_ms=279000, popularity=0)
        return sorted(r.filename[0] for r in engine.get_valid_candidates(list(hits), wanted, title))

    assert names(ELLE) == names(WILDER) == ["0", "1", "2"]  # nothing known about the album
    tid = track(conn, "Woodkid", "OST", WILDER, owned=False, track_number=1)
    tracklist(conn, album_of(conn, tid), WOODKID)
    conn.commit()
    assert other_versions(library[0], ELLE, "ost") == [WILDER]
    assert names(ELLE) == ["1", "2"]
    assert names(WILDER) == ["0"]
    hits[:] = hits[:1]  # nobody names the guest: the usual rules decide
    assert names(ELLE) == ["0"]


def test_owning_one_is_not_owning_the_other(tmp_path):
    from database.music_database import MusicDatabase
    db = MusicDatabase(str(tmp_path / "own.db"))
    with closing(db._get_connection()) as conn:
        tid = track(conn, "AURORA", "Heart", SKIN, track_number=5)
        conn.commit()
        album = album_of(conn, tid)
        assert db.check_track_exists(GAKKO, "AURORA")[0] is not None  # one song as far as anyone knows
        tracklist(conn, album, AURORA)
        conn.commit()
        assert db.check_track_exists(GAKKO, "AURORA", confidence_threshold=0.7)[0] is None
        assert db.check_track_exists(GAKKO, "AURORA", confidence_threshold=0.7, album="Heart")[0] is None
        assert db.check_track_exists(SKIN, "AURORA")[0].title == SKIN
        track(conn, "AURORA", "Heart", GAKKO, track_number=21)
        conn.commit()
        assert db.check_track_exists(GAKKO, "AURORA")[0].title == GAKKO
        assert db.check_track_exists(SKIN, "AURORA")[0].title == SKIN
