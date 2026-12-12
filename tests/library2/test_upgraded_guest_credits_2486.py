"""#2486: the import's full deezer credit list reaches the library.

deezer's search names only the main artist, so the wanted row (and the
library's credits) held "Man With A Mission" alone while the file got
"Man With A Mission; TAKUMA", and Re-tag proposed stripping the guest. the
guests the library is missing are added as featured credits, only when the
import's list holds every artist the library already credits, in order."""
from contextlib import closing

import pytest

from core.library2.autolink import _add_upgraded_guests
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import RowDb, track


def _db(tmp_path):
    db = RowDb(str(tmp_path / "library.db"))
    with closing(db._get_connection()) as conn, conn:
        ensure_library_v2_schema(conn)
        track_id = track(conn, "Man With A Mission", "database", "Database", credit="Man With A Mission")
    return db, track_id


def _credits(db, track_id):
    with closing(db._get_connection()) as conn:
        return [(r[0], r[1]) for r in conn.execute(
            "SELECT ar.name, ta.role FROM lib2_track_artists ta JOIN lib2_artists ar ON ar.id=ta.artist_id "
            "WHERE ta.track_id=? ORDER BY ta.position", (track_id,))]


def _upgraded(*names):
    return {"source": "deezer", "track_id": "1",
            "artists": [{"id": str(100 + i), "name": n} for i, n in enumerate(names)]}


def test_a_missing_guest_is_added_after_the_artists_there(tmp_path):
    db, track_id = _db(tmp_path)
    with closing(db._get_connection()) as conn, conn:
        assert _add_upgraded_guests(conn, track_id, _upgraded("Man With A Mission", "TAKUMA")) == 1
    assert _credits(db, track_id) == [("Man With A Mission", "primary"), ("TAKUMA", "featured")]


@pytest.mark.parametrize("names", [("TAKUMA", "Man With A Mission"), ("Someone Else", "TAKUMA"), None])
def test_a_list_that_doesnt_hold_the_library_s_credits_changes_nothing(tmp_path, names):
    """another lead, or an order the library doesn't have: never replaced,
    reordered or added to (each case on its own library)"""
    db, track_id = _db(tmp_path)
    upgraded = None if names is None else {
        "source": "deezer", "track_id": "1",
        "artists": [{"id": f"9{i}{len(n)}", "name": n} for i, n in enumerate(names)]}
    with closing(db._get_connection()) as conn, conn:
        assert _add_upgraded_guests(conn, track_id, upgraded) == 0
    assert _credits(db, track_id) == [("Man With A Mission", "primary")]
