"""a profile's own equalizer curves (#3059)"""

import pytest
from flask import Flask

from core.player import eq_curves
from database.player_database import PlayerDatabase

CURVE = {
    "name": "  HD 650   to Clear ",
    "preampDb": -19.8,
    "filters": [
        {"on": True, "kind": "peak", "freq": 3208.5, "gain": -9.35, "q": 2.71},
        {"on": False, "kind": "highshelf", "freq": 10000, "gain": 17.45, "q": 1.582},
    ],
}


@pytest.fixture
def db(tmp_path):
    return PlayerDatabase(str(tmp_path / "player.db"))


def test_a_curve_is_kept_as_it_was_for_its_own_profile(db):
    saved = eq_curves.save(db, 1, "a1", CURVE)
    assert saved == {"id": "a1", "name": "HD 650 to Clear", "preampDb": -19.8, "filters": CURVE["filters"]}
    assert eq_curves.curves(db, 1) == [saved]
    assert eq_curves.curves(db, 2) == []
    # a change to it, and one more: by name
    eq_curves.save(db, 1, "a1", {**CURVE, "name": "zeta", "preampDb": -3})
    eq_curves.save(db, 1, "b2", {**CURVE, "name": "Alpha"})
    assert [(c["id"], c["preampDb"]) for c in eq_curves.curves(db, 1)] == [("b2", -19.8), ("a1", -3)]
    assert eq_curves.delete(db, 2, "a1") is False
    assert eq_curves.delete(db, 1, "a1") is True
    assert [c["id"] for c in eq_curves.curves(db, 1)] == ["b2"]


@pytest.mark.parametrize("wrong", [
    None, [], {}, {**CURVE, "name": " "}, {**CURVE, "name": 5}, {**CURVE, "preampDb": -90},
    {**CURVE, "preampDb": float("nan")}, {**CURVE, "filters": "x"}, {**CURVE, "filters": [None]},
    {**CURVE, "filters": [CURVE["filters"][0]] * 33},
    *({**CURVE, "filters": [{**CURVE["filters"][0], **bad}]} for bad in (
        {"kind": "wah"}, {"freq": 0}, {"freq": True}, {"freq": "100"}, {"gain": 99}, {"q": 0}, {"q": None})),
])
def test_what_cant_be_played_is_refused(db, wrong):
    with pytest.raises(eq_curves.CurveError):
        eq_curves.save(db, 1, "a1", wrong)
    assert eq_curves.curves(db, 1) == []


def test_a_bad_id_and_one_curve_too_many_are_refused(db):
    for bad in ("", "a b", "x" * 41, None, "../a"):
        with pytest.raises(eq_curves.CurveError):
            eq_curves.save(db, 1, bad, CURVE)
    for i in range(eq_curves.MAX_CURVES):
        eq_curves.save(db, 1, f"c{i}", CURVE)
    with pytest.raises(eq_curves.CurveError, match="delete one"):
        eq_curves.save(db, 1, "more", CURVE)
    eq_curves.save(db, 1, "c0", CURVE)  # a change to one of them still is
    eq_curves.save(db, 2, "more", CURVE)  # and someone else's own


def test_a_deleted_profile_takes_its_curves_along(db):
    eq_curves.save(db, 1, "a1", CURVE)
    eq_curves.save(db, 2, "a1", CURVE)
    assert db.delete_profile_data(1) == 1
    assert eq_curves.curves(db, 1) == [] and len(eq_curves.curves(db, 2)) == 1


def test_the_routes_use_the_profile_thats_signed_in(db, monkeypatch):
    import api.player as api

    who = {"pid": 1}
    monkeypatch.setattr(api, "player_db", lambda: db)
    monkeypatch.setattr(api, "_profile", lambda: who["pid"])
    app = Flask(__name__)
    app.register_blueprint(api.create_blueprint())
    c = app.test_client()
    assert c.put("/api/player/eq-curves/a1", json=CURVE).get_json()["curve"]["name"] == "HD 650 to Clear"
    assert [x["id"] for x in c.get("/api/player/eq-curves").get_json()["curves"]] == ["a1"]
    bad = c.put("/api/player/eq-curves/a1", json={**CURVE, "name": ""})
    assert bad.status_code == 400 and bad.get_json()["error"] == "give the curve a name"
    who["pid"] = 2
    assert c.get("/api/player/eq-curves").get_json()["curves"] == []
    assert c.delete("/api/player/eq-curves/a1").get_json()["deleted"] is False
    who["pid"] = None
    assert c.get("/api/player/eq-curves").status_code == 401
    who["pid"] = 1
    assert c.delete("/api/player/eq-curves/a1").get_json()["deleted"] is True
