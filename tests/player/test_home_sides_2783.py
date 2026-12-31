"""a side that's off for the server has no rows on anyone's home (#2783): not
in the layout, not in the catalog the apps and roku draw from. turned back
on, its rows are where they were, on or off as they were, even when the
home was saved in between. with every side on nothing changes at all."""

from __future__ import annotations

import pytest

from core import sides
from core.player import home_layout
from tests.player.test_home_libraries import _as, layout_client, pdb  # noqa: F401  (fixtures)

OFF: set = set()


@pytest.fixture(autouse=True)
def _sides_check():
    saved = sides._check
    OFF.clear()
    sides.set_check(lambda s: s in OFF)
    yield
    sides.set_check(saved)
    sides.forget()


def _switch(*off):
    OFF.clear()
    OFF.update(off)
    sides.forget()


def _ids(layout):
    return [r["id"] for r in layout["rows"]]


def _get(c):
    got = c.get("/api/player/home-layout")
    assert got.status_code == 200, got.get_data(as_text=True)
    return got.get_json()


def test_every_side_on_is_home_as_it_was(layout_client, monkeypatch):  # noqa: F811
    import api.player as player_api
    c, pdb = layout_client["client"], layout_client["pdb"]  # noqa: F811
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: None)
    _as(c, 3)
    got = _get(c)
    libs, cols = player_api._home_libraries(), player_api._home_collections()
    assert got["layout"] == home_layout.get(pdb, 3, home_layout.ALL, libs, cols)["layout"]
    assert got["catalog"] == home_layout.catalog(libs, cols)
    assert any(home_layout.row_side(r) == "video" for r in _ids(got["layout"]))
    assert {"audiobooks", "podcasts", "continue-games"} <= set(_ids(got["layout"]))


@pytest.mark.parametrize("off", [("video",), ("games",), ("audiobooks", "podcasts"),
                                 ("video", "games", "audiobooks", "podcasts")])
def test_an_off_side_has_no_rows_and_no_catalog_entries(layout_client, monkeypatch, off):  # noqa: F811
    import api.player as player_api
    c = layout_client["client"]
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: None)
    _as(c, 3)
    _switch(*off)
    got = _get(c)
    for where in (_ids(got["layout"]), [r["id"] for r in got["catalog"]["rows"]]):
        assert not [r for r in where if home_layout.row_side(r) in off]
        # music and the shared rows always stay
        assert {"recent-music", "discovery-playlists", "live-guide"} <= set(where)
        # the sides still on keep theirs
        for side, row in (("video", "recent-movies"), ("games", "recent-games"),
                          ("audiobooks", "audiobooks"), ("podcasts", "podcasts")):
            if side not in off:
                assert row in where
    if "video" in off:
        assert not [r for r in _ids(got["layout"]) if r.startswith(("lib-", "collection:", "genre:"))]
        assert "home-memories" not in _ids(got["layout"])


def test_a_home_saved_while_a_side_is_off_gets_its_rows_back_as_they_were(layout_client, monkeypatch):  # noqa: F811
    import api.player as player_api
    c = layout_client["client"]
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: None)
    _as(c, 3)
    mine = _get(c)["layout"]
    rows = mine["rows"]
    # their own home: a library row on, recent movies off and moved first
    lib = next(r for r in rows if r["id"] == "lib-recent:1")
    lib["on"] = True
    movies = next(r for r in rows if r["id"] == "recent-movies")
    movies["on"] = False
    rows.remove(movies)
    rows.insert(0, movies)
    assert c.put("/api/player/home-layout", json={"device": "*", "layout": mine}).status_code == 200
    before = _get(c)["layout"]

    _switch("video", "games")
    shown = _get(c)["layout"]
    assert not [r for r in _ids(shown) if home_layout.row_side(r) in ("video", "games")]
    # the client moves the discovery playlists to the top and saves what it was shown
    music = next(r for r in shown["rows"] if r["id"] == "discovery-playlists")
    shown["rows"].remove(music)
    shown["rows"].insert(0, music)
    put = c.put("/api/player/home-layout", json={"device": "*", "layout": shown})
    assert put.status_code == 200
    assert not [r for r in _ids(put.get_json()["layout"]) if home_layout.row_side(r) in ("video", "games")]

    _switch()
    back = _get(c)["layout"]
    want = {r["id"]: r for r in before["rows"]}
    got = {r["id"]: r for r in back["rows"]}
    assert set(got) == set(want)
    for rid, row in want.items():
        if home_layout.row_side(rid) in ("video", "games"):
            assert got[rid] == row, rid       # same switch, same style
    assert got["lib-recent:1"]["on"] is True
    assert got["recent-movies"]["on"] is False
    # each side row kept its place relative to its neighbours
    vg = [r for r in _ids(before) if home_layout.row_side(r) in ("video", "games")]
    assert [r for r in _ids(back) if home_layout.row_side(r) in ("video", "games")] == vg
    # and the change made while they were off stuck
    assert [r for r in _ids(back) if home_layout.row_side(r) in (None, "music")][0] == "discovery-playlists"


