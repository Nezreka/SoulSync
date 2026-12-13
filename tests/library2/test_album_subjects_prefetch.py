"""album subjects read their album, artist and edition rows per chunk.

active_album_subjects built each album's metadata context with three single
row queries (album, artist, default edition). in a busy process every query
gives the GIL back and waits for it: a chunk of 2000 albums took eight
minutes, a third of a whole-library cover art pass. the rows are now read for
the whole chunk in a few queries, and the contexts are the same.
"""

from __future__ import annotations

import pytest

from core.library2.maintenance_subjects import active_album_subjects
from core.library2.metadata_context import album_metadata_context, prefetch_album_rows
from core.library2.schema import ensure_library_v2_schema
from tests.lib2_seed import RowDb, row_conn, track


@pytest.fixture
def library(tmp_path):
    path = str(tmp_path / "prefetch.db")
    conn = row_conn(path)
    ensure_library_v2_schema(conn)
    for n in range(6):
        track(conn, f"Artist {n % 3}", f"Album {n}", f"Song {n}", spotify_id=f"t{n}")
    conn.commit()
    yield conn, RowDb(path)
    conn.close()


def _album_ids(conn):
    return [int(r[0]) for r in conn.execute("SELECT id FROM lib2_albums ORDER BY id")]


def test_prefetched_contexts_are_the_same(library):
    conn, _ = library
    ids = _album_ids(conn)
    # one album with two default editions: the lowest id is the one used
    first = conn.execute("SELECT * FROM lib2_release_editions WHERE release_group_id=?", (ids[0],)).fetchone()
    if first is not None:
        cols = [c for c in first.keys() if c != "id"]
        conn.execute(f"INSERT INTO lib2_release_editions ({','.join(cols)}) "
                     f"SELECT {','.join(cols)} FROM lib2_release_editions WHERE id=?", (first["id"],))
    rows = prefetch_album_rows(conn, ids + [999999])
    for purpose in ("provider_lookup", "display", "write"):
        for album_id in ids + [999999]:
            assert (album_metadata_context(conn, album_id, purpose=purpose, prefetched=rows[album_id])
                    == album_metadata_context(conn, album_id, purpose=purpose))


def test_the_subjects_read_the_rows_once_per_chunk(library):
    conn, db = library
    statements = []
    real = db._get_connection

    def traced():
        c = real()
        c.set_trace_callback(statements.append)
        return c

    db._get_connection = traced
    subjects = active_album_subjects(db, None, require_active_files=False)
    assert len(subjects) == len(_album_ids(conn))
    single = [s for s in statements if "WHERE id=?" in s.replace(" ", "")
              or "FROM lib2_albums WHERE id=" in s or "FROM lib2_artists WHERE id=" in s]
    assert single == []
