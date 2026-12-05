"""the player's album browse asks for sort=year (its "Year" pill). list_albums
only knew year_desc and year_asc, so "year" fell back to A to Z and the pill
did nothing. year is newest first, undated last, like year_desc."""

from core.library2 import queries as Q
from core.library2.schema import ensure_library_v2_schema
from tests import lib2_seed


def _library(tmp_path):
    conn = lib2_seed.row_conn(str(tmp_path / "m.db"))
    ensure_library_v2_schema(conn)
    for title, year in (("Abbey Road", 1969), ("Blonde", 2016), ("Currents", 2015), ("Demos", None)):
        aid = lib2_seed.album(conn, "Someone", title)
        conn.execute("UPDATE lib2_albums SET year=? WHERE id=?", (year, aid))
    conn.commit()
    return conn


def _order(conn, sort):
    albums, _ = Q.list_albums(conn, sort=sort)
    return [a["title"] for a in albums]


def test_year_is_newest_first(tmp_path):
    conn = _library(tmp_path)
    assert _order(conn, "year") == ["Blonde", "Currents", "Abbey Road", "Demos"]
    assert _order(conn, "year") == _order(conn, "year_desc")


def test_the_other_sorts_are_untouched(tmp_path):
    conn = _library(tmp_path)
    assert _order(conn, "title") == ["Abbey Road", "Blonde", "Currents", "Demos"]
    assert _order(conn, "year_asc") == ["Abbey Road", "Currents", "Blonde", "Demos"]
    assert _order(conn, "nonsense") == _order(conn, "title")
