"""#2615: the wishlist page stayed slow on a big install. its rows were read
by walking every profile's wishlist in date order, and switching Albums /
Singles read and rebuilt the whole list each time. one indexed read now, and
the page's switches share it until the rows change."""

from __future__ import annotations


import pytest

from core.wishlist import routes as routes_module
from tests.wishlist.test_stats_single_read_2603 import _Db


class _Service:
    def __init__(self, db):
        self.database, self.reads = db, 0

    def get_wishlist_tracks_for_download(self, profile_id=1):
        self.reads += 1
        return [{"id": "t", "spotify_data": {"album": {"images": []}}}]


@pytest.fixture()
def service(tmp_path, monkeypatch):
    svc = _Service(_Db(str(tmp_path / "w.db")))
    monkeypatch.setattr(routes_module, "get_wishlist_service", lambda: svc)
    yield svc
    routes_module.forget_wishlist_reads()


def test_albums_then_singles_read_once(service):
    routes_module._display_tracks(1)
    routes_module._display_tracks(1)
    assert service.reads == 1


def test_each_caller_gets_its_own_copy(service):
    first = routes_module._display_tracks(1)
    first[0]["spotify_data"]["album"]["images"].append("mutated")
    assert routes_module._display_tracks(1)[0]["spotify_data"]["album"]["images"] == []


def test_the_page_and_the_stats_never_share_rows(service):
    service.get_wishlist_tracks_for_count = lambda profile_id=1: ["counted"]
    assert routes_module._counted_tracks(1) == ["counted"]
    assert routes_module._display_tracks(1)[0]["id"] == "t"


def test_a_change_through_the_routes_is_seen_at_once(service):
    routes_module._display_tracks(1)

    @routes_module._forgets_reads
    def remove():
        return "removed"

    assert remove() == "removed"
    routes_module._display_tracks(1)
    assert service.reads == 2


def test_every_changing_route_forgets():
    for name in ("clear_wishlist", "remove_track_from_wishlist", "remove_album_from_wishlist",
                 "remove_artist_from_wishlist", "remove_batch_from_wishlist",
                 "bulk_wishlist_action", "add_album_track_to_wishlist"):
        assert getattr(routes_module, name).__wrapped__, name


def test_one_profiles_rows_ride_the_profile_date_index(tmp_path):
    from database.music_database import MusicDatabase

    db = MusicDatabase(str(tmp_path / "m.db"))
    with db._get_connection() as conn:
        plan = " ".join(str(r[3]) for r in conn.execute(
            "EXPLAIN QUERY PLAN SELECT id FROM wishlist_tracks WHERE profile_id = ? ORDER BY date_added",
            (3,)).fetchall())
    assert "idx_wishlist_profile_date" in plan, plan
