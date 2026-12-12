"""MusicBrainz release groups for albums and wishlist rows.

MetaSync's SIN signals key albums by MusicBrainz release GROUP. The pinned
contract:

* a matched album stores the release group its release belongs to;
* an album that already has a release id (tags, a manual match) gets its
  group from one background lookup, paced by
  ``musicbrainz_release_group_attempted``;
* changing an album's release id clears a group the same UPDATE did not
  also set, so a retag can never keep the old edition's group;
* wishlist rows are matched in the background by their album + artist,
  and the group is served on the wishlist API.

Ported to Library v2: an album is a ``lib2_albums`` row whose release id is
``musicbrainz_id``; the group keeps upstream's column name there.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import core.musicbrainz_worker as mbw
from api.serializers import serialize_album, serialize_wishlist_track
from database.music_database import MusicDatabase

REL = "11111111-1111-4111-8111-111111111111"
REL_OTHER = "33333333-3333-4333-8333-333333333333"
RG = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def db(tmp_path):
    return MusicDatabase(str(tmp_path / "rg.db"))


@pytest.fixture
def worker(db):
    w = mbw.MusicBrainzWorker(db)
    w.mb_service.mb_client = MagicMock()
    return w


def _album(db, release_id=None, status=None):
    # lib2 port: an owned album whose artist and track are already enriched,
    # so the album is the only thing in the queue
    from core.library2.provider_attempts import record_attempt
    from tests.lib2_seed import track

    with db._get_connection() as conn:
        track_id = track(conn, "The Testers", "Album A", "Song", album_cols={"musicbrainz_id": release_id})
        album_id, artist_id = conn.execute(
            "SELECT id, primary_artist_id FROM lib2_albums WHERE title = 'Album A'").fetchone()
        done = [("artist", artist_id, "matched"), ("track", track_id, "not_found")]
        for entity_type, entity_id, outcome in done + ([("album", album_id, status)] if status else []):
            record_attempt(conn, entity_type=entity_type, entity_id=entity_id,
                           service="musicbrainz", status=outcome)
        conn.commit()
        return album_id


def _album_row(db):
    with db._get_connection() as conn:
        return dict(conn.execute(
            "SELECT musicbrainz_id AS musicbrainz_release_id, musicbrainz_release_group_id, "
            "musicbrainz_release_group_attempted FROM lib2_albums WHERE title = 'Album A'").fetchone())


def _wishlist(db, track_data):
    import json
    with db._get_connection() as conn:
        conn.execute(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, profile_id) VALUES (?, ?, 1)",
            ("sp1", json.dumps(track_data)))
        conn.commit()
        return conn.execute("SELECT id FROM wishlist_tracks WHERE spotify_track_id = 'sp1'").fetchone()[0]


def test_a_matched_album_stores_its_release_group(db, worker):
    _album(db)
    worker.mb_service.match_release = MagicMock(return_value={
        "mbid": REL, "release_group_mbid": RG, "confidence": 95})
    item = worker._get_next_item()
    assert item["type"] == "album"
    worker._process_item(item)
    row = _album_row(db)
    assert row["musicbrainz_release_id"] == REL
    assert row["musicbrainz_release_group_id"] == RG


def test_match_release_reads_the_group_off_the_search_hit(db, worker):
    worker.mb_service.mb_client.search_release.return_value = [{
        "id": REL, "title": "Album A", "score": 100,
        "artist-credit": [{"name": "The Testers", "artist": {"name": "The Testers"}}],
        "release-group": {"id": RG.upper(), "primary-type": "Album"},
    }]
    result = worker.mb_service.match_release("Album A", "The Testers")
    assert result["mbid"] == REL
    assert result["release_group_mbid"] == RG
    # The cache keeps the hit, group included.
    cached = worker.mb_service.match_release("Album A", "The Testers")
    assert cached["cached"] is True
    assert cached["release_group_mbid"] == RG


def test_an_album_with_a_release_id_gets_its_group_backfilled(db, worker):
    album_id = _album(db, release_id=REL, status="matched")
    worker.mb_service.mb_client.get_release.return_value = {"id": REL, "release-group": {"id": RG}}
    item = worker._get_next_item()
    assert (item["type"], item["id"], item["release_id"]) == ("album_group", album_id, REL)
    worker._process_item(item)
    worker.mb_service.mb_client.get_release.assert_called_once_with(REL, includes=["release-groups"])
    assert _album_row(db)["musicbrainz_release_group_id"] == RG
    # #2055: the answer named the group but not its kind, so that is asked
    # next, once, and then there is nothing left
    follow_up = worker._get_next_item()
    assert (follow_up["type"], follow_up["id"], follow_up["group_id"]) == ("album_types", album_id, RG)
    assert worker._get_next_item() is None


def test_a_group_lookup_that_says_its_kind_leaves_nothing_to_ask(db, worker):
    _album(db, release_id=REL, status="matched")
    worker.mb_service.mb_client.get_release.return_value = {
        "id": REL, "release-group": {"id": RG, "secondary-types": ["Live"]}}
    worker._process_item(worker._get_next_item())
    assert worker._get_next_item() is None


def test_a_failed_backfill_waits_instead_of_looping(db, worker):
    _album(db, release_id=REL, status="matched")
    worker.mb_service.mb_client.get_release.return_value = None
    worker._process_item(worker._get_next_item())
    row = _album_row(db)
    assert row["musicbrainz_release_group_id"] is None
    assert row["musicbrainz_release_group_attempted"] is not None
    assert worker._get_next_item() is None  # retried after retry_days, not now


def test_a_new_release_id_clears_the_old_group(db, worker):
    album_id = _album(db, release_id=REL, status="matched")
    worker.mb_service.update_album_release_group(album_id, RG)
    with db._get_connection() as conn:
        conn.execute("UPDATE lib2_albums SET musicbrainz_id = ? WHERE id = ?", (REL_OTHER, album_id))
        conn.commit()
    row = _album_row(db)
    assert row["musicbrainz_release_group_id"] is None
    assert row["musicbrainz_release_group_attempted"] is None  # back in the backfill queue
    # ...but an UPDATE that sets both keeps the group it set.
    worker.mb_service.update_album_mbid(album_id, REL, "matched", release_group_mbid=RG)
    assert _album_row(db)["musicbrainz_release_group_id"] == RG


def test_re_marking_an_existing_id_keeps_the_group(db, worker):
    album_id = _album(db, release_id=REL, status="matched")
    worker.mb_service.update_album_release_group(album_id, RG)
    worker.mb_service.update_album_mbid(album_id, REL, "matched")
    assert _album_row(db)["musicbrainz_release_group_id"] == RG


def test_wishlist_rows_are_matched_by_album_in_the_background(db, worker):
    wid = _wishlist(db, {
        "id": "sp1", "name": "Song", "artists": [{"name": "Featured Guest"}],
        "album": {"name": "Album A", "artists": [{"name": "The Testers"}]},
    })
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    item = worker._get_next_item()
    assert item["type"] == "wishlist" and item["id"] == wid
    assert (item["album"], item["artist"]) == ("Album A", "The Testers")
    worker._process_item(item)
    # one title cannot prove a track list, so none is checked
    worker.mb_service.match_release.assert_called_once_with("Album A", "The Testers", track_titles=None)
    stored = db.get_wishlist_tracks(profile_id=1)[0]
    assert stored["musicbrainz_release_group_id"] == RG
    assert serialize_wishlist_track(stored)["musicbrainz_release_group_id"] == RG
    assert worker._get_next_item() is None


def test_a_wishlist_row_without_a_match_is_marked_and_left_alone(db, worker):
    _wishlist(db, {"id": "sp1", "name": "Song", "artists": ["Nobody"], "album": {"name": "Unknown"}})
    worker.mb_service.match_release = MagicMock(return_value=None)
    worker._process_item(worker._get_next_item())
    stored = db.get_wishlist_tracks(profile_id=1)[0]
    assert stored["musicbrainz_release_group_id"] is None
    assert worker._get_next_item() is None


def _locked_writes(worker, monkeypatch, times):
    """the next ``times`` wishlist writes fail the way a busy database fails
    them (database is locked), the rest go through"""
    import sqlite3
    real = worker.mb_service.db._get_connection
    left = {"n": times}

    class _Conn:
        def __init__(self, conn):
            self._conn = conn

        def execute(self, sql, *args):
            if "UPDATE wishlist_tracks" in sql and left["n"] > 0:
                left["n"] -= 1
                raise sqlite3.OperationalError("database is locked")
            return self._conn.execute(sql, *args)

        def __getattr__(self, name):
            return getattr(self._conn, name)

        def __enter__(self):
            self._conn.__enter__()
            return self

        def __exit__(self, *exc):
            return self._conn.__exit__(*exc)

    monkeypatch.setattr(worker.mb_service.db, "_get_connection", lambda *a, **k: _Conn(real(*a, **k)))
    monkeypatch.setattr(worker, "_UNSAVED_PAUSE_S", 0)


def _wishlist_row(db):
    with db._get_connection() as conn:
        row = conn.execute("SELECT musicbrainz_release_group_id, musicbrainz_match_status"
                           " FROM wishlist_tracks").fetchone()
    return tuple(row)


def test_a_wishlist_match_that_couldnt_be_saved_isnt_called_done(db, worker, monkeypatch):
    """#2601: the write failed with database is locked and 'Matched' was
    logged anyway. the match is held, the row stays unmarked, and the next
    pass saves it without asking musicbrainz again"""
    _wishlist(db, {"id": "sp1", "name": "Song", "artists": [{"name": "A"}],
                   "album": {"name": "Album A", "artists": [{"name": "The Testers"}]}})
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    _locked_writes(worker, monkeypatch, times=1)
    assert worker.mb_service.update_wishlist_release_group(1, RG, "matched") is False
    _locked_writes(worker, monkeypatch, times=1)
    worker._process_item(worker._get_next_item())
    assert _wishlist_row(db) == (None, None)
    assert worker.stats["matched"] == 0 and worker.stats["errors"] == 1
    # the next pass: the same row, saved from the held answer
    item = worker._get_next_item()
    assert item["type"] == "wishlist"
    worker._process_item(item)
    assert worker.mb_service.match_release.call_count == 1
    assert _wishlist_row(db) == (RG, "matched")
    assert worker.stats["matched"] == 1
    assert worker._get_next_item() is None


def test_a_wishlist_row_that_already_carries_a_group_skips_the_search(db, worker):
    _wishlist(db, {"id": "sp1", "name": "Song", "musicbrainz_release_group_id": RG, "album": {"name": "A"}})
    worker.mb_service.match_release = MagicMock()
    worker._process_item(worker._get_next_item())
    worker.mb_service.match_release.assert_not_called()
    assert db.get_wishlist_tracks(profile_id=1)[0]["musicbrainz_release_group_id"] == RG


def test_wishlist_album_query_shapes():
    assert mbw.wishlist_album_query('{"album": "Plain", "artists": ["Solo"]}') == {
        "album": "Plain", "artist": "Solo", "release_group": ""}
    assert mbw.wishlist_album_query("not json") == {"album": "", "artist": "", "release_group": ""}


def test_the_album_api_serves_the_group(db, worker):
    album_id = _album(db, release_id=REL, status="matched")
    worker.mb_service.update_album_release_group(album_id, RG)
    assert serialize_album(db.api_get_album(album_id))["musicbrainz_release_group_id"] == RG


def _wishlist_album(db, album, artist, titles):
    import json
    with db._get_connection() as conn:
        for n, title in enumerate(titles):
            conn.execute(
                "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, profile_id) VALUES (?, ?, 2)",
                (f"{album}-{n}", json.dumps({"id": f"{album}-{n}", "name": title, "artists": [{"name": artist}],
                                              "album": {"name": album, "artists": [{"name": artist}]}})))
        conn.commit()


def _release_with(*titles):
    return {"id": REL, "media": [{"tracks": [{"title": t} for t in titles]}]}


def _statuses(db):
    with db._get_connection() as conn:
        return {r[0] for r in conn.execute(
            "SELECT musicbrainz_match_status || ':' || COALESCE(musicbrainz_release_group_id, '') FROM wishlist_tracks")}


def _drain(worker):
    while (item := worker._get_next_item()) is not None:
        worker._process_item(item)


def test_a_namesake_with_other_tracks_is_not_matched(db, worker):
    # American Football's 2026 record is not in MusicBrainz yet; the 2016
    # self-titled album shares title and artist but none of its tracks.
    _wishlist_album(db, "American Football", "American Football", ["Man Overboard", "Desdemona", "Lullabye"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    worker.mb_service.mb_client.get_release.return_value = _release_with(
        "Where Are We Now?", "My Instincts Are the Enemy", "Born to Lose")
    _drain(worker)
    assert _statuses(db) == {"not_found:"}
    # the album's rows share one track-list read
    worker.mb_service.mb_client.get_release.assert_called_once_with(REL, includes=["recordings"])


def test_a_release_carrying_the_tracks_is_matched(db, worker):
    _wishlist_album(db, "Album A", "The Testers", ["One", "Two (feat. Guest)", "Bonus Demo"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    worker.mb_service.mb_client.get_release.return_value = _release_with("One", "Two", "Three")
    _drain(worker)
    assert _statuses(db) == {f"matched:{RG}"}


def test_an_unreadable_track_list_is_asked_again_later(db, worker):
    _wishlist_album(db, "Album A", "The Testers", ["One", "Two"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    worker.mb_service.mb_client.get_release.return_value = None
    _drain(worker)
    assert _statuses(db) == {"error:"}


def test_spotify_version_tails_still_count_as_the_tracks(db, worker):
    # spotify names remastered tracks 'Never Meant - Remastered 2014'; the
    # release lists 'Never Meant'. the tail must not read as another album.
    _wishlist_album(db, "American Football", "American Football",
                    ["Never Meant - Remastered 2014", "The Summer Ends (2014 Remaster)", "Honestly?"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    worker.mb_service.mb_client.get_release.return_value = _release_with(
        "Never Meant", "The Summer Ends", "Honestly?", "For Sure")
    _drain(worker)
    assert _statuses(db) == {f"matched:{RG}"}


RG_OTHER = "44444444-4444-4444-8444-444444444444"


def test_a_namesake_that_carries_the_tracks_is_found_when_the_first_does_not(db, worker):
    # three self-titled records tie on title and artist; the best-scored one
    # is the 2016 album, the wishlist holds the 1999 one
    _wishlist_album(db, "American Football", "American Football", ["Never Meant", "The Summer Ends"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    client = worker.mb_service.mb_client
    client.search_release.return_value = [
        {"id": REL, "title": "American Football", "release-group": {"id": RG}},
        {"id": REL_OTHER, "title": "American Football", "release-group": {"id": RG_OTHER}},
    ]
    client.get_release.side_effect = lambda mbid, includes=None: (
        _release_with("Where Are We Now?", "Born to Lose") if mbid == REL
        else _release_with("Never Meant", "The Summer Ends", "Honestly?"))
    _drain(worker)
    assert _statuses(db) == {f"matched:{RG_OTHER}"}
    # the failed release is not read twice
    assert [c.args[0] for c in client.get_release.call_args_list] == [REL, REL_OTHER]


def test_other_namesakes_unreadable_is_asked_again_later(db, worker):
    _wishlist_album(db, "Album A", "The Testers", ["One", "Two"])
    worker.mb_service.match_release = MagicMock(return_value={"mbid": REL, "release_group_mbid": RG})
    client = worker.mb_service.mb_client
    client.search_release.side_effect = RuntimeError("503")
    client.get_release.return_value = _release_with("Three", "Four")
    _drain(worker)
    assert _statuses(db) == {"error:"}


def test_old_wishlist_matches_are_checked_again_once(db):
    import json
    with db._get_connection() as conn:
        # a fresh db has run it already; an upgraded one has not
        conn.execute("DROP TABLE IF EXISTS _wishlist_release_groups_rechecked")
        for n, status in enumerate(("matched", "not_found")):
            conn.execute(
                "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, profile_id,"
                " musicbrainz_release_group_id, musicbrainz_match_status) VALUES (?, ?, 1, ?, ?)",
                (f"t{n}", json.dumps({"name": "x"}), RG if status == "matched" else None, status))
        db._recheck_wishlist_release_groups(conn.cursor())
        conn.commit()
        rows = conn.execute("SELECT spotify_track_id, musicbrainz_release_group_id, musicbrainz_match_status"
                            " FROM wishlist_tracks ORDER BY spotify_track_id").fetchall()
        assert [tuple(r) for r in rows] == [("t0", None, None), ("t1", None, "not_found")]
        # once: a row matched after the recheck keeps its group
        conn.execute("UPDATE wishlist_tracks SET musicbrainz_release_group_id = ?,"
                     " musicbrainz_match_status = 'matched' WHERE spotify_track_id = 't0'", (RG,))
        db._recheck_wishlist_release_groups(conn.cursor())
        conn.commit()
        assert conn.execute("SELECT musicbrainz_match_status FROM wishlist_tracks"
                            " WHERE spotify_track_id = 't0'").fetchone()[0] == "matched"
