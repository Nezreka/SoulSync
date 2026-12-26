"""anime opens the video side on its own and has its own age cap, while its
titles are still looked up as shows."""

from __future__ import annotations

import json

import pytest
from flask import Flask, g

from api.video import access
from api.video.kids import VideoCap, cap_from_perms, filter_tmdb_items, kind_visible, rating_capped
from core import permission_store as store
from core import permissions as P
from tests.permissions_fixtures import make_db, member_ctx, member_perms

ANIME_ONLY = {"movies.access": False, "tv.access": False}


def test_anime_alone_opens_the_video_pages():
    assert "anime.access" in P.CATALOGUE["video.search"].needs
    assert "anime" in P.CATALOGUE["video.search"].also_in
    assert P.can(member_ctx(**ANIME_ONLY), "video.search")
    assert not P.can(member_ctx(**dict(ANIME_ONLY, **{"anime.access": False})), "video.search")
    assert P.legacy_from_perms(member_perms(**dict(ANIME_ONLY, **{"music.access": False})))["allowed_sides"] == "video"


def test_anime_alone_opens_the_video_gate():
    app = Flask(__name__)
    with app.test_request_context("/api/video/search"):
        g.profile_id, g.is_admin, g.perms = 5, False, member_perms(**ANIME_ONLY)
        assert access.any_side()
    with app.test_request_context("/api/video/search"):
        g.profile_id, g.is_admin, g.perms = 5, False, member_perms(**dict(ANIME_ONLY, **{"anime.access": False}))
        assert not access.any_side()


def test_until_the_anime_rows_are_live_they_say_what_tv_says():
    eff = member_perms(**{"tv.access": False, "tv.max_rating": "PG", "anime.max_rating": "R"})
    mirrored = P.anime_as_tv(eff)
    for tv_id, anime_id in P.ANIME_FROM_TV:
        assert mirrored[anime_id] == mirrored[tv_id]
    assert eff["anime.access"] is True              # the map itself is left alone


@pytest.fixture
def db(tmp_path, monkeypatch):
    store._copied.clear()
    d = make_db(tmp_path)
    kids = next(t for t in d.list_permission_templates() if t["slug"] == "kids")
    perms = dict(json.loads(kids["perms"]), **{"tv.access": True, "anime.access": False})
    d.update_permission_template(int(kids["id"]), perms=json.dumps(perms))
    d.set_metadata(store.ANIME_COPIED_KEY, "1")     # copied long ago: anime is its own
    pid = d.create_profile(name="kid")
    d.set_profile_permission_layers(pid, int(kids["id"]), "{}")
    yield d, pid
    store._copied.clear()


def test_a_profile_reads_its_own_anime_rows_only_with_an_anime_library(db, monkeypatch):
    d, pid = db
    monkeypatch.setattr(store, "anime_side_on", lambda: False)
    eff, _source = store.effective_for(d, d.get_profile(pid))
    assert eff["anime.access"] is True              # no anime library: anime is a show
    monkeypatch.setattr(store, "anime_side_on", lambda: True)
    eff, _source = store.effective_for(d, d.get_profile(pid))
    assert eff["anime.access"] is False
    assert store.effective_all(d)[pid]["anime.access"] is False


def test_the_first_map_after_the_anime_side_turns_on_is_already_copied(tmp_path, monkeypatch):
    # the copy runs on the first "are the anime rows live?"; a map built from
    # layers read before it would open anime for a tv-off template, once
    store._copied.clear()
    try:
        d = make_db(tmp_path)
        kids = next(t for t in d.list_permission_templates() if t["slug"] == "kids")
        stored = {k: v for k, v in json.loads(kids["perms"]).items() if not k.startswith("anime.")}
        stored["tv.access"] = False                  # as a build without anime rows left it
        d.update_permission_template(int(kids["id"]), perms=json.dumps(stored))
        pid = d.create_profile(name="kid")
        d.set_profile_permission_layers(pid, int(kids["id"]), "{}")
        monkeypatch.setattr(store, "anime_side_on", lambda: True)
        eff, _source = store.effective_for(d, d.get_profile(pid))
        assert eff["anime.access"] is False
        assert d.get_metadata(store.ANIME_COPIED_KEY) == "1"
    finally:
        store._copied.clear()


def test_anime_has_its_own_age_and_block():
    cap = VideoCap(None, 12, (), anime=16)
    assert (cap.age("movie"), cap.age("show"), cap.age("anime")) == (None, 12, 16)
    assert cap.allows("anime", "TV-14") and not cap.allows("show", "TV-14")
    blocked = VideoCap(None, None, ("anime",), anime=None)
    assert blocked.sees("show") and not blocked.sees("anime")
    # left out, anime follows shows, age and block alike
    old = VideoCap(None, 12, ("show",))
    assert old.age("anime") == 12 and not old.sees("anime")


def test_the_cap_reads_the_anime_rows():
    cap = cap_from_perms(member_perms(**{"tv.access": False, "anime.max_rating": "PG-13"}))
    assert not kind_visible(cap, "show") and kind_visible(cap, "anime")
    assert cap.age("anime") == 14 and rating_capped(cap, "anime") and not rating_capped(cap, "movie")
    # the anime rating follows the movie one by default
    cap = cap_from_perms(member_perms(**{"movies.max_rating": "PG"}))
    assert cap.age("anime") == cap.age("show") == cap.age("movie")
    # a map from before the anime rows reads anime as shows
    old = {k: v for k, v in member_perms(**{"tv.access": False}).items() if not k.startswith("anime.")}
    assert not kind_visible(cap_from_perms(old), "anime")
    assert not kind_visible(cap_from_perms(None), "anime")


class _Ratings:
    def __init__(self, ratings):
        self.ratings, self.asked = ratings, []

    def content_ratings_by_tmdb(self, kind, ids):
        self.asked.append(kind)
        return {i: [self.ratings[i]] for i in ids if i in self.ratings}


def test_anime_cards_are_held_to_the_anime_cap_and_looked_up_as_shows():
    db = _Ratings({1: "TV-MA", 2: "TV-PG"})
    cap = cap_from_perms(member_perms(**{"anime.max_rating": "PG", "tv.max_rating": "any"}))
    items = [{"kind": "anime", "tmdb_id": 1}, {"kind": "anime", "tmdb_id": 2}, {"kind": "show", "tmdb_id": 1}]
    out = filter_tmdb_items(db, items, cap)
    assert out == [{"kind": "anime", "tmdb_id": 2}, {"kind": "show", "tmdb_id": 1}]
    assert db.asked == ["show"]
