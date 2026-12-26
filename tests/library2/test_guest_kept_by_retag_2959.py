"""#2959: a guest the library has no artist for has no credit row, and Re-tag
proposed taking them out of a file that names them."""

import pytest

from core.library2 import provider_credits as PC
from core.library2 import retag as RT

BABYMETAL, MORELLO = "630wzNP2OL7fl4Xl0GnMWq", "74NBPbyyftqJ4SpDZ4c1Ed"
CREDITS = [{"id": BABYMETAL, "name": "BABYMETAL"}, {"id": MORELLO, "name": "Tom Morello"}]


def _song(conn, title="METALI!!", own="BABYMETAL; Tom Morello"):
    aid = conn.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id) VALUES('BABYMETAL','BABYMETAL',?)",
                       (BABYMETAL,)).lastrowid
    al = conn.execute("INSERT INTO lib2_albums(primary_artist_id, title, origin) VALUES(?, 'METAL FORTH', 'library')",
                      (aid,)).lastrowid
    tid = conn.execute("INSERT INTO lib2_tracks(album_id, title, track_number, track_artist) VALUES(?, ?, 9, ?)",
                       (al, title, own)).lastrowid
    conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position) VALUES(?,?, 'primary', 0)",
                 (tid, aid))
    return tid


def _artist_tag(conn, tid):
    return RT._db_data_for_row(conn, RT._track_rows(conn, [tid])[0])["track_artist"]


@pytest.mark.parametrize("title, own", [
    ("METALI!!", "BABYMETAL; Tom Morello"),
    ("METALI!! (feat. Tom Morello)", "BABYMETAL"),
])
def test_a_guest_who_is_no_library_artist_stays_in_the_tag(imported_conn, title, own):
    tid = _song(imported_conn, title, own)
    PC.link_credited_artists(imported_conn, "track", tid, "spotify", CREDITS)
    tag = _artist_tag(imported_conn, tid)
    assert tag.startswith("BABYMETAL") and "Tom Morello" in tag


def test_two_sources_name_the_guest_once(imported_conn):
    tid = _song(imported_conn)
    PC.link_credited_artists(imported_conn, "track", tid, "spotify", CREDITS)
    PC.link_credited_artists(imported_conn, "track", tid, "deezer",
                             [{"id": "1", "name": "BABYMETAL"}, {"id": "2", "name": "Tom Morello"}])
    assert _artist_tag(imported_conn, tid).count("Tom Morello") == 1


def test_a_list_from_another_song_adds_nobody(imported_conn):
    tid = _song(imported_conn, own="BABYMETAL")
    PC.link_credited_artists(imported_conn, "track", tid, "spotify", CREDITS)
    assert _artist_tag(imported_conn, tid) == "BABYMETAL"


def test_a_library_artist_taken_off_the_song_stays_off(imported_conn):
    tid = _song(imported_conn)
    PC.link_credited_artists(imported_conn, "track", tid, "spotify", CREDITS)
    imported_conn.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id) VALUES('Tom Morello','Morello',?)",
                          (MORELLO,))
    assert _artist_tag(imported_conn, tid) == "BABYMETAL"


def test_one_name_is_not_split(imported_conn):
    tid = _song(imported_conn, own="Above & Beyond")
    PC.link_credited_artists(imported_conn, "track", tid, "spotify", [{"id": "x", "name": "Above & Beyond"}])
    assert _artist_tag(imported_conn, tid) == "BABYMETAL"

@pytest.mark.parametrize("library, other", [("Chichi", "Chi Chi"), ("Jay Z", "JAY-Z"), ("Beyoncé", "Beyonce")])
def test_a_credited_guest_in_another_spelling_is_no_further_guest(imported_conn, library, other):
    """#3041: deezer's "Chi Chi" has another id than the library's "Chichi"."""
    tid = _song(imported_conn, title=f"METALI!! (feat. {other})", own="BABYMETAL")
    guest = imported_conn.execute("INSERT INTO lib2_artists(name, sort_name, spotify_id) VALUES(?,?,'c1')",
                                  (library, library)).lastrowid
    imported_conn.execute("INSERT INTO lib2_track_artists(track_id, artist_id, role, position)"
                          " VALUES(?,?, 'featured', 1)", (tid, guest))
    PC.link_credited_artists(imported_conn, "track", tid, "deezer",
                             [{"id": "1", "name": "BABYMETAL"}, {"id": "2", "name": other}])
    tag = _artist_tag(imported_conn, tid)
    assert library in tag and other not in tag


def test_guests_whose_names_only_sound_alike_both_stay(imported_conn):
    tid = _song(imported_conn, own="BABYMETAL; 王菲; 王非")
    PC.link_credited_artists(imported_conn, "track", tid, "deezer",
                             [{"id": "1", "name": "BABYMETAL"}, {"id": "2", "name": "王菲"}, {"id": "3", "name": "王非"}])
    tag = _artist_tag(imported_conn, tid)
    assert "王菲" in tag and "王非" in tag
