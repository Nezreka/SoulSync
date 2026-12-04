"""Deezer's combined placeholder artist ("A, B, C & D") is split, never made a
library artist (#2420); real band names with commas and "&" stay whole."""

import sqlite3

from core.library2.completeness import _persist_track_artist_credits, _split_placeholder_credit


def _conn(*artists):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE lib2_artists(id INTEGER PRIMARY KEY, name TEXT)")
    c.executemany("INSERT INTO lib2_artists(id, name) VALUES(?, ?)", artists)
    return c


def test_the_placeholder_line_splits_when_it_starts_with_the_album_artist():
    c = _conn((1, "塞壬唱片-MSR"))
    names = [("塞壬唱片-MSR, KOTONOHOUSE, RANASOL & Machico", "276715241")]
    assert _split_placeholder_credit(c, names, 1) == [
        ("塞壬唱片-MSR", None), ("KOTONOHOUSE", None), ("RANASOL", None), ("Machico", None)]


def test_real_bands_with_commas_stay_whole():
    c = _conn((1, "Crosby, Stills, Nash & Young"), (2, "Various Artists"))
    csny = [("Crosby, Stills, Nash & Young", "9")]
    assert _split_placeholder_credit(c, csny, 1) is csny          # it's the album's artist
    ewf = [("Earth, Wind & Fire", "7")]
    assert _split_placeholder_credit(c, ewf, 2) is ewf            # a compilation: doesn't start with it
    two = [("A", "1"), ("B", "2")]
    assert _split_placeholder_credit(c, two, 1) is two            # more than one credit: as given


def test_the_backfill_never_mints_the_placeholder(imported_conn):
    conn = imported_conn
    album_id, artist_id = conn.execute(
        "SELECT al.id, al.primary_artist_id FROM lib2_albums al "
        "WHERE al.primary_artist_id IS NOT NULL LIMIT 1").fetchone()
    track_id = conn.execute("SELECT id FROM lib2_tracks WHERE album_id=? LIMIT 1", (album_id,)).fetchone()[0]
    primary = conn.execute("SELECT name FROM lib2_artists WHERE id=?", (artist_id,)).fetchone()[0]
    combined = f"{primary}, Zz Placeholder Guest & Another Guest 2420"
    _persist_track_artist_credits(conn, track_id, album_id, artist_id,
                                  [{"name": combined, "id": "276715241"}], credit_source="deezer")
    assert conn.execute("SELECT COUNT(*) FROM lib2_artists WHERE name=?", (combined,)).fetchone()[0] == 0
    # unknown guests are not minted from an id-less split either
    assert conn.execute("SELECT COUNT(*) FROM lib2_artists WHERE name='Zz Placeholder Guest'").fetchone()[0] == 0
    linked = {r[0] for r in conn.execute("SELECT artist_id FROM lib2_track_artists WHERE track_id=?", (track_id,))}
    assert artist_id in linked
