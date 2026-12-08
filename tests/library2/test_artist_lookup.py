"""one lookup for "which library artists go by this name".

it answers with the catalogue's own key, so the #2321 spellings, comma
spacing and non-ascii case find the artist, and a row no keyed write made yet
(a direct insert, before the start's backfill) is found too.
"""

from __future__ import annotations

from core.library2.artist_lookup import artist_ids_named
from core.library2.importer import normalize_name

HYPHEN, ORDINAL, DEGREE = chr(0x2010), chr(0x00ba), chr(0x00b0)


def _artist(conn, name, *, keyed=True, **cols):
    fields = ["name", "sort_name", *(["name_key"] if keyed else []), *cols]
    values = [name, name, *([normalize_name(name)] if keyed else []), *cols.values()]
    return conn.execute(
        f"INSERT INTO lib2_artists({', '.join(fields)}) VALUES({', '.join('?' for _ in fields)})",
        values).lastrowid


def test_a_name_finds_its_artist_however_it_was_typed(imported_conn):
    alt_j = _artist(imported_conn, "alt-J")
    degrees = _artist(imported_conn, "98" + DEGREE)
    tyler = _artist(imported_conn, "Tyler, The Creator")
    bjork = _artist(imported_conn, "Björk")
    assert artist_ids_named(imported_conn, "alt" + HYPHEN + "J") == [alt_j]
    assert artist_ids_named(imported_conn, "98" + ORDINAL) == [degrees]
    assert artist_ids_named(imported_conn, "Tyler,The Creator") == [tyler]
    # LOWER() folded A-Z only: BJÖRK missed Björk
    assert artist_ids_named(imported_conn, "BJÖRK") == [bjork]
    # accents are part of the name: Bjork is someone else
    assert artist_ids_named(imported_conn, "Bjork") == []


def test_a_row_without_a_key_is_found_too(imported_conn):
    keyed = _artist(imported_conn, "Justin Bieber")
    raw = _artist(imported_conn, "justin  bieber", keyed=False)
    assert artist_ids_named(imported_conn, "Justin Bieber") == [keyed, raw]


def test_where_narrows_both_reads(imported_conn):
    _artist(imported_conn, "Nova")
    identified = _artist(imported_conn, "Nova", spotify_id="sp-nova")
    raw = _artist(imported_conn, "NOVA", keyed=False, spotify_id="sp-nova-2")
    assert artist_ids_named(imported_conn, "nova", where="COALESCE(spotify_id,'') <> ''") == [
        identified, raw]
    assert artist_ids_named(imported_conn, "nova", where="spotify_id = ?",
                            params=("sp-nova-2",)) == [raw]


def test_no_name_finds_nobody(imported_conn):
    _artist(imported_conn, "Someone")
    assert artist_ids_named(imported_conn, "") == []
    assert artist_ids_named(imported_conn, None) == []
