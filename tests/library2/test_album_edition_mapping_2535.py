"""#2535: a server album named with an edition the catalogue doesn't have
("A Christmas Cornucopia (10th Anniversary Edition)" on plex, "A Christmas
Cornucopia (2010)" in the catalogue) was never mapped: the title fallback
wanted an exact match, so every sync said "skipped: no imported catalogue
row". it now matches without edition and year brackets, but only when
exactly one of the artist's albums with files fits, and never onto an album
that's already another server album's copy."""

from __future__ import annotations

import pytest

from core.library2.media_server_sync import _edition_key, upsert_album
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import row_conn

PLEX_TITLE = "A Christmas Cornucopia (10th Anniversary Edition)"


@pytest.fixture()
def cur():
    conn = row_conn(":memory:")
    ensure_library_v2_schema(conn)
    yield conn.cursor()
    conn.close()


def _artist(cur):
    return cur.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Annie Lennox','annie lennox')").lastrowid


def _album(cur, artist, title, *, with_file=True, n=[0]):
    album = cur.execute("INSERT INTO lib2_albums(primary_artist_id,title,origin) VALUES(?,?,'library')",
                        (artist, title)).lastrowid
    track = cur.execute("INSERT INTO lib2_tracks(album_id,title,track_number,disc_number) "
                        "VALUES(?,'Silent Night',3,1)", (album,)).lastrowid
    if with_file:
        n[0] += 1
        cur.execute("INSERT INTO lib2_track_files(track_id,path,is_primary,file_state,size) "
                    "VALUES(?,?,1,'active',4096)", (track, f"/music/{album}-{n[0]}.flac"))
    return album


def _mapped(cur, album):
    return cur.execute("SELECT server_id FROM lib2_media_server_mappings WHERE entity_type='album' "
                       "AND entity_id=?", (album,)).fetchall()


def test_the_reporters_case_maps_onto_the_owned_album(cur):
    artist = _artist(cur)
    _album(cur, artist, "A Christmas Cornucopia", with_file=False)  # the catalogue edition, no files
    owned = _album(cur, artist, "A Christmas Cornucopia (2010)")
    got = upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist, title=PLEX_TITLE)
    assert got == owned
    assert [r[0] for r in _mapped(cur, owned)] == ["10846"]
    # the catalogue keeps its own title: mapping only
    assert cur.execute("SELECT title FROM lib2_albums WHERE id=?", (owned,)).fetchone()[0] == \
        "A Christmas Cornucopia (2010)"
    # and the next sync finds it by the mapping
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE) == owned


def test_two_owned_editions_are_ambiguous_and_left_alone(cur):
    artist = _artist(cur)
    _album(cur, artist, "A Christmas Cornucopia (2010)")
    _album(cur, artist, "A Christmas Cornucopia (Deluxe Edition)")
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE) is None


def test_an_album_already_another_server_albums_copy_isnt_taken(cur):
    """plex keeps the standard and the anniversary edition apart: the second
    never lands on the row the first already owns"""
    artist = _artist(cur)
    owned = _album(cur, artist, "A Christmas Cornucopia")
    assert upsert_album(cur, server_source="plex", server_id="500", artist_id=artist,
                        title="A Christmas Cornucopia") == owned
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE) is None
    assert [r[0] for r in _mapped(cur, owned)] == ["500"]


def test_an_album_without_files_is_never_a_match(cur):
    artist = _artist(cur)
    _album(cur, artist, "A Christmas Cornucopia", with_file=False)
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE) is None


def test_another_artists_album_is_never_a_match(cur):
    artist = _artist(cur)
    other = cur.execute("INSERT INTO lib2_artists(name,name_key) VALUES('Someone','someone')").lastrowid
    _album(cur, other, "A Christmas Cornucopia (2010)")
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE) is None


@pytest.mark.parametrize("a, b", [
    ("Live at Wembley", "Live at Wembley (Disc 2)"),
    ("Greatest Hits", "Greatest Hits (Volume 2)"),
    ("The Wall", "The Wall [Live]"),
])
def test_real_differences_stay_different(a, b):
    assert _edition_key(a) != _edition_key(b)


def test_title_fallback_off_is_still_respected(cur):
    artist = _artist(cur)
    _album(cur, artist, "A Christmas Cornucopia (2010)")
    assert upsert_album(cur, server_source="plex", server_id="10846", artist_id=artist,
                        title=PLEX_TITLE, title_fallback=False) is None
