"""home's Favorite channels row: what's on the profile's favorite guide
channels right now, in its own order, right under On Live TV right now.
a normal home row (hide it, move it), on the video side, and with no
favorites there's nothing to draw and nothing built to say so."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import sides
from core.player import favorites, home_layout
from core.player.guide import service
from tests.player.test_home_libraries import _as, layout_client, pdb  # noqa: F401  (fixtures)

GUIDE = Path(__file__).parent / "guide"
OFF: set = set()


@pytest.fixture(autouse=True)
def _sides_check():
    saved = sides._check
    OFF.clear()
    sides.set_check(lambda s: s in OFF)
    yield
    sides.set_check(saved)
    sides.forget()


def _ids(layout):
    return [r["id"] for r in layout["rows"]]


# ── the layout ────────────────────────────────────────────────────────────

def test_the_default_home_has_it_on_right_under_the_live_row():
    ids = _ids(home_layout.default_layout())
    assert ids[ids.index("live-guide") + 1] == "favorite-channels"
    row = next(r for r in home_layout.default_layout()["rows"] if r["id"] == "favorite-channels")
    assert row == {"id": "favorite-channels", "style": "wide", "on": True}
    offered = {r["id"]: r for r in home_layout.catalog()["rows"]}["favorite-channels"]
    assert offered["label"] == "Favorite channels" and offered["styles"] == ["wide", "large"]


def test_a_saved_home_without_it_gets_it_on_under_the_live_row():
    saved = {"rows": [{"id": "continue", "on": True}, {"id": "live-guide", "on": True},
                      {"id": "recent-movies", "on": True}]}
    rows = home_layout.normalize(saved)["rows"]
    assert _ids({"rows": rows})[:4] == ["continue", "live-guide", "favorite-channels", "recent-movies"]
    assert rows[2]["on"] is True
    # every other row home gained since comes in at the end, off, as before
    assert all(not r["on"] for r in rows[4:])
    # no live row: at the end, still on
    rows = home_layout.normalize({"rows": [{"id": "continue"}]})["rows"]
    assert next(r for r in rows if r["id"] == "favorite-channels")["on"] is True


def test_a_home_that_has_it_keeps_its_place_and_switch():
    saved = {"rows": [{"id": "favorite-channels", "on": False, "style": "large"},
                      {"id": "continue"}, {"id": "live-guide"}]}
    rows = home_layout.normalize(saved)["rows"]
    assert rows[0] == {"id": "favorite-channels", "style": "large", "on": False}
    assert _ids({"rows": rows}).count("favorite-channels") == 1
    # a style it can't take goes back to its own
    rows = home_layout.normalize({"rows": [{"id": "favorite-channels", "style": "ranked"}]})["rows"]
    assert rows[0]["style"] == "wide"


def test_it_belongs_to_the_video_side():
    assert home_layout.row_side("favorite-channels") == "video"
    gone = home_layout.without_sides(home_layout.default_layout(), {"video"})
    assert "favorite-channels" not in _ids(gone)
    assert "live-guide" in _ids(gone)


# ── what's on ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def built():
    src = json.loads((GUIDE / "fixture.json").read_text(encoding="utf-8"))
    return src, service.build(src["inputs"], src["now"])


def test_whats_on_comes_in_the_profiles_order_with_whats_airing(built):
    src, b = built
    ids = [c["id"] for c in service.window(b, src["from"], src["to"])["channels"]]
    favs = [ids[3], "not-a-channel", ids[0]]
    now = src["now"]
    got = service.favorites_now(b, favs, now)
    assert [c["id"] for c in got["channels"]] == [ids[3], ids[0]]     # their order, the gone one out
    assert got["total"] == 2 and got["now"] == int(now)
    base = int(got["base_s"])
    for c in got["channels"]:
        assert c["programs"], c["id"]
        i = c["now"]
        assert i >= 0
        start, end = c["programs"][i][:2]
        assert base + start <= now // 1000 < base + end
        # the same program the full guide has airing on that channel
        whole = service.window(b, now, now + 60_000, only={c["id"]})["channels"][0]["programs"][0]
        assert c["programs"][i][2:] == whole[2:]


def test_no_favorites_is_no_channels(built):
    _src, b = built
    assert service.favorites_now(b, [], 0)["channels"] == []


# ── the route ─────────────────────────────────────────────────────────────

def _never_built(*_a, **_k):
    raise AssertionError("the guide was built for nothing")


def test_the_route_answers_no_favorites_without_building_the_guide(layout_client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(service, "guide_for", _never_built)
    c = layout_client["client"]
    _as(c, 3)
    got = c.get("/api/player/guide/favorites/now")
    assert got.status_code == 200
    assert got.get_json()["channels"] == []


def test_the_route_answers_the_favorites(layout_client, built, monkeypatch):  # noqa: F811
    src, b = built
    ids = [c["id"] for c in service.window(b, src["from"], src["to"])["channels"]]
    favorites.put(layout_client["pdb"], 3, [ids[2], ids[1]])
    monkeypatch.setattr(service, "guide_for", lambda *a, **k: b)
    c = layout_client["client"]
    _as(c, 3)
    got = c.get("/api/player/guide/favorites/now").get_json()
    assert [x["id"] for x in got["channels"]] == [ids[2], ids[1]]
    assert got["fields"][:2] == ["start", "end"]
    # another profile's favorites are its own
    _as(c, 4)
    monkeypatch.setattr(service, "guide_for", _never_built)
    assert c.get("/api/player/guide/favorites/now").get_json()["channels"] == []


def test_the_route_answers_nothing_while_video_is_off(layout_client, monkeypatch):  # noqa: F811
    favorites.put(layout_client["pdb"], 3, ["type-movies"])
    monkeypatch.setattr(service, "guide_for", _never_built)
    OFF.add("video")
    sides.forget()
    c = layout_client["client"]
    _as(c, 3)
    assert c.get("/api/player/guide/favorites/now").get_json()["channels"] == []


def test_the_route_says_building_while_the_first_guide_is_made(layout_client, monkeypatch):  # noqa: F811
    favorites.put(layout_client["pdb"], 3, ["type-movies"])
    monkeypatch.setattr(service, "guide_for", lambda *a, **k: None)
    monkeypatch.setattr(service, "failed", lambda who: None)
    c = layout_client["client"]
    _as(c, 3)
    got = c.get("/api/player/guide/favorites/now")
    assert got.status_code == 202 and got.get_json()["building"] is True
