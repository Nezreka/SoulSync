"""looks for Now Playing that people share on their server"""

from types import SimpleNamespace

import pytest
from flask import Flask

from core.player import skins
from database.player_database import PlayerDatabase

# as the app writes one (android: Skin.write)
SKIN = {
    "id": "my-tape", "name": " My   Tape ", "by": "You", "v": 1, "stage": "cassette",
    "back": {"kind": "glow", "colors": ["#0B0320", "$main*0.7", "$accent"], "dim": 0.62, "grain": True},
    "ink": "#FFFFFF", "accent": "$main+0.25", "seek": "wave", "font": "hand", "corner": 22,
    "parts": {"shell": "#FF2E93@0.55", "label": "$main@0.72"},
}


@pytest.fixture
def db(tmp_path):
    return PlayerDatabase(str(tmp_path / "player.db"))


def test_a_shared_skin_keeps_what_a_skin_has_and_nothing_else(db):
    saved = skins.share(db, 1, "my-tape", {**SKIN, "script": "alert(1)", "back": {**SKIN["back"], "url": "http://x"}})
    want = {k: v for k, v in SKIN.items() if k != "by"}  # who it's from is the profile's own name
    assert saved == {**want, "name": "My Tape"}
    assert skins.shared(db) == [{"profile_id": 1, "skin": saved}]


def test_everyones_are_in_one_list_the_newest_first(db, monkeypatch):
    now = iter([10.0, 20.0, 30.0])
    # only this module's clock: skins.time is the whole process's, and a worker another
    # test left running takes one of the three
    monkeypatch.setattr(skins, "time", SimpleNamespace(time=lambda: next(now)))
    skins.share(db, 1, "my-tape", SKIN)
    skins.share(db, 2, "my-tape", {**SKIN, "name": "Theirs"})
    skins.share(db, 1, "my-tape", {**SKIN, "name": "Changed"})
    assert [(s["profile_id"], s["skin"]["name"]) for s in skins.shared(db)] == [(1, "Changed"), (2, "Theirs")]
    assert skins.unshare(db, 2, "nope") is False
    assert skins.unshare(db, 2, "my-tape") is True
    assert [s["profile_id"] for s in skins.shared(db)] == [1]


@pytest.mark.parametrize("wrong", [
    None, [], {}, {**SKIN, "name": " "}, {**SKIN, "name": "x" * 41}, {**SKIN, "stage": "<b>"}, {**SKIN, "ink": "red"},
    {**SKIN, "accent": "$main;" + "x" * 40}, {**SKIN, "back": {"kind": "flat", "colors": []}},
    {**SKIN, "back": {"kind": "flat", "colors": ["#000000"] * 5}}, {**SKIN, "back": {**SKIN["back"], "dim": float("nan")}},
    {**SKIN, "corner": True}, {**SKIN, "corner": 201}, {**SKIN, "v": "1"},
    {**SKIN, "parts": {f"p{i}": "#000000" for i in range(25)}}, {**SKIN, "parts": {"Shell!": "#000000"}},
    {**SKIN, "ink": "#FFFFFF\n"},
])
def test_what_isnt_a_skin_isnt_kept(db, wrong):
    with pytest.raises(skins.SkinError):
        skins.share(db, 1, "my-tape", wrong)
    assert skins.shared(db) == []


def test_ids_and_how_many(db):
    for bad in ("", "My-Tape", "-a", "a" * 41, "a/b", "a\n", None):
        with pytest.raises(skins.SkinError):
            skins.share(db, 1, bad, SKIN)
    for i in range(skins.MAX_SKINS):
        skins.share(db, 1, f"s{i}", SKIN)
    with pytest.raises(skins.SkinError, match="stop sharing one"):
        skins.share(db, 1, "more", SKIN)
    skins.share(db, 1, "s0", SKIN)  # a change to one of them still is
    skins.share(db, 2, "more", SKIN)  # and someone else's own


def test_a_deleted_profile_takes_its_skins_along(db):
    skins.share(db, 1, "my-tape", SKIN)
    skins.share(db, 2, "my-tape", SKIN)
    assert db.delete_profile_data(1) == 1
    assert [s["profile_id"] for s in skins.shared(db)] == [2]


def test_the_routes_say_who_its_from_and_only_you_can_take_yours_back(db, monkeypatch):
    import api.player as api

    who = {"pid": 1}
    monkeypatch.setattr(api, "player_db", lambda: db)
    monkeypatch.setattr(api, "_profile", lambda: who["pid"])
    monkeypatch.setattr(api, "_profiles_by_id", lambda: {1: {"name": "Ana"}, 2: {"name": "Ben"}})
    app = Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    c = app.test_client()
    assert c.put("/api/player/skins/my-tape", json=SKIN).get_json()["skin"]["name"] == "My Tape"
    bad = c.put("/api/player/skins/my-tape", json={**SKIN, "name": ""})
    assert bad.status_code == 400 and bad.get_json()["error"] == "a skin's name is 1 to 40 letters"
    assert [(s["yours"], s["profile"]["name"]) for s in c.get("/api/player/skins").get_json()["skins"]] == [(True, "Ana")]
    who["pid"] = 2
    assert [(s["yours"], s["profile"]["name"]) for s in c.get("/api/player/skins").get_json()["skins"]] == [(False, "Ana")]
    assert c.delete("/api/player/skins/my-tape").get_json()["deleted"] is False
    who["pid"] = None
    assert c.get("/api/player/skins").status_code == 401
    assert c.put("/api/player/skins/my-tape", json=SKIN).status_code == 401
    who["pid"] = 1
    assert c.delete("/api/player/skins/my-tape").get_json()["deleted"] is True


def test_a_guest_only_looks():
    from core.guest import write_verdict

    assert write_verdict("GET", "/api/player/skins") is None
    assert write_verdict("PUT", "/api/player/skins/my-tape")
