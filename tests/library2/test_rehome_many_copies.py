"""Putting one compilation back together from dozens of per-artist copies.

376 releases were merged in one write transaction, and every merge nested the
wishlist row's whole former self in it, so a row grew 2.5 times a merge
(3 KB -> 38 MB in 12) and each merge took three times as long as the last.
The server could not write for over 20 minutes after a start."""

from __future__ import annotations

import json
import sqlite3

import pytest

from core.library2.catalogue_identity import (
    consolidate_merged_wishlist,
    ensure_catalogue_identity_schema,
)
from tests.library2.test_various_artists_compilation_split import _split_library


@pytest.fixture
def queue():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE wishlist_tracks(id INTEGER PRIMARY KEY, profile_id INT, "
                 "spotify_track_id TEXT, spotify_data TEXT, source_info TEXT, source_type TEXT, "
                 "quality_profile_id INT, request_status TEXT, retry_count INT DEFAULT 0)")
    conn.execute("CREATE TABLE lib2_albums(id INTEGER PRIMARY KEY)")
    conn.execute("CREATE TABLE lib2_tracks(id INTEGER PRIMARY KEY, album_id INT)")
    ensure_catalogue_identity_schema(conn.cursor())
    yield conn
    conn.close()


def _want(conn, row_id, track, **info):
    conn.execute("INSERT INTO wishlist_tracks(id,profile_id,spotify_track_id,spotify_data,source_info,"
                 "source_type) VALUES(?,1,?,?,?,'album')",
                 (row_id, f"t{row_id}::a", json.dumps({"id": f"t{row_id}", "album": {"id": "a"}}),
                  json.dumps({"lib2_track_id": track, **info})))


def _info(conn):
    return json.loads(conn.execute("SELECT source_info FROM wishlist_tracks").fetchone()[0])


def test_a_row_folded_again_and_again_does_not_grow(queue):
    _want(queue, 1, 100)
    sizes = []
    for n in range(15):
        consolidate_merged_wishlist(queue, [({"id": 100 - n}, {"id": 99 - n})], 1, 2)
        sizes.append(len(json.dumps(_info(queue))))
    assert max(sizes) < sizes[0] + 100
    info = _info(queue)
    assert info["lib2_track_id"] == 85
    assert [s["wishlist_id"] for s in info["merged_wishlist_sources"]] == [1]
    # the request as it first came in
    assert info["merged_wishlist_sources"][0]["source_info"]["lib2_track_id"] == 100


def test_every_merged_request_stays_on_record_once(queue):
    for n in range(4):
        _want(queue, n + 1, 100 + n, playlist_id=f"p{n}")
    for n in range(3):
        consolidate_merged_wishlist(queue, [({"id": 101 + n}, {"id": 100})], 1, 2)
    assert queue.execute("SELECT COUNT(*) FROM wishlist_tracks").fetchone()[0] == 1
    sources = _info(queue)["merged_wishlist_sources"]
    assert sorted(s["source_info"]["playlist_id"] for s in sources) == ["p0", "p1", "p2", "p3"]
    assert all("merged_wishlist_sources" not in s["source_info"] for s in sources)
    assert all(s["queue_state"]["profile_id"] == 1 for s in sources)


def test_a_row_the_old_merge_nested_is_flattened(queue):
    first = {"wishlist_id": 1, "source_info": {"playlist_id": "old"},
             "queue_state": {"profile_id": 1, "source_info": "x" * 9000, "spotify_data": "x"}}
    second = {"wishlist_id": 1, "queue_state": {},
              "source_info": {"playlist_id": "old", "merged_wishlist_sources": [first]}}
    _want(queue, 1, 100, merged_wishlist_sources=[second])
    consolidate_merged_wishlist(queue, [({"id": 100}, {"id": 99})], 1, 2)
    sources = _info(queue)["merged_wishlist_sources"]
    assert [s["source_info"] for s in sources] == [{"playlist_id": "old"}]
    assert sources[0]["queue_state"] == {"profile_id": 1}


def test_the_start_commits_each_release_with_its_follow_up(legacy_db, imported_conn, monkeypatch):
    from core.library2 import bootstrap, release_artist_repair
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _split_library(imported_conn, per_performer=True)
    imported_conn.commit()
    path = imported_conn.execute("PRAGMA database_list").fetchone()[2]
    real, seen = release_artist_repair._apply, []

    def apply_then_look(conn, proposal, *args):
        if len(seen) == 5:
            raise KeyboardInterrupt   # the server stops half way
        # another connection, before this release: what is already committed
        with sqlite3.connect(path) as other:
            albums = other.execute("SELECT COUNT(*) FROM lib2_albums").fetchone()[0]
            has = other.execute("SELECT 1 FROM sqlite_master WHERE name='lib2_findings_followups'").fetchone()
            queued = other.execute("SELECT COUNT(DISTINCT path) FROM lib2_findings_followups"
                                   ).fetchone()[0] if has else 0
        seen.append((albums, queued, conn.in_transaction))
        return real(conn, proposal, *args)

    monkeypatch.setattr(release_artist_repair, "_apply", apply_then_look)
    with pytest.raises(KeyboardInterrupt):
        bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    imported_conn.rollback()
    assert [queued for _a, queued, _t in seen] == [0, 1, 2, 3, 4]
    assert seen[-1][0] < seen[0][0]
    # each one already holds the write turn when it starts reading
    assert all(in_transaction for *_rest, in_transaction in seen)

    # the next start does the rest
    monkeypatch.setattr(release_artist_repair, "_apply", real)
    bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert imported_conn.execute("SELECT COUNT(DISTINCT path) FROM lib2_findings_followups"
                                 ).fetchone()[0] == 20


def test_another_writer_between_a_releases_reads_and_writes_does_not_stop_it(
        legacy_db, imported_conn, monkeypatch):
    from core.library2 import bootstrap, release_artist_repair
    monkeypatch.setattr(bootstrap, "get_state", lambda db: {"status": "done"})
    _split_library(imported_conn, per_performer=True)
    imported_conn.execute("CREATE TABLE elsewhere (n INTEGER)")
    imported_conn.commit()
    path = imported_conn.execute("PRAGMA database_list").fetchone()[2]
    real = release_artist_repair._rehome

    def someone_writes_first(conn, *args):
        with sqlite3.connect(path, timeout=0) as other:
            try:
                other.execute("INSERT INTO elsewhere VALUES (1)")
            except sqlite3.OperationalError:
                pass   # they wait for their turn
        return real(conn, *args)

    monkeypatch.setattr(release_artist_repair, "_rehome", someone_writes_first)
    stats = bootstrap._rehome_track_lead_releases(legacy_db, imported_conn)
    assert stats["albums_moved"] + stats["albums_merged"] == 20
