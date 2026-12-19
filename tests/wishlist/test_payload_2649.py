"""#2649: the page's wishlist reads leave out the album tracklist a stored
provider row carries (view=full still sends it), the compact page is sliced
out of one shared build instead of re-reading the whole wishlist per page,
and an in-place change to a row's json is still seen at once."""

from __future__ import annotations

import json
import threading

import pytest

import core.wishlist.routes as routes_module
from core.wishlist.routes import WishlistRouteRuntime, get_wishlist_tracks
from core.wishlist.selection import compact_wishlist_track
from core.wishlist.service import WishlistService
from database.music_database import MusicDatabase
from tests.wishlist.test_compact_paging_2690 import _heavy
from tests.wishlist.test_routes import _build_runtime


def _stored(i, *, single=False, retries=0, artist="Blondie"):
    row = _heavy(i, single=single, retries=retries, artist=artist)
    return row["spotify_data"]


@pytest.fixture()
def real(tmp_path, monkeypatch):
    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        for i in range(30):
            conn.execute(
                "INSERT INTO wishlist_tracks (spotify_track_id, spotify_data, retry_count, date_added, "
                "source_type, source_info, profile_id) VALUES (?, ?, ?, datetime('2026-01-01', ?), 'album', ?, 1)",
                (f"t{i}", json.dumps(_stored(i, single=i % 3 == 0, retries=i % 5, artist=f"A{i % 4}")),
                 i % 5, f"+{i} seconds", json.dumps({"lib2_track_id": 900 + i})))
        conn.commit()
    svc = WishlistService(str(tmp_path / "m.db"))
    svc._database = db
    monkeypatch.setattr(routes_module, "get_wishlist_service", lambda: svc)
    routes_module.forget_wishlist_reads()
    runtime = WishlistRouteRuntime(
        get_music_database=lambda: db, profile_id=1, download_batches={}, download_tasks={},
        tasks_lock=threading.Lock(), is_wishlist_actually_processing=lambda: False,
        reset_wishlist_processing_state=lambda: None, add_activity_item=lambda *a: None,
        active_server="navidrome")
    yield runtime, db
    routes_module.forget_wishlist_reads()


def test_the_page_rows_leave_the_album_tracklist_out_and_view_full_keeps_it(real):
    runtime, db = real
    payload, status = get_wishlist_tracks(runtime, category="albums", limit=5)
    assert status == 200 and len(payload["tracks"]) == 5
    album = payload["tracks"][0]["spotify_data"]["album"]
    assert "tracks" not in album and "available_markets" not in album
    assert album["name"] == "Parallel Lines" and album["images"]          # what's drawn stays
    full, _ = get_wishlist_tracks(runtime, category="albums", limit=5, full=True)
    assert len(full["tracks"][0]["spotify_data"]["album"]["tracks"]["items"]) == 12
    assert len(json.dumps(payload)) * 5 < len(json.dumps(full))
    # the download feed reads the stored rows as they are
    feed = routes_module.get_wishlist_service().get_wishlist_tracks_for_download(profile_id=1)
    assert "tracks" in feed[0]["spotify_data"]["album"]


@pytest.mark.parametrize("args", [
    {}, {"category": "albums"}, {"category": "singles"}, {"category": "albums", "limit": 7, "offset": 3},
    {"category": "albums", "failing": True}, {"q": "song 1"}, {"artist": "a2"},
    {"category": "singles", "offset": 100}, {"category": "nonsense"},
])
def test_the_shared_compact_page_is_the_old_answer_compacted(real, args):
    runtime, _db = real
    old, _ = get_wishlist_tracks(runtime, **args)
    old_rows = [compact_wishlist_track(t) for t in old["tracks"]]
    new, status = get_wishlist_tracks(runtime, compact=True, images=False, **args)
    assert status == 200
    assert new["tracks"] == old_rows
    for key in ("total", "stored_rows", "hidden_rows", "duplicates_found", "offset", "returned"):
        assert new[key] == old[key], key
    assert new.get("category") == old.get("category")


def test_pages_after_the_first_do_not_rebuild_until_the_rows_change(real, monkeypatch):
    runtime, db = real
    builds = []
    real_prepare = routes_module.prepare_wishlist_tracks_for_display
    monkeypatch.setattr(routes_module, "prepare_wishlist_tracks_for_display",
                        lambda raw, **kw: builds.append(1) or real_prepare(raw, **kw))
    for offset in (0, 10, 20):
        get_wishlist_tracks(runtime, category="albums", limit=10, offset=offset, compact=True, images=False)
    get_wishlist_tracks(runtime, category="singles", limit=10, compact=True, images=False)
    assert len(builds) == 1
    # a row's json changed in place (same count, same ids): seen at once
    with db._get_connection() as conn:
        conn.execute("UPDATE wishlist_tracks SET spotify_data = ? WHERE spotify_track_id = 't1'",
                     (json.dumps({**_stored(1), "name": "Renamed In Place"}),))
        conn.commit()
    page, _ = get_wishlist_tracks(runtime, q="renamed in place", compact=True, images=False)
    assert len(builds) == 2 and [t["id"] for t in page["tracks"]] == ["t1"]


def test_a_fake_service_without_a_db_path_still_pages():
    tracks = [_heavy(i) for i in range(12)]
    runtime, *_ = _build_runtime(tracks=tracks)
    page, status = get_wishlist_tracks(runtime, category="albums", limit=5, offset=10,
                                       compact=True, images=False)
    assert status == 200 and page["total"] == 12 and [t["id"] for t in page["tracks"]] == ["t10", "t11"]