def test_a_first_save_while_a_side_is_off_keeps_its_default_rows(layout_client, monkeypatch):  # noqa: F811
    import api.player as player_api
    c = layout_client["client"]
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: None)
    _as(c, 3)
    _switch("games")
    shown = _get(c)["layout"]
    assert c.put("/api/player/home-layout", json={"device": "*", "layout": shown}).status_code == 200
    _switch()
    back = {r["id"]: r for r in _get(c)["layout"]["rows"]}
    for rid in ("continue-games", "live-games", "recent-games"):
        assert back[rid]["on"] is True, rid


def test_video_off_never_asks_the_video_side_for_libraries(layout_client, monkeypatch):  # noqa: F811
    import api.player as player_api
    c = layout_client["client"]

    def boom():
        raise AssertionError("asked the video side")
    monkeypatch.setattr(player_api, "_home_libraries", boom)
    monkeypatch.setattr(player_api, "_home_collections", boom)
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: boom())
    _as(c, 3)
    _switch("video", "games")
    assert _get(c)["success"] is True


def test_the_video_catalog_sees_no_titles_while_video_is_off(layout_client, monkeypatch):  # noqa: F811
    """the apps' rails and the guide read this; off, nothing is scheduled or shown"""
    import api.player as player_api
    c = layout_client["client"]
    asked = []

    def read(movies, shows, youtube, force=False):
        asked.append((movies, shows, youtube))
        raise RuntimeError("stop here")
    monkeypatch.setattr(player_api, "_read_catalog", read)
    _as(c, 3)
    c.get("/api/player/video-catalog")
    _switch("video")
    c.get("/api/player/video-catalog")
    _switch("games")
    c.get("/api/player/video-catalog")
    assert asked == [(True, True, False), (False, False, False), (True, True, False)]


def test_saving_one_screens_home_for_every_screen_keeps_that_screens_off_rows(layout_client, monkeypatch):  # noqa: F811
    """review L5: the tv has its own home (recent movies switched off); the
    shared one has them on. with video off the tv saves its home for every
    screen: the hidden video rows come from the tv's home, the one on screen"""
    import api.player as player_api
    c = layout_client["client"]
    monkeypatch.setattr(player_api, "_games_last_played", lambda pid: None)
    _as(c, 3)
    shared = _get(c)["layout"]
    assert next(r for r in shared["rows"] if r["id"] == "recent-movies")["on"] is True
    assert c.put("/api/player/home-layout", json={"device": "*", "layout": shared}).status_code == 200
    tv = c.get("/api/player/home-layout?device=tv-shield-1").get_json()["layout"]
    next(r for r in tv["rows"] if r["id"] == "recent-movies")["on"] = False
    movies = next(r for r in tv["rows"] if r["id"] == "recent-movies")
    tv["rows"].remove(movies)
    tv["rows"].insert(0, movies)
    assert c.put("/api/player/home-layout", json={"device": "tv-shield-1", "layout": tv}).status_code == 200

    _switch("video")
    shown = c.get("/api/player/home-layout?device=tv-shield-1").get_json()["layout"]
    assert "recent-movies" not in _ids(shown)
    put = c.put("/api/player/home-layout", json={"device": "*", "from_device": "tv-shield-1", "layout": shown})
    assert put.status_code == 200

    _switch()
    back = c.get("/api/player/home-layout?device=tv-shield-1").get_json()
    assert back["scope"] == "all"     # the tv follows the shared home now
    row = next(r for r in back["layout"]["rows"] if r["id"] == "recent-movies")
    assert row["on"] is False and _ids(back["layout"])[0] == "recent-movies"
