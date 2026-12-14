"""#2706: the stats count is read by sqlite out of the json, not by parsing
every row in python. it must give the same numbers the old count gave for
every shape of row a wishlist holds."""

from __future__ import annotations

import json

import pytest

from core.requests.acquisition import AWAITING
from core.wishlist.reporting import count_wishlist_tracks_by_category
from core.wishlist.service import WishlistService
from database.music_database import MusicDatabase


def _album(album_type=None, total=None, **extra):
    album = {"id": "al", "name": "A", **extra}
    if album_type is not ...:
        album["album_type"] = album_type
    if total is not None:
        album["total_tracks"] = total
    return album


_ROWS = [
    # (spotify_track_id, spotify_data (dict or raw str), source_info, request_status)
    ("t-album", {"id": "t-album", "name": "x", "album": _album("album")}, None, None),
    ("t-comp", {"id": "t-comp", "name": "x", "album": _album("Compilation")}, None, None),
    ("t-single", {"id": "t-single", "name": "x", "album": _album("single")}, None, None),
    ("t-ep", {"id": "t-ep", "name": "x", "album": _album("EP")}, None, None),
    ("t-none-short", {"id": "t1", "name": "x", "album": _album(..., 3)}, None, None),
    ("t-none-long", {"id": "t2", "name": "x", "album": _album(..., 12)}, None, None),
    ("t-none-strnum", {"id": "t3", "name": "x", "album": _album(..., "4")}, None, None),
    ("t-none-float", {"id": "t3f", "name": "x", "album": _album(..., 2.0)}, None, None),
    ("t-zero", {"id": "t4", "name": "x", "album": _album(..., 0)}, None, None),
    ("t-noalbum", {"id": "t5", "name": "x"}, None, None),
    ("t-album-str", {"id": "t6", "name": "x", "album": "Some Album"}, None, None),
    ("t-album-list", {"id": "t6b", "name": "x", "album": ["x"]}, None, None),
    ("t-nested", {"id": "t7", "track_data": {"album": {"album_type": "single"}}}, None, None),
    ("t-nested-str", {"id": "t8", "spotify_data": json.dumps({"album": {"album_type": "ep"}})}, None, None),
    ("t-nested-empty", {"id": "t8b", "track": {}, "album": _album("single")}, None, None),
    ("t-empty", {}, None, None),
    ("t-held", {"id": "t9", "album": _album("single")}, None, AWAITING),
    ("t-badjson", "{not json", None, None),
    ("t-badinfo", {"id": "t10", "album": _album("single")}, "{nope", None),
    ("t-goodinfo", {"id": "t11", "album": _album("single")}, json.dumps({"p": 1}), None),
    ("t-array", "[1, 2]", None, None),
    ("t-string", json.dumps(json.dumps({"album": {"album_type": "single"}})), None, None),
    ("t-scalar", "7", None, None),
]


@pytest.fixture()
def service(tmp_path):
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        db._ensure_music_request_schema_now(conn.cursor())
        for tid, data, info, status in _ROWS:
            raw = data if isinstance(data, str) else json.dumps(data)
            conn.execute(
                "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, failure_reason, retry_count, "
                "date_added, source_type, source_info, profile_id, request_status) "
                "VALUES (?, ?, 'x', 0, datetime('now'), 'playlist', ?, 1, ?)",
                (tid, raw, info, status))
        # another profile's rows never count
        conn.execute(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, failure_reason, retry_count, "
            "date_added, source_type, profile_id) VALUES ('other', ?, 'x', 0, datetime('now'), 'p', 2)",
            (json.dumps({"album": _album("single")}),))
        conn.commit()
    svc = WishlistService(str(tmp_path / "m.db"))
    svc._database = db
    return svc


def test_the_lean_count_matches_the_old_count(service):
    old = count_wishlist_tracks_by_category(service.get_wishlist_tracks_for_count(profile_id=1))
    lean = service.count_wishlist_by_category(profile_id=1)
    assert lean == old
    # the shapes really are mixed: both kinds counted, the skips skipped
    assert lean["singles"] >= 5 and lean["albums"] >= 5
    assert lean["total"] == len(_ROWS) - 3  # held, bad json, bad source_info


def test_the_lean_count_does_not_parse_plain_rows_in_python(service, monkeypatch):
    calls = []
    real = WishlistService.format_track_for_download

    def spy(row):
        calls.append(row["spotify_track_id"])
        return real(row)

    monkeypatch.setattr(WishlistService, "format_track_for_download", staticmethod(spy))
    service.count_wishlist_by_category(profile_id=1)
    assert "t-album" not in calls and "t-single" not in calls
    assert "t-nested" in calls and "t-array" in calls


def test_a_null_album_type_no_longer_fails_the_count(service):
    with service.database._get_connection() as conn:
        conn.execute(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, failure_reason, retry_count, "
            "date_added, source_type, profile_id) VALUES ('t-null', ?, 'x', 0, datetime('now'), 'p', 1)",
            (json.dumps({"album": {"album_type": None, "total_tracks": 2}}),))
        conn.commit()
    lean = service.count_wishlist_by_category(profile_id=1)
    old = count_wishlist_tracks_by_category(service.get_wishlist_tracks_for_count(profile_id=1))
    assert lean == old


def test_a_db_without_the_request_column_still_counts_in_sqlite(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "old.db"))
    with db._get_connection() as conn:
        cols = {c[1] for c in conn.execute("PRAGMA table_info(wishlist_tracks)").fetchall()}
        assert "request_status" not in cols
        conn.execute(
            "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, failure_reason, retry_count, "
            "date_added, source_type, profile_id) VALUES ('a', ?, 'x', 0, datetime('now'), 'p', 1)",
            (json.dumps({"album": {"album_type": "single"}}),))
        conn.commit()
    svc = WishlistService(str(tmp_path / "old.db"))
    svc._database = db
    assert svc.count_wishlist_by_category(profile_id=1) == {"singles": 1, "albums": 0, "total": 1}
