"""#2649: a 20k-row wishlist read in seconds, not minutes. the shared read
keeps a pickled snapshot instead of deep-copying the rows in and out, and an
image url's host is judged once per host."""

from __future__ import annotations

import pytest

from core.wishlist import routes as routes_module
from tests.wishlist.test_stats_single_read_2603 import _Db


class _Service:
    def __init__(self, db):
        self.database, self.reads = db, 0

    def get_wishlist_tracks_for_download(self, profile_id=1):
        self.reads += 1
        return [{"id": "t", "spotify_data": {"album": {"images": [{"url": "https://i.scdn.co/a"}]}}}]


@pytest.fixture()
def service(tmp_path, monkeypatch):
    svc = _Service(_Db(str(tmp_path / "w.db")))
    monkeypatch.setattr(routes_module, "get_wishlist_service", lambda: svc)
    yield svc
    routes_module.forget_wishlist_reads()


def test_the_cache_never_shares_rows_with_a_caller(service):
    first = routes_module._display_tracks(1)          # the read itself
    first[0]["spotify_data"]["album"]["images"].append("mutated by the first caller")
    second = routes_module._display_tracks(1)         # from the snapshot
    assert second[0]["spotify_data"]["album"]["images"] == [{"url": "https://i.scdn.co/a"}]
    second[0]["id"] = "changed"
    assert routes_module._display_tracks(1)[0]["id"] == "t"
    assert service.reads == 1


def test_the_cache_holds_a_snapshot_not_the_rows(service):
    routes_module._display_tracks(1)
    (entry,) = routes_module._stats_cache.values()
    assert isinstance(entry[2], bytes)


@pytest.mark.parametrize("url,want", [
    ("https://i.scdn.co/image/abc", False),
    ("http://localhost:32400/library/x.jpg", True),
    ("http://192.168.1.5/photo.jpg?x=1", True),
    ("http://plex:32400/photo", True),
    ("/library/metadata/1/thumb", True),
    ("https://my.server.example/api/image-proxy?url=x", False),
    ("https://user:pw@10.0.0.2/cover.jpg", True),
    ("", False),
])
def test_image_fix_answers_as_before(url, want):
    assert routes_module._needs_image_fix(url) is want
